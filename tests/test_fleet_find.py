"""
The find row over the rail (``ui.fleet_find``): the answer is recomputed only when
the query or the snapshot's ``seq`` moves, and only choosing a hit moves the cursor.

The row's draw is run against a fake ``imgui`` handed in as the pane's own, so
what is asserted is what the row called and what became of the cursor. No pixel
of it has been looked at.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr import fleetsearch
from pptmstr.fleetsearch import Field, Hit, Kind
from pptmstr.intents import AgentSpawned, ApprovalRequested, SessionRecalled, TaskDeclared
from pptmstr.model import NodeId, PendingApproval, Recalled, Snapshot, Task
from pptmstr.store import Store
from pptmstr.ui import fleet_find, widgets
from pptmstr.ui.focus import FocusState, OnNode, Scope

PARSER: NodeId = ("s-parser", None)
THEME: NodeId = ("s-theme", None)


def _store() -> Store:
    store = Store()
    for node, task in ((PARSER, "port the parser"), (THEME, "fix the dark theme")):
        store.apply(
            AgentSpawned(node_id=node, parent=None, task=task, model="m", started_at=0.0, cwd="/w")
        )
    store.apply(TaskDeclared(Task(id="t-lexer", title="rewrite the lexer"), PARSER))
    return store


def _gui(*, typed: str = "", entered: bool = False, picked: int | None = None) -> MagicMock:
    """
    A fake ``imgui`` for one draw of the open row: the field returns ``typed``
    (and ``entered``), and the ``picked``-th hit's selectable reports a click.
    """
    gui = MagicMock()
    gui.input_text_with_hint.return_value = (entered, typed)
    gui.is_item_active.return_value = True
    gui.is_key_pressed.return_value = False
    gui.get_content_region_avail.return_value = MagicMock(x=300.0)
    rows = {"n": -1}

    def _selectable(*_a: Any, **_k: Any) -> tuple[bool, bool]:
        rows["n"] += 1
        return (rows["n"] == picked, False)

    gui.selectable.side_effect = _selectable
    return gui


def _draw(
    snap: Snapshot,
    focus: FocusState,
    find: fleet_find.FleetFind,
    gui: MagicMock,
    *,
    expanded: set[str] | None = None,
    opened: list[tuple[str, str]] | None = None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The helpers that measure text read the real binding, which has no context here.
    monkeypatch.setattr(widgets, "small_button_width", lambda _t: 10.0)
    monkeypatch.setattr(widgets, "small_button", lambda _t: False)
    monkeypatch.setattr(widgets, "ellipsis", lambda t, _w: t)
    fleet_find.draw(
        snap,
        focus,
        find,
        100.0,
        1e9,
        expanded or set(),
        None if opened is None else (lambda s, t: opened.append((s, t))),
        gui,
    )


def _drawn_text(gui: MagicMock) -> list[str]:
    return [str(c.args[0]) for c in gui.text_unformatted.call_args_list]


# -- R4: recomputed on the query or seq, not every frame -----------------------------


def test_the_answer_is_recomputed_only_when_the_query_or_seq_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _store()
    calls: list[tuple[str, int]] = []
    real = fleetsearch.search

    def counted(snap: Snapshot, query: str, now: float, wall: float) -> fleetsearch.Found:
        calls.append((query, snap.seq))
        return real(snap, query, now, wall)

    monkeypatch.setattr(fleetsearch, "search", counted)
    find = fleet_find.FleetFind(query="parser")
    snap = store.snapshot()
    for frame in range(5):
        find.results(snap, 100.0 + frame, 1e9 + frame)
    assert len(calls) == 1

    find.query = "lexer"
    find.results(snap, 200.0, 1e9)
    find.results(snap, 201.0, 1e9)
    assert len(calls) == 2

    store.apply(TaskDeclared(Task(id="t-2", title="lexer tests"), PARSER))
    moved = store.snapshot()
    assert moved.seq != snap.seq
    assert [h.item for h in find.results(moved, 300.0, 1e9).hits] == ["t-lexer", "t-2"]
    assert len(calls) == 3


# -- R5: only choosing a hit moves the cursor -----------------------------------------


def test_typing_and_a_changing_answer_never_move_the_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The property: frames that type, re-answer and see the store move leave the
    cursor exactly where it was.
    """
    store = _store()
    focus = FocusState()
    focus.to_node(store.snapshot(), THEME, scope=Scope.SESSION)
    before = focus.target
    find = fleet_find.FleetFind(open=True)
    for typed in ("p", "pa", "parser", "lexer", ""):
        _draw(store.snapshot(), focus, find, _gui(typed=typed), monkeypatch=monkeypatch)
        store.apply(TaskDeclared(Task(id=f"t-{len(typed)}", title=f"lexer {typed}"), PARSER))
    assert focus.target == before


