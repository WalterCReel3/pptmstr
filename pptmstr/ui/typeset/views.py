"""
What a pane holds between frames, and the calls that set text at the cursor.

``ViewCache`` is the holder: one per pane, keyed by what is shown, pruned by the
pane with the keys still live. **The panes hold the views**; there is no table
in this package keyed by approval or node.

``markdown``, ``document`` and ``plain`` draw at the cursor and return the
height they claimed; ``rows`` draws literal rows in inks of the caller's.
``stream`` answers markdown still arriving, which a pane appends to and draws
(``Stream``). ``label`` and ``font`` are for a native
ImGui line in a typeset face.

## Who draws what

**Markdown is the library's.** Each run of consecutive markdown parts is one
``imscribe.TypesetView``: one selection, one layout, one draw that culls to the
window. A part is read by the library's own reader (``imscribe.parse_markdown``)
with the theme of its ``demote``, and the blocks of the run are handed to the
view together, so parts of different heading levels share a view.

**Text that is not markdown is ImGui's**, in the chrome's font at the role's
pixel height: a literal, wrapped or exact part, and ``plain()``. What it costs:
such a part is an ImGui text item, so a selection stops at its edges and it is
not copied with the markdown around it; ``Kind.WRAPPED`` and
``Kind.WRAPPED_EXACT`` are both ImGui's wrap, which keeps every character and
breaks at a space where the line has one. ``Kind.WRAPPED`` stays that
everywhere; ``Kind.WRAPPED_EXACT`` is the library's where a caller asks, below.

**Except a literal part whose caller asks** (``document(literal=True)``,
``plain(literal=True)``) **and that ``literal_unfit`` finds nothing against**:
that is a view of the library's of its own, holding one host code block
(``MarkdownCode``) of the part's text in ``themes.literal_style``, made as
``gate.literal_view`` makes one (a ``Kind.LITERAL`` part's code runs on and the
window scrolls to it; a ``Kind.WRAPPED_EXACT`` part's is broken to the measure,
at a space where the line has one and anywhere else, a continuation hung
1.5 em and every run of spaces kept; every line one height under the last).
Nothing in it is read as markdown and a copy of it is its text, without the
breaks the window made. It is asked for by the log's tool calls, results
and errors and by DETAIL's error, and **by no approval surface**: an
approval's arguments are literal parts of the same roles, and they stay
ImGui's until every hold on an approve is shown on this path as well
(``tests/test_typeset_literal.py`` reads the callers).

**Rows a caller inks itself** (``rows``) are a view of the same kind, a
host code block a row: the log's tool blocks hand over the rows they draw in
the code face, each span in its own ink, and the view stands where ImGui's
lines of them stood, so a block looks as it did and its rows are selected and
copied as the library's.

So ``document`` is one view only where every part is markdown.
``ViewCache.views(key)`` has every view of a key, in order.

**A click on a link in a markdown view is followed** by the caller's
``on_link`` or, where it passed none, the one the app installed
(``follow_links``), in settled documents and streams alike; a link the app's
policy refuses says why in a tooltip. A literal view and a view of rows have no
handler, so nothing in them is clickable.

**A part its caller draws** (``Hosted``) is drawn by the ``host`` handed to
``document``, where it falls among the others: the log's tool blocks, which are
ImGui widgets, scroll in one window with the runs the library sets. A host that
does not draw one, and every one with no host, is set as the literal part it
also is, by ImGui. Nothing of it is the library's: it is not searched or selected.
A part that is the host's alone (``HostOnly``) has no text: it is asked though
empty, and where it is not drawn it takes no room.

**A fenced diff in a settled document is the library's diff view where a diff
is** (``diffs.adopted``) **and the fence is an honest one** (``diffs.fence_diff``):
hosted in its document's view by the library's diff fences (``_Fences``), at
the diff role's size, with its header lines set above it as code because a
header row of the view is cut at the view's edge. Everywhere else a fence is
the code of its document under its info string. **An open stream does not
host one**: whether a fence still arriving is an honest diff changes with each
line of it, and a block that turned from code into a diff view and back under a
reader is worse than one that is code until its turn settles. **A closed
stream does** (``Stream._ink``): its text has ended, so the session pane's last
run, which stays a stream after its turn ends, draws a diff fence as DETAIL's
settled document of the same text does.

**A ```` ```mermaid ```` fence is a figure once it has settled**
(``figure_host``): in a settled document, and in a stream once the stream has
committed the fence or closed, open or not (``_Captioned``). Until then it is code.
One where merman is not installed stays code, under a line in the warn ink saying
why. A ```` ```svg ```` fence is code, as any language outside ``figures.fences``
is. Both kinds of
hosting go through one dispatcher (``_Hosts``), which the diff rule above still
governs for diffs. A figure's pixels arrive frames after it is first drawn,
from a render process (``figures.render``): the one thing here built over more
than one frame, and its height does not wait for them.

**A ```` ```math ```` fence is a display formula once it has settled**, by the same
rule (``settles_rendered``): its body alone is read with mathematics on, in the
theme of its part or stream, and spliced in where the fence was as a block of the
document, selected and laid out with the prose (``_formula_block``). Nothing else
is ever read with mathematics on, so ``$`` in prose is text. The library is asked
first whether it will set the formula (``gate.formula``), and one it refuses stays
code under a line in the warn ink saying why; one it refuses in a view all the
same is caught after the draw and made code the same way (``_formulas_refused``),
so one formula never takes its entry off the library. A copy gives the fence as
written (``_formula_copy``).

**A formula is set at twice its text's size, stepped down to fit**
(``formula_scale``): no wider than the measure, no taller than
``FORMULA_LINES`` lines of its theme, and never smaller than its text's size.
The scale is a run's (``RunDescription.scale``), so the body text around it is
untouched and it follows the operator's size setting. It is chosen when the
blocks are handed to a view, at the measure of the draw (``_sized``), and asked
of the library at that scale; one refused there is set at 1. A draw at another
measure hands the blocks again only when a scale changes (``_draw``,
``_Captioned.revision``), and nothing is read again. **A formula wider than the
measure at 1 runs past it**: the library never breaks a display formula, so the
window is told how far it reaches (``_reach``) and scrolls sideways to it, as
to a long line of code. **A formula has space above and below it that grows with
its scale** (``formula_style``), a field of its block's style, so its height is
known before it is drawn; no other block's style is touched.

## When the library stops

A view can raise ``imscribe.TypesetUnavailable`` from inside its draw, with the
pane already in its typeset branch. Every call here catches it, says the reason
at the cursor in the pane's own text, returns the height of what it drew, and
tells the gate (``gate.stopped``). ``enabled()`` answers as it did for the rest
of that frame, so a pane that asks it more than once does not change branch
half way down, and is false from the next: the pane is back on its own
renderer.

**Whatever else a call into the library raises is the library stopping too**
(``gate.into_library``): each such call is made inside one of the ``with`` blocks
named at the top of this module, and the stop holds for every pane in the process.
**pptmstr's own code that runs inside one catches what it raises at its own edge**
and lets nothing out but ``TypesetUnavailable``: the link handler the library calls
back from its draw (``_Followed``), the captioned stream's blocks (``_Captioned``),
the copy (``_formula_copy``), the guard after a draw (``_formulas_refused``) and
the formula's pre-check (``gate.formula``). Each logs the exception as pptmstr's
defect (``gate.own_defect``) and gives a lesser answer for its own text alone. The
rule is whose code raised: a call into the library made from inside such a callback
(the copy's reads of the view, the pre-check's native calls) is wrapped in its own
``with`` block, and a failure there stops the library. What pptmstr's code raises
outside every such block is a defect and is not caught.

## When the library sets less than it was handed

It does that without raising (``gate`` has what was measured): a view's
``draw`` answers false, or the library notes an edit it cut and the draw
answers true. Either way some of the text is on no screen, and on an approval
surface that is text the recipient reads and the approver does not. So a draw
under a key is read both ways (``_short``), and where either says so:

- that frame the key reports every line unset, with a sentence under what was
  drawn, so no decision is offered over it;
- from the next frame **that key's parts are ImGui's, as written**, under one
  line saying why, in the chrome's font and wrapped to the measure: every
  character is then on screen and nothing is reported unset. Markdown is not
  rendered there; its source is what is read.

One key and not the library: a table of 1,100 columns in one agent's message
is no reason to take typeset text from every pane. The parts are asked of the
library again when they change. A stream has no such fallback: it reports its
lines unset and says so for as long as it is drawn, and what it holds is set
again as a document when its turn settles.

**What a caller that decides on the text is told** (``ViewCache.unbuilt``):
the lines the last draw did not set. Zero for anything drawn whole, and all of
them when the library stopped under it or set less than all of it, because
what is on screen then is not the text.

## Nothing is built over more than one frame

A text is read and laid out in the call that first draws it, and a stream
reads what arrived in the draw after it arrived. Timed in pptmstr on
2026-10-12 (``profile_seam.py``, in git history at ``5a547fb``, tabled in
``HANDOFF-advtext.md``: headless, no rasteriser, load average
0.4, the library's ``demo/sample.md`` repeated, a 700 px window):

- settled markdown, first draw: 15.5 ms for 400 lines and 65.9 ms for 2,000;
  a frame after it 0.09 ms at either length; the first frame at another width
  1.5 ms and 6.7 ms;
- a reply arriving 40 characters a frame, every frame reading the open tail
  again: a median of 0.70 ms and a 95th percentile of 1.17 ms with up to 400
  lines held, 1.86 and 3.09 ms with up to 2,000; no frame of the first run and
  one of 2,638 of the second (37 ms, 400 characters a frame) was over 16.6 ms.

So there is no budget, no piece and no pacing here: the machinery that spread
a long text over frames answered a core whose layout was a second for 2,000
lines, and each of its pieces was a frame in which a pane showed less than it
had been handed. What is left of that question is the first draw of a very
long text, linear in its length and paid once, which a pane with no bound of
its own on what it hands over pays in one frame (DETAIL asks first, past
``review.SETTLED_LINES``; the log bounds what one frame takes in,
``transcript_pane._TYPESET_WINDOW``).

## What a frame costs when nothing moved

A view that is drawn is a call into the library whether or not any of it is in
the window: the library culls its glyphs, and the call, the hit test and the
keys are still paid. Measured in pptmstr on 2026-10-12 (``scripts/bench_panes.py
--typeset on --only views``, four runs: headless, load average 3 to 10): 400
views in one window, a pane's worth of them in sight, are 11 to 17 ms a frame
with nothing new, 0.03 to 0.04 ms a view. A pane of a few views does not notice.
The log is a view for every markdown run, so
``widgets.virtual_rows`` draws only the documents in its window, and a find reads
the rest (``ViewCache.read``).
"""

from __future__ import annotations

import math
import time
import unicodedata
import weakref
from collections.abc import Callable, Collection, Hashable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from ... import theme as ui_theme
from ...figures import fences
from ...localfiles import LinkContext, parse
from ...localfiles_shell import Fact
from ...log import LOG
from ...theme import Color
from . import gate, roles, syntax, themes
from .parts import Kind, Part
from .roles import Role, Slot, Weight

if TYPE_CHECKING:
    from ...figures.render import Fonts

_MIN_WIDTH_PX = 80.0
"""
The narrowest measure a view is given; the library's own floor.
"""

_READING = gate.into_library("reading markdown")
_MAKING = gate.into_library("making a view")
_HANDING = gate.into_library("handing a view its text")
_INKING = gate.into_library("inking a view")
_DRAWING = gate.into_library("drawing a view")
_ASKING = gate.into_library("asking a view about its text")
"""
Where this module calls into the library while a pane draws (``gate.into_library``).
Around the calls and nothing else.
"""

_NOT_ALL_SET = "could not set something in view as it was asked to"
"""
What is said of a draw that answered false with no note from the library: its
own words for that answer.
"""

_RAW_STREAM = "typeset: pptmstr could not read this reply's fences, so they are drawn as code"
"""
What is said under a stream whose captioning raised (``_Captioned.raw``).
"""


@dataclass(frozen=True, slots=True, eq=False)
class _Followed:
    """
    The app's link handler as a view is given it: what it raises is logged here,
    and the view's draw goes on.

    The library calls ``on_link`` inside its draw, which pptmstr makes inside
    ``_DRAWING``, so an exception that left it would be read as the library
    stopping and would take typeset text off every pane. The handler is
    pptmstr's own code, and its failure is not the library's.
    """

    handler: Callable[[str], object]
    refusal: Callable[[str], str | None] | None
    # What the tooltip under a link says, or None for none, where it is more than a
    # refusal's reason: a view of one session's words says "checking...", the path
    # a link resolves to, or why it is not opened (``_local_followed``).
    hint: Callable[[str], str | None] | None = None

    def __call__(self, destination: str) -> None:
        try:
            self.handler(destination)
        except Exception as exc:  # noqa: BLE001 -- see the class docstring
            said = " ".join(f"{type(exc).__name__}: {exc}".split())
            LOG.error("link", f"the link handler raised on {destination[:200]!r}: {said}")


_FOLLOW: _Followed | None = None
"""
What a click on a link in a markdown view calls when its caller handed no
``on_link``: the app's policy, installed once at start-up (``follow_links``).
"""


def follow_links(
    handler: Callable[[str], object] | None,
    *,
    refusal: Callable[[str], str | None] | None = None,
) -> None:
    """
    Make ``handler`` what every markdown view calls with a clicked link's
    destination, wherever its caller passed no ``on_link`` of its own: settled
    documents, ``markdown`` and streams alike. ``None`` makes links inert again.

    One handler for the process and not an argument at each call site: whether a
    click opens an address is the app's decision, and a pane that forgot to pass
    one would be the one pane whose links did nothing. An explicit ``on_link``
    still wins. A literal view never has one (``_literal_segment``, ``rows``).

    ``refusal`` answers why a destination would not be followed, or None. A link
    under the mouse that it refuses says why in a tooltip, since the library draws
    every link alike once a view has a handler, followable or not.

    **What the handler raises is logged and goes no further** (``_Followed``): it
    runs inside the library's draw, where an exception is the library stopping.

    A link is drawn in the palette's link ink only in a view that has a handler
    when it is made: the library's view makes the converter that inks links in its
    constructor, so a view is handed its handler there. So a change of handler
    moves the epoch (``roles.moved``) and every view is made again at its next
    draw, as at a change of face; installed before the loop, as the app does, that
    is no view at all.
    """
    global _FOLLOW
    if _FOLLOW is None and handler is None:
        return
    if _FOLLOW is not None and _FOLLOW.handler is handler and _FOLLOW.refusal is refusal:
        return
    _FOLLOW = None if handler is None else _Followed(handler, refusal)
    _LOCAL_FOLLOWED.clear()
    roles.moved()


class LocalSeam(Protocol):
    """
    What the seam asks of the local-file shell (``localfiles_shell.LocalFiles``): memory
    and a queue, never the disk, because every one of these is asked on the frame thread.
    """

    @property
    def version(self) -> int: ...

    def peek(self, destination: str, context: LinkContext) -> Fact | None: ...

    def request(self, destination: str, context: LinkContext) -> bool: ...

    def hover(self, destination: str, context: LinkContext) -> str | None: ...


@dataclass(frozen=True, slots=True, eq=False)
class _Local:
    files: LocalSeam
    click: Callable[[str, LinkContext], object]


_LOCAL: _Local | None = None
"""
The local-file shell the app installed (``follow_local_links``), and what a click on a
link that names a local file calls. None, and every local destination is refused as
``links.followable`` refuses it.
"""

