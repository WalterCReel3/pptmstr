"""
A tool call in the session log, drawn as a block from its ``ToolEntry``.

The operator picked the stacked block ("'Stacked' tool block looks great for
bash!") and signed off the per-tool proofs drawn in ``scripts/tool_block_probe.py``
("Those look really good"); planning/2026-10-15-tool-block-variants.md, "Per-tool
proofs", has each tool's design, what it reads and why it is cut where it is.
What is built here is those proofs:

- **One well per call**, on the theme's terminal ground (``Palette.terminal_bg``,
  never a fixed near-black), with an outline where the theme asks for one.
- **A caption line** in small proportional type: the tool's word in accent (Bash
  has none: it is the terminal), its details dim, and the state last -- dim for
  done and for no result, accent for running, danger for an error.
- **A head**, what the call asked, and **a body**, what came back (or what a write
  carries), two sections with a thin rule between them. Each tool shows its own:
  a ``$`` command and the last lines of the output for Bash, a numbered excerpt
  for Read, a diff for Edit, and so on.
- **An error** is a 3 px danger rule down the left edge (the operator: "Errors
  getting a red rule is fine and works well to my eyes").

**The state** is not read off ``result is None`` alone: a call whose turn was
interrupted has no result and never will (tool-entries' review, item 2), so the
caller says whether the call can still be running (``layout``'s ``live``).

**Nothing the entry holds is out of reach.** Where a block shows less than the
entry holds -- rows left out, a line cut at ``LINE_CUT``, an argument cut to one
line -- its affordance (``Layout.more``) opens **the viewer** in place: every
input field and every line of the output, a long line in ``LINE_CUT`` pieces,
in a scrolling well of its own drawn through a clipper, so a 1 MiB result is
never handed to one text call.

**A block does not scroll sideways; its lines are broken to it.** Every row and
the caption are broken at the block's right edge, a row at a space where it has
one, and a row's continuation hangs under it: a command or a line of output is
read whole in the pane however narrow. The viewer alone is not broken: its
clipper takes every row as one line tall, so it scrolls sideways within its own
well (``_viewer``).

**A block's rows are selectable in TYPESET.** The rows of the head and the body
that are all in the code face are set by the layout library where it will set
them (``draw``'s ``select``, ``typeset.views.rows`` with ``wrap``), each glyph of
a row that fits where ImGui put it and in the same ink, so a drag selects them
and the log's menu copies them, a broken row as one line. The caption, the
footer, a row with a tooltip or in prose, and the viewer stay ImGui's
(notes/2026-10-17-tool-blocks-and-selection.md), broken by ImGui (``_flow``).

**Verbatim in, drawable out.** ``ToolEntry.name``, ``.input`` and
``ToolResult.output`` are held as the SDK sent them (``transcript``'s
docstring), so every string taken from them is made drawable here, by ``_d``
or ``_chunks``, and nothing else is handed to ImGui
(``tests/test_verbatim_drawn.py``).

**A list of content blocks** -- an MCP tool's result, an Agent's report, a Read of
an image -- is held as its ``repr`` (tool-entries' decision), and the block reads
the text blocks back out of that ``repr`` where it can (``_blocks_text``). The
viewer shows their text, with real newlines, under a summary row for each block
that is not text. Where the list holds more than one block, anything but plain
text, or text the viewer changes or cannot show (a tab, a ``\\r``, a character
with no glyph), the block has one ``raw`` link beside ``collapse``
(``Layout.raw``) that switches the viewer's result to the ``repr`` as held, and
``pretty`` back. The collapsed card of an MCP tool or an Agent draws that text; a
Read's draws the ``repr``, whole where it fits ``LINE_CUT`` and cut there where it
does not, so a match in the text of a Read's blocks is in no line of that text the
card draws, and opens the viewer (``find``).

Pure (``layout``, ``viewer_rows``) and a thin draw (``draw``).
"""

from __future__ import annotations

import ast
import difflib
import enum
import functools
import itertools
import json
import re
import sys
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar
from urllib.parse import SplitResult, urlsplit

from imgui_bundle import imgui

from .. import drawable
from ..theme import Color, LinkInks, P, terminal_ink
from ..theme import link_inks as theme_link_inks
from ..transcript import ToolEntry, ToolResult

_T = TypeVar("_T")


class State(enum.Enum):
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    NO_RESULT = "no result"


# A span is (face, ink, text). Face: "mono" (the code face), "prose" (proportional,
# wrapped when alone on its row), "caption" (proportional, small), or "tip" (not
# drawn: it makes its row a link whose tooltip is the text). Ink: a name ``_ink``
# resolves against the theme in force.
Span = tuple[str, str, str]
Row = tuple[Span, ...]
Where = tuple[str | None, int]
"""
A line of what an entry holds, as the viewer holds it: line ``n`` of an input
key's value (split at ``\\n``), or with no key, line ``n`` of the output.
"""
FACES = ("mono", "prose", "caption", "tip")
INKS = ("text", "dim", "add", "del", "ctx", "accent", "link", "ok", "warn", "danger")

LINE_CUT = 400
"""
The longest line a collapsed block draws; the viewer draws a longer one in pieces
of this many characters. A collapsed block breaks its lines to its width, and a
line can be the whole 1 MiB (a minified file, an MCP ``repr``): cut here, a line
is a few broken lines of the block and not thousands.
"""

COMMAND_LINES = 3
ARG_ROWS = 6
ARG_WIDTH = 72
URL_REST = 56

SHOWN = {
    "Bash": 6,
    "Read": 6,
    "Edit": 8,
    "Write": 5,
    "Grep": 6,
    "Glob": 6,
    "WebFetch": 3,
    "WebSearch": 4,
    "Agent": 3,
    "TodoWrite": 8,
    "NotebookEdit": 6,
    "mcp": 4,
    "other": 4,
}
"""
How many body rows each tool shows before its affordance, as the proofs settle it:
the last ones for Bash, where the verdict of a build or a test run is, and the
first ones for every other tool.
"""

SHOW_ALL = "show all"
"""The affordance's label where nothing was left out but something was cut short."""

_EXIT = re.compile(r"Exit code (\d+)")
# A count is at most 15 digits, a bound chosen and not a limit: ``int`` fails only past
# 4,300 digits (the interpreter's digit limit) and the float division of a count of
# milliseconds only past about 308. Fifteen digits is what a float holds exactly, and
# more than any count a tool reports.
_FOUND = re.compile(r"Found (\d{1,15}) ")
_TOOL_USE_ERROR = re.compile(r"\A\s*<tool_use_error>([\s\S]*)</tool_use_error>\s*\Z")
_REDIRECT = re.compile(r"^Redirect URL \(from the server's Location header[^)]*\): (\S+)", re.M)
_USAGE = re.compile(
    r"<usage>subagent_tokens: (\d{1,15}) tool_uses: (\d{1,15}) duration_ms: (\d{1,15})</usage>"
)


@dataclass(frozen=True, slots=True)
class Layout:
    """
    What one block draws, every string drawable. ``more`` is the affordance's
    label, ``""`` where the block shows everything; it is drawn above the body
    when ``tail`` (the last rows are the ones kept) and under it otherwise.
    ``shown`` is the viewer's lines its head and body draw whole (``find``).
    ``raw`` is whether the viewer has a raw state (``has_raw``): a link beside
    ``collapse`` that shows the result as the entry holds it. ``apart`` is the
    output lines the body draws, as drawn, where the result is a list of content
    blocks that holds no text: the body draws its ``repr`` and the viewer has no
    output row, so no row of the viewer holds any of them. In the order drawn, and
    without the mark of a cut, which is the card's own.
    """

    tool: str
    state: State
    caption: tuple[Span, ...]
    head: tuple[Row, ...]
    body: tuple[Row, ...]
    more: str = ""
    tail: bool = False
    shown: frozenset[Where] = frozenset()
    raw: bool = False
    apart: tuple[str, ...] = ()


def state_of(entry: ToolEntry, live: bool) -> State:
    """
    What a block says of a call. A call with no result is running only while
    ``live`` -- its turn has not ended.
    """
    if entry.result is None:
        return State.RUNNING if live else State.NO_RESULT
    return State.ERROR if entry.result.is_error else State.DONE


NEST_LIMIT = 100
"""
The deepest a value's containers nest for a card to show it as text; a value nested
deeper is shown as its type in angle brackets (``_verbatim``, ``_as_text``), a
WebSearch ``Links:`` line nested deeper is read as no links, and a todo whose texts
nest deeper is not taken as said whole by one of them (``_one_text``), on every
interpreter. ``repr``, ``==`` and the ``json`` module take a level of the
interpreter's C recursion guard for each level of nesting -- ``repr`` two for a
set or frozenset, which it writes through a list -- and where that guard trips is
the interpreter's: 3.11 counts it against the recursion limit Python frames share
(1000 by default, less the frames a draw already has), 3.12 and 3.13 against a C
limit of their own (gh-91079: 1500 up to 3.12.2, and since gh-112215 10000 on a
Linux or macOS release build), and 3.14 against the thread's stack (gh-130396).
Left to the guard, the same value is text on one and its type on another. A
hundred levels, two hundred of the guard's at most, are under every one of those
with hundreds to spare.
"""

