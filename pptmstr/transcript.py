"""
Append-only transcript buffer (I7).

Written by the asyncio thread as tokens stream in, read by the UI thread while it
builds a frame. Append-only is the whole trick: the immutable-record copy-on-write
that works everywhere else in the store degrades to O(n^2) on a token stream,
because every delta would rebuild the entire text.

Readers take ``(transcript, length)`` at snapshot time and only ever look below
that length, so a frame renders a consistent prefix even while the writer keeps
appending past it.

**Deviation from the design's "lock-free":** reads take a short lock rather than
relying on GIL atomicity of ``bytearray`` slicing. The cost is bounded -- the lock
is held for a copy of the *visible window*, a few KB, not the whole transcript --
and it does not bet on an implementation detail that free-threaded builds are
actively removing. The property that mattered (append-only, so no O(n^2) rebuild)
is unaffected.

**Tool calls and results are also held as entries** (``ToolEntry``), beside the
segments rather than in a sibling structure the session owns. The entry's spans are
byte offsets into this buffer, so it belongs to the buffer it indexes: it has the
buffer's lifetime (the node record carries the one object), the same writer, and
the same lock, so a reader can never see an entry whose line is not yet published
or a line whose entry is missing. A sibling would need a second handoff to the
store and a second agreement about which object each side holds -- the defect
``Translator.subagent_transcripts`` already exists to prevent once.

The line a pane draws for a call or a result is *derived* from the entry
(``tool_call_line``, ``tool_result_line``) rather than written beside it, so the two
cannot disagree, and it is the same line the driver has always written.

**An entry is verbatim; the line is drawable.** ``ToolEntry.input`` and
``ToolResult.output`` hold the text as the SDK delivered it, lone surrogates and
NULs included (STYLE.md section 3). Two reasons, either sufficient: the line is
derived from the entry and must come out byte-identical to the line derived from
the message, which a drawable entry would not -- ``drawable.text`` lengthens a
string, so the 60- and 300-character cuts would land elsewhere; and an output
viewer that copies or saves what a tool returned must hand over what it returned,
not ``\\u0000``. So a renderer passes ``input`` values and ``output`` through
``drawable.text`` (or a helper built on it) at the point it draws, and caches the
result -- the entry is not re-escaped per frame. ``name`` and ``tool_use_id`` are
verbatim for the same reason and are drawn the same way; the segment's ``meta``
keeps its drawable copy of both, as before.
"""

from __future__ import annotations

import bisect
import enum
import threading
import types
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from . import drawable


class SegmentKind(enum.Enum):
    REASONING = "reasoning"
    OUTPUT = "output"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    ERROR = "error"
    SYSTEM = "system"
    # Emitted where the PreCompact hook fired. Marks the point at which the session
    # discarded reasoning, so the UI can show that later output came from an agent
    # that had already lost its history (§2.4).
    COMPACTION = "compaction"
    # A message of pptmstr's own sent to the session (``AgentSession.wake``):
    # that something it asked for has arrived. Its own kind and not a SYSTEM
    # line with a marker, because SYSTEM is the operator's prompt and whose
    # words a line is must follow from what wrote it, not from what it says --
    # an operator's prompt may begin with any marker. It begins a turn as a
    # prompt does (``PROMPT_KINDS``).
    NOTICE = "notice"


FOLD = "fold"

PROMPT_KINDS = frozenset({SegmentKind.SYSTEM, SegmentKind.NOTICE})
"""
The kinds whose append is a message sent to the session: the operator's prompt
and pptmstr's notice. Written between turns, each opens a turn. Written while one
is open, it joins that turn and opens none of its own (``Transcript._prompt_locked``).

Joining is where it starts, not always where it ends. On CLI 2.1.300 a prompt
handed mid-turn joins that turn only if a tool result follows it: handed during
the turn's last reply, it runs next as a turn of its own (measured 2026-11-30,
``scripts/verify_mid_turn_query.py --mode order`` and ``--mode last-reply``,
quoted in planning/2026-11-29-a-session-never-fails-silently.md, A4). The driver
settles which at the turn's result (``driver.Outbox``, rule D): one that runs as
its own is taken out of the ending turn (``Transcript.hold_prompt``) and opens
its turn at that turn's first message, its ``init`` (``Transcript.hand_prompt``),
as a prompt the driver held back does.
"""