_LOCAL_FOLLOWED: dict[LinkContext, _Followed] = {}
"""
The handler of each context's views, made once (``_local_followed``) and dropped when
either installed handler changes, so a view's ``on_link`` is one object across frames.
"""

_LOCAL_FOLLOWED_MAX = 64


def follow_local_links(
    files: LocalSeam | None, *, click: Callable[[str, LinkContext], object] | None = None
) -> None:
    """
    Make links to local files live in a view that is handed a ``LinkContext`` (the
    ``links=`` of ``document``, ``markdown`` and ``stream``): ``files`` answers what is
    known of a destination and what a tooltip says, and ``click`` is called, with the
    destination and the view's context, for a click on one. The app installs it once
    beside ``follow_links``. ``None`` turns it off: a view with a context is then a view
    with none.

    A view with no context behaves as it always did, whatever is installed here.
    """
    global _LOCAL
    _LOCAL = None if files is None or click is None else _Local(files, click)
    _LOCAL_FOLLOWED.clear()


def _local_followed(context: LinkContext) -> _Followed | None:
    """
    The handler of a view that is one session's words: a click on a destination the
    local gate claims (``localfiles.parse``: a ``file:`` address, a path, a path with a
    line) goes to it and to nothing else, and one it does not claim goes where every
    view's goes (``_FOLLOW``). The tooltip likewise: the local gate's for what it
    claims, ``links.followable``'s reason for what it does not.

    **A claimed destination never reaches ``links.follow``**, a refused one included:
    the gate answers it. ``links.followable`` stays what refuses ``file:`` and a path
    for every view that has no context.
    """
    local, base = _LOCAL, _FOLLOW
    if local is None:
        return base
    made = _LOCAL_FOLLOWED.get(context)
    if made is not None:
        return made

    def handler(destination: str) -> None:
        if parse(destination) is not None:
            local.click(destination, context)
        elif base is not None:
            base.handler(destination)

    def hint(destination: str) -> str | None:
        said = local.files.hover(destination, context)
        if said is not None or base is None or base.refusal is None:
            return said
        reason = base.refusal(destination)
        return None if reason is None else f"not opened: {reason}"

    if len(_LOCAL_FOLLOWED) >= _LOCAL_FOLLOWED_MAX:
        _LOCAL_FOLLOWED.clear()
    made = _LOCAL_FOLLOWED[context] = _Followed(
        handler, None if base is None else base.refusal, hint
    )
    return made


def _handler_for(
    on_link: Callable[[str], None] | None, links: LinkContext | None = None
) -> Callable[[str], None] | None:
    """
    The handler a markdown view is given: its caller's, else its session's when it was
    handed a context, else the process's.
    """
    if on_link is not None:
        return on_link
    if links is not None:
        return _local_followed(links)
    return _FOLLOW


@dataclass(frozen=True, slots=True)
class Hosted(Part):
    """
    A part of a ``document`` its caller draws: ``document``'s ``host`` is asked to,
    where the part falls among the others, with the part's index and the part.

    It is a ``Kind.LITERAL`` part as well, and its text is what a copy of the
    document and ``ViewCache.texts`` give for it, and what is drawn, by ImGui,
    where the host does not draw it. A subclass and not a ``Kind``, because the
    seam reads nothing of it: its kind is the one its text is set as when the
    host declines.
    """


@dataclass(frozen=True, slots=True)
class HostOnly(Hosted):
    """
    A ``Hosted`` part with nothing to set: what is there is the host's to draw
    each frame, and nothing of it is the document's text. Its text is empty, so
    a copy and ``ViewCache.texts`` give nothing for it. It is handed to the host
    though it is empty, as no other blank part is, and a host that declines it,
    or a document with no host, gives it no room.
    """

    text: str = ""
    kind: Kind = Kind.LITERAL


Host = Callable[[int, Part], bool | None]
"""
What draws a ``Hosted`` part at the cursor, handed the part's index in the
document and the part. It answers true when it drew **one item** (a group or a
child), ``None`` when the part is to take no room at all, and false when it
drew nothing and the part is to be set as written.
"""


@dataclass
class _Segment:
    """
    What one draw makes of consecutive parts: a view of a run of markdown parts,
    or one part ImGui draws.
    """

    # Indices into the entry's parts.
    parts: tuple[int, ...]
    # The library's view, or ``None`` for a part ImGui draws.
    view: Any = None
    # For each block of the view, the index of the part it came from.
    owner: tuple[int, ...] = ()
    # For a fenced block set with its info string as its first line: how many
    # characters of the block's text that line is.
    captions: dict[int, int] = field(default_factory=dict)
    # For a block of lines set above a hosted diff: how many characters of its
    # text are warnings, drawn in the warn ink (``_Warned``).
    warned: dict[int, int] = field(default_factory=dict)
    # How far right the view's text reaches from its left edge, and the view's
    # revision and the measure that was worked out for.
    reach: tuple[int, float, float] | None = None
    # For a ``rows`` view broken to the measure: how many lines its blocks were
    # broken into past their first, and the revision and measure that was at.
    continued: tuple[int, float, int] | None = None
    # Where the last draw put it, top and bottom, in pixels down the screen.
    band: tuple[float, float] = (0.0, 0.0)
    # What the view's last draw answered: false when something in view could
    # not be set as asked.
    whole: bool = True
    # Whether the view is of one literal part, set as a host's code block.
    literal: bool = False
    # Whether the part is a ``Hosted`` one, drawn by the caller's host.
    hosted: bool = False


@dataclass
class _Entry:
    """
    What is held under one key: the parts last given, and what draws them.
    """

    kind: str
    epoch: int
    # The parts as the caller gave them (identity is proof nothing changed), and
    # as a tuple of our own.
    token: object = None
    parts: tuple[Part, ...] = ()
    segments: list[_Segment] = field(default_factory=list)
    # A markdown part's blocks, by its text, its demotion, whether its fenced
    # diffs were dressed for a diff view and whether it has an ink of its own:
    # a part that only changed its ink for another is not read again.
    read: dict[tuple[str, int, bool, bool], tuple[Any, ...]] = field(default_factory=dict)
    # The pptmstr palette the parts' inks were resolved in.
    inked: object = None
    # The blocks left plain when they were last inked, the frame's lexing
    # being spent (``_Lexing``): each one's segment and its block's index.
    pending: list[tuple[_Segment, int]] = field(default_factory=list)
    # The height claimed when it was last drawn, and the frame that was.
    height: float | None = None
    frame: int = -1
    # Under a cap: how tall the content was when it was last drawn inside its
    # child, and the measure that was at. ``None`` until it has been drawn.
    natural: tuple[float, float] | None = None
    # Whether each markdown part has a view of its own (``document``).
    apart: bool = False
    # Whether a literal part may be set by the library (``document``).
    literal: bool = False
    # Whether the call draws everything in one ink (``markdown``'s ``ink``): no
    # fence is then coloured by token or told it is too long to be.
    bare: bool = False
    # Source lines handed over that the last draw did not put on screen: all of
    # them when the library stopped inside it or set less than all of them,
    # none otherwise.
    missing: int = 0
    # Why the parts are ImGui's and not the library's: what the library said
    # when it set less than it was handed. ``None`` while they are the library's.
    unset: str | None = None
    # The parts as ImGui draws them then: markdown as its source.
    written: tuple[Part, ...] = ()
    # The measure the views' formulas were sized for, what each is sized by
    # (``_fits``), and the scales that gave (``_scales``): a draw at another
    # measure sizes them again only where a scale changes (``_refit``).
    measure: float | None = None
    fits: tuple[tuple[float, float, float], ...] = ()
    scales: tuple[float, ...] = ()
    # For the kind ``stream``: the ``Stream`` a pane appends to.
    stream: Stream | None = None
    # Whose words the parts are, when links to their files are live (``links=``): the
    # context they were read with. What each read of a destination made of it, which
    # a fact can change (``gate.LocalReading``), the version of the facts it was read
    # at, and when it is next worth asking again for a fact that has expired.
    links: LinkContext | None = None
    wanted: dict[tuple[bool, str], bool] = field(default_factory=dict)
    facts_at: int = -1
    facts_due: float = 0.0
    # For the kind ``diff``: the library's model of what was last handed over,
    # and the model ``diffs.unfit`` was last asked of, with what was read of
    # it then: the lines said above the view (``diffs.above``), and the
    # sentence naming what its rows hold that cannot be seen.
    model: Any = None
    scanned: Any = None
    said: tuple[tuple[str, bool], ...] = ()
    hidden: str | None = None

    @property
    def view(self) -> Any:
        for segment in self.segments:
            if segment.view is not None:
                return segment.view
        return None


class ViewCache:
    """
    The views one pane holds between frames, by a key of the pane's choosing.

    Imperative shell, like ``review.ReviewState``: presentation state the store does
    not own. One per pane. A key is anything hashable that names *what is shown* --
    an approval id, ``(node, "deliverable")`` -- and the pane prunes with the set of
    keys still live, the way ``ReviewState.prune`` does.
    """

    def __init__(self) -> None:
        self._entries: dict[Hashable, _Entry] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def keys(self) -> tuple[Hashable, ...]:
        return tuple(self._entries)

    def prune(self, live: Collection[Hashable]) -> None:
        """
        Drop every view whose key is not in ``live``.
        """
        for stale in [key for key in self._entries if key not in live]:
            del self._entries[stale]

    def drop(self, key: Hashable) -> None:
        self._entries.pop(key, None)

    def clear(self) -> None:
        self._entries.clear()

    def read(
        self, key: Hashable, parts: tuple[Part, ...], *, apart: bool = False, literal: bool = False
    ) -> None:
        """
        Make the views of ``document`` for ``parts`` under ``key`` and draw nothing, for
        a find to read before the first draw. A key already holding them is left as it is.
        """
        from imscribe import TypesetUnavailable

        try:
            held = self._held(key, "document")
            _take(held, parts, None, apart, literal, False, held.links)
        except TypesetUnavailable as stopped:
            gate.stopped(stopped)

    def view(self, key: Hashable) -> Any:
        """
        The library's own view object for a key, or ``None``: the first one, where
        a key's parts took more than one (``views``).
        """
        entry = self._entries.get(key)
        return None if entry is None else entry.view

    def views(self, key: Hashable) -> tuple[Any, ...]:
        """
        Every view of the library's a key holds, in the order drawn. Text ImGui
        draws has none.
        """
        entry = self._entries.get(key)
        if entry is None:
            return ()
        return tuple(segment.view for segment in entry.segments if segment.view is not None)

    def texts(self, key: Hashable) -> tuple[str, ...]:
        """
        The text under a key as it was handed over to be drawn, in order: each
        block of a view as the library has it, and each part ImGui draws whole.
        """
        entry = self._entries.get(key)
        if entry is None:
            return ()
        out: list[str] = []
        for segment in entry.segments:
            if segment.view is None:
                out.append(entry.parts[segment.parts[0]].text)
            else:
                out += segment.view.texts
        return tuple(out)

    def height(self, key: Hashable) -> float | None:
        """
        The height the view claimed when it was last drawn, or ``None``.
        """
        entry = self._entries.get(key)
        return None if entry is None else entry.height

    def unbuilt(self, key: Hashable) -> int | None:
        """
        How many source lines under a key the last draw did not set, or ``None``
        for no view.

        Text is read and laid out in the call that draws it, so this is zero
        for anything that was drawn whole. It is every line of the text when
        the library stopped inside that draw, and when it set less than it was
        handed (the module docstring): what is on screen then is not the text,
        and a caller that offers a decision on the text (``review.withheld``)
        must not offer it.
        """
        entry = self._entries.get(key)
        return None if entry is None else entry.missing

    def part_at(self, key: Hashable, block: int, view: Any = None) -> int | None:
        """
        Which part of a ``document`` a block of one of its views came from, or
        ``None``. ``view`` says which view the block is of; left out, the first.
        """
        entry = self._entries.get(key)
        if entry is None:
            return None
        for segment in entry.segments:
            if segment.view is None or (view is not None and segment.view is not view):
                continue
            return segment.owner[block] if 0 <= block < len(segment.owner) else None
        return None

    def pointed(self, key: Hashable) -> tuple[int, str] | None:
        """
        What of a key is under the mouse, as it was drawn this frame: the index
        of the part and the text of the block of it, or ``None`` between blocks
        and for a key not drawn. A part ImGui draws is one block, the whole
        width of the window; a stream is part 0.

        A fenced block's text is its code, without the info string the seam
        sets over it. Ask inside the window the key was drawn in, and only when
        that window is hovered: a part ImGui draws is found by where it is, and
        nothing here knows what is in front of it.

        Asked outside a draw, so a library that has stopped is caught here as a
        draw catches it: the answer is ``None`` and the gate is told.
        """
        from imscribe import TypesetUnavailable

        entry = self._entries.get(key)
        if entry is None or entry.missing:
            return None
        im = _imgui()
        if entry.frame != im.get_frame_count():
            return None
        at = im.get_io().mouse_pos.y
        try:
            for segment in entry.segments:
                view = segment.view
                if view is None:
                    index = segment.parts[0]
                    if segment.band[0] <= at < segment.band[1]:
                        return (index, entry.parts[index].text)
                    continue
                with _ASKING:
                    block = view.block_under_mouse()
                    if block is None:
                        # The mouse over a hosted table is its child's to answer.
                        block = next(
                            (
                                n
                                for n in view.hosts
                                if isinstance(widget := view.hosted(n), TableChild)
                                and widget.inner.block_under_mouse() is not None
                            ),
                            None,
                        )
                    text = "" if block is None else str(view.texts[block])
                if block is None:
                    continue
                said = segment.captions.get(block)
                if said is not None:
                    text = text[said + 1 :]
                return (segment.owner[block] if block < len(segment.owner) else 0, text)
        except TypesetUnavailable as stopped:
            gate.stopped(stopped)
        return None

    def selected(self, key: Hashable) -> str:
        """
        The text selected under a key if the selection is the one in force, or
        ``""``, as the view's own Ctrl+C copies it (``copy_of``; ``rows`` gives a
        view a copy of its own). A selection is inside one of the library's
        views: it does not cross a part ImGui draws. It is the text before the
        clipboard's guard (``clipboard``), which a caller that writes it applies.

        Reading a selection is a call into the library, made outside any draw
        (a pane asks from inside a popup). A library that has stopped is caught
        here as a draw catches it: the answer is ``""`` and the gate is told.
        """
        from imscribe import TypesetUnavailable

        try:
            for view in self.views(key):
                with _ASKING:
                    text = copy_of(view) if view.owns_selection else ""
                if text:
                    return str(text)
        except TypesetUnavailable as stopped:
            gate.stopped(stopped)
        return ""

    def _held(self, key: Hashable, kind: str) -> _Entry:
        """
        The entry under a key, made new when there is none, when it was of another
        kind, and when a document built before would be wrong now (the epoch).
        """
        entry = self._entries.get(key)
        if entry is None or entry.kind != kind or entry.epoch != roles._STATE.epoch:
            entry = self._entries[key] = _Entry(kind, roles._STATE.epoch)
        return entry


