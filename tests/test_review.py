"""
The keyboard shortcuts, and when a key is not one.

The hazard these hold in place: a text box is removed from under the operator
typing in it, the queue's cursor lands on the next row, and the next letter of
the sentence is read as that row's shortcut. Most of this file drives real Dear
ImGui frames -- a context with a display size and no backend, so nothing is
rendered -- in the order ``app.begin_frame`` runs them: settle the cursor, read
the keys, draw the inbox. A recording imgui cannot show this, because the defect
is in what the widget library does with the keyboard on the frame after a widget
stops being drawn.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from pptmstr.bridge import Decision as GateDecision
from pptmstr.gate.tools import connector
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    ApprovalRequested,
    ApprovalResolved,
    ConnectorCallEnded,
    ConnectorsPolled,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionWithdrawn,
    StateChanged,
)
from pptmstr.model import (
    AgentState,
    ApprovalNeeded,
    ConnectorCall,
    ConnectorReading,
    Decision,
    NodeId,
    PendingApproval,
    QuestionPending,
    Standing,
)
from pptmstr.store import Store
from pptmstr.ui import decision_view, inbox, review, widgets
from pptmstr.ui.compose import ComposeState
from pptmstr.ui.focus import FocusState, OnObligation
from tests.conftest import draw_through

ROOT: NodeId = ("s1", None)
BUILDER: NodeId = ("s1", "agent-b")
OTHER: NodeId = ("s2", None)

ANSWER = "##answer"
REASON = "##reason"
REPLY = "##reply"
EDIT = "##edit"


# -- the rule, with no imgui ----------------------------------------------------------


def test_keys_are_shortcuts_until_a_text_box_has_had_the_keyboard() -> None:
    hold = review.Hold()
    assert hold.step(text_input=False, gesture=False)
    assert not hold.held


def test_a_text_box_going_away_on_its_own_leaves_the_keys_held() -> None:
    hold = review.Hold()
    assert not hold.step(text_input=True, gesture=False)
    assert not hold.held, "typing in a box is not a hold the operator needs explained"
    for _ in range(600):
        assert not hold.step(text_input=False, gesture=False)
        assert hold.held


@pytest.mark.parametrize("frames_held", [0, 1, 30])
def test_escape_or_a_click_ends_the_hold_and_that_frame_acts_on_nothing(frames_held: int) -> None:
    hold = review.Hold()
    hold.step(text_input=True, gesture=False)
    for _ in range(frames_held):
        hold.step(text_input=False, gesture=False)

    assert not hold.step(text_input=False, gesture=True)
    assert not hold.held
    assert hold.step(text_input=False, gesture=False)


def test_leaving_a_box_by_escape_or_a_click_does_not_hold_the_keys() -> None:
    hold = review.Hold()
    hold.step(text_input=True, gesture=False)
    hold.step(text_input=True, gesture=True)

    assert not hold.step(text_input=False, gesture=False)
    assert not hold.held
    assert hold.step(text_input=False, gesture=False)


def test_a_click_inside_a_box_that_stays_is_not_what_ends_the_typing() -> None:
    """
    The caret is placed with the mouse and the sentence goes on. The box is then
    removed: the click was not the operator leaving.
    """
    hold = review.Hold()
    hold.step(text_input=True, gesture=True)
    hold.step(text_input=True, gesture=False)

    assert not hold.step(text_input=False, gesture=False)
    assert hold.held


def test_typing_again_after_a_hold_ended_holds_again() -> None:
    hold = review.Hold()
    hold.step(text_input=True, gesture=False)
    hold.step(text_input=False, gesture=True)
    assert hold.step(text_input=False, gesture=False)

    hold.step(text_input=True, gesture=False)
    assert not hold.step(text_input=False, gesture=False)
    assert hold.held


def test_the_hold_keeps_what_its_last_step_answered_for_the_other_reader_of_keys() -> None:
    """
    ``app._handle_keys`` reads ``free`` after ``handle_keys`` has stepped, to
    decide the layout keys. The frame that matters is the one that ends a hold:
    ``typing`` is False after it, as it is on a frame nothing was typed before,
    and the keys of the first act on nothing where the keys of the second do.
    """
    hold = review.Hold()
    assert hold.free, "before any step, nothing has been typed"
    said = []
    for text_input, gesture in [(False, False), (True, False), (False, False), (False, True)]:
        answer = hold.step(text_input=text_input, gesture=gesture)
        assert hold.free is answer
        said.append(answer)
    assert said == [True, False, False, False]
    assert not hold.typing and not hold.free, "the frame that ended the hold acted on nothing"

    assert hold.step(text_input=False, gesture=False) and hold.free


# -- Dear ImGui itself ----------------------------------------------------------------


def _decision(did: str = "d-1") -> Decision:
    return Decision(
        id=did,
        asker=BUILDER,
        question="force-push the release tag?",
        blocks=(),
        if_unanswered="the release waits",
        evidence="the tag is public",
        recommendation="do not",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=5.0,
    )


def _parked(pid: str, node: NodeId, at: float) -> ApprovalRequested:
    return ApprovalRequested(
        node,
        PendingApproval(
            id=pid,
            node=node,
            tool_name="Bash",
            tool_use_id=f"tu-{pid}",
            raw_args={"command": "git push --force"},
            summary="Bash  git push --force",
            requested_at=at,
        ),
    )


def _team() -> Store:
    store = Store()
    for node, parent, kind in ((ROOT, None, None), (BUILDER, ROOT, "builder"), (OTHER, None, None)):
        store.apply(
            AgentSpawned(
                node_id=node,
                parent=parent,
                task="rotate the signing key",
                model="claude-opus-5",
                started_at=0.0,
                agent_type=kind,
            ),
            now=1.0,
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store


class _Frames:
    """
    The frame loop's first three steps and the inbox, against a real context.

    ``at`` is where each text box and button was last drawn, so a test clicks the
    widget and not a coordinate.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, store: Store) -> None:
        self.store = store
        self.focus = FocusState()
        self.review = review.ReviewState()
        self.compose = ComposeState()
        self.decisions = decision_view.DecisionState()
        self.bridge = MagicMock()
        self.actions = MagicMock()
        self.at: dict[str, tuple[float, float]] = {}
        # What the inbox said in its own voice on the last frame drawn.
        self.said: list[str] = []
        self._monkeypatch = monkeypatch

    def __enter__(self) -> _Frames:
        self._context = imgui.create_context()
        self.io = imgui.get_io()
        self.io.display_size = imgui.ImVec2(1280.0, 900.0)
        self.io.delta_time = 1.0 / 60.0
        self.io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        self.io.set_ini_filename("")
        self.io.add_focus_event(True)
        at, said = self.at, self.said

        def note(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            at[label] = ((low.x + high.x) / 2.0, (low.y + high.y) / 2.0)

        def noting(real: Callable[..., object]) -> Callable[..., object]:
            def call(label: str, *args: object, **kwargs: object) -> object:
                result = real(label, *args, **kwargs)
                note(label)
                return result

            return call

        class Noting:
            def __getattr__(self, name: str) -> object:
                return getattr(imgui, name)

            input_text_with_hint = staticmethod(noting(imgui.input_text_with_hint))
            button = staticmethod(noting(imgui.button))

            @staticmethod
            def text_colored(colour: object, text: str) -> None:
                said.append(text)
                imgui.text_colored(colour, text)  # type: ignore[arg-type]

            @staticmethod
            def text_disabled(text: str) -> None:
                said.append(text)
                imgui.text_disabled(text)

        draw_through(self._monkeypatch, Noting())
        self._monkeypatch.setattr(inbox, "multiline_input", noting(inbox.multiline_input))
        self._monkeypatch.setattr(widgets, "multiline_input", noting(widgets.multiline_input))
        self._monkeypatch.setattr(
            decision_view, "multiline_input", noting(decision_view.multiline_input)
        )
        return self

    def __exit__(self, *exc: object) -> None:
        imgui.destroy_context(self._context)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            snap = self.store.snapshot()
            self.said.clear()
            imgui.new_frame()
            self.focus.settle(snap)
            review.handle_keys(snap, self.focus, self.review, self.bridge)
            imgui.set_next_window_pos(imgui.ImVec2(0.0, 0.0))
            imgui.set_next_window_size(imgui.ImVec2(1200.0, 880.0))
            imgui.begin("needs you")
            inbox.draw(
                snap,
                self.focus,
                self.review,
                self.compose,
                self.bridge,
                self.actions,
                50.0,
                decisions=self.decisions,
            )
            imgui.end()
            imgui.end_frame()

    def click(self, label: str) -> None:
        x, y = self.at[label]
        self.io.add_mouse_pos_event(x, y)
        self.frame(2)
        self.io.add_mouse_button_event(0, True)
        self.frame()
        self.io.add_mouse_button_event(0, False)
        self.frame(2)

    def type(self, text: str) -> None:
        self.io.add_input_characters_utf8(text)
        self.frame(2)

    def key(self, key: imgui.Key, char: str = "", *, shift: bool = False) -> None:
        """One key going down and up, with the character a keyboard sends beside it."""
        if shift:
            self.io.add_key_event(imgui.Key.mod_shift, True)
        self.io.add_key_event(key, True)
        if char:
            self.io.add_input_characters_utf8(char)
        self.frame()
        self.io.add_key_event(key, False)
        if shift:
            self.io.add_key_event(imgui.Key.mod_shift, False)
        self.frame()

    def on(self) -> str | None:
        return self.focus.target.key if isinstance(self.focus.target, OnObligation) else None

    def approved(self) -> list[str]:
        return [call.args[0] for call in self.bridge.resolve.call_args_list]


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Frames]:
    """A decision from the builder, then two calls parked by another session."""
    store = _team()
    store.apply(DecisionRaised(BUILDER, _decision()), now=5.0)
    store.apply(_parked("p1", OTHER, 6.0), now=6.0)
    store.apply(_parked("p2", OTHER, 7.0), now=7.0)
    with _Frames(monkeypatch, store) as real:
        real.frame(3)
        yield real


