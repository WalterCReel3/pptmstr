"""
The two reply boxes -- SESSION's (``compose.draw_conversation``) and the inbox's
(``inbox._reply``) -- write one draft per session (``ComposeState.replies``), and
neither may lose, overwrite or misplace what the operator wrote or what was given
back to them.

Drawn in real ImGui frames on the module's bare context, because every finding
here is about what ImGui does with an active box: it keeps its own copy of the
text while the caret is in it, hands that copy back over the caller's string,
and on Escape reverts to the text it held when the caret entered. A stubbed box
would pass every one of these.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from pptmstr.model import NodeId
from pptmstr.store import Store
from pptmstr.ui import compose, inbox, widgets
from pptmstr.ui.compose import ComposeState
from tests import test_typeset_views as rig
from tests.conftest import draw_through
from tests.test_ui_text import RAN_ROOT, run

OTHER_ROOT: NodeId = ("sess-other", None)

GIVEN = "the lost one"
WHY = "not delivered: dropped"


class Rig:
    """
    One composer drawn frame by frame, with keys and typing fed in ahead of a
    frame and whatever it sent recorded. ``shown`` is, per frame, whether the
    box was active and the text it showed: ImGui's own copy while active, the
    caller's string otherwise.
    """

    def __init__(self, im: Any, monkeypatch: pytest.MonkeyPatch, which: str) -> None:
        self.im = im
        self.which = which
        self.store = Store()
        run(self.store)
        run(self.store, OTHER_ROOT)
        self.state = ComposeState(focus_reply=True)
        self.selected: NodeId = RAN_ROOT
        self.sent: list[tuple[NodeId, str]] = []
        self.shown: list[tuple[bool, str]] = []
        real = widgets.multiline_input

        def box(label: str, value: str, *args: Any, **kwargs: Any) -> Any:
            out = real(label, value, *args, **kwargs)
            active = im.is_item_active()
            held = im.internal.get_input_text_state(im.get_item_id()) if active else None
            self.shown.append((active, held.get_text() if held is not None else out[1]))
            return out

        monkeypatch.setattr(widgets, "multiline_input", box)
        monkeypatch.setattr(inbox, "multiline_input", box)

    def _body(self) -> None:
        def send(node: NodeId, text: str) -> None:
            self.sent.append((node, text))

        def nothing(*_: Any) -> None:
            return None

        if self.which == "both":
            # SESSION first, then the inbox, as two panes docked side by side.
            self.which = "session"
            try:
                self._body()
            finally:
                self.which = "inbox"
            try:
                self._body()
            finally:
                self.which = "both"
            return
        if self.which == "session":
            compose.draw_conversation(
                self.store.snapshot(),
                self.state,
                self.selected,
                send=send,
                interrupt=nothing,
                close=nothing,
            )
            return
        actions = inbox.InboxActions(
            send=send, interrupt=nothing, close=nothing, dismiss=nothing, relaunch=nothing
        )
        # As ``inbox._draw_row`` scopes each expanded question.
        self.im.push_id(f"question:{self.selected[0]}")
        try:
            inbox._reply(self.state, actions, self.selected)
        finally:
            self.im.pop_id()

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            rig.frame(self.im, self._body)

    def press(self, *keys: Any) -> None:
        """
        One frame with ``keys`` held down, then released before the next.
        """
        io = self.im.get_io()
        for key in keys:
            io.add_key_event(key, True)
        self.frame()
        for key in reversed(keys):
            io.add_key_event(key, False)

    def type(self, text: str) -> None:
        io = self.im.get_io()
        for char in text:
            io.add_input_character(ord(char))
        self.frame()

    def active(self) -> None:
        """
        Three frames: the first asks for focus, the box is active from the
        second, and the third is there because a Ctrl+Enter on the frame after
        the one the box went active in does not validate (measured on the
        pinned bundle), where one a frame later does.
        """
        self.frame(3)
        assert self.shown[-1][0], "the frame sequence this pins: the box is active"


@pytest.fixture(params=["session", "inbox"])
def box(
    request: pytest.FixtureRequest, imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Rig]:
    # The context is the module's: no box is left active by an earlier test, and
    # no key is left down.
    rig.frame(imgui, imgui.internal.clear_active_id)
    yield Rig(imgui, monkeypatch, request.param)
    rig.frame(imgui, imgui.internal.clear_active_id)


@pytest.fixture
def session_box(imgui: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    rig.frame(imgui, imgui.internal.clear_active_id)
    yield Rig(imgui, monkeypatch, "session")
    rig.frame(imgui, imgui.internal.clear_active_id)


# -- 1 and 2. given back into an active box -------------------------------------------


def test_text_given_back_into_an_active_box_is_what_the_box_shows(box: Rig) -> None:
    box.active()
    box.state.give_back(RAN_ROOT, GIVEN, WHY)
    box.frame(3)
    assert box.state.replies[RAN_ROOT] == GIVEN
    assert [text for _, text in box.shown[-3:]] == [GIVEN] * 3
    assert all(active for active, _ in box.shown[-3:]), "the caret stays in the box"


def test_escape_after_text_is_given_back_into_an_active_box_keeps_the_text(box: Rig) -> None:
    """
    The box went active empty (after a send), so empty is what Escape reverts
    to. Text given back since is not the operator's edit to undo: a DROPPED
    prompt has no transcript line, and this box is the only place it is.
    """
    box.active()
    box.state.give_back(RAN_ROOT, GIVEN, WHY)
    box.frame()
    box.press(box.im.Key.escape)
    box.frame(2)
    assert box.state.replies[RAN_ROOT] == GIVEN
    assert box.shown[-1][1] == GIVEN
    assert box.state.returned[RAN_ROOT] == WHY


def test_escape_after_a_give_back_keeps_what_was_typed_before_it(box: Rig) -> None:
    box.active()
    box.type("half a thought")
    box.state.give_back(RAN_ROOT, GIVEN, WHY)
    box.frame()
    box.press(box.im.Key.escape)
    box.frame()
    assert box.state.replies[RAN_ROOT] == f"{GIVEN}\n\nhalf a thought"


def test_text_given_back_reaches_the_active_box_when_the_other_box_draws_first(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    SESSION and the inbox can both show one session's box in a frame. The one
    the caret is in must reload, whichever of the two draws first.
    """
    rig.frame(imgui, imgui.internal.clear_active_id)
    box = Rig(imgui, monkeypatch, "inbox")
    box.active()
    box.which = "both"
    box.frame()
    box.state.give_back(RAN_ROOT, GIVEN, WHY)
    box.frame(2)
    assert box.state.replies[RAN_ROOT] == GIVEN
    # Per frame, SESSION's box and then the inbox's: the inbox's is active.
    assert box.shown[-2:] == [(False, GIVEN), (True, GIVEN)]
    rig.frame(imgui, imgui.internal.clear_active_id)