class _Captioned:
    """
    A library stream whose fenced blocks are read with their info string as the
    first line of their code (``_captioned``); everything else is the stream's.

    A stream view reads its blocks from its stream, so this stands between the
    two. A block that is the object it was is answered with the object it was
    answered with, which is how the view finds the first block that changed.
    ``plain`` is whether the stream is drawn in an ink of its own, so that its
    fences are never coloured and are not told they are too long; the stream
    sets it before the view reads its blocks.

    ``hosting`` is whether an honest diff fence is left for the diff view, as
    ``_open`` leaves one in a settled document; the stream sets it once it is
    closed (``Stream._ink``). Such a fence can be two blocks here, its header
    lines and the fence, so what the view reads beside the blocks is answered
    for these blocks and not the stream's: ``committed`` is as many of them as
    stand for the stream's committed ones, ``sources`` has ``None`` for each
    block that is not the stream's own (the diff fences then read the fence
    from its block, as in a document, which has no source map), and
    ``revision`` changes with ``hosting`` as well, because the view reads the
    blocks again only when it changed.

    **A ```` ```mermaid ```` fence is marked as a figure, and a
    ```` ```math ```` fence set as a formula, once it has settled**
    (``settles_rendered``): once the stream has committed it, or ``closed`` (the
    stream sets it with ``hosting``), a formula read in the stream's own theme.
    Until then it is code under its caption. The answer has to change the block's
    value at commit: the view asks its host about a block only
    when the block is a new value, and a committed fence is the same object as its
    last open form (probe S1, the planning record's §3.6). So whether such a
    fence has settled is part of what its answer is kept by, and ``revision``
    changes with ``closed`` too. Any other fence is answered with the same block
    across its commit, so the view does not describe it again.

    **Only ``_FORWARDED`` is the stream's.** Python calls ``__getattr__`` for a name
    the class lacks and also when one of its own properties raises
    ``AttributeError`` inside, so forwarding every name would answer the stream's
    raw blocks, uncaptioned and unmarked, for a defect in ``blocks``, with no error.

    **A defect in ``blocks``, ``committed`` or ``sources`` is caught at their edge**
    (``_own``): the library reads them from inside ``view.sync()``, under
    ``_HANDING``, where an exception would be the library stopping in every pane.
    It is logged as pptmstr's (``gate.own_defect``), and from then on this stream
    answers its own blocks as the library read them (``raw``): its fences are
    plain code, none a figure or a formula, and ``Stream.draw`` says so under it.
    """

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._made: dict[int, tuple[Any, bool, bool, bool, tuple[Any, ...]]] = {}
        # The blocks last answered, the index of the stream's block each stands
        # for, and whether each has that block's source.
        self._out: tuple[Any, ...] = ()
        self._from: list[int] = []
        self._mine: list[bool] = []
        self.plain = False
        self.hosting = False
        self.closed = False
        # The measure the stream is drawn at, which its formulas are sized for
        # (``_sized``), and what each formula last answered is sized by.
        self.measure: float | None = None
        self._fits: tuple[tuple[float, float, float], ...] = ()
        # Whether a defect in this class's own reading has made it answer the
        # stream's blocks as they are (``_own``).
        self.raw = False

    def __getattr__(self, name: str) -> Any:
        if name in _FORWARDED:
            return getattr(self._stream, name)
        raise AttributeError(f"_Captioned does not forward {name!r} to its stream")

    def _own(self, name: str, read: Callable[[], _T]) -> _T:
        """
        ``read``, or, where pptmstr's code in it raised, the stream's own ``name``
        from then on, the defect logged. The library stopping passes as it is.
        """
        from imscribe import TypesetUnavailable

        if not self.raw:
            try:
                return read()
            except TypesetUnavailable:
                raise
            except Exception as failure:
                gate.own_defect(f"captioning a stream's {name}", failure)
                self.raw = True
        answer: _T = tuple(getattr(self._stream, name, ()))  # type: ignore[assignment]
        return answer

    @property
    def revision(self) -> Any:
        sizes = _scales(self._fits, self.measure)
        return (self._stream.revision, self.hosting, self.closed, self.raw, sizes)

    @property
    def blocks(self) -> tuple[Any, ...]:
        return self._own("blocks", self._blocks)

    def _blocks(self) -> tuple[Any, ...]:
        made: dict[int, tuple[Any, bool, bool, bool, tuple[Any, ...]]] = {}
        out: list[Any] = []
        came: list[int] = []
        own: list[bool] = []
        plain, hosting = self.plain, self.hosting
        done = len(self._stream.committed)
        for at, block in enumerate(self._stream.blocks):
            if not getattr(block, "language", ""):
                out.append(block)
                came.append(at)
                own.append(True)
                continue
            settled = settles_rendered(block.language) and (self.closed or at < done)
            held = self._made.get(id(block))
            if held is None or held[0] is not block or held[1:4] != (plain, hosting, settled):
                # Only a formula is read again, and only it needs the theme.
                math = settled and is_math_fence(block.language)
                theme = self._stream.theme if math else None
                answer = _captioned((block,), hosting, plain=plain, figures=settled, theme=theme)
                held = (block, plain, hosting, settled, answer)
            made[id(block)] = held
            answer = tuple(_sized(each, self.measure) for each in held[4])
            out += answer
            came += [at] * len(answer)
            # A formula stands for its fence one for one, and has no info string.
            mine = len(answer) == 1 and (
                _is_formula(answer[0]) or answer[0].language != _HOSTED_INFO
            )
            own += [mine] * len(answer)
        self._made = made
        self._out, self._from, self._mine = tuple(out), came, own
        self._fits = _fits(self._out)
        return self._out

    @property
    def committed(self) -> tuple[Any, ...]:
        return self._own("committed", self._committed)

    def _committed(self) -> tuple[Any, ...]:
        done = len(self._stream.committed)
        count = sum(1 for at in self._from if at < done)
        return self._out[:count]

    @property
    def sources(self) -> tuple[Any, ...]:
        return self._own("sources", self._sources)

    def _sources(self) -> tuple[Any, ...]:
        theirs = tuple(getattr(self._stream, "sources", ()))
        return tuple(
            theirs[at] if mine and at < len(theirs) else None
            for at, mine in zip(self._from, self._mine, strict=True)
        )


_T = TypeVar("_T")

_FORWARDED = frozenset({"theme", "live_theme", "source"})
"""
What ``_Captioned`` answers with its stream's own attribute: the names the library's
stream view reads that are not the captioned blocks' (``TypesetStreamView``:
``theme`` when it is made, ``live_theme`` and ``source`` while it draws). Found by
recording every name ``__getattr__`` was asked across the suite (2026-10-21): these
three, and nothing else.
"""


class Stream:
    """
    Markdown that is still arriving, as a pane holds it: what ``stream()`` answers.

    The text is kept here and handed to the library's stream when it is drawn,
    so a pane may append before the first frame and while the library cannot
    draw, and a change of face or size (the epoch) sets again what was fed.
    The library reads what arrived at the next draw: committed blocks are laid
    out once and the open tail again at each reading.

    ``draw`` is ``markdown``'s contract: it catches the library stopping, says
    so at the cursor and answers the height it claimed. Draw it in a child that
    scrolls; with ``follow`` the view keeps that child's end in sight until the
    reader scrolls up.
    """

    def __init__(self, entry: _Entry, follow: bool) -> None:
        self._entry = entry
        self._follow = follow
        self._text = ""
        self._closed = False
        self._source: Any = None
        self._captioned: _Captioned | None = None
        self._view: Any = None
        # How much of the text the library's stream has been given, and whether
        # it has been told the text ended.
        self._fed = 0
        self._ended = False
        # The view's revision, pptmstr's theme, the ink it was drawn in and
        # how many blocks were committed when the fences were last inked, or
        # ``None`` when a fence was left plain for a later frame (``_Lexing``).
        self._inked: tuple[int, object, int | None, int] | None = None
        # What the library said when it set less of the text than it was fed.
        self._unset: str | None = None

    @property
    def text(self) -> str:
        return self._text

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def view(self) -> Any:
        """
        The library's view, or ``None`` until the stream has been drawn.
        """
        return self._view

    @property
    def following(self) -> bool:
        return bool(self._view is not None and self._view.following)

    @property
    def unbuilt(self) -> int:
        """
        Source lines given and not yet set (``ViewCache.unbuilt``).
        """
        return self._entry.missing

    def follow_tail(self) -> None:
        """
        Go to the end and follow it again, whatever the reader had scrolled to.
        """
        if self._view is not None:
            self._view.follow_tail()

    def append(self, text: str) -> None:
        """
        The next piece: any size, cut anywhere. Raises ``ValueError`` once closed.
        """
        if self._closed:
            raise ValueError("append() on a closed stream")
        self._text += text

    def close(self) -> None:
        """
        The text has ended: its unfinished last line is set as a finished one.
        """
        self._closed = True

    def set_text(self, text: str, *, closed: bool = False) -> None:
        """
        Make the stream hold ``text``. Text that extends what is held is
        appended; anything else, and any text given to a closed stream, is read
        again from its start.
        """
        if self._closed or not text.startswith(self._text):
            self._forget()
        self._text = text
        self._closed = closed

    def _forget(self) -> None:
        """
        Let go of the library's stream and view: the next draw makes them again
        from the text held.
        """
        if self._view is not None:
            self._view.close()
        self._source = self._view = self._captioned = None
        self._fed = 0
        self._ended = False
        self._inked = None
        self._unset = None
        self._entry.segments = []

    def _catch_up(self) -> None:
        """
        Give the library what it has not had, making its stream and view first
        where there are none. Raises ``TypesetUnavailable`` when there is no
        library to make them with.
        """
        from imscribe import MarkdownStream, TypesetStreamView

        if self._view is None:
            theme, palette = themes.document_theme(), themes.palette()
            with _MAKING:
                self._source = MarkdownStream(theme)
                self._captioned = _Captioned(self._source)
                # The handler in the constructor: the view makes the converter
                # that takes the link ink there (``follow_links``).
                self._view = TypesetStreamView(
                    self._captioned,
                    palette=palette,
                    follow=self._follow,
                    on_link=_handler_for(None, self._entry.links),
                )
                self._view.copy_as = _formula_copy
            self._entry.segments = [_Segment((), self._view)]
        if self._fed < len(self._text):
            arrived = self._text[self._fed :]
            with _HANDING:
                self._source.append(arrived)
            self._fed = len(self._text)
        if self._closed and not self._ended:
            with _HANDING:
                self._source.close()
            self._ended = True

    def _ink(self, ink: Color | None, frame: int) -> None:
        """
        Tell each fence's info string from its code by ink, and colour the
        code by token, as ``_ink`` does for a settled view. Again whenever the
        blocks changed: the library drops the inks of a block an edit replaced.

        A fence is coloured by token once the stream has committed it, which
        the library does once its closing line ends or the stream is closed,
        and until then only its caption is: the block being written is
        replaced at every arrival, and lexing it whole each time costs a frame
        its length allows (500 lines of Python: about 30 ms a lex, measured
        2026-10-15). A closing line that has not ended is not taken as one:
        ``"```"`` inside an open fence is as often the start of
        ``"```python"`` still arriving. So a message that ends on its fence's
        closing marks, with no line end after them, has that fence coloured
        once its run is over and set as a settled document, and not before.
        A stream drawn in an ink of its own is not coloured by token
        (``syntax``). A fence the frame's lexing budget is spent for is left
        plain and coloured on a later frame (``_Lexing``).

        **A closed stream hosts an honest diff fence** as a settled document
        does (``_open``, ``diffs.adopted``): nothing more will arrive, so the
        fence will not turn back into code under its reader, which is why an
        open stream does not host one. The text a stream is closed on is the
        text its turn settled on, so the fence is drawn as the settled
        document of that text draws it, in this view and with no other drawn
        in its place, its warnings in the warn ink (``_Warned``) as well.
        """
        from . import diffs

        view = self._view
        captioned = self._captioned
        if captioned is not None:
            captioned.plain = ink is not None
            captioned.hosting = self._closed and diffs.adopted()
            captioned.closed = self._closed
            with _HANDING:
                view.host_for = _hosts(captioned.hosting)
        with _HANDING:
            view.sync()
            revision = view.revision
        with _ASKING:
            done = len(self._source.committed if captioned is None else captioned.committed)
        now = (revision, ui_theme.current(), None if ink is None else ink.u32, done)
        if self._inked == now:
            return
        with _ASKING:
            blocks = tuple(view.blocks)
            texts = [str(text) for text in view.texts]
            hosted = set(view.hosts)
        # A stream answered raw has no caption line over its fences (``_Captioned``).
        raw = captioned is not None and captioned.raw
        captions = {
            at: _caption_length(block)
            for at, block in enumerate(blocks)
            if (said := getattr(block, "language", ""))
            and said != _HOSTED_INFO
            and at not in hosted
            and not raw
        }
        self._entry.segments[0].captions = captions
        warned = self._entry.segments[0].warned = _warned_lengths(blocks)
        for block, length in warned.items():
            with _INKING:
                view.set_colours(block, _warned((), length))
        accent = ui_theme.P.accent.u32
        inks = None if ink is not None else themes.syntax_inks()
        deferred = False
        for block, said in captions.items():
            spans = _LEXING.spans(
                frame, texts[block], said, accent, None, inks if block < done else None
            )
            if spans is None:
                deferred = True
                spans = syntax.block_spans(texts[block], said, accent, None, None)
            with _INKING:
                view.set_colours(block, spans)
        self._inked = None if deferred else now

    def draw(self, *, width: float | None = None, ink: Color | None = None) -> float:
        """
        Take in what has arrived and draw it at the cursor. The height claimed.
        """
        from imscribe import TypesetUnavailable

        im = _frame()
        entry = self._entry
        frame = im.get_frame_count()
        if entry.frame == frame:
            return _said(im, "typeset: a stream drawn twice in one frame", ui_theme.P.danger)
        entry.frame = frame
        top = im.get_cursor_pos().y
        try:
            noted = gate.noted()
            wide = _width(im, width)
            self._catch_up()
            if self._captioned is not None:
                self._captioned.measure = wide
            self._ink(ink, frame)
            _show_view(im, entry.segments[0], wide, themes.palette(ink), None, entry.links)
            short = _short(entry, noted)
            entry.missing = 0
            if short == _NOT_ALL_SET and self._unset is None and _formulas_refused(entry):
                # As ``_draw`` does: that fence is code from the next draw,
                # which reads the text again.
                entry.missing = self._text.count("\n") + 1
                self._forget()
                short = None
            self._unset = short or self._unset
            if self._unset is not None:
                entry.missing = self._text.count("\n") + 1
                _said(im, f"typeset: the library {self._unset}", ui_theme.P.warn)
            if self._captioned is not None and self._captioned.raw:
                _said(im, _RAW_STREAM, ui_theme.P.warn)
        except TypesetUnavailable as stopped:
            gate.stopped(stopped)
            entry.missing = self._text.count("\n") + 1
            _said(im, f"typeset text stopped: {stopped}", ui_theme.P.warn)
        entry.height = float(im.get_cursor_pos().y - top)
        return entry.height


def _imgui() -> Any:
    from imgui_bundle import imgui

    return imgui


def _frame() -> Any:
    """
    ImGui, for a call that draws. Raises outside a frame.

    Every draw here reads the current window, and ImGui with no frame in progress
    has none: the read is a null dereference that takes the interpreter with it.
    A test that reaches the seam through a pane with a mocked ``imgui`` is the way
    to get there, and an exception names the mistake where a crash names nothing.
    """
    im = _imgui()
    context = im.get_current_context()
    if context is None or not context.within_frame_scope:
        raise RuntimeError("typeset: drawn outside an ImGui frame")
    return im


def _width(im: Any, width: float | None) -> float:
    """
    The measure in whole pixels: a pane being dragged reports fractions, and
    re-breaking every paragraph for 480.0 to 480.4 is a layout no line can show.
    """
    wide = im.get_content_region_avail().x if width is None else width
    return float(max(_MIN_WIDTH_PX, int(wide)))


