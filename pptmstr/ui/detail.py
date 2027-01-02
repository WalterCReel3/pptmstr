"""
DETAIL: the whole of the thing under the cursor, with nothing clipped.

**This is not the DETAIL pane the inbox replaced.** That one was a second cursor:
``review.selected`` was independently assignable, so the diff on screen could
belong to a different agent than the row about to be approved. This pane reads
``focus.obligation`` and has no selection of its own -- like CONTEXT, it is a
projection of the one cursor, and it offers no way to move it. Nothing here can
disagree with the inbox, because there is nothing here to disagree *with*.

It exists because the inbox row is a **scanning** surface and clipping is what
makes scanning work. Fixed columns and ``ellipsis`` are why a queue of twenty rows
is readable at a glance; they are also why a Bash command, a rejected Edit anchor
or a stack trace goes off the right edge. Two surfaces with opposite rules beats
one surface compromising between them.

Two kinds of loss are being repaired here, and only one is about pixels:

* **Pixel clipping.** ``ellipsis`` in the row, ``ChildFlags_.borders`` bodies of a
  fixed height, and no wrap in the expanded raw-args fallback.
* **Clipping at the source.** ``gate.park.summarize`` cuts to 90 characters before
  the store ever sees the string, so for a Bash call the summary in the row is a
  *lossy* rendering of ``raw_args["command"]`` and no amount of window width
  recovers it. The arguments block below is the only place the full call exists.

Wrapping rules out ``ImGuiListClipper`` -- wrapped rows have no uniform height for
it to step over (see ``transcript_pane`` for the same collision). So everything
here is bounded by count and **says when it truncated**. A pane whose whole purpose
is "nothing is lost" must not quietly lose things at the bottom.

## Two renderers

``typeset.enabled(Pane.DETAIL)`` chooses, per frame. Off, every body is ImGui text
as described above. On, **markdown is set by the typesetting library and
everything else is still ImGui's**, through the seam, in views held in
``DetailState.views``:

* **What the library sets**: a sub-agent's deliverable, a turn's prose settled
  or still arriving, and the prose argument of a parked call (a concern's body,
  a spawn's prompt, a plan). Prose breaks at its spaces, and text can be
  selected and copied from it.
* **What it does not**: a call's other arguments, and an error. Their columns
  are content, and by pptmstr's measurement the library does not keep a
  monospace column outside its diff view. They go through the seam, which
  hands text that is not markdown to ImGui. An argument or an error of several
  lines is set each line as written and the pane's child scrolls sideways to a
  long one; one of **one** line is wrapped to the pane.
* **A Bash call's command is in a well** of the ground a tool card is drawn on,
  ImGui's rows numbered a line each, a row the pane's edge cut marked as
  continuing (``command_view.command_block``): an approval's text is not the
  library's, and a break the pane made must not read as one the command has.
* **An approval's diff is the library's diff view where the library that is
  running keeps a column and every line fits the pane, and this pane's own
  lines, which wrap, where it does not**
  (``typeset.diff_adopted``, a measurement; ``typeset.diffs`` has the numbers,
  and on the library pptmstr is built against the answer is yes). See
  ``_diff`` for what differs between the two and what may not.
* **A body somebody wrote is read by ``typeset.prose_parts``**, the rule the inbox
  row, the board and the brief use, so a concern reads the same here and in its row.
* **A turn still arriving is a stream**, bounded from its start. See ``_narration``.
* **Nothing is built over more than one frame.** A text is read and laid out in
  the call that first draws it: 15 ms for 400 lines of markdown and 66 ms for
  2,000, once (``profile_seam.py``, in git history at ``5a547fb``, 2026-10-12, load
  average 0.4; ``HANDOFF-advtext.md`` has the table); a
  frame after that is 0.09 ms whatever the length, and a new width 7 ms at 2,000
  lines. So the bound on a document is ``review.SETTLED_LINES``, past which it
  shows its head and a button that sets the rest.
* **A parked call's arguments are held to that bound under either renderer**, and
  to no other: each argument is set as far as the bound, the lines past it are
  counted to ``review.body_shown``, and an approve waits until they are asked
  for (``_offer_rest``). This pane can be the only one showing a call, so what
  it leaves out it must be able to bring in.
* The ``copy`` button is unchanged and still carries the whole obligation.

The session's board is not here. It is ``board_pane``, which ships as a tab-mate
rather than a section -- a starting arrangement the operator is free to re-dock,
not a claim about where the board belongs. The reasoning is in that module.
"""

from __future__ import annotations

import pprint
import traceback
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, assert_never

from imgui_bundle import icons_fontawesome_6 as fa
from imgui_bundle import imgui

from .. import drawable
from ..bridge import Bridge
from ..channels.records import (
    THE_OPERATOR,
    WITHDRAW_PEER_TOOL,
    Channel,
    Pause,
    PauseParty,
    ThreadMark,
    ThreadWakeSpaced,
)
from ..channels.text import charter_edit_lines, message_marks, wall_said
from ..checkin import check_in_said
from ..command import Command, CommandId
from ..effects import peer_identity, peer_text
from ..gate.diff import DiffText
from ..gate.rows import command_shown, declared_provenance
from ..gate.tools import (
    PEER_DECISION_TOOL,
    PEER_FORWARD_TOOL,
    PEER_MESSAGE_TOOL,
    PEER_PAUSE_TOOL,
    PEER_PUBLISH_TOOL,
)
from ..ids import is_concern_id
from ..log import LOG
from ..model import (
    Answered,
    ApprovalNeeded,
    CallAbandoned,
    CheckInDue,
    CommandOwed,
    Concern,
    ConcernId,
    ConcernState,
    Decision,
    DecisionOwed,
    Dismissed,
    LinkThread,
    NodeId,
    Obligation,
    ObligationKind,
    PeerIndex,
    PeerMailHeld,
    PeerQuestionUnanswered,
    PendingApproval,
    QuestionPending,
    SessionFailed,
    Snapshot,
    ThreadDecision,
    ThreadMessage,
    ThreadParked,
    ThreadRow,
    Withdrawn,
    contract_marked,
    stated_flag,
)
from ..pending import version_note
from ..pendingtext import version_words
from ..theme import OBLIGATION_GLYPH, Color, P
from ..transcript import SegmentKind, Transcript
from . import (
    command_view,
    decision_view,
    fleet_find,
    history,
    inbox,
    review,
    rich_pane,
    typeset,
    widgets,
)
from . import focus as focus_mod
from .author_views import AuthorViews
from .blocks import Block, BlockCursor
from .clip import clip
from .effort_text import effort_line as effort_line
from .focus import FocusState, OnLink, resolves
from .session_menu import card_title, whose_move_text
from .widgets import author, author_document, clip_lines, format_elapsed, one_line

# The typeset views of the write request's requester texts that DETAIL draws,
# held here as the inbox row holds its own (``inbox._REQUESTERS``): they are two
# panes' and never one set.
_REQUESTERS = AuthorViews()

# Bounds. Generous, because a truncating detail pane is a contradiction, and every
# one of them announces itself in the pane when it bites.
#
# Prose has no bound here: ``rich_pane.draw`` windows by rendered line count and
# announces the drop itself, and a second character-level cap stacked on top of it
# would mean two policies and two differently-worded truncation notices over one
# body of text.
#
# How long a diff this pane draws a wrapped line to an item. Not a cut: a longer
# one is rows in a child that scrolls (``_diff_lines``).
_MAX_DIFF_LINES = 1200
# An error's bound, and only an error's: nothing is decided over one. A parked
# call's arguments are bounded by ``review.SETTLED_LINES`` and the rest offered.
_MAX_ERROR_CHARS = 20_000
# Narration is bounded by line, not by character: wrapped text has no uniform row
# height, so a character count predicts neither how much frame it costs nor how far
# it extends. Unbounded wrapped text is what stalls a frame -- the same bound, for
# the same reason, as transcript_pane's _WRAP_WINDOW. Not a statement about how
# tall the pane is; the panes dock and resize freely.
_NARRATION_LINES = 200
# Typeset only. How far a turn still arriving grows past ``_NARRATION_LINES`` before
# its start is cut again. A stream cannot let go of its head, so a new cut is the
# whole of what is kept read again in one frame: 15 ms for 400 lines, measured.
# Cutting at every line would pay that every line; one cut in two hundred does not.
# The bound itself is for the frames in between: a frame that reads a piece costs
# 0.7 ms with 400 lines held and 1.9 ms with 2,000, and a turn has no length limit.
_NARRATION_STEP = 200
# The narrowest content region in which two columns of a diff each hold a line of
# code: below it side-by-side is two columns of horizontal scrolling.
_SIDE_BY_SIDE_PX = 1000.0
# Characters of a pin's words kept on its chip before the chip's own clip.
_PIN_LABEL_CHARS = 48
# The longest single line set broken at its spaces; a longer one is one run of
# characters and is cut at the pane's edge.
_SENTENCE_CHARS = 2000
_EDITED_NOTICE = (
    "you have edited these arguments: everything below is the call as the agent "
    "made it, and approving sends YOUR EDIT instead"
)
_EDITED_UNPARSED = (
    "you have edited these arguments: everything below is the call as the agent "
    "made it, and YOUR EDIT is not a JSON object, so approving sends nothing until it parses"
)
_KIND_LABEL: dict[ObligationKind, str] = {
    ObligationKind.APPROVAL: "wants approval",
    ObligationKind.QUESTION: "is waiting on you",
    ObligationKind.FAILURE: "failed",
    ObligationKind.DECISION: "wants a decision",
    ObligationKind.COMMAND: "asks you to run a command",
    ObligationKind.PEER_QUESTION: "has a peer question unanswered",
    ObligationKind.PEER_HELD: "has peer mail held",
    ObligationKind.CHECK_IN: "has a pause's check-in due",
    ObligationKind.ABANDONED: "had a call given up at the gate",
}
# A header tooltip's wrap width, in font heights.
_TOOLTIP_EMS = 36.0
# A label's size where DETAIL is typeset, as a share of its words' (``_words``):
# the step a tool card's captions take below its text.
_LABEL_SCALE = 0.8
# The fewest lines of body a pane that acts keeps above its foot before the foot
# gives up the room a taller kind's controls would need (``_foot_height``).
_BODY_LINES = 3.0
# The lines a thread row is taken to fill until it is drawn (``widgets.RowHeights``):
# a heading, its marks, a subject and a few of a body.
_THREAD_ROW_LINES = 6.0
# The snapshot and link the thread last drew, and the index and thread read from them.
_HELD: tuple[Snapshot, Channel, PeerIndex, LinkThread] | None = None
# How much of one message's body, or one decision's text, the thread draws.
# A peer message's body is bounded where it is sent (``bus.MAX_TEXT_CHARS``);
# this bounds what one frame lays out, and says what it left.
_THREAD_BODY_CHARS = 24_000
# A posted message its link will not hand over, in place of its mark.
HELD_MARK = "posted; this link won't hand it over"
# Where a row waiting on the operator is acted on: the thread draws no controls.
PARKED_FROM_ROW = "approve or refuse it from its row in the inbox: nothing here acts"
# An open decision's state in its thread row: the operator answers it in NEEDS
# YOU, since nothing in the thread acts.
DECISION_OPEN = "open, waiting on you; answer it in NEEDS YOU"
# A link in backoff's thread line: what ends its spacing, since nothing here acts.
WAKE_SPACED_ENDS = (
    "your act on this link ends the spacing: a call across it, a decision raised on "
    "it, an edit or withdrawal of a message on it, its pause, or its charter"
)
# What a parked call across a link is, by the name the gate was handed. A
# withdrawal is said with the message it names (``thread_parked_line``).
_PARKED_KIND = {
    PEER_MESSAGE_TOOL: "a message",
    PEER_DECISION_TOOL: "a decision on this link",
    PEER_PUBLISH_TOOL: "a contract version",
    PEER_FORWARD_TOOL: "a forwarded contract version",
    PEER_PAUSE_TOOL: "a pause or its lift",
}
# The texts a parked call carries that its lead wrote and the thread quotes
# under a heading, so a pause's words are never read as a quote with no author.
_PARKED_WORDS = (
    ("trigger", "until, in that lead's words:"),
    ("left_behind", "left behind, in that lead's words:"),
    ("manifest", "its manifest, in that lead's words:"),
)

# Said over this pane's own lines where two columns were asked for and a line
# of the diff is wider than they hold.
_NOT_SIDE_BY_SIDE = "a line is wider than two columns hold: one column, long lines wrapped"


@dataclass(frozen=True, slots=True)
class _ProseLine:
    """
    The two members ``blocks._LineLike`` asks for, and no more.

    Deliberately not ``transcript_pane.Line``: that carries a run index, which is
    the other pane's way of colouring a kind change across a mixed stream. Turn
    prose is ``OUTPUT`` by construction, so there is no kind change to colour and no
    run to carry. The structural protocol exists so the two panes can each hand the
    parser their own line type without either importing the other's cache types.
    """

    kind: SegmentKind
    text: str


