"""
A1 of planning/2026-11-29-a-session-never-fails-silently.md: a linked lead's
session that stops is told to the lead at the other end of every live link it
is on -- woken for it, and told on that lead's next ``read_peer_messages`` --
and a Claude Code process that ends its stream with nobody closing the
session reads as a failure, never as the operator's close.

The reducer is driven directly for what the store decides, the shell for what
it sends (``app._send_wakes``), and ``AgentSession.run`` against a fake client
for how a stream that ends is reported.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import types
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, waketext
from pptmstr.bridge import Bridge
from pptmstr.channels import facts as channel_facts
from pptmstr.channels import log as channel_log
from pptmstr.channels import text as channel_text
from pptmstr.channels.records import EVERY_CHANNEL, LinkRefusal
from pptmstr.driver import AgentSession
from pptmstr.effects import PeerInboxDelivered, SessionWoken, WakeReason
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    Intent,
    PeerInboxRead,
    PeerWakeSent,
    SessionSettled,
    StateChanged,
)
from pptmstr.model import AgentState, NodeId, PeerStop, Snapshot
from pptmstr.settings import Settings
from pptmstr.store import Store, _apply
from tests.test_driver import _WAIT_BOUND_S

S, Z = "s", "z"
S_LEAD: NodeId = (S, None)
Z_LEAD: NodeId = (Z, None)
Z_BUILDER: NodeId = (Z, "a1")
ERROR = "the Claude Code process ended the stream without being closed"


def _spawned(node: NodeId, parent: NodeId | None = None) -> AgentSpawned:
    return AgentSpawned(
        node_id=node,
        parent=parent,
        task="do a thing",
        model="claude-opus-5",
        started_at=0.0,
        agent_type=None if parent is None else "builder",
        cwd="/w" if parent is None else None,
    )


def linked() -> Snapshot:
    """``s`` and ``z`` running, linked as k1 under the name ``brand``."""
    snap = Snapshot.empty()
    for node in (S_LEAD, Z_LEAD):
        snap, _ = _apply(snap, _spawned(node), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), 1.0)
    return snap


def step(snap: Snapshot, intent: Intent, now: float = 5.0) -> tuple[Snapshot, tuple[Any, ...]]:
    return _apply(snap, intent, now)


def woken(effects: tuple[Any, ...]) -> list[SessionWoken]:
    return [e for e in effects if isinstance(e, SessionWoken)]


def stop_wake(session: str = S, link: str = "k1") -> SessionWoken:
    return SessionWoken(session_id=session, reason=WakeReason.PEER_STOPPED, subject_id=link)


def failed(node: NodeId = Z_LEAD, error: str | None = "boom") -> AgentFinished:
    return AgentFinished(node, AgentState.FAILED, 9.0, error=error)


def read(snap: Snapshot, by: NodeId = S_LEAD) -> tuple[Snapshot, PeerInboxDelivered]:
    after, effects = step(snap, PeerInboxRead(by, "rr", 30.0, EVERY_CHANNEL), now=30.0)
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    return after, answer


def reply(answer: PeerInboxDelivered, reader: str = S) -> str:
    return channel_text._peer_messages_text(answer, None, reader, now_wall=1_000_000.0)


# -- the reproduction: a linked session stops and nothing reaches its peer ---------


def test_a_linked_session_that_fails_wakes_the_lead_at_the_other_end() -> None:
    snap, effects = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"))
    woken = [e for e in effects if isinstance(e, SessionWoken)]
    assert [(w.session_id, w.subject_id) for w in woken] == [(S, "k1")]


def test_the_peers_next_read_says_it_stopped_with_its_error() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"))
    _, answer = read(snap)
    said = reply(answer)
    assert "stopped" in said and "boom" in said


# -- the driver: a stream nobody asked to end is not the operator's close ----------


class _EndingClient:
    """A client whose stream ends at once, with no ResultMessage."""

    async def __aenter__(self) -> _EndingClient:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        return None

    async def get_context_usage(self) -> dict[str, Any]:
        raise RuntimeError("no CLI attached")

    async def receive_messages(self) -> Any:
        none: list[object] = []
        for message in none:
            yield message


def _run_to_end(monkeypatch: Any, teardown: bool) -> list[object]:
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _EndingClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="go")
    session.teardown_requested = teardown
    asyncio.run(session.run())
    return list(session.bridge.drain())


def test_a_stream_that_ends_unasked_is_a_failure_naming_the_exit(monkeypatch: Any) -> None:
    (finished,) = [i for i in _run_to_end(monkeypatch, False) if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.FAILED
    assert finished.error == ERROR


def test_a_stream_that_ends_after_a_close_is_the_operators_close(monkeypatch: Any) -> None:
    (finished,) = [i for i in _run_to_end(monkeypatch, True) if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.DONE and finished.error is None


# -- 1. the store: a stop is recorded, woken for, told once on a read --------------


def test_a_stop_is_recorded_for_the_other_lead_and_wakes_it_uncounted() -> None:
    snap, effects = step(linked(), failed())

    assert woken(effects) == [stop_wake()]
    wakes = snap.peer_wakes["k1"]
    assert wakes.stopped == (
        PeerStop(Z, AgentState.FAILED, "boom", 5.0, frozenset({S}), ended_at=9.0),
    )
    # Uncounted: a stop is not a turn of the exchange, and pends no mail wake.
    assert wakes.chain == 0 and wakes.pending == frozenset()


def test_the_read_carries_the_stop_once_with_its_state_error_and_age() -> None:
    snap, _ = step(linked(), failed())

    snap, answer = read(snap)
    (told,) = answer.stopped
    assert (told.link, told.name, told.stop.state, told.stop.error) == (
        "k1",
        "brand",
        AgentState.FAILED,
        "boom",
    )
    assert told.ago == 25.0
    said = reply(answer)
    assert "#brand: the lead of session z" in said
    assert 'failed with the error "boom", 25 second(s) before this read' in said
    assert snap.peer_wakes["k1"].stopped_untold == frozenset()

    _, again = read(snap)
    assert again.stopped == () and "stopped" not in reply(again)


def test_the_operators_close_is_told_as_the_operators_close() -> None:
    snap, effects = step(linked(), AgentFinished(Z_LEAD, AgentState.DONE, 9.0))
    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    assert "stopped: the operator closed its session" in reply(answer)


def test_the_wake_line_names_the_link_the_lead_and_how_it_stopped() -> None:
    snap, effects = step(linked(), failed())
    line = waketext.wake_line(snap, woken(effects)[0])
    assert line.startswith("#brand: the lead of session z")
    assert 'failed with the error "boom"' in line
    assert "read_peer_messages() marks you told." in line


def test_a_long_error_is_cut_and_said_cut() -> None:
    snap, _ = step(linked(), failed(error="x" * 1000))
    _, answer = read(snap)
    said = reply(answer)
    assert "x" * channel_text.STOP_ERROR_CLIPPED in said
    assert "x" * (channel_text.STOP_ERROR_CLIPPED + 1) not in said
    assert f"(cut at {channel_text.STOP_ERROR_CLIPPED} characters)" in said


def test_a_second_end_of_a_run_already_ended_records_nothing_new() -> None:
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    again, effects = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, 12.0), now=40.0)
    assert woken(effects) == []
    assert again.peer_wakes["k1"].stopped == snap.peer_wakes["k1"].stopped


def test_a_failure_re_asserted_after_the_peer_read_it_is_not_told_again() -> None:
    """
    A StateChanged can move a FAILED root off FAILED, and the stream's end then
    re-asserts the same failure (``AgentSession.run``). That is the run's one
    stop, already told: no second wake, and nothing new to read -- neither the
    stop nor that the session ran in between.
    """
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    told = snap.peer_wakes["k1"].stopped
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.RATE_LIMITED), now=31.0)
    again, effects = step(snap, failed(), now=32.0)

    assert woken(effects) == []
    assert again.peer_wakes["k1"].stopped == told
    _, answer = read(again)
    assert answer.stopped == () and "running again" not in reply(answer)


def test_a_different_end_of_the_same_run_is_told() -> None:
    """
    A run that failed, moved off FAILED and was then closed is told the close.
    """
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.RATE_LIMITED), now=31.0)
    snap, effects = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, 32.0), now=32.0)

    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    assert "stopped: the operator closed its session" in reply(answer)


def test_a_lead_that_is_down_is_woken_at_its_settle_until_it_reads() -> None:
    snap, _ = step(linked(), AgentFinished(S_LEAD, AgentState.DONE, 2.0), now=2.0)
    snap, effects = step(snap, failed())
    # ``s`` is not running, so it is owed the stop and woken by nothing yet;
    # ``z`` was owed ``s``'s own stop, and is now not running either.
    assert woken(effects) == []
    assert [stop.session_id for stop in snap.peer_wakes["k1"].stops_untold_to(S)] == [Z]

    snap, _ = step(snap, _spawned(S_LEAD), now=20.0)
    snap, effects = step(snap, SessionSettled(S), now=21.0)
    assert stop_wake() in woken(effects)
    snap, answer = read(snap)
    assert [t.stop.session_id for t in answer.stopped] == [Z]
    _, effects = step(snap, SessionSettled(S), now=40.0)
    assert stop_wake() not in woken(effects)


def test_the_stopped_session_resuming_lets_its_stop_go() -> None:
    snap, _ = step(linked(), failed())
    held = stop_wake()
    assert app._still_to_read(snap, held)

    snap, _ = step(snap, _spawned(Z_LEAD), now=20.0)
    snap, _ = step(snap, SessionSettled(Z), now=21.0)

    assert snap.peer_wakes.get("k1") is None or snap.peer_wakes["k1"].stopped == ()
    # A wake the shell still holds for it is dropped unsent.
    assert not app._still_to_read(snap, held)
    _, answer = read(snap)
    assert answer.stopped == ()


def test_a_closed_link_records_no_stop() -> None:
    snap, _ = step(linked(), ChannelClosed("k1", 3.0), now=3.0)
    snap, effects = step(snap, failed())
    assert stop_wake() not in woken(effects)
    assert snap.peer_wakes.get("k1") is None or snap.peer_wakes["k1"].stopped == ()


# -- 2. a sub-agent's end is nothing a peer sees ------------------------------------


def test_a_sub_agents_end_orders_nothing() -> None:
    snap, _ = step(linked(), _spawned(Z_BUILDER, Z_LEAD), now=2.0)
    snap, effects = step(snap, failed(Z_BUILDER))
    assert woken(effects) == []
    assert snap.peer_wakes.get("k1") is None or snap.peer_wakes["k1"].stopped == ()


# -- 3. a settle with the other member not in this window --------------------------


def _only_s_running() -> Snapshot:
    snap = Snapshot.empty()
    snap, _ = _apply(snap, _spawned(S_LEAD), 0.0)
    snap, _ = _apply(
        snap,
        ChannelsRestored((channel_facts_link(),)),
        0.5,
    )
    return snap


def channel_facts_link() -> Any:
    from pptmstr.channels.records import Channel

    return Channel(id="k1", name="brand", members=frozenset({S, Z}), charter="c", created_at=1.0)


def test_a_settle_with_the_peer_absent_from_the_window_tells_it_once() -> None:
    snap, effects = step(_only_s_running(), SessionSettled(S), now=10.0)

    assert stop_wake() in woken(effects)
    (stop,) = snap.peer_wakes["k1"].stopped
    assert (stop.session_id, stop.state, stop.untold) == (Z, None, frozenset({S}))
    snap, answer = read(snap)
    assert "is not running in this window" in reply(answer)

    # Told once: a later settle in the run does not record it again.
    snap, effects = step(snap, SessionSettled(S), now=40.0)
    assert stop_wake() not in woken(effects)
    _, answer = read(snap)
    assert answer.stopped == ()


# -- 4. a stop not yet told survives a restart ------------------------------------


def _recorded(
    log: Any, snap: Snapshot, intents: tuple[Intent, ...], now: float = 5.0
) -> tuple[Snapshot, list[Any]]:
    """``intents`` applied in a run whose channel observer writes to ``log``."""
    writer = channel_log.ChannelWriter(log)
    observe = app._record_channels(types.SimpleNamespace(channel_writer=writer, launch_links={}))  # type: ignore[arg-type]
    effects: list[Any] = []
    for each in intents:
        after, done = _apply(snap, each, now)
        observe(snap, each, after, now)
        effects.extend(done)
        snap = after
    writer.close()
    return snap, effects


def _started_from(log: Any) -> tuple[Snapshot, tuple[Any, ...]]:
    """A new start's store, as ``app._start`` builds it from ``log``, with ``s`` alone."""
    from pptmstr.boardlog import Clock

    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    links = tuple(r.channel for r in restored if r.channel is not None and r.withheld is None)
    stopped = app._read_stopped(restored, log, Clock(wall=2_000_000.0, monotonic=500.0))
    snap, _ = _apply(Snapshot.empty(), ChannelsRestored(links, stopped=stopped), 500.0)
    return snap, stopped


