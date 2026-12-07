"""
A lead's stop of its sub-agents: the gate refuses a stopped agent on every rung,
the stop outlasts a wake, it reaches what the agent started, and the report says
what each agent had written.

Each test drives the real ``_pre_tool_use`` and ``_subagent_start``/``_subagent_stop``
hooks. The one thing a stop must never be is widenable, so the rung is a parameter of
the gate tests and not a fixture default.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from pptmstr.bridge import Bridge, Decision
from pptmstr.bus import qualified
from pptmstr.driver import AgentSession, StopReport
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, AgentResumed, AgentSpawned
from pptmstr.model import AgentState


def _hook(event: str, agent_id: str, agent_type: str = "builder") -> Any:
    return {
        "hook_event_name": event,
        "agent_id": agent_id,
        "agent_type": agent_type,
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }


def _call(tool_name: str, tool_input: dict, agent_id: str | None, call_id: str = "tu-1") -> Any:
    data: dict = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": call_id,
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }
    if agent_id is not None:
        data["agent_id"] = agent_id
    return data


async def _gate(
    session: AgentSession, tool_name: str, tool_input: dict, agent_id: str | None
) -> str:
    out = await session._pre_tool_use(_call(tool_name, tool_input, agent_id), None, None)
    return str(out["hookSpecificOutput"]["permissionDecision"])  # type: ignore[typeddict-item]


async def _start(session: AgentSession, agent_id: str, agent_type: str = "builder") -> None:
    await session._subagent_start(_hook("SubagentStart", agent_id, agent_type), None, None)


def _session(tmp_path: Path, policy: Policy, bridge: Bridge | None = None) -> AgentSession:
    return AgentSession(
        bridge or Bridge(),
        task="lead",
        policy=policy,
        interactive=True,
        cwd=str(tmp_path),
    )


def _finished(bridge: Bridge) -> list[AgentFinished]:
    return [i for i in bridge.drain() if isinstance(i, AgentFinished)]


TOOLS: list[tuple[str, dict]] = [
    ("Read", {"file_path": "/tmp/x"}),
    ("Write", {"file_path": "inside.txt", "content": "x"}),
    ("Bash", {"command": "ls"}),
    ("Agent", {"subagent_type": "builder", "prompt": "p"}),
    (qualified("claim_task"), {}),
    (qualified("read_inbox"), {}),
]


@pytest.mark.parametrize("policy", list(Policy))
def test_a_stopped_agent_is_refused_every_tool_on_every_rung(
    tmp_path: Path, policy: Policy
) -> None:
    """
    The property a stop exists for. The control is the same call from an agent
    nobody stopped, on the most permissive rung: without it a gate that refused
    everything would pass this.
    """
    session = _session(tmp_path, policy)

    async def scenario() -> tuple[list[str], str]:
        await _start(session, "a-1")
        await _start(session, "a-2", "reviewer")
        report = session.stop_subagents("builder", "the design was wrong")
        assert [a.agent_id for a in report.stopped] == ["a-1"]
        stopped = [await _gate(session, name, args, "a-1") for name, args in TOOLS]
        return stopped, await _gate(session, "Read", {"file_path": "/tmp/x"}, "a-2")

    stopped, bystander = asyncio.run(scenario())

    assert stopped == ["deny"] * len(TOOLS)
    # Only under a rung that releases Read does the bystander prove the gate is not
    # simply refusing everything; the others may park or deny it for their own reasons.
    if policy is Policy.AUTONOMOUS:
        assert bystander == "allow"


def test_the_refusal_tells_the_agent_to_stop_with_no_wrap_up_of_its_own(tmp_path: Path) -> None:
    """
    The operator's rule (decision 5): the stopped agent's next action is refused at
    once and it gets no wrap-up window; "please wrap up" is for the processes it
    left running, which the CLI is asked to end.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> Any:
        await _start(session, "a-1")
        session.stop_subagents("builder", "the design was wrong")
        return await session._pre_tool_use(
            _call("Read", {"file_path": "/tmp/x"}, "a-1"), None, None
        )

    reason = asyncio.run(scenario())["hookSpecificOutput"]["permissionDecisionReason"]

    assert "the design was wrong" in reason
    assert "end your turn now" in reason
    assert "report" not in reason


def test_the_lead_is_never_stopped_by_a_stop(tmp_path: Path) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> tuple[str, StopReport]:
        await _start(session, "a-1")
        report = session.stop_subagents("all", "enough")
        return await _gate(session, "Read", {"file_path": "/tmp/x"}, None), report

    lead_call, report = asyncio.run(scenario())

    assert lead_call == "allow"
    assert [a.agent_id for a in report.stopped] == ["a-1"]
    refused = session.stop_subagents("lead", "no")
    assert refused.stopped == () and "lead" in refused.refused[0]


