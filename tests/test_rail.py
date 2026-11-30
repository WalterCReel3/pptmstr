"""
The rail and the queue row once an obligation need not mean its node has stopped.

An approval, a question and a failure are read off a node that is parked or dead,
and exclude each other on one node. A decision is a record its asker filed: the
asker may be working, and it sits beside any of the other three. These pin what
that changes on a card -- its height, its badge, its sub-agent count -- and that
every lookup the queue row makes for an obligation has an answer for a decision.

The cards and rows themselves are drawn by imgui and are not drawn here.

The second half is the persisted fleet on the rail: a closed card, a session off
the fleet, and ended sub-agents that are hidden. Those snapshots are built by the real
reducer and drawn through ``rail.draw`` against the stub ``test_inbox_rail`` keeps,
so what is asserted is the strings and buttons the pane submitted. No pixel of it
has been looked at.
"""

from __future__ import annotations

import dataclasses
import itertools
from types import MappingProxyType
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr import theme
from pptmstr.command import Command
from pptmstr.intents import (
    AgentFinished,
    AgentResumed,
    AgentSpawned,
    ApprovalRequested,
    ModelReported,
    SessionDetached,
    SessionRecalled,
    TaskClaimRequested,
    TaskDeclared,
    TaskReleased,
)
from pptmstr.model import (
    AbandonedCall,
    AgentRecord,
    AgentState,
    ApprovalNeeded,
    AskerFate,
    CallAbandoned,
    CheckInDue,
    CommandOwed,
    Decision,
    DecisionOwed,
    EndedHow,
    NodeId,
    Obligation,
    ObligationKind,
    PeerMailHeld,
    PeerQuestionUnanswered,
    PendingApproval,
    QuestionPending,
    Recalled,
    SessionFailed,
    Snapshot,
    Standing,
    Task,
    TranscriptPresence,
    WakeChainHeld,
)
from pptmstr.store import Store
from pptmstr.theme import DISCLOSURE_GLYPH, STATE_GLYPH
from pptmstr.ui import detail, inbox, rail
from pptmstr.ui.focus import FocusState, OnNode
from tests.test_inbox_rail import Drawn, _collect, _stub_imgui

ROOT: NodeId = ("s1", None)
CHILD: NodeId = ("s1", "agent-a")


def record(
    node: NodeId,
    parent: NodeId | None = None,
    *,
    state: AgentState = AgentState.THINKING,
    agent_type: str | None = None,
) -> AgentRecord:
    return AgentRecord(
        node_id=node,
        parent=parent,
        depth=0 if parent is None else 1,
        state=state,
        topic="working",
        task="reconcile disagreeing TLE sets",
        model="claude-sonnet-5",
        agent_type=agent_type,
        cwd="/x/orbital",
    )


def decision(node: NodeId = ROOT, did: str = "d-1") -> DecisionOwed:
    return DecisionOwed(
        node=node,
        since=1.0,
        summary=f"decision {did} from lead: yours to take; reversible: not stated",
        decision=Decision(
            id=did,
            asker=node,
            question="which schema?",
            blocks=(),
            if_unanswered="",
            evidence="",
            recommendation="",
            standing=Standing.OPERATORS,
            reversible=None,
            raised_at=1.0,
        ),
        asker=AskerFate.LIVE,
    )


def command(node: NodeId = ROOT, n: int = 1) -> CommandOwed:
    cid = f"cmd-20261013T12000{n}Z-{n:012x}"
    return CommandOwed(
        node=node,
        since=4.0,
        summary=f"command asked from lead: 1 line, 12 characters; {cid}",
        command=Command(
            id=cid,
            asker=node,
            asked="make install",
            reason="",
            expects="",
            asked_at=1_790_000_000.0,
        ),
        asker=AskerFate.LIVE,
    )


def approval(node: NodeId = ROOT) -> ApprovalNeeded:
    return ApprovalNeeded(
        node=node,
        since=1.0,
        summary="Write /tmp/x",
        approval=PendingApproval(
            id="p1",
            node=node,
            tool_name="Write",
            tool_use_id="tu",
            raw_args={},
            summary="Write /tmp/x",
            requested_at=1.0,
        ),
    )


def question(node: NodeId = ROOT) -> QuestionPending:
    return QuestionPending(node=node, since=2.0, summary="ended its turn")


def failure(node: NodeId = ROOT) -> SessionFailed:
    return SessionFailed(node=node, since=3.0, summary="died")


def held_wake(node: NodeId = ROOT) -> WakeChainHeld:
    return WakeChainHeld(
        node=node, since=4.0, summary="#brand: wakes held", link="k1", channel="brand"
    )


def peer_question(node: NodeId = ROOT) -> PeerQuestionUnanswered:
    return PeerQuestionUnanswered(
        node=node,
        since=5.0,
        summary="#brand: a question is unanswered",
        question="c-1",
        link="k1",
        channel="brand",
    )


def peer_held(node: NodeId = ROOT) -> PeerMailHeld:
    return PeerMailHeld(
        node=node,
        since=6.0,
        summary="#brand: 1 message(s) held",
        link="k1",
        channel="brand",
        messages=("c-2",),
        why="is not open in this run",
    )


def check_in_due(node: NodeId = ROOT) -> CheckInDue:
    return CheckInDue(
        node=node, since=7.0, summary="#brand: check-in due", link="k1", channel="brand"
    )


def abandoned(node: NodeId = ROOT) -> CallAbandoned:
    call = AbandonedCall(approval=approval(node).approval, waited=259_200.0, at=8.0)
    return CallAbandoned(
        node=node, since=8.0, summary="gave up unanswered: Write /tmp/x", call=call
    )


ONE_OF_EACH: dict[ObligationKind, Obligation] = {
    ObligationKind.APPROVAL: approval(),
    ObligationKind.QUESTION: question(),
    ObligationKind.FAILURE: failure(),
    ObligationKind.DECISION: decision(),
    ObligationKind.COMMAND: command(),
    ObligationKind.WAKE_CHAIN: held_wake(),
    ObligationKind.PEER_QUESTION: peer_question(),
    ObligationKind.PEER_HELD: peer_held(),
    ObligationKind.CHECK_IN: check_in_due(),
    ObligationKind.ABANDONED: abandoned(),
}


def test_this_file_has_one_of_every_kind() -> None:
    assert set(ONE_OF_EACH) == set(ObligationKind)


# -- height ------------------------------------------------------------------------


def test_a_working_session_that_owes_only_decisions_is_not_blocked() -> None:
    working = record(ROOT, state=AgentState.RUNNING_TOOL)

    assert rail._density(working, [decision(), decision(did="d-2")]) == "active"


@pytest.mark.parametrize("stops", [approval(), question(), failure()], ids=lambda o: o.kind.value)
def test_a_decision_beside_something_that_stops_the_node_leaves_it_blocked(
    stops: Obligation,
) -> None:
    assert rail._density(record(ROOT), [decision(), stops]) == "blocked"
    assert rail._density(record(ROOT), [stops]) == "blocked"


@pytest.mark.parametrize("state", [AgentState.DONE, AgentState.CANCELLED])
def test_a_finished_agent_with_an_open_decision_keeps_the_height_that_has_a_badge(
    state: AgentState,
) -> None:
    """
    The one-line height draws no badge, so an ended card is that height only when
    it owes nothing: otherwise a decision whose asker finished shows on no card.
    """
    ended = record(ROOT, state=state)

    assert rail._density(ended, []) == "ended"
    assert rail._density(ended, [decision()]) == "active"


def test_a_working_session_that_owes_only_a_command_is_not_blocked() -> None:
    """Its asker was told to carry on: nothing on the card has stopped."""
    working = record(ROOT, state=AgentState.RUNNING_TOOL)

    assert rail._density(working, [command(), command(n=2)]) == "active"
    assert rail._density(working, [command(), decision()]) == "active"


@pytest.mark.parametrize("stops", [approval(), question(), failure()], ids=lambda o: o.kind.value)
def test_a_command_beside_something_that_stops_the_node_leaves_it_blocked(
    stops: Obligation,
) -> None:
    assert rail._density(record(ROOT), [command(), stops]) == "blocked"


