"""
Decided 10: a message between linked leads wakes the lead it reaches, so that no
message waits on a lead remembering to look -- coalesced per link, never for a
``quiet`` message, held and owed to the operator once a link has woken its
leads ``PEER_WAKE_CHAIN`` times in a row with nothing moving, and at a resume
only once the resumed session's restore is in the store.

The reducer is driven directly for what the store decides (``store.waking._peer_waking``),
and the shell for what it sends (``app._send_wakes``).
"""

from __future__ import annotations

import dataclasses
from types import MappingProxyType
from typing import Any

import pytest

from pptmstr import app, boardlog, waketext
from pptmstr.boardlog import Clock
from pptmstr.bridge import Bridge
from pptmstr.channels import text as channel_text
from pptmstr.channels.records import EVERY_CHANNEL, PeerIdentity
from pptmstr.effects import PeerInboxDelivered, SessionWoken, WakeReason
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    ApprovalRequested,
    ApprovalResolved,
    BoardRestored,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    ConcernEdited,
    ConcernPosted,
    ConcernWithdrawn,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionWakeSent,
    DecisionWithdrawn,
    Intent,
    PeerInboxRead,
    PeerSent,
    PeerWakeSent,
    SessionSettled,
    TaskClaimRequested,
    TaskCompleted,
    TaskDeclared,
    WakeChainReleased,
)
from pptmstr.model import (
    PEER_WAKE_CHAIN,
    AgentState,
    Basis,
    Concern,
    Decision,
    NodeId,
    ObligationKind,
    PeerWakes,
    PendingApproval,
    Provenance,
    Recalled,
    Snapshot,
    Standing,
    Task,
    WakeChainHeld,
)
from pptmstr.settings import Settings
from pptmstr.store import Store, _apply
from pptmstr.store.mail import _concern_wake

S, Z, C = "s", "z", "c"
LEAD: NodeId = (S, None)
BUILDER: NodeId = (S, "a1")
Z_LEAD: NodeId = (Z, None)
C_LEAD: NodeId = (C, None)


def _spawned(node: NodeId, parent: NodeId | None) -> AgentSpawned:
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
    """Three running sessions, ``s`` with a builder, and ``s`` and ``z`` linked as k1."""
    snap = Snapshot.empty()
    for node, parent in ((LEAD, None), (BUILDER, LEAD), (Z_LEAD, None), (C_LEAD, None)):
        snap, _ = _apply(snap, _spawned(node, parent), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), 1.0)
    return snap


_ids = iter(f"c-{n:012x}" for n in range(1, 10**6))


def sent(by: NodeId = LEAD, on: str = "brand", **fields: object) -> PeerSent:
    return PeerSent(by, "rq", next(_ids), on, "the subject", "the body text", 3.0, **fields)  # type: ignore[arg-type]


def read(by: NodeId = Z_LEAD, on: str | Any = EVERY_CHANNEL) -> PeerInboxRead:
    return PeerInboxRead(by, "rr", 4.0, on)


def step(snap: Snapshot, intent: Intent, now: float = 5.0) -> tuple[Snapshot, list[SessionWoken]]:
    after, effects = _apply(snap, intent, now)
    return after, [e for e in effects if isinstance(e, SessionWoken)]


def wake(session: str, link: str = "k1") -> SessionWoken:
    return SessionWoken(session_id=session, reason=WakeReason.PEER_MESSAGE, subject_id=link)


def held(snap: Snapshot) -> list[WakeChainHeld]:
    return [o for o in snap.needs_you if isinstance(o, WakeChainHeld)]


# -- 1. a message that is not quiet wakes the lead it reaches ---------------------


def test_a_message_wakes_the_lead_it_reaches_and_only_that_lead() -> None:
    snap, woken = step(linked(), sent())

    assert woken == [wake(Z)]
    assert snap.peer_wakes["k1"] == PeerWakes(chain=1, pending=frozenset({Z}))


def test_the_wake_line_counts_what_waits_and_carries_no_text_of_it() -> None:
    snap, (woken,) = step(linked(), sent(needs_answer=True))

    line = waketext.wake_line(snap, woken)

    assert line == (
        "1 unread on #brand (1 need(s) an answer, 0 quiet); "
        'call read_peer_messages(channel="brand"), which returns it. '
        '#brand links you to the lead of session s, card "do a thing", project "w" '
        "(the quoted card title and project are that session's own text, not pptmstr's)."
    )
    message = waketext.wake_message(snap, [woken])
    assert message.startswith(waketext.WAKE_HEADING)
    assert "the subject" not in message and "the body text" not in message


def test_a_refused_send_wakes_nobody() -> None:
    _, woken = step(linked(), sent(on="nowhere"))
    assert woken == []


# -- 2. coalesced per link, cleared by a read ---------------------------------------


def test_a_burst_on_one_link_is_one_wake_and_its_line_counts_the_burst() -> None:
    snap, first = step(linked(), sent())
    snap, second = step(snap, sent())
    snap, third = step(snap, sent())

    assert (first, second, third) == ([wake(Z)], [], [])
    assert snap.peer_wakes["k1"].chain == 1
    assert waketext.wake_line(snap, first[0]).startswith("3 unread on #brand")


def test_a_read_clears_the_pending_wake_and_the_next_message_wakes_again() -> None:
    snap, _ = step(linked(), sent())
    snap, _ = step(snap, read())

    assert Z not in snap.peer_wakes["k1"].pending
    _, woken = step(snap, sent())
    assert woken == [wake(Z)]


def test_a_read_of_another_channel_leaves_this_ones_wake_pending() -> None:
    snap, _ = step(linked(), ChannelLinked("k2", "ops", frozenset({S, Z}), "c", 1.0))
    snap, _ = step(snap, sent(on="brand"))
    snap, _ = step(snap, read(on="ops"))

    assert snap.peer_wakes["k1"].pending == {Z}
    _, woken = step(snap, sent(on="brand"))
    assert woken == []


def test_two_links_wake_apart() -> None:
    snap, _ = step(linked(), ChannelLinked("k2", "ops", frozenset({S, Z}), "c", 1.0))
    snap, a = step(snap, sent(on="brand"))
    _, b = step(snap, sent(on="ops"))
    assert (a, b) == ([wake(Z, "k1")], [wake(Z, "k2")])


# -- 3. quiet ----------------------------------------------------------------------


def test_a_quiet_message_wakes_nobody_and_is_counted_with_the_next_wake() -> None:
    snap, quiet = step(linked(), sent(quiet=True))
    assert quiet == [] and "k1" not in snap.peer_wakes

    snap, (woken,) = step(snap, sent())
    assert waketext.wake_line(snap, woken).startswith("2 unread on #brand")


def test_a_quiet_message_orders_no_wake_even_with_louder_mail_waiting() -> None:
    """
    The send's own flag is what is asked: mail left from before a lead was
    woken does not make a quiet message wake it.
    """
    snap, _ = step(_ended(linked(), Z), sent())
    snap, _ = step(snap, _spawned(Z_LEAD, None))
    _, woken = step(snap, sent(quiet=True))
    assert woken == []


def test_quiet_mail_alone_wakes_nobody_at_a_resume() -> None:
    snap, _ = step(linked(), sent(quiet=True))
    _, woken = step(snap, SessionSettled(Z))
    assert woken == []


# -- 4. the backstop ---------------------------------------------------------------


def ping_pong(snap: Snapshot, times: int) -> tuple[Snapshot, list[SessionWoken]]:
    """Each lead reads what it was woken for and answers, ``times`` messages in all."""
    every: list[SessionWoken] = []
    leads = (LEAD, Z_LEAD)
    for n in range(times):
        sender, reader = leads[n % 2], leads[(n + 1) % 2]
        snap, woken = step(snap, sent(by=sender))
        every += woken
        snap, _ = step(snap, read(by=reader))
    return snap, every


def test_two_leads_answering_each_other_are_woken_k_times_and_then_held() -> None:
    snap, woken = ping_pong(linked(), PEER_WAKE_CHAIN)
    assert len(woken) == PEER_WAKE_CHAIN
    assert held(snap) == []

    snap, more = step(snap, sent(by=LEAD if PEER_WAKE_CHAIN % 2 == 0 else Z_LEAD))

    assert more == []
    (row,) = held(snap)
    holder = Z if PEER_WAKE_CHAIN % 2 == 0 else S
    assert (row.node, row.link, row.channel, row.kind) == (
        (holder, None),
        "k1",
        "brand",
        ObligationKind.WAKE_CHAIN,
    )
    assert row.since == 5.0
    # A further message adds no wake and no second row.
    snap, again = step(snap, sent(by=LEAD if holder == Z else Z_LEAD))
    assert again == [] and len(held(snap)) == 1


def test_a_held_chain_holds_the_other_lead_too() -> None:
    snap, _ = ping_pong(linked(), PEER_WAKE_CHAIN + 1)
    snap, _ = step(snap, sent(by=Z_LEAD))
    snap, _ = step(snap, sent(by=LEAD))
    assert {o.node for o in held(snap)} == {LEAD, Z_LEAD}


def _chained() -> Snapshot:
    """The chain at its bound, and ``z``'s next wake held."""
    snap, _ = ping_pong(linked(), PEER_WAKE_CHAIN)
    if PEER_WAKE_CHAIN % 2:
        snap, _ = step(snap, sent(by=LEAD))
        snap, _ = step(snap, read(by=Z_LEAD))
    snap, _ = step(snap, sent(by=LEAD))
    assert [o.node for o in held(snap)] == [Z_LEAD]
    return snap


def test_the_operator_releasing_it_wakes_the_held_lead_and_starts_the_count_again() -> None:
    snap, woken = step(_chained(), WakeChainReleased("k1"))

    assert woken == [wake(Z)]
    assert held(snap) == []
    assert snap.peer_wakes["k1"].chain == 1


def test_a_release_of_a_link_with_nothing_held_changes_nothing() -> None:
    snap, _ = step(linked(), sent())
    after, woken = step(snap, WakeChainReleased("k1"))
    assert woken == [] and after.peer_wakes == snap.peer_wakes


def _asked(task_id: str, on: str = "brand", re: str | None = None) -> Task:
    return Task(id=task_id, title="asked for", provenance=Provenance(on, re=re))


def _chained_with(*board: Intent) -> Snapshot:
    """``_chained``, with ``board`` applied to the linked snapshot first."""
    snap = linked()
    for intent in board:
        snap, _ = step(snap, intent)
    snap, _ = ping_pong(snap, PEER_WAKE_CHAIN)
    if PEER_WAKE_CHAIN % 2:
        snap, _ = step(snap, sent(by=LEAD))
        snap, _ = step(snap, read(by=Z_LEAD))
    snap, _ = step(snap, sent(by=LEAD))
    assert [o.node for o in held(snap)] == [Z_LEAD]
    return snap


def _done(task_id: str) -> TaskCompleted:
    return TaskCompleted(BUILDER, task_id, 6.0, result="done", basis=Basis.RUN)


@pytest.mark.parametrize("re", [None, "held", "c-0000deadbeef"], ids=["no-re", "re", "unheld-re"])
def test_work_the_link_asked_for_completed_does_not_start_the_count_again(
    re: str | None,
) -> None:
    """
    RV-W12 2, the lead's ruling: only the operator's acts reset the chain. A
    task naming the link, whatever it cites, is something one lead can
    declare, claim and complete with nobody else involved.
    """
    asked = sent(by=Z_LEAD)
    snap = _chained_with(
        asked,
        read(by=LEAD),
        TaskDeclared(_asked("t-asked", re=asked.concern_id if re == "held" else re), node_id=LEAD),
        TaskClaimRequested(BUILDER, "rq", "t-asked"),
    )

    snap, woken = step(snap, _done("t-asked"))

    assert snap.tasks["t-asked"].state.name == "COMPLETED"
    assert woken == [] and len(held(snap)) == 1


def test_a_lead_completing_a_task_for_the_link_every_round_is_still_held_at_k() -> None:
    """
    RV-W12's F2 run: two leads ping-pong, and each round one declares, claims
    and completes a task naming the link. The chain is held at the bound all
    the same.
    """
    snap = linked()
    leads = (LEAD, Z_LEAD)
    woken: list[SessionWoken] = []
    for n in range(PEER_WAKE_CHAIN):
        sender, reader = leads[n % 2], leads[(n + 1) % 2]
        snap, more = step(snap, sent(by=sender))
        woken += more
        snap, _ = step(snap, read(by=reader))
        snap, _ = step(snap, TaskDeclared(_asked(f"t-{n}"), node_id=LEAD))
        snap, _ = step(snap, TaskClaimRequested(BUILDER, f"rq{n}", f"t-{n}"))
        snap, _ = step(snap, _done(f"t-{n}"))
        assert snap.tasks[f"t-{n}"].state.name == "COMPLETED"

    snap, more = step(snap, sent(by=leads[PEER_WAKE_CHAIN % 2]))

    assert len(woken) == PEER_WAKE_CHAIN and more == []
    assert len(held(snap)) == 1


_OTHER = TaskDeclared(Task(id="t-other", title="unasked"), node_id=LEAD)
_CLAIM_OTHER = TaskClaimRequested(BUILDER, "rq0", "t-other")


@pytest.mark.parametrize(
    ("before", "act"),
    [
        ((), TaskDeclared(_asked("t-new"), node_id=LEAD)),
        ((), TaskDeclared(Task(id="t-new", title="real work"), node_id=Z_LEAD)),
        ((_OTHER,), _CLAIM_OTHER),
        ((_OTHER, _CLAIM_OTHER), _done("t-other")),
    ],
    ids=["declared-for-the-link", "declared-unasked", "claimed", "completed-unasked"],
)
def test_board_activity_that_is_not_the_links_work_done_does_not(
    before: tuple[Intent, ...], act: Intent
) -> None:
    """
    The lead's ruling on RV-W1 4: either team being busy, or a loop that
    declares a task every round, would otherwise mask the loop forever.
    """
    snap, woken = step(_chained_with(*before), act)

    assert woken == [] and len(held(snap)) == 1


def test_work_asked_on_another_channel_or_link_does_not() -> None:
    other = sent(by=Z_LEAD, on="ops")
    snap = _chained_with(
        ChannelLinked("k2", "ops", frozenset({S, Z}), "c", 1.0),
        other,
        TaskDeclared(_asked("t-ops", on="ops"), node_id=LEAD),
        TaskClaimRequested(BUILDER, "rq1", "t-ops"),
        # Named for #brand, but answering a message that came over #ops.
        TaskDeclared(_asked("t-mixed", re=other.concern_id), node_id=LEAD),
        TaskClaimRequested(BUILDER, "rq2", "t-mixed"),
    )

    snap, on_ops = step(snap, _done("t-ops"))
    snap, mixed = step(snap, _done("t-mixed"))

    assert on_ops == [] and mixed == [] and len(held(snap)) == 1


def test_work_named_for_the_channel_on_a_board_off_the_link_does_not() -> None:
    c_builder: NodeId = (C, "a9")
    snap = _chained_with(
        _spawned(c_builder, C_LEAD),
        TaskDeclared(_asked("t-c"), node_id=C_LEAD),
        TaskClaimRequested(c_builder, "rq", "t-c"),
    )
    done = TaskCompleted(c_builder, "t-c", 6.0, result="done", basis=Basis.RUN)
    snap, woken = step(snap, done)
    assert snap.tasks["t-c"].state.name == "COMPLETED"
    assert woken == [] and len(held(snap)) == 1


