"""
The scoped gate: ``depends_on=["all-writers:<prefix>"]`` waits on every
unfinished writer on its board with a touches path under ``<prefix>``, declared
before or after it, and on no other writer. One worktree's final check.

Plain ``"all-writers"`` is pinned unchanged beside it, and the persisted prefix
is pinned through the log, including a reader that does not know the field.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from pptmstr import boardlog
from pptmstr.boardlog import Declared
from pptmstr.intents import TaskDeclared
from pptmstr.journal import codec
from pptmstr.model import (
    ALL_WRITERS,
    Snapshot,
    Task,
    TaskRefusal,
    TaskState,
    all_writers_scope,
    under,
)
from pptmstr.store import Store, _apply
from tests.test_boardfacts import LEAD as FACTS_LEAD
from tests.test_boardfacts import S, apply, declare, logged, restoring, spawn, started
from tests.test_bus import DEV, LEAD, _live_bus, _team

A = "all-writers:.worktrees/feat-a/"
B = "all-writers:.worktrees/feat-b/"


def _declare(bus: object, store: Store, tid: str, **args: object) -> str:
    said: str = bus.call(  # type: ignore[attr-defined]
        store, "declare_task", {"task_id": tid, "title": tid, **args}, sender=LEAD
    )
    return said


def _blocked(store: Store, tid: str) -> tuple[str, ...]:
    snap = store.snapshot()
    return snap.tasks[tid].blocked_on(snap.tasks)


# -- the word and the prefix ---------------------------------------------------------


@pytest.mark.parametrize(
    "word",
    [
        "all-writers:.worktrees/feat-a/",
        "all-writers:.worktrees/feat-a",
        "all-writers:./.worktrees/feat-a/",
        "all-writers:./.worktrees/feat-a",
        "all-writers:  .worktrees//feat-a/ ",
    ],
)
def test_every_spelling_the_worktrees_skill_teaches_is_one_prefix(word: str) -> None:
    assert all_writers_scope([word]) == (True, (".worktrees/feat-a",))


def test_the_plain_word_beside_a_scoped_one_is_every_writer() -> None:
    assert all_writers_scope([A, ALL_WRITERS]) == (True, ())
    assert all_writers_scope(["t-1"]) == (False, ())
    assert all_writers_scope([A, B, A]) == (True, (".worktrees/feat-a", ".worktrees/feat-b"))


@pytest.mark.parametrize(
    "word", ["all-writers:", "all-writers:.", "all-writers:./", "all-writers:.."]
)
def test_a_prefix_that_normalises_to_nothing_is_the_whole_tree(word: str) -> None:
    """Read as no writers, it would let the gate run first; read as all, it waits on more."""
    assert all_writers_scope([word]) == (True, ())


def test_under_is_by_whole_components() -> None:
    assert under(".worktrees/feat-a/x.py", ".worktrees/feat-a")
    assert under(".worktrees/feat-a", ".worktrees/feat-a")
    assert not under(".worktrees/feat-ab/x.py", ".worktrees/feat-a")
    assert not under(".worktrees/x.py", ".worktrees/feat-a")
    assert under("/abs/x.py", "/")


# -- what a scoped gate waits on -----------------------------------------------------


def test_a_gate_on_one_worktree_waits_on_its_writers_and_not_the_others() -> None:
    with _live_bus() as bus:
        store = Store()
        _team(store)
        _declare(bus, store, "wa", touches=[".worktrees/feat-a/x.py"])
        _declare(bus, store, "wb", touches=[".worktrees/feat-b/x.py"])
        _declare(bus, store, "wab", touches=["docs/n.md", ".worktrees/feat-a/y.py"])
        _declare(bus, store, "near", touches=[".worktrees/feat-ab/x.py"])
        _declare(bus, store, "loose", touches=["README.md"])
        said = _declare(bus, store, "gate-a", depends_on=[A])
        assert said.startswith("Task gate-a is on the board. It does not wait on these ")
        assert "wb (.worktrees/feat-b/x.py); near (.worktrees/feat-ab/x.py); loose" in said
        _declare(bus, store, "gate-b", depends_on=["all-writers:./.worktrees/feat-b"])
        board = bus.call(store, "read_board", {}, sender=DEV)
        why = bus.call(store, "why_blocked", {"task_id": "gate-a"}, sender=DEV)
        claim = bus.call(store, "claim_task", {"task_id": "gate-a"}, sender=DEV)

    gate = store.snapshot().tasks["gate-a"]
    assert gate.depends_on == () and gate.after_all_writers
    assert gate.writers_under == (".worktrees/feat-a",)
    assert _blocked(store, "gate-a") == ("wa", "wab")
    assert _blocked(store, "gate-b") == ("wb",)
    (row,) = [line for line in board.splitlines() if line.startswith("- gate-a ")]
    assert (
        "waits on every writer on this board under .worktrees/feat-a, declared before or "
        "after it (now: wa, wab)" in row
    )
    assert "It waits on every writer on this board under .worktrees/feat-a" in why
    roots = [line.split()[1] for line in why.splitlines() if line.startswith("- ")]
    assert roots == ["wa", "wab"]
    assert claim.startswith("Task gate-a was NOT claimed.")
    assert store.snapshot().tasks["gate-a"].state is TaskState.PENDING


def test_a_scoped_gate_is_claimable_once_its_writers_finish_whatever_the_rest_do() -> None:
    store = Store()
    _team(store)
    store.apply(TaskDeclared(Task(id="wa", title="w", touches=(".worktrees/feat-a/x.py",)), LEAD))
    store.apply(TaskDeclared(Task(id="wb", title="w", touches=(".worktrees/feat-b/x.py",)), LEAD))
    store.apply(TaskDeclared(Task(id="gate", title="g", depends_on=(A,)), LEAD))
    with _live_bus() as bus:
        before = bus.call(store, "ready", {}, sender=DEV)
        bus.call(store, "claim_task", {"task_id": "wa"}, sender=DEV)
        bus.call(store, "complete_task", {"task_id": "wa", "result": "done"}, sender=DEV)
        after = bus.call(store, "ready", {}, sender=DEV)

    assert "- gate " not in before
    assert "- gate " in after
    assert store.snapshot().tasks["wb"].state is TaskState.PENDING


def test_a_writer_declared_after_the_gate_holds_it_only_under_its_prefix() -> None:
    store = Store()
    _team(store)
    store.apply(TaskDeclared(Task(id="gate", title="g", depends_on=(A,), declared_at=1.0), LEAD))
    assert _blocked(store, "gate") == ()
    store.apply(
        TaskDeclared(Task(id="late-b", title="w", touches=(".worktrees/feat-b/z.py",)), LEAD)
    )
    assert _blocked(store, "gate") == ()
    store.apply(
        TaskDeclared(
            Task(id="late-a", title="w", touches=("./.worktrees/feat-a/z.py",), declared_at=3.0),
            LEAD,
        )
    )
    assert _blocked(store, "gate") == ("late-a",)
    assert not store.snapshot().tasks["gate"].is_claimable(store.snapshot().tasks)


# -- the loop refusal ----------------------------------------------------------------


def test_two_scoped_gates_that_write_under_one_prefix_are_refused_as_a_loop() -> None:
    with _live_bus() as bus:
        store = Store()
        _team(store)
        first = _declare(bus, store, "g1", depends_on=[A], touches=[".worktrees/feat-a/CHANGES"])
        second = _declare(bus, store, "g2", depends_on=[A], touches=[".worktrees/feat-a/LOG"])
        other = _declare(bus, store, "g3", depends_on=[B], touches=[".worktrees/feat-b/LOG"])

    assert first == "Task g1 is on the board."
    assert second.startswith(
        "Task g2 is NOT on the board. Declaring it would close a dependency cycle"
    )
    assert "every writer on this board under .worktrees/feat-a" in second
    assert "'all-writers:<path prefix>'" in second
    assert second.endswith("The loop: g2 -> g1 -> g2.")
    assert other.startswith("Task g3 is on the board. It does not wait on these ")
    assert "under .worktrees/feat-b: g1 (.worktrees/feat-a/CHANGES)." in other
    assert set(store.snapshot().tasks) == {"g1", "g3"}


def test_a_writer_under_the_prefix_cannot_wait_on_the_gate_and_one_elsewhere_can() -> None:
    store = Store()
    _team(store)
    store.apply(TaskDeclared(Task(id="gate", title="g", depends_on=(A,)), LEAD))
    store.apply(
        TaskDeclared(
            Task(id="in", title="w", depends_on=("gate",), touches=(".worktrees/feat-a/x",)),
            LEAD,
            request_id="r1",
        )
    )
    store.apply(
        TaskDeclared(
            Task(id="out", title="w", depends_on=("gate",), touches=(".worktrees/feat-b/x",)),
            LEAD,
            request_id="r2",
        )
    )
    tasks = store.snapshot().tasks
    assert "in" not in tasks and "out" in tasks


def test_a_scoped_word_as_an_id_is_refused_as_reserved() -> None:
    snap, _ = _apply(started(), declare(A), 1.0)
    assert A not in snap.tasks
    _, effects = _apply(
        started(), TaskDeclared(Task(id=A, title="x"), FACTS_LEAD, request_id="r"), 1.0
    )
    assert any(getattr(e, "refusal", None) is TaskRefusal.RESERVED_ID for e in effects)


def test_a_dry_run_names_the_prefix_and_the_writers_under_it() -> None:
    with _live_bus() as bus:
        store = Store()
        _team(store)
        _declare(bus, store, "wa", touches=[".worktrees/feat-a/x.py"])
        _declare(bus, store, "wb", touches=[".worktrees/feat-b/x.py"])
        dry = _declare(bus, store, "gate", depends_on=[A], dry_run=True)

    assert (
        "It would also wait on every unfinished writer on this board under "
        ".worktrees/feat-a, declared before or after it (now: wa)." in dry
    )
    assert "gate" not in store.snapshot().tasks


# -- plain all-writers is unchanged --------------------------------------------------


def test_plain_all_writers_still_waits_on_every_writer_under_any_prefix_or_none() -> None:
    with _live_bus() as bus:
        store = Store()
        _team(store)
        _declare(bus, store, "wa", touches=[".worktrees/feat-a/x.py"])
        _declare(bus, store, "wb", touches=[".worktrees/feat-b/x.py"])
        _declare(bus, store, "gate", depends_on=[ALL_WRITERS])
        _declare(bus, store, "mixed", depends_on=[A, ALL_WRITERS])
        _declare(bus, store, "loose", touches=["README.md"])
        board = bus.call(store, "read_board", {}, sender=DEV)
        why = bus.call(store, "why_blocked", {"task_id": "gate"}, sender=DEV)

    for gid in ("gate", "mixed"):
        gate = store.snapshot().tasks[gid]
        assert gate.after_all_writers and gate.writers_under == () and gate.depends_on == ()
        assert _blocked(store, gid) == ("wa", "wb", "loose")
    (row,) = [line for line in board.splitlines() if line.startswith("- gate ")]
    assert (
        "waits on every writer on this board, declared before or after it "
        "(now: wa, wb, loose)" in row
    )
    assert "under" not in row
    assert "It waits on every writer" not in why


# -- the log ---------------------------------------------------------------------------


def test_the_prefix_is_logged_and_restored_and_holds_a_writer_declared_after_the_restore() -> None:
    snap, facts = apply(
        started(),
        declare("gate", depends_on=(A,)),
        declare("wa", touches=(".worktrees/feat-a/x.py",)),
        declare("wb", touches=(".worktrees/feat-b/x.py",)),
    )
    gated, *_ = facts
    assert isinstance(gated.record, boardlog.Declared)
    assert gated.record.writers_under == (".worktrees/feat-a",)
    assert gated.record.after_all_writers and gated.record.depends_on == ()

    fresh, _ = _apply(Snapshot.empty(), spawn(FACTS_LEAD, None, None, 6.0), 6.0)
    fresh = restoring(fresh, S, logged(facts, S))
    assert fresh.restores[S].unplaced == ()
    assert fresh.tasks["gate"].writers_under == (".worktrees/feat-a",)
    assert fresh.tasks["gate"].blocked_on(fresh.tasks) == ("wa",)
    later, _ = _apply(fresh, declare("wa2", touches=(".worktrees/feat-a/y.py",)), 7.0)
    later, _ = _apply(later, declare("wb2", touches=(".worktrees/feat-b/y.py",)), 7.0)
    assert later.tasks["gate"].blocked_on(later.tasks) == ("wa", "wa2")


def test_a_reader_that_ignores_the_prefix_restores_a_plain_gate() -> None:
    """
    A build older than ``writers_under`` drops the key it does not know. What
    it restores waits on every writer: more than the scoped gate, never fewer.
    """
    gate = Declared(
        at=1.0,
        task_id="g",
        title="G",
        declared_by="lead",
        after_all_writers=True,
        writers_under=(".worktrees/feat-a",),
    )
    line = codec.encode(gate)
    assert codec.decode(line, boardlog.KINDS) == gate
    obj = json.loads(line)
    del obj["writers_under"]
    older = codec.decode(json.dumps(obj) + "\n", boardlog.KINDS)
    assert older == dataclasses.replace(gate, writers_under=())

    snap, facts = apply(
        started(),
        declare("g", depends_on=(A,)),
        declare("wa", touches=(".worktrees/feat-a/x.py",)),
        declare("wb", touches=(".worktrees/feat-b/x.py",)),
    )
    board = logged(facts, S)
    stripped = dataclasses.replace(
        board, tasks=tuple(dataclasses.replace(t, writers_under=()) for t in board.tasks)
    )
    fresh, _ = _apply(Snapshot.empty(), spawn(FACTS_LEAD, None, None, 6.0), 6.0)
    fresh = restoring(fresh, S, stripped)
    assert fresh.tasks["g"].after_all_writers and fresh.tasks["g"].writers_under == ()
    assert fresh.tasks["g"].blocked_on(fresh.tasks) == ("wa", "wb")
    assert snap.tasks["g"].blocked_on(snap.tasks) == ("wa",)


# -- a writer's spelling cannot let a scoped gate run early ---------------------------

ROOT = "/home/someone/src/repo"


def _rooted(store: Store, base: str | None = ROOT) -> None:
    """``_team``, with the lead launched in ``base``: the store's launch directory."""
    from pptmstr.intents import AgentSpawned

    store.apply(
        AgentSpawned(
            node_id=LEAD,
            parent=None,
            task="lead",
            model="m",
            started_at=0.0,
            cwd=base,
            session_base=base,
        )
    )
    store.apply(
        AgentSpawned(
            node_id=DEV, parent=LEAD, task="b", model="m", started_at=0.0, agent_type="builder"
        )
    )


