"""
A resume is sandboxed exactly when its rung requires it, whichever surface
presses it and whatever the session's file says (S19 as revised 2026-11-29):
the level decides the sandbox, for requested sessions too. What a requested
session keeps across resumes is ``from_request``, so it never requests.

``fleetsync.launched`` writes no ``contained_by_request``, and a file an older
build left with the key is read as though it had none. A file that is there and
cannot be read is ``tests/test_resume_unreadable.py``'s.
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
from tests.test_new_task_trust import trust_landed

REQUESTED = "cccccccc-1111-2222-3333-444444444444"
OPERATORS = "dddddddd-1111-2222-3333-444444444444"
SURFACES = ["form", "picker"]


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


def _requested(policy: Policy, *, requester_contained: bool = False) -> LaunchSpec:
    """A session started from a STRICT requester's request for ``policy``."""
    requester = Requester(("sess-requester", None), Policy.STRICT, requester_contained, "/repo")
    asked = Asked(branch="feat-x", task="t\nu", reason="r", policy=policy)
    spec = launchrequest.spec_for(
        asked,
        requester,
        PLAN,
        model="m",
        session_base=None,
        containment=sandbox.containment_settings(),
    )
    assert spec.policy is policy and spec.from_request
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
    A read of a CLI that can contain. A contained resume holds until the
    version is read (``launcher.resume_gate_hold``).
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
        # What the form opened with is the last run's, for display; it decides nothing.
        contained=True,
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
    # What a drawn frame leaves: the directory's trust reading, at a rung that asks it.
    trust_landed(state)
    return state.resumed()


def _contained(spec: LaunchSpec) -> bool:
    return spec.containment == sandbox.containment_settings()


def _resume(surface: str, session_id: str, work: Path, own: str, policy: Policy) -> LaunchSpec:
    if surface == "form":
        return _pressed(session_id, work, own, policy)
    return _picked(session_id, work, policy)


def _write(session_id: str, work: Path, **stated: object) -> None:
    """A session file as some build left it."""
    path = sessionfile.file_path(session_id)
    assert path is not None
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "format": 1,
                "session_id": session_id,
                "in_fleet": True,
                "task": "build Y",
                "model": "m",
                "cwd": str(work),
                "policy": "permissive",
                **stated,
            }
        )
    )


# -- the level decides, for requested sessions too ---------------------------------------


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("policy", launcher.POLICIES)
def test_a_requested_session_resumes_sandboxed_exactly_when_its_rung_requires_it(
    surface: str, policy: Policy, work: Path, own: str
) -> None:
    """
    Started from a contained requester's request, which no longer carries a
    sandbox: every resume of it, at every rung, is the rung's, and it stays a
    requested session.
    """
    _ran(REQUESTED, _requested(Policy.PERMISSIVE, requester_contained=True))
    for _ in range(2):
        spec = _resume(surface, REQUESTED, work, own, policy)
        assert spec.resume == REQUESTED and spec.policy is policy
        assert _contained(spec) is (policy is Policy.AUTONOMOUS)
        assert spec.from_request
        _ran(REQUESTED, spec)


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_a_requested_session_below_autonomous_starts_unsandboxed(policy: Policy) -> None:
    spec = _requested(policy, requester_contained=True)
    assert spec.containment is None and spec.from_request


def test_a_requested_autonomous_session_starts_sandboxed() -> None:
    spec = _requested(Policy.AUTONOMOUS)
    assert _contained(spec) and spec.from_request


@pytest.mark.parametrize("surface", SURFACES)
def test_a_requested_autonomous_session_resumed_strict_is_unsandboxed_and_cannot_request(
    surface: str, work: Path, own: str
) -> None:
    """A mode change is a restart at the new level; ``from_request`` is what stays."""
    _ran(REQUESTED, _requested(Policy.AUTONOMOUS))
    spec = _resume(surface, REQUESTED, work, own, Policy.STRICT)
    assert spec.policy is Policy.STRICT and spec.containment is None
    assert spec.from_request


@pytest.mark.parametrize("surface", SURFACES)
def test_from_request_survives_resumes_at_every_rung(surface: str, work: Path, own: str) -> None:
    """
    Written true and never false: a resume is the operator's launch, and still
    no resume clears the mark that bounds requests to one deep.
    """
    _ran(REQUESTED, _requested(Policy.STRICT))
    for policy in (Policy.AUTONOMOUS, Policy.STRICT, Policy.PERMISSIVE, Policy.STRICT):
        spec = _resume(surface, REQUESTED, work, own, policy)
        assert spec.from_request, policy
        _ran(REQUESTED, spec)
        assert launcher.recorded_from_request(REQUESTED)


