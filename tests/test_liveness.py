"""
A5 of planning/2026-11-29-a-session-never-fails-silently.md: what ``read_links``
and ``read_pending`` say of the lead at a link's other end is drawn from
pptmstr's own records -- its state and how long it has been in it, when its
session last did anything, what became of the last wake ordered for it on the
link, and its health (A1's stop, A2's abandoned calls) -- and nothing is asked
of the peer's model.

Also the "running again" tell left over from A1: a lead told that its peer
stopped, or was not in this window, is told on its next ``read_peer_messages``
that the peer is running again, with no wake.

The reducer is driven directly, and the reply text read from it.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

from pptmstr import app
from pptmstr.bridge import Bridge
from pptmstr.channels import text as channel_text
from pptmstr.channels.records import EVERY_CHANNEL, Channel
from pptmstr.driver import NotTaken, Taken, not_taken
from pptmstr.effects import PeerInboxDelivered, SessionWoken, WakeReason
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    ContextPolled,
    Intent,
    MailCarried,
    ParkAbandoned,
    PeerInboxRead,
    PeerMailHanded,
    PeerSent,
    PeerWakeSent,
    SessionSettled,
    StateChanged,
    TopicChanged,
)
from pptmstr.model import (
    MID_TURN,
    PEER_WAKE_CHAIN,
    PEER_WAKE_SPACING_S,
    AgentState,
    ContextSnapshot,
    NodeId,
    PendingApproval,
    Snapshot,
    WakeSpent,
)
from pptmstr.pending import pending
from pptmstr.pendingtext import pending_text
from pptmstr.settings import Settings
from pptmstr.store import Store, _apply

S, Z = "s", "z"
S_LEAD: NodeId = (S, None)
Z_LEAD: NodeId = (Z, None)
Z_BUILDER: NodeId = (Z, "a1")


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


def _context() -> ContextSnapshot:
    return ContextSnapshot(
        used_tokens=1,
        max_tokens=10,
        raw_max_tokens=10,
        percentage=10.0,
        auto_compact_enabled=False,
        auto_compact_threshold=None,
        model="claude-opus-5",
        polled_at=0.0,
    )


def linked() -> Snapshot:
    """``s`` and ``z`` running, linked as k1 under the name ``brand``, at t=1."""
    snap = Snapshot.empty()
    for node in (S_LEAD, Z_LEAD):
        snap, _ = _apply(snap, _spawned(node), 0.0)
        snap, _ = _apply(snap, StateChanged(node, AgentState.AWAITING_INPUT), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), 1.0)
    return snap


def step(snap: Snapshot, intent: Intent, now: float) -> tuple[Snapshot, tuple[Any, ...]]:
    return _apply(snap, intent, now)


def links(snap: Snapshot, now: float, reader: str = S) -> str:
    return channel_text.links_text(snap, reader, now=now)


def pend(snap: Snapshot, now: float, reader: str = S) -> str:
    return pending_text(snap, pending(snap, reader, now), now=now)


def sent_to_z(snap: Snapshot, now: float) -> Snapshot:
    msg = PeerSent(S_LEAD, "rq", "c-000000000001", "brand", "subject", "body", now)
    snap, _ = step(snap, msg, now)
    return snap


def read_by(snap: Snapshot, who: NodeId, now: float) -> tuple[Snapshot, PeerInboxDelivered]:
    snap, effects = step(snap, PeerInboxRead(who, "rr", now, EVERY_CHANNEL), now)
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    return snap, answer


def reply(answer: PeerInboxDelivered, reader: str = S) -> str:
    return channel_text._peer_messages_text(answer, None, reader, now_wall=1_000_000.0)


# -- 1. last activity ---------------------------------------------------------------


def test_a_peers_activity_is_the_last_thing_its_session_reported() -> None:
    snap = linked()
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.THINKING), 10.0)
    snap, _ = step(snap, TopicChanged(Z_LEAD, "reading store.py"), 20.0)
    assert snap.active_at(Z) == 20.0
    assert "last active 3 minute(s) ago" in links(snap, now=200.0)
    assert "last active 3 minute(s) ago" in pend(snap, now=200.0)


def test_a_sub_agents_activity_is_its_sessions() -> None:
    snap = linked()
    snap, _ = step(snap, _spawned(Z_BUILDER, Z_LEAD), 10.0)
    snap, _ = step(snap, TopicChanged(Z_BUILDER, "running pytest"), 50.0)
    assert snap.active_at(Z) == 50.0


def test_pptmstrs_own_poll_is_not_the_peers_activity() -> None:
    snap = linked()
    snap, _ = step(snap, TopicChanged(Z_LEAD, "reading"), 10.0)
    snap, _ = step(snap, ContextPolled(Z_LEAD, _context()), 90.0)
    assert snap.active_at(Z) == 10.0


def test_the_state_is_said_with_how_long_it_has_held() -> None:
    snap = linked()
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.AWAITING_APPROVAL), 100.0)
    said = links(snap, now=100.0 + 40 * 60)
    assert "parked at its gate for 40 minute(s)" in said


# -- 2. what became of the wake ------------------------------------------------------


def test_a_wake_ordered_for_a_peer_mid_turn_is_said_held_until_its_turn_ends() -> None:
    snap = linked()
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.AWAITING_APPROVAL), 5.0)
    snap = sent_to_z(snap, 10.0)
    assert Z in snap.peer_wakes["k1"].pending
    said = links(snap, now=12.0)
    assert "wake: held until its turn ends (parked at its gate)" in said
    assert "wake: held until its turn ends (parked at its gate)" in pend(snap, now=12.0)


def test_a_wake_ordered_for_a_peer_between_turns_is_said_not_yet_sent() -> None:
    snap = sent_to_z(linked(), 10.0)
    assert "wake: ordered, not yet sent" in links(snap, now=11.0)


def test_a_push_is_said_pushed_then_handed_over_once_taken() -> None:
    snap = sent_to_z(linked(), 10.0)
    snap, _ = step(snap, PeerWakeSent(Z, "k1"), 12.0)
    assert "wake: pushed to its session, whether it took it is not yet known" in links(
        snap, now=60.0
    )
    taken = PeerMailHanded(Z, (MailCarried("k1", True, ("c-000000000001",)),))
    snap, _ = step(snap, taken, 14.0)
    assert (
        "wake: handed to its session 1 minute(s) ago (for mail on this link); its lead was "
        "handed the link's mail 1 minute(s) ago"
    ) in links(snap, now=100.0)


def test_a_wake_dropped_is_said_not_sent_with_the_reason() -> None:
    snap = sent_to_z(linked(), 10.0)
    snap, _ = step(
        snap, PeerWakeSent(Z, "k1", dropped="its session was not there to be woken"), 12.0
    )
    said = links(snap, now=20.0)
    assert (
        "wake: NOT SENT 8 second(s) ago (for mail on this link): its session was not there "
        "to be woken"
    ) in said


def test_no_wake_is_said_as_none_let_go_of() -> None:
    said = links(linked(), now=5.0)
    assert "wake: none sent or dropped on this link in this run" in said
    assert "none ordered" not in said


def test_the_store_and_the_shell_agree_on_what_is_mid_turn() -> None:
    assert app._MID_TURN is MID_TURN


# -- 3. health -----------------------------------------------------------------------


def test_a_stopped_peer_is_said_through_the_stop_and_never_as_running() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"), 9.0)
    said = links(snap, now=69.0)
    assert "is running" not in said
    assert "stopped: its session failed with the error" in said and "boom" in said
    assert "1 minute(s) ago" in said
    assert "stopped: its session failed" in pend(snap, now=69.0)


def test_an_abandoned_call_reads_as_unhealthy_in_both() -> None:
    call = PendingApproval(
        id="p1",
        node=Z_LEAD,
        tool_name="Write",
        tool_use_id="tu",
        raw_args={"file_path": "/w/a.py"},
        summary="w",
        requested_at=1.0,
    )
    snap = linked()
    snap, _ = step(snap, ParkAbandoned(Z_LEAD, call, 60.0), 50.0)
    assert "unhealthy" in links(snap, now=60.0)
    assert "unhealthy" in pend(snap, now=60.0)


# -- 4. running again ------------------------------------------------------------------


def _resumed(snap: Snapshot, now: float) -> tuple[Snapshot, list[SessionWoken]]:
    snap, _ = step(snap, _spawned(Z_LEAD), now)
    snap, effects = step(snap, SessionSettled(Z), now)
    return snap, [e for e in effects if isinstance(e, SessionWoken)]


def test_a_lead_told_its_peer_stopped_is_told_it_runs_again_without_a_wake() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"), 9.0)
    snap, answer = read_by(snap, S_LEAD, 20.0)
    assert "stopped" in reply(answer)
    snap, woken = _resumed(snap, 100.0)
    assert [w for w in woken if w.session_id == S] == []
    snap, answer = read_by(snap, S_LEAD, 160.0)
    said = reply(answer)
    assert "is running again" in said and "1 minute(s)" in said
    snap, answer = read_by(snap, S_LEAD, 170.0)
    assert "running again" not in reply(answer)


def test_a_lead_never_told_of_the_stop_is_not_told_of_the_resume() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"), 9.0)
    snap, _ = _resumed(snap, 100.0)
    _, answer = read_by(snap, S_LEAD, 160.0)
    said = reply(answer)
    assert "running again" not in said and "stopped" not in said


def test_a_peer_told_absent_that_comes_back_is_told_running_again() -> None:
    snap = Snapshot.empty()
    snap, _ = step(snap, _spawned(S_LEAD), 0.0)
    restored = Channel(
        id="k1", name="brand", members=frozenset({S, Z}), charter="c", created_at=1.0
    )
    snap, _ = step(snap, ChannelsRestored((restored,)), 1.0)
    snap, _ = step(snap, SessionSettled(S), 2.0)
    snap, answer = read_by(snap, S_LEAD, 3.0)
    assert "not running in this window" in reply(answer)
    snap, woken = _resumed(snap, 10.0)
    assert [w for w in woken if w.session_id == S] == []
    _, answer = read_by(snap, S_LEAD, 20.0)
    assert "is running again" in reply(answer)


def test_a_stop_after_the_resume_replaces_the_running_again_tell() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"), 9.0)
    snap, _ = read_by(snap, S_LEAD, 20.0)
    snap, _ = _resumed(snap, 100.0)
    snap, _ = step(snap, AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="again"), 120.0)
    _, answer = read_by(snap, S_LEAD, 160.0)
    said = reply(answer)
    assert "running again" not in said and "again" in said and "stopped" in said


# -- the shell says why a wake went unsent ------------------------------------------


POOL_SAID = "the pool had no word for it"


class _Pool:
    def __init__(self) -> None:
        self.woken: list[tuple[NodeId, str]] = []
        # What ``SessionPool.wake`` answers: False for a session with no
        # connected client, which writes nothing.
        self.takes = True
        self.why = POOL_SAID

    async def wake(
        self,
        node_id: NodeId,
        text: str | Callable[[], Awaitable[str | None]],
    ) -> Taken | NotTaken:
        written = text if isinstance(text, str) else await text()
        self.woken.append((node_id, written or ""))
        return Taken() if self.takes and written is not None else NotTaken(self.why)


async def _nothing() -> None:
    return None


@pytest.fixture
def shell() -> Iterator[Any]:
    """``s`` and ``z`` linked as #brand, both waiting for input, through the frame loop."""
    bridge = Bridge()
    bridge.start()
    store = Store()
    for node in (S_LEAD, Z_LEAD):
        store.apply(_spawned(node), now=0.0)
        store.apply(StateChanged(node, AgentState.AWAITING_INPUT), now=0.0)
    store.apply(ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), now=1.0)
    state = app.AppState(store=store, bridge=bridge, settings=Settings())
    state.pool = _Pool()  # type: ignore[assignment]

    def frame(at: float, *intents: Intent) -> Snapshot:
        state.frame_now = at
        for intent in intents:
            bridge.emit(intent)
        # A push reads the store when it is written, and the shell's word and
        # the push's fate are applied on the frames after.
        for _ in range(3):
            app.apply_intents(state)
            bridge.submit(_nothing()).result(timeout=5)
        snap: Snapshot = state.store.snapshot()
        return snap

    try:
        yield state, frame
    finally:
        bridge.stop()


