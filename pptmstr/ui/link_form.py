"""
The link form: the operator's link of one lead to another, opened from a card's
"Link leads…" (``session_menu``) and submitted by its own button and nothing else.

It asks three things -- which other lead, under what name, with what charter --
and links nothing until it is submitted. **A refusal is shown in the form and the
form stays open**, with what was typed, whichever of the two places refuses it:
the store's rule, asked of the frame's snapshot before anything is emitted
(``Snapshot.link_refusal``), or the shell's, which ``Link`` hands back
(``app.link_leads``: a charter over the cap, logs that could not be listed). A
link the store refuses after the form has closed -- a frame that changed between
the ask and the apply -- is the shell's to say, and it does (``app._record_channels``).

**Pure above the line, Dear ImGui below it**, as ``session_menu`` is: ``press``
says what submitting does, ``draw`` is the thin half.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from imgui_bundle import imgui

from .. import drawable, fleetsearch
from ..channels.records import MAX_CHANNEL_CHARS, LinkRefusal
from ..model import Snapshot
from ..theme import P, hint_colour
from . import projects, session_menu, widgets

TITLE = "Link leads###link-leads"
NAME_HINT = (
    "lowercase letters, digits, '.', '_' and '-', starting with a letter or digit;"
    f" at most {MAX_CHANNEL_CHARS}"
)
NO_PEER_CHOSEN = "choose the lead to link to"
# A refusal is drawn under the fields and not in a tooltip, as a menu's is.
_WIDTH = widgets.DIALOG_WIDTH
_CHARTER_HEIGHT = 140.0
# Between a peer row's title and its project; measured with the project.
_PROJECT_GAP = "  "
# How much of a session id tells two leads apart that nothing else does: the
# length the inbox's "go to session" and DETAIL's thread name a session by.
SHORT_ID_CHARS = 8
_TOOLTIP_EMS = 35.0
# Handed the name, both members and the charter; answers why nothing was linked,
# or None when the link was emitted. ``app._link_pressed`` is the one there is.
Link = Callable[[str, frozenset[str], str], str | None]
# A ``link_refusal`` refuses any id it already holds. The form has minted none:
# the shell mints it with the emit, so this one is held by no channel.
_NO_ID_YET = ""


@dataclass
class PeerFilter:
    """
    The words typed over a peer list, which narrow the rows it draws and never
    who can be chosen (``shown``). Empty is the list unfiltered.
    """

    query: str = ""


@dataclass
class LinkForm:
    """
    What one lead's form holds: the chosen peer by session id, the name and the
    charter as typed, and the last refusal, which stays until the next submit.
    """

    session_id: str
    peer: str | None = None
    channel_name: str = ""
    charter: str = ""
    refused: str | None = None
    # What is typed in the peer list's filter (``shown``).
    filter: PeerFilter = field(default_factory=lambda: PeerFilter())


@dataclass
class LinkForms:
    """
    The one link form, on ``AppState``; nothing here enters the store. At most
    one is open, since it is a modal.
    """

    form: LinkForm | None = None
    # Asked for by a card and not yet opened: the popup is opened at root level
    # on the next ``draw``, outside the menu that asked.
    open_requested: bool = False
    is_open: bool = False
    # Frames the form has been drawn for. Escape is read from the second: the
    # Enter that chose the menu item is still down on the first.
    frames: int = 0
    # Whether the peer list was dropped down on the last frame. The Escape that
    # closes it is gone from it by the frame that reads it, and is not the form's.
    dropped: bool = False

    def open_for(self, session_id: str) -> None:
        """
        Ask for the form for ``session_id``. A form already open for it keeps
        what was typed; one for another lead is replaced.
        """
        if self.form is None or self.form.session_id != session_id:
            self.form = LinkForm(session_id)
        self.open_requested = True

    def close(self) -> None:
        self.form = None
        self.open_requested = False
        self.is_open = False
        self.frames = 0
        self.dropped = False

    @property
    def busy(self) -> bool:
        """Whether the form is up or asked for: what another modal must not open over."""
        return self.form is not None


def refusal(form: LinkForm, snap: Snapshot) -> str | None:
    """
    Why the store would refuse this link now, in words, or None. Asked before
    anything is emitted, so a refusal costs the operator nothing they typed.

    A name it refuses is said with the rule, which is the part the operator
    can act on.
    """
    if form.peer is None:
        return NO_PEER_CHOSEN
    refused = snap.link_refusal(
        _NO_ID_YET, form.channel_name, frozenset({form.session_id, form.peer})
    )
    return None if refused is None else said(refused)


def said(refused: LinkRefusal) -> str:
    """A store's refusal in the words the form and New Task say it in."""
    if refused is LinkRefusal.BAD_NAME:
        return f"{refused.value}: {NAME_HINT}"
    return str(refused.value)


