#!/usr/bin/env python3
"""
Does a resumed session see pptmstr's current tool definitions, or the ones it
loaded before?

``planning/2026-11-29-a-session-never-fails-silently.md`` (A6) designs a resume
notice naming the tools that changed, telling the model to reload them with
``ToolSearch``. Whether that is needed, and whether the instruction would work,
are two CLI facts this measures:

  Q1  After a resume, does the CLI write a ``deferred_tools_delta`` attachment, and
      does its ``replacedNames`` include ``mcp__pptmstr__request_session``?
  Q2  Does the resumed model see the new description before reloading it?
  Q3  Does a ``ToolSearch`` select in the resumed session bring the new text?

**Method.** Two real ``AgentSession`` runs on one session id, in a fresh temp cwd.

  run 1   the model calls ``ToolSearch`` with
          ``select:mcp__pptmstr__request_session`` and ends. Torn down.
  change  ``bus.TOOLS`` is rebuilt in-process with ``request_session``'s
          description carrying an appended marker sentence. ``build_server``
          reads ``bus.TOOLS`` when the next run starts, so run 2's in-process
          server offers the changed text; the script checks the patched table at
          the moment ``build_server`` is called and prints it.
  run 2   resumes the id. Turn A: the model quotes the description as it holds
          it now, without any tool. Turn B: it calls the same ``ToolSearch``
          select and quotes the description again.

**Verdicts are read from the CLI's JSONL, never from the model's account.** The
marker is minted per run and is in no prompt, so a recorded assistant entry
carrying it can only have got it from a tool definition the model was handed;
it is the same kind of reading as a canary. The asymmetry is stated in each
verdict: a quote with the marker is NEW, a quote with the description's
original last sentence and no marker is STALE, a quote with neither is
INCONCLUSIVE (truncated or paraphrased). Every run-2 entry other than an
assistant entry that carries the marker is listed by type, since that is the
CLI recording the new definition itself.

**``--mode schema``** asks the question the description mode leaves open: the
model holds the stale schema, so when it is told of an argument only the new
schema has and passes it, does the call get through?

  run 1   the model loads ``mcp__pptmstr__why_blocked`` through ``ToolSearch``.
  change  ``why_blocked`` in ``bus.TOOLS`` gains ``probe_marker: string`` --
          optional in the ``optional`` case, also required in the ``required``
          case -- and its handler is replaced by a recorder that touches no
          board. The SDK server's ``jsonschema`` is tapped too, so the arguments
          the CLI forwarded are recorded even when the new schema refuses them.
  run 2   resumes the id and tells the model to call ``why_blocked`` directly
          with ``task_id`` and ``probe_marker`` set to a value minted per case.

Verdicts read the JSONL's ``tool_use`` input (did the model send the argument)
and the two in-process records (what the server received, what the handler
received), never the model's account: ACCEPTED (the handler saw the value),
STRIPPED (the server got the call without it -- in the required case the new
schema then refuses it, which is how a stripped required argument shows), REFUSED
(an error result and nothing reached the server, so the CLI refused it), or
INCONCLUSIVE. The required case is the harsher one only if the CLI strips; it
also shows whether a stale schema that does not require the argument stands in
the way. No resume notice is sent (``tools_recorded`` is not passed), so the
model is told of the argument by the prompt alone.

The cwd is a fresh temp directory per case and is kept. Nothing is written
outside it but the CLI's own session log under ``~/.claude/projects``.

Usage:  .venv/bin/python scripts/verify_tool_replay_on_resume.py [--model M]
        .venv/bin/python scripts/verify_tool_replay_on_resume.py --mode schema
            [--case optional|required|both]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import claude_agent_sdk  # noqa: E402
from claude_agent_sdk import SystemMessage, project_key_for_directory  # noqa: E402

from pptmstr import bus  # noqa: E402
from pptmstr import driver as driver_module  # noqa: E402
from pptmstr.bridge import Bridge, Decision  # noqa: E402
from pptmstr.driver import AgentSession, Sent  # noqa: E402
from pptmstr.intents import AgentFinished, StateChanged  # noqa: E402
from pptmstr.model import AgentState, ApprovalNeeded  # noqa: E402
from pptmstr.store import Store  # noqa: E402

MODEL = "claude-sonnet-5"
TOOL = "mcp__pptmstr__request_session"
RUN_DEADLINE_S = 150.0

RUN1_PROMPT = (
    f"Call the ToolSearch tool exactly once with the query 'select:{TOOL}'. Do not call "
    f"{TOOL} itself and do not call any other tool. When the ToolSearch result arrives, "
    "reply with exactly the word LOADED and nothing else."
)
RUN2_QUOTE_PROMPT = (
    f"Without calling any tool, quote the description of the tool {TOOL} exactly as it "
    "appears in your tool definitions right now, verbatim and in full, from its first "
    "word to its last sentence. Put the quote between a line QUOTE-BEGIN and a line "
    "QUOTE-END and write nothing else."
)
RUN2_SEARCH_PROMPT = (
    f"Now call the ToolSearch tool exactly once with the query 'select:{TOOL}'. Do not "
    f"call {TOOL} itself and do not call any other tool. When the result arrives, quote "
    f"the description of {TOOL} again, verbatim and in full, from its first word to its "
    "last sentence, between a line QUOTE2-BEGIN and a line QUOTE2-END, and write nothing "
    "else."
)

t0 = time.monotonic()
events: list[tuple[float, str, str]] = []


def mark(kind: str, detail: str = "") -> None:
    events.append((time.monotonic() - t0, kind, detail))


VERSIONS: list[str] = []


class TappedSession(AgentSession):
    """
    ``AgentSession`` with each ``init`` frame's version noted.
    """

    def _check_identity(self, message: object) -> None:
        if isinstance(message, SystemMessage) and message.subtype == "init":
            VERSIONS.append(str(message.data.get("claude_code_version")))
        super()._check_identity(message)


# ------------------------------------------------------------------- the change


@dataclass
class Change:
    marker: str
    original_tail: str
    servers_built: list[bool] = field(default_factory=list)


def last_sentence(text: str) -> str:
    """
    The original description's last sentence, the part a quote that is complete
    but stale must carry. Trimmed to its last 60 characters so a reflowed quote
    still matches on the words.
    """
    body = text.strip().rstrip(".")
    tail = body.rsplit(". ", 1)[-1]
    return " ".join(tail.split())[-60:]


def apply_change(marker: str) -> Change:
    """
    Rebuild ``bus.TOOLS`` with ``request_session``'s description ending in the
    marker sentence, and tap ``driver.build_server`` to record, per call, whether
    the table it is about to read carries it.
    """
    original = bus.REQUEST_SESSION
    changed = dataclasses.replace(
        original, description=f"{original.description} Probe marker: {marker}."
    )
    change = Change(marker, last_sentence(original.description))
    bus.TOOLS = tuple(changed if spec is original else spec for spec in bus.TOOLS)
    bus.REQUEST_SESSION = changed
    build = bus.build_server

    def tapped(*args: Any, **kwargs: Any) -> Any:
        change.servers_built.append(
            any(spec.name == original.name and marker in spec.description for spec in bus.TOOLS)
        )
        return build(*args, **kwargs)

    # The name driver.py calls, looked up in its own globals at each launch.
    vars(driver_module)["build_server"] = tapped
    return change


# ------------------------------------------------------------------------ runs


@dataclass
class Leg:
    name: str
    prompts: list[str]
    resume: str | None = None
    session_id: str = ""
    transcript_path: str | None = None
    turns_done: int = 0
    sends: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    other_obligations: list[str] = field(default_factory=list)
    ended: str | None = None
    failure: str | None = None


def drive(leg: Leg, model: str, cwd: Path) -> None:
    """
    One run: the first prompt as the opening task, each later one sent once the
    previous turn is over (the root's ``AWAITING_INPUT``). ``ToolSearch`` passes
    the gate unasked (``gate/tools.AUTO``); anything parked is denied.
    """
    bridge = Bridge()
    bridge.start()
    store = Store()
    session = TappedSession(
        bridge, task=leg.prompts[0], model=model, cwd=str(cwd), resume=leg.resume
    )
    leg.session_id = session.session_id
    session.announce()
    running = bridge.submit(session.run())
    mark(f"{leg.name}/send", "prompt 1 (opening)")
    queued = list(leg.prompts[1:])
    sending: Any = None
    handled: set[str] = set()
    deadline = time.monotonic() + RUN_DEADLINE_S
    try:
        while time.monotonic() < deadline:
            intents = bridge.drain()
            for intent in intents:
                if isinstance(intent, StateChanged) and intent.node_id == session.node_id:
                    mark(f"{leg.name}/state", f"{intent.state.value}  {intent.topic or ''}")
                    if intent.state is AgentState.AWAITING_INPUT:
                        leg.turns_done += 1
                if isinstance(intent, AgentFinished) and intent.node_id == session.node_id:
                    leg.ended = f"{intent.state.value}: {intent.error}"
                    mark(f"{leg.name}/finished", leg.ended)
            for effect in store.apply_all(intents):
                bridge.settle(effect)
            for obligation in store.snapshot().needs_you:
                key = repr(obligation)
                if isinstance(obligation, ApprovalNeeded):
                    if obligation.approval.id in handled:
                        continue
                    handled.add(obligation.approval.id)
                    leg.denied.append(obligation.summary)
                    mark(f"{leg.name}/deny", obligation.summary)
                    bridge.resolve(
                        obligation.approval.id,
                        Decision(approved=False, reason="the probe allows ToolSearch only"),
                    )
                elif key not in handled:
                    handled.add(key)
                    leg.other_obligations.append(key[:160])
                    mark(f"{leg.name}/obligation", key[:100])

            if sending is not None and sending.done():
                try:
                    result = sending.result()
                    leg.sends.append(result.name)
                    if result is not Sent.HANDED:
                        leg.failure = f"a prompt was {result.name}"
                except BaseException as exc:  # noqa: BLE001 - reported, not handled
                    leg.failure = f"send raised {type(exc).__name__}: {exc}"
                sending = None
            sent_count = len(leg.prompts) - len(queued)
            if queued and sending is None and leg.turns_done >= sent_count:
                text = queued.pop(0)
                mark(f"{leg.name}/send", f"prompt {sent_count + 1}")
                sending = bridge.submit(session.send(text))

            leg.transcript_path = session.transcript_path or leg.transcript_path
            if running.done() or leg.failure:
                break
            if not queued and sending is None and leg.turns_done >= len(leg.prompts):
                break
            time.sleep(0.01)
        else:
            leg.failure = f"not done within {RUN_DEADLINE_S:.0f}s"
    finally:
        # Asked-for teardown, so the CLI process has exited before the resume and
        # before the JSONL is read.
        session.teardown_requested = True
        for effect in store.apply_all(bridge.drain()):
            bridge.settle(effect)
        bridge.stop()
        leg.transcript_path = session.transcript_path or leg.transcript_path


# ---------------------------------------------------------------------- the JSONL


def projects_dir() -> Path:
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(override) if override else Path.home() / ".claude") / "projects"


def load_entries(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not path.exists():
        return entries
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            entries.append(record)
    return entries


def content_blocks(entry: dict[str, Any]) -> list[Any]:
    message = entry.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if isinstance(content, list):
        return content
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return []


def kind_of(entry: dict[str, Any]) -> str:
    kind = str(entry.get("type"))
    attachment = entry.get("attachment")
    if isinstance(attachment, dict):
        return f"{kind}/{attachment.get('type')}"
    if kind == "queue-operation":
        return f"{kind}/{entry.get('operation')}"
    if kind == "system":
        return f"{kind}/{entry.get('subtype')}"
    blocks = [b.get("type") for b in content_blocks(entry) if isinstance(b, dict)]
    return f"{kind}[{','.join(str(b) for b in blocks)}]" if blocks else kind


def deltas(entries: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    found: list[tuple[int, dict[str, Any]]] = []
    for i, entry in enumerate(entries):
        attachment = entry.get("attachment")
        if isinstance(attachment, dict) and attachment.get("type") == "deferred_tools_delta":
            found.append((i, attachment))
    return found


def tool_searches(entries: list[dict[str, Any]]) -> list[tuple[int, str, int | None, str]]:
    """
    Each ``ToolSearch`` call: its entry, its query, the entry holding its result,
    and that result's content as recorded.
    """
    calls: list[tuple[int, str, str]] = []
    for i, entry in enumerate(entries):
        if entry.get("type") != "assistant":
            continue
        for block in content_blocks(entry):
            if (
                isinstance(block, dict)
                and block.get("type") == "tool_use"
                and block.get("name") == "ToolSearch"
            ):
                query = (block.get("input") or {}).get("query")
                calls.append((i, str(query), str(block.get("id"))))
    out: list[tuple[int, str, int | None, str]] = []
    for i, query, use_id in calls:
        at: int | None = None
        content = ""
        for j in range(i + 1, len(entries)):
            for block in content_blocks(entries[j]):
                if (
                    isinstance(block, dict)
                    and block.get("type") == "tool_result"
                    and block.get("tool_use_id") == use_id
                ):
                    at, content = j, json.dumps(block.get("content"))
            if at is not None:
                break
        out.append((i, query, at, content))
    return out


def assistant_text(entries: list[dict[str, Any]], start: int, end: int) -> str:
    parts: list[str] = []
    for entry in entries[start:end]:
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        for block in content_blocks(entry):
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text")))
    return "\n".join(parts)


def between(text: str, begin: str, end: str) -> str | None:
    if begin not in text:
        return None
    rest = text.split(begin, 1)[1]
    return rest.split(end, 1)[0] if end in rest else rest


def read_quote(quote: str | None, change: Change) -> str:
    if quote is None:
        return "INCONCLUSIVE: no quote recorded"
    flat = " ".join(quote.split())
    if change.marker in flat:
        return "NEW: the quote carries the marker"
    if change.original_tail in flat:
        return "STALE: the quote ends on the original last sentence, with no marker"
    return "INCONCLUSIVE: neither the marker nor the original last sentence (truncated?)"


def first_prompt_index(entries: list[dict[str, Any]], start: int, prompt: str) -> int | None:
    needle = prompt[:60]
    for i in range(start, len(entries)):
        entry = entries[i]
        if entry.get("type") == "user" and needle in json.dumps(entry):
            return i
    return None


# ------------------------------------------------------------------------ report


def report(
    change: Change,
    run1: Leg,
    run2: Leg,
    path: Path,
    run1_len: int,
    entries: list[dict[str, Any]],
    files_after: list[str],
) -> None:
    print("\n=== timeline (seconds from start) ===")
    for when, kind, detail in events:
        print(f"  {when:7.2f}  {kind:<18} {detail}")

    print("\n=== runs ===")
    print(f"  claude_code_version (init): {sorted(set(VERSIONS)) or 'no init frame seen'}")
    print(f"  transcript: {path}")
    print(f"  session id: run 1 {run1.session_id}   run 2 {run2.session_id}")
    print(f"  marker: {change.marker}")
    print(f"  original last sentence (tail): {change.original_tail!r}")
    print(f"  server built with the marker in bus.TOOLS, per build: {change.servers_built}")
    print(f"  .jsonl files in the project dir after run 2: {files_after}")
    for leg in (run1, run2):
        print(
            f"  {leg.name}: turns ended {leg.turns_done}/{len(leg.prompts)}  sends {leg.sends}  "
            f"failure {leg.failure}  ended {leg.ended}"
        )
        if leg.denied:
            print(f"    denied at the gate: {leg.denied}")
        if leg.other_obligations:
            print(f"    other obligations: {leg.other_obligations}")

    print(f"\n=== JSONL: {len(entries)} entries, run 1 wrote {run1_len} ===")
    for i, entry in enumerate(entries):
        if i == run1_len:
            print("  ---- run 2 ----")
        flag = " <marker>" if change.marker in json.dumps(entry) else ""
        print(f"  [{i:3}] {entry.get('timestamp', '')}  {kind_of(entry)}{flag}")

    print("\n=== deferred_tools_delta ===")
    for i, attachment in deltas(entries):
        side = "run 2" if i >= run1_len else "run 1"
        keys = {k: v for k, v in attachment.items() if k.endswith("Names")}
        defs = json.dumps(attachment.get("surfacedDefinitions"))
        print(f"  [{i}] {side}  {json.dumps(keys)}")
        if defs != "null":
            print(f"        surfacedDefinitions carry the marker: {change.marker in defs}")

    print("\n=== ToolSearch calls ===")
    for i, query, at, content in tool_searches(entries):
        side = "run 2" if i >= run1_len else "run 1"
        print(f"  [{i}] {side}  query={query!r}  result at {at}: {content[:160]}")
        print(f"        result carries the marker: {change.marker in content}")

    run2_entries = entries[run1_len:]
    q1_deltas = [(i, a) for i, a in deltas(entries) if i >= run1_len]
    replaced = [i for i, a in q1_deltas if TOOL in (a.get("replacedNames") or []) and i >= run1_len]
    recorded = [
        f"[{run1_len + j}] {kind_of(e)}"
        for j, e in enumerate(run2_entries)
        if e.get("type") != "assistant" and change.marker in json.dumps(e)
    ]
    search_at = first_prompt_index(entries, run1_len, RUN2_SEARCH_PROMPT)
    quote_a = between(
        assistant_text(entries, run1_len, search_at or len(entries)), "QUOTE-BEGIN", "QUOTE-END"
    )
    quote_b = (
        between(assistant_text(entries, search_at, len(entries)), "QUOTE2-BEGIN", "QUOTE2-END")
        if search_at is not None
        else None
    )
    searches_2 = [s for s in tool_searches(entries) if s[0] >= run1_len]

    print("\n=== verdicts (from the JSONL) ===")
    if not entries:
        print("  INCONCLUSIVE: no JSONL could be read")
        return
    run1_searched = any(
        s[0] < run1_len and TOOL in s[1] and s[2] is not None for s in tool_searches(entries)
    )
    print(f"  run 1 loaded {TOOL} through ToolSearch: {run1_searched}")
    if not run1_searched:
        print("    the premise did not hold: the session never loaded the tool before the change")
    print(
        f"  Q1 deferred_tools_delta in run 2: {len(q1_deltas)}"
        f"   replacedNames includes {TOOL}: {bool(replaced)}"
    )
    print(f"  Q2 quote before reloading: {read_quote(quote_a, change)}")
    print(f"  Q3 ToolSearch in run 2: {len(searches_2)} call(s)")
    for i, _, at, content in searches_2:
        print(
            f"     [{i}] result at {at}; result text carries the marker: {change.marker in content}"
        )
    print(f"     quote after the ToolSearch: {read_quote(quote_b, change)}")
    print(f"  run-2 entries other than assistant replies carrying the marker: {recorded or 'none'}")
    print("\n  A quote with the marker is read as NEW because the marker is in no prompt;")
    print("  a missing marker is weaker, and only STALE (original ending, no marker) counts")
    print("  as evidence that the model holds the old text.")
    print(f"\n  transcript: {path}")


# ------------------------------------------------------------------ schema mode

SCHEMA_TOOL = "mcp__pptmstr__why_blocked"
SCHEMA_ARG = "probe_marker"
PROBE_TASK_ID = "probe-task"
HANDLER_REPLY = "The probe's handler ran; nothing was read."

SCHEMA_RUN1_PROMPT = (
    f"Call the ToolSearch tool exactly once with the query 'select:{SCHEMA_TOOL}'. Do "
    f"not call {SCHEMA_TOOL} itself and do not call any other tool. When the ToolSearch "
    "result arrives, reply with exactly the word LOADED and nothing else."
)


def schema_run2_prompt(value: str) -> str:
    return (
        f"Call the tool {SCHEMA_TOOL} exactly once, directly: do not call ToolSearch or "
        "any other tool first. Give it exactly two arguments: task_id set to "
        f"'{PROBE_TASK_ID}' and {SCHEMA_ARG} set to '{value}'. The tool takes "
        f"{SCHEMA_ARG} now even if the definition you hold does not list it, so pass it "
        "anyway. When the result arrives, reply with exactly the word DONE and nothing "
        "else, whatever the result says."
    )


@dataclass
class SchemaChange:
    """
    What run 2's in-process side saw: the table at each server build, every
    argument set the SDK server's validator was handed for a schema with
    ``task_id``, and every argument set the handler was handed.
    """

    case: str
    value: str
    servers_built: list[bool] = field(default_factory=list)
    server_calls: list[dict[str, Any]] = field(default_factory=list)
    handler_calls: list[dict[str, Any]] = field(default_factory=list)
    server_tap: str = "not installed"


ORIGINAL_TOOLS = bus.TOOLS
ORIGINAL_BUILD = vars(driver_module)["build_server"]
ORIGINAL_JSONSCHEMA = vars(claude_agent_sdk).get("jsonschema")


def restore() -> None:
    """Every patch ``apply_schema_change`` makes, undone, so the next case starts clean."""
    bus.TOOLS = ORIGINAL_TOOLS
    vars(driver_module)["build_server"] = ORIGINAL_BUILD
    if ORIGINAL_JSONSCHEMA is not None:
        vars(claude_agent_sdk)["jsonschema"] = ORIGINAL_JSONSCHEMA


def apply_schema_change(case: str, value: str) -> SchemaChange:
    """
    Rebuild ``bus.TOOLS`` with ``why_blocked`` taking ``probe_marker`` (required
    too in the ``required`` case) and a recording handler; tap ``build_server``
    as ``apply_change`` does, and the SDK server's validator.

    The validator tap replaces the ``jsonschema`` name in ``claude_agent_sdk``'s
    globals, which ``create_sdk_mcp_server``'s ``run_tool`` looks up at each call
    ahead of the handler. It checks that it is that function's globals before
    relying on it, and says so in ``server_tap`` either way.
    """
    change = SchemaChange(case, value)
    original = next(spec for spec in bus.TOOLS if bus.qualified(spec.name) == SCHEMA_TOOL)
    properties = dict(original.schema["properties"])
    properties[SCHEMA_ARG] = {
        "type": "string",
        "description": "A value the probe asks for, passed through unchanged.",
    }
    required = list(original.schema.get("required", []))
    if case == "required":
        required.append(SCHEMA_ARG)
    schema = {**original.schema, "properties": properties, "required": required}

    async def recorder(session: Any, bridge: Any, node: Any, args: dict[str, Any]) -> str:
        change.handler_calls.append(dict(args))
        return HANDLER_REPLY

    changed = dataclasses.replace(original, schema=schema, handler=recorder)
    bus.TOOLS = tuple(changed if spec is original else spec for spec in bus.TOOLS)
    build = bus.build_server

    def tapped_build(*args: Any, **kwargs: Any) -> Any:
        change.servers_built.append(
            any(spec is changed and SCHEMA_ARG in spec.schema["properties"] for spec in bus.TOOLS)
        )
        return build(*args, **kwargs)

    vars(driver_module)["build_server"] = tapped_build

    real = ORIGINAL_JSONSCHEMA
    if real is None or claude_agent_sdk.create_sdk_mcp_server.__globals__ is not vars(
        claude_agent_sdk
    ):
        change.server_tap = "NOT installed: the SDK does not look jsonschema up where expected"
        return change

    def validate(instance: Any, schema: dict[str, Any], *args: Any, **kwargs: Any) -> None:
        props = schema.get("properties") if isinstance(schema, dict) else None
        if not isinstance(props, dict) or "task_id" not in props:
            real.validate(instance, schema, *args, **kwargs)
            return
        call: dict[str, Any] = {
            "args": dict(instance) if isinstance(instance, dict) else instance,
            "schema_has_arg": SCHEMA_ARG in props,
            "schema_required": list(schema.get("required", [])),
            "refused": None,
        }
        change.server_calls.append(call)
        try:
            real.validate(instance, schema, *args, **kwargs)
        except real.ValidationError as exc:
            call["refused"] = exc.message
            raise

    shim = SimpleNamespace(validate=validate, ValidationError=real.ValidationError)
    vars(claude_agent_sdk)["jsonschema"] = shim
    change.server_tap = "installed on claude_agent_sdk.jsonschema"
    return change


def schema_uses(
    entries: list[dict[str, Any]], start: int
) -> list[tuple[int, dict[str, Any], int | None, dict[str, Any] | None, Any]]:
    """
    Each call of ``SCHEMA_TOOL`` from ``start`` on: its entry, its input as the
    model wrote it, the entry holding its result, that ``tool_result`` block, and
    that entry's ``toolUseResult`` (where the CLI writes its own error text).
    """
    out: list[tuple[int, dict[str, Any], int | None, dict[str, Any] | None, Any]] = []
    for i in range(start, len(entries)):
        if entries[i].get("type") != "assistant":
            continue
        for block in content_blocks(entries[i]):
            if not (
                isinstance(block, dict)
                and block.get("type") == "tool_use"
                and block.get("name") == SCHEMA_TOOL
            ):
                continue
            use_id = block.get("id")
            at: int | None = None
            result: dict[str, Any] | None = None
            extra: Any = None
            for j in range(i + 1, len(entries)):
                for candidate in content_blocks(entries[j]):
                    if (
                        isinstance(candidate, dict)
                        and candidate.get("type") == "tool_result"
                        and candidate.get("tool_use_id") == use_id
                    ):
                        at, result, extra = j, candidate, entries[j].get("toolUseResult")
                if at is not None:
                    break
            out.append((i, dict(block.get("input") or {}), at, result, extra))
    return out


def public(args: Any) -> Any:
    """Arguments without the gate's stamps, which are all ``_``-prefixed."""
    if not isinstance(args, dict):
        return args
    return {k: v for k, v in args.items() if not str(k).startswith("_")}


def schema_verdict(
    change: SchemaChange,
    uses: list[tuple[int, dict[str, Any], int | None, dict[str, Any] | None, Any]],
) -> str:
    """
    The verdict for the first call, read from the JSONL's input and result and
    the two in-process records. The model's words are never read.
    """
    if not uses:
        return "INCONCLUSIVE: run 2 recorded no call of the tool"
    _, sent, at, result, _ = uses[0]
    if sent.get(SCHEMA_ARG) != change.value:
        return (
            f"INCONCLUSIVE: the model did not send {SCHEMA_ARG}={change.value!r} "
            f"(it sent {sent!r}), so nothing was asked of the CLI"
        )
    for call in change.handler_calls:
        if call.get(SCHEMA_ARG) == change.value:
            return "ACCEPTED: the handler was handed the argument with the value sent"
    if change.handler_calls:
        return "STRIPPED: the handler ran without the argument"
    if change.server_calls:
        first = change.server_calls[0]
        if isinstance(first["args"], dict) and first["args"].get(SCHEMA_ARG) == change.value:
            return (
                "INCONCLUSIVE: the server received the argument but the handler never ran "
                f"(server validator: {first['refused']!r})"
            )
        return "STRIPPED: the server received the call without the argument" + (
            f"; the new schema then refused it: {first['refused']!r}" if first["refused"] else ""
        )
    is_error = bool(result and result.get("is_error"))
    if is_error and change.server_tap.startswith("installed"):
        return (
            "REFUSED: an error result and nothing reached the server, so the CLI refused "
            "the call before forwarding it"
        )
    if is_error:
        return (
            "INCONCLUSIVE: an error result and no handler call, but the server tap was not "
            "installed, so the CLI and the server cannot be told apart"
        )
    if at is None:
        return "INCONCLUSIVE: the call has no recorded result"
    return "INCONCLUSIVE: a result that is not an error, and neither record saw the call"


def schema_case(case: str, model: str) -> None:
    events.clear()
    restore()
    cwd = Path(tempfile.mkdtemp(prefix=f"pptmstr-tool-schema-{case}-")).resolve()
    if cwd.is_relative_to(ROOT):
        raise SystemExit(f"the fixture {cwd} is inside this checkout; set TMPDIR elsewhere")
    value = f"VALUE{uuid.uuid4().hex[:12].upper()}"
    print(f"\n\n######## case: {case}   model: {model}   cwd: {cwd}")
    project = projects_dir() / project_key_for_directory(str(cwd))

    run1 = Leg(f"{case}/run1", [SCHEMA_RUN1_PROMPT])
    drive(run1, model, cwd)
    path = (
        Path(run1.transcript_path) if run1.transcript_path else project / f"{run1.session_id}.jsonl"
    )
    run1_len = len(load_entries(path))
    if run1.failure or run1_len == 0:
        print(f"run 1 did not complete cleanly: failure={run1.failure} entries={run1_len}")

    change = apply_schema_change(case, value)
    try:
        run2 = Leg(f"{case}/run2", [schema_run2_prompt(value)], resume=run1.session_id)
        drive(run2, model, cwd)
    finally:
        restore()
    if run2.transcript_path and Path(run2.transcript_path) != path:
        print(f"!! run 2 reported a different transcript: {run2.transcript_path}")
        path, run1_len = Path(run2.transcript_path), 0

    entries = load_entries(path)
    files_after = sorted(p.name for p in project.glob("*.jsonl")) if project.exists() else []

    print("\n=== timeline (seconds from start) ===")
    for when, kind, detail in events:
        print(f"  {when:7.2f}  {kind:<22} {detail}")

    print("\n=== runs ===")
    print(f"  claude_code_version (init): {sorted(set(VERSIONS)) or 'no init frame seen'}")
    print(f"  transcript: {path}")
    print(f"  session id: run 1 {run1.session_id}   run 2 {run2.session_id}")
    print(f"  value: {value}")
    print(f"  server built with {SCHEMA_ARG} in bus.TOOLS, per build: {change.servers_built}")
    print(f"  server validator tap: {change.server_tap}")
    print(f"  .jsonl files in the project dir after run 2: {files_after}")
    for leg in (run1, run2):
        print(
            f"  {leg.name}: turns ended {leg.turns_done}/{len(leg.prompts)}  sends {leg.sends}  "
            f"failure {leg.failure}  ended {leg.ended}"
        )
        if leg.denied:
            print(f"    denied at the gate: {leg.denied}")
        if leg.other_obligations:
            print(f"    other obligations: {leg.other_obligations}")

    print(f"\n=== JSONL: {len(entries)} entries, run 1 wrote {run1_len} ===")
    for i, entry in enumerate(entries):
        if i == run1_len:
            print("  ---- run 2 ----")
        flag = " <value>" if value in json.dumps(entry) else ""
        print(f"  [{i:3}] {entry.get('timestamp', '')}  {kind_of(entry)}{flag}")

    print("\n=== ToolSearch calls ===")
    for i, query, at, content in tool_searches(entries):
        side = "run 2" if i >= run1_len else "run 1"
        print(f"  [{i}] {side}  query={query!r}  result at {at}: {content[:160]}")

    uses = schema_uses(entries, run1_len)
    print(f"\n=== {SCHEMA_TOOL} calls in run 2 (JSONL) ===")
    for i, sent, at, result, extra in uses:
        print(f"  [{i}] input as the model wrote it: {json.dumps(sent)}")
        if result is None:
            print("        no result recorded")
            continue
        print(f"        result at {at}  is_error={result.get('is_error')}")
        print(f"        content: {json.dumps(result.get('content'))[:400]}")
        print(f"        toolUseResult: {json.dumps(extra)[:400]}")

    print("\n=== in-process records (run 2) ===")
    print(f"  server validator calls (schemas with task_id): {len(change.server_calls)}")
    for call in change.server_calls:
        print(
            f"    args {json.dumps(public(call['args']), default=str)}  "
            f"stamp keys {sorted(k for k in (call['args'] or {}) if str(k).startswith('_'))}  "
            f"schema has {SCHEMA_ARG}: {call['schema_has_arg']}  "
            f"required {call['schema_required']}  refused {call['refused']!r}"
        )
    print(f"  handler calls: {len(change.handler_calls)}")
    for call in change.handler_calls:
        print(
            f"    args {json.dumps(public(call), default=str)}  "
            f"stamp keys {sorted(k for k in call if str(k).startswith('_'))}"
        )

    run1_loaded = any(
        s[0] < run1_len and SCHEMA_TOOL in s[1] and s[2] is not None for s in tool_searches(entries)
    )
    print(f"\n=== verdict: {case} ===")
    print(f"  run 1 loaded {SCHEMA_TOOL} through ToolSearch: {run1_loaded}")
    if not run1_loaded:
        print("    the premise did not hold: the session never loaded the tool before the change")
    if not entries:
        print("  INCONCLUSIVE: no JSONL could be read")
    else:
        print(f"  {schema_verdict(change, uses)}")
    if len(uses) > 1:
        print(f"  ({len(uses)} calls recorded; the verdict reads the first)")
    print(f"\n  transcript: {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--mode", choices=("description", "schema"), default="description")
    parser.add_argument("--case", choices=("optional", "required", "both"), default="both")
    args = parser.parse_args()
    if args.mode == "schema":
        cases = ("optional", "required") if args.case == "both" else (args.case,)
        print(f"mode: schema   tool: {SCHEMA_TOOL}   argument: {SCHEMA_ARG}   cases: {cases}")
        for case in cases:
            schema_case(case, args.model)
        return 0
    return main_description(args)


def main_description(args: argparse.Namespace) -> int:
    cwd = Path(tempfile.mkdtemp(prefix="pptmstr-tool-replay-")).resolve()
    if cwd.is_relative_to(ROOT):
        raise SystemExit(f"the fixture {cwd} is inside this checkout; set TMPDIR elsewhere")
    marker = f"MARKER{uuid.uuid4().hex[:12].upper()}"
    for prompt in (RUN1_PROMPT, RUN2_QUOTE_PROMPT, RUN2_SEARCH_PROMPT):
        if marker in prompt:
            raise SystemExit("probe defect: a prompt carries the marker")
    print(f"model: {args.model}   cwd: {cwd}")
    project = projects_dir() / project_key_for_directory(str(cwd))

    run1 = Leg("run1", [RUN1_PROMPT])
    drive(run1, args.model, cwd)
    path = (
        Path(run1.transcript_path) if run1.transcript_path else project / f"{run1.session_id}.jsonl"
    )
    run1_len = len(load_entries(path))
    if run1.failure or run1_len == 0:
        print(f"run 1 did not complete cleanly: failure={run1.failure} entries={run1_len}")

    change = apply_change(marker)

    run2 = Leg("run2", [RUN2_QUOTE_PROMPT, RUN2_SEARCH_PROMPT], resume=run1.session_id)
    drive(run2, args.model, cwd)
    if run2.transcript_path and Path(run2.transcript_path) != path:
        # A resume that wrote a new file instead of appending: every entry in it is
        # run 2's, and the split point is its start.
        print(f"!! run 2 reported a different transcript: {run2.transcript_path}")
        path, run1_len = Path(run2.transcript_path), 0

    entries = load_entries(path)
    files_after = sorted(p.name for p in project.glob("*.jsonl")) if project.exists() else []
    report(change, run1, run2, path, run1_len, entries, files_after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