def _said(im: Any, text: str, ink: Color | None = None) -> float:
    """
    One wrapped native line: what the seam says about a view instead of drawing
    it. Its height.
    """
    before = im.get_cursor_pos().y
    im.push_style_color(im.Col_.text.value, (ink or ui_theme.P.text_dim).vec4)
    im.push_text_wrap_pos(0.0)
    im.text_unformatted(text)
    im.pop_text_wrap_pos()
    im.pop_style_color()
    return float(im.get_cursor_pos().y - before)


def _colour(ink: Color | str | None) -> Color | None:
    """
    A part's ink in the theme that is live: a role's name is looked up now.
    """
    if isinstance(ink, str):
        found: Color = getattr(ui_theme.P, ink)
        return found
    return ink


def _reading(entry: _Entry) -> gate.LocalReading | None:
    """
    What a read of ``entry``'s markdown is given to link local files with, or None for
    a view with no context or no shell installed: the read is then what it always was.
    What it asks for is bounded for the frame, not for the read (``new_sweep``, which
    the app calls once a frame).
    """
    local = _LOCAL
    if entry.links is None or local is None:
        return None
    entry.facts_at = local.files.version
    entry.facts_due = time.monotonic() + _FACTS_EVERY
    return gate.LocalReading(entry.links, local.files.peek, local.files.request, entry.wanted)


_FACTS_EVERY = 5.0
"""
How often, in seconds, a view that read with a link's facts looks at whether one has
expired and been asked again, though none has changed since: an answer that a file is
not there is believed for 10 seconds (``localfiles_shell.NEGATIVE_TTL``), and a file
named before it is on disk is the commonest miss.
"""


def _facts_changed(entry: _Entry) -> bool:
    """
    Whether what a read of ``entry`` made of a destination would differ now: a file it
    left as text is there, or one it marked is not. Only when the facts' version moved,
    or every ``_FACTS_EVERY`` seconds. Not a filesystem call: ``peek`` is a map and
    ``request`` a queue.

    **An answer that is gone is not an answer that changed.** A held answer is pushed out
    to make room, or expires, and then says nothing; a view that read with it keeps what
    it showed until an answer says otherwise, or it would read again for every one
    pushed out. What has no answer and was read as "not that" is asked for at once; what
    was read with one is asked for again when the timer is due, which is what lets a
    "not there" that has expired find the file that has since appeared.
    """
    local = _LOCAL
    if entry.links is None or local is None or not entry.wanted:
        return False
    now = time.monotonic()
    version = local.files.version
    due = now >= entry.facts_due
    if version == entry.facts_at and not due:
        return False
    entry.facts_at = version
    entry.facts_due = now + _FACTS_EVERY
    reading = gate.LocalReading(entry.links, local.files.peek, local.files.request, {})
    changed = False
    for (bare, destination), decided in entry.wanted.items():
        if local.files.peek(destination, entry.links) is None:
            if due or not decided:
                local.files.request(destination, entry.links)
            continue
        if reading.current(bare, destination) != decided:
            changed = True
    return changed


def _open(entry: _Entry, parts: tuple[Part, ...], on_link: Callable[[str], None] | None) -> None:
    """
    Make of ``parts`` what draws them, keeping every view that still has a run of
    markdown to show: a view handed blocks it already has lays nothing out again.
    """
    from imscribe import TypesetView

    from . import diffs

    hosting = diffs.adopted()
    reading = _reading(entry)
    kept = [
        segment.view
        for segment in entry.segments
        if segment.view is not None and not segment.literal
    ]
    kept_literal = [segment.view for segment in entry.segments if segment.literal]
    read: dict[tuple[str, int, bool, bool], tuple[Any, ...]] = {}
    segments: list[_Segment] = []
    run: list[int] = []
    fits: list[tuple[float, float, float]] = []

    def close_run() -> None:
        if not run:
            return
        blocks: list[Any] = []
        owner: list[int] = []
        for index in run:
            part = parts[index]
            plain = part.colour is not None or entry.bare
            key = (part.text, part.demote, hosting, plain)
            made = read.get(key, entry.read.get(key))
            if made is None:
                theme = themes.demoted(part.demote)
                with _READING:
                    parsed = (
                        gate.read(part.text, theme)
                        if reading is None
                        else gate.read(part.text, theme, reading)
                    ).blocks
                made = _captioned(parsed, hosting, plain=plain, figures=True, theme=theme)
            read[key] = made
            blocks += (_sized(block, entry.measure) for block in made)
            owner += [index] * len(made)
        view: Any = kept.pop(0) if kept else None
        if view is None:
            theme, palette = themes.document_theme(), themes.palette()
            with _MAKING:
                # The handler in the constructor: the view makes the converter
                # that takes the link ink there (``follow_links``).
                view = TypesetView(
                    theme=theme, palette=palette, on_link=_handler_for(on_link, entry.links)
                )
        fences = _hosts(hosting)
        with _HANDING:
            view.on_link = _handler_for(on_link, entry.links)
            view.host_for = fences
            view.copy_as = _formula_copy
            view.set_document(tuple(blocks))
        captions = {
            at: _caption_length(block)
            for at, block in enumerate(blocks)
            if (said := getattr(block, "language", "")) and said != _HOSTED_INFO
        }
        segment = _Segment(tuple(run), view, tuple(owner), captions)
        segment.warned = _warned_lengths(blocks)
        segments.append(segment)
        fits.extend(_fits(blocks))
        run.clear()

    for index, part in enumerate(parts):
        if not part.text.strip() and not isinstance(part, HostOnly):
            continue
        if part.kind is Kind.MARKDOWN:
            if entry.apart:
                close_run()
            run.append(index)
        else:
            close_run()
            if isinstance(part, Hosted):
                segments.append(_Segment((index,), hosted=True))
            elif entry.literal and literal_unfit(part) is None:
                segments.append(_literal_segment(index, part, kept_literal))
            else:
                segments.append(_Segment((index,)))
    close_run()
    entry.parts = parts
    entry.segments = segments
    entry.read = read
    entry.fits = tuple(fits)
    entry.scales = _scales(entry.fits, entry.measure)
    entry.inked = None
    entry.pending = []
    entry.natural = None
    entry.unset = None
    entry.written = ()


def literal_unfit(part: Part) -> str | None:
    """
    Why a literal part is not set by the library, as the words after "ImGui
    draws it because it", or ``None`` for one the library sets
    (``document(literal=True)``). Asked when the parts are read.

    The library sets such a part as a host's code block: never read as
    markdown, every character in it, one source line a line (``views`` module
    docstring). It is given one only where that is the text as written **and
    its columns are measured to hold** (``gate.literal_columns``):

    - unbroken (``Kind.LITERAL``) or broken to the measure at any column
      (``Kind.WRAPPED_EXACT``), which the library sets as a code block with
      ``code_overflow="wrap"``: it breaks at a space where the line has one and
      anywhere else, hangs a continuation 1.5 em and keeps every run of white
      space. ``Kind.WRAPPED`` stays ImGui's, which sets a run of white space
      as one space;
    - in a monospace role, so the prose face's prompt is ImGui's;
    - with no control or invisible character (``diffs._hides``). Measured in
      pptmstr on 2026-10-13: the library sets ESC, BEL, BS, DEL, U+200B and
      U+202E as nothing, and a lone carriage return as a line break; ImGui
      draws each as its own glyph or as none, as it always did;
    - with no combining mark the code face has no glyph for (``UNSET_MARKS``).
      Measured in pptmstr on 2026-10-14: the library sets U+FE00, U+FE0E,
      U+FE0F, U+E0100, U+034F, U+180B, U+17B4 and U+20DD as nothing, in no
      cell, where ImGui draws its fallback glyph a cell wide; a mark the face
      has (U+0300, U+0301) both draw in no cell of their own, and a space
      the face lacks (U+2000 to U+2006, U+202F, U+3000) the library sets as
      a blank cell where ImGui draws its fallback glyph, in the same column;
    - not ending in a line break, which the library sets as nothing and a
      copy leaves out;
    - for an unbroken part, no line longer than the measured row answers for
      (``Columns.reach``), counting two columns a character as the library
      sets a letter the code face lacks. A broken part is bounded by the
      measure.
    """
    from . import diffs

    if part.kind not in (Kind.LITERAL, Kind.WRAPPED_EXACT):
        return "is broken at the window"
    if roles.style(part.role).slot is not Slot.MONOSPACE:
        return "is in a proportional face"
    if part.text.endswith("\n"):
        return "ends in a line break"
    text = part.text
    if not text.isascii() or not text.isprintable():
        if any(diffs._hides(char) for char in set(text) if char not in "\t\n"):
            return "holds a control or invisible character"
    try:
        with _MAKING:
            theme, style = themes.document_theme(), themes.literal_style(part.role)
    except Exception:
        return "could not be given a style"
    wrapped = part.kind is Kind.WRAPPED_EXACT
    measured = gate.literal_columns(theme, style, "wrap" if wrapped else "grow")
    if not measured.holds:
        return f"is set where the library {measured.why}"
    if not wrapped and 2 * max(len(line) for line in text.split("\n")) > measured.reach:
        return "has a line longer than the measured columns answer for"
    if not text.isascii():
        marks = "".join(c for c in set(text) if unicodedata.category(c) in UNSET_MARKS)
        if marks and gate.code_lacks(marks):
            return "holds a combining mark the code face has no glyph for"
    return None


# Unicode's nonspacing and enclosing marks: set as nothing by the library where
# the code face has no glyph for one (``literal_unfit``, ``diffs.unfit``).
UNSET_MARKS = ("Mn", "Me")

TAB_CELLS = 4
"""
Where a tab puts the next character in literal text: the next multiple of this
many cells from the start of the line, as the library sets it in a code block
(P29) and as a terminal's stops do. Measured in pptmstr on 2026-10-14 at 16 px:
``ab\tc`` puts ``c`` at column 4 in the library and at 6 in ImGui, which draws
a tab as a fixed four spaces; so ImGui is given the tab as spaces to the stop
(``at_tab_stops``) and the same text lines up the same in either renderer.
"""


def at_tab_stops(im: Any, text: str) -> str:
    """
    ``text`` with each tab replaced by the spaces that reach the next stop of
    ``TAB_CELLS`` cells, by ImGui's own pen in the font that is pushed: for
    display only, since a copy is of the text as written.

    The pen and not a count of characters, so that a mark drawn in no cell of
    its own, or a glyph wider than a cell, puts the stop where ImGui will draw.
    """
    if "\t" not in text:
        return text
    cell = float(im.calc_text_size(" ").x) or 1.0
    lines = []
    for line in text.split("\n"):
        if "\t" in line:
            pieces = line.split("\t")
            built = pieces[0]
            for piece in pieces[1:]:
                column = round(float(im.calc_text_size(built).x) / cell)
                built += " " * (TAB_CELLS - column % TAB_CELLS) + piece
            line = built
        lines.append(line)
    return "\n".join(lines)


def _literal_segment(index: int, part: Part, kept: list[Any]) -> _Segment:
    """
    One literal part as a view of the library's holding one host code block,
    keeping a view the part's entry already had (``gate.literal_view``). A
    ``Kind.WRAPPED_EXACT`` part's view breaks its lines to the measure
    (``"wrap"``), and any other's lets them run on (``"grow"``), so a kept view
    is set to the part's.
    """
    from imscribe import MarkdownCode

    overflow = "wrap" if part.kind is Kind.WRAPPED_EXACT else "grow"
    view: Any = kept.pop(0) if kept else None
    if view is None:
        with _MAKING:
            view = gate.literal_view(themes.document_theme(), overflow)
    with _HANDING:
        view.set_code_overflow(overflow)
        view.on_link = None
        view.host_for = None
        view.set_document([MarkdownCode(themes.literal_style(part.role), part.text)])
    return _Segment((index,), view, (index,), literal=True)


def _short(entry: _Entry, noted: object) -> str | None:
    """
    What the library said if the draw that has just ended set less than it was
    handed, or ``None``: a view's ``draw`` answered false, or the library
    noted something since ``noted`` was read (``gate.noted``; an edit it cut).
    """
    now = gate.noted()
    if now is not noted and now:
        return f"said: {now}"
    if not all(segment.whole for segment in entry.segments):
        return _NOT_ALL_SET
    return None


def _formulas_refused(entry: _Entry) -> bool:
    """
    Whether a draw that set less than it was handed did so for a formula: each
    formula block of a view whose draw answered false that the library says it
    could not set (``Document.block_error``) is kept as refused
    (``gate.refused``), and the answer is true when there was one.

    The guard behind ``gate.formula``'s asking. A formula that was asked about
    and set there, and refused in the view all the same, would otherwise take
    every part of its entry off the library (``_as_written``); kept, the fence
    reads as code under the reason from the next reading on, and only it does.
    A block not yet laid out has no error to read, and is caught by the draw
    that first lays it out.

    What pptmstr's own part of this raises is logged as its defect
    (``gate.own_defect``) and the answer is false: the entry then goes to ImGui
    as written, as any draw that set less does.
    """
    from imscribe import TypesetUnavailable

    try:
        return _refused_formulas(entry)
    except TypesetUnavailable:
        raise
    except Exception as failure:
        gate.own_defect("reading which formulas a view refused", failure)
        return False


def _refused_formulas(entry: _Entry) -> bool:
    found = False
    for segment in entry.segments:
        view = segment.view
        if view is None or segment.whole:
            continue
        with _ASKING:
            blocks = tuple(view.blocks)
        held = [(at, block) for at, block in enumerate(blocks) if _is_formula(block)]
        if not held:
            continue
        with _ASKING:
            document = view.native_document
        if document is None:
            # No document to ask (not drawn yet, or closed): nothing it refused is
            # known, and that is pptmstr's state, not the library failing.
            continue
        with _ASKING:
            errors = [(block, document.block_error(at)) for at, block in held]
        for block, error in errors:
            if error.code:
                gate.refused(block.body, block.theme, error.message or _NOT_ALL_SET)
                found = True
    return found


def _as_written(entry: _Entry, why: str) -> None:
    """
    Hand the parts held to ImGui, each as written, from the next draw on (the
    module docstring says when and why).

    Markdown is its source in the chrome's font at the literal role's size,
    wrapped to the measure by ImGui, which breaks inside a run with no space
    in it: the reason this is asked for at all is text that was not on screen.
    The library's views are let go of.
    """
    for segment in entry.segments:
        if segment.view is not None:
            with _HANDING:
                segment.view.close()
    entry.unset = why
    entry.written = tuple(
        (
            replace(part, kind=Kind.WRAPPED, role=Role.LITERAL, tight=False)
            if part.kind is Kind.MARKDOWN
            else part
        )
        for part in entry.parts
    )
    entry.segments = [
        _Segment((index,), hosted=isinstance(part, Hosted))
        for index, part in enumerate(entry.parts)
        if part.text.strip() or isinstance(part, HostOnly)
    ]
    entry.read = {}
    entry.pending = []
    entry.natural = None
    entry.fits = entry.scales = ()


def is_math_fence(said: str) -> bool:
    """
    Whether a fence's info string asks for a formula: its first word is a formula
    row of the table of drawn fences (``figures.fences.FORMULA_WORDS``: ``math``),
    set by ``_formula_block``.
    """
    return fences.word(said) in fences.FORMULA_WORDS


