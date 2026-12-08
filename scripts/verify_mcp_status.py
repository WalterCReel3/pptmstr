#!/usr/bin/env python3
"""
What does ``get_mcp_status`` actually report, and when does it answer?

R7 of planning/2026-11-20-connectors-report-their-health.md. Every behavioural
claim that record makes about connector health rests on this run rather than on
the SDK's types:

  Q1  the init frame's ``mcp_servers[].status`` words, against
      ``McpServerConnectionStatus``;
  Q2  ``get_mcp_status``'s payload for an in-process ``sdk`` server (the bus's
      kind) and for each ``claudeai-proxy`` connector, before the first turn;
  Q3  whether it answers while a turn is in flight, and how fast;
  Q4  whether it answers while a PreToolUse hook is parked -- the state a gated
      call sits in while the operator decides;
  Q5  (O2) whether an in-process MCP tool handler can itself call
      ``get_mcp_status`` and get an answer, bounded by a timeout;
  Q6  (O4) which messages carry a sub-agent's connector tool result, and what the
      Post hooks see for it;
  Q7  (O3) what a connector whose id is wrong reports, ``error`` text included;
  Q8  whether the readings are stable across ``--polls`` reads after the turn.

Containment, which this script must hold whatever else it does: the only MCP
source the CLI is given is ``mcp_servers``, with ``strict_mcp_config=True``, as
``driver.Session._options`` does. The operator's own ``.mcp.json``, user settings
and plugin servers are not loaded. ``--dry-run`` builds the CLI's argv offline and
checks exactly that, without a network or a login.

No connector is ever actually called. The sub-agent in Q6 is asked to call one
connector tool and the PreToolUse hook denies it, so the result Q6 observes is the
CLI's denial routed back through the sub-agent, not a reply from the service. That
is enough to say which message carries it; whether a *service* error travels the
same way is not measured here.

Connector ids are redacted from everything printed.

Usage:
  .venv/bin/python scripts/verify_mcp_status.py --dry-run
  .venv/bin/python scripts/verify_mcp_status.py [--connector NAME URL ID] [--no-bad-id]
      [--model ID] [--polls N] [--interval S] [--out FILE]

Without ``--connector`` the operator's admitted connectors (``settings.json``)
are used; with none admitted, only the sdk server is measured and Q6/Q7 are
reported as not reached.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claude_agent_sdk import (  # noqa: E402
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    SystemMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)
from claude_agent_sdk._cli_version import __cli_version__  # noqa: E402
from claude_agent_sdk._internal.transport.subprocess_cli import (  # noqa: E402
    SubprocessCLITransport,
)
from claude_agent_sdk._version import __version__ as sdk_version  # noqa: E402

from pptmstr import settings as app_settings  # noqa: E402
from pptmstr.settings import McpConnector  # noqa: E402

BUS = "probe"
BAD = "probe_bad_id"
BAD_ID = "mcpsrv_" + "0" * 26
STATUS_WORDS = {"connected", "failed", "needs-auth", "pending", "disabled"}
DEFAULT_MODEL = "claude-haiku-4-5-20251001"
DEADLINE_S = 420.0
PARK_S = 3.0
NESTED_TIMEOUT_S = 30.0


# -- what gets recorded --------------------------------------------------------

findings: dict[str, Any] = {
    "sdk": sdk_version,
    "cli_bundled": __cli_version__,
    "cli_reported": None,
    "init_frames": [],
    "reads": [],
    "nested": None,
    "tool_results": [],
    "post_hooks": [],
    "pre_hooks": [],
    "errors": [],
}
_tool_names: dict[str, str] = {}
_ids_to_redact: set[str] = set()


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if k == "id" and isinstance(v, str) else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, str):
        for ident in _ids_to_redact:
            value = value.replace(ident, "<redacted-id>")
    return value


def _summary(status: dict[str, Any]) -> list[dict[str, Any]]:
    """
    One line per server: the fields R1/R4 would carry, plus what shape came back.
    The tool list is cut to a count and its annotations, since a whole schema says
    nothing about health.
    """
    out = []
    for server in status.get("mcpServers", []):
        tools = server.get("tools")
        out.append(
            {
                "name": server.get("name"),
                "status": server.get("status"),
                "error": server.get("error"),
                "keys": sorted(server.keys()),
                "config": server.get("config"),
                "scope": server.get("scope"),
                "serverInfo": server.get("serverInfo"),
                "tool_count": None if tools is None else len(tools),
                "tool_names": None if tools is None else [t.get("name") for t in tools][:10],
            }
        )
    return out


async def read_status(client: ClaudeSDKClient, when: str, timeout: float = 65.0) -> dict[str, Any]:
    """
    One ``get_mcp_status`` with its latency and outcome, recorded under ``when``.

    The SDK's own 60 s control timeout raises a bare ``Exception``; the outer
    ``wait_for`` is only a backstop so a hang cannot outlive the run.
    """
    started = time.monotonic()
    entry: dict[str, Any] = {"when": when}
    try:
        status = await asyncio.wait_for(client.get_mcp_status(), timeout=timeout)
        entry["ok"] = True
        entry["servers"] = _summary(cast(dict[str, Any], status))
    except BaseException as exc:  # noqa: BLE001 - a probe records rather than raises
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        entry["ok"] = False
        entry["raised"] = f"{type(exc).__name__}: {exc}"
    entry["latency_s"] = round(time.monotonic() - started, 3)
    findings["reads"].append(entry)
    return entry


# -- options, and the containment check ---------------------------------------


def connectors_to_use(args: argparse.Namespace) -> list[McpConnector]:
    if args.connector:
        name, url, ident = args.connector
        return [McpConnector(name=name, url=url, id=ident)]
    return list(app_settings.load().admitted_connectors)


def mcp_servers(bus: Any, connectors: list[McpConnector], bad_id: bool) -> dict[str, Any]:
    """
    The sdk server plus each connector in the wire shape ``driver._mcp_servers``
    builds, and optionally one copy of the first connector with an id no account
    holds (Q7).
    """
    servers: dict[str, Any] = {BUS: bus}
    for connector in connectors:
        servers[connector.name] = {
            "type": "claudeai-proxy",
            "url": connector.url,
            "id": connector.id,
        }
    if bad_id and connectors:
        servers[BAD] = {"type": "claudeai-proxy", "url": connectors[0].url, "id": BAD_ID}
    return servers


def build_options(
    model: str, servers: dict[str, Any], hooks: Any, agents: dict[str, AgentDefinition]
) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        model=model,
        cwd=str(ROOT),
        permission_mode="dontAsk",
        max_turns=12,
        mcp_servers=servers,
        strict_mcp_config=True,
        agents=agents or None,
        hooks=hooks,
    )


def flag_values(argv: list[str], flag: str) -> list[str]:
    """
    Every value ``flag`` is given in ``argv``, in either form the SDK may build:
    the element after a bare ``flag``, or the text after ``flag=``. The match is on
    the whole flag name, so ``--plugin-dir-x=y`` is not ``--plugin-dir``. A bare
    ``flag`` last in ``argv`` has no value and adds none.
    """
    found: list[str] = []
    elements = iter(argv)
    for element in elements:
        if element == flag:
            following = next(elements, None)
            if following is not None:
                found.append(following)
        elif element.startswith(flag + "="):
            found.append(element[len(flag) + 1 :])
    return found


def has_flag(argv: list[str], flag: str) -> bool:
    """Whether ``flag`` is on ``argv`` at all, bare or as ``flag=value``."""
    return any(element == flag or element.startswith(flag + "=") for element in argv)


def argv_problems(argv: list[str], expected: set[str]) -> list[str]:
    """
    The containment property read off an argv: exactly one ``--mcp-config`` naming
    exactly ``expected``, ``--strict-mcp-config`` present, and no ``--plugin-dir``,
    each in either argv form. Returns the violations; empty is contained.
    """
    problems: list[str] = []
    configs = flag_values(argv, "--mcp-config")
    if len(configs) != 1:
        problems.append(f"--mcp-config appears {len(configs)} times")
    else:
        named = set(json.loads(configs[0])["mcpServers"])
        if named != expected:
            problems.append(f"--mcp-config names {sorted(named)}, expected {sorted(expected)}")
    if not has_flag(argv, "--strict-mcp-config"):
        problems.append("--strict-mcp-config absent")
    if has_flag(argv, "--plugin-dir"):
        problems.append("--plugin-dir present")
    return problems


def check_contained(options: ClaudeAgentOptions, expected: set[str]) -> list[str]:
    """
    The must-not-break property, checked on the argv the transport would run.

    Exactly one ``--mcp-config`` naming exactly ``expected``, ``--strict-mcp-config``
    present, and nothing else that could add a server: no plugin directory and no
    raw ``extra_args``. Returns the violations; empty is contained.
    """
    transport = SubprocessCLITransport(prompt="", options=options)
    transport._cli_path = "claude"
    problems = argv_problems(transport._build_command(), expected)
    if options.extra_args:
        problems.append(f"extra_args set: {options.extra_args}")
    return problems


# -- the run -------------------------------------------------------------------


def prompt_for(connector_tool: str | None) -> str:
    steps = [f"1. Call the tool mcp__{BUS}__status_now once, with no arguments."]
    if connector_tool:
        steps.append(
            "2. Use the Agent tool with subagent_type 'connector-caller' and the prompt "
            f"'Call the tool {connector_tool} once with the simplest arguments its schema "
            "allows, then report exactly what came back.'"
        )
    steps.append(f"{len(steps) + 1}. Reply with one line: what each step returned.")
    return (
        "This is an instrumentation run. Do exactly these steps, in order, and use no "
        "other tool:\n" + "\n".join(steps)
    )


async def run(args: argparse.Namespace) -> int:
    connectors = connectors_to_use(args)
    for connector in connectors:
        _ids_to_redact.add(connector.id)
    connector_names = {c.name for c in connectors}
    client_box: dict[str, ClaudeSDKClient] = {}
    background: list[asyncio.Task[Any]] = []

    @tool("status_now", "Returns the session's MCP server status, read live.", {})
    async def status_now(_args: dict[str, Any]) -> dict[str, Any]:
        # Q5 / O2: a control request sent from inside the handler of one.
        entry = await read_status(client_box["c"], "inside an sdk tool handler", NESTED_TIMEOUT_S)
        findings["nested"] = entry
        text = "ok" if entry.get("ok") else f"failed: {entry.get('raised')}"
        return {"content": [{"type": "text", "text": f"status read {text}"}]}

    bus = create_sdk_mcp_server(BUS, tools=[status_now])

    async def pre_tool_use(
        data: dict[str, Any], tool_use_id: str | None, ctx: Any
    ) -> dict[str, Any]:
        name = str(data.get("tool_name", ""))
        findings["pre_hooks"].append(
            {"tool": name, "agent_id": data.get("agent_id"), "tool_use_id": tool_use_id}
        )
        server = name.split("__")[1] if name.startswith("mcp__") and name.count("__") >= 2 else None
        if server in connector_names or server == BUS:
            # Q4: parked, as the gate parks an mcp__ call, and read meanwhile from
            # another task -- the shape a poll task would have.
            reader = asyncio.create_task(
                read_status(client_box["c"], f"while PreToolUse parked on {name}")
            )
            await asyncio.sleep(PARK_S)
            await reader
        if server in connector_names:
            return _decision("deny", "instrumentation run: connector calls are never made")
        if server == BUS or name in {"Agent", "Task"}:
            return _decision("allow", "instrumentation run")
        return _decision("deny", "instrumentation run: only the listed steps are allowed")

    async def post_tool_use(
        data: dict[str, Any], tool_use_id: str | None, ctx: Any
    ) -> dict[str, Any]:
        findings["post_hooks"].append(
            {
                "event": data.get("hook_event_name"),
                "tool": data.get("tool_name"),
                "agent_id": data.get("agent_id"),
                "tool_use_id": tool_use_id,
                "error": str(data.get("error"))[:200] if data.get("error") else None,
            }
        )
        return {}

    # Any: the SDK types each hook as taking its TypedDict input union, and these
    # read the payload as the plain dict it is on the wire.
    hooks: Any = {
        "PreToolUse": [HookMatcher(hooks=[cast(Any, pre_tool_use)], timeout=120)],
        "PostToolUse": [HookMatcher(hooks=[cast(Any, post_tool_use)])],
        "PostToolUseFailure": [HookMatcher(hooks=[cast(Any, post_tool_use)])],
    }
    agents = (
        {
            "connector-caller": AgentDefinition(
                description="Calls one connector tool and reports the result.",
                prompt="Do exactly what you are asked, with one tool call, then report.",
                model="haiku",
            )
        }
        if connectors
        else {}
    )
    servers = mcp_servers(bus, connectors, bad_id=not args.no_bad_id)
    options = build_options(args.model, servers, hooks, agents)
    problems = check_contained(options, set(servers))
    print(f"containment: {'held' if not problems else 'BROKEN ' + '; '.join(problems)}")
    print(f"servers passed: {sorted(servers)}")
    if problems:
        return 2
    if args.dry_run:
        return 0

    async with ClaudeSDKClient(options=options) as client:
        client_box["c"] = client
        first = await read_status(client, "after connect, before any turn")
        connector_tool = _first_connector_tool(first, connector_names)
        await client.query(prompt_for(connector_tool))
        in_flight_started = False
        stream = client.receive_messages()
        deadline = time.monotonic() + DEADLINE_S
        while time.monotonic() < deadline:
            try:
                message = await asyncio.wait_for(stream.__anext__(), timeout=90)
            except (TimeoutError, StopAsyncIteration):
                findings["errors"].append("stream went quiet or ended before a result")
                break
            if not in_flight_started and not isinstance(message, SystemMessage):
                # Q3: the first non-system message means a turn is being generated.
                in_flight_started = True
                background.append(
                    asyncio.create_task(read_status(client, "while a turn was in flight"))
                )
            _observe(message, connector_names)
            if isinstance(message, ResultMessage):
                break
        for task in background:
            await task
        for i in range(args.polls):
            await asyncio.sleep(args.interval)
            await read_status(client, f"after the turn, poll {i + 1}/{args.polls}")

    return 0


def _decision(decision: str, reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


def _first_connector_tool(entry: dict[str, Any], names: set[str]) -> str | None:
    for server in entry.get("servers", []):
        if server["name"] in names and server["status"] == "connected" and server["tool_names"]:
            return f"mcp__{server['name']}__{server['tool_names'][0]}"
    return None


def _observe(message: Any, connector_names: set[str]) -> None:
    if isinstance(message, SystemMessage) and message.subtype == "init":
        data = message.data
        findings["cli_reported"] = data.get("claude_code_version")
        findings["init_frames"].append(data.get("mcp_servers"))
    if isinstance(message, AssistantMessage):
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                _tool_names[block.id] = block.name
    if isinstance(message, (UserMessage, AssistantMessage)) and isinstance(message.content, list):
        for block in message.content:
            if isinstance(block, ToolResultBlock):
                name = _tool_names.get(block.tool_use_id, "?")
                findings["tool_results"].append(
                    {
                        "message": type(message).__name__,
                        "parent_tool_use_id": message.parent_tool_use_id,
                        "tool": name,
                        "is_connector": (
                            name.split("__")[1] in connector_names
                            if name.startswith("mcp__")
                            else False
                        ),
                        "is_error": block.is_error,
                        "content": str(block.content)[:200],
                    }
                )


# -- the report ----------------------------------------------------------------


def report() -> None:
    f = cast(dict[str, Any], _redact(findings))
    print(f"\nsdk {f['sdk']}  bundled cli {f['cli_bundled']}  cli reported {f['cli_reported']}")

    print("\n=== Q1 init frame mcp_servers ===")
    for frame in f["init_frames"]:
        for server in frame or []:
            word = server.get("status")
            known = "known word" if word in STATUS_WORDS else "NOT a McpServerConnectionStatus word"
            print(f"  {server.get('name')}: {word!r} ({known}) source={server.get('source')}")
    if not f["init_frames"]:
        print("  (no init frame seen)")

    print("\n=== Q2-Q5, Q7, Q8 get_mcp_status reads ===")
    for entry in f["reads"]:
        head = "ok" if entry["ok"] else f"RAISED {entry['raised']}"
        print(f"  [{entry['when']}] {head} in {entry['latency_s']}s")
        for server in entry.get("servers", []):
            print(
                f"    {server['name']}: {server['status']}"
                f" error={server['error']!r} tools={server['tool_count']} keys={server['keys']}"
            )
            print(f"      config={server['config']} scope={server['scope']}")
    nested = f["nested"]
    print(f"\nQ5 nested read from a tool handler: {'not reached' if nested is None else nested}")

    print("\n=== Q6 tool results, and which message carried each ===")
    for result in f["tool_results"]:
        print(f"  {result}")
    for hook in f["post_hooks"]:
        print(f"  hook {hook}")
    for hook in f["pre_hooks"]:
        print(f"  pre  {hook}")
    if f["errors"]:
        print(f"\nerrors: {f['errors']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1] if __doc__ else None)
    parser.add_argument("--connector", nargs=3, metavar=("NAME", "URL", "ID"))
    parser.add_argument("--no-bad-id", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--polls", type=int, default=3)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out")
    args = parser.parse_args()
    try:
        code = asyncio.run(run(args))
    except Exception as exc:  # noqa: BLE001 - report what was gathered before the failure
        findings["errors"].append(f"run raised {type(exc).__name__}: {exc}")
        code = 1
    if not args.dry_run:
        report()
        if args.out:
            Path(args.out).write_text(json.dumps(_redact(findings), indent=2, default=str))
            print(f"\nwrote {args.out}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
