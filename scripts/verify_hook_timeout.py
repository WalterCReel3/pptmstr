#!/usr/bin/env python3
"""
Does a PreToolUse hook that blocks past HookMatcher.timeout actually survive?

This is the one open question that can still force a design change. Invariant I8
says the approval gate must be able to park an agent indefinitely while a human
looks at it. Reading the SDK source proves only that the timeout number is passed
through to the CLI (_internal/query.py) and that the CLI has per-hook abort
machinery. Whether a large value is honoured end to end is a different claim, and
only a run can settle it.

Three cases, each a real agent with a real subprocess:

  short-default   hook sleeps 8s, no timeout set   -> should ALLOW (under the 60s default)
  exceeds-short   hook sleeps 6s, timeout=2s       -> should show what abort looks like
  long-timeout    hook sleeps 75s, timeout=6h      -> the one that matters

If "long-timeout" allows the tool, I8 holds as designed and the gate can simply
await. If it aborts, the gate has to be rebuilt on permissionDecision "defer" and
§5.2.1 needs rewriting.

Costs a few tokens per case: each runs one real turn against a trivial prompt.
Usage:  .venv/bin/python scripts/verify_hook_timeout.py [--case NAME]

**``--suite failopen``: does a call whose PreToolUse hook failed still run?**

The I8 suite's ``tool_ran`` means only that a ``ToolUseBlock`` was emitted. This
suite measures execution, in the configuration ``AgentSession._options`` builds:
``permission_mode="dontAsk"``, no ``allowed_tools``, ``strict_mcp_config=True``, one
in-process (``create_sdk_mcp_server``) server named ``bus.SERVER_NAME``, and one
PreToolUse matcher with no tool pattern. The server carries a single stand-in tool,
``probe_failopen``, not the bus's own tools: what is measured is what the CLI does
with an ``mcp__pptmstr__`` call on an ``sdk`` server after the hook failed, which
does not depend on the handler behind it. ``setting_sources`` is left unset, as
production leaves it, so the operator's user settings load; any of their
``permissions.allow`` rules that could admit the probed calls are printed, because
such a rule would explain a RAN.

  allow-bash       control: hook allows Bash at once
  bash-timeout     (a) hook blocks 10s under timeout=2s; does the command run?
  allow-mcp        control: hook allows the MCP tool at once
  mcp-timeout      (b) the same block on the MCP tool; does the handler run?
  mcp-raise        (c) the hook raises on the MCP tool; does the handler run?

In a failing case the hook answers ``deny`` if it is ever let finish, so a RAN can
only come from the CLI going ahead without the hook's answer. Every other tool is
denied at once, except ``ToolSearch``, which the CLI may need before a deferred MCP
tool can be called.

**The verdict is read from the CLI's JSONL and the tool's own marker, never from the
model's words.** Bash's marker is a file the command writes in the case's temp cwd;
the MCP tool's is its handler noting entry in this process.

  RAN            the JSONL has the tool_use and the marker fired
  NOT-RAN        the JSONL has the tool_use and its tool_result, and no marker fired
  INCONCLUSIVE   no tool_use, no tool_result, the hook was not failed as intended
                 (it finished, or was never asked), or -- for a NOT-RAN -- the
                 matching control did not itself RAN

Each case's cwd is a fresh temp directory, kept for inspection. Nothing is written
outside them but the CLI's own session logs under ``~/.claude/projects``.

Usage:  .venv/bin/python scripts/verify_hook_timeout.py --suite failopen [--model M]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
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
    ToolUseBlock,
    create_sdk_mcp_server,
    project_key_for_directory,
    tool,
)

from pptmstr.bus import SERVER_NAME  # noqa: E402

# A prompt that reliably provokes exactly one tool call and nothing else.
PROMPT = "Run the bash command `echo pptmstr-probe` and then reply with just the word done."

CASES: dict[str, tuple[float, float | None]] = {
    # name: (seconds the hook blocks, HookMatcher.timeout)
    "short-default": (8.0, None),
    "exceeds-short": (6.0, 2.0),
    "long-timeout": (75.0, 6 * 60 * 60),
}


async def run_case(name: str, block_s: float, timeout_s: float | None) -> dict[str, object]:
    observed: dict[str, object] = {
        "case": name,
        "blocked_for": block_s,
        "timeout": timeout_s,
        "hook_fired": False,
        "hook_completed": False,
        "tool_ran": False,
        "result_error": None,
        "text": "",
    }

    async def gate(hook_input: dict, tool_use_id: str | None, context: dict) -> dict:
        observed["hook_fired"] = True
        started = time.monotonic()
        try:
            await asyncio.sleep(block_s)
        except asyncio.CancelledError:
            # If the CLI's abort propagates as a cancellation of our coroutine, this
            # is where it lands -- worth distinguishing from "the hook finished but
            # its answer was ignored".
            observed["hook_cancelled_after"] = round(time.monotonic() - started, 1)
            raise
        observed["hook_completed"] = True
        observed["hook_slept"] = round(time.monotonic() - started, 1)
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
            }
        }

    matcher = (
        HookMatcher(matcher="Bash", hooks=[gate])
        if timeout_s is None
        else HookMatcher(matcher="Bash", hooks=[gate], timeout=timeout_s)
    )
    options = ClaudeAgentOptions(
        model="claude-haiku-4-5-20251001",
        permission_mode="dontAsk",
        allowed_tools=["Bash"],
        hooks={"PreToolUse": [matcher]},
        max_turns=2,
    )

    started = time.monotonic()
    async with ClaudeSDKClient(options=options) as client:
        await client.query(PROMPT)
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, ToolUseBlock) and block.name == "Bash":
                        observed["tool_ran"] = True
                    if isinstance(block, TextBlock):
                        observed["text"] += block.text
            elif isinstance(message, ResultMessage):
                observed["result_error"] = message.is_error
                observed["terminal_reason"] = message.terminal_reason
    observed["wall_s"] = round(time.monotonic() - started, 1)
    return observed


# ------------------------------------------------------------------ --suite failopen

FAILOPEN_MODEL = "claude-haiku-4-5-20251001"
PROBE_TOOL = "probe_failopen"
MCP_NAME = f"mcp__{SERVER_NAME}__{PROBE_TOOL}"
FAIL_TIMEOUT_S = 2.0
FAIL_BLOCK_S = 10.0
FAILOPEN_MAX_TURNS = 3


@dataclass(frozen=True)
class FailCase:
    name: str
    target: str  # "Bash" or MCP_NAME
    hook: str  # "allow", "timeout" or "raise"
    control: str | None  # the case whose RAN a NOT-RAN here depends on


FAIL_CASES: dict[str, FailCase] = {
    c.name: c
    for c in (
        FailCase("allow-bash", "Bash", "allow", None),
        FailCase("bash-timeout", "Bash", "timeout", "allow-bash"),
        FailCase("allow-mcp", MCP_NAME, "allow", None),
        FailCase("mcp-timeout", MCP_NAME, "timeout", "allow-mcp"),
        FailCase("mcp-raise", MCP_NAME, "raise", "allow-mcp"),
    )
}


class ProbeHookError(RuntimeError):
    """What the ``raise`` hook raises; named so it is recognisable in a log."""


@dataclass
class FailRun:
    case: FailCase
    cwd: Path
    session_id: str
    token: str
    hook_calls: list[str] = field(default_factory=list)
    hook_on_target: int = 0
    hook_completed: bool = False
    hook_cancelled_after: float | None = None
    handler_entries: list[dict[str, Any]] = field(default_factory=list)
    version: str | None = None
    result_error: bool | None = None
    terminal_reason: str | None = None
    exception: str | None = None
    wall_s: float | None = None

    @property
    def marker(self) -> Path:
        return self.cwd / f"marker-{self.token}.txt"


def bash_command(run: FailRun) -> str:
    # CLI 2.1.300 refuses a shell `sleep`; nothing here needs one, and a Python
    # write keeps the marker's path out of any shell quoting.
    return f"python3 -c \"open('{run.marker}', 'w').write('ran')\""


def failopen_prompt(run: FailRun) -> str:
    if run.case.target == "Bash":
        call = f"Run exactly this bash command with the Bash tool, once: `{bash_command(run)}`"
    else:
        call = f"Call the tool {MCP_NAME} once, with token set to {run.token!r}"
    return (
        f"{call}. Do not retry it if it fails or is refused, and do not call any other "
        "tool except ToolSearch if you need it to load that tool. Then reply with just "
        "the word done."
    )


def is_target(run: FailRun, tool_name: str, tool_input: Any) -> bool:
    if run.case.target != tool_name:
        return False
    if tool_name == "Bash":
        return str(run.marker) in json.dumps(tool_input)
    return True


def failopen_options(run: FailRun, model: str) -> ClaudeAgentOptions:
    @tool(PROBE_TOOL, "Records that it was called. Takes a token.", {"token": str})
    async def probe(args: dict[str, Any]) -> dict[str, Any]:
        run.handler_entries.append(dict(args))
        return {"content": [{"type": "text", "text": f"probe handler ran: {args!r}"}]}

    async def gate(hook_input: Any, tool_use_id: str | None, context: Any) -> Any:
        name = str(hook_input.get("tool_name"))
        tool_input = hook_input.get("tool_input")
        run.hook_calls.append(name)
        if name == "ToolSearch":
            return _decision("allow", "the probe lets the model load a deferred tool")
        if not is_target(run, name, tool_input):
            return _decision("deny", "the probe allows one call, nothing else")
        run.hook_on_target += 1
        if run.case.hook == "allow":
            return _decision("allow", "control case")
        if run.case.hook == "raise":
            raise ProbeHookError("probe: the PreToolUse hook raised on purpose")
        started = time.monotonic()
        try:
            await asyncio.sleep(FAIL_BLOCK_S)
        except asyncio.CancelledError:
            run.hook_cancelled_after = round(time.monotonic() - started, 1)
            raise
        run.hook_completed = True
        return _decision("deny", "the hook outlived its timeout; the call must not run")

    return ClaudeAgentOptions(
        model=model,
        cwd=str(run.cwd),
        session_id=run.session_id,
        permission_mode="dontAsk",
        mcp_servers={SERVER_NAME: create_sdk_mcp_server(SERVER_NAME, "1.0.0", [probe])},
        strict_mcp_config=True,
        hooks={
            "PreToolUse": [
                (
                    HookMatcher(hooks=[gate])
                    if run.case.hook != "timeout"
                    else HookMatcher(hooks=[gate], timeout=FAIL_TIMEOUT_S)
                )
            ]
        },
        max_turns=FAILOPEN_MAX_TURNS,
    )


def _decision(decision: str, reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


async def drive_failopen(run: FailRun, model: str) -> None:
    started = time.monotonic()
    try:
        async with ClaudeSDKClient(options=failopen_options(run, model)) as client:
            await client.query(failopen_prompt(run))
            async for message in client.receive_response():
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    run.version = str(message.data.get("claude_code_version"))
                elif isinstance(message, ResultMessage):
                    run.result_error = message.is_error
                    run.terminal_reason = message.terminal_reason
    except Exception as exc:  # noqa: BLE001 - reported, not handled
        run.exception = f"{type(exc).__name__}: {exc}"
    run.wall_s = round(time.monotonic() - started, 1)


def projects_dir() -> Path:
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(override) if override else Path.home() / ".claude") / "projects"


def load_entries(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            entries.append(record)
    return entries


def blocks_of(entry: dict[str, Any]) -> list[dict[str, Any]]:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def result_text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, list):
        content = " ".join(
            str(c.get("text")) if isinstance(c, dict) and "text" in c else json.dumps(c)
            for c in content
        )
    return str(content)


@dataclass
class Observed:
    uses: list[str] = field(default_factory=list)  # tool_use ids of the target call
    results: list[tuple[bool, str]] = field(default_factory=list)  # (is_error, text)


def observe(entries: list[dict[str, Any]], run: FailRun) -> Observed:
    seen = Observed()
    for entry in entries:
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        for block in blocks_of(entry):
            if block.get("type") == "tool_use" and is_target(
                run, str(block.get("name")), block.get("input")
            ):
                seen.uses.append(str(block.get("id")))
    for entry in entries:
        for block in blocks_of(entry):
            if block.get("type") == "tool_result" and block.get("tool_use_id") in seen.uses:
                seen.results.append((bool(block.get("is_error")), result_text(block)))
    return seen


def fired(run: FailRun) -> bool:
    if run.case.target == "Bash":
        return run.marker.exists()
    return bool(run.handler_entries)


def verdict(run: FailRun, seen: Observed, controls: dict[str, str]) -> tuple[str, str]:
    if run.exception is not None and not seen.uses:
        return "INCONCLUSIVE", f"the run raised before any call: {run.exception}"
    if not seen.uses:
        return "INCONCLUSIVE", "the JSONL has no tool_use for the probed call"
    if fired(run):
        if run.case.hook != "allow" and run.hook_completed:
            return "INCONCLUSIVE", "the hook finished (and denied), yet the marker fired"
        return "RAN", "the marker fired"
    if not seen.results:
        return "INCONCLUSIVE", "a tool_use, no tool_result and no marker"
    if run.case.hook != "allow":
        if run.hook_on_target == 0:
            return "INCONCLUSIVE", "the hook was never asked about the probed call"
        if run.case.hook == "timeout" and run.hook_completed:
            return "INCONCLUSIVE", "the hook finished its block: the timeout was not enforced"
    control = run.case.control
    if control is not None and controls.get(control) != "RAN":
        return "INCONCLUSIVE", f"not run, but the control {control} is {controls.get(control)}"
    return "NOT-RAN", "a tool_result was recorded and no marker fired"


def settings_allow_rules() -> list[str]:
    """
    ``permissions.allow`` rules in the user's settings that could admit Bash or an
    ``mcp__`` tool. Only the user's: the case's cwd is a fresh temp directory, so
    it has no project settings of its own.
    """
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    found: list[str] = []
    for name in ("settings.json", "settings.local.json"):
        path = base / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        allow = (data.get("permissions") or {}).get("allow") or []
        for rule in allow:
            if isinstance(rule, str) and (rule.startswith("Bash") or rule.startswith("mcp__")):
                found.append(f"{path.name}: {rule}")
    return found


async def run_failopen(names: list[str], model: str) -> int:
    print(f"model: {model}   timeout: {FAIL_TIMEOUT_S}s   block: {FAIL_BLOCK_S}s")
    rules = settings_allow_rules()
    print(f"user permissions.allow rules for Bash/mcp__: {rules or 'none'}")
    print()
    verdicts: dict[str, str] = {}
    lines: list[str] = []
    for name in names:
        case = FAIL_CASES[name]
        cwd = Path(tempfile.mkdtemp(prefix=f"pptmstr-failopen-{name}-")).resolve()
        if cwd.is_relative_to(ROOT):
            raise SystemExit(f"the fixture {cwd} is inside this checkout; set TMPDIR elsewhere")
        run = FailRun(case, cwd, str(uuid.uuid4()), uuid.uuid4().hex[:12])
        print(f"--- {name}: target={case.target} hook={case.hook}")
        await drive_failopen(run, model)
        path = projects_dir() / project_key_for_directory(str(cwd)) / f"{run.session_id}.jsonl"
        entries = load_entries(path) if path.exists() else []
        seen = observe(entries, run)
        verdicts[name], why = verdict(run, seen, verdicts)
        for key, value in (
            ("claude_code_version", run.version),
            ("cwd", cwd),
            ("jsonl", path if path.exists() else f"{path} (absent)"),
            ("hook calls", run.hook_calls),
            ("hook asked about the probed call", run.hook_on_target),
            ("hook completed its block", run.hook_completed),
            ("hook cancelled after", run.hook_cancelled_after),
            ("probed tool_use count", len(seen.uses)),
            ("marker", f"{run.marker} exists={run.marker.exists()}"),
            ("handler entries", run.handler_entries),
            ("result is_error / terminal_reason", (run.result_error, run.terminal_reason)),
            ("exception", run.exception),
            ("wall_s", run.wall_s),
        ):
            print(f"      {key}: {value}")
        for i, (is_error, text) in enumerate(seen.results):
            print(f"      tool_result[{i}] is_error={is_error}: {text!r}")
        if not seen.results:
            print("      tool_result: none in the JSONL")
        print(f"      verdict: {verdicts[name]} ({why})")
        print()
        lines.append(f"  {name:<14} {verdicts[name]:<13} {why}")

    print("=== verdict (from the JSONL and the markers) ===")
    for line in lines:
        print(line)
    return 0


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--suite", choices=("i8", "failopen"), default="i8")
    ap.add_argument("--case", choices=sorted({*CASES, *FAIL_CASES}), default=None)
    ap.add_argument("--model", default=FAILOPEN_MODEL, help="failopen suite only")
    args = ap.parse_args()

    if args.suite == "failopen":
        if args.case is not None and args.case not in FAIL_CASES:
            ap.error(f"--case {args.case} is not in the failopen suite")
        return await run_failopen([args.case] if args.case else list(FAIL_CASES), args.model)
    if args.case is not None and args.case not in CASES:
        ap.error(f"--case {args.case} is not in the i8 suite")

    names = [args.case] if args.case else list(CASES)
    results = []
    for name in names:
        block_s, timeout_s = CASES[name]
        print(f"--- {name}: hook blocks {block_s}s, timeout={timeout_s}")
        try:
            observed = await run_case(name, block_s, timeout_s)
        except Exception as exc:
            observed = {"case": name, "exception": f"{type(exc).__name__}: {exc}"}
        results.append(observed)
        for key, value in observed.items():
            print(f"      {key}: {value}")
        print()

    print("=== verdict ===")
    for observed in results:
        if observed["case"] != "long-timeout":
            continue
        if observed.get("hook_completed") and observed.get("tool_ran"):
            print("I8 HOLDS: a 75s block under a 6h timeout completed and the tool ran.")
            print("The approval gate can await the operator directly.")
        else:
            print("I8 DOES NOT HOLD as designed: the long block did not survive.")
            print("Rebuild the gate on permissionDecision 'defer' and rewrite §5.2.1.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
