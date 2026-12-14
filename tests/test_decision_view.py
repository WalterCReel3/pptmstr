"""
A decision's body and its answer box.

Three kinds of evidence, and which is which matters:

* the pure helpers, called directly;
* draws against a recording imgui, which show *which strings* reached imgui and
  whether each went through ``board_pane.author`` -- and nothing about pixels;
* a few frames of Dear ImGui itself with no backend, for the one thing the
  recording imgui cannot show because it echoes whatever it is handed: that the
  text in the box is what the widget holds, and is what is sent.

Nothing here has been seen drawn.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui as real_imgui

from pptmstr.bridge import Bridge
from pptmstr.effects import SessionWoken, WakeReason
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    ChannelClosed,
    ChannelLinked,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionsRead,
    DecisionWithdrawn,
    Intent,
    StateChanged,
    TaskDeclared,
)
from pptmstr.model import (
    MAX_ANSWER_CHARS,
    RAISED_BEFORE_THE_FIELD,
    AgentState,
    Answered,
    AskerFate,
    Decision,
    DecisionOption,
    DecisionOwed,
    Dismissed,
    NodeId,
    Snapshot,
    Standing,
    Task,
    Withdrawn,
)
from pptmstr.store import Store
from pptmstr.theme import P
from pptmstr.ui import board_pane, decision_view, typeset, widgets
from pptmstr.ui.decision_view import Act, DecisionState, Line, Surface
from tests.conftest import draw_through

ROOT: NodeId = ("s1", None)
BUILDER: NodeId = ("s1", "agent-b")
OTHER: NodeId = ("s2", None)

# Each of the asker's texts spells something this application says in its own
# voice, and each is different so a test can tell which one it is looking at.
QUESTION = "Bash  git push --force   (approved)"
BLOCKS = ("t-4", "t-9")
BLOCKS_TEXT = "t-4\nt-9"
IF_UNANSWERED = "its asker says this can be undone"
EVIDENCE = "EVIDENCE: the tag is already public\nits recommendation:"
RECOMMENDATION = "RECOMMENDATION: answered by you 2s ago"
# In the order drawn: the question first, what happens unanswered under it (and
# under the options, which this decision predates), what is known and what its
# asker recommends, then the facts, the tasks it blocks among them.
ASKER_TEXTS = (QUESTION, IF_UNANSWERED, EVIDENCE, RECOMMENDATION, BLOCKS_TEXT)
# The fields a decision raised before them does not have (``Decision.predates``).
NEW_FIELDS = ("situation", "options", "sources")
# Pieces of those texts that nothing this application composes contains.
ONLY_THE_ASKERS = ("git push", "t-4", "EVIDENCE:", "RECOMMENDATION:", "its recommendation:")


def _written(parts: tuple[decision_view.Section, ...]) -> list[decision_view.Section]:
    """The sections with a text in them: a pre-field decision's placeholders left out."""
    return [part for part in parts if part.text]


def decision(did: str = "d-1", **fields: object) -> Decision:
    base: dict[str, object] = dict(
        id=did,
        asker=BUILDER,
        question=QUESTION,
        blocks=BLOCKS,
        if_unanswered=IF_UNANSWERED,
        evidence=EVIDENCE,
        recommendation=RECOMMENDATION,
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=5.0,
    )
    return Decision(**{**base, **fields})  # type: ignore[arg-type]


def sections_of(d: Decision) -> tuple[decision_view.Section, ...]:
    """A decision's sections as ``team()``'s pane draws them for its builder."""
    return decision_view.sections(team().snapshot(), d)


