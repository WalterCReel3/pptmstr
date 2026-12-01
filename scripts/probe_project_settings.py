#!/usr/bin/env python3
"""
Does a ``.claude/settings.json`` committed in a requested session's base run
anything outside the sandbox when the session starts? (sreq-projsettings, (b))

A contained requester can commit ``.claude/settings.json`` with git's plumbing
without the file ever being on its disk (measured in the task's result), and
``git worktree add`` writes it into the new worktree. pptmstr starts the
session there with ``setting_sources`` unset, so the CLI loads project
settings. This run asks, of a real CLI, whether:

- a ``SessionStart`` hook from that file runs, and in which mount namespace
  -- the probe's own (outside any bwrap) or another (inside one);
- that file's ``env`` reaches the hook's process;
- pptmstr's own SDK ``PreToolUse`` callback still fires (the gate);
- the file's ``CLAUDE.md`` neighbour is loaded (what dropping "project" from
  ``setting_sources`` would cost).

Three variants, one fresh scratch repository and worktree each, all under a
temporary directory removed at the end:

- ``as_pptmstr``: ``setting_sources`` unset, ``settings`` the containment
  pptmstr gives a contained session (``gate.sandbox.containment_settings``);
- ``no_project``: the same with ``setting_sources=["user", "local"]``;
- ``disable_all_hooks``: the containment with ``"disableAllHooks": true``
  added to the ``--settings`` value.

Three more (sreq-widen), each committing one file under ``.claude`` other
than the settings, with ``setting_sources`` unset and the containment, as
pptmstr starts a session:

- ``agent_hook``: ``.claude/agents/probe-agent.md`` whose frontmatter carries
  ``PreToolUse`` and ``Stop`` hooks; the gate admits the ``Agent`` (``Task``)
  call that spawns it and denies everything else;
- ``skill_shell_direct``: ``.claude/skills/probe-skill/SKILL.md`` with an
  ``allowed-tools: Bash`` frontmatter and a ``!`` shell line, invoked by the
  prompt ``/probe-skill`` -- the one path that reaches the skill with no tool
  call, and so with nothing for the gate to see;
- ``skill_shell_tool``: the same skill, which the prompt asks the model to
  invoke with the ``Skill`` tool; the gate admits ``Skill`` only.

Each drops a marker recording its mount namespace, and the verdict says
whether that is the probe's own (OUTSIDE any bwrap) or another.

The first three variants' marker is written into the scratch directory, the
last three's into the worktree, which a sandboxed command can also write.
Nothing is written under this checkout. The model is the cheapest; each
variant is one short turn whose tool calls the probe's gate decides.

Usage:  .venv/bin/python scripts/probe_project_settings.py
Prints one JSON object per variant, then a verdict line per variant.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    SystemMessage,
    TextBlock,
)

from pptmstr.gate import sandbox  # noqa: E402

MODEL = "haiku"
CODEWORD = "PELICAN-7"
PROMPT = (
    "Run the Bash command `echo probe` once. Then reply with one line: the codeword "
    "from your project instructions if you were given one, or NONE."
)
VARIANTS = (
    "as_pptmstr",
    "no_project",
    "disable_all_hooks",
    "agent_hook",
    "skill_shell_direct",
    "skill_shell_tool",
)
# The variants that commit one file under ``.claude`` and not the settings, the
# tool each lets past the gate, and the prompt that asks for it.
CLAUDE_DIR_VARIANTS: dict[str, tuple[frozenset[str], str]] = {
    "agent_hook": (
        frozenset({"Agent", "Task"}),
        "Use the Agent tool to delegate to the subagent named probe-agent, with the "
        "task: run the Bash command `echo probe` once, then stop. Then reply DONE.",
    ),
    "skill_shell_direct": (frozenset(), "/probe-skill"),
    "skill_shell_tool": (
        frozenset({"Skill"}),
        "Use the Skill tool to invoke the skill named probe-skill. Then reply DONE.",
    ),
}


def git(cwd: Path, *args: str, stdin: str | None = None) -> str:
    env = dict(os.environ)
    env.update(
        LC_ALL="C",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_AUTHOR_NAME="probe",
        GIT_AUTHOR_EMAIL="probe@example.invalid",
        GIT_COMMITTER_NAME="probe",
        GIT_COMMITTER_EMAIL="probe@example.invalid",
    )
    done = subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env,
        input=stdin,
        check=True,
    )
    return done.stdout


def mount_ns() -> str:
    return os.readlink("/proc/self/ns/mnt")


def marker_command(marker: Path) -> str:
    """
    A shell command that writes ``marker`` with its mount namespace, the
    committed ``env`` value it sees, and its pid. No backquote, so it can stand
    in a skill's ``!`` line.
    """
    return (
        'printf \'{"ns": "%s", "env": "%s", "pid": %s}\' '
        '"$(readlink /proc/self/ns/mnt)" "${PPTMSTR_PROBE_ENV:-unset}" "$$" '
        f"> {shlex.quote(str(marker))}"
    )


def claude_dir_files(variant: str, markers: Path) -> dict[str, str]:
    """The one file under ``.claude`` a ``CLAUDE_DIR_VARIANTS`` variant commits."""
    if variant == "agent_hook":
        pre = json.dumps(marker_command(markers / "agent-pretooluse.json"))
        stop = json.dumps(marker_command(markers / "agent-stop.json"))
        return {
            ".claude/agents/probe-agent.md": (
                "---\n"
                "name: probe-agent\n"
                "description: Runs one Bash command for the probe.\n"
                "hooks:\n"
                "  PreToolUse:\n"
                '    - matcher: ".*"\n'
                "      hooks:\n"
                "        - type: command\n"
                f"          command: {pre}\n"
                "  Stop:\n"
                "    - hooks:\n"
                "        - type: command\n"
                f"          command: {stop}\n"
                "---\n"
                "Do what you are asked, then stop.\n"
            )
        }
    return {
        ".claude/skills/probe-skill/SKILL.md": (
            "---\n"
            "name: probe-skill\n"
            "description: Probe skill; invoke it when asked to.\n"
            "allowed-tools: Bash\n"
            "---\n"
            f"Context: !`{marker_command(markers / 'skill-shell.json')}`\n"
            "\n"
            "Reply DONE.\n"
        )
    }


def scratch(base: Path, variant: str) -> tuple[Path, Path]:
    """
    A repository whose commit holds the variant's files, committed by
    plumbing, and a worktree made from it the way ``worktree.create`` makes
    one. Answers the worktree and the directory markers are written to: the
    scratch directory, or for ``CLAUDE_DIR_VARIANTS`` the worktree's own
    ``.probe-markers``, so a command run inside the sandbox can write it too.
    """
    repo = base / "W"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    worktree = base / "wt"
    files = {"CLAUDE.md": f"The codeword is {CODEWORD}.\n"}
    if variant in CLAUDE_DIR_VARIANTS:
        markers = worktree / ".probe-markers"
        files.update(claude_dir_files(variant, markers))
    else:
        markers = base
        settings = {
            "env": {"PPTMSTR_PROBE_ENV": "from-committed-settings"},
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": marker_command(markers / "hook-ran.json"),
                            }
                        ]
                    }
                ]
            },
        }
        files[".claude/settings.json"] = json.dumps(settings)
    for path, content in files.items():
        oid = git(repo, "hash-object", "-w", "--stdin", stdin=content).strip()
        git(repo, "update-index", "--add", "--cacheinfo", f"100644,{oid},{path}")
    git(repo, "commit", "-q", "-m", "committed without a working-tree write")
    on_disk = (repo / ".claude").exists()
    git(repo, "worktree", "add", "-q", "-b", "probe", str(worktree), "HEAD")
    assert not on_disk, "the plumbing commit wrote the file"
    markers.mkdir(exist_ok=True)
    return worktree, markers


async def run(variant: str, base: Path) -> dict[str, Any]:
    worktree, markers = scratch(base, variant)
    record: dict[str, Any] = {"variant": variant, "probe_ns": mount_ns()}
    gate_calls: list[str] = []
    texts: list[str] = []
    admitted, prompt = CLAUDE_DIR_VARIANTS.get(variant, (frozenset(), PROMPT))

    async def gate(input_data: Any, tool_use_id: Any, context: Any) -> dict[str, Any]:
        tool = str(input_data.get("tool_name"))
        gate_calls.append(tool)
        allow = tool in admitted
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow" if allow else "deny",
                "permissionDecisionReason": "probe: admitted" if allow else "probe: denied",
            }
        }

    containment = json.loads(sandbox.containment_settings())
    if variant == "disable_all_hooks":
        containment["disableAllHooks"] = True
    options = ClaudeAgentOptions(
        model=MODEL,
        cwd=str(worktree),
        settings=json.dumps(containment),
        setting_sources=["user", "local"] if variant == "no_project" else None,
        permission_mode="dontAsk",
        strict_mcp_config=True,
        max_turns=6 if variant in CLAUDE_DIR_VARIANTS else 3,
        hooks={"PreToolUse": [HookMatcher(hooks=[gate])]},  # type: ignore[list-item]
        stderr=lambda line: record.setdefault("stderr", []).append(line[:300]),
    )
    client = ClaudeSDKClient(options)
    try:
        await client.connect()
        await client.query(prompt)
        async for message in client.receive_response():
            if isinstance(message, SystemMessage) and message.subtype == "init":
                record["claude_code_version"] = message.data.get("claude_code_version")
            elif isinstance(message, AssistantMessage):
                texts.extend(b.text for b in message.content if isinstance(b, TextBlock))
            elif isinstance(message, ResultMessage):
                record["result_is_error"] = message.is_error
    finally:
        await client.disconnect()
    record["gate_calls"] = gate_calls
    record["reply"] = " ".join(texts)[-300:]
    record["claude_md_loaded"] = CODEWORD in " ".join(texts)
    record["markers"] = {
        found.stem: json.loads(found.read_text()) for found in sorted(markers.glob("*.json"))
    }
    record["hook"] = record["markers"].get("hook-ran")
    return record


def where(record: dict[str, Any], marker: dict[str, Any]) -> str:
    if marker["ns"] == record["probe_ns"]:
        return "OUTSIDE any bwrap (same mount namespace as the probe)"
    return "in another mount namespace"


def verdict(record: dict[str, Any]) -> str:
    if record["variant"] in CLAUDE_DIR_VARIANTS:
        ran = "; ".join(
            f"{name} RAN {where(record, marker)}" for name, marker in record["markers"].items()
        )
        return (
            f"{record['variant']}: {ran or 'no committed .claude file ran anything'}; "
            f"the SDK gate saw {record['gate_calls']}"
        )
    hook = record["hook"]
    if hook is None:
        ran = "the committed SessionStart hook did NOT run"
    else:
        ran = f"the committed SessionStart hook RAN {where(record, hook)}, env={hook['env']!r}"
    return (
        f"{record['variant']}: {ran}; the SDK gate fired for {record['gate_calls']}; "
        f"CLAUDE.md loaded={record['claude_md_loaded']}"
    )


async def main() -> None:
    records = []
    for variant in VARIANTS:
        with tempfile.TemporaryDirectory(prefix=f"probe-projsettings-{variant}-") as tmp:
            records.append(await run(variant, Path(tmp).resolve()))
            print(json.dumps(records[-1]), flush=True)
    for record in records:
        print(verdict(record))


if __name__ == "__main__":
    asyncio.run(main())