def test_a_stop_untold_at_a_restart_is_told_at_the_settle_after_it(tmp_path: Path) -> None:
    log = channel_log.FileChannels(tmp_path)
    unlinked = Snapshot.empty()
    for node in (S_LEAD, Z_LEAD):
        unlinked, _ = _apply(unlinked, _spawned(node), 0.0)
    _recorded(
        log,
        unlinked,
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            AgentFinished(S_LEAD, AgentState.DONE, 2.0),
            failed(),
        ),
    )

    second, stopped = _started_from(log)
    # ``z`` is owed ``s``'s close too; ``s`` is owed ``z``'s failure.
    assert [(cid, c.session_id) for cid, c in stopped] == [("k1", S), ("k1", Z)]
    ((cid, carried),) = [(cid, c) for cid, c in stopped if c.session_id == Z]
    assert (cid, carried.session_id, carried.state, carried.error, carried.untold) == (
        "k1",
        Z,
        AgentState.FAILED,
        "boom",
        frozenset({S}),
    )
    assert carried.at <= 500.0
    second, _ = _apply(second, _spawned(S_LEAD), 501.0)
    second, effects = _recorded(log, second, (SessionSettled(S),), now=502.0)
    assert stop_wake() in woken(tuple(effects))
    second, effects = _recorded(
        log, second, (PeerInboxRead(S_LEAD, "rr", 503.0, EVERY_CHANNEL),), now=503.0
    )
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    assert [(t.stop.state, t.stop.error) for t in answer.stopped] == [(AgentState.FAILED, "boom")]

    # Told, and written so; and ``s`` settling ended its own stop, owed to
    # ``z``: the next start has nothing to tell either lead.
    _, stopped = _started_from(log)
    assert stopped == ()