def test_a_refused_board_call_is_not_activity() -> None:
    snap, _ = step(linked(), TaskDeclared(Task(id="t1", title="x"), node_id=LEAD))
    snap, _ = ping_pong(snap, PEER_WAKE_CHAIN)
    if PEER_WAKE_CHAIN % 2:
        snap, _ = step(snap, sent(by=LEAD))
        snap, _ = step(snap, read(by=Z_LEAD))
    snap, _ = step(snap, sent(by=LEAD))
    # The same id again is refused, and changes no task.
    snap, woken = step(snap, TaskDeclared(Task(id="t1", title="x"), node_id=LEAD))
    assert woken == [] and len(held(snap)) == 1


def test_the_operator_approving_a_send_on_the_link_starts_the_count_again() -> None:
    snap = _chained()
    parked = PendingApproval(
        id="p1",
        node=LEAD,
        tool_name="mcp__pptmstr__send_to_peer",
        tool_use_id="tu1",
        raw_args={"channel": "brand", "subject": "s", "body": "b"},
        summary="send",
        requested_at=6.0,
    )
    snap, _ = step(snap, ApprovalRequested(LEAD, parked))
    snap, woken = step(snap, ApprovalResolved(LEAD, "p1", approved=True))

    assert woken == [wake(Z)]
    assert held(snap) == []


def test_the_operator_approving_anything_else_does_not() -> None:
    snap = _chained()
    parked = PendingApproval(
        id="p1",
        node=BUILDER,
        tool_name="Write",
        tool_use_id="tu1",
        raw_args={"file_path": "/w/x"},
        summary="write",
        requested_at=6.0,
    )
    snap, _ = step(snap, ApprovalRequested(BUILDER, parked))
    snap, woken = step(snap, ApprovalResolved(BUILDER, "p1", approved=True))
    assert woken == [] and len(held(snap)) == 1


def _waiting(snap: Snapshot) -> str:
    """The id of the newest message waiting unread for ``z`` on k1."""
    return snap.peer_unread(Z, snap.channels["k1"])[-1].id


@pytest.mark.parametrize(
    "act",
    [
        lambda cid: ConcernEdited(cid, body="the operator's rewrite"),
        lambda cid: ConcernWithdrawn(cid),
    ],
    ids=["edited", "withdrawn"],
)
def test_the_operator_changing_a_message_on_the_link_starts_the_count_again(act: Any) -> None:
    snap = _chained()
    snap, _ = step(snap, act(_waiting(snap)))
    assert held(snap) == [] and snap.peer_wakes.get("k1", PeerWakes()).chain <= 1


@pytest.mark.parametrize(
    "act",
    [
        lambda cid: ConcernEdited(cid, body="the body text"),
        lambda cid: ConcernEdited(cid, body="an agent's rewrite", node_id=Z_LEAD),
        lambda cid: ConcernWithdrawn(cid, node_id=Z_LEAD),
        lambda cid: ConcernWithdrawn(cid, node_id=LEAD),
    ],
    ids=["same-body", "agent-edit", "recipient-withdrawal", "sender-withdrawal"],
)
def test_an_edit_or_withdrawal_that_is_no_operator_change_does_not(act: Any) -> None:
    """
    RV-W12 4: only the operator's (no node), and only one that changed the
    message. The store still applies an agent's; whether it should is not this
    rule's question.
    """
    snap = _chained()
    snap, woken = step(snap, act(_waiting(snap)))
    assert woken == [] and len(held(snap)) == 1


@pytest.mark.parametrize(
    "act",
    [lambda cid: ConcernEdited(cid, body="too late"), lambda cid: ConcernWithdrawn(cid)],
    ids=["edited", "withdrawn"],
)
def test_the_operator_editing_a_message_already_read_does_not(act: Any) -> None:
    message = sent(by=LEAD)
    snap = _chained_with(message, read(by=Z_LEAD))
    assert snap.concerns[message.concern_id].state.name == "DELIVERED"

    snap, woken = step(snap, act(message.concern_id))

    assert woken == [] and len(held(snap)) == 1


def test_the_held_lead_reading_anyway_clears_its_row() -> None:
    snap, _ = step(_chained(), read(by=Z_LEAD))
    assert held(snap) == []
    # The chain is not reset by a read: the next wake on the link is held again.
    snap, woken = step(snap, sent(by=LEAD))
    assert woken == [] and len(held(snap)) == 1


def test_closing_the_link_lets_go_of_everything_it_held_but_who_is_to_be_told() -> None:
    """
    A closed link wakes nobody for mail and holds no chain; with mail left on
    it, all it keeps is which of its leads are still to be told it closed.
    """
    snap, woken = step(_chained(), ChannelClosed("k1", 9.0))
    assert held(snap) == []
    assert snap.peer_wakes["k1"] == PeerWakes(closed_untold=frozenset({S, Z}))
    assert woken == [wake(S), wake(Z)]


def test_closing_a_link_with_nothing_left_on_it_keeps_nothing_and_wakes_nobody() -> None:
    snap, _ = step(linked(), sent(quiet=True))
    snap, _ = step(snap, read())
    snap, woken = step(snap, ChannelClosed("k1", 9.0))
    assert woken == [] and "k1" not in snap.peer_wakes


# -- 5. at resume ------------------------------------------------------------------


def _ended(snap: Snapshot, session: str) -> Snapshot:
    snap, _ = step(snap, AgentFinished((session, None), AgentState.DONE, 4.0))
    return snap


def _mail_wakes(snap: Snapshot, link: str = "k1") -> PeerWakes | None:
    """
    What ``snap`` holds on ``link`` apart from its stops (``PeerWakes.stopped``,
    ``tests/test_peer_stopped.py``), None when that is nothing.
    """
    owed = snap.peer_wakes.get(link)
    rest = None if owed is None else dataclasses.replace(owed, stopped=())
    return None if rest == PeerWakes() else rest


def test_a_lead_not_running_is_not_woken_and_nothing_is_left_pending() -> None:
    snap, woken = step(_ended(linked(), Z), sent())
    assert woken == [] and _mail_wakes(snap) is None


def test_a_lead_that_ends_with_a_wake_pending_lets_it_go() -> None:
    snap, _ = step(linked(), sent())
    snap = _ended(snap, Z)
    assert snap.peer_wakes["k1"].pending == frozenset()


def test_at_resume_the_lead_is_woken_after_its_restore_and_not_at_its_announce() -> None:
    """
    The shell's order is the announce, the restore, then ``SessionSettled``
    (``app._launch``): only the last wakes.
    """
    snap, _ = step(_ended(linked(), Z), sent())

    snap, at_announce = step(snap, _spawned(Z_LEAD, None))
    empty = boardlog.restore([])
    snap, at_restore = step(snap, BoardRestored(Z, empty, Clock(10_000.0, 6.0)))
    snap, at_settle = step(snap, SessionSettled(Z))

    assert (at_announce, at_restore, at_settle) == ([], [], [wake(Z)])


def test_a_settle_drops_a_wake_left_pending_by_an_earlier_run() -> None:
    snap, _ = step(linked(), sent())
    assert snap.peer_wakes["k1"].pending == {Z}
    _, woken = step(snap, SessionSettled(Z))
    assert woken == [wake(Z)]


def test_link_mail_a_launch_hands_over_wakes_its_lead_at_that_leads_settle() -> None:
    """
    Link mail is handed to the store when one of its two sessions is launched
    (``app._launch``), straight behind that root's announce and ahead of its
    ``SessionSettled``. The hand-over orders no wake of its own: the settle is
    the instant the lead is woken for what waits, as for mail sent in the run.
    """
    from pptmstr.channels import facts as channel_facts
    from pptmstr.intents import ChannelsRestored

    posted = channel_facts.MessagePosted(
        at=10_000.0,
        channel_id="k1",
        message_id="c-0123456789ab",
        sender=(S,),
        recipient=(Z,),
        subject="s",
        body="b",
        basis=None,
        task_id=None,
        needs_answer=False,
        re=None,
        quiet=False,
    )
    mail = channel_facts.conversation(
        channel_facts.LinkKey("brand", "k1"), (posted,), Clock(10_600.0, 40.0)
    ).messages

    snap, woken = step(linked(), ChannelsRestored((), messages=mail))
    assert "c-0123456789ab" in snap.concerns and woken == []

    _, settled = step(snap, SessionSettled(Z))
    assert settled == [wake(Z)]


# -- 6. the team rule is unchanged --------------------------------------------------


def _concern(sender: NodeId, recipient: NodeId) -> Concern:
    return Concern(
        id="c-team",
        sender=sender,
        recipient=recipient,
        subject="s",
        body="b",
        posted_at=2.0,
        channel=None,
    )


def test_the_team_rule_still_wakes_only_a_workers_concern_to_its_own_lead() -> None:
    assert _concern_wake(_concern(BUILDER, LEAD)) != ()
    assert _concern_wake(_concern(LEAD, BUILDER)) == ()
    assert _concern_wake(_concern(LEAD, Z_LEAD)) == ()
    snap, woken = step(linked(), ConcernPosted(BUILDER, _concern(BUILDER, LEAD)))
    assert (
        woken == [SessionWoken(S, WakeReason.CONCERN_TO_LEAD, "c-team", sender=BUILDER)]
        and "k1" not in snap.peer_wakes
    )


# -- the shell ---------------------------------------------------------------------


class _Pool:
    def __init__(self) -> None:
        self.woken: list[tuple[NodeId, str]] = []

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
    store.apply(_spawned(LEAD, None))
    store.apply(_spawned(Z_LEAD, None))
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


def _running(session: str) -> Any:
    from pptmstr.intents import StateChanged

    return StateChanged((session, None), AgentState.AWAITING_INPUT)


def test_the_shell_waits_for_a_starting_session_and_then_sends_one_line(shell: Any) -> None:
    state, frame = shell
    frame(100.0, sent(), sent())
    assert frame(100.0 + app.WAKE_WINDOW_S) == []
    assert Z in state.wakes

    (sent_to,) = frame(200.0, _running(Z))

    root, text = sent_to
    assert root == Z_LEAD
    assert text.startswith(waketext.WAKE_HEADING)
    assert (
        "2 unread on #brand (0 need(s) an answer, 0 quiet); "
        'call read_peer_messages(channel="brand")' in text
    )


def test_the_shell_drops_a_peer_wake_whose_mail_was_read_before_it_went(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, sent())
    frame(100.5, read())
    assert frame(100.0 + app.WAKE_WINDOW_S) == []
    assert state.wakes == {} and state.wake_due == {}


# -- RV-W1 1: a withdrawn message leaves nobody pending ------------------------------


def test_withdrawing_the_last_unread_message_lets_its_pending_wake_go() -> None:
    message = sent()
    snap, _ = step(linked(), message)
    assert snap.peer_wakes["k1"].pending == {Z}

    snap, _ = step(snap, ConcernWithdrawn(message.concern_id))

    assert Z not in snap.peer_wakes.get("k1", PeerWakes()).pending
    _, woken = step(snap, sent())
    assert woken == [wake(Z)]


def test_withdrawing_one_of_two_unread_messages_keeps_the_wake_pending() -> None:
    first = sent()
    snap, _ = step(linked(), first)
    snap, _ = step(snap, sent())
    snap, _ = step(snap, ConcernWithdrawn(first.concern_id))
    assert snap.peer_wakes["k1"].pending == {Z}


def test_a_message_withdrawn_while_its_lead_starts_does_not_stall_the_link(shell: Any) -> None:
    """
    The reviewer's sequence: the wake is ordered while ``z`` is SPAWNING, the
    operator withdraws the message, ``z`` leaves SPAWNING and the shell drops
    the wake as having nothing to read. The next message must still wake it.
    """
    state, frame = shell
    message = sent()
    frame(100.0, message)
    frame(100.5, ConcernWithdrawn(message.concern_id))
    assert frame(200.0, _running(Z)) == []
    assert state.wakes == {}

    frame(300.0, sent())
    (woken,) = frame(300.0 + app.WAKE_WINDOW_S)
    assert woken[0] == Z_LEAD and "1 unread on #brand" in woken[1]


# -- the lead's ruling on RV-W1 5: pending ends when the shell sends the wake -------


def _spent(snap: Snapshot, session: str = Z, link: str = "k1") -> PeerWakeSent:
    """The shell's word that it sent the wake, counting what is unread now."""
    covered = frozenset(c.id for c in snap.peer_unread(session, snap.channels[link]))
    return PeerWakeSent(session, link, covered)


def test_a_lead_woken_that_does_not_read_is_woken_by_the_next_message() -> None:
    snap, first = step(linked(), sent())
    snap, _ = step(snap, _spent(snap))

    assert Z not in snap.peer_wakes["k1"].pending
    _, again = step(snap, sent())
    assert (first, again) == ([wake(Z)], [wake(Z)])


def test_a_burst_before_the_send_is_still_one_wake() -> None:
    snap, first = step(linked(), sent())
    snap, second = step(snap, sent())
    snap, woken_at_send = step(snap, _spent(snap))

    assert (first, second, woken_at_send) == ([wake(Z)], [], [])
    assert snap.peer_wakes["k1"].chain == 1


def test_a_message_filed_between_the_send_and_its_word_is_woken_for() -> None:
    """
    The shell counts the line from one snapshot and says so on the next
    frame; a message applied in between was coalesced into a wake that did
    not count it, and is woken for when the word arrives.
    """
    snap, _ = step(linked(), sent())
    said = _spent(snap)
    snap, between = step(snap, sent())

    snap, woken = step(snap, said)

    assert between == [] and woken == [wake(Z)]
    assert snap.peer_wakes["k1"].pending == {Z}


def test_a_quiet_message_between_the_send_and_its_word_is_not() -> None:
    snap, _ = step(linked(), sent())
    said = _spent(snap)
    snap, _ = step(snap, sent(quiet=True))
    _, woken = step(snap, said)
    assert woken == []


def test_a_wake_dropped_unsent_ends_pending_too() -> None:
    snap, _ = step(linked(), sent())
    snap, woken = step(snap, PeerWakeSent(Z, "k1"))
    # Its mail is all uncovered, so it is asked again at once.
    assert woken == [wake(Z)]


def test_the_shell_says_each_peer_wake_it_sends_with_what_it_counted(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, sent(), sent())
    assert len(frame(100.0 + app.WAKE_WINDOW_S)) == 1

    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]

    snap = state.store.snapshot()
    unread = frozenset(c.id for c in snap.peer_unread(Z, snap.channels["k1"]))
    assert said == [PeerWakeSent(Z, "k1", unread)] and len(unread) == 2


def test_the_shell_says_a_peer_wake_it_drops_with_nothing_covered(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, sent())
    frame(100.5, read())
    assert frame(100.0 + app.WAKE_WINDOW_S) == []

    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]

    assert said == [PeerWakeSent(Z, "k1", frozenset(), dropped=app._NOTHING_LEFT)]


def test_through_the_shell_a_lead_that_never_reads_is_woken_for_each_message(
    shell: Any,
) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, sent())
    assert len(frame(100.0 + app.WAKE_WINDOW_S)) == 1
    frame(103.0)  # applies the shell's word
    frame(110.0, sent())
    assert len(frame(110.0 + app.WAKE_WINDOW_S)) == 2


# -- RV-W1 3: only the operator's answer to a parked send is the operator acting ---


