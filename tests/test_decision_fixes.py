"""
Fixes to #27's decision surfaces from the audit of merges #26 and #27
(``research/MERGE-AUDIT-26-27.md``: A14, A18, A23 and A26; the operator's
decision 4), and the read of a decision a lead's stop withdrew
(``model.Withdrawn.stop_reason``).

- An option button draws the whole of its label, one ending in "#" or holding
  "##" included, and two options are two buttons whatever their labels (A18; the
  audit's D2). Drawn by the real ImGui in a context with no display, and pressed
  through its input queue.
- A refusal that names several problems is counted by its first (A26, C1; D8).
- ``if_unanswered`` is required in both shapes of ``raise_decision`` and refused
  by name with every other problem (A14), and the asker of a dismissed decision
  is told to go on as it said only when it said something.
- The lead reads a decision its stop withdrew as the stop's, with its reason.
- The audit's guards P3 and P5, each killing a mutant the suite let live.
"""

from __future__ import annotations

import asyncio
import dataclasses
from dataclasses import dataclass
from typing import Any

import pytest

from pptmstr import runmetrics, templates
from pptmstr.bridge import Bridge
from pptmstr.bus import RAISE_DECISION, RAISE_DECISION_REQUIRED, raise_decision
from pptmstr.decisiontext import _decisions_text
from pptmstr.gate.policy import Policy
from pptmstr.intents import DecisionAnswered, DecisionRaised
from pptmstr.model import (
    MAX_ANSWER_CHARS,
    MAX_BLOCKED_TASKS,
    MAX_DECISION_TEXT_CHARS,
    MAX_DECISION_UNDO_CHARS,
    MAX_ID_CHARS,
    MAX_STOP_REASON_CHARS,
    Answered,
    Decision,
    DecisionOption,
    Dismissed,
    NodeId,
    Standing,
    Withdrawn,
)
from pptmstr.replies import _MAX_BOARD_CHARS
from pptmstr.store import Store
from pptmstr.ui import decision_view, question_card
from pptmstr.ui.decision_view import Act, DecisionState
from pptmstr.ui.question_card import CardState
from tests.test_bus import DEV, LEAD, _claimed, _live_bus, _stopping, _team
from tests.test_decision_body import BODY, NEW, QUESTION, REFUSED, _refusal
from tests.test_decision_view import ROOT, team
from tests.test_gate_rows_raised_decision import _headings, _said
from tests.test_question_card import DROP, KEEP, Frame, raised

# -- the card's option buttons, drawn and pressed by the real ImGui ------------------------


@dataclass(frozen=True)
class _Button:
    """
    One option button as ImGui laid it out in a frame.
    """

    # The string the card handed ``imgui.button``.
    built: str
    id: int
    width: float
    centre: tuple[float, float]


class _OptionRow:
    """
    The card's option row (``question_card._options``) drawn frame by frame in a
    window of the real ImGui, with each button recorded as ImGui laid it out: a spy
    on ``imgui.button`` passes the call on, then reads the item ImGui just added.
    The spy is set on the ImGui module itself, which every pptmstr module draws
    through, so no button drawn by way of another module escapes it.
    """

    def __init__(self, imgui: Any, monkeypatch: pytest.MonkeyPatch, *choices: str) -> None:
        store = team()
        raised(store, options=tuple(DecisionOption(choice, "") for choice in choices))
        shown = question_card.card(store.snapshot(), "s1", None)
        if shown is None or shown.answers != choices:
            pytest.fail(f"no card with the options {choices!r} to draw: {shown!r}")
        self.shown = shown
        self.im = imgui
        self.decisions = DecisionState()
        self.drawn: list[_Button] = []
        real_button = imgui.button

        def button(label: str, *args: Any, **kwargs: Any) -> bool:
            pressed = bool(real_button(label, *args, **kwargs))
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.drawn.append(
                _Button(
                    label,
                    imgui.get_item_id(),
                    high.x - low.x,
                    ((low.x + high.x) / 2, (low.y + high.y) / 2),
                )
            )
            return pressed

        monkeypatch.setattr(imgui, "button", button)

    def frame(self, count: int = 1) -> None:
        im = self.im
        for _ in range(count):
            self.drawn = []
            im.new_frame()
            try:
                im.set_next_window_pos(im.ImVec2(0.0, 0.0))
                im.set_next_window_size(im.ImVec2(800.0, 300.0))
                im.begin("##decision-fixes-option-row")
                try:
                    question_card._options(self.shown, self.decisions)
                finally:
                    im.end()
            finally:
                im.render()

    def click(self, index: int) -> None:
        """
        A left click at the centre of the ``index``-th button, then the mouse taken away.
        """
        self.frame()
        x, y = self.drawn[index].centre
        io = self.im.get_io()
        io.add_mouse_pos_event(x, y)
        self.frame(2)
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frame()
        io.add_mouse_pos_event(-10_000.0, -10_000.0)
        self.frame()


