"""
What a coordinated run measures: the decoded records of one run in, M1-M10 out
(``planning/2026-11-20-what-a-coordinated-run-measures.md``). Pure: no disk, no
clock, no network. The script that finds a run's records and reads them through
pptmstr's own readers is a shell over this (met-2), and it is run by the
operator after a run, never by the app (R1, R2).

**No figure leaves here without its source** (R10). A figure is one of three
values: ``Measured``, which carries the record it came from and refuses to be
built without one; ``NoInput``, an input the run was not given (a PR export, a
reading table, a session's transcript); and ``NoRecord``, a fact no record holds
(a tool approval, a restart, a field not yet built). A count over records that
were given and hold nothing is ``Measured(0, ...)``. A count over records that
were not given is never zero: it is ``NoInput``, so a report cannot print one
for the other.

**What was given and what was not are told apart by session.** ``RunRecords``
names the run's sessions, and each kind of record is given per session. A kind
given for none of them is ``NoInput``; given for some, the figure is measured
and its source names the sessions it is missing for.

**A judgement is a reading, printed beside the mechanical figure** (R5, R10).
Whether a reply answered or acknowledged, whether a ruling reversed another,
whether a message was a relay, whether a command wrote: the mechanical proxy is
computed here, the reading table's answer is a second figure marked ``read``,
and every row where the two disagree is listed.

**An operator prompt is a CLI transcript ``user`` entry with string content
that nothing else authored.** The CLI marks its own: ``isMeta``,
``isCompactSummary``, and an ``origin`` (a background task's notification
carries one). pptmstr's are marked only by their first words: every message
pptmstr sends into a session starts with ``AUTHORED_PREFIX``, the first sentence
of ``waketext.WAKE_HEADING`` (R9). A message pptmstr sends without it is counted
as the operator's, which is why R9 binds every new one.

**Times are wall-clock seconds** as the board, link and command records hold
them; transcript and PR timestamps are converted from ISO 8601. Calendar days
are taken in the ``tz`` the caller names, UTC unless told.
"""

from __future__ import annotations

import enum
import re
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from typing import Any, Generic, TypeVar

from . import boardlog
from .channels import facts
from .command import NOTHING, ByOperator, Command, Granted, Refused
from .journal import codec
from .shellscan import is_read_only

T = TypeVar("T")

# The words every message pptmstr authors into a session starts with (R9).
# ``WAKE_HEADING`` begins with them; ``tests/test_runmetrics.py`` pins that.
AUTHORED_PREFIX = "This message is from pptmstr, not from the operator."

# Tool uses that read rather than act, for the resume proxy (M10, R6): the CLI's
# readers and pptmstr's ``read_*``, ``why_blocked`` and ``ready``.
_READ_TOOLS = frozenset({"Read", "Grep", "Glob", "ToolSearch"})
_BUS_PREFIX = "mcp__pptmstr__"
_BUS_READS = frozenset({"why_blocked", "ready"})

_DAY_S = 86_400.0
_CONCERN_ID = re.compile(r"\bc-[0-9a-f]{12}\b")
_SUPERSEDES = re.compile(r"\bsupersedes\s+(c-[0-9a-f]{12})\b", re.IGNORECASE)
_DECISION_ID = re.compile(r"\bdq-[0-9a-f]{12}\b")


# -- what a figure is -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Measured(Generic[T]):
    """
    A figure computed from records, with the records it came from. ``read`` is
    True when the figure is a reading table's judgement and not a mechanical
    count.
    """

    value: T
    source: str
    read: bool = False

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("a measured figure names the record it came from")


@dataclass(frozen=True, slots=True)
class NoInput:
    """The input this figure needs was not given to the run: ``what`` names it."""

    what: str

    def __post_init__(self) -> None:
        if not self.what.strip():
            raise ValueError("no input names the input that is missing")


@dataclass(frozen=True, slots=True)
class NoRecord:
    """No record holds the fact this figure needs: ``what`` says which and why."""

    what: str

    def __post_init__(self) -> None:
        if not self.what.strip():
            raise ValueError("no record names the fact that has none")


Figure = Measured[T] | NoInput | NoRecord


@dataclass(frozen=True, slots=True)
class Ratio:
    """A run-level ratio, kept as its two counts; no value when nothing divides it."""

    numerator: int
    denominator: int

    @property
    def value(self) -> float | None:
        return None if self.denominator == 0 else self.numerator / self.denominator


# -- what goes in ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UserText:
    """A CLI transcript ``user`` entry whose content is a string."""

    at: float
    uuid: str
    text: str
    meta: bool = False
    compact_summary: bool = False
    # The CLI's ``origin.kind`` when it says it produced the entry, else None.
    origin: str | None = None


@dataclass(frozen=True, slots=True)
class CompactBoundary:
    """A CLI transcript ``system`` entry of subtype ``compact_boundary``."""

    at: float
    uuid: str
    trigger: str | None = None
    pre_tokens: int | None = None
    duration_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ToolUse:
    """One ``tool_use`` block of a CLI transcript ``assistant`` entry."""

    at: float
    uuid: str
    name: str


Entry = UserText | CompactBoundary | ToolUse


@dataclass(frozen=True, slots=True)
class Malformed:
    """A transcript entry of a kind measured here whose shape is not the one expected."""

    reason: str


@dataclass(frozen=True, slots=True)
class Transcript:
    """
    One CLI transcript: a session's lead (``agent`` None) or one of its
    sub-agents. ``malformed`` counts the entries ``decode_entry`` could not place.
    """

    session_id: str
    entries: tuple[Entry, ...]
    agent: str | None = None
    malformed: int = 0


@dataclass(frozen=True, slots=True)
class Board:
    """One session's board log, as ``journal.files.read`` decoded it under ``boardlog.KINDS``."""

    session_id: str
    records: tuple[boardlog.Record, ...]


@dataclass(frozen=True, slots=True)
class LinkConversation:
    """One link's ``messages/``, as ``channels.facts.decode_message`` read it."""

    link_id: str
    records: tuple[facts.Said, ...]


@dataclass(frozen=True, slots=True)
class SessionCommands:
    """One session's ``commands/``, as ``commandfile`` restored it."""

    session_id: str
    commands: tuple[Command, ...]
    unreadable: int = 0


@dataclass(frozen=True, slots=True)
class PullRequest:
    repo: str
    number: int
    created_at: float
    merged_at: float | None = None
    head_ref: str = ""
    author: str = ""


@dataclass(frozen=True, slots=True)
class PrExport:
    """The operator's ``gh pr list`` export (R7). ``source`` names the files."""

    prs: tuple[PullRequest, ...]
    source: str


