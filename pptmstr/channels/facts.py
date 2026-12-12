"""
A link's facts and what they say, with no disk and no thread: the values a
link's log (``channels.log``) holds, their codec, the fold that reads a link back
from them, the judgements on one read of a log, and the facts one step of the
store adds. Pure: no disk, no clock, no thread.

**A link fact crosses the journal as ``codec.Unrecognised``** (``encode``,
``decode``). A link's log is read under the board's kind table
(``boardlog.KINDS``), so a board record misplaced in a link's directory decodes
as the board would decode it, and one that does not is damage. A link fact is a
kind the board does not define, so it crosses that layer as ``Unrecognised``,
whose text is written and read back byte for byte, and is decoded here.
``codec.RecordingStopped`` is shared: it means the same thing in either log. A
link's conversation (``Message``) crosses the same way, and is decoded by
``decode_message``, under kinds of its own.

**The log holds outcomes, as a board log does.** ``outcomes`` derives the facts
from what the store did with an operator's act, never from the act, so a refused
link writes nothing. ``restore`` folds one log's facts back: a second creation
is ``contested``, a fact about a link other than the log's own is ``stray``, and
a creation of other than ``LINK_MEMBERS`` members is ``unpaired`` (Decided 7, on
restore as on link). Each makes the log short.

**One read of a log is judged here and made in ``channels.log``**: ``judge``
says what the log is, and ``owes_close`` whether the writer's sweep closes it.
What stays with the disk is what names ``journal.files.Unlisted``, the disk's
"could not look": the seam (``ChannelLog``), the startup read of every log
(``restore_all``) and the writer's reports.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import Any, ClassVar, TypedDict, assert_never, get_args, get_type_hints

from .. import boardlog
from ..intents import (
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
from ..journal import codec
from ..journal.codec import RecordingStopped, Unrecognised
from ..model import (
    AgentState,
    Basis,
    Concern,
    ConcernState,
    LeftOn,
    MessageStatus,
    NodeId,
    PeerStop,
    Snapshot,
)
from .records import (
    LINK_MEMBERS,
    THE_OPERATOR,
    Channel,
    ChannelId,
    Lift,
    Pause,
    PauseParty,
    WriteRequest,
)


@dataclass(frozen=True, slots=True, order=True)
class LinkKey:
    """
    Which log: the channel name the link was made under, and its id. Both are
    one directory entry each, so each passes the plain-name rule
    (``records.is_channel_name``); a uuid does.
    """

    name: str
    link_id: ChannelId

    def __str__(self) -> str:
        return f"#{self.name} ({self.link_id})"


# -- the facts ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LinkCreated:
    """
    The operator linked ``members`` as the channel ``channel_id``. The channel's
    name is the log's key and is not repeated. ``at`` is wall-clock and is the
    channel's ``created_at``.
    """

    KIND: ClassVar[str] = "link-created"

    at: float
    channel_id: str
    members: tuple[str, ...]
    charter: str


@dataclass(frozen=True, slots=True)
class LinkClosed:
    """
    The channel ``channel_id`` is closed. ``at`` is its ``closed_at``.

    Written for the operator's close (``intents.ChannelClosed``) and by the
    writer's sweep, which closes every earlier link under a name when the
    operator links that name again (``ChannelWriter._sweep``). The fact does
    not say which: only the writer's report does, a sweep's being a ``Swept``.
    """

    KIND: ClassVar[str] = "link-closed"

    at: float
    channel_id: str


Known = LinkCreated | LinkClosed
# What a link's log holds, as read: a link fact, the writer's statement that it
# stopped appending, or a record of any other kind -- a newer build's, or a board
# record in the wrong directory -- carried and counted.
Fact = Known | RecordingStopped | Unrecognised


# A field with this metadata key is what the decoder observed of the record and
# not a key the record holds: ``encode`` does not write it, and ``_decoded``
# fills it with the names of the defaulted keys the record lacked.
_AS_READ = "as read"


# -- the conversation --------------------------------------------------------------
#
# A link's messages, kept in its ``messages`` subdirectory and never among its
# numbered records (``channels.log``): a build from before these kinds closes a
# link whose log holds a kind it does not know (``owes_close``), and it never
# looks below the link's own directory. Each names its link's id, as a link fact
# does, so one copied into another link's directory is told apart. Kinds of
# their own, and not the board's ``peer-posted`` family, so a board record
# misplaced here is never read as mail.
#
# **Authorship stays the sender's.** ``sender`` and ``basis`` are the sender's,
# and only the sender withdraws a message once its recipient was handed it.


@dataclass(frozen=True, slots=True)
class MessagePosted:
    """
    A message between the link's two leads as the store filed it.

    ``sender`` and ``recipient`` are node ids, session first; ``basis`` is
    the sender's own word for how it knows what it says, or None when it gave
    none. ``re`` is the message it answers, if it answers one.

    The last five are the sender's statements of
    planning/2026-11-20-a-message-says-what-it-supersedes.md (``model.Concern``
    says what each is), and **a record without one of their keys reads it as
    None, "not stated"** (R10): they are the only keys this kind may lack, so a
    message written before them reads as before. ``as_of_wall`` is wall-clock as
    written, unlike ``at``, which the writer puts on the wall clock.

    ``contract`` is not the sender's: it is pptmstr's mark that the message
    announces a contract version it published or forwarded
    (``model.Concern.contract``), written by the store from the publish path
    alone. Absent, it reads as None, as the write request's keys do, so a
    message written before the mark existed is a lead's message.

    ``absent`` names the keys among those the record as read did not carry. The
    store writes every key, so a key present and null is a sender that stated
    none, and an absent one is a record written before the field existed: the
    two read as the same None, and only ``absent`` tells them apart (R10). It is
    the reader's observation and not the sender's statement, so it is never
    written and plays no part in equality.
    """

    KIND: ClassVar[str] = "link-message-posted"

    at: float
    channel_id: str
    message_id: str
    sender: tuple[str, ...]
    recipient: tuple[str, ...]
    subject: str
    body: str
    basis: str | None
    task_id: str | None
    needs_answer: bool
    re: str | None
    quiet: bool
    supersedes: str | None = None
    status: str | None = None
    as_of: str | None = None
    as_of_wall: float | None = None
    source: str | None = None
    # A write request the message carries (``records.WriteRequest``), field by
    # field, all None for a message that carries none; absent reads as None, as
    # the five above do.
    write_target: str | None = None
    write_text: str | None = None
    write_expects: str | None = None
    write_approver: str | None = None
    write_on_mismatch: str | None = None
    # The contract version the message announces (``model.Concern.contract``),
    # pptmstr's mark and never the sender's; absent reads as None, a message no
    # publish wrote, as the keys above do.
    contract: str | None = None
    absent: frozenset[str] = field(default=frozenset(), compare=False, metadata={_AS_READ: True})


@dataclass(frozen=True, slots=True)
class MessageEdited:
    """The operator rewrote a message before its recipient was handed it."""

    KIND: ClassVar[str] = "link-message-edited"

    at: float
    channel_id: str
    message_id: str
    body: str


@dataclass(frozen=True, slots=True)
class MessageWithdrawn:
    """
    A message was withdrawn: by the operator before it was handed over, or by
    its sender at any time. One kind for both, since no build before this one
    reads it; the withdrawer's reason is not kept, as a board log keeps none.
    """

    KIND: ClassVar[str] = "link-message-withdrawn"

    at: float
    channel_id: str
    message_id: str


@dataclass(frozen=True, slots=True)
class MessagesDelivered:
    """One read of a lead's mail on this link, and the messages it handed over."""

    KIND: ClassVar[str] = "link-messages-delivered"

    at: float
    channel_id: str
    message_ids: tuple[str, ...]


Message = MessagePosted | MessageEdited | MessageWithdrawn | MessagesDelivered
# What a link's conversation holds, as read: a message fact, or a record of any
# other kind, carried and counted.
Said = Message | Unrecognised

