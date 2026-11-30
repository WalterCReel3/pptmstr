"""
The fold: which sub-agents of a session are drawn and which are hidden.

Every snapshot here is built by the real reducer, so a clause is tested against the
shape the store actually gives the fact it reads -- an obligation as ``needs_you``
lists it, a claim as the claim arm records it -- and not against a record assembled
to match the rule.
"""

from __future__ import annotations

import dataclasses
import random
from typing import Any

import pytest

from pptmstr.command import Exited
from pptmstr.intents import (
    AgentFinished,
    AgentResumed,
    AgentSpawned,
    ApprovalRequested,
    CommandsRestored,
    ConcernPosted,
    ConnectorCallEnded,
    ConnectorsPolled,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionsRead,
    DecisionWithdrawn,
    FailureAcknowledged,
    InboxRead,
    Intent,
    StateChanged,
    TaskClaimRequested,
    TaskCompleted,
    TaskDeclared,
    TaskReleased,
)
from pptmstr.model import (
    AgentState,
    Answered,
    Concern,
    ConcernState,
    ConnectorCall,
    ConnectorReading,
    Decision,
    Dismissed,
    NodeId,
    PendingApproval,
    Snapshot,
    Standing,
    Task,
    TaskState,
)
from pptmstr.store import Store
from pptmstr.ui.fleet_view import Folded, connector_marker, fold
from tests.test_command_view import ended as ended_command

ROOT: NodeId = ("sess-1", None)
A: NodeId = ("sess-1", "agent-a")
B: NodeId = ("sess-1", "agent-b")
# A sub-agent of A, so A has something beneath it.
A1: NodeId = ("sess-1", "agent-a1")
OTHER: NodeId = ("sess-2", None)
OTHER_A: NodeId = ("sess-2", "agent-x")


def spawn(node: NodeId, parent: NodeId | None = None, *, at: float = 0.0) -> AgentSpawned:
    return AgentSpawned(node_id=node, parent=parent, task="t", model="m", started_at=at)


def done(node: NodeId, *, at: float = 5.0) -> AgentFinished:
    return AgentFinished(node, AgentState.DONE, ended_at=at)


def decision(did: str, asker: NodeId) -> Decision:
    return Decision(
        id=did,
        asker=asker,
        question="q",
        blocks=(),
        if_unanswered="carry on",
        evidence="e",
        recommendation="r",
        standing=Standing.TAKEN,
        reversible=True,
        raised_at=0.0,
    )


def concern(cid: str, sender: NodeId, recipient: NodeId) -> Concern:
    return Concern(
        id=cid,
        sender=sender,
        recipient=recipient,
        subject="s",
        body="b",
        posted_at=1.0,
        channel=None,
    )


def ended_pair() -> Store:
    """A session whose two sub-agents have both ended, owing and holding nothing."""
    store = Store()
    store.apply(spawn(ROOT))
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(spawn(B, ROOT, at=1.0))
    store.apply(done(A))
    store.apply(done(B))
    return store


def folded_of(store: Store, cursor: NodeId | None = None) -> Folded:
    return fold(store.snapshot(), ROOT, cursor, True)


# -- the baseline every clause is a departure from -----------------------------


def test_an_ended_sub_agent_that_owes_and_holds_nothing_is_folded() -> None:
    view = folded_of(ended_pair())

    assert view.folded == (A, B)
    assert view.drawn == ()


@pytest.mark.parametrize("state", [AgentState.DONE, AgentState.CANCELLED])
def test_every_declared_end_folds(state: AgentState) -> None:
    store = ended_pair()
    store.apply(spawn(A1, ROOT, at=1.0))
    store.apply(AgentFinished(A1, state, ended_at=5.0))

    assert A1 in folded_of(store).folded


def test_the_root_is_never_in_either_list() -> None:
    view = folded_of(ended_pair())

    assert ROOT not in view.folded and ROOT not in view.drawn


# -- one case per clause --------------------------------------------------------


@pytest.mark.parametrize(
    "state",
    [s for s in AgentState if not s.is_terminal],
)
def test_a_sub_agent_that_has_not_ended_is_drawn(state: AgentState) -> None:
    store = ended_pair()
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(StateChanged(A, state))
    assert store.snapshot().nodes[A].state is state

    view = folded_of(store)

    assert view.drawn == (A,)
    assert view.folded == (B,)


