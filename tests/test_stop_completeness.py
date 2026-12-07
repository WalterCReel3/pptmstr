"""
A lead's stop is complete: nothing a stopped agent asked for or started goes on
acting, across a restart included.

- The stop table outlives the process (``sessionfile`` stop journal): a session
  rebuilt for a resume refuses the stopped agent at the gate, refuses a
  ``SendMessage`` that would wake it, and takes an agent of an earlier run that
  starts again for a wake and not for a spawn.
- The store's stop mark outlives it too (``boardlog.Reclaimed.stop_note``), and the
  store refuses a stopped agent's claim of, and completion of, a task its stop
  released.
- A stopped agent's queued commands and open decisions are withdrawn as the lead's
  stop, with its reason, and that is what the record and the log say.
- The CLI is asked to end every stopped agent (``ClaudeSDKClient.stop_task``),
  descendants included: its own stop sends what they left running SIGTERM and then
  SIGKILL. Only pptmstr's half is run here; the CLI's is not.
- A child of an untyped ``Agent`` call is the parent's (``_spawn_key``), and a spawn
  that never started stops attributing the root's later spawns to its parent.

The demonstration tests D1, D3, D5 and D7 of the audit (research/MERGE-AUDIT-26-27.md,
findings A8, A9, A19 and A20) are here as ordinary tests.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest

from pptmstr import boardfacts, boardlog, commandbus, sessionfile
from pptmstr.boardfacts import Fact
from pptmstr.bridge import Bridge
from pptmstr.bus import build_server
from pptmstr.command import Command
from pptmstr.command import Withdrawn as CommandTakenBack
from pptmstr.driver import AgentSession
from pptmstr.effects import ClaimSettled, CommandSettled, DecisionSettled, TaskWriteSettled
from pptmstr.gate.policy import Policy
from pptmstr.intents import (
    AgentSpawned,
    BoardRestored,
    CommandRequested,
    CommandWithdrawn,
    DecisionRaised,
    DecisionWithdrawn,
    Intent,
    TaskClaimRequested,
    TaskCompleted,
    TaskDeclared,
    TaskReleased,
)
from pptmstr.model import (
    ClaimRefusal,
    CommandRefusal,
    Decision,
    DecisionRefusal,
    Standing,
    Task,
    TaskRefusal,
    TaskState,
    Withdrawn,
)
from pptmstr.store import Store, _apply
from tests.test_bus import LEAD as BUS_LEAD
from tests.test_bus import _Bus, _claimed, _stopping
from tests.test_stop_subagents import _call, _gate, _session, _start
from tests.test_store_tasks_stop import DEV, _board, _settled, _stop_release

READ: dict[str, Any] = {"file_path": "/tmp/x"}
# The hooks are called as the SDK would with no context to give: they read none.
_NO_CONTEXT: Any = None


def _resumed(earlier: AgentSession, tmp_path: Path) -> AgentSession:
    """
    ``earlier``'s session started again in a new process, as the launcher builds it:
    with the stop journal it read. The table is asserted read whole, so a test
    through here cannot pass on the stop every earlier agent gets without one.
    """
    resumed = AgentSession(
        Bridge(),
        task="lead",
        policy=earlier.policy,
        interactive=True,
        cwd=str(tmp_path),
        resume=earlier.session_id,
        stops=sessionfile.read_stops(earlier.session_id),
        restored_addresses=earlier.addresses(),
    )
    assert resumed._stops_unread is None
    return resumed


# -- A8 (D1): a spawn a stopped agent was allowed and never started ----------------


def test_a_stopped_agents_spawn_that_never_started_does_not_stop_every_later_root_spawn(
    tmp_path: Path,
) -> None:
    """
    a-1's Agent call is allowed and the CLI never starts it, which leaves a-1 in
    ``_nested_spawns`` for its role. The first root start in that role is the one
    guess ``_take_nested_parent`` makes for it; the root's spawn admitted after
    that guess is not one a-1's call can be confused with.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)
    helper = {"subagent_type": "helper", "prompt": "p"}

    async def scenario() -> str:
        await _start(session, "a-1", "builder")
        assert await _gate(session, "Agent", helper, "a-1") == "allow"
        report = session.stop_subagents("builder", "the design was wrong")
        assert [a.agent_id for a in report.stopped] == ["a-1"]

        assert await _gate(session, "Agent", helper, None) == "allow"
        await _start(session, "r-1", "helper")
        assert await _gate(session, "Agent", helper, None) == "allow"
        await _start(session, "r-2", "helper")
        return await _gate(session, "Read", READ, "r-2")

    second_root_spawn = asyncio.run(scenario())

    assert second_root_spawn == "allow", "the root's second helper is stopped as a-1's child"
    assert session._spawned_by.get("r-2") is None


