"""
The history of a session: its closed decisions and its ended commands, which
DETAIL draws below what it shows for the session under the cursor.
"""

from __future__ import annotations

from collections.abc import Hashable

from imgui_bundle import imgui

from ..command import Command
from ..fleetsearch import Kind
from ..model import Snapshot
from ..theme import Color, P
from . import command_view, decision_view, fleet_find, inbox, typeset, widgets
from .board_pane import bound_rows
from .command_view import command_text, log_path
from .widgets import one_line


def _notice(views: typeset.ViewCache | None, key: Hashable, text: str, colour: Color) -> None:
    """
    A line of this module's own that wraps: set by the seam under ``key`` with ``views``.
    """
    if views is None:
        imgui.text_colored(colour.vec4, text)
    else:
        typeset.plain(views, key, text, mono=False, wrap=True, colour=colour)


def draw(
    snap: Snapshot,
    session_id: str | None,
    now: float,
    decisions: decision_view.DecisionState | None,
    commands: inbox.CommandRows | None,
    *,
    views: typeset.ViewCache | None = None,
) -> None:
    """
    The session's closed decisions (``decision_view.draw_closed``) and its ended
    commands (``draw_ended_commands``), each behind a triangle that starts closed,
    with their copy actions and a withdrawn decision's draft. Nothing at all for
    a session with neither.

    Both have left the queue, so neither is in front of the operator; this is
    where they are read again, copied, and where a draft that outlived its
    decision is let go of. Under an id of the session's, so each session's
    triangles keep their own open state.

    A decision or command chosen in the fleet search and kept to reveal is
    revealed by the list that holds it. One neither list drew is over once they
    have been drawn (``fleet_find.unshown``): of this session, a dim line says it
    is not here, and is scrolled to the first time; of another, the operator has
    moved on and nothing is said. ``session_id`` None is no session under the
    cursor: nothing is drawn, and a reveal that waits is over.

    ``views`` sets the notices through the seam (``_notice``).
    """
    if session_id is None:
        fleet_find.unshown(_HISTORY_KINDS, None)
        return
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
    ended, in DETAIL's words. Nothing its asker or a program wrote; a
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
                pane=typeset.Pane.DETAIL,
            )
            imgui.tree_pop()
        imgui.pop_id()
    if dropped:
        imgui.text_colored(P.text_dim.vec4, f"... {dropped} earlier ended command(s) not shown")
    imgui.pop_text_wrap_pos()
    imgui.tree_pop()