@dataclass(frozen=True, slots=True)
class Reading:
    """
    A reading table (r3's ``CLASSIFY``): one reader's judgements. Each column is
    None when the reader did not read for it and a set, possibly empty, when it
    did -- so "read, and found none" is never "not read".
    """

    source: str
    # Command id -> True when the reader says it wrote.
    command_writes: Mapping[str, bool] | None = None
    # Message ids the reader marks as relays.
    relays: frozenset[str] | None = None
    # (relay, correction) message id pairs.
    corrections: frozenset[tuple[str, str]] | None = None
    # (earlier, later) decision id pairs the reader says are reversals.
    reversals: frozenset[tuple[str, str]] | None = None
    # Message ids the reader marks as acknowledgements, not answers.
    acks: frozenset[str] | None = None
    # (quiet message, later question) pairs the reader says asked it again.
    reasks: frozenset[tuple[str, str]] | None = None


@dataclass(frozen=True, slots=True)
class RunRecords:
    """
    Everything one run left that the script read. ``sessions`` are the run's
    members (R3); every other field is given per session or per link, and a
    session with no entry in a field was not given that record.
    """

    sessions: tuple[str, ...]
    boards: tuple[Board, ...] = ()
    links: tuple[LinkConversation, ...] = ()
    commands: tuple[SessionCommands, ...] = ()
    transcripts: tuple[Transcript, ...] = ()
    prs: PrExport | None = None
    reading: Reading | None = None
    # (start, end) in wall-clock seconds; derived from the records when None.
    window: tuple[float, float] | None = None
    # Member session id -> its ``created_at`` (``session.json``), for those whose
    # file states one. The derived window starts at the earliest of them (R3).
    created: Mapping[str, float] | None = None


# -- decoding the CLI's and GitHub's records --------------------------------------


def iso_seconds(text: str) -> float:
    """Wall-clock seconds from an ISO 8601 stamp; one with no offset is UTC."""
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.timestamp()


def decode_entry(obj: Mapping[str, Any]) -> tuple[Entry, ...] | Malformed:
    """
    The measured entries one CLI transcript line holds: none for a kind not
    measured here, several for an ``assistant`` entry with several tool uses,
    and ``Malformed`` for a measured kind whose fields are not as expected.
    """
    kind = obj.get("type")
    if kind not in ("user", "assistant", "system"):
        return ()
    if kind == "system" and obj.get("subtype") != "compact_boundary":
        return ()
    stamp, uuid = obj.get("timestamp"), obj.get("uuid")
    if not isinstance(stamp, str) or not isinstance(uuid, str):
        return Malformed(f"a {kind} entry without a timestamp and uuid")
    try:
        at = iso_seconds(stamp)
    except ValueError:
        return Malformed(f"a {kind} entry's timestamp is not ISO 8601: {stamp!r}")
    if kind == "system":
        meta = obj.get("compactMetadata")
        meta = meta if isinstance(meta, Mapping) else {}
        return (
            CompactBoundary(
                at=at,
                uuid=uuid,
                trigger=_str_or_none(meta.get("trigger")),
                pre_tokens=_int_or_none(meta.get("preTokens")),
                duration_ms=_int_or_none(meta.get("durationMs")),
            ),
        )
    message = obj.get("message")
    if not isinstance(message, Mapping):
        return Malformed(f"a {kind} entry without a message")
    content = message.get("content")
    if kind == "user":
        if not isinstance(content, str):
            return ()
        origin = obj.get("origin")
        return (
            UserText(
                at=at,
                uuid=uuid,
                text=content,
                meta=obj.get("isMeta") is True,
                compact_summary=obj.get("isCompactSummary") is True,
                origin=(
                    None
                    if origin is None
                    else str(origin.get("kind")) if isinstance(origin, Mapping) else str(origin)
                ),
            ),
        )
    if not isinstance(content, list):
        return ()
    uses: list[Entry] = []
    for block in content:
        if isinstance(block, Mapping) and block.get("type") == "tool_use":
            name = block.get("name")
            if not isinstance(name, str):
                return Malformed("a tool_use block without a name")
            uses.append(ToolUse(at=at, uuid=uuid, name=name))
    return tuple(uses)


def decode_pull_request(repo: str, obj: Mapping[str, Any]) -> PullRequest | Malformed:
    """One row of ``gh pr list --json number,url,createdAt,mergedAt,headRefName,author``."""
    number, created = obj.get("number"), obj.get("createdAt")
    if not isinstance(number, int) or not isinstance(created, str):
        return Malformed("a pull request without a number and createdAt")
    merged = obj.get("mergedAt")
    author = obj.get("author")
    try:
        return PullRequest(
            repo=repo,
            number=number,
            created_at=iso_seconds(created),
            merged_at=iso_seconds(merged) if isinstance(merged, str) and merged else None,
            head_ref=str(obj.get("headRefName") or ""),
            author=str(author.get("login") or "") if isinstance(author, Mapping) else "",
        )
    except ValueError as exc:
        return Malformed(f"pull request {number}: {exc}")


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# -- what comes out -------------------------------------------------------------


class ActKind(enum.Enum):
    """An operator act a record holds (M2)."""

    PROMPT = "prompt"
    DECISION_ANSWERED = "decision answered"
    DECISION_DISMISSED = "decision dismissed"
    COMMAND_RUN = "command run"
    COMMAND_REFUSED = "command refused"
    COMMAND_STOP = "command stop asked"


@dataclass(frozen=True, slots=True)
class Act:
    """One act, by the operator (M2) or by a session (M4's built-on window)."""

    at: float
    session_id: str
    kind: str
    ref: str


@dataclass(frozen=True, slots=True)
class Window:
    start: float
    end: float
    source: str
    # Records timed before their session's ``created_at`` (or the run's start,
    # for a session whose file states none): counted here, and left out of the
    # window, so one bad ``at`` cannot stretch it.
    outside: int = 0


@dataclass(frozen=True, slots=True)
class M1PrsPerDay:
    opened: Figure[int]
    per_day: Figure[tuple[tuple[str, int], ...]]
    days: Figure[int]


@dataclass(frozen=True, slots=True)
class M2OperatorLoad:
    prompts: Figure[int]
    decisions: Figure[int]
    commands: Figure[int]
    approvals: NoRecord
    acts: Figure[tuple[Act, ...]]
    presences: Figure[int]
    gap_s: float
    # Seconds between consecutive acts, ascending, so G can be chosen from data (O5).
    gaps: tuple[float, ...]
    per_pr: Figure[Ratio]
    # Transcript user entries with string content not counted, by why.
    excluded: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class CommandRow:
    command_id: str
    session_id: str
    asked: str
    ran: bool
    shellscan_read: bool
    reader_writes: bool | None
    # The asker's ``writes:`` (cmd-W1): True when it names targets, False when it
    # says ``nothing``, None when the request states neither -- one filed before
    # the field, which is never read as ``nothing``.
    asker_writes: bool | None = None
    # The request holds a ``writes`` its file could not read (``Command.unreadable``):
    # stated, and neither filed before the field nor ``nothing``.
    asker_unreadable: bool = False