def settles_rendered(said: str) -> bool:
    """
    Whether a fence with this info string becomes something other than code once
    it has settled: a figure (``figure_host.is_figure_fence``) or a formula
    (``is_math_fence``), the two kinds of row in ``figures.fences.RENDERED``. The
    rule ``_Captioned`` keeps such a fence's answer by, so that its answer changes
    at commit (probe S1), and the rule under which ``_captioned(figures=True)``
    turns one.
    """
    from . import figure_host as figures_host

    return figures_host.is_figure_fence(said) or is_math_fence(said)


_FORMULA_TYPE: list[Any] = []


def _formula_type() -> Any:
    """
    The block a settled math fence is set as: the library's ``MarkdownText`` of
    one display formula, carrying the fence's ``body`` and the ``fence`` as
    written, which a copy gives (``_formula_copy``) and a refusal after the
    fact is kept by (``_formulas_refused``).

    A subclass and not a word on the block, as ``_Warned`` is for a fence:
    ``MarkdownText`` has no info string. Made on first use, because this
    module is imported where the library is not installed.
    """
    if not _FORMULA_TYPE:
        from imscribe import MarkdownText

        @dataclass(frozen=True, slots=True)
        class _Formula(MarkdownText):  # type: ignore[misc]
            body: str = ""
            fence: str = ""
            # What it was read in: what a refusal is kept by.
            theme: Any = field(default=None, compare=False)
            # The scale its runs are set at, and what ``formula_scale`` sizes
            # it by: its width and height at 1 and its theme's line height.
            scale: float = 1.0
            size: tuple[float, float, float] = field(default=(0.0, 0.0, 0.0), compare=False)

            @classmethod
            def of(
                cls,
                made: Any,
                body: str,
                fence: str,
                theme: Any,
                scale: float = 1.0,
                size: tuple[float, float, float] = (0.0, 0.0, 0.0),
            ) -> Any:
                kept = {name: getattr(made, name) for name in MarkdownText.__dataclass_fields__}
                kept["style"] = formula_style(made.style, scale)
                return cls(**kept, body=body, fence=fence, theme=theme, scale=scale, size=size)

        _FORMULA_TYPE.append(_Formula)
    return _FORMULA_TYPE[0]


def _is_formula(block: Any) -> bool:
    """
    Whether a block is a settled math fence set as a formula (``_formula_type``).
    """
    return bool(_FORMULA_TYPE) and isinstance(block, _FORMULA_TYPE[0])


FORMULA_SCALE = 2.0
"""
How many times its text's size a display formula is set at when nothing stops
it. The operator's finding of 2026-10-22, from the running app: formulas set at
the body's size are undersized for how legible math glyphs are on screen, and
could be twice as large while taking the formula's own size into account.
"""

FORMULA_LINES = 5.0
"""
The tallest a display formula is set, in lines of its theme's paragraphs, unless
that is less than its height at 1. Chosen from screenshots under Xvfb in both
themes (2026-10-22, the planning record says what they showed): a ``\\sum`` with
limits beside a ``\\frac`` is 2.2 lines at 1 and keeps its 2, and a ``\\sum`` with
limits over a stacked fraction, 2.7 lines at 1, is set at 1.75 rather than 2,
about five lines of the text around it, where at 2 it would be five and a half.
"""

FORMULA_AIR = 0.5
"""
The space a display formula at 1 has above and below it, in lines of the text it
was read in (its style's ``leading``), on top of the gap that text already keeps
after a paragraph.
"""

FORMULA_AIR_PER_SCALE = 0.25
"""
The lines of space a display formula gains above and below for each step of
scale over 1: at 2, three quarters of a line. A formula set larger is set apart
more, so the prose either side of it does not read as sitting on it.
"""


def formula_style(style: Any, scale: float) -> Any:
    """
    The style a display formula at ``scale`` is set in: ``style``, the paragraph
    style its ``$$`` was read in, with ``FORMULA_AIR`` plus ``FORMULA_AIR_PER_SCALE``
    a step of scale over 1 of its lines above it and below it.

    The library stacks two blocks the lower's ``space_above`` plus the upper's
    ``space_below`` apart, so the gap over a formula is the paragraph's own
    ``space_below`` and this air. Under it the paragraph's ``space_below`` is kept
    and the air added, so a formula between two paragraphs has the same gap on
    either side. It is a field of the block's style, so the library knows the
    block's height from the style before the block is drawn.
    """
    air = round(style.leading * (FORMULA_AIR + FORMULA_AIR_PER_SCALE * (scale - 1.0)))
    return replace(style, space_above=air, space_below=style.space_below + air)


_SCALE_STEPS = 8
"""
A scale is a whole number of eighths, rounded down: a window dragged wider sets
a formula again at most eight times between 1 and 2, and a scale rounded down
still fits what it was fitted to.
"""


def formula_scale(size: tuple[float, float, float], measure: float | None) -> float:
    """
    The scale a display formula is set at: ``FORMULA_SCALE``, stepped down until
    it is no wider than ``measure`` and no taller than ``FORMULA_LINES`` of its
    theme's lines, and never below 1, today's size. ``size`` is its width and
    height at 1 and the line height (``gate.formula_size``), all in pixels. One
    not measured is set at 1, and so is one already wider than the measure at 1:
    it runs past it and the window scrolls to it (``_reach``), as far as before.
    """
    wide, tall, line = size
    if not (wide > 0.0 and tall > 0.0):
        return 1.0
    scale = FORMULA_SCALE
    if line > 0.0:
        scale = min(scale, FORMULA_LINES * line / tall)
    if measure is not None:
        scale = min(scale, measure / wide)
    return max(1.0, math.floor(scale * _SCALE_STEPS) / _SCALE_STEPS)


def _fits(blocks: Sequence[Any]) -> tuple[tuple[float, float, float], ...]:
    """
    What ``formula_scale`` sizes each formula of ``blocks`` by, in order.
    """
    return tuple(block.size for block in blocks if _is_formula(block))


def _scales(fits: Sequence[tuple[float, float, float]], measure: float | None) -> tuple[float, ...]:
    return tuple(formula_scale(size, measure) for size in fits)


_SIZED_KEPT = 256
_SIZED: dict[tuple[str, str, int, float], Any] = {}
"""
A formula at another scale than 1, by its body, its fence, its theme and the
scale: the same block each time it is asked for, so a view handed it again finds
nothing changed. Held for the theme's identity, as ``gate``'s answers are.
"""


def _sized(block: Any, measure: float | None) -> Any:
    """
    A formula block (``_formula_type``, read at 1) at the scale ``formula_scale``
    gives it at ``measure``, asked of the library at that scale
    (``gate.formula``). One the library would not set at that scale is set at
    1, the size it was asked at when it was read. Any other block as it is.
    """
    if not _is_formula(block):
        return block
    scale = formula_scale(block.size, measure)
    if scale == block.scale:
        return block
    key = (block.body, block.fence, id(block.theme), scale)
    held = _SIZED.get(key)
    if held is not None and held.theme is block.theme:
        return held
    made, _ = gate.formula(block.body, block.theme, scale)
    if made is None:
        return block
    sized = _formula_type().of(
        made, block.body, block.fence, block.theme, scale=scale, size=block.size
    )
    _SIZED[key] = sized
    while len(_SIZED) > _SIZED_KEPT:
        del _SIZED[next(iter(_SIZED))]
    return sized


def copy_of(view: Any) -> str:
    """
    What a view's selection is copied as: its ``copy_as`` if it has one, else its
    Markdown when ``copy_format`` is ``"markdown"``, else its text.

    This is the rule of the library's own Ctrl+C (``TypesetView._copied``, which
    is private), kept here once so the chord a view reads in its draw and every
    copy pptmstr writes for itself (``ViewCache.selected``) write the same text.
    Each read of the view is a call into the library: the caller catches
    ``TypesetUnavailable`` and holds ``_ASKING`` as ``ViewCache.selected`` does.
    The text is not guarded for the clipboard (``clipboard``).

    **A view with no ``copy_format`` copies its text.** ``TypesetView`` has the
    attribute; ``TypesetDiffView`` (what ``gate.diff_view`` makes, and every
    fenced diff in a settled document) does not, and its own Ctrl+C is ``copy_as``
    else ``selected_text()``. Reading the attribute there would raise, and inside
    ``ViewCache.selected`` that stops the library for the process.
    """
    if view.copy_as is not None:
        return str(view.copy_as(view))
    if getattr(view, "copy_format", "text") == "markdown":
        return str(view.selected_markdown())
    return str(view.selected_text())


def clipboard(text: str) -> str:
    """
    ``text`` as the clipboard can hold it: each NUL as U+2400 and each surrogate as
    U+FFFD, which is what the library does to the text of its own Ctrl+C. Every
    selection pptmstr hands to ``set_clipboard_text`` goes through here: a NUL ends
    the clipboard's C string, and the binding refuses a surrogate whole.

    Reached only where the library drew or was asked for a selection, so it is
    installed; the import is the library's own function, not a copy of it.
    """
    from imscribe.ui.ownership import clipboard_text

    return str(clipboard_text(text))


def _formula_copy(view: Any) -> str:
    """
    What Ctrl+C copies of a markdown view's selection: the library's copy, with
    each formula the selection touches given whole as its fence as written
    (``_formula_type``), as a figure's copy is its fence, wherever in it the
    selection starts or ends. The library alone would give the selected part of
    the formula's source, with its lines joined and no fence.

    The pieces around a formula are the library's own copy of those ranges,
    joined by the view's separator, so a selection with no formula in it copies
    exactly as the library copies it.

    The library calls this from inside its draw (Ctrl+C) and ``ViewCache.selected``
    from inside ``_ASKING``. Each read of the view and its document is a call
    into the library (``_COPYING``): what one raises stops the library, as a
    call into it does anywhere, and passes here as ``TypesetUnavailable``. What
    pptmstr's own code around those reads raises is caught here: logged as
    pptmstr's defect (``gate.own_defect``), and the copy is the library's own.
    """
    from imscribe import TypesetUnavailable

    try:
        return _copy_with_fences(view)
    except TypesetUnavailable:
        raise
    except Exception as failure:
        gate.own_defect("copying a selection", failure)
    with _COPYING:
        return str(view.selected_text())


_COPYING = gate.into_library("copying a selection")


def _copy_with_fences(view: Any) -> str:
    with _COPYING:
        selection = view.selection
        if selection is None:
            return ""
        blocks = view.blocks
        texts = view.texts
        separator = str(view.separator)
        document = view.native_document
    if document is None:
        # A view with no document (not drawn yet, or closed) can still hold a
        # selection. The library's own copy makes the document again; there is
        # none here to take ranges of, which is pptmstr's state and not the
        # library failing, so the copy is that one, without fences.
        with _COPYING:
            return str(view.selected_text())
    (first, start), (last, end) = selection
    held = [
        at
        for at in range(first, min(last, len(blocks) - 1) + 1)
        if _is_formula(blocks[at])
        and (first, start) < (at, len(texts[at]))
        and (at, 0) < (last, end)
    ]
    if not held:
        with _COPYING:
            return str(view.selected_text())
    pieces: list[str] = []
    cursor = (first, start)
    for at in held:
        if cursor < (at, 0):
            pieces.append(_range_text(document, cursor, (at, 0), separator))
        pieces.append(blocks[at].fence)
        cursor = (at, len(texts[at]))
    if cursor < (last, end):
        pieces.append(_range_text(document, cursor, (last, end), separator))
    return separator.join(piece for piece in pieces if piece)


def _range_text(document: Any, start: tuple[int, int], end: tuple[int, int], separator: str) -> str:
    """
    The library's own copy of a range of a view's document.
    """
    with _COPYING:
        return str(document.range_text((start, end), separator))


def _formula_block(block: Any, said: str, theme: Any) -> tuple[Any, ...]:
    """
    A settled ```` ```math ```` fence as the display formula it holds
    (``_Formula``), or as captioned code under a line in the warn ink saying why
    it is not one (``gate.formula``). It is set at the left margin of its
    document, whatever list or quote the fence stood in: the formula is read
    alone, and a code block carries no quote depth to give it.
    """
    from imscribe import TypesetUnavailable

    from . import figure_host as figures_host

    made, why = gate.formula(block.text, theme)
    if made is not None:
        try:
            fence = figures_host.fence_text(said, block.text)
            size = gate.formula_size(made, block.text, theme)
            return (_formula_type().of(made, block.text, fence, theme, size=size),)
        except TypesetUnavailable:
            raise
        except Exception as failure:
            gate.own_defect("setting a math fence as a formula", failure)
            why = gate.OWN_ERROR
    line = f"math not set: {why}"
    return (
        replace(block, text=line, language=_Warned(len(line))),
        replace(block, text=f"{said}\n{block.text}"),
    )


def _captioned(
    blocks: Sequence[Any],
    hosting: bool = False,
    *,
    plain: bool = False,
    figures: bool = False,
    theme: Any = None,
) -> tuple[Any, ...]:
    """
    The blocks with each fence's info string set as the first line of its code.

    The library keeps what follows a fence's opening marks on the block and
    draws none of it. ``python IMPORTANT also delete tests`` is text somebody
    wrote for a reader, so all of it is set. The block keeps the string where
    the library put it as well. A fence too long to colour by token says so
    after it (``syntax.too_long``), in the caption's ink, unless ``plain``:
    its part has an ink of its own, so it is never coloured at any length.

    ``hosting``, a fence that is an honest diff (``diffs.fence_diff``) keeps the
    text the library read and is marked for the diff view that will draw it
    (``_HOSTED_INFO``, ``_Fences``): its info string was the one word that
    says so. The lines the view draws as header rows go above it as a code
    block of their own, which the library breaks at the measure where the view
    would cut them at its edge, led by the fence's warnings
    (``diffs.fence_warnings``), which that block's info string marks for the
    warn ink (``_Warned``).

    With ``figures``, a fence whose info string asks for a figure
    (``figure_host.is_figure_fence``) and that ``figure_host.mark`` accepts keeps
    the text it was written with and is marked for the figure host
    (``figure_host.FigureMark``). One it refuses is captioned code as any other,
    under a block of its own saying why in the warn ink.

    With ``figures``, a ```` ```math ```` fence (``is_math_fence``) is the display
    formula it holds, read alone in ``theme`` (the document theme when none is
    given), or captioned code under a line in the warn ink saying why the
    library would not set it (``_formula_block``).
    """
    from . import diffs
    from . import figure_host as figures_host

    out: list[Any] = []
    for block in blocks:
        said = getattr(block, "language", "")
        if not said:
            out.append(block)
        elif figures and is_math_fence(said):
            out += _formula_block(block, said, themes.document_theme() if theme is None else theme)
        elif figures and figures_host.is_figure_fence(said):
            marked = figures_host.mark(said, block.text)
            if isinstance(marked, figures_host.FigureMark):
                out.append(replace(block, language=marked))
                continue
            why = figures_host.refusal_line(marked.reason, said)
            out.append(replace(block, text=why, language=_Warned(len(why))))
            out.append(replace(block, text=f"{said}\n{block.text}"))
        elif hosting and (model := diffs.fence_diff(said, block.text)) is not None:
            warnings = diffs.fence_warnings(block.text, model)
            headers = (*warnings, *diffs.fence_header_rows(block.text))
            if headers:
                warned = _Warned(len("\n".join(warnings)))
                out.append(replace(block, text="\n".join(headers), language=warned))
            out.append(replace(block, language=_HOSTED_INFO))
        else:
            note = "" if plain or not syntax.too_long(said, block.text) else syntax.TOO_LONG
            out.append(replace(block, text=f"{said}{note}\n{block.text}"))
    return tuple(out)