def shell_refusal(charter: str, charter_cap: int, unlisted: str | None) -> str | None:
    """
    Why the shell links nothing, whatever the store would say, or None: the two
    refusals only it knows of (``app.link_leads``). ``unlisted`` is why the
    channel logs could not be listed at startup (``AppState.channels_unlisted``).
    One wording for the form's link and New Task's, asked before a launch.
    """
    if len(charter) > charter_cap:
        return (
            f"the charter is {len(charter)} characters, over the"
            f" {charter_cap} a link's charter may be"
        )
    if unlisted is not None:
        return (
            "the channel logs could not be listed at startup"
            f" ({unlisted}), so a live link under the name may be unseen"
        )
    return None


@dataclass(frozen=True, slots=True)
class LaunchLink:
    """
    One row of New Task's links, as typed: the running lead chosen, or None
    before one is, the channel name and the charter. A value, so a draft
    holding rows compares and comes back whole (``launcher.Draft``).
    """

    peer: str | None = None
    name: str = ""
    charter: str = ""


NAME_TWICE = "another link of this launch has that name"
NOT_READ_YET = "the running sessions have not been read yet"


def launch_refusal(
    rows: Sequence[LaunchLink],
    snap: Snapshot | None,
    own: str | None,
    *,
    charter_cap: int,
    unlisted: str | None,
) -> str | None:
    """
    Why New Task's launch is held by its links, naming the first row that
    cannot be made, or None. Nothing at all for no rows: a launch with none is
    the launch there was before links.

    Everything that does not need the new session to exist, asked of the
    frame's snapshot as the form asks it (planning/2026-11-20-a-session-can-
    start-linked.md, R3): a peer chosen, the store's rules
    (``Snapshot.link_refusal_before``), the name not used by an earlier row,
    and the shell's own (``shell_refusal``). ``own`` is the picked session's id
    on a resume, None for a new session. Two rows may name the same peer, as two
    Link leads may (the record's O2).
    """
    if not rows:
        return None
    if snap is None:
        return NOT_READ_YET
    for at, row in enumerate(rows):
        reason = _row_refusal(row, snap, own, charter_cap, unlisted)
        if reason is None and any(row.name == earlier.name for earlier in rows[:at]):
            reason = NAME_TWICE
        if reason is not None:
            named = f" (#{row.name})" if row.name else ""
            return f"link {at + 1}{named}: {reason}"
    return None


def _row_refusal(
    row: LaunchLink, snap: Snapshot, own: str | None, charter_cap: int, unlisted: str | None
) -> str | None:
    if row.peer is None:
        return NO_PEER_CHOSEN
    refused = snap.link_refusal_before(row.name, row.peer, own)
    if refused is not None:
        return said(refused)
    return shell_refusal(row.charter, charter_cap, unlisted)


FILTER_HINT = "filter by title or project"