def test_a_failed_sub_agent_nobody_has_acknowledged_is_drawn_until_it_is() -> None:
    store = ended_pair()
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(AgentFinished(A, AgentState.FAILED, ended_at=5.0, error="boom"))
    assert any(o.node == A for o in store.snapshot().needs_you)

    assert folded_of(store).drawn == (A,)

    store.apply(FailureAcknowledged(A))
    assert folded_of(store).folded == (A, B)


def test_an_ended_sub_agent_with_an_open_decision_is_drawn_until_it_is_ended_and_read() -> None:
    """
    The decision clause and the unread-answer clause are two facts that hand over
    to each other: the obligation goes when the operator answers, and the answer
    is then waiting for its asker.
    """
    store = ended_pair()
    store.apply(DecisionRaised(A, decision("d-1", A)))
    assert [o.node for o in store.snapshot().needs_you] == [A]
    assert folded_of(store).drawn == (A,), "the operator owes it an answer"

    store.apply(DecisionAnswered("d-1", "yes"))
    assert store.snapshot().needs_you == ()
    assert folded_of(store).drawn == (A,), "it has not read the answer"

    store.apply(DecisionsRead(A, "r", at=9.0, decision_id="d-1"))
    assert folded_of(store).folded == (A, B)


def test_a_dismissal_it_has_not_read_keeps_it_drawn() -> None:
    store = ended_pair()
    store.apply(DecisionRaised(A, decision("d-1", A)))
    store.apply(DecisionDismissed("d-1"))

    assert folded_of(store).drawn == (A,)


def test_the_roots_read_of_a_sub_agents_answer_does_not_fold_the_sub_agent() -> None:
    store = ended_pair()
    store.apply(DecisionRaised(A, decision("d-1", A)))
    store.apply(DecisionAnswered("d-1", "yes"))
    store.apply(DecisionsRead(ROOT, "r", at=9.0, decision_id="d-1"))

    assert folded_of(store).drawn == (A,)


def test_a_decision_it_withdrew_itself_does_not_keep_it_drawn() -> None:
    store = ended_pair()
    store.apply(DecisionRaised(A, decision("d-1", A)))
    store.apply(DecisionWithdrawn(A, "d-1"))
    held = store.snapshot().decisions["d-1"]
    assert held.outcome is not None and held.first_delivered_at is None

    assert folded_of(store).folded == (A, B)


def test_an_ended_sub_agent_holding_a_claimed_task_is_drawn_until_it_lets_go() -> None:
    store = Store()
    store.apply(spawn(ROOT))
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(spawn(B, ROOT, at=1.0))
    store.apply(TaskDeclared(Task(id="t1", title="one"), node_id=ROOT))
    store.apply(TaskDeclared(Task(id="t2", title="two"), node_id=ROOT))
    store.apply(TaskClaimRequested(A, request_id="k1", task_id="t1"))
    store.apply(TaskClaimRequested(B, request_id="k2", task_id="t2"))
    store.apply(done(A))
    store.apply(done(B))
    tasks = store.snapshot().tasks
    assert (tasks["t1"].claimed_by, tasks["t2"].claimed_by) == (A, B)

    assert folded_of(store).drawn == (A, B)

    store.apply(TaskCompleted(A, "t1", at=6.0))
    assert store.snapshot().tasks["t1"].state is TaskState.COMPLETED
    assert folded_of(store).folded == (A,), "a finished task is not held"

    store.apply(TaskReleased(B, "t2"))
    assert store.snapshot().tasks["t2"].state is TaskState.PENDING
    assert folded_of(store).folded == (A, B)


def test_a_message_between_leads_is_not_mail_waiting_for_a_sub_agent() -> None:
    """
    Only a lead reads peer mail (``read_peer_messages``), so a peer message
    addressed to a sub-agent -- which no store step files -- keeps nothing on
    the card: ``inbox_of`` would never hand it over.
    """
    store = ended_pair()
    peer = dataclasses.replace(concern("c-peer", OTHER_A, A), channel="brand", link="k1")
    snap = dataclasses.replace(store.snapshot(), concerns={"c-peer": peer})
    assert snap.inbox_of(A) == ()

    assert fold(snap, ROOT, None, True).folded == (A, B)


