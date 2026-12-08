"""
Immutable records that make up the store's world.

Everything here is frozen. The store never edits a record in place; it builds a
replacement and swaps the reference (I3). That is what makes ``Store.snapshot()``
an attribute read rather than a deep copy, which is the difference between a UI
that can rebuild itself every frame in Python and one that cannot.

No record carries a colour, a widget ID, or a scroll position. Presentation state
lives in the UI layer (design §6); mixing the two is how a store stops being a
single source of truth.
"""

from __future__ import annotations

import builtins
import dataclasses
import enum
import json
import math
import posixpath
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePath
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol, get_args

from . import drawable, ids
from .channels.records import (
    AS_OF_OTHER_LINK_REF,
    EVERY_CHANNEL,
    LINK_MEMBERS,
    WITHDRAW_PEER_TOOL,
    Channel,
    ChannelId,
    Charter,
    CitedQuestion,
    EveryChannel,
    LinkRefusal,
    MoveOwner,
    Pause,
    PeerRefusal,
    ThreadMark,
    ThreadWakeHeld,
    WhoseMove,
    WriteRequest,
    _channel_refusal,
    is_channel_name,
)
from .command import (
    TIMEOUT_CHOICES_S,
    Command,
    CommandId,
    CommandState,
    RequestRefusal,
    command_refusal,
    ran,
)
from .gate.diff import DiffText
from .gate.policy import Policy
from .gate.tools import PEER_MESSAGE_TOOL, peer_channel
from .grant import Grant
from .transcript import Transcript

if TYPE_CHECKING:
    # Types only: ``worktree`` reads the disk and the core imports no reader
    # (tests/test_layers.py). ``InPlace`` names what git said of a directory.
    from .worktree import BaseNotACommit, Checkout, GitFailed

# (session_id, agent_id). Root sessions have agent_id None; sub-agents carry the
# agent_id the SDK reports on their tool-lifecycle hooks. The SDK's own note is
# that parallel sub-agents interleave over one control channel and agent_id is
# the only reliable way to attribute a hook to the right one -- so this pair is
# identity, and it is also the basis for every ImGui widget key (I6). Never a
# list index, which reorders.
NodeId = tuple[str, str | None]


class AgentState(enum.Enum):
    """
    Where an agent is in its lifecycle.

    SPAWNING -> THINKING <-> CALLING_TOOL -> AWAITING_APPROVAL -> RUNNING_TOOL
                                          \\-> (auto-approved) -/
      -> SUPERVISING     (turn over, sub-agents still running)
      -> AWAITING_INPUT  (turn over, session live, operator may send another)
      -> DONE | FAILED | CANCELLED | RATE_LIMITED

    DONE means the operator closed the session, not that a turn ended.
    """

    SPAWNING = "spawning"
    THINKING = "thinking"
    CALLING_TOOL = "calling_tool"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING_TOOL = "running_tool"
    # A lead whose own turn is over while its sub-agents are still running.
    #
    # It exists because THINKING was what this rendered as, and THINKING is also what
    # a lead mid-turn renders as -- so the surfaces could not tell the operator
    # something that is measured true: a prompt sent now is dispatched now, as its
    # own turn, and answered without waiting for the fan-out
    # (scripts/verify_lead_turn_via_agent_session.py, ANSWERED-IN-WAIT-LOOP). Every
    # surface said the opposite. The state is what lets them stop.
    #
    # It is not an obligation. The lead is waiting on its workers, not on the
    # operator, and nothing is owed -- see ``_needs_you``, which deliberately does
    # not list it.
    SUPERVISING = "supervising"
    # Turn finished, session still connected, ready for another prompt. Idle, like
    # AWAITING_APPROVAL: a conversation paused on the operator must cost nothing.
    # This is what DONE used to be mistaken for -- an agent that has asked a
    # question and one that has finished the job are not the same thing, and
    # rendering both as DONE is what made a waiting agent look complete.
    AWAITING_INPUT = "awaiting_input"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RATE_LIMITED = "rate_limited"

    @property
    def is_active(self) -> bool:
        """
        Whether this state should hold the render loop at full speed (§4.2).

        AWAITING_APPROVAL is deliberately *not* active: an agent parked on human
        review is the normal resting state of this tool, and it must cost nothing
        (I8). An orchestrator that spins at 60fps while waiting on its operator has
        its idle behaviour exactly backwards.

        SUPERVISING is not active either, for the same reason one step removed: the
        lead is parked on its workers and doing nothing itself. The workers are
        separate nodes carrying their own states, so a fan-out with anything running
        in it already holds the loop at full speed through them -- counting the lead
        as well would be counting the same work twice, and a fan-out where every
        worker is itself parked on the operator is a tree that should idle.
        """
        return self in _ACTIVE_STATES

    @property
    def is_terminal(self) -> bool:
        """Whether no further transition is expected without operator action."""
        return self in _TERMINAL_STATES

    @property
    def is_final(self) -> bool:
        """
        Whether this is an end an ordinary status update cannot undo
        (``FINAL_STATES``). Narrower than ``is_terminal``: FAILED is terminal and
        not final.
        """
        return self in FINAL_STATES


_ACTIVE_STATES = frozenset({AgentState.THINKING, AgentState.CALLING_TOOL, AgentState.RUNNING_TOOL})
_TERMINAL_STATES = frozenset({AgentState.DONE, AgentState.FAILED, AgentState.CANCELLED})

# A root in one of these is inside a turn, and the shell keeps every wake for its
# session until the turn ends (``app._MID_TURN``, which must equal this:
# ``tests/test_liveness.py`` holds them to it). Here so that what ``read_links``
# says of a wake ordered and not yet sent is read off the store and agrees with
# what the shell does with it.
MID_TURN = frozenset(
    {
        AgentState.THINKING,
        AgentState.CALLING_TOOL,
        AgentState.AWAITING_APPROVAL,
        AgentState.RUNNING_TOOL,
        AgentState.RATE_LIMITED,
    }
)

# The ends that cannot be undone by an ordinary status update.
#
# A narrower question than ``AgentState.is_terminal``, and deliberately not the
# same set. ``is_terminal`` asks whether another transition is expected without
# the operator; this asks who is allowed to contradict the end, and only
# ``AgentFinished`` and ``AgentResumed`` are.
#
# FAILED is absent on purpose. A session that errored and then answered is an
# ordinary session again (see the store's StateChanged arm), and that recovery
# arrives as a plain StateChanged because nothing announces it -- the driver
# re-asserts a standing failure afterwards rather than suppressing the recovery.
# The driver reports an error result as FAILED with its client still connected,
# so a FAILED root is not evidence that its process has gone.
#
# DONE and CANCELLED make the opposite statement: somebody ended this agent. A
# sub-agent's SubagentStop fires once, and the wake that can follow it comes in as
# a second SubagentStart, which the driver translates to ``AgentResumed`` -- so
# nothing legitimate reaches a finished sub-agent through StateChanged. What does
# reach it is its own last AssistantMessage: the message stream is buffered while
# the control frame carrying the stop is dispatched straight away, so the answer
# translates into a THINKING that lands after the end it preceded.
#
# Here and not in the store because two questions are asked of it outside the
# reducer's arms: whether a session may leave the fleet
# (``Snapshot.detach_refusal``) and what has become of a decision's asker.
FINAL_STATES = frozenset({AgentState.DONE, AgentState.CANCELLED})

# The two topics a turn ending lands on. An interrupted turn is not a terminal
# state -- interrupt is the recoverable lever, so the session stays messageable --
# which leaves the topic as the only carrier for "your interrupt landed".
#
# They live here, next to the states they accompany, because both the driver that
# writes them and the ``needs_you`` projection that reads them need the same
# spelling, and a row and an inbox entry disagreeing about whether a turn was
# interrupted is worse than either being wrong alone.
AWAITING_TOPIC = "waiting for you"
INTERRUPTED_TOPIC = "interrupted - waiting for you"

# What a lead is doing between its own turn ending and its workers finishing.
#
# Here rather than spelled in the driver for the same reason as the two above: the
# topic column is the row's one line of prose, and it has to agree with what
# ``compose`` tells the operator they can do about it. Two spellings of the same
# situation is how a row and a pane end up contradicting each other.
SUPERVISING_TOPIC = "supervising its sub-agents - you can send now"

# What a sub-agent was last doing when its session failed under it. It is ended
# CANCELLED and owes the operator nothing of its own -- the root's failure is the
# session's one row (``driver.AgentSession._settle_subagents_at_run_end``) -- so
# this is what tells it from a sub-agent of a session somebody closed.
ENDED_WITH_SESSION_TOPIC = "ended with its session"

# The topic of a record recalled from a session file: a session this process has
# not run. One word, because the card says how and how long ago from
# ``Recalled`` and a second account of that here could disagree with it.
RECALLED_TOPIC = "closed"


@dataclass(frozen=True, slots=True)
class UsageRollup:
    """
    Token and cost totals accumulated over a session. This is the *money* axis.

    Cumulative and monotonic, which is what separates it from ContextSnapshot:
    this is what has been spent, not what is currently resident. The two are
    deliberately not shown together -- see ContextSnapshot.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    # The SDK's own client-side estimate. Not authoritative billing; label it as an
    # estimate wherever it is shown.
    total_cost_usd: float = 0.0

    def plus(self, other: UsageRollup) -> UsageRollup:
        return UsageRollup(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_creation_input_tokens=(
                self.cache_creation_input_tokens + other.cache_creation_input_tokens
            ),
            cache_read_input_tokens=self.cache_read_input_tokens + other.cache_read_input_tokens,
            total_cost_usd=self.total_cost_usd + other.total_cost_usd,
        )


class ContextPressure(enum.Enum):
    """
    Coarse read on session health, derived once where the poll lands.

    Panels branch on this rather than doing arithmetic on token counts, which keeps
    the retire-or-continue judgement in one place instead of spread across the UI --
    and keeps division off the per-frame render path.
    """

    NOMINAL = "nominal"
    NEARING_COMPACTION = "nearing_compaction"
    # Sticky: once a session has compacted it has already lost reasoning, and no
    # later drop in occupancy undoes that.
    COMPACTED = "compacted"


@dataclass(frozen=True, slots=True)
class ContextSnapshot:
    """
    Context-window occupancy: a *session-health* signal, not a spend meter.

    This exists to answer one question -- "is this session about to be compacted,
    and should I retire it and start a fresh one?" Compaction discards the reasoning
    that got the agent here, and what comes after is worse at anything that depended
    on it. The number is here so the operator can pre-empt that, not to ration
    anything. Money is UsageRollup's job and belongs in a different widget.

    Polled, not pushed (``get_context_usage()`` is a control request), so it is
    always slightly stale -- carry ``polled_at`` and let the UI say how stale rather
    than implying it is live.

    ``max_tokens`` is the effective ceiling, already reduced by the autocompact
    buffer; ``raw_max_tokens`` is the model's nominal window and is only worth
    showing as context for the gap between them.
    """

    used_tokens: int
    max_tokens: int
    raw_max_tokens: int
    percentage: float
    auto_compact_enabled: bool
    auto_compact_threshold: int | None
    model: str
    polled_at: float
    # Counted from the PreCompact hook. "This session has compacted twice" is a much
    # stronger retire signal than any occupancy percentage: it reports damage already
    # done rather than damage predicted.
    compactions: int = 0
    last_compaction_at: float | None = None

    def with_compaction_history(self, compactions: int, last_at: float | None) -> ContextSnapshot:
        """
        Carry compaction history onto a freshly polled occupancy reading.

        A poll reports what is resident now and knows nothing about what was
        discarded earlier, so without this the count would reset on every poll and
        COMPACTED would flicker back to NOMINAL as soon as the bar dropped -- which
        is precisely the moment it is most wrong.
        """
        return dataclasses.replace(self, compactions=compactions, last_compaction_at=last_at)

    @property
    def tokens_until_compaction(self) -> int | None:
        """
        Headroom before autocompact fires, which is the number worth showing.

        None when there is no threshold to measure against -- either autocompact is
        off, or the CLI did not report one. Callers must not fall back to max_tokens
        here: that would silently answer a different question.
        """
        if not self.auto_compact_enabled or self.auto_compact_threshold is None:
            return None
        return max(0, self.auto_compact_threshold - self.used_tokens)

    def pressure(self, warn_fraction: float = 0.15) -> ContextPressure:
        """
        Coarse health, warning when within ``warn_fraction`` of the threshold.

        Measured against the compaction threshold rather than the window size,
        because the threshold is where the damage happens. Falls back to raw
        occupancy only when no threshold is available.
        """
        if self.compactions > 0:
            return ContextPressure.COMPACTED
        headroom = self.tokens_until_compaction
        if headroom is None:
            # No threshold to aim at, so occupancy is all there is. Deliberately
            # conservative: near-full without autocompact means a hard stop ahead.
            frac = self.used_tokens / self.max_tokens if self.max_tokens else 0.0
            return (
                ContextPressure.NEARING_COMPACTION
                if frac >= 1.0 - warn_fraction
                else ContextPressure.NOMINAL
            )
        threshold = self.auto_compact_threshold or 0
        if threshold and headroom <= threshold * warn_fraction:
            return ContextPressure.NEARING_COMPACTION
        return ContextPressure.NOMINAL


@dataclass(frozen=True, slots=True)
class PendingApproval:
    """
    A tool call parked in front of the operator.

    Pure data on purpose. The ``asyncio.Future`` that actually unblocks the agent
    lives in the Bridge, keyed by ``id``. If it lived here, every consumer of the
    store would be holding a handle into another thread's event loop, and the store
    would stop being testable without asyncio.
    """

    id: str
    node: NodeId
    tool_name: str
    tool_use_id: str
    # The call exactly as the agent made it. Not for drawing: see ``args``.
    raw_args: Mapping[str, Any]
    summary: str
    # ``time.monotonic()``, never ``time.time()``. This is the ``since`` an
    # ``ApprovalNeeded`` carries, so it is subtracted from the frame clock and sorted
    # against ``state_since`` and ``ended_at``, both of which are monotonic. An epoch
    # reading here is not merely a different origin: it is larger than every genuine
    # one, so it sorts last in a list ordered oldest-first, and the negative age it
    # produces clamps to "0s" -- the longest wait in the queue rendering as the
    # newest. Stamped by whoever builds the record; pinned by a test over every
    # construction site in ``pptmstr/``, because there is no seam that can enforce it.
    requested_at: float
    # Unified diff for file-mutating tools; None when the tool has no diff to show
    # (Bash, network calls) and the summary carries the whole story.
    diff: str | None = None
    # The before/after texts ``diff`` was rendered from; None exactly when the tool
    # has nothing diff-shaped. Both are carried although one follows from the other:
    # ``diff`` is ``gate.diff.render_texts`` of this, and deriving it on read would put
    # ``difflib`` over a whole file on the frame path for as long as the call is
    # parked. Built from one ``gate.park.diff_texts`` call at the construction site,
    # so the two cannot describe different reads of the file.
    #
    # Holds the file's whole text, twice for a whole-file Edit, in every snapshot
    # until the approval settles -- about what ``diff`` already costs for a Write
    # that replaces a file, and more than it for a one-line Edit to a large one. In
    # memory only: nothing persists a ``PendingApproval``.
    texts: tuple[DiffText, ...] | None = None
    # ``raw_args`` as a pane may draw them (``drawable``), where that is another
    # mapping; None where the arguments are drawable as they are, which is nearly
    # always. Read through ``args``. Set by the reducer when the call enters the
    # store, and held rather than derived on read because the panes key their views
    # on the identity of what they are handed: a derivation per frame would be a
    # new mapping per frame for exactly the calls that have one.
    shown_args: Mapping[str, Any] | None = None
    # Where in ``summary`` the description of the lead a call across a link
    # reaches stands, as a [start, end) span of characters; None on every other
    # row, and where the description was cut out of ``summary``. Set by the
    # store with the row (``store.approvals._peer_row``) and read by the pane that clips
    # the row to its width, so that the description gives way before the
    # subject does (``ui.inbox.summary_shown``).
    summary_peer: tuple[int, int] | None = None
    # Each file a ``publish_contract`` names, as the call gives it, to its size in
    # bytes when the call parked, or None where it could not be read; None on every
    # other call. Measured once by ``gate.park.contract_sizes`` at the construction
    # site and held, not derived, for ``texts``' reason: it needs the disk, and the
    # store, which composes the row again whenever a link changes
    # (``store.approvals._peer_row``), is pure. A file that changes size while the
    # call waits shows its size at park.
    measured: Mapping[str, int | None] | None = None
    # For a ``request_session`` call, what pptmstr resolved it to when it parked:
    # the worktree it would make -- placed path, the base commit pinned, and
    # ``main_root``, which the requester's checkout claims for itself -- or why
    # none can be made, which holds the approve. None on every other call, and
    # on a request whose session has no shell to measure it. Measured once, on a
    # worker, for ``measured``'s reason: it needs git (``rev-parse`` and
    # ``worktree list`` only), and the store is pure.
    resolved: RequestResolution | None = None

    @property
    def args(self) -> Mapping[str, Any]:
        """
        The arguments for anything that draws, measures or copies them as text.

        ``raw_args`` is the call exactly as the agent made it, and can hold what no
        text call takes: a lone surrogate raises in every one of ImGui's, and a NUL
        ends the string there. It is read where the call is *acted on* -- the
        editor's draft, which approve sends back to the tool -- and nowhere a
        string is drawn. Every other record field that holds session text is
        drawable as stored.
        """
        return self.raw_args if self.shown_args is None else self.shown_args


class ObligationKind(enum.Enum):
    """
    The five things the operator can owe an agent.

    Named as a closed set on purpose. The whole defect this exists to fix is that
    "waiting on you" had two unrelated implementations and one of them had no
    surface at all, so the count in the status bar was true about approvals and
    silently wrong about everything else.

    The first three are read off a node's state, and a node in one of them has
    stopped. ``DECISION`` is not like that: it is a record an agent filed, the
    agent that filed it may be working, and one node can have several open beside
    any of the other three. ``COMMAND`` is a record too -- a break-glass command
    an agent asked the operator to run -- and its asker carries on in the same
    way. ``WAKE_CHAIN`` is neither: it is pptmstr holding back a wake between
    two leads that have woken each other too often (``WakeChainHeld``), and
    the lead it names is idle because of it.

    ``PEER_QUESTION`` and ``PEER_HELD`` are not owed to an agent at all: they
    tell the operator something about two teams. A lead was handed a question
    from the lead across a link and has not answered it in the age the
    operator set, or cannot answer because its session is not running
    (``PeerQuestionUnanswered``), or peer mail waits for a lead
    on a link that is not live, so nothing will hand it over
    (``PeerMailHeld``). The lead each names may be doing anything.

    ``ABANDONED`` is a call whose wait at the gate ended with nobody answering
    it -- at the hook's timeout, because the session's run ended, or because the
    CLI cancelled it (``CallAbandoned``) -- and the operator is told so until they acknowledge
    it. The agent that made it may be working.
    """

    APPROVAL = "approval"
    QUESTION = "question"
    FAILURE = "failure"
    DECISION = "decision"
    COMMAND = "command"
    WAKE_CHAIN = "wake chain"
    PEER_QUESTION = "unanswered peer question"
    PEER_HELD = "held peer mail"
    CHECK_IN = "check-in due"
    ABANDONED = "abandoned call"


# The kinds that tell the operator about two teams and owe the session they
# name nothing it could act on once it has ended: they do not keep a session on
# the fleet (``Snapshot.detach_refusal``). An unanswered question would
# otherwise hold an ended lead's card up until its link closed, and held mail
# until the operator dismissed it, for something no run of that session acts
# on. A due check-in is the link's, and the operator renews or lifts it from
# the link's menu whatever became of the session. The row stays in NEEDS YOU
# either way.
_ABOUT_TWO_TEAMS = frozenset(
    {ObligationKind.PEER_QUESTION, ObligationKind.PEER_HELD, ObligationKind.CHECK_IN}
)


def _node_key(kind: ObligationKind, node: NodeId) -> str:
    return f"{kind.value}:{node[0]}:{node[1] or ''}"


@dataclass(frozen=True, slots=True)
class ApprovalNeeded:
    """A tool call parked in front of the operator."""

    node: NodeId
    since: float
    summary: str
    approval: PendingApproval

    kind: ClassVar[ObligationKind] = ObligationKind.APPROVAL

    @property
    def key(self) -> str:
        """
        Stable identity for the cursor and for ImGui widget keys.

        Never a position in ``needs_you``. That list is sorted by age and reorders
        whenever anything arrives or is answered, so an index-derived identity
        silently retargets the cursor -- and this is the cursor that decides which
        agent an ``approve`` applies to (I6).

        Keyed on the approval rather than the node, because one node can have
        several calls parked at once.
        """
        return f"{self.kind.value}:{self.approval.id}"


@dataclass(frozen=True, slots=True)
class QuestionPending:
    """
    A turn ended with the session still live, so the agent is waiting to be told
    something.

    Carries no guess at *what* was asked. A turn that ends is either a finished job
    or a question, and the two are indistinguishable from the outside -- inferring
    which from a trailing question mark was considered and rejected when sessions
    became conversational, and re-introducing that guess here to make a prettier row
    summary would be the same mistake at a different layer. The transcript holds
    what was actually said; the inbox row's job is to say that someone is waiting.
    """

    node: NodeId
    since: float
    summary: str

    kind: ClassVar[ObligationKind] = ObligationKind.QUESTION

    @property
    def key(self) -> str:
        """A session has at most one unanswered turn, so the node identifies it."""
        return _node_key(self.kind, self.node)


@dataclass(frozen=True, slots=True)
class SessionFailed:
    """
    A session died. Listed as an obligation because a crashed session is work that
    has stopped and only the operator can decide what happens next -- and because
    the surface that showed it before this existed was nothing at all.
    """

    node: NodeId
    since: float
    summary: str
    error: str | None = None

    kind: ClassVar[ObligationKind] = ObligationKind.FAILURE

    @property
    def key(self) -> str:
        return _node_key(self.kind, self.node)


# -- decisions awaiting the operator ----------------------------------------------

DecisionId = str

# How many decisions one agent may have open at once. Raising one parks nothing in
# front of the operator on any rung -- the queue row is the review -- so this is
# the bound on what one looping agent can put in ``needs_you``, which the status
# bar counts. Small enough to read in one screen of the queue.
#
# Per asker, so that no agent's allowance is spent by another: the root of a
# session is refused a raise only for what it has open itself.
MAX_OPEN_DECISIONS_PER_ASKER = 8

# How many the sub-agents of one session may have open between them. A second
# bound, because a lead can start any number of workers and each has the allowance
# above. It never turns the root away, and a decision whose asker has ended for
# good -- stopped, failed, or gone -- is not counted in it: that decision waits on
# the operator's dismissal, and nothing a working agent can do would free its
# place.
MAX_OPEN_SUBAGENT_DECISIONS = 24

# Each text an asker writes on a decision: the situation, the question, what
# happens if it goes unanswered, the evidence and the recommendation. A decision
# is a question and not a document; the long form belongs in a file the text
# names.
#
# These three and ``MAX_ANSWER_CHARS`` are sized together. ``read_decisions``
# returns one decision with all of them whole, and that reply has to fit the
# bound the bus holds every board read to. tests/test_bus.py holds the sum to it.
# The situation, the options and the sources are not in that reply, so not in
# the sum: a reply that adds them adds them to it.
MAX_DECISION_TEXT_CHARS = 1_000

# The shape a raise takes now: one Markdown ``body`` that holds what is going on,
# each option with what choosing it changes, and the recommendation, under a
# ``question`` that is one line. The body takes the place of the four texts it
# replaces (the situation, the evidence, the recommendation and the options'
# consequences) and so is as long as they were in all. It is fitted into what
# a read by id leaves (``decisiontext._fields_fitted``), as the situation is, so it
# is not in the sum ``MAX_DECISION_TEXT_CHARS`` is sized by.
MAX_DECISION_BODY_CHARS = 4_000

# The question of a raise that has a body: the heading of the card and the line every
# list shows (``decisiontext._MAX_QUESTION_LINE_CHARS``).
MAX_DECISION_QUESTION_CHARS = 300

# One option given as a label, which is the text of a button.
MAX_DECISION_LABEL_CHARS = 80

# A decision's undo path (``Decision.undo``): the steps that reverse it and the
# access they need. Smaller than the other texts because it is sized into the same
# sum and the sum had this much left; as long as a command's undo
# (``command.MAX_UNDO_CHARS``). A longer one names a file.
MAX_DECISION_UNDO_CHARS = 300

# How many tasks a decision may name as blocked.
MAX_BLOCKED_TASKS = 8

# How many options a decision offers (``Decision.options``). Fewer than two is not
# a choice. More than four is a design discussion, which belongs in a file the
# decision's sources name.
MIN_DECISION_OPTIONS = 2
MAX_DECISION_OPTIONS = 4

# One option's name, which is a label and not a paragraph, and its consequence for
# the operator: as long as an undo, so four of them cost about as much reading as
# one long text.
MAX_DECISION_CHOICE_CHARS = 200
MAX_DECISION_CONSEQUENCE_CHARS = MAX_DECISION_UNDO_CHARS

# How many items a decision may name as what it rests on (``Decision.sources``).
MAX_DECISION_SOURCES = 8

# What a surface says under the heading of a field a decision was raised before
# (``Decision.predates``): never an empty body, which reads as an asker with
# nothing to say.
RAISED_BEFORE_THE_FIELD = "raised before this field existed"

# The operator's answer. Refused past this by the ``DecisionAnswered`` arm, and
# never cut: an answer is stored byte for byte or not at all. A surface that
# takes the answer reads this to refuse a longer draft before it is sent, with
# the count, because the arm's refusal has nobody to reply to.
MAX_ANSWER_CHARS = 4_000


class Standing(enum.Enum):
    """
    Whose decision it is, as its asker states it.

    ``OPERATORS`` is one nobody has taken: the work it blocks is waiting for the
    answer. ``TAKEN`` is one the agent already took and went on from, and is
    asking to have ratified -- an answer that disagrees means work to undo, which
    is why the two are never drawn alike.
    """

    OPERATORS = "operators"
    TAKEN = "taken"


@dataclass(frozen=True, slots=True)
class Answered:
    """
    The operator answered. ``text`` is what they typed, byte for byte: never
    stripped, cut, or put on one line. The record exists because a paraphrase
    passed between agents drifts, and an answer tidied here has already begun to.
    """

    text: str
    at: float


@dataclass(frozen=True, slots=True)
class Dismissed:
    """The operator closed it without answering. No answer exists."""

    at: float


@dataclass(frozen=True, slots=True)
class Withdrawn:
    """
    It was taken back before the operator answered. No answer exists.

    ``stop_reason`` None is its asker taking it back. Text is the session's lead
    stopping the asker (``bus.stop_agent``), with the reason the lead gave: the
    asker did nothing, and could not read an answer if one came, since every
    call of a stopped agent is refused.
    """

    at: float
    stop_reason: str | None = None


def may_withdraw(withdrawer: NodeId, asker: NodeId, stop_reason: str | None) -> bool:
    """
    Whether ``withdrawer`` may take back a request ``asker`` put to the operator:
    a decision (``intents.DecisionWithdrawn``) or a command
    (``intents.CommandWithdrawn``).

    Its asker always, as its own act. With a ``stop_reason``, the lead's stop of
    the asker: only the root of the asker's own session, and only for a
    sub-agent's request, since a lead is stopped by nobody. Nobody else, whatever
    reason it gives.
    """
    if stop_reason is None:
        return withdrawer == asker
    return asker[1] is not None and withdrawer == (asker[0], None)


# How a decision ended. A union and not an ``answer`` field beside a state: an
# answer exists exactly when the operator gave one, and with one value for both
# there is no dismissed decision carrying an answer to be explained.
DecisionOutcome = Answered | Dismissed | Withdrawn


class DecisionRefusal(enum.Enum):
    """
    Why an agent's write to a decision did not take effect.

    ``TOO_MANY_OPEN``, ``SESSION_FULL``, ``UNKNOWN_TASK`` and ``ALREADY_RAISED``
    turn a raise away. The first two are apart because what the asker can do next
    differs: ``TOO_MANY_OPEN`` is its own allowance, which it frees by withdrawing
    one of its own, and ``SESSION_FULL`` is the sub-agents' shared one, which it
    may hold none of. ``UNKNOWN_TASK`` is a ``blocks`` naming something that is
    not a task on the asker's board.

    The other three turn a withdrawal away, and are apart for the reason
    ``TaskRefusal`` gives -- a mistyped id, somebody else's decision, and one
    that has already ended are three different things to do next.

    ``NOT_A_LEAD`` and ``NOT_ON_CHANNEL`` turn away a raise on a channel. Only a
    lead speaks across a link, as only a lead sends to a peer, so a worker's
    question for the other team goes through its own lead. ``NOT_ON_CHANNEL`` is
    one member for a name that is not live and for a live link between other
    sessions: a lead may not learn by asking which links it is not on.
    ``LINKED_AFTER`` is ``PeerRefusal.LINKED_AFTER``'s: the live link of that
    name went live after the gate saw the call, so it is not the link the
    decision was raised for.

    ``NOT_APPLIED`` is the member ``_apply`` never returns: the fallback for a
    request the store never saw, as on ``TaskRefusal``.
    """

    NOT_A_LEAD = "not_a_lead"
    NOT_ON_CHANNEL = "not_on_channel"
    LINKED_AFTER = "linked_after"
    TOO_MANY_OPEN = "too_many_open"
    SESSION_FULL = "session_full"
    UNKNOWN_TASK = "unknown_task"
    ALREADY_RAISED = "already_raised"
    NO_SUCH_DECISION = "no_such_decision"
    NOT_THE_ASKER = "not_the_asker"
    ALREADY_ENDED = "already_ended"
    NOT_APPLIED = "not_applied"


@dataclass(frozen=True, slots=True)
class DecisionOption:
    """
    One choice a decision offers the operator, and what choosing it changes for
    them: what they must do next, what gets built or stays unbuilt, what it
    costs, what cannot be undone. Both are the asker's words.
    """

    choice: str
    consequence: str


# The two ways an option's text is refused, checked in this order: no text at all
# (absent, not a string, or blank), then a text over its limit.
OptionTextFault = Literal["missing", "too long"]


@dataclass(frozen=True, slots=True)
class OptionText:
    """
    One text of an offered option, ``key`` naming which, as ``options_read``
    finds it: ``text`` is what was given when it is a string and "" otherwise,
    and ``fault`` is what is refused about it, or None.
    """

    key: Literal["choice", "consequence"]
    text: str
    limit: int
    fault: OptionTextFault | None


@dataclass(frozen=True, slots=True)
class OfferedOption:
    """
    One entry of a raise's ``options``: the entry as ``given``, and its choice
    and consequence in that order, or None for ``texts`` when the entry is neither
    an object nor, where labels are read, text.
    """

    given: object
    texts: tuple[OptionText, OptionText] | None

    @property
    def option(self) -> DecisionOption | None:
        """The option this entry offers, or None when anything in it is refused."""
        if self.texts is None or any(t.fault is not None for t in self.texts):
            return None
        choice, consequence = self.texts
        return DecisionOption(choice.text, consequence.text)


@dataclass(frozen=True, slots=True)
class OptionsRead:
    """
    A raise's ``options`` as the bus files it and the approval gate shows it,
    before either words a refusal (``options_read``).

    ``given`` is whether anything was given at all; ``offered`` is every entry,
    or None when what was given is not a list. A count outside
    ``MIN_DECISION_OPTIONS`` to ``MAX_DECISION_OPTIONS`` is refused
    (``counted``), and so is any entry whose ``option`` is None. Every entry is
    read whatever is wrong with the others, because the gate shows each one;
    the bus words the first fault in entry order.
    """

    given: bool
    offered: tuple[OfferedOption, ...] | None

    @property
    def counted(self) -> bool:
        """Whether the number of entries is one a raise may offer."""
        return (
            self.offered is not None
            and MIN_DECISION_OPTIONS <= len(self.offered) <= MAX_DECISION_OPTIONS
        )

    @property
    def options(self) -> tuple[DecisionOption, ...] | None:
        """The options as filed, or None when the bus refuses them."""
        if not self.counted or self.offered is None:
            return None
        options: list[DecisionOption] = []
        for entry in self.offered:
            if (option := entry.option) is None:
                return None
            options.append(option)
        return tuple(options)


def _option_text(
    entry: Mapping[Any, Any], key: Literal["choice", "consequence"], limit: int
) -> OptionText:
    text = entry.get(key)
    if not isinstance(text, str) or not text.strip():
        return OptionText(key, text if isinstance(text, str) else "", limit, "missing")
    return OptionText(key, text, limit, "too long" if len(text) > limit else None)


def _label_text(label: str) -> OptionText:
    """An option given as a label: its choice, held to ``MAX_DECISION_LABEL_CHARS``."""
    if not label.strip():
        return OptionText("choice", label, MAX_DECISION_LABEL_CHARS, "missing")
    return OptionText(
        "choice",
        label,
        MAX_DECISION_LABEL_CHARS,
        "too long" if len(label) > MAX_DECISION_LABEL_CHARS else None,
    )


def options_read(raw: object, labels: bool = False) -> OptionsRead:
    """
    ``options`` as a raise gives it, read once for the bus (``bus._stated_options``)
    and the approval gate (``gate.rows.raised_decision``), so the two agree by
    construction on what is refused. JSON text is parsed first, since a model
    may send the list that way; a tuple is a list. Each text is kept as written.
    Pure.

    ``labels`` is a raise that has a body, whose options may be plain labels:
    an entry that is text is one option with no consequence of its own, since
    the body says what each changes, and is held to ``MAX_DECISION_LABEL_CHARS``.
    An entry that is an object is read as it always was.
    """
    if raw is None:
        return OptionsRead(given=False, offered=None)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            # json.loads raises RecursionError on text nested past the
            # interpreter's limit; that is unreadable text, refused like any other.
            return OptionsRead(given=True, offered=None)
    if not isinstance(raw, list | tuple):
        return OptionsRead(given=True, offered=None)
    return OptionsRead(
        given=True,
        offered=tuple(
            OfferedOption(
                entry,
                (
                    (
                        _option_text(entry, "choice", MAX_DECISION_CHOICE_CHARS),
                        _option_text(entry, "consequence", MAX_DECISION_CONSEQUENCE_CHARS),
                    )
                    if isinstance(entry, Mapping)
                    else (
                        (
                            _label_text(entry),
                            OptionText("consequence", "", MAX_DECISION_CONSEQUENCE_CHARS, None),
                        )
                        if labels and isinstance(entry, str)
                        else None
                    )
                ),
            )
            for entry in raw
        ),
    )


# What is refused about a raise's ``sources``, the first that applies in this
# order: none given; a null or a blank string, which says nothing; a value that
# is neither a list nor text; an entry that is not text; more entries than
# ``MAX_DECISION_SOURCES``; one longer than ``MAX_ID_CHARS``; one with whitespace
# in it, which is a sentence and taken not to be an id or a path.
SourcesFault = Literal[
    "missing", "null", "blank", "not a list", "not text", "too many", "too long", "not an id"
]


@dataclass(frozen=True, slots=True)
class SourcesRead:
    """
    A raise's ``sources`` as the bus files it and the approval gate shows it,
    before either words a refusal (``sources_read``).

    ``listed`` is every entry as given, a bare value being one entry and a null
    or a blank string none. ``named`` is the text entries stripped, blank ones dropped and each
    once in the order given: what is filed when ``fault`` is None, and empty
    when an entry is not text. Empty and not refused is the asker's statement
    that the decision rests on nothing the operator did not see.
    """

    listed: tuple[object, ...]
    named: tuple[str, ...]
    fault: SourcesFault | None

    @property
    def longest(self) -> str:
        """The longest named entry, the first of equals, or "" for none."""
        return max(self.named, key=len, default="")

    @property
    def sentences(self) -> tuple[str, ...]:
        """The named entries with whitespace in them."""
        return tuple(entry for entry in self.named if any(c.isspace() for c in entry))


def sources_read(raw: object, given: bool) -> SourcesRead:
    """
    ``sources`` as a raise gives it, ``given`` saying whether the argument was
    there at all; read once for the bus (``bus._stated_sources``) and the
    approval gate (``gate.rows.raised_decision``). Pure.

    Required, so an absent one is refused, and so is a null or a blank string:
    each is how JSON says "no value", and only ``[]`` is the asker's statement
    that the decision rests on nothing the operator did not see. Text that
    parses as a JSON list is that list, as ``options_read`` reads options;
    any other text is one entry, so a bare id is one source.
    """
    if not given:
        return SourcesRead((), (), "missing")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            parsed = None
        if isinstance(parsed, list):
            raw = parsed
        elif not raw.strip():
            return SourcesRead((), (), "blank")
    if raw is None:
        return SourcesRead((), (), "null")
    if not isinstance(raw, list | tuple | str):
        return SourcesRead((raw,), (), "not a list")
    listed: tuple[object, ...] = tuple(raw) if isinstance(raw, list | tuple) else (raw,)
    texts = [entry for entry in listed if isinstance(entry, str)]
    if len(texts) != len(listed):
        return SourcesRead(listed, (), "not text")
    named = tuple(dict.fromkeys(entry.strip() for entry in texts if entry.strip()))
    read = SourcesRead(listed, named, None)
    fault: SourcesFault | None = (
        "too many"
        if len(named) > MAX_DECISION_SOURCES
        else (
            "too long"
            if len(read.longest) > MAX_ID_CHARS
            else "not an id" if read.sentences else None
        )
    )
    return dataclasses.replace(read, fault=fault)


# What a source names, as ``source_kinds`` finds it for one reader.
SourceKind = Literal["task", "decision", "command", "message", "path", "unknown"]

# A command id's length: ``ids.COMMAND``'s prefix, ``ids.ID_TIME_FORMAT``'s
# stamp (``YYYYmmddTHHMMSSZ``), a hyphen, and the hex digits.
_COMMAND_ID_CHARS = len(ids.COMMAND.prefix) + 16 + 1 + ids.COMMAND.hex_chars


def _leading_id(entry: str) -> str | None:
    """
    The whole minted id ``entry`` starts with -- a message, decision, task or
    command id, with or without anything after it -- or None.
    """
    if ids.is_command_id(entry[:_COMMAND_ID_CHARS]):
        return entry[:_COMMAND_ID_CHARS]
    for form in (ids.CONCERN, ids.DECISION, ids.TASK):
        head = entry[: len(form.prefix) + form.hex_chars]
        if form.fits(head):
            return head
    return None


def _begins_with_an_id(entry: str) -> bool:
    """
    Whether ``entry`` starts with a whole minted id. "dq-<id>." is such an
    entry, and is an id with a dot after it rather than a file.
    """
    return _leading_id(entry) is not None


def names_a_file_like_an_id(entry: str) -> bool:
    """
    Whether ``entry`` would be a path but for beginning with a minted id:
    "t-<id>.md" is unknown to ``source_kinds``, and "./t-<id>.md" is the path.
    """
    return _begins_with_an_id(entry) and ("/" in entry or "." in entry)


def concern_citable(reader: NodeId, concern: Concern) -> bool:
    """
    Whether ``reader`` may cite ``concern`` as a source: a message inside its
    team when it is of the reader's session, and a peer message only for that
    session's lead and only when the session sent or received it -- a lead's
    own mail, and nothing another channel carried (Decided 12).
    """
    sessions = (concern.sender[0], concern.recipient[0])
    if concern.is_peer:
        return reader[1] is None and reader[0] in sessions
    return reader[0] in sessions


# What may follow an id by slip -- a sentence's full stop, a list's comma, a
# directory's slash -- and is not read as part of what the entry names.
_STRAY_MARKS = ".,;:!?/"


@dataclasses.dataclass(frozen=True, slots=True)
class SourceNamed:
    """
    One entry of a raise's sources as ``sources_named`` reads it for a reader.

    ``named`` is what it is filed as: the id it resolves to for a task,
    decision, command or message, and the entry as given otherwise.
    ``id_shaped_file`` says the entry is unknown only for beginning with a
    minted id that names nothing the reader can read, so that "./" before it
    would make it a path -- the one case a refusal may say so.
    """

    entry: str
    kind: SourceKind
    named: str
    id_shaped_file: bool = False


def sources_named(
    snap: Snapshot, reader: NodeId, sources: Iterable[str]
) -> tuple[SourceNamed, ...]:
    """
    What each of ``sources`` names for ``reader``, in order: the one rule
    ``bus.raise_decision`` checks and files a raise's sources by (R3, R8) and
    the decision pane says which name a file by, so the two cannot disagree.

    An entry is classified by what it resolves to first -- a task on the
    reader's board, a decision ``Snapshot.decisions_readable_by`` hands it, a
    command ``commands_readable_by`` does, a message ``concern_citable``
    allows -- because task ids are free text and "v1.2-fix" is a task before it
    is anything with a dot in it.

    Then without a leading "./" and any ``_STRAY_MARKS`` after it: an entry
    that is then exactly such an id is that id, so "./dq-<id>" and "dq-<id>."
    get the decision's rule, and "./" is not a way to cite an open decision
    past R8. One that is then exactly a minted id naming nothing the reader can
    read is unknown, as the bare id is, and never a path: otherwise "./" would
    pass another agent's open decision unchecked, and refusing it alone would
    say it exists. An entry whose leading minted id names something the reader can
    read, with more after it, is a misspelling of that item rather than a file:
    an open decision's when it is one (R8 refuses it), and unknown otherwise.
    Only an entry that resolves to none of these is a path, and only when it
    has a '/' or a '.' and does not begin with a minted id; anything else is
    unknown. What the reader cannot read is never resolved, so spelling an id
    differently says nothing about it the bare id would not. Pure.
    """
    readable: dict[str, frozenset[str]] = {}

    def among(kind: str) -> frozenset[str]:
        # Built at most once each and only when an entry gets that far: the pane
        # classifies every source of every decision it draws.
        if kind not in readable:
            records = (
                snap.decisions_readable_by(reader)
                if kind == "decision"
                else snap.commands_readable_by(reader)
            )
            readable[kind] = frozenset(r.id for r in records)
        return readable[kind]

    def resolved(entry: str) -> SourceKind | None:
        task = snap.tasks.get(entry)
        if task is not None and task.belongs_to(reader[0]):
            return "task"
        if entry in snap.decisions and entry in among("decision"):
            return "decision"
        if entry in snap.commands and entry in among("command"):
            return "command"
        concern = snap.concerns.get(entry)
        if concern is not None and concern_citable(reader, concern):
            return "message"
        return None

    def named(entry: str) -> SourceNamed:
        core = entry.removeprefix("./")
        bare = core.rstrip(_STRAY_MARKS)
        for candidate in dict.fromkeys((entry, core, bare)):
            kind = resolved(candidate)
            if kind is not None:
                return SourceNamed(entry, kind, candidate)
        if _leading_id(bare) == bare:
            # Exactly a minted id the reader cannot read, or one naming nothing:
            # unknown either way, as the bare id is, so no spelling of another
            # agent's open decision is a path, and none tells it from no decision.
            return SourceNamed(entry, "unknown", entry)
        lead = _leading_id(core)
        lead_kind = None if lead is None else resolved(lead)
        if lead is not None and lead_kind is not None:
            if lead_kind == "decision" and snap.decisions[lead].is_open:
                return SourceNamed(entry, "decision", lead)
            return SourceNamed(entry, "unknown", entry)
        if _begins_with_an_id(entry) or not ("/" in entry or "." in entry):
            return SourceNamed(entry, "unknown", entry, names_a_file_like_an_id(entry))
        return SourceNamed(entry, "path", entry)

    return tuple(named(entry) for entry in sources)


def source_kinds(snap: Snapshot, reader: NodeId, sources: Iterable[str]) -> tuple[SourceKind, ...]:
    """What each of ``sources`` is for ``reader``: ``sources_named``'s kinds."""
    return tuple(source.kind for source in sources_named(snap, reader, sources))


