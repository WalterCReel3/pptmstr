"""
The pause form: the operator's pause of a link, or renewal of the pause in force,
opened from a card's "Pause #name…" or "Renew pause on #name…" (``session_menu``)
and submitted by its own button and nothing else
(planning/2026-11-20-a-lead-reads-what-is-pending.md, R6 and R11).

It asks which member waits, who owns the pause -- the other member or the
operator -- the trigger, the check-in and what is left behind, and pauses nothing
until it is submitted. **A refusal is shown in the form and the form stays open**,
with what was typed: the same refusals ``pause_link`` gives a lead, asked of the
frame's snapshot before anything is emitted. A pause the store refuses after the
form has closed -- the link closed between the press and the apply -- is not set,
and the card says so by offering "Pause" again.

The operator's pause is emitted with no node (``intents.LinkPaused``), which is
what makes the store record the operator as its setter.

**Pure above the line, Dear ImGui below it**, as ``link_form`` is: ``press`` says
what submitting does, ``draw`` is the thin half.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from .. import checkin, drawable
from ..channels.records import THE_OPERATOR, ChannelId
from ..checkin import CheckInRefusal, check_in_typed
from ..intents import MAX_PAUSE_TEXT_CHARS, LinkPaused
from ..model import Snapshot
from ..theme import P
from . import session_menu, widgets

TITLE = "Pause link###pause-link"
NO_LINK = "the link is no longer live"
NO_PAUSED = "choose the side of the link that waits"
NO_TRIGGER = "the trigger is required: what has to happen for the pause to end"
CHECK_IN_HINT = (
    "an ISO 8601 date or date and time, such as 2026-12-01 or 2026-12-01T09:00, in this "
    "machine's time zone unless it names one; a date alone is the start of that day"
)
# Whose word ends the pause: the member that does not wait, or the operator.
OTHER_MEMBER = "the other member"
OPERATOR = "the operator"
_WIDTH = widgets.DIALOG_WIDTH
_TEXT_HEIGHT = 90.0
# Handed the pause; emits it. ``app._pause_pressed`` is the one there is.
Emit = Callable[[LinkPaused], None]


def check_in_instant(text: str, now: float) -> float | str:
    """
    ``text`` as the wall-clock instant a check-in is, or the sentence refusing
    it to the operator. The reading is ``checkin.check_in_instant``, a lead's
    ``pause_link`` too.
    """
    read = checkin.check_in_instant(text, now)
    if read is CheckInRefusal.MISSING:
        return "the check-in is required: when somebody looks again"
    if read is CheckInRefusal.NOT_ISO:
        return f"the check-in is not an ISO 8601 date or date and time: {CHECK_IN_HINT}"
    if read is CheckInRefusal.NOT_AHEAD:
        return "the check-in is not in the future"
    return read


def _as_held(text: str) -> str:
    """``text`` when an input box can hold it unchanged, and empty otherwise."""
    return text if widgets.author_text(text) == text else ""


@dataclass
class PauseForm:
    """
    What the form holds for one link: the member chosen to wait, by session id;
    whether the operator owns it (else the other member does); the texts as
    typed; and the last refusal, which stays until the next submit.
    """

    channel_id: ChannelId
    paused: str | None = None
    operator_owns: bool = False
    trigger: str = ""
    check_in: str = ""
    left_behind: str = ""
    refused: str | None = None


@dataclass
class PauseForms:
    """
    The one pause form, on ``AppState``; nothing here enters the store. At most
    one is open, since it is a modal.
    """

    form: PauseForm | None = None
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
        what was typed. A renewal starts from the pause in force, so the
        operator changes what changed and not the rest -- except a text that
        cannot be drawn as it is held, which starts empty: drawn, it would
        be put back changed (STYLE.md, text stored as it arrived).
        """
        if self.form is None or self.form.channel_id != channel_id:
            self.form = PauseForm(channel_id)
            held = None if snap is None else snap.pause_on(channel_id)
            if held is not None:
                self.form.paused = held.paused
                self.form.operator_owns = held.owner is THE_OPERATOR
                self.form.trigger = _as_held(held.trigger)
                self.form.check_in = check_in_typed(held.check_in)
                self.form.left_behind = _as_held(held.left_behind)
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


