"""
OPEN WITH YOU: everything any session waits on the operator for, one line each,
and the history of the session under the cursor.

**One list, whatever the session.** Grouped by session, the session whose item
has waited longest first and each session's items oldest first:

1. *Open decisions*: a ``DecisionOwed`` of ``Snapshot.needs_you``, which is every
   decision nobody has answered, dismissed or withdrawn.
2. *Asked commands*: a ``CommandOwed`` whose command is ``CommandState.ASKED``. A
   running one waits on nothing the operator can decide, and stopping it is its
   own row's.
3. *Asks made in conversation*: a lead ends its replies with a line ``Open with
   you: ...``, and the last such line of its latest finished reply is the ask
   (``open_ask``). Nothing is filed for it: the reply is the record, so closing
   one is the lead's next reply saying ``Open with you: nothing``, and the row
   follows it.
4. *A linked lead's wait* the other end was woken for (``PeerWakes.waited``),
   until it replies. A click is an ask's.

Every item is a row of the list, so nothing is badged on a card or listed twice.
A click on a decision or a command is a click on its row in NEEDS YOU
(``focus.to_obligation``); a click on an ask puts the cursor on its session
(``focus.to_node``) and brings that session's conversation in front.

**Built once per ``Snapshot.seq``** (``OpenRows``), not per frame. The line's age
is the one thing a frame computes, from the row's ``since``.

**History, under the list, for the session under the cursor** (``draw_history``):
its closed decisions and its ended commands, each behind a triangle that starts
closed, with their copy actions and a withdrawn decision's draft. They have left
the queue, so they are not DETAIL's, which draws only what is in front of the
operator, and a decision or command chosen in the fleet search that has closed is
revealed here (``fleet_find.choose``).

**At most one line per item**, and nothing in it wraps. An agent's text on such a
line is flattened, cut to what is left of the row, and drawn behind the author's
bar (``widgets.author_inline``) after the pane's words, never among them.
"""

from __future__ import annotations

import string
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass

from imgui_bundle import imgui

from ..addresses import role_name
from ..command import Command, CommandState
from ..fleetsearch import Kind
from ..model import CommandOwed, DecisionOwed, Obligation, Snapshot
from ..theme import Color, P
from ..transcript import Transcript
from . import command_view, decision_view, fleet_find, inbox, typeset, widgets
from .board_pane import Tone, bound_rows, tone_colour
from .command_view import command_text, log_path
from .decision_view import asker_role
from .focus import FocusState, Scope
from .widgets import author_inline, ellipsis_by, flat_line, format_elapsed, one_line


def draw(
    snap: Snapshot,
    focus: FocusState,
    now: float,
    decisions: decision_view.DecisionState | None = None,
    commands: inbox.CommandRows | None = None,
    rows: OpenRows | None = None,
    *,
    obligation_opened: Callable[[], None] | None = None,
    conversation_opened: Callable[[], None] | None = None,
) -> None:
    """
    Render the list, then the history of the session under the cursor. Never reads
    the store.

    ``rows`` is the shell's, kept across frames; without one the list is built
    for this call. ``obligation_opened`` and ``conversation_opened`` are called
    after the cursor has been pointed at a row's obligation or at an ask's session,
    so the shell can bring DETAIL or the conversation in front.

    ``decisions`` and ``commands`` are the inbox's own, as DETAIL is handed
    them: a draft is the one the inbox row holds, and a command's body is drawn
    from the state the row draws from.
    """
    node = focus.node(snap)
    # A tab-wide list scrolls sideways as one: a table or a code block in a typeset
    # history is wider than the pane and the library has no scroll of its own.
    sideways = int(imgui.WindowFlags_.horizontal_scrollbar)
    if not imgui.begin_child("##open", imgui.ImVec2(0.0, 0.0), 0, sideways):
        imgui.end_child()
        return
    rows = OpenRows() if rows is None else rows
    items = rows.items(snap)
    views = rows.views if typeset.enabled(typeset.Pane.OPEN) else None
    if not items:
        _notice(views, "nothing", "nothing is open with you", P.text_dim)
    shown: str | None = None
    rows.drawn = 0
    for item in items:
        if item.session != shown:
            shown = item.session
            _heading(snap, shown, rows, views is not None)
        if _item(item, now, rows, views is not None):
            if item.opens is not None:
                focus.to_obligation(item.opens)
                if obligation_opened is not None:
                    obligation_opened()
            else:
                focus.to_node(snap, (item.session, None), scope=Scope.SESSION)
                if conversation_opened is not None:
                    conversation_opened()
    del rows.fits[rows.drawn :]
    if node is None:
        fleet_find.unshown(_HISTORY_KINDS, None)
    else:
        draw_history(snap, node[0], now, decisions, commands, views=views)
    imgui.end_child()


