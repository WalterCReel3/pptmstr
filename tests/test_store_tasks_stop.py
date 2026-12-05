"""
The lead's stop of a task's holder, as the store takes it
(``intents.TaskReleased.stop_note``, ``store.tasks._may_stop_claim``,
``model.Task.stopped``, ``TaskRefusal.STOPPED_BY_LEAD``).

Held here: who may give back a stopped holder's claim, that it is the lead's
alone and does not widen the release a holder or the lead had before, and that
a stopped holder's call that was already in flight is refused in both orders of
the race with the release -- the property that a stopped agent's claimed task is
never left unreleasable and never silently completed.
"""

from __future__ import annotations

import pytest

from pptmstr.effects import TaskWriteSettled
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    TaskClaimRequested,
    TaskCompleted,
    TaskDeclared,
    TaskReleased,
)
from pptmstr.model import AgentState, NodeId, Task, TaskRefusal, TaskState
from pptmstr.store import Store

LEAD: NodeId = ("s1", None)
DEV: NodeId = ("s1", "agent-dev")
QA: NodeId = ("s1", "agent-qa")
OTHER_LEAD: NodeId = ("s2", None)

NOTE = "design found wrong -- builder: files its calls were allowed to write: a.py"


def _board(*held: tuple[str, NodeId]) -> Store:
    """A lead and two sub-agents, each task in ``held`` declared by the lead and claimed."""
    store = Store()
    store.apply(AgentSpawned(node_id=LEAD, parent=None, task="lead", model="m", started_at=0.0))
    for node, role in ((DEV, "builder"), (QA, "reviewer")):
        store.apply(
            AgentSpawned(
                node_id=node, parent=LEAD, task=role, model="m", started_at=1.0, agent_type=role
            )
        )
    for task_id, holder in held:
        store.apply(TaskDeclared(Task(id=task_id, title=task_id), node_id=LEAD))
        store.apply(TaskClaimRequested(holder, request_id=f"c-{task_id}", task_id=task_id))
        assert store.snapshot().tasks[task_id].claimed_by == holder
    return store


def _settled(store: Store, intent: object) -> TaskRefusal | None:
    """The refusal the store answers ``intent`` with, or None when it took it."""
    (effect,) = store.apply(intent)  # type: ignore[arg-type]
    assert isinstance(effect, TaskWriteSettled)
    return effect.refusal


def _stop_release(
    store: Store, task_id: str, by: NodeId = LEAD, note: str | None = NOTE
) -> TaskRefusal | None:
    return _settled(store, TaskReleased(by, task_id, request_id="r", at=5.0, stop_note=note))


def test_the_lead_gives_back_a_claim_whose_holder_it_stopped_and_the_task_says_so() -> None:
    store = _board(("t1", DEV))

    assert _stop_release(store, "t1") is None

    task = store.snapshot().tasks["t1"]
    assert task.state is TaskState.PENDING and task.claimed_by is None
    assert [(mark.holder, mark.note) for mark in task.stopped] == [(DEV, NOTE)]
    # The lead is who a bare claim would hand it straight back to; the stopped
    # holder declined nothing and is stopped by the gate, not by the board.
    assert task.released_by == (LEAD,)


def test_a_holder_that_is_live_and_not_stopped_is_not_the_leads_to_release() -> None:
    """
    The rule this adds is the flag and nothing wider: a plain release from the
    lead of a holder of this run is refused as it was.
    """
    store = _board(("t1", DEV))

    assert (
        _settled(store, TaskReleased(LEAD, "t1", request_id="r", at=5.0)) is TaskRefusal.NOT_YOURS
    )
    assert store.snapshot().tasks["t1"].claimed_by == DEV
    assert store.snapshot().tasks["t1"].stopped == ()


@pytest.mark.parametrize(
    ("by", "holder"),
    [
        pytest.param(QA, DEV, id="another sub-agent cannot stop a peer's claim"),
        pytest.param(DEV, DEV, id="a holder's own flagged release is only a release"),
        pytest.param(OTHER_LEAD, DEV, id="another session's root has no such claim to give back"),
    ],
)
def test_only_the_root_of_the_tasks_own_session_gives_back_a_stopped_claim(
    by: NodeId, holder: NodeId
) -> None:
    store = _board(("t1", holder))
    store.apply(AgentSpawned(node_id=OTHER_LEAD, parent=None, task="x", model="m", started_at=0.0))

    refusal = _stop_release(store, "t1", by=by)

    task = store.snapshot().tasks["t1"]
    if by == holder:
        # Its own release stands, and is not a stop: nothing marks it.
        assert refusal is None and task.stopped == ()
    else:
        assert refusal is TaskRefusal.NOT_YOURS
        assert task.claimed_by == holder and task.stopped == ()