def standing_read(raw: object) -> Standing | None:
    """
    A raise's ``standing`` as the bus files it and the approval gate shows it,
    or None for a word that is neither. Quotes and case are not the asker's
    point, so neither is read.
    """
    word = str(raw or "").strip().lower().replace("'", "")
    if word in ("operators", "operator"):
        return Standing.OPERATORS
    if word == "taken":
        return Standing.TAKEN
    return None


def reversible_read(raw: object) -> tuple[bool | None, bool]:
    """
    A raise's ``reversible`` as the bus files it and the approval gate shows
    it: True, False or None for "did not say", and whether what was given was
    read at all. Three-valued, so not ``stated_flag``, which reads an absent
    flag as False: here False is the statement "this cannot be undone", and an
    unreadable value is not guessed in either direction.
    """
    if raw is True or raw is False:
        return raw, True
    word = str("" if raw is None else raw).strip().lower()
    if word in ("true", "yes"):
        return True, True
    if word in ("false", "no"):
        return False, True
    return None, word in ("", "none", "null", "unstated")


def taken_irreversibly(standing: Standing | None, reversible: bool | None) -> bool:
    """
    R5: a decision already taken that its asker says cannot be undone, which a
    raise may not ask to have ratified. Unstated is not refused (the design
    record's O1): refusing it would teach agents to write true.
    """
    return standing is Standing.TAKEN and reversible is False


@dataclass(frozen=True, slots=True)
class Decision:
    """
    Something an agent wants the operator to decide, as a record rather than a
    sentence in a transcript.

    Every text field is the asker's and none is the store's: ``question``, what
    happens ``if_unanswered``, the ``evidence``, and the ``recommendation``.
    **The last two are separate fields and are never joined** -- the point of
    holding them apart is that the operator can read what is known before reading
    what the asker wants done with it.

    ``blocks`` is not a text. It is the ids of the tasks on the asker's board
    that wait for the answer, each one checked against that board when the
    decision is filed, and it may be empty. Empty is the statement "this blocks
    nothing on the board" and every surface says so in those words: prose here
    would have to be searched for task ids, and a sentence saying a task is NOT
    held up names that task as surely as one saying it is.

    ``reversible`` is three-valued and has no default. None is "the asker did not
    say", which is a different statement from either answer, and a default would
    put one of them in the asker's mouth.

    ``undo`` is the asker's account of how to reverse the decision and the access
    that needs, or None where it gave none -- every decision filed before the
    field among them. It does not change ``reversible``: a decision filed
    reversible with no undo is filed, not refused, and every surface says its
    reversibility is claimed with no undo given (``reversible_claimed``).
    Refusing it would teach agents to write filler.

    ``situation``, ``options`` and ``sources`` are what an operator who saw none
    of the work needs before choosing: what is going on, in the asker's words;
    the choices with what each changes for the operator (``DecisionOption``);
    and the ids and paths the decision rests on that the operator may not have
    seen. A raise is refused without any of them, so each holds its default only
    on a decision raised before the field -- "" and () cannot be raised, and
    ``sources`` is None there because ``()`` is the asker's statement "rests on
    nothing the operator did not see", as an empty ``blocks`` is.
    ``predates`` names the ones a decision was raised before, and a surface
    draws ``RAISED_BEFORE_THE_FIELD`` under each, never an empty body.

    ``body`` is what a raise now carries in place of ``situation``, ``evidence``
    and ``recommendation``: one Markdown text with what is going on, each option
    with what choosing it changes, and the recommendation. A decision with a body
    is in the shape the operator reads, and holds no ``situation``, ``evidence``
    or ``recommendation``; its ``options`` are labels with no consequence of
    their own, its ``sources`` and ``if_unanswered`` are what was given or
    ``()`` and "", and it predates nothing (``predates``). Every other
    decision has ``body`` "" and is the shape it was raised in.

    ``asker`` is the node the gate authenticated and ``raised_at`` the instant the
    reducer filed it; the ``DecisionRaised`` arm writes both, whatever the record
    it was handed says. ``outcome`` and ``first_delivered_at`` are written only by
    the arms for the operator's answer and dismissal, the asker's withdrawal, and
    the read that hands the answer over.

    ``first_delivered_at`` is when the operator's answer or dismissal was first
    handed over by a read of this decision by id, which is the one reply that
    carries the answer: the asker's own read, or, once a sub-agent asker can no
    longer run, its session's root's (``store._read_by_whom_it_reaches``). While
    the sub-agent can still run, the root's read does not set it; no other
    reader's ever does, and neither does a list of decisions, which shows no
    answer. Which of the two reads set it is not recorded, so a sub-agent's is
    never said to be its own read. It decides whether a resumed lead's settle
    names the decision again (``store.waking._own_ended``), whether
    ``read_pending`` lists it as unread (``pending``), and what the panes say;
    the asker is given the answer on every read either way.

    ``channel`` is the name of the channel between leads the decision was
    raised on, or None for one inside a team, and ``link`` is the id of the link
    that name resolved to when the reducer filed it (``Channel.id``). The name is
    for display; readability keys on the link (``Snapshot.decisions_readable_by``),
    because a name is linked again once its link is closed, and a decision raised
    over a closed link must not be read through the new one. Each is set exactly
    when the other is (``__post_init__``).

    In the board log of its asker's session (``session_id``), which is where its
    raise, its ending and its first delivery are filed, so it survives a restart
    of pptmstr: resuming that session restores it. While that session is not
    resumed, its decisions are not in the store.
    """

    id: DecisionId
    asker: NodeId
    question: str
    blocks: tuple[TaskId, ...]
    if_unanswered: str
    evidence: str
    recommendation: str
    standing: Standing
    reversible: bool | None
    raised_at: float
    outcome: DecisionOutcome | None = None
    first_delivered_at: float | None = None
    channel: str | None = None
    link: ChannelId | None = None
    undo: str | None = None
    situation: str = ""
    options: tuple[DecisionOption, ...] = ()
    sources: tuple[str, ...] | None = None
    body: str = ""

    def __post_init__(self) -> None:
        """
        Refuses a channel without its link, and a link without its channel.

        A channel decision with no link would be read through no link at all, or
        through whichever link later took its name; the reverse is a link a
        reply has no name to draw for. Refused where it is built, as
        ``Concern.__post_init__`` refuses a peer message without its link.
        """
        if (self.channel is None) != (self.link is None):
            raise ValueError("a channel decision names the link it was raised over")

    @property
    def session_id(self) -> str:
        """The session it was raised in, which is its asker's."""
        return self.asker[0]

    @property
    def undo_given(self) -> bool:
        """Whether the asker said how to undo it: an ``undo`` with something in it."""
        return self.undo is not None and bool(self.undo.strip())

    @property
    def reversible_claimed(self) -> bool:
        """Filed reversible with no undo given: shown as claimed, not as shown how."""
        return self.reversible is True and not self.undo_given

    @property
    def predates(self) -> tuple[str, ...]:
        """
        The fields this decision was raised before, in the order they are drawn:
        each holds the value no raise can file (``Decision``'s docstring). A
        decision with a ``body`` is raised in the shape that has none of them
        required, so it predates nothing.
        """
        if self.body.strip():
            return ()
        return tuple(
            name
            for name, unstated in (
                ("situation", not self.situation.strip()),
                ("options", not self.options),
                ("sources", self.sources is None),
            )
            if unstated
        )

    @property
    def is_open(self) -> bool:
        return self.outcome is None

    @property
    def answer(self) -> str | None:
        """The operator's words, or None when there are none. ``""`` is an answer."""
        return self.outcome.text if isinstance(self.outcome, Answered) else None

    @property
    def answered_at(self) -> float | None:
        return self.outcome.at if isinstance(self.outcome, Answered) else None


class AskerFate(enum.Enum):
    """
    What has become of the agent a decision is for, read off its record.

    The question each member answers is whether an answer given now will be
    read, and by what.

    ``LIVE`` is an agent in a turn: it reads the answer when it next asks.
    ``IDLE`` is one whose turn has ended with its session still connected
    (``AgentState.AWAITING_INPUT``). An answer wakes its session: where the
    session has a live client, pptmstr sends its lead a message of its own (a
    ``SegmentKind.NOTICE``, never the operator's prompt) naming the decision,
    and the lead reads it as a turn of its own. A sub-agent that asked is not
    woken itself; the message tells its lead to pass the answer on. This is the
    ordinary state of an agent that asked and stopped to wait.

    ``STOPPED`` is an agent whose run ended; a sub-agent in it can still be woken,
    so an answer may yet be read. ``FAILED`` is one whose session died.

    ``UNANNOUNCED`` is a sub-agent the store has no record of while its session's
    root has one: it called the bus before its start was reported, and it may be
    working. ``GONE`` is an asker nothing in a run that is going now can wake: an
    agent of an earlier run of its session (``Snapshot.of_earlier_run``) --
    another process's, which has no record here, or this process's from before
    the session was started again, which has one and whose session is still in
    the store -- and an asker whose session is not in the store at all, a root
    with no record or a sub-agent whose root has none. Nothing will read an
    answer to it.

    ``has_ended`` is what the count of a session's open decisions reads.
    """

    LIVE = "live"
    IDLE = "idle"
    STOPPED = "stopped"
    FAILED = "failed"
    UNANNOUNCED = "unannounced"
    GONE = "gone"

    @property
    def has_ended(self) -> bool:
        """
        Whether the asker has finished for good as far as its own session can
        tell: nothing it does will withdraw the decision or free its place.
        """
        return self in (AskerFate.STOPPED, AskerFate.FAILED, AskerFate.GONE)


@dataclass(frozen=True, slots=True)
class DecisionOwed:
    """
    A decision nobody has answered, dismissed or withdrawn.

    ``summary`` is composed by the store from structure -- the id, the asker's
    role, the standing, the reversibility, the tasks it blocks, what became of
    the asker -- and holds none of the asker's sentences. The queue draws a
    summary in its own voice beside ``gate.park.summarize``'s, so a question shown
    there would be an agent's text reading as the queue's. The texts are on
    ``decision``, for a surface that marks them as authored.

    ``node`` is the asker. Unlike the other three kinds it does not say the node
    has stopped.
    """

    node: NodeId
    since: float
    summary: str
    decision: Decision
    asker: AskerFate

    kind: ClassVar[ObligationKind] = ObligationKind.DECISION

    @property
    def key(self) -> str:
        """Per decision: one node can have several open at once."""
        return f"{self.kind.value}:{self.decision.id}"


@dataclass(frozen=True, slots=True)
class CommandOwed:
    """
    A break-glass command that is asked or running.

    Both states owe a row. An asked one waits to be read and run or refused; a
    running one is listed because stopping it is the operator's and has to stay
    reachable whatever has become of its asker.

    ``summary`` is composed by the store from structure -- the state, the
    asker's role, how many lines and characters the string has, the id -- and
    holds nothing of the string, the reason or the expectation, for the reason
    ``DecisionOwed.summary`` holds none of a question. The texts are on
    ``command``, for a surface that marks each as its author's.

    ``since`` is on the store's clock like every other obligation's, and is
    not ``command.asked_at``, which is a wall-clock time
    (``Snapshot.command_since``).

    ``node`` is the asker, and it has not stopped: it was told to carry on.
    """

    node: NodeId
    since: float
    summary: str
    command: Command
    asker: AskerFate

    kind: ClassVar[ObligationKind] = ObligationKind.COMMAND

    @property
    def key(self) -> str:
        """Per command: one node can have several open at once."""
        return f"{self.kind.value}:{self.command.id}"


@dataclass(frozen=True, slots=True)
class WakeChainHeld:
    """
    A wake for the lead ``node`` on the link ``link`` (named ``channel``) that
    pptmstr held back: the link had woken its leads ``PEER_WAKE_CHAIN`` times
    in a row with the operator not acting on it (``Snapshot.peer_wakes``).
    The messages are not held; the wake is. They wait in the store, and the
    lead reads them whenever it next calls ``read_peer_messages``.

    ``since`` is when the wake was held, on the store's clock. ``summary`` is
    composed from structure and holds nothing a lead wrote.

    Ended by the operator acting on the link (``store.waking._moved``: releasing it
    with ``intents.WakeChainReleased`` among them), by the lead reading its
    peer mail anyway, or by the lead's session ending or being resumed.
    """

    node: NodeId
    since: float
    summary: str
    link: str
    channel: str

    kind: ClassVar[ObligationKind] = ObligationKind.WAKE_CHAIN

    @property
    def key(self) -> str:
        """Per link and lead: a lead on two links can have a wake held on each."""
        return f"{self.kind.value}:{self.link}:{self.node[0]}"


@dataclass(frozen=True, slots=True)
class PeerQuestionUnanswered:
    """
    A ``needs_answer`` message from the lead across a link that the lead
    ``node`` was handed (its ``delivered_at``) and has not answered -- sent no
    message whose ``re`` is it -- for the age the operator set
    (``Settings.peer_answer_age_s``, Decided 11). The operator's alone: the
    sender is not told, since a notice to it would be one more wake.

    ``since`` is when the question was handed over, on the store's clock: the
    age runs from delivery (Decided 6). ``summary`` is composed from structure
    and holds nothing either lead wrote.

    Raised by the shell's word that the age has passed
    (``intents.PeerQuestionAged``), because the reducer reads no clock and
    nothing else is applied while every session is idle -- or at once, with
    ``running`` False, while ``node``'s session is not running (failed,
    ended, recalled or off the fleet), since it cannot answer however long
    the age is (Decided 4). That holds whether or not its lead read the
    question before the session stopped (``delivered``): one never read is
    the commoner case. Ended by an answer (a message from ``node``'s
    session with ``re`` naming ``question`` that is not withdrawn) or by the
    link closing. The store would also end it, while unread, on its sender's
    withdrawal (``intents.ConcernWithdrawn``), and does after it was read
    too: ``send_to_peer``'s sender withdraws it with
    ``withdraw_peer_message``, an act of the asking lead's that the rows'
    texts, which are the operator's, do not offer. The operator may
    dismiss the row (``intents.PeerQuestionDismissed``), which drops it for
    this run and leaves the question owed. A resume
    of ``node``'s session before the age ends a row raised for its being
    down: the age rule holds again from delivery, and a question not yet
    read wakes its lead and is under the age once read.
    """

    node: NodeId
    since: float
    summary: str
    question: ConcernId
    link: ChannelId
    channel: str
    # Whether ``node``'s session could be woken to answer when the row was
    # derived. False is the row Decided 4 raises without waiting for the age.
    running: bool = True
    # Whether ``node``'s lead was handed the question. False only with
    # ``running`` False: a question its lead never read, whose session is
    # not running to read it, and ``since`` is then when it was sent.
    delivered: bool = True

    kind: ClassVar[ObligationKind] = ObligationKind.PEER_QUESTION

    @property
    def key(self) -> str:
        """Per question: a lead can owe several."""
        return f"{self.kind.value}:{self.question}"


@dataclass(frozen=True, slots=True)
class PeerMailHeld:
    """
    Peer mail addressed to the lead ``node`` over the link ``link`` (named
    ``channel``) that the link will not hand over in this run: it is not
    restored at all (withheld, or not in the logs read), or it is live and
    does not join the sender and ``node`` under that name
    (``Snapshot.peer_held``). Mail on a link closed in its log raises no
    row, whether the operator closed it or the relink sweep did: a closed
    link is never live again, so its mail can never be handed over
    (``store.waking._owing_peer_mail``).
    Without this the mail is kept in its sender's log and in the store, and
    nobody is told it exists: ``read_peer_messages`` tells the lead it is
    held, and only if the lead asks.

    ``messages`` are the ones held and not dismissed, oldest first; the row
    counts them and never shows their text. ``since`` is when the oldest was
    sent, on the store's clock.

    Ended by the link becoming live again (a channel log restored late) and
    the mail being handed over, by the link being closed in its log, or by
    the operator dismissing it (``intents.HeldMailDismissed``), which keeps
    the mail and drops only the row. Mail held after a dismissal raises it
    again with that mail alone.
    """

    node: NodeId
    since: float
    summary: str
    link: ChannelId
    channel: str
    messages: tuple[ConcernId, ...]
    # Why the link hands them over to nobody, as a predicate of "the link"
    # (``why_held``); composed from structure, as ``summary`` is.
    why: str

    kind: ClassVar[ObligationKind] = ObligationKind.PEER_HELD

    @property
    def key(self) -> str:
        """Per link and lead, as ``WakeChainHeld``'s."""
        return f"{self.kind.value}:{self.link}:{self.node[0]}"


@dataclass(frozen=True, slots=True)
class CheckInDue:
    """
    The pause in force on the link ``link`` (named ``channel``) reached its
    check-in, and its owner could not be told by a wake (R10 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md): the owner is the
    operator, or a member lead whose session was not running at the check-in,
    or one whose wake the link's chain held (``store.waking._peer_waking``).
    ``node`` is the owner's root, or the paused member's when the operator owns
    it. ``since`` is when the store was told the check-in passed, on the
    store's clock: the check-in itself is wall clock.

    Raised once per pause and check-in, from ``PeerWakes.check_in``; not
    dismissable. Ended by the pause being set again (a renewal, with its new
    check-in) or lifted, or by the link closing. ``summary`` is composed from
    structure and holds nothing a lead wrote.
    """

    node: NodeId
    since: float
    summary: str
    link: ChannelId
    channel: str

    kind: ClassVar[ObligationKind] = ObligationKind.CHECK_IN

    @property
    def key(self) -> str:
        """Per link: a link holds at most one pause."""
        return f"{self.kind.value}:{self.link}"