# -- the pauses --------------------------------------------------------------------
#
# A link's pause (``records.Pause``), kept in its ``pauses`` subdirectory and never
# among its numbered records or its conversation, for the reason messages are kept
# apart (planning/2026-11-20-a-lead-reads-what-is-pending.md, R12): a build from
# before link-1 closes a link whose log holds a kind it does not know, and link-1's
# reader would carry one in a conversation as a record it cannot place.
#
# A party is written as a list of text, ``["operator"]`` or ``["session", <id>]``,
# so the operator is never spelled as an id a session could hold.


@dataclass(frozen=True, slots=True)
class PauseSet:
    """
    A pause set on the link, or set again: it replaces any pause the link held.
    ``at`` is wall-clock and is the pause's ``set_at``; ``check_in`` is
    wall-clock as written. The fields are ``records.Pause``'s.
    """

    KIND: ClassVar[str] = "link-pause-set"

    at: float
    channel_id: str
    paused: str
    trigger: str
    owner: tuple[str, ...]
    check_in: float
    left_behind: str
    set_by: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PauseLifted:
    """The link's pause was lifted by ``lifted_by``. ``at`` is wall-clock."""

    KIND: ClassVar[str] = "link-pause-lifted"

    at: float
    channel_id: str
    lifted_by: tuple[str, ...]


PauseFact = PauseSet | PauseLifted
# What a link's pauses directory holds, as read: a pause fact, or a record of any
# other kind, carried and counted.
Pausing = PauseFact | Unrecognised

# -- the charter edits --------------------------------------------------------------
#
# The operator's edits of a link's charter after it was made (operator ruling
# dq-4ca87edbada5: "Edit."), kept in its ``charter`` subdirectory and never among
# its numbered records, for the reason pauses are: a build from before them closes a
# link whose log holds a kind it does not know. The charter a link was made with
# stays on its creation record; the latest edit is its charter now.


@dataclass(frozen=True, slots=True)
class CharterEdited:
    """
    The operator replaced the link's charter with ``charter``, as typed. ``at``
    is wall-clock. Only the operator edits a charter, so the fact names nobody.
    """

    KIND: ClassVar[str] = "link-charter-edited"

    at: float
    channel_id: str
    charter: str


# What a link's charter directory holds, as read: an edit, or a record of any other
# kind, carried and counted.
Chartering = CharterEdited | Unrecognised

# -- the tell of a close ------------------------------------------------------------
#
# Which of a closed link's leads are still to be told it closed with mail left on it
# (``model.PeerWakes.closed_untold``), kept in its ``told`` subdirectory and never
# among its numbered records, for the reason pauses are: a build from before them
# closes a link whose log holds a kind it does not know. Kept so a lead down at the
# close, and not resumed before pptmstr restarts, is still told at its next settle.


@dataclass(frozen=True, slots=True)
class LinkLeftUntold:
    """
    The link closed with mail left on it, and ``members`` are to be told: by
    the operator's close, or by a relink's sweep. ``at`` is wall-clock.

    ``swept`` says a relink's sweep closed it, and ``unknown`` that the sweep
    could not read its conversation, so whether it left mail, and how much,
    is not known (``model.PeerWakes.closed_swept``, ``closed_unknown``). Both
    have defaults, so a record without them reads as an operator's close with
    its mail known; a build from before them reads one with them as a tell of
    its members all the same, and its wake names no count.
    """

    KIND: ClassVar[str] = "link-left-untold"

    at: float
    channel_id: str
    members: tuple[str, ...]
    swept: bool = False
    unknown: bool = False


@dataclass(frozen=True, slots=True)
class LinkCloseTold:
    """
    ``session_id``'s lead read its peer messages after the close and was told of
    it there (``effects.PeerInboxDelivered.closed``). ``at`` is wall-clock.
    """

    KIND: ClassVar[str] = "link-close-told"

    at: float
    channel_id: str
    session_id: str


# The tell of a lift and of a due check-in are kept in the same ``told``
# subdirectory, for the same reason: each is told once, and the mark that says so
# (``model.Snapshot.lift_untold``, ``model.PeerWakes.check_in``) is otherwise this
# run's alone.


@dataclass(frozen=True, slots=True)
class LinkLiftUntold:
    """
    The pause set at ``set_at`` was lifted, and ``members`` are to be told of
    the lift on their next read (R11). It replaces any lift not yet told on the
    link. ``at`` is wall-clock, and so is ``set_at``.
    """

    KIND: ClassVar[str] = "link-lift-untold"

    at: float
    channel_id: str
    set_at: float
    members: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LinkLiftTold:
    """
    ``session_id``'s lead read its peer messages and was told of the link's
    lift there (``effects.PeerInboxDelivered.lifted``). ``at`` is wall-clock.
    """

    KIND: ClassVar[str] = "link-lift-told"

    at: float
    channel_id: str
    session_id: str


@dataclass(frozen=True, slots=True)
class LinkCheckInTold:
    """
    The check-in ``check_in`` of the pause set at ``set_at`` passed and was
    told (``intents.LinkCheckInDue``): to its owner by a wake, or to the
    operator as a row when ``to_operator``. ``at`` is wall-clock, and so are
    ``set_at`` and ``check_in``.
    """

    KIND: ClassVar[str] = "link-check-in-told"

    at: float
    channel_id: str
    set_at: float
    check_in: float
    to_operator: bool


# The tell of a stop is kept there too: who is still to be told that the lead at
# a live link's other end stopped (``model.PeerWakes.stopped``), so a lead not
# told before pptmstr restarts is told at its settle after it.


@dataclass(frozen=True, slots=True)
class LinkStopUntold:
    """
    ``session_id``, a member, stopped: its run ended in ``state`` (an
    ``AgentState`` value), or ``state`` None when a member settled with it not
    in the window at all; ``error`` is why it failed, when it did. ``members``
    are to be told. It replaces any stop of ``session_id`` not yet told on the
    link. ``at`` is wall-clock, and is when the stop was recorded.
    """

    KIND: ClassVar[str] = "link-stop-untold"

    at: float
    channel_id: str
    session_id: str
    state: str | None
    error: str | None
    members: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LinkStopTold:
    """
    ``reader``'s lead read its peer messages and was told there that
    ``session_id`` stopped (``effects.PeerInboxDelivered.stopped``). ``at`` is
    wall-clock.
    """

    KIND: ClassVar[str] = "link-stop-told"

    at: float
    channel_id: str
    session_id: str
    reader: str


@dataclass(frozen=True, slots=True)
class LinkStopEnded:
    """
    ``session_id`` settled again, so its stop is told to nobody any more.
    ``at`` is wall-clock.
    """

    KIND: ClassVar[str] = "link-stop-ended"

    at: float
    channel_id: str
    session_id: str


TellFact = (
    LinkLeftUntold
    | LinkCloseTold
    | LinkLiftUntold
    | LinkLiftTold
    | LinkCheckInTold
    | LinkStopUntold
    | LinkStopTold
    | LinkStopEnded
)
# What a link's told directory holds, as read: a tell fact, or a record of any other
# kind, carried and counted.
Telling = TellFact | Unrecognised

_KINDS: dict[str, type[Any]] = {cls.KIND: cls for cls in get_args(Known)}
_MESSAGE_KINDS: dict[str, type[Any]] = {cls.KIND: cls for cls in get_args(Message)}
_PAUSE_KINDS: dict[str, type[Any]] = {cls.KIND: cls for cls in get_args(PauseFact)}
_CHARTER_KINDS: dict[str, type[Any]] = {CharterEdited.KIND: CharterEdited}
_TELL_KINDS: dict[str, type[Any]] = {cls.KIND: cls for cls in get_args(TellFact)}
_HINTS: dict[type[Any], dict[str, Any]] = {
    cls: get_type_hints(cls)
    for cls in (
        *_KINDS.values(),
        *_MESSAGE_KINDS.values(),
        *_PAUSE_KINDS.values(),
        *_CHARTER_KINDS.values(),
        *_TELL_KINDS.values(),
    )
}
# A board kind of the same name would be decoded under ``boardlog.KINDS`` before it reached
# the decoder here, and a link fact would read as a board record.
_BOARD_KINDS = {cls.KIND for cls in get_args(boardlog.Known)}
assert not set(_KINDS) & _BOARD_KINDS, "a kind is shared"
assert not set(_MESSAGE_KINDS) & _BOARD_KINDS, "a kind is shared"
assert not set(_PAUSE_KINDS) & _BOARD_KINDS, "a kind is shared"
assert not set(_KINDS) & set(_MESSAGE_KINDS), "a kind is shared"
assert not (set(_KINDS) | set(_MESSAGE_KINDS)) & set(_PAUSE_KINDS), "a kind is shared"
assert not set(_CHARTER_KINDS) & _BOARD_KINDS, "a kind is shared"
assert not (set(_KINDS) | set(_MESSAGE_KINDS) | set(_PAUSE_KINDS)) & set(
    _CHARTER_KINDS
), "a kind is shared"
assert not set(_TELL_KINDS) & _BOARD_KINDS, "a kind is shared"
assert not (set(_KINDS) | set(_MESSAGE_KINDS) | set(_PAUSE_KINDS) | set(_CHARTER_KINDS)) & set(
    _TELL_KINDS
), "a kind is shared"
assert RecordingStopped.KIND not in (
    _KINDS | _MESSAGE_KINDS | _PAUSE_KINDS | _CHARTER_KINDS | _TELL_KINDS
)