def test_the_lead_cannot_use_a_stop_to_give_up_its_own_claim_or_one_it_never_stopped() -> None:
    """
    The root's claim is its own to release without a stop, and a stop of it is
    no stop: a sub-agent's claim is the only one the flag gives back.
    """
    store = _board(("t1", LEAD))
    assert store.snapshot().tasks["t1"].claimed_by == LEAD

    assert _stop_release(store, "t1") is None
    # The lead releasing itself, as it always could, leaves no stop on the task.
    assert store.snapshot().tasks["t1"].stopped == ()


def test_a_completion_that_lands_before_the_stop_wins_and_the_stop_gives_back_nothing() -> None:
    """
    One order of the race. The holder's ``complete_task`` was already past the
    gate: it is applied first, the task is complete with the holder's result, and
    the stop's release finds nothing held to give back.
    """
    store = _board(("t1", DEV))

    assert (
        _settled(store, TaskCompleted(DEV, "t1", at=4.0, request_id="c", result="did it")) is None
    )
    assert _stop_release(store, "t1") is TaskRefusal.ALREADY_COMPLETE

    task = store.snapshot().tasks["t1"]
    assert task.state is TaskState.COMPLETED and task.result == "did it"
    assert task.stopped == ()


@pytest.mark.parametrize("then", ["completes", "releases"])
def test_a_call_in_flight_after_the_stop_is_refused_as_a_stopped_agents_and_kept_nowhere(
    then: str,
) -> None:
    """
    The other order. The stop's release is applied, then the holder's in-flight
    call arrives: refused as STOPPED_BY_LEAD, and not as "claim it first", with
    the result it carried kept nowhere.
    """
    store = _board(("t1", DEV))
    assert _stop_release(store, "t1") is None

    if then == "completes":
        late = TaskCompleted(DEV, "t1", at=6.0, request_id="c", result="all done, honest")
    else:
        late = TaskReleased(DEV, "t1", request_id="r2", at=6.0)
    assert _settled(store, late) is TaskRefusal.STOPPED_BY_LEAD

    task = store.snapshot().tasks["t1"]
    assert task.state is TaskState.PENDING and task.result == ""


def test_a_stopped_holders_call_is_refused_as_stopped_while_another_agent_holds_the_task() -> None:
    store = _board(("t1", DEV))
    assert _stop_release(store, "t1") is None
    store.apply(TaskClaimRequested(QA, request_id="c2", task_id="t1"))
    assert store.snapshot().tasks["t1"].claimed_by == QA

    for late in (
        TaskCompleted(DEV, "t1", at=6.0, request_id="c", result="mine"),
        TaskReleased(DEV, "t1", request_id="r2", at=6.0),
    ):
        assert _settled(store, late) is TaskRefusal.STOPPED_BY_LEAD

    # The new holder's claim is untouched, and so is what it completes with.
    task = store.snapshot().tasks["t1"]
    assert task.claimed_by == QA
    assert _settled(store, TaskCompleted(QA, "t1", at=7.0, request_id="c3", result="ok")) is None
    assert store.snapshot().tasks["t1"].result == "ok"


def test_a_task_the_stopped_agent_never_held_is_refused_as_it_always_was() -> None:
    store = _board(("t1", DEV), ("t2", QA))
    assert _stop_release(store, "t1") is None

    # DEV is stopped, but t2 is QA's and t3 is nobody's: the old reasons stand.
    assert _settled(store, TaskReleased(DEV, "t2", request_id="r")) is TaskRefusal.NOT_YOURS
    store.apply(TaskDeclared(Task(id="t3", title="t3"), node_id=LEAD))
    assert _settled(store, TaskReleased(DEV, "t3", request_id="r")) is TaskRefusal.NOT_CLAIMED


def test_a_stop_of_a_holder_that_has_ended_gives_back_its_claim_the_same_way() -> None:
    """
    The holder was running and is CANCELLED (the stop ended it), or finished its
    turn and is DONE and idle: the store takes the lead's stop in either state.
    """
    for state in (AgentState.CANCELLED, AgentState.DONE):
        store = _board(("t1", DEV))
        store.apply(AgentFinished(DEV, state, ended_at=3.0))

        assert _stop_release(store, "t1") is None
        assert store.snapshot().tasks["t1"].state is TaskState.PENDING
        assert _settled(store, TaskCompleted(DEV, "t1", at=6.0, request_id="c")) is (
            TaskRefusal.STOPPED_BY_LEAD
        )


def test_a_stop_is_marked_once_per_holder_and_two_stopped_holders_are_both_remembered() -> None:
    store = _board(("t1", DEV))
    assert _stop_release(store, "t1") is None
    store.apply(TaskClaimRequested(QA, request_id="c2", task_id="t1"))
    assert _stop_release(store, "t1", note="second stop") is None

    assert [(m.holder, m.note) for m in store.snapshot().tasks["t1"].stopped] == [
        (DEV, NOTE),
        (QA, "second stop"),
    ]