_NESTS = (list, tuple, dict, set, frozenset)
"""
The containers ``repr`` and ``json.dumps`` descend into.
"""


def _nests_past(value: object, limit: int = NEST_LIMIT) -> bool:
    """
    Whether ``value``'s containers nest more than ``limit`` deep, a dict's keys as
    well as its values. Walked a level at a time and not recursively, since a
    recursive walk would trip the guard it stands in front of, and given up on at
    the first level past ``limit``. A level holds each container once however many
    times the one above holds it, so the walk costs at most ``limit`` passes over
    the distinct containers; a value that holds itself nests past any limit. A
    container whose walk raises -- a subclass whose ``__iter__`` does -- is taken
    as nested past it, so what is drawn of it is its type and never the raise.
    """
    level = [value] if isinstance(value, _NESTS) else []
    try:
        for _ in range(limit):
            if not level:
                return False
            below = (
                item
                for held in level
                for item in (
                    itertools.chain(held, held.values()) if isinstance(held, dict) else held
                )
                if isinstance(item, _NESTS)
            )
            level = list({id(item): item for item in below}.values())
    except Exception:
        return True
    return bool(level)


def _verbatim(value: object) -> str:
    """
    A string as it is and anything else as its ``repr``, or its type in angle
    brackets where it nests past ``NEST_LIMIT`` or has none: a ``repr`` raises
    ``ValueError`` for an integer past the interpreter's digit limit.
    """
    if isinstance(value, str):
        return value
    if _nests_past(value):
        return f"<{type(value).__name__}>"
    try:
        return repr(value)
    except Exception:
        return f"<{type(value).__name__}>"


def _d(value: object) -> str:
    """A verbatim value as text a text call takes: ``drawable.text`` of it or its repr."""
    return drawable.text(_verbatim(value))


def _text_of(value: object) -> str:
    """
    An input value as it is shown: a string as it is, anything else as JSON, or
    its ``repr`` where JSON has no form for it. Raises ``ValueError`` for an integer
    past the interpreter's digit limit, which has neither.
    """
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)


def _as_text(value: object) -> str:
    """
    ``_text_of`` ``value``, and where it nests past ``NEST_LIMIT`` or has none, its
    type in angle brackets: what is drawn is never what raises.
    """
    if _nests_past(value):
        return f"<{type(value).__name__}>"
    try:
        return _text_of(value)
    except Exception:
        return f"<{type(value).__name__}>"


def _timeout(ms: object) -> str | None:
    """
    A timeout in milliseconds, said exactly: in minutes or seconds where it is a
    whole number of them, and in milliseconds otherwise, since ``1234.57 s`` is not
    what was asked for.
    """
    if not isinstance(ms, int | float) or isinstance(ms, bool):
        return None
    if isinstance(ms, float) and ms.is_integer():
        ms = int(ms)
    if isinstance(ms, int) and ms > 0 and ms % 60000 == 0:
        return f"timeout {ms // 60000} min"
    if isinstance(ms, int) and ms > 0 and ms % 1000 == 0:
        return f"timeout {ms // 1000} s"
    return f"timeout {ms!r} ms"


def _mcp_parts(name: str) -> tuple[str, str] | None:
    if not name.startswith("mcp__"):
        return None
    server, _, tool = name[5:].partition("__")
    return server, tool or server


def _unwrap_error(output: str) -> str:
    found = _TOOL_USE_ERROR.match(output)
    return found[1].strip() if found else output


_BLOCK_BYTES = 512
"""
What a parsed block is estimated to weigh beside its text: its dict, its keys and
the text's own object header. It is an estimate for a block of a few keys and not
a bound: a block that holds a long nested list or dict costs an object for each
item, many times what the ``repr`` it was read from takes (a list of 200,000 empty
dicts is a ``repr`` of 0.8 MB and, parsed, about 14 MB, where ``_weight`` says 1.6).
"""


def _weight(output: str, blocks: tuple[dict[Any, Any], ...] | None) -> int:
    """
    An estimate, in bytes, of what keeping ``output`` and its parse costs, and not
    a bound: twice the key (``sys.getsizeof``, which counts a character as 1, 2 or
    4 bytes by the widest in the string), standing for the key and the text read
    from it, and ``_BLOCK_BYTES`` for each block. The text read can be wider than
    the key: a ``repr`` writes a character with no glyph as ASCII escapes, and one
    such character in 500,000 of ASCII makes the parsed string four times the
    key's size, where the estimate is twice.
    """
    return 2 * sys.getsizeof(output) + _BLOCK_BYTES * len(blocks or ())


