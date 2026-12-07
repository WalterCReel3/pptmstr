"""
Intents: the only way the world changes (I4).

Every mutation is a value. Nothing calls a setter on the store; something appends
one of these and the store applies it between frames. That buys three things worth
the indirection: mutation stays off the frame-build path, every state change is a
loggable object, and the store has exactly one writer.

**Single-writer resolution.** The design sketch is ambiguous about who mutates the
store -- §3's diagram has the asyncio thread writing to it, while §4.1 has the UI
thread draining the queue and applying. Doing both would be a data race on the node
table dressed up as an architecture. This implementation settles it:

    the main/UI thread is the sole writer of the store; the asyncio thread only
    ever enqueues intents.

So ``Store`` needs no lock at all -- it is confined to one thread, and the queue is
the only crossing. The approval gate therefore does *not* call ``store.set_pending()``
as the sketch shows; it enqueues ``ApprovalRequested`` and awaits its future.

The one deliberate exception is ``Transcript``, which the asyncio thread writes
directly. It is append-only and internally synchronised precisely so it can sit
outside this scheme (I7) -- routing a token stream through the intent queue would
put one queue item per token on the UI thread's critical path.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .boardlog import Board, Clock
from .channels.records import (
    Channel,
    ChannelId,
    ChannelScope,
    Pause,
    PauseParty,
    WriteRequest,
)
from .command import Command, CommandId, End
from .gate.policy import Policy
from .grant import Grant
from .model import (
    AbandonCause,
    AbandonedCall,
    AgentState,
    Basis,
    Concern,
    ConcernId,
    ConnectorCall,
    ConnectorReading,
    ContextSnapshot,
    ContractFold,
    Decision,
    DecisionId,
    Effort,
    MessageStatus,
    NodeId,
    PeerStop,
    PendingApproval,
    Recalled,
    Task,
    TaskId,
    UsageRollup,
    WakeReason,
)
from .transcript import Transcript


@dataclass(frozen=True, slots=True)
class AgentSpawned:
    """A session or sub-agent came into existence."""

    node_id: NodeId
    parent: NodeId | None
    task: str
    model: str
    started_at: float
    agent_type: str | None = None
    # The session's work template, by name. Set on a root announce and left None
    # for a sub-agent, which is spawned by the CLI and has no template of its own.
    template: str | None = None
    # The session's brief directory, on a root announce only. Same shape and same
    # reason as ``template``: chosen at launch, implied by nothing in the snapshot,
    # and gone if the announce does not carry it.
    brief: str | None = None
    topic: str = "starting"
    # Where this agent runs. None means "inherit from the parent", which is what a
    # sub-agent does -- it runs in the session's directory and its spawn hook is not
    # told one. The store resolves the inheritance so no emitter has to remember to.
    cwd: str | None = None
    # The base ``cwd``'s writes are measured from. None means "inherit from the
    # parent", for the same reason and by the same resolution as ``cwd`` above: the
    # two travel together, and a sub-agent measured against a different base than the
    # session it runs inside would report divergences that are only a change of ruler.
    session_base: str | None = None
    # Which allowlist the gate measures this node's calls against. None means
    # "inherit from the parent", resolved in the store by the same rule as ``cwd``
    # and ``session_base`` above -- and here the inheritance is not a convenience but a
    # requirement, because ``driver._policy_for`` already classifies a sub-agent's
    # calls under its session's policy. A sub-agent's record showing STRICT under an
    # under-gated session would be a reassurance the gate does not honour.
    policy: Policy | None = None
    # Whether the session's CLI was started with sandbox settings
    # (``AgentRecord.contained``). None means "inherit from the parent", resolved in
    # the store like ``policy``: a sub-agent runs inside its session's process. A
    # root announced with None is a root whose containment is not known.
    contained: bool | None = None
    # Supplied by the spawner rather than created by the store. The driver writes
    # into it directly from the asyncio thread (I7), so both sides must hold the
    # same object -- letting the store build its own would give the UI an empty
    # buffer while the driver filled an orphan.
    transcript: Transcript | None = None
    # On a root announce: ``task`` is the CLI's label for a conversation whose
    # original task nothing recorded, and not a prompt
    # (``AgentRecord.task_is_label``).
    task_is_label: bool = False
    # The reasoning effort the node was asked to run at, or None for the model's
    # own default: a root's launch's (``LaunchSpec.effort``), a sub-agent's from
    # its role (``driver.AgentSession._effort_for_type``).
    effort: Effort | None = None


@dataclass(frozen=True, slots=True)
class StateChanged:
    node_id: NodeId
    state: AgentState
    # State and topic almost always move together ("now running a tool" / "running
    # pytest"), so they travel as one intent rather than two -- two would let a
    # frame land between them and render a state with the previous topic.
    topic: str | None = None
    # The state is what pptmstr expects of the session right after handing it a
    # prompt (the operator's, or a wake of its own), not anything the session
    # reported: it moves the card, and not the session's last activity
    # (``AgentRecord.active_at``), which would otherwise read fresh for a peer
    # whose CLI never answers the wake.
    prompted: bool = False


@dataclass(frozen=True, slots=True)
class TopicChanged:
    """Activity changed without a state transition, or set_topic was called."""

    node_id: NodeId
    topic: str


@dataclass(frozen=True, slots=True)
class UsageAccrued:
    """Token/cost delta from one message. Added to the running total."""

    node_id: NodeId
    delta: UsageRollup


@dataclass(frozen=True, slots=True)
class ContextPolled:
    """Result of a get_context_usage() poll."""

    node_id: NodeId
    context: ContextSnapshot


@dataclass(frozen=True, slots=True)
class EffortApplied:
    """
    A node's tool call reported the effort level it ran at, and it differs from
    what that node last reported (``AgentRecord.effort_applied``). Emitted from
    the PreToolUse and PostToolUse hooks only when the hook input carries an
    ``effort.level``; an input without one emits nothing.
    """

    node_id: NodeId
    level: str


@dataclass(frozen=True, slots=True)
class ModelReported:
    """
    A node's assistant message reported the model id the CLI ran it under
    (``AssistantMessage.model``), and it differs from what that node last
    reported (``AgentRecord.model_reported``). Emitted by the driver only on a
    change, and never with an empty id: a message without one emits nothing.
    """

    node_id: NodeId
    model: str


@dataclass(frozen=True, slots=True)
class ConnectorsPolled:
    """
    One status read of a session's admitted connectors (``get_mcp_status``, or the
    ``init`` frame's ``mcp_servers``): a reading per connector the CLI named.

    ``failure`` is set when the read itself raised or timed out, and then every
    connector the session's record holds becomes *unknown* at ``at``: a read
    that did not happen never leaves the last ``connected`` standing, which is
    the stale green this exists to remove. A read that succeeded and does not
    name a connector the record holds makes that one unknown too. ``node_id``
    may be any node of the session: health is its root's (``AgentRecord.connectors``).

    ``at`` is ``time.monotonic()``.
    """

    node_id: NodeId
    readings: tuple[ConnectorReading, ...]
    at: float
    failure: str | None = None


@dataclass(frozen=True, slots=True)
class ConnectorCallEnded:
    """
    A call to one of a session's connector tools came back, ok or not. Recorded on
    its session root's record whichever agent made it, since that agent used the
    root's connection.
    """

    node_id: NodeId
    call: ConnectorCall


@dataclass(frozen=True, slots=True)
class CompactionObserved:
    """
    The PreCompact hook fired.

    Carried separately from ContextPolled because it is an *event*, not a
    measurement: the count it increments survives every later poll, and it is the
    strongest signal the UI has that a session should be retired (§2.4).
    """

    node_id: NodeId
    at: float
    trigger: str  # "auto" | "manual"


@dataclass(frozen=True, slots=True)
class ApprovalRequested:
    """
    A tool call is parked. The agent is now blocked until this is resolved.

    The matching Future lives in the Bridge under ``pending.id``; the store only
    learns that something is waiting.
    """

    node_id: NodeId
    pending: PendingApproval


@dataclass(frozen=True, slots=True)
class ApprovalResolved:
    """
    The operator decided. Clears the pending slot; the agent resumes on the
    asyncio side once the Bridge completes the future.
    """

    node_id: NodeId
    pending_id: str
    approved: bool
    reason: str | None = None
    edited_args: Mapping[str, object] | None = None
    # Whether a human settled it, as on ``bridge.Decision``. False for a park
    # nobody answered: one the CLI aborted at its hook timeout, one cancelled
    # by its session's teardown, and one the host failed at shutdown. Those
    # arrive as a refusal with a reason, like an operator's, and only this
    # tells them apart (``store.waking._moved`` counts only the operator's).
    from_operator: bool = True
    # The wall-clock time of the operator's approve on the call's own row with
    # its body whole on screen (``ui.review.resolve`` with ``unread=False``), and
    # None for every other resolution: a refusal, a batch, the host's. Carried
    # from ``bridge.Decision.seen_at`` by the gate. A connector call resolved with
    # it set leaves a seen record in its session's board log (``boardlog.Seen``).
    seen_at: float | None = None


@dataclass(frozen=True, slots=True)
class ParkAbandoned:
    """
    A parked call's wait ended with nobody having answered it: the gate's
    coroutine was cancelled and its session's teardown was not asked for
    (``driver.AgentSession._park``). Emitted before the ``ApprovalResolved``
    that clears the row, so the store files the row as the queue showed it.
    ``pending`` is the gate's copy, used only when the store no longer holds
    the row. ``waited`` is how long it was parked. ``cause`` is what the gate
    could tell of why (``model.AbandonCause``); its default claims least.
    """

    node_id: NodeId
    pending: PendingApproval
    waited: float
    cause: AbandonCause = AbandonCause.CANCELLED
    # The wall-clock time the gate gave the call up, read by the gate: what the
    # session's file records it at (``fleetsync.changes``), since the store reads
    # no clock and no monotonic value is written. None from an emitter with none.
    at_wall: float | None = None


@dataclass(frozen=True, slots=True)
class AbandonedCallAcknowledged:
    """
    The operator acknowledged a ``model.CallAbandoned`` row: the abandoned call
    ``pending_id`` is dropped, and with it the unhealthy mark it gave its
    session. Nothing is resent.
    """

    pending_id: str
    # No node: an operator's act.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class AgentFinished:
    node_id: NodeId
    state: AgentState
    ended_at: float
    error: str | None = None
    # The run was ended to make way for a successor under its id
    # (``SessionPool.submit``: a mode-change restart, a relaunch, a resume over
    # a running session), not closed. A peer is told nothing of it unless no
    # successor settles, and then of what did happen
    # (``store.waking._stopped``).
    handed_over: bool = False


@dataclass(frozen=True, slots=True)
class SubagentProgress:
    """
    A background sub-agent reported what it is doing.

    Carried separately from TopicChanged because it arrives keyed by the spawning
    tool_use_id rather than by agent_id, and the driver resolves that to a node.
    """

    node_id: NodeId
    description: str


@dataclass(frozen=True, slots=True)
class SubagentDelivered:
    """
    A sub-agent stopped, and handed over its whole final answer.

    Separate from ``SubagentProgress`` because the two are different registers, not
    different lengths of the same thing: progress is what a row shows while work
    happens, and this is the thing the work was for. The hook gives both at once --
    ``SubagentProgress`` still carries the one-line topic -- so folding them into one
    intent would make every progress report claim to be an answer.

    The text is not clipped anywhere on the way to the store. ``last_assistant_message``
    on the ``SubagentStop`` hook is the only thing a sub-agent produces that is
    *marked* as its answer -- its ``AssistantMessage``s reach the stream and its own
    transcript, but nothing there says which of them was the deliverable, and no
    ``ResultMessage`` can be attributed to its node at all. Truncating here would
    destroy the only copy the store can hold.
    """

    node_id: NodeId
    text: str


@dataclass(frozen=True, slots=True)
class AgentResumed:
    """
    A node that had finished is running again (§2.3).

    Distinct from ``AgentSpawned`` because the SDK reports both through the same
    hook. ``SubagentStart`` fires a second time for the *same* ``agent_id`` when a
    sibling's ``SendMessage`` wakes a completed sub-agent -- measured, not assumed:
    ``scripts/verify_wake_path.py`` observed the resume 7 seconds after the agent's
    own completion notification, carrying its original id.

    Treating that as a spawn is not a cosmetic error. ``AgentSpawned`` builds a
    fresh ``AgentRecord``, which zeroes the usage rollup, resets ``started_at``, and
    -- worst -- swaps in a new ``Transcript``, orphaning the ``(buffer, length)``
    handle any pane is already reading against (I7). The record must survive its own
    resurrection; only the liveness fields move.
    """

    node_id: NodeId
    at: float
    topic: str = "resumed"


@dataclass(frozen=True, slots=True)
class AgentRemoved:
    """
    Dropped from the tree entirely. Descendants go with it.

    Nothing emits this today, and §2.3 is the reason to keep it that way: a
    finished node can be woken by a sibling, so pruning one whose id another agent
    still holds would leave the resumed work with nowhere to land. The store's
    ``AgentResumed`` arm drops an intent for an unknown node rather than
    resurrecting a record it has no history for.

    **Nothing may emit it for a node a restored board names.** "Gone" is read as
    "named by its session's restore and without a record in this process"
    (``Snapshot.left_behind``), which means "never had one here" only while no
    record is taken away. Removing a restored party that has since been woken
    and has finished its turn makes it gone again, and ``store.tasks._may_reclaim``
    then hands its claim to the session's root -- reclaim from an agent that
    merely finished, which that function rules out. An emitter has to settle
    that first.
    """

    node_id: NodeId


# Kept as an explicit union rather than a base class: it gives the store's match
# statement exhaustiveness checking under mypy, so adding an intent without
# handling it is a type error rather than a silently ignored state change.
@dataclass(frozen=True, slots=True)
class FailureAcknowledged:
    """
    The operator has seen a crashed session and cleared it from the inbox.

    A fact about the operator, not about the agent -- but it belongs in the store
    all the same, because ``needs_you`` is built there and every count reads that
    one list. Filtering dismissed failures in the UI instead would leave the status
    bar reporting obligations the inbox no longer shows, which is precisely the
    disagreement this whole projection exists to remove.

    Needed because a failure is the one obligation with no natural resolution. An
    approval is answered and a question is replied to or closed; a crashed session
    has already ended, so without this it would sit in the queue forever.
    """

    node_id: NodeId


# -- the message bus and the task board (§2.7) ------------------------------------
#
# Every intent below carries ``node_id`` because the store stamps ``state_since``
# by looking it up (``store._apply``, after its match), and an intent that named
# no node would have to be special-cased there. Operator actions have no node to
# name, so the field is optional -- and the store's stamp is guarded on it rather
# than each new arm being trusted to remember.


@dataclass(frozen=True, slots=True)
class ConcernPosted:
    """
    One agent sent another a concern.

    ``concern.sender`` is authoritative and comes from the gate's ``agent_id``, not
    from the tool arguments -- see ``model.Concern``. The driver builds the record;
    the store only files it.
    """

    node_id: NodeId  # the sender
    concern: Concern


@dataclass(frozen=True, slots=True)
class InboxRead:
    """
    A recipient asked for its inbox. Everything waiting for it is delivered, and
    the reply comes back as an ``InboxDelivered`` effect.

    A read, a mutation and a question at once, which is why it is one intent rather
    than a query followed by a ``ConcernDelivered``. Splitting them would open a
    window in which the recipient has been handed concerns the store still shows as
    waiting -- and the asking agent cannot close that window itself, because it
    reads the store from the asyncio thread, which is to say not at all.
    """

    node_id: NodeId  # the recipient
    request_id: str
    at: float


@dataclass(frozen=True, slots=True)
class PeerSent:
    """
    A lead sent the lead of a linked session a message on ``channel``.

    **The store routes it, and the handler does not.** Who it reaches is the
    other member of the live link under that name (``Snapshot.peer_route``),
    which only the store can see, and only at the instant it files the message:
    a recipient looked up first and posted after would let a close land in
    between. So this carries what the sender wrote and no recipient, and the
    reducer builds the ``Concern`` -- with its channel, so it is filed as
    ``peer-posted``, and the id of the link it routed over, which is what later
    hands it over -- or refuses it and files nothing. The reply is a
    ``PeerSettled`` on ``request_id``.

    ``basis`` is the sender's own word for how it knows what it says
    (``model.Basis``), or None when it gave none: kept on the message, written
    to its link's log and shown to the reader beside the text. An operator's
    edit in flight leaves it as the sender gave it, with ``edited`` set, as on
    a concern.

    ``node_id`` is the gate's, as on ``ConcernPosted``, and is the sender:
    nothing the sender wrote names who is speaking. ``concern_id`` is minted by
    the bus in the shape ``ids.is_concern_id`` reads, so a declaration's
    ``re`` can name it. ``edited`` is the gate's stamp.

    **It reaches only the link it was written for.** ``called_at`` is the
    gate's monotonic stamp of when the agent made the call
    (``bus.CALLED_AT_KEY``), which on a reviewed rung is before the operator
    approved it. A link that went live after it -- the operator closed the name
    and linked it again to another session while the call was parked -- refuses
    the send, as does an ``re`` naming a message sent over another link
    (``Snapshot.peer_send_refusal``). None is a call no gate stamped; the bus
    never emits one.
    """

    node_id: NodeId  # the sender
    request_id: str
    concern_id: ConcernId
    channel: str
    subject: str
    body: str
    at: float
    edited: bool = False
    needs_answer: bool = False
    re: ConcernId | None = None
    quiet: bool = False
    called_at: float | None = None
    basis: Basis | None = None
    # The sender's statements of
    # planning/2026-11-20-a-message-says-what-it-supersedes.md, as
    # ``model.Concern`` holds them; ``supersedes`` and ``as_of`` are checked
    # against the store where it is filed (``Snapshot.peer_send_refusal``,
    # ``Snapshot.as_of_time``), and ``as_of`` is kept with the time it resolved to.
    supersedes: ConcernId | None = None
    status: MessageStatus | None = None
    as_of: str | None = None
    source: str | None = None
    # The wall clock read with ``at``, by the bus that stamps ``at``: what lets the
    # reducer, which reads no clock, put an ``as_of`` on the wall clock. None is a
    # send no wall clock was read for, which may carry no ``as_of``.
    wall_at: float | None = None
    # The contract version this message announces (``model.contract_mark``), set
    # only by ``bus._announce`` once the version is on disk, and None for every
    # send_to_peer: no tool takes it as an argument. It is what a message is drawn
    # as pptmstr's announcement from (``model.Concern.contract``).
    contract: str | None = None
    # A write request the message carries (``channels.records.WriteRequest``),
    # checked whole by the bus; its ``text`` is kept byte for byte.
    write: WriteRequest | None = None


@dataclass(frozen=True, slots=True)
class PeerInboxRead:
    """
    A lead asked for the messages linked leads have sent it. Each one on
    ``channel`` that a live link hands over now is delivered, and the reply is a
    ``PeerInboxDelivered``.

    An intent of its own and not an arm of ``InboxRead``, so that a team read
    cannot deliver a peer message by any argument: ``InboxRead``'s arm reads
    ``Snapshot.inbox_of``, which holds none.

    **Delivery asks the message's own link at the read**
    (``Snapshot.peer_deliverable``). A message whose link is not live in this
    run -- closed since it was sent, or not restored at this start -- is not
    handed over, by that link or by a later one under the same name: it is held,
    waiting in the store and kept in that link's own log, and the reply counts
    it, with no text. Whether a later run hands it over is that run's link's to say.

    ``channel`` is a name -- what the lead knows a link by -- or
    ``EVERY_CHANNEL``, never None, which on a concern means team mail.
    """

    node_id: NodeId  # the reader
    request_id: str
    at: float
    channel: ChannelScope


@dataclass(frozen=True, slots=True)
class ConcernEdited:
    """
    The operator changed a concern's text before it was delivered.

    The capability §2.7 exists for. Applying to an already-delivered concern is a
    no-op rather than an error: the recipient has read it, and rewriting history it
    has already acted on would put the store and the transcript in disagreement.
    """

    concern_id: ConcernId
    body: str
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class ConcernWithdrawn:
    """
    A concern was withdrawn: by the operator, or by the agent that sent it.

    ``node_id`` None is the operator's, which stops a concern still waiting
    and does nothing to one already delivered. With a node it is that agent's,
    and only the concern's sender may (``store.mail._message_withdrawal_refusal``): a
    concern inside a team while it waits, and a peer message while it waits
    and after its lead read it, until it is answered -- the case
    ``withdraw_peer_message`` exists for. ``reason`` is the withdrawer's
    words, kept on the concern and quoted to a lead that had read it.

    ``request_id`` is set by a caller that waits for the store's answer
    (``effects.PeerWithdrawSettled``), and None by one that does not.

    ``peer_only`` is set by ``withdraw_peer_message``, which withdraws a
    message between teams and nothing else: the store then refuses a concern
    inside a team (``records.PeerWithdrawRefusal.TEAM_MAIL``) after the sender
    check, and the agent form without it may still withdraw its own team
    concern while it waits. Run-only, like the reason: no log record carries
    it (``boardfacts`` reads only the concern's state).
    """

    concern_id: ConcernId
    reason: str | None = None
    node_id: NodeId | None = None
    request_id: str | None = None
    peer_only: bool = False


@dataclass(frozen=True, slots=True)
class TaskAmended:
    """
    A task's specification was replaced after it was declared, by the operator or
    by the agent that declared it.

    **A different operation from a declaration, which is why it is a different
    intent.** ``TaskDeclared`` ignores a re-declared id outright, and that guard is
    correct: the only way a repeat declaration happens is a retry, and overwriting
    would silently unclaim work somebody is doing. Weakening it to make room for
    amendment would trade a live defect for a worse one. An amendment targets a task
    that is *expected* to exist and *expected* to be claimed, which is the opposite
    precondition, so it gets its own arm and leaves that guard alone.

    **Who may.** ``node_id`` None marks it as the operator's, the way
    ``ConcernEdited`` does, and the operator may always. An agent may only when it
    declared the task and has never held it -- ``store.tasks._amender_refusal`` is the
    whole rule. The point of a specification is that one participant sets it and
    another is bound by it, and an agent that could rewrite the one it is working
    to could rewrite the thing it is being held to. The declarer that keeps its
    hands off the task is the participant that set it, so its amendment is the
    setter correcting itself; the holder's would be the bound party moving the
    bar. "Has never held it" and not "does not hold it now", because the second is
    a check of one instant that a release immediately before the amendment and a
    claim immediately after it walk straight through. The same rule is kept from
    the other side by the claim: an agent that amended a task may not then take
    it (``store.tasks._claim_refusal``). So for the life of a task an agent sets its
    specification or works to it, and the only agent that does both is one that
    declared a task and claimed it as declared.

    The operator has not ruled on the agent half of that: it is question 2 of
    `planning/2026-10-12-session-control-and-the-inter-team-record-in-one-sequence.md`,
    built as the lead recommended there. Answering it "no" is one line of
    ``store.tasks._amender_refusal``.

    **An amendment is a version.** The text it replaces moves to
    ``Task.superseded`` with who replaced it and when; nothing is overwritten. An
    amendment that changes neither the text nor the property is not one: it adds
    no version, and replies as a success because the board says what was asked.
    Either may be left out, and the one left out stands.

    Amending a task that does not exist changes nothing, like every other arm.
    What it must never do is *create* one -- a typo in a task id would otherwise
    put an unclaimable, undeclared task on the board with no title.

    **Necessary and not sufficient.** ``claim_task`` copies ``detail`` into the
    worker's context once, at claim time, so an amendment applied afterwards
    changes the board and by itself reaches nobody: this arm tells no one. The
    worker mid-task is the one reader who must see it and the one reader who has
    already read. What the arm leaves alone is what makes that visible: the claim
    recorded the version it handed over (``Task.claimed_version``) and an
    amendment does not move it, so the holder is behind by a number anything can
    read. ``bus.py`` is what closes the gap, without turning work away. A
    holder's ``read_task`` carries the current text, and when the reply carries
    it whole it emits ``TaskVersionHanded``, which is how a later handing-over
    is recorded. A holder's ``complete_task`` lands at once whatever version the
    board is on: the result is recorded against the version its author was last
    handed, the board shows that beside it, and the reply shows the holder the
    current text. That reply emits nothing, since a finished task has no holder
    to hand a version to.
    """

    task_id: TaskId
    # The whole specification as it should now read, or None to leave the text
    # standing. None and not "send back what is there": the sender's copy is
    # only as recent as its last read, and a text that landed since would be
    # put back to that copy by an amendment that meant to change the property.
    detail: str | None
    node_id: NodeId | None = None
    # The property the amended task may not break, or None to leave the declared
    # one standing. Optional because the two are amended separately: an amender
    # correcting a paragraph of ``detail`` has not thereby withdrawn the sentence
    # the work is held to, and an empty string is how they do withdraw it.
    property: str | None = None
    # None when nobody is waiting to be told, as on ``TaskDeclared``: the
    # operator's editor emits and moves on.
    request_id: str | None = None
    # The emitter's clock, for the reason ``TaskReleased.at`` gives. None takes
    # the frame's.
    at: float | None = None
    # How the amender says it knows what the new ``detail`` asserts. It stands
    # only beside text the amendment actually replaced.
    basis: Basis | None = None


@dataclass(frozen=True, slots=True)
class TaskVersionHanded:
    """
    The agent holding a task was shown a version of its specification.

    The claim is the first time that happens and stamps it itself. This is every
    later time: a specification replaced under a holder reaches it only when
    something puts the new text in front of it, and whatever does so says which
    version that was. It moves ``Task.claimed_version``, and through it the
    version a result is recorded as written against.

    ``version`` is what was shown, stated by the emitter, and not "whatever is
    current when this is applied": a second amendment can land between the showing
    and this intent, and crediting the holder with that one is the false statement
    the stamp exists to prevent.

    A record of something that happened, with nobody waiting on it, so there is no
    reply. It changes nothing unless ``node_id`` holds the task open and
    ``version`` is one the task has had -- at least 1, at most its current one --
    and not earlier than the one already recorded: a holder is not un-shown a
    text.

    ``bus.py`` emits it from one reply: ``read_task`` by the holder, when the
    reply put the current specification in front of it whole. A text too long
    for one reply to carry whole is shown and not recorded as shown.
    ``complete_task`` does not emit it: a completion lands against the version
    the holder was already handed.
    """

    node_id: NodeId  # the holder
    task_id: TaskId
    version: int


@dataclass(frozen=True, slots=True)
class TaskDeclared:
    """
    A unit of work was put on the board.

    Rejected by the store if its dependencies would close a cycle -- see
    ``store.tasks._would_cycle``. A cycle is not a wedged task, it is a wedged *team*:
    every member of the cycle is permanently unclaimable, and the symptom is
    workers that idle while the board says there is work.

    ``request_id`` None means nobody is waiting to be told: the fake driver's
    scripted board, a test, an operator action. It is optional rather than required
    for that reason and not as a convenience -- a declaration with no agent parked
    on it is a real case, and the store emits no reply for one.
    """

    task: Task
    node_id: NodeId | None = None
    request_id: str | None = None


@dataclass(frozen=True, slots=True)
class TaskClaimRequested:
    """
    A worker asked for work. The store decides, because it is the only serialized
    writer and therefore the only place the decision cannot race.

    ``task_id`` None means "whatever is claimable", which is the self-claiming
    model worth copying from agent teams. The answer comes back as a
    ``ClaimSettled`` effect rather than on this intent or on the record it wins:
    ``_apply`` is pure and cannot complete the future the asking agent is parked on.
    """

    node_id: NodeId
    request_id: str
    task_id: TaskId | None = None


@dataclass(frozen=True, slots=True)
class BoardRead:
    """
    An agent asked what is on its board. Nothing changes; the reply is everything.

    A question with no mutation, which makes it the odd one of the five: ``InboxRead``
    is a read *and* a mark, and a claim is a read and a write. This one exists as an
    intent anyway rather than as a direct store call, because the handler runs on the
    asyncio thread and the store is confined to the UI thread -- reading it from a bus
    handler is the thread violation the Bridge exists to make unstateable, and a
    "harmless" read of a snapshot mid-swap is exactly how that starts.

    The board is scoped to ``node_id``'s own session (``Task.belongs_to``), so this
    carries no session argument: one supplied by the caller would be one the model
    chose, and the gate already authenticated which session is asking.
    """

    node_id: NodeId
    request_id: str


@dataclass(frozen=True, slots=True)
class TaskCompleted:
    """
    A claimer finished. Anything depending on this becomes claimable by that fact
    alone.

    Applied only for the node that holds the claim, so a stale completion cannot
    finish a task out from under its new owner. The claimer therefore has to be told
    which way it went -- a ``TaskWriteSettled`` on ``request_id``, when one is given.

    ``result`` is the claimer's account of the work, and it lands on the task with
    the state change or not at all: a refused completion leaves no result behind,
    because the node that sent it does not hold the task it is describing. Empty
    means the claimer gave none.

    ``basis`` is how the claimer says it knows what ``result`` asserts, and it
    travels with the result or not at all: the store keeps it only beside a
    result, since a standing with no text to qualify is a claim about nothing.

    ``not_run`` is what the claimer says the completion did not execute, in the
    three values ``model.Task.not_run`` documents: None for unsaid, text, or the
    empty string for a stated "nothing was left unrun". The store keeps the empty
    statement only beside a result, for the reason it keeps ``basis`` only there.
    """

    node_id: NodeId
    task_id: TaskId
    at: float
    request_id: str | None = None
    result: str = ""
    basis: Basis | None = None
    not_run: str | None = None


@dataclass(frozen=True, slots=True)
class TaskReleased:
    """
    A claimer gave the work back, and it returns to the pool.

    Distinct from completion so that a worker which cannot proceed does not have to
    lie about the outcome to unblock a teammate.

    Guarded on the claimer as ``TaskCompleted`` is, and answered the same way: a
    release the store refused must not read as one it accepted.

    One release is taken from a node that is not the claimer: a session's root
    may give back a task whose holder is an agent of an earlier run of the
    session (``store.tasks._may_reclaim``). That is a release only --
    the same root's ``TaskCompleted`` for that task is refused like anybody's.

    **The other is the lead's stop of the holder** (``stop_note``): the root of
    the task's session giving back a claim held by a sub-agent it has stopped
    (``bus.stop_agent``, ``driver.AgentSession.stop_subagents``), whether or not
    that agent has ended, because a stopped agent may be idle and holding a task
    across a wait. The store cannot see a stop, so the flag is the emitter's
    statement and carries the authority of the root alone: no tool argument sets
    it, and ``store.tasks._may_stop_claim`` takes it from the root of the task's
    session, for a sub-agent's claim, and from no one else. It narrows: the
    holder's claim ends, and its later ``complete_task`` or ``release_task`` on
    the task is refused as ``TaskRefusal.STOPPED_BY_LEAD`` with nothing kept
    (``Task.stopped``). It is the one release that is allowed at every
    policy rung, as the stop itself is.
    """

    node_id: NodeId
    task_id: TaskId
    request_id: str | None = None
    # When the claimer gave it back, on the emitter's clock like a completion's
    # ``at``. None for a caller with no clock to offer -- the fake driver, a test --
    # and the store then stamps the release with the frame it is applied in.
    at: float | None = None
    # None for every release but a stop's. Text, when the root is releasing a
    # stopped holder's claim: the lead's account of the stop, stored on the task
    # (``Task.stopped``). Text and not a flag, so the record of a stop cannot be
    # a bare mark that says nothing of what the holder had written.
    stop_note: str | None = None


@dataclass(frozen=True, slots=True)
class TaskClosed:
    """
    The operator closed a task: stop waiting for this.

    **Not a claim that the work was done.** The task becomes COMPLETED so that
    what it was holding up is let go -- every task that depends on it becomes
    claimable, and the files it declared stop queueing later tasks behind it
    (``store.tasks._auto_depends`` sequences only against unfinished tasks). That is
    the whole purpose: it is the way out of a task nothing else can move -- one
    whose only willing agent amended it, one waiting on an id another session's
    board holds, one whose holder will not finish. What it reports is written
    by the store and by nobody else: ``model.closing_result``, the words
    "closed by the operator" and then ``reason`` exactly as typed. No basis and
    no statement of what was run, because there is no account of work here, and
    ``Task.closed_by_operator`` so that no surface has to read the label out of
    text an agent could have typed.

    **Attributed to the operator and never to a holder.** A task closed while an
    agent held it loses that holder: the row is nobody's completion, and the
    agent's own ``complete_task`` or ``release_task`` afterwards is refused as
    closed by the operator (``TaskRefusal.CLOSED_BY_OPERATOR``), its result not
    kept. ``Task.held_by`` still says who had claimed it.

    **The holder is told and is not stopped.** The arm files a concern from the
    operator to it (``model.closing_notice``), carrying the reason, which it
    reads at its next ``read_inbox`` like any other mail and which is on the
    board and in the log. Nothing here interrupts an agent, so between the close
    and that read the holder may still be writing files this has let go to the
    next task: closing a held task releases the one thing that kept two agents
    out of a file, and the notice is what asks the first to stop.

    ``reason`` is bounded by ``model.MAX_CLOSE_REASON_CHARS``. A close carrying a
    longer one changes nothing, and nothing cuts it.

    **The operator's alone, and by construction.** ``node_id`` is None for every
    instance and is not a field: there is no way to build one that names an
    agent, so no bus tool can be made to emit one on an agent's behalf.

    Taken in any unfinished state. On a finished task, or an id nothing has, it
    changes nothing -- which includes a second close, so the first reason stands.
    """

    task_id: TaskId
    # Stored as typed, behind the label: not stripped, not put on one line.
    reason: str = ""
    # The emitter's clock, for the reason ``TaskReleased.at`` gives. None takes
    # the frame's.
    at: float | None = None

    @property
    def node_id(self) -> None:
        return None


@dataclass(frozen=True, slots=True)
class TaskWithdrawn:
    """
    A task's declarer withdrew it: the work is no longer wanted.

    **Modelled on the operator's close (``TaskClosed``), not as a fourth
    state.** The task becomes COMPLETED, so every task that depends on it stops
    waiting by that fact alone and the files it declared stop queueing later
    work (``store.tasks._auto_depends``) -- there is no unblocking step. What it reports
    is written by the store: ``model.withdrawal_result``, the words "withdrawn by
    its declarer" and then ``reason`` as sent, with ``Task.withdrawn`` set so no
    surface reads the label out of text a claimer could have typed.

    **The declarer's, and its session root's once the declarer has stopped.**
    ``node_id`` must be ``Task.declared_by``, the node the gate stamped on the
    declaration. An agent that amended the task is still its declarer and may
    withdraw it. That is the case this exists for: an amender may not claim the
    task, so before this the only way to end it was the operator's close. The
    root of the task's session may also withdraw it once the declarer has
    stopped -- its record is terminal, or it is of an earlier run -- so a builder
    that declared follow-up work and returned does not leave rows only a person
    can retire (``store.tasks._withdrawer_refusal``; ``Task.withdrawn_by_lead`` then
    says so). A running declarer keeps the sole right. Any other agent is
    refused with ``TaskRefusal.NOT_THE_WITHDRAWER``, and a task on another
    session's board with ``NO_SUCH_TASK``, as an amendment of one is. The
    operator has ``TaskClosed`` and does not come through here.

    **A held task may be withdrawn, and its holder is not interrupted.** The row
    loses its holder, as on a close: the withdrawer's reason is not the holder's
    completion. ``Task.held_by`` still names the holder. A later ``complete_task``
    or ``release_task`` from it is refused as ``TaskRefusal.WITHDRAWN``, and
    nothing it sent is kept. It is mailed ``model.withdrawal_notice``, because the
    files the task named are released while it may still be writing them.

    ``edited`` is the gate's stamp that the operator rewrote ``reason`` before
    releasing the call (``bus.EDITED_KEY``). The words are then the operator's,
    and the task, the notice and the log say so (``Task.withdrawal_edited``).

    Refused on a finished task, a closed one or one already withdrawn
    (``WITHDRAW_FINISHED``), so the first account stands. Refused when ``reason``
    is blank or over ``model.MAX_WITHDRAWAL_REASON_CHARS``
    (``NO_WITHDRAWAL_REASON``): a withdrawal with nothing to say leaves the
    holder and every reader with no account in place of a result.
    """

    node_id: NodeId
    task_id: TaskId
    # Stored as sent, behind the label: not stripped, not put on one line.
    reason: str
    request_id: str | None = None
    # The emitter's clock, for the reason ``TaskReleased.at`` gives. None takes
    # the frame's.
    at: float | None = None
    edited: bool = False


@dataclass(frozen=True, slots=True)
class DigestRead:
    """
    An agent asked for the digest of its session's round. The reply is a
    ``DigestDelivered`` effect, and the asker's mark moves to ``at``.

    A read, a mark and a question at once, which is ``InboxRead``'s shape and is
    one intent for ``InboxRead``'s reason: split into a query and a later mark,
    there is a window in which the asker has been handed a round the store still
    counts as unread, and whatever landed in that window is reported twice or --
    with the mark taken first -- not at all.

    The round runs from the asker's previous mark, which the reducer reads off
    its record. No ``since`` argument: one supplied by the caller would be one the
    model chose, and a model that picked a recent point would be handed a digest
    with last round's incidents filed as old.

    ``at`` is the emitter's clock, as every stamp it will be compared with is.
    """

    node_id: NodeId
    request_id: str
    at: float


@dataclass(frozen=True, slots=True)
class BoardRestored:
    """
    A session's board, as its log describes it, is handed to the store.

    The shell reads the log off the frame (``boardsync.load``) and emits this
    before the session it is for can emit anything, so the queue's order is what
    puts a resumed session's board in the store ahead of its first bus call.

    ``board`` is ``boardlog.restore_log``'s value, untranslated: parties are
    still a node or a bare address, texts' bases are still text, and every time
    is on the wall clock. Translating it is the reducer's, because what a party
    with no id becomes and whether a task's id is free are questions about the
    snapshot. ``clock`` is the one reading of both clocks that translation needs,
    taken when the log was read; the reducer reads no clock of its own.

    It is not an agent's to send: nothing on the bus builds one, and what it
    carries is applied only where ``store``'s arm finds it could have come from
    this session's reducer. What became of it is ``Snapshot.restores`` -- there
    is no reply, since nobody is parked on it.

    Yields no board record (``boardfacts.outcomes``). A restored board came out
    of the log, and deriving records from it would append the log to itself.
    """

    session_id: str
    board: Board
    clock: Clock
    # No node: like an operator's edit, this is nothing an agent did.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class DecisionRaised:
    """
    An agent put a decision in front of the operator.

    The handler builds ``decision`` and the store does not take its word for it.
    The arm stamps the asker from ``node_id`` -- the sender the gate
    authenticated -- and the instant, and blanks the outcome and the delivery
    stamp, so a decision cannot arrive already answered. An id the store already
    holds is refused and the record it names is left as it is: with ids minted by
    the handler only a retry reaches that, and replacing would let a second raise
    rewrite a question the operator has answered.

    Refused as well when ``blocks`` names something that is not a task on the
    asker's board, when the asker already has
    ``model.MAX_OPEN_DECISIONS_PER_ASKER`` open, and -- for a sub-agent only --
    when the sub-agents of its session have ``model.MAX_OPEN_SUBAGENT_DECISIONS``
    open between them. The reply is a ``DecisionSettled`` effect.

    ``channel`` is the name of a channel the asker raised it on, or None. Beside
    the record and not on it, as ``PeerSent.channel`` is: the record names its
    link with its channel (``Decision.__post_init__``), and only the arm knows
    which link the name resolves to. The arm stamps both, whatever ``decision``
    says, and refuses a raise on a channel from a sub-agent or off a live link
    of the asker's session.
    """

    node_id: NodeId  # the asker
    decision: Decision
    # None when nobody is waiting to be told, as on ``TaskDeclared``.
    request_id: str | None = None
    # The emitter's clock, for the reason ``TaskReleased.at`` gives. None takes
    # the frame's.
    at: float | None = None
    channel: str | None = None
    # The gate's stamp of when the call was made, for ``PeerSent.called_at``'s
    # reason: a raise on a channel is refused when the live link of that name
    # went live after it. None is a call no gate stamped, and is not asked.
    called_at: float | None = None


@dataclass(frozen=True, slots=True)
class DecisionAnswered:
    """
    The operator answered a decision.

    **The operator's alone.** ``node_id`` None marks it as theirs, the way
    ``ConcernEdited`` does, and the arm applies nothing that names a node: an
    answer is the one field of a decision whose whole value is who wrote it.

    ``answer`` is stored as it is given -- not stripped, not cut, not put on one
    line. Applied to a decision that has already ended it changes nothing, so the
    first answer stands.
    """

    decision_id: DecisionId
    answer: str
    node_id: NodeId | None = None
    at: float | None = None


@dataclass(frozen=True, slots=True)
class DecisionDismissed:
    """
    The operator closed a decision without answering it.

    The way out for a decision whose asker will never read an answer -- stopped,
    failed, or closed with its session -- and for one the operator declines to
    take. The operator's alone, as ``DecisionAnswered`` is, and it records no
    answer.
    """

    decision_id: DecisionId
    node_id: NodeId | None = None
    at: float | None = None


@dataclass(frozen=True, slots=True)
class DecisionWithdrawn:
    """
    A decision was taken back: by the agent that raised it, or by its session's
    lead stopping that agent.

    Applied only while the decision is open, and cannot retract one the
    operator has answered. It records no answer. The reply is a
    ``DecisionSettled`` effect.

    ``stop_reason`` None is the asker's own withdrawal, and ``node_id`` is the
    asker: an agent cannot close another agent's decision. Text is the lead's
    stop (``bus.stop_agent``), and ``node_id`` is that lead: taken only from the
    root of the asker's own session, for a sub-agent's decision, so no agent
    takes back another's question by calling it a stop. The outcome carries the
    reason (``model.Withdrawn.stop_reason``), so the record never says the asker
    withdrew what its lead did.
    """

    node_id: NodeId  # the asker, or for a stop the lead
    decision_id: DecisionId
    request_id: str | None = None
    at: float | None = None
    stop_reason: str | None = None


@dataclass(frozen=True, slots=True)
class DecisionsRead:
    """
    An agent asked what has become of the decisions it may read. The reply is a
    ``DecisionsDelivered`` effect holding every one of them, ended or not: its
    own, and for the root of a session every decision raised in that session
    (``Snapshot.decisions_readable_by``).

    A read, a mark and a question at once, for ``InboxRead``'s reason. The mark
    is ``Decision.first_delivered_at``, and it is set on ``decision_id`` alone:
    the one decision whose answer the reply will carry, and only when the
    operator has answered or dismissed it and the reader is the agent that
    raised it, or is its session's root and the sub-agent that raised it can no
    longer run (``Snapshot.of_earlier_run``), when the root's read is the only
    delivery left. A read that names none is a list, which shows no answer and
    marks nothing; the root reading the decision of a sub-agent that can still
    run marks nothing either, nor does anyone else's read. It is set once and
    gates nothing: the same answer is in the reply to every later read.

    ``node_id`` is the gate's, so no argument an agent writes widens what it is
    shown. ``decision_id`` is the agent's, and names only which of those to mark.
    """

    node_id: NodeId  # the reader
    request_id: str
    at: float
    # The decision the reply carries whole, or None for a list of them.
    decision_id: DecisionId | None = None


@dataclass(frozen=True, slots=True)
class CommandRequested:
    """
    An agent asked the operator to run a command.

    The handler builds ``command`` and the store does not take its word for it.
    The arm keeps the id, the three texts and what the asker says it writes and
    how to undo it (``Command.writes``, ``Command.undo``), and builds the record
    again: the
    asker is ``node_id``, the sender the gate authenticated, the instant is
    ``at``, and there is no run, no stop, no end and no delivery stamp, so a
    command cannot arrive approved or already run.

    Refused: an id that is not a command id (it names a directory); an id the
    store already holds, which is left as it stands; a string or a text
    ``command.request_refusal`` refuses -- the handler asks that too, and the
    store is the authority; ``command.MAX_OPEN_PER_ASKER`` open for the asker;
    and, for a sub-agent only, ``command.MAX_OPEN_SUBAGENTS`` open between the
    sub-agents of its session. The reply is a ``CommandSettled`` effect.

    **``at`` is the wall clock** (``time.time``) on every command intent, and
    has no default: these records are written to files beside the runner's own
    stamps, and the frame's clock is monotonic.
    """

    node_id: NodeId  # the asker
    command: Command
    # None when nobody is waiting to be told, as on ``TaskDeclared``.
    request_id: str | None
    at: float


@dataclass(frozen=True, slots=True)
class CommandApproved:
    """
    The operator said: run this.

    **The operator's alone.** ``node_id`` None marks it as theirs and the arm
    applies nothing that names a node.

    **``text`` is what runs**, and nothing else is: the arm never reads the
    string the agent asked for. It is the operator's edit or the asked string
    as the row sent it, and it is held to ``command.command_refusal`` either
    way. ``shell``, ``cwd`` and ``timeout_s`` are the shell's reading of the
    machine and the operator's pick; the timeout must be one of
    ``command.TIMEOUT_CHOICES_S``.

    Applied only to a command that is still only asked, so at most once, and
    not while another command of the same session is running
    (``Snapshot.command_approval_refusal`` is the whole test, and the surface
    asks it before sending). Applied, it records the ``Run`` and orders it with
    an ``effects.CommandToRun``; otherwise it changes nothing and orders
    nothing.
    """

    command_id: CommandId
    text: str
    shell: str
    cwd: str
    timeout_s: float
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class CommandRefused:
    """
    The operator refused a command, with a reason the asker reads back.

    The operator's alone, and only for a command that is still only asked: a
    running one is stopped, not refused. ``reason`` is stored as it is given and
    may be empty; one over ``model.MAX_COMMAND_REFUSAL_CHARS`` is not applied
    and not cut.
    """

    command_id: CommandId
    reason: str
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class CommandWithdrawn:
    """
    A command was taken back: by the agent that asked for it, or by its
    session's lead stopping that agent.

    Applied only while the command is still only asked: nobody retracts one the
    operator has approved -- that one is running. The reply is a
    ``CommandSettled`` effect.

    ``stop_reason`` None is the asker's own withdrawal, and ``node_id`` is the
    asker: an agent cannot close another agent's request. Text is the lead's
    stop (``bus.stop_agent``), and ``node_id`` is that lead, as for
    ``DecisionWithdrawn``: the root of the asker's own session, for a
    sub-agent's command. The outcome carries the reason
    (``command.Withdrawn.stop_reason``).
    """

    node_id: NodeId  # the asker, or for a stop the lead
    command_id: CommandId
    request_id: str | None
    at: float
    stop_reason: str | None = None


@dataclass(frozen=True, slots=True)
class GrantsArmed:
    """
    The operator armed ``grants`` for ``session_id``: the grant templates an
    agent of that session may run with no person reading the run.

    **The operator's alone.** ``node_id`` None marks it as theirs and the arm
    applies nothing that names a node.

    The set replaces whatever the session had armed, and an empty one disarms
    it. Held on the session's root record (``AgentRecord.armed_grants``), so it
    is applied only once that record exists, and a resume, which builds the
    record again (``AgentSpawned``), starts with nothing armed until this is
    sent again for it. More than ``grant.MAX_TEMPLATES`` is not applied.
    """

    session_id: str
    grants: tuple[Grant, ...]
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class CommandGrantedRun:
    """
    An agent ran a command under a grant the operator armed for its session.

    ``command`` is built by the handler, with its ``run`` already made:
    ``approval`` ``Granted``, no shell, ``text`` the grant's argument vector
    quoted, and ``cwd`` the run's own empty directory
    (``commandrun.granted_cwd``), which the store cannot compute and the runner
    refuses any other than. ``asked`` is the run's ``text``: nobody asked
    anyone, and the record shows what ran.

    The store does not take its word for the rest. Refused: an id that is not a
    command id, or one it already holds; a run that is not ``Granted``, or whose
    ``asked`` is not its ``text``; a command naming an asker other than
    ``node_id``; a grant that is not one of those armed for the asker's session;
    texts ``command.request_refusal`` refuses; a timeout not in
    ``command.TIMEOUT_CHOICES_S``; and another command of the session running.
    Accepted, the command is recorded running and ordered to run with an
    ``effects.CommandToRun``, as an operator's approval is. The reply is a
    ``CommandSettled`` effect either way.

    **``at`` is the wall clock**, as on every command intent.
    """

    node_id: NodeId  # the asker
    command: Command
    request_id: str | None
    at: float


@dataclass(frozen=True, slots=True)
class CommandReviewed:
    """
    An agent of the asker's session filed its read of a command
    (``command.Review``).

    Applied only for an agent of the session the command was asked in that is
    not its asker, once per agent and command, with a finding
    ``command.review_refusal`` passes; in any state of the command, since a
    review changes nothing about it. ``role`` is what the session calls the
    reviewer, as the handler read it. ``at`` is the wall clock, as on every
    command intent. The reply is a ``CommandSettled`` effect, and nothing
    else: no run waits on it.
    """

    node_id: NodeId  # the reviewer
    command_id: CommandId
    role: str
    finding: str
    request_id: str | None
    at: float


@dataclass(frozen=True, slots=True)
class CommandStopAsked:
    """
    The operator asked for a running command to be killed.

    The operator's alone, and only for a running command. The first one stamps
    ``Command.stop_asked_at``; every one orders the kill with an
    ``effects.CommandToStop``, which is safe to repeat. It ends nothing: the end
    is the runner's to report (``CommandEnded``).
    """

    command_id: CommandId
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class CommandEnded:
    """
    A command the operator approved has ended, and ``end`` is how.

    **Not an agent's to send.** The shell emits it from the runner's report,
    with no node, and the arm applies nothing that names one.

    Applied only to a running command -- one with a run and no end -- and so
    once: a second changes nothing. ``NotStarted`` is among the ends it may
    carry, for an approved command no process came of. An ``end`` that cannot
    close an approved command (``command.precludes_run``) is not applied.

    The one exception to "once" is a command left running unsupervised
    (``Command.unsupervised``), which has an end already, an ``EndUnknown``
    that names what was found alive. For that command an ``EndUnknown`` is
    applied in its place: the shell looked again, and the new one names what is
    there now, or nothing; or the operator released the session it held, and
    the new one says so (``EndUnknown.released``), which only such a command
    may be given. No other end replaces one.
    """

    command_id: CommandId
    end: End
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class CommandsRead:
    """
    An agent asked what has become of the commands it may read. The reply is an
    ``effects.CommandsDelivered`` holding every one of them, ended or not: its
    own, and for the root of a session every command asked in that session
    (``Snapshot.commands_readable_by``).

    A read, a mark and a question at once, as ``DecisionsRead`` is. The mark is
    ``Command.first_delivered_at``, set once, on ``command_id`` alone and only
    when it has ended and the reader asked for it, or is its session's root and
    its asker is a sub-agent that can no longer run: the one reply the result
    is in. A read that names none is a list and marks nothing, and the root
    reading the command of a sub-agent that can still run marks nothing
    either. What it marked is said in ``CommandsDelivered.marked``, for the
    shell to keep on disk.

    ``node_id`` is the gate's, so no argument an agent writes widens what it is
    shown.
    """

    node_id: NodeId  # the reader
    request_id: str
    at: float
    # The command the reply carries whole, or None for a list of them.
    command_id: CommandId | None = None


@dataclass(frozen=True, slots=True)
class CommandsRestored:
    """
    The commands recorded in a session's files, read at startup
    (``commandfile.restore``), are put where their asker and the operator can
    read them.

    **Nothing open comes out of a file.** A batch holding a command that has
    not ended, one asked in a session other than ``session_id``, or one whose
    id is not a command id, is not ``restore``'s and none of it is applied. A
    command the store already holds is left as the store has it.

    The shell's, with no node; the arm applies nothing that names one. Carries
    no time: every stamp on these records is the file's.
    """

    session_id: str
    commands: tuple[Command, ...]
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class SessionRecalled:
    """
    A session's file was read at startup, and the session is put on the fleet
    as a closed card: a root record with no process behind it.

    **It never replaces anything.** The store builds the record only when it
    holds no record at all under ``session_id`` and no open decision asked under
    it; otherwise this is a no-op. A recall is read off the frame and can land
    after the same session was launched in this window, and a record of
    something that ran here is worth more than a file's account of it.

    Everything it carries is what the file recorded. ``recalled`` holds what has
    no field on a record or would lie in one -- the wall-clock times, how it
    ended, the gate as granted, the cost estimate (``model.Recalled``); the rest
    are the record's own launch facts, None or empty where the file has none.
    The record is DONE whatever ``recalled.ended_how`` says: a session that had
    failed comes back owing nothing.

    No time is carried for the record's own stamps. They are monotonic and this
    process observed no instant of the session's.

    Yields no board record (``boardfacts.outcomes``), and reads no board log:
    the board comes back when the session is resumed.
    """

    session_id: str
    task: str
    model: str
    recalled: Recalled
    cwd: str | None = None
    session_base: str | None = None
    template: str | None = None
    brief: str | None = None
    # The effort the file says the session was last launched asking for, or None
    # for the model's default, so its card's resume opens at that level.
    effort: Effort | None = None
    # No node: nothing an agent did, and the record it makes carries no stamp of
    # this process's clock.
    node_id: NodeId | None = None
    # The session's calls the file says are abandoned and unacknowledged
    # (``fleetsync.recall``), put on the store's clock by the shell. Placed
    # whether or not the card is built -- an abandoned call always reaches the
    # operator -- and only under an id the store does not already hold.
    abandoned: tuple[AbandonedCall, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionDetached:
    """
    The operator took a session off the fleet.

    Honoured only where ``Snapshot.detach_refusal`` gives none: the session's
    root is in a final state (``AgentState.is_final``), every sub-agent of it
    is terminal, and nothing of it is owed. Answered either way with an
    ``effects.SessionDetachSettled`` saying which.

    Terminal is enough for a sub-agent and not for the root. A sub-agent acts
    only through its session's run, so one left FAILED cannot come back while
    the root's run is over; a FAILED root can, on its next message, with its
    client still connected.

    **That is the store's half, and it is not enough on its own.** A snapshot
    does not say whether the pool still has a run under the id. The pool keeps a
    session whose run ended by itself until it is closed or replaced, and a
    launch over a live id reports the old run's end after the new one is
    announced. Whatever emits this asks the pool first and emits nothing while a
    run exists.

    Nothing is removed: the records, the board and its task ids stay in the
    store. The session comes back on the fleet when its root is announced again,
    and on any step after which the rule above stops holding: an agent of it is
    running again, or something of it is owed.
    """

    session_id: str
    # Echoed on the answer. Empty when nobody is parked on it, which is every
    # caller in the window: the app reads the answer by its type.
    request_id: str = ""
    # No node: an operator's act.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class FailedSessionClosed:
    """
    The operator closed a session that had failed and has no run left to close.

    FAILED is terminal and not final: the driver reports an error result with
    its client still connected, and the session's next message makes it an
    ordinary session again, so the store keeps a failed root revivable. A root
    whose run then died, or was never connected, stays in that state for good --
    ``SessionPool.close`` on a session with no run emits nothing -- and a root
    that is not final can never leave the fleet. This is what says that one is
    over: the root becomes DONE and its failure is acknowledged, in one step.

    **Whether a run is left is the shell's to say, and it has to say it.**
    ``run_held`` is what the pool answered when it was asked
    (``SessionPool.has_run``), and it has no default: with a run held this is a
    no-op, and closing that session is the pool's to do, which ends the run and
    reports the end itself. A no-op as well unless the node is a root in FAILED.

    Names the root, as ``FailureAcknowledged`` does: an operator's act, and it
    changes that node's state, which is stamped from the intent's node.
    """

    node_id: NodeId
    run_held: bool


@dataclass(frozen=True, slots=True)
class ChannelLinked:
    """
    The operator linked two leads' sessions as a channel under ``name``.

    Honoured only where ``Snapshot.link_refusal`` gives none: a plain name no
    open channel has, exactly two members, each a session running in this
    window, and an id the store does not hold. Neither member's board is asked
    about: a link keeps its own log. Refused, the store is unchanged and the
    shell says why (``app._record_channels``).

    **The shell mints what the reducer cannot**: ``channel_id`` is a fresh uuid
    and ``at`` is the wall-clock time the channel is created at.

    ``in_force_from`` is a link New Task asked for: the monotonic instant of its
    session's announce, which precedes every call that session makes, and is
    the clock the gate stamps a call on. The store dates the link from it
    (``Snapshot.channel_since``), so the session's first call is never taken
    for one made before its own link. None for a link from the link form,
    dated from the frame that applies it.

    The fact goes to the channel's own log from the shell, never from here
    (``channels.facts.outcomes``).
    """

    channel_id: ChannelId
    name: str
    members: frozenset[str]
    charter: str
    at: float
    # No node: an operator's act.
    node_id: NodeId | None = None
    in_force_from: float | None = None


@dataclass(frozen=True, slots=True)
class ChannelClosed:
    """
    The operator closed the channel ``channel_id``. Allowed whenever the store
    holds it open, whether or not its members are running; a channel already
    closed, or one the store does not hold, is left as it is. Nothing is
    removed: the channel stays, closed at ``at`` (wall-clock, the shell's).
    """

    channel_id: ChannelId
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class LinkCharterEdited:
    """
    The operator replaced the charter of the live link ``channel_id`` with
    ``charter``, as typed, from the link's menu (``ui/charter_form``).

    **Only the operator's.** No bus tool makes one, and the store refuses one
    that names a node, so nothing an agent sends can reach it. Honoured only on
    a link the store holds live, and only when the text differs from the
    charter in force, so an edit that changes nothing is written and told to
    nobody. The length limit is the shell's, as at linking
    (``ui.charter_form.submitted``).

    ``at`` is the wall-clock time of the edit, minted by the shell. The fact
    goes to the link's charter directory from the shell, never from here
    (``channels.facts.charter_facts``).
    """

    channel_id: ChannelId
    charter: str
    at: float
    # No node: an operator's act. One that names a node is refused.
    node_id: NodeId | None = None


# The longest trigger, or text left behind, a pause holds, in characters: a
# paragraph each. Both are read by the lead at the link's other end, and their
# record has to fit one ``files.MAX_RECORD_BYTES`` with room to spare.
MAX_PAUSE_TEXT_CHARS = 2000


@dataclass(frozen=True, slots=True)
class LinkPaused:
    """
    A pause set on the link ``channel_id``, or set again over the one it holds
    (planning/2026-11-20-a-lead-reads-what-is-pending.md, R6 and R11): by the
    member lead ``node_id`` names, through ``pause_link``, or by the operator,
    from the link's menu, with no node.

    **Who set it is the node and not an argument**: the store writes
    ``Pause.set_by`` from ``node_id`` -- the lead's session, or the operator for
    none -- so a lead cannot say the operator set its check-in, which is what
    tells pause-3 a check-in that counts toward the wake chain from one that
    does not.

    Honoured only on a link the store holds live, by a member's lead or the
    operator, for a pause the link can hold (``Pause.fits``) whose two texts are
    within ``MAX_PAUSE_TEXT_CHARS``; otherwise the store is unchanged. A pause
    already held is replaced, lifted or not. **The shell mints** ``at``, the
    wall-clock instant it is set at; ``check_in`` is a wall-clock instant too.
    """

    channel_id: ChannelId
    paused: str
    trigger: str
    owner: PauseParty
    check_in: float
    left_behind: str
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class LinkPauseLifted:
    """
    The pause in force on ``channel_id`` is lifted, by the member lead
    ``node_id`` names or by the operator, with no node, at ``at`` (wall clock,
    the shell's). The pause stays in the store with who lifted it and when,
    for both members to be told. A link with no pause in force, a caller who is
    not a member's lead, and a link not live are left as they are.
    """

    channel_id: ChannelId
    at: float
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class LinkCheckInDue:
    """
    The shell's word that the wall clock has reached the check-in of the pause
    on ``channel_id`` that was set at ``set_at`` with check-in ``check_in``
    (R10 of planning/2026-11-20-a-lead-reads-what-is-pending.md). The two
    instants name the pause, wall clock as ``Pause`` holds them, so a word
    about a pause renewed or lifted since does nothing.

    The store tells it once per pause and check-in (``model.CheckInTold``): a
    wake to its owner's lead, or a ``model.CheckInDue`` row for the operator
    when the operator owns it or the owner cannot be woken. The shell compares
    each frame (``app._check_for_due_check_ins``), because the reducer reads
    no clock.
    """

    channel_id: ChannelId
    set_at: float
    check_in: float
    # No node: the shell's, as ``SessionSettled`` is.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class ChannelsRestored:
    """
    The links the channel logs held that restore as they were, read once at
    startup before any session can start (``channels.log.restore_all``). A link
    withheld there -- its log short or stopped, or several live under one name
    -- is not here, and so never enters the store. A channel the store already holds
    under an id is left as the store has it. The shell's, with no node; every
    time on these records is the log's.

    ``messages`` is link mail read from the links' own logs
    (``channels.facts.conversation``), on the store's clock. The shell reads
    every link's conversation at startup and hands each message to the store
    when a session it is from or to is launched, straight behind that root's
    announce and ahead of its ``SessionSettled``, so restored mail wakes a
    resumed lead as mail sent in the run does. The store places a message only
    while a root record of its sender's or its recipient's session is there,
    and only under an id it does not hold: mail between two sessions with no
    card stays with the shell (planning/2026-11-20-a-link-owns-its-conversation.md,
    R5). Again the same message changes nothing.
    """

    channels: tuple[Channel, ...]
    node_id: NodeId | None = None
    messages: tuple[Concern, ...] = ()
    # Each link's pause as its pause log folds (``channels.facts.paused``), by
    # link id, wall clock as written. Placed only for a link the store holds
    # after this step and has no pause for: a pause set in this run is newer
    # than any the log held at startup.
    pauses: tuple[tuple[ChannelId, Pause], ...] = ()
    # Each closed link's leads still to be told it closed with mail on it, as its
    # told log folds (``channels.facts.untold``), by link id. Taken only for a
    # link the store holds closed, and only where this run has set none
    # (``store.waking``): it is ``PeerWakes.closed_untold`` carried across a restart.
    untold: tuple[tuple[ChannelId, frozenset[str]], ...] = ()
    # Of the links in ``untold``, those a relink's sweep closed, and those whose
    # conversation the sweep could not read, as the told log folds
    # (``channels.facts.Untold``): ``PeerWakes.closed_swept`` and
    # ``closed_unknown`` carried across a restart with who is to be told.
    untold_swept: frozenset[ChannelId] = frozenset()
    untold_unknown: frozenset[ChannelId] = frozenset()
    # Each link's leads still to be told of a lift, as its told log folds
    # (``channels.facts.remembered``), by link id, with the lifted pause's
    # ``set_at``. Taken only where the pause the link holds after this step is
    # that one, lifted, and this run has set none: it is
    # ``Snapshot.lift_untold`` carried across a restart.
    lifts: tuple[tuple[ChannelId, float, frozenset[str]], ...] = ()
    # Each link's latest check-in told, as its told log folds, by link id: the
    # pause's ``set_at``, its ``check_in`` and whether the operator was told.
    # Taken only where that pause is in force after this step and this run has
    # marked none (``store.waking``): it is ``PeerWakes.check_in`` carried
    # across a restart, so the shell's word that it passed tells nobody again.
    checked_in: tuple[tuple[ChannelId, float, float, bool], ...] = ()
    # Each live link's stops of a member still to be told to the lead at its
    # other end, as its told log folds (``channels.facts.stopped``), by link id,
    # each stop's ``at`` put on this run's clock. Taken only for a link the
    # store holds live, a session the link joins, and where this run has
    # recorded no stop of that session (``store.waking``): it is
    # ``PeerWakes.stopped`` carried across a restart.
    stopped: tuple[tuple[ChannelId, PeerStop], ...] = ()
    # Each link's contracts as their journals fold (``channels.contracts.read``),
    # by link id, read beside its conversation. Placed as ``ContractsRead`` places
    # them, and only for a link the store holds after this step.
    contracts: tuple[tuple[ChannelId, tuple[ContractFold, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class LinkSwept:
    """
    A relink's sweep closed ``channel``, an earlier link under the name just
    linked, and its conversation left mail for ``untold``, its members, to be
    told of (``channels.log.SweptClose``, ``channels.facts.LinkLeftUntold``).
    Emitted mid-run, as the shell drains the sweep's report; a startup restore
    is ``ChannelsRestored``.

    ``channel`` is the link as the sweep closed it: never live. The store holds
    it if it does not yet, and each of ``untold`` on it is told as for a close
    in this run: woken now if running, at its next ``SessionSettled`` if not,
    and let go by its next read (``store.waking``). A link the store already
    held is the store's own close to tell of, and this changes nothing for it.
    The link's mail needs no carrying: the store takes link mail for a link it
    does not hold (``records.channel_as_linked``), handed over at each member's
    launch from the startup read. The shell's, with no node.

    ``unknown`` says the sweep could not read the conversation, so whether it
    left mail is not known (``channels.log.SweptClose.unknown``): its members
    are told so, with no count, and never as though it left nothing.
    """

    channel: Channel
    untold: frozenset[str]
    node_id: NodeId | None = None
    unknown: bool = False


@dataclass(frozen=True, slots=True)
class ContractsRead:
    """
    Contracts on one link as the shell just read their journals from disk
    (``channels.contracts.read``), each folded whole: after a contract tool's
    write landed -- a publish, a forward, a confirmation, a read -- and never
    instead of one. The store keeps each as its copy of that journal
    (``Snapshot.contracts``) and derives from it; it folds nothing itself, so
    what it holds is what the disk said.

    **Placed only when it covers what the store holds** (``contract_covers``).
    Two calls on one contract each read the journal after their own append, and
    their intents may arrive in either order; every append adds to a fold and
    takes nothing away, so of two reads the later one covers the earlier, and
    the earlier one arriving second is dropped rather than put back over it.
    A link the store does not hold places nothing.
    """

    channel_id: ChannelId
    contracts: tuple[ContractFold, ...]
    # The shell's, as ``ChannelsRestored`` is: the journal is the record of who
    # did what, and this only carries it.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class SessionSettled:
    """
    A session the pool has just taken is in the store with whatever board it
    has: its log's ``BoardRestored`` has been applied, or it has none to
    restore. The instant peer mail already waiting for it may wake it
    (Decided 10, at resume), and not before: the root's announce is applied
    ahead of its restore (``app._open_board_log``), so a wake decided at the
    announce would be decided before the board was in the store.

    Emitted by the shell straight behind the restore on the same queue, with
    no await between, so it is applied after the restore and before anything
    the session says -- or, for a session the pool holds behind a run still
    ending under its id, straight behind its announce, which is after that
    run's end (``app._launch``). A wake for this session left pending from an
    earlier run is dropped first: whatever became of that wake, it did not
    reach this run.
    """

    session_id: str
    # No node: the shell's, as ``BoardRestored`` is.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class WakeChainReleased:
    """
    The operator let a link's held wakes go (``model.WakeChainHeld``): its
    chain starts again from nothing, and each lead whose wake was held and has
    a message on it that is not quiet is woken now. A link with nothing held
    is left as it is.
    """

    link_id: ChannelId
    # No node: an operator's act.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class PeerWakeSent:
    """
    The shell let go of a peer wake it held for ``session_id`` on
    ``link_id``: sent it, or dropped it as having nothing to read or nobody
    to read it (``app._send_wakes``). The session is no longer pending on
    the link, so its next message wakes it again.

    ``covered`` is the mail the sent line counted, by id, and empty for a
    wake dropped unsent. A message filed between the send and this intent's
    apply was coalesced into a wake that did not count it, so the store asks
    a wake for any that is not quiet and not covered.

    ``told`` is the same for the decisions raised on the link that the sent
    line named (``model.PeerWakes.untold``): each is no longer owed a wake,
    and one raised between the send and the apply is woken for again.

    ``reasons`` are what the session was woken for on the link
    (``model.WakeReason``): its mail, a stop of the lead across it, or its
    pause's check-in. Only a wake for its mail is the one the store holds
    pending, so only one among them lets go of what the link owed it; the
    others are recorded (``model.WakeSpent``) and nothing more.

    ``undelivered`` is the pool's later word on a wake an earlier one of
    these said was handed over: no session took it (``SessionPool.wake``
    answered False, or raised), and ``dropped`` says why. It marks only what
    became of that wake, and nothing the link owes.
    """

    session_id: str
    link_id: ChannelId
    covered: frozenset[ConcernId] = frozenset()
    told: frozenset[DecisionId] = frozenset()
    # No node: the shell's, as ``SessionSettled`` is.
    node_id: NodeId | None = None
    # Why the shell let the wake go unsent, in its words, or None when it was
    # handed to the pool. Said rather than read off ``covered``: a wake sent
    # only for the questions its lead owes (``PeerWakes.owing``) covers and
    # tells nothing either, and ``read_links`` says which it was
    # (``model.WakeSpent``).
    dropped: str | None = None
    reasons: frozenset[WakeReason] = frozenset({WakeReason.PEER_MESSAGE})
    undelivered: bool = False


@dataclass(frozen=True, slots=True)
class DecisionWakeSent:
    """
    The shell sent ``session_id`` a wake naming ``decisions`` as answered or
    dismissed (``app._send_wakes``). The store marks each one raised on a
    channel by the lead across it as told to this lead
    (``model.PeerWakes.heard``), so a resume does not name it again.

    Said only for a wake that went: one dropped because its session failed,
    was closed or left the fleet before the shell sent it is said nothing of,
    so its decisions stay untold and are named at the session's next
    ``SessionSettled``.
    """

    session_id: str
    decisions: frozenset[DecisionId]
    # No node: the shell's, as ``PeerWakeSent`` is.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class PeerQuestionAged:
    """
    The shell's word that the question between leads ``concern_id`` has gone
    unanswered for the age the operator set (``Settings.peer_answer_age_s``),
    measured from when its lead was handed it (Decided 11). The shell holds a
    one-shot timer per question (``app._age_questions``) and sends this when it
    runs out, since the reducer reads no clock and nothing else is applied
    while every session is idle.

    The store raises a ``model.PeerQuestionUnanswered`` row for it if the
    question is still owed an answer (``Snapshot.awaiting_answer``), and does
    nothing otherwise: an answer that crossed this on its way is not undone.
    """

    concern_id: ConcernId
    # No node: the shell's, as ``SessionSettled`` is.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class HeldMailDismissed:
    """
    The operator dismissed a ``model.PeerMailHeld`` row: the mail it counted,
    ``concerns``, raises no row again in this run. The mail is kept: this
    ends the row, and hands nothing over and deletes nothing. Mail not among
    ``concerns`` raises a row of its own.
    """

    concerns: frozenset[ConcernId]
    # No node: an operator's act.
    node_id: NodeId | None = None


@dataclass(frozen=True, slots=True)
class PeerQuestionDismissed:
    """
    The operator dismissed a ``model.PeerQuestionUnanswered`` row: the
    question ``concern_id`` raises no row for the same reason again in this
    run. ``running`` is the row's own (``PeerQuestionUnanswered.running``), so
    a row raised for the lead's session not running is dismissed apart from
    one raised for the age passing: dismissing the first does not hide the
    second after a resume. Nothing is logged and the question is untouched:
    it is still owed, and its lead still reads and answers it.
    """

    concern_id: ConcernId
    running: bool
    # No node: an operator's act.
    node_id: NodeId | None = None


Intent = (
    AgentSpawned
    | FailureAcknowledged
    | StateChanged
    | TopicChanged
    | UsageAccrued
    | ContextPolled
    | ConnectorsPolled
    | ConnectorCallEnded
    | EffortApplied
    | ModelReported
    | CommandReviewed
    | CompactionObserved
    | ApprovalRequested
    | ApprovalResolved
    | ParkAbandoned
    | AbandonedCallAcknowledged
    | AgentFinished
    | SubagentProgress
    | SubagentDelivered
    | AgentResumed
    | AgentRemoved
    | ConcernPosted
    | InboxRead
    | PeerSent
    | PeerInboxRead
    | ConcernEdited
    | ConcernWithdrawn
    | TaskAmended
    | TaskVersionHanded
    | TaskDeclared
    | TaskClaimRequested
    | TaskCompleted
    | TaskReleased
    | TaskClosed
    | TaskWithdrawn
    | BoardRead
    | DigestRead
    | BoardRestored
    | DecisionRaised
    | DecisionAnswered
    | DecisionDismissed
    | DecisionWithdrawn
    | DecisionsRead
    | CommandRequested
    | CommandApproved
    | CommandRefused
    | CommandWithdrawn
    | GrantsArmed
    | CommandGrantedRun
    | CommandStopAsked
    | CommandEnded
    | CommandsRead
    | CommandsRestored
    | SessionRecalled
    | SessionDetached
    | FailedSessionClosed
    | ChannelLinked
    | ChannelClosed
    | LinkCharterEdited
    | LinkPaused
    | LinkPauseLifted
    | LinkCheckInDue
    | ChannelsRestored
    | LinkSwept
    | ContractsRead
    | SessionSettled
    | WakeChainReleased
    | PeerWakeSent
    | DecisionWakeSent
    | PeerQuestionAged
    | HeldMailDismissed
    | PeerQuestionDismissed
)
