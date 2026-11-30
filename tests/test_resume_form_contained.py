"""
Both resume surfaces -- the resume form and New Task's picked session --
describe the containment the press will launch. A session whose
file says a request started it contained (``launcher.recorded_contained``) is
contained by ``launcher.resume_spec`` under every rung, so the form's hold, the
line under its dial, its version read and its grants are decided by that record
or the rung (``ResumeForm.contained``, ``launcher.resume_gate_hold``'s
``contained``), and never by the rung alone. A session
that was never contained is described as it was before the record existed,
and one whose file cannot be read is ``tests/test_resume_unreadable.py``'s.
"""

from __future__ import annotations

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


def _form(cwd: Path | str, own: str, rung: Policy) -> tuple[ResumeForms, ResumeForm]:
    """The form opened on ``SESSION`` with ``rung`` on the dial, after one frame's reading."""
    forms = ResumeForms()
    form = forms.open_for(
        session_id=SESSION,
        cwd=str(cwd),
        task="build Y",
        template=None,
        policy=Policy.PERMISSIVE,
        # The caller's last-run fact: not what the form decides containment by.
        contained=False,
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


def test_a_record_contained_permissive_resume_is_shown_contained(work: Path, own: str) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    _, form = _form(work, own, Policy.PERMISSIVE)
    assert form.recorded_contained and form.contained
    gate = _answered()
    assert form.hold(form.shown, gate) is None  # type: ignore[arg-type]
    shown = _notice(form, gate)
    assert shown.line == launcher.RECORDED_CONTAINED_LINE
    # Not the top rung's alarm: this rung still parks what it parks.
    assert shown.line != launcher.LOUD_LINE
    assert shown.help is not None
    assert any(p.startswith("contained: Bash") for p in shown.help.paragraphs)
    assert launcher.dial_text(Policy.PERMISSIVE, Policy.PERMISSIVE).parks in shown.help.paragraphs
    # And the press launches what was shown.
    outcome = press(form, gate, checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.policy is Policy.PERMISSIVE
    assert outcome.spec.containment == sandbox.containment_settings()


def test_it_holds_until_the_cli_is_read_and_the_draw_starts_that_read(
    monkeypatch: pytest.MonkeyPatch, work: Path, own: str
) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    forms, form = _form(work, own, Policy.PERMISSIVE)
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
def test_it_holds_on_an_old_cli_before_the_press_under_every_rung(
    rung: Policy, work: Path, own: str
) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    _, form = _form(work, own, rung)
    below = _answered(_below)
    assert form.hold(form.shown, below) == resume_form.HOLD_RECORD_CLI  # type: ignore[arg-type]
    if rung is not Policy.AUTONOMOUS:
        assert _notice(form, below).line == launcher.RECORDED_CLI_LINE
    assert press(form, below, checkout=own) == Hold(resume_form.HOLD_RECORD_CLI)


@pytest.mark.parametrize("rung", list(Policy))
def test_it_holds_in_a_refused_directory_before_the_press_under_every_rung(
    rung: Policy, own: str
) -> None:
    inside = Path(own) / "pptmstr"
    _ran(Policy.PERMISSIVE, contained=True, cwd=inside)
    _, form = _form(inside, own, rung)
    assert form.shown is not None and form.shown.refusal is not None
    # The refusal does not send the operator to a dial that cannot help.
    assert launcher.REFUSAL_HOLDS_RECORDED in form.shown.refusal
    assert launcher.REFUSAL_HOLDS not in form.shown.refusal
    gate = _answered()
    assert form.hold(form.shown, gate) == resume_form.HOLD_RECORD_REFUSED
    if rung is not Policy.AUTONOMOUS:
        assert _notice(form, gate).line == launcher.RECORDED_REFUSED_LINE
    assert press(form, gate, checkout=own) == Hold(resume_form.HOLD_RECORD_REFUSED)


def test_under_the_top_rung_the_launchers_lines_stand_with_the_record_behind_them(
    work: Path, own: str
) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    _, form = _form(work, own, Policy.AUTONOMOUS)
    shown = _notice(form, _answered())
    assert shown.line == launcher.LOUD_LINE
    assert shown.help is not None
    assert launcher.RECORDED_PARAGRAPH in shown.help.paragraphs


def test_a_record_contained_resume_is_offered_its_kept_grants(work: Path, own: str) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    _kept(ECHO)
    _, form = _form(work, own, Policy.PERMISSIVE)
    assert form.shown is not None
    shown = form.shown_grants(form.shown)
    assert shown is not None and [k.line for k in shown] == [ECHO]
    assert resume_form.kept_notice(form.kept, shown) is None
    form.confirm_grants(shown)
    outcome = press(form, _answered(), checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.containment is not None
    assert outcome.spec.grants == tuple(k.read for k in shown)


def test_a_record_that_appears_after_the_form_opened_holds_the_press(work: Path, own: str) -> None:
    """Shown uncontained, found contained at the press: nothing starts on that press."""
    _ran(Policy.PERMISSIVE, contained=False, cwd=work)
    _, form = _form(work, own, Policy.PERMISSIVE)
    assert not form.contained
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    gate = _answered()
    assert press(form, gate, checkout=own) == Hold(resume_form.HOLD_CONTAINMENT_MOVED)
    # The next frame draws it contained, and the press after that launches it so.
    assert form.contained
    outcome = press(form, gate, checkout=own)
    assert isinstance(outcome, Launch), outcome
    assert outcome.spec.containment == sandbox.containment_settings()


def test_a_record_that_disappears_after_the_form_opened_holds_the_press(
    monkeypatch: pytest.MonkeyPatch, work: Path, own: str
) -> None:
    """Shown contained, found uncontained (a file removed): nothing starts on that press."""
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    _, form = _form(work, own, Policy.PERMISSIVE)
    assert form.contained
    monkeypatch.setattr(launcher, "recorded_contained", lambda session_id: False)
    gate = _answered()
    assert press(form, gate, checkout=own) == Hold(resume_form.HOLD_CONTAINMENT_MOVED)
    assert not form.contained


# -- a STRICT session that was never contained -----------------------------------------


def test_a_never_contained_strict_resume_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, work: Path, own: str
) -> None:
    _ran(Policy.STRICT, contained=False, cwd=work)
    _kept(ECHO)
    forms, form = _form(work, own, Policy.STRICT)
    assert not form.recorded_contained and not form.contained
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
        contained=False,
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
    """The file's ``contained`` is the last run's again; the resume reads another key."""
    row = _row(_see(_closed(_FULL)), "contained")
    assert row.value == "yes"
    assert "of its last run" in row.note
    assert "any run" not in row.note


# -- New Task's picked session: the same rule -------------------------------------------


def _picked(
    cwd: Path | str, rung: Policy, gate: launcher.VersionGate | None = None
) -> LauncherState:
    """New Task with ``SESSION`` picked from its list, ``rung`` on the dial."""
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
    state = LauncherState(task="carry on", cwd=str(cwd), policy=rung)
    state.picker = _loaded(row)
    state.picker.pick(row, state.cwd)
    if gate is not None:
        state.version_gate = gate
    return state


def _counting(answer: launcher.Prober) -> tuple[launcher.Prober, list[int]]:
    asked: list[int] = []

    def prober() -> cli_version.FloorCheck:
        asked.append(1)
        return answer()

    return prober, asked


def _picker_notice(state: LauncherState, prober: launcher.Prober = _meets) -> Notice:
    return launcher._gate_notice(state, prober=prober, subagent_cap=None)


def test_a_picked_record_contained_permissive_resume_is_shown_contained(work: Path) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    state = _picked(work, Policy.PERMISSIVE, _answered())
    assert state.picker.recorded_contained and state.resume_contained
    assert state.launch_hold() is None
    shown = _picker_notice(state)
    assert shown.line == launcher.RECORDED_CONTAINED_LINE
    assert shown.help is not None and launcher.RECORDED_PARAGRAPH in shown.help.paragraphs
    pressed = state.press()
    assert pressed is not None
    assert pressed.policy is Policy.PERMISSIVE
    assert pressed.containment == sandbox.containment_settings()


def test_a_picked_record_contained_resume_holds_until_the_draw_has_read_the_cli(
    work: Path,
) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    state = _picked(work, Policy.PERMISSIVE)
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
def test_a_picked_record_contained_resume_holds_on_an_old_cli_under_every_rung(
    rung: Policy, work: Path
) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    state = _picked(work, rung, _answered(_below))
    assert state.launch_hold() == launcher.RESUME_HOLD_RECORDED_CLI
    if rung is not Policy.AUTONOMOUS:
        assert _picker_notice(state).line == launcher.RECORDED_CLI_LINE
    assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_RECORDED_CLI)
    assert state.press() is None


@pytest.mark.parametrize("rung", list(Policy))
def test_a_picked_record_contained_resume_holds_in_a_refused_directory_under_every_rung(
    rung: Policy,
) -> None:
    _ran(Policy.PERMISSIVE, contained=True, cwd=Path(INSIDE_THE_CHECKOUT))
    state = _picked(INSIDE_THE_CHECKOUT, rung, _answered())
    refusal = state.containment_refusal()
    assert refusal is not None
    assert launcher.REFUSAL_HOLDS_RECORDED in refusal
    assert launcher.REFUSAL_HOLDS not in refusal
    assert state.launch_hold() == launcher.RESUME_HOLD_RECORDED_REFUSED
    if rung is not Policy.AUTONOMOUS:
        assert _picker_notice(state).line == launcher.RECORDED_REFUSED_LINE
    assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_RECORDED_REFUSED)
    assert state.press() is None