async def _admit(
    session: AgentSession, args: dict[str, Any], agent_id: str | None, call: str
) -> None:
    out: Any = await session._pre_tool_use(_call("Agent", args, agent_id, call), None, _NO_CONTEXT)
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_a_nested_child_that_starts_between_the_roots_spawns_admitted_with_it_is_still_stopped(
    tmp_path: Path,
) -> None:
    """
    The bound on the guess does not open the escape the guess exists to close. The
    root has two helpers admitted and a-1 one, all before any starts. The root's
    first helper starts, then a-1's child, then the root's second: a-1's child
    arrives while a root spawn that was pending at the first guess still is, so it
    is a-1's as far as the stop is concerned.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)
    helper = {"subagent_type": "helper", "prompt": "p"}

    async def scenario() -> str:
        await _start(session, "a-1", "builder")
        await _admit(session, helper, "a-1", "tu-a")
        await _admit(session, helper, None, "tu-r1")
        await _admit(session, helper, None, "tu-r2")
        await _start(session, "r-1", "helper")
        await _start(session, "c-1", "helper")
        await _start(session, "r-2", "helper")
        session.stop_subagents("builder", "wrong")
        return await _gate(session, "Read", READ, "c-1")

    assert asyncio.run(scenario()) == "deny"
    assert session._spawned_by.get("c-1") == "a-1"


# -- A10: an Agent call that names no subagent_type ---------------------------------


def test_a_child_of_an_untyped_agent_call_is_stopped_with_the_agent_that_started_it(
    tmp_path: Path,
) -> None:
    """
    The CLI reports ``general-purpose`` for an Agent call with no subagent_type, in
    SubagentStart as in the child's own PreToolUse (CLI 2.1.300, read). Both halves
    of the join have to call that role the same, or the child is nobody's and a
    stop of its parent does not reach it.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> str:
        await _start(session, "a-1", "builder")
        assert await _gate(session, "Agent", {"prompt": "p"}, "a-1") == "allow"
        await _start(session, "c-1", "general-purpose")
        session.stop_subagents("builder", "wrong")
        return await _gate(session, "Read", READ, "c-1")

    assert asyncio.run(scenario()) == "deny"
    assert session._spawned_by.get("c-1") == "a-1"


def test_an_untyped_root_spawn_is_joined_to_its_call_and_leaves_no_entry_behind(
    tmp_path: Path,
) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> None:
        await _admit(session, {"prompt": "p"}, None, "tu-root")
        await _start(session, "r-1", "general-purpose")

    asyncio.run(scenario())

    assert session._spawn_tool_use.get("r-1") == "tu-root"
    assert session._pending_spawns == {}
    assert session._outstanding_subagents() == 1


# -- A4: the stop outlives the process -----------------------------------------------


def test_a_stopped_agent_woken_after_a_restart_is_still_refused_every_tool(
    tmp_path: Path,
) -> None:
    """
    The CLI wakes a sub-agent of a resumed session under its original id when
    anything sends it a message (CLI 2.1.300, read), so the stop has to be there
    when the session is built again: rebuilt from what the first process recorded,
    the gate refuses it and a second stop says it is already stopped.
    """
    first = _session(tmp_path, Policy.AUTONOMOUS)
    asyncio.run(_start(first, "a-1", "builder"))
    first.stop_subagents("builder", "the base was wrong")

    second = _resumed(first, tmp_path)

    async def woken() -> str:
        await _start(second, "a-1", "builder")
        return await _gate(second, "Read", READ, "a-1")

    assert asyncio.run(woken()) == "deny"
    again = second.stop_subagents("builder", "again")
    assert again.stopped == () and "already stopped: the base was wrong" in again.refused[0]