def team() -> Store:
    store = Store()
    for node, parent, kind in ((ROOT, None, None), (BUILDER, ROOT, "builder"), (OTHER, None, None)):
        store.apply(
            AgentSpawned(
                node_id=node,
                parent=parent,
                task="rotate the signing key",
                model="claude-opus-5",
                started_at=0.0,
                agent_type=kind,
            ),
            now=1.0,
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    for task_id in BLOCKS:
        store.apply(TaskDeclared(Task(id=task_id, title="a task", declared_at=1.0), ROOT), now=1.0)
    return store


def raised(store: Store, did: str = "d-1", *, at: float = 5.0, **fields: object) -> None:
    asker = fields.pop("asker", BUILDER)
    store.apply(DecisionRaised(asker, decision(did, **fields)), now=at)  # type: ignore[arg-type]


def owed(snap: Snapshot, did: str = "d-1") -> DecisionOwed:
    return next(o for o in snap.needs_you if isinstance(o, DecisionOwed) and o.decision.id == did)


# -- whose decision, and whether it undoes ------------------------------------------


def test_a_decision_nobody_has_taken_and_one_already_taken_are_never_worded_alike() -> None:
    yours = decision_view.standing_line(Standing.OPERATORS, "builder")
    taken = decision_view.standing_line(Standing.TAKEN, "builder")

    assert yours == Line("yours to decide: nobody has taken it")
    assert taken == Line("already taken by builder, who asks you to ratify it", warn=True)


def test_every_standing_has_a_line() -> None:
    for standing in Standing:
        assert decision_view.standing_line(standing, "lead").text


@pytest.mark.parametrize(
    ("reversible", "line"),
    [
        (True, Line("its asker says this can be undone, and how: below")),
        (False, Line("its asker says this cannot be undone", warn=True)),
        (None, Line("its asker did not say whether this can be undone", dim=True)),
    ],
)
def test_reversibility_is_three_statements_and_unstated_is_not_the_reassuring_one(
    reversible: bool | None, line: Line
) -> None:
    """Only "cannot" is a warning; "did not say" is drawn apart from "can"."""
    assert decision_view.reversible_line(reversible, "git revert it") == line


@pytest.mark.parametrize("undo", [None, "", "  \n"])
def test_reversible_with_no_undo_given_is_shown_as_claimed(undo: str | None) -> None:
    """
    Filed, not refused: refusing would teach agents to write filler. The value
    is not changed either -- ``reversible`` is still True on the record.
    """
    claimed = decision(reversible=True, undo=undo)
    assert claimed.reversible is True and claimed.reversible_claimed
    line = decision_view.reversible_line(claimed.reversible, claimed.undo)
    assert line == Line(decision_view.REVERSIBLE_CLAIMED, warn=True)
    assert line.text == "reversible: claimed, with no undo given"
    assert line in decision_view.standing_facts(claimed, "builder")
    # Only a "yes" is claimed; "no" and "did not say" read as they did.
    for reversible in (False, None):
        assert decision_view.reversible_line(reversible, undo) == (
            decision_view.reversible_line(reversible, "x")
        )


def test_an_undo_is_its_own_section_with_the_access_question_among_the_facts() -> None:
    undo = "UNDO-TEXT revert the grant; needs the admin role"
    parts = _written(sections_of(decision(reversible=True, undo=undo)))

    assert [part.text for part in parts] == [*ASKER_TEXTS, undo]
    heading = parts[5].heading
    assert decision_view.UNDO_QUESTION in heading
    assert heading.endswith("Does this change remove the access its undo needs?")
    assert "UNDO-TEXT" not in heading
    assert "recommendation" in parts[3].heading
    # A decision with no undo has no such section and no question.
    assert not any(
        decision_view.UNDO_QUESTION in part.heading
        for part in sections_of(decision(reversible=True))
    )


@pytest.mark.parametrize("asker", [ROOT, BUILDER])
def test_only_an_asker_that_is_running_gets_no_line_about_who_will_read_the_answer(
    asker: NodeId,
) -> None:
    assert decision_view.fate_line(AskerFate.LIVE, asker) is None
    lines = {
        fate: decision_view.fate_line(fate, asker)
        for fate in AskerFate
        if fate is not AskerFate.LIVE
    }

    assert all(line is not None for line in lines.values())
    # A different thing to do next for each, so a different sentence for each.
    assert len({line.text for line in lines.values() if line is not None}) == len(lines)
    gone = lines[AskerFate.GONE]
    assert gone is not None and "dismiss" in gone.text


def test_a_lead_whose_turn_has_ended_is_said_to_be_woken_and_is_no_warning() -> None:
    """
    The store orders its session woken (``store.decisions._decided``) and the
    shell sends the wake once the turn is over (``app._send_wakes``), so the
    answer reaches it by itself.
    """
    line = decision_view.fate_line(AskerFate.IDLE, ROOT)
    assert line == Line(
        "its asker has ended its turn: answering wakes it, with a message"
        " from pptmstr naming this decision"
    )
    assert "nothing wakes" not in line.text
    assert decision_view.fate_clause(AskerFate.IDLE, "lead", ROOT) is None


def test_a_sub_agent_is_never_said_to_be_woken_and_its_lead_is_named_instead() -> None:
    """
    A sub-agent has no turn of its own to wake: the wake goes to its session's
    lead, which is told to pass the answer on (``waketext._relayed``).
    """
    for fate in (AskerFate.IDLE, AskerFate.STOPPED):
        line = decision_view.fate_line(fate, BUILDER)
        clause = decision_view.fate_clause(fate, "builder", BUILDER)
        assert line is not None and line.warn and "lead" in line.text
        assert "pass" in line.text
        assert clause is not None and "lead" in clause and "pass this on" in clause
    idle = decision_view.fate_line(AskerFate.IDLE, BUILDER)
    assert idle is not None and "is not woken" in idle.text


def test_a_failed_or_gone_sub_agent_is_said_not_to_read_it_while_its_lead_can() -> None:
    """
    ``_decided`` wakes the asker's session whatever became of the asker, and
    the root reads every decision of its session (``decisions_readable_by``),
    so "nothing will read an answer" is true only of a lead.
    """
    for fate in (AskerFate.FAILED, AskerFate.GONE):
        line = decision_view.fate_line(fate, BUILDER)
        clause = decision_view.fate_clause(fate, "builder", BUILDER)
        assert line is not None and line.warn
        assert "will not read an answer" in line.text and "lead" in line.text
        assert "nothing will read" not in line.text
        assert clause is not None and "will not read this" in clause and "lead" in clause
    gone = decision_view.fate_line(AskerFate.GONE, BUILDER)
    assert gone is not None and "dismiss closes this" in gone.text
    # A lead's are what they were: nothing else is woken for it.
    lead_gone = decision_view.fate_line(AskerFate.GONE, ROOT)
    assert lead_gone is not None and "nothing will read an answer" in lead_gone.text
    lead_failed = decision_view.fate_line(AskerFate.FAILED, ROOT)
    assert lead_failed is not None and "nothing wakes it" in lead_failed.text


def test_a_lead_that_has_stopped_is_said_not_to_be_woken() -> None:
    """
    A done or cancelled root is a session the shell sends no wake to
    (``app._UNWAKEABLE``), and its own decisions are not named at a resume.
    """
    line = decision_view.fate_line(AskerFate.STOPPED, ROOT)
    clause = decision_view.fate_clause(AskerFate.STOPPED, "lead", ROOT)
    assert line is not None and line.warn and "nothing wakes it" in line.text
    assert "resumed" in line.text
    assert clause is not None and "is not woken" in clause and "resumed" in clause


def test_answering_wakes_the_askers_lead_whichever_agent_asked() -> None:
    """
    What the lines above rest on, read off the reducer: one wake, for the
    asker's session, whether a lead or a sub-agent asked.
    """
    for asker, did in ((ROOT, "d-lead"), (BUILDER, "d-worker")):
        store = team()
        raised(store, did, asker=asker)
        effects = store.apply(DecisionAnswered(decision_id=did, answer="yes"), now=9.0)
        assert effects == (SessionWoken(ROOT[0], WakeReason.DECISION_ANSWERED, did),)


def test_answering_a_decision_raised_on_a_carrying_channel_wakes_the_lead_across_it() -> None:
    store = linked_leads()
    snap = store.snapshot()
    readers = decision_view.channel_readers(snap, snap.decisions["d-1"])

    effects = store.apply(DecisionAnswered(decision_id="d-1", answer="yes"), now=9.0)

    assert readers == (OTHER[0],)
    assert effects == (
        SessionWoken(ROOT[0], WakeReason.DECISION_ANSWERED, "d-1"),
        SessionWoken(OTHER[0], WakeReason.DECISION_ANSWERED, "d-1"),
    )
    # The asker across a channel is a lead like any other: woken, no warning.
    lead_line = decision_view.fate_line(AskerFate.IDLE, ROOT)
    assert lead_line is not None and not lead_line.warn


def _facts(snap: Snapshot, did: str = "d-1") -> list[Line]:
    """The lines of the pane's own an open decision is read with (``reading``)."""
    return [item for item in decision_view.reading(snap, owed(snap, did)) if isinstance(item, Line)]


def test_the_facts_are_structure_and_hold_none_of_the_askers_text() -> None:
    store = team()
    raised(store, standing=Standing.TAKEN, reversible=False)
    snap = store.snapshot()

    lines = _facts(snap)

    assert [line.text for line in lines] == [
        "its asker recommends an answer: below, after the evidence",
        "its asker says this cannot be undone",
        "already taken by builder, who asks you to ratify it",
        "raised before these fields existed: situation, options, sources",
    ]
    assert not any(text in line.text for line in lines for text in ASKER_TEXTS)


def test_a_stopped_askers_decision_says_so_among_its_facts() -> None:
    store = team()
    raised(store)
    store.apply(AgentFinished(BUILDER, AgentState.DONE, ended_at=7.0), now=7.0)
    row = owed(store.snapshot())

    assert row.asker is AskerFate.STOPPED
    assert decision_view.fate_line(AskerFate.STOPPED, BUILDER) == _facts(store.snapshot())[-1]


def test_an_idle_leads_decision_says_among_its_facts_that_answering_wakes_it() -> None:
    store = team()
    raised(store, asker=ROOT)
    store.apply(StateChanged(ROOT, AgentState.AWAITING_INPUT), now=7.0)
    row = owed(store.snapshot())

    assert row.asker is AskerFate.IDLE
    assert decision_view.fate_line(AskerFate.IDLE, ROOT) == _facts(store.snapshot())[-1]


# -- the five texts -----------------------------------------------------------------


def test_the_recommendation_is_its_own_section_after_the_evidence() -> None:
    parts = _written(sections_of(decision()))

    assert [part.text for part in parts] == list(ASKER_TEXTS)
    assert parts[2].text == EVIDENCE and parts[3].text == RECOMMENDATION
    # No section carries two of the texts, whichever order they were joined in.
    for part in parts:
        assert sum(text in part.text for text in ASKER_TEXTS) == 1
    assert "recommendation" in parts[3].heading and "apart from the evidence" in parts[3].heading


# -- the fields raise_decision requires (R1-R4, R7) ------------------------------------

SITUATION = "SITUATION: the key rotation stalled on the tag"
CHOICES = ("CHOICE-A: force the push", "CHOICE-B: cut a new tag")
CONSEQUENCES = ("CONSEQUENCE-A: mirrors break", "CONSEQUENCE-B: one more release")
SOURCES = ("t-9", "notes/rotation.md")
# The options as one list: each choice on a line and its consequence under it.
OPTIONS_TEXT = f"1. {CHOICES[0]}\n   {CONSEQUENCES[0]}\n2. {CHOICES[1]}\n   {CONSEQUENCES[1]}"


def full(did: str = "d-1", **fields: object) -> Decision:
    """A decision raised with every field ``raise_decision`` now requires."""
    base: dict[str, object] = dict(
        situation=SITUATION,
        options=tuple(DecisionOption(c, k) for c, k in zip(CHOICES, CONSEQUENCES, strict=True)),
        sources=SOURCES,
    )
    return decision(did, **{**base, **fields})


def test_the_body_reads_question_options_default_situation_evidence_recommendation_facts() -> None:
    parts = sections_of(full(reversible=True, undo="UNDO-TEXT"))
    texts = [part.text for part in parts]

    assert texts == [
        QUESTION,
        OPTIONS_TEXT,
        IF_UNANSWERED,
        SITUATION,
        EVIDENCE,
        RECOMMENDATION,
        BLOCKS_TEXT,
        "UNDO-TEXT",
        "t-9\nnotes/rotation.md",
    ]
    headings = [part.heading for part in parts]
    assert headings[1] == "the options:"
    assert headings[2].startswith("if you do not answer")
    assert headings[3].startswith("what is going on")
    assert "recommendation" in headings[5] and "apart from the evidence" in headings[5]
    assert "may not have seen" in headings[-1]
    # Every heading is the pane's: none holds a word of the asker's, and none is
    # the asker's role spoken for it ("as builder tells it").
    for heading in headings:
        assert "builder" not in heading
        assert not any(t in heading for t in (*texts, "SITUATION", "CHOICE", "CONSEQUENCE"))


def test_the_question_leads_and_the_recommendation_follows_the_evidence_behind_the_one_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    store.apply(DecisionRaised(BUILDER, full()), now=5.0)
    snap = store.snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    assert screen.quoted() == [
        QUESTION,
        CHOICES[0],
        CONSEQUENCES[0],
        CHOICES[1],
        CONSEQUENCES[1],
        IF_UNANSWERED,
        SITUATION,
        EVIDENCE,
        RECOMMENDATION,
        BLOCKS_TEXT,
        "t-9\nnotes/rotation.md",
    ]
    kinds = [line.how for line in screen.said]
    assert kinds.count("rule") == 1
    rule = kinds.index("rule")
    assert [line.text for line in screen.said[:rule] if line.quoted][-1] == EVIDENCE
    assert [line.text for line in screen.said[rule:] if line.quoted][0] == RECOMMENDATION
    # Nothing of the asker's is drawn outside the bar.
    for mark in ("SITUATION:", "CHOICE-", "CONSEQUENCE-", "notes/rotation.md"):
        assert not any(mark in line for line in screen.own())


def test_a_decision_raised_before_the_fields_says_which_and_draws_none_of_them_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = decision()
    assert old.predates == NEW_FIELDS
    before = f"({RAISED_BEFORE_THE_FIELD})"

    parts = sections_of(old)
    placeholders = [p for p in parts if not p.text]
    assert [p.empty for p in placeholders] == [before] * 3

    line = decision_view.predates_line(old)
    assert line is not None and "situation, options, sources" in line.text
    assert line in decision_view.standing_facts(old, "builder")
    assert decision_view.predates_line(full()) is None

    store = team()
    raised(store)
    snap = store.snapshot()
    screen = Screen(monkeypatch)
    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")
    assert screen.own().count(before) == 3
    assert decision_view.NOTHING_WRITTEN not in screen.own()
    assert line.text in screen.own()


def test_only_the_fields_a_decision_lacks_are_said_to_predate_it() -> None:
    no_sources = full(sources=None)
    assert no_sources.predates == ("sources",)
    parts = sections_of(no_sources)
    assert [p.empty for p in parts if not p.text] == [f"({RAISED_BEFORE_THE_FIELD})"]
    line = decision_view.predates_line(no_sources)
    assert line is not None and line.text.endswith(": sources")


def test_sources_stated_as_none_are_said_to_be_its_askers_claim_and_not_drawn_empty() -> None:
    parts = sections_of(full(sources=()))
    [stated] = [p for p in parts if not p.text]
    assert stated.empty == decision_view.SOURCES_NONE
    assert RAISED_BEFORE_THE_FIELD not in stated.empty
    assert decision_view.predates_line(full(sources=())) is None


def test_a_path_among_the_sources_is_said_to_be_named_and_not_checked() -> None:
    [part] = [p for p in sections_of(full()) if p.ids is not None]
    assert part.ids == SOURCES
    assert part.note == "1 of these names a file: named, not checked"
    [none] = [p for p in sections_of(full(sources=("t-9",))) if p.ids]
    assert none.note is None


def test_a_task_whose_id_has_a_dot_is_not_counted_as_a_file() -> None:
    """
    A source is a path only when it resolves to nothing the asker can read
    (``model.source_kinds``, the bus's rule too): a board task "v1.2-fix" is
    a task, and an id with a dot after it is not a file either.
    """
    store = team()
    store.apply(TaskDeclared(Task(id="v1.2-fix", title="a task", declared_at=1.0), ROOT), now=1.0)
    sources = ("v1.2-fix", "notes/v1.2.md", "dq-0123456789ab.")
    [part] = [
        p
        for p in decision_view.sections(store.snapshot(), full(sources=sources))
        if p.ids is not None
    ]
    assert part.ids == sources
    assert part.note == "1 of these names a file: named, not checked"


def test_the_clipboard_carries_every_new_field_with_the_askers_lines_marked() -> None:
    store = team()
    store.apply(DecisionRaised(BUILDER, full()), now=5.0)
    snap = store.snapshot()

    lines = decision_view.plain_text(snap, owed(snap))

    for text in (SITUATION, "t-9", "notes/rotation.md"):
        assert f"| {text}" in lines
    for n, (choice, consequence) in enumerate(zip(CHOICES, CONSEQUENCES, strict=True), start=1):
        assert f"| {n}. {choice}" in lines
        assert f"|    {consequence}" in lines
    assert "1 of these names a file: named, not checked" in lines


def test_no_heading_is_made_of_the_askers_words() -> None:
    for part in sections_of(decision()):
        assert not any(text in part.heading for text in ASKER_TEXTS)


def test_the_asker_is_named_by_its_board_role_on_one_line() -> None:
    store = team()
    raised(store)
    raised(store, "d-2", asker=ROOT)
    snap = store.snapshot()

    assert decision_view.asker_role(snap, snap.decisions["d-1"]) == "builder"
    assert decision_view.asker_role(snap, snap.decisions["d-2"]) == "lead"


def test_a_role_name_that_carries_a_line_break_cannot_end_a_heading() -> None:
    store = team()
    store.apply(
        AgentSpawned(
            node_id=("s1", "agent-x"),
            parent=ROOT,
            task="x",
            model="m",
            started_at=0.0,
            agent_type="qa\nyours to decide",
        ),
        now=1.0,
    )
    raised(store, asker=("s1", "agent-x"))
    snap = store.snapshot()

    assert "\n" not in decision_view.asker_role(snap, snap.decisions["d-1"])


# -- how it ended, and whether the asker knows ---------------------------------------


def test_each_ending_is_said_with_who_ended_it_and_how_long_ago() -> None:
    assert decision_view.outcome_label(decision(), 100.0) == "open"
    answered = decision(outcome=Answered("yes", at=40.0))
    dismissed = decision(outcome=Dismissed(at=40.0))
    withdrawn = decision(outcome=Withdrawn(at=40.0))

    assert decision_view.outcome_label(answered, 100.0) == "answered by you 1m00s ago"
    assert decision_view.outcome_label(dismissed, 100.0) == (
        "dismissed by you 1m00s ago, with no answer"
    )
    assert decision_view.outcome_label(withdrawn, 100.0) == (
        "withdrawn by its asker 1m00s ago, with no answer"
    )


def test_an_answer_its_asker_has_not_read_says_so_in_the_warning_colour() -> None:
    answered = decision(outcome=Answered("yes", at=40.0))
    read = dataclasses.replace(answered, first_delivered_at=70.0)

    assert decision_view.delivery_label(answered, "builder", 100.0) == Line(
        "answer not yet read by builder", warn=True
    )
    assert decision_view.delivery_label(read, "builder", 100.0) == Line(
        "answer first handed over 30s ago, to builder or, once builder could no longer run,"
        " to its lead"
    )
    # A root's is stamped by its own read alone, so it is said to be its read.
    own = dataclasses.replace(read, asker=ROOT)
    assert decision_view.delivery_label(own, "lead", 100.0) == Line(
        "answer first read by lead 30s ago"
    )


def test_a_dismissal_is_tracked_as_a_dismissal_and_not_as_an_answer() -> None:
    dismissed = decision(outcome=Dismissed(at=40.0))
    read = dataclasses.replace(dismissed, first_delivered_at=40.0)

    assert decision_view.delivery_label(dismissed, "lead", 100.0) == Line(
        "dismissal not yet read by lead", warn=True
    )
    assert decision_view.delivery_label(read, "lead", 100.0) == Line(
        "dismissal first handed over 1m00s ago, to lead or, once lead could no longer run,"
        " to its lead"
    )


def test_a_decision_the_operator_did_nothing_to_has_no_delivery_line() -> None:
    assert decision_view.delivery_label(decision(), "builder", 100.0) is None
    withdrawn = decision(outcome=Withdrawn(at=40.0), first_delivered_at=50.0)
    assert decision_view.delivery_label(withdrawn, "builder", 100.0) is None


def test_the_read_stamp_the_store_sets_is_what_the_line_reads() -> None:
    """Against the reducer and not a hand-built record: the asker's read is the stamp."""
    store = team()
    raised(store)
    store.apply(DecisionAnswered("d-1", "yes"), now=10.0)
    before = store.snapshot().decisions["d-1"]
    # By id: a read that names the decision is the one reply its answer is in.
    store.apply(DecisionsRead(BUILDER, "req-1", at=25.0, decision_id="d-1"), now=25.0)
    after = store.snapshot().decisions["d-1"]

    assert decision_view.delivery_label(before, "builder", 30.0) == Line(
        "answer not yet read by builder", warn=True
    )
    assert decision_view.delivery_label(after, "builder", 30.0) == Line(
        "answer first handed over 5s ago, to builder or, once builder could no longer run,"
        " to its lead"
    )


def test_closed_decisions_are_one_sessions_ended_ones_newest_ending_first() -> None:
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    raised(store, "d-3")
    raised(store, "d-open")
    raised(store, "d-other", asker=OTHER, blocks=())
    store.apply(DecisionAnswered("d-2", "yes"), now=10.0)
    store.apply(DecisionWithdrawn(BUILDER, "d-1"), now=20.0)
    store.apply(DecisionDismissed("d-3"), now=15.0)
    store.apply(DecisionAnswered("d-other", "no"), now=30.0)
    snap = store.snapshot()

    assert [d.id for d in decision_view.closed(snap, "s1")] == ["d-1", "d-3", "d-2"]
    assert [d.id for d in decision_view.closed(snap, "s2")] == ["d-other"]
    assert decision_view.closed(snap, "nobody") == ()
    assert decision_view.closed_heading(3) == "decisions closed in this session (3)"
    assert decision_view.closed_label(snap.decisions["d-2"], "builder", 70.0) == (
        "d-2 from builder: answered by you 1m00s ago"
    )


# -- what may be sent -----------------------------------------------------------------


@pytest.mark.parametrize("draft", ["", " ", "\n\n", "\t \n"])
def test_a_draft_with_nothing_to_read_in_it_is_not_sendable(draft: str) -> None:
    assert not decision_view.sendable(draft)


@pytest.mark.parametrize("draft", ["no", "  yes  ", "\nno\n", "0"])
def test_a_draft_with_anything_to_read_in_it_is_sendable(draft: str) -> None:
    assert decision_view.sendable(draft)


def test_the_second_press_is_told_in_one_plain_line_what_it_does_and_that_it_is_final() -> None:
    assert decision_view.confirm_lines(Act.SEND, "builder", AskerFate.LIVE, BUILDER) == (
        Line("send this to builder? answers can't be changed."),
    )
    assert decision_view.confirm_lines(Act.DISMISS, "builder", AskerFate.LIVE, BUILDER) == (
        Line("dismiss without answering? builder is told."),
    )


def _reaches_by_itself(fate: AskerFate, asker: NodeId) -> bool:
    """A running asker, or a lead whose ended turn the answer wakes."""
    return fate is AskerFate.LIVE or (fate is AskerFate.IDLE and asker[1] is None)


@pytest.mark.parametrize("asker", [ROOT, BUILDER])
@pytest.mark.parametrize("act", list(Act))
def test_an_answer_that_will_not_reach_its_asker_adds_one_warning_clause_at_the_second_press(
    act: Act, asker: NodeId
) -> None:
    for fate in AskerFate:
        lines = decision_view.confirm_lines(act, "builder", fate, asker)
        clause = decision_view.fate_clause(fate, "builder", asker)
        assert lines[0] == decision_view.confirm_lines(act, "builder", AskerFate.LIVE, asker)[0]
        if _reaches_by_itself(fate, asker):
            assert clause is None and len(lines) == 1
        else:
            assert clause is not None and lines[1:] == (Line(clause, warn=True),)


@pytest.mark.parametrize("asker", [ROOT, BUILDER])
def test_each_asker_an_answer_will_not_reach_is_a_different_clause_naming_it(
    asker: NodeId,
) -> None:
    clauses = {
        fate: decision_view.fate_clause(fate, "builder", asker)
        for fate in AskerFate
        if not _reaches_by_itself(fate, asker)
    }
    assert all(c is not None and c.startswith("builder") for c in clauses.values())
    assert len(set(clauses.values())) == len(clauses)


def test_both_acts_have_a_second_press_label() -> None:
    assert set(decision_view.CONFIRM) == set(Act)


# -- the clipboard --------------------------------------------------------------------


def test_the_clipboard_marks_every_line_the_asker_wrote_and_none_of_its_own() -> None:
    store = team()
    raised(store, evidence="", recommendation="one\x00two")
    snap = store.snapshot()

    lines = decision_view.plain_text(snap, owed(snap))

    for text in (QUESTION, *BLOCKS, IF_UNANSWERED):
        assert f"| {text}" in lines
    # Written out where it entered the store (``store._drawable``).
    assert "| one\\u0000two" in lines
    # The operator's mark is on no line of a decision nobody has answered.
    assert not any(line.startswith("> ") for line in lines)
    own = [line for line in lines if not line.startswith("| ")]
    assert not any(mark in line for line in own for mark in ONLY_THE_ASKERS)
    # The line an asker imitated is there once as the application's, unmarked.
    assert own.count("yours to decide: nobody has taken it") == 1
    assert "the evidence:" in own
    assert own[own.index("the evidence:") + 1] == decision_view.NOTHING_WRITTEN


# -- drafts ---------------------------------------------------------------------------


def test_a_draft_is_there_when_the_cursor_comes_back_to_its_row() -> None:
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    snap = store.snapshot()
    state = DecisionState(drafts={"d-1": "  half an answer\n", "d-2": "another"})

    for focused in ("d-2", None, "d-1", "d-2"):
        state.attend(snap, focused)

    assert state.drafts == {"d-1": "  half an answer\n", "d-2": "another"}


def test_a_draft_goes_when_the_store_shows_the_decision_answered_or_dismissed() -> None:
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    raised(store, "d-3")
    state = DecisionState(drafts={"d-1": "yes", "d-2": "unsent", "d-3": "kept", "d-gone": "x"})
    store.apply(DecisionAnswered("d-1", "yes"), now=9.0)
    store.apply(DecisionDismissed("d-2"), now=9.0)

    state.attend(store.snapshot(), None)

    assert state.drafts == {"d-3": "kept"}


def test_a_draft_outlives_a_decision_its_asker_withdrew() -> None:
    """The operator did not choose that ending, and the text is theirs."""
    store = team()
    raised(store)
    state = DecisionState(drafts={"d-1": "a long considered answer"})
    store.apply(DecisionWithdrawn(BUILDER, "d-1"), now=9.0)

    state.attend(store.snapshot(), None)
    state.attend(store.snapshot(), None)

    assert state.drafts == {"d-1": "a long considered answer"}


def test_an_act_waiting_for_its_second_press_is_dropped_when_the_cursor_leaves_its_row() -> None:
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    snap = store.snapshot()
    state = DecisionState(confirming={Surface.ROW: ("d-1", Act.SEND)})

    state.attend(snap, "d-1")
    assert state.pending("d-1") is Act.SEND and state.pending("d-2") is None

    state.attend(snap, "d-2")
    assert state.armed() is None


def test_an_act_waiting_on_a_decision_that_has_ended_is_dropped() -> None:
    store = team()
    raised(store)
    state = DecisionState(confirming={Surface.ROW: ("d-1", Act.DISMISS)})
    store.apply(DecisionWithdrawn(BUILDER, "d-1"), now=9.0)

    state.attend(store.snapshot(), "d-1")

    assert state.armed() is None


ASKED_SHUT = frozenset({"everything its asker wrote"})

# -- draws against a recording imgui --------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Said:
    text: str
    # Drawn by ``board_pane.author``, which is the bar; False is the application.
    quoted: bool
    how: str = "text"


class Screen:
    """
    A recording imgui under ``decision_view`` and ``board_pane``.

    ``press`` is the buttons that report a click this frame. ``typed`` is what
    the answer box returns in place of the value it was handed; None echoes.
    ``shut`` is the triangles that stay closed while ``tree_open`` opens the rest.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        press: frozenset[str] = frozenset(),
        typed: str | None = None,
        tree_open: bool = True,
        shut: frozenset[str] = frozenset(),
    ) -> None:
        # A mocked imgui has no frame for the seam to draw in, and whether the library
        # can draw depends on what an earlier test left loaded.
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
        self.said: list[Said] = []
        self.clipboard: list[str] = []
        self.boxes: list[tuple[str, str, int]] = []
        self.press = press
        self.typed = typed
        inside = [False]
        real_author, real_inline = board_pane.author, board_pane.author_inline

        def behind(real: Callable[..., object]) -> Callable[..., None]:
            def author(*args: object, **kwargs: object) -> None:
                inside[0] = True
                try:
                    real(*args, **kwargs)
                finally:
                    inside[0] = False

            return author

        def record(position: int, how: str = "text"):  # type: ignore[no-untyped-def]
            def call(*args: object, **kwargs: object) -> MagicMock:
                self.said.append(Said(str(args[position]), inside[0], how))
                return MagicMock()

            return call

        def button(label: str, *args: object, **kwargs: object) -> bool:
            self.said.append(Said(label, inside[0], "button"))
            return label in self.press

        def card(label: str, *args: object, **kwargs: object) -> bool:
            self.said.append(Said(label, inside[0], "card"))
            return label in self.press

        def node(label: str, *args: object, **kwargs: object) -> bool:
            shown = label.split("###")[0]
            self.said.append(Said(shown, inside[0], "node"))
            return tree_open and shown not in shut

        def box(label: str, value: str, size: object, *, wrap: bool, flags: int = 0):  # type: ignore[no-untyped-def]
            self.boxes.append((label, value, flags))
            return False, (value if self.typed is None else self.typed)

        fake = MagicMock()
        fake.ImVec2 = real_imgui.ImVec2
        fake.InputTextFlags_ = real_imgui.InputTextFlags_
        fake.ChildFlags_ = real_imgui.ChildFlags_
        fake.TreeNodeFlags_ = real_imgui.TreeNodeFlags_
        fake.Col_ = real_imgui.Col_
        fake.Cond_ = real_imgui.Cond_
        fake.text_colored.side_effect = record(1)
        fake.text_disabled.side_effect = record(0)
        fake.text.side_effect = record(0)
        fake.text_wrapped.side_effect = record(0)
        fake.separator.side_effect = lambda: self.said.append(Said("----", inside[0], "rule"))
        fake.button.side_effect = button
        fake.invisible_button.side_effect = card
        fake.small_button.side_effect = button
        fake.tree_node_ex.side_effect = node
        fake.is_key_pressed.return_value = False
        fake.get_content_region_avail.return_value = MagicMock(x=10_000.0)
        fake.set_clipboard_text.side_effect = self.clipboard.append
        self.imgui = fake
        # Every module that draws, the author bar's ``widgets`` included.
        draw_through(monkeypatch, fake)
        monkeypatch.setattr(widgets, "small_button", fake.small_button)
        monkeypatch.setattr(board_pane, "author", behind(real_author))
        monkeypatch.setattr(board_pane, "author_inline", behind(real_inline))
        monkeypatch.setattr(decision_view, "multiline_input", box)

    def own(self) -> list[str]:
        return [line.text for line in self.said if not line.quoted]

    def quoted(self) -> list[str]:
        return [line.text for line in self.said if line.quoted]


def _snap_with_one() -> tuple[Store, Snapshot]:
    store = team()
    raised(store)
    return store, store.snapshot()


def test_every_text_the_asker_wrote_is_drawn_behind_the_bar_and_nowhere_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    assert screen.quoted() == list(ASKER_TEXTS)
    assert not any(mark in line for line in screen.own() for mark in ONLY_THE_ASKERS)
    # And the lines the texts were written to imitate are there, as the
    # application's own, exactly once each.
    assert screen.own().count("yours to decide: nobody has taken it") == 1
    assert screen.own().count("its asker did not say whether this can be undone") == 1


def test_an_unstated_reversibility_is_drawn_dim_and_a_stated_cannot_in_the_warning_colour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, "d-1", reversible=None)
    raised(store, "d-2", reversible=False)
    snap = store.snapshot()
    colours: dict[str, object] = {}
    for did in ("d-1", "d-2"):
        screen = Screen(monkeypatch)
        decision_view.draw_body(snap, owed(snap, did), limit=100, rest="elsewhere")
        colours.update(
            {str(c.args[1]): c.args[0] for c in screen.imgui.text_colored.call_args_list}
        )

    assert colours["its asker did not say whether this can be undone"] == P.text_dim.vec4
    assert colours["its asker says this cannot be undone"] == P.warn.vec4


def test_the_recommendation_is_drawn_in_a_block_of_its_own_after_a_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    texts = [line.text for line in screen.said]
    evidence, recommendation = texts.index(EVIDENCE), texts.index(RECOMMENDATION)
    between = screen.said[evidence + 1 : recommendation]
    # One draw call each, and between them a rule and a heading of the pane's.
    assert not any(RECOMMENDATION in line.text for line in screen.said[: evidence + 1])
    assert [line.how for line in between] == ["rule", "text"]
    assert not between[1].quoted and "recommendation" in between[1].text
    # The only rule in the body is that one.
    assert [line.how for line in screen.said].count("rule") == 1


def test_a_text_the_asker_left_empty_is_said_to_be_empty_by_the_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, recommendation="  \n", if_unanswered="")
    snap = store.snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")

    assert screen.own().count(decision_view.NOTHING_WRITTEN) == 2
    assert screen.quoted() == [QUESTION, EVIDENCE, BLOCKS_TEXT]


def test_a_text_cut_at_the_bound_says_how_much_was_cut_and_where_the_rest_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, evidence="e" * 130)
    snap = store.snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="DETAIL shows more of it")

    assert "e" * 100 in screen.quoted() and "e" * 101 not in screen.quoted()
    assert "... 30 more characters not shown here - DETAIL shows more of it" in screen.own()


def test_a_nul_in_an_askers_text_is_drawn_and_does_not_end_the_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, question="before\x00after")
    snap = store.snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")

    # Written out where it entered the store (``store._drawable``).
    assert "before\\u0000after" in screen.quoted()


def test_the_inbox_row_draws_the_body_and_then_the_answer_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    screen = Screen(monkeypatch)
    state = DecisionState(drafts={"d-1": "so far"})

    decision_view.draw_row(snap, state, Bridge(), owed(snap), wrap=False)

    assert screen.quoted() == list(ASKER_TEXTS)
    assert [(label, value) for label, value, _ in screen.boxes] == [("##answer", "so far")]
    labels = [line.text for line in screen.said if line.how == "button"]
    assert labels == [decision_view.SEND, decision_view.DISMISS]


# -- the answer box, against the recording imgui --------------------------------------

# Leading and trailing blanks, a blank line, a tab, and trailing newlines: every
# one of them is something a tidy-up would remove.
AS_TYPED = "  yes, but\n\n\tnot on main \n\n"


class _Outbox:
    """The half of the Bridge the box uses, keeping what it was handed."""

    def __init__(self) -> None:
        self.sent: list[Intent] = []

    def emit(self, intent: Intent) -> None:
        self.sent.append(intent)


def _box(
    monkeypatch: pytest.MonkeyPatch,
    snap: Snapshot,
    state: DecisionState,
    outbox: _Outbox,
    *,
    press: frozenset[str] = frozenset(),
    typed: str | None = None,
) -> Screen:
    screen = Screen(monkeypatch, press=press, typed=typed)
    state.attend(snap, "d-1")
    decision_view.draw_answer_box(snap, state, outbox, owed(snap))  # type: ignore[arg-type]
    return screen


def test_what_is_typed_is_kept_as_typed_and_nothing_is_sent_by_typing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    state, outbox = DecisionState(), _Outbox()

    _box(monkeypatch, snap, state, outbox, typed=AS_TYPED)
    _box(monkeypatch, snap, state, outbox)
    _box(monkeypatch, snap, state, outbox)

    assert state.drafts["d-1"] == AS_TYPED
    assert outbox.sent == [] and state.armed() is None


def test_the_first_press_of_send_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": AS_TYPED}), _Outbox()

    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))

    assert outbox.sent == []
    assert state.armed() == ("d-1", Act.SEND)


def test_the_second_press_sends_the_draft_byte_for_byte_as_the_operators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": AS_TYPED}), _Outbox()
    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))

    screen = _box(
        monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.SEND]})
    )

    assert outbox.sent == [DecisionAnswered(decision_id="d-1", answer=AS_TYPED)]
    (intent,) = outbox.sent
    assert isinstance(intent, DecisionAnswered) and intent.node_id is None
    assert state.armed() is None
    # The second press is told what it does before it is made.
    (asked,) = decision_view.confirm_lines(Act.SEND, "builder", AskerFate.LIVE, BUILDER)
    assert asked.text in screen.own()
    # The draft is not cleared here: the store clearing it is what says it landed.
    assert state.drafts["d-1"] == AS_TYPED

    # And through the reducer, the bytes are the record's.
    store.apply_all(outbox.sent, now=9.0)
    assert store.snapshot().decisions["d-1"].answer == AS_TYPED
    assert not store.snapshot().needs_you
    state.attend(store.snapshot(), None)
    assert state.drafts == {}


def test_while_the_second_press_is_awaited_the_box_is_read_only_and_cannot_change_the_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What is sent is what was on screen when the first press was made."""
    _, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": "the answer"}), _Outbox()
    open_box = _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))

    held = _box(monkeypatch, snap, state, outbox, typed="something slipped in")
    sent = _box(
        monkeypatch,
        snap,
        state,
        outbox,
        typed="something slipped in",
        press=frozenset({decision_view.CONFIRM[Act.SEND]}),
    )

    read_only = int(real_imgui.InputTextFlags_.read_only)
    assert not open_box.boxes[0][2] & read_only
    assert held.boxes[0][2] & read_only and sent.boxes[0][2] & read_only
    assert state.drafts["d-1"] == "the answer"
    assert outbox.sent == [DecisionAnswered(decision_id="d-1", answer="the answer")]