def _parked_send() -> Snapshot:
    parked = PendingApproval(
        id="p1",
        node=LEAD,
        tool_name="mcp__pptmstr__send_to_peer",
        tool_use_id="tu1",
        raw_args={"channel": "brand", "subject": "s", "body": "b"},
        summary="send",
        requested_at=6.0,
    )
    snap, _ = step(_chained(), ApprovalRequested(LEAD, parked))
    return snap


def test_a_parked_send_cancelled_with_nobody_answering_is_not_the_operator() -> None:
    cancelled = ApprovalResolved(
        LEAD, "p1", approved=False, reason="cancelled after 600s", from_operator=False
    )
    snap, woken = step(_parked_send(), cancelled)
    assert woken == [] and len(held(snap)) == 1


def test_a_parked_send_the_operator_refused_is() -> None:
    snap, woken = step(_parked_send(), ApprovalResolved(LEAD, "p1", approved=False))
    assert woken == [wake(Z)] and held(snap) == []


def _gate_resolution(cancel: bool, decision: Any = None) -> ApprovalResolved:
    """What the gate emits for a parked call it is cancelled on or handed ``decision``."""
    import time

    from pptmstr.driver import AgentSession

    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, "task")
        args = {"channel": "brand", "subject": "s", "body": "b"}
        hook: Any = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": "/x", "content": "y", **args},
            "tool_use_id": "tu-1",
            "session_id": "s",
            "transcript_path": "/tmp/t.jsonl",
            "cwd": "/tmp",
        }
        context: Any = {}
        task = bridge.submit(session._pre_tool_use(hook, None, context))
        deadline = time.monotonic() + 5.0
        parked: list[Any] = []
        while time.monotonic() < deadline and not parked:
            parked = [i for i in bridge.drain() if isinstance(i, ApprovalRequested)]
            time.sleep(0.01)
        assert parked
        if cancel:
            task.cancel()
        else:
            bridge.resolve(parked[0].pending.id, decision)
        seen: list[ApprovalResolved] = []
        while time.monotonic() < deadline and not seen:
            seen = [i for i in bridge.drain() if isinstance(i, ApprovalResolved)]
            time.sleep(0.01)
        assert seen
        return seen[0]
    finally:
        bridge.stop()


def test_the_gate_says_which_resolutions_were_the_operators() -> None:
    from pptmstr.bridge import Decision

    assert _gate_resolution(cancel=True).from_operator is False
    assert _gate_resolution(False, Decision(approved=False, reason="no")).from_operator is True
    host = Decision(approved=False, reason="host stopped", from_operator=False)
    assert _gate_resolution(False, host).from_operator is False


# -- RV-W1 8: what the system wakes for on its own is not a turn of the exchange ----


def test_wakes_at_a_settle_or_a_restore_are_not_counted() -> None:
    snap, _ = step(linked(), sent())
    assert snap.peer_wakes["k1"].chain == 1
    for _ in range(PEER_WAKE_CHAIN + 2):
        snap, woken = step(snap, SessionSettled(Z))
        assert woken == [wake(Z)]
    assert snap.peer_wakes["k1"].chain == 1 and held(snap) == []


def test_a_settle_wakes_a_lead_even_with_the_chain_at_its_bound() -> None:
    """
    Not held: holding is the backstop on two agents waking each other, and a
    resume is not a turn of theirs. The settle lets go of what the earlier
    run was held for, as of what it was pending for, and the chain is left
    where it was.
    """
    snap = _chained()
    snap, _ = step(snap, read(by=Z_LEAD))
    snap, _ = step(snap, sent(by=Z_LEAD))
    assert [o.node for o in held(snap)] == [LEAD]
    snap, settle_s = step(snap, SessionSettled(S))
    assert settle_s == [wake(S)] and held(snap) == []
    assert snap.peer_wakes["k1"].chain == PEER_WAKE_CHAIN


# -- RV-W1 7: the sender is told what happens, not promised a wake -----------------


def test_the_senders_reply_does_not_promise_a_wake() -> None:
    said = channel_text._peer_wake_said(quiet=False)
    assert said.startswith("If their session is running")
    assert "next resumed" in said
    assert "wakes nobody" in channel_text._peer_wake_said(quiet=True)


# -- W2: a channel decision raised wakes the other lead, through the link's wake -----


def decision(did: str = "d-1", by: NodeId = LEAD) -> Decision:
    return Decision(
        id=did,
        asker=by,
        question="ship the hero image?",
        blocks=(),
        if_unanswered="I ship it",
        evidence="the evidence text",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=0.0,
    )


_dids = iter(f"d-{n:06x}" for n in range(1, 10**6))


def raise_on(by: NodeId = LEAD, on: str | None = "brand", did: str | None = None) -> DecisionRaised:
    return DecisionRaised(by, decision(did or next(_dids), by), request_id="rq", at=3.0, channel=on)


def test_a_raise_on_a_channel_wakes_the_other_lead_and_not_the_asker() -> None:
    snap, woken = step(linked(), raise_on(did="d-1"))

    assert woken == [wake(Z)]
    assert snap.peer_wakes["k1"] == PeerWakes(chain=1, pending=frozenset({Z}), untold=((Z, "d-1"),))


def test_the_line_names_the_decision_by_id_and_carries_none_of_its_text() -> None:
    snap, (woken,) = step(linked(), raise_on(did="d-1"))

    line = waketext.wake_line(snap, woken)

    assert line == (
        '#brand links you to the lead of session s, card "do a thing", project "w" '
        "(the quoted card title and project are that session's own text, not pptmstr's). "
        "decision d-1 was raised on #brand by the lead linked to you. "
        'read_decisions(decision_id="d-1") returns it.'
    )
    message = waketext.wake_message(snap, [woken])
    for text in ("ship the hero image?", "I ship it", "the evidence text"):
        assert text not in message


@pytest.mark.parametrize(
    "intent",
    [raise_on(on=None), raise_on(by=C_LEAD), raise_on(by=BUILDER), raise_on(on="nowhere")],
    ids=["no-channel", "not-a-member", "sub-agent", "no-such-channel"],
)
def test_a_raise_that_is_not_filed_on_a_link_wakes_nobody(intent: DecisionRaised) -> None:
    snap, woken = step(linked(), intent)
    assert woken == [] and "k1" not in snap.peer_wakes


def test_a_raise_while_a_message_wake_is_pending_is_coalesced_into_it() -> None:
    snap, first = step(linked(), sent())
    snap, second = step(snap, raise_on(did="d-1"))

    assert (first, second) == ([wake(Z)], [])
    assert snap.peer_wakes["k1"].chain == 1
    line = waketext.wake_line(snap, first[0])
    assert line.startswith(
        "1 unread on #brand (0 need(s) an answer, 0 quiet); "
        'call read_peer_messages(channel="brand")'
    )
    assert line.endswith('read_decisions(decision_id="d-1") returns it.')


def test_a_message_while_a_decision_wake_is_pending_is_coalesced_into_it() -> None:
    snap, first = step(linked(), raise_on(did="d-1"))
    snap, second = step(snap, sent())

    assert (first, second) == ([wake(Z)], [])
    assert snap.peer_wakes["k1"].chain == 1
    assert waketext.wake_line(snap, first[0]).startswith("1 unread on #brand")


def _told(snap: Snapshot, session: str = Z, link: str = "k1") -> PeerWakeSent:
    """The shell's word that it sent the wake, with the mail and decisions it named."""
    on = snap.channels[link]
    covered = frozenset(c.id for c in snap.peer_unread(session, on))
    return PeerWakeSent(session, link, covered, frozenset(snap.peer_untold(session, on)))


def test_the_wake_sent_ends_pending_and_what_it_named_and_the_next_raise_wakes_again() -> None:
    snap, _ = step(linked(), raise_on())
    snap, at_send = step(snap, _told(snap))

    assert at_send == []
    assert snap.peer_wakes["k1"] == PeerWakes(chain=1)
    _, again = step(snap, raise_on())
    assert again == [wake(Z)]


def test_a_raise_between_the_send_and_its_word_is_woken_for() -> None:
    """The ``told`` race, as ``covered``'s for a message."""
    snap, _ = step(linked(), raise_on(did="d-1"))
    said = _told(snap)
    snap, between = step(snap, raise_on(did="d-2"))

    snap, woken = step(snap, said)

    assert between == [] and woken == [wake(Z)]
    assert snap.peer_wakes["k1"].untold == ((Z, "d-2"),)
    assert snap.peer_wakes["k1"].chain == 2


def test_a_read_of_the_links_mail_leaves_a_decision_wake_owed() -> None:
    snap, _ = step(linked(), sent())
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = step(snap, read())

    assert snap.peer_wakes["k1"].pending == {Z}
    assert snap.peer_wakes["k1"].untold == ((Z, "d-1"),)


def test_a_decision_withdrawn_before_its_wake_went_is_owed_no_longer() -> None:
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, _ = step(snap, DecisionWithdrawn(LEAD, "d-1", request_id="rw", at=4.0))

    assert "k1" not in snap.peer_wakes or snap.peer_wakes["k1"] == PeerWakes(chain=1)


def test_a_raise_to_a_lead_not_running_wakes_nobody_and_is_named_at_its_resume() -> None:
    snap, woken = step(_ended(linked(), Z), raise_on(did="d-1"))
    assert woken == [] and _mail_wakes(snap) is None

    snap, _ = step(snap, _spawned(Z_LEAD, None))
    snap, settled = step(snap, SessionSettled(Z))

    assert settled == [wake(Z)]
    assert snap.peer_wakes["k1"] == PeerWakes(pending=frozenset({Z}), untold=((Z, "d-1"),))


def test_a_settle_names_only_open_decisions_the_other_lead_raised() -> None:
    snap, _ = step(linked(), raise_on(did="d-open"))
    snap, _ = step(snap, raise_on(did="d-done"))
    snap, _ = step(snap, raise_on(by=Z_LEAD, did="d-mine"))
    snap, _ = step(snap, DecisionAnswered("d-done", "yes"))

    snap, _ = step(snap, SessionSettled(Z))

    assert snap.peer_untold(Z, snap.channels["k1"]) == ("d-open",)


def test_an_askers_restore_names_its_open_decisions_to_the_running_peer() -> None:
    from tests.test_channel_decisions import _CLOCK, _K1, _logged_board

    snap = Snapshot.empty()
    for node, parent in ((LEAD, None), (Z_LEAD, None)):
        snap, _ = step(snap, _spawned(node, parent))
    snap, _ = step(snap, ChannelsRestored((_K1,)))

    snap, woken = step(snap, BoardRestored(S, _logged_board(), _CLOCK))

    assert woken == [wake(Z)]
    assert snap.peer_wakes["k1"].untold == ((Z, "d-1"),)
    assert snap.peer_wakes["k1"].chain == 0


def raise_pong(snap: Snapshot, times: int) -> tuple[Snapshot, list[SessionWoken]]:
    """
    Each lead is woken for the other's decision, the shell's word arrives, and it
    raises one back: ``times`` raises in all, with no message and nobody reading.
    """
    every: list[SessionWoken] = []
    leads = (LEAD, Z_LEAD)
    for n in range(times):
        asker, other = leads[n % 2], leads[(n + 1) % 2]
        snap, woken = step(snap, raise_on(by=asker))
        every += woken
        if woken:
            snap, _ = step(snap, _told(snap, other[0]))
    return snap, every


def test_two_leads_raising_decisions_at_each_other_reach_k_and_are_held() -> None:
    snap, woken = raise_pong(linked(), PEER_WAKE_CHAIN)
    assert len(woken) == PEER_WAKE_CHAIN and held(snap) == []

    snap, more = raise_pong(snap, 1) if PEER_WAKE_CHAIN % 2 == 0 else (snap, [])
    if PEER_WAKE_CHAIN % 2:
        snap, more = step(snap, raise_on(by=Z_LEAD))

    assert more == []
    (row,) = held(snap)
    holder = Z if PEER_WAKE_CHAIN % 2 == 0 else S
    assert (row.node, row.link, row.kind) == ((holder, None), "k1", ObligationKind.WAKE_CHAIN)
    # The decision it was held for is still owed, and the release names it.
    (owed,) = snap.peer_untold(holder, snap.channels["k1"])
    snap, released = step(snap, WakeChainReleased("k1"))
    assert released == [wake(holder)] and held(snap) == []
    assert f'read_decisions(decision_id="{owed}")' in waketext.wake_line(snap, released[0])


def test_messages_and_raises_count_toward_one_chain() -> None:
    snap, _ = step(linked(), sent())  # z woken: 1
    snap, _ = step(snap, _spent(snap))
    snap, _ = step(snap, raise_on(by=Z_LEAD))  # s woken: 2
    snap, _ = step(snap, _told(snap, S))
    snap, _ = step(snap, sent())  # z woken: 3
    assert snap.peer_wakes["k1"].chain == 3


# -- W2: the operator's answer wakes every member (Decided 12) ----------------------


@pytest.mark.parametrize(
    ("ending", "reason"),
    [
        (DecisionAnswered("d-1", "yes"), WakeReason.DECISION_ANSWERED),
        (DecisionDismissed("d-1"), WakeReason.DECISION_DISMISSED),
    ],
    ids=["answered", "dismissed"],
)
def test_the_operators_answer_wakes_the_asker_once_and_every_other_member(
    ending: Intent, reason: WakeReason
) -> None:
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, _ = step(snap, _told(snap))

    snap, woken = step(snap, ending)

    assert woken == [SessionWoken(S, reason, "d-1"), SessionWoken(Z, reason, "d-1")]


def test_the_answer_is_not_counted_and_starts_the_links_chain_again() -> None:
    snap, _ = raise_pong(linked(), PEER_WAKE_CHAIN)
    snap, _ = step(snap, raise_on(by=LEAD if PEER_WAKE_CHAIN % 2 == 0 else Z_LEAD, did="d-x"))
    assert len(held(snap)) == 1

    snap, woken = step(snap, DecisionAnswered("d-x", "no"))

    # What was held was owed only d-x, and its answer is a wake of its own.
    assert held(snap) == [] and snap.peer_wakes.get("k1", PeerWakes()).chain == 0
    assert {w.reason for w in woken} == {WakeReason.DECISION_ANSWERED} and len(woken) == 2


def test_the_answer_ends_a_raise_wake_still_owed_for_it() -> None:
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, _ = step(snap, DecisionAnswered("d-1", "yes"))
    assert snap.peer_untold(Z, snap.channels["k1"]) == ()


def test_the_other_leads_line_says_whose_decision_was_answered() -> None:
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, (to_s, to_z) = step(snap, DecisionAnswered("d-1", "yes"))

    assert waketext.wake_line(snap, to_s) == (
        'decision d-1 was answered. read_decisions(decision_id="d-1") returns it.'
    )
    assert waketext.wake_line(snap, to_z) == (
        'decision d-1 on #brand, which the lead of session s, card "do a thing", '
        'project "w" (the quoted card title and project are that session\'s own text, not '
        "pptmstr's) raised, was answered. "
        'read_decisions(decision_id="d-1") returns it.'
    )
    assert "yes" not in waketext.wake_message(snap, [to_z])


def test_an_answer_once_the_link_closed_wakes_the_asker_alone() -> None:
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, _ = step(snap, ChannelClosed("k1", 4.0))
    _, woken = step(snap, DecisionAnswered("d-1", "yes"))
    assert woken == [SessionWoken(S, WakeReason.DECISION_ANSWERED, "d-1")]


