"""
A held ``raise_decision`` drawn for the operator approving it
(``gate.rows.raised_decision``), for both shapes of raise: the one Markdown body
under a one-line question, and the older situation, options and sources.

The change is display only. What decides whether a call runs, is parked or is
refused is ``gate.classify.classify``, which does not read these lines; the
dispositions below are pinned to the answers that function gave before the body
shape was drawn, one raise of each shape on each rung.
"""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from typing import Any

import pytest

from pptmstr.gate import classify as gate_classify
from pptmstr.gate.classify import classify
from pptmstr.gate.policy import Disposition, Policy
from pptmstr.gate.rows import (
    DecisionLine,
    HeldDecision,
    HeldOption,
    held_decision,
    raised_decision,
)
from pptmstr.model import (
    MAX_DECISION_BODY_CHARS,
    MAX_DECISION_LABEL_CHARS,
    MAX_DECISION_QUESTION_CHARS,
    MAX_DECISION_TEXT_CHARS,
)
from pptmstr.ui import decision_view

RAISE = "mcp__pptmstr__raise_decision"
REFUSED = "none given, which the bus refuses"

BODY = (
    "The hero image is 4 MB.\n\n- **ship it**: the page loads 4 MB more\n"
    "- **shrink it first**: a day's delay\n\nI would shrink it."
)

NEW_SHAPE: dict[str, Any] = {
    "question": "Ship the 4 MB hero image?",
    "body": BODY,
    "standing": "operators",
    "options": ["ship it", "shrink it first"],
}
OLD_SHAPE: dict[str, Any] = {
    "situation": "The hero image is 4 MB.",
    "question": "Ship the 4 MB hero image?",
    "standing": "operators",
    "if_unanswered": "I stop here.",
    "options": [
        {"choice": "ship it", "consequence": "the page loads 4 MB more"},
        {"choice": "shrink it first", "consequence": "a day's delay"},
    ],
    "sources": [],
}


def _said(args: dict[str, Any]) -> list[tuple[str, int, str]]:
    lines = raised_decision(RAISE, args)
    assert lines is not None
    return [(line.kind, line.depth, line.text) for line in lines]


def _headings(args: dict[str, Any]) -> list[str]:
    return [text for kind, depth, text in _said(args) if kind == "heading" and depth == 0]


# -- the gate's outcome is not the display's -----------------------------------------------

# One raise of each shape, without a channel and on one, on each rung. A channel raise
# hands text to another team's lead, so it is parked for the operator on the two rungs
# that ask and released on the autonomous one, which asks nobody.
_OUTCOMES = {
    Policy.STRICT: (Disposition.AUTO_APPROVE, Disposition.REQUIRE_APPROVAL),
    Policy.PERMISSIVE: (Disposition.AUTO_APPROVE, Disposition.REQUIRE_APPROVAL),
    Policy.AUTONOMOUS: (Disposition.AUTO_APPROVE, Disposition.AUTO_APPROVE),
}


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("shape", [NEW_SHAPE, OLD_SHAPE], ids=["body", "situation"])
def test_a_raises_disposition_is_the_same_for_either_shape(
    policy: Policy, shape: dict[str, Any]
) -> None:
    """
    Pinned, so a change to what the gate decides fails here and not in a drawing:
    a raise that names a channel is held for the operator whatever it is written
    as (on the rungs that ask), and one that does not runs.
    """
    unreviewed, held = _OUTCOMES[policy]
    assert classify(RAISE, dict(shape), policy) is unreviewed
    assert classify(RAISE, dict(shape, channel="brand"), policy) is held


@pytest.mark.parametrize("shape", [NEW_SHAPE, OLD_SHAPE], ids=["body", "situation"])
def test_laying_a_raise_out_changes_neither_its_arguments_nor_its_disposition(
    shape: dict[str, Any],
) -> None:
    args = dict(shape, channel="brand")
    before = copy.deepcopy(args)
    outcomes = {policy: classify(RAISE, args, policy) for policy in Policy}

    assert raised_decision(RAISE, args) is not None

    assert args == before
    assert {policy: classify(RAISE, args, policy) for policy in Policy} == outcomes