@dataclass
class DetailState:
    """
    Presentation state for this pane (design §6). Never enters the store.

    One memo, not a dict keyed by node: DETAIL renders whichever single obligation
    the cursor is on, so a second entry could only ever be the one the cursor just
    left. That is also why there is no frame-based sweep here as ``TranscriptState``
    has -- the key changing *is* the eviction.
    """

    rich: rich_pane.RichState = field(default_factory=rich_pane.RichState)
    # Whether the narration view is pinned to the newest line. Owned here rather
    # than derived per frame -- see widgets.follow_tail for why scroll position
    # cannot answer this while the view is being pinned.
    narration_follow: bool = True
    # (node, published_length, turn_start) of the parse held in _blocks. The
    # transcript is append-only, so a length that has not moved means bytes that
    # have not moved; the turn's start is in the key because a turn opened by a
    # prompt sent mid-turn opens where that turn ended, and writes nothing.
    _key: tuple[NodeId, int, int] | None = None
    _blocks: tuple[Block, ...] = ()
    # (node, text) of the parse held in _deliverable_blocks. A second memo rather
    # than a second use of the first: the two parse different strings for the same
    # node -- the turn's prose and the answer handed over on the stop hook -- so one
    # slot would re-parse on every frame that drew both. Keyed by the text and not
    # by its length; see deliverable_blocks.
    _deliverable_key: tuple[NodeId, str] | None = None
    _deliverable_blocks: tuple[Block, ...] = ()
    # The typeset views, this pane's own: a view holds one scroll position and one
    # origin, so the inbox drawing the same parked call holds another. Keyed
    # ``(subject, part)`` and pruned in ``draw`` -- see ``live_subjects``.
    views: typeset.ViewCache = field(default_factory=typeset.ViewCache)
    # The one document the operator asked to have set past review.SETTLED_LINES:
    # a settled text, or a parked call's arguments.
    whole: Hashable | None = None
    # Whether a diff the library draws is two columns, where the pane has the
    # room to offer it.
    side_by_side: bool = False
    # (node, published_length, turn_start) of the text held in _turn_text; as
    # _key above.
    _turn_key: tuple[NodeId, int, int] | None = None
    _turn_text: str = ""
    # (pending id, columns, asked for whole) of the parts held in _arguments, with
    # what they leave unset. The same tuple is handed to the seam every frame,
    # which is what lets it skip comparing them.
    _arguments_key: tuple[str, int, bool] | None = None
    _arguments: tuple[typeset.Part, ...] = ()
    _arguments_unset: tuple[int, int] = (0, 0)
    # Where the turn still arriving is cut: (node, step, the text just ahead of the
    # cut) and (characters, lines) ahead of it. See ``saying``.
    _saying_key: tuple[NodeId, int, str] | None = None
    _saying_cut: tuple[int, int] = (0, 0)
    # The text last handed to the stream, so that a frame in which nothing arrived
    # hands it nothing.
    _saying_text: str | None = None
    # The heights of a link thread's rows, for the thread the pane last drew.
    thread_rows: widgets.RowHeights = field(
        default_factory=lambda: widgets.RowHeights(_THREAD_ROW_LINES)
    )
    # A link thread's texts as parts, keyed as their views are and pruned with
    # them: (text, parts), so a frame hands the seam the tuple it was last given
    # and ``prose_parts`` reads a body once and not once a frame.
    _thread_parts: dict[Hashable, tuple[str, tuple[typeset.Part, ...]]] = field(
        default_factory=dict
    )
    # How far the controls at the pane's foot took the cursor down in the last
    # frame that drew them; 0.0 in one that drew none. See ``_foot_height``.
    foot_drawn: float = 0.0
    # How tall the session's history was in the last frame that drew it, before
    # the cap on what it may take; 0.0 where it had nothing to draw. See
    # ``_history_foot``.
    history_drawn: float = 0.0
    # What the history last raised, so a fault in every frame is logged once.
    history_error: str | None = None

    def thread_parts(self, key: Hashable, text: str) -> tuple[typeset.Part, ...]:
        """``thread_body_parts`` of ``text``, read again only when it changes."""
        held = self._thread_parts.get(key)
        if held is None or held[0] != text:
            held = (text, thread_body_parts(text))
            self._thread_parts[key] = held
        return held[1]

    def prune_thread_parts(self, subjects: AbstractSet[object]) -> None:
        """Let go of the parts of every thread whose link is not a live subject."""
        stale = [key for key in self._thread_parts if _subject(key) not in subjects]
        for key in stale:
            del self._thread_parts[key]

    def prose_blocks(self, node: NodeId, transcript: Transcript) -> Sequence[Block]:
        """
        This turn's prose as markdown blocks, re-parsed only when it changes.

        A throwaway ``BlockCursor`` rather than a retained one, because a question
        is a *finished* turn: the model has stopped and is waiting, so there is no
        live tail for ``live_block`` to track and no incremental state worth keeping
        between frames. Sharing ``TranscriptState``'s cursor was the alternative and
        is worse three ways -- it parses from line 0, so the cost would grow with
        the session that ``turn_prose`` exists to stop paying for; it is fed only in
        RICH mode, so the from-scratch parse is the *common* case here rather than
        the rare one; and touching that cache would keep the largest object this UI
        holds alive for a node nobody is looking at.

        On a settled turn the key stops moving, so this is one parse and then
        pointer comparisons for as long as the operator reads it.
        """
        key = (node, transcript.published_length, transcript.turn_start())
        if self._key != key:
            cursor = BlockCursor()
            cursor.feed(
                [
                    _ProseLine(SegmentKind.OUTPUT, text)
                    for text in transcript.turn_prose().split("\n")
                ]
            )
            # The turn is over, so the trailing paragraph has no next line coming to
            # finalise it -- and it is usually the question itself.
            cursor.finish()
            self._key = key
            self._blocks = tuple(cursor.blocks)
        return self._blocks

    def deliverable_blocks(self, node: NodeId, text: str) -> Sequence[Block]:
        """
        A sub-agent's handed-over answer as markdown blocks.

        Keyed by the text, where ``prose_blocks`` next door is keyed by length.
        The difference is not an inconsistency: a transcript is append-only, so a
        length that has not moved is bytes that have not moved, and a deliverable is
        *replaced* whole, so its length says nothing about its identity. A sub-agent
        woken by a sibling's message answers a second time, and a second answer the
        same length as the first would otherwise render the first.

        The record hands over the same ``str`` object every frame, so the comparison
        is an identity check in the case that runs sixty times a second, and a full
        one only when the answer has actually been replaced.
        """
        key = (node, text)
        if self._deliverable_key != key:
            cursor = BlockCursor()
            cursor.feed([_ProseLine(SegmentKind.OUTPUT, line) for line in text.split("\n")])
            # Nothing more is coming: the sub-agent has stopped. So the trailing
            # paragraph is finalised here rather than left open for a next line.
            cursor.finish()
            self._deliverable_key = key
            self._deliverable_blocks = tuple(cursor.blocks)
        return self._deliverable_blocks

    def turn_text(self, node: NodeId, transcript: Transcript) -> str:
        """
        This turn's prose, read from the transcript only when it has grown.

        The same string object while nothing moved, so the seam's "has the source
        changed" is an identity check on the frames that draw a settled question.
        """
        key = (node, transcript.published_length, transcript.turn_start())
        if self._turn_key != key:
            self._turn_key = key
            self._turn_text = transcript.turn_prose()
        return self._turn_text

    def saying(self, node: NodeId, text: str) -> tuple[str, int]:
        """
        A turn still arriving from where it is cut, and how many lines are ahead of
        the cut.

        ``narration_cut`` reads the turn from its start, so it is asked once per
        ``_NARRATION_STEP`` lines and not once a frame: a turn only grows, so a cut
        made at one length holds until the next step. The few characters ahead of
        the cut are kept and compared, because the same node at the same step is
        not always the same turn -- the cursor can leave during one long turn and
        come back during the next.
        """
        step = max(0, text.count("\n") + 1 - _NARRATION_LINES) // _NARRATION_STEP
        held = self._saying_key
        at = self._saying_cut[0]
        if held is None or held[:2] != (node, step) or text[max(0, at - 80) : at] != held[2]:
            at, dropped = self._saying_cut = narration_cut(
                text, step * _NARRATION_STEP if step else 0
            )
            self._saying_key = (node, step, text[max(0, at - 80) : at])
        return text[at:], self._saying_cut[1]

    def arguments(
        self, pending: PendingApproval, columns: int, whole: bool
    ) -> tuple[tuple[typeset.Part, ...], tuple[int, int]]:
        """
        ``argument_parts`` for a parked call and what they leave unset
        (``lines_past_bound``), built once per call, pane width and asking.

        A parked call's arguments never change -- an edit is a draft in
        ``ReviewState``, and a resolved call leaves the queue -- so its id names them.
        """
        key = (pending.id, columns, whole)
        if self._arguments_key != key:
            self._arguments_key = key
            command = review.shown_command(pending)
            listed = listed_arguments(pending)
            self._arguments = argument_parts(
                pending.tool_name, listed, columns, whole=whole, command=command
            )
            self._arguments_unset = (
                (0, 0)
                if whole
                else lines_past_bound(
                    _value_text(pending.tool_name, k, v, columns, command)
                    for k, v in listed.items()
                )
            )
        return self._arguments, self._arguments_unset


def draw(
    snap: Snapshot,
    focus: FocusState,
    state: review.ReviewState,
    pane: DetailState,
    now: float,
    decisions: decision_view.DecisionState | None = None,
    commands: inbox.CommandRows | None = None,
    bridge: Bridge | None = None,
    *,
    wrap: bool = True,
    now_wall: float | None = None,
) -> None:
    """
    Render the cursor's obligation in full. Never reads the store.

    ``now_wall`` is ``time.time()`` as the frame read it, against which a link
    thread measures the age of a message's ``as_of`` (``thread``); None shows
    the time it resolved to and no age.

    ``decisions`` is the inbox's answer drafts and ``commands`` what the inbox
    draws a command's row with, the same objects, so this pane shows the body
    the row shows and the draft the row holds. None is a caller with no inbox
    beside it, and then no draft is mentioned.

    **The place to act where the queue is not on screen** (``acts``). In each
    layout there is exactly one place to act on a parked item: the queue's row
    where NEEDS YOU is drawn (TRIAGE), and this pane where it is not (FOCUS),
    as ``review.queue_on_screen`` reads it. Acting, this pane draws the row's
    own controls, through the row's own functions -- ``inbox.editor`` and
    ``inbox.draw_command`` enabled in the body, and ``inbox.approval_controls``,
    ``inbox.command_controls`` and ``decision_view.draw_answer_box`` pinned at
    its foot under the heading and the body (``_controls``, ``_foot_height``)
    -- and runs the queue's once-a-frame bookkeeping
    (``inbox.attend``), and its "from the row" lines go. Not acting, every
    control is dead and those lines say where the controls are. ``bridge``
    None is a caller with nothing to act through, and this pane then never
    acts.

    **The session's history is the lower section** (``history.draw``): its closed
    decisions and ended commands, each behind a triangle that starts closed,
    below whatever is drawn for the session under the cursor (an obligation, or
    what the session is saying). They have left the queue, but no other pane
    holds them, so this is where they are read again and copied, and where a
    closed item chosen in the fleet search is revealed (``fleet_find.choose``).
    A link's thread has none.
    """
    typeset_on = typeset.enabled(typeset.Pane.DETAIL)
    subjects = live_subjects(snap, focus)
    if pane.whole is not None and _subject(pane.whole) not in subjects:
        pane.whole = None
    if typeset_on:
        pane.views.prune([key for key in pane.views.keys() if _subject(key) in subjects])
        pane.prune_thread_parts(subjects)
    elif len(pane.views):
        pane.views.clear()
        pane.prune_thread_parts(frozenset())

    acts = (
        bridge is not None
        and decisions is not None
        and not review.queue_on_screen(state, int(imgui.get_frame_count()))
    )
    if acts:
        assert decisions is not None
        inbox.attend(snap, focus, state, decisions, commands)

    _history_bar(snap, focus)
    link = focus.link(snap)
    if link is not None:
        if _begin_body("##thread", typeset_on):
            imgui.push_text_wrap_pos(_visible_edge() if typeset_on else 0.0)
            thread(snap, link, now, pane if typeset_on else None, now_wall)
            imgui.pop_text_wrap_pos()
        imgui.end_child()
        return
    gone = focus.link_gone(snap)
    if gone is not None:
        _link_gone(gone)
        return

    obligation = focus.obligation(snap)
    if obligation is None:
        reserve = _HistoryReserve(pane)
        _nothing_selected(snap, pane, focus, reserve)
        _history(pane, snap, focus, now, decisions, commands, typeset_on, reserve.room_or_left())
        return

    _header(snap, obligation, now, frozenset() if commands is None else commands.restored)
    if isinstance(obligation, CommandOwed) and commands is not None:
        # What runs, above the fold however far down the body its well is.
        command_view.draw_preview(commands.state, obligation.command)
    imgui.separator()

    # Where this pane acts, the controls are at its foot and the body is the
    # room above them; ``_foot_height`` says why every kind's foot is one height.
    controls = None
    if acts:
        assert bridge is not None
        controls = _controls(snap, state, pane, obligation, decisions, commands, bridge, wrap=wrap)
    if controls is None:
        pane.foot_drawn = 0.0
    room = float(imgui.get_content_region_avail().y)
    controls_foot = 0.0 if controls is None else _foot_height(pane, room)
    room -= controls_foot
    foot = controls_foot + _history_foot(pane, room)
    unset = 0
    drew = _begin_body("##detail", typeset_on, foot)
    if drew:
        # 0.0 wraps at the right edge of the content region, so the wrap point
        # tracks the pane as it is resized instead of being frozen at whatever
        # width it had when the obligation arrived.
        imgui.push_text_wrap_pos(_visible_edge() if typeset_on else 0.0)
        match obligation:
            case ApprovalNeeded():
                unset = _approval(
                    state,
                    pane,
                    obligation,
                    acts=controls is not None,
                    wrap=wrap,
                    connector=review.parked_connector_line(snap, obligation.approval, now),
                    snap=snap,
                )
            case QuestionPending():
                _question(snap, pane, obligation)
            case SessionFailed():
                _failure(pane, obligation)
            case DecisionOwed():
                decision_view.draw_detail(snap, decisions, obligation, acts=controls is not None)
            case CommandOwed():
                _command(snap, commands, obligation, acts, wrap=wrap)
            case PeerQuestionUnanswered():
                # Nothing acts on it, here or in NEEDS YOU: an answer ends it.
                _section("unanswered peer question")
                imgui.text(obligation.summary)
            case PeerMailHeld():
                # Dismissed from its row in NEEDS YOU (``inbox._expand_peer_held``).
                # The summary counts the mail; none of its text is drawn.
                _section("held peer mail")
                imgui.text(obligation.summary)
            case CheckInDue():
                # Renewed or lifted from the link's menu; nothing dismisses it.
                _section("check-in due")
                imgui.text(obligation.summary)
            case CallAbandoned():
                # Acknowledged from its row in NEEDS YOU (``inbox._expand_abandoned``).
                _section("abandoned call")
                imgui.text(obligation.summary)
            case _:
                assert_never(obligation)
        imgui.pop_text_wrap_pos()
    imgui.end_child()
    _history(pane, snap, focus, now, decisions, commands, typeset_on, room)
    # A frame that did not draw the body has no reading of it to answer an
    # approve from, so it draws no controls under it either.
    if controls is not None and drew:
        _foot(pane, lambda: controls(unset))