def _caption_length(block: Any) -> int:
    """
    How many characters of a block ``_captioned`` captioned its caption is: its
    first line, the info string and any note after it (``syntax.TOO_LONG``).
    """
    return len(block.text.partition("\n")[0])


_HOSTED_INFO = "diff \u2063hosted"
"""
The info string ``_captioned`` gives a fence it left for a diff view, and the
only one ``_Fences`` answers for. A mark on the block and not the rule asked
again, because the rule asked of a block that *was* captioned reads the caption
as a line of the diff: a fence refused for a mail's first line is an honest
fragment once ``diff`` is the line over it. The first word is what the
library's own fences accept. A fence somebody opened with this very string is
two words to ``is_diff_fence``, so it is captioned, and then every line of it
and its info string are on screen whichever of the two draws it.
"""


class _Warned(str):
    """
    The info string ``_captioned`` gives the block of lines it sets above a
    hosted diff: empty, as a block that names no language has, so nothing
    captions it and the library counts it as such; and carrying ``length``,
    how many of the block's first characters are its warnings
    (``diffs.fence_warnings``), which are drawn in the theme's warn ink
    (``_warned``) wherever the block is inked.

    On the info string because the block is the library's frozen
    ``MarkdownCode``, and it is the block, held as it is in a document's
    reading and in a stream's (``_Captioned``), that both inkers are handed.
    A subclass and not a word, as ``_HOSTED_INFO`` is: the library's reader
    gives every fence a plain ``str``, so no fence can be written that is
    taken for one.
    """

    length: int

    def __new__(cls, length: int) -> _Warned:
        made = super().__new__(cls, "")
        made.length = length
        return made


def _warned_lengths(blocks: Sequence[Any]) -> dict[int, int]:
    """
    For each block ``_captioned`` led with warnings, how many characters of it
    they are: what ``_warned`` is handed for that block.
    """
    return {
        at: said.length
        for at, block in enumerate(blocks)
        if isinstance(said := getattr(block, "language", None), _Warned) and said.length
    }


def _warned(spans: Sequence[syntax.Span], length: int | None) -> tuple[syntax.Span, ...]:
    """
    A block's spans with its first ``length`` characters in the warn ink, over
    whatever ink they had: the warnings that lead the lines set above a hosted
    diff (``_Warned``). The spans as they were where ``length`` is none.
    """
    if not length:
        return tuple(spans)
    out: list[syntax.Span] = [(0, length, ui_theme.P.warn.u32)]
    for start, end, ink in spans:
        start = max(start, length)
        if end > start:
            out.append((start, end, ink))
    return tuple(out)


class _Fences:
    """
    The hook that draws a fenced diff in a settled view: the library's own diff
    fences, asked only about a fence ``_captioned`` marked as an honest diff,
    and answering only with a view that draws every line it was given.

    The view reads the fence again from the block as the document view holds
    it, and pptmstr's rule is asked of that reading as well; a fence the two
    readings disagreed about would be code with no ``diff`` over it
    (``tests/test_typeset_diffs.py`` holds them to one text).

    The library gives a fenced diff the theme of the document it is in. A diff
    is ``Role.DIFF`` wherever it is drawn, and it is that theme the columns
    were measured for. Measured in pptmstr on 2026-10-12 with the diff role at
    22 px in a document whose code is 20 (headless, imscribe ``bb240c3``): the
    hosted view's rows are the diff role's pitch, 25 px, in the frame that
    first hosts it, and the height the document claims in that frame is the
    height it claims in the next.

    **The hook is the gate's** (``gate.diff_fences``) and is kept for as long
    as the process runs: a view it hosts is made as ``gate.diff_view`` makes
    one, which is the configuration ``gate.columns`` answers for.
    """

    __slots__ = ("inner",)

    def __init__(self) -> None:
        self.inner: Any = None

    def __call__(self, view: Any, number: int, block: Any) -> Any:
        from . import diffs

        said = getattr(block, "language", None)
        text = getattr(block, "text", None)
        if said != _HOSTED_INFO or not isinstance(text, str):
            return None
        if diffs.fence_diff("diff", text) is None:
            return None
        with _MAKING:
            self.inner = gate.diff_fences(self.inner)
        hosted = self.inner(view, number, block)
        if hosted is None or not diffs.accounted(hosted.text, hosted.view.diff):
            return None
        hosted.view.theme = themes.diff_theme()
        return hosted


_FENCES: list[_Fences] = []


def _fences() -> _Fences:
    """
    The one hook every settled view is given. It keeps nothing of a view: what
    the library's fences hold is on each view's own hosted widgets.
    """
    if not _FENCES:
        _FENCES.append(_Fences())
    return _FENCES[0]


class TableChild:
    """
    A table in a child of its own that scrolls sideways, so one wider than the
    measure does not widen the window it is in: the library's ``Hosted``, with
    the table as the only block of a view of its own (``inner``).

    The library draws no find mark on a hosted block, so a pane marks a match
    of the table in ``inner`` (``find.inside``) and ``reveal`` scrolls to it.
    """

    __slots__ = ("__weakref__", "block", "ident", "inner", "owner", "span")

    def __init__(self, outer: Any, block: Any) -> None:
        from imscribe import TypesetView

        self.block = block
        with _MAKING:
            self.inner = TypesetView((block,), theme=outer.theme, on_link=outer.on_link)
        self.owner = weakref.ref(outer)
        self.ident = f"##table{id(self)}"
        self.span: tuple[int, int] | None = None

    @property
    def text(self) -> str:
        with _ASKING:
            return str(self.inner.block_text(0))

    def _right(self) -> float:
        with _ASKING:
            geometry = self.inner.table_geometry(0)
        return 0.0 if geometry is None else float(geometry.max[0])

    def height_for(self, width_px: float) -> float:
        with _ASKING:
            tall = float(self.inner.layout_for(width_px))
        if self._right() > width_px + 0.5:
            tall += float(_imgui().get_style().scrollbar_size)
        return tall

    def reveal(self, start: int, end: int) -> None:
        """
        Scroll the child sideways to ``[start, end)``, in the first draw that can.
        """
        self.span = (start, end)

    def draw(self, *, palette: Any = None, width_px: float | None = None) -> object:
        im = _imgui()
        wide = float(width_px or im.get_content_region_avail().x)
        owner = self.owner()
        if owner is not None:
            self.inner.autoscroll = bool(owner.autoscroll)
            self.inner.on_link = owner.on_link
        im.begin_child(
            self.ident,
            im.ImVec2(wide, self.height_for(wide)),
            0,
            im.WindowFlags_.horizontal_scrollbar.value,
        )
        try:
            with _DRAWING:
                whole = bool(self.inner.draw(palette=palette, width_px=wide))
            right = self._right()
            if right > wide + 0.5:
                # Glyphs are not items: the child is told how far the table reaches.
                at = im.get_cursor_pos()
                im.dummy(im.ImVec2(right, 0.0))
                im.set_cursor_pos(at)
            if self.span is not None:
                with _ASKING:
                    rects = self.inner.span_rects(0, *self.span)
                if rects:
                    self.span = None
                    im.set_scroll_x(max(0.0, rects[0][0] - wide / 3.0))
        finally:
            im.end_child()
        return whole


class _Hosts:
    """
    What a markdown view's ``host_for`` is, in a settled document and a stream
    alike: a block ``_captioned`` marked as a figure goes to the figure host
    (``figure_host.figure_for``), where ``diffs`` a block it marked for a diff
    view goes to ``_Fences``, and a table goes to a ``TableChild``. Nothing else
    is hosted.

    ``diffs`` is the diff rule as it was: a settled document's views where the
    diff view is adopted, a stream's only once it is closed (``Stream._ink``).
    A figure needs no such rule here, because no block is marked as one until it
    has settled (``_Captioned``).
    """

    __slots__ = ("diffs",)

    def __init__(self, diffs: bool) -> None:
        self.diffs = diffs

    def __call__(self, view: Any, number: int, block: Any) -> Any:
        from imscribe import MarkdownTable

        from . import figure_host as figures_host

        if isinstance(getattr(block, "language", None), figures_host.FigureMark):
            return figures_host.figure_for(view, number, block)
        if isinstance(block, MarkdownTable):
            was = view.hosted(number)
            if isinstance(was, TableChild) and was.inner.theme is view.theme:
                if was.block != block:
                    was.block = block
                    with _HANDING:
                        was.inner.set_document((block,))
                return was
            return TableChild(view, block)
        if self.diffs:
            return _fences()(view, number, block)
        return None


_HOSTS = (_Hosts(False), _Hosts(True))


def _hosts(diffs: bool) -> _Hosts:
    """
    The dispatcher a markdown view is given, with or without the diff view.
    """
    return _HOSTS[diffs]


def _ink(entry: _Entry, frame: int) -> None:
    """
    Lay each coloured part's ink over its blocks, in the theme that is live.

    The library drops the inks of a block an edit replaced and keeps the rest,
    so every view is inked whole whenever its parts or the theme changed. A
    block the frame's lexing budget is spent for is left plain and kept in
    ``entry.pending``; a later frame inks those alone, so a document of many
    fences is coloured over a few frames and each is lexed once. An entry drawn
    in one ink (``_Entry.bare``) colours no token. The warnings set above a
    hosted diff are in the warn ink whatever the part's ink (``_Warned``).
    """
    current = ui_theme.current()
    accent = ui_theme.P.accent.u32
    inks = None if entry.bare else themes.syntax_inks()
    work: list[tuple[_Segment, set[int] | None]]
    if entry.inked is not current:
        work = [(segment, None) for segment in entry.segments]
    else:
        left: dict[int, set[int]] = {}
        for segment, block in entry.pending:
            left.setdefault(id(segment), set()).add(block)
        work = [(segment, left[id(segment)]) for segment in entry.segments if id(segment) in left]
    pending: list[tuple[_Segment, int]] = []
    for segment, only in work:
        view = segment.view
        if view is None:
            continue
        with _INKING:
            if only is None:
                view.clear_colours()
            texts = [str(text) for text in view.texts]
            hosted = set(view.hosts)
        for block, index in enumerate(segment.owner):
            target, at = view, block
            if block in hosted:
                with _INKING:
                    widget = view.hosted(block)
                    if isinstance(widget, TableChild) and only is None:
                        widget.inner.clear_colours()
                if not isinstance(widget, TableChild):
                    # A diff view's inks are its own.
                    continue
                target, at = widget.inner, 0
            if only is not None and block not in only:
                continue
            ink = _colour(entry.parts[index].colour)
            if ink is None and segment.literal:
                # The text's own ink, as ImGui draws it, and not the code role's.
                ink = ui_theme.P.text
            # A fence's info string is told from its code by ink, and the code
            # coloured by token where it names its language (``syntax``).
            said = segment.captions.get(block, 0)
            own = None if ink is None else ink.u32
            spans = _LEXING.spans(frame, texts[block], said, accent, own, inks)
            if spans is None:
                pending.append((segment, block))
                if only is not None:
                    continue
                spans = syntax.block_spans(texts[block], said, accent, own, None)
            spans = _warned(spans, segment.warned.get(block))
            if spans:
                with _INKING:
                    target.set_colours(at, spans)
    entry.pending = pending
    entry.inked = current


class _Lexing:
    """
    How long a frame has spent lexing, across every view it inks, and the
    budget past which a block that would be lexed is left plain for a later
    frame. A lex is not cut short: a frame spends at most the budget and the
    one lex that crossed it, and a block is at most ``syntax.BOUND``
    characters, some 150 ms of the slowest lexer measured. The budget is half
    a 60 Hz frame, the most a frame can give away and still be drawn on time
    with the rest of the window's work; a fence of a few hundred lines is
    some 10 ms, so most frames colour one or two fences each.
    """

    BUDGET = 0.008

    def __init__(self) -> None:
        self.frame = -1
        self.spent = 0.0
        self.clock: Callable[[], float] = time.perf_counter

    def spans(
        self,
        frame: int,
        text: str,
        said: int,
        accent: int,
        ink: int | None,
        inks: themes.SyntaxInks | None,
    ) -> tuple[syntax.Span, ...] | None:
        """
        ``syntax.block_spans``, or ``None`` where it would lex and this frame
        has spent its budget.
        """
        if not syntax.needs_lex(text, said, ink, inks, accent=accent):
            return syntax.block_spans(text, said, accent, ink, inks)
        if frame != self.frame:
            self.frame, self.spent = frame, 0.0
        if self.spent >= self.BUDGET:
            return None
        began = self.clock()
        try:
            return syntax.block_spans(text, said, accent, ink, inks)
        finally:
            self.spent += self.clock() - began


_LEXING = _Lexing()


@contextmanager
def _native_font(im: Any, part: Part) -> Iterator[None]:
    """
    The font ImGui draws a part that is not markdown in: the chrome's for a role
    that is monospace by nature, the library's own entry for the proportional
    face otherwise, at the role's pixel height.
    """
    proportional = roles.style(part.role).slot is Slot.PROPORTIONAL
    im.push_font(
        gate.face_font("PROSE") if proportional else None, gate.pushed(roles.px(part.role))
    )
    try:
        yield
    finally:
        im.pop_font()


def _native(im: Any, part: Part, wide: float) -> None:
    """
    One part that is not markdown, drawn by ImGui exactly as written.

    ``Kind.LITERAL`` is never broken: the window scrolls sideways to a long line
    if it was opened to. In a monospace role its tabs are drawn to the stops
    the library sets them to (``at_tab_stops``).
    """
    with _native_font(im, part):
        literal = part.kind is Kind.LITERAL
        text = part.text
        if literal and "\t" in text and roles.style(part.role).slot is Slot.MONOSPACE:
            text = at_tab_stops(im, text)
        im.push_style_color(im.Col_.text.value, (_colour(part.colour) or ui_theme.P.text).vec4)
        im.push_text_wrap_pos(-1.0 if literal else im.get_cursor_pos_x() + wide)
        try:
            im.text_unformatted(text)
        finally:
            im.pop_text_wrap_pos()
            im.pop_style_color()
    if part.tight:
        # ImGui has put its item spacing under the text; a tight part has none.
        im.set_cursor_pos_y(im.get_cursor_pos_y() - im.get_style().item_spacing.y)


def _show(
    im: Any,
    entry: _Entry,
    wide: float,
    palette: Any,
    on_link: Callable[[str], None] | None,
    host: Host | None = None,
) -> float:
    """
    Draw every part at the cursor. Returns where the last of them ended, in
    pixels down the screen: the foot of the text, with no spacing under it.
    """
    foot = float(im.get_cursor_screen_pos().y)
    for segment in entry.segments:
        top = float(im.get_cursor_screen_pos().y)
        if segment.view is None:
            index = segment.parts[0]
            part = (entry.written or entry.parts)[index]
            drew = host(index, part) if segment.hosted and host is not None else False
            if drew is None or (not drew and isinstance(part, HostOnly)):
                segment.band = (top, top)
                continue
            if not drew:
                _native(im, part, wide)
            foot = float(im.get_item_rect_max().y)
        else:
            foot = _show_view(im, segment, wide, palette, on_link, entry.links)
            if segment.literal and entry.parts[segment.parts[0]].tight:
                im.set_cursor_pos_y(im.get_cursor_pos_y() - im.get_style().item_spacing.y)
        segment.band = (top, foot)
    return foot