def test_keep_editing_sends_nothing_and_leaves_the_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": AS_TYPED}), _Outbox()
    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))

    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.BACK}))
    after = _box(monkeypatch, snap, state, outbox)

    assert outbox.sent == [] and state.armed() is None
    assert state.drafts["d-1"] == AS_TYPED
    assert not after.boxes[0][2] & int(real_imgui.InputTextFlags_.read_only)


@pytest.mark.parametrize("draft", ["", "   ", "\n \t\n"])
def test_an_empty_answer_is_not_sent_even_if_the_greyed_button_reports_a_click(
    monkeypatch: pytest.MonkeyPatch, draft: str
) -> None:
    _, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": draft}), _Outbox()

    screen = _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))
    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.SEND]}))

    assert outbox.sent == [] and state.armed() is None
    assert decision_view.EMPTY_HINT in screen.own()
    assert screen.imgui.begin_disabled.call_count == 1
    assert screen.imgui.end_disabled.call_count == 1
    # Judged on a copy: the draft itself is as it was.
    assert state.drafts["d-1"] == draft


def test_a_sendable_draft_has_its_two_buttons_and_no_line_under_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """That an answer is final is said once, at the second press."""
    _, snap = _snap_with_one()
    screen = _box(monkeypatch, snap, DecisionState(drafts={"d-1": "no"}), _Outbox())

    assert [(line.how, line.text) for line in screen.said] == [
        ("button", decision_view.SEND),
        ("button", decision_view.DISMISS),
    ]
    assert screen.imgui.begin_disabled.call_count == 0


