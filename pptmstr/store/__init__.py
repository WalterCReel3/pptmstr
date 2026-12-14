"""
The store: single source of truth (I1).

Confined to the main/UI thread. It holds one ``Snapshot`` reference; applying an
intent builds a replacement and swaps it. ``snapshot()`` is therefore an attribute
read (I3), which is what lets the UI take a consistent view once per frame (I2)
without deep-copying the world at frame rate.

Cost model, stated plainly because it is the load-bearing tradeoff here: applying
one intent is O(nodes), since it copies the node dict. Taking a snapshot is O(1).
That is the right way round -- snapshots happen every frame, intents happen when
something actually changes -- and it holds for the tens-of-agents scale this tool
targets. It would need revisiting in the thousands, where a persistent map would
earn its complexity; at this scale it would only add indirection.

Tree order is recomputed only when the shape of the tree changes, not on every
field update, because a pre-order walk is the one genuinely superlinear thing in
here.
"""

from __future__ import annotations

import dataclasses
import math
import time
from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from types import MappingProxyType
from typing import TypeGuard, assert_never

from .. import drawable
from ..board.digest import digest
from ..board.rows import board_concerns, board_tasks
from ..channels.records import (
    EVERY_CHANNEL,
    THE_OPERATOR,
    Channel,
    ChannelId,
    ChannelScope,
    Lift,
    Pause,
    PauseParty,
    PeerRefusal,
    PeerWithdrawRefusal,
    WriteRequest,
)
from ..command import (
    Command,
    CommandState,
    End,
    EndUnknown,
    Granted,
    Refused,
    Review,
    Run,
    WriteTarget,
)
from ..command import Withdrawn as CommandTakenBack
from ..effects import (
    BoardDelivered,
    ClaimSettled,
    CommandsDelivered,
    CommandToRun,
    CommandToStop,
    DecisionsDelivered,
    DigestDelivered,
    Effect,
    InboxDelivered,
    PeerInboxDelivered,
    PeerSettled,
    PeerWithdrawSettled,
    SessionDetachSettled,
    StopTold,
    WakeReason,
    peer_identity,
)
from ..gate.policy import Policy
from ..intents import (
    MAX_PAUSE_TEXT_CHARS,
    AbandonedCallAcknowledged,
    AgentFinished,
    AgentRemoved,
    AgentResumed,
    AgentSpawned,
    ApprovalRequested,
    ApprovalResolved,
    BoardRead,
    BoardRestored,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    CommandApproved,
    CommandEnded,
    CommandGrantedRun,
    CommandRefused,
    CommandRequested,
    CommandReviewed,
    CommandsRead,
    CommandsRestored,
    CommandStopAsked,
    CommandWithdrawn,
    CompactionObserved,
    ConcernEdited,
    ConcernPosted,
    ConcernWithdrawn,
    ConnectorCallEnded,
    ConnectorsPolled,
    ContextPolled,
    ContractsRead,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionsRead,
    DecisionWakeSent,
    DecisionWithdrawn,
    DigestRead,
    EffortApplied,
    FailedSessionClosed,
    FailureAcknowledged,
    GrantsArmed,
    HeldMailDismissed,
    InboxRead,
    Intent,
    LinkCharterEdited,
    LinkCheckInDue,
    LinkPaused,
    LinkPauseLifted,
    LinkSwept,
    LinkWaitDue,
    ModelReported,
    ParkAbandoned,
    PeerInboxRead,
    PeerMailHanded,
    PeerQuestionAged,
    PeerQuestionDismissed,
    PeerSent,
    PeerWakeSent,
    SessionDetached,
    SessionRecalled,
    SessionSettled,
    StateChanged,
    SubagentDelivered,
    SubagentProgress,
    TaskAmended,
    TaskClaimRequested,
    TaskClosed,
    TaskCompleted,
    TaskDeclared,
    TaskReleased,
    TaskVersionHanded,
    TaskWithdrawn,
    TopicChanged,
    UsageAccrued,
)
from ..model import (
    MAX_CLOSE_REASON_CHARS,
    MAX_COMMAND_REFUSAL_CHARS,
    MAX_WITHDRAWALS_LISTED,
    RECALLED_TOPIC,
    AgentRecord,
    AgentState,
    Answered,
    ApprovedWrites,
    Concern,
    ConcernId,
    ConcernState,
    ContractFold,
    DecisionRefusal,
    Dismissed,
    LinkContracts,
    NodeId,
    PendingApproval,
    Recalled,
    Snapshot,
    TaskId,
    TaskRefusal,
    TaskState,
    TaskVersion,
    Withdrawn,
    approved_write,
    closing_notice,
    closing_result,
    connector_called,
    connectors_polled,
    contract_covers,
    normalised_property,
    normalised_touches,
    peer_addressed,
    withdrawal_notice,
    withdrawal_result,
)
from ..transcript import Transcript
from .approvals import (
    _abandoned,
    _claimed_tasks,
    _owing_abandoned,
    _peer_row,
    _peer_rows,
    _redescribed,
    _restored_abandoned,
)
from .commands import (
    _approved,
    _armed,
    _closed,
    _command_settled,
    _command_since,
    _command_withdrawal_refusal,
    _granted_run,
    _request_refusal,
    _reviewed,
    _with_command,
    _with_restored,
)
from .decisions import (
    _decided,
    _decision_settled,
    _ended_by_operator,
    _filed,
    _raise_refusal,
    _withdrawal_refusal,
)
from .mail import _concern_wake, _message_withdrawal_refusal, _withdraw_settled
from .nodes import _FINAL_STATES, _back_on_fleet, _no_longer_recalled, _preorder, _subtree
from .owing import _needs_you, _owing_commands, _owing_decisions, _woken
from .peers import _link_peer, _peer_fields_hold, _read_covers
from .restore import _restored
from .tasks import (
    _already_behind,
    _amender_refusal,
    _as_asked,
    _auto_depends,
    _declaration_refusal,
    _may_reclaim,
    _ownership_refusal,
    _pick_claim,
    _settled,
    _withdrawer_refusal,
    launch_dir,
)
from .waking import _owing_check_ins, _owing_peer_mail, _peer_waking

# What a run says about its own node: where it is, what it is doing, what it
# spent, that it ended. Dropped for a recalled record (``AgentRecord.recalled``),
# which no run in this process stands behind. A run announces its root before it
# says anything else, and that announce replaces the recalled record whole, so
# one of these reaching a record that is still recalled is not about a run this
# process has, and applying it would put an observed-looking fact on a record
# whose whole statement is that nothing was observed.
#
# ``ApprovalRequested`` is not here: an approval is never dropped, and a record
# that comes to carry one stops being recalled (``_no_longer_recalled``).
_RUN_REPORTS = (
    StateChanged,
    SubagentProgress,
    SubagentDelivered,
    TopicChanged,
    UsageAccrued,
    ContextPolled,
    ConnectorsPolled,
    ConnectorCallEnded,
    EffortApplied,
    ModelReported,
    CompactionObserved,
    AgentFinished,
    AgentResumed,
)

# What a node's run reports of itself, and so moves its ``AgentRecord.active_at``
# (A5 of planning/2026-11-29-a-session-never-fails-silently.md): the run
# reports, and a call it parks at the gate, but none of what pptmstr says of a
# session on its own account (``_is_activity`` takes out the rest):
# - the two polls pptmstr makes of it, which arrive whether or not it is doing
#   anything;
# - an end (``AgentFinished``). Most are pptmstr's: the pool's close of a
#   session that never ran, the driver's cancel of its sub-agents at teardown,
#   its giving up on a silent one. The CLI's own (an error result, a
#   sub-agent's stop) come with or after a report that stamps already, and a
#   stopped peer is said through its stop, with that stop's age.
_ACTIVITY = (
    AgentSpawned,
    ApprovalRequested,
    *(r for r in _RUN_REPORTS if r not in (ContextPolled, ConnectorsPolled, AgentFinished)),
)


def _is_activity(intent: Intent) -> bool:
    """
    Whether ``intent`` is its node's session reporting something of its own
    (``_ACTIVITY``). Not a root's announce, which is pptmstr's at a launch or a
    relaunch (a sub-agent's is the CLI's ``SubagentStart``); not a state
    pptmstr expects after handing the session a prompt
    (``StateChanged.prompted``), which would make a peer whose CLI never
    answers a wake read as active the moment it was woken.
    """
    if not isinstance(intent, _ACTIVITY):
        return False
    if isinstance(intent, AgentSpawned):
        return intent.parent is not None
    if isinstance(intent, StateChanged):
        return not intent.prompted
    return True


# What ``Store.apply_all`` calls after each intent it applies: the snapshot
# before, the intent, the snapshot after, and the instant the step was given --
# ``boardfacts.outcomes``'s arguments, in its order.
Observer = Callable[[Snapshot, Intent, Snapshot, float], None]


class Store:
    """
    Not thread-safe, and deliberately so.

    Making it thread-safe would invite writes from the asyncio thread, which is
    exactly the design this project rejected (see intents.py). A lock here would
    make the wrong thing possible rather than making anything safe.
    """

    __slots__ = ("_snapshot",)

    def __init__(self) -> None:
        self._snapshot = Snapshot.empty()

    def snapshot(self) -> Snapshot:
        """
        O(1). Call exactly once per frame (§4.1) -- calling it twice is a bug even
        when it looks harmless, because the two results can differ and the frame
        then renders torn state.
        """
        return self._snapshot

    def apply(
        self, intent: Intent, now: float | None = None, observe: Observer | None = None
    ) -> tuple[Effect, ...]:
        """
        Apply one intent, producing a new snapshot and any answers it owes.

        The return is ignored by every caller that only mutates, which is most of
        them; it matters for the bus intents that an agent is parked on.

        A batch of one, through ``apply_all``: there is one way an intent reaches
        ``_apply``, so there is none an observer does not see.
        """
        return self.apply_all((intent,), now, observe)

    def apply_all(
        self,
        intents: Iterable[Intent],
        now: float | None = None,
        observe: Observer | None = None,
    ) -> tuple[Effect, ...]:
        """
        Apply a batch, rebuilding derived state once at the end.

        Draining a frame's worth of intents this way keeps the per-intent
        bookkeeping from running N times when one pass would do.

        ``now`` is the frame clock, passed in rather than read here so ``_apply``
        stays a pure function of (snapshot, intent, time) and a test can hand it a
        fixed instant. The whole batch shares one reading, which is also what the
        frame does with its snapshot.

        Effects accumulate in application order and are returned together, so the
        frame answers exactly what it applied -- no more, and never something whose
        intent is still sitting in the queue.

        ``observe`` is called once per intent, in order, straight after that
        intent is applied and whether or not it changed anything: the board log is
        derived from what it is shown (``boardfacts.outcomes``), and a step it did
        not see is a fact that is never written. It is given the snapshots and
        must not reach back into this store, which still holds the one from before
        the batch. If it raises, the batch is abandoned as it would be had
        ``_apply`` raised: nothing is swapped in and no effect is returned.
        """
        clock = _clock(now)
        snap = self._snapshot
        out: list[Effect] = []
        for intent in intents:
            before = snap
            snap, effects = _apply(snap, intent, clock)
            out.extend(effects)
            if observe is not None:
                observe(before, intent, snap, clock)
        self._snapshot = snap
        return tuple(out)