@dataclass(frozen=True, slots=True)
class Malformed:
    """Why a record of a link kind is not one."""

    reason: str


def encode(fact: Fact | Message | PauseFact | CharterEdited | TellFact) -> boardlog.Record:
    """
    ``fact`` as the record ``files.append`` writes: its own text, carried as
    ``Unrecognised``, for a link, message, pause, charter or tell fact; itself
    for the other two.

    Raises ``ValueError`` for a time that is not finite, as ``codec.encode``
    does; ``files.append`` turns that into a value.
    """
    if isinstance(fact, RecordingStopped | Unrecognised):
        return fact
    payload: dict[str, Any] = {"kind": fact.KIND}
    for each in fields(fact):
        if each.metadata.get(_AS_READ):
            continue
        value = getattr(fact, each.name)
        payload[each.name] = list(value) if isinstance(value, tuple) else value
    return Unrecognised(at=fact.at, kind=fact.KIND, text=json.dumps(payload, allow_nan=False))


def decode(record: boardlog.Record) -> Fact | Malformed:
    """
    The fact a record read from a link's directory holds.

    A record of a kind defined here that does not have this kind's shape is
    ``Malformed``: it was written as a link fact and cannot be read as one,
    which is damage and not a newer kind. A board record in a link's directory
    is of no kind a link has, and is carried as ``Unrecognised``.
    """
    if isinstance(record, RecordingStopped):
        return record
    if not isinstance(record, Unrecognised):
        return _carried(record)
    decoded = _decoded(record, _KINDS)
    if isinstance(decoded, Malformed | Unrecognised):
        return decoded
    fact: Known = decoded
    return fact


def decode_message(record: boardlog.Record) -> Said | Malformed:
    """
    The message fact a record read from a link's ``messages`` directory holds:
    ``decode``'s rule over the message kinds. Any other record -- a link fact,
    a stop marker, a board record -- is of no kind a conversation has, and is
    carried as ``Unrecognised``.
    """
    if not isinstance(record, Unrecognised):
        return _carried(record)
    decoded = _decoded(record, _MESSAGE_KINDS)
    if isinstance(decoded, Malformed | Unrecognised):
        return decoded
    said: Message = decoded
    return said


def decode_pause(record: boardlog.Record) -> Pausing | Malformed:
    """
    The pause fact a record read from a link's ``pauses`` directory holds:
    ``decode``'s rule over the pause kinds. Any other record is of no kind a
    link's pauses have, and is carried as ``Unrecognised``.
    """
    if not isinstance(record, Unrecognised):
        return _carried(record)
    decoded = _decoded(record, _PAUSE_KINDS)
    if isinstance(decoded, Malformed | Unrecognised):
        return decoded
    fact: PauseFact = decoded
    return fact


def decode_charter(record: boardlog.Record) -> Chartering | Malformed:
    """
    The charter edit a record read from a link's ``charter`` directory holds:
    ``decode``'s rule over the charter kind. Any other record is of no kind a
    link's charter directory has, and is carried as ``Unrecognised``.
    """
    if not isinstance(record, Unrecognised):
        return _carried(record)
    decoded = _decoded(record, _CHARTER_KINDS)
    if isinstance(decoded, Malformed | Unrecognised):
        return decoded
    edit: CharterEdited = decoded
    return edit


def decode_tell(record: boardlog.Record) -> Telling | Malformed:
    """
    The tell fact a record read from a link's ``told`` directory holds:
    ``decode``'s rule over the tell kinds. Any other record is of no kind a
    link's told directory has, and is carried as ``Unrecognised``.
    """
    if not isinstance(record, Unrecognised):
        return _carried(record)
    decoded = _decoded(record, _TELL_KINDS)
    if isinstance(decoded, Malformed | Unrecognised):
        return decoded
    fact: TellFact = decoded
    return fact


def _carried(record: boardlog.Record) -> Unrecognised:
    """A decoded record of a kind the reader has no place for, as its own text."""
    assert not isinstance(record, Unrecognised)
    return Unrecognised(at=record.at, kind=record.KIND, text=codec.encode(record)[:-1])


def _decoded(record: Unrecognised, kinds: dict[str, type[Any]]) -> Any:
    """``record`` as the kind ``kinds`` names, itself for no kind there, or ``Malformed``."""
    cls = kinds.get(record.kind)
    if cls is None:
        return record
    try:
        payload = json.loads(record.text)
    except (ValueError, RecursionError) as exc:
        return Malformed(f"{record.kind}: not JSON: {exc}")
    if not isinstance(payload, dict):
        return Malformed(f"{record.kind}: not a JSON object")
    values: dict[str, Any] = {}
    absent: list[str] = []
    as_read: list[str] = []
    for each in fields(cls):
        if each.metadata.get(_AS_READ):
            as_read.append(each.name)
            continue
        if each.name not in payload:
            # A field with a default is one a later build added: absent is the
            # default, which claims nothing (``MessagePosted``). Every other
            # missing field is damage.
            if each.default is not dataclasses.MISSING:
                values[each.name] = each.default
                absent.append(each.name)
                continue
            return Malformed(f"{record.kind}.{each.name}: missing")
        value = _as(payload[each.name], _HINTS[cls][each.name])
        if isinstance(value, Malformed):
            return Malformed(f"{record.kind}.{each.name}: {value.reason}")
        values[each.name] = value
    for name in as_read:
        values[name] = frozenset(absent)
    return cls(**values)


def _as(value: Any, hint: Any) -> Any:
    """
    ``value`` as the field type ``hint`` -- a finite time, text, text or
    nothing, a flag, or a list of text -- or ``Malformed``. Strict as
    ``codec``'s is: ``true`` is not a time, ``0`` is not a flag, and a
    missing field is not an empty one.
    """
    if hint == str | None:
        return None if value is None else _as(value, str)
    if hint == float | None:
        return None if value is None else _as(value, float)
    if hint is bool:
        return value if isinstance(value, bool) else Malformed("not true or false")
    if hint is float:
        if isinstance(value, bool) or not isinstance(value, int | float):
            return Malformed("not a number")
        try:
            number = float(value)
        except OverflowError:
            return Malformed("too large to be a time")
        return number if math.isfinite(number) else Malformed("not finite")
    if hint is str:
        return value if isinstance(value, str) else Malformed("not text")
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return Malformed("not a list of text")
    return tuple(value)


# -- what a log says ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Whole:
    """The log was read to its end and holds nothing this build cannot place."""