def _notice(views: typeset.ViewCache | None, key: Hashable, text: str, colour: Color) -> None:
    """
    A line of the pane's own that wraps: set by the seam under ``key`` with ``views``.
    """
    if views is None:
        imgui.text_colored(colour.vec4, text)
    else:
        typeset.plain(views, key, text, mono=False, wrap=True, colour=colour)


# -- the list ------------------------------------------------------------------------

ASK_PREFIX = "open with you:"


@dataclass(frozen=True, slots=True)
class Item:
    """One line of the list."""

    session: str
    # On the store's clock, as an obligation's ``since`` is.
    since: float
    # The pane's words naming whose it is and what kind, before the age.
    who: str
    # What the line quotes, as its author wrote it.
    said: str
    # The obligation a click on this line puts the cursor on; None for an ask in conversation.
    opens: Obligation | None = None

    @property
    def key(self) -> str:
        return f"ask:{self.session}:{self.who}:{self.said}" if not self.opens else self.opens.key

    def parts(self, now: float) -> tuple[Part, ...]:
        """The line as drawn at ``now``."""
        return (Part(f"{self.who}, {format_elapsed(now - self.since)} ago:"), _quoted(self.said))


def open_ask(reply: str) -> str:
    """
    What the last ``Open with you:`` line of ``reply`` asks, or "" for none: no
    such line, one with nothing after the colon, or one that says "nothing"
    (any case, punctuation after it ignored).
    """
    ask = ""
    for line in reply.splitlines():
        # Markdown emphasis or code marks around the label or the line are not part of it.
        line = line.strip("`*_ \t")
        if line.lower().startswith(ASK_PREFIX):
            ask = line[len(ASK_PREFIX) :].strip("`*_ \t")
    return "" if ask.rstrip(string.punctuation + " ").lower() in ("", "nothing") else ask


class OpenRows:
    """
    The list for a snapshot, kept while ``Snapshot.seq`` has not moved, as
    ``fleet_find.FleetFind.results`` keeps its answer.

    A lead's ask is read from its last finished reply, and that read is kept per
    lead on what can change it: the published length, and the turn's start and
    whether it is open (``Transcript.turn``), because a turn ends without
    writing a byte. A lead whose transcript has not moved is not read again when
    the fleet moves.
    """

    def __init__(self) -> None:
        self._seq: int | None = None
        self._items: tuple[Item, ...] = ()
        self._asks: dict[str, _Ask] = {}
        # The seam's views of the pane's own wrapped lines (``_notice``).
        self.views = typeset.ViewCache()
        # Each line's last cut (``_line``) by its place in this frame's list, with
        # what it was cut from: as many as the lines drawn, and an age that moves
        # re-cuts its own line only.
        self.fits: list[tuple[Hashable, tuple[str, ...]]] = []
        self.drawn = 0

    def items(self, snap: Snapshot) -> tuple[Item, ...]:
        """The list for ``snap``: built when its ``seq`` is not the last one's."""
        if snap.seq != self._seq:
            self._items = self._build(snap)
            self._seq = snap.seq
        return self._items

    def _build(self, snap: Snapshot) -> tuple[Item, ...]:
        items: list[Item] = []
        for owed in snap.needs_you:
            if isinstance(owed, DecisionOwed):
                d = owed.decision
                who = f"decision from {asker_role(snap, d)}"
                items.append(Item(d.session_id, owed.since, who, d.question, owed))
            elif isinstance(owed, CommandOwed) and owed.command.state is CommandState.ASKED:
                c = owed.command
                who = f"command from {one_line(inbox.command_role(snap, c))}"
                items.append(Item(c.session_id, owed.since, who, c.reason, owed))
        for w in snap.lead_waits():
            if (marked := snap.peer_wakes.get(w.link)) and marked.waited == w.message:
                a, b = (one_line(role_name(snap, (s, None), s)) for s in (w.lead, w.other))
                items.append(
                    Item(w.lead, w.since, f"{a} has waited on {b}", snap.channels[w.link].name)
                )
        asks: dict[str, _Ask] = {}
        for node in snap.order:
            if node[1] is not None:
                continue
            record = snap.nodes[node]
            transcript = record.transcript
            at = (id(transcript), transcript.published_length, *transcript.turn())
            held = self._asks.get(node[0])
            if held is not None and held[0] == at:
                entry = held
            else:
                ask = _ask_of(transcript)
                # The lead's wait when the words first showed is the closest thing to
                # when it asked, and they keep that age while they stay the same.
                since = held[2] if held is not None and held[1] == ask else record.state_since
                entry = (at, ask, since)
            asks[node[0]] = entry
            if entry[1]:
                who = f"{one_line(role_name(snap, node, node[0]))} left open"
                items.append(Item(node[0], entry[2], who, entry[1]))
        self._asks = asks
        items.sort(key=lambda item: item.since)
        by_session: dict[str, list[Item]] = {}
        for item in items:
            by_session.setdefault(item.session, []).append(item)
        return tuple(item for group in by_session.values() for item in group)


