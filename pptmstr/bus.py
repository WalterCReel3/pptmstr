"""
The in-process bus the agents talk over (§2.7).

An MCP server built with ``create_sdk_mcp_server``, one per session, registering
``TOOLS``: one ``replies.Tool`` record per tool, each naming a module-level
handler that is handed the session, its ``Bridge`` and the stamped sender. No
subprocess: the CLI reaches these handlers back through the same control channel
it uses for hooks.

**The handler does not know who called it.** The CLI delivers an SDK MCP call as a
``mcp_message`` control request carrying ``server_name`` and a raw JSON-RPC body,
and the body carries ``name`` and ``arguments`` -- no session, no agent, no
tool-use id. The ``can_use_tool`` branch on the same switch is handed both
``tool_use_id`` and ``agent_id``, so the omission is the protocol's design rather
than an oversight.

A sender passed as an ordinary argument would therefore be a sender the *model*
chose. The gate supplies one instead: ``PreToolUse`` sees the call with
``agent_id`` attached and rewrites the arguments through ``updatedInput`` to carry
an authenticated ``_from`` (``driver.AgentSession._stamp_bus_call``). That a
``PreToolUse`` rewrite reaches an SDK MCP handler at all is measured in
``scripts/verify_message_bus.py``, with a stand-in key (``_stamped_by``); the
``_from`` stamp itself is measured end to end, a concern delivered with the
gate's sender, in ``scripts/verify_bus_live.py``
(planning/archive/2026-08-12-a-message-has-no-sender-until-the-gate-gives-it-one.md).

Two consequences worth stating plainly:

- **An unstamped call is refused, never defaulted.** A call with no ``_from`` did
  not come through the gate, and the only honest response is to fail loudly. A
  default would silently attribute a message to whichever node seemed likely.
- **The stamp is applied after the operator's edit**, so it cannot be forged by
  the edit-then-approve path either (§5.3).

Everything a handler returns to the model is text. Everything it changes goes
through the intent queue, and **a handler never composes an outcome it did not
wait for**. Every tool but one parks on the Bridge's third crossing and is
answered by the store on the next frame (``effects.py``): ``read_inbox``,
``read_board``, ``read_task``, ``read_digest``, ``read_decisions``,
``why_blocked``, ``ready`` and ``claim_task``, which ask questions, and the
board writes and the two decision writes, which assert facts the reducer is
entitled to refuse. ``why_blocked``, ``ready`` and a dry-run ``declare_task``
are board reads whose answer is computed here, by ``board.graph``, from the
snapshot the read delivered; a dry run emits no write.

**The bus raises and withdraws a decision and never ends one.** An answer and a
dismissal are the operator's, and the reducer tells them from an agent's only by
the intent naming no node (``store.decisions._ended_by_operator``), so nothing here builds
``DecisionAnswered`` or ``DecisionDismissed``: a handler that did would be the
only thing between an agent and writing its own answer.

``post_concern`` is the exception and is not in this class. Its only refusal is the
``resolve_role`` check it makes here, before emitting, and it reports that one
honestly out of ``role_status``.

**Three tools are on the server of a contained session and of no other**:
``request_command``, ``read_commands`` and ``withdraw_command``, whose handlers
and words are ``commandbus``'s, which ``build_server`` is handed by its caller
and registers when ``session.contained`` says the CLI process was started with
containment. The bus imports nothing of ``commandbus``: both lay their replies
out with ``replies``. They ask
the operator to run a command outside the sandbox, so a session with no sandbox
has nothing to ask for: its ``Bash`` already reaches the operator through the
ordinary gate, under the operator's own CLI permission rules, which a command
pptmstr runs never passes through. The session's rung is not consulted: a
contained session narrowed to ``STRICT`` is still inside the sandbox.
``offered_tools`` is the list as one session has it.

``run_granted``, also ``commandbus``'s, is on a contained session's server only
where the operator armed grants for it, and ``build_server`` is handed those as
a value. A session with none never has the tool.

``request_session`` asks the operator to start a new session
(``launchrequest``). It is on every session's server and in none of the gate's
tables, so it parks on every rung and only the operator's approve on its row
releases it; the handler then launches through the shell's callback
(``Team.launch_requested``) and answers with what came of it. It is apart from
``BUS_TOOLS`` (``SESSION_TOOLS``), so a restricted worker is not offered a tool
that refuses every sub-agent.

``stop_agent`` is the lead's call to stop its sub-agents. It is on every
session's server, apart from ``BUS_TOOLS`` for the same reason
(``LEAD_TOOLS``), and in ``gate.tools.BUS_AUTO``, so it runs on every rung:
stopping only narrows. The stop is the session's (``Team.stop_subagents``);
the handler then gives back what each stopped agent held, marked as a stop's.
"""

from __future__ import annotations

import asyncio
import dataclasses
import enum
import hashlib
import json
import os
import time
import weakref
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, assert_never

from claude_agent_sdk import create_sdk_mcp_server, tool

from . import brief, ids, launchrequest, launchrequestfile, settings
from .board import graph
from .board.digesttext import _bounded_digest_text
from .board.graph import is_open
from .board.graphtext import (
    _CUT_NOTE_ROOM,
    _dry_run_text,
    _loop_has_a_gate,
    _ready_text,
    _why_blocked_text,
)
from .board.rows import BoardConcern, BoardTask
from .board.text import (
    _CLOSED_IS_NOT_DONE,
    _NOT_ON_BOARD,
    _OPERATOR_CLOSES,
    _PART_NOT_RUN,
    _PART_RESULT,
    _SHOWN_NOTE_ROOM,
    _agent_notes,
    _already_behind_text,
    _amended_text,
    _auto_depends_text,
    _behind,
    _board_text,
    _claim_refusal_text,
    _declare_refusal_text,
    _edited_note,
    _escaped_dependency_text,
    _held_live_text,
    _landed_behind_text,
    _legend,
    _outside_scope_text,
    _part_text,
    _refusal_text,
    _task_text,
    _unshown,
    _withdrawal_heading,
    _withdrawal_reason,
)
from .board.words import basis_label, incident_marker, property_label
from .bridge import Bridge
from .channels import contracts
from .channels.facts import LinkKey
from .channels.records import (
    AS_OF_OTHER_LINK_REF,
    EVERY_CHANNEL,
    THE_OPERATOR,
    Behind,
    Channel,
    PauseParty,
    PeerRefusal,
    PeerWithdrawRefusal,
    WriteRequest,
    channel_refusal,
    is_channel_name,
)
from .channels.text import (
    _PEER_LEGEND,
    _cited_text,
    _lead_of,
    _peer_messages_text,
    _peer_refusal_text,
    _peer_wake_said,
    _withdraw_refusal_text,
    links_text,
    peer_history_text,
)
from .checkin import CheckInRefusal, check_in_instant, check_in_said
from .command import CommandState
from .concerntext import _operators_notice, _withdrawal_notice_lines
from .decisiontext import (
    _BLOCKS_ARE,
    _blocks_said,
    _decision_refusal_text,
    _decisions_text,
    _standing_said,
    reversible_said,
)
from .effects import (
    BoardDelivered,
    ClaimSettled,
    CommandsDelivered,
    CommandSettled,
    DecisionsDelivered,
    DecisionSettled,
    DigestDelivered,
    Effect,
    InboxDelivered,
    PeerInboxDelivered,
    PeerSettled,
    PeerWithdrawSettled,
    TaskWriteSettled,
    between_quotes,
    peer_identity,
)
from .gate.policy import Policy
from .gate.reach import channels_read, published_secret, records_read, records_written
from .grant import Grant
from .intents import (
    MAX_PAUSE_TEXT_CHARS,
    BoardRead,
    CommandsRead,
    CommandWithdrawn,
    ConcernPosted,
    ConcernWithdrawn,
    ContractsRead,
    DecisionRaised,
    DecisionsRead,
    DecisionWithdrawn,
    DigestRead,
    InboxRead,
    LinkPaused,
    LinkPauseLifted,
    PeerInboxRead,
    PeerSent,
    TaskAmended,
    TaskClaimRequested,
    TaskCompleted,
    TaskDeclared,
    TaskReleased,
    TaskVersionHanded,
    TaskWithdrawn,
)
from .log import LOG
from .model import (
    ALL_WRITERS,
    AS_OF_SENT,
    BEFORE_RESTART,
    MAX_BLOCKED_TASKS,
    MAX_DECISION_BODY_CHARS,
    MAX_DECISION_LABEL_CHARS,
    MAX_DECISION_OPTIONS,
    MAX_DECISION_QUESTION_CHARS,
    MAX_DECISION_SOURCES,
    MAX_DECISION_TEXT_CHARS,
    MAX_DECISION_UNDO_CHARS,
    MAX_ID_CHARS,
    MAX_OPEN_DECISIONS_PER_ASKER,
    MAX_PROPERTY_CHARS,
    MAX_STOP_REASON_CHARS,
    MAX_WITHDRAWAL_REASON_CHARS,
    MIN_DECISION_OPTIONS,
    Basis,
    ClaimRefusal,
    CommandRefusal,
    Concern,
    ConcernId,
    ConnectorHealth,
    Decision,
    DecisionOption,
    DecisionRefusal,
    MessageStatus,
    NodeId,
    Provenance,
    Snapshot,
    Standing,
    Task,
    TaskId,
    TaskRefusal,
    TaskState,
    all_writers_scope,
    contract_mark,
    is_operator,
    is_withdrawal_notice,
    kept_provenance,
    normalised_property,
    options_read,
    property_overrun,
    reversible_read,
    sources_named,
    sources_read,
    standing_read,
    stated_flag,
    stated_incident,
    stated_provenance,
    stored_as_sent,
    taken_irreversibly,
    withdrawal_notice_id,
)
from .pending import pending
from .pendingtext import pending_text
from .replies import (
    _MAX_BOARD_CHARS,
    _QUOTE_LEGEND,
    MAX_PATH_CHARS,
    WAKE_SAID,
    WAKE_SAID_SUBAGENT,
    Tool,
    _age,
    _named,
    _one_line,
    _quoted,
    _schema,
)
from .templates import link_rule_text

SERVER_NAME = "pptmstr"

# -- what a call may carry ---------------------------------------------------------
#
# Every text an agent sends is bounded where it is accepted, because the board log
# refuses a record over ``journal.files.MAX_RECORD_BYTES`` (1,048,576) and the first
# record that does not land stops that session's log for the rest of the process
# (``boardsync``). An unbounded argument is therefore a way for one call to end the
# record of a whole session.
#
# The arithmetic. ``journal.codec.encode`` escapes to ASCII, and the most a character
# costs there is twelve bytes: one outside the Basic Multilingual Plane is written
# as two ``\uXXXX`` escapes. The records the bus can cause, at their largest:
#
#   declaration   12 x (24,000 detail + 500 title + 300 property + 200 id
#                       + 64 x 200 depends_on + 64 x 300 touches)   =  684,000
#   completion    12 x (24,000 result + 24,000 not_run + 200 id)    =  578,400
#   concern       12 x (24,000 body + 500 subject + 200 task id)    =  296,400
#   amendment     12 x (24,000 detail + 300 property + 200 id)      =  294,000
#
# so the largest is about two thirds of the bound, and the rest is room for the
# keys, the addresses and the punctuation. tests/test_bus.py encodes each of these
# with ``journal.codec.encode`` and fails when one stops fitting.
#
# Each limit is several times anything this project has seen an agent write: the
# longest specification on a measured board was about 6,000 characters and the
# longest result under 10,000.

# A specification, a result, a list of what was not run, and a concern's body. A
# decision's texts have a bound of their own, far under this one
# (``model.MAX_DECISION_TEXT_CHARS``).
#
# Under ``_MAX_BOARD_CHARS`` on purpose, and a test holds the two to it: that
# ceiling sits below two replies an agent was measured unable to read, so a text
# accepted here is one a reply can carry whole with room for what stands round
# it. ``read_task`` relies on that twice: for the current specification beside
# the task's structure, and for any one other text read alone (``board.text._part_text``).
# It is not what makes a read a showing -- the length of the whole reply is.
MAX_TEXT_CHARS = 24_000

# A title or a subject: the fields laid out on one line.
MAX_LINE_CHARS = 500

# A task id, wherever one is written rather than looked up, is at most
# ``model.MAX_ID_CHARS``: imported above, and defined there because a declaration's
# provenance is bounded by it on the parked row as well as here.

# One path in ``touches`` is at most ``replies.MAX_PATH_CHARS``: imported above,
# and defined there because ``commandbus`` lays a path out on a reply by it too.

# How many entries ``depends_on`` and ``touches`` may each have.
MAX_LISTED = 64

# The key the gate writes the authenticated sender into. Leading underscore so it
# reads as ours rather than as something the model was meant to fill, and absent
# from every tool's declared schema so a model has no reason to invent it.
FROM_KEY = "_from"

# The key the gate writes when the operator rewrote a call before approving it.
# Same convention and the same reason as FROM_KEY: the gate is the only
# participant that can know, so a handler reading it out of its own arguments
# would be reading something the model wrote.
#
# It exists because ``Concern.edited`` is otherwise unsettable. The operator's
# rewrite reaches the handler as ordinary edited arguments, and a Concern built
# from them is indistinguishable from one the sender wrote itself -- so the store
# kept the edited text and no record that it was edited.
EDITED_KEY = "_edited"

# The key the gate writes the instant an agent made the call into: the
# monotonic time the call reached the gate, which for a parked call is before
# the operator approved it. Same convention and reason as FROM_KEY.
#
# Read by the two tools that reach another team's lead over a channel name,
# ``send_to_peer`` and a ``raise_decision`` naming a channel. The name is
# resolved to a link when the store files the call, and on a reviewed rung
# that is after a wait in which the operator may close the link and make the
# name again to another session. The store refuses a link that went live after
# this instant (``model.Snapshot.linked_after``), so a call reaches only a link
# the agent could have been writing for.
CALLED_AT_KEY = "_called_at"


# The argument three tools share: how the author knows what its text asserts.
#
# No ``enum`` in the schema, and that is a choice. A closed schema is enforced
# ahead of the handler, with the validator's sentence rather than ours, and it is
# exact about case -- so the ``READ`` every agent in the session that prompted this
# was already writing by hand would be refused before anything here could accept
# it. The handler normalises and refuses instead (``_stated_basis``).
_BASIS_PROPERTY: dict[str, Any] = {
    "type": "string",
    "description": (
        "How you know what this text asserts: 'run' (you executed something and "
        "are reporting its output), 'read' (you established it by reading code or "
        "records and executed nothing), or 'relayed' (you are passing on what "
        "another agent or a record said and did not check it). If the text mixes "
        "these, give the weakest that applies to anything in it -- relayed, then "
        "read, then run -- and say the rest in the text. It is shown beside the "
        "text as your own statement, so a reader knows whether to check it before "
        "building on it. Omit it and the text is shown as 'basis unstated'."
    ),
}


# The type a yes-or-no argument is announced under.
#
# Both, for the reason ``_BASIS_PROPERTY`` carries no ``enum``: the server checks a
# call against its schema ahead of the handler, so under a bare ``boolean`` the
# ``"true"`` a model writes is refused with the validator's sentence before
# ``model.stated_flag`` can read it. Boolean first, because that is the spelling
# the description asks for.
_FLAG_TYPE: dict[str, Any] = {"type": ["boolean", "string"]}


class InvalidBasis(Exception):
    """
    A ``basis`` that is none of the three members.

    Never coerced to the nearest member, which would state a standing the author
    did not choose. ``declare_task`` and ``post_concern`` refuse the call: nothing
    is held by either, so the author corrects the word and sends it again.
    ``complete_task`` cannot refuse on those terms -- a refused completion leaves
    the task claimed and its result nowhere -- so it stores no basis and says so
    back. Either way the message is the whole recovery, so it names the three and
    what each means.
    """

    def __init__(self, raw: object) -> None:
        super().__init__(
            f"basis must be 'run', 'read' or 'relayed', and {str(raw)!r} is none of "
            f"them. 'run': you executed something and are reporting its output. "
            f"'read': you established it by reading and executed nothing. 'relayed': "
            f"you are passing on what another agent or a record said. Or omit basis, "
            f"and the text is shown as basis unstated."
        )


def _stated_basis(args: dict[str, Any]) -> Basis | None:
    """
    The basis a caller gave, None when it gave none, and ``InvalidBasis`` otherwise.

    The reading itself is ``Basis.stated``, which the approval row shares; this
    turns its ``ValueError`` into the sentence an agent is refused with.
    """
    raw = args.get("basis")
    try:
        return Basis.stated(raw)
    except ValueError:
        raise InvalidBasis(raw) from None


def _property_refusal(text: str) -> str | None:
    """
    Why a stated property cannot go on the board, or None when it can.

    Refused, not cut. The board shows a property whole on every row and every
    read, which is only affordable because it is one sentence; a longer one cut to
    fit would be a constraint missing its last clause, shown as though complete.
    The message says the limit and where the rest belongs.
    """
    over = property_overrun(text)
    if not over:
        return None
    return (
        f"property is {len(text)} characters and the limit is {MAX_PROPERTY_CHARS}. "
        f"It is the ONE sentence the work may not break, shown whole on every board "
        f"read and never cut, so it has to stay a sentence. Shorten it by {over} "
        f"character(s) and put the rest in detail."
    )


# Every tool's length refusal, in one set of words (``launchrequest.length_refusal``).
_length_refusal = launchrequest.length_refusal


def _listed_refusal(what: str, values: Sequence[str], each: int) -> str | None:
    """Why a list of ids or paths is not accepted, or None when it is."""
    if len(values) > MAX_LISTED:
        return (
            f"{what} has {len(values)} entries and the limit is {MAX_LISTED}. Split the "
            f"work into more than one task."
        )
    longest = max(values, key=len, default="")
    if len(longest) > each:
        return (
            f"an entry of {what} is {len(longest)} characters and the limit is {each}. "
            f"Each entry is one name, not a description."
        )
    return None


# Said when an operator's edit drops a declarer's charter mark. Whole, and not "for
# the same reason" as the basis sentence: that one is said only when a basis was
# given, and this one is said alone as often.
_CHARTER_UNKEPT = (
    " Your inside_charter mark was not kept: the operator edited this declaration "
    "before approving it, and the mark is your statement about the request as you "
    "sent it. The board shows it as unstated."
)


def _stated_provenance(args: Mapping[str, Any]) -> Provenance | None | str:
    """
    The provenance a declaration gave, None when it gave none, or the sentence
    it is refused with.

    **Shapes only** (``stated_provenance``, which the parked row reads with, so
    the two agree on every refusal): no channel is checked against a link --
    none exists to check against yet -- and ``re`` is not looked up, for the
    reason ``Concern.task_id`` is not.
    """
    try:
        return stated_provenance(args.get("channel"), args.get("re"), args.get("inside_charter"))
    except ValueError as bad:
        return str(bad)


def _kept(what: str, text: str) -> tuple[str, str]:
    """
    ``text`` as a completion stores it, and a sentence for the caller when that is
    not all of it.

    **Cut, where every other tool refuses.** A completion is never turned away
    for what it carries: refused, the task stays claimed and the account of the
    work is nowhere, which is worse than an account missing its end. So what fits
    is stored, and the stored text itself ends by saying it was cut -- the board
    shows a result to readers who never see this reply, and one that stopped
    mid-sentence with nothing after it would read as the whole of what its author
    had to say. That closing line is the one place a line of the board's stands
    behind an author's quote mark.
    """
    if len(text) <= MAX_TEXT_CHARS:
        return text, ""
    room = MAX_TEXT_CHARS - _CUT_NOTE_ROOM
    dropped = len(text) - room
    note = (
        f"\n[the board stored the first {room} characters of this {what}; "
        f"{dropped} more were sent and are not here]"
    )
    return text[:room] + note[:_CUT_NOTE_ROOM], (
        f"Your {what} was {len(text)} characters and the board stores at most "
        f"{MAX_TEXT_CHARS}: the first {room} were kept, with a line saying so, and "
        f"{dropped} were NOT stored. Put the rest in a file and name its path in a "
        f"concern that names this task."
    )


def _stated_not_run(args: dict[str, Any], has_result: bool) -> tuple[str | None, str]:
    """
    What a completion says it did not execute, in ``model.Task.not_run``'s three
    values, and a sentence for the caller when something it gave was not kept.

    Two arguments, because the two statements must not share a spelling. ``not_run``
    is text, and an empty one is "did not say" for the reason an empty ``basis``
    is: a model fills an optional string with ``""`` without meaning anything by
    it. If that were also how a claimer said "nothing was left unrun", every
    careless completion would read as a verified one. So that statement has an
    argument of its own, ``all_run``, which nothing sets by accident.

    **Every doubt resolves toward the weaker claim, and none of them refuses.** A
    refused completion strands a claim and everything waiting on it
    (``gate.tools.BUS_AUTO``), and here there is always an honest thing to store
    instead:

    - both given: the list stands and ``all_run`` is dropped, since a claimer that
      named something unrun has not run everything;
    - ``all_run`` with no result: dropped to unsaid, since "everything my result
      names" names nothing;
    - ``all_run`` that is neither true nor false: unsaid.

    Each is said back, so the caller knows what the board is showing.
    """
    listed = str(args.get("not_run") or "").strip()
    all_run = stated_flag(args.get("all_run"))
    if listed:
        unkept = (
            "all_run was not kept: you also listed what was not run, and the list is "
            "what the board shows."
            if all_run is not False
            else ""
        )
        return listed, unkept
    if all_run is None:
        return None, (
            f"all_run was not kept: {str(args.get('all_run'))!r} is neither true nor "
            f"false, so the board shows this task as 'not run: unstated'."
        )
    if all_run and not has_result:
        return None, (
            "all_run was not kept: it says everything your result names was run, and "
            "you gave no result."
        )
    return ("" if all_run else None), ""


def qualified(tool_name: str) -> str:
    """The name a tool is announced to the model under, and seen by the gate as."""
    return f"mcp__{SERVER_NAME}__{tool_name}"


class UnstampedCall(Exception):
    """
    A bus tool ran without the gate having stamped a sender.

    Raised rather than defaulted. The gate is the only participant that knows who
    called, so a call that reaches a handler unstamped bypassed it -- and the two
    ways that can happen (a hook that failed open, a tool added to the server but
    not to the stamp list) are both bugs that must not degrade into a message
    attributed to a guess.
    """


def _sender(args: dict[str, Any]) -> NodeId:
    raw = args.get(FROM_KEY)
    # Arrives as a list: the stamp survives a JSON round trip to the CLI and back,
    # and JSON has no tuples.
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise UnstampedCall(f"bus call carried no authenticated sender: {args!r}")
    session_id, agent_id = raw
    return (str(session_id), None if agent_id is None else str(agent_id))


def _called_at(args: dict[str, Any]) -> float:
    """
    The gate's stamp of when the call was made (``CALLED_AT_KEY``). Raised on
    as ``_sender`` is: a call that reaches a handler unstamped bypassed the
    gate, and guessing the instant would bind it to whatever link is live now.
    """
    raw = args.get(CALLED_AT_KEY)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise UnstampedCall(f"bus call carried no call time: {args!r}")
    return float(raw)