@pytest.mark.parametrize("state", [AgentState.DONE, AgentState.CANCELLED])
def test_a_finished_agent_with_an_open_command_is_never_the_height_with_no_badge(
    state: AgentState,
) -> None:
    """A command can be running after its asker has finished, and is cancelled from its row."""
    assert rail._density(record(ROOT, state=state), [command()]) == "active"


def test_a_sub_agent_with_only_a_command_open_is_not_counted_as_waiting() -> None:
    subs = [record(CHILD, ROOT, state=AgentState.RUNNING_TOOL, agent_type="builder")]

    working = rail._subs_signal(subs, [command(CHILD)])
    parked = rail._subs_signal(subs, [command(CHILD), approval(CHILD)])

    assert working is not None and "waiting" not in working[0]
    assert parked is not None and "1 waiting" in parked[0]


def test_commands_are_badged_per_kind_and_said_in_words() -> None:
    owed = [command(), approval(), command(n=2), decision()]

    assert rail._badges(owed) == (
        (ObligationKind.APPROVAL, 1),
        (ObligationKind.DECISION, 1),
        (ObligationKind.COMMAND, 2),
    )
    assert rail.commands_waiting(owed) == 2
    assert rail.commands_mark(2) == "2 commands waiting"
    assert rail.commands_mark(1) == "1 command waiting"


# -- the badge ---------------------------------------------------------------------


def _mixes() -> list[list[Obligation]]:
    """
    Every mix of kinds, each in three orders: as listed, reversed, and turned
    by one. Not every permutation: with eight kinds that is 109,600 cases for
    an order the function sorts by one table. Three orders put each kind of a
    mix both first and last of it, which is what an order a sort missed shows.
    """
    kinds = list(ObligationKind)
    orders: list[tuple[ObligationKind, ...]] = []
    for size in range(1, len(kinds) + 1):
        for chosen in itertools.combinations(kinds, size):
            for order in (chosen, chosen[::-1], chosen[1:] + chosen[:1]):
                if order not in orders[-3:]:
                    orders.append(order)
    return [[ONE_OF_EACH[kind] for kind in order] for order in orders]


@pytest.mark.parametrize("owed", _mixes(), ids=lambda owed: "+".join(o.kind.value for o in owed))
def test_a_card_has_one_badge_for_each_kind_it_owes_and_no_other(owed: list[Obligation]) -> None:
    """
    Every mix in every order. The approval mark on a card with nothing awaiting
    approval tells the operator a call is parked where none is.
    """
    badges = rail._badges(owed)

    assert {kind for kind, _ in badges} == {o.kind for o in owed}
    assert all(count == 1 for _, count in badges)
    # Whatever order they were owed in, they are drawn in the one order.
    assert [kind for kind, _ in badges] == [k for k in rail._BADGE_ORDER if k in dict(badges)]


def test_a_parked_call_and_three_decisions_do_not_read_as_four_calls() -> None:
    owed = [decision(did="d-1"), approval(), decision(did="d-2"), decision(did="d-3")]

    assert rail._badges(owed) == ((ObligationKind.APPROVAL, 1), (ObligationKind.DECISION, 3))
    assert sum(count for _, count in rail._badges(owed)) == len(owed)


def test_a_card_that_owes_nothing_has_no_badge() -> None:
    assert rail._badges([]) == ()


def test_the_badge_order_ranks_every_kind_once() -> None:
    """A kind missing from it is an obligation that badges no card."""
    assert sorted(rail._BADGE_ORDER, key=lambda k: k.value) == sorted(
        ObligationKind, key=lambda k: k.value
    )


def test_what_stops_work_is_badged_ahead_of_a_decision() -> None:
    assert [kind for kind, _ in rail._badges([decision(), question(), failure()])] == [
        ObligationKind.FAILURE,
        ObligationKind.QUESTION,
        ObligationKind.DECISION,
    ]


def test_a_finished_agent_with_an_answer_it_has_not_read_keeps_a_height_that_can_say_so() -> None:
    """
    The agent that finished before reading its answer is the case the mark is
    for, and the one-line height draws no state line to put it on.
    """
    for state in (AgentState.DONE, AgentState.CANCELLED):
        ended = record(ROOT, state=state)
        assert rail._density(ended, []) == "ended"
        assert rail._density(ended, [], unread=1) == "active"
    assert rail._density(record(ROOT), [approval()], unread=1) == "blocked"


# -- the sub-agent count -------------------------------------------------------------


def test_a_sub_agent_with_only_a_decision_open_is_not_counted_as_waiting() -> None:
    subs = [record(CHILD, ROOT, state=AgentState.RUNNING_TOOL, agent_type="builder")]

    working = rail._subs_signal(subs, [decision(CHILD)])
    parked = rail._subs_signal(subs, [decision(CHILD), approval(CHILD)])

    assert working is not None and "waiting" not in working[0]
    assert parked is not None and "1 waiting" in parked[0]


def test_a_decision_is_still_counted_on_its_sessions_card() -> None:
    owed = (decision(CHILD), decision(ROOT, "d-2"))
    snap = Snapshot(
        seq=1,
        nodes=MappingProxyType({ROOT: record(ROOT), CHILD: record(CHILD, ROOT)}),
        order=(ROOT, CHILD),
        needs_you=owed,
        any_active=True,
    )

    assert len(rail._by_session(snap)["s1"]) == 2


# -- what the queue row and the detail header look up ----------------------------------


@pytest.mark.parametrize("known", [True, False], ids=["asker has a record", "asker has none"])
def test_every_lookup_a_row_makes_has_an_answer_for_a_decision(known: bool) -> None:
    """
    ``inbox._row`` and ``detail._header`` index three tables by kind and ask two
    functions about the obligation before they draw anything. None may raise for
    a decision, with or without a record behind its asker.
    """
    obligation = decision(CHILD)
    records = (record(ROOT), record(CHILD, ROOT, agent_type="builder")) if known else ()
    snap = Snapshot(
        seq=1,
        nodes=MappingProxyType({r.node_id: r for r in records}),
        order=tuple(r.node_id for r in records),
        needs_you=(obligation,),
        any_active=False,
    )

    assert theme.OBLIGATION_GLYPH[obligation.kind]
    assert theme.THEMES[theme.REQUIRED_THEMES[0]].obligation(obligation.kind)
    assert detail._KIND_LABEL[obligation.kind] == "wants a decision"
    assert inbox.spawn_marker(snap, obligation) is None
    title, qualifier = inbox.identity(snap, obligation)
    assert title == ("reconcile disagreeing TLE sets" if known else "session")
    assert qualifier.endswith("/ builder" if known else "/ sub-agent")
    assert obligation.key == "decision:d-1"


# -- the persisted fleet: what the pane submits -----------------------------------------

LEAD: NodeId = ("live", None)
A: NodeId = ("live", "agent-a")
B: NodeId = ("live", "agent-b")
C: NodeId = ("live", "agent-c")
OLD: NodeId = ("old", None)
# Wall-clock seconds, as a session file holds them, and the reading a frame took.
WALL = 1_800_000_000.0
# The monotonic reading the same frame took. Nothing on a closed card may use it.
MONOTONIC = 100.0


def launch(node: NodeId, parent: NodeId | None = None, *, role: str | None = None) -> AgentSpawned:
    return AgentSpawned(
        node_id=node,
        parent=parent,
        task="reconcile disagreeing TLE sets",
        model="claude-sonnet-5",
        started_at=1.0,
        agent_type=role,
    )


def recall(session: str = "old", *, task: str = "port the parser", **said: Any) -> SessionRecalled:
    return SessionRecalled(
        session_id=session, task=task, model="claude-sonnet-5", recalled=Recalled(**said)
    )


def team(*ended: NodeId) -> Store:
    """A working lead with three sub-agents, those named having finished."""
    store = Store()
    store.apply(launch(LEAD))
    for node, role in ((A, "scout"), (B, "builder"), (C, "skeptic")):
        store.apply(launch(node, LEAD, role=role))
    for node in ended:
        store.apply(AgentFinished(node, AgentState.DONE, ended_at=5.0))
    return store


def opened() -> rail.RailState:
    return rail.RailState(expanded={"live"})


