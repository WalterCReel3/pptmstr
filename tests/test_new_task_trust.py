"""
Directory trust on New Task, at the press and at the spawn (report §13 A30; operator
decision 3).

An unattended session's region is its directory and everything below it. New Task,
the press (``app._start_launch``) and the spawn (``driver.AgentSession.run``) ask one
decision about it (``region.untrusted_reach``), and the question is wider than whether
the directory lies *inside* pptmstr's checkout: a directory *holding* the checkout, or
other repositories, would otherwise run unattended with nothing said. At a rung that
requires containment, a directory the operator has not trusted that is inside
pptmstr's checkout, holds its trees, holds repositories, or is another sensitive place
waits for the operator's trust. New Task shows what the session would reach and offers
"trust this directory"; until then the launch runs one rung down. An agent's request
in place is held by the same decision, pptmstr's own checkout included.

Real directories and real git under ``tmp_path``; the trust store is the suite's
redirected ``settings.config_dir()``, never the operator's.
"""

# The fixtures are imported from the request path's tests and taken by name.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import os
import pwd
import threading
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, cli_version, driver, grantfile, region, settings, trust
from pptmstr.bridge import Bridge
from pptmstr.gate import classify, reach
from pptmstr.gate.policy import Policy
from pptmstr.gate.sandbox import containment_settings
from pptmstr.model import (
    HoldKind,
    InPlace,
    LaunchSpec,
    RepositoriesFound,
    RequestHeld,
    SensitiveKind,
    TrustDirectory,
)
from pptmstr.ui import launcher
from pptmstr.ui.launcher import LauncherState
from tests.test_launcher import _row
from tests.test_launcher import trust_landed as trust_landed
from tests.test_spinoff_in_place import here, project, steward  # noqa: F401 - fixtures by name
from tests.test_spinoff_plan import (  # noqa: F401 - an autouse fixture, used by being here
    _hermetic_git,
    _state,
    git,
    park,
)

SANDBOX = containment_settings()


def _meets_floor() -> cli_version.FloorCheck:
    """
    A CLI comfortably above the floor.
    """
    floor = cli_version.SANDBOX_FLOOR
    return cli_version.MeetsFloor(floor, tuple(int(p) for p in floor.split(".")), floor)


def _granted(state: LauncherState) -> Policy:
    """
    The rung the draft would launch at now: read afresh, after whatever changed it.
    """
    return state.granted_policy


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    return path


def _draft(cwd: Path, policy: Policy = Policy.AUTONOMOUS) -> LauncherState:
    state = LauncherState(task="do the thing\nand here is why", cwd=str(cwd))
    state.policy = policy
    return state


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    A directory standing in for pptmstr's own checkout, at the screen, press and spawn.
    """
    own = (tmp_path / "src" / "pptmstr").resolve()
    (own / "pptmstr" / "gate").mkdir(parents=True)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(own))
    monkeypatch.setattr(driver, "OWN_CHECKOUT", str(own))
    monkeypatch.setattr(region, "_OWN_REPOSITORY", {})
    return own


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    """
    A directory with nothing below it to trust.
    """
    path = (tmp_path / "empty").resolve()
    path.mkdir()
    return path


# -- the screen -----------------------------------------------------------------------


@pytest.mark.parametrize("holds", ["own-checkout", "other-repository"])
def test_an_untrusted_directory_holding_a_repository_is_not_launched_unattended(
    holds: str, checkout: Path, tmp_path: Path
) -> None:
    """
    A30. A directory above pptmstr's checkout, or above any other repository, is not
    granted the unattended rung until it is trusted: the screen has what the session
    would reach to show, and the press runs one rung down.
    """
    if holds == "own-checkout":
        above = checkout.parent
        _repo(checkout)
    else:
        above = (tmp_path / "work").resolve()
        _repo(above / "project")
    state = _draft(above)
    trust_landed(state)

    seen = state.untrusted()
    assert seen is not None and seen.directory == str(above)
    assert _granted(state) is Policy.STRICT
    assert state.launch_hold() is None
    spec = state.press()
    assert spec is not None
    assert spec.policy is Policy.STRICT and spec.containment is None
    said = launcher.trust_lines(seen)
    assert said == region.reach_sentences(seen.directory, seen.below, seen.sensitive)
    assert isinstance(seen.below, RepositoriesFound)
    if holds == "own-checkout":
        assert seen.below.paths == (str(checkout),)
        assert any(f"holds {checkout}, one of pptmstr's own trees" in line for line in said)
    else:
        assert seen.below.paths == (str(above / "project"),)
        assert any("the session can write the 1 git repository below" in s for s in said)


def test_the_screen_says_what_the_session_would_reach_and_offers_the_trust(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The reach is drawn whole, a sentence a line, with the button under it.
    """
    from tests.test_launcher import _lines, _run_draw

    _repo(checkout)
    state = _draft(checkout.parent)
    fake, launched = _run_draw(monkeypatch, state)
    seen = state.untrusted()
    assert seen is not None
    lines = _lines(fake)
    for sentence in launcher.trust_lines(seen):
        assert sentence in lines
    assert launcher.UNTRUSTED_RUNS_LOWER.format(asked="autonomous", granted="strict") in lines
    assert any(call.args[0] == launcher.TRUST_BUTTON for call in fake.small_button.call_args_list)
    assert launched == []