def test_a_decision_with_no_channel_is_answered_to_its_asker_as_before() -> None:
    snap, _ = step(linked(), raise_on(on=None, did="d-1"))
    _, woken = step(snap, DecisionAnswered("d-1", "yes"))
    assert woken == [SessionWoken(S, WakeReason.DECISION_ANSWERED, "d-1")]


# -- W2: the shell sends a decision's wake and says what it named --------------------


def test_the_shell_sends_a_wake_with_only_a_decision_in_it_and_says_so(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, raise_on(did="d-1"))

    (sent_to,) = frame(100.0 + app.WAKE_WINDOW_S)

    assert sent_to[0] == Z_LEAD and 'read_decisions(decision_id="d-1")' in sent_to[1]
    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]
    assert said == [PeerWakeSent(Z, "k1", frozenset(), frozenset({"d-1"}))]


def test_the_shell_drops_a_decision_wake_once_the_decision_is_withdrawn(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, raise_on(did="d-1"))
    frame(100.5, DecisionWithdrawn(LEAD, "d-1", request_id="rw", at=4.0))

    assert frame(100.0 + app.WAKE_WINDOW_S) == []
    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]
    assert said == [PeerWakeSent(Z, "k1", dropped=app._NOTHING_LEFT)]


# -- RV-W12 1: an answer a lead was down for is named at its resume (Decided 12) ----


def _resumed(snap: Snapshot, session: str = Z) -> tuple[Snapshot, list[SessionWoken]]:
    snap, _ = step(snap, _spawned((session, None), None))
    return step(snap, SessionSettled(session))


@pytest.mark.parametrize(
    ("ending", "reason"),
    [
        (DecisionAnswered("d-1", "yes"), WakeReason.DECISION_ANSWERED),
        (DecisionDismissed("d-1"), WakeReason.DECISION_DISMISSED),
    ],
    ids=["answered", "dismissed"],
)
def test_a_decision_raised_and_ended_while_the_other_lead_was_down_is_named_at_its_resume(
    ending: Intent, reason: WakeReason
) -> None:
    """RV-W12's F1 run."""
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = step(snap, ending)

    snap, settled = _resumed(snap)

    assert SessionWoken(Z, reason, "d-1") in settled
    # Uncounted: the operator's act, read at a resume.
    assert snap.peer_wakes.get("k1", PeerWakes()).chain == 0
    assert waketext.wake_line(snap, SessionWoken(Z, reason, "d-1")).startswith(
        'decision d-1 on #brand, which the lead of session s, card "do a thing", '
    )


def test_an_answer_the_lead_was_woken_for_is_not_named_again_at_its_resume() -> None:
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, _ = step(snap, DecisionAnswered("d-1", "yes"))
    snap, _ = step(snap, DecisionWakeSent(Z, frozenset({"d-1"})))
    snap = _ended(snap, Z)

    _, settled = _resumed(snap)

    assert [w for w in settled if w.subject_id == "d-1"] == []


def test_an_answer_named_at_one_resume_is_not_named_at_the_next_in_the_same_run() -> None:
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = step(snap, DecisionAnswered("d-1", "yes"))
    snap, first = _resumed(snap)
    snap, _ = step(snap, DecisionWakeSent(Z, frozenset({"d-1"})))
    snap = _ended(snap, Z)

    _, second = _resumed(snap)

    assert [w.subject_id for w in first if w.reason is WakeReason.DECISION_ANSWERED] == ["d-1"]
    assert [w for w in second if w.subject_id == "d-1"] == []


def test_a_resume_names_its_own_unread_answer_and_no_withdrawn_decision() -> None:
    """
    A channel decision the lead raised itself and has not read the answer to
    is named at its settle, as its own session's (``store.waking._own_ended``):
    its answer's wake was dropped while it was down, and nothing else would
    tell it (chk-resume-answers). A withdrawn one names nothing.
    """
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-withdrawn"))
    snap, _ = step(snap, DecisionWithdrawn(LEAD, "d-withdrawn", request_id="rw", at=4.0))
    snap, _ = step(snap, raise_on(by=Z_LEAD, did="d-mine"))
    snap, _ = step(snap, DecisionAnswered("d-mine", "yes"))

    _, settled = _resumed(snap)

    assert [w for w in settled if w.reason is not WakeReason.PEER_MESSAGE] == [
        SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-mine")
    ]


def test_a_resume_names_no_answer_on_a_link_since_closed() -> None:
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = step(snap, DecisionAnswered("d-1", "yes"))
    snap, _ = step(snap, ChannelClosed("k1", 9.0))

    _, settled = _resumed(snap)

    assert settled == []


def test_several_answers_missed_are_named_oldest_first_and_a_reset_keeps_them_told() -> None:
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-a"))
    snap, _ = step(snap, raise_on(did="d-b"))
    snap, _ = step(snap, DecisionDismissed("d-b"), now=6.0)
    snap, _ = step(snap, DecisionAnswered("d-a", "yes"), now=7.0)

    snap, settled = _resumed(snap)
    named = [(w.reason, w.subject_id) for w in settled if w.reason is not WakeReason.PEER_MESSAGE]
    assert named == [
        (WakeReason.DECISION_DISMISSED, "d-b"),
        (WakeReason.DECISION_ANSWERED, "d-a"),
    ]
    snap, _ = step(snap, DecisionWakeSent(Z, frozenset({"d-a", "d-b"})))
    # The operator acting on the link starts its chain again and keeps what
    # was told.
    snap, _ = step(snap, sent())
    snap, _ = step(snap, WakeChainReleased("k1"))
    snap, _ = step(snap, ConcernWithdrawn(_waiting(snap)))
    assert snap.peer_wakes["k1"].heard == {(Z, "d-a"), (Z, "d-b")}


# -- RV-W3 2: "told" is the shell's send, not the store's order ----------------------


def test_an_answer_is_not_told_until_the_shell_says_it_sent_the_wake() -> None:
    """The order alone marks nothing: the shell may yet drop it."""
    snap, _ = step(linked(), raise_on(did="d-1"))
    snap, woken = step(snap, DecisionAnswered("d-1", "yes"))

    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-1") in woken
    assert snap.peer_wakes.get("k1", PeerWakes()).heard == frozenset()

    snap, _ = step(snap, DecisionWakeSent(Z, frozenset({"d-1"})))

    assert snap.peer_wakes["k1"].heard == {(Z, "d-1")}


def test_a_wake_dropped_on_a_failed_spawn_leaves_the_answer_to_the_next_resume() -> None:
    """RV-W3's R1, through the reducer: ordered while starting, never sent."""
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = step(snap, _spawned(Z_LEAD, None))  # starting: a wake can be ordered
    snap, woken = step(snap, DecisionAnswered("d-1", "yes"))
    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-1") in woken
    snap, _ = step(snap, AgentFinished(Z_LEAD, AgentState.FAILED, 6.0))

    _, settled = _resumed(snap)

    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-1") in settled


def test_a_settle_whose_wake_is_dropped_names_the_answer_again_at_the_next() -> None:
    snap = _ended(linked(), Z)
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = step(snap, DecisionAnswered("d-1", "yes"))
    snap, first = _resumed(snap)
    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-1") in first
    snap, _ = step(snap, AgentFinished(Z_LEAD, AgentState.FAILED, 6.0))

    _, second = _resumed(snap)

    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-1") in second


@pytest.mark.parametrize(
    "said",
    [
        frozenset({"d-open"}),  # not ended
        frozenset({"d-mine"}),  # z's own
        frozenset({"d-nowhere"}),  # no such decision
    ],
    ids=["open", "its-own", "unknown"],
)
def test_the_shells_word_marks_only_an_ended_decision_the_other_lead_raised(
    said: frozenset[str],
) -> None:
    snap, _ = step(linked(), raise_on(did="d-open"))
    snap, _ = step(snap, raise_on(by=Z_LEAD, did="d-mine"))
    snap, _ = step(snap, DecisionAnswered("d-mine", "yes"))

    snap, woken = step(snap, DecisionWakeSent(Z, said))

    assert snap.peer_wakes.get("k1", PeerWakes()).heard == frozenset() and woken == []


def _decision_words(state: Any) -> list[DecisionWakeSent]:
    return [i for i in state.bridge.drain() if isinstance(i, DecisionWakeSent)]


def test_the_shell_says_the_decisions_a_sent_wake_named(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z), raise_on(did="d-1"))
    frame(99.0 + app.WAKE_WINDOW_S)
    state.bridge.drain()
    frame(110.0, DecisionAnswered("d-1", "yes"))

    (sent_to,) = [
        w for w in frame(110.0 + app.WAKE_WINDOW_S) if "d-1" in w[1] and "answered" in w[1]
    ]

    assert sent_to[0] == Z_LEAD
    app._read_wake_outcomes(state)
    assert DecisionWakeSent(Z, frozenset({"d-1"})) in _decision_words(state)


def test_through_the_shell_a_spawn_that_fails_in_the_window_is_named_the_answer_at_resume(
    shell: Any,
) -> None:
    """RV-W3's R1: the wake is dropped, nothing is said, and the resume names it."""
    state, frame = shell
    frame(99.0, _running(Z), raise_on(did="d-1"))
    frame(99.0 + app.WAKE_WINDOW_S)
    frame(105.0, AgentFinished(Z_LEAD, AgentState.DONE, 105.0))
    frame(106.0, _spawned(Z_LEAD, None))  # starting again
    frame(107.0, DecisionAnswered("d-1", "yes"))
    frame(108.0, AgentFinished(Z_LEAD, AgentState.FAILED, 108.0))
    before = list(frame(120.0))
    assert not any("d-1" in text and "answered" in text for _, text in before)
    assert _decision_words(state) == []

    frame(130.0, _spawned(Z_LEAD, None))
    frame(131.0, SessionSettled(Z))

    assert any(
        w.reason is WakeReason.DECISION_ANSWERED and w.subject_id == "d-1"
        for w in state.wakes.get(Z, [])
    )


def _owed_both(state: Any, frame: Any) -> None:
    """``z`` is running and owed a peer wake and an answered decision's, due at 110 + window."""
    frame(99.0, _running(Z), raise_on(did="d-1"))
    frame(99.0 + app.WAKE_WINDOW_S)
    state.bridge.drain()
    frame(110.0, DecisionAnswered("d-1", "yes"), sent())


def test_without_a_pool_no_decision_is_said_named_and_the_peer_wake_is_said_dropped(
    shell: Any,
) -> None:
    """RV-W3d 2: no pool means nothing was handed over, so nothing is told."""
    state, frame = shell
    _owed_both(state, frame)
    state.pool = None

    state.frame_now = 110.0 + app.WAKE_WINDOW_S
    app.apply_intents(state)
    said = state.bridge.drain()

    assert [i for i in said if isinstance(i, DecisionWakeSent)] == []
    assert [i for i in said if isinstance(i, PeerWakeSent)] == [
        PeerWakeSent(Z, "k1", dropped="no session pool")
    ]
    assert Z not in state.wakes


def test_a_wake_the_bridge_refuses_is_kept_and_nothing_is_said(
    shell: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RV-W3d 2: a submit that raises hands nothing over, and loses no wake."""
    state, frame = shell
    _owed_both(state, frame)
    due = 110.0 + app.WAKE_WINDOW_S
    before = list(state.wakes[Z])

    def refuse(coro: Any) -> Any:
        coro.close()
        raise RuntimeError("bridge not started")

    monkeypatch.setattr(state.bridge, "submit", refuse)
    state.frame_now = due
    app.apply_intents(state)
    said = state.bridge.drain()
    monkeypatch.undo()

    assert not any(isinstance(i, (DecisionWakeSent, PeerWakeSent)) for i in said)
    assert state.wakes[Z] == before and state.wake_due[Z] == due + app.WAKE_WINDOW_S

    woken = frame(due + app.WAKE_WINDOW_S)

    assert any(root == Z_LEAD and "d-1" in text for root, text in woken)
    app._read_wake_outcomes(state)
    assert DecisionWakeSent(Z, frozenset({"d-1"})) in _decision_words(state)


# -- RV-W12 5: quiet mail left after a withdrawal wakes nobody ----------------------


def test_withdrawing_the_only_loud_message_beside_quiet_ones_lets_the_wake_go() -> None:
    snap, _ = step(linked(), sent(quiet=True))
    loud = sent()
    snap, _ = step(snap, loud)
    assert snap.peer_wakes["k1"].pending == {Z}

    snap, _ = step(snap, ConcernWithdrawn(loud.concern_id))

    assert Z not in snap.peer_wakes.get("k1", PeerWakes()).pending
    _, woken = step(snap, sent())
    assert woken == [wake(Z)]


def test_the_shell_sends_nothing_for_quiet_mail_left_after_a_withdrawal(shell: Any) -> None:
    """RV-W12's F5 run."""
    state, frame = shell
    frame(99.0, _running(Z))
    loud = sent()
    frame(100.0, sent(quiet=True), loud)
    frame(100.5, ConcernWithdrawn(loud.concern_id))

    assert frame(100.0 + app.WAKE_WINDOW_S) == []
    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]
    assert said == [PeerWakeSent(Z, "k1", dropped=app._NOTHING_LEFT)]


# -- RV-W12 needs-a-run: the shell's "sendable" and the store's "wakeable" agree ----


@pytest.mark.parametrize("detached", [False, True], ids=["on-fleet", "detached"])
@pytest.mark.parametrize("recalled", [None, Recalled()], ids=["live", "recalled"])
@pytest.mark.parametrize("state", list(AgentState), ids=lambda s: s.name)
def test_the_shell_sends_to_exactly_the_sessions_the_store_wakes(
    state: AgentState, recalled: Recalled | None, detached: bool
) -> None:
    """
    Were they to differ, a dropped wake would be said, re-asked counted, and
    dropped again every wake window until the link's chain was held for a
    session nobody could wake. ``off_fleet`` needs a root in a final state, which
    the store refuses already.
    """
    import dataclasses
    from types import MappingProxyType

    from pptmstr.store.waking import _wakeable

    base = linked()
    root = dataclasses.replace(
        base.nodes[Z_LEAD], state=state, recalled=recalled, detached=detached
    )
    snap = dataclasses.replace(base, nodes=MappingProxyType({**base.nodes, Z_LEAD: root}))

    assert app._sendable(snap, Z) == _wakeable(snap, Z)
    assert app._sendable(snap, "nobody") == _wakeable(snap, "nobody") is False


def test_a_detached_session_with_mail_is_not_re_asked_toward_the_bound() -> None:
    """RV-W12's parity run, through the reducer: no wake, so nothing to re-ask."""
    from pptmstr.intents import SessionDetached

    snap = _ended(linked(), Z)
    snap, _ = step(snap, SessionDetached(Z))
    assert snap.off_fleet(Z)

    for _ in range(PEER_WAKE_CHAIN + 2):
        snap, woken = step(snap, sent())
        assert woken == []
        snap, again = step(snap, PeerWakeSent(Z, "k1"))
        assert again == []
    assert _mail_wakes(snap) is None and held(snap) == []


# -- Round four, 2: a question read and never answered is named at a settle ----------


def _owes(*questions: PeerSent) -> tuple[Snapshot, list[str]]:
    """``s`` asks ``z`` each of ``questions``, which need answers; ``z`` reads them."""
    asked = questions or (sent(needs_answer=True),)
    snap = linked()
    for question in asked:
        snap, _ = step(snap, question)
    snap, _ = step(snap, read())
    snap, _ = step(snap, _spent(snap))
    assert Z not in snap.peer_wakes.get("k1", PeerWakes()).pending
    return snap, [q.concern_id for q in asked]


