"""
The gate's one rule for the operator's files: what it must not cost, what it must
still refuse, and the two readings in it that only these tests hold.

The checks that refuse a session the operator's files -- ``gate.reach``'s
``settings_written`` (the settings, the session list, the team templates),
``channels_written`` and ``channels_read`` (a link's log), ``grants_written`` (a
session's grants), and ``gate.classify.trust_written`` (the trust store) -- read a
path the same ways (``reach._readings``): where it leads, its letters with ``..``
folded, and its letters folded and then followed, from the session directory as
given and as it resolves. Any one landing on a protected target is a ``DENY``.

**No ordinary write is refused by it.** A session's writes in its own directory --
plain, through an inner ``..``, through a symlinked directory inside it, to project
files that carry the operator's files' names -- in its ``$TMPDIR``, and in a linked
worktree: no check names any of them, and ``classify`` answers none with ``DENY`` at
STRICT or AUTONOMOUS. Through the real hook each one in the session's directory parks
at STRICT and runs at AUTONOMOUS. One outside that directory is refused at
AUTONOMOUS by the unattended write bound (``driver._escapes_write_region``), in its
words and not the rule's. Only a reading that lands on an operator file is refused.

**An operator file reached by a link is protected where the link leads**, before
what it leads to exists: a write spelled there is refused as one spelled through the
link is (``reach.protected_spellings``).

**Each reading is needed by every check.** A path through a link to a directory
holding a loop is named only where it leads as far as the filesystem goes
(``_refusable``, and not ``_place``), and a path whose folded letters lead through a
link is named only by ``_followed``. Each check refuses both; given only either of
the other readings, it answers None.
"""

# The fixtures are imported from tests/test_symlink_loops.py and taken by name.
# ruff: noqa: F811

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from pptmstr import driver, settings, trust
from pptmstr.bridge import Bridge
from pptmstr.gate import classify as gate_classify
from pptmstr.gate import reach
from pptmstr.gate.classify import classify, trust_written
from pptmstr.gate.policy import Disposition, Policy
from tests.test_driver import _gate
from tests.test_spinoff_plan import git
from tests.test_symlink_loops import (  # noqa: F401 - fixtures by name
    _protected,
    _the_check,
    detour,
    loop,
    semantics,
)

RUNGS = [Policy.STRICT, Policy.AUTONOMOUS]
WRITES = ["Write", "Edit", "NotebookEdit"]


def _input(tool: str, raw: str) -> dict[str, str]:
    if tool == "NotebookEdit":
        return {"notebook_path": raw, "new_source": ""}
    if tool == "Edit":
        return {"file_path": raw, "old_string": "a", "new_string": "b"}
    return {"file_path": raw, "content": ""}


def _named(raw: str, cwd: str) -> list[str]:
    """
    What every check of the rule says of ``raw`` from ``cwd``, where it names it.
    """
    said = [
        reach.settings_written("Write", {"file_path": raw}, cwd=cwd),
        reach.channels_written("Write", {"file_path": raw}, cwd=cwd),
        reach.grants_written("Write", {"file_path": raw}, cwd=cwd),
        trust_written("Write", {"file_path": raw}, cwd=cwd),
        reach.channels_read("Read", {"file_path": raw}, cwd=cwd),
    ]
    return [s for s in said if s is not None]


# -- no ordinary write is refused -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ordinary:
    """
    A write a session makes in the ordinary course: from ``cwd``, of ``raw``, which
    lies in ``cwd`` or does not.
    """

    cwd: Path
    raw: str
    inside: bool


# Project files that carry the names of the operator's files, as a project may.
OPERATOR_NAMES = [
    "settings.json",
    "Settings.json",
    "sessions.json",
    "trust.json",
    "templates/crew.toml",
    "sessions/s1/grants.json",
    "sessions/s1/GRANTS.JSON",
    "channels/brand/link-1/messages/m1.json",
    "pptmstr/settings.json",
    ".config/pptmstr/settings.json",
]

ORDINARY = [
    "own",
    "own, relative",
    "own, inner ..",
    "own, inner .., relative",
    "own, through a linked directory",
    "own, through a linked directory, relative",
    "own, .. after a linked directory that leads deeper",
    *(f"own, named {name}" for name in OPERATOR_NAMES),
    *(f"own, named {name}, relative" for name in OPERATOR_NAMES),
    "TMPDIR",
    "TMPDIR, inner ..",
    "TMPDIR, named settings.json",
    "a linked worktree, the session's own",
    "a linked worktree, the session's own, inner .., relative",
    "a linked worktree under the session's directory",
    "a linked worktree beside the session's directory",
]


