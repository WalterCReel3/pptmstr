"""
``raise_decision``'s ``recommended``: which of the options the asker recommends
(planning/2026-12-12-arm-b-ui.md, item 12).

What these hold: a label that is one of the options is filed as that option's
position; every way it can be wrong is refused by name, in the one refusal that
carries the call's other problems; left out it is None; it survives the board log
and a restore into a store, and a log line written before it restores as None; a
position no option has is not restored; and ``read_decisions`` says which option
the asker recommended.
"""

from __future__ import annotations

import dataclasses

import pytest

from pptmstr import boardfacts, boardlog, runmetrics
from pptmstr.boardlog import Clock, Raised
from pptmstr.intents import BoardRestored, DecisionRaised
from pptmstr.journal import codec
from pptmstr.model import Decision, DecisionOption, NodeId, Snapshot, Standing, Unplaced
from pptmstr.store import Store, _apply
from tests.test_bus import _ASKED, DEV, LEAD, _live_bus, _team
from tests.test_decision_body import NEW, REFUSED, _filed, _raise, _refusal

LABELS = ["keep the old schema", "migrate now", "ask the DBA"]
CLOCK = Clock(wall=5_000.0, monotonic=100.0)


# -- a raise ---------------------------------------------------------------------------


def test_a_label_that_is_one_of_the_options_is_filed_as_its_position() -> None:
    made = _filed(options=LABELS, recommended="migrate now")

    assert made.recommended == 1
    assert made.options[made.recommended].choice == "migrate now"


def test_the_label_is_matched_with_the_whitespace_around_it_ignored() -> None:
    assert _filed(options=LABELS, recommended="  ask the DBA\n").recommended == 2


def test_an_option_given_as_an_object_is_recommended_by_its_choice() -> None:
    given = [{"choice": "keep it", "consequence": "nothing"}, "reverse it"]

    assert _filed(options=given, recommended="keep it").recommended == 0


@pytest.mark.parametrize("none", [None, "", "  "])
def test_left_out_or_blank_it_is_none(none: object) -> None:
    assert _filed(options=LABELS, recommended=none).recommended is None
    assert _filed(options=LABELS).recommended is None


def test_given_without_options_it_is_refused() -> None:
    said = _refusal(recommended="migrate now")

    assert "recommended names one of options, and you gave none" in said
    assert runmetrics.refusal_reason(said) == "recommended"


def test_a_label_that_is_not_one_of_the_options_is_refused_and_the_options_listed() -> None:
    said = _refusal(options=LABELS, recommended="Migrate")

    assert 'recommended is "Migrate", which is not one of options' in said
    assert '"keep the old schema", "migrate now", "ask the DBA"' in said


@pytest.mark.parametrize("position", [0, 1, 2.0, True, ["migrate now"]])
def test_a_position_or_any_value_that_is_not_text_is_refused(position: object) -> None:
    said = _refusal(options=LABELS, recommended=position)

    assert "which is not a label: name the option by its label and not by its position" in said


def test_a_label_two_options_share_names_neither_and_is_refused() -> None:
    said = _refusal(options=["keep it", "move it", "keep it"], recommended="keep it")

    assert "is the label of options[1] and options[3]" in said


def test_a_label_longer_than_any_option_can_be_is_refused_with_the_limit() -> None:
    said = _refusal(options=LABELS, recommended="x" * 201)

    assert "recommended is 201 characters and the limit is 200" in said


def test_options_that_are_refused_are_not_also_searched_for_the_label() -> None:
    said = _refusal(options=["only one"], recommended="only one")

    assert "options has 1 choice" in said
    assert "recommended" not in said


def test_its_problem_is_said_in_the_one_refusal_with_the_calls_others() -> None:
    said = _refusal(body="", options=LABELS, recommended="nope")

    assert said.startswith(REFUSED)
    assert "body is what this is about" in said
    assert 'recommended is "nope", which is not one of options' in said


def test_the_older_shape_cannot_carry_it() -> None:
    store = Store()
    _team(store)
    with _live_bus() as bus:
        said = bus.call(
            store, "raise_decision", {**_ASKED, "recommended": "migrate now"}, sender=DEV
        )

    assert "recommended cannot be given with situation" in said
    assert store.snapshot().decisions == {}


@pytest.mark.parametrize("blank", ["", "  \n"])
def test_the_older_shape_takes_a_blank_one_as_none(blank: str) -> None:
    """A blank ``recommended`` names no option, in the older shape as in the newer."""
    store = Store()
    _team(store)
    with _live_bus() as bus:
        said = bus.call(store, "raise_decision", {**_ASKED, "recommended": blank}, sender=DEV)

    assert "recommended" not in said
    (filed,) = store.snapshot().decisions.values()
    assert filed.recommended is None