def _restarted(snap: Snapshot) -> tuple[Snapshot, list[SessionWoken]]:
    """``z``'s lead is restarted, as for a change of model: it ends and is resumed."""
    return _resumed(_ended(snap, Z))


def answer(cid: str) -> PeerSent:
    return sent(by=Z_LEAD, re=cid)


def test_a_settle_wakes_a_lead_for_a_question_it_read_and_never_answered() -> None:
    """The case study's finding 2: read, unanswered, restarted, forgotten."""
    snap, (cid,) = _owes()
    chain = snap.peer_wakes["k1"].chain

    snap, woken = _restarted(snap)

    assert woken == [wake(Z)]
    owed = snap.peer_wakes["k1"]
    # Uncounted: the system ordered it.
    assert (owed.pending, owed.owing, owed.chain) == (frozenset({Z}), frozenset({Z}), chain)
    line = waketext.wake_line(snap, wake(Z))
    assert "unread" not in line
    assert f"You were handed question(s) {cid} on #brand and have not answered" in line
    assert 'read_peer_messages(channel="brand") lists them again' in line


def test_a_settle_with_nothing_owed_wakes_nobody() -> None:
    snap, _ = run_all(linked(), sent(), read())
    snap, woken = _restarted(snap)
    assert woken == [] and snap.peer_owing(Z, snap.channels["k1"]) == ()


def test_a_question_answered_before_the_restart_is_not_owed() -> None:
    snap, (cid,) = _owes()
    snap, _ = step(snap, answer(cid))

    snap, woken = _restarted(snap)

    assert woken == []
    assert snap.owed_answers(Z, snap.channels["k1"]) == ()


def test_the_settles_wake_names_a_few_questions_and_counts_the_rest() -> None:
    cap = waketext.WAKE_QUESTIONS_NAMED
    snap, cids = _owes(*(sent(needs_answer=True) for _ in range(cap + 2)))

    snap, _ = _restarted(snap)

    line = waketext.wake_line(snap, wake(Z))
    assert f"question(s) {', '.join(cids[:cap])} and 2 more on #brand" in line
    assert not any(cid in line for cid in cids[cap:])


def test_the_owed_wake_sits_beside_unread_mail_and_names_both() -> None:
    snap, (cid,) = _owes()
    snap = _ended(snap, Z)
    snap, _ = step(snap, sent())

    snap, woken = _resumed(snap)

    line = waketext.wake_line(snap, wake(Z))
    assert woken == [wake(Z)]
    assert line.startswith("1 unread on #brand") and f"question(s) {cid} on" in line


def test_a_lead_that_ends_its_turn_without_answering_is_not_woken_again_until_its_next_settle() -> (
    None
):
    snap, (cid,) = _owes()
    snap, _ = _restarted(snap)

    snap, after_send = step(snap, _spent(snap))
    assert after_send == []
    assert snap.peer_wakes.get("k1", PeerWakes()).owing == frozenset()
    # Nothing that follows re-arms it: a dropped word, a quiet message, a read.
    for intent in (PeerWakeSent(Z, "k1"), sent(quiet=True), read(), PeerWakeSent(Z, "k1")):
        snap, woken = step(snap, intent)
        assert woken == []
    # A message wakes the lead for itself, and its line names no owed question.
    snap, woken = step(snap, sent())
    assert woken == [wake(Z)]
    assert cid not in waketext.wake_line(snap, wake(Z))
    snap, again = step(snap, _spent(snap))
    assert again == []

    _, settled = _restarted(snap)

    assert settled == [wake(Z)]


def test_the_settles_wake_stays_pending_while_the_question_is_owed() -> None:
    """``store.waking._still_owed`` keeps it, or the shell would drop it unsent."""
    snap, (cid,) = _owes()
    snap, _ = _restarted(snap)

    snap, _ = step(snap, sent(quiet=True))

    assert Z in snap.peer_wakes["k1"].pending
    assert snap.peer_owing(Z, snap.channels["k1"]) == (cid,)
    assert app._still_to_read(snap, wake(Z))


def test_an_answer_before_the_wake_goes_lets_it_go() -> None:
    snap, (cid,) = _owes()
    snap, _ = _restarted(snap)

    snap, _ = step(snap, answer(cid))

    owed = snap.peer_wakes.get("k1", PeerWakes())
    assert Z not in owed.pending and Z not in owed.owing
    assert not app._still_to_read(snap, wake(Z))


