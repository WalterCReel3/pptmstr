"""
OPEN WITH YOU: the list of what is open with the operator across the fleet, the
history of the session under the cursor, and the cut of a line to its row.

Drawing is exercised with ``imgui`` replaced by a ``MagicMock``, and with a real
context and no renderer.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr.command import Command
from pptmstr.intents import CommandApproved, CommandRequested, StateChanged
from pptmstr.model import AgentState, CommandOwed, DecisionOwed, NodeId, Snapshot
from pptmstr.store import Store
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui import board_pane, open_pane, typeset, widgets
from pptmstr.ui.focus import FocusState, Scope
from tests import test_decision_view as dv
from tests.conftest import draw_through
from tests.test_read_digest_unchanged import board_scenario

NOW = 100.0
LEAD: NodeId = dv.ROOT


def _at(snap: Snapshot, node: NodeId = LEAD) -> FocusState:
    focus = FocusState()
    focus.to_node(snap, node, scope=Scope.SESSION)
    return focus


@dataclasses.dataclass(frozen=True)
class _Line:
    text: str
    # Drawn behind the author's bar; False is the pane speaking.
    quoted: bool
    # The colour handed to ``text_colored``, or None for a line drawn without one.
    colour: object = dataclasses.field(default=None, compare=False)


def _fake(*, opened: bool = False, clicked: bool = False, width: float = 4000.0) -> MagicMock:
    """
    An imgui that measures a character as 7 pixels, in a pane ``width`` wide, with
    every triangle ``opened`` and every row button ``clicked`` or not.
    """
    fake = MagicMock()
    fake.calc_text_size.side_effect = lambda text: SimpleNamespace(x=7.0 * len(text))
    fake.get_content_region_avail.return_value = SimpleNamespace(x=width)
    fake.get_cursor_screen_pos.return_value = SimpleNamespace(x=0.0, y=0.0)
    fake.get_item_rect_max.return_value = SimpleNamespace(x=0.0, y=0.0)
    fake.get_style.return_value.item_spacing.x = 8.0
    fake.get_font_size.return_value = 13.0
    fake.get_text_line_height.return_value = 13.0
    fake.invisible_button.return_value = clicked
    fake.is_item_hovered.return_value = False
    fake.tree_node_ex.return_value = opened
    return fake


def _spoken(
    monkeypatch,
    snap: Snapshot,
    focus: FocusState | None,
    fake: MagicMock | None = None,
    *given: object,
    **callbacks: object,
) -> tuple[list[_Line], MagicMock]:
    """
    Every string the pane handed imgui, in order, each against whether it was
    drawn behind the bar and the colour it was drawn in. ``focus`` None is a
    cursor on nothing. ``given`` is the drafts and command rows handed on.

    The history section is ``fake.draw_history``, recorded and not drawn: its
    own tests draw it (``test_the_history_*``).
    """
    lines: list[_Line] = []
    inside = [False]

    def barred(real):
        def wrapper(*args: object, **kwargs: object) -> None:
            inside[0] = True
            try:
                real(*args, **kwargs)
            finally:
                inside[0] = False

        return wrapper

    def coloured(colour: object, text: object, *args: object) -> MagicMock:
        lines.append(_Line(str(text), inside[0], colour))
        return MagicMock()

    def plain(text: object, *args: object) -> MagicMock:
        lines.append(_Line(str(text), inside[0]))
        return MagicMock()

    fake = _fake() if fake is None else fake
    fake.text_colored.side_effect = coloured
    fake.text_disabled.side_effect = plain
    fake.text.side_effect = plain
    fake.text_wrapped.side_effect = plain
    draw_through(monkeypatch, fake)
    # A mocked imgui has no frame for the seam to draw in.
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
    monkeypatch.setattr(widgets, "author", barred(board_pane.author))
    monkeypatch.setattr(open_pane, "author_inline", barred(board_pane.author_inline))
    monkeypatch.setattr(open_pane, "draw_history", fake.draw_history)
    open_pane.draw(snap, FocusState() if focus is None else focus, NOW, *given, **callbacks)  # type: ignore[arg-type]
    return lines, fake


# -- the list ----------------------------------------------------------------------

ASK = "confirm the deploy"
S2: NodeId = dv.OTHER
RUNNING_REASON = "a build that is already running"


def _command(command_id: str, asker: NodeId, reason: str) -> Command:
    return Command(
        id=f"cmd-20261016T12000{command_id}Z-000000000001",
        asker=asker,
        asked="make install",
        reason=reason,
        expects="a binary",
        asked_at=1_790_000_000.0,
    )


def _reply(store: Store, node: NodeId, text: str, *, ended: bool = True, at: float = 8.0) -> None:
    """The lead's reply on its transcript, then a state change so ``seq`` moves."""
    transcript = store.snapshot().nodes[node].transcript
    transcript.append(SegmentKind.SYSTEM, "\n> go\n")
    transcript.append(SegmentKind.OUTPUT, text)
    if ended:
        transcript.end_turn()
    store.apply(
        StateChanged(node, AgentState.AWAITING_INPUT if ended else AgentState.THINKING), now=at
    )


