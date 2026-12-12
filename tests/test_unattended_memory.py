"""
An unattended session gets no Claude Code auto memory.

The operator's decision of 2026-11-25
(planning/2026-11-25-an-unattended-session-has-memory-it-can-write.md, option c):
an unattended session is launched with ``CLAUDE_CODE_DISABLE_AUTO_MEMORY=1``, is
briefed that memory is not its to write (``test_templates``), and the gate goes on
refusing a write into a memory directory whatever the prompt said.

What these pin is pptmstr's side: the variable on the options and through the
transport's merge, and the gate's answer. That the CLI then leaves the memory
section out of the prompt is the documentation's claim and is not measured here.
"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import HookContext
from claude_agent_sdk.types import PreToolUseHookInput

from pptmstr.bridge import Bridge
from pptmstr.driver import (
    AUTO_MEMORY_OFF,
    GIT_STATUS_OFF,
    AgentSession,
    LastRan,
    _writes_memory,
    mode_change_notice,
)
from pptmstr.gate.policy import Policy

SANDBOX = '{"sandbox": {"enabled": true, "failIfUnavailable": true}}'
_SWITCH = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
_RESUMED = "0b4f7a52-0000-4000-8000-000000000001"
_CTX = HookContext(signal=None)


def test_the_switch_is_the_documented_name() -> None:
    # https://code.claude.com/docs/en/memory, "Enable or disable auto memory".
    assert AUTO_MEMORY_OFF == {_SWITCH: "1"}


@pytest.mark.parametrize("resume", [None, _RESUMED])
def test_an_unattended_launch_and_resume_carry_the_switch(resume: str | None) -> None:
    options = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, resume=resume
    )._options()
    assert options.env == {**GIT_STATUS_OFF, **AUTO_MEMORY_OFF}
    # The environment and not the settings string, which is the containment alone.
    assert options.settings == SANDBOX


@pytest.mark.parametrize("resume", [None, _RESUMED])
def test_a_session_with_no_operator_attached_carries_the_switch(resume: str | None) -> None:
    options = AgentSession(Bridge(), "t", interactive=False, resume=resume)._options()
    assert options.env == {**GIT_STATUS_OFF, **AUTO_MEMORY_OFF}
    assert options.settings is None


@pytest.mark.parametrize("resume", [None, _RESUMED])
@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
@pytest.mark.parametrize("containment", [None, SANDBOX])
def test_an_attended_launch_and_resume_do_not(
    policy: Policy, containment: str | None, resume: str | None
) -> None:
    options = AgentSession(
        Bridge(), "t", policy=policy, containment=containment, resume=resume
    )._options()
    assert options.env == GIT_STATUS_OFF
    assert _SWITCH not in options.env


def test_the_switch_is_read_when_the_options_are_built() -> None:
    """
    A move before ``run`` builds the options is what the launch carries; a move
    after cannot reach a running process's environment.
    """
    session = AgentSession(Bridge(), "t", containment=SANDBOX)
    session.set_policy(Policy.AUTONOMOUS)
    assert session._options().env.get(_SWITCH) == "1"
    session.revoke_policy()
    assert _SWITCH not in session._options().env


def test_the_switch_carries_the_module_value_by_copy() -> None:
    session = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX)
    session._options().env[_SWITCH] = "0"
    assert AUTO_MEMORY_OFF == {_SWITCH: "1"}
    assert session._options().env[_SWITCH] == "1"


@pytest.mark.parametrize("exported", ["0", "", "false"])
def test_the_operators_environment_cannot_switch_memory_back_on(
    exported: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Through the transport's real merge: ``options.env`` is laid over ``os.environ``,
    so an exported value is replaced. The spawn is replaced by a capture.
    """
    import anyio
    from claude_agent_sdk import CLIConnectionError
    from claude_agent_sdk._internal.transport import subprocess_cli

    monkeypatch.setenv(_SWITCH, exported)
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    seen: dict[str, str] = {}

    class _Spawned(Exception):
        pass

    async def capture(*_args: Any, env: dict[str, str], **_kwargs: Any) -> Any:
        seen.update(env)
        raise _Spawned

    monkeypatch.setattr(anyio, "open_process", capture)
    session = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX)
    options = dataclasses.replace(session._options(), cli_path="/nonexistent/claude")

    with pytest.raises(CLIConnectionError) as raised:
        asyncio.run(subprocess_cli.SubprocessCLITransport("", options).connect())
    assert isinstance(raised.value.__cause__, _Spawned)

    assert seen[_SWITCH] == "1"