def _land(store: Store, task: Task, by: object = LEAD) -> Task:
    store.apply(TaskDeclared(task, by, request_id=f"r-{task.id}"))  # type: ignore[arg-type]
    return store.snapshot().tasks[task.id]


def test_an_absolute_touches_path_under_the_launch_directory_is_held_by_the_gate() -> None:
    store = Store()
    _rooted(store)
    gate = _land(store, Task(id="gate", title="g", depends_on=(A,)))
    w = _land(store, Task(id="w", title="w", touches=(f"{ROOT}/.worktrees/feat-a/x.py",)))
    assert w.touches == (".worktrees/feat-a/x.py",)
    assert _blocked(store, "gate") == ("w",)
    assert gate.writers_under == (".worktrees/feat-a",)


def test_a_sub_agent_declaring_absolute_touches_is_rebased_on_the_inherited_base() -> None:
    store = Store()
    _rooted(store)
    _land(store, Task(id="gate", title="g", depends_on=(A,)))
    _land(store, Task(id="w", title="w", touches=(f"{ROOT}//.worktrees/feat-a/./y.py",)), DEV)
    assert store.snapshot().tasks["w"].touches == (".worktrees/feat-a/y.py",)
    assert _blocked(store, "gate") == ("w",)


@pytest.mark.parametrize(
    "prefix",
    [f"{ROOT}/.worktrees/feat-a/", f"{ROOT}/.worktrees/feat-a", f" {ROOT}/./.worktrees/feat-a"],
)
def test_an_absolute_prefix_under_the_launch_directory_is_its_relative_form(prefix: str) -> None:
    store = Store()
    _rooted(store)
    _land(store, Task(id="wa", title="w", touches=(".worktrees/feat-a/x.py",)))
    _land(store, Task(id="wb", title="w", touches=(".worktrees/feat-b/x.py",)))
    gate = _land(store, Task(id="gate", title="g", depends_on=(f"all-writers:{prefix}",)))
    assert gate.writers_under == (".worktrees/feat-a",)
    assert _blocked(store, "gate") == ("wa",)


