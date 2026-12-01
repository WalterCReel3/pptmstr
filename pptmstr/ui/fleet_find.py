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

**A decision or a command opens its own row** (R7 of
``planning/2026-11-30-decisions-reach-the-operator.md``). One still in the queue
(``fleetsearch.queue_row``) is pointed at itself, not at its session's oldest
row, and the shell's ``obligation_opened`` is called, as a card's badge calls
it: in FOCUS DETAIL is the one pane that draws that row, and the shell brings
it in front. A command's row is left closed, as a badge leaves it: its text and its Run
are opened by the operator's act on that row (``command_view.CommandViewState``),
and a click in another pane is not that act. One that has left the queue is read
in its session's history, so the session is pointed at and the item is kept to
be revealed there (``to_reveal``, ``revealed``): the history opens its triangles
for it once, scrolls to it, and is then the operator's again. A later choice
replaces a reveal not yet drawn.

**A team note opens on its board** (R7: "the board's note for a team concern").
Its session is pointed at, the note is kept to reveal, and the shell is asked
for the note's board row through ``task_opened``, which is BOARD's one way in
front: it opens the row its id names on that board. The board reads the id as
the note's because the reveal names it (``to_reveal``), so a task that happens
to carry a concern's id is not taken for it.

**A reveal is had once, by the pane that draws it.** Whatever drew the
session's items without the one kept clears it (``unshown``): a pane drawing
the item's own session says so in a dim line while the operator stays there
(``missed``), and a pane drawing another session lets it go unsaid, since the
cursor has moved on. Either way it cannot fire later, on a later draw.

**A link opens its thread** (A.3 of the same record). A link the store holds
is pointed at as a card's channel line points at it (``FocusState.to_link``),
and the shell's ``link_opened`` is called. A hit naming one message of it --
what a message's gloss chooses, ``Hit.message`` -- is kept for the thread to
open at (``to_open_at``, ``opened_at``): DETAIL's thread scrolls to that
message once and clears it, and a later choice replaces it.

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

**Ids glossed in a pane** (``planning/2026-11-30-decisions-reach-the-operator.md``
A.3, R6). ``draw_glosses`` draws, under an author's text, one link for each id in
it that the store resolves (``idgloss.glossed``): the id, what kind of record it
is, and its title in quotes, in the application's link ink and outside the author
bar, so it is never read as the author's words. The author's text is drawn by its
pane as it always was. A click is a fleet-search choice: ``ask`` keeps the hit,
and the rail's next ``draw`` -- open row or not -- hands it to ``choose``, which
the rail calls with the cursor and the shell's ``task_opened``. Those are the
rail's to hold and a pane drawing an author's text has neither, so the hit waits
one frame in this module (``_ASKED``) rather than each pane being handed the
cursor. The last click of a frame wins. The slot is presentation state, as the
cursor is, and is only read and cleared on the frame's one thread; what waits in
it is a hit, which names an item and acts on nothing until ``choose`` points at
it. A ``sources`` list is glossed by ``draw_sources``, which resolves each entry
as the id it is, without the prose filter (O3): an entry is an id or a path by
construction, so a task named like a word is still one. A gloss is cached per text while
``Snapshot.seq`` holds (``_GlossCache``), as the find row's answer is.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import ModuleType

from imgui_bundle import imgui

from .. import fleetsearch, idgloss
from ..fleetsearch import Found, Hit, Kind
from ..idgloss import Glossed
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
    *,
    history_opened: Callable[[], None] | None = None,
    link_opened: Callable[[], None] | None = None,
    obligation_opened: Callable[[], None] | None = None,
) -> None:
    """
    The operator chose ``hit``: point the cursor at its session as its card's
    click does, and for a task ask for its board row (``task_opened``). A
    decision or command in the queue is pointed at itself; one that has left it
    is kept for its session's history to reveal (the module docstring), and
    ``history_opened`` is called so the shell can bring that history in front.
    A link the store holds is pointed at itself, its thread, as a card's
    channel line points at it, and ``link_opened`` is called; a hit naming one
    message of it is kept for the thread to open at (``to_open_at``). After a
    row in the queue is pointed at, ``obligation_opened`` is called, as a card's
    badge calls it, so the shell can bring DETAIL in front where FOCUS acts on
    it. A team note is kept for its board to reveal and its row is asked for
    through ``task_opened``, which brings BOARD in front. None does nothing more
    than the pointing.
    """
    _ASKED.reveal = None
    _ASKED.missed = None
    _ASKED.open_at = None
    row = fleetsearch.queue_row(snap, hit)
    if row is not None:
        focus.to_obligation(row)
        if obligation_opened is not None:
            obligation_opened()
        return
    link = snap.channels.get(hit.item) if hit.kind is Kind.LINK and hit.item else None
    if link is not None:
        focus.to_link(link, hit.session)
        if hit.message is not None:
            _ASKED.open_at = (link.id, hit.message)
        if link_opened is not None:
            link_opened()
        return
    focus.to_node(snap, hit.session, scope=scope_for(hit, expanded))
    if hit.kind in (Kind.TASK, Kind.NOTE) and hit.item is not None:
        if hit.kind is Kind.NOTE:
            _ASKED.reveal = hit
        if task_opened is not None:
            task_opened(hit.session[0], hit.item)
    if hit.kind in (Kind.DECISION, Kind.COMMAND) and hit.item is not None:
        _ASKED.reveal = hit
        if history_opened is not None:
            history_opened()