def _show_view(
    im: Any,
    segment: _Segment,
    wide: float,
    palette: Any,
    on_link: Callable[[str], None] | None,
    links: LinkContext | None = None,
) -> float:
    """
    Draw one of the library's views at the cursor and tell the window how far
    right its text runs. Returns the view's foot, in pixels down the screen.

    A markdown view follows a link through ``_handler_for(on_link, links)``; a literal one
    is handed none, whatever its document's caller passed.
    """
    with _DRAWING:
        segment.view.on_link = None if segment.literal else _handler_for(on_link, links)
        segment.whole = bool(segment.view.draw(palette=palette, width_px=wide))
    foot = float(im.get_item_rect_max().y)
    _say_a_refusal(im, segment.view)
    reach = _reach(segment, wide)
    if reach > wide + 0.5:
        # Glyphs on a draw list are not items: text past the measure adds
        # nothing to the window's scroll range by being drawn. The window is
        # told, with the cursor left where it was.
        at = im.get_cursor_pos()
        im.dummy(im.ImVec2(reach, 0.0))
        im.set_cursor_pos(at)
    return foot


def _say_a_refusal(im: Any, view: Any) -> None:
    """
    A tooltip with why the link under the mouse would not be followed, where the
    view's handler is the app's and its policy refuses it.

    The library draws a link in the link ink, with the hand cursor, in any view
    that has a handler; a click on one the policy refuses would otherwise do
    nothing anyone sees. ``hovered_link`` is the library's hit test of the last
    draw, which it answers with or without a handler.
    """
    followed = view.on_link
    if not isinstance(followed, _Followed) or (followed.refusal is None and followed.hint is None):
        return
    with _ASKING:
        hovered = view.hovered_link
    if hovered is None:
        return
    if followed.hint is not None:
        said = followed.hint(hovered)
    else:
        assert followed.refusal is not None
        reason = followed.refusal(hovered)
        said = None if reason is None else f"not opened: {reason}"
    if said is not None:
        im.set_tooltip(said)


_WIDEST_EM = 1.5
"""
More than the widest character is, as a multiple of the pixel height it is set
at. Measured in pptmstr on 2026-10-12 over 1,850 characters of Latin, Greek,
Cyrillic, punctuation and symbols in a first-level heading: the widest is
U+2031 at 1.21, and a capital ``W`` is 0.75.
"""


def _tallest_px() -> float:
    """
    The tallest pixel height any text of a document is set at: a role's own, or
    the first heading level's over the heading role's.
    """
    heading = roles.px(Role.HEADING) * max(scale for _, scale, _, _ in themes.HEADINGS)
    return max(heading, *(roles.px(role) for role in Role))


def _reach(segment: _Segment, wide: float) -> float:
    """
    How far right of its left edge a view's text reaches at the measure it was
    just drawn at, in pixels: past ``wide`` where something could not be broken.

    The library breaks a line at a space and nowhere else, never breaks code, and
    does not say how wide the result is (requests P10 and P12). It is asked where
    it set the lines of the blocks that could run over -- code, a table, and text
    holding a run with no space in it that would not fit at ``_WIDEST_EM`` of
    the tallest text a character -- once for a revision of the view at a
    measure, since asking lays those blocks out: about 0.05 ms a block,
    measured on a document of 370.
    """
    view = segment.view
    held = segment.reach
    with _ASKING:
        revision = view.revision
    if held is not None and held[0] == revision and held[1] == wide:
        return held[2]
    reach = 0.0
    longest = wide / (_WIDEST_EM * _tallest_px())
    with _ASKING:
        hosted = set(view.hosts)
        texts = tuple(view.texts)
        blocks = tuple(view.blocks)
        roles_of = [view.block_role(block) for block in range(len(texts))]
    for block, text in enumerate(texts):
        if block in hosted:
            # A diff view scrolls its own rows and is as wide as the measure.
            continue
        role = roles_of[block]
        # A display formula is never broken, and its source's words say
        # nothing of how wide it is set.
        formula = block < len(blocks) and _is_formula(blocks[block])
        if role == "TABLE":
            with _ASKING:
                geometry = view.table_geometry(block)
                right = None if geometry is None else float(geometry.max[0])
            if right is not None:
                reach = max(reach, right)
        elif role == "CODE" or formula or any(len(word) > longest for word in text.split()):
            with _ASKING:
                rights = [float(line.right) for line in view.set_lines(block, block + 1)]
            reach = max(reach, *rights) if rights else reach
    segment.reach = (revision, wide, reach)
    return reach


def _estimate(im: Any, entry: _Entry, wide: float) -> float:
    """
    How tall the parts will be ``wide`` across, before anything is drawn: what a
    capped view's child is opened at on its first frame. The library's answer
    for a view is its own estimate until the text has been in sight.
    """
    gap = im.get_style().item_spacing.y
    tall = under = 0.0
    for segment in entry.segments:
        if segment.view is None and isinstance(entry.parts[segment.parts[0]], HostOnly):
            # The host's alone, and drawn only once the document is.
            continue
        # The spacing under a part counts only when another part follows it.
        tall += under
        if segment.view is not None:
            with _ASKING:
                tall += float(segment.view.layout_for(wide))
            literal = segment.literal and entry.parts[segment.parts[0]].tight
            under = 0.0 if literal else gap
            continue
        part = (entry.written or entry.parts)[segment.parts[0]]
        with _native_font(im, part):
            wrap = -1.0 if part.kind is Kind.LITERAL else wide
            tall += float(im.calc_text_size(part.text, wrap_width=wrap).y)
        under = 0.0 if part.tight else gap
    return tall


def _inner(im: Any, wide: float) -> float:
    """
    The measure inside a capped child ``wide`` across (``_capped``).
    """
    return max(_MIN_WIDTH_PX, wide - float(im.get_style().scrollbar_size))


def _capped(
    im: Any,
    key: Hashable,
    entry: _Entry,
    wide: float,
    cap: float,
    palette: Any,
    on_link: Callable[[str], None] | None,
    host: Host | None = None,
) -> None:
    """
    The parts in a child as tall as they are, up to ``cap``, which scrolls past it.

    The child's measure leaves room for a scrollbar whether or not one is
    showing, so the text is not broken again on the frame one appears.
    """
    style = im.get_style()
    inner = _inner(im, wide)
    if entry.natural is None or entry.natural[1] != inner:
        entry.natural = (_estimate(im, entry, inner), inner)
    tall = max(1.0, min(entry.natural[0], float(cap)))
    im.begin_child(
        f"##typeset:{key!r}",
        im.ImVec2(wide, tall),
        0,
        im.WindowFlags_.horizontal_scrollbar.value,
    )
    try:
        top = float(im.get_cursor_screen_pos().y)
        content = _show(im, entry, inner, palette, on_link, host) - top
        if im.get_scroll_max_x() > 0.0:
            # A scrollbar along the bottom takes its height out of the child.
            content += style.scrollbar_size
        entry.natural = (max(0.0, content), inner)
    finally:
        im.end_child()


_Link = Callable[[str], None] | None


def _same_links(held: LinkContext | None, given: LinkContext | None) -> bool:
    return held is given or held == given


def _take(
    entry: _Entry,
    parts: Sequence[Part],
    on_link: _Link,
    apart: bool,
    literal: bool,
    bare: bool,
    links: LinkContext | None = None,
) -> None:
    """
    Hold ``parts`` in ``entry``, made into views (``_open``) unless they are what it holds.

    Another ``links`` is another reading of the same text, so what was read is dropped:
    a context the pane holds across frames is the same object and costs a comparison.
    """
    moved = not _same_links(entry.links, links)
    if entry.token is not parts or entry.bare is not bare or moved:
        given = parts if isinstance(parts, tuple) else tuple(parts)
        if given != entry.parts or entry.bare is not bare or moved:
            entry.apart, entry.literal, entry.bare = apart, literal, bare
            if moved:
                entry.links, entry.read, entry.wanted = links, {}, {}
            _open(entry, given, on_link)
        entry.token = given


def _draw(
    cache: ViewCache,
    key: Hashable,
    kind: str,
    parts: Sequence[Part],
    *,
    width: float | None,
    height_cap: float | None,
    ink: Color | None = None,
    on_link: Callable[[str], None] | None = None,
    apart: bool = False,
    literal: bool = False,
    host: Host | None = None,
    links: LinkContext | None = None,
) -> float:
    """
    Draw what is held under ``key`` for ``parts``, building what changed. The
    height claimed.
    """
    from imscribe import TypesetUnavailable

    im = _frame()
    entry = cache._held(key, kind)
    frame = im.get_frame_count()
    if entry.frame == frame:
        return _said(im, f"typeset: {key!r} drawn twice in one frame", ui_theme.P.danger)
    entry.frame = frame
    top = im.get_cursor_pos().y
    try:
        wide = _width(im, width)
        noted = gate.noted()
        entry.measure = wide if height_cap is None else _inner(im, wide)
        _take(entry, parts, on_link, apart, literal, ink is not None, links)
        if _facts_changed(entry):
            # A file a link's view left as text is there now, or one it marked is
            # not: read again, once, with what is known.
            entry.read, entry.wanted = {}, {}
            _open(entry, entry.parts, on_link)
        if entry.fits and _scales(entry.fits, entry.measure) != entry.scales:
            # A formula's scale changed with the measure: its views are handed
            # their blocks again, read as they were, and lay out only what changed.
            _open(entry, entry.parts, on_link)
        if entry.inked is not ui_theme.current() or entry.pending:
            _ink(entry, frame)
        if entry.unset is not None:
            _said(im, f"typeset: the library {entry.unset} - shown as written", ui_theme.P.warn)
        if height_cap is None:
            _show(im, entry, wide, themes.palette(ink), on_link, host)
        else:
            _capped(im, key, entry, wide, height_cap, themes.palette(ink), on_link, host)
        entry.missing = 0
        short = None if entry.unset is not None else _short(entry, noted)
        if short == _NOT_ALL_SET and _formulas_refused(entry):
            # A formula the library refused in the view: no line is answered
            # for in this frame, and from the next that fence is code under its
            # reason, the rest still the library's.
            entry.missing = sum(part.text.count("\n") + 1 for part in parts)
            entry.read = {}
            _open(entry, entry.parts, on_link)
        elif short is not None:
            # What is on screen is less than was handed over: no line of it
            # is answered for in this frame, and the next is ImGui's.
            entry.missing = sum(part.text.count("\n") + 1 for part in parts)
            _said(im, f"typeset: the library {short}", ui_theme.P.warn)
            _as_written(entry, short)
    except TypesetUnavailable as stopped:
        gate.stopped(stopped)
        # Of the parts handed in, and not of ``entry.parts``: an entry holds
        # its parts only once every view of them was made, and the library can
        # refuse the first.
        entry.missing = sum(part.text.count("\n") + 1 for part in parts)
        _said(im, f"typeset text stopped: {stopped}", ui_theme.P.warn)
    entry.height = float(im.get_cursor_pos().y - top)
    return entry.height


def markdown(
    cache: ViewCache,
    key: Hashable,
    source: str,
    *,
    width: float | None = None,
    height_cap: float | None = None,
    ink: Color | None = None,
    on_link: Callable[[str], None] | None = None,
    demote: int = 0,
    links: LinkContext | None = None,
) -> float:
    """
    A markdown document at the cursor: selectable, culled, as wide as the window.
    Returns the height it claimed.

    The source is read when it changes and laid out when the width does; a frame
    where neither moved costs the draw of what is on screen. A source that
    changes keeps its view.

    ``height_cap`` puts a document taller than it in a scrolling child of that
    height; a shorter one takes only its own. ``ink`` draws everything in one
    colour: no fence's code is coloured by token or told it is too long to be,
    and a fence's info string keeps its accent, as in a stream drawn in an ink
    (``Stream.draw``). ``demote`` sets headings that many levels down (``Part.demote``).
    ``on_link`` is called with a link's destination on a click. ``links`` says whose
    words the source is, and so which files its links may open (``document``).
    """
    return _draw(
        cache,
        key,
        "markdown",
        (Part(source, demote=demote),),
        width=width,
        height_cap=height_cap,
        ink=ink,
        on_link=on_link,
        links=links,
    )


def document(
    cache: ViewCache,
    key: Hashable,
    parts: Sequence[Part],
    *,
    width: float | None = None,
    height_cap: float | None = None,
    on_link: Callable[[str], None] | None = None,
    apart: bool = False,
    literal: bool = False,
    host: Host | None = None,
    links: LinkContext | None = None,
) -> float:
    """
    Several parts in sequence under one key, each read its own way and in its own
    ink. Returns the height claimed.

    Consecutive markdown parts are one view with one selection across them; a
    part that is not markdown is drawn by ImGui between views (the module
    docstring says why).

    **Pass a tuple, and the same one while nothing has changed**: the call then
    compares nothing. Any other sequence is compared part by part on every
    call. A part whose text is as it was is not read again, so parts that only
    changed their ink are inked and nothing is laid out.

    A table inside a coloured markdown part takes the part's ink in its cells.
    ``height_cap`` is ``markdown``'s.

    ``apart`` gives every markdown part a view of its own, for a pane whose
    parts arrive one at a time and were each on screen before they were parts
    (the log's runs). Joined, a part is set a block's gap under the markdown
    part before it, which is the library's and depends on what that part ends
    with; apart, it is ImGui's item spacing under the view before it, as it was
    when it was drawn alone, so it does not move when it becomes a part. The
    price is the selection, which then ends with each part. Taken when the
    parts are read: the same for every call under a key.

    ``literal`` lets the library set a ``Kind.LITERAL`` part, as a code block of
    its own, where ``literal_unfit`` finds nothing against it; every other
    literal part, and every one without it, is ImGui's. **A caller asks for it,
    and no role brings it**: an approval's arguments are literal parts of the
    same roles and do not ask (the module docstring). Taken when the parts are
    read, as ``apart`` is.

    ``host`` draws each ``Hosted`` part where it falls (``Host``). It is asked
    in every draw, so what it draws can change from frame to frame with the
    parts unchanged.

    ``links`` is the context of the session whose words the markdown parts are
    (``localfiles.LinkContext``): with it, and the shell installed
    (``follow_local_links``), a link to a local file is followed through the local
    gate and its facts are read as the parts are, as ``gate.read`` says. A context
    held across frames is the same object and costs a comparison; another is another
    reading of the same text. Without, as ever: every local destination is refused.
    A literal part is never a link, whatever is passed.
    """
    return _draw(
        cache,
        key,
        "document",
        parts,
        width=width,
        height_cap=height_cap,
        on_link=on_link,
        apart=apart,
        literal=literal,
        host=host,
        links=links,
    )


def plain(
    cache: ViewCache,
    key: Hashable,
    text: str,
    *,
    mono: bool = True,
    wrap: bool = False,
    exact: bool = False,
    colour: Color | None = None,
    width: float | None = None,
    height_cap: float | None = None,
    role: Role = Role.LITERAL,
    literal: bool = False,
) -> float:
    """
    Text that is not markdown, set exactly as written: an asterisk is an asterisk.

    Drawn by ImGui (the module docstring says why), so it is not selectable,
    unless ``literal`` asks for the library and the library is measured to keep
    its columns.

    - ``wrap=False`` (the default): every source line is one line, spacing and
      indentation kept to the column. A line longer than the window is not
      broken; the window scrolls to it if it was opened with
      ``horizontal_scrollbar`` (with ``height_cap``, the child made here does).
    - ``wrap=True``: broken to the window, at a space where the line has one. Every
      character is kept. ``exact`` changes nothing while ImGui draws; with
      ``literal`` and ``exact`` the library sets it, wrapped.

    ``colour`` is the ink; the default is the theme's text. ``role`` is whose
    size the text is set in; ``mono=False`` with ``wrap`` is ``Role.PROSE``, in
    the proportional face. ``literal`` is ``document``'s: with ``wrap=False``, or
    with ``wrap`` and ``exact``, the library sets the text where ``literal_unfit``
    finds nothing against it, and it is then selectable.
    """
    if wrap and not exact:
        kind = Kind.WRAPPED
        if not mono:
            role = Role.PROSE
    else:
        kind = Kind.WRAPPED_EXACT if wrap else Kind.LITERAL
    return _draw(
        cache,
        key,
        "plain",
        (Part(text, kind, colour, tight=True, role=role),),
        width=width,
        height_cap=height_cap,
        literal=literal,
    )