def test_an_agent_a_stopped_agent_started_is_still_stopped_after_a_restart(
    tmp_path: Path,
) -> None:
    """
    The stop reaches a child by descent (``_spawned_by``), so the descent has to be
    on record too: the child alone has no stop of its own.
    """
    first = _session(tmp_path, Policy.AUTONOMOUS)

    async def spawned() -> None:
        await _start(first, "a-1", "builder")
        assert await _gate(first, "Agent", {"subagent_type": "helper", "prompt": "p"}, "a-1") == (
            "allow"
        )
        await _start(first, "c-1", "helper")

    asyncio.run(spawned())
    first.stop_subagents("builder", "the base was wrong")

    second = _resumed(first, tmp_path)

    async def woken() -> str:
        await _start(second, "c-1", "helper")
        return await _gate(second, "Bash", {"command": "ls"}, "c-1")

    assert asyncio.run(woken()) == "deny"


def test_the_stop_journal_is_read_back_as_it_was_written(tmp_path: Path) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> None:
        await _start(session, "a-1", "builder")
        await _gate(session, "Agent", {"subagent_type": "helper", "prompt": "p"}, "a-1")
        await _start(session, "c-1", "helper")

    asyncio.run(scenario())
    session.stop_subagents("builder", "wrong")

    table = sessionfile.read_stops(session.session_id)

    assert table.stopped == {"a-1": "wrong"}
    assert table.spawned_by == {"c-1": "a-1"}
    assert table.damage is None


def test_a_resume_built_without_its_stop_table_treats_every_earlier_agent_as_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The session is built on the asyncio loop and reads no journal there; the
    launcher hands it the table. One handed none cannot tell which earlier agent
    was stopped, so each is refused, the one nobody stopped included. An agent
    this run started from an Agent call it admitted is not one of them.
    """
    first = _session(tmp_path, Policy.AUTONOMOUS)

    async def started() -> None:
        await _start(first, "a-1", "builder")
        await _start(first, "a-2", "reviewer")

    asyncio.run(started())
    first.stop_subagents("builder", "the base was wrong")

    def unread(*args: object, **kwargs: object) -> sessionfile.StopTable:
        raise AssertionError("the session read its stop journal while it was built")

    monkeypatch.setattr(sessionfile, "read_stops", unread)
    second = AgentSession(
        Bridge(),
        task="lead",
        policy=first.policy,
        interactive=True,
        cwd=str(tmp_path),
        resume=first.session_id,
        restored_addresses=first.addresses(),
    )

    async def gated() -> list[str]:
        await _admit(second, {"subagent_type": "helper", "prompt": "p"}, None, "tu-r1")
        for agent_id, role in (("a-1", "builder"), ("a-2", "reviewer"), ("r-1", "helper")):
            await _start(second, agent_id, role)
        return [await _gate(second, "Read", READ, agent_id) for agent_id in ("a-1", "a-2", "r-1")]

    assert asyncio.run(gated()) == ["deny", "deny", "allow"]
    stop = second._stop_of("a-2")
    assert stop is not None and "no stop journal was read for this resume" in stop[1]


def test_a_message_to_a_stopped_agent_is_refused_at_the_gate_by_its_id_and_its_name(
    tmp_path: Path,
) -> None:
    """
    ``SendMessage`` is the call that wakes a finished sub-agent. Refused for a
    stopped one whatever names it, in the run that stopped it and in one resumed
    after it; a message to an agent nobody stopped is not the stop's to refuse.
    """
    first = _session(tmp_path, Policy.AUTONOMOUS)

    async def told(session: AgentSession, to: str) -> str:
        out: Any = await session._pre_tool_use(
            _call("SendMessage", {"to": to, "message": "carry on"}, None), None, _NO_CONTEXT
        )
        decided = out["hookSpecificOutput"]
        assert decided["permissionDecision"] == "deny"
        return str(decided["permissionDecisionReason"])

    async def stopped(session: AgentSession) -> list[str]:
        return [await told(session, to) for to in ("a-1", "builder", " Builder ")]

    async def scenario() -> tuple[list[str], str]:
        await _start(first, "a-1", "builder")
        await _start(first, "a-2", "reviewer")
        first.stop_subagents("builder", "the base was wrong")
        return await stopped(first), await told(first, "a-2")

    refused, other = asyncio.run(scenario())

    # SendMessage is a tool this build does not recognise, so an unattended rung
    # refuses every one; what is asserted is that the stop is the reason.
    assert all("stopped" in why and "the base was wrong" in why for why in refused), refused
    assert "stopped" not in other and "the base was wrong" not in other
    resumed = asyncio.run(stopped(_resumed(first, tmp_path)))
    assert all("the base was wrong" in why for why in resumed), resumed


def test_a_message_to_a_stopped_agent_is_refused_before_it_can_reach_an_operator(
    tmp_path: Path,
) -> None:
    """
    On an attended rung an unrecognised call parks for the operator, whose approve
    would wake the agent. The stop is decided ahead of the park, so this returns
    without anyone being asked.
    """
    session = _session(tmp_path, Policy.STRICT)

    async def scenario() -> str:
        await _start(session, "a-1", "builder")
        session.stop_subagents("builder", "wrong")
        return await asyncio.wait_for(
            _gate(session, "SendMessage", {"to": "a-1", "message": "go"}, None), timeout=5
        )

    assert asyncio.run(scenario()) == "deny"


def test_an_agent_of_an_earlier_run_that_starts_again_takes_no_spawn_of_this_one(
    tmp_path: Path,
) -> None:
    """
    An id the session knew before it was resumed is a wake (the CLI's resume of
    that agent), and no Agent call of this run was admitted for it. Taken for a
    spawn it would take the root's pending call's join, and its stop's.
    """
    session = AgentSession(
        Bridge(),
        task="lead",
        policy=Policy.AUTONOMOUS,
        interactive=True,
        cwd=str(tmp_path),
        resume="sess-earlier",
        stops=sessionfile.StopTable({}, {}),
        restored_addresses={"builder": "a-1"},
    )

    async def scenario() -> None:
        await _admit(session, {"subagent_type": "builder", "prompt": "p"}, None, "tu-root")
        await _start(session, "a-1", "builder")
        await _start(session, "r-1", "builder")

    asyncio.run(scenario())

    assert "a-1" not in session._spawn_tool_use
    assert session._spawn_tool_use.get("r-1") == "tu-root"


# -- A11: the CLI is asked to end what a stopped agent left running ------------------


class _CliStops:
    """
    The one call the stop makes of the CLI's client, recorded.
    """

    def __init__(self, fails: bool = False) -> None:
        self.asked: list[str] = []
        self.fails = fails

    async def stop_task(self, task_id: str) -> None:
        self.asked.append(task_id)
        if self.fails:
            raise RuntimeError("stop_task: no such task")


def test_the_cli_is_asked_to_stop_every_stopped_agent_and_every_agent_it_started(
    tmp_path: Path,
) -> None:
    """
    The CLI's own stop of a sub-agent is what ends the processes it left running:
    SIGTERM to each process group and its descendants, SIGKILL 1.5 s later (CLI
    2.1.300, read, not run here). Its task id is the agent id, for a foreground
    agent as for a background one, so every agent the stop reached is asked for.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)
    cli = _CliStops()
    session._client = cli  # type: ignore[assignment]

    async def scenario() -> None:
        await _start(session, "a-1", "builder")
        await _gate(session, "Agent", {"subagent_type": "helper", "prompt": "p"}, "a-1")
        await _start(session, "c-1", "helper")
        await _start(session, "a-2", "reviewer")
        session.stop_subagents("builder", "wrong")
        await asyncio.gather(*session._cli_stops)

    asyncio.run(scenario())

    assert cli.asked == ["a-1", "c-1"]