@dataclass(frozen=True, slots=True)
class Short:
    """
    The log holds more than the link restored from it shows, and why: a record
    past a break, of a kind this build does not define, contested, about
    another link, or a link that is not a pair.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class Stopped:
    """A writer stopped appending to the log, and its words for why."""

    reason: str


ChannelState = Whole | Short | Stopped


@dataclass(frozen=True, slots=True)
class Folded:
    """
    What one link's facts say, folded: the link, if the log created it, and
    every fact that could not be applied.
    """

    channel: Channel | None = None
    stray: tuple[Fact, ...] = ()
    contested: tuple[Fact, ...] = ()
    unpaired: tuple[LinkCreated, ...] = ()
    unrecognised: tuple[Unrecognised, ...] = ()
    stopped: tuple[RecordingStopped, ...] = ()


def restore(link: LinkKey, facts: Iterable[Fact]) -> Folded:
    """
    The link ``facts`` describe, as the log ``link`` holds them. Pure.

    The log's own link is created once and closed at most once.

    - A second creation is what two writers each allowed and one reducer would
      not have: ``contested``, and it changes nothing.
    - A fact naming an id other than ``link.link_id`` -- or a close before any
      creation -- is ``stray``.
    - A creation of other than ``LINK_MEMBERS`` distinct members is
      ``unpaired`` and creates nothing: a later build that widened links, or a
      hand, wrote a link this build's routing would misread (Decided 7).
    - A close of a link already closed changes nothing and is not contested:
      two windows that each closed it agree, and closing is idempotent.
    """
    channel: Channel | None = None
    stray: list[Fact] = []
    contested: list[Fact] = []
    unpaired: list[LinkCreated] = []
    unrecognised: list[Unrecognised] = []
    stopped: list[RecordingStopped] = []
    for fact in facts:
        match fact:
            case LinkCreated() | LinkClosed() if fact.channel_id != link.link_id:
                stray.append(fact)
            case LinkCreated():
                if channel is not None or unpaired:
                    contested.append(fact)
                elif len(set(fact.members)) != LINK_MEMBERS:
                    unpaired.append(fact)
                else:
                    channel = Channel(
                        id=fact.channel_id,
                        name=link.name,
                        members=frozenset(fact.members),
                        charter=fact.charter,
                        created_at=fact.at,
                    )
            case LinkClosed():
                if channel is None:
                    stray.append(fact)
                elif channel.live:
                    channel = Channel(
                        id=channel.id,
                        name=channel.name,
                        members=channel.members,
                        charter=channel.charter,
                        created_at=channel.created_at,
                        closed_at=fact.at,
                    )
            case RecordingStopped():
                stopped.append(fact)
            case Unrecognised():
                unrecognised.append(fact)
    return Folded(
        channel=channel,
        stray=tuple(stray),
        contested=tuple(contested),
        unpaired=tuple(unpaired),
        unrecognised=tuple(unrecognised),
        stopped=tuple(stopped),
    )


def assess(folded: Folded, broken: str | None = None) -> ChannelState:
    """
    What a log with these folded facts, and this break if it had one, is.

    Short over stopped: a log that is both is missing facts no record names
    as well as the ones its writer gave up on, and the reason says both.
    """
    reasons = [] if broken is None else [broken]
    if folded.unrecognised:
        kinds = sorted({u.kind for u in folded.unrecognised})
        reasons.append(
            f"{len(folded.unrecognised)} record(s) of a kind this build does not"
            f" define ({', '.join(kinds)})"
        )
    if folded.unpaired:
        counts = ", ".join(str(len(set(u.members))) for u in folded.unpaired)
        reasons.append(f"a link of {counts} member(s), where a link joins {LINK_MEMBERS}")
    if folded.contested:
        reasons.append(f"{len(folded.contested)} record(s) one writer could not have appended")
    if folded.stray:
        reasons.append(f"{len(folded.stray)} record(s) about a link the log never created")
    halted = [f"its writer stopped: {s.reason}" for s in folded.stopped]
    if reasons:
        return Short("; ".join(reasons + halted))
    if halted:
        return Stopped("; ".join(halted))
    return Whole()


# -- one read of a log ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Read:
    """
    One read of a log: every fact up to the first that cannot be read, in the
    order appended, and why the read stopped there, if it stopped early.

    ``damaged`` says the break is in what the log holds -- a record that does
    not decode, or is not a link fact's shape, or an ordinal that is missing --
    so no later read gets past it. False for a break that is a failure to look
    (no permission, an I/O error), which a later read may get past, and for a
    read that did not break.
    """

    facts: tuple[Fact, ...] = ()
    broken: str | None = None
    damaged: bool = False


@dataclass(frozen=True, slots=True)
class Conversation:
    """
    One read of a link's conversation: every message fact up to the first
    record that cannot be read, in the order appended, and why the read stopped
    there, if it did; ``damaged`` as ``Read``'s.

    ``kept`` says the link keeps its conversation beside its log: false for a
    link made before this build, which has no ``messages`` directory, and so
    is told apart from a link of this build that has had no message yet.
    """

    kept: bool
    said: tuple[Said, ...] = ()
    broken: str | None = None
    damaged: bool = False


@dataclass(frozen=True, slots=True)
class PauseRead:
    """
    One read of a link's pauses: every pause fact up to the first record that
    cannot be read, in the order appended, and why the read stopped there, if
    it did; ``damaged`` as ``Read``'s. A link that was never paused has no
    ``pauses`` directory and reads as empty, as a link made before pauses does:
    nothing tells the two apart, and nothing needs to.
    """

    said: tuple[Pausing, ...] = ()
    broken: str | None = None
    damaged: bool = False


@dataclass(frozen=True, slots=True)
class CharterRead:
    """
    One read of a link's charter edits: every edit up to the first record that
    cannot be read, in the order appended, and why the read stopped there, if it
    did; ``damaged`` as ``Read``'s. A link whose charter was never edited has no
    ``charter`` directory and reads as empty, as a link made before edits does.
    """

    said: tuple[Chartering, ...] = ()
    broken: str | None = None
    damaged: bool = False


@dataclass(frozen=True, slots=True)
class TellRead:
    """
    One read of a link's tell facts: every one up to the first record that
    cannot be read, in the order appended, and why the read stopped there, if
    it did; ``damaged`` as ``Read``'s. A link never closed with mail on it has
    no ``told`` directory and reads as empty, as a link from before tells does.
    """

    said: tuple[Telling, ...] = ()
    broken: str | None = None
    damaged: bool = False


def judge(link: LinkKey, read: Read) -> ChannelState:
    """What the log ``link`` is, from one read of it. Pure."""
    return assess(restore(link, read.facts), read.broken)


def owes_close(link: LinkKey, read: Read) -> bool | None:
    """
    Whether the next link of ``link``'s name owes it a close, from one read of
    its log: True when the link could ever be read live again (the cases are
    ``ChannelWriter``'s), False when it never can, whatever is appended to the
    log after now, and None when the log holds no link yet -- an empty
    directory, or one whose creation is still being written -- which no close
    is owed now and a later one may be. Pure.
    """
    if read.broken is not None and read.damaged:
        return False
    folded = restore(link, read.facts)
    if folded.stopped or folded.stray or folded.contested:
        return False
    if folded.channel is not None and not folded.channel.live:
        return False
    if read.broken is not None or folded.channel is not None or folded.unpaired:
        return True
    return None


# -- what the store did ------------------------------------------------------------


def outcomes(
    before: Snapshot, intent: Intent, after: Snapshot
) -> tuple[tuple[LinkKey, Known], ...]:
    """
    The facts one applied step adds to link logs, as (link, fact). Pure.

    Read off the two snapshots, so a link the store refused, and a close of a
    channel already closed or never held, add nothing.
    """
    match intent:
        case ChannelLinked():
            made = after.channels.get(intent.channel_id)
            if made is None or intent.channel_id in before.channels:
                return ()
            return (
                (
                    LinkKey(made.name, made.id),
                    LinkCreated(
                        at=made.created_at,
                        channel_id=made.id,
                        members=tuple(sorted(made.members)),
                        charter=made.charter,
                    ),
                ),
            )
        case ChannelClosed():
            was = before.channels.get(intent.channel_id)
            now = after.channels.get(intent.channel_id)
            if was is None or now is None or not was.live or now.closed_at is None:
                return ()
            return ((LinkKey(now.name, now.id), LinkClosed(at=now.closed_at, channel_id=now.id)),)
        case (
            AgentSpawned()
            | FailureAcknowledged()
            | StateChanged()
            | TopicChanged()
            | UsageAccrued()
            | ContextPolled()
            | ConnectorsPolled()
            | ConnectorCallEnded()
            | EffortApplied()
            | ModelReported()
            | CompactionObserved()
            | ApprovalRequested()
            | ApprovalResolved()
            | AgentFinished()
            | SubagentProgress()
            | SubagentDelivered()
            | AgentResumed()
            | AgentRemoved()
            | ConcernPosted()
            | InboxRead()
            | PeerSent()
            | PeerInboxRead()
            | ConcernEdited()
            | ConcernWithdrawn()
            | TaskAmended()
            | TaskVersionHanded()
            | TaskDeclared()
            | TaskClaimRequested()
            | TaskCompleted()
            | TaskReleased()
            | TaskClosed()
            | TaskWithdrawn()
            | BoardRead()
            | DigestRead()
            | BoardRestored()
            | DecisionRaised()
            | DecisionAnswered()
            | DecisionDismissed()
            | DecisionWithdrawn()
            | DecisionsRead()
            | CommandRequested()
            | CommandApproved()
            | CommandRefused()
            | CommandWithdrawn()
            | GrantsArmed()
            | CommandGrantedRun()
            | CommandReviewed()
            | CommandStopAsked()
            | CommandEnded()
            | CommandsRead()
            | CommandsRestored()
            | SessionRecalled()
            | SessionDetached()
            | FailedSessionClosed()
            | LinkCharterEdited()
            | LinkPaused()
            | LinkPauseLifted()
            | LinkCheckInDue()
            | LinkWaitDue()
            | ChannelsRestored()
            | LinkSwept()
            | ContractsRead()
            | SessionSettled()
            | PeerMailHanded()
            | PeerWakeSent()
            | DecisionWakeSent()
            | PeerQuestionAged()
            | HeldMailDismissed()
            | PeerQuestionDismissed()
            | ParkAbandoned()
            | AbandonedCallAcknowledged()
        ):
            # A restore is read back from these logs, so it writes nothing to
            # them, and a sweep's close and tell are already in its link's log,
            # written by the writer that swept it (``log.ChannelWriter._sweep``);
            # a pause and a charter edit are written beside the log
            # (``paused_facts``, ``charter_facts``), and nothing else here is
            # about a link.
            return ()
        case _:
            assert_never(intent)


# -- the conversation, written and read back ----------------------------------------


def said(
    before: Snapshot, intent: Intent, after: Snapshot, now: float
) -> tuple[tuple[LinkKey, Message], ...]:
    """
    The message facts one applied step adds to link conversations, as (link,
    fact), with every ``at`` on the store's clock: the shell puts them on the
    wall clock, as it does a board fact (``boardfacts.Fact.on_the_wall``).
    Pure.

    A peer message is its link's and in no board log
    (planning/2026-11-20-a-link-owns-its-conversation.md, D1): its posting,
    the operator's edit in flight, a withdrawal, and each read that hands it
    over. Read off the two snapshots, so a send the store refused, and a read
    that handed nothing over, add nothing. ``now`` is the instant the step was
    applied at, which an edit and a withdrawal carry.

    Not a closed match, unlike ``outcomes``: every other intent leaves the
    peer messages as they were, which
    ``test_the_conversation_written_step_by_step_restores_to_the_stores_mail``
    holds over generated runs.
    """
    match intent:
        case PeerSent() | ConcernPosted():
            cid = intent.concern_id if isinstance(intent, PeerSent) else intent.concern.id
            sent = after.concerns.get(cid)
            if sent is None or cid in before.concerns or not sent.is_peer:
                return ()
            return _posted(sent)
        case ConcernEdited():
            edited = _changed(before.concerns, after.concerns, intent.concern_id)
            if edited is None or edited.link is None or edited.channel is None:
                return ()
            return (
                (
                    LinkKey(edited.channel, edited.link),
                    MessageEdited(now, edited.link, edited.id, edited.body),
                ),
            )
        case ConcernWithdrawn():
            gone = _changed(before.concerns, after.concerns, intent.concern_id)
            if gone is None or gone.link is None or gone.channel is None:
                return ()
            if gone.state is not ConcernState.WITHDRAWN:
                return ()
            return ((LinkKey(gone.channel, gone.link), MessageWithdrawn(now, gone.link, gone.id)),)
        case PeerInboxRead() | PeerMailHanded():
            handed: dict[LinkKey, list[str]] = {}
            # What a push carried, as what a read handed over (Decided 14):
            # written, or a restart restores it waiting and pushes it again.
            ids = (
                [c.id for c in before.peer_inbox_named(intent.node_id, intent.channel)]
                if isinstance(intent, PeerInboxRead)
                else [cid for carried in intent.carried for cid in carried.messages]
            )
            for cid in ids:
                now_is = after.concerns.get(cid)
                if (
                    now_is is None
                    or now_is is before.concerns.get(cid)
                    or now_is.delivered_at is None
                    or now_is.link is None
                    or now_is.channel is None
                ):
                    continue
                handed.setdefault(LinkKey(now_is.channel, now_is.link), []).append(now_is.id)
            # A push's time is the one its store wrote.
            return tuple(
                (
                    link,
                    MessagesDelivered(
                        (
                            intent.at
                            if isinstance(intent, PeerInboxRead)
                            else after.concerns[handed_ids[0]].delivered_at or now
                        ),
                        link.link_id,
                        tuple(handed_ids),
                    ),
                )
                for link, handed_ids in handed.items()
            )
        case _:
            return ()


def _changed(
    before: Mapping[str, Concern], after: Mapping[str, Concern], key: str
) -> Concern | None:
    """The peer message under ``key`` as the step left it, when the step changed it."""
    was = before.get(key)
    now = after.get(key)
    if now is None or now is was or now == was or not now.is_peer:
        return None
    return now


class _WriteFields(TypedDict, total=False):
    write_target: str | None
    write_text: str | None
    write_expects: str | None
    write_approver: str | None
    write_on_mismatch: str | None


def _write_fields(write: WriteRequest | None) -> _WriteFields:
    """A write request as ``MessagePosted``'s flat keys: all None for none."""
    if write is None:
        return {}
    return {
        "write_target": write.target,
        "write_text": write.text,
        "write_expects": write.expects,
        "write_approver": write.approver,
        "write_on_mismatch": write.on_mismatch,
    }


def _write_of(posted: MessagePosted) -> WriteRequest | None:
    """
    The write request ``posted`` carries, or None. One with some of its keys and
    not all was not written by a store, and is read as carrying none.
    """
    held = (posted.write_target, posted.write_text, posted.write_expects, posted.write_approver)
    target, text, expects, approver = held
    if target is None or text is None or expects is None or approver is None:
        return None
    return WriteRequest(target, text, expects, approver, posted.write_on_mismatch or "")


def _posted(message: Concern) -> tuple[tuple[LinkKey, Message], ...]:
    """
    A peer message as the store filed it, and what already became of it: the
    store files the record it is handed, so one handed over edited, delivered
    or withdrawn is written so.
    """
    if message.link is None or message.channel is None:
        return ()
    link = LinkKey(message.channel, message.link)
    facts: list[Message] = [
        MessagePosted(
            at=message.posted_at,
            channel_id=message.link,
            message_id=message.id,
            sender=_node(message.sender),
            recipient=_node(message.recipient),
            subject=message.subject,
            body=message.body,
            basis=None if message.basis is None else message.basis.value,
            task_id=message.task_id,
            needs_answer=message.needs_answer,
            re=message.re,
            quiet=message.quiet,
            supersedes=message.supersedes,
            status=None if message.status is None else message.status.value,
            as_of=message.as_of,
            as_of_wall=message.as_of_wall,
            source=message.source,
            **_write_fields(message.write),
            contract=message.contract,
        )
    ]
    if message.edited:
        facts.append(MessageEdited(message.posted_at, message.link, message.id, message.body))
    if message.delivered_at is not None and message.state is not ConcernState.POSTED:
        facts.append(MessagesDelivered(message.delivered_at, message.link, (message.id,)))
    if message.state is ConcernState.WITHDRAWN:
        facts.append(
            MessageWithdrawn(
                message.posted_at if message.delivered_at is None else message.delivered_at,
                message.link,
                message.id,
            )
        )
    return tuple((link, fact) for fact in facts)


def _node(node: NodeId) -> tuple[str, ...]:
    return (node[0],) if node[1] is None else (node[0], node[1])


def _party(said_as: tuple[str, ...]) -> NodeId | None:
    match said_as:
        case (session,):
            return (session, None)
        case (session, agent):
            return (session, agent)
        case _:
            return None


@dataclass(frozen=True, slots=True)
class Conversed:
    """
    One link's conversation, folded: the messages it holds as the store files
    them, and how many records could not be applied -- a message about another
    link, a second posting of one id, a mark on one the conversation never
    posted or on one already past it, a party or a basis no store wrote, or a
    kind this build does not define.
    """

    messages: tuple[Concern, ...] = ()
    unplaced: int = 0


def conversation(link: LinkKey, read: Iterable[Said], clock: boardlog.Clock) -> Conversed:
    """
    The messages a link's conversation holds, in the order they were posted,
    with every time moved onto the store's clock by ``clock``, the one reading
    of both clocks taken when the conversation was read. Pure.

    Each time is clamped to strictly before that reading, as a board restore's
    is (``store.restore._restored``): what the session does next is stamped at
    or after it. A withdrawal or a reason for one is this run's alone, so a
    message restored withdrawn has none.

    A mark a single writer could not have appended -- an edit or a delivery of
    a message not waiting, a withdrawal of one already withdrawn -- is not
    applied and is counted; the message stands as it was before it.
    """
    latest = math.nextafter(clock.monotonic, -math.inf)

    def at_of(wall: float) -> float:
        return min(clock.monotonic_at(wall), latest)

    held: dict[str, Concern] = {}
    unplaced = 0
    for fact in read:
        if isinstance(fact, Unrecognised) or fact.channel_id != link.link_id:
            unplaced += 1
            continue
        match fact:
            case MessagePosted():
                made = _message(link, fact, at_of)
                if made is None or fact.message_id in held:
                    unplaced += 1
                    continue
                held[fact.message_id] = made
            case MessageEdited():
                was = held.get(fact.message_id)
                if was is None or was.state is not ConcernState.POSTED:
                    unplaced += 1
                    continue
                held[fact.message_id] = dataclasses.replace(was, body=fact.body, edited=True)
            case MessageWithdrawn():
                was = held.get(fact.message_id)
                if was is None or was.state is ConcernState.WITHDRAWN:
                    unplaced += 1
                    continue
                held[fact.message_id] = dataclasses.replace(was, state=ConcernState.WITHDRAWN)
            case MessagesDelivered():
                for each in dict.fromkeys(fact.message_ids):
                    was = held.get(each)
                    # A push quoted a message withdrawn before it was taken: it
                    # was delivered, then withdrawn (Decided 14).
                    pushed = was is not None and was.state is ConcernState.WITHDRAWN
                    if was is None or not (was.state is ConcernState.POSTED or pushed):
                        unplaced += 1
                        continue
                    held[each] = dataclasses.replace(
                        was,
                        state=was.state if pushed else ConcernState.DELIVERED,
                        delivered_at=at_of(fact.at),
                    )
            case _:
                assert_never(fact)
    return Conversed(tuple(held.values()), unplaced)


def _message(
    link: LinkKey, posted: MessagePosted, at_of: Callable[[float], float]
) -> Concern | None:
    """
    ``posted`` as the waiting peer message the store filed, or None for one no
    store wrote: a party that is not a node, or fields ``Concern`` refuses.
    """
    sender, recipient = _party(posted.sender), _party(posted.recipient)
    if sender is None or recipient is None:
        return None
    try:
        basis = Basis.stated(posted.basis)
    except ValueError:
        # One this build does not define reads as unstated, as a board's does
        # (``store.restore._stated``): the claim is not put in the author's mouth.
        basis = None
    try:
        status = MessageStatus.stated(posted.status)
    except ValueError:
        status = None
    try:
        return Concern(
            id=posted.message_id,
            sender=sender,
            recipient=recipient,
            subject=posted.subject,
            body=posted.body,
            posted_at=at_of(posted.at),
            task_id=posted.task_id,
            basis=basis,
            channel=link.name,
            needs_answer=posted.needs_answer,
            re=posted.re,
            quiet=posted.quiet,
            link=link.link_id,
            supersedes=posted.supersedes,
            status=status,
            # Wall-clock as written; and the pair or neither, which ``Concern``
            # holds: a record with one of the two was not written by a store.
            as_of=posted.as_of,
            as_of_wall=posted.as_of_wall,
            source=posted.source,
            write=_write_of(posted),
            # A mark that names no version is refused by ``Concern``, so the
            # record is one no store wrote and is not placed.
            contract=posted.contract,
        )
    except ValueError:
        return None


# -- the pauses, written and read back ----------------------------------------------

# How a party to a pause is written (``PauseSet``): the operator, or a session by id.
_OPERATOR_WRITTEN = ("operator",)
_SESSION_WRITTEN = "session"


def written_party(party: PauseParty) -> tuple[str, ...]:
    """``party`` as a pause fact writes it."""
    return _OPERATOR_WRITTEN if party is THE_OPERATOR else (_SESSION_WRITTEN, party)


def _read_party(said_as: tuple[str, ...]) -> PauseParty | None:
    """The party a pause fact names, or None for a spelling no store wrote."""
    match said_as:
        case ("operator",):
            return THE_OPERATOR
        case ("session", session):
            return session
        case _:
            return None


def pause_set(channel_id: ChannelId, pause: Pause) -> PauseSet:
    """The fact that sets ``pause`` on the link ``channel_id``; whether it is lifted is not."""
    return PauseSet(
        at=pause.set_at,
        channel_id=channel_id,
        paused=pause.paused,
        trigger=pause.trigger,
        owner=written_party(pause.owner),
        check_in=pause.check_in,
        left_behind=pause.left_behind,
        set_by=written_party(pause.set_by),
    )


def paused_facts(
    before: Snapshot, intent: Intent, after: Snapshot
) -> tuple[tuple[LinkKey, PauseFact], ...]:
    """
    The pause facts one applied step adds to link pause logs, as (link, fact).
    Pure. Read off the two snapshots, as ``outcomes`` is, so a pause or a lift
    the store refused adds nothing, and a restore -- read back from these logs
    -- writes nothing to them. Every time is wall clock already, as a pause's
    are, so the shell moves none.

    A pause set again is written whole, and the one it replaced stays in the
    log before it.
    """
    match intent:
        case LinkPaused() | LinkPauseLifted():
            pass
        case _:
            return ()
    cid = intent.channel_id
    link, now_is, was = after.channels.get(cid), after.pauses.get(cid), before.pauses.get(cid)
    if link is None or now_is is None or now_is is was:
        return ()
    key = LinkKey(link.name, cid)
    if isinstance(intent, LinkPaused):
        return ((key, pause_set(cid, now_is)),)
    if now_is.lifted is None or (was is not None and was.lifted is not None):
        return ()
    lifted = PauseLifted(
        at=now_is.lifted.at, channel_id=cid, lifted_by=written_party(now_is.lifted.by)
    )
    return ((key, lifted),)


def charter_facts(
    before: Snapshot, intent: Intent, after: Snapshot
) -> tuple[tuple[LinkKey, CharterEdited], ...]:
    """
    The charter edit one applied step adds to a link's charter directory, as
    (link, fact). Pure. Read off the two snapshots, as ``paused_facts`` is, so
    an edit the store refused -- by an agent, of a closed link, or to the text
    already in force -- adds nothing. ``at`` is the intent's, wall clock
    already, so the shell moves none.
    """
    if not isinstance(intent, LinkCharterEdited):
        return ()
    cid = intent.channel_id
    was, now_is = before.channels.get(cid), after.channels.get(cid)
    if was is None or now_is is None or now_is.charter == was.charter:
        return ()
    return ((LinkKey(now_is.name, cid), CharterEdited(intent.at, cid, now_is.charter)),)


@dataclass(frozen=True, slots=True)
class Paused:
    """
    One link's pauses, folded: the latest pause set on it, lifted or not, or
    None when none was; and how many records could not be applied -- a fact
    about another link, a party no store wrote, a pause the link's members
    cannot hold (``Pause.fits``), a lift with no pause in force, or a kind
    this build does not define.
    """

    pause: Pause | None = None
    unplaced: int = 0


def paused(link: LinkKey, read: Iterable[Pausing], members: frozenset[str]) -> Paused:
    """
    The pause a link of ``members`` holds, from its pause facts in the order
    appended. Pure. Every time is wall clock, as written: a pause's times are
    ``Channel``'s, and are not moved onto the store's clock.

    A pause set replaces the one held, lifted or not. A lift applies to the
    pause held while nobody has lifted it, and to nothing else: a second lift
    is counted and changes nothing, so the first lifter stays the one recorded.
    """
    held: Pause | None = None
    unplaced = 0
    for fact in read:
        if isinstance(fact, Unrecognised) or fact.channel_id != link.link_id:
            unplaced += 1
            continue
        match fact:
            case PauseSet():
                owner, set_by = _read_party(fact.owner), _read_party(fact.set_by)
                if owner is None or set_by is None:
                    unplaced += 1
                    continue
                made = Pause(
                    paused=fact.paused,
                    trigger=fact.trigger,
                    owner=owner,
                    check_in=fact.check_in,
                    left_behind=fact.left_behind,
                    set_by=set_by,
                    set_at=fact.at,
                )
                if not made.fits(members):
                    unplaced += 1
                    continue
                held = made
            case PauseLifted():
                by = _read_party(fact.lifted_by)
                if held is None or held.lifted is not None or by is None:
                    unplaced += 1
                    continue
                lifted = dataclasses.replace(held, lifted=Lift(by, fact.at))
                if not lifted.fits(members):
                    unplaced += 1
                    continue
                held = lifted
            case _:
                assert_never(fact)
    return Paused(held, unplaced)


# -- the charter, edited and read back ----------------------------------------------


@dataclass(frozen=True, slots=True)
class Chartered:
    """
    One link's charter edits, folded: the charter the latest edit gave it, or
    None when it was never edited; the wall-clock time of every edit applied, in
    order; and how many records could not be applied -- an edit of another link,
    or a kind this build does not define.
    """

    charter: str | None = None
    edits: tuple[float, ...] = ()
    unplaced: int = 0


def chartered(link: LinkKey, read: Iterable[Chartering]) -> Chartered:
    """
    The charter of ``link`` after its edits, in the order appended. Pure. The
    latest edit is the charter now, whatever it replaced; every time is wall
    clock, as written.
    """
    charter: str | None = None
    edits: list[float] = []
    unplaced = 0
    for fact in read:
        if isinstance(fact, Unrecognised) or fact.channel_id != link.link_id:
            unplaced += 1
            continue
        charter = fact.charter
        edits.append(fact.at)
    return Chartered(charter, tuple(edits), unplaced)


# -- the tells of a close, a lift and a check-in, written and read back -------------


def told_facts(
    before: Snapshot, intent: Intent, after: Snapshot, at: float
) -> tuple[tuple[LinkKey, TellFact], ...]:
    """
    The tell facts one applied step adds to link told logs, as (link, fact),
    stamped ``at``, wall clock. Pure. Read off the two snapshots, as
    ``outcomes`` is.

    The operator's close that leaves leads to be told
    (``PeerWakes.closed_untold``) writes who, and a lift writes who is to be
    told of it (``Snapshot.lift_untold``). A lead's read that tells either
    writes that it was told. A wake is not a tell: the shell reports a dropped
    wake as it does a sent one. A due check-in's tell (``PeerWakes.check_in``)
    is the store's mark that it was told, by a wake or by a row, and is written
    when the store sets it. A restore is read back from these logs, so it
    writes nothing to them, and a sweep's ``LinkSwept`` writes nothing either:
    the writer that swept the link wrote who before reporting it.

    A pause set again drops a lift not yet told and writes nothing: the next
    start finds the newer pause in force, which no lift of an older one is
    told against (``remembered``).

    A stop (``PeerWakes.stopped``) is written when a root's end or a settle
    records it, told when a read lets its lead go, and ended when its
    session's settle lets it go (``_stop_facts``).
    """
    if isinstance(intent, AgentFinished | SessionSettled):
        return _stop_facts(before, after, at, None)
    match intent:
        case LinkPauseLifted():
            cid = intent.channel_id
            link, pause = after.channels.get(cid), after.pauses.get(cid)
            named = after.lift_untold.get(cid, frozenset())
            # A lift the store refused leaves the link's pause as it was.
            if (
                link is None
                or pause is None
                or pause.lifted is None
                or not named
                or before.pauses.get(cid) == pause
            ):
                return ()
            return (
                (
                    LinkKey(link.name, cid),
                    LinkLiftUntold(at, cid, pause.set_at, tuple(sorted(named))),
                ),
            )
        case LinkCheckInDue():
            cid = intent.channel_id
            link, was, now = (
                after.channels.get(cid),
                before.peer_wakes.get(cid),
                after.peer_wakes.get(cid),
            )
            mark = None if now is None else now.check_in
            if link is None or mark is None or (was is not None and was.check_in == mark):
                return ()
            return (
                (
                    LinkKey(link.name, cid),
                    LinkCheckInTold(
                        at, cid, mark.pause.set_at, mark.pause.check_in, mark.to_operator
                    ),
                ),
            )
        case ChannelClosed():
            cid = intent.channel_id
            link, was, now = (
                after.channels.get(cid),
                before.peer_wakes.get(cid),
                after.peer_wakes.get(cid),
            )
            untold = frozenset() if now is None else now.closed_untold
            had = frozenset() if was is None else was.closed_untold
            if link is None or not untold or untold == had:
                return ()
            return ((LinkKey(link.name, cid), LinkLeftUntold(at, cid, tuple(sorted(untold)))),)
        case PeerInboxRead() | PeerMailHanded():
            # A push's tell is a read's (Decided 14): written, or a restart
            # tells it again.
            if intent.node_id is not None and intent.node_id[1] is not None:
                return ()
            reader = intent.node_id[0] if isinstance(intent, PeerInboxRead) else intent.session_id
            still = frozenset(after.closed_untold_to(reader))
            closes: tuple[tuple[LinkKey, TellFact], ...] = tuple(
                (LinkKey(link.name, cid), LinkCloseTold(at, cid, reader))
                for cid in before.closed_untold_to(reader)
                if cid not in still and (link := after.channels.get(cid)) is not None
            )
            lifts: tuple[tuple[LinkKey, TellFact], ...] = tuple(
                (LinkKey(link.name, cid), LinkLiftTold(at, cid, reader))
                for cid in sorted(before.lift_untold)
                if reader in before.lift_untold[cid]
                and reader not in after.lift_untold.get(cid, frozenset())
                and (link := after.channels.get(cid)) is not None
            )
            return (*closes, *lifts, *_stop_facts(before, after, at, reader))
        case _:
            return ()


def _stop_facts(
    before: Snapshot, after: Snapshot, at: float, reader: str | None
) -> tuple[tuple[LinkKey, TellFact], ...]:
    """
    The tell facts of the stops one step changed on live links: a stop
    recorded or replaced (``LinkStopUntold``); with ``reader``, each stop the
    read told it of (``LinkStopTold``); and a stop let go of because its
    session settled (``LinkStopEnded``). Read off the two snapshots.
    """
    found: list[tuple[LinkKey, TellFact]] = []
    for cid in sorted(set(before.peer_wakes) | set(after.peer_wakes)):
        link = after.channels.get(cid)
        if link is None or not link.live:
            continue
        was = {s.session_id: s for s in _stops(before, cid)}
        now = {s.session_id: s for s in _stops(after, cid)}
        key = LinkKey(link.name, cid)
        for sid, stop in sorted(now.items()):
            had = was.get(sid)
            if had is None or (had.state, had.error, had.at) != (stop.state, stop.error, stop.at):
                found.append(
                    (
                        key,
                        LinkStopUntold(
                            at,
                            cid,
                            sid,
                            None if stop.state is None else stop.state.value,
                            stop.error,
                            tuple(sorted(stop.untold)),
                        ),
                    )
                )
            elif reader is not None and reader in had.untold and reader not in stop.untold:
                found.append((key, LinkStopTold(at, cid, sid, reader)))
        found.extend((key, LinkStopEnded(at, cid, sid)) for sid in sorted(set(was) - set(now)))
    return tuple(found)


def _stops(snap: Snapshot, cid: ChannelId) -> tuple[PeerStop, ...]:
    """
    The stops on ``cid`` the told log keeps.
    """
    owed = snap.peer_wakes.get(cid)
    return () if owed is None else owed.stopped


@dataclass(frozen=True, slots=True)
class StopsUntold:
    """
    One link's tells of a stop, folded: each member's stop that some other
    member is still to be told of, as written (its ``at`` wall-clock), and how
    many records could not be applied -- a fact about another link, a
    session or a reader the link does not have, a state this build does not
    know, or a tell of a stop not waiting to be told.
    """

    stops: tuple[PeerStop, ...] = ()
    unplaced: int = 0


def stops_untold(link: LinkKey, read: Iterable[Telling], members: frozenset[str]) -> StopsUntold:
    """
    Who of ``members`` is still to be told that the other member of ``link``
    stopped, from its tell facts in the order appended. Pure.

    A later ``LinkStopUntold`` of a session replaces its earlier one, as a
    later stop is of a later run; a ``LinkStopTold`` lets its reader go; a
    ``LinkStopEnded`` lets the stop go, its session having run again. The
    tells of a close, a lift and a check-in are passed over here.
    """
    held: dict[str, PeerStop] = {}
    unplaced = 0
    for fact in read:
        if isinstance(fact, Unrecognised) or fact.channel_id != link.link_id:
            unplaced += 1
            continue
        match fact:
            case (
                LinkLeftUntold()
                | LinkCloseTold()
                | LinkLiftUntold()
                | LinkLiftTold()
                | LinkCheckInTold()
            ):
                continue
            case LinkStopUntold():
                named = frozenset(fact.members)
                state = _agent_state(fact.state)
                if (
                    fact.session_id not in members
                    or not named <= members - {fact.session_id}
                    or isinstance(state, Malformed)
                ):
                    unplaced += 1
                    continue
                held[fact.session_id] = PeerStop(fact.session_id, state, fact.error, fact.at, named)
            case LinkStopTold():
                had = held.get(fact.session_id)
                if had is None or fact.reader not in had.untold:
                    unplaced += 1
                    continue
                held[fact.session_id] = dataclasses.replace(had, untold=had.untold - {fact.reader})
            case LinkStopEnded():
                if held.pop(fact.session_id, None) is None:
                    unplaced += 1
            case _:
                assert_never(fact)
    return StopsUntold(tuple(held[sid] for sid in sorted(held) if held[sid].untold), unplaced)


def _agent_state(value: str | None) -> AgentState | None | Malformed:
    """A stop's state as written, or ``Malformed`` for one this build does not know."""
    if value is None:
        return None
    try:
        return AgentState(value)
    except ValueError:
        return Malformed(f"no such state: {value}")


@dataclass(frozen=True, slots=True)
class Untold:
    """
    One link's tell facts, folded: the members still to be told it closed with
    mail on it, and how many records could not be applied -- a fact about
    another link, a member the link does not have, a tell of a lead not
    waiting to be told, or a kind this build does not define.

    ``swept`` is whether every ``LinkLeftUntold`` placed says a relink's sweep
    closed the link, and ``unknown`` whether any says its conversation could
    not be read; both False when nobody is waiting.
    """

    members: frozenset[str] = frozenset()
    unplaced: int = 0
    swept: bool = False
    unknown: bool = False


def untold(link: LinkKey, read: Iterable[Telling], members: frozenset[str]) -> Untold:
    """
    Who of ``members`` is still to be told ``link`` closed with mail on it,
    from its tell facts in the order appended. Pure.

    A second ``LinkLeftUntold`` adds to who is waiting and does not replace
    it: a link closes once, but an operator's close in one window and a
    relink's sweep in another can each write one, and neither may let a lead
    the other named go untold. **A lead told of the close is not waiting
    again**, whatever is written after: the link closed once, so a sweep that
    closes again a link whose own close was lost from its log names the same
    close, and its ``LinkLeftUntold`` is not a second one to tell.

    The link was swept only when no operator's close is among them, and its
    mail is unknown when any sweep could not read it: a count that may be
    short is not said as a count.

    The tells of a lift and of a check-in are ``remembered``'s, and are passed
    over here.
    """
    waiting: frozenset[str] = frozenset()
    told: frozenset[str] = frozenset()
    unplaced = 0
    swept = True
    unknown = False
    for fact in read:
        if isinstance(fact, Unrecognised) or fact.channel_id != link.link_id:
            unplaced += 1
            continue
        match fact:
            case (
                LinkLiftUntold()
                | LinkLiftTold()
                | LinkCheckInTold()
                | LinkStopUntold()
                | LinkStopTold()
                | LinkStopEnded()
            ):
                continue
            case LinkLeftUntold():
                named = frozenset(fact.members)
                if not named or not named <= members:
                    unplaced += 1
                    continue
                waiting = waiting | (named - told)
                swept = swept and fact.swept
                unknown = unknown or fact.unknown
            case LinkCloseTold():
                if fact.session_id not in waiting:
                    unplaced += 1
                    continue
                waiting = waiting - {fact.session_id}
                told = told | {fact.session_id}
            case _:
                assert_never(fact)
    if not waiting:
        return Untold(unplaced=unplaced)
    return Untold(waiting, unplaced, swept, unknown)


@dataclass(frozen=True, slots=True)
class Remembered:
    """
    One link's tells of a lift and of a due check-in, folded.

    ``lift`` is the ``set_at`` of the lifted pause and the members still to be
    told of its lift, or None when nobody is. ``check_in`` is the latest
    check-in told, as (``set_at``, ``check_in``, ``to_operator``), or None.
    Whether either still applies is for the pause the link restores with to
    say: a lift is told only while that pause is the lifted one, and a check-in
    is marked only while its pause is in force. ``unplaced`` counts what
    ``Untold``'s does, for these kinds.
    """

    lift: tuple[float, frozenset[str]] | None = None
    check_in: tuple[float, float, bool] | None = None
    unplaced: int = 0


def remembered(link: LinkKey, read: Iterable[Telling], members: frozenset[str]) -> Remembered:
    """
    Who of ``members`` is still to be told of ``link``'s lift, and the latest
    check-in told on it, from its tell facts in the order appended. Pure.

    A later ``LinkLiftUntold`` replaces an earlier one, as a later lift is of a
    later pause; a ``LinkLiftTold`` lets its lead go. The tells of a close are
    ``untold``'s, and are passed over here.
    """
    lift: tuple[float, frozenset[str]] | None = None
    check_in: tuple[float, float, bool] | None = None
    unplaced = 0
    for fact in read:
        if isinstance(fact, Unrecognised) or fact.channel_id != link.link_id:
            unplaced += 1
            continue
        match fact:
            case (
                LinkLeftUntold()
                | LinkCloseTold()
                | LinkStopUntold()
                | LinkStopTold()
                | LinkStopEnded()
            ):
                continue
            case LinkLiftUntold():
                named = frozenset(fact.members)
                if not named or not named <= members:
                    unplaced += 1
                    continue
                lift = (fact.set_at, named)
            case LinkLiftTold():
                if lift is None or fact.session_id not in lift[1]:
                    unplaced += 1
                    continue
                lift = (lift[0], lift[1] - {fact.session_id})
            case LinkCheckInTold():
                check_in = (fact.set_at, fact.check_in, fact.to_operator)
            case _:
                assert_never(fact)
    return Remembered(lift if lift is not None and lift[1] else None, check_in, unplaced)


def left_at_close(channel: Channel, messages: Iterable[Concern]) -> tuple[LeftOn, ...]:
    """
    What ``channel``'s conversation leaves each member that nothing will hand
    over or answer once it is closed, by member, or nothing. Pure. It is
    ``Snapshot.left_on`` asked of a world holding only this link and its
    messages, so a link the sweep closes is judged by the rule the operator's
    close is.
    """
    world = dataclasses.replace(
        Snapshot.empty(),
        channels=MappingProxyType({channel.id: channel}),
        concerns=MappingProxyType({m.id: m for m in messages if m.link == channel.id}),
    )
    return tuple(
        left for m in sorted(channel.members) if (left := world.left_on(channel.id, m)) is not None
    )
