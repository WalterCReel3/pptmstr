"""
Choosing a source or gloss brings the pane that shows its item in front
(``planning/2026-11-30-decisions-reach-the-operator.md`` R7, A.3).

What is held here:

- a choice that points the cursor at an open decision or command row calls the
  shell's ``obligation_opened``, as a card's badge does; no other choice does;
- the rail hands ``fleet_find.draw`` the same ``obligation_opened`` and
  ``link_opened`` it hands a card, so a gloss reaches the shell's own callbacks;
- through the app's FLEET panel: in FOCUS an open command and a message gloss
  each bring DETAIL in front; in TRIAGE an open row brings nothing in front
  (its place is the queue's row, which the cursor already opens).
"""

from __future__ import annotations

import dataclasses
import types
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from pptmstr.channels.records import Channel
from pptmstr.command import Command
from pptmstr.fleetsearch import Field, Hit, Kind
from pptmstr.intents import (
    AgentSpawned,
    CommandRequested,
    DecisionAnswered,
    DecisionRaised,
    TaskDeclared,
)
from pptmstr.model import Concern, Decision, NodeId, Snapshot, Standing, Task
from pptmstr.store import Store
from pptmstr.theme import P
from pptmstr.ui import fleet_find, rail
from pptmstr.ui.focus import FocusState, OnLink, OnObligation

ROOT: NodeId = ("sess-1", None)
CHILD: NodeId = ("sess-1", "agent-b")
OTHER: NodeId = ("sess-2", None)

DQ_OPEN = "dq-00000000000a"
DQ_CLOSED = "dq-00000000000c"
CMD = "cmd-20261130T130925Z-f058728191df"
FIRST = "c-445566778899"
SECOND = "c-aabbccddeeff"


def _decision(did: str) -> Decision:
    return Decision(
        id=did,
        asker=CHILD,
        question="Still open?",
        blocks=(),
        if_unanswered="I stop here",
        evidence="",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=1.0,
    )


def _snap() -> Snapshot:
    """
    Two sessions; an open decision, a closed one and an asked command in the
    queue; a task; and a link whose second message a gloss can name.
    """
    store = Store()
    for node, parent in ((ROOT, None), (CHILD, ROOT), (OTHER, None)):
        store.apply(
            AgentSpawned(node_id=node, parent=parent, task="work", model="m", started_at=0.0),
            now=1.0,
        )
    store.apply(TaskDeclared(Task(id="sf-a5", title="a task", declared_at=1.0), ROOT), now=1.0)
    store.apply(DecisionRaised(CHILD, _decision(DQ_OPEN)), now=2.0)
    store.apply(DecisionRaised(CHILD, _decision(DQ_CLOSED)), now=2.0)
    store.apply(DecisionAnswered(decision_id=DQ_CLOSED, answer="yes"), now=3.0)
    store.apply(
        CommandRequested(OTHER, Command(CMD, OTHER, "make test", "r", "e", 1.0), None, at=1.0),
        now=2.0,
    )
    snap = store.snapshot()
    link = Channel("k1", "coordinator-feature", frozenset({"sess-1", "sess-2"}), "charter", 1.0)
    first = Concern(FIRST, OTHER, ROOT, "a question", "q", 2.0, channel="cf", link="k1")
    second = Concern(SECOND, ROOT, OTHER, "the answer", "a", 3.0, channel="cf", link="k1")
    return dataclasses.replace(
        snap,
        concerns=MappingProxyType({**snap.concerns, FIRST: first, SECOND: second}),
        channels=MappingProxyType({"k1": link}),
    )


def _row(snap: Snapshot, item: str) -> Any:
    from pptmstr import fleetsearch

    kind = Kind.COMMAND if item.startswith("cmd-") else Kind.DECISION
    row = fleetsearch.queue_row(snap, Hit(ROOT, kind, item, "", Field.TEXT))
    assert row is not None
    return row


MESSAGE_GLOSS = Hit(ROOT, Kind.LINK, "k1", "the answer", Field.TEXT, message=SECOND)


