"""
The pinned question: which decision it is, and what it draws and sends.

Two kinds of evidence. The pure half (``question_card.card`` and its helpers, and
``DecisionState``'s per-surface act) is called directly. The draw is against a
recording imgui (``tests.test_decision_view.Screen``, which switches the typeset
seam off, because a mocked imgui has no frame for the library to draw in): it shows
which strings and buttons reached imgui and in what order, and nothing about pixels.
Nothing here has been seen drawn.
"""

from __future__ import annotations

import dataclasses
import math
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr import boardlog
from pptmstr.boardlog import Clock, RestoredDecision
from pptmstr.intents import (
    AgentSpawned,
    BoardRestored,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionWithdrawn,
    StateChanged,
)
from pptmstr.model import AgentState, DecisionOption, Snapshot
from pptmstr.store import Store
from pptmstr.ui import decision_view, question_card, typeset
from pptmstr.ui.decision_view import Act, DecisionState, Surface
from pptmstr.ui.question_card import CardState
from tests.test_author_typeset import _Documents, _typeset
from tests.test_decision_view import (
    BUILDER,
    OTHER,
    ROOT,
    Screen,
    _Outbox,
    decision,
    team,
)

KEEP = DecisionOption("Keep it", "nothing changes")
DROP = DecisionOption("Drop it", "the table goes")


@pytest.fixture(autouse=True)
def _clean() -> Any:
    decision_view._VIEWS.clear()
    decision_view._PARTS.clear()
    yield
    decision_view._VIEWS.clear()
    decision_view._PARTS.clear()


def raised(store: Store, did: str = "d-1", *, at: float = 5.0, **fields: Any) -> None:
    """``tests.test_decision_view.raised``, with the asker on the decision as well."""
    asker = fields.pop("asker", BUILDER)
    # Blocking nothing: a task is on its own session's board only.
    fields.setdefault("blocks", ())
    store.apply(DecisionRaised(asker, decision(did, asker=asker, **fields)), now=at)


def bare_team() -> Store:
    """``team()`` without the tasks it declares: a restore places nothing where the
    store holds a task the log does not (``store.restore``'s ``STORE_ONLY``)."""
    store = Store()
    for node, parent in ((ROOT, None), (BUILDER, ROOT)):
        store.apply(AgentSpawned(node, parent, "t", "m", 0.0), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store


def ids(shown: question_card.Card | None) -> tuple[str, int] | None:
    return None if shown is None else (shown.id, shown.queued)


def several() -> Store:
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0)
    raised(store, "d-2", at=6.0, raised_at=6.0, asker=ROOT)
    raised(store, "d-3", at=7.0, raised_at=7.0)
    return store


# -- which question, and how many wait ------------------------------------------------


def test_no_open_question_is_no_card() -> None:
    assert question_card.card(team().snapshot(), "s1", None) is None


def test_the_card_is_the_oldest_open_question_with_the_rest_counted_behind_it() -> None:
    snap = several().snapshot()

    assert ids(question_card.card(snap, "s1", None)) == ("d-1", 2)


def test_the_oldest_is_by_the_time_raised_then_by_id() -> None:
    store = team()
    raised(store, "d-b", at=5.0, raised_at=5.0)
    raised(store, "d-a", at=5.0, raised_at=5.0)
    raised(store, "d-0", at=9.0, raised_at=9.0)

    assert ids(question_card.card(store.snapshot(), "s1", None)) == ("d-a", 2)


def test_a_worker_and_the_lead_of_the_session_share_one_queue() -> None:
    snap = several().snapshot()

    asked = {o.decision.asker for o in question_card.open_questions(snap, "s1")}

    assert asked == {ROOT, BUILDER}


def test_another_sessions_question_is_not_on_this_sessions_card_nor_counted() -> None:
    store = several()
    raised(store, "d-other", at=2.0, raised_at=2.0, asker=OTHER)
    snap = store.snapshot()

    assert ids(question_card.card(snap, "s1", None)) == ("d-1", 2)
    assert ids(question_card.card(snap, "s2", None)) == ("d-other", 0)


def test_answering_shows_the_next_question_and_the_count_falls() -> None:
    store = several()

    store.apply(DecisionAnswered(decision_id="d-1", answer="yes"), now=10.0)
    assert ids(question_card.card(store.snapshot(), "s1", "d-1")) == ("d-2", 1)

    store.apply(DecisionAnswered(decision_id="d-2", answer="yes"), now=11.0)
    assert ids(question_card.card(store.snapshot(), "s1", "d-2")) == ("d-3", 0)

    store.apply(DecisionAnswered(decision_id="d-3", answer="yes"), now=12.0)
    assert question_card.card(store.snapshot(), "s1", "d-3") is None


