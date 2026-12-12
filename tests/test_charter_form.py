"""
The operator's charter edit: the form (``ui/charter_form``) -- what a submit
emits, what it refuses and keeps open, how it opens -- the store's arm for
``LinkCharterEdited``, the fact a store step writes (``channels.facts.charter_facts``),
and that nothing an agent sends reaches the intent.
"""

from __future__ import annotations

import ast
import inspect
import time
import types
from pathlib import Path

import pytest
from imgui_bundle import imgui

from pptmstr import app, bus
from pptmstr.channels import facts as channel_facts
from pptmstr.channels import log as channel_log
from pptmstr.intents import (
    AgentSpawned,
    ChannelClosed,
    ChannelLinked,
    LinkCharterEdited,
)
from pptmstr.model import Snapshot
from pptmstr.store import _apply
from pptmstr.ui import charter_form
from pptmstr.ui.session_menu import Action

S, Z = "s", "z"
NOW = 1_800_000_000.0
CAP = channel_log.CHARTER_CHARS


def _linked(charter: str = "the brand work") -> Snapshot:
    snap = Snapshot.empty()
    for sid in (S, Z):
        snap, _ = _apply(snap, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), charter, 1.0), 1.0)
    return snap


# -- the form ---------------------------------------------------------------------------


def test_a_submit_emits_the_operators_edit_and_the_store_holds_the_new_charter() -> None:
    snap = _linked()
    emitted: list[LinkCharterEdited] = []
    form = charter_form.CharterForm("k1", charter="posts go through hub")

    assert charter_form.press(form, snap, NOW, CAP, emitted.append)

    (made,) = emitted
    assert (made.channel_id, made.charter, made.at, made.node_id) == (
        "k1",
        "posts go through hub",
        NOW,
        None,
    )
    after, _ = _apply(snap, made, 2.0)
    assert after.channels["k1"].charter == "posts go through hub"
    assert form.refused is None


@pytest.mark.parametrize(
    ("charter", "told"),
    [
        ("x" * (CAP + 1), f"over the {CAP} a link's charter may be"),
        ("the brand work", charter_form.UNCHANGED),
    ],
)
def test_an_edit_the_form_cannot_submit_is_refused_and_kept(charter: str, told: str) -> None:
    emitted: list[LinkCharterEdited] = []
    form = charter_form.CharterForm("k1", charter=charter)

    assert not charter_form.press(form, _linked(), NOW, CAP, emitted.append)

    assert emitted == [] and form.refused is not None and told in form.refused
    assert form.charter == charter


def test_the_length_refusal_is_linkings_word_for_word() -> None:
    from pptmstr.ui import link_form

    long = "x" * (CAP + 1)
    made = charter_form.submitted(charter_form.CharterForm("k1", charter=long), _linked(), NOW, CAP)
    assert made == link_form.shell_refusal(long, CAP, None)


def test_a_charter_at_the_limit_or_empty_is_taken() -> None:
    for charter in ("x" * CAP, ""):
        made = charter_form.submitted(
            charter_form.CharterForm("k1", charter=charter), _linked(), NOW, CAP
        )
        assert isinstance(made, LinkCharterEdited) and made.charter == charter


def test_a_link_closed_under_the_form_is_refused() -> None:
    closed, _ = _apply(_linked(), ChannelClosed("k1", 2.0), 2.0)
    form = charter_form.CharterForm("k1", charter="new")
    emitted: list[LinkCharterEdited] = []
    assert not charter_form.press(form, closed, NOW, CAP, emitted.append)
    assert form.refused == charter_form.NO_LINK


def test_the_form_opens_on_the_charter_in_force_and_an_undrawable_one_starts_empty() -> None:
    forms = charter_form.CharterForms()
    forms.open_for("k1", _linked("line one\nline two"))
    assert forms.form is not None and forms.open_requested and forms.busy
    assert (forms.form.charter, forms.form.unshown) == ("line one\nline two", False)

    forms.form.charter = "typed"
    forms.open_for("k1", _linked("line one\nline two"))
    assert forms.form.charter == "typed"

    nul = charter_form.CharterForms()
    nul.open_for("k1", _linked("a NUL \x00 here"))
    assert nul.form is not None and (nul.form.charter, nul.form.unshown) == ("", True)


def test_the_cards_charter_lever_is_wired_and_opens_the_form_for_its_link() -> None:
    snap = _linked()
    state = types.SimpleNamespace(charter=charter_form.CharterForms(), frame_snap=snap)
    actions = app._card_actions(state)  # type: ignore[arg-type]

    assert Action.EDIT_CHARTER in actions.wired
    assert actions.edit_charter is not None
    actions.edit_charter("k1")

    assert state.charter.form is not None and state.charter.form.channel_id == "k1"