@dataclass(frozen=True, slots=True)
class M3Commands:
    asked: Figure[int]
    ran: Figure[int]
    shellscan_read: Figure[int]
    shellscan_write: Figure[int]
    reader_read: Figure[int]
    reader_write: Figure[int]
    # Commands whose asker named what they write.
    asker_writes: Figure[int]
    # Commands whose asker said they write nothing.
    asker_nothing: Figure[int]
    # Commands filed before the field: their split is the reading table's.
    asker_not_stated: Figure[int]
    # Commands whose ``writes`` is in their file and could not be read.
    asker_unreadable: Figure[int]
    rows: tuple[CommandRow, ...]
    # Rows where shellscan and the reader disagree.
    disagreements: tuple[CommandRow, ...]
    # Rows where the asker stated writes and shellscan, or the reader, says otherwise.
    asker_shellscan_disagreements: tuple[CommandRow, ...]
    asker_reader_disagreements: tuple[CommandRow, ...]
    # The finding the asker's column cannot catch alone: it said ``nothing`` and
    # the reader says it wrote.
    said_nothing_read_write: tuple[CommandRow, ...]
    # Commands the reading table does not cover, when there is one.
    unread: tuple[str, ...]
    per_pr: Figure[Ratio]


@dataclass(frozen=True, slots=True)
class Correction:
    relay_id: str
    correction_id: str
    # True when the correction's text says ``SUPERSEDES <relay>``; False when it
    # only names the relay's id.
    keyword: bool
    from_reading: bool
    # True when the correction's ``supersedes`` field names the relay (msg-1).
    field: bool = False


@dataclass(frozen=True, slots=True)
class BuiltOn:
    """The recipient's acts between its delivery of a relay and of its correction."""

    relay_id: str
    correction_id: str
    recipient: str | None
    start: float | None
    end: float | None
    acts: tuple[Act, ...]


@dataclass(frozen=True, slots=True)
class M4Relays:
    relays: Figure[int]
    relays_read: Figure[int]
    relay_disagreements: tuple[str, ...]
    # Relays a later message's ``supersedes`` field names.
    supersedes: Figure[int]
    candidates: tuple[Correction, ...]
    corrected: Figure[int]
    corrected_read: Figure[int]
    built_on: tuple[BuiltOn, ...]
    built_on_count: Figure[int]


@dataclass(frozen=True, slots=True)
class RulingPair:
    earlier: str
    later: str
    why: str
    hours: float


@dataclass(frozen=True, slots=True)
class M5Reversals:
    candidates: tuple[RulingPair, ...]
    candidate_count: Figure[int]
    reversals_read: Figure[int]
    # Pairs the reader called reversals that are not candidates here.
    read_not_candidate: tuple[tuple[str, str], ...]
    # A relayed ruling (a relay naming a decision id) and the later message
    # whose ``supersedes`` names it, within 24 h: (ruling, superseding) ids.
    relayed_candidates: tuple[RulingPair, ...]
    relayed: Figure[int]


@dataclass(frozen=True, slots=True)
class M6PrLatency:
    opened: Figure[int]
    merged: Figure[int]
    # (repo, number, hours from opened to merged)
    to_merge: tuple[tuple[str, int, float], ...]
    median_hours_to_merge: Figure[float]
    posted: NoRecord


@dataclass(frozen=True, slots=True)
class Resolution:
    message_id: str
    at: float
    latency_s: float
    # Messages on the link, both directions, from the question to this one.
    messages: int


@dataclass(frozen=True, slots=True)
class Question:
    message_id: str
    link: str
    asked_at: float
    answered: Resolution | None
    substantive: Resolution | None
    substantive_read: Resolution | None


@dataclass(frozen=True, slots=True)
class M7Questions:
    questions: Figure[int]
    withdrawn: Figure[int]
    answered: Figure[int]
    answered_messages: Figure[Ratio]
    substantive: Figure[int]
    substantive_messages: Figure[Ratio]
    substantive_read: Figure[int]
    substantive_read_messages: Figure[Ratio]
    rows: tuple[Question, ...]
    # Replies to a question where ``quiet`` and the reader's ack mark disagree.
    ack_disagreements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReAsk:
    quiet_id: str
    ask_id: str
    # The ask was sent before the quiet message was delivered, or it never was.
    unread: bool


@dataclass(frozen=True, slots=True)
class M8ReAsks:
    quiet: Figure[int]
    asked_while_unread: Figure[int]
    candidates: tuple[ReAsk, ...]
    reasks_read: Figure[int]


@dataclass(frozen=True, slots=True)
class Compaction:
    session_id: str
    agent: str | None
    at: float
    day: str
    trigger: str | None
    duration_ms: int | None


@dataclass(frozen=True, slots=True)
class M9Compactions:
    leads: Figure[int]
    subagents: Figure[int]
    # (day, leads, sub-agents)
    per_day: Figure[tuple[tuple[str, int, int], ...]]
    rows: tuple[Compaction, ...]


@dataclass(frozen=True, slots=True)
class Resume:
    session_id: str
    agent: str | None
    compacted_at: float
    resumed_at: float | None
    reads: int
    first_act: str | None

    @property
    def minutes(self) -> float | None:
        return None if self.resumed_at is None else (self.resumed_at - self.compacted_at) / 60


@dataclass(frozen=True, slots=True)
class M10Resume:
    proxy: str
    median_minutes: Figure[float]
    unresumed: Figure[int]
    rows: tuple[Resume, ...]
    restarts: NoRecord


@dataclass(frozen=True, slots=True)
class Metrics:
    window: Window
    m1: M1PrsPerDay
    m2: M2OperatorLoad
    m3: M3Commands
    m4: M4Relays
    m5: M5Reversals
    m6: M6PrLatency
    m7: M7Questions
    m8: M8ReAsks
    m9: M9Compactions
    m10: M10Resume
    # (where, count) of records no metric could place (R8), never skipped silently.
    unplaced: tuple[tuple[str, int], ...] = field(default=())


# -- the core ---------------------------------------------------------------------

RESUME_PROXY = (
    "proxy (R6): from a compact_boundary to the session's first tool use outside "
    "the read set, not a measured resume"
)


def measure(records: RunRecords, *, gap_s: float, tz: tzinfo = UTC) -> Metrics:
    """
    M1-M10 over one run. ``gap_s`` is G, the most seconds between two operator
    acts of one presence (O5); it is printed with the result.
    """
    if gap_s < 0:
        raise ValueError("G is a gap, not negative")
    messages = _messages(records)
    window = _window(records, messages)
    acts = _operator_acts(records)
    return Metrics(
        window=window,
        m1=_m1(records.prs, window, tz),
        m2=_m2(records, acts, gap_s),
        m3=_m3(records),
        m4=_m4(records, messages),
        m5=_m5(records, messages),
        m6=_m6(records.prs),
        m7=_m7(records, messages),
        m8=_m8(records, messages),
        m9=_m9(records, tz),
        m10=_m10(records),
        unplaced=_unplaced(records),
    )


# -- coverage -------------------------------------------------------------------


def _coverage(kind: str, given: Iterable[str], sessions: Sequence[str]) -> str | None:
    """
    The source suffix for records given per session: None when given for none of
    the run's sessions, which the caller turns into ``NoInput``.
    """
    have = set(given)
    if sessions and not have & set(sessions):
        return None
    if not sessions and not have:
        return None
    missing = [s for s in sessions if s not in have]
    return f"; {kind} not given for {', '.join(missing)}" if missing else ""


