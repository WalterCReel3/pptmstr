"""
A4 of ``planning/2026-11-29-a-session-never-fails-silently.md``: the shell
sends a wake only to a session between turns (``app._send_wakes``).

A wake handed to a session mid-turn waits in the CLI's queue (or the driver's
``Outbox``) and runs as a turn of its own after the running one, and nothing
can take it back. A ``read_peer_messages`` later in the same turn hands the
mail over, so the next turn would open on a wake for mail already read. Held
until the turn ends, the wake is checked against the store
(``app._still_to_read``) when it can go, and a read in that turn lets it go.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

from pptmstr import app, waketext
from pptmstr.bridge import Bridge
from pptmstr.channels.records import EVERY_CHANNEL
from pptmstr.driver import NotTaken, Taken
from pptmstr.effects import SessionWoken, WakeReason
from pptmstr.intents import (
    AgentSpawned,
    ChannelLinked,
    PeerInboxRead,
    PeerSent,
    StateChanged,
)
from pptmstr.model import AgentState, NodeId
from pptmstr.settings import Settings
from pptmstr.store import Store

S, Z = "s", "z"
LEAD: NodeId = (S, None)
Z_LEAD: NodeId = (Z, None)

MID_TURN = (
    AgentState.THINKING,
    AgentState.CALLING_TOOL,
    AgentState.AWAITING_APPROVAL,
    AgentState.RUNNING_TOOL,
    AgentState.RATE_LIMITED,
)

_ids = iter(f"c-{n:012x}" for n in range(1, 10**6))


def _spawned(node: NodeId) -> AgentSpawned:
    return AgentSpawned(
        node_id=node,
        parent=None,
        task="do a thing",
        model="claude-opus-5",
        started_at=0.0,
        agent_type=None,
        cwd="/w",
    )


def sent() -> PeerSent:
    return PeerSent(LEAD, "rq", next(_ids), "brand", "the subject", "the body text", 3.0)


def read() -> PeerInboxRead:
    return PeerInboxRead(Z_LEAD, "rr", 4.0, EVERY_CHANNEL)


def to(state: AgentState) -> StateChanged:
    return StateChanged(Z_LEAD, state)


class _Pool:
    def __init__(self) -> None:
        self.woken: list[tuple[NodeId, str]] = []

    async def wake(
        self,
        node_id: NodeId,
        text: str | Callable[[], Awaitable[str | None]],
    ) -> Taken | NotTaken:
        written = text if isinstance(text, str) else await text()
        if written is None:
            return NotTaken("nothing to say")
        self.woken.append((node_id, written))
        return Taken()


async def _nothing() -> None:
    return None


@pytest.fixture
def shell() -> Iterator[Any]:
    """``s`` and ``z`` linked as #brand, the pattern of ``test_peer_wakes.shell``."""
    bridge = Bridge()
    bridge.start()
    store = Store()
    store.apply(_spawned(LEAD))
    store.apply(_spawned(Z_LEAD))
    store.apply(ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0))
    state = app.AppState(store=store, bridge=bridge, settings=Settings())
    pool = _Pool()
    state.pool = pool  # type: ignore[assignment]

    def frame(at: float, *intents: Any) -> list[tuple[NodeId, str]]:
        state.frame_now = at
        for intent in intents:
            bridge.emit(intent)
        # The push is written from a read of the store, and its fate said after.
        for _ in range(3):
            app.apply_intents(state)
            bridge.submit(_nothing()).result(timeout=5)
        return pool.woken

    try:
        yield state, frame
    finally:
        bridge.stop()


@pytest.mark.parametrize("busy", MID_TURN, ids=[s.value for s in MID_TURN])
def test_a_read_later_in_the_turn_lets_the_held_wake_go(shell: Any, busy: AgentState) -> None:
    state, frame = shell
    frame(99.0, to(busy))
    frame(100.0, sent())

    assert frame(100.0 + app.WAKE_WINDOW_S + 1.0) == []
    assert Z in state.wakes

    frame(110.0, read())
    assert frame(111.0, to(AgentState.AWAITING_INPUT)) == []
    assert state.wakes == {} and state.wake_due == {}
    assert "k1" not in state.store.snapshot().peer_wakes


def test_with_no_read_the_held_wake_goes_when_the_turn_ends(shell: Any) -> None:
    state, frame = shell
    frame(99.0, to(AgentState.THINKING))
    frame(100.0, sent())
    assert frame(105.0) == []

    (woken,) = frame(110.0, to(AgentState.AWAITING_INPUT))

    assert woken[0] == Z_LEAD
    assert woken[1].startswith(waketext.WAKE_HEADING)
    assert "- 1 message(s) on #brand are quoted" in woken[1]
    snap = state.store.snapshot()
    assert snap.peer_unread(Z, snap.channels["k1"]) == ()


def test_mail_arriving_while_held_is_one_wake_at_the_turns_end(shell: Any) -> None:
    _, frame = shell
    frame(99.0, to(AgentState.RUNNING_TOOL))
    frame(100.0, sent())
    assert frame(103.0) == []
    frame(105.0, sent())
    (woken,) = frame(110.0, to(AgentState.AWAITING_INPUT))
    assert "- 2 message(s) on #brand are quoted" in woken[1]


def test_a_supervising_lead_is_woken_at_once(shell: Any) -> None:
    """
    Its own turn is over: a prompt sent now runs now (ANSWERED-IN-WAIT-LOOP,
    the comment on ``AgentState.SUPERVISING``).
    """
    _, frame = shell
    frame(99.0, to(AgentState.SUPERVISING))
    frame(100.0, sent())
    (woken,) = frame(100.0 + app.WAKE_WINDOW_S)
    assert woken[0] == Z_LEAD


def test_a_command_wake_is_held_mid_turn_and_sent_at_its_end(shell: Any) -> None:
    state, frame = shell
    frame(99.0, to(AgentState.THINKING))
    app._hold_wake(state, SessionWoken(Z, WakeReason.COMMAND_ENDED, "cmd-1"))

    assert frame(99.0 + app.WAKE_WINDOW_S + 1.0) == []
    (woken,) = frame(110.0, to(AgentState.AWAITING_INPUT))
    assert 'read_commands(command_id="cmd-1")' in woken[1]


def test_a_held_check_in_whose_pause_is_not_in_force_is_dropped_at_the_turns_end(
    shell: Any,
) -> None:
    state, frame = shell
    frame(99.0, to(AgentState.THINKING))
    app._hold_wake(state, SessionWoken(Z, WakeReason.CHECK_IN, "k1"))

    assert frame(110.0, to(AgentState.AWAITING_INPUT)) == []
    assert state.wakes == {} and state.wake_due == {}


def test_a_lead_that_fails_mid_turn_is_sent_nothing_and_its_wake_is_said_dropped(
    shell: Any,
) -> None:
    state, frame = shell
    frame(99.0, to(AgentState.THINKING))
    frame(100.0, sent())
    assert frame(105.0) == []

    assert frame(110.0, to(AgentState.FAILED)) == []
    spent = state.store.snapshot().wake_spent("k1", Z)
    assert spent is not None and spent.dropped == "its session was not there to be woken"
    assert state.wakes == {}