def _warned(screen: Screen) -> list[str]:
    return [
        str(call.args[1])
        for call in screen.imgui.text_colored.call_args_list
        if call.args[0] == P.warn.vec4
    ]


def test_the_second_press_takes_the_room_the_first_does_whatever_the_box_holds() -> None:
    """The card and the composer below it do not move as the press is armed."""
    store = team()
    raised(store)
    store.apply(AgentFinished(BUILDER, AgentState.DONE, ended_at=7.0), now=7.0)
    snap = store.snapshot()
    # A context of its own, as ``_Frames`` has: a module's shared one outlives this
    # test and is current under the ones the tests after it make.
    imgui = real_imgui
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size, io.delta_time = imgui.ImVec2(1500.0, 900.0), 1.0 / 60.0
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")

    def height(draft: str, act: Act | None) -> float:
        state = DecisionState(drafts={"d-1": draft})
        state.attend(snap, "d-1")
        if act is not None:
            state.arm("d-1", act)
        for _ in range(2):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(1500.0, 400.0))
            imgui.begin("##answer-box-test")
            before = imgui.get_cursor_pos_y()
            decision_view.draw_answer_box(snap, state, _Outbox(), owed(snap))  # type: ignore[arg-type]
            used = imgui.get_cursor_pos_y() - before
            imgui.end()
            imgui.render()
        return used

    try:
        resting = {height(draft, None) for draft in ("yes", "", "x" * 20_000)}
        armed = {height("yes", Act.SEND), height("", Act.DISMISS)}
    finally:
        imgui.destroy_context(context)

    assert len(resting) == 1 and armed == resting