class Frame:
    """
    One ``rail.draw`` against the stub: what it submitted and what it was given.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        snap: Snapshot,
        *,
        state: rail.RailState | None = None,
        cursor: NodeId | None = None,
        clicked: int | None = None,
        hovered: int | None = None,
        mouse: tuple[float, float] = (0.0, 0.0),
        **kw: Any,
    ) -> None:
        fake, ring = _stub_imgui(monkeypatch, hovered=hovered, clicked=clicked, mouse=mouse)
        # The New Task line draws a link, which needs a real context; it is drawn
        # in one in tests/test_fleet_empty.py. Here, that it was drawn, and with what.
        self.new_task: list[object] = []
        monkeypatch.setattr(rail, "new_task_line", self.new_task.append)
        self.menus: list[NodeId] = []
        monkeypatch.setattr(
            rail.session_menu, "draw_popup", lambda _w, rec, **_kw: self.menus.append(rec.node_id)
        )
        self.focus = FocusState(target=OnNode(cursor, pinned=True) if cursor else None)
        self.target = self.focus.target
        self.state = state if state is not None else rail.RailState()
        rail.draw(snap, self.focus, self.state, MONOTONIC, MagicMock(), **kw)
        self.out: Drawn = _collect(fake, ring)
        self.fake = fake
        self.empty = [str(c.args[0]) for c in fake.text_disabled.call_args_list]

    @property
    def text(self) -> list[str]:
        return self.out.text

    def tone(self, text: str) -> Any:
        """The colour one drawn string was given."""
        return next(c.args[0] for c in self.fake.text_colored.call_args_list if c.args[1] == text)


# -- a closed card ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ended_how", "words"),
    [
        (EndedHow.CLOSED, "closed"),
        (EndedHow.SHUTDOWN, "closed"),
        (EndedHow.FAILED, "failed, then closed"),
        (None, "ended without closing"),
    ],
    ids=["closed", "shutdown", "failed", "not said"],
)
@pytest.mark.parametrize(
    "presence", [TranscriptPresence.PRESENT, TranscriptPresence.UNKNOWN], ids=lambda p: p.value
)
def test_a_closed_card_draws_its_title_and_the_files_account_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
    ended_how: EndedHow | None,
    words: str,
    presence: TranscriptPresence,
) -> None:
    """
    The whole of what the pane drew, so a spend, a state label, an elapsed time or
    a ring slipped onto the card fails here whatever it reads.
    """
    store = Store()
    store.apply(
        recall(
            ended_how=ended_how,
            last_active=WALL - 3 * 3600 - 59,
            transcript=presence,
            cost_usd=4.2,
            error="boom",
        )
    )

    frame = Frame(monkeypatch, store.snapshot(), now_wall=WALL)

    assert frame.text == [
        "UNFILED",
        "1 closed",
        STATE_GLYPH[AgentState.DONE],
        "port the parser",
        f"{words} · 3h ago",
    ]
    assert frame.out.rings == 0
    assert frame.tone(f"{words} · 3h ago") == rail.P.text_dim.vec4
    assert frame.tone(STATE_GLYPH[AgentState.DONE]) == rail.P.text_dim.vec4
    line_h = 18.0
    assert frame.out.cards == [(300.0, line_h * rail._LINES["ended"] + rail._PAD * 2)]


def test_a_closed_card_never_reads_as_a_finished_run_that_cost_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The record is DONE with zero usage because those fields cannot say nothing. A
    session launched and finished here draws both; the recalled one beside it must
    draw neither.
    """
    store = Store()
    store.apply(launch(LEAD))
    store.apply(AgentFinished(LEAD, AgentState.DONE, ended_at=5.0))
    ran_here = Frame(monkeypatch, store.snapshot(), now_wall=WALL).text
    assert "done" in ran_here and "session $0.00" in ran_here

    store = Store()
    store.apply(recall(ended_how=EndedHow.CLOSED, last_active=WALL - 60))
    closed = Frame(monkeypatch, store.snapshot(), now_wall=WALL).text

    assert not any("done" in line or "$" in line for line in closed)
    assert "closed · 1m ago" in closed


@pytest.mark.parametrize(
    ("said", "now_wall"),
    [({}, WALL), ({"last_active": WALL - 60}, None), ({}, None)],
    ids=["the file has no time", "the frame was given no wall clock", "neither"],
)
def test_a_closed_card_with_no_age_to_give_says_so(
    monkeypatch: pytest.MonkeyPatch, said: dict[str, float], now_wall: float | None
) -> None:
    store = Store()
    store.apply(recall(ended_how=EndedHow.CLOSED, **said))

    frame = Frame(monkeypatch, store.snapshot(), now_wall=now_wall)

    assert frame.text[-1] == "closed · last active not known"


def test_a_closed_cards_age_is_not_measured_against_the_frames_monotonic_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    ``now`` is seconds since boot. A wall time subtracted from it is a large
    negative number, which a clamp would draw as "<1m ago" for a week-old session.
    """
    store = Store()
    store.apply(recall(ended_how=EndedHow.CLOSED, last_active=WALL - 7 * 86400))

    assert Frame(monkeypatch, store.snapshot(), now_wall=WALL).text[-1] == "closed · 7d ago"


@pytest.mark.parametrize("ended_how", [EndedHow.CLOSED, EndedHow.FAILED, None])
def test_a_closed_card_whose_transcript_is_gone_says_that_and_warns(
    monkeypatch: pytest.MonkeyPatch, ended_how: EndedHow | None
) -> None:
    store = Store()
    store.apply(
        recall(ended_how=ended_how, last_active=WALL - 60, transcript=TranscriptPresence.GONE)
    )

    frame = Frame(monkeypatch, store.snapshot(), now_wall=WALL)

    assert frame.text[-2:] == ["port the parser", "transcript gone — can only be removed"]
    assert frame.tone(rail.TRANSCRIPT_GONE) == rail.P.warn.vec4
    assert not any("ago" in line or "done" in line or "$" in line for line in frame.text)


def test_a_closed_card_whose_file_recorded_no_task_is_titled_by_its_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = Store()
    store.apply(recall("0f3a-session", task="", ended_how=EndedHow.CLOSED))

    assert "0f3a-session" in Frame(monkeypatch, store.snapshot()).text


def test_a_closed_card_is_the_one_line_height_whatever_else_is_asked() -> None:
    store = Store()
    store.apply(recall(ended_how=EndedHow.FAILED))
    rec = store.snapshot().nodes[OLD]

    assert rail._density(rec, [], unread=3) == "ended"
    assert rail._density(rec, [question(OLD)]) == "ended"


@pytest.mark.parametrize("owed", [peer_question, peer_held], ids=["question", "held mail"])
def test_a_closed_card_that_owes_draws_its_badge_on_the_one_line(
    monkeypatch: pytest.MonkeyPatch, owed: Any
) -> None:
    """
    A peer question to a recalled lead, or mail held for one, leaves the card
    recalled (a wake cannot reach it) and in NEEDS YOU: the one line carries the
    badge beside the file's account, and still no spend, state or ring.
    """
    store = Store()
    store.apply(recall(ended_how=EndedHow.CLOSED, last_active=WALL - 60))
    row = owed(OLD)
    snap = dataclasses.replace(store.snapshot(), needs_you=(row,))

    frame = Frame(monkeypatch, snap, now_wall=WALL)

    assert frame.text[-3:] == ["port the parser", "closed · 1m ago", rail._badge_text(row.kind, 1)]
    assert frame.out.rings == 0
    assert frame.out.cards == [(300.0, 18.0 * rail._LINES["ended"] + rail._PAD * 2)]


@pytest.mark.parametrize(
    ("seconds", "reads"),
    [
        (-5.0, "<1m ago"),
        (59.9, "<1m ago"),
        (60.0, "1m ago"),
        (3599.0, "59m ago"),
        (3600.0, "1h ago"),
        (86399.0, "23h ago"),
        (86400.0, "1d ago"),
        (40 * 86400.0, "40d ago"),
    ],
)
def test_an_age_is_one_unit_and_never_overstated(seconds: float, reads: str) -> None:
    assert rail._ago(seconds) == reads


def test_a_resumed_session_draws_as_a_running_one_again(monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store()
    store.apply(recall(ended_how=EndedHow.CLOSED, last_active=WALL - 60))
    store.apply(launch(OLD))

    frame = Frame(monkeypatch, store.snapshot(), now_wall=WALL)

    assert "1 session" in frame.text
    assert not any("closed" in line for line in frame.text)
    assert frame.out.rings == 1


# -- the project header -----------------------------------------------------------------


def test_the_header_counts_closed_sessions_apart_from_the_ones_run_here(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = Store()
    store.apply(launch(LEAD))
    store.apply(launch(("live-2", None)))
    assert "2 sessions" in Frame(monkeypatch, store.snapshot()).text

    store.apply(recall("old"))
    store.apply(recall("older"))
    frame = Frame(monkeypatch, store.snapshot())
    assert "2 sessions · 2 closed" in frame.text
    assert "2 sessions" not in frame.text and "4 sessions" not in frame.text

    only_closed = Store()
    only_closed.apply(recall("old"))
    assert "1 closed" in Frame(monkeypatch, only_closed.snapshot()).text


# -- off the fleet ----------------------------------------------------------------------


def test_a_session_off_the_fleet_is_not_drawn_and_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = Store()
    store.apply(launch(LEAD))
    store.apply(recall("old", task="port the parser"))
    store.apply(recall("older", task="rename the module"))
    before = Frame(monkeypatch, store.snapshot())
    assert "1 session · 2 closed" in before.text and len(before.out.cards) == 3

    store.apply(SessionDetached("old"))
    snap = store.snapshot()
    assert snap.off_fleet("old")

    frame = Frame(monkeypatch, snap)

    assert "port the parser" not in frame.text
    assert "rename the module" in frame.text
    assert "1 session · 1 closed" in frame.text
    assert len(frame.out.cards) == 2
    assert OLD not in frame.menus
    # Left out of the drawing, not out of the store.
    assert OLD in snap.nodes


def test_a_fleet_with_every_session_removed_says_it_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The snapshot still holds the record, so a pane keyed on that draws no header,
    no card and no text at all.
    """
    store = Store()
    store.apply(recall("old"))
    store.apply(SessionDetached("old"))
    snap = store.snapshot()
    assert snap.order and snap.off_fleet("old")

    frame = Frame(monkeypatch, snap)

    assert frame.empty == ["no sessions"]
    assert frame.new_task == [], "no line where there is nothing for it to do"
    assert frame.text == [] and frame.out.cards == []

    act = MagicMock()
    offered = Frame(monkeypatch, snap, new_task=act)
    assert offered.empty == ["no sessions"]
    assert offered.new_task == [act], "the New Task line, in place of 'the launcher below'"