def test_an_absolute_prefix_of_the_launch_directory_itself_is_every_writer() -> None:
    store = Store()
    _rooted(store)
    _land(store, Task(id="wb", title="w", touches=(".worktrees/feat-b/x.py",)))
    gate = _land(store, Task(id="gate", title="g", depends_on=(A, f"all-writers:{ROOT}/")))
    assert gate.after_all_writers and gate.writers_under == ()
    assert _blocked(store, "gate") == ("wb",)


def test_an_absolute_prefix_outside_the_launch_directory_meets_the_same_spelling() -> None:
    store = Store()
    _rooted(store)
    _land(store, Task(id="w", title="w", touches=("/elsewhere/x.py",)))
    gate = _land(store, Task(id="gate", title="g", depends_on=("all-writers:/elsewhere/",)))
    assert store.snapshot().tasks["w"].touches == ("/elsewhere/x.py",)
    assert gate.writers_under == ("/elsewhere",)
    assert _blocked(store, "gate") == ("w",)


@pytest.mark.parametrize("base", [None, "relative/dir"])
def test_with_no_launch_directory_an_absolute_prefix_is_a_plain_gate(base: str | None) -> None:
    """It cannot be placed; every writer is more than it asked for and never fewer."""
    store = Store()
    _rooted(store, base)
    _land(store, Task(id="wb", title="w", touches=(".worktrees/feat-b/x.py",)))
    gate = _land(store, Task(id="gate", title="g", depends_on=(f"all-writers:{ROOT}/a",)))
    assert gate.after_all_writers and gate.writers_under == ()
    assert _blocked(store, "gate") == ("wb",)
    # A relative prefix is unaffected by the missing base.
    scoped = _land(store, Task(id="g2", title="g", depends_on=(A,)))
    assert scoped.writers_under == (".worktrees/feat-a",)


