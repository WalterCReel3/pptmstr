"""
DIGEST: the round of the session under the cursor, read off its board.

**A pane of its own because it is not a task and not a concern.** The board is
those two tables; this is a reading of them and of the queue, for the person the
lead reports to. It is docked in BOARD's space because it is read with the
board, and it shows a digest exactly when BOARD shows a board
(``board_pane.shows_board``), so the two tabs never disagree about whether there
is a team here.

**Ordered by what the operator has to act on, not by the lead's report.** Top to
bottom:

1. *Taken without you*: every decision of the session its asker filed as
   already taken (``board.digest.taken_decisions``), the open ones first. Each is work
   an agent went on from that the operator has not ratified, and an answer that
   disagrees means work to undo. An open one is a line that puts the cursor on
   its NEEDS YOU row, as a click on that row does.
2. *Incidents*: those marked since the lead last read a digest first, then the
   earlier ones (``board.digest.digest`` from the lead's mark, which splits them).
3. Everything else -- changed, waiting, unverified -- behind one line that
   counts them, closed until the operator opens it. Open, it is the lead's
   slots as ``rest_rows`` draws them. Its open state is ImGui's, per session,
   for the life of the window.
4. *History*: the session's closed decisions and its ended commands, each
   behind a triangle that starts closed, with their copy actions and a
   withdrawn decision's draft (``draw_history``). They have left the queue, so
   they are not DETAIL's, which draws only what is in front of the operator;
   and they are the session's whether or not it is a team, so they are drawn
   under the one-line refusals too.

``read_digest`` hands the lead the same ``board.digest.Digest`` in its own order and
with none of this; the reorganisation is this pane's alone.

**The whole session, not a round.** The operator has no mark of their own -- a
second "what have I seen" would be a second cursor -- so the lead's mark is the
one drawn, and it is what "new" means in the incident section.

**At most one line per item in the first two sections**, and nothing in them
wraps. An agent's text on such a line -- a question, a subject -- is flattened,
cut to what is left of the row, and drawn behind the author's bar
(``widgets.author_inline``) after the pane's words, never among them.

The row type and the tone colours are ``board_pane``'s, and the author's bar is
``widgets``', so "not the application's own words" is one bar in every pane.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from imgui_bundle import imgui

from ..board.digest import (
    Digest,
    Reported,
    change_label,
    changed_heading,
    digest,
    digest_mark,
    incident_attribution,
    owed_counts,
    taken_decisions,
    unverified_heading,
    unverified_label,
)
from ..board.rows import board_concerns, board_tasks, has_board
from ..command import Command
from ..fleetsearch import Kind
from ..model import Answered, Decision, DecisionOwed, Dismissed, Snapshot, Withdrawn
from ..theme import P
from . import command_view, decision_view, fleet_find, inbox, typeset, widgets
from .author_views import AuthorViews
from .board_pane import Line, Tone, absent_line, bound_rows, shows_board, tone_colour
from .command_view import command_text, log_path
from .decision_view import asker_role
from .focus import FocusState
from .widgets import (
    author_inline,
    ellipsis,
    ellipsis_by,
    flat_line,
    format_elapsed,
    one_line,
)


def draw(
    snap: Snapshot,
    focus: FocusState,
    now: float,
    decisions: decision_view.DecisionState | None = None,
    commands: inbox.CommandRows | None = None,
) -> None:
    """
    Render the digest of the session under the cursor, and its history. Never
    reads the store.

    The one-line refusals are the board pane's, word for word and on the same
    conditions (``board_pane.absent_line``, ``shows_board``): a tab that said
    "not a team" beside one drawing a board would be two answers to one question.
    The history (``draw_history``) is drawn under a refusal as well: a session
    that is not a team can still have asked for a decision or a command.

    ``decisions`` and ``commands`` are the inbox's own, as DETAIL is handed
    them: a draft is the one the inbox row holds, and a command's body is drawn
    from the state the row draws from.
    """
    node = focus.node(snap)
    if node is None:
        # No history is drawn, and no session is the operator's to be told in.
        fleet_find.unshown(_HISTORY_KINDS, None)
        imgui.text_disabled("no session under the cursor")
        return

    session_id = node[0]
    absent = absent_line(snap, session_id)
    if absent is not None:
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(absent)
        imgui.pop_text_wrap_pos()
        draw_history(snap, session_id, now, decisions, commands)
        return
    if not shows_board(
        has_board(snap, session_id),
        len(board_tasks(snap, session_id)),
        len(board_concerns(snap, session_id)),
    ):
        imgui.text_disabled("this session is not a team")
        draw_history(snap, session_id, now, decisions, commands)
        return

    # A table or a code block in a typeset text is wider than the pane and the
    # library has no scroll of its own for one: the child is what scrolls.
    sideways = int(imgui.WindowFlags_.horizontal_scrollbar)
    if imgui.begin_child("##digest", imgui.ImVec2(0.0, 0.0), 0, sideways):
        mark = digest_mark(snap, session_id)
        whole = digest(snap, session_id)
        marked = whole if mark is None else digest(snap, session_id, mark)
        for item in (*taken_items(snap, session_id, now), *incident_items(marked, mark)):
            _item(item, focus)
        imgui.spacing()
        imgui.push_text_wrap_pos(0.0)
        # Cut short of the arrow and the frame's padding: a tree node's label
        # does not wrap.
        label = ellipsis(
            rest_label(whole), imgui.get_content_region_avail().x - 2.5 * imgui.get_font_size()
        )
        if imgui.tree_node_ex(
            f"{label}###{rest_id(session_id)}",
            int(imgui.TreeNodeFlags_.span_avail_width),
        ):
            draw_rest(rest_rows(whole, mark), rest_id(session_id))
            imgui.tree_pop()
        imgui.pop_text_wrap_pos()
        draw_history(snap, session_id, now, decisions, commands)
    imgui.end_child()


# The typeset views of the folded rows' agent texts. Held here for the reason
# ``decision_view._VIEWS`` is: ``draw`` is handed no presentation state of this
# pane's own.
_AUTHORED = AuthorViews()


def draw_rest(rows: Sequence[Line], key: str) -> None:
    """
    The folded rows in order: the pane's own words in their tone, and each
    ``Tone.AUTHOR`` row behind the author's bar -- a typeset document where
    ``typeset.enabled(Pane.DIGEST)`` this frame, ImGui's text otherwise.

    **One document to a row, never one to a run of rows.** Each is a different
    text -- a change's line, an unverified statement -- and set as one
    document a fence or a list one of them left open would take in the next, which
    is another author's words in the first's block. ``key`` names the digest
    (``rest_id``), so two sessions' rows are not each other's.
    """
    on = typeset.enabled(typeset.Pane.DIGEST)
    for index, row in enumerate(rows):
        if row.tone is Tone.AUTHOR:
            _AUTHORED.draw((key, index), row.text, typeset_on=on)
        else:
            imgui.text_colored(tone_colour(row.tone).vec4, row.text)


def draw_history(
    snap: Snapshot,
    session_id: str,
    now: float,
    decisions: decision_view.DecisionState | None,
    commands: inbox.CommandRows | None,
) -> None:
    """
    The fourth section: the session's closed decisions (``decision_view.draw_closed``)
    and its ended commands (``draw_ended_commands``), each behind a triangle that
    starts closed. Nothing at all for a session with neither.

    Both have left the queue, so neither is in front of the operator and
    neither is DETAIL's; this is where they are read again, copied, and where a
    draft that outlived its decision is let go of. Under an id of the session's,
    so each session's triangles keep their own open state, as the folded line's do.

    A decision or command chosen elsewhere and kept to reveal is revealed by
    the list that holds it. One neither list drew is over once they have been
    drawn (``fleet_find.unshown``): of this session, a dim line says it is not
    here, and is scrolled to the first time; of another, the operator has
    moved on and nothing is said.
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
        imgui.text_colored(P.text_dim.vec4, not_in_history_line(gone))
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
                pane=typeset.Pane.DIGEST,
            )
            imgui.tree_pop()
        imgui.pop_id()
    if dropped:
        imgui.text_colored(P.text_dim.vec4, f"... {dropped} earlier ended command(s) not shown")
    imgui.pop_text_wrap_pos()
    imgui.tree_pop()