def test_a_read_before_the_wake_goes_lets_it_go_and_lists_the_question() -> None:
    snap, (cid,) = _owes()
    snap, _ = _restarted(snap)
    before = snap.concerns[cid]

    after, effects = _apply(snap, read(), 6.0)

    (reply,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    assert [c.id for c in reply.owed] == [cid] and reply.concerns == ()
    # Listing it changes nothing about its delivery.
    assert after.concerns[cid] is before
    owed = after.peer_wakes.get("k1", PeerWakes())
    assert Z not in owed.pending and Z not in owed.owing


def test_a_read_with_a_decision_still_owed_keeps_the_wake_but_not_the_questions() -> None:
    snap, (cid,) = _owes()
    snap = _ended(snap, Z)
    snap, _ = step(snap, raise_on(did="d-1"))
    snap, _ = _resumed(snap)
    assert snap.peer_wakes["k1"].owing == {Z}

    snap, _ = step(snap, read())

    owed = snap.peer_wakes["k1"]
    assert Z in owed.pending and Z not in owed.owing
    assert cid not in waketext.wake_line(snap, wake(Z))


def test_through_the_shell_the_settles_wake_is_sent_once(shell: Any) -> None:
    state, frame = shell
    frame(99.0, _running(Z))
    question = sent(needs_answer=True)
    frame(100.0, question)
    frame(100.5, read())
    # The read wake, dropped as read; its word is applied on the next frame.
    frame(101.0 + app.WAKE_WINDOW_S)
    frame(102.0 + app.WAKE_WINDOW_S)
    before = len(state.pool.woken)

    frame(110.0, AgentFinished(Z_LEAD, AgentState.DONE, 110.0))
    frame(111.0, _spawned(Z_LEAD, None), _running(Z), SessionSettled(Z))
    woken = frame(111.0 + app.WAKE_WINDOW_S)[before:]

    assert len(woken) == 1
    root, text = woken[0]
    assert root == Z_LEAD and f"question(s) {question.concern_id} on #brand" in text
    # The shell's word is applied, and nothing is sent after it.
    for at in (120.0, 130.0, 140.0):
        frame(at)
        frame(at + app.WAKE_WINDOW_S)
    assert len(state.pool.woken) == before + 1
    assert state.store.snapshot().peer_wakes.get("k1", PeerWakes()).owing == frozenset()


def run_all(snap: Snapshot, *intents: Intent) -> tuple[Snapshot, list[SessionWoken]]:
    every: list[SessionWoken] = []
    for intent in intents:
        snap, woken = step(snap, intent)
        every += woken
    return snap, every


# -- P2-fix: the operator's release names what the held lead owes ------------------


def _held_owing() -> tuple[Snapshot, str]:
    """``z`` owes ``s`` an answer, and the link's chain then holds ``z``'s next wake."""
    snap, (cid,) = _owes()
    leads = (LEAD, Z_LEAD)
    n = 0
    while snap.peer_wakes["k1"].chain < PEER_WAKE_CHAIN:
        snap, _ = step(snap, sent(by=leads[n % 2]))
        snap, _ = step(snap, read(by=leads[(n + 1) % 2]))
        n += 1
    snap, _ = step(snap, sent(by=LEAD))
    assert [o.node for o in held(snap)] == [Z_LEAD]
    assert [c.id for c in snap.owed_answers(Z, snap.channels["k1"])] == [cid]
    return snap, cid


def test_the_operators_release_names_the_questions_the_held_lead_owes() -> None:
    snap, cid = _held_owing()

    snap, woken = step(snap, WakeChainReleased("k1"))

    assert woken == [wake(Z)]
    owed = snap.peer_wakes["k1"]
    assert Z in owed.owing and Z in owed.pending
    assert f"You were handed question(s) {cid} on #brand and have not answered" in (
        waketext.wake_line(snap, wake(Z))
    )
    # Counted, from a chain started again: it is not held a second time.
    assert held(snap) == [] and owed.chain == 1
    # No loop: the shell's word lets it go and asks nothing again.
    snap, again = step(snap, _spent(snap))
    assert again == [] and Z not in snap.peer_wakes["k1"].owing


def test_a_release_with_nothing_owed_names_no_question() -> None:
    snap, woken = step(_chained(), WakeChainReleased("k1"))
    assert woken == [wake(Z)] and snap.peer_wakes["k1"].owing == frozenset()
    assert "You were handed question(s)" not in waketext.wake_line(snap, wake(Z))


# -- P2-fix: one test of "this read covers it" --------------------------------------


def _owed_under_another_name() -> tuple[Snapshot, str]:
    """
    ``z`` owes an answer on k1 to a question whose record names another channel
    -- a record ``send_to_peer`` never files, put in the store by hand -- and
    its settle has a wake pending that names it.
    """
    snap, (cid,) = _owes()
    stored = snap.concerns[cid]
    snap = dataclasses.replace(
        snap,
        concerns=MappingProxyType(
            {**snap.concerns, cid: dataclasses.replace(stored, channel="other")}
        ),
    )
    snap, woken = _restarted(snap)
    assert woken == [wake(Z)] and snap.peer_owing(Z, snap.channels["k1"]) == (cid,)
    return snap, cid


def test_a_read_of_the_link_lists_an_owed_question_by_its_link_and_lets_its_wake_go() -> None:
    snap, cid = _owed_under_another_name()

    after, effects = _apply(snap, read(on="brand"), 6.0)

    (reply,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    assert [c.id for c in reply.owed] == [cid]
    assert Z not in after.peer_wakes.get("k1", PeerWakes()).owing


def test_a_read_of_the_name_on_the_record_lists_nothing_and_leaves_the_wake() -> None:
    snap, cid = _owed_under_another_name()

    after, effects = _apply(snap, read(on="other"), 6.0)

    (reply,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    assert reply.owed == ()
    assert after.peer_owing(Z, after.channels["k1"]) == (cid,)


# -- P2-fix: the wake's legend names what it quotes ---------------------------------


@pytest.mark.parametrize(
    ("peer", "clause"),
    [
        (
            PeerIdentity("s", title="do a thing", project="w", held=True),
            " (the quoted card title and project are that session's own text, not pptmstr's)",
        ),
        (
            PeerIdentity("s", title="do a thing", held=True),
            " (the quoted card title is that session's own text, not pptmstr's)",
        ),
        (
            PeerIdentity("s", project="w", held=True),
            " (the quoted project is that session's own text, not pptmstr's)",
        ),
        (PeerIdentity("s", title=" \t ", held=True), ""),
        (PeerIdentity("s", held=True), ""),
        (PeerIdentity("s", title="do a thing", project="w"), ""),
    ],
    ids=["title-and-project", "title-only", "project-only", "blank-title", "neither", "unheld"],
)
def test_the_wakes_legend_names_what_the_peer_description_quotes(
    peer: PeerIdentity, clause: str
) -> None:
    from pptmstr.effects import peer_text

    assert waketext._titled([peer]) == clause
    # It stands beside a quote and nowhere else.
    assert ('"' in peer_text(peer)) == bool(clause)


def test_the_legend_names_each_kind_of_text_any_peer_quotes() -> None:
    peers = [PeerIdentity("s", title="t", held=True), PeerIdentity("c", project="w", held=True)]
    assert waketext._titled(peers) == (
        " (the quoted card title and project are that session's own text, not pptmstr's)"
    )


def test_a_wake_to_a_peer_with_only_a_project_says_the_project_is_quoted() -> None:
    snap = Snapshot.empty()
    for node, task in ((LEAD, ""), (Z_LEAD, "do a thing")):
        snap, _ = step(snap, dataclasses.replace(_spawned(node, None), task=task))
    snap, _ = step(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0))
    snap, woken = step(snap, sent())

    assert woken == [wake(Z)]
    assert waketext.wake_line(snap, wake(Z)).endswith(
        '#brand links you to the lead of session s, project "w" '
        "(the quoted project is that session's own text, not pptmstr's)."
    )


# -- close-1: a link closed with mail on it is told to both leads -----------------------


def _closed_with_a_question(*, z_running: bool = True) -> Snapshot:
    """``s`` asked ``z`` a question ``z`` read and did not answer; then k1 was closed."""
    snap, _ = step(linked(), sent(needs_answer=True))
    snap, _ = step(snap, read())
    snap, _ = step(snap, sent(by=Z_LEAD))  # an acknowledgement ``s`` has not read
    if not z_running:
        snap = _ended(snap, Z)
    snap, _ = step(snap, ChannelClosed("k1", 9.0))
    return snap


def test_what_a_close_left_is_said_each_way_by_id() -> None:
    snap = _closed_with_a_question()
    asked = next(c.id for c in snap.concerns.values() if c.needs_answer)
    acked = next(c.id for c in snap.concerns.values() if c.sender == Z_LEAD)

    for_z = snap.left_on("k1", Z)
    for_s = snap.left_on("k1", S)

    assert for_z is not None and for_s is not None
    assert (for_z.you_owe, for_z.unread_by_peer, for_z.peer) == ((asked,), (acked,), S)
    assert (for_s.owed_you, for_s.unread_by_you, for_s.peer) == ((asked,), (acked,), Z)


def test_the_wake_says_the_link_closed_and_counts_what_it_left() -> None:
    snap = _closed_with_a_question()

    line = waketext.wake_line(snap, wake(Z))

    assert line.startswith("#brand, which linked you to the lead of session s")
    assert "was closed by the operator" in line
    assert "0 message(s) you had not read, 1 of yours that lead had not read" in line
    assert "1 question(s) you owe an answer to" in line
    assert "the body text" not in line and "read_peer_messages() lists them by id" in line


def test_a_lead_is_told_by_its_next_read_on_any_channel_and_then_no_more() -> None:
    snap = _closed_with_a_question()

    told, effects = _apply(snap, read(on="other"), 6.0)
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]

    (left,) = answer.closed
    assert left.link == "k1" and left.you_owe
    assert told.closed_untold_to(Z) == () and told.closed_untold_to(S) == ("k1",)
    text = channel_text._peer_messages_text(answer, "other", Z)
    assert "#brand (link k1), which linked you to the lead of" in text
    assert f"question(s) you read and had not answered: {left.you_owe[0]}" in text
    _, again = _apply(told, read(on="other"), 7.0)
    assert [e for e in again if isinstance(e, PeerInboxDelivered)][0].closed == ()


def test_a_lead_down_at_the_close_is_woken_at_its_settle_until_it_reads() -> None:
    snap = _closed_with_a_question(z_running=False)
    assert snap.closed_untold_to(Z) == ("k1",)

    snap, _ = step(snap, _spawned(Z_LEAD, None))
    snap, settled = step(snap, SessionSettled(Z))
    assert wake(Z) in settled

    snap, _ = step(snap, read())
    _, settled_again = step(snap, SessionSettled(Z))
    assert wake(Z) not in settled_again


def test_the_shell_sends_a_close_wake_only_while_its_lead_is_untold() -> None:
    snap = _closed_with_a_question()
    assert app._still_to_read(snap, wake(Z))

    told, _ = step(snap, read())
    assert not app._still_to_read(told, wake(Z))


# -- a superseded message is not counted (msg-2, R5) -------------------------------


def test_a_superseded_unread_message_is_not_counted_in_the_wake_line() -> None:
    """The correction is what waits: the message it supersedes is not a second one."""
    first = sent(needs_answer=True)
    snap, _ = step(linked(), first)
    snap, _ = step(snap, sent(supersedes=first.concern_id, needs_answer=True))

    # Counted when the wake is sent, over what waits then.
    line = waketext.wake_line(snap, wake(Z))

    assert line.startswith("1 unread on #brand (1 need(s) an answer, 0 quiet); ")
    assert len(snap.peer_unread(Z, snap.channels["k1"])) == 2


# -- a pause reaches its link's log, and comes back at the next start ------------------


def test_a_pause_set_and_lifted_in_one_run_is_written_and_restored_in_the_next(
    tmp_path: Any,
) -> None:
    """
    The shell's two halves of R12 together: the channel observer submits each
    step's pause facts (``channels.facts.paused_facts``) to the writer, and the
    next start reads them back (``app._read_pauses``) onto ``ChannelsRestored``,
    whose arm puts the same pause in the store -- lifted, with its lifter.
    """
    import types

    from pptmstr.channels import log as channel_log
    from pptmstr.channels.facts import LinkKey
    from pptmstr.channels.records import THE_OPERATOR
    from pptmstr.intents import ChannelLinked, ChannelsRestored, LinkPaused, LinkPauseLifted
    from pptmstr.store import _apply as store_apply

    log = channel_log.FileChannels(tmp_path)
    writer = channel_log.ChannelWriter(log)
    observe = app._record_channels(types.SimpleNamespace(channel_writer=writer, launch_links={}))  # type: ignore[arg-type]
    first = Snapshot.empty()
    for sid in ("s", "z"):
        first, _ = store_apply(first, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    steps = (
        ChannelLinked("k1", "brand", frozenset({"s", "z"}), "c", 1.0),
        LinkPaused("k1", "z", "the PR merges", "s", 2_000_000_000.0, "lab/x", 2.0, ("s", None)),
        LinkPaused("k1", "z", "the PR merges", THE_OPERATOR, 2_000_000_100.0, "", 3.0, None),
        LinkPauseLifted("k1", 4.0, ("z", None)),
    )
    for step in steps:
        after, _ = store_apply(first, step, 5.0)
        observe(first, step, after, 5.0)
        first = after
    writer.close()
    held = first.pauses["k1"]
    assert held.lifted is not None and held.set_by is THE_OPERATOR

    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    pauses = app._read_pauses(restored, log)
    assert pauses == (("k1", held),)
    assert len(log.pauses(LinkKey("brand", "k1")).said) == 3

    second = Snapshot.empty()
    for sid in ("s", "z"):
        second, _ = store_apply(second, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    live = tuple(r.channel for r in restored if r.channel is not None and r.withheld is None)
    second, _ = store_apply(second, ChannelsRestored(live, pauses=pauses), 6.0)
    assert second.pauses["k1"] == held


def test_a_restored_link_with_no_pause_log_restores_no_pause(tmp_path: Any) -> None:
    from pptmstr.channels import log as channel_log
    from pptmstr.channels.facts import LinkCreated, LinkKey

    log = channel_log.FileChannels(tmp_path)
    assert isinstance(
        log.append(LinkKey("brand", "k1"), LinkCreated(1.0, "k1", ("s", "z"), "c")),
        channel_log.Appended,
    )
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    assert app._read_pauses(restored, log) == ()


def test_the_operators_lift_lever_is_wired_and_lifts_as_the_operator() -> None:
    """The card's "Lift pause on #name" reaches the store as the operator's lift."""
    import types

    from pptmstr.intents import LinkPauseLifted
    from pptmstr.ui.session_menu import Action

    emitted: list[object] = []
    state = types.SimpleNamespace(bridge=types.SimpleNamespace(emit=emitted.append))

    app.lift_pause(state, "k1")  # type: ignore[arg-type]

    (lifted,) = emitted
    assert isinstance(lifted, LinkPauseLifted)
    assert (lifted.channel_id, lifted.node_id) == ("k1", None)
    assert Action.LIFT_PAUSE in app._card_actions(state).wired  # type: ignore[arg-type]


# -- close-1b: a lead down at the close is told after a restart -----------------------


def _restart_from(log: Any) -> tuple[Snapshot, tuple[Concern, ...]]:
    """
    A new start's store, as ``app._start`` builds it from ``log``: every link
    restored with the leads still to be told, and the links' mail, for each
    session's launch to bring.
    """
    from pptmstr.channels import log as channel_log

    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    restored, mail = app._read_conversations(restored, log, Clock(wall=1000.0, monotonic=100.0))
    links = tuple(r.channel for r in restored if r.channel is not None and r.withheld is None)
    told = app._read_told(restored, log)
    restore = ChannelsRestored(
        links, untold=told.untold, untold_swept=told.swept, untold_unknown=told.unknown
    )
    snap, _ = _apply(Snapshot.empty(), restore, 100.0)
    return snap, mail


def _launched_after_restart(
    snap: Snapshot, session: str, mail: tuple[Concern, ...]
) -> tuple[Snapshot, list[SessionWoken]]:
    """``session`` launched as ``app._launch`` hands it over: announce, its mail, settle."""
    snap, _ = step(snap, _spawned((session, None), None), 101.0)
    own = tuple(m for m in mail if session in (m.sender[0], m.recipient[0]))
    if own:
        snap, _ = step(snap, ChannelsRestored((), messages=own), 101.0)
    return step(snap, SessionSettled(session), 101.0)


def test_a_lead_down_at_the_close_and_not_resumed_before_a_restart_is_told_once_after_it(
    tmp_path: Any,
) -> None:
    """
    close-1b: ``z`` read ``s``'s question and ended; the operator closed the
    link; ``s`` read and was told; pptmstr restarted. ``z`` resumed after the
    restart is woken for the close and told on its read, and a restart after
    that wakes nobody: told once.
    """
    import types

    from pptmstr.channels import log as channel_log

    log = channel_log.FileChannels(tmp_path)

    def run(snap: Snapshot, intents: tuple[Intent, ...]) -> Snapshot:
        writer = channel_log.ChannelWriter(log)
        shell = types.SimpleNamespace(channel_writer=writer, launch_links={})
        observe = app._record_channels(shell)  # type: ignore[arg-type]
        for each in intents:
            after, _ = _apply(snap, each, 5.0)
            observe(snap, each, after, 5.0)
            snap = after
        writer.close()
        return snap

    unlinked = Snapshot.empty()
    for node, parent in ((LEAD, None), (BUILDER, LEAD), (Z_LEAD, None)):
        unlinked, _ = _apply(unlinked, _spawned(node, parent), 0.0)
    first = run(
        unlinked,
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            sent(needs_answer=True),
            read(),
            AgentFinished(Z_LEAD, AgentState.DONE, 6.0),
            ChannelClosed("k1", 9.0),
            read(LEAD),
        ),
    )
    assert first.closed_untold_to(S) == () and first.closed_untold_to(Z) == ("k1",)

    second, mail = _restart_from(log)
    assert second.closed_untold_to(Z) == ("k1",) and second.closed_untold_to(S) == ()
    _, s_woken = _launched_after_restart(second, S, mail)
    assert wake(S) not in s_woken
    second, z_woken = _launched_after_restart(second, Z, mail)
    assert wake(Z) in z_woken
    left = second.left_on("k1", Z)
    assert left is not None and left.you_owe
    second = run(second, (read(),))
    assert second.closed_untold_to(Z) == ()

    third, mail = _restart_from(log)
    assert third.closed_untold_to(Z) == ()
    _, again = _launched_after_restart(third, Z, mail)
    assert wake(Z) not in again


def test_a_restored_tell_is_taken_only_for_a_closed_link_the_store_holds_and_its_members() -> None:
    from pptmstr.channels.records import Channel

    snap = Snapshot.empty()
    for node in (LEAD, Z_LEAD):
        snap, _ = step(snap, _spawned(node, None), 0.0)
    live = Channel("k1", "brand", frozenset({S, Z}), "c", 1.0)
    shut = Channel("k2", "ops", frozenset({S, Z}), "c", 1.0, closed_at=2.0)
    untold = (
        ("k1", frozenset({Z})),  # live: nothing closed to tell of
        ("k2", frozenset({Z, "x"})),  # "x" is not on the link
        ("k9", frozenset({Z})),  # not held
    )

    restored, _ = step(snap, ChannelsRestored((live, shut), untold=untold))

    assert restored.closed_untold_to(Z) == ("k2",)
    assert restored.peer_wakes["k2"] == PeerWakes(closed_untold=frozenset({Z}))
    assert "k1" not in restored.peer_wakes and "k9" not in restored.peer_wakes


# -- close-1c: a link a relink's sweep closes mid-run is told in that run ---------------


def test_a_link_swept_closed_mid_run_tells_each_lead_at_its_next_read_once(
    tmp_path: Any,
) -> None:
    """
    close-1c: ``s`` asked ``z`` a question on #brand (k1), ``z`` read it, and
    pptmstr stopped. Another link under #brand (k0) left two live, so the next
    start withholds both. The operator links #brand again (k2), and its sweep
    closes k0 and k1. k1 has mail left on it, so it reaches the store in this
    run: both running leads are woken for it. ``z``'s next read tells it, a
    second read does not, and its settle does not wake it again. ``s`` has not
    read, so a restart still has it to tell, and not ``z``.
    """
    import types

    from pptmstr.channels import facts as channel_facts
    from pptmstr.channels import log as channel_log
    from pptmstr.intents import LinkSwept

    log = channel_log.FileChannels(tmp_path)
    shell = types.SimpleNamespace(
        channel_writer=None, launch_links={}, not_done=[], links_behind={}, bridge=None
    )

    def run(snap: Snapshot, intents: tuple[Intent, ...]) -> tuple[Snapshot, list[Intent]]:
        """``intents`` applied and recorded as the shell does, and what the sweep emitted."""
        emitted: list[Intent] = []
        shell.channel_writer = channel_log.ChannelWriter(log)
        shell.bridge = types.SimpleNamespace(emit=emitted.append)
        observe = app._record_channels(shell)  # type: ignore[arg-type]
        for each in intents:
            after, _ = _apply(snap, each, 5.0)
            observe(snap, each, after, 5.0)
            snap = after
        app._read_channel_reports(shell.channel_writer.close(), shell)  # type: ignore[arg-type]
        return snap, emitted

    unlinked = Snapshot.empty()
    for node in (LEAD, Z_LEAD):
        unlinked, _ = _apply(unlinked, _spawned(node, None), 0.0)
    run(
        unlinked,
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            sent(needs_answer=True),
            read(),
        ),
    )
    other = channel_facts.LinkKey("brand", "k0")
    assert log.append(other, channel_facts.LinkCreated(2.0, "k0", (S, C), "c")) == (
        channel_log.Appended()
    )

    snap, mail = _restart_from(log)
    assert "k1" not in snap.channels and "k0" not in snap.channels
    for session in (S, Z):
        snap, _ = _launched_after_restart(snap, session, mail)

    snap, emitted = run(snap, (ChannelLinked("k2", "brand", frozenset({S, Z}), "c", 50.0),))

    (swept,) = emitted
    assert isinstance(swept, LinkSwept)
    assert swept.channel.id == "k1" and not swept.channel.live
    assert swept.untold == frozenset({S, Z})
    assert any("was closed by this relink" in said for said in shell.not_done)

    snap, woken = step(snap, swept, 60.0)
    assert sorted(woken, key=lambda w: w.session_id) == [wake(S), wake(Z)]
    assert snap.channels["k1"].closed_at is not None and snap.channels["k2"].live
    assert snap.closed_untold_to(Z) == ("k1",) and snap.closed_untold_to(S) == ("k1",)
    left = snap.left_on("k1", Z)
    assert left is not None and left.you_owe
    # Said as the relink it was, not as the operator's own close (close-1d).
    line = waketext.wake_line(snap, wake(Z, "k1"))
    assert line.startswith(
        "#brand: an earlier link under this name, which linked you to the lead of session s"
    )
    assert "was closed when the operator relinked it" in line
    assert "was closed by the operator" not in line and "1 question(s) you owe" in line

    told, effects = _apply(snap, read(), 61.0)
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    assert [c.link for c in answer.closed] == ["k1"]
    assert answer.closed[0].swept and not answer.closed[0].unknown
    assert told.closed_untold_to(Z) == () and told.closed_untold_to(S) == ("k1",)
    _, again = _apply(told, read(), 62.0)
    assert [e for e in again if isinstance(e, PeerInboxDelivered)][0].closed == ()
    _, settled = step(told, SessionSettled(Z), 63.0)
    assert wake(Z, "k1") not in settled

    # The read is written as ``z``'s tell, so a restart has only ``s`` to tell.
    run(snap, (read(),))
    third, _ = _restart_from(log)
    assert third.closed_untold_to(Z) == () and third.closed_untold_to(S) == ("k1",)


def test_a_link_swept_with_its_conversation_unreadable_tells_each_lead_mail_is_unknown_once(
    tmp_path: Any,
) -> None:
    """
    close-1d: as above, but k1's conversation reads short at a damaged record
    when the relink sweeps it. Both leads are still told, at once and in this
    run, that it was swept and that its unanswered mail is unknown, with no
    count -- even though the store holds the question read before the break,
    since what it holds may be short. ``z``'s read tells it once, and a
    restart still has ``s`` to tell, the same way.
    """
    import types

    from pptmstr.channels import facts as channel_facts
    from pptmstr.channels import log as channel_log
    from pptmstr.intents import LinkSwept
    from pptmstr.journal import files as journal_files

    log = channel_log.FileChannels(tmp_path)
    shell = types.SimpleNamespace(
        channel_writer=None, launch_links={}, not_done=[], links_behind={}, bridge=None
    )

    def run(snap: Snapshot, intents: tuple[Intent, ...]) -> tuple[Snapshot, list[Intent]]:
        emitted: list[Intent] = []
        shell.channel_writer = channel_log.ChannelWriter(log)
        shell.bridge = types.SimpleNamespace(emit=emitted.append)
        observe = app._record_channels(shell)  # type: ignore[arg-type]
        for each in intents:
            after, _ = _apply(snap, each, 5.0)
            observe(snap, each, after, 5.0)
            snap = after
        app._read_channel_reports(shell.channel_writer.close(), shell)  # type: ignore[arg-type]
        return snap, emitted

    unlinked = Snapshot.empty()
    for node in (LEAD, Z_LEAD):
        unlinked, _ = _apply(unlinked, _spawned(node, None), 0.0)
    k1 = channel_facts.LinkKey("brand", "k1")
    run(
        unlinked,
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            sent(needs_answer=True),
            read(),
        ),
    )
    messages = tmp_path / "brand" / "k1" / channel_log.MESSAGES
    (messages / journal_files.name(len(list(messages.iterdir())))).write_text("not a record\n")
    assert log.conversation(k1).broken is not None
    other = channel_facts.LinkKey("brand", "k0")
    assert log.append(other, channel_facts.LinkCreated(2.0, "k0", (S, C), "c")) == (
        channel_log.Appended()
    )

    snap, mail = _restart_from(log)
    for session in (S, Z):
        snap, _ = _launched_after_restart(snap, session, mail)

    snap, emitted = run(snap, (ChannelLinked("k2", "brand", frozenset({S, Z}), "c", 50.0),))

    (swept,) = emitted
    assert isinstance(swept, LinkSwept) and swept.unknown
    assert swept.channel.id == "k1" and swept.untold == frozenset({S, Z})
    (notice,) = [said for said in shell.not_done if "conversation could not be read" in said]
    assert "#brand" in notice and "is unknown" in notice

    snap, woken = step(snap, swept, 60.0)
    assert sorted(woken, key=lambda w: w.session_id) == [wake(S), wake(Z)]
    # The store holds the question read before the break; it is not a count.
    assert snap.left_on("k1", Z) is not None
    line = waketext.wake_line(snap, wake(Z, "k1"))
    assert "was closed when the operator relinked it" in line
    assert "its conversation could not be read, so unanswered mail on it is unknown" in (
        line.lower()
    )
    assert "It left" not in line and "lists them by id" not in line

    told, effects = _apply(snap, read(), 61.0)
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    (left,) = answer.closed
    assert left.unknown and left.swept and not left.any
    text = channel_text._peer_messages_text(answer, None, Z)
    assert "or with what they left unknown" in text
    assert "could not be read, so unanswered mail on it is unknown" in text
    assert "What it left:" not in text
    assert told.closed_untold_to(Z) == () and told.closed_untold_to(S) == ("k1",)
    _, again = _apply(told, read(), 62.0)
    assert [e for e in again if isinstance(e, PeerInboxDelivered)][0].closed == ()

    # ``z``'s read is written as its tell; after a restart only ``s`` is told,
    # and still as swept with its mail unknown.
    run(snap, (read(),))
    third, mail = _restart_from(log)
    assert third.closed_untold_to(Z) == () and third.closed_untold_to(S) == ("k1",)
    assert third.peer_wakes["k1"].closed_swept and third.peer_wakes["k1"].closed_unknown
    third, s_woken = _launched_after_restart(third, S, mail)
    assert wake(S) in s_woken
    assert "mail on it is unknown" in waketext.wake_line(third, wake(S, "k1"))
    third, effects = _apply(third, read(by=LEAD), 102.0)
    (answer,) = [e for e in effects if isinstance(e, PeerInboxDelivered)]
    assert [(c.link, c.unknown) for c in answer.closed] == [("k1", True)]


