"""
A2 of planning/2026-11-29-a-session-never-fails-silently.md: a call the CLI
gives up at the gate, with nobody having answered it, reaches the operator as a
row that stays until acknowledged, and its session reads as unhealthy -- to
itself in ``read_pending`` and to the leads linked to it in ``read_links`` --
until then. A sub-agent parked at the gate is not settled by the silence clock
however long it waits; one whose call is in flight after an allow still is,
past ``SUBAGENT_CALL_VETO_S``.

The driver is driven on a real Bridge for what the gate emits, the reducer for
what the store files, and the inbox row against a recording imgui for what the
operator is shown and can press.
"""

from __future__ import annotations

import asyncio
import dataclasses
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pptmstr import boardlog, fleetsync, sessionfile
from pptmstr import driver as driver_module
from pptmstr.bridge import Bridge
from pptmstr.channels import text as channel_text
from pptmstr.driver import AgentSession
from pptmstr.gate.tools import PEER_MESSAGE_TOOL
from pptmstr.intents import (
    AbandonedCallAcknowledged,
    AgentFinished,
    AgentSpawned,
    ApprovalRequested,
    ApprovalResolved,
    ChannelLinked,
    Intent,
    ParkAbandoned,
    SessionRecalled,
)
from pptmstr.log import LOG
from pptmstr.model import (
    AbandonCause,
    AgentState,
    CallAbandoned,
    NodeId,
    ObligationKind,
    PendingApproval,
    Recalled,
    Snapshot,
)
from pptmstr.pending import pending
from pptmstr.pendingtext import pending_text
from pptmstr.sessionfile import Written
from pptmstr.store import Store, _apply
from pptmstr.ui import inbox
from tests.test_gate import hook_input, pump

TIMEOUT = 5.0
S, Z = "s", "z"
S_LEAD: NodeId = (S, None)
Z_LEAD: NodeId = (Z, None)
WEEKEND = 72 * 60 * 60.0


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def _cancelled_park(bridge: Bridge, *, teardown: bool) -> list[Intent]:
    """
    Park one Write at the gate, cancel the gate's coroutine as the CLI's hook
    timeout does, and return every intent the gate emitted, in order.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(
        session._pre_tool_use(
            hook_input("Write", file_path="/x", content="y"),  # type: ignore[arg-type]
            None,
            {},  # type: ignore[typeddict-item]
        )
    )
    seen: list[Intent] = []

    def parked() -> bool:
        drained = bridge.drain()
        seen.extend(drained)
        store.apply_all(drained)
        return bool(store.snapshot().approvals)

    deadline = time.monotonic() + TIMEOUT
    while not parked():
        assert time.monotonic() < deadline, "the call never parked"
        time.sleep(0.01)
    session.teardown_requested = teardown
    task.cancel()
    deadline = time.monotonic() + TIMEOUT
    while not any(isinstance(i, ApprovalResolved) for i in seen):
        assert time.monotonic() < deadline, "a cancelled park must clear its row"
        seen.extend(bridge.drain())
        time.sleep(0.01)
    assert task.cancelled(), "the cancellation is re-raised, not answered"
    return seen


# -- 1 and 5: the driver -------------------------------------------------------


def test_a_park_the_cli_cancels_is_reported_abandoned_before_its_row_clears(
    bridge: Bridge,
) -> None:
    seen = _cancelled_park(bridge, teardown=False)
    kinds = [type(i) for i in seen if isinstance(i, ParkAbandoned | ApprovalResolved)]
    assert kinds == [ParkAbandoned, ApprovalResolved]
    (abandoned,) = [i for i in seen if isinstance(i, ParkAbandoned)]
    (requested,) = [i for i in seen if isinstance(i, ApprovalRequested)]
    assert abandoned.pending.id == requested.pending.id
    assert abandoned.node_id == requested.node_id
    assert abandoned.waited >= 0.0


def test_a_park_ended_by_closing_the_session_is_not_abandoned(bridge: Bridge) -> None:
    seen = _cancelled_park(bridge, teardown=True)
    assert not any(isinstance(i, ParkAbandoned) for i in seen)
    assert any(isinstance(i, ApprovalResolved) for i in seen)


def test_a_cancel_at_the_hook_timeout_is_filed_as_the_timeout(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The gate's own clock says the wait reached the timeout the hook was
    registered with, and the run was not ending: the CLI's per-hook abort.
    """
    monkeypatch.setattr(driver_module, "APPROVAL_TIMEOUT_S", 0.0)
    (abandoned,) = [
        i for i in _cancelled_park(bridge, teardown=False) if isinstance(i, ParkAbandoned)
    ]
    assert abandoned.cause is AbandonCause.TIMEOUT


def test_a_cancel_short_of_the_timeout_is_not_called_the_timeout(bridge: Bridge) -> None:
    (abandoned,) = [
        i for i in _cancelled_park(bridge, teardown=False) if isinstance(i, ParkAbandoned)
    ]
    assert abandoned.cause is AbandonCause.CANCELLED


def test_the_timeout_is_named_from_the_slack_below_it_and_not_a_moment_sooner(
    bridge: Bridge,
) -> None:
    """
    The gate sees the CLI's timeout early by the hook's transit and its own
    work, so a cancel ``_TIMEOUT_SLACK_S`` short of it is the timeout and one
    any shorter is not. A run that is ending outranks the clock.
    """
    session = AgentSession(bridge, "task")
    at = driver_module.APPROVAL_TIMEOUT_S - driver_module._TIMEOUT_SLACK_S
    assert driver_module._TIMEOUT_SLACK_S == 10.0
    assert session._abandon_cause(at) is AbandonCause.TIMEOUT
    assert session._abandon_cause(at - 0.001) is AbandonCause.CANCELLED
    session._run_ending = True
    assert session._abandon_cause(at) is AbandonCause.RUN_ENDED