def _clock(now: float | None) -> float:
    """
    The caller's instant, or this one.

    Defaulted at the entry point rather than inside ``_apply`` so the pure core
    keeps a required argument and cannot silently read a clock mid-batch.
    """
    return time.monotonic() if now is None else now


# What ``_drawable`` leaves exactly as it arrived: what something is *run* with,
# *reused* for, or *written back* to pptmstr's own files from. ``drawable.text`` is
# not idempotent, so a field held drawable and then reused or written back is
# escaped again the next time it comes in; and a field run with its escape is run
# with something nobody asked for. Every one of them is drawn and sent only
# through a helper that takes any ``str`` -- ``widgets.author_text`` and the
# helpers built on it, ``commandtext.visible`` -- and ``tests/test_verbatim_drawn.py``
# draws every pane over them and reads ``pptmstr/ui`` for a raw draw of one.
#
# Four of them also reach another lead's tool replies and wakes, and are made
# drawable with ``drawable.text`` on the way there, from the verbatim field, each
# time: a root's task and its directories (``session_base``, else ``cwd``) as its
# card title and project, in ``effects.peer_identity``; and a channel's charter,
# in ``channels.text._links_lines``.
#
# - The arguments a parked call's editor opens on, which approve sends back to
#   the tool (with the drawable twin ``PendingApproval.args`` beside them).
# - A session's launch: its directories, task, team and brief. A relaunch and a
#   fork start from them (``LaunchSpec.from_record``), and its session file is
#   written from them -- a recalled one's too, since its resume is launched in
#   them and writes them back.
# - How a run failed, which its session file is written from; the obligation
#   that shows it holds it drawable (``_needs_you``).
# - The message a resume form opens on, which is sent as it stands.
# - A break-glass command: the string asked or approved, run in the shell and
#   directory approved; the operator's answer or reason, handed to its asker byte
#   for byte; and what the command wrote, which is shown and sent through
#   ``commandtext.visible`` and whose ``\x00`` is only right of the bytes
#   themselves. A command's texts are also held to a refusal the reducer asks of
#   them (``command.request_refusal``, ``Snapshot.command_approval_refusal``), which
#   has to see a NUL or a lone surrogate to refuse it.
# - A channel's charter, which is written to the channel's log from the store
#   and read back from it (``channels.facts.outcomes``): the operator's text, kept as
#   typed.
#
# A board restore is not here because it never meets this table: ``_drawable``
# leaves ``BoardRestored`` whole. The log is written from the store's board, so it
# holds each field in the form the store holds it -- drawable, except the
# operator's answer to a decision (``Answered.text`` above), which the log carries
# verbatim (``boardlog.Answered``).
_VERBATIM: drawable.Verbatim = {
    PendingApproval: frozenset({"raw_args", "shown_args"}),
    AgentSpawned: frozenset({"cwd", "session_base", "task", "template", "brief"}),
    SessionRecalled: frozenset({"cwd", "session_base", "task", "template", "brief"}),
    Recalled: frozenset({"last_message"}),
    AgentFinished: frozenset({"error"}),
    Command: frozenset({"asked", "reason", "expects", "undo"}),
    Review: frozenset({"role", "finding"}),
    CommandReviewed: frozenset({"role", "finding"}),
    WriteTarget: frozenset({"environment", "target"}),
    # The text a write request asks to be posted, held as written: the gate's row
    # matches it byte for byte against what a call carries (hands-h5).
    WriteRequest: frozenset({"text"}),
    Run: frozenset({"text", "shell", "cwd"}),
    End: frozenset({"tail"}),
    CommandApproved: frozenset({"text", "shell", "cwd"}),
    # What a granted run runs is its grant's program and arguments with the
    # asker's values in the holes, and a grant is matched whole against the ones
    # armed: rewriting either would run, or match, what nobody typed. ``Run``
    # also refuses a ``Granted`` whose argument vector is not its ``text``.
    Granted: frozenset({"grant", "values"}),
    GrantsArmed: frozenset({"grants"}),
    DecisionAnswered: frozenset({"answer"}),
    Answered: frozenset({"text"}),
    CommandRefused: frozenset({"reason"}),
    Refused: frozenset({"reason"}),
    ChannelLinked: frozenset({"charter"}),
    LinkCharterEdited: frozenset({"charter"}),
    Channel: frozenset({"charter"}),
    # A pause's two texts are written to the link's pause log and read back
    # (``channels.facts.paused``).
    LinkPaused: frozenset({"trigger", "left_behind"}),
    Pause: frozenset({"trigger", "left_behind"}),
}


def _pause_party(
    snap: Snapshot, channel_id: ChannelId, node_id: NodeId | None
) -> PauseParty | None:
    """
    Who acts on ``channel_id``'s pause as ``node_id``: the operator for no
    node, and a member's session for that member's lead. None for anybody else,
    and for a link the store does not hold live: a pause on a closed link ends
    with it (R12), so none is set or lifted there.
    """
    link = snap.channels.get(channel_id)
    if link is None or not link.live:
        return None
    if node_id is None:
        return THE_OPERATOR
    if node_id[1] is not None or node_id[0] not in link.members:
        return None
    return node_id[0]


def _drawable(intent: Intent) -> Intent:
    """
    The intent with every string a session wrote in a form a text call can be
    handed (``drawable``): the same object unless it held a lone surrogate, a NUL,
    or a backslash spelling the escape of one.

    **Here, at the reducer's door, and so once for everything the store will ever
    hold.** A record is drawn by whichever panes come to read it, through several
    hundred text calls; a string that raises in one of them is that pane not
    drawn, on every frame the record lives. Everything in a snapshot got there
    through an intent, and what the reducer derives it derives from this one.

    An identifier is rewritten with the rest. The mapping is one to one, every
    path by which an identifier reaches the store is this one, and the ones a
    reply is matched on outside the store -- a pending id, a request id -- are
    made by the host from an id the API issued, not written by a model. A task id
    this would rewrite is refused at its declaration, as the task's id or an
    entry of its ``depends_on`` (``TaskRefusal.ESCAPED_ID``): a task id is also
    read outside the store --
    the graph queries, a board row an agent copies an id from -- and there the
    sent form and the stored one would not meet, nor would a stored one copied
    back in, since ``text`` is not idempotent.

    A parked call keeps ``raw_args`` as the agent made them and gains the drawable
    form beside them where the two differ (``PendingApproval.args``).

    **A board restore is the one intent left whole.** Its board is a log the store's
    own board was written to, so every text in it is already in the form the store
    holds: drawable, and the operator's answer to a decision verbatim. A pass here
    would write each backslash ``text`` wrote once more and escape every NUL and
    lone surrogate in a restored answer: the board would read as nothing an agent
    wrote, the answer would no longer be the one typed, and over the store that
    wrote it the board would be a different one (``Unplaced.STORE_DIFFERS``),
    withholding the whole restore. A log that holds what the store never writes
    -- such a character anywhere but an answer -- is checked for where it is
    placed (``Unplaced.UNDRAWABLE``).

    **A recalled session's abandoned calls are left whole for the same reason.**
    They were written to its file from the store, so they are drawable already,
    and a second pass would write each backslash again at every restart. One
    put in the file by hand is made drawable as it is read
    (``fleetsync._restored_calls``).
    """
    if isinstance(intent, BoardRestored):
        return intent
    if isinstance(intent, SessionRecalled) and intent.abandoned:
        rest = drawable.shown(dataclasses.replace(intent, abandoned=()), _VERBATIM)
        return dataclasses.replace(rest, abandoned=intent.abandoned)
    intent = drawable.shown(intent, _VERBATIM)
    if isinstance(intent, ApprovalRequested | ParkAbandoned):
        pending = intent.pending
        twin = drawable.shown(pending.raw_args)
        if twin is not pending.raw_args:
            intent = dataclasses.replace(
                intent, pending=dataclasses.replace(pending, shown_args=twin)
            )
    return intent


def _contracts_placed(
    held: LinkContracts, read: Iterable[tuple[ChannelId, tuple[ContractFold, ...]]]
) -> LinkContracts:
    """
    ``held`` with each contract ``read`` names put in its link's place, where the
    store holds none by that name or the one read covers the one held
    (``contract_covers``): a read that lost a race to a later one is dropped.
    ``held`` itself, the same object, when nothing was placed.
    """
    links = dict(held)
    changed = False
    for channel_id, folded in read:
        names = dict(links.get(channel_id, {}))
        for contract in folded:
            was = names.get(contract.name)
            if was == contract or (was is not None and not contract_covers(contract, was)):
                continue
            names[contract.name] = contract
            changed = True
        links[channel_id] = MappingProxyType(names)
    return MappingProxyType(links) if changed else held


def _messages_changed(
    was: Snapshot,
    nodes: dict[NodeId, AgentRecord],
    concerns: dict[ConcernId, Concern],
) -> bool:
    """
    Whether a step that leaves ``concerns`` filed, dropped or replaced a
    message a parked row could read (``approvals._withdrawal_row``). False
    while nothing is parked, so a step with nothing parked pays for no pass
    over the messages.

    Every concern is compared by identity rather than only the ones a parked
    withdrawal names: an arm replaces the record it changes, so this costs one
    pass, and a row that comes to read another message needs no change here.
    """
    if not any(rec.pending for rec in nodes.values()):
        return False
    if len(concerns) != len(was.concerns):
        return True
    return any(was.concerns.get(cid) is not c for cid, c in concerns.items())


def _mail_to(c: Concern | None, link_id: ChannelId, session_id: str) -> TypeGuard[Concern]:
    """Whether ``c`` is mail on ``link_id`` to ``session_id``'s session."""
    return c is not None and c.link == link_id and c.recipient[0] == session_id