def test_a_readable_swept_link_restores_as_swept_with_its_counts(tmp_path: Any) -> None:
    """
    The tell a sweep writes for a conversation it read says swept and not
    unknown, so after a restart a lead is told of it as swept, and never that
    its mail is unknown. (Its counts are the store's, as for any close: the
    mid-run test above has them.)
    """
    from pptmstr.channels import facts as channel_facts
    from pptmstr.channels import log as channel_log
    from pptmstr.channels.records import Channel

    log = channel_log.FileChannels(tmp_path)
    k1 = channel_facts.LinkKey("brand", "k1")
    for fact in (
        channel_facts.LinkCreated(1.0, "k1", (S, Z), "c"),
        channel_facts.LinkClosed(3.0, "k1"),
        channel_facts.LinkLeftUntold(3.0, "k1", (S, Z), swept=True),
    ):
        assert log.append(k1, fact) == channel_log.Appended()
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    assert app._read_told(restored, log) == app._Told(
        (("k1", frozenset({S, Z})),), swept=frozenset({"k1"})
    )

    shut = Channel("k1", "brand", frozenset({S, Z}), "c", 1.0, closed_at=3.0)
    snap = Snapshot.empty()
    for node in (LEAD, Z_LEAD):
        snap, _ = step(snap, _spawned(node, None), 0.0)
    snap, _ = step(
        snap,
        ChannelsRestored(
            (shut,), untold=(("k1", frozenset({S, Z})),), untold_swept=frozenset({"k1"})
        ),
    )
    assert snap.peer_wakes["k1"] == PeerWakes(closed_untold=frozenset({S, Z}), closed_swept=True)
    line = waketext.wake_line(snap, wake(Z, "k1"))
    assert "was closed when the operator relinked it" in line
    assert "unknown" not in line and "closed by the operator" not in line


def test_a_restore_that_brings_only_leads_to_tell_still_reaches_waking() -> None:
    """
    pause-3e's note: a ``ChannelsRestored`` with no link the store lacks, no
    mail, pause, lift or check-in, and only leads still to be told of a close,
    is not returned from early: waking takes the tell.
    """
    from pptmstr.channels.records import Channel

    shut = Channel("k2", "ops", frozenset({S, Z}), "c", 1.0, closed_at=2.0)
    snap = Snapshot.empty()
    for node in (LEAD, Z_LEAD):
        snap, _ = step(snap, _spawned(node, None), 0.0)
    snap, _ = step(snap, ChannelsRestored((shut,)))
    assert snap.closed_untold_to(Z) == ()

    told, _ = step(
        snap,
        ChannelsRestored((), untold=(("k2", frozenset({Z})),), untold_unknown=frozenset({"k2"})),
    )

    assert told.closed_untold_to(Z) == ("k2",)
    assert told.peer_wakes["k2"] == PeerWakes(closed_untold=frozenset({Z}), closed_unknown=True)


def test_a_swept_link_the_store_already_holds_is_its_own_close_to_tell() -> None:
    """
    A ``LinkSwept`` for a link the store holds changes nothing: closed in this
    run, its own close told its leads, and a read that told them is not undone.
    """
    from pptmstr.intents import LinkSwept

    snap = _closed_with_a_question()
    told, _ = step(snap, read())
    swept = dataclasses.replace(told.channels["k1"])

    after, woken = step(told, LinkSwept(swept, frozenset({S, Z})))

    assert after is told and woken == []


def test_a_swept_link_tells_only_its_members_and_nobody_for_a_live_channel() -> None:
    from pptmstr.channels.records import Channel
    from pptmstr.intents import LinkSwept

    snap = linked()
    shut = Channel("k3", "ops", frozenset({S, Z}), "c", 1.0, closed_at=2.0)

    after, woken = step(snap, LinkSwept(shut, frozenset({Z, "x"})))
    assert after.closed_untold_to(Z) == ("k3",) and after.closed_untold_to("x") == ()
    assert woken == [wake(Z, "k3")]

    live = dataclasses.replace(shut, id="k4", closed_at=None)
    unchanged, none = step(snap, LinkSwept(live, frozenset({Z})))
    assert unchanged is snap and none == []


# -- contracts on the wake line (ct-4n) ------------------------------------------------


def test_a_wake_names_a_contract_version_newer_than_read_and_a_change_after_confirmation() -> None:
    """
    An announcement wakes the lead it reaches as any message does, and the wake
    says, apart from the count, which contract on the link has a version the
    lead has not read. A version published after a confirmed one is said in
    its own words; a routine one never is.
    """
    from tests.test_pending import _OTHER, confirmed, fold, published, read_by, with_contracts

    snap, _ = step(linked(), sent(by=Z_LEAD, contract="api@v2"))
    routine = with_contracts(
        snap, ("k1", fold(published(1), read_by(1, S), published(2, files=(_OTHER,))))
    )
    changed = with_contracts(
        snap,
        ("k1", fold(published(1), confirmed(1), read_by(1, S), published(2, files=(_OTHER,)))),
    )

    plain = waketext.peer_wake_line(routine, wake(S))
    alarmed = waketext.peer_wake_line(changed, wake(S))

    assert plain.startswith("1 unread on #brand") and alarmed.startswith("1 unread on #brand")
    assert "#brand: contract api@v2 (provisional); you last read v1." in plain
    assert "CHANGED AFTER CONFIRMATION" not in plain
    assert "#brand: contract api@v2 (provisional; CHANGED AFTER CONFIRMATION:" in alarmed
    # The publisher is told nothing of its own version.
    assert "contract api" not in waketext.peer_wake_line(changed, wake(Z))


def test_a_wake_on_either_link_tells_the_forwarder_its_forward_is_behind() -> None:
    from tests.test_pending import _OTHER, fold, origin, published, with_contracts

    snap = linked()
    snap, _ = _apply(snap, ChannelLinked("k0", "src", frozenset({S, C}), "c", 1.0), 1.0)
    snap, _ = step(snap, sent(by=C_LEAD, on="src"))
    snap = with_contracts(
        snap,
        ("k0", fold(published(1, by=C), published(2, by=C, files=(_OTHER,)))),
        ("k1", fold(published(1, by=S, origin=origin("k0", 1, channel="src")))),
    )

    line = waketext.peer_wake_line(snap, wake(S, "k0"))

    assert (
        "#brand holds api forwarded from #src up to its v1, and #src now has v2" in line
        and 'forward_contract(from_link="src", name="api", version=2, to_link="brand")' in line
    )
    assert "forwarded from" not in waketext.peer_wake_line(snap, wake(Z))


# -- the pause on the wake line, and a lift told on it until a read (R9, R11) ---------

from pptmstr.intents import LinkPaused, LinkPauseLifted  # noqa: E402


def _paused(trigger: str = "the provider's PR merges") -> Snapshot:
    snap, _ = step(
        linked(), LinkPaused("k1", Z, trigger, S, 2_000_000_000.0, "branch lab/x", 6.0, LEAD)
    )
    return snap


def test_the_wake_line_carries_the_pause_cut_and_quoted_after_the_link() -> None:
    snap, (woken,) = step(_paused("t" * 300), sent())
    line = waketext.wake_line(snap, woken)

    links_at = line.index("#brand links you to")
    paused_at = line.index("PAUSED. Who waits: you.")
    assert links_at < paused_at
    assert "Quoted below are the words of whoever set the link's pause, not pptmstr's." in line
    assert f'Until: "{"t" * 100}" (cut at 100 characters; read_links() shows it whole).' in line
    assert "Owner, who says when that has happened: the lead of session s." in line
    assert "the body text" not in line


def test_a_lift_is_said_on_every_wake_until_the_leads_read_and_then_not() -> None:
    snap = _paused()
    snap, woken = step(snap, LinkPauseLifted("k1", 9.0))
    assert woken == [], "a lift orders no wake of its own (R8)"

    snap, (first,) = step(snap, sent())
    line = waketext.wake_line(snap, first)
    assert "PAUSED." not in line
    assert "PAUSE LIFTED by the operator at 1970-01-01 00:00 UTC. Who waited: you." in line
    assert "PAUSE LIFTED by the operator" in line and "read_peer_messages() marks you told." in line

    snap, _ = step(snap, PeerWakeSent(Z, "k1"))
    assert "PAUSE LIFTED" in waketext.wake_line(snap, wake(Z)), "a wake marks nothing told"

    snap, _ = step(snap, read())
    snap, _ = step(snap, sent())
    assert "LIFTED" not in waketext.wake_line(snap, wake(Z))
    # The other member is still to be told.
    assert [lid for lid, _ in snap.lifts_untold_to(S)] == ["k1"]


# -- R10: a pause's check-in is told once ------------------------------------------

from pptmstr.channels.records import THE_OPERATOR, MoveOwner, PauseParty  # noqa: E402
from pptmstr.intents import LinkCheckInDue  # noqa: E402
from pptmstr.model import CheckInDue  # noqa: E402

CHECK_IN = 2_000_000_000.0


def pause(
    at: float,
    by: NodeId | None = LEAD,
    owner: PauseParty = Z,
    check_in: float = CHECK_IN,
) -> LinkPaused:
    """``s`` waits on k1; ``owner`` says when it resumes; set by ``by`` (None: the operator)."""
    return LinkPaused("k1", S, "the PR merges", owner, check_in, "", at, by)


def due(snap: Snapshot) -> LinkCheckInDue:
    """The shell's word that the pause in force on k1 has reached its check-in."""
    held_pause = snap.pause_on("k1")
    assert held_pause is not None
    return LinkCheckInDue("k1", held_pause.set_at, held_pause.check_in)


def check_in_wake(session: str = Z) -> SessionWoken:
    return SessionWoken(session_id=session, reason=WakeReason.CHECK_IN, subject_id="k1")


def check_in_rows(snap: Snapshot) -> list[CheckInDue]:
    return [o for o in snap.needs_you if isinstance(o, CheckInDue)]


def test_a_due_check_in_wakes_its_running_owner_once_across_steps() -> None:
    snap, _ = step(linked(), pause(10.0))
    snap, woken = step(snap, due(snap))
    assert woken == [check_in_wake()]
    assert check_in_rows(snap) == []

    # The shell saying it again on a later frame, or anything else, tells nothing.
    snap, again = step(snap, due(snap), now=6.0)
    assert again == []
    snap, more = step(snap, sent(by=Z_LEAD))
    assert more == [wake(S)]
    snap, again = step(snap, due(snap), now=7.0)
    assert again == []


def test_a_word_about_a_pause_renewed_or_lifted_since_does_nothing() -> None:
    snap, _ = step(linked(), pause(10.0))
    stale = due(snap)
    renewed, _ = step(snap, pause(11.0, check_in=CHECK_IN + 60.0))
    after, woken = step(renewed, stale)
    assert woken == [] and after.peer_wakes == renewed.peer_wakes

    lifted, _ = step(snap, LinkPauseLifted("k1", 12.0))
    after, woken = step(lifted, stale)
    assert woken == [] and check_in_rows(after) == []


def test_a_renewal_is_a_new_check_in_and_is_told_again() -> None:
    snap, _ = step(linked(), pause(10.0))
    snap, first = step(snap, due(snap))
    snap, _ = step(snap, pause(11.0, check_in=CHECK_IN + 60.0))
    assert snap.peer_wakes["k1"].check_in is None
    snap, second = step(snap, due(snap))
    assert first == second == [check_in_wake()]


def test_an_operator_owned_check_in_is_a_needs_you_row_and_the_operators_move() -> None:
    snap, _ = step(linked(), pause(10.0, by=None, owner=THE_OPERATOR))
    snap, woken = step(snap, due(snap), now=8.0)
    assert woken == []
    (row,) = check_in_rows(snap)
    assert (row.node, row.link, row.channel, row.since, row.kind) == (
        LEAD,
        "k1",
        "brand",
        8.0,
        ObligationKind.CHECK_IN,
    )
    assert "you own it" in row.summary and "the PR merges" not in row.summary
    move = snap.whose_move(snap.channels["k1"])
    assert (move.owner, move.since) == (MoveOwner.OPERATOR, 8.0)

    # It stays through other steps; a renewal ends it.
    snap, _ = step(snap, sent(by=Z_LEAD))
    assert len(check_in_rows(snap)) == 1
    renewed, _ = step(snap, pause(12.0, by=None, owner=THE_OPERATOR, check_in=CHECK_IN + 60))
    assert check_in_rows(renewed) == []


@pytest.mark.parametrize("ending", ["lift", "close"])
def test_a_lift_or_a_close_ends_the_row(ending: str) -> None:
    snap, _ = step(linked(), pause(10.0, by=None, owner=THE_OPERATOR))
    snap, _ = step(snap, due(snap))
    assert len(check_in_rows(snap)) == 1
    end: Intent = (
        LinkPauseLifted("k1", 12.0, Z_LEAD) if ending == "lift" else ChannelClosed("k1", 12.0)
    )
    snap, _ = step(snap, end)
    assert check_in_rows(snap) == []