def _withdrawn(store: Store) -> None:
    store.apply(DecisionWithdrawn(BUILDER, "d-1"), now=40.0)


def _answered(store: Store) -> None:
    store.apply(DecisionAnswered("d-1", "no"), now=40.0)


def _dismissed(store: Store) -> None:
    store.apply(DecisionDismissed("d-1"), now=40.0)


ENDINGS = {"withdrawn": _withdrawn, "answered": _answered, "dismissed": _dismissed}


def test_the_harness_presses_keys_the_shortcuts_can_see(frames: _Frames) -> None:
    """Without this every 'nothing was approved' below could be a key never sent."""
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame()
    assert frames.on() == "approval:p1"

    frames.key(imgui.Key.a, "a")

    assert frames.approved() == ["p1"]


@pytest.mark.parametrize("ending", sorted(ENDINGS))
@pytest.mark.parametrize("shift", [False, True])
def test_a_decision_ending_under_the_typist_does_not_turn_the_next_letter_into_an_approval(
    frames: _Frames, ending: str, shift: bool
) -> None:
    frames.click(ANSWER)
    frames.type("yes, but not on m")
    assert frames.decisions.drafts["d-1"] == "yes, but not on m"
    assert frames.on() == "decision:d-1"

    ENDINGS[ending](frames.store)
    frames.frame()
    assert frames.on() == "approval:p1", "the cursor did land on a parked call"

    for _ in range(4):
        frames.key(imgui.Key.a, "A" if shift else "a", shift=shift)
    frames.key(imgui.Key.e, "e")
    frames.key(imgui.Key.r, "r")
    frames.key(imgui.Key.j, "j")

    assert frames.bridge.mock_calls == []
    assert frames.review.editing is None and not frames.review.focus_reason
    assert frames.on() == "approval:p1"
    assert frames.review.hold.held