def _message(at: float) -> PeerSent:
    return PeerSent(S_LEAD, "rq", "c-000000000001", "brand", "subject", "body", at)


def test_the_shell_says_a_wake_it_sent_was_sent(shell: Any) -> None:
    state, frame = shell
    frame(10.0, _message(10.0))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    assert state.pool.woken
    assert snap.wake_spent("k1", Z) == WakeSpent(
        12.0, None, 12.0, frozenset({WakeReason.PEER_MESSAGE})
    )


def test_the_shell_says_a_wake_whose_mail_was_read_first_was_not_sent(shell: Any) -> None:
    _, frame = shell
    frame(10.0, _message(10.0))
    frame(11.0, PeerInboxRead(Z_LEAD, "rr", 11.0, EVERY_CHANNEL))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped == app._NOTHING_LEFT


def test_the_shell_says_a_wake_for_a_session_that_ended_was_not_sent(shell: Any) -> None:
    _, frame = shell
    frame(10.0, _message(10.0))
    frame(11.0, AgentFinished(Z_LEAD, AgentState.FAILED, 11.0, error="boom"))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped == "its session was not there to be woken"


def test_the_shell_says_a_wake_with_no_pool_was_not_sent(shell: Any) -> None:
    state, frame = shell
    state.pool = None
    frame(10.0, _message(10.0))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped == "no session pool"