def _no_input_or(
    suffix: str | None, what: str, value: T, source: str, read: bool = False
) -> Figure[T]:
    if suffix is None:
        return NoInput(what)
    return Measured(value, source + suffix, read)


def _from_field(
    suffix: str | None,
    what: str,
    field_name: str,
    stated: int,
    total: int,
    value: T,
    source: str,
    instead: str,
) -> Figure[T]:
    """
    A figure counted from a field a record may not state, because the record was
    written before the field existed or its writer left it out. Records were
    given and none states the field: ``NoRecord``, which points at ``instead``
    -- the reading table's figure -- because a run recorded before the field
    would otherwise count zero. Some state it: measured, the source saying how
    many did not. No records at all: an honest zero, since there is nothing the
    field could have said.
    """
    if suffix is None:
        return NoInput(what)
    if total and not stated:
        return NoRecord(
            f"no record of this run states {field_name} (written before the field "
            f"existed, or left unstated); {instead}"
        )
    unstated = total - stated
    note = f"; {unstated} of {total} state no {field_name} and are not counted" if unstated else ""
    return Measured(value, source + suffix + note)


# -- peer messages, from both homes ---------------------------------------------


@dataclass(frozen=True, slots=True)
class _Message:
    id: str
    link: str
    at: float
    sender: str
    recipient: str | None
    text: str
    basis: str | None
    needs_answer: bool
    re: str | None
    quiet: bool
    withdrawn: bool
    delivered_at: float | None
    # The message this one says it supersedes (msg-1); None when it states none,
    # and always None for board mail, whose record has no such key.
    supersedes: str | None = None
    # Whether the record carries the ``supersedes`` key, null or not: a link
    # message written before msg-1 does not, and board mail never does. Only a
    # message that carries it can count towards a zero.
    supersedes_stated: bool = False


def _messages(records: RunRecords) -> tuple[_Message, ...]:
    """
    Every peer message of the run: board ``peer-posted`` (filed in the sender's
    log with its edits, withdrawals and deliveries) and link ``messages/``.
    """
    posted: dict[str, tuple[float, str, boardlog.PeerPosted]] = {}
    bodies: dict[str, str] = {}
    gone: set[str] = set()
    delivered: dict[str, float] = {}
    for board in records.boards:
        for record in board.records:
            match record:
                case boardlog.PeerPosted():
                    posted.setdefault(record.concern_id, (record.at, board.session_id, record))
                case boardlog.Edited():
                    bodies[record.concern_id] = record.body
                case boardlog.Withdrawn() | boardlog.PeerRetracted():
                    gone.add(record.concern_id)
                case boardlog.Delivered():
                    for cid in record.concern_ids:
                        delivered[cid] = min(delivered.get(cid, record.at), record.at)
                case _:
                    pass
    out = [
        _Message(
            id=cid,
            link=p.link,
            at=at,
            sender=p.sender_id[0] if p.sender_id else owner,
            recipient=p.recipient_id[0] if p.recipient_id else None,
            text=f"{p.subject}\n{bodies.get(cid, p.body)}",
            basis=p.basis,
            needs_answer=p.needs_answer,
            re=p.re,
            quiet=p.quiet,
            withdrawn=cid in gone,
            delivered_at=delivered.get(cid),
        )
        for cid, (at, owner, p) in posted.items()
    ]
    for link in records.links:
        lposted: dict[str, facts.MessagePosted] = {}
        lbodies: dict[str, str] = {}
        lgone: set[str] = set()
        ldelivered: dict[str, float] = {}
        for said in link.records:
            match said:
                case facts.MessagePosted():
                    lposted.setdefault(said.message_id, said)
                case facts.MessageEdited():
                    lbodies[said.message_id] = said.body
                case facts.MessageWithdrawn():
                    lgone.add(said.message_id)
                case facts.MessagesDelivered():
                    for mid in said.message_ids:
                        ldelivered[mid] = min(ldelivered.get(mid, said.at), said.at)
                case _:
                    pass
        out.extend(
            _Message(
                id=mid,
                link=link.link_id,
                at=m.at,
                sender=m.sender[0],
                recipient=m.recipient[0] if m.recipient else None,
                text=f"{m.subject}\n{lbodies.get(mid, m.body)}",
                basis=m.basis,
                needs_answer=m.needs_answer,
                re=m.re,
                quiet=m.quiet,
                withdrawn=mid in lgone,
                delivered_at=ldelivered.get(mid),
                supersedes=m.supersedes,
                supersedes_stated="supersedes" not in m.absent,
            )
            for mid, m in lposted.items()
            if mid not in posted
        )
    return tuple(sorted(out, key=lambda m: (m.at, m.id)))


def _mail_suffix(records: RunRecords) -> str | None:
    if not records.boards and not records.links:
        return None
    board = _coverage("board log", (b.session_id for b in records.boards), records.sessions)
    return "; board logs not given" if board is None else board


# -- the window -----------------------------------------------------------------


def _window(records: RunRecords, messages: Sequence[_Message]) -> Window:
    """
    R3's window: from the earliest member's ``created_at`` to the latest record
    inside the members' lifetimes. A record timed before its own session's
    ``created_at`` is outside that session's lifetime: it is counted in
    ``Window.outside`` and does not move either end. Nothing bounds a lifetime
    from above -- ``session.json`` keeps only the latest launch's end -- so a
    record timed in the future still stretches the end.

    With no ``created_at`` given, the window is the earliest to the latest
    record, and its source says so.
    """
    if records.window is not None:
        return Window(*records.window, source="given")
    timed: list[tuple[float, str]] = [(m.at, m.sender) for m in messages]
    for board in records.boards:
        timed.extend((r.at, board.session_id) for r in board.records)
    for sc in records.commands:
        timed.extend((c.asked_at, sc.session_id) for c in sc.commands)
        timed.extend((c.end.at, sc.session_id) for c in sc.commands if c.end is not None)
    for t in records.transcripts:
        timed.extend((e.at, t.session_id) for e in t.entries)
    created = {s: at for s, at in (records.created or {}).items() if s in set(records.sessions)}
    if not created:
        if not timed:
            return Window(0.0, 0.0, source="no record: the run was given no timed record")
        times = [at for at, _ in timed]
        return Window(
            min(times),
            max(times),
            source="earliest to latest record given; no member's created_at was given (R3)",
        )
    start = min(created.values())
    inside = [at for at, owner in timed if at >= created.get(owner, start)]
    outside = len(timed) - len(inside)
    source = (
        "the earliest member's created_at (session.json) to the latest record "
        "inside the members' lifetimes"
    )
    if outside:
        source += f"; {outside} record(s) timed before their session's created_at left out"
    return Window(start, max(inside, default=start), source=source, outside=outside)


def _day(at: float, tz: tzinfo) -> str:
    return datetime.fromtimestamp(at, tz).date().isoformat()


# -- M1 and M6: pull requests (outside, R7) -------------------------------------