def test_with_no_node_record_absolute_touches_are_kept_as_given() -> None:
    store = Store()
    w = _land(store, Task(id="w", title="w", touches=(f"{ROOT}/x.py",)))
    assert w.touches == (f"{ROOT}/x.py",)


def test_a_relative_spelling_from_a_worktree_is_listed_as_left_out() -> None:
    """
    ``pptmstr/app.py`` written by an agent standing in ``.worktrees/feat-a`` names
    a file in the gate's tree that no store can place; the reply lists it.
    """
    with _live_bus() as bus:
        store = Store()
        _team(store)
        _declare(bus, store, "wa", touches=[".worktrees/feat-a/x.py"])
        _declare(bus, store, "slip", touches=["pptmstr/app.py"])
        dry = _declare(bus, store, "gate", depends_on=[A], dry_run=True)
        real = _declare(bus, store, "gate", depends_on=[A])

    left = (
        "It does not wait on these unfinished writers, which have no touches under "
        ".worktrees/feat-a: slip (pptmstr/app.py)."
    )
    assert left in real
    assert f"The real reply would say: {left}" in dry


def test_a_dry_run_names_the_prefix_as_landed() -> None:
    with _live_bus() as bus:
        store = Store()
        _rooted(store)
        _declare(bus, store, "wa", touches=[".worktrees/feat-a/x.py"])
        dry = _declare(
            bus, store, "gate", depends_on=[f"all-writers:{ROOT}/.worktrees/feat-a/"], dry_run=True
        )
    assert "under .worktrees/feat-a, declared before or after it (now: wa)." in dry