def rest_id(session_id: str) -> str:
    """
    The id of the folded line, one per session: ImGui keeps a tree node's open
    flag by id, so each session's is its own and lasts as long as the window.
    """
    return f"rest-{session_id}"


def _item(item: Item, focus: FocusState) -> None:
    """
    One item on one line: the pane's words, then each quoted text behind the
    bar, cut so the whole fits the row. An item that opens a row is a button the
    width of the pane under the text.
    """
    width = imgui.get_content_region_avail().x
    origin = imgui.get_cursor_screen_pos()
    if item.opens is not None:
        imgui.push_id(item.opens.key)
        height = imgui.get_text_line_height()
        if imgui.invisible_button("##open", imgui.ImVec2(max(width, 1.0), height)):
            # What a click on the row in NEEDS YOU does: the row is the one
            # under the cursor, which is the one that is drawn open.
            focus.to_obligation(item.opens)
        if imgui.is_item_hovered():
            imgui.get_window_draw_list().add_rect_filled(
                origin,
                imgui.ImVec2(origin.x + width, origin.y + height),
                P.panel_alt.u32,
            )
        imgui.pop_id()
        imgui.set_cursor_screen_pos(origin)

    spacing = imgui.get_style().item_spacing.x
    texts = fit(
        item.parts,
        width,
        lambda text: float(imgui.calc_text_size(text).x),
        spacing=spacing,
        gutter=imgui.get_font_size(),
    )
    colour = tone_colour(item.tone)
    imgui.push_text_wrap_pos(-1.0)
    for index, (part, text) in enumerate(zip(item.parts, texts, strict=True)):
        if index:
            imgui.same_line()
        if part.quoted:
            author_inline(text, colour if item.tone is Tone.PROSE else None)
        else:
            imgui.text_colored(colour.vec4, text)
    imgui.pop_text_wrap_pos()


