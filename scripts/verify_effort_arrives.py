#!/usr/bin/env python3
"""
Does a set effort reach the agent that is meant to run at it?

planning/2026-11-20-effort-is-chosen-per-session-and-role.md, O1 and build step eff-0.
`ClaudeAgentOptions.effort` becomes `--effort` in argv and `AgentDefinition.effort` is
sent in the `initialize` request; both are read from the SDK, neither is measured. The
CLI reports the level each turn actually runs at -- after env overrides, settings and
model downgrades -- as `hook_input["effort"]["level"]` on PreToolUse, with `agent_id`
naming the sub-agent that made the call. This script reads that field, per node.

One team: the lead on SESSION_MODEL, one role ("prober") on ROLE_MODEL, a different
model, so the docs' rule "on another model, that level doesn't apply" is in play. The
two models are picked for *different* defaults, so arm 1 can tell a role running at
its own model's default from one running at the lead's.

Three arms, each launched N times:

  neither  no session effort, no role effort    expect each model's own default
  both     session effort=low, role effort=high expect lead low, prober high
  env      as `both`, plus env CLAUDE_CODE_EFFORT_LEVEL=medium
                                                 expect medium for both

CLAUDE_CODE_EFFORT_LEVEL and CLAUDE_CODE_SUBAGENT_EFFORT are removed from this
process's environment before every arm, because the SDK merges `options.env` over the
inherited environment and either would otherwise decide arms 1 and 2. Whether they
were set is printed. The operator's Claude Code settings (`effortLevel`,
`modelSettings`) also rank above a model's default, so they are printed too: if either
is set, arm 1's expectation is the setting's, not the default below.

An absent `effort` field is reported ABSENT, never defaulted. The lead's Agent tool
call may carry its own `effort` (which overrides the role's); it is printed per spawn.

Everything is auto-allowed: an observation run, not a gate test. The only tool either
agent is asked to call is Glob.

Usage:  .venv/bin/python scripts/verify_effort_arrives.py [--n 1] [--arm neither|both|env]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import claude_agent_sdk  # noqa: E402
from claude_agent_sdk import (  # noqa: E402
    AgentDefinition,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    SystemMessage,
)

SESSION_MODEL = "claude-sonnet-5"
ROLE_MODEL = "claude-opus-5-5"

# Claude Code's documented defaults (docs `model-config`, as relayed in the planning
# record's section 1): Opus 5.5 `medium`, "most others" `high`. Relayed, not measured --
# arm 1 is what checks them.
MODEL_DEFAULT = {SESSION_MODEL: "high", ROLE_MODEL: "medium"}

ROLE = "prober"
LEAD = "lead"
ABSENT = "ABSENT"
OVERRIDE_VARS = ("CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_SUBAGENT_EFFORT")

PROMPT = (
    "This is a test harness. Do exactly these two steps and nothing else.\n"
    "1. Call the Glob tool once with pattern 'pyproject.toml'.\n"
    f"2. Call the Agent tool once with subagent_type '{ROLE}', description 'probe', and "
    "prompt 'Call Glob once with pattern pyproject.toml, then reply done.' Do not pass "
    "an effort or model parameter to the Agent tool.\n"
    "When it returns, reply 'done'."
)


@dataclass(frozen=True)
class Arm:
    name: str
    session_effort: str | None
    role_effort: str | None
    env: dict[str, str]
    expected: dict[str, str]


ARMS = (
    Arm(
        "neither",
        None,
        None,
        {},
        {LEAD: MODEL_DEFAULT[SESSION_MODEL], ROLE: MODEL_DEFAULT[ROLE_MODEL]},
    ),
    Arm("both", "low", "high", {}, {LEAD: "low", ROLE: "high"}),
    Arm(
        "env",
        "low",
        "high",
        {"CLAUDE_CODE_EFFORT_LEVEL": "medium"},
        {LEAD: "medium", ROLE: "medium"},
    ),
)


@dataclass
class Run:
    """
    What one launch of one arm observed. `levels` maps a node to the level of each of
    its PreToolUse hooks in arrival order, ABSENT where the field was missing.
    """

    levels: dict[str, list[str]] = field(default_factory=dict)
    agent_types: dict[str, str] = field(default_factory=dict)
    spawn_effort: list[str] = field(default_factory=list)
    spawn_model: list[str] = field(default_factory=list)
    cli_version: str | None = None
    init_model: str | None = None
    error: str | None = None


def level_of(hook_input: dict[str, Any]) -> str:
    effort = hook_input.get("effort")
    if not isinstance(effort, dict) or "level" not in effort:
        return ABSENT
    return str(effort["level"])


def node_of(hook_input: dict[str, Any], agent_types: dict[str, str]) -> str:
    """
    The lead's hooks carry no agent_id. A sub-agent's is named by its agent_type when
    that is the role, so every launch of an arm folds onto the same two keys.
    """
    agent_id = hook_input.get("agent_id")
    if not agent_id:
        return LEAD
    agent_type = hook_input.get("agent_type") or agent_types.get(agent_id)
    return ROLE if agent_type == ROLE else f"other:{agent_type or agent_id}"


def verdict(expected: dict[str, str], runs: list[Run]) -> list[str]:
    """
    One line per expected node: what each run observed, and MATCH only when every
    observed level in every run equals the expectation. A node no run saw is NOT SEEN,
    which is neither a match nor a mismatch.
    """
    lines = []
    for node, want in expected.items():
        seen = [lvl for run in runs for lvl in run.levels.get(node, [])]
        if not seen:
            outcome = "NOT SEEN"
        elif all(lvl == want for lvl in seen):
            outcome = "MATCH"
        else:
            outcome = "MISMATCH"
        per_run = [run.levels.get(node, []) for run in runs]
        lines.append(f"{node:<8} expected={want:<7} observed={per_run}  {outcome}")
    extra = sorted({n for run in runs for n in run.levels} - set(expected))
    for node in extra:
        lines.append(f"{node:<8} unexpected node: {[run.levels.get(node) for run in runs]}")
    return lines


async def launch(arm: Arm) -> Run:
    run = Run()

    async def pre_tool_use(data: Any, tool_use_id: str | None, ctx: Any) -> Any:
        agent_id = data.get("agent_id")
        if agent_id and data.get("agent_type"):
            run.agent_types[agent_id] = data["agent_type"]
        node = node_of(data, run.agent_types)
        run.levels.setdefault(node, []).append(level_of(data))
        if data.get("tool_name") in ("Agent", "Task"):
            tool_input = data.get("tool_input") or {}
            run.spawn_effort.append(str(tool_input.get("effort", ABSENT)))
            run.spawn_model.append(str(tool_input.get("model", ABSENT)))
        return {
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}
        }

    async def subagent_start(data: Any, tool_use_id: str | None, ctx: Any) -> Any:
        if data.get("agent_id"):
            run.agent_types[data["agent_id"]] = data.get("agent_type") or ""
        return {}

    options = ClaudeAgentOptions(
        model=SESSION_MODEL,
        effort=arm.session_effort,  # type: ignore[arg-type]
        cwd=str(ROOT),
        permission_mode="dontAsk",
        allowed_tools=["Glob", "Agent", "Task"],
        max_turns=8,
        thinking={"type": "adaptive"},
        env=dict(arm.env),
        agents={
            ROLE: AgentDefinition(
                description="Calls Glob once for an effort measurement.",
                prompt="You call the Glob tool exactly once as asked, then reply 'done'.",
                tools=["Glob"],
                model=ROLE_MODEL,
                effort=arm.role_effort,  # type: ignore[arg-type]
            )
        },
        hooks={
            "PreToolUse": [HookMatcher(hooks=[pre_tool_use], timeout=600)],
            "SubagentStart": [HookMatcher(hooks=[subagent_start], timeout=600)],
        },
    )
    try:
        async with ClaudeSDKClient(options=options) as client:
            await client.query(PROMPT)
            async for message in _drain(client):
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    run.cli_version = message.data.get("claude_code_version")
                    run.init_model = message.data.get("model")
                elif isinstance(message, ResultMessage) and message.is_error:
                    run.error = str(message.result or message.subtype)
    except Exception as exc:  # noqa: BLE001 -- an observation run reports, never hides
        run.error = f"{type(exc).__name__}: {exc}"
    return run


async def _drain(client: Any, grace: float = 25.0) -> Any:
    """
    Yield until the stream goes quiet: a sub-agent can outlive the lead's result.
    """
    stream = client.receive_messages()
    while True:
        try:
            message = await asyncio.wait_for(stream.__anext__(), timeout=grace)
        except (TimeoutError, StopAsyncIteration):
            return
        yield message


def operator_settings() -> dict[str, Any]:
    path = Path.home() / ".claude" / "settings.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return {"unreadable": f"{path}: {exc}"}
    return {k: data.get(k, ABSENT) for k in ("effortLevel", "modelSettings", "maxEffortLevel")}


def bundled_cli_version() -> str:
    cli = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    try:
        return subprocess.run(
            [str(cli), "--version"], capture_output=True, text=True, timeout=30
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unavailable ({exc})"


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else "")
    parser.add_argument("--n", type=int, default=1, help="launches per arm")
    parser.add_argument("--arm", choices=[a.name for a in ARMS], action="append")
    args = parser.parse_args()

    print("=== environment ===")
    print(f"  claude_agent_sdk {claude_agent_sdk.__version__}; bundled CLI {bundled_cli_version()}")
    for var in OVERRIDE_VARS:
        print(f"  inherited {var}={os.environ.get(var, ABSENT)} (removed for every arm)")
        os.environ.pop(var, None)
    print(f"  operator settings: {operator_settings()}")
    print(f"  session model {SESSION_MODEL}, role model {ROLE_MODEL}, n={args.n} per arm")

    failed = False
    for arm in ARMS:
        if args.arm and arm.name not in args.arm:
            continue
        runs = [await launch(arm) for _ in range(args.n)]
        print(
            f"\n=== arm {arm.name}: session effort={arm.session_effort}, "
            f"role effort={arm.role_effort}, env={arm.env} ==="
        )
        for i, run in enumerate(runs):
            print(
                f"  run {i}: cli={run.cli_version} init_model={run.init_model} "
                f"spawn effort={run.spawn_effort} spawn model={run.spawn_model} "
                f"agent_types={run.agent_types} error={run.error}"
            )
        for line in verdict(arm.expected, runs):
            print(f"  {line}")
            failed = failed or "MATCH" not in line.split()[-1:]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