# -- ids glossed in a pane --------------------------------------------------------

# A gloss's title, in characters, before it is cut: one line, whatever the pane's
# width. Characters and not pixels, so a pane drawn without a font can draw it.
GLOSS_CHARS = 96


@dataclass
class _Asked:
    """
    The gloss clicked since the rail last drew, if any (``ask``), the ended
    decision or command or the team note chosen and not yet revealed by the
    pane that shows it (``to_reveal``), the one such a pane drew without
    (``missed``), and the link and message of a thread chosen at one message
    and not yet scrolled to (``to_open_at``).
    """

    hit: Hit | None = None
    reveal: Hit | None = None
    missed: Hit | None = None
    open_at: tuple[str, str] | None = None


_ASKED = _Asked()


def ask(hit: Hit) -> None:
    """
    A gloss for ``hit`` was clicked: the rail's next ``draw`` chooses it.
    """
    _ASKED.hit = hit


def take_asked() -> Hit | None:
    """The hit clicked since the last call, which it clears."""
    hit, _ASKED.hit = _ASKED.hit, None
    return hit


def to_reveal(kind: Kind) -> str | None:
    """
    The id of the ended item of ``kind`` the operator chose and its history has
    not yet revealed, if any. Read without clearing: the history clears it with
    ``revealed`` once it has drawn it.
    """
    hit = _ASKED.reveal
    return hit.item if hit is not None and hit.kind is kind else None


def revealed() -> None:
    """The history has drawn the item ``to_reveal`` named: nothing waits now."""
    _ASKED.reveal = None


def unshown(kinds: tuple[Kind, ...], session_id: str | None) -> bool:
    """
    A pane has drawn ``session_id``'s items of ``kinds`` (None: no session's),
    and a reveal of one of those kinds still waits, so it was not among them:
    the reveal is over. When it was that session's own it is kept as
    ``missed``, for the pane to say; another session's is let go unsaid.
    Returns whether it was kept as missed now, so the pane can bring the line
    into view once.
    """
    hit = _ASKED.reveal
    if hit is None or hit.kind not in kinds:
        return False
    _ASKED.reveal = None
    if session_id is None or hit.session[0] != session_id:
        return False
    _ASKED.missed = hit
    return True


def missed(kinds: tuple[Kind, ...], session_id: str | None) -> str | None:
    """
    The id of the item of ``kinds`` that was chosen and that ``session_id``'s
    pane drew without (``unshown``), while the operator is still on that
    session; asked about another session, or none, it is let go. A later
    choice clears it.
    """
    hit = _ASKED.missed
    if hit is None or hit.kind not in kinds:
        return None
    if session_id is None or hit.session[0] != session_id:
        _ASKED.missed = None
        return None
    return hit.item


def to_open_at(link: str) -> str | None:
    """
    The id of the message ``link``'s thread was chosen at and has not yet been
    scrolled to, if any. Read without clearing, as ``to_reveal`` is: the thread
    clears it with ``opened_at`` once it has drawn it.
    """
    held = _ASKED.open_at
    return held[1] if held is not None and held[0] == link else None


def opened_at() -> None:
    """The thread has drawn the message ``to_open_at`` named: nothing waits now."""
    _ASKED.open_at = None


