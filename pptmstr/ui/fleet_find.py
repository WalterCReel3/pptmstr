"""
The find row over the rail: fleet search drawn, and choosing a hit
(``planning/2026-11-20-fleet-search.md`` R4, R5 and O5).

**Only choosing a hit moves the cursor** (R5). A click on a hit, or Enter in the
field for the first one listed, calls ``FocusState.to_node`` on the hit's session
with the scope its card would click with (``scope_for``), exactly as clicking that
card does. Typing, a new answer and the store moving under the answer move nothing:
the list re-sorts and the cursor stays where the operator left it, which is the
focus record's rule that selection changes only by an explicit operator act. A
task hit also asks the shell to open that task's board row (``task_opened``); the
rail passes on whatever the shell gave it, and None does nothing more than the
pointing.

**The answer is recomputed when the query or ``Snapshot.seq`` changes, and not
every frame** (R4). ``FleetFind.results`` keeps the last answer beside the pair it
was made for. ``now`` and ``wall`` move every frame and are read only for the
recency rank, which changes with a session's state, and a state change moves
``seq``.

**The key is ``/``** (O5, a team decision taken unattended, not the operator's).
``Ctrl+F`` is the transcript pane's own find, over that pane (``transcript_pane
.FIND_CHORD``); a second meaning for the same chord would depend on which pane
held the focus, which an operator cannot see at a glance. ``/`` is the
vim-and-browser key for "search", it fits the focus record's model of TRIAGE as
movement keys (``j``/``k``), and nothing else in the application binds it. It is
read wherever the rail is drawn, TRIAGE or FOCUS: the rail is the same pane in
both layouts, and a key that worked in one only would be a second thing to know.
It is ignored while any text field has the keyboard, while any popup is up, and
with a modifier down, so a ``/`` typed into a reply, a path or a menu stays there.

**What it does not do.** It counts nothing and keeps no query beyond this process
(the record's O1 waits on the operator). It searches no transcript (R3) and is
offered to no agent (R6).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import ModuleType

from imgui_bundle import imgui

from .. import fleetsearch
from ..fleetsearch import Found, Hit, Kind
from ..model import NodeId, Snapshot
from ..theme import P, hint_colour
from . import widgets
from .focus import FocusState, Scope

OPEN_KEY = imgui.Key.slash

_EMPTY = Found((), {}, 0, ())

# What a hit's kind is called on its line. The card's own hit says its project.
_KIND_WORD = {
    Kind.TASK: "task",
    Kind.NOTE: "note",
    Kind.DECISION: "decision",
    Kind.COMMAND: "command",
    Kind.LINK: "link",
}


@dataclass
class FleetFind:
    """
    The find row's presentation state. Never enters the store, as no pane's
    half-typed text does.

    ``open``, ``focus`` and ``active`` are ``transcript_pane.FindBar``'s: shown,
    owed the keyboard on the next draw, and holding it when the last frame ended.
    """

    open: bool = False
    query: str = ""
    focus: bool = False
    active: bool = False
    # The (query, seq) the kept answer was made for, and the answer.
    _made_for: tuple[str, int] | None = None
    _found: Found = field(default_factory=lambda: _EMPTY)
    # The ImGui frame whose Escape closed the row, or -1, and whether that press
    # has been seen held since (``spent_escape``).
    escaped_in: int = -1
    escape_held: bool = False

    def show(self) -> None:
        self.open = True
        self.focus = True

    def close(self) -> None:
        """
        Close the row. The query is kept for the next ``/``.
        """
        self.open = False
        self.focus = self.active = False

    def escape(self, frame: int) -> None:
        """
        Close the row on the Escape of ImGui frame ``frame``, which is then the row's.
        """
        self.close()
        self.escaped_in = frame
        self.escape_held = True

    def spent_escape(self, frame: int, down: bool) -> bool:
        """
        Whether Escape on ImGui frame ``frame`` is the row's, as
        ``transcript_pane.FindBar.spent_escape`` answers it for the transcript's
        row: the press that closed the row, on its own frame or on any repeat
        while it is held. ``down`` is whether Escape is down on ``frame``. Asked
        once a frame by ``app._handle_keys``, because asking is what lets the
        press go once the key is seen up.
        """
        if not down:
            self.escape_held = False
        return frame == self.escaped_in or self.escape_held

    def results(self, snap: Snapshot, now: float, wall: float) -> Found:
        """
        The answer for the query over ``snap``: the kept one while neither the
        query nor ``snap.seq`` has changed, and a fresh ``fleetsearch.search``
        otherwise.
        """
        key = (self.query, snap.seq)
        if key != self._made_for:
            self._found = fleetsearch.search(snap, self.query, now, wall)
            self._made_for = key
        return self._found


def opens(
    *,
    pressed: bool,
    modifier: bool,
    item_active: bool,
    keyboard_captured: bool,
    popup_open: bool,
) -> bool:
    """
    Whether ``OPEN_KEY``, read on this frame as ``pressed``, opens the row:
    not with a modifier down, and not while a field, the keyboard or a popup has
    it (see the module docstring).
    """
    return pressed and not (modifier or item_active or keyboard_captured or popup_open)


def scope_for(hit: Hit, expanded: set[str]) -> Scope:
    """
    The scope a click on the hit's card would use: the root stands for its whole
    session while its group is collapsed, and for itself alone once it is open
    (``rail._group``).
    """
    return Scope.AGENT if hit.session[0] in expanded else Scope.SESSION


def choose(
    snap: Snapshot,
    focus: FocusState,
    hit: Hit,
    expanded: set[str],
    task_opened: Callable[[str, str], None] | None,
) -> None:
    """
    The operator chose ``hit``: point the cursor at its session as its card's
    click does, and for a task ask for its board row (``task_opened``).
    """
    focus.to_node(snap, hit.session, scope=scope_for(hit, expanded))
    if hit.kind is Kind.TASK and hit.item is not None and task_opened is not None:
        task_opened(hit.session[0], hit.item)


def _title(snap: Snapshot, root: NodeId) -> str:
    rec = snap.nodes.get(root)
    return fleetsearch.card_title(rec) if rec is not None else root[0]


def hit_line(snap: Snapshot, hit: Hit) -> str:
    """
    One hit as its line says it: the card it is on, then what it is. Store text,
    unescaped; drawn through ``widgets.ellipsis``.
    """
    title = _title(snap, hit.session)
    if hit.kind is Kind.SESSION:
        rec = snap.nodes.get(hit.session)
        project = fleetsearch.project_name(rec) if rec is not None else ""
        return f"{title} · {project}" if project else title
    item = hit.item or ""
    return f"{title} · {_KIND_WORD[hit.kind]} {item}: {hit.label}"


def status(found: Found, query: str) -> str:
    """What the row says beside the field: nothing until a word is typed."""
    if not fleetsearch.words_of(query):
        return ""
    if not found.hits:
        return "no matches"
    return f"{len(found.hits)} found"


def notes(snap: Snapshot, found: Found) -> list[str]:
    """
    The lines under the hits: what each bound left out, and the closed cards
    whose boards are not loaded and so were not searched (``Found.unloaded``).
    """
    lines = [
        f"{count} more in {_title(snap, (sid, None))}" for sid, count in found.more.items() if count
    ]
    if found.more_total:
        lines.append(f"{found.more_total} more not listed")
    if found.unloaded:
        lines.append(
            f"{len(found.unloaded)} closed session(s) not searched: a board loads when "
            "its session is resumed"
        )
    return lines


def handle_key(find: FleetFind, gui: ModuleType = imgui) -> None:
    """
    ``OPEN_KEY`` opens the row and gives its field the keyboard.

    ``gui`` is the drawing pane's own ``imgui`` name, as ``theme.hint_colour``
    takes it, so a test that fakes the rail's records this too.
    """
    io = gui.get_io()
    if opens(
        pressed=bool(gui.is_key_pressed(OPEN_KEY, False)),
        modifier=bool(io.key_ctrl or io.key_alt or io.key_super),
        item_active=bool(gui.is_any_item_active()),
        keyboard_captured=bool(io.want_capture_keyboard),
        popup_open=bool(gui.is_popup_open("", gui.PopupFlags_.any_popup_id.value)),
    ):
        find.show()


def draw(
    snap: Snapshot,
    focus: FocusState,
    find: FleetFind,
    now: float,
    wall: float,
    expanded: set[str],
    task_opened: Callable[[str, str], None] | None = None,
    gui: ModuleType = imgui,
) -> None:
    """
    The row, when it is open: the field, its status and close button, then
    every hit as a line to choose, then the notes. When closed it calls nothing
    on ``gui``. ``gui`` is the pane's ``imgui``, as ``handle_key`` takes it.
    """
    if not find.open:
        return
    if find.focus:
        gui.set_keyboard_focus_here()
        find.focus = False
    close_w = widgets.small_button_width("x")
    gui.set_next_item_width(max(80.0, gui.get_content_region_avail().x - close_w - 80.0))
    with hint_colour(gui, dialog=False):
        entered, query = gui.input_text_with_hint(
            "##fleet-find",
            "find in the fleet",
            find.query,
            gui.InputTextFlags_.enter_returns_true.value,
        )
    active = gui.is_item_active()
    escaped = (active or find.active) and gui.is_key_pressed(gui.Key.escape, False)
    if query != find.query and not escaped:
        find.query = query
    find.active = active
    found = find.results(snap, now, wall)
    gui.same_line()
    gui.text_disabled(status(found, find.query) or " ")
    gui.same_line()
    clicked_close = widgets.small_button("x##fleet-find")

    chosen: Hit | None = found.hits[0] if entered and found.hits else None
    width = gui.get_content_region_avail().x
    for index, hit in enumerate(found.hits):
        at = gui.get_cursor_pos()
        picked, _ = gui.selectable(f"##fleet-hit-{index}", False)
        gui.set_cursor_pos(at)
        gui.text_unformatted(widgets.ellipsis(hit_line(snap, hit), width))
        if picked:
            chosen = hit
    for line in notes(snap, found):
        gui.push_style_color(gui.Col_.text, P.text_dim.vec4)
        gui.text_unformatted(widgets.ellipsis(line, width))
        gui.pop_style_color()
    gui.separator()

    if chosen is not None:
        choose(snap, focus, chosen, expanded, task_opened)
    if escaped:
        find.escape(int(gui.get_frame_count()))
    elif clicked_close:
        find.close()