# -- read_links narrowed to one link -------------------------------------------------


def test_read_links_names_one_link_when_asked() -> None:
    snap = linked()
    snap, _ = step(snap, _spawned(("y", None)), 2.0)
    snap, _ = step(snap, ChannelLinked("k2", "other", frozenset({S, "y"}), "c", 2.0), 2.0)
    one = channel_text.links_text(snap, S, now=5.0, channel="brand")
    assert "1 link(s)" in one and "#brand" in one and "#other" not in one
    assert "no link named #nope" in channel_text.links_text(snap, S, now=5.0, channel="nope")


# -- sf-a5c: what the pool did with the wake ------------------------------------------


def test_a_wake_the_pool_drops_reads_as_not_sent_with_why(shell: Any) -> None:
    state, frame = shell
    state.pool.takes = False
    frame(10.0, _message(10.0))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    assert state.pool.woken
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped == POOL_SAID
    said = channel_text.links_text(snap, S, now=20.0)
    assert "handed to its session" not in said
    assert f"NOT SENT 8 second(s) ago (for mail on this link): {POOL_SAID}" in said


def test_a_wake_the_session_did_not_take_reads_as_not_sent_with_the_cause_it_gave(
    shell: Any,
) -> None:
    state, frame = shell
    cause = not_taken("the turn was cut short")

    async def refuses(node_id: NodeId, text: Any) -> NotTaken:
        return NotTaken(cause)

    state.pool.wake = refuses
    frame(10.0, _message(10.0))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped == cause
    said = channel_text.links_text(snap, S, now=20.0)
    assert f"NOT SENT 8 second(s) ago (for mail on this link): {cause}" in said