def test_a_stopped_session_that_ran_again_is_not_told_after_a_restart(tmp_path: Path) -> None:
    log = channel_log.FileChannels(tmp_path)
    _recorded(
        log,
        Snapshot.empty(),
        (
            _spawned(S_LEAD),
            _spawned(Z_LEAD),
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            AgentFinished(S_LEAD, AgentState.DONE, 2.0),
            failed(),
            _spawned(Z_LEAD),
            SessionSettled(Z),
        ),
    )
    # ``z``'s own stop ended with its settle; ``s``'s close is still owed to ``z``.
    _, stopped = _started_from(log)
    assert [(c.session_id, c.untold) for _, c in stopped] == [(S, frozenset({Z}))]


def test_the_fold_says_what_it_could_not_place() -> None:
    k1 = channel_facts.LinkKey("brand", "k1")
    members = frozenset({S, Z})
    facts = (
        channel_facts.LinkStopUntold(1.0, "k1", Z, "failed", "boom", (S,)),
        channel_facts.LinkStopUntold(2.0, "k1", Z, "no-such-state", None, (S,)),
        channel_facts.LinkStopUntold(3.0, "k1", "x", "failed", None, (S,)),
        channel_facts.LinkStopTold(4.0, "k1", Z, "x"),
        channel_facts.LinkStopEnded(5.0, "k1", S),
    )
    folded = channel_facts.stops_untold(k1, facts, members)
    assert folded.stops == (PeerStop(Z, AgentState.FAILED, "boom", 1.0, frozenset({S})),)
    assert folded.unplaced == 4


def test_a_stop_fact_encodes_and_decodes_whole() -> None:
    fact = channel_facts.LinkStopUntold(1.0, "k1", Z, None, None, (S,))
    assert channel_facts.decode_tell(channel_facts.encode(fact)) == fact


# -- 6. wiring: through the shell the wake is sent ---------------------------------


class _Pool:
    def __init__(self) -> None:
        self.woken: list[tuple[NodeId, str]] = []

    def is_live(self, node_id: NodeId) -> bool:
        return True

    async def wake(self, node_id: NodeId, text: str) -> bool:
        self.woken.append((node_id, text))
        return True


async def _nothing() -> None:
    return None


@pytest.fixture
def shell() -> Any:
    bridge = Bridge()
    bridge.start()
    store = Store()
    store.apply(_spawned(S_LEAD))
    store.apply(_spawned(Z_LEAD))
    store.apply(ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0))
    state = app.AppState(store=store, bridge=bridge, settings=Settings())
    pool = _Pool()
    state.pool = pool  # type: ignore[assignment]

    def frame(at: float, *intents: Any) -> list[tuple[NodeId, str]]:
        state.frame_now = at
        for intent in intents:
            bridge.emit(intent)
        app.apply_intents(state)
        bridge.submit(_nothing()).result(timeout=5)
        return pool.woken

    try:
        yield state, frame
    finally:
        bridge.stop()


def test_through_the_shell_a_peers_failure_is_sent_to_the_lead(shell: Any) -> None:
    state, frame = shell
    frame(99.0, StateChanged(S_LEAD, AgentState.AWAITING_INPUT))
    frame(100.0, failed())
    (sent_to,) = frame(100.0 + app.WAKE_WINDOW_S)

    root, text = sent_to
    assert root == S_LEAD
    assert text.startswith(waketext.WAKE_HEADING)
    assert "#brand: the lead of session z" in text and '"boom"' in text


def test_through_the_shell_a_stop_read_before_the_window_is_not_sent(shell: Any) -> None:
    _, frame = shell
    frame(99.0, StateChanged(S_LEAD, AgentState.AWAITING_INPUT))
    frame(100.0, failed())
    frame(100.5, PeerInboxRead(S_LEAD, "rr", 100.5, EVERY_CHANNEL))
    assert frame(100.0 + app.WAKE_WINDOW_S) == []