def _fleet() -> Store:
    """
    s1: a lead whose latest reply ends on an ask (waiting since 4.0), a builder's open
    decisions (at 5.0 and 9.0) and a running command. s2: an asked command (at 7.0)
    and a lead whose reply ends "nothing".
    """
    store = dv.team()
    _reply(store, LEAD, f"Shipped.\nOpen with you: {ASK}", at=4.0)
    dv.raised(store)
    dv.raised(store, "d-2", at=9.0, question="a later one")
    running = _command("1", LEAD, RUNNING_REASON)
    store.apply(CommandRequested(LEAD, running, None, 1_790_000_001.0), now=6.0)
    store.apply(CommandApproved(running.id, "make", "/bin/sh", "/w", 600, 1_790_000_002.0), now=6.0)
    store.apply(CommandRequested(S2, _command("2", S2, "it needs /usr/local"), None, 1.0), now=7.0)
    _reply(store, S2, "All done.\nOpen with you: nothing.")
    return store


def test_the_list_is_every_open_decision_asked_command_and_ask_grouped_by_session() -> None:
    snap = _fleet().snapshot()
    assert [c.state.value for c in snap.commands.values()] == ["running", "asked"]
    items = open_pane.OpenRows().items(snap)

    # Oldest first within a session, and the session with the oldest item first: s2's
    # command (7.0) is older than s1's later decision (9.0) and still comes after it.
    assert [(i.session, i.said) for i in items] == [
        ("s1", ASK),
        ("s1", dv.QUESTION),
        ("s1", "a later one"),
        ("s2", "it needs /usr/local"),
    ]
    assert [type(i.opens) for i in items] == [type(None), DecisionOwed, DecisionOwed, CommandOwed]
    assert RUNNING_REASON not in [i.said for i in items]


@pytest.mark.parametrize(
    "closing",
    [
        "Open with you: Nothing!",
        "all done, and no such line",
        "OPEN WITH YOU:   ",
        "**Open with you:** nothing",
    ],
)
def test_an_ask_closes_with_the_leads_next_finished_reply_and_not_before(closing: str) -> None:
    store = _fleet()
    rows = open_pane.OpenRows()
    assert ASK in [i.said for i in rows.items(store.snapshot())]

    # A turn being written is not read: the finished reply is still the last one.
    _reply(store, LEAD, closing, ended=False)
    assert [i.said for i in rows.items(store.snapshot()) if i.opens is None] == [ASK]

    # The turn ends without writing a byte, and the ask is what its reply left.
    store.snapshot().nodes[LEAD].transcript.end_turn()
    store.apply(StateChanged(LEAD, AgentState.AWAITING_INPUT), now=9.0)
    assert [i.said for i in rows.items(store.snapshot()) if i.opens is None] == []


def test_an_ask_keeps_its_age_while_its_words_stay_the_same() -> None:
    store = _fleet()
    rows = open_pane.OpenRows()
    first = [i.since for i in rows.items(store.snapshot()) if i.opens is None]
    store.apply(StateChanged(LEAD, AgentState.THINKING), now=19.0)
    _reply(store, LEAD, f"More work.\nOpen with you: {ASK}", at=20.0)
    assert [i.since for i in rows.items(store.snapshot()) if i.opens is None] == first
    store.apply(StateChanged(LEAD, AgentState.THINKING), now=29.0)
    _reply(store, LEAD, "Open with you: something else", at=30.0)
    assert [i.since for i in rows.items(store.snapshot()) if i.opens is None] == [30.0]


