"""
The operator's pause form (``ui/pause_form``): what a submit emits, what it
refuses and keeps open, how a renewal starts, and the card's lever that opens it.
"""

from __future__ import annotations

import datetime
import time
import types
from typing import Any

import pytest
from imgui_bundle import imgui

from pptmstr import app
from pptmstr.channels.records import THE_OPERATOR
from pptmstr.intents import (
    MAX_PAUSE_TEXT_CHARS,
    AgentSpawned,
    ChannelClosed,
    ChannelLinked,
    LinkPaused,
)
from pptmstr.model import Snapshot
from pptmstr.store import _apply
from pptmstr.ui import pause_form
from pptmstr.ui.session_menu import Action

S, Z = "s", "z"
NOW = 1_800_000_000.0
LATER = "2099-01-02T03:04"


def _linked() -> Snapshot:
    snap = Snapshot.empty()
    for sid in (S, Z):
        snap, _ = _apply(snap, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), 1.0)
    return snap


def _form(**fields: Any) -> pause_form.PauseForm:
    given: dict[str, Any] = {
        "paused": Z,
        "trigger": "the provider's PR merges",
        "check_in": LATER,
        "left_behind": "lab/x",
    }
    given.update(fields)
    return pause_form.PauseForm("k1", **given)


def test_a_submit_emits_the_operators_pause_and_the_store_records_the_operator() -> None:
    snap = _linked()
    emitted: list[LinkPaused] = []
    form = _form()

    assert pause_form.press(form, snap, NOW, emitted.append)

    (made,) = emitted
    assert made.node_id is None and made.at == NOW and made.owner == S and made.paused == Z
    assert made.check_in == datetime.datetime(2099, 1, 2, 3, 4).astimezone().timestamp()
    after, _ = _apply(snap, made, 2.0)
    held = after.pause_on("k1")
    assert held is not None and held.set_by is THE_OPERATOR and held.owner == S


def test_the_operator_can_own_the_pause() -> None:
    emitted: list[LinkPaused] = []
    assert pause_form.press(_form(operator_owns=True), _linked(), NOW, emitted.append)
    assert emitted[0].owner is THE_OPERATOR


@pytest.mark.parametrize(
    ("fields", "told"),
    [
        ({"paused": None}, pause_form.NO_PAUSED),
        ({"paused": "c"}, pause_form.NO_PAUSED),
        ({"trigger": "  "}, pause_form.NO_TRIGGER),
        ({"trigger": "x" * (MAX_PAUSE_TEXT_CHARS + 1)}, "the limit is"),
        ({"left_behind": "x" * (MAX_PAUSE_TEXT_CHARS + 1)}, "the limit is"),
        ({"check_in": "next tuesday"}, "not an ISO 8601"),
        ({"check_in": "2001-01-01"}, "not in the future"),
        ({"check_in": ""}, "is required"),
    ],
)
def test_a_pause_the_form_cannot_submit_is_refused_and_kept(
    fields: dict[str, Any], told: str
) -> None:
    emitted: list[LinkPaused] = []
    form = _form(**fields)

    assert not pause_form.press(form, _linked(), NOW, emitted.append)

    assert emitted == [] and form.refused is not None and told in form.refused
    for name, value in fields.items():
        assert getattr(form, name) == value


def test_a_link_closed_under_the_form_is_refused() -> None:
    closed, _ = _apply(_linked(), ChannelClosed("k1", 2.0), 2.0)
    form = _form()
    emitted: list[LinkPaused] = []
    assert not pause_form.press(form, closed, NOW, emitted.append)
    assert form.refused == pause_form.NO_LINK and emitted == []


def test_a_renewal_starts_from_the_pause_in_force_and_an_undrawable_text_starts_empty() -> None:
    snap, _ = _apply(
        _linked(),
        LinkPaused("k1", Z, "a NUL \x00 here", THE_OPERATOR, 4_000_000_000.0, "lab/x", 2.0),
        2.0,
    )
    forms = pause_form.PauseForms()

    forms.open_for("k1", snap)

    form = forms.form
    assert form is not None and forms.open_requested
    assert (form.paused, form.operator_owns, form.left_behind) == (Z, True, "lab/x")
    assert form.trigger == ""
    assert pause_form.check_in_instant(form.check_in, NOW) == pytest.approx(4_000_000_000.0, abs=60)


def test_the_cards_pause_lever_is_wired_and_opens_the_form_for_its_link() -> None:
    snap = _linked()
    state = types.SimpleNamespace(pause=pause_form.PauseForms(), frame_snap=snap)
    actions = app._card_actions(state)  # type: ignore[arg-type]

    assert Action.PAUSE_LINK in actions.wired
    assert actions.pause_link is not None
    actions.pause_link("k1")

    assert state.pause.form is not None and state.pause.form.channel_id == "k1"
    assert state.pause.busy


def test_the_form_draws_and_cancels_on_escape() -> None:
    made = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1280.0, 900.0)
        io.delta_time = 1.0 / 60.0
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        io.add_focus_event(True)
        forms = pause_form.PauseForms()
        snap = _linked()
        forms.open_for("k1", snap)
        emitted: list[LinkPaused] = []
        for _ in range(2):
            imgui.new_frame()
            pause_form.draw(forms, snap, emit=emitted.append, now=time.time, wrap=True)
            imgui.end_frame()
        assert forms.is_open and emitted == []
        io.add_key_event(imgui.Key.escape, True)
        imgui.new_frame()
        pause_form.draw(forms, snap, emit=emitted.append, now=time.time, wrap=True)
        imgui.end_frame()
        assert forms.form is None and emitted == []
    finally:
        imgui.destroy_context(made)
