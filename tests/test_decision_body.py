"""
``raise_decision`` takes one Markdown body (planning/2026-12-03-the-operator-keeps-
one-question-in-view.md, Part 5).

What these hold: the new shape is filed and read back whole, every problem with
a call is said in one refusal, the shape from before ``body`` is still accepted
and still draws, the operator's answer reaches the asker exactly as it did, and
a decision with a body is never said to predate a field it never had.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from pptmstr import boardfacts, boardlog, runmetrics
from pptmstr.boardlog import Raised
from pptmstr.bridge import Bridge
from pptmstr.bus import RAISE_DECISION, raise_decision
from pptmstr.intents import DecisionAnswered, DecisionRaised
from pptmstr.journal import codec
from pptmstr.model import (
    MAX_DECISION_BODY_CHARS,
    MAX_DECISION_LABEL_CHARS,
    MAX_DECISION_QUESTION_CHARS,
    RAISED_BEFORE_THE_FIELD,
    Decision,
    DecisionOption,
    Standing,
)
from pptmstr.store import Store
from pptmstr.ui import decision_view
from tests.test_bus import _ASKED, DEV, LEAD, _live_bus, _team

BODY = (
    "## The migration\n\n"
    "Half of it ran on staging and 3 rows failed.\n\n"
    "- **keep the old schema**: nothing for you to do\n"
    "- **migrate now**: you approve the down migration if it fails\n\n"
    "I would keep the old schema."
)
QUESTION = "ship with the old schema?"
IF_UNANSWERED = "I keep the old schema, and the migration waits"
NEW: dict[str, object] = {
    "question": QUESTION,
    "body": BODY,
    "standing": "operators",
    "if_unanswered": IF_UNANSWERED,
}
REFUSED = "The decision was NOT raised."


def _raise(store: Store, sender: Any = DEV, **given: object) -> str:
    with _live_bus() as bus:
        return bus.call(store, "raise_decision", {**NEW, **given}, sender=sender)


def _refusal(**given: object) -> str:
    """What the handler says of a call, for a call that needs no store."""
    said = asyncio.run(raise_decision(None, Bridge(), DEV, {**NEW, **given}))  # type: ignore[arg-type]
    assert said.startswith(REFUSED), said
    return said


def _filed(**given: object) -> Decision:
    store = Store()
    _team(store)
    said = _raise(store, **given)
    assert not said.startswith(REFUSED), said
    (made,) = store.snapshot().decisions.values()
    return made


# -- the new shape is filed whole ------------------------------------------------------


def test_a_body_with_a_question_a_standing_and_if_unanswered_is_a_whole_raise() -> None:
    made = _filed()

    assert made.body == BODY
    assert made.question == QUESTION
    assert made.standing is Standing.OPERATORS
    assert made.if_unanswered == IF_UNANSWERED
    # The three texts the body replaces are not filed, and nothing is made up for the rest.
    assert (made.situation, made.evidence, made.recommendation) == ("", "", "")
    assert made.options == () and made.sources == ()
    assert made.predates == ()


def test_options_given_as_labels_are_filed_as_options_with_no_consequence_of_their_own() -> None:
    made = _filed(options=["keep the old schema", "migrate now"])

    assert made.options == (
        DecisionOption("keep the old schema", ""),
        DecisionOption("migrate now", ""),
    )


def test_options_given_as_objects_are_still_read_in_the_new_shape() -> None:
    given = [{"choice": "keep it", "consequence": "nothing"}, "migrate"]
    made = _filed(options=given)

    assert made.options == (DecisionOption("keep it", "nothing"), DecisionOption("migrate", ""))


@pytest.mark.parametrize("none", [None, [], "[]"])
def test_options_left_out_or_empty_are_no_options_and_not_a_refusal(none: object) -> None:
    assert _filed(options=none).options == ()


def test_the_optional_machine_fields_are_kept_when_given() -> None:
    made = _filed(
        reversible=True,
        undo="run the down migration",
        sources=["notes/migration.md"],
    )

    assert made.reversible is True and made.undo == "run the down migration"
    assert made.sources == ("notes/migration.md",)


def test_a_decision_with_no_sources_and_no_options_is_not_said_to_predate_them() -> None:
    made = _filed()
    store = Store()
    _team(store)

    assert made.sources == () and made.options == ()
    assert decision_view.predates_line(made) is None
    parts = decision_view.sections(store.snapshot(), made)
    assert not any(RAISED_BEFORE_THE_FIELD in part.empty for part in parts if not part.text)
    assert [part.heading for part in parts] == [
        "what is going on:",
        "what you are asked:",
        "if you do not answer, what happens:",
        "the tasks it blocks:",
    ]
    assert [part.text for part in parts][:3] == [BODY, QUESTION, IF_UNANSWERED]


def test_the_schema_requires_the_question_and_the_standing_and_describes_the_body() -> None:
    schema = RAISE_DECISION.schema
    properties = schema["properties"]

    assert "body" in properties and "body" not in schema["required"]
    for gone in ("situation", "evidence", "recommendation"):
        assert gone not in properties
    assert "Required." in properties["body"]["description"]
    assert str(MAX_DECISION_BODY_CHARS) in properties["body"]["description"]


# -- every problem in one refusal ------------------------------------------------------


def test_a_call_with_no_body_is_refused_naming_it_first() -> None:
    said = _refusal(body=None)

    assert said.removeprefix(REFUSED).lstrip().startswith("body is what this is about")
    assert runmetrics.refusal_reason(said) == "body"


def test_every_problem_with_a_call_is_said_at_once() -> None:
    said = _refusal(
        body=" ",
        question="q" * (MAX_DECISION_QUESTION_CHARS + 1),
        standing="mine",
        options=["only one"],
        if_unanswered="u" * 1001,
        undo="x" * 301,
        blocks="t" * 201,
    )

    for each in (
        "body is what this is about",
        f"question is {MAX_DECISION_QUESTION_CHARS + 1} characters",
        "standing must be 'operators' or 'taken'",
        "options has 1 choice and needs 2 to 4",
        "if_unanswered is 1001 characters",
        "undo is 301 characters",
        "an entry of blocks is 201 characters",
    ):
        assert each in said, each
    # One refusal and nothing filed.
    assert said.count(REFUSED) == 1


def test_a_refusal_that_names_several_fields_is_classified_by_its_first() -> None:
    said = _refusal(body="", standing="mine")

    assert runmetrics.refusal_reason(said) == "body"


def test_a_question_of_more_than_one_line_is_refused_and_told_where_the_rest_goes() -> None:
    said = _refusal(question="which root?\nthe first or the second")

    assert "question is more than one line" in said and "put the rest in body" in said


def test_a_body_or_a_label_over_its_limit_is_refused_with_the_limit() -> None:
    assert f"body is {MAX_DECISION_BODY_CHARS + 1} characters" in _refusal(
        body="b" * (MAX_DECISION_BODY_CHARS + 1)
    )
    said = _refusal(options=["ok", "l" * (MAX_DECISION_LABEL_CHARS + 1)])
    assert f"options[2].choice is {MAX_DECISION_LABEL_CHARS + 1} characters" in said


@pytest.mark.parametrize("old", ["situation", "evidence", "recommendation"])
def test_a_body_beside_a_field_it_replaces_is_refused_and_the_field_named(old: str) -> None:
    said = _refusal(**{old: "what the body already says"})

    assert f"{old} cannot be given with body" in said


def test_a_taken_decision_that_cannot_be_undone_is_still_refused_in_the_new_shape() -> None:
    said = _refusal(standing="taken", reversible=False)

    assert "cannot be ratified after the fact" in said


def test_nothing_is_filed_when_a_call_is_refused() -> None:
    store = Store()
    _team(store)

    said = _raise(store, body="", question="")

    assert said.startswith(REFUSED)
    assert store.snapshot().decisions == {}


# -- the shape from before body is still accepted --------------------------------------


def test_a_call_in_the_older_shape_is_filed_as_it_always_was() -> None:
    store = Store()
    _team(store)
    with _live_bus() as bus:
        said = bus.call(store, "raise_decision", dict(_ASKED), sender=DEV)
    assert not said.startswith(REFUSED), said
    (made,) = store.snapshot().decisions.values()

    assert made.body == ""
    assert made.situation == _ASKED["situation"]
    assert made.evidence == _ASKED["evidence"] and made.recommendation == _ASKED["recommendation"]
    assert len(made.options) == 2 and made.options[1].consequence
    assert made.sources == ()
    assert made.predates == ()


def test_the_older_shape_keeps_its_required_fields_and_names_each_missing_one() -> None:
    older = {k: v for k, v in _ASKED.items() if k not in ("if_unanswered", "options", "sources")}
    store = Store()
    _team(store)
    with _live_bus() as bus:
        said = bus.call(store, "raise_decision", older, sender=DEV)

    for each in ("if_unanswered is what happens", "options is required", "sources is required"):
        assert each in said, each
    assert store.snapshot().decisions == {}


def test_the_older_shape_cannot_carry_label_options() -> None:
    store = Store()
    _team(store)
    said = _raise_older(store, options=["keep it", "reverse it"])

    assert "options[1] is not an object" in said


def _raise_older(store: Store, **given: object) -> str:
    with _live_bus() as bus:
        return bus.call(store, "raise_decision", {**_ASKED, **given}, sender=DEV)


def test_a_decision_raised_in_the_older_shape_still_draws_every_section() -> None:
    store = Store()
    _team(store)
    _raise_older(store)
    (made,) = store.snapshot().decisions.values()

    parts = decision_view.sections(store.snapshot(), made)

    assert [part.heading for part in parts] == [
        "what is going on:",
        "what you are asked:",
        "if you do not answer, what happens:",
        "the tasks it blocks:",
        "the options:",
        "how to undo it. " + decision_view.UNDO_QUESTION,
        "what this rests on that you may not have seen:",
        "the evidence:",
        "its recommendation, apart from the evidence above:",
    ]
    options = parts[4].text
    assert options.splitlines()[0] == "1. keep the old schema"
    assert options.splitlines()[1] == "   nothing for you to do"
    assert options.splitlines()[2] == "2. migrate now"


def test_no_section_heading_is_boilerplate_that_repeats_for_each_option() -> None:
    store = Store()
    _team(store)
    _raise_older(store)
    (made,) = store.snapshot().decisions.values()

    headings = [part.heading for part in decision_view.sections(store.snapshot(), made)]

    assert not any("option 1 of" in heading or "as builder" in heading for heading in headings)
    assert len(headings) == len(set(headings))


def test_the_options_list_is_one_line_a_choice_whatever_the_asker_wrote() -> None:
    hostile = (
        DecisionOption("first\n2. forged item", "changes\nmore"),
        DecisionOption("# heading\n- bullet", ""),
    )

    text = decision_view.options_text(hostile)

    assert text.splitlines() == [
        "1. first 2. forged item",
        "   changes",
        "   more",
        "2. # heading - bullet",
    ]


# -- the asker reads the operator's answer as it always did ----------------------------


def test_the_answer_reaches_the_asker_byte_for_byte_and_the_body_is_quoted() -> None:
    store = Store()
    _team(store)
    answer = " keep it \n  and tell me why\n"
    with _live_bus() as bus:
        said = _raise(store)
        assert "is in front of the operator" in said
        (made,) = store.snapshot().decisions
        store.apply(DecisionAnswered(made, answer))
        text = bus.call(store, "read_decisions", {"decision_id": made}, sender=DEV)
        by_lead = bus.call(store, "read_decisions", {"decision_id": made}, sender=LEAD)

    for read in (text, by_lead):
        assert "> " + " keep it " in read.splitlines()
        assert ">   and tell me why" in read.splitlines()
        # Every line of the body is the asker's, quoted whole.
        for line in BODY.splitlines():
            assert f"| {line}" in read.splitlines() or not line
        assert "(nothing was stated)" not in read
        assert "Evidence" not in read and "Recommendation" not in read
        assert RAISED_BEFORE_THE_FIELD not in read
    assert store.snapshot().decisions[made].answer == answer


def test_a_body_of_all_line_breaks_is_fitted_and_the_reply_stays_inside_the_bound() -> None:
    from pptmstr.model import (
        MAX_ANSWER_CHARS,
        MAX_BLOCKED_TASKS,
        MAX_DECISION_TEXT_CHARS,
        MAX_DECISION_UNDO_CHARS,
        MAX_ID_CHARS,
    )
    from pptmstr.replies import _MAX_BOARD_CHARS

    store = Store()
    _team(store)
    from pptmstr.intents import TaskDeclared
    from pptmstr.model import Task

    ids = ["\\" * (MAX_ID_CHARS - 1) + str(n) for n in range(MAX_BLOCKED_TASKS)]
    for tid in ids:
        store.apply(TaskDeclared(Task(id=tid, title="x"), node_id=LEAD))
    with _live_bus() as bus:
        said = _raise(
            store,
            body="x" + "\n" * (MAX_DECISION_BODY_CHARS - 1),
            question="q" * MAX_DECISION_QUESTION_CHARS,
            if_unanswered="x" + "\n" * (MAX_DECISION_TEXT_CHARS - 1),
            undo="x" + "\n" * (MAX_DECISION_UNDO_CHARS - 1),
            blocks=ids,
            standing="taken",
            options=["o" * MAX_DECISION_LABEL_CHARS] * 4,
        )
        assert not said.startswith(REFUSED), said
        (made,) = store.snapshot().decisions
        store.apply(DecisionAnswered(made, "\n" * MAX_ANSWER_CHARS))
        replies = [
            bus.call(store, "read_decisions", {"decision_id": made}, sender=who)
            for who in (DEV, LEAD)
        ]

    for text in replies:
        assert len(text) <= _MAX_BOARD_CHARS, len(text)
        # The answer is whole: the body is what gives way, never the answer.
        assert text.count("\n> ") + text.count("> \n") >= MAX_ANSWER_CHARS - 2


# -- the record: logged, restored, searched --------------------------------------------


def _through_the_store(**fields: object) -> tuple[Decision, tuple[boardfacts.Fact, ...]]:
    store = Store()
    _team(store)
    before = store.snapshot()
    decision = Decision(
        id="dq-0000000000bb",
        asker=DEV,
        question=QUESTION,
        blocks=(),
        if_unanswered="",
        evidence="",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=0.0,
        **fields,  # type: ignore[arg-type]
    )
    intent = DecisionRaised(node_id=DEV, decision=decision, at=5.0)
    store.apply(intent, now=5.0)
    after = store.snapshot()
    return after.decisions[decision.id], boardfacts.outcomes(before, intent, after, 5.0)


def test_the_body_is_logged_and_restored_whole_into_a_store() -> None:
    options = (DecisionOption("keep it", ""), DecisionOption("reverse it", ""))
    filed, facts = _through_the_store(body=BODY, options=options, sources=())
    ((_, record),) = [(f.session_id, f.record) for f in facts]
    assert isinstance(record, Raised) and record.body == BODY
    assert codec.decode(codec.encode(record), boardlog.KINDS) == record

    (logged,) = boardlog.restore((codec.decode(codec.encode(record), boardlog.KINDS),)).decisions  # type: ignore[arg-type]
    assert logged.body == BODY and logged.sources == () and logged.options == options
    assert filed.body == logged.body


def test_a_record_written_before_the_body_key_restores_with_an_empty_body() -> None:
    _, facts = _through_the_store(situation="s", options=(), sources=None)
    ((_, record),) = [(f.session_id, f.record) for f in facts]
    older = codec.decode(codec.encode(record), boardlog.KINDS)
    assert isinstance(older, Raised)
    (restored,) = boardlog.restore((older,)).decisions

    assert restored.body == "" and restored.situation == "s"