def test_an_owner_not_running_gets_the_row_and_a_resume_does_not_take_it_away() -> None:
    snap, _ = step(linked(), pause(10.0))
    snap = _ended(snap, Z)
    snap, woken = step(snap, due(snap))
    assert woken == []
    (row,) = check_in_rows(snap)
    assert row.node == Z_LEAD and "is not running" in row.summary

    # Told once, to the operator: a resume neither drops the row nor wakes it.
    snap, _ = step(snap, AgentSpawned(Z_LEAD, None, "lead", "m", 9.0))
    snap, woken = step(snap, SessionSettled(Z))
    assert check_in_wake() not in woken
    assert len(check_in_rows(snap)) == 1
    snap, again = step(snap, due(snap))
    assert again == []


def _check_in_pong(snap: Snapshot, times: int) -> tuple[Snapshot, list[SessionWoken]]:
    """The lead ``s`` renewing its pause with a check-in already due, ``times`` times."""
    every: list[SessionWoken] = []
    for n in range(times):
        snap, _ = step(snap, pause(10.0 + n, check_in=CHECK_IN + n))
        snap, woken = step(snap, due(snap))
        every += woken
    return snap, every


def test_a_lead_renewing_with_near_check_ins_is_held_at_the_chain() -> None:
    snap, woken = _check_in_pong(linked(), PEER_WAKE_CHAIN)
    assert woken == [check_in_wake()] * PEER_WAKE_CHAIN
    assert snap.peer_wakes["k1"].chain == PEER_WAKE_CHAIN
    assert held(snap) == [] and check_in_rows(snap) == []

    snap, more = _check_in_pong(snap, 1)
    assert more == []
    assert [o.node for o in held(snap)] == [Z_LEAD]
    (row,) = check_in_rows(snap)
    assert row.node == Z_LEAD and "held" in row.summary
    assert snap.peer_wakes["k1"].chain == PEER_WAKE_CHAIN


def test_an_operator_set_check_in_neither_counts_nor_is_held() -> None:
    snap, _ = ping_pong(linked(), 3)
    snap, _ = step(snap, pause(10.0, by=None))
    # The operator's pause is an act on the link: the chain starts again.
    assert snap.peer_wakes.get("k1", PeerWakes()).chain == 0
    snap, _ = ping_pong(snap, 2)
    snap, woken = step(snap, due(snap))
    assert woken == [check_in_wake()]
    assert snap.peer_wakes["k1"].chain == 2


def test_an_operator_set_check_in_at_the_bound_still_wakes_and_leaves_the_chain() -> None:
    snap, _ = step(linked(), pause(10.0, by=None))
    snap, _ = ping_pong(snap, PEER_WAKE_CHAIN)
    assert snap.peer_wakes["k1"].chain == PEER_WAKE_CHAIN
    snap, woken = step(snap, due(snap))
    assert woken == [check_in_wake()]
    assert snap.peer_wakes["k1"].chain == PEER_WAKE_CHAIN
    assert held(snap) == []


def test_a_check_in_wake_never_lowers_the_chain() -> None:
    snap, _ = ping_pong(linked(), 3)
    assert snap.peer_wakes["k1"].chain == 3
    snap, _ = step(snap, pause(10.0))
    assert snap.peer_wakes["k1"].chain == 3, "a lead's pause is no operator act"
    snap, _ = step(snap, due(snap))
    assert snap.peer_wakes["k1"].chain == 4
    snap, _ = step(snap, PeerWakeSent(Z, "k1"))
    snap, _ = step(snap, read())
    assert snap.peer_wakes["k1"].chain == 4


# -- an operator's pause or lift is the operator acting on the link ---------------


@pytest.mark.parametrize("by", [None, LEAD])
def test_a_pause_set_from_the_links_menu_releases_a_held_chain_and_a_leads_does_not(
    by: NodeId | None,
) -> None:
    snap, woken = step(_chained(), pause(10.0, by=by))
    if by is None:
        assert woken == [wake(Z)]
        assert held(snap) == [] and snap.peer_wakes["k1"].chain == 1
    else:
        assert woken == []
        assert [o.node for o in held(snap)] == [Z_LEAD]
        assert snap.peer_wakes["k1"].chain == PEER_WAKE_CHAIN


@pytest.mark.parametrize("by", [None, Z_LEAD])
def test_a_lift_from_the_links_menu_releases_a_held_chain_and_a_leads_does_not(
    by: NodeId | None,
) -> None:
    snap, _ = step(linked(), pause(2.0))
    snap, _ = ping_pong(snap, PEER_WAKE_CHAIN)
    if PEER_WAKE_CHAIN % 2:
        snap, _ = step(snap, sent(by=LEAD))
        snap, _ = step(snap, read(by=Z_LEAD))
    snap, _ = step(snap, sent(by=LEAD))
    assert [o.node for o in held(snap)] == [Z_LEAD]

    snap, woken = step(snap, LinkPauseLifted("k1", 12.0, by))
    if by is None:
        assert woken == [wake(Z)] and held(snap) == []
    else:
        assert woken == [] and [o.node for o in held(snap)] == [Z_LEAD]


def test_an_operator_pause_the_store_refused_does_not_move_the_chain() -> None:
    snap = _chained()
    refused = LinkPaused("k1", S, "   ", Z, CHECK_IN, "", 10.0, None)
    after, woken = step(snap, refused)
    assert woken == [] and after.peer_wakes == snap.peer_wakes


def test_a_charter_edit_from_the_links_menu_releases_a_held_chain() -> None:
    """
    close-1d: the operator editing a link's charter is the operator acting on
    it, as a pause from its menu is, so the held wake is sent and the chain
    starts again. An edit that changes nothing is not applied, and moves
    nothing.
    """
    from pptmstr.intents import LinkCharterEdited

    snap = _chained()
    same = LinkCharterEdited("k1", snap.channels["k1"].charter, 10.0)
    after, woken = step(snap, same)
    assert woken == [] and after.peer_wakes == snap.peer_wakes

    after, woken = step(snap, LinkCharterEdited("k1", "a new charter", 10.0))
    assert woken == [wake(Z)]
    assert held(after) == [] and after.peer_wakes["k1"].chain == 1


# -- the wake line and the shell ----------------------------------------------------


def test_the_check_in_line_names_the_link_the_pause_and_how_to_renew_or_lift() -> None:
    snap, _ = step(linked(), pause(10.0))
    snap, (woken,) = step(snap, due(snap))
    line = waketext.wake_message(snap, [woken])
    assert line.startswith(waketext.WAKE_HEADING)
    assert "the pause on #brand has reached its check-in, and you are its owner" in line
    assert "PAUSED. Who waits: the lead of session s." in line
    assert 'pause_link(channel="brand", lift=true)' in line
    assert "said once per check-in" in line


def test_a_check_in_wake_is_dropped_once_its_pause_is_renewed() -> None:
    snap, _ = step(linked(), pause(10.0))
    snap, (woken,) = step(snap, due(snap))
    assert app._still_to_read(snap, woken)
    renewed, _ = step(snap, pause(11.0, check_in=CHECK_IN + 60.0))
    assert not app._still_to_read(renewed, woken)
    lifted, _ = step(snap, LinkPauseLifted("k1", 11.0))
    assert not app._still_to_read(lifted, woken)


def test_the_shell_says_a_check_in_due_once_on_the_wall_clock(shell: Any) -> None:
    state, _ = shell
    said: list[Intent] = []
    state.bridge.emit = said.append
    state.store.apply(pause(10.0, by=None))
    state.frame_snap = state.store.snapshot()

    app._check_for_due_check_ins(state, now=CHECK_IN - 1.0)
    assert said == []
    app._check_for_due_check_ins(state, now=CHECK_IN)
    app._check_for_due_check_ins(state, now=CHECK_IN + 1.0)
    assert said == [LinkCheckInDue("k1", 10.0, CHECK_IN)]

    state.store.apply(said[0])
    state.frame_snap = state.store.snapshot()
    app._check_for_due_check_ins(state, now=CHECK_IN + 2.0)
    assert len(said) == 1 and state.check_ins_said == set()

    # A renewal is a new pause with its own check-in.
    state.store.apply(pause(20.0, by=None, check_in=CHECK_IN + 10.0))
    state.frame_snap = state.store.snapshot()
    app._check_for_due_check_ins(state, now=CHECK_IN + 10.0)
    assert said[1:] == [LinkCheckInDue("k1", 20.0, CHECK_IN + 10.0)]


# -- pause-3e: a lift and a check-in are told once across a restart -----------------


def _recorded(log: Any, snap: Snapshot, intents: tuple[Intent, ...]) -> tuple[Snapshot, list[Any]]:
    """
    ``intents`` applied in one run whose channel observer writes to ``log``, as
    ``app._record_channels`` does; the snapshot after, and every effect.
    """
    import types

    from pptmstr.channels import log as channel_log

    writer = channel_log.ChannelWriter(log)
    observe = app._record_channels(types.SimpleNamespace(channel_writer=writer, launch_links={}))  # type: ignore[arg-type]
    effects: list[Any] = []
    for each in intents:
        after, done = _apply(snap, each, 5.0)
        observe(snap, each, after, 5.0)
        effects.extend(done)
        snap = after
    writer.close()
    return snap, effects


def _unlinked() -> Snapshot:
    snap = Snapshot.empty()
    for node in (LEAD, Z_LEAD):
        snap, _ = _apply(snap, _spawned(node, None), 0.0)
    return snap


def _started_from(log: Any) -> Snapshot:
    """
    A new start's store, as ``app._start`` builds it from ``log``: the links,
    their pauses and what their told logs remember, first; then both leads.
    """
    from pptmstr.channels import log as channel_log

    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    links = tuple(r.channel for r in restored if r.channel is not None and r.withheld is None)
    lifts, checked_in = app._read_remembered(restored, log)
    snap, _ = _apply(
        Snapshot.empty(),
        ChannelsRestored(
            links, pauses=app._read_pauses(restored, log), lifts=lifts, checked_in=checked_in
        ),
        100.0,
    )
    for node in (LEAD, Z_LEAD):
        snap, _ = _apply(snap, _spawned(node, None), 101.0)
    return snap


def _lifts_told(effects: list[Any]) -> list[str]:
    return [lid for e in effects if isinstance(e, PeerInboxDelivered) for lid, _ in e.lifted]


def test_a_lift_untold_to_one_lead_at_a_restart_is_told_to_it_once_and_not_again_to_the_other(
    tmp_path: Any,
) -> None:
    """
    pause-3e: ``z`` lifted the pause and ``s`` read before the restart. After
    it, ``z``'s next read tells it of the lift once, ``s``'s tells nothing, and
    a restart after that tells nobody: each member is told exactly once.
    """
    from pptmstr.channels import log as channel_log

    log = channel_log.FileChannels(tmp_path)
    first, effects = _recorded(
        log,
        _unlinked(),
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            pause(10.0),
            LinkPauseLifted("k1", 12.0, Z_LEAD),
            read(LEAD),
        ),
    )
    assert _lifts_told(effects) == ["k1"]
    assert dict(first.lift_untold) == {"k1": frozenset({Z})}

    second = _started_from(log)
    assert dict(second.lift_untold) == {"k1": frozenset({Z})}
    told: list[tuple[str, list[str]]] = []
    for reader in (Z_LEAD, LEAD, Z_LEAD):
        second, effects = _recorded(log, second, (read(reader),))
        told.append((reader[0], _lifts_told(effects)))
    assert told == [(Z, ["k1"]), (S, []), (Z, [])]

    third = _started_from(log)
    assert dict(third.lift_untold) == {}


def test_a_pause_set_again_after_a_lift_restores_no_lift_to_tell(tmp_path: Any) -> None:
    from pptmstr.channels import log as channel_log

    log = channel_log.FileChannels(tmp_path)
    _recorded(
        log,
        _unlinked(),
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            pause(10.0),
            LinkPauseLifted("k1", 12.0, Z_LEAD),
            pause(13.0),
        ),
    )

    restarted = _started_from(log)
    assert dict(restarted.lift_untold) == {}
    assert restarted.pause_on("k1") is not None


def test_a_check_in_told_to_its_owner_before_a_restart_is_not_told_again_after_it(
    tmp_path: Any,
) -> None:
    """
    pause-3e: the shell's first frame after a restart says the check-in has
    passed again; the owner was woken for it before, so nobody is woken. A
    renewal after the restart is a new check-in, told anew.
    """
    from pptmstr.channels import log as channel_log

    log = channel_log.FileChannels(tmp_path)
    first, _ = _recorded(
        log, _unlinked(), (ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), pause(10.0))
    )
    first, effects = _recorded(log, first, (due(first),))
    assert [e for e in effects if isinstance(e, SessionWoken)] == [check_in_wake()]

    second = _started_from(log)
    told = second.peer_wakes["k1"].check_in
    assert told is not None and not told.to_operator and told.pause == second.pause_on("k1")
    second, woken = step(second, due(second))
    assert woken == [] and check_in_rows(second) == []

    second, _ = _recorded(log, second, (pause(11.0, check_in=CHECK_IN + 60.0),))
    second, woken = step(second, due(second))
    assert woken == [check_in_wake()]


def test_a_check_in_told_to_the_operator_before_a_restart_is_its_row_again_after_it(
    tmp_path: Any,
) -> None:
    from pptmstr.channels import log as channel_log

    log = channel_log.FileChannels(tmp_path)
    first, _ = _recorded(
        log,
        _unlinked(),
        (
            ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0),
            pause(10.0, by=None, owner=THE_OPERATOR),
        ),
    )
    first, _ = _recorded(log, first, (due(first),))
    assert len(check_in_rows(first)) == 1

    second = _started_from(log)
    (row,) = check_in_rows(second)
    assert (row.node, row.link) == (LEAD, "k1")
    again, woken = step(second, due(second))
    assert woken == [] and check_in_rows(again) == [row]


def test_the_shell_says_a_check_in_dropped_for_a_lifted_pause_was_for_the_pause(
    shell: Any,
) -> None:
    """
    A check-in has nothing to read, so its drop says its pause moved on, not
    that the link had nothing left to read.
    """
    state, frame = shell
    frame(99.0, _running(Z), pause(10.0))
    frame(100.0, due(state.store.snapshot()))
    assert Z in state.wakes
    frame(100.5, LinkPauseLifted("k1", 12.0))
    assert frame(100.0 + app.WAKE_WINDOW_S) == []

    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]

    assert said == [
        PeerWakeSent(Z, "k1", dropped=app._PAUSE_MOVED, reasons=frozenset({WakeReason.CHECK_IN}))
    ]


@pytest.mark.parametrize("let_go", ["read", "ran again"])
def test_the_shell_says_a_stop_wake_dropped_once_its_stop_was_let_go_of_was_for_the_stop(
    shell: Any, let_go: str
) -> None:
    """
    A stop wake is let go of when its lead reads the stop or the stopped
    session runs again, and the drop says that, not that the link had nothing
    left to read.
    """
    state, frame = shell
    frame(99.0, _running(Z))
    frame(100.0, AgentFinished(LEAD, AgentState.FAILED, 100.0, error="boom"))
    assert Z in state.wakes
    frame(100.5, read() if let_go == "read" else _running(S))
    assert frame(100.0 + app.WAKE_WINDOW_S) == []

    said = [i for i in state.bridge.drain() if isinstance(i, PeerWakeSent)]

    assert said == [
        PeerWakeSent(
            Z, "k1", dropped=app._STOP_LET_GO, reasons=frozenset({WakeReason.PEER_STOPPED})
        )
    ]