def peer_view(
    snap: Snapshot,
    reader_node: NodeId,
    channel: ChannelScope | None,
    at: float,
    now: float,
    request_id: str = "",
    told_on: ChannelId | None = None,
) -> PeerInboxDelivered:
    """
    What a read of ``channel`` by ``reader_node`` hands over and tells, with
    nothing marked: ``PeerInboxRead``'s arm applies it at once, and a push
    (Decided 14) renders it at its hand-over and marks what it carried once
    the session has taken it (``intents.PeerMailHanded``). Only what a live
    link hands over now is handed, as delivered at ``at``; the rest waits,
    counted as held.

    ``channel`` None hands nothing over. ``told_on`` limits what is told once
    -- closes, lifts, stops, runs again -- to that link; a read, with None,
    tells every one, whatever channel it names.
    """
    lead = reader_node[1] is None
    reader = reader_node[0]
    waiting = () if channel is None else snap.peer_inbox_named(reader_node, channel)
    handed = tuple(
        dataclasses.replace(c, state=ConcernState.DELIVERED, delivered_at=at)
        for c in waiting
        if snap.peer_deliverable(c)
    )
    handed_ids = {c.id for c in handed}
    links = snap.channels_of(reader) if lead else ()
    # By the links the read covers, as ``_peer_waking`` lets go of the wake
    # naming them, so a question is listed wherever that is; listed only.
    covered = (
        frozenset()
        if channel is None
        else frozenset(c.id for c in _read_covers(snap, reader, channel))
    )
    owed = (
        tuple(c for c in snap.owed_answers(reader, EVERY_CHANNEL) if c.link in covered)
        if lead
        else ()
    )
    # Listed once in a run: what lists one marks it told. Past the bound
    # they are counted and left untold, for the next to list.
    untold = snap.withdrawn_untold(reader, covered) if lead else ()
    withdrawn = untold[:MAX_WITHDRAWALS_LISTED]

    def told(lid: ChannelId) -> bool:
        return lead and told_on in (None, lid)

    closed = tuple(
        left
        for lid in snap.closed_untold_to(reader)
        if told(lid) and (left := snap.closed_left(lid, reader)) is not None
    )
    stopped = tuple(
        StopTold(lid, snap.channels[lid].name, stop, now - stop.at)
        for lid, stop in snap.stops_untold_to(reader)
        if told(lid) and lid in snap.channels
    )
    again = tuple(
        StopTold(lid, snap.channels[lid].name, stop, now - stop.running_since)
        for lid, stop in snap.again_untold_to(reader)
        if told(lid) and lid in snap.channels and stop.running_since is not None
    )
    # Each other session the reply names, once, in the order it first names
    # them: the links' other members, then the messages' senders.
    others = dict.fromkeys(
        [m for link in links for m in sorted(link.members) if m != reader]
        + [posted.sender[0] for posted in (*handed, *owed, *withdrawn)]
        + [left.peer for left in closed]
        + [each.stop.session_id for each in (*stopped, *again)]
    )
    return PeerInboxDelivered(
        request_id=request_id,
        concerns=handed,
        held=tuple(c for c in waiting if c.id not in handed_ids),
        links=links,
        peers=tuple(peer_identity(snap, session) for session in others),
        owed=owed,
        withdrawn=withdrawn,
        withdrawn_more=len(untold) - len(withdrawn),
        closed=closed,
        pauses=tuple(
            (link.id, pause) for link in links if (pause := snap.pause_on(link.id)) is not None
        ),
        lifted=tuple((lid, p) for lid, p in snap.lifts_untold_to(reader) if told(lid)),
        stopped=stopped,
        again=again,
    )


def _lifts_told(
    lift_untold: Mapping[ChannelId, frozenset[str]],
    reader: str,
    on: AbstractSet[ChannelId] | None,
) -> Mapping[ChannelId, frozenset[str]]:
    """
    ``lift_untold`` with ``reader`` told of the lifts on ``on``, or on every
    link: a read tells every one, so a lift on a link closed or paused again
    since is not kept owed.
    """
    if not any(reader in m for lid, m in lift_untold.items() if on is None or lid in on):
        return lift_untold
    return MappingProxyType(
        {
            lid: rest
            for lid, members in lift_untold.items()
            if (rest := members - {reader} if on is None or lid in on else members)
        }
    )


def _read_by_whom_it_reaches(snap: Snapshot, asker: NodeId, reader: NodeId) -> bool:
    """
    Whether ``reader``'s read by id of what ``asker`` asked is the delivery
    that ``first_delivered_at`` stamps: the asker's own, or its session's
    lead's once the asker is a sub-agent that can no longer run
    (``Snapshot.of_earlier_run``: gone after a restart, or ended in a run of
    the session that is over).

    While the sub-agent can still run, the lead reading it is not it being
    handed over: the sub-agent is woken for it and reads it itself. Once it
    cannot, nothing of it will ever read it, and the lead is the one every
    settle's wake tells to pass it on (``store.waking._own_ended``), so its
    read is the only delivery left. Without it the item would be named at
    every settle of the session for good.
    """
    if reader == asker:
        return True
    return asker[1] is not None and reader == (asker[0], None) and snap.of_earlier_run(asker)


