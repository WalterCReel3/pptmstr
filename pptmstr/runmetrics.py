"""
What a coordinated run measures: the decoded records of one run in, M1-M16 out
(``planning/2026-11-20-what-a-coordinated-run-measures.md``, and M11-M16 from
``planning/2026-11-30-decisions-reach-the-operator.md``, B.2). Pure: no disk, no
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

# What ``bus.raise_decision`` answers a refused raise with, first (M15). A
# refused raise leaves no board record, so this text in a transcript's tool
# result is the only place one is counted from. ``tests/test_runmetrics.py``
# pins it against the handler.
RAISE_REFUSED = "The decision was NOT raised."
# How much of a kept tool result's text is held (``ToolResult``).
RESULT_KEPT_CHARS = 400
_RAISE_TOOL = "raise_decision"
# The argument names a refusal's first word may be, in ``raise_decision``'s schema.
_RAISE_FIELDS = frozenset(
    {
        "body",
        "situation",
        "question",
        "if_unanswered",
        "evidence",
        "recommendation",
        "blocks",
        "standing",
        "reversible",
        "options",
        "sources",
        "undo",
        "channel",
    }
)
_REFUSAL_FIELD = re.compile(r"(?:an entry of )?([a-z_]+)(?:\[\d+\])?(?:\.[a-z_]+)?\b")
# Refusals told apart by their words before their first field name: (words, reason).
_REFUSAL_PHRASES = (
    ("cannot be undone cannot be ratified", "standing taken, irreversible (R5)"),
    ("already in front", "sources: an open decision (R8)"),
    ("nothing you can read", "sources: unknown id (R3)"),
    ("Its sources were not checked", "sources: not checked"),
)

_HOUR_S = 3_600.0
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


@dataclass(frozen=True, slots=True)
class Rate:
    """A count over a span of hours; no rate when the span is empty."""

    count: int
    hours: float

    @property
    def per_hour(self) -> float | None:
        return None if self.hours <= 0 else self.count / self.hours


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
    # The block's ``id``, which a ``tool_result`` names as its ``tool_use_id``.
    tool_use_id: str | None = None


@dataclass(frozen=True, slots=True)
class ToolResult:
    """
    One ``tool_result`` block of a CLI transcript ``user`` entry, kept only when
    it is a refused raise (its text starts with ``RAISE_REFUSED``) or an error:
    the two M15 counts. Every other result is dropped at decoding, and ``text``
    is cut to ``RESULT_KEPT_CHARS``, so a transcript's tool output is never held
    whole.
    """

    at: float
    uuid: str
    tool_use_id: str | None
    text: str
    is_error: bool = False


Entry = UserText | CompactBoundary | ToolUse | ToolResult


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
    # Decision ids the reader says did not stand alone (M14).
    not_standalone: frozenset[str] | None = None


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
        if isinstance(content, list):
            return _tool_results(at, uuid, content)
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
            uses.append(
                ToolUse(at=at, uuid=uuid, name=name, tool_use_id=_str_or_none(block.get("id")))
            )
    return tuple(uses)


def _tool_results(at: float, uuid: str, content: list[Any]) -> tuple[Entry, ...]:
    """The ``tool_result`` blocks M15 counts; see ``ToolResult``."""
    kept: list[Entry] = []
    for block in content:
        if not isinstance(block, Mapping) or block.get("type") != "tool_result":
            continue
        body = block.get("content")
        if isinstance(body, str):
            text = body
        elif isinstance(body, list):
            text = "\n".join(
                str(part.get("text") or "")
                for part in body
                if isinstance(part, Mapping) and part.get("type") == "text"
            )
        else:
            text = ""
        is_error = block.get("is_error") is True
        if is_error or text.startswith(RAISE_REFUSED):
            kept.append(
                ToolResult(
                    at=at,
                    uuid=uuid,
                    tool_use_id=_str_or_none(block.get("tool_use_id")),
                    text=text[:RESULT_KEPT_CHARS],
                    is_error=is_error,
                )
            )
    return tuple(kept)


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


_NO_APPROVALS = (
    "a tool approval leaves no record (O1); R9's approval journal (appr-log) is "
    "not approved for building, so approvals are not counted or guessed"
)


@dataclass(frozen=True, slots=True)
class SessionRequests:
    """One session's requests to the operator; None for a record not given for it."""

    session_id: str
    decisions: int | None
    commands: int | None