# -- 7. a restart is not a stop (sf-a1c, B) ----------------------------------------


class _OpenClient(_EndingClient):
    """
    A client whose stream stays open until the run is cancelled. ``reading`` is
    set once the session reads that stream, which is after it has connected.
    """

    reading = False

    async def receive_messages(self) -> Any:
        self.reading = True
        await asyncio.Event().wait()
        none: list[object] = []
        for message in none:
            yield message


def _restarted(monkeypatch: Any) -> tuple[str, list[Intent], list[Intent]]:
    """
    Run a session in a real ``SessionPool``, submit its successor under its id
    as ``app._launch`` does for a restart, a relaunch or a resume over a running
    session, and return its id, what the old run said up to and including its
    end, and what followed: the successor's announce and its settle, which
    ``app._launch`` emits behind that announce.
    """
    from pptmstr.pool import SessionPool

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _OpenClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    bridge = Bridge()
    old = AgentSession(bridge, task="go")
    successor = AgentSession(bridge, task="go", resume=old.session_id)
    successor.on_announced = lambda: bridge.emit(SessionSettled(old.session_id))

    async def restart() -> None:
        pool = SessionPool(bridge)
        pool.submit(old)
        for _ in range(5):
            await asyncio.sleep(0)
        bridge.drain()
        task = pool._running[old.node_id]
        pool.submit(successor)
        with contextlib.suppress(asyncio.CancelledError):
            await task
        for _ in range(5):
            await asyncio.sleep(0)
        await pool.shutdown()

    asyncio.run(restart())
    said = list(bridge.drain())
    (end,) = [i for i in said if isinstance(i, AgentFinished) and i.node_id == old.node_id][:1]
    cut = said.index(end) + 1
    return old.session_id, said[:cut], [i for i in said[cut:] if not isinstance(i, AgentFinished)]


@pytest.fixture
def restart_shell(monkeypatch: Any) -> Any:
    """
    ``s`` waiting for input, and a running session linked to it as #brand that
    is then restarted.
    """
    z, ending, following = _restarted(monkeypatch)
    z_lead: NodeId = (z, None)
    bridge = Bridge()
    bridge.start()
    store = Store()
    store.apply(_spawned(S_LEAD))
    store.apply(StateChanged(S_LEAD, AgentState.AWAITING_INPUT))
    store.apply(_spawned(z_lead))
    store.apply(StateChanged(z_lead, AgentState.AWAITING_INPUT))
    store.apply(ChannelLinked("k1", "brand", frozenset({S, z}), "c", 1.0))
    state = app.AppState(store=store, bridge=bridge, settings=Settings())
    pool = _Pool()
    state.pool = pool  # type: ignore[assignment]

    def frame(at: float, *intents: Any) -> list[tuple[NodeId, str]]:
        state.frame_now = at
        for intent in intents:
            bridge.emit(intent)
        app.apply_intents(state)
        bridge.submit(_nothing()).result(timeout=5)
        return pool.woken

    try:
        yield state, frame, z, ending, following
    finally:
        bridge.stop()


def test_a_restart_whose_successor_settles_a_frame_later_wakes_nobody(restart_shell: Any) -> None:
    """
    The old run's end and the successor's settle are emitted a task's unwinding
    apart, on the asyncio thread, and the frame loop drains between them when
    it will. A lead whose wake is due then -- one already held, or its window
    run out -- is sent nothing about a session that is restarting.
    """
    state, frame, z, ending, following = restart_shell
    frame(100.0, *ending)
    assert frame(100.0 + app.WAKE_WINDOW_S) == []
    frame(100.0 + app.WAKE_WINDOW_S + 0.1, *following)
    assert frame(100.0 + 2 * app.WAKE_WINDOW_S + 0.2) == []


def test_a_lead_reading_between_a_restarts_end_and_its_settle_is_told_no_stop(
    restart_shell: Any,
) -> None:
    state, frame, z, ending, following = restart_shell
    frame(100.0, *ending)
    _, answer = read(state.store.snapshot())
    assert answer.stopped == () and "operator closed" not in reply(answer)


def _told_to_s(z: str, intents: list[Intent]) -> tuple[Snapshot, list[SessionWoken]]:
    """
    ``intents`` applied to ``s`` and ``z`` running and linked as k1: the store,
    and the stop wakes ``s`` was given.
    """
    z_lead: NodeId = (z, None)
    snap = Snapshot.empty()
    for node in (S_LEAD, z_lead):
        snap, _ = _apply(snap, _spawned(node), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, z}), "c", 1.0), 1.0)
    stops: list[SessionWoken] = []
    for each in intents:
        snap, effects = _apply(snap, each, 5.0)
        stops.extend(w for w in woken(effects) if w.reason is WakeReason.PEER_STOPPED)
    return snap, stops


def test_a_restarts_end_says_it_was_handed_over(monkeypatch: Any) -> None:
    z, ending, _ = _restarted(monkeypatch)
    (end,) = [i for i in ending if isinstance(i, AgentFinished) and i.node_id == (z, None)]
    assert (end.state, end.handed_over) == (AgentState.DONE, True)


def test_a_close_says_nothing_was_handed_over(monkeypatch: Any) -> None:
    from pptmstr.pool import SessionPool

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _OpenClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    bridge = Bridge()
    session = AgentSession(bridge, task="go")

    async def close() -> None:
        pool = SessionPool(bridge)
        pool.submit(session)
        for _ in range(5):
            await asyncio.sleep(0)
        task = pool._running[session.node_id]
        await pool.close(session.node_id)
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(close())
    (end,) = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert (end.state, end.handed_over) == (AgentState.DONE, False)