def test_an_ended_sub_agent_with_mail_waiting_is_drawn_until_it_reads_it() -> None:
    store = ended_pair()
    store.apply(ConcernPosted(ROOT, concern("c1", ROOT, A)))
    assert folded_of(store).drawn == (A,)
    assert folded_of(store).folded == (B,), "mail it sent is not mail waiting for it"

    store.apply(InboxRead(A, "r", at=9.0))
    assert store.snapshot().concerns["c1"].state is ConcernState.DELIVERED
    assert folded_of(store).folded == (A, B)


@pytest.mark.parametrize("cursor", [None, A, B, ROOT, OTHER])
def test_the_cursor_keeps_nothing_drawn(cursor: NodeId | None) -> None:
    view = folded_of(ended_pair(), cursor=cursor)

    assert view.drawn == () and view.folded == (A, B)


def test_a_parked_approval_on_an_ended_sub_agent_keeps_it_drawn() -> None:
    """
    An approval that lands on a node whose end was declared is filed and the node
    stays ended, so "ended" alone would hide a card the operator has to answer on.
    """
    store = ended_pair()
    store.apply(
        ApprovalRequested(
            A,
            PendingApproval(
                id="p1",
                node=A,
                tool_name="Write",
                tool_use_id="tu",
                raw_args={},
                summary="Write x",
                requested_at=6.0,
            ),
        )
    )
    snap = store.snapshot()
    assert snap.nodes[A].state is AgentState.DONE
    assert [o.node for o in snap.needs_you] == [A]

    assert folded_of(store).drawn == (A,)
    assert folded_of(store).folded == (B,)


# -- nesting ---------------------------------------------------------------------


def nested() -> Store:
    """ROOT -> A -> A1, and ROOT -> B; all three sub-agents ended."""
    store = Store()
    store.apply(spawn(ROOT))
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(spawn(A1, A, at=2.0))
    store.apply(spawn(B, ROOT, at=1.0))
    for node in (A1, A, B):
        store.apply(done(node))
    return store


def test_a_whole_ended_subtree_is_hidden_node_by_node() -> None:
    store = nested()
    assert store.snapshot().order == (ROOT, A, A1, B)

    view = folded_of(store)

    assert view.folded == (A, A1, B)
    assert view.drawn == ()


def test_an_ended_parent_is_drawn_while_anything_beneath_it_is() -> None:
    store = nested()
    store.apply(AgentResumed(A1, at=6.0))

    view = folded_of(store)

    assert view.drawn == (A, A1), "a drawn node keeps the ancestors it hangs from"
    assert view.folded == (B,)


def test_a_drawn_parent_does_not_keep_its_ended_child_drawn() -> None:
    store = nested()
    store.apply(AgentResumed(A, at=6.0))

    view = folded_of(store)

    assert view.drawn == (A,)
    assert view.folded == (A1, B)


def test_the_cursor_on_a_grandchild_keeps_neither_it_nor_its_parent_drawn() -> None:
    view = folded_of(nested(), cursor=A1)

    assert view.drawn == () and view.folded == (A, A1, B)


def test_three_levels_deep_the_whole_chain_above_a_live_node_is_drawn() -> None:
    deep: NodeId = ("sess-1", "agent-a1x")
    store = nested()
    store.apply(spawn(deep, A1, at=3.0))

    view = folded_of(store)

    assert view.drawn == (A, A1, deep)
    assert view.folded == (B,)


# -- the setting, other sessions --------------------------------


def test_with_the_setting_off_every_sub_agent_is_drawn() -> None:
    snap = nested().snapshot()

    view = fold(snap, ROOT, None, False)

    assert view.drawn == (A, A1, B)
    assert view.folded == ()


def test_a_session_is_folded_on_its_own_facts() -> None:
    """
    A claim, a letter and a decision in one session are not reasons to draw a
    sub-agent of another, and one session's list never holds another's nodes.
    """
    store = ended_pair()
    store.apply(spawn(OTHER))
    store.apply(spawn(OTHER_A, OTHER, at=1.0))
    store.apply(TaskDeclared(Task(id="t1", title="one"), node_id=OTHER))
    store.apply(TaskClaimRequested(OTHER_A, request_id="k", task_id="t1"))
    store.apply(ConcernPosted(OTHER, concern("c1", OTHER, OTHER_A)))
    store.apply(DecisionRaised(OTHER_A, decision("d-1", OTHER_A)))
    store.apply(done(OTHER_A))
    snap = store.snapshot()

    assert fold(snap, ROOT, None, True).folded == (A, B)
    other = fold(snap, OTHER, None, True)
    assert (other.drawn, other.folded) == ((OTHER_A,), ())
    assert [nid for nid, _ in other.kept] == [OTHER_A]