def test_a_stopped_agent_that_starts_again_is_stopped_in_the_cli_again(tmp_path: Path) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    cli = _CliStops()
    session._client = cli  # type: ignore[assignment]

    async def scenario() -> None:
        await _start(session, "a-1", "builder")
        session.stop_subagents("builder", "wrong")
        await asyncio.gather(*session._cli_stops)
        await _start(session, "a-1", "builder")
        await asyncio.gather(*session._cli_stops)

    asyncio.run(scenario())

    assert cli.asked == ["a-1", "a-1"]


def test_a_cli_that_cannot_stop_the_agent_leaves_the_gate_refusing_it(tmp_path: Path) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    session._client = _CliStops(fails=True)  # type: ignore[assignment]

    async def scenario() -> str:
        await _start(session, "a-1", "builder")
        session.stop_subagents("builder", "wrong")
        await asyncio.gather(*session._cli_stops)
        return await _gate(session, "Read", READ, "a-1")

    assert asyncio.run(scenario()) == "deny"


# -- A9 (D3): the stop on the board ---------------------------------------------------


def test_read_board_shows_the_stop_and_its_reason_on_a_task_the_stop_gave_back() -> None:
    """
    stop_agent's ``reason`` parameter says "the board shows it on every task they
    held". Through the real handlers: the stop's sweep marks t1, read_task shows
    the mark, and read_board, the call an agent makes to see what exists and why,
    shows it too.
    """
    store = Store()
    _claimed(store, "t1")
    stop: dict[str, object] = {"agent": "builder", "reason": "the base was wrong"}
    with _stopping({"builder": ("src/a.py",)}) as (live, _scripted):
        said = live.call(store, "stop_agent", stop, sender=BUS_LEAD)
        assert "released: t1" in said
        row = live.call(store, "read_task", {"task_id": "t1"}, sender=BUS_LEAD)
        board = live.call(store, "read_board", {}, sender=BUS_LEAD)

    assert "Stopped by the lead" in row and "the base was wrong" in row
    assert "the base was wrong" in board, "read_board says nothing of the stop:\n" + board
    assert "src/a.py" in board