def test_a_plain_escape_does_what_it_did_before_anything_was_given_back(box: Rig) -> None:
    """
    Pinned, not chosen here: SESSION's box lets Escape revert what was typed
    since the caret entered, and the inbox's keeps it. The fix for given-back
    text changes neither.
    """
    box.active()
    box.type("typed")
    box.press(box.im.Key.escape)
    box.frame()
    expected = {"session": "", "inbox": "typed"}[box.which]
    assert box.state.replies[RAN_ROOT] == expected
    assert not box.shown[-1][0], "Escape leaves the box"


def test_the_inbox_box_says_why_its_text_came_back(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.frame(imgui, imgui.internal.clear_active_id)
    seen: list[str] = []

    class Spy:
        def __getattr__(self, name: str) -> Any:
            real = getattr(imgui, name)
            if not name.startswith("text"):
                return real

            def said(*args: Any) -> Any:
                seen.extend(a for a in args if isinstance(a, str))
                return real(*args)

            return said

    box = Rig(imgui, monkeypatch, "inbox")
    draw_through(monkeypatch, Spy())
    box.state.give_back(RAN_ROOT, GIVEN, WHY)
    box.active()
    assert WHY in seen
    box.press(imgui.Key.mod_ctrl, imgui.Key.enter)
    seen.clear()
    box.frame()
    assert box.sent == [(RAN_ROOT, GIVEN)]
    assert WHY not in seen, "a send says nothing more about what was given back"
    assert RAN_ROOT not in box.state.returned


# -- 3. one box id for every card -----------------------------------------------------


def test_switching_cards_with_the_box_active_moves_no_text_between_drafts(
    session_box: Rig,
) -> None:
    """
    Selection moves without a click on the box's window -- a keyboard move, a
    jump from the inbox or a notification -- so nothing has deactivated the box
    when the next card's composer is drawn.
    """
    box = session_box
    box.state.replies[OTHER_ROOT] = "for the other one"
    box.active()
    box.type("for this one")
    box.selected = OTHER_ROOT
    box.frame(2)
    box.selected = RAN_ROOT
    box.frame(2)
    assert box.state.replies[RAN_ROOT] == "for this one"
    assert box.state.replies[OTHER_ROOT] == "for the other one"


# -- 4. a send on the frame text comes back -------------------------------------------


def test_a_send_on_the_frame_text_comes_back_is_held_until_it_has_been_shown(box: Rig) -> None:
    box.active()
    box.type("my draft")
    box.state.give_back(RAN_ROOT, GIVEN, WHY)
    box.press(box.im.Key.mod_ctrl, box.im.Key.enter)
    assert box.sent == []
    assert box.state.replies[RAN_ROOT] == f"{GIVEN}\n\nmy draft"
    assert box.state.returned[RAN_ROOT] == WHY

    # Seen now, and the held send put the caret back: the next send goes,
    # given-back text and draft together.
    assert box.state.focus_reply
    box.active()
    box.press(box.im.Key.mod_ctrl, box.im.Key.enter)
    assert box.sent == [(RAN_ROOT, f"{GIVEN}\n\nmy draft")]
    assert RAN_ROOT not in box.state.returned


# -- 5. the order texts come back in --------------------------------------------------


def _given(state: ComposeState) -> Callable[[str], None]:
    return lambda text: state.give_back(RAN_ROOT, text, f"why {text}")


def test_texts_given_back_in_separate_frames_keep_the_order_they_were_sent_in() -> None:
    state = ComposeState()
    give = _given(state)
    give("first")
    give("second")
    give("third")
    assert state.replies[RAN_ROOT] == "first\n\nsecond\n\nthird"
    assert state.returned[RAN_ROOT] == "why first\nwhy second\nwhy third"


def test_texts_given_back_in_separate_frames_go_ahead_of_the_draft_in_order() -> None:
    state = ComposeState()
    give = _given(state)
    state.replies[RAN_ROOT] = "typing"
    give("first")
    # The operator types after it, as the box does: the stored draft grows.
    state.replies[RAN_ROOT] += " more"
    give("second")
    assert state.replies[RAN_ROOT] == "first\n\nsecond\n\ntyping more"


def test_a_given_back_text_the_operator_edited_is_not_split_by_the_next() -> None:
    """
    Once the operator has edited the given-back text there is no telling where
    it ends, so the next one goes in at the top rather than into the middle of
    what they wrote.
    """
    state = ComposeState()
    give = _given(state)
    give("first")
    state.replies[RAN_ROOT] = "fir st, edited"
    give("second")
    assert state.replies[RAN_ROOT] == "second\n\nfir st, edited"


def test_a_send_ends_the_run_of_given_back_texts() -> None:
    state = ComposeState()
    give = _given(state)
    give("first")
    state.sent(RAN_ROOT)
    state.replies[RAN_ROOT] = "new draft"
    give("second")
    assert state.replies[RAN_ROOT] == "second\n\nnew draft"
    assert state.returned[RAN_ROOT] == "why second"