def test_a_root_the_snapshot_does_not_hold_has_nothing_to_draw() -> None:
    snap = ended_pair().snapshot()

    assert fold(snap, ("nowhere", None), None, True) == Folded((), ())
    assert fold(Snapshot.empty(), ROOT, A, True) == Folded((), ())


# -- reviving --------------------------------------------------------------------


def test_a_folded_sub_agent_that_is_woken_is_drawn_again() -> None:
    """
    The operator's question, as a sequence through the reducer: a lead that
    revives a sub-agent makes it reappear. The wake is ``AgentResumed`` -- a
    ``StateChanged`` does not move a node out of a declared end.
    """
    store = Store()
    store.apply(spawn(ROOT))
    store.apply(spawn(A, ROOT, at=1.0))
    assert folded_of(store).drawn == (A,)

    store.apply(done(A))
    assert folded_of(store).folded == (A,)

    store.apply(StateChanged(A, AgentState.THINKING))
    assert folded_of(store).folded == (A,), "a late status update is not a wake"

    store.apply(AgentResumed(A, at=8.0))
    woken = folded_of(store)
    assert woken.drawn == (A,)
    assert woken.folded == ()

    store.apply(done(A, at=9.0))
    assert folded_of(store).folded == (A,)


# -- an earlier run's agents ------------------------------------------------------


def earlier_run(*, claim: bool) -> Store:
    store = Store()
    store.apply(spawn(ROOT, at=0.0))
    store.apply(spawn(A, ROOT, at=1.0))
    if claim:
        store.apply(TaskDeclared(Task(id="t1", title="one"), node_id=ROOT))
        store.apply(TaskClaimRequested(A, request_id="k", task_id="t1"))
    store.apply(done(A))
    store.apply(spawn(ROOT, at=10.0))
    assert store.snapshot().of_earlier_run(A)
    return store


def test_an_earlier_runs_agent_holding_a_claim_is_drawn() -> None:
    store = earlier_run(claim=True)
    assert store.snapshot().tasks["t1"].claimed_by == A

    assert folded_of(store).drawn == (A,)


def test_an_earlier_runs_agent_holding_nothing_folds_like_any_other() -> None:
    assert folded_of(earlier_run(claim=False)).folded == (A,)


def test_an_earlier_runs_claim_says_on_the_card_that_it_is_one() -> None:
    assert folded_of(earlier_run(claim=True)).kept == ((A, "kept: holds task t1 (earlier run)"),)


def test_mail_to_an_earlier_runs_agent_does_not_keep_its_card() -> None:
    """
    Nothing in the run going now wakes it to read the mail, so the card would be up
    for good: the board calls the same concern undeliverable.
    """
    store = earlier_run(claim=False)
    store.apply(ConcernPosted(ROOT, concern("c1", ROOT, A)))
    assert store.snapshot().concerns["c1"].state is ConcernState.POSTED

    assert folded_of(store).folded == (A,)


def test_an_answer_an_earlier_runs_agent_never_read_does_not_keep_its_card() -> None:
    store = Store()
    store.apply(spawn(ROOT, at=0.0))
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(DecisionRaised(A, decision("d-1", A)))
    store.apply(DecisionAnswered("d-1", "yes"))
    store.apply(done(A))
    assert folded_of(store).drawn == (A,), "this run's asker can still be woken to read it"

    store.apply(spawn(ROOT, at=10.0))
    assert store.snapshot().of_earlier_run(A)
    assert store.snapshot().decisions["d-1"].first_delivered_at is None

    assert folded_of(store).folded == (A,)


def test_a_command_result_an_earlier_runs_agent_never_read_does_not_keep_its_card() -> None:
    store = earlier_run(claim=False)
    cmd = ended_command(Exited(0), asker=A)
    assert cmd.unread is True
    store.apply(CommandsRestored(session_id=ROOT[0], commands=(cmd,)), now=10.0)
    assert cmd.id in store.snapshot().commands

    assert folded_of(store).folded == (A,)