def test_the_keys_stay_held_however_long_the_operator_waits(frames: _Frames) -> None:
    frames.click(ANSWER)
    frames.type("yes")
    _withdrawn(frames.store)

    frames.frame(600)
    frames.key(imgui.Key.a, "a")

    assert frames.approved() == []


def test_escape_gives_the_keys_back_and_is_not_itself_read_as_a_shortcut(
    frames: _Frames,
) -> None:
    """
    The cursor was moved to a call whose arguments are part-edited. The Escape
    that ends the hold must not also be the Escape that throws that edit away.
    """
    frames.click(ANSWER)
    frames.type("yes")
    frames.review.edits["p1"] = '{"command": "git push"}'
    _withdrawn(frames.store)
    frames.frame(2)

    frames.key(imgui.Key.escape)

    assert not frames.review.hold.held
    assert frames.review.edits == {"p1": '{"command": "git push"}'}
    assert frames.approved() == []

    frames.review.edits.clear()
    frames.key(imgui.Key.a, "a")
    assert frames.approved() == ["p1"]


def test_a_click_gives_the_keys_back(frames: _Frames) -> None:
    frames.click(ANSWER)
    frames.type("yes")
    _withdrawn(frames.store)
    frames.frame(2)
    frames.key(imgui.Key.a, "a")
    assert frames.approved() == []

    frames.io.add_mouse_pos_event(1100.0, 860.0)
    frames.frame()
    frames.io.add_mouse_button_event(0, True)
    frames.frame()
    frames.io.add_mouse_button_event(0, False)
    frames.frame()

    frames.key(imgui.Key.a, "a")
    assert frames.approved() == ["p1"]


def test_a_rejection_reason_whose_call_is_settled_elsewhere_does_not_approve_the_next_call(
    frames: _Frames,
) -> None:
    """
    The same event from the other side: the box is an approval's, and the row goes
    because its agent's call was settled without the operator.
    """
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)
    frames.click(REASON)
    frames.type("not on m")
    assert frames.review.reasons["p1"] == "not on m"

    frames.store.apply(ApprovalResolved(OTHER, "p1", approved=False), now=40.0)
    frames.frame()
    assert frames.on() == "approval:p2"

    frames.key(imgui.Key.a, "a")
    frames.key(imgui.Key.a, "A", shift=True)

    assert frames.approved() == []


def test_an_argument_editor_whose_call_is_settled_elsewhere_does_not_approve_the_next_call(
    frames: _Frames,
) -> None:
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)
    frames.key(imgui.Key.e, "e")
    frames.frame(2)
    frames.click(EDIT)
    frames.type(" ")

    frames.store.apply(ApprovalResolved(OTHER, "p1", approved=False), now=40.0)
    frames.frame()
    assert frames.on() == "approval:p2"

    frames.key(imgui.Key.a, "a")

    assert frames.approved() == []


def test_a_reply_box_whose_session_ends_does_not_approve_the_next_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _team()
    store.apply(StateChanged(ROOT, AgentState.AWAITING_INPUT), now=5.0)
    store.apply(_parked("p1", OTHER, 6.0), now=6.0)
    with _Frames(monkeypatch, store) as frames:
        frames.frame(3)
        assert isinstance(frames.focus.obligation(store.snapshot()), QuestionPending)
        frames.click(REPLY)
        frames.type("carry on, but")

        store.apply(AgentFinished(ROOT, AgentState.CANCELLED, ended_at=40.0), now=40.0)
        frames.frame()
        assert isinstance(frames.focus.obligation(store.snapshot()), ApprovalNeeded)

        frames.key(imgui.Key.a, "a")

        assert frames.approved() == []


def test_leaving_a_box_with_escape_leaves_the_shortcuts_working(frames: _Frames) -> None:
    """The rule must not cost a gesture the operator has already made."""
    frames.click(ANSWER)
    frames.type("yes")
    frames.key(imgui.Key.escape)
    assert not frames.review.hold.held

    frames.key(imgui.Key.j, "j")
    assert frames.on() == "approval:p1"
    frames.key(imgui.Key.a, "a")
    assert frames.approved() == ["p1"]


def test_leaving_a_box_by_clicking_another_row_leaves_the_shortcuts_working(
    frames: _Frames,
) -> None:
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)
    frames.click(REASON)
    frames.type("no")

    frames.click("edit")
    assert frames.review.editing == "p1"
    frames.key(imgui.Key.escape)
    assert frames.review.editing is None

    frames.key(imgui.Key.a, "a")
    assert frames.approved() == ["p1"]


