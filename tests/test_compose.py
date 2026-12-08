"""
The send rule shared by the two reply composers.

Most of what is pinned here is the decision the draw makes from the two signals it
has -- the widget's submit flag and the button -- plus the draft pruning that keeps
the state from growing a key per dead session. The last section draws the composer
in a frame of a bare context, which needs no GL.
"""

from __future__ import annotations

from operator import attrgetter
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr.model import AgentState, NodeId, Snapshot
from pptmstr.transcript import Transcript
from pptmstr.ui.compose import ComposeState, wants_send
from tests.conftest import draw_through


def test_ctrl_enter_sends() -> None:
    assert wants_send(submitted=True, clicked=False, draft="ship it")


def test_button_sends() -> None:
    assert wants_send(submitted=False, clicked=True, draft="ship it")


def test_idle_frame_sends_nothing() -> None:
    """The common case: the box is being typed into and neither signal fired."""
    assert not wants_send(submitted=False, clicked=False, draft="half a th")


@pytest.mark.parametrize("draft", ["", "   ", "\n", "\n\n\n", " \t\n "])
def test_whitespace_drafts_are_not_sent(draft: str) -> None:
    """
    Enter inserts a newline in these boxes, so a draft of nothing but newlines is
    what an idle box accumulates when it is leaned on. Sending it would spend a
    session turn on no instruction.
    """
    assert not wants_send(submitted=True, clicked=True, draft=draft)


def test_prune_drops_drafts_for_vanished_nodes() -> None:
    class _Snap:
        nodes: dict[NodeId, object] = {("alive", None): object()}

    state = ComposeState(replies={("alive", None): "keep", ("gone", None): "drop"})
    state.prune(_Snap())  # type: ignore[arg-type]
    assert state.replies == {("alive", None): "keep"}


def test_awaiting_input_is_not_terminal() -> None:
    """
    The composer disables itself on ``is_terminal`` and nothing else. If
    AWAITING_INPUT ever joined that set the box would be dead in the exact state it
    exists to serve.
    """
    assert not AgentState.AWAITING_INPUT.is_terminal


# -- a session recalled from its file -----------------------------------------------


def _conversation(
    monkeypatch: pytest.MonkeyPatch, snap: Snapshot, node: NodeId
) -> tuple[Any, dict[str, MagicMock]]:
    from unittest.mock import MagicMock

    from pptmstr.ui import compose
    from tests.test_ui_text import said_by

    acts = {name: MagicMock() for name in ("send", "interrupt", "close")}
    said = said_by(
        monkeypatch,
        lambda: compose.draw_conversation(snap, ComposeState(), node, **acts),
        compose,
    )
    return said, acts


