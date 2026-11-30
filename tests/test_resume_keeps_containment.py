"""
A session a request started sandboxed is never resumed with less. The request's
run can be contained under a rung that does not itself require the sandbox
(``launchrequest.contained``, S19); that run, and only that run, marks its file
``contained_by_request`` (``fleetsync.launched``), each resume press reads it
again (``launcher.recorded_contained``) and ``launcher.resume_spec`` contains
the spec when the file says so or the rung requires it.

The operator's own contained runs -- every AUTONOMOUS one -- set no mark, so a
lower rung later resumes as it decides; ``contained`` in the file is the last
run's, for display, and decides nothing. A file without the mark resumes as its
rung alone decides, which is how every file an older build left resumes. A file
that is there and cannot be read is ``tests/test_resume_unreadable.py``'s.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from pptmstr import cli_version, fleetsync, launchrequest, sessionfile
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Asked, Requester
from pptmstr.model import LaunchSpec
from pptmstr.sessions import SessionRow
from pptmstr.ui import launcher, resume_form
from pptmstr.ui.launcher import LauncherState, SessionPicker
from tests.test_launch_requests_untrusted import PLAN

REQUESTED = "cccccccc-1111-2222-3333-444444444444"
OPERATORS = "dddddddd-1111-2222-3333-444444444444"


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


def _requested_contained_permissive() -> LaunchSpec:
    """A PERMISSIVE session started from a contained requester's request."""
    requester = Requester(("sess-requester", None), Policy.PERMISSIVE, True, "/repo")
    asked = Asked(branch="feat-x", task="t\nu", reason="r", policy=Policy.PERMISSIVE)
    spec = launchrequest.spec_for(
        asked,
        requester,
        PLAN,
        model="m",
        session_base=None,
        containment=sandbox.containment_settings(),
    )
    assert spec.policy is Policy.PERMISSIVE and spec.containment is not None
    return spec


def _ran(session_id: str, spec: LaunchSpec) -> None:
    """What ``app._note_started`` has written once a run of ``spec`` reached the CLI."""
    assert spec.policy is not None
    change = fleetsync.launched(
        spec, session_id, spec.policy, sandbox.is_contained(spec.containment), time.time()
    )
    written = sessionfile.update(session_id, {**change.once, **change.keys})
    assert isinstance(written, sessionfile.Written), written


def _can_contain() -> launcher.VersionGate:
    """
    A read of a CLI that can contain. A contained resume, by its rung or by its
    record, holds until the version is read (``launcher.resume_gate_hold``).
    """
    gate = launcher.VersionGate()
    worker = gate.request(
        prober=lambda: cli_version.MeetsFloor("2.1.300", (2, 1, 300), cli_version.SANDBOX_FLOOR)
    )
    assert worker is not None
    worker.join()
    gate.poll()
    return gate


def _pressed(session_id: str, work: Path, own: str, policy: Policy) -> LaunchSpec:
    """A press of the resume form's button for ``session_id``, which must start."""
    outcome = _press(session_id, work, own, policy)
    assert isinstance(outcome, resume_form.Launch), outcome
    return outcome.spec


def _press(
    session_id: str, work: Path, own: str, policy: Policy
) -> resume_form.Launch | resume_form.Hold:
    """A press of the resume form's button for ``session_id``, whatever it gives."""
    forms = resume_form.ResumeForms()
    form = forms.open_for(
        session_id=session_id,
        cwd=str(work),
        task="build Y",
        template=None,
        policy=policy,
        # What the form opened with is not what decides: the press reads the file.
        contained=False,
        model="m",
        subagent_cap=None,
        brief=None,
        last_message="carry on",
    )
    # The form opens on STRICT whatever the session last ran under; the
    # operator turns the dial.
    form.policy = policy
    form.refresh(checkout=own)
    return resume_form.press(form, _can_contain(), checkout=own)


def _picked(session_id: str, work: Path, policy: Policy) -> LaunchSpec:
    """New Task's resume of ``session_id``, picked from its list."""
    spec = _pick(session_id, work, policy)
    assert isinstance(spec, LaunchSpec), spec
    return spec