def test_typing_into_a_box_that_is_still_there_is_never_a_shortcut(frames: _Frames) -> None:
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)
    frames.click(REASON)

    frames.key(imgui.Key.a, "a")
    frames.key(imgui.Key.j, "j")

    assert frames.review.reasons["p1"] == "aj"
    assert frames.approved() == [] and frames.on() == "approval:p1"


@pytest.mark.parametrize("frames_between", [0, 1, 2, 5])
@pytest.mark.parametrize("opener", ["r", "e"])
def test_the_key_that_opens_a_box_holds_the_keys_before_the_box_has_the_keyboard(
    frames: _Frames, frames_between: int, opener: str
) -> None:
    """
    ``r`` asks for the reason box and Dear ImGui hands it the keyboard a frame
    later; ``e`` opens the argument editor, which is never handed it at all. A
    reason or an edit beginning with ``a``, typed straight after, lands on
    frames where no text box has the keyboard -- and approved the call being
    rejected. The hold begins at the keypress.
    """
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)
    assert frames.on() == "approval:p1"
    key = {"r": imgui.Key.r, "e": imgui.Key.e}[opener]

    frames.io.add_key_event(key, True)
    frames.io.add_input_characters_utf8(opener)
    frames.frame()
    frames.io.add_key_event(key, False)
    frames.frame(frames_between)
    frames.io.add_key_event(imgui.Key.a, True)
    frames.io.add_input_characters_utf8("a")
    frames.frame()
    frames.io.add_key_event(imgui.Key.a, False)
    frames.frame(2)
    frames.key(imgui.Key.a, "A", shift=True)

    assert frames.approved() == []
    assert frames.on() == "approval:p1"


def test_r_and_a_arriving_in_one_frame_open_the_reason_and_approve_nothing(
    frames: _Frames,
) -> None:
    """Two key events can share a frame; the one that opens a box wins it."""
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)

    frames.io.add_key_event(imgui.Key.r, True)
    frames.io.add_key_event(imgui.Key.a, True)
    frames.frame()
    frames.io.add_key_event(imgui.Key.r, False)
    frames.io.add_key_event(imgui.Key.a, False)
    frames.frame(3)

    assert frames.approved() == []


def test_after_r_the_reason_box_takes_the_typing_and_escape_gives_the_keys_back(
    frames: _Frames,
) -> None:
    """
    The other half: a hold that began at ``r`` is an ordinary one. The box gets
    the letters, Escape ends it, and the shortcuts answer again.
    """
    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)

    frames.key(imgui.Key.r, "r")
    frames.frame(2)
    frames.type("ab")
    assert frames.review.reasons.get("p1") == "ab" and frames.approved() == []

    frames.key(imgui.Key.escape)
    frames.key(imgui.Key.a, "a")
    assert frames.approved() == ["p1"]


def test_keyboard_navigation_is_off_in_a_context_configured_as_the_applications_is(
    frames: _Frames,
) -> None:
    """
    With ``NavEnableKeyboard`` on, ``want_capture_keyboard`` is true whenever a
    window has focus, so no shortcut here would ever act; and Space or Enter
    would press the button under the navigation cursor, which is a second way
    for a typed key to approve that ``Hold`` does not cover.

    The application's context is configured by ``hello_imgui``'s
    ``setup_imgui_config`` callback and by nothing of its own, so this runs the
    installed default of that callback on the context the keys are then pressed
    in, and pins that nothing in the application replaces the callback or sets
    the flag. What it does not do is read the flag off a running application.
    """
    import pptmstr

    hello_imgui.imgui_default_settings.setup_default_imgui_config()
    assert not frames.io.config_flags & imgui.ConfigFlags_.nav_enable_keyboard
    sources = Path(pptmstr.__file__).parent.rglob("*.py")
    for source in sources:
        text = source.read_text(encoding="utf-8")
        assert "nav_enable_keyboard" not in text, source
        assert "setup_imgui_config" not in text, source

    frames.focus.move(frames.store.snapshot(), 1)
    frames.frame(2)
    frames.click(REASON)
    frames.key(imgui.Key.escape)
    for key in (imgui.Key.space, imgui.Key.enter, imgui.Key.tab):
        frames.key(key)

    assert frames.approved() == []


# -- what the header says the keys do -------------------------------------------------


def test_the_header_says_the_keys_are_off_for_as_long_as_they_are(frames: _Frames) -> None:
    frames.click(ANSWER)
    frames.type("yes")
    assert not any(inbox.KEYS_HELD in line for line in frames.said), "typing is not a hold"

    _withdrawn(frames.store)
    frames.frame(3)
    assert any(inbox.KEYS_HELD in line for line in frames.said)
    assert not any("a approve" in line for line in frames.said)

    frames.key(imgui.Key.escape)
    assert not any(inbox.KEYS_HELD in line for line in frames.said)
    assert any("a approve" in line for line in frames.said)


def test_the_header_over_a_decision_row_offers_no_approval_key(frames: _Frames) -> None:
    assert frames.on() == "decision:d-1"
    assert any(
        inbox.keys_hint(frames.focus.obligation(frames.store.snapshot())) in line
        for line in frames.said
    )
    assert not any("a approve" in line or "r reject" in line for line in frames.said)

    frames.key(imgui.Key.j, "j")
    assert frames.on() == "approval:p1"
    assert any("a approve · n approve, next · r reject · e edit" in line for line in frames.said)