class Receipt(enum.Enum):
    """
    What pptmstr saw become of one operator prompt (``AgentSession.send``),
    kept on its line (``Transcript.mark_prompt``). Only what pptmstr observes:
    whether the model read a prompt is not observable.

    A prompt handed while a turn of the session's was open is ``MID_TURN``
    until the stream shows where it went (rule D, ``driver.Outbox``; measured on
    CLI 2.1.300, quoted in planning/2026-11-29-a-session-never-fails-silently.md, A4).
    A tool result read after it makes it ``JOINED``: the CLI put it beside that
    result in the running turn, and the model may never act on it
    (planning/2026-11-29-a-session-never-fails-silently.md, A4). The turn ending is no evidence
    that it was read, so it is never marked ``ANSWERED``. The turn's result with
    no tool result between makes it ``HANDED``: it runs next as a turn of its
    own, as a prompt handed between turns does. Only a ``HANDED`` prompt is
    marked ``ANSWERED``, by the good result of that turn of its own.
    """

    QUEUED = "queued"
    HANDED = "handed"
    MID_TURN = "mid-turn"
    JOINED = "joined"
    ANSWERED = "answered"
    # Handed between turns, and the run ended before the turn it opened did.
    UNANSWERED = "unanswered"
    # Handed during a running turn, and the run ended before it was known
    # taken in: inside that turn, or after a turn it joined that never took it.
    UNCONFIRMED = "unconfirmed"
    # Never reached the CLI: still held at run end, or its hand-over raised.
    NOT_SENT = "not sent"

    @property
    def undelivered(self) -> bool:
        """Whether a prompt with this receipt is given back to the operator."""
        return self in _UNDELIVERED


_UNDELIVERED = frozenset({Receipt.UNANSWERED, Receipt.UNCONFIRMED, Receipt.NOT_SENT})


def receipt_line(status: Receipt, why: str = "") -> str:
    """
    The receipt as the operator reads it. It opens with one of four words:
    queued, handed, answered or not delivered. ``why`` is a ``NOT_SENT``'s
    reason.
    """
    match status:
        case Receipt.QUEUED:
            return "queued: held until pptmstr's own notice to the session has had its turn"
        case Receipt.HANDED:
            return "handed: the CLI took it, and it runs as a turn of its own"
        case Receipt.MID_TURN:
            return (
                "handed during a running turn: it joins that turn if a tool result "
                "follows, and otherwise runs after it as a turn of its own"
            )
        case Receipt.JOINED:
            return (
                "handed during a running turn: the CLI put it beside a tool result in "
                "that turn, and whether the model acted on it is not known"
            )
        case Receipt.ANSWERED:
            return "answered: the turn it opened has ended"
        case Receipt.UNANSWERED:
            return "not delivered: the session ended before it answered; back in the box"
        case Receipt.UNCONFIRMED:
            return (
                "not delivered: handed during a running turn, and the session ended "
                "inside it, so whether it was read is not known; back in the box"
            )
        case Receipt.NOT_SENT:
            return f"not delivered: not sent: {why or 'it never reached the CLI'}; back in the box"


@dataclass(frozen=True, slots=True)
class PromptReceipt:
    """One prompt's receipt: the end of its line (``append``'s answer) and the mark."""

    line: int
    status: Receipt
    why: str = ""


@dataclass(frozen=True, slots=True)
class GivenBack:
    """
    A prompt that was not delivered, as the operator typed it, for the compose
    box (``ui.compose.ComposeState.settle``). ``why`` is its receipt line;
    ``status`` and ``reason`` are the mark it was given, which a successor's
    transcript carries it under (``Transcript.carry_given_back``).
    """

    text: str
    why: str
    status: Receipt
    reason: str


@dataclass(frozen=True, slots=True)
class Segment:
    """A styled run of bytes. Offsets index into the transcript buffer."""

    kind: SegmentKind
    start: int
    end: int
    # Free-form: tool name, block index, message id -- whatever the writer needs to
    # key styling or a jump target off. A NOTICE with meta is never extended
    # (``Transcript._append_locked``): its ``FOLD`` entry is the line its bytes
    # are shown as, folded.
    meta: tuple[tuple[str, str], ...] = ()

    @property
    def length(self) -> int:
        return self.end - self.start


# Per result, in UTF-8 bytes. What a tool returned beyond this is dropped where the
# entry is made and the count kept, so a renderer can say how much it is not showing.
OUTPUT_CAP = 1 << 20