def test_choosing_a_hit_points_the_cursor_at_its_session_as_a_card_click_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _store().snapshot()
    focus = FocusState()
    find = fleet_find.FleetFind(open=True, query="parser")
    _draw(snap, focus, find, _gui(typed="parser", picked=0), monkeypatch=monkeypatch)
    assert focus.node(snap) == PARSER
    assert focus.target == OnNode(PARSER, pinned=True)


def test_a_session_with_an_approval_waiting_is_chosen_by_way_of_that_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``to_node``'s own rule, reached through the row as through a card."""
    store = _store()
    store.apply(
        ApprovalRequested(
            PARSER,
            PendingApproval(
                id="p1",
                node=PARSER,
                tool_name="Bash",
                tool_use_id="tu",
                raw_args={},
                summary="ls",
                requested_at=1.0,
            ),
        )
    )
    snap = store.snapshot()
    focus = FocusState()
    find = fleet_find.FleetFind(open=True, query="parser")
    _draw(snap, focus, find, _gui(typed="parser", picked=0), monkeypatch=monkeypatch)
    assert focus.obligation(snap) is not None
    assert focus.node(snap) == PARSER


def test_enter_in_the_field_chooses_the_first_hit_listed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _store().snapshot()
    focus = FocusState()
    find = fleet_find.FleetFind(open=True, query="theme")
    _draw(snap, focus, find, _gui(typed="theme", entered=True), monkeypatch=monkeypatch)
    assert focus.node(snap) == THEME


def test_enter_with_nothing_found_moves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _store().snapshot()
    focus = FocusState()
    before = focus.target
    find = fleet_find.FleetFind(open=True)
    _draw(snap, focus, find, _gui(typed="nowhere", entered=True), monkeypatch=monkeypatch)
    assert focus.target == before


def test_a_task_hit_asks_for_its_board_row_and_a_card_hit_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _store().snapshot()
    opened: list[tuple[str, str]] = []
    find = fleet_find.FleetFind(open=True, query="lexer")
    _draw(
        snap,
        FocusState(),
        find,
        _gui(typed="lexer", picked=0),
        opened=opened,
        monkeypatch=monkeypatch,
    )
    assert opened == [("s-parser", "t-lexer")]

    opened.clear()
    find = fleet_find.FleetFind(open=True, query="theme")
    _draw(
        snap,
        FocusState(),
        find,
        _gui(typed="theme", picked=0),
        opened=opened,
        monkeypatch=monkeypatch,
    )
    assert opened == []


def test_the_scope_is_the_one_the_hits_card_clicks_with() -> None:
    hit = Hit(PARSER, Kind.SESSION, None, "port the parser", Field.CARD_TITLE)
    assert fleet_find.scope_for(hit, set()) is Scope.SESSION
    assert fleet_find.scope_for(hit, {"s-parser"}) is Scope.AGENT


# -- the key --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "blocked",
    ["modifier", "item_active", "keyboard_captured", "popup_open"],
)
def test_the_key_opens_the_row_only_when_nothing_else_has_it(blocked: str) -> None:
    free = dict(modifier=False, item_active=False, keyboard_captured=False, popup_open=False)
    assert fleet_find.opens(pressed=True, **free)
    assert not fleet_find.opens(pressed=False, **free)
    assert not fleet_find.opens(pressed=True, **{**free, blocked: True})


def test_the_key_is_one_nothing_else_in_the_application_binds() -> None:
    """
    The transcript find's chord is Ctrl+F; the row's key is ``/``, and no other
    module of the window names ``Key.slash``.
    """
    from pathlib import Path

    from imgui_bundle import imgui

    from pptmstr.ui import transcript_pane

    assert fleet_find.OPEN_KEY == imgui.Key.slash
    assert transcript_pane.FIND_CHORD != int(imgui.Key.slash)
    root = Path(fleet_find.__file__).resolve().parents[1]
    binders = sorted(
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "Key.slash" in p.read_text(encoding="utf-8")
    )
    assert binders == ["ui/fleet_find.py"]


def test_a_closed_row_draws_nothing() -> None:
    gui = MagicMock()
    fleet_find.draw(
        Snapshot.empty(), FocusState(), fleet_find.FleetFind(), 0.0, 0.0, set(), None, gui
    )
    assert gui.method_calls == []


