"""A linked lead's wait wakes the lead at the other end once (``intents.LinkWaitDue``)."""

from __future__ import annotations

from typing import Any

import pytest

from pptmstr import app, waketext
from pptmstr.bridge import Bridge
from pptmstr.effects import SessionWoken, WakeReason
from pptmstr.intents import ChannelLinked, LinkPaused, LinkWaitDue, PeerMailHanded, StateChanged
from pptmstr.model import AgentState, Snapshot
from pptmstr.settings import Settings
from pptmstr.store import Store
from pptmstr.ui import open_pane
from tests.test_peer_wakes import (
    LEAD,
    Z_LEAD,
    S,
    Z,
    _chained,
    _spawned,
    linked,
    push,
    sent,
    step,
    wake,
)

IDLE = StateChanged(LEAD, AgentState.AWAITING_INPUT)


def waiting() -> tuple[Snapshot, str]:
    """``s`` sent ``z`` a message and went idle at 20.0; the message's id."""
    snap = step(step(linked(), sent(), 10.0)[0], IDLE, 20.0)[0]
    return snap, snap.lead_waits()[0].message


def test_the_shell_says_a_wait_due_once_after_the_setting_and_the_store_wakes_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = Store()
    for node in (LEAD, Z_LEAD):
        store.apply(_spawned(node, None))
    store.apply(ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0))
    store.apply(sent(), now=10.0)
    store.apply(IDLE, now=20.0)
    state = app.AppState(store=store, bridge=Bridge(), settings=Settings(peer_wait_wake_s=120.0))
    said: list[Any] = []
    monkeypatch.setattr(state.bridge, "emit", said.append)
    for state.frame_now in (139.0, 140.0, 141.0):
        state.frame_snap = store.snapshot()
        app._check_for_waiting_leads(state)
    (word,) = said
    assert (word.link_id, word.lead) == ("k1", S)
    woken = (*store.apply(word, now=141.0), *store.apply(word, now=141.0))
    assert woken == (SessionWoken(Z, WakeReason.PEER_WAITING, "k1", waited_s=121.0),)


def test_the_leads_next_message_rearms_and_a_reply_ends_the_wait() -> None:
    snap, first = waiting()
    assert len(step(snap, LinkWaitDue("k1", S, first))[1]) == 1
    snap, _ = step(snap, sent())
    (again,) = snap.lead_waits()
    assert again.message != first
    assert len(step(snap, LinkWaitDue("k1", S, again.message))[1]) == 1
    replied, _ = step(snap, sent(by=Z_LEAD))
    assert replied.lead_waits() == ()
    # A pause is an agreed wait with its own check-in, so it is no wait to wake for.
    paused, _ = step(snap, LinkPaused("k1", S, "the PR merges", Z, 2_000_000_000.0, "", 6.0, LEAD))
    assert paused.lead_waits() == ()
    # Nor is a quiet message, which asks for nothing.
    assert step(step(linked(), sent(quiet=True), 10.0)[0], IDLE, 20.0)[0].lead_waits() == ()


def test_a_wait_on_a_link_in_backoff_wakes_once_the_shell_says_it_and_marks_it() -> None:
    snap, _ = step(_chained(), IDLE, 20.0)
    (wait,) = [w for w in snap.lead_waits() if w.other == Z]
    marked, (woken,) = step(snap, LinkWaitDue("k1", wait.lead, wait.message))
    assert woken.reason is WakeReason.PEER_WAITING and woken.session_id == Z
    assert marked.peer_wakes["k1"].waited == wait.message


def test_the_shell_holds_a_wait_on_a_link_in_backoff_until_its_message_was_delivered_a_while(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Held while the spacing runs, while the message waited on is undelivered (the
    frame its spaced push goes in reads a snapshot from before the push), and
    until ``peer_wait_wake_s`` after its delivery; then said once.
    """
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings(peer_wait_wake_s=120.0))
    said: list[Any] = []
    monkeypatch.setattr(state.bridge, "emit", said.append)
    snap, _ = step(_chained(), IDLE, 20.0)
    (wait,) = [w for w in snap.lead_waits() if w.other == Z]
    until = snap.peer_wakes["k1"].next_wake_at
    assert until is not None and snap.peer_wakes["k1"].in_backoff
    state.frame_snap = snap
    due = wait.since + 120.0

    for state.frame_now in (due + 1.0, until - 1.0):
        app._check_for_waiting_leads(state)
    assert said == [] and state.waits_said == set(), "held by the spacing, not said and forgotten"

    for state.frame_now in (until, until + 1.0, until + 500.0):
        app._check_for_waiting_leads(state)
    assert said == [] and state.waits_said == set(), "held while its message is undelivered"

    pushed = push(snap, wake(Z))
    assert pushed is not None
    delivered = until + 500.0
    state.frame_snap, _ = step(snap, PeerMailHanded(Z, pushed[1]), delivered)
    assert state.frame_snap.concerns[wait.message].delivered_at == delivered
    for state.frame_now in (delivered, delivered + 119.0):
        app._check_for_waiting_leads(state)
    assert said == [] and state.waits_said == set(), "held until the wait has run from delivery"

    for state.frame_now in (delivered + 120.0, delivered + 121.0):
        app._check_for_waiting_leads(state)
    assert [(w.link_id, w.lead, w.message_id) for w in said] == [("k1", S, wait.message)]


def test_the_shell_holds_a_wait_while_a_push_to_either_end_is_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The spacing a push restarts is set at its fate, so in the frame that sends
    one the snapshot still shows the spacing as over: the wait waits for the fate.
    """
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings(peer_wait_wake_s=120.0))
    said: list[Any] = []
    monkeypatch.setattr(state.bridge, "emit", said.append)
    snap, _ = step(_chained(), IDLE, 20.0)
    (wait,) = [w for w in snap.lead_waits() if w.other == Z]
    until = snap.peer_wakes["k1"].next_wake_at
    assert until is not None
    pushed = push(snap, wake(Z))
    assert pushed is not None
    state.frame_snap, _ = step(snap, PeerMailHanded(Z, pushed[1]), until)
    state.frame_now = until + 500.0

    state.wakes_handed[Z] = object()  # type: ignore[assignment]
    app._check_for_waiting_leads(state)
    assert said == [] and state.waits_said == set()

    del state.wakes_handed[Z]
    app._check_for_waiting_leads(state)
    assert [(w.link_id, w.message_id) for w in said] == [("k1", wait.message)]


def test_the_store_arm_marks_a_current_message_once_and_names_it_in_the_wake() -> None:
    snap, current = waiting()
    stale, unwoken = step(snap, LinkWaitDue("k1", S, "c-stale"))
    assert unwoken == [] and stale.peer_wakes == snap.peer_wakes
    marked, (woken,) = step(snap, LinkWaitDue("k1", S, current), now=140.0)
    assert marked.peer_wakes["k1"].waited == current
    line = waketext.wake_line(marked, woken)
    assert "of session s" in line and "has waited on you 2 min on #brand" in line
    assert step(marked, LinkWaitDue("k1", S, current))[1] == []


def test_open_with_you_shows_the_wait_while_the_mark_is_current() -> None:
    snap, current = waiting()
    marked, _ = step(snap, LinkWaitDue("k1", S, current))
    assert open_pane.OpenRows().items(snap) == ()
    (item,) = open_pane.OpenRows().items(marked)
    assert (item.session, item.since, item.said, item.opens) == (S, 20.0, "brand", None)
    assert "waited on" in item.who
    assert open_pane.OpenRows().items(step(marked, sent(by=Z_LEAD))[0]) == ()