def test_a_hand_over_is_told_to_nobody_and_its_successors_settle_says_nothing_after() -> None:
    snap, stops = _told_to_s(Z, [AgentFinished(Z_LEAD, AgentState.DONE, 2.0, handed_over=True)])
    assert stops == []
    # Nothing is held on the link: the root's record says it (``Snapshot.restarting``).
    assert snap.peer_wakes.get("k1") is None or snap.peer_wakes["k1"].stopped == ()
    assert snap.restarting(Z)
    assert "is restarting" in channel_text._not_running_said(snap, Z, "k1", 6.0)
    snap, answer = read(snap)
    assert answer.stopped == () and "stopped" not in reply(answer)

    snap, _ = step(snap, _spawned(Z_LEAD), now=7.0)
    snap, effects = step(snap, SessionSettled(Z), now=7.0)
    assert stop_wake() not in woken(effects)
    assert snap.peer_wakes.get("k1") is None or snap.peer_wakes["k1"].stopped == ()
    _, answer = read(snap)
    assert "running again" not in reply(answer) and answer.stopped == ()


def test_a_hand_over_writes_nothing_to_the_told_log(tmp_path: Path) -> None:
    log = channel_log.FileChannels(tmp_path)
    unlinked = Snapshot.empty()
    for node in (S_LEAD, Z_LEAD):
        unlinked, _ = _apply(unlinked, _spawned(node), 0.0)
    _recorded(
        log,
        unlinked,
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            AgentFinished(Z_LEAD, AgentState.DONE, 2.0, handed_over=True),
            _spawned(Z_LEAD),
            SessionSettled(Z),
        ),
    )
    (restored,) = [r for r in channel_log.restore_all(log) if r.channel is not None]  # type: ignore[union-attr]
    stop_facts = (
        channel_facts.LinkStopUntold,
        channel_facts.LinkStopTold,
        channel_facts.LinkStopEnded,
    )
    assert [f for f in log.told(restored.link).said if isinstance(f, stop_facts)] == []


def test_a_peer_settling_while_the_other_is_handed_over_is_not_told_it_is_absent() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.DONE, 2.0, handed_over=True))
    snap, effects = step(snap, SessionSettled(S), now=6.0)
    assert stop_wake() not in woken(effects)
    _, answer = read(snap)
    assert answer.stopped == ()


def test_a_running_again_tell_owed_survives_a_hand_over() -> None:
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    snap, _ = step(snap, _spawned(Z_LEAD), now=40.0)
    snap, _ = step(snap, SessionSettled(Z), now=40.0)
    snap, _ = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, 41.0, handed_over=True), now=41.0)
    _, answer = read(snap)
    assert "is running again" in reply(answer)


def test_a_hand_over_never_replaces_a_stop_that_is_told() -> None:
    """
    A failed session whose run is still open, resumed over before its lead
    read the failure: the failure stays to be told.
    """
    snap, _ = step(linked(), failed())
    snap, effects = step(
        snap, AgentFinished(Z_LEAD, AgentState.DONE, 7.0, handed_over=True), now=7.0
    )
    assert woken(effects) == []
    (stop,) = snap.peer_wakes["k1"].stopped
    assert (stop.state, stop.untold) == (AgentState.FAILED, frozenset({S}))


def _held_then(monkeypatch: Any, then: str) -> tuple[str, list[Intent]]:
    """
    A running session, a successor submitted under its id and held behind its
    unwinding run, and then ``then``: "close" closes the row, discarding the
    successor; "unstartable" lets the run end with a successor whose announce
    raises. What the bridge was told, in order.
    """
    from pptmstr.pool import SessionPool

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _OpenClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    bridge = Bridge()
    old = AgentSession(bridge, task="go")
    successor = AgentSession(bridge, task="go", resume=old.session_id)
    if then == "unstartable":

        def refuse() -> None:
            raise RuntimeError("no row for you")

        successor.announce = refuse  # type: ignore[method-assign]

    async def go() -> None:
        pool = SessionPool(bridge)
        pool.submit(old)
        for _ in range(5):
            await asyncio.sleep(0)
        task = pool._running[old.node_id]
        pool.submit(successor)
        if then == "close":
            await pool.close(old.node_id)
        with contextlib.suppress(asyncio.CancelledError):
            await task
        for _ in range(5):
            await asyncio.sleep(0)
        await pool.shutdown()

    asyncio.run(go())
    return old.session_id, list(bridge.drain())


def test_closing_a_held_successor_is_told_as_the_operators_close(monkeypatch: Any) -> None:
    z, said = _held_then(monkeypatch, "close")
    snap, stops = _told_to_s(z, said)
    assert stops == [stop_wake()]
    # The old run's own hand-over end lands after the pool's close: the
    # session is closed, never restarting.
    assert not snap.restarting(z)
    snap, answer = read(snap)
    assert [t.stop.state for t in answer.stopped] == [AgentState.DONE]
    assert "stopped: the operator closed its session" in reply(answer)
    said_after = channel_text._not_running_said(snap, z, "k1", 40.0)
    assert "restarting" not in said_after and "operator closed" in said_after


def test_closing_a_held_successor_after_the_old_run_ended_is_told_once(monkeypatch: Any) -> None:
    """
    The pool's close applied after the hand-over end, the other order from
    the queue's: told once either way.
    """
    z, said = _held_then(monkeypatch, "close")
    ends = [i for i in said if isinstance(i, AgentFinished) and i.node_id == (z, None)]
    rest = [i for i in said if i not in ends]
    handed = [e for e in ends if e.handed_over]
    closed = [e for e in ends if not e.handed_over]
    assert len(handed) == 1 and len(closed) == 1
    snap, stops = _told_to_s(z, [*rest, *handed, *closed])
    assert stops == [stop_wake()]
    assert not snap.restarting(z)
    _, answer = read(snap)
    assert "stopped: the operator closed its session" in reply(answer)


def test_a_successor_that_cannot_start_is_told_as_a_failure(monkeypatch: Any) -> None:
    z, said = _held_then(monkeypatch, "unstartable")
    snap, stops = _told_to_s(z, said)
    assert stops == [stop_wake()]
    _, answer = read(snap)
    (told,) = answer.stopped
    assert told.stop.state is AgentState.FAILED
    assert told.stop.error is not None and "no row for you" in told.stop.error
    assert snap.get((z, None)).state is AgentState.FAILED  # type: ignore[union-attr]