# -- why a card is kept -------------------------------------------------------------


def test_every_reason_a_card_is_kept_is_said_on_it() -> None:
    store = Store()
    store.apply(spawn(ROOT))
    store.apply(spawn(A, ROOT, at=1.0))
    store.apply(spawn(B, ROOT, at=1.0))
    for tid in ("t1", "t2"):
        store.apply(TaskDeclared(Task(id=tid, title=tid), node_id=ROOT))
        store.apply(TaskClaimRequested(A, request_id=f"k-{tid}", task_id=tid))
    store.apply(ConcernPosted(ROOT, concern("c1", ROOT, A)))
    store.apply(ConcernPosted(ROOT, concern("c2", ROOT, A)))
    store.apply(DecisionRaised(B, decision("d-1", B)))
    store.apply(done(A))
    store.apply(done(B))

    view = folded_of(store)
    assert view.kept_line(A) == "kept: holds tasks t1, t2; 2 messages waiting"
    assert view.kept_line(B) == "kept: decision open"

    store.apply(DecisionAnswered("d-1", "yes"))
    assert folded_of(store).kept_line(B) == "kept: an answer it has not read"


def test_what_the_operator_owes_a_kept_card_is_named_by_its_kind() -> None:
    """
    An approval parked on an ended node and an unacknowledged failure, each said
    as itself rather than as "waiting on you".
    """
    store = ended_pair()
    store.apply(
        ApprovalRequested(
            A,
            PendingApproval(
                id="p1",
                node=A,
                tool_name="Write",
                tool_use_id="tu",
                raw_args={},
                summary="Write x",
                requested_at=6.0,
            ),
        )
    )
    store.apply(spawn(B, ROOT, at=1.0))
    store.apply(AgentFinished(B, AgentState.FAILED, ended_at=5.0, error="boom"))

    view = folded_of(store)
    assert view.kept_line(A) == "kept: approval waiting"
    assert view.kept_line(B) == "kept: ended FAILED, not acknowledged"


def test_every_kind_the_operator_can_owe_has_words_on_a_kept_card() -> None:
    from pptmstr.model import ObligationKind
    from pptmstr.ui import fleet_view

    assert set(fleet_view._OWED) == set(ObligationKind)
    assert all(words and words != "waiting on you" for words in fleet_view._OWED.values())


def test_a_result_it_has_not_read_is_said_on_its_card() -> None:
    store = ended_pair()
    store.apply(
        CommandsRestored(session_id=ROOT[0], commands=(ended_command(Exited(0), asker=A),)),
        now=10.0,
    )

    assert folded_of(store).kept == ((A, "kept: a command result it has not read"),)


def test_no_kept_line_for_a_live_node_a_parent_of_a_kept_one_or_with_the_setting_off() -> None:
    store = nested()
    store.apply(ConcernPosted(ROOT, concern("c1", ROOT, A1)))
    store.apply(ConcernPosted(ROOT, concern("c2", ROOT, B)))
    store.apply(AgentResumed(B, at=9.0))
    assert not store.snapshot().nodes[B].state.is_terminal

    view = folded_of(store)
    assert set(view.drawn) == {A, A1, B}
    assert view.kept == ((A1, "kept: 1 message waiting"),)
    assert fold(store.snapshot(), ROOT, None, False).kept == ()


# -- purity -----------------------------------------------------------------------


def test_folding_changes_nothing_and_answers_the_same_twice() -> None:
    store = nested()
    store.apply(ConcernPosted(ROOT, concern("c1", ROOT, B)))
    store.apply(DecisionRaised(A1, decision("d-1", A1)))
    snap = store.snapshot()
    before = _facts(snap)

    first = fold(snap, ROOT, A, True)
    second = fold(snap, ROOT, A, True)

    assert first == second
    assert store.snapshot() is snap
    assert _facts(snap) == before


def _facts(snap: Snapshot) -> tuple[Any, ...]:
    """Every field of a snapshot the fold reads, copied out of its containers."""
    return (
        snap.seq,
        dict(snap.nodes),
        snap.order,
        snap.needs_you,
        dict(snap.concerns),
        dict(snap.tasks),
        dict(snap.decisions),
    )


# -- generated --------------------------------------------------------------------