def test_a_wake_whose_send_raised_reads_as_not_known_delivered(shell: Any) -> None:
    state, frame = shell

    async def raises(node_id: NodeId, text: str) -> Taken | NotTaken:
        raise ConnectionError("pipe closed")

    state.pool.wake = raises
    frame(10.0, _message(10.0))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped is not None
    assert "ConnectionError: pipe closed" in spent.dropped


def test_the_store_marks_only_a_wake_it_holds_as_handed() -> None:
    snap, _ = step(linked(), PeerWakeSent(Z, "k1", dropped="gone", undelivered=True), 5.0)
    assert snap.wake_spent("k1", Z) is None
    snap = sent_to_z(snap, 10.0)
    snap, _ = step(snap, PeerWakeSent(Z, "k1", dropped="nothing"), 12.0)
    snap, _ = step(snap, PeerWakeSent(Z, "k1", dropped="gone", undelivered=True), 13.0)
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped == "nothing"


def test_a_session_with_a_push_out_is_sent_no_other_until_its_fate(shell: Any) -> None:
    state, frame = shell
    gate = asyncio.Event()
    written: list[str] = []

    async def held_then_not_taken(node_id: NodeId, text: Any) -> Taken | NotTaken:
        written.append(await text())
        if len(written) == 1:
            await gate.wait()
            return NotTaken(POOL_SAID)
        return Taken()

    state.pool.wake = held_then_not_taken
    frame(10.0, _message(10.0))
    frame(10.0 + app.WAKE_WINDOW_S)
    second = PeerSent(S_LEAD, "rq2", "c-000000000002", "brand", "subject", "body", 13.0)
    frame(13.0, second)
    frame(13.0 + app.WAKE_WINDOW_S)
    assert len(written) == 1
    state.bridge.loop.call_soon_threadsafe(gate.set)
    spent = frame(16.0).wake_spent("k1", Z)
    assert spent is not None and spent.dropped == POOL_SAID

    # Ordered again, after the link's spacing from the push not taken.
    frame(12.0 + PEER_WAKE_SPACING_S)

    assert len(written) == 2 and "- 2 message(s) on #brand are quoted" in written[1]