def test_a_queued_session_handed_to_a_successor_that_cannot_start_is_told(
    monkeypatch: Any,
) -> None:
    from pptmstr.pool import SessionPool

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _OpenClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    bridge = Bridge()
    first = AgentSession(bridge, task="go")
    queued = AgentSession(bridge, task="go")
    successor = AgentSession(bridge, task="go", resume=queued.session_id)

    def refuse() -> None:
        raise RuntimeError("no row for you")

    successor.announce = refuse  # type: ignore[method-assign]

    async def go() -> None:
        pool = SessionPool(bridge, cap=1)
        pool.submit(first)
        pool.submit(queued)
        with pytest.raises(RuntimeError, match="no row for you"):
            pool.submit(successor)
        await pool.shutdown()

    asyncio.run(go())
    said = [i for i in bridge.drain() if getattr(i, "node_id", None) == queued.node_id]
    ends = [i for i in said if isinstance(i, AgentFinished)]
    assert [(e.state, e.handed_over) for e in ends] == [
        (AgentState.DONE, True),
        (AgentState.FAILED, False),
    ]
    snap, stops = _told_to_s(queued.session_id, said)
    assert stops == [stop_wake()]
    _, answer = read(snap)
    assert [t.stop.state for t in answer.stopped] == [AgentState.FAILED]


# -- 8. sf-a1d: a second failure is told, and a restart never reads as a stop ------


def _failed_at(ended_at: float, error: str = "boom") -> AgentFinished:
    return AgentFinished(Z_LEAD, AgentState.FAILED, ended_at, error=error)


def _told_then_ran_again() -> Snapshot:
    """``z`` failed, ``s`` read it, and ``z``'s run took up work again (no settle)."""
    snap, _ = step(linked(), _failed_at(9.0), now=9.0)
    snap, _ = read(snap)
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.AWAITING_INPUT), now=31.0)
    return snap


def test_a_second_failure_with_the_same_text_is_told() -> None:
    """
    One run can fail, answer again and fail again with the same error text:
    the second failure is a new stop, with a new ``ended_at``.
    """
    snap, effects = step(_told_then_ran_again(), _failed_at(40.0), now=40.0)
    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    (told,) = answer.stopped
    assert (told.stop.state, told.stop.error) == (AgentState.FAILED, "boom")


def test_a_peer_told_stopped_that_runs_again_in_the_same_run_is_told_running_again() -> None:
    _, answer = read(_told_then_ran_again())
    assert "is running again" in reply(answer)
    assert answer.stopped == ()


def test_a_failure_re_asserted_after_the_lead_was_told_running_again_is_told() -> None:
    """
    The stream's end re-asserts the run's failure (same ``ended_at``) after the
    lead read that the peer was running again: the lead believes it runs, so
    the stop is told again.
    """
    snap, answer = read(_told_then_ran_again())
    assert "is running again" in reply(answer)
    snap, effects = step(snap, _failed_at(9.0), now=50.0)
    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    assert [t.stop.error for t in answer.stopped] == ["boom"]


def test_a_failure_re_asserted_before_the_running_again_was_read_is_not_told() -> None:
    """
    Re-asserted before the lead read that the peer ran again: what it was told
    is still true, so nothing is said, neither the running again nor the stop.
    """
    snap, effects = step(_told_then_ran_again(), _failed_at(9.0), now=40.0)
    assert woken(effects) == []
    _, answer = read(snap)
    assert answer.stopped == () and "running again" not in reply(answer)


def _handed_over(snap: Snapshot, now: float = 6.0) -> Snapshot:
    snap, _ = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, now, handed_over=True), now=now)
    return snap


def _linked_again(snap: Snapshot, link: str = "k2", now: float = 7.0) -> Snapshot:
    snap, _ = step(snap, ChannelLinked(link, "other", frozenset({S, Z}), "c", now), now=now)
    return snap


def test_no_link_can_be_made_to_a_session_mid_hand_over() -> None:
    """
    rv-sf-a1c's item 2 (a link made between a hand-over end and the
    successor's start reads the peer as closed) cannot happen: the root is
    DONE in that window, which is final, and ``link_refusal`` refuses a member
    that is not running. Every live link reaches the store as a
    ``ChannelLinked`` it checks.
    """
    snap = _linked_again(_handed_over(linked()))
    assert "k2" not in snap.channels
    assert snap.link_refusal("k2", "other", frozenset({S, Z})) is LinkRefusal.NOT_RUNNING


def test_the_pools_close_after_a_hand_over_is_told_over_a_told_stop() -> None:
    """
    The root's record, not a stop on each link, says a hand-over is pending:
    a link holding a told stop gets the pool's close too.
    """
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    snap = _handed_over(snap, now=40.0)
    snap, effects = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, 41.0), now=41.0)
    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    assert "stopped: the operator closed its session" in reply(answer)


def test_a_lead_settling_while_its_peer_restarts_is_told_no_stop() -> None:
    snap = _handed_over(linked())
    snap, effects = step(snap, SessionSettled(S), now=8.0)
    assert [w for w in woken(effects) if w.reason is WakeReason.PEER_STOPPED] == []
    _, answer = read(snap)
    assert answer.stopped == () and "closed" not in reply(answer)


def test_the_root_says_restarting_until_a_non_hand_over_end_or_a_new_run() -> None:
    handed = _handed_over(linked())
    assert handed.restarting(Z)
    closed, _ = step(handed, AgentFinished(Z_LEAD, AgentState.DONE, 9.0), now=9.0)
    assert not closed.restarting(Z)
    assert not closed.get(Z_LEAD).handed_over  # type: ignore[union-attr]
    started, _ = step(handed, _spawned(Z_LEAD), now=9.0)
    assert not started.restarting(Z)
    assert not linked().restarting(Z)


def test_a_restart_after_a_told_failure_reads_restarting_not_the_failure() -> None:
    """
    A failed session whose run is still open is resumed over: its end is a
    hand-over, and the failure the lead was told of is not what it is now.
    """
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    snap = _handed_over(snap, now=40.0)
    said = channel_text._not_running_said(snap, Z, "k1", 41.0)
    assert "is restarting" in said and "boom" not in said


def test_a_restart_after_a_told_and_recovered_failure_reads_restarting() -> None:
    snap = _handed_over(_told_then_ran_again(), now=40.0)
    said = channel_text._not_running_said(snap, Z, "k1", 41.0)
    assert "is restarting" in said and "boom" not in said


# -- 8b. sf-a1e: a closed peer never reads restarting --------------------------------