# -- A19 (D5): a stopped agent holding the released task again ------------------------


def test_a_stopped_agent_that_claims_back_the_task_its_stop_released_cannot_complete_it() -> None:
    """
    A claim of DEV's that was past the gate when the stop swept lands after it, and
    its completion, in flight with it, lands after that.
    """
    store = _board(("t1", DEV))
    assert _stop_release(store, "t1") is None
    store.apply(TaskClaimRequested(DEV, request_id="late", task_id="t1"))

    refusal = _settled(store, TaskCompleted(DEV, "t1", at=6.0, request_id="c", result="mine"))

    assert refusal is TaskRefusal.STOPPED_BY_LEAD, "the stopped agent completed the task"
    task = store.snapshot().tasks["t1"]
    assert task.state is not TaskState.COMPLETED and task.result == ""


@pytest.mark.parametrize("named", [True, False], ids=["by-id", "bare"])
def test_a_stopped_agent_cannot_claim_the_task_its_stop_released(named: bool) -> None:
    store = _board(("t1", DEV))
    assert _stop_release(store, "t1") is None

    effects = store.apply(
        TaskClaimRequested(DEV, request_id="late", task_id="t1" if named else None)
    )

    (settled,) = effects
    want = ClaimRefusal.STOPPED_BY_LEAD if named else ClaimRefusal.NOTHING_CLAIMABLE
    assert isinstance(settled, ClaimSettled) and settled.refusal is want
    assert store.snapshot().tasks["t1"].claimed_by is None


# -- A20 (D7): the second stop's account of what the agent wrote ----------------------


@contextlib.contextmanager
def _driven(tmp_path: Path) -> Iterator[tuple[_Bus, AgentSession, Store]]:
    """
    test_bus's live server and frame loop with a real ``AgentSession`` behind it,
    on one started bridge, so ``stop_agent`` asks the driver's own
    ``stop_subagents`` and the driver's write ledger is what a stop reports from.
    """
    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(
            bridge, task="lead", policy=Policy.AUTONOMOUS, interactive=True, cwd=str(tmp_path)
        )
        live = _Bus(bridge)
        live.server = build_server(session, commandbus.TOOLS)["instance"]  # type: ignore[arg-type]
        store = Store()
        store.apply(
            AgentSpawned(node_id=session.node_id, parent=None, task="lead", model="m", started_at=0)
        )
        yield live, session, store
    finally:
        bridge.stop()


def _on_loop(bridge: Bridge, coro: Coroutine[Any, Any, str | None]) -> str | None:
    """
    A driver hook run on the bridge's loop, the thread the gate and the stop share.
    """
    return asyncio.run_coroutine_threadsafe(coro, bridge.loop).result(timeout=5)


def test_a_second_stop_of_one_agent_names_the_files_its_calls_were_allowed_to_write(
    tmp_path: Path,
) -> None:
    """
    The late-claim path the re-sweep exists for: a-1 is allowed a write, is
    stopped, and a claim of its that was in flight lands on t2 after the sweep.
    Naming a-1 again gives t2 back, and t2's mark is the account the next holder
    reads of what a-1 had written.
    """
    with _driven(tmp_path) as (live, session, store):
        lead, dev = session.node_id, (session.session_id, "a-1")
        _on_loop(live.bridge, _start(session, "a-1", "builder"))
        wrote = _on_loop(
            live.bridge, _gate(session, "Write", {"file_path": "one.txt", "content": "x"}, "a-1")
        )
        assert wrote == "allow"
        live.pump(store)
        for task_id in ("t1", "t2"):
            store.apply(TaskDeclared(Task(id=task_id, title=task_id), node_id=lead))
        store.apply(TaskClaimRequested(dev, request_id="k-t1", task_id="t1"))
        args: dict[str, object] = {"agent": "builder", "reason": "the base was wrong"}

        first = live.call(store, "stop_agent", args, sender=lead)
        store.apply(TaskClaimRequested(dev, request_id="late", task_id="t2"))
        again = live.call(store, "stop_agent", args, sender=lead)
        tasks = store.snapshot().tasks

    assert "released: t1" in first and "one.txt" in first
    assert "already stopped" in again and "released: t2" in again
    (first_mark,) = tasks["t1"].stopped
    assert "one.txt" in first_mark.note
    (late_mark,) = tasks["t2"].stopped
    assert late_mark.holder == dev
    assert "one.txt" in late_mark.note, "the second stop's mark says: " + late_mark.note
    assert "no file write" not in late_mark.note