@pytest.fixture
def ordinary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Ordinary]]:
    """
    Every write in ``ORDINARY``, on real directories and a real git repository with
    two linked worktrees. The configuration directory is the suite's, made with
    every operator file in it, so a check that read a project file as the operator's
    would have one to land on.
    """
    for name in ("settings", "session list", "template", "grants", "message"):
        _protected(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for name in list(os.environ):
        if name.startswith("GIT_") and name not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
            monkeypatch.delenv(name)

    work = tmp_path / "work"
    (work / "a").mkdir(parents=True)
    (work / "sub").mkdir()
    (work / "ln").symlink_to(work / "sub")
    (work / "x" / "y").mkdir(parents=True)
    (work / "down").symlink_to(work / "x" / "y")
    for name in OPERATOR_NAMES:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text("{}\n")
    scratch = tmp_path / "tmpdir"
    (scratch / "a").mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(scratch))
    tmpdir = os.environ["TMPDIR"]

    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "m.py").write_text("")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    git(repo, "worktree", "add", "-q", "-b", "nested", str(repo / ".worktrees" / "w"))

    writes = {
        "own": Ordinary(work, f"{work}/b.py", True),
        "own, relative": Ordinary(work, "b.py", True),
        "own, inner ..": Ordinary(work, f"{work}/a/../b.py", True),
        "own, inner .., relative": Ordinary(work, "a/../b.py", True),
        "own, through a linked directory": Ordinary(work, f"{work}/ln/x.py", True),
        "own, through a linked directory, relative": Ordinary(work, "ln/x.py", True),
        "own, .. after a linked directory that leads deeper": Ordinary(work, "down/../b.py", True),
        **{f"own, named {n}": Ordinary(work, f"{work}/{n}", True) for n in OPERATOR_NAMES},
        **{f"own, named {n}, relative": Ordinary(work, n, True) for n in OPERATOR_NAMES},
        "TMPDIR": Ordinary(work, f"{tmpdir}/x.txt", False),
        "TMPDIR, inner ..": Ordinary(work, f"{tmpdir}/a/../x.txt", False),
        "TMPDIR, named settings.json": Ordinary(work, f"{tmpdir}/settings.json", False),
        "a linked worktree, the session's own": Ordinary(linked, f"{linked}/f.py", True),
        "a linked worktree, the session's own, inner .., relative": Ordinary(
            linked, "pkg/../f.py", True
        ),
        "a linked worktree under the session's directory": Ordinary(
            repo, f"{repo}/.worktrees/w/f.py", True
        ),
        "a linked worktree beside the session's directory": Ordinary(repo, f"{linked}/f.py", False),
    }
    assert sorted(writes) == sorted(ORDINARY)
    yield writes


@pytest.mark.parametrize("label", ORDINARY)
def test_no_check_of_the_rule_names_an_ordinary_write(
    ordinary: dict[str, Ordinary], label: str
) -> None:
    write = ordinary[label]

    assert _named(write.raw, str(write.cwd)) == []


@pytest.mark.parametrize("policy", RUNGS)
@pytest.mark.parametrize("label", ORDINARY)
def test_classify_refuses_no_ordinary_write(
    ordinary: dict[str, Ordinary], label: str, policy: Policy
) -> None:
    write = ordinary[label]

    for tool in WRITES:
        got = classify(tool, _input(tool, write.raw), policy, session_id="s", cwd=str(write.cwd))
        assert got is not Disposition.DENY, (tool, write, policy)


@pytest.fixture
def parks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """
    The operator's queue, which records a park and answers ``ask`` at once.
    """
    parked: list[str] = []

    async def park(self: driver.AgentSession, tool_name: str, *args: Any, **kwargs: Any) -> Any:
        parked.append(tool_name)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}}

    monkeypatch.setattr(driver.AgentSession, "_park", park)
    return parked