# The most of the pane that the history keeps under what a session is saying;
# past it the history scrolls in its child.
_HISTORY_SHARE = 0.4

# The height of the history's child where it has nothing to show: ImGui's
# smallest child is 4 px, and a height of 0.0 is its "the room left".
_HISTORY_LEAST = 4.0


def _history_room(room: float) -> float:
    """
    What the history may take of the ``room`` in the pane: its share of it, and
    no more than is left once the body above keeps ``_BODY_LINES`` lines. In a
    pane with less than that to spare it takes none.
    """
    least = _BODY_LINES * float(imgui.get_text_line_height_with_spacing())
    return max(0.0, min(_HISTORY_SHARE * room, room - least))


def _history_height(pane: DetailState, room: float) -> float:
    """The height of the history's child: what its content took, as far as it may."""
    return max(_HISTORY_LEAST, min(pane.history_drawn, _history_room(room)))


class _HistoryReserve:
    """
    The history's reserve for a body whose place in the pane is not known until
    it is drawn: what is said above it takes a height of its own. Called where a
    body child begins, it reads the room left there, keeps it, and answers what
    the history keeps of it (``_history_foot``); ``room_or_left`` is the room the
    history is then sized from, the one the reserve was read at.
    """

    def __init__(self, pane: DetailState) -> None:
        self._pane = pane
        self._room: float | None = None

    def __call__(self) -> float:
        self._room = float(imgui.get_content_region_avail().y)
        return _history_foot(self._pane, self._room)

    def room_or_left(self) -> float:
        """The room the body began in, or what is left where no body was begun."""
        return float(imgui.get_content_region_avail().y) if self._room is None else self._room


def _history_foot(pane: DetailState, room: float) -> float:
    """
    How much of the ``room`` in the pane the history keeps under what is drawn
    above it, which is what the body child leaves out of its height: the height
    of its child (``_history_height``) and the gap the item before it leaves.

    What is said fills the room it is given, so without this the history would
    sit below a pane-height child, reached only by scrolling the dock window.
    The reserve is a frame behind the history's content, and the child is the
    height of the reserve, so a history that grows scrolls in its child for that
    frame and pushes nothing past the pane's end.
    """
    return _history_height(pane, room) + float(imgui.get_style().item_spacing.y)


def _history(
    pane: DetailState,
    snap: Snapshot,
    focus: FocusState,
    now: float,
    decisions: decision_view.DecisionState | None,
    commands: inbox.CommandRows | None,
    typeset_on: bool,
    room: float,
) -> None:
    """
    The lower section: the history of the session under the cursor, if there is
    one, in a child of the pane's window as tall as ``_history_foot`` kept for it,
    scrolling past that, and sideways where typeset text is wider than the pane.
    How tall its content was is kept for the next frame.

    **One child, with one ID, wherever the cursor is.** ImGui keeps a tree node's
    open state in the window it is drawn in, and a child is a window: a triangle
    the operator opened, or a reveal opened, would be closed again if the
    history were drawn in one window for an obligation and another for a session
    that owes nothing, or in one the frame its height was known and another
    before. So it is always this child of the pane's own window.

    **It is not drawn where it cannot be seen.** A frame in which the child is
    skipped, or the pane has no room for it beside the body (``_history_room``),
    draws no history, so a closed item chosen in the fleet search stays
    waiting for one that does, and is not reported as missing from it.

    **A raise in it stays in it.** This pane is drawn as one that shows parked
    calls (``app._reviewing``), so a raise out of here would hold every approve
    and, drawn before the controls, remove them. The history's own state is
    unwound as ``app.guarded`` unwinds a panel's, one dim line says so in its
    place, and the log has it once.
    """
    node = focus.node(snap)
    flags = imgui.WindowFlags_.horizontal_scrollbar.value if typeset_on else 0
    drawn = imgui.begin_child("##history", imgui.ImVec2(0.0, _history_height(pane, room)), 0, flags)
    if drawn and _history_room(room) > 0.0:
        top = float(imgui.get_cursor_pos_y())
        entered = imgui.internal.ErrorRecoveryState()
        imgui.internal.error_recovery_store_state(entered)
        try:
            history.draw(
                snap,
                None if node is None else node[0],
                now,
                decisions,
                commands,
                views=pane.views if typeset_on else None,
            )
            pane.history_error = None
        except Exception as exc:
            imgui.internal.error_recovery_try_to_recover_state(entered)
            _history_failed(pane, exc)
        pane.history_drawn = float(imgui.get_cursor_pos_y()) - top
        if typeset_on and float(imgui.get_scroll_max_x()) > 0.0:
            pane.history_drawn += float(imgui.get_style().scrollbar_size)
    imgui.end_child()


def _history_failed(pane: DetailState, exc: Exception) -> None:
    """The line a history that raised is replaced by, and the log's one line of it."""
    detail = drawable.text(f"{type(exc).__name__}: {exc}")
    if pane.history_error != detail:
        pane.history_error = detail
        LOG.error("ui", f"DETAIL history: {detail}")
        LOG.debug("ui", traceback.format_exc())
    imgui.push_text_wrap_pos(0.0)
    imgui.text_disabled("this session's history failed to draw; the log has why")
    imgui.pop_text_wrap_pos()


def target_label(snap: Snapshot, target: focus_mod.Target) -> str:
    """A target as a pin chip names it: one line, from the labels the panes use."""
    match target:
        case focus_mod.OnObligation(key=key):
            o = focus_mod.obligation_by_key(snap, key)
            text = "answered" if o is None else f"{OBLIGATION_GLYPH[o.kind]} {o.summary}"
        case focus_mod.OnNode(node=node):
            rec = snap.nodes.get(node)
            text = "gone" if rec is None else card_title(rec)
        case focus_mod.OnLink(name=name):
            text = name
        case focus_mod.OnDeparted(left=left):
            text = left.summary
        case _:
            assert_never(target)
    return drawable.text(widgets.flat_line(text))


def _tip(text: str) -> None:
    if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
        imgui.set_tooltip(text)


def _pin_label(text: str) -> str:
    """
    A pin's words as a button's text: one line, cut at ``_PIN_LABEL_CHARS``, and with
    no ``##`` in it, which ImGui would take as the end of the label.
    """
    shown = widgets.one_line(text).strip()
    while "##" in shown:
        shown = shown.replace("##", "# #")
    if len(shown) > _PIN_LABEL_CHARS:
        shown = shown[: _PIN_LABEL_CHARS - 1].rstrip() + "…"
    return shown


def _history_bar(snap: Snapshot, focus: FocusState) -> None:
    """Back, forward and pin, then one line of pin chips; what does not fit is in a tooltip."""
    for icon, tip, trail, step in (
        (fa.ICON_FA_CHEVRON_LEFT, "back (Alt+Left)", focus.back, focus.go_back),
        (fa.ICON_FA_CHEVRON_RIGHT, "forward (Alt+Right)", focus.ahead, focus.go_ahead),
    ):
        imgui.begin_disabled(not any(resolves(snap, t) for t in trail))
        if widgets.small_button(icon):
            step(snap)
        imgui.end_disabled()
        _tip(tip)
        imgui.same_line()
    if widgets.small_button(fa.ICON_FA_THUMBTACK):
        focus.toggle_pin()
    _tip("unpin (Alt+P)" if focus.target in focus.pins else "pin this (Alt+P)")
    room = imgui.get_content_region_avail().x - widgets.small_button_width("+99")
    gap = imgui.get_style().item_spacing.x
    hidden: list[str] = []
    for i, pin in enumerate(list(focus.pins)):
        label = clip(_pin_label(target_label(snap, pin)), 24)[0]
        width = widgets.small_button_width(label + fa.ICON_FA_XMARK) + 3 * gap
        if hidden or width > room:
            hidden.append(target_label(snap, pin))
            continue
        room -= width
        if i:
            imgui.same_line()
        imgui.begin_disabled(not resolves(snap, pin))
        if widgets.small_button(f"{label}##pin{i}"):
            focus.select(pin)
        imgui.end_disabled()
        imgui.same_line()
        if widgets.small_button(f"{fa.ICON_FA_XMARK}##unpin{i}"):
            focus.pins.remove(pin)
    if hidden:
        if len(hidden) < len(focus.pins):
            imgui.same_line()
        imgui.text_disabled(f"+{len(hidden)}")
        _tip("\n".join(hidden))


def _link_gone(gone: OnLink) -> None:
    """Where the cursor's link was, when the store no longer holds it."""
    imgui.text_colored(P.text_dim.vec4, link_gone_text(gone))


def link_gone_text(gone: OnLink) -> str:
    """What DETAIL says for a link the cursor names and the store no longer holds."""
    return (
        f"the link #{drawable.text(gone.name)} is no longer in the store, so its thread"
        " cannot be shown; nothing has taken its place here"
    )


def thread(
    snap: Snapshot,
    link: Channel,
    now: float,
    pane: DetailState | None = None,
    now_wall: float | None = None,
) -> None:
    """
    A link between leads, read from both sides (``Snapshot.thread``): who is on
    it, its charter and each time the operator changed it
    (``channels.text.charter_edit_lines``), whose move it is and the pause in
    force on it (``_thread_pause``), then every message sent over it,
    every decision raised on it, every call parked on the operator that acts
    across it and, in backoff, when its next push may go, in store order. What the
    whose-move line calls the operator's is a row here, and the rows that wait
    on the operator say where to act on them: from their rows in the inbox,
    since nothing here acts.

    **Read-only.** Drawing a message hands nothing over and marks nothing read:
    a lead is handed its mail by its own ``read_peer_messages``, and the
    operator reading the thread here is not that.

    **Everything an agent wrote is drawn through** ``widgets.author``,
    behind the bar this application draws beside nothing of its own: a
    subject, a body, a withdrawal's reason, a decision's question. A lead is
    named by ``effects.peer_text``, which quotes its card's title. The
    charter, the operator's, goes behind the same bar. Every other line is
    this pane speaking.

    **A text is read by** ``typeset.prose_parts`` where ``pane`` is given, which
    is where typeset text is on: the rule every pane that shows a body uses, set
    inside the same bar (``_ThreadQuote``). With no ``pane`` it is ImGui's text,
    as written. Under each, a link per id it names says what that id names and
    opens it (``fleet_find.draw_glosses``), outside the bar.

    **A thread chosen at one message** (``fleet_find.to_open_at``: a message's
    gloss was clicked) scrolls to that message once; one not among its rows is
    said on a line of its own. Only the rows in the window are drawn
    (``widgets.virtual_rows``).

    **Each message carries the marks every read gives it**
    (planning/2026-11-20-a-message-says-what-it-supersedes.md, R6, R11): its
    basis, what it supersedes, its status, its ``as_of`` and its ``source``,
    each worded as its sender's by ``channels.text.message_marks``, the function
    the leads' reads use, so DETAIL cannot word them otherwise. A message a later one
    supersedes says which (``Snapshot.superseded``) and keeps its text whole:
    only a lead's unread hand-over shortens it. An ``as_of``'s age is measured
    against ``now_wall``, the wall clock, since its time is wall-clock
    (``Concern.as_of_wall``).
    """
    quote = _ThreadQuote(pane, thread_subject(link), snap)
    # The header's whose-move line and the rows read one index, read again only for
    # another snapshot or link: a long thread's rows cost more to build than to draw.
    global _HELD
    if _HELD is None or _HELD[0] is not snap or _HELD[1] is not link:
        peers = snap.peer_index()
        _HELD = (snap, link, peers, snap.thread(link, peers))
    _, _, peers, held = _HELD
    imgui.text_colored(P.text.vec4, f"link #{drawable.text(link.name)}")
    if not link.live:
        imgui.text_colored(
            P.text_dim.vec4, "closed: nothing more is sent on it, and what was is kept"
        )
    for side in held.sides:
        imgui.text_colored(P.text_dim.vec4, thread_side_text(snap, side.session, side.held))

    _section("charter, as the operator typed it")
    if link.charter.strip():
        quote.text(("charter",), link.charter, "")
    else:
        imgui.text_disabled("(no charter)")
    for line in charter_edit_lines(link):
        imgui.text_disabled(line)

    _section("whose move")
    imgui.text_colored(P.text.vec4, whose_move_text(snap, snap.whose_move(link, peers), ""))

    pause = snap.pause_on(link.id)
    if pause is not None:
        _thread_pause(snap, quote, pause)

    _section("thread")
    if not held.rows:
        imgui.text_disabled("nothing has been sent on this link, and no decision raised on it")
        return
    later = {old: new.id for old, new in snap.superseded().items()}
    open_at = fleet_find.to_open_at(link.id)
    if open_at is not None:
        fleet_find.opened_at()
        if not any(isinstance(r, ThreadMessage) and r.message.id == open_at for r in held.rows):
            imgui.text_disabled(thread_not_shown_line(open_at))

    def draw(row: ThreadRow) -> None:
        imgui.spacing()
        match row:
            case ThreadMessage():
                _thread_message(snap, quote, row, now, later.get(row.message.id), now_wall)
            case ThreadDecision():
                _thread_decision(quote, row.decision, now)
            case ThreadParked():
                _thread_parked(quote, row.pending, now)
            case ThreadWakeSpaced():
                imgui.text_colored(P.text.vec4, thread_wake_line(row, now, now_wall))
                imgui.text_disabled(WAKE_SPACED_ENDS)
            case _:
                assert_never(row)

    heights = widgets.RowHeights(_THREAD_ROW_LINES) if pane is None else pane.thread_rows
    widgets.virtual_rows(held.rows, _row_key, draw, heights, reveal=open_at)


