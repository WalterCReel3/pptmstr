"""
Both resume surfaces -- the resume form and New Task's picked session --
describe the containment the press will launch, and that is the rung's alone
(S19 as revised 2026-11-29): the form's hold, the line under its dial, its
version read and its grants follow ``requires_containment`` of the dial
(``ResumeForm.contained``, ``LauncherState.resume_contained``). A requested
session that ran sandboxed under a rung that does not require it, whose file an
older build marked ``contained_by_request``, is described and launched as any
other session at that rung. One whose file cannot be read is
``tests/test_resume_unreadable.py``'s.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from pptmstr import cli_version, fleetsync, sessionfile
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy
from pptmstr.model import LaunchSpec
from pptmstr.sessions import SessionRow
from pptmstr.ui import launcher, resume_form
from pptmstr.ui.launcher import LauncherState
from pptmstr.ui.resume_form import Hold, Launch, ResumeForm, ResumeForms, press
from pptmstr.ui.widgets import Notice
from tests.test_launcher import INSIDE_THE_CHECKOUT, _loaded
from tests.test_new_task_trust import trust_landed
from tests.test_resume_form import ECHO, SESSION, _Frames, _kept
from tests.test_session_details import _FULL, _closed, _row, _see


def _meets() -> cli_version.FloorCheck:
    return cli_version.MeetsFloor("2.1.300", (2, 1, 300), cli_version.SANDBOX_FLOOR)


def _below() -> cli_version.FloorCheck:
    return cli_version.BelowFloor("2.1.9", (2, 1, 9), cli_version.SANDBOX_FLOOR)


def _answered(prober: launcher.Prober = _meets) -> launcher.VersionGate:
    gate = launcher.VersionGate()
    worker = gate.request(prober=prober)
    assert worker is not None
    worker.join()
    gate.poll()
    return gate


@pytest.fixture
def own(tmp_path: Path) -> str:
    """A directory standing in for pptmstr's own checkout."""
    checkout = tmp_path / "own"
    (checkout / "pptmstr").mkdir(parents=True)
    return str(checkout)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    directory = tmp_path / "work"
    directory.mkdir()
    return directory


def _ran(policy: Policy, *, contained: bool, cwd: Path) -> None:
    """
    What ``app._note_started`` has written for the run a request started of
    ``SESSION``: the one run that marks the file when it is contained.
    """
    spec = LaunchSpec(
        task="build Y",
        model="m",
        cwd=str(cwd),
        policy=policy,
        containment=sandbox.containment_settings() if contained else None,
        from_request=True,
    )
    change = fleetsync.launched(spec, SESSION, policy, contained, time.time())
    written = sessionfile.update(SESSION, {**change.once, **change.keys})
    assert isinstance(written, sessionfile.Written), written


def _ran_marked(cwd: Path) -> None:
    """
    A requested PERMISSIVE run that was contained, with the file as an older
    build left it: ``contained_by_request`` set, which this build does not read.
    """
    _ran(Policy.PERMISSIVE, contained=True, cwd=cwd)
    path = sessionfile.file_path(SESSION)
    assert path is not None
    raw = json.loads(path.read_text())
    raw["contained_by_request"] = True
    path.write_text(json.dumps(raw))


def _form(cwd: Path | str, own: str, rung: Policy) -> tuple[ResumeForms, ResumeForm]:
    """
    The form opened on ``SESSION`` with ``rung`` on the dial, after one frame's reading,
    with grants offered: a check that no kept grant is shown means nothing where the
    setting that hides them all is off.
    """
    forms = ResumeForms()
    forms.allow_grants(True)
    form = forms.open_for(
        session_id=SESSION,
        cwd=str(cwd),
        task="build Y",
        template=None,
        policy=Policy.PERMISSIVE,
        # The caller's last-run fact: not what the form decides containment by.
        contained=True,
        model="m",
        subagent_cap=None,
        brief=None,
        last_message="carry on",
        as_policy=rung,
    )
    form.refresh(checkout=own)
    return forms, form


def _notice(form: ResumeForm, gate: launcher.VersionGate) -> Notice:
    assert form.shown is not None
    return resume_form.gate_notice(form, form.shown, gate, None)


# -- a requested PERMISSIVE session that ran contained ---------------------------------