def test_a_stop_survives_a_sibling_waking_the_agent(tmp_path: Path) -> None:
    """
    A SendMessage restarts a finished sub-agent under the id it had (§2.3), which is a
    second SubagentStart. The wake must neither lift the stop nor show the agent as
    running again, and the end it then reaches is CANCELLED and not an answer.
    """
    bridge = Bridge()
    session = _session(tmp_path, Policy.AUTONOMOUS, bridge)

    async def scenario() -> str:
        await _start(session, "a-1")
        session.stop_subagents("builder", "stop")
        await session._subagent_stop(_hook("SubagentStop", "a-1"), None, None)
        bridge.drain()
        await _start(session, "a-1")
        return await _gate(session, "Read", {"file_path": "/tmp/x"}, "a-1")

    assert asyncio.run(scenario()) == "deny"
    woken = bridge.drain()
    assert not any(isinstance(i, AgentResumed) for i in woken)
    assert "a-1" not in session._live_subagents

    asyncio.run(session._subagent_stop(_hook("SubagentStop", "a-1"), None, None))
    assert [f.state for f in _finished(bridge)] == [AgentState.CANCELLED]


def test_a_stop_ends_a_running_agent_cancelled_once(tmp_path: Path) -> None:
    bridge = Bridge()
    session = _session(tmp_path, Policy.AUTONOMOUS, bridge)

    async def scenario() -> None:
        await _start(session, "a-1")

    asyncio.run(scenario())
    bridge.drain()
    session.stop_subagents("builder", "stop")

    (finished,) = _finished(bridge)
    assert finished.node_id == (session.session_id, "a-1")
    assert finished.state is AgentState.CANCELLED
    assert "a-1" not in session._live_subagents


def test_a_stop_reaches_what_the_stopped_agent_started(tmp_path: Path) -> None:
    """
    The start hook names no parent, so the child is attributed from the Agent call the
    gate allowed for the parent. A child that starts after the stop, from a call
    allowed just before it, is stopped on arrival.
    """
    bridge = Bridge()
    session = _session(tmp_path, Policy.AUTONOMOUS, bridge)

    async def before_the_stop() -> None:
        await _start(session, "a-parent", "builder")
        assert (
            await _gate(session, "Agent", {"subagent_type": "helper", "prompt": "p"}, "a-parent")
            == "allow"
        )
        await _start(session, "a-child", "helper")
        assert (
            await _gate(session, "Agent", {"subagent_type": "grand", "prompt": "p"}, "a-child")
            == "allow"
        )
        await _start(session, "a-grandchild", "grand")

    asyncio.run(before_the_stop())
    assert session._spawned_by == {"a-child": "a-parent", "a-grandchild": "a-child"}
    bridge.drain()

    report = session.stop_subagents("builder", "stop")

    assert {a.agent_id: a.via for a in report.stopped} == {
        "a-parent": "selected",
        "a-child": "spawned by a stopped agent",
        "a-grandchild": "spawned by a stopped agent",
    }
    assert {f.node_id[1] for f in _finished(bridge)} == {"a-parent", "a-child", "a-grandchild"}

    async def after_the_stop() -> list[str]:
        return [
            await _gate(session, "Read", {"file_path": "/tmp/x"}, "a-child"),
            await _gate(session, "Read", {"file_path": "/tmp/x"}, "a-grandchild"),
        ]

    assert asyncio.run(after_the_stop()) == ["deny", "deny"]


def test_a_child_that_starts_after_its_parent_was_stopped_is_stopped_on_arrival(
    tmp_path: Path,
) -> None:
    bridge = Bridge()
    session = _session(tmp_path, Policy.AUTONOMOUS, bridge)

    async def scenario() -> str:
        await _start(session, "a-parent", "builder")
        await _gate(session, "Agent", {"subagent_type": "helper", "prompt": "p"}, "a-parent")
        session.stop_subagents("builder", "stop")
        bridge.drain()
        await _start(session, "a-late", "helper")
        return await _gate(session, "Read", {"file_path": "/tmp/x"}, "a-late")

    assert asyncio.run(scenario()) == "deny"
    intents = bridge.drain()
    assert any(isinstance(i, AgentSpawned) for i in intents)
    assert [f.state for f in intents if isinstance(f, AgentFinished)] == [AgentState.CANCELLED]
    assert "a-late" not in session._live_subagents