# -- sf-a5c: resumes are not stops ----------------------------------------------------


def test_a_resume_rides_its_own_field_and_stopped_holds_stops_only() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"), 9.0)
    snap, answer = read_by(snap, S_LEAD, 20.0)
    assert [t.stop.session_id for t in answer.stopped] == [Z] and answer.again == ()
    snap, _ = _resumed(snap, 100.0)
    _, answer = read_by(snap, S_LEAD, 160.0)
    assert answer.stopped == ()
    assert [t.stop.session_id for t in answer.again] == [Z]
    assert "is running again" in reply(answer)


# -- sf-a5c: one liveness path, said once ---------------------------------------------


@pytest.mark.parametrize("fn", [channel_text.links_text, pending_text])
def test_now_is_required(fn: Any) -> None:
    assert inspect.signature(fn).parameters["now"].default is inspect.Parameter.empty


def test_read_pending_says_a_peer_is_not_running_once() -> None:
    snap, _ = step(linked(), AgentFinished(Z_LEAD, AgentState.FAILED, 9.0, error="boom"), 9.0)
    line = next(ln for ln in pend(snap, now=69.0).splitlines() if "#brand" in ln)
    assert "(not running)" not in line and "its session is not running" not in line
    assert line.count("stopped: its session failed") == 1


def test_read_pending_says_a_running_peer_runs_once() -> None:
    line = next(ln for ln in pend(linked(), now=5.0).splitlines() if "#brand" in ln)
    assert "(running)" not in line
    assert line.count("its session is running in this window") == 1


# -- sf-a5c: the two wordings sf-a5 left untested -------------------------------------