def test_each_kind_of_row_is_told_what_the_keyboard_does_on_it() -> None:
    snap = _team()
    snap.apply(DecisionRaised(BUILDER, _decision()), now=5.0)
    snap.apply(_parked("p1", OTHER, 6.0), now=6.0)
    snap.apply(StateChanged(ROOT, AgentState.AWAITING_INPUT), now=7.0)
    snap.apply(AgentFinished(BUILDER, AgentState.FAILED, ended_at=8.0, error="died"), now=8.0)
    hints = {o.kind: inbox.keys_hint(o) for o in snap.snapshot().needs_you}

    assert len(hints) == 4, "one of every kind is waiting"
    assert all(hint.startswith("j/k move") for hint in hints.values())
    approving = [kind for kind, hint in hints.items() if "approve" in hint or "reject" in hint]
    assert [kind.value for kind in approving] == ["approval"]
    assert "n" in dict(review.SHORTCUTS)
    assert inbox.keys_hint(None) == "j/k move"


def test_escape_in_the_reply_box_leaves_the_box_and_keeps_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Escape is how the keys are got back after typing, so it must not also be how
    a reply is lost: Dear ImGui answers it by restoring the text the box held
    when the caret entered it.
    """
    store = _team()
    store.apply(StateChanged(ROOT, AgentState.AWAITING_INPUT), now=5.0)
    with _Frames(monkeypatch, store) as frames:
        frames.frame(3)
        frames.click(REPLY)
        frames.type("carry on, but not on main")

        frames.key(imgui.Key.escape)
        frames.frame(2)

        assert frames.compose.replies[ROOT] == "carry on, but not on main"
        assert frames.actions.send.call_count == 0
        assert not frames.review.hold.held


# -- how head_lines counts the lines it leaves off ------------------------------------
#
# Plain newline-joined bodies, and ``("a\nb\n", 2)``, are tests/test_review_keys.py's.


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("a\n", 1, ("a", 1)),
        ("a\nb\n", 1, ("a", 2)),
        ("\n", 0, ("", 2)),
        ("", 0, ("", 1)),
        ("a\r\nb", 1, ("a\r", 1)),
        ("a\u2028b", 1, ("a\u2028b", 0)),
    ],
)
def test_head_lines_counts_lines_by_newline_alone(
    text: str, limit: int, expected: tuple[str, int]
) -> None:
    """
    The count is what a pane reports as not on screen, and a nonzero count holds
    an approve of a parked call's body. A line is what ``"\\n"`` separates: a
    trailing newline ends one more, empty, line; ``"\\r"`` stays in the line it
    ends; and ``"\\u2028"`` and the other separators ``str.splitlines`` honours
    do not end a line at all. A cut built on ``splitlines`` answers differently
    for every case here, and for ``"a\\n"`` would report nothing held back.
    """
    assert review.head_lines(text, limit) == expected


# -- batch approval and connector calls ----------------------------------------------


class _Sink:
    """
    The one bridge method the approve paths reach, recording what it was asked.
    """

    def __init__(self) -> None:
        self.approved: list[str] = []

    def resolve(self, pending_id: str, decision: object) -> None:
        self.approved.append(pending_id)


def _call(pid: str, node: NodeId, tool: str, at: float) -> ApprovalRequested:
    return ApprovalRequested(
        node,
        PendingApproval(
            id=pid,
            node=node,
            tool_name=tool,
            tool_use_id=f"tu-{pid}",
            raw_args={"text": "the release slips a week"},
            summary=f"{tool} {pid}",
            requested_at=at,
        ),
    )


def _mixed_queue() -> Store:
    """
    ROOT has a Write, a Slack post and a bus call parked; OTHER has a connector
    read. No pane has drawn any of them.
    """
    store = _team()
    store.apply(_call("w1", ROOT, "Write", 2.0), now=2.0)
    store.apply(_call("slack", ROOT, "mcp__slack__post_message", 3.0), now=3.0)
    store.apply(_call("bus", ROOT, "mcp__pptmstr__send_to_peer", 4.0), now=4.0)
    store.apply(_call("jira", OTHER, "mcp__jira__search", 5.0), now=5.0)
    return store


def test_the_batch_forms_never_send_a_connector_call_no_pane_has_drawn() -> None:
    """
    The reproduction: a Slack post nobody opened was approved by Shift+A and by
    approve everything, because the batch forms do not ask that a body was drawn.
    """
    snap = _mixed_queue().snapshot()

    sink, state = _Sink(), review.ReviewState()
    assert review.approve_all_for_node(sink, snap, state, ROOT) == 2  # type: ignore[arg-type]
    assert sink.approved == ["w1", "bus"]

    sink, state = _Sink(), review.ReviewState(confirming_global=True)
    assert review.approve_everything(sink, snap, state) == 2  # type: ignore[arg-type]
    assert sink.approved == ["w1", "bus"]
    assert not state.confirming_global


def test_a_batch_says_how_many_connector_calls_it_left_and_why_on_their_rows() -> None:
    snap = _mixed_queue().snapshot()
    sink, state = _Sink(), review.ReviewState()

    review.approve_everything(sink, snap, state)  # type: ignore[arg-type]

    said = review.refusal_for(state, "slack")
    assert said is not None and said == review.refusal_for(state, "jira")
    assert said.startswith("2 sent; 2 connector calls left parked")
    assert review.refusal_for(state, "w1") is None


def test_a_batch_of_connector_calls_alone_sends_nothing_and_says_so() -> None:
    snap = _mixed_queue().snapshot()
    sink, state = _Sink(), review.ReviewState()

    assert review.approve_all_for_node(sink, snap, state, OTHER) == 0  # type: ignore[arg-type]
    assert sink.approved == []
    said = review.refusal_for(state, "jira")
    assert said is not None and said.startswith("0 sent; 1 connector call left parked")


def test_a_connector_call_read_whole_is_still_left_by_the_batch_and_sent_from_its_row() -> None:
    """
    Having been read does not make a connector call batchable: the property is
    that the operator acted on that call's own row. That single approve is
    unchanged, and still asks that the body was whole on screen.
    """
    snap = _mixed_queue().snapshot()
    sink, state = _Sink(), review.ReviewState()
    state.body_shown(review.INBOX, "slack", 0, frame=1)

    review.approve_all_for_node(sink, snap, state, ROOT)  # type: ignore[arg-type]
    assert "slack" not in sink.approved

    slack = next(p for p in snap.approvals if p.id == "slack")
    jira = next(p for p in snap.approvals if p.id == "jira")
    assert review.resolve(sink, state, slack, approved=True)  # type: ignore[arg-type]
    assert not review.resolve(sink, state, jira, approved=True)  # type: ignore[arg-type]
    assert review.refusal_for(state, "jira") == review.NOT_DRAWN


def test_a_short_body_still_holds_the_whole_batch_with_connectors_left_aside() -> None:
    snap = _mixed_queue().snapshot()
    sink, state = _Sink(), review.ReviewState()
    state.body_shown(review.INBOX, "w1", 12, frame=1)

    assert review.approve_all_for_node(sink, snap, state, ROOT) == 0  # type: ignore[arg-type]
    assert sink.approved == []
    said = review.refusal_for(state, "w1")
    assert said is not None and said.startswith("none sent - 1 of these 2 calls")
    assert "1 connector call" in said


def test_the_batch_count_leaves_out_connector_calls() -> None:
    snap = _mixed_queue().snapshot()
    assert review.batch_split(snap.approvals) == (
        [p for p in snap.approvals if p.id in {"w1", "bus"}],
        [p for p in snap.approvals if p.id in {"slack", "jira"}],
    )


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("mcp__slack__post_message", True),
        ("mcp__jira__search", True),
        ("mcp__pptmstrx__post", True),
        ("mcp__pptmstr__send_to_peer", False),
        ("mcp__pptmstr__post_concern", False),
        ("Bash", False),
        ("Write", False),
        ("mcp_slack_post", False),
    ],
)
def test_a_connector_is_any_mcp_server_but_pptmstrs_own_bus(tool: str, expected: bool) -> None:
    """
    Matched on the whole server segment: a server whose name starts with
    ``pptmstr`` is still somebody else's.
    """
    assert connector(tool) is expected


# -- the seen stamp -------------------------------------------------------------------


class _Decisions:
    """The bridge's resolve, keeping each decision whole."""

    def __init__(self) -> None:
        self.sent: dict[str, GateDecision] = {}

    def resolve(self, pending_id: str, decision: GateDecision) -> None:
        self.sent[pending_id] = decision