@pytest.mark.parametrize("choice", ["C", "C#", "a##", "#"])
def test_an_option_button_draws_the_whole_label_the_card_lays_it_out_by(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """
    What ImGui draws of the button is the whole of ``option_label``: the text the
    card measures to lay its buttons out, so a shorter drawing is both a button that
    says less than it answers and a row laid out for text that is not there.

    Against ``option_label`` and not the option's raw words: ``a##`` is labelled
    ``a# #``, which a drawing cut at the first "##" still matches in width as
    three glyphs of this monospace font. The button's own width is what ImGui laid
    out for its text, so it is read as well as the string it was handed.
    """
    label = question_card.option_label(choice)
    row = _OptionRow(imgui, monkeypatch, choice)
    row.frame()
    (drawn,) = row.drawn
    whole = imgui.calc_text_size(label).x

    assert imgui.calc_text_size(drawn.built, hide_text_after_double_hash=True).x == whole, (
        choice,
        label,
        drawn.built,
    )
    padding = 2 * imgui.get_style().frame_padding.x
    assert drawn.width == pytest.approx(whole + padding), (choice, drawn)


def test_options_c_and_c_sharp_are_two_buttons_that_say_and_answer_what_they_are(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _OptionRow(imgui, monkeypatch, "C", "C#")
    row.frame()
    plain, sharp = row.drawn

    assert (plain.built, sharp.built) == ("C", "C#")
    assert plain.id != sharp.id
    assert sharp.width > plain.width
    row.click(1)
    assert row.decisions.drafts == {"d-1": "C#"}
    assert row.decisions.armed(decision_view.Surface.CARD) == ("d-1", Act.SEND)


@pytest.mark.parametrize("pressed", [0, 1])
def test_two_options_with_one_label_are_two_buttons_and_each_answers_its_own(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, pressed: int
) -> None:
    """
    ``a##`` and ``a# #`` are both labelled ``a# #``. The label is not what tells
    the two apart: each is under its own id, so the press answers with the option
    pressed and not the other.
    """
    choices = ("a##", "a# #")
    if len({question_card.option_label(choice) for choice in choices}) != 1:
        pytest.fail(f"the two options no longer share a label: {choices!r}")
    row = _OptionRow(imgui, monkeypatch, *choices)
    row.frame()
    first, second = row.drawn

    assert first.id != second.id
    row.click(pressed)
    assert row.decisions.drafts == {"d-1": choices[pressed]}


# -- how a refused raise is counted ---------------------------------------------------------


def _refused(args: dict[str, Any]) -> str:
    """
    What the handler says of a call it refuses, for a call that needs no store.
    """
    said = asyncio.run(raise_decision(None, Bridge(), DEV, args))  # type: ignore[arg-type]
    if not said.startswith(REFUSED):
        pytest.fail(f"the handler no longer refuses {args!r}: {said!r}")
    return said


def _problems(said: str) -> list[str]:
    return said.removeprefix(REFUSED).lstrip().split("\n")


def test_a_refusal_that_also_says_irreversible_taken_is_classified_by_its_first_problem() -> None:
    """
    ``bus.raise_decision`` puts every problem in one refusal, and says the first is
    the one ``runmetrics.refusal_reason`` reads. A blank body and an irreversible
    ``taken`` standing are two problems, body first.
    """
    said = _refused(
        {
            "question": "q",
            "body": "",
            "standing": "taken",
            "reversible": False,
            "if_unanswered": "I stop here",
        }
    )
    problems = _problems(said)
    if not problems[0].startswith("body "):
        pytest.fail(f"the handler no longer refuses this with body first: {said!r}")
    if not any("cannot be undone cannot be ratified" in p for p in problems[1:]):
        pytest.fail(f"the handler no longer says the standing is refused too: {said!r}")

    assert runmetrics.refusal_reason(said) == "body", said


def test_a_missing_if_unanswered_ahead_of_an_irreversible_taken_is_counted_as_itself() -> None:
    said = _refused({"question": "q", "body": BODY, "standing": "taken", "reversible": False})
    problems = _problems(said)
    if len(problems) != 2 or "cannot be undone cannot be ratified" not in problems[1]:
        pytest.fail(f"not the two problems this counts: {said!r}")

    assert runmetrics.refusal_reason(said) == "if_unanswered", said


def test_an_irreversible_taken_alone_is_still_counted_as_r5() -> None:
    said = _refused({**NEW, "standing": "taken", "reversible": False})

    assert len(_problems(said)) == 1
    assert runmetrics.refusal_reason(said) == "standing taken, irreversible (R5)", said


# -- if_unanswered is required in both shapes -----------------------------------------------


_IF_UNANSWERED_REFUSED = "if_unanswered is what happens if no answer comes"


def _through_the_server(args: dict[str, Any]) -> tuple[str, Store]:
    """
    What a raise of ``args`` is answered with through the server, which holds the
    call to the schema before the handler reads it, and the store it was raised on.
    """
    store = Store()
    _team(store)
    with _live_bus() as live:
        said = live.call(store, "raise_decision", args, sender=DEV)
    return said, store


@pytest.mark.parametrize("given", ["absent", "", " \n\t "])
def test_a_body_raise_without_if_unanswered_is_refused_naming_it_and_files_nothing(
    given: str,
) -> None:
    args = {k: v for k, v in NEW.items() if k != "if_unanswered"}
    if given != "absent":
        args["if_unanswered"] = given
    said, store = _through_the_server(args)

    assert said.startswith(REFUSED), said
    assert _problems(said) == [
        f"{_IF_UNANSWERED_REFUSED} -- what you will do and what stays undone -- and you "
        f"gave none. Say it even when it is 'I stop here'."
    ]
    assert runmetrics.refusal_reason(said) == "if_unanswered"
    assert store.snapshot().decisions == {}


def test_the_smallest_call_the_description_documents_is_raised_and_one_without_it_is_not() -> None:
    """
    ``tests.test_bus.DOCUMENTED_CALLS`` is held to the schema there and to the handler here.
    """
    from tests.test_bus import DOCUMENTED_CALLS

    documented = dict(DOCUMENTED_CALLS["raise_decision"])
    said, store = _through_the_server(documented)
    assert not said.startswith(REFUSED), said
    assert len(store.snapshot().decisions) == 1

    documented.pop("if_unanswered")
    said, store = _through_the_server(documented)
    assert runmetrics.refusal_reason(said) == "if_unanswered", said
    assert store.snapshot().decisions == {}


def test_a_missing_if_unanswered_is_named_with_every_other_problem_of_the_call() -> None:
    said = _refusal(if_unanswered=None, body="", standing="mine", options=["only one"])
    problems = _problems(said)

    assert problems[0].startswith("body is what this is about")
    for each in (
        _IF_UNANSWERED_REFUSED,
        "standing must be 'operators' or 'taken'",
        "options has 1 choice and needs 2 to 4",
    ):
        assert sum(p.startswith(each) for p in problems) == 1, (each, problems)
    assert said.count(REFUSED) == 1


def test_both_shapes_refuse_a_blank_if_unanswered_in_the_same_words() -> None:
    from tests.test_bus import _ASKED

    older = _refused({**_ASKED, "if_unanswered": " "})
    body, _ = _through_the_server({**NEW, "if_unanswered": " "})

    assert body.startswith(REFUSED), body
    assert [p for p in _problems(older) if p.startswith(_IF_UNANSWERED_REFUSED)] == _problems(body)


def test_the_schema_says_it_is_required_in_the_terms_of_the_unattended_rule() -> None:
    """
    The schema does not list it as required: the server checks ``required`` before
    the handler, so it would refuse a call for it alone and hold back every other
    problem the call has. It says so in words instead, and the briefings name it.
    """
    schema = RAISE_DECISION.schema
    said = " ".join(schema["properties"]["if_unanswered"]["description"].split())
    rule = " ".join("\n".join(templates._unattended_rule_lines(Policy.AUTONOMOUS)).split())

    assert said.startswith(f"Required, at most {MAX_DECISION_TEXT_CHARS} characters")
    assert "what you write here is what happens, so make it something that is yours" in said
    assert "it stays blocked, and nothing is done in its place" in said
    assert "what you write in `if_unanswered` is then what happens" in rule
    assert "it stays blocked, and nothing is done in its place" in rule
    assert "if_unanswered" not in schema["required"]
    assert "if_unanswered" in RAISE_DECISION_REQUIRED


# -- what the asker of a dismissed decision is told -----------------------------------------


def _decision(**fields: Any) -> Decision:
    made = Decision(
        id="dq-0000000000aa",
        asker=DEV,
        question=QUESTION,
        blocks=(),
        if_unanswered="I keep the old schema",
        evidence="",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=1.0,
        body=BODY,
        sources=(),
    )
    return dataclasses.replace(made, **fields)


def _read(decision: Decision, reader: NodeId, *, by_id: bool, role: str = "builder") -> str:
    """
    ``read_decisions`` for ``reader``, by id or as the list, of this one decision.
    """
    wanted = decision.id if by_id else None
    return _decisions_text((decision,), wanted, 100.0, reader, lambda node: role)


@pytest.mark.parametrize("by_id", [True, False], ids=["by id", "listed"])
def test_a_dismissed_decision_says_go_on_as_you_said_only_when_the_asker_said(by_id: bool) -> None:
    """
    A raise without ``if_unanswered`` is refused, but a decision restored from a log
    may hold a blank one, and then there is nothing the asker said to go on with.
    """
    stated = _decision(outcome=Dismissed(at=40.0))
    unstated = _decision(outcome=Dismissed(at=40.0), if_unanswered=" ")

    told = _read(stated, DEV, by_id=by_id)
    assert "No answer exists: go on as you said you would if it went unanswered" in told
    untold = _read(unstated, DEV, by_id=by_id)
    assert "go on as you said" not in untold
    assert (
        "No answer exists, and you did not say what you would do if it went unanswered: "
        "what it blocks stays blocked and nothing is done in its place, unless you raise "
        "it again." in untold
    )


def test_a_decision_with_a_body_and_no_if_unanswered_is_read_as_stating_none() -> None:
    told = _read(_decision(if_unanswered=""), DEV, by_id=True)

    assert "If unanswered, as you stated it: (nothing was stated)" in told


# -- a decision withdrawn by the lead's stop of its asker -----------------------------------


_DQ = "dq-0000000000aa"


def test_the_lead_reads_a_decision_its_stop_withdrew_as_the_stops_with_its_reason() -> None:
    """
    The whole path: the asker raises, the lead stops it (``bus.stop_agent``, which
    withdraws its open decisions as the stop), and the lead reads the decision by
    id and in its list. Each says the stop withdrew it and gives the reason; none
    says the asker withdrew it.
    """
    store = Store()
    _claimed(store, "t1")
    store.apply(DecisionRaised(node_id=DEV, decision=_decision(blocks=()), at=1.0))
    stop: dict[str, object] = {"agent": "builder", "reason": "the base was wrong"}
    with _stopping({"builder": ()}) as (live, _scripted):
        stopped = live.call(store, "stop_agent", stop, sender=LEAD)
        whole = live.call(store, "read_decisions", {"decision_id": _DQ}, sender=LEAD)
        listed = live.call(store, "read_decisions", {}, sender=LEAD)
    if f"withdrawn: {_DQ}" not in stopped:
        pytest.fail(f"the stop did not withdraw the decision: {stopped!r}")

    for text in (whole, listed):
        assert f"Decision {_DQ} [withdrawn]" in text
        assert "The lead stopped builder, and the stop withdrew it: builder did not." in text
        assert "The lead's reason for the stop:\n| the base was wrong\n" in text + "\n"
        assert "builder withdrew it. No answer exists." not in text


def test_the_stopped_asker_would_read_that_its_lead_stopped_it_and_why() -> None:
    """
    Its every call is refused at the gate; the text it would be handed is still true.
    """
    stopped = _decision(outcome=Withdrawn(at=40.0, stop_reason="the base was wrong"))

    for by_id in (True, False):
        told = _read(stopped, DEV, by_id=by_id)
        assert "Your lead stopped you, and the stop withdrew it: you did not." in told
        assert "The lead's reason for the stop:\n| the base was wrong" in told
        assert "You withdrew it" not in told


def test_an_askers_own_withdrawal_is_still_its_own_to_either_reader() -> None:
    own = _decision(outcome=Withdrawn(at=40.0))

    assert "You withdrew it. No answer exists." in _read(own, DEV, by_id=True)
    for by_id in (True, False):
        told = _read(own, LEAD, by_id=by_id)
        assert "builder withdrew it. No answer exists." in told
        assert "stop" not in told.split("[withdrawn]", 1)[1]


def _largest(outcome: Any) -> Decision:
    """
    A decision in the older shape with every text and id at its largest.
    """
    text = "x" + "\n" * (MAX_DECISION_TEXT_CHARS - 1)
    return Decision(
        id="dq-0000000000bb",
        asker=DEV,
        question=text,
        blocks=tuple("\\" * (MAX_ID_CHARS - 1) + str(n) for n in range(MAX_BLOCKED_TASKS)),
        if_unanswered=text,
        evidence=text,
        recommendation=text,
        standing=Standing.TAKEN,
        reversible=True,
        raised_at=1.0,
        outcome=outcome,
        undo="x" + "\n" * (MAX_DECISION_UNDO_CHARS - 1),
        situation="s",
        options=(DecisionOption("a", "b"), DecisionOption("c", "d")),
        sources=(),
    )


def test_a_stop_withdrawal_at_its_largest_costs_less_than_the_answer_it_stands_in_for() -> None:
    """
    ``_DECISION_FRAME_CHARS``' sum holds an answer at its largest, and a withdrawn
    decision has none: the stop's reason, at its largest and under the longest role
    a reply names, costs less than that answer, so the read stays inside the bound
    the answer is held to (tests/test_bus.py builds that one).
    """
    role = "b" * 300
    reason = "x" + "\n" * (MAX_STOP_REASON_CHARS - 1)
    withdrawn = _read(_largest(Withdrawn(at=2.0, stop_reason=reason)), LEAD, by_id=True, role=role)
    answered = _read(
        _largest(Answered("\n" * MAX_ANSWER_CHARS, at=2.0)), LEAD, by_id=True, role=role
    )

    assert len(withdrawn) < len(answered) <= _MAX_BOARD_CHARS
    assert "The lead's reason for the stop:\n" in withdrawn
    # The reason whole, a line of the reply for each of its own, and nothing cut.
    shown = withdrawn.split("The lead's reason for the stop:\n", 1)[1].split("\n")
    lines = [f"| {line}" for line in reason.splitlines()]
    assert shown[: len(lines)] == lines
    assert shown[len(lines)].startswith("It blocks ")


def test_a_stop_reason_longer_than_a_stop_takes_is_cut_and_says_so() -> None:
    """
    A record read from a log was held to the stop's bound by nothing.
    """
    told = _read(
        _decision(outcome=Withdrawn(at=40.0, stop_reason="r" * (MAX_STOP_REASON_CHARS + 25))),
        LEAD,
        by_id=True,
    )

    assert f"| {'r' * MAX_STOP_REASON_CHARS}\n" in told
    assert "... 25 more character(s) are on the record and are not shown" in told


# -- guards: each kills a mutant the audit's suite let live ---------------------------------


def test_the_cards_answer_goes_to_the_pinned_question_and_not_the_oldest_open_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Kills M7h (the audit's P3): ``question_card.draw`` handing the answer box
    ``open_questions(snap, session_id)[0]`` in place of ``shown.owed``. The card
    shows d-2 by its pin while d-1 is older and open; under the mutant the button
    drafts d-2 and the second press, drawn for d-1, sends nothing.
    """
    store = team()
    raised(store, "d-1", at=5.0, raised_at=5.0, options=(KEEP, DROP), situation="old")
    raised(store, "d-2", at=6.0, raised_at=6.0, asker=ROOT, options=(KEEP, DROP), situation="new")
    snap = store.snapshot()
    assert [o.decision.id for o in question_card.open_questions(snap, "s1")] == ["d-1", "d-2"]
    decisions, state = DecisionState(), CardState(pinned={"s1": "d-2"})

    Frame(monkeypatch, press=frozenset({"Drop it"})).draw(snap, state, decisions)
    confirm = Frame(monkeypatch, press=frozenset({decision_view.CONFIRM[Act.SEND]}))
    confirm.draw(store.snapshot(), state, decisions)

    assert state.pinned == {"s1": "d-2"}
    assert confirm.outbox.sent == [DecisionAnswered(decision_id="d-2", answer="Drop it")]


def test_a_blank_body_beside_a_situation_is_drawn_in_the_shape_the_handler_reads() -> None:
    """
    Kills M6b (the audit's P5): ``gate.rows.raised_decision`` choosing the older
    shape on ``not tool_input.get("body")`` in place of ``tool_input.get("body") is
    None``. The handler reads ``body=""`` as the body shape, refused for a blank body
    and for a situation beside it; the row the operator approves the call from says
    the same.
    """
    call: dict[str, Any] = {"body": "", "situation": "s", "question": "q?"}
    handler = _refusal(**call)
    assert "body is what this is about" in handler
    assert "situation cannot be given with body" in handler

    assert _headings(call)[0] == "what is going on"
    refused = [text for kind, _, text in _said(call) if kind == "refused"]
    assert any(text.startswith("situation cannot be given with body") for text in refused)
