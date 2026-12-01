"""
Every launch's cwd is absolute: ``app._start_launch``, which every launch,
resume, restart and request passes, refuses one that is not, so neither
``LaunchSpec``'s default "." nor ``from_record`` of a record naming no
directory starts a session in whatever directory pptmstr runs in. A restart
carries its cwd verbatim (``launcher.restart_spec``), so it is held to the
same check.

Also here, from the same review (rev-mode #3): a move on a session object no
run is behind (``app._move_unrun``) tells the operator nothing was restarted,
since the row pressed said "restarts".
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from pptmstr import app, templates
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.model import AgentRecord, AgentState, LaunchSpec
from pptmstr.settings import Settings
from pptmstr.store import Store
from tests.test_restart_as import _real_launch_state, _reaped, _state
from tests.test_restart_as import bridge as bridge  # the fixture


class _NoSubmit:
    """A pool a refused launch never reaches."""

    def submit(self, *a: object, **k: object) -> None:
        raise AssertionError("a relative cwd reached the pool")


def _go(spec: LaunchSpec) -> object:
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.pool = _NoSubmit()  # type: ignore[assignment]
    return asyncio.run(app._go(state, spec, templates.SOLO, "launch"))


def _record(cwd: str | None) -> AgentRecord:
    return AgentRecord(
        node_id=("s1", None),
        parent=None,
        depth=0,
        state=AgentState.DONE,
        topic="",
        task="audit the parser",
        model="claude-sonnet-5",
        cwd=cwd,
    )


@pytest.mark.parametrize(
    "spec",
    [
        LaunchSpec(task="t", model="m"),
        LaunchSpec(task="t", model="m", cwd=""),
        LaunchSpec(task="t", model="m", cwd="work/repo"),
        LaunchSpec.from_record(_record(None)),
    ],
    ids=["default", "empty", "relative", "from-a-record-with-no-cwd"],
)
def test_a_spec_whose_cwd_is_not_absolute_starts_nothing(spec: LaunchSpec) -> None:
    assert _go(spec) == app.LaunchRefused(app.RELATIVE_CWD.format(cwd=spec.cwd))


def test_a_record_naming_its_directory_is_launched_there() -> None:
    assert LaunchSpec.from_record(_record("/srv/repo")).cwd == "/srv/repo"


def test_a_restart_of_a_session_in_a_relative_directory_is_refused(
    bridge: Bridge, tmp_path: Path
) -> None:
    state, session = _real_launch_state(bridge, tmp_path, Policy.PERMISSIVE)
    session.cwd = "."
    app._restart_as(state, session.node_id, Policy.STRICT)
    _reaped(state)
    assert session.policy is Policy.STRICT, "the narrow is live whatever the restart does"
    (said,) = state.not_done
    assert said.startswith("the session was not restarted under strict")
    assert said.endswith(app.RELATIVE_CWD.format(cwd="."))


# -- a move on a session with no run ---------------------------------------------------


@pytest.mark.parametrize(
    ("start", "level"), [(Policy.PERMISSIVE, Policy.STRICT), (Policy.STRICT, Policy.PERMISSIVE)]
)
def test_a_move_on_a_session_with_no_run_says_nothing_was_restarted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, start: Policy, level: Policy
) -> None:
    state, session, launches = _state(monkeypatch, tmp_path, start, running=False)
    app._restart_as(state, session.node_id, level)
    assert launches.calls == [] and session.policy is level
    assert state.not_done == [app.UNRUN_MOVED.format(level=level.value)]


def test_a_refused_move_on_a_session_with_no_run_says_only_the_refusal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Built under STRICT, so with no containment: AUTONOMOUS is refused it.
    state, session, launches = _state(monkeypatch, tmp_path, Policy.STRICT, running=False)
    app._restart_as(state, session.node_id, Policy.AUTONOMOUS)
    assert launches.calls == [] and session.policy is Policy.STRICT
    (said,) = state.not_done
    assert said.startswith("the gate was not moved to autonomous: ")