def test_only_an_approve_on_its_own_row_with_the_body_whole_carries_the_seen_stamp() -> None:
    """
    The one input a seen record is made from. A single approve after every pane
    had the whole body on screen carries the wall clock at the press; a batch
    (which asks with ``unread``), a refusal, and an approve that was not sent
    carry nothing.
    """
    snap = _mixed_queue().snapshot()
    sink, state = _Decisions(), review.ReviewState()
    calls = {p.id: p for p in snap.approvals}
    state.body_shown(review.INBOX, "slack", 0, frame=1)
    state.body_shown(review.INBOX, "w1", 0, frame=1)

    assert review.resolve(sink, state, calls["slack"], approved=True, wall=lambda: 1234.5)  # type: ignore[arg-type]
    assert sink.sent["slack"].seen_at == 1234.5

    review.approve_all_for_node(sink, snap, state, ROOT)  # type: ignore[arg-type]
    assert sink.sent["w1"].approved and sink.sent["w1"].seen_at is None
    assert sink.sent["bus"].approved and sink.sent["bus"].seen_at is None

    assert review.resolve(sink, state, calls["jira"], approved=False, wall=lambda: 9.0)  # type: ignore[arg-type]
    assert sink.sent["jira"].seen_at is None

    # Never drawn: not sent, so there is no decision to carry anything.
    fresh = _Decisions()
    assert not review.resolve(fresh, review.ReviewState(), calls["slack"], approved=True)  # type: ignore[arg-type]
    assert fresh.sent == {}


# -- the parked connector call's reading (connectors-report-their-health R5) ----------


def _connector_call(pid: str, node: NodeId, tool: str) -> PendingApproval:
    return PendingApproval(
        id=pid,
        node=node,
        tool_name=tool,
        tool_use_id=f"tu-{pid}",
        raw_args={"text": "ship it"},
        summary=f"{tool}  ship it",
        requested_at=50.0,
    )


def _polled(store: Store, *readings: ConnectorReading, at: float) -> None:
    store.apply(ConnectorsPolled(ROOT, readings, at), now=at)