def test_a_project_whose_sessions_were_all_removed_has_no_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = Store()
    store.apply(launch(LEAD))
    store.apply(SessionRecalled("old", "port the parser", "m", Recalled(), cwd="/x/elsewhere"))
    assert "ELSEWHERE" in Frame(monkeypatch, store.snapshot()).text

    store.apply(SessionDetached("old"))

    assert "ELSEWHERE" not in Frame(monkeypatch, store.snapshot()).text


def test_a_removed_session_that_comes_to_owe_is_drawn_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What is on the fleet is ``Snapshot.off_fleet``, not the flag the operator set."""
    store = Store()
    store.apply(recall("old"))
    store.apply(SessionDetached("old"))
    store.apply(launch(OLD))

    assert "reconcile disagreeing TLE sets" in Frame(monkeypatch, store.snapshot()).text


# -- hiding ended sub-agents ---------------------------------------------------------------


def without(*absent: NodeId) -> Store:
    """``team()`` as it would be had the sub-agents named never been spawned."""
    store = Store()
    store.apply(launch(LEAD))
    for node, role in ((A, "scout"), (B, "builder"), (C, "skeptic")):
        if node not in absent:
            store.apply(launch(node, LEAD, role=role))
    return store


def same_frame(one: Frame, other: Frame) -> bool:
    """Whether two frames submitted the same strings, buttons and rectangles."""
    return (
        one.text == other.text
        and one.out.cards == other.out.cards
        and one.out.origins == other.out.origins
        and one.out.fills == other.out.fills
        and one.out.marks == other.out.marks
        and one.menus == other.menus
    )


def lit(frame: Frame) -> list[float]:
    """The top edge of every card drawn with the focused outline."""
    return [m[0].y for m in frame.out.marks if m[4] == 2.0]


def test_with_the_setting_off_every_sub_agent_is_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    for store in (team(A, B), team(A, B, C)):
        frame = Frame(monkeypatch, store.snapshot(), state=opened(), hide_ended=False)

        assert len(frame.out.cards) == 4
        assert {"scout", "builder", "skeptic"} <= set(frame.text)

    assert any("3 subs" in line for line in Frame(monkeypatch, team(A, B, C).snapshot()).text)
    # Unasked is off: the pane hides nothing a caller did not ask it to.
    assert len(Frame(monkeypatch, team(A, B).snapshot(), state=opened()).out.cards) == 4


def test_the_model_tag_is_the_reported_id_once_there_is_one_and_the_asked_one_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Each card's tag reads its own node's report: the lead's and one sub-agent's
    are reported, the other two sub-agents' are not and keep the asked model.

    A working lead's card is one line and carries no tag, so the lead here owes an
    approval: its card is the full one, where the tag is drawn. The sub-agents'
    cards are the one-line kind, where a sub-agent's tag is drawn.
    """
    store = team()
    store.apply(
        ApprovalRequested(
            LEAD,
            PendingApproval(
                id="p1",
                node=LEAD,
                tool_name="Write",
                tool_use_id="tu",
                raw_args={},
                summary="Write x",
                requested_at=6.0,
            ),
        )
    )
    before = Frame(monkeypatch, store.snapshot(), state=opened()).text
    assert before.count("sonnet-5") == 4

    store.apply(ModelReported(LEAD, "claude-sonnet-5-1-20261101"))
    store.apply(ModelReported(A, "claude-haiku-5"))
    after = Frame(monkeypatch, store.snapshot(), state=opened()).text

    assert after.count("sonnet-5-1") == 1, "the lead's, its date stamp dropped"
    assert after.count("haiku-5") == 1, "scout's own report, not its session's"
    assert after.count("sonnet-5") == 2, "builder and skeptic have reported nothing"


@pytest.mark.parametrize("is_open", [True, False], ids=["group open", "group collapsed"])
def test_a_hidden_sub_agent_has_no_row_and_nothing_counts_or_names_it(
    monkeypatch: pytest.MonkeyPatch, is_open: bool
) -> None:
    """
    The whole property in one comparison: the pane submits for a session with two
    hidden sub-agents exactly what it submits for a session that never had them.
    """

    def frame(store: Store) -> Frame:
        state = opened() if is_open else rail.RailState()
        return Frame(monkeypatch, store.snapshot(), state=state, hide_ended=True)

    hidden = frame(team(A, B))

    assert same_frame(hidden, frame(without(A, B)))
    assert "scout" not in hidden.text and "builder" not in hidden.text
    assert not any("ended" in line or "3 sub" in line or "2 " in line for line in hidden.text)
    assert len(hidden.out.cards) == (2 if is_open else 1)
    if not is_open:
        assert f"{DISCLOSURE_GLYPH[False]} 1 sub" in hidden.text


@pytest.mark.parametrize("is_open", [True, False], ids=["group open", "group collapsed"])
def test_a_session_whose_every_sub_agent_is_hidden_draws_as_one_that_has_none(
    monkeypatch: pytest.MonkeyPatch, is_open: bool
) -> None:
    state = opened() if is_open else rail.RailState()

    hidden = Frame(monkeypatch, team(A, B, C).snapshot(), state=state, hide_ended=True)
    alone = Frame(monkeypatch, without(A, B, C).snapshot(), state=state, hide_ended=True)

    assert same_frame(hidden, alone)
    assert len(hidden.out.cards) == 1
    assert not any("sub" in line or DISCLOSURE_GLYPH[True] in line for line in hidden.text)
    # Not closed by the draw: the operator's choice stands for when one comes back.
    assert state.expanded == ({"live"} if is_open else set())