# A lead's ask as last read: what it was read at (which transcript, its published
# length, its turn's start and whether that turn is open), its words, and since when.
_Ask = tuple[tuple[int, int, int, bool], str, float]


def _ask_of(transcript: Transcript) -> str:
    return open_ask(transcript.turn_prose(ended=True))


def _heading(snap: Snapshot, session_id: str, rows: OpenRows, on: bool) -> None:
    """A session's line: its task, behind the bar."""
    root = snap.nodes.get((session_id, None))
    task = _quoted(root.task if root and root.task else "(no task)")
    _line((Part("session"), task), Tone.HEADING, rows, on)


def _item(item: Item, now: float, rows: OpenRows, on: bool) -> bool:
    """
    One item on one line. Whether it was clicked: the line is a button the
    width of the pane under the text.
    """
    width = imgui.get_content_region_avail().x
    origin = imgui.get_cursor_screen_pos()
    imgui.push_id(item.key)
    height = imgui.get_text_line_height()
    clicked = imgui.invisible_button("##open", imgui.ImVec2(max(width, 1.0), height))
    if imgui.is_item_hovered():
        imgui.get_window_draw_list().add_rect_filled(
            origin, imgui.ImVec2(origin.x + width, origin.y + height), P.panel_alt.u32
        )
    imgui.pop_id()
    imgui.set_cursor_screen_pos(origin)
    _line(item.parts(now), Tone.PROSE if item.opens is None else Tone.ALARM, rows, on)
    return clicked


def _line(parts: Sequence[Part], tone: Tone, rows: OpenRows, on: bool) -> None:
    """
    The pane's words in ``tone``, then each quoted text behind the bar, cut so the
    whole fits. With ``on`` the pane's words are a ``typeset.label``, and measured in its face.
    The cut is measured again only when the parts, the width or a face or size moved.
    """
    width = imgui.get_content_region_avail().x
    key = (tuple(parts), width, imgui.get_font_size(), typeset.gate.epoch(), on)
    slot, rows.drawn = rows.drawn, rows.drawn + 1
    if slot < len(rows.fits) and rows.fits[slot][0] == key:
        texts = rows.fits[slot][1]
    else:
        texts = fit(
            parts,
            width,
            _measure,
            spacing=imgui.get_style().item_spacing.x,
            gutter=imgui.get_font_size(),
            own_measure=_label_measure if on else None,
        )
        rows.fits[slot : slot + 1] = [(key, texts)]
    colour = tone_colour(tone)
    imgui.push_text_wrap_pos(-1.0)
    for index, (part, text) in enumerate(zip(parts, texts, strict=True)):
        if index:
            imgui.same_line()
        if part.quoted:
            author_inline(text, colour if tone is Tone.PROSE else None)
        elif on:
            typeset.label(text, weight=typeset.Weight.REGULAR, colour=colour)
        else:
            imgui.text_colored(colour.vec4, text)
    imgui.pop_text_wrap_pos()


def _measure(text: str) -> float:
    return float(imgui.calc_text_size(text).x)


def _label_measure(text: str) -> float:
    with typeset.font(typeset.Weight.REGULAR):
        return _measure(text)


# -- the history of the session under the cursor ----------------------------------------