def test_a_call_that_is_not_a_connectors_or_a_session_without_connectors_says_nothing() -> None:
    store = _team()
    snap = store.snapshot()
    bash = PendingApproval(
        id="p-1",
        node=ROOT,
        tool_name="Bash",
        tool_use_id="tu-1",
        raw_args={"command": "ls"},
        summary="Bash  ls",
        requested_at=50.0,
    )
    assert review.parked_connector_line(snap, bash, 100.0) is None
    # The property: no admitted connector, no line, whatever the tool is called.
    slack = _connector_call("p-2", ROOT, "mcp__slack__post")
    assert review.parked_connector_line(snap, slack, 100.0) is None
    # The bus is not a connector.
    _polled(store, ConnectorReading("slack", "failed", "x", 60.0), at=60.0)
    bus = _connector_call("p-3", ROOT, "mcp__pptmstr__read_board")
    assert review.parked_connector_line(store.snapshot(), bus, 100.0) is None


def test_a_parked_connector_call_shows_both_signals_of_its_connector() -> None:
    store = _team()
    _polled(
        store,
        ConnectorReading("slack", "connected", None, 10.0),
        ConnectorReading("jira", "connected", None, 10.0),
        at=10.0,
    )
    _polled(
        store,
        ConnectorReading("slack", "failed", "proxy error\ntrace", 40.0),
        ConnectorReading("jira", "connected", None, 40.0),
        at=40.0,
    )
    store.apply(
        ConnectorCallEnded(ROOT, ConnectorCall("slack", False, "timed out", 70.0)), now=70.0
    )
    snap = store.snapshot()

    # A sub-agent's call reads its session's connection: it uses the lead's.
    call = _connector_call("p-1", BUILDER, "mcp__slack__post")
    assert review.call_connector(snap, call) == "slack"
    assert review.parked_connector_line(snap, call, 100.0) == review.ParkedConnector(
        "slack: failed, no connected reading for 1m00s: proxy error; "
        "last call failed, 30s ago: timed out",
        down=True,
    )
    jira = _connector_call("p-2", ROOT, "mcp__jira__comment")
    assert review.parked_connector_line(snap, jira, 100.0) == review.ParkedConnector(
        "jira: connected", down=False
    )
    # Another session's health is not this call's.
    elsewhere = _connector_call("p-3", OTHER, "mcp__slack__post")
    assert review.parked_connector_line(snap, elsewhere, 100.0) is None


def test_a_connector_the_session_holds_no_reading_of_is_said_to_have_none() -> None:
    store = _team()
    _polled(store, ConnectorReading("slack", "connected", None, 10.0), at=10.0)
    call = _connector_call("p-1", ROOT, "mcp__linear__create")
    assert review.call_connector(store.snapshot(), call) is None
    assert review.parked_connector_line(store.snapshot(), call, 100.0) == review.ParkedConnector(
        "its connector: no reading yet", down=False
    )


def test_the_name_is_matched_as_the_whole_prefix_and_the_longer_wins() -> None:
    store = _team()
    _polled(
        store,
        ConnectorReading("sl", "failed", None, 10.0),
        ConnectorReading("slack", "connected", None, 10.0),
        ConnectorReading("slack__eu", "pending", None, 10.0),
        at=10.0,
    )
    snap = store.snapshot()
    # "sl" is a prefix of the text but not of ``mcp__<name>__``.
    assert review.call_connector(snap, _connector_call("p-1", ROOT, "mcp__slack__post")) == "slack"
    eu = _connector_call("p-2", ROOT, "mcp__slack__eu__post")
    assert review.call_connector(snap, eu) == "slack__eu"


# -- connector tools the operator marked read-only (hands-ro, dq-4ca87edbada5) -------


def test_a_marked_connector_tool_is_sent_by_the_batch_in_an_attended_session() -> None:
    """
    The operator marked ``mcp__jira__search`` read-only: approve all sends it with
    the calls it always sent, and the unmarked Slack post stays parked.
    """
    snap = _mixed_queue().snapshot()
    sink = _Sink()
    state = review.ReviewState(read_only=frozenset({"mcp__jira__search"}))

    assert review.approve_everything(sink, snap, state) == 3  # type: ignore[arg-type]
    assert sink.approved == ["w1", "bus", "jira"]
    said = review.refusal_for(state, "slack")
    assert said is not None and said.startswith("3 sent; 1 connector call left parked")
    assert review.refusal_for(state, "jira") is None


def test_an_unmarked_connector_tool_is_held_back_whatever_else_is_marked() -> None:
    """
    A marking names one tool. Another tool of the same server, the server
    itself, a pattern, and a marked tool of another server mark nothing here.
    """
    snap = _mixed_queue().snapshot()
    for marks in (
        {"mcp__slack__search"},
        {"mcp__slack"},
        {"mcp__slack__"},
        {"mcp__slack__*"},
        {"mcp__slack__post_*"},
        {"mcp__jira__search"},
    ):
        sink = _Sink()
        state = review.ReviewState(read_only=frozenset(marks))
        review.approve_all_for_node(sink, snap, state, ROOT)  # type: ignore[arg-type]
        assert "slack" not in sink.approved, marks
        assert review.refusal_for(state, "slack") is not None, marks


def test_the_batch_count_and_the_row_say_what_a_marking_did() -> None:
    snap = _mixed_queue().snapshot()
    marks = frozenset({"mcp__jira__search"})
    sendable, held = review.batch_split(snap.approvals, marks)
    assert [p.id for p in sendable] == ["w1", "bus", "jira"]
    assert [p.id for p in held] == ["slack"]

    state = review.ReviewState(read_only=marks)
    calls = {p.id: p for p in snap.approvals}
    assert review.marked_line(state, calls["jira"]) == review.MARKED
    assert review.marked_line(state, calls["slack"]) is None
    assert review.marked_line(state, calls["w1"]) is None