@pytest.mark.parametrize("flip", ["appears", "disappears"])
def test_a_picked_record_that_changes_before_the_press_holds_it(
    flip: str, monkeypatch: pytest.MonkeyPatch, work: Path
) -> None:
    if flip == "appears":
        _ran(Policy.PERMISSIVE, contained=False, cwd=work)
    else:
        _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    state = _picked(work, Policy.PERMISSIVE, _answered())
    shown = state.resume_contained
    state.launch_hold()
    if flip == "appears":
        _ran(Policy.PERMISSIVE, contained=True, cwd=work)
    else:

        def found(session_id: str) -> bool:
            return False

        monkeypatch.setattr(launcher, "recorded_contained", found)
    assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_CONTAINMENT_MOVED)
    assert state.resume_contained is not shown
    # The next press is of what the screen now shows.
    state.launch_hold()
    again = state.press()
    assert again is not None
    assert (again.containment is not None) is state.resume_contained


def test_a_picked_never_contained_strict_resume_is_unchanged(work: Path) -> None:
    _ran(Policy.STRICT, contained=False, cwd=work)
    state = _picked(work, Policy.STRICT)
    assert not state.picker.recorded_contained and not state.resume_contained
    assert state.launch_hold() is None
    prober, asked = _counting(_meets)
    shown = _picker_notice(state, prober)
    assert asked == [] and not state.version_gate.checking
    dial = launcher.dial_text(Policy.STRICT, Policy.STRICT)
    assert shown.line == dial.adds
    assert state.shown_grants() is None
    pressed = state.press()
    assert pressed is not None and pressed.containment is None


def test_a_picked_never_contained_session_in_the_checkout_still_resumes_lower() -> None:
    _ran(Policy.STRICT, contained=False, cwd=Path(INSIDE_THE_CHECKOUT))
    state = _picked(INSIDE_THE_CHECKOUT, Policy.AUTONOMOUS, _answered())
    refusal = state.containment_refusal()
    assert refusal is not None and launcher.REFUSAL_HOLDS in refusal
    assert state.launch_hold() == launcher.RESUME_HOLD_REFUSED.format(rung="autonomous")
    state.policy = Policy.STRICT
    pressed = state.press()
    assert pressed is not None and pressed.containment is None
