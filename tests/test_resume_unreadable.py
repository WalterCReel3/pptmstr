"""
A session whose file is there and cannot be read is resumed as the safer
answer to each question the file would have settled, and is not held for it.
Whether a request sandboxed it is unknown, so it resumes contained under the
rung the operator chose (``launcher.recorded_contained`` is None, which
``launcher.resume_spec`` contains); whether a request started it is unknown,
so it resumes as a requested session, which may not request
(``launcher.recorded_from_request`` is True, and ``app`` gives such a session
``request_refusal`` and no ``launch_requested``). A contained resume's own
holds -- a refused directory, a CLI that cannot contain -- still apply, under
every rung. A session with no file at all resumes as before: as its rung
decides, and as the operator's own.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pptmstr import sessionfile
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy, requires_containment
from pptmstr.model import LaunchSpec
from pptmstr.ui import launcher, resume_form
from pptmstr.ui.launcher import LauncherState
from pptmstr.ui.resume_form import Hold, Launch, ResumeForm, press
from pptmstr.ui.widgets import Notice
from tests.test_launcher import INSIDE_THE_CHECKOUT
from tests.test_resume_form import ECHO, SESSION, _kept
from tests.test_resume_form_contained import (
    _answered,
    _below,
    _form,
    _notice,
    _picked,
    _picker_notice,
)

UNDER = [Policy.STRICT, Policy.PERMISSIVE]
OTHER = "dddddddd-1111-2222-3333-444444444444"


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


def _unreadable(how: str, cwd: Path | str) -> None:
    """Leave ``SESSION``'s session.json in a state ``sessionfile.read`` refuses."""
    path = sessionfile.file_path(SESSION)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    if how == "bad-json":
        path.write_text("{not json")
    elif how == "other-id":
        # Says it is uncontained and the operator's own, of another session.
        path.write_text(json.dumps({"session_id": OTHER, "cwd": str(cwd), "from_request": False}))
    else:
        path.mkdir()
    assert isinstance(sessionfile.read(SESSION), sessionfile.Unreadable)


HOW = ["bad-json", "other-id", "not-a-file"]


def _contained(spec: LaunchSpec) -> bool:
    return spec.containment == sandbox.containment_settings()


def _form_spec(form: ResumeForm, own: str) -> LaunchSpec:
    outcome = press(form, _answered(), checkout=own)
    assert isinstance(outcome, Launch), outcome
    return outcome.spec


def _picker_spec(state: LauncherState) -> LaunchSpec:
    _picker_notice(state)  # what the press is compared with is what was drawn
    assert state.launch_hold() is None
    spec = state.press()
    assert spec is not None
    return spec


# -- the two readers -------------------------------------------------------------------


@pytest.mark.parametrize("how", HOW)
def test_an_unreadable_file_reads_as_contained_unknown_and_requested(how: str, work: Path) -> None:
    _unreadable(how, work)
    assert launcher.recorded_contained(SESSION) is None
    assert launcher.recorded_from_request(SESSION) is True


def test_no_file_reads_as_the_operators_own_uncontained_session() -> None:
    assert isinstance(sessionfile.read(SESSION), sessionfile.Absent)
    assert launcher.recorded_contained(SESSION) is False
    assert launcher.recorded_from_request(SESSION) is False


# -- resumed contained, at the operator's rung, unable to request ------------------------


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("rung", list(Policy))
def test_the_form_resumes_it_contained_at_the_chosen_rung_and_unable_to_request(
    how: str, rung: Policy, work: Path, own: str
) -> None:
    _unreadable(how, work)
    _, form = _form(work, own, rung)
    assert form.recorded_contained is None and form.contained
    assert form.hold(form.shown, _answered()) is None  # type: ignore[arg-type]
    spec = _form_spec(form, own)
    assert spec.policy is rung
    assert _contained(spec)
    assert spec.from_request is True


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("rung", list(Policy))
def test_the_picker_resumes_it_contained_at_the_chosen_rung_and_unable_to_request(
    how: str, rung: Policy, work: Path
) -> None:
    _unreadable(how, work)
    state = _picked(work, rung, _answered())
    assert state.picker.recorded_contained is None and state.resume_contained
    spec = _picker_spec(state)
    assert spec.policy is rung
    assert _contained(spec)
    assert spec.from_request is True


@pytest.mark.parametrize("rung", list(Policy))
def test_no_file_resumes_as_its_rung_decides_and_may_request(
    rung: Policy, work: Path, own: str
) -> None:
    _, form = _form(work, own, rung)
    assert form.recorded_contained is False
    form_spec = _form_spec(form, own)
    picker_spec = _picker_spec(_picked(work, rung, _answered()))
    for spec in (form_spec, picker_spec):
        assert spec.from_request is False
        assert _contained(spec) is requires_containment(rung)


@pytest.mark.parametrize("rung", list(Policy))
def test_resume_spec_contains_an_unknown_record_under_every_rung(rung: Policy) -> None:
    built = launcher.resume_spec(
        session_id="s",
        cwd="/srv/repo",
        policy=rung,
        refusal=None,
        gate=_answered(),
        task="t",
        task_is_label=False,
        message="m",
        model="m",
        template=None,
        brief=None,
        subagent_cap=None,
        from_request=True,
        contained=None,
    )
    assert isinstance(built, LaunchSpec)
    assert built.policy is rung and _contained(built)


# -- what each surface says --------------------------------------------------------------


def _says_unreadable(shown: Notice, line: str) -> None:
    assert shown.line == line
    assert shown.help is not None
    assert launcher.UNREADABLE_PARAGRAPH in shown.help.paragraphs