def wait_said(seconds: float) -> str:
    """How long a call waited at the gate, in hours and minutes."""
    minutes = int(max(seconds, 0.0) // 60)
    if minutes < 1:
        return f"{int(max(seconds, 0.0))} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


class AbandonCause(enum.Enum):
    """
    Why a parked call's wait ended with nobody answering it, as far as the gate
    can tell (``driver.AgentSession._park``), firmest first.

    - ``RUN_ENDED``: the run had left its body, and closing the client
      cancelled the hook. The body is left however it ends -- the CLI exiting or
      dying, or an exception of pptmstr's own, which is reported as the run's
      failure -- so nothing is said of who ended it. Whether the call ran is not
      measured.
    - ``TIMEOUT``: the run was going and the wait reached the hook's timeout.
      Measured on CLI 2.1.300 (planning/2026-11-29-a-session-never-fails-silently.md, A2)
      for Bash and pptmstr's own tools: such a call is not executed. No other
      tool was measured, so of those nothing is claimed
      (``AbandonedCall.ran``).
    - ``CANCELLED``: neither -- an operator interrupt, or a CLI that clamps the
      timeout below what was registered. Neither is measured, and nothing is
      claimed of whether the call ran.
    """

    TIMEOUT = "timeout"
    RUN_ENDED = "run ended"
    CANCELLED = "cancelled"


# The tools ``scripts/verify_hook_timeout.py`` measured the CLI not to run at
# their hook's timeout: Bash, and every tool of pptmstr's own server.
_TIMEOUT_MEASURED_PREFIX = PEER_MESSAGE_TOOL.rsplit("__", 1)[0] + "__"


def _timeout_measured(tool_name: str) -> bool:
    return tool_name == "Bash" or tool_name.startswith(_TIMEOUT_MEASURED_PREFIX)


@dataclass(frozen=True, slots=True)
class AbandonedCall:
    """
    A call whose wait at the gate ended with nobody answering
    (``intents.ParkAbandoned``), and why (``cause``). Held until the operator
    acknowledges it (``intents.AbandonedCallAcknowledged``), across a restart:
    kept in its session's file (``sessionfile.SessionFile.abandoned``).

    ``approval`` is the row as the queue last showed it. ``waited`` is how long
    it was parked, from the gate's own clock. ``at`` is when the store was told,
    on the store's clock, which every obligation's ``since`` is read from.

    What is said of whether the call ran depends on ``cause``, and only the
    timeout's is measured; every surface says it from ``ended_said`` and
    ``outcome_said``. The default ``cause`` is the one that claims least.
    """

    approval: PendingApproval
    waited: float
    at: float
    cause: AbandonCause = AbandonCause.CANCELLED
    # The wall time the gate gave it up, which is what the session's file
    # records it at (``fleetsync.changes``); None when its emitter read none.
    wall: float | None = None

    @property
    def node(self) -> NodeId:
        return self.approval.node

    @property
    def ran(self) -> bool | None:
        """
        False where the CLI is measured not to have run the call -- a timeout,
        of a tool the measurement covered -- else None.
        """
        if self.cause is AbandonCause.TIMEOUT and _timeout_measured(self.approval.tool_name):
            return False
        return None

    @property
    def ended_said(self) -> str:
        """How the wait ended, as a clause after "gave up" or "ended"."""
        if self.cause is AbandonCause.TIMEOUT:
            return "at its hook timeout"
        if self.cause is AbandonCause.RUN_ENDED:
            return "because the session's run ended while it waited"
        return "because the CLI ended or cancelled it"

    @property
    def outcome_said(self) -> str:
        """
        What is known of what became of the call, as every surface says it.
        Where to check it differs by reader, so it is said by each surface.
        """
        send = self.approval.tool_name == PEER_MESSAGE_TOOL
        if self.ran is False:
            return (
                "the message was not sent: the CLI did not run the call"
                if send
                else "the CLI did not run it"
            )
        if send:
            return "whether it ran is not known, so neither is whether the message was sent"
        if self.cause is AbandonCause.TIMEOUT:
            return (
                "whether it ran is not known: the CLI is measured not to run a call at"
                " its hook timeout only for Bash and pptmstr's own tools"
            )
        return "whether it ran is not known"

    @property
    def marks_unhealthy(self) -> bool:
        """
        Whether the call reads as its session being unhealthy. Not for a run
        that ended under it: that run's stop already reaches its linked leads
        (``PeerStop``), and the operator's row stands either way.
        """
        return self.cause is not AbandonCause.RUN_ENDED


@dataclass(frozen=True, slots=True)
class CallAbandoned:
    """
    An ``AbandonedCall`` in front of the operator: one row per call, until
    acknowledged. Unless its run ended under it (``AbandonedCall.marks_unhealthy``),
    its session reads as unhealthy to the leads linked to it, and to itself in
    ``read_pending``, for as long as the row stands -- derived from the record,
    never stored as a flag.
    """

    node: NodeId
    since: float
    summary: str
    call: AbandonedCall

    kind: ClassVar[ObligationKind] = ObligationKind.ABANDONED

    @property
    def key(self) -> str:
        """Per call: one node can have several abandoned."""
        return f"{self.kind.value}:{self.call.approval.id}"


# A tagged union, not a base class with five subclasses: the inbox renders one row
# shape for all of them (glyph, identity, wait, summary) and a different body for
# each when a row expands, and `match` over a union is what makes the store's own
# exhaustiveness trick available to that second half.
Obligation = (
    ApprovalNeeded
    | QuestionPending
    | SessionFailed
    | DecisionOwed
    | CommandOwed
    | WakeChainHeld
    | PeerQuestionUnanswered
    | PeerMailHeld
    | CheckInDue
    | CallAbandoned
)


# -- break-glass commands ----------------------------------------------------------
#
# The records are ``command.py``'s and are not declared again here. What is here
# is what the store says about one: why it turned a write away.

# The operator's reason for refusing a command. Past this the ``CommandRefused``
# arm applies nothing, and never cuts: the asker reads the reason back whole, in
# a reply the bus bounds. A surface that takes the reason reads this to refuse a
# longer draft first, as with ``MAX_ANSWER_CHARS``.
MAX_COMMAND_REFUSAL_CHARS = 1_000

# The longest reason the lead may give a stop (``bus.stop_agent``). It lands on
# the rows the stop ends -- each task the agent held, each command and decision
# it had open -- and in the stopped agent's refusals, so a surface quoting it
# back reads this bound.
MAX_STOP_REASON_CHARS = 600


class CommandRefusal(enum.Enum):
    """
    Why a write to a break-glass command did not take effect, where the reason
    is the store's and not the command string's (``command.RequestRefusal`` is
    that half, and a settled write carries one or the other).

    ``BAD_ID``, ``ALREADY_ASKED``, ``TOO_MANY_OPEN`` and ``SESSION_FULL`` turn a
    request away. The last two are apart for the reason they are on
    ``DecisionRefusal``: one is the asker's own allowance, the other the
    sub-agents' shared one.

    ``NO_SUCH_COMMAND``, ``NOT_THE_ASKER`` and ``NOT_ASKED`` turn a withdrawal
    away. ``NOT_ASKED`` is a command that is no longer only asked: the operator
    has approved it, or it has ended.

    ``NO_SUCH_COMMAND``, ``NOT_ASKED``, ``BAD_TIMEOUT`` and
    ``ALREADY_RUNNING_IN_SESSION`` turn the operator's approval away
    (``Snapshot.command_approval_refusal``). Nobody is parked on an approval,
    so the surface that offers it asks first and says which.

    ``NO_SUCH_COMMAND``, ``NOT_IN_SESSION``, ``OWN_COMMAND`` and
    ``ALREADY_REVIEWED`` turn a review away (``intents.CommandReviewed``): a
    review is filed by an agent of the asker's session that is not the asker,
    once.

    ``NOT_GRANTED``, ``ANOTHER_ASKER`` and ``NOT_ARMED``, with ``BAD_ID``,
    ``ALREADY_ASKED``, ``BAD_TIMEOUT`` and ``ALREADY_RUNNING_IN_SESSION``, turn a
    granted run away (``intents.CommandGrantedRun``). ``NOT_ARMED`` is a grant
    the operator has not armed for the asker's session, whether it was never
    typed, was armed for another session, or was not confirmed again at resume.

    ``NOT_APPLIED`` is the member ``_apply`` never returns: the fallback for a
    request the store never saw, as on ``TaskRefusal``.

    The value is the stable name; ``sentence`` is what is said.
    """

    BAD_ID = "bad_id"
    ALREADY_ASKED = "already_asked"
    TOO_MANY_OPEN = "too_many_open"
    SESSION_FULL = "session_full"
    NO_SUCH_COMMAND = "no_such_command"
    NOT_THE_ASKER = "not_the_asker"
    NOT_ASKED = "not_asked"
    BAD_TIMEOUT = "bad_timeout"
    ALREADY_RUNNING_IN_SESSION = "already_running_in_session"
    NOT_IN_SESSION = "not_in_session"
    OWN_COMMAND = "own_command"
    ALREADY_REVIEWED = "already_reviewed"
    NOT_GRANTED = "not_granted"
    ANOTHER_ASKER = "another_asker"
    NOT_ARMED = "not_armed"
    NOT_APPLIED = "not_applied"

    @property
    def sentence(self) -> str:
        return _COMMAND_REFUSAL_SENTENCES[self]


_COMMAND_REFUSAL_SENTENCES = {
    CommandRefusal.BAD_ID: "The command's id does not have the form of a command id.",
    CommandRefusal.ALREADY_ASKED: (
        "A command with that id has already been asked. It stands as it was asked."
    ),
    CommandRefusal.TOO_MANY_OPEN: (
        "You already have as many commands waiting on the operator as one agent "
        "may. Withdraw one that is still only asked, or wait for one to end."
    ),
    CommandRefusal.SESSION_FULL: (
        "The sub-agents of this session already have as many commands waiting on "
        "the operator as they may between them. Wait for one to end."
    ),
    CommandRefusal.NO_SUCH_COMMAND: "There is no command with that id.",
    CommandRefusal.NOT_THE_ASKER: (
        "That command was asked by another agent. Only its asker may withdraw it."
    ),
    CommandRefusal.NOT_ASKED: (
        "That command is no longer only asked: the operator has acted on it, or " "it has ended."
    ),
    CommandRefusal.BAD_TIMEOUT: "The timeout is not one of the bounds a command may run under.",
    CommandRefusal.ALREADY_RUNNING_IN_SESSION: (
        "Another command of this session is running. One runs at a time."
    ),
    CommandRefusal.NOT_IN_SESSION: (
        "That command was asked in another session, and only an agent of the "
        "session that asked it may review it."
    ),
    CommandRefusal.OWN_COMMAND: (
        "That command is your own. A review is another agent's read of it: ask "
        "your reviewer, or your lead, to review it."
    ),
    CommandRefusal.ALREADY_REVIEWED: (
        "You have already reviewed that command, and a review is filed once. "
        "read_commands shows the command; post a concern if what you found changed."
    ),
    CommandRefusal.NOT_GRANTED: (
        "That is not a run under a grant: its run names no grant, or the string "
        "it says was asked is not the one the grant runs."
    ),
    CommandRefusal.ANOTHER_ASKER: (
        "The command names another agent as its asker. A granted run is the "
        "agent's that asks for it."
    ),
    CommandRefusal.NOT_ARMED: (
        "That grant is not armed for this session. Only the grants the operator "
        "armed for it run unread; ask for anything else with request_command."
    ),
    CommandRefusal.NOT_APPLIED: (
        "The request was not applied: pptmstr stopped before it was read."
    ),
}


@dataclass(frozen=True, slots=True)
class NewWorktree:
    """
    A linked worktree a launch makes before its session exists. Always a new one:
    a launch never continues in a worktree already there (W3 as revised on wt-fix-2).

    ``run_in`` is the checkout the launcher read, where every git call for it runs;
    ``base`` is the object id that checkout's ``HEAD`` named when it was read and
    the modal showed (``planning/2026-10-15-ui-rework.md`` W1), so the branch is made
    at the commit the operator saw and not at whatever ``HEAD`` is when the worktree
    is made. ``path`` is final text before anything is on disk, and it is the
    launch's ``cwd``. ``uncommitted_accepted`` is True when an earlier press of this
    draft was held because ``run_in`` had uncommitted changes, and the operator
    pressed again: the worktree is then made without asking a second time.

    ``base_ref`` is the branch or commit a request named as its base, or None when
    the base is the checkout's ``HEAD``. Named, ``base`` is that name resolved to a
    commit in the main repository when it was read, ``run_in`` is the main
    repository (git runs nowhere a session may have written once the base is an
    object id), and the launch asks nothing of any checkout's ``HEAD`` or working
    tree: the base is an object, and no state of a checkout moves it.
    """

    run_in: str
    main_root: str
    branch: str
    path: str
    base: str
    uncommitted_accepted: bool = False
    base_ref: str | None = None


@dataclass(frozen=True, slots=True)
class NewClone:
    """
    A separate clone of pptmstr's own repository a launch makes before its session
    exists, in place of a linked worktree: its own ``.git``, registered nowhere in
    the original, and its objects copied rather than linked
    (``worktree.clone_checkout``). Beside ``NewWorktree`` and not a flag on it, so
    that a ``match`` over a plan is exhaustive and a site that knows only worktrees
    is a type error and not a silent fallthrough.

    ``source`` is the main checkout of the repository **as pptmstr located its own**
    (``app._clone_source``), never a string a requester wrote; it is what is cloned
    and the one git runs in. ``base`` is the commit pinned at park, an object in
    ``source``, so no state of any checkout moves it. ``path`` is final text before
    anything is on disk (``worktree.place``) and is the launch's ``cwd``, and the new
    ``branch`` comes back to ``source`` by ``git fetch``.

    ``base_ref`` is the branch or commit the request named as its base, or None
    when it was the checkout's ``HEAD``, for the row.
    """

    source: str
    branch: str
    path: str
    base: str
    base_ref: str | None = None


@dataclass(frozen=True, slots=True)
class InPlace:
    """
    A launch with no new branch and no new worktree: the session starts in the
    existing directory ``directory`` and manages any worktrees itself. What New
    Task does with an empty branch field and what a request with a ``directory``
    and no ``branch`` asks for, planned by one function
    (``ui.launcher.plan_in_place``), so the two are one value.

    ``layout`` is what git said of the directory when it was read
    (``worktree.detect``): the main checkout of a repository, a linked worktree
    of one, no repository, or something git does not place. ``head`` is the
    commit the checkout's ``HEAD`` named at that read, or why there is none, and
    None for a directory in no repository. It is a fact shown, not a pin:
    nothing is made from it, so no later state of the checkout refuses the launch.
    """

    directory: str
    layout: Checkout
    head: str | BaseNotACommit | GitFailed | None = None


class HoldKind(enum.Enum):
    """
    What a ``RequestHeld`` is held for, so that a row, a test and a remedy can tell
    holds apart by something other than their sentences.

    - ``REFUSED``: the call as stated would be refused at release (its arguments,
      its length, the requester's ceiling, its links) or names a directory that is no
      place to start in; the requester states it again.
    - ``NO_CHECKOUT``: git places no checkout to make a worktree from, or to start
      in: no repository, not a top level, a submodule or a bare repository, a
      repository with no commit.
    - ``BELOW_REQUESTER``: the checkout lies below the requester's own directory,
      whose files it can rewrite while the launch is made.
    - ``WORKTREE_AS_REPO``: a linked worktree named as ``repo`` whose main
      repository does not list it, or that was not placed for its repository.
    - ``OWN_REPO``: pptmstr's own repository at a rung that writes unattended.
    - ``UNTRUSTED``: a session in place, at a rung that writes unattended, in a
      directory the operator has not trusted (``trust.is_trusted``) whose region
      reaches something worth saying: a git repository below it, a look that could
      not finish, or a sensitive place (``SensitiveCase``).
    - ``IN_USE``: the branch or the placed path is taken.
    - ``UNCOMMITTED``: the checkout a default base is read from has uncommitted
      changes to tracked files that the worktree will not have.
    - ``BASE``: the base a request names is no commit in the main repository.
    - ``PROJECT``: the project settings, includes or filters a launch would load
      (``launchrequest.project_hold``), or that cannot be read.
    - ``UNREAD``: git could not answer, or the reading was never made.
    - ``UNAVAILABLE``: nothing here can start or read a requested session.
    """

    REFUSED = "refused"
    NO_CHECKOUT = "no_checkout"
    BELOW_REQUESTER = "below_requester"
    WORKTREE_AS_REPO = "worktree_as_repo"
    OWN_REPO = "own_repo"
    UNTRUSTED = "untrusted"
    IN_USE = "in_use"
    UNCOMMITTED = "uncommitted"
    BASE = "base"
    PROJECT = "project"
    UNREAD = "unread"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class Edit:
    """
    A remedy the row can apply: set the named arguments of the call to these values,
    with ``label`` as the words of its button. ``approves`` is for the remedy that
    changes only what the operator is asked to approve and nothing git was asked
    about (``HoldKind.OWN_REPO``'s rung and its separate clone): the press is the edit
    and the approve, since the edit needs no new reading. Every other edit is
    followed by the reading it asks for, and approved separately.

    ``plan`` is what the call resolves to once the edit is made, for such a remedy:
    the hold's kept worktree for a rung, and for the clone a ``NewClone``, which is
    a different kind of plan and not one field of the same (``review._lifted_by_remedy``
    shows it, with the rung the edit leaves, and the release makes it only after
    asking its own refusals again, ``app._launch_from_request``).
    """

    label: str
    set: tuple[tuple[str, str], ...]
    approves: bool = False
    plan: NewWorktree | NewClone | InPlace | None = None


@dataclass(frozen=True, slots=True)
class ReadAgain:
    """A remedy for a hold that git could not answer: read the same call again."""

    label: str = "read again"


@dataclass(frozen=True, slots=True)
class ByHand:
    """
    A remedy nothing on the row can apply: ``how`` says what the operator does
    elsewhere, such as starting the session from New Task.
    """

    how: str


@dataclass(frozen=True, slots=True)
class TrustDirectory:
    """
    The remedy of a ``HoldKind.UNTRUSTED`` hold: trust ``directory`` and approve, in
    one press (``review.apply_remedy``). The press records the trust
    (``trust.grant``) with ``shown``, the summary of what a session there can reach
    that the hold's own words carry (``region.reach_text``), so the store keeps what
    the operator was shown; then it approves the call as the agent made it. Nothing
    of the call is edited: what changes is the operator's trust, which the release
    asks again (``app._launch_from_request``).
    """

    label: str
    directory: str
    shown: str


Remedy = Edit | ReadAgain | ByHand | TrustDirectory


@dataclass(frozen=True, slots=True)
class RequestHeld:
    """
    Why no worktree can be planned for a parked ``request_session``, in the
    launcher's words (``launcher.WorktreeHeld``) or the request's own refusal:
    the approve is held on it (``ui.review.withheld``).

    ``kind`` is what it is held for and is given by every site that holds, none
    leaving it to a default. ``line`` is the short form the row draws beside the
    disabled approve button (``reason`` when None), ``remedy`` the way forward the
    row offers beside it, or None where only the requester can change the call.

    ``plan`` is the worktree or directory the request resolves to when only the
    hold's own cause is set aside, kept by the holds a press on the row lifts
    without a new reading: a pure edit of the call (``HoldKind.OWN_REPO``'s rung and
    clone, ``HoldKind.UNTRUSTED``'s rung) or the operator's trust
    (``TrustDirectory``). The reading is not asked for again, and the release plans
    from the reading taken at park (``app._measure_request``).
    ``alternative`` is a second way forward beside ``remedy``, drawn as a button of
    its own: for pptmstr's own repository, a separate clone beside the lower rung;
    for an untrusted directory, the lower rung beside the trust.
    """

    reason: str
    kind: HoldKind
    remedy: Remedy | None = None
    line: str | None = None
    plan: NewWorktree | InPlace | None = None
    alternative: Remedy | None = None


@dataclass(frozen=True, slots=True)
class RequestRung:
    """
    The rung a parked ``request_session`` asks for and whether its session is
    sandboxed, as measured at park, with the requester's rung and containment
    as they stood then: what its row draws as "runs: ...".

    ``contained`` is ``launchrequest.contained`` of the call as sent, the rule
    the launch applies, which is the rung's alone (S19); a row whose policy the
    operator edits asks it again of the edit (``ui.inbox.request_said``). The
    requester's rung and containment decide nothing about the sandbox:
    ``requester_contained`` chooses whether a sandboxed session's line warns
    (its requester ran without the sandbox), and ``requester`` is the rung it
    was asked from.
    """

    asked: Policy
    contained: bool
    requester: Policy
    requester_contained: bool


@dataclass(frozen=True, slots=True)
class ProjectRules:
    """
    The permission rules a requested session's committed project settings
    carry, read at park from the base commit (``app.project_rules``): what its
    row lists as what those settings will deny. Each entry is ``(file, text)``,
    the file a ``launchrequest.SETTINGS_FILES`` path and the text as committed.

    ``ask`` and ``deny`` are rules. Every session runs with
    ``permission_mode="dontAsk"``, in which the CLI denies a call an ask rule
    matches, and a ``PreToolUse`` allow does not override either
    (https://code.claude.com/docs/en/permissions, "Extend permissions with
    hooks"). Nothing else is carried: a file holding anything that could not
    be read as these is held before they are read (``launchrequest.project_hold``).
    """

    ask: tuple[tuple[str, str], ...] = ()
    deny: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedWorktree(NewWorktree):
    """
    The worktree a parked ``request_session`` would make, with the rung and
    containment it would run under (``RequestRung``) and the permission rules
    its committed project settings carry (``ProjectRules``): what
    ``app._measure_request`` resolves a request to when it knows the requester.
    A ``NewWorktree`` in every other respect, and planned and made as one.
    """

    rung: RequestRung
    project_rules: ProjectRules = ProjectRules()


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedClone(NewClone):
    """
    The clone a parked ``request_session`` would make, with the rung and containment
    it would run under (``RequestRung``) and the permission rules its base commit's
    project settings carry (``ProjectRules``): ``RequestedWorktree``'s counterpart
    for a ``NewClone``, planned and made as one.
    """

    rung: RequestRung
    project_rules: ProjectRules = ProjectRules()


@dataclass(frozen=True, slots=True)
class RepositoriesFound:
    """
    The git repositories ``region.repositories_below`` found strictly below a
    directory, as the directory holding each ``.git`` entry (a directory, a file or a
    link), shallowest first. A session whose region is that directory can write each
    one's ``.git``, sandboxed or not (report §3 A29).
    """

    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NoRepositoriesFound:
    """
    No ``.git`` entry lay strictly below the directory when it was walked.
    """


@dataclass(frozen=True, slots=True)
class RepositoriesNotKnown:
    """
    The walk stopped before it had seen everything below the directory: ``why``
    (past the cap, or a directory it could not list), after ``visited`` entries.
    Read as reaching repositories, since it may.
    """

    visited: int
    why: str


# What lies below a directory a session would start in, as far as git repositories go.
RepositoriesBelow = RepositoriesFound | NoRepositoriesFound | RepositoriesNotKnown


class SensitiveKind(enum.Enum):
    """
    Why a directory is a sensitive place for a session's region, apart from the git
    repositories below it (report §3 A5), as ``region.sensitive_cases`` names it.

    - ``HOME``: it is the home directory, or holds it.
    - ``CREDENTIALS``: it is or lies in ``~/.ssh``, ``~/.gnupg`` or ``~/.aws``.
    - ``DOT_DIRECTORY``: it is or lies in another dot-directory of the home, where
      programs keep the settings and startup files that run as the operator.
    - ``ON_PATH``: it is or holds a directory on ``$PATH``.
    - ``OWN_TREES``: it is or holds one of pptmstr's own trees, or the root the
      worktrees pptmstr makes are placed under.
    - ``IN_OWN_TREES``: it lies inside one of pptmstr's own trees (the checkout
      pptmstr runs from, or the main checkout of its repository), so pptmstr's own
      files are below it. Never for the worktrees root: a directory below that is
      one worktree, and the root's other residents are not below it.
    - ``OWN_CONFIG``: it is or holds pptmstr's configuration directory
      (``settings.config_dir``), where pptmstr keeps every session's records, the
      operator's settings and the directory trust store: wherever that directory is,
      under an ``XDG_CONFIG_HOME`` outside the home too.
    - ``UNRESOLVED``: it cannot be resolved, so nothing about it is known.
    """

    HOME = "home"
    CREDENTIALS = "credentials"
    DOT_DIRECTORY = "dot_directory"
    ON_PATH = "on_path"
    OWN_TREES = "own_trees"
    IN_OWN_TREES = "in_own_trees"
    OWN_CONFIG = "own_config"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class SensitiveCase:
    """
    One sensitive place a directory's region is or reaches: its ``kind``, and the
    ``path`` that makes it so (the home directory, the dot-directory, the ``$PATH``
    entry, the own tree). ``is_it`` is whether the directory is that path itself,
    rather than lying in it or holding it, for the words.
    """

    kind: SensitiveKind
    path: str
    is_it: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestedInPlace(InPlace):
    """
    The directory a parked ``request_session`` would start a session in, with
    the rung and containment it would run under (``RequestRung``), the
    permission rules the directory's own project settings carry
    (``ProjectRules``), and the live sessions already running in it
    (``live_here``, session ids): what ``app._measure_request`` resolves a
    request with a ``directory`` to when it knows the requester. An ``InPlace``
    in every other respect, and planned and launched as one.

    What the session's region reaches, as walked at park: the git repositories
    below the directory (``repositories``, None where nobody looked) and the
    sensitive places it is or holds (``sensitive``). The row says both
    (``ui.inbox.in_place_reach_said``), and at a rung that writes unattended an
    untrusted directory that reaches any of them is held (``app._measure_in_place``).
    """

    rung: RequestRung
    project_rules: ProjectRules = ProjectRules()
    live_here: tuple[str, ...] = ()
    repositories: RepositoriesBelow | None = None
    sensitive: tuple[SensitiveCase, ...] = ()


# What a parked ``request_session`` resolves to at park: the worktree it would
# make or the directory it would start in, with its rung when the requester was
# known (``RequestedWorktree``, ``RequestedInPlace``), or why none can be made
# (``PendingApproval.resolved``).
RequestResolution = NewWorktree | NewClone | InPlace | RequestHeld


# How much reasoning a session asks the model for: the five levels the SDK's
# ``ClaudeAgentOptions.effort`` and the CLI's ``--effort`` take (claude_agent_sdk
# ``types.EffortLevel``), spelled here so the core imports no SDK. None is "the
# model's own default, or the operator's Claude Code setting", and sends nothing
# (planning/2026-11-20-effort-is-chosen-per-session-and-role.md, R1).
Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORT_LEVELS: tuple[Effort, ...] = get_args(Effort)


def stated_effort(raw: object) -> Effort | None:
    """``raw`` as an effort level, or None for anything that is not one of the five."""
    return raw if isinstance(raw, str) and raw in EFFORT_LEVELS else None  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class LinkAsked:
    """
    One link New Task was pressed with: the running lead ``peer`` is to be
    linked to the session the launch starts, as a channel called ``name`` with
    ``charter``. An act asked of the window's channels, made when the session
    is announced (``app._launch``), and never a property of the session.
    """

    peer: str
    name: str
    charter: str


@dataclass(frozen=True, slots=True)
class Restart:
    """
    A launch that opens with no text of the operator's: a running session
    ended and resumed under another mode
    (planning/2026-11-25-a-mode-change-is-a-restart.md, R2). Its connect sends
    the restart notice and nothing else (``AgentSession.run``).

    A value of ``LaunchSpec.message`` rather than a flag beside it, so a spec
    cannot both carry the operator's message and say there is none.

    ``was`` and ``was_contained`` are the ended process's level and
    containment, read before anything moved them: the notice says which way
    the mode moved and asks the session to wait after a narrowing. The
    session file cannot say it, because the live narrow that comes first
    (R4a) has already written the new level to it.
    """

    was: Policy
    was_contained: bool


@dataclass(frozen=True, slots=True)
class LaunchSpec:
    """
    Everything an operator settles before a session exists.

    A value rather than a positional argument list, which is the correction row 9
    paid for: ``template`` was droppable because the callback took four loose
    strings and a three-argument lambda typechecked cleanly, so a relaunch silently
    started a team session solo. One more optional field on that signature would be
    one more chance at the same defect, and a launch path is exactly where a
    silently-dropped field is least visible -- the session starts, it just starts
    wrong.

    Not store state. It is what the launcher hands the driver, and nothing keeps a
    copy after the session announces itself.
    """

    task: str
    model: str
    # Absolute at every production construction. The default is relative, and
    # ``app._start_launch`` refuses a spec whose cwd is not absolute, so a spec
    # that leaves it -- or ``from_record`` of a record naming no directory --
    # starts nothing rather than starting in this process's directory.
    cwd: str = "."
    # The base ``cwd``'s writes are measured from, resolved by ``tree.session_base``
    # at the launch sites rather than here: this is a frozen value type and the
    # resolution stats the filesystem.
    #
    # None is honest rather than a default worth guessing at -- a spec built
    # without one measures against ``cwd``, which is what every record did before
    # the field existed.
    session_base: str | None = None
    # By name. None is solo, spelled here rather than at each call site because
    # `relaunch` and `fork` pass `AgentRecord.template`, which is None on any record
    # that is not a session root.
    template: str | None = None
    # The directory holding this session's brief, or None for a session launched
    # with nothing but its task.
    #
    # A path and never the content: a stored copy of premises is the duplicate
    # STYLE.md §1 names as this codebase's historic defect shape, and the brief is
    # on disk precisely so there is one home for it.
    #
    # Stored rather than derived, which is the part worth the argument. The
    # canonical location is `~/.claude/projects/<cwd-slug>/briefs/<session-id>/`,
    # and that *is* a function of two facts a record already holds -- so §1 says
    # compute it. It is stored anyway because a fork or a relaunch is a new session
    # id, so deriving would hand the new session an empty directory and lose the
    # premises at exactly the moment the record exists to keep them. A derived path
    # is right for a session that owns its brief and wrong for every session that
    # inherits one.
    brief: str | None = None
    # The id of an existing session to continue, or None to start a fresh one.
    #
    # It restores the conversation and nothing else. A resumed session has no
    # `AgentRecord` on the other side of the CLI, so `task`, `model`, `template` and
    # `brief` above are still whatever the operator supplied for *this* launch --
    # they are not read back out of the session being continued, and no surface may
    # present them as though they were.
    #
    # Deliberately not derived from `from_record`: a relaunch and a fork both want a
    # new conversation from the same premises, which is the opposite of this.
    resume: str | None = None
    # The containment configuration as the JSON string `ClaudeAgentOptions.settings`
    # takes -- what `gate.sandbox.containment_settings` returns -- or None for a launch that
    # is not contained. Text rather than anything structured for the reason
    # `driver.AgentSession.containment` gives: several of the keys have no slot in the
    # SDK's `SandboxSettings`.
    #
    # Not carried by `from_record`, and the contrast with `session_base` above is the
    # useful part. `session_base` is carried because a relaunch that measures against a
    # different base is a silent defect, so dropping it would lose a guarantee. This is
    # dropped because `ui/health.py` forks with `actions.fork(LaunchSpec.from_record(
    # root))` -- no modal, no combo, no confirmation -- and a fork is the one launch
    # path with no surface on which an operator chooses either of these. A value that
    # arrives without the surface that sets it is a value nobody chose.
    containment: str | None = None
    # Which allowlist the gate measures this session's calls against. `Policy.STRICT` is
    # the gate as it has always classified; nothing widens unless a launch says so.
    #
    # Not carried by `from_record` either, and it travels with `containment` rather than
    # separately: `planning/2026-09-03` records that the containment layer and the
    # under-gated allowlist are not separable, because the sandbox covers `Bash` and its
    # children while the writing tools run inside the CLI process. Carrying one without
    # the other would relaunch half an arrangement, and carrying both would make an
    # under-gated session inheritable in one click from a button pressed for an
    # unrelated reason.
    #
    # Per launch and nowhere else: this is deliberately absent from `Settings`, because
    # a persisted toggle is set for the session the operator is watching and forgotten
    # for the four they are not.
    #
    # The launch-time choice only. A session's live policy moves after it starts, via
    # `driver.AgentSession.set_policy`, so no surface may render this as what a running
    # session is currently gated by.
    policy: Policy = Policy.STRICT
    # How many sub-agents this one session may run at once, or None to use
    # ``Settings.subagent_cap``. ``app._launch`` is the only reader.
    #
    # None rather than a number, and the distinction is load-bearing twice. It keeps a
    # spec built without one behaving exactly as every spec did before the field
    # existed; and it leaves ``0`` free to mean what it says -- a session that may not
    # spawn at all, which is a thing an operator might want under the autonomous mode
    # and which ``spec.subagent_cap or settings.subagent_cap`` would silently eat.
    #
    # **Not carried by ``from_record``, for a different reason than ``containment``
    # and ``policy`` above.** Those are dropped because they are permissions and
    # ``ui/health.py`` forks with no modal and no confirmation, so a permission
    # arriving through a surface nobody saw is a permission nobody chose. A cap is
    # capacity, not permission, and that argument does not reach it. It is dropped
    # because ``AgentRecord`` does not hold one: there is nothing on a record to
    # carry, and the setting it would fall back to is the operator's current answer
    # rather than the one that happened to be in force when the session first ran.
    # Re-reading it is the behaviour a relaunch wants.
    subagent_cap: int | None = None
    # What the session is sent first, when that is not ``task``: the operator's
    # message on a resume. None sends ``task``, which is every fresh launch.
    #
    # Separate from ``task`` because ``task`` is also what the session's root is
    # announced with -- the card's title, and what ``from_record`` relaunches
    # from. A resume that carried "ok, carry on" there would retitle the session
    # and make Fork and Retry start a new one with it.
    #
    # Not carried by ``from_record``: a fork or a relaunch starts a conversation
    # from the task, and this is one message of the conversation it is not
    # continuing.
    #
    # A ``Restart`` sends neither: the session is sent only pptmstr's notice of
    # the mode it was restarted under (``launcher.restart_spec``).
    message: str | Restart | None = None
    # Whether ``task`` is only a title: the CLI's label for a conversation
    # whose original task nothing recorded (``AgentRecord.titled_by_label``).
    #
    # A resume carries it so the announce can say it of the record it builds,
    # and the card keeps both its title and the fact about it. ``from_record``
    # carries it too, and there it is a refusal in waiting: a fork or a
    # relaunch has only ``task`` to open the new conversation with, and the
    # shell starts nothing from a spec that says its task is no prompt.
    task_is_label: bool = False
    # The worktree ``cwd`` is to be, made by ``app._launch`` before the session is
    # built, or None for a launch into a directory that already exists.
    #
    # Not carried by ``from_record``: a record's ``cwd`` is the worktree once it has
    # been made, so a fork or a relaunch starts there as it would in any directory
    # (the 2026-10-07 worktree record's D7), and a spec that asked again would meet
    # its own branch and be refused. A resume is built from the recorded directory
    # and never carries one either.
    worktree: NewWorktree | NewClone | None = None
    # The session's reasoning effort, or None for the model's own default, which
    # puts no ``--effort`` on the CLI's argv at all (``Effort``). Carried by
    # ``from_record`` like ``model`` and not dropped like ``policy``: it is cost,
    # not permission.
    effort: Effort | None = None
    # The links to make between the session this starts and running leads,
    # one ``ChannelLinked`` each at its announce, in order
    # (planning/2026-11-20-a-session-can-start-linked.md, R4 and R7).
    #
    # **Defaulted, against the row-9 lesson above, on purpose**: every
    # constructor but New Task's should drop it. ``from_record`` carries none, so
    # Fork and Retry start unlinked; ``fleetsync.launched`` writes none, so a
    # session's file never names its links and a resume recreates nothing; and
    # ``launcher.resume_spec`` builds none. A link is an act on the window's
    # channels, not a premise of the session.
    links: tuple[LinkAsked, ...] = ()
    # The grants the operator saw resolved in New Task and launches this
    # session with (planning/2026-11-20-commands-are-granted-and-say-what-they-write.md
    # R3): ``app._launch`` arms them (``intents.GrantsArmed``) and hands them to
    # the session. Not carried by ``from_record``, for ``containment``'s reason:
    # a grant is a permission, and a fork has no surface on which one is seen.
    grants: tuple[Grant, ...] = ()
    # Whether a session's ``request_session`` asked for this launch and the
    # operator approved it (``launchrequest.spec_for`` is the only constructor
    # that sets it). ``app._start_launch`` reads it twice: the worktree is made
    # from a checkout nobody typed, so its git runs none of the programs that
    # checkout configures; and the session it starts may not request another.
    #
    # A field and not the log's origin label, because the protection must not
    # depend on which words a caller logs the launch under.
    #
    # Carried by a resume: ``fleetsync.launched`` marks the session file and
    # ``launcher.resume_spec`` is given the mark, so a requested session stays
    # one on every run. Not carried by ``from_record``, so a fork or a relaunch
    # of a requested session starts as the operator's own launch would, able to
    # request: the operator pressed it.
    from_request: bool = False

    def __post_init__(self) -> None:
        # The session is started in ``cwd`` and the worktree is made at
        # ``worktree.path``; two spellings would make one and start in the other.
        if self.worktree is not None and self.worktree.path != self.cwd:
            raise ValueError(
                f"a launch into a worktree at {self.worktree.path} names {self.cwd} as its cwd"
            )
        # A fresh conversation opened with nothing would start a session that
        # was never told what it is for.
        if isinstance(self.message, Restart) and self.resume is None:
            raise ValueError("a launch with no opening must resume a session")

    @classmethod
    def from_record(cls, record: AgentRecord) -> LaunchSpec:
        """
        The spec that starts this session again -- a relaunch, or a fork of it.

        One constructor rather than the same four lines in ``inbox`` and ``health``.
        Row 9's defect was those two call sites building a launch by hand and one of
        them omitting the template; two hand-built copies of a growing argument list
        will disagree eventually, and the failure is silent because a launch that
        drops a field still launches.
        """
        return cls(
            task=record.task,
            model=record.model,
            cwd=record.cwd or ".",
            # Carried, unlike a field row 9 dropped: a relaunch or fork of a
            # session measured from one base must not silently start measuring
            # from another, which is what recomputing it here would risk.
            session_base=record.session_base,
            template=record.template,
            brief=record.brief,
            task_is_label=record.titled_by_label,
            effort=record.effort,
        )


class TranscriptPresence(enum.Enum):
    """
    Whether the CLI still has the conversation a session file describes.

    Three answers and not a flag: the listing that would say can itself fail,
    and "could not look" read as either of the others is a card offering a
    resume that cannot happen or refusing one that can.
    """

    PRESENT = "present"
    GONE = "gone"
    UNKNOWN = "unknown"


class EndedHow(enum.Enum):
    """
    How a session's last run under pptmstr ended, as its session file has it.
    The values are the file's spellings.
    """

    CLOSED = "closed"
    FAILED = "failed"
    SHUTDOWN = "shutdown"


@dataclass(frozen=True, slots=True)
class Recalled:
    """
    What a session file knew about a session this process has not run.

    Its presence on a root's record (``AgentRecord.recalled``) is the statement
    "nothing here was observed by this process": there is no CLI process behind
    the record, no transcript was read, and nothing was spent.

    **Every time here is wall-clock seconds, and none of them may be put in the
    record's own time fields.** Those are ``time.monotonic()`` and exist to be
    subtracted from each other. A wall time converted to that clock is negative
    for anything before this boot, and falls behind by every suspend after the
    conversion, so "closed three hours ago" has to be worked out from
    ``last_active`` against a wall clock at the moment it is drawn.

    **None means the file did not say**, for every field. A reader shows the
    value or shows that it is not known; it does not show the default of the
    record field beside it. ``AgentRecord.policy`` on a recalled record is the
    case that matters: it holds ``STRICT`` because the field has no other way
    to say nothing, and the rung the session was granted is ``policy`` here
    (``AgentRecord.granted_policy`` answers for both kinds of record).
    """

    transcript: TranscriptPresence = TranscriptPresence.UNKNOWN
    # First launch under pptmstr, and the last turn end, end or launch.
    created_at: float | None = None
    last_active: float | None = None
    # None is a session that was killed, or one whose file does not say: the two
    # are not told apart by the file.
    ended_how: EndedHow | None = None
    # The rung as last granted, live changes included, or None when the file
    # names none this build knows.
    policy: Policy | None = None
    contained: bool | None = None
    # An estimate, for display. Never added to a total: it was not spent by this
    # process, and ``AgentRecord.usage`` on the same record is zero for that
    # reason.
    cost_usd: float | None = None
    # What the session's failure said, when it ended in one. Here and not in
    # ``AgentRecord.error``, which is the failure of a run this process saw.
    error: str | None = None
    # The last thing the operator sent the session, as the file has it: what
    # the resume form's message box opens with. None when the file holds none,
    # which includes a message too long for a file to keep.
    last_message: str | None = None
    # The sub-agent cap the session's last run was given.
    subagent_cap: int | None = None
    # Whether ``AgentRecord.task`` is the task the session was first launched
    # with. False for a session whose file records none -- one first run under
    # a build that wrote no file -- where the record's ``task`` is the CLI's own
    # label for the conversation: a title, and not a prompt to start a new
    # session from. ``created_at`` is then when this build first saw the
    # session and not when it began. None, like every field here, is that
    # nothing said; a reader acts on False.
    task_recorded: bool | None = None


class DetachRefusal(enum.Enum):
    """
    Why a session may not be taken off the fleet (``Snapshot.detach_refusal``).

    The first two are different mistakes and are told apart for that reason: one
    is a session still doing something, the other is one the operator sees as
    over and that is not.
    """

    NO_SUCH_SESSION = "no session under that id"
    # An agent of it is in a state that is not an end at all.
    NOT_ENDED = "an agent of it has not ended"
    # FAILED is an end a status update undoes: the driver reports an error
    # result with its client still connected, and the session's next message
    # makes it an ordinary session again. Closing it is what makes it final.
    FAILED_NOT_CLOSED = "it failed and has not been closed, so it can still answer"
    OWES = "something of it is waiting on you"


# -- connector health ---------------------------------------------------------------
# planning/2026-11-20-connectors-report-their-health.md, R1 and R4. Two signals kept
# apart: the CLI's word for its connection to a connector's MCP server, and what that
# connector's tools last did. Neither is inferred from the other: a connector can be
# connected and fail every call, which is the outage one light would show green.

# The word ``ConnectorReading.connection`` holds when the CLI said it is up.
CONNECTED = "connected"


@dataclass(frozen=True, slots=True)
class ConnectorReading:
    """
    One admitted connector as one status read saw it.

    ``connection`` is the CLI's word (``connected``, ``pending``, ``needs-auth``,
    ``failed``, ``disabled``, or one a later CLI adds), held as text so a new word
    is shown rather than refused; None is *unknown*: the read raised or timed out,
    or the CLI's answer did not name this connector. ``error`` is the CLI's text
    or why it is unknown. ``read_at`` is ``time.monotonic()``, as every time on a
    record is.
    """

    name: str
    connection: str | None
    error: str | None
    read_at: float

    @property
    def connected(self) -> bool:
        return self.connection == CONNECTED


@dataclass(frozen=True, slots=True)
class ConnectorCall:
    """
    How one call to a connector's tools ended: ``ok`` or not, the error as the
    tool result gave it, and when (``time.monotonic()``).
    """

    name: str
    ok: bool
    error: str | None
    at: float


@dataclass(frozen=True, slots=True)
class ConnectorHealth:
    """
    What the store holds for one connector of a session: the last reading, since
    when it has not read ``connected``, and the last call.

    ``down_since`` is stamped by the reducer and by nothing else: the ``read_at``
    of the first reading that was not ``connected`` -- an unknown one included --
    kept through every reading after it that is not ``connected`` either, and
    cleared by the first that is. A reading never says how long; only a run of
    them does.
    """

    name: str
    reading: ConnectorReading | None = None
    down_since: float | None = None
    last_call: ConnectorCall | None = None

    @property
    def connected(self) -> bool:
        """Whether the last reading said ``connected``. False before any reading."""
        return self.reading is not None and self.reading.connected


# What an unknown reading says when the CLI's answer did not name a connector the
# session holds.
NOT_REPORTED = "not in the CLI's status answer"


def _read(health: ConnectorHealth, reading: ConnectorReading) -> ConnectorHealth:
    """``health`` after ``reading``, with ``down_since`` as ``ConnectorHealth`` says."""
    if reading.connected:
        down_since = None
    elif health.down_since is not None:
        down_since = health.down_since
    else:
        down_since = reading.read_at
    return dataclasses.replace(health, reading=reading, down_since=down_since)


def connectors_polled(
    held: tuple[ConnectorHealth, ...],
    readings: tuple[ConnectorReading, ...],
    at: float,
    failure: str | None,
) -> tuple[ConnectorHealth, ...]:
    """
    A session's connectors after one status read (``intents.ConnectorsPolled``).

    **No read leaves an old ``connected`` standing.** A read that failed makes
    every held connector unknown at ``at``, with ``failure`` as its error, and its
    readings are not believed. A read that worked and does not name a held
    connector makes that one unknown (``NOT_REPORTED``). A reading for a name
    not held adds it, after the held ones, in the read's order. The last call of
    each is kept as it was: the two signals never touch.
    """
    if failure is not None:
        return tuple(_read(h, ConnectorReading(h.name, None, failure, at)) for h in held)
    named: dict[str, ConnectorReading] = {reading.name: reading for reading in readings}
    unreported = {h.name: ConnectorReading(h.name, None, NOT_REPORTED, at) for h in held}
    out = [_read(h, named.pop(h.name, unreported[h.name])) for h in held]
    out += [_read(ConnectorHealth(name), reading) for name, reading in named.items()]
    return tuple(out)


def connector_called(
    held: tuple[ConnectorHealth, ...], call: ConnectorCall
) -> tuple[ConnectorHealth, ...]:
    """
    A session's connectors after one connector call ended
    (``intents.ConnectorCallEnded``): the call is that connector's last, whatever
    its reading says. A call to a connector no read has named yet adds it, with
    no reading.
    """
    if not any(h.name == call.name for h in held):
        return (*held, ConnectorHealth(call.name, last_call=call))
    return tuple(dataclasses.replace(h, last_call=call) if h.name == call.name else h for h in held)


@dataclass(frozen=True, slots=True)
class AgentRecord:
    """One node in the agent tree."""

    node_id: NodeId
    parent: NodeId | None
    depth: int

    state: AgentState
    # Derived mechanically from current activity ("reading store.py", "running
    # pytest"), so it is always present and always free. Never produced by a
    # summarisation call -- this field is visible every frame.
    topic: str
    task: str
    model: str

    agent_type: str | None = None
    # The directory this agent runs in, inherited from the parent for sub-agents.
    # Chosen at launch and then, until this field existed, gone -- which left the
    # one axis the tool is sold on (work across several projects) unrenderable:
    # twelve sessions over three repos were twelve indistinguishable rows.
    #
    # The *fact*, not a project name. Grouping cwds into projects is a presentation
    # decision and is made in the UI (see ui/projects.py); putting the derived name
    # here would freeze one grouping rule into the store.
    cwd: str | None = None
    # The directory ``cwd``'s writes are measured from, resolved once at launch by
    # ``tree.session_base``. Inherited by sub-agents alongside ``cwd``, because a write
    # is placed against the pair and splitting them would measure a sub-agent in one
    # base and its parent in another.
    #
    # Stored rather than derived, and the reason is stronger than for ``cwd``: this
    # follows from ``cwd`` *through the filesystem*, and the reducer does no IO.
    # Freezing the answer at launch is also what keeps a run's measurements in one
    # unit for its whole life -- a symlink on the operator's path re-pointed mid-run
    # would otherwise change the units underneath comparisons already made.
    #
    # None on a record written before this field existed, which ``relative_write``
    # reads as "measure against ``cwd``" -- exactly what it did then.
    session_base: str | None = None
    # The work template this session was launched under, on a root record only.
    # None on a sub-agent, which does not have one.
    #
    # Stored for the same reason as ``cwd`` directly above: it is chosen at launch,
    # nothing else in the snapshot implies it, and a launch-time choice that is not
    # stored is simply gone. It lives on ``driver.AgentSession`` otherwise, which
    # the UI must not reach into -- a frame reads one Snapshot and nothing else.
    #
    # The *fact* -- the template's name -- not a derived "is a team" boolean. What
    # counts as a team is a presentation judgement (see ui/board.has_board), and
    # freezing one answer here would be the same mistake as storing a project name
    # instead of a cwd.
    template: str | None = None
    # Where this session's premises live, on a root record only, or None for a
    # session launched with nothing but its task. See ``LaunchSpec.brief`` for why
    # it is a path, why the store never holds the content, and why it is stored
    # rather than derived from ``cwd`` and the session id.
    #
    # Nothing reads it yet. That is the honest state of this row and not an
    # oversight: it makes premises *addressable*, which is the whole of step 1, and
    # the writer and the reader are steps 2 and 3. A path with no reader is a
    # smaller thing than a premise with no address.
    brief: str | None = None
    # Which allowlist this node's tool calls are measured against. Inherited by
    # sub-agents, because ``driver._policy_for`` classifies them under their
    # session's policy -- so a sub-agent that did not inherit here would carry a
    # record disagreeing with the gate that actually judges it.
    #
    # Stored for the same reason as ``cwd`` and ``template``: it is chosen at launch,
    # nothing else in the snapshot implies it, and it otherwise lives only on
    # ``driver.AgentSession``, which the UI must not reach into.
    #
    # ``STRICT`` rather than ``None`` on a record written without one, because STRICT
    # is what the gate classifies an unspecified launch against -- there is no
    # "unknown" state to be honest about, only the default the gate already applies.
    policy: Policy = Policy.STRICT
    # Whether the session's CLI process was started with sandbox settings
    # (``driver.AgentSession.contained``), as its announce said; a sub-agent's is its
    # session's. Stored for ``policy``'s reason: ``read_links`` tells a lead what its
    # peer's boundary is, and that reader has the snapshot and no session object.
    #
    # None, unlike ``policy``, because here there is an unknown to be honest about: a
    # record whose announce did not say has no default the process applies. Not that a
    # sandbox works either way -- ``AgentSession._unpaired`` says what passing this
    # does not establish. A recalled record's is ``Recalled.contained``.
    contained: bool | None = None
    # The reasoning effort this node was asked to run at, or None for the model's
    # own default: a running root's is its launch's (``LaunchSpec.effort``), a
    # recalled root's its session file's (``sessionfile.SessionFile.effort``), a
    # sub-agent's its role's, or the session's for a role that names neither a
    # model nor an effort (``driver.AgentSession._effort_for_type``). What the
    # model actually ran at is not this.
    effort: Effort | None = None
    # The level its calls last reported running at (a hook input's ``effort.level``:
    # after any downgrade for the model, a ``maxEffortLevel`` clamp or
    # ``CLAUDE_CODE_EFFORT_LEVEL``), or None until a call has said. Text and not
    # ``Effort``: it is the CLI's word, and a level a later CLI adds is shown as
    # it came. Not a default and not inferred from ``effort``.
    effort_applied: str | None = None
    # The model id the CLI last reported this node's assistant messages under
    # (``intents.ModelReported``), or None until one has in this run. ``model``
    # is what was asked for, often an alias ("opus") the CLI resolves; this is
    # what it resolved to. Not kept across a restart: a recalled root has none.
    model_reported: str | None = None
    usage: UsageRollup = field(default_factory=UsageRollup)
    context: ContextSnapshot | None = None
    # The session's admitted connectors, on its root's record only: a sub-agent
    # runs inside its lead's CLI process and uses its MCP connections, so health
    # is the process's (``ConnectorsPolled``, ``ConnectorCallEnded``). In the
    # order each connector was first reported. Empty for a session with none.
    connectors: tuple[ConnectorHealth, ...] = ()
    # The grants the operator armed for this session (``intents.GrantsArmed``), on
    # its root's record only: the store runs a ``CommandGrantedRun`` of any agent
    # of the session only against one of these. On the record rather than the
    # snapshot because the record is built again when the session is resumed
    # (``AgentSpawned``), and a resumed session has nothing armed until the
    # operator confirms its grants again.
    armed_grants: tuple[Grant, ...] = ()
    # A tuple, not one slot. An assistant turn can contain several tool calls, the
    # CLI dispatches PreToolUse for all of them concurrently, and the gate parks a
    # future for each -- three at once, measured. A single slot silently discarded
    # every approval but the last while their agents stayed blocked forever.
    pending: tuple[PendingApproval, ...] = ()

    def pending_by_id(self, pending_id: str) -> PendingApproval | None:
        return next((p for p in self.pending if p.id == pending_id), None)

    transcript: Transcript = field(default_factory=Transcript)
    # Both are time.monotonic(), never time.time(). These exist to be subtracted from
    # each other, and monotonic is the only clock that survives an NTP step or a
    # daylight-saving jump without producing a negative or wildly large duration.
    # Mixing the two clocks yields an elapsed time in the hundreds of thousands of
    # hours, which is at least loud; mixing them the other way is silently wrong.
    started_at: float = 0.0
    ended_at: float | None = None
    # When this node entered the state it is in now. Stamped by the store from the
    # frame clock, so it lags the emitting thread by at most one frame -- irrelevant
    # against waits measured in seconds, and the alternative was a required
    # timestamp on four intents that twelve call sites would have to remember.
    #
    # Exists because "how long has this been waiting on me?" had no answer for two
    # of the three obligation kinds. An approval carries requested_at and a failure
    # carries ended_at; a session that ended its turn with a question carried
    # nothing, so the one obligation most likely to be forgotten was also the one
    # that could not be sorted by age.
    state_since: float = 0.0
    # When this node's run last reported anything of its own (``store._is_activity``):
    # a state, a topic, usage, a tool call, a sub-agent's progress. None until it
    # has in this process. Stamped by the store from the frame clock, as
    # ``state_since`` is, and a fact rather than a derivation: ``state_since``
    # moves only on a change of state, so a lead running tools for an hour in one
    # state would otherwise read as an hour silent. What pptmstr says of it on its
    # own account is not its activity: a poll (``ContextPolled``,
    # ``ConnectorsPolled``), a root's announce, or the state it expects after
    # handing the session a prompt (``StateChanged.prompted``).
    active_at: float | None = None
    error: str | None = None
    # The last end of this node's run handed it to a successor under its id
    # (``intents.AgentFinished.handed_over``: a mode-change restart, a relaunch,
    # a resume over a running session), and was not a close. Written by every
    # end, so it is the last end's word alone. Ask ``Snapshot.restarting``,
    # which also requires that no run of the session has started since.
    handed_over: bool = False
    # Set once the operator has cleared this session's failure from the inbox. Only
    # meaningful while state is FAILED.
    acknowledged: bool = False
    # The whole of this node's final answer, on a sub-agent that has stopped.
    #
    # Not derivable from the transcript, which is the reason it is stored. The
    # transcript is an append-only stream of OUTPUT, TOOL_CALL and TOOL_RESULT
    # segments with no marker saying where an answer begins -- "the OUTPUT since the
    # last tool call" reconstructs it only for a sub-agent that never spoke
    # mid-run, and gets it wrong for one that did. The driver, by contrast, is
    # handed the answer whole on the SubagentStop hook and knows exactly what it is.
    #
    # Only a sub-agent has one today. A root's turn boundary is a ResultMessage,
    # which carries no parent_tool_use_id and so can never be attributed to a
    # sub-agent's node -- the reason this comes from the hook rather than from the
    # message stream.
    deliverable: str | None = None
    # When this node last read a digest (``board/digest.py``), or None if it never has.
    #
    # The mark a round is counted from, and it is here for the reason a delivered
    # concern carries ``delivered_at``: "since I last asked" kept in the bus
    # handler would be state the snapshot cannot see, lost on the handler's next
    # construction and invisible to the pane that draws the mark as a divider.
    #
    # Stored, not derived: nothing else in the snapshot records that a read
    # happened. Monotonic, like every stamp it is compared with.
    digest_read_at: float | None = None
    # Set on the root of a session recalled from its session file and not run by
    # this process; None on every record a run announced. See ``Recalled``.
    #
    # Such a record is DONE, the one state that owes nothing, idles and cannot be
    # moved by a status update. Its ``started_at`` is 0.0 and its ``ended_at``
    # None, which is how a record says it holds no time: the wall times are in
    # the value here. ``usage`` is zero, ``context`` None and the transcript
    # empty because this process observed none of them.
    #
    # ``AgentSpawned`` for the id builds a fresh record, so a resume clears this
    # by construction.
    recalled: Recalled | None = None
    # The operator took this session off the fleet. On a root only, and it is the
    # stored half of the answer: **ask** ``Snapshot.off_fleet``, which also
    # requires that nothing of the session can act or is owed. The store clears
    # it on any step after which that stops holding, so it never outlives a
    # session's being over.
    detached: bool = False
    # The announce said ``task`` is the CLI's label for the conversation and
    # not the task the session was launched with: a session first run under a
    # build that recorded none, resumed in this window. Ask
    # ``titled_by_label``, which answers for a recalled record as well.
    task_is_label: bool = False

    @property
    def titled_by_label(self) -> bool:
        """
        Whether ``task`` is only a title -- a summary, a first prompt or the bare
        id -- and not a prompt a new session can be started from. A closed card
        says so through its file's account (``Recalled.task_recorded``), and the
        record a resume of it announces through ``task_is_label``, so the answer
        does not change when the card is resumed.
        """
        if self.recalled is not None:
            return self.recalled.task_recorded is False
        return self.task_is_label

    @property
    def granted_policy(self) -> Policy | None:
        """
        The rung this node was last known to be gated by, or None when nothing
        says: the record's own for a node a run announced, the session file's for
        a recalled one.
        """
        return self.policy if self.recalled is None else self.recalled.policy

    def with_(self, **changes: Any) -> AgentRecord:
        """Copy with fields replaced."""
        return dataclasses.replace(self, **changes)


def stated_title(rec: AgentRecord) -> str:
    """
    What ``rec`` is titled by, of what it states, or "" where it states
    nothing: a sub-agent's role, falling back to its task, and a root's task.
    ``card_title`` is this with the session id for "". A peer's identity
    (``effects.peer_identity``) is this as it stands, because the description
    it is put in says the session id already.
    """
    if rec.node_id[1] is not None:
        return rec.agent_type or rec.task
    return rec.task


def card_title(rec: AgentRecord) -> str:
    """
    The fleet card's title for ``rec``: ``stated_title``, or the session id where
    it states none. The one rule behind ``ui.session_menu.card_title`` (whose
    docstring argues it) and fleet search.
    """
    return stated_title(rec) or rec.node_id[0]


def project_name(rec: AgentRecord) -> str:
    """
    The name of the directory ``rec`` is filed under, read from the record alone:
    the last part of its session base, or of its cwd where it records none; the
    path whole where it has no last part ("/"); "" where it records neither.
    ``ui.projects.project_key`` is the same reading through the disk.
    """
    base = rec.session_base or rec.cwd
    if not base:
        return ""
    return PurePath(base).name or base


ConcernId = str
TaskId = str


def _empty_map() -> Mapping[Any, Any]:
    return MappingProxyType({})


class Basis(enum.Enum):
    """
    How the author of a text says they know what it asserts.

    Three members and no more. They are the three ways a claim arrives at a board:
    its author executed something and is reporting the output; its author
    established it by reading code or records and executed nothing; or its author
    is passing on what another agent or a record said and checked neither. This
    repository already treats the first line as the one between a result and a
    guess (STYLE.md §2), and the second is the relay a lead performs every time an
    observation becomes a specification.

    **It is the author's statement and nothing else.** A sender cannot be wrong
    about who it is -- the gate establishes that -- and it can be wrong about this.
    Nothing checks it and nothing could: whether a suite was run is not a fact the
    snapshot holds. So every surface that shows a member shows it as said, never as
    found.

    **Unstated is ``None``, and there is deliberately no member for it and no
    default.** A text that arrived without one was not run, read or relayed as far
    as the board knows; it is unmarked, and filling in the likeliest member would
    put a claim in an author's mouth (STYLE.md §3, a default where the honest answer
    is a refusal). The fields below are ``Basis | None`` for that reason, and a
    reader of ``None`` is told the standing was not stated.

    No ordering is defined. A text of mixed standing is asked to carry the weakest
    that applies to anything in it, which is a rule for authors and is said to them
    in prose; nothing in the store compares two members.
    """

    RUN = "run"
    READ = "read"
    RELAYED = "relayed"

    @classmethod
    def stated(cls, raw: object) -> Basis | None:
        """
        The member an author's own spelling names, None when it named none, and
        ``ValueError`` when it named something that is not one.

        Absent and empty are both "did not say": a model handed an optional string
        fills it with ``""`` often enough that treating that as a mistake would
        refuse calls whose author meant to omit it. Case and surrounding space are
        forgiven, because ``READ`` is what agents write by hand. Nothing else is.

        Here rather than in ``bus.py`` because two readers apply it to the same
        arguments -- the handler that stores the basis and the approval row an
        operator signs it off from -- and a second spelling of the rule would let
        the row show a standing the handler then refuses.
        """
        if raw is None or not str(raw).strip():
            return None
        return cls(str(raw).strip().lower())


class MessageStatus(enum.Enum):
    """
    How settled a peer message's sender says what it states is
    (planning/2026-11-20-a-message-says-what-it-supersedes.md, R7).

    ``PROVISIONAL`` may change and is not to be built on as final.
    ``CONFIRMED`` is settled where it lives -- committed, merged, applied,
    decided -- and its sender undertakes to supersede the message if it
    changes. The sender's statement, like ``Basis``, and unstated is None
    with no member of its own.
    """

    PROVISIONAL = "provisional"
    CONFIRMED = "confirmed"

    @classmethod
    def stated(cls, raw: object) -> MessageStatus | None:
        """As ``Basis.stated``: absent or blank is None, an unknown word ``ValueError``."""
        if raw is None or not str(raw).strip():
            return None
        return cls(str(raw).strip().lower())


# An ``as_of`` that says the state was observed in the turn the message is sent
# from (R8). The other two forms are a command id and a peer message id.
AS_OF_SENT = "sent"


# The longest property a task may state.
#
# The property is one sentence and every surface shows it whole -- it is the one
# piece of a row's prose the board's budget never cuts -- so its length is paid in
# full by every board read, once per row, and has to be bounded where it is written
# instead. 300 is a judgement with two measurements behind it: the sentences this
# was built from ran 119 and 137 characters, so the limit is twice the longest with
# room to spare; and forty rows at the limit cost 12,000 characters, which leaves
# more than half of ``replies._MAX_BOARD_CHARS`` for everything that is not a property.
MAX_PROPERTY_CHARS = 300


def normalised_property(raw: object) -> str:
    """
    A stated property as one line: runs of whitespace collapsed, ends trimmed.

    A property is a sentence shown under a title, and a newline inside one would
    break the row it sits on in every surface that lays it out. Absent and blank
    both come back empty, which is "none was stated".

    Does not enforce ``MAX_PROPERTY_CHARS``. A refusal needs words and somebody to
    read them, so each writer measures with ``property_overrun`` and says so in its
    own voice; this is the spelling they all measure.
    """
    return " ".join(str(raw or "").split())


def property_overrun(text: str) -> int:
    """How many characters a normalised property is past the limit, or 0."""
    return max(0, len(text) - MAX_PROPERTY_CHARS)


# Spellings of "no" an author gives a flag it meant to leave unset.
_UNSET_FLAG = frozenset({"", "false", "no", "0", "none", "null"})


def stated_flag(raw: object) -> bool | None:
    """
    A boolean argument as its author gave it: True, False, or None when the value
    is not recognisably either.

    A JSON boolean is taken as it is. A string is read past its case, because a
    model fills a boolean with ``"true"`` and a tool that only knew ``True`` would
    drop the statement in silence. None is returned for anything else rather than a
    guess, and the two callers resolve it in opposite directions on purpose -- see
    ``stated_incident`` and ``bus.complete_task``.
    """
    if raw is None or raw is False:
        return False
    if raw is True:
        return True
    word = str(raw).strip().lower()
    if word in _UNSET_FLAG:
        return False
    if word in ("true", "yes", "1"):
        return True
    return None


def stated_incident(raw: object) -> bool:
    """
    Whether a concern's sender marked it as an incident.

    **Anything that is not a plain "no" is a yes.** ``incident="touched a file
    outside touches"`` is a sender saying something went wrong in the wrong
    argument, and reading it as unmarked would file a reported slip as ordinary
    mail. A concern wrongly carrying the marker costs a reader one look; one
    wrongly missing it is the uncounted incident the marker exists to end.
    """
    return stated_flag(raw) is not False


class ConcernState(enum.Enum):
    """
    Where a concern is between one agent posting it and another reading it.

    WITHDRAWN is terminal. A concern inside a team reaches it only from POSTED:
    once it has been delivered, the recipient has seen it, and pretending
    otherwise would make the store disagree with a transcript that already
    contains it. A peer message reaches it from DELIVERED too, by its sender's
    withdrawal (``store.mail._message_withdrawal_refusal``): ``delivered_at`` stays set, so
    the store still says the recipient read it, and the recipient's next read
    is told it was withdrawn (``Snapshot.withdrawn_untold``) rather than the
    transcript being contradicted.
    """

    POSTED = "posted"
    DELIVERED = "delivered"
    WITHDRAWN = "withdrawn"


# A contract's name as ``channels.contracts.is_contract_name`` accepts it, spelled
# here because the store may not import that module (it reads the disk).
# tests/test_contracts_store.py holds the two to the same names.
_CONTRACT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_CONTRACT_MARK = re.compile(r"(?P<name>[^@]+)@v(?P<version>[1-9][0-9]{0,8})")


class ContractFileIds(Protocol):
    """One file of a version, as far as the store reads it: its name and its bytes' SHA-256."""

    @property
    def name(self) -> str: ...

    @property
    def sha256(self) -> str: ...


class ContractHop(Protocol):
    """One link a forwarded version passed through, as far as the store reads it."""

    @property
    def channel(self) -> str: ...

    @property
    def link(self) -> str: ...

    @property
    def version(self) -> int: ...

    @property
    def publisher(self) -> tuple[str, ...]: ...


class ContractOrigin(Protocol):
    """
    Where a forwarded version came from, as far as the store reads it: the
    immediate source's link, name, version and publisher, the hops before it
    (``earlier``), and ``first``, where its author published it.
    """

    @property
    def channel(self) -> str: ...

    @property
    def link(self) -> str: ...

    @property
    def version(self) -> int: ...

    @property
    def publisher(self) -> tuple[str, ...]: ...

    @property
    def earlier(self) -> tuple[ContractHop, ...]: ...

    @property
    def first(self) -> ContractHop: ...


class ContractVersion(Protocol):
    """One version of a contract, as far as the store reads it."""

    @property
    def number(self) -> int: ...

    @property
    def publisher(self) -> tuple[str, ...]: ...

    @property
    def files(self) -> tuple[ContractFileIds, ...]: ...

    @property
    def status(self) -> str: ...

    @property
    def confirmed(self) -> bool: ...

    @property
    def confirmed_at(self) -> float | None: ...

    @property
    def origin(self) -> ContractOrigin | None: ...


class ContractFold(Protocol):
    """
    A contract's journal as ``channels.contracts.fold`` folds it
    (``channels.contracts.Contract``), as far as the store reads it. A protocol
    and not that class: ``channels.contracts`` reads the disk, and nothing the
    store imports may (tests/test_layers.py). tests/test_contracts_store.py
    holds the class to it. A contract reaches the store already folded, by the
    shell that read its journal (``intents.ContractsRead``).
    """

    @property
    def name(self) -> str: ...

    @property
    def versions(self) -> tuple[ContractVersion, ...]: ...

    @property
    def read(self) -> Mapping[tuple[str, ...], int]: ...

    @property
    def latest(self) -> ContractVersion | None: ...

    def changed_after_confirmation(self, number: int) -> bool: ...


# The store's copy of every link's contract journals (``Snapshot.contracts``).
LinkContracts = Mapping[ChannelId, Mapping[str, ContractFold]]


def contract_mark(name: str, version: int) -> str:
    """How a message names a contract version (R7 of the contracts record): ``name@vN``."""
    return f"{name}@v{version}"


def contract_marked(mark: str) -> tuple[str, int] | None:
    """The name and version ``mark`` names, or None for text no publish wrote."""
    found = _CONTRACT_MARK.fullmatch(mark)
    if (
        found is None
        or _CONTRACT_NAME.fullmatch(found["name"]) is None
        or found["name"].endswith(".")
    ):
        return None
    return found["name"], int(found["version"])


def contract_covers(new: ContractFold, held: ContractFold) -> bool:
    """
    Whether ``new`` is a fold of at least the records ``held`` was: every
    version ``held`` places, ``new`` places by the same number, publisher and
    files; every confirmation ``held`` holds, ``new`` holds; and every member's
    latest read in ``held`` is at most its read in ``new``. A contract's journal
    is only appended to, so of two folds of it the later covers the earlier.
    A short or failed journal read can still produce a fold missing a version
    an earlier read placed; that fold does not cover the held one, so the store
    keeps the earlier, fuller fold, whose version's bytes are still on disk.
    """
    if len(new.versions) < len(held.versions):
        return False
    for was, now in zip(held.versions, new.versions, strict=False):
        if (was.number, was.publisher, was.files) != (now.number, now.publisher, now.files):
            return False
        if was.confirmed_at is not None and now.confirmed_at is None:
            return False
    return all(new.read.get(reader, 0) >= number for reader, number in held.read.items())


@dataclass(frozen=True, slots=True)
class ContractStanding:
    """
    Where one member stands toward one contract on a live link it is on, derived
    from the store's copy of the contract's journal (``Snapshot.contracts``) and
    never stored (R8 of planning/2026-11-20-a-provider-publishes-its-contract.md).

    ``newer`` is the consumer's question: the latest version is past the last one
    this member read, or it never read one, and it did not publish the latest
    itself. ``changed_after_confirmation`` is the latest version's: its files
    (by name and SHA-256) differ from the latest earlier confirmed version's,
    which is never routine churn. ``read`` is the latest version this member read, None for none.
    """

    link: ChannelId
    name: str
    latest: int
    read: int | None
    newer: bool
    changed_after_confirmation: bool
    published_by_you: bool


@dataclass(frozen=True, slots=True)
class ForwardedBehind:
    """
    A contract forwarded from ``source`` onto ``target`` whose source has a later
    version than the latest forwarded (R10): ``forwarded`` is the newest source
    version ``target`` holds a copy of, ``latest`` the source's newest. Derived
    for a member of both links, the one who can forward it, by
    ``bus._forwarding_behind``'s rule, and never stored.
    """

    source: ChannelId
    target: ChannelId
    name: str
    forwarded: int
    latest: int


@dataclass(frozen=True, slots=True)
class Concern:
    """
    One agent's message to another, as a store object rather than text in transit.

    ``sender`` is stamped by the approval gate from the ``agent_id`` on the hook
    input, never taken from the tool's arguments. An in-process MCP handler is told
    only the tool name and its arguments -- no session, no agent, no tool-use id --
    so a sender the model wrote is a sender the model chose, and a worker posting
    as the lead would be an ordinary consequence of asking a model to fill a field
    rather than anything exotic. The gate is the only participant that knows who
    called, which makes it the authentication layer and not merely a policy one.

    ``body`` is the text as it will be delivered, which is not necessarily the text
    that was posted -- ``edited`` records that the operator changed it in flight.
    That capability is the reason this is a record at all: a concern that could
    only be allowed or denied would not need to exist outside the transcript.
    """

    id: ConcernId
    sender: NodeId
    recipient: NodeId
    subject: str
    body: str
    posted_at: float
    state: ConcernState = ConcernState.POSTED
    edited: bool = False
    delivered_at: float | None = None
    # The task this concern is about, when the sender named one.
    #
    # Optional because most concerns are not about a board row -- a question to the
    # lead, an answer, a heads-up -- and requiring one would make agents invent a
    # task id to send a message.
    #
    # This is what lets "claimed, and there is an open concern about it" be derived
    # rather than stored. The alternative that keeps being reached for is a fourth
    # ``TaskState`` or a "held deliberately" flag, and ``TaskState``'s docstring
    # already refuses that shape: intent stored as a flag is kept true by whoever
    # remembers to update it. A builder that stalls a task for a good reason
    # *already* records the reason by posting a concern -- the link was the only
    # thing missing, so the board can now show a reason for every stalled row that
    # anyone bothered to explain, with no new state and no flag to forget.
    #
    # Not validated against the board. A concern naming a task that does not exist
    # is still a message that was sent and delivered, and refusing it would put the
    # reducer in the business of rejecting mail over a typo in an optional field.
    # The projection reports the dangling reference instead, the way ``missing``
    # already does for a dependency that was never declared.
    task_id: TaskId | None = None
    # How the sender says it knows what ``body`` asserts, or None when it did not
    # say. The sender's claim about the text as it wrote it: an operator's edit in
    # flight changes ``body`` and sets ``edited``, and leaves this alone, so the two
    # are read together.
    basis: Basis | None = None
    # The sender marked this as a report of something that went wrong: a rule
    # broken, a file written outside ``touches``, a harness that restored over a
    # live tree. The sender's own statement, like ``basis``, and nothing acts on
    # it -- delivery, the gate and the inbox treat a marked concern exactly as an
    # unmarked one. It exists so that slips are countable instead of being a
    # sentence inside somebody's result.
    #
    # False is "not marked", which is not "nothing went wrong": most slips are
    # reported in prose by an agent that did not think to set this.
    incident: bool = False
    # The channel between two leads this message travels on, or None for mail
    # inside one team. A message with a channel is a peer message (``is_peer``):
    # it is read through ``Snapshot.peer_inbox_of`` and never ``inbox_of``, and
    # it is logged under its own record kind so a build that predates peer
    # messages reads it as unrecognised rather than as team mail.
    #
    # Keyword-only with no default, so that every construction states which of
    # the two it builds. A construction that forgot it would file a peer
    # message as team mail with no error anywhere, which is the one mistake
    # this field can make silently.
    channel: str | None = field(kw_only=True)
    # The sender asks for an answer. False claims nothing; nothing reads it on
    # a concern without a channel.
    needs_answer: bool = False
    # The message this one answers, when it answers one.
    re: ConcernId | None = None
    # The sender asks that this message wake nobody when it arrives.
    quiet: bool = False
    # The link a peer message was sent over (``Channel.id``), and None for team
    # mail. ``channel`` is the link's name, kept for display; a name is reused
    # once its link is closed, so what a message is handed over through, and
    # counted against, is this. Set exactly when ``channel`` is, which
    # ``__post_init__`` holds: a default here, and not a keyword every
    # construction must state, because the mistake to stop is a peer message
    # without its link and that is refused where it is built.
    link: ChannelId | None = field(default=None, kw_only=True)
    # Why it was withdrawn, as the withdrawer gave it: the sender's words,
    # quoted to the recipient that had read it. Held in this run only, so it
    # tells where the withdrawal came from: "" is one in this run that gave no
    # reason, and None one this run did not see -- restored from a log, which
    # keeps no reason -- or a concern not withdrawn.
    withdrawn_reason: str | None = field(default=None, kw_only=True)
    # Whether a peer message withdrawn after its lead read it has been listed
    # to that lead as withdrawn (``Snapshot.withdrawn_untold``). Set by the
    # read that lists it, so each withdrawal is listed once.
    withdrawal_told: bool = field(default=False, kw_only=True)
    # The sender's statements about a peer message
    # (planning/2026-11-20-a-message-says-what-it-supersedes.md), each None when
    # not stated, and none of them pptmstr's. ``supersedes`` is the id of one of
    # the sender's own earlier messages on the same link that this replaces;
    # being superseded is derived from it and never stored
    # (``Snapshot.superseded``). ``status`` is how settled the sender says it is.
    # ``source`` is one line naming where a relayed fact lives.
    #
    # ``as_of`` is the reference the sender gave -- ``AS_OF_SENT``, a command id,
    # or a message id handed on this link, or ``AS_OF_OTHER_LINK_REF`` in place of
    # one handed on another link (``Snapshot.as_of_reference``) -- and
    # ``as_of_wall`` the time pptmstr resolved it to, set exactly when ``as_of``
    # is. **``as_of_wall`` is ``time.time()`` seconds, the
    # one wall-clock time on a concern** -- every other is ``time.monotonic()``,
    # which its name says. The exception is deliberate: one of the three things it
    # resolves to, a command's ``End.at``, is wall-clock and the reducer reads no
    # clock to translate it; the link log's writer translates only ``at``, so a
    # wall time is written as it stands; and it is shown as a clock time and an
    # age against the wall clock at the read.
    supersedes: ConcernId | None = field(default=None, kw_only=True)
    status: MessageStatus | None = field(default=None, kw_only=True)
    as_of: str | None = field(default=None, kw_only=True)
    as_of_wall: float | None = field(default=None, kw_only=True)
    source: str | None = field(default=None, kw_only=True)
    # A write request the message carries (``channels.records.WriteRequest``),
    # or None for a message that asks for no outward write. The requester's
    # words; nothing gates on it.
    write: WriteRequest | None = field(default=None, kw_only=True)
    # The contract version this message announces (``contract_mark``:
    # ``name@vN``), or None for every message a lead wrote. **pptmstr's, never
    # the sender's**: only the publish and forward paths set it, after the
    # version landed on disk, and no tool takes it as an argument. A message is
    # drawn as pptmstr announcing a version from this and nothing else, so a
    # send_to_peer whose subject or text reads like an announcement is drawn
    # as the lead's words, which it is.
    contract: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        """
        Refuses a concern with no channel that sets a peer-message field, a
        contract mark that is not one, and a peer message that does not name
        its link.

        ``needs_answer``, ``re``, ``quiet`` and ``link`` ride only the
        ``peer-posted`` record, so a team concern carrying one would be filed as
        ``concern-posted`` and restored without it, with nothing raised. A peer
        message with no link could be handed over by no link at all, or by
        whichever link later took its name. Refused where it is built, which is
        outside the reducer: nothing in ``store._apply`` builds a concern from
        fields it has not checked.
        """
        if self.channel is None and (
            self.needs_answer
            or self.re is not None
            or self.quiet
            or self.link is not None
            or self.supersedes is not None
            or self.status is not None
            or self.as_of is not None
            or self.source is not None
            or self.write is not None
            or self.contract is not None
        ):
            raise ValueError(
                "needs_answer, re, quiet and link, and supersedes, status, as_of, "
                "source, write and contract, are peer-message fields: a concern with "
                "no channel cannot carry them"
            )
        if self.contract is not None and contract_marked(self.contract) is None:
            raise ValueError("a contract mark is a contract's name and its version, name@vN")
        if (self.as_of is None) != (self.as_of_wall is None):
            raise ValueError("as_of is held with the time pptmstr resolved it to, or not at all")
        if self.channel is not None and self.link is None:
            raise ValueError("a peer message names the link it was sent over")

    @property
    def is_peer(self) -> bool:
        """
        Whether this is a message between leads: derived from ``channel`` and
        never stored as a second flag.
        """
        return self.channel is not None


class TaskState(enum.Enum):
    """
    Deliberately without a BLOCKED member.

    Blocked-ness is a function of the dependency graph and is derived on read (see
    ``Task.is_claimable``). Storing it would be a second fact about the same thing,
    kept true by whoever remembers to update it on every completion -- which is the
    shape of the defect ``needs_you`` exists to fix, one layer down.

    Three states, all reachable: a released task returns to PENDING rather than
    reaching a terminal "abandoned". A task still CLAIMED by a node that has since
    died is a real condition and a derived one -- the claimer's state is already in
    the same snapshot -- so it belongs in a projection when there is a pane to show
    it in, not in a fourth member here that nothing sets.
    """

    PENDING = "pending"
    CLAIMED = "claimed"
    COMPLETED = "completed"


class TaskRefusal(enum.Enum):
    """
    Why a write to the board did not take effect.

    An enum rather than a string because the reducer is pure and prose is the
    shell's job: ``bus.py`` owns the words an agent reads, and a sentence built in
    ``_apply`` would be presentation smuggled into the core.

    The members are separate for the reason STYLE.md §3 gives -- an error message
    that does not distinguish the two mistakes it covers sends a worker back to
    make the same one. Three pairs are here for that reason alone:
    ``NOT_CLAIMED`` is "nobody holds this, claim it first" against ``NOT_YOURS``,
    "somebody else is working it, ask them"; ``ALREADY_COMPLETE`` is neither, and
    the recovery is to stop rather than to retry; and ``DUPLICATE_ID`` against
    ``WOULD_CYCLE`` is a name collision against a dependency graph the declarer has
    to redraw.

    ``NOT_THE_DECLARER`` and ``AMENDER_HELD_IT`` are the two ways an agent's
    amendment is turned away, apart for the same reason: the first is asking the
    wrong agent's question -- the declarer or the operator can make the change --
    and the second is the right agent asking for the one thing it may not have,
    whose recovery is the operator and not a retry. ``CLAIMER_AMENDED_IT`` is the
    second seen from the other side, on a claim: the task is there and is ready,
    and this agent is the one that may not take it.

    ``CLOSED_BY_OPERATOR`` is ``ALREADY_COMPLETE`` for a task the operator closed
    (``intents.TaskClosed``), apart because the agent that held it is in a
    different place from one finishing a task twice: it did not finish this, what
    it sent was not kept, and the files it was writing may be another agent's now.
    "Nothing is left to do" is the wrong thing to tell it.

    Five members are a declarer's withdrawal (``intents.TaskWithdrawn``), apart
    from the amendment's and the close's for the reason the pairs above are.
    ``NOT_THE_WITHDRAWER`` is an agent withdrawing a task it did not declare,
    other than its session's root standing in for a declarer that has stopped
    (``store.tasks._withdrawer_refusal``): the recovery is a concern to the declarer,
    and it is not ``NOT_THE_DECLARER``, whose words are about replacing a
    specification.
    ``WITHDRAW_FINISHED`` is a withdrawal of a task already finished, closed or
    withdrawn, where nothing is left waiting to let go of. ``NO_WITHDRAWAL_REASON``
    is a withdrawal whose reason is blank or longer than
    ``MAX_WITHDRAWAL_REASON_CHARS``: the reason is what the holder and every
    reader of the row are given in place of a result. ``WITHDRAWN`` is
    ``CLOSED_BY_OPERATOR`` for a task that was withdrawn: the holder's
    ``complete_task`` or ``release_task`` afterwards, refused because an agent
    called the work off and not because it was done or because the operator
    stopped it.
    ``WITHDRAW_HELD_LIVE`` is the root standing in for a stopped declarer, on a
    task held by an agent the root could not take the claim back from
    (``store.tasks._may_reclaim``): one that can still be woken, and may be holding
    the task across a wait. It is not ``NOT_THE_WITHDRAWER``, whose recovery is
    the declarer: here the declarer has stopped, and the recovery is the holder,
    which can release the task, or waiting until it has.

    ``STOPPED_BY_LEAD`` is ``WITHDRAWN`` for a holder the session's lead stopped
    (``Task.stopped``): its claim was given back by the lead's stop, so what it
    sends afterwards is refused and not kept, whoever holds the task now. Apart
    from ``NOT_CLAIMED`` and ``NOT_YOURS``, which it would otherwise read as,
    because the agent is told to stop and not to claim or ask.

    ``RESERVED_ID`` is a declaration whose id is ``ALL_WRITERS``. That word in
    ``depends_on`` means "every writer on this board", so a task with it as its
    id could never be named as a dependency. The recovery is another id, not a
    redrawn graph, which is why it is not ``DUPLICATE_ID``.

    ``ESCAPED_ID`` is a declaration whose id, or an entry of whose
    ``depends_on``, the store would not hold as sent (``stored_as_sent``): it
    holds a NUL, a lone surrogate, or a backslash spelling the escape of one.
    For the id the recovery is another id, as for ``RESERVED_ID``, but the
    mistake is a different one -- which characters, not which word -- so it has
    its own words. For an entry it is leaving the entry out or naming the task
    by its id. No declaration can put a task under such an id, and a task
    restored from an older board log under one cannot be depended on by id.

    ``NOT_APPLIED`` is the one member ``_apply`` never returns. It is the answer the
    Bridge hands back when the store never got to see the intent at all -- shutdown,
    mainly -- and it exists because the alternative fallback is reporting a success
    that certainly did not happen, which is the defect this whole channel is for.
    """

    DUPLICATE_ID = "duplicate_id"
    WOULD_CYCLE = "would_cycle"
    NO_SUCH_TASK = "no_such_task"
    NOT_CLAIMED = "not_claimed"
    NOT_YOURS = "not_yours"
    ALREADY_COMPLETE = "already_complete"
    CLOSED_BY_OPERATOR = "closed_by_operator"
    NOT_THE_DECLARER = "not_the_declarer"
    AMENDER_HELD_IT = "amender_held_it"
    CLAIMER_AMENDED_IT = "claimer_amended_it"
    NOT_THE_WITHDRAWER = "not_the_withdrawer"
    WITHDRAW_FINISHED = "withdraw_finished"
    NO_WITHDRAWAL_REASON = "no_withdrawal_reason"
    WITHDRAWN = "withdrawn"
    WITHDRAW_HELD_LIVE = "withdraw_held_live"
    STOPPED_BY_LEAD = "stopped_by_lead"
    RESERVED_ID = "reserved_id"
    ESCAPED_ID = "escaped_id"
    NOT_APPLIED = "not_applied"


class ClaimRefusal(enum.Enum):
    """
    Why a claim won no task.

    Its own enum and not more members of ``TaskRefusal``, because a claim is
    turned away for reasons no board write is: the task is there and is waiting
    on another, or the asker already has it. The members are apart for
    ``TaskRefusal``'s reason -- each has a different recovery, and "was not
    claimed" covering all of them sends an agent to read the board to find out
    which mistake it made.

    ``NOT_ON_YOUR_BOARD`` is one answer for an id nothing has and an id another
    session's board has. The asker can do the same thing about both, and telling
    them apart would report what is on a board it was never shown.

    ``NOTHING_CLAIMABLE`` is the only answer to a claim that named no task. It is
    not a mistake: the board is empty, or what is left is blocked, held, or
    something this agent gave back or wrote the specification of.

    ``COMPLETE``, ``CLOSED`` and ``WITHDRAWN`` are the three ways a named task is
    already finished, apart because only the first means the work was done. A
    task the operator closed (``Task.closed_by_operator``) or that was withdrawn
    (``Task.withdrawn``) reports no work, and "it is already complete" would
    have the claimer conclude that somebody did it.

    ``STOPPED_BY_LEAD`` is a claim of a task the claimer's own claim on was ended
    by the lead's stop of it (``Task.stopped``). A claim of that agent's that
    was in flight when the stop swept lands after the sweep; taken, it would put
    the work back in the hands the lead took it out of. A bare claim skips such a
    task rather than naming it.
    """

    NOTHING_CLAIMABLE = "nothing_claimable"
    NOT_ON_YOUR_BOARD = "not_on_your_board"
    HELD = "held"
    ALREADY_YOURS = "already_yours"
    COMPLETE = "complete"
    CLOSED = "closed"
    WITHDRAWN = "withdrawn"
    WAITING = "waiting"
    AMENDED_BY_YOU = "amended_by_you"
    STOPPED_BY_LEAD = "stopped_by_lead"


def normalised_touches(paths: Iterable[str]) -> tuple[str, ...]:
    """
    File paths in the one spelling the overlap check compares.

    Two leads writing ``./pptmstr/store.py`` and ``pptmstr/store.py`` mean the same
    file, and an overlap check on raw strings would miss it -- silently, producing
    exactly the concurrent write the field exists to prevent. Order is preserved and
    duplicates are dropped, so the stored tuple reads back as the declarer wrote it.

    **What it does not do**, stated because the gap is the interesting part: it
    does not resolve a path against a session's ``cwd``, follow a symlink, or
    reconcile an absolute path with a relative one. Those need the filesystem, and
    the reducer does no IO. A declarer that mixes absolute and relative paths gets
    no protection, which is a reason for the briefing to ask for paths relative to the
    session's directory rather than a reason to put a ``Path.resolve`` in a pure
    function.

    **The strip is an anti-evasion control, not a convenience.** The declaring caller
    is a model choosing its own spelling, and the reducer compares what this stores,
    so a caller free to pad a path is free to miss the overlap check:
    ``"  pptmstr/store.py  "`` names the same file and would collide with nothing.
    ``store.tasks._auto_depends`` is the whole of what keeps two agents out of one file, so
    that miss costs a concurrent write rather than a tidier string.
    ``tests/test_bus.py:test_a_caller_cannot_evade_the_overlap_check_with_its_own_spelling``
    is what pins it.
    """
    out: list[str] = []
    for raw in paths:
        cleaned = raw.strip()
        if not cleaned:
            continue
        # posixpath rather than os.path: a task's files are repository paths, and
        # the separator should not depend on which machine the orchestrator runs on.
        cleaned = posixpath.normpath(cleaned)
        if cleaned in (".", "..") or cleaned in out:
            continue
        out.append(cleaned)
    return tuple(out)


# The tools whose approved call writes a named file. Spelled here rather than
# taken from ``gate.rows.compose``, which branches on the same four names:
# ``gate.rows`` imports ``model``, so the import would close a cycle. Deliberate
# duplication, and pinned by a test against ``compose``'s own branch, because
# unpinned duplication is the thing that drifts (`STYLE.md` §3).
#
# ``NotebookEdit`` is in the set and carries ``notebook_path`` rather than
# ``file_path``; reading only ``file_path`` records a notebook write as no write.
WRITING_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})