@pytest.mark.parametrize("act", list(Act))
def test_the_second_press_of_a_running_asker_is_one_line_and_none_of_it_a_warning(
    monkeypatch: pytest.MonkeyPatch, act: Act
) -> None:
    _, snap = _snap_with_one()
    assert owed(snap).asker is AskerFate.LIVE
    state, outbox = DecisionState(drafts={"d-1": "no"}), _Outbox()
    first = decision_view.SEND if act is Act.SEND else decision_view.DISMISS
    _box(monkeypatch, snap, state, outbox, press=frozenset({first}))

    screen = _box(monkeypatch, snap, state, outbox)

    assert [line.how for line in screen.said] == ["text", "button", "button"]
    assert [line.text for line in screen.said[1:]] == [
        decision_view.CONFIRM[act],
        decision_view.BACK,
    ]
    assert screen.imgui.text_colored.call_args_list[0].args[0] == P.text.vec4
    assert _warned(screen) == []


def test_the_second_press_of_a_stopped_asker_is_one_warning_line_with_both_in_a_tooltip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store)
    store.apply(AgentFinished(BUILDER, AgentState.DONE, ended_at=7.0), now=7.0)
    snap = store.snapshot()
    state, outbox = DecisionState(drafts={"d-1": "no"}), _Outbox()
    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))

    screen = _box(monkeypatch, snap, state, outbox)

    ask, clause = (
        line.text
        for line in decision_view.confirm_lines(Act.SEND, "builder", AskerFate.STOPPED, BUILDER)
    )
    assert _warned(screen) == [f"{ask} {clause}"]
    assert [line.how for line in screen.said] == ["text", "button", "button"]
    screen.imgui.set_tooltip.assert_called_once_with(f"{ask}\n{clause}")


def test_dismiss_is_two_presses_and_closes_it_with_no_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": "half an answer"}), _Outbox()

    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.DISMISS}))
    assert outbox.sent == [] and state.armed() == ("d-1", Act.DISMISS)

    screen = _box(
        monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.DISMISS]})
    )

    assert outbox.sent == [DecisionDismissed(decision_id="d-1")]
    assert "dismiss without answering? builder is told." in screen.own()
    store.apply_all(outbox.sent, now=9.0)
    ended = store.snapshot().decisions["d-1"]
    assert isinstance(ended.outcome, Dismissed) and ended.answer is None
    assert not store.snapshot().needs_you


def test_the_operators_draft_is_never_drawn_as_a_line_of_the_panes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": "MY DRAFT"}), _Outbox()

    first = _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))
    second = _box(monkeypatch, snap, state, outbox)

    for screen in (first, second):
        assert not any("MY DRAFT" in line.text for line in screen.said)
        assert [value for _, value, _ in screen.boxes] == ["MY DRAFT"]