def test_markdown_emphasis_around_the_ask_is_not_part_of_it() -> None:
    assert open_pane.open_ask("**Open with you:** confirm it") == "confirm it"
    assert open_pane.open_ask("**Open with you: confirm it**") == "confirm it"
    assert open_pane.open_ask("`Open with you:` `nothing`") == ""


def test_a_lead_whose_transcript_has_not_moved_is_not_read_again(monkeypatch) -> None:
    store = _fleet()
    reads: list[Transcript] = []
    real = Transcript.turn_prose
    monkeypatch.setattr(
        Transcript, "turn_prose", lambda t, **kw: (reads.append(t), real(t, **kw))[1]
    )
    rows = open_pane.OpenRows()
    rows.items(store.snapshot())
    assert len(reads) == 2, "each lead, once"

    store.apply(StateChanged(dv.BUILDER, AgentState.AWAITING_INPUT), now=9.0)
    rows.items(store.snapshot())
    assert len(reads) == 2, "the fleet moved and no lead's transcript did"


def test_the_list_is_rebuilt_when_the_snapshot_moves_and_not_when_it_has_not(monkeypatch) -> None:
    store = _fleet()
    built: list[Snapshot] = []
    real = open_pane.OpenRows._build
    monkeypatch.setattr(
        open_pane.OpenRows, "_build", lambda self, snap: (built.append(snap), real(self, snap))[1]
    )
    rows = open_pane.OpenRows()
    snap = store.snapshot()
    first = rows.items(snap)
    assert rows.items(snap) is first and rows.items(store.snapshot()) is first
    assert len(built) == 1

    store.apply(StateChanged(dv.BUILDER, AgentState.AWAITING_INPUT), now=9.0)
    rows.items(store.snapshot())
    assert len(built) == 2


def test_choosing_a_row_points_the_cursor_as_its_kind_does(monkeypatch) -> None:
    snap = _fleet().snapshot()
    focus = _at(snap)
    opened: list[str] = []
    obligations, nodes = MagicMock(), MagicMock()
    monkeypatch.setattr(FocusState, "to_obligation", obligations)
    monkeypatch.setattr(FocusState, "to_node", nodes)

    _spoken(
        monkeypatch,
        snap,
        focus,
        _fake(clicked=True),
        obligation_opened=lambda: opened.append("detail"),
        conversation_opened=lambda: opened.append("conversation"),
    )

    assert [type(c.args[0]) for c in obligations.call_args_list] == [
        DecisionOwed,
        DecisionOwed,
        CommandOwed,
    ]
    nodes.assert_called_once_with(snap, ("s1", None), scope=Scope.SESSION)
    assert sorted(opened) == ["conversation", "detail", "detail", "detail"]


def test_a_frame_of_the_pane_completes_in_a_real_context() -> None:
    """
    No fake: a Dear ImGui context with no renderer, so every call the pane makes
    exists and balances -- a begin without its end is an assertion here.
    """
    from imgui_bundle import imgui

    snap = _fleet().snapshot()
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1280.0, 900.0)
        io.delta_time = 1.0 / 60.0
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        for _ in range(3):
            imgui.new_frame()
            imgui.begin("OPEN WITH YOU")
            open_pane.draw(snap, _at(snap), NOW)
            imgui.end()
            imgui.end_frame()
    finally:
        imgui.destroy_context(context)


def _seven(text: str) -> float:
    return 7.0 * len(text)


@pytest.mark.parametrize("width", [200.0, 420.0, 900.0, 4000.0])
def test_a_row_fits_its_width_and_a_quoted_run_is_never_squeezed_out(width: float) -> None:
    """
    The row is one line at any width: the parts cut to fit, gutters and gaps
    counted. A pane's run longer than the row leaves the quoted run its floor,
    which is what an incident's attribution did to its subject in a narrow dock.
    """
    parts = (
        open_pane.Part("[builder to lead, says: run, about t8] " * 2),
        open_pane.Part("tests/test_parse.py was written outside t8's files", quoted=True),
        open_pane.Part("you:"),
        open_pane.Part("keep it", quoted=True),
    )
    texts = open_pane.fit(parts, width, _seven, spacing=8.0, gutter=13.0)

    used = sum(_seven(t) for t in texts) + 8.0 * 3 + 13.0 * 2
    assert used <= width
    room = width - 8.0 * 3 - 13.0 * 2
    for text, part in zip(texts, parts, strict=True):
        if part.quoted and text != part.text:
            assert _seven(text) >= room * open_pane.QUOTED_SHARE / 2 - 7.0, text
    # A short run of the pane's is not given up to a long one beside it.
    assert texts[2] == "you:"
    if width >= 4000.0:
        assert texts == tuple(p.text.strip() for p in parts)