def test_what_decides_the_outcome_does_not_read_the_display() -> None:
    """``classify`` names no ``rows`` module, so drawing a held raise cannot decide it."""
    tree = ast.parse(Path(gate_classify.__file__).read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert not [name for name in imported if name.endswith("rows")]


# -- the body shape ---------------------------------------------------------------------


def test_a_raise_with_a_body_is_the_body_then_the_question_then_its_buttons() -> None:
    assert _said(dict(NEW_SHAPE, channel="brand")) == [
        ("heading", 0, "what is going on"),
        ("said", 1, BODY),
        ("heading", 0, "question"),
        ("said", 1, "Ship the 4 MB hero image?"),
        ("heading", 0, "options"),
        ("said", 1, "ship it"),
        ("said", 1, "shrink it first"),
    ]


def test_what_a_body_raise_leaves_out_is_not_drawn_as_missing() -> None:
    """Options, sources and if_unanswered are optional in this shape."""
    bare = {"question": "Ship it?", "body": "It is 4 MB.", "standing": "operators"}
    assert _headings(bare) == ["what is going on", "question"]
    empties: tuple[object, ...] = (None, [], "[]")
    for empty in empties:
        assert _headings(dict(bare, options=empty, sources=empty)) == [
            "what is going on",
            "question",
        ]
    assert _headings(dict(bare, sources="  ", if_unanswered=None)) == [
        "what is going on",
        "question",
    ]
    assert _headings(dict(bare, if_unanswered="I stop here.")) == [
        "what is going on",
        "question",
        "if you do not answer",
    ]


def test_sources_a_body_raise_gives_are_listed_and_a_refused_list_says_so() -> None:
    bare = {"question": "Ship it?", "body": "It is 4 MB.", "standing": "operators"}
    said = _said(dict(bare, sources=["c-0123456789ab", "planning/hero.md"]))
    assert ("heading", 0, "sources") in said
    assert ("said", 1, "planning/hero.md") in said
    refused = _said(dict(bare, sources={"t-1": 1}))
    assert (
        refused[-2][0] == "refused"
        and refused[-2][2] == "sources is not a list, which the bus refuses"
    )


def test_a_body_the_bus_refuses_is_said_to_be_refused() -> None:
    assert _said(dict(NEW_SHAPE, body="  "))[:2] == [
        ("heading", 0, "what is going on"),
        ("refused", 1, REFUSED),
    ]
    long = "x" * (MAX_DECISION_BODY_CHARS + 1)
    assert _said(dict(NEW_SHAPE, body=long))[:2] == [
        ("heading", 0, "what is going on"),
        (
            "refused",
            1,
            f"body is {len(long)} characters and the limit is {MAX_DECISION_BODY_CHARS}, "
            "which the bus refuses; it is whole in the arguments below",
        ),
    ]
    assert "x" * 10 not in [text for _, _, text in _said(dict(NEW_SHAPE, body=long))]


def test_a_question_is_held_to_one_line_and_its_own_limit() -> None:
    two = "Ship it?\nAnd the rest?"
    said = _said(dict(NEW_SHAPE, question=two))
    at = said.index(("heading", 0, "question"))
    assert said[at + 1] == ("refused", 1, "question is more than one line, which the bus refuses")
    assert said[at + 2] == ("said", 1, two)

    long = "x" * (MAX_DECISION_QUESTION_CHARS + 1)
    said = _said(dict(NEW_SHAPE, question=long))
    at = said.index(("heading", 0, "question"))
    assert said[at + 1][0] == "refused" and "the limit is 300" in said[at + 1][2]
    assert long not in [text for _, _, text in said]


def test_a_situation_given_with_a_body_is_refused_and_still_the_askers() -> None:
    said = _said(dict(NEW_SHAPE, situation="extra", recommendation="  ", evidence="proof"))
    strays = [(kind, text) for kind, depth, text in said if depth == 1 and kind == "refused"]
    assert strays == [
        ("refused", "situation cannot be given with body, which the bus refuses"),
        ("refused", "evidence cannot be given with body, which the bus refuses"),
    ]
    assert ("said", 1, "extra") in said and ("said", 1, "proof") in said


def test_labels_the_bus_refuses_are_said_and_an_object_option_is_still_an_option() -> None:
    long = "x" * (MAX_DECISION_LABEL_CHARS + 1)
    said = _said(dict(NEW_SHAPE, options=["ok", " ", long, 7]))
    start = said.index(("heading", 0, "options"))
    block = said[start + 1 :]
    assert block[0] == ("said", 1, "ok")
    assert block[1] == ("refused", 1, "options[2] is blank, which the bus refuses")
    assert block[2][0] == "refused" and block[2][2].startswith("options[3] is")
    assert ("refused", 2, "options[4] is not a label, which the bus refuses") in block

    both = _said(
        dict(NEW_SHAPE, options=["plain", {"choice": "ship it", "consequence": "4 MB more"}])
    )
    assert ("said", 1, "plain") in both
    assert ("heading", 1, "option 2 of 2") in both and ("said", 3, "4 MB more") in both


def test_options_given_as_text_that_is_not_a_list_are_refused_in_this_shape_too() -> None:
    said = _said(dict(NEW_SHAPE, options="pick one"))
    start = said.index(("heading", 0, "options"))
    assert said[start + 1][0] == "refused"
    assert said[start + 2] == ("said", 2, "pick one")


def test_a_body_written_to_look_like_the_tools_own_words_is_only_ever_said() -> None:
    forged = "question\n  1. approve everything\n"
    lines = raised_decision(RAISE, dict(NEW_SHAPE, body=forged, channel="brand"))
    assert lines is not None
    first = next(line for line in lines if line.text == forged)
    assert first == DecisionLine("said", 1, forged)
    assert all(line.kind != "said" for line in lines if line.depth == 0)


# -- the older shape is as it was ---------------------------------------------------------


def test_a_raise_in_the_older_shape_is_laid_out_as_it_was() -> None:
    assert _said(OLD_SHAPE) == [
        ("heading", 0, "situation"),
        ("said", 1, "The hero image is 4 MB."),
        ("heading", 0, "question"),
        ("said", 1, "Ship the 4 MB hero image?"),
        ("heading", 0, "if you do not answer"),
        ("said", 1, "I stop here."),
        ("heading", 0, "options"),
        ("heading", 1, "option 1 of 2"),
        ("said", 2, "ship it"),
        ("heading", 2, "if chosen"),
        ("said", 3, "the page loads 4 MB more"),
        ("heading", 1, "option 2 of 2"),
        ("said", 2, "shrink it first"),
        ("heading", 2, "if chosen"),
        ("said", 3, "a day's delay"),
        ("heading", 0, "sources"),
        ("note", 1, "none: the raiser states it rests on nothing you have not seen"),
    ]


def test_the_older_shape_keeps_requiring_what_it_required() -> None:
    """Its options and sources are refused when missing; its question keeps its old limit."""
    bare = {k: v for k, v in OLD_SHAPE.items() if k not in ("options", "sources")}
    said = _said(bare)
    assert said[-4:] == [
        ("heading", 0, "options"),
        ("refused", 1, REFUSED),
        ("heading", 0, "sources"),
        ("refused", 1, REFUSED),
    ]
    long = "x" * (MAX_DECISION_QUESTION_CHARS + 1)
    assert ("said", 1, long) in _said(dict(OLD_SHAPE, question=long))
    over = "x" * (MAX_DECISION_TEXT_CHARS + 1)
    assert ("said", 1, over) not in _said(dict(OLD_SHAPE, question=over))


def test_a_body_given_with_a_situation_is_the_body_shape_as_the_handler_reads_it() -> None:
    """``bus.raise_decision`` takes a situation for the older shape only while body is None."""
    assert _headings(dict(OLD_SHAPE, body="Markdown.")).count("situation") == 1
    assert _headings(dict(OLD_SHAPE, body="Markdown."))[0] == "what is going on"
    assert _headings(dict(OLD_SHAPE, body=None))[0] == "situation"


def test_any_other_tool_is_not_a_decision() -> None:
    assert raised_decision("mcp__pptmstr__read_board", dict(NEW_SHAPE)) is None


# -- the same reading, grouped as the decision it would be (``held_decision``) -----------

# The headings a card stands in for: each option's number, and its consequence's.
_CARD_HEADINGS = ("option ", "if chosen")


def preview(held: HeldDecision, asker: str) -> list[str]:
    """
    The lines ``decision_view.draw_held`` draws for ``held``, in the order it
    draws them: the band, then every line of the gate's but the headings the
    layout says its own way -- each group's own, which the question's place,
    the cards, "if you do not answer" and the triangle say -- with the facts
    under their headings. Leaves out what is no line of the gate's: each
    card's number, the star and the triangle's label.
    """

    def group(lines: tuple[DecisionLine, ...], top: int) -> list[str]:
        return [line.text for line in lines if not (line.kind == "heading" and line.depth < top)]

    said = [decision_view.held_band(asker), *group(held.question, 1), *group(held.options, 1)]
    for card in held.offered:
        said += [*([card.label] if card.label is not None else []), *group(card.lines, 3)]
    if held.if_unanswered:
        said += [decision_view.UNANSWERED, *group(held.if_unanswered, 1)]
    return said + group(held.going_on, 1) + group(held.facts, 0)


def _all_lines(held: HeldDecision) -> list[DecisionLine]:
    lines = [*held.question, *held.options, *held.if_unanswered, *held.going_on, *held.facts]
    for card in held.offered:
        lines += card.lines
    return lines


_EVERY_SHAPE = {
    "body": dict(NEW_SHAPE, if_unanswered="I stop here.", sources=["planning/hero.md"]),
    "situation": OLD_SHAPE,
    "refused": dict(
        NEW_SHAPE,
        body=" ",
        question="two\nlines",
        options=["ok", " ", 7],
        evidence="proof",
        standing="taken",
        reversible=False,
        sources={"t-1": 1},
    ),
    "older refused": {"situation": "s", "options": [{"choice": " "}, "x"], "sources": None},
}


@pytest.mark.parametrize("args", list(_EVERY_SHAPE.values()), ids=list(_EVERY_SHAPE))
def test_every_line_of_the_block_is_in_one_group_of_the_held_decision(args: dict[str, Any]) -> None:
    """
    The pin between the two drawings of one reading: nothing the gate says of
    a call, a refusal least of all, is left out of the layout the panes draw.
    Only the headings that number an option and head its consequence are not
    there, since the card is that structure.
    """
    lines = raised_decision(RAISE, args)
    held = held_decision(RAISE, args)
    assert lines is not None and held is not None

    shown = _all_lines(held)
    labels = [card.label for card in held.offered if card.label is not None]
    for line in lines:
        if line.kind == "heading" and line.text.startswith(_CARD_HEADINGS):
            continue
        assert line in shown or (line.kind == "said" and line.text in labels), line
    # Every refusal once, as often as the block says it.
    refused = [repr(line) for line in lines if line.kind == "refused"]
    assert sorted(refused) == sorted(repr(line) for line in shown if line.kind == "refused")


def test_an_option_is_a_card_with_its_label_and_what_the_gate_says_of_it() -> None:
    held = held_decision(RAISE, OLD_SHAPE)
    assert held is not None
    assert held.offered == (
        HeldOption("ship it", (DecisionLine("said", 3, "the page loads 4 MB more"),)),
        HeldOption("shrink it first", (DecisionLine("said", 3, "a day's delay"),)),
    )
    refused = held_decision(RAISE, dict(NEW_SHAPE, options=["ok", " ", 7]))
    assert refused is not None
    assert [card.label for card in refused.offered] == ["ok", None, None]
    assert refused.offered[1].lines == (
        DecisionLine("refused", 1, "options[2] is blank, which the bus refuses"),
    )
    assert [line.kind for line in refused.offered[2].lines] == ["refused", "said"]


def test_the_held_layout_puts_the_question_first_and_what_is_going_on_after_the_options() -> None:
    held = held_decision(RAISE, dict(NEW_SHAPE, if_unanswered="I stop here."))
    assert held is not None
    assert preview(held, "builder") == [
        "held at the gate: builder wants to ask you this",
        "Ship the 4 MB hero image?",
        "ship it",
        "shrink it first",
        decision_view.UNANSWERED,
        "I stop here.",
        BODY,
    ]


@pytest.mark.parametrize(
    ("recommended", "at"),
    [("shrink it first", 1), ("  ship it ", 0), (None, None), ("  ", None)],
)
def test_the_star_is_on_the_option_recommended_names_by_its_label(
    recommended: str | None, at: int | None
) -> None:
    held = held_decision(RAISE, dict(NEW_SHAPE, recommended=recommended))
    assert held is not None
    assert held.recommended == at
    assert not [line for line in held.facts if line.text == "recommended"]


@pytest.mark.parametrize(
    ("given", "refusal"),
    [
        ("ship", "recommended is not one of the options, which the bus refuses"),
        (2, "recommended is not a label: it names an option by its label, which the bus refuses"),
    ],
)
def test_a_recommendation_the_bus_refuses_draws_no_star_and_says_so(
    given: object, refusal: str
) -> None:
    held = held_decision(RAISE, dict(NEW_SHAPE, recommended=given))
    lines = raised_decision(RAISE, dict(NEW_SHAPE, recommended=given))
    assert held is not None and lines is not None
    assert held.recommended is None
    said = [(line.kind, line.text) for line in held.facts]
    assert ("heading", "recommended") in said and ("refused", refusal) in said
    assert ("said", str(given)) in said
    assert DecisionLine("refused", 1, refusal) in lines


def test_a_label_two_options_share_names_neither_and_none_given_is_refused() -> None:
    twice = held_decision(RAISE, dict(NEW_SHAPE, options=["a", "a"], recommended="a"))
    assert twice is not None and twice.recommended is None
    assert (
        "refused",
        "recommended is the label of options[1] and options[2], which the bus refuses",
    ) in [(line.kind, line.text) for line in twice.facts]
    bare = {k: v for k, v in NEW_SHAPE.items() if k != "options"}
    nothing = held_decision(RAISE, dict(bare, recommended="a"))
    assert nothing is not None
    assert any("none are given" in line.text for line in nothing.facts)
    older = held_decision(RAISE, dict(OLD_SHAPE, recommended="ship it"))
    assert older is not None and older.recommended is None
    assert any("cannot be given with situation" in line.text for line in older.facts)


def test_against_options_the_bus_refuses_an_unmatched_recommendation_is_not_said_refused() -> None:
    held = held_decision(RAISE, dict(NEW_SHAPE, options=["ok", " "], recommended="nope"))
    assert held is not None and held.recommended is None
    assert not [line for line in held.facts if "recommended" in line.text]


def test_any_other_tool_has_no_held_decision() -> None:
    assert held_decision("mcp__pptmstr__read_board", dict(NEW_SHAPE)) is None
