"""
``app._restart_as``: a mode change is a restart
(planning/2026-11-25-a-mode-change-is-a-restart.md, B3).

A narrowing is set live first and only then is the restart asked for (R4a),
so the brake bites before the press returns whatever the restart does. A
widening moves nothing live. A refused restart is said on the "Not done"
notice, and after a narrowing the live narrow stands. The successor is held
behind the run it ends (``SessionPool.submit``), and these tests drive that
with a real pool and real ``AgentSession`` objects over a fake client.

**What the store's root record is after the swap** is pinned at the end: the
successor's announce replaces the record, and the transcript the card shows
is the successor's, which does not carry the earlier run's text.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock

from pptmstr import app, cli_version
from pptmstr.bridge import Bridge
from pptmstr.cli_version import MeetsFloor
from pptmstr.driver import AgentSession
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy, requires_containment
from pptmstr.intents import AgentFinished, AgentSpawned
from pptmstr.model import LaunchSpec, NodeId, Restart
from pptmstr.pool import SessionPool
from pptmstr.settings import Settings
from pptmstr.store import Store

TIMEOUT = 5.0
LADDER = tuple(Policy)
_MEETS = MeetsFloor("2.1.251", (2, 1, 251), cli_version.SANDBOX_FLOOR)


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


@pytest.fixture(autouse=True)
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def _until(what: Any, why: str) -> None:
    deadline = time.monotonic() + TIMEOUT
    while not what():
        assert time.monotonic() < deadline, why
        time.sleep(0.005)


# -- a pool that records what was asked of it ---------------------------------------


class _Pool:
    """
    The two questions ``_restart_as`` asks a pool, answered for one session, and
    no ``submit``: these tests stop at ``_launch`` (``_Launches``).
    """

    def __init__(self, session: AgentSession, *, running: bool = True) -> None:
        self.session = session
        self.running = running

    def session_for(self, node: NodeId) -> AgentSession | None:
        return self.session if node[0] == self.session.session_id else None

    def has_run(self, node: NodeId) -> bool:
        return self.running and node[0] == self.session.session_id


class _Launches:
    """
    ``app._launch`` replaced: each spec it is handed, with the session's policy
    at that moment, which is the ordering R4a is about.
    """

    def __init__(self, session: AgentSession) -> None:
        self.session = session
        self.calls: list[tuple[LaunchSpec, Policy, str | None]] = []

    def __call__(self, state: app.AppState, spec: LaunchSpec, **kw: Any) -> None:
        self.calls.append((spec, self.session.policy, kw.get("restarted")))


def _state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    start: Policy,
    *,
    running: bool = True,
    cwd: str | None = "",
) -> tuple[app.AppState, AgentSession, _Launches]:
    contained = requires_containment(start)
    session = AgentSession(
        Bridge(),
        "the session's task",
        cwd=str(tmp_path) if cwd == "" else cwd,
        policy=start,
        containment=sandbox.containment_settings() if contained else None,
    )
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.pool = _Pool(session, running=running)  # type: ignore[assignment]
    submitted: list[object] = []
    state.fleet_writer.submit = submitted.append  # type: ignore[method-assign,assignment]
    launches = _Launches(session)
    monkeypatch.setattr(app, "_launch", launches)
    return state, session, launches


def _moves() -> list[tuple[Policy, Policy]]:
    return [(a, b) for a in LADDER for b in LADDER if a is not b]


# -- the order of the two halves -----------------------------------------------------


@pytest.mark.parametrize(("start", "level"), _moves())
def test_a_narrowing_is_live_before_the_restart_is_asked_for_and_a_widening_is_not(
    start: Policy, level: Policy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Every move between two levels restarts, once. A narrowing has set the
    lower level on the running process by the time the restart is asked for;
    a widening has moved nothing.
    """
    state, session, launches = _state(monkeypatch, tmp_path, start)
    app._restart_as(state, session.node_id, level)

    narrowing = LADDER.index(level) < LADDER.index(start)
    ((spec, live_at_launch, restarted),) = launches.calls
    assert live_at_launch is (level if narrowing else start)
    assert session.policy is (level if narrowing else start)
    assert spec.policy is level and spec.resume == session.session_id
    assert (spec.containment is not None) is requires_containment(level)
    assert restarted is not None and level.value in restarted
    assert state.not_done == []


