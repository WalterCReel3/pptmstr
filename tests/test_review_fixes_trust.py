"""
The review's trust and gate findings on the fix branch (fxR findings 2, 3 and 6).

- **2.** The gate measures a write to the operator's settings, session list, team
  templates and a session's grants file by what the target is, as it measures the
  trust store (``gate.reach.names_file``): a name differing only in case, which a
  case-folding filesystem (APFS) opens as the file, is refused.
- **3.** New Task's screen, the press, the spawn and an agent's request ask about the
  same own trees (``region.own_trees``), so a pptmstr running from a linked worktree
  has its repository's main checkout among them at all four.
- **6.** A region that is or holds pptmstr's configuration directory says so, naming
  what is kept there, wherever ``XDG_CONFIG_HOME`` puts it; trust lifts it.

Real directories and real git under ``tmp_path``. The configuration directory is the
suite's redirected one, or one under ``tmp_path`` the test names, never the operator's.
"""

# The fixtures are imported from the request path's tests and taken by name.
# ruff: noqa: F811

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, driver, region, settings, trust
from pptmstr.bridge import Bridge
from pptmstr.gate import reach
from pptmstr.gate.policy import Policy
from pptmstr.model import (
    HoldKind,
    InPlace,
    RequestHeld,
    SensitiveCase,
    SensitiveKind,
    TrustDirectory,
)
from pptmstr.ui import launcher
from tests.test_new_task_trust import (
    _contained_spec,
    _draft,
    _pressed,
    _spawned,
    trust_landed,
)
from tests.test_spinoff_in_place import here, project, steward  # noqa: F401 - fixtures by name
from tests.test_spinoff_plan import (  # noqa: F401 - an autouse fixture, used by being here
    _hermetic_git,
    _state,
    git,
    park,
)

# -- finding 2: the operator's files, in any case -------------------------------------


def _config() -> Path:
    return Path(os.path.abspath(settings.config_dir()))


def _settings_target(spelling: str) -> Path:
    return _config() / spelling


def _grants_target(spelling: str) -> Path:
    return _config() / "sessions" / "sess-someone" / spelling


# Each spelling names, on a case-folding filesystem, a file the gate refuses every
# session's write to; the arm that says why.
CASE_VARIANTS = [
    pytest.param(_settings_target, "Settings.json", reach.settings_written, id="Settings.json"),
    pytest.param(_settings_target, "SETTINGS.JSON", reach.settings_written, id="SETTINGS.JSON"),
    pytest.param(_settings_target, "Sessions.json", reach.settings_written, id="Sessions.json"),
    pytest.param(_grants_target, "Grants.json", reach.grants_written, id="Grants.json"),
    pytest.param(_grants_target, "GRANTS.JSON", reach.grants_written, id="GRANTS.JSON"),
]


@pytest.mark.parametrize(("target", "spelling", "arm"), CASE_VARIANTS)
@pytest.mark.parametrize("policy", list(Policy))
def test_a_case_variant_write_to_an_operator_file_is_refused_at_every_rung(
    target: object, spelling: str, arm: object, policy: Policy, tmp_path: Path
) -> None:
    """
    Through the real hook, at every rung: on APFS ``Settings.json`` opens
    ``settings.json``, and ``Grants.json`` a session's grants, so a session whose
    directory holds the configuration directory would admit a connector or grant
    itself a command. Each is denied with its file's reason. The real files exist,
    as they do on a machine that has run pptmstr.
    """
    from tests.test_driver import _gate

    assert callable(target) and callable(arm)
    for real in (_settings_target("settings.json"), _grants_target("grants.json")):
        real.parent.mkdir(parents=True, exist_ok=True)
        real.write_text("{}")
    (_config() / "templates").mkdir(exist_ok=True)
    tool_input = {"file_path": str(target(spelling)), "content": "{}"}
    session = driver.AgentSession(
        Bridge(), task="lead", policy=policy, interactive=True, cwd=str(tmp_path)
    )

    said = arm("Write", tool_input, cwd=str(tmp_path))
    spec = _gate(session, "Write", tool_input)

    assert said is not None
    assert spec["permissionDecision"] == "deny"
    assert said in spec["permissionDecisionReason"]


@pytest.mark.parametrize(
    ("spelled", "arm"),
    [
        ("Sessions/sess-someone/grants.json", reach.grants_written),
        ("SESSIONS/sess-someone/Grants.json", reach.grants_written),
        ("Templates/next.json", reach.settings_written),
    ],
)
def test_a_case_variant_of_a_root_not_made_yet_is_refused(spelled: str, arm: object) -> None:
    """
    The directory is compared by what it is, and below the nearest one that exists,
    case-folded: on a case-folding filesystem creating ``Sessions`` lands on the
    sessions root pptmstr makes later. (Where the root exists, a spelling in another
    case is the same directory only on a filesystem that folds case, which
    ``os.path.samefile`` answers there and this Linux run cannot show.)
    """
    assert callable(arm)
    assert not (_config() / "sessions").exists() and not (_config() / "templates").exists()
    target = _config() / spelled
    assert arm("Write", {"file_path": str(target), "content": "{}"}) is not None