_NO_PRS = "a GitHub PR export (gh pr list --json ...), which the operator produces (R7)"


def _m1(prs: PrExport | None, window: Window, tz: tzinfo) -> M1PrsPerDay:
    if prs is None:
        return M1PrsPerDay(NoInput(_NO_PRS), NoInput(_NO_PRS), NoInput(_NO_PRS))
    per: dict[str, int] = {}
    for pr in prs.prs:
        day = _day(pr.created_at, tz)
        per[day] = per.get(day, 0) + 1
    src = f"PR export ({prs.source}): createdAt"
    days: Figure[int]
    if window.source.startswith("no record"):
        days = NoRecord("the run's window: " + window.source)
    else:
        first = datetime.fromtimestamp(window.start, tz).date()
        last = datetime.fromtimestamp(window.end, tz).date()
        days = Measured((last - first).days + 1, f"calendar days of the window ({window.source})")
    return M1PrsPerDay(
        opened=Measured(len(prs.prs), src),
        per_day=Measured(tuple(sorted(per.items())), src),
        days=days,
    )


def _m6(prs: PrExport | None) -> M6PrLatency:
    posted = NoRecord(
        "'posted for review' is a post in Slack or the ticketing tool; "
        "no pptmstr record holds one until des-hands records posts (O4)"
    )
    if prs is None:
        return M6PrLatency(NoInput(_NO_PRS), NoInput(_NO_PRS), (), NoInput(_NO_PRS), posted)
    rows = tuple(
        (pr.repo, pr.number, (pr.merged_at - pr.created_at) / 3600)
        for pr in prs.prs
        if pr.merged_at is not None
    )
    src = f"PR export ({prs.source})"
    median: Figure[float] = (
        Measured(statistics.median(r[2] for r in rows), f"{src}: mergedAt - createdAt")
        if rows
        else NoRecord("no PR in the export was merged")
    )
    return M6PrLatency(
        opened=Measured(len(prs.prs), f"{src}: createdAt"),
        merged=Measured(len(rows), f"{src}: mergedAt"),
        to_merge=rows,
        median_hours_to_merge=median,
        posted=posted,
    )


def _per_pr(numerator: Figure[int], prs: PrExport | None) -> Figure[Ratio]:
    if prs is None:
        return NoInput(_NO_PRS)
    if not isinstance(numerator, Measured):
        return numerator
    return Measured(
        Ratio(numerator.value, len(prs.prs)),
        f"{numerator.source}, over PR export ({prs.source})",
        numerator.read,
    )


# -- M2: operator acts and presences --------------------------------------------


def _prompt_exclusion(entry: UserText) -> str | None:
    if entry.meta:
        return "isMeta"
    if entry.compact_summary:
        return "isCompactSummary"
    if entry.origin is not None:
        return f"origin {entry.origin}"
    if entry.text.startswith(AUTHORED_PREFIX):
        return "pptmstr-authored"
    return None


def _operator_acts(records: RunRecords) -> tuple[Act, ...]:
    acts: list[Act] = []
    for t in records.transcripts:
        if t.agent is not None:
            continue
        for e in t.entries:
            if isinstance(e, UserText) and _prompt_exclusion(e) is None:
                acts.append(Act(e.at, t.session_id, ActKind.PROMPT.value, f"transcript {e.uuid}"))
    for board in records.boards:
        for r in board.records:
            if isinstance(r, boardlog.Answered):
                kind = ActKind.DECISION_ANSWERED
            elif isinstance(r, boardlog.Dismissed):
                kind = ActKind.DECISION_DISMISSED
            else:
                continue
            acts.append(Act(r.at, board.session_id, kind.value, f"{r.KIND} {r.decision_id}"))
    for sc in records.commands:
        for c in sc.commands:
            # A granted run was made under a grant typed at launch, and nobody
            # read it: its ``started_at`` is no act of the operator's.
            if c.run is not None and isinstance(c.run.approval, ByOperator):
                acts.append(
                    Act(c.run.started_at, sc.session_id, ActKind.COMMAND_RUN.value, f"{c.id} run")
                )
            if c.stop_asked_at is not None:
                acts.append(
                    Act(c.stop_asked_at, sc.session_id, ActKind.COMMAND_STOP.value, f"{c.id} stop")
                )
            if c.end is not None and isinstance(c.end.outcome, Refused):
                acts.append(
                    Act(c.end.at, sc.session_id, ActKind.COMMAND_REFUSED.value, f"{c.id} end")
                )
    return tuple(sorted(acts, key=lambda a: (a.at, a.session_id, a.ref)))


def _m2(records: RunRecords, acts: tuple[Act, ...], gap_s: float) -> M2OperatorLoad:
    leads = [t for t in records.transcripts if t.agent is None]
    t_cov = _coverage("CLI transcript", (t.session_id for t in leads), records.sessions)
    b_cov = _coverage("board log", (b.session_id for b in records.boards), records.sessions)
    c_cov = _coverage(
        "command directory", (c.session_id for c in records.commands), records.sessions
    )

    def count(kinds: set[str]) -> int:
        return sum(1 for a in acts if a.kind in kinds)

    granted = sum(
        1
        for sc in records.commands
        for c in sc.commands
        if c.run is not None and isinstance(c.run.approval, Granted)
    )
    excluded: dict[str, int] = {}
    for t in leads:
        for e in t.entries:
            if isinstance(e, UserText) and (why := _prompt_exclusion(e)) is not None:
                excluded[why] = excluded.get(why, 0) + 1

    prompts = _no_input_or(
        t_cov,
        "the run's lead CLI transcripts",
        count({ActKind.PROMPT.value}),
        "CLI transcripts: user entries with string content, not the CLI's and not pptmstr's",
    )
    decisions = _no_input_or(
        b_cov,
        "the run's board logs",
        count({ActKind.DECISION_ANSWERED.value, ActKind.DECISION_DISMISSED.value}),
        "board logs: decision-answered, decision-dismissed",
    )
    commands = _no_input_or(
        c_cov,
        "the run's command directories",
        count(
            {ActKind.COMMAND_RUN.value, ActKind.COMMAND_REFUSED.value, ActKind.COMMAND_STOP.value}
        ),
        "command directories: run.json the operator approved, a refused end.json, "
        "stop_asked_at"
        + (f"; {granted} granted run(s) not counted, nobody read them" if granted else ""),
    )
    given = [
        s
        for s, cov in (("prompts", t_cov), ("decisions", b_cov), ("commands", c_cov))
        if cov is not None
    ]
    missing = [
        s
        for s, cov in (("prompts", t_cov), ("decisions", b_cov), ("commands", c_cov))
        if cov is None
    ]
    steps = [b.at - a.at for a, b in zip(acts, acts[1:], strict=False)]
    gaps = tuple(sorted(steps))
    all_acts: Figure[tuple[Act, ...]]
    presences: Figure[int]
    if not given:
        all_acts = NoInput("transcripts, board logs and command directories")
        presences = NoInput("transcripts, board logs and command directories")
    else:
        src = "operator acts: " + ", ".join(given)
        if missing:
            src += f"; no input for {', '.join(missing)}"
        src += "; tool approvals have no record (O1)"
        all_acts = Measured(acts, src)
        groups = 0 if not acts else 1 + sum(1 for g in steps if g > gap_s)
        presences = Measured(groups, f"{src}; G = {gap_s:g} s")
    return M2OperatorLoad(
        prompts=prompts,
        decisions=decisions,
        commands=commands,
        approvals=NoRecord(
            "a tool approval the operator granted leaves no record (O1); "
            "only those that added writes reach a board log, as task-writes-accrued"
        ),
        acts=all_acts,
        presences=presences,
        gap_s=gap_s,
        gaps=gaps,
        per_pr=_per_pr(presences, records.prs),
        excluded=tuple(sorted(excluded.items())),
    )