def test_a_role_stop_of_an_agent_already_stopped_gives_back_a_claim_that_landed_since(
    tmp_path: Path,
) -> None:
    with _driven(tmp_path) as (live, session, store):
        lead, dev = session.node_id, (session.session_id, "a-1")
        _on_loop(live.bridge, _start(session, "a-1", "builder"))
        live.pump(store)
        store.apply(TaskDeclared(Task(id="t1", title="t1"), node_id=lead))
        live.call(store, "stop_agent", {"role": "builder", "reason": "r"}, sender=lead)
        store.apply(TaskClaimRequested(dev, request_id="late", task_id="t1"))
        assert store.snapshot().tasks["t1"].claimed_by == dev
        again = live.call(store, "stop_agent", {"role": "builder", "reason": "r"}, sender=lead)

    assert "released: t1" in again
    assert store.snapshot().tasks["t1"].claimed_by is None


# -- A7: a stopped agent's commands and decisions are withdrawn, as the lead's stop ----

_CMD = "cmd-20261206T120000Z-000000000001"
_DQ = "dq-0000000000aa"


def _decision(asker: Any) -> Decision:
    return Decision(
        id=_DQ,
        asker=asker,
        question="which base?",
        blocks=(),
        if_unanswered="u",
        evidence="",
        recommendation="",
        standing=Standing.TAKEN,
        reversible=True,
        raised_at=1.0,
    )


def _asks(store: Store, asker: Any) -> None:
    """
    ``asker`` has a command queued for the operator and a decision open.
    """
    command = Command(id=_CMD, asker=asker, asked="make", reason="r", expects="e", asked_at=1.0)
    store.apply(CommandRequested(asker, command, None, 1.0))
    store.apply(DecisionRaised(node_id=asker, decision=_decision(asker), at=1.0))


def test_a_stop_withdraws_the_agents_queued_command_and_open_decision_with_its_reason() -> None:
    store = Store()
    _claimed(store, "t1")
    dev = ("sess-1", "agent-dev")
    _asks(store, dev)
    stop: dict[str, object] = {"agent": "builder", "reason": "the base was wrong"}
    with _stopping({"builder": ()}) as (live, _scripted):
        said = live.call(store, "stop_agent", stop, sender=BUS_LEAD)

    snap = store.snapshot()
    end = snap.commands[_CMD].end
    assert end is not None and isinstance(end.outcome, CommandTakenBack)
    assert end.outcome.stop_reason == "the base was wrong"
    outcome = snap.decisions[_DQ].outcome
    assert isinstance(outcome, Withdrawn) and outcome.stop_reason == "the base was wrong"
    assert f"withdrawn: {_CMD}" in said and f"withdrawn: {_DQ}" in said


def test_only_the_lead_of_the_askers_session_withdraws_for_a_stop_and_never_the_lead_itself() -> (
    None
):
    """
    A stop's withdrawal is the lead's act on a sub-agent's request: an agent of
    the session cannot take another's request back by calling it a stop, nor can
    another session's lead, and a lead's own request is withdrawn as its own.
    """
    store = Store()
    _claimed(store, "t1")
    dev, qa, other_lead = ("sess-1", "agent-dev"), ("sess-1", "agent-qa"), ("sess-2", None)
    _asks(store, dev)

    for by in (qa, other_lead):
        (command,) = store.apply(CommandWithdrawn(by, _CMD, "r1", 2.0, stop_reason="mine now"))
        assert isinstance(command, CommandSettled)
        assert command.refusal is CommandRefusal.NOT_THE_ASKER
        (decision,) = store.apply(
            DecisionWithdrawn(by, _DQ, request_id="r2", at=2.0, stop_reason="mine now")
        )
        assert isinstance(decision, DecisionSettled)
        assert decision.refusal is DecisionRefusal.NOT_THE_ASKER
    assert store.snapshot().commands[_CMD].end is None
    assert store.snapshot().decisions[_DQ].outcome is None

    lead_own = Store()
    _team(lead_own)
    _asks(lead_own, BUS_LEAD)
    (command,) = lead_own.apply(CommandWithdrawn(BUS_LEAD, _CMD, "r1", 2.0, stop_reason="x"))
    assert isinstance(command, CommandSettled)
    assert command.refusal is CommandRefusal.NOT_THE_ASKER