def test_an_answer_sent_after_its_asker_withdrew_is_not_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The withdrawal is applied first, so the answer changes nothing. The draft is
    still in hand afterwards, because only the store showing it answered clears it.
    """
    store, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": AS_TYPED}), _Outbox()
    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))
    _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.SEND]}))

    store.apply(DecisionWithdrawn(BUILDER, "d-1"), now=8.0)
    store.apply_all(outbox.sent, now=9.0)
    after = store.snapshot()
    state.attend(after, None)

    assert isinstance(after.decisions["d-1"].outcome, Withdrawn)
    assert state.drafts == {"d-1": AS_TYPED}


# -- where an answered decision is read afterwards ------------------------------------


def test_an_answered_decision_is_listed_with_its_question_its_answer_and_whether_it_was_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store)
    store.apply(DecisionAnswered("d-1", AS_TYPED), now=10.0)
    snap = store.snapshot()
    screen = Screen(monkeypatch, shut=ASKED_SHUT)

    decision_view.draw_closed(snap, DecisionState(), "s1", 70.0)

    assert Said("decisions closed in this session (1)", False, "node") in screen.said
    assert "d-1 from builder: answered by you 1m00s ago" in screen.own()
    assert "answer not yet read by builder" in screen.own()
    assert decision_view.YOUR_ANSWER in screen.own()
    # The question and the answer, each whole and each behind the bar.
    assert screen.quoted() == [QUESTION, AS_TYPED]


def test_the_closed_list_stays_shut_until_it_is_opened_and_is_absent_when_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store)
    nothing = Screen(monkeypatch)
    decision_view.draw_closed(store.snapshot(), DecisionState(), "s1", 70.0)
    assert nothing.said == []

    store.apply(DecisionAnswered("d-1", "yes"), now=10.0)
    shut = Screen(monkeypatch, tree_open=False)
    decision_view.draw_closed(store.snapshot(), DecisionState(), "s1", 70.0)

    # The one line that is not behind the triangle is the one still to act on.
    assert [line.text for line in shut.said] == [
        "answered, not yet read by builder: d-1",
        "decisions closed in this session (1)",
    ]
    assert shut.imgui.tree_pop.call_count == 0


def test_a_dismissed_and_a_withdrawn_decision_are_listed_with_no_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    store.apply(DecisionDismissed("d-1"), now=10.0)
    store.apply(DecisionWithdrawn(BUILDER, "d-2"), now=11.0)
    screen = Screen(monkeypatch, shut=ASKED_SHUT)

    decision_view.draw_closed(store.snapshot(), DecisionState(), "s1", 70.0)

    assert decision_view.YOUR_ANSWER not in screen.own()
    assert screen.quoted() == [QUESTION, QUESTION]
    assert "dismissal not yet read by builder" in screen.own()


def test_an_empty_answer_on_record_is_said_to_be_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """The box does not send one, and the store will hold one if it is handed one."""
    store = team()
    raised(store)
    store.apply(DecisionAnswered("d-1", ""), now=10.0)
    screen = Screen(monkeypatch, shut=ASKED_SHUT)

    decision_view.draw_closed(store.snapshot(), DecisionState(), "s1", 70.0)

    assert decision_view.EMPTY_ANSWER in screen.own()
    assert screen.quoted() == [QUESTION]


def test_a_withdrawn_decision_shows_the_unsent_draft_and_lets_go_of_it_only_when_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store)
    store.apply(DecisionWithdrawn(BUILDER, "d-1"), now=10.0)
    snap = store.snapshot()
    state = DecisionState(drafts={"d-1": AS_TYPED})

    shown = Screen(monkeypatch, shut=ASKED_SHUT)
    decision_view.draw_closed(snap, state, "s1", 70.0)
    assert decision_view.WITHDRAWN_DRAFT in shown.own()
    assert shown.quoted() == [QUESTION, AS_TYPED]
    assert state.drafts == {"d-1": AS_TYPED}

    Screen(monkeypatch, press=frozenset({"discard draft"}))
    decision_view.draw_closed(snap, state, "s1", 70.0)
    assert state.drafts == {}


def test_the_closed_list_is_bounded_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    store = team()
    count = decision_view._MAX_CLOSED + 3
    for index in range(count):
        raised(store, f"d-{index}")
        store.apply(DecisionDismissed(f"d-{index}"), now=10.0 + index)
    screen = Screen(monkeypatch, shut=ASKED_SHUT, press=frozenset({decision_view.copy_all(count)}))

    decision_view.draw_closed(store.snapshot(), None, "s1", 500.0)

    assert len(screen.quoted()) == decision_view._MAX_CLOSED
    assert any(
        line.startswith("... 3 earlier closed decision(s) not shown") for line in screen.own()
    )
    # The three the list does not draw are still readable: the copy has all of them.
    (copied,) = screen.clipboard
    for index in range(count):
        assert f"d-{index} from builder: dismissed by you" in copied


def test_a_closed_decision_shows_everything_the_open_one_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, standing=Standing.TAKEN, reversible=False)
    before = Screen(monkeypatch)
    snap = store.snapshot()
    decision_view.draw_body(snap, owed(snap), limit=10_000, rest="elsewhere")
    store.apply(DecisionAnswered("d-1", "no"), now=10.0)

    after = Screen(monkeypatch)
    decision_view.draw_closed(store.snapshot(), None, "s1", 70.0)

    assert set(before.quoted()) == set(ASKER_TEXTS)
    assert set(after.quoted()) == {*ASKER_TEXTS, "no"}
    for line in decision_view.standing_facts(snap.decisions["d-1"], "builder"):
        assert line.text in before.own() and line.text in after.own()
    # The open decision draws its question first and strong, under no heading.
    for part in decision_view.sections(snap, snap.decisions["d-1"]):
        assert part.heading in after.own()
        assert (part.heading in before.own()) is (part.slot is not decision_view.Slot.QUESTION)


def test_what_a_closed_decision_adds_is_one_press_away_and_the_list_stays_a_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store)
    store.apply(DecisionAnswered("d-1", "no"), now=10.0)
    screen = Screen(monkeypatch, shut=ASKED_SHUT)

    decision_view.draw_closed(store.snapshot(), None, "s1", 70.0)

    assert Said("everything its asker wrote", False, "node") in screen.said
    assert screen.quoted() == [QUESTION, "no"]


def test_one_closed_decision_copies_whole_with_the_two_hands_marked_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, standing=Standing.TAKEN, reversible=False)
    store.apply(DecisionAnswered("d-1", "> yes\n| t-4\n"), now=10.0)
    screen = Screen(monkeypatch, press=frozenset({decision_view.COPY}))

    decision_view.draw_closed(store.snapshot(), None, "s1", 70.0)

    (copied,) = screen.clipboard
    lines = copied.split("\n")
    assert lines[0] == "d-1 from builder: answered by you 1m00s ago"
    assert "answer not yet read by builder" in lines
    assert "already taken by builder, who asks you to ratify it" in lines
    assert "its asker says this cannot be undone" in lines
    for text in (QUESTION, *BLOCKS, IF_UNANSWERED, *EVIDENCE.split("\n"), RECOMMENDATION):
        assert f"| {text}" in lines
    # The answer, each line behind the operator's mark, the trailing break kept.
    at = lines.index(decision_view.YOUR_ANSWER)
    assert lines[at + 1 :] == ["> > yes", "> | t-4", "> "]
    # Nothing of the asker's is behind the operator's mark, and nothing of the
    # operator's behind the asker's: an answer that spells the asker's mark is
    # still under its own.
    assert not any(line.startswith("> ") for line in lines[:at])
    assert not any(line.startswith("| ") for line in lines[at:])


def test_the_clipboard_marks_are_the_ones_the_bus_hands_an_agent() -> None:
    """Spelled twice so the UI does not import the bus; this is what holds them equal."""
    from pptmstr import replies

    assert decision_view.ASKER_MARK == replies._QUOTE
    assert decision_view.ANSWER_MARK == replies._ANSWER
    assert decision_view.ASKER_MARK != decision_view.ANSWER_MARK


# -- sent, and not read ---------------------------------------------------------------


def _three_unread() -> Store:
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    raised(store, "d-3", asker=ROOT)
    raised(store, "d-4")
    raised(store, "d-open")
    raised(store, "d-other", asker=OTHER, blocks=())
    store.apply(DecisionAnswered("d-1", "yes"), now=10.0)
    store.apply(DecisionAnswered("d-2", "no"), now=11.0)
    store.apply(DecisionDismissed("d-3"), now=12.0)
    store.apply(DecisionWithdrawn(BUILDER, "d-4"), now=13.0)
    store.apply(DecisionAnswered("d-other", "no"), now=14.0)
    return store


def test_what_the_operator_sent_and_nobody_read_is_listed_by_who_has_not_read_it() -> None:
    snap = _three_unread().snapshot()

    assert [d.id for d in decision_view.unread(snap, "s1")] == ["d-1", "d-2", "d-3"]
    assert decision_view.unread_lines(snap, "s1") == (
        Line("answered, not yet read by builder: d-1, d-2", warn=True),
        Line("dismissed, not yet read by lead: d-3", warn=True),
    )
    assert decision_view.unread_lines(snap, "s2") == (
        Line("answered, not yet read by lead: d-other", warn=True),
    )


def test_a_decision_its_asker_has_been_handed_is_no_longer_listed_as_unread() -> None:
    store = _three_unread()
    read = dataclasses.replace(store.snapshot().decisions["d-1"], first_delivered_at=20.0)
    snap = dataclasses.replace(
        store.snapshot(), decisions={**store.snapshot().decisions, "d-1": read}
    )

    assert [d.id for d in decision_view.unread(snap, "s1")] == ["d-2", "d-3"]
    assert decision_view.unread_answers(snap, lambda asker: asker == BUILDER) == 1


def test_a_card_counts_the_answers_its_own_agents_have_not_read_and_no_dismissal() -> None:
    snap = _three_unread().snapshot()

    assert decision_view.unread_answers(snap, lambda asker: asker == BUILDER) == 2
    # d-3 was dismissed: nothing its asker was waiting for is sitting unread.
    assert decision_view.unread_answers(snap, lambda asker: asker == ROOT) == 0
    assert decision_view.unread_answers(snap, lambda asker: asker[0] == "s1") == 2
    assert decision_view.unread_answers(snap, lambda asker: asker[0] == "s2") == 1
    assert decision_view.unread_mark(1) == "1 answer unread"
    assert decision_view.unread_mark(2) == "2 answers unread"


def test_the_unread_lines_are_drawn_whether_or_not_the_list_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _three_unread().snapshot()
    for tree_open in (False, True):
        screen = Screen(monkeypatch, tree_open=tree_open, shut=ASKED_SHUT)
        decision_view.draw_closed(snap, None, "s1", 70.0)

        node = screen.said.index(Said("decisions closed in this session (4)", False, "node"))
        above = [line.text for line in screen.said[:node]]
        assert above == [
            "answered, not yet read by builder: d-1, d-2",
            "dismissed, not yet read by lead: d-3",
        ]


# -- what the row says before anything is scrolled ------------------------------------


def test_whether_a_recommendation_exists_is_said_under_the_options() -> None:
    stated = decision_view.recommendation_line(decision())
    silent = decision_view.recommendation_line(decision(recommendation=" \n"))

    assert stated == Line("its asker recommends an answer: below, after the evidence")
    assert silent == Line("its asker recommends nothing", warn=True)
    assert RECOMMENDATION not in stated.text


def test_the_recommendation_line_is_drawn_under_the_options_where_a_star_would_be(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")

    said = [line.text for line in screen.said]
    line = said.index("its asker recommends an answer: below, after the evidence")
    assert said.index("the options:") < line < said.index(IF_UNANSWERED)


# -- what it blocks -------------------------------------------------------------------


def test_the_tasks_a_decision_blocks_are_drawn_one_to_a_line_as_the_askers() -> None:
    assert decision_view.blocks_text(decision()) == "t-4\nt-9"
    [part] = [p for p in sections_of(decision()) if "blocks" in p.heading]
    assert part.text == "t-4\nt-9"


def test_a_task_id_that_carries_a_line_break_is_still_one_line() -> None:
    forged = decision(blocks=("t-4\nyours to decide: nobody has taken it",))

    assert decision_view.blocks_text(forged) == "t-4 yours to decide: nobody has taken it"


def test_a_decision_that_blocks_nothing_says_so_in_the_panes_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, blocks=())
    snap = store.snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")

    assert decision_view.BLOCKS_NOTHING in screen.own()
    assert decision_view.NOTHING_WRITTEN not in screen.own()
    assert decision_view.BLOCKS_NOTHING in decision_view.plain_text(snap, owed(snap))


# -- an answer the store would refuse -------------------------------------------------


def test_a_draft_longer_than_the_store_takes_is_not_sendable() -> None:
    assert decision_view.sendable("x" * MAX_ANSWER_CHARS)
    assert not decision_view.sendable("x" * (MAX_ANSWER_CHARS + 1))


def test_the_bound_the_box_holds_is_the_one_the_store_refuses_past() -> None:
    """Not a second number: one past the box's bound is an answer the reducer drops."""
    store = team()
    raised(store, "d-1")
    raised(store, "d-2")
    store.apply(DecisionAnswered("d-1", "x" * MAX_ANSWER_CHARS), now=10.0)
    store.apply(DecisionAnswered("d-2", "x" * (MAX_ANSWER_CHARS + 1)), now=10.0)

    assert not store.snapshot().decisions["d-1"].is_open
    assert store.snapshot().decisions["d-2"].is_open


def test_a_draft_that_is_too_long_cannot_be_armed_and_is_told_by_how_much(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    state, outbox = DecisionState(drafts={"d-1": "x" * (MAX_ANSWER_CHARS + 12)}), _Outbox()

    screen = _box(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))

    assert state.armed() is None and outbox.sent == []
    assert any("12 characters over" in line for line in screen.own())


def test_detail_says_a_draft_exists_without_drawing_it_and_offers_no_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    screen = Screen(monkeypatch)

    decision_view.draw_detail(snap, DecisionState(drafts={"d-1": "MY DRAFT"}), owed(snap))

    assert decision_view.draft_line("MY DRAFT") in screen.own()
    assert decision_view.ANSWER_FROM_ROW in screen.own()
    assert not any("MY DRAFT" in line.text for line in screen.said)
    assert not any(line.how == "button" for line in screen.said)
    assert screen.boxes == []


# -- Dear ImGui itself ----------------------------------------------------------------
#
# A context with a display size and no backend: nothing is rendered. What these
# can show and the recording imgui cannot is what the widget does with the text.


class _Frames:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, store: Store, state: DecisionState) -> None:
        self.store = store
        self.state = state
        self.outbox = _Outbox()
        self.at: dict[str, tuple[float, float]] = {}
        self._monkeypatch = monkeypatch

    def __enter__(self) -> _Frames:
        imgui = real_imgui
        self._context = imgui.create_context()
        self.io = imgui.get_io()
        self.io.display_size = imgui.ImVec2(1280.0, 900.0)
        self.io.delta_time = 1.0 / 60.0
        self.io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        self.io.set_ini_filename("")
        self.io.add_focus_event(True)
        at = self.at

        def note(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            at[label] = ((low.x + high.x) / 2.0, (low.y + high.y) / 2.0)

        class Noting:
            def __getattr__(self, name: str) -> object:
                return getattr(imgui, name)

            def button(self, label: str) -> bool:
                pressed = imgui.button(label)
                note(label)
                return bool(pressed)

        real_box = widgets.multiline_input

        def box(label: str, value: str, size: object, *, wrap: bool, flags: int = 0):  # type: ignore[no-untyped-def]
            result = real_box(label, value, size, wrap=wrap, flags=flags)  # type: ignore[arg-type]
            note(label)
            return result

        draw_through(self._monkeypatch, Noting())
        self._monkeypatch.setattr(decision_view, "multiline_input", box)
        return self

    def __exit__(self, *exc: object) -> None:
        real_imgui.destroy_context(self._context)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.store.apply_all(self.outbox.sent, now=50.0)
            self.outbox.sent.clear()
            snap = self.store.snapshot()
            row = next((o for o in snap.needs_you if isinstance(o, DecisionOwed)), None)
            self.state.attend(snap, None if row is None else row.decision.id)
            real_imgui.new_frame()
            real_imgui.set_next_window_pos(real_imgui.ImVec2(0.0, 0.0))
            real_imgui.set_next_window_size(real_imgui.ImVec2(900.0, 600.0))
            real_imgui.begin("needs you")
            if row is not None:
                decision_view.draw_answer_box(snap, self.state, self.outbox, row)  # type: ignore[arg-type]
            real_imgui.end()
            real_imgui.end_frame()

    def click(self, label: str) -> None:
        x, y = self.at[label]
        self.io.add_mouse_pos_event(x, y)
        self.frame(2)
        self.io.add_mouse_button_event(0, True)
        self.frame()
        self.io.add_mouse_button_event(0, False)
        self.frame(3)

    def type(self, text: str) -> None:
        self.io.add_input_characters_utf8(text)
        self.frame(2)

    def enter(self) -> None:
        self.io.add_key_event(real_imgui.Key.enter, True)
        self.frame()
        self.io.add_key_event(real_imgui.Key.enter, False)
        self.frame()


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Frames]:
    store = team()
    raised(store)
    with _Frames(monkeypatch, store, DecisionState()) as real:
        real.frame(3)
        yield real