def test_a_session_moved_to_unattended_is_told_memory_is_not_its_to_write() -> None:
    """
    Its environment was fixed at launch with memory on, so its prompt still names
    the directory; the notice of the move is what says otherwise.
    """
    notice = mode_change_notice(LastRan(Policy.STRICT, True), Policy.AUTONOMOUS, True, live=True)
    assert notice is not None
    assert "auto memory is not yours to write" in notice
    assert "/memory" not in notice and "MEMORY.md" not in notice


def test_a_session_moved_to_attended_is_told_nothing_about_memory() -> None:
    notice = mode_change_notice(LastRan(Policy.AUTONOMOUS, True), Policy.STRICT, True, live=True)
    assert notice is not None
    assert "memory" not in notice


# -- the gate ------------------------------------------------------------------------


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


def _memory_targets(home: Path) -> list[Path]:
    projects = home / ".claude" / "projects"
    return [
        projects / "-home-someone-src-repo" / "memory" / "MEMORY.md",
        projects / "-home-someone-src-repo" / "memory" / "a-lesson.md",
    ]


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_the_gate_refuses_an_unattended_write_into_a_memory_directory(
    tool: str, tmp_path: Path
) -> None:
    """
    The backstop for a session moved to unattended while it runs, whose prompt
    still advertises the directory: the write is outside ``cwd`` and refused.
    Measured against the real home directory's path, which is where the CLI puts
    it, and against one under ``tmp_path`` standing in for it.
    """
    work = tmp_path / "work"
    work.mkdir()
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(work)
    )
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    for target in [*_memory_targets(Path.home()), *_memory_targets(tmp_path / "home")]:
        tool_input: dict[str, Any] = {key: str(target), "content": "x"}
        if tool == "Edit":
            tool_input |= {"old_string": "a", "new_string": "b"}
        out: Any = asyncio.run(session._pre_tool_use(_gate_input(tool, tool_input), None, _CTX))
        decision = out["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny", (tool, target)


def test_the_gate_still_allows_an_unattended_note_inside_its_own_directory(
    tmp_path: Path,
) -> None:
    # What the briefing sends a lesson to has to be writable, or the instruction
    # replaces one refused write with another.
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    out: Any = asyncio.run(
        session._pre_tool_use(
            _gate_input(
                "Write", {"file_path": str(tmp_path / "notes" / "lessons.md"), "content": "x"}
            ),
            None,
            _CTX,
        )
    )
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_the_gate_refuses_a_headless_write_into_a_memory_directory(tmp_path: Path) -> None:
    session = AgentSession(Bridge(), "t", interactive=False, cwd=str(tmp_path))
    target = _memory_targets(Path.home())[0]
    out: Any = asyncio.run(
        session._pre_tool_use(
            _gate_input("Write", {"file_path": str(target), "content": "x"}), None, _CTX
        )
    )
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


# -- a memory directory inside the session's own --------------------------------------


def _write(session: AgentSession, target: Path | str, tool: str = "Write") -> str:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    tool_input: dict[str, Any] = {key: str(target), "content": "x"}
    if tool == "Edit":
        tool_input |= {"old_string": "a", "new_string": "b"}
    out: Any = asyncio.run(session._pre_tool_use(_gate_input(tool, tool_input), None, _CTX))
    decision: str = out["hookSpecificOutput"]["permissionDecision"]
    return decision


_INSIDE_MEMORY = [
    ".claude/agent-memory/reviewer/MEMORY.md",
    ".claude/agent-memory-local/reviewer/MEMORY.md",
    "sub/.claude/agent-memory/reviewer/notes.md",
]


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize("relative", _INSIDE_MEMORY)
@pytest.mark.parametrize("absolute", [False, True])
def test_the_gate_refuses_an_unattended_write_into_sub_agent_memory_inside_cwd(
    tool: str, relative: str, absolute: bool, tmp_path: Path
) -> None:
    """
    A sub-agent's ``project`` and ``local`` memory sit inside ``cwd``, where the
    region check lets them through; the memory refusal does not.
    """
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    target = tmp_path / relative if absolute else relative
    assert _write(session, target, tool) == "deny"


def test_the_gate_refuses_a_session_moved_to_unattended_while_it_runs(tmp_path: Path) -> None:
    # The environment cannot follow the move; the gate reads the policy at the call.
    session = AgentSession(Bridge(), "t", containment=SANDBOX, cwd=str(tmp_path))
    session.set_policy(Policy.AUTONOMOUS)
    assert _write(session, ".claude/agent-memory/x/MEMORY.md") == "deny"
    assert _write(session, "notes/lessons.md") == "allow"


def test_the_gate_refuses_auto_memory_when_cwd_contains_it(tmp_path: Path) -> None:
    # A session run from the home directory: auto memory is inside cwd.
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    for target in _memory_targets(tmp_path):
        assert _write(session, target) == "deny", target


def test_the_gate_refuses_a_symlink_into_memory_and_a_memory_link_out(tmp_path: Path) -> None:
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    memory = tmp_path / ".claude" / "agent-memory" / "r"
    memory.mkdir(parents=True)
    (tmp_path / "innocent").symlink_to(memory)
    assert _write(session, "innocent/MEMORY.md") == "deny"

    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    (tmp_path / ".claude" / "agent-memory-local").symlink_to(elsewhere)
    assert _write(session, ".claude/agent-memory-local/MEMORY.md") == "deny"


@pytest.mark.parametrize("relative", ["agent-memory/notes.md", "docs/.claude-agent-memory.md"])
def test_the_gate_allows_an_unattended_write_that_only_resembles_memory(
    relative: str, tmp_path: Path
) -> None:
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    assert _write(session, relative) == "allow"


@pytest.mark.parametrize("relative", [".claude/agents/reviewer.md", ".claude/projects/notes.md"])
def test_a_lookalike_under_claude_is_no_memory_but_a_protected_path(
    relative: str, tmp_path: Path
) -> None:
    """
    Not memory, so the memory check passes it; under ``.claude``, so the gate's
    protected-path arm refuses it (tests/test_claude_dir_refusal.py).
    """
    tool_input = {"file_path": relative, "content": "x"}
    assert _writes_memory("Write", tool_input, str(tmp_path)) is None
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )
    out: Any = asyncio.run(session._pre_tool_use(_gate_input("Write", tool_input), None, _CTX))
    assert "protected path: " in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_an_attended_session_is_not_refused_sub_agent_memory(tmp_path: Path) -> None:
    """
    Attended sessions are unchanged: under ``PERMISSIVE`` with a window open a
    write parks, and is not refused by this check before it gets there.
    """
    tool_input = {"file_path": ".claude/agent-memory/r/MEMORY.md", "content": "x"}
    assert _writes_memory("Write", tool_input, str(tmp_path)) is not None
    session = AgentSession(Bridge(), "t", policy=Policy.PERMISSIVE, cwd=str(tmp_path))
    assert session._unattended(None) is False
    headless = AgentSession(Bridge(), "t", interactive=False, cwd=str(tmp_path))
    assert headless._unattended(None)