@dataclass(frozen=True, slots=True)
class M11Requests:
    decisions: Figure[int]
    commands: Figure[int]
    approvals: NoRecord
    decisions_per_hour: Figure[Rate]
    commands_per_hour: Figure[Rate]
    approvals_per_hour: NoRecord
    per_session: Figure[tuple[SessionRequests, ...]]
    # Decisions and commands over M2's presences.
    per_presence: Figure[Ratio]


@dataclass(frozen=True, slots=True)
class Span:
    """One presence: its first act to its last (M2, R4)."""

    start: float
    end: float


@dataclass(frozen=True, slots=True)
class Wait:
    """One request's wait for the operator, split by whether they were present."""

    kind: str
    ref: str
    session_id: str
    raised_at: float
    closed_at: float | None
    # What closed it, in the record's words, or "open at the window's end".
    how: str
    waited_s: float
    # None when no operator act was given, so nothing says when they were present.
    present_s: float | None
    away_s: float | None
    # Still open at the window's end: counted to the end and marked, never dropped.
    censored: bool


@dataclass(frozen=True, slots=True)
class M12Waits:
    decisions: Figure[int]
    decision_median_min: Figure[float]
    decision_present_h: Figure[float]
    decision_away_h: Figure[float]
    decisions_censored: Figure[int]
    commands: Figure[int]
    command_median_min: Figure[float]
    command_present_h: Figure[float]
    command_away_h: Figure[float]
    commands_censored: Figure[int]
    approvals: NoRecord
    presences: tuple[Span, ...]
    rows: tuple[Wait, ...]


@dataclass(frozen=True, slots=True)
class Arrival:
    """What was open when a presence began."""

    at: float
    decisions_open: int
    commands_open: int


@dataclass(frozen=True, slots=True)
class M13Queue:
    arrivals: Figure[int]
    # The most open at any arrival, decisions and commands together.
    deepest: Figure[int]
    # The most open at once at any moment, and the first moment it was.
    peak_open: Figure[int]
    peak_at: float | None
    approvals: NoRecord
    rows: tuple[Arrival, ...]


@dataclass(frozen=True, slots=True)
class PromptNaming:
    """An operator prompt, while a decision was open, naming it or its asker's session."""

    decision_id: str
    session_id: str
    uuid: str
    at: float
    names: str


@dataclass(frozen=True, slots=True)
class M14NotStandalone:
    # (a) an answer with a question mark in it.
    answered_with_question: Figure[int]
    question_ids: tuple[str, ...]
    # (b) a decision in one of M5's pairs.
    reversal_candidates: Figure[int]
    reversal_ids: tuple[str, ...]
    # (c) dismissed.
    dismissed: Figure[int]
    dismissed_ids: tuple[str, ...]
    # (d) prompts naming an open decision or its asker's session.
    prompts_naming: Figure[int]
    prompt_rows: tuple[PromptNaming, ...]
    # Decisions any of (a)-(d) marks.
    flagged: tuple[str, ...]
    read: Figure[int]
    # Decisions where ``flagged`` and the reader disagree.
    disagreements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Refusal:
    """A ``raise_decision`` result in a transcript that says it was not raised."""

    session_id: str
    agent: str | None
    at: float
    uuid: str
    reason: str
    text: str