@pytest.mark.parametrize("rung", [Policy.STRICT, Policy.PERMISSIVE])
def test_a_marked_requested_resume_below_autonomous_is_shown_and_launched_unsandboxed(
    monkeypatch: pytest.MonkeyPatch, rung: Policy, work: Path, own: str
) -> None:
    _ran_marked(work)
    _kept(ECHO)
    forms, form = _form(work, own, rung)
    assert not form.contained
    unread = launcher.VersionGate()
    # No hold on a CLI nobody read, nor on one below the floor.
    assert form.hold(form.shown, unread) is None  # type: ignore[arg-type]
    assert form.hold(form.shown, _answered(_below)) is None  # type: ignore[arg-type]
    shown = _notice(form, unread)
    assert shown.line == launcher.dial_text(rung, rung).adds
    # No grants: they are a contained resume's.
    assert form.shown is not None and form.shown_grants(form.shown) is None
    # The draw starts no version read for it.
    with _Frames(monkeypatch, forms, own) as real:
        real.frame(5)
    assert not forms.version_gate.checking and not forms.version_gate.answered
    outcome = press(form, unread, checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.policy is rung and outcome.spec.containment is None
    assert outcome.spec.from_request


def test_a_marked_requested_resume_under_autonomous_is_contained_by_its_rung(
    work: Path, own: str
) -> None:
    _ran_marked(work)
    _, form = _form(work, own, Policy.AUTONOMOUS)
    assert form.contained
    gate = _answered()
    shown = _notice(form, gate)
    assert shown.line == launcher.LOUD_LINE
    outcome = press(form, gate, checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.containment == sandbox.containment_settings()
    assert outcome.spec.from_request


def test_only_the_top_rung_holds_until_the_cli_is_read_and_the_draw_starts_that_read(
    monkeypatch: pytest.MonkeyPatch, work: Path, own: str
) -> None:
    _ran_marked(work)
    forms, form = _form(work, own, Policy.AUTONOMOUS)
    assert form.hold(form.shown, launcher.VersionGate()) == resume_form.HOLD_CHECKING  # type: ignore[arg-type]
    assert press(form, launcher.VersionGate(), checkout=own) == Hold(resume_form.HOLD_CHECKING)
    # The draw is what asks the CLI; without it the hold would sit at "checking".
    with _Frames(monkeypatch, forms, own) as real:
        deadline = time.monotonic() + 5.0
        while not forms.version_gate.answered and time.monotonic() < deadline:
            real.frame()
            time.sleep(0.01)
    assert forms.version_gate.answered
    assert form.hold(form.shown, forms.version_gate) is None  # type: ignore[arg-type]


@pytest.mark.parametrize("rung", list(Policy))
def test_an_old_cli_holds_only_the_top_rung(rung: Policy, work: Path, own: str) -> None:
    _ran_marked(work)
    _, form = _form(work, own, rung)
    below = _answered(_below)
    if rung is Policy.AUTONOMOUS:
        assert form.hold(form.shown, below) == resume_form.HOLD_CLI  # type: ignore[arg-type]
        assert press(form, below, checkout=own) == Hold(resume_form.HOLD_CLI)
    else:
        assert form.hold(form.shown, below) is None  # type: ignore[arg-type]
        outcome = press(form, below, checkout=own)
        assert isinstance(outcome, Launch) and outcome.spec.containment is None


@pytest.mark.parametrize("rung", list(Policy))
def test_a_refused_directory_holds_only_the_top_rung_and_the_dial_is_the_way_past(
    rung: Policy, own: str
) -> None:
    inside = Path(own) / "pptmstr"
    _ran_marked(inside)
    _, form = _form(inside, own, rung)
    assert form.shown is not None and form.shown.refusal is not None
    assert launcher.REFUSAL_HOLDS in form.shown.refusal
    gate = _answered()
    if rung is Policy.AUTONOMOUS:
        held = launcher.RESUME_HOLD_REFUSED.format(rung="autonomous")
        assert form.hold(form.shown, gate) == held
        assert press(form, gate, checkout=own) == Hold(held)
    else:
        assert form.hold(form.shown, gate) is None
        outcome = press(form, gate, checkout=own)
        assert isinstance(outcome, Launch) and outcome.spec.containment is None


# -- a STRICT session that was never contained -----------------------------------------


def test_a_never_contained_strict_resume_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, work: Path, own: str
) -> None:
    _ran(Policy.STRICT, contained=False, cwd=work)
    _kept(ECHO)
    forms, form = _form(work, own, Policy.STRICT)
    assert not form.recorded_unreadable and not form.contained
    unread = launcher.VersionGate()
    # No hold on a CLI nobody read, nor on one below the floor.
    assert form.hold(form.shown, unread) is None  # type: ignore[arg-type]
    assert form.hold(form.shown, _answered(_below)) is None  # type: ignore[arg-type]
    # The launcher's line for the rung, exactly.
    assert form.shown is not None
    assert _notice(form, unread) == launcher.gate_notice(
        Policy.STRICT,
        resuming=True,
        directory=form.shown.directory,
        refusal=None,
        gate=unread,
        layout=lambda: None,
        subagent_cap=None,
        unreadable=False,
        also=(resume_form._BRIEFING,),
    )
    # No grants, and the section says why.
    assert form.shown_grants(form.shown) is None
    said = resume_form.kept_notice(form.kept, None)
    assert said is not None and resume_form.GRANTS_NOT_CONTAINED in said.line
    # The draw starts no version read for it.
    with _Frames(monkeypatch, forms, own) as real:
        real.frame(5)
    assert not forms.version_gate.checking and not forms.version_gate.answered
    outcome = press(form, unread, checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.containment is None


def test_a_never_contained_strict_resume_in_the_checkout_still_resumes(own: str) -> None:
    """The way past a refused directory is the dial, as before, when nothing was contained."""
    inside = Path(own) / "pptmstr"
    _ran(Policy.STRICT, contained=False, cwd=inside)
    _, form = _form(inside, own, Policy.AUTONOMOUS)
    assert form.shown is not None and form.shown.refusal is not None
    assert launcher.REFUSAL_HOLDS in form.shown.refusal
    assert form.hold(form.shown, _answered()) == launcher.RESUME_HOLD_REFUSED.format(
        rung="autonomous"
    )
    form.policy = Policy.STRICT
    outcome = press(form, launcher.VersionGate(), checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.containment is None


# -- Details ---------------------------------------------------------------------------


def test_details_says_the_recalled_mark_is_of_the_last_run() -> None:
    """The file's ``contained`` is the last run's; no resume reads it."""
    row = _row(_see(_closed(_FULL)), "contained")
    assert row.value == "yes"
    assert "of its last run" in row.note
    assert "any run" not in row.note


# -- New Task's picked session: the same rule -------------------------------------------


def _picked(
    cwd: Path | str, rung: Policy, gate: launcher.VersionGate | None = None
) -> LauncherState:
    """
    New Task with ``SESSION`` picked from its list, ``rung`` on the dial, grants offered.
    """
    row = SessionRow(
        session_id=SESSION,
        cwd=str(cwd),
        git_branch=None,
        summary="build Y",
        first_prompt=None,
        created_at=None,
        last_modified=0,
        tag=None,
    )
    state = LauncherState(task="carry on", cwd=str(cwd), policy=rung, grants_enabled=True)
    state.picker = _loaded(row)
    state.picker.pick(row, state.cwd)
    if gate is not None:
        state.version_gate = gate
    # What a drawn frame leaves: the directory's trust reading, at a rung that asks it.
    trust_landed(state)
    return state


def _counting(answer: launcher.Prober) -> tuple[launcher.Prober, list[int]]:
    asked: list[int] = []

    def prober() -> cli_version.FloorCheck:
        asked.append(1)
        return answer()

    return prober, asked


def _picker_notice(state: LauncherState, prober: launcher.Prober = _meets) -> Notice:
    return launcher._gate_notice(state, prober=prober, subagent_cap=None)


@pytest.mark.parametrize("rung", [Policy.STRICT, Policy.PERMISSIVE])
def test_a_picked_marked_requested_resume_below_autonomous_is_unsandboxed(
    rung: Policy, work: Path
) -> None:
    _ran_marked(work)
    state = _picked(work, rung)
    assert not state.resume_contained
    assert state.launch_hold() is None
    prober, asked = _counting(_meets)
    shown = _picker_notice(state, prober)
    assert asked == [] and not state.version_gate.checking
    assert shown.line == launcher.dial_text(rung, rung).adds
    pressed = state.press()
    assert pressed is not None
    assert pressed.policy is rung and pressed.containment is None and pressed.from_request


def test_a_picked_marked_requested_resume_under_autonomous_is_contained(work: Path) -> None:
    _ran_marked(work)
    state = _picked(work, Policy.AUTONOMOUS, _answered())
    assert state.resume_contained
    assert state.launch_hold() is None
    assert _picker_notice(state).line == launcher.LOUD_LINE
    pressed = state.press()
    assert pressed is not None
    assert pressed.containment == sandbox.containment_settings() and pressed.from_request


def test_a_picked_autonomous_resume_holds_until_the_draw_has_read_the_cli(work: Path) -> None:
    _ran_marked(work)
    state = _picked(work, Policy.AUTONOMOUS)
    assert state.launch_hold() == launcher.RESUME_HOLD_CHECKING
    assert state.press() is None
    prober, asked = _counting(_meets)
    _picker_notice(state, prober)
    deadline = time.monotonic() + 5.0
    while not state.version_gate.answered and time.monotonic() < deadline:
        _picker_notice(state, prober)
        time.sleep(0.01)
    assert asked == [1]
    assert state.launch_hold() is None


@pytest.mark.parametrize("rung", list(Policy))
def test_a_picked_marked_resume_on_an_old_cli_holds_only_the_top_rung(
    rung: Policy, work: Path
) -> None:
    _ran_marked(work)
    state = _picked(work, rung, _answered(_below))
    if rung is Policy.AUTONOMOUS:
        assert state.launch_hold() == launcher.RESUME_HOLD_CLI
        assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_CLI)
        assert state.press() is None
    else:
        assert state.launch_hold() is None
        pressed = state.press()
        assert pressed is not None and pressed.containment is None


@pytest.mark.parametrize("rung", list(Policy))
def test_a_picked_marked_resume_in_a_refused_directory_holds_only_the_top_rung(
    rung: Policy,
) -> None:
    _ran_marked(Path(INSIDE_THE_CHECKOUT))
    state = _picked(INSIDE_THE_CHECKOUT, rung, _answered())
    refusal = state.containment_refusal()
    if rung is Policy.AUTONOMOUS:
        assert refusal is not None and "the resume is held until you trust it" in refusal
        held = launcher.RESUME_HOLD_UNTRUSTED.format(rung="autonomous")
        assert state.launch_hold() == held
        assert state.resumed() == launcher.ResumeHeld(held)
        assert state.press() is None
    else:
        # A rung whose writes are each reviewed asks no trust and reads nothing.
        assert refusal is None and not state.trust_pending
        assert state.launch_hold() is None
        pressed = state.press()
        assert pressed is not None and pressed.containment is None


def test_a_picked_never_contained_strict_resume_is_unchanged(work: Path) -> None:
    _ran(Policy.STRICT, contained=False, cwd=work)
    state = _picked(work, Policy.STRICT)
    assert not state.picker.recorded_unreadable and not state.resume_contained
    assert state.launch_hold() is None
    prober, asked = _counting(_meets)
    shown = _picker_notice(state, prober)
    assert asked == [] and not state.version_gate.checking
    dial = launcher.dial_text(Policy.STRICT, Policy.STRICT)
    assert shown.line == dial.adds
    assert state.shown_grants() is None
    pressed = state.press()
    assert pressed is not None and pressed.containment is None


def test_a_picked_session_is_offered_no_grants_even_where_they_are_on_and_typed(
    work: Path,
) -> None:
    """
    New Task offers grants to a new launch only: with a session picked, the box's
    lines and the ticked presets are not read, though the setting is on and the
    rung is contained. Without the pick the same state offers them.
    """
    _ran(Policy.AUTONOMOUS, contained=True, cwd=work)
    state = _picked(work, Policy.AUTONOMOUS, _answered())
    state.grants = f"{ECHO}\n"
    assert state.grants_enabled and state.dangerous_engaged
    assert state.shown_grants() is None
    state.picker.picked = None
    # The next frame asks the new launch's trust reading, as the pick's was asked.
    trust_landed(state)
    assert state.shown_grants() is not None


def test_a_picked_never_contained_session_in_the_checkout_still_resumes_lower() -> None:
    _ran(Policy.STRICT, contained=False, cwd=Path(INSIDE_THE_CHECKOUT))
    state = _picked(INSIDE_THE_CHECKOUT, Policy.AUTONOMOUS, _answered())
    refusal = state.containment_refusal()
    assert refusal is not None and "the resume is held until you trust it" in refusal
    assert state.launch_hold() == launcher.RESUME_HOLD_UNTRUSTED.format(rung="autonomous")
    state.policy = Policy.STRICT
    pressed = state.press()
    assert pressed is not None and pressed.containment is None
