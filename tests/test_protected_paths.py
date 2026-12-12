"""
A write tool's target at any path the CLI protects is refused by pptmstr's gate
with a ``protected path:`` reason, and a lookalike of each is not.

The list is the "Protected paths" section of
https://code.claude.com/docs/en/permission-modes, read with the bundled CLI's
own lists (2.1.300), which match it. That the CLI refuses these writes under
``dontAsk`` is the documentation's claim and one measured ``Write``
(``driver._write_region``), not something these tests run. The ``.claude``
directory and its exceptions are tests/test_claude_dir_refusal.py's.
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
from pptmstr.gate import classify as classify_module
from pptmstr.gate.classify import classify, protected_path_written
from pptmstr.gate.policy import Disposition, Policy

SANDBOX = '{"sandbox": {"enabled": true, "failIfUnavailable": true}}'
TOOLS = ["Write", "Edit", "MultiEdit", "NotebookEdit"]

# Spelled out here rather than read from the module, so a name dropped from
# the module's list turns a test red.
DIRS = [".git", ".vscode", ".idea", ".husky", ".cargo", ".devcontainer", ".yarn", ".mvn"]
FILES = [
    ".gitconfig",
    ".gitmodules",
    ".bashrc",
    ".bash_profile",
    ".bash_login",
    ".bash_aliases",
    ".bash_logout",
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".zlogin",
    ".zlogout",
    ".profile",
    ".envrc",
    ".npmrc",
    ".yarnrc",
    ".yarnrc.yml",
    ".pnp.cjs",
    ".pnp.loader.mjs",
    ".pnpmfile.cjs",
    "bunfig.toml",
    ".bunfig.toml",
    ".bazelrc",
    ".bazelversion",
    ".bazeliskrc",
    ".pre-commit-config.yaml",
    "lefthook.yml",
    "lefthook.yaml",
    ".lefthook.yml",
    ".lefthook.yaml",
    "gradle-wrapper.properties",
    "maven-wrapper.properties",
    ".devcontainer.json",
    ".ripgreprc",
    "pyrightconfig.json",
    ".mcp.json",
    ".claude.json",
]

PROTECTED = [
    *(f"{d}/inner.txt" for d in DIRS),
    *(f"sub/{d}/deeper/inner.txt" for d in DIRS),
    *FILES,
    *(f"sub/{f}" for f in FILES),
    ".git",
    ".git/hooks/pre-commit",
    ".git/config",
    ".config/git/config",
    "sub/.config/git/ignore",
    # The CLI's folding: case, trailing dots and spaces, a stream suffix and
    # zero-width marks.
    ".GIT/config",
    ".Vscode/settings.json",
    ".BashRC",
    ".MCP.JSON",
    ".bashrc.",
    ".git /config",
    ".mcp.json:stream",
    ".ba\u200dshrc",
    ".Config/GIT/config",
    # Inside a .claude worktree, which exempts only .claude itself.
    ".claude/worktrees/w/.git",
    ".claude/worktrees/w/.mcp.json",
    # A memory file in a protected directory is no memory exception.
    ".git/agent-memory/x.md",
]

LOOKALIKES = [
    *(f"{d[1:]}/inner.txt" for d in DIRS),
    *(f"{d}x/inner.txt" for d in DIRS),
    *(f"{d}.bak" for d in DIRS),
    *(f"{f}.bak" for f in FILES),
    *(f"x{f}" for f in FILES),
    # A file name is protected as the last component only.
    *(f"{f}/inner.txt" for f in FILES),
    ".gitignore",
    ".gitattributes",
    ".github/workflows/ci.yml",
    ".git-blame-ignore-revs",
    "config/git/config",
    ".config/gitx/config",
    ".config/git.txt",
    "git/config",
    "mcp.json",
    "src/main.py",
    # A zero-width space is not among the marks the CLI strips.
    ".ba\u200bshrc",
]


def _args(tool: str, target: str | Path) -> dict[str, Any]:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    args: dict[str, Any] = {key: str(target), "content": "x"}
    if tool == "Edit":
        args |= {"old_string": "a", "new_string": "b"}
    return args


def _gate(session: AgentSession, tool: str, target: str | Path) -> dict[str, Any]:
    hook_input: PreToolUseHookInput = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": _args(tool, target),
        "tool_use_id": "tu-1",
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }
    out: Any = asyncio.run(session._pre_tool_use(hook_input, None, HookContext(signal=None)))
    decision: dict[str, Any] = out["hookSpecificOutput"]
    return decision


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home directory of the test's own, which no session directory here is in."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def work(tmp_path: Path) -> Path:
    place = tmp_path / "work"
    place.mkdir()
    return place


def test_the_lists_are_the_ones_these_tests_spell() -> None:
    assert classify_module._PROTECTED_DIRS == frozenset(DIRS)
    assert classify_module._PROTECTED_FILES == frozenset(FILES)
    assert classify_module._PROTECTED_RUNS == ((".config", "git"),)


@pytest.mark.parametrize("relative", PROTECTED)
@pytest.mark.parametrize("absolute", [False, True])
def test_a_write_to_a_protected_path_is_refused_on_every_rung(
    relative: str, absolute: bool, work: Path
) -> None:
    target = work / relative if absolute else relative
    for tool in TOOLS:
        said = protected_path_written(tool, _args(tool, target), cwd=str(work))
        assert said is not None and said.startswith("protected path: "), (tool, relative)
        for policy in Policy:
            assert classify(tool, _args(tool, target), policy, cwd=str(work)) is Disposition.DENY


@pytest.mark.parametrize("relative", LOOKALIKES)
def test_a_lookalike_is_not_refused_and_auto_approves_where_writes_do(
    relative: str, work: Path
) -> None:
    for tool in TOOLS:
        assert protected_path_written(tool, _args(tool, relative), cwd=str(work)) is None
    disposition = classify("Write", _args("Write", relative), Policy.AUTONOMOUS, cwd=str(work))
    assert disposition is Disposition.AUTO_APPROVE


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob", "Bash"])
def test_only_the_four_write_tools_are_asked(tool: str, work: Path) -> None:
    args = {"file_path": ".git/config", "command": "cat .git/config"}
    assert protected_path_written(tool, args, cwd=str(work)) is None


def test_the_words_name_the_layer_the_path_and_the_way_through(work: Path) -> None:
    said = protected_path_written("Edit", _args("Edit", ".git/hooks/pre-commit"), cwd=str(work))
    assert said is not None
    assert said.startswith("protected path: Edit names .git/hooks/pre-commit, ")
    assert f"under a .git directory in this session's directory ({work})" in said
    assert "Claude Code refuses" in said and "dontAsk" in said
    assert "The operator edits this file" in said
    named = protected_path_written("Write", _args("Write", "sub/.BashRC"), cwd=str(work))
    assert named is not None and "which is a .bashrc file in this session's" in named


def test_a_link_into_a_protected_directory_is_refused(work: Path) -> None:
    (work / ".git").mkdir()
    os.symlink(work / ".git", work / "gitdir")
    assert protected_path_written("Write", _args("Write", "gitdir/config"), cwd=str(work))


def test_a_link_to_a_protected_file_is_refused(work: Path) -> None:
    (work / ".bashrc").write_text("")
    os.symlink(work / ".bashrc", work / "rc")
    assert protected_path_written("Write", _args("Write", "rc"), cwd=str(work))


def test_a_dotdot_spelling_is_measured_where_it_lands(work: Path) -> None:
    assert protected_path_written("Write", _args("Write", "src/../.git/config"), cwd=str(work))
    assert protected_path_written("Write", _args("Write", ".git/../x.txt"), cwd=str(work)) is None


@pytest.mark.parametrize(
    "relative", [".bashrc", ".gitconfig", ".config/git/config", ".claude/settings.json"]
)
def test_a_protected_path_in_the_home_directory_is_refused(
    relative: str, work: Path, _home_elsewhere: Path
) -> None:
    for target in (f"~/{relative}", str(_home_elsewhere / relative)):
        said = protected_path_written("Write", _args("Write", target), cwd=str(work))
        assert said is not None, target
        assert f"in the home directory ({_home_elsewhere})" in said


@pytest.mark.parametrize(
    "relative",
    [
        "notes.txt",
        ".claude/projects/-x/memory/MEMORY.md",
        ".claude/plans/p.md",
        ".claude/jobs/j1/tmp/scratch.txt",
    ],
)
def test_the_home_directorys_other_files_and_the_clis_exceptions_are_not_refused(
    relative: str, work: Path
) -> None:
    assert protected_path_written("Write", _args("Write", f"~/{relative}"), cwd=str(work)) is None


def test_a_target_below_neither_directory_is_not_this_arms(tmp_path: Path, work: Path) -> None:
    outside = tmp_path / "elsewhere" / ".git" / "config"
    assert protected_path_written("Write", _args("Write", outside), cwd=str(work)) is None


def test_a_session_inside_a_protected_directory_is_measured_below_its_own(
    tmp_path: Path,
) -> None:
    """Its own place's components are not asked; the CLI still refuses it in its words."""
    inside = tmp_path / ".cargo" / "proj"
    inside.mkdir(parents=True)
    assert protected_path_written("Write", _args("Write", "src/x.py"), cwd=str(inside)) is None
    assert protected_path_written("Write", _args("Write", ".git/config"), cwd=str(inside))


def test_a_session_in_the_home_directory_is_measured_from_its_own(_home_elsewhere: Path) -> None:
    said = protected_path_written("Write", _args("Write", ".bashrc"), cwd=str(_home_elsewhere))
    assert said is not None and "this session's directory" in said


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
@pytest.mark.parametrize("relative", [".git/config", ".mcp.json", ".vscode/settings.json"])
def test_the_gate_refuses_with_its_frame_and_the_protected_path_words(
    build: dict[str, Any], relative: str, work: Path
) -> None:
    session = AgentSession(Bridge(), "t", cwd=str(work), **build)
    decision = _gate(session, "Write", work / relative)
    assert decision["permissionDecision"] == "deny"
    reason = decision["permissionDecisionReason"]
    assert reason.startswith("[pptmstr gate]")
    assert "protected path: " in reason and "The operator edits this file" in reason


@pytest.mark.parametrize("relative", [".gitignore", ".github/workflows/ci.yml", "config/git"])
def test_an_unattended_write_to_a_lookalike_is_allowed(relative: str, work: Path) -> None:
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(work)
    )
    assert _gate(session, "Write", work / relative)["permissionDecision"] == "allow"