def shown(
    snap: Snapshot, candidates: Sequence[session_menu.LinkCandidate], query: str
) -> tuple[tuple[session_menu.LinkCandidate, ...], int]:
    """
    The candidates a peer list draws under ``query``, in their order, and how
    many it hides (the fleet search record's R7).

    The matcher is fleet search's (``fleetsearch.matches``: every word,
    case-folded, in one of the texts), over what the row draws -- the lead's
    whole label (``session_menu.peer_label``) and its project
    (``projects.project_key``) -- so a row is never found by words it does not
    show. It filters and does nothing else: who is a candidate, and why one
    cannot be chosen, are ``session_menu.link_candidates``'s, and a greyed row
    that matches keeps its reason. **An empty query hides nothing.**
    """
    kept = tuple(
        c
        for c in candidates
        if fleetsearch.matches(
            query, session_menu.peer_label(snap, c.rec.node_id[0]), projects.project_key(c.rec.cwd)
        )
    )
    return kept, len(candidates) - len(kept)


def hidden_row(count: int) -> str:
    """The greyed row that accounts for the leads the filter hides."""
    return f"{count} lead(s) hidden by the filter"


@dataclass(frozen=True)
class PeerRow:
    """
    One row of the peer list: the card's title clipped to the row, the project
    beside it, and the whole label for the row's tooltip, with the whole
    project and the session's short id. ``twin`` is a row whose title and
    project another lead has too: it draws the short id after the project,
    since nothing else on it tells the two apart.
    """

    title: str
    project: str
    full: str
    whole_project: str = ""
    short_id: str = ""
    twin: bool = False


def peer_row(
    snap: Snapshot,
    session_id: str,
    width_px: float,
    measure: Callable[[str], float],
    *,
    twin: bool = False,
) -> PeerRow:
    """
    The row that names ``session_id`` in a list ``width_px`` wide.

    A root's title is its whole initial prompt, so the row clips it as the
    rail's card does (``widgets.ellipsis``) and the tooltip carries the rest.
    The project is what tells two leads with one prompt apart; it is given up
    to half the row and the title has what is left. A ``twin`` (``twins``)
    keeps room for its short id first, as it is the one thing on the row that
    differs. ``peer_label`` itself is left whole: the card's channel line and
    the thread header draw it too.
    """
    full = session_menu.peer_label(snap, session_id)
    rec = snap.get((session_id, None))
    whole = "" if rec is None else projects.project_key(rec.cwd)
    short_id = session_id[:SHORT_ID_CHARS]
    width_px -= measure(_PROJECT_GAP + short_id) if twin else 0.0
    project = widgets.ellipsis_by(whole, width_px / 2.0, measure)
    room = width_px - (measure(_PROJECT_GAP + project) if project else 0.0)
    return PeerRow(widgets.ellipsis_by(full, room, measure), project, full, whole, short_id, twin)


def twins(snap: Snapshot) -> frozenset[str]:
    """
    The leads whose row would read the same as another lead's: the same
    ``peer_label`` and the same project. Over every lead the store holds, the
    one being linked included, since its name heads the form.
    """
    seen: dict[tuple[str, str], list[str]] = {}
    for node, rec in snap.nodes.items():
        if node[1] is None:
            key = (session_menu.peer_label(snap, node[0]), projects.project_key(rec.cwd))
            seen.setdefault(key, []).append(node[0])
    return frozenset(sid for sids in seen.values() if len(sids) > 1 for sid in sids)


def press(form: LinkForm, snap: Snapshot, link: Link) -> bool:
    """
    Submit the form: whether a link was emitted. ``link`` is called at most
    once, and only when ``refusal`` has nothing to say; a refusal from either
    is kept on the form.
    """
    reason = refusal(form, snap)
    if reason is None and form.peer is not None:
        reason = link(form.channel_name, frozenset({form.session_id, form.peer}), form.charter)
        if reason is None:
            form.refused = None
            return True
    form.refused = reason
    return False


# ---------------------------------------------------------------------------
# Dear ImGui
# ---------------------------------------------------------------------------