# -- pure helpers, testable without a GL context -------------------------------

# What the lead's mark is drawn as, between what it has reported and what it has not.
DIGEST_MARK = "-- the lead last read a digest here --"

TAKEN_HEADING = "TAKEN WITHOUT YOU"
NOTHING_TAKEN = "nothing taken without you"
INCIDENTS_HEADING = "INCIDENTS"
NO_INCIDENTS = "no incidents marked"
# Above the incidents from before the lead's mark.
EARLIER = "before the lead's last digest:"
NO_SUBJECT = "(no subject)"


# The least of a row a quoted run is left, as a share of the row, when the
# pane's words on it would take more. An incident's attribution can be longer
# than a narrow dock; cut whole, it would leave the subject no room at all.
QUOTED_SHARE = 0.45


def fit(
    parts: Sequence[Part],
    width: float,
    measure: Callable[[str], float],
    *,
    spacing: float,
    gutter: float,
) -> tuple[str, ...]:
    """
    Each part's text, cut (``widgets.ellipsis_by``) so the whole row fits
    ``width``: the pane's words first, out of what the quoted runs' floor
    leaves, then the quoted runs out of what is left after them.

    Within each of the two, a run takes at most an even share of what remains
    and the shortest are placed first, so a run that fits whole gives what it
    does not use to the longer ones -- "you:" survives a long role beside it.

    A quoted run costs its ``gutter`` -- where the bar goes -- as well as its
    text, and every run after the first costs ``spacing``.
    """
    quoted = [i for i, part in enumerate(parts) if part.quoted]
    own = [i for i, part in enumerate(parts) if not part.quoted]
    room = width - spacing * max(len(parts) - 1, 0) - gutter * len(quoted)
    cut = [""] * len(parts)

    def share(indices: list[int], left: float) -> float:
        ordered = sorted(indices, key=lambda i: measure(flat_line(parts[i].text)))
        for count, i in enumerate(ordered):
            cut[i] = ellipsis_by(parts[i].text, left / (len(ordered) - count), measure)
            left -= measure(cut[i])
        return left

    floor = room * QUOTED_SHARE if quoted else 0.0
    unused = share(own, room - floor)
    share(quoted, floor + unused)
    return tuple(cut)


@dataclass(frozen=True, slots=True)
class Part:
    """
    A run of one line: the pane's words, or with ``quoted`` an agent's or the
    operator's, drawn behind the author's bar. Already one line.
    """

    text: str
    quoted: bool = False


@dataclass(frozen=True, slots=True)
class Item:
    """One line of the first two sections."""

    parts: tuple[Part, ...]
    tone: Tone
    # The row in NEEDS YOU a click on this line puts the cursor on, or None.
    opens: DecisionOwed | None = None

    @property
    def text(self) -> str:
        """The line as read, for a test or a reader without the bar."""
        return " ".join(part.text for part in self.parts)


def _quoted(text: str) -> Part:
    return Part(flat_line(text), quoted=True)


def taken_items(snap: Snapshot, session_id: str, now: float) -> tuple[Item, ...]:
    """
    The first section: a heading and a line per decision taken without the
    operator, or one dim line saying there is none.

    An open one is in the warning colour, as its standing is in the decision's
    own body (``decision_view.standing_line``), and opens its NEEDS YOU row when
    that row exists. An ended one is dim, with the operator's answer when there
    is one.
    """
    taken = taken_decisions(snap, session_id)
    if not taken:
        return (Item((Part(NOTHING_TAKEN),), Tone.PROSE),)
    rows = {o.decision.id: o for o in snap.needs_you if isinstance(o, DecisionOwed)}
    still = sum(1 for d in taken if d.is_open)
    heading = f"{TAKEN_HEADING} ({still} open, {len(taken) - still} closed)"
    items = [Item((Part(heading),), Tone.HEADING)]
    for d in taken:
        role = asker_role(snap, d)
        if d.is_open:
            age = format_elapsed(now - d.raised_at)
            items.append(
                Item(
                    (Part(f"{role}, {age} ago:"), _quoted(d.question)),
                    Tone.ALARM,
                    rows.get(d.id),
                )
            )
        else:
            items.append(Item(_ended(d, role), Tone.PROSE))
    return tuple(items)


