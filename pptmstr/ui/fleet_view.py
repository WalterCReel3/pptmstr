"""
Which sub-agents of a session are drawn, and which are hidden.

A filter on what is drawn and never a removal from the store. ``Snapshot.left_behind``
reads "has no record" as "never had one in this process", so taking a finished
sub-agent's record away would make it an agent of another process and hand its claims
to the session's root. ``fold`` takes a snapshot and gives back two tuples of ids; the
snapshot is the one it was given.

**A hidden sub-agent is not drawn, not counted and not named**, and nothing on the
pane brings one back: the setting (``Settings.hide_ended_subagents``) is the only
switch, and it is the whole fleet's.

**A sub-agent is hidden only when nothing about it is waiting on anyone.** It has
ended, the operator owes it nothing, it holds no task, nothing is waiting in its inbox,
no answer to a decision it raised and no result of a command it asked for is
waiting for it to read, and everything beneath it is hidden too. Each of those is read
from where the store keeps it, not from a second notion kept here:

==========================  ===========================================================
ended                       ``AgentState.is_terminal``
the operator owes it        an entry of ``Snapshot.needs_you`` whose ``node`` it is --
                            its approvals, its unacknowledged failure, and every open
                            decision it raised (``DecisionOwed.node`` is the asker)
an open command             a ``Command`` it asked that is asked or running
                            (``Snapshot.commands_awaiting``). Asked of the records as
                            well as of ``needs_you``, as ``Snapshot.detach_refusal``
                            asks: what can still run on the operator's machine is
                            not hidden on the strength of a row being drawn
holds a task                a ``Task`` in ``CLAIMED`` whose ``claimed_by`` it is
mail waiting                a ``Concern`` in ``POSTED`` addressed to it, which is what
                            ``Snapshot.inbox_of`` returns: team mail, never a
                            message between leads, which only a lead reads
an answer it has not read   a ``Decision`` it raised that the operator answered or
                            dismissed, with no ``first_delivered_at``
a result it has not read    a ``Command`` it asked that has ended some way other
                            than by a withdrawal -- its own, or its lead's stop of
                            it -- and whose records show it
                            was never read (``Command.unread is True``). One an
                            older build recorded keeps no read-state
                            (``unread is None``) and keeps no card: a card held
                            up on no record would be held up for good
beneath it                  ``AgentRecord.parent``, over ``Snapshot.subagents_of``
==========================  ===========================================================

**Only what something can still act on keeps a card.** An agent of an earlier run of
its session (``Snapshot.of_earlier_run``) is one nothing in the run going now wakes,
so mail to it, an answer it never read and a command result it never read are never
read by anyone -- ``board.rows`` marks such mail undeliverable and ``store.owing``
calls such an asker gone. Counting them would keep its card for good after a resume.
Its claim still keeps it: the session's lead can give that claim back, and until it
does the task is held.

**A kept card says why.** ``Folded.kept`` holds, for every ended sub-agent drawn on
its own account, the reasons in words; the card draws them, so an ended agent is
never on the pane without saying what is waiting on it. One drawn only because
something beneath it is drawn has no entry: what keeps it is on the card below.

**Reviving is not a case.** A woken sub-agent is ``THINKING`` (``intents.AgentResumed``),
which is not terminal, so the next call draws it. Nothing here remembers what it hid
last time, and that is what makes the answer to "does a revived sub-agent reappear" yes
without an arm to keep it true.

**The cursor is not a case either.** What is hidden is a function of the snapshot and
the setting, so a card does not come and go as the operator moves. The cursor can
rest on a hidden sub-agent -- the operator was on its card when it ended, or answered
the last thing it owed -- and it stays there: ``rail`` lights the lead's card for it,
which is the surface a sub-agent with no card has.

**A withdrawn decision is not an unread answer.** The asker withdrew it itself, or the
session's lead withdrew it by stopping the asker (``Withdrawn.stop_reason`` is set);
either way no answer exists and nothing stamps ``first_delivered_at`` on one, so
counting it would keep every sub-agent that ever took a question back, and every one a
stop ended, on the card for good. This is the reading ``decisiontext._unread`` and
``decision_view.unread`` already give. A withdrawn command is the same, whoever
withdrew it, and is the reading ``command_view.delivery_line`` gives.

Imports no imgui, so the rule is testable without a GL context.

**A session's connector marker** (``connector_marker``) is here for the same reason:
the card shows it without the session being selected, and the rule is one a test
reads without a GL context (planning/2026-11-20-connectors-report-their-health.md,
R5).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..command import Withdrawn as CommandWithdrawn
from ..model import (
    AgentRecord,
    Answered,
    ConcernState,
    ConnectorHealth,
    Dismissed,
    NodeId,
    ObligationKind,
    Snapshot,
    TaskState,
)

__all__ = ["Folded", "connector_down", "connector_marker", "fold"]


@dataclass(frozen=True, slots=True)
class Folded:
    """
    One session's sub-agents, split into the ones to draw and the ones hidden.

    Both tuples are in tree order (``Snapshot.order``), every sub-agent is in exactly
    one, and ``drawn`` holds a node's ancestors whenever it holds the node: a node is
    hidden only when everything beneath it is.

    The pane reads ``drawn`` and ``kept``. ``folded`` is the rule's answer said the
    other way round, which is the form a test of one clause asks for.

    ``kept`` pairs each ended sub-agent in ``drawn`` that is drawn on its own account
    with why, as one line for its card ("kept: holds task t1"), in tree order. Empty
    with the setting off: nothing is hidden, so nothing is kept.
    """

    drawn: tuple[NodeId, ...]
    folded: tuple[NodeId, ...]
    kept: tuple[tuple[NodeId, str], ...] = ()

    def kept_line(self, node: NodeId) -> str | None:
        """
        The line ``node``'s card carries for why it is kept, or None.
        """
        return next((line for nid, line in self.kept if nid == node), None)


def fold(snap: Snapshot, root: NodeId, cursor: NodeId | None, hide_ended: bool) -> Folded:
    """
    The sub-agents of the session ``root`` to draw, and the ones hidden.

    ``cursor`` is not read: where the operator is does not change what is hidden (the
    module docstring says what stands in for a card the cursor has none of).

    With ``hide_ended`` off nothing is hidden.

    A root the snapshot does not hold has no sub-agents, and the answer is empty.
    """
    members = tuple(rec.node_id for rec in snap.subagents_of(root))
    if not hide_ended or not members:
        return Folded(drawn=members, folded=())

    kept = _kept(snap, root[0])

    # ``members`` is a pre-order walk, so reversed it reaches every node after all of
    # its descendants and one pass settles "everything beneath it is hidden".
    drawn: set[NodeId] = set()
    for nid in reversed(members):
        rec = snap.nodes[nid]
        if nid in drawn or nid in kept or not rec.state.is_terminal:
            drawn.add(nid)
            if rec.parent is not None:
                drawn.add(rec.parent)

    return Folded(
        drawn=tuple(nid for nid in members if nid in drawn),
        folded=tuple(nid for nid in members if nid not in drawn),
        kept=tuple(
            (nid, "kept: " + "; ".join(kept[nid]))
            for nid in members
            if nid in kept and snap.nodes[nid].state.is_terminal
        ),
    )


# What the operator owes a kept card, by kind, so its line says which of them
# rather than that something is owed. A command's words are the open command's
# (``_kept``), so one asked command is said once whichever collection found it.
_OWED: dict[ObligationKind, str] = {
    ObligationKind.APPROVAL: "approval waiting",
    ObligationKind.QUESTION: "question waiting",
    ObligationKind.FAILURE: "ended FAILED, not acknowledged",
    ObligationKind.DECISION: "decision open",
    ObligationKind.COMMAND: "a command of its is open",
    ObligationKind.WAKE_CHAIN: "wake held",
    ObligationKind.PEER_QUESTION: "peer question unanswered",
    ObligationKind.PEER_HELD: "peer mail held",
    ObligationKind.CHECK_IN: "check-in due",
    ObligationKind.ABANDONED: "a call given up at the gate, not acknowledged",
}


def _kept(snap: Snapshot, session: str) -> dict[NodeId, list[str]]:
    """
    Every node of ``session`` that something is waiting on, or that is holding
    something, with why in words: owed by the operator, with a command of its
    asked or running, holding a claimed task, and -- unless it is of an earlier
    run, which nothing wakes to read them -- with mail waiting, or with an answer
    or a command's result it has not read.

    One pass over each collection rather than a question per node, because the caller
    is a draw function and a session can have many sub-agents.
    """
    kept: dict[NodeId, list[str]] = {}

    def add(node: NodeId | None, why: str) -> None:
        if node is not None and node[0] == session and why not in kept.get(node, ()):
            kept.setdefault(node, []).append(why)

    for o in snap.needs_you:
        add(o.node, _OWED[o.kind])
    for cmd in snap.commands_awaiting(session):
        add(cmd.asker, "a command of its is open")

    held: dict[NodeId, list[str]] = {}
    for t in snap.tasks.values():
        if t.state is TaskState.CLAIMED and t.claimed_by is not None:
            held.setdefault(t.claimed_by, []).append(t.id)
    for node, ids in held.items():
        what = f"holds task {ids[0]}" if len(ids) == 1 else f"holds tasks {', '.join(ids)}"
        add(node, f"{what} (earlier run)" if snap.of_earlier_run(node) else what)

    def readable(node: NodeId) -> bool:
        return node[0] == session and not snap.of_earlier_run(node)

    mail: dict[NodeId, int] = {}
    for c in snap.concerns.values():
        if c.state is ConcernState.POSTED and not c.is_peer and readable(c.recipient):
            mail[c.recipient] = mail.get(c.recipient, 0) + 1
    for node, count in mail.items():
        add(node, "1 message waiting" if count == 1 else f"{count} messages waiting")
    for d in snap.decisions.values():
        if (
            isinstance(d.outcome, Answered | Dismissed)
            and d.first_delivered_at is None
            and readable(d.asker)
        ):
            add(d.asker, "an answer it has not read")
    for cmd in snap.commands.values():
        if (
            cmd.unread is True
            and cmd.end is not None
            and not isinstance(cmd.end.outcome, CommandWithdrawn)
            and readable(cmd.asker)
        ):
            add(cmd.asker, "a command result it has not read")
    return kept


def connector_down(health: ConnectorHealth) -> bool:
    """
    Whether either of a connector's signals is failing: its last reading is not
    ``connected`` (an unknown one included), or its last call ended in error. A
    connector never read and never called is not down.

    Both signals, because which one an outage shows in is not recorded (O1): an
    upstream service that is down can leave the connection ``connected`` and fail
    every call.
    """
    reading_down = health.reading is not None and not health.reading.connected
    call_down = health.last_call is not None and not health.last_call.ok
    return reading_down or call_down


def connector_marker(rec: AgentRecord) -> str | None:
    """
    The marker a session's card carries when any of its connectors is down, or
    None. None on a sub-agent's card -- health is its session's and is marked on
    the root -- and on a session with no connectors, whose card draws as before.
    """
    if rec.node_id[1] is not None:
        return None
    down = [h.name for h in rec.connectors if connector_down(h)]
    if not down:
        return None
    if len(down) == 1:
        return f"{down[0]} down"
    return f"{len(down)} connectors down"
