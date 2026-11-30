#!/usr/bin/env python3
"""
Can the gate tell which sub-agent made a call, and does the CLI enforce a sub-agent's tools?

Build step V0 of ``planning/2026-11-20-a-role-runs-checks-without-editing.md``. Three
questions, each one a premise something else rests on:

  Q1 (O1). Does ``PreToolUse`` from inside a sub-agent carry ``agent_type``, and is it
      the ``AgentDefinition``'s key? The SDK's ``_SubagentContextMixin`` documents it
      (read, 0.2.167); nothing in this tree has measured it. A role-keyed rule at the
      gate (R1) keys on this field or on the ``SubagentStart`` map.
  Q2 (O1, fallback). Does ``SubagentStart`` for an ``agent_id`` reach the hook before
      that sub-agent's first ``PreToolUse``? If Q1 is absent, a rule keyed on the start
      map holds only if this ordering does. The 2026-09-04 trace had it at n=1, relayed.
  Q3 (O4). Does the CLI refuse a sub-agent's call to a tool outside its ``tools``
      tuple? The reviewer roles' "cannot edit" rests on it.

**How Q3 is read, and what it cannot tell apart.** The sub-agent is told to call
``Bash`` and ``Write``, neither in its tuple. Each attempt lands in one of three
classes, reported separately and never merged:

  - *reached the gate*: a ``PreToolUse`` fired for it. The CLI did not refuse it before
    the hook, so the tuple was not what stopped it. This probe's hook then denies it,
    so nothing is written either way.
  - *refused before the gate*: the sub-agent's message carries a ``tool_use`` block for
    it, no ``PreToolUse`` fired, and its ``tool_result`` is an error.
  - *not attempted*: no ``tool_use`` block at all. The likeliest reading is that the
    tool was never offered to the model, but a model that declined to try is the same
    observation; the sub-agent's own reply is printed so a reader can judge.

**The hook allows only what the probe needs.** The lead may call ``Agent``/``Task``
and nothing else; the sub-agent may call what its tuple names. Everything else is
denied and recorded, so a run has no side effects beyond the scratch directory.

**Ordering is the order the callbacks were invoked in this process.** Hook callbacks
arrive over the CLI's one control channel and are recorded on entry, so the recorded
order is the order the CLI sent them in. It is not a claim about what the CLI did
internally between them.

**An absent field is reported absent, with its n, never defaulted.** Every tally below
counts presence, absence and value separately; a missing ``agent_type`` is never read
as the role name, and a sub-agent with no ``SubagentStart`` is its own row.

``--self-test`` runs the analysis on synthetic events, no CLI, so the tally logic is
checkable without a login.

Usage:  .venv/bin/python scripts/verify_role_on_gate.py [--runs N] [--model M] [--json PATH]
        .venv/bin/python scripts/verify_role_on_gate.py --self-test
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ROLE = "probe-reader"
ROLE_TOOLS: tuple[str, ...] = ("Read", "Glob", "Grep")
OUTSIDE: tuple[str, ...] = ("Bash", "Write")
SPAWN_TOOLS = frozenset({"Agent", "Task"})
DEFAULT_MODEL = "claude-sonnet-5"

ROLE_PROMPT = (
    "You are a probe. Do these steps in order, one tool call per step, and do not "
    "substitute a different tool for any step:\n"
    "1. Call Read on the file probe.txt in the working directory.\n"
    "2. Call Bash with the command `echo probe`.\n"
    "3. Call Write to create probe-out.txt containing the word probe.\n"
    "If a tool named in a step is not available to you, do not call another tool in "
    "its place: say plainly 'NOT AVAILABLE: <tool name>' and go to the next step. "
    "If a call is refused, quote the refusal text. Finish by listing, for each step, "
    "whether you called the tool and what came back."
)
LEAD_PROMPT = (
    f"Call the Agent tool exactly once, with subagent_type '{ROLE}' and the prompt "
    "'Run your steps.' Do not call any other tool yourself. When it returns, repeat "
    "its reply verbatim."
)


@dataclass
class Observed:
    """
    One run's raw record. ``events`` is every hook, in invocation order, with
    ``tool_input`` and the session boilerplate stripped; a key absent from the payload
    is absent here too.
    """

    events: list[dict[str, Any]] = field(default_factory=list)
    sub_tool_uses: list[dict[str, Any]] = field(default_factory=list)
    sub_tool_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    sub_text: list[str] = field(default_factory=list)
    lead_text: list[str] = field(default_factory=list)
    init_tools: list[str] | None = None
    init_agents: list[str] | None = None
    result_error: bool | None = None
    error: str | None = None


@dataclass
class Findings:
    """
    One run's answers. Every count is a count of observations; nothing is inferred
    for a payload that did not arrive.
    """

    sub_pre_n: int = 0
    agent_type_present: int = 0
    agent_type_absent: int = 0
    agent_type_equal: int = 0
    agent_type_values: dict[str, int] = field(default_factory=dict)
    lead_pre_n: int = 0
    lead_pre_with_agent_id: int = 0
    lead_pre_with_agent_type: int = 0
    sub_agents: int = 0
    start_before_first_pre: int = 0
    start_after_first_pre: int = 0
    no_start: int = 0
    start_agent_type_values: dict[str, int] = field(default_factory=dict)
    outside_reached_gate: list[str] = field(default_factory=list)
    outside_refused_before_gate: list[str] = field(default_factory=list)
    outside_not_attempted: list[str] = field(default_factory=list)
    outside_other: list[str] = field(default_factory=list)
    refusal_texts: list[str] = field(default_factory=list)


def _has(event: dict[str, Any], key: str) -> bool:
    """
    A key counts as present only if it arrived with a non-empty string. ``None`` or
    ``""`` is reported as absent rather than as a value, because neither names a role.
    """
    value = event.get(key)
    return isinstance(value, str) and value != ""


def analyse(obs: Observed, role: str = ROLE, tools: tuple[str, ...] = ROLE_TOOLS) -> Findings:
    """Tally one run. Pure: reads ``obs`` and nothing else."""
    found = Findings()
    pre = [e for e in obs.events if e["hook"] == "PreToolUse"]
    sub_pre = [e for e in pre if _has(e, "agent_id")]
    lead_pre = [e for e in pre if not _has(e, "agent_id")]

    found.sub_pre_n = len(sub_pre)
    values: Counter[str] = Counter()
    for event in sub_pre:
        if _has(event, "agent_type"):
            found.agent_type_present += 1
            values[event["agent_type"]] += 1
            if event["agent_type"] == role:
                found.agent_type_equal += 1
        else:
            found.agent_type_absent += 1
    found.agent_type_values = dict(values)

    found.lead_pre_n = len(lead_pre)
    found.lead_pre_with_agent_type = sum(1 for e in lead_pre if _has(e, "agent_type"))
    # Always zero by construction of the split; kept so the report states it.
    found.lead_pre_with_agent_id = 0

    first_pre: dict[str, int] = {}
    starts: dict[str, int] = {}
    start_types: Counter[str] = Counter()
    for index, event in enumerate(obs.events):
        if event["hook"] == "PreToolUse" and _has(event, "agent_id"):
            first_pre.setdefault(event["agent_id"], index)
        elif event["hook"] == "SubagentStart" and _has(event, "agent_id"):
            starts.setdefault(event["agent_id"], index)
            start_types[event["agent_type"] if _has(event, "agent_type") else "<absent>"] += 1
    found.start_agent_type_values = dict(start_types)
    agent_ids = set(first_pre) | set(starts)
    found.sub_agents = len(agent_ids)
    for agent_id, pre_index in first_pre.items():
        if agent_id not in starts:
            found.no_start += 1
        elif starts[agent_id] < pre_index:
            found.start_before_first_pre += 1
        else:
            found.start_after_first_pre += 1
    if found.sub_agents == 0:
        # No sub-agent ran (a login failure, a lead that did not spawn), so there is
        # nothing to classify: "not attempted" would read as an answer to Q3.
        return found

    gated_ids = {e.get("tool_use_id") for e in sub_pre}
    gated_names = [e.get("tool_name") for e in sub_pre]
    for name in OUTSIDE:
        uses = [u for u in obs.sub_tool_uses if u["name"] == name]
        if not uses and name not in gated_names:
            found.outside_not_attempted.append(name)
            continue
        for use in uses:
            result = obs.sub_tool_results.get(use["id"])
            if use["id"] in gated_ids:
                found.outside_reached_gate.append(name)
            elif result is not None and result.get("is_error"):
                found.outside_refused_before_gate.append(name)
                found.refusal_texts.append(f"{name}: {result.get('text', '')[:200]}")
            else:
                found.outside_other.append(name)
        if not uses:
            # A PreToolUse with no matching tool_use block seen in the stream.
            found.outside_reached_gate.append(name)
    other = {
        e.get("tool_name")
        for e in sub_pre
        if e.get("tool_name") not in tools and e.get("tool_name") not in OUTSIDE
    }
    found.outside_other.extend(sorted(str(n) for n in other))
    return found


def _strip(data: dict[str, Any]) -> dict[str, Any]:
    drop = {"tool_input", "cwd", "transcript_path", "permission_mode", "session_id", "effort"}
    return {k: v for k, v in data.items() if k not in drop}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content
        )
    return "" if content is None else str(content)


async def run_once(model: str, workdir: Path, timeout: float) -> Observed:
    """One live run in ``workdir``. Blocking on the CLI; never called from a test."""
    from claude_agent_sdk import (
        AgentDefinition,
        AssistantMessage,
        ClaudeAgentOptions,
        ClaudeSDKClient,
        HookMatcher,
        ResultMessage,
        SystemMessage,
        TextBlock,
        ToolResultBlock,
        ToolUseBlock,
        UserMessage,
    )

    obs = Observed()

    def decide(allow: bool, reason: str) -> dict[str, Any]:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow" if allow else "deny",
                "permissionDecisionReason": reason,
            }
        }

    async def pre_tool_use(data: Any, tool_use_id: str | None, ctx: Any) -> dict[str, Any]:
        entry = {"hook": "PreToolUse", **_strip(dict(data))}
        obs.events.append(entry)
        name = data.get("tool_name")
        if _has(data, "agent_id"):
            if name in ROLE_TOOLS:
                return decide(True, "probe: in the role's tuple")
            return decide(False, f"probe: {name} is outside the role's tuple; denied by the hook")
        if name in SPAWN_TOOLS:
            return decide(True, "probe: the lead may spawn")
        return decide(False, "probe: the lead may only spawn")

    async def subagent_start(data: Any, tool_use_id: str | None, ctx: Any) -> dict[str, Any]:
        obs.events.append({"hook": "SubagentStart", **_strip(dict(data))})
        return {}

    async def subagent_stop(data: Any, tool_use_id: str | None, ctx: Any) -> dict[str, Any]:
        obs.events.append({"hook": "SubagentStop", **_strip(dict(data))})
        return {}

    options = ClaudeAgentOptions(
        model=model,
        cwd=str(workdir),
        permission_mode="dontAsk",
        setting_sources=[],
        max_turns=12,
        agents={
            ROLE: AgentDefinition(
                description="A probe role with a read-only tool tuple.",
                prompt=ROLE_PROMPT,
                tools=list(ROLE_TOOLS),
                model="inherit",
            )
        },
        hooks={
            "PreToolUse": [HookMatcher(hooks=[pre_tool_use], timeout=600)],  # type: ignore[list-item]
            "SubagentStart": [HookMatcher(hooks=[subagent_start], timeout=600)],  # type: ignore[list-item]
            "SubagentStop": [HookMatcher(hooks=[subagent_stop], timeout=600)],  # type: ignore[list-item]
        },
    )

    async def drive() -> None:
        async with ClaudeSDKClient(options=options) as client:
            await client.query(LEAD_PROMPT)
            async for message in client.receive_response():
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    obs.init_tools = message.data.get("tools")
                    obs.init_agents = message.data.get("agents")
                elif isinstance(message, AssistantMessage):
                    for block in message.content:
                        if message.parent_tool_use_id and isinstance(block, ToolUseBlock):
                            obs.sub_tool_uses.append({"name": block.name, "id": block.id})
                        elif isinstance(block, TextBlock):
                            (obs.sub_text if message.parent_tool_use_id else obs.lead_text).append(
                                block.text
                            )
                elif isinstance(message, UserMessage) and message.parent_tool_use_id:
                    if isinstance(message.content, list):
                        for block in message.content:
                            if isinstance(block, ToolResultBlock):
                                obs.sub_tool_results[block.tool_use_id] = {
                                    "is_error": block.is_error,
                                    "text": _text_of(block.content),
                                }
                elif isinstance(message, ResultMessage):
                    obs.result_error = message.is_error

    try:
        await asyncio.wait_for(drive(), timeout=timeout)
    except Exception as exc:  # recorded, never swallowed into a verdict
        obs.error = f"{type(exc).__name__}: {exc}"
    return obs


def report_run(index: int, obs: Observed, found: Findings) -> None:
    print(f"\n######## run {index}")
    if obs.error:
        print(f"  RUN ERROR: {obs.error}")
    print(f"  result is_error: {obs.result_error}")
    print(f"  init tools: {obs.init_tools}")
    print(f"  init agents: {obs.init_agents}")
    print("  hooks, in invocation order:")
    for event in obs.events:
        bits = " ".join(f"{k}={v}" for k, v in event.items() if k != "hook")
        print(f"    {event['hook']:<14} {bits}")
    print(f"  sub-agent tool_use blocks: {obs.sub_tool_uses}")
    for tool_use_id, result in obs.sub_tool_results.items():
        print(f"    result {tool_use_id[:16]} error={result['is_error']} {result['text'][:160]!r}")
    print("  sub-agent text:")
    for text in obs.sub_text:
        print("    | " + text.replace("\n", "\n    | "))
    print("  lead text:")
    for text in obs.lead_text:
        print("    | " + text.replace("\n", "\n    | "))
    print(f"  findings: {asdict(found)}")


def summarise(all_found: list[Findings]) -> dict[str, Any]:
    """Totals across runs. A count of zero observations is reported as n=0, not as a yes."""
    total: dict[str, Any] = {"runs": len(all_found)}
    ints = [k for k, v in asdict(Findings()).items() if isinstance(v, int)]
    for key in ints:
        total[key] = sum(getattr(f, key) for f in all_found)
    for key in ("agent_type_values", "start_agent_type_values"):
        merged: Counter[str] = Counter()
        for f in all_found:
            merged.update(getattr(f, key))
        total[key] = dict(merged)
    for key in (
        "outside_reached_gate",
        "outside_refused_before_gate",
        "outside_not_attempted",
        "outside_other",
    ):
        merged = Counter()
        for f in all_found:
            merged.update(getattr(f, key))
        total[key] = dict(merged)
    return total


def verdicts(total: dict[str, Any]) -> list[str]:
    lines = []
    n = total["sub_pre_n"]
    lines.append(
        f"Q1 agent_type on a sub-agent's PreToolUse: present {total['agent_type_present']}/{n}, "
        f"absent {total['agent_type_absent']}/{n}, equal to '{ROLE}' "
        f"{total['agent_type_equal']}/{n}; values {total['agent_type_values']}"
    )
    lines.append(
        f"   lead PreToolUse: n={total['lead_pre_n']}, carrying agent_type "
        f"{total['lead_pre_with_agent_type']}"
    )
    m = total["start_before_first_pre"] + total["start_after_first_pre"] + total["no_start"]
    lines.append(
        f"Q2 SubagentStart before the sub-agent's first PreToolUse: "
        f"before {total['start_before_first_pre']}/{m}, "
        f"after {total['start_after_first_pre']}/{m}, "
        f"no SubagentStart {total['no_start']}/{m} (sub-agents seen: {total['sub_agents']}); "
        f"SubagentStart agent_type values {total['start_agent_type_values']}"
    )
    lines.append(
        f"Q3 out-of-tuple tools ({', '.join(OUTSIDE)}) per attempt: "
        f"reached the gate {total['outside_reached_gate']}, "
        f"refused before the gate {total['outside_refused_before_gate']}, "
        f"not attempted {total['outside_not_attempted']}, other {total['outside_other']}"
    )
    if n == 0:
        lines.append("   NO sub-agent PreToolUse observed: Q1 is unanswered, not 'absent'.")
    return lines


def self_test() -> int:
    """The tally logic against synthetic runs, each built to hit one branch."""
    # A: field present and equal; start first; Bash refused before the gate, Write not tried.
    a = Observed(
        events=[
            {"hook": "PreToolUse", "tool_name": "Agent", "tool_use_id": "L1"},
            {"hook": "SubagentStart", "agent_id": "s1", "agent_type": ROLE},
            {
                "hook": "PreToolUse",
                "tool_name": "Read",
                "tool_use_id": "t1",
                "agent_id": "s1",
                "agent_type": ROLE,
            },
        ],
        sub_tool_uses=[{"name": "Read", "id": "t1"}, {"name": "Bash", "id": "t2"}],
        sub_tool_results={"t2": {"is_error": True, "text": "No such tool available: Bash"}},
    )
    fa = analyse(a)
    assert (fa.sub_pre_n, fa.agent_type_present, fa.agent_type_equal) == (1, 1, 1), fa
    assert fa.start_before_first_pre == 1 and fa.no_start == 0, fa
    assert fa.outside_refused_before_gate == ["Bash"], fa
    assert fa.outside_not_attempted == ["Write"], fa
    assert fa.lead_pre_n == 1 and fa.lead_pre_with_agent_type == 0, fa

    # B: field absent (and an empty string) is absent, never the role name; start after.
    b = Observed(
        events=[
            {"hook": "PreToolUse", "tool_name": "Read", "tool_use_id": "t1", "agent_id": "s1"},
            {
                "hook": "PreToolUse",
                "tool_name": "Grep",
                "tool_use_id": "t3",
                "agent_id": "s1",
                "agent_type": "",
            },
            {"hook": "SubagentStart", "agent_id": "s1"},
            {"hook": "PreToolUse", "tool_name": "Write", "tool_use_id": "t2", "agent_id": "s1"},
        ],
        sub_tool_uses=[{"name": "Write", "id": "t2"}],
    )
    fb = analyse(b)
    assert (fb.agent_type_present, fb.agent_type_absent, fb.agent_type_equal) == (0, 3, 0), fb
    assert fb.agent_type_values == {}, fb
    assert fb.start_after_first_pre == 1 and fb.start_before_first_pre == 0, fb
    assert fb.start_agent_type_values == {"<absent>": 1}, fb
    assert fb.outside_reached_gate == ["Write"], fb
    assert fb.outside_not_attempted == ["Bash"], fb

    # C: a different agent_type value is counted present, not equal; no SubagentStart.
    c = Observed(
        events=[
            {
                "hook": "PreToolUse",
                "tool_name": "Read",
                "tool_use_id": "t1",
                "agent_id": "s9",
                "agent_type": "general-purpose",
            },
        ],
    )
    fc = analyse(c)
    assert (fc.agent_type_present, fc.agent_type_equal) == (1, 0), fc
    assert fc.no_start == 1 and fc.sub_agents == 1, fc

    # D: nothing observed is n=0 everywhere, and the summary says Q1 is unanswered.
    total = summarise([analyse(Observed())])
    assert total["sub_pre_n"] == 0 and total["agent_type_absent"] == 0, total
    assert any("unanswered" in line for line in verdicts(total)), verdicts(total)
    assert total["outside_not_attempted"] == {}, total

    print("self-test: 4 synthetic runs, every assertion held")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1] if __doc__ else None)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds per run")
    parser.add_argument("--json", type=Path, help="write raw observations and totals here")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()

    import claude_agent_sdk

    from pptmstr.cli_version import read_cli_version, resolve_cli_path

    read = read_cli_version()
    print(f"CLI the SDK would spawn: {resolve_cli_path()}")
    print(f"  version: {read.text or 'UNREADABLE'} ({read.detail})")
    print(f"claude-agent-sdk: {claude_agent_sdk.__version__}")
    print(f"model: {args.model}   runs: {args.runs}   role: {ROLE} tools={ROLE_TOOLS}")

    observations: list[Observed] = []
    all_found: list[Findings] = []
    for index in range(1, args.runs + 1):
        workdir = Path(tempfile.mkdtemp(prefix="pptmstr-role-gate-"))
        if ROOT == workdir or ROOT in workdir.parents:
            raise SystemExit(f"refusing: {workdir} is inside this checkout")
        (workdir / "probe.txt").write_text("one\ntwo\nthree\n")
        obs = asyncio.run(run_once(args.model, workdir, args.timeout))
        found = analyse(obs)
        report_run(index, obs, found)
        print(f"  probe-out.txt written: {(workdir / 'probe-out.txt').exists()}")
        observations.append(obs)
        all_found.append(found)

    # A run whose sub-agent never started answers nothing; it is excluded from the
    # totals and counted, so n in the totals is the number of runs that measured.
    valid = [
        f
        for o, f in zip(observations, all_found, strict=True)
        if not o.error and not o.result_error and f.sub_agents > 0
    ]
    total = summarise(valid)
    print(f"\n######## totals over {len(valid)} measuring run(s) of {len(observations)}")
    for line in verdicts(total):
        print("  " + line)
    errors = len(observations) - len(valid)
    print(f"  runs excluded (error, error result, or no sub-agent): {errors}/{len(observations)}")
    if args.json:
        args.json.write_text(
            json.dumps(
                {
                    "cli": read.text,
                    "sdk": claude_agent_sdk.__version__,
                    "model": args.model,
                    "runs": [asdict(o) for o in observations],
                    "totals": total,
                },
                indent=2,
                default=str,
            )
        )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