@pytest.mark.parametrize("rung", UNDER)
def test_both_surfaces_say_it_resumes_sandboxed_and_cannot_request(
    rung: Policy, work: Path, own: str
) -> None:
    _unreadable("bad-json", work)
    _, form = _form(work, own, rung)
    _says_unreadable(_notice(form, _answered()), launcher.UNREADABLE_LINE)
    _says_unreadable(_picker_notice(_picked(work, rung, _answered())), launcher.UNREADABLE_LINE)
    assert launcher.UNREADABLE_LINE == (
        "this session's file can't be read; it resumes sandboxed and cannot request sessions"
    )


def test_under_the_top_rung_the_alarm_stands_with_the_unreadable_file_behind_it(
    work: Path, own: str
) -> None:
    _unreadable("bad-json", work)
    _, form = _form(work, own, Policy.AUTONOMOUS)
    _says_unreadable(_notice(form, _answered()), launcher.LOUD_LINE)
    picked = _picked(work, Policy.AUTONOMOUS, _answered())
    _says_unreadable(_picker_notice(picked), launcher.LOUD_LINE)


def test_the_form_offers_its_kept_grants_as_a_contained_resume(work: Path, own: str) -> None:
    _unreadable("bad-json", work)
    _kept(ECHO)
    _, form = _form(work, own, Policy.STRICT)
    assert form.shown is not None
    shown = form.shown_grants(form.shown)
    assert shown is not None and [k.line for k in shown] == [ECHO]


# -- a contained resume's own holds still apply ------------------------------------------


@pytest.mark.parametrize("rung", list(Policy))
def test_an_old_cli_holds_it_under_every_rung(rung: Policy, work: Path, own: str) -> None:
    _unreadable("bad-json", work)
    below = _answered(_below)
    _, form = _form(work, own, rung)
    assert form.hold(form.shown, below) == launcher.RESUME_HOLD_UNREADABLE_CLI  # type: ignore[arg-type]
    if rung is not Policy.AUTONOMOUS:
        assert _notice(form, below).line == launcher.RECORDED_CLI_LINE
    assert press(form, below, checkout=own) == Hold(launcher.RESUME_HOLD_UNREADABLE_CLI)
    state = _picked(work, rung, below)
    assert state.launch_hold() == launcher.RESUME_HOLD_UNREADABLE_CLI
    assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_UNREADABLE_CLI)
    assert state.press() is None


@pytest.mark.parametrize("rung", list(Policy))
def test_an_unread_cli_holds_it_under_every_rung(rung: Policy, work: Path, own: str) -> None:
    _unreadable("bad-json", work)
    _, form = _form(work, own, rung)
    unread = launcher.VersionGate()
    assert form.hold(form.shown, unread) == resume_form.HOLD_CHECKING  # type: ignore[arg-type]
    assert _picked(work, rung).launch_hold() == launcher.RESUME_HOLD_CHECKING


@pytest.mark.parametrize("rung", list(Policy))
def test_a_refused_directory_holds_it_under_every_rung(rung: Policy, own: str) -> None:
    inside = Path(own) / "pptmstr"
    _unreadable("bad-json", inside)
    gate = _answered()
    _, form = _form(inside, own, rung)
    assert form.shown is not None and form.shown.refusal is not None
    # The refusal does not send the operator to a dial that cannot help.
    assert launcher.REFUSAL_HOLDS_UNREADABLE in form.shown.refusal
    assert launcher.REFUSAL_HOLDS not in form.shown.refusal
    assert form.hold(form.shown, gate) == launcher.RESUME_HOLD_UNREADABLE_REFUSED
    if rung is not Policy.AUTONOMOUS:
        assert _notice(form, gate).line == launcher.UNREADABLE_REFUSED_LINE
    assert press(form, gate, checkout=own) == Hold(launcher.RESUME_HOLD_UNREADABLE_REFUSED)


@pytest.mark.parametrize("rung", list(Policy))
def test_a_picked_one_in_a_refused_directory_is_held_under_every_rung(rung: Policy) -> None:
    _unreadable("bad-json", INSIDE_THE_CHECKOUT)
    state = _picked(INSIDE_THE_CHECKOUT, rung, _answered())
    refusal = state.containment_refusal()
    assert refusal is not None and launcher.REFUSAL_HOLDS_UNREADABLE in refusal
    assert state.launch_hold() == launcher.RESUME_HOLD_UNREADABLE_REFUSED
    if rung is not Policy.AUTONOMOUS:
        assert _picker_notice(state).line == launcher.UNREADABLE_REFUSED_LINE
    assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_UNREADABLE_REFUSED)
    assert state.press() is None


# -- a file that changes between the draw and the press ----------------------------------


@pytest.mark.parametrize("surface", ["form", "picker"])
def test_a_file_that_becomes_unreadable_after_the_draw_holds_the_press(
    surface: str, work: Path, own: str
) -> None:
    """Drawn as no record, found unreadable at the press: nothing starts on that press."""
    if surface == "form":
        _, form = _form(work, own, Policy.STRICT)
        _unreadable("bad-json", work)
        assert press(form, _answered(), checkout=own) == Hold(
            launcher.RESUME_HOLD_CONTAINMENT_MOVED
        )
    else:
        state = _picked(work, Policy.STRICT, _answered())
        _picker_notice(state)
        _unreadable("bad-json", work)
        assert state.resumed() == launcher.ResumeHeld(launcher.RESUME_HOLD_CONTAINMENT_MOVED)