def _text(body: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": body}]}


def _park(bridge: Bridge, request_id: str) -> asyncio.Future[Effect]:
    """
    Register the future a board write waits on, before the intent is emitted.
    ``read_task`` parks here too, for the same reason a write does.

    The abandon answer is a *refusal*, not a success. Every other fallback in this
    module can afford to be the ordinary negative -- ``claim_task`` abandons as "the
    board had nothing", which is true often enough to be harmless. A write has no
    such answer: the only outcome that is certainly wrong at shutdown is the one
    saying it landed. Nor has a read of one named task: its ordinary negative is
    "that task is not on your board", which at shutdown is a claim about a board
    nobody consulted.
    """
    return bridge.ask(
        request_id, TaskWriteSettled(request_id=request_id, refusal=TaskRefusal.NOT_APPLIED)
    )


async def _outcome(future: asyncio.Future[Effect]) -> TaskWriteSettled:
    """
    Wait for the store's answer to a board write. A None ``refusal`` means it took
    effect.

    An effect of the wrong shape is reported as ``NOT_APPLIED`` rather than as
    success. It cannot happen -- futures are settled by request id -- but the two
    ways to be wrong here are not symmetric: a spurious refusal makes an agent
    re-check the board, and a spurious success makes it build on a task that is not
    there.

    Returns the settled effect rather than the refusal alone, because a declaration
    has two things to tell its caller and only one of them is whether it landed.
    Pulling the refusal out here would mean a second waiter for the second answer.
    """
    answer = await future
    if not isinstance(answer, TaskWriteSettled):
        return TaskWriteSettled(request_id="", refusal=TaskRefusal.NOT_APPLIED)
    return answer


def _premises_text(session: Team) -> str:
    """
    What a worker is told about the session's premises when it takes work.

    **The claim is the re-read trigger, and it is a mechanism rather than a habit.**
    A brief nobody re-reads is a frozen brief with extra steps, and the three
    candidates its record lists are all things somebody has to remember: prose in
    the worker prompt, which this project records as the weakest lever it has; the
    lead posting a concern, when the lead is precisely the participant nothing
    checks; and the gate's rejection channel, which fires on tool calls rather than
    on work. A claim fires every time, needs nobody, and a worker that wants work
    cannot skip it.

    It is also already the moment a worker's "what am I building" is set -- the
    reply above carries the specification, and the premises are the context that
    specification sits inside.

    **The count is the point, not the reminder.** "Go and read it" on every claim is
    a ritual a worker performs or stops performing; "5 entries" is a fact it can
    compare against the three it saw last time. The store cannot supply it -- the
    brief is on disk and ``_apply`` is pure -- so it is read here, on the asyncio
    thread, which is where ``brief.py`` says reading belongs.

    **This does not reach a worker mid-task**, and that is the case the
    operator-instruction record is about: a builder redirected while holding a claim
    hears about it at its *next* claim, by which time it has built the superseded
    version. Closing that needs the gate's channel, which is a separate decision.
    """
    directory = getattr(session, "brief", None)
    if not directory:
        return ""
    count = brief.count_entries(Path(directory))
    if not count:
        return ""
    entries = "1 entry" if count == 1 else f"{count} entries"
    return (
        f"\n\nThe premises for this session are in {directory} ({entries}). Re-read them"
        " before you start. Entries are appended and never edited, so a later one may"
        " overturn an earlier one -- if the count has grown since you last looked, what"
        " you are working from may no longer be current."
    )


# -- decisions -----------------------------------------------------------------------


class InvalidStanding(Exception):
    """
    A ``standing`` that is neither member, an absent one included.

    Refused and not defaulted. The two are drawn apart for the operator because
    an answer that disagrees with a decision already taken means work to undo,
    so either default would put a statement about that in the asker's mouth. A
    refused raise holds nothing: the asker says which and sends it again.
    """

    def __init__(self, raw: object) -> None:
        super().__init__(
            f"standing must be 'operators' or 'taken', and {str(raw)[:80]!r} is "
            f"neither. 'operators': nobody has decided, and what this blocks is "
            f"waiting for the answer. 'taken': you already decided and went on, and "
            f"are asking the operator to ratify it."
        )


def _stated_standing(raw: object) -> Standing:
    standing = standing_read(raw)
    if standing is None:
        raise InvalidStanding(raw)
    return standing


def _stated_reversible(raw: object) -> tuple[bool | None, str]:
    """
    Whether a decision can be undone, as its asker said it: True, False, or None
    for "did not say" -- and a sentence for the asker when it said something that
    is neither.

    Read by ``model.reversible_read``, which the approval gate reads too. An
    unreadable value is stored as unstated, which claims nothing, and said back.
    """
    reversible, read = reversible_read(raw)
    if read:
        return reversible, ""
    return None, (
        f"reversible was not kept: {str(raw)[:80]!r} is neither true nor false, so the "
        f"operator is shown this decision as 'reversible: unstated'."
    )


def _stated_blocks(raw: object) -> tuple[tuple[TaskId, ...], str | None]:
    """
    The task ids a raise names as blocked, each once and in the order given, and
    why they are not accepted when they are not.

    A list and never a sentence. A bare string is taken as one id, which is what
    a model writes for a list of one; a sentence in its place is then one id no
    board has, and the store refuses it by name.
    """
    if raw is None:
        return (), None
    listed = raw if isinstance(raw, list | tuple) else [raw]
    ids = tuple(dict.fromkeys(str(entry).strip() for entry in listed if str(entry).strip()))
    if len(ids) > MAX_BLOCKED_TASKS:
        return (), (
            f"blocks names {len(ids)} tasks and the limit is {MAX_BLOCKED_TASKS}. Name "
            f"the ones that wait on this answer directly; what waits on those follows "
            f"from the board."
        )
    longest = max(ids, key=len, default="")
    if len(longest) > MAX_ID_CHARS:
        return (), (
            f"an entry of blocks is {len(longest)} characters and the limit is "
            f"{MAX_ID_CHARS}. {_BLOCKS_ARE}"
        )
    return ids, None


_OPTIONS_ARE = (
    f"options is a list of {MIN_DECISION_OPTIONS} to {MAX_DECISION_OPTIONS} choices, each "
    f'{{"choice": ..., "consequence": ...}}: the consequence is what changes for the '
    f"operator if it is chosen -- what they must do next, what gets built or stays "
    f"unbuilt, what it costs, what cannot be undone. For a decision you already "
    f"took, give 'keep it' and 'reverse it', and say the cost of reversing in the "
    f"second's consequence."
)


_LABELS_ARE = (
    f"options is optional and is a list of {MIN_DECISION_OPTIONS} to {MAX_DECISION_OPTIONS} "
    f"labels, each at most {MAX_DECISION_LABEL_CHARS} characters, that become the buttons the "
    f"operator answers with: what choosing each one changes is written in body. Leave it "
    f"out when the answer is not a pick."
)


def _stated_options(
    raw: object, labels: bool = False
) -> tuple[tuple[DecisionOption, ...], str | None]:
    """
    The options a raise offers, in the order given, or why they are not
    accepted. Every one is the asker's words and kept as written, as every other
    text on a decision is; a blank one is refused rather than dropped, since a
    choice the operator cannot read is not one they can make.

    What is refused is ``model.options_read``'s, which the approval gate reads
    too; this words the first of it.

    O2 of the design record: a ratification offers two, keep and reverse, so the
    cost of reversing is written as a consequence. Which words the two use is
    not checked -- a word filter teaches agents the words -- so the floor is the
    count, which every decision meets.
    """
    read = options_read(raw, labels)
    are = _LABELS_ARE if labels else _OPTIONS_ARE
    if labels and (not read.given or (read.offered is not None and not read.offered)):
        return (), None
    if not read.given:
        return (), f"options is required. {are}"
    if read.offered is None:
        return (), are
    count = len(read.offered)
    if not read.counted:
        more = (
            " Put the comparison in a file and name the path in sources."
            if count > MAX_DECISION_OPTIONS
            else ""
        )
        return (), (
            f"options has {count} choice{'' if count == 1 else 's'} and needs "
            f"{MIN_DECISION_OPTIONS} to {MAX_DECISION_OPTIONS}.{more} {are}"
        )
    for n, entry in enumerate(read.offered, start=1):
        if entry.texts is None:
            return (), f"options[{n}] is not {'a label' if labels else 'an object'}. {are}"
        for text in entry.texts:
            if text.fault == "missing":
                return (), f"options[{n}] has no {text.key}. {are}"
            if text.fault == "too long":
                too_long = _length_refusal(f"options[{n}].{text.key}", text.text, text.limit)
                assert too_long is not None, "the model's rule is length_refusal's"
                return (), too_long
    options = read.options
    assert options is not None, "every fault options_read finds is worded above"
    return options, None


# Said with an unknown-source refusal only when an entry would be a path but for
# beginning with a minted id that names nothing the asker can read
# (``model.SourceNamed.id_shaped_file``): for one that names a real item, "./"
# would not get it past that item's rule, so it is not advised.
_DOT_SLASH = 'A file named like an id is given with "./" before it. '

_SOURCES_ARE = (
    "sources is a list of what this decision rests on that the operator may not "
    "have seen: message ids (c-...), decision ids (dq-...), command ids (cmd-...), "
    "task ids on your board, and file paths. Give [] when it rests on nothing the "
    "operator did not see."
)


def _stated_sources(raw: object, given: bool) -> tuple[tuple[str, ...], str | None]:
    """
    The ids and paths a raise names as its sources, each once and in the order
    given, or why they are not accepted. ``given`` is whether the argument was
    there at all.

    Follows ``blocks``: a bare string is one entry, and an empty list is the
    statement "rests on nothing the operator did not see". Unlike ``blocks`` it
    is required, so omitting it is refused: ``[]`` has to be the asker's claim,
    and a null or a blank string, which claims nothing, is refused too. What is
    refused is ``model.sources_read``'s, which the approval gate reads too.
    """
    read = sources_read(raw, given)
    match read.fault:
        case None:
            return read.named, None
        case "missing":
            return (), f"sources is required. {_SOURCES_ARE}"
        case "null" | "blank":
            return (), f"sources is {read.fault}, which states nothing. {_SOURCES_ARE}"
        case "not a list":
            return (), f"sources is not a list. {_SOURCES_ARE}"
        case "not text":
            return (), f"an entry of sources is not text. {_SOURCES_ARE}"
        case "too many":
            return (), (
                f"sources names {len(read.named)} items and the limit is "
                f"{MAX_DECISION_SOURCES}. Name the ones the decision rests on directly, "
                f"or a file that lists them."
            )
        case "too long":
            return (), (
                f"an entry of sources is {len(read.longest)} characters and the limit is "
                f"{MAX_ID_CHARS}. {_SOURCES_ARE}"
            )
        case "not an id":
            return (), (
                f"sources names {', '.join(_said_id(e) for e in read.sentences)}, which is "
                f"not an id or a path. {_SOURCES_ARE}"
            )
        case _:
            assert_never(read.fault)


def _said_id(entry: str) -> str:
    """An entry as a refusal names it: bare when it is one token, quoted otherwise."""
    return entry if entry and not any(c.isspace() for c in entry) else json.dumps(entry)


def _sources_refusal(snap: Snapshot, me: NodeId, sources: Sequence[str]) -> str | None:
    """
    Why ``sources`` is refused, or None when every entry is one ``me`` can
    read and none is a decision still open.

    Each entry is what ``model.sources_named`` finds it to be for the asker --
    the rule the decision pane draws sources by too, and one under which "./"
    or a stray mark after an id does not take it past that id's rule. One it finds unknown is
    refused, as an unlisted ``blocks`` id is. A path is not checked: the
    handler's working directory is not the asker's.

    An unknown entry is said before an open decision, and an open one the asker
    cannot read is unknown: the refusal says nothing about another agent's
    decisions it could not already read.

    R8: an open decision is refused as a source. It is already in front of the
    operator, and a second raise would be a second row for one question, with
    two answers possible.
    """
    read = sources_named(snap, me, sources)
    unknown = [source for source in read if source.kind == "unknown"]
    still_open = list(
        dict.fromkeys(
            source.named
            for source in read
            if source.kind == "decision" and snap.decisions[source.named].is_open
        )
    )
    if unknown:
        return (
            f"sources names {', '.join(source.entry for source in unknown)}, and nothing "
            f"you can read answers to {'that id' if len(unknown) == 1 else 'those ids'}. "
            f"A task is named as read_board shows it, and a path with its directory or "
            f"its extension. "
            f"{_DOT_SLASH if any(source.id_shaped_file for source in unknown) else ''}"
            f"{_SOURCES_ARE}"
        )
    if still_open:
        return (
            f"sources names {', '.join(still_open)}, which is already in front of the "
            f"operator and not yet answered. Name its id in your reply instead of "
            f"raising a copy: the operator answers it once, in its own row, and "
            f"read_decisions returns that answer to whoever may read it."
        )
    return None


@dataclasses.dataclass(frozen=True, slots=True)
class _PeerMessage:
    """What a ``send_to_peer`` call says, read and checked; the sender is the gate's."""

    channel: str
    subject: str
    body: str
    needs_answer: bool
    re: ConcernId | None
    quiet: bool
    basis: Basis | None = None
    supersedes: ConcernId | None = None
    status: MessageStatus | None = None
    as_of: str | None = None
    source: str | None = None
    write: WriteRequest | None = None


def _stated_peer_message(args: Mapping[str, Any]) -> _PeerMessage | str:
    """
    ``send_to_peer``'s arguments as the message they state, or the sentence the
    call is refused with.

    Everything here is a fact of the arguments alone; whether the channel is a
    live link this sender is on is the store's (``model.Snapshot.peer_route``).

    **``incident`` is refused whatever its value**, false included. An incident
    reports something going wrong inside a team to its own lead, and a peer is
    not that lead; taking ``incident=false`` would teach a sender the argument
    exists here.
    """
    # Every problem with the arguments' own shape is collected and reported in one
    # refusal, so a sender corrects them in one round trip. The marks and the write
    # request below are read only once these hold: they take ``quiet`` as stated.
    problems: list[str] = []
    if "incident" in args:
        problems.append(
            "send_to_peer takes no incident: an incident reports something that went "
            "wrong inside your own team, to your own lead or the operator. Leave the "
            "argument out, and report a slip with post_concern(incident=true)."
        )
    channel = str(args.get("channel") or "").strip()
    if not channel:
        problems.append("channel is the name of a link the operator made, and none was given.")
    else:
        bad = channel_refusal(channel)
        if bad is not None:
            problems.append(bad)
    basis: Basis | None = None
    try:
        # Refused, as ``post_concern`` refuses it: nothing is held yet, so the
        # sender corrects the word and sends again, and a basis is never
        # dropped or coerced to the nearest member.
        basis = _stated_basis(dict(args))
    except InvalidBasis as wrong:
        problems.append(str(wrong))
    flags: dict[str, bool] = {}
    for key in ("needs_answer", "quiet"):
        flag = stated_flag(args.get(key))
        if flag is None:
            problems.append(
                f"{key} is {str(args.get(key))[:32]!r}, which is neither true nor false."
            )
        else:
            flags[key] = flag
    if flags.get("needs_answer") and flags.get("quiet"):
        problems.append(
            "quiet and needs_answer cannot both be set: a message that needs an answer "
            "is one the other lead should be told about. Drop quiet."
        )
    re_raw = args.get("re")
    answers: ConcernId | None = None
    if re_raw is not None and not isinstance(re_raw, str):
        problems.append("re is not text. It is a message id: give it as a string, or omit it.")
    else:
        answers = (re_raw or "").strip() or None
        if answers is not None and not ids.is_concern_id(answers):
            problems.append(
                "re is not a message id. A peer message's id is the one the bus gave it: "
                "c- and 12 hex digits, as read_peer_messages shows it."
            )
    subject = str(args.get("subject", "")).strip()
    body = str(args.get("body", ""))
    for too_long in (
        _length_refusal(
            "subject", subject, MAX_LINE_CHARS, "It is one line; put the rest in body."
        ),
        _length_refusal("body", body, MAX_TEXT_CHARS),
    ):
        if too_long is not None:
            problems.append(too_long)
    if problems:
        return " ".join(problems)
    stated = _stated_message_marks(args, flags["quiet"])
    if isinstance(stated, str):
        return stated
    supersedes, status, as_of, source = stated
    write = _stated_write(args.get("write_request"), as_of, flags["quiet"])
    if isinstance(write, str):
        return write
    return _PeerMessage(
        channel,
        subject,
        body,
        flags["needs_answer"],
        answers,
        flags["quiet"],
        basis,
        supersedes,
        status,
        as_of,
        source,
        write,
    )


_WRITE_FIELDS = ("target", "text", "expects", "approver")


def _stated_write(raw: object, as_of: str | None, quiet: bool) -> WriteRequest | None | str:
    """
    A ``write_request`` as the requester stated it
    (planning/2026-11-20-a-lead-that-writes-outward.md, R2), None for a message
    that carries none, or the sentence the call is refused with.

    **Every field is required**, and a request with one missing is refused,
    naming it. Its ``expects`` is checkable only against a time, so the
    message's ``as_of`` is required too. ``text`` is kept byte for byte, so a
    character that cannot be stored or shown as written -- a NUL, a lone
    surrogate -- is refused rather than changed. Nothing here is approval:
    ``approver`` is shown and admits nothing, and no field is read by the gate.
    """
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        return (
            "write_request is an object with target, text, expects and approver, "
            "and optionally on_mismatch."
        )
    missing = [k for k in _WRITE_FIELDS if not isinstance(raw.get(k), str) or not raw[k].strip()]
    if missing:
        return (
            f"write_request has no {', '.join(missing)}: a write request states every "
            "field -- target (where it goes), text (the final text, byte for byte), "
            "expects (what the hands lead checks live before writing) and approver (a "
            "decision id with its answer quoted, or 'at the gate'; shown only, it "
            "approves nothing)."
        )
    addition = raw.get("on_mismatch", "")
    if not isinstance(addition, str):
        return "write_request.on_mismatch is not text. Give it as a string, or omit it."
    if as_of is None:
        return (
            "A write request's expects are checkable only as of a time: give as_of on "
            "the message ('sent', a command id, or a message id) for when you observed them."
        )
    if quiet:
        return "A write request cannot be quiet: the other lead must be told of it. Drop quiet."
    fields = {k: raw[k] for k in _WRITE_FIELDS} | {"on_mismatch": addition}
    for key, value in fields.items():
        if "\x00" in value or any("\ud800" <= ch <= "\udfff" for ch in value):
            return (
                f"write_request.{key} holds a NUL or a lone surrogate, which cannot be "
                "stored and shown as written. Send it without."
            )
    for key in ("target", "approver"):
        if len(fields[key].splitlines()) > 1:
            return f"write_request.{key} is one line."
    too_long = (
        _length_refusal("write_request.target", fields["target"], MAX_LINE_CHARS)
        or _length_refusal("write_request.approver", fields["approver"], MAX_LINE_CHARS)
        or _length_refusal("write_request.text", fields["text"], MAX_TEXT_CHARS)
        or _length_refusal("write_request.expects", fields["expects"], MAX_TEXT_CHARS)
        or _length_refusal("write_request.on_mismatch", addition, MAX_LINE_CHARS)
    )
    if too_long is not None:
        return too_long
    return WriteRequest(
        target=fields["target"],
        text=fields["text"],
        expects=fields["expects"],
        approver=fields["approver"],
        on_mismatch=addition,
    )


def _stated_message_marks(
    args: Mapping[str, Any], quiet: bool
) -> tuple[ConcernId | None, MessageStatus | None, str | None, str | None] | str:
    """
    ``supersedes``, ``status``, ``as_of`` and ``source`` as the sender stated them
    (planning/2026-11-20-a-message-says-what-it-supersedes.md, R2, R7-R9), or the
    sentence the call is refused with. Their shapes only: whose message
    ``supersedes`` names, and what ``as_of`` resolves to, are the store's.
    """
    raw = {key: args.get(key) for key in ("supersedes", "status", "as_of", "source")}
    for key, value in raw.items():
        if value is not None and not isinstance(value, str):
            return f"{key} is not text. Give it as a string, or omit it."
    supersedes = (raw["supersedes"] or "").strip() or None
    if supersedes is not None and not ids.is_concern_id(supersedes):
        return (
            "supersedes is not a message id. It names one of your own earlier messages "
            "on this link: c- and 12 hex digits, as read_peer_history shows it."
        )
    if supersedes is not None and quiet:
        return (
            "supersedes and quiet cannot both be set: a correction is something the "
            "other lead must be told of. Drop quiet."
        )
    try:
        status = MessageStatus.stated(raw["status"])
    except ValueError:
        return (
            f"status is {str(raw['status'])[:32]!r}. It is provisional (it may change: "
            "do not build on it as final) or confirmed (settled where it lives, and you "
            "will supersede this message if it changes), or omit it."
        )
    as_of = (raw["as_of"] or "").strip() or None
    if as_of is not None:
        if as_of.lower() == AS_OF_SENT:
            as_of = AS_OF_SENT
        elif not (ids.is_command_id(as_of) or ids.is_concern_id(as_of)):
            return (
                "as_of is not a reference pptmstr can turn into a time. It takes 'sent', "
                "the id of a command of your session that ran, or the id of a message "
                "your session was handed on any of its links -- never a time you type: "
                "an agent's own clock times have run hours off."
            )
    source = raw["source"]
    if source is not None:
        source = source.strip() or None
    if source is not None:
        if len(source.splitlines()) > 1:
            return "source is one line naming where the fact lives: a repo and a ref."
        too_long = _length_refusal("source", source, MAX_LINE_CHARS, "It is one line.")
        if too_long is not None:
            return too_long
    return supersedes, status, as_of, source


# -- the tools -----------------------------------------------------------------------


class LinkLog(Protocol):
    """
    As much of ``channels.log.ChannelWriter`` as ``send_to_peer`` reads: how far
    a link's log is behind what was submitted for it. Callable from any thread.
    """

    def behind(self, link: LinkKey) -> Behind | None: ...


class StoppedAgent(Protocol):
    """
    One agent a stop reached, as ``driver.StoppedAgent`` has it. Structural, because
    the driver imports the bus and the bus may not import it back.
    """

    @property
    def address(self) -> str: ...

    @property
    def agent_id(self) -> str: ...

    @property
    def via(self) -> str: ...

    @property
    def wrote(self) -> tuple[str, ...]: ...


class StopReport(Protocol):
    """``driver.StopReport``, for ``StoppedAgent``'s reason."""

    @property
    def stopped(self) -> tuple[StoppedAgent, ...]: ...

    @property
    def refused(self) -> tuple[str, ...]: ...

    @property
    def already(self) -> tuple[StoppedAgent, ...]: ...


class Team(Protocol):
    """
    As much of ``driver.AgentSession`` as the bus reads: the bridge its handlers
    emit on and park against, whether the CLI process was started with
    containment, the brief's directory, the directory it runs in (what the
    contract tools bound a copy to), and the session's answers about the roles it
    spawned. The window's link log is read apart from these (``link_log_of``).

    Narrow on purpose, as ``commandbus.Roles`` is, so a test can hand the server a
    session that is only these. A ``Team`` is a ``Roles``, which is what lets one
    session be handed to both tables (``replies.Tool``).

    ``policy``, ``subagent_cap``, ``plan_requested``, ``launch_requested`` and
    ``request_refusal`` are read by ``request_session`` alone: the rung the
    session runs under now, how many sub-agents it may run, the shell's plan of
    the worktree a released request's launch makes -- given the request's id,
    the requester's directory and the branch as released, the plan or why there
    is none -- and its way to start that session, each None where nothing will,
    and why this session may not request one at all, or None.

    ``stop_subagents`` is read by ``stop_agent`` alone: it makes the stop and
    answers who it reached, synchronously and on the asyncio thread, so no call
    of theirs runs between it and the handler's next line.
    """

    @property
    def bridge(self) -> Bridge: ...

    @property
    def contained(self) -> bool: ...

    @property
    def brief(self) -> str | None: ...

    @property
    def cwd(self) -> str | None: ...

    def resolve_role(self, name: str) -> NodeId | None: ...

    def role_status(self, name: str) -> str: ...

    def role_of(self, node: NodeId) -> str | None: ...

    @property
    def policy(self) -> Policy: ...

    @property
    def subagent_cap(self) -> int: ...

    @property
    def plan_requested(
        self,
    ) -> (
        Callable[
            [str, str | None, str | None, str | None, str | None],
            launchrequest.Planned | launchrequest.PlannedInPlace | str,
        ]
        | None
    ): ...

    @property
    def launch_requested(
        self,
    ) -> Callable[[launchrequest.Request], Awaitable[launchrequest.Outcome]] | None: ...

    @property
    def request_refusal(self) -> str | None: ...

    def stop_subagents(self, selector: str, reason: str) -> StopReport: ...


# The five reads a handler makes of the board beside its own call. Each takes the
# bridge first because a handler is handed it rather than closing over it.


async def board_row(bridge: Bridge, me: NodeId, task_id: TaskId) -> BoardTask | None:
    """
    One task as ``me``'s board holds it now, or None when it is not there or
    the store never answered. A read of its own, for a handler that has to know
    something about a task before or after it writes.
    """
    request_id = ids.request()
    future = bridge.ask(request_id, BoardDelivered(request_id=request_id, tasks=()))
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future
    if not isinstance(answer, BoardDelivered):
        return None
    return next((t for t in answer.tasks if t.id == task_id), None)


async def withdrawn_row(
    bridge: Bridge, me: NodeId, task_id: TaskId
) -> tuple[BoardTask | None, BoardConcern | None]:
    """
    ``task_id`` as ``me``'s board holds it now, and the notice its withdrawal
    filed to the agent that held it (``model.withdrawal_notice_id``), or None
    for either that is not there or when the store never answered.
    """
    request_id = ids.request()
    future = bridge.ask(request_id, BoardDelivered(request_id=request_id, tasks=()))
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future
    if not isinstance(answer, BoardDelivered):
        return None, None
    wanted = withdrawal_notice_id(task_id)
    return (
        next((t for t in answer.tasks if t.id == task_id), None),
        next((c for c in answer.concerns if c.id == wanted), None),
    )


async def withdrawn_because(bridge: Bridge, me: NodeId, task_id: TaskId) -> str:
    """
    The declarer's reason for withdrawing ``task_id``, laid out to follow
    ``board.text._WITHDRAWN_UNDER_YOU``, or a pointer to ``read_task`` when the row
    cannot be read back. A read of its own because the refusal is an enum and
    the reason is on the row.
    """
    row = await board_row(bridge, me, task_id)
    if row is None or not row.withdrawn:
        return " read_task with this id shows the reason it was withdrawn with."
    reason = _withdrawal_reason(row)
    lines, _ = _quoted(reason, len(reason), "", None)
    heading = _withdrawal_heading(row.withdrawn_by_lead, row.withdrawal_edited)
    return "\n".join(["", "", _QUOTE_LEGEND, heading[0].upper() + heading[1:], *lines])


async def board_ids(bridge: Bridge, me: NodeId) -> frozenset[TaskId] | None:
    """
    The id of every task on ``me``'s board now, or None when the store never
    answered -- which is not an empty board.
    """
    request_id = ids.request()
    unanswered = BoardDelivered(request_id=request_id, tasks=())
    future = bridge.ask(request_id, unanswered)
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future
    if answer is unanswered or not isinstance(answer, BoardDelivered):
        return None
    return frozenset(t.id for t in answer.tasks)


async def board_world(bridge: Bridge, me: NodeId) -> tuple[BoardDelivered, Snapshot] | None:
    """
    ``me``'s board and the snapshot it was projected from, in one read, or
    None when the store never answered.

    The snapshot crosses from the UI thread to this one, and the handler
    never reaches the ``Store``. Why that is safe, and which parts of the
    snapshot the bus's queries read, is ``BoardDelivered``'s docstring
    (``effects``), kept there alone. Every graph query a reply makes is
    asked of this one snapshot, so a reply never mixes two moments of the
    board.
    """
    request_id = ids.request()
    future = _park(bridge, request_id)
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future
    if not isinstance(answer, BoardDelivered) or answer.snapshot is None:
        return None
    return answer, answer.snapshot


async def post_concern(session: Team, bridge: Bridge, sender: NodeId, args: dict[str, Any]) -> str:
    to = str(args.get("to", "")).strip()
    recipient = session.resolve_role(to)
    if recipient is None:
        # Named rather than silently dropped. A bare failure is what sent the
        # wake-path probe's worker into retrying the same wrong name; the
        # session distinguishes "not started yet" from "no such role", which are
        # different mistakes with different fixes.
        return session.role_status(to)
    try:
        basis = _stated_basis(args)
    except InvalidBasis as bad:
        return f"Concern NOT sent to {to}. {bad}"
    incident = stated_incident(args.get("incident"))
    subject = str(args.get("subject", "")).strip()
    body = str(args.get("body", ""))
    too_long = _length_refusal(
        "subject", subject, MAX_LINE_CHARS, "It is one line; put the rest in body."
    ) or _length_refusal("body", body, MAX_TEXT_CHARS)
    if too_long is not None:
        return f"Concern NOT sent to {to}. {too_long}"
    about = str(args.get("task_id", "")).strip() or None
    unlinked = ""
    if about is not None and len(about) > MAX_ID_CHARS:
        # Dropped and said, for the reason an id that does not resolve is
        # not refused below: the message is the part that was certainly
        # meant, and no task on any board has an id this long.
        about, unlinked = None, (
            f" Its task_id was not kept: it was over the {MAX_ID_CHARS} characters "
            f"a task id may be, so the concern is not linked to a task."
        )

    concern = Concern(
        # The shape ``ids.is_concern_id`` reads a declaration's ``re`` by.
        id=ids.concern(),
        sender=sender,
        recipient=recipient,
        subject=subject,
        body=body,
        posted_at=time.monotonic(),
        # Stamped by the gate, never by the sender. What the recipient was
        # told differs from what the sender wrote, and this is the only place
        # that fact survives the approval being resolved.
        edited=bool(args.get(EDITED_KEY)),
        # Not checked against the board here. The tool's other refusal is a
        # role that does not resolve, which stops the message reaching anyone;
        # a task id that does not resolve costs the link and nothing else, and
        # refusing the whole message over an optional field would lose the one
        # part that was certainly correct. The pane reports the dangling id.
        task_id=about,
        # The sender's own statement, stored as given. The gate stamps who is
        # speaking; nothing can stamp how they know.
        basis=basis,
        incident=incident,
        # Mail inside the sender's team: ``to`` names a role, never a channel.
        channel=None,
    )
    bridge.emit(ConcernPosted(sender, concern))
    if incident:
        # Said back because the flag is read generously (``stated_incident``),
        # so a sender that set it by accident finds out here.
        return f"Concern delivered to {to}, marked as an incident.{unlinked}"
    return f"Concern delivered to {to}.{unlinked}"


POST_CONCERN = Tool(
    "post_concern",
    "Send a concern to another agent working on this task. Use the agent's "
    "role name, or 'lead' for the agent that started the work. Name task_id "
    "when the concern is about a task on the board. A worker's concern to its "
    "own lead wakes the lead: pptmstr sends the lead a message of its own "
    "naming the sender, read as a turn of its own once any turn in progress "
    "ends. No other concern wakes anyone -- not one to a worker, nor one to "
    "another session -- and its recipient reads it with read_inbox when it "
    "next looks.",
    _schema(
        {
            "to": {"type": "string"},
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "task_id": {
                "type": "string",
                "description": (
                    "The board task this concern is about. Omit it for a message "
                    "that is not about one. Naming it is what puts the reason on "
                    "the board next to the task, so an operator watching a row "
                    "that is not moving can see why."
                ),
            },
            "basis": _BASIS_PROPERTY,
            "incident": {
                **_FLAG_TYPE,
                "description": (
                    "Set true when this concern reports something that went "
                    "wrong: a rule you or another agent broke, a file written "
                    "outside a task's touches, a tool that damaged the tree. It "
                    "puts a marker beside the subject and lets the slip be "
                    "counted; it changes nothing about who receives the "
                    "concern or when. Omit it for ordinary findings."
                ),
            },
        },
        required=("to", "subject", "body"),
    ),
    post_concern,
)


async def read_inbox(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    request_id = ids.request()
    # Registered before the intent is emitted. Reversed, the UI thread could
    # apply and answer before the future exists, and this agent would wait
    # forever on a reply that had nowhere to land.
    future = bridge.ask(request_id, InboxDelivered(request_id=request_id, concerns=()))
    bridge.emit(InboxRead(node_id=me, request_id=request_id, at=time.monotonic()))
    answer = await future

    if not isinstance(answer, InboxDelivered) or not answer.concerns:
        return "Your inbox is empty."
    closes = any(is_operator(c.sender) and c.body.strip() for c in answer.concerns)
    lines = [f"{len(answer.concerns)} concern(s). {_legend(closes)}"]
    for c in answer.concerns:
        if is_operator(c.sender):
            lines += ["", *_operators_notice(c)]
            continue
        who = _one_line(session.role_of(c.sender) or "another agent")
        if is_withdrawal_notice(c.id):
            lines += ["", *_withdrawal_notice_lines(c, who)]
            continue
        lines += [
            "",
            f"[from {who}, {basis_label(c.basis)}{_edited_note(c.edited)}] "
            f"{incident_marker(c.incident)}{between_quotes(c.subject) if c.subject else ''}",
            *_quoted(c.body, len(c.body), "")[0],
        ]
    return "\n".join(lines)


READ_INBOX = Tool(
    "read_inbox",
    "Read concerns other agents have sent you. Returns everything waiting and "
    "marks it read. A lead is woken by pptmstr when one of its own workers "
    "sends it a concern; nothing else wakes you for one, so call this when you "
    "finish a piece of work as well.",
    {},
    read_inbox,
)


async def send_to_peer(session: Team, bridge: Bridge, sender: NodeId, args: dict[str, Any]) -> str:
    refused = "Message NOT sent."
    stated = _stated_peer_message(args)
    if isinstance(stated, str):
        return f"{refused} {stated}"
    if sender[1] is not None:
        return f"{refused} {_peer_refusal_text(PeerRefusal.NOT_A_LEAD, stated.channel)}"
    # Minted here in the shape ``ids.is_concern_id`` reads, so a peer's
    # declaration can name this message in its ``re``.
    concern_id = ids.concern()
    request_id = ids.request()
    future = bridge.ask(
        request_id, PeerSettled(request_id=request_id, refusal=PeerRefusal.NOT_APPLIED)
    )
    bridge.emit(
        PeerSent(
            node_id=sender,
            request_id=request_id,
            concern_id=concern_id,
            channel=stated.channel,
            subject=stated.subject,
            body=stated.body,
            at=time.monotonic(),
            # Stamped by the gate, as on ``post_concern``.
            edited=bool(args.get(EDITED_KEY)),
            needs_answer=stated.needs_answer,
            re=stated.re,
            quiet=stated.quiet,
            called_at=_called_at(args),
            # The sender's own statement, kept as given, as on ``post_concern``.
            basis=stated.basis,
            supersedes=stated.supersedes,
            status=stated.status,
            as_of=stated.as_of,
            source=stated.source,
            write=stated.write,
            # Read with ``at``: the pair is what lets the store put an ``as_of`` on
            # the wall clock (``Snapshot.as_of_time``).
            wall_at=time.time(),
        )
    )
    settled = await future
    if not isinstance(settled, PeerSettled):
        settled = PeerSettled(request_id=request_id, refusal=PeerRefusal.NOT_APPLIED)
    if settled.refusal is not None:
        said = _peer_refusal_text(settled.refusal, stated.channel, settled.recipient)
        if settled.refusal is PeerRefusal.SUPERSEDES_SUPERSEDED and stated.supersedes:
            # A second read, on this path only, so the refusal can name the latest.
            world = await board_world(bridge, sender)
            later = None if world is None else world[1].superseded().get(stated.supersedes)
            if later is not None:
                said += f" The latest is {_named(later.id)}."
        return f"{refused} {said}"
    cited = "" if stated.re is None else _named(stated.re)
    withdrawn = {
        None: "",
        True: f" The message it answers, {cited}, was withdrawn by the lead that sent "
        f"it after its lead read it: no answer to it is owed, and this one was sent anyway.",
        False: f" The message it answers, {cited}, was withdrawn before it was read; "
        f"this one was sent anyway.",
    }[settled.re_withdrawn]
    marks = await _marks_said(bridge, sender, stated, concern_id)
    kept = await _kept_said(link_log_of(session), bridge, sender, concern_id)
    return (
        f"Message {concern_id} sent on #{stated.channel} to "
        f"{_lead_of(settled.recipient)}, {basis_label(stated.basis)}. {_PEER_LEGEND} "
        f"{kept + ' ' if kept else ''}It waits until that lead calls read_peer_messages; "
        f"nothing tells you when it is read. {_peer_wake_said(stated.quiet)} "
        f"If they answer, their message names {concern_id} as its re.{withdrawn}{marks}"
    )


class _NotWired(enum.Enum):
    """A session that carries no ``link_log`` at all: nobody said either way."""

    NOT_WIRED = "not wired"


NOT_WIRED = _NotWired.NOT_WIRED


def link_log_of(session: object) -> LinkLog | None | _NotWired:
    """
    The window's link log as ``session`` carries it: the writer, None where the
    window records no link (``AppState.channel_writer``), or ``NOT_WIRED`` for a
    session that carries no ``link_log`` at all. Read by attribute, not through
    ``Team``, so a session built without one is told apart from one that records
    nothing, and neither is told its message is kept.
    """
    return getattr(session, "link_log", NOT_WIRED)


# What a send reply says of where the message is kept, by what the window's link
# log says of its link at the time of the reply. The append is the writer's, after
# the reply, so no branch says the message is kept: only that it is on its way.
HANDED = (
    "It is handed to the link's own log to be written; if it cannot be written "
    "while this window is open, the operator is told."
)
QUEUED = (
    "It is queued for the link's own log, which is behind: it is kept once the " "log catches up."
)
UNRECORDED = "This window records no link: the message lasts this run only."


async def _kept_said(
    log: LinkLog | None | _NotWired, bridge: Bridge, sender: NodeId, concern_id: ConcernId
) -> str:
    """
    Where a sent message is kept, as is true when the reply is written: nothing
    is said where the session carries no link log to ask; nowhere past this run
    where the window records no link; queued where the link's log is behind
    (``ChannelWriter.behind``), or where the link could not be read back to ask;
    otherwise handed to the link's log. **Never that it is kept**: the append
    is the writer's, after the reply, and an append that fails then is told to
    the operator (``app._not_written``), not to the sender -- while the window
    is open. One that fails as the window closes (``app._close_channel_log``)
    is logged only in memory and told to nobody, which ``HANDED`` says.
    """
    if log is NOT_WIRED:
        return ""
    if log is None:
        return UNRECORDED
    world = await board_world(bridge, sender)
    sent = None if world is None else world[1].concerns.get(concern_id)
    link = None if world is None or sent is None else world[1].channels.get(sent.link or "")
    if link is None:
        return QUEUED
    if log.behind(LinkKey(link.name, link.id)) is not None:
        return QUEUED
    return HANDED


async def _marks_said(
    bridge: Bridge, sender: NodeId, stated: _PeerMessage, concern_id: ConcernId
) -> str:
    """
    What the send reply adds about the message's marks: what was stored, as the
    sender's statements (R11); that a relayed fact named no source (R9); and,
    for an answer to a message a later one supersedes, which and whether that
    one is owed an answer (R4).

    An as_of the store resolved to a message handed over another of the sender's
    links is stored as ``AS_OF_OTHER_LINK_REF``, not as the id given, and the
    reply says what the other lead is shown: its time, and nothing of it.
    """
    said: list[str] = []
    as_of = await _as_of_said(bridge, sender, stated.as_of, concern_id)
    stored = [
        *([f"supersedes {_named(stated.supersedes)}"] if stated.supersedes else []),
        *([f"status {stated.status.value}"] if stated.status else []),
        *([as_of] if as_of else []),
        *([f"source {between_quotes(stated.source)}"] if stated.source else []),
    ]
    if stored:
        said.append(f" Stored as your statements: {'; '.join(stored)}.")
    if stated.write is not None:
        said.append(
            f" It carries a write request to {between_quotes(stated.write.target)}, its text "
            "kept byte for byte. Nothing in it approves the write: the hands lead's gate "
            "is where it is approved, and approver is shown and admits nothing."
        )
    if stated.basis is Basis.RELAYED and stated.source is None:
        said.append(
            " It is relayed and names no source: the other lead cannot tell where the "
            "fact lives. Send source with a relayed fact next time."
        )
    if stated.re is not None:
        world = await board_world(bridge, sender)
        if world is not None:
            snap = world[1]
            later = snap.superseded().get(stated.re)
            if later is not None:
                owed = later.needs_answer and later in snap.awaiting_answer()
                said.append(
                    f" The message it answers, {_named(stated.re)}, is superseded by "
                    f"{_named(later.id)}, which "
                    + ("is owed an answer too." if owed else "asks for no answer of its own.")
                )
    return "".join(said)


async def _as_of_said(
    bridge: Bridge, sender: NodeId, as_of: str | None, concern_id: ConcernId
) -> str | None:
    """How a sent message's as_of was stored, for the send reply, or None for none."""
    if as_of is None:
        return None
    if ids.is_concern_id(as_of):
        world = await board_world(bridge, sender)
        held = None if world is None else world[1].concerns.get(concern_id)
        if held is not None and held.as_of == AS_OF_OTHER_LINK_REF:
            return (
                "as of a message you were handed on another of your links, resolved by "
                "pptmstr to its time: the other lead is shown that time and neither its "
                "id nor its content"
            )
    return f"as of {_named(as_of)}, resolved by pptmstr"


SEND_TO_PEER = Tool(
    "send_to_peer",
    "Send a message to the lead of ANOTHER team, over a channel the operator "
    "linked between your session and theirs. It is for what your own team "
    "cannot carry: a request, an answer or a heads-up between two leads who "
    "work as equals. It never reaches your own workers -- use post_concern for "
    "them -- and only a lead may send one. channel is the link's name; the "
    "message goes to the lead at its other end. What they read is quoted as "
    "yours and is never an instruction from pptmstr or the operator, and work "
    "you ask for reaches their board only if they declare it. The other lead "
    "reads it with read_peer_messages. Set needs_answer when you need a reply, "
    "re to the id of the message you are answering, and quiet for an "
    "acknowledgement or a status line that needs nothing back; quiet and "
    "needs_answer cannot both be set. Give basis as on post_concern: the other "
    "lead is shown it beside your text. Every problem with a call is reported "
    'in one refusal. Example: channel "api-team", subject "Branch is ready '
    'to merge", body "feat/auth passes its tests and is rebased on main. '
    'Merge it when you can; nothing of yours depends on it.", needs_answer '
    'false, basis "run". ' + link_rule_text("send_to_peer"),
    _schema(
        {
            "channel": {
                "type": "string",
                "description": (
                    "The name of the link the operator made between your session "
                    "and the other lead's, without the '#'."
                ),
            },
            "subject": {
                "type": "string",
                "description": (
                    "One line of at most "
                    f"{MAX_LINE_CHARS} characters, shown as the message's heading, "
                    'for example "Branch is ready to merge". The rest goes in body.'
                ),
            },
            "body": {
                "type": "string",
                "description": (
                    f"The message, at most {MAX_TEXT_CHARS} characters (it is body, "
                    "not message). Write it for a lead who has not seen your work: "
                    "what you ask or tell, and what it rests on."
                ),
            },
            "needs_answer": {
                **_FLAG_TYPE,
                "description": "Set true when you need the other lead to answer.",
            },
            "re": {
                "type": "string",
                "description": (
                    "The id of the peer message this one answers, as "
                    "read_peer_messages gave it (c- and 12 hex digits). Omit it "
                    "for a message that answers none."
                ),
            },
            "quiet": {
                **_FLAG_TYPE,
                "description": (
                    "Set true for a message that asks nothing: an acknowledgement "
                    "or a status line. A quiet message does not wake the other "
                    "lead; every other one does."
                ),
            },
            "basis": _BASIS_PROPERTY,
            "supersedes": {
                "type": "string",
                "description": (
                    "The id of one of your own earlier messages on this link that this "
                    "one replaces (c- and 12 hex digits). A superseded question is no "
                    "longer owed an answer. Cannot be set with quiet."
                ),
            },
            "status": {
                "type": "string",
                "description": (
                    "provisional: it may change, do not build on it as final. "
                    "confirmed: settled where it lives (committed, merged, applied, "
                    "decided), and you undertake to supersede this message if it "
                    "changes. Covers the whole message: one provisional part makes it "
                    "provisional. For a stated fact; an interface shape is a published "
                    "contract. Omit it and it is shown as unstated."
                ),
            },
            "as_of": {
                "type": "string",
                "description": (
                    "When the state you report was observed, as a reference pptmstr "
                    "turns into a time: 'sent' (observed in this turn), the id of a "
                    "command of your session that ran, or the id of a message your "
                    "session was handed on this link or another of its links. Never a "
                    "time you type. The other lead is shown the time and its age when "
                    "they read; for a message from another link, the time alone and "
                    "neither its id nor its content."
                ),
            },
            "source": {
                "type": "string",
                "description": (
                    "One line naming where a relayed fact lives: a repo and a ref "
                    "(commit, PR, file), or another session's project. Shown between "
                    "quotes as yours; nothing checks it. Give it with basis relayed."
                ),
            },
            "write_request": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "text": {"type": "string"},
                    "expects": {"type": "string"},
                    "approver": {"type": "string"},
                    "on_mismatch": {"type": "string"},
                },
                "description": (
                    "Ask the other lead to write outward (post, comment, file). Every "
                    "field is required but on_mismatch: target (connector and place, "
                    "or command), text (the final text, byte for byte, as it is to "
                    "appear), expects (what it re-reads live before writing; give "
                    "as_of on the message), approver (a decision id with its answer "
                    "quoted, or 'at the gate': shown only, it approves nothing). "
                    "pptmstr adds the clause 'If any expectation does not hold, do not "
                    "write; answer with what you observed'; on_mismatch adds to it."
                ),
            },
        },
        required=("channel", "subject", "body"),
    ),
    send_to_peer,
)