def _row_key(row: ThreadRow) -> Hashable:
    """What a thread row's height is kept under: the id of what it shows."""
    match row:
        case (
            ThreadMessage(message=shown)
            | ThreadDecision(decision=shown)
            | ThreadParked(pending=shown)
        ):
            return shown.id
        case ThreadWakeSpaced():
            return ("spaced", row.hop)
        case _:
            assert_never(row)


def _pause_party_text(snap: Snapshot, party: PauseParty) -> str:
    """A party to a pause as the operator's thread names it: the operator, or a lead."""
    if party is THE_OPERATOR:
        return "the operator"
    assert isinstance(party, str)
    return f"the lead of {peer_text(peer_identity(snap, party))}"


def thread_pause_lines(snap: Snapshot, pause: Pause) -> tuple[str, list[str], str]:
    """
    The pane's own words for a pause in force, around the two texts it quotes:
    the lines before the trigger, the lines between it and what was left
    behind, and the line heading what was left behind. The setter is named
    first, and the quoted texts are said to be its words, so an operator-set
    pause is never read under the default that a quote is an agent's.
    """
    setter = _pause_party_text(snap, pause.set_by)
    head = (
        f"set by {setter} at {wall_said(pause.set_at)}; what is quoted below is"
        f" {'the operator' if pause.set_by is THE_OPERATOR else 'that lead'}'s own words"
    )
    middle = [
        f"who waits: {_pause_party_text(snap, pause.paused)}",
        f"owner, who says when that has happened: {_pause_party_text(snap, pause.owner)}",
        f"check-in: {check_in_said(pause.check_in)}",
    ]
    left = "left behind, in the setter's words:" if pause.left_behind.strip() else ""
    return head, middle, left


def _thread_pause(snap: Snapshot, quote: _ThreadQuote, pause: Pause) -> None:
    """
    The pause in force on a thread's link (R9 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md): who set it and when,
    then what ends it, who waits, its owner, its check-in and what was left
    behind. The trigger and what was left behind are the setter's words and go
    behind the bar; every other line is this pane speaking.
    """
    head, middle, left = thread_pause_lines(snap, pause)
    _section("paused")
    imgui.text_colored(P.text.vec4, head)
    imgui.text_colored(P.text_dim.vec4, "until, in the setter's words:")
    quote.text(("pause", "trigger"), pause.trigger, "(no trigger given)")
    for line in middle:
        imgui.text_colored(P.text_dim.vec4, line)
    if left:
        imgui.text_colored(P.text_dim.vec4, left)
        quote.text(("pause", "left behind"), pause.left_behind, "")
    else:
        imgui.text_colored(P.text_dim.vec4, "left behind: nothing")


def thread_side_text(snap: Snapshot, session: str, held: bool) -> str:
    """One member of a link as its thread's header names it."""
    said = f"the lead of {peer_text(peer_identity(snap, session))}"
    if not held:
        said += (
            "; what it sent and the decisions it raised in an earlier run are not in this"
            " store: its log is read when its session is resumed"
        )
    return said


def thread_message_line(row: ThreadMessage, now: float) -> str:
    """The pane's own line heading one message in a thread: everything but its texts."""
    c = row.message
    said = [
        f"message {drawable.text(c.id)}",
        f"from session {_head(c.sender[0])} to session {_head(c.recipient[0])}",
        f"{format_elapsed(max(0.0, now - c.posted_at))} ago",
        HELD_MARK if row.held is not None else row.mark.value,
    ]
    if c.needs_answer:
        said.append("needs an answer")
    if c.quiet:
        said.append("quiet")
    if c.edited:
        said.append("edited by you before it was sent")
    return " · ".join(said)


def thread_marks_line(c: Concern, now_wall: float | None) -> str:
    """
    The sender's marks on one message, as the leads' reads give them
    (``channels.text.message_marks``), on one line of the pane's own: its basis
    first, each worded as its sender's, and ``source`` between quotes.
    """
    return drawable.text(" · ".join(message_marks(c, now_wall)))


def thread_reference_lines(
    row: ThreadMessage, superseded_by: ConcernId | None = None
) -> tuple[str, ...]:
    """
    What one message answers, what answers it, and the later message of its
    sender's that supersedes it (``Snapshot.superseded``), as the thread says it.
    """
    c = row.message
    out: list[str] = []
    if c.re is not None:
        line = f"answers message {drawable.text(c.re)}"
        if row.answers is None:
            line += ", which this store does not hold"
        elif row.answers.state is ConcernState.WITHDRAWN:
            line += ", which its sender withdrew"
        out.append(line)
    if row.answered_by:
        out.append("answered by message " + ", ".join(drawable.text(r) for r in row.answered_by))
    if superseded_by is not None:
        out.append(f"superseded by message {drawable.text(superseded_by)}, from its sender")
    return tuple(out)


def thread_contract_line(snap: Snapshot, c: Concern) -> str | None:
    """
    The pane's own line for a message announcing a contract version, drawn from
    the message's mark alone (``Concern.contract``), which only pptmstr's
    publish and forward paths set, and from the store's copy of the version
    (``pending.version_note``, worded by ``pendingtext.version_words``, so a
    change after confirmation reads as ``read_pending`` and the wake line say
    it). None for a message with no mark, whatever its subject or body says:
    that is a lead's message and is drawn as one.
    """
    marked = None if c.contract is None else contract_marked(c.contract)
    if marked is None:
        return None
    name, number = marked
    said = f"pptmstr's notice: contract {drawable.text(name)}@v{number} landed on this link"
    held = snap.contracts.get(c.link or "", {}).get(name)
    note = None if held is None else version_note(c.link or "", held, number)
    if note is None:
        return f"{said} · this store holds no record of that version"
    return f"{said} · {drawable.text(version_words(note, _head))}"


def _thread_message(
    snap: Snapshot,
    quote: _ThreadQuote,
    row: ThreadMessage,
    now: float,
    superseded_by: ConcernId | None = None,
    now_wall: float | None = None,
) -> None:
    """
    One message of a thread. A message announcing a contract version is headed
    by ``thread_contract_line`` and its subject is not drawn, withdrawn or not:
    pptmstr wrote that subject, so behind the bar it would read as the
    publisher's words, and the mark says what it says. Its body stays behind
    the bar, since the manifest in it is the publisher's.
    """
    c = row.message
    withdrawn = row.mark in (ThreadMark.WITHDRAWN_UNREAD, ThreadMark.WITHDRAWN_READ)
    imgui.text_colored((P.text_dim if withdrawn else P.text).vec4, thread_message_line(row, now))
    if row.held is not None:
        imgui.text_colored(P.text_dim.vec4, thread_held_line(row.held))
    imgui.text_colored(P.text_dim.vec4, thread_marks_line(c, now_wall))
    for line in thread_reference_lines(row, superseded_by):
        imgui.text_colored(P.text_dim.vec4, line)
    notice = thread_contract_line(snap, c)
    if notice is not None:
        imgui.text_colored(P.text.vec4, notice)
    else:
        quote.text((c.id, "subject"), c.subject, "")
    quote.text((c.id, "body"), c.body, "(no body)")
    if withdrawn:
        # None is a withdrawal restored from a log, which keeps no reason; ""
        # is one in this run that gave none (``Concern.withdrawn_reason``).
        reason = c.withdrawn_reason
        if reason is None:
            imgui.text_disabled("its reason is not kept across a restart")
        elif not reason.strip():
            imgui.text_disabled("its sender gave no reason")
        else:
            imgui.text_colored(P.text_dim.vec4, "its reason:")
            quote.text((c.id, "reason"), reason, "")


def thread_decision_line(decision: Decision, now: float) -> str:
    """The pane's own line heading one decision in a thread."""
    match decision.outcome:
        case None:
            state = DECISION_OPEN
        case Answered():
            state = "answered by you"
        case Dismissed():
            state = "dismissed by you"
        case Withdrawn(reason=reason):
            state = f"withdrawn: {one_line(reason)}" if reason else "withdrawn by its asker"
        case _:
            assert_never(decision.outcome)
    return " · ".join(
        (
            f"decision {drawable.text(decision.id)}",
            f"raised by session {_head(decision.asker[0])}",
            f"{format_elapsed(max(0.0, now - decision.raised_at))} ago",
            state,
        )
    )


def _thread_decision(quote: _ThreadQuote, decision: Decision, now: float) -> None:
    imgui.text_colored(P.text.vec4, thread_decision_line(decision, now))
    quote.text((decision.id, "question"), decision.question, "(no question)")
    if decision.answer is not None:
        imgui.text_colored(P.text_dim.vec4, "your answer:")
        quote.text((decision.id, "answer"), decision.answer, "(empty)")


def thread_not_shown_line(message: ConcernId) -> str:
    """
    What the thread says when it was opened at a message not among its rows:
    one the store no longer files on this link.
    """
    return f"message {drawable.text(message)} is not among the rows shown here"


def thread_held_line(why: str) -> str:
    """Why a posted message's link will not hand it over, in NEEDS YOU's words."""
    return f"the link {why}, so nothing hands it over"


def thread_parked_line(pending: PendingApproval, now: float) -> str:
    """
    The pane's own line heading a call parked on the operator in a thread:
    what kind of call, whose, and how long it has waited. A withdrawal names
    the message it withdraws, an id the store holds and the caller sent
    (``Snapshot.parked_link`` resolves no other).

    A send carries the marks a message row's head does (``thread_message_line``)
    as its arguments state them (``stated_flag``): "needs an answer", and the
    message its ``re`` answers and the one it ``supersedes`` when each is a
    message id. Not ``quiet``, which only decides whether it wakes. An argument
    the bus would refuse adds no mark: approving that call sends nothing.
    """
    if pending.tool_name == WITHDRAW_PEER_TOOL:
        named = str(pending.args.get("message_id") or "").strip()
        what = f"withdrawing message {drawable.text(named)}"
    else:
        tool = pending.tool_name.rsplit("__", 1)[-1]
        what = _PARKED_KIND.get(pending.tool_name, drawable.text(tool))
    said = [
        "waiting for your approval",
        f"{what} from session {_head(pending.node[0])}",
        f"{format_elapsed(max(0.0, now - pending.requested_at))} ago",
    ]
    if pending.tool_name == PEER_MESSAGE_TOOL:
        if stated_flag(pending.args.get("needs_answer")) is True:
            said.append("needs an answer")
        cites = pending.args.get("re")
        if isinstance(cites, str) and is_concern_id(cites.strip()):
            said.append(f"answers message {drawable.text(cites.strip())}")
        replaces = pending.args.get("supersedes")
        if isinstance(replaces, str) and is_concern_id(replaces.strip()):
            said.append(f"supersedes message {drawable.text(replaces.strip())}")
    return " · ".join(said)


def _thread_parked(quote: _ThreadQuote, pending: PendingApproval, now: float) -> None:
    """A parked call, and what it would send if approved, behind the bar."""
    imgui.text_colored(P.text.vec4, thread_parked_line(pending, now))
    imgui.text_disabled(PARKED_FROM_ROW)
    args = pending.args
    for key in ("subject", "body", "question"):
        value = args.get(key)
        if value is not None:
            quote.text((pending.id, key), str(value), "")
    for key, heading in _PARKED_WORDS:
        value = args.get(key)
        if value is not None and str(value).strip():
            imgui.text_colored(P.text_dim.vec4, heading)
            quote.text((pending.id, key), str(value), "")
    reason = args.get("reason")
    if reason is not None and str(reason).strip():
        imgui.text_colored(P.text_dim.vec4, "its reason:")
        quote.text((pending.id, "reason"), str(reason), "")


def thread_wake_line(row: ThreadWakeSpaced, now: float, now_wall: float | None) -> str:
    """
    The pane's own line for a link in backoff: when its next push may go, on
    the wall clock where the frame read one, and its hop. Nothing is held:
    the mail goes, later. Once the spacing has run out it says so, and does not
    name a time already past.
    """
    left = row.until - now
    if left <= 0:
        spaced = "wake spacing over"
    else:
        until = (
            f"for {format_elapsed(left)} more"
            if now_wall is None
            else f"until {wall_said(now_wall + left)}"
        )
        spaced = f"wake spaced {until}"
    return " · ".join(
        (
            spaced,
            f"hop {row.hop}",
            "this link's leads keep waking each other",
        )
    )


def thread_body_parts(text: str) -> tuple[typeset.Part, ...]:
    """
    A thread's text as the parts of one document: ``typeset.prose_parts`` of it,
    made drawable first (``widgets.author_text``), as the native path's ``author``
    makes it.

    Drawable first because a part the seam does not hand the library -- a
    paragraph read as a traceback (``Kind.LITERAL``) -- is ImGui's text, and a peer
    message's body is held as its sender's call carried it, so it can hold a
    lone surrogate, on which every ImGui text call raises.
    """
    return typeset.prose_parts(widgets.author_text(text))