def test_a_refused_recommendation_files_nothing() -> None:
    store = Store()
    _team(store)

    said = _raise(store, options=LABELS, recommended="nope")

    assert said.startswith(REFUSED)
    assert store.snapshot().decisions == {}


# -- the record ------------------------------------------------------------------------


def _decision(**fields: object) -> Decision:
    return Decision(
        id="dq-0000000000cc",
        asker=DEV,
        question=NEW["question"],  # type: ignore[arg-type]
        blocks=(),
        if_unanswered="",
        evidence="",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=0.0,
        **fields,  # type: ignore[arg-type]
    )


_OPTIONS = tuple(DecisionOption(label, "") for label in LABELS)


@pytest.mark.parametrize("position", [-1, 3])
def test_a_record_cannot_recommend_a_position_no_option_has(position: int) -> None:
    with pytest.raises(ValueError, match="one of the decision's options"):
        _decision(body="b", options=_OPTIONS, recommended=position)
    with pytest.raises(ValueError, match="one of the decision's options"):
        _decision(body="b", recommended=0)


# -- the board log and a restore -------------------------------------------------------


def _logged(decision: Decision) -> Raised:
    store = Store()
    _team(store)
    before = store.snapshot()
    intent = DecisionRaised(node_id=DEV, decision=decision, at=5.0)
    store.apply(intent, now=5.0)
    (fact,) = boardfacts.outcomes(before, intent, store.snapshot(), 5.0)
    assert isinstance(fact.record, Raised)
    return fact.record


def _into_a_store(record: object) -> Snapshot:
    decoded = codec.decode(codec.encode(record), boardlog.KINDS)  # type: ignore[arg-type]
    board = boardlog.restore((decoded,))  # type: ignore[arg-type]
    after, _ = _apply(Snapshot.empty(), BoardRestored(DEV[0], board, CLOCK), CLOCK.monotonic)
    return after


def test_the_recommendation_is_logged_and_back_after_a_restore() -> None:
    record = _logged(_decision(body="b", options=_OPTIONS, recommended=2))

    assert record.recommended == 2
    assert '"recommended": 2' in codec.encode(record)
    restored = _into_a_store(record).decisions["dq-0000000000cc"]
    assert restored.recommended == 2 and restored.options == _OPTIONS


def test_none_is_logged_as_none_and_restores_as_none() -> None:
    record = _logged(_decision(body="b", options=_OPTIONS))

    assert record.recommended is None
    assert _into_a_store(record).decisions["dq-0000000000cc"].recommended is None


def test_a_log_line_written_before_the_field_restores_with_none() -> None:
    record = _logged(_decision(body="b", options=_OPTIONS, recommended=0))
    text = codec.encode(record).replace(', "recommended": 0', "")
    assert "recommended" not in text

    older = codec.decode(text, boardlog.KINDS)

    assert isinstance(older, Raised) and older.recommended is None
    assert _into_a_store(older).decisions["dq-0000000000cc"].recommended is None


@pytest.mark.parametrize("value", ['"1"', "true", "1.5"])
def test_a_logged_recommendation_that_is_not_an_integer_is_malformed(value: str) -> None:
    record = _logged(_decision(body="b", options=_OPTIONS, recommended=1))
    text = codec.encode(record).replace('"recommended": 1', f'"recommended": {value}')

    assert isinstance(codec.decode(text, boardlog.KINDS), codec.Malformed)


def test_a_logged_recommendation_of_no_option_is_not_placed() -> None:
    record = dataclasses.replace(
        _logged(_decision(body="b", options=_OPTIONS, recommended=1)), recommended=3
    )

    after = _into_a_store(record)

    assert after.decisions == {}
    (unplaced,) = after.restores[DEV[0]].unplaced
    assert unplaced.why is Unplaced.INCOHERENT


# -- read_decisions --------------------------------------------------------------------


def _read(recommended: object, sender: NodeId = DEV) -> str:
    store = Store()
    _team(store)
    said = _raise(store, options=LABELS, recommended=recommended)
    assert not said.startswith(REFUSED), said
    (made,) = store.snapshot().decisions
    with _live_bus() as bus:
        return bus.call(store, "read_decisions", {"decision_id": made}, sender=sender)


def test_read_decisions_tells_the_asker_which_option_it_recommended() -> None:
    text = _read("migrate now")

    assert "Option 2, which you recommended:" in text
    assert "Option 1:" in text and "Option 3:" in text
    assert text.count("recommended:") == 1


def test_read_decisions_tells_the_lead_which_option_its_worker_recommended() -> None:
    text = _read("keep the old schema", sender=LEAD)

    assert "Option 1, which " in text and "recommended:" in text
    assert "you recommended" not in text


def test_read_decisions_says_nothing_of_a_recommendation_when_none_was_named() -> None:
    assert "recommended" not in _read(None)