def draw_history(
    snap: Snapshot,
    session_id: str,
    now: float,
    decisions: decision_view.DecisionState | None,
    commands: inbox.CommandRows | None,
    *,
    views: typeset.ViewCache | None = None,
) -> None:
    """
    The session's closed decisions (``decision_view.draw_closed``)
    and its ended commands (``draw_ended_commands``), each behind a triangle that
    starts closed. Nothing at all for a session with neither.

    Both have left the queue, so neither is in front of the operator and
    neither is DETAIL's; this is where they are read again, copied, and where a
    draft that outlived its decision is let go of. Under an id of the session's,
    so each session's triangles keep their own open state.

    A decision or command chosen elsewhere and kept to reveal is revealed by
    the list that holds it. One neither list drew is over once they have been
    drawn (``fleet_find.unshown``): of this session, a dim line says it is not
    here, and is scrolled to the first time; of another, the operator has
    moved on and nothing is said.

    ``views`` sets the pane's own notices through the seam (``_notice``).
    """
    if decision_view.closed(snap, session_id) or ended_commands(snap, session_id):
        imgui.push_id(f"history-{session_id}")
        imgui.spacing()
        imgui.separator()
        imgui.push_text_wrap_pos(0.0)
        decision_view.draw_closed(snap, decisions, session_id, now)
        draw_ended_commands(snap, commands, session_id)
        imgui.pop_text_wrap_pos()
        imgui.pop_id()
    said_now = fleet_find.unshown(_HISTORY_KINDS, session_id)
    gone = fleet_find.missed(_HISTORY_KINDS, session_id)
    if gone is not None:
        imgui.push_text_wrap_pos(0.0)
        if said_now:
            imgui.set_scroll_here_y(1.0)
        _notice(views, "gone", not_in_history_line(gone), P.text_dim)
        imgui.pop_text_wrap_pos()


# What a reveal in the history can name.
_HISTORY_KINDS = (Kind.DECISION, Kind.COMMAND)


def not_in_history_line(item_id: str) -> str:
    """What the history says of a chosen decision or command it does not hold."""
    return f"{one_line(item_id)} is not in this session's history: nothing here was opened for it"


# -- a session's ended commands ---------------------------------------------------

# Ended commands listed for one session, newest first.
_MAX_ENDED = 20
ENDED_COPY = "copy"


def ended_commands(snap: Snapshot, session_id: str) -> tuple[Command, ...]:
    """Every command of a session that has ended, most recently ended first."""
    ended = [
        (c.end.at, c.id, c)
        for c in snap.commands.values()
        if c.session_id == session_id and c.end is not None
    ]
    return tuple(c for _, _, c in sorted(ended, key=lambda e: (e[0], e[1]), reverse=True))


def ended_heading(count: int) -> str:
    return f"commands ended in this session ({count})"


def unread_command_lines(snap: Snapshot, session_id: str) -> tuple[str, ...]:
    """
    One line for each asker that has not been handed how a command of its ended,
    drawn above the list and outside its triangle, because being woken is not
    reading. An end wakes the asker's session and not a worker asker, whose lead
    is told instead; a session that is not running is sent nothing; and the
    asker's own read marks it, or, once a worker asker can no longer run, its
    lead's read of it (``command_view.delivery_line``). So this is where one
    that sits unread shows.

    A withdrawal is not among them. Its asker made it (``command_view.delivery_line``).
    Nor is a command whose records do not say whether it was read
    (``Command.unread`` None): a build before reads were recorded wrote it, and
    a warning for every command of an earlier run would be false of the ones
    that were read. Its own body says so (``command_view.delivery_line``). One
    read back from files that record reads is counted like any other.
    """
    by_asker: dict[str, list[str]] = {}
    for command in reversed(ended_commands(snap, session_id)):
        role = widgets.one_line(inbox.command_role(snap, command))
        if command_view.delivery_line(command, role) is None or not command.unread:
            continue
        by_asker.setdefault(role, []).append(widgets.one_line(command.id))
    return tuple(
        f"ended, not yet read by {role}: {', '.join(ids)}" for role, ids in by_asker.items()
    )


def ended_label(snap: Snapshot, command: Command, now: float) -> str:
    """
    The line an ended command is listed under: its id, whose it was and how it
    ended, in this pane's words. Nothing its asker or a program wrote; a
    refusal's reason is the operator's own, on one line.
    """
    role = widgets.one_line(inbox.command_role(snap, command))
    return (
        f"{widgets.one_line(command.id)} from {role}: {command_view.row_state(command, now).text}"
    )