def draw(
    state: LinkForms,
    snap: Snapshot | None,
    *,
    link: Link,
    charter_cap: int,
    wrap: bool,
) -> None:
    """
    Draw the form if it has been asked for. Root level, as the resume form is.

    ``charter_cap`` is the longest charter the shell takes, said beside the
    box. Every other lead the store holds is listed, and one that cannot be
    chosen is greyed with why (``session_menu.link_candidates``); a choice of
    one that ended after it was chosen is refused on submit with the store's
    reason.
    """
    form = state.form
    if form is None or snap is None:
        if form is None:
            state.close()
        return
    if state.open_requested:
        state.open_requested = False
        state.is_open = True
        state.frames = 0
        imgui.open_popup(TITLE)
    if not state.is_open:
        return
    with widgets.dialog_style():
        _modal(state, form, snap, link=link, charter_cap=charter_cap, wrap=wrap)


def _modal(
    state: LinkForms,
    form: LinkForm,
    snap: Snapshot,
    *,
    link: Link,
    charter_cap: int,
    wrap: bool,
) -> None:
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(_WIDTH, 0.0), imgui.ImVec2(_WIDTH, viewport.work_size.y)
    )
    opened, _ = imgui.begin_popup_modal(TITLE, None, imgui.WindowFlags_.always_auto_resize)
    if not opened:
        # Closed from outside; what was typed goes with it, as the resume form's does.
        state.close()
        return
    listening = state.frames > 0
    state.frames += 1
    linked = cancelled = False
    imgui.push_id(form.session_id)
    # Everything from here to ``end_popup`` is inside, so whatever a field or
    # ``link`` raises leaves the id and the popup closed out.
    try:
        cancelled, linked = _fields(state, form, snap, link, charter_cap, wrap, listening)
    finally:
        imgui.pop_id()
        if cancelled or linked:
            state.close()
            imgui.close_current_popup()
        imgui.end_popup()


def _fields(
    state: LinkForms,
    form: LinkForm,
    snap: Snapshot,
    link: Link,
    charter_cap: int,
    wrap: bool,
    listening: bool,
) -> tuple[bool, bool]:
    """The form's body, inside the open modal: whether it was cancelled, and linked."""
    own = session_menu.peer_label(snap, form.session_id)
    imgui.push_text_wrap_pos(0.0)
    try:
        imgui.text_disabled("link")
        imgui.same_line()
        imgui.text_colored(P.text_strong.vec4, own)
    finally:
        imgui.pop_text_wrap_pos()

    dropped, form.peer = peer_choice(form.peer, form.session_id, snap, sifted=form.filter)
    was_dropped, state.dropped = state.dropped, dropped

    imgui.set_next_item_width(widgets.DIALOG_FIELD_WIDTH)
    _, form.channel_name = imgui.input_text("channel name", form.channel_name)
    imgui.push_text_wrap_pos(0.0)
    try:
        imgui.text_disabled(NAME_HINT)
    finally:
        imgui.pop_text_wrap_pos()

    imgui.text_disabled("charter")
    _, form.charter = widgets.multiline_input(
        "##charter", form.charter, imgui.ImVec2(-1.0, _CHARTER_HEIGHT), wrap=wrap
    )
    over = len(form.charter) > charter_cap
    imgui.text_colored(
        (P.warn if over else P.text_dim).vec4, f"{len(form.charter)} of {charter_cap} characters"
    )

    if form.refused is not None:
        imgui.push_text_wrap_pos(0.0)
        try:
            imgui.text_colored(P.warn.vec4, drawable.text(form.refused))
        finally:
            imgui.pop_text_wrap_pos()

    submitted = bool(imgui.button("link", imgui.ImVec2(110.0, 0.0)))
    imgui.same_line()
    cancelled = bool(imgui.button("cancel", imgui.ImVec2(90.0, 0.0)))
    # Escape in a text box, or with the peer list down (or put up by it on the
    # frame before), is that control's and not a cancel of the form.
    if listening and not dropped and not was_dropped and not imgui.is_any_item_active():
        # Not repeated: a held Escape that closed the list must not go on to
        # discard the form once the list's frames have passed.
        cancelled = cancelled or bool(imgui.is_key_pressed(imgui.Key.escape, False))
    linked = submitted and not cancelled and press(form, snap, link)
    return cancelled, linked