@dataclass(frozen=True, slots=True)
class M15LayerCost:
    refused: Figure[int]
    by_reason: tuple[tuple[str, int], ...]
    refusals: tuple[Refusal, ...]
    # ``raise_decision`` results marked as errors that the handler did not
    # write: the server's schema check, an operator's denial. Reason "error".
    errored: Figure[int]
    errors: tuple[Refusal, ...]
    # Decisions filed with ``sources: []`` whose asker was handed a peer message
    # in the hour before: (decision, message) pairs.
    empty_sources_after_peer: Figure[int]
    empty_sources_rows: tuple[tuple[str, str], ...]
    # Decisions blocking nothing whose every source is a peer message (R8's trace).
    peer_only: Figure[int]
    peer_only_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Ahead:
    """A task that named a decision while it was open."""

    decision_id: str
    task_id: str
    named_at: float
    # The record kind that named it.
    by: str
    closed_at: float | None
    # Task record kinds that changed it after the decision closed.
    after: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class M16BuiltAhead:
    candidates: Figure[int]
    changed_after: Figure[int]
    rows: tuple[Ahead, ...]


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
    m11: M11Requests
    m12: M12Waits
    m13: M13Queue
    m14: M14NotStandalone
    m15: M15LayerCost
    m16: M16BuiltAhead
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
    m2 = _m2(records, acts, gap_s)
    m5 = _m5(records, messages)
    asks = _requests(records, window)
    spans = _presences(acts, gap_s)
    return Metrics(
        window=window,
        m1=_m1(records.prs, window, tz),
        m2=m2,
        m3=_m3(records),
        m4=_m4(records, messages),
        m5=m5,
        m6=_m6(records.prs),
        m7=_m7(records, messages),
        m8=_m8(records, messages),
        m9=_m9(records, tz),
        m10=_m10(records),
        m11=_m11(records, asks, window, m2.presences),
        m12=_m12(asks, spans, m2.acts),
        m13=_m13(asks, spans),
        m14=_m14(records, asks, m5),
        m15=_m15(records, messages, asks),
        m16=_m16(records, asks),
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


# -- M11-M16: requests to the operator, and what they cost ------------------------
#
# planning/2026-11-30-decisions-reach-the-operator.md, B.2. A request is a decision
# raised (``decision-raised``, closed by its answer, dismissal or withdrawal) or a
# command asked (``request.json``, closed by its run or by an end with no run). A
# command run under a grant asked nobody and is not one. A tool approval is one,
# and has no record (O1, R9).


@dataclass(frozen=True, slots=True)
class _Ask:
    kind: str
    ref: str
    session_id: str
    at: float
    closed_at: float | None
    how: str


@dataclass(frozen=True, slots=True)
class _Asks:
    decisions: tuple[_Ask, ...]
    commands: tuple[_Ask, ...]
    # Every decision-raised record, by id, with the session whose log filed it.
    raised: Mapping[str, tuple[str, boardlog.Raised]]
    granted: int
    board_cov: str | None
    command_cov: str | None
    window: Window

    @property
    def end(self) -> float:
        return self.window.end


_DECISION_SRC = "board logs: decision-raised, closed by decision-answered, -dismissed or -withdrawn"
_COMMAND_SRC = "command directories: request.json asked_at, closed by run.json or end.json"
_OPEN_AT_END = "open at the window's end"


def _requests(records: RunRecords, window: Window) -> _Asks:
    raised: dict[str, tuple[str, boardlog.Raised]] = {}
    closed: dict[str, tuple[float, str]] = {}
    for board in records.boards:
        for r in board.records:
            match r:
                case boardlog.Raised():
                    raised.setdefault(r.decision_id, (board.session_id, r))
                case boardlog.Answered():
                    closed.setdefault(r.decision_id, (r.at, "answered"))
                case boardlog.Dismissed():
                    closed.setdefault(r.decision_id, (r.at, "dismissed"))
                case boardlog.Retracted():
                    closed.setdefault(r.decision_id, (r.at, "withdrawn"))
                case _:
                    pass
    decisions = tuple(
        sorted(
            (
                _Ask("decision", did, sid, r.at, *closed.get(did, (None, _OPEN_AT_END)))
                for did, (sid, r) in raised.items()
            ),
            key=lambda a: (a.at, a.ref),
        )
    )
    commands: list[_Ask] = []
    granted = 0
    for sc in records.commands:
        for c in sc.commands:
            if c.run is not None and isinstance(c.run.approval, Granted):
                granted += 1
                continue
            if c.run is not None:
                at, how = c.run.started_at, "run"
            elif c.end is not None:
                at, how = c.end.at, type(c.end.outcome).__name__.lower()
            else:
                at, how = None, _OPEN_AT_END
            commands.append(_Ask("command", c.id, sc.session_id, c.asked_at, at, how))
    return _Asks(
        decisions=decisions,
        commands=tuple(sorted(commands, key=lambda a: (a.at, a.ref))),
        raised=raised,
        granted=granted,
        board_cov=_coverage("board log", (b.session_id for b in records.boards), records.sessions),
        command_cov=_coverage(
            "command directory", (c.session_id for c in records.commands), records.sessions
        ),
        window=window,
    )


def _presences(acts: Sequence[Act], gap_s: float) -> tuple[Span, ...]:
    """M2's presences as spans: the acts grouped by G, each from its first act to its last."""
    spans: list[Span] = []
    for act in acts:
        if spans and act.at - spans[-1].end <= gap_s:
            spans[-1] = Span(spans[-1].start, act.at)
        else:
            spans.append(Span(act.at, act.at))
    return tuple(spans)


def _granted_note(asks: _Asks) -> str:
    return (
        f"; {asks.granted} run(s) under a grant not counted, the operator was not asked"
        if asks.granted
        else ""
    )


def _m11(records: RunRecords, asks: _Asks, window: Window, presences: Figure[int]) -> M11Requests:
    d_src = "board logs: decision-raised"
    c_src = "command directories: request.json" + _granted_note(asks)
    decisions = _no_input_or(asks.board_cov, "the run's board logs", len(asks.decisions), d_src)
    commands = _no_input_or(
        asks.command_cov, "the run's command directories", len(asks.commands), c_src
    )
    hours = (window.end - window.start) / _HOUR_S

    def per_hour(count: Figure[int]) -> Figure[Rate]:
        if not isinstance(count, Measured):
            return count
        if window.source.startswith("no record"):
            return NoRecord("the run's window: " + window.source)
        return Measured(
            Rate(count.value, hours), f"{count.source}; over the window ({window.source})"
        )

    boards = {b.session_id for b in records.boards}
    dirs = {c.session_id for c in records.commands}
    rows = tuple(
        SessionRequests(
            s,
            sum(1 for a in asks.decisions if a.session_id == s) if s in boards else None,
            sum(1 for a in asks.commands if a.session_id == s) if s in dirs else None,
        )
        for s in records.sessions
    )
    per_session: Figure[tuple[SessionRequests, ...]]
    if asks.board_cov is None and asks.command_cov is None:
        per_session = NoInput("the run's board logs and command directories")
    else:
        per_session = Measured(
            rows, f"{d_src}; {c_src}; None where the session's record was not given"
        )
    counted = [f for f in (decisions, commands) if isinstance(f, Measured)]
    per_presence: Figure[Ratio]
    if not counted:
        per_presence = NoInput("the run's board logs and command directories")
    elif not isinstance(presences, Measured):
        per_presence = presences
    else:
        per_presence = Measured(
            Ratio(sum(f.value for f in counted), presences.value),
            "; ".join(f.source for f in counted) + f"; over M2's presences ({presences.source})",
        )
    return M11Requests(
        decisions=decisions,
        commands=commands,
        approvals=NoRecord(_NO_APPROVALS),
        decisions_per_hour=per_hour(decisions),
        commands_per_hour=per_hour(commands),
        approvals_per_hour=NoRecord(_NO_APPROVALS),
        per_session=per_session,
        per_presence=per_presence,
    )


def _overlap(start: float, end: float, spans: Sequence[Span]) -> float:
    return sum(max(0.0, min(end, s.end) - max(start, s.start)) for s in spans)


def _waits(asks: Sequence[_Ask], end: float, spans: Sequence[Span] | None) -> tuple[Wait, ...]:
    rows: list[Wait] = []
    for a in asks:
        stop = a.closed_at if a.closed_at is not None else max(a.at, end)
        waited = max(0.0, stop - a.at)
        present = None if spans is None else _overlap(a.at, stop, spans)
        rows.append(
            Wait(
                kind=a.kind,
                ref=a.ref,
                session_id=a.session_id,
                raised_at=a.at,
                closed_at=a.closed_at,
                how=a.how,
                waited_s=waited,
                present_s=present,
                away_s=None if present is None else waited - present,
                censored=a.closed_at is None,
            )
        )
    return tuple(rows)


def _m12(asks: _Asks, spans: tuple[Span, ...], acts: Figure[tuple[Act, ...]]) -> M12Waits:
    given = isinstance(acts, Measured)
    presence = (
        f"; present is inside a presence of M2's acts ({acts.source}), first act to last"
        if isinstance(acts, Measured)
        else ""
    )
    decision_rows = _waits(asks.decisions, asks.end, spans if given else None)
    command_rows = _waits(asks.commands, asks.end, spans if given else None)

    def figures_of(
        rows: tuple[Wait, ...], cov: str | None, what: str, src: str
    ) -> tuple[Figure[int], Figure[float], Figure[float], Figure[float], Figure[int]]:
        count = _no_input_or(cov, what, len(rows), src)
        if not isinstance(count, Measured):
            return count, count, count, count, count
        censored = sum(1 for r in rows if r.censored)
        note = f"; {censored} open at the window's end, counted to it" if censored else ""
        median: Figure[float] = (
            Measured(statistics.median(r.waited_s for r in rows) / 60, count.source + note)
            if rows
            else NoRecord(f"no request in {what} to wait")
        )
        split: tuple[Figure[float], Figure[float]]
        if not given:
            gone = NoInput("operator acts (M2): transcripts, board logs or command directories")
            split = (gone, gone)
        else:
            split = (
                Measured(sum(r.present_s or 0.0 for r in rows) / _HOUR_S, count.source + presence),
                Measured(sum(r.away_s or 0.0 for r in rows) / _HOUR_S, count.source + presence),
            )
        return count, median, *split, Measured(censored, count.source + "; open at the end")

    d = figures_of(decision_rows, asks.board_cov, "the run's board logs", _DECISION_SRC)
    c = figures_of(
        command_rows,
        asks.command_cov,
        "the run's command directories",
        _COMMAND_SRC + _granted_note(asks),
    )
    return M12Waits(
        *d,
        *c,
        approvals=NoRecord(_NO_APPROVALS),
        presences=spans if given else (),
        rows=decision_rows + command_rows,
    )


def _open_at(asks: Sequence[_Ask], at: float) -> int:
    """Requests raised before ``at`` and not closed before it."""
    return sum(1 for a in asks if a.at < at and (a.closed_at is None or a.closed_at >= at))


def _m13(asks: _Asks, spans: tuple[Span, ...]) -> M13Queue:
    rows = tuple(
        Arrival(s.start, _open_at(asks.decisions, s.start), _open_at(asks.commands, s.start))
        for s in spans
    )
    given = [
        name
        for name, cov in (("decisions", asks.board_cov), ("commands", asks.command_cov))
        if cov is not None
    ]
    what = "the run's board logs or command directories"
    if not given:
        none = NoInput(what)
        return M13Queue(none, none, none, None, NoRecord(_NO_APPROVALS), ())
    src = f"M12's intervals ({', '.join(given)})" + _granted_note(asks)
    arrivals: Figure[int] = (
        Measured(len(rows), f"{src}, at the first act of each presence (M2)")
        if spans
        else NoInput("operator acts (M2): transcripts, board logs or command directories")
    )
    deepest: Figure[int] = (
        Measured(max(r.decisions_open + r.commands_open for r in rows), arrivals.source)
        if isinstance(arrivals, Measured) and rows
        else arrivals
    )
    everything = (*asks.decisions, *asks.commands)
    peak, peak_at = 0, None
    # The count only rises at a raise, so the peak is at one.
    for a in sorted(everything, key=lambda a: a.at):
        n = sum(
            1 for b in everything if b.at <= a.at and (b.closed_at is None or b.closed_at > a.at)
        )
        if n > peak:
            peak, peak_at = n, a.at
    return M13Queue(
        arrivals=arrivals,
        deepest=deepest,
        peak_open=Measured(peak, f"{src}, at any moment"),
        peak_at=peak_at,
        approvals=NoRecord(_NO_APPROVALS),
        rows=rows,
    )


def _m14(records: RunRecords, asks: _Asks, m5: M5Reversals) -> M14NotStandalone:
    cov = asks.board_cov
    what = "the run's board logs"
    answers = {
        r.decision_id: r.answer
        for b in records.boards
        for r in b.records
        if isinstance(r, boardlog.Answered)
    }
    questions = tuple(sorted(d for d, text in answers.items() if "?" in text))
    dismissed = tuple(sorted(a.ref for a in asks.decisions if a.how == "dismissed"))
    reversal_ids = tuple(sorted({i for p in m5.candidates for i in (p.earlier, p.later)}))
    leads = [t for t in records.transcripts if t.agent is None]
    t_cov = _coverage("CLI transcript", (t.session_id for t in leads), records.sessions)
    prompt_rows: list[PromptNaming] = []
    for t in leads:
        for e in t.entries:
            if not isinstance(e, UserText) or _prompt_exclusion(e) is not None:
                continue
            for a in asks.decisions:
                if not (a.at <= e.at and (a.closed_at is None or e.at < a.closed_at)):
                    continue
                names = (
                    "id"
                    if a.ref in e.text
                    else "asker's session" if a.session_id in e.text else None
                )
                if names is not None:
                    prompt_rows.append(PromptNaming(a.ref, t.session_id, e.uuid, e.at, names))
    prompt_rows.sort(key=lambda p: (p.at, p.decision_id))
    named = {p.decision_id for p in prompt_rows}
    prompts: Figure[int]
    if t_cov is None:
        prompts = NoInput("the run's lead CLI transcripts")
    elif cov is None:
        prompts = NoInput(what)
    else:
        prompts = Measured(
            len(named),
            "CLI transcripts: operator prompts (M2's rule), while a decision-raised was open, "
            "naming its id or its asker's session id" + t_cov + cov,
        )
    flagged = tuple(sorted(set(questions) | set(dismissed) | set(reversal_ids) | named))
    reading = records.reading
    read: Figure[int] = NoInput("a reading table with a not_standalone column")
    disagreements: tuple[str, ...] = ()
    if reading is not None and reading.not_standalone is not None and cov is not None:
        read = Measured(len(reading.not_standalone), f"reading table ({reading.source})", read=True)
        disagreements = tuple(sorted(set(flagged) ^ reading.not_standalone))
    return M14NotStandalone(
        answered_with_question=_no_input_or(
            cov,
            what,
            len(questions),
            "board logs: decision-answered text with a '?' (a proxy: asking back, or "
            "wanting what the asker could not know; reading tells them apart)",
        ),
        question_ids=questions,
        reversal_candidates=_no_input_or(
            cov, what, len(reversal_ids), "board logs: decisions in one of M5's candidate pairs"
        ),
        reversal_ids=reversal_ids,
        dismissed=_no_input_or(cov, what, len(dismissed), "board logs: decision-dismissed"),
        dismissed_ids=dismissed,
        prompts_naming=prompts,
        prompt_rows=tuple(prompt_rows),
        flagged=flagged,
        read=read,
        disagreements=disagreements,
    )


def refusal_reason(text: str) -> str:
    """
    Why a refused raise was refused, from its words: the argument its first
    problem names, or one of the refusals that name none, or else "other".

    ``bus.raise_decision`` says every problem of a call in one refusal, one to a
    line, and the first is the one counted. So only the first line is read: the
    phrases are matched there too, or a second problem's words would classify a
    refusal whose first problem is another. No problem's line can be broken by
    what the asker wrote: a refusal repeats the asker's text only escaped (a
    source with whitespace in it as JSON, a standing or a reversible as a Python
    literal).
    """
    first = text.removeprefix(RAISE_REFUSED).strip().partition("\n")[0]
    for words, reason in _REFUSAL_PHRASES:
        if words in first:
            return reason
    found = _REFUSAL_FIELD.match(first)
    if found is not None and found.group(1) in _RAISE_FIELDS:
        return found.group(1)
    return "other"


def _m15(records: RunRecords, messages: Sequence[_Message], asks: _Asks) -> M15LayerCost:
    leads = [t for t in records.transcripts if t.agent is None]
    t_cov = _coverage("CLI transcript", (t.session_id for t in leads), records.sessions)
    refusals: list[Refusal] = []
    errors: list[Refusal] = []
    for t in records.transcripts:
        raises = {
            e.tool_use_id
            for e in t.entries
            if isinstance(e, ToolUse)
            and e.tool_use_id is not None
            and (e.name == _RAISE_TOOL or e.name.endswith("__" + _RAISE_TOOL))
        }
        for e in t.entries:
            if not isinstance(e, ToolResult):
                continue
            if e.text.startswith(RAISE_REFUSED):
                refusals.append(
                    Refusal(t.session_id, t.agent, e.at, e.uuid, refusal_reason(e.text), e.text)
                )
            elif e.is_error and e.tool_use_id in raises:
                errors.append(Refusal(t.session_id, t.agent, e.at, e.uuid, "error", e.text))
    reasons: dict[str, int] = {}
    for refusal in refusals:
        reasons[refusal.reason] = reasons.get(refusal.reason, 0) + 1
    what = (
        "the run's CLI transcripts: a refused raise leaves no board record, so it is "
        "counted from them or not at all"
    )
    subs = sum(1 for t in records.transcripts if t.agent is not None)
    t_src = f"CLI transcripts of the leads and {subs} sub-agent(s)"
    refused = _no_input_or(
        t_cov, what, len(refusals), f"{t_src}: tool results starting {RAISE_REFUSED!r}"
    )
    errored = _no_input_or(
        t_cov,
        what,
        len(errors),
        f"{t_src}: raise_decision results marked is_error, not the handler's refusal",
    )

    cov = asks.board_cov
    filed = list(asks.raised.values())
    stated = [(sid, r) for sid, r in filed if r.sources_stated]
    pairs: list[tuple[str, str]] = []
    for sid, r in stated:
        if r.sources:
            continue
        handed = [
            m
            for m in messages
            if m.recipient == sid
            and m.delivered_at is not None
            and r.at - _HOUR_S <= m.delivered_at <= r.at
        ]
        if handed:
            pairs.append((r.decision_id, max(handed, key=lambda m: m.delivered_at or 0.0).id))
    peer_ids = {m.id for m in messages}
    peer_only = tuple(
        sorted(
            r.decision_id
            for _, r in stated
            if not r.blocks and r.sources and all(s in peer_ids for s in r.sources)
        )
    )
    instead = "a decision filed before dq-fields says nothing of its sources"
    return M15LayerCost(
        refused=refused,
        by_reason=tuple(sorted(reasons.items())),
        refusals=tuple(refusals),
        errored=errored,
        errors=tuple(errors),
        empty_sources_after_peer=_from_field(
            cov,
            "the run's board logs",
            "sources",
            len(stated),
            len(filed),
            len(pairs),
            "board logs: decision-raised with sources [], its asker handed a peer message "
            "(concerns-delivered, link deliveries) in the hour before",
            instead,
        ),
        empty_sources_rows=tuple(sorted(pairs)),
        peer_only=_from_field(
            cov,
            "the run's board logs",
            "sources",
            len(stated),
            len(filed),
            len(peer_only),
            "board logs: decision-raised blocking nothing whose every source is a peer "
            "message of the run (R8's trace; which session is a coordinator is read)",
            instead,
        ),
        peer_only_ids=peer_only,
    )


_TASK_CHANGES = (boardlog.Amended, boardlog.WithdrawnByDeclarer, boardlog.Closed)


def _m16(records: RunRecords, asks: _Asks) -> M16BuiltAhead:
    texts: list[tuple[float, str, str, str]] = []
    changes: list[tuple[float, str, str]] = []
    for b in records.boards:
        for r in b.records:
            match r:
                case boardlog.Declared():
                    texts.append((r.at, r.task_id, r.KIND, f"{r.title}\n{r.detail}"))
                case boardlog.Amended():
                    texts.append((r.at, r.task_id, r.KIND, r.detail))
                case boardlog.Posted() if r.task_id is not None:
                    texts.append((r.at, r.task_id, r.KIND, f"{r.subject}\n{r.body}"))
                case _:
                    pass
            if isinstance(r, _TASK_CHANGES):
                changes.append((r.at, r.task_id, r.KIND))
    rows: list[Ahead] = []
    for a in asks.decisions:
        named: dict[str, tuple[float, str]] = {}
        for at, task_id, kind, text in sorted(texts):
            if a.at <= at and (a.closed_at is None or at < a.closed_at) and a.ref in text:
                named.setdefault(task_id, (at, kind))
        for task_id, (at, kind) in named.items():
            after = (
                ()
                if a.closed_at is None
                else tuple(k for t, tid, k in sorted(changes) if tid == task_id and t > a.closed_at)
            )
            rows.append(Ahead(a.ref, task_id, at, kind, a.closed_at, tuple(dict.fromkeys(after))))
    rows.sort(key=lambda r: (r.named_at, r.decision_id, r.task_id))
    src = (
        "board logs: task-declared, task-amended and task notes naming a decision id while "
        "it was open; candidates until Part C's labelling, whether the work rested on the "
        "answer is read, and a re-declaration under a new id is read"
    )
    cov = asks.board_cov
    return M16BuiltAhead(
        candidates=_no_input_or(cov, "the run's board logs", len(rows), src),
        changed_after=_no_input_or(
            cov,
            "the run's board logs",
            sum(1 for r in rows if r.after),
            src + "; then amended, withdrawn or closed after it closed",
        ),
        rows=tuple(rows),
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