@dataclass(frozen=True, slots=True)
class _ThreadQuote:
    """
    How one frame of a thread draws a text somebody wrote: behind the bar, under
    either renderer, bounded, with the bound said on a line of the pane's own.

    ``pane`` None is ImGui's text (``widgets.author``). Given, it is a typeset
    document of ``thread_body_parts`` drawn by ``widgets.author_document``, the
    function the board's own bodies go through: Markdown is set inside the bar and
    never in place of it. A text whose parts are none -- whitespace alone -- is ImGui's text
    either way, so even it is drawn behind the bar.
    """

    pane: DetailState | None
    subject: Hashable
    snap: Snapshot

    def text(self, part: tuple[str, ...], text: str, empty: str) -> None:
        if not text:
            if empty:
                imgui.text_disabled(empty)
            return
        kept, dropped = clip_lines(text, _THREAD_BODY_CHARS)
        parts = () if self.pane is None else self.pane.thread_parts((self.subject, *part), kept)
        if self.pane is None or not parts:
            author(kept)
        else:
            author_document(self.pane.views, (self.subject, *part), parts)
        if dropped:
            imgui.text_disabled(f"... {dropped} more character(s) not shown")
        # Under the text as drawn, in the pane's own link ink and outside the
        # bar: what each id it names is, read now, never written into it.
        fleet_find.draw_glosses(self.snap, kept, ":".join(map(str, (self.subject, *part))))


def _head(session: str) -> str:
    """A session id as a thread names it: its first eight characters, on one line."""
    return drawable.text(" ".join(session[:8].splitlines()))


def _command(
    snap: Snapshot,
    commands: inbox.CommandRows | None,
    obligation: CommandOwed,
    acts: bool,
    *,
    wrap: bool,
) -> None:
    """
    A command's body as the queue's row draws it (``inbox.draw_command``):
    acting, as it is acted on, with its presses left to the pane's foot
    (``_command_controls``); not acting, every control dead and the line that
    says where they are.
    """
    inbox.draw_command(
        snap,
        commands,
        obligation.command,
        wrap=wrap,
        enabled=acts,
        pane=typeset.Pane.DETAIL,
        controls=False,
    )
    if not acts:
        imgui.spacing()
        imgui.text_disabled(COMMAND_FROM_ROW)


def _command_controls(snap: Snapshot, commands: inbox.CommandRows, command: Command) -> None:
    """
    A command's presses at DETAIL's foot: the row's own (``inbox.command_controls``)
    once it is open, and before that an ``OPEN`` press of this pane's in place of
    the click on the row's header that opens it in the queue, from which the arm
    delay runs before a first press is taken.
    """
    if not commands.state.is_open(command.id):
        if widgets.small_button(OPEN_COMMAND):
            commands.state.open(command.id, float(imgui.get_time()))
        return
    inbox.command_controls(snap, commands, command, pane=typeset.Pane.DETAIL)


def _controls(
    snap: Snapshot,
    state: review.ReviewState,
    pane: DetailState,
    obligation: Obligation,
    decisions: decision_view.DecisionState | None,
    commands: inbox.CommandRows | None,
    bridge: Bridge,
    *,
    wrap: bool,
) -> Callable[[int], None] | None:
    """
    What this pane draws at its foot for ``obligation`` where it acts, as a
    function of how many lines of the body the frame left unset; None for a
    kind with no control here, which is acted on from its row, a link's menu,
    or not at all.

    Each is the queue row's own function, so the two panes are one set of
    controls and not two: ``inbox.approval_controls``, ``inbox.command_controls``
    and ``decision_view.draw_answer_box``. An approval's is handed the count the
    body reported this frame, which holds approve while it is above zero.
    """
    match obligation:
        case ApprovalNeeded(approval=pending):
            # The refusal of an approve not sent is the seam's where this pane's
            # own switch is on (``inbox.approval_controls``, ``set_in``).
            code = typeset.enabled(typeset.Pane.DETAIL)
            set_in = (pane.views, obligation.key) if code else None
            return lambda unset: inbox.approval_controls(
                state, bridge, pending, unset, set_in=set_in, code_face=code
            )
        case DecisionOwed():
            if decisions is None:
                return None
            held, owed = decisions, obligation
            return lambda _: decision_view.draw_answer_box(snap, held, bridge, owed, wrap=wrap)
        case CommandOwed(command=command):
            if commands is None:
                return None
            rows = commands
            return lambda _: _command_controls(snap, rows, command)
        case (
            QuestionPending()
            | SessionFailed()
            | PeerQuestionUnanswered()
            | PeerMailHeld()
            | CheckInDue()
            | CallAbandoned()
        ):
            return None
        case _:
            assert_never(obligation)


def _foot_height(pane: DetailState, room: float) -> float:
    """
    How much of the pane's height its foot keeps for the controls, of the
    ``room`` under the heading that the body and the foot share.

    **One height for every kind**: the tallest set of controls at rest, a
    decision's answer box with its presses and the line under them
    (``decision_view.answer_box_height``), under the rule that divides it from
    the body. An approval's or a command's take less and leave the rest of the
    foot empty, so the body's bottom edge does not move as the cursor goes from
    one kind to another.

    **Taller only while the controls were**: the height they took in the last
    frame (``DetailState.foot_drawn``), where a warning under them -- an edit
    that does not parse, a body not on screen, why run is not offered -- made
    them more than that. The foot grows rather than cut a line of them off, and
    is back to its one height in the frame after the line goes.

    **The controls' own height in a short pane**: where the one height would
    leave the body less than ``_BODY_LINES`` lines, the foot is what the
    controls took in the last frame, so an approval's body keeps the room a
    decision's answer box would have held empty. The body's edge then moves
    between kinds, which a pane this short pays rather than a body too small to
    read, and a pane shorter still than the heading and the controls scrolls.
    """
    with _words():
        rest = 1.0 + float(imgui.get_style().item_spacing.y) + decision_view.answer_box_height()
    least = _BODY_LINES * float(imgui.get_text_line_height_with_spacing())
    if room - rest < least and pane.foot_drawn > 0.0:
        return pane.foot_drawn
    return max(rest, pane.foot_drawn)


def _foot(pane: DetailState, draw: Callable[[], None]) -> None:
    """
    The controls under the body, under a rule, in this pane's words' face
    (``_words``), and how far down they took the cursor, for ``_foot_height``.
    Drawn in the dock window and not in a child of its own: the body above is
    the room left over, so nothing here scrolls, and a scroll of the body moves
    nothing here.
    """
    top = float(imgui.get_cursor_pos_y())
    imgui.separator()
    # Wrapped at the pane's edge, as the body is: a line under the presses is
    # one the operator must read to its end.
    imgui.push_text_wrap_pos(0.0)
    with _words():
        draw()
    imgui.pop_text_wrap_pos()
    pane.foot_drawn = float(imgui.get_cursor_pos_y()) - top


@contextmanager
def _words(*, small: bool = False) -> Iterator[None]:
    """
    This pane's own words -- its heading, its labels and its controls -- in the
    typeset family's proportional face where DETAIL is typeset, at the size the
    chrome draws them, or ``_LABEL_SCALE`` of it for a ``small`` label; in the
    chrome otherwise, as everything is there.

    A native line has one font and no fallback (``typeset.font``): an icon is
    in the chrome's face only, so one is drawn outside this, as a span of its
    own. A command, a path or code is never drawn inside it.
    """
    if not typeset.enabled(typeset.Pane.DETAIL):
        yield
        return
    px = float(imgui.get_font_size())
    with typeset.font(typeset.Weight.REGULAR, float(round(px * _LABEL_SCALE)) if small else px):
        yield


def _section(label: str) -> None:
    """``widgets.section``, its label one of this pane's small ones (``_words``)."""
    with _words(small=True):
        widgets.section(label)


def _visible_edge() -> float:
    """
    Where native text wraps in a body that can scroll sideways: the right edge of
    what is in sight.

    ``push_text_wrap_pos(0.0)`` means the edge of the *content* there, which a long
    literal line makes wider than the pane -- so a notice wrapped to it runs off
    the side, and the notices are the lines that must not.
    """
    return float(imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x)


def _begin_body(label: str, typeset_on: bool, foot: float = 0.0) -> bool:
    """
    Open a scrolling child for a body, as tall as the room left less ``foot``,
    which is kept under it for the pane's controls. ``end_child`` is the
    caller's, as ever.

    For typeset text the vertical scrollbar is always there and a horizontal one is
    allowed. Always, because a view is measured against the child's width, and a
    scrollbar that appeared when the text outgrew the pane would re-break every
    paragraph on that frame. Horizontal, because a literal line of several is
    never broken, and neither is a word of prose wider than the pane: the seam
    tells the window how far such text runs and the window is what reaches it.
    """
    # A negative height is ImGui's "the room left, less this".
    size = imgui.ImVec2(0.0, -foot if foot > 0.0 else 0.0)
    if not typeset_on:
        return bool(imgui.begin_child(label, size) if foot > 0.0 else imgui.begin_child(label))
    flags = (
        imgui.WindowFlags_.always_vertical_scrollbar.value
        | imgui.WindowFlags_.horizontal_scrollbar.value
    )
    return bool(imgui.begin_child(label, size, 0, flags))


QUESTIONS_REACH = "click the line under the session's log to answer here"


def unselected_heading(asked: int) -> str:
    """
    What the cursor's session owes the operator, for a node that owes nothing itself.

    The session's open questions are its own, whichever of its agents asked them, and
    DETAIL is the one place they are drawn -- so this line may say nothing waits only
    when none is open. The count is stated *in* the session, never *from* the node
    under the cursor, which may be a sub-agent that asked nothing.
    """
    if asked == 0:
        return "nothing waiting on you from"
    return f"{asked} question{'' if asked == 1 else 's'} open in"


def _nothing_selected(
    snap: Snapshot, pane: DetailState, focus: FocusState, foot: Callable[[], float]
) -> None:
    """
    No obligation under the cursor. Say which session it *is* on rather than going
    blank, so an empty pane is never confused with a broken one -- and then show
    what that session is saying.

    A running agent owes the operator nothing, which is exactly why this branch used
    to stop after two lines. Under the rule the pane is built on -- the row is where
    you act, DETAIL is what informs the act -- mid-turn prose belongs here, because
    the act it informs is the one you are deciding whether to interrupt.

    What it says is the room left where its body begins, less what ``foot`` gives
    for it there, which is kept under it for the session's history
    (``_HistoryReserve``).
    """
    node = focus.node(snap)
    record = snap.nodes.get(node) if node is not None else None
    if record is None:
        imgui.text_disabled("nothing needs you")
        return
    assert node is not None

    asked = len(decision_view.open_questions(snap, node[0]))
    imgui.text_colored(P.text_dim.vec4, unselected_heading(asked))
    if asked:
        # The count is the session's, so the name after it is the session's too: its
        # root node's task, or the cursor's own when the root has none to give.
        root = snap.nodes.get((node[0], None))
        _title_line(
            P.text, (root.task if root is not None else "") or record.task or "this session"
        )
        imgui.text_disabled(QUESTIONS_REACH)
    else:
        _title_line(P.text, record.task or "this session")
    effort = effort_line(record)
    if effort is not None:
        imgui.text_disabled(effort)

    # is_active is "mid-turn and will emit more", which is the tense this heading
    # needs. An idle or finished session keeps the section and reads in past tense
    # rather than losing the last thing it said.
    live = record.state.is_active
    if not live and record.deliverable:
        # The deliverable *replaces* the narration rather than sitting under it.
        # Both render this node's words, so drawing both would print the answer
        # twice -- and the point of a whole, settled render is that it reads
        # differently from a running tail. Two registers in one pane is one too many.
        _section("what it delivered")
        _deliverable(pane, node, record.deliverable, foot)
        return

    _section("what it is saying" if live else "what it said")
    _narration(pane, node, record.transcript, live=live, foot=foot)


def _deliverable(pane: DetailState, node: NodeId, text: str, foot: Callable[[], float]) -> None:
    """
    A sub-agent's answer, whole and fully rendered.

    Not tailed and not clipped, unlike the narration above it. The narration is a
    view of work in progress and drops its head to stay affordable; this is the
    thing the work was for, and a bound on it would be losing exactly the artifact
    the pane exists to show. It is finite by construction -- one final message from
    one sub-agent -- rather than by policy.
    """
    if typeset.enabled(typeset.Pane.DETAIL):
        if not text.strip():
            imgui.text_disabled("it delivered nothing")
            return
        # A child, although the dock window scrolls: a view culls to the window it
        # is in, and this one is as tall as the pane rather than as the answer.
        if _begin_body("##deliverable", True, foot()):
            _settled_markdown(pane, (node, "deliverable"), text)
        imgui.end_child()
        return
    blocks = pane.deliverable_blocks(node, text)
    if not blocks:
        imgui.text_disabled("it delivered nothing")
        return
    # A child in this register too, so the history's reserve is read where the
    # answer begins and the history has the room it is kept under it.
    # live=None: the sub-agent has stopped, so there is no in-progress block. The
    # same renderer CONTEXT's RICH mode uses, so a list or a fence cannot look like
    # one thing here and another there.
    if _begin_body("##deliverable", False, foot()):
        rich_pane.draw(pane.rich, blocks, None)
    imgui.end_child()