def peer_choice(
    chosen: str | None,
    own: str | None,
    snap: Snapshot,
    combo_id: str = "##peer",
    *,
    sifted: PeerFilter | None = None,
) -> tuple[bool, str | None]:
    """
    The peer list, drawn for the link form and for each of New Task's link
    rows: whether it is dropped down, and the peer chosen after this frame.
    ``own`` is the session being linked, which the list does not offer, or
    None for one New Task has not started yet. ``combo_id`` tells two lists in
    one window apart. ``sifted``, when given, puts a filter box at the top of
    the list and draws only the rows ``shown`` keeps, with a row saying how many
    it hides; the chosen peer stays chosen whether or not it is shown.

    A label is the card's title, which may hold "##": drawn as text beside an
    id-only item, and in a preview the combo does not parse, so it is never cut
    there. A row is ``peer_row``:
    the title clipped to the list, the project beside it, the whole label on hover.

    **Every other lead is a row** (``session_menu.link_candidates``): one that
    cannot be chosen is drawn greyed and does not select, with its reason on
    the row's tooltip and under its title, so nobody is left out unexplained.
    Agents inside other sessions are one greyed row with their count.
    """
    # The list is as wide as the combo, inside its own window's padding.
    row_width = imgui.get_content_region_avail().x - 2.0 * imgui.get_style().window_padding.x
    # No session has the empty id, so for a session not started yet every
    # other lead is listed and none is taken for it.
    me = "" if own is None else own
    imgui.set_next_item_width(-1.0)
    dropped = bool(
        imgui.begin_combo(combo_id, "", imgui.internal.ComboFlagsPrivate_.custom_preview.value)
    )
    # Read while the combo is still the last item: a row, or the preview's
    # own text, would answer for itself. Down, the list is what is pointed at.
    hovered = not dropped and imgui.is_item_hovered()
    alike = twins(snap)
    if dropped:
        # The list is a popup window of its own: whatever a row raises, it is
        # ended here, so the modal's ``end_popup`` ends the modal.
        try:
            candidates = session_menu.link_candidates(snap, me)
            hidden = 0
            if sifted is not None:
                if imgui.is_window_appearing():
                    imgui.set_keyboard_focus_here()
                imgui.set_next_item_width(-1.0)
                # Both callers draw this list from a modal: the link form and New Task.
                with hint_colour(imgui, dialog=True):
                    _, sifted.query = imgui.input_text_with_hint(
                        "##filter", FILTER_HINT, sifted.query
                    )
                candidates, hidden = shown(snap, candidates, sifted.query)
            for candidate in candidates:
                if _peer_option(chosen, snap, candidate, row_width, alike):
                    chosen = candidate.rec.node_id[0]
            if hidden:
                imgui.text_disabled(hidden_row(hidden))
            agents = session_menu.unlinkable_agents(snap, me)
            if agents:
                imgui.text_disabled(agents_row(agents))
        finally:
            imgui.end_combo()
    if imgui.internal.begin_combo_preview():
        try:
            _peer_preview(chosen, snap, hovered, alike)
        finally:
            imgui.internal.end_combo_preview()
    return dropped, chosen