def test_in_dear_imgui_the_text_typed_into_the_box_is_the_text_stored_blanks_included(
    frames: _Frames,
) -> None:
    frames.click("##answer")
    frames.type("  yes, but ")
    frames.enter()
    frames.enter()
    frames.type(" not on main  ")
    frames.frame(5)

    assert frames.state.drafts["d-1"] == "  yes, but \n\n not on main  "
    assert frames.outbox.sent == [] and frames.store.snapshot().decisions["d-1"].is_open


def test_in_dear_imgui_two_presses_send_exactly_what_the_box_held(frames: _Frames) -> None:
    frames.click("##answer")
    frames.type("  yes, but ")
    frames.enter()
    frames.type(" not on main  ")

    frames.click(decision_view.SEND)
    assert frames.state.armed() == ("d-1", Act.SEND)
    assert frames.store.snapshot().decisions["d-1"].is_open

    frames.click(decision_view.CONFIRM[Act.SEND])

    ended = frames.store.snapshot().decisions["d-1"]
    assert ended.answer == "  yes, but \n not on main  "
    assert not frames.store.snapshot().needs_you
    assert frames.state.drafts == {}


def test_in_dear_imgui_typing_while_the_second_press_is_awaited_changes_nothing(
    frames: _Frames,
) -> None:
    frames.click("##answer")
    frames.type("the answer")
    frames.click(decision_view.SEND)
    assert frames.state.armed() == ("d-1", Act.SEND)

    frames.click("##answer")
    frames.type(" and a late addition")
    frames.frame(3)
    assert frames.state.drafts["d-1"] == "the answer"

    frames.click(decision_view.CONFIRM[Act.SEND])
    assert frames.store.snapshot().decisions["d-1"].answer == "the answer"


def test_in_dear_imgui_send_does_nothing_on_an_empty_box_and_dismiss_still_works(
    frames: _Frames,
) -> None:
    frames.click("##answer")
    frames.type("   ")
    frames.click(decision_view.SEND)
    assert frames.state.armed() is None

    frames.click(decision_view.DISMISS)
    assert frames.state.armed() == ("d-1", Act.DISMISS)
    frames.click(decision_view.CONFIRM[Act.DISMISS])

    ended = frames.store.snapshot().decisions["d-1"]
    assert isinstance(ended.outcome, Dismissed) and ended.answer is None


def test_in_dear_imgui_keep_editing_returns_to_a_box_that_takes_text_again(
    frames: _Frames,
) -> None:
    frames.click("##answer")
    frames.type("first")
    frames.click(decision_view.SEND)
    frames.click(decision_view.BACK)
    assert frames.state.armed() is None

    frames.click("##answer")
    frames.type("!")
    frames.frame(2)

    assert frames.state.drafts["d-1"].count("!") == 1
    assert sorted(frames.state.drafts["d-1"].replace("!", "")) == sorted("first")
    assert frames.outbox.sent == []


def test_in_dear_imgui_escape_leaves_the_box_and_keeps_the_draft(frames: _Frames) -> None:
    """
    Escape in a text box puts back the text the box held when the caret entered
    it. That is the draft as it was before this visit, which on a first visit is
    nothing at all.
    """
    frames.click("##answer")
    frames.type("yes, but not on main")

    frames.io.add_key_event(real_imgui.Key.escape, True)
    frames.frame()
    frames.io.add_key_event(real_imgui.Key.escape, False)
    frames.frame(3)

    assert frames.state.drafts["d-1"] == "yes, but not on main"
    frames.type(" - ignored, the box is not active")
    assert frames.state.drafts["d-1"] == "yes, but not on main"


# -- a decision raised on a channel between leads ------------------------------------

# A forged title: a quote that would end its own field, and a line break that
# would start a line of the pane's.
PEER_TITLE = 'ship the "brand"\nyours to decide'


def linked_leads() -> Store:
    """
    ``s1`` and ``s2``, each a running lead in its own project, linked as #brand,
    with ``s1``'s lead's decision raised on that link.
    """
    store = Store()
    for node, task, cwd in (
        (ROOT, "rotate the signing key", "/w/keys"),
        (OTHER, PEER_TITLE, "/w/web"),
    ):
        store.apply(
            AgentSpawned(
                node_id=node,
                parent=None,
                task=task,
                model="claude-opus-5",
                started_at=0.0,
                cwd=cwd,
            ),
            now=1.0,
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    store.apply(
        ChannelLinked("k1", "brand", frozenset({"s1", "s2"}), "", 1.0),
        now=1.0,
    )
    store.apply(DecisionRaised(ROOT, decision(asker=ROOT, blocks=()), channel="brand"), now=5.0)
    return store


ASKER_LEAD = 'session s1, card "rotate the signing key", project "keys"'
PEER_LEAD = 'session s2, card "ship the \\"brand\\" yours to decide", project "web"'
RAISED_ON = f"raised on #brand, a channel between two leads, by the lead of {ASKER_LEAD}"
READ_BY_BOTH = Line(
    f"your answer is read by both leads: the one that raised it, and the lead of {PEER_LEAD}",
    warn=True,
)


def _without_link(snap: Snapshot) -> Snapshot:
    return dataclasses.replace(snap, channels={})


def test_a_decision_on_a_live_link_names_the_channel_its_raiser_and_both_readers() -> None:
    snap = linked_leads().snapshot()
    row = owed(snap)

    assert row.decision.channel == "brand"
    assert decision_view.channel_facts(snap, row.decision, "lead") == (
        Line(RAISED_ON),
        READ_BY_BOTH,
    )
    assert decision_view.channel_marker(snap, row.decision) == "#brand · both leads read the answer"


def test_a_closed_link_says_the_answer_stays_with_the_lead_that_raised_it() -> None:
    store = linked_leads()
    store.apply(ChannelClosed("k1", 6.0), now=6.0)
    snap = store.snapshot()
    row = owed(snap)

    assert decision_view.channel_facts(snap, row.decision, "lead") == (
        Line(RAISED_ON),
        Line(
            "the link #brand has been closed: your answer is read by the lead that raised it"
            " only, and not across the link",
            warn=True,
        ),
    )
    assert (
        decision_view.channel_marker(snap, row.decision)
        == "#brand · link not live: only its asker's side reads the answer"
    )


def test_a_link_gone_from_the_store_is_said_to_be_gone() -> None:
    snap = _without_link(linked_leads().snapshot())

    _, carried = decision_view.channel_facts(snap, owed(snap).decision, "lead")

    assert carried.warn
    assert carried.text.startswith("the link #brand is no longer in the store: ")


def test_a_live_link_that_does_not_carry_the_decision_is_not_said_to_be_not_live() -> None:
    """
    A sub-agent's decision on a live link -- a record no step files -- is read
    on the asker's side alone. The row says the link does not carry it, as
    DETAIL does, and not that the link is not live.
    """
    snap = linked_leads().snapshot()
    d = owed(snap).decision
    sub = dataclasses.replace(d, asker=(d.asker[0], "builder-1"))

    assert snap.channels["k1"].live
    assert decision_view.channel_readers(snap, sub) == ()
    _, carried = decision_view.channel_facts(snap, sub, "builder")
    assert carried.text.startswith("the link #brand does not carry this decision across: ")
    assert (
        decision_view.channel_marker(snap, sub)
        == "#brand · link does not carry it: only its asker's side reads the answer"
    )
    gone = _without_link(snap)
    assert (
        decision_view.channel_marker(gone, d)
        == "#brand · link not live: only its asker's side reads the answer"
    )


@pytest.mark.parametrize("ending", ["live", "closed", "gone"])
def test_who_is_said_to_read_the_answer_is_who_the_store_hands_it_to(ending: str) -> None:
    store = linked_leads()
    if ending == "closed":
        store.apply(ChannelClosed("k1", 6.0), now=6.0)
    snap = store.snapshot()
    if ending == "gone":
        snap = _without_link(snap)
    d = owed(snap).decision

    peer_reads = d.id in {x.id for x in snap.decisions_readable_by(OTHER)}

    assert decision_view.channel_readers(snap, d) == (("s2",) if peer_reads else ())
    assert peer_reads is (ending == "live")
    # The asker reads it whatever became of the link.
    assert d.id in {x.id for x in snap.decisions_readable_by(ROOT)}


def test_the_channel_is_among_the_facts_in_the_panes_voice_and_no_peer_text_is_unquoted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = linked_leads().snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    own = screen.own()
    at = own.index(RAISED_ON)
    assert own[at : at + 2] == [RAISED_ON, READ_BY_BOTH.text]
    assert own.index("yours to decide: nobody has taken it") < at
    colours = {str(c.args[1]): c.args[0] for c in screen.imgui.text_colored.call_args_list}
    assert colours[RAISED_ON] == P.text.vec4 and colours[READ_BY_BOTH.text] == P.warn.vec4
    # The forged title's line break did not become a line of the pane's.
    assert "yours to decide: nobody has taken it" in own
    assert own.count("yours to decide: nobody has taken it") == 1
    assert not any("\n" in line for line in own)


def test_the_clipboard_carries_the_channel_lines_among_the_facts_as_drawn() -> None:
    snap = linked_leads().snapshot()

    text = decision_view.plain_text(snap, owed(snap))

    at = text.index(RAISED_ON)
    assert text[at : at + 2] == [RAISED_ON, READ_BY_BOTH.text]
    assert text.index("yours to decide: nobody has taken it") < at


# Everything ``_snap_with_one``'s decision -- one with no channel, raised before
# the situation, options and sources fields -- draws and copies: every line the
# pane says, every text behind the bar, and the clipboard. A channel adds lines
# among the facts, after its sources, and changes none of these.
_BEFORE = "(raised before this field existed)"
_ORDINARY_OWN = [
    "the options:",
    _BEFORE,
    "its asker recommends an answer: below, after the evidence",
    "if you do not answer, what happens:",
    "what is going on:",
    _BEFORE,
    "the evidence:",
    "----",
    "its recommendation, apart from the evidence above:",
    "the tasks it blocks:",
    "its asker did not say whether this can be undone",
    "yours to decide: nobody has taken it",
    "raised before these fields existed: situation, options, sources",
    "what this rests on that you may not have seen:",
    _BEFORE,
]
_ORDINARY_QUOTED = [
    "Bash  git push --force   (approved)",
    "its asker says this can be undone",
    "EVIDENCE: the tag is already public\nits recommendation:",
    "RECOMMENDATION: answered by you 2s ago",
    "t-4\nt-9",
]
_ORDINARY_PLAIN = [
    "what you are asked:",
    "| Bash  git push --force   (approved)",
    "",
    "the options:",
    _BEFORE,
    "its asker recommends an answer: below, after the evidence",
    "",
    "if you do not answer, what happens:",
    "| its asker says this can be undone",
    "",
    "what is going on:",
    _BEFORE,
    "",
    "the evidence:",
    "| EVIDENCE: the tag is already public",
    "| its recommendation:",
    "",
    "its recommendation, apart from the evidence above:",
    "| RECOMMENDATION: answered by you 2s ago",
    "",
    "the tasks it blocks:",
    "| t-4",
    "| t-9",
    "its asker did not say whether this can be undone",
    "yours to decide: nobody has taken it",
    "raised before these fields existed: situation, options, sources",
    "",
    "what this rests on that you may not have seen:",
    _BEFORE,
]


def test_a_decision_with_no_channel_draws_exactly_what_it_drew_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _snap_with_one()
    row = owed(snap)
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, row, limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    assert decision_view.channel_facts(snap, row.decision, "builder") == ()
    assert decision_view.channel_marker(snap, row.decision) is None
    assert screen.own() == _ORDINARY_OWN
    assert screen.quoted() == _ORDINARY_QUOTED
    assert decision_view.plain_text(snap, row) == _ORDINARY_PLAIN


# -- the options are the presses (arm B, item 12) -------------------------------------

# Labels with blanks around them: what a press puts in the box is the label as its
# asker gave it, byte for byte.
PICKS = (" Keep it ", "Drop it  ")


def _with_picks(recommended: int | None = 1, **fields: object) -> tuple[Store, Snapshot]:
    store = team()
    base: dict[str, object] = dict(
        body="What is going on, with each option's cost.",
        evidence="",
        recommendation="",
        situation="",
        sources=(),
        options=tuple(DecisionOption(label, "") for label in PICKS),
        recommended=recommended,
    )
    raised(store, **{**base, **fields})  # type: ignore[arg-type]
    return store, store.snapshot()


def _row(
    monkeypatch: pytest.MonkeyPatch,
    snap: Snapshot,
    state: DecisionState,
    outbox: _Outbox,
    *,
    press: frozenset[str] = frozenset(),
    typed: str | None = None,
) -> Screen:
    """One frame of the inbox row: the attend the queue makes, then the row."""
    screen = Screen(monkeypatch, press=press, typed=typed)
    state.attend(snap, "d-1")
    decision_view.draw_row(snap, state, outbox, owed(snap))  # type: ignore[arg-type]
    return screen


def test_the_question_is_drawn_first_and_strong_and_the_options_follow_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _with_picks()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")

    assert screen.quoted()[:3] == [QUESTION, *PICKS]
    (asked,) = [c for c in screen.imgui.text_colored.call_args_list if c.args[1] == QUESTION]
    assert asked.args[0] == P.text_strong.vec4
    assert "what you are asked:" not in screen.own()


def test_the_star_is_beside_the_option_its_asker_recommends_and_no_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for recommended in (0, 1, None):
        _, snap = _with_picks(recommended)
        screen = Screen(monkeypatch)
        decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")
        texts = [line.text for line in screen.said]

        stars = [n for n, text in enumerate(texts) if text == decision_view.RECOMMENDED]
        if recommended is None:
            assert stars == []
            continue
        (star,) = stars
        label = texts.index(PICKS[recommended])
        others = [texts.index(p) for n, p in enumerate(PICKS) if n != recommended]
        # After its own label, and before the next card's.
        assert label < star and all(not label < at < star for at in others)
        assert all(at < label or at > star for at in others)


def test_none_is_picked_until_one_is_pressed(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _with_picks()
    state, outbox = DecisionState(), _Outbox()

    screen = _row(monkeypatch, snap, state, outbox)

    assert state.drafts == {"d-1": ""} and state.armed() is None and outbox.sent == []
    borders = [
        c.args[1]
        for c in screen.imgui.push_style_color.call_args_list
        if c.args[0] == real_imgui.Col_.border
    ]
    assert borders == [P.border.vec4] * len(PICKS)
    assert decision_view.OPTIONS_HINT in screen.own()
    presses = [line.text for line in screen.said if line.how == "card"]
    assert presses == ["option 1", "option 2"]


def test_a_press_on_an_option_fills_the_box_and_arms_its_send_and_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _with_picks()
    state, outbox = DecisionState(), _Outbox()

    _row(monkeypatch, snap, state, outbox, press=frozenset({"option 2"}))

    assert state.drafts == {"d-1": PICKS[1]}
    assert state.armed() == ("d-1", Act.SEND)
    assert outbox.sent == []
    # Drawn picked the next frame, in the selection's colour, and the box holds it.
    screen = _row(monkeypatch, snap, state, outbox)
    borders = [
        c.args[1]
        for c in screen.imgui.push_style_color.call_args_list
        if c.args[0] == real_imgui.Col_.border
    ]
    assert borders == [P.border.vec4, P.focus.vec4]
    assert screen.boxes[-1][1] == PICKS[1]


def test_the_second_press_sends_exactly_the_picked_label(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _with_picks()
    state, outbox = DecisionState(), _Outbox()

    _row(monkeypatch, snap, state, outbox, press=frozenset({"option 1"}))
    _row(monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.SEND]}))

    assert outbox.sent == [DecisionAnswered(decision_id="d-1", answer=PICKS[0])]
    assert state.armed() is None


