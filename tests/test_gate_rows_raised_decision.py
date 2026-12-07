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
from pptmstr.gate.rows import DecisionLine, raised_decision
from pptmstr.model import (
    MAX_DECISION_BODY_CHARS,
    MAX_DECISION_LABEL_CHARS,
    MAX_DECISION_QUESTION_CHARS,
    MAX_DECISION_TEXT_CHARS,
)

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
    "if_unanswered": "I shrink it first.",
    "options": ["ship it", "shrink it first"],
}
# A body raise with only what the handler requires of it.
BARE: dict[str, Any] = {
    "question": "Ship it?",
    "body": "It is 4 MB.",
    "standing": "operators",
    "if_unanswered": "I stop here.",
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


def test_a_raise_with_a_body_is_the_body_the_question_what_happens_unanswered_and_its_buttons() -> (
    None
):
    assert _said(dict(NEW_SHAPE, channel="brand")) == [
        ("heading", 0, "what is going on"),
        ("said", 1, BODY),
        ("heading", 0, "question"),
        ("said", 1, "Ship the 4 MB hero image?"),
        ("heading", 0, "if you do not answer"),
        ("said", 1, "I shrink it first."),
        ("heading", 0, "options"),
        ("said", 1, "ship it"),
        ("said", 1, "shrink it first"),
    ]


def test_what_a_body_raise_may_leave_out_is_not_drawn_as_missing() -> None:
    """
    Options and sources are optional in this shape.
    """
    required = ["what is going on", "question", "if you do not answer"]
    assert _headings(BARE) == required
    empties: tuple[object, ...] = (None, [], "[]")
    for empty in empties:
        assert _headings(dict(BARE, options=empty, sources=empty)) == required
    assert _headings(dict(BARE, sources="  ")) == required


@pytest.mark.parametrize("given", ["absent", None, "", " \n "])
def test_a_body_raise_without_if_unanswered_is_said_to_be_refused(given: object) -> None:
    """
    The handler refuses it, and a channel raise is held here before the handler
    runs: a row that left it out would be approved and raise nothing.
    """
    args = {k: v for k, v in BARE.items() if k != "if_unanswered"}
    if given != "absent":
        args["if_unanswered"] = given
    said = _said(args)

    at = said.index(("heading", 0, "if you do not answer"))
    assert said[at + 1] == ("refused", 1, REFUSED)


def test_an_if_unanswered_over_its_limit_is_said_to_be_refused_in_this_shape_too() -> None:
    over = "x" * (MAX_DECISION_TEXT_CHARS + 1)
    said = _said(dict(BARE, if_unanswered=over))

    at = said.index(("heading", 0, "if you do not answer"))
    assert said[at + 1][0] == "refused"
    assert f"the limit is {MAX_DECISION_TEXT_CHARS}" in said[at + 1][2]
    assert over not in [text for _, _, text in said]


def test_sources_a_body_raise_gives_are_listed_and_a_refused_list_says_so() -> None:
    bare = BARE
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