@dataclass(frozen=True, slots=True)
class ApprovedWrites:
    """
    What a task's approved tool calls said they would write, accumulated.

    **These are approved writes, not landed ones.** The gate sees a call it
    permitted; the tool can still fail afterwards, and a permission the operator
    granted is not a filesystem fact. A reader who treats these as disk state will
    eventually read a divergence that is a failed tool call.

    **Retained rather than derived, and it is the exception it looks like.**
    ``gate.park.render_diff`` reads the current file from disk to build the diff at
    park time, so the "before" state lives only inside the parked record: once the
    write lands there is no snapshot the line counts follow from. `STYLE.md` §1's
    *derive; do not store* asks whether another fact in the same snapshot implies
    this one, and after the write none does.

    **The line counts are a lower bound, and three inputs put them there.** A
    ``NotebookEdit`` parks with no diff at all and contributes a path and no lines. A
    ``Bash`` heredoc contributes neither, and is invisible to this and always will
    be. A write whose task was completed in the same assistant turn is attributed to
    no open task and contributes nothing anywhere.

    ``paths`` is relative to the session's directory and distinct, in the order first
    written, so it can be compared against a declaration written in the same units.
    ``unplaced``
    holds the ones that could not be put in those units -- an absolute path outside
    the writing agent's ``cwd``, or a write by an agent whose ``cwd`` is unknown.
    They are held apart because a units mismatch reported as an out-of-declaration
    write is a false accusation, and it is the failure this split exists to prevent.
    """

    paths: tuple[str, ...] = ()
    unplaced: tuple[str, ...] = ()
    lines_added: int = 0
    lines_removed: int = 0

    def plus(self, other: ApprovedWrites) -> ApprovedWrites:
        """
        This measurement and another. Paths merge as a set; lines sum.

        A file written ten times is one path and ten writes' worth of lines. Summing
        the path count instead would report ten files, which is the number `Item 3`'s
        one line would then show the operator.
        """
        return ApprovedWrites(
            paths=_merged(self.paths, other.paths),
            unplaced=_merged(self.unplaced, other.unplaced),
            lines_added=self.lines_added + other.lines_added,
            lines_removed=self.lines_removed + other.lines_removed,
        )