def draw_ended_commands(snap: Snapshot, rows: inbox.CommandRows | None, session_id: str) -> None:
    """
    The session's ended commands, behind a triangle that starts closed, each
    behind one of its own. Draws nothing for a session with none.

    This is where a command is read after its row has left the queue: what
    ran, how it ended, the end of what it wrote, where the rest is, and
    whether its asker has read any of that. Every body is
    ``command_view.draw_ended``'s.

    A command the operator chose elsewhere -- a decision's source, a gloss --
    is revealed here once, as ``decision_view.draw_closed`` reveals a
    decision: both triangles opened and the command scrolled to. An ended
    command's body holds no control, so opening it acts on nothing. One older
    than the ``_MAX_ENDED`` the list draws is drawn after them.
    """
    ended = ended_commands(snap, session_id)
    if not ended:
        return
    asked = fleet_find.to_reveal(Kind.COMMAND)
    shown, dropped = bound_rows(ended, _MAX_ENDED, keep=lambda c: c.id == asked)
    reveal = asked if any(c.id == asked for c in shown) else None
    now = 0.0 if rows is None else rows.now
    imgui.spacing()
    for line in unread_command_lines(snap, session_id):
        imgui.text_colored(P.warn.vec4, line)
    label = f"{ended_heading(len(ended))}###ended-commands"
    if reveal is not None:
        imgui.set_next_item_open(True)
    if not imgui.tree_node_ex(label, int(imgui.TreeNodeFlags_.span_avail_width)):
        return
    imgui.push_text_wrap_pos(0.0)
    for command in shown:
        imgui.push_id(f"ended:{command.id}")
        if command.id == reveal:
            imgui.set_scroll_here_y(0.0)
            imgui.set_next_item_open(True)
            fleet_find.revealed()
        opened = imgui.tree_node_ex(
            f"{ended_label(snap, command, now)}###body",
            int(imgui.TreeNodeFlags_.span_avail_width),
        )
        if opened:
            role = inbox.command_role(snap, command)
            restored = rows is not None and command.id in rows.restored
            if widgets.small_button(ENDED_COPY):
                imgui.set_clipboard_text("\n".join(command_text(command, role, restored=restored)))
            said = inbox.unrecorded_line(rows, command)
            if said is not None:
                imgui.text_colored(P.warn.vec4, said)
            command_view.draw_ended(
                command,
                role=role,
                now=now,
                log_path=log_path(command),
                restored=restored,
                snap=snap,
                pane=typeset.Pane.OPEN,
            )
            imgui.tree_pop()
        imgui.pop_id()
    if dropped:
        imgui.text_colored(P.text_dim.vec4, f"... {dropped} earlier ended command(s) not shown")
    imgui.pop_text_wrap_pos()
    imgui.tree_pop()


# The least of a row a quoted run is left, as a share of the row, when the
# pane's words on it would take more. A role can be longer than a narrow dock;
# cut whole, it would leave the quoted text no room at all.
QUOTED_SHARE = 0.45


def fit(
    parts: Sequence[Part],
    width: float,
    measure: Callable[[str], float],
    *,
    spacing: float,
    gutter: float,
    own_measure: Callable[[str], float] | None = None,
) -> tuple[str, ...]:
    """
    Each part's text, cut (``widgets.ellipsis_by``) so the whole row fits
    ``width``: the pane's words first, out of what the quoted runs' floor
    leaves, then the quoted runs out of what is left after them.

    Within each of the two, a run takes at most an even share of what remains
    and the shortest are placed first, so a run that fits whole gives what it
    does not use to the longer ones -- "you:" survives a long role beside it.

    A quoted run costs its ``gutter`` -- where the bar goes -- as well as its
    text, and every run after the first costs ``spacing``. ``own_measure``
    measures the pane's words where they are drawn in another face than the
    quoted runs.
    """
    quoted = [i for i, part in enumerate(parts) if part.quoted]
    own = [i for i, part in enumerate(parts) if not part.quoted]
    room = width - spacing * max(len(parts) - 1, 0) - gutter * len(quoted)
    cut = [""] * len(parts)

    def share(indices: list[int], left: float, measure: Callable[[str], float]) -> float:
        ordered = sorted(indices, key=lambda i: measure(flat_line(parts[i].text)))
        for count, i in enumerate(ordered):
            cut[i] = ellipsis_by(parts[i].text, left / (len(ordered) - count), measure)
            left -= measure(cut[i])
        return left

    floor = room * QUOTED_SHARE if quoted else 0.0
    unused = share(own, room - floor, measure if own_measure is None else own_measure)
    share(quoted, floor + unused, measure)
    return tuple(cut)


@dataclass(frozen=True, slots=True)
class Part:
    """
    A run of one line: the pane's words, or with ``quoted`` an agent's or the
    operator's, drawn behind the author's bar. Already one line.
    """

    text: str
    quoted: bool = False


def _quoted(text: str) -> Part:
    return Part(flat_line(text), quoted=True)
