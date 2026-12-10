"""
Talking to sessions that are already running.

Until this existed the application could only be talked to in one direction. An
agent that asked a question ended its turn and there was nowhere to answer it,
which made the thing unusable for the interactive work it was built for.

Send another prompt to a live session, interrupt it, or close it.
``AWAITING_INPUT`` is the state this pane exists to answer. Starting a session is
``ui/launcher.py`` -- a different act on a session that does not exist yet.

Everything leaves through ``Bridge.submit`` onto the asyncio thread. Nothing here
touches a session object directly, so the pool stays single-threaded.

**A message that was not delivered comes back to the box** with the reason it
did not go. One that had a line in the session's transcript is given back there
by the driver (``Transcript.given_back``) and taken from it each frame
(``ComposeState.settle``). One that had no run to be written in is given back by
the shell from the send's own answer (``app._send``). Both are on the UI thread
by the time they reach the box.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from imgui_bundle import imgui

from ..model import AgentState, NodeId, Snapshot
from ..theme import P
from ..transcript import SegmentKind
from . import transcript_pane, widgets
from .widgets import ellipsis


@dataclass
class ComposeState:
    """
    Draft reply text, per session, and the messages given back to it. UI thread
    only: what the asyncio thread gives back reaches here through the
    transcript, which is synchronised, and not through this.
    """

    # Reply drafts, keyed by node. Kept per node so switching selection mid-sentence
    # does not silently discard what was being typed to a different agent.
    replies: dict[NodeId, str] = field(default_factory=dict)
    focus_reply: bool = False
    # Why the text in a node's box came back, one line per message given back,
    # until it is sent again.
    returned: dict[NodeId, str] = field(default_factory=dict)
    # The boxes (``BOXES``) that have not been drawn for a node since text was
    # given back to it. Each box takes its own name off when it draws the node,
    # so two boxes drawing one node in one frame both see the change, whichever
    # draws first.
    unseen: dict[NodeId, set[str]] = field(default_factory=dict)
    # The given-back texts at the head of a node's box, as put there, until a
    # send: where the next one goes so they stay in the order they were sent.
    given: dict[NodeId, str] = field(default_factory=dict)
    # What Escape reverts SESSION's box to for a node, after text came back into it
    # while it was active (``widgets.Revert``).
    revert: dict[NodeId, widgets.Revert] = field(default_factory=dict)

    def prune(self, snap: Snapshot) -> None:
        for held in (self.replies, self.returned, self.unseen, self.given, self.revert):
            for node in [n for n in held if n not in snap.nodes]:
                del held[node]

    def give_back(self, node: NodeId, text: str, why: str) -> None:
        """
        Put ``text`` back in ``node``'s box, ahead of anything typed there
        since, and say ``why`` over it.
        """
        self._give_back(node, ((text, why),))

    def _give_back(self, node: NodeId, back: tuple[tuple[str, str], ...]) -> None:
        """
        Put each given-back text in ``node``'s box, in the order they were sent:
        after any given back earlier and still at the head of the box as it was
        put there, and ahead of what the operator typed. Add each reason under
        any still shown. A text equal to one already there is kept as well: it
        is another message, not given back for the same reason.

        Once the operator has edited the given-back head there is no telling
        where it ends, so the new texts go in at the top rather than into the
        middle of what they wrote.
        """
        draft = self.replies.get(node, "")
        texts = [text for text, _ in back]
        head = self.given.get(node)
        if head is not None and (draft == head or draft.startswith(head + "\n\n")):
            texts.insert(0, head)
            draft = draft[len(head) :].removeprefix("\n\n")
        self.given[node] = "\n\n".join(texts)
        self.replies[node] = "\n\n".join(texts + ([draft] if draft.strip() else []))
        said = self.returned.get(node)
        self.returned[node] = "\n".join(([said] if said else []) + [why for _, why in back])
        self.unseen[node] = set(BOXES)

    def first_sight(self, node: NodeId, box: str) -> bool:
        """
        Whether ``box`` is drawing ``node`` for the first time since text was
        given back to it, and so must reload and must not send this frame.
        """
        waiting = self.unseen.get(node)
        if waiting is None or box not in waiting:
            return False
        waiting.discard(box)
        if not waiting:
            del self.unseen[node]
        return True

    def sent(self, node: NodeId) -> None:
        """
        ``node``'s box was sent: empty it, drop what was said about what came
        back, and put the caret back -- a send deactivates the box (ImGui clears
        the active id on validate), and a reply is rarely the last thing said to
        a session that is still running.
        """
        self.replies[node] = ""
        self.returned.pop(node, None)
        self.given.pop(node, None)
        self.unseen.pop(node, None)
        self.focus_reply = True

    def settle(self, snap: Snapshot) -> None:
        """
        Take what every root's transcript has given back and nothing has taken
        into its box. O(roots) a frame: two counts are read before any lock is.

        The transcript keeps what has been taken (``Transcript.take_given_back``)
        and not this: a resume that replaces a live run takes the old run's onto
        its own transcript (``Transcript.carry_given_back``), and whichever of
        the two reads a prompt first is the only one that gets it.
        """
        for node, record in snap.nodes.items():
            if node[1] is not None:
                continue
            transcript = record.transcript
            if transcript.given_back_count <= transcript.given_taken:
                continue
            back = transcript.take_given_back()
            if back:
                self._give_back(node, tuple((each.text, each.why) for each in back))


@dataclass(frozen=True)
class TextEdges:
    """
    Where the log's text ran in the frame being drawn, as screen x: its left edge
    and its right one. SESSION reads them off the log's own window after drawing it
    (``app._log_text_edges``), so they hold whatever that log used -- its margin
    for its text mode, and its vertical bar where it showed one.
    """

    left: float
    right: float


def wants_send(submitted: bool, clicked: bool, draft: str) -> bool:
    """
    Whether this frame's input means "send it".

    Both composers -- this pane and the inbox's expanded question -- ask the same
    question of two different signals, and the whitespace rule is the part that
    matters: a session handed an empty turn spends a turn on nothing, and a draft
    of only newlines is exactly what a box bound to Enter accumulates.
    """
    return (submitted or clicked) and bool(draft.strip())


# The composers that write ``ComposeState.replies``: SESSION's and the inbox's.
SESSION_BOX = "session"
INBOX_BOX = "inbox"
BOXES = (SESSION_BOX, INBOX_BOX)


def said_why(state: ComposeState, node: NodeId, *, width: float | None = None) -> None:
    """
    Why the text in ``node``'s box came back, over the box, until it is sent.

    One line, however many messages came back and however long their reasons: the
    box under it moves when this line's height does, and a reason is read once, at
    the moment the operator looks at the box. A line that does not fit is clipped
    with an ellipsis, and the whole of it is the tooltip. ``width`` is where the
    line may run to; the window's edge when not given.
    """
    came_back = state.returned.get(node)
    if came_back is not None:
        line = why_line(came_back)
        edge = imgui.get_content_region_avail().x if width is None else width
        imgui.text_colored(P.danger.vec4, ellipsis(line, edge))
        if imgui.is_item_hovered():
            imgui.set_tooltip(came_back)


def why_line(returned: str) -> str:
    """
    The one line said over the box for ``ComposeState.returned``: its first
    reason, and how many more follow it. Pure.
    """
    reasons = [each for each in returned.splitlines() if each.strip()]
    if not reasons:
        return ""
    if len(reasons) == 1:
        return reasons[0]
    return f"{reasons[0]} (+{len(reasons) - 1} more)"


def reply_box(
    state: ComposeState,
    node: NodeId,
    box: str,
    size: imgui.ImVec2,
    *,
    wrap: bool,
) -> tuple[bool, str, bool]:
    """
    ``node``'s draft in ``box``, stored back every frame. Returns whether
    Ctrl+Enter was pressed, the draft, and whether text came back since
    ``box`` last drew this node -- a frame that is the first to show
    given-back text sends nothing, or it would go before the operator saw it.

    **One box per node** (``push_id``): selection moves without a click on
    the box -- a key, a jump from the inbox -- and a box with one id for every
    node would stay active across the move and hand one node's text to the
    next one's draft.

    **Escape.** ImGui reverts an active box to the text it held when the caret
    entered and hands that back. In the inbox's box Escape never changes the
    draft. In SESSION's it reverts what was typed, and text that came back
    since the caret entered counts as already there: it is the operator's
    message, not their edit, and a DROPPED one is in this box and nowhere else
    (``widgets.multiline_input``'s ``revert``).

    Stored every frame, not on a change flag: under ``CTRL_ENTER_SUBMITS`` the
    returned bool reports submission, so there is no per-keystroke signal to
    gate on.
    """
    if state.focus_reply:
        imgui.set_keyboard_focus_here()
        state.focus_reply = False
    fresh = state.first_sight(node, box)
    held = state.replies.get(node, "")
    reverts = box == SESSION_BOX
    imgui.push_id(f"{node[0]}:{node[1]}")
    try:
        submitted, draft = widgets.multiline_input(
            "##reply",
            held,
            size,
            wrap=wrap,
            flags=int(imgui.InputTextFlags_.allow_tab_input) | widgets.CTRL_ENTER_SUBMITS,
            reload=fresh,
            revert=state.revert.setdefault(node, widgets.Revert()) if reverts else None,
        )
    finally:
        imgui.pop_id()
    if not reverts and imgui.is_key_pressed(imgui.Key.escape):
        draft = held
    state.replies[node] = draft
    return submitted, draft, fresh


class Tone(Enum):
    """How a state line is inked: ``draw_conversation`` maps each to a palette colour."""

    QUIET = "quiet"
    AWAITING = "awaiting"
    SUPERVISING = "supervising"


@dataclass(frozen=True)
class StateLine:
    """
    The line over the composer. ``text`` is one line and short enough for a
    narrow pane; ``detail`` is the whole of what it is saying, shown as its
    tooltip. Nothing the operator needs to act on is only in the tooltip: the
    text says where a message sent now goes, and the detail says what follows.
    """

    text: str
    tone: Tone
    detail: str = ""


# The longest ``StateLine.text``, in characters. A pane the operator drags this
# narrow clips with an ellipsis (``widgets.ellipsis``) rather than wrapping.
STATE_LINE_MAX = 64


def state_line(state: AgentState, *, notice_turn: bool) -> StateLine:
    """
    What the composer says about where a message sent to a session in ``state``
    goes. ``notice_turn`` is whether the turn running is one pptmstr's own notice
    opened. Pure, so every variant's length is pinned without a frame.
    """
    if state.is_terminal:
        return StateLine(f"session {state.value} - it can no longer be messaged", Tone.QUIET)
    if notice_turn:
        # A turn pptmstr's own notice opened is running. The Outbox holds the
        # operator's prompt until that turn's result (sb-4, ``driver.Outbox``),
        # then hands it over at rest, where it opens a turn of its own. Checked
        # ahead of the state: ``AgentSession.notify`` moves no state, so a card
        # can still read waiting or supervising while the notice is answered.
        return StateLine(
            f"{state.value} - held until pptmstr's notice is answered",
            Tone.QUIET,
            "pptmstr's own notice is being answered; a message sent now is held "
            "until that turn ends, then gets a turn of its own",
        )
    if state is AgentState.AWAITING_INPUT:
        return StateLine("this session is waiting for you", Tone.AWAITING)
    if state is AgentState.RATE_LIMITED:
        # Held by the driver and retried once at the reset, so nothing is running
        # for a message to join: it is handed over as a turn of its own.
        return StateLine("rate limited - retrying by itself; a message now runs next", Tone.QUIET)
    if state is AgentState.SUPERVISING:
        # The lead's own turn has ended, so a prompt sent now is handed between
        # turns: it is dispatched as its own turn and answered without waiting
        # for the fan-out (scripts/verify_lead_turn_via_agent_session.py,
        # ANSWERED-IN-WAIT-LOOP, 2026-08-22). The 2.1.300 joining below is
        # about a prompt handed while a turn is under way, which this is not.
        return StateLine(
            "supervising - a message is read now",
            Tone.SUPERVISING,
            "supervising its sub-agents - a message will be read now, not after them",
        )
    if state is AgentState.SPAWNING:
        # No client yet: the pool answers DROPPED and ``app._send`` gives the
        # text back with its reason.
        return StateLine(
            f"{state.value} - not connected yet; a message comes back",
            Tone.QUIET,
            "a message sent before the session has connected is not delivered "
            "and comes back to the box",
        )
    # Mid-turn, in a turn the operator or the CLI itself opened. On CLI 2.1.300
    # what follows the hand-over decides it: a prompt handed during a tool call
    # is attached beside that call's result; one handed during the turn's last
    # reply runs as a turn of its own (2026-11-30, the A4 "Measured again"
    # paragraph of planning/2026-11-29-a-session-never-fails-silently.md). Which
    # of the two comes is not known when it is sent. A notice of pptmstr's held
    # behind this turn holds the prompt too (``Outbox.admit``), which this
    # cannot see; its receipt says queued.
    return StateLine(
        f"{state.value} - a message now joins this turn or runs next",
        Tone.QUIET,
        "a message sent now joins this turn beside the next tool result if the "
        "model calls another tool; otherwise, or if a notice of pptmstr's is "
        "waiting to go first, it gets a turn of its own",
    )


def draw_conversation(
    snap: Snapshot,
    state: ComposeState,
    selected: NodeId | None,
    *,
    send: Callable[[NodeId, str], None],
    interrupt: Callable[[NodeId], None],
    close: Callable[[NodeId], None],
    wrap: bool = True,
    log: TextEdges | None = None,
) -> None:
    """
    Reply to, interrupt, or close the selected session, between the log's text edges.

    ``log`` is where the log's text ran this frame, so the box starts where that
    text does and stops where it stops: short of the log's bar when it shows one,
    and at the margin its own text mode set. Without one -- no log was drawn, as
    for a session that is not loaded -- the composer keeps
    ``transcript_pane.margin_px`` at the UI font's size on both sides. Every line
    wraps at the right edge: a pane is as narrow as the operator drags it, and a
    line ImGui does not wrap runs under its edge.
    """
    state.prune(snap)
    origin = imgui.get_cursor_screen_pos().x
    if log is None:
        side = transcript_pane.margin_px(imgui.get_font_size())
        left, right = origin + side, origin + imgui.get_content_region_avail().x - side
    else:
        left, right = log.left, log.right
    # Indent(0) is ImGui's default indent spacing, not none.
    indent = left - origin
    if indent:
        imgui.indent(indent)
    # Where the box and every line stop, as the window-local x the wrap takes.
    imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + right - imgui.get_cursor_screen_pos().x)
    try:
        if selected is None or (record := snap.get(selected)) is None:
            imgui.text_disabled("select an agent to talk to it")
            return

        if selected[1] is not None:
            # Sub-agents have no input channel of their own; they are driven by their
            # parent. Saying so beats offering a box that would silently do nothing.
            imgui.text_disabled("sub-agents cannot be messaged directly.")
            imgui.text_disabled("talk to the session that spawned this one.")
            return

        closed = widgets.closed_line(record, unloaded="")
        if closed is not None:
            # No box and no buttons. There is no process to message, interrupt or
            # close, and a disabled composer under "done" reads as a session that
            # ran here and finished.
            imgui.text_disabled(closed)
            return

        line = state_line(
            record.state, notice_turn=record.transcript.turn_opened_by() is SegmentKind.NOTICE
        )
        edge = right - imgui.get_cursor_screen_pos().x
        shown = ellipsis(line.text, edge)
        match line.tone:
            case Tone.AWAITING:
                imgui.text_colored(P.state_awaiting_input.vec4, shown)
            case Tone.SUPERVISING:
                imgui.text_colored(P.state_supervising.vec4, shown)
            case Tone.QUIET:
                imgui.text_disabled(shown)
        if line.detail and imgui.is_item_hovered():
            imgui.set_tooltip(line.detail)

        imgui.spacing()
        said_why(state, selected, width=edge)

        disabled = record.state.is_terminal
        if disabled:
            imgui.begin_disabled()
        submitted, draft, fresh = reply_box(
            state,
            selected,
            SESSION_BOX,
            # As wide as the log's text, from where the box starts to its right edge.
            imgui.ImVec2(right - imgui.get_cursor_screen_pos().x, 80),
            wrap=wrap,
        )
        imgui.text_disabled("Ctrl+Enter sends, Enter for a new line")

        if wants_send(submitted, imgui.button("send"), draft):
            if fresh:
                # Held: the text that came back is on screen from this frame.
                # Validating deactivated the box, so the caret goes back.
                state.focus_reply = True
            else:
                send(selected, draft.strip())
                state.sent(selected)
        if disabled:
            imgui.end_disabled()

        imgui.same_line()
        # Interrupt is the recoverable lever: it stops the current turn and keeps the
        # session and its context. Closing is what actually reclaims the subprocess.
        if imgui.button("interrupt"):
            interrupt(selected)
        imgui.same_line()
        if imgui.button("close session"):
            close(selected)
        imgui.text_disabled("interrupt stops this turn; close ends the session")
    finally:
        imgui.pop_text_wrap_pos()
        if indent:
            imgui.unindent(indent)