def test_a_row_with_room_is_drawn_whole() -> None:
    parts = (open_pane.Part("lead, 5s ago:"), open_pane.Part("q\nd5", quoted=True))
    assert open_pane.fit(parts, 4000.0, _seven, spacing=8.0, gutter=13.0) == (
        "lead, 5s ago:",
        "q d5",
    )


def test_what_a_short_run_does_not_use_goes_to_the_long_one_beside_it() -> None:
    """
    Two runs of the pane's, the long one first: the long one is cut to all the
    room the short one leaves, not to half the room.
    """
    parts = (
        open_pane.Part("x" * 200),
        open_pane.Part("you:"),
        open_pane.Part("y" * 200, quoted=True),
    )
    width = 420.0
    texts = open_pane.fit(parts, width, _seven, spacing=8.0, gutter=13.0)

    room = width - 8.0 * 2 - 13.0
    own_room = room * (1 - open_pane.QUOTED_SHARE)
    assert texts[1] == "you:"
    assert _seven(texts[0]) > own_room - _seven("you:") - 7.0


@pytest.mark.parametrize("on", [False, True])
def test_with_open_typeset_the_panes_own_words_are_set_by_the_seam_and_quoted_runs_are_not(
    monkeypatch: pytest.MonkeyPatch, on: bool
) -> None:
    fake, seam = _fake(), MagicMock()
    draw_through(monkeypatch, fake)
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: on and pane is typeset.Pane.OPEN)
    for name in ("label", "plain", "font"):
        monkeypatch.setattr(typeset, name, getattr(seam, name))
    monkeypatch.setattr(open_pane, "author_inline", seam.author_inline)
    for snap in (_fleet().snapshot(), Store().snapshot()):
        open_pane.draw(snap, FocusState(), NOW)

    own = [c.args[1] for c in fake.text_colored.call_args_list]
    labels = [c.args[0] for c in seam.label.call_args_list]
    assert ("session" in labels, "session" in own) == (on, not on)
    nothing = "nothing is open with you"
    plains = [c.args[2] for c in seam.plain.call_args_list]
    assert (plains == [nothing], nothing in own) == (on, not on)
    assert ASK in [c.args[0] for c in seam.author_inline.call_args_list]
    assert not [text for text in labels + own if ASK in text]


def test_a_row_is_cut_again_only_when_its_inputs_move(monkeypatch: pytest.MonkeyPatch) -> None:
    fake, seam = _fake(width=300.0), MagicMock()
    draw_through(monkeypatch, fake)
    monkeypatch.setattr(open_pane, "author_inline", MagicMock())
    monkeypatch.setattr(open_pane, "typeset", seam)
    rows = open_pane.OpenRows()
    parts = (open_pane.Part("lead, 5s ago:"), open_pane.Part("q " * 80, quoted=True))

    def measured(on: bool = True) -> int:
        before, rows.drawn = fake.calc_text_size.call_count, 0
        open_pane._line(parts, board_pane.Tone.PROSE, rows, on)
        return int(fake.calc_text_size.call_count - before)

    assert (measured() > 0, measured(), seam.font.called) == (True, 0, True)
    fake.get_content_region_avail.return_value = SimpleNamespace(x=200.0)
    assert (measured() > 0, measured()) == (True, 0)
    seam.gate.epoch.return_value = 1
    assert (measured() > 0, measured(False) > 0, len(rows.fits)) == (True, True, 1)


# -- the history: closed decisions and ended commands ------------------------------
#
# Drawn with
# ``test_decision_view.Screen``, the recording imgui those bodies are tested under,
# installed in this module as well.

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