def test_a_closed_session_is_sent_to_resume_and_given_no_composer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    "session done - it can no longer be messaged" is two false things about a
    recalled session: nothing here saw it finish, and it can be messaged, by
    resuming it. The buttons under it act on a process, and there is none.
    """
    from tests.test_ui_text import CLOSED_ROOT, recalled_snapshot

    said, _ = _conversation(monkeypatch, recalled_snapshot(), CLOSED_ROOT)

    assert said.strings == ["closed — Resume… to continue"]
    assert "button" not in said.calls and "begin_disabled" not in said.calls


def test_a_session_that_finished_here_keeps_its_composers_own_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.intents import AgentFinished
    from pptmstr.store import Store
    from tests.test_ui_text import RAN_ROOT, run

    store = Store()
    run(store)
    store.apply(AgentFinished(RAN_ROOT, AgentState.DONE, ended_at=4.0), now=4.0)
    said, _ = _conversation(monkeypatch, store.snapshot(), RAN_ROOT)

    assert "session done - it can no longer be messaged" in said.strings
    assert {"interrupt", "close session"} <= set(said.strings)
    assert not said.has("closed —")


# -- the reply box, drawn ------------------------------------------------------------


@pytest.mark.parametrize("wrap", [True, False])
def test_the_reply_box_asks_this_imgui_to_wrap_a_draft_unless_told_not_to(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, wrap: bool
) -> None:
    """
    A prompt being written wraps as it will in the log once sent. Drawn in a real
    frame, so the flag is one this ImGui has and accepts on a multi-line box:
    ImGui asserts on ``word_wrap`` anywhere else. ``wrap`` is
    ``settings.wrap_inputs``, on by default, and SESSION passes it.
    """
    from pptmstr import settings
    from pptmstr.store import Store
    from pptmstr.ui import compose
    from tests import test_typeset_views as rig
    from tests.test_ui_text import RAN_ROOT, run

    store = Store()
    run(store)
    flags: list[int] = []
    real = imgui.input_text_multiline

    def boxed(label: str, value: str, size: Any, given: int = 0) -> Any:
        flags.append(given)
        return real(label, value, size, given)

    monkeypatch.setattr(imgui, "input_text_multiline", boxed)
    state = ComposeState(replies={RAN_ROOT: "glob **/*.py for its callers, " * 20})
    rig.frame(
        imgui,
        lambda: compose.draw_conversation(
            store.snapshot(),
            state,
            RAN_ROOT,
            send=lambda *_: None,
            interrupt=lambda *_: None,
            close=lambda *_: None,
            wrap=wrap,
        ),
    )
    word_wrap = int(imgui.InputTextFlags_.word_wrap)
    assert len(flags) == 1 and bool(flags[0] & word_wrap) is wrap
    assert settings.Settings().wrap_inputs is True


# -- the composer between the log's text edges ---------------------------------------

# SESSION's window width in FOCUS at each app window size, from a run of
# scripts/probe_pane_layout.py (removed; in git history at 32fb3d3) whose output went to the
# git-ignored shots/composer-margins/probe-before. These figures are recorded only here: the
# method is in notes/2026-10-16-pane-margins-and-launcher-placement.md, which gives the
# scrollback as 324-1182 at 1500x900 and no figure for 1280x800. The run had it 324-1181
# and 324-961, inside the pane's 8 px padding.
_PANE_WIDTHS = {"1500x900": 873.0, "1280x800": 653.0}

# Larger than the UI font, so the typeset log's margin is told apart from the one
# the UI font would give.
_TYPESET_SCALE = 1.25


def _composer_frames(
    im: Any,
    monkeypatch: pytest.MonkeyPatch,
    width: float,
    lines_drawn: int,
    *,
    typeset_on: bool = False,
    closed: bool = False,
) -> dict[str, Any]:
    """
    SESSION drawn as the application draws it, in a pane ``width`` wide, for a few
    frames: where the log's child and its text were, where the reply box was, and
    the right edge of every line the composer wrote. ``typeset_on`` draws the log
    in TYPESET; the caller has the seam up.
    """
    from pptmstr import app
    from pptmstr.settings import Settings
    from pptmstr.ui import compose, transcript_pane, typeset, widgets
    from pptmstr.ui.focus import OnNode
    from pptmstr.ui.transcript_pane import RenderMode
    from tests.test_session_pane_geometry import ROOT, lines, session

    if not typeset_on:
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
    state = app.AppState(store=session(lines(lines_drawn)), bridge=MagicMock(), settings=Settings())
    if closed:
        monkeypatch.setattr(widgets, "closed_line", lambda *a, **kw: "closed")
    if typeset_on:
        state.transcripts.mode = RenderMode.TYPESET
    state.frame_snap = state.store.snapshot()
    state.focus.target = OnNode(ROOT, pinned=True)
    seen: dict[str, Any] = {}
    real_scroll = transcript_pane._handle_scroll

    def handle_scroll(log: Any) -> None:
        real_scroll(log)
        window = im.internal.get_current_window()
        seen["log"] = (window.pos.x, window.pos.x + window.size.x)
        seen["text"] = (window.pos.x + window.dc.indent.x, window.content_region_rect.max.x)
        seen["bar"] = window.scrollbar_sizes.x
        seen["padding"] = window.window_padding.x

    real_box = compose.widgets.multiline_input

    def box(*args: Any, **kwargs: Any) -> Any:
        out = real_box(*args, **kwargs)
        seen["box"] = (im.get_item_rect_min().x, im.get_item_rect_max().x)
        return out

    real_compose = compose.draw_conversation

    def draw_conversation(*args: Any, **kwargs: Any) -> None:
        seen["handed"] = kwargs.get("log")
        seen["pane"] = (im.get_cursor_screen_pos().x, im.get_content_region_avail().x)
        composing.append(True)
        try:
            real_compose(*args, **kwargs)
        finally:
            composing.pop()

    # Set while the composer draws: the Spy is every module's imgui, and the log's
    # own lines are not the composer's.
    composing: list[bool] = []

    def note(text: str) -> None:
        if composing:
            seen.setdefault("lines", {})[text] = im.get_item_rect_max().x
            seen.setdefault("starts", {})[text] = im.get_item_rect_min().x

    class Spy:
        def __getattr__(self, name: str) -> Any:
            return getattr(im, name)

        def text_disabled(self, text: str) -> None:
            im.text_disabled(text)
            note(text)

        def text_colored(self, colour: Any, text: str) -> None:
            im.text_colored(colour, text)
            note(text)

    monkeypatch.setattr(transcript_pane, "_handle_scroll", handle_scroll)
    monkeypatch.setattr(compose.widgets, "multiline_input", box)
    draw_through(monkeypatch, Spy())
    monkeypatch.setattr(compose, "draw_conversation", draw_conversation)
    pane = app._panels(state)["SESSION"]
    name = f"SESSION##composer-{width}-{lines_drawn}-{typeset_on}-{closed}"
    for _ in range(4):
        typeset.pre_frame()
        im.new_frame()
        try:
            im.set_next_window_pos(im.ImVec2(10.0, 10.0))
            im.set_next_window_size(im.ImVec2(width, 500.0))
            im.begin(name)
            pane()
            im.end()
        finally:
            im.render()
    return seen


def _assert_on_the_text(seen: dict[str, Any]) -> None:
    """
    The reply box spans exactly the log's text, and SESSION handed the composer the
    edges the log's own window had.
    """
    (log_left, log_right), (text_left, text_right) = seen["log"], seen["text"]
    box_left, box_right = seen["box"]
    side = seen["padding"]
    assert text_left == log_left + side
    assert text_right == log_right - seen["bar"] - side
    assert (seen["handed"].left, seen["handed"].right) == (text_left, text_right)
    assert (box_left, box_right) == (text_left, text_right)


@pytest.mark.parametrize("size", sorted(_PANE_WIDTHS))
@pytest.mark.parametrize("lines_drawn", [3, 300], ids=["no bar", "bar"])
def test_the_reply_box_spans_the_logs_text(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, size: str, lines_drawn: int
) -> None:
    """
    The box starts where the log's text does and stops where it stops: at the
    log's margin without a bar, and that margin short of the bar with one, which
    the composer itself does not have.
    """
    from pptmstr.ui import transcript_pane

    seen = _composer_frames(imgui, monkeypatch, _PANE_WIDTHS[size], lines_drawn)
    assert bool(seen["bar"]) is (lines_drawn == 300)
    assert seen["padding"] == transcript_pane.margin_px(imgui.get_font_size())
    _assert_on_the_text(seen)


@pytest.mark.parametrize("size", sorted(_PANE_WIDTHS))
@pytest.mark.parametrize("lines_drawn", [3, 300], ids=["no bar", "bar"])
def test_the_reply_box_spans_a_typeset_logs_text_at_its_own_scale(
    seam: Any, monkeypatch: pytest.MonkeyPatch, size: str, lines_drawn: int
) -> None:
    """
    Under the seam the log's margin is set by the typeset text's size, not the UI
    font's, and the box follows the log's.
    """
    from pptmstr.ui import transcript_pane, typeset

    typeset.configure(typeset=True, faces=typeset.DEFAULT_PRESET, scale=_TYPESET_SCALE, panes={})
    seen = _composer_frames(seam, monkeypatch, _PANE_WIDTHS[size], lines_drawn, typeset_on=True)
    assert bool(seen["bar"]) is (lines_drawn == 300)
    assert seen["padding"] == transcript_pane.margin_px(typeset.body_px())
    assert seen["padding"] != transcript_pane.margin_px(seam.get_font_size())
    _assert_on_the_text(seen)


def test_with_no_log_drawn_the_composer_keeps_the_ui_fonts_margin(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A session that is not loaded draws no log, so there are no edges to hand
    over; the composer's own line keeps the UI font's margin from the pane's edge.
    """
    from pptmstr.ui import transcript_pane

    seen = _composer_frames(imgui, monkeypatch, _PANE_WIDTHS["1280x800"], 3, closed=True)
    assert "log" not in seen and seen["handed"] is None
    origin, _ = seen["pane"]
    side = transcript_pane.margin_px(imgui.get_font_size())
    assert seen["starts"]["closed"] == origin + side


