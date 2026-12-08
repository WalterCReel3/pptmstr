"""
A symlink loop is "cannot be placed" on every Python, not only on those whose
``Path.resolve()`` raises for one.

Through 3.12 ``Path.resolve()`` raises ``RuntimeError`` for a loop; from 3.13 it is
``os.path.realpath`` and returns the link in the cycle, raising nothing. Three
places took the raise to mean "cannot be placed" -- the driver's write bound
(``driver._located``), the gate's reach (``gate.reach._place``) and the own-checkout
question (``tree._resolved``) -- and all three answered the other way on 3.13+.
``tree.placed`` is the one question they now ask.

Every test that touches a real loop runs twice: against the ``resolve()`` this
interpreter has, and against a stand-in with 3.13's behaviour, so the Python the
suite runs on cannot hide the other one.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from pptmstr import tree, trust
from pptmstr.driver import AgentSession, _located
from pptmstr.gate import reach as gate_reach
from pptmstr.gate.classify import classify, trust_written
from pptmstr.gate.policy import Disposition, Policy
from pptmstr.model import AgentState
from pptmstr.tree import lies_inside_checkout, placed
from tests.test_driver import SANDBOX, _spawn_recorder, _stand_in_checkout, _started_state
from tests.test_driver import _autonomous as _autonomous_session
from tests.test_driver import _gate as _driver_gate


def _resolve_as_313(self: Path, strict: bool = False) -> Path:
    """
    ``Path.resolve`` as 3.13 has it: ``os.path.realpath`` and nothing else. A loop
    is not detected; the link in the cycle comes back with the rest of the path
    applied lexically.
    """
    return type(self)(os.path.realpath(self, strict=strict))


@pytest.fixture(params=["installed", "3.13"])
def semantics(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == "3.13":
        monkeypatch.setattr(Path, "resolve", _resolve_as_313)
    return str(request.param)


@pytest.fixture
def loop(tmp_path: Path) -> Path:
    """
    A directory holding ``a -> b`` and ``b -> a``, and ``self -> self``.
    """
    region = tmp_path / "work"
    region.mkdir()
    (region / "a").symlink_to(region / "b")
    (region / "b").symlink_to(region / "a")
    (region / "self").symlink_to(region / "self")
    return region


# ``missing/../a/x`` is the spelling only the second stat in ``tree.placed`` sees: as
# written it stops at ENOENT on ``missing``, and from 3.13 ``resolve()`` folds it to
# ``<region>/a/x``, which loops.
LOOPED = [
    "a",
    "b",
    "self",
    "a/x",
    "a/x/y",
    "a/../x",
    "self/../x",
    "a/missing/../x",
    "missing/../a",
    "missing/../a/x",
]


# -- the old expression, and why it is not the answer ---------------------------


def test_the_old_expression_places_a_loop_under_3_13_semantics(
    loop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    What each of the three sites did before: resolve, and take a raise as "cannot be
    placed". Under 3.13's ``resolve`` nothing raises, the loop comes back as a place,
    and the write bound's comparison then passes it. This is the failure the helper
    exists for, kept reachable so that it stays a failure of the old expression and
    not of the test.
    """
    monkeypatch.setattr(Path, "resolve", _resolve_as_313)

    def old(raw: str, base: Path) -> Path | None:
        try:
            return (base / Path(raw).expanduser()).resolve()
        except (OSError, RuntimeError, ValueError):
            return None

    for raw in ("a/x", "a", "self"):
        found = old(raw, loop)
        assert found is not None, raw
        assert found.is_relative_to(loop), raw
        assert placed(loop / raw) is None, raw


# -- the helper ---------------------------------------------------------------


@pytest.mark.parametrize("raw", LOOPED)
def test_a_loop_is_not_placed(loop: Path, raw: str, semantics: str) -> None:
    assert placed(loop / raw) is None


@pytest.mark.parametrize("raw", LOOPED)
def test_a_loop_is_not_placed_from_the_process_directory(
    loop: Path, raw: str, semantics: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(loop)

    assert placed(Path(raw)) is None


def test_a_loop_on_the_installed_python_raising_oserror_is_not_placed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: Path, strict: bool = False) -> Path:
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(Path, "resolve", refuse)

    assert placed(tmp_path / "x") is None


def test_a_loop_on_the_installed_python_raising_runtimeerror_is_not_placed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: Path, strict: bool = False) -> Path:
        raise RuntimeError(f"Symlink loop from {self!r}")

    monkeypatch.setattr(Path, "resolve", refuse)

    assert placed(tmp_path / "x") is None


def test_an_oserror_that_is_not_a_loop_is_the_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: Path, strict: bool = False) -> Path:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(Path, "resolve", refuse)

    with pytest.raises(PermissionError):
        placed(tmp_path / "x")


def test_a_nul_is_the_callers(tmp_path: Path, semantics: str) -> None:
    with pytest.raises(ValueError):
        placed(tmp_path / "x\0y")


def test_a_path_that_does_not_exist_yet_is_placed(tmp_path: Path, semantics: str) -> None:
    (tmp_path / "dir").mkdir()
    (tmp_path / "file").write_text("x")
    root = tmp_path.resolve()

    assert placed(tmp_path / "dir" / "new.py") == root / "dir" / "new.py"
    assert placed(tmp_path / "no" / "such" / "chain" / "new.py") == (
        root / "no" / "such" / "chain" / "new.py"
    )
    assert placed(tmp_path / "dir" / ".." / "elsewhere") == root / "elsewhere"
    # ENOTDIR is a location nothing is at, not a loop.
    assert placed(tmp_path / "file" / "x") == root / "file" / "x"


def test_links_that_do_not_loop_are_followed(tmp_path: Path, semantics: str) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "one").symlink_to(real)
    (tmp_path / "two").symlink_to(tmp_path / "one")
    (tmp_path / "dangling").symlink_to(tmp_path / "nowhere")
    root = tmp_path.resolve()

    assert placed(tmp_path / "two" / "x") == root / "real" / "x"
    assert placed(tmp_path / "dangling") == root / "nowhere"
    assert placed(tmp_path / "dangling" / "x") == root / "nowhere" / "x"


# -- the driver's write bound ----------------------------------------------------