def _pick(session_id: str, work: Path, policy: Policy) -> LaunchSpec | launcher.ResumeHeld:
    """New Task's resume of ``session_id``, picked from its list, whatever it gives."""
    row = SessionRow(
        session_id=session_id,
        cwd=str(work),
        git_branch=None,
        summary="build Y",
        first_prompt=None,
        created_at=None,
        last_modified=0,
        tag=None,
    )
    picker = SessionPicker()
    worker = picker.request_scan(str(work), scanner=lambda cwd: ((row,), {}))
    assert worker is not None
    worker.join(timeout=5.0)
    picker.poll()
    state = LauncherState(task="carry on", cwd=str(work), policy=policy)
    state.picker = picker
    state.picker.pick(row, state.cwd)
    state.version_gate = _can_contain()
    return state.resumed()


def _contained(spec: LaunchSpec) -> bool:
    return spec.containment == sandbox.containment_settings()


@pytest.mark.parametrize("surface", ["form", "picker"])
def test_a_requested_permissive_contained_session_stays_contained_across_resumes(
    surface: str, work: Path, own: str
) -> None:
    _ran(REQUESTED, _requested_contained_permissive())
    for _ in range(2):
        if surface == "form":
            spec = _pressed(REQUESTED, work, own, Policy.PERMISSIVE)
        else:
            spec = _picked(REQUESTED, work, Policy.PERMISSIVE)
        assert spec.resume == REQUESTED and spec.policy is Policy.PERMISSIVE
        assert _contained(spec)
        # The resumed run reaches the CLI and its file is written again.
        _ran(REQUESTED, spec)
    assert launcher.recorded_contained(REQUESTED) is True


def test_a_resume_under_a_lower_rung_is_still_contained(work: Path, own: str) -> None:
    """The operator dialled a contained PERMISSIVE session down to STRICT."""
    _ran(REQUESTED, _requested_contained_permissive())
    assert _contained(_pressed(REQUESTED, work, own, Policy.STRICT))
    assert _contained(_picked(REQUESTED, work, Policy.STRICT))


def test_no_later_launch_clears_the_mark(work: Path, own: str) -> None:
    """A run that started without the sandbox cannot erase the record that one had it."""
    _ran(REQUESTED, _requested_contained_permissive())
    _ran(
        REQUESTED,
        LaunchSpec(task="t", model="m", cwd=str(work), resume=REQUESTED, policy=Policy.STRICT),
    )
    assert launcher.recorded_contained(REQUESTED) is True
    assert _contained(_pressed(REQUESTED, work, own, Policy.STRICT))


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_an_operator_session_never_contained_resumes_uncontained(
    policy: Policy, work: Path, own: str
) -> None:
    _ran(OPERATORS, LaunchSpec(task="t", model="m", cwd=str(work), policy=policy))
    path = sessionfile.file_path(OPERATORS)
    assert path is not None
    stored = json.loads(path.read_text())
    assert stored["contained"] is False and "contained_by_request" not in stored
    assert launcher.recorded_contained(OPERATORS) is False
    for _ in range(2):
        spec = _pressed(OPERATORS, work, own, policy)
        assert spec.containment is None
        _ran(OPERATORS, spec)
    assert _picked(OPERATORS, work, policy).containment is None


@pytest.mark.parametrize(
    "stated",
    [
        {"contained": False},
        {},
        {"contained": True},
        {"contained": True, "policy": "autonomous"},
        {"contained": True, "from_request": True},
    ],
    ids=["false", "no-key", "true", "autonomous-true", "requested-true"],
)
def test_an_old_session_file_resumes_as_today(
    stated: dict[str, object], work: Path, own: str
) -> None:
    """A file as an older build left it: uncontained under a rung that needs no sandbox."""
    path = sessionfile.file_path(OPERATORS)
    assert path is not None
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "format": 1,
                "session_id": OPERATORS,
                "in_fleet": True,
                "task": "build Y",
                "model": "m",
                "cwd": str(work),
                "policy": "permissive",
                **stated,
            }
        )
    )
    for policy in (Policy.STRICT, Policy.PERMISSIVE):
        assert _pressed(OPERATORS, work, own, policy).containment is None
        assert _picked(OPERATORS, work, policy).containment is None


def test_a_session_with_no_file_resumes_as_its_rung_decides(work: Path, own: str) -> None:
    assert sessionfile.read(OPERATORS) == sessionfile.Absent()
    assert launcher.recorded_contained(OPERATORS) is False
    assert _pressed(OPERATORS, work, own, Policy.PERMISSIVE).containment is None


