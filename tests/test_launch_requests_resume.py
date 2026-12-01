"""
A session started from a request stays one across every resume. The flag
``LaunchSpec.from_request`` gets marked in the session's file by
``fleetsync.launched``, read again at each resume press, and handed to
``launcher.resume_spec``. A resumed requested session therefore gets
``request_refusal`` and no callback, which is what a first run gets. A file
older than the key resumes as the operator's own session.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pptmstr import fleetsync, launchrequest, sessionfile, templates
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.model import LaunchSpec
from pptmstr.sessions import SessionRow
from pptmstr.ui import launcher, resume_form
from pptmstr.ui.launcher import LauncherState, SessionPicker
from tests.test_launch_requests_untrusted import _app, _gated, _requested_spec

REQUESTED = "aaaaaaaa-1111-2222-3333-444444444444"
OPERATORS = "bbbbbbbb-1111-2222-3333-444444444444"


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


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


def _ran(session_id: str, spec: LaunchSpec) -> None:
    """What ``app._note_started`` has written once a run of ``spec`` reached the CLI."""
    change = fleetsync.launched(spec, session_id, Policy.STRICT, False, time.time())
    written = sessionfile.update(session_id, {**change.once, **change.keys})
    assert isinstance(written, sessionfile.Written), written


def _pressed(session_id: str, work: Path, own: str) -> LaunchSpec:
    """A press of the resume form's button for ``session_id``, which must start."""
    forms = resume_form.ResumeForms()
    form = forms.open_for(
        session_id=session_id,
        cwd=str(work),
        task="build Y",
        template=None,
        policy=Policy.STRICT,
        contained=False,
        model="m",
        subagent_cap=None,
        brief=None,
        last_message="carry on",
    )
    form.refresh(checkout=own)
    outcome = resume_form.press(form, launcher.VersionGate(), checkout=own)
    assert isinstance(outcome, resume_form.Launch), outcome
    return outcome.spec


def _picked(session_id: str, work: Path) -> LaunchSpec:
    """New Task's resume of ``session_id``, picked from its list."""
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
    state = LauncherState(task="carry on", cwd=str(work), policy=Policy.STRICT)
    state.picker = picker
    state.picker.pick(row, state.cwd)
    spec = state.resumed()
    assert isinstance(spec, LaunchSpec), spec
    return spec


def _session(bridge: Bridge, spec: LaunchSpec) -> Any:
    from pptmstr import app

    state = _app(bridge)
    outcome = bridge.submit(app._go(state, spec, templates.SOLO, "resume")).result(timeout=5.0)
    assert isinstance(outcome, app.LaunchStarted), outcome
    return state.ran[outcome.session_id]


def _refused(bridge: Bridge, session: Any) -> None:
    assert session.launch_requested is None and session.measure_request is None
    assert session.request_refusal == launchrequest.FROM_A_REQUESTED_SESSION
    assert launchrequest.FROM_A_REQUESTED_SESSION in _gated(bridge, session)


def test_a_requested_session_resumed_once_and_twice_is_still_refused(
    bridge: Bridge, work: Path, own: str
) -> None:
    _ran(REQUESTED, _requested_spec())
    for _ in range(2):
        spec = _pressed(REQUESTED, work, own)
        assert spec.resume == REQUESTED and spec.from_request is True
        _refused(bridge, _session(bridge, spec))
        # The resumed run reaches the CLI and its file is written again.
        _ran(REQUESTED, spec)
    found = sessionfile.read(REQUESTED)
    assert isinstance(found, sessionfile.SessionFile) and found.from_request


def test_new_tasks_resume_of_a_requested_session_is_refused_too(bridge: Bridge, work: Path) -> None:
    _ran(REQUESTED, _requested_spec())
    for _ in range(2):
        spec = _picked(REQUESTED, work)
        assert spec.from_request is True
        _refused(bridge, _session(bridge, spec))
        _ran(REQUESTED, spec)


def test_no_later_launch_clears_the_mark(work: Path, own: str) -> None:
    """
    ``launched`` writes the key true or not at all. A resume built without the
    mark, from some surface that did not read it, still cannot erase it.
    """
    _ran(REQUESTED, _requested_spec())
    _ran(REQUESTED, LaunchSpec(task="t", model="m", cwd=str(work), resume=REQUESTED))
    assert launcher.recorded_from_request(REQUESTED) is True
    assert _pressed(REQUESTED, work, own).from_request is True


def test_an_old_session_file_resumes_as_an_operator_session(
    bridge: Bridge, work: Path, own: str
) -> None:
    """A file written before the key existed, exactly as that build left it."""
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
                "policy": "strict",
                "contained": False,
            }
        )
    )
    for spec in (_pressed(OPERATORS, work, own), _picked(OPERATORS, work)):
        assert spec.from_request is False
        session = _session(bridge, spec)
        assert session.request_refusal is None
        assert session.launch_requested is not None
        assert session.measure_request is not None


def test_an_operator_launch_never_writes_the_key(work: Path) -> None:
    _ran(OPERATORS, LaunchSpec(task="t", model="m", cwd=str(work)))
    path = sessionfile.file_path(OPERATORS)
    assert path is not None
    assert "from_request" not in json.loads(path.read_text())
    assert launcher.recorded_from_request(OPERATORS) is False


def test_a_session_with_no_file_resumes_as_an_operator_session(work: Path, own: str) -> None:
    assert sessionfile.read(OPERATORS) == sessionfile.Absent()
    assert _pressed(OPERATORS, work, own).from_request is False


@pytest.mark.parametrize("stated", ["true", 1, None, [True]])
def test_a_mark_that_is_not_a_bool_reads_as_false(stated: object) -> None:
    found = sessionfile.decode({"from_request": stated}, session_id=REQUESTED)
    assert isinstance(found, sessionfile.SessionFile) and found.from_request is False