@dataclass(frozen=True, slots=True)
class ToolResult:
    """
    What a tool returned. Verbatim (module docstring), capped at ``OUTPUT_CAP``.

    ``output`` is the result's text when the SDK gave a string, and the ``repr`` of
    whatever else it gave (a list of content blocks, ``None``) -- the same text the
    result line has always been cut from.
    """

    output: str
    # UTF-8 bytes of the output that are not in ``output``. 0 when it is whole.
    dropped_bytes: int
    is_error: bool
    # The result line's byte span in the transcript buffer.
    start: int
    end: int

    @property
    def truncated(self) -> bool:
        return self.dropped_bytes > 0


@dataclass(frozen=True, slots=True)
class ToolEntry:
    """
    One tool call and, once it arrives, its result, joined by ``tool_use_id``.

    ``input`` is ``None`` when the result arrived in a transcript that never saw its
    call -- a resumed session, or a call written to another node's buffer -- and
    ``call`` is then ``None`` too. The result is still kept: the line was drawn, so
    what it was cut from is worth having.
    """

    tool_use_id: str
    name: str
    input: Mapping[str, Any] | None
    # The call line's byte span in the transcript buffer.
    call: tuple[int, int] | None
    result: ToolResult | None = None


def _compact_args(args: Mapping[str, Any], limit: int = 160) -> str:
    parts = []
    for key, value in args.items():
        text = value if isinstance(value, str) else repr(value)
        if len(text) > 60:
            text = text[:57] + "..."
        parts.append(f"{key}={text}")
    joined = ", ".join(parts)
    return joined if len(joined) <= limit else joined[: limit - 3] + "..."


def _compact_result(content: object, limit: int = 300) -> str:
    text = content if isinstance(content, str) else repr(content)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def tool_call_line(name: str, args: Mapping[str, Any]) -> str:
    """The line a TOOL_CALL segment holds for one call, before it is made drawable."""
    return f"\n{name}({_compact_args(args)})\n"


def tool_result_line(name: str, output: str) -> str:
    """The line a TOOL_RESULT or ERROR segment holds for one result."""
    return f"{name} -> {_compact_result(output)}\n"


def cap_output(content: object, cap: int = OUTPUT_CAP) -> tuple[str, int]:
    """
    ``content`` as text, cut to at most ``cap`` UTF-8 bytes on a character boundary.

    Returns the kept text and how many bytes were dropped. A lone surrogate counts
    as the three bytes ``surrogatepass`` gives it, so a result made of them is
    bounded too rather than failing to measure.
    """
    text = content if isinstance(content, str) else repr(content)
    # A str of n code points is at most 4n bytes, so most results need no encode.
    if len(text) * 4 <= cap:
        return text, 0
    data = text.encode("utf-8", "surrogatepass")
    if len(data) <= cap:
        return text, 0
    cut = cap
    # Back off continuation bytes so the cut lands at the start of a character.
    while cut > 0 and data[cut] & 0xC0 == 0x80:
        cut -= 1
    return data[:cut].decode("utf-8", "surrogatepass"), len(data) - cut


def _encoded(text: str) -> bytes:
    # A lone surrogate has no UTF-8, and a NUL ends the string at whichever text
    # call is handed it: both are written out before the bytes are made.
    return drawable.text(text).encode("utf-8")