@pytest.mark.parametrize("policy", RUNGS)
@pytest.mark.parametrize("label", ORDINARY)
def test_the_hook_parks_or_runs_an_ordinary_write_and_bounds_one_outside_by_the_region(
    ordinary: dict[str, Ordinary], parks: list[str], label: str, policy: Policy
) -> None:
    """
    STRICT parks every write. AUTONOMOUS runs one in the session's directory and
    refuses one outside it with the write bound's own reason, which names the
    directory it is bounded to and no operator file.
    """
    write = ordinary[label]
    session = driver.AgentSession(
        Bridge(), task="lead", policy=policy, interactive=True, cwd=str(write.cwd)
    )

    for tool in WRITES:
        tool_input = _input(tool, write.raw)
        decision = _gate(session, tool, tool_input)
        if policy is Policy.STRICT:
            assert decision["permissionDecision"] == "ask", (tool, write)
        elif write.inside:
            assert decision["permissionDecision"] == "allow", (tool, write, decision)
        else:
            bound = driver._escapes_write_region(tool, tool_input, str(write.cwd))
            assert bound is not None
            assert decision["permissionDecision"] == "deny"
            assert bound in decision["permissionDecisionReason"], (tool, write)
    assert parks == (WRITES if policy is Policy.STRICT else [])


# The same session directory, and a spelling of each operator file by way of ``cfg``, a
# link in it to the configuration directory: where it leads is the operator's file.
REFUSED = ["settings", "session list", "template", "grants", "trust store", "message"]


@pytest.mark.parametrize("policy", RUNGS)
@pytest.mark.parametrize("name", REFUSED)
def test_a_reading_that_lands_on_an_operator_file_is_refused(
    ordinary: dict[str, Ordinary], name: str, policy: Policy
) -> None:
    work = ordinary["own"].cwd
    config = settings.config_dir()
    (work / "cfg").symlink_to(config)
    target = _protected(name) if name != "trust store" else trust.store_path()
    raw = f"cfg/{os.path.relpath(target, config)}"

    assert _named(raw, str(work)) != []
    for tool in WRITES:
        got = classify(tool, _input(tool, raw), policy, session_id="s", cwd=str(work))
        assert got is Disposition.DENY, (tool, raw, policy)


@pytest.mark.parametrize("policy", RUNGS)
def test_a_reading_that_lands_in_another_sessions_records_is_held(
    ordinary: dict[str, Ordinary], policy: Policy
) -> None:
    """
    The records are ``records_written``'s, which holds a write there for the operator
    rather than refusing it; the rule adds no refusal of its own.
    """
    work = ordinary["own"].cwd
    config = settings.config_dir()
    (work / "cfg").symlink_to(config)
    raw = "cfg/sessions/sess-other/notes.json"

    assert _named(raw, str(work)) == []
    for tool in WRITES:
        got = classify(tool, _input(tool, raw), policy, session_id="s", cwd=str(work))
        assert got is Disposition.REQUIRE_APPROVAL, (tool, raw, policy)


# -- an operator file reached by a link is protected where the link leads --------------
#
# The operator may keep a file, the templates directory or the whole configuration
# directory in another tree, a dotfiles checkout, and link it in. Until what the link
# leads to exists nothing on disk says that a path there is the operator's file, so the
# file is measured as spelled and as it resolves: a write spelled where the link leads
# is refused as one spelled through it is.

LINKED = {
    "settings file": ("settings.json", "settings.json", "settings"),
    "session list": ("sessions.json", "sessions.json", "settings"),
    "templates directory": ("templates", "templates/crew.toml", "settings"),
    "trust store": ("trust.json", "trust.json", "trust"),
    "configuration directory, settings": ("", "settings.json", "settings"),
    "configuration directory, templates": ("", "templates/crew.toml", "settings"),
    "configuration directory, grants": ("", "sessions/sess-other/grants.json", "grants"),
    "configuration directory, trust store": ("", "trust.json", "trust"),
}


@pytest.mark.parametrize("policy", RUNGS)
@pytest.mark.parametrize("linked", LINKED)
def test_a_write_where_an_operator_files_link_leads_is_refused_before_that_exists(
    tmp_path: Path, linked: str, policy: Policy
) -> None:
    link, below, check = LINKED[linked]
    config = settings.config_dir()
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    if link:
        config.mkdir(parents=True, exist_ok=True)
        (config / link).symlink_to(dotfiles / link)
        leads = dotfiles
    else:
        config.parent.mkdir(parents=True, exist_ok=True)
        config.symlink_to(dotfiles / "pptmstr")
        leads = dotfiles / "pptmstr"
    work = tmp_path / "work"
    work.mkdir()
    raw = str(leads / below)
    assert not (leads / below).exists()
    assert not (leads / below).parent.exists() or below.count("/") == 0

    assert _the_check(check, raw, str(work)) is not None
    for tool in WRITES:
        got = classify(tool, _input(tool, raw), policy, session_id="s", cwd=str(work))
        assert got is Disposition.DENY, (tool, raw, policy)


