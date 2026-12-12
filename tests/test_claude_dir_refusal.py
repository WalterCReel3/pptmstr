"""
A write under the session's ``.claude`` directory is refused by pptmstr's gate,
on every rung, with words naming the layer that would refuse it and who can make
the edit -- before the CLI refuses it with "don't ask mode" and nothing else.

The CLI's documented exceptions (https://code.claude.com/docs/en/permission-modes,
"Protected paths") are left as they were, and so is the unattended memory refusal
(tests/test_unattended_memory.py). That the CLI itself refuses these writes is
the documentation's claim and one measured ``Write`` (``driver._write_region``),
not something these tests run.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import HookContext
from claude_agent_sdk.types import PreToolUseHookInput

from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession
from pptmstr.gate.classify import classify, protected_path_written
from pptmstr.gate.policy import Disposition, Policy

SANDBOX = '{"sandbox": {"enabled": true, "failIfUnavailable": true}}'
TOOLS = ["Write", "Edit", "MultiEdit", "NotebookEdit"]

PROTECTED = [
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/agents/a.md",
    ".claude/commands/c.md",
    ".claude/skills/s/SKILL.md",
    ".claude/hooks/start.sh",
    "sub/.claude/settings.json",
    # Not Markdown, so not the documented memory exception.
    ".claude/agent-memory/reviewer/notes.json",
    # A .claude inside an exempt worktree is a project of its own.
    ".claude/worktrees/w/.claude/settings.json",
    # The worktrees directory itself, not a file in one.
    ".claude/worktrees/w",
]

EXEMPT = [
    ".claude/worktrees/w/src/main.py",
    ".claude/agent-memory/reviewer/MEMORY.md",
    ".claude/agent-memory-local/reviewer/notes.md",
    ".claude/projects/-home-x/memory/MEMORY.md",
    ".claude/plans/plan.md",
    ".claude/jobs/j1/tmp/scratch.txt",
    "claude/settings.json",
    ".claudex/settings.json",
    "src/.claude.json.bak",
]


def _args(tool: str, target: str | Path) -> dict[str, Any]:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    args: dict[str, Any] = {key: str(target), "content": "x"}
    if tool == "Edit":
        args |= {"old_string": "a", "new_string": "b"}
    return args


def _gate_input(tool_name: str, tool_input: dict[str, Any]) -> PreToolUseHookInput:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "tu-1",
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }


def _gate(session: AgentSession, tool: str, target: str | Path) -> dict[str, Any]:
    out: Any = asyncio.run(
        session._pre_tool_use(
            _gate_input(tool, _args(tool, target)), None, HookContext(signal=None)
        )
    )
    decision: dict[str, Any] = out["hookSpecificOutput"]
    return decision


# -- classify --------------------------------------------------------------------


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("relative", PROTECTED)
@pytest.mark.parametrize("absolute", [False, True])
def test_every_rung_refuses_a_write_under_a_claude_directory(
    policy: Policy, tool: str, relative: str, absolute: bool, tmp_path: Path
) -> None:
    target = tmp_path / relative if absolute else relative
    assert classify(tool, _args(tool, target), policy, cwd=str(tmp_path)) is Disposition.DENY


@pytest.mark.parametrize("relative", EXEMPT)
def test_the_clis_exceptions_and_lookalikes_are_not_this_arms(
    relative: str, tmp_path: Path
) -> None:
    assert protected_path_written("Write", _args("Write", relative), cwd=str(tmp_path)) is None


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob", "Bash"])
def test_only_the_four_write_tools_are_asked(tool: str, tmp_path: Path) -> None:
    args = {"file_path": ".claude/settings.json", "command": "cat .claude/settings.json"}
    assert protected_path_written(tool, args, cwd=str(tmp_path)) is None


def test_a_target_outside_the_session_is_not_this_arms(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / ".claude" / "settings.json"
    assert protected_path_written("Write", _args("Write", outside), cwd=str(work)) is None


def test_a_dotdot_spelling_is_measured_where_it_lands(tmp_path: Path) -> None:
    spelled = "src/../.claude/settings.json"
    assert protected_path_written("Write", _args("Write", spelled), cwd=str(tmp_path)) is not None


def test_a_link_into_a_claude_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    os.symlink(tmp_path / ".claude", tmp_path / "conf")
    said = protected_path_written("Write", _args("Write", "conf/settings.json"), cwd=str(tmp_path))
    assert said is not None


def test_a_session_inside_an_exempt_worktree_writes_its_own_tree(tmp_path: Path) -> None:
    """Measured below the session's directory, so its own place under .claude is no part."""
    work = tmp_path / ".claude" / "worktrees" / "w"
    work.mkdir(parents=True)
    assert protected_path_written("Write", _args("Write", "src/x.py"), cwd=str(work)) is None
    assert protected_path_written("Write", _args("Write", ".claude/settings.json"), cwd=str(work))


def test_the_words_name_the_layer_and_the_way_through(tmp_path: Path) -> None:
    said = protected_path_written("Edit", _args("Edit", ".claude/settings.json"), cwd=str(tmp_path))
    assert said is not None
    assert said.startswith("protected path: ")
    assert "Claude Code refuses" in said and "dontAsk" in said
    assert "The operator edits this file" in said
    assert ".claude/settings.json" in said


# -- the driver's refusal ----------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        {"policy": Policy.STRICT},
        {"policy": Policy.PERMISSIVE},
        {"policy": Policy.AUTONOMOUS, "containment": SANDBOX},
        {"interactive": False},
    ],
)
@pytest.mark.parametrize("tool", TOOLS)
def test_the_gate_refuses_with_its_frame_and_the_protected_path_words(
    build: dict[str, Any], tool: str, tmp_path: Path
) -> None:
    session = AgentSession(Bridge(), "t", cwd=str(tmp_path), **build)
    decision = _gate(session, tool, tmp_path / ".claude" / "settings.json")
    assert decision["permissionDecision"] == "deny"
    reason = decision["permissionDecisionReason"]
    assert reason.startswith("[pptmstr gate]")
    assert "protected path: " in reason and "The operator edits this file" in reason


def test_an_attended_write_to_sub_agent_memory_markdown_still_parks_rather_than_refuses(
    tmp_path: Path,
) -> None:
    """The CLI lets it through, so the operator is still the one asked."""
    target = str(tmp_path / ".claude" / "agent-memory" / "r" / "MEMORY.md")
    assert classify("Write", _args("Write", target), cwd=str(tmp_path)) is (
        Disposition.REQUIRE_APPROVAL
    )


def test_an_unattended_write_into_sub_agent_memory_keeps_the_memory_words(
    tmp_path: Path,
) -> None:
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    for name in ("MEMORY.md", "notes.json"):
        decision = _gate(session, "Write", tmp_path / ".claude" / "agent-memory" / "r" / name)
        assert decision["permissionDecision"] == "deny"
        assert "Claude Code memory directory" in decision["permissionDecisionReason"], name


def test_an_unattended_write_to_an_exempt_worktree_file_is_allowed(tmp_path: Path) -> None:
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    decision = _gate(session, "Write", tmp_path / ".claude" / "worktrees" / "w" / "x.py")
    assert decision["permissionDecision"] == "allow"