def test_no_click_brings_a_hidden_sub_agent_back(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = team(A, B).snapshot()
    state = opened()

    for button in range(4):
        Frame(monkeypatch, snap, state=state, hide_ended=True, clicked=button)
        again = Frame(monkeypatch, snap, state=state, hide_ended=True)
        assert "scout" not in again.text and "builder" not in again.text
        assert len(again.out.cards) <= 2


def test_hiding_leaves_the_snapshot_and_the_cursor_as_they_were(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team(A, B)
    snap = store.snapshot()
    nodes, order = dict(snap.nodes), snap.order

    frame = Frame(monkeypatch, snap, state=opened(), cursor=C, hide_ended=True)

    assert store.snapshot() is snap
    assert dict(snap.nodes) == nodes and snap.order == order
    assert frame.focus.target is frame.target
    assert frame.focus.node(snap) == C


def test_an_ended_sub_agent_the_operator_owes_is_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    store = team(A, B)
    store.apply(
        ApprovalRequested(
            A,
            PendingApproval(
                id="p1",
                node=A,
                tool_name="Write",
                tool_use_id="tu",
                raw_args={},
                summary="Write x",
                requested_at=6.0,
            ),
        )
    )
    snap = store.snapshot()
    assert snap.nodes[A].state is AgentState.DONE and [o.node for o in snap.needs_you] == [A]

    frame = Frame(monkeypatch, snap, state=opened(), hide_ended=True)

    assert "scout" in frame.text and "builder" not in frame.text
    assert len(frame.out.cards) == 3
    collapsed = Frame(monkeypatch, snap, hide_ended=True)
    assert f"{DISCLOSURE_GLYPH[False]} 2 subs · 1 waiting" in collapsed.text


def test_an_ended_sub_agent_holding_a_claim_is_drawn_until_it_lets_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    store.apply(TaskDeclared(Task(id="t1", title="one"), node_id=LEAD))
    store.apply(TaskClaimRequested(B, request_id="k1", task_id="t1"))
    store.apply(AgentFinished(A, AgentState.DONE, ended_at=5.0))
    store.apply(AgentFinished(B, AgentState.DONE, ended_at=5.0))
    assert store.snapshot().tasks["t1"].claimed_by == B

    holding = Frame(monkeypatch, store.snapshot(), state=opened(), hide_ended=True)
    assert "builder" in holding.text and "scout" not in holding.text
    assert len(holding.out.cards) == 3

    store.apply(TaskReleased(B, "t1"))
    released = Frame(monkeypatch, store.snapshot(), state=opened(), hide_ended=True)
    assert "builder" not in released.text
    assert len(released.out.cards) == 2


def _keep_b(store: Store, why: str) -> None:
    """Give ended ``B`` the one thing ``why`` names that keeps its card."""
    from pptmstr.intents import DecisionRaised

    if why == "holds task t1":
        store.apply(TaskDeclared(Task(id="t1", title="one"), node_id=LEAD))
        store.apply(TaskClaimRequested(B, request_id="k1", task_id="t1"))
    elif why == "approval waiting":
        # Filed after the end: one parked before it goes with the run.
        store.apply(AgentFinished(B, AgentState.DONE, ended_at=5.0))
        parked = PendingApproval(
            id="p1",
            node=B,
            tool_name="Write",
            tool_use_id="tu",
            raw_args={},
            summary="Write x",
            requested_at=6.0,
        )
        store.apply(ApprovalRequested(B, parked))
        return
    elif why == "decision open":
        store.apply(DecisionRaised(B, decision(B).decision))
    elif why == "ended FAILED, not acknowledged":
        store.apply(AgentFinished(B, AgentState.FAILED, ended_at=5.0, error="boom"))
        return
    store.apply(AgentFinished(B, AgentState.DONE, ended_at=5.0))


@pytest.mark.parametrize(
    "why",
    ["holds task t1", "approval waiting", "decision open", "ended FAILED, not acknowledged"],
)
def test_a_kept_sub_agents_card_says_what_keeps_it_on_a_line_of_its_own(
    monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    store = team(A)
    _keep_b(store, why)
    snap = store.snapshot()

    hiding = Frame(monkeypatch, snap, state=opened(), hide_ended=True)
    showing = Frame(monkeypatch, snap, state=opened(), hide_ended=False)

    assert "builder" in hiding.text and "scout" not in hiding.text
    assert [t for t in hiding.text if t.startswith("kept:")] == [f"kept: {why}"]
    # B's card follows the lead's, and the scout's too when nothing is hidden;
    # the line is a row of its own.
    assert len(hiding.out.cards) == 3 and len(showing.out.cards) == 4
    assert hiding.out.cards[1][1] == showing.out.cards[2][1] + 18.0
    assert not any(t.startswith("kept:") for t in showing.text)


def test_a_card_nothing_keeps_draws_no_kept_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """A live sub-agent and the lead are drawn on their own account, and say nothing."""
    store = team(B)
    _keep_b(store, "holds task t1")
    frame = Frame(monkeypatch, store.snapshot(), state=opened(), hide_ended=True)

    assert {"scout", "builder", "skeptic"} <= set(frame.text)
    assert [t for t in frame.text if t.startswith("kept:")] == ["kept: holds task t1"]


def test_a_sub_agent_that_is_woken_is_drawn_again(monkeypatch: pytest.MonkeyPatch) -> None:
    store = team(A, B, C)
    state = opened()
    assert len(Frame(monkeypatch, store.snapshot(), state=state, hide_ended=True).out.cards) == 1

    store.apply(AgentResumed(A, at=9.0))
    frame = Frame(monkeypatch, store.snapshot(), state=state, hide_ended=True)

    # The group was open when its last member was hidden, and is open again.
    assert "scout" in frame.text
    assert "builder" not in frame.text and "skeptic" not in frame.text
    assert len(frame.out.cards) == 2
    assert f"{DISCLOSURE_GLYPH[True]}" in frame.text


def test_a_group_with_nothing_to_hide_draws_as_it_does_unasked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = team().snapshot()

    asked = Frame(monkeypatch, snap, state=opened(), hide_ended=True, now_wall=WALL)
    unasked = Frame(monkeypatch, snap, state=opened())

    assert same_frame(asked, unasked)


# -- the cursor on a sub-agent that has no card ---------------------------------------------


@pytest.mark.parametrize("is_open", [True, False], ids=["group open", "group collapsed"])
def test_the_cursor_does_not_keep_a_hidden_sub_agent_drawn_and_lights_its_lead(
    monkeypatch: pytest.MonkeyPatch, is_open: bool
) -> None:
    snap = team(A, B).snapshot()
    state = opened() if is_open else rail.RailState()

    frame = Frame(monkeypatch, snap, state=state, cursor=A, hide_ended=True)

    assert "scout" not in frame.text
    assert len(frame.out.cards) == (2 if is_open else 1)
    # One outline, and it is on the lead's card: the first one drawn.
    assert lit(frame) == [frame.out.origins[0][1]]
    assert frame.out.scrolls == 1
    # The pane moved nothing. The cursor is where the operator left it.
    assert frame.focus.target is frame.target
    assert frame.focus.node(snap) == A


def test_the_cursor_on_a_drawn_sub_agent_lights_that_card_and_not_its_lead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = team(A, B).snapshot()

    hiding = Frame(monkeypatch, snap, state=opened(), cursor=C, hide_ended=True)
    assert lit(hiding) == [hiding.out.origins[1][1]]

    # With the setting off the ended one has a card, and that card is the cursor's.
    showing = Frame(monkeypatch, snap, state=opened(), cursor=A)
    assert lit(showing) == [showing.out.origins[1][1]]


def test_a_hidden_sub_agent_under_the_cursor_lights_no_other_sessions_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team(A, B)
    store.apply(launch(("second", None)))
    store.apply(launch(("second", "agent-z"), ("second", None), role="scout"))
    state = rail.RailState(expanded={"live", "second"})

    frame = Frame(monkeypatch, store.snapshot(), state=state, cursor=A, hide_ended=True)

    assert lit(frame) == [frame.out.origins[0][1]]


def test_which_card_the_cursor_lights_in_an_open_group() -> None:
    drawn = {C}

    assert rail._lit(None, LEAD, drawn) is None
    assert rail._lit(LEAD, LEAD, drawn) == LEAD
    assert rail._lit(C, LEAD, drawn) == C
    assert rail._lit(A, LEAD, drawn) == LEAD
    assert rail._lit(OLD, LEAD, drawn) == OLD
    assert rail._lit(("old", "agent-a"), LEAD, drawn) == ("old", "agent-a")


# -- a lead's channel lines ---------------------------------------------------------------

P1: NodeId = ("lead-p", None)
P2: NodeId = ("lead-q", None)


def _leads() -> Store:
    """Three running leads with distinct titles: ``LEAD``, ``P1`` and ``P2``."""
    from pptmstr.intents import StateChanged

    store = Store()
    store.apply(launch(LEAD))
    for node, task in ((P1, "brand pages"), (P2, "ops runbook")):
        store.apply(AgentSpawned(node_id=node, parent=None, task=task, model="m", started_at=1.0))
    for node in (LEAD, P1, P2):
        store.apply(StateChanged(node, AgentState.THINKING))
    return store


def _link(store: Store, channel_id: str, name: str, peer: NodeId) -> None:
    from pptmstr.intents import ChannelLinked

    pair = frozenset({LEAD[0], peer[0]})
    store.apply(ChannelLinked(channel_id, name, pair, "", 2.0))
    assert store.snapshot().channels[channel_id].live


def _peer_message(snap: Snapshot, to: NodeId, sender: NodeId, link: str, n: int) -> Snapshot:
    """``snap`` with ``n`` peer messages sent over the link ``link`` waiting for ``to``."""
    import dataclasses

    from pptmstr.model import Concern

    concerns = dict(snap.concerns)
    for i in range(n):
        cid = f"c-{len(concerns):012x}"
        concerns[cid] = Concern(
            id=cid,
            sender=sender,
            recipient=to,
            subject=f"note {i}",
            body="",
            posted_at=3.0 + i,
            channel=snap.channels[link].name,
            link=link,
        )
    return dataclasses.replace(snap, concerns=concerns)


def test_a_lead_in_no_link_has_no_channel_line() -> None:
    snap = _leads().snapshot()
    assert rail.channel_lines(snap, snap.nodes[LEAD]) == ()


def test_a_lead_draws_one_line_per_live_link_by_name_and_its_peer_by_title() -> None:
    store = _leads()
    _link(store, "k2", "zeta", P2)
    _link(store, "k1", "brand", P1)
    snap = store.snapshot()

    assert rail.channel_lines(snap, snap.nodes[LEAD]) == (
        "#brand ↔ brand pages · idle",
        "#zeta ↔ ops runbook · idle",
    )
    # And each peer the one link it is in, naming this lead.
    assert rail.channel_lines(snap, snap.nodes[P1]) == (
        "#brand ↔ reconcile disagreeing TLE sets · idle",
    )


def test_a_link_where_nothing_records_says_so_before_its_peer() -> None:
    """
    Where the window writes no channel log, every line says the link lasts this
    run only, straight after its name and before the peer, the counts and whose
    move, which an ellipsis takes first; the link the line points at is
    unchanged.
    """
    from pptmstr.ui import session_menu

    store = _leads()
    _link(store, "k1", "brand", P1)
    snap = store.snapshot()

    assert rail.channel_lines(snap, snap.nodes[LEAD], unrecorded=True) == (
        f"#brand · {session_menu.LINK_UNRECORDED.words} ↔ brand pages · idle",
    )
    assert [c.id for c, _ in rail.channel_rows(snap, snap.nodes[LEAD], unrecorded=True)] == ["k1"]
    assert rail.channel_lines(snap, snap.nodes[LEAD]) == ("#brand ↔ brand pages · idle",)


# How many characters of a link line the screenshot of link-3b showed on a card at
# the default window (1500 wide, the rail's split 0.21) before its ellipsis:
# "#ingest-alerts ↔ brand pages · not recorded: th…". The UI face is monospaced
# (Inconsolata), so a character count stands in for its pixel width here.
_SHOT_LINE_CHARS = 48


@pytest.mark.parametrize("title_chars", [12, 80, 2000])
def test_the_not_recorded_mark_survives_any_peer_title_at_the_default_width(
    title_chars: int,
) -> None:
    """
    The rail clips each link line at its right end (``_draw_links``), and the
    peer is named by its card title, a session's first prompt. A mark after
    the peer was cut by a long title; ahead of it, the clip takes the peer,
    the counts and whose move first.
    """
    from pptmstr.intents import StateChanged
    from pptmstr.ui import session_menu
    from pptmstr.ui.widgets import ellipsis_by

    store = _leads()
    long_peer: NodeId = ("lead-long", None)
    title = ("Rewrite the operator runbook for ingest alerts " * 50)[:title_chars]
    store.apply(AgentSpawned(node_id=long_peer, parent=None, task=title, model="m", started_at=1.0))
    store.apply(StateChanged(long_peer, AgentState.THINKING))
    _link(store, "k1", "ingest-alerts", long_peer)
    snap = store.snapshot()

    (line,) = rail.channel_lines(snap, snap.nodes[LEAD], unrecorded=True)
    shown = ellipsis_by(line, float(_SHOT_LINE_CHARS), lambda text: float(len(text)))
    assert shown.startswith(f"#ingest-alerts · {session_menu.LINK_UNRECORDED.words}")


def test_a_closed_link_draws_no_line() -> None:
    from pptmstr.intents import ChannelClosed

    store = _leads()
    _link(store, "k1", "brand", P1)
    _link(store, "k2", "ops", P2)
    store.apply(ChannelClosed("k1", 4.0))
    snap = store.snapshot()

    assert rail.channel_lines(snap, snap.nodes[LEAD]) == ("#ops ↔ ops runbook · idle",)
    assert rail.channel_lines(snap, snap.nodes[P1]) == ()


def test_a_link_line_counts_the_peer_messages_waiting_on_it() -> None:
    store = _leads()
    _link(store, "k1", "brand", P1)
    _link(store, "k2", "ops", P2)
    snap = _peer_message(store.snapshot(), LEAD, P1, "k1", 2)

    assert rail.channel_lines(snap, snap.nodes[LEAD]) == (
        "#brand ↔ brand pages · 2 unread · waiting on this lead",
        "#ops ↔ ops runbook · idle",
    )
    # Waiting for LEAD, and not for the peer that sent them: P1's card names
    # LEAD as the one whose move it is.
    assert rail.channel_lines(snap, snap.nodes[P1]) == (
        "#brand ↔ reconcile disagreeing TLE sets · waiting on reconcile disagreeing TLE sets",
    )


def test_mail_waiting_on_a_closed_link_is_not_counted_on_the_live_one_of_its_name() -> None:
    import dataclasses

    from pptmstr.channels.records import EVERY_CHANNEL
    from pptmstr.intents import ChannelClosed

    store = _leads()
    _link(store, "k1", "brand", P1)
    snap = _peer_message(store.snapshot(), LEAD, P1, "k1", 2)
    store.apply(ChannelClosed("k1", 4.0))
    _link(store, "k3", "brand", P1)
    live = store.snapshot()
    snap = _peer_message(dataclasses.replace(live, concerns=snap.concerns), LEAD, P1, "k3", 1)

    # Both links are named "brand"; the two from k1 still wait, and only the
    # one sent over k3 is the live line's.
    assert len(snap.peer_inbox_of(LEAD, EVERY_CHANNEL)) == 3
    assert rail.channel_lines(snap, snap.nodes[LEAD]) == (
        "#brand ↔ brand pages · 1 unread · waiting on this lead",
    )


def test_a_sub_agent_draws_no_channel_line() -> None:
    store = _leads()
    store.apply(launch(A, LEAD, role="scout"))
    _link(store, "k1", "brand", P1)
    snap = store.snapshot()
    assert rail.channel_lines(snap, snap.nodes[A]) == ()


@pytest.mark.parametrize("links", [0, 1, 2])
def test_a_cards_height_grows_one_line_per_live_link_and_draws_it(
    monkeypatch: pytest.MonkeyPatch, links: int
) -> None:
    store = _leads()
    peers = [("k1", "brand", P1), ("k2", "ops", P2)][:links]
    for channel_id, name, peer in peers:
        _link(store, channel_id, name, peer)
    snap = store.snapshot()
    bare = Frame(monkeypatch, _leads().snapshot())

    frame = Frame(monkeypatch, snap)

    lead_h = frame.out.cards[0][1]
    assert lead_h == bare.out.cards[0][1] + 18.0 * links
    drawn = [t for t in frame.text if t.startswith("#")]
    # The lead's lines on its card, then each peer's one line on its own.
    assert drawn == [f"#{name} ↔ {snap.nodes[peer].task} · idle" for _, name, peer in peers] + [
        f"#{name} ↔ reconcile disagreeing TLE sets · idle" for _, name, _ in peers
    ]


# -- whose move it is on each link ---------------------------------------------------


def test_a_link_line_says_whose_move_it_is_on_each_link_of_a_hub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The case study's hub: two links, and the card says which peer owes what.
    P1 has mail from LEAD to read; on #ops a decision P2 raised is the
    operator's. Each card reads it from its own side, and the drawn line is
    the same string.
    """
    from pptmstr.intents import DecisionRaised
    from pptmstr.model import Decision, Standing

    store = _leads()
    _link(store, "k1", "brand", P1)
    _link(store, "k2", "ops", P2)
    decision = Decision(
        id="d-1",
        asker=P2,
        question="ship?",
        blocks=(),
        if_unanswered="",
        evidence="",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=2.5,
    )
    store.apply(DecisionRaised(P2, decision, request_id="rq", at=2.5, channel="ops"))
    snap = _peer_message(store.snapshot(), P1, LEAD, "k1", 1)

    lines = rail.channel_lines(snap, snap.nodes[LEAD])
    assert lines == (
        "#brand ↔ brand pages · waiting on brand pages",
        "#ops ↔ ops runbook · waiting on you",
    )
    assert rail.channel_lines(snap, snap.nodes[P1]) == (
        "#brand ↔ reconcile disagreeing TLE sets · 1 unread · waiting on this lead",
    )
    assert rail.channel_lines(snap, snap.nodes[P2]) == (
        "#ops ↔ reconcile disagreeing TLE sets · waiting on you",
    )
    drawn = [t for t in Frame(monkeypatch, snap).text if t.startswith("#")]
    assert drawn[:2] == list(lines)


def test_a_link_line_says_when_the_lead_to_act_is_not_running() -> None:
    from pptmstr.intents import AgentFinished

    store = _leads()
    _link(store, "k1", "brand", P1)
    store.apply(AgentFinished(P1, AgentState.FAILED, 4.0))
    snap = _peer_message(store.snapshot(), P1, LEAD, "k1", 1)

    assert rail.channel_lines(snap, snap.nodes[LEAD]) == (
        "#brand ↔ brand pages · waiting on brand pages, not running",
    )


def test_quiet_mail_is_counted_unread_and_asks_nobody_to_move() -> None:
    import dataclasses

    store = _leads()
    _link(store, "k1", "brand", P1)
    snap = _peer_message(store.snapshot(), LEAD, P1, "k1", 1)
    quiet = {cid: dataclasses.replace(c, quiet=True) for cid, c in snap.concerns.items()}
    snap = dataclasses.replace(snap, concerns=quiet)

    assert rail.channel_lines(snap, snap.nodes[LEAD]) == ("#brand ↔ brand pages · 1 unread · idle",)


# -- a channel line opens its link's thread ---------------------------------------


def _hub() -> Snapshot:
    store = _leads()
    _link(store, "k1", "brand", P1)
    _link(store, "k2", "ops", P2)
    return store.snapshot()


def _line_y(frame: Frame, row: int, links: int) -> float:
    """The middle of channel line ``row`` of the first card, of ``links`` lines."""
    (_, y), (_, h) = frame.out.origins[0], frame.out.cards[0]
    return y + h - 6.0 - 18.0 * links + 18.0 * row + 9.0


@pytest.mark.parametrize(("row", "link"), [(0, "k1"), (1, "k2")])
def test_a_click_on_a_channel_line_points_the_cursor_at_that_link(
    monkeypatch: pytest.MonkeyPatch, row: int, link: str
) -> None:
    from pptmstr.ui.focus import OnLink

    snap = _hub()
    at = _line_y(Frame(monkeypatch, snap), row, 2)

    frame = Frame(monkeypatch, snap, clicked=0, mouse=(40.0, at))

    assert frame.focus.target == OnLink(link, LEAD, snap.channels[link].name)
    assert frame.focus.link(snap) is snap.channels[link]
    # The card it was read from stays the one the panes follow.
    assert frame.focus.node(snap) == LEAD
    assert frame.fake.set_mouse_cursor.call_count == 1


def test_a_click_on_the_card_above_its_channel_lines_still_selects_the_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui.focus import OnNode

    snap = _hub()
    at = _line_y(Frame(monkeypatch, snap), 0, 2) - 18.0

    frame = Frame(monkeypatch, snap, clicked=0, mouse=(40.0, at))

    assert frame.focus.target == OnNode(LEAD, pinned=True)
    assert frame.fake.set_mouse_cursor.call_count == 0


def test_only_a_click_on_a_channel_line_tells_the_shell_a_thread_was_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    ``link_opened`` is how the shell brings DETAIL in front; a click on the card
    itself selects the card and brings nothing forward.
    """
    snap = _hub()
    line = _line_y(Frame(monkeypatch, snap), 1, 2)
    opened: list[None] = []

    Frame(monkeypatch, snap, clicked=0, mouse=(40.0, line), link_opened=lambda: opened.append(None))
    assert len(opened) == 1

    Frame(
        monkeypatch,
        snap,
        clicked=0,
        mouse=(40.0, line - 36.0),
        link_opened=lambda: opened.append(None),
    )
    Frame(monkeypatch, snap, mouse=(40.0, line), link_opened=lambda: opened.append(None))
    assert len(opened) == 1


def test_a_card_with_no_link_has_no_line_to_click(monkeypatch: pytest.MonkeyPatch) -> None:
    from pptmstr.ui.focus import OnNode

    snap = _leads().snapshot()
    first = Frame(monkeypatch, snap)
    (_, y), (_, h) = first.out.origins[0], first.out.cards[0]

    frame = Frame(monkeypatch, snap, clicked=0, mouse=(40.0, y + h - 9.0))

    assert frame.focus.target == OnNode(LEAD, pinned=True)


def test_the_link_lines_drawn_are_the_links_clicked(monkeypatch: pytest.MonkeyPatch) -> None:
    """``channel_lines`` is ``channel_rows``' text, in its order."""
    snap = _hub()
    rows = rail.channel_rows(snap, snap.nodes[LEAD])
    assert [link.id for link, _ in rows] == ["k1", "k2"]
    assert tuple(line for _, line in rows) == rail.channel_lines(snap, snap.nodes[LEAD])


# -- a badge selects what it announces ------------------------------------------------

BADGE_B: NodeId = ("s1", "agent-b")


def _owing() -> Snapshot:
    """
    One session, collapsed: the lead asks a question at 1, two sub-agents park a
    call at 2 and 3. The oldest of any kind is the question; the oldest call is
    agent-a's.
    """
    from pptmstr.intents import StateChanged

    store = Store()
    store.apply(launch(ROOT), now=0.0)
    store.apply(launch(CHILD, ROOT), now=0.0)
    store.apply(launch(BADGE_B, ROOT), now=0.0)
    store.apply(StateChanged(ROOT, AgentState.AWAITING_INPUT), now=1.0)
    for node, pid, at in ((CHILD, "pa", 2.0), (BADGE_B, "pb", 3.0)):
        parked = PendingApproval(
            id=pid,
            node=node,
            tool_name="Write",
            tool_use_id=f"tu-{pid}",
            raw_args={},
            summary=f"Write {pid}",
            requested_at=at,
        )
        store.apply(ApprovalRequested(node, parked), now=at)
    return store.snapshot()


def _badge_middle(frame: Frame, kind: ObligationKind) -> tuple[float, float]:
    """The middle of the first card's badge for ``kind``, read off its fill."""
    colour = rail.P.obligation(kind).u32
    lo, hi = next((f[0], f[1]) for f in frame.out.fills if f[2] == colour and len(f) == 4)
    return (lo.x + hi.x) / 2, (lo.y + hi.y) / 2


@pytest.mark.parametrize(
    ("kind", "key"),
    [(ObligationKind.APPROVAL, "approval:pa"), (ObligationKind.QUESTION, "question:s1:")],
    ids=["approval", "question"],
)
def test_a_badge_click_selects_the_oldest_obligation_of_its_own_kind(
    monkeypatch: pytest.MonkeyPatch, kind: ObligationKind, key: str
) -> None:
    """
    The approval badge's case is the defect: the card body takes the question, the
    session's oldest of any kind, and the badge must take the oldest call instead.
    """
    snap = _owing()
    at = _badge_middle(Frame(monkeypatch, snap), kind)
    opened: list[None] = []

    frame = Frame(
        monkeypatch, snap, clicked=0, mouse=at, obligation_opened=lambda: opened.append(None)
    )

    current = frame.focus.obligation(snap)
    assert current is not None
    assert current.kind is kind
    expected = min((o for o in snap.needs_you if o.kind is kind), key=lambda o: o.since)
    assert current is expected
    assert current.key.startswith(key)
    assert opened == [None]
    assert frame.fake.set_mouse_cursor.call_count == 1


TEAM: NodeId = ("s2", None)
TEAM_WORKER: NodeId = ("s2", "builder")


def _fake_fleets_shape() -> Snapshot:
    """
    The two cards the link screenshots click, in the fake fleet's shape: ``s1``'s
    lead asks a question and a sub-agent parks a call; on ``s2`` a sub-agent
    parks a call and files a decision. Both collapsed, so each card's badges
    stand for its whole session.
    """
    from pptmstr.intents import DecisionRaised, StateChanged

    store = Store()
    for node, parent in ((ROOT, None), (CHILD, ROOT), (TEAM, None), (TEAM_WORKER, TEAM)):
        store.apply(launch(node, parent), now=0.0)
    store.apply(StateChanged(ROOT, AgentState.AWAITING_INPUT), now=1.0)
    for node, pid, at in ((CHILD, "pa", 2.0), (TEAM_WORKER, "pt", 3.0)):
        parked = PendingApproval(
            id=pid,
            node=node,
            tool_name="Write",
            tool_use_id=f"tu-{pid}",
            raw_args={},
            summary=f"Write {pid}",
            requested_at=at,
        )
        store.apply(ApprovalRequested(node, parked), now=at)
    filed = dataclasses.replace(decision(TEAM_WORKER, "d-t").decision, raised_at=4.0)
    store.apply(DecisionRaised(TEAM_WORKER, filed, at=4.0), now=4.0)
    return store.snapshot()


def test_a_decision_badge_takes_the_cursor_off_another_sessions_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The link screenshots' second click: the question badge has put the cursor on
    ``s1``'s question, and the decision badge on ``s2``'s card must move it to
    ``s2``'s decision, filed by a sub-agent the collapsed card stands for.
    """
    snap = _fake_fleets_shape()
    # Read off what ``_draw_badges`` returns, as the screenshot script reads it:
    # an approval and a decision are filled alike, so a fill does not tell them apart.
    spans: list[rail._BadgeSpan] = []
    real = rail._draw_badges

    def recording(*args: Any) -> tuple[rail._BadgeSpan, ...]:
        drawn = real(*args)
        spans.extend(drawn)
        return drawn

    monkeypatch.setattr(rail, "_draw_badges", recording)
    tops = [y for _, y in Frame(monkeypatch, snap).out.origins]
    monkeypatch.setattr(rail, "_draw_badges", real)
    _, x0, y0, x1, y1 = next(s for s in spans if s[0] is ObligationKind.DECISION)
    at = ((x0 + x1) / 2, (y0 + y1) / 2)
    # The card whose box holds the badge: the last whose top is above it.
    team_card = max(i for i, y in enumerate(tops) if y <= at[1])
    focus = FocusState()
    question = next(o for o in snap.needs_you if o.kind is ObligationKind.QUESTION)
    focus.to_obligation(question)
    _stub_imgui(monkeypatch, hovered=None, clicked=team_card, mouse=at)
    monkeypatch.setattr(rail, "new_task_line", lambda *_a: None)
    rail.draw(snap, focus, rail.RailState(), MONOTONIC, MagicMock())

    current = focus.obligation(snap)
    assert current is not None
    assert current.kind is ObligationKind.DECISION
    assert current.node == TEAM_WORKER


def test_a_click_on_the_card_beside_its_badges_still_selects_the_oldest_of_any_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _owing()
    x, y = _badge_middle(Frame(monkeypatch, snap), ObligationKind.APPROVAL)
    opened: list[None] = []

    frame = Frame(
        monkeypatch,
        snap,
        clicked=0,
        mouse=(40.0, y),
        obligation_opened=lambda: opened.append(None),
    )

    current = frame.focus.obligation(snap)
    assert current is not None and current.kind is ObligationKind.QUESTION
    assert opened == []


def test_the_gap_between_two_badges_answers_for_neither(monkeypatch: pytest.MonkeyPatch) -> None:
    """It is the card's: a pad on either badge would make it answer for both."""
    first = Frame(monkeypatch, _owing())
    colour = rail.P.obligation(ObligationKind.APPROVAL).u32
    _, hi = next((f[0], f[1]) for f in first.out.fills if f[2] == colour and len(f) == 4)
    gap = (hi.x + rail._BADGE_GAP / 2, (hi.y - 4.0))

    frame = Frame(monkeypatch, _owing(), clicked=0, mouse=gap)

    current = frame.focus.obligation(_owing())
    assert current is not None and current.kind is ObligationKind.QUESTION


def test_badge_at_is_each_badges_own_box() -> None:
    spans = (
        (ObligationKind.APPROVAL, 10.0, 0.0, 30.0, 14.0),
        (ObligationKind.DECISION, 33.0, 0.0, 50.0, 14.0),
    )
    assert rail._badge_at(spans, 10.0, 7.0) is ObligationKind.APPROVAL
    assert rail._badge_at(spans, 30.0, 14.0) is ObligationKind.APPROVAL
    assert rail._badge_at(spans, 31.5, 7.0) is None
    assert rail._badge_at(spans, 33.0, 7.0) is ObligationKind.DECISION
    assert rail._badge_at(spans, 40.0, 15.0) is None
    assert rail._badge_at((), 40.0, 7.0) is None


def test_a_link_line_marks_a_contract_to_read_and_a_change_after_confirmation_apart() -> None:
    """
    The card's line says which contract on the link has a version this lead
    has not read: "new" for routine churn, and the change-after-confirmation
    words in its place when an earlier version was confirmed. The publisher's
    own card says nothing of its own version.
    """
    from tests.test_pending import _OTHER, confirmed, fold, published, read_by, with_contracts

    store = _leads()
    _link(store, "k1", "brand", P1)
    _link(store, "k2", "ops", P2)
    me, one, two = LEAD[0], P1[0], P2[0]
    snap = with_contracts(
        store.snapshot(),
        ("k1", fold(published(1, by=one), read_by(1, me), published(2, by=one, files=(_OTHER,)))),
        (
            "k2",
            fold(
                published(1, by=two),
                confirmed(1, by=two),
                read_by(1, me),
                published(2, by=two, files=(_OTHER,)),
            ),
        ),
    )

    assert rail.channel_lines(snap, snap.nodes[LEAD]) == (
        "#brand ↔ brand pages · api@v2 new · idle",
        "#ops ↔ ops runbook · api@v2 CHANGED AFTER CONFIRMATION · idle",
    )
    assert rail.channel_lines(snap, snap.nodes[P2]) == (
        "#ops ↔ reconcile disagreeing TLE sets · idle",
    )


def test_a_link_line_marks_a_reforward_confirmed_at_its_origin_and_a_forward_behind() -> None:
    from tests.test_pending import _OTHER, fold, origin, published, read_by, with_contracts

    store = _leads()
    _link(store, "k1", "brand", P1)
    _link(store, "k2", "ops", P2)
    me, one, two = LEAD[0], P1[0], P2[0]
    came = origin("k2", 1, channel="ops", by=two)
    snap = with_contracts(
        store.snapshot(),
        (
            "k1",
            fold(
                published(1, by=me, origin=came),
                read_by(1, one),
                published(2, by=me, origin=came, status="confirmed"),
            ),
        ),
        ("k2", fold(published(1, by=two), published(2, by=two, files=(_OTHER,)))),
    )

    (theirs,) = rail.channel_lines(snap, snap.nodes[P1])
    assert "api@v2 confirmed at origin, same bytes as v1" in theirs
    mine = rail.channel_lines(snap, snap.nodes[LEAD])
    assert mine[0] == "#brand ↔ brand pages · api forwarded v1 of #ops, which is at v2 · idle"
    assert mine[1].startswith("#ops ↔ ops runbook · api@v2 new")