def _team(store: Store) -> None:
    from tests.test_bus import _team as team

    team(store)


def _logged(store: Store, intents: list[Intent], session: str = "sess-1") -> list[Fact]:
    """
    Apply ``intents`` and return the board facts they produced for ``session``.
    """
    facts: list[Fact] = []
    for intent in intents:
        before = store.snapshot()
        store.apply(intent, now=10.0)
        facts += boardfacts.outcomes(before, intent, store.snapshot(), 10.0)
    return [fact for fact in facts if fact.session_id == session]


def _restored(facts: list[Fact], session: str = "sess-1") -> Store:
    """
    A fresh store handed the log of ``facts``: the next process's view.
    """
    clock = boardlog.Clock(wall=500.0, monotonic=500.0)
    board = boardlog.restore(fact.on_the_wall(clock) for fact in facts)
    fresh = Store()
    fresh.apply(BoardRestored(session, board, clock), now=clock.monotonic)
    return fresh


def test_a_decision_withdrawn_by_a_stop_is_logged_as_the_stop_and_restores_as_one() -> None:
    store = Store()
    _team(store)
    dev = ("sess-1", "agent-dev")
    facts = _logged(
        store,
        [
            DecisionRaised(node_id=dev, decision=_decision(dev), at=1.0),
            DecisionWithdrawn(BUS_LEAD, _DQ, "r", 2.0, stop_reason="wrong base"),
        ],
    )

    assert facts[-1].record == boardlog.Retracted(2.0, _DQ, "wrong base")
    restored = _restored(facts).snapshot().decisions[_DQ]
    assert isinstance(restored.outcome, Withdrawn)
    assert restored.outcome.stop_reason == "wrong base"


def test_the_stores_stop_mark_survives_the_log_and_still_refuses_the_stopped_agent() -> None:
    """
    The gate's journal is the first line after a restart; this is the second. The
    lead's stop release is logged with its note, and a store that only read the
    log refuses the stopped agent's claim and its completion as a stopped
    agent's.
    """
    store = Store()
    _team(store)
    dev = ("sess-1", "agent-dev")
    note = "the base was wrong -- builder: files its calls were allowed to write: a.py"
    facts = _logged(
        store,
        [
            TaskDeclared(Task(id="t1", title="do t1"), node_id=BUS_LEAD),
            TaskClaimRequested(dev, request_id="k", task_id="t1"),
            TaskReleased(BUS_LEAD, "t1", request_id="r", at=5.0, stop_note=note),
        ],
    )

    fresh = _restored(facts)
    task = fresh.snapshot().tasks["t1"]
    assert [(mark.holder, mark.note) for mark in task.stopped] == [(dev, note)]
    (claim,) = fresh.apply(TaskClaimRequested(dev, request_id="late", task_id="t1"))
    assert isinstance(claim, ClaimSettled) and claim.refusal is ClaimRefusal.STOPPED_BY_LEAD
    refusal = _settled(fresh, TaskCompleted(dev, "t1", at=6.0, request_id="c", result="x"))
    assert refusal is TaskRefusal.STOPPED_BY_LEAD


def test_a_pure_apply_of_a_stop_withdrawal_names_the_reason_on_the_outcome() -> None:
    store = Store()
    _team(store)
    dev = ("sess-1", "agent-dev")
    _asks(store, dev)
    after, _ = _apply(
        store.snapshot(), CommandWithdrawn(BUS_LEAD, _CMD, None, 2.0, stop_reason="why"), 2.0
    )
    end = after.commands[_CMD].end
    assert end is not None and end.outcome == CommandTakenBack(stop_reason="why")


