"""
The history of a session: its closed decisions and ended commands, drawn with
``test_decision_view.Screen``, the recording imgui those bodies are tested under.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from pptmstr.store import Store
from pptmstr.ui import history
from tests.conftest import draw_through

HISTORY_CMD = "cmd-20261016T120001Z-000000000001"


def _history_store(*, withdrawn: bool = False) -> Store:
    """
    ``test_decision_view.team``'s session s1 with one closed decision --
    answered, or withdrawn by its asker -- and one command the operator refused.
    """
    from pptmstr.command import Command
    from pptmstr.intents import (
        CommandRefused,
        CommandRequested,
        DecisionAnswered,
        DecisionWithdrawn,
    )
    from tests import test_decision_view as dv

    store = dv.team()
    dv.raised(store)
    if withdrawn:
        store.apply(DecisionWithdrawn(dv.BUILDER, "d-1"), now=9.0)
    else:
        store.apply(DecisionAnswered("d-1", "keep it"), now=9.0)
    asked = Command(
        id=HISTORY_CMD,
        asker=dv.BUILDER,
        asked="make install",
        reason="it needs /usr/local",
        expects="a binary in /usr/local/bin",
        asked_at=1_790_000_000.0,
    )
    store.apply(CommandRequested(dv.BUILDER, asked, None, 1_790_000_001.0), now=10.0)
    store.apply(CommandRefused(HISTORY_CMD, "not here", 1_790_000_002.0), now=11.0)
    return store


def _screen(monkeypatch, press: frozenset[str] = frozenset()) -> Any:
    from pptmstr.ui import command_view
    from tests import test_decision_view as dv

    screen = dv.Screen(monkeypatch, press=press, shut=dv.ASKED_SHUT)
    draw_through(monkeypatch, screen.imgui)
    monkeypatch.setattr(command_view, "draw_ended", MagicMock())
    return screen


def test_the_history_shows_a_sessions_closed_decision_and_ended_command_and_copies_each(
    monkeypatch,
) -> None:
    from pptmstr.ui import command_view, decision_view
    from pptmstr.ui.decision_view import DecisionState
    from tests import test_decision_view as dv

    snap = _history_store().snapshot()
    shut = _screen(monkeypatch)
    history.draw(snap, "s1", 70.0, DecisionState(), None)
    nodes = [line.text for line in shut.said if line.how == "node"]
    assert decision_view.closed_heading(1) in nodes
    assert history.ended_heading(1) in nodes
    assert shut.clipboard == []
    assert "----" in [line.text for line in shut.said if line.how == "rule"]

    screen = _screen(monkeypatch, press=frozenset({decision_view.COPY}))
    history.draw(snap, "s1", 70.0, DecisionState(), None)
    (decision,) = decision_view.closed(snap, "s1")
    (command,) = history.ended_commands(snap, "s1")
    assert "\n".join(decision_view.closed_text(snap, decision, 70.0)) in screen.clipboard
    assert "\n".join(command_view.command_text(command, "builder")) in screen.clipboard
    assert dv.QUESTION in screen.quoted()


def test_a_draft_its_decision_outlived_is_discarded_from_the_history(monkeypatch) -> None:
    from pptmstr.ui import decision_view
    from pptmstr.ui.decision_view import DecisionState

    snap = _history_store(withdrawn=True).snapshot()
    state = DecisionState(drafts={"d-1": "half an answer"})

    screen = _screen(monkeypatch, press=frozenset({"copy draft"}))
    history.draw(snap, "s1", 70.0, state, None)
    assert decision_view.WITHDRAWN_DRAFT in screen.own()
    assert screen.clipboard == ["half an answer"]
    assert state.drafts == {"d-1": "half an answer"}

    _screen(monkeypatch, press=frozenset({"discard draft"}))
    history.draw(snap, "s1", 70.0, state, None)
    assert state.drafts == {}


def test_a_session_with_no_history_gets_no_history_section(monkeypatch) -> None:
    from pptmstr.ui.decision_view import DecisionState
    from tests import test_decision_view as dv

    snap = dv.team().snapshot()
    screen = _screen(monkeypatch)
    history.draw(snap, "s1", 70.0, DecisionState(), None)
    assert screen.said == []
    screen.imgui.push_id.assert_not_called()


def test_each_sessions_history_keeps_its_own_open_state(monkeypatch) -> None:
    """Under an id of the session's."""
    from pptmstr.ui.decision_view import DecisionState

    snap = _history_store().snapshot()
    screen = _screen(monkeypatch)
    history.draw(snap, "s1", 70.0, DecisionState(), None)
    screen.imgui.push_id.assert_any_call("history-s1")


def test_a_reveal_the_history_does_not_hold_is_said_through_the_seam_when_typeset(
    seam: Any, monkeypatch
) -> None:
    """
    Drawn directly, so a raise in the typeset notice is the test's and not a
    contained one (``detail._history``).
    """
    from pptmstr.fleetsearch import Field, Hit, Kind
    from pptmstr.ui import fleet_find, typeset
    from pptmstr.ui.focus import FocusState
    from tests import test_decision_view as dv

    monkeypatch.setattr(fleet_find, "_ASKED", fleet_find._Asked())
    snap = dv.team().snapshot()
    hit = Hit(dv.ROOT, Kind.DECISION, "d-not-here", "a decision", Field.TEXT)
    fleet_find.choose(snap, FocusState(), hit, set(), None, history_opened=lambda: None)
    views = typeset.ViewCache()

    typeset.pre_frame()
    seam.new_frame()
    seam.set_next_window_size(seam.ImVec2(420.0, 300.0))
    seam.begin("##history-test")
    try:
        history.draw(snap, "s1", 70.0, None, None, views=views)
    finally:
        seam.end()
        seam.render()

    assert views.texts("gone") == (history.not_in_history_line("d-not-here"),)