@pytest.mark.parametrize("teardown", [False, True])
def test_a_cancelled_park_leaves_no_ghost_in_the_bridge(bridge: Bridge, teardown: bool) -> None:
    """
    ``parked_count`` is what ``app._check_for_lost_approvals`` and the status
    bar compare with the queue, and what the drain watchdog's reset waits on;
    a cancelled park that stays in it reads as an approval lost forever.
    """
    _cancelled_park(bridge, teardown=teardown)
    assert bridge.parked_count == 0


def test_a_ghost_is_popped_only_for_its_own_future(bridge: Bridge) -> None:
    """
    Popping on cancel must not take a later park under the same id with it.
    """
    first = asyncio.run_coroutine_threadsafe(_park_and_unpark(bridge), bridge.loop).result(TIMEOUT)
    assert first == 1


async def _park_and_unpark(bridge: Bridge) -> int:
    old = bridge.park("p")
    bridge.park("p")  # a second registration under the id replaces the first
    bridge.unpark("p", old)
    return bridge.parked_count


class _ClosingClient:
    """
    The SDK client as far as a run ending under a parked call needs: the
    stream ends while a hook task is parked, and leaving the client cancels it
    as ``Query.close()`` cancels its child tasks.
    """

    def __init__(self, session: AgentSession, store: Store) -> None:
        self.session = session
        self.store = store
        self.hook: asyncio.Task[Any] | None = None
        self.seen: list[Intent] = []

    async def __aenter__(self) -> _ClosingClient:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        assert self.hook is not None
        self.hook.cancel()
        with pytest.raises(asyncio.CancelledError):
            await self.hook
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        return None

    async def get_context_usage(self) -> dict[str, Any]:
        raise RuntimeError("no CLI attached")

    async def receive_messages(self) -> Any:
        self.hook = asyncio.ensure_future(
            self.session._pre_tool_use(
                hook_input("Write", file_path="/x", content="y"),  # type: ignore[arg-type]
                None,
                {},  # type: ignore[typeddict-item]
            )
        )
        for _ in range(200):
            await asyncio.sleep(0.005)
            drained = self.session.bridge.drain()
            self.seen.extend(drained)
            self.store.apply_all(drained)
            if self.store.snapshot().approvals:
                break
        assert self.store.snapshot().approvals, "the call never parked"
        return
        yield  # an async generator that ends: the CLI's stream closing