def _apply(snap: Snapshot, intent: Intent, now: float) -> tuple[Snapshot, tuple[Effect, ...]]:
    """
    Pure: old snapshot plus intent and an instant gives new snapshot, and whatever
    the shell has to be told about it.

    A free function rather than a method so it can be exercised without a Store, and
    so that it, whole, is the single audit point for every mutation in the system.
    The match below is the only dispatch on the intent into the twelve slices it
    copies first. An arm leaves it one of two ways: a ``return snap, ...``, which
    hands back the snapshot it was given and runs nothing after, or by falling
    through to the tail, which runs for every intent that does, whether or not its
    arm changed anything. The tail is the only other writer: it stamps
    ``state_since``, clears ``recalled`` (``nodes._no_longer_recalled``),
    re-describes the parked peer rows (``approvals._peer_rows``), re-orders the
    tree (``nodes._preorder``), derives ``needs_you``, ``any_active`` and
    ``command_since``, and then runs ``waking._peer_waking`` -- the only writer of
    ``Snapshot.peer_wakes`` -- and the obligation chain that ends in
    ``nodes._back_on_fleet``. ``waking._peer_waking`` and ``waking._moved`` each
    match on the intent again, each with an open default. Nothing outside this
    package calls into its modules.

    Most intents answer nobody and return no effects. The two that do -- a claim and
    an inbox read -- are questions from an agent parked on a future, and a reducer
    that could only return the next world would have to hide the reply inside it.
    See ``effects.py`` for why that was worth widening the signature over.
    """
    intent = _drawable(intent)
    nodes = dict(snap.nodes)
    concerns = dict(snap.concerns)
    tasks = dict(snap.tasks)
    unattributed = snap.unattributed_writes
    restores = snap.restores
    decisions = snap.decisions
    commands = snap.commands
    channels = snap.channels
    channel_since = snap.channel_since
    pauses = snap.pauses
    lift_untold = snap.lift_untold
    contracts = snap.contracts
    questions_aged = snap.questions_aged
    held_dismissed = snap.held_dismissed
    questions_dismissed = snap.questions_dismissed
    abandoned = snap.abandoned
    effects: tuple[Effect, ...] = ()
    reorder = False

    if isinstance(intent, _RUN_REPORTS):
        told = nodes.get(intent.node_id)
        if told is not None and told.recalled is not None:
            return snap, ()

    match intent:
        case AgentSpawned():
            parent_rec = nodes.get(intent.parent) if intent.parent else None
            depth = parent_rec.depth + 1 if parent_rec else 0
            replaced = nodes.get(intent.node_id)
            if replaced is not None and replaced.recalled is not None:
                # A resumed session takes its place among the sessions launched
                # in this process, at the moment it was: last. Left where the
                # recall put it, it would sit ahead of everything launched since
                # startup.
                del nodes[intent.node_id]
            nodes[intent.node_id] = AgentRecord(
                node_id=intent.node_id,
                parent=intent.parent,
                depth=depth,
                state=AgentState.SPAWNING,
                topic=intent.topic,
                task=intent.task,
                model=intent.model,
                agent_type=intent.agent_type,
                template=intent.template,
                brief=intent.brief,
                # Resolved here rather than at every emitter. A sub-agent's spawn
                # hook is not told a working directory but does run in its
                # session's, and making each emitter remember that is how the two
                # sides of a boundary drift apart.
                cwd=intent.cwd or (parent_rec.cwd if parent_rec else None),
                session_base=intent.session_base
                or (parent_rec.session_base if parent_rec else None),
                # Resolved here for the same reason and with sharper stakes: the
                # gate classifies a sub-agent's calls under its session's policy
                # (``driver._policy_for``), so a record that did not inherit would
                # say a node is gated more tightly than the gate judging it.
                policy=intent.policy or (parent_rec.policy if parent_rec else Policy.STRICT),
                # ``is None`` and not ``or``: False is a stated answer and must not
                # fall through to the parent's.
                contained=(
                    intent.contained
                    if intent.contained is not None
                    else (parent_rec.contained if parent_rec else None)
                ),
                started_at=intent.started_at,
                transcript=intent.transcript or Transcript(),
                task_is_label=intent.task_is_label,
                # What the announce asked, root or sub-agent; never inherited.
                effort=intent.effort,
            )
            reorder = True

        case StateChanged():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            # A parked node stays parked. The CLI dispatches the PreToolUse hook
            # *before* it delivers the AssistantMessage carrying the ToolUseBlock,
            # so the gate parks the node and a StateChanged for the same tool call
            # arrives immediately afterwards. Letting it through overwrote
            # AWAITING_APPROVAL with CALLING_TOOL while the approval was still
            # pending and the agent still blocked -- the row read "thinking", the
            # state counted as active so the app never idled, and the whole thing
            # looked like a hang rather than a request for review.
            #
            # `pending` is the authority: while it is set, any other state is a lie.
            # The topic still updates, because naming the call being reviewed is
            # useful and not misleading.
            #
            # A node whose end was *declared* is a different case and comes first:
            # nothing that arrives afterwards describes the present, including the
            # topic. See _FINAL_STATES.
            if rec.state in _FINAL_STATES:
                return snap, ()
            state = AgentState.AWAITING_APPROVAL if rec.pending else intent.state
            changes: dict[str, object] = {"state": state}
            if intent.topic is not None:
                changes["topic"] = intent.topic
            if rec.state.is_terminal and not state.is_terminal:
                # A node that is running again has no end. ``ended_at`` stops the
                # elapsed clock (widgets.elapsed_cell, rail and health all prefer it
                # to ``now``) and dims it, so a session that errored and
                # then answered would sit in AWAITING_INPUT asking for a reply while
                # every other surface said it was over.
                #
                # ``acknowledged`` goes with it for a sharper reason: it suppresses
                # the SessionFailed obligation, and a stale True means the *next*
                # failure produces no obligation at all. Only ``error`` survives --
                # it is the record of what went wrong, nothing reads it except
                # through an obligation gated on FAILED, and clearing it would
                # destroy the only structured copy on the way through a recovery.
                changes["ended_at"] = None
                changes["acknowledged"] = False
            nodes[intent.node_id] = rec.with_(**changes)

        case SubagentProgress():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            # Progress implies the sub-agent is working, which is the only signal
            # there is: sub-agent content does not stream (§2.5.1), so without this
            # the row would sit at SPAWNING until it finished.
            #
            # Same rule as StateChanged: a parked node stays parked, or a progress
            # report arriving while the sub-agent waits on the operator would hide
            # the fact that it is waiting. And a declared end wins outright -- the
            # `task_progress` system message this is built from rides the same
            # buffered stream as the AssistantMessage that motivates the guard
            # there, so one can land after the stop hook and relabel a finished
            # sub-agent with what it was doing before it answered.
            if rec.state in _FINAL_STATES:
                return snap, ()
            if rec.pending:
                state = AgentState.AWAITING_APPROVAL
            elif rec.state.is_terminal:
                state = rec.state
            else:
                state = AgentState.RUNNING_TOOL
            nodes[intent.node_id] = rec.with_(topic=intent.description, state=state)

        case SubagentDelivered():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            # State is deliberately untouched. This says what the node produced, not
            # where it is: the AgentFinished that follows it on the same hook is what
            # settles the lifecycle, and having two intents from one hook both claim
            # the state is how an ordering assumption becomes a defect.
            #
            # A second delivery replaces the first rather than accumulating. A
            # sub-agent woken by a sibling's message answers again, and the answer it
            # just gave is the one the operator is being asked to read.
            nodes[intent.node_id] = rec.with_(deliverable=intent.text)

        case TopicChanged():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            nodes[intent.node_id] = rec.with_(topic=intent.topic)

        case UsageAccrued():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            nodes[intent.node_id] = rec.with_(usage=rec.usage.plus(intent.delta))

        case ContextPolled():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            # A poll reports occupancy; it knows nothing about compaction history.
            # Carrying the previous counts forward is what keeps COMPACTED sticky --
            # letting a fresh poll reset them would erase the strongest retire signal
            # the moment the bar dropped.
            prev = rec.context
            ctx = intent.context
            if prev is not None and prev.compactions:
                ctx = ctx.with_compaction_history(prev.compactions, prev.last_compaction_at)
            nodes[intent.node_id] = rec.with_(context=ctx)

        case ConnectorsPolled():
            # Health is the CLI process's, so it is held on the session's root
            # whichever node reported it (``AgentRecord.connectors``).
            root: NodeId = (intent.node_id[0], None)
            held = nodes.get(root)
            if held is None:
                return snap, ()
            nodes[root] = held.with_(
                connectors=connectors_polled(
                    held.connectors, intent.readings, intent.at, intent.failure
                )
            )

        case EffortApplied():
            rec = nodes.get(intent.node_id)
            if rec is None or rec.effort_applied == intent.level:
                return snap, ()
            nodes[intent.node_id] = rec.with_(effort_applied=intent.level)

        case ModelReported():
            rec = nodes.get(intent.node_id)
            if rec is None or not intent.model or rec.model_reported == intent.model:
                return snap, ()
            nodes[intent.node_id] = rec.with_(model_reported=intent.model)

        case ConnectorCallEnded():
            root = (intent.node_id[0], None)
            held = nodes.get(root)
            if held is None:
                return snap, ()
            nodes[root] = held.with_(connectors=connector_called(held.connectors, intent.call))

        case CompactionObserved():
            rec = nodes.get(intent.node_id)
            if rec is None or rec.context is None:
                # Nothing polled yet, so there is no occupancy record to annotate.
                # Dropping the event loses the count; that is preferable to
                # fabricating a ContextSnapshot whose token numbers would be
                # invented. The next poll establishes the baseline.
                return snap, ()
            nodes[intent.node_id] = rec.with_(
                context=rec.context.with_compaction_history(rec.context.compactions + 1, intent.at)
            )

        case ApprovalRequested():
            intent = dataclasses.replace(intent, pending=_peer_row(snap, intent.pending))
            rec = nodes.get(intent.node_id)
            if rec is None:
                # An approval must never be dropped. Every other intent for an
                # unknown node is a no-op, because a late status update about
                # something that does not exist is noise -- but this one has an
                # agent blocked behind it on a future only the operator can
                # complete. Dropping it hangs that agent permanently, with nothing
                # in the queue to explain why. A sub-agent whose SubagentStart hook
                # did not fire is the way this happens in practice.
                #
                # So a placeholder row is created instead. It is uglier than a
                # properly spawned node and infinitely better than a silent hang.
                parent = (intent.node_id[0], None)
                adopted = parent in nodes and parent != intent.node_id
                nodes[intent.node_id] = AgentRecord(
                    node_id=intent.node_id,
                    parent=parent if adopted else None,
                    depth=1 if adopted else 0,
                    state=AgentState.AWAITING_APPROVAL,
                    topic="awaiting approval",
                    task="(recovered from an approval for an unannounced agent)",
                    model="unknown",
                    # So a recovered node still lands in the right project lane
                    # rather than in an "unknown" one of its own, and so its
                    # writes are measured in the same units as its parent's. This
                    # record is built *because* an approval arrived, so it is the
                    # node most likely to be a writer -- omitting the base here
                    # would fail silently in exactly the recovered case.
                    cwd=nodes[parent].cwd if adopted else None,
                    session_base=nodes[parent].session_base if adopted else None,
                    # Adopted for the same reason as the pair above, and it is this
                    # arm's own gate that makes it necessary: the approval being
                    # recovered was classified under the session's policy, so a
                    # placeholder left at STRICT would show a tighter gate than the
                    # one that just judged the call it was built from.
                    policy=nodes[parent].policy if adopted else Policy.STRICT,
                    pending=(intent.pending,),
                    started_at=intent.pending.requested_at,
                )
                reorder = True
            else:
                # Appended, never replaced. Replacing is what orphaned the
                # earlier approval's future and hung its agent invisibly.
                #
                # The approval is recorded whatever state the node is in. An approval
                # is never dropped (see the arm above), and ``needs_you`` walks
                # ``pending`` rather than the state, so one that lands on a node
                # already reported finished is still answerable. Only the *state* is
                # withheld from a node whose end was declared: saying it waits on a
                # reviewer would be the revival this guard exists to stop, one arm
                # along.
                #
                # Defensive rather than measured. The gate emits ``ApprovalRequested``
                # synchronously on the PreToolUse hook path before it parks, and every
                # route to DONE needs the agent stopped or its stream closed, so the
                # driver has no ordering that reaches this branch in a final state.
                if rec.pending_by_id(intent.pending.id) is None:
                    nodes[intent.node_id] = rec.with_(
                        pending=rec.pending + (intent.pending,),
                        state=(
                            rec.state
                            if rec.state in _FINAL_STATES
                            else AgentState.AWAITING_APPROVAL
                        ),
                    )

        case ApprovalResolved():
            rec = nodes.get(intent.node_id)
            resolved = rec.pending_by_id(intent.pending_id) if rec is not None else None
            if rec is None or resolved is None:
                # Unknown or already settled: a double click, or a decision for an
                # approval that has since been cancelled. Both are normal.
                return snap, ()
            remaining = tuple(p for p in rec.pending if p.id != intent.pending_id)
            # Still parked if other calls from the same turn are outstanding. Moving
            # to RUNNING_TOOL here would hide them and re-create the bug this tuple
            # exists to fix, one layer up.
            #
            # A settled approval always leaves ``pending``, including on a node whose
            # end was declared -- otherwise the queue keeps a row for a decision
            # already made. The state does not move there: the two ways an approval
            # resolves after the end are the CLI cancelling the gate on its own
            # timeout and Bridge.stop rejecting every parked future at shutdown, and
            # both take the unapproved branch, which would otherwise report a
            # finished agent as thinking.
            if rec.state in _FINAL_STATES:
                state = rec.state
            elif remaining:
                state = AgentState.AWAITING_APPROVAL
            else:
                state = AgentState.RUNNING_TOOL if intent.approved else AgentState.THINKING
            nodes[intent.node_id] = rec.with_(pending=remaining, state=state)
            # The one instant the measurement, the writer and the work it is on are
            # all in hand. ``resolved`` leaves ``pending`` two lines up and its diff
            # is unrecoverable from any later snapshot.
            #
            # The arguments measured are the ones the operator approved: an edit
            # layered over the parked call, since edit-then-approve exists to correct
            # a wrong path (``driver._park``) and the original path would then name a
            # file nobody wrote. Merged rather than substituted, so an edit that
            # rewrites one key does not drop the rest.
            if intent.approved:
                owned = _claimed_tasks(tasks, intent.node_id)
                if len(owned) == 1:
                    #
                    # The drawable arguments, as the edit already is: a path measured
                    # here is kept in the ledger and drawn on the board.
                    args = (
                        {**resolved.args, **intent.edited_args}
                        if intent.edited_args is not None
                        else resolved.args
                    )
                    tasks[owned[0].id] = dataclasses.replace(
                        owned[0],
                        writes=owned[0].writes.plus(
                            approved_write(
                                resolved.tool_name,
                                args,
                                rec.cwd,
                                resolved.diff,
                                rec.session_base,
                            )
                        ),
                    )
                elif owned:
                    unattributed += 1

        case AgentFinished():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            # A hand-over end after a run's own end was already the operator's
            # close or cancel says nothing new, and is dropped whole. Only the
            # pool sends that order: ``SessionPool.close`` on a held successor
            # says the close at once, while the run handed over to it is still
            # unwinding to its own end. Taken, it would leave a closed session
            # reading as restarting for good (``Snapshot.restarting``), since
            # the successor it names was discarded. FAILED is not final, and
            # a failed run resumed over is a real hand-over.
            if intent.handed_over and rec.state in _FINAL_STATES and not rec.handed_over:
                return snap, ()
            nodes[intent.node_id] = rec.with_(
                state=intent.state,
                ended_at=intent.ended_at,
                error=intent.error,
                handed_over=intent.handed_over,
                pending=(),
            )

        case FailureAcknowledged():
            rec = nodes.get(intent.node_id)
            if rec is None:
                return snap, ()
            nodes[intent.node_id] = rec.with_(acknowledged=True)

        case AgentResumed():
            rec = nodes.get(intent.node_id)
            if rec is None:
                # A resume for a node we never had. Dropped rather than fabricated:
                # unlike ApprovalRequested, which invents a placeholder because an
                # orphaned approval hangs an agent, a resume carries no obligation
                # and a record built from it would have no history, no transcript
                # and a made-up parent.
                return snap, ()
            nodes[intent.node_id] = rec.with_(
                state=AgentState.THINKING,
                topic=intent.topic,
                # Only the liveness fields move. transcript, usage, started_at,
                # parent and depth are deliberately untouched -- rebuilding them is
                # exactly the defect this arm exists to prevent.
                ended_at=None,
                # A stale error on a node that is running again reads as a live
                # failure, and would keep it in needs_you as an unacknowledged one.
                error=None,
                acknowledged=False,
            )

        case AgentRemoved():
            if intent.node_id not in nodes:
                return snap, ()
            for nid in _subtree(snap, intent.node_id):
                nodes.pop(nid, None)
            reorder = True

        case ConcernPosted():
            # Filed even when the recipient is unknown to the store. A concern
            # addressed to a node that has not spawned yet is a real ordering, and
            # dropping it here would lose the operator's only view of a message the
            # sender believes it sent.
            #
            # A message between leads is filed only in the one shape a restore
            # places: between leads of two sessions (``model.peer_addressed``),
            # under a channel that is its link's name and with an ``re`` in the
            # concern-id shape (``_peer_fields_hold``). The bus sends one
            # through ``PeerSent`` and never here.
            posted = intent.concern
            if posted.is_peer and not (
                peer_addressed(posted.sender, posted.recipient)
                and _peer_fields_hold(posted.channel, posted.link, posted.re, channels)
            ):
                return snap, ()
            if intent.concern.id not in concerns:
                concerns[intent.concern.id] = intent.concern
                effects = _concern_wake(intent.concern)

        case BoardRead():
            # Answered from the pre-apply snapshot, which is the same view every
            # other arm reads and the one the effect is paired with. Nothing is
            # written, so there is no ordering question here -- but building the
            # rows from the dicts under construction would answer a question about
            # a world that does not exist until this function returns.
            effects = (
                BoardDelivered(
                    request_id=intent.request_id,
                    tasks=board_tasks(snap, intent.node_id[0]),
                    concerns=board_concerns(snap, intent.node_id[0]),
                    # The world the rows were projected from, for the bus's graph
                    # queries (``effects.BoardDelivered.snapshot``).
                    snapshot=snap,
                ),
            )

        case InboxRead():
            # Read from the pre-apply view, then mark. Withdrawn and
            # already-delivered concerns are excluded by inbox_of, so a second read
            # hands back nothing rather than re-delivering.
            waiting = snap.inbox_of(intent.node_id)
            for posted in waiting:
                concerns[posted.id] = dataclasses.replace(
                    posted, state=ConcernState.DELIVERED, delivered_at=intent.at
                )
            # What the reader sent to others that nothing will read is withdrawn as the
            # operator's ``ConcernWithdrawn`` does, so it is told once; mail to itself is read.
            lost = tuple(
                m
                for m in snap.concerns.values()
                if m.sender == intent.node_id
                and m.recipient != intent.node_id
                and not m.is_peer
                and m.state is ConcernState.POSTED
                and snap.cannot_read(m.recipient)
            )
            for m in lost:
                concerns[m.id] = dataclasses.replace(
                    m, state=ConcernState.WITHDRAWN, withdrawn_reason=""
                )
            # The delivered forms, not the posted ones: an operator may have edited
            # a body in flight, and the effect must carry what was actually handed
            # over or the transcript and the store will disagree about it.
            effects = (
                InboxDelivered(
                    request_id=intent.request_id,
                    concerns=tuple(concerns[posted.id] for posted in waiting),
                    undelivered=lost,
                ),
            )

        case PeerSent():
            # Routed here, through the live link, at the instant it is filed
            # (``intents.PeerSent``). The wake it owes the other lead is
            # ``_peer_waking``'s, decided over the built snapshot.
            route = snap.peer_route(intent.node_id, intent.channel)
            # Who a link that went live after the call reaches now, so the
            # refusal names the lead the sender may not have meant.
            now_on = None
            as_of_wall: float | None = None
            as_of_ref: str | None = None
            if not isinstance(route, PeerRefusal):
                if intent.concern_id in concerns:
                    route = PeerRefusal.ID_HELD
                else:
                    unsent = snap.peer_send_refusal(
                        route[0],
                        intent.called_at,
                        intent.re,
                        sender=intent.node_id,
                        supersedes=intent.supersedes,
                        quiet=intent.quiet,
                    )
                    if unsent is PeerRefusal.LINKED_AFTER:
                        now_on = peer_identity(snap, route[1][0])
                    if unsent is None and intent.as_of is not None:
                        as_of = snap.as_of_time(
                            intent.node_id, route[0], intent.as_of, intent.at, intent.wall_at
                        )
                        if isinstance(as_of, PeerRefusal):
                            unsent = as_of
                        else:
                            as_of_wall = as_of
                            as_of_ref = snap.as_of_reference(route[0], intent.as_of)
                    route = unsent or route
            if isinstance(route, PeerRefusal):
                return snap, (
                    PeerSettled(request_id=intent.request_id, refusal=route, recipient=now_on),
                )
            link, recipient = route
            concerns[intent.concern_id] = Concern(
                id=intent.concern_id,
                sender=intent.node_id,
                recipient=recipient,
                subject=intent.subject,
                body=intent.body,
                posted_at=intent.at,
                edited=intent.edited,
                channel=intent.channel,
                needs_answer=intent.needs_answer,
                re=intent.re,
                quiet=intent.quiet,
                link=link.id,
                basis=intent.basis,
                supersedes=intent.supersedes,
                status=intent.status,
                as_of=as_of_ref,
                as_of_wall=as_of_wall,
                source=intent.source,
                write=intent.write,
                contract=intent.contract,
            )
            cited = None if intent.re is None else snap.concerns.get(intent.re)
            effects = (
                PeerSettled(
                    request_id=intent.request_id,
                    recipient=peer_identity(snap, recipient[0]),
                    re_withdrawn=(
                        cited.delivered_at is not None
                        if cited is not None and cited.state is ConcernState.WITHDRAWN
                        else None
                    ),
                ),
            )

        case PeerInboxRead():
            # Read from the pre-apply view, then mark, as ``InboxRead`` does.
            view = peer_view(
                snap, intent.node_id, intent.channel, intent.at, now, intent.request_id
            )
            for posted in view.concerns or ():
                concerns[posted.id] = posted
            for gone in view.withdrawn:
                concerns[gone.id] = dataclasses.replace(gone, withdrawal_told=True)
            if intent.node_id[1] is None:
                lift_untold = _lifts_told(lift_untold, intent.node_id[0], None)
            effects = (view,)

        case PeerMailHanded():
            # What a push carried, now that the session took it (Decided 14):
            # each message still waiting is delivered, and one withdrawn since
            # it was written is given the delivery its withdrawal is told by
            # (``Snapshot.withdrawn_untold``). One the operator withdrew is
            # not marked delivered, so no log holds it and its lead is not
            # told its sender withdrew it; it is stamped as handed, in memory,
            # and told as the operator's.
            # Only the session's own mail on the link named is marked, and
            # only if its body is the one the push rendered: one edited since
            # stays posted and is pushed again. ``_peer_waking`` marks the rest.
            # One the operator withdrew is stamped whatever its body now is:
            # it is never pushed again, and its lead was handed some version.
            for carried in intent.carried:
                rendered = dict(zip(carried.messages, carried.digests, strict=False))
                for cid in carried.messages:
                    handed_was = concerns.get(cid)
                    if (
                        _mail_to(handed_was, carried.link_id, intent.session_id)
                        and (
                            handed_was.withdrawn_by_operator
                            or rendered.get(cid, hash(handed_was.body)) == hash(handed_was.body)
                        )
                        and handed_was.delivered_at is None
                        and handed_was.state
                        in (
                            ConcernState.POSTED,
                            ConcernState.WITHDRAWN,
                        )
                    ):
                        if handed_was.withdrawn_by_operator:
                            concerns[cid] = dataclasses.replace(
                                handed_was, handed_after_withdrawal_at=now
                            )
                            continue
                        concerns[cid] = dataclasses.replace(
                            handed_was,
                            state=(
                                ConcernState.DELIVERED
                                if handed_was.state is ConcernState.POSTED
                                else handed_was.state
                            ),
                            delivered_at=now,
                        )
                for cid in carried.withdrawn:
                    if _mail_to(told_was := concerns.get(cid), carried.link_id, intent.session_id):
                        concerns[cid] = dataclasses.replace(told_was, withdrawal_told=True)
                lifted = snap.pauses.get(carried.link_id)
                if lifted is not None and lifted.set_at == carried.lifted:
                    lift_untold = _lifts_told(lift_untold, intent.session_id, {carried.link_id})

        case ConcernEdited():
            c = concerns.get(intent.concern_id)
            if c is not None and c.state is ConcernState.POSTED:
                concerns[intent.concern_id] = dataclasses.replace(c, body=intent.body, edited=True)

        case ConcernWithdrawn():
            # The operator's stops a concern still waiting and nothing else, and
            # is answered to nobody. An agent's is its sender's, as
            # ``_message_withdrawal_refusal`` rules it, and only a peer message
            # when the tool asked (``peer_only``). The reason is kept as "" when
            # none was given, so a reader tells it from one a restore did not
            # keep (``Concern.withdrawn_reason``).
            c = concerns.get(intent.concern_id)
            reason = intent.reason or ""
            if intent.node_id is None:
                if c is not None and c.state is ConcernState.POSTED:
                    concerns[intent.concern_id] = dataclasses.replace(
                        c,
                        state=ConcernState.WITHDRAWN,
                        withdrawn_reason=reason,
                        withdrawn_by_operator=True,
                    )
            else:
                stays = _message_withdrawal_refusal(snap, intent.node_id, c)
                if stays is None and intent.peer_only and c is not None and not c.is_peer:
                    stays = PeerWithdrawRefusal.TEAM_MAIL
                if stays is None and c is not None:
                    concerns[intent.concern_id] = dataclasses.replace(
                        c, state=ConcernState.WITHDRAWN, withdrawn_reason=reason
                    )
                    after = dataclasses.replace(snap, concerns=MappingProxyType(concerns))
                    settled = _withdraw_settled(snap, after, intent.request_id or "", c)
                else:
                    settled = PeerWithdrawSettled(request_id=intent.request_id or "", refusal=stays)
                if intent.request_id is not None:
                    effects = (settled,)

        case TaskAmended():
            # Amends, never creates. A typo in a task id would otherwise put an
            # untitled, undeclared, unclaimable row on the board -- and it would be
            # indistinguishable from a real task nobody had got to yet.
            #
            # The claim is deliberately left alone. The worker holding this task is
            # the reader the amendment is *for*, so unclaiming to force a re-read
            # would take the work away from the one participant already doing it,
            # and `release_task` exists for the operator who actually wants that.
            #
            # A COMPLETED task is amended like any other. Its result keeps naming
            # the version it was written against (`Task.completed_version`), so
            # what a later reader has is a specification that moved on from what
            # was built, with both texts still there to compare.
            #
            # `released_by` is cleared, which is the one thing here that is not
            # simply left alone. An agent that gave this task back declined the
            # specification it was holding, and an amendment replaces exactly that
            # -- so the refusal it recorded was about an offer that no longer
            # exists, and continuing to skip the task on a bare claim would hold a
            # decision against a spec nobody can now read. It is also the only way
            # a task every agent has declined comes back into circulation without
            # somebody naming its id.
            #
            # The basis goes with the text it described, so it is replaced exactly
            # when that text is: the amender's own, which for the operator is
            # none. A marker left standing would be the previous author vouching
            # for words it did not write. An amendment carrying the specification
            # as it stands replaced none of them -- the editor always sends the
            # box, touched or not -- so the marker its author gave stays, and one
            # the amender sent with it is about no text of the amender's. An
            # amendment that carries no text at all is the same case, decided
            # against the text as it stands when this is applied.
            #
            # The property is replaced only when the amendment carries one. It is
            # the sentence the work is held to, the operator approved it at the
            # declaration, and rewriting the paragraph beside it does not withdraw
            # it; an amendment that means to change or remove it says so.
            #
            # A version is added only when the specification changed, text or
            # property. `claimed_version` is not touched: it is what the holder
            # was handed, and an amendment hands nobody anything.
            amended = tasks.get(intent.task_id)
            refused = (
                TaskRefusal.NO_SUCH_TASK
                if amended is None
                else _amender_refusal(amended, intent.node_id)
            )
            if amended is not None and refused is None:
                held_to = (
                    amended.property
                    if intent.property is None
                    else normalised_property(intent.property)
                )
                text = amended.detail if intent.detail is None else intent.detail
                reworded = text != amended.detail
                history = amended.superseded
                if reworded or held_to != amended.property:
                    history += (
                        TaskVersion(
                            detail=amended.detail,
                            property=amended.property,
                            basis=amended.basis,
                            replaced_at=now if intent.at is None else intent.at,
                            replaced_by=intent.node_id,
                        ),
                    )
                tasks[intent.task_id] = dataclasses.replace(
                    amended,
                    detail=text,
                    released_by=(),
                    basis=intent.basis if reworded else amended.basis,
                    property=held_to,
                    superseded=history,
                )
            effects = _settled(intent.request_id, refused)

        case TaskVersionHanded():
            # Only forward, only to a version the task has had, and only for the
            # node that holds it open: the stamp is a statement about that agent.
            # Versions count from 1, so a claim that recorded none bounds this
            # from below exactly as one that recorded the first does.
            shown = tasks.get(intent.task_id)
            if (
                shown is not None
                and shown.state is TaskState.CLAIMED
                and shown.claimed_by == intent.node_id
                and (shown.claimed_version or 1) <= intent.version <= shown.version
            ):
                tasks[intent.task_id] = dataclasses.replace(shown, claimed_version=intent.version)

        case TaskDeclared():
            # Who declared it comes from the intent, never from the record
            # handed in: the intent's node_id is the sender the gate
            # authenticated, and a declared_by a caller set on the Task is not
            # evidence of anything. Stamping unconditionally leaves one writer
            # for the field rather than two that have to agree.
            #
            # Touches are normalised here for the same reason: the overlap
            # check compares them, so a caller that could supply its own
            # spelling could evade the check by writing `./x.py`.
            #
            # A result is blanked on the same grounds as the declarer is
            # stamped: it is the claimer's account of finished work, a task
            # being declared has neither, and the completion arm is its one
            # writer. What that account left unrun goes with it.
            #
            # So is everything else an arm other than this one writes: the
            # state and the claimer, the completion stamp, who declined it and
            # when, the writes measured against it, and whether it was closed
            # or withdrawn and how that is attributed. A declaration is a
            # task nobody has touched, whatever the record handed in says.
            #
            # The property is put on one line here so every reader is handed
            # the same spelling whichever caller built the record.
            #
            # The refusal is asked of this same value. A cycle is looked for on
            # the declarer's board, and a gate's writers are read from touches
            # and state, so a check of the record as handed in would count a
            # touch of "." as a write, or pass a task said to be COMPLETED that
            # then lands PENDING inside a loop.
            requested = _as_asked(intent.task, launch_dir(snap, intent.node_id))
            landed = dataclasses.replace(
                requested,
                declared_by=intent.node_id,
                touches=normalised_touches(requested.touches),
                result="",
                result_basis=None,
                not_run=None,
                state=TaskState.PENDING,
                claimed_by=None,
                completed_at=None,
                released_by=(),
                released_at=None,
                writes=ApprovedWrites(),
                property=normalised_property(requested.property),
                superseded=(),
                claimed_version=None,
                held_by=(),
                closed_by_operator=False,
                withdrawn=False,
                withdrawn_by_lead=False,
                withdrawal_edited=False,
            )
            refused, cycle = _declaration_refusal(tasks, landed)
            auto: tuple[TaskId, ...] = ()
            behind: tuple[TaskId, ...] = ()
            if refused is None:
                # A dependency may name a task that is not declared yet, so an
                # overlapping task can already be waiting on this one. Queueing
                # this one behind it would leave both unclaimable for good, and
                # the order between them is already settled: this one first.
                overlapping = _auto_depends(tasks, landed)
                behind = _already_behind(tasks, landed, overlapping)
                auto = tuple(dep for dep in overlapping if dep not in behind)
                if auto:
                    landed = dataclasses.replace(landed, depends_on=(*landed.depends_on, *auto))
                tasks[landed.id] = landed
            held_off_fleet: str | None = None
            if refused is TaskRefusal.DUPLICATE_ID:
                holder = tasks[intent.task.id].declared_by
                if holder is not None and snap.off_fleet(holder[0]):
                    held_off_fleet = holder[0]
            effects = _settled(intent.request_id, refused, auto, behind, held_off_fleet, cycle)

        case TaskClaimRequested():
            # The claimer's own session, taken from the sender the gate
            # authenticated rather than from anything the model can set.
            won, turned_away = _pick_claim(tasks, intent.task_id, intent.node_id)
            if won is not None:
                # The version is stamped with the claim because the reply to this
                # intent is where the claimer is handed the specification, and
                # nothing later can say which one that was.
                holders = won.held_by
                if intent.node_id not in holders:
                    holders += (intent.node_id,)
                won = dataclasses.replace(
                    won,
                    state=TaskState.CLAIMED,
                    claimed_by=intent.node_id,
                    claimed_version=won.version,
                    held_by=holders,
                )
                tasks[won.id] = won
            # Emitted on both outcomes. A claim that found nothing must still be
            # answered, or the asking agent stays parked on a future forever over
            # an empty board -- which is the failure the whole effect channel
            # exists to make unstateable. A claim that won nothing says why,
            # because the reply is the only place the reducer's reason can go.
            effects = (ClaimSettled(request_id=intent.request_id, task=won, refusal=turned_away),)

        case TaskCompleted():
            # Guarded on the claimer so a stale completion from a worker that
            # released the task cannot finish it out from under its new owner.
            refused = _ownership_refusal(tasks, intent.task_id, intent.node_id)
            if refused is None:
                # The result is written here and by no other arm, under the same
                # guard as the state: it is the claimer's account, so it is taken
                # only from the node the guard has just established is the claimer.
                #
                # Blank is decided here, for whichever caller built the intent: a
                # result of nothing but whitespace is no result, and a list of
                # nothing but whitespace names nothing. Every reader tests these
                # two for truth, so a kept blank would be a heading over nothing
                # -- and, for the list, a row moved out of "unstated" by a claimer
                # that stated nothing.
                result = intent.result if intent.result.strip() else ""
                listed = intent.not_run is not None and bool(intent.not_run.strip())
                tasks[intent.task_id] = dataclasses.replace(
                    tasks[intent.task_id],
                    state=TaskState.COMPLETED,
                    completed_at=intent.at,
                    result=result,
                    # Kept only beside a result. A completion that reported
                    # nothing has no text for a standing to qualify.
                    result_basis=intent.basis if result else None,
                    # A stated "nothing was left unrun" is the empty string exactly
                    # and is about what the result names, so with no result it is
                    # dropped to unsaid. Text naming what was not run stands on its
                    # own and is kept.
                    not_run=(
                        intent.not_run if listed or (intent.not_run == "" and result) else None
                    ),
                )
            effects = _settled(intent.request_id, refused)

        case TaskReleased():
            refused = _ownership_refusal(tasks, intent.task_id, intent.node_id)
            # The one release that is not its holder's: a session's root giving
            # back a task whose holder is of an earlier run (``_may_reclaim``). Asked here and
            # not inside ``_ownership_refusal``, which the completion arm shares:
            # there it would let the root finish a gone holder's task, and the
            # row would carry the root's result under the holder's name. Deleting
            # these two lines is the whole of withdrawing it.
            if refused is TaskRefusal.NOT_YOURS and _may_reclaim(snap, intent):
                refused = None
            if refused is None:
                released = tasks[intent.task_id]
                # Recorded here because this arm is the only thing that knows both
                # the task and who is giving it back -- `claimed_by` is cleared on
                # the same line. Appended only if new, so an agent that claims and
                # releases the same task twice leaves one entry; see the field.
                #
                # On a reclaim that is the root and not the holder: the root is
                # the agent a bare claim would otherwise hand the task straight
                # back to, and the holder declined nothing.
                declined = released.released_by
                if intent.node_id not in declined:
                    declined += (intent.node_id,)
                tasks[intent.task_id] = dataclasses.replace(
                    released,
                    state=TaskState.PENDING,
                    claimed_by=None,
                    claimed_version=None,
                    released_by=declined,
                    # The emitter's clock when it gave one, so the stamp orders
                    # against a digest mark taken on the same clock in the same
                    # frame. The frame clock otherwise.
                    released_at=now if intent.at is None else intent.at,
                )
            effects = _settled(intent.request_id, refused)

        case TaskClosed():
            # No guard on who: the intent cannot name an agent
            # (``TaskClosed.node_id``). A finished task is left exactly as it is,
            # so a close cannot replace a claimer's result or an earlier close's
            # reason.
            #
            # A reason over the bound is not a close. Not cut either: the reason is
            # the task's result and what its holder is told, as typed or not at
            # all, and the box that sends this refuses a longer one first.
            closing = tasks.get(intent.task_id)
            if closing is None or closing.state is TaskState.COMPLETED:
                return snap, ()
            if len(intent.reason) > MAX_CLOSE_REASON_CHARS:
                return snap, ()
            closed_at = now if intent.at is None else intent.at
            tasks[intent.task_id] = dataclasses.replace(
                closing,
                state=TaskState.COMPLETED,
                completed_at=closed_at,
                result=closing_result(intent.reason),
                result_basis=None,
                not_run=None,
                # Nobody's completion, so nobody's row: a holder kept here would
                # be shown as the author of the operator's words, and
                # ``completed_version`` would name a text they were written
                # against. ``held_by`` still has the holder.
                claimed_by=None,
                claimed_version=None,
                closed_by_operator=True,
            )
            if closing.claimed_by is not None:
                # The holder is told, and by mail because that is the one thing
                # here a working agent comes to read: nothing in this arm, or
                # anywhere, stops it, and the row no longer names it. Filed as a
                # concern like any other, so it is delivered by ``InboxRead``,
                # shown on the board and written to the log.
                notice = closing_notice(closing, closing.claimed_by, intent.reason, closed_at)
                concerns.setdefault(notice.id, notice)

        case TaskWithdrawn():
            # The close's shape, under the declarer's guard instead of the
            # operator's construction. COMPLETED is what lets go of every task
            # waiting on this one: ``Task.blocked_on`` reads states, so there is
            # nothing else to update.
            #
            # The holder is dropped from the row as a close drops it, and for the
            # same reason: the declarer's words under a holder's name would be read
            # as the holder's completion. Its own later completion is refused
            # (``_ownership_refusal``), and ``held_by`` still has it.
            withdrawing = tasks.get(intent.task_id)
            refused = (
                TaskRefusal.NO_SUCH_TASK
                if withdrawing is None
                else _withdrawer_refusal(snap, withdrawing, intent.node_id, intent.reason)
            )
            if withdrawing is not None and refused is None:
                withdrawn_at = now if intent.at is None else intent.at
                # Past the guard, a withdrawer that is not the declarer is the
                # root standing in for one that stopped.
                by_lead = intent.node_id != withdrawing.declared_by
                tasks[intent.task_id] = dataclasses.replace(
                    withdrawing,
                    state=TaskState.COMPLETED,
                    completed_at=withdrawn_at,
                    result=withdrawal_result(intent.reason, by_lead, intent.edited),
                    result_basis=None,
                    not_run=None,
                    claimed_by=None,
                    claimed_version=None,
                    withdrawn=True,
                    withdrawn_by_lead=by_lead,
                    withdrawal_edited=intent.edited,
                )
                if withdrawing.claimed_by is not None:
                    # Told for the reason a close tells its holder: the files the
                    # task named are released while the holder may still be
                    # writing them, and the row no longer names it.
                    notice = withdrawal_notice(
                        withdrawing.id,
                        intent.node_id,
                        withdrawing.claimed_by,
                        intent.reason,
                        withdrawn_at,
                        by_lead,
                        intent.edited,
                    )
                    concerns.setdefault(notice.id, notice)
            effects = _settled(intent.request_id, refused)

        case DigestRead():
            # Projected from the pre-apply snapshot and from the asker's previous
            # mark, then the mark moves: the reply is the round that ends at this
            # read, and the next read starts where this one stopped. One arm for
            # the reason ``InboxRead`` is one.
            #
            # An asker with no record gets the whole session and leaves no mark,
            # since there is no record to keep one on. Nothing in the application
            # produces that -- a node that can call a bus tool was spawned -- so
            # it is the honest answer to a state only a test builds.
            asker = nodes.get(intent.node_id)
            effects = (
                DigestDelivered(
                    request_id=intent.request_id,
                    digest=digest(
                        snap, intent.node_id[0], None if asker is None else asker.digest_read_at
                    ),
                ),
            )
            if asker is not None:
                nodes[intent.node_id] = asker.with_(digest_read_at=intent.at)

        case BoardRestored():
            placed = _restored(snap, intent)
            if placed is None:
                return snap, ()
            tasks, concerns, decisions, restores = placed

        case DecisionRaised():
            unfiled = _raise_refusal(snap, intent)
            if unfiled is None:
                # Everything an arm other than this one writes is set here and
                # not read off the record handed in, as ``TaskDeclared`` does: the
                # asker is the node the gate authenticated, and a decision being
                # raised has no outcome and has been delivered to nobody. The
                # link is the live one the name resolves to now, which
                # ``_raise_refusal`` has just found joins the asker's session.
                raised_over = None if intent.channel is None else snap.live_channel(intent.channel)
                decisions = _filed(
                    decisions,
                    dataclasses.replace(
                        intent.decision,
                        asker=intent.node_id,
                        raised_at=now if intent.at is None else intent.at,
                        outcome=None,
                        first_delivered_at=None,
                        channel=None if raised_over is None else raised_over.name,
                        link=None if raised_over is None else raised_over.id,
                    ),
                )
            effects = _decision_settled(
                intent.request_id,
                unfiled,
                (
                    _link_peer(snap, intent.node_id[0], intent.channel)
                    if unfiled in (None, DecisionRefusal.LINKED_AFTER)
                    else None
                ),
            )

        case DecisionAnswered():
            ended = _ended_by_operator(
                decisions,
                intent,
                Answered(text=intent.answer, at=now if intent.at is None else intent.at),
            )
            if ended is None:
                return snap, ()
            decisions = ended
            effects = _decided(snap, decisions[intent.decision_id], WakeReason.DECISION_ANSWERED)

        case DecisionDismissed():
            ended = _ended_by_operator(
                decisions, intent, Dismissed(at=now if intent.at is None else intent.at)
            )
            if ended is None:
                return snap, ()
            decisions = ended
            effects = _decided(snap, decisions[intent.decision_id], WakeReason.DECISION_DISMISSED)

        case DecisionWithdrawn():
            kept = _withdrawal_refusal(decisions, intent)
            if kept is None:
                decisions = _filed(
                    decisions,
                    dataclasses.replace(
                        decisions[intent.decision_id],
                        outcome=Withdrawn(
                            at=now if intent.at is None else intent.at, reason=intent.reason
                        ),
                    ),
                )
            effects = _decision_settled(intent.request_id, kept)

        case DecisionsRead():
            # Answered from the pre-apply view, then marked, as ``InboxRead`` is.
            # The mark is a stamp and not a state: every later read is handed the
            # same records, so a reply that never reached the model costs the
            # asker nothing but a second call.
            #
            # Marked: the one decision the read named, and only when the reader
            # raised it, or is its session's lead and the sub-agent that raised
            # it can no longer run (``_read_by_whom_it_reaches``). That is the
            # one reply an answer is in. A list shows no answer, and the root
            # reading the answer of a sub-agent that can still read it is not
            # that sub-agent being handed it.
            named = decisions.get(intent.decision_id) if intent.decision_id is not None else None
            if (
                named is not None
                and _read_by_whom_it_reaches(snap, named.asker, intent.node_id)
                and isinstance(named.outcome, Answered | Dismissed)
                and named.first_delivered_at is None
            ):
                decisions = _filed(
                    decisions, dataclasses.replace(named, first_delivered_at=intent.at)
                )
            readable = snap.decisions_readable_by(intent.node_id)
            effects = (
                DecisionsDelivered(
                    request_id=intent.request_id,
                    decisions=readable,
                    peers=tuple(
                        peer_identity(snap, session)
                        for session in dict.fromkeys(
                            d.session_id
                            for d in readable
                            if d.channel is not None and d.session_id != intent.node_id[0]
                        )
                    ),
                ),
            )

        case CommandRequested():
            unasked = _request_refusal(snap, intent)
            if unasked is None:
                # Built again from the id and the texts and from nothing
                # else on the record handed in: the asker is the node the gate
                # authenticated, and a command being asked has no run, no stop,
                # no end, and has been delivered to nobody.
                commands = _with_command(
                    commands,
                    Command(
                        id=intent.command.id,
                        asker=intent.node_id,
                        asked=intent.command.asked,
                        reason=intent.command.reason,
                        expects=intent.command.expects,
                        asked_at=intent.at,
                        writes=intent.command.writes,
                        undo=intent.command.undo,
                        scripts=intent.command.scripts,
                    ),
                )
            effects = _command_settled(intent.request_id, intent.command.id, unasked)

        case CommandApproved():
            approved = _approved(snap, intent)
            if approved is None:
                return snap, ()
            commands = _with_command(commands, approved)
            effects = (CommandToRun(command=approved),)

        case GrantsArmed():
            armed = _armed(snap, intent)
            if armed is None:
                return snap, ()
            nodes[armed.node_id] = armed

        case CommandGrantedRun():
            granted = _granted_run(snap, intent)
            if isinstance(granted, tuple):
                started, effects = granted
                commands = _with_command(commands, started)
            else:
                effects = _command_settled(intent.request_id, intent.command.id, granted)

        case CommandRefused():
            asked = commands.get(intent.command_id)
            if (
                intent.node_id is not None
                or asked is None
                or asked.state is not CommandState.ASKED
                or len(intent.reason) > MAX_COMMAND_REFUSAL_CHARS
            ):
                return snap, ()
            turned_down = _closed(asked, End(outcome=Refused(reason=intent.reason), at=intent.at))
            if turned_down is None:
                return snap, ()
            commands = _with_command(commands, turned_down)
            # A refusal ends the command as surely as a run does, and its asker
            # is waiting on it the same way.
            effects = _woken(asked.asker, WakeReason.COMMAND_ENDED, intent.command_id)

        case CommandWithdrawn():
            kept_open = _command_withdrawal_refusal(commands, intent)
            if kept_open is None:
                taken_back = _closed(
                    commands[intent.command_id],
                    End(outcome=CommandTakenBack(intent.reason), at=intent.at),
                )
                if taken_back is None:
                    return snap, ()
                commands = _with_command(commands, taken_back)
            effects = _command_settled(intent.request_id, intent.command_id, kept_open)

        case CommandReviewed():
            reviewed = _reviewed(commands, intent)
            if isinstance(reviewed, Command):
                commands = _with_command(commands, reviewed)
                refusal = None
            else:
                refusal = reviewed
            effects = _command_settled(intent.request_id, intent.command_id, refusal)

        case CommandStopAsked():
            running = commands.get(intent.command_id)
            if (
                intent.node_id is not None
                or running is None
                or running.state is not CommandState.RUNNING
            ):
                return snap, ()
            effects = (CommandToStop(command_id=running.id),)
            if running.stop_asked_at is not None:
                # The first asking is the one recorded. The order is given
                # again: a kill is safe to repeat, and the operator pressing
                # twice is the operator not having seen it end.
                return snap, effects
            commands = _with_command(
                commands, dataclasses.replace(running, stop_asked_at=intent.at)
            )

        case CommandEnded():
            running = commands.get(intent.command_id)
            if intent.node_id is not None or running is None:
                return snap, ()
            # A running command ends, once. The one end that is replaced is
            # that of a command left running unsupervised, by another account
            # of the same kind: it was looked for again and found, or found
            # gone, or the operator released its session. Nothing else is said
            # twice about a command.
            looked_again = running.unsupervised is not None and isinstance(
                intent.end.outcome, EndUnknown
            )
            # A release lets go of what a survivor held, so only a command
            # found running unsupervised can be released.
            if (
                isinstance(intent.end.outcome, EndUnknown)
                and intent.end.outcome.released is not None
                and running.unsupervised is None
            ):
                return snap, ()
            if running.state is not CommandState.RUNNING and not looked_again:
                return snap, ()
            over = _closed(running, intent.end)
            if over is None or over == running:
                return snap, ()
            commands = _with_command(commands, over)
            # Woken once, when the command ends. Another account of an end
            # already given (``looked_again``) says nothing new to the asker.
            if running.state is CommandState.RUNNING:
                effects = _woken(running.asker, WakeReason.COMMAND_ENDED, intent.command_id)

        case CommandsRead():
            # Answered from the pre-apply view, then marked, as ``DecisionsRead``
            # is, and marked on the same terms: the one command the read named,
            # when it has ended and the reader asked for it, or is its session's
            # lead and its asker can no longer run (``_read_by_whom_it_reaches``).
            read = commands.get(intent.command_id) if intent.command_id is not None else None
            stamped: str | None = None
            if (
                read is not None
                and _read_by_whom_it_reaches(snap, read.asker, intent.node_id)
                and read.state is CommandState.ENDED
                and read.first_delivered_at is None
            ):
                commands = _with_command(
                    commands, dataclasses.replace(read, first_delivered_at=intent.at)
                )
                stamped = read.id
            effects = (
                CommandsDelivered(
                    request_id=intent.request_id,
                    commands=snap.commands_readable_by(intent.node_id),
                    marked=stamped,
                ),
            )

        case CommandsRestored():
            placed_commands = _with_restored(commands, intent)
            if placed_commands is None:
                return snap, ()
            commands = placed_commands

        case SessionRecalled():
            # Never over anything. A record under the id -- the root's, or a
            # sub-agent's that reached the store ahead of it -- is something
            # this process saw, and the file's account does not replace it.
            #
            # Nor where a decision or a command is open under the id with no
            # record to its name: somebody asked it, and a record built here
            # would be owed for at once and so not be a recalled one.
            #
            # Its abandoned calls are placed either way: an abandoned call
            # always reaches the operator, card or none.
            restored = _restored_abandoned(abandoned, intent)
            if (
                any(nid[0] == intent.session_id for nid in nodes)
                or any(d.is_open and d.session_id == intent.session_id for d in decisions.values())
                or snap.commands_awaiting(intent.session_id)
            ):
                if restored is abandoned:
                    return snap, ()
                abandoned = restored
            else:
                abandoned = restored
                recalled_root: NodeId = (intent.session_id, None)
                nodes[recalled_root] = AgentRecord(
                    node_id=recalled_root,
                    parent=None,
                    depth=0,
                    # DONE and not FAILED whatever the file says of how it ended:
                    # FAILED owes the operator a row and a status update revives it,
                    # and neither is true of a session with no process.
                    state=AgentState.DONE,
                    topic=RECALLED_TOPIC,
                    task=intent.task,
                    model=intent.model,
                    template=intent.template,
                    brief=intent.brief,
                    cwd=intent.cwd,
                    session_base=intent.session_base,
                    effort=intent.effort,
                    recalled=intent.recalled,
                )
                reorder = True

        case SessionDetached():
            unmoved = snap.detach_refusal(intent.session_id)
            effects = (
                SessionDetachSettled(
                    request_id=intent.request_id,
                    session_id=intent.session_id,
                    refusal=unmoved,
                ),
            )
            leaving = nodes.get((intent.session_id, None))
            if unmoved is not None or leaving is None or leaving.detached:
                return snap, effects
            nodes[leaving.node_id] = leaving.with_(detached=True)

        case FailedSessionClosed():
            failed = nodes.get(intent.node_id)
            if (
                intent.run_held
                or failed is None
                or intent.node_id[1] is not None
                or failed.state is not AgentState.FAILED
            ):
                return snap, ()
            # What ``AgentFinished`` makes of a close the pool reports, less the
            # time: the session ended when it failed. Closing it is also the
            # dismissal of its failure, as it is there. No approval can be
            # parked on it to be dropped: a node enters FAILED with ``pending``
            # cleared and leaves it when one arrives (``_needs_you``).
            nodes[intent.node_id] = failed.with_(
                state=AgentState.DONE, error=None, acknowledged=True
            )

        case ChannelLinked():
            if snap.link_refusal(intent.channel_id, intent.name, intent.members):
                return snap, ()
            channels = MappingProxyType(
                {
                    **channels,
                    intent.channel_id: Channel(
                        id=intent.channel_id,
                        name=intent.name,
                        members=intent.members,
                        charter=intent.charter,
                        created_at=intent.at,
                    ),
                }
            )
            # Never later than the apply: a launch's link is dated from its
            # session's announce, before that session could make a call.
            since = now if intent.in_force_from is None else min(now, intent.in_force_from)
            channel_since = MappingProxyType({**channel_since, intent.channel_id: since})

        case ChannelClosed():
            open_ = channels.get(intent.channel_id)
            if open_ is None or not open_.live:
                return snap, ()
            channels = MappingProxyType(
                {**channels, open_.id: dataclasses.replace(open_, closed_at=intent.at)}
            )

        case LinkCharterEdited():
            edited = channels.get(intent.channel_id)
            if (
                intent.node_id is not None
                or edited is None
                or not edited.live
                or edited.charter == intent.charter
                or not math.isfinite(intent.at)
            ):
                return snap, ()
            channels = MappingProxyType(
                {
                    **channels,
                    edited.id: dataclasses.replace(
                        edited,
                        charter=intent.charter,
                        charter_edits=(*edited.charter_edits, intent.at),
                    ),
                }
            )

        case LinkPaused():
            setter = _pause_party(snap, intent.channel_id, intent.node_id)
            if (
                setter is None
                or not intent.trigger.strip()
                or len(intent.trigger) > MAX_PAUSE_TEXT_CHARS
                or len(intent.left_behind) > MAX_PAUSE_TEXT_CHARS
                or not math.isfinite(intent.check_in)
                or not math.isfinite(intent.at)
            ):
                return snap, ()
            pause = Pause(
                paused=intent.paused,
                trigger=intent.trigger,
                owner=intent.owner,
                check_in=intent.check_in,
                left_behind=intent.left_behind,
                set_by=setter,
                set_at=intent.at,
            )
            if not pause.fits(channels[intent.channel_id].members):
                return snap, ()
            pauses = MappingProxyType({**pauses, intent.channel_id: pause})
            # A pause set again supersedes a lift not yet told: the reads now
            # carry the pause in force.
            if intent.channel_id in lift_untold:
                lift_untold = MappingProxyType(
                    {k: v for k, v in lift_untold.items() if k != intent.channel_id}
                )

        case LinkPauseLifted():
            lifter = _pause_party(snap, intent.channel_id, intent.node_id)
            in_force = snap.pause_on(intent.channel_id)
            if lifter is None or in_force is None or not math.isfinite(intent.at):
                return snap, ()
            lifted = dataclasses.replace(in_force, lifted=Lift(lifter, intent.at))
            pauses = MappingProxyType({**pauses, intent.channel_id: lifted})
            # Told to both members, the lifter's lead too, on each one's next
            # read (R11), which lets it go: ``Snapshot.lifts_untold_to``.
            lift_untold = MappingProxyType(
                {**lift_untold, intent.channel_id: channels[intent.channel_id].members}
            )

        case ChannelsRestored():
            unheld = {c.id: c for c in intent.channels if c.id not in channels}
            # Link mail is placed only beside a card: a message between two
            # sessions with no root here would hold ids nothing can show
            # (planning/2026-11-20-a-link-owns-its-conversation.md, R5). An id
            # the store holds is left as it is, so the same message twice, or
            # one the session has since sent again, changes nothing.
            #
            # A message on a link the store holds is placed only between that
            # link's two members: ``send_to_peer`` sends nothing else, so one
            # naming another party is a record no writer made. Mail of a link the
            # store does not hold (withheld at startup, ``app._read_conversations``)
            # has no members here to be asked of; the shell drops a non-member's
            # there, against the link's log.
            after_links = {**channels, **unheld}
            arrived = {
                m.id: m
                for m in intent.messages
                if m.is_peer
                and m.id not in concerns
                and ((m.sender[0], None) in nodes or (m.recipient[0], None) in nodes)
                and peer_addressed(m.sender, m.recipient)
                and _peer_fields_hold(m.channel, m.link, m.re, after_links)
                and (
                    m.link is None
                    or m.link not in after_links
                    or {m.sender[0], m.recipient[0]} <= after_links[m.link].members
                )
            }
            # A pause this run set is newer than the log's at startup, and one
            # the link's members cannot hold was not written by a store.
            paused = {
                cid: p
                for cid, p in intent.pauses
                if cid in after_links and cid not in pauses and p.fits(after_links[cid].members)
            }
            with_contracts = _contracts_placed(
                contracts,
                ((cid, held) for cid, held in intent.contracts if cid in after_links),
            )
            # A lift still to be told, from the told log, only while the
            # pause the link holds now is the one it lifted: a pause set again
            # since supersedes it, as in a run. One this run set is its own.
            after_pauses = {**pauses, **paused}
            lifts = {
                cid: members & after_links[cid].members
                for cid, set_at, members in intent.lifts
                if cid in after_links
                and cid not in lift_untold
                and (p := after_pauses.get(cid)) is not None
                and p.lifted is not None
                and p.set_at == set_at
                and members & after_links[cid].members
            }
            # A check-in told, the leads still to be told of a close and the
            # stops still to be told are waking's to take (``store.waking``),
            # which an early return would never reach.
            if (
                not unheld
                and not arrived
                and not paused
                and not lifts
                and not intent.untold
                and not intent.checked_in
                and not intent.stopped
                and with_contracts is contracts
            ):
                return snap, ()
            concerns.update(arrived)
            contracts = with_contracts
            if paused:
                pauses = MappingProxyType({**pauses, **paused})
            if lifts:
                lift_untold = MappingProxyType({**lift_untold, **lifts})
            if unheld:
                channels = MappingProxyType({**channels, **unheld})
                channel_since = MappingProxyType({**channel_since, **{cid: now for cid in unheld}})

        case LinkSwept():
            # A link the store already holds is its own to tell of: closed in
            # this run, its close told its leads (``ChannelClosed``). Who is to
            # be told of one held here first is waking's (``store.waking``).
            swept = intent.channel
            if swept.live or swept.id in channels:
                return snap, ()
            channels = MappingProxyType({**channels, swept.id: swept})
            channel_since = MappingProxyType({**channel_since, swept.id: now})

        case ContractsRead():
            if intent.channel_id not in channels:
                return snap, ()
            with_contracts = _contracts_placed(contracts, ((intent.channel_id, intent.contracts),))
            if with_contracts is contracts:
                return snap, ()
            contracts = with_contracts

        case (
            SessionSettled()
            | PeerWakeSent()
            | DecisionWakeSent()
            | LinkCheckInDue()
            | LinkWaitDue()
        ):
            # Nothing of the world moves: what each does to waking is
            # ``_peer_waking``'s, below, and a due check-in's row is derived
            # from what it marks there (``_owing_check_ins``).
            pass

        case PeerQuestionAged():
            # Kept only while the question is owed an answer: ``_owing_peer_mail``
            # drops it otherwise, so an answer that crossed this word wins.
            questions_aged = questions_aged | {intent.concern_id}

        case ParkAbandoned():
            # Before the ``ApprovalResolved`` that clears the row, so the row
            # filed is the one the queue showed (``_abandoned``). Filed whatever
            # state the node is in, and for a node the store no longer holds:
            # an abandoned call always reaches the operator.
            abandoned = _abandoned(snap, abandoned, intent, now)

        case AbandonedCallAcknowledged():
            abandoned = tuple(c for c in abandoned if c.approval.id != intent.pending_id)

        case HeldMailDismissed():
            # Kept only while the mail is held (``_owing_peer_mail``).
            held_dismissed = held_dismissed | intent.concerns

        case PeerQuestionDismissed():
            # Kept only while the same row would still be raised
            # (``_owing_peer_mail``).
            questions_dismissed = questions_dismissed | {(intent.concern_id, intent.running)}

        case _:
            # Not reachable at runtime; it is here for mypy, which reports an
            # unhandled Intent member as a type error at this line. That turns
            # "someone added an intent and forgot to handle it" -- a silently
            # ignored state change, and a miserable thing to debug from the UI --
            # into a failed typecheck.
            assert_never(intent)

    # Stamp the clock once, here, rather than in each arm that assigns a state.
    #
    # Six arms can change a node's state and three of them do it as a side effect of
    # doing something else. Asking each to remember a timestamp is the same shape as
    # every sync bug in this codebase's history: a fact maintained in several places
    # by convention. Comparing before and after cannot be forgotten by an arm that
    # has not been written yet.
    # Guarded on None because the bus intents include operator actions, which name
    # no node. The guard lives here rather than in each new arm for the same reason
    # the stamp does: an arm that has not been written yet cannot forget it.
    node_id = intent.node_id
    touched = nodes.get(node_id) if node_id is not None else None
    if touched is not None and node_id is not None:
        was = snap.nodes.get(node_id)
        if was is None or was.state is not touched.state:
            nodes[node_id] = touched = touched.with_(state_since=now)
        # Here for the stamp's reason above, and only for what the node's run
        # reported of itself (``_is_activity``): an operator's act on a node, or a
        # poll pptmstr made of it, is not the node being active.
        if _is_activity(intent) and touched.active_at != now:
            nodes[node_id] = touched.with_(active_at=now)

    for owing in _no_longer_recalled(nodes, decisions, commands):
        nodes[owing] = nodes[owing].with_(recalled=None)
        reorder = True

    # After every arm, whatever the intent, and here alone: a parked row says
    # whom its call reaches from the links and when each went live, describes
    # its lead from that lead's root record, and says a withdrawal is refused
    # or not from the messages, so any step that changes a link, adds, drops or
    # rewrites a root, or files or changes a message can change it. Composed
    # against everything ``_peer_row`` reads as this step leaves it, so no arm
    # can compose a row against a snapshot it has only half updated.
    if (
        channels is not snap.channels
        or channel_since is not snap.channel_since
        or _redescribed(snap, nodes)
        or _messages_changed(snap, nodes, concerns)
    ):
        nodes = _peer_rows(
            dataclasses.replace(
                snap,
                nodes=MappingProxyType(nodes),
                concerns=MappingProxyType(concerns),
                channels=channels,
                channel_since=channel_since,
            ),
            nodes,
        )

    order = _preorder(nodes) if reorder else snap.order
    world, woken = _peer_waking(
        snap,
        intent,
        Snapshot(
            seq=snap.seq + 1,
            nodes=MappingProxyType(nodes),
            order=order,
            needs_you=_needs_you(nodes, order),
            any_active=any(r.state.is_active for r in nodes.values()),
            concerns=MappingProxyType(concerns),
            tasks=MappingProxyType(tasks),
            unattributed_writes=unattributed,
            restores=restores,
            decisions=decisions,
            commands=commands,
            command_since=_command_since(snap, commands, now),
            channels=channels,
            channel_since=channel_since,
            peer_wakes=snap.peer_wakes,
            pauses=pauses,
            lift_untold=lift_untold,
            contracts=contracts,
            questions_aged=questions_aged,
            held_dismissed=held_dismissed,
            questions_dismissed=questions_dismissed,
            abandoned=abandoned,
            wakes_spent=snap.wakes_spent,
            again=snap.again,
        ),
        now,
    )
    return (
        _back_on_fleet(
            _owing_peer_mail(
                _owing_check_ins(_owing_commands(_owing_decisions(_owing_abandoned(world))))
            )
        ),
        effects + woken,
    )