@pytest.fixture(autouse=True)
def _nothing_waits() -> Any:
    fleet_find.take_asked()
    fleet_find.revealed()
    fleet_find.opened_at()
    fleet_find._ASKED.missed = None
    yield
    fleet_find.take_asked()
    fleet_find.revealed()
    fleet_find.opened_at()
    fleet_find._ASKED.missed = None


# -- choose ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("session", "item", "kind"),
    [(ROOT, DQ_OPEN, Kind.DECISION), (OTHER, CMD, Kind.COMMAND)],
    ids=["decision", "command"],
)
def test_choosing_an_open_row_points_at_it_then_asks_for_detail(
    session: NodeId, item: str, kind: Kind
) -> None:
    snap = _snap()
    focus = FocusState()
    calls: list[str] = []

    def opened() -> None:
        # Called after the cursor is on the row, so DETAIL draws that row.
        calls.append("owed" if focus.target == OnObligation(_row(snap, item).key) else "early")

    fleet_find.choose(
        snap,
        focus,
        Hit(session, kind, item, "", Field.TEXT),
        set(),
        None,
        obligation_opened=opened,
        link_opened=lambda: calls.append("thread"),
        history_opened=lambda: calls.append("history"),
    )
    assert calls == ["owed"]


@pytest.mark.parametrize(
    "hit",
    [
        Hit(ROOT, Kind.DECISION, DQ_CLOSED, "", Field.TEXT),
        Hit(ROOT, Kind.TASK, "sf-a5", "", Field.TEXT),
        Hit(OTHER, Kind.SESSION, None, "", Field.TEXT),
        MESSAGE_GLOSS,
    ],
    ids=["closed-decision", "task", "session", "message"],
)
def test_no_other_choice_asks_for_an_obligation(hit: Hit) -> None:
    calls: list[str] = []
    fleet_find.choose(
        _snap(),
        FocusState(),
        hit,
        set(),
        None,
        obligation_opened=lambda: calls.append("owed"),
    )
    assert calls == []


# -- the rail hands its callbacks to the find row --------------------------------