def test_a_park_cancelled_because_the_run_ended_is_filed_as_such(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The CLI process exiting ends the stream; leaving the client cancels the
    parked hook. That is not the hook timeout, and nothing measured says
    whether the call ran.
    """
    store = Store()
    session = AgentSession(bridge, task="lead")
    client = _ClosingClient(session, store)
    monkeypatch.setattr(driver_module, "ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr(driver_module, "APPROVAL_TIMEOUT_S", 0.0)

    bridge.submit(session.run()).result(TIMEOUT)
    client.seen.extend(bridge.drain())
    (abandoned,) = [i for i in client.seen if isinstance(i, ParkAbandoned)]
    # Even with the wait past the timeout: the run ending is the firmer fact.
    assert abandoned.cause is AbandonCause.RUN_ENDED
    assert bridge.parked_count == 0


def test_the_reproduction_end_to_end_leaves_a_row_and_a_health_mark(bridge: Bridge) -> None:
    """
    The defect as the steward met it: after the CLI's abort, NEEDS YOU held
    nothing and a linked lead read the session as merely running.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    # Both leads in the store before the link, as the operator links two
    # sessions that are running.
    pump(store, bridge, lambda: session.node_id in store.snapshot().nodes)
    store.apply_all(
        [
            AgentSpawned(Z_LEAD, None, "peer", "m", 0.0, cwd="/w"),
            ChannelLinked("k1", "brand", frozenset({session.session_id, Z}), "c", 1.0),
        ]
    )
    task = bridge.submit(
        session._pre_tool_use(
            hook_input("Write", file_path="/x", content="y"),  # type: ignore[arg-type]
            None,
            {},  # type: ignore[typeddict-item]
        )
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    task.cancel()
    pump(store, bridge, lambda: not store.snapshot().approvals and bool(store.snapshot().abandoned))

    snap = store.snapshot()
    assert "unhealthy" not in channel_text.links_text(_linked(), Z, now=70.0)
    (row,) = [o for o in snap.needs_you if o.node == session.node_id]
    assert isinstance(row, CallAbandoned)
    assert "Write /x" in row.summary
    assert "unhealthy" in channel_text.links_text(snap, Z, now=time.monotonic())


# -- 2: the store --------------------------------------------------------------


def _parked(
    tool: str = "Write", args: dict[str, Any] | None = None, pid: str = "p1"
) -> PendingApproval:
    return PendingApproval(
        id=pid,
        node=S_LEAD,
        tool_name=tool,
        tool_use_id="tu",
        raw_args=args or {"file_path": "/w/a.py"},
        summary=f"{tool} summary",
        requested_at=2.0,
    )


def _linked() -> Snapshot:
    snap = Snapshot.empty()
    for node in (S_LEAD, Z_LEAD):
        snap, _ = _apply(snap, AgentSpawned(node, None, "do a thing", "m", 0.0, cwd="/w"), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), 1.0)
    return snap


def _abandon(
    snap: Snapshot,
    call: PendingApproval,
    now: float = 50.0,
    cause: AbandonCause = AbandonCause.TIMEOUT,
) -> Snapshot:
    """What the gate emits on the CLI's abort, applied in its order."""
    snap, _ = _apply(snap, ApprovalRequested(call.node, call), 2.0)
    snap, _ = _apply(snap, ParkAbandoned(call.node, call, WEEKEND, cause), now)
    snap, _ = _apply(
        snap,
        ApprovalResolved(call.node, call.id, approved=False, reason="gone", from_operator=False),
        now,
    )
    return snap


def test_an_abandoned_call_is_a_row_naming_the_tool_the_call_and_the_wait() -> None:
    snap = _abandon(_linked(), _parked())

    assert snap.approvals == ()
    (row,) = [o for o in snap.needs_you if o.kind is ObligationKind.ABANDONED]
    assert isinstance(row, CallAbandoned)
    assert row.node == S_LEAD
    assert row.since == 50.0
    assert row.call.approval.tool_name == "Write"
    assert "Write summary" in row.summary
    assert "72 h 0 min" in row.summary
    assert row.key == "abandoned call:p1"


def _row(snap: Snapshot) -> CallAbandoned:
    (row,) = [o for o in snap.needs_you if isinstance(o, CallAbandoned)]
    return row


_SEND = {"channel": "brand", "subject": "hi", "body": "b"}


def test_a_call_given_up_at_the_timeout_says_the_cli_did_not_run_it() -> None:
    """
    Measured on CLI 2.1.300 (planning/2026-11-29-a-session-never-fails-silently.md, A2): a
    call whose hook outlives its timeout is not executed. So that case says so.
    """
    sent = _row(_abandon(_linked(), _parked(PEER_MESSAGE_TOOL, _SEND))).call
    assert sent.cause is AbandonCause.TIMEOUT
    assert "the message was not sent: the CLI did not run the call" in sent.outcome_said
    assert "not known" not in sent.outcome_said

    plain = _row(_abandon(_linked(), _parked("Bash", {"command": "ls"}))).call
    assert "the CLI did not run it" in plain.outcome_said
    assert "not known" not in plain.outcome_said


@pytest.mark.parametrize("cause", [AbandonCause.RUN_ENDED, AbandonCause.CANCELLED])
def test_a_call_whose_wait_ended_otherwise_claims_nothing_about_whether_it_ran(
    cause: AbandonCause,
) -> None:
    """
    The CLI exiting, or cancelling the hook for a reason pptmstr was not told,
    is unmeasured: the row says the wait ended and that whether it ran is not
    known, and never names the hook timeout.
    """
    for call in (_parked(), _parked(PEER_MESSAGE_TOOL, _SEND)):
        got = _row(_abandon(_linked(), call, cause=cause)).call
        assert got.cause is cause
        assert "whether it ran is not known" in got.outcome_said
        assert "did not run" not in got.outcome_said
        assert "timeout" not in got.ended_said
        if cause is AbandonCause.CANCELLED:
            assert "because the CLI ended or cancelled it" in got.ended_said


def test_the_row_clears_on_the_operators_acknowledgement_and_not_before() -> None:
    snap = _abandon(_linked(), _parked())
    # Nothing an agent does ends it: the session settling, another park, its end.
    snap, _ = _apply(snap, ApprovalRequested(S_LEAD, _parked(pid="p2")), 60.0)
    snap, _ = _apply(snap, AgentFinished(S_LEAD, AgentState.FAILED, 61.0, error="x"), 61.0)
    assert [o.key for o in snap.needs_you if isinstance(o, CallAbandoned)] == ["abandoned call:p1"]

    snap, _ = _apply(snap, AbandonedCallAcknowledged("p-other"), 62.0)
    assert len(snap.abandoned) == 1
    snap, _ = _apply(snap, AbandonedCallAcknowledged("p1"), 63.0)
    assert snap.abandoned == ()
    assert not [o for o in snap.needs_you if isinstance(o, CallAbandoned)]


def test_the_row_filed_is_the_one_the_queue_showed() -> None:
    """
    ``ParkAbandoned`` comes before the resolution, so the store's row -- which
    it re-summarises after the park -- is what the operator is shown again.
    """
    snap = _linked()
    call = _parked()
    snap, _ = _apply(snap, ApprovalRequested(S_LEAD, call), 2.0)
    shown = snap.nodes[S_LEAD].pending[0]
    stale = PendingApproval(**{**{f: getattr(call, f) for f in call.__slots__}, "summary": "old"})
    snap, _ = _apply(snap, ParkAbandoned(S_LEAD, stale, 10.0), 50.0)
    assert snap.abandoned[0].approval == shown


def test_an_abandoned_call_for_a_node_the_store_lost_still_reaches_the_operator() -> None:
    snap = Snapshot.empty()
    snap, _ = _apply(snap, ParkAbandoned(("gone", None), _parked(), 10.0), 50.0)
    (row,) = snap.needs_you
    assert isinstance(row, CallAbandoned)


def test_a_call_abandoned_twice_is_filed_once() -> None:
    snap = _linked()
    snap, _ = _apply(snap, ParkAbandoned(S_LEAD, _parked(), 10.0), 50.0)
    snap, _ = _apply(snap, ParkAbandoned(S_LEAD, _parked(), 10.0), 51.0)
    assert len(snap.abandoned) == 1


# -- health: said from the record, to the session and to its peers -------------


def test_a_linked_lead_reads_the_session_as_unhealthy_until_acknowledged() -> None:
    before = channel_text.links_text(_linked(), Z, now=70.0)
    assert "unhealthy" not in before

    snap = _abandon(_linked(), _parked())
    said = channel_text.links_text(snap, Z, now=70.0)
    assert "unhealthy: a call waited 72 h 0 min at its gate and was dropped unanswered" in said
    # Only the session that owns the call: its peer is healthy.
    assert "unhealthy" not in channel_text.links_text(snap, S, now=70.0)

    snap, _ = _apply(snap, AbandonedCallAcknowledged("p1"), 60.0)
    assert "unhealthy" not in channel_text.links_text(snap, Z, now=70.0)


def test_the_senders_read_pending_lists_its_abandoned_sends_to_resend() -> None:
    call = _parked(PEER_MESSAGE_TOOL, {"channel": "brand", "subject": "hi", "body": "b"})
    snap = _abandon(_linked(), call)

    said = pending_text(snap, pending(snap, S, 70.0), now=70.0)
    assert "THE OPERATOR'S: your session is unhealthy" in said
    assert "calls whose wait at the gate ended unanswered" in said
    assert "its wait ended at its hook timeout" in said
    assert "make it again if it is still wanted" in said
    assert "the message was not sent: the CLI did not run the call" in said
    assert PEER_MESSAGE_TOOL in said

    peer = pending_text(snap, pending(snap, Z, 70.0), now=70.0)
    assert "wait at the gate ended" not in peer.split("THE OPERATOR'S")[1].split("YOUR LINKS")[0]


def _operators_section(snap: Snapshot, session: str = S) -> str:
    said = pending_text(snap, pending(snap, session, 70.0), now=70.0)
    return said.split("THE OPERATOR'S")[1].split("YOUR LINKS")[0]


def test_a_run_that_ended_under_its_call_is_not_reported_unhealthy_a_second_time() -> None:
    """
    A run that ended unasked already reaches its linked leads as a stop (A1),
    so its abandoned call is the operator's row and no health mark. A cancel
    short of the timeout with the run still going (an interrupt, or a CLI that
    clamps the timeout) keeps the mark: a clamp is a timeout by another length.
    """
    ended = _abandon(_linked(), _parked(), cause=AbandonCause.RUN_ENDED)
    assert isinstance(_row(ended), CallAbandoned), "the operator is told whatever the cause"
    assert "unhealthy" not in channel_text.links_text(ended, Z, now=70.0)
    assert "your session is unhealthy" not in _operators_section(ended)
    # Still listed to the model, which has to know what to check.
    assert "whether it ran is not known" in _operators_section(ended)

    for cause in (AbandonCause.TIMEOUT, AbandonCause.CANCELLED):
        snap = _abandon(_linked(), _parked(), cause=cause)
        assert "unhealthy" in channel_text.links_text(snap, Z, now=70.0)
        assert "your session is unhealthy" in _operators_section(snap)


def test_read_pending_asks_for_a_check_before_a_call_that_may_have_run_is_made_again() -> None:
    """
    Remaking a call that did not run is sound; remaking one that may have run
    can do it twice. The model is told which, and how to check where pptmstr
    has a way.
    """
    timed_out = _operators_section(_abandon(_linked(), _parked("Bash", {"command": "ls"})))
    assert "make it again if it is still wanted" in timed_out
    assert "the CLI did not run it" in timed_out

    sent = _abandon(_linked(), _parked(PEER_MESSAGE_TOOL, _SEND), cause=AbandonCause.RUN_ENDED)
    section = _operators_section(sent)
    assert "whether it ran is not known" in section
    assert "check whether it took effect before making it again" in section
    assert "read_peer_history" in section
    assert "make it again if it is still wanted" not in section

    board = _parked("mcp__pptmstr__declare_task", {"title": "t"})
    assert "read_board" in _operators_section(
        _abandon(_linked(), board, cause=AbandonCause.CANCELLED)
    )


def _body(call: PendingApproval, cause: AbandonCause = AbandonCause.TIMEOUT) -> str:
    snap = _abandon(_linked(), call, cause=cause)
    return inbox.abandoned_body(snap, _row(snap))


def test_the_operators_row_never_points_at_an_agent_tool() -> None:
    """
    ``read_peer_history`` is the model's; the operator reads a link in its pane.
    """
    for cause in AbandonCause:
        assert "read_peer_history" not in _body(_parked(PEER_MESSAGE_TOOL, _SEND), cause)
    maybe = _body(_parked(PEER_MESSAGE_TOOL, _SEND), AbandonCause.RUN_ENDED)
    assert "link's history in its pane" in maybe
    assert "hook timeout" not in maybe
    assert "whether it ran is not known" in maybe
    timed = _body(_parked("Bash", {"command": "ls"}))
    assert "at its hook timeout" in timed
    assert "the CLI did not run it" in timed


def test_the_operators_row_says_no_health_mark_for_a_run_that_ended() -> None:
    assert "unhealthy" not in _body(_parked(), AbandonCause.RUN_ENDED)
    assert "unhealthy" in _body(_parked())


def test_the_abandoned_list_in_read_pending_is_bounded() -> None:
    """
    The reply is held under ``_MAX_BOARD_CHARS`` with every other list full
    (tests/test_pending.py, about 14k characters of headroom when measured);
    this list adds at most ``MAX_LISTED`` lines, each with the call's summary
    clipped, however many calls and however long their summaries.
    """
    from pptmstr.pendingtext import MAX_LISTED, SUBJECT_CHARS

    snap = _linked()
    for i in range(12):
        call = dataclasses.replace(_parked(pid=f"p{i}"), summary="x" * 5_000)
        snap = _abandon(snap, call, now=50.0 + i)
    said = pending_text(snap, pending(snap, S, 70.0), now=70.0)
    section = said.split("THE OPERATOR'S")[1].split("YOUR LINKS")[0]
    assert section.count("waited 72 h 0 min") == MAX_LISTED
    assert "x" * (SUBJECT_CHARS + 1) not in section
    assert len(section) < 3_000


# -- 3: the wiring -------------------------------------------------------------


def _drawn_row(
    imgui: Any,
    monkeypatch: pytest.MonkeyPatch,
    snap: Snapshot,
    row: CallAbandoned,
    press: str | None,
) -> tuple[list[str], list[str], list[Any], list[NodeId]]:
    """
    ``row`` drawn expanded through ``inbox._row`` -- the dispatcher every queue
    row goes through -- in a real ImGui frame: the buttons, the strings, what
    reached the bridge, and whom "go to" was called for. ``press`` is the button
    label that reads as pressed.
    """
    from pptmstr.ui import decision_view, review, typeset
    from pptmstr.ui.compose import ComposeState
    from pptmstr.ui.focus import FocusState

    typeset.configure(typeset=False)
    buttons: list[str] = []
    drawn: list[str] = []
    real_button, real_text_colored = imgui.button, imgui.text_colored

    def button(label: str, *a: Any) -> bool:
        buttons.append(label)
        real_button(label, *a)
        return label == press

    def text_colored(colour: Any, text: str) -> None:
        drawn.append(text)
        real_text_colored(colour, text)

    monkeypatch.setattr(imgui, "button", button)
    monkeypatch.setattr(imgui, "text_colored", text_colored)
    emitted: list[Any] = []
    went: list[NodeId] = []
    actions = inbox.InboxActions(
        send=lambda n, t: None,
        interrupt=lambda n: None,
        close=lambda n: None,
        dismiss=lambda n: None,
        relaunch=lambda spec: None,
        go_to=went.append,
    )
    typeset.pre_frame()
    imgui.new_frame()
    try:
        imgui.begin("queue")
        inbox._row(
            snap,
            FocusState(),
            review.ReviewState(),
            ComposeState(),
            SimpleNamespace(emit=emitted.append),  # type: ignore[arg-type]
            actions,
            decision_view.DecisionState(),
            obligation=row,
            expanded=True,
            now=100.0,
        )
        imgui.end()
    finally:
        imgui.render()
    return buttons, drawn, emitted, went


def test_the_row_is_drawn_and_its_acknowledge_button_clears_it(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    snap = _abandon(_linked(), _parked())
    (row,) = [o for o in snap.needs_you if isinstance(o, CallAbandoned)]

    buttons, drawn, emitted, _ = _drawn_row(imgui, monkeypatch, snap, row, press=None)
    assert "acknowledge" in buttons
    assert any("the CLI gave it up at its hook timeout" in d for d in drawn)
    assert any("unhealthy" in d for d in drawn)
    assert emitted == []

    _, _, emitted, _ = _drawn_row(imgui, monkeypatch, snap, row, press="acknowledge")
    assert emitted == [AbandonedCallAcknowledged(pending_id="p1")]
    after, _ = _apply(snap, emitted[0], 101.0)
    assert not [o for o in after.needs_you if isinstance(o, CallAbandoned)]


def test_the_key_hint_names_the_rows_buttons() -> None:
    snap = _abandon(_linked(), _parked())
    (row,) = [o for o in snap.needs_you if isinstance(o, CallAbandoned)]
    assert "acknowledge" in inbox.keys_hint(row)


# -- 4: the veto split ---------------------------------------------------------


def test_a_subagent_parked_past_the_veto_is_not_settled_and_one_in_flight_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A call at the gate has a closer that cannot be lost (``_pre_tool_use``'s
    ``finally``), so it vouches for its agent for as long as it is parked. A
    call the gate let through is timed from the allow, and past
    ``SUBAGENT_CALL_VETO_S`` it vouches for nobody.
    """
    from tests.test_driver import _fire_gate, _fire_start, _hurry

    _hurry(monkeypatch)
    monkeypatch.setattr(driver_module, "SUBAGENT_CALL_VETO_S", 0.2)
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    released = asyncio.Event()

    async def park(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        await released.wait()
        return {"hookSpecificOutput": {"permissionDecision": "allow"}}

    async def drive() -> None:
        monkeypatch.setattr(session, "_gate_tool_use", park)
        await _fire_start(session, "alpha-id")
        bridge.drain()
        gated = asyncio.ensure_future(_fire_gate(session, "alpha-id", tool_name="Write"))
        await asyncio.sleep(0)
        assert session._subagent_in_flight["alpha-id"] == {"tu-1": None}

        # Parked for far longer than the veto, and silent the whole way.
        session._subagent_seen_at["alpha-id"] = time.monotonic() - 10.0
        await asyncio.sleep(0.3)
        session._settle_silent_subagents()
        assert session._live_subagents == {"alpha-id"}, "a parked sub-agent was settled"

        # Allowed: the in-flight stretch starts now, not when it parked.
        released.set()
        await gated
        admitted = session._subagent_in_flight["alpha-id"]["tu-1"]
        assert admitted is not None and time.monotonic() - admitted < 0.2
        session._subagent_seen_at["alpha-id"] = time.monotonic() - 10.0
        session._settle_silent_subagents()
        assert session._live_subagents == {"alpha-id"}, "a young call in flight vouches"

        session._subagent_in_flight["alpha-id"]["tu-1"] = time.monotonic() - 1.0
        session._settle_silent_subagents()
        assert session._live_subagents == set(), "a call in flight past the veto vouched"

    asyncio.run(drive())


def test_the_gate_waits_a_weekend_and_the_in_flight_veto_does_not_follow_it() -> None:
    assert driver_module.APPROVAL_TIMEOUT_S == 72 * 60 * 60
    assert driver_module.SUBAGENT_CALL_VETO_S == 6 * 60 * 60


# -- A: across a restart -------------------------------------------------------
#
# Kept in the session's file (``session.json``, key ``abandoned``): it is read
# for every session on the fleet at startup (``fleetsync.recall``), where a
# board log is read only on a resume and a channel log is a link's.

WALL = 1_800_000_000.0


def _run_on_disk(root: Path, steps: list[tuple[Intent, float]]) -> Snapshot:
    """
    Apply ``steps`` to a store with S's file on the fleet, writing every change
    each step implies to the file as the fleet writer would.
    """
    assert isinstance(sessionfile.update(S, {"in_fleet": True, "task": "t"}, root), Written)
    snap = _linked()
    for intent, now in steps:
        after, _ = _apply(snap, intent, now)
        for change in fleetsync.changes(snap, intent, after, WALL + now):
            assert isinstance(sessionfile.update(change.session_id, change.keys, root), Written)
        snap = after
    return snap


def _restarted(root: Path, held: tuple[Intent, ...] = ()) -> Snapshot:
    """
    A new process: ``held`` first (what it saw before the recall landed), then
    the fleet as the files say it, at a wall time an hour on.
    """
    fleet = fleetsync.recall(
        root, list_sessions=lambda: [], clock=boardlog.Clock(wall=WALL + 3600.0, monotonic=5.0)
    )
    snap = Snapshot.empty()
    for intent in (*held, *fleet.sessions):
        snap, _ = _apply(snap, intent, 5.0)
    return snap


def _park_steps(
    call: PendingApproval, cause: AbandonCause = AbandonCause.TIMEOUT
) -> list[tuple[Intent, float]]:
    return [
        (ApprovalRequested(call.node, call), 2.0),
        (ParkAbandoned(call.node, call, WEEKEND, cause, at_wall=WALL + 50.0), 50.0),
        (
            ApprovalResolved(
                call.node, call.id, approved=False, reason="gone", from_operator=False
            ),
            50.0,
        ),
    ]


def test_an_abandoned_call_still_stands_after_a_restart(tmp_path: Path) -> None:
    call = _parked(PEER_MESSAGE_TOOL, _SEND)
    _run_on_disk(tmp_path, _park_steps(call, AbandonCause.RUN_ENDED))

    after = _restarted(tmp_path)
    row = _row(after)
    assert row.call.approval.id == "p1"
    assert row.node == S_LEAD
    assert row.call.approval.tool_name == PEER_MESSAGE_TOOL
    assert row.call.cause is AbandonCause.RUN_ENDED, "the cause is not upgraded by a restart"
    assert row.call.waited == WEEKEND
    # An hour before the restart, on the new process's clock.
    assert row.since == pytest.approx(5.0 - 3600.0 + 50.0)
    assert "whether it ran is not known" in row.call.outcome_said


def test_an_acknowledgement_before_the_restart_leaves_none_after_it(tmp_path: Path) -> None:
    _run_on_disk(
        tmp_path,
        [*_park_steps(_parked()), (AbandonedCallAcknowledged("p1"), 60.0)],
    )
    after = _restarted(tmp_path)
    assert after.abandoned == ()
    assert not [o for o in after.needs_you if isinstance(o, CallAbandoned)]


def test_a_restored_call_is_acknowledged_on_disk_too(tmp_path: Path) -> None:
    _run_on_disk(tmp_path, _park_steps(_parked()))
    once = _restarted(tmp_path)
    acked, _ = _apply(once, AbandonedCallAcknowledged("p1"), 6.0)
    for change in fleetsync.changes(once, AbandonedCallAcknowledged("p1"), acked, WALL + 4000.0):
        assert isinstance(sessionfile.update(change.session_id, change.keys, tmp_path), Written)
    assert _restarted(tmp_path).abandoned == ()


def test_a_restored_call_whose_session_has_no_record_still_shows_naming_the_session(
    tmp_path: Path,
) -> None:
    """
    The recall builds no card over a record the store already holds, and a
    sub-agent's record never survives a restart. The row stands regardless,
    and says which session it was when no card can.
    """
    sub = dataclasses.replace(_parked(pid="p9"), node=(S, "agent-7"))
    _run_on_disk(tmp_path, _park_steps(sub))

    # The card is built: the row hangs off the root, the sub-agent is gone.
    with_card = _row(_restarted(tmp_path))
    assert with_card.node == (S, "agent-7")

    # No card at all for the session: the row names it.
    held = AgentSpawned((S, "agent-x"), None, "other", "m", 0.0, cwd="/w")
    no_card = _restarted(tmp_path, held=(held,))
    assert (S, None) not in no_card.nodes
    row = _row(no_card)
    assert S in row.summary
    assert f"session {S}" in inbox.abandoned_body(no_card, row)


def test_the_file_written_says_the_cause_and_never_a_monotonic_time(tmp_path: Path) -> None:
    _run_on_disk(tmp_path, _park_steps(_parked(), AbandonCause.CANCELLED))
    found = sessionfile.read(S, tmp_path)
    assert isinstance(found, sessionfile.SessionFile)
    (entry,) = found.abandoned or []
    assert entry["cause"] == "cancelled"
    assert entry["at"] == WALL + 50.0
    assert entry["id"] == "p1" and entry["agent"] is None


def test_a_cause_a_later_build_wrote_reads_as_the_one_that_claims_least(tmp_path: Path) -> None:
    _run_on_disk(tmp_path, _park_steps(_parked()))
    found = sessionfile.read(S, tmp_path)
    assert isinstance(found, sessionfile.SessionFile) and found.abandoned
    entry = {**found.abandoned[0], "cause": "struck by lightning"}
    assert isinstance(sessionfile.update(S, {"abandoned": [entry]}, tmp_path), Written)
    assert _row(_restarted(tmp_path)).call.cause is AbandonCause.CANCELLED


# -- sf-a2c2: the recall race, the drawable round trip, and the wording --------


def _written_through(root: Path, snap: Snapshot, intent: Intent, now: float) -> Snapshot:
    """One step of a running process, every change it implies written to disk."""
    after, _ = _apply(snap, intent, now)
    for change in fleetsync.changes(snap, intent, after, WALL + 3600.0 + now):
        assert isinstance(sessionfile.update(change.session_id, change.keys, root), Written)
    return after


def _recalled(root: Path) -> tuple[Intent, ...]:
    clock = boardlog.Clock(wall=WALL + 3600.0, monotonic=5.0)
    return tuple(fleetsync.recall(root, list_sessions=lambda: [], clock=clock).sessions)


@pytest.mark.parametrize("acknowledged", [False, True])
def test_a_call_parked_before_the_recall_lands_does_not_cost_the_restored_one(
    tmp_path: Path, acknowledged: bool
) -> None:
    """
    The recall reads S's file, then lists transcripts, which is slow; a resume
    of S can beat it, and a call of that run can be abandoned -- and even
    acknowledged -- before ``SessionRecalled`` lands. Each of those writes S's
    list from the store, which does not hold A yet. The restore puts A back on
    disk, so it is not lost at the next restart.
    """
    _run_on_disk(tmp_path, _park_steps(_parked(pid="A")))
    pending_recall = _recalled(tmp_path)  # read: the file holds A

    snap = _linked()
    b = _parked(pid="B")
    for intent, now in _park_steps(b):
        snap = _written_through(tmp_path, snap, intent, now)
    if acknowledged:
        snap = _written_through(tmp_path, snap, AbandonedCallAcknowledged("B"), 60.0)
    for intent in pending_recall:
        snap = _written_through(tmp_path, snap, intent, 61.0)
    expected = ["A"] if acknowledged else ["A", "B"]
    assert sorted(c.approval.id for c in snap.abandoned) == expected

    again = _restarted(tmp_path)
    assert sorted(c.approval.id for c in again.abandoned) == expected


def test_an_acknowledged_restored_call_never_returns(tmp_path: Path) -> None:
    _run_on_disk(tmp_path, _park_steps(_parked(pid="A")))
    pending_recall = _recalled(tmp_path)
    snap = _linked()
    for intent, now in _park_steps(_parked(pid="B")):
        snap = _written_through(tmp_path, snap, intent, now)
    for intent in pending_recall:
        snap = _written_through(tmp_path, snap, intent, 61.0)
    snap = _written_through(tmp_path, snap, AbandonedCallAcknowledged("A"), 62.0)

    for _ in range(3):
        restarted = _restarted(tmp_path)
        assert [c.approval.id for c in restarted.abandoned] == ["B"]
        for intent in _recalled(tmp_path):
            restarted = _written_through(tmp_path, restarted, intent, 63.0)


def test_a_recall_that_places_nothing_new_writes_nothing() -> None:
    snap = _linked()
    recalled = SessionRecalled(S, "t", "m", Recalled())
    after, _ = _apply(snap, recalled, 5.0)
    assert fleetsync.changes(snap, recalled, after, WALL) == ()


@pytest.mark.parametrize(
    "summary",
    ["rm a\x00b", "lone \udc80 surrogate", "literal \\u0000 and \\u005c and \\udc80", "plain"],
)
def test_a_summary_survives_any_number_of_restarts_unchanged(tmp_path: Path, summary: str) -> None:
    """
    The file holds the summary in the form the store held it, drawable already,
    and ``drawable.text`` is not idempotent: a restore is not handed to it again.
    """
    from pptmstr import drawable

    call = dataclasses.replace(_parked(), summary=summary)
    _run_on_disk(tmp_path, _park_steps(call))
    shown = drawable.text(summary)
    for _ in range(3):
        restarted = _restarted(tmp_path)
        (held,) = restarted.abandoned
        assert held.approval.summary == shown
        # A rewrite of the list from that store -- another park -- keeps it so.
        snap = restarted
        for intent, now in _park_steps(_parked(pid="other")):
            snap = _written_through(tmp_path, snap, intent, now)
        snap = _written_through(tmp_path, snap, AbandonedCallAcknowledged("other"), 9.0)
        found = sessionfile.read(S, tmp_path)
        assert isinstance(found, sessionfile.SessionFile) and found.abandoned
        assert [e["summary"] for e in found.abandoned] == [shown]


def test_a_file_edited_to_hold_an_undrawable_summary_is_still_drawn(tmp_path: Path) -> None:
    """
    pptmstr never writes a NUL or a lone surrogate to the file; one put there by
    hand is made drawable as it is restored, and the row still shows.
    """
    from pptmstr import drawable

    _run_on_disk(tmp_path, _park_steps(_parked()))
    found = sessionfile.read(S, tmp_path)
    assert isinstance(found, sessionfile.SessionFile) and found.abandoned
    entry = {**found.abandoned[0], "summary": "x\x00y", "agent": None}
    assert isinstance(sessionfile.update(S, {"abandoned": [entry]}, tmp_path), Written)
    (held,) = _restarted(tmp_path).abandoned
    assert held.approval.summary == "x\\u0000y"
    assert not drawable.undrawable(held)


@pytest.mark.parametrize("short", range(0, 7))
def test_the_summary_is_cut_on_an_escape_boundary(short: int) -> None:
    """
    A summary over ``MAX_ABANDONED_SUMMARY`` is cut, and never inside a
    ``\\uXXXX`` that ``drawable.text`` wrote: the cut ends before it, or after it.
    """
    from pptmstr import drawable

    n = fleetsync.MAX_ABANDONED_SUMMARY
    shown = drawable.text("a" * (n - short) + "\x00" + "b" * 10)
    snap = _abandon(
        _linked(), dataclasses.replace(_parked(), summary="a" * (n - short) + "\x00" + "b" * 10)
    )
    (call,) = snap.abandoned
    assert call.approval.summary == shown
    entry = fleetsync._abandoned_entry(call, WALL)
    cut = entry["summary"]
    assert isinstance(cut, str) and len(cut) <= n
    assert shown.startswith(cut)
    if short >= 6:
        assert cut.endswith("\\u0000")
    elif short > 0:
        assert cut == "a" * (n - short)
    else:
        assert cut == "a" * n


def test_a_run_ended_under_a_call_does_not_say_the_cli_ended_it() -> None:
    """
    ``_run_ending`` is set however the run's body is left, pptmstr's own
    exception included, so the row says only that the run ended.
    """
    got = _row(_abandon(_linked(), _parked(), cause=AbandonCause.RUN_ENDED)).call
    assert got.ended_said == "because the session's run ended while it waited"
    assert "CLI" not in got.ended_said
    assert "CLI" not in driver_module._ABANDON_WHY[AbandonCause.RUN_ENDED]
    body = _body(_parked(), AbandonCause.RUN_ENDED)
    assert "the CLI ended" not in body


def test_a_timeout_claims_the_call_did_not_run_only_for_the_tools_measured() -> None:
    """
    Measured on CLI 2.1.300 for Bash and pptmstr's own tools: a call whose hook
    outlives its timeout is not executed. Any other tool is not measured, so it
    is said as not known, and the model is told to check before remaking it.
    """
    for tool in ("Bash", PEER_MESSAGE_TOOL, "mcp__pptmstr__declare_task"):
        call = _row(_abandon(_linked(), _parked(tool, _SEND))).call
        assert call.ran is False, tool
        assert "not known" not in call.outcome_said, tool
    for tool in ("Write", "Edit", "mcp__github__create_issue", "Agent"):
        snap = _abandon(_linked(), _parked(tool))
        call = _row(snap).call
        assert call.cause is AbandonCause.TIMEOUT
        assert call.ran is None, tool
        assert "did not run" not in call.outcome_said, tool
        assert "whether it ran is not known" in call.outcome_said, tool
        assert "Bash" in call.outcome_said, "the measured scope is named"
        assert "at its hook timeout" in call.ended_said
        assert "check whether it took effect" in _operators_section(snap), tool
        body = inbox.abandoned_body(snap, _row(snap))
        assert "did not run" not in body, tool


@pytest.mark.parametrize("cause", list(AbandonCause))
def test_the_row_says_what_its_agent_was_told_by_cause(cause: AbandonCause) -> None:
    body = _body(_parked("Bash", {"command": "ls"}), cause)
    assert "not told of this row" in body
    if cause is AbandonCause.TIMEOUT:
        assert "told only the CLI's words" in body
    else:
        assert "told only the CLI's words" not in body


def test_read_pending_points_an_abandoned_request_command_at_read_commands() -> None:
    call = _parked("mcp__pptmstr__request_command", {"command": "make"})
    section = _operators_section(_abandon(_linked(), call, cause=AbandonCause.CANCELLED))
    assert "check whether it took effect" in section
    assert "read_commands()" in section


def test_an_unreadable_abandoned_entry_is_logged_naming_the_file_and_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The readable calls are restored, the unreadable one is logged at warning
    with the file it is in, and the next write of the list leaves it there.
    """
    _run_on_disk(tmp_path, _park_steps(_parked()))
    found = sessionfile.read(S, tmp_path)
    assert isinstance(found, sessionfile.SessionFile) and found.abandoned
    bad = {**found.abandoned[0], "id": "p-bad", "waited": "long"}
    assert isinstance(sessionfile.update(S, {"abandoned": [*found.abandoned]}, tmp_path), Written)
    path = sessionfile.file_path(S, tmp_path)
    assert path is not None
    import json

    raw = json.loads(path.read_text())
    raw["abandoned"].append(bad)
    path.write_text(json.dumps(raw))

    warned: list[str] = []
    monkeypatch.setattr(LOG, "warn", lambda source, text: warned.append(text))
    restarted = _restarted(tmp_path)
    assert [c.approval.id for c in restarted.abandoned] == ["p1"]
    (line,) = warned
    assert str(path) in line and "'waited'" in line

    acked = _written_through(tmp_path, restarted, AbandonedCallAcknowledged("p1"), 6.0)
    assert acked.abandoned == ()
    assert json.loads(path.read_text())["abandoned"] == [bad]


def test_the_recall_race_through_the_fleet_writer(tmp_path: Path) -> None:
    """
    The same race as above with the changes queued on the writer the app uses,
    which merges a session's queued changes into one write.
    """
    _run_on_disk(tmp_path, _park_steps(_parked(pid="A")))
    pending_recall = _recalled(tmp_path)

    writer = fleetsync.FleetWriter(tmp_path)
    writer.admit(S)
    snap = _linked()
    steps: list[tuple[Intent, float]] = [*_park_steps(_parked(pid="B"))]
    steps += [(intent, 61.0) for intent in pending_recall]
    for intent, now in steps:
        after, _ = _apply(snap, intent, now)
        for change in fleetsync.changes(snap, intent, after, WALL + 3600.0 + now):
            writer.submit(change)
        snap = after
    reports = writer.close()
    assert all(isinstance(getattr(r, "result", None), Written) for r in reports), reports

    assert sorted(c.approval.id for c in _restarted(tmp_path).abandoned) == ["A", "B"]