# -- M3: commands, read vs write --------------------------------------------------


def _m3(records: RunRecords) -> M3Commands:
    cov = _coverage("command directory", (c.session_id for c in records.commands), records.sessions)
    reading = records.reading
    table = None if reading is None else reading.command_writes
    rows = tuple(
        CommandRow(
            command_id=c.id,
            session_id=sc.session_id,
            asked=c.asked,
            ran=c.run is not None,
            shellscan_read=is_read_only(c.asked),
            reader_writes=None if table is None else table.get(c.id),
            asker_writes=None if c.writes is None else c.writes is not NOTHING,
            asker_unreadable=c.unreadable_reason("writes") is not None,
        )
        for sc in records.commands
        for c in sc.commands
    )
    what = "the run's command directories"
    src = "command directories: request.json"
    no_table = NoInput("a reading table with a command column")
    reader_read: Figure[int] = no_table
    reader_write: Figure[int] = no_table
    unread: tuple[str, ...] = ()
    disagreements: tuple[CommandRow, ...] = ()
    if table is not None and reading is not None and cov is not None:
        rsrc = f"reading table ({reading.source}) over {src}{cov}"
        reader_read = Measured(sum(1 for r in rows if r.reader_writes is False), rsrc, read=True)
        reader_write = Measured(sum(1 for r in rows if r.reader_writes is True), rsrc, read=True)
        unread = tuple(r.command_id for r in rows if r.reader_writes is None)
        disagreements = tuple(
            r for r in rows if r.reader_writes is not None and r.reader_writes == r.shellscan_read
        )
    asked = _no_input_or(cov, what, len(rows), src)
    stated = [r for r in rows if r.asker_writes is not None]
    wsrc = "command directories: request.json writes:, as the asker stated it (unchecked)"
    instead = "the reading table's command column is the write figure"

    def asker(value: int) -> Figure[int]:
        return _from_field(cov, what, "writes:", len(stated), len(rows), value, wsrc, instead)

    reader_vs_asker = tuple(
        r for r in stated if r.reader_writes is not None and r.reader_writes != r.asker_writes
    )
    return M3Commands(
        asked=asked,
        ran=_no_input_or(cov, what, sum(1 for r in rows if r.ran), "command directories: run.json"),
        shellscan_read=_no_input_or(
            cov,
            what,
            sum(1 for r in rows if r.shellscan_read),
            f"shellscan.is_read_only over {src}",
        ),
        shellscan_write=_no_input_or(
            cov,
            what,
            sum(1 for r in rows if not r.shellscan_read),
            f"shellscan.is_read_only over {src} (not read-only: a lower bound for read)",
        ),
        reader_read=reader_read,
        reader_write=reader_write,
        asker_writes=asker(sum(1 for r in stated if r.asker_writes)),
        asker_nothing=asker(sum(1 for r in stated if not r.asker_writes)),
        asker_not_stated=_no_input_or(
            cov,
            what,
            sum(1 for r in rows if r.asker_writes is None and not r.asker_unreadable),
            f"command directories: request.json with no writes: ({instead})",
        ),
        asker_unreadable=_no_input_or(
            cov,
            what,
            sum(1 for r in rows if r.asker_unreadable),
            "command directories: request.json whose writes: is unreadable in its file",
        ),
        rows=rows,
        disagreements=disagreements,
        asker_shellscan_disagreements=tuple(
            r for r in stated if r.asker_writes == r.shellscan_read
        ),
        asker_reader_disagreements=reader_vs_asker,
        said_nothing_read_write=tuple(
            r for r in reader_vs_asker if r.asker_writes is False and r.reader_writes
        ),
        unread=unread,
        per_pr=_per_pr(asked, records.prs),
    )


# -- M4: relays corrected, and built on first -----------------------------------


def _m4(records: RunRecords, messages: Sequence[_Message]) -> M4Relays:
    cov = _mail_suffix(records)
    reading = records.reading
    by_id = {m.id: m for m in messages}
    mechanical = {m.id for m in messages if m.basis == "relayed"}
    read_relays = None if reading is None else reading.relays
    relays = mechanical | (read_relays or frozenset())
    what = "the run's board logs or link messages"
    src = "peer messages (peer-posted, link-message-posted)"

    candidates: list[Correction] = []
    read_pairs = set(() if reading is None or reading.corrections is None else reading.corrections)
    for relay_id in sorted(relays):
        relay = by_id.get(relay_id)
        if relay is None:
            continue
        for m in messages:
            if m.at <= relay.at or m.id == relay_id:
                continue
            keyword = relay_id in _SUPERSEDES.findall(m.text)
            by_field = m.supersedes == relay_id
            if keyword or by_field or relay_id in _CONCERN_ID.findall(m.text):
                candidates.append(
                    Correction(relay_id, m.id, keyword, (relay_id, m.id) in read_pairs, by_field)
                )
    named = {(c.relay_id, c.correction_id) for c in candidates}
    candidates.extend(Correction(r, c, False, True) for r, c in sorted(read_pairs - named))
    pairs = [c for c in candidates if c.keyword or c.field or c.from_reading]
    based = sum(1 for m in messages if m.basis is not None)
    superseding = sum(1 for m in messages if m.supersedes_stated)
    built = tuple(_built_on(records, by_id, c.relay_id, c.correction_id) for c in pairs)

    relays_read: Figure[int] = NoInput("a reading table with a relay column")
    disagreements: tuple[str, ...] = ()
    if read_relays is not None and reading is not None and cov is not None:
        relays_read = Measured(len(read_relays), f"reading table ({reading.source})", read=True)
        # A message that states no basis cannot disagree with the reader: the
        # reader's mark is the only word on it.
        disagreements = tuple(
            sorted(
                i for i in mechanical ^ read_relays if i not in by_id or by_id[i].basis is not None
            )
        )
    corrected_read: Figure[int] = NoInput("a reading table with a correction column")
    if reading is not None and reading.corrections is not None and cov is not None:
        corrected_read = Measured(
            len({r for r, _ in reading.corrections}), f"reading table ({reading.source})", read=True
        )
    return M4Relays(
        relays=_from_field(
            cov,
            what,
            "a basis",
            based,
            len(messages),
            len(mechanical),
            f"{src}: basis relayed",
            "the reading table's relay column is the relay figure",
        ),
        relays_read=relays_read,
        relay_disagreements=disagreements,
        supersedes=_from_field(
            cov,
            what,
            "supersedes",
            superseding,
            len(messages),
            len({c.relay_id for c in candidates if c.field}),
            f"{src}: a later message whose supersedes names the relay",
            "corrections are the SUPERSEDES keyword and the reading table's column",
        ),
        candidates=tuple(candidates),
        corrected=_no_input_or(
            cov,
            what,
            len({c.relay_id for c in candidates if c.keyword}),
            f"{src}: a later message saying SUPERSEDES <relay>",
        ),
        corrected_read=corrected_read,
        built_on=built,
        built_on_count=_no_input_or(
            cov,
            what,
            len({b.relay_id for b in built if b.acts}),
            f"{src}, board logs, command directories: the recipient's acts between deliveries",
        ),
    )