@pytest.mark.parametrize("size", sorted(_PANE_WIDTHS))
def test_no_line_of_the_composer_runs_past_the_logs_text(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, size: str
) -> None:
    seen = _composer_frames(imgui, monkeypatch, _PANE_WIDTHS[size], 300)
    limit = seen["text"][1]
    hint = "interrupt stops this turn; close ends the session"
    assert hint in seen["lines"]
    assert all(right <= limit for right in seen["lines"].values()), (limit, seen["lines"])


def test_the_hint_wraps_in_a_pane_narrower_than_it(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _composer_frames(imgui, monkeypatch, 260.0, 3)
    hint = "interrupt stops this turn; close ends the session"
    assert imgui.calc_text_size(hint).x > 260.0
    assert seen["lines"][hint] <= seen["text"][1]


@pytest.mark.parametrize("pressed", ["send", "interrupt", "close session"])
def test_each_button_still_does_its_one_thing(monkeypatch, pressed: str) -> None:  # type: ignore[no-untyped-def]
    from unittest.mock import MagicMock

    from pptmstr.store import Store
    from pptmstr.ui import compose, widgets
    from tests.test_ui_text import RAN_ROOT, run

    store = Store()
    run(store)
    fake = MagicMock()
    fake.get_font_size.return_value = 16.0
    fake.get_cursor_pos_x.return_value = 8.0
    fake.get_cursor_screen_pos.return_value.x = 18.0
    fake.get_content_region_avail.return_value.x = 600.0
    fake.button.side_effect = lambda label: label == pressed
    draw_through(monkeypatch, fake)
    monkeypatch.setattr(widgets, "multiline_input", lambda label, text, *a, **k: (False, text))
    acts = {name: MagicMock() for name in ("send", "interrupt", "close")}
    state = ComposeState(replies={RAN_ROOT: "  go on  "})

    compose.draw_conversation(store.snapshot(), state, RAN_ROOT, **acts)

    called = {name for name, act in acts.items() if act.called}
    assert called == {{"send": "send", "interrupt": "interrupt", "close session": "close"}[pressed]}
    if pressed == "send":
        acts["send"].assert_called_once_with(RAN_ROOT, "go on")
        assert state.replies[RAN_ROOT] == "" and state.focus_reply
    else:
        acts[{"interrupt": "interrupt", "close session": "close"}[pressed]].assert_called_once_with(
            RAN_ROOT
        )
    fake.indent.assert_called_once_with(8.0)
    fake.unindent.assert_called_once_with(8.0)


# -- where a message sent now goes ---------------------------------------------------
#
# The line over the box is a claim about the Outbox (driver.Outbox) and the CLI:
# while a turn pptmstr's own notice opened runs, the operator's message is held
# (sb-4) and later opens a turn of its own; while any other turn runs, it joins
# that turn only if a tool call follows the hand-over, and otherwise runs as a
# turn of its own (CLI 2.1.300, the A4 "Measured again" paragraph of
# planning/2026-11-29-a-session-never-fails-silently.md).


def _session_in(monkeypatch: pytest.MonkeyPatch, state: AgentState, transcript: Transcript) -> Any:
    """Draw the composer for a live root in ``state`` writing to ``transcript``."""
    from pptmstr.intents import AgentSpawned, StateChanged
    from pptmstr.store import Store

    root: NodeId = ("live", None)
    store = Store()
    store.apply(
        AgentSpawned(
            node_id=root,
            parent=None,
            task="the task",
            model="claude-sonnet-5",
            started_at=1.0,
            cwd="/w",
            transcript=transcript,
        ),
        now=1.0,
    )
    if state is not AgentState.SPAWNING:
        store.apply(StateChanged(root, state), now=2.0)
    said, _ = _conversation(monkeypatch, store.snapshot(), root)
    return said


def _notice_turn() -> Transcript:
    """A transcript whose open turn a notice of pptmstr's opened."""
    from pptmstr.transcript import SegmentKind, Transcript

    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> the task\n")
    transcript.append(SegmentKind.OUTPUT, "done")
    transcript.end_turn()
    transcript.append(SegmentKind.NOTICE, "\nA decision you raised was answered.\n")
    transcript.append(SegmentKind.OUTPUT, "reading it")
    return transcript


def _operator_turn() -> Transcript:
    """A transcript whose open turn the operator's prompt opened."""
    from pptmstr.transcript import SegmentKind, Transcript

    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> the task\n")
    transcript.append(SegmentKind.OUTPUT, "working")
    return transcript


_JOINS = "joins this turn"
_HELD = "held until that turn ends"


@pytest.mark.parametrize(
    "state",
    sorted(
        {
            AgentState.THINKING,
            AgentState.CALLING_TOOL,
            AgentState.AWAITING_APPROVAL,
            AgentState.RUNNING_TOOL,
            AgentState.RATE_LIMITED,
            # A notice sent by ``AgentSession.notify`` moves no state, so a card
            # can still read as waiting or supervising while its turn runs.
            AgentState.AWAITING_INPUT,
            AgentState.SUPERVISING,
        },
        key=attrgetter("value"),
    ),
)
def test_during_pptmstrs_own_notice_turn_a_message_is_said_held_for_a_turn_of_its_own(
    monkeypatch: pytest.MonkeyPatch, state: AgentState
) -> None:
    """
    The Outbox holds the operator's prompt while a notice of pptmstr's is owed
    its result (sb-4), and hands it over at rest once that turn ends, where it
    opens a turn of its own. Saying it joins the running turn, or is read now,
    is the opposite of what happens.
    """
    said = _session_in(monkeypatch, state, _notice_turn())

    assert said.has(_HELD) and said.has("then gets a turn of its own")
    assert not said.has(_JOINS)
    assert not said.has("read now")
    assert not said.has("waiting for you")


@pytest.mark.parametrize("opened_by", ["operator", "nobody"])
def test_mid_turn_a_message_is_said_to_join_only_if_a_tool_call_follows(
    monkeypatch: pytest.MonkeyPatch, opened_by: str
) -> None:
    """
    Measured on CLI 2.1.300: handed during a tool call, the prompt is attached
    beside that call's result; handed during the turn's last reply, it runs as
    a turn of its own. Which one happens is not known when the message is sent,
    so the line says both, and never that it gets no turn of its own. A turn
    the CLI started on its own opens no turn in the transcript, and reads the
    same.
    """
    from pptmstr.transcript import Transcript

    transcript = _operator_turn() if opened_by == "operator" else Transcript()
    said = _session_in(monkeypatch, AgentState.THINKING, transcript)

    assert said.has(_JOINS) and said.has("otherwise")
    assert said.has("a turn of its own")
    assert not said.has("gets no turn of its own")
    assert not said.has(_HELD)


def test_a_notice_turn_that_ended_says_nothing_of_being_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcript = _notice_turn()
    transcript.end_turn()

    said = _session_in(monkeypatch, AgentState.AWAITING_INPUT, transcript)

    assert said.has("this session is waiting for you")
    assert not said.has(_HELD)


def test_a_starting_session_is_not_said_to_be_inside_a_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Before its client connects a session has no turn to join: the pool answers
    DROPPED and the text comes back to the box (``app._send``).
    """
    from pptmstr.transcript import Transcript

    said = _session_in(monkeypatch, AgentState.SPAWNING, Transcript())

    assert not said.has(_JOINS) and not said.has("tool result")
    assert said.has("comes back to the box")


def test_once_a_held_prompt_goes_its_turn_is_read_as_the_operators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The operator's prompt held behind a notice's turn opens its own turn where it
    is handed (``Transcript.hand_prompt``), not where its line was written: the
    turn's start is not the end of the line that opened it.
    """
    from pptmstr.transcript import SegmentKind

    transcript = _notice_turn()
    transcript.append(SegmentKind.NOTICE, "\nAnd a command ended.\n")
    line = transcript.append(SegmentKind.SYSTEM, "\n> and this\n")
    transcript.hold_prompt(line)
    assert transcript.turn_opened_by() is SegmentKind.NOTICE
    transcript.append(SegmentKind.OUTPUT, "read both")
    transcript.end_turn()
    transcript.hand_prompt(line)

    said = _session_in(monkeypatch, AgentState.THINKING, transcript)

    assert transcript.turn_opened_by() is SegmentKind.SYSTEM
    assert said.has(_JOINS) and not said.has(_HELD)


def test_a_notice_written_straight_after_another_still_opens_a_notices_turn() -> None:
    """
    Two notice lines with nothing between them share one segment (``append``
    coalesces by kind): the line that opened the turn is found by its last
    byte, not by a segment ending where it does.
    """
    from pptmstr.transcript import SegmentKind, Transcript

    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> the task\n")
    transcript.end_turn()
    transcript.append(SegmentKind.NOTICE, "\nfirst\n")
    transcript.end_turn()
    transcript.append(SegmentKind.NOTICE, "\nsecond\n")

    assert len([s for s in transcript.segments() if s.kind is SegmentKind.NOTICE]) == 1
    assert transcript.turn_opened_by() is SegmentKind.NOTICE