def _closed_then_handed_over(snap: Snapshot) -> tuple[Snapshot, list[SessionWoken]]:
    """
    The pool's close of a held successor (``SessionPool.close``), then the old
    run's own hand-over end, in the order the queue gives them.
    """
    snap, closing = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, 40.0), now=40.0)
    snap, handing = step(
        snap, AgentFinished(Z_LEAD, AgentState.DONE, 41.0, handed_over=True), now=41.0
    )
    return snap, [*woken(closing), *woken(handing)]


def test_a_hand_over_end_after_its_runs_close_changes_nothing() -> None:
    snap, stops = _closed_then_handed_over(linked())
    assert stops == [stop_wake()]
    assert not snap.restarting(Z)
    record = snap.get(Z_LEAD)
    assert record is not None
    assert (record.state, record.ended_at, record.handed_over) == (AgentState.DONE, 40.0, False)


def test_a_failed_peer_relaunched_then_closed_after_its_lead_read_is_never_restarting() -> None:
    """
    The close of a run that already failed and was told is not a new stop
    (``test_a_second_end_of_a_run_already_ended_records_nothing_new``): the
    lead was never shown it restarting or running in between, so its last
    word, "stopped", is still true, and it never reads "restarting".
    """
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    snap, stops = _closed_then_handed_over(snap)
    assert stops == []
    assert not snap.restarting(Z)
    said = channel_text._not_running_said(snap, Z, "k1", 50.0)
    assert "restarting" not in said and "stopped" in said


def test_a_failed_peer_relaunched_then_closed_before_its_lead_read_is_told_once() -> None:
    snap, effects = step(linked(), failed())
    assert woken(effects) == [stop_wake()]
    snap, stops = _closed_then_handed_over(snap)
    assert stops == [] and not snap.restarting(Z)
    snap, answer = read(snap)
    assert [t.stop.state for t in answer.stopped] == [AgentState.FAILED]
    assert "restarting" not in channel_text._not_running_said(snap, Z, "k1", 50.0)


# -- 8c. sf-a1e: one failure wakes its peer once, whenever the bounce lands ---------


def _woken_then_bounced() -> Snapshot:
    """
    ``z`` failed and ``s`` was woken for it; ``z``'s root moved off FAILED (a
    late ``_rate_limit``) before ``s`` read anything.
    """
    snap, effects = step(linked(), _failed_at(9.0), now=9.0)
    assert woken(effects) == [stop_wake()]
    snap, effects = step(snap, StateChanged(Z_LEAD, AgentState.RATE_LIMITED), now=10.0)
    assert woken(effects) == []
    return snap


def _stop_wake_let_go(snap: Snapshot, dropped: str | None, now: float = 10.5) -> Snapshot:
    snap, _ = step(
        snap,
        PeerWakeSent(S, "k1", dropped=dropped, reasons=frozenset({WakeReason.PEER_STOPPED})),
        now=now,
    )
    return snap


def test_a_failure_re_asserted_before_its_lead_read_it_is_said_once() -> None:
    """
    The shell has said nothing of the first wake yet, so it is still held,
    and the store cannot tell that from a wake the shell let go of in a frame
    whose word has not reached it: it asks again, and the two held together
    are one line (``waketext.wake_message``).
    """
    snap, effects = step(_woken_then_bounced(), _failed_at(9.0), now=11.0)
    assert woken(effects) == [stop_wake()]
    message = waketext.wake_message(snap, [stop_wake(), *woken(effects)])
    assert message.count("#brand: the lead of session z") == 1
    snap, answer = read(snap)
    assert [t.stop.error for t in answer.stopped] == ["boom"]
    assert "running again" not in reply(answer)
    _, answer = read(snap)
    assert answer.stopped == ()


def test_the_wake_still_held_for_a_re_asserted_failure_has_it_to_read() -> None:
    """The first wake, still held by the shell, is the one that goes."""
    snap, _ = step(_woken_then_bounced(), _failed_at(9.0), now=11.0)
    assert app._still_to_read(snap, stop_wake())


def test_a_failure_re_asserted_after_its_wake_was_sent_wakes_nobody_again() -> None:
    snap = _stop_wake_let_go(_woken_then_bounced(), dropped=None)
    snap, effects = step(snap, _failed_at(9.0), now=11.0)
    assert woken(effects) == []
    _, answer = read(snap)
    assert [t.stop.error for t in answer.stopped] == ["boom"]


def test_a_failure_re_asserted_after_its_wake_was_dropped_unsent_is_woken_for() -> None:
    snap = _stop_wake_let_go(_woken_then_bounced(), dropped="nothing was left to read")
    snap, effects = step(snap, _failed_at(9.0), now=11.0)
    assert woken(effects) == [stop_wake()]


def test_a_lead_woken_and_unread_at_the_bounce_is_told_running_again() -> None:
    _, answer = read(_woken_then_bounced())
    assert answer.stopped == ()
    assert "is running again" in reply(answer)


def test_a_lead_that_read_between_the_bounce_and_the_re_assert_is_told_the_stop_again() -> None:
    snap, _ = read(_woken_then_bounced())
    snap, effects = step(snap, _failed_at(9.0), now=40.0)
    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    assert [t.stop.error for t in answer.stopped] == ["boom"]


def test_a_new_failure_after_an_unread_bounce_is_told() -> None:
    snap, effects = step(_woken_then_bounced(), _failed_at(12.0), now=12.0)
    assert woken(effects) == [stop_wake()]
    _, answer = read(snap)
    assert [t.stop.ended_at for t in answer.stopped] == [12.0]


def test_a_lead_down_through_a_bounce_is_woken_for_the_failure_at_its_settle() -> None:
    snap, _ = step(linked(), AgentFinished(S_LEAD, AgentState.DONE, 2.0), now=2.0)
    snap, effects = step(snap, _failed_at(9.0), now=9.0)
    assert woken(effects) == []
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.RATE_LIMITED), now=10.0)
    snap, effects = step(snap, _failed_at(9.0), now=11.0)
    assert woken(effects) == []
    snap, _ = step(snap, _spawned(S_LEAD), now=20.0)
    snap, effects = step(snap, SessionSettled(S), now=21.0)
    assert stop_wake() in woken(effects)
    _, answer = read(snap)
    assert [t.stop.error for t in answer.stopped] == ["boom"]