def test_the_history_is_the_last_section_and_is_handed_the_inboxs_own_state(monkeypatch) -> None:
    """
    Inside the pane's child, after the list, with the drafts and the command rows
    the pane was handed -- the inbox's, so a draft discarded here is the one its
    row held.
    """
    from pptmstr.ui.decision_view import DecisionState

    snap, root = board_scenario()
    drafts, commands = DecisionState(), MagicMock()
    _, fake = _spoken(monkeypatch, snap, _at(snap, root), _fake(), drafts, commands)

    fake.draw_history.assert_called_once()
    handed = fake.draw_history.call_args.args
    assert handed[:3] == (snap, root[0], NOW)
    assert handed[3] is drafts and handed[4] is commands
    order = [name for name, *_ in fake.mock_calls]
    assert order.index("begin_child") < order.index("draw_history") < order.index("end_child")


def test_the_history_is_drawn_for_any_session_under_the_cursor_and_not_for_none(
    monkeypatch,
) -> None:
    """
    A session that is not a team can ask for a decision and a command, so its
    history is drawn all the same. A cursor on nothing has no session.
    """
    from pptmstr.intents import AgentSpawned, DecisionAnswered

    store = Store()
    solo: NodeId = ("solo", None)
    store.apply(AgentSpawned(solo, None, task="t", model="m", started_at=0.0))
    dv.raised(store, asker=solo, blocks=())
    store.apply(DecisionAnswered("d-1", "yes"), now=9.0)
    snap = store.snapshot()
    assert not board_pane.has_board(snap, "solo") and snap.decisions["d-1"].session_id == "solo"

    _, fake = _spoken(monkeypatch, snap, _at(snap, solo))
    assert fake.draw_history.call_args.args[:3] == (snap, "solo", NOW)

    _, fake = _spoken(monkeypatch, snap, None)
    fake.draw_history.assert_not_called()


def test_the_history_shows_a_sessions_closed_decision_and_ended_command_and_copies_each(
    monkeypatch,
) -> None:
    from pptmstr.ui import command_view, decision_view
    from pptmstr.ui.decision_view import DecisionState
    from tests import test_decision_view as dv

    snap = _history_store().snapshot()
    shut = _screen(monkeypatch)
    open_pane.draw_history(snap, "s1", 70.0, DecisionState(), None)
    nodes = [line.text for line in shut.said if line.how == "node"]
    assert decision_view.closed_heading(1) in nodes
    assert open_pane.ended_heading(1) in nodes
    assert shut.clipboard == []
    assert "----" in [line.text for line in shut.said if line.how == "rule"]

    screen = _screen(monkeypatch, press=frozenset({decision_view.COPY}))
    open_pane.draw_history(snap, "s1", 70.0, DecisionState(), None)
    (decision,) = decision_view.closed(snap, "s1")
    (command,) = open_pane.ended_commands(snap, "s1")
    assert "\n".join(decision_view.closed_text(snap, decision, 70.0)) in screen.clipboard
    assert "\n".join(command_view.command_text(command, "builder")) in screen.clipboard
    assert dv.QUESTION in screen.quoted()


def test_a_draft_its_decision_outlived_is_discarded_from_the_history(monkeypatch) -> None:
    from pptmstr.ui import decision_view
    from pptmstr.ui.decision_view import DecisionState

    snap = _history_store(withdrawn=True).snapshot()
    state = DecisionState(drafts={"d-1": "half an answer"})

    screen = _screen(monkeypatch, press=frozenset({"copy draft"}))
    open_pane.draw_history(snap, "s1", 70.0, state, None)
    assert decision_view.WITHDRAWN_DRAFT in screen.own()
    assert screen.clipboard == ["half an answer"]
    assert state.drafts == {"d-1": "half an answer"}

    _screen(monkeypatch, press=frozenset({"discard draft"}))
    open_pane.draw_history(snap, "s1", 70.0, state, None)
    assert state.drafts == {}


def test_a_session_with_no_history_gets_no_history_section(monkeypatch) -> None:
    from pptmstr.ui.decision_view import DecisionState
    from tests import test_decision_view as dv

    snap = dv.team().snapshot()
    screen = _screen(monkeypatch)
    open_pane.draw_history(snap, "s1", 70.0, DecisionState(), None)
    assert screen.said == []
    screen.imgui.push_id.assert_not_called()


def test_each_sessions_history_keeps_its_own_open_state(monkeypatch) -> None:
    """Under an id of the session's."""
    from pptmstr.ui.decision_view import DecisionState

    snap = _history_store().snapshot()
    screen = _screen(monkeypatch)
    open_pane.draw_history(snap, "s1", 70.0, DecisionState(), None)
    screen.imgui.push_id.assert_any_call("history-s1")
