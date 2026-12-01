"""
The charter form: the operator's edit of a live link's charter, opened from a
card's "Edit charter of #name…" (``session_menu``) and submitted by its own
button and nothing else (planning/2026-11-20-the-coordinator-retrospective-against-the-tree.md
F4: "Edit." instead of relinking).

It opens on the charter in force and changes nothing until it is submitted. **A
refusal is shown in the form and the form stays open**, with what was typed: the
link closed, a charter over the length a link's charter may be -- the limit and
wording linking has (``link_form.shell_refusal``) -- or a text that is the
charter in force already. An edit the store refuses after the form has closed
(the link closed between the press and the apply) changes nothing, and nobody is
told of it.

The edit is emitted with no node (``intents.LinkCharterEdited``): only the
operator edits a charter, and the store refuses one that names a node.

**Pure above the line, Dear ImGui below it**, as ``link_form`` and
``pause_form`` are: ``press`` says what submitting does, ``draw`` is the thin
half.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from .. import drawable
from ..channels.records import ChannelId
from ..intents import LinkCharterEdited
from ..model import Snapshot
from ..theme import P
from . import link_form, widgets

TITLE = "Edit charter###edit-charter"
NO_LINK = "the link is no longer live"
UNCHANGED = "this is the charter in force already: change it, or cancel"
# Said under the box when the charter in force cannot be put in it unchanged.
UNSHOWN = (
    "the charter in force holds characters this box cannot show unchanged, so it "
    "starts empty: what is saved replaces the whole charter"
)
_WIDTH = widgets.DIALOG_WIDTH
_CHARTER_HEIGHT = 140.0
# Handed the edit; emits it. ``app`` hands the bridge's emit.
Emit = Callable[[LinkCharterEdited], None]


@dataclass
class CharterForm:
    """
    What the form holds for one link: the charter as typed, whether the charter
    in force could not be put in the box, and the last refusal, which stays
    until the next submit.
    """

    channel_id: ChannelId
    charter: str = ""
    unshown: bool = False
    refused: str | None = None


@dataclass
class CharterForms:
    """
    The one charter form, on ``AppState``; nothing here enters the store. At
    most one is open, since it is a modal.
    """

    form: CharterForm | None = None
    # Asked for by a card and not yet opened: the popup is opened at root level
    # on the next ``draw``, outside the menu that asked.
    open_requested: bool = False
    is_open: bool = False
    # Frames the form has been drawn for. Escape is read from the second: the
    # Enter that chose the menu item is still down on the first.
    frames: int = 0

    def open_for(self, channel_id: ChannelId, snap: Snapshot | None) -> None:
        """
        Ask for the form for ``channel_id``. A form already open for it keeps
        what was typed. A new one starts from the charter in force, so the
        operator changes what changed and not the rest -- except a charter that
        cannot be drawn as it is held, which starts empty and says so: drawn, it
        would be put back changed (STYLE.md, text stored as it arrived).
        """
        if self.form is None or self.form.channel_id != channel_id:
            self.form = CharterForm(channel_id)
            link = None if snap is None else snap.channels.get(channel_id)
            if link is not None:
                if widgets.author_text(link.charter) == link.charter:
                    self.form.charter = link.charter
                else:
                    self.form.unshown = True
        self.open_requested = True

    def close(self) -> None:
        self.form = None
        self.open_requested = False
        self.is_open = False
        self.frames = 0

    @property
    def busy(self) -> bool:
        """Whether the form is up or asked for: what another modal must not open over."""
        return self.form is not None


def submitted(
    form: CharterForm, snap: Snapshot, now: float, charter_cap: int
) -> LinkCharterEdited | str:
    """
    The edit submitting ``form`` emits at wall-clock ``now``, or why it emits
    none.

    The length refusal is linking's (``link_form.shell_refusal``), asked with no
    unlisted reason: that one guards a new name against a live link startup
    could not see, and a run whose logs could not be listed restores no link and
    makes none, so there is no live link here to edit.
    """
    link = snap.channels.get(form.channel_id)
    if link is None or not link.live:
        return NO_LINK
    refused = link_form.shell_refusal(form.charter, charter_cap, None)
    if refused is not None:
        return refused
    if form.charter == link.charter:
        return UNCHANGED
    return LinkCharterEdited(channel_id=form.channel_id, charter=form.charter, at=now)


def press(form: CharterForm, snap: Snapshot, now: float, charter_cap: int, emit: Emit) -> bool:
    """
    Submit the form: whether an edit was emitted. ``emit`` is called at most
    once, and only when ``submitted`` has nothing to refuse; a refusal is kept
    on the form.
    """
    made = submitted(form, snap, now, charter_cap)
    if isinstance(made, str):
        form.refused = made
        return False
    emit(made)
    form.refused = None
    return True


# ---------------------------------------------------------------------------
# Dear ImGui
# ---------------------------------------------------------------------------


def draw(
    state: CharterForms,
    snap: Snapshot | None,
    *,
    emit: Emit,
    now: Callable[[], float],
    charter_cap: int,
    wrap: bool,
) -> None:
    """
    Draw the form if it has been asked for. Root level, as the link form is.
    ``now`` reads the wall clock at the press, which is the edit's time.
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
        _modal(state, form, snap, emit=emit, now=now, charter_cap=charter_cap, wrap=wrap)


def _modal(
    state: CharterForms,
    form: CharterForm,
    snap: Snapshot,
    *,
    emit: Emit,
    now: Callable[[], float],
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
        state.close()
        return
    listening = state.frames > 0
    state.frames += 1
    saved = cancelled = False
    imgui.push_id(form.channel_id)
    try:
        cancelled, saved = _fields(form, snap, emit, now, charter_cap, wrap, listening)
    finally:
        imgui.pop_id()
        if cancelled or saved:
            state.close()
            imgui.close_current_popup()
        imgui.end_popup()


def _fields(
    form: CharterForm,
    snap: Snapshot,
    emit: Emit,
    now: Callable[[], float],
    charter_cap: int,
    wrap: bool,
    listening: bool,
) -> tuple[bool, bool]:
    """The form's body, inside the open modal: whether it was cancelled, and saved."""
    link = snap.channels.get(form.channel_id)
    name = "" if link is None else drawable.text(link.name)
    imgui.text_disabled("charter of")
    imgui.same_line()
    imgui.text_colored(P.text_strong.vec4, f"#{name}")

    _, form.charter = widgets.multiline_input(
        "##charter", form.charter, imgui.ImVec2(-1.0, _CHARTER_HEIGHT), wrap=wrap
    )
    over = len(form.charter) > charter_cap
    imgui.text_colored(
        (P.warn if over else P.text_dim).vec4, f"{len(form.charter)} of {charter_cap} characters"
    )
    imgui.push_text_wrap_pos(0.0)
    try:
        if form.unshown:
            imgui.text_colored(P.warn.vec4, UNSHOWN)
        imgui.text_disabled(
            "Each member lead running now is sent the new charter as your words. "
            "One not running reads it in read_links."
        )
        if form.refused is not None:
            imgui.text_colored(P.warn.vec4, drawable.text(form.refused))
    finally:
        imgui.pop_text_wrap_pos()

    pressed = bool(imgui.button("save", imgui.ImVec2(110.0, 0.0)))
    imgui.same_line()
    cancelled = bool(imgui.button("cancel", imgui.ImVec2(90.0, 0.0)))
    if listening and not imgui.is_any_item_active():
        cancelled = cancelled or bool(imgui.is_key_pressed(imgui.Key.escape, False))
    saved = pressed and not cancelled and press(form, snap, now(), charter_cap, emit)
    return cancelled, saved