def test_a_command_withdrawn_by_a_stop_is_written_and_read_back_as_the_stop(
    tmp_path: Path,
) -> None:
    """
    The command file is what restores a command after a restart
    (``commandfile.restore``), so the stop's reason is on disk; a file written
    before the key reads as the asker's own withdrawal, which is what it was.
    """
    from pptmstr import commandfile
    from pptmstr.command import End

    asked = Command(
        id=_CMD, asker=("sess-1", "agent-dev"), asked="make", reason="r", expects="e", asked_at=1.0
    )
    stopped = dataclasses.replace(asked, end=End(CommandTakenBack("the base was wrong"), at=2.0))
    assert not isinstance(commandfile.write_request(stopped, tmp_path), commandfile.Unwritten)
    assert not isinstance(commandfile.write_end(stopped, tmp_path), commandfile.Unwritten)

    read = commandfile.read_command("sess-1", _CMD, tmp_path)
    assert isinstance(read, Command) and read.end is not None
    assert read.end.outcome == CommandTakenBack("the base was wrong")

    end_file = tmp_path / "sess-1" / "commands" / _CMD / "end.json"
    held = json.loads(end_file.read_text())
    assert held["outcome"] == {"kind": "withdrawn", "stop_reason": "the base was wrong"}
    held["outcome"] = {"kind": "withdrawn"}
    end_file.write_text(json.dumps(held))
    older = commandfile.read_command("sess-1", _CMD, tmp_path)
    assert isinstance(older, Command) and older.end is not None
    assert older.end.outcome == CommandTakenBack(None)


def test_every_surface_of_a_stop_withdrawal_says_it_was_the_stop_and_gives_the_reason() -> None:
    """
    The record carries the reason; these are the places it is read from, in the
    operator's panes and in the lead's ``read_commands``. Each says the lead's
    stop withdrew it and quotes the reason, and none says the asker withdrew it.
    """
    from pptmstr.command import End
    from pptmstr.commandbus import commands_text
    from pptmstr.ui import command_view, decision_view, detail

    dev = ("sess-1", "agent-dev")
    reason = "the base was wrong"
    decision = dataclasses.replace(_decision(dev), outcome=Withdrawn(at=40.0, stop_reason=reason))
    command = Command(
        id=_CMD,
        asker=dev,
        asked="make",
        reason="r",
        expects="e",
        asked_at=1.0,
        end=End(CommandTakenBack(reason), at=40.0),
    )

    shown = {
        "decision card": decision_view.outcome_label(decision, 100.0),
        "detail thread": detail.thread_decision_line(decision, 100.0),
        "command row": command_view.row_state(command, 100.0).text,
        "read_commands": commands_text(
            (command,), _CMD, 100.0, BUS_LEAD, lambda node: "builder", lambda c: None
        ),
    }

    for surface, text in shown.items():
        assert "stop" in text, surface
        assert "by its asker" not in text and "builder withdrew it" not in text, surface
    for surface in ("decision card", "command row", "read_commands"):
        assert reason in shown[surface], surface


def test_an_asker_s_own_withdrawal_is_still_worded_as_its_own() -> None:
    from pptmstr.ui import decision_view

    decision = dataclasses.replace(_decision(("sess-1", "agent-dev")), outcome=Withdrawn(at=40.0))

    assert decision_view.outcome_label(decision, 100.0) == (
        "withdrawn by its asker 1m00s ago, with no answer"
    )


@pytest.mark.parametrize("ends", ["complete", "release"])
def test_a_stopped_agent_holding_a_task_its_stop_marked_cannot_end_it(ends: str) -> None:
    """
    The store's second line, behind the refused re-claim: a stopped agent found
    holding a task its stop marked -- by any route the claim's refusal did not
    see -- is still refused its completion and its release as a stopped agent's.
    """
    store = _board(("t1", DEV))
    assert _stop_release(store, "t1") is None
    snap = store.snapshot()
    held = dataclasses.replace(
        snap.tasks["t1"], state=TaskState.CLAIMED, claimed_by=DEV, claimed_version=1
    )
    snap = dataclasses.replace(snap, tasks={**snap.tasks, "t1": held})

    intent: Intent = (
        TaskCompleted(DEV, "t1", at=6.0, request_id="c", result="mine")
        if ends == "complete"
        else TaskReleased(DEV, "t1", request_id="r", at=6.0)
    )
    after, (effect,) = _apply(snap, intent, 6.0)

    assert isinstance(effect, TaskWriteSettled) and effect.refusal is TaskRefusal.STOPPED_BY_LEAD
    assert after.tasks["t1"] == held