@pytest.mark.parametrize(("start", "level"), _moves())
def test_the_restart_is_built_from_the_session_as_it_was_before_the_live_narrow(
    start: Policy, level: Policy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    mode-b1b2's warning: ``Restart.was`` is what lets the notice say it was a
    narrowing. Read after the live narrow it would be the target level, and the
    notice would say "same mode".
    """
    state, session, launches = _state(monkeypatch, tmp_path, start)
    app._restart_as(state, session.node_id, level)

    ((spec, _, _),) = launches.calls
    assert spec.message == Restart(was=start, was_contained=requires_containment(start))
    assert spec.cwd == str(tmp_path) and spec.template == "solo"
    assert spec.task == "the session's task"


def test_a_narrowing_is_written_to_the_file_when_it_lands_live(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state, session, _ = _state(monkeypatch, tmp_path, Policy.PERMISSIVE)
    app._restart_as(state, session.node_id, Policy.STRICT)
    from pptmstr import fleetsync

    assert state.fleet_writer.submit.__self__ == [  # type: ignore[attr-defined]
        fleetsync.gate_changed(session.session_id, Policy.STRICT)
    ]


def test_a_widening_writes_nothing_until_the_new_run_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state, session, _ = _state(monkeypatch, tmp_path, Policy.STRICT)
    app._restart_as(state, session.node_id, Policy.PERMISSIVE)
    assert state.fleet_writer.submit.__self__ == []  # type: ignore[attr-defined]


def test_a_request_marked_only_in_the_file_is_restarted_as_a_requested_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    ``from_request`` is the live mark or the file's, and the file's is read at
    the press.
    """
    from pptmstr.ui import launcher

    asked: list[str] = []

    def recorded(session_id: str) -> bool:
        asked.append(session_id)
        return True

    monkeypatch.setattr(launcher, "recorded_from_request", recorded)
    state, session, launches = _state(monkeypatch, tmp_path, Policy.PERMISSIVE)
    app._restart_as(state, session.node_id, Policy.STRICT)
    ((spec, _, _),) = launches.calls
    assert asked == [session.session_id] and spec.from_request


def test_a_move_to_the_level_it_holds_does_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state, session, launches = _state(monkeypatch, tmp_path, Policy.PERMISSIVE)
    app._restart_as(state, session.node_id, Policy.PERMISSIVE)
    assert launches.calls == [] and state.not_done == []


# -- what is not restarted ----------------------------------------------------------


def test_a_widen_refused_for_its_directory_moves_nothing_and_says_why(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr.ui import launcher

    monkeypatch.setattr(launcher, "refusal_for", lambda *a, **k: "it is pptmstr's own checkout")
    state, session, launches = _state(monkeypatch, tmp_path, Policy.STRICT)
    app._restart_as(state, session.node_id, Policy.AUTONOMOUS)

    assert launches.calls == [] and session.policy is Policy.STRICT
    assert state.not_done == ["the gate was not moved to autonomous: it is pptmstr's own checkout"]


def test_a_narrowing_is_not_held_to_the_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr.ui import launcher

    monkeypatch.setattr(launcher, "refusal_for", lambda *a, **k: "refused")
    state, session, launches = _state(monkeypatch, tmp_path, Policy.AUTONOMOUS)
    app._restart_as(state, session.node_id, Policy.STRICT)
    assert len(launches.calls) == 1 and session.policy is Policy.STRICT


def test_a_session_whose_run_is_over_is_moved_and_not_resumed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The pool keeps the object of a run that ended by itself. A restart of it
    would resume a session nobody asked to resume.
    """
    state, session, launches = _state(monkeypatch, tmp_path, Policy.PERMISSIVE, running=False)
    app._restart_as(state, session.node_id, Policy.STRICT)
    assert launches.calls == [] and session.policy is Policy.STRICT
    assert state.fleet_writer.submit.__self__ == []  # type: ignore[attr-defined]


def test_a_session_with_no_directory_is_narrowed_live_and_not_restarted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Restarting it would put it in this process's directory, which is the
    defect ``restart_spec`` is built to rule out.
    """
    state, session, launches = _state(monkeypatch, tmp_path, Policy.PERMISSIVE, cwd=None)
    app._restart_as(state, session.node_id, Policy.STRICT)
    assert launches.calls == [] and session.policy is Policy.STRICT
    (said,) = state.not_done
    assert "not restarted under strict" in said and "strict live" in said
    assert "no recorded directory" in said


def test_a_node_no_session_is_held_for_is_said_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state, _, launches = _state(monkeypatch, tmp_path, Policy.PERMISSIVE)
    app._restart_as(state, ("nobody", None), Policy.STRICT)
    assert launches.calls == [] and len(state.not_done) == 1


# -- a restart refused after the press ----------------------------------------------


def _refusing_go(reason: str) -> Any:
    async def go(*a: object, **k: object) -> app.LaunchRefused:
        return app.LaunchRefused(reason)

    return go


def _real_launch_state(
    bridge: Bridge, tmp_path: Path, start: Policy
) -> tuple[app.AppState, AgentSession]:
    contained = requires_containment(start)
    session = AgentSession(
        bridge,
        "the session's task",
        cwd=str(tmp_path),
        policy=start,
        containment=sandbox.containment_settings() if contained else None,
    )
    state = app.AppState(store=Store(), bridge=bridge, settings=Settings())
    state.pool = _Pool(session)  # type: ignore[assignment]
    state.fleet_writer.submit = [].append  # type: ignore[method-assign,assignment]
    return state, session


def _reaped(state: app.AppState) -> None:
    for entry in list(state.launches):
        entry.future.exception(timeout=TIMEOUT)
    app._reap_launches(state)


def test_a_narrowing_whose_restart_is_refused_stays_narrowed_and_says_so(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(app, "_go", _refusing_go("the application is shutting down"))
    state, session = _real_launch_state(bridge, tmp_path, Policy.AUTONOMOUS)
    app._restart_as(state, session.node_id, Policy.PERMISSIVE)
    _reaped(state)

    assert session.policy is Policy.PERMISSIVE
    (said,) = state.not_done
    assert said.startswith("the session was not restarted under permissive; its gate is ")
    assert "permissive live" in said and said.endswith(": the application is shutting down")
    assert not state.launcher.is_open, "a restart has no draft for New Task to show"


def test_a_widening_whose_restart_is_refused_leaves_the_level_where_it_was(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The CLI's version is the refusal a sandboxed restart can meet after the
    press, through the real ``_go``.
    """
    from pptmstr.cli_version import Unreadable

    unreadable = Unreadable("no claude on PATH", cli_version.SANDBOX_FLOOR)
    monkeypatch.setattr(cli_version, "check_installed_cli", lambda *a, **k: unreadable)
    state, session = _real_launch_state(bridge, tmp_path, Policy.STRICT)
    app._restart_as(state, session.node_id, Policy.AUTONOMOUS)
    _reaped(state)

    assert session.policy is Policy.STRICT
    (said,) = state.not_done
    assert said.startswith(
        "the session was not restarted under autonomous, and its gate did not move: "
    )
    assert "no claude on PATH" in said and "TypeError" not in said


def test_the_narrow_is_in_force_at_return_while_the_restart_has_not_answered(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The must-not-break line: in force before the press returns, whatever the
    restart does. Here ``_go`` has not answered at all.
    """
    release = concurrent.futures.Future[None]()

    async def go(*a: object, **k: object) -> app.LaunchRefused:
        await asyncio.wrap_future(release)
        return app.LaunchRefused("late")

    monkeypatch.setattr(app, "_go", go)
    state, session = _real_launch_state(bridge, tmp_path, Policy.AUTONOMOUS)
    app._restart_as(state, session.node_id, Policy.STRICT)
    try:
        assert session.policy is Policy.STRICT
        assert not state.launches[0].future.done()
    finally:
        release.set_result(None)
        _reaped(state)


# -- through a real pool: the successor is held behind the run it ends ---------------


class _Script:
    """
    A fake ``ClaudeSDKClient`` per connect, with a log of when each one entered
    and left. The first run says one line and then waits until it is cancelled;
    the second answers its notice and ends its turn.
    """

    def __init__(self) -> None:
        self.events: list[str] = []
        self.clients: list[_Client] = []
        self.session_id = ""

    def __call__(self, **_: object) -> _Client:
        client = _Client(self, len(self.clients))
        self.clients.append(client)
        return client


class _Client:
    def __init__(self, script: _Script, number: int) -> None:
        self.script = script
        self.number = number
        self.queries: list[object] = []

    async def __aenter__(self) -> _Client:
        self.script.events.append(f"enter {self.number}")
        return self

    async def __aexit__(self, *exc: object) -> bool:
        self.script.events.append(f"exit {self.number}")
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        self.queries.append(prompt)

    async def get_context_usage(self) -> dict[str, object]:
        raise RuntimeError("no CLI attached")

    async def interrupt(self) -> None:
        return None

    async def receive_messages(self) -> Any:
        sid = self.script.session_id
        yield SystemMessage(
            subtype="init", data={"type": "system", "subtype": "init", "session_id": sid}
        )
        if self.number == 0:
            yield AssistantMessage(
                content=[TextBlock(text="the earlier run's words")], model="claude-sonnet-5"
            )
            await asyncio.Event().wait()
        yield ResultMessage(
            subtype="success",
            duration_ms=10,
            duration_api_ms=8,
            is_error=False,
            num_turns=1,
            session_id=sid,
        )


def _frame(state: app.AppState) -> None:
    app.apply_intents(state)


def test_the_successor_is_held_behind_the_run_it_ends_and_the_card_is_the_successors(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    A narrow through the real ``_launch``, ``_go`` and ``SessionPool``. The old
    run is narrowed live at the press, cancelled by ``submit``, and its client
    has left before the successor's has entered; the successor is announced
    only after the old run's end, and sends only the restart's notice.

    What the store's root record is afterwards, read and pinned: the
    successor's announce rebuilds it with the successor's ``Transcript``,
    which is a new object holding nothing of the earlier run's text. The card
    shows an empty transcript after a mode change (the record's O4 is the
    display that would say what happened).
    """
    script = _Script()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", script)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    seen: list[object] = []
    drain = bridge.drain

    def noting(max_items: int = 10_000) -> list[object]:
        taken = drain(max_items)
        seen.extend(taken)
        return taken  # type: ignore[return-value]

    bridge.drain = noting  # type: ignore[method-assign,assignment]
    state = app.AppState(store=Store(), bridge=bridge, settings=Settings())
    pool = SessionPool(bridge, cap=4)
    state.pool = pool

    work = tmp_path / "work"
    work.mkdir()
    app._launch(
        state,
        LaunchSpec(
            task="the task", model="claude-sonnet-5", cwd=str(work), policy=Policy.PERMISSIVE
        ),
    )
    _until(lambda: pool.sessions, "the first launch never reached the pool")
    first = next(iter(pool.sessions.values()))
    script.session_id = first.session_id
    node = first.node_id

    def first_said() -> bool:
        _frame(state)
        rec = state.store.snapshot().nodes.get(node)
        return rec is not None and "the earlier run's words" in rec.transcript.text()

    _until(first_said, "the first run never said its line")
    earlier = state.store.snapshot().nodes[node].transcript

    app._revoke_policy(state, node)
    assert first.policy is Policy.STRICT, "narrowed live at the press"

    def swapped() -> bool:
        _frame(state)
        now = pool.sessions.get(node)
        return (
            now is not None
            and now is not first
            and len(script.clients) == 2
            and (len(script.clients[1].queries) == 1)
        )

    _until(swapped, "the successor never connected")
    successor = pool.sessions[node]
    assert successor.policy is Policy.STRICT and not successor.contained
    assert script.events.index("exit 0") < script.events.index("enter 1")

    ended = next(
        i for i, it in enumerate(seen) if isinstance(it, AgentFinished) and it.node_id == node
    )
    announced = [
        i for i, it in enumerate(seen) if isinstance(it, AgentSpawned) and it.node_id == node
    ]
    # Each run is announced more than once on its way up; what is held is that
    # none of the successor's lands before the old run's end.
    before_end = [i for i in announced if i < ended]
    after_end = [i for i in announced if i > ended]
    assert before_end and after_end, "the successor is announced after the old run's end"
    spawned_after = [seen[i] for i in after_end]
    assert all(it.policy is Policy.STRICT for it in spawned_after)  # type: ignore[attr-defined]
    assert all(seen[i].policy is Policy.PERMISSIVE for i in before_end)  # type: ignore[attr-defined]

    (notice,) = script.clients[1].queries
    assert isinstance(notice, str) and "the task" not in notice

    _frame(state)
    rec = state.store.snapshot().nodes[node]
    assert rec.policy is Policy.STRICT and rec.contained is False
    assert rec.transcript is successor.transcript and rec.transcript is not earlier
    assert "the earlier run's words" in earlier.text(), "the old object still has them"
    assert "the earlier run's words" not in rec.transcript.text()