def test_a_marking_that_is_not_one_connector_tool_marks_nothing() -> None:
    """
    ``marked_read_only`` asks ``markable`` again, so a name that reached the set
    some other way than a clean read of the settings still marks nothing: not the
    bus, not a built-in tool, not a server.
    """
    snap = _mixed_queue().snapshot()
    marks = frozenset({"mcp__pptmstr__send_to_peer", "Write", "mcp__jira"})
    calls = {p.id: p for p in snap.approvals}
    assert not any(review.marked_read_only(marks, p) for p in calls.values())


def test_a_marked_tool_still_needs_approval_on_every_rung_so_unattended_refuses_it() -> None:
    """
    The marking is read by the batch approves and by nothing in the gate: a
    marked tool classifies as REQUIRE_APPROVAL on every rung, which is what the
    driver refuses where nobody attends (``AgentSession._no_reviewer_reason``).
    """
    from pathlib import Path

    from pptmstr.gate.classify import classify
    from pptmstr.gate.policy import Disposition, Policy

    for policy in Policy:
        assert classify("mcp__jira__search", {}, policy) is Disposition.REQUIRE_APPROVAL
    root = Path(review.__file__).resolve().parents[1]
    readers = sorted(
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if any(
            name in p.read_text(encoding="utf-8")
            for name in ("read_only_connector_tools", "marked_read_only", "markable(")
        )
    )
    # The gate's predicate, the settings that decode with it, the dialog that
    # lists them, the review that batches by them, and the shell that hands them
    # over. Never the driver, the gate's classifier or anything an agent calls.
    assert set(readers) <= {
        "gate/tools.py",
        "settings.py",
        "ui/settings_dialog.py",
        "ui/review.py",
        "ui/inbox.py",
        "app.py",
    }, readers


def test_no_agent_tool_can_mark_a_connector_tool() -> None:
    """
    No bus or command tool takes a marking: no tool's name or schema speaks of
    one, so the only writer is the operator's settings file.
    """
    from pptmstr import bus, commandbus

    told = [(t.name, t.description, str(t.schema)) for t in bus.TOOLS]
    told += [(t.name, t.description, str(t.schema)) for t in commandbus.TOOLS]
    for name, description, schema in told:
        said = (name + description + schema).lower()
        assert "read_only" not in said and "read-only" not in said, name


# -- a request for a session is never sent by a batch (S4) ------------------------


class _Deciding:
    """``_Sink`` that keeps each decision, so a test can read what it carried."""

    def __init__(self) -> None:
        self.decided: dict[str, GateDecision] = {}

    def resolve(self, pending_id: str, decision: GateDecision) -> None:
        self.decided[pending_id] = decision


def _with_a_request() -> Store:
    """``_mixed_queue`` with ROOT's request for a session parked behind it."""
    store = _mixed_queue()
    store.apply(_call("ask", ROOT, "mcp__pptmstr__request_session", 6.0), now=6.0)
    return store


def test_neither_batch_form_sends_a_request_for_a_session_even_when_drawn_whole() -> None:
    """
    A batch sends ``unread`` True and so no seen instant, which the handler
    refuses; held here, the request stays on its row for the approve that starts
    it. Drawn whole first, so the hold is not ``withheld``'s.
    """
    snap = _with_a_request().snapshot()
    for batch in ("node", "everything"):
        sink, state = _Deciding(), review.ReviewState(confirming_global=True)
        state.body_shown(review.INBOX, "ask", 0, frame=1)
        if batch == "node":
            review.approve_all_for_node(sink, snap, state, ROOT)  # type: ignore[arg-type]
        else:
            review.approve_everything(sink, snap, state)  # type: ignore[arg-type]
        assert "ask" not in sink.decided, batch
        said = review.refusal_for(state, "ask")
        assert said is not None and "1 session request left parked" in said, batch


def test_the_batch_count_holds_a_request_whatever_the_operator_marked() -> None:
    snap = _with_a_request().snapshot()
    marks = frozenset({"mcp__pptmstr__request_session"})
    sendable, held = review.batch_split(snap.approvals, marks)
    assert "ask" not in [p.id for p in sendable]
    assert [p.id for p in held] == ["slack", "jira", "ask"]
    assert review.requests_in(held) == 1


def test_the_single_approve_of_a_request_carries_the_seen_instant_and_a_batch_none() -> None:
    """The stamp the handler reads (``launchrequest.SEEN_AT_KEY``) starts here."""
    snap = _with_a_request().snapshot()
    ask = next(p for p in snap.approvals if p.id == "ask")
    sink, state = _Deciding(), review.ReviewState()
    state.body_shown(review.INBOX, "ask", 0, frame=1, now=10.0)

    assert review.resolve(
        sink, state, ask, approved=True, wall=lambda: 42.0, clock=lambda: 11.0  # type: ignore[arg-type]
    )
    assert sink.decided["ask"].seen_at == 42.0

    sink = _Deciding()
    assert review.resolve(sink, state, ask, approved=True, unread=True)  # type: ignore[arg-type]
    assert sink.decided["ask"].seen_at is None


def test_held_back_names_connector_calls_and_requests_apart() -> None:
    assert review.held_back(1) == review.held_back(1, 0)
    assert "connector" in review.held_back(1) and "session" not in review.held_back(1)
    both = review.held_back(3, 1)
    assert both.startswith("2 connector calls left parked")
    assert "; 1 session request left parked" in both
    assert "connector" not in review.held_back(2, 2)