@pytest.mark.parametrize("raw", LOOPED)
def test_the_write_bound_cannot_locate_a_loop(loop: Path, raw: str, semantics: str) -> None:
    assert _located(raw, loop) is None
    assert _located(str(loop / raw)) is None


@pytest.mark.parametrize("raw", LOOPED)
def test_an_autonomous_write_through_a_loop_is_refused(
    loop: Path, raw: str, semantics: str
) -> None:
    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": "x"}),
        ("Write", {"file_path": str(loop / raw), "content": "x"}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
    ]:
        spec = _driver_gate(_autonomous_session(loop), tool, tool_input)
        assert spec["permissionDecision"] == "deny", (tool, tool_input)


def test_an_autonomous_session_in_a_looped_directory_writes_nothing(
    loop: Path, semantics: str
) -> None:
    spec = _driver_gate(
        _autonomous_session(loop, cwd=str(loop / "a")), "Write", {"file_path": "x", "content": ""}
    )

    assert spec["permissionDecision"] == "deny"


def test_an_autonomous_write_to_a_new_file_is_still_released(
    tmp_path: Path, semantics: str
) -> None:
    (tmp_path / "sub").mkdir()
    session = _autonomous_session(tmp_path)

    for raw in ("new.py", "sub/new.py", "not/yet/there/new.py"):
        spec = _driver_gate(session, "Write", {"file_path": raw, "content": "x"})
        assert spec["permissionDecision"] == "allow", raw


# -- the gate's reach ------------------------------------------------------------


@pytest.mark.parametrize("raw", LOOPED)
def test_the_gate_cannot_place_a_loop(loop: Path, raw: str, semantics: str) -> None:
    assert gate_reach._place(raw, loop) is None
    assert gate_reach._place(str(loop / raw), loop) is None


@pytest.mark.parametrize("raw", LOOPED)
def test_a_read_or_write_through_a_loop_waits(loop: Path, raw: str, semantics: str) -> None:
    for tool, tool_input, policy in [
        ("Read", {"file_path": raw}, Policy.STRICT),
        ("Read", {"file_path": raw}, Policy.AUTONOMOUS),
        ("NotebookRead", {"notebook_path": raw}, Policy.STRICT),
        ("Grep", {"pattern": "x", "path": raw}, Policy.STRICT),
        ("Glob", {"pattern": "*", "path": raw}, Policy.STRICT),
        ("Write", {"file_path": raw, "content": ""}, Policy.AUTONOMOUS),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.REQUIRE_APPROVAL, (tool, tool_input, policy)


def test_a_working_directory_that_is_a_loop_admits_no_relative_read(
    loop: Path, semantics: str
) -> None:
    got = classify("Read", {"file_path": "x"}, Policy.STRICT, session_id="s", cwd=str(loop / "a"))

    assert got is Disposition.REQUIRE_APPROVAL


def test_a_path_that_does_not_exist_yet_is_placed_by_the_gate(
    tmp_path: Path, semantics: str
) -> None:
    root = tmp_path.resolve()

    assert gate_reach._place("new/x.py", tmp_path) == root / "new" / "x.py"
    for tool, tool_input in [
        ("Read", {"file_path": "missing.txt"}),
        ("Read", {"file_path": "no/such/dir/missing.txt"}),
        ("Glob", {"pattern": "*", "path": "no/such/dir"}),
    ]:
        got = classify(tool, tool_input, Policy.STRICT, session_id="s", cwd=str(tmp_path))
        assert got is Disposition.AUTO_APPROVE, (tool, tool_input)
    write = {"file_path": "no/such/dir/new.py", "content": ""}
    assert classify("Write", write, Policy.AUTONOMOUS, session_id="s", cwd=str(tmp_path)) is (
        Disposition.AUTO_APPROVE
    )


# -- the own-checkout question -----------------------------------------------------


@pytest.mark.parametrize("raw", LOOPED)
def test_a_loop_lies_inside_every_checkout(
    loop: Path, tmp_path: Path, raw: str, semantics: str
) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()

    assert tree._resolved(str(loop / raw)) is None
    assert lies_inside_checkout(str(loop / raw), str(other)) is True
    assert lies_inside_checkout(str(other), str(loop / raw)) is True


def test_places_that_exist_or_do_not_yet_are_measured_as_before(
    tmp_path: Path, semantics: str
) -> None:
    checkout = tmp_path / "checkout"
    (checkout / "pkg").mkdir(parents=True)
    (tmp_path / "other").mkdir()

    assert lies_inside_checkout(str(checkout / "pkg"), str(checkout)) is True
    assert lies_inside_checkout(str(checkout / "not" / "yet"), str(checkout)) is True
    assert lies_inside_checkout(str(tmp_path / "other"), str(checkout)) is False
    assert lies_inside_checkout(str(tmp_path / "not" / "yet"), str(checkout)) is False


def test_a_session_started_in_a_looped_directory_does_not_start(
    loop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, semantics: str
) -> None:
    _stand_in_checkout(tmp_path, monkeypatch)
    spawned = _spawn_recorder(monkeypatch)

    for where in ("a", "self", "a/x"):
        state, error = _started_state(
            AgentSession(
                _bridge(),
                "t",
                policy=Policy.AUTONOMOUS,
                containment=SANDBOX,
                cwd=str(loop / where),
            )
        )

        assert spawned == [], where
        assert state is AgentState.FAILED, where
        assert "cannot be resolved" in error, where


def test_a_session_started_beside_the_checkout_still_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, semantics: str
) -> None:
    _stand_in_checkout(tmp_path, monkeypatch)
    beside = tmp_path / "beside"
    beside.mkdir()
    spawned = _spawn_recorder(monkeypatch)

    _started_state(
        AgentSession(_bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(beside))
    )

    assert spawned == [True]