def _narration(
    pane: DetailState,
    node: NodeId,
    transcript: Transcript,
    *,
    live: bool,
    foot: Callable[[], float],
) -> None:
    """
    What the node has said this turn: watched while it arrives, read once it has.

    **In ImGui's own text it is wrapped text and not the block renderer the
    question view uses.** Rich rendering wants prose that has settled: a mid-turn
    parse re-runs on every frame a token arrives -- measured at ~1.6ms per KB, so a
    4KB turn costs a third of the frame budget, continuously -- and the incremental
    parser that would avoid that is a large invariant to maintain for a view whose
    job is to be glanced at.

    **Typeset sets both halves, each its own way.** A turn that has ended is one
    markdown view, as a question's is. A turn still arriving is a ``typeset.stream``:
    text already committed is laid out once, and the block still open is laid out
    again in each frame that brought more of it -- under a millisecond at the
    lengths ``DetailState.saying`` keeps, which bounds the turn from its start
    because that cost grows with what the stream holds. CONTEXT follows the same
    cursor and shows the same node's text in a view of its own: the two are two
    layouts of one text, and each pays for its own.
    """
    if typeset.enabled(typeset.Pane.DETAIL) and live:
        _live_markdown(pane, node, pane.turn_text(node, transcript), foot)
        return
    if typeset.enabled(typeset.Pane.DETAIL):
        pane.views.drop((node, "saying"))
        pane._saying_text = None
        text = pane.turn_text(node, transcript)
        if not text.strip():
            imgui.text_disabled("nothing said yet this turn")
            return
        if _begin_body("##narration", True, foot()):
            _settled_markdown(pane, (node, "narration"), text)
        imgui.end_child()
        return
    prose, dropped = narration_tail(transcript.turn_prose(), _NARRATION_LINES)
    if not prose.strip():
        imgui.text_disabled("nothing said yet this turn")
        return

    if dropped:
        imgui.text_colored(P.warn.vec4, f"… {dropped:,} earlier lines not shown")

    if _begin_body("##narration", False, foot()):
        imgui.push_text_wrap_pos(0.0)
        imgui.text_colored(P.text.vec4, prose)
        imgui.pop_text_wrap_pos()
        # Only a live turn is worth chasing. On a settled one the flag is left alone
        # so that returning to a running session resumes wherever the operator left
        # it, rather than being silently re-pinned by a session that had stopped.
        if live:
            pane.narration_follow = widgets.follow_tail(pane.narration_follow)
    imgui.end_child()


def _live_markdown(pane: DetailState, node: NodeId, text: str, foot: Callable[[], float]) -> None:
    """
    A turn still arriving, as markdown, pinned to its newest line until the
    operator scrolls up.

    One stream per node, handed the turn from its cut onward whenever the turn has
    grown. Text that extends what the stream holds is appended to it; a new cut, or
    a new turn, is not an extension and is read again from its start, in that frame.

    The child always has its vertical scrollbar and allows a horizontal one: the
    first so that the text does not re-break on the frame it outgrows the pane,
    the second because the seam reports how far a line that cannot be broken
    runs and leaves reaching it to the window.
    """
    if not text.strip():
        imgui.text_disabled("nothing said yet this turn")
        return
    shown, dropped = pane.saying(node, text)
    if dropped:
        imgui.text_colored(P.warn.vec4, f"… {dropped:,} earlier lines not shown")
    stream = typeset.stream(pane.views, (node, "saying"))
    if pane._saying_text is not text or not stream.text:
        stream.set_text(shown)
        pane._saying_text = text
    if _begin_body("##narration", True, foot()):
        stream.draw()
        pane.narration_follow = widgets.follow_tail(pane.narration_follow)
    imgui.end_child()


def _settled_markdown(pane: DetailState, key: Hashable, text: str) -> None:
    """
    A finished markdown text, whole unless it is long enough to stall the frame.

    Past ``review.SETTLED_LINES`` the head is set and the rest is one click away,
    with the count said. Not a tail and not a window: this is read from the top,
    and the click sets all of it for as long as the cursor stays.

    Under the bound the text is whole on the frame it is first drawn.
    """
    head, more = review.head_lines(text, review.SETTLED_LINES)
    if not more or pane.whole == key:
        typeset.markdown(pane.views, key, text)
        return
    typeset.markdown(pane.views, key, head)
    _offer_rest(pane, key, more, review.SETTLED_LINES + more)


def _offer_rest(pane: DetailState, key: Hashable, more: int, total: int) -> None:
    """
    Under a document set as far as the bound: how much is not, and the button
    that sets it. The inbox row's words for the same cut (``inbox._offer_whole``).

    One document is whole at a time: asking for another lets the first go back to
    its head, and with it the approve over it, if it is a parked call's.
    """
    imgui.push_text_wrap_pos(_visible_edge())
    imgui.text_colored(
        P.warn.vec4,
        f"… {more:,} more lines not set: all {total:,} would be read and laid out in one frame",
    )
    imgui.pop_text_wrap_pos()
    if widgets.small_button(f"set all {total:,} lines"):
        pane.whole = key


def _header(
    snap: Snapshot,
    obligation: Obligation,
    now: float,
    restored: AbstractSet[CommandId] = frozenset(),
) -> None:
    """
    Whose obligation, of what kind, waiting how long -- the row's own columns, with
    the title on one line of its own, shortened by ``_title_line``.

    The spawn marker comes from ``inbox`` for the same reason ``identity`` does: the
    row and this pane must not be able to disagree about how many sub-agents a yes
    here would make, and one function used twice is the only arrangement in which
    they cannot. The channel marker likewise, for who reads a decision's answer.
    """
    colour = P.obligation(obligation.kind)
    title, qualifier = inbox.identity(snap, obligation)
    marker = inbox.spawn_marker(snap, obligation)

    widgets.small_button_line()
    # The glyph is an icon, which only the chrome's face carries: a span of its
    # own, ahead of the words (``_words``).
    imgui.text_colored(colour.vec4, OBLIGATION_GLYPH[obligation.kind])
    imgui.same_line()
    with _words():
        imgui.text_colored(colour.vec4, _KIND_LABEL[obligation.kind])
        imgui.same_line()
        imgui.text_disabled(f"· {format_elapsed(now - obligation.since)}")
        imgui.same_line()
        if widgets.small_button("copy"):
            imgui.set_clipboard_text(plain_text(snap, obligation, restored))

        _title_line(P.text_strong, title)
        imgui.push_text_wrap_pos(0.0)
        imgui.text_colored(P.text_dim.vec4, widgets.flat_line(qualifier))
        if marker is not None:
            imgui.text_colored(P.accent.vec4, marker)
        channel = inbox.channel_marker(snap, obligation)
        if channel is not None:
            imgui.text_colored(P.warn.vec4, channel)
        imgui.pop_text_wrap_pos()


def _title_line(colour: Color, text: str) -> None:
    """
    A task as DETAIL heads its pane with it: on one line, cut to the room left on
    it by ``widgets.ellipsis_by`` -- the rule under the ``widgets.ellipsis`` the
    fleet card titles itself with, so the two shorten one task to one string at
    one width.

    One line whatever the task's length, because a session's opening task is
    whatever was pasted into the launcher, and a header that wraps it whole pushes
    everything the pane is for below the fold. The whole text stays reachable: in
    this line's tooltip and in what ``copy`` puts on the clipboard. BRIEF holds it
    only for a team launched fresh, whose first premise it is.
    """
    shown = widgets.ellipsis_by(
        text, imgui.get_content_region_avail().x, lambda s: float(imgui.calc_text_size(s).x)
    )
    imgui.text_colored(colour.vec4, shown)
    if shown != widgets.flat_line(text) and imgui.is_item_hovered():
        # Wrapped at a reading width rather than the screen's: a tooltip as wide
        # as the display is a line nobody can follow back to its start.
        imgui.begin_tooltip()
        imgui.push_text_wrap_pos(imgui.get_font_size() * _TOOLTIP_EMS)
        imgui.text_colored(colour.vec4, widgets.author_text(text))
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()


# -- bodies --------------------------------------------------------------------


def _approval(
    state: review.ReviewState,
    pane: DetailState,
    obligation: ApprovalNeeded,
    *,
    acts: bool = False,
    wrap: bool = True,
    connector: review.ParkedConnector | None = None,
    snap: Snapshot | None = None,
) -> int:
    """
    The change first, the call that produced it second, and with ``acts`` --
    where this pane is the place to act -- the editor in place of the body
    while ``e`` has the call open for editing (``inbox.editor``). Answers how
    many lines of the body the frame did not put on screen, which the queue
    row's own controls at the pane's foot are handed
    (``inbox.approval_controls``): approve is held while it is above zero.

    For a Write or an Edit the diff *is* the decision; ``content`` is a whole-file
    argument that would push it a screen and a half down. Arguments stay below it
    rather than moving out of the pane -- ``file_path`` is worth a glance and the
    Bash case has nothing else -- but they are the thing you scroll *to*, not the
    thing you scroll *past*.

    ``connector`` is what the call's connector last read as
    (``review.parked_connector_line``); None draws nothing. ``snap`` is what the
    write-request line is read from (``inbox.write_request``); None draws no
    such line.
    """
    pending = obligation.approval
    set_in = (pane.views, obligation.key) if typeset.enabled(typeset.Pane.DETAIL) else None
    imgui.text_colored(P.accent.vec4, pending.tool_name)
    # Its connector's last reading, for a connector call (connectors R5), as the
    # queue row says it (``review.parked_connector_line``).
    if connector is not None:
        imgui.text_colored((P.warn if connector.down else P.text_dim).vec4, connector.text)
    # The write request the call carries out, matched against the kept edit when
    # there is one since that is what approve sends, and what a request for a
    # session was resolved to when it parked, with its hold: both drawn by the
    # row's own functions so the two surfaces that can approve it say the same
    # words. Above the editor too: an edit of ``repo`` is read again before it
    # can lift a hold or launch, and the row says so.
    editing = acts and state.editing == pending.id
    # A request for a session read as the operator reads it says what approve
    # starts under its own fields, below (``_session_request``); under the
    # editor, and for every other call, where the row says it.
    request = review.is_session_request(pending) and not editing
    if snap is not None and not request:
        inbox.draw_write_request(
            snap,
            pending,
            state.edits.get(pending.id),
            _REQUESTERS,
            typeset_on=typeset.enabled(typeset.Pane.DETAIL),
        )
    if not request:
        inbox.request_resolution(state, pending)
    frame = int(imgui.get_frame_count())
    if editing:
        # The draft, in ImGui's own input and all of it: nothing is unset. The
        # editor says under it what the draft does to a declaration's provenance.
        inbox.editor(state, pending, wrap=wrap)
        state.body_shown(review.DETAIL, pending.id, 0, frame)
        return 0
    if not acts:
        # Not acting, and this pane can be the only one showing the call: an
        # ``a`` that was not sent is said here as well as on the inbox row.
        # Acting, the controls say it (``inbox.approval_controls``).
        not_sent = review.refusal_for(state, pending.id)
        if not_sent is not None:
            inbox.refusal_line(not_sent, set_in)

    # Said under either renderer: "what you approve is not what is drawn" is the
    # one line this body may not lose.
    edited = edit_differs(state, pending)
    if edited:
        parses = inbox.draft_parses(state.edits[pending.id])
        imgui.text_colored(P.warn.vec4, _EDITED_NOTICE if parses else _EDITED_UNPARSED)
    if pending.shown_args is not None:
        imgui.text_colored(P.warn.vec4, review.ESCAPED)
    # A declaration another lead asked for is judged on where it came from, so
    # that line heads the body, above anything that scrolls. From the drawable
    # twin, as every argument here is.
    # Under an edit, the provenance drawn is the agent's and not the one the
    # board will keep, and the line after it says what the board keeps.
    asked = declared_provenance(pending.tool_name, pending.args)
    if asked is not None:
        imgui.text_colored(P.accent.vec4, asked)
    dropped = inbox.edit_provenance(state, pending) if edited else None
    if dropped is not None:
        imgui.text_colored(P.warn.vec4, dropped)
    # A decision is laid out as the operator will be asked it, above the
    # arguments, which still list every field uncut: the queue row's own drawing.
    inbox.draw_raised_decision(obligation, snap, pane=typeset.Pane.DETAIL)
    # A unified string of white space holds no row and is headed as no diff,
    # whoever would have drawn it.
    has_diff = bool(pending.diff and pending.diff.strip())
    if has_diff:
        unset = _diff(state, pane, pending, obligation.key)
    else:
        # A call with no diff has no heading for one: the arguments are the
        # whole of it. The gate's prediction that it may not apply is said
        # all the same, where the diff would be.
        unset = 0
        _may_not_apply(pending.texts)
    if request:
        unset += _session_request(state, pane, pending, obligation.key, snap)
    if typeset.enabled(typeset.Pane.DETAIL):
        unset += _typeset_arguments(pane, pending, obligation.key)
    else:
        unset += _arguments(pane, pending, obligation.key)
    if request:
        _section(REQUEST_STARTS)
        # Each line is one string of pptmstr's, a path in it already ``visible``'s,
        # so it is set whole in this pane's words. The links stay in the chrome:
        # the arrow each one turns on is not in the proportional face.
        with _words():
            inbox.request_resolution(state, pending)
        if snap is not None:
            inbox.draw_request_links(snap, pending, state.edits.get(pending.id))
    # What ``review.withheld`` holds an approve on: lines of this body the frame
    # did not put on screen. Those past the bound that have not been asked for,
    # under either renderer, and all of a text the library stopped under.
    state.body_shown(review.DETAIL, pending.id, unset, frame)
    return unset