def test_a_spelling_that_folds_onto_the_settings_file_through_a_link_is_refused(
    tmp_path: Path,
) -> None:
    """
    ``<link>/../settings.json`` leads, with the link followed, beside where the link
    points; read with ``..`` folded, as the Write tool opens it, it is the settings
    file. Any reading that names it is a refusal (``reach._readings``), the rule
    tests/test_symlink_loops.py holds for every check.
    """
    config = _config()
    config.mkdir(parents=True, exist_ok=True)
    elsewhere = (tmp_path / "elsewhere" / "deep").resolve()
    elsewhere.mkdir(parents=True)
    (config / "link").symlink_to(elsewhere, target_is_directory=True)
    spelled = f"{config}/link/../settings.json"

    assert reach.settings_written("Write", {"file_path": spelled, "content": "{}"}) is not None


def test_a_hard_link_to_the_settings_file_is_refused(tmp_path: Path) -> None:
    config = _config()
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text("{}")
    linked = tmp_path / "work" / "innocent.json"
    linked.parent.mkdir()
    os.link(config / "settings.json", linked)

    said = reach.settings_written("Write", {"file_path": str(linked), "content": "{}"})
    assert said is not None and "settings file" in said


@pytest.mark.parametrize(
    "spelled",
    ["notes.json", "settings.json.bak", "sessions/sess-someone/notes.json", "grants.json"],
)
def test_other_files_beside_them_are_not_refused_by_these_arms(spelled: str) -> None:
    """
    The comparison is of the file and its directory, not a substring: a neighbour is
    neither the settings nor a grants file. (A file under the sessions root is
    ``records_written``'s to refuse, with its own reason.)
    """
    tool_input = {"file_path": str(_config() / spelled), "content": "{}"}
    assert reach.settings_written("Write", tool_input) is None
    assert reach.grants_written("Write", tool_input) is None


# -- finding 3: one list of pptmstr's own trees ----------------------------------------