def _quiet_rail(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    No ImGui context here: the find row's key read answers as a frame with no
    key down, so the row stays closed and calls nothing on ``gui``; the cards
    are not drawn, since only the find row is under test.
    """
    gui = imgui
    monkeypatch.setattr(
        gui,
        "get_io",
        lambda: SimpleNamespace(
            key_ctrl=False, key_alt=False, key_super=False, want_capture_keyboard=False
        ),
    )
    monkeypatch.setattr(gui, "is_key_pressed", lambda *_: False)
    monkeypatch.setattr(gui, "is_any_item_active", lambda: False)
    monkeypatch.setattr(gui, "is_popup_open", lambda *_: False)
    monkeypatch.setattr(rail, "_project_header", lambda *_a, **_k: None)
    monkeypatch.setattr(rail, "_group", lambda *_a, **_k: None)


def _rail_draw(snap: Snapshot, focus: FocusState, **callbacks: Any) -> None:
    rail.draw(snap, focus, rail.RailState(), 100.0, None, now_wall=1e9, **callbacks)


def test_the_rail_hands_the_find_row_its_obligation_and_link_callbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quiet_rail(monkeypatch)
    snap = _snap()
    calls: list[str] = []
    callbacks = {
        "obligation_opened": lambda: calls.append("owed"),
        "link_opened": lambda: calls.append("thread"),
    }

    focus = FocusState()
    fleet_find.ask(Hit(OTHER, Kind.COMMAND, CMD, "make test", Field.TEXT))
    _rail_draw(snap, focus, **callbacks)
    assert focus.target == OnObligation(_row(snap, CMD).key)
    assert calls == ["owed"]

    calls.clear()
    focus = FocusState()
    fleet_find.ask(MESSAGE_GLOSS)
    _rail_draw(snap, focus, **callbacks)
    assert focus.target == OnLink("k1", ROOT, "coordinator-feature")
    assert calls == ["thread"]


# -- through the app: which pane is in front --------------------------------------


def _app_rail(monkeypatch: pytest.MonkeyPatch, layout: str) -> tuple[Any, dict[str, Any]]:
    """
    The FLEET panel's own callbacks, as ``app`` hands them to ``rail.draw``,
    with the layout read as ``layout``.
    """
    from pptmstr import app
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings

    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.frame_snap = state.store.snapshot()
    handed: dict[str, Any] = {}
    monkeypatch.setattr(rail, "draw", lambda *_a, **kw: handed.update(kw))
    monkeypatch.setattr(
        app,
        "hello_imgui",
        types.SimpleNamespace(current_layout_name=lambda: getattr(app, layout)),
    )
    app._panels(state)["FLEET"]()
    return state, handed


def _choose_through_the_rail(
    monkeypatch: pytest.MonkeyPatch, handed: dict[str, Any], hit: Hit
) -> FocusState:
    """``rail.draw`` itself, handed the app's callbacks, after ``hit`` was clicked."""
    monkeypatch.setattr(rail, "draw", _REAL_RAIL_DRAW)
    _quiet_rail(monkeypatch)
    focus = FocusState()
    fleet_find.ask(hit)
    _rail_draw(
        _snap(),
        focus,
        obligation_opened=handed["obligation_opened"],
        link_opened=handed["link_opened"],
        history_opened=handed["history_opened"],
        task_opened=handed["task_opened"],
    )
    return focus


_REAL_RAIL_DRAW = rail.draw
OPEN_COMMAND = Hit(OTHER, Kind.COMMAND, CMD, "make test", Field.TEXT)


@pytest.mark.parametrize("hit", [OPEN_COMMAND, MESSAGE_GLOSS], ids=["open-command", "message"])
def test_in_focus_choosing_an_open_command_or_a_message_brings_detail_in_front(
    monkeypatch: pytest.MonkeyPatch, hit: Hit
) -> None:
    state, handed = _app_rail(monkeypatch, "FOCUS")
    # Another pane in front, so a choice that asked for nothing would leave it.
    state.pending_pane = None

    focus = _choose_through_the_rail(monkeypatch, handed, hit)

    assert state.pending_pane == "DETAIL"
    if hit is OPEN_COMMAND:
        assert focus.target == OnObligation(_row(_snap(), CMD).key)
    else:
        assert focus.target == OnLink("k1", ROOT, "coordinator-feature")
        assert fleet_find.to_open_at("k1") == SECOND


def test_in_triage_choosing_an_open_command_brings_no_pane_in_front(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, handed = _app_rail(monkeypatch, "TRIAGE")

    focus = _choose_through_the_rail(monkeypatch, handed, OPEN_COMMAND)

    # The queue's row is where TRIAGE acts on it, and the cursor opens that row.
    assert state.pending_pane is None
    assert focus.target == OnObligation(_row(_snap(), CMD).key)


def test_in_triage_a_task_still_brings_board_and_a_session_hit_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, handed = _app_rail(monkeypatch, "TRIAGE")
    _choose_through_the_rail(monkeypatch, handed, Hit(OTHER, Kind.SESSION, None, "", Field.TEXT))
    assert state.pending_pane is None
    focus = _choose_through_the_rail(
        monkeypatch, handed, Hit(ROOT, Kind.TASK, "sf-a5", "a task", Field.TEXT)
    )
    assert state.pending_pane == "BOARD"
    node = focus.node(_snap())
    assert node is not None and node[0] == "sess-1"


# -- a team concern opens its board note ------------------------------------------

NOTE = "c-00112233aabb"
NOTE_HIT = Hit(CHILD, Kind.NOTE, NOTE, "the retry loop", Field.TEXT)


def _note(cid: str, at: float, subject: str = "the retry loop") -> Concern:
    return Concern(cid, CHILD, ROOT, subject, "the backoff never resets", at, channel=None)


def _with_notes(*notes: Concern) -> Snapshot:
    snap = _snap()
    return dataclasses.replace(
        snap, concerns=MappingProxyType({**snap.concerns, **{c.id: c for c in notes}})
    )


def test_choosing_a_team_concern_asks_for_its_board_row_and_keeps_it_to_reveal() -> None:
    snap = _with_notes(_note(NOTE, 4.0))
    focus = FocusState()
    calls: list[object] = []

    fleet_find.choose(
        snap,
        focus,
        NOTE_HIT,
        set(),
        lambda session, item: calls.append((session, item)),
        obligation_opened=lambda: calls.append("owed"),
        link_opened=lambda: calls.append("thread"),
        history_opened=lambda: calls.append("history"),
    )

    # BOARD's own way in front, for the note's session; and only that.
    assert calls == [("sess-1", NOTE)]
    node = focus.node(snap)
    assert node is not None and node[0] == "sess-1"
    assert fleet_find.to_reveal(Kind.NOTE) == NOTE


def test_in_triage_a_team_concern_brings_board_with_its_note_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, handed = _app_rail(monkeypatch, "TRIAGE")
    _choose_through_the_rail(monkeypatch, handed, NOTE_HIT)
    assert state.pending_pane == "BOARD"
    assert state.board.opening == ("sess-1", NOTE)


def _board_fake(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[str]]:
    from unittest.mock import MagicMock

    from pptmstr.ui import board_pane, widgets
    from tests.conftest import draw_through

    fake = MagicMock()
    fake.ImVec2 = imgui.ImVec2
    fake.TreeNodeFlags_ = imgui.TreeNodeFlags_
    fake.calc_text_size.return_value = imgui.ImVec2(8.0, 16.0)
    fake.get_content_region_avail.return_value = imgui.ImVec2(640.0, 400.0)
    fake.begin_child.return_value = True
    fake.tree_node_ex.return_value = False
    draw_through(monkeypatch, fake)
    authored: list[str] = []
    monkeypatch.setattr(board_pane, "author", lambda text, *a, **k: authored.append(text))
    monkeypatch.setattr(board_pane, "section", lambda *_a, **_k: None)
    monkeypatch.setattr(widgets, "small_button", lambda *_a, **_k: False)
    monkeypatch.setattr(widgets, "link", lambda *_a, **_k: False)
    return fake, authored


def _board_draw(snap: Snapshot, pane: Any, session: NodeId = ROOT) -> None:
    from pptmstr.bridge import Bridge
    from pptmstr.ui import board_pane
    from pptmstr.ui.focus import Scope

    focus = FocusState()
    focus.to_node(snap, session, scope=Scope.SESSION)
    board_pane.draw(snap, focus, pane, Bridge())


def _said(fake: Any) -> list[str]:
    coloured = [str(a) for call in fake.text_colored.call_args_list for a in call.args[1:]]
    disabled = [str(a) for call in fake.text_disabled.call_args_list for a in call.args]
    return coloured + disabled


def test_the_board_scrolls_to_a_chosen_note_once_even_past_the_logs_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The log keeps its most recent 80; the note chosen is the oldest of 85, so
    it is drawn as well as them, scrolled to once, and the line under the bound
    counts one fewer.
    """
    from pptmstr.ui import board_pane

    later = [_note(f"c-{i:012x}", 10.0 + i, f"later {i}") for i in range(84)]
    snap = _with_notes(_note(NOTE, 4.0, "the chosen one"), *later)
    fake, authored = _board_fake(monkeypatch)
    pane = board_pane.BoardState()
    fleet_find.choose(snap, FocusState(), NOTE_HIT, set(), pane.open_row)

    _board_draw(snap, pane)

    assert "the chosen one" in authored
    assert fake.set_scroll_here_y.call_count == 1
    assert fleet_find.to_reveal(Kind.NOTE) is None
    said = _said(fake)
    assert "... 4 earlier concern(s) not shown" in said
    # Not taken for a task the board lacks.
    assert not any("is not on this board" in line for line in said)

    fake.reset_mock()
    authored.clear()
    _board_draw(snap, pane)
    assert fake.set_scroll_here_y.call_count == 0
    assert "the chosen one" not in authored


def test_the_typeset_log_opens_a_chosen_notes_row(monkeypatch: pytest.MonkeyPatch) -> None:
    from pptmstr.board.rows import board_concerns
    from pptmstr.ui import board_pane

    fake, _ = _board_fake(monkeypatch)
    fake.is_item_visible.return_value = False
    row = board_pane.flat_concern(board_concerns(_with_notes(_note(NOTE, 4.0)), "sess-1")[-1])
    board_pane._typeset_concern_row(
        row, "sess-1", 8.0, (8.0, 8.0), board_pane.BoardState(), None, revealing=True
    )
    fake.set_next_item_open.assert_called_once_with(True)
    assert fake.set_scroll_here_y.call_count == 1


def test_a_note_that_is_not_on_the_board_is_said_once_asked_and_then_let_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import board_pane

    snap = _with_notes(_note(NOTE, 4.0))
    fake, _ = _board_fake(monkeypatch)
    pane = board_pane.BoardState()
    fleet_find.choose(snap, FocusState(), NOTE_HIT, set(), pane.open_row)
    gone = _with_notes()

    _board_draw(gone, pane)

    said = _said(fake)
    assert f"{NOTE} is not on this board" in said
    # Not the task line's warning: the board was not asked for a task.
    assert not any(
        c.args[1] == f"{NOTE} is not on this board"
        for c in fake.text_colored.call_args_list
        if c.args[0] == P.warn.vec4
    )
    assert fleet_find.to_reveal(Kind.NOTE) is None
    assert fake.set_scroll_here_y.call_count == 0

    # Said while the operator stays, and nothing fires if the note comes back.
    fake.reset_mock()
    _board_draw(snap, pane)
    assert f"{NOTE} is not on this board" in _said(fake)
    assert fake.set_scroll_here_y.call_count == 0

    # Another session's board: the operator moved on, and it is not said again.
    _board_draw(snap, pane, OTHER)
    fake.reset_mock()
    _board_draw(gone, pane)
    assert f"{NOTE} is not on this board" not in _said(fake)


# -- an ended item past the 20 shown is still revealed -----------------------------


def _many_closed(count: int) -> tuple[Snapshot, str, str]:
    """
    ``count`` closed decisions and ``count`` ended commands in sess-1, each
    ended later than the one before; returns the snapshot and the oldest of each.
    """
    from pptmstr.intents import CommandWithdrawn

    store = Store()
    store.apply(
        AgentSpawned(node_id=ROOT, parent=None, task="w", model="m", started_at=0.0), now=1.0
    )
    for i in range(count):
        did = f"dq-{i:012x}"
        store.apply(DecisionRaised(ROOT, dataclasses.replace(_decision(did), asker=ROOT)), now=2.0)
        store.apply(DecisionAnswered(decision_id=did, answer="yes"), now=10.0 + i)
        cid = f"cmd-20261130T130925Z-{i:012x}"
        store.apply(
            CommandRequested(ROOT, Command(cid, ROOT, "make", "r", "e", 1.0), None, at=1.0),
            now=2.0,
        )
        store.apply(CommandWithdrawn(ROOT, cid, None, at=10.0 + i), now=10.0 + i)
    return store.snapshot(), f"dq-{0:012x}", f"cmd-20261130T130925Z-{0:012x}"


def _history_fake(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake, _ = _board_fake(monkeypatch)
    fake.tree_node_ex.return_value = True
    fake.get_frame_count.return_value = 1
    fake.get_time.return_value = 0.0
    return fake


@pytest.mark.parametrize("kind", [Kind.DECISION, Kind.COMMAND], ids=["decision", "command"])
def test_an_ended_item_older_than_the_twenty_shown_is_revealed(
    monkeypatch: pytest.MonkeyPatch, kind: Kind
) -> None:
    from pptmstr.ui import decision_view, digest_pane

    snap, oldest_dq, oldest_cmd = _many_closed(22)
    item = oldest_dq if kind is Kind.DECISION else oldest_cmd
    fake = _history_fake(monkeypatch)
    fleet_find.choose(snap, FocusState(), Hit(ROOT, kind, item, "", Field.TEXT), set(), None)

    if kind is Kind.DECISION:
        decision_view.draw_closed(snap, None, "sess-1", 40.0)
        entries = [str(c.args[0]) for c in fake.push_id.call_args_list if c.args]
        assert f"closed:{oldest_dq}" in entries and len(entries) == 21
        cut = "... 1 earlier closed decision(s) not shown"
    else:
        digest_pane.draw_ended_commands(snap, None, "sess-1")
        entries = [str(c.args[0]) for c in fake.push_id.call_args_list if c.args]
        entries = [e for e in entries if e.startswith("ended:")]
        assert f"ended:{oldest_cmd}" in entries and len(entries) == 21
        cut = "... 1 earlier ended command(s) not shown"
    drawn = [str(c.args[1]) for c in fake.text_colored.call_args_list if len(c.args) > 1]
    assert any(line.startswith(cut) for line in drawn)
    assert fake.set_scroll_here_y.call_count == 1
    assert fleet_find.to_reveal(kind) is None


def test_a_reveal_for_an_id_its_history_lacks_is_said_and_let_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import digest_pane

    snap, _, _ = _many_closed(2)
    gone = "dq-0000deadbeef"
    fake = _history_fake(monkeypatch)
    fleet_find.choose(
        snap, FocusState(), Hit(ROOT, Kind.DECISION, gone, "", Field.TEXT), set(), None
    )

    digest_pane.draw_history(snap, "sess-1", 40.0, None, None)

    assert fleet_find.to_reveal(Kind.DECISION) is None
    assert any(f"{gone} is not in this session's history" in line for line in _said(fake))
    # Nothing was opened for it, and a later draw opens nothing either.
    assert fake.set_next_item_open.call_count == 0
    fake.reset_mock()
    digest_pane.draw_history(snap, "sess-1", 40.0, None, None)
    assert fake.set_next_item_open.call_count == 0
    assert any(f"{gone} is not in this session's history" in line for line in _said(fake))

    # Another session's history: the operator has moved on.
    digest_pane.draw_history(snap, "sess-2", 40.0, None, None)
    fake.reset_mock()
    digest_pane.draw_history(snap, "sess-1", 40.0, None, None)
    assert not any("is not in this session's history" in line for line in _said(fake))


def test_a_reveal_in_a_session_with_no_history_at_all_is_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import digest_pane

    snap = _snap()
    fake = _history_fake(monkeypatch)
    hit = Hit(OTHER, Kind.COMMAND, "cmd-20261130T130925Z-00000000dead", "", Field.TEXT)
    fleet_find.choose(snap, FocusState(), hit, set(), None)

    digest_pane.draw_history(snap, "sess-2", 40.0, None, None)

    assert fleet_find.to_reveal(Kind.COMMAND) is None
    assert any("is not in this session's history" in line for line in _said(fake))


def test_a_reveal_drawn_by_another_sessions_history_is_let_go_unsaid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import digest_pane

    snap, oldest_dq, _ = _many_closed(2)
    fake = _history_fake(monkeypatch)
    fleet_find.choose(
        snap, FocusState(), Hit(ROOT, Kind.DECISION, oldest_dq, "", Field.TEXT), set(), None
    )

    digest_pane.draw_history(snap, "sess-2", 40.0, None, None)

    assert fleet_find.to_reveal(Kind.DECISION) is None
    assert not any("is not in this session's history" in line for line in _said(fake))


# -- the unread line asks for the state, with the asker named -----------------------


def test_the_unread_command_lines_hand_delivery_line_the_askers_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import command_view, digest_pane

    snap, _, _ = _many_closed(1)
    roles: list[str] = []
    real = command_view.delivery_line

    def recorded(command: Command, role: str, **kw: Any) -> Any:
        roles.append(role)
        return real(command, role, **kw)

    monkeypatch.setattr(command_view, "delivery_line", recorded)
    digest_pane.unread_command_lines(snap, "sess-1")
    assert roles and all(roles)