class _Parsed:
    """
    The parses of results kept by the output they are of, the least recently used
    dropped first once what they are estimated to weigh (``_weight``) is more than
    ``limit`` bytes. A result that alone is over the whole of it is answered and
    not kept.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.held = 0
        self._entries: OrderedDict[str, tuple[int, tuple[dict[Any, Any], ...] | None]] = (
            OrderedDict()
        )

    def get(self, output: str) -> tuple[tuple[dict[Any, Any], ...] | None] | None:
        """
        The parse of ``output`` in a one-tuple, since the parse may itself be
        ``None`` (it is not a list of blocks), or ``None`` where ``output`` is not
        kept. A kept one becomes the most recently used.
        """
        found = self._entries.get(output)
        if found is None:
            return None
        self._entries.move_to_end(output)
        return (found[1],)

    def put(self, output: str, blocks: tuple[dict[Any, Any], ...] | None) -> None:
        weight = _weight(output, blocks)
        if (replaced := self._entries.pop(output, None)) is not None:
            self.held -= replaced[0]
        if weight > self.limit:
            return
        self._entries[output] = (weight, blocks)
        self.held += weight
        while self.held > self.limit:
            self.held -= self._entries.popitem(last=False)[1][0]

    def clear(self) -> None:
        self._entries.clear()
        self.held = 0


_PARSED = _Parsed(64 * 1024 * 1024)
"""
``_blocks``' parses, up to an estimated 64 MiB (``_weight``): tens of thousands of
typical text results, and of a log of image results its most recent.
"""


def _parse(output: str) -> tuple[dict[Any, Any], ...] | None:
    """
    ``output`` read as a list of content blocks, or ``None`` where it is not one
    or where one of its blocks cannot be named by ``block_summary``: it is then
    the output as held. A block is a dict with a string ``type``: a list of dicts
    without one (a tool's JSON) is what the tool printed.
    """
    try:
        blocks = ast.literal_eval(output)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    if not isinstance(blocks, list) or not all(
        isinstance(b, dict) and isinstance(b.get("type"), str) for b in blocks
    ):
        return None
    try:
        for block in blocks:
            block_summary(block)
    except Exception:
        return None
    return tuple(blocks)


def _blocks(output: str) -> tuple[dict[Any, Any], ...] | None:
    """
    The content blocks of a list-of-content-blocks result, read back out of the
    ``repr`` the entry holds, or ``None`` where ``output`` is not one.

    Kept by ``output`` (``_PARSED``), so a result is read once however many times
    the layout, the viewer and a find ask for its blocks, and not again for each
    keystroke of a find over a log of any length: the cache is weighed in estimated
    bytes (``_weight``) and not counted in results. Only an output that starts like
    a list of blocks is read at all.
    """
    if not output.startswith("[{"):
        return None
    kept = _PARSED.get(output)
    if kept is not None:
        return kept[0]
    blocks = _parse(output)
    _PARSED.put(output, blocks)
    return blocks


def _all_text(blocks: Sequence[Mapping[Any, Any]]) -> bool:
    """Whether every block is a text block and holds nothing but its text."""
    return all(
        b.get("type") == "text" and isinstance(b.get("text"), str) and set(b) <= {"type", "text"}
        for b in blocks
    )


def _joined(blocks: Sequence[Mapping[Any, Any]]) -> str:
    """The text of the text blocks of ``blocks`` in order, joined by a newline."""
    texts = [t for b in blocks if b.get("type") == "text" and isinstance(t := b.get("text"), str)]
    return "\n".join(texts)


def _blocks_text(output: str) -> str:
    """
    The text of a list-of-content-blocks result, read back out of the ``repr`` the
    entry holds; ``output`` itself where it is not one or holds no text.
    """
    blocks = _blocks(output)
    if blocks is None:
        return output
    return _joined(blocks) or output


_LITERAL_OUTPUT = frozenset(
    {
        "Bash",
        "Edit",
        "Write",
        "Grep",
        "Glob",
        "WebFetch",
        "WebSearch",
        "TodoWrite",
        "NotebookEdit",
        "tool",
    }
)
"""
The tools whose result is text the CLI wrote, and is shown as it was written: a
Bash command can print a list that parses as content blocks, and a list of dicts
is no more a list of blocks for holding an image. Their output is never read as
blocks (``_read_blocks``). ``tool`` is the name of a result whose call was never
seen.
"""


def _read_blocks(entry: ToolEntry) -> tuple[dict[Any, Any], ...] | None:
    """
    The content blocks of ``entry``'s result, where its tool's result can be a
    list of them: any tool's but a literal one's (``_LITERAL_OUTPUT``), which is
    not parsed at all.
    """
    if entry.result is None or entry.name in _LITERAL_OUTPUT:
        return None
    return _blocks(entry.result.output)


def _hidden(text: str) -> bool:
    """
    Whether the viewer changes or cannot show something of ``text``, which is
    split at ``\\n`` and drawn a row a line: a tab (expanded), a ``\\r`` (ImGui
    skips it), a no-break space or a character with no glyph (zero-width, a
    control).
    """
    return not text.replace("\n", "").isprintable()


def _needs_raw(blocks: Sequence[Mapping[Any, Any]]) -> bool:
    """
    Whether the text of ``blocks`` leaves something of the ``repr`` out: a block
    that is not plain text, the boundary between blocks, or text the viewer
    changes or hides (``_hidden``).
    """
    if not _all_text(blocks) or len(blocks) > 1:
        return True
    return bool(blocks) and _hidden(blocks[0]["text"])


def has_raw(entry: ToolEntry) -> bool:
    """
    Whether the viewer of ``entry`` has a raw state, which shows its result as held.
    """
    blocks = _read_blocks(entry)
    return blocks is not None and _needs_raw(blocks)


def _result_text(entry: ToolEntry, raw: bool = False) -> str:
    """
    The result as the viewer's rows hold it, split at ``\\n``: the text blocks'
    text in order, joined by a newline, where the result is a list of content
    blocks (none at all where there is no text block, a block that is not text
    being a summary row of its own), and otherwise the output as held. ``raw``
    is the output as held wherever ``has_raw``. A list of one empty text block
    holds nothing to show, and is the output as held.
    """
    result = entry.result
    if result is None:
        return ""
    blocks = _read_blocks(entry)
    if blocks is None or (raw and _needs_raw(blocks)):
        return result.output
    text = _joined(blocks)
    if text or not _all_text(blocks):
        return text
    return result.output


def block_summary(block: Mapping[Any, Any]) -> str:
    """
    One content block as the viewer names it: its type, and for an image or a
    document its media type and the size of its data. Raises where a value it names
    has no text (``_text_of``); ``_parse`` reads no list holding such a block.
    """
    kind = _text_of(block.get("type", "?"))
    source = block.get("source")
    if isinstance(source, Mapping):
        media = source.get("media_type")
        data = source.get("data")
        said = [kind]
        if media is not None:
            said.append(_text_of(media))
        if isinstance(data, str):
            said.append(f"{_kb(len(data) * 3 // 4)} as base64 {_kb(len(data))}")
        return " · ".join(said)
    if kind == "text" and isinstance(block.get("text"), str):
        return f"text · {_count(len(block['text']), 'character')}"
    return kind


def _redirect_target(output: str) -> str | None:
    """The target a WebFetch result names when the CLI did not follow a redirect."""
    if not output.startswith("REDIRECT DETECTED:"):
        return None
    found = _REDIRECT.search(output)
    return found[1] if found else None


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: object) -> int | None:
    """
    ``value`` where it is an integer of at most 15 digits, as a count is, and not a
    ``bool``: a line number a sum of two is formatted without raising.
    """
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 10**15:
        return value
    return None


def _one_text(todo: object) -> bool:
    """
    Whether a todo item is shown whole by its checklist row: its status is one the
    row marks, it holds nothing but its two texts, the one drawn nests no deeper
    than ``NEST_LIMIT``, and the one not drawn, where there is one, says the same.
    A text nested past ``NEST_LIMIT`` is drawn as its type, which does not say it
    whole; where either text is, the two are taken as different without being
    compared.
    """
    if not isinstance(todo, dict) or not set(todo) <= {"content", "status", "activeForm"}:
        return False
    if todo.get("status") not in ("completed", "in_progress", "pending"):
        return False
    shown, other = ("activeForm", "content")
    if todo["status"] != "in_progress":
        shown, other = other, shown
    if _nests_past(todo.get(shown)):
        return False
    if other not in todo:
        return True
    if _nests_past(todo.get(other)):
        return False
    return todo.get(other) == todo.get(shown)


def _kb(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KB"


def _line_count(value: object) -> int:
    """
    How many lines the viewer holds ``value`` in.
    """
    return _as_text(value).count("\n") + 1


@dataclass
class _Builder:
    """
    The rows of one block, and the account of what of the entry they draw.

    The account is positive: a row records the line it draws, whole, as it is
    built (``drawing``), and whatever of the entry no row recorded -- an input
    key, an output line -- turns the affordance on (``_leaves_out``). A line is
    never counted as drawn because its text occurs somewhere in the block.
    """

    args: Mapping[str, Any] = field(default_factory=dict)
    # Whether anything of the entry was shortened on the way: what turns the
    # affordance on where no rows were left out.
    short: bool = False
    # How many times a line was shortened so far; a row built while it rose does
    # not draw its line whole.
    cuts: int = 0
    caption: list[Span] = field(default_factory=list)
    # The lines rows drew whole.
    drew: set[Where] = field(default_factory=set)
    # Input keys the block shows in a form of its own (a timeout in minutes, a flag
    # as a word, a description in the caption).
    took: set[str] = field(default_factory=set)
    # The output lines the layout reads, which ``drew`` and ``said`` count in, and
    # those of them it says in a form of its own (an exit code in the badge) or
    # that hold nothing to draw.
    out: list[str] = field(default_factory=list)
    said: set[int] = field(default_factory=set)
    # The text of each output line a row drew, as drawn (expanded and cut) but for
    # the mark of a cut, which is the card's own and not the line's, in the order drawn.
    drawn: list[str] = field(default_factory=list)
    # Input keys whose value's lines are the lines the layout reads one row each
    # (``value_lines``): only then is line ``n`` of the rows line ``n`` of the viewer.
    aligned: set[str] = field(default_factory=set)

    def cut(self, line: str) -> str:
        """
        ``line`` drawable, then cut at ``LINE_CUT``: the cut is of the drawable
        text, which ``drawable.text`` is not asked of twice.
        """
        return self.fit(_d(line), LINE_CUT)

    def fit(self, drawn: str, width: int) -> str:
        """``drawn``, which is drawable, as it is or cut to ``width`` characters."""
        if len(drawn) <= width:
            return drawn
        self.short = True
        self.cuts += 1
        return drawn[: width - 1] + "…"

    def one_line(self, value: object, width: int) -> str:
        """``value`` on one drawn line of at most ``width`` characters, drawable."""
        text = " ".join(_as_text(value).split())
        if text != _as_text(value):
            self.short = True
            self.cuts += 1
        return self.fit(_d(text), width)

    def drawing(self, where: Where, build: Callable[[], Row]) -> Row:
        """
        ``build``'s row, recording that it draws ``where`` unless it shortened it.
        """
        cuts = self.cuts
        row = build()
        if self.cuts == cuts:
            self.drew.add(where)
        return row

    def value(self, key: str, build: Callable[[], Row]) -> Row:
        """
        ``build``'s row, which draws the whole of ``key``'s value unless it shortened it.
        """
        cuts = self.cuts
        row = build()
        if self.cuts == cuts and key in self.args:
            self.drew.update((key, n) for n in range(_line_count(self.args[key])))
        return row

    def value_lines(self, key: str) -> list[str]:
        """
        ``key``'s value as the lines a layout draws one row each. They are the
        viewer's lines only where joining them gives the value back: a trailing
        newline or a ``\\r`` is not a row, so such a value is never drawn whole.
        An empty value is no rows, and drawn so.
        """
        text = _as_text(self.args.get(key, ""))
        lines = text.splitlines()
        if key in self.args and "\n".join(lines) == text:
            self.aligned.add(key)
            if not text:
                self.drew.add((key, 0))
        return lines

    def value_line(self, key: str, n: int, build: Callable[[], Row]) -> Row:
        """
        ``build``'s row, drawing line ``n`` of ``key``'s ``value_lines``.
        """
        if key not in self.aligned:
            return build()
        return self.drawing((key, n), build)

    def out_line(self, n: int, build: Callable[[], Row]) -> Row:
        """
        ``build``'s row, drawing output line ``n``; the row's last span is the line.
        """
        cuts = self.cuts
        row = self.drawing((None, n), build)
        text = row[-1][2]
        self.drawn.append(text.removesuffix("…") if self.cuts != cuts else text)
        return row

    def flags(self, args: Mapping[str, Any], *keys: str) -> None:
        """``keys`` are flags the block says as a word when true and not at all when false."""
        self.took.update(k for k in keys if isinstance(args.get(k), bool))

    def kind(self, word: str) -> None:
        self.caption.append(("caption", "accent", word))

    def detail(self, text: str) -> None:
        self.caption.append(("caption", "dim", text))

    def mono(self, text: str, ink: str = "text") -> Row:
        return (("mono", ink, self.cut(text)),)

    def out_rows(self, count: int, ink: str = "dim") -> list[Row]:
        """
        The first ``count`` output lines, a row each.
        """
        return [self.out_row(ink)(n) for n in range(min(count, len(self.out)))]

    def out_row(self, ink: str = "dim") -> Callable[[int], Row]:
        """
        What ``out_rows`` makes of output line ``n``, for ``_cut_rows`` to build on demand.
        """
        return lambda n: self.out_line(n, lambda: self.mono(self.out[n].expandtabs(8), ink))

    def kv_rows(self) -> list[Row]:
        """
        The arguments a row each, ``key: value``, the value on one line.
        """
        rows: list[Row] = []
        for key, value in self.args.items():
            if len(rows) == ARG_ROWS:
                self.short = True
                rows.append((("mono", "dim", f"… {len(self.args) - ARG_ROWS} more arguments"),))
                break
            rows.append(self.value(key, functools.partial(self._kv_row, key, value)))
        return rows

    def _kv_row(self, key: str, value: object) -> Row:
        return (("mono", "dim", f"{_d(key)}: "), ("mono", "text", self.one_line(value, ARG_WIDTH)))

    def url_row(self, url: str) -> Row:
        """
        A url as a link: the scheme and the rest dim, the host in the link ink, a
        long path or query losing its middle, and the whole url as the tooltip.

        A url that does not split into a scheme and a host that it starts with, as
        written, is one link row of the whole of it: ``urlsplit`` raises on an
        unbalanced bracket, and it drops a tab or a newline wherever one stands, so
        the lengths of its parts are not the lengths of the url's own.
        """
        try:
            parts = urlsplit(url)
        except ValueError:
            parts = None
        if parts is None or not _starts_with_host(url, parts):
            return (("mono", "link", self.cut(url)), ("tip", "link", self.cut(url)))
        rest = _d(url[len(parts.scheme) + 3 + len(parts.netloc) :])
        if len(rest) > URL_REST:
            self.short = True
            self.cuts += 1
            keep = URL_REST - 1
            rest = rest[: keep // 3] + "…" + rest[-(keep - keep // 3) :]
        return (
            ("mono", "dim", _d(f"{parts.scheme}://")),
            ("mono", "link", _d(parts.netloc)),
            ("mono", "dim", rest),
            ("tip", "link", self.cut(url)),
        )


def _starts_with_host(url: str, parts: SplitResult) -> bool:
    """
    Whether ``url`` starts with the scheme and host ``parts`` found in it, spelled
    as ``parts`` has them but for the case of the scheme, which ``urlsplit``
    lowers: only then are the lengths of the two the lengths of ``url``'s own.
    """
    scheme, netloc = parts.scheme, parts.netloc
    return bool(scheme and netloc) and (
        url[: len(scheme)].lower() == scheme and url[len(scheme) :].startswith(f"://{netloc}")
    )


def _count(n: int, what: str) -> str:
    """``n`` and ``what``, plural but for one: ``1 line``, ``3 lines``, ``2 matches``."""
    if n == 1:
        return f"{n:,} {what}"
    return f"{n:,} {what}{'es' if what.endswith(('ch', 'sh', 's', 'x')) else 's'}"


def _cut_rows(
    items: Sequence[_T],
    shown: int,
    build: Callable[[_T], Row],
    *,
    tail: bool = False,
    what: str = "line",
    after: str = "",
) -> tuple[list[Row], str]:
    """
    The first ``shown`` of ``items``, or the last where ``tail``, as rows, and the
    affordance's label for the rest: ``"N more lines"``, or ``"N earlier lines"``.

    Only what is kept is built (``build``): a result of 100,000 lines is six rows
    of work and a count, not 100,000 rows made and dropped.
    """
    if len(items) <= shown:
        return [build(item) for item in items], ""
    hidden = len(items) - shown
    kept = items[-shown:] if tail else items[:shown]
    return [build(item) for item in kept], _count(
        hidden, f"{'earlier' if tail else 'more'} {what}"
    ) + after


EDIT_DIFF_LINES = 1000
"""
The most lines of old and new string together an Edit's block diffs: 1,000 is
about 8 ms of ``difflib`` (measured 2026-10-16), and 10,000 was 250 ms, laid out
again each time the block came back into view.
"""


def _diff_rows(old: Sequence[str], new: Sequence[str]) -> tuple[list[str], bool]:
    """
    The rows of a unified diff of ``old`` against ``new`` with one line of context,
    without its headers, and whether they are the whole diff.

    Over ``EDIT_DIFF_LINES``, the lines the two share at either end are set aside
    first, one kept as context, and what is left is diffed when it fits; where it
    still does not, only its first ``EDIT_DIFF_LINES`` are, and the rows are a
    beginning.
    """
    if len(old) + len(new) > EDIT_DIFF_LINES:
        top = 0
        while top < len(old) and top < len(new) and old[top] == new[top]:
            top += 1
        foot = 0
        while foot < len(old) - top and foot < len(new) - top and old[-1 - foot] == new[-1 - foot]:
            foot += 1
        low = max(0, top - 1)
        old = old[low : len(old) - max(0, foot - 1)]
        new = new[low : len(new) - max(0, foot - 1)]
    whole = len(old) + len(new) <= EDIT_DIFF_LINES
    if not whole:
        half = EDIT_DIFF_LINES // 2
        old, new = old[:half], new[:half]
    rows = [
        row
        for row in difflib.unified_diff(old, new, lineterm="", n=1)
        if not row.startswith(("---", "+++", "@@"))
    ]
    return rows, whole


def _badge(state: State, word: str | None = None) -> Span:
    ink = {
        State.RUNNING: "accent",
        State.DONE: "dim",
        State.ERROR: "danger",
        State.NO_RESULT: "dim",
    }[state]
    text = word or ("no result · turn ended" if state is State.NO_RESULT else state.value)
    return ("caption", ink, text)


def _read_out(output: str) -> list[str]:
    """
    The lines of a result that may be a list of content blocks: their text, read
    back. What the text leaves of the ``repr`` out -- an image, the boundary
    between blocks (``_needs_raw``) -- is drawn only in the viewer, which ``layout``
    offers where the block has a raw state.
    """
    return _blocks_text(output).splitlines()


def _kept(
    lines: Sequence[str], keep: Callable[[str], bool] = lambda ln: bool(ln.strip())
) -> list[int]:
    """
    The indices of the ``lines`` that ``keep`` keeps: by default, those not blank.
    """
    return [n for n, ln in enumerate(lines) if keep(ln)]


def layout(entry: ToolEntry, live: bool) -> Layout:
    """
    The block for ``entry``: its tool's own caption, head and body, as the proofs
    settle them. ``live`` is whether the call's turn can still be running.
    """
    args: Mapping[str, Any] = entry.input or {}
    name = entry.name
    state = state_of(entry, live)
    result: ToolResult | None = entry.result
    output = "" if result is None else result.output
    failed = state is State.ERROR
    if failed:
        output = _unwrap_error(output)
    b = _Builder(args=args)
    b.out = lines = output.splitlines()
    head: list[Row] = []
    body: list[Row] = []
    more = ""
    tail = False
    badge: str | None = None

    if name == "Bash":
        # The terminal: no tool word, the description and limits over a $ line,
        # and the last lines of the output, all in the code face.
        if "description" in args:
            b.detail(_d(args["description"]))
            b.took.add("description")
        if (limit := _timeout(args.get("timeout"))) is not None:
            b.detail(limit)
            b.took.add("timeout")
        if args.get("run_in_background"):
            b.detail("background")
        if args.get("dangerouslyDisableSandbox"):
            b.caption.append(("caption", "warn", "unsandboxed"))
        b.flags(args, "run_in_background", "dangerouslyDisableSandbox")
        command = b.value_lines("command") or [""]
        head = [
            b.value_line("command", n, functools.partial(b.mono, ("$ " if n == 0 else "  ") + c))
            for n, c in enumerate(command[:COMMAND_LINES])
        ]
        if len(command) > COMMAND_LINES:
            b.short = True
            hidden = len(command) - COMMAND_LINES
            head.append((("mono", "dim", f"  … {_count(hidden, 'more line')}"),))
        start = 0
        if failed and lines and (code := _EXIT.fullmatch(lines[0])):
            badge = f"exit {code[1]}"
            b.said.add(0)
            start = 1
        body, more = _cut_rows(range(start, len(lines)), SHOWN["Bash"], b.out_row(), tail=True)
        tail = True
    elif name == "Read":
        b.kind("read")
        offset, limit = args.get("offset"), args.get("limit")
        first, last = _number(offset), _number(limit)
        b.took.update(k for k, v in (("offset", first), ("limit", last)) if v is not None)
        odd = [
            (k, v)
            for k, v in (("offset", offset), ("limit", limit))
            if isinstance(v, int) and _number(v) is None
        ]
        if first is not None and last is not None:
            b.detail(f"lines {first}–{first + last - 1}")
        elif first is not None:
            b.detail(f"from line {first}")
        elif last is not None:
            b.detail(f"first {_count(last, 'line')}")
        elif not odd:
            b.detail("whole file")
        for field_name, odd_value in odd:
            b.detail(f"{field_name} {_d(_as_text(odd_value))}")
        if "pages" in args:
            b.detail(f"pages {_d(args['pages'])}")
            b.took.add("pages")
        head = [b.value("file_path", lambda: b.mono(_as_text(args.get("file_path", ""))))]
        if failed:
            body, more = _cut_rows(range(len(lines)), SHOWN["Read"], b.out_row("danger"))
        else:

            def numbered(n: int) -> Row:
                line = lines[n]
                num, tab, text = line.partition("\t")
                if tab and num.strip().isdigit():
                    return (
                        ("mono", "dim", f"{b.cut(num.strip()):>4} "),
                        ("mono", "text", b.cut(text.expandtabs(8))),
                    )
                return b.mono(line.expandtabs(8), "dim")

            if lines and result is not None:
                b.detail(_count(len(lines), "line"))
            body, more = _cut_rows(
                range(len(lines)), SHOWN["Read"], lambda n: b.out_line(n, lambda: numbered(n))
            )
    elif name == "Edit":
        b.kind("edit")
        old = b.value_lines("old_string")
        new = b.value_lines("new_string")
        diff_rows, whole = _diff_rows(old, new)
        if whole:
            b.caption.append(("caption", "add", f"+{sum(1 for r in diff_rows if r[:1] == '+')}"))
            b.caption.append(("caption", "del", f"−{sum(1 for r in diff_rows if r[:1] == '-')}"))
        else:
            # Too long to diff in a frame: the counts would be of a part, so the
            # caption says the sizes, and the strings are in the viewer.
            b.detail(f"{_count(len(old), 'line')} → {len(new):,}")
            b.short = True
        if args.get("replace_all"):
            b.detail("every occurrence")
        b.flags(args, "replace_all")
        head = [b.value("file_path", lambda: b.mono(_as_text(args.get("file_path", ""))))]
        # Context is one line each side: the strings themselves are in the viewer.
        every = whole and len(diff_rows) == len(old) + len(new)
        b.short = b.short or not every
        cuts = b.cuts
        body, more = _cut_rows(
            diff_rows,
            SHOWN["Edit"],
            lambda row: b.mono(
                row, "add" if row[:1] == "+" else "del" if row[:1] == "-" else "ctx"
            ),
            what="diff line",
        )
        # A diff with no context rows has a row for every line of both strings;
        # drawn with none left out or cut, it draws both whole.
        if every and not more and b.cuts == cuts:
            for key, held in (("old_string", old), ("new_string", new)):
                if key in b.aligned:
                    b.drew.update((key, n) for n in range(len(held)))
        if failed:
            body = body + b.out_rows(2, "danger")
            b.short = b.short or len(lines) > 2
    elif name == "Write":
        b.kind("write")
        content = _as_text(args.get("content", ""))
        content_lines = b.value_lines("content")
        if result is not None and not failed:
            created = output.startswith("File created successfully")
            b.caption.append(
                ("caption", "add" if created else "warn", "new file" if created else "overwrote")
            )
        size = len(content.encode("utf-8", "surrogatepass"))
        b.detail(f"{_kb(size)} · {_count(len(content_lines), 'line')}")
        head = [b.value("file_path", lambda: b.mono(_as_text(args.get("file_path", ""))))]
        if failed:
            # The error in place of the preview: the content is in the viewer.
            body = b.out_rows(2, "danger")
            b.short = b.short or len(lines) > 2
        else:
            body, more = _cut_rows(
                range(len(content_lines)),
                SHOWN["Write"],
                lambda n: b.value_line(
                    "content",
                    n,
                    lambda: (
                        ("mono", "add", "+ "),
                        ("mono", "text", b.cut(content_lines[n].expandtabs(8))),
                    ),
                ),
                after=" in the file",
            )
    elif name in ("Grep", "Glob"):
        b.kind(name.lower())
        if "path" in args:
            b.detail(f"in {_d(args['path'])}")
            b.took.add("path")
        for key in ("glob", "type"):
            if key in args:
                b.detail(f"{key} {_d(args[key])}")
                b.took.add(key)
        mode = args.get("output_mode", "files_with_matches") if name == "Grep" else None
        if name == "Grep" and mode != "files_with_matches":
            b.detail(_d(mode))
        b.flags(args, "-i", "-n", "-o", "multiline")
        if name == "Grep" and isinstance(mode, str):
            b.took.add("output_mode")
        flags = [k for k in ("-i", "-n", "-o", "multiline") if args.get(k)]
        numbers = [k for k in ("-A", "-B", "-C", "context", "head_limit") if k in args]
        flags += [f"{k} {_verbatim(args[k])}" for k in numbers]
        b.took.update(numbers)
        if flags:
            b.detail(" ".join(_d(f) for f in flags))
        pattern = _as_text(args.get("pattern", ""))
        head = [b.value("pattern", lambda: b.mono(f"/{pattern}/" if name == "Grep" else pattern))]
        if failed:
            body, more = _cut_rows(range(len(lines)), SHOWN[name], b.out_row("danger"))
        elif result is not None:
            found = _kept(
                lines, lambda ln: bool(ln) and not ln.startswith(("Found ", "No files found"))
            )
            # An empty line holds nothing to draw. The CLI's count is the caption's
            # only where it is the count of the lines drawn under it; "no matches"
            # says a "No files found" that is all there is.
            b.said.update(n for n, ln in enumerate(lines) if not ln)
            for n, ln in enumerate(lines):
                count = _FOUND.match(ln)
                if count and int(count[1]) == len(found):
                    b.said.add(n)
            if lines and lines[0] == "No files found":
                b.caption.append(("caption", "warn", "no matches"))
                if not found:
                    b.said.add(0)
            elif mode == "content":
                b.caption.append(("caption", "text", _count(len(found), "line")))
            else:
                b.caption.append(("caption", "text", _count(len(found), "file")))

            def hit(n: int) -> Row:
                ln = lines[n]
                where, sep, rest = ln.partition(":")
                line_no, sep2, text = rest.partition(":")
                if mode == "content" and sep and sep2 and line_no.isdigit():
                    return (
                        ("mono", "accent", b.cut(f"{where}:{line_no}")),
                        ("mono", "dim", "  " + b.cut(text.strip())),
                    )
                return b.mono(ln, "text")

            unit = "match" if mode == "content" else "file"
            body, more = _cut_rows(
                found, SHOWN[name], lambda n: b.out_line(n, lambda: hit(n)), what=unit
            )
    elif name == "WebFetch":
        b.kind("fetch")
        head = [
            b.value("url", lambda: b.url_row(_as_text(args.get("url", "")))),
            b.value("prompt", lambda: (("prose", "text", _d(_as_text(args.get("prompt", "")))),)),
        ]
        if failed:
            body, more = _cut_rows(range(len(lines)), SHOWN["WebFetch"], b.out_row("danger"))
        elif (target := _redirect_target(output)) is not None:
            # A cross-host redirect is not fetched, and the result names its target
            # as the server gave it; a same-host one is followed and not named.
            badge = "redirect · not fetched"
            b.short = True
            body = [
                (("caption", "warn", "redirects to (server-supplied, unverified)"),),
                b.url_row(target),
            ]
        else:
            # A paragraph a row; the empty lines between them hold nothing to draw.
            prose = _kept(lines)
            b.said.update(set(range(len(lines))) - set(prose))
            body, more = _cut_rows(
                prose,
                SHOWN["WebFetch"],
                lambda n: b.out_line(n, lambda: (("prose", "dim", _d(lines[n])),)),
                what="paragraph",
            )
    elif name == "WebSearch":
        b.kind("search")
        for key, word in (("allowed_domains", "only"), ("blocked_domains", "not")):
            value = args.get(key)
            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                if value:
                    b.detail(f"{word} {_d(', '.join(value))}")
                b.took.add(key)
            elif value:
                b.detail(f"{word} {_d(_as_text(value))}")
        head = [
            b.value(
                "query", lambda: (("prose", "text", f"“{_d(_as_text(args.get('query', '')))}”"),)
            )
        ]
        if failed:
            body, more = _cut_rows(range(len(lines)), SHOWN["WebSearch"], b.out_row("danger"))
        elif result is not None:
            links: list[Any] = []
            for ln in lines:
                if ln.startswith("Links: "):
                    # A line nested past ``NEST_LIMIT`` is no links, whether or not
                    # this interpreter's ``json`` reads it.
                    try:
                        found_links = json.loads(ln[len("Links: ") :])
                    except (ValueError, RecursionError):
                        found_links = []
                    if isinstance(found_links, list) and not _nests_past(found_links):
                        links += [x for x in found_links if isinstance(x, dict)]
            b.caption.append(("caption", "text", _count(len(links), "result")))
            # The rest of the result -- the CLI's own wording around the links --
            # is in the viewer.
            b.short = True
            for link in links[: SHOWN["WebSearch"]]:
                body.append((("prose", "text", b.one_line(link.get("title", ""), 80)),))
                body.append(b.url_row(_as_text(link.get("url", ""))))
            if len(links) > SHOWN["WebSearch"]:
                more = _count(len(links) - SHOWN["WebSearch"], "more result")
    elif name in ("Agent", "Task"):
        b.kind("agent")
        b.detail(_d(args.get("subagent_type", "general-purpose")))
        for key in ("subagent_type", "model", "effort", "isolation"):
            if key in args:
                if key != "subagent_type":
                    b.detail(_d(args[key]))
                b.took.add(key)
        if args.get("run_in_background"):
            b.detail("background")
        b.flags(args, "run_in_background")
        prompt = _as_text(args.get("prompt", ""))
        head = [
            b.value(
                "description",
                lambda: (
                    ("prose", "text", _d(_as_text(args.get("description", "")).expandtabs(8))),
                ),
            ),
            b.value(
                "prompt",
                lambda: (
                    ("mono", "dim", "› "),
                    ("caption", "dim", b.one_line(prompt, 110)),
                    ("caption", "dim", f"  {_count(len(prompt.splitlines()), 'line')} of prompt"),
                ),
            ),
        ]
        text = "\n".join(_read_out(output))
        if text.startswith("Async agent launched"):
            badge = "launched · runs on"
            b.short = True
        else:
            usage = _USAGE.search(text)
            if usage:
                b.detail(f"{int(usage[2])} tool uses · {int(usage[3]) / 1000:.0f} s")
                if "agentId: " in text:
                    text = text[: text.find("agentId: ")].rstrip()
                    b.short = True
            ink = "danger" if failed else "dim"
            b.out = report = text.splitlines()
            # A paragraph a row; the empty lines between them hold nothing to draw.
            kept = _kept(report)
            b.said.update(set(range(len(report))) - set(kept))
            body, more = _cut_rows(
                kept,
                SHOWN["Agent"],
                lambda n: b.out_line(n, lambda: (("prose", ink, _d(report[n].expandtabs(8))),)),
                after=" of its report",
            )
    elif name == "TodoWrite":
        b.kind("todos")
        held_todos = args.get("todos", [])
        todos = (
            [t for t in held_todos if isinstance(t, dict)] if isinstance(held_todos, list) else []
        )
        if isinstance(held_todos, list) and all(map(_one_text, held_todos)):
            b.took.add("todos")
        counts = {
            s: sum(1 for t in todos if t.get("status") == s)
            for s in ("completed", "in_progress", "pending")
        }
        b.detail(
            f"{counts['completed']} done · {counts['in_progress']} doing ·"
            f" {counts['pending']} to do"
        )

        def item(t: Mapping[str, Any]) -> Row:
            status = t.get("status")
            if status == "completed":
                return (
                    ("mono", "ok", "[x] "),
                    ("prose", "dim", _d(_as_text(t.get("content", "")))),
                )
            if status == "in_progress":
                return (
                    ("mono", "accent", "[>] "),
                    ("prose", "text", _d(_as_text(t.get("activeForm", "")))),
                )
            return (("mono", "dim", "[ ] "), ("prose", "text", _d(_as_text(t.get("content", "")))))

        body, more = _cut_rows(todos, SHOWN["TodoWrite"], item, what="item")
        if failed:
            body = body + b.out_rows(2, "danger")
            b.short = b.short or len(lines) > 2
    elif name == "NotebookEdit":
        b.kind("notebook")
        mode = _as_text(args.get("edit_mode", "replace"))
        cell = args.get("cell_id")
        b.detail(f"{_d(mode)} cell {_d(cell)}" if cell is not None else f"{_d(mode)} at the top")
        if "edit_mode" in args:
            b.took.add("edit_mode")
        if cell is not None:
            b.took.add("cell_id")
        if "cell_type" in args:
            b.detail(_d(args["cell_type"]))
            b.took.add("cell_type")
        head = [b.value("notebook_path", lambda: b.mono(_as_text(args.get("notebook_path", ""))))]
        ink = "del" if mode == "delete" else "add"
        if failed:
            # The error in place of the source: the source is in the viewer.
            body = b.out_rows(2, "danger")
            b.short = b.short or len(lines) > 2
        elif mode != "delete":
            source = b.value_lines("new_source")
            body, more = _cut_rows(
                range(len(source)),
                SHOWN["NotebookEdit"],
                lambda n: b.value_line("new_source", n, lambda: b.mono(source[n], ink)),
            )
    elif (parts := _mcp_parts(name)) is not None:
        server, tool = parts
        b.caption.append(("caption", "accent", f"mcp · {_d(server)}"))
        head = [(("prose", "text", _d(tool)),), *b.kv_rows()]
        ink = "danger" if failed else "dim"
        b.out = _read_out(output)
        body, more = _cut_rows(range(len(b.out)), SHOWN["mcp"], b.out_row(ink))
    else:
        b.caption.append(("caption", "warn", _d(name)))
        b.detail("no block of its own")
        head = b.kv_rows() or [(("mono", "dim", "(no arguments)"),)]
        ink = "danger" if failed else "dim"
        if name not in _LITERAL_OUTPUT:
            b.out = _read_out(output)
        body, more = _cut_rows(range(len(b.out)), SHOWN["other"], b.out_row(ink))

    b.caption.append(_badge(state, badge))
    if result is not None and result.dropped_bytes:
        more = (more or SHOW_ALL) + f" · {result.dropped_bytes:,} B past the 1 MiB cap"
    if not more and (b.short or _leaves_out(entry, b) or has_raw(entry)):
        more = SHOW_ALL
    return Layout(
        tool=_d(name),
        state=state,
        caption=tuple(b.caption),
        head=tuple(head),
        body=tuple(body),
        more=more,
        tail=tail and bool(body),
        shown=_shown(entry, b),
        raw=has_raw(entry),
        apart=_apart(entry, b, lines),
    )


def _leaves_out(entry: ToolEntry, b: _Builder) -> bool:
    """
    Whether the block draws less than ``entry`` holds, by the builder's account
    of what its rows drew: an input key with a line no row drew and not said in a
    form of its own (``_Builder.took``), or an output line likewise
    (``_Builder.said``).

    The layout's own count of what it cut is not trusted for this: a tool that
    leaves out a field, or the whole of a result, without saying so is the case
    this exists for.
    """
    for key, value in (entry.input or {}).items():
        if key in b.took:
            continue
        if any((key, n) not in b.drew for n in range(_line_count(value))):
            return True
    if entry.result is None:
        return False
    return any(n not in b.said and (None, n) not in b.drew for n in range(len(b.out)))


def _aligned(entry: ToolEntry, b: _Builder) -> bool:
    """
    Whether the output lines the layout read are the first lines the viewer shows
    of the result (``_result_text``), in place: an error unwrapped is not.
    """
    if entry.result is None:
        return False
    return _result_text(entry).split("\n", len(b.out))[: len(b.out)] == b.out


def _shown(entry: ToolEntry, b: _Builder) -> frozenset[Where]:
    """
    The viewer's lines a row draws whole. An output line counts only where the
    lines the layout read are the lines the viewer shows of the result
    (``_aligned``). Text read back out of content blocks is the viewer's own text,
    so the lines of an MCP or an Agent result that a row draws are counted.
    """
    shown = {where for where in b.drew if where[0] is not None}
    out = {where for where in b.drew if where[0] is None}
    if out and _aligned(entry, b):
        shown |= out
    return frozenset(shown)


def _apart(entry: ToolEntry, b: _Builder, lines: Sequence[str]) -> tuple[str, ...]:
    """
    What ``Layout.apart`` holds: the output lines the body drew, where those are
    the lines of the ``repr`` (``lines``) of a list of content blocks that holds no
    text, so that the viewer has no output row to show them in. A list that holds
    text has none: the body may draw its ``repr`` (a Read's), but the viewer holds
    the text, and its rows are where a match is found.
    """
    if not b.drawn or b.out != lines or _read_blocks(entry) is None or _result_text(entry):
        return ()
    return tuple(b.drawn)


def _chunks(text: str) -> Iterator[tuple[int, str]]:
    """
    ``text``'s lines, each tab-expanded, made drawable whole and then cut into
    pieces of at most ``LINE_CUT`` characters, each with the number of the line it
    is of: what the viewer draws. The pieces of a line are slices of the drawable
    line, the line as a card that draws it whole draws it, so they joined are that
    line and none is more than ``LINE_CUT`` characters. An escape ``drawable.text``
    wrote (``\\u0000`` for a NUL) is part of the line, and can span a boundary:
    ``drawable.text`` reads what follows a backslash, so it is not asked of a piece.
    """
    for n, line in enumerate(text.split("\n")):
        line = _d(line.expandtabs(8))
        if not line:
            yield n, ""
            continue
        for start in range(0, len(line), LINE_CUT):
            yield n, line[start : start + LINE_CUT]


def viewer_rows(entry: ToolEntry, raw: bool = False) -> tuple[Row, ...]:
    """
    Everything ``entry`` holds, for the viewer: each input field by name, then the
    whole output, in rows of one line each (``_chunks``). A result that is a list
    of content blocks is its text (``_result_text``), or with ``raw`` and where the
    entry ``has_raw``, the ``repr`` it is held as.

    One row a line so the viewer can be drawn through a clipper whatever the
    size; built once for an entry and kept by the caller.
    """
    return _viewer_of(entry, raw)[0]


def _viewer_of(
    entry: ToolEntry, raw: bool = False
) -> tuple[tuple[Row, ...], tuple[tuple[Where, str] | None, ...]]:
    """
    ``viewer_rows``, and for each row the line of the entry's own text it holds
    and the piece of that line it draws (without the indent an input row has), or
    ``None`` for a label.
    """
    rows: list[Row] = []
    held: list[tuple[Where, str] | None] = []

    def label(row: Row) -> None:
        rows.append(row)
        held.append(None)

    def content(row: Row, where: Where, piece: str) -> None:
        rows.append(row)
        held.append((where, piece))

    args: Mapping[str, Any] = entry.input or {}
    if entry.input is None:
        label((("mono", "dim", "(the call is not in this transcript)"),))
    for key, value in args.items():
        label((("mono", "accent", f"{_d(key)}:"),))
        for n, piece in _chunks(_as_text(value)):
            content((("mono", "text", "  " + piece),), (key, n), piece)
    result = entry.result
    if result is None:
        label((("mono", "dim", "(no result)"),))
        return tuple(rows), tuple(held)
    said = f"output · {len(result.output.encode('utf-8', 'surrogatepass')):,} B"
    if result.dropped_bytes:
        said += f" · {result.dropped_bytes:,} B past the 1 MiB cap were not kept"
    label((("mono", "danger" if result.is_error else "accent", said),))
    blocks = _read_blocks(entry)
    if blocks is not None and not _all_text(blocks):
        # What a block that is not text is -- an image is base64 in the ``repr``
        # that ``raw`` shows -- said before the text, in both states.
        label((("mono", "dim", f"  {_count(len(blocks), 'content block')}:"),))
        for n, block in enumerate(blocks):
            label((("mono", "text", f"  {n + 1}. {_d(block_summary(block))}"),))
    ink = "danger" if result.is_error else "dim"
    text = _result_text(entry, raw)
    # A list with no text in it has no output rows: its summary rows are all of it.
    if text or blocks is None:
        for n, piece in _chunks(text):
            content((("mono", ink, piece),), (None, n), piece)
    return tuple(rows), tuple(held)


@dataclass(frozen=True, slots=True)
class Hit:
    """
    One match of a find in a block: the viewer row it is in, and whether the
    collapsed block draws that row's text, so that bringing it into view needs no
    expansion. A match in a line the collapsed block draws and no row of the
    viewer holds (``Layout.apart``) is in no row: ``row`` is ``None``, and it is
    ``shown``.
    """

    row: int | None
    shown: bool


def _starts(pieces: Sequence[tuple[int, str]], wanted: str) -> list[int]:
    """
    The row of each match of ``wanted`` (case-folded) in one line, which is held in
    ``pieces`` as ``(row, text)``: the row of the piece the match starts in. The
    line is searched whole, so a match across the pieces is found, once; and a
    match is not counted where an earlier one overlaps it, as ``str.count`` does.
    """
    folded = [text.casefold() for _, text in pieces]
    line = "".join(folded)
    rows: list[int] = []
    end = 0
    piece = -1
    at = line.find(wanted)
    while at != -1:
        while at >= end:
            piece += 1
            end += len(folded[piece])
        rows.append(pieces[piece][0])
        at = line.find(wanted, at + len(wanted))
    return rows


def find(
    entry: ToolEntry, block: Layout, needle: str, raw: bool = False, opened: bool = False
) -> list[Hit]:
    """
    Every match of ``needle`` in what ``entry`` holds, ignoring case, in viewer
    order, once for each time a line holds it: the input values and the output,
    and not the viewer's labels or the block's own wording (a caption, ``$``).

    Searched in the viewer's rows (``viewer_rows`` with ``raw``), which hold
    every character of the entry's input and of the result as the viewer shows
    it once (``_chunks``), so a match is something the viewer can scroll to. A
    line the viewer draws in pieces is searched whole, so a needle across two or
    more of its ``LINE_CUT`` pieces is found, once, and on the row of the piece it
    starts in. The result is its text where it is a list of content blocks, so a
    needle is tested against that text and not against the ``repr`` that holds
    it, which escapes a quote, a backslash and a newline; the collapsed block of
    every tool but a Read draws that same text, and a Read's draws the ``repr``
    (below).

    A match is ``shown`` when the collapsed block has a row that draws its line
    whole (``Layout.shown``), however many pieces the viewer has it in. A line
    drawn cut is not whole, so no match in it is ``shown``, even one that is
    wholly in the part drawn: it opens the viewer, where it has a row. The same
    goes for a line said only in the caption, and for a line of the ``repr`` in
    the raw state, which the collapsed block does not draw. The rows are built
    only for an entry that holds the needle.

    The text of a list of content blocks is found in the viewer's rows only,
    whether or not the collapsed block draws it: a Read's card draws the ``repr``
    (``Layout.apart`` is empty), which no row of the viewer holds and which is not
    searched, so a match is counted once, where the viewer draws it, and is not
    ``shown``. A line of the ``repr`` cut at ``LINE_CUT`` is the same rule: its
    matches open the viewer.

    The lines the collapsed block draws that no row of the viewer holds
    (``Layout.apart``: the ``repr`` of a list with no text, an image) are
    searched as drawn, once for each line drawn, and a match in one is ``shown``
    with no row. They are not searched in the raw state, where the rows hold the
    ``repr``, nor while the block is ``opened``, when the viewer is drawn in
    place of the body.
    """
    if not needle:
        return []
    wanted = needle.casefold()
    values = [_as_text(v) for v in (entry.input or {}).values()]
    if entry.result is not None:
        values.append(_result_text(entry, raw))
    apart = () if raw or opened else block.apart
    if not (
        any(wanted in _d(value.expandtabs(8)).casefold() for value in values)
        or any(wanted in line.casefold() for line in apart)
    ):
        return []
    repr_rows = raw and block.raw
    _, held = _viewer_of(entry, raw)
    hits: list[Hit] = []
    pieces: list[tuple[int, str]] = []
    at: Where | None = None

    def end_line() -> None:
        if at is not None and pieces:
            shown = at in block.shown and not (repr_rows and at[0] is None)
            hits.extend(Hit(row, shown) for row in _starts(pieces, wanted))
        pieces.clear()

    for number, piece in enumerate(held):
        if piece is None or piece[0] != at:
            end_line()
            at = None if piece is None else piece[0]
        if piece is not None:
            pieces.append((number, piece[1]))
    end_line()
    hits += [Hit(None, True)] * sum(line.casefold().count(wanted) for line in apart)
    return hits


def strings(block: Layout) -> Iterator[str]:
    """Every string of ``block`` the drawing code can hand to ImGui."""
    yield block.tool
    yield block.more
    for _, _, text in block.caption:
        yield text
    for row in (*block.head, *block.body):
        for _, _, text in row:
            yield text


# -- drawing --------------------------------------------------------------------------

VIEWER_ROWS = 16
"""How many rows the viewer's well is tall before it scrolls."""

COLLAPSE = "collapse"
RAW = "raw"
PRETTY = "pretty"
_RULE = 3.0
_ROUNDING = 5.0
_PADDING = (10.0, 6.0)
_SPACING = (8.0, 2.0)


def _ink(name: str) -> Color:
    """A span's ink as a block draws it: a role's, at 4.5:1 on the terminal ground."""
    if name == "text":
        return P.terminal_text
    if name == "dim":
        return P.terminal_dim
    role = {
        "add": P.diff_add,
        "del": P.diff_remove,
        "ctx": P.diff_context,
        "accent": P.accent,
        "link": P.accent,
        "ok": P.ok,
        "warn": P.warn,
        "danger": P.danger,
    }[name]
    return terminal_ink(role)


def link_inks() -> LinkInks:
    """
    The inks of a link inside a block (``widgets.link``): the accent as the block
    draws its links (``_ink("link")``), on the terminal ground, moving toward the
    block's text, with the block's dim ink for a disabled one.
    """
    return theme_link_inks(_ink("link"), (P.terminal_bg,), P.terminal_text, P.terminal_dim)


def _affordance(more: str) -> bool:
    """
    The block's footer: what is left out, in the block's dim ink, then ``show
    all`` as a link, on the id the button it replaced had (``more`` and
    ``##more``). One text line, on that line's baseline.
    """
    from . import widgets

    said = more.removeprefix(SHOW_ALL).removeprefix(" · ")
    if said:
        imgui.text_colored(P.terminal_dim.vec4, f"{said} ·")
        imgui.same_line()
    return widgets.link(SHOW_ALL, inks=link_inks(), ident=f"{more}##more")


@dataclass(frozen=True, slots=True)
class Faces:
    """
    The faces a block is drawn in, as context managers that push them: the code
    face, the prose face, and the prose face at caption size. The caller's, so
    the log's typeset faces are used where the library has them and the UI
    font where it has not.
    """

    mono: Callable[[], Any]
    prose: Callable[[], Any]
    caption: Callable[[], Any]


_HANG_ROOM = 1.0 / 3.0
"""
The least of the block's width a row's last span is broken into beside the spans
before it; with less room left on the line, it starts the next line instead.
"""


def _flow(faces: Faces, spans: Sequence[tuple[str, Color, str]], wrap: bool = True) -> None:
    """
    Spans one after another, each in its face and ink, as one group.

    Without ``wrap``, on one line however long. With it, nothing runs past the
    window's right edge: a span starts the next line where it does not fit the
    rest of this one, and is broken by ImGui at the edge where it is wider than
    a line. The last span is broken beside the spans before it where at least
    ``_HANG_ROOM`` of the width is left, so a row's text hangs under its own
    first line, past a line number or a location. ImGui breaks at a space or
    after punctuation, and anywhere in a run with neither.
    """
    imgui.begin_group()
    right = imgui.get_cursor_screen_pos().x + imgui.get_content_region_avail().x
    width = imgui.get_content_region_avail().x
    single = True
    for n, (face, colour, text) in enumerate(spans):
        with getattr(faces, face)():
            if n:
                end = imgui.get_item_rect_max().x
                room = right - end
                fits = imgui.calc_text_size(text).x <= room
                hangs = n == len(spans) - 1 and room >= width * _HANG_ROOM
                if not wrap or (single and (fits or hangs)):
                    imgui.same_line(0.0, 0.0)
            if wrap:
                imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(colour.vec4, text)
            if wrap:
                imgui.pop_text_wrap_pos()
                single = imgui.get_item_rect_size().y < 1.5 * imgui.get_text_line_height()
    imgui.end_group()


def _row(faces: Faces, row: Row, wrap: bool = True) -> None:
    """
    One row of spans, broken to the window where ``wrap`` (``_flow``). A ``tip``
    span is not drawn: it underlines the row in its ink, and is the row's tooltip.
    """
    drawn = [(face, _ink(ink), text) for face, ink, text in row if face != "tip"]
    tip = next((span for span in row if span[0] == "tip"), None)
    _flow(faces, drawn, wrap)
    if tip is not None:
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        imgui.get_window_draw_list().add_line(
            imgui.ImVec2(low.x, high.y), imgui.ImVec2(high.x, high.y), _ink(tip[1]).u32, 1.0
        )
        imgui.set_item_tooltip(tip[2])


Select = tuple[Any, Hashable]
"""
Where a block's rows are set selectable: the ``typeset.ViewCache`` that holds
their views and the block's key in it (``draw``).
"""


def _selectable(row: Row) -> bool:
    """
    Whether a row can be one of the library's: every span of it in the code face.
    A row with a ``tip`` is a link with a tooltip, and a prose row wraps.
    """
    return bool(row) and all(face == "mono" for face, _, _ in row)


def _inked(row: Row) -> tuple[str, tuple[tuple[int, int, Color], ...]]:
    """A row as ``typeset.views.rows`` takes it: its text, and each span's ink over it."""
    inks = []
    at = 0
    for _, ink, text in row:
        if text:
            inks.append((at, at + len(text), _ink(ink)))
        at += len(text)
    return "".join(text for _, _, text in row), tuple(inks)


def _rows(faces: Faces, rows: Sequence[Row], select: Select | None, part: str) -> None:
    """
    ``rows`` one under another. With ``select``, each run of consecutive rows in
    the code face is one view of the library's, selectable across its rows,
    where the library will set it (``typeset.views.rows``); every other row, and
    a run the library declines, is ImGui's, as without it.
    """
    from .typeset import views

    if select is None:
        for row in rows:
            _row(faces, row)
        return
    cache, key = select
    run: list[Row] = []
    runs = 0

    def flush() -> None:
        nonlocal runs
        if not run:
            return
        given = tuple(_inked(row) for row in run)
        if not views.rows(cache, (key, part, runs), given, wrap=True):
            for row in run:
                _row(faces, row)
        runs += 1
        run.clear()

    for row in rows:
        if _selectable(row):
            run.append(row)
            continue
        flush()
        _row(faces, row)
    flush()


def _caption(faces: Faces, spans: Sequence[Span]) -> None:
    """
    The caption's spans with `` · `` between them, broken to the block (``_flow``):
    a separator ends its line, and the span after it starts the next.
    """
    drawn: list[tuple[str, Color, str]] = []
    for n, (face, ink, text) in enumerate(spans):
        if n:
            drawn.append((face, P.terminal_dim, " · "))
        drawn.append((face, _ink(ink), text))
    _flow(faces, drawn)


def _rule() -> None:
    """A thin rule across the block between its head and its body, in the border ink."""
    at = imgui.get_cursor_screen_pos()
    wide = imgui.get_content_region_avail().x
    imgui.get_window_draw_list().add_line(
        imgui.ImVec2(at.x, at.y + 2.0), imgui.ImVec2(at.x + wide, at.y + 2.0), P.border.u32, 1.0
    )
    imgui.dummy(imgui.ImVec2(0.0, 5.0))


def _viewer(faces: Faces, rows: Sequence[Row], mark: Mark | None = None) -> None:
    """
    Every row in a well of its own, ``VIEWER_ROWS`` tall at most, scrolling both
    ways, and drawn through a clipper: only the rows in sight are handed over.
    ``mark``'s row is marked, and scrolled to where it asks.
    """
    with faces.mono():
        pitch = imgui.get_text_line_height_with_spacing()
    tall = min(len(rows), VIEWER_ROWS) * pitch + imgui.get_style().scrollbar_size
    imgui.begin_child(
        "##viewer", imgui.ImVec2(0.0, tall), 0, imgui.WindowFlags_.horizontal_scrollbar.value
    )
    if mark is not None and mark.reveal and mark.row is not None:
        imgui.set_scroll_y(max(0.0, mark.row * pitch - tall / 3.0))
    clipper = imgui.ListClipper()
    clipper.begin(len(rows), pitch)
    if mark is not None and mark.row is not None:
        clipper.include_item_by_index(mark.row)
    while clipper.step():
        for index in range(clipper.display_start, clipper.display_end):
            _row(faces, rows[index], wrap=False)
            if mark is not None and index == mark.row:
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                right = imgui.get_window_pos().x + imgui.get_window_size().x
                imgui.get_window_draw_list().add_rect_filled(
                    low, imgui.ImVec2(right, high.y), mark.ink
                )
    clipper.end()
    imgui.end_child()


@dataclass(frozen=True, slots=True)
class Mark:
    """
    A find's mark on a block: ``ink`` (an ImU32) outlines the block, and fills
    the viewer row ``row`` where there is one; ``reveal`` scrolls the viewer to
    that row this frame.
    """

    ink: int
    row: int | None = None
    reveal: bool = False


def draw(
    block: Layout,
    *,
    key: str,
    faces: Faces,
    expanded: bool = False,
    viewer: Callable[[], Sequence[Row]] | None = None,
    mark: Mark | None = None,
    select: Select | None = None,
    raw: bool = False,
    on_raw: Callable[[], None] | None = None,
) -> bool:
    """
    One block at the cursor, as one item: a child the width of the window and as
    tall as what it holds. ``expanded`` draws the viewer (``viewer()``'s rows) in
    place of the body. ``mark`` is a find's (``Mark``). Returns whether the
    affordance was pressed this frame: the caller keeps what is expanded.

    A block with a raw state (``Layout.raw``) has one link beside ``collapse``
    above the viewer: ``raw``, or ``pretty`` where ``raw`` is the state the
    caller drew the viewer's rows in. ``on_raw`` is called on the frame it is
    pressed, and the caller keeps the state.

    ``select`` sets the head's and the body's rows in the code face as the
    library's, so a drag selects them (``_rows``). The caller gives it only
    where the library draws and sets the code face at the size ``faces.mono``
    pushes. The caption, the footer, the viewer and every other row are ImGui's.
    """
    from . import widgets

    outline = P.terminal_outline
    imgui.push_id(key)
    imgui.push_style_color(imgui.Col_.child_bg, P.terminal_bg.vec4)
    imgui.push_style_color(imgui.Col_.border, P.border.vec4)
    imgui.push_style_var(imgui.StyleVar_.child_rounding, _ROUNDING)
    imgui.push_style_var(imgui.StyleVar_.child_border_size, 1.0 if outline else 0.0)
    imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(*_PADDING))
    flags = imgui.ChildFlags_.always_use_window_padding | imgui.ChildFlags_.auto_resize_y
    if outline:
        flags |= imgui.ChildFlags_.borders
    pressed = False
    imgui.begin_child("##tool", imgui.ImVec2(0.0, 0.0), flags)
    # Inside the block only: the block itself is spaced from what follows it as
    # every item of the log is.
    imgui.push_style_var(imgui.StyleVar_.item_spacing, imgui.ImVec2(*_SPACING))
    try:
        if block.state is State.ERROR:
            low = imgui.get_window_pos()
            high = imgui.ImVec2(low.x + _RULE, low.y + imgui.get_window_height())
            imgui.get_window_draw_list().add_rect_filled(low, high, P.danger.u32, _ROUNDING)
        _caption(faces, block.caption)
        _rows(faces, block.head, select, "head")
        if block.body or block.more:
            _rule()
        if expanded and viewer is not None:
            pressed = widgets.link(COLLAPSE, inks=link_inks(), ident=f"{COLLAPSE}##more")
            if block.raw and on_raw is not None:
                imgui.same_line()
                imgui.text_colored(P.terminal_dim.vec4, "·")
                imgui.same_line()
                if widgets.link(PRETTY if raw else RAW, inks=link_inks(), ident=f"{RAW}##raw"):
                    on_raw()
            _viewer(faces, viewer(), mark)
        else:
            if block.more and block.tail:
                pressed = _affordance(block.more)
            _rows(faces, block.body, select, "body")
            if block.more and not block.tail:
                pressed = _affordance(block.more)
    finally:
        imgui.pop_style_var()
        imgui.end_child()
        imgui.pop_style_var(3)
        imgui.pop_style_color(2)
        imgui.pop_id()
    if mark is not None:
        imgui.get_window_draw_list().add_rect(
            imgui.get_item_rect_min(), imgui.get_item_rect_max(), mark.ink, _ROUNDING, 2.0
        )
    return pressed