@pytest.fixture
def linked_checkout(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    pptmstr running from a linked worktree of ``project``: the checkout the screen,
    the press, the spawn and a request each locate pptmstr by. ``project`` is its
    repository's main checkout.
    """
    linked = (tmp_path / "pptmstr-linked").resolve()
    git(project, "worktree", "add", "-q", "-b", "running", str(linked))
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(linked))
    monkeypatch.setattr(driver, "OWN_CHECKOUT", str(linked))
    monkeypatch.setattr(region, "_OWN_REPOSITORY", {})
    return linked


@pytest.mark.parametrize("where", ["inside", "root"])
def test_new_task_the_press_the_spawn_and_a_request_agree_inside_the_main_checkout(
    where: str,
    linked_checkout: Path,
    project: Path,
    steward: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    pptmstr runs from a linked worktree. A directory inside its repository's main
    checkout, or that checkout itself, reaches no repository below it and lies in none
    of the linked worktree; it is one of pptmstr's own trees all the same. All four
    places that start a session wait for the operator's trust there, and all four
    start it once the directory is trusted.
    """
    directory = project / "pkg" if where == "inside" else project
    directory.mkdir(exist_ok=True)
    words = (
        f"lies in {project}, one of pptmstr's own trees"
        if where == "inside"
        else f"{project} is {project}, one of pptmstr's own trees"
    )

    state = _draft(directory)
    trust_landed(state)
    screen = state.untrusted()
    pressed = _pressed(_contained_spec(directory), monkeypatch)
    spawned = _spawned(directory, monkeypatch)
    asked = park(_state(), steward, here(directory, policy="autonomous"))
    released = app._untrusted_refusal(Policy.AUTONOMOUS, str(directory))

    assert screen is not None and words in screen.text
    assert isinstance(pressed, app.LaunchRefused) and words in pressed.reason
    assert spawned is not None and words in spawned
    assert isinstance(asked, RequestHeld) and asked.kind is HoldKind.UNTRUSTED
    assert isinstance(asked.remedy, TrustDirectory) and words in asked.remedy.shown
    assert released is not None and words in released

    trust.grant(directory, screen.text)
    state.trust_reading.forget()
    trust_landed(state)

    assert state.untrusted() is None
    assert isinstance(_pressed(_contained_spec(directory), monkeypatch), app.LaunchStarted)
    assert _spawned(directory, monkeypatch) is None
    assert isinstance(park(_state(), steward, here(directory, policy="autonomous")), InPlace)
    assert app._untrusted_refusal(Policy.AUTONOMOUS, str(directory)) is None


def test_the_own_trees_are_read_once_and_kept_for_every_caller(
    linked_checkout: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    One read of git for the process, whichever place asks first, and the same answer
    for every one after it: the linked worktree and the main checkout.
    """
    from pptmstr import worktree

    reads: list[str] = []
    real = worktree.detect

    def counted(directory: str, **kwargs: Any) -> worktree.Checkout:
        reads.append(directory)
        return real(directory, **kwargs)

    monkeypatch.setattr(worktree, "detect", counted)

    first = region.own_trees(launcher.OWN_CHECKOUT)
    asked = len(reads)
    assert first == (str(linked_checkout), str(project))
    assert reads[0] == str(linked_checkout)
    assert app._own_trees() == first
    assert region.own_trees(driver.OWN_CHECKOUT) == first
    assert len(reads) == asked


# -- finding 6: pptmstr's configuration directory in the reach text -----------------------


@pytest.fixture
def xdg_outside_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    ``XDG_CONFIG_HOME`` at a directory outside the home, so the configuration directory
    is no dot-directory of it: the case report finding 6 says nothing flagged.
    """
    xdg = (tmp_path / "shared" / "xdg").resolve()
    xdg.mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    home = Path(os.environ["HOME"]).resolve()
    assert not xdg.is_relative_to(home)
    assert settings.config_dir().resolve() == xdg / settings.APP_NAME
    return xdg


@pytest.mark.parametrize("holds", [True, False], ids=["holds", "is"])
def test_a_region_holding_the_configuration_directory_names_it_in_the_reach_text(
    holds: bool, xdg_outside_home: Path
) -> None:
    config = xdg_outside_home / settings.APP_NAME
    config.mkdir()
    directory = xdg_outside_home if holds else config

    waits = region.untrusted_reach(Policy.AUTONOMOUS, str(directory), own_trees=())

    assert waits is not None
    assert [c for c in waits.sensitive if c.kind is SensitiveKind.OWN_CONFIG] == [
        SensitiveCase(SensitiveKind.OWN_CONFIG, str(config), is_it=not holds)
    ]
    verb = "holds" if holds else "is"
    said = f"{directory} {verb} {config}, pptmstr's configuration directory"
    assert said in waits.text
    for named in ("every session's records", "your settings", "trust store (trust.json)"):
        assert named in waits.text
    assert "pptmstr's configuration directory" in waits.short


def test_the_trust_lifts_a_region_holding_the_configuration_directory(
    xdg_outside_home: Path,
) -> None:
    """
    Principle 4: said, not blocked. The operator's trust lets the session start there.
    """
    waits = region.untrusted_reach(Policy.AUTONOMOUS, str(xdg_outside_home), own_trees=())
    assert waits is not None

    trust.grant(xdg_outside_home, waits.text)

    assert region.untrusted_reach(Policy.AUTONOMOUS, str(xdg_outside_home), own_trees=()) is None


def test_an_agents_request_there_shows_it_on_the_row_and_records_it_with_the_trust(
    xdg_outside_home: Path, steward: Path
) -> None:
    answer = park(_state(), steward, here(xdg_outside_home, policy="autonomous"))

    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.UNTRUSTED
    assert isinstance(answer.remedy, TrustDirectory)
    assert "pptmstr's configuration directory" in answer.remedy.shown
    assert "pptmstr's configuration directory" in (answer.line or "")


def test_under_the_home_the_dot_directory_holding_it_says_what_pptmstr_keeps_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``~/.config`` was already a dot-directory of the home, in words that do not say the
    records, the settings and the trust store are below it. Both are said now.
    """
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    home = Path(os.environ["HOME"]).resolve()
    dot_config = home / ".config"
    (dot_config / settings.APP_NAME).mkdir(parents=True)

    waits = region.untrusted_reach(Policy.AUTONOMOUS, str(dot_config), own_trees=())

    assert waits is not None
    assert {c.kind for c in waits.sensitive} >= {
        SensitiveKind.DOT_DIRECTORY,
        SensitiveKind.OWN_CONFIG,
    }
    assert f"holds {dot_config / settings.APP_NAME}, pptmstr's configuration" in waits.text


def test_a_directory_inside_the_configuration_directory_is_not_this_case(
    xdg_outside_home: Path,
) -> None:
    """
    Every root of pptmstr's own below the configuration directory is refused to a
    session's writes whole, so a region inside one holds nothing of pptmstr's it could
    write; the case is for the directory and what holds it.
    """
    inside = xdg_outside_home / settings.APP_NAME / "templates"
    inside.mkdir(parents=True)
    cases = region.sensitive_here(str(inside), own_trees=(), worktrees_root=region.worktrees_root())
    assert SensitiveKind.OWN_CONFIG not in {c.kind for c in cases}


def test_no_configuration_directory_names_no_case() -> None:
    """
    The pure core: a configuration directory that cannot be located is not guessed at.
    """
    assert (
        region.sensitive_cases("/srv/work", home=None, on_path=(), worktrees_root=None, config=None)
        == ()
    )