# -- the operator's own sessions -----------------------------------------------------------


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_an_operator_session_resumes_uncontained_below_autonomous(
    surface: str, policy: Policy, work: Path, own: str
) -> None:
    _ran(OPERATORS, LaunchSpec(task="t", model="m", cwd=str(work), policy=policy))
    for _ in range(2):
        spec = _resume(surface, OPERATORS, work, own, policy)
        assert spec.containment is None and not spec.from_request
        _ran(OPERATORS, spec)


@pytest.mark.parametrize("surface", SURFACES)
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
    # The last run was contained, and says so for display; it binds no resume.
    assert json.loads(path.read_text())["contained"] is True
    spec = _resume(surface, OPERATORS, work, own, Policy.STRICT)
    assert spec.policy is Policy.STRICT and spec.containment is None


def test_a_session_with_no_file_resumes_as_its_rung_decides(work: Path, own: str) -> None:
    assert sessionfile.read(OPERATORS) == sessionfile.Absent()
    assert _pressed(OPERATORS, work, own, Policy.PERMISSIVE).containment is None
    assert _contained(_pressed(OPERATORS, work, own, Policy.AUTONOMOUS))


# -- files an older build left -------------------------------------------------------------


@pytest.mark.parametrize(
    "stated",
    [
        {"contained": False},
        {},
        {"contained": True},
        {"contained": True, "policy": "autonomous"},
        {"contained": True, "from_request": True},
        {"contained": True, "from_request": True, "contained_by_request": True},
    ],
    ids=["false", "no-key", "true", "autonomous-true", "requested-true", "by-request"],
)
@pytest.mark.parametrize("surface", SURFACES)
def test_an_old_session_file_resumes_as_its_rung_decides(
    stated: dict[str, object], surface: str, work: Path, own: str
) -> None:
    """Whatever the file says of earlier runs, ``contained_by_request`` included."""
    _write(OPERATORS, work, **stated)
    for policy in launcher.POLICIES:
        spec = _resume(surface, OPERATORS, work, own, policy)
        assert _contained(spec) is (policy is Policy.AUTONOMOUS), policy
        assert spec.from_request is bool(stated.get("from_request", False))


def test_an_old_contained_by_request_key_is_ignored_and_kept(work: Path) -> None:
    """Read as an unknown key: not a field, and written back as it was."""
    _write(REQUESTED, work, contained_by_request=True, from_request=True)
    found = sessionfile.read(REQUESTED)
    assert isinstance(found, sessionfile.SessionFile) and found.from_request
    assert not hasattr(found, "contained_by_request")
    _ran(REQUESTED, LaunchSpec(task="t", model="m", cwd=str(work), resume=REQUESTED))
    path = sessionfile.file_path(REQUESTED)
    assert path is not None
    assert json.loads(path.read_text())["contained_by_request"] is True


# -- the rule itself -----------------------------------------------------------------------


@pytest.mark.parametrize("policy", launcher.POLICIES)
def test_resume_spec_contains_exactly_when_the_rung_requires_it(policy: Policy) -> None:
    """
    A resume that will be contained is held on an unanswered gate; on a CLI that
    can contain, it is contained exactly when its rung is ``AUTONOMOUS``.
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
            from_request=True,
        )

    will_contain = policy is Policy.AUTONOMOUS
    unread = built(launcher.VersionGate())
    if will_contain:
        assert unread == launcher.ResumeHeld(launcher.RESUME_HOLD_CHECKING)
    else:
        assert isinstance(unread, LaunchSpec) and not _contained(unread)
    read = built(_can_contain())
    assert isinstance(read, LaunchSpec)
    assert _contained(read) is will_contain and read.from_request


@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("resume", [None, REQUESTED])
@pytest.mark.parametrize("contained", [False, True])
def test_no_launch_writes_contained_by_request(
    from_request: bool, resume: str | None, contained: bool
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
    assert "contained_by_request" not in change.keys and "contained_by_request" not in change.once
    # ``from_request`` is still written true and never false.
    assert change.keys.get("from_request") is (True if from_request else None)