@pytest.mark.parametrize(
    "ending",
    [
        DecisionAnswered(decision_id="d-1", answer="yes"),
        DecisionDismissed("d-1"),
        DecisionWithdrawn(BUILDER, "d-1"),
    ],
    ids=["answered", "dismissed", "withdrawn"],
)
def test_a_closed_question_is_neither_the_card_nor_counted(ending: Any) -> None:
    store = several()
    store.apply(ending, now=10.0)

    assert ids(question_card.card(store.snapshot(), "s1", None)) == ("d-2", 1)
    assert ids(question_card.card(store.snapshot(), "s1", "d-1")) == ("d-2", 1)


def test_the_question_shown_last_frame_stays_the_card_while_it_is_open() -> None:
    snap = several().snapshot()

    # d-1 is older than d-2, and still would be after d-2 is pinned.
    assert ids(question_card.card(snap, "s1", "d-2")) == ("d-2", 2)
    assert ids(question_card.card(snap, "s1", "d-3")) == ("d-3", 2)


def test_a_pin_on_another_sessions_question_or_an_unknown_one_is_no_pin() -> None:
    store = several()
    raised(store, "d-other", at=2.0, raised_at=2.0, asker=OTHER)
    snap = store.snapshot()

    assert ids(question_card.card(snap, "s1", "d-other")) == ("d-1", 2)
    assert ids(question_card.card(snap, "s1", "no-such")) == ("d-1", 2)


CLOCK = Clock(wall=5_000.0, monotonic=100.0)


def logged(did: str, wall: float) -> RestoredDecision:
    return RestoredDecision(
        id=did,
        asker=BUILDER,
        question="was it kept?",
        blocks=(),
        if_unanswered="",
        evidence="",
        recommendation="",
        standing="operators",
        reversible=None,
        raised_at=wall,
    )


def restore(store: Store, *decisions: RestoredDecision) -> Snapshot:
    store.apply(
        BoardRestored("s1", boardlog.Board(decisions=decisions), CLOCK), now=CLOCK.monotonic
    )
    return store.snapshot()


def test_a_restored_question_sorts_before_one_raised_after_the_restore() -> None:
    store = bare_team()
    snap = restore(store, logged("d-old", CLOCK.wall - 30.0), logged("d-fut", CLOCK.wall + 900.0))
    assert {"d-old", "d-fut"} <= set(snap.decisions), snap.restores["s1"].unplaced
    raised(store, "d-live", at=CLOCK.monotonic + 1.0)

    snap = store.snapshot()

    # A time the log has in the future is clamped to the reading, never after it.
    assert snap.decisions["d-fut"].raised_at < snap.decisions["d-live"].raised_at
    assert [o.decision.id for o in question_card.open_questions(snap, "s1")] == [
        "d-old",
        "d-fut",
        "d-live",
    ]
    assert ids(question_card.card(snap, "s1", None)) == ("d-old", 2)


def test_a_restore_arriving_while_a_live_question_is_shown_does_not_displace_it() -> None:
    store = bare_team()
    live = dict(
        question="was it kept?",
        if_unanswered="",
        evidence="",
        recommendation="",
    )
    raised(store, "d-live", at=CLOCK.monotonic - 1.0, **live)
    assert ids(question_card.card(store.snapshot(), "s1", None)) == ("d-live", 0)

    # The log holds the live one too (or the restore is withheld whole), and an older.
    snap = restore(store, logged("d-old", CLOCK.wall - 90.0), logged("d-live", CLOCK.wall - 1.0))
    assert "d-old" in snap.decisions, snap.restores["s1"].unplaced

    # By age the restored one is first; the pin is what keeps the one being read.
    assert ids(question_card.card(snap, "s1", None)) == ("d-old", 1)
    assert ids(question_card.card(snap, "s1", "d-live")) == ("d-live", 1)


# -- the words around it ---------------------------------------------------------------


def test_the_header_says_who_asks_how_long_ago_and_how_many_wait_behind() -> None:
    snap = several().snapshot()
    shown = question_card.card(snap, "s1", None)
    assert shown is not None

    said = question_card.header(snap, shown, now=65.0)

    role = decision_view.asker_role(snap, shown.owed.decision)
    assert said == f"question from {role} · 1m00s · 2 more waiting"


def test_the_last_question_does_not_say_more_are_waiting() -> None:
    store = team()
    raised(store, "d-1")
    snap = store.snapshot()
    shown = question_card.card(snap, "s1", None)
    assert shown is not None

    assert "waiting" not in question_card.header(snap, shown, now=65.0)