def test_escape_closes_the_row_and_keeps_the_query(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _store().snapshot()
    find = fleet_find.FleetFind(open=True, query="parser")
    gui = _gui(typed="parser")
    gui.is_key_pressed.return_value = True
    _draw(snap, FocusState(), find, gui, monkeypatch=monkeypatch)
    assert not find.open and find.query == "parser"


# -- what the row says ----------------------------------------------------------------


def test_each_hit_names_its_card_and_what_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _store().snapshot()
    find = fleet_find.FleetFind(open=True)
    gui = _gui(typed="parser")
    _draw(snap, FocusState(), find, gui, monkeypatch=monkeypatch)
    assert "port the parser · w" in _drawn_text(gui)

    gui = _gui(typed="lexer")
    _draw(snap, FocusState(), find, gui, monkeypatch=monkeypatch)
    assert "port the parser · task t-lexer: rewrite the lexer" in _drawn_text(gui)


def test_the_status_says_nothing_until_a_word_is_typed() -> None:
    found = fleetsearch.Found((), {}, 0, ())
    assert fleet_find.status(found, "  ") == ""
    assert fleet_find.status(found, "x") == "no matches"


def test_a_closed_card_whose_board_is_not_loaded_is_said_to_be_unsearched() -> None:
    store = _store()
    store.apply(SessionRecalled("s-old", "an old run", "m", Recalled(last_active=10.0)))
    snap = store.snapshot()
    found = fleetsearch.search(snap, "parser", 100.0, 1e9)
    assert found.unloaded == (("s-old", None),)
    assert fleet_find.notes(snap, found) == [
        "1 closed session(s) not searched: a board loads when its session is resumed"
    ]


def test_what_a_bound_left_out_is_said() -> None:
    snap = _store().snapshot()
    found = fleetsearch.Found((), {"s-parser": 3}, 2, ())
    assert fleet_find.notes(snap, found) == ["3 more in port the parser", "2 more not listed"]


# -- the Escape the row took (lead-approved for fs-2b) --------------------------------


def test_the_escape_that_closed_the_row_is_its_own_until_the_key_is_released(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The press is the row's on the frame it closed the row and on every later
    frame it is still down; the first frame it is up lets it go.
    """
    snap = _store().snapshot()
    find = fleet_find.FleetFind(open=True, query="parser")
    assert not find.spent_escape(1, True), "an Escape the row never took"
    gui = _gui(typed="parser")
    gui.is_key_pressed.return_value = True
    gui.get_frame_count.return_value = 5
    _draw(snap, FocusState(), find, gui, monkeypatch=monkeypatch)

    assert not find.open
    assert find.spent_escape(5, True)
    assert find.spent_escape(6, True) and find.spent_escape(40, True), "its repeats"
    assert not find.spent_escape(41, False)
    assert not find.spent_escape(42, True), "the next press"

    find.escape(50)
    assert find.spent_escape(50, False), "a press and release inside one frame"
    assert not find.spent_escape(51, False)


def test_the_close_button_spends_no_escape(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _store().snapshot()
    find = fleet_find.FleetFind(open=True, query="parser")
    gui = _gui(typed="parser")
    gui.get_frame_count.return_value = 5
    monkeypatch.setattr(widgets, "small_button_width", lambda _t: 10.0)
    monkeypatch.setattr(widgets, "small_button", lambda _t: True)
    monkeypatch.setattr(widgets, "ellipsis", lambda t, _w: t)
    fleet_find.draw(snap, FocusState(), find, 100.0, 1e9, set(), None, gui)

    assert not find.open
    assert not find.spent_escape(5, True)


@pytest.mark.parametrize("frame", [7, 8, 30], ids=["its-frame", "next-frame", "held"])
def test_a_held_escape_after_the_rail_row_closes_reaches_no_edit_and_leaves_no_layout(
    monkeypatch: pytest.MonkeyPatch, frame: int
) -> None:
    """
    The wiring in ``app._handle_keys``: while the press that closed the rail's
    row is held, the approval keys and the layout keys are told it is spent, so
    it neither cancels an argument edit nor leaves FOCUS. Once released, the next
    press is theirs.
    """
    from pptmstr import app
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings

    store = _store()
    state = app.AppState(store=store, bridge=Bridge(), settings=Settings())
    state.frame_snap = store.snapshot()
    state.rail.find.escape(7)
    clock = {"frame": frame, "down": True}
    monkeypatch.setattr("pptmstr.app.imgui.get_frame_count", lambda: clock["frame"])
    monkeypatch.setattr("pptmstr.app.imgui.is_key_down", lambda _k: clock["down"])
    told: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        "pptmstr.app.review.handle_keys",
        lambda *_a, escape_spent=False, **_k: told.append(("review", escape_spent)),
    )
    monkeypatch.setattr(
        app,
        "_handle_layout_keys",
        lambda _s, *, escape_spent=False: told.append(("layout", escape_spent)),
    )
    monkeypatch.setattr(app, "_handle_card_key", lambda _s: None)
    monkeypatch.setattr(app, "_handle_history_keys", lambda *_a: None)

    app._handle_keys(state)
    assert told == [("review", True), ("layout", True)]

    told.clear()
    clock.update(frame=frame + 1, down=False)
    app._handle_keys(state)
    clock.update(frame=frame + 2, down=True)
    app._handle_keys(state)
    assert told[-2:] == [("review", False), ("layout", False)], "the next press is theirs"