def _merged(first: tuple[str, ...], second: tuple[str, ...]) -> tuple[str, ...]:
    return first + tuple(p for p in second if p not in first)


def count_diff_lines(diff: str | None) -> tuple[int, int]:
    """
    Lines added and lines removed in a unified diff. Pure: no disk, no clock.

    ``None`` and the empty string measure to zero rather than raising. Most of what
    an agent does parks with no diff -- ``Bash``, the network tools, ``NotebookEdit``
    -- so an exception here would fire on the ordinary case.

    **Stateful over hunks, and it has to be.** A ``@@`` header declares how many old
    and new lines its body holds, so the body is consumed against that budget and
    everything outside a body is skipped. Classifying by leading character instead
    would be fooled by this repository's own content: ``difflib`` prefixes a removed
    line with ``-``, so deleting a horizontal rule produces the physical line
    ``----``, and a ``---`` test applied to that reads a deletion as a file header.
    Inside a body the budget says the line is content, and ``----`` is unambiguously
    a removal.

    A diff whose before-text has no closing newline undercounts by one. ``_unified``
    splits with ``keepends=True`` and ``difflib`` emits no *\\ No newline at end of
    file* marker, so the last removal and the following addition arrive joined into
    one physical line. That is one of the reasons ``ApprovedWrites`` calls its line
    counts a lower bound.
    """
    if not diff:
        return 0, 0
    added = 0
    removed = 0
    old_left = 0
    new_left = 0
    for line in diff.splitlines():
        hunk = _hunk_budget(line)
        if hunk is not None:
            old_left, new_left = hunk
            continue
        if old_left <= 0 and new_left <= 0:
            continue
        if line.startswith("+"):
            added += 1
            new_left -= 1
        elif line.startswith("-"):
            removed += 1
            old_left -= 1
        elif line.startswith("\\"):
            # A "no newline" marker belongs to the line above and is not one itself.
            continue
        else:
            old_left -= 1
            new_left -= 1
    return added, removed


def _hunk_budget(line: str) -> tuple[int, int] | None:
    """
    How many old and new lines the hunk this line opens holds, or None if it opens
    no hunk. A range without a length is one line, which is the unified format's own
    default and not a guess.
    """
    if not line.startswith("@@"):
        return None
    body = line[2:].partition("@@")[0].split()
    if len(body) != 2 or not body[0].startswith("-") or not body[1].startswith("+"):
        return None
    lengths = []
    for part in body:
        _, sep, length = part[1:].partition(",")
        if sep and not length.isdigit():
            return None
        lengths.append(int(length) if sep else 1)
    return lengths[0], lengths[1]