class Transcript:
    """
    One agent's output stream.

    Single writer (the asyncio task feeding this node), many readers (the UI). The
    writer opens a segment, appends into it, and closes it; ``published_length``
    advances only after the bytes have landed, so a reader can never address a
    region that is not yet written.
    """

    __slots__ = (
        "_lock",
        "_buf",
        "_segments",
        "_published_len",
        "_open_kind",
        "_open_start",
        "_entries",
        "_latest",
        "_tool_spans",
        "_turn_starts",
        "_turn_ends",
        "_turn_owners",
        "_joined",
        "_prompt_ends",
        "_receipts",
        "_receipt_lines",
        "_given_back",
        "_given_back_count",
        "_given_taken",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._segments: list[Segment] = []
        self._published_len = 0
        self._open_kind: SegmentKind | None = None
        self._open_start = 0
        # Every entry, in the order its call (or orphan result) was written. An
        # entry is replaced in place when its result lands.
        self._entries: list[ToolEntry] = []
        # tool_use_id -> index in _entries of the latest entry under that id.
        self._latest: dict[str, int] = {}
        # (start offset, index in _entries) for every call and result line, in
        # buffer order -- appended monotonically, so a span query is a bisect.
        self._tool_spans: list[tuple[int, int]] = []
        # Every turn a prompt opened, as where it starts and where it ended (None
        # while it is open), in buffer order: ``turn_start`` is a bisect.
        self._turn_starts: list[int] = []
        self._turn_ends: list[int | None] = []
        # For each turn, the end of the prompt line it answers, or None for a turn
        # no prompt opened: what ``withdraw_prompt`` finds a prompt's turn by.
        self._turn_owners: list[int | None] = []
        # The ends of the prompt lines written while the open turn was open, which
        # joined it, oldest first: what takes its place if the prompt that
        # opened it is withdrawn (``withdraw_prompt``).
        self._joined: list[int] = []
        # The end of every SYSTEM line, the only lines a receipt may be kept on.
        self._prompt_ends: set[int] = set()
        # Line end -> its latest mark. Marks move (queued, then handed, then
        # answered), so this is the one part of the transcript that is not
        # append-only; the bytes it is about are.
        self._receipts: dict[int, PromptReceipt] = {}
        # The keys of ``_receipts``, sorted: a span query is a bisect.
        self._receipt_lines: list[int] = []
        # Every prompt given back, in the order it was, and how many of them
        # have been taken (``take_given_back``): by the compose box, or by the
        # transcript of a run that replaced this one's (``carry_given_back``).
        self._given_back: list[GivenBack] = []
        self._given_back_count = 0
        self._given_taken = 0

    # -- writer side (asyncio thread) -------------------------------------------

    def append(self, kind: SegmentKind, text: str, meta: tuple[tuple[str, str], ...] = ()) -> int:
        """
        Append text, extending the currently open segment when the kind matches,
        and answer where it ends: what names a prompt's line to ``withdraw_prompt``.

        Coalescing on kind is what keeps the segment list proportional to the number
        of *blocks* rather than to the number of streamed deltas -- a token stream
        would otherwise produce one segment per token and make every read a walk over
        thousands of entries.
        """
        data = _encoded(text)
        with self._lock:
            _, end = self._append_locked(kind, data, meta)
            if kind in PROMPT_KINDS:
                self._prompt_locked(end)
            if kind is SegmentKind.SYSTEM:
                self._prompt_ends.add(end)
        return end

    def mark_prompt(
        self, end: int, status: Receipt, why: str = "", *, give_back: str | None = None
    ) -> None:
        """
        Mark the operator's prompt whose line ends at ``end`` with ``status``,
        over any mark it had. ``give_back`` is the prompt's text as it was
        typed, given for an undelivered one that is to go back to the compose
        box. The line's bytes are the drawable copy and not the text.

        Raises ``ValueError`` for an ``end`` that is not a SYSTEM line's.
        """
        with self._lock:
            if end not in self._prompt_ends:
                raise ValueError(f"no prompt line ends at {end}")
            if end not in self._receipts:
                bisect.insort(self._receipt_lines, end)
            self._receipts[end] = PromptReceipt(end, status, why)
            if give_back is not None and status.undelivered:
                self._given_back.append(
                    GivenBack(give_back, receipt_line(status, why), status, why)
                )
                # Published last, as ``_published_len`` is.
                self._given_back_count = len(self._given_back)

    def _append_locked(
        self, kind: SegmentKind, data: bytes, meta: tuple[tuple[str, str], ...]
    ) -> tuple[int, int]:
        """``append`` under a lock the caller holds; returns the bytes' span."""
        start = len(self._buf)
        alone = kind is SegmentKind.NOTICE and bool(meta)
        if self._open_kind is kind and not alone:
            self._buf.extend(data)
            last = self._segments[-1]
            self._segments[-1] = Segment(kind, last.start, len(self._buf), last.meta)
        else:
            self._close_open_locked()
            self._open_kind = kind
            self._open_start = len(self._buf)
            self._buf.extend(data)
            self._segments.append(
                Segment(kind, self._open_start, len(self._buf), drawable.shown(meta))
            )
        if alone:
            # A notice that carries meta is one write and no more: a later notice
            # is another segment, not an extension of what the meta describes.
            self._close_open_locked()
        # Published last, after the bytes are in: a reader that sees this length
        # is guaranteed the bytes below it exist.
        self._published_len = len(self._buf)
        return start, len(self._buf)

    def append_tool_call(self, tool_use_id: str, name: str, args: Mapping[str, Any]) -> None:
        """
        Record a tool call and append its line as a TOOL_CALL segment.

        The entry and the line land under one lock acquisition, so no reader sees
        either without the other. A second call under an id already held is a new
        entry: ``tool_entry`` and a later result answer to the newer one, and the
        earlier line still finds the earlier call through ``tool_entries``.
        """
        held = types.MappingProxyType(dict(args))
        data = _encoded(tool_call_line(name, held))
        meta = (("tool", name), ("tool_use_id", tool_use_id))
        with self._lock:
            span = self._append_locked(SegmentKind.TOOL_CALL, data, meta)
            index = len(self._entries)
            self._entries.append(ToolEntry(tool_use_id, name, held, span))
            self._latest[tool_use_id] = index
            self._tool_spans.append((span[0], index))

    def append_tool_result(
        self, tool_use_id: str, name: str, content: object, *, is_error: bool
    ) -> None:
        """
        Record a tool's result on its entry and append its line.

        ``name`` is the writer's, not looked up here, because the line has always
        named what the writer knew -- ``tool`` for an id it never saw called -- and
        a call held in this buffer is not the only source of that.
        """
        output, dropped = cap_output(content)
        data = _encoded(tool_result_line(name, output))
        kind = SegmentKind.ERROR if is_error else SegmentKind.TOOL_RESULT
        with self._lock:
            start, end = self._append_locked(kind, data, ())
            result = ToolResult(output, dropped, is_error, start, end)
            index = self._latest.get(tool_use_id)
            if index is None:
                index = len(self._entries)
                self._entries.append(ToolEntry(tool_use_id, name, None, None, result))
                self._latest[tool_use_id] = index
            else:
                self._entries[index] = replace(self._entries[index], result=result)
            self._tool_spans.append((start, index))

    def _prompt_locked(self, end: int) -> None:
        """
        A prompt ending at ``end`` was written: it opens a turn there, or, while a
        turn is open, joins it and opens none of its own (``PROMPT_KINDS``).
        """
        if self._last_turn_open_locked():
            self._joined.append(end)
        else:
            self._open_turn_locked(end, end)

    def _last_turn_open_locked(self) -> bool:
        return bool(self._turn_ends) and self._turn_ends[-1] is None

    def hold_prompt(self, end: int) -> None:
        """
        The prompt whose line ends at ``end`` is in no turn until it goes
        (``hand_prompt``): the driver holds it (``driver.Outbox``), or it was
        handed during the turn now ending and runs next as a turn of its own
        (rule D, ``PROMPT_KINDS``). Undo the turn its line opened, while that
        is open, or its place in the open one.
        """
        with self._lock:
            opened = bool(self._turn_owners) and self._turn_owners[-1] == end
            if end in self._joined:
                self._joined.remove(end)
            elif opened and self._last_turn_open_locked():
                self._turn_starts.pop()
                self._turn_ends.pop()
                self._turn_owners.pop()

    def hand_prompt(self, end: int) -> None:
        """
        The prompt whose line ends at ``end`` (``hold_prompt``) starts now: a
        held one is handed over, or one that runs as its own turn reached that
        turn's ``init``. It opens a turn here, where the session starts on it,
        and not where its line was written; or, while a turn is open, joins it.
        """
        with self._lock:
            if self._last_turn_open_locked():
                self._joined.append(end)
            else:
                self._open_turn_locked(len(self._buf), end)

    def _open_turn_locked(self, at: int, owner: int | None) -> None:
        self._turn_starts.append(at)
        self._turn_ends.append(None)
        self._turn_owners.append(owner)

    def withdraw_prompt(self, end: int) -> None:
        """
        The prompt whose line ends at ``end`` was never taken -- its send raised --
        so no result will answer it: undo the turn it opened or its place in the
        turn it joined. Its line stays where it was written.

        A turn it opened that prompts joined hands its place to the oldest of
        them, whose turn starts at that prompt's own line: the CLI took that one,
        and it is what the session is answering.
        """
        with self._lock:
            if end in self._joined:
                self._joined.remove(end)
                return
            if not self._turn_owners or self._turn_owners[-1] != end:
                return
            if self._turn_ends[-1] is not None:
                return
            self._turn_starts.pop()
            self._turn_ends.pop()
            self._turn_owners.pop()
            if self._joined:
                after = self._joined.pop(0)
                self._open_turn_locked(after, after)

    def end_turn(self) -> None:
        """
        The open turn ended here: what the driver calls when its result arrives.

        The prompts that joined it end with it and open nothing, but for those
        the driver took out first because they run next (``PROMPT_KINDS``).
        No prompt at all (a transcript nothing ever sent to) is a turn from the
        start of the buffer, and ends here as well. A turn already ended stays as
        it ended.
        """
        with self._lock:
            at = len(self._buf)
            if not self._turn_ends:
                self._open_turn_locked(0, None)
                self._turn_ends[-1] = at
            elif self._turn_ends[-1] is None:
                self._turn_ends[-1] = at
            self._joined.clear()

    def append_restart(self, text: str) -> None:
        """
        Mark where a restarted session's run begins in the transcript it was
        handed by the run it replaced (``app._carried_transcript``): end that
        run's turn here, with the prompts that joined it, and write ``text`` as a
        line of its own.

        The turn is ended because the process answering it is gone, and the
        successor's own opening (its notice, a prompt kind) has to open a turn
        of its own rather than join one nothing will end.

        Written as ``COMPACTION``, the kind already drawn as a discontinuity in
        the session (a warning-coloured line pptmstr wrote, not the agent),
        rather than a kind of its own every renderer would have to learn.
        """
        data = _encoded(text)
        with self._lock:
            if self._turn_ends and self._turn_ends[-1] is None:
                self._turn_ends[-1] = len(self._buf)
            self._joined.clear()
            self._close_open_locked()
            self._append_locked(SegmentKind.COMPACTION, data, ())
            self._close_open_locked()

    def close_segment(self) -> None:
        """Close the open segment so the next append starts a new one."""
        with self._lock:
            self._close_open_locked()

    def _close_open_locked(self) -> None:
        self._open_kind = None
        self._open_start = len(self._buf)

    # -- reader side (UI thread) -------------------------------------------------

    @property
    def published_length(self) -> int:
        """
        Bytes safe to read. O(1); this is the value a frame pins at snapshot time.
        """
        return self._published_len

    def read(self, start: int, end: int) -> str:
        """
        Decode the byte range [start, end).

        Clamped to the published length, so passing a stale end from an earlier frame
        is safe rather than an error. Decoding is error-tolerant because a range can
        land mid-codepoint: the visible window is chosen by byte offset, and a
        multi-byte character straddling the boundary must not take down the frame.
        """
        with self._lock:
            end = min(end, self._published_len)
            start = max(0, min(start, end))
            chunk = bytes(self._buf[start:end])
        return chunk.decode("utf-8", errors="replace")

    def segments(self, limit: int | None = None) -> tuple[Segment, ...]:
        """Segments clipped to ``limit`` bytes (defaults to the published length)."""
        with self._lock:
            cap = self._published_len if limit is None else min(limit, self._published_len)
            out = []
            for seg in self._segments:
                if seg.start >= cap:
                    break
                out.append(seg if seg.end <= cap else Segment(seg.kind, seg.start, cap, seg.meta))
        return tuple(out)

    def receipts(self, start: int = 0, end: int | None = None) -> tuple[PromptReceipt, ...]:
        """
        The receipts of the prompts whose lines end in ``(start, end]``, in
        buffer order: what a renderer calls with a SYSTEM run's byte span. A
        line ends after its newline, so its end is past its span's start.
        """
        with self._lock:
            lines = self._receipt_lines
            low = bisect.bisect_right(lines, start)
            high = len(lines) if end is None else bisect.bisect_right(lines, end)
            return tuple(self._receipts[line] for line in lines[low:high])

    @property
    def given_back_count(self) -> int:
        """
        How many prompts have been given back. O(1), and read with no lock as
        ``published_length`` is: what the UI thread checks every frame before
        it takes any (``given_back``).
        """
        return self._given_back_count

    def given_back(self, since: int) -> tuple[GivenBack, ...]:
        """The prompts given back after the first ``since`` of them, oldest first."""
        with self._lock:
            return tuple(self._given_back[since:])

    @property
    def given_taken(self) -> int:
        """
        How many given-back prompts have been taken (``take_given_back``).
        Read with no lock, beside ``given_back_count``, to skip a frame's take.
        """
        return self._given_taken

    def take_given_back(self) -> tuple[GivenBack, ...]:
        """
        The given-back prompts nothing has taken yet, oldest first, and now
        taken: each is answered once, whichever of two threads asks first.

        Two takers race for them, which is why the count is kept here and not
        by either. The compose box takes them each frame
        (``ComposeState.settle``), and a run that replaces this one's under
        the same node takes them onto its own transcript before it is announced
        (``carry_given_back``), because the announce takes this transcript off
        the card before any frame need have read it.
        """
        with self._lock:
            taken = tuple(self._given_back[self._given_taken :])
            self._given_taken = len(self._given_back)
            return taken

    def carry_given_back(self, earlier: Transcript) -> None:
        """
        Take what ``earlier`` gave back and nothing took, onto this transcript:
        each prompt's line, as the driver writes one (``AgentSession.send``),
        under the mark it was given, and given back again from here. The
        transcript of a resume that replaced a live run is this, and
        ``earlier`` is that run's, which leaves the card at the announce.

        The lines open no turn and join none: they are a record of the run
        before, not prompts to this one. Nothing for a transcript carried
        whole (a restart's): it is ``earlier``.
        """
        if earlier is self:
            return
        carried = earlier.take_given_back()
        if not carried:
            return
        with self._lock:
            for each in carried:
                _, end = self._append_locked(SegmentKind.SYSTEM, _encoded(f"\n> {each.text}\n"), ())
                self._prompt_ends.add(end)
                bisect.insort(self._receipt_lines, end)
                self._receipts[end] = PromptReceipt(end, each.status, each.reason)
                self._given_back.append(each)
            self._given_back_count = len(self._given_back)

    def tool_entry(self, tool_use_id: str) -> ToolEntry | None:
        """The entry for one call, with its result if that has arrived."""
        with self._lock:
            index = self._latest.get(tool_use_id)
            return None if index is None else self._entries[index]

    def tool_entries(self, start: int, end: int) -> tuple[ToolEntry, ...]:
        """
        Entries with a call or result line starting in the byte range [start, end).

        What a renderer calls with a TOOL_CALL, TOOL_RESULT or ERROR segment's
        ``start`` and ``end``: one segment can hold several calls, since adjacent
        lines of a kind coalesce. Each entry appears once, in buffer order, even
        when both its lines fall in the range. Clamped to the published length.
        O(log n + k).
        """
        with self._lock:
            end = min(end, self._published_len)
            i = bisect.bisect_left(self._tool_spans, (start, -1))
            seen: dict[int, ToolEntry] = {}
            while i < len(self._tool_spans) and self._tool_spans[i][0] < end:
                index = self._tool_spans[i][1]
                if index not in seen:
                    seen[index] = self._entries[index]
                i += 1
        return tuple(seen.values())

    def _turn_locked(self, cap: int) -> int:
        """The index of the last turn that had started at ``cap``, or -1."""
        return bisect.bisect_right(self._turn_starts, cap) - 1

    def turn(self, limit: int | None = None) -> tuple[int, bool]:
        """
        ``turn_start`` and ``turn_open`` read under one lock: what a reader that
        needs both takes, since ``end_turn`` and ``hand_prompt`` can end or open
        a turn between two reads without moving the published length.
        """
        with self._lock:
            cap = self._published_len if limit is None else limit
            return self._turn_start_locked(cap), self._turn_open_locked(cap)

    def _turn_start_locked(self, cap: int) -> int:
        index = self._turn_locked(cap)
        return self._turn_starts[index] if index >= 0 else 0

    def _turn_open_locked(self, cap: int) -> bool:
        index = self._turn_locked(cap)
        if index < 0:
            return True
        end = self._turn_ends[index]
        return end is None or end > cap

    def turn_start(self, limit: int | None = None) -> int:
        """
        Where the turn going on at ``limit`` (the published length by default)
        began: the end of the prompt that opened it, or where a held prompt was
        handed (``hand_prompt``). 0 where no prompt had opened one.

        A turn ended or opened at ``limit`` is read as having been: ``end_turn``
        writes no bytes, so a length is all a frame can pin, and the boundary at
        it is the latest one there.
        """
        with self._lock:
            return self._turn_start_locked(self._published_len if limit is None else limit)

    def turn_open(self, limit: int | None = None) -> bool:
        """
        Whether the turn going on at ``limit`` had not ended there. A transcript no
        turn was recorded in is one open turn: a sub-agent's, whose whole life is
        one, or a session that has not been sent anything.
        """
        with self._lock:
            return self._turn_open_locked(self._published_len if limit is None else limit)

    def turn_opened_by(self) -> SegmentKind | None:
        """
        The kind of the prompt line that opened the turn still open now:
        ``NOTICE`` for a notice of pptmstr's, ``SYSTEM`` for the operator's.
        None when no turn is open, or the open one no prompt opened.

        Read from ``_turn_owners``, the line each turn answers, so it stays
        true for whatever turn model decides where a turn opens and who owns
        it. What the compose box says of a message sent now rests on it
        (``ui.compose.draw_conversation``).
        """
        with self._lock:
            if not self._last_turn_open_locked():
                return None
            owner = self._turn_owners[-1]
            if owner is None:
                return None
            # The segment holding the line's last byte: a line can share a
            # segment with the one before it of the same kind (``append``).
            at = bisect.bisect_right(self._segments, owner - 1, key=lambda s: s.start) - 1
            return self._segments[at].kind if at >= 0 else None

    def text(self, limit: int | None = None) -> str:
        """Whole transcript up to ``limit``. For tests and export, not per-frame use."""
        cap = self._published_len if limit is None else limit
        return self.read(0, cap)

    def turn_prose(self, *, ended: bool = False) -> str:
        """
        What the agent has *said* this turn, with the machinery left out.

        With ``ended``, the last turn that has ended instead: the reply as it
        was finished, which a turn still being written does not replace. Empty
        where no turn has ended.

        ``tail`` is a byte window over every kind, so a turn whose prose sits
        behind a large tool result renders the tool result instead -- under a
        heading promising the agent's own words. This returns ``OUTPUT`` only, and
        only from the current turn.

        **The turn is ``turn_start``'s.** A prompt kind (``PROMPT_KINDS``) is
        appended by ``AgentSession.send`` and ``AgentSession.wake`` and by nothing
        else, and every root turn goes through one of them -- the opening task
        included. But each writes its line at once, mid-turn too, so the last
        such segment is not where this turn began: a message sent while a turn
        runs opens its own where that one ends (``end_turn``). A sub-agent is
        spawned by a tool call rather than by ``send`` and so has no prompt at
        all; its whole life is one turn, which is what makes the start of the
        buffer the right fallback rather than an error.

        Unbounded, unlike ``tail``, and safe on the frame path for a different
        reason: the cost is one turn's prose, which does not grow with the length
        of the session. Callers bound it themselves so the bound can announce
        itself -- a surface whose premise is "this is what it said" must not
        quietly show less than that.
        """
        with self._lock:
            cap = self._published_len
            # Every turn has started by the published length.
            start = self._turn_starts[-1] if self._turn_starts else 0
            if ended:
                # A turn open at ``cap`` is not the one wanted; the one before it has ended.
                index = self._turn_locked(cap) - self._turn_open_locked(cap)
                if index < 0:
                    return ""
                end = self._turn_ends[index]
                start, cap = self._turn_starts[index], cap if end is None else min(cap, end)
            chunks: list[bytes] = []
            last = -2
            for index, segment in enumerate(self._segments):
                if (
                    segment.kind is not SegmentKind.OUTPUT
                    or segment.end <= start
                    or segment.start >= cap
                ):
                    continue
                # The driver appends each text block raw, so prose a tool call
                # separates need not end on a newline: a paragraph break keeps
                # the next block (a fence, a heading) from joining its sentence.
                if chunks and index != last + 1:
                    chunks.append(b"\n\n")
                chunks.append(bytes(self._buf[max(segment.start, start) : min(segment.end, cap)]))
                last = index
        # Decoded as one buffer rather than per segment: coalescing means a
        # multi-byte character cannot straddle two OUTPUT segments, but it can
        # straddle the published cap, and joining first keeps that the only place
        # the replacement char can appear.
        return b"".join(chunks).decode("utf-8", errors="replace")

    def tail(self, nbytes: int) -> str:
        """
        The last ``nbytes`` of published output.

        Safe on the frame path in a way ``text()`` is not: the cost is the size of
        the window asked for, not the size of the transcript, so a pane showing the
        end of a long-running session's output does not get more expensive as that
        session talks. Decoding tolerates a split codepoint at the start, since the
        cut is by byte offset.
        """
        end = self._published_len
        return self.read(max(0, end - nbytes), end)
