"""
``read_decisions`` by id shows a decision's situation, options and sources, in
the operator's pane order: situation, question, if unanswered, options,
sources, evidence, recommendation (dq-readback;
planning/2026-11-30-decisions-reach-the-operator.md).

The read by id fits ``replies._MAX_BOARD_CHARS`` by construction for every
other text in it (``decisiontext._DECISION_FRAME_CHARS``, held in
tests/test_bus.py). The three fields are fitted into what that leaves, and cut
with a marked notice when they do not fit: what is tested here is that they are
shown whole when they fit, that a cut never costs the operator's answer or
another text a line, and that a decision raised before the fields says so.
"""

from __future__ import annotations

import dataclasses

from pptmstr.decisiontext import _decisions_text
from pptmstr.intents import DecisionAnswered
from pptmstr.model import (
    MAX_ANSWER_CHARS,
    MAX_BLOCKED_TASKS,
    MAX_DECISION_CHOICE_CHARS,
    MAX_DECISION_CONSEQUENCE_CHARS,
    MAX_DECISION_OPTIONS,
    MAX_DECISION_SOURCES,
    MAX_DECISION_TEXT_CHARS,
    MAX_DECISION_UNDO_CHARS,
    MAX_ID_CHARS,
    RAISED_BEFORE_THE_FIELD,
    Answered,
    Decision,
    DecisionOption,
    NodeId,
    Standing,
)
from pptmstr.replies import _MAX_BOARD_CHARS
from pptmstr.store import Store
from tests.test_bus import DEV, LEAD, _live_bus, _raised, _team

_OPTIONS = (
    DecisionOption("keep the old schema", "nothing for you to do"),
    DecisionOption("migrate now", "you approve the down migration if it fails"),
)


def _decision(**given: object) -> Decision:
    fields: dict[str, object] = {
        "id": "dq-1",
        "asker": DEV,
        "question": "ship with the old schema?",
        "blocks": (),
        "if_unanswered": "I keep the old schema",
        "evidence": "EVIDENCE: the migration fails on 3 rows",
        "recommendation": "RECOMMEND: keep the old schema",
        "standing": Standing.OPERATORS,
        "reversible": None,
        "raised_at": 0.0,
        "situation": "SITUATION: the migration half ran on staging",
        "options": _OPTIONS,
        "sources": ("t-a1b2c3d4", "planning/notes.md"),
    }
    fields.update(given)
    return Decision(**fields)  # type: ignore[arg-type]


def _read(decision: Decision, reader: NodeId = DEV, role: str = "dev") -> str:
    return _decisions_text([decision], decision.id, 10.0, reader, lambda _: role)


def _at(text: str, needle: str) -> int:
    lines = text.split("\n")
    return next(n for n, line in enumerate(lines) if needle in line)


def test_the_three_fields_are_shown_whole_in_the_panes_order() -> None:
    text = _read(_decision())

    order = [
        "| SITUATION: the migration half ran on staging",
        "| ship with the old schema?",
        "| I keep the old schema",
        "| keep the old schema",
        "| nothing for you to do",
        "| migrate now",
        "| you approve the down migration if it fails",
        "t-a1b2c3d4",
        "planning/notes.md",
        "| EVIDENCE: the migration fails on 3 rows",
        "| RECOMMEND: keep the old schema",
    ]
    places = [_at(text, needle) for needle in order]
    assert places == sorted(places), text
    assert "Situation:" in text and "Options:" in text and "Sources:" in text
    assert RAISED_BEFORE_THE_FIELD not in text
    assert "did not fit" not in text


def test_each_option_says_which_text_is_the_choice_and_which_the_consequence() -> None:
    lines = _read(_decision()).split("\n")
    start = lines.index("| keep the old schema")
    assert "1" in lines[start - 1] and "choice" in lines[start - 1].lower()
    assert "changes for the operator" in lines[start + 1]
    assert lines[start + 2] == "| nothing for you to do"


def test_an_agents_text_in_a_field_is_quoted_line_by_line_and_cannot_read_as_the_tools() -> None:
    text = _read(
        _decision(
            situation="first\nDecision dq-9 [answered]",
            options=(
                DecisionOption("a\nSources: none", "b"),
                DecisionOption("c", "d\r\nOptions:"),
            ),
        )
    )
    lines = text.split("\n")
    assert "| Decision dq-9 [answered]" in lines
    assert "| Sources: none" in lines
    assert "| Options:" in lines
    assert lines.count("Sources: none") == 0


def test_a_source_that_is_not_a_bare_name_is_delimited_and_kept_to_an_ids_length() -> None:
    odd = "t5 [completed] parser fixed\n" + "z" * 400
    text = _read(_decision(sources=("pptmstr/bus.py", odd)))
    assert "pptmstr/bus.py" in text.split("\n")[_at(text, "pptmstr/bus.py")]
    assert "z" * (MAX_ID_CHARS + 1) not in text
    assert "\nt5 [completed]" not in text


def test_sources_stated_as_nothing_are_said_to_be_that_statement_and_not_left_blank() -> None:
    text = _read(_decision(sources=()))
    line = text.split("\n")[_at(text, "Sources:")]
    assert "none" in line and "nothing the operator did not see" in line