@dataclass
class _GlossCache:
    """
    ``idgloss.glossed`` per text, while ``Snapshot.seq`` holds. Bounded: a frame
    asks for the texts it draws, and a cache past the bound starts again.
    """

    seq: int = -1
    found: dict[str, tuple[Glossed, ...]] = field(default_factory=dict)
    ids: dict[tuple[str, ...], tuple[Glossed, ...]] = field(default_factory=dict)
    bound: int = 512

    def _fresh(self, snap: Snapshot) -> None:
        if snap.seq != self.seq or len(self.found) + len(self.ids) >= self.bound:
            self.seq = snap.seq
            self.found = {}
            self.ids = {}

    def glossed(self, snap: Snapshot, text: str) -> tuple[Glossed, ...]:
        self._fresh(snap)
        kept = self.found.get(text)
        if kept is None:
            kept = self.found[text] = idgloss.glossed(snap, text)
        return kept

    def resolved(self, snap: Snapshot, ids: tuple[str, ...]) -> tuple[Glossed, ...]:
        """Each of ``ids`` the store resolves, once, in the order given."""
        self._fresh(snap)
        kept = self.ids.get(ids)
        if kept is None:
            cards = frozenset(snap.fleet_roots())
            out: list[Glossed] = []
            for token in dict.fromkeys(ids):
                hit = idgloss.resolve(snap, token, cards)
                if hit is not None:
                    out.append(hit)
            kept = self.ids[ids] = tuple(out)
        return kept


_GLOSSES = _GlossCache()


def gloss_line(glossed: Glossed) -> str:
    """
    What a gloss says: the id, what it is, and its title in quotes, one line and
    cut at ``GLOSS_CHARS``. Store text, unescaped.
    """
    title = " ".join(glossed.hit.label.split())
    if len(title) > GLOSS_CHARS:
        title = title[: GLOSS_CHARS - 1].rstrip() + "…"
    return f'{glossed.text} · {glossed.what} "{title}"'


def glosses(snap: Snapshot, text: str) -> tuple[Glossed, ...]:
    """
    What ``draw_glosses`` would draw for ``text``, from the same cache: for a
    caller that must know before drawing whether anything will be drawn.
    """
    return _GLOSSES.glossed(snap, text)


def draw_glosses(snap: Snapshot, text: str, key: str) -> bool:
    """
    Under one author's ``text``: a link for each id in it the store resolves,
    which a click hands to the rail (``ask``). Draws nothing for a text naming
    none, and answers whether it drew anything. ``key`` tells this text's links
    from another's in the same window.
    """
    found = _GLOSSES.glossed(snap, text)
    _draw_links(found, key)
    return bool(found)


def draw_sources(snap: Snapshot, ids: tuple[str, ...], key: str) -> None:
    """
    Under a list of ids its author gave as such -- a decision's ``sources`` --
    a link for each the store resolves, as ``draw_glosses`` draws them. Each is
    looked up as written, without the prose filter (the module docstring); one
    that resolves to nothing, or to two records, is left as written.
    """
    _draw_links(_GLOSSES.resolved(snap, ids), key)


def _draw_links(found: tuple[Glossed, ...], key: str) -> None:
    for glossed in found:
        # ``link`` draws its label up to a ``##``, as ImGui ends a label there;
        # a title holding one is drawn with the two marks apart.
        shown = widgets.one_line(gloss_line(glossed))
        while "##" in shown:
            shown = shown.replace("##", "# #")
        if widgets.link(shown, ident=f"gloss:{key}:{glossed.text}"):
            ask(_hit_of(glossed))


def _hit_of(glossed: Glossed) -> Hit:
    """
    The hit a click on ``glossed`` chooses. A link is never glossed by its own
    id (``idgloss.resolve`` looks up no link), so a ``Kind.LINK`` gloss is one
    message of it, and its hit names that message to open the thread at.
    """
    if glossed.hit.kind is Kind.LINK:
        return replace(glossed.hit, message=glossed.text)
    return glossed.hit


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
    *,
    history_opened: Callable[[], None] | None = None,
    link_opened: Callable[[], None] | None = None,
    obligation_opened: Callable[[], None] | None = None,
) -> None:
    """
    The row, when it is open: the field, its status and close button, then
    every hit as a line to choose, then the notes. When closed it calls nothing
    on ``gui``. ``gui`` is the pane's ``imgui``, as ``handle_key`` takes it.
    ``task_opened``, ``history_opened``, ``link_opened`` and
    ``obligation_opened`` are ``choose``'s.

    First, open or not, a gloss clicked since the last draw is chosen
    (``ask``), as a hit chosen here is.
    """
    asked = take_asked()
    if asked is not None:
        choose(
            snap,
            focus,
            asked,
            expanded,
            task_opened,
            history_opened=history_opened,
            link_opened=link_opened,
            obligation_opened=obligation_opened,
        )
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
        choose(
            snap,
            focus,
            chosen,
            expanded,
            task_opened,
            history_opened=history_opened,
            link_opened=link_opened,
            obligation_opened=obligation_opened,
        )
    if escaped:
        find.escape(int(gui.get_frame_count()))
    elif clicked_close:
        find.close()