def _built_on(
    records: RunRecords, by_id: Mapping[str, _Message], relay_id: str, correction_id: str
) -> BuiltOn:
    relay, correction = by_id.get(relay_id), by_id.get(correction_id)
    recipient = None if relay is None else relay.recipient
    start = None if relay is None else relay.delivered_at
    end = None if correction is None else correction.delivered_at
    if recipient is None or start is None:
        return BuiltOn(relay_id, correction_id, recipient, start, end, ())

    def inside(at: float) -> bool:
        return at > start and (end is None or at < end)

    acts: list[Act] = []
    for board in records.boards:
        for r in board.records:
            if isinstance(r, boardlog.Declared) and inside(r.at):
                who = r.declared_by_id[0] if r.declared_by_id else board.session_id
                if who == recipient:
                    acts.append(Act(r.at, who, r.KIND, r.task_id))
            elif isinstance(r, boardlog.Claimed) and inside(r.at):
                if r.by_id and r.by_id[0] == recipient:
                    acts.append(Act(r.at, recipient, r.KIND, r.task_id))
    for sc in records.commands:
        for c in sc.commands:
            if c.asker[0] == recipient and inside(c.asked_at):
                acts.append(Act(c.asked_at, recipient, "command-asked", c.id))
    for m in by_id.values():
        if m.sender == recipient and inside(m.at):
            acts.append(Act(m.at, recipient, "message-sent", m.id))
    return BuiltOn(
        relay_id, correction_id, recipient, start, end, tuple(sorted(acts, key=lambda a: a.at))
    )


# -- M5: rulings reversed within 24 h --------------------------------------------


def _m5(records: RunRecords, messages: Sequence[_Message]) -> M5Reversals:
    cov = _coverage("board log", (b.session_id for b in records.boards), records.sessions)
    raised: dict[str, tuple[str, str | None]] = {}
    answered: list[tuple[float, str]] = []
    for board in records.boards:
        for r in board.records:
            if isinstance(r, boardlog.Raised):
                raised.setdefault(r.decision_id, (board.session_id, r.link))
            elif isinstance(r, boardlog.Answered):
                answered.append((r.at, r.decision_id))
    answered.sort()
    pairs: list[RulingPair] = []
    for i, (at_a, a) in enumerate(answered):
        for at_b, b in answered[i + 1 :]:
            if at_b - at_a > _DAY_S:
                break
            sa, la = raised.get(a, (None, None))
            sb, lb = raised.get(b, (None, None))
            why = (
                "same link"
                if la is not None and la == lb
                else "same session" if sa is not None and sa == sb else None
            )
            if why is not None and a != b:
                pairs.append(RulingPair(a, b, why, (at_b - at_a) / 3600))
    reading = records.reading
    read_relays = frozenset() if reading is None or reading.relays is None else reading.relays
    rulings = {
        m.id: m
        for m in messages
        if (m.basis == "relayed" or m.id in read_relays) and _DECISION_ID.search(m.text)
    }
    relayed_pairs = tuple(
        RulingPair(m.supersedes, m.id, "relayed ruling superseded", (m.at - ruling.at) / 3600)
        for m in messages
        if m.supersedes is not None
        and (ruling := rulings.get(m.supersedes)) is not None
        and 0 < m.at - ruling.at <= _DAY_S
    )
    reversals_read: Figure[int] = NoInput("a reading table with a reversal column")
    not_candidate: tuple[tuple[str, str], ...] = ()
    if reading is not None and reading.reversals is not None and cov is not None:
        reversals_read = Measured(
            len(reading.reversals), f"reading table ({reading.source})", read=True
        )
        named = {(p.earlier, p.later) for p in (*pairs, *relayed_pairs)}
        not_candidate = tuple(sorted(reading.reversals - named))
    return M5Reversals(
        candidates=tuple(pairs),
        candidate_count=_no_input_or(
            cov,
            "the run's board logs",
            len(pairs),
            "board logs: decision-answered pairs within 24 h on one link or session",
        ),
        reversals_read=reversals_read,
        read_not_candidate=not_candidate,
        relayed_candidates=relayed_pairs,
        relayed=_from_field(
            _mail_suffix(records),
            "the run's board logs or link messages",
            "supersedes",
            sum(1 for m in messages if m.supersedes_stated),
            len(messages),
            len(relayed_pairs),
            "peer messages: a relayed message naming a dq- id, superseded within 24 h",
            "a relayed ruling's reversal is the reading table's reversal column",
        ),
    )


# -- M7: messages per resolved question ------------------------------------------


def _m7(records: RunRecords, messages: Sequence[_Message]) -> M7Questions:
    cov = _mail_suffix(records)
    reading = records.reading
    acks = None if reading is None else reading.acks
    questions = [m for m in messages if m.needs_answer and not m.withdrawn]
    rows: list[Question] = []
    for q in questions:
        replies = [
            m
            for m in messages
            if m.re == q.id and not m.withdrawn and m.link == q.link and m.sender != q.sender
        ]
        on_link = [m for m in messages if m.link == q.link]

        def resolved(
            by: _Message | None, q: _Message = q, on_link: list[_Message] = on_link
        ) -> Resolution | None:
            if by is None:
                return None
            n = sum(1 for m in on_link if q.at <= m.at <= by.at)
            return Resolution(by.id, by.at, by.at - q.at, n)

        rows.append(
            Question(
                message_id=q.id,
                link=q.link,
                asked_at=q.at,
                answered=resolved(next(iter(replies), None)),
                substantive=resolved(next((m for m in replies if not m.quiet), None)),
                substantive_read=(
                    None
                    if acks is None
                    else resolved(next((m for m in replies if m.id not in acks), None))
                ),
            )
        )
    what = "the run's board logs or link messages"
    src = "peer messages: needs_answer, re, quiet"

    def tally(pick: str, label: str, read: bool = False) -> tuple[Figure[int], Figure[Ratio]]:
        done = [getattr(r, pick) for r in rows if getattr(r, pick) is not None]
        n = len(done)
        msgs = sum(d.messages for d in done)
        s = f"{src}; {label}"
        if read and reading is not None:
            s = f"reading table ({reading.source}) over {s}"
        return (
            _no_input_or(cov, what, n, s, read),
            _no_input_or(
                cov, what, Ratio(msgs, n), s + "; messages on the link, both directions", read
            ),
        )

    answered, answered_msgs = tally("answered", "pptmstr's answered: any reply (an ack counts)")
    substantive, substantive_msgs = tally("substantive", "substantive: the first reply not quiet")
    sub_read: Figure[int] = NoInput("a reading table with an ack column")
    sub_read_msgs: Figure[Ratio] = NoInput("a reading table with an ack column")
    disagreements: tuple[str, ...] = ()
    if acks is not None:
        sub_read, sub_read_msgs = tally(
            "substantive_read", "substantive: the first reply the reader did not mark an ack", True
        )
        qids = {q.id for q in questions}
        disagreements = tuple(m.id for m in messages if m.re in qids and m.quiet != (m.id in acks))
    return M7Questions(
        questions=_no_input_or(cov, what, len(questions), f"{src}: needs_answer, not withdrawn"),
        withdrawn=_no_input_or(
            cov,
            what,
            sum(1 for m in messages if m.needs_answer and m.withdrawn),
            f"{src}: needs_answer, withdrawn",
        ),
        answered=answered,
        answered_messages=answered_msgs,
        substantive=substantive,
        substantive_messages=substantive_msgs,
        substantive_read=sub_read,
        substantive_read_messages=sub_read_msgs,
        rows=tuple(rows),
        ack_disagreements=disagreements,
    )