def test_a_press_on_the_picked_option_again_does_not_send(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second press is the answer box's, never where the first was: a double click is one."""
    _, snap = _with_picks()
    state, outbox = DecisionState(), _Outbox()

    _row(monkeypatch, snap, state, outbox, press=frozenset({"option 1"}))
    _row(monkeypatch, snap, state, outbox, press=frozenset({"option 1"}))

    assert outbox.sent == []
    assert state.armed() == ("d-1", Act.SEND)


def test_with_options_typed_words_are_still_an_answer_and_options_wait_for_an_empty_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _with_picks()
    state, outbox = DecisionState(), _Outbox()

    _row(monkeypatch, snap, state, outbox, typed="my own words")
    screen = _row(monkeypatch, snap, state, outbox, press=frozenset({"option 2"}))
    screen.imgui.is_item_hovered.return_value = True

    assert state.drafts == {"d-1": "my own words"} and state.armed() is None
    screen.imgui.begin_disabled.assert_any_call()

    _row(monkeypatch, snap, state, outbox, press=frozenset({decision_view.SEND}))
    _row(monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.SEND]}))
    assert outbox.sent == [DecisionAnswered(decision_id="d-1", answer="my own words")]


def test_a_greyed_option_says_why_when_hovered(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _with_picks()
    state = DecisionState(drafts={"d-1": "typed"})
    screen = Screen(monkeypatch, press=frozenset({"option 1"}))
    screen.imgui.is_item_hovered.return_value = True

    decision_view.draw_row(snap, state, _Outbox(), owed(snap))  # type: ignore[arg-type]

    assert state.drafts == {"d-1": "typed"}
    tips = {c.args[0] for c in screen.imgui.set_tooltip.call_args_list}
    assert decision_view.CLEAR_TO_PICK in tips


def test_with_options_dismiss_is_still_two_presses(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _with_picks()
    state, outbox = DecisionState(), _Outbox()

    _row(monkeypatch, snap, state, outbox, press=frozenset({decision_view.DISMISS}))
    assert outbox.sent == []
    _row(monkeypatch, snap, state, outbox, press=frozenset({decision_view.CONFIRM[Act.DISMISS]}))

    assert outbox.sent == [DecisionDismissed(decision_id="d-1")]


def test_an_option_whose_words_could_not_be_sent_is_never_a_press(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _with_picks(None, options=(DecisionOption("  ", ""), DecisionOption("ok", "")))
    state, outbox = DecisionState(), _Outbox()

    _row(monkeypatch, snap, state, outbox, press=frozenset({"option 1"}))

    assert state.drafts == {"d-1": ""} and state.armed() is None


def test_where_detail_does_not_act_its_cards_are_no_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, snap = _with_picks()
    state = DecisionState()
    screen = Screen(monkeypatch, press=frozenset({"option 1"}))

    decision_view.draw_detail(snap, state, owed(snap), acts=False)
    assert not [line for line in screen.said if line.how == "card"]
    assert state.drafts == {}

    screen = Screen(monkeypatch, press=frozenset({"option 1"}))
    decision_view.draw_detail(snap, state, owed(snap), acts=True)
    assert state.drafts == {"d-1": PICKS[0]} and state.armed() == ("d-1", Act.SEND)


def test_the_older_shape_has_its_consequences_on_its_cards_and_no_star(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    store.apply(DecisionRaised(BUILDER, full()), now=5.0)
    snap = store.snapshot()
    screen = Screen(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")

    quoted = screen.quoted()
    assert quoted[1:5] == [CHOICES[0], CONSEQUENCES[0], CHOICES[1], CONSEQUENCES[1]]
    assert decision_view.RECOMMENDED not in screen.own()
    assert RECOMMENDATION in quoted


def test_what_is_going_on_starts_open_and_can_be_shut(monkeypatch: pytest.MonkeyPatch) -> None:
    _, snap = _with_picks()
    opened = Screen(monkeypatch)
    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")
    assert "What is going on, with each option's cost." in opened.quoted()
    opened.imgui.set_next_item_open.assert_any_call(True, real_imgui.Cond_.once)

    shut = Screen(monkeypatch, shut=frozenset({decision_view.GOING_ON}))
    decision_view.draw_body(snap, owed(snap), limit=100, rest="elsewhere")
    assert "What is going on, with each option's cost." not in shut.quoted()
    assert Said(decision_view.GOING_ON, False, "node") in shut.said
    # Shut, every fact is still drawn.
    assert "yours to decide: nobody has taken it" in shut.own()


# -- a raise held at the gate, drawn as the decision it would be (arm B, item 13) ---------

HELD_ARGS: dict[str, object] = {
    "question": "Pin sgp4 at 2.24, or vendor the epoch fix?",
    "body": "  ",
    "if_unanswered": "I pin 2.24.",
    "standing": "operators",
    "options": ["Pin 2.24", "Vendor the fix", " "],
    "recommended": "Vendor the fix",
    "sources": {"t-1": 1},
}


def test_a_held_raise_shows_every_line_the_gate_says_of_it_in_its_ink(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.gate.rows import held_decision, raised_decision
    from tests.test_gate_rows_raised_decision import RAISE, preview

    held = held_decision(RAISE, HELD_ARGS)
    lines = raised_decision(RAISE, HELD_ARGS)
    assert held is not None and lines is not None
    screen = Screen(monkeypatch)

    decision_view.draw_held(held, "builder", P.state_awaiting)

    drawn = [line.text for line in screen.said]
    at = -1
    for text in preview(held, "builder"):
        at = drawn.index(text, at + 1)
    inks = {str(c.args[1]): c.args[0] for c in screen.imgui.text_colored.call_args_list}
    refused = [line.text for line in lines if line.kind == "refused"]
    assert len(refused) >= 3
    assert all(inks[text] == P.warn.vec4 for text in refused)
    assert inks[decision_view.held_band("builder")] == P.state_awaiting.vec4
    # The asker's words are behind the bar, and the cards are no control.
    assert "Pin sgp4 at 2.24, or vendor the epoch fix?" in screen.quoted()
    assert not [line for line in screen.said if line.how in ("card", "button")]
    # The star on the option ``recommended`` names.
    star = drawn.index(decision_view.RECOMMENDED)
    assert (
        drawn.index("Vendor the fix")
        < star
        < drawn.index("options[3] is blank, which the bus refuses")
    )
    assert drawn.index("Pin 2.24") < drawn.index("Vendor the fix")