def test_nothing_is_listed_when_every_writer_is_under_the_prefix_or_the_gate_is_plain() -> None:
    with _live_bus() as bus:
        store = Store()
        _team(store)
        _declare(bus, store, "wa", touches=[".worktrees/feat-a/x.py"])
        scoped = _declare(bus, store, "gate", depends_on=[A])
        _declare(bus, store, "loose", touches=["README.md"])
        plain = _declare(bus, store, "final", depends_on=[ALL_WRITERS])
    assert scoped == "Task gate is on the board."
    assert plain == "Task final is on the board."


def test_finished_writers_are_not_listed_as_left_out() -> None:
    from pptmstr.board.graph import outside_scope

    store = Store()
    _rooted(store)
    _land(store, Task(id="done", title="w", touches=("a.py",)))
    snap = store.snapshot()
    tasks = dict(snap.tasks)
    tasks["done"] = dataclasses.replace(tasks["done"], state=TaskState.COMPLETED)
    _land(store, Task(id="gate", title="g", depends_on=(A,)))
    gate = store.snapshot().tasks["gate"]
    tasks["gate"] = gate
    assert outside_scope(gate, tasks) == ()
    assert outside_scope(gate, store.snapshot().tasks) == ("done",)


def test_the_launch_directory_is_the_session_base_before_the_cwd() -> None:
    from pptmstr.intents import AgentSpawned

    store = Store()
    store.apply(
        AgentSpawned(
            node_id=LEAD,
            parent=None,
            task="lead",
            model="m",
            started_at=0.0,
            cwd=f"{ROOT}/sub",
            session_base=ROOT,
        )
    )
    w = _land(store, Task(id="w", title="w", touches=(f"{ROOT}/.worktrees/feat-a/x.py",)))
    assert w.touches == (".worktrees/feat-a/x.py",)