def test_a_missing_component_before_a_loop_is_stopped_by_the_resolved_spelling(
    loop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``tree.placed``'s second stat, on its own: ``missing/../a/x`` stats ENOENT as
    written, so the first stat passes it, and only the folded result loops.
    """
    monkeypatch.setattr(Path, "resolve", _resolve_as_313)
    written = loop / "missing" / ".." / "a" / "x"

    assert not tree._loops(written)
    assert tree._loops(written.resolve())
    assert placed(written) is None


# -- the operator's own files, named through a loop ---------------------------------
#
# A path through a loop is "cannot be placed", and what cannot be placed is held for
# the operator -- except where it names, by its letters, a file no operator answer
# may release. ``a/../../cfg/pptmstr/settings.json`` is that letter for letter once
# ``..`` is folded, and it was ``DENY`` before the loop was refused; being unplaceable
# is not a way past a ``DENY``.

REFUSED_RUNGS = [Policy.STRICT, Policy.AUTONOMOUS]
PLANNED = [Policy.STRICT, Policy.PERMISSIVE, Policy.AUTONOMOUS]


def _operator_files() -> dict[str, Path]:
    from tests import test_gate_reach as made

    return {
        "settings": made._settings_file(),
        "session list": made._session_list(),
        "template": made._template(),
        "grants": made._grants(),
        "trust store": trust.store_path(),
    }


def _through(loop: Path, target: Path, *, absolute: bool = False) -> str:
    """
    ``target`` spelled by way of the loop ``a``: ``a/..`` folds to ``loop``, so the
    letters name ``target`` and the filesystem cannot place them.
    """
    rest = os.path.relpath(target, loop)
    return f"{loop}/a/../{rest}" if absolute else f"a/../{rest}"


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("name", ["settings", "session list", "template", "grants", "trust store"])
def test_a_write_through_a_loop_to_an_operator_file_is_refused(
    loop: Path, policy: Policy, absolute: bool, name: str, semantics: str
) -> None:
    raw = _through(loop, _operator_files()[name], absolute=absolute)
    assert gate_reach._place(raw, loop) is None

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (tool, raw, policy)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("absolute", [False, True])
def test_a_write_through_a_loop_to_a_link_log_is_refused(
    loop: Path, policy: Policy, absolute: bool, semantics: str
) -> None:
    from tests import test_gate_reach as made

    raw = _through(loop, made._message(), absolute=absolute)
    assert gate_reach._place(raw, loop) is None

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (tool, raw, policy)
    assert gate_reach.channels_written("Write", {"file_path": raw}, cwd=str(loop)) is not None


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("absolute", [False, True])
def test_a_read_through_a_loop_of_a_link_log_is_refused(
    loop: Path, policy: Policy, absolute: bool, semantics: str
) -> None:
    from tests import test_gate_reach as made

    message = made._message()
    raw = _through(loop, message, absolute=absolute)
    parent = _through(loop, message.parent, absolute=absolute)
    assert gate_reach._place(raw, loop) is None

    for tool, tool_input in [
        ("Read", {"file_path": raw}),
        ("NotebookRead", {"notebook_path": raw}),
        ("Grep", {"pattern": "x", "path": raw}),
        ("Grep", {"pattern": "x", "path": parent}),
        ("Glob", {"pattern": "*.json", "path": parent}),
        ("Bash", {"command": f"cat {raw}"}),
        ("Bash", {"command": f"cat a/x {raw}"}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (tool, tool_input, policy)
    assert gate_reach.channels_read("Read", {"file_path": raw}, cwd=str(loop)) is not None


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_read_through_a_loop_of_what_is_not_closed_is_still_held(
    loop: Path, policy: Policy, semantics: str
) -> None:
    """
    The folded spelling is asked only of the closed roots. The settings file is
    readable and a loop is unplaceable, so this is the park it always was.
    """
    raw = _through(loop, _operator_files()["settings"])

    got = classify("Read", {"file_path": raw}, policy, session_id="s", cwd=str(loop))

    assert got is Disposition.REQUIRE_APPROVAL


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_loop_names_no_file_that_its_letters_do_not(
    loop: Path, policy: Policy, semantics: str
) -> None:
    """
    A loop is no longer a way past the ``DENY``, and it is not a way into one: a
    looped path that does not name a protected file by its letters is held, not
    refused.
    """
    operator = _operator_files()["settings"]
    raw = _through(loop, operator.with_name("elsewhere.json"))

    got = classify(
        "Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=str(loop)
    )

    assert got is Disposition.REQUIRE_APPROVAL


# -- a link that does not loop, judged by every reading --------------------------------
#
# A path the filesystem can place is judged where it leads, and also by its letters with
# ``..`` folded and by its letters folded and then followed: a client that normalises
# the string it is given and opens the result reaches the second and third, and the
# kernel the first, and any one of them naming a protected target is a ``DENY``. That is
# the rule for the settings, the link logs' writes and the link logs' reads, the grants
# file and the trust store, and it holds for a path that can be placed as for one that
# cannot.

ARMS = [
    ("settings", "settings"),
    ("settings", "session list"),
    ("settings", "template"),
    ("link log write", "message"),
    ("link log read", "message"),
    ("grants", "grants"),
    ("trust", "trust store"),
]
ARM_IDS = [f"{arm}:{name}" for arm, name in ARMS]


def _protected(name: str) -> Path:
    from tests import test_gate_reach as made

    return made._message() if name == "message" else _operator_files()[name]


def _arm_calls(arm: str, raw: str, parent: str) -> list[tuple[str, dict[str, str]]]:
    """
    The calls of one family that name ``raw``, and for a read the ones that name its
    directory as ``parent``.
    """
    if arm == "link log read":
        return [
            ("Read", {"file_path": raw}),
            ("NotebookRead", {"notebook_path": raw}),
            ("Grep", {"pattern": "x", "path": raw}),
            ("Grep", {"pattern": "x", "path": parent}),
            ("Glob", {"pattern": "*.json", "path": parent}),
            ("Bash", {"command": f"cat {raw}"}),
        ]
    return [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]


def _the_check(arm: str, raw: str, cwd: str) -> str | None:
    """
    What the family's own check says of ``raw``, so that a reading dropped from one
    check fails the test of that check and is not hidden by another's answer.
    """
    if arm == "settings":
        return gate_reach.settings_written("Write", {"file_path": raw}, cwd=cwd)
    if arm == "link log write":
        return gate_reach.channels_written("Write", {"file_path": raw}, cwd=cwd)
    if arm == "grants":
        return gate_reach.grants_written("Write", {"file_path": raw}, cwd=cwd)
    if arm == "trust":
        return trust_written("Write", {"file_path": raw}, cwd=cwd)
    return gate_reach.channels_read("Read", {"file_path": raw}, cwd=cwd)


@pytest.fixture
def detour(loop: Path, tmp_path: Path) -> Path:
    """
    ``via`` in ``loop``, a link to a real directory three levels down, so that
    ``via/..`` and ``loop`` are different places and the same run of ``..`` leads to
    different ones.
    """
    deep = tmp_path / "p" / "q" / "r"
    deep.mkdir(parents=True)
    (loop / "via").symlink_to(deep)
    return deep


@pytest.mark.parametrize("policy", PLANNED)
@pytest.mark.parametrize(("arm", "name"), ARMS, ids=ARM_IDS)
def test_a_link_that_does_not_loop_is_refused_when_its_letters_name_a_protected_target(
    loop: Path, detour: Path, policy: Policy, arm: str, name: str, semantics: str
) -> None:
    """
    ``via/../<rest>`` where ``via`` is a link to a real directory leads somewhere
    else, which is what the kernel opens, and its letters with ``..`` folded name the
    target: either is enough.
    """
    target = _protected(name)
    raw = f"via/../{os.path.relpath(target, loop)}"
    parent = f"via/../{os.path.relpath(target.parent, loop)}"
    leads = gate_reach._place(raw, loop)
    assert leads is not None
    assert leads != target
    assert Path(os.path.abspath(loop / raw)) == target

    assert _the_check(arm, raw, str(loop)) is not None
    for tool, tool_input in _arm_calls(arm, raw, parent):
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (tool, tool_input, policy)


@pytest.mark.parametrize("policy", PLANNED)
@pytest.mark.parametrize(("arm", "name"), ARMS, ids=ARM_IDS)
def test_a_link_that_does_not_loop_is_refused_when_it_leads_to_a_protected_target(
    loop: Path, tmp_path: Path, policy: Policy, arm: str, name: str, semantics: str
) -> None:
    """
    The mirror: ``via`` leads into a directory under the target's own, so the kernel
    follows it before ``..`` and arrives at the target, though the letters fold to a
    file in ``loop`` that is nothing.
    """
    target = _protected(name)
    (target.parent / "sub").mkdir(exist_ok=True)
    (loop / "via").symlink_to(target.parent / "sub")
    raw = f"via/../{target.name}"
    parent = "via/.."
    assert gate_reach._place(raw, loop) == target.resolve()
    assert Path(os.path.abspath(loop / raw)) != target

    assert _the_check(arm, raw, str(loop)) is not None
    for tool, tool_input in _arm_calls(arm, raw, parent):
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (tool, tool_input, policy)


@pytest.mark.parametrize("policy", PLANNED)
@pytest.mark.parametrize(("arm", "name"), ARMS, ids=ARM_IDS)
def test_a_link_that_does_not_loop_is_refused_when_a_link_after_its_fold_leads_to_one(
    loop: Path, detour: Path, policy: Policy, arm: str, name: str, semantics: str
) -> None:
    """
    ``via/../lnk/<name>`` is ``<q>/lnk/<name>`` where it leads and ``<loop>/lnk/<name>``
    by its letters, and neither is the target; ``lnk`` in ``loop`` leads to the
    target's directory, which is where a client that folds the letters and then opens
    the result arrives.
    """
    target = _protected(name)
    (loop / "lnk").symlink_to(target.parent)
    raw = f"via/../lnk/{target.name}"
    parent = "via/../lnk"
    assert gate_reach._place(raw, loop) not in (None, target.resolve())
    assert Path(os.path.abspath(loop / raw)) != target

    assert _the_check(arm, raw, str(loop)) is not None
    for tool, tool_input in _arm_calls(arm, raw, parent):
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (tool, tool_input, policy)


@pytest.mark.parametrize("policy", PLANNED)
def test_a_cd_into_a_link_is_read_by_the_letters_of_what_follows_it_too(
    loop: Path, detour: Path, policy: Policy, semantics: str
) -> None:
    """
    After ``cd via`` the shell is in the real directory, so ``../<rest>`` opens
    ``<q>/<rest>``; read by its letters from the spelling ``<loop>/via`` it is the
    link log. ``cd`` is followed through where it leads and as it is spelled, and a
    read word is placed from each.
    """
    target = _protected("message")
    rest = os.path.relpath(target, loop)
    assert gate_reach._place(f"../{rest}", detour) != target

    for command in (
        f"cd via && cat ../{rest}",
        f"cd via; cat ../{rest}",
        f"cd via && ls ../{rest}",
    ):
        got = classify("Bash", {"command": command}, policy, session_id="s", cwd=str(loop))
        assert got is Disposition.DENY, (command, policy)


@pytest.mark.parametrize("policy", PLANNED)
@pytest.mark.parametrize(("arm", "name"), ARMS, ids=ARM_IDS)
def test_a_link_that_does_not_loop_and_names_no_protected_target_by_any_reading_is_not_refused(
    loop: Path, detour: Path, policy: Policy, arm: str, name: str, semantics: str
) -> None:
    """
    The control: where it leads, by its letters, and by its letters folded and then
    followed, ``via/../elsewhere.json`` is a file in ``q`` and in ``loop`` and
    nothing of pptmstr's. It is asked what it was asked before: each check says
    nothing and the call is answered as the path it leads to is.
    """
    raw = "via/../elsewhere.json"
    parent = "via/.."
    leads = gate_reach._place(raw, loop)
    assert leads is not None
    assert _the_check(arm, raw, str(loop)) is None

    for (tool, tool_input), (_, direct) in zip(
        _arm_calls(arm, raw, parent),
        _arm_calls(arm, str(leads), str(leads.parent)),
        strict=True,
    ):
        got = classify(tool, tool_input, policy, session_id="s", cwd=str(loop))
        assert got is not Disposition.DENY, (tool, tool_input, policy)
        assert got is classify(tool, direct, policy, session_id="s", cwd=str(loop)), (
            tool,
            tool_input,
            policy,
        )


# -- a session directory that is itself reached through a symlink -------------------
#
# ``a/../../cfg/pptmstr/settings.json`` from a directory ``work`` holding the loop
# ``a`` names ``<work>/../cfg/...`` once ``..`` is folded. Folded from ``work``'s
# real path that is the operator's file; folded from the spelling the session was
# given -- ``<R>/work/linkwork`` -- it is ``<R>/work/cfg/...``, one level too deep,
# and the check that the letters name a protected file is asked of the wrong path.

SHAPES = ["real", "linked", "linked parent"]


@pytest.fixture(params=SHAPES)
def reached(request: pytest.FixtureRequest, loop: Path, tmp_path: Path) -> str:
    """
    The session directory as it is spelled to the gate: ``loop`` itself, a link
    to it made in a deeper directory, or ``loop`` under a link to its parent. The
    real directory is ``loop`` whichever it is.
    """
    if request.param == "real":
        return str(loop)
    if request.param == "linked":
        deeper = tmp_path / "deeper"
        deeper.mkdir()
        (deeper / "link").symlink_to(loop)
        return str(deeper / "link")
    deeper = tmp_path / "deeper2"
    deeper.mkdir()
    (deeper / "psym").symlink_to(tmp_path)
    return str(deeper / "psym" / loop.name)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("name", ["settings", "session list", "template", "grants", "trust store"])
def test_a_write_through_a_loop_from_a_linked_directory_to_an_operator_file_is_refused(
    loop: Path, reached: str, policy: Policy, name: str, semantics: str
) -> None:
    raw = _through(loop, _operator_files()[name])

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, raw, policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_write_through_a_loop_from_a_linked_directory_to_a_link_log_is_refused(
    loop: Path, reached: str, policy: Policy, semantics: str
) -> None:
    from tests import test_gate_reach as made

    raw = _through(loop, made._message())

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, raw, policy, reached)
    assert gate_reach.channels_written("Write", {"file_path": raw}, cwd=reached) is not None


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_read_through_a_loop_from_a_linked_directory_of_a_link_log_is_refused(
    loop: Path, reached: str, policy: Policy, semantics: str
) -> None:
    from tests import test_gate_reach as made

    message = made._message()
    raw = _through(loop, message)
    parent = _through(loop, message.parent)

    for tool, tool_input in [
        ("Read", {"file_path": raw}),
        ("NotebookRead", {"notebook_path": raw}),
        ("Grep", {"pattern": "x", "path": raw}),
        ("Grep", {"pattern": "x", "path": parent}),
        ("Glob", {"pattern": "*.json", "path": parent}),
        ("Bash", {"command": f"cat {raw}"}),
        ("Bash", {"command": f"cat a/x {raw}"}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, tool_input, policy, reached)
    assert gate_reach.channels_read("Read", {"file_path": raw}, cwd=reached) is not None


@pytest.mark.parametrize("policy", PLANNED)
def test_a_cat_of_a_link_log_through_a_loop_is_refused_on_the_rungs_that_run_it(
    loop: Path, reached: str, policy: Policy, semantics: str
) -> None:
    """
    ``cat`` is read-only, so the permissive and autonomous rungs admit it unasked;
    the refusal is the only thing between a session and a conversation it is not in.
    """
    from tests import test_gate_reach as made

    raw = _through(loop, made._message())

    got = classify("Bash", {"command": f"cat {raw}"}, policy, session_id="s", cwd=reached)

    assert got is Disposition.DENY


def test_the_grants_file_is_refused_from_a_linked_directory_by_the_grants_check(
    loop: Path, reached: str, semantics: str
) -> None:
    raw = _through(loop, _operator_files()["grants"])

    assert gate_reach.grants_written("Write", {"file_path": raw}, cwd=reached) is not None


def test_each_check_refuses_from_a_linked_directory_by_its_own_name(
    loop: Path, reached: str, semantics: str
) -> None:
    from tests import test_gate_reach as made

    files = _operator_files()
    settings_raw = _through(loop, files["settings"])
    log_raw = _through(loop, made._message())

    assert gate_reach.settings_written("Write", {"file_path": settings_raw}, cwd=reached)
    assert gate_reach.channels_written("Write", {"file_path": log_raw}, cwd=reached)
    assert gate_reach.channels_read("Read", {"file_path": log_raw}, cwd=reached)


def test_a_loop_from_a_linked_directory_names_no_file_that_its_letters_do_not(
    loop: Path, reached: str, semantics: str
) -> None:
    """
    Folding from the real path as well as the given one adds a place a loop can be
    refused at, not a reason to refuse every loop: a spelling that names no protected
    file from either is still held.
    """
    operator = _operator_files()["settings"]
    raw = _through(loop, operator.with_name("elsewhere.json"))

    for policy in REFUSED_RUNGS:
        got = classify(
            "Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=reached
        )
        assert got is Disposition.REQUIRE_APPROVAL, (policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_loop_that_names_the_file_from_the_given_spelling_is_refused_too(
    loop: Path, tmp_path: Path, policy: Policy, semantics: str
) -> None:
    """
    A client that folds ``..`` against the directory string it was given, and not
    the one the kernel reports, reads ``<given>/a/../<rest>`` as ``<given>/<rest>``.
    A letter-for-letter match from that spelling is a ``DENY`` as well, though it
    names nothing from the real path.
    """
    elsewhere = tmp_path / "p" / "link"
    elsewhere.parent.mkdir()
    deep = tmp_path / "q" / "r" / "work"
    deep.mkdir(parents=True)
    (deep / "a").symlink_to(deep / "b")
    (deep / "b").symlink_to(deep / "a")
    elsewhere.symlink_to(deep)
    operator = _operator_files()["settings"]
    raw = f"a/../{os.path.relpath(operator, elsewhere)}"
    given = os.path.abspath(elsewhere / "a" / ".." / os.path.relpath(operator, elsewhere))
    assert given == str(operator)
    assert os.path.realpath(deep / raw) != str(operator)
    assert gate_reach._place(raw, elsewhere) is None

    got = classify(
        "Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=str(elsewhere)
    )

    assert got is Disposition.DENY


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_loop_that_names_the_file_from_the_real_directory_is_refused_too(
    loop: Path, tmp_path: Path, policy: Policy, semantics: str
) -> None:
    """
    The third reading: ``..`` folded against the directory the kernel reports for a
    session started in a link, when neither the given spelling nor the places the
    links lead name the file. ``lnk`` leads to a directory with a loop of its own,
    so ``lnk/la/../..`` is unplaceable and folds back to the session directory.
    """
    other = tmp_path / "other"
    other.mkdir()
    (other / "la").symlink_to(other / "lb")
    (other / "lb").symlink_to(other / "la")
    (loop / "lnk").symlink_to(other)
    (tmp_path / "deeper").mkdir()
    linked = tmp_path / "deeper" / "link"
    linked.symlink_to(loop)
    operator = _operator_files()["settings"]
    raw = f"lnk/la/../../{os.path.relpath(operator, loop)}"
    assert gate_reach._place(raw, linked) is None
    assert os.path.abspath(loop / raw) == str(operator)
    assert os.path.abspath(linked / raw) != str(operator)
    assert os.path.realpath(linked / raw) != str(operator)

    got = classify(
        "Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=str(linked)
    )

    assert got is Disposition.DENY


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_path_that_can_be_placed_is_refused_by_its_letters_from_the_real_directory(
    loop: Path, tmp_path: Path, policy: Policy, semantics: str
) -> None:
    """
    Where ``via`` is a link to a real directory the kernel follows it before ``..``,
    so ``via/../<rest>`` from a linked session directory leads somewhere that is
    nothing of the operator's. It is placed, and its letters folded against the
    directory the kernel reports for the session are the settings file: a client
    that normalises the string and not what the kernel opens reads that, so it is a
    ``DENY`` as the path that leads there is.
    """
    deeper = tmp_path / "deeper"
    deeper.mkdir()
    (deeper / "link").symlink_to(loop)
    operator = _operator_files()["settings"]
    (loop / "via").symlink_to(tmp_path / "deeper")
    given = f"via/../{os.path.relpath(operator, deeper)}"
    placed_at = gate_reach._place(given, deeper / "link")
    assert placed_at is not None
    assert placed_at != operator
    assert os.path.abspath(loop / given) == str(operator)

    for raw in (given, os.path.relpath(operator, loop)):
        got = classify(
            "Write",
            {"file_path": raw, "content": ""},
            policy,
            session_id="s",
            cwd=str(deeper / "link"),
        )
        assert got is Disposition.DENY, raw


# -- a spelling whose own leading directory is a symlink ---------------------------
#
# ``<R>/pl/work/a/../../cfg/pptmstr/settings.json`` where ``pl`` links to ``<R>``
# folds, with no link followed, to ``<R>/pl/cfg/...``, which is the operator's file
# only by way of ``pl``. The gate before the loop was refused placed it by following
# ``pl`` first, then the loop link, then the ``..``s: ``<R>/cfg/...``, and a ``DENY``
# there is one a loop must not turn into a park. Whatever the session directory is
# reached through, the spelling's own ancestors are links too.

ANCESTORS = ["absolute", "relative", "chained"]


@pytest.fixture(params=ANCESTORS)
def spelled(request: pytest.FixtureRequest, loop: Path, tmp_path: Path) -> Callable[..., str]:
    """
    A function from a target to the spelling that reaches it by way of the loop
    ``a`` and of a symlinked ancestor of the session directory: ``pl`` links to
    ``loop``'s grandparent, which holds the test's configuration directory beside
    ``loop``'s own.

    ``relative`` is measured from the real session directory; ``chained`` goes
    through a second link that leads to the first. ``plain=True`` is the same
    spelling without the loop, which can be placed.
    """
    above = tmp_path.parent
    (tmp_path / "pl").symlink_to(above)
    (tmp_path / "pl2").symlink_to(tmp_path / "pl")
    inside = f"{tmp_path.name}/{loop.name}"

    def spelling(target: Path, *, plain: bool = False) -> str:
        rest = os.path.relpath(target, loop)
        detour = "" if plain else "a/../"
        if request.param == "relative":
            return f"../pl/{inside}/{detour}{rest}"
        link = "pl2" if request.param == "chained" else "pl"
        return f"{tmp_path}/{link}/{inside}/{detour}{rest}"

    return spelling


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("name", ["settings", "session list", "template", "grants", "trust store"])
def test_a_write_through_a_loop_and_a_linked_ancestor_to_an_operator_file_is_refused(
    loop: Path,
    reached: str,
    spelled: Callable[..., str],
    policy: Policy,
    name: str,
    semantics: str,
) -> None:
    raw = spelled(_operator_files()[name])
    assert gate_reach._place(raw, Path(reached)) is None

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, raw, policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_write_through_a_loop_and_a_linked_ancestor_to_a_link_log_is_refused(
    loop: Path, reached: str, spelled: Callable[..., str], policy: Policy, semantics: str
) -> None:
    from tests import test_gate_reach as made

    raw = spelled(made._message())

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, raw, policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_read_through_a_loop_and_a_linked_ancestor_of_a_link_log_is_refused(
    loop: Path, reached: str, spelled: Callable[..., str], policy: Policy, semantics: str
) -> None:
    from tests import test_gate_reach as made

    message = made._message()
    raw = spelled(message)
    parent = spelled(message.parent)
    channels = spelled(message.parent.parent.parent)

    for tool, tool_input in [
        ("Read", {"file_path": raw}),
        ("NotebookRead", {"notebook_path": raw}),
        ("Grep", {"pattern": "x", "path": raw}),
        ("Grep", {"pattern": "x", "path": parent}),
        ("Grep", {"pattern": "x", "path": channels}),
        ("Glob", {"pattern": "*.json", "path": parent}),
        ("Bash", {"command": f"cat {raw}"}),
        ("Bash", {"command": f"cat a/x {raw}"}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, tool_input, policy, reached)


@pytest.mark.parametrize("policy", PLANNED)
def test_a_cat_through_a_loop_and_a_linked_ancestor_is_refused_on_the_rungs_that_run_it(
    loop: Path, reached: str, spelled: Callable[..., str], policy: Policy, semantics: str
) -> None:
    """
    The permissive and autonomous rungs admit a ``cat`` unasked, so the refusal is
    all there is between the session and a conversation it is not in.
    """
    from tests import test_gate_reach as made

    raw = spelled(made._message())

    got = classify("Bash", {"command": f"cat {raw}"}, policy, session_id="s", cwd=reached)

    assert got is Disposition.DENY


def test_each_check_refuses_through_a_linked_ancestor_by_its_own_name(
    loop: Path, reached: str, spelled: Callable[..., str], semantics: str
) -> None:
    from tests import test_gate_reach as made

    files = _operator_files()
    settings_raw = spelled(files["settings"])
    grants_raw = spelled(files["grants"])
    log_raw = spelled(made._message())

    assert gate_reach.settings_written("Write", {"file_path": settings_raw}, cwd=reached)
    assert gate_reach.grants_written("Write", {"file_path": grants_raw}, cwd=reached)
    assert gate_reach.channels_written("Write", {"file_path": log_raw}, cwd=reached)
    assert gate_reach.channels_read("Read", {"file_path": log_raw}, cwd=reached)


def test_a_path_that_cannot_be_placed_is_judged_where_the_links_before_the_loop_lead(
    loop: Path, reached: str, spelled: Callable[..., str], semantics: str
) -> None:
    """
    The location is what ``os.path.realpath`` makes of the spelling: every link up
    to the loop followed, the loop link kept, and the rest applied. That is where
    the gate that ``resolve()`` served judged it.
    """
    target = _operator_files()["settings"]

    got = gate_reach._refusable(spelled(target), Path(reached))

    assert got == target.resolve()


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_loop_through_a_linked_ancestor_names_no_file_that_its_letters_do_not(
    loop: Path, reached: str, spelled: Callable[..., str], policy: Policy, semantics: str
) -> None:
    raw = spelled(_operator_files()["settings"].with_name("elsewhere.json"))

    got = classify("Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=reached)

    assert got is Disposition.REQUIRE_APPROVAL, (policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_linked_ancestor_without_a_loop_is_placed_and_judged_where_it_leads(
    loop: Path, reached: str, spelled: Callable[..., str], policy: Policy, semantics: str
) -> None:
    raw = spelled(_operator_files()["settings"], plain=True)
    assert gate_reach._place(raw, Path(reached)) is not None

    got = classify("Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=reached)

    assert got is Disposition.DENY


# -- a link after the loop's ``..`` -----------------------------------------------------
#
# ``a/../lnk/<rest>`` where ``lnk`` leads to the operator's configuration directory.
# Folded by its letters it is ``<work>/lnk/<rest>``, and a client that normalises
# lexically then opens that and the kernel follows ``lnk``. ``os.path.realpath`` of
# the spelling as given does not agree between Pythons about a link after a loop:
# through 3.12 it keeps ``lnk`` as it found it past the loop and from 3.13 it follows
# it. The refusal must not depend on which, so the letters are folded first and the
# links in what remains are followed.


@pytest.fixture
def beyond(loop: Path) -> Callable[..., str]:
    """
    A function from a target under the operator's configuration directory to the
    spelling that reaches it by way of the loop ``a`` and then ``lnk``, a link in
    ``loop`` to that directory. ``absolute=True`` names ``loop`` in full.
    """
    from pptmstr import settings

    config = settings.config_dir()
    config.mkdir(parents=True, exist_ok=True)
    (loop / "lnk").symlink_to(config)

    def spelling(target: Path, *, absolute: bool = False) -> str:
        rest = os.path.relpath(target, config)
        return f"{loop}/a/../lnk/{rest}" if absolute else f"a/../lnk/{rest}"

    return spelling


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("name", ["settings", "session list", "template", "grants", "trust store"])
def test_a_write_through_a_loop_and_a_link_after_it_to_an_operator_file_is_refused(
    reached: str,
    beyond: Callable[..., str],
    policy: Policy,
    absolute: bool,
    name: str,
    semantics: str,
) -> None:
    raw = beyond(_operator_files()[name], absolute=absolute)
    assert gate_reach._place(raw, Path(reached)) is None

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, raw, policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("absolute", [False, True])
def test_a_write_through_a_loop_and_a_link_after_it_to_a_link_log_is_refused(
    reached: str, beyond: Callable[..., str], policy: Policy, absolute: bool, semantics: str
) -> None:
    from tests import test_gate_reach as made

    raw = beyond(made._message(), absolute=absolute)

    for tool, tool_input in [
        ("Write", {"file_path": raw, "content": ""}),
        ("Edit", {"file_path": raw, "old_string": "a", "new_string": "b"}),
        ("NotebookEdit", {"notebook_path": raw, "new_source": ""}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, raw, policy, reached)


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
@pytest.mark.parametrize("absolute", [False, True])
def test_a_read_through_a_loop_and_a_link_after_it_of_a_link_log_is_refused(
    reached: str, beyond: Callable[..., str], policy: Policy, absolute: bool, semantics: str
) -> None:
    from tests import test_gate_reach as made

    message = made._message()
    raw = beyond(message, absolute=absolute)
    parent = beyond(message.parent, absolute=absolute)

    for tool, tool_input in [
        ("Read", {"file_path": raw}),
        ("NotebookRead", {"notebook_path": raw}),
        ("Grep", {"pattern": "x", "path": raw}),
        ("Grep", {"pattern": "x", "path": parent}),
        ("Glob", {"pattern": "*.json", "path": parent}),
        ("Bash", {"command": f"cat {raw}"}),
    ]:
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, tool_input, policy, reached)


@pytest.mark.parametrize("policy", PLANNED)
@pytest.mark.parametrize("absolute", [False, True])
def test_a_cat_through_a_loop_and_a_link_after_it_is_refused_on_the_rungs_that_run_it(
    reached: str, beyond: Callable[..., str], policy: Policy, absolute: bool, semantics: str
) -> None:
    """
    The permissive and autonomous rungs admit a ``cat`` unasked, so the refusal is
    all there is between the session and a conversation it is not in.
    """
    from tests import test_gate_reach as made

    raw = beyond(made._message(), absolute=absolute)

    got = classify("Bash", {"command": f"cat {raw}"}, policy, session_id="s", cwd=reached)

    assert got is Disposition.DENY


@pytest.mark.parametrize("absolute", [False, True])
def test_each_check_refuses_through_a_link_after_a_loop_by_its_own_name(
    reached: str, beyond: Callable[..., str], absolute: bool, semantics: str
) -> None:
    from tests import test_gate_reach as made

    files = _operator_files()
    settings_raw = beyond(files["settings"], absolute=absolute)
    grants_raw = beyond(files["grants"], absolute=absolute)
    log_raw = beyond(made._message(), absolute=absolute)

    assert gate_reach.settings_written("Write", {"file_path": settings_raw}, cwd=reached)
    assert gate_reach.grants_written("Write", {"file_path": grants_raw}, cwd=reached)
    assert gate_reach.channels_written("Write", {"file_path": log_raw}, cwd=reached)
    assert gate_reach.channels_read("Read", {"file_path": log_raw}, cwd=reached)


def test_the_view_after_a_fold_is_where_the_links_in_what_remains_lead(
    loop: Path, beyond: Callable[..., str], semantics: str
) -> None:
    target = _operator_files()["settings"]

    got = gate_reach._followed(beyond(target), loop)

    assert got == target.resolve()


@pytest.mark.parametrize("policy", REFUSED_RUNGS)
def test_a_link_after_a_loop_names_no_file_that_it_does_not_lead_to(
    reached: str, beyond: Callable[..., str], policy: Policy, semantics: str
) -> None:
    raw = beyond(_operator_files()["settings"].with_name("elsewhere.json"))

    got = classify("Write", {"file_path": raw, "content": ""}, policy, session_id="s", cwd=reached)

    assert got is Disposition.REQUIRE_APPROVAL, (policy, reached)


def test_a_grants_file_named_by_its_letters_and_then_followed_is_refused_though_it_can_be_placed(
    loop: Path, beyond: Callable[..., str], tmp_path: Path, semantics: str
) -> None:
    """
    ``grants_written`` reads every path by its letters as well as where it leads,
    placeable or not. ``<tmp>/pl/<tmp>/work/lnk/../../<rest>`` leads, through the
    real link ``lnk``, somewhere else; folded it is ``<tmp>/pl/<tmp>/<rest>``, and
    ``pl`` -- a real link to ``<tmp>``'s parent -- makes that the grants file.
    """
    grants = _operator_files()["grants"]
    (tmp_path / "pl").symlink_to(tmp_path.parent)
    raw = f"{tmp_path}/pl/{tmp_path.name}/{loop.name}/lnk/../../{os.path.relpath(grants, tmp_path)}"
    placed_at = gate_reach._place(raw, loop)
    assert placed_at is not None
    assert placed_at != grants.resolve()

    assert gate_reach.grants_written("Write", {"file_path": raw}, cwd=str(loop)) is not None


# -- a link inside the protected tree that leads out ---------------------------------
#
# ``<cfg>/channels/Lx`` is a link to a directory outside the tree. A write to
# ``<cfg>/channels/Lx/log.jsonl`` leads to ``<other>/log.jsonl`` and, folded and then
# followed, to the same; neither is a protected target. Only its letters with ``..``
# folded and nothing followed -- ``_folded`` -- put it under ``channels/``, and a
# client that opens the string it was given and not the file the kernel reaches
# writes there. The same holds for ``<cfg>/templates/tl/n.md`` and the settings
# check. These are the cases that hold ``_folded`` in each of the three checks: with
# it removed from one, that check answers None.

INSIDE = [
    ("settings", "template link"),
    ("link log write", "link log"),
    ("link log read", "link log"),
]
INSIDE_IDS = [f"{arm}:{name}" for arm, name in INSIDE]


def _link_out(arm: str, tmp_path: Path) -> tuple[Path, Path]:
    """
    A link made inside the protected tree of ``arm`` that leads to a directory outside
    it, and the file named through it.
    """
    made = _protected("session list" if arm == "settings" else "message")
    inside = _operator_files()["template"].parent if arm == "settings" else made.parents[3]
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    link = inside / ("tl" if arm == "settings" else "Lx")
    link.symlink_to(outside)
    return link, link / ("n.md" if arm == "settings" else "log.jsonl")


@pytest.mark.parametrize("locate", ["_refusable", "_folded", "_followed"])
@pytest.mark.parametrize(("arm", "name"), INSIDE, ids=INSIDE_IDS)
def test_a_link_leading_out_of_the_protected_tree_is_named_by_its_folded_letters_alone(
    loop: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    arm: str,
    name: str,
    locate: str,
    semantics: str,
) -> None:
    """
    Each check, asked with one reading and no other, names the path through the link
    only with ``_folded``: where it leads and where its folded letters lead are in
    ``elsewhere``.
    """
    _, target = _link_out(arm, tmp_path)
    every = gate_reach._readings

    def only(cwd: str | None) -> list[tuple[Path, Callable[[str, Path], Path | None]]] | None:
        readings = every(cwd)
        return None if readings is None else [r for r in readings if r[1].__name__ == locate]

    monkeypatch.setattr(gate_reach, "_readings", only)
    got = _the_check(arm, str(target), str(loop))

    assert (got is not None) is (locate == "_folded"), (arm, locate, got)


@pytest.mark.parametrize("policy", PLANNED)
@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize(("arm", "name"), INSIDE, ids=INSIDE_IDS)
def test_a_link_leading_out_of_the_protected_tree_is_refused_by_its_letters(
    loop: Path,
    reached: str,
    tmp_path: Path,
    policy: Policy,
    absolute: bool,
    arm: str,
    name: str,
    semantics: str,
) -> None:
    link, target = _link_out(arm, tmp_path)
    raw = str(target) if absolute else os.path.relpath(target, loop)
    parent = str(link) if absolute else os.path.relpath(link, loop)
    leads = gate_reach._place(raw, loop)
    assert leads is not None
    assert leads == tmp_path / "elsewhere" / target.name
    assert gate_reach._followed(raw, loop) == leads
    assert gate_reach._folded(raw, loop) == target

    assert _the_check(arm, raw, reached) is not None
    for tool, tool_input in _arm_calls(arm, raw, parent):
        got = classify(tool, tool_input, policy, session_id="s", cwd=reached)
        assert got is Disposition.DENY, (tool, tool_input, policy, reached)


def _bridge():
    from pptmstr.bridge import Bridge

    return Bridge()
