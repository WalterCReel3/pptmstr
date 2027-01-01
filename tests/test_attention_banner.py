"""
The banner under SESSION's log: what it counts, how it says a question is open and
where to answer it, which question a click shows, and what it leaves to the composer.

The pure half (``attention_banner.banner``, ``attention_banner.question``) is called
on real snapshots; the draw is against a mocked imgui and shows which string reached
it and what a click moved. Nothing here has been seen drawn.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any, TypeVar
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
from pptmstr.model import (
    AgentState,
    ApprovalNeeded,
    CheckInDue,
    Obligation,
    ObligationKind,
    PeerMailHeld,
    QuestionPending,
    Snapshot,
)
from pptmstr.store import Store
from pptmstr.ui import attention_banner, decision_view, widgets
from tests.conftest import draw_through
from tests.test_decision_view import BUILDER, OTHER, ROOT, decision, team
from tests.test_rail import approval, check_in_due, command, failure, peer_question

NOW = 40_000.0
HOUR = 3600.0
_O = TypeVar("_O", bound=Obligation)


def raised(store: Store, did: str = "d-1", *, at: float = 5.0, **fields: Any) -> None:
    """``tests.test_decision_view.raised``, with the asker on the decision as well."""
    asker = fields.pop("asker", BUILDER)
    # Blocking nothing: a task is on its own session's board only.
    fields.setdefault("blocks", ())
    store.apply(DecisionRaised(asker, decision(did, asker=asker, **fields)), now=at)


def bare_team() -> Store:
    """
    ``team()`` without the tasks it declares: a restore places nothing where the
    store holds a task the log does not (``store.restore``'s ``STORE_ONLY``).
    """
    store = Store()
    for node, parent in ((ROOT, None), (BUILDER, ROOT)):
        store.apply(AgentSpawned(node, parent, "t", "m", 0.0), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store


def several() -> Store:
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0)
    raised(store, "d-2", at=6.0, raised_at=6.0, asker=ROOT)
    raised(store, "d-3", at=7.0, raised_at=7.0)
    return store


def picked(snap: Snapshot, session_id: str | None, shown: str | None = None) -> str | None:
    owed = attention_banner.question(snap, session_id, shown)
    return None if owed is None else owed.decision.id


def aged(owed: _O, ago: float) -> _O:
    """``owed`` as it was ``ago`` seconds before ``NOW``."""
    return dataclasses.replace(owed, since=NOW - ago)


def with_rows(store: Store, *rows: Obligation) -> Snapshot:
    snap = store.snapshot()
    return dataclasses.replace(snap, needs_you=(*snap.needs_you, *rows))


def line(snap: Snapshot, session_id: str | None = "s1") -> str | None:
    shown = attention_banner.banner(snap, session_id, NOW)
    return None if shown is None else shown.text


def test_nothing_waiting_is_no_banner() -> None:
    assert attention_banner.banner(team().snapshot(), "s1", NOW) is None


def test_the_focused_sessions_own_questions_lead_the_line_and_say_where_to_answer_them() -> None:
    store = team()
    raised(store, "d-1", at=NOW - 240.0, raised_at=5.0)

    assert line(store.snapshot()) == ("1 question open, oldest 4m00s: click to answer it in DETAIL")

    raised(store, "d-2", at=NOW - 60.0, raised_at=6.0)
    snap = with_rows(store, aged(approval(OTHER), 30.0))

    shown = attention_banner.banner(snap, "s1", NOW)

    assert shown is not None
    assert shown.text == (
        "2 questions open, oldest 4m00s: click to answer them in DETAIL" " · 1 approval, oldest 30s"
    )
    assert shown.whole.startswith(
        "2 questions from this session's agents, oldest 4m00s, "
        "read and answered in DETAIL one at a time · "
    )
    assert shown.count == 3


def test_with_no_question_open_the_line_does_not_mention_one() -> None:
    snap = with_rows(team(), aged(approval(ROOT), 120.0))

    text = line(snap)

    assert text == "1 approval, oldest 2m00s"
    assert "question" not in text and "DETAIL" not in text


def test_answering_the_last_question_of_the_session_takes_its_clause_away() -> None:
    store = team()
    raised(store, "d-1", at=NOW - 240.0, raised_at=5.0)
    assert line(store.snapshot()) is not None

    store.apply(DecisionAnswered(decision_id="d-1", answer="yes"), now=10.0)

    assert line(store.snapshot()) is None


def test_a_question_of_another_session_is_counted_as_one_in_another_session() -> None:
    store = team()
    raised(store, "d-o", at=NOW - 90.0, raised_at=5.0, asker=OTHER)

    assert line(store.snapshot(), "s1") == "1 question elsewhere, oldest 1m30s"
    # Focused on the asker's own session, it is the one open question.
    assert line(store.snapshot(), "s2") == (
        f"1 question open, oldest {_age(store)}: click to answer it in DETAIL"
    )


def test_with_no_session_in_focus_every_question_is_counted() -> None:
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0)

    assert line(store.snapshot(), None) == f"1 question elsewhere, oldest {_age(store)}"


def _age(store: Store) -> str:
    [owed] = store.snapshot().needs_you
    return widgets.format_elapsed(NOW - owed.since)


def test_the_overnight_approvals_and_the_check_in_are_said_with_their_age() -> None:
    held = 8 * HOUR + 45 * 60
    snap = with_rows(
        team(),
        aged(approval(ROOT), held),
        aged(approval(OTHER), 600.0),
        aged(approval(OTHER), 30.0),
        aged(check_in_due(ROOT), 5 * HOUR),
    )

    assert line(snap) == "3 approvals, oldest 8h45m · 1 check-in due, oldest 5h00m"


def test_the_focused_sessions_ended_turn_is_its_composers_and_another_sessions_is_counted() -> None:
    snap = with_rows(
        team(),
        QuestionPending(node=ROOT, since=NOW - 60.0, summary="s"),
        QuestionPending(node=OTHER, since=NOW - 60.0, summary="s"),
    )

    assert line(snap, "s1") == "1 reply due, oldest 1m00s"
    assert line(snap, "s2") == "1 reply due, oldest 1m00s"


def test_the_focused_sessions_own_approvals_are_counted() -> None:
    snap = with_rows(team(), aged(approval(ROOT), 120.0))

    assert line(snap, "s1") == "1 approval, oldest 2m00s"


def test_every_kind_the_operator_owes_has_a_name_and_none_is_dropped() -> None:
    assert {names[0] for names in attention_banner._NAMES} == set(ObligationKind)


def test_the_line_names_kinds_shortly_and_its_tooltip_says_the_same_counts_in_full() -> None:
    store = team()
    snap = with_rows(
        store,
        aged(check_in_due(ROOT), 3 * HOUR),
        QuestionPending(node=ROOT, since=NOW - 60.0, summary="s"),
        QuestionPending(node=OTHER, since=NOW - 30.0, summary="s"),
    )

    shown = attention_banner.banner(snap, None, NOW)

    assert shown is not None
    assert shown.text == "1 check-in due, oldest 3h00m · 2 replies due, oldest 1m00s"
    assert shown.whole == (
        "1 link check-in due, oldest 3h00m · 2 sessions waiting for a reply, oldest 1m00s"
    )


def test_each_kind_is_counted_once_in_the_line() -> None:
    store = team()
    raised(store, "d-o", at=NOW - 10.0, raised_at=5.0, asker=OTHER)
    rows = (
        aged(approval(ROOT), 50.0),
        aged(command(ROOT), 50.0),
        aged(peer_question(ROOT), 50.0),
        aged(failure(OTHER), 50.0),
        PeerMailHeld(ROOT, NOW - 50.0, "s", "k1", "brand", ("c-1",), "link is not live"),
        CheckInDue(ROOT, NOW - 50.0, "s", "k1", "brand"),
    )
    snap = with_rows(store, *rows)

    shown = attention_banner.banner(snap, "s1", NOW)

    assert shown is not None
    assert shown.count == len(snap.needs_you) == 7
    assert shown.text.count(" · ") == 6
    assert shown.text.startswith("1 approval, oldest 50s · 1 held link")


def test_the_held_things_come_before_the_ordinary_ones_in_the_line() -> None:
    snap = with_rows(team(), aged(failure(OTHER), 900.0), aged(check_in_due(ROOT), 10.0))

    assert line(snap) == "1 check-in due, oldest 10s · 1 failed session, oldest 15m00s"


def test_sessions_stopped_by_the_rate_limit_are_one_item_naming_them() -> None:
    store = Store()
    for node, task in ((ROOT, "alpha"), (OTHER, "beta"), (("s3", None), "gamma")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
    limited = "rate limit reached (HTTP 429); resets 14:05"
    snap = with_rows(
        store,
        dataclasses.replace(aged(failure(ROOT), 300.0), error=limited),
        dataclasses.replace(aged(failure(OTHER), 200.0), error=limited),
        dataclasses.replace(aged(failure(("s3", None)), 100.0), error="HTTP 529: overloaded"),
    )

    shown = attention_banner.banner(snap, None, NOW)

    assert shown is not None
    assert shown.text == (
        "1 failed session, oldest 1m40s · rate limit reached: stopped alpha, beta"
    )
    assert shown.oldest == snap.needs_you[0]


def test_a_click_target_is_the_oldest_row_counted_whatever_its_kind() -> None:
    old = aged(check_in_due(ROOT), 7 * HOUR)
    snap = with_rows(team(), aged(approval(ROOT), 60.0), old, aged(failure(OTHER), 10.0))

    shown = attention_banner.banner(snap, "s1", NOW)

    assert shown is not None and shown.oldest == old


def test_the_oldest_can_be_an_approval_older_than_the_sessions_own_question() -> None:
    store = team()
    raised(store, "d-1", at=NOW - 100.0, raised_at=1.0)
    snap = with_rows(store, aged(approval(OTHER), 500.0))

    shown = attention_banner.banner(snap, "s1", NOW)

    assert shown is not None
    assert isinstance(shown.oldest, ApprovalNeeded)
    assert shown.question is not None and shown.question.decision.id == "d-1"


def test_answering_the_last_counted_question_takes_the_banner_away() -> None:
    store = team()
    raised(store, "d-o", at=5.0, raised_at=5.0, asker=OTHER)
    assert attention_banner.banner(store.snapshot(), "s1", NOW) is not None

    store.apply(DecisionAnswered(decision_id="d-o", answer="yes"), now=10.0)

    assert attention_banner.banner(store.snapshot(), "s1", NOW) is None


def test_the_line_quotes_nothing_an_agent_wrote() -> None:
    store = team()
    raised(store, "d-o", at=5.0, raised_at=5.0, asker=OTHER)
    snap = with_rows(
        store,
        CheckInDue(ROOT, 1.0, "AGENT-WORDS in a summary", "k1", "AGENT-CHANNEL"),
    )

    text = line(snap)

    assert text is not None
    assert "AGENT" not in text


# -- which question a click shows ---------------------------------------------------


def test_no_session_or_no_open_question_is_no_question() -> None:
    assert picked(team().snapshot(), "s1") is None
    assert picked(several().snapshot(), None) is None


def test_the_question_is_the_oldest_open_one_of_the_session() -> None:
    assert picked(several().snapshot(), "s1") == "d-1"


def test_the_oldest_is_by_the_time_raised_then_by_id() -> None:
    store = team()
    raised(store, "d-b", at=5.0, raised_at=5.0)
    raised(store, "d-a", at=5.0, raised_at=5.0)
    raised(store, "d-0", at=9.0, raised_at=9.0)

    assert picked(store.snapshot(), "s1") == "d-a"


def test_a_worker_and_the_lead_of_the_session_share_one_queue() -> None:
    snap = several().snapshot()

    asked = {o.decision.asker for o in decision_view.open_questions(snap, "s1")}

    assert asked == {ROOT, BUILDER}


def test_another_sessions_question_is_not_this_sessions() -> None:
    store = several()
    raised(store, "d-other", at=2.0, raised_at=2.0, asker=OTHER)
    snap = store.snapshot()

    assert picked(snap, "s1") == "d-1"
    assert picked(snap, "s2") == "d-other"


@pytest.mark.parametrize(
    "ending",
    [
        DecisionAnswered(decision_id="d-1", answer="yes"),
        DecisionDismissed("d-1"),
        DecisionWithdrawn(BUILDER, "d-1"),
    ],
    ids=["answered", "dismissed", "withdrawn"],
)
def test_a_closed_question_is_neither_shown_nor_counted(ending: Any) -> None:
    store = several()
    store.apply(ending, now=10.0)

    assert picked(store.snapshot(), "s1") == "d-2"
    assert picked(store.snapshot(), "s1", "d-1") == "d-2"
    assert len(decision_view.open_questions(store.snapshot(), "s1")) == 2


def test_the_question_under_the_cursor_is_kept_while_it_is_open() -> None:
    snap = several().snapshot()

    assert picked(snap, "s1", "d-2") == "d-2"
    assert picked(snap, "s1", "d-3") == "d-3"


def test_a_cursor_on_another_sessions_question_or_an_unknown_one_keeps_nothing() -> None:
    store = several()
    raised(store, "d-other", at=2.0, raised_at=2.0, asker=OTHER)
    snap = store.snapshot()

    assert picked(snap, "s1", "d-other") == "d-1"
    assert picked(snap, "s1", "no-such") == "d-1"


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
    assert [o.decision.id for o in decision_view.open_questions(snap, "s1")] == [
        "d-old",
        "d-fut",
        "d-live",
    ]
    assert picked(snap, "s1") == "d-old"


def test_a_restore_arriving_while_a_live_question_is_read_does_not_displace_it() -> None:
    store = bare_team()
    live = dict(question="was it kept?", if_unanswered="", evidence="", recommendation="")
    raised(store, "d-live", at=CLOCK.monotonic - 1.0, **live)
    assert picked(store.snapshot(), "s1") == "d-live"

    # The log holds the live one too (or the restore is withheld whole), and an older.
    snap = restore(store, logged("d-old", CLOCK.wall - 90.0), logged("d-live", CLOCK.wall - 1.0))
    assert "d-old" in snap.decisions, snap.restores["s1"].unplaced

    # By age the restored one is first; the cursor is what keeps the one being read.
    assert picked(snap, "s1") == "d-old"
    assert picked(snap, "s1", "d-live") == "d-live"


# -- SESSION draws no question card ---------------------------------------------------


def test_session_draws_the_banner_between_the_log_and_the_composer_and_no_card() -> None:
    from pptmstr import app

    source = Path(app.__file__).read_text()
    pane = source.split("    def session_pane() -> None:")[1].split("    def health_pane")[0]
    log = pane.index('imgui.begin_child("##scrollback"')
    banner_at = pane.index("attention_banner.draw(")
    composer = pane.index("compose.draw_conversation(")
    assert log < banner_at < composer
    assert "question_card" not in source
    assert "question_card" not in {f.name for f in dataclasses.fields(app.AppState)}
    assert not (Path(app.__file__).parent / "ui" / "question_card.py").exists()


def test_the_question_is_drawn_only_by_the_decision_view_detail_and_the_inbox() -> None:
    ui = Path(__file__).resolve().parent.parent / "pptmstr" / "ui"
    # decision_view calls its own drawers unqualified, so it is in the set by being the module.
    drawers = {"detail.py", "inbox.py"}
    calls = re.compile(r"\bdecision_view\.(?:draw_body|draw_answer_box|draw_detail|draw_row)\(")
    found = {path.name for path in ui.glob("*.py") if calls.search(path.read_text())}

    assert found <= drawers


# -- the draw -----------------------------------------------------------------------


@pytest.fixture
def fake_imgui(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock()
    fake.get_content_region_avail.return_value.x = 10_000.0
    fake.calc_text_size.side_effect = lambda s: MagicMock(x=float(len(s)))
    draw_through(monkeypatch, fake)
    return fake


def test_nothing_is_drawn_when_nothing_counts(fake_imgui: MagicMock) -> None:
    attention_banner.draw(team().snapshot(), MagicMock(), "s1", NOW)

    fake_imgui.selectable.assert_not_called()


def test_one_selectable_with_a_fixed_id_is_drawn_and_a_click_moves_the_cursor(
    fake_imgui: MagicMock,
) -> None:
    old = aged(check_in_due(ROOT), 3 * HOUR)
    snap = with_rows(team(), old)
    focus = MagicMock()
    opened = MagicMock()
    fake_imgui.selectable.return_value = (True, False)

    attention_banner.draw(snap, focus, "s1", NOW, opened)

    [call] = fake_imgui.selectable.call_args_list
    assert call.args[0] == "1 check-in due, oldest 3h00m###attention-banner"
    focus.to_obligation.assert_called_once_with(old)
    opened.assert_called_once_with()


def test_no_click_moves_nothing(fake_imgui: MagicMock) -> None:
    snap = with_rows(team(), aged(check_in_due(ROOT), 60.0))
    focus = MagicMock()
    opened = MagicMock()
    fake_imgui.selectable.return_value = (False, False)

    attention_banner.draw(snap, focus, "s1", NOW, opened)

    focus.to_obligation.assert_not_called()
    opened.assert_not_called()


def test_a_line_wider_than_the_pane_is_clipped_with_its_cut_marked(fake_imgui: MagicMock) -> None:
    snap = with_rows(team(), aged(check_in_due(ROOT), 60.0))
    fake_imgui.get_content_region_avail.return_value.x = 12.0
    fake_imgui.selectable.return_value = (False, False)

    attention_banner.draw(snap, MagicMock(), "s1", NOW)

    [call] = fake_imgui.selectable.call_args_list
    shown, _, suffix = call.args[0].partition("###")
    assert shown.endswith("…") and len(shown) <= 12
    assert suffix == "attention-banner"


def test_drawn_by_the_real_imgui_it_is_one_line_empty_or_not_and_no_click_moves_nothing(
    imgui: Any,
) -> None:
    from pptmstr.ui.focus import FocusState

    def height(snap: Snapshot) -> float:
        focus = FocusState()
        used = 0.0
        for _ in range(2):
            imgui.new_frame()
            try:
                imgui.set_next_window_size(imgui.ImVec2(600.0, 300.0))
                imgui.begin("##banner-test")
                before = imgui.get_cursor_pos_y()
                attention_banner.draw(snap, focus, "s1", NOW)
                used = imgui.get_cursor_pos_y() - before
                imgui.end()
            finally:
                imgui.render()
            assert focus.target is None or focus.target == FocusState().target
        return used

    empty = height(team().snapshot())
    held = height(with_rows(team(), aged(check_in_due(ROOT), 3 * HOUR)))

    assert 0.0 < held <= imgui.get_text_line_height_with_spacing() + 8.0
    assert empty == held, "the line is kept when nothing counts, so the composer does not move"


def test_the_tooltip_names_each_kind_in_full(fake_imgui: MagicMock) -> None:
    snap = with_rows(team(), aged(check_in_due(ROOT), 3 * HOUR))
    fake_imgui.selectable.return_value = (False, False)
    fake_imgui.is_item_hovered.return_value = True

    attention_banner.draw(snap, MagicMock(), "s1", NOW)

    fake_imgui.set_tooltip.assert_called_once_with(
        f"1 link check-in due, oldest 3h00m\n{attention_banner.PICK}"
    )