def test_an_agent_started_by_the_root_is_not_taken_for_a_stopped_agents_child(
    tmp_path: Path,
) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> None:
        await _start(session, "a-1", "builder")
        await _start(session, "a-2", "reviewer")

    asyncio.run(scenario())
    session.stop_subagents("builder", "stop")

    assert session._spawned_by == {}
    assert not session._is_stopped("a-2")


def test_the_report_lists_what_each_agents_allowed_writes_named(tmp_path: Path) -> None:
    """
    Recorded when the gate allows a write tool, so a write it refused (outside the
    region) is not listed, and a path is listed once however often it was written.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)
    outside = str(tmp_path.parent / "elsewhere.txt")

    async def scenario() -> list[str]:
        await _start(session, "a-1")
        await _start(session, "a-2", "reviewer")
        return [
            await _gate(session, "Write", {"file_path": "one.txt", "content": "x"}, "a-1"),
            await _gate(session, "Edit", {"file_path": "one.txt"}, "a-1"),
            await _gate(session, "Write", {"file_path": "two.txt", "content": "x"}, "a-1"),
            await _gate(session, "Write", {"file_path": outside, "content": "x"}, "a-1"),
            await _gate(session, "Write", {"file_path": "other.txt", "content": "x"}, "a-2"),
            await _gate(session, "Read", {"file_path": "read.txt"}, "a-1"),
        ]

    decisions = asyncio.run(scenario())
    report = session.stop_subagents("all", "stop")

    assert decisions == ["allow", "allow", "allow", "deny", "allow", "allow"]
    wrote = {a.agent_id: a.wrote for a in report.stopped}
    assert wrote == {"a-1": ("one.txt", "two.txt"), "a-2": ("other.txt",)}


def test_an_approval_that_arrives_after_the_stop_does_not_run_the_call(tmp_path: Path) -> None:
    """
    A call parked for the operator before the stop was past the gate's check when the
    stop landed. Approving it afterwards must not run it.
    """
    bridge = Bridge()
    bridge.start()
    try:
        session = _session(tmp_path, Policy.STRICT, bridge)

        async def scenario() -> str:
            await _start(session, "a-1")
            call = asyncio.create_task(_gate(session, "Bash", {"command": "ls"}, "a-1"))
            for _ in range(200):
                await asyncio.sleep(0.005)
                if bridge.parked_count:
                    break
            assert bridge.parked_count == 1
            (pending,) = [i for i in bridge.drain() if hasattr(i, "pending")]
            session.stop_subagents("builder", "stop")
            bridge.resolve(pending.pending.id, Decision(approved=True))
            return await call

        decision = asyncio.run_coroutine_threadsafe(scenario(), bridge.loop).result(timeout=10)
    finally:
        bridge.stop()

    assert decision == "deny"


def test_selectors(tmp_path: Path) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> None:
        await _start(session, "a-1", "builder")
        await _start(session, "a-2", "builder")
        await _start(session, "a-3", "reviewer")

    asyncio.run(scenario())
    assert sorted(session._roles) == ["builder", "builder-2", "reviewer"]

    one = session.stop_subagents("builder-2", "r")
    assert [a.address for a in one.stopped] == ["builder-2"]
    # Already stopped: refused as a duplicate, with the reason it was stopped for.
    again = session.stop_subagents("builder-2", "other")
    assert again.stopped == () and "already stopped: r" in again.refused[0]
    # A role covers its other members and reports the stopped one as refused.
    role = session.stop_subagents("role:builder", "r2")
    assert [a.address for a in role.stopped] == ["builder"]
    assert len(role.refused) == 1
    # Nothing matched is said, not silently empty.
    missing = session.stop_subagents("nobody", "r")
    assert missing.stopped == () and missing.refused
    assert session._stopped == {"a-1": "r2", "a-2": "r"}
    assert not session._is_stopped("a-3")


def test_unwiring_the_gate_check_is_caught(tmp_path: Path, monkeypatch) -> None:
    """
    The wiring, not only the unit: a gate that never asks ``_is_stopped`` leaves every
    ``_is_stopped`` test above passing, and this is the one that fails.
    """
    session = _session(tmp_path, Policy.AUTONOMOUS)

    async def scenario() -> str:
        await _start(session, "a-1")
        session.stop_subagents("builder", "stop")
        return await _gate(session, "Read", {"file_path": "/tmp/x"}, "a-1")

    assert asyncio.run(scenario()) == "deny"

    from pptmstr import driver as driver_mod

    monkeypatch.setattr(driver_mod.AgentSession, "_is_stopped", lambda self, agent_id: False)
    assert asyncio.run(_gate(session, "Read", {"file_path": "/tmp/x"}, "a-1")) == "allow"