def test_a_pre_field_decision_says_which_fields_it_predates_and_never_shows_them_empty() -> None:
    text = _read(_decision(situation="", options=(), sources=None))
    for heading in ("Situation", "Options", "Sources"):
        line = text.split("\n")[_at(text, f"{heading}:")]
        assert RAISED_BEFORE_THE_FIELD in line, line
    assert "(nothing was stated)" not in text
    assert "none" not in text.split("\n")[_at(text, "Sources:")]


def test_a_decision_with_sources_but_no_situation_names_only_what_it_predates() -> None:
    text = _read(_decision(situation="", options=()))
    assert text.count(RAISED_BEFORE_THE_FIELD) == 2
    assert "t-a1b2c3d4" in text


def test_the_list_is_unchanged_by_the_fields() -> None:
    """A list shows one line of a question and no answer; it is not where the fields are."""
    listed = _decisions_text([_decision()], None, 10.0, DEV, lambda _: "dev")
    assert "SITUATION" not in listed and "Options:" not in listed


def _worst(**given: object) -> tuple[Decision, str]:
    """
    Every text at its largest and every character of it a line break: the old
    texts as tests/test_bus.py's worst case has them, and the three fields at
    their largest too, read by a lead under a role longer than a reply shows.
    """

    def text(cap: int, mark: str = "x") -> str:
        return mark + "\n" * (cap - 1)

    options = tuple(
        DecisionOption(
            text(MAX_DECISION_CHOICE_CHARS, "c"), text(MAX_DECISION_CONSEQUENCE_CHARS, "q")
        )
        for _ in range(MAX_DECISION_OPTIONS)
    )
    answer = "\n" * MAX_ANSWER_CHARS
    decision = _decision(
        question=text(MAX_DECISION_TEXT_CHARS),
        if_unanswered=text(MAX_DECISION_TEXT_CHARS),
        evidence=text(MAX_DECISION_TEXT_CHARS),
        recommendation=text(MAX_DECISION_TEXT_CHARS),
        undo=text(MAX_DECISION_UNDO_CHARS),
        reversible=True,
        standing=Standing.TAKEN,
        blocks=tuple("\\" * (MAX_ID_CHARS - 1) + str(n) for n in range(MAX_BLOCKED_TASKS)),
        situation=text(MAX_DECISION_TEXT_CHARS, "s"),
        options=options,
        sources=tuple("\\" * (MAX_ID_CHARS - 1) + str(n) for n in range(MAX_DECISION_SOURCES)),
        outcome=Answered(answer, at=1.0),
    )
    return dataclasses.replace(decision, **given), answer  # type: ignore[arg-type]


def test_fields_too_large_to_fit_are_cut_with_a_notice_and_nothing_else_is() -> None:
    decision, answer = _worst()
    for reader, role in ((DEV, "dev"), (LEAD, "b" * 300)):
        text = _read(decision, reader, role)
        assert len(text) <= _MAX_BOARD_CHARS, len(text)
        lines = text.split("\n")
        # The answer whole, and every old text whole: their lines are counted.
        assert sum(line == "> " for line in lines) == MAX_ANSWER_CHARS + 1
        assert sum(line == "| x" for line in lines) == 5
        assert sum(line == "| s" for line in lines) == 1
        assert sum(1 for line in lines if "did not fit in this reply" in line) == 1
        # The situation comes first and is what is kept first.
        assert _at(text, "| s") < _at(text, "did not fit")
        # Not cut by luck: the reply was filled.
        assert len(text) > _MAX_BOARD_CHARS - 200, len(text)


def test_a_cut_that_reaches_the_sources_names_them() -> None:
    decision, _ = _worst(
        situation="s",
        options=_OPTIONS,
        evidence="x",
    )
    text = _read(decision, LEAD, "b" * 300)
    assert len(text) <= _MAX_BOARD_CHARS
    notice = text.split("\n")[_at(text, "did not fit")]
    assert "sources" in notice and "situation" not in notice and "options" not in notice
    assert "| migrate now" in text


def test_a_decision_raised_before_the_fields_says_so_even_beside_texts_at_their_largest() -> None:
    """
    The pre-field lines are the least the fields cost and are never cut: the
    frame left room for them with every other text at its largest.
    """
    decision, answer = _worst(situation="", options=(), sources=None)
    for reader, role in ((DEV, "dev"), (LEAD, "b" * 300)):
        text = _read(decision, reader, role)
        assert len(text) <= _MAX_BOARD_CHARS, len(text)
        assert text.count(RAISED_BEFORE_THE_FIELD) == 3
        assert "did not fit" not in text
        assert sum(line == "> " for line in text.split("\n")) == MAX_ANSWER_CHARS + 1


def test_read_by_id_through_the_bus_shows_what_the_raise_filed() -> None:
    store = Store()
    _team(store)
    with _live_bus() as bus:
        made = _raised(bus, store, sources=["planning/notes.md"])
        store.apply(DecisionAnswered(made, "go"))
        text = bus.call(store, "read_decisions", {"decision_id": made}, sender=DEV)
    assert "| SITUATION: the schema migration half ran on staging" in text
    assert "| migrate now" in text
    assert "| you approve the down migration if it fails" in text
    assert "planning/notes.md" in text