def test_a_wake_for_a_peer_still_starting_is_said_held_until_it_has_started() -> None:
    snap = linked()
    snap, _ = step(snap, StateChanged(Z_LEAD, AgentState.SPAWNING), 5.0)
    snap = sent_to_z(snap, 10.0)
    assert Z in snap.peer_wakes["k1"].pending
    assert "wake: held until its session has started" in links(snap, now=11.0)


def test_a_wake_on_a_link_in_backoff_is_said_spaced_with_its_hop() -> None:
    from tests.test_peer_wakes import _chained

    said = links(_chained(), now=60.0)
    assert f"(hop {PEER_WAKE_CHAIN + 2}: this link's leads keep waking each other)" in said


# -- sf-a5c: last active is what the CLI reported ------------------------------------


def test_a_wake_into_a_silent_peer_leaves_its_last_activity_alone() -> None:
    snap = linked()
    snap, _ = step(snap, TopicChanged(Z_LEAD, "reading"), 10.0)
    snap = sent_to_z(snap, 20.0)
    snap, _ = step(snap, PeerWakeSent(Z, "k1"), 22.0)
    # What the driver says once the wake is handed over: pptmstr's expectation.
    snap, _ = step(
        snap,
        StateChanged(Z_LEAD, AgentState.THINKING, "reading a notice from pptmstr", prompted=True),
        23.0,
    )
    assert snap.active_at(Z) == 10.0
    assert "last active 1 minute(s) ago" in links(snap, now=80.0)


def test_pptmstrs_announce_and_ends_are_not_the_peers_activity() -> None:
    snap = linked()
    snap, _ = step(snap, TopicChanged(Z_LEAD, "reading"), 10.0)
    snap, _ = step(snap, _spawned(Z_BUILDER, Z_LEAD), 20.0)
    assert snap.active_at(Z) == 20.0  # the CLI's SubagentStart
    snap, _ = step(snap, AgentFinished(Z_BUILDER, AgentState.CANCELLED, 30.0), 30.0)
    snap, _ = step(snap, AgentFinished(Z_LEAD, AgentState.DONE, 31.0), 31.0)
    snap, _ = step(snap, _spawned(Z_LEAD), 40.0)
    assert snap.active_at(Z) == 20.0


# -- sf-a5c: what is said when no wake is recorded -----------------------------------


def test_a_closed_links_wakes_are_still_said() -> None:
    snap = sent_to_z(linked(), 10.0)
    snap, _ = step(snap, PeerWakeSent(Z, "k1"), 12.0)
    snap, _ = step(snap, ChannelClosed("k1", 13.0), 13.0)
    assert not snap.channels["k1"].live
    said = links(snap, now=20.0)
    assert "none sent or dropped" not in said and "none ordered" not in said
    assert "handed to its session 8 second(s) ago (for mail on this link)" in said


def test_a_stop_wake_and_a_check_in_wake_are_recorded_with_their_reason() -> None:
    snap, _ = step(
        linked(), PeerWakeSent(Z, "k1", reasons=frozenset({WakeReason.PEER_STOPPED})), 12.0
    )
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.reasons == frozenset({WakeReason.PEER_STOPPED})
    assert "handed to its session 8 second(s) ago (to tell it a lead on this link stopped)" in (
        links(snap, now=20.0)
    )
    snap, _ = step(snap, PeerWakeSent(Z, "k1", reasons=frozenset({WakeReason.CHECK_IN})), 30.0)
    assert "(for the check-in of this link's pause)" in links(snap, now=31.0)


def test_the_shell_records_a_stop_wake(shell: Any) -> None:
    state, frame = shell
    frame(10.0, AgentFinished(S_LEAD, AgentState.FAILED, 10.0, error="boom"))
    snap = frame(10.0 + app.WAKE_WINDOW_S)
    assert state.pool.woken
    spent = snap.wake_spent("k1", Z)
    assert spent is not None and spent.dropped is None
    assert spent.reasons == frozenset({WakeReason.PEER_STOPPED})