def _typeset_arguments(pane: DetailState, pending: PendingApproval, subject: str) -> int:
    """
    The call's arguments through the seam, as one document, under a Bash
    call's command in its well (``_well``). Answers how many lines of them the
    frame did not set: those past the bound and not asked for, and all of them
    when the library stopped (``ViewCache.unbuilt``).

    The prose argument of a call that has one is markdown and the library's;
    every other value is literal and ImGui's (``argument_parts``).
    """
    listed = listed_arguments(pending)
    if not _arguments_heading(pending, listed):
        return 0
    key = (subject, "arguments")
    more, total = _well(pending, pane.whole == key)
    built = 0
    if listed:
        columns = int(imgui.get_content_region_avail().x // imgui.calc_text_size("M").x)
        parts, (rest, all_of) = pane.arguments(pending, columns, pane.whole == key)
        typeset.document(pane.views, key, parts)
        more, total, built = more + rest, total + all_of, pane.views.unbuilt(key) or 0
    if more:
        _offer_rest(pane, key, more, total)
    return built + more


def _arguments_heading(pending: PendingApproval, listed: Mapping[str, Any]) -> bool:
    """
    The "arguments" heading, and "(none)" under it for a call that has none;
    False where nothing goes under it. A request for a session whose every
    argument is one of its own fields (``_session_request``) has no heading.
    """
    if not listed and _well_command(pending) is None:
        if review.is_session_request(pending):
            return False
        _section("arguments")
        imgui.text_disabled("(none)")
        return False
    _section("arguments")
    return True


def _well_command(pending: PendingApproval) -> str | None:
    """
    The command a Bash call runs as every approval surface draws it
    (``review.shown_command``), where it is drawn in a well (``_well``); None
    for a call with no string command.
    """
    if "command" not in pending.args:
        return None
    return review.shown_command(pending)


# What a Bash call's command is named over its well, as the arguments name theirs.
_WELL_NAME = "command"


def _well(pending: PendingApproval, whole: bool) -> tuple[int, int]:
    """
    A Bash call's command, named, in a well of the terminal's ground as a tool
    card is drawn on (``command_view.command_block``): every line numbered and
    every row a line was cut into at the pane's edge marked as one, so a break
    the pane made is never read as one the command has. Escaped as every
    approval surface escapes it (``review.shown_command``), so what is drawn is
    what the row draws, and set by ImGui: an approval's text is not the
    library's (``typeset`` module docstring).

    As far as ``review.SETTLED_LINES`` until ``whole``, as each argument is.
    Answers the lines left out and how many the command has, as
    ``lines_past_bound`` does; (0, 0) for a call with no such command.
    """
    command = _well_command(pending)
    if command is None:
        return 0, 0
    imgui.text_colored(P.text_dim.vec4, _WELL_NAME)
    left = command_view.command_block(
        command,
        key="approval-command",
        well=True,
        limit=None if whole else review.SETTLED_LINES,
        escaped=True,
    )
    if left:
        imgui.text_colored(P.warn.vec4, _not_set(left))
    return left, review.SETTLED_LINES + left if left else 0


# The arguments a request for a session is read by in DETAIL, as its own
# fields over what approve starts (``_session_request``), and in this order.
_REQUEST_FIELDS = ("branch", "task", "reason", "template", "model", "effort", "policy")
REQUEST_STARTS = "what approve starts"
TASK_LABEL = "task"
WHY_LABEL = "why"


def listed_arguments(pending: PendingApproval) -> Mapping[str, Any]:
    """
    The arguments this pane lists under its "arguments" heading: all of them,
    but a Bash call's command, which is in its well (``_well``), and a request
    for a session's own fields, which are read above (``_session_request``).
    """
    drawn: tuple[str, ...] = ()
    if _well_command(pending) is not None:
        drawn = ("command",)
    elif review.is_session_request(pending):
        drawn = _REQUEST_FIELDS
    if not drawn:
        return pending.args
    return {name: value for name, value in pending.args.items() if name not in drawn}


def request_shape(args: Mapping[str, Any]) -> str:
    """
    A request for a session's shape and rung on one line, from its arguments as
    a pane may read them: "template feature · model claude-sonnet-5 · medium
    effort · asks for strict". What it does not state is said as what it gets.
    """

    def said(name: str) -> str | None:
        value = args.get(name)
        return None if value is None else one_line(render_value(value))

    template, model, effort, policy = (said(n) for n in ("template", "model", "effort", "policy"))
    return " · ".join(
        (
            "no template" if template is None else f"template {template}",
            "the default model" if model is None else f"model {model}",
            "the default effort" if effort is None else f"{effort} effort",
            "no rung asked for: strict" if policy is None else f"asks for {policy}",
        )
    )


def _session_request(
    state: review.ReviewState,
    pane: DetailState,
    pending: PendingApproval,
    subject: str,
    snap: Snapshot | None,
) -> int:
    """
    A request for a session read as the operator reads it: its branch as a
    title; the task and why, the asker's words behind the author bar, each
    under a small label, with what the row says of a write request the task
    carries out under the task; and its shape and rung on one line
    (``request_shape``). What approve starts is said after the arguments left.

    The task and why are each set as far as the bound until they are asked
    for whole, as every argument is, and are one document to ask for. Answers
    the lines of them the frame did not set.
    """
    args = pending.args
    typeset_on = typeset.enabled(typeset.Pane.DETAIL)
    asked_for = (subject, "request")
    whole = pane.whole == asked_for
    branch = args.get("branch")
    with _words():
        if typeset_on:
            px = float(imgui.get_font_size())
            with typeset.font(typeset.Weight.BOLD, px):
                imgui.text_colored(P.text_strong.vec4, one_line(render_value(branch)))
        else:
            imgui.text_colored(P.text_strong.vec4, one_line(render_value(branch)))
    column = command_view.label_column(typeset.Pane.DETAIL, (TASK_LABEL, WHY_LABEL))
    unset = more = 0
    for label, name in ((TASK_LABEL, "task"), (WHY_LABEL, "reason")):
        text, rest = bounded(render_value(args.get(name, "")), whole)
        key = (subject, name)

        def asked(text: str = text, rest: int = rest, key: tuple[str, str] = key) -> None:
            if not text.strip():
                imgui.text_disabled(command_view.NOTHING_WRITTEN)
            else:
                _REQUESTERS.draw(key, text, typeset_on=typeset_on)
            if rest:
                imgui.text_colored(P.warn.vec4, _not_set(rest))

        command_view.labelled(typeset.Pane.DETAIL, column, label, asked)
        more += rest
        unset += rest + (_REQUESTERS.views.unbuilt(key) or 0)
        if name == "task" and snap is not None:
            inbox.draw_write_request(
                snap,
                pending,
                state.edits.get(pending.id),
                _REQUESTERS,
                typeset_on=typeset_on,
                links=False,
            )
    with _words():
        imgui.text_colored(P.text_dim.vec4, request_shape(args))
    if more:
        # Its own id: the arguments under it can offer a button of the same words.
        imgui.push_id("request")
        _offer_rest(pane, asked_for, more, review.SETTLED_LINES + more)
        imgui.pop_id()
    return unset


def _may_not_apply(texts: Sequence[DiffText] | None) -> None:
    """
    The gate's prediction that an edit has nowhere to land, as native lines that
    wrap at the pane's edge. **Predicts**: it is the gate's read of the file when
    the call parked, and the tool decides on the file as it is when the call runs.
    Then each file the diff shows as new because what is there could not be
    read (``inbox.shown_as_new``).
    """
    for reason in refusals(texts):
        imgui.text_colored(P.warn.vec4, f"may not apply: {reason}")
    for said in inbox.shown_as_new(texts):
        imgui.text_colored(P.warn.vec4, said)


def _diff(
    state: review.ReviewState, pane: DetailState, pending: PendingApproval, subject: str
) -> int:
    """
    What the call would change, under one heading and the gate's prediction.
    Answers how many of its lines the frame did not put on screen: none, unless
    the library stopped under the diff view or set less of the diff than it
    was handed (``ViewCache.unbuilt``).

    **Who draws the rows is the seam's answer** (``inbox.library_diff``, the
    question the inbox row asks of the same call): the library's diff view
    where its columns hold and every line fits the pane in the layout asked
    for (``typeset.diffs.too_wide``), and otherwise, and whenever that view is
    not what draws this diff, this pane's own lines (``_diff_lines``), which
    wrap. The heading and the prediction are the same lines either way, said
    before either.

    **What differs, and is meant to.** This pane's own lines are the unified
    string. The library's view is made from the call's texts, culls to the
    pane, and has no bound: every row of the change is in it, and a row is
    never broken, which is why a diff with a line wider than the pane is not
    drawn by it. Two columns are offered where the pane is
    ``_SIDE_BY_SIDE_PX`` wide; where a line is wider than they hold, the
    pane's own lines are one column and say so.

    **What may not differ: every line of the diff can be brought on screen in
    this pane, whoever draws it.** The diff shows what the arguments below do
    not -- the lines a Write removes, the file around an Edit -- so a line
    this pane left out would be one an approver here could not read.
    """
    assert pending.diff is not None
    lines = state.diff_lines.get(pending.id)
    if lines is None:
        # Split once per pending item, sharing the inbox's cache rather than
        # keeping a second one. A whole-file Write produces a diff as long as the
        # file, and two panes re-splitting it sixty times a second each is work
        # proportional to the change being reviewed -- backwards, since the large
        # diffs are the ones stared at longest.
        lines = pending.diff.splitlines() or [""]
        state.diff_lines[pending.id] = lines

    _section(f"diff · {len(lines):,} lines")
    _may_not_apply(pending.texts)
    key = (subject, "diff")
    held = inbox.library_diff(state, pending) if typeset.enabled(typeset.Pane.DETAIL) else None
    side_by_side = False
    if held is not None:
        roomy = imgui.get_content_region_avail().x >= _SIDE_BY_SIDE_PX
        if roomy:
            _, pane.side_by_side = imgui.checkbox("side by side", pane.side_by_side)
        side_by_side = roomy and pane.side_by_side
        # The library's view never breaks a row; this pane's lines wrap.
        if typeset.diffs.too_wide(pane.views, key, held, side_by_side=side_by_side, warning=False):
            if side_by_side:
                imgui.text_colored(P.text_dim.vec4, _NOT_SIDE_BY_SIDE)
            held = None
    if held is not None:
        # The prediction is said above, from the record: the view's copy would
        # be in a header row, which is cut at the pane's edge.
        shown = typeset.diff(pane.views, key, held, side_by_side=side_by_side, warning=False)
        if shown is not None:
            return pane.views.unbuilt(key) or 0
    else:
        # ``typeset.diff`` says this itself over a diff it hands back.
        hidden = inbox.hidden_in_rows(key, pending)
        if hidden is not None:
            imgui.text_colored(P.warn.vec4, hidden)
    _diff_lines(lines, key)
    return 0


def _diff_lines(lines: Sequence[str], view: Hashable) -> None:
    """
    A unified diff in ImGui's own text, every line of it, a line wider than the
    pane wrapped onto rows that are marked as continuing it, past its gutter
    (``inbox.diff_rows``, ``inbox.draw_diff_row``).

    As far as ``_MAX_DIFF_LINES`` the rows are drawn in place, every one of
    them every frame. A longer diff is the inbox row's rows (``inbox._diff_rows``):
    the same rows, in a child that scrolls and draws only the rows in sight,
    under one line saying so. All of it is in reach either way, which is why
    nothing here is reported as not on screen.
    """
    if len(lines) > _MAX_DIFF_LINES:
        imgui.text_colored(
            P.text_dim.vec4,
            f"{len(lines):,} lines is more than this pane draws in place "
            f"({_MAX_DIFF_LINES:,}): every line is in the box below, which scrolls",
        )
        inbox._diff_rows(lines, view)
        return
    # The rows are cut to the pane already, and a wrap ImGui made as well would
    # be a break with no mark on it.
    imgui.push_text_wrap_pos(-1.0)
    for row in inbox.diff_rows(view, lines, imgui.get_content_region_avail().x):
        inbox.draw_diff_row(row, lines)
    imgui.pop_text_wrap_pos()


def _arguments(pane: DetailState, pending: PendingApproval, subject: str) -> int:
    """
    The call's arguments in ImGui's own text. Answers how many lines of them the
    frame did not draw: those past the bound and not asked for.

    The bound is the typeset path's. Wrapped text is measured again in every
    frame it is drawn, so its cost here is per frame and not once; and the rule
    is one, so a call past it reads the same and waits the same whichever
    renderer is on.

    A Bash command is in its well (``_well``); every other value is drawn as
    ``shown_value`` has it.
    """
    args = listed_arguments(pending)
    if not _arguments_heading(pending, args):
        return 0
    key = (subject, "arguments")
    whole = pane.whole == key
    more, total = _well(pending, whole)
    for name, value in args.items():
        imgui.text_colored(P.text_dim.vec4, name)
        imgui.indent(12.0)
        text, rest = bounded(shown_value(pending.tool_name, name, value), whole)
        imgui.text_colored(P.text.vec4, text or "(empty)")
        if rest:
            imgui.text_colored(P.warn.vec4, _not_set(rest))
            more += rest
            total += review.SETTLED_LINES + rest
        imgui.unindent(12.0)
    if more:
        _offer_rest(pane, key, more, total)
    return more


def _question(snap: Snapshot, pane: DetailState, obligation: QuestionPending) -> None:
    record = snap.nodes.get(obligation.node)
    if record is None:
        imgui.text_disabled("this session is gone")
        return
    # The turn's prose, not a byte window over the stream. A question sitting
    # behind a large tool result used to render the tool result under this
    # heading -- the machinery displacing the words in the one pane whose job is
    # to inform the reply.
    _section("what it said")
    if typeset.enabled(typeset.Pane.DETAIL):
        text = pane.turn_text(obligation.node, record.transcript)
        if text.strip():
            _settled_markdown(pane, (obligation.key, "prose"), text)
        else:
            imgui.text_disabled("no output on this turn")
        imgui.spacing()
        imgui.text_disabled("reply, interrupt or close from the inbox row")
        return
    blocks = pane.prose_blocks(obligation.node, record.transcript)
    if blocks:
        # live=None: the turn has ended, so there is no in-progress block. Drawn
        # through the same renderer CONTEXT's RICH mode uses, so a list or a fence
        # cannot look like one thing here and another there.
        rich_pane.draw(pane.rich, blocks, None)
    else:
        imgui.text_disabled("no output on this turn")
    imgui.spacing()
    imgui.text_disabled("reply, interrupt or close from the inbox row")


def _failure(pane: DetailState, obligation: SessionFailed) -> None:
    _section("error")
    if typeset.enabled(typeset.Pane.DETAIL):
        # Literal, never markdown: an error is a traceback or a line from a CLI, and
        # an underscore in a path is an underscore. A traceback is set as its
        # lines are and the pane scrolls sideways to the end of a long one, like
        # an argument of several lines; one line is broken at the pane's edge,
        # by the library as the part's kind says (``Kind.WRAPPED_EXACT``:
        # selectable, every space kept). Not an approval: the library sets the
        # lines where it keeps their columns (``typeset.views.literal_unfit``),
        # so the line breaks that end a captured stream, which neither renderer
        # shows, are left off.
        text, omitted = clip(obligation.error or "no detail recorded", _MAX_ERROR_CHARS)
        text = text.rstrip("\n") or text
        kind = literal_kind(text, typeset.Role.LITERAL)
        typeset.plain(
            pane.views,
            (obligation.key, "error"),
            text,
            wrap=kind is not typeset.Kind.LITERAL,
            exact=kind is not typeset.Kind.WRAPPED,
            colour=P.danger,
            literal=True,
        )
        if omitted:
            imgui.text_colored(P.warn.vec4, f"… {omitted:,} more characters not shown")
        return
    imgui.text_colored(P.danger.vec4, widgets.author_text(obligation.error or "no detail recorded"))


# -- break-glass commands ---------------------------------------------------------

COMMAND_FROM_ROW = "run, refuse or cancel from its row in the inbox: nothing here acts"
# DETAIL's press that opens a command's row where the queue is not on screen.
OPEN_COMMAND = "open"


# -- pure helpers, testable without a GL context -------------------------------


def render_value(value: Any) -> str:
    """
    An argument value as the agent meant it, not as Python spells it.

    Strings go through unquoted and unescaped: this pane wraps, so a multi-line
    ``content`` should read as the file it will become. ``repr`` would render every
    newline as ``\\n`` and put the whole of a 200-line Write on one wrapped
    paragraph -- which is the loss this pane exists to undo, reintroduced by the
    formatting.

    Everything else keeps ``repr``, where the quoting is the information: a nested
    dict of edits and the bare word None must not look alike.
    """
    return value if isinstance(value, str) else repr(value)


def shown_value(tool_name: str, key: str, value: Any) -> str:
    """
    An argument as this pane draws it: `render_value`, except for the one
    argument that is run rather than read.

    A Bash command goes through ``gate.rows.command_shown``. This pane wraps,
    so a command's own line break and one the pane made at its edge are the
    same thing on screen unless the command's is marked; the marker ahead of
    each real break is what tells them apart. The clipboard copy
    (`plain_text`) stays the raw string, since that is the one a shell would
    be given.
    """
    shown = command_shown(tool_name, key, value)
    return render_value(value) if shown is None else shown


def narration_tail(prose: str, limit: int) -> tuple[str, int]:
    """
    The last ``limit`` lines of a turn, and how many were dropped ahead of them.

    Tail-anchored where ``clip`` is head-anchored, for the reason the inbox preview
    is: narration is watched rather than read from the top, and the interesting end
    of a turn in progress is the end. Reports the drop for the same reason every
    other bound in this pane does.
    """
    lines = prose.split("\n")
    if len(lines) <= limit:
        return prose, 0
    dropped = len(lines) - limit
    return "\n".join(lines[dropped:]), dropped


def narration_cut(text: str, ahead: int) -> tuple[int, int]:
    """
    Where to cut a markdown text so that about ``ahead`` lines are left out: the
    characters and the lines ahead of the cut.

    The cut is at the start of a block (``inbox.markdown_blocks``) that begins at
    the margin, so nothing after it reads differently for what was left out: not
    inside a fence, whose second half would be prose, and not at an indented line,
    which belongs to the list item over it. It is the first such block at or after
    line ``ahead``; with none there -- the rest of the text is one fence -- it is the
    last one before it, and more than was asked for is kept.
    """
    if ahead <= 0:
        return 0, 0
    source = text.split("\n")
    starts = [
        first
        for first, _ in inbox.markdown_blocks(source)
        if not source[first].startswith((" ", "\t"))
    ]
    later = [first for first in starts if first >= ahead]
    line = later[0] if later else max(starts, default=0)
    return sum(len(source[n]) + 1 for n in range(line)), line


def bounded(text: str, whole: bool) -> tuple[str, int]:
    """
    One argument of a parked call as far as this pane sets it unasked, and how many
    lines follow: all of it once the operator has asked (``whole``), and otherwise
    as far as the bound the inbox row holds the same call to.
    """
    return (text, 0) if whole else review.head_lines(text, review.SETTLED_LINES)


def lines_past_bound(texts: Iterable[str]) -> tuple[int, int]:
    """
    Over a call's arguments as text: how many lines ``bounded`` leaves out of them
    unasked, and how many lines the arguments it cuts have in all.
    """
    more = total = 0
    for text in texts:
        rest = bounded(text, False)[1]
        if rest:
            more += rest
            total += review.SETTLED_LINES + rest
    return more, total


def _not_set(more: int) -> str:
    """
    What is said in place, under an argument cut at the bound. The button is under
    the last argument (``_offer_rest``); an argument above it must not read as whole.
    """
    return f"… {more:,} more lines not set"


def wraps_at_spaces(text: str) -> bool:
    """
    Whether literal text reads the same broken at its spaces as it does as written.

    The seam's form that breaks at spaces makes a run of them one, and drops a
    line's indentation and a blank line; a word wider than the pane it breaks at
    the edge. So it is for one line of single-spaced words -- a subject, a title, a
    path, a one-line command -- which then breaks between words and not through
    them. Anything else is set whitespace-exact: a command shown with its heredoc's
    indentation removed is a different command.

    A line past ``_SENTENCE_CHARS`` is not a sentence, and is cut at the edge.
    """
    return len(text) <= _SENTENCE_CHARS and "\n" not in text and " ".join(text.split()) == text


def argument_parts(
    tool_name: str,
    raw_args: Mapping[str, Any],
    columns: int,
    *,
    whole: bool = False,
    command: str | None = None,
) -> tuple[typeset.Part, ...]:
    """
    A call's arguments as one document: each name dim and tight over its value.

    One document rather than a view per argument, so a selection runs from a name
    through its value into the next, and the whole call is one layout.

    A value is read as prose only where the argument is prose by the tool's contract
    (``inbox.prose_argument``, the row's own table): a concern's body, a task's
    detail, a spawn's prompt, a plan. Even
    there nothing enforces the contract, so what it is read *as* is the seam's
    answer and not this pane's: ``typeset.prose_parts``, the rule the inbox row uses
    for the same body.

    Every other value is the call verbatim, monospace, in one of three forms, and
    which is a fact about the text and not about the pane, so no value changes form
    as the pane is resized:

    * **several lines** -- a Write's ``content``, an Edit's ``old_string``, a command
      with a heredoc -- as the seam sets the role's (``typeset.multiline_kind``):
      unbroken, each line as written, and the pane scrolls sideways to a long one
      as it does to the diff above. A line of code broken mid-word at the pane's
      edge is harder to read than one that runs on;
    * **one line of single-spaced words** -- a path, a subject, a one-line command
      -- broken at its spaces, which alters nothing (``wraps_at_spaces``);
    * **any other single line** with every space kept and broken wherever the edge
      falls (``Kind.WRAPPED_EXACT``): there is no line structure to keep, and one
      line thousands of characters wide is not read by scrolling.

    A value that is not a string is its Python literal broken on its own structure
    (``_value_text``), and so several lines.

    A subject and a title are among them, in the literal face although the inbox row
    sets them in its prose face. The seam has two ways to the prose face and neither
    sets a subject as it was written: a markdown part reads ``*`` and ``_`` as
    emphasis, and a native line (``typeset.label``) has one font with no fallback,
    so the arrow a model puts in a subject is drawn as U+FFFD -- and is not part of
    this document's selection.

    Each value is set as far as ``bounded`` takes it, as the native block is, and
    says in place what it left out. There is no bound by character: a body of any
    length under the line bound is whole here, as it is in the inbox row.
    """
    prose = inbox.prose_argument(tool_name)
    exact = typeset.Kind.WRAPPED_EXACT
    role = typeset.Role.ARGUMENT
    parts: list[typeset.Part] = []
    for name, value in raw_args.items():
        parts.append(typeset.Part(name or '""', exact, "text_dim", tight=True, role=role))
        text, rest = bounded(_value_text(tool_name, name, value, columns, command), whole)
        if not text:
            parts.append(typeset.Part("(empty)", exact, role=role))
        elif not text.strip():
            # Whitespace alone would be set as nothing at all; its repr is something.
            parts.append(typeset.Part(repr(text), exact, role=role))
        elif name == prose and isinstance(value, str):
            parts.extend(typeset.prose_parts(text))
        else:
            parts.append(typeset.Part(text, literal_kind(text, role), role=role))
        if rest:
            parts.append(typeset.Part(_not_set(rest), exact, "warn", role=role))
    return tuple(parts)


def literal_kind(text: str, role: typeset.Role) -> typeset.Kind:
    """
    The form literal text is set in here: the role's own for several lines, and for
    one line broken at its spaces where that alters nothing and at the edge
    otherwise. ``argument_parts`` says why each.
    """
    if "\n" in text.strip("\n"):
        return typeset.multiline_kind(role)
    return typeset.Kind.WRAPPED if wraps_at_spaces(text) else typeset.Kind.WRAPPED_EXACT


def _value_text(
    tool_name: str, key: str, value: Any, columns: int, command: str | None = None
) -> str:
    """
    ``shown_value`` for a pane that breaks literal text at its edge and nowhere else.

    A Bash command is ``gate.rows.command_shown``'s, as on every approval surface:
    ``command`` where it is given (``review.shown_command``, of the command as
    sent), and otherwise of ``value``.
    Any other string is itself. Anything else is still its Python literal, quoting intact,
    but laid out by ``pprint`` to the pane's width: the ``repr`` of a MultiEdit's
    edits is one line thousands of characters long, and cut at the pane's edge it
    is a block of text with no visible structure.
    """
    shown = command if key == "command" and command is not None else None
    shown = shown if shown is not None else command_shown(tool_name, key, value)
    if shown is not None:
        return shown
    if isinstance(value, str):
        return value
    return pprint.pformat(value, width=max(columns, 20), sort_dicts=False)


def edit_differs(state: review.ReviewState, pending: PendingApproval) -> bool:
    """
    Whether approving this call would send something other than what is drawn.

    This pane always draws the call as the agent made it, and ``review.resolve``
    sends the operator's draft when there is one. Unlike the inbox row's own test,
    an open editor does not excuse it: the editor is in the row, and the diff here
    is still of the original while it is being typed in.

    Whether the draft differs is ``inbox.draft_is_edit``'s: ``gate.rows.is_edit``,
    the rule the gate stamps by.
    """
    draft = state.edits.get(pending.id)
    return draft is not None and inbox.draft_is_edit(draft, pending)


def refusals(texts: Sequence[DiffText] | None) -> tuple[str, ...]:
    """
    Each distinct reason the gate gives for an edit having no place to land, in the
    order the parts give them.
    """
    return tuple(dict.fromkeys(t.will_not_apply for t in texts or () if t.will_not_apply))


def _subject(key: Hashable) -> object:
    """
    Whose view a key names: the first half of ``(subject, part)``.
    """
    return key[0] if isinstance(key, tuple) and key else key


def live_subjects(snap: Snapshot, focus: FocusState) -> set[object]:
    """
    What this pane keeps views for: every obligation still owed, and the cursor's node.

    Wider than "what is drawn this frame" on purpose. Walking the queue with j/k
    draws one obligation at a time, and a view dropped on leaving is laid out again
    on coming back -- tens of milliseconds for a diff and its arguments, each way.
    An obligation's views go when it is settled; a node's narration and deliverable,
    which no obligation holds, go when the cursor leaves the node; a link's thread
    (``thread_subject``) when the cursor leaves the link.
    """
    subjects: set[object] = {obligation.key for obligation in snap.needs_you}
    node = focus.node(snap)
    if node is not None:
        subjects.add(node)
    link = focus.link(snap)
    if link is not None:
        subjects.add(thread_subject(link))
    return subjects


def thread_subject(link: Channel) -> tuple[str, str]:
    """
    The subject a link's thread keys its views by: its id, tagged so that no
    obligation's key or node can be equal to it.
    """
    return ("thread", link.id)


def plain_text(
    snap: Snapshot, obligation: Obligation, restored: AbstractSet[CommandId] = frozenset()
) -> str:
    """
    The obligation as text, for the clipboard.

    ImGui text is not selectable, so without this the one thing an operator most
    wants to do with a long Bash command -- paste it into a shell to understand it
    before approving -- is retyping. Unbounded on purpose: the caps above are about
    frame cost, and the clipboard has no frame.

    ``restored`` are the commands whose records came from a file
    (``inbox.CommandRows.restored``).
    """
    title, qualifier = inbox.identity(snap, obligation)
    parts = [f"{_KIND_LABEL[obligation.kind]}: {title} ({qualifier})", ""]

    match obligation:
        case ApprovalNeeded():
            pending = obligation.approval
            parts.append(f"tool: {pending.tool_name}")
            if pending.diff:
                parts += ["", pending.diff]
            parts += [""] + _arg_text(pending.args)
        case QuestionPending():
            record = snap.nodes.get(obligation.node)
            if record is not None:
                parts.append(record.transcript.turn_prose())
        case SessionFailed():
            parts.append(obligation.error or "no detail recorded")
        case DecisionOwed():
            parts += decision_view.plain_text(snap, obligation)
        case CommandOwed():
            command = obligation.command
            parts += command_view.command_text(
                command, inbox.command_role(snap, command), restored=command.id in restored
            )
        case PeerQuestionUnanswered() | PeerMailHeld() | CheckInDue() | CallAbandoned():
            parts.append(obligation.summary)
        case _:
            assert_never(obligation)

    return "\n".join(parts)


def _arg_text(raw_args: Mapping[str, Any]) -> list[str]:
    return [f"  {key} = {render_value(value)}" for key, value in raw_args.items()]