# -- 8d. sf-a1e: a failed root leaving FAILED through an approval runs again ---------


def _approval(node: NodeId = Z_LEAD) -> Any:
    from pptmstr.intents import ApprovalRequested
    from pptmstr.model import PendingApproval

    parked = PendingApproval("p1", node, "Bash", "tu", {"command": "ls"}, "Bash", 31.0)
    return ApprovalRequested(node, parked)


def test_a_told_failed_root_parking_a_call_is_running_again() -> None:
    snap, _ = step(linked(), failed())
    snap, _ = read(snap)
    snap, effects = step(snap, _approval(), now=31.0)
    assert woken(effects) == []
    assert snap.get(Z_LEAD).state is AgentState.AWAITING_APPROVAL  # type: ignore[union-attr]
    assert snap.peer_wakes.get("k1") is None or snap.peer_wakes["k1"].stopped == ()
    _, answer = read(snap)
    assert "is running again" in reply(answer) and answer.stopped == ()


def test_a_running_root_parking_a_call_moves_nothing() -> None:
    snap, _ = step(linked(), _approval(), now=31.0)
    assert snap.again == ()


# -- 9. sf-a1d: an exception on the way out of a teardown is not a failure ---------


class _ExitRaisingClient(_OpenClient):
    """A client whose stream stays open, and whose exit raises."""

    async def __aexit__(self, *exc: object) -> bool:
        raise RuntimeError("the transport broke while closing")


class _StreamRaisingClient(_EndingClient):
    async def receive_messages(self) -> Any:
        raise RuntimeError("the transport broke")
        yield None


def _ends(session: AgentSession) -> list[AgentFinished]:
    return [
        i
        for i in session.bridge.drain()
        if isinstance(i, AgentFinished) and i.node_id == session.node_id
    ]


def _torn_down(
    monkeypatch: Any, client: _OpenClient, *, asked: bool, handed_over: bool = False
) -> Any:
    """
    Run a session on ``client`` until it reads its stream, then cancel it,
    having asked for the teardown first when ``asked``, as ``SessionPool`` does.

    Waited for on the read, not on a count of loop turns: ``run`` connects only
    after its spawn check, which it asks on a worker thread
    (``AgentSession._untrusted_refusal``), and the first check in a process
    reads pptmstr's own trees with git (``region.own_trees``). A cancel that
    lands before the connect never reaches the client's exit, which is what
    these tests are about. Bounded by ``_WAIT_BOUND_S``.
    """
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="go")

    async def go() -> None:
        task = asyncio.ensure_future(session.run())
        deadline = time.monotonic() + _WAIT_BOUND_S
        while not client.reading:
            assert time.monotonic() < deadline, "the session never got to a read of its stream"
            await asyncio.sleep(0.001)
        session.teardown_requested = asked
        session.handed_over = handed_over
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(go())
    return session


def test_a_resumed_run_torn_down_before_its_init_is_the_teardown(monkeypatch: Any) -> None:
    """
    A restart is a resume; torn down before the CLI named its session, its
    stream ends cleanly, and the identity check must not turn that into a
    failure told to every linked lead.
    """
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _EndingClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="go", resume="r-1")
    session.teardown_requested = True
    session.handed_over = True
    asyncio.run(session.run())
    (end,) = _ends(session)
    assert (end.state, end.error, end.handed_over) == (AgentState.DONE, None, True)


def test_a_resumed_run_whose_stream_ends_unasked_before_its_init_still_fails(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _EndingClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="go", resume="r-1")
    asyncio.run(session.run())
    (end,) = _ends(session)
    assert end.state is AgentState.FAILED and "never reported a session id" in (end.error or "")


def test_an_exit_that_raises_during_a_hand_over_is_the_hand_over(monkeypatch: Any) -> None:
    session = _torn_down(monkeypatch, _ExitRaisingClient(), asked=True, handed_over=True)
    (end,) = _ends(session)
    assert (end.state, end.error, end.handed_over) == (AgentState.DONE, None, True)


def test_an_exit_that_raises_during_a_close_is_the_close(monkeypatch: Any) -> None:
    session = _torn_down(monkeypatch, _ExitRaisingClient(), asked=True)
    (end,) = _ends(session)
    assert (end.state, end.error, end.handed_over) == (AgentState.DONE, None, False)


def test_an_exit_that_raises_under_a_cancel_nobody_asked_for_fails(monkeypatch: Any) -> None:
    session = _torn_down(monkeypatch, _ExitRaisingClient(), asked=False)
    (end,) = _ends(session)
    assert end.state is AgentState.FAILED and "transport broke" in (end.error or "")


def test_an_exception_before_any_teardown_fails(monkeypatch: Any) -> None:
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _StreamRaisingClient())
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="go")
    asyncio.run(session.run())
    (end,) = _ends(session)
    assert end.state is AgentState.FAILED and "transport broke" in (end.error or "")


# -- 10. sf-a1d: pptmstr's own prompt is not the peer's activity --------------------


def _prompted(monkeypatch: Any, how: str) -> tuple[Store, AgentSession]:
    """
    A session announced into a store, handed a prompt through the driver --
    ``how`` is "wake" (a notice of pptmstr's) or "send" (the operator's) -- and
    everything it emitted applied to the store.
    """
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="go")
    session.announce()
    store = Store()
    for intent in session.bridge.drain():
        store.apply(intent)
    session._client = _EndingClient()  # type: ignore[assignment]

    async def go() -> None:
        if how == "wake":
            assert await session.wake("a notice")
        else:
            await session.send("hello")

    asyncio.run(go())
    said = list(session.bridge.drain())
    assert [i for i in said if isinstance(i, StateChanged)] != []
    for intent in said:
        store.apply(intent)
    return store, session


@pytest.mark.parametrize("how", ["wake", "send"])
def test_a_prompt_into_a_silent_peer_leaves_its_last_activity_unset(
    monkeypatch: Any, how: str
) -> None:
    store, session = _prompted(monkeypatch, how)
    snap = store.snapshot()
    assert snap.get(session.node_id).state is AgentState.THINKING  # type: ignore[union-attr]
    assert snap.active_at(session.session_id) is None