def written_path(tool_name: str, args: Mapping[str, Any]) -> str | None:
    """
    The file a parked call names, or None when it names none.

    **None is not evidence that nothing is written.** ``Bash`` names no path and can
    write anything; a heredoc is invisible here and always will be. This answers
    "which file did the call declare", and a clean record over a session of ``Bash``
    calls has earned nothing.

    **The key is chosen by the tool, not by which one happens to be filled in.**
    ``NotebookEdit`` declares ``notebook_path`` and the other three declare
    ``file_path``, so a call carrying both has one target and one decoy. Reading the
    first truthy key let the decoy answer for it: a ``NotebookEdit`` naming a
    harmless ``file_path`` was measured on that while the tool acted on
    ``notebook_path``. Whether the CLI forwards an argument a tool's schema does not
    declare is unmeasured -- ``driver._stamp_bus_call`` records the same gap and
    writes its stamp unconditionally rather than resting on it -- and a containment
    check that is correct only if an unmeasured behaviour does not happen is the
    defect whether or not it happens.

    The path itself is returned exactly as it arrived, unstripped and unresolved.
    ``planning/2026-09-03`` §11 U5 is the constraint: this, ``normalised_touches``
    and ``relative_write`` must normalise identically or a declaration and a write
    are compared in different units, and a caller that needs a stricter reading of
    the spelling does it on top of this rather than by changing it here.
    """
    if tool_name not in WRITING_TOOLS:
        return None
    raw = args.get("notebook_path" if tool_name == "NotebookEdit" else "file_path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw


def relative_write(path: str, cwd: str | None, session_base: str | None = None) -> str | None:
    """
    A written path in the units a declaration is written in, or None when the two
    cannot be put in the same units.

    ``session_base`` is the base those units are measured from: the directory the
    session was launched in, resolved once at launch by ``tree.session_base`` and
    carried on ``AgentRecord``. It defaults to None, which measures against ``cwd``
    instead -- the behaviour of every record written before the field existed, and the
    reason adding it does not reinterpret history.

    **Both are needed, not either.** ``session_base`` places an absolute write, and
    ``cwd`` is what a *relative* write was typed against. The two are the same
    directory for a session launched today, and they are separate arguments because
    nothing in this function may assume that: a record may carry a base and no ``cwd``
    at all, and a sub-agent's pair is inherited rather than supplied. A model standing
    in ``<base>/pptmstr`` writing ``store.py`` means ``pptmstr/store.py``, and reading
    that against the base alone would record ``store.py`` and report a compliant agent
    as having written outside its declaration.

    A declaration is relative to the session's directory by construction:
    ``normalised_touches`` reconciles no absolute path with a relative one and says so,
    and ``bus`` and ``templates`` tell every lead the same. A write path is whatever
    the model passed. Comparing the two directly reports every write as
    out-of-declaration, which is the reverse of useful -- an affordance that fires on
    every row.

    ``cwd`` is the writing agent's own (``AgentRecord.cwd``, inherited from the
    parent for a sub-agent), so this is a string operation on facts already in the
    snapshot rather than a filesystem question. It follows no symlink and resolves
    nothing: an absolute path that is not under ``cwd`` returns None, and the caller
    records it as unplaced rather than as a divergence.
    """
    cleaned = path.strip()
    if not cleaned:
        return None

    base = _absolute(session_base)

    if not posixpath.isabs(cleaned):
        # A relative path is whatever the model typed, and it typed it against its
        # own ``cwd``. Expressing it against the base needs the step between the two;
        # skipping that step records a write to ``<base>/pptmstr/store.py`` as
        # ``store.py`` and then reads it as out-of-declaration.
        #
        # ``inner`` is "" both when there is no base to rebase onto and when the agent
        # already stands at it -- in either case the path is already in the units a
        # declaration is written in, which is the case every session launched today is
        # in.
        inner = "" if base is None else _within(base, _absolute(cwd))
        if inner is None:
            # A cwd that is not under the base it is paired with. The two disagree
            # about where zero is, and guessing which to believe would rebase the
            # write onto a tree it has nothing to do with.
            return None
        candidate = posixpath.normpath(posixpath.join(inner, cleaned)) if inner else cleaned
        if candidate == ".." or candidate.startswith("../"):
            # Climbed out of the base. There is no spelling of it in the declaration's
            # units, so the caller records it as unplaced rather than as a divergence.
            return None
        normalised = normalised_touches((candidate,))
        return normalised[0] if normalised else None

    measured_from = base or _absolute(cwd)
    if measured_from is None:
        return None
    prefix = measured_from if measured_from.endswith("/") else measured_from + "/"
    target = posixpath.normpath(cleaned)
    if not target.startswith(prefix):
        return None
    return target[len(prefix) :] or None


def _absolute(path: str | None) -> str | None:
    """
    ``path`` normalised, or None unless it is absolute. Pure: no filesystem.
    """
    if not path:
        return None
    base = posixpath.normpath(path)
    return base if posixpath.isabs(base) else None


def _within(base: str, inner: str | None) -> str | None:  # noqa: D401
    """
    ``inner`` expressed relative to ``base``: "" when they are the same directory,
    None when ``inner`` is not under ``base``.

    None rather than "" for the not-under case, because those are different answers.
    Treating an unrelated directory as the base itself would rebase every relative
    write in it onto a root it has nothing to do with.
    """
    if inner is None:
        return None
    if inner == base:
        return ""
    prefix = base if base.endswith("/") else base + "/"
    return inner[len(prefix) :] if inner.startswith(prefix) else None


def approved_write(
    tool_name: str,
    args: Mapping[str, Any],
    cwd: str | None,
    diff: str | None,
    session_base: str | None = None,
) -> ApprovedWrites:
    """
    One resolved approval, measured. Pure: the arguments are the whole input.

    ``args`` is what the operator approved. When a parked call was edited before it
    was approved that is ``edited_args`` over ``raw_args``, because correcting a
    wrong path is the first reason ``driver._park`` gives for edit-then-approve --
    so taking the path from the original arguments would name a file that was never
    written and miss the one that was.

    The line counts come from the diff regardless, and that diff was rendered from
    the arguments as parked. So on an edited call the counts describe what the
    operator reviewed rather than what reaches disk. They cannot be recomputed here:
    the "before" text came off the disk at park time and this function does no IO.
    """
    added, removed = count_diff_lines(diff)
    raw = written_path(tool_name, args)
    if raw is None:
        return ApprovedWrites(lines_added=added, lines_removed=removed)
    placed = relative_write(raw, cwd, session_base)
    if placed is None:
        return ApprovedWrites(unplaced=(raw,), lines_added=added, lines_removed=removed)
    return ApprovedWrites(paths=(placed,), lines_added=added, lines_removed=removed)


# An id, wherever one is written rather than looked up; ``bus.py`` bounds every id
# it is given by this. A channel's name has its own, shorter bound
# (``MAX_CHANNEL_CHARS``) and a message id its fixed shape.
MAX_ID_CHARS = 200


# How many wakes in a row one link may give its leads, with the operator not
# acting on the link in between, before the next is held and the operator is
# asked (``WakeChainHeld``). Only the operator's own acts on the link start
# the count again (``store.waking._moved``); a wake the system orders at a resume or
# a restore is not counted.
#
# Only the operator's, because the bound is the backstop on two agents waking
# each other, and whatever agents alone can produce they can produce every
# round: a lead can declare, claim and complete a task naming the link with
# nobody else involved, and either team's workers are busy whether or not the
# leads are getting anywhere. So no board activity counts, the link's own
# work done included.
#
# Six is three full round trips between two leads. A wake is a turn of one
# lead, coalesced per link, and a ``quiet`` message gives none, so six counts
# exchanges that each asked something of the other side. Too low costs a row
# in NEEDS YOU and one press to release it, and no message: they wait in the
# store whatever happens to the wake. Too high costs that many turns of two
# leads before anyone sees it. So the error is taken on the low side. The
# number is a first guess, not a measurement: it is to be tuned from use, by
# how often a held row turns out to be two leads working rather than looping.
PEER_WAKE_CHAIN = 6


@dataclass(frozen=True, slots=True)
class CheckInTold:
    """
    That the check-in of ``pause``, the pause in force on a link, has passed
    and has been told (``intents.LinkCheckInDue``): to its owner by a wake, or
    to the operator as a ``CheckInDue`` row when ``to_operator``. Which of the
    two is fixed at the tell, so an owner resumed later is not left without
    either. ``at`` is when, on the store's clock.

    Held whole and compared whole with the link's pause in force: a renewal is
    a new pause (its ``set_at``), so it, a lift and a close each leave this
    matching nothing, and it is dropped (``store.waking._still_owed``).
    """

    pause: Pause
    at: float
    to_operator: bool


@dataclass(frozen=True, slots=True)
class PeerStop:
    """
    A member session of a link stopped, as the lead at the link's other end
    is told of it (``PeerWakes.stopped``): ``session_id`` is the session that
    stopped, ``state`` the state its run ended in, and ``error`` why, when it
    failed. ``state`` None says its session is not in this window at all:
    pptmstr restarted since it last ran, or it was never resumed. ``at`` is
    when, on the store's clock.

    ``untold`` is every other member still to be told of it: set when the stop
    is recorded, and let go of for a session by its next
    ``read_peer_messages``, which carries it (``effects.PeerInboxDelivered.stopped``).

    ``running_since`` is set on a stop whose session has run again since the
    lead at the other end was told of it (``Snapshot.again``), by settling or
    by its failed run taking up work again: when, on the store's clock. Such
    a record tells that lead the session is running again, once, on its next
    read (``effects.PeerInboxDelivered.again``), and orders no wake.

    A run handed over to a successor under its id is not a stop and is never
    one of these: the root's record says it (``Snapshot.restarting``).
    """

    session_id: str
    state: AgentState | None
    error: str | None
    at: float
    untold: frozenset[str] = frozenset()
    running_since: float | None = None
    # The stopped run's own ``AgentFinished.ended_at``, on a stop recorded from
    # one; None on one read back from the told log or recorded at a settle.
    # With ``state`` and ``error`` it is which end this is: the stream's end
    # re-asserts a failure with its ``ended_at`` unchanged, and a later failure
    # of the same run has its own (``store.waking._stopped``).
    ended_at: float | None = None
    # Set only on an entry of ``Snapshot.again``, never on a stop on a link nor
    # in the told log: those among ``untold`` that had been woken for the stop
    # and had not read it when its failed run took up work again
    # (``store.waking._ran_again``). The stream's end re-asserting that same
    # failure hands the stop back to them to read, waking none a second time.
    unread: frozenset[str] = frozenset()


class WakeReason(enum.Enum):
    """What changed for a session that is woken (``SessionWoken``)."""

    DECISION_ANSWERED = "decision answered"
    DECISION_DISMISSED = "decision dismissed"
    COMMAND_ENDED = "command ended"
    CONCERN_TO_LEAD = "concern to the lead"
    # A linked lead's message is waiting on a link (Decided 10). The subject is
    # the link's id, and the wake carries no message text.
    PEER_MESSAGE = "peer message"
    # A link's pause reached its check-in and this lead owns it (R10 of
    # planning/2026-11-20-a-lead-reads-what-is-pending.md). The subject is the
    # link's id. Ordered once per pause and check-in (``model.CheckInTold``).
    CHECK_IN = "check-in due"
    # The lead at the other end of a live link stopped, or is not in this
    # window at a settle (A1 of planning/2026-11-29-a-session-never-fails-silently.md).
    # The subject is the link's id. Uncounted, and owed while the woken lead
    # is still to be told of it (``model.PeerWakes.stopped``).
    PEER_STOPPED = "peer stopped"


@dataclass(frozen=True, slots=True)
class WakeSpent:
    """
    What became of the last wake the shell let go of for one member session
    on one link (``Snapshot.wakes_spent``), from ``intents.PeerWakeSent``:
    ``at`` is when, on the store's clock; ``dropped`` is why it did not reach
    the session, None while nothing says so; ``read_at`` is when that
    session's lead next read the link, None until it has; ``reasons`` are
    what it was woken for (``WakeReason``): its mail, a stop of the
    lead across the link, or the link's pause's check-in.

    ``dropped`` None means handed to its session through the pool
    (``app._send_wakes``), not that the CLI acted on it. The pool's answer
    comes after: a wake it had no connected client for is marked dropped
    then (``PeerWakeSent.undelivered``). What says the lead saw what it was
    woken for is its read, which is why that is kept beside it.
    """

    at: float
    dropped: str | None = None
    read_at: float | None = None
    reasons: frozenset[WakeReason] = frozenset()


@dataclass(frozen=True, slots=True)
class PeerWakes:
    """
    What waking has done on one link (Decided 10): an entry of
    ``Snapshot.peer_wakes``, keyed by the link's id. The store's. Who is still
    to be told of a close, with how it closed (``closed_untold``,
    ``closed_swept``, ``closed_unknown``), and the check-in told
    (``check_in``) are written to the link's ``told`` log
    (``channels.facts.told_facts``) and restored from it at the next start;
    the rest is this run's, so a restart begins every link with no chain.

    ``chain`` is how many wakes agents' messages have ordered on the link
    since the operator last acted on it (``store.waking._peer_waking`` says what
    counts). At ``PEER_WAKE_CHAIN`` the next wake is held instead.

    ``pending`` is every member session woken on this link whose wake the
    shell has not yet sent (``intents.PeerWakeSent``) and that has not read
    the link since: a message that arrives meanwhile adds no second wake, and
    the line the wake is sent with counts what is waiting when it is sent.

    ``held`` is every member session whose wake was held, with when, on the
    store's clock: one ``WakeChainHeld`` row each.

    ``untold`` is every open decision raised on the link (Decided 12) that a
    member session other than its asker's has not yet been sent a wake
    naming, oldest first: the link's one wake names them beside its unread
    count, so a raise is coalesced with the link's messages and counted with
    them. A decision has no read receipt for the lead across the link, so
    what this holds is "not yet woken for", not "not yet read".

    ``heard`` is every (member session, decision) where that session's lead
    has been told, in this run, that the operator answered or dismissed a
    decision the lead across the link raised on it: the shell sent it a wake
    naming it (``intents.DecisionWakeSent``), at the operator's act or at a
    resume. A lead down when the operator ended one, or whose wake the shell
    dropped because its session failed or was closed first, is named it at
    its next ``SessionSettled``.
    Neither ``without`` nor a reset of the chain clears it: what a lead was
    told outlasts a wake and a resume, and goes only with the link or the
    process.

    ``owing`` is every pending session whose wake is to name the questions on
    the link it was handed and has not answered (``Snapshot.owed_answers``,
    ``Snapshot.peer_owing``). Only its ``SessionSettled``, an asker's
    ``BoardRestored`` that brings back a question it owes, or the operator's
    act on the link waking its held wake there, adds it
    (``store.waking._peer_waking``), and whatever lets go of the session's pending
    wake lets go of it too, so each names what is owed once and nothing
    after it re-arms that. A question is a
    thing the lead has already read, so naming it on every later wake would
    make each one about it.

    ``closed_untold`` is every member session not yet told that the operator
    closed the link with mail left on it (``Snapshot.left_on``): set at the
    close, and let go of for a session by its next ``read_peer_messages``,
    which lists it (``effects.PeerInboxDelivered.closed``). Until then each
    of the session's settles wakes it on the link again. It is the one thing
    kept for a link that is no longer live; ``without`` leaves it.

    ``closed_swept`` says the link was closed by a relink's sweep
    (``intents.LinkSwept``) and not by the operator's own close, and
    ``closed_unknown`` that the sweep could not read the link's conversation,
    so what it left is not known and no count of it is told
    (``Snapshot.closed_left``). Both are about the close ``closed_untold``
    tells, and are False for an operator's close.

    ``check_in`` is the link's pause whose check-in has passed and been told
    (``CheckInTold``), so the shell's word that it passed is acted on once per
    pause and check-in, across frames. ``without`` leaves it, since it was
    told whoever has resumed since.

    ``stopped`` is each member session of a live link whose run stopped, or
    that a member settled without, and has not run again since (``PeerStop``),
    one per stopped session, with who is still to be told of it. Kept in the
    link's told log beside a close's, so a lead not told before pptmstr
    restarts is told at its settle after it. A stop is said once to each lead
    and not repeated for a session already recorded stopped; the stopped
    session's own next ``SessionSettled`` lets it go. ``without`` leaves it:
    a lead owed a stop is owed it whether or not it was woken.
    """

    chain: int = 0
    pending: frozenset[str] = frozenset()
    held: tuple[tuple[str, float], ...] = ()
    untold: tuple[tuple[str, DecisionId], ...] = ()
    heard: frozenset[tuple[str, DecisionId]] = frozenset()
    owing: frozenset[str] = frozenset()
    closed_untold: frozenset[str] = frozenset()
    closed_swept: bool = False
    closed_unknown: bool = False
    check_in: CheckInTold | None = None
    stopped: tuple[PeerStop, ...] = ()

    @property
    def stopped_untold(self) -> frozenset[str]:
        """Every member session still to be told that the other member stopped."""
        return frozenset(sid for stop in self.stopped for sid in stop.untold)

    def stops_untold_to(self, session_id: str) -> tuple[PeerStop, ...]:
        """The stops on this link ``session_id`` is still to be told of."""
        return tuple(stop for stop in self.stopped if session_id in stop.untold)

    def is_held(self, session_id: str) -> bool:
        return any(sid == session_id for sid, _ in self.held)

    def untold_to(self, session_id: str) -> tuple[DecisionId, ...]:
        """The decisions ``session_id`` is still to be woken for, oldest first."""
        return tuple(did for sid, did in self.untold if sid == session_id)

    def without(self, session_id: str) -> PeerWakes:
        """
        This, with ``session_id`` neither pending nor held, and owed nothing.
        What it was told (``heard``) is kept.
        """
        return dataclasses.replace(
            self,
            pending=self.pending - {session_id},
            held=tuple(h for h in self.held if h[0] != session_id),
            untold=tuple(u for u in self.untold if u[0] != session_id),
            owing=self.owing - {session_id},
        )


@dataclass(frozen=True, slots=True)
class LeftOn:
    """
    What a link holds that nothing will hand over or answer, as one member
    sees it (``Snapshot.left_on``): messages it and the lead at the other end
    have not read, and questions each read and has not answered, by id.

    As a closed link's tell gives it (``Snapshot.closed_left``), ``swept``
    says a relink's sweep closed the link and not the operator's own close,
    and ``unknown`` that its conversation could not be read: then every
    count is empty and is not a count, and nothing that tells it may say one.
    """

    link: ChannelId
    name: str
    peer: str
    unread_by_you: tuple[ConcernId, ...] = ()
    unread_by_peer: tuple[ConcernId, ...] = ()
    you_owe: tuple[ConcernId, ...] = ()
    owed_you: tuple[ConcernId, ...] = ()
    swept: bool = False
    unknown: bool = False

    @property
    def any(self) -> bool:
        return bool(self.unread_by_you or self.unread_by_peer or self.you_owe or self.owed_you)


@dataclass(slots=True)
class _Waiting:
    """
    ``Snapshot.peer_index``'s tally of one shape of waiting peer mail while it
    is built: one message of the shape, how many wait, and when the oldest
    that asks anything was sent. Local to one build, and never kept.
    """

    shown: Concern
    count: int = 0
    oldest: float = math.inf


@dataclass(frozen=True, slots=True)
class PeerIndex:
    """
    What ``Snapshot.whose_move``, ``parked_on`` and a card's unread count read,
    bucketed by link in one pass over the snapshot (``Snapshot.peer_index``),
    so a frame asking about every link of every card scans the concern table
    once and not once per member per link.

    A reading of the one snapshot it was built from, never kept past it: a
    pane builds one at the top of its frame and drops it with the frame. One
    from another snapshot answers for that snapshot.

    ``parked`` is each link's parked calls (``parked_link``) in store order.
    ``operator`` is the oldest instant of what makes a link the operator's
    move. ``member`` is, by link and session, the oldest instant of what that
    session's lead owes on the link: a question handed over and unanswered, or
    mail a read would hand over that is not quiet alone. ``waiting`` counts
    the peer mail waiting for a node on a link (``peer_inbox_of``), by node
    and link.
    """

    parked: Mapping[ChannelId, tuple[PendingApproval, ...]]
    operator: Mapping[ChannelId, float]
    member: Mapping[tuple[ChannelId, str], float]
    waiting: Mapping[tuple[NodeId, ChannelId], int]


@dataclass(frozen=True, slots=True)
class ThreadMessage:
    """
    One peer message in a link's thread. ``answers`` is the message its
    ``re`` names when the store holds it, and None when it names none or one
    this store does not hold. ``answered_by`` is every message from its
    recipient's session whose ``re`` is it and that is not withdrawn, in
    store order.

    ``held`` is why the link will not hand the message over in this run
    (``why_held``'s words, the ones NEEDS YOU's ``PeerMailHeld`` row gives),
    for a message marked ``POSTED`` whose link would not deliver it
    (``Snapshot.peer_deliverable``): it is waiting on nothing a lead does.
    None for every other.
    """

    message: Concern
    mark: ThreadMark
    answers: Concern | None = None
    answered_by: tuple[ConcernId, ...] = ()
    held: str | None = None


@dataclass(frozen=True, slots=True)
class ThreadDecision:
    """One decision raised on a link, in its thread, open or ended."""

    decision: Decision


@dataclass(frozen=True, slots=True)
class ThreadParked:
    """
    A call parked for the operator's approval that acts across a link
    (``Snapshot.parked_on``): a send, a withdrawal, a channel decision, a
    contract published or forwarded onto it, or a pause of it. Not
    a message yet, and nothing of it reaches the other lead until the
    operator approves it; one of the things ``Snapshot.whose_move`` counts as
    the operator's move, so the thread shows it where the header says so.
    """

    pending: PendingApproval


ThreadRow = ThreadMessage | ThreadDecision | ThreadParked | ThreadWakeHeld


@dataclass(frozen=True, slots=True)
class ThreadSide:
    """
    One member of a link, and whether the messages it sent and the decisions
    it raised are all in this store: its lead ran in this process, so its
    board log was read when it started or it had none. A card recalled from
    its file and not resumed has its log unread, so what it sent and raised in
    an earlier run is not here. A resume files a new record with no
    ``recalled``, so the side is held from then on.

    **A known window reads held too early:** between a session's start (its
    root's ``AgentSpawned``) and its ``BoardRestored``, ``held`` is true while
    its earlier-run messages are not yet in the store. ``Snapshot.restores``
    cannot close it, since a session with no log has no entry there.
    """

    session: str
    held: bool


@dataclass(frozen=True, slots=True)
class LinkThread:
    """
    Everything on one link in store order (``Snapshot.thread``), and what the
    store holds of each side. Derived each time it is asked and never stored.
    """

    link: Channel
    rows: tuple[ThreadRow, ...]
    sides: tuple[ThreadSide, ...]


def why_held(world: Snapshot, link_id: ChannelId, messages: Iterable[Concern] = ()) -> str:
    """
    Why the link ``link_id`` hands ``messages`` over to nobody in this run, in
    words: a predicate of "the link". NEEDS YOU's ``PeerMailHeld`` row
    (``store.waking._owing_peer_mail``) and a link's thread (``Snapshot.thread``)
    both say it in these words.
    """
    link = world.channels.get(link_id)
    if link is None:
        # A channel log read short or stopped is withheld from the store whole
        # (``channels.facts.restore``), so the two look alike from here.
        return "is not open in this run (not restored, or its log not read whole)"
    if not link.live:
        return "is closed"
    # Live, and the message does not fit it: a record naming the link under
    # another name, or a sender no longer one of its members. The other name
    # is the reason, so it is said as one.
    others = sorted({m.channel for m in messages if m.channel and m.channel != link.name})
    if others:
        named = " or ".join(f"#{name}" for name in others)
        return f"does not hand these over: they name it {named}"
    return "does not hand these over"


def _thread_mark(message: Concern, answered: bool) -> ThreadMark:
    """``message``'s ``ThreadMark``, ``answered`` being whether a reply answers it."""
    if message.state is ConcernState.WITHDRAWN:
        if message.delivered_at is None:
            return ThreadMark.WITHDRAWN_UNREAD
        return ThreadMark.WITHDRAWN_READ
    if answered:
        return ThreadMark.ANSWERED
    return ThreadMark.POSTED if message.state is ConcernState.POSTED else ThreadMark.READ


def peer_addressed(sender: NodeId, recipient: NodeId) -> bool:
    """
    Whether a message between leads may run from ``sender`` to ``recipient``:
    each is the lead of its session, and the sessions differ. Nothing else is
    one, so the reducer files no other (``store._apply``'s ``ConcernPosted``) and
    a restore places no other (``store.restore._restored_concern``).
    """
    return sender[1] is None and recipient[1] is None and sender[0] != recipient[0]


def stated_provenance(channel: object, re: object, inside_charter: object) -> Provenance | None:
    """
    The provenance a declaration's arguments give, None when they give none, and
    ``ValueError``, with the sentence its author is refused with, when they
    cannot be read as one.

    Absent and blank are both "not given", as for every optional argument. What
    is refused is a name that is not text, a channel that is not a plain name
    (``_channel_refusal``), an ``re`` that is not a concern id
    (``ids.is_concern_id``), a charter mark that is not yes, no or unstated
    (``Charter.stated``), and ``re`` or a stated mark with no channel, which
    would say a request arrived on nothing. Here for the reason
    ``Charter.stated`` is: the parked row and the handler read one rule, the
    bound on a name's length included.

    Both names that pass are printable ASCII, so the name checked is the name
    the store keeps and the log writes: a channel by ``_channel_refusal``, and
    an ``re`` by its shape, which is hex.
    """
    named: list[str | None] = []
    for key, raw in (("channel", channel), ("re", re)):
        if raw is not None and not isinstance(raw, str):
            raise ValueError(f"{key} is not text. It is a name: give it as a string, or omit it.")
        named.append((raw or "").strip() or None)
    on, answers = named
    inside = Charter.stated(inside_charter)
    if on is None:
        if answers is not None or inside is not Charter.UNSTATED:
            raise ValueError(
                "re and inside_charter describe a request another lead made on a channel, "
                "and no channel was named. Name the channel, or omit all three for work "
                "your own team decided on."
            )
        return None
    refused = _channel_refusal(on)
    if refused is not None:
        raise ValueError(refused)
    if answers is not None and not ids.is_concern_id(answers):
        raise ValueError(
            "re is not a message id. A peer message's id is the one the bus gave it: "
            f"{ids.CONCERN.prefix} and {ids.CONCERN.hex_chars} hex digits."
        )
    return Provenance(on, answers, inside)


def kept_provenance(stated: Provenance | None, edited: bool) -> Provenance | None:
    """
    The provenance the board stores for a declaration that states ``stated``,
    when the operator ``edited`` the call before approving it.

    The charter mark is the declarer's statement about the request as it was
    sent, so an edit drops it to unstated, the way an edit drops a basis; the
    channel and the message stay, being what the operator approved whoever
    wrote them. The bus stores this (``bus.declare_task``) and the parked call
    predicts it from the operator's draft (``gate.rows.edited_provenance``): one
    rule, so what the operator is told is what is stored.
    """
    if stated is None or not edited or stated.inside_charter is Charter.UNSTATED:
        return stated
    return dataclasses.replace(stated, inside_charter=Charter.UNSTATED)


@dataclass(frozen=True, slots=True)
class Provenance:
    """
    Where a declaration came from when another lead asked for the work: the
    channel the request arrived on, the peer message it answers, and whether the
    declarer says the request is inside the channel's charter.

    **The declarer's statement, all of it.** No link exists to check the channel
    against yet, and nothing could check the charter mark: the charter is free
    text. On a reviewed rung the operator judges the request at the parked row,
    which shows this. Nothing shows it on AUTONOMOUS yet, where nothing parks.

    ``channel`` is never empty: a declaration without one has no provenance, and
    ``Task.provenance`` is None. ``re`` and ``inside_charter`` describe a request
    on a channel, so neither can stand without one, which is why they are here
    and not on ``Task``.
    """

    channel: str
    # The peer message the request arrived as, when the declarer named one. Not
    # checked against the store, for the reason ``Concern.task_id`` is not.
    re: ConcernId | None = None
    # The declarer's answer. Unstated is the declarer not saying, and nothing
    # fills it in.
    inside_charter: Charter = Charter.UNSTATED

    def __post_init__(self) -> None:
        """
        Refuses an empty channel: that is no provenance, which is
        ``Task.provenance`` None, and two spellings of it would let a reader
        that asks one miss the other.
        """
        if not self.channel:
            raise ValueError("a provenance names its channel: with none, there is none")

    def said(self) -> str:
        """
        The provenance as one line, the way DETAIL shows it: "requested on
        #<channel>, re <message>, inside charter: yes". The queue row says less
        (``gate.park.summarize``).
        """
        re = "" if self.re is None else f", re {self.re}"
        return f"requested on #{self.channel}{re}, inside charter: {self.inside_charter.value}"


@dataclass(frozen=True, slots=True)
class TaskVersion:
    """
    A specification a task used to have, and who replaced it when.

    Only ever a *prior* text: the one a task has now is on the task
    (``Task.detail``, ``Task.property``, ``Task.basis``), so a history that also
    held it would be a second copy to keep in step. ``Task.superseded`` is these in
    the order they stood.

    ``replaced_by`` is None for the operator, the way
    ``intents.TaskAmended.node_id`` is. It is also who wrote the text that came
    *next*, which is what makes every version's author readable without a second
    field: version one is the declarer's, and version n+1 is by whoever replaced
    version n.
    """

    detail: str
    property: str
    # The standing its own author gave this text, which left the task with it.
    basis: Basis | None
    replaced_at: float
    replaced_by: NodeId | None = None


@dataclass(frozen=True, slots=True)
class StoppedClaim:
    """
    A claim on a task that the session's lead ended by stopping its holder
    (``intents.TaskReleased.stop_note``), and what the lead said of it.

    ``holder`` is the agent that held the task and is stopped. ``note`` is the
    lead's account in one text: why, and the files the holder's calls had
    declared writing (``driver.StoppedAgent.wrote``), which is not a list of what
    changed on disk.
    """

    holder: NodeId
    note: str


@dataclass(frozen=True, slots=True)
class Task:
    """
    A unit of work an agent can claim.

    Carries no trace of the request that claimed it. An earlier draft put the
    winning ``claim_id`` here so the UI thread could find its own answer by
    scanning, which made a correlation token part of the domain and obliged
    ``TaskReleased`` to clear it -- miss that and a later claim reusing the id gets
    answered by a stale record. The reducer emits an ``Effect`` instead
    (``effects.py``), so the answer travels as a value and the record stays about
    the work.
    """

    id: TaskId
    title: str
    detail: str = ""
    depends_on: tuple[TaskId, ...] = ()
    # The files this task will write, normalised (``normalised_touches``).
    #
    # Stored rather than derived, and checked against STYLE.md §1 before being
    # added: nothing else in the snapshot implies which files a task will edit --
    # the work has not happened yet -- so this is the same case as ``declared_by``
    # and not a second copy of a fact something else already holds.
    #
    # It exists because per-file ownership was prose inside ``detail``, honoured by
    # every agent that read it and reached by nothing else. A lead declared two
    # tasks over the same three files with no dependency between them, two agents
    # wrote those files at once, and the only reason it cost minutes rather than a
    # corrupted file is that a worker noticed and released. ``depends_on`` is the
    # mechanism that prevents it, it is unbypassable, and it was simply not
    # invoked -- so the store derives it from this instead of trusting that the one
    # participant nothing checks remembered to.
    touches: tuple[str, ...] = ()
    claimed_by: NodeId | None = None
    state: TaskState = TaskState.PENDING
    declared_at: float = 0.0
    completed_at: float | None = None
    # Who put it on the board. Stored rather than derived because nothing else in
    # the snapshot implies it: there is one Store for the whole fleet, so `tasks` is
    # a global map, and an unclaimed task has no other node attached to it. Without
    # this a board cannot be scoped to the session whose agents are working it.
    declared_by: NodeId | None = None
    # The agents that took this task and gave it back, in the order they did.
    #
    # Stored rather than derived, and it is the one kind of fact that has to be:
    # release history is not implied by anything else in the snapshot. ``claimed_by``
    # is cleared by the release that creates this entry, so after it there is nothing
    # left to distinguish a task an agent has already declined from one it has never
    # seen. STYLE.md §1's question is whether another fact in the same snapshot
    # implies this one, and none does.
    #
    # It is not the ``claim_id`` mistake this record's docstring describes. That was a
    # transport correlation token, meaningful only to the request that minted it and
    # obliging every later arm to clear it. This is a domain fact -- an agent declined
    # this work -- and it is as much the board's business as who declared it.
    #
    # ``store.tasks._pick_claim`` consults it for a bare claim only, so a declined task is
    # skipped by the agent that declined it, stays claimable by every other agent, and
    # is still takeable by id by anyone including its releaser. A task that no agent
    # could claim at all would be worse than the loop this prevents: a board nobody is
    # watching cannot report a task it has quietly lost.
    #
    # Distinct, so it grows by one per agent that declines rather than once per
    # release, which is what keeps it small without a cap. Its ceiling is the number
    # of agents that have ever run against this board, and a cap would have to answer
    # "which release do we forget?" -- whose only safe answer is the one that
    # reintroduces the loop.
    released_by: tuple[NodeId, ...] = ()
    # What the approvals resolved while this task was claimed measured, accumulated.
    #
    # An accumulator rather than a projection, and it is the one place in this record
    # that has to be: each addend exists only inside the ``PendingApproval`` that
    # carried it, and that record is dropped in the same reducer arm that adds it
    # here (``ApprovedWrites`` carries why it cannot be recovered afterwards).
    #
    # Zero and unmeasured read the same, deliberately. A task that wrote nothing and
    # a task whose every write was a ``Bash`` heredoc both report zero, and nothing
    # here distinguishes them because nothing in the snapshot can.
    writes: ApprovedWrites = ApprovedWrites()
    # What the claimer said about the work when it finished: what was done, what was
    # run, what was not. Empty when it said nothing, which is an ordinary completion.
    #
    # Stored, and checked against STYLE.md §1 first: the only other place this text
    # exists is the transcript of the agent that wrote it, which no other agent can
    # read and no snapshot holds. A sub-agent's answer to its lead
    # (``AgentRecord.deliverable``) is a different fact with a different reader -- it is
    # about a node, it goes to one parent, and a worker that completes three tasks
    # has one of those and three of these.
    #
    # Written by ``TaskCompleted``, from the node holding the claim, and by
    # ``TaskClosed``, which composes the operator's closing words
    # (``closing_result``; ``closed_by_operator`` says which it was). Nothing
    # clears it and nothing has to: COMPLETED is terminal (a finished task can be
    # neither released nor claimed), so there is no later owner for a result to be
    # stale against. ``TaskAmended`` leaves it alone for the reason it leaves the
    # claim alone -- it rewrites what was asked, not what was reported.
    result: str = ""
    # How the author of ``detail`` says it knows what it asserts, or None when it
    # did not say. Replaced with the text by ``TaskAmended``: an amended ``detail``
    # is its amender's, so it carries the standing the amender gave it -- none, for
    # the operator -- and never the one the previous author gave other words.
    basis: Basis | None = None
    # The same statement about ``result``, by the claimer that wrote it. Its own
    # field rather than one shared with ``basis`` because the two texts have
    # different authors and are written at different times -- a specification
    # relayed from a reviewer is routinely completed by a builder that ran it.
    # None whenever ``result`` is empty: there is no text for it to be about.
    result_basis: Basis | None = None
    # The one property the work may not break, as one line, or empty when the
    # declarer stated none. Part of the specification: the operator signs it off
    # with the declaration, a claimer is handed it with ``detail``, and
    # ``TaskAmended`` is the only thing that changes it afterwards. Its own field
    # rather than a sentence inside ``detail`` because it is the part a reviewer
    # ranks findings against, and prose inside a specification is cut with the
    # specification on a crowded board.
    property: str = ""
    # What the claimer says its completion did NOT execute. Three values, and the
    # type is what keeps them apart:
    #
    # - ``None``: it did not say. The ordinary case, and never shown as "nothing".
    # - text: what was written and not run, in its words.
    # - ``""``: it stated that nothing its result names was left unrun -- the list
    #   of unrun things, given and empty.
    #
    # Written by the ``TaskCompleted`` arm with ``result``, and by nothing else.
    # The empty statement is kept only beside a result, because "everything I
    # named was run" names nothing when there is no result; text is kept either
    # way, since it says something on its own.
    not_run: str | None = None
    # When this task was last given back, or None if it never was.
    #
    # Stored because nothing implies it: a release clears ``claimed_by`` and adds
    # to ``released_by``, which is the set of agents that ever declined the task
    # and carries neither an order in time nor a time. A digest needs to say a
    # task came back during a round, and without this a released task and one
    # never claimed are the same record.
    released_at: float | None = None
    # Every specification this task had before the one it has now, oldest first.
    # Empty for a task that was never amended.
    #
    # Stored because an amendment overwrites ``detail`` and ``property``, and after
    # it nothing else in the snapshot holds what a claimer was working to or what
    # a finished result was a result of. Written by one arm, ``TaskAmended``, and
    # appended to only when the specification actually changed.
    superseded: tuple[TaskVersion, ...] = ()
    # The version the claimer was handed when it took the task, or None when
    # nobody holds it. ``claim_task`` copies the specification into the claimer's
    # context once, so this is the one version the board knows that agent has read.
    #
    # Stored because nothing implies it: a claim leaves no time behind, so it
    # cannot be placed among the amendments afterwards. Set by the claim, moved
    # forward by ``TaskVersionHanded`` when the holder is shown a later text,
    # cleared by a release and by the operator's close, and left alone by an
    # amendment and by the completion
    # -- which is what makes ``completed_version`` the text the result was written
    # against and not whatever stood on the board when the result arrived. Only
    # a reply that carries the text whole to its holder counts as a showing
    # (``intents.TaskVersionHanded`` names them); a holder that met a later
    # version in a listing is credited with the earlier one, which errs toward a
    # reader checking, never away from it.
    claimed_version: int | None = None
    # Every agent that has claimed this task, once each, in the order they first
    # did. Whoever holds it now or finished it is in here, and so is everyone who
    # gave it back.
    #
    # Stored, and not the same fact as ``released_by`` plus ``claimed_by``: an
    # amendment empties ``released_by`` because a declined offer no longer
    # exists, and "this agent has worked to this task's specification" has to
    # outlive exactly that. It is what the rule that an agent may not replace a
    # specification it has been bound by is asked of (``store.tasks._amender_refusal``).
    # Written by the claim arm and by nothing else; nothing clears it.
    held_by: tuple[NodeId, ...] = ()
    # The operator closed this task (``intents.TaskClosed``): it is COMPLETED
    # because the operator said to stop waiting for it, and no agent finished it.
    #
    # Stored, and not read off ``result``, which opens with
    # ``CLOSED_BY_OPERATOR`` on such a task: a claimer can type those words into
    # its own result, and who ended a task is the one thing about it that must
    # not be something an agent can write. Nor off "COMPLETED with no holder",
    # which a task built by hand also is. Written by one arm and never cleared.
    closed_by_operator: bool = False
    # Where the request for this work came from, when another lead asked for it
    # on a channel, or None for work the declarer's own team decided on. The
    # declarer's statement, written once by the declaration and never changed:
    # an amendment rewrites what is asked and not who asked it.
    #
    # Stored because nothing implies it: the peer message a request arrived as
    # is in the store, but which declaration answers it is the declarer's word.
    provenance: Provenance | None = None
    # Its declarer withdrew it (``intents.TaskWithdrawn``): COMPLETED so that
    # what waits on it stops waiting, and finished by no agent's work. ``result``
    # is ``withdrawal_result``, the declarer's reason behind a fixed label.
    #
    # Stored and not read off ``result`` for ``closed_by_operator``'s reason: a
    # claimer can type the label into its own result. Written by one arm and
    # never cleared. Never set together with ``closed_by_operator``: each arm
    # takes only an unfinished task.
    withdrawn: bool = False
    # Of a withdrawn task: it was its session's root that withdrew it, standing
    # in for a declarer that had stopped (``store.tasks._withdrawer_refusal``), so the
    # reason is the root's words and not the declarer's. False on any task not
    # withdrawn. Stored for ``withdrawn``'s reason, and because who withdrew it is
    # not otherwise on the record.
    withdrawn_by_lead: bool = False
    # Of a withdrawn task: the operator rewrote the reason before releasing the
    # call (``bus.EDITED_KEY``), so the words behind the label are the
    # operator's and not the withdrawer's. False on any task not withdrawn.
    withdrawal_edited: bool = False
    # Its declarer named ``ALL_WRITERS`` in ``depends_on``. While the task is
    # unfinished it waits on every unfinished task on its board that writes a
    # file, whenever that task was declared (``writers``).
    #
    # The declared fact is stored. The set it names is not, because touches and
    # states already hold it. A stored id list would go stale with every
    # declaration after this one, and that is the list a lead used to rewrite by
    # hand. Set by the declaration arm and never changed afterwards.
    after_all_writers: bool = False
    # The claims on this task that the lead ended by stopping their holders,
    # oldest first (``store.tasks._may_stop_claim``). Stored because nothing
    # else says it: the release that ended the claim is the holder's own to
    # nobody's eye -- ``claimed_by`` is cleared and ``released_by`` names the
    # lead -- and a stopped agent's call that was already in flight when the
    # claim ended has to be refused as a stopped agent's and not as one that
    # never held the task (``TaskRefusal.STOPPED_BY_LEAD``,
    # ``ClaimRefusal.STOPPED_BY_LEAD``). Appended once per holder, never
    # cleared: nothing lifts a stop.
    #
    # Written to the board log on the release that ended the claim
    # (``boardlog.Reclaimed.stop_note``) and restored with it. After a restart
    # the CLI can wake a stopped holder under the id it had, and the gate's
    # restored stop table (``sessionfile.read_stops``) refuses its every call;
    # this is the store's own refusal behind that one.
    stopped: tuple[StoppedClaim, ...] = ()
    # Of an after-all-writers task declared with the scoped word only
    # (``ALL_WRITERS_UNDER``): the normalised path prefixes its writers are
    # taken from. Empty is every writer on the board, which is also what a
    # board log written before the field restores, so a build that does not
    # know it waits on more writers and never on fewer. Set by the declaration
    # arm with ``after_all_writers`` and never changed afterwards.
    writers_under: tuple[str, ...] = ()

    # ``builtins.property`` by its full name below: inside this class the bare name
    # is the ``property`` field above.

    @builtins.property
    def version(self) -> int:
        """
        Which specification this is, counting the declaration as one.
        """
        return len(self.superseded) + 1

    @builtins.property
    def amended_at(self) -> float | None:
        """
        When the specification was last replaced, or None if it never was.
        """
        return self.superseded[-1].replaced_at if self.superseded else None

    @builtins.property
    def amended_by(self) -> NodeId | None:
        """
        Who last replaced the specification. None is the operator -- or nobody,
        which ``amended_at`` tells apart.
        """
        return self.superseded[-1].replaced_by if self.superseded else None

    @builtins.property
    def completed_version(self) -> int | None:
        """
        The version the result was written against, or None when there is no
        completion or the claim behind it recorded no version.

        Derived: a completion keeps ``claimed_version``, so a field of its own
        would be a copy of it on every finished task.
        """
        return self.claimed_version if self.state is TaskState.COMPLETED else None

    def was_amended_by(self, node: NodeId) -> bool:
        """
        Whether ``node`` wrote any version of this task after the first.

        Read off the history. An amendment that changed nothing added no version
        and does not count: nothing was rewritten.
        """
        return any(prior.replaced_by == node for prior in self.superseded)

    def wrote_outside_declaration(self) -> tuple[str, ...]:
        """
        The files this task wrote that ``touches`` does not name, in write order.

        Derived rather than stored: both sides are on this record, so a second field
        would be a copy of a fact this snapshot already implies -- kept true by
        whoever remembers to update it, which `STYLE.md` §1 names as the shape of
        this codebase's sync defects.

        **A task that declared nothing diverges from nothing.** Empty ``touches`` is
        the absence of a declaration rather than a declaration of no files, and
        reading it the other way makes every write by such a task out-of-scope --
        turning the one line the operator is meant to trust into a row that is always
        lit. What granularity a directory-shaped declaration should have is a
        separate question and is not answered here: the comparison is over whole
        normalised paths.

        Silence here is not compliance. ``ApprovedWrites.unplaced`` and every
        pathless tool are outside what this can see.
        """
        if not self.touches:
            return ()
        declared = frozenset(normalised_touches(self.touches))
        return tuple(p for p in self.writes.paths if p not in declared)

    def belongs_to(self, session_id: str) -> bool:
        """
        Whether this task is on ``session_id``'s board.

        Scoped by declarer, because a task carries no session otherwise and an
        unclaimed one carries no node at all. Scoping by *claimer* would empty a
        fresh board until somebody took something, which is the reverse defect.

        **An undeclared-by task belongs to no session, and that is deliberate.**
        Nothing in the application produces one -- ``bus.declare_task`` stamps the
        sender the gate authenticated, and an unstamped call raises rather than
        defaulting -- so the only sources are tests and a future operator-side
        write. Answering True here would make such a task claimable by every
        session at once, which is precisely the "claim work you were never shown"
        hole this predicate closes.

        One predicate rather than two agreeing filters: ``board.rows.board_tasks`` shows
        what it returns and ``store.tasks._pick_claim`` hands out what it returns, and
        those two had drifted -- the pane filtered by session and the reducer
        filtered by nothing.
        """
        return self.declared_by is not None and self.declared_by[0] == session_id

    def is_claimable(self, tasks: Mapping[TaskId, Task]) -> bool:
        """
        Pending, and every dependency completed.

        A dependency that does not exist counts as unsatisfied rather than as
        absent. Declaring a task against a typo'd id should leave it unclaimable
        and visibly so, not silently ready.
        """
        if self.state is not TaskState.PENDING:
            return False
        return not self.blocked_on(tasks)

    def blocked_on(self, tasks: Mapping[TaskId, Task]) -> tuple[TaskId, ...]:
        """
        The dependencies not yet completed, in declared order.

        ``is_claimable`` is defined in terms of this rather than repeating the
        walk, so the pane that shows *why* a task is blocked and the board that
        decides *whether* it is cannot disagree.

        A dependency naming a task that does not exist is unsatisfied, not absent
        -- same rule as ``is_claimable``, and the reason a typo'd id shows as
        blocked. So is one naming a task of another session's board
        (``dependency``). Whether such an id was ever declared on this board is
        a further question, and ``dependency`` returning None is its answer.

        Answered for a task in any state. A CLAIMED or COMPLETED task normally has
        none outstanding, but nothing in the store enforces that -- a task can be
        claimed and its dependency released afterwards -- and returning the honest
        graph answer is cheaper than a state guard that hides it.

        An after-all-writers task (``after_all_writers``) also waits on every
        task ``writers`` names, after its declared dependencies and without
        repeating them. For a CLAIMED one this includes a writer declared after
        the claim. Claimability was decided at the claim and is not taken back,
        but the holder is told what is still unfinished.
        """
        declared = tuple(
            d
            for d in self.depends_on
            if (dep := self.dependency(tasks, d)) is None or dep.state is not TaskState.COMPLETED
        )
        return declared + tuple(w for w in self.writers(tasks) if w not in declared)

    def writers(self, tasks: Mapping[TaskId, Task]) -> tuple[TaskId, ...]:
        """
        The tasks this task waits on because it is after every writer, in
        declaration order. Empty for any other task.

        A writer is a task on this task's board, other than this one, that is
        not COMPLETED and declares ``touches``. Another after-all-writers task
        is one too when it declares touches: it writes files, and a gate that
        let it run unfinished would break the promise that every unfinished
        writer is done first. One that declares none drops out with the rest of
        the tasks that write nothing. Two gates that both declare touches would
        each wait on the other, so the declaration arm refuses the second as a
        cycle (``store.tasks._cycle``). A withdrawn or operator-closed task is
        COMPLETED, so it drops out with no step of its own.

        Empty once this task is COMPLETED. A finished task waits on nothing,
        and a writer declared after it finished was never part of what it
        waited for. Read on every call: the set is never stored.

        A task with no recorded declarer is on no board, so it has no writers.

        A task declared with the scoped word (``writers_under``) counts only
        the writers with at least one of ``touches`` under one of its
        prefixes (``under``). The loop rule is the same: two scoped gates with
        touches under each other's prefixes would each wait on the other.
        """
        if (
            not self.after_all_writers
            or self.state is TaskState.COMPLETED
            or self.declared_by is None
        ):
            return ()
        session_id = self.declared_by[0]
        found = [
            t
            for t in tasks.values()
            if t.id != self.id
            and t.state is not TaskState.COMPLETED
            and t.touches
            and t.belongs_to(session_id)
            and (
                not self.writers_under
                or any(under(p, prefix) for p in t.touches for prefix in self.writers_under)
            )
        ]
        return tuple(t.id for t in sorted(found, key=lambda t: (t.declared_at, t.id)))

    def dependency(self, tasks: Mapping[TaskId, Task], task_id: TaskId) -> Task | None:
        """
        The task ``task_id`` names on this task's own board, or None when that
        board has no such task.

        **An id only another session's board has is not on this one.** ``tasks``
        is one map for every session, so an id written into ``depends_on`` can be
        answered by a stranger's task -- by a lead's own choice of id, or because
        a restore left this board's task of that name out for the collision. A
        task waiting on that would be waiting on work its board does not show,
        and would be released by a completion nobody on it made. It reads as
        missing instead: unsatisfied, and said to be.

        A task with no recorded declarer is on no board (``belongs_to``), so
        there is none to scope its dependencies to and the id is looked up as it
        is. Nothing in the application produces one.
        """
        other = tasks.get(task_id)
        if other is None or self.declared_by is None:
            return other
        return other if other.belongs_to(self.declared_by[0]) else None


# What an agent of an earlier run of its session is called on every surface, after
# its address (``Snapshot.of_earlier_run``). ``addresses.FOREIGN`` is the same
# qualifier in space; this one is in time.
#
# It says "run" and not "restart" because two things end a run and only one of
# them is pptmstr restarting: a session resumed inside one window starts a new
# run too, and nothing was restarted.
EARLIER_RUN = "from an earlier run"
# The name the qualifier is imported under by the modules that write it into what
# an agent reads. One value, so a board row and a bus reply cannot call one agent
# two things.
BEFORE_RESTART = EARLIER_RUN

# What leads the result of a task the operator closed (``intents.TaskClosed``).
CLOSED_BY_OPERATOR = "closed by the operator"

# The word in a declaration's ``depends_on`` that means "every writer on this
# board, declared before or after me" (``Task.after_all_writers``). The
# declaration arm takes it out of ``depends_on`` and sets the flag, and refuses a
# task with it as its id (``TaskRefusal.RESERVED_ID``).
ALL_WRITERS = "all-writers"

# What leads the scoped word: ``"all-writers:<prefix>"`` in ``depends_on`` means
# every writer on this board with a file of ``touches`` under ``<prefix>``,
# declared before or after me (``Task.writers_under``). One worktree's final
# check is a gate on its directory and on no other's.
ALL_WRITERS_UNDER = f"{ALL_WRITERS}:"


def is_all_writers_word(entry: str) -> bool:
    """
    Whether a ``depends_on`` entry is ``ALL_WRITERS`` or the scoped word, so it
    names a set of writers and not a task. The declaration arm takes every such
    entry out of ``depends_on`` and refuses a task whose id is one
    (``TaskRefusal.RESERVED_ID``).
    """
    return entry == ALL_WRITERS or entry.startswith(ALL_WRITERS_UNDER)


def all_writers_scope(named: Iterable[str]) -> tuple[bool, tuple[str, ...]]:
    """
    What the gate words in ``named`` declare: whether the task waits on writers
    at all, and the prefixes it waits on writers under, empty for every writer.

    The prefixes are normalised as ``touches`` is (``normalised_touches``), so
    ``./a/`` and ``a`` are one prefix and compare against the stored spelling.
    The plain word takes in every writer, so beside it the scoped ones add
    nothing and the answer is empty. So does a scoped word whose prefix
    normalises to nothing (``""``, ``"."``, ``".."``): the whole tree is under
    ``"."``, and reading it as no writers would let the gate run first.
    """
    words = [d for d in named if is_all_writers_word(d)]
    if not words:
        return False, ()
    if ALL_WRITERS in words:
        return True, ()
    prefixes: list[str] = []
    for word in words:
        prefix = normalised_touches((word[len(ALL_WRITERS_UNDER) :],))
        if not prefix:
            return True, ()
        prefixes.extend(p for p in prefix if p not in prefixes)
    return True, tuple(prefixes)


def under(path: str, prefix: str) -> bool:
    """
    Whether the normalised ``path`` is ``prefix`` or inside it, by whole
    components: ``a/b`` is under ``a`` and ``a/bc`` is not.
    """
    return path == prefix or path.startswith(prefix if prefix.endswith("/") else f"{prefix}/")


def stored_as_sent(task_id: str) -> bool:
    """
    Whether the store holds a task declared as ``task_id`` under that same id.

    The reducer makes every string drawable as it enters (``store._drawable``),
    and ``drawable.text`` rewrites a NUL, a lone surrogate and a backslash
    spelling the escape of one. An id it rewrites is stored under another id
    than the one sent, so every later call naming it as sent misses, and one
    naming it as stored is rewritten again and misses too: ``text`` is not
    idempotent. The declaration is refused instead (``TaskRefusal.ESCAPED_ID``),
    by the bus before anything is emitted and by the declaration arm for every
    other emitter. A declaration with an entry of ``depends_on`` that this
    answers False for is refused the same way, so no declaration names such an
    id in either place.

    One answer whichever side asks. The arm sees the id after ``text``, the
    bus before it, and ``text(raw) == raw`` exactly when
    ``text(text(raw)) == text(raw)``: anything ``text`` writes begins with a
    backslash it would write again.
    """
    return drawable.text(task_id) == task_id


def closing_result(reason: str) -> str:
    """
    The result of a task the operator closed: ``CLOSED_BY_OPERATOR``, and behind
    it the operator's reason exactly as typed. A reason of nothing but
    whitespace is no reason, and the label stands alone.

    Composed here, once, because two things write it and must agree to the
    character: the reducer's arm, and a board log reading the close back.
    """
    return f"{CLOSED_BY_OPERATOR}: {reason}" if reason.strip() else CLOSED_BY_OPERATOR


# What leads the result of a task its declarer withdrew (``intents.TaskWithdrawn``).
WITHDRAWN_BY_DECLARER = "withdrawn by its declarer"

# What leads it instead when the session's root withdrew it in place of a
# declarer that had stopped (``Task.withdrawn_by_lead``).
WITHDRAWN_BY_LEAD = "withdrawn by its session's lead, its declarer having stopped"

# What follows either when the operator rewrote the reason in flight
# (``Task.withdrawal_edited``).
REASON_EDITED = "reason as edited by the operator"


def withdrawal_label(by_lead: bool = False, edited: bool = False) -> str:
    """
    Who withdrew a task, and whose words its reason is: ``WITHDRAWN_BY_DECLARER``
    or ``WITHDRAWN_BY_LEAD``, then ``REASON_EDITED`` when the operator rewrote it.

    One function for every surface that names a withdrawal -- the result the
    store composes, the board's row, the digest -- so none of them can attribute
    the reason to the declarer when the lead or the operator wrote it.
    """
    who = WITHDRAWN_BY_LEAD if by_lead else WITHDRAWN_BY_DECLARER
    return f"{who}, {REASON_EDITED}" if edited else who


def withdrawal_result(reason: str, by_lead: bool = False, edited: bool = False) -> str:
    """
    The result of a withdrawn task: ``withdrawal_label``, and behind it the
    reason exactly as the store holds it.

    Composed here, once, for ``closing_result``'s reason: the reducer's arm and
    a board log reading the withdrawal back must agree to the character. A
    withdrawal always has a reason (``TaskRefusal.NO_WITHDRAWAL_REASON``), so
    there is no bare form.
    """
    return f"{withdrawal_label(by_lead, edited)}: {reason}"


def withdrawal_reason(result: str, by_lead: bool = False, edited: bool = False) -> str:
    """
    The reason a withdrawn task's result was composed from, or of that result's
    first line: the inverse of ``withdrawal_result`` for the same two flags.

    **Only for a row known to be withdrawn**, with that row's flags: a claimer
    can open a result of its own with the same words.
    """
    return result[len(withdrawal_result("", by_lead, edited)) :]


# The operator's reason for closing a task. A close whose reason is longer is not
# applied (the ``TaskClosed`` arm), and is never cut: the reason becomes the
# task's result and the body of what its holder is told, byte for byte, and a
# pasted file there is a board record no log will take. The box that takes the
# reason reads this to refuse a longer one with the count, since the arm's
# refusal has nobody to reply to. The size of an operator's answer to a decision,
# which is the same kind of text.
MAX_CLOSE_REASON_CHARS = MAX_ANSWER_CHARS

# How many peer messages withdrawn after their lead read them one
# ``read_peer_messages`` lists (``Snapshot.withdrawn_untold``); the rest are
# counted, and listed by the reads after it. Bounded because the "told" mark is
# this run's: after a restart every one in the logs read is listed again, and an
# old link's would otherwise flood the first read. Three, as many as a wake names
# by id (``waketext.WAKE_DECISIONS_NAMED``).
MAX_WITHDRAWALS_LISTED = 3

# A declarer's reason for withdrawing a task. The same kind of text as the
# operator's reason for a close, and refused over the bound for the same reason.
MAX_WITHDRAWAL_REASON_CHARS = MAX_CLOSE_REASON_CHARS

# The agent id of the node standing for the operator as the sender of a concern
# (``operator_party``). The ``/`` is there for the reason ``_ADDRESS_ONLY`` has
# one: no id the CLI hands an agent contains it.
_OPERATOR_PARTY = "operator/"


def operator_party(session_id: str) -> NodeId:
    """
    The node a concern from the operator is sent by, on ``session_id``'s board.

    A concern has a sender and a board is scoped by its sender's session, so
    the operator's mail needs a node in the session it is about. Not an agent
    and never one: nothing spawns under it, it has no record and no address,
    and no bus call can be stamped with it -- the gate stamps a caller with the
    id the CLI gave it. So a concern from this node was filed by the store, on
    the operator's action, and by nothing else.

    Deliberately not the session's root. A message the lead did not write,
    shown as the lead's, is the one misattribution a reader would never think
    to doubt.
    """
    return (session_id, _OPERATOR_PARTY)


def is_operator(node: NodeId) -> bool:
    """Whether ``node`` is ``operator_party``'s stand-in for the operator."""
    return node[1] == _OPERATOR_PARTY


# What the id of a ``closing_notice`` begins with, ahead of its task's id.
_CLOSING_NOTICE = f"{_OPERATOR_PARTY}closed/"


def is_closing_notice(concern_id: ConcernId) -> bool:
    """
    Whether a concern's id is one ``closing_notice`` made.

    For a reader that has a concern's projection and not its sender's node. A
    concern an agent posts is given its id by the bus, which mints none of this
    form, so the id says as much as the sender does.
    """
    return concern_id.startswith(_CLOSING_NOTICE)


# What the id of a ``withdrawal_notice`` begins with, ahead of its task's id. The
# bus mints every id an agent's concern gets, and none of this form.
_WITHDRAWAL_NOTICE = "withdrawn/"


def is_withdrawal_notice(concern_id: ConcernId) -> bool:
    """
    Whether a concern's id is one ``withdrawal_notice`` made.

    For ``is_closing_notice``'s reader. The sender of such a notice is an
    agent, the one that withdrew the task, so the sender alone does not say
    that its subject is pptmstr's sentence and not that agent's.
    """
    return concern_id.startswith(_WITHDRAWAL_NOTICE)


def withdrawal_notice_id(task_id: TaskId) -> ConcernId:
    """The id of the ``withdrawal_notice`` about ``task_id``."""
    return f"{_WITHDRAWAL_NOTICE}{task_id}"


def withdrawal_notice(
    task_id: TaskId,
    withdrawer: NodeId,
    holder: NodeId,
    reason: str,
    at: float,
    by_lead: bool = False,
    edited: bool = False,
) -> Concern:
    """
    What the holder of a task is sent when it is withdrawn under them: a
    concern from the agent that withdrew it about that task, whose body is the
    reason as the store holds it and nothing else.

    The withdrawer's, because it did it and is an agent the holder can answer.
    So the body is the reason alone, and what a withdrawal means for the holder
    -- its files released, its completion refused -- is the subject, which is
    pptmstr's to write and which ``is_withdrawal_notice`` lets a reader tell
    from the withdrawer's words. ``edited`` is the concern's own flag, set when
    the operator rewrote the reason, so the body is not shown as the
    withdrawer's.

    The id is the task's: a task is withdrawn once, so there is one notice per
    task and a replay cannot file a second.
    """
    return Concern(
        id=withdrawal_notice_id(task_id),
        sender=withdrawer,
        recipient=holder,
        subject=(
            f"{task_id}, which you held, was {withdrawal_label(by_lead)}: the files it "
            "named are released, so another agent may be writing them now, and your "
            "complete_task on it will be refused"
        ),
        body=reason,
        posted_at=at,
        task_id=task_id,
        edited=edited,
        channel=None,
    )


def closing_notice(task: Task, holder: NodeId, reason: str, at: float) -> Concern:
    """
    What the holder of a task is sent when the operator closes it under them: a
    concern from the operator (``operator_party``) about that task, whose body
    is the reason exactly as typed and nothing else.

    The reason alone, because a body is one author's text: what a close does,
    and what the holder should do about it, are the words of whichever surface
    hands this over (``bus`` for an agent's inbox), said outside the quotation.

    The id is the task's. A task is closed once and ids are the store's keys,
    so there is one notice per task and a replay of the close cannot file a
    second.
    """
    return Concern(
        id=f"{_CLOSING_NOTICE}{task.id}",
        sender=operator_party(task.declared_by[0] if task.declared_by else holder[0]),
        recipient=holder,
        subject=f"the operator closed {task.id}, which you held",
        body=reason,
        posted_at=at,
        task_id=task.id,
        channel=None,
    )


# Ahead of the address in the agent id of a party a log names by address alone.
# The ``/`` is the point: the CLI keeps a sub-agent's transcript in a file named
# for its agent id, so an id it hands out is one path component and this is not.
# That is read off the CLI's documentation and is not measured here.
_ADDRESS_ONLY = "restored/"


def restored_party(session_id: str, address: str) -> NodeId:
    """
    The node standing for a party a board log knows by address and not by id.

    Not an agent and never one: nothing spawns under it, so it has no record,
    holds whatever the log says it held, and reads no inbox. The store checks
    when it builds one that nothing in the snapshot already has the id;
    ``_ADDRESS_ONLY`` says why nothing later should.
    """
    return (session_id, f"{_ADDRESS_ONLY}{address}")


def is_address_only(node: NodeId) -> bool:
    """Whether ``node`` is a ``restored_party`` stand-in and not an agent's id."""
    return node[1] is not None and node[1].startswith(_ADDRESS_ONLY)


class Unplaced(enum.Enum):
    """
    Why something a board log holds is not in the store as the log has it.

    The first six are about one task, concern or decision, and everything else the log
    held was placed around it. The last three are a restore that placed nothing:
    the store already had a board for the session and it was not the log's.
    """

    # Another session's board already has a task, concern or decision under this
    # id. Ids are fleet-wide, and placing this one would have replaced theirs.
    OTHER_SESSION_HAS_ID = "another session already has this id"
    # The log says another session declared or sent it, so it is not this
    # session's to restore.
    NOT_THIS_SESSIONS = "the log attributes it to another session"
    # No step of this build's store leaves a task like this: finished with
    # nobody having held it, claimed by nobody or by another session's agent,
    # amended by an agent that may not amend it, carrying a holder or a result
    # in a state that has neither, or carrying a provenance with no channel. A
    # decision with an answer longer than one is taken, or delivered without
    # an answer or dismissal. A team concern carrying a peer-message field, and
    # a peer message to anything but the lead of another session by its id: a
    # recipient known only by an address would resolve inside the sender's own
    # session, and placing it there would hand a peer's message to the sender's
    # own lead.
    #
    # Damage, or a newer build: a decision of a standing this build does not
    # define is here too, and so is anything a later build's store produces
    # that this one's does not. The text says both, because an operator who
    # reads every case as damage would distrust a log that is only newer.
    INCOHERENT = (
        "no step of this build's store produces it: the log was damaged, or written "
        "by a newer build"
    )
    WOULD_CYCLE = "its dependencies would close a cycle"
    # It holds a NUL or a lone surrogate, which the board a log is written from
    # never does: the store writes both out. The log was edited, or written by
    # something that was not this store, and its text is not drawn from.
    UNDRAWABLE = "it holds a NUL or a lone surrogate, which no board pptmstr logs holds"
    # The board handed over names the id more than once; the first was taken.
    REPEATED = "named more than once"
    # The store holds it for this session and holds it differently.
    STORE_DIFFERS = "the store already holds it, differently"
    # The store holds it for this session and the log has never heard of it.
    STORE_ONLY = "the store holds it and the log does not"
    # Nothing wrong with it; the restore it was part of placed nothing.
    WITHHELD = "not placed: the store's board is not the log's"


@dataclass(frozen=True, slots=True)
class NotPlaced:
    """
    One task, concern or decision a restore left out, or found out of step, and
    why.
    """

    # "task", "concern" or "decision".
    what: str
    id: str
    why: Unplaced
    # For ``OTHER_SESSION_HAS_ID``, the session whose board has the id, when the
    # record under it names one; None for every other reason. Who holds an id
    # does not change while the record stands. Whether that session is one the
    # operator can see does, so it is asked when the report is read
    # (``Snapshot.off_fleet``) and is not kept here.
    holder: str | None = None


_REFUSED = frozenset({Unplaced.STORE_DIFFERS, Unplaced.STORE_ONLY, Unplaced.WITHHELD})


@dataclass(frozen=True, slots=True)
class Restore:
    """
    What became of one session's logged board when it was handed to the store.

    Kept on the snapshot (``Snapshot.restores``) and not returned as an effect:
    nobody is parked on it, three readers want it at different times -- the shell
    deciding whether to append behind the log, the pane, the digest -- and a
    party's name on the board is read from it for as long as the board is shown.

    **States what the store holds, never what one application did**, so the same
    board handed over twice leaves the same value: ``tasks``, ``concerns`` and
    ``decisions`` count what is in the store as the log has it, whether this
    application put it there or found it.

    **Ask** ``adoptable`` **before appending behind the log**, and ``short``
    before treating the board as the whole of what was logged.
    """

    session_id: str
    # The instant, on the store's clock, the log was read for the board the
    # store holds; every time that board carries is before it. None when nothing
    # from a log has entered the store for this session.
    at: float | None = None
    tasks: int = 0
    # The board's own concerns: its team's mail. Peer messages are never among
    # them: a conversation restores from its link's own log, not from a board's.
    concerns: int = 0
    unplaced: tuple[NotPlaced, ...] = ()
    decisions: int = 0
    # ``boardlog.Board.short`` as the board handed over answered it: the log
    # holds more than its tasks, concerns and decisions show. Carried as the answer and not
    # worked out again from the fields below, which are some of the reasons and
    # need not be all of them.
    log_short: bool = False
    # ``boardlog.Board.damage`` in words, and how many records the log holds as
    # stray, of a kind this build does not define, and contested, and how many
    # times its writer stopped recording.
    log_damage: str | None = None
    log_stray: int = 0
    log_unrecognised: int = 0
    log_contested: int = 0
    log_stopped: int = 0
    # Every sub-agent of this session the board handed over names, under the
    # address the log last had for it -- empty where it had none. Named by
    # anything on that board, a task, concern or decision this report lists as
    # unplaced included: the agent existed before the restart whether or not
    # what it touched could be placed. A restore that was refused whole adds
    # none. A node in here with no record in the snapshot is a party from before
    # the restart (``Snapshot.left_behind``).
    parties: Mapping[NodeId, str] = field(default_factory=_empty_map)

    @builtins.property
    def refused(self) -> bool:
        """
        Whether the last board handed over was applied not at all, because the
        store's board for the session was not the log's.
        """
        return any(left.why in _REFUSED for left in self.unplaced)

    @builtins.property
    def short(self) -> bool:
        """
        Whether the log says anything the store's board for this session does
        not: something unplaced here, or something the log could not give.
        """
        return bool(self.unplaced) or self.log_short

    @builtins.property
    def adoptable(self) -> bool:
        """
        Whether a record appended behind this log would come from a reducer that
        holds everything the log says: a board from it is in the store, nothing
        was left out, and the log gave all it had.

        The strict reading, on purpose. A log that is short stays short, so a
        session whose log has one stray record is never appended to again by a
        process that restored it. The other reading appends records the next
        restore will mark contested or never reach, behind a board the operator
        was shown as whole. Loosening it is dropping ``log_short`` from this
        line.
        """
        return self.at is not None and not self.short


@dataclass(frozen=True, slots=True)
class Snapshot:
    """
    The whole world at one instant. The UI builds a frame from exactly one of these
    (I2), taken once at frame start (§4.1).

    ``order`` and ``any_active`` are computed at construction, not derived on read.
    ``any_active`` in particular is read every frame to drive idling, so it must not
    be a scan over the node table.
    """

    seq: int
    nodes: Mapping[NodeId, AgentRecord]
    # Tree pre-order: each parent immediately followed by its descendants. The UI
    # renders this list directly and indents by record.depth, so it never walks the
    # tree itself.
    #
    # Roots that ran in this process come first, in the order they were launched;
    # recalled roots (``AgentRecord.recalled``) follow, in the order they were
    # recalled. A fleet recalled at startup would otherwise sit above everything
    # launched after it for the life of the process.
    order: tuple[NodeId, ...]
    # Everything waiting on the operator, across every agent, oldest first.
    #
    # One projection over every obligation kind, not one list per kind that agree by
    # convention. This replaced a queue of approvals alone, which is why the status
    # bar could read "nothing awaiting review" while a session sat on an unanswered
    # question and another had crashed -- two of the three things the operator owed
    # attention to were modelled by a different mechanism and counted by nothing.
    #
    # Everything that counts or badges an obligation reads this. Nothing re-derives
    # from `pending`: that habit is what produced the original defect, and it
    # reproduced itself once already inside the mock built to fix it.
    needs_you: tuple[Obligation, ...]
    any_active: bool

    # The two cross-agent projections (§2.7). Top-level rather than hung off
    # AgentRecord: a concern has two nodes and a task has none until it is claimed,
    # so either would have to be stored twice and kept in agreement.
    #
    # default_factory, not a bare MappingProxyType({}): dataclasses reject an
    # unhashable default outright, and the shared instance a naive default would
    # give every Snapshot is the thing that rule exists to prevent.
    concerns: Mapping[ConcernId, Concern] = field(default_factory=_empty_map)
    tasks: Mapping[TaskId, Task] = field(default_factory=_empty_map)
    # Approved writes by a node holding more than one claimed task, which are
    # therefore attributed to none.
    #
    # A count and not a list, because the interesting quantity is how often the
    # attribution is impossible rather than which write it was. Nothing in the
    # snapshot says which of a node's open tasks a given write was for, and guessing
    # -- by declaration order, or by a claim timestamp added for the purpose --
    # would put a made-up number into the one series this instrument produces.
    #
    # Non-zero is a reading about the *board*, not about the writer: "one task at a
    # time" is prose in ``templates.py`` that ``_pick_claim`` does not enforce, and
    # this is what makes a breach of it visible instead of silent.
    unattributed_writes: int = 0
    # What became of each session's logged board, by session id: one entry per
    # session a ``BoardRestored`` was applied for, refused ones included.
    #
    # Stored because nothing implies it. A restored task is an ordinary task, so
    # afterwards the tasks and concerns say nothing of having come from a log,
    # of what the log held that is not among them, or of which of the nodes they
    # name were agents of an earlier process.
    restores: Mapping[str, Restore] = field(default_factory=_empty_map)
    # Every decision an agent has raised in this process, ended ones included: an
    # answer has to stay where its asker can read it again.
    decisions: Mapping[DecisionId, Decision] = field(default_factory=_empty_map)
    # Every break-glass command asked in this process or restored from a
    # session's files, ended ones included: what ran changed the operator's
    # machine, and its asker reads the result back later.
    commands: Mapping[CommandId, Command] = field(default_factory=_empty_map)
    # When each open command was asked, on the clock every obligation's
    # ``since`` is read from: the reducer's ``now`` at the step that filed it.
    #
    # Stored because nothing implies it. ``Command.asked_at`` is a wall-clock
    # time -- it is written to the command's files and read back by another
    # process -- and the queue sorts and ages its rows on a monotonic one. The
    # two have different origins, so a wall reading among the others would sort
    # last and show as the newest row in the queue.
    #
    # Only open commands have an entry: an ended one owes no row, and a
    # restored one is never open.
    command_since: Mapping[CommandId, float] = field(default_factory=_empty_map)
    # Every link between leads the operator has made, closed ones included, by
    # id: from the channel logs read at startup and from this process's acts.
    channels: Mapping[ChannelId, Channel] = field(default_factory=_empty_map)
    # When each link entered this store, on the reducer's clock: the ``now`` of
    # the step that linked it or restored it. Stored for ``command_since``'s
    # reason -- ``Channel.created_at`` is a wall-clock time -- and read against
    # the gate's monotonic stamp of when a call was made (``linked_after``).
    # ``now`` is the frame's instant and not the step's: a batch shares one
    # reading by design (``Store.apply_all``). The shell takes it straight
    # before the apply (``app.begin_frame``), so the instant is early only by
    # the batch's own run, and ``linked_after`` counts a tie as after.
    # A link New Task asked for is dated earlier, from its session's announce
    # (``ChannelLinked.in_force_from``), on the same monotonic clock.
    channel_since: Mapping[ChannelId, float] = field(default_factory=_empty_map)
    # What waking has done on each link that has woken anybody, by link id
    # (``PeerWakes``). A link with no entry has ordered no wake this run.
    peer_wakes: Mapping[ChannelId, PeerWakes] = field(default_factory=_empty_map)
    # The latest pause set on each link that has had one, lifted or not, by link
    # id (``Pause``): from the links' pause logs and this process's acts. Keyed by
    # link and never by session, since a pause is a link's (R7 of
    # planning/2026-11-20-a-lead-reads-what-is-pending.md). Whether one is in
    # force is ``pause_on``'s, derived and not stored.
    pauses: Mapping[ChannelId, Pause] = field(default_factory=_empty_map)
    # The members of each link still to be told that its pause was lifted (R11):
    # both members at the lift, each let go of by its own lead's
    # ``read_peer_messages``, and the link's entry dropped when a pause is set
    # on it again. This run's alone: a lift restored from the log is not told
    # again at every start, which is what keeps it told once
    # (``lifts_untold_to``).
    lift_untold: Mapping[ChannelId, frozenset[str]] = field(default_factory=_empty_map)
    # Each link's published contracts, by link id and then by name, each as its
    # journal on disk folds (``channels.contracts.fold``): read by the shell at
    # startup and after every contract tool's write, and handed over whole
    # (``intents.ContractsRead``), so the store keeps no second fold that could
    # disagree with the disk. What each member has yet to read, and what was
    # forwarded and has moved on, are derived from it (``contract_standing``,
    # ``forwarded_behind``) and never stored.
    contracts: LinkContracts = field(default_factory=_empty_map)
    # The questions between leads the shell has said are past their age
    # (``intents.PeerQuestionAged``) and that are still unanswered: one
    # ``PeerQuestionUnanswered`` row each. Stored because the age is the
    # shell's to measure, and only this run's: after a restart the shell
    # measures again from the restored ``delivered_at``.
    questions_aged: frozenset[ConcernId] = frozenset()
    # The held peer mail the operator dismissed the row for
    # (``intents.HeldMailDismissed``) that is still held. This run's alone.
    held_dismissed: frozenset[ConcernId] = frozenset()
    # The question rows the operator dismissed (``intents.PeerQuestionDismissed``)
    # that would still be raised, each with the row's ``running``: the row
    # raised for the lead's session being down and the one raised for the age
    # are dismissed apart. This run's alone.
    questions_dismissed: frozenset[tuple[ConcernId, bool]] = frozenset()
    # The calls whose wait at the gate ended with nobody answering
    # (``AbandonedCall``), oldest first, until the operator acknowledges each.
    # Stored because nothing implies it: the gate's row is gone once the park
    # ends. Kept in each session's file and recalled with its card
    # (``intents.SessionRecalled.abandoned``).
    abandoned: tuple[AbandonedCall, ...] = ()
    # What became of the last wake the shell let go of on a link, whatever it
    # was for, per link, live or closed, and member session (``WakeSpent``),
    # until the next one replaces it. Beside
    # ``peer_wakes`` and not in it: that is what waking still owes, and this is
    # a record of what was done, read by ``read_links`` and ``read_pending``.
    # Written by ``store.waking`` alone. This run's alone, as ``pending`` is.
    wakes_spent: Mapping[tuple[ChannelId, str], WakeSpent] = field(default_factory=_empty_map)
    # Each stop a lead was told of whose session has settled again since
    # (``PeerStop.running_since``), by link, with who is still to be told it
    # runs again: let go of for a lead by its next ``read_peer_messages``,
    # which carries it apart from the stops (``effects.PeerInboxDelivered.again``).
    # Kept apart from ``PeerWakes.stopped`` so that it orders no wake, is not
    # owed in ``app._still_to_read`` and is never written to the told log. This
    # run's alone: after a restart the session is not running until resumed.
    again: tuple[tuple[ChannelId, PeerStop], ...] = ()

    def active_at(self, session_id: str) -> float | None:
        """
        When any agent of ``session_id`` last reported activity of its own
        (``AgentRecord.active_at``), or None when none has in this process.
        """
        return max(
            (
                r.active_at
                for nid, r in self.nodes.items()
                if nid[0] == session_id and r.active_at is not None
            ),
            default=None,
        )

    def wake_spent(self, link_id: ChannelId, session_id: str) -> WakeSpent | None:
        """What became of the last peer wake let go of for ``session_id`` on the link."""
        return self.wakes_spent.get((link_id, session_id))

    def again_untold_to(self, session_id: str) -> tuple[tuple[ChannelId, PeerStop], ...]:
        """Each peer ``session_id``'s lead is still to be told is running again."""
        return tuple((lid, stop) for lid, stop in self.again if session_id in stop.untold)

    def abandoned_by(self, session_id: str) -> tuple[AbandonedCall, ...]:
        """
        The abandoned calls of ``session_id``'s agents still unacknowledged,
        oldest first.
        """
        return tuple(c for c in self.abandoned if c.node[0] == session_id)

    def unhealthy_calls(self, session_id: str) -> tuple[AbandonedCall, ...]:
        """
        Those of ``abandoned_by`` that read as ``session_id`` being unhealthy
        (``AbandonedCall.marks_unhealthy``). A session with any is unhealthy,
        which is said from this and stored nowhere.
        """
        return tuple(c for c in self.abandoned_by(session_id) if c.marks_unhealthy)

    @staticmethod
    def empty() -> Snapshot:
        return Snapshot(
            seq=0,
            nodes=MappingProxyType({}),
            order=(),
            needs_you=(),
            any_active=False,
            concerns=MappingProxyType({}),
            tasks=MappingProxyType({}),
        )

    def pause_on(self, link: ChannelId) -> Pause | None:
        """
        The pause in force on ``link``, or None: one is held for it, nobody has
        lifted it, and the link is held and live. A pause on a link that closes
        ends with it (R12), so a closed link's last pause is still in
        ``pauses`` and is in force nowhere.
        """
        pause = self.pauses.get(link)
        channel = self.channels.get(link)
        if pause is None or pause.lifted is not None or channel is None or not channel.live:
            return None
        return pause

    def lifts_untold_to(self, session_id: str) -> tuple[tuple[ChannelId, Pause], ...]:
        """
        Each lifted pause ``session_id``'s lead is still to be told of
        (``lift_untold``), by link id, on a link that is held and live and
        whose latest pause is still the lifted one; ordered by link id. A link
        closed since, or paused again, has nothing to tell.
        """
        told: list[tuple[ChannelId, Pause]] = []
        for lid in sorted(self.lift_untold):
            pause = self.pauses.get(lid)
            channel = self.channels.get(lid)
            if (
                session_id in self.lift_untold[lid]
                and pause is not None
                and pause.lifted is not None
                and channel is not None
                and channel.live
            ):
                told.append((lid, pause))
        return tuple(told)

    def inbox_of(self, node: NodeId) -> tuple[Concern, ...]:
        """
        Everything inside its team posted to ``node`` and not yet delivered or
        withdrawn, oldest first -- the order a recipient should work them in.

        A peer message is not here: it is ``peer_inbox_of``'s, and the two
        split the waiting mail on ``Concern.is_peer`` with nothing in both.
        """
        return tuple(c for c in self._waiting_for(node) if not c.is_peer)

    def peer_inbox_of(self, node: NodeId, link: Channel | EveryChannel) -> tuple[Concern, ...]:
        """
        Every peer message posted to ``node`` and not yet delivered or withdrawn,
        oldest first: on every link for ``EVERY_CHANNEL``, and only those sent
        over ``link`` otherwise -- by its id, so a message an earlier, closed
        link under the same name holds is not counted against this one.

        Whether a link would hand one over now is not asked here
        (``peer_deliverable``): a message held by a closed link is still
        waiting.
        """
        return tuple(
            c
            for c in self._waiting_for(node)
            if c.is_peer and (link is EVERY_CHANNEL or c.link == link.id)
        )

    def peer_inbox_named(self, node: NodeId, name: str | EveryChannel) -> tuple[Concern, ...]:
        """
        ``peer_inbox_of`` for what a lead asks to read: the waiting peer mail
        on any link of the name ``name`` -- the name is what the lead knows a
        link by -- or on every link. Which of it a read hands over is
        ``peer_deliverable``'s.
        """
        return tuple(
            c
            for c in self.peer_inbox_of(node, EVERY_CHANNEL)
            if name is EVERY_CHANNEL or c.channel == name
        )

    def peer_deliverable(self, concern: Concern) -> bool:
        """
        Whether ``concern``'s own link would hand it over now: it is addressed
        to a lead, and the link it was sent over (``Concern.link``) is live and
        joins both the sender's session and the recipient's. Only a lead reads
        peer mail, so one addressed to a sub-agent is handed to nobody.

        Asked at the read and not only at the send, because the operator may
        close the link between the two. A link this run does not hold live --
        closed, or not restored at this start -- hands over nothing in this run,
        and a link made again under the same name is a different link. Whether a
        later run hands the message over is that run's link's to say. The
        message's channel must be its link's name, as ``send_to_peer`` filed it:
        a record that says otherwise is handed to nobody.
        """
        if concern.link is None or concern.recipient[1] is not None:
            return False
        link = self.channels.get(concern.link)
        return (
            link is not None
            and link.name == concern.channel
            and link.joins(concern.sender[0], concern.recipient[0])
        )

    def peer_unread(self, session_id: str, link: Channel) -> tuple[Concern, ...]:
        """
        What a read by ``session_id``'s lead would hand over on ``link`` now:
        its waiting peer mail sent over that link, which the link would deliver
        (``peer_deliverable``). Quiet messages included: they are read with
        the rest, and only do not wake.
        """
        return tuple(
            c for c in self.peer_inbox_of((session_id, None), link) if self.peer_deliverable(c)
        )

    def peer_untold(self, session_id: str, link: Channel) -> tuple[DecisionId, ...]:
        """
        The decisions raised on ``link`` that ``session_id``'s lead is still to
        be sent a wake naming (``PeerWakes.untold``), oldest first.
        """
        owed = self.peer_wakes.get(link.id)
        return () if owed is None else owed.untold_to(session_id)

    def owed_answers(self, session_id: str, link: Channel | EveryChannel) -> tuple[Concern, ...]:
        """
        The questions ``session_id``'s lead was handed over ``link`` -- by its
        id, or over every link -- and owes an answer to now
        (``awaiting_answer``), oldest handed over first. What a read lists
        again after its unread mail, and what a settle wakes the lead for.
        """
        lead: NodeId = (session_id, None)
        return tuple(
            c
            for c in self.awaiting_answer()
            if c.recipient == lead and (link is EVERY_CHANNEL or c.link == link.id)
        )

    def peer_owing(self, session_id: str, link: Channel) -> tuple[ConcernId, ...]:
        """
        The questions on ``link`` that ``session_id``'s wake there names as
        owed (``PeerWakes.owing``): those it owes an answer to, when its wake
        on the link was ordered at its settle and is not yet sent, and none
        otherwise.
        """
        owed = self.peer_wakes.get(link.id)
        if owed is None or session_id not in owed.owing:
            return ()
        return tuple(c.id for c in self.owed_answers(session_id, link))

    def withdrawn_untold(
        self, session_id: str, links: Collection[ChannelId]
    ) -> tuple[Concern, ...]:
        """
        The peer messages ``session_id``'s lead was handed and their sender
        then withdrew, that no read has listed to it as withdrawn yet, over one
        of ``links`` that is live: the links a read covers
        (``store.peers._read_covers``), by id and not by name. Oldest handed over
        first.

        Only a live link's: a retraction is restored as untold in every run
        (``withdrawal_told`` is not logged), so one asked of every link a name
        ever had would be listed again in each run for as long as the log
        holds it. A link closed before the lead's next read takes its untold
        withdrawals with it; nothing is owed over it either.
        """
        lead: NodeId = (session_id, None)
        return tuple(
            sorted(
                (
                    c
                    for c in self.concerns.values()
                    if c.is_peer
                    and c.recipient == lead
                    and c.state is ConcernState.WITHDRAWN
                    and c.delivered_at is not None
                    and not c.withdrawal_told
                    and c.link is not None
                    and c.link in links
                    and (on := self.channels.get(c.link)) is not None
                    and on.live
                ),
                key=lambda c: (c.delivered_at or 0.0, c.id),
            )
        )

    def cited_question(self, answer: Concern) -> CitedQuestion | None:
        """
        Where the message ``answer`` cites stands (``CitedQuestion``), or None
        when ``answer`` cites none. Asked of the world after ``answer`` is
        withdrawn, so it no longer counts as answering anything; first match
        wins, in ``CitedQuestion``'s order.
        """
        if answer.re is None:
            return None
        cited = self.concerns.get(answer.re)
        if cited is None:
            return CitedQuestion.NOT_HELD
        if cited.state is ConcernState.WITHDRAWN:
            return CitedQuestion.WITHDRAWN
        if not cited.needs_answer:
            return CitedQuestion.ASKED_NONE
        if cited.link is None or (on := self.channels.get(cited.link)) is None or not on.live:
            return CitedQuestion.LINK_NOT_LIVE
        if self.is_answered(cited):
            return CitedQuestion.STILL_ANSWERED
        if cited.state is ConcernState.POSTED:
            return CitedQuestion.UNREAD
        return CitedQuestion.OWED_AGAIN

    def is_answered(self, concern: Concern) -> bool:
        """
        Whether a message from ``concern``'s recipient's session answers it:
        one whose ``re`` is it and that is not withdrawn (``_answered``).
        """
        return (concern.id, concern.recipient[0]) in self._answered()

    def _answered(self) -> frozenset[tuple[ConcernId, str]]:
        """
        Each question some message answers, with the session that answered
        it: a message whose ``re`` is the question and that is not withdrawn.
        A question is answered when the pair names its recipient's session.
        """
        return frozenset(
            (c.re, c.sender[0])
            for c in self.concerns.values()
            if c.re is not None and c.state is not ConcernState.WITHDRAWN
        )

    def superseded(self) -> Mapping[ConcernId, Concern]:
        """
        Each peer message a later one supersedes, with the message that does
        (planning/2026-11-20-a-message-says-what-it-supersedes.md, R3). Derived,
        as ``_answered`` is, and never stored.

        A message supersedes the one its ``supersedes`` names when it is not
        withdrawn, **or was withdrawn after its recipient was handed it**: the
        reader saw the correction, and withdrawing it does not revive what it
        replaced. One withdrawn before it was handed over never arrived, and the
        old message stands as though no correction was sent. Only a message on
        the same link from the same session counts: one that names another's,
        or another link's, supersedes nothing (``peer_send_refusal`` refuses it,
        and a log could still hold one).
        """
        out: dict[ConcernId, Concern] = {}
        for later in sorted(self.concerns.values(), key=lambda c: (c.posted_at, c.id)):
            if later.supersedes is None or not later.is_peer:
                continue
            if later.state is ConcernState.WITHDRAWN and later.delivered_at is None:
                continue
            old = self.concerns.get(later.supersedes)
            if old is None or old.link != later.link or old.sender[0] != later.sender[0]:
                continue
            out[old.id] = later
        return out

    def left_on(self, link_id: ChannelId, session_id: str) -> LeftOn | None:
        """
        What the link ``link_id`` holds for ``session_id``'s lead and for the
        lead at its other end that nothing will hand over or answer: messages
        each has not read, and questions each read and has not answered, by
        id, oldest first. None for a link the store does not hold or the
        session is not on, and for one with nothing left on it.

        Asked of a closed link (``PeerWakes.closed_untold``): a closed link
        carries no answer and hands nothing over, so what it held at its
        close is what it holds after.
        """
        link = self.channels.get(link_id)
        if link is None or session_id not in link.members:
            return None
        peers = sorted(link.members - {session_id})
        peer = peers[0] if peers else session_id
        answered = self._answered()
        superseded = self.superseded()
        on = sorted(
            (c for c in self.concerns.values() if c.link == link_id),
            key=lambda c: (c.posted_at, c.id),
        )

        def unread(to: str) -> tuple[ConcernId, ...]:
            return tuple(
                c.id for c in on if c.state is ConcernState.POSTED and c.recipient == (to, None)
            )

        def owed(by: str) -> tuple[ConcernId, ...]:
            return tuple(
                c.id
                for c in on
                if c.needs_answer
                and c.state is ConcernState.DELIVERED
                and c.recipient[0] == by
                and (c.id, by) not in answered
                and c.id not in superseded
            )

        left = LeftOn(
            link=link_id,
            name=link.name,
            peer=peer,
            unread_by_you=unread(session_id),
            unread_by_peer=unread(peer),
            you_owe=owed(session_id),
            owed_you=owed(peer),
        )
        return left if left.any else None

    def closed_left(self, link_id: ChannelId, session_id: str) -> LeftOn | None:
        """
        What the closed link ``link_id`` is told to ``session_id``'s lead as
        having left (``PeerWakes.closed_untold``): ``left_on``, marked swept
        where a relink's sweep closed it; or, where the sweep could not read
        its conversation, no count at all and marked unknown, whatever the
        store holds of it, since what it holds may be short. None as for
        ``left_on``, and for an unknown link the session is not on.
        """
        wakes = self.peer_wakes.get(link_id, PeerWakes())
        link = self.channels.get(link_id)
        if link is None or session_id not in link.members:
            return None
        if wakes.closed_unknown:
            peers = sorted(link.members - {session_id})
            return LeftOn(
                link=link_id,
                name=link.name,
                peer=peers[0] if peers else session_id,
                swept=wakes.closed_swept,
                unknown=True,
            )
        left = self.left_on(link_id, session_id)
        if left is None or not wakes.closed_swept:
            return left
        return dataclasses.replace(left, swept=True)

    def closed_untold_to(self, session_id: str) -> tuple[ChannelId, ...]:
        """The closed links ``session_id``'s lead is still to be told of, by id."""
        return tuple(
            sorted(lid for lid, w in self.peer_wakes.items() if session_id in w.closed_untold)
        )

    def stops_untold_to(self, session_id: str) -> tuple[tuple[ChannelId, PeerStop], ...]:
        """
        Every stop of a peer on a link ``session_id``'s lead is still to be told
        of (``PeerWakes.stopped``), by link id, then by the stopped session.
        """
        return tuple(
            (lid, stop)
            for lid in sorted(self.peer_wakes)
            for stop in self.peer_wakes[lid].stops_untold_to(session_id)
        )

    def awaiting_answer(self) -> tuple[Concern, ...]:
        """
        Every question between leads that is owed an answer now (Decided 11),
        oldest handed over first: a ``needs_answer`` peer message its lead has
        been handed (``delivered_at``), over a link that is still live, that no
        message from the recipient's session answers -- one whose ``re`` is it
        and that is not withdrawn.

        A reply waiting for the operator's approval is not in the store, so
        the question is owed until it is approved. Nor is a reply in the log
        of a session not resumed in this run: after a restart that resumed only
        the asker, a question answered in an earlier run reads as unanswered.
        """
        # Read on every step of the reducer (``store.waking._owing_peer_mail``), so each
        # test is ordered to turn team mail away first: only a peer message
        # carries ``re`` or ``needs_answer`` (``Concern.__post_init__``).
        answered = self._answered()
        superseded = self.superseded()
        return tuple(
            sorted(
                (
                    c
                    for c in self.concerns.values()
                    if c.needs_answer
                    and c.state is ConcernState.DELIVERED
                    and c.delivered_at is not None
                    and c.link is not None
                    and (on := self.channels.get(c.link)) is not None
                    and on.live
                    and (c.id, c.recipient[0]) not in answered
                    and c.id not in superseded
                ),
                key=lambda c: (c.delivered_at or 0.0, c.id),
            )
        )

    def questions_unread(self) -> tuple[Concern, ...]:
        """
        Every question between leads its lead has not been handed yet, oldest
        sent first: a ``needs_answer`` peer message still waiting (POSTED)
        that its own link would hand over now (``peer_deliverable``). Mail a
        link will not hand over is ``peer_held``'s, not this.

        Not owed an answer in ``awaiting_answer``'s sense, since the age runs
        from delivery (Decided 6); asked for the question whose recipient's
        session is not running, which can neither read nor answer it
        (Decided 4, ``store.waking._owing_peer_mail``).

        A question already answered, by ``awaiting_answer``'s rule, is not
        here though it is unread: a reply may cite a message its sender was
        never handed (``peer_send_refusal`` asks only that the store holds it
        and that it came over the same link). Nor is one a later message
        supersedes (``superseded``): it is no longer asked.
        """
        answered = self._answered()
        superseded = self.superseded()
        return tuple(
            sorted(
                (
                    c
                    for c in self.concerns.values()
                    if c.needs_answer
                    and c.state is ConcernState.POSTED
                    and self.peer_deliverable(c)
                    and (c.id, c.recipient[0]) not in answered
                    and c.id not in superseded
                ),
                key=lambda c: (c.posted_at, c.id),
            )
        )

    def peer_held(self) -> tuple[Concern, ...]:
        """
        Every peer message waiting for a lead that its own link will not hand
        over in this run (``peer_deliverable``), oldest first: the link is
        closed, restored as not live, or not in the store. The mail
        ``read_peer_messages`` reports as held.
        """
        return tuple(
            sorted(
                (
                    c
                    for c in self.concerns.values()
                    if c.state is ConcernState.POSTED
                    and c.channel is not None
                    and c.recipient[1] is None
                    and not self.peer_deliverable(c)
                ),
                key=lambda c: (c.posted_at, c.id),
            )
        )

    def wakeable(self, session_id: str) -> bool:
        """
        Whether ``session_id`` has a run a wake can reach: a root in the store,
        not a card recalled from its file, not ended, cancelled or failed. A
        session off the fleet has a root in a final state (``detach_refusal``),
        so the state answers for it. The test the store orders wakes under
        (``store.waking._wakeable``) and the shell sends them under (``app._sendable``).
        """
        root = self.nodes.get((session_id, None))
        return (
            root is not None
            and root.recalled is None
            and root.state not in (AgentState.DONE, AgentState.CANCELLED, AgentState.FAILED)
        )

    def restarting(self, session_id: str) -> bool:
        """
        Whether ``session_id`` is between a run handed over to a successor
        (``AgentRecord.handed_over``) and that successor's start: its root's
        last end was a hand-over and nothing has made it wakeable since. Read
        off the root, so it holds for every link the session is on, one made
        during the hand-over included.
        """
        root = self.nodes.get((session_id, None))
        return root is not None and root.handed_over and not self.wakeable(session_id)

    def parked_link(self, pending: PendingApproval) -> ChannelId | None:
        """
        The link a parked call would act on across, or None for a call that
        acts on none: a send, a channel decision, a contract published or
        forwarded onto it, or a pause (``gate.tools.peer_channel``) on the live
        link of that name that the caller's session is a member
        of, or a withdrawal (``WITHDRAW_PEER_TOOL``) of a peer message the
        caller sent, on that message's link while it is live and the caller's
        session is on it -- the withdrawal the store would apply
        (``store.mail._message_withdrawal_refusal``). The id is read as the handler
        reads it, stripped.

        A withdrawal of a message the caller did not send acts on no link, so
        an agent cannot put a row on a link it is not on by naming another
        lead's message.
        """
        if pending.tool_name == WITHDRAW_PEER_TOOL:
            named = str(pending.raw_args.get("message_id") or "").strip()
            withdrawn = self.concerns.get(named)
            if withdrawn is None or withdrawn.sender != pending.node or withdrawn.link is None:
                return None
            on = self.channels.get(withdrawn.link)
            return on.id if on is not None and on.joins(pending.node[0]) else None
        name = peer_channel(pending.tool_name, pending.raw_args)
        if name is None:
            return None
        link = self.live_channel(name)
        return link.id if link is not None and pending.node[0] in link.members else None

    def peer_index(self) -> PeerIndex:
        """
        ``PeerIndex`` for this snapshot: one pass over the concerns, plus the
        parked calls, decisions, held wakes and NEEDS YOU's held-mail rows,
        each bucketed by link under the rules ``whose_move``'s docstring
        states and the readings it names apply (``awaiting_answer``,
        ``peer_unread``, ``parked_link``).
        """
        parked: dict[ChannelId, list[PendingApproval]] = {}
        for rec in self.nodes.values():
            for p in rec.pending:
                on = self.parked_link(p)
                if on is not None:
                    parked.setdefault(on, []).append(p)
        operator: dict[ChannelId, float] = {}

        def operators(on: ChannelId | None, at: float) -> None:
            if on is not None and at < operator.get(on, math.inf):
                operator[on] = at

        for on, calls in parked.items():
            for p in calls:
                operators(on, p.requested_at)
        for d in self.decisions.values():
            if d.is_open:
                operators(d.link, d.raised_at)
        for on, wakes in self.peer_wakes.items():
            for _, at in wakes.held:
                operators(on, at)
        for o in self.needs_you:
            if isinstance(o, PeerMailHeld | CheckInDue):
                operators(o.link, o.since)

        answered: set[tuple[ConcernId, str]] = set()
        # A question handed over on a live link, kept until ``answered`` is whole.
        handed: list[Concern] = []
        # The waiting mail, by all that ``peer_deliverable`` and
        # ``peer_inbox_of`` read of a message -- link, name, sender, recipient
        # -- each with one message of that shape, how many wait, and when the
        # oldest that asks anything (not quiet alone) was sent. Most of a
        # table shares a few shapes, so deliverability is asked once a shape.
        posted: dict[tuple[ChannelId, str | None, NodeId, NodeId], _Waiting] = {}
        for c in self.concerns.values():
            state = c.state
            if c.re is not None and state is not ConcernState.WITHDRAWN:
                answered.add((c.re, c.sender[0]))
            if c.link is None:
                continue
            if state is ConcernState.POSTED:
                shape = (c.link, c.channel, c.sender, c.recipient)
                got = posted.get(shape)
                if got is None:
                    got = posted[shape] = _Waiting(c)
                got.count += 1
                if (c.needs_answer or not c.quiet) and c.posted_at < got.oldest:
                    got.oldest = c.posted_at
            elif (
                state is ConcernState.DELIVERED
                and c.needs_answer
                and c.delivered_at is not None
                and c.recipient[1] is None
                and (through := self.channels.get(c.link)) is not None
                and through.live
            ):
                handed.append(c)
        member: dict[tuple[ChannelId, str], float] = {}

        def owes(key: tuple[ChannelId, str], at: float) -> None:
            if at < member.get(key, math.inf):
                member[key] = at

        waiting: dict[tuple[NodeId, ChannelId], int] = {}
        for (link_id, name, _, recipient), got in posted.items():
            if name is None:
                continue
            waiting[(recipient, link_id)] = waiting.get((recipient, link_id), 0) + got.count
            if got.oldest < math.inf and self.peer_deliverable(got.shown):
                owes((link_id, recipient[0]), got.oldest)
        for c in handed:
            if (c.id, c.recipient[0]) not in answered:
                assert c.link is not None and c.delivered_at is not None
                owes((c.link, c.recipient[0]), c.delivered_at)
        return PeerIndex(
            parked=MappingProxyType({on: tuple(calls) for on, calls in parked.items()}),
            operator=MappingProxyType(operator),
            member=MappingProxyType(member),
            waiting=MappingProxyType(waiting),
        )

    def whose_move(self, link: Channel, index: PeerIndex | None = None) -> WhoseMove:
        """
        Whose move it is on ``link`` now (``WhoseMove``), first match wins:

        1. **The operator's**, when anything on the link is parked on the
           operator: a call parked for approval that acts across it
           (``parked_link``: a send, a withdrawal, a channel decision, a
           contract published or forwarded onto it, or a pause), an
           open decision raised on it, a member's wake held by the chain
           (``PeerWakes.held``), or held mail the link does not hand over that
           NEEDS YOU raises a row for (a ``PeerMailHeld`` in ``needs_you``, so
           the mark and the row are one reading: a row dismissed for this run
           is not counted), or a pause whose check-in passed with nobody but
           the operator to tell (a ``CheckInDue`` row, from when the store was
           told it passed). First because nothing a lead does moves any of
           these, and a lead that is owed something behind one of them is
           waiting on the operator too.
        2. **Unreachable**, when a member session's lead has to act (as in 3)
           and that session is not running (``wakeable``). Ahead of a running
           member, because only the operator can move it (by resuming the
           session), and a running lead moves on its own.
        3. **A member's**, when a member session's lead owes an answer to a
           question it was handed over the link (``owed_answers``), or has
           mail on it that is not quiet and that a read would hand over
           (``peer_unread``). A message marked both quiet and needs-answer,
           which the bus refuses to send and only a foreign log can carry,
           counts as a question here, as it does for NEEDS YOU's rows
           (``questions_unread``).
        4. **Paused**, when nothing above holds and a pause is in force on
           the link (``pause_on``): the pause's owner is the one to say when
           it resumes, and the tier carries the pause. Below every tier that
           is owed something, so unread mail on a paused link is still the
           reader's move (R9 of planning/2026-11-20-a-lead-reads-what-is-pending.md).
        5. **Idle** otherwise. Quiet mail alone is idle: it asks nothing.

        Within one tier the oldest instant wins, then the lower session id.
        ``since`` is that oldest instant: when the call was parked, the
        decision raised or the wake held; when the question was handed over or
        the mail sent. A question's state is read, never its times alone: a
        message withdrawn after it was read has ``delivered_at`` set and is
        neither owed nor unread.

        Read from ``index`` (``peer_index``), which must be this snapshot's;
        built here when none is given. A frame that asks about many links
        builds it once and passes it to each.
        """
        peers = self.peer_index() if index is None else index
        operator = peers.operator.get(link.id)
        if operator is not None:
            return WhoseMove(MoveOwner.OPERATOR, since=operator)
        owed: list[tuple[bool, float, str]] = []
        for member in sorted(link.members):
            since = peers.member.get((link.id, member))
            if since is not None:
                owed.append((self.wakeable(member), since, member))
        if not owed:
            pause = self.pause_on(link.id)
            if pause is not None:
                return WhoseMove(MoveOwner.PAUSED, pause=pause)
            return WhoseMove(MoveOwner.IDLE)
        running, since, member = min(owed)
        return WhoseMove(MoveOwner.MEMBER if running else MoveOwner.UNREACHABLE, member, since)

    def parked_on(
        self, link: Channel, index: PeerIndex | None = None
    ) -> tuple[PendingApproval, ...]:
        """
        Every call parked for the operator's approval that acts across
        ``link`` (``parked_link``), in the order the store holds them. The one
        reading ``whose_move`` and ``thread`` both take (``PeerIndex.parked``),
        so the header and the rows cannot disagree about what is parked.
        ``index`` is as ``whose_move`` takes it.
        """
        peers = self.peer_index() if index is None else index
        return peers.parked.get(link.id, ())

    def thread(self, link: Channel, index: PeerIndex | None = None) -> LinkThread:
        """
        Every message sent over ``link`` -- by its id, so an earlier link of
        the same name keeps its own -- from both sides, every decision raised
        on it, every call parked on the operator that acts across it
        (``parked_on``) and every member's wake its chain held, in store
        order: by the store's clock (a message's ``posted_at``, a decision's
        ``raised_at``, a call's ``requested_at``, a held wake's instant), at
        one instant a message, then a decision, then a parked call, then a
        held wake, then the order the store filed them in. The store's clock
        and not the order of its table, because a restore files each side's
        log whole: the table holds one lead's messages and then the other's.

        **A known limit: the thread follows the clock, not the logs.** A
        restored row's time is rebuilt by ``Clock.monotonic_at``, so a wall
        clock stepped between two writes can put restored rows out of the
        order their logs hold them in.

        Everything ``whose_move`` counts as the operator's move is a row here:
        a parked call, an open decision, a held wake, and held mail -- a
        message marked ``POSTED`` that carries ``held``.

        Each message is marked as ``ThreadMark`` says. Nothing here reads a
        message as handed over or marks one: it is a reading of the store.
        ``index`` is as ``whose_move`` takes it, so a pane drawing both passes
        the one it built.
        """
        answered: dict[ConcernId, list[ConcernId]] = {}
        for c in self.concerns.values():
            if c.re is not None and c.state is not ConcernState.WITHDRAWN:
                answered.setdefault(c.re, []).append(c.id)
        keyed: list[tuple[float, int, int, ThreadRow]] = []
        for at, c in enumerate(self.concerns.values()):
            if c.link != link.id:
                continue
            replies = tuple(
                r for r in answered.get(c.id, ()) if self.concerns[r].sender[0] == c.recipient[0]
            )
            mark = _thread_mark(c, bool(replies))
            row = ThreadMessage(
                message=c,
                mark=mark,
                answers=None if c.re is None else self.concerns.get(c.re),
                answered_by=replies,
                held=(
                    why_held(self, link.id, (c,))
                    if mark is ThreadMark.POSTED and not self.peer_deliverable(c)
                    else None
                ),
            )
            keyed.append((c.posted_at, 0, at, row))
        for at, d in enumerate(self.decisions.values()):
            if d.link == link.id:
                keyed.append((d.raised_at, 1, at, ThreadDecision(d)))
        for at, p in enumerate(self.parked_on(link, index)):
            keyed.append((p.requested_at, 2, at, ThreadParked(p)))
        wakes = self.peer_wakes.get(link.id)
        for at, (session, since) in enumerate(() if wakes is None else wakes.held):
            keyed.append((since, 3, at, ThreadWakeHeld(session, since)))
        keyed.sort(key=lambda k: k[:3])
        sides = tuple(
            ThreadSide(
                session=s,
                held=(root := self.nodes.get((s, None))) is not None and root.recalled is None,
            )
            for s in sorted(link.members)
        )
        return LinkThread(link=link, rows=tuple(k[3] for k in keyed), sides=sides)

    def linked_after(self, link: Channel, called_at: float | None) -> bool:
        """
        Whether ``link`` entered this store after ``called_at``, the gate's
        monotonic stamp of when an agent made the call: a link the agent could
        not have been writing for. None is a call no gate stamped, which no
        agent's is (``bus`` refuses to run one), and is not asked. A link with
        no recorded instant is taken to be later, which only a snapshot the
        reducer did not build can hold.

        A call stamped at the link's own instant counts as after it: the link
        is published only once its batch is applied, so no agent saw it then.
        """
        if called_at is None:
            return False
        return self.channel_since.get(link.id, math.inf) >= called_at

    def peer_send_refusal(
        self,
        link: Channel,
        called_at: float | None,
        cites: ConcernId | None,
        *,
        sender: NodeId | None = None,
        supersedes: ConcernId | None = None,
        quiet: bool = False,
    ) -> PeerRefusal | None:
        """
        Why a message ``peer_route`` sends over ``link`` is not the one its
        sender wrote, or None when it is: the link went live after the call
        (``LINKED_AFTER``), or ``cites`` -- the message's ``re`` -- names a
        message this store does not hold (``UNHELD_RE``) or a peer message sent
        over another link (``OTHER_LINK``). One naming team mail the store holds
        is left to its shape check.

        Then ``supersedes`` (R2), which ``sender`` is asked of: one of the
        sender's session's own messages, on this link, not withdrawn and not
        already superseded, and never on a quiet message. Its ``as_of`` is
        ``as_of_time``'s, asked separately because it answers with a time.
        """
        if self.linked_after(link, called_at):
            return PeerRefusal.LINKED_AFTER
        if cites is not None:
            cited = self.concerns.get(cites)
            if cited is None:
                return PeerRefusal.UNHELD_RE
            if cited.is_peer and cited.link != link.id:
                return PeerRefusal.OTHER_LINK
        if supersedes is None:
            return None
        if quiet:
            return PeerRefusal.SUPERSEDES_QUIET
        old = self.concerns.get(supersedes)
        if old is None or not old.is_peer or sender is None or old.sender[0] != sender[0]:
            return PeerRefusal.SUPERSEDES_NOT_YOURS
        if old.link != link.id:
            return PeerRefusal.SUPERSEDES_OTHER_LINK
        if old.state is ConcernState.WITHDRAWN:
            return PeerRefusal.SUPERSEDES_WITHDRAWN
        if old.id in self.superseded():
            return PeerRefusal.SUPERSEDES_SUPERSEDED
        return None

    def as_of_time(
        self,
        sender: NodeId,
        link: Channel,
        as_of: str,
        at: float,
        wall_at: float | None,
    ) -> float | PeerRefusal:
        """
        The wall-clock time ``as_of`` names, for a message ``sender`` sends over
        ``link`` at ``at`` (the store's clock) and ``wall_at`` (the wall clock,
        read with it), or why it names none (R8).

        - ``AS_OF_SENT``: the send itself, ``wall_at``.
        - A command id: a command of the sender's session that ran and ended
          (``command.ran``), at its ``End.at``, which is wall-clock already.
        - A message id: a peer message the sender's session was handed
          (``delivered_at``) over ``link``, at its ``posted_at`` moved onto the
          wall clock through the pair ``(at, wall_at)``. One handed over another
          of the sender's links resolves the same way: the store's clock is one
          clock for every link. What is stored for it is ``as_of_reference``'s.

        Anything else -- a time an agent typed above all -- is
        ``AS_OF_UNRESOLVED``, as is any reference on a send with no
        ``wall_at``: no time pptmstr did not resolve is stored.
        """
        if wall_at is None:
            return PeerRefusal.AS_OF_UNRESOLVED
        if as_of == AS_OF_SENT:
            return wall_at
        if ids.is_command_id(as_of):
            command = self.commands.get(as_of)
            if (
                command is None
                or command.session_id != sender[0]
                or command.end is None
                or command.run is None
                or not ran(command.end.outcome)
            ):
                return PeerRefusal.AS_OF_UNRESOLVED
            return command.end.at
        if ids.is_concern_id(as_of):
            handed = self.concerns.get(as_of)
            if (
                handed is None
                or not handed.is_peer
                or handed.recipient[0] != sender[0]
                or handed.delivered_at is None
            ):
                return PeerRefusal.AS_OF_UNRESOLVED
            return wall_at + (handed.posted_at - at)
        return PeerRefusal.AS_OF_UNRESOLVED

    def as_of_reference(self, link: Channel, as_of: str) -> str:
        """
        The reference a message sent over ``link`` stores for an ``as_of`` that
        ``as_of_time`` resolved: the reference as given, except a message handed
        over another link, which is ``AS_OF_OTHER_LINK_REF``. That message's id
        belongs to the other link's conversation and is never written into this
        link's record; its resolved time is all this link keeps of it.
        """
        if ids.is_concern_id(as_of):
            handed = self.concerns.get(as_of)
            if handed is not None and handed.link != link.id:
                return AS_OF_OTHER_LINK_REF
        return as_of

    def peer_route(self, sender: NodeId, channel: str) -> tuple[Channel, NodeId] | PeerRefusal:
        """
        The live link a message ``sender`` sends on ``channel`` travels over, and
        who it reaches -- the lead of the link's other member -- or why it
        reaches nobody.

        Resolved through the live link and never through a role: a role names an
        agent inside the asker's own session, and the peer is in another. The
        link is a pair (``LINK_MEMBERS``), so "the other member" is one session.
        """
        if sender[1] is not None:
            return PeerRefusal.NOT_A_LEAD
        link = self.live_channel(channel)
        if link is None:
            if any(c.name == channel for c in self.channels.values()):
                return PeerRefusal.CLOSED
            return PeerRefusal.NO_SUCH_CHANNEL
        others = sorted(link.members - {sender[0]})
        if sender[0] not in link.members or len(others) != 1:
            return PeerRefusal.NOT_A_MEMBER
        return link, (others[0], None)

    def channels_of(self, session_id: str) -> tuple[Channel, ...]:
        """Every live link ``session_id`` is a member of, by name."""
        return tuple(
            sorted(
                (c for c in self.channels.values() if c.joins(session_id)),
                key=lambda c: c.name,
            )
        )

    def contract_standing(self, session_id: str) -> tuple[ContractStanding, ...]:
        """
        Where ``session_id`` stands toward every contract with a version on each
        live link it is on (``Channel.joins``, as the peer reads check), by link
        name and then contract name. A journal names a lead by its session alone
        (``bus._contract_node``), which is the only reader a contract has.
        """
        reader = (session_id,)
        found: list[ContractStanding] = []
        for link in self.channels_of(session_id):
            held = self.contracts.get(link.id, {})
            for name in sorted(held):
                contract = held[name]
                latest = contract.latest
                if latest is None:
                    continue
                read = contract.read.get(reader)
                mine = latest.publisher[:1] == reader
                found.append(
                    ContractStanding(
                        link=link.id,
                        name=name,
                        latest=latest.number,
                        read=read,
                        newer=not mine and (read is None or latest.number > read),
                        changed_after_confirmation=contract.changed_after_confirmation(
                            latest.number
                        ),
                        published_by_you=mine,
                    )
                )
        return tuple(found)

    def forwarded_behind(self, session_id: str) -> tuple[ForwardedBehind, ...]:
        """
        Every contract forwarded between two links ``session_id`` is on, onto a
        live one, whose source now has a later version than the latest the
        target was given (R10). Only a member of both is told: a member of the
        target alone learns of it when the next version is forwarded. The rule
        is ``bus._forwarding_behind``'s, over the store's copy of each journal.
        """
        mine = {c.id: c for c in self.channels.values() if session_id in c.members}
        found: list[ForwardedBehind] = []
        for target in sorted(mine.values(), key=lambda c: c.name):
            if not target.live:
                continue
            held = self.contracts.get(target.id, {})
            for name in sorted(held):
                given: dict[ChannelId, int] = {}
                for v in held[name].versions:
                    origin = v.origin
                    if origin is not None and origin.link in mine and origin.link != target.id:
                        given[origin.link] = max(given.get(origin.link, 0), origin.version)
                for source, forwarded in sorted(given.items()):
                    at_source = self.contracts.get(source, {}).get(name)
                    latest = None if at_source is None else at_source.latest
                    if latest is not None and latest.number > forwarded:
                        found.append(
                            ForwardedBehind(source, target.id, name, forwarded, latest.number)
                        )
        return tuple(found)

    def _waiting_for(self, node: NodeId) -> tuple[Concern, ...]:
        """
        Everything posted to ``node`` and still waiting, oldest first.
        """
        return tuple(
            sorted(
                (
                    c
                    for c in self.concerns.values()
                    if c.recipient == node and c.state is ConcernState.POSTED
                ),
                key=lambda c: c.posted_at,
            )
        )

    def live_channel(self, name: str) -> Channel | None:
        """The open channel called ``name``, or None. There is at most one."""
        return next((c for c in self.channels.values() if c.live and c.name == name), None)

    def link_refusal(
        self,
        channel_id: ChannelId,
        name: str,
        members: frozenset[str],
    ) -> LinkRefusal | None:
        """
        Why the operator may not link ``members`` as ``channel_id`` under
        ``name``, or None when they may.

        **A member is running when its root is in the store in a state that is
        not final** (``AgentState.is_final``): a closed card is DONE, a card
        recalled from its file is DONE until it is resumed, and a FAILED session
        can still answer. Nothing about a member's board is asked: a link's
        facts and its conversation are kept in its own log
        (planning/2026-11-20-a-link-owns-its-conversation.md, R1), so whether a
        board is recorded says nothing about what the link keeps.
        """
        if not is_channel_name(name):
            return LinkRefusal.BAD_NAME
        if len(members) != LINK_MEMBERS:
            return LinkRefusal.NOT_A_PAIR
        if channel_id in self.channels:
            return LinkRefusal.ID_HELD
        if self.live_channel(name) is not None:
            return LinkRefusal.NAME_LIVE
        for member in members:
            if not self._link_member_running(member):
                return LinkRefusal.NOT_RUNNING
        return None

    def link_refusal_before(
        self, name: str, peer: str, own: str | None = None
    ) -> LinkRefusal | None:
        """
        ``link_refusal`` asked before one member exists: why ``peer`` could not
        be linked under ``name`` to a session New Task is about to start, or
        None. ``own`` is that session's id when it is known -- a resume -- and
        None for a new session, whose id is minted inside the launch.

        The same rules in the same order, less the two that need the new
        member: no id is minted yet, so none can be held, and the new session
        is not asked to be running. A link to itself is ``NOT_A_PAIR``, as the
        set of two ids would be one. Pinned to ``link_refusal`` by
        ``test_the_check_before_launch_agrees_with_link_refusal``.
        """
        if not is_channel_name(name):
            return LinkRefusal.BAD_NAME
        if own is not None and peer == own:
            return LinkRefusal.NOT_A_PAIR
        if self.live_channel(name) is not None:
            return LinkRefusal.NAME_LIVE
        if not self._link_member_running(peer):
            return LinkRefusal.NOT_RUNNING
        return None

    def _link_member_running(self, member: str) -> bool:
        """``link_refusal``'s reading of running: a root in the store, not final."""
        root = self.nodes.get((member, None))
        return root is not None and not root.state.is_final

    def claimable_tasks(self) -> tuple[Task, ...]:
        """
        Every task a worker could take right now, oldest first.

        Derived on each call rather than cached on the snapshot: it is read when an
        agent claims, which is rare, and a cached copy would be one more thing that
        can disagree with the graph it summarises.
        """
        return tuple(
            sorted(
                (t for t in self.tasks.values() if t.is_claimable(self.tasks)),
                key=lambda t: t.declared_at,
            )
        )

    @property
    def approvals(self) -> tuple[PendingApproval, ...]:
        """
        The approval subset, for the one caller that legitimately needs it: the
        watchdog comparing parked futures to what the operator can reach.

        Filtered out of ``needs_you`` rather than re-walked from ``pending`` so
        there is still exactly one list. A watchdog that built its own view of the
        world would be checking an invariant against itself.
        """
        return tuple(o.approval for o in self.needs_you if isinstance(o, ApprovalNeeded))

    def decisions_of(self, node: NodeId) -> tuple[Decision, ...]:
        """
        Every decision ``node`` raised, open or ended, oldest first.

        The asker's own and nobody else's: these are the ones ``node`` may
        withdraw, and the ones whose answer is the operator's words to it.
        """
        return tuple(
            sorted(
                (d for d in self.decisions.values() if d.asker == node),
                key=lambda d: d.raised_at,
            )
        )

    def decisions_readable_by(self, node: NodeId) -> tuple[Decision, ...]:
        """
        Every decision ``node`` may read, open or ended, oldest first: its own;
        for the root of a session every decision raised in that session; and for
        the root as well every decision raised over a live link its session is a
        member of (``channel_decision_readable``).

        The root reads its session's because an answer is a record of what the
        operator decided for the session's work, and the agent that plans that
        work is its lead. A sub-agent's answer that reached the lead only when
        the sub-agent passed it on would arrive as an agent's paraphrase. Reading
        is all this widens: only the asker withdraws, and only the operator
        answers.
        """
        if node[1] is not None:
            return self.decisions_of(node)
        return tuple(
            sorted(
                (
                    d
                    for d in self.decisions.values()
                    if d.session_id == node[0] or self.channel_decision_readable(d, node[0])
                ),
                key=lambda d: d.raised_at,
            )
        )

    def channel_decision_readable(self, decision: Decision, session_id: str) -> bool:
        """
        Whether the lead of ``session_id`` reads ``decision`` as a member of the
        link it was raised over (Decided 12): the link is in the store, is live,
        and joins both that session and the asker's.

        Keyed on the link and never the name, so a decision raised over a closed
        link is not read through a later link of the same name. Once its link is
        closed a decision is read by its own session's rule alone. Only a lead
        reads, and only a lead's is read: a channel joins sessions, and what a
        lead's workers see of the other team, or say to it, goes through their
        lead. A record that says otherwise -- a sub-agent's, or one naming the
        link under another name -- is one no step files, and is read by nobody
        across the link.
        """
        if decision.link is None or decision.asker[1] is not None:
            return False
        link = self.channels.get(decision.link)
        return (
            link is not None
            and link.name == decision.channel
            and link.joins(session_id, decision.session_id)
        )

    def commands_of(self, node: NodeId) -> tuple[Command, ...]:
        """
        Every command ``node`` asked for, open or ended, oldest first: the ones
        it may withdraw while they are only asked.
        """
        return tuple(
            sorted(
                (c for c in self.commands.values() if c.asker == node),
                key=lambda c: c.asked_at,
            )
        )

    def commands_readable_by(self, node: NodeId) -> tuple[Command, ...]:
        """
        Every command ``node`` may read, open or ended, oldest first: its own,
        and for the root of a session every command asked in that session.

        The root reads them all for the reason it reads every decision
        (``decisions_readable_by``): what the operator ran for the session is a
        fact its lead plans around. Reading is all this widens. Only the asker
        withdraws, and only the operator approves, refuses or stops.
        """
        if node[1] is not None:
            return self.commands_of(node)
        return tuple(
            sorted(
                (c for c in self.commands.values() if c.session_id == node[0]),
                key=lambda c: c.asked_at,
            )
        )

    def commands_awaiting(self, session_id: str | None = None) -> tuple[Command, ...]:
        """
        Every command that is asked, running, or left running unsupervised,
        oldest first: the ones that owe the operator a row
        (``Command.owes_row``). Of one session when ``session_id`` is given,
        and of every session when it is None.

        Running ones are among them because stopping one is the operator's and
        has to stay reachable, whatever has become of the asker. One left
        running by a pptmstr that is gone is among them because nothing but the
        operator can end it; it has ended as a record (``Command.is_open`` is
        False) and nothing here makes it runnable.
        """
        return tuple(
            sorted(
                (
                    c
                    for c in self.commands.values()
                    if c.owes_row and (session_id is None or c.session_id == session_id)
                ),
                key=lambda c: c.asked_at,
            )
        )

    def unsupervised_command(self, session_id: str) -> Command | None:
        """
        A command of ``session_id`` whose shell's session was found alive with no
        pptmstr holding it (``Command.unsupervised``), or None. The oldest when
        there are several.

        Not ``running_command``: nothing here can stop it, and a surface that
        offered a cancel for it would offer one that does nothing.
        """
        for held in self.commands_awaiting(session_id):
            if held.unsupervised is not None:
                return held
        return None

    def running_command(self, session_id: str) -> Command | None:
        """
        The command of ``session_id`` that is running, or None. There is at most
        one: an approval is not applied while there is one
        (``command_approval_refusal``).
        """
        for held in self.commands.values():
            if held.session_id == session_id and held.state is CommandState.RUNNING:
                return held
        return None

    def command_approval_refusal(
        self, command_id: CommandId, text: str, timeout_s: float
    ) -> CommandRefusal | RequestRefusal | None:
        """
        Why the operator's approval of ``command_id``, to run ``text`` under
        ``timeout_s``, would not be applied -- or None if it would.

        **This is the definition, and the reducer asks it here**
        (``intents.CommandApproved``). Nobody is parked on an approval to be
        told it was turned away, so the surface that offers Run asks first, with
        the draft it is about to send.

        ``text`` is the string that would run, the operator's edit or the
        asker's own, and it is held to ``command.command_refusal`` either way:
        an edit reaches the same shell. Only a command that is still only asked
        is approved, so one is approved at most once.
        """
        held = self.commands.get(command_id)
        if held is None:
            return CommandRefusal.NO_SUCH_COMMAND
        if held.state is not CommandState.ASKED:
            return CommandRefusal.NOT_ASKED
        unrunnable = command_refusal(text)
        if unrunnable is not None:
            return unrunnable
        if timeout_s not in TIMEOUT_CHOICES_S:
            return CommandRefusal.BAD_TIMEOUT
        if self.running_command(held.session_id) is not None:
            return CommandRefusal.ALREADY_RUNNING_IN_SESSION
        if self.unsupervised_command(held.session_id) is not None:
            # One command of a session at a time is the bound, and a process
            # nothing supervises is the case it matters most for.
            return CommandRefusal.ALREADY_RUNNING_IN_SESSION
        return None

    def get(self, node_id: NodeId) -> AgentRecord | None:
        return self.nodes.get(node_id)

    def left_behind(self, node: NodeId) -> str | None:
        """
        The address a restored board had for ``node`` when ``node`` is a party
        from before the restart, and None when it is not one.

        **This is what "gone" means wherever the store acts on it**: the node is
        named by its session's restored board and has no record in this process.
        Both halves are needed. A sub-agent that finished its turn has a record
        and can be woken, so it is not gone, however long it has been quiet. A
        node with no record that no log named is one that has not announced
        itself yet, and it may be working.

        The address is empty for a party the log had no name for, which is still
        not None.

        **"Has no record" is read as "never had one in this process", and that
        holds only while nothing takes a record away.** ``intents.AgentRemoved``
        does, and nothing emits it. An emitter that removed a restored party
        which had since been woken and had finished its turn would make that
        agent gone again here, and ``store.tasks._may_reclaim`` would hand its claim
        to the root -- the reading of "gone" that function's docstring rules
        out. Whatever starts emitting it has to settle that first.
        """
        if node in self.nodes:
            return None
        restore = self.restores.get(node[0])
        return None if restore is None else restore.parties.get(node)

    def of_earlier_run(self, node: NodeId) -> bool:
        """
        Whether ``node`` is an agent of an earlier run of its session: one whose
        claims and mail are not waiting on anything in the run that is going now.

        **This is the definition, and every reader asks it here** -- the store
        deciding whether a session's root may release a claim
        (``store.tasks._may_reclaim``), the board naming the agent and marking mail to
        it, the log recording a reclaim. A run of a session is one CLI process
        driving it. A run ends when pptmstr exits, and also when the session is
        resumed or relaunched inside one window; an agent is of an earlier run
        when either holds:

        - **Another process's.** ``left_behind``: the session's restored board
          names it and this process has no record of it.
        - **This process's, before the session was started again.** It is a
          sub-agent, its record is terminal, and it was spawned before the
          session's root was last announced (``started_at`` strictly less than
          the root's). ``AgentSpawned`` replaces a record whole and restamps
          ``started_at``, and a session announces its root again each time it is
          launched -- twice per launch, both before it connects and so before
          any sub-agent of that launch can start, which is why a repeat changes
          nothing here.

        **The second rule asks for both, and each half guards a different
        mistake.** The start stamp is what keeps a root from taking work from an
        agent of the run that is going now. The ended record is what keeps it from
        taking work from an agent that may still be writing: a stamp says when an
        agent began and nothing about whether it has stopped, and it is the
        ordering of announces, which is the pool's to keep, that would otherwise
        be the only thing standing between a relaunch and a live holder. So an
        earlier run's sub-agent has to be *made* terminal, and the driver does
        that: every path out of ``AgentSession.run`` ends each sub-agent that has
        not stopped, ahead of the root's own end
        (``driver.AgentSession._settle_subagents_at_run_end``). A run whose task
        is destroyed without unwinding says none of that, and what it held stays
        held until the operator closes it (``intents.TaskClosed``).

        **An agent of the run that is going now is not one, however long it has
        been quiet.** A sub-agent that finished its turn was spawned after the
        root's announce; it can be woken and may be holding a task across a
        wait. And an earlier run's agent that the CLI starts again stops being
        one: a new run's driver has not seen its id, so it is announced with
        ``AgentSpawned`` and restamped, and until it ends it is not terminal
        either.

        A root is never one by the second rule: the session's own lead is the
        run.
        """
        if self.left_behind(node) is not None:
            return True
        record = self.nodes.get(node)
        root = self.nodes.get((node[0], None))
        return (
            node[1] is not None
            and record is not None
            and root is not None
            and record.state.is_terminal
            and record.started_at < root.started_at
        )

    def detach_refusal(self, session_id: str) -> DetachRefusal | None:
        """
        Why ``session_id`` may not be taken off the fleet, or None if it may.

        **A session may leave only when nothing of it can act and nothing of it
        is owed**: its root is in a final state (``AgentState.is_final``), every
        sub-agent under the id is terminal, no obligation names one of its
        nodes, and no command asked in it is still asked or running. "Terminal"
        is not enough for the root. FAILED is terminal, the driver reports it with the
        client still connected, and the next message revives the record, so a
        failed session leaves only after it has been closed.

        **It is enough for a sub-agent.** A sub-agent has no process of its own:
        what could revive a failed one is its session's run, and a root in a
        final state is a run that has ended -- which the shell also asks the
        pool, below. A run that ends leaves the
        sub-agents it had given up on in FAILED for good, and nothing closes a
        sub-agent, so asking them to be final would keep every such session on
        the fleet with no way off. Should one be revived all the same, it is no
        longer terminal and this refuses again, which is what puts the session
        back (``off_fleet``).

        Asked of every record under the id and not of the root's subtree, so a
        sub-agent whose parent link is missing still counts.

        **This is the store's half.** Whether the pool still has a run under the
        id is not in a snapshot, and a caller that takes a session off the fleet
        asks the pool as well (``intents.SessionDetached``).
        """
        if (session_id, None) not in self.nodes:
            return DetachRefusal.NO_SUCH_SESSION
        states = [rec.state for nid, rec in self.nodes.items() if nid[0] == session_id]
        if any(not state.is_terminal for state in states):
            return DetachRefusal.NOT_ENDED
        if not self.nodes[(session_id, None)].state.is_final:
            return DetachRefusal.FAILED_NOT_CLOSED
        if any(
            owed.node[0] == session_id and owed.kind not in _ABOUT_TWO_TEAMS
            for owed in self.needs_you
        ):
            return DetachRefusal.OWES
        if self.commands_awaiting(session_id):
            # Asked here of the records and not of ``needs_you``: a command
            # that is asked or running is owed whether or not a row is drawn
            # for it.
            return DetachRefusal.OWES
        return None

    def off_fleet(self, session_id: str) -> bool:
        """
        Whether ``session_id`` is off the fleet: the operator removed it, and it
        is still a session nothing of which can act or is owed.

        **This is the definition, and every reader asks it here** and not
        ``AgentRecord.detached``. The flag records that the operator asked; this
        adds that the asking still holds (``detach_refusal``), so a session that
        has come back to life or come to owe something is on the fleet whatever
        the flag says. The store clears the flag on the same condition, and this
        does not rely on it having done so.

        False for an id the store has no root for.
        """
        root = self.nodes.get((session_id, None))
        return root is not None and root.detached and self.detach_refusal(session_id) is None

    def fleet_roots(self) -> tuple[NodeId, ...]:
        """
        The fleet's cards: root sessions in spawn order (``order``), none of them
        off the fleet (``off_fleet``). Sub-agents are pips on a card, never cards.

        A session recalled from its file is on the fleet and is listed, after
        everything this process launched. **This is the definition**: the fleet
        view (``ui.projects.roots``) and fleet search read it here, so a session
        is searched exactly when it has a card.
        """
        return tuple(
            nid
            for nid in self.order
            if self.nodes[nid].parent is None and not self.off_fleet(nid[0])
        )

    def children_of(self, node_id: NodeId | None) -> tuple[NodeId, ...]:
        return tuple(n for n in self.order if self.nodes[n].parent == node_id)

    def subagents_of(self, root: NodeId) -> tuple[AgentRecord, ...]:
        """
        Every descendant of a root session, in spawn order.

        No state filter, so the list is append-only: a terminal sub-agent stays on
        it. That is what makes it usable as the membership of a session rather than
        as a liveness signal, and the callers that want liveness ask the records.

        Structural rather than presentational, which is why it sits beside
        ``children_of`` -- ``order`` is a pre-order walk this class already owns, and
        the bus address projection in ``board/rows.py`` needs it from outside ``ui/``.
        """
        return tuple(
            self.nodes[nid]
            for nid in self.order
            if nid != root and nid[0] == root[0] and self.nodes[nid].parent is not None
        )