def _peer_preview(chosen: str | None, snap: Snapshot, hovered: bool, alike: frozenset[str]) -> None:
    """
    The chosen peer in the closed combo, short as its row is, with the whole
    label on hover. Its room is the preview rect, which stops at the arrow
    button, less the frame padding the text is drawn inside.

    Each piece is placed after the last one's rect: inside a combo preview
    ``same_line`` puts the cursor back at the preview's left edge, so the
    project would be drawn over the title.
    """
    if chosen is None:
        imgui.text_unformatted(NO_PEER_CHOSEN)
        return
    rect = imgui.get_current_context().combo_preview_data.preview_rect
    width = rect.get_width() - 2.0 * imgui.get_style().frame_padding.x
    row = peer_row(snap, chosen, width, _measure, twin=chosen in alike)
    imgui.text_unformatted(row.title)
    for after in _after_title(row):
        imgui.set_cursor_screen_pos(
            imgui.ImVec2(imgui.get_item_rect_max().x, imgui.get_item_rect_min().y)
        )
        imgui.text_colored(P.text_dim.vec4, after)
    if hovered:
        _peer_tooltip(row)


def _after_title(row: PeerRow) -> tuple[str, ...]:
    """What a row draws dim after its title, each with its gap."""
    project = (_PROJECT_GAP + row.project,) if row.project else ()
    return project + ((_PROJECT_GAP + row.short_id,) if row.twin else ())


def agents_row(count: int) -> str:
    """The greyed row that accounts for the agents the list does not offer."""
    return f"{count} agent(s) of other sessions: a link joins two leads, not their agents"


def candidate_note(candidate: session_menu.LinkCandidate) -> str | None:
    """
    What a row says under its title: why it cannot be chosen, or the live links
    it already shares with this lead, or nothing.
    """
    if candidate.refused is not None:
        return candidate.refused
    if candidate.linked_as:
        return "linked as " + ", ".join(f"#{name}" for name in candidate.linked_as)
    return None


def _peer_option(
    chosen_peer: str | None,
    snap: Snapshot,
    candidate: session_menu.LinkCandidate,
    row_width: float,
    alike: frozenset[str],
) -> bool:
    """One row of the peer list, and whether it was chosen on this frame."""
    sid = candidate.rec.node_id[0]
    row = peer_row(snap, sid, row_width, _measure, twin=sid in alike)
    note = candidate_note(candidate)
    chosen = candidate.refused is None
    at = imgui.get_cursor_pos()
    flags = 0 if chosen else imgui.SelectableFlags_.disabled.value
    lines = 2 if note else 1
    size = imgui.ImVec2(0.0, imgui.get_text_line_height_with_spacing() * lines)
    clicked, _ = imgui.selectable(f"##peer-{sid}", chosen_peer == sid, flags, size)
    hovered = imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled.value)
    imgui.set_cursor_pos(at)
    # Unformatted, as a title may hold "%" or "##"; greyed by the text colour.
    if not chosen:
        imgui.push_style_color(imgui.Col_.text, P.text_dim.vec4)
    try:
        imgui.text_unformatted(row.title)
    finally:
        if not chosen:
            imgui.pop_style_color()
    for after in _after_title(row):
        imgui.same_line(0.0, 0.0)
        imgui.text_colored(P.text_dim.vec4, after)
    if note:
        imgui.text_colored(P.text_dim.vec4, drawable.text(note))
    if hovered:
        _peer_tooltip(row, None if chosen else candidate.refused)
    return bool(clicked and chosen)


def tooltip_session(short_id: str) -> str:
    """The tooltip's line naming a peer's session, by the start of its id."""
    return f"session {short_id}"


def _measure(text: str) -> float:
    return float(imgui.calc_text_size(text).x)


def _peer_tooltip(row: PeerRow, refused: str | None = None) -> None:
    """
    The whole label of a peer row, wrapped, its whole project and its session
    under it, and why it cannot be chosen.
    """
    if not imgui.begin_tooltip():
        return
    imgui.push_text_wrap_pos(imgui.get_font_size() * _TOOLTIP_EMS)
    try:
        imgui.text_unformatted(row.full)
        if row.whole_project:
            imgui.text_colored(P.text_dim.vec4, row.whole_project)
        if row.short_id:
            imgui.text_colored(P.text_dim.vec4, tooltip_session(row.short_id))
        if refused is not None:
            imgui.text_colored(P.text_dim.vec4, refused)
    finally:
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()