def _reason_drawn(snap: Snapshot, node: NodeId) -> str | None:
    """
    Which clause of the property keeps ``node`` out of the fold, on its own facts
    alone -- or None when none does. Asked of the snapshot's own readers
    (``inbox_of``, ``decisions_of``) and not through anything the fold computes.
    """
    if not snap.nodes[node].state.is_terminal:
        return "not ended"
    if any(o.node == node for o in snap.needs_you):
        return "owed"
    if any(t.claimed_by == node and t.state is TaskState.CLAIMED for t in snap.tasks.values()):
        return "holds a claim"
    if snap.inbox_of(node):
        return "mail waiting"
    if any(
        isinstance(d.outcome, Answered | Dismissed) and d.first_delivered_at is None
        for d in snap.decisions_of(node)
    ):
        return "unread answer"
    return None


def _generated(rng: random.Random) -> tuple[Snapshot, list[NodeId]]:
    """A session driven through a random run of the intents the fold's facts come from."""
    store = Store()
    store.apply(spawn(ROOT))
    nodes: list[NodeId] = []
    parents: list[NodeId] = [ROOT]
    for index in range(rng.randint(1, 9)):
        node: NodeId = ("sess-1", f"g{index}")
        store.apply(spawn(node, rng.choice(parents), at=1.0 + index))
        nodes.append(node)
        parents.append(node)

    tasks = [f"t{n}" for n in range(4)]
    for tid in tasks:
        store.apply(TaskDeclared(Task(id=tid, title=tid), node_id=ROOT))

    serial = 0
    for _ in range(rng.randint(5, 60)):
        serial += 1
        node = rng.choice(nodes)
        tid = rng.choice(tasks)
        did = f"d{rng.randint(0, 5)}"
        at = 20.0 + serial
        choices: list[Intent] = [
            done(node, at=at),
            done(node, at=at),
            AgentFinished(node, AgentState.CANCELLED, ended_at=at),
            AgentFinished(node, AgentState.FAILED, ended_at=at, error="boom"),
            FailureAcknowledged(node),
            AgentResumed(node, at=at),
            StateChanged(node, AgentState.AWAITING_INPUT),
            TaskClaimRequested(node, request_id=f"k{serial}", task_id=tid),
            TaskReleased(node, tid),
            TaskCompleted(node, tid, at=at),
            ConcernPosted(ROOT, concern(f"c{serial}", ROOT, node)),
            InboxRead(node, f"r{serial}", at=at),
            DecisionRaised(node, decision(f"n{serial}", node)),
            DecisionAnswered(did, "yes"),
            DecisionDismissed(did),
            DecisionWithdrawn(node, did),
            DecisionsRead(node, f"r{serial}", at=at, decision_id=did),
        ]
        intent = rng.choice(choices)
        if isinstance(intent, DecisionRaised):
            intent = DecisionRaised(node, decision(did, node))
        store.apply(intent)
    return store.snapshot(), nodes


def test_no_generated_fold_breaks_a_clause_and_none_draws_without_a_reason() -> None:
    """
    Both directions, because either alone is satisfied by a rule that does
    nothing: "fold none" never folds wrongly and "fold all" never draws wrongly.
    """
    rng = random.Random(20261013)
    seen_folded = seen_drawn_ended = 0
    reasons: set[str] = set()

    for _ in range(400):
        snap, nodes = _generated(rng)
        cursor = rng.choice([None, None, ROOT, *nodes])
        view = fold(snap, ROOT, cursor, True)

        assert sorted(view.drawn + view.folded, key=snap.order.index) == nodes_in_order(snap)
        assert not set(view.drawn) & set(view.folded)
        assert list(view.drawn) == sorted(view.drawn, key=snap.order.index)
        assert list(view.folded) == sorted(view.folded, key=snap.order.index)

        folded = set(view.folded)
        for node in view.folded:
            assert _reason_drawn(snap, node) is None, (node, snap.nodes[node])
            beneath = [n for n in snap.order if snap.nodes[n].parent == node]
            assert set(beneath) <= folded, "folded above something that is drawn"
        for node in view.drawn:
            own = _reason_drawn(snap, node)
            below = any(snap.nodes[n].parent == node for n in view.drawn)
            assert own is not None or below, f"{node} is drawn and nothing says why"
            if own is not None:
                reasons.add(own)
            if snap.nodes[node].state.is_terminal:
                seen_drawn_ended += 1
                said = view.kept_line(node)
                assert (said is not None) is (own not in (None, "not ended")), (node, said)
        assert {nid for nid, _ in view.kept} <= set(view.drawn)
        seen_folded += len(view.folded)

        assert fold(snap, ROOT, None, True) == view, "the cursor changed what is hidden"
        assert list(fold(snap, ROOT, cursor, False).drawn) == nodes_in_order(snap)

    # The generator has to reach what the assertions are about, or they pass idle.
    assert seen_folded > 100 and seen_drawn_ended > 100
    assert reasons == {
        "not ended",
        "owed",
        "holds a claim",
        "mail waiting",
        "unread answer",
    }