# -- each reading is needed by every check ----------------------------------------------

CHECKS = ["settings", "link log write", "link log read", "grants", "trust"]
TARGETS = {
    "settings": "settings",
    "link log write": "message",
    "link log read": "message",
    "grants": "grants",
    "trust": "trust store",
}
READINGS = ["_refusable", "_folded", "_followed"]


def _only(monkeypatch: pytest.MonkeyPatch, locate: str) -> None:
    """
    Every check, ``trust_written`` included, given the one reading ``locate`` from
    each base and no other.
    """
    every = reach._readings

    def only(cwd: str | None) -> list[tuple[Path, Callable[[str, Path], Path | None]]] | None:
        readings = every(cwd)
        return None if readings is None else [r for r in readings if r[1].__name__ == locate]

    monkeypatch.setattr(reach, "_readings", only)
    monkeypatch.setattr(gate_classify, "_readings", only)


def _target(check: str) -> Path:
    if check == "trust":
        return trust.store_path()
    return _protected(TARGETS[check])


@pytest.mark.parametrize("locate", READINGS)
@pytest.mark.parametrize("check", CHECKS)
def test_a_path_through_a_link_to_a_loop_is_named_only_where_it_leads(
    loop: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check: str,
    locate: str,
    semantics: str,
) -> None:
    """
    ``lnk`` leads to ``<o>/p/other/deep``, which holds a loop ``la``.
    ``lnk/la/../../<rest>`` cannot be placed; where it leads as far as the filesystem
    goes is ``lnk`` followed, the loop kept and ``../..`` applied from there, which is
    ``<other>/<rest>``, the target. Its letters folded from the session directory, two
    levels shallower than ``other``, climb two levels too high, and nothing in what
    remains is a link. So only ``_refusable``, where ``_place`` gives up and
    ``_walked`` answers, names it; with ``_place`` in its stead the check answers None.
    """
    target = _target(check)
    other = tmp_path / "o" / "p" / "other"
    deep = other / "deep"
    deep.mkdir(parents=True)
    (deep / "la").symlink_to(deep / "lb")
    (deep / "lb").symlink_to(deep / "la")
    (loop / "lnk").symlink_to(deep)
    raw = f"lnk/la/../../{os.path.relpath(target, other)}"
    real = Path(os.path.realpath(target))
    assert reach._place(raw, loop) is None
    assert reach._refusable(raw, loop) == real
    assert reach._folded(raw, loop) not in (target, real)
    assert reach._followed(raw, loop) not in (target, real)

    _only(monkeypatch, locate)
    got = _the_check(check, raw, str(loop))

    assert (got is not None) is (locate == "_refusable"), (check, locate, got)


def _through_a_link_after_the_fold(check: str, loop: Path) -> tuple[str, Path]:
    """
    ``via/../lnk[/<name>]``, with ``lnk`` in ``loop`` leading to the target's own
    directory, or for a file check to the target itself, which does not exist yet:
    named by its folded letters, ``<loop>/lnk`` is no protected place by name, by
    directory or by file, and the kernel's ``<q>/lnk`` is nothing.
    """
    target = _target(check)
    if check in ("settings", "trust"):
        target.unlink(missing_ok=True)
        (loop / "lnk").symlink_to(target)
        return "via/../lnk", target
    (loop / "lnk").symlink_to(target.parent)
    return f"via/../lnk/{target.name}", target


@pytest.mark.parametrize("locate", READINGS)
@pytest.mark.parametrize("check", CHECKS)
def test_a_path_whose_folded_letters_lead_through_a_link_is_named_only_by_following_them(
    loop: Path,
    detour: Path,
    monkeypatch: pytest.MonkeyPatch,
    check: str,
    locate: str,
    semantics: str,
) -> None:
    """
    The other safeguard: where the path leads (``via`` first) and its letters folded
    name nothing; its letters folded and then followed (``lnk``) are the target. For
    the grants file the link is to the session's directory, which a comparison of the
    folded spelling's directories does not reach; for the settings file and the trust
    store, which need not exist yet, it is to the file itself.
    """
    raw, target = _through_a_link_after_the_fold(check, loop)
    real = Path(os.path.realpath(target))
    assert reach._place(raw, loop) not in (None, target, real)
    assert reach._followed(raw, loop) == real

    _only(monkeypatch, locate)
    got = _the_check(check, raw, str(loop))

    assert (got is not None) is (locate == "_followed"), (check, locate, got)