def test_option_buttons_answer_with_the_choices_as_given_and_skip_one_that_cannot_be_sent() -> None:
    store = team()
    raised(store, options=(KEEP, DecisionOption("   ", "blank"), DecisionOption("a" * 5_000, "")))
    shown = question_card.card(store.snapshot(), "s1", None)
    assert shown is not None

    assert shown.answers == ("Keep it",)


def test_a_button_label_is_one_line_cut_short_and_cannot_end_at_a_double_hash() -> None:
    assert question_card.option_label("Keep\nit  ") == "Keep it"
    assert "##" not in question_card.option_label("a ### b ## c")
    long = question_card.option_label("x" * 200)
    assert len(long) == question_card.LABEL_CHARS and long.endswith("…")


def test_buttons_wrap_where_the_next_would_not_fit() -> None:
    assert question_card.flow([], 100.0, 4.0) == ()
    assert question_card.flow([40.0, 40.0, 40.0], 100.0, 4.0) == (0, 2)
    assert question_card.flow([40.0, 40.0], 84.0, 4.0) == (0,)
    # A button wider than a row has a row to itself.
    assert question_card.flow([500.0, 10.0], 100.0, 4.0) == (0, 1)


# -- an armed press belongs to its surface ---------------------------------------------


def test_the_inbox_attending_every_frame_does_not_disarm_the_cards_press() -> None:
    snap = several().snapshot()
    state = DecisionState()
    state.arm("d-1", Act.SEND, Surface.CARD)

    # The row under the inbox cursor is another decision, or none.
    state.attend(snap, "d-2")
    state.attend(snap, None)

    assert state.armed(Surface.CARD) == ("d-1", Act.SEND)
    assert state.pending("d-1", Surface.CARD) is Act.SEND
    assert state.pending("d-1") is None, "the row's own press is not armed by the card's"


def test_the_card_attending_does_not_disarm_the_rows_press_and_drops_its_own_when_it_moves() -> (
    None
):
    snap = several().snapshot()
    state = DecisionState()
    state.arm("d-1", Act.DISMISS)
    state.arm("d-1", Act.SEND, Surface.CARD)

    state.attend(snap, "d-1", Surface.CARD)
    assert state.armed() == ("d-1", Act.DISMISS)
    assert state.armed(Surface.CARD) == ("d-1", Act.SEND)

    state.attend(snap, "d-2", Surface.CARD)
    assert state.armed(Surface.CARD) is None
    assert state.armed() == ("d-1", Act.DISMISS)


def test_a_press_armed_on_a_decision_that_has_ended_is_dropped_whichever_surface() -> None:
    store = several()
    state = DecisionState()
    state.arm("d-1", Act.SEND, Surface.CARD)
    store.apply(DecisionAnswered(decision_id="d-1", answer="yes"), now=10.0)

    state.attend(store.snapshot(), "d-1", Surface.CARD)

    assert state.armed(Surface.CARD) is None


# -- the draw ---------------------------------------------------------------------------


