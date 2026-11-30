"""
NEEDS YOU's words for a pause's due check-in (``model.CheckInDue``): the row's
body, what the keys do over it, and what is said when it leaves.
"""

from __future__ import annotations

from pptmstr.channels.records import THE_OPERATOR, PauseParty
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    ChannelLinked,
    LinkCheckInDue,
    LinkPaused,
    LinkPauseLifted,
)
from pptmstr.model import AgentState, CheckInDue, NodeId, Snapshot
from pptmstr.store import _apply
from pptmstr.ui import detail, inbox

S, Z = "s", "z"
CHECK_IN = 2_000_000_000.0


def _due(owner: PauseParty, by: NodeId | None) -> tuple[Snapshot, CheckInDue]:
    """``s`` paused on #brand, ``owner`` owning it, ``z`` ended when it came due."""
    snap = Snapshot.empty()
    for sid in (S, Z):
        snap, _ = _apply(snap, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    snap, _ = _apply(snap, ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), 1.0)
    snap, _ = _apply(snap, LinkPaused("k1", S, "the PR merges", owner, CHECK_IN, "", 2.0, by), 2.0)
    if owner == Z:
        snap, _ = _apply(snap, AgentFinished((Z, None), AgentState.DONE, 3.0), 3.0)
    snap, _ = _apply(snap, LinkCheckInDue("k1", 2.0, CHECK_IN), 4.0)
    (row,) = [o for o in snap.needs_you if isinstance(o, CheckInDue)]
    return snap, row


def test_an_operator_owned_row_says_it_is_the_operators_and_what_ends_it() -> None:
    snap, row = _due(THE_OPERATOR, None)
    body = inbox.check_in_body(snap, row)
    assert body.startswith("The pause on #brand, on the lead of")
    assert "You own it" in body
    assert "renewed with a new check-in or lifted" in body
    assert "cannot be dismissed" in body
    assert "the PR merges" not in body, "the row carries no text a lead or the operator wrote"


def test_a_member_owned_row_names_the_owner_that_could_not_be_woken() -> None:
    snap, row = _due(Z, (S, None))
    assert row.node == (Z, None)
    body = inbox.check_in_body(snap, row)
    assert "Its owner is the lead of" in body and "could not be woken" in body


def test_the_row_offers_no_key_and_no_dismiss() -> None:
    _, row = _due(THE_OPERATOR, None)
    hint = inbox.keys_hint(row)
    assert "no key acts here" in hint and "dismiss" not in hint


def test_when_it_leaves_the_pane_says_why_it_can_have_gone() -> None:
    snap, row = _due(THE_OPERATOR, None)
    lifted, _ = _apply(snap, LinkPauseLifted("k1", 5.0), 5.0)
    assert [o for o in lifted.needs_you if isinstance(o, CheckInDue)] == []
    line = inbox.departure_line(lifted, row)
    assert line.startswith("the check-in you were on - #brand - is no longer due")
    assert "renewed or lifted" in line
    assert inbox.check_in_body(lifted, row) == "The pause on #brand is no longer in force."


def test_detail_labels_the_kind_and_copies_the_summary() -> None:
    snap, row = _due(THE_OPERATOR, None)
    text = detail.plain_text(snap, row, frozenset())
    assert text.startswith("has a pause's check-in due: ")
    assert row.summary in text