def test_the_form_draws_and_cancels_on_escape() -> None:
    made = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1280.0, 900.0)
        io.delta_time = 1.0 / 60.0
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        io.add_focus_event(True)
        forms = charter_form.CharterForms()
        snap = _linked()
        forms.open_for("k1", snap)
        emitted: list[LinkCharterEdited] = []

        def frame() -> None:
            imgui.new_frame()
            charter_form.draw(
                forms, snap, emit=emitted.append, now=time.time, charter_cap=CAP, wrap=True
            )
            imgui.end_frame()

        for _ in range(2):
            frame()
        assert forms.is_open and emitted == []
        io.add_key_event(imgui.Key.escape, True)
        frame()
        assert forms.form is None and emitted == []
    finally:
        imgui.destroy_context(made)


# -- the store's arm, and the fact it writes ------------------------------------------


def test_the_store_replaces_the_live_links_charter_and_the_step_writes_one_edit() -> None:
    before = _linked()
    intent = LinkCharterEdited("k1", "posts go through hub", 3.0)
    after, effects = _apply(before, intent, 4.0)

    assert effects == ()
    assert after.channels["k1"].charter == "posts go through hub"
    # Nothing else about the link moves.
    assert after.channels["k1"].members == before.channels["k1"].members
    assert after.channels["k1"].created_at == before.channels["k1"].created_at
    assert channel_facts.charter_facts(before, intent, after) == (
        (
            channel_facts.LinkKey("brand", "k1"),
            channel_facts.CharterEdited(3.0, "k1", "posts go through hub"),
        ),
    )


def test_the_charter_is_held_as_the_operator_typed_it() -> None:
    typed = "a NUL \x00 and a backslash \\u0000"
    after, _ = _apply(_linked(), LinkCharterEdited("k1", typed, 3.0), 4.0)
    assert after.channels["k1"].charter == typed


@pytest.mark.parametrize(
    ("why", "intent"),
    [
        ("an agent's", LinkCharterEdited("k1", "mine now", 3.0, node_id=(S, None))),
        ("a worker's", LinkCharterEdited("k1", "mine now", 3.0, node_id=(S, "a-1"))),
        ("no such link", LinkCharterEdited("k9", "mine now", 3.0)),
        ("unchanged", LinkCharterEdited("k1", "the brand work", 3.0)),
        ("no time", LinkCharterEdited("k1", "mine now", float("nan"))),
    ],
)
def test_an_edit_the_store_refuses_changes_nothing_and_writes_nothing(
    why: str, intent: LinkCharterEdited
) -> None:
    before = _linked()
    after, effects = _apply(before, intent, 4.0)
    assert after is before and effects == ()
    assert channel_facts.charter_facts(before, intent, after) == ()


def test_a_closed_links_charter_is_not_edited() -> None:
    closed, _ = _apply(_linked(), ChannelClosed("k1", 2.0), 2.0)
    intent = LinkCharterEdited("k1", "too late", 3.0)
    after, _ = _apply(closed, intent, 4.0)
    assert after is closed
    assert channel_facts.charter_facts(closed, intent, after) == ()


def test_the_written_edit_restores_as_the_charter_after_a_restart(tmp_path: Path) -> None:
    """
    The writer's half end to end over the disk: the fact a live edit's step
    writes lands under the link's charter directory and the startup read gives
    the link that charter (``app._read_charters``).
    """
    log = channel_log.FileChannels(tmp_path)
    key = channel_facts.LinkKey("brand", "k1")
    made = channel_facts.LinkCreated(at=1.0, channel_id="k1", members=(S, Z), charter="first")
    assert log.append(key, made) == channel_log.Appended()
    before = _linked("first")
    intent = LinkCharterEdited("k1", "second", 3.0)
    after, _ = _apply(before, intent, 4.0)
    for link, fact in channel_facts.charter_facts(before, intent, after):
        assert log.append(link, fact) == channel_log.Appended()

    restored = channel_log.restore_all(log)
    assert not isinstance(restored, channel_log.Unlisted)
    (back,) = app._read_charters(restored, log)
    assert back.channel is not None and back.channel.charter == "second"


# -- nothing an agent sends reaches it ------------------------------------------------


def test_no_bus_tool_makes_a_charter_edit() -> None:
    """
    The intent is the operator's: no module an agent's call runs through names
    it, so no tool can emit one, and the store refuses one with a node anyway.
    """
    from pptmstr import commandbus

    for module in (bus, commandbus):
        names = {
            node.id
            for node in ast.walk(ast.parse(inspect.getsource(module)))
            if isinstance(node, ast.Name)
        }
        assert "LinkCharterEdited" not in names, module.__name__
