"""
The banner above the pinned question: what it counts, what it leaves to the card,
what it says, and what a click does.

The pure half (``attention_banner.banner``) is called on real snapshots; the draw is
against a mocked imgui and shows which string reached it and what a click moved.
Nothing here has been seen drawn.
"""

from __future__ import annotations

import dataclasses
from typing import Any, TypeVar
from unittest.mock import MagicMock

import pytest

from pptmstr.intents import AgentSpawned, DecisionAnswered
from pptmstr.model import (
    ApprovalNeeded,
    CheckInDue,
    DecisionOwed,
    Obligation,
    ObligationKind,
    PeerMailHeld,
    QuestionPending,
    Snapshot,
)
from pptmstr.store import Store
from pptmstr.ui import attention_banner, widgets
from tests.conftest import draw_through
from tests.test_decision_view import OTHER, ROOT, team
from tests.test_question_card import raised
from tests.test_rail import approval, check_in_due, command, failure, peer_question

NOW = 40_000.0
HOUR = 3600.0
_O = TypeVar("_O", bound=Obligation)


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


def test_the_focused_sessions_own_questions_are_the_cards_and_are_not_counted() -> None:
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0)
    raised(store, "d-2", at=6.0, raised_at=6.0)

    assert attention_banner.banner(store.snapshot(), "s1", NOW) is None


def test_a_question_of_another_session_is_counted_as_one_in_another_session() -> None:
    store = team()
    raised(store, "d-o", at=NOW - 90.0, raised_at=5.0, asker=OTHER)

    assert line(store.snapshot(), "s1") == "1 question elsewhere, oldest 1m30s"
    # Focused on the asker's own session, it is the card's.
    assert line(store.snapshot(), "s2") is None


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


def test_the_focused_sessions_own_approvals_are_counted_since_the_card_shows_none() -> None:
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


def test_the_oldest_is_never_the_cards_own_question() -> None:
    store = team()
    raised(store, "d-1", at=1.0, raised_at=1.0)
    snap = with_rows(store, aged(approval(OTHER), 5.0))

    shown = attention_banner.banner(snap, "s1", NOW)

    assert shown is not None
    assert not isinstance(shown.oldest, DecisionOwed)
    assert isinstance(shown.oldest, ApprovalNeeded)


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