def submitted(form: PauseForm, snap: Snapshot, now: float) -> LinkPaused | str:
    """
    The pause submitting ``form`` emits at wall-clock ``now``, or why it emits
    none. The store's rule (``Pause.fits``) is the one the choices here cannot
    break: the paused side is a member and the owner the other one or the
    operator.
    """
    link = snap.channels.get(form.channel_id)
    if link is None or not link.live:
        return NO_LINK
    if form.paused is None or form.paused not in link.members:
        return NO_PAUSED
    if not form.trigger.strip():
        return NO_TRIGGER
    for what, text in (("the trigger", form.trigger), ("what is left behind", form.left_behind)):
        if len(text) > MAX_PAUSE_TEXT_CHARS:
            return f"{what} is {len(text)} characters and the limit is {MAX_PAUSE_TEXT_CHARS}"
    check_in = check_in_instant(form.check_in, now)
    if isinstance(check_in, str):
        return check_in
    others = sorted(link.members - {form.paused})
    if not form.operator_owns and len(others) != 1:
        return NO_PAUSED
    return LinkPaused(
        channel_id=form.channel_id,
        paused=form.paused,
        trigger=form.trigger,
        owner=THE_OPERATOR if form.operator_owns else others[0],
        check_in=check_in,
        left_behind=form.left_behind,
        at=now,
    )


def press(form: PauseForm, snap: Snapshot, now: float, emit: Emit) -> bool:
    """
    Submit the form: whether a pause was emitted. ``emit`` is called at most
    once, and only when ``submitted`` has nothing to refuse; a refusal is kept
    on the form.
    """
    made = submitted(form, snap, now)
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
    state: PauseForms,
    snap: Snapshot | None,
    *,
    emit: Emit,
    now: Callable[[], float],
    wrap: bool,
) -> None:
    """
    Draw the form if it has been asked for. Root level, as the link form is.
    ``now`` reads the wall clock at the press, which is the pause's ``set_at``.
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
        _modal(state, form, snap, emit=emit, now=now, wrap=wrap)


def _modal(
    state: PauseForms,
    form: PauseForm,
    snap: Snapshot,
    *,
    emit: Emit,
    now: Callable[[], float],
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
    paused = cancelled = False
    imgui.push_id(form.channel_id)
    try:
        cancelled, paused = _fields(form, snap, emit, now, wrap, listening)
    finally:
        imgui.pop_id()
        if cancelled or paused:
            state.close()
            imgui.close_current_popup()
        imgui.end_popup()


def _fields(
    form: PauseForm,
    snap: Snapshot,
    emit: Emit,
    now: Callable[[], float],
    wrap: bool,
    listening: bool,
) -> tuple[bool, bool]:
    """The form's body, inside the open modal: whether it was cancelled, and paused."""
    link = snap.channels.get(form.channel_id)
    name = "" if link is None else drawable.text(link.name)
    imgui.text_disabled("pause")
    imgui.same_line()
    imgui.text_colored(P.text_strong.vec4, f"#{name}")

    imgui.text_disabled("who waits")
    for member in sorted(link.members) if link is not None else ():
        if imgui.radio_button(session_menu.peer_label(snap, member), form.paused == member):
            form.paused = member
    imgui.text_disabled("whose word ends it")
    if imgui.radio_button(OTHER_MEMBER, not form.operator_owns):
        form.operator_owns = False
    imgui.same_line()
    if imgui.radio_button(OPERATOR, form.operator_owns):
        form.operator_owns = True

    imgui.text_disabled("trigger")
    _, form.trigger = widgets.multiline_input(
        "##trigger", form.trigger, imgui.ImVec2(-1.0, _TEXT_HEIGHT), wrap=wrap
    )
    imgui.set_next_item_width(widgets.DIALOG_FIELD_WIDTH)
    _, form.check_in = imgui.input_text("check-in", form.check_in)
    imgui.push_text_wrap_pos(0.0)
    try:
        imgui.text_disabled(CHECK_IN_HINT)
    finally:
        imgui.pop_text_wrap_pos()
    imgui.text_disabled("left behind")
    _, form.left_behind = widgets.multiline_input(
        "##left-behind", form.left_behind, imgui.ImVec2(-1.0, _TEXT_HEIGHT), wrap=wrap
    )

    if form.refused is not None:
        imgui.push_text_wrap_pos(0.0)
        try:
            imgui.text_colored(P.warn.vec4, drawable.text(form.refused))
        finally:
            imgui.pop_text_wrap_pos()

    pressed = bool(imgui.button("pause", imgui.ImVec2(110.0, 0.0)))
    imgui.same_line()
    cancelled = bool(imgui.button("cancel", imgui.ImVec2(90.0, 0.0)))
    if listening and not imgui.is_any_item_active():
        cancelled = cancelled or bool(imgui.is_key_pressed(imgui.Key.escape, False))
    paused = pressed and not cancelled and press(form, snap, now(), emit)
    return cancelled, paused