class Frame:
    """A recording imgui with the numbers a layout needs, and the card drawn on it."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        press: frozenset[str] = frozenset(),
        typed: str | None = None,
    ) -> None:
        self.screen = Screen(monkeypatch, press=press, typed=typed)
        fake = self.screen.imgui
        fake.get_text_line_height_with_spacing.return_value = 18.0
        fake.calc_text_size.return_value = MagicMock(x=50.0)
        fake.get_style.return_value = MagicMock(
            frame_padding=MagicMock(x=4.0), item_spacing=MagicMock(x=6.0)
        )
        fake.get_content_region_avail.return_value = MagicMock(x=400.0)
        fake.begin_child.return_value = True
        fake.is_item_hovered.return_value = False
        self.fake = fake
        self.outbox = _Outbox()

    def draw(
        self, snap: Snapshot, state: CardState, decisions: DecisionState, session: str = "s1"
    ) -> None:
        question_card.draw(
            snap, state, decisions, self.outbox, session, 100.0  # type: ignore[arg-type]
        )

    def buttons(self) -> list[str]:
        return [s.text for s in self.screen.said if s.how == "button"]


def _with_options() -> Store:
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0, options=(KEEP, DROP), situation="why")
    raised(store, "d-2", at=6.0, raised_at=6.0, asker=ROOT)
    return store


def test_the_card_is_a_header_the_body_the_options_the_box_and_a_note_about_the_composer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_options().snapshot()
    frame = Frame(monkeypatch)

    frame.draw(snap, CardState(), DecisionState())

    said = [s.text for s in frame.screen.said]
    header = next(t for t in said if t.startswith("question from "))
    assert header.endswith("1 more waiting")
    assert said.index(header) < said.index("Keep it###option-0") < said.index("Drop it###option-1")
    assert said.index("Drop it###option-1") < said.index(decision_view.SEND)
    assert said[-1] == question_card.COMPOSER_NOTE
    # The asker's words are behind the bar; the card's own are not.
    assert header in frame.screen.own() and question_card.COMPOSER_NOTE in frame.screen.own()
    assert "why" in frame.screen.quoted()
    assert [label for label, *_ in frame.screen.boxes] == ["##answer"]


def test_the_card_draws_the_body_in_the_context_panes_switch_and_one_cache_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_options().snapshot()
    frame = Frame(monkeypatch)
    asked = _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    frame.draw(snap, CardState(), DecisionState())
    frame.draw(snap, CardState(), DecisionState())

    assert set(asked) == {typeset.Pane.CONTEXT}
    assert drawn.calls and {id(views) for views, _, _ in drawn.calls} == {
        id(decision_view._VIEWS[typeset.Pane.CONTEXT])
    }
    assert set(decision_view._VIEWS) == {typeset.Pane.CONTEXT}


def test_a_pane_switched_off_draws_every_text_raw_and_the_controls_stay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, body="## Context\n\nit is **public**", situation="", options=(KEEP,))
    frame = Frame(monkeypatch)
    _typeset(monkeypatch, on=False)

    frame.draw(store.snapshot(), CardState(), DecisionState())

    assert "## Context\n\nit is **public**" in frame.screen.quoted()
    assert "Keep it###option-0" in frame.buttons() and decision_view.SEND in frame.buttons()


def test_no_question_draws_nothing_and_lets_the_pin_go(monkeypatch: pytest.MonkeyPatch) -> None:
    store = team()
    frame = Frame(monkeypatch)
    state = CardState(pinned={"s1": "d-1"})

    frame.draw(store.snapshot(), state, DecisionState())

    assert frame.screen.said == [] and state.pinned == {}
    frame.fake.separator.assert_not_called()
    frame.fake.begin_child.assert_not_called()


def test_the_pin_follows_what_was_drawn_per_session(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _with_options()
    raised(store, "d-o", at=2.0, raised_at=2.0, asker=OTHER)
    snap = store.snapshot()
    state = CardState()
    frame = Frame(monkeypatch)

    frame.draw(snap, state, DecisionState(), "s1")
    frame.draw(snap, state, DecisionState(), "s2")

    assert state.pinned == {"s1": "d-1", "s2": "d-o"}


def _bodies(frame: Frame) -> list[Any]:
    """The card's body as each frame opened it; an option's card in it is a child too."""
    return [c for c in frame.fake.begin_child.call_args_list if c.args[0] == "##body"]


def test_the_height_of_the_card_does_not_depend_on_the_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0, options=(KEEP, DROP), body="short")
    raised(store, "d-2", at=6.0, raised_at=6.0, options=(), body="long\n" * 200)
    snap = store.snapshot()
    heights: list[Any] = []
    gaps: list[Any] = []
    for shown in ("d-1", "d-2"):
        frame = Frame(monkeypatch)
        frame.draw(snap, CardState(pinned={"s1": shown}), DecisionState())
        (child,) = _bodies(frame)
        heights.append(child.args[1].y)
        gaps.append(frame.fake.dummy.call_count)

    assert heights == [question_card.CARD_BODY_LINES * 18.0] * 2
    # The one line the buttons take is reserved when there are none.
    assert gaps == [0, 1]


def test_a_button_fills_the_box_and_arms_the_second_press_and_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_options().snapshot()
    decisions = DecisionState()
    frame = Frame(monkeypatch, press=frozenset({"Drop it###option-1"}))

    frame.draw(snap, CardState(), decisions)

    assert decisions.drafts == {"d-1": "Drop it"}
    assert decisions.armed(Surface.CARD) == ("d-1", Act.SEND)
    assert decisions.armed() is None
    assert frame.outbox.sent == []


def test_the_second_press_sends_the_options_words_as_the_operators_answer_the_store_keeps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _with_options()
    decisions, state = DecisionState(), CardState()
    Frame(monkeypatch, press=frozenset({"Drop it###option-1"})).draw(
        store.snapshot(), state, decisions
    )

    frame = Frame(monkeypatch, press=frozenset({decision_view.CONFIRM[Act.SEND]}))
    frame.draw(store.snapshot(), state, decisions)

    (intent,) = frame.outbox.sent
    assert intent == DecisionAnswered(decision_id="d-1", answer="Drop it")
    assert isinstance(intent, DecisionAnswered) and intent.node_id is None
    store.apply(intent, now=9.0)
    assert store.snapshot().decisions["d-1"].answer == "Drop it"
    assert decisions.armed(Surface.CARD) is None


def test_the_inbox_attending_between_the_two_presses_leaves_the_press_armed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _with_options()
    decisions, state = DecisionState(), CardState()
    Frame(monkeypatch, press=frozenset({"Keep it###option-0"})).draw(
        store.snapshot(), state, decisions
    )
    decisions.attend(store.snapshot(), "d-2")

    frame = Frame(monkeypatch, press=frozenset({decision_view.CONFIRM[Act.SEND]}))
    frame.draw(store.snapshot(), state, decisions)

    assert frame.outbox.sent == [DecisionAnswered(decision_id="d-1", answer="Keep it")]


def test_buttons_are_greyed_and_do_not_answer_over_a_draft_the_operator_typed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_options().snapshot()
    decisions = DecisionState(drafts={"d-1": "my own words"})
    frame = Frame(monkeypatch, press=frozenset({"Keep it###option-0"}))
    frame.fake.is_item_hovered.return_value = True

    frame.draw(snap, CardState(), decisions)

    assert decisions.drafts == {"d-1": "my own words"}
    assert decisions.armed(Surface.CARD) is None
    frame.fake.begin_disabled.assert_any_call()
    assert frame.fake.set_tooltip.call_args.args == (question_card.CLEAR_TO_PICK,)


def test_dismissing_from_the_card_is_the_rows_two_presses(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _with_options()
    decisions, state = DecisionState(), CardState()
    Frame(monkeypatch, press=frozenset({decision_view.DISMISS})).draw(
        store.snapshot(), state, decisions
    )
    assert decisions.armed(Surface.CARD) == ("d-1", Act.DISMISS)

    frame = Frame(monkeypatch, press=frozenset({decision_view.CONFIRM[Act.DISMISS]}))
    frame.draw(store.snapshot(), state, decisions)

    assert frame.outbox.sent == [DecisionDismissed(decision_id="d-1")]


def test_after_an_answer_lands_the_next_question_is_drawn_with_the_count_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _with_options()
    decisions, state = DecisionState(), CardState()
    Frame(monkeypatch).draw(store.snapshot(), state, decisions)
    store.apply(DecisionAnswered(decision_id="d-1", answer="Keep it"), now=9.0)

    frame = Frame(monkeypatch)
    frame.draw(store.snapshot(), state, decisions)

    header = next(s.text for s in frame.screen.said if s.text.startswith("question from "))
    assert "waiting" not in header
    assert state.pinned == {"s1": "d-2"}
    assert "Keep it###option-0" not in frame.buttons()


def test_the_body_gives_up_its_lines_in_a_short_window_and_takes_them_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap, state, frame = _with_options().snapshot(), CardState(), Frame(monkeypatch)
    full, least = question_card.CARD_BODY_LINES * 18.0, question_card.CARD_BODY_LEAST_LINES * 18.0

    for spare in (math.inf, -50.0, -1000.0, 20.0, 1000.0):
        question_card.draw(snap, state, DecisionState(), frame.outbox, "s1", 1.0, spare=spare)  # type: ignore[arg-type]

    heights = [call.args[1].y for call in _bodies(frame)]
    assert heights == [full, full - 50.0, least, least + 20.0, full]


# -- where it is drawn ------------------------------------------------------------------


def test_session_draws_the_card_between_the_log_and_the_composer_and_holds_its_state() -> None:
    from pptmstr import app

    source = (Path(app.__file__)).read_text()
    pane = source.split("    def session_pane() -> None:")[1].split("    def health_pane")[0]
    log = pane.index('imgui.begin_child("##scrollback"')
    card_at = pane.index("question_card.draw(")
    composer = pane.index("compose.draw_conversation(")
    assert log < card_at < composer
    # Measured inside the composer's room, which is read after the composer.
    assert card_at < pane.index("state.composer_room =")
    assert re.search(r"\bquestion_card: question_card\.CardState\b", source)
    assert "question_card" in {f.name for f in dataclasses.fields(app.AppState)}


def test_the_card_is_the_only_place_that_draws_it_and_no_component_other_than_the_body_does() -> (
    None
):
    root = Path(__file__).resolve().parent.parent
    text = (root / "pptmstr/ui/question_card.py").read_text()
    # It sets agent text only through decision_view, so the bar is the same one.
    assert not re.search(r"\btypeset\.(?:document|markdown)\(", text)
    assert "draw_body(" in text and "pane=typeset.Pane.CONTEXT" in text