# -- M8: quiet messages later re-asked -------------------------------------------


def _m8(records: RunRecords, messages: Sequence[_Message]) -> M8ReAsks:
    cov = _mail_suffix(records)
    quiet = [m for m in messages if m.quiet and not m.withdrawn]
    candidates = tuple(
        ReAsk(q.id, m.id, q.delivered_at is None or m.at < q.delivered_at)
        for q in quiet
        for m in messages
        if m.needs_answer
        and not m.withdrawn
        and m.link == q.link
        and m.at > q.at
        and m.sender != q.sender
    )
    reading = records.reading
    read: Figure[int] = NoInput("a reading table with a re-ask column")
    if reading is not None and reading.reasks is not None and cov is not None:
        read = Measured(len(reading.reasks), f"reading table ({reading.source})", read=True)
    what = "the run's board logs or link messages"
    return M8ReAsks(
        quiet=_no_input_or(cov, what, len(quiet), "peer messages: quiet, not withdrawn"),
        asked_while_unread=_no_input_or(
            cov,
            what,
            len({c.quiet_id for c in candidates if c.unread}),
            "peer messages: a question back before the quiet message's delivery"
            " (concerns-delivered)",
        ),
        candidates=candidates,
        reasks_read=read,
    )


# -- M9 and M10: compactions and resuming ----------------------------------------


def _m9(records: RunRecords, tz: tzinfo) -> M9Compactions:
    leads = {t.session_id for t in records.transcripts if t.agent is None}
    cov = _coverage("CLI transcript", leads, records.sessions)
    rows = tuple(
        Compaction(t.session_id, t.agent, e.at, _day(e.at, tz), e.trigger, e.duration_ms)
        for t in records.transcripts
        for e in t.entries
        if isinstance(e, CompactBoundary)
    )
    per: dict[str, list[int]] = {}
    for r in rows:
        per.setdefault(r.day, [0, 0])[0 if r.agent is None else 1] += 1
    what = "the run's CLI transcripts"
    src = "CLI transcripts: compact_boundary"
    subs = [t for t in records.transcripts if t.agent is not None]
    return M9Compactions(
        leads=_no_input_or(cov, what, sum(1 for r in rows if r.agent is None), src),
        subagents=(
            Measured(
                sum(1 for r in rows if r.agent is not None), f"{src} of {len(subs)} sub-agents"
            )
            if subs
            else NoInput(
                "sub-agent transcripts (whether the CLI writes them beside the"
                " session's is unchecked)"
            )
        ),
        per_day=_no_input_or(
            cov, what, tuple((d, c[0], c[1]) for d, c in sorted(per.items())), src
        ),
        rows=rows,
    )


def is_read_tool(name: str) -> bool:
    """Whether a tool use only reads, for the resume proxy (R6)."""
    if name in _READ_TOOLS:
        return True
    if name.startswith(_BUS_PREFIX):
        rest = name[len(_BUS_PREFIX) :]
        return rest.startswith("read_") or rest in _BUS_READS
    return False


def _m10(records: RunRecords) -> M10Resume:
    leads = {t.session_id for t in records.transcripts if t.agent is None}
    cov = _coverage("CLI transcript", leads, records.sessions)
    rows: list[Resume] = []
    for t in records.transcripts:
        entries = sorted(t.entries, key=lambda e: e.at)
        for i, e in enumerate(entries):
            if not isinstance(e, CompactBoundary):
                continue
            reads, resumed, first = 0, None, None
            for later in entries[i + 1 :]:
                if isinstance(later, CompactBoundary):
                    break
                if isinstance(later, ToolUse):
                    if is_read_tool(later.name):
                        reads += 1
                    else:
                        resumed, first = later.at, later.name
                        break
            rows.append(Resume(t.session_id, t.agent, e.at, resumed, reads, first))
    minutes = [m for m in (r.minutes for r in rows) if m is not None]
    what = "the run's CLI transcripts"
    median: Figure[float]
    if cov is None:
        median = NoInput(what)
    elif minutes:
        median = Measured(statistics.median(minutes), f"CLI transcripts: {RESUME_PROXY}{cov}")
    else:
        median = NoRecord(
            "no compaction in the transcripts given was followed by a non-read tool use"
        )
    return M10Resume(
        proxy=RESUME_PROXY,
        median_minutes=median,
        unresumed=_no_input_or(
            cov,
            what,
            sum(1 for r in rows if r.resumed_at is None),
            "CLI transcripts: compact_boundary with no non-read tool use before the next"
            " or the end",
        ),
        rows=tuple(rows),
        restarts=NoRecord(
            "a session's restarts: session.json keeps only the latest launch, and whether "
            "the CLI transcript marks a resume is unchecked (O3)"
        ),
    )


# -- what could not be placed (R8) -----------------------------------------------


def _unplaced(records: RunRecords) -> tuple[tuple[str, int], ...]:
    out: list[tuple[str, int]] = []
    for b in records.boards:
        n = sum(1 for r in b.records if isinstance(r, codec.Unrecognised))
        if n:
            out.append((f"board log {b.session_id}: unrecognised", n))
    for link in records.links:
        n = sum(1 for r in link.records if isinstance(r, codec.Unrecognised))
        if n:
            out.append((f"link {link.link_id} messages: unrecognised", n))
    for sc in records.commands:
        if sc.unreadable:
            out.append((f"command directory {sc.session_id}: unreadable", sc.unreadable))
    for t in records.transcripts:
        if t.malformed:
            who = t.session_id if t.agent is None else f"{t.session_id}/{t.agent}"
            out.append((f"CLI transcript {who}: malformed", t.malformed))
    return tuple(out)