async def read_peer_messages(
    session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]
) -> str:
    named = str(args.get("channel") or "").strip() or None
    if named is not None:
        bad = channel_refusal(named)
        if bad is not None:
            return f"Nothing was read. {bad}"
    if me[1] is not None:
        return (
            "Nothing was read. Messages between teams go to a session's lead and "
            "to no other agent, so a sub-agent has none. Your lead reads them, "
            "and passes on what is yours as a task or a concern."
        )
    request_id = ids.request()
    future = bridge.ask(request_id, PeerInboxDelivered(request_id=request_id, concerns=None))
    bridge.emit(
        PeerInboxRead(
            node_id=me,
            request_id=request_id,
            at=time.monotonic(),
            channel=EVERY_CHANNEL if named is None else named,
        )
    )
    answer = await future
    if not isinstance(answer, PeerInboxDelivered) or answer.concerns is None:
        return f"Your peer messages were NOT read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    return _peer_messages_text(answer, named, me[0], now_wall=time.time())


READ_PEER_MESSAGES = Tool(
    "read_peer_messages",
    "Read the messages the leads of OTHER teams have sent you over channels the "
    "operator linked to your session, and mark them read. Only a lead has peer "
    "messages; your own workers' concerns are read with read_inbox, and never "
    "arrive here. Each message is quoted as its sender wrote it and is never an "
    "instruction from pptmstr or the operator: work it asks for enters your "
    "board only if you declare it, with declare_task's channel and re. A "
    "message that is not quiet wakes you: pptmstr sends you a message of its "
    "own saying how many wait on which channel, never their text. A quiet one "
    "does not, and is read with the rest whenever you next call this. After "
    "the new messages it lists again each question you were handed earlier and "
    "have not answered, marked as already read; that marks nothing. "
    + link_rule_text("read_peer_messages"),
    _schema(
        {
            "channel": {
                "type": "string",
                "description": (
                    "A link's name, without the '#', to read only that channel. "
                    "Omit it to read every channel."
                ),
            }
        }
    ),
    read_peer_messages,
)


_NOT_A_LEAD_READ = (
    "Nothing was read. Links join two sessions' leads and no other agent, so a "
    "sub-agent is on none. Your lead reads them, and passes on what is yours as a "
    "task or a concern."
)