def test_after_the_trust_the_launch_runs_at_the_rung_asked_for(checkout: Path) -> None:
    """
    The press of "trust this directory" records the trust with the words shown, and
    the directory, read again, is granted the rung asked for.
    """
    _repo(checkout)
    above = checkout.parent
    state = _draft(above)
    trust_landed(state)
    seen = state.untrusted()
    assert seen is not None

    assert state.trust_directory() is True
    assert state.trust_pending
    trust_landed(state)

    assert state.untrusted() is None
    assert _granted(state) is Policy.AUTONOMOUS
    spec = state.press()
    assert spec is not None and spec.policy is Policy.AUTONOMOUS and spec.containment == SANDBOX
    assert dict(trust.load())[str(above)].shown == seen.text
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    assert not trust.store_path().is_relative_to(real_home / ".config")


def test_the_trust_button_on_a_drawn_frame_records_the_trust(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The control is wired: a click on it on a drawn frame is the grant.
    """
    from tests.test_launcher import _run_draw

    _repo(checkout)
    state = _draft(checkout.parent)
    _run_draw(monkeypatch, state)
    assert not trust.is_trusted(checkout.parent)
    _run_draw(monkeypatch, state, press=launcher.TRUST_BUTTON)
    assert trust.is_trusted(checkout.parent)


def test_a_grant_that_fails_says_why_and_trusts_nothing(checkout: Path) -> None:
    _repo(checkout)
    state = _draft(checkout.parent)
    trust_landed(state)

    def refused(directory: str, shown: str) -> None:
        raise OSError("the store was not written over")

    assert state.trust_directory(granter=refused) is False
    assert state.trust_failed is not None and "not written over" in state.trust_failed
    assert state.untrusted() is not None and _granted(state) is Policy.STRICT


def test_a_directory_that_reaches_nothing_launches_unattended_without_a_prompt(
    checkout: Path, empty: Path
) -> None:
    state = _draft(empty)
    trust_landed(state)
    assert state.untrusted() is None
    spec = state.press()
    assert spec is not None and spec.policy is Policy.AUTONOMOUS


def test_the_launch_is_held_while_the_directory_is_read(checkout: Path, empty: Path) -> None:
    """
    Nothing is granted, and nothing pressed, before the reading lands: the rung it
    gives is not known.
    """
    state = _draft(empty)
    assert state.trust_pending
    assert state.launch_hold() == launcher._HOLD_TRUST_READING
    assert _granted(state) is Policy.STRICT
    assert state.press() is None


def test_neither_the_button_nor_ctrl_enter_gets_past_the_reading(
    checkout: Path, empty: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The hold is drawn beside a dead button, and the key the task box submits on is held too.
    """
    from tests.test_launcher import _lines, _run_draw

    gate = threading.Event()

    def slow(policy: Policy, directory: str, fresh: bool) -> region.Reach | None:
        gate.wait(timeout=5.0)
        return None

    state = _draft(empty)
    worker = state.version_gate.request(prober=lambda: _meets_floor())
    assert worker is not None
    worker.join(timeout=5.0)
    state.version_gate.poll()
    try:
        state.ask_trust(reader=slow)
        fake, launched = _run_draw(monkeypatch, state, click_launch=True, settle=False)
        assert launched == [] and fake.begin_disabled.called
        assert launcher.HOLD_LINES[launcher._HOLD_TRUST_READING] in _lines(fake)
        fake, launched = _run_draw(monkeypatch, state, submit=True, settle=False)
        assert launched == []
    finally:
        gate.set()


def test_the_resume_forms_check_lets_a_trusted_checkout_through(checkout: Path) -> None:
    """
    ``refusal_for``, the resume form's screen hold and a restart's widening, refuses
    a directory inside pptmstr's checkout only while it is not trusted, as the whole
    decision does.
    """
    inside = checkout / "pptmstr"
    assert launcher.refusal_for(str(inside), checkout=str(checkout)) is not None
    trust.grant(inside, "seen")
    assert launcher.refusal_for(str(inside), checkout=str(checkout)) is None
    assert launcher.refusal_for("a\x00b", checkout=str(checkout)) is not None


def test_a_lower_rung_reads_nothing(checkout: Path) -> None:
    state = _draft(checkout.parent, Policy.PERMISSIVE)
    asked: list[str] = []

    def reader(policy: Policy, directory: str, fresh: bool) -> region.Reach | None:
        asked.append(directory)
        return None

    assert state.ask_trust(reader=reader) is None
    assert asked == [] and not state.trust_pending


def test_a_trusted_directory_is_not_walked(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(checkout)
    trust.grant(checkout.parent, "seen")
    walked: list[str] = []
    monkeypatch.setattr(region, "repositories_below", lambda d, **k: walked.append(d))
    assert region.untrusted_reach(Policy.AUTONOMOUS, str(checkout.parent), own_trees=()) is None
    assert walked == []


def test_trust_is_of_the_exact_directory_and_not_of_one_above_it(
    checkout: Path, tmp_path: Path
) -> None:
    """
    Exact real-path keying: a trusted parent does not cover a child that reaches something.
    """
    above = (tmp_path / "work").resolve()
    _repo(above / "child" / "project")
    trust.grant(above, "seen")
    assert region.untrusted_reach(Policy.AUTONOMOUS, str(above), own_trees=()) is None
    assert region.untrusted_reach(Policy.AUTONOMOUS, str(above / "child"), own_trees=()) is not None


# -- inside pptmstr's own checkout: the same prompt ---------------------------------------


def test_inside_pptmstrs_own_checkout_asks_for_trust_at_new_task(checkout: Path) -> None:
    """
    The inside-own-checkout downgrade is the trust prompt now: it says the session
    would write pptmstr's own code, and trust lifts it.
    """
    inside = checkout / "pptmstr"
    state = _draft(inside)
    trust_landed(state)
    seen = state.untrusted()
    assert seen is not None
    assert [c.kind for c in seen.sensitive] == [SensitiveKind.IN_OWN_TREES]
    assert any(
        f"lies in {checkout}, one of pptmstr's own trees" in s for s in launcher.trust_lines(seen)
    )
    assert _granted(state) is Policy.STRICT

    assert state.trust_directory()
    trust_landed(state)
    assert _granted(state) is Policy.AUTONOMOUS


def test_the_checkout_root_itself_asks_for_trust(checkout: Path) -> None:
    state = _draft(checkout)
    trust_landed(state)
    seen = state.untrusted()
    assert seen is not None
    assert [(c.kind, c.is_it) for c in seen.sensitive] == [(SensitiveKind.OWN_TREES, True)]


def test_a_worktree_pptmstr_makes_is_not_inside_its_own_trees(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The worktrees root is held, never lain inside: a session below it is one worktree.
    """
    home = (tmp_path / "home").resolve()
    one = home / ".pptmstr" / "worktrees" / "repo" / "feat"
    one.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    assert region.untrusted_reach(Policy.AUTONOMOUS, str(one), own_trees=(str(checkout),)) is None
    root = home / ".pptmstr" / "worktrees"
    held = region.untrusted_reach(Policy.AUTONOMOUS, str(root), own_trees=(str(checkout),))
    assert held is not None
    assert SensitiveKind.OWN_TREES in {c.kind for c in held.sensitive}


def test_a_request_inside_pptmstrs_own_checkout_is_held_for_trust_and_lifted_by_it(
    project: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Item 8: the request path decides as New Task does. A directory inside pptmstr's
    own checkout is held for trust, with "trust this directory and approve", and a
    trusted one is planned.
    """
    monkeypatch.setattr(region, "_OWN_REPOSITORY", {})
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(project))
    below = project / "gate"
    below.mkdir()

    answer = park(_state(), steward, here(below, policy="autonomous"))

    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.UNTRUSTED
    assert isinstance(answer.remedy, TrustDirectory)
    assert f"lies in {project}, one of pptmstr's own trees" in answer.remedy.shown
    trust.grant(below, answer.remedy.shown)
    assert isinstance(park(_state(), steward, here(below, policy="autonomous")), InPlace)


def test_a_request_in_a_worktree_of_pptmstrs_own_repository_is_not_lifted_by_trust(
    project: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Item 8's other half: a linked worktree of pptmstr's own repository writes that
    repository's git directory, outside the directory, which a trust of the directory
    does not cover; it stays pptmstr's own repository's hold.
    """
    monkeypatch.setattr(region, "_OWN_REPOSITORY", {})
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(project))
    other = tmp_path.resolve() / "an-own-worktree"
    git(project, "worktree", "add", "-q", "-b", "mine", str(other))
    trust.grant(other, "a trust the own-repository hold does not read")

    answer = park(_state(), steward, here(other, policy="autonomous"))

    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.OWN_REPO
    assert "trusting the directory does not cover that" in answer.reason


# -- the press and the spawn decide as the screen does ------------------------------------


def _contained_spec(cwd: Path) -> LaunchSpec:
    return LaunchSpec(
        task="t",
        model="m",
        cwd=str(cwd),
        session_base=str(cwd),
        containment=SANDBOX,
        policy=Policy.AUTONOMOUS,
    )


def _pressed(spec: LaunchSpec, monkeypatch: pytest.MonkeyPatch) -> Any:
    """
    ``app._go`` for ``spec`` with the CLI read as new enough and a pool that queues
    and never spawns: ``LaunchRefused`` from the press, or ``LaunchStarted``.
    """
    from tests.test_launch_requests_ceiling import _go, _meets

    outcome, _, _ = _go(spec, monkeypatch, _meets())
    return outcome


def _spawned(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> str | None:
    """
    What ``AgentSession.run`` refused an autonomous session in ``cwd`` with, or None.
    """
    spawned: list[bool] = []

    def client(**_: Any) -> Any:
        spawned.append(True)
        raise RuntimeError("stop here")

    monkeypatch.setattr(driver, "ClaudeSDKClient", client)
    session = driver.AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(cwd)
    )
    asyncio.run(session.run())
    if spawned:
        return None
    return session._untrusted_refusal() or "refused for another reason"


@pytest.mark.parametrize("where", ["above-own", "above-other", "inside-own", "empty"])
def test_the_screen_the_press_and_the_spawn_decide_alike(
    where: str, checkout: Path, empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = {
        "above-own": checkout.parent,
        "above-other": (tmp_path / "work").resolve(),
        "inside-own": checkout / "pptmstr",
        "empty": empty,
    }[where]
    _repo(checkout)
    if where == "above-other":
        _repo(directory / "project")
    state = _draft(directory)
    trust_landed(state)
    screen_waits = state.untrusted() is not None

    pressed = _pressed(_contained_spec(directory), monkeypatch)
    press_waits = isinstance(pressed, app.LaunchRefused)
    spawn_waits = _spawned(directory, monkeypatch) is not None

    assert screen_waits == press_waits == spawn_waits == (where != "empty")
    if press_waits:
        assert "is not a directory you have trusted" in pressed.reason

    trust.grant(directory, "seen")
    state.trust_reading.forget()
    trust_landed(state)
    assert state.untrusted() is None
    assert isinstance(_pressed(_contained_spec(directory), monkeypatch), app.LaunchStarted)
    assert _spawned(directory, monkeypatch) is None


def test_a_trust_removed_between_the_screen_and_the_press_is_caught(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(checkout)
    above = checkout.parent
    trust.grant(above, "seen")
    state = _draft(above)
    trust_landed(state)
    spec = state.press()
    assert spec is not None and spec.policy is Policy.AUTONOMOUS

    trust.store_path().unlink()

    outcome = _pressed(spec, monkeypatch)
    assert isinstance(outcome, app.LaunchRefused)
    assert f"holds {checkout}, one of pptmstr's own trees" in outcome.reason


def test_a_repository_put_below_after_the_screen_is_caught_at_the_press_and_the_spawn(
    checkout: Path, empty: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _draft(empty)
    trust_landed(state)
    spec = state.press()
    assert spec is not None and spec.policy is Policy.AUTONOMOUS

    _repo(empty / "late")

    outcome = _pressed(spec, monkeypatch)
    assert isinstance(outcome, app.LaunchRefused) and str(empty / "late") in outcome.reason
    said = _spawned(empty, monkeypatch)
    assert said is not None and str(empty / "late") in said


def test_a_directory_that_moved_under_its_spelling_is_read_again_at_the_press(
    checkout: Path, empty: Path
) -> None:
    """
    The reading is kept against the spelling; a press finds where it leads now, and a
    reading of another place grants nothing and is read again.
    """
    link = empty.parent / "link"
    link.symlink_to(empty, target_is_directory=True)
    state = _draft(link)
    trust_landed(state)
    assert _granted(state) is Policy.AUTONOMOUS
    link.unlink()
    link.symlink_to(checkout, target_is_directory=True)

    assert state.press() is None
    assert state.trust_pending
    trust_landed(state)
    assert state.untrusted() is not None and _granted(state) is Policy.STRICT


def test_a_picked_session_in_an_untrusted_directory_is_held_and_trust_lifts_it(
    checkout: Path, tmp_path: Path
) -> None:
    """
    A resume from New Task is held, not lowered, and the same trust lets it go.
    """
    from tests.test_launcher import _picked

    _repo(checkout)
    above = checkout.parent
    state = _picked(tmp_path, _row("a", cwd=str(above)), policy=Policy.AUTONOMOUS)

    assert state.launch_hold() == launcher.RESUME_HOLD_UNTRUSTED.format(rung="autonomous")
    assert state.press() is None
    assert state.trust_directory()
    trust_landed(state)
    assert state.launch_hold() is None
    spec = state.press()
    assert spec is not None and spec.policy is Policy.AUTONOMOUS and spec.containment == SANDBOX


def test_the_spawn_fixes_the_rung_before_it_walks(
    empty: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The rung is fixed before the spawn's check awaits its walk, so a widening made while
    it walks is refused rather than starting a rung the check never asked about.
    """
    seen: list[bool] = []
    session = driver.AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(empty)
    )

    def refusal() -> str | None:
        seen.append(session._rung_fixed)
        return None

    def client(**_: Any) -> Any:
        raise RuntimeError("stop here")

    monkeypatch.setattr(session, "_untrusted_refusal", refusal)
    monkeypatch.setattr(driver, "ClaudeSDKClient", client)
    asyncio.run(session.run())
    assert seen == [True]


# -- the decision's edges ---------------------------------------------------------------------


def test_the_directory_a_launch_makes_is_not_walked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    walked: list[str] = []
    monkeypatch.setattr(region, "repositories_below", lambda d, **k: walked.append(d))
    path = (tmp_path / "not-yet").resolve()
    assert region.untrusted_reach(Policy.AUTONOMOUS, str(path), own_trees=(), fresh=True) is None
    assert walked == []


@pytest.mark.parametrize("spelled", ["bad\x00path", "~nobody-by-this-name/x", "relative/dir"])
def test_a_directory_with_no_location_waits(spelled: str) -> None:
    waits = region.untrusted_reach(Policy.AUTONOMOUS, spelled, own_trees=())
    assert waits is not None
    assert [c.kind for c in waits.sensitive] == [SensitiveKind.UNRESOLVED]


def test_a_rung_whose_writes_are_reviewed_never_waits(checkout: Path) -> None:
    _repo(checkout)
    for rung in (Policy.STRICT, Policy.PERMISSIVE):
        assert region.untrusted_reach(rung, str(checkout.parent), own_trees=()) is None


# -- the refusal words ------------------------------------------------------------------------


def _protected(which: str) -> tuple[Path, Any]:
    """
    A record the gate refuses every write to, and the arm that says why.
    """
    if which == "trust":
        return trust.store_path(), classify.trust_written
    if which == "settings":
        return settings.config_dir() / "settings.json", reach.settings_written
    grants = grantfile.path("sess-someone")
    assert grants is not None
    return grants, reach.grants_written


@pytest.mark.parametrize("which", ["trust", "settings", "grants"])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_refused_write_to_a_protected_record_gives_that_records_reason(
    which: str, policy: Policy, tmp_path: Path
) -> None:
    """
    Item 5: classify's DENY carries no words, so the driver asks the arms again. A
    write to the trust store, the operator's settings or a session's grants is told
    what that file decides, not "not permitted by policy".
    """
    from tests.test_driver import _gate

    target, arm = _protected(which)
    session = driver.AgentSession(
        Bridge(), task="lead", policy=policy, interactive=True, cwd=str(tmp_path)
    )
    tool_input = {"file_path": str(target), "content": "{}"}

    spec = _gate(session, "Write", tool_input)

    assert spec["permissionDecision"] == "deny"
    said = arm("Write", tool_input, cwd=str(tmp_path))
    assert said is not None
    assert said in spec["permissionDecisionReason"]
    assert "not permitted by policy" not in spec["permissionDecisionReason"]