def _ended(d: Decision, role: str) -> tuple[Part, ...]:
    match d.outcome:
        case Answered(text=answer):
            said = _quoted(answer) if answer else Part("(nothing)")
            return (Part(f"{role}, answered:"), _quoted(d.question), Part("you:"), said)
        case Dismissed():
            return (Part(f"{role}, dismissed unanswered:"), _quoted(d.question))
        case Withdrawn(stop_reason=stop_reason) if stop_reason is not None:
            # The lead's act, not the asker's (``model.Withdrawn.stop_reason``).
            return (
                Part(f"{role}, withdrawn by its lead's stop of it:"),
                _quoted(d.question),
                Part("the lead's reason:"),
                _quoted(stop_reason),
            )
        case _:
            return (Part(f"{role}, withdrawn by its asker:"), _quoted(d.question))


def incident_items(d: Digest, mark: float | None) -> tuple[Item, ...]:
    """
    The second section, from a digest counted from ``mark``: a heading, the
    incidents since the mark, then the ones before it under a line that says so;
    or one dim line saying none is marked.

    Every incident in ``d`` is a line here, which is the digest's invariant on
    this surface: never fewer than the board holds.
    """
    if not d.incidents and not d.earlier_incidents:
        return (Item((Part(NO_INCIDENTS),), Tone.PROSE),)
    new, earlier = len(d.incidents), len(d.earlier_incidents)
    tally = f"{new}" if mark is None else f"{new} new, {earlier} earlier"
    items = [Item((Part(f"{INCIDENTS_HEADING} ({tally})"),), Tone.HEADING)]
    items += [_incident(r) for r in d.incidents]
    if d.earlier_incidents:
        items.append(Item((Part(EARLIER),), Tone.PROSE))
        items += [_incident(r) for r in d.earlier_incidents]
    return tuple(items)


def _incident(reported: Reported) -> Item:
    subject = reported.concern.subject
    said = _quoted(subject) if subject else Part(NO_SUBJECT)
    return Item((Part(incident_attribution(reported)), said), Tone.ALARM)


def _counted(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def rest_label(d: Digest) -> str:
    """The folded line: how many of each slot it holds."""
    return " · ".join(
        (
            _counted(len(d.changed), "change", "changes"),
            f"{len(d.waiting)} waiting",
            f"{len(d.unverified)} unverified",
        )
    )


def rest_rows(d: Digest, mark: float | None) -> tuple[Line, ...]:
    """
    The folded slots as the lines the pane draws, in order, with the lead's mark
    placed: changed, waiting, unverified.

    Pure, so the property the pane exists for is checkable without a frame: every
    unverified statement in ``d`` is a row here. Nothing is bounded. The board's
    task table caps its rows and says so; a cap here would be the digest showing
    fewer unverified items than the board holds, on the surface whose reader is
    the one who has to act on them.

    **The mark is a divider inside the changed slot**, which is in time order:
    above it is what the lead's last digest already covered, below it what has
    happened since. It is drawn only where the lead has read one, and it is drawn
    at the end of a list everything in which is old -- "nothing new since" is what
    that placement says.

    The waiting slot shows each queue row. This is the operator's surface and the
    queue is the operator's own.

    **A row is the pane's or an agent's, never part of each.** A label the pane
    composes around a title is flattened to one line, so the field cannot end the
    pane's line and begin another; a body is a row of its own with
    ``Tone.AUTHOR``, which is the only tone drawn behind the author's bar.
    """
    rows: list[Line] = [Line(changed_heading(d.changed), Tone.HEADING)]
    placed = mark is None or not d.changed
    for change in d.changed:
        if not placed and mark is not None and change.at >= mark:
            rows.append(Line(DIGEST_MARK, Tone.DIVIDER))
            placed = True
        rows.append(Line(one_line(change_label(change)), Tone.ITEM))
        if change.line:
            rows.append(Line(change.line, Tone.AUTHOR))
    if not placed:
        rows.append(Line(DIGEST_MARK, Tone.DIVIDER))

    if d.waiting:
        rows.append(
            Line(
                f"WAITING ON YOU ({len(d.waiting)}), oldest first: {owed_counts(d.waiting)}",
                Tone.HEADING,
            )
        )
    else:
        rows.append(Line("WAITING ON YOU (0): nothing in this session.", Tone.HEADING))
    for owed in d.waiting:
        rows.append(Line(one_line(f"{owed.kind.value}, {owed.who}: {owed.summary}"), Tone.ITEM))

    rows.append(Line(unverified_heading(d.unverified), Tone.HEADING))
    for item in d.unverified:
        rows.append(Line(one_line(unverified_label(item)), Tone.ALARM))
        if item.text:
            rows.append(Line(item.text, Tone.AUTHOR))
    return tuple(rows)