def nodes_in_order(snap: Snapshot) -> list[NodeId]:
    return [n for n in snap.order if n != ROOT]


# -- the connector marker (connectors-report-their-health R5) ------------------------


def _health_store() -> Store:
    store = Store()
    for intent in (spawn(ROOT), spawn(A, ROOT)):
        store.apply(intent, now=1.0)
    return store


def _polled(store: Store, *readings: ConnectorReading, at: float = 10.0) -> None:
    store.apply(ConnectorsPolled(ROOT, readings, at), now=at)


def test_a_session_with_no_connectors_carries_no_marker() -> None:
    snap = _health_store().snapshot()
    assert connector_marker(snap.nodes[ROOT]) is None


def test_a_connected_connector_or_one_never_read_is_not_down() -> None:
    store = _health_store()
    _polled(store, ConnectorReading("slack", "connected", None, 10.0))
    store.apply(ConnectorCallEnded(ROOT, ConnectorCall("slack", True, None, 11.0)), now=11.0)
    # Called once, never read: no reading says it is down, and its call was fine.
    store.apply(ConnectorCallEnded(ROOT, ConnectorCall("jira", True, None, 12.0)), now=12.0)
    assert connector_marker(store.snapshot().nodes[ROOT]) is None


@pytest.mark.parametrize(
    ("connection", "call_ok"),
    [("failed", True), ("needs-auth", None), (None, None), ("connected", False)],
)
def test_either_signal_failing_marks_the_session(
    connection: str | None, call_ok: bool | None
) -> None:
    """
    A reading that is not connected -- an unknown one included -- or a last call
    that failed while the connection reads connected: the upstream outage O1 leaves
    open.
    """
    store = _health_store()
    _polled(store, ConnectorReading("slack", connection, None, 10.0))
    if call_ok is not None:
        store.apply(ConnectorCallEnded(ROOT, ConnectorCall("slack", call_ok, "x", 11.0)), now=11.0)
    snap = store.snapshot()
    assert connector_marker(snap.nodes[ROOT]) == "slack down"
    # Marked on the session's card, not its sub-agents'.
    assert connector_marker(snap.nodes[A]) is None


def test_two_down_are_counted() -> None:
    store = _health_store()
    _polled(
        store,
        ConnectorReading("slack", "failed", None, 10.0),
        ConnectorReading("jira", None, "timeout", 10.0),
        ConnectorReading("linear", "connected", None, 10.0),
    )
    assert connector_marker(store.snapshot().nodes[ROOT]) == "2 connectors down"


# -- a command's read-state ----------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "unread", "kept"),
    [
        # An older build kept no read-state: no record says it was never read.
        ({"delivery_kept": False}, None, False),
        # Records that keep reads, and no stamp: never read.
        ({}, True, True),
        # Read.
        ({"first_delivered_at": 250.0}, False, False),
    ],
    ids=["older-build", "unread", "read"],
)
def test_a_command_keeps_its_askers_card_only_when_its_records_show_it_unread(
    fields: dict[str, object], unread: bool | None, kept: bool
) -> None:
    """
    The property: a card stays up for a command only when ``Command.unread`` is
    True. One recorded by an older build (``unread is None``) would otherwise keep
    its asker's card up for good, since nothing can ever mark it read.
    """
    store = ended_pair()
    cmd = ended_command(Exited(0), asker=A, **fields)
    assert cmd.unread is unread
    store.apply(CommandsRestored(session_id=ROOT[0], commands=(cmd,)), now=10.0)
    assert cmd.id in store.snapshot().commands
    folded = folded_of(store)
    assert (A in folded.drawn) is kept
    assert (A in folded.folded) is not kept