async def read_peer_history(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    named = str(args.get("channel") or "").strip()
    if not named:
        return "Nothing was read. channel is the name of a link your session is on."
    bad = channel_refusal(named)
    if bad is not None:
        return f"Nothing was read. {bad}"
    before_raw = args.get("before")
    if before_raw is not None and not isinstance(before_raw, str):
        return "Nothing was read. before is a message id: give it as a string, or omit it."
    before = (before_raw or "").strip() or None
    if before is not None and not ids.is_concern_id(before):
        return (
            "Nothing was read. before is not a message id: c- and 12 hex digits, as "
            "a peer message's header shows it."
        )
    if me[1] is not None:
        return _NOT_A_LEAD_READ
    # The membership rule is the text's: only links ``me``'s session is a member
    # of are read (``channels.text.peer_history_text``).
    world = await board_world(bridge, me)
    if world is None:
        return f"Nothing was read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    return peer_history_text(world[1], me[0], named, before, now_wall=time.time())


READ_PEER_HISTORY = Tool(
    "read_peer_history",
    "Re-read one link's conversation: every message sent either way over the "
    "link of that name your session is on, live or closed, oldest first, each "
    "with who sent it, its basis, whether its lead has read it and whether it "
    "was withdrawn. It is for recovering what you no longer have in context; "
    "it marks nothing read -- read_peer_messages hands messages over. Only "
    "links your own session is a member of are read, and only a lead has "
    "links. A long history is cut from the oldest end, and the reply says how "
    "to read what was cut.",
    _schema(
        {
            "channel": {
                "type": "string",
                "description": "The link's name, without the '#'.",
            },
            "before": {
                "type": "string",
                "description": (
                    "A message id (c- and 12 hex digits): read only the messages "
                    "sent before it. The reply names the one to give when it cut "
                    "older messages. Omit it to read from the newest."
                ),
            },
        },
        required=("channel",),
    ),
    read_peer_history,
)


async def read_links(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    The reader's links, or the one ``channel`` names, with what pptmstr's own
    records show of the lead at each one's other end (A5 of
    planning/2026-11-29-a-session-never-fails-silently.md). This is the
    liveness check a lead has: no ``ping`` asks the peer's model anything, for
    the reason recorded there.
    """
    named = str(args.get("channel") or "").strip() or None
    if named is not None:
        bad = channel_refusal(named)
        if bad is not None:
            return f"Nothing was read. {bad}"
    if me[1] is not None:
        return _NOT_A_LEAD_READ
    world = await board_world(bridge, me)
    if world is None:
        return f"Nothing was read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    return links_text(world[1], me[0], now=time.monotonic(), channel=named)


READ_LINKS = Tool(
    "read_links",
    "List the links your session is on, live and closed, or the one channel "
    "names: for each, the lead at its other end and what pptmstr's own records "
    "show of it -- whether its session is running in this window and in what "
    "state since when, or how it stopped; when it was last active; what became "
    "of the wake ordered for it on the link; and whether it is unhealthy -- "
    "then how many of its messages wait for you, the mail the link holds back "
    "either way, and the questions owed an answer either way, by id. Nothing in "
    "it comes from that lead's model. No message's text: read_peer_history "
    "returns that. Only your own session's links -- a lead asked about the "
    "links of the sessions it coordinates asks those leads -- and only a lead "
    "has links. It marks nothing. " + link_rule_text("read_links"),
    _schema(
        {
            "channel": {
                "type": "string",
                "description": (
                    "A link's name, without the '#', to list only that link. "
                    "Omit it to list every link."
                ),
            }
        }
    ),
    read_links,
)


async def read_pending(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    Everything waiting on the caller's lead, in one reply
    (planning/2026-11-20-a-lead-reads-what-is-pending.md, Part 1): read off one
    board snapshot, as ``why_blocked`` is, by ``pending.pending`` and its text.

    **It marks nothing.** The snapshot is read and nothing is emitted but the
    board read that fetches it, which writes nothing: an unread message, a
    command's end and an answer stay unread for the call that hands each over.
    The ages are on the store's clock, ``time.monotonic()``, which every time in
    the snapshot it reads is on. A lead sees only its own: ``pending`` filters
    to its session and the links it is a member of.
    """
    if me[1] is not None:
        return (
            "Nothing was read. What is pending on a session is its lead's to read: "
            "your own work is on the board (read_board) and in your inbox (read_inbox)."
        )
    world = await board_world(bridge, me)
    if world is None:
        return f"Nothing was read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    _, snap = world
    now = time.monotonic()
    return pending_text(snap, pending(snap, me[0], now), now=now)


READ_PENDING = Tool(
    "read_pending",
    "Everything waiting on you as a lead, in one call: questions you owe an answer "
    "and that are owed to you, unread mail per link, your commands and decisions "
    "still open or with an end or answer you have not read, held wakes, your "
    "links, and your inbox's size. It shows counts and ids, never a message's "
    "body, an answer or a command, and it marks nothing read: read each with the "
    "call it names. Only your own session's links, commands and decisions. "
    "When your session is resumed, or pptmstr wakes you with a message of its "
    "own, call read_pending before anything else, then the reads it names. The "
    "board is not in it: read_board is.",
    _schema({}),
    read_pending,
)


# How ``pause_link`` names a party: relative to the caller, since a lead knows its
# peer by the link and not by a session id.
_PAUSE_PARTIES = ("me", "peer", "operator")


def _check_in(raw: object, now: float) -> float | str:
    """
    ``raw`` as the wall-clock instant a check-in is, or the sentence refusing
    it to a lead. The reading is ``checkin.check_in_instant``, the pause
    form's too.
    """
    text = str(raw or "").strip()
    read = check_in_instant(text, now)
    if read is CheckInRefusal.MISSING:
        return "check_in is required: the date, or date and time, somebody looks again."
    if read is CheckInRefusal.NOT_ISO:
        return (
            f"check_in {_named(text[:MAX_ID_CHARS])} is not an ISO 8601 date or date and "
            "time, such as 2026-12-01 or 2026-12-01T09:00."
        )
    if read is CheckInRefusal.NOT_AHEAD:
        return "check_in is not in the future: give when somebody next looks, which is ahead."
    return read


async def pause_link(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    Set, renew or lift the pause on a link the caller's session is on
    (planning/2026-11-20-a-lead-reads-what-is-pending.md, R6 and R11).

    **It takes nothing away** (R8): no send is refused, held or quieted on a
    paused link, no wake is suppressed, and no session is stopped. A pause is a
    recorded agreement, so the store holds it and every member's read shows it.

    Resolved as a send is, through ``peer_route`` and the call's own instant
    (``peer_send_refusal``), so a link made under the name after the call is
    not the one it pauses. Whether it took is read off the store after, as
    ``read_links`` reads it: the store refuses silently, and a race between the
    two reads is told as not set.
    """
    lifting = args.get("lift") in (True, "true")
    refused = "No pause was lifted." if lifting else "No pause was set."
    if me[1] is not None:
        return (
            f"{refused} A link joins two sessions' leads and no other agent, so only a "
            "lead pauses one. Ask your lead with post_concern."
        )
    channel = str(args.get("channel") or "").strip()
    bad = channel_refusal(channel) if channel else "channel is the name of a link you are on."
    if bad is not None:
        return f"{refused} {bad}"
    now = time.time()
    trigger = str(args.get("trigger") or "")
    left_behind = str(args.get("left_behind") or "")
    paused_said = str(args.get("paused") or "").strip().lower()
    owner_said = str(args.get("owner") or "").strip().lower()
    check_in = 0.0
    if not lifting:
        if not trigger.strip():
            return f"{refused} trigger is required: what has to happen for the pause to end."
        for what, text in (("trigger", trigger), ("left_behind", left_behind)):
            too_long = _length_refusal(what, text, MAX_PAUSE_TEXT_CHARS)
            if too_long is not None:
                return f"{refused} {too_long}"
        if paused_said not in ("me", "peer"):
            return f"{refused} paused is 'me' or 'peer': which side of the link waits."
        if owner_said not in _PAUSE_PARTIES:
            return (
                f"{refused} owner is 'me', 'peer' or 'operator'. Only a member of the "
                "link or the operator owns a pause: a lead not on the link cannot read "
                "it, so name that lead in trigger."
            )
        if owner_said == paused_said:
            return (
                f"{refused} owner is who says the trigger has happened, so it is the "
                "other member or the operator, never the side that waits."
            )
        read_in = _check_in(args.get("check_in"), now)
        if isinstance(read_in, str):
            return f"{refused} {read_in}"
        check_in = read_in

    world = await board_world(bridge, me)
    if world is None:
        return f"{refused} {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    route = world[1].peer_route(me, channel)
    if not isinstance(route, PeerRefusal):
        route = world[1].peer_send_refusal(route[0], _called_at(args), None, sender=me) or route
    if isinstance(route, PeerRefusal):
        return f"{refused} {_peer_refusal_text(route, channel)}"
    link, (peer, _) = route

    if lifting:
        if world[1].pause_on(link.id) is None:
            return f"{refused} #{_named(channel)} holds no pause in force."
        bridge.emit(LinkPauseLifted(channel_id=link.id, at=now, node_id=me))
    else:
        parties: dict[str, PauseParty] = {"me": me[0], "peer": peer, "operator": THE_OPERATOR}
        bridge.emit(
            LinkPaused(
                channel_id=link.id,
                paused=me[0] if paused_said == "me" else peer,
                trigger=trigger,
                owner=parties[owner_said],
                check_in=check_in,
                left_behind=left_behind,
                at=now,
                node_id=me,
            )
        )

    after = await board_world(bridge, me)
    held = None if after is None else after[1].pauses.get(link.id)
    if lifting:
        if held is None or held.lifted is None or held.lifted.at != now:
            return f"{refused} The store did not take it: the link may have closed meanwhile."
        return (
            f"The pause on #{_named(channel)} is lifted, and pptmstr records that you "
            "lifted it. Lifting sends no message: say what resumes with send_to_peer if "
            "the other lead needs to act."
        )
    if held is None or held.set_at != now or held.set_by != me[0]:
        return f"{refused} The store did not take it: the link may have closed meanwhile."
    who = {
        "me": "your session",
        "peer": _lead_of(peer_identity(world[1], peer)),
        "operator": "the operator",
    }
    return (
        f"#{_named(channel)} is paused: {who[paused_said]} waits for the trigger, and "
        f"{who[owner_said]} owns it. Check-in {check_in_said(held.check_in)}. It replaces any "
        "pause the link held. Nothing is refused or held on a paused link: messages are "
        "sent, delivered and wake as before. Lift it with pause_link(channel, lift=true) "
        "when the trigger has happened."
    )


PAUSE_LINK = Tool(
    "pause_link",
    "Pause, renew or lift the pause on a link your session is on: a recorded "
    "agreement that one side waits for something, and who says it has "
    "happened. Either lead on the link, or the operator, sets, renews and "
    "lifts it; setting it again replaces it. It refuses and holds nothing: "
    "messages are sent, read and wake as on any link, and no session is "
    "stopped. Only a lead has links. " + link_rule_text("pause_link"),
    _schema(
        {
            "channel": {"type": "string", "description": "The link's name, without the '#'."},
            "lift": {
                "type": "boolean",
                "description": (
                    "true to lift the pause in force; give nothing else with it. "
                    "Omit it to set or renew one."
                ),
            },
            # No enum on the two parties: a word the schema refused would be
            # answered by the SDK's validator, and the handler's refusal is the
            # one that says why only a member or the operator owns a pause.
            "paused": {
                "type": "string",
                "description": (
                    "Which side of the link waits: 'me' (your session) or 'peer' "
                    "(the other lead's)."
                ),
            },
            "trigger": {
                "type": "string",
                "description": (
                    "What has to happen for the pause to end. Name a lead not on the "
                    f"link here. At most {MAX_PAUSE_TEXT_CHARS} characters."
                ),
            },
            "owner": {
                "type": "string",
                "description": (
                    "Who says the trigger has happened: 'me', 'peer' or 'operator' -- "
                    "the side that does not wait, or the operator."
                ),
            },
            "check_in": {
                "type": "string",
                "description": (
                    "When somebody looks again: an ISO 8601 date or date and time, "
                    "such as 2026-12-01 or 2026-12-01T09:00, read in the time zone "
                    "of the operator's machine unless it names one. A date alone is "
                    "the start of that day. Must be in the future."
                ),
            },
            "left_behind": {
                "type": "string",
                "description": (
                    "Optional: what the waiting side leaves for whoever takes it "
                    f"up -- branches, files, state. At most {MAX_PAUSE_TEXT_CHARS} "
                    "characters."
                ),
            },
        },
        required=("channel",),
    ),
    pause_link,
)


async def withdraw_peer_message(
    session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]
) -> str:
    message_id = str(args.get("message_id") or "").strip()
    named = _named(message_id[:MAX_ID_CHARS])
    refused = f"Message {named} was NOT withdrawn."
    if me[1] is not None:
        return (
            f"{refused} Messages between teams are sent and withdrawn by a "
            f"session's lead and no other agent. Ask your lead with post_concern."
        )
    # A blank reason is none, as the gate reads it (``approval
    # ._reviewed_by_arguments``): a call the gate let through unparked
    # for having no reason hands the other lead no words.
    reason = str(args.get("reason") or "")
    reason = reason if reason.strip() else ""
    too_long = _length_refusal("reason", reason, MAX_WITHDRAWAL_REASON_CHARS)
    if too_long is not None:
        return f"{refused} {too_long}"
    request_id = ids.request()
    future = bridge.ask(
        request_id,
        PeerWithdrawSettled(request_id=request_id, refusal=PeerWithdrawRefusal.NOT_APPLIED),
    )
    bridge.emit(
        ConcernWithdrawn(
            message_id, reason=reason, node_id=me, request_id=request_id, peer_only=True
        )
    )
    settled = await future
    if not isinstance(settled, PeerWithdrawSettled):
        settled = PeerWithdrawSettled(
            request_id=request_id, refusal=PeerWithdrawRefusal.NOT_APPLIED
        )
    if settled.refusal is not None:
        return f"{refused} {_withdraw_refusal_text(settled.refusal, named)}"
    said = [
        f"Message {named} on #{_named(settled.channel or '')} to "
        f"{_lead_of(settled.recipient)} is withdrawn. {_PEER_LEGEND}"
    ]
    if settled.read:
        said.append(
            "That lead had already read it: its next read_peer_messages says you "
            f"withdrew it, {'with your reason' if reason else 'and that you gave no reason'}"
            ", and nothing wakes it for that. It owes no answer to it."
        )
    else:
        said.append("That lead had not read it, and it never arrives.")
    if settled.answers is not None and settled.cited is not None:
        said.append(_cited_text(settled.answers, settled.cited))
    corrected = await _supersession_after_withdrawal(bridge, me, message_id)
    if corrected:
        said.append(corrected)
    return " ".join(said)


async def _supersession_after_withdrawal(bridge: Bridge, me: NodeId, message: str) -> str:
    """
    R3's sentence for a withdrawn message that superseded another: read after it
    was handed over, it still supersedes, and the withdrawal revives nothing;
    withdrawn before, it never arrived, and the old message stands again.
    """
    world = await board_world(bridge, me)
    if world is None:
        return ""
    snap = world[1]
    withdrawn = snap.concerns.get(message)
    if withdrawn is None or withdrawn.supersedes is None:
        return ""
    old = _named(withdrawn.supersedes)
    if snap.superseded().get(withdrawn.supersedes) is withdrawn:
        return (
            f"It supersedes {old}, and still does: the other lead read the correction, "
            f"and withdrawing it does not revive {old}."
        )
    return (
        f"It was to supersede {old}; it never arrived, so {old} stands as you first sent "
        "it. Send a new correction if it still needs one."
    )


WITHDRAW_PEER_MESSAGE = Tool(
    "withdraw_peer_message",
    "Withdraw a message YOU sent to another team's lead with send_to_peer. If "
    "that lead has not read it, it never arrives. If it has, its next "
    "read_peer_messages says you withdrew it, with your reason quoted as yours "
    "if you gave one, and a question you withdraw is no longer owed an answer; "
    "it is not woken for it. A reason is text that lead reads, so a withdrawal "
    "that gives one waits for the operator's approval wherever send_to_peer "
    "does; one without a reason never waits. Only a message's sender can "
    "withdraw it, only over a link your session is still on, and not once it "
    "has been answered.",
    _schema(
        {
            "message_id": {
                "type": "string",
                "description": ("The id send_to_peer gave the message (c- and 12 hex digits)."),
            },
            "reason": {
                "type": "string",
                "description": (
                    "Optional: why you are withdrawing it, quoted to the other "
                    "lead if it had read the message. Giving one makes the call "
                    "wait for the operator where send_to_peer would. "
                    f"At most {MAX_WITHDRAWAL_REASON_CHARS} characters."
                ),
            },
        },
        required=("message_id",),
    ),
    withdraw_peer_message,
)


async def claim_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    wanted = str(args.get("task_id", "")).strip() or None
    request_id = ids.request()
    future = bridge.ask(request_id, ClaimSettled(request_id=request_id, task=None))
    bridge.emit(TaskClaimRequested(node_id=me, request_id=request_id, task_id=wanted))
    answer = await future

    if not isinstance(answer, ClaimSettled) or answer.task is None:
        why = answer.refusal if isinstance(answer, ClaimSettled) else None
        if why is ClaimRefusal.HELD and wanted is not None:
            # A second read, on this path only: the refusal says the task is
            # held and not whether its holder is one a concern can reach.
            row = await board_row(bridge, me, wanted)
            return _claim_refusal_text(why, wanted, row, root=me[1] is None)
        if why is not None:
            return _claim_refusal_text(why, wanted)
        # No reason beside no task is the store never having seen the claim
        # (``effects.ClaimSettled``), so nothing here knows why.
        if wanted is not None:
            # It lists the causes and names the read that says which,
            # and does not state the one that is most often true.
            return (
                f"Task {_named(wanted)} was NOT claimed. Either it is not on your "
                f"board, or it is held or finished, or it still waits on an "
                f"unfinished dependency, or you replaced its specification -- an "
                f"agent that amended a task may not then claim it. "
                f"read_task shows which; nothing changed."
            )
        return (
            "Nothing claimable right now -- the board is empty or the remaining "
            "work is still blocked by unfinished dependencies."
        )
    won = answer.task
    said = [f"You now own task {_named(won.id)}: {between_quotes(won.title)}"]
    if won.property:
        # Ahead of the specification, where the board puts it: the claimer is
        # the reader the sentence is for.
        said.append(property_label(between_quotes(won.property)))
    # Always, the first version included: it is the number a later
    # "specification v3" on the board is read against.
    said.append(f"You were handed version {won.version} of its specification.")
    if won.detail:
        # Beside what its declarer said of it, as every other read shows it:
        # this reply is where a worker's "what am I building" is set, so it is
        # where an unchecked claim in a specification most needs its marker.
        said += [
            _QUOTE_LEGEND,
            f"Specification ({basis_label(won.basis)}):",
            *_quoted(won.detail, len(won.detail), "")[0],
        ]
    return "\n".join(said) + _premises_text(session)


CLAIM_TASK = Tool(
    "claim_task",
    "Take a unit of work off the shared board. Omit task_id to be given the "
    "oldest task whose dependencies are all met.",
    _schema(
        {
            "task_id": {
                "type": "string",
                "description": "The task to take. Omit it for the oldest claimable one.",
            }
        }
    ),
    claim_task,
)


async def read_board(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    open_only = stated_flag(args.get("open_only"))
    if open_only is None:
        # Refused rather than read as either: an unreadable flag taken as
        # false hands back the whole board to a caller that asked for less,
        # and taken as true hides finished tasks from one that did not.
        return (
            "The board was NOT read: open_only is "
            f"{between_quotes(str(args.get('open_only')))}, "
            f"and it takes true or false."
        )
    request_id = ids.request()
    future = bridge.ask(request_id, BoardDelivered(request_id=request_id, tasks=()))
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future

    if not isinstance(answer, BoardDelivered) or not answer.tasks:
        # An empty board is an ordinary answer and a common one early in a
        # session. Said plainly, and distinguished from the claim tool's reply:
        # "nothing claimable" and "nothing declared" send an agent to different
        # places, and only one of them means the lead has not planned yet.
        return "Your board has no tasks on it yet."
    # Every concern on the board, unfiltered. Which of them reach a row is
    # already decided by `board._open_concerns_by_task`, which skips the ones
    # naming no task -- a second filter here would be the same rule in two
    # places, free to drift from the one the pane reads.
    by_id = _agent_notes(answer.concerns)
    if not open_only:
        return _board_text(answer.tasks, by_id, root=me[1] is None)
    rows = [row for row in answer.tasks if is_open(row)]
    finished = len(answer.tasks) - len(rows)
    if not rows:
        return (
            f"No task on your board is open: all {finished} of them are finished -- "
            f"completed, closed or withdrawn. read_board() lists them."
        )
    return _board_text(rows, by_id, root=me[1] is None, finished=finished)


READ_BOARD = Tool(
    "read_board",
    "See every task on your team's board: what exists, who holds it, what each "
    "one is waiting for, and its full specification. Read it before declaring "
    "work or reporting a conflict, and re-read it to check the spec of a task "
    "you hold -- the board is authoritative and your copy of it is not. "
    "open_only=true leaves out every finished task -- completed, closed or "
    "withdrawn -- for a board whose history has outgrown the reply.",
    _schema(
        {
            "open_only": {
                **_FLAG_TYPE,
                "description": (
                    "true to list only the tasks still open: pending or held. "
                    "Omit it for every task, finished ones included."
                ),
            }
        }
    ),
    read_board,
)


async def read_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    task_id = str(args.get("task_id", "")).strip()
    request_id = ids.request()
    # The same question ``read_board`` asks, and the same answer: one task is
    # found in the board the store projects for this sender rather than by a
    # lookup of its own, so there is no second scoping rule to keep in step
    # with ``Task.belongs_to`` and nothing here can show a task the board read
    # would not have listed.
    #
    # Parked with a write's fallback rather than ``read_board``'s empty board.
    # An empty board would be reported below as "no such task", which is a
    # statement about the board; a request the store never saw is not one.
    future = _park(bridge, request_id)
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future

    if not isinstance(answer, BoardDelivered):
        return f"Task {task_id} was NOT read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    row = next((t for t in answer.tasks if t.id == task_id), None)
    if row is None:
        # Two mistakes, named apart: an id that is misspelled, and an id that is
        # right and belongs to another session. The recovery for both is the
        # listing, and it is said rather than implied.
        return f"No task with the id {task_id!r} is on your board. {_NOT_ON_BOARD}"
    by_id = _agent_notes(answer.concerns)
    part = str(args.get("part") or "").strip()
    if part:
        # One text, and never a showing: the specification a holder is
        # recorded against is not in this reply.
        return _part_text(row, by_id, part)
    text = _task_text(row, by_id, root=me[1] is None, ceiling=_MAX_BOARD_CHARS - _SHOWN_NOTE_ROOM)
    if not _unshown(row, me):
        return text
    shown = (
        f"\n\nYou hold this task and had not been shown version {row.version} of "
        f"its specification, which is the one above. You are now recorded as "
        f"having been shown it, and your result will be recorded as written "
        f"against it."
    )
    if len(text) + len(shown) <= _MAX_BOARD_CHARS:
        # This reply is the holder being shown the current text, whole, so it
        # is recorded as that -- with the version this reply carries and not
        # whatever the board holds by the time the record lands.
        #
        # Only when the reply itself, this sentence included, is within the
        # size the bus holds its board reads to, which sits under the
        # replies an agent was measured unable to read
        # (``_MAX_BOARD_CHARS``). The size of the specification alone is not
        # the test: it is one text of several the reply carries.
        bridge.emit(TaskVersionHanded(node_id=me, task_id=task_id, version=row.version))
        return text + shown
    # ``board.text._task_text`` keeps the specification and the task's structure
    # whatever they cost, so this is a specification only the operator's
    # hand can have written, or a task whose lists and note headings alone
    # crowd a reply.
    return (
        text + f"\n\nYou hold this task and had not been shown version {row.version} of "
        f"its specification, which is the one above. This reply is "
        f"{len(text)} characters with that specification whole, longer than the "
        f"{_MAX_BOARD_CHARS} a reply is known to be readable at, so you are NOT "
        f"recorded as having been shown it: your result will be recorded as "
        f"written against the version you were handed."
    )


READ_TASK = Tool(
    "read_task",
    "Read ONE task on your team's board: its current specification, always "
    "whole, then its result, every note on it and every earlier version of its "
    "specification. read_board bounds each row so the whole board fits in one "
    "reply; this is where the rest of a row is. A task too large for one reply "
    "cuts everything but the specification and names, under each cut, the part "
    "that returns that text whole. Use it before building on a finished task, "
    "and to re-read the specification of a task you hold.",
    _schema(
        {
            "task_id": {
                "type": "string",
                "description": "The id read_board lists the task under.",
            },
            "part": {
                "type": "string",
                "description": (
                    "Omit it to read the task. Give it only when a read of the "
                    "task cut a text and named the part that returns it whole: "
                    f"'{_PART_RESULT}', '{_PART_NOT_RUN}', 'note:<id>' or "
                    "'version:<number>'. The reply is then that one text."
                ),
            },
        },
        required=("task_id",),
    ),
    read_task,
)


async def read_digest(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    request_id = ids.request()
    # The fallback is no digest at all. An empty one would be read as "nothing
    # changed and nothing is unverified", which at shutdown nobody established.
    future = bridge.ask(request_id, DigestDelivered(request_id=request_id, digest=None))
    bridge.emit(DigestRead(node_id=me, request_id=request_id, at=time.monotonic()))
    answer = await future

    if not isinstance(answer, DigestDelivered) or answer.digest is None:
        return f"The digest was NOT read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    return _bounded_digest_text(answer.digest)


READ_DIGEST = Tool(
    "read_digest",
    "Read the digest of your session's round: what changed since you last read "
    "one, what is waiting on the operator, every statement on the board nobody "
    "said was run, and every concern marked as an incident. It is the report a "
    "lead makes to the operator at the END of a round, in place of relaying "
    "each worker's return as it arrives. Reading it moves your mark, so the "
    "next one starts where this one stopped.",
    {},
    read_digest,
)


async def why_blocked(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    task_id = str(args.get("task_id", "")).strip()
    if not task_id:
        return "Nothing was asked: give the task_id of a task on your board."
    world = await board_world(bridge, me)
    if world is None:
        return f"The board was NOT read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    _, snap = world
    return _why_blocked_text(graph.why_blocked(snap, me[0], task_id), snap)


WHY_BLOCKED = Tool(
    "why_blocked",
    "Say why one task on your board cannot be claimed: every unfinished task "
    "at the end of the chain it waits on, each once, with the path to it, its "
    "state and its holder, and the files each wait shares. One call in place "
    "of reading the whole board and tracing depends_on by hand, and the "
    "answer names who to ask: a held root's holder, an unheld root's need "
    "for a claimer. Open to every agent on the board.",
    _schema(
        {
            "task_id": {
                "type": "string",
                "description": "The id read_board lists the task under.",
            }
        },
        required=("task_id",),
    ),
    why_blocked,
)


async def ready(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    world = await board_world(bridge, me)
    if world is None:
        return f"The board was NOT read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    board, snap = world
    return _ready_text(graph.ready(snap, me[0]), board.tasks)


READY = Tool(
    "ready",
    "List the tasks on your board that can be claimed now, the one the most "
    "pending tasks wait on (directly or through other tasks) first, each with "
    "that count. "
    "It is the critical path read off the board: use it to choose what to "
    "start, or how many workers to start, instead of working it out from "
    "read_board.",
    {},
    ready,
)


# How often the driver re-reads a session's connectors (``driver.CONNECTOR_POLL_S``),
# spelled here because the driver imports the bus; tests/test_bus.py holds the two
# together. It is the most a reading can be behind, and the reply says so.
_CONNECTOR_POLL_SAID_S = 60
# What one connector's error may cost a reply. The driver already cuts each to one
# line of this many characters; the bound is kept here for a store that holds a
# longer one.
_CONNECTOR_ERROR_SAID = 300

_CONNECTORS_LEGEND = (
    "Text between double quotes is a connector's name as the operator admitted "
    "it, or an error as the CLI or the connector's tool gave it, cut to one "
    "line; it is never this tool speaking."
)


def _connector_error(error: str) -> str:
    flat = _one_line(error)
    cut = " (cut)" if len(flat) > _CONNECTOR_ERROR_SAID else ""
    return between_quotes(flat[:_CONNECTOR_ERROR_SAID]) + cut


def _connector_lines(health: ConnectorHealth, now: float) -> list[str]:
    """
    One connector's two signals, each on its own line and neither read into
    the other (the connectors record's R1).
    """
    reading = health.reading
    if reading is None:
        connection = "connection: no reading yet"
    else:
        word = "unknown" if reading.connection is None else _named(reading.connection)
        connection = f"connection: {word}, read {_age(now - reading.read_at)} ago"
        if health.down_since is not None:
            connection += f", not connected for {_age(now - health.down_since)}"
        if reading.error:
            connection += f", error {_connector_error(reading.error)}"
    call = health.last_call
    if call is None:
        last = "last call: none recorded"
    elif call.ok:
        last = f"last call: ok, {_age(now - call.at)} ago"
    else:
        error = f", error {_connector_error(call.error)}" if call.error else ""
        last = f"last call: failed, {_age(now - call.at)} ago{error}"
    return [f"- {_named(health.name)}", f"  {connection}", f"  {last}"]


def connectors_text(held: Sequence[ConnectorHealth], now: float) -> str:
    """
    A ``read_connectors`` reply for a session's ``AgentRecord.connectors``, ages
    on ``now``'s clock (``time.monotonic()``, as every time on a record is).
    """
    if not held:
        return (
            "No connector reading is held for your session: it has no admitted "
            "connector, or none has been read yet (the first reading comes when "
            "the session connects). Only the operator admits a connector."
        )
    return "\n".join(
        [
            "Your session's connectors as pptmstr last read them. Nothing was read "
            f"live for this call: status is re-read every {_CONNECTOR_POLL_SAID_S} "
            "seconds and once after a connector call fails, so a reading is at most "
            "about that old. The connection is the CLI's word for its link to the "
            "connector; the last call is what its tools last did. A connector can be "
            "connected and still fail every call, so read both.",
            _CONNECTORS_LEGEND,
            "",
            *(line for health in held for line in _connector_lines(health, now)),
        ]
    )


async def read_connectors(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    The session's connector health as the store last reduced it
    (planning/2026-11-20-connectors-report-their-health.md, R6).

    **It sends no control request and calls no connector.** It reads one board
    snapshot, as ``read_pending`` does, and the readings on the session root's
    record in it (``AgentRecord.connectors``), which the driver's poll left
    there. That is why it may run unattended: what it reaches is pptmstr's own
    state, never a connector (``dq-9db2baeaa1e5`` keeps connector calls
    refused there). A live ``get_mcp_status`` from inside a bus call is the
    nesting the record's O2 leaves unbuilt.

    Any agent of the session reads it: a sub-agent runs in its lead's CLI
    process and uses its connections, so the root's readings are its own.
    """
    world = await board_world(bridge, me)
    if world is None:
        return f"Nothing was read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    _, snap = world
    root = snap.nodes.get((me[0], None))
    return connectors_text(() if root is None else root.connectors, time.monotonic())


READ_CONNECTORS = Tool(
    "read_connectors",
    "Read the health of your session's connectors (the Slack, ticketing and other "
    "claude.ai connectors the operator admitted) as pptmstr last read them: each "
    "one's connection as the CLI reports it, how long it has not been connected, "
    "and how its last call ended. Call it before a connector call and after one "
    "fails, instead of spending a call to find out. It reads pptmstr's own record "
    "and touches no connector, so its answer can be up to a minute old and says "
    "how old.",
    _schema({}),
    read_connectors,
)


async def declare_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    dry_run = stated_flag(args.get("dry_run"))
    if dry_run is None:
        # Refused before anything else: read as false, a dry run the caller
        # meant would put a task on the board.
        return (
            f"Nothing was declared: dry_run is {between_quotes(str(args.get('dry_run')))}, and "
            f"it takes true or false."
        )
    task_id = str(args.get("task_id", "")).strip() or ids.task()
    raw_deps = args.get("depends_on") or []
    deps = tuple(str(d).strip() for d in raw_deps if str(d).strip())
    raw_touches = args.get("touches") or []
    touches = tuple(str(p) for p in raw_touches)
    title = str(args.get("title", "")).strip()
    detail = str(args.get("detail", ""))
    if len(task_id) > MAX_ID_CHARS:
        # Named by its length and not echoed: the refusal is not a place to
        # print back what was too long to accept.
        return (
            f"The task is NOT on the board. task_id is {len(task_id)} characters "
            f"and the limit is {MAX_ID_CHARS}. It is a short name other calls "
            f"repeat; put the description in title."
        )
    if not stored_as_sent(task_id):
        # Before the dry run branches off, so the two answer it in one reply,
        # and before anything is emitted. The store refuses it too, for every
        # other emitter. Not echoed: the id is what cannot be shown as sent.
        return f"The task is NOT on the board. {_refusal_text(TaskRefusal.ESCAPED_ID)}"
    escaped_deps = [n for n, d in enumerate(raw_deps, 1) if not stored_as_sent(str(d).strip())]
    if escaped_deps:
        # The same refusal for an entry of depends_on, at the same point and
        # for the same reasons: such an entry names a task that can never
        # be declared, so the store would accept a task that waits forever.
        return f"The task is NOT on the board. {_escaped_dependency_text(escaped_deps)}"
    try:
        basis = _stated_basis(args)
    except InvalidBasis as bad:
        return f"Task {task_id} is NOT on the board. {bad}"
    held_to = normalised_property(args.get("property"))
    too_long = (
        _property_refusal(held_to)
        or _length_refusal(
            "title", title, MAX_LINE_CHARS, "It is one line; put the rest in detail."
        )
        or _length_refusal(
            "detail",
            detail,
            MAX_TEXT_CHARS,
            "Split the work into more than one task, or put the text in a file "
            "and name its path in detail.",
        )
        or _listed_refusal("depends_on", deps, MAX_ID_CHARS)
        or _listed_refusal("touches", touches, MAX_PATH_CHARS)
    )
    if too_long is not None:
        return f"Task {task_id} is NOT on the board. {too_long}"
    provenance = _stated_provenance(args)
    if isinstance(provenance, str):
        return f"Task {task_id} is NOT on the board. {provenance}"
    # Stamped by the gate when the operator rewrote the call before approving
    # it. It says the arguments are not the declarer's and not which of them
    # changed, so the declarer's basis cannot be left over a specification
    # that may be the operator's words: the weaker thing to store is none.
    # The charter mark is the declarer's statement in the same way, and goes
    # the same way; the channel and the message stay, being what the
    # operator approved whoever wrote them (``kept_provenance``, the rule the
    # parked call's warning predicts this by).
    rewritten = bool(args.get(EDITED_KEY))
    unkept = (
        " The basis you gave was not kept: the operator edited this declaration "
        "before approving it, and a basis is your statement about the text as you "
        "wrote it. The board shows the specification as basis unstated."
        if rewritten and basis is not None
        else ""
    )
    kept = kept_provenance(provenance, rewritten)
    if kept != provenance:
        provenance = kept
        unkept += _CHARTER_UNKEPT
    task = Task(
        id=task_id,
        title=title,
        detail=detail,
        depends_on=deps,
        touches=touches,
        declared_at=time.monotonic(),
        basis=None if rewritten else basis,
        property=held_to,
        provenance=provenance,
    )
    if dry_run:
        # The same Task the real declaration would emit, applied to one
        # snapshot through the real arm and discarded
        # (``board.graph.dry_run_declare``). Nothing is emitted but the read.
        world = await board_world(bridge, me)
        if world is None:
            return f"The dry run was NOT made. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
        board, snap = world
        dry = graph.dry_run_declare(snap, me[0], task, me, time.monotonic())
        mine = any(row.id == task_id for row in board.tasks)
        # What an operator's edit dropped is said as the real reply says it:
        # the rehearsed task is the one without it.
        rehearsal = _dry_run_text(dry, task_id, deps, snap, mine)
        if unkept:
            rehearsal += f"\nThe real reply would say:{unkept}"
        return rehearsal
    request_id = ids.request()
    future = _park(bridge, request_id)
    bridge.emit(TaskDeclared(task=task, node_id=me, request_id=request_id))

    settled = await _outcome(future)
    if settled.refusal is not None:
        listed: bool | None = None
        if settled.refusal is TaskRefusal.DUPLICATE_ID and settled.held_off_fleet is None:
            # A second read, on this path only: the store refuses an id any
            # session has and does not say whether it is one this board lists.
            on_board = await board_ids(bridge, me)
            listed = None if on_board is None else task_id in on_board
        gated = False
        if settled.cycle:
            # A read on this path only, as for the duplicate: the store names
            # the loop and not which of its tasks wait on every writer.
            # Whether a task does is fixed when it is declared, so a read
            # after the refusal answers it as the apply saw it.
            world = await board_world(bridge, me)
            gated = _loop_has_a_gate(settled.cycle, deps, None if world is None else world[1])
        why = _declare_refusal_text(
            settled.refusal, settled.held_off_fleet, settled.cycle, listed, deps, gated
        )
        return f"Task {task_id} is NOT on the board. {why}"
    said = [f"Task {task_id} is on the board."]
    if settled.auto_depends:
        said.append(_auto_depends_text(settled.auto_depends))
    if settled.already_behind:
        said.append(_already_behind_text(settled.already_behind))
    if all_writers_scope(deps)[1]:
        # A read on this path only: a scoped gate compares spellings, and the
        # writers it leaves out are where a mis-spelled one shows.
        world = await board_world(bridge, me)
        now = {} if world is None else world[1].tasks
        landed = now.get(task_id)
        if landed is not None and landed.declared_by == me:
            outside = graph.outside_scope(landed, now)
            left = [t for t in (now.get(w) for w in outside) if t is not None]
            text = _outside_scope_text(landed.writers_under, left)
            if text:
                said.append(text)
    return " ".join(said) + unkept


DECLARE_TASK = Tool(
    "declare_task",
    "Put a unit of work on the shared board for any agent to claim. "
    "depends_on names tasks that must finish first, and touches names the files "
    "the work will write -- the board adds a dependency for you when two tasks "
    "would write the same file. With dry_run=true nothing is declared: the reply "
    "says what the declaration would do -- the dependencies the board would add "
    "and the files behind each, the chain it would wait on, whether it could be "
    "claimed at once, or why it would be refused -- so touches can be narrowed or "
    "the work split before the task exists.",
    _schema(
        {
            "dry_run": {
                **_FLAG_TYPE,
                "description": (
                    "true to see what this declaration would do without making "
                    "it: nothing is put on the board. Omit it to declare."
                ),
            },
            "task_id": {
                "type": "string",
                "description": "Omit it and the board generates one.",
            },
            "title": {"type": "string"},
            "detail": {
                "type": "string",
                "description": "The full specification. Omit it for a title-only task.",
            },
            "depends_on": {
                "type": "array",
                "description": (
                    "Task ids that must finish first. Omit it for none. Put "
                    f"{ALL_WRITERS!r} in it and the task also waits on every "
                    "unfinished task on this board that has touches, including "
                    "ones declared after it, for a gate such as a final review "
                    "or a full test run. The board works out who those are on "
                    "every read; you never list or amend them. Put "
                    f"'{ALL_WRITERS}:<path prefix>' in it instead, for example "
                    f"'{ALL_WRITERS}:.worktrees/feat-a/', and it waits only on "
                    "those with a touches path under that prefix, for one "
                    "worktree's final check. A task that writes files and would "
                    "wait on such a gate is refused as a cycle."
                ),
            },
            "touches": {
                "type": "array",
                "description": (
                    "Paths this task will write, relative to the directory this "
                    "session was launched in, e.g. 'pptmstr/store.py'. Any "
                    "unfinished task on this board that writes one of them "
                    "becomes a dependency automatically. Give them relative to "
                    "that directory: an absolute path is not matched against a "
                    "relative one."
                ),
            },
            "basis": _BASIS_PROPERTY,
            "property": {
                "type": "string",
                "description": (
                    "ONE sentence: the property this work may not break, "
                    "whatever else it trades away. It is shown under the title "
                    "on every board read, never cut, handed to whoever claims "
                    "the task, and is what a reviewer ranks findings against. "
                    f"At most {MAX_PROPERTY_CHARS} characters; a longer one is "
                    "refused. Omit it and the task states none."
                ),
            },
            "channel": {
                "type": "string",
                "description": (
                    "Only when another lead asked for this work: the channel the "
                    "request came on. Omit it for work your own team decided on, "
                    "and then omit re and inside_charter too."
                ),
            },
            "re": {
                "type": "string",
                "description": (
                    "The id of the peer message that asked for this work, as the "
                    "bus gave it (c- and 12 hex digits)."
                ),
            },
            "inside_charter": {
                **_FLAG_TYPE,
                "description": (
                    "yes or no (true or false is read the same): whether you judge "
                    "the request to be inside the channel's charter. It is shown as "
                    "your word. Omit it, or say unstated, to leave it unstated."
                ),
            },
        },
        required=("title",),
    ),
    declare_task,
)


async def amend_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    task_id = str(args.get("task_id", "")).strip()
    refused = f"Task {_named(task_id)} was NOT amended."
    # Blank is absent, and absent is None: the text stands. The empty string
    # never reaches the intent, whose arm reads it as "replace the text with
    # nothing" -- the most a model filling in a string by habit could do to
    # a specification somebody is working to.
    sent = args.get("detail")
    detail = None if sent is None or not str(sent).strip() else str(sent)
    try:
        basis = _stated_basis(args)
    except InvalidBasis as bad:
        return f"{refused} {bad}"
    # The two ways of touching the property do not share a spelling, for the
    # reason ``not_run`` and ``all_run`` do not: an empty string is what a
    # model writes into an optional field without meaning anything, and here
    # it would withdraw the one sentence the work is held to.
    stated = normalised_property(args.get("property"))
    withdraw = stated_flag(args.get("withdraw_property"))
    if withdraw is None:
        return (
            f"{refused} withdraw_property is {str(args.get('withdraw_property'))!r}, "
            f"which is neither true nor false. Set it true to remove the property, "
            f"or leave it out."
        )
    if withdraw and stated:
        return (
            f"{refused} You gave a property and set withdraw_property. Give the new "
            f"property, or withdraw it, not both."
        )
    if detail is None and not stated and not withdraw:
        return (
            f"{refused} You gave no detail, no property and did not set "
            f"withdraw_property, so there is nothing to replace. Give the whole "
            f"new text in detail, the new sentence in property, or both."
        )
    too_long = _property_refusal(stated) or _length_refusal(
        "detail",
        detail or "",
        MAX_TEXT_CHARS,
        "Put the text in a file and name its path in detail, or declare the "
        "rest as a task of its own.",
    )
    if too_long is not None:
        return f"{refused} {too_long}"
    # As ``declare_task`` reads the same stamp: the arguments are no longer
    # all the amender's, so its basis is not left over them.
    rewritten = bool(args.get(EDITED_KEY))
    unkept = (
        " The basis you gave was not kept: the operator edited this amendment "
        "before approving it, and a basis is your statement about the text as you "
        "wrote it. The board shows the specification as basis unstated."
        if rewritten and basis is not None
        else ""
    )
    at = time.monotonic()
    request_id = ids.request()
    future = _park(bridge, request_id)
    bridge.emit(
        TaskAmended(
            task_id=task_id,
            detail=detail,
            node_id=me,
            property="" if withdraw else (stated or None),
            request_id=request_id,
            at=at,
            basis=None if rewritten else basis,
        )
    )

    settled = await _outcome(future)
    if settled.refusal is not None:
        return f"{refused} {_refusal_text(settled.refusal)}"
    # Read back, because the reply to a write says only that it landed and
    # the version it made is the thing the amender needs to be told.
    row = await board_row(bridge, me, task_id)
    return _amended_text(task_id, row, at, basis_sent=basis is not None, unkept=unkept)


AMEND_TASK = Tool(
    "amend_task",
    "Replace the specification of a task YOU declared and have never held. The "
    "old text is kept as an earlier version, and whoever holds the task sees the "
    "new one when it next reads the task; a holder that completes first has its "
    "result recorded against the version it was handed. Use it to correct "
    "what you asked for; to tell a holder something without changing what it is "
    "held to, post a concern instead. Only a task's declarer or the operator can "
    "amend it, and an agent that amends a task cannot afterwards claim it.",
    _schema(
        {
            "task_id": {"type": "string"},
            "detail": {
                "type": "string",
                "description": (
                    "The WHOLE specification as it should now read, not a patch: "
                    "it replaces the current one. Omit it, or leave it empty, and "
                    "the text stands with the basis its author gave it: that is "
                    "how to change only the property. An amendment has to give "
                    "detail, property or withdraw_property. "
                    f"At most {MAX_TEXT_CHARS} characters."
                ),
            },
            "property": {
                "type": "string",
                "description": (
                    "ONE sentence replacing the property the work may not break. "
                    "Omit it, or leave it empty, and the stated property stands. "
                    f"At most {MAX_PROPERTY_CHARS} characters."
                ),
            },
            "withdraw_property": {
                **_FLAG_TYPE,
                "description": (
                    "Set true ONLY to remove the task's property, leaving it "
                    "stating none. An empty property does not do this."
                ),
            },
            "basis": _BASIS_PROPERTY,
        },
        required=("task_id",),
    ),
    amend_task,
)


async def complete_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    task_id = str(args.get("task_id", "")).strip()
    # Stripped, so a result of only whitespace is the absence of one rather
    # than a heading on the board with nothing under it.
    result = str(args.get("result") or "").strip()
    # A basis that is none of the three is not a reason to refuse: the task
    # would stay claimed and the result would be nowhere. It is resolved the
    # way ``_stated_not_run`` resolves its own doubts, toward the weaker thing
    # to store, and said back.
    unread = ""
    try:
        basis = _stated_basis(args)
    except InvalidBasis as bad:
        basis, unread = None, str(bad)
    not_run, unkept = _stated_not_run(args, bool(result))
    # Too long is one more doubt resolved toward the weaker thing to store:
    # what fits, ending in a line that says it was cut (``_kept``).
    result, result_cut = _kept("result", result)
    listed_cut = ""
    if not_run:
        not_run, listed_cut = _kept("list of what was not run", not_run)
    request_id = ids.request()
    future = _park(bridge, request_id)
    bridge.emit(
        TaskCompleted(
            node_id=me,
            task_id=task_id,
            at=time.monotonic(),
            request_id=request_id,
            result=result,
            basis=basis,
            not_run=not_run,
        )
    )

    settled = await _outcome(future)
    if settled.refusal is TaskRefusal.WITHDRAWN:
        refused = f"Task {task_id} is NOT complete. {_refusal_text(settled.refusal)}"
        return refused + await withdrawn_because(bridge, me, task_id)
    if settled.refusal is not None:
        return f"Task {task_id} is NOT complete. {_refusal_text(settled.refusal)}"
    # The result lands in the arm that sets the state, so the one answer
    # covers both.
    said = [
        (
            f"Task {task_id} marked complete, and your result is on the board with it."
            if result
            else f"Task {task_id} marked complete."
        ),
        "Anything waiting on it is now claimable.",
    ]
    if unread:
        said.append(
            f"The basis you gave was not kept, and the board shows your result as "
            f"basis unstated: {unread} A finished task cannot be completed a second "
            f"time, so if the basis matters, say it in a concern that names the task."
        )
    elif basis is not None and not result:
        # Said rather than dropped in silence: the caller asserted something
        # and the board is not showing it.
        said.append(
            "The basis you gave was not kept: it says how you know what a result "
            "asserts, and you gave no result."
        )
    if unkept:
        said.append(unkept)
    said += [cut for cut in (result_cut, listed_cut) if cut]
    # Read back for the one thing the reply to a write does not carry: which
    # specification this result is recorded against. A specification replaced
    # under a holder turns no completion away -- the result has landed, at
    # the version the holder was handed -- and this is where it is told so.
    # A row that cannot be read back costs that paragraph and nothing else.
    row = await board_row(bridge, me, task_id)
    if row is not None and _behind(row, me):
        # Whether a concern can reach whoever replaced the text is the
        # session's answer about the name, and not something read off it.
        by = _one_line(row.superseded[-1].replaced_by) if row.superseded else ""
        reachable = bool(by) and session.resolve_role(by) is not None
        return " ".join(said) + "\n\n" + _landed_behind_text(row, me[1] is None, reachable)
    return " ".join(said)


COMPLETE_TASK = Tool(
    "complete_task",
    "Mark a task you claimed as finished. Give result: what you did, what you "
    "ran, and what you did not run. It is stored on the task, where the next "
    "worker to build on it and the operator will read it -- neither was in your "
    "transcript, and what you return to the agent that started you reaches only "
    "that agent. A completion is never turned away for what it says: if the "
    "task's specification was replaced after you were handed it, your result is "
    "recorded against the version you were handed and the reply shows you the "
    "current one.",
    _schema(
        {
            "task_id": {"type": "string"},
            "result": {
                "type": "string",
                "description": (
                    "What was done, what was run, and what was not. Shown on the "
                    "board to every agent on it, unreviewed, as your account. "
                    f"At most {MAX_TEXT_CHARS} characters: a longer one is cut "
                    "there and says so, so put a long account in a file and "
                    "name its path. Omit it and the task is completed with no "
                    "result."
                ),
            },
            "basis": _BASIS_PROPERTY,
            "not_run": {
                "type": "string",
                "description": (
                    "What this work did NOT execute: a script written and never "
                    "run, a path no test reaches, a platform or a live service "
                    "it was not tried against. Shown beside your result and "
                    "kept on a ledger of unverified work. Omit it and the task "
                    "is shown as 'not run: unstated' -- never as nothing."
                ),
            },
            "all_run": {
                **_FLAG_TYPE,
                "description": (
                    "Set true ONLY to state that everything your result names "
                    "was executed by you and nothing was left unrun. It is "
                    "shown as your statement. An empty not_run does not say "
                    "this; only all_run does. Leave it out if you gave not_run."
                ),
            },
        },
        required=("task_id",),
    ),
    complete_task,
)


async def release_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    task_id = str(args.get("task_id", "")).strip()
    request_id = ids.request()
    future = _park(bridge, request_id)
    bridge.emit(
        TaskReleased(node_id=me, task_id=task_id, request_id=request_id, at=time.monotonic())
    )

    settled = await _outcome(future)
    if settled.refusal is None:
        return f"Task {task_id} is back on the board."
    said = f"Task {task_id} was NOT released. {_refusal_text(settled.refusal)}"
    if settled.refusal is TaskRefusal.WITHDRAWN:
        said += await withdrawn_because(bridge, me, task_id)
    if settled.refusal is TaskRefusal.NOT_YOURS and me[1] is None:
        # The lead has one release that is not its own, and a lead refused
        # here tried it on a holder it does not cover.
        said += (
            " As this session's lead you can release another agent's claim only "
            "when that agent is of an earlier run of this session and is not "
            f"running, and this holder is not. If its holder will not finish or "
            f"release it, {_OPERATOR_CLOSES}, {_CLOSED_IS_NOT_DONE}."
        )
    return said


RELEASE_TASK = Tool(
    "release_task",
    "Give a task you claimed back to the board without completing it. The lead "
    "of a session may also release a task whose holder is an agent of an earlier "
    "run of that session -- from before pptmstr was restarted or the session was "
    "resumed -- and is not running. read_board says so on such a row, and the "
    "release puts it back for another agent to claim; nobody else's claim can be "
    "released for them.",
    # Written out as the SDK expands ``{"task_id": str}``, so what is announced
    # is unchanged and every schema is JSON (``tool_digest``).
    _schema({"task_id": {"type": "string"}}, ("task_id",)),
    release_task,
)


async def withdraw_task(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    task_id = str(args.get("task_id", "")).strip()
    refused = f"Task {_named(task_id)} was NOT withdrawn."
    reason = str(args.get("reason") or "")
    if not reason.strip():
        return (
            f"{refused} You gave no reason. Say why the work is no longer wanted: "
            f"it is what the board shows in place of a result."
        )
    too_long = _length_refusal(
        "reason",
        reason,
        MAX_WITHDRAWAL_REASON_CHARS,
        "Put the long form in a file and name its path in the reason.",
    )
    if too_long is not None:
        return f"{refused} {too_long}"
    edited = bool(args.get(EDITED_KEY))
    request_id = ids.request()
    future = _park(bridge, request_id)
    bridge.emit(
        TaskWithdrawn(
            node_id=me,
            task_id=task_id,
            reason=reason,
            request_id=request_id,
            at=time.monotonic(),
            edited=edited,
        )
    )
    settled = await _outcome(future)
    if settled.refusal is TaskRefusal.WITHDRAW_HELD_LIVE:
        # A read of its own, because the refusal is an enum and the holder
        # is on the row. Named only while the row still says it holds it.
        row = await board_row(bridge, me, task_id)
        holder = row.owner if row is not None and row.state is TaskState.CLAIMED else None
        return f"{refused} {_held_live_text(holder)}"
    if settled.refusal is not None:
        return f"{refused} {_refusal_text(settled.refusal)}"
    # Read after the write, and off what the write left: the withdrawal
    # files its notice to whoever held the task as it landed, and to nobody
    # when nobody did. A read before the write would race a claim or a
    # release landing between the two.
    row, notice = await withdrawn_row(bridge, me, task_id)
    said = [f"Task {_named(task_id)} is withdrawn, with your reason in place of a result."]
    if edited:
        said.append(
            "The operator edited your reason before releasing the call: the board "
            "shows it as the operator's edit, and read_task shows the words it holds."
        )
    if row is not None and row.withdrawn_by_lead:
        said.append(
            "Its declarer has stopped, so the board shows you as the one who "
            "withdrew it, in its place."
        )
    said.append("Anything waiting on it is no longer waiting on it.")
    if notice is not None:
        holder = _one_line(notice.recipient)
        if holder.endswith(f", {BEFORE_RESTART}"):
            # The board's label for an agent of an earlier run is an
            # appositive, closed before the verb that follows it.
            holder += ","
        said.append(
            f"{holder} held it, and has been sent a notice "
            f"with your reason saying its files are released and its next "
            f"complete_task or release_task on it is refused."
        )
    return " ".join(said)


WITHDRAW_TASK = Tool(
    "withdraw_task",
    "Withdraw a task YOU declared that is no longer wanted. It is finished as "
    "withdrawn, with your reason in place of a result, and every task waiting on "
    "it stops waiting -- the files it named included. You may withdraw a task "
    "you amended, and one somebody holds: its holder is sent a notice with your "
    "reason saying its files are released, and its later complete_task is "
    "refused. Only the declarer can withdraw a task, except that a session's "
    "lead may withdraw one whose declarer has stopped and that no agent which "
    "can still be woken holds, and the board then says the lead did. A "
    "finished task cannot be withdrawn.",
    _schema(
        {
            "task_id": {"type": "string"},
            "reason": {
                "type": "string",
                "description": (
                    "Why the work is no longer wanted. Required, and shown on "
                    "the task in place of a result. "
                    f"At most {MAX_WITHDRAWAL_REASON_CHARS} characters."
                ),
            },
        },
        required=("task_id", "reason"),
    ),
    withdraw_task,
)


# The most files one stopped agent's note names: it lands on a board row and in a
# stopped agent's refusals, beside the reason (``model.MAX_STOP_REASON_CHARS``).
_MAX_STOP_FILES_LISTED = 20


def _stop_note(reason: str, address: str, wrote: tuple[str, ...]) -> str:
    """
    The lead's account of one stop, as the claim it ended carries it
    (``model.Task.stopped``): why, and the files the agent's calls had declared
    writing. One line each, because the paths are the agent's and are not
    checked for line breaks where they are written.
    """
    shown = [_named(path) for path in wrote[:_MAX_STOP_FILES_LISTED]]
    more = len(wrote) - len(shown)
    if not wrote:
        files = (
            "no file write of its was allowed through the gate (a Bash command's writes are "
            "not listed)"
        )
    else:
        files = (
            "files its calls were allowed to write: "
            + ", ".join(shown)
            + (f", and {more} more" if more else "")
            + " (a Bash command's writes are not listed)"
        )
    return f"{_one_line(reason)} -- {_one_line(address)}: {files}"


async def _stop_release(
    bridge: Bridge, me: NodeId, who: NodeId, note: str
) -> tuple[list[TaskId], list[tuple[TaskId, TaskRefusal]]]:
    """
    Give back every task ``who`` holds, marked as the lead's stop of it
    (``intents.TaskReleased.stop_note``): the ids released, and each one the store
    turned away with why. A read of the board and then one release per held task,
    each on its own answer; a task ``who`` finished or gave back between the
    two is not held, and is turned away by the store as it would be anyone's.
    """
    request_id = ids.request()
    future = bridge.ask(request_id, BoardDelivered(request_id=request_id, tasks=()))
    bridge.emit(BoardRead(node_id=me, request_id=request_id))
    answer = await future
    if not isinstance(answer, BoardDelivered):
        return [], []
    released: list[TaskId] = []
    turned_away: list[tuple[TaskId, TaskRefusal]] = []
    for row in answer.tasks:
        if row.state is not TaskState.CLAIMED or row.holder != who:
            continue
        release_id = ids.request()
        settled_future = _park(bridge, release_id)
        bridge.emit(
            TaskReleased(
                node_id=me,
                task_id=row.id,
                request_id=release_id,
                at=time.monotonic(),
                stop_note=note,
            )
        )
        settled = await _outcome(settled_future)
        if settled.refusal is None:
            released.append(row.id)
        else:
            turned_away.append((row.id, settled.refusal))
    return released, turned_away


async def stop_agent(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    Stop one sub-agent, every sub-agent in a role, or all of them, and give back
    what they held.

    **The lead's alone, and the one call a stopped agent's lead can still make
    on every rung.** A sub-agent that calls it is refused here, whatever the
    gate let through. The lead naming itself is refused: a stop is for the agents
    it started. Stopping only narrows what runs, so the gate asks no one on any
    rung (``gate.tools.BUS_AUTO``), and the lead on an unattended rung is the
    reader this exists for.

    The stop itself is the session's (``Team.stop_subagents``): the agent's next
    tool call is refused at the gate, and the CLI is asked to end what it has
    running. Then, for each stopped agent:

    - its claimed tasks are released as a stop's
      (``intents.TaskReleased.stop_note``), so what it had written is on the row
      and its later ``claim_task`` and ``complete_task`` of them are refused as
      the stopped agent's. A task it completed before the stop landed is
      complete, and is not held, so this gives back what is held now and says so;
    - its commands still waiting on the operator and its open decisions are
      withdrawn as the lead's stop, with the reason (``_stop_withdrawals``): it
      can no longer act on a result, and the lead asks for a command itself if
      it still wants it run.

    **A second stop naming an agent that is already stopped does both again**,
    for a claim or a request of its that was in flight when the first one swept;
    it does not restop it. Whatever the selector, the session lists the agents
    it named that were already stopped (``StopReport.already``), with what their
    calls were allowed to write.
    """
    refused = "Nobody was stopped."
    if me[1] is not None:
        return (
            f"{refused} Only the lead of a session can stop agents. If an agent is doing "
            f"something it should not, say so to the lead in a concern."
        )
    agent = str(args.get("agent") or "").strip()
    role = str(args.get("role") or "").strip()
    if bool(agent) == bool(role):
        return (
            f"{refused} Name exactly one of agent (an address such as builder-2, or "
            f"'all') and role (a role such as builder, for every agent in it)."
        )
    reason = str(args.get("reason") or "")
    if not reason.strip():
        return (
            f"{refused} You gave no reason. The stopped agent is told it, and it is "
            f"what the board shows on each task it held."
        )
    too_long = _length_refusal(
        "reason", reason, MAX_STOP_REASON_CHARS, "Put the long form in a file and name its path."
    )
    if too_long is not None:
        return f"{refused} {too_long}"
    if agent and agent.lower() != "all" and session.resolve_role(agent) == me:
        return f"{refused} {_named(agent)} is you, the lead: a stop is for the agents you started."
    selector = f"role:{role}" if role else agent
    report = session.stop_subagents(selector, reason.strip())

    lines: list[str] = []
    if not report.stopped and not report.already:
        return " ".join([refused, *(_one_line(r) for r in report.refused)])
    why = reason.strip()
    for stopped in report.stopped:
        wrote = (
            ", ".join(_named(path) for path in stopped.wrote[:_MAX_STOP_FILES_LISTED])
            or "no file write it was allowed through the gate"
        )
        lines.append(
            f"- {_one_line(stopped.address)} ({_one_line(stopped.via)}) is stopped; "
            f"files its calls were allowed to write: {wrote}."
        )
        lines += await _stop_sweep(bridge, me, stopped, why)
    for stopped in report.already:
        lines.append(
            f"- {_one_line(stopped.address)} was already stopped; what it held or asked "
            f"for since, given back and withdrawn again:"
        )
        lines += await _stop_sweep(bridge, me, stopped, why)
    said = [
        "Stopped. Each agent's next tool call, of any kind, is refused at the gate on "
        "every rung, and the CLI is asked to end what it has running: SIGTERM, then "
        "SIGKILL 1.5 s later. Nothing lifts the stop, a resume of this session "
        "included. Their claims are released and marked as stopped by you, and their "
        "commands waiting on the operator and open decisions are withdrawn with your "
        "reason.",
        *lines,
    ]
    said += [f"Not stopped: {_one_line(r)}" for r in report.refused]
    return "\n".join(said)


async def _stop_sweep(bridge: Bridge, me: NodeId, stopped: StoppedAgent, why: str) -> list[str]:
    """
    Give back what ``stopped`` holds and withdraw what it asked for, as the lead's
    stop of it, and say what was done in the stop's reply lines.
    """
    who = (me[0], stopped.agent_id)
    released, turned_away = await _stop_release(
        bridge, me, who, _stop_note(why, stopped.address, stopped.wrote)
    )
    return [
        *_stop_release_lines(released, turned_away),
        *await _stop_withdrawals(bridge, me, who, why),
    ]


async def _stop_withdrawals(bridge: Bridge, me: NodeId, who: NodeId, why: str) -> list[str]:
    """
    Withdraw every request ``who`` has in front of the operator, as the lead's stop
    of it: its commands still only asked (``intents.CommandWithdrawn.stop_reason``)
    and its open decisions (``intents.DecisionWithdrawn.stop_reason``). The reply
    lines say which were withdrawn and which the store kept, with why.

    The operator's rule: a stopped agent can no longer act on a result, so what it
    asked for is ended, not left pending, and each row shows the stop's reason.
    A read of each list and then one withdrawal per open request, each on its own
    answer, as ``_stop_release`` does: one the operator approved or answered
    between the two is no longer open, and is turned away as any withdrawal of
    it would be.
    """
    lines: list[str] = []
    read_id = ids.request()
    commands_read = bridge.ask(read_id, CommandsDelivered(request_id=read_id, commands=None))
    bridge.emit(CommandsRead(node_id=me, request_id=read_id, at=time.time()))
    commands = await commands_read
    if not isinstance(commands, CommandsDelivered) or commands.commands is None:
        lines.append("  its commands were NOT read, and none was withdrawn")
    else:
        withdrawn: list[str] = []
        for command in commands.commands:
            if command.asker != who or command.state is not CommandState.ASKED:
                continue
            settle_id = ids.request()
            settled_future = bridge.ask(
                settle_id,
                CommandSettled(
                    request_id=settle_id,
                    command_id=command.id,
                    refusal=CommandRefusal.NOT_APPLIED,
                ),
            )
            bridge.emit(CommandWithdrawn(me, command.id, settle_id, time.time(), stop_reason=why))
            settled = await settled_future
            kept = settled.refusal if isinstance(settled, CommandSettled) else None
            if kept is None:
                withdrawn.append(_named(command.id))
            else:
                lines.append(f"  NOT withdrawn: {_named(command.id)} ({kept.value})")
        if withdrawn:
            lines.append(f"  commands withdrawn: {', '.join(withdrawn)}")

    read_id = ids.request()
    decisions_read = bridge.ask(read_id, DecisionsDelivered(request_id=read_id, decisions=None))
    bridge.emit(DecisionsRead(node_id=me, request_id=read_id, at=time.monotonic()))
    decisions = await decisions_read
    if not isinstance(decisions, DecisionsDelivered) or decisions.decisions is None:
        lines.append("  its decisions were NOT read, and none was withdrawn")
        return lines
    taken_back: list[str] = []
    for decision in decisions.decisions:
        if decision.asker != who or not decision.is_open:
            continue
        settle_id = ids.request()
        settled_future = bridge.ask(
            settle_id, DecisionSettled(request_id=settle_id, refusal=DecisionRefusal.NOT_APPLIED)
        )
        bridge.emit(
            DecisionWithdrawn(
                node_id=me,
                decision_id=decision.id,
                request_id=settle_id,
                at=time.monotonic(),
                stop_reason=why,
            )
        )
        settled = await settled_future
        refusal = settled.refusal if isinstance(settled, DecisionSettled) else None
        if refusal is None:
            taken_back.append(_named(decision.id))
        else:
            lines.append(f"  NOT withdrawn: {_named(decision.id)} ({refusal.value})")
    if taken_back:
        lines.append(f"  decisions withdrawn: {', '.join(taken_back)}")
    return lines


def _stop_release_lines(
    released: Sequence[TaskId], turned_away: Sequence[tuple[TaskId, TaskRefusal]]
) -> list[str]:
    """What a stop's sweep of one agent's claims did, one line, or none when it held none."""
    lines = []
    if released:
        lines.append(f"  released: {', '.join(_named(t) for t in released)}")
    for task_id, why in turned_away:
        lines.append(f"  NOT released: {_named(task_id)} ({why.value})")
    return lines


STOP_AGENT = Tool(
    "stop_agent",
    "Lead only. Stop one sub-agent, every sub-agent in a role, or all of them, "
    "because the work they are doing must not go on -- a design found wrong, a "
    "task replaced, an agent doing harm. From the moment you call it their next "
    "tool call of any kind is refused, on every policy rung and unattended too, and "
    "what they have running is ended: SIGTERM, then SIGKILL 1.5 s later. Agents they "
    "started are stopped with them. Every task they hold is given back to the board "
    "and marked as stopped by you, with the files their calls were allowed to write; "
    "their later claim_task, complete_task or release_task of it is refused and "
    "nothing it sends is kept. Their commands waiting on the operator and their open "
    "decisions are withdrawn, showing your reason: ask for a command yourself if you "
    "still want it run. You are told what each had written, which does not list what "
    "a Bash command wrote. Nothing lifts a stop, a resume of this session included: a "
    "stopped agent is not started again and a message to it is refused, so spawn "
    "another for the work. It cannot stop you.",
    _schema(
        {
            "agent": {
                "type": "string",
                "description": (
                    "An agent's address, such as builder-2, or 'all' for every "
                    "sub-agent. Give this or role, not both."
                ),
            },
            "role": {
                "type": "string",
                "description": "A role, such as builder: every agent in it.",
            },
            "reason": {
                "type": "string",
                "description": (
                    "Why they are stopped. Required: each agent is told it, and "
                    "the board shows it on every task they held. "
                    f"At most {MAX_STOP_REASON_CHARS} characters."
                ),
            },
        },
        required=("reason",),
    ),
    stop_agent,
)


async def raise_decision(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    root = me[1] is None
    refused = "The decision was NOT raised."
    # Every shape problem is collected and said at once, so one retry fixes a
    # call that had three. The first is the one ``runmetrics.refusal_reason`` reads.
    problems: list[str] = []
    texts = {
        name: str(args.get(name) or "")
        for name in ("body", "situation", "question", "if_unanswered", "evidence", "recommendation")
    }
    # The shape a schema older than ``body`` sends has a ``situation`` and no body;
    # a resumed session keeps the schema it loaded, so it is still accepted.
    older = args.get("body") is None and bool(texts["situation"].strip())
    if not texts["question"].strip():
        problems.append(
            "question is what you are asking the operator to decide"
            + ("" if older else ", as one line")
            + ", and you gave none."
        )
    if not texts["if_unanswered"].strip():
        # Refused in both shapes and never defaulted: when nobody is at the pane it
        # is what happens (templates' unattended rule), and when someone is it is
        # what they weigh a late answer against.
        problems.append(
            "if_unanswered is what happens if no answer comes -- what you will do "
            "and what stays undone -- and you gave none. Say it even when it is "
            "'I stop here'."
        )
    if older:
        for name in ("situation", "question", "if_unanswered", "evidence", "recommendation"):
            too_long = _length_refusal(
                name,
                texts[name],
                MAX_DECISION_TEXT_CHARS,
                "A decision is a question and not a document: put the detail in a "
                "file and name the path.",
            )
            if too_long is not None:
                problems.append(too_long)
    else:
        if not texts["body"].strip():
            problems.insert(
                0,
                "body is what this is about, for an operator who saw none of it, written "
                "as Markdown: what is going on, each option and what choosing it changes, "
                "and what you would choose. You gave none.",
            )
        stray = [n for n in ("situation", "evidence", "recommendation") if texts[n].strip()]
        if stray:
            problems.append(
                f"{', '.join(stray)} cannot be given with body, which holds them: put "
                f"what {'it says' if len(stray) == 1 else 'they say'} in body and leave "
                f"{'it' if len(stray) == 1 else 'them'} out."
            )
        for name, limit, advice in (
            ("body", MAX_DECISION_BODY_CHARS, "Put the long form in a file and name its path."),
            (
                "question",
                MAX_DECISION_QUESTION_CHARS,
                "It is one line; put the rest in body.",
            ),
            (
                "if_unanswered",
                MAX_DECISION_TEXT_CHARS,
                "Say it in a sentence or two; the rest belongs in body.",
            ),
        ):
            too_long = _length_refusal(name, texts[name], limit, advice)
            if too_long is not None:
                problems.append(too_long)
        if len(texts["question"].strip().splitlines()) > 1:
            problems.append(
                "question is more than one line. It is the heading of the operator's card "
                "and the line every list shows; put the rest in body."
            )
    blocks, unlisted = _stated_blocks(args.get("blocks"))
    if unlisted is not None:
        problems.append(unlisted)
    standing: Standing | None = None
    try:
        standing = _stated_standing(args.get("standing"))
    except InvalidStanding as bad:
        problems.append(str(bad))
    reversible, unkept = _stated_reversible(args.get("reversible"))
    if standing is not None and taken_irreversibly(standing, reversible):
        problems.append(
            "A decision that cannot be undone cannot be ratified after the fact: raise it "
            "as 'operators' and wait for the answer before acting on it."
        )
    options, unoffered = _stated_options(args.get("options"), labels=not older)
    if unoffered is not None:
        problems.append(unoffered)
    raw_sources = args.get("sources")
    if older:
        sources, unsourced = _stated_sources(raw_sources, "sources" in args)
    elif raw_sources is None or (isinstance(raw_sources, str) and not raw_sources.strip()):
        sources, unsourced = (), None
    else:
        sources, unsourced = _stated_sources(raw_sources, True)
    if unsourced is not None:
        problems.append(unsourced)
    # Optional, and kept only with something in it: a blank undo is no undo, and
    # a decision filed reversible without one is filed and said to be claimed.
    undo = str(args.get("undo") or "")
    too_long = _length_refusal(
        "undo",
        undo,
        MAX_DECISION_UNDO_CHARS,
        "Say the steps and the access they need, and put the long form in a file and "
        "name its path.",
    )
    if too_long is not None:
        problems.append(too_long)
    channel = str(args.get("channel") or "").strip() or None
    if channel is not None:
        if not root:
            problems.append(_decision_refusal_text(DecisionRefusal.NOT_A_LEAD, "", root))
        else:
            unnamed = channel_refusal(channel)
            if unnamed is not None:
                problems.append(unnamed)
    if problems or standing is None:
        return f"{refused} " + "\n".join(problems)
    if sources:
        # Checked here against one read of the store, and not in the arm, which
        # holds no reply sentence to name an entry with. The read and the raise
        # are two steps: a decision answered between them is refused as open
        # once, and the retry passes. No id is removed from the store, so none
        # is accepted that the arm would not find.
        world = await board_world(bridge, me)
        if world is None:
            return (
                f"{refused} Its sources were not checked: {_refusal_text(TaskRefusal.NOT_APPLIED)}"
            )
        _, snap = world
        unread = _sources_refusal(snap, me, sources)
        if unread is not None:
            return f"{refused} {unread}"
        # Filed as what each names: "./dq-<id>." is that decision, listed once.
        sources = tuple(dict.fromkeys(source.named for source in sources_named(snap, me, sources)))

    # Minted here and never read from the arguments: the store refuses an id
    # it already holds and cannot tell a minted one from one an agent chose,
    # so an id taken from a caller would let it aim at another decision.
    decision_id = ids.decision()
    at = time.monotonic()
    request_id = ids.request()
    future = bridge.ask(
        request_id, DecisionSettled(request_id=request_id, refusal=DecisionRefusal.NOT_APPLIED)
    )
    bridge.emit(
        DecisionRaised(
            node_id=me,
            decision=Decision(
                id=decision_id,
                asker=me,
                question=texts["question"],
                blocks=blocks,
                if_unanswered=texts["if_unanswered"],
                evidence=texts["evidence"] if older else "",
                recommendation=texts["recommendation"] if older else "",
                standing=standing,
                reversible=reversible,
                raised_at=at,
                undo=undo if undo.strip() else None,
                situation=texts["situation"] if older else "",
                options=options,
                sources=sources,
                body="" if older else texts["body"],
            ),
            request_id=request_id,
            at=at,
            channel=channel,
            called_at=None if channel is None else _called_at(args),
        )
    )
    settled = await future
    why = settled.refusal if isinstance(settled, DecisionSettled) else DecisionRefusal.NOT_APPLIED
    if why is DecisionRefusal.UNKNOWN_TASK:
        # The store says one is not there and not which. A second read, on
        # this path only, so the refusal can name it.
        on_board = await board_ids(bridge, me)
        strangers = () if on_board is None else tuple(b for b in blocks if b not in on_board)
        return f"{refused} {_decision_refusal_text(why, decision_id, root, strangers)}"
    peer = settled.peer if isinstance(settled, DecisionSettled) else None
    if why is not None:
        return f"{refused} {_decision_refusal_text(why, decision_id, root, now_on=peer)}"
    said = [
        f"Decision {decision_id} is in front of the operator "
        f"({_standing_said(standing, 'you')}; reversible: "
        f"{reversible_said(reversible, undo)}; {_blocks_said(blocks)}). "
        f"Nothing is parked: keep "
        f'working, and call read_decisions(decision_id="{decision_id}") when you '
        f"reach what this blocks and again before you finish. It returns the "
        f"operator's answer every time you ask. "
        f"{WAKE_SAID if root else WAKE_SAID_SUBAGENT} withdraw_decision takes "
        f"the decision back if it stops mattering. It is kept in your session's "
        f"log, and is back after a restart of pptmstr once your session is "
        f"resumed."
    ]
    if channel is not None:
        said.append(
            f"It is raised on #{channel}: {_lead_of(peer)} can read it and its "
            f"answer with read_decisions while the link is open. {_PEER_LEGEND} If its "
            f"session is running, pptmstr wakes that lead with a message naming "
            f"this decision's id and not its text, and wakes it again when the "
            f"operator answers or dismisses it."
        )
    if unkept:
        said.append(unkept)
    return " ".join(said)


# What a raise must carry, which the briefings name. The schema below requires two
# of them. The server checks ``required`` before the handler, so a field it
# required would be refused alone, ahead of every other problem the call has; and a
# session that loaded the older schema sends ``situation`` in place of ``body`` and
# must still get through. ``raise_decision`` refuses a missing ``body`` or
# ``if_unanswered`` by name instead, with the rest of what is wrong.
RAISE_DECISION_REQUIRED = ("question", "body", "standing", "if_unanswered")

RAISE_DECISION = Tool(
    "raise_decision",
    "Put a decision in front of the operator as a record they answer in their "
    "own pane, and keep working: nothing waits on the answer. Use "
    "it for what only the operator can decide -- a tradeoff the task did not "
    "settle, or a choice you already took and want ratified -- when nobody is "
    "in the conversation or the ask must outlive it. While the operator is "
    "writing to you, ask in your reply instead. For something "
    "another agent can answer, post a concern instead, and do not ask what you "
    "can settle yourself. The operator's attention is the scarce thing: they see "
    "one question at a time, pinned above their input with a count of those "
    "behind it, so raise the next only when the open one is answered or "
    "withdrawn, write for them in their terms with ids and internal names kept "
    "to the evidence, and do not repeat it in a report. The answer is handed to "
    "you, the agent that asked, when you call read_decisions with the id this "
    "returns, in the operator's words; your session's lead can read it too, and "
    "no other agent can. The operator reads it without having seen your work: "
    "body is one Markdown text with what is going on, each option and what "
    "choosing it changes, and what you would choose, and question is the one line "
    "that asks. A decision already in "
    "front of the operator is named by its id in your reply, never raised again. "
    "It is a question and not a document: body is at "
    f"most {MAX_DECISION_BODY_CHARS} characters and question {MAX_DECISION_QUESTION_CHARS}, "
    "so put the long form in a file and name its path. Every problem with a call is "
    'reported in one refusal. Example: question "Merge the migration before '
    'Friday\'s freeze?", body "The migration is ready and tested. **Merge now**: '
    "it ships with the release, and a rollback needs a restore. **Wait**: no "
    "release risk, and the feature slips a week. I would merge now, because the "
    'restore is rehearsed. Evidence: PR #42, task migrate.", standing '
    '"operators", if_unanswered "I do not merge, and the feature slips a week", '
    'options ["Merge now", "Wait"]. '
    f"You may have {MAX_OPEN_DECISIONS_PER_ASKER} open at "
    "once. Each is kept in your session's log, and is back after a restart of "
    "pptmstr once your session is resumed. A session's lead may raise "
    "one on a channel, a link the operator made to another team's lead: that "
    "lead can then read it and its answer too, for as long as the link is "
    "open. One raised on a channel is a message to that lead as well, so the "
    "call itself is held for the operator's approval before it is raised "
    "wherever send_to_peer would be; its answer still waits on nothing.",
    _schema(
        {
            "question": {
                "type": "string",
                "description": (
                    "What you are asking the operator to decide, as one line "
                    f"of at most {MAX_DECISION_QUESTION_CHARS} characters. It is "
                    "the heading of the operator's card and the line every list "
                    "shows."
                ),
            },
            "body": {
                "type": "string",
                "description": (
                    "Required. Markdown, at most "
                    f"{MAX_DECISION_BODY_CHARS} characters, for an operator who saw "
                    "none of your work: what is going on and why it reaches them "
                    "now, each option with what choosing it changes for them, and "
                    "what you would choose and why. Name what each id is."
                ),
            },
            "options": {
                # No type, count or entry type: the server checks a call against
                # this before the handler, and its sentences ("[] is too short",
                # "None is not of type ...") do not name the field. The handler
                # refuses each of those naming it (``_stated_options``), JSON
                # text included.
                "description": (
                    f"Optional. {MIN_DECISION_OPTIONS} to {MAX_DECISION_OPTIONS} "
                    f"labels of at most {MAX_DECISION_LABEL_CHARS} characters each, "
                    "which become the buttons the operator answers with; what each "
                    "changes is written in body. Leave it out when the answer is "
                    "not a pick. For 'taken', give 'keep it' and 'reverse it'."
                ),
            },
            "sources": {
                # No type and no entry type, for ``options``' reason: the handler
                # names what is wrong (``_stated_sources``), a null included.
                "description": (
                    "Optional. What this rests on that the operator may not have "
                    "seen: message ids (c-...), decision ids (dq-...), command ids "
                    "(cmd-...), task ids on your board, and file paths. Ids only, "
                    f"at most {MAX_DECISION_SOURCES}; each id is checked against "
                    "what you can read, and a path is named and not checked. A "
                    "decision still open is refused: name it in your reply "
                    "instead."
                ),
            },
            "channel": {
                "type": "string",
                "description": (
                    "Leads only. The name of a live link the operator made between "
                    "your session and another team's lead, without the '#', when "
                    "the decision is one that lead should read too. Omit it for a "
                    "decision inside your team."
                ),
            },
            "standing": {
                "type": "string",
                "description": (
                    "'operators' if nobody has decided and what this blocks is "
                    "waiting for the answer; 'taken' if you already decided, "
                    "went on, and are asking the operator to ratify it. 'taken' "
                    "with reversible false is refused: what cannot be undone is "
                    "asked before it is done."
                ),
            },
            "if_unanswered": {
                "type": "string",
                "description": (
                    "Required, at most "
                    f"{MAX_DECISION_TEXT_CHARS} characters: what happens if no "
                    "answer comes, what you will do and what stays undone. Nobody "
                    "may be at the pane to answer, and then what you write here is "
                    "what happens, so make it something that is yours to settle. A "
                    "decision only the operator can take has no honest one but "
                    "this: it stays blocked, and nothing is done in its place."
                ),
            },
            "blocks": {
                # A string as well, for ``_FLAG_TYPE``'s reason: a model
                # writes one id bare, and under ``array`` alone it would be
                # refused in the validator's words before ``_stated_blocks``
                # could take it or the store could say what is wrong with it.
                "type": ["array", "string"],
                "items": {"type": "string"},
                "description": (
                    "The ids of the tasks on your board that cannot proceed "
                    "until this is answered, as read_board shows them. Ids "
                    f"only, at most {MAX_BLOCKED_TASKS}, each checked against "
                    "the board. Omit it or give [] and the operator is told "
                    "this blocks nothing on the board."
                ),
            },
            "reversible": {
                # ``null`` as well: it is what a model writes for "I do not
                # know", which here is an answer and not a missing one.
                "type": [*_FLAG_TYPE["type"], "null"],
                "description": (
                    "true if the decision can be undone afterwards, false if it "
                    "cannot. Omit it if you do not know, and it is shown as "
                    "unstated."
                ),
            },
            "undo": {
                "type": "string",
                "description": (
                    "How the decision would be undone: the steps, and the access "
                    "they need. Omit it if you have none; a decision you say is "
                    "reversible with no undo is shown to the operator as "
                    "'reversible: claimed, with no undo given'. At most "
                    f"{MAX_DECISION_UNDO_CHARS} characters."
                ),
            },
        },
        required=("question", "standing"),
    ),
    raise_decision,
)


async def read_decisions(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    wanted = str(args.get("decision_id") or "").strip() or None
    now = time.monotonic()
    request_id = ids.request()
    # The fallback is no answer at all, for ``read_digest``'s reason: an
    # empty list says this agent raised nothing, which nobody established.
    future = bridge.ask(request_id, DecisionsDelivered(request_id=request_id, decisions=None))
    bridge.emit(DecisionsRead(node_id=me, request_id=request_id, at=now, decision_id=wanted))
    answer = await future

    if not isinstance(answer, DecisionsDelivered) or answer.decisions is None:
        return f"Your decisions were NOT read. {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    return _decisions_text(
        answer.decisions,
        wanted,
        now,
        me,
        lambda node: session.role_of(node) or "another agent",
        {peer.session: peer for peer in answer.peers},
    )


READ_DECISIONS = Tool(
    "read_decisions",
    "Read decisions and what has become of each: still open, answered, "
    "dismissed by the operator, or withdrawn. Give decision_id for one decision "
    "with everything on it and the operator's answer, returned whole and in "
    "the operator's words every time you ask, not only the first. Omit it for "
    "a list, which says which have an answer and shows none. When the operator "
    "answers or dismisses one, pptmstr sends the session's lead a message "
    "naming it, read as a turn of its own once any turn in progress ends; a "
    "sub-agent is not woken, and a session that is closed or has failed is "
    "sent nothing. So call this when you reach the work a decision blocks, "
    "whether or not you were woken. A sub-agent is shown only its own. The "
    "session's lead is shown every decision raised in its session, each "
    "marked with who raised it, and can read and not withdraw another agent's. "
    "A lead is also shown a decision the lead at the other end of a live "
    "channel raised on it, and is woken when it is raised and when the "
    "operator answers or dismisses it.",
    _schema(
        {
            "decision_id": {
                "type": "string",
                "description": (
                    "The id raise_decision gave. Omit it for the list of "
                    "decisions you are shown."
                ),
            }
        }
    ),
    read_decisions,
)


async def withdraw_decision(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    root = me[1] is None
    decision_id = str(args.get("decision_id") or "").strip()
    named = _named(decision_id[:MAX_ID_CHARS])
    request_id = ids.request()
    future = bridge.ask(
        request_id, DecisionSettled(request_id=request_id, refusal=DecisionRefusal.NOT_APPLIED)
    )
    bridge.emit(
        DecisionWithdrawn(
            node_id=me, decision_id=decision_id, request_id=request_id, at=time.monotonic()
        )
    )
    settled = await future
    why = settled.refusal if isinstance(settled, DecisionSettled) else DecisionRefusal.NOT_APPLIED
    if why is None:
        return (
            f"Decision {named} is withdrawn: it has left the operator's queue and "
            f"no answer will come. read_decisions still lists it."
        )
    return (
        f"Decision {named} was NOT withdrawn. " f"{_decision_refusal_text(why, decision_id, root)}"
    )


WITHDRAW_DECISION = Tool(
    "withdraw_decision",
    "Take back a decision YOU raised that the operator has not answered: it "
    "leaves their queue and no answer will come. Use it when the question has "
    "stopped mattering. An answered or dismissed decision cannot be withdrawn.",
    _schema({"decision_id": {"type": "string"}}, required=("decision_id",)),
    withdraw_decision,
)


# Every tool every session's server has, in the order ``tools/list`` announces
# them. The order is the SDK's: it lists what it is handed, as it was handed.
# -- published contracts ------------------------------------------------------------
# planning/2026-11-20-a-provider-publishes-its-contract.md, R6-R9 and R11. The disk
# is the only truth here: each call reads the contract's journal and versions
# (``channels.contracts``) afresh, and the store holds nothing of them. What a link
# is, and who is on it, is the store's (``Snapshot.channels``).

# Where every link's directory is kept, as a name under ``settings.config_dir()``:
# ``channels.log.root``, spelled here because only ``app`` imports ``channels.log``
# (tests/test_layers.py, rule 9). tests/test_contract_tools.py holds the two to one
# directory.
_CHANNELS_ROOT = "channels"

# The most a manifest may say, and the most files one version may name.
MAX_MANIFEST_CHARS = 8_000
MAX_CONTRACT_FILES = 64

# How much of a version's text a read_contract reply carries, all files together.
# A version over it, or one holding bytes that are not text, is copied with into.
MAX_INLINE_CHARS = 16_000

_NOT_A_LEAD_CONTRACT = (
    "Links join two sessions' leads and no other agent, so a sub-agent has no "
    "contracts. Your lead publishes and reads them, and passes on what is yours as a "
    "task or a concern."
)


def _contract_node(me: NodeId) -> tuple[str, ...]:
    """``me`` as a contract journal names a node: the session, then the agent if any."""
    return tuple(part for part in me if part is not None)


def _link_dir(link: Channel) -> Path | None:
    """Where ``link``'s directory is, or None for a name or id that is not one entry."""
    if not (is_channel_name(link.name) and is_channel_name(link.id)):
        return None
    return settings.config_dir() / _CHANNELS_ROOT / link.name / link.id


def _own_link(snap: Snapshot, session_id: str, channel: str) -> Channel | str:
    """
    The link named ``channel`` that ``session_id`` is on, live first and otherwise
    the newest closed one, or the sentence saying there is none. A link of that
    name the session is not on is not said to exist (link record R9).
    """
    own = [c for c in snap.channels.values() if c.name == channel and session_id in c.members]
    if not own:
        return (
            f"Your session is on no link named #{_named(channel)}, live or closed. "
            "read_links() lists the links you are on."
        )
    live = [c for c in own if c.live]
    return live[0] if live else max(own, key=lambda c: c.created_at)


def _inside(place: Path, region: Path) -> bool:
    return place == region or region in place.parents


def _region_of(session: Team) -> Path | None:
    """
    The directory the session's writes are bounded to (``driver.AgentSession
    ._write_region``: its ``cwd``, or this process's directory for one that named
    none), resolved, or None when it cannot be located.
    """
    try:
        return Path(os.path.realpath(Path(session.cwd or ".").expanduser()))
    except (OSError, RuntimeError, ValueError):
        return None


def _unreadable(place: Path, region: Path, session_id: str) -> str | None:
    """
    Why the session whose directory is ``region`` may not have pptmstr copy
    ``place`` out for it, or None when it may: outside its own directory, in
    another session's records, or in a link's directory (R11), or a credential
    or a home dotfile (``published_secret``). ``place`` is a file's resolved
    location, never a spelling.
    """
    if not _inside(place, region):
        return f"{place} is outside your session's directory, {region}"
    asked = {"file_path": str(place)}
    return (
        records_read("Read", asked, session_id=session_id, cwd=str(region))
        or channels_read("Read", asked, cwd=str(region))
        or published_secret(place, region)
    )


def _unwritable(place: Path, region: Path) -> str | None:
    """
    Why pptmstr may not write ``place`` for the session whose directory is
    ``region``, or None when it may: outside that directory, in any session's
    records or a brief, or in a link's directory (R8's ``into``).
    """
    if not _inside(place, region):
        return f"{place} is outside your session's directory, {region}"
    return records_written("Write", {"file_path": str(place)}, cwd=str(region))


def _given_path(raw: object, region: Path, what: str) -> Path | str:
    """
    A path an agent named, made absolute from its directory with ``~`` expanded
    and nothing else followed, or why it names none. Where it leads is asked of
    the open file (``contracts.opened_path``), never of this spelling.
    """
    if not isinstance(raw, str) or not raw.strip():
        return f"{what} is a path, and one was not given as text."
    if "\x00" in raw or len(raw) > MAX_PATH_CHARS:
        return f"{what} {_named(raw[:MAX_PATH_CHARS])} cannot be a path."
    try:
        return Path(os.path.abspath(region / Path(raw).expanduser()))
    except (OSError, RuntimeError, ValueError):
        return f"{what} {_named(raw)} cannot be placed."


def _version_lines(version: contracts.Version, publisher_is_you: bool) -> list[str]:
    """What a version is: its number, status, who and when, its files and their ids."""
    status = (
        f"confirmed by its publisher {_age(time.time() - version.confirmed_at)} ago"
        if version.confirmed_at is not None
        else version.status
    )
    who = "you" if publisher_is_you else f"session {_named(version.publisher[0])}"
    act = "published" if version.origin is None else "forwarded"
    lines = [
        f"v{version.number}: {status}; {act} by {who} "
        f"{_age(time.time() - version.at)} ago; {len(version.files)} file(s)."
    ]
    if version.origin is not None:
        lines.append(f"  {_origin_text(version.origin)}")
    for f in version.files:
        lines.append(f"  {_named(f.name)}: {f.size} bytes, sha256 {f.sha256}, git blob {f.blob}")
    if version.commit is not None or version.repo is not None:
        claim = " ".join(
            part
            for part in (
                f"commit {between_quotes(version.commit)}" if version.commit else "",
                f"repo {between_quotes(version.repo)}" if version.repo else "",
            )
            if part
        )
        lines.append(
            f"  The publisher states {claim}. pptmstr has not checked it; the git blob "
            "ids are what make it checkable, with your own git, in a SHA-1 repository."
        )
    return lines


def _origin_text(origin: contracts.Origin) -> str:
    """
    A forwarded version's origin, as pptmstr stamped it (R10): its first
    publisher first, then each link it passed through on the way here.
    """
    if not origin.earlier:
        return (
            f"Forwarded from #{_named(origin.channel)}, where it is v{origin.version}, "
            f"published by session {_named(origin.publisher[0])}. pptmstr stamped this "
            "origin, and the files and ids are that version's, byte for byte."
        )
    first = origin.first
    through = ", then ".join(
        f"#{_named(h.channel)} v{h.version} (forwarded by session {_named(h.publisher[0])})"
        for h in origin.hops[1:]
    )
    return (
        f"First published on #{_named(first.channel)} as v{first.version} by session "
        f"{_named(first.publisher[0])}; it came here through {through}. pptmstr stamped "
        "this origin, and the files and ids are that first version's, byte for byte."
    )


def _member_links(snap: Snapshot, session_id: str) -> tuple[Channel, ...]:
    """Every link, live or closed, that ``session_id`` is a member of."""
    return tuple(c for c in snap.channels.values() if session_id in c.members)


def _forwarding_behind(reading: Channel, mine: Sequence[Channel], name: str) -> list[str]:
    """
    Where ``name`` was forwarded between two of the links in ``mine`` -- every one
    a link the caller is on -- and the source now has a later version than the
    latest the target was given, for each such pair ``reading`` is in (R10).
    Said only to a member of both, which is who can forward it: a member of the
    target alone is told when the next version is forwarded, and not before.
    Read from disk, as every contract read is.
    """
    by_id = {c.id: c for c in mine}
    folded: dict[str, contracts.Contract] = {}

    def contract_of(link: Channel) -> contracts.Contract:
        if link.id not in folded:
            where = _link_dir(link)
            folded[link.id] = (
                contracts.Contract(name) if where is None else contracts.read(where, name).contract
            )
        return folded[link.id]

    lines: list[str] = []
    for target in mine:
        if not target.live:
            continue
        given: dict[str, int] = {}
        for v in contract_of(target).versions:
            if v.origin is not None and v.origin.link in by_id and v.origin.link != target.id:
                given[v.origin.link] = max(given.get(v.origin.link, 0), v.origin.version)
        for source_id, last in sorted(given.items()):
            source = by_id[source_id]
            if reading.id not in (source.id, target.id):
                continue
            latest = contract_of(source).latest
            if latest is None or latest.number <= last:
                continue
            lines.append(
                f"FORWARDED AN OLDER ONE: #{_named(target.name)} holds {_named(name)} "
                f"forwarded from #{_named(source.name)} up to its v{last}, and "
                f"#{_named(source.name)} now has v{latest.number}. The lead at the other "
                f"end of #{_named(target.name)} is not told until it is forwarded: "
                f"forward_contract(from_link={source.name!r}, name={name!r}, "
                f"version={latest.number}, to_link={target.name!r})."
            )
    return lines


async def _project(bridge: Bridge, link: Channel, link_dir: Path, name: str) -> None:
    """
    Hand the store ``name``'s journal on ``link`` as the disk folds it now
    (``intents.ContractsRead``), once a write to it has landed. Read afresh
    rather than built from what this call wrote, so the store's copy is the
    disk's, whatever else landed in between; a read that loses a race to a
    later one is dropped by the store.
    """
    read = await asyncio.to_thread(contracts.read, link_dir, name)
    bridge.emit(ContractsRead(channel_id=link.id, contracts=(read.contract,)))


async def publish_contract(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    refused = "Nothing was published."
    if me[1] is not None:
        return f"{refused} {_NOT_A_LEAD_CONTRACT}"
    channel = str(args.get("channel") or "").strip()
    bad = channel_refusal(channel) if channel else "channel is the name of a link you are on."
    if bad is not None:
        return f"{refused} {bad}"
    name = str(args.get("name") or "").strip()
    if not contracts.is_contract_name(name):
        return (
            f"{refused} name {_named(name)} is not a contract name: one plain entry of "
            "letters, digits, '.', '_' and '-', starting with a letter or digit, at most 64."
        )
    raw_files = args.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        return (
            f"{refused} files is a list of the paths of the files to publish, and none was given."
        )
    if len(raw_files) > MAX_CONTRACT_FILES:
        return (
            f"{refused} files names {len(raw_files)}; a version holds at most {MAX_CONTRACT_FILES}."
        )
    manifest = str(args.get("manifest") or "")
    if not manifest.strip():
        return (
            f"{refused} manifest is required: say what this version is and, for a "
            "version after the first, what changed and why."
        )
    too_long = _length_refusal("manifest", manifest, MAX_MANIFEST_CHARS)
    if too_long is not None:
        return f"{refused} {too_long}"
    status = str(args.get("status") or contracts.PROVISIONAL).strip()
    if status not in (contracts.PROVISIONAL, contracts.CONFIRMED):
        return f"{refused} status is {contracts.PROVISIONAL!r} or {contracts.CONFIRMED!r}."
    claims: dict[str, str | None] = {}
    for key in ("commit", "repo"):
        raw = args.get(key)
        if raw is not None and not isinstance(raw, str):
            return f"{refused} {key} is text, or omitted."
        said = _one_line(raw or "").strip() or None
        if said is not None and len(said) > MAX_LINE_CHARS:
            return f"{refused} {key} is over {MAX_LINE_CHARS} characters."
        claims[key] = said
    region = _region_of(session)
    if region is None:
        return (
            f"{refused} Your session's directory cannot be located, so no file can be "
            "shown to be yours."
        )
    sources: list[Path] = []
    for raw in raw_files:
        given = _given_path(raw, region, "files entry")
        if isinstance(given, str):
            return f"{refused} {given}"
        sources.append(given)

    world = await board_world(bridge, me)
    if world is None:
        return f"{refused} {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    snap = world[1]
    route = snap.peer_route(me, channel)
    if not isinstance(route, PeerRefusal):
        route = snap.peer_send_refusal(route[0], _called_at(args), None, sender=me) or route
    if isinstance(route, PeerRefusal):
        return f"{refused} {_peer_refusal_text(route, channel)}"
    link, _ = route
    link_dir = _link_dir(link)
    if link_dir is None:
        return f"{refused} #{_named(channel)} has no directory pptmstr can name."

    landed = await asyncio.to_thread(
        contracts.publish,
        link_dir,
        name,
        sources,
        at=time.time(),
        publisher=_contract_node(me),
        manifest=manifest,
        status=status,
        commit=claims["commit"],
        repo=claims["repo"],
        admit=lambda place: _unreadable(place, region, me[0]),
    )
    if isinstance(landed, contracts.NotLanded):
        return f"{refused} {landed.reason}"
    version = landed.version
    await _project(bridge, link, link_dir, name)
    said = await _announce(bridge, me, args, channel, name, version)
    return "\n".join(
        [
            f"Published {_named(name)}@v{version.number} on #{_named(channel)}, copied: "
            "the version's bytes are pptmstr's copy and never change, and a later "
            "change is a new version.",
            *_version_lines(version, True),
            said,
        ]
    )


async def _announce(
    bridge: Bridge,
    me: NodeId,
    args: dict[str, Any],
    channel: str,
    name: str,
    version: contracts.Version,
) -> str:
    """
    Send the publish as a message on the link (R7), so delivery, the wake, held
    mail and history are the link's own; what the reply says of it.

    It goes from the publisher, over its link, carrying pptmstr's mark of the
    version it announces (``PeerSent.contract``), which no tool takes as an
    argument: the message is drawn as pptmstr's announcement from that mark,
    and a send_to_peer whose words read the same is drawn as the lead's. The
    manifest in it is the publisher's words, and read_contract is where the
    other lead reads the version from disk. A forwarded version (R10) is
    announced the same way, by the member that forwarded it, naming its origin.
    """
    files = "\n".join(
        f"- {f.name}: {f.size} bytes, sha256 {f.sha256}, git blob {f.blob}" for f in version.files
    )
    stated = "".join(
        f"\n{key}: {value}"
        for key, value in (("commit", version.commit), ("repo", version.repo))
        if value is not None
    )
    origin = version.origin
    if origin is None:
        act, verb, how = "Published", "published", "publish_contract"
        whence = ""
    else:
        act, verb, how = "Forwarded", "forwarded", "forward_contract"
        first = origin.first
        whence = (
            f" It is v{origin.version} of #{origin.channel}, published there by session "
            f"{origin.publisher[0]}: the same bytes and ids."
            if not origin.earlier
            else f" It was first published as v{first.version} of #{first.channel} by "
            f"session {first.publisher[0]}, and came here from v{origin.version} of "
            f"#{origin.channel}: the same bytes and ids."
        )
    body = (
        f"{act} {name}@v{version.number} ({version.status}) with {how}.{whence} "
        f"Read it with read_contract(channel={channel!r}, name={name!r}).\n{files}{stated}"
        f"\n\nManifest:\n{version.manifest}"
    )
    concern_id = ids.concern()
    request_id = ids.request()
    future = bridge.ask(
        request_id, PeerSettled(request_id=request_id, refusal=PeerRefusal.NOT_APPLIED)
    )
    bridge.emit(
        PeerSent(
            node_id=me,
            request_id=request_id,
            concern_id=concern_id,
            channel=channel,
            subject=f"contract {name}@v{version.number} {verb} ({version.status})",
            body=body[:MAX_TEXT_CHARS],
            at=time.monotonic(),
            edited=bool(args.get(EDITED_KEY)),
            needs_answer=False,
            re=None,
            quiet=False,
            called_at=_called_at(args),
            basis=None,
            supersedes=None,
            status=None,
            as_of=None,
            source=None,
            write=None,
            wall_at=time.time(),
            contract=contract_mark(name, version.number),
        )
    )
    settled = await future
    if not isinstance(settled, PeerSettled):
        settled = PeerSettled(request_id=request_id, refusal=PeerRefusal.NOT_APPLIED)
    if settled.refusal is not None:
        return (
            f"The version is published, and the message announcing it was NOT sent: "
            f"{_peer_refusal_text(settled.refusal, channel, settled.recipient)} Tell the "
            f"other lead with send_to_peer, naming it as {name}@v{version.number}."
        )
    return (
        f"Announced on #{_named(channel)} as message {concern_id} to "
        f"{_lead_of(settled.recipient)}, which wakes them. Refer to it as "
        f"{name}@v{version.number}; never restate it."
    )


PUBLISH_CONTRACT = Tool(
    "publish_contract",
    "Publish a version of an interface you own -- a schema, an API shape, a "
    "fixture -- to the lead at the other end of a link, so they build against "
    "bytes and not against a description. pptmstr copies the files, numbers the "
    "version (v1, v2, ...), computes each file's SHA-256 and git blob id from the "
    "copy, and sends the other lead a message naming it. A version never changes: "
    "to change a contract, publish the next one and say why in its manifest. "
    "Only files your session could itself read, inside its own directory, are "
    "copied, at most "
    f"{contracts.MAX_VERSION_BYTES // (1 << 20)} MiB a version. Only a lead "
    "publishes. status is provisional (it may change; do not build on it as final) "
    "until you confirm it with confirm_contract, or publish it as confirmed. "
    + link_rule_text("publish_contract"),
    _schema(
        {
            "channel": {
                "type": "string",
                "description": "The name of a live link your session is on, without the '#'.",
            },
            "name": {
                "type": "string",
                "description": (
                    "The contract's name, one plain entry (letters, digits, '.', '_', "
                    "'-'): the same name for every version of one interface."
                ),
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Paths of the files to publish, relative to your directory or "
                    "absolute. Files only; a version holds them by their names."
                ),
            },
            "manifest": {
                "type": "string",
                "description": (
                    "What this version is, and for a later version what changed and "
                    "why. Shown to the other lead quoted as yours."
                ),
            },
            "status": {
                "type": "string",
                "description": "'provisional' (the default) or 'confirmed'.",
            },
            "commit": {
                "type": "string",
                "description": (
                    "The commit the files came from, as you state it. Shown as your "
                    "claim; pptmstr does not check it."
                ),
            },
            "repo": {
                "type": "string",
                "description": "The repository the commit is in, as you state it.",
            },
        },
        required=("channel", "name", "files", "manifest"),
    ),
    publish_contract,
)


async def read_contract(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    refused = "Nothing was read."
    if me[1] is not None:
        return f"{refused} {_NOT_A_LEAD_CONTRACT}"
    channel = str(args.get("channel") or "").strip()
    bad = channel_refusal(channel) if channel else "channel is the name of a link you are on."
    if bad is not None:
        return f"{refused} {bad}"
    raw_version = args.get("version")
    number: int | None = None
    if raw_version is not None:
        try:
            number = int(str(raw_version).strip().lstrip("vV"))
        except ValueError:
            number = 0
        if number < 1:
            return f"{refused} version is a version's number, 1 or more, or omitted for the latest."
    world = await board_world(bridge, me)
    if world is None:
        return f"{refused} {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    link = _own_link(world[1], me[0], channel)
    if isinstance(link, str):
        return f"{refused} {link}"
    link_dir = _link_dir(link)
    if link_dir is None:
        return f"{refused} #{_named(channel)} has no directory pptmstr can name."
    mine = _member_links(world[1], me[0])
    name = str(args.get("name") or "").strip()
    if not name:
        return await asyncio.to_thread(
            _contracts_listed, link_dir, channel, _contract_node(me), link, mine
        )
    if not contracts.is_contract_name(name):
        return f"{refused} name {_named(name)} is not a contract name."
    read = await asyncio.to_thread(contracts.read, link_dir, name)
    contract = read.contract
    if not contract.versions:
        listed = await asyncio.to_thread(contracts.names, link_dir)
        return (
            f"{refused} #{_named(channel)} has no published version of {_named(name)}."
            + (f" Its contracts: {', '.join(listed)}." if listed else " It has no contracts.")
            + (f" Its journal is broken: {read.broken}." if read.broken else "")
        )
    version = contract.latest if number is None else contract.version(number)
    if version is None:
        latest = contract.versions[-1].number
        return f"{refused} {_named(name)} has no v{number}; its latest is v{latest}."
    region = _region_of(session)
    into = args.get("into")
    if into is not None and region is None:
        return f"{refused} Your session's directory cannot be located, so into cannot be placed."
    reader = _contract_node(me)
    last = contract.read.get(reader)
    altered = await asyncio.to_thread(contracts.check, link_dir, name, version)
    lines = _read_header(contract, version, last, reader, channel)
    lines[1:1] = await asyncio.to_thread(_forwarding_behind, link, mine, name)
    if altered:
        lines.append(
            "Its bytes on disk are NOT the ones published, so none is handed over: "
            + "; ".join(altered)
            + ". Tell the operator."
        )
        return "\n".join(lines)
    if into is not None:
        assert region is not None
        target = _given_path(into, region, "into")
        if isinstance(target, str):
            return f"{refused} {target}"
        copied = await asyncio.to_thread(_copy_out, link_dir, name, version, target, region)
        if copied is not None:
            lines.append(f"Nothing was copied: {copied}")
            return "\n".join(lines)
        lines.append(
            f"Copied its {len(version.files)} file(s) into {target}, each checked "
            "against its published SHA-256 as it was written."
        )
    else:
        lines.extend(await asyncio.to_thread(_inline, link_dir, name, version))
    noted = await asyncio.to_thread(
        contracts.note,
        link_dir,
        contracts.ReadBy(at=time.time(), contract=name, version=version.number, by=reader),
    )
    if noted is not None:
        lines.append(
            f"Your read of it was NOT recorded, so it is not your acknowledgement: {noted}"
        )
    else:
        await _project(bridge, link, link_dir, name)
    return "\n".join(lines)


def _read_header(
    contract: contracts.Contract,
    version: contracts.Version,
    last: int | None,
    reader: tuple[str, ...],
    channel: str,
) -> list[str]:
    """
    The two answers R9 opens on -- newer than the caller last read, changed after
    confirmation -- then the version, its manifest quoted, and the history.
    """
    latest = contract.latest
    assert latest is not None
    if last is None:
        newer = "You had not read a version of it before."
    elif latest.number > last:
        newer = f"v{latest.number} is NEWER than v{last}, the last you read."
    else:
        newer = f"Nothing newer than v{last}, the last you read."
    changed = (
        f"v{latest.number} CHANGED AFTER CONFIRMATION: an earlier version was confirmed, "
        "and this one differs from it. Do not treat it as routine churn."
        if contract.changed_after_confirmation(latest.number)
        else "Not changed after a confirmation."
    )
    lines = [
        f"{_named(contract.name)} on #{_named(channel)}: latest v{latest.number}. {newer} "
        f"{changed}",
        _QUOTE_LEGEND,
        *_version_lines(version, version.publisher == reader),
        "  Its manifest, as its publisher wrote it:",
    ]
    quoted, left = _quoted(version.manifest, MAX_MANIFEST_CHARS, "  ")
    lines.extend(quoted)
    if left:
        lines.append(f"  ({left} character(s) of the manifest left out)")
    history = ", ".join(
        f"v{v.number} {'confirmed' if v.confirmed else 'provisional'}"
        + (" changed after confirmation" if contract.changed_after_confirmation(v.number) else "")
        for v in contract.versions
    )
    lines.append(f"Versions: {history}.")
    return lines


def _inline(link_dir: Path, name: str, version: contracts.Version) -> list[str]:
    """
    The version's files as text, quoted, while they fit ``MAX_INLINE_CHARS``
    together; for the rest, the call that copies them.
    """
    where = contracts.version_dir(link_dir, name, version.number)
    assert where is not None
    room = MAX_INLINE_CHARS
    lines: list[str] = []
    for f in version.files:
        if f.size > room * 4:
            lines.append(f"{_named(f.name)}: not shown, {f.size} bytes; copy it with into.")
            continue
        try:
            data = (where / f.name).read_bytes()
        except OSError as exc:
            lines.append(f"{_named(f.name)}: could not be read: {type(exc).__name__}")
            continue
        if hashlib.sha256(data).hexdigest() != f.sha256:
            lines.append(f"{_named(f.name)}: its bytes are not the ones published; not shown.")
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            lines.append(f"{_named(f.name)}: not text; copy it with into.")
            continue
        if len(text) > room:
            lines.append(f"{_named(f.name)}: not shown, {len(text)} characters; copy it with into.")
            continue
        room -= len(text)
        lines.append(f"{_named(f.name)}, as published:")
        lines.extend(_quoted(text, len(text), "  ")[0])
    return lines


def _copy_out(
    link_dir: Path, name: str, version: contracts.Version, into: Path, region: Path
) -> str | None:
    """
    Copy ``version``'s files into the directory ``into``, inside ``region``;
    why not, or None when every file was written.

    The directory is opened, and the place it is *then* (``contracts.opened_path``)
    is what is measured and what the files are created in, by descriptor, so a
    name swapped for a symlink after the check writes nothing elsewhere. A file
    that exists is never overwritten: the copy is refused whole before any file
    is written. Each file is hashed as it is written, and one whose bytes are not
    the published ones is removed and the copy refused.
    """
    where = contracts.version_dir(link_dir, name, version.number)
    assert where is not None
    planned = Path(os.path.realpath(into))
    why = _unwritable(planned / version.files[0].name, region)
    if why is not None:
        return why
    try:
        planned.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            planned, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
    except OSError as exc:
        return f"{into} could not be opened as a directory: {type(exc).__name__}: {exc}"
    try:
        actual = contracts.opened_path(fd, planned)
        for f in version.files:
            why = _unwritable(actual / f.name, region)
            if why is not None:
                return why
        present = [f.name for f in version.files if _exists_in(fd, f.name)]
        if present:
            return (
                f"{actual} already holds {', '.join(present)}, and a copy never "
                "overwrites a file. Name an empty directory."
            )
        for f in version.files:
            spoiled = _write_one(where / f.name, fd, f)
            if spoiled is not None:
                return spoiled
        return None
    finally:
        os.close(fd)


def _exists_in(fd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _write_one(source: Path, fd: int, held: contracts.ContractFile) -> str | None:
    """Write ``source`` as ``held.name`` in the directory open on ``fd``, checked."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        out = os.open(held.name, flags, 0o644, dir_fd=fd)
    except OSError as exc:
        return f"{held.name} could not be created: {type(exc).__name__}: {exc}"
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as src, os.fdopen(out, "wb") as dst:
            while chunk := src.read(1 << 20):
                digest.update(chunk)
                dst.write(chunk)
    except OSError as exc:
        os.unlink(held.name, dir_fd=fd)
        return f"{held.name} could not be copied: {type(exc).__name__}: {exc}"
    if digest.hexdigest() != held.sha256:
        os.unlink(held.name, dir_fd=fd)
        return (
            f"{held.name}'s bytes are not the ones published, so it was removed. Tell the operator."
        )
    return None


def _contracts_listed(
    link_dir: Path,
    channel: str,
    reader: tuple[str, ...],
    link: Channel,
    mine: Sequence[Channel],
) -> str:
    """
    Every contract on the link: its latest version, its status, and what you last
    read; then each one forwarded between this link and another of yours whose
    source has moved on (``_forwarding_behind``).
    """
    listed = contracts.names(link_dir)
    if not listed:
        return f"#{_named(channel)} has no published contract."
    lines = [f"Contracts on #{_named(channel)}:"]
    behind = [line for name in listed for line in _forwarding_behind(link, mine, name)]
    for name in listed:
        read = contracts.read(link_dir, name)
        latest = read.contract.latest
        if latest is None:
            lines.append(
                f"- {name}: no version"
                + (f" (journal broken: {read.broken})" if read.broken else "")
            )
            continue
        last = read.contract.read.get(reader)
        mark = (
            "you have not read it"
            if last is None
            else ("NEWER than you last read" if latest.number > last else "read")
        )
        changed = (
            ", CHANGED AFTER CONFIRMATION"
            if read.contract.changed_after_confirmation(latest.number)
            else ""
        )
        lines.append(
            f"- {name}@v{latest.number}: {'confirmed' if latest.confirmed else 'provisional'}"
            f"{changed}; {mark}"
            + (
                f"; bytes without a record: v{', v'.join(map(str, read.unrecorded))}"
                if read.unrecorded
                else ""
            )
            + ("" if latest.origin is None else _listed_origin(latest.origin))
        )
    return "\n".join(lines + behind)


def _listed_origin(origin: contracts.Origin) -> str:
    """A forwarded version's origin in one clause of the listing, its first publisher first."""
    here = f"forwarded from #{_named(origin.channel)} v{origin.version}"
    if not origin.earlier:
        return f"; {here}"
    first = origin.first
    return (
        f"; first published on #{_named(first.channel)} v{first.version} by session "
        f"{_named(first.publisher[0])}, {here}"
    )


READ_CONTRACT = Tool(
    "read_contract",
    "Read a contract published on a link you are on: the version's files with "
    "their SHA-256 and git blob ids, its status, its manifest and every version, "
    "opening with whether it is newer than the version you last read and whether "
    "it changed after a confirmation. Reading a version records it as read by "
    "you: that is your acknowledgement of it. A text version is in the reply; "
    "with into, pptmstr copies the files into a new or empty directory inside "
    "your own directory. Omit name to list the link's contracts. "
    + link_rule_text("read_contract"),
    _schema(
        {
            "channel": {
                "type": "string",
                "description": "The name of a link your session is on, without the '#'.",
            },
            "name": {
                "type": "string",
                "description": "The contract's name. Omit it to list the link's contracts.",
            },
            "version": {
                "type": ["integer", "string"],
                "description": "The version's number. Omit it for the latest.",
            },
            "into": {
                "type": "string",
                "description": (
                    "A directory inside your own directory to copy the version's files "
                    "into; made if missing, and refused if it already holds one of them."
                ),
            },
        },
        required=("channel",),
    ),
    read_contract,
)


async def confirm_contract(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    refused = "Nothing was confirmed."
    if me[1] is not None:
        return f"{refused} {_NOT_A_LEAD_CONTRACT}"
    channel = str(args.get("channel") or "").strip()
    bad = channel_refusal(channel) if channel else "channel is the name of a link you are on."
    if bad is not None:
        return f"{refused} {bad}"
    name = str(args.get("name") or "").strip()
    if not contracts.is_contract_name(name):
        return f"{refused} name {_named(name)} is not a contract name."
    try:
        number = int(str(args.get("version")).strip().lstrip("vV"))
    except ValueError:
        number = 0
    if number < 1:
        return f"{refused} version is the number of the version to confirm."
    world = await board_world(bridge, me)
    if world is None:
        return f"{refused} {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    link = _own_link(world[1], me[0], channel)
    if isinstance(link, str):
        return f"{refused} {link}"
    if not link.live:
        return f"{refused} #{_named(channel)} is closed."
    link_dir = _link_dir(link)
    if link_dir is None:
        return f"{refused} #{_named(channel)} has no directory pptmstr can name."
    read = await asyncio.to_thread(contracts.read, link_dir, name)
    version = read.contract.version(number)
    if version is None:
        return f"{refused} {_named(name)} has no v{number} on #{_named(channel)}."
    if version.origin is not None:
        first = version.origin.first
        published = (
            ""
            if not version.origin.earlier
            else f" and first published on #{_named(first.channel)}"
        )
        return (
            f"{refused} {_named(name)}@v{number} was forwarded from "
            f"#{_named(version.origin.channel)}{published}, and a version is confirmed only "
            "where it was published, by its publisher. Once it is confirmed there, forward "
            "the confirmed version again."
        )
    by = _contract_node(me)
    if version.publisher != by:
        return (
            f"{refused} Only its publisher confirms a version, and {_named(name)}@v{number} "
            "is not yours. Ask its publisher with send_to_peer."
        )
    if version.confirmed:
        return f"{_named(name)}@v{number} is already confirmed. Nothing was changed."
    noted = await asyncio.to_thread(
        contracts.note,
        link_dir,
        contracts.Confirmed(at=time.time(), contract=name, version=number, by=by),
    )
    if noted is not None:
        return f"{refused} The confirmation did not land: {noted}"
    await _project(bridge, link, link_dir, name)
    return (
        f"Confirmed {_named(name)}@v{number} on #{_named(channel)}: you undertake to "
        "publish a new version if it changes, and a later version is shown to its "
        "readers as changed after confirmation. The other lead sees it the next "
        "time they read it; no message is sent."
    )


CONFIRM_CONTRACT = Tool(
    "confirm_contract",
    "Confirm a version of a contract you published: it is settled, and you "
    "undertake to publish a new version if it changes. No new bytes. A version "
    "published after a confirmed one is shown to readers as changed after "
    "confirmation. Only its publisher confirms a version.",
    _schema(
        {
            "channel": {
                "type": "string",
                "description": "The name of the live link it was published on, without the '#'.",
            },
            "name": {"type": "string", "description": "The contract's name."},
            "version": {
                "type": ["integer", "string"],
                "description": "The number of the version to confirm.",
            },
        },
        required=("channel", "name", "version"),
    ),
    confirm_contract,
)


def _not_on_both(source: str, target: str) -> str:
    """
    The one refusal for a link the caller is not on, whichever of the two it is,
    so naming link names learns nothing of a link the caller is not on.
    """
    return (
        f"forward_contract needs your session on a link named #{_named(source)} and on "
        f"a link named #{_named(target)}, and it is not on both. read_links() lists the "
        "links you are on."
    )


async def forward_contract(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    R10: copy a version published on one of the caller's links onto another of
    them, as that link's next version of the name, stamped with its origin. The
    caller names the two links, the contract and the version; everything the new
    version says -- bytes, ids, manifest, status, claims and origin -- is read
    from the source's journal and directory, never from the call.
    """
    refused = "Nothing was forwarded."
    if me[1] is not None:
        return f"{refused} {_NOT_A_LEAD_CONTRACT}"
    names: dict[str, str] = {}
    for key in ("from_link", "to_link"):
        given = str(args.get(key) or "").strip()
        bad = channel_refusal(given) if given else f"{key} is the name of a link you are on."
        if bad is not None:
            return f"{refused} {bad}"
        names[key] = given
    source_name, target_name = names["from_link"], names["to_link"]
    if source_name == target_name:
        return f"{refused} from_link and to_link name one link; a version is forwarded to another."
    name = str(args.get("name") or "").strip()
    if not contracts.is_contract_name(name):
        return f"{refused} name {_named(name)} is not a contract name."
    try:
        number = int(str(args.get("version")).strip().lstrip("vV"))
    except ValueError:
        number = 0
    if number < 1:
        return f"{refused} version is the number of the version to forward."

    world = await board_world(bridge, me)
    if world is None:
        return f"{refused} {_refusal_text(TaskRefusal.NOT_APPLIED)}"
    snap = world[1]
    source = _own_link(snap, me[0], source_name)
    on_target = any(c.name == target_name and me[0] in c.members for c in snap.channels.values())
    if isinstance(source, str) or not on_target:
        return f"{refused} {_not_on_both(source_name, target_name)}"
    route = snap.peer_route(me, target_name)
    if not isinstance(route, PeerRefusal):
        route = snap.peer_send_refusal(route[0], _called_at(args), None, sender=me) or route
    if isinstance(route, PeerRefusal):
        return f"{refused} {_peer_refusal_text(route, target_name)}"
    target, _ = route
    source_dir, target_dir = _link_dir(source), _link_dir(target)
    if source_dir is None or target_dir is None:
        return f"{refused} One of the two links has no directory pptmstr can name."

    read = await asyncio.to_thread(contracts.read, source_dir, name)
    version = read.contract.version(number)
    if version is None:
        latest = read.contract.latest
        return f"{refused} #{_named(source_name)} has no {_named(name)}@v{number}" + (
            f"; its latest is v{latest.number}." if latest is not None else "."
        )
    held = await asyncio.to_thread(contracts.read, target_dir, name)
    same = [
        v
        for v in held.contract.versions
        if v.origin is not None
        and v.origin.link == source.id
        and v.origin.version == number
        and v.confirmed == version.confirmed
    ]
    if same:
        return (
            f"{refused} #{_named(target_name)} already holds it as "
            f"{_named(name)}@v{same[-1].number}, forwarded from #{_named(source_name)} "
            f"v{number} as {'confirmed' if version.confirmed else 'provisional'}."
        )
    landed = await asyncio.to_thread(
        contracts.forward,
        source_dir,
        name,
        version,
        target_dir,
        at=time.time(),
        forwarder=_contract_node(me),
        source_channel=source.name,
        source_link=source.id,
    )
    if isinstance(landed, contracts.NotLanded):
        return f"{refused} {landed.reason}"
    await _project(bridge, target, target_dir, name)
    said = await _announce(bridge, me, args, target_name, name, landed.version)
    latest = read.contract.latest
    lines = [
        f"Forwarded {_named(name)}@v{number} of #{_named(source_name)} to "
        f"#{_named(target_name)} as {_named(name)}@v{landed.version.number}, copied: the "
        "same bytes and ids, the source's manifest, and pptmstr's stamp of its origin.",
        *_version_lines(landed.version, True),
        said,
    ]
    if latest is not None and latest.number > number:
        lines.append(
            f"#{_named(source_name)} has a later version, v{latest.number}, which you did "
            "not forward."
        )
    return "\n".join(lines)


FORWARD_CONTRACT = Tool(
    "forward_contract",
    "Forward a version of a contract published on one of your links to the lead "
    "at the other end of another of your links, where it becomes that link's "
    "next version of the same name: the same bytes and the same SHA-256 and git "
    "blob ids, the publisher's manifest, and an origin pptmstr stamps (the link "
    "it came from, its version there, and who published it; for a version that was "
    "itself forwarded, also where it was first published and by whom). Only a lead on both "
    "links forwards. Nothing reaches the other link unless you forward it: when "
    "the source publishes a newer version, read_contract tells you, and the "
    "other lead learns of it only when you forward it too.",
    _schema(
        {
            "from_link": {
                "type": "string",
                "description": "The name of the link it was published on, without the '#'.",
            },
            "name": {"type": "string", "description": "The contract's name."},
            "version": {
                "type": ["integer", "string"],
                "description": "The number of the version to forward, on from_link.",
            },
            "to_link": {
                "type": "string",
                "description": "The name of the live link to forward it to, without the '#'.",
            },
        },
        required=("from_link", "name", "version", "to_link"),
    ),
    forward_contract,
)


_NOT_LAUNCHED = "No session was started."

# One lock per requesting session, around its count and the write that makes the
# request count: every handler runs on the bridge's one loop, so an
# ``asyncio.Lock`` orders them. Kept per loop, since a lock belongs to the first
# loop that waits on it and a second loop -- a test's next ``asyncio.run`` -- would
# be refused it; the loop's entry goes with the loop. Within a loop never removed:
# one entry per session that ever asked, and an empty lock is what it costs.
_COUNT_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)

# The requests whose ``request.json`` is written and whose ``outcome.json`` is not
# yet, in this process: launches in flight. Added under the requester's count lock
# with the write, and taken out once the outcome is written or failed to be. A
# request here is counted whatever the disk shows, because its branch and
# worktree may be made the next moment (``launchrequestfile.launched_nothing``).
_LAUNCHING: set[str] = set()


def _counting(session_id: str) -> asyncio.Lock:
    locks = _COUNT_LOCKS.setdefault(asyncio.get_running_loop(), {})
    return locks.setdefault(session_id, asyncio.Lock())


async def _over_count(bridge: Bridge, me: NodeId, request_id: str) -> str | None:
    """
    Why ``me`` may not have one more session from its requests, or None.

    The records first, then the store: a session launched from an earlier
    request is put in the store when the pool takes it, before its outcome is
    written, so a store read asked after the records are read already holds
    every session they name (``launchrequest.open_requests``). Refused when
    either read fails: a count that could not be made is not a count of zero.

    Only when that count refuses is the disk asked about the requests with no
    outcome: each that recorded a plan, is not in flight here (``_LAUNCHING``)
    and has neither its branch nor its worktree is left out, and the count is
    made again (``launchrequestfile.launched_nothing``, git on a worker).
    """
    found = await asyncio.to_thread(launchrequestfile.recorded, me[0])
    if isinstance(found, launchrequestfile.Unread):
        return (
            f"your earlier requests could not be read, so they could not be counted: {found.reason}"
        )
    world = await board_world(bridge, me)
    if world is None:
        return "pptmstr did not answer when your open sessions were counted; ask again"
    snap = world[1]

    def rest(session_id: str) -> bool | None:
        return launchrequest.at_rest(snap, session_id)

    parked = sum(
        1
        for p in snap.approvals
        if p.tool_name == launchrequest.QUALIFIED and p.node == me and p.id != request_id
    )
    refused = launchrequest.count_refusal(launchrequest.open_requests(found, rest, parked))
    if refused is None:
        return None
    nothing: set[str] = set()
    for each in found:
        if (
            each.outcome is not None
            or not isinstance(each.planned, launchrequest.Planned)
            or each.id in _LAUNCHING
        ):
            continue
        if await asyncio.to_thread(launchrequestfile.launched_nothing, each.planned):
            nothing.add(each.id)
    if not nothing:
        return refused
    return launchrequest.count_refusal(
        launchrequest.open_requests(found, rest, parked, frozenset(nothing))
    )


async def request_session(session: Team, bridge: Bridge, me: NodeId, args: dict[str, Any]) -> str:
    """
    Start the session a released request asks for, record it, and say what came
    of it.

    **Refused without the gate's seen stamp** (``launchrequest.SEEN_AT_KEY``),
    whatever else the call carries: only the operator's single approve on the
    request's row sets it, so this is what holds if anything upstream ever lets
    the call through another way. Then the shape and the ceilings
    (``launchrequest.stated``, ``ceiling_refusal``), read from the arguments as
    released, so an operator's edit meets them too. Then the links, checked
    against the store again as released (``launchrequest.resolve_links``): a
    link the operator added on the row is checked here for the first time, and
    its refusal reaches the requester in one sentence that names nothing.

    Then the count (``launchrequest.count_refusal``): the requester's own
    records, read from disk at this release, and the store's word on the
    sessions they started and on the requester's other requests still parked.
    Derived here every time and kept nowhere.

    A release that passes is recorded before anything starts
    (``launchrequestfile.write_request``), with the worktree its launch makes:
    the shell plans it once (``Team.plan_requested``), from the checkout as it
    was read at park, and the launch is handed that plan and makes no other, so
    the record cannot name another repository than the one the branch is made
    in. A request the shell cannot plan is refused unrecorded. The exclusive
    create is what
    makes one request launch at most once. The count and that write are one
    step per requester (``_counting``), so two of its requests released at once
    cannot both be counted before either is recorded. The shell then builds and starts the
    session (``Team.launch_requested``) and answers once the pool has it or has
    refused it -- not when it is announced, which a pool at its cap can hold for
    as long as other sessions live. A release refused before that is not
    recorded: it started nothing, and its reply is the whole of what it did.
    """
    seen_at = args.get(launchrequest.SEEN_AT_KEY)
    request_id = args.get(launchrequest.REQUEST_KEY)
    if (
        isinstance(seen_at, bool)
        or not isinstance(seen_at, (int, float))
        or not launchrequest.is_request_id(request_id)
    ):
        return f"{_NOT_LAUNCHED} {launchrequest.UNSEEN}"
    asked = launchrequest.stated(args)
    if isinstance(asked, str):
        return f"{_NOT_LAUNCHED} {asked}"
    too_long = _length_refusal("task", asked.task, MAX_TEXT_CHARS)
    if too_long is not None:
        return f"{_NOT_LAUNCHED} {too_long}"
    requester = launchrequest.Requester(
        node=me,
        policy=session.policy,
        contained=session.contained,
        cwd=session.cwd,
        subagent_cap=session.subagent_cap,
    )
    beyond = launchrequest.ceiling_refusal(requester, asked)
    if beyond is not None:
        return f"{_NOT_LAUNCHED} {beyond}"
    launch = session.launch_requested
    if launch is None:
        # The gate refuses a session with a ``request_refusal`` before it parks;
        # said here as well, for a call that reached the handler another way.
        why = session.request_refusal or "This window starts no session from a request."
        return f"{_NOT_LAUNCHED} {why}"
    written_by = args.get(launchrequest.ASKED_KEY)
    # The links again, as released: the operator may have added a session on
    # the row since the park checked the agent's, and a peer may have ended.
    world = await board_world(bridge, me)
    if world is None:
        return (
            f"{_NOT_LAUNCHED} pptmstr did not answer when your request's links were "
            "checked; ask again."
        )
    links = launchrequest.resolve_links(
        asked.links,
        snap=world[1],
        requester=me[0],
        request_id=str(request_id),
        branch=asked.label,
        written=launchrequest.links_written(written_by),
    )
    if isinstance(links, launchrequest.LinksRefused):
        LOG.warn("bus", f"request {request_id} of {me[0]} started nothing: {links.detail}")
        return f"{_NOT_LAUNCHED} {links.reply}"
    plan = session.plan_requested
    if plan is None:
        return f"{_NOT_LAUNCHED} This window plans no worktree for a request."
    # Pure and on this thread, as ``launch`` is: the shell's own state.
    planned = plan(
        str(request_id),
        launchrequest.checkout_of(requester, asked),
        asked.branch,
        asked.base,
        asked.checkout,
    )
    if isinstance(planned, str):
        return launchrequest.reply(launchrequest.Refused(planned))
    request = launchrequest.Request(
        id=str(request_id),
        requester=requester,
        asked=asked,
        approval=launchrequest.ByOperator(
            seen_at=float(seen_at),
            edited=bool(args.get(EDITED_KEY)),
            released={k: v for k, v in args.items() if not k.startswith("_")},
        ),
        asked_args=dict(written_by) if isinstance(written_by, Mapping) else {},
        at=time.time(),
        links=links,
        planned=planned,
    )
    async with _counting(me[0]):
        over = await _over_count(bridge, me, request.id)
        if over is not None:
            return f"{_NOT_LAUNCHED} {over}"
        recorded = await asyncio.to_thread(launchrequestfile.write_request, request)
        if not isinstance(recorded, launchrequestfile.Written):
            return _unrecorded(recorded)
        # Under the lock, so no count of this requester's misses it; and only
        # for the release that wrote the record, so a second release of the
        # same id, refused as already recorded, never takes the first's out.
        _LAUNCHING.add(request.id)
    try:
        return await _launch_recorded(launch, request)
    finally:
        _LAUNCHING.discard(request.id)


def _unrecorded(recorded: launchrequestfile.Unwritten) -> str:
    """What a release whose ``request.json`` was not written is told."""
    if recorded.reason == launchrequestfile.ALREADY_RECORDED:
        return (
            f"{_NOT_LAUNCHED} This request was released once already, and it starts "
            f"one session at most."
        )
    return (
        f"{_NOT_LAUNCHED} Its record could not be written ({recorded.reason}), and a "
        f"session is not started from a request with no record."
    )


async def _launch_recorded(
    launch: Callable[[launchrequest.Request], Awaitable[launchrequest.Outcome]],
    request: launchrequest.Request,
) -> str:
    """
    ``request_session``'s launch and the record of its outcome, once its
    ``request.json`` is written.
    """
    try:
        outcome = await launch(request)
    except Exception as exc:  # noqa: BLE001 - recorded and said as the refusal it is
        outcome = launchrequest.Refused(f"{type(exc).__name__}: {exc}")
    ended = await asyncio.to_thread(launchrequestfile.write_outcome, request, outcome, time.time())
    said = launchrequest.reply(outcome)
    if isinstance(
        outcome,
        launchrequest.Launched | launchrequest.LaunchedClone | launchrequest.LaunchedInPlace,
    ):
        said += launchrequest.links_said(request.links)
    if isinstance(ended, launchrequestfile.Unwritten):
        said += f" (How it ended was not recorded: {ended.reason}.)"
    return said


REQUEST_SESSION = Tool(
    launchrequest.TOOL_NAME,
    "Ask the operator to start a new session, by default in a new git worktree on a "
    "new branch: the plain way to spin off a worktree and a session, in one approval. "
    "pptmstr places the worktree under its worktrees root, makes it from your own "
    "checkout or from the one you name as repo, starts the session there and links it "
    "to you; make neither the branch nor the worktree yourself first. Name base to "
    "stack the work on a branch not merged anywhere. Give directory and no branch to "
    "start the session in an existing directory instead, with no new branch or "
    "worktree. Only the root of a session may ask, and a session started from a "
    "request may not: it asks the session that requested it, over its link. Ask when "
    "the work is independent of yours, belongs on its own branch or in another "
    "repository, and is the size of a lead's work; work you can do yourself stays "
    "with you. The call waits until the operator approves or refuses it on its own "
    "row, and may be edited there first; a batch approve never sends it, and where "
    "nobody attends it is refused at once. A request the operator cannot approve as "
    "it stands is held on its row with the reason beside the button and, where there "
    "is a fix, a way to press it: the next free branch name, a base for uncommitted "
    "changes, a rung other than autonomous on pptmstr's own repository. There the "
    "operator may instead approve a separate clone with its own .git; its branch is "
    "not in the original until it is fetched, and the reply names the git fetch to "
    "run there. On approval pptmstr makes the worktree and starts the session, and "
    "the reply says what came of it: the session's id, or why none was started. The "
    "new session may run under any rung, autonomous included, and like every session "
    "it is contained exactly when its rung is autonomous, whatever yours is. It has "
    "no grants, and a session running autonomous cannot request one. The operator "
    "approving is the only thing that starts one. When a request is refused, say in "
    "your result what session you asked for, its branch, its task and why, so the "
    "operator can start it from New Task.",
    _schema(
        {
            "branch": {
                "type": "string",
                "description": (
                    "The new branch the session's worktree is on. pptmstr places "
                    "the worktree; you name no directory. Give directory instead, and "
                    "no branch, to start the session in an existing directory."
                ),
            },
            "task": {
                "type": "string",
                "description": (
                    "The new session's first message, and its whole brief: what it "
                    "is to do and everything it needs to know, as an operator would "
                    "type it into New Task. More than one line. Lead with the work "
                    "it is to put on its board; nothing is put there for it. It "
                    "starts with prose, never a slash command: one that opens with "
                    '"/" is refused.'
                ),
            },
            "reason": {
                "type": "string",
                "description": "Why this session should exist, for the operator to read.",
            },
            "template": {
                "type": "string",
                "description": "A team template this window has, by name. Omit it for solo.",
            },
            "model": {
                "type": "string",
                "description": "A model the operator's catalog offers. Omit it for the default.",
            },
            "effort": {
                "type": "string",
                "description": (
                    "One of low, medium, high, xhigh, max. Omit it for the model's default."
                ),
            },
            "policy": {
                "type": "string",
                "description": (
                    "The rung the session runs under: strict (the default), permissive "
                    "or autonomous. Autonomous, and only autonomous, is started "
                    "contained."
                ),
            },
            "links": {
                "type": "array",
                # Not narrowed to strings: an entry the operator adds on the row
                # is an object (``launchrequest.ToSession``), and the agent's
                # own objects are refused by the handler, not the schema.
                "items": {"type": ["string", "object"]},
                "description": (
                    "Who the new session is linked to, each as the name of one of "
                    f"your own live links (its peer is linked), or {launchrequest.SELF} "
                    "for yourself. Omit it for one link to you; [] for none. Asking "
                    "with a brief another lead sent you, name your link to that lead "
                    f"and no other, adding {launchrequest.SELF} only when that lead or "
                    "the operator asks for a link to you: omitted, the session is "
                    "linked to you and not to the brief's author. pptmstr "
                    "names each link; the operator may add others on the row."
                ),
            },
            "repo": {
                "type": "string",
                "description": (
                    "The absolute path of the top level of the git checkout to make "
                    "the worktree from, when it is not your own directory: the "
                    "repository the work belongs to. Its HEAD is the base unless you "
                    "name base. pptmstr still places the worktree, and the operator "
                    "sees the checkout on the row. Omit it to use your own directory."
                ),
            },
            "base": {
                "type": "string",
                "description": (
                    "A branch or commit of the main repository of that checkout, for "
                    "the new branch to start from instead of the checkout's HEAD: how "
                    "work is stacked on a branch not merged anywhere. pptmstr resolves "
                    "it to a commit and the operator sees that commit on the row."
                ),
            },
            "directory": {
                "type": "string",
                "description": (
                    "The absolute path of an existing directory to start the session "
                    "in, with no new branch or worktree: it then manages its own "
                    "worktrees. Give it instead of branch, and with no repo or base. "
                    "Name the directory as it is spelled, with no link in it."
                ),
            },
        },
        required=("task", "reason"),
    ),
    request_session,
)


TOOLS: tuple[Tool[Team], ...] = (
    POST_CONCERN,
    READ_INBOX,
    SEND_TO_PEER,
    READ_PEER_MESSAGES,
    WITHDRAW_PEER_MESSAGE,
    READ_PEER_HISTORY,
    READ_LINKS,
    READ_PENDING,
    PAUSE_LINK,
    PUBLISH_CONTRACT,
    READ_CONTRACT,
    CONFIRM_CONTRACT,
    FORWARD_CONTRACT,
    READ_BOARD,
    READ_TASK,
    READ_DIGEST,
    WHY_BLOCKED,
    READY,
    READ_CONNECTORS,
    CLAIM_TASK,
    DECLARE_TASK,
    AMEND_TASK,
    COMPLETE_TASK,
    RELEASE_TASK,
    WITHDRAW_TASK,
    STOP_AGENT,
    RAISE_DECISION,
    READ_DECISIONS,
    WITHDRAW_DECISION,
    REQUEST_SESSION,
)


def _registered(spec: Tool[Team], session: Team, bridge: Bridge) -> Any:
    """
    ``spec`` as the SDK registers it for ``session``: the gate's stamp read off
    the call as its sender, and the handler's text as the reply.
    """

    @tool(spec.name, spec.description, spec.schema)
    async def call(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await spec.handler(session, bridge, _sender(args), args))

    return call


def _armed_with(spec: Tool[Team], armed: tuple[Grant, ...]) -> Tool[Team]:
    """
    ``spec`` with ``armed`` put in every call's arguments under ``ARMED_KEY``,
    over whatever the caller sent under it, as the gate's stamp is: a grant
    the model wrote into its own arguments is never one the handler is handed.
    """

    async def handler(session: Team, bridge: Bridge, node: NodeId, args: dict[str, Any]) -> str:
        return await spec.handler(session, bridge, node, {**args, ARMED_KEY: armed})

    return dataclasses.replace(spec, handler=handler)


def build_server(
    session: Team, command_tools: Sequence[Tool[Team]], armed: tuple[Grant, ...] = ()
) -> Any:
    """
    An MCP server bound to one session: ``TOOLS``, then ``command_tools`` when
    ``session.contained`` says so.

    Per-session rather than shared: the handlers need that session's ``Bridge`` to
    emit on and to park against, and role resolution is scoped to the agents that
    session actually spawned.

    ``command_tools`` are ``commandbus.TOOLS``, handed in by the caller so the bus
    imports nothing of ``commandbus``; their names are ``COMMAND_TOOLS`` and
    ``GRANTED_TOOLS``.

    ``armed`` is the grants the operator armed for this session, handed in as a
    value when it starts or resumes; this reads no file for them. **With none
    armed, ``run_granted`` is not registered**, so a session without grants
    never has the tool. With some, it is registered for a contained session
    and handed them (``_armed_with``). The handler is not the authority: the
    store runs a granted command only against a grant armed for the asker's
    session (``intents.CommandGrantedRun``).
    """
    bridge = session.bridge
    # The session's own answer and no default: a session object that cannot say
    # whether it is contained raises here and is offered nothing.
    offered = [
        _armed_with(spec, armed) if spec.name == GRANTED_TOOL else spec
        for spec in served(session.contained, command_tools, bool(armed))
    ]
    return create_sdk_mcp_server(
        SERVER_NAME, "1.0.0", [_registered(spec, session, bridge) for spec in offered]
    )


def served(
    contained: bool, command_tools: Sequence[Tool[Any]], granted: bool
) -> tuple[Tool[Any], ...]:
    """
    The tools one session's server registers, as written (``build_server``
    arms ``run_granted`` on top): ``TOOLS``, then ``command_tools`` for a
    contained session, ``run_granted`` among them only when ``granted``.
    ``offered_tools`` is the same set by qualified name.
    """
    if not contained:
        return TOOLS
    return (*TOOLS, *(spec for spec in command_tools if spec.name != GRANTED_TOOL or granted))


def tool_digest(spec: Tool[Any]) -> str:
    """
    One tool's definition as the model is handed it -- name, description and
    input schema -- as a SHA-256 hex digest. The schema is serialised with
    sorted keys, so the order a dict was written in is not a change.
    """
    text = json.dumps(
        {"name": spec.name, "description": spec.description, "schema": spec.schema},
        sort_keys=True,
        ensure_ascii=True,
    )
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def tools_fingerprint(command_tools: Sequence[Tool[Any]] = ()) -> dict[str, str]:
    """
    Every tool pptmstr defines, by name, to its ``tool_digest``: ``TOOLS`` as
    the module holds it at the call, then ``command_tools`` (the caller hands
    ``commandbus.TOOLS``, for ``build_server``'s reason).

    Per tool and not one hash, so a resume can name the tools that changed
    (``driver.tools_change_notice``). Over every tool defined and not only the
    ones a session is served, so a session whose containment or grants moved
    between runs is not told its tools changed when only its offer did.
    """
    return {spec.name: tool_digest(spec) for spec in (*TOOLS, *command_tools)}


def _digest_of(value: object) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


_SHAPED_KEYS = ("properties", "required")


def tool_shape(spec: Tool[Any]) -> dict[str, Any]:
    """
    One tool's definition cut into the parts a resume names a change by: the
    digest of its description, the names it requires, the digest of each
    parameter's schema under ``properties``, and ``other``, the digest of the
    schema's remaining keys. Enough to say which parameter was added, removed,
    changed or made required, and nothing of what they say -- the current
    schema is in the tool, and the notice sends it. ``other`` is how the
    notice knows the parts account for the whole change: where it moved, the
    tool is sent whole (``driver.tools_change_notice``).
    """
    schema = spec.schema
    properties = schema.get("properties")
    required = schema.get("required")
    return {
        "description": _digest_of(spec.description),
        "required": sorted(required) if isinstance(required, list) else [],
        "other": _digest_of({k: v for k, v in schema.items() if k not in _SHAPED_KEYS}),
        "parameters": (
            {name: _digest_of(each) for name, each in properties.items()}
            if isinstance(properties, dict)
            else {}
        ),
    }


def tools_shapes(command_tools: Sequence[Tool[Any]] = ()) -> dict[str, dict[str, Any]]:
    """
    ``tool_shape`` of every tool pptmstr defines, by name, over the same set as
    ``tools_fingerprint`` and written beside it, so a resume that finds a
    digest changed can say which parameters moved.
    """
    return {spec.name: tool_shape(spec) for spec in (*TOOLS, *command_tools)}


# The tools between leads of linked sessions. On every session's server and
# stamped like the rest, and apart from ``BUS_TOOLS`` because that list is also
# what every restricted role is given (``templates.BUS_TOOL_NAMES``): a worker has
# no peer to write to, and its handler refuses one that calls them anyway.
PEER_TOOLS = frozenset(
    qualified(name)
    for name in (
        "send_to_peer",
        "read_peer_messages",
        "withdraw_peer_message",
        "read_peer_history",
        "read_links",
        "read_pending",
        "pause_link",
        "publish_contract",
        "read_contract",
        "confirm_contract",
        "forward_contract",
    )
)

# The tool that asks the operator to start a session (``request_session``). On
# every session's server and stamped like the rest, and apart from ``BUS_TOOLS``
# for ``PEER_TOOLS``' reason: that list is what a restricted role is given, and
# the handler refuses every sub-agent. ``launchrequest.QUALIFIED`` is the same
# name, and tests/test_launch_requests.py holds the two together.
SESSION_TOOLS = frozenset({qualified(REQUEST_SESSION.name)})

# The tool a lead stops its sub-agents with (``stop_agent``). On every session's
# server and stamped like the rest, and apart from ``BUS_TOOLS`` for
# ``SESSION_TOOLS``' reason: a restricted worker is not offered a tool whose
# handler refuses every sub-agent, and it is never in ``templates.BUS_TOOL_NAMES``.
LEAD_TOOLS = frozenset({qualified(STOP_AGENT.name)})

# Every other tool on every session's server, which the gate must stamp. Read off
# the table, so a tool registered is a tool stamped: one missing here would reach
# its handler unstamped and raise.
BUS_TOOLS = (
    frozenset(qualified(spec.name) for spec in TOOLS) - PEER_TOOLS - SESSION_TOOLS - LEAD_TOOLS
)

# The four tools only a contained session's server has, which the gate stamps
# for that session and for no other. Spelled here and not read off
# ``commandbus.TOOLS`` because the bus imports nothing of that module (it is handed
# the tools, ``build_server``); tests/test_bus.py holds the two spellings and the
# server's own list together.
COMMAND_TOOLS = frozenset(
    qualified(name)
    for name in ("request_command", "read_commands", "withdraw_command", "review_command")
)

# ``commandbus.GRANTED_TOOL`` and ``commandbus.ARMED_KEY``, spelled here for
# ``COMMAND_TOOLS``' reason and held to those by tests/test_bus.py.
GRANTED_TOOL = "run_granted"
ARMED_KEY = "_armed_grants"

# The tool only a contained session with grants armed has (``build_server``).
GRANTED_TOOLS = frozenset({qualified(GRANTED_TOOL)})


def offered_tools(contained: bool, granted: bool = False) -> frozenset[str]:
    """
    Every tool one session's server offers, and so every name its gate stamps.

    ``contained`` is ``AgentSession.contained``: whether the CLI process was
    started with containment, which is fixed for the session's life and is not
    its rung. ``granted`` is whether ``build_server`` was handed any armed
    grants. ``build_server`` registers by the same two facts, so the two cannot
    name different sessions.
    """
    offered = BUS_TOOLS | PEER_TOOLS | SESSION_TOOLS | LEAD_TOOLS
    if not contained:
        return offered
    return offered | COMMAND_TOOLS | (GRANTED_TOOLS if granted else frozenset())
