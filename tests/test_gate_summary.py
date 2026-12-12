"""
What the approval gate shows of a parked ``raise_decision``: its situation,
question, what happens unanswered, options with their consequences, and
sources, laid out as the decision pane orders them (``gate.rows.raised_decision``).

A channel raise parks before the handler reads it, so the gate cannot assume the
handler's refusals have happened: a missing or malformed field reaches this
block, and has to read as refused rather than as empty.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from pptmstr.gate.park import summarize
from pptmstr.gate.rows import SOURCES_CHECKED_LATER, DecisionLine, held_decision, raised_decision
from pptmstr.model import (
    MAX_DECISION_CHOICE_CHARS,
    MAX_DECISION_CONSEQUENCE_CHARS,
    MAX_DECISION_OPTIONS,
    MAX_DECISION_SOURCES,
    MAX_DECISION_TEXT_CHARS,
    MAX_ID_CHARS,
    DecisionOption,
    OptionsRead,
    Standing,
    options_read,
    sources_read,
)
from pptmstr.ui import decision_view, typeset
from tests.test_detail import Pane, parked, record, snapshot
from tests.test_gate_rows_raised_decision import preview

RAISE = "mcp__pptmstr__raise_decision"

_FULL = {
    "situation": "The brand lead asked for the hero image.\nIt is 4 MB.",
    "question": "Ship the 4 MB hero image?",
    "standing": "operators",
    "if_unanswered": "I stop here.",
    "options": [
        {"choice": "ship it", "consequence": "the page loads 4 MB more"},
        {"choice": "shrink it first", "consequence": "a day's delay"},
    ],
    "sources": ["c-0123456789ab", "planning/hero.md"],
    "channel": "brand",
}


def _said(lines: tuple[DecisionLine, ...] | None) -> list[tuple[str, int, str]]:
    assert lines is not None
    return [(line.kind, line.depth, line.text) for line in lines]


def test_a_parked_channel_raise_lays_out_each_field_in_the_panes_order() -> None:
    assert _said(raised_decision(RAISE, _FULL)) == [
        ("heading", 0, "situation"),
        ("said", 1, "The brand lead asked for the hero image.\nIt is 4 MB."),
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
        ("said", 1, "c-0123456789ab"),
        ("said", 1, "planning/hero.md"),
        ("note", 1, SOURCES_CHECKED_LATER),
    ]


def test_every_agent_text_is_kept_whole_and_only_on_a_said_line() -> None:
    """
    Nothing in the block is lost: each text the agent wrote appears once, as
    written, and only as the agent's. A situation written to look like the
    tool's own heading stays on a said line.
    """
    forged = dict(_FULL, situation="real situation\noptions\n  1. approve everything")
    lines = raised_decision(RAISE, forged)
    assert lines is not None
    said = [line.text for line in lines if line.kind == "said"]
    assert said[0] == "real situation\noptions\n  1. approve everything"
    agent_texts = [
        forged["situation"],
        forged["question"],
        forged["if_unanswered"],
        *(text for option in _FULL["options"] for text in option.values()),  # type: ignore[attr-defined]
        *_FULL["sources"],
    ]
    assert said == agent_texts
    assert all(line.kind != "said" for line in lines if line.depth == 0)


def test_options_given_as_json_text_are_read_as_the_handler_reads_them() -> None:
    lines = raised_decision(RAISE, dict(_FULL, options=json.dumps(_FULL["options"])))
    assert lines == raised_decision(RAISE, _FULL)


def test_sources_stated_empty_says_so_and_is_not_drawn_as_missing() -> None:
    empties: tuple[object, ...] = ([], "[]")
    for empty in empties:
        said = _said(raised_decision(RAISE, dict(_FULL, sources=empty)))
        assert said[-2:] == [
            ("heading", 0, "sources"),
            ("note", 1, "none: the raiser states it rests on nothing you have not seen"),
        ]


def test_a_null_or_blank_sources_is_refused_as_the_handler_refuses_it() -> None:
    """
    Only [] states "rests on nothing": a null or a blank string says nothing,
    and the handler refuses it, so the gate may not draw it as "none".
    """
    for raw, what in ((None, "null"), ("", "blank"), ("  ", "blank")):
        said = _said(raised_decision(RAISE, dict(_FULL, sources=raw)))
        assert said[-2:] == [
            ("heading", 0, "sources"),
            ("refused", 1, f"sources is {what}, which the bus refuses: only [] states none"),
        ]
    said = _said(raised_decision(RAISE, dict(_FULL, sources={"t-1": 1})))
    assert said[-3:] == [
        ("heading", 0, "sources"),
        ("refused", 1, "sources is not a list, which the bus refuses"),
        ("said", 1, repr({"t-1": 1})),
    ]


def test_named_sources_say_they_are_checked_only_when_raised() -> None:
    """
    R3 and R8 are checked against the store when the raise is handled; this
    block is pure and cannot, so it says so rather than imply the ids are fine.
    """
    said = _said(raised_decision(RAISE, dict(_FULL, sources=["dq-0123456789ab"])))
    assert said[-1] == ("note", 1, SOURCES_CHECKED_LATER)
    assert "unknown" in SOURCES_CHECKED_LATER and "still open" in SOURCES_CHECKED_LATER


@pytest.mark.parametrize(
    ("standing", "reversible", "refused"),
    [
        ("taken", False, True),
        ("taken", "no", True),
        (" 'Taken' ", "false", True),
        ("taken", None, False),
        ("taken", True, False),
        ("operators", False, False),
    ],
)
def test_a_taken_decision_that_cannot_be_undone_is_shown_refused_before_approval(
    standing: str, reversible: object, refused: bool
) -> None:
    """R5, from the arguments alone, read by the rule the handler refuses by."""
    from pptmstr.bus import _stated_reversible, _stated_standing

    said = _said(raised_decision(RAISE, dict(_FULL, standing=standing, reversible=reversible)))
    shown = [
        ("heading", 0, "standing"),
        (
            "refused",
            1,
            "'taken' with reversible false, which the bus refuses: what cannot be undone "
            "is asked before it is done",
        ),
    ]
    at = said.index(("heading", 0, "options"))
    assert (said[at - 2 : at] == shown) is refused
    assert (("heading", 0, "standing") in said) is refused
    bus_refuses = (
        _stated_standing(standing) is Standing.TAKEN and _stated_reversible(reversible)[0] is False
    )
    assert bus_refuses is refused


def test_sources_are_said_once_each_and_stripped_as_the_handler_files_them() -> None:
    said = _said(raised_decision(RAISE, dict(_FULL, sources=[" t-1 ", "t-1", "dq-2"])))
    assert said[-4:-1] == [("heading", 0, "sources"), ("said", 1, "t-1"), ("said", 1, "dq-2")]
    said = _said(raised_decision(RAISE, dict(_FULL, sources="dq-2")))
    assert said[-3:-1] == [("heading", 0, "sources"), ("said", 1, "dq-2")]


def test_a_raise_with_neither_a_body_nor_a_situation_reads_as_refused_never_as_empty() -> None:
    """
    A parked call is read before the handler runs, so a raise missing what it
    needs can be what the operator is asked to approve. Approving it raises
    nothing, and the block says why: the handler refuses it for its missing body
    (``bus.raise_decision``), so that is the field this block names, and the
    options and sources a raise with a body may leave out are not drawn as missing.
    """
    bare = {"question": "ship it?", "standing": "operators", "if_unanswered": "I wait"}
    assert _said(raised_decision(RAISE, dict(bare, channel="brand"))) == [
        ("heading", 0, "what is going on"),
        ("refused", 1, "none given, which the bus refuses"),
        ("heading", 0, "question"),
        ("said", 1, "ship it?"),
        ("heading", 0, "if you do not answer"),
        ("said", 1, "I wait"),
    ]


def test_blank_texts_are_refused_and_a_text_over_the_limit_is_not_drawn() -> None:
    long = "x" * (MAX_DECISION_TEXT_CHARS + 1)
    said = _said(raised_decision(RAISE, dict(_FULL, if_unanswered="  ", question=long)))
    assert said[:6] == [
        ("heading", 0, "situation"),
        ("said", 1, _FULL["situation"]),
        ("heading", 0, "question"),
        (
            "refused",
            1,
            f"question is {MAX_DECISION_TEXT_CHARS + 1} characters and the limit is "
            f"{MAX_DECISION_TEXT_CHARS}, which the bus refuses; it is whole in the "
            "arguments below",
        ),
        ("heading", 0, "if you do not answer"),
        ("refused", 1, "none given, which the bus refuses"),
    ]


def test_options_the_handler_refuses_by_shape_say_why() -> None:
    def options(raw: object) -> list[tuple[str, int, str]]:
        said = _said(raised_decision(RAISE, dict(_FULL, options=raw)))
        start = said.index(("heading", 0, "options"))
        return said[start + 1 : said.index(("heading", 0, "sources"))]

    one = [{"choice": "a", "consequence": "b"}]
    assert options(one) == [
        ("refused", 1, "options has 1 choice and needs 2 to 4, which the bus refuses"),
        ("heading", 1, "option 1 of 1"),
        ("said", 2, "a"),
        ("heading", 2, "if chosen"),
        ("said", 3, "b"),
    ]
    many = one * (MAX_DECISION_OPTIONS + 1)
    assert options(many)[0] == (
        "refused",
        1,
        f"options has {MAX_DECISION_OPTIONS + 1} choices and needs 2 to 4, which the bus refuses",
    )
    assert options("not json") == [
        ("refused", 1, "options is not a list of choices, which the bus refuses"),
        ("said", 2, "not json"),
    ]
    assert options({"choice": "a"}) == [
        ("refused", 1, "options is not a list of choices, which the bus refuses"),
        ("said", 2, repr({"choice": "a"})),
    ]
    assert options(["ship", {"choice": "  ", "consequence": "c"}]) == [
        ("heading", 1, "option 1 of 2"),
        ("refused", 2, "options[1] is not an object, which the bus refuses"),
        ("said", 3, "ship"),
        ("heading", 1, "option 2 of 2"),
        ("refused", 2, "options[2] has no choice, which the bus refuses"),
        ("heading", 2, "if chosen"),
        ("said", 3, "c"),
    ]
    over = "c" * (MAX_DECISION_CHOICE_CHARS + 1)
    assert options([{"choice": over, "consequence": "x"}, one[0]])[1] == (
        "refused",
        2,
        f"options[1].choice is {MAX_DECISION_CHOICE_CHARS + 1} characters and the limit is "
        f"{MAX_DECISION_CHOICE_CHARS}, which the bus refuses; it is whole in the "
        "arguments below",
    )


def test_sources_the_handler_refuses_say_why() -> None:
    def sources(raw: object) -> list[tuple[str, int, str]]:
        said = _said(raised_decision(RAISE, dict(_FULL, sources=raw)))
        return said[said.index(("heading", 0, "sources")) + 1 :]

    assert sources(["t-1", 7]) == [
        ("refused", 1, "an entry of sources is not text, which the bus refuses"),
        ("said", 1, "t-1"),
        ("said", 1, "7"),
    ]
    assert sources(["a reason in words"]) == [
        ("refused", 1, "an entry of sources is not an id or a path, which the bus refuses"),
        ("said", 1, "a reason in words"),
    ]
    named = [f"t-{n}" for n in range(MAX_DECISION_SOURCES + 1)]
    assert sources(named)[0] == (
        "refused",
        1,
        f"sources names {MAX_DECISION_SOURCES + 1} items and the limit is {MAX_DECISION_SOURCES}, "
        "which the bus refuses",
    )
    assert [text for _, _, text in sources(named)[1:]] == named


def test_only_a_raise_has_the_block() -> None:
    assert raised_decision("mcp__pptmstr__send_to_peer", _FULL) is None
    assert raised_decision("Bash", {"command": "ls"}) is None


def test_the_queue_row_counts_the_options_and_keeps_the_question_as_its_subject() -> None:
    assert summarize(RAISE, _FULL, reaches="session z") == (
        "decision read by the lead on #brand (session z) · 2 options: Ship the 4 MB hero image?"
    )
    # A raise whose options cannot be counted says nothing of them on the row;
    # the block in DETAIL says why.
    for unreadable in ({}, {"options": "not json"}, {"options": {"choice": "a"}}):
        old = {"question": "ship it?", "channel": "brand", **unreadable}
        assert summarize(RAISE, old, reaches="session z") == (
            "decision read by the lead on #brand (session z): ship it?"
        )


_OPTION_SHAPES: list[object] = [
    None,
    "not json",
    "null",
    "{}",
    json.dumps([{"choice": "a", "consequence": "b"}] * 2),
    {"choice": "a"},
    [],
    [{"choice": "a", "consequence": "b"}],
    [{"choice": "a", "consequence": "b"}] * 2,
    [{"choice": "a", "consequence": "b"}] * (MAX_DECISION_OPTIONS + 1),
    ["ship", {"choice": "a", "consequence": "b"}],
    [{"choice": " ", "consequence": "b"}, {"choice": "a", "consequence": "b"}],
    [{"choice": "a"}, {"choice": "a", "consequence": "b"}],
    [{"choice": 3, "consequence": "b"}, {"choice": "a", "consequence": "b"}],
    [{"choice": "c" * (MAX_DECISION_CHOICE_CHARS + 1), "consequence": "b"}] * 2,
    [{"choice": "a", "consequence": "c" * (MAX_DECISION_CONSEQUENCE_CHARS + 1)}] * 2,
]

_SOURCE_SHAPES: list[object] = [
    [],
    None,
    "",
    "  ",
    "[]",
    "null",
    json.dumps(["t-1", "planning/a.md"]),
    json.dumps(["t-1", 7]),
    5,
    True,
    "dq-1",
    ["t-1", "t-1 "],
    ["t-1", 7],
    ["two words"],
    [f"t-{n}" for n in range(MAX_DECISION_SOURCES + 1)],
    ["x" * 201],
    ("t-1", "planning/a.md"),
    ["", " "],
    {"t-1": 1},
    [f"t-{n}" for n in range(MAX_DECISION_SOURCES + 1)] + ["two words"],
]


def _refused(lines: tuple[DecisionLine, ...] | None, heading: str, until: str | None) -> bool:
    assert lines is not None
    start = lines.index(DecisionLine("heading", 0, heading))
    end = len(lines) if until is None else lines.index(DecisionLine("heading", 0, until))
    return any(line.kind == "refused" for line in lines[start:end])


def test_the_gate_refuses_options_exactly_where_the_handler_does() -> None:
    """
    Both read ``model.options_read`` and word what it finds each in its own
    way; this holds the two wordings to the one reading, end to end.
    """
    from pptmstr.bus import _stated_options

    for raw in _OPTION_SHAPES:
        _, refusal = _stated_options(raw)
        shown = raised_decision(RAISE, dict(_FULL, options=raw))
        assert _refused(shown, "options", "sources") == (refusal is not None), raw


def test_the_gate_refuses_sources_exactly_where_the_handler_does() -> None:
    from pptmstr.bus import _stated_sources

    for raw in _SOURCE_SHAPES:
        named, refusal = _stated_sources(raw, True)
        shown = raised_decision(RAISE, dict(_FULL, sources=raw))
        assert _refused(shown, "sources", None) == (refusal is not None), raw
        if refusal is None:
            assert shown is not None
            listed = shown[shown.index(DecisionLine("heading", 0, "sources")) + 1 :]
            assert tuple(line.text for line in listed if line.kind == "said") == named
    _, refusal = _stated_sources(None, False)
    absent = {k: v for k, v in _FULL.items() if k != "sources"}
    assert refusal is not None and _refused(raised_decision(RAISE, absent), "sources", None)


def test_the_shared_reading_of_options_reads_every_entry_and_finds_each_fault() -> None:
    """
    ``options_read`` is what the bus and the gate both read. The gate shows
    every entry, so a fault in one entry must not stop the next being read; a
    missing text is that and not also too long; JSON text that parses to
    something other than a list was given, and is not a list.
    """
    over = "c" * (MAX_DECISION_CHOICE_CHARS + 1)
    read = options_read(
        json.dumps(
            ["ship", {"choice": " ", "consequence": "b"}, {"choice": over, "consequence": 3}]
        )
    )
    assert read.given and read.offered is not None and read.counted
    first, second, third = read.offered
    assert first.texts is None and first.given == "ship" and first.option is None
    assert second.texts is not None
    assert [(t.key, t.fault) for t in second.texts] == [
        ("choice", "missing"),
        ("consequence", None),
    ]
    assert third.texts is not None
    assert [(t.key, t.text, t.fault) for t in third.texts] == [
        ("choice", over, "too long"),
        ("consequence", "", "missing"),
    ]
    assert read.options is None

    assert options_read(None) == OptionsRead(given=False, offered=None)
    assert options_read("null") == OptionsRead(given=True, offered=None)
    good = {"choice": " a ", "consequence": "b\nc"}
    assert options_read((good, good)).options == (DecisionOption(" a ", "b\nc"),) * 2
    assert options_read([good] * (MAX_DECISION_OPTIONS + 1)).options is None


@pytest.mark.parametrize(
    ("raw", "given", "named", "fault"),
    [
        (None, False, (), "missing"),
        (None, True, (), "null"),
        ("", True, (), "blank"),
        (" ", True, (), "blank"),
        ("[]", True, (), None),
        (" [ ] ", True, (), None),
        (json.dumps(["t-1", " t-1"]), True, ("t-1",), None),
        (json.dumps(["t-1", None]), True, (), "not text"),
        ("dq-0123456789ab", True, ("dq-0123456789ab",), None),
        ('"t-1"', True, ('"t-1"',), None),
        ({}, True, (), "not a list"),
        (5, True, (), "not a list"),
        (" t-1 ", True, ("t-1",), None),
        (["t-1", "t-1 ", " "], True, ("t-1",), None),
        (["t-1", None], True, (), "not text"),
        ([f"t-{n}" for n in range(MAX_DECISION_SOURCES + 1)] + ["a b"], True, None, "too many"),
        (["x" * (MAX_ID_CHARS + 1), "a b"], True, None, "too long"),
        (["a b"], True, ("a b",), "not an id"),
    ],
)
def test_the_shared_reading_of_sources_finds_the_first_fault_in_the_bus_order(
    raw: object, given: bool, named: tuple[str, ...] | None, fault: str | None
) -> None:
    read = sources_read(raw, given)
    assert read.fault == fault
    if named is not None:
        assert read.named == named


@pytest.mark.parametrize("typeset_on", [False, True], ids=["native", "typeset"])
def test_detail_draws_the_block_above_the_arguments_under_either_renderer(
    seam: Any, monkeypatch: pytest.MonkeyPatch, typeset_on: bool
) -> None:
    """
    In a real frame: DETAIL heads a parked raise with the decision it would
    be, under its band, every line of the gate's in the layout's order
    (``preview``), and the arguments section after it. A call that is not a
    raise draws no band.
    """
    typeset.configure(typeset=typeset_on)
    raised = parked(RAISE, dict(_FULL))
    other = parked("mcp__pptmstr__send_to_peer", {"channel": "brand", "subject": "s"}, pid="p2")
    snap = snapshot(record(), needs_you=(raised, other))
    rig = Pane(seam, monkeypatch)
    rig.focus.move(snap, 0)

    rig.frame(snap)

    held = held_decision(RAISE, _FULL)
    assert held is not None
    band = decision_view.held_band(decision_view.held_asker(snap, raised.node))
    wanted = preview(held, decision_view.held_asker(snap, raised.node))
    assert wanted[0] == band
    at = -1
    for text in wanted:
        at = rig.said.index(text, at + 1)
    assert rig.said.index("section:arguments") > at

    rig.focus.move(snap, 1)
    rig.said.clear()
    rig.frame(snap)
    assert not [text for text in rig.said if text.startswith("held at the gate")]