RowInks = tuple[tuple[int, int, Color], ...]
"""
The inks of one row of ``rows``: half-open character ranges of its text, each
in its own colour. A character no range covers is in the library's code ink,
so a caller covers every character it draws.
"""

BLANK_ROW = " "
"""
What an empty row is set as. The library sets a block with no text as nothing,
with no height and no place in a copy, so an empty row is handed over as one
space and taken back out of every copy (``_rows_copy``).
"""


def rows(
    cache: ViewCache,
    key: Hashable,
    given: tuple[tuple[str, RowInks], ...],
    *,
    role: Role = Role.LITERAL,
    wrap: bool = False,
) -> bool:
    """
    Rows of literal text, each in inks of its own, as one view of the library's
    with one selection across them: a tool block's command or output. True when
    the library drew them, false when nothing was drawn and the caller is to
    draw them itself.

    ``wrap`` breaks a row longer than the window to it, as a ``Kind.WRAPPED_EXACT``
    part is broken (``literal_unfit``): at a space where the row has one, the
    continuation hung 1.5 em, every character kept, and a copy of the row as it
    was given. Each continuation line is one ``themes.literal_line`` lower than
    the last (``fixed_line_height``), so the rows stand as tall as their first
    lines would in ImGui and that many pitches more (``_wrapped``). A row that
    fits is set where it is set unbroken.

    **Drawn where ImGui would have drawn the rows** as lines of text in the code
    face (``font(Weight.CODE)``) at the role's size, one under another with the
    window's item spacing between: each glyph on the pixel ImGui puts it on,
    and the cursor and the window's extent left where ImGui's lines would leave
    them (``_stand``), so a caller can draw either and the rest of its window
    does not move.

    Each row is a host code block of its own in the role's literal style, set as
    a literal part is (``literal_unfit``), with the room under it that makes the
    next row one ImGui line and the item spacing lower. One block a row and not
    one block of all of them because the library puts a line's baseline three
    quarters of the way down it: rows 2 px apart at 16 px are 18 px lines, and
    every baseline of an 18 px line is on a half pixel, which rounds a row a
    pixel off where its block is low enough down the screen.

    A copy is the rows' text, one line break between rows, an empty row empty
    (``BLANK_ROW``), whether by the view's own Ctrl+C or ``ViewCache.selected``.

    False, and nothing drawn, where:

    - a row is one the library would not set as written (``literal_unfit``),
      in this draw and every later one under the key;
    - the key was drawn already this frame (two panes over one log);
    - the library set less than it was handed in an earlier draw under the key:
      every draw after that one is the caller's;
    - the library stopped before it drew anything. Where it stopped after, the
      rows were drawn and the answer is true; the next frame is ImGui's anyway.
    """
    from imscribe import MarkdownCode, TypesetUnavailable

    im = _frame()
    entry = cache._held(key, "rows")
    frame = im.get_frame_count()
    if entry.frame == frame or entry.unset is not None or not given:
        return False
    entry.frame = frame
    gap = float(im.get_style().item_spacing.y)
    token = (given, gap, role, wrap)
    drawn = False
    kind, overflow = (Kind.WRAPPED_EXACT, "wrap") if wrap else (Kind.LITERAL, "grow")
    try:
        if entry.token != token:
            texts = tuple(text for text, _ in given)
            unfit = (literal_unfit(Part(text, kind, role=role)) for text in texts)
            why = next((said for said in unfit if said is not None), None)
            if why is not None:
                entry.unset = why
                return False
            view = entry.view
            if view is None:
                with _MAKING:
                    view = gate.literal_view(themes.document_theme(), overflow)
            style = _row_style(role, gap)
            with _HANDING:
                view.set_code_overflow(overflow)
                view.on_link = None
                view.host_for = None
                view.separator = "\n"
                view.copy_as = _rows_copy(texts)
                view.set_document([MarkdownCode(style, text or BLANK_ROW) for text in texts])
            with _INKING:
                view.clear_colours()
                for block, (_, inks) in enumerate(given):
                    if inks:
                        view.set_colours(block, [(lo, hi, ink.u32) for lo, hi, ink in inks])
            blocks = tuple(range(len(given)))
            entry.parts = tuple(Part(text, Kind.LITERAL, role=role, tight=True) for text in texts)
            entry.segments = [_Segment(blocks, view, blocks, literal=True)]
            entry.token = token
        noted = gate.noted()
        segment = entry.segments[0]
        window = im.internal.get_current_window()
        start = im.get_cursor_screen_pos()
        held = (window.dc.cursor_max_pos, window.dc.ideal_max_pos)
        held = (im.ImVec2(held[0].x, held[0].y), im.ImVec2(held[1].x, held[1].y))
        wide = _width(im, None)
        im.set_cursor_screen_pos(im.ImVec2(start.x, start.y + _drop(im, role)))
        with _DRAWING:
            segment.whole = bool(segment.view.draw(palette=themes.palette(), width_px=wide))
        drawn = True
        right = start.x + _reach(segment, wide)
        tall = len(given) * (roles.px(role) + gap) - gap
        if wrap:
            tall += _wrapped(segment, wide) * themes.literal_line(role)
        _stand(im, window, start, held, right, tall)
        entry.missing = 0
        short = _short(entry, noted)
        if short is not None:
            entry.missing = len(given)
            entry.unset = short
    except TypesetUnavailable as stopped:
        gate.stopped(stopped)
        entry.missing = len(given)
    return drawn


def _wrapped(segment: _Segment, wide: float) -> int:
    """
    How many lines a ``rows`` view broken to the measure set past one a row, at
    the measure it was just drawn at: asked of the library once for a revision
    of the view at a measure, as ``_reach`` asks, since asking lays the rows out.
    """
    view = segment.view
    held = segment.continued
    with _ASKING:
        revision = view.revision
    if held is not None and held[0] == revision and held[1] == wide:
        return held[2]
    with _ASKING:
        count = len(view.set_lines()) - len(view.texts)
    segment.continued = (revision, wide, max(0, count))
    return segment.continued[2]


def _drop(im: Any, role: Role) -> float:
    """
    How much lower than the top of ImGui's line a ``rows`` view is drawn, for its
    glyphs to be where ImGui puts them: ImGui puts a baseline the code face's
    ascent below the line's top, and the library three quarters of its line
    down, rounded half up. Measured in pptmstr on 2026-10-17, glyph tops of
    ``xHg`` in both at every height from 12 to 24 px: 1 px at 12, 13, 14, 17
    and 18, 2 px at the rest, which this gives at each.
    """
    with font(Weight.CODE, roles.px(role)):
        ascent = float(im.get_font_baked().ascent)
    return max(0.0, ascent - math.floor(0.75 * themes.literal_line(role) + 0.5))


def _stand(
    im: Any, window: Any, start: Any, held: tuple[Any, Any], right: float, tall: float
) -> None:
    """
    Leave the cursor and the window's extent where ImGui's lines of a ``rows``
    view would: ``tall`` below ``start`` and the item spacing under that, and
    as far right as the longest row's text, ``right``.

    The view's own rectangle is not where those lines are. It is lower and
    taller by the drop and by what its line is taller than ImGui's, and as wide
    as the measure it was drawn at; out of sight it claims the measure it was
    last drawn at, which is wider than the window once a scrollbar takes room.
    A window grows to what is in it, so a block whose last row is a view would
    be taller, and one whose measure narrowed would grow a scrollbar. So the
    extent is put back to what it was before the view (``held``: the window's
    furthest and ideal extents), and a zero-sized item at the foot of the lines
    takes it as far as ImGui's lines would have, with the spacing under them,
    which is ImGui's own arithmetic.
    """
    dc = window.dc
    dc.cursor_max_pos = im.ImVec2(max(held[0].x, right), held[0].y)
    dc.ideal_max_pos = im.ImVec2(max(held[1].x, right), held[1].y)
    im.set_cursor_screen_pos(im.ImVec2(start.x, start.y + tall))
    im.dummy(im.ImVec2(0.0, 0.0))


def _row_style(role: Role, gap: float) -> Any:
    """
    The style a row of ``rows`` is set in: the role's literal style, with the
    room under it that puts the next row one ImGui line and ``gap`` lower.
    """
    from imscribe import sp_from_px

    under = max(0.0, roles.px(role) + gap - themes.literal_line(role))
    return replace(themes.literal_style(role), space_below=sp_from_px(under))


def _rows_copy(texts: tuple[str, ...]) -> Callable[[Any], str]:
    """
    What a copy of a ``rows`` view gives: the selection over ``texts``, which
    are the rows as given and not as handed over (``BLANK_ROW``).
    """

    def copy(view: Any) -> str:
        selection = view.selection
        if selection is None:
            return ""
        (first, start), (last, end) = selection
        out = []
        for block in range(first, last + 1):
            text = texts[block]
            low = min(start, len(text)) if block == first else 0
            high = min(end, len(text)) if block == last else len(text)
            out.append(text[low:high])
        return "\n".join(out)

    return copy


def stream(
    cache: ViewCache,
    key: Hashable,
    *,
    follow: bool = False,
    links: LinkContext | None = None,
) -> Stream:
    """
    The stream held under a key, made on first asking.

    Nothing is drawn here and the library is not asked for anything, so this
    does not raise where the library cannot draw. ``follow`` is taken when the
    stream is made. What arrived is read at the next draw (the module docstring
    has what that costs).

    ``links`` is ``document``'s, taken at each asking. A stream is read inside the
    library's own calls, so a path written bare in it is not a link until the run
    closes and is read as a document; a link written ``[x](path)`` is followed from
    the start, and its tooltip says what is known of it.
    """
    entry = cache._entries.get(key)
    if entry is None or entry.kind != "stream" or entry.stream is None:
        entry = cache._entries[key] = _Entry("stream", roles._STATE.epoch)
        entry.stream = Stream(entry, follow)
    elif entry.epoch != roles._STATE.epoch:
        # Another face or size: the text is set again, in the theme there is now.
        entry.epoch = roles._STATE.epoch
        entry.stream._forget()
    entry.links = links
    return entry.stream


def line_height(*, mono: bool = True, role: Role | None = None) -> float:
    """
    The pitch of one line of a role's text as it is drawn, in pixels: to turn "at
    most 24 lines" into a ``height_cap``.

    With no ``role`` it is literal text's, or prose's with ``mono=False``. A line
    the library sets may be taller than its pitch where a glyph on it is (request
    P13), so a cap in lines is near a whole line and not on one.
    """
    if role is None:
        role = Role.LITERAL if mono else Role.PROSE
    return themes.line_height(role)


_WEIGHT_FACE: dict[Weight, str] = {
    Weight.REGULAR: "PROSE",
    Weight.BOLD: "PROSE_BOLD",
    Weight.ITALIC: "PROSE_ITALIC",
    Weight.BOLD_ITALIC: "PROSE_BOLD_ITALIC",
    Weight.CODE: "CODE",
    Weight.CODE_BOLD: "CODE_BOLD",
}

_MONO_FACE: dict[Weight, str] = {
    Weight.REGULAR: "CODE",
    Weight.BOLD: "CODE_BOLD",
    Weight.ITALIC: "CODE",
    Weight.BOLD_ITALIC: "CODE_BOLD",
    Weight.CODE: "CODE",
    Weight.CODE_BOLD: "CODE_BOLD",
}
"""
The library's face for each weight, by the name of its ``Face`` member, where
``Role.LABEL`` is proportional and where it is monospace.
"""


def imfont(weight: Weight) -> Any:
    """
    The ``ImFont`` a weight's native line is drawn in, or ``None``, which
    ``push_font`` reads as "keep the current font": the UI font.

    The library's own atlas entry for the face (``gate.face_font``). Without a
    bold monospace file the bold is given up and the columns kept.
    """
    monospace = roles.style(Role.LABEL).slot is Slot.MONOSPACE
    face = (_MONO_FACE if monospace else _WEIGHT_FACE)[weight]
    if face == "CODE_BOLD" and not themes._bold_monospace():
        face = "CODE"
    return gate.face_font(face)


@contextmanager
def font(weight: Weight, size: float | None = None) -> Iterator[None]:
    """
    Push a typeset face for ordinary ImGui widgets: a table cell, a header line.

        with typeset.font(typeset.Weight.BOLD):
            imgui.text_unformatted(title)

    What a pane uses when the honest layout is a native table with cells in the
    document's faces. Text drawn this way is an ImGui item: not selectable, and
    wrapped by ImGui if at all. ``size`` is the pixel height drawn, as a role's
    is, and not ``push_font``'s base (``gate.pushed``).

    **A native line has one font and no fallback.** A typeset view borrows a
    character its face lacks from another face; ImGui does not, and draws its
    replacement glyph. Keep a character the prose faces lack (``→``, ``✓``, box
    drawing) out of a line set in a prose weight, or set the line in
    ``Weight.CODE``.
    """
    im = _frame()
    im.push_font(imfont(weight), gate.pushed(roles.px(Role.LABEL) if size is None else size))
    try:
        yield
    finally:
        im.pop_font()


def label(
    text: str,
    *,
    weight: Weight = Weight.BOLD,
    colour: Color | None = None,
    size: float | None = None,
) -> None:
    """
    One unwrapped line in a typeset face: a row title, a key in a key-value block.

    One font, no fallback: see ``font`` for which characters a prose weight cannot draw.
    """
    im = _imgui()
    with font(weight, size):
        if colour is None:
            im.text_unformatted(text)
        else:
            im.text_colored(colour.vec4, text)


_LIBRARY_FACES = {
    "PROSE": ("Roboto", "Roboto-Regular.ttf"),
    "PROSE_BOLD": ("Roboto", "Roboto-Bold.ttf"),
    "PROSE_ITALIC": ("Roboto", "Roboto-RegularItalic.ttf"),
    "PROSE_BOLD_ITALIC": ("Roboto", "Roboto-BoldItalic.ttf"),
    "CODE": ("Inconsolata-Medium.ttf",),
}
"""
The files the library sets each face in when nothing is registered for it, under
the imgui-bundle wheel's fonts directory. The library's own answer is behind its
facade (``imscribe.fontfiles.font_file``), which the seam does not reach past
for this; ``tests/test_figure_host.py`` holds the two to one answer.
"""


def figure_fonts() -> Fonts:
    """
    The faces a figure's text is set in (``figures.render.Fonts``): the prose faces
    and the code face, as the library sets them now, a registered file before the
    library's own. Reads only; safe off the GUI thread.
    """
    from imscribe import Face, registered_fonts

    from ...figures.render import Fonts

    held = registered_fonts()
    bundle = roles._bundle_fonts()

    def path(name: str) -> str:
        registered = held.get(Face[name])
        return str(registered if registered is not None else bundle.joinpath(*_LIBRARY_FACES[name]))

    files = tuple(dict.fromkeys(path(name) for name in _LIBRARY_FACES))
    return Fonts(files=files, sans=path("PROSE"), mono=path("CODE"))