@pytest.mark.parametrize("policy", launcher.POLICIES)
@pytest.mark.parametrize("contained", [False, True])
def test_resume_spec_contains_when_recorded_or_required(policy: Policy, contained: bool) -> None:
    """
    The rule itself. A resume that will be contained -- by its rung or by its
    record -- is held on an unanswered gate; on a CLI that can contain, every
    rung is contained exactly when the record says a run was or the rung
    requires it.
    """

    def built(gate: launcher.VersionGate) -> LaunchSpec | launcher.ResumeHeld:
        return launcher.resume_spec(
            session_id="s",
            cwd="/srv/repo",
            policy=policy,
            refusal=None,
            gate=gate,
            task="t",
            task_is_label=False,
            message="m",
            model="m",
            template=None,
            brief=None,
            subagent_cap=None,
            from_request=False,
            contained=contained,
        )

    will_contain = contained or policy is Policy.AUTONOMOUS
    unread = built(launcher.VersionGate())
    if will_contain:
        assert unread == launcher.ResumeHeld(launcher.RESUME_HOLD_CHECKING)
    else:
        assert isinstance(unread, LaunchSpec) and not _contained(unread)
    read = built(_can_contain())
    assert isinstance(read, LaunchSpec)
    assert _contained(read) is will_contain


# -- the operator's own contained runs set no mark ---------------------------------------


@pytest.mark.parametrize("surface", ["form", "picker"])
def test_an_operator_autonomous_session_resumes_uncontained_under_strict(
    surface: str, work: Path, own: str
) -> None:
    """Every AUTONOMOUS run is contained; the operator dialling down is given full power."""
    _ran(
        OPERATORS,
        LaunchSpec(
            task="t",
            model="m",
            cwd=str(work),
            policy=Policy.AUTONOMOUS,
            containment=sandbox.containment_settings(),
        ),
    )
    path = sessionfile.file_path(OPERATORS)
    assert path is not None
    stored = json.loads(path.read_text())
    # The last run was contained, and says so for display; it binds no resume.
    assert stored["contained"] is True and "contained_by_request" not in stored
    assert launcher.recorded_contained(OPERATORS) is False
    if surface == "form":
        spec = _pressed(OPERATORS, work, own, Policy.STRICT)
    else:
        spec = _picked(OPERATORS, work, Policy.STRICT)
    assert spec.policy is Policy.STRICT and spec.containment is None


def test_an_autonomous_resume_of_an_uncontained_requested_session_sets_no_mark(
    work: Path, own: str
) -> None:
    """
    A resume is always the operator's: an uncontained requested session the
    operator resumed AUTONOMOUS, and so contained, comes back uncontained under
    STRICT after it.
    """
    requester = Requester(("sess-requester", None), Policy.STRICT, False, "/repo")
    asked = Asked(branch="feat-x", task="t\nu", reason="r", policy=Policy.STRICT)
    spec = launchrequest.spec_for(
        asked,
        requester,
        PLAN,
        model="m",
        session_base=None,
        containment=sandbox.containment_settings(),
    )
    assert spec.from_request and spec.containment is None
    _ran(REQUESTED, spec)
    autonomous = _pressed(REQUESTED, work, own, Policy.AUTONOMOUS)
    assert autonomous.from_request and _contained(autonomous)
    _ran(REQUESTED, autonomous)
    assert launcher.recorded_contained(REQUESTED) is False
    assert _pressed(REQUESTED, work, own, Policy.STRICT).containment is None
    assert _picked(REQUESTED, work, Policy.STRICT).containment is None


@pytest.mark.parametrize(
    ("from_request", "resume", "contained", "marked"),
    [
        (True, None, True, True),
        (True, None, False, False),
        (True, REQUESTED, True, False),
        (False, None, True, False),
        (False, OPERATORS, True, False),
    ],
    ids=["request-contained", "request-open", "requested-resume", "operator", "operator-resume"],
)
def test_only_the_run_a_request_started_contained_is_marked(
    from_request: bool, resume: str | None, contained: bool, marked: bool
) -> None:
    spec = LaunchSpec(
        task="t",
        model="m",
        cwd="/w",
        resume=resume,
        policy=Policy.STRICT,
        from_request=from_request,
    )
    change = fleetsync.launched(spec, "s", Policy.STRICT, contained, 1.0)
    assert change.keys["contained"] is contained
    assert change.keys.get("contained_by_request", False) is marked
    # Never written false: no later run clears it.
    assert change.keys.get("contained_by_request") is not False
