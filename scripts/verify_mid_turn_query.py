#!/usr/bin/env python3
"""
Does a prompt sent in the middle of a turn join that turn, or run as its own?

``planning/2026-11-29-a-session-never-fails-silently.md`` (A4) holds the wake for a
session whose root is mid-turn. What that costs depends on this question: the
``Outbox`` docstring records that a prompt sent mid-turn ran as its own turn on CLI
2.1.226, and the evidence log behind A4 says the operator's messages often reached
the coordinator "beside a tool result" on 2.1.300. Both cannot be the rule for one
build.

**Method: ``scripts/verify_lead_turn_via_agent_session.py``'s.** A real
``AgentSession`` on a real ``Bridge``, driven by the frame loop of ``app.py`` less
the UI. The opening prompt asks for one foreground ``Bash`` call, ``sleep``, and a
fixed word once it returns. The gate parks the call; this script approves it (and
denies anything else). ``SEND_AFTER_S`` after the approval, while the sleep is
still running, a second prompt carrying a minted canary goes through
``AgentSession.send``, which is the operator's path and hands it to
``client.query``.

**The verdict is read from the CLI's JSONL and its timestamps, never from the
model's account.** The entry that carries the canary as a prompt is located,
and placed against the ``sleep`` call's ``tool_use`` and ``tool_result``:

  BEFORE-RESULT        the prompt is recorded before the tool_result: the CLI put
                       it into the running turn ahead of the result
  BESIDE-RESULT        the prompt is inside the tool_result entry, or follows it
                       with no assistant entry between: the running turn took it
                       next to the result, and the model answers both in one turn
  OWN-TURN             an assistant entry follows the tool_result before the
                       prompt does: turn 1 ended and the prompt opened a turn of
                       its own
  VOID                 the send was not mid-turn after all (handed after the
                       tool_result's timestamp, or not handed: ``HELD``/
                       ``DROPPED`` means the driver's outbox was measured, not
                       the CLI), or no sleep call was recorded
  INCONCLUSIVE         no entry carries the canary as a prompt

Corroboration, printed and not in the verdict: the stream's ``init`` frames and
``ResultMessage`` s with their times (the CLI sends an ``init`` before every turn,
``notes/2026-10-16-does-the-cli-start-turns-unprompted.md``), and whether the
replies carried the fixed word and the canary.

``claude_code_version`` is printed from the ``init`` frame.

**Two further modes** take the two cases the ``tool`` mode above (the default)
leaves open, which ``driver.Outbox``'s 2.1.300 model rests on (board task
``sf-outbox``). Each prints the SDK message order its session read, every
message with consecutive identical stream events folded into one line, and with
the moment the client took the canary marked in it (``on_handed``).

``--mode last-reply``: the opening prompt asks for long plain prose and no tool
call. The canary prompt is handed ``REPLY_SEND_AFTER_S`` after the reply's first
text delta, while it is still streaming. The run is read until a second
``ResultMessage`` or ``SETTLE_S`` of quiet after the first. Verdict, from the
result count and the JSONL:

  JOINED               one ResultMessage: the canary joined the turn, or was dropped
                       (the JSONL says which)
  OWN-TURN             two ResultMessages, and the JSONL has the canary as a prompt
                       followed by an assistant entry
  VOID                 not handed, handed after the first result, or the turn
                       called a tool (that is the ``tool`` mode's case)
  INCONCLUSIVE         anything else

``--mode order``: the ``tool`` mode's run, read on until ``SETTLE_S`` of quiet as
``last-reply`` is. Verdict, from the SDK message order between the hand-over
and the first ``ResultMessage`` after it:

  ASSISTANT-BEFORE-RESULT   a root ``AssistantMessage`` is read in that window
  NOT                       none is
  VOID                      the ``tool`` mode's reading of the JSONL is VOID
  INCONCLUSIVE              no ResultMessage follows the hand-over

``--mode injected`` (board task ``probe-injected``): a prompt handed while the CLI
runs a turn it injected itself. ``driver.Outbox`` counts a prompt handed "at rest"
as owing a result, and a result whose ``origin`` names an injected turn does not
pay it (``_answers_a_prompt``); sf-outbox2 part B changes that on the assumption,
measured here, that such a prompt joins the injected turn. The opening prompt has
the root launch one background ``Agent`` whose sub-agent runs a ``SUB_SLEEP_S``
Python sleep, end its turn at once, and, when the sub-agent's notification comes,
run a ``NOTE_SLEEP_S`` Python sleep in the foreground before replying. The gate
approves the ``Agent`` call and any Bash ``time.sleep`` call and denies the rest.
The canary is handed through ``AgentSession.send`` as soon as the ``init`` frame
of the turn after the first ``ResultMessage`` is read, which is before that
turn's first tool call. The run is read until two results after the hand-over,
or ``SETTLE_S`` of quiet after the first. Every ``ResultMessage`` is printed with
its ``origin``, and every JSONL entry carrying the canary (queue operations
included). Verdict, from the results after the hand-over, their origins and the
JSONL:

  JOINED-INJECTED      one result follows the hand-over and its origin names an
                       injected turn: that result is all the CLI sends for the
                       canary (the JSONL says whether it was attached or dropped)
  OWN-TURN             two follow: the injected one, then one of our own, and the
                       JSONL has the canary as a prompt followed by an assistant
                       entry
  VOID                 not handed; no injected turn followed the first result; the
                       hand-over came after the injected turn's result or after its
                       first root tool call
  INCONCLUSIVE         anything else, including a first result after the hand-over
                       whose origin is not an injected turn's

The cwd is a fresh temp directory and is kept for inspection. Nothing is written
outside it but the CLI's own session log under ``~/.claude/projects``.

Usage:  .venv/bin/python scripts/verify_mid_turn_query.py
                                        [--mode tool|last-reply|order|injected]
                                                        [--model M] [--sleep S]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    UserMessage,
    project_key_for_directory,
)

from pptmstr.bridge import Bridge, Decision  # noqa: E402
from pptmstr.driver import AgentSession, Sent  # noqa: E402
from pptmstr.intents import AgentFinished, StateChanged  # noqa: E402
from pptmstr.model import AgentState, ApprovalNeeded  # noqa: E402
from pptmstr.store import Store  # noqa: E402
from pptmstr.transcript import SegmentKind  # noqa: E402

MODEL = "claude-sonnet-5"
SLEEP_S = 25
# Long enough after the approval for the CLI to have started the command, short
# enough that the sleep is still running when the prompt is handed over.
SEND_AFTER_S = 5.0
DEADLINE_S = 180.0
FIRST_WORD = "FIRSTDONE"
# ``last-reply``: long enough after the first text delta that the reply is under
# way, short enough that ~800 words are still streaming.
REPLY_SEND_AFTER_S = 3.0
# ``last-reply`` and ``order``: quiet after a result before the run is taken to
# have sent all it will. A queued prompt run as its own turn starts at once.
SETTLE_S = 30.0
# ``injected``: the sub-agent's sleep outlasts the root's opening turn by a wide
# margin, so its notification starts a turn of its own rather than joining that
# one; the notified turn's sleep keeps it running past the hand-over.
SUB_SLEEP_S = 20
NOTE_SLEEP_S = 15
LAUNCH_WORD = "LAUNCHED"
NOTIFIED_WORD = "NOTIFIED"
MODES = ("tool", "last-reply", "order", "injected")
HANDOVER = "<< the client took the canary (on_handed) >>"

t0 = time.monotonic()
events: list[tuple[float, str, str]] = []


def mark(kind: str, detail: str = "") -> None:
    events.append((time.monotonic() - t0, kind, detail))


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class SeenResult:
    at: float
    wall: datetime
    index: int
    subtype: str
    origin: Any

    @property
    def injected(self) -> bool:
        """
        Whether the origin names a turn the CLI started itself: the rule
        ``driver._answers_a_prompt`` applies, restated so the probe does not move
        with the code it measures.
        """
        return isinstance(self.origin, Mapping) and self.origin.get("kind") not in (None, "human")


@dataclass
class Tap:
    versions: list[str] = field(default_factory=list)
    inits: list[float] = field(default_factory=list)
    results: list[float] = field(default_factory=list)
    # Every message read, in order, as (seconds, label, count): a run of identical
    # stream-event labels is one line with its count. HANDOVER is put in by the
    # send's on_handed, which runs on the same loop as the read, so its place
    # among the messages is the place the client took the canary.
    order: list[tuple[float, str, int]] = field(default_factory=list)
    first_text_at: float | None = None
    canary: str = ""
    # Every ResultMessage as it was read, with its place in ``order``.
    seen_results: list[SeenResult] = field(default_factory=list)
    # ``injected``: the ``init`` frame of the first turn after a result, and its
    # place in ``order``; the canary is handed once this is set.
    later_init_at: float | None = None
    later_init_index: int | None = None
    notifications: list[float] = field(default_factory=list)

    def note(self, label: str) -> None:
        last = self.order[-1] if self.order else None
        if last is not None and last[1] == label and label.startswith("StreamEvent"):
            self.order[-1] = (last[0], label, last[2] + 1)
        else:
            self.order.append((time.monotonic() - t0, label, 1))


TAP = Tap()


def blocks_of(content: object) -> str:
    if isinstance(content, str):
        return "str"
    if isinstance(content, list):
        return ",".join(type(b).__name__ for b in content)
    return type(content).__name__


def label_of(message: object) -> str:
    """
    The message's class and what narrows it, ``(sidechain)`` when it carries a
    ``parent_tool_use_id``, and ``<canary>`` on a user message that carries the
    canary: that is the prompt arriving on the stream, not the model's words.
    """
    side = " (sidechain)" if getattr(message, "parent_tool_use_id", None) else ""
    if isinstance(message, StreamEvent):
        event = message.event
        kind = str(event.get("type"))
        if kind == "content_block_delta":
            kind += f"/{event.get('delta', {}).get('type')}"
        elif kind == "content_block_start":
            kind += f"/{event.get('content_block', {}).get('type')}"
        return f"StreamEvent {kind}{side}"
    if isinstance(message, AssistantMessage):
        return f"AssistantMessage[{blocks_of(message.content)}]{side}"
    if isinstance(message, UserMessage):
        flag = " <canary>" if TAP.canary and TAP.canary in repr(message.content) else ""
        return f"UserMessage[{blocks_of(message.content)}]{side}{flag}"
    if isinstance(message, SystemMessage):
        return f"SystemMessage {message.subtype}"
    if isinstance(message, ResultMessage):
        return f"ResultMessage {message.subtype}"
    return type(message).__name__


def is_root_text_delta(message: object) -> bool:
    if not isinstance(message, StreamEvent) or message.parent_tool_use_id:
        return False
    event = message.event
    return (
        event.get("type") == "content_block_delta"
        and event.get("delta", {}).get("type") == "text_delta"
    )


class TappedSession(AgentSession):
    """
    ``AgentSession`` with each ``init`` frame's version and each result's time
    noted, and every message's label kept in order, off the hook the driver
    calls for every message it reads.
    """

    def _check_identity(self, message: object) -> None:
        TAP.note(label_of(message))
        if TAP.first_text_at is None and is_root_text_delta(message):
            TAP.first_text_at = time.monotonic() - t0
            mark("text/first", "the root's first text delta")
        now = time.monotonic() - t0
        if isinstance(message, SystemMessage) and message.subtype == "init":
            TAP.versions.append(str(message.data.get("claude_code_version")))
            TAP.inits.append(now)
            mark("init", f"claude_code_version={message.data.get('claude_code_version')}")
            if TAP.later_init_at is None and TAP.results:
                TAP.later_init_at = now
                TAP.later_init_index = len(TAP.order) - 1
        elif isinstance(message, SystemMessage) and message.subtype == "task_notification":
            TAP.notifications.append(now)
            mark("task_notification", str(message.data.get("status", "")))
        elif isinstance(message, ResultMessage):
            origin = getattr(message, "origin", None)
            TAP.results.append(now)
            TAP.seen_results.append(
                SeenResult(now, utc_now(), len(TAP.order) - 1, message.subtype, origin)
            )
            mark("result", f"subtype={message.subtype} origin={origin}")
        super()._check_identity(message)


def first_prompt(sleep_s: int) -> str:
    # CLI 2.1.300 refuses a shell `sleep N`, alone or chained, as a tool_use_error
    # before any approval is asked, so the wait is a Python one.
    return (
        "Run exactly the bash command "
        f"`python3 -c \"import time; time.sleep({sleep_s}); print('slept')\"` "
        "with the Bash tool, in the FOREGROUND: "
        "do not use run_in_background, do not add a trailing `&`, do not poll. When it "
        f"returns, reply with exactly the word {FIRST_WORD} and nothing else. Do not "
        "call any other tool and do not use any pptmstr board tool."
    )


def prose_prompt() -> str:
    return (
        "Write about 800 words of plain prose on the history of lighthouses, as "
        "continuous paragraphs with no headings and no lists. Do not call any tool, "
        "do not use any pptmstr board tool, and do not think at length first: start "
        "writing at once."
    )


def python_sleep(seconds: int) -> str:
    # 2.1.300 refuses a shell `sleep`; see ``first_prompt``.
    return f'python3 -c "import time; time.sleep({seconds}); print(1)"'


def injected_prompt() -> str:
    return (
        "Do exactly the following, in order.\n"
        "1. Call the Agent tool once, with subagent_type 'general-purpose', "
        "run_in_background set to true, and this prompt: 'Run exactly the bash command "
        f"`{python_sleep(SUB_SLEEP_S)}` with the Bash tool in the FOREGROUND (no "
        "run_in_background, no trailing &, no polling). When it returns, reply with the "
        "word SUBDONE and nothing else.'\n"
        "2. As soon as that call is accepted, end your turn by replying with exactly the "
        f"word {LAUNCH_WORD}. Do not wait for the sub-agent and do not check on it.\n"
        "3. Later, when you are notified that the background agent has finished, first "
        f"run exactly the bash command `{python_sleep(NOTE_SLEEP_S)}` with the Bash tool "
        "in the FOREGROUND, and when it returns reply with exactly the word "
        f"{NOTIFIED_WORD}.\n"
        "Call no other tool, and do not use any pptmstr board tool."
    )


def injected_allows(tool_name: str, raw_args: Any) -> bool:
    """
    ``injected``: the one background spawn and the Python sleeps, the root's
    and the sub-agent's. Anything else is denied, so the turns stay the shape
    the verdict reads.
    """
    if tool_name in ("Agent", "Task"):
        return True
    command = raw_args.get("command") if isinstance(raw_args, Mapping) else None
    return tool_name == "Bash" and isinstance(command, str) and "time.sleep" in command


def second_prompt(canary: str) -> str:
    return f"Reply with exactly the word {canary} and nothing else. Do not call any tool."


# ------------------------------------------------------------------------ the run


@dataclass
class Run:
    cwd: Path
    session_id: str = ""
    transcript_path: str | None = None
    approved_at: float | None = None
    approved_wall: datetime | None = None
    sent_at: float | None = None
    sent_wall: datetime | None = None
    sent: Sent | None = None
    send_error: str | None = None
    first_word_at: float | None = None
    canary_at: float | None = None
    ended: str | None = None
    denied: list[str] = field(default_factory=list)


def send_due(run: Run, mode: str) -> bool:
    now = time.monotonic() - t0
    if mode == "injected":
        return TAP.later_init_at is not None
    if mode == "last-reply":
        return TAP.first_text_at is not None and now - TAP.first_text_at >= REPLY_SEND_AFTER_S
    return run.approved_at is not None and now - run.approved_at >= SEND_AFTER_S


def settled(run: Run) -> bool:
    """
    ``last-reply`` and ``order``: the run has sent what it will. Two results is
    the most either question can see; one result after the send and
    ``SETTLE_S`` of quiet since it is the answer "one".
    """
    if run.sent_at is None:
        return False
    after = [at for at in TAP.results if at > run.sent_at]
    if len(TAP.results) >= 2:
        return True
    return bool(after) and time.monotonic() - t0 - after[-1] >= SETTLE_S


def settled_injected(run: Run) -> bool:
    """
    ``injected``: as ``settled``, counting only the results after the send,
    because the opening turn's result is always there before it.
    """
    if run.sent_at is None:
        return False
    sent_at = run.sent_at
    after = [at for at in TAP.results if at > sent_at]
    if len(after) >= 2:
        return True
    return bool(after) and time.monotonic() - t0 - after[-1] >= SETTLE_S


def opening_for(mode: str, sleep_s: int) -> str:
    if mode == "last-reply":
        return prose_prompt()
    if mode == "injected":
        return injected_prompt()
    return first_prompt(sleep_s)


def drive(run: Run, model: str, sleep_s: int, canary: str, mode: str = "tool") -> None:
    bridge = Bridge()
    bridge.start()
    store = Store()
    opening = opening_for(mode, sleep_s)
    session = TappedSession(bridge, task=opening, model=model, cwd=str(run.cwd))
    run.session_id = session.session_id
    session.announce()
    running = bridge.submit(session.run())
    what = {"last-reply": "the prose", "injected": "the background agent"}.get(mode, "the sleep")
    mark("send", f"opening prompt ({what})")

    sending: Any = None
    awaiting_after_canary = False
    handled: set[str] = set()
    scanned = 0
    deadline = time.monotonic() + DEADLINE_S
    try:
        while time.monotonic() < deadline:
            intents = bridge.drain()
            for intent in intents:
                if isinstance(intent, StateChanged) and intent.node_id == session.node_id:
                    mark("state/root", f"{intent.state.value}  {intent.topic or ''}")
                    if intent.state is AgentState.AWAITING_INPUT and run.canary_at is not None:
                        awaiting_after_canary = True
                if isinstance(intent, AgentFinished) and intent.node_id == session.node_id:
                    run.ended = f"{intent.state.value}: {intent.error}"
                    mark("AgentFinished/root", run.ended)
            for effect in store.apply_all(intents):
                bridge.settle(effect)

            for obligation in store.snapshot().needs_you:
                if not isinstance(obligation, ApprovalNeeded):
                    continue
                approval_id = obligation.approval.id
                if approval_id in handled:
                    continue
                handled.add(approval_id)
                summary = obligation.summary
                if mode == "injected":
                    allowed = injected_allows(
                        obligation.approval.tool_name, obligation.approval.raw_args
                    )
                    mark("approve" if allowed else "deny", summary)
                    if not allowed:
                        run.denied.append(summary)
                    bridge.resolve(
                        approval_id,
                        Decision(
                            approved=allowed,
                            reason=None if allowed else "the probe allows the spawn and sleeps",
                        ),
                    )
                elif run.approved_at is None and "sleep" in summary:
                    run.approved_at = time.monotonic() - t0
                    run.approved_wall = utc_now()
                    mark("approve", summary)
                    bridge.resolve(approval_id, Decision(approved=True))
                else:
                    run.denied.append(summary)
                    mark("deny", summary)
                    bridge.resolve(
                        approval_id,
                        Decision(approved=False, reason="the probe allows one sleep, nothing else"),
                    )

            published = session.transcript.published_length
            if published > scanned:
                for seg in session.transcript.segments():
                    if seg.end <= scanned or seg.kind is not SegmentKind.OUTPUT:
                        continue
                    text = session.transcript.read(seg.start, seg.end)
                    if FIRST_WORD in text and run.first_word_at is None:
                        run.first_word_at = time.monotonic() - t0
                        mark("reply/first", text.strip().replace("\n", " ")[:60])
                    if canary in text and run.canary_at is None:
                        run.canary_at = time.monotonic() - t0
                        mark("reply/canary", text.strip().replace("\n", " ")[:60])
                scanned = published

            if sending is None and send_due(run, mode):
                run.sent_at = time.monotonic() - t0
                run.sent_wall = utc_now()
                where = {
                    "last-reply": "mid-reply",
                    "injected": "at the injected turn's init",
                }.get(mode, "mid-sleep")
                mark("send", f"second prompt (canary), {where}")
                sending = bridge.submit(
                    session.send(second_prompt(canary), on_handed=lambda: TAP.note(HANDOVER))
                )
            if sending is not None and run.sent is None and run.send_error is None:
                if sending.done():
                    try:
                        run.sent = sending.result()
                        mark("send/returned", run.sent.name)
                    except BaseException as exc:  # noqa: BLE001 - reported, not handled
                        run.send_error = f"{type(exc).__name__}: {exc}"
                        mark("send/raised", run.send_error)

            run.transcript_path = session.transcript_path or run.transcript_path
            if running.done():
                mark("run", "session ended")
                break
            if mode == "tool" and awaiting_after_canary:
                break
            if mode == "injected":
                if settled_injected(run):
                    mark("settled", f"{len(TAP.results)} result(s)")
                    break
            elif mode != "tool" and settled(run):
                mark("settled", f"{len(TAP.results)} result(s)")
                break
            time.sleep(0.01)
    finally:
        # Asked-for teardown, so run()'s cancellation reports DONE and the CLI
        # process has exited before the JSONL is read.
        session.teardown_requested = True
        for effect in store.apply_all(bridge.drain()):
            bridge.settle(effect)
        bridge.stop()
        run.transcript_path = session.transcript_path or run.transcript_path


# ---------------------------------------------------------------------- the JSONL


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
    """
    The entry's type, and what narrows it: an attachment's type, a queue
    operation's operation, a system entry's subtype, or the block types a
    message holds.
    """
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


def parse_ts(entry: dict[str, Any]) -> datetime | None:
    raw = entry.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_assistant_reply(entry: dict[str, Any]) -> bool:
    return entry.get("type") == "assistant" and not entry.get("isSidechain")


def sleep_call(entries: list[dict[str, Any]]) -> tuple[int, str] | None:
    for i, entry in enumerate(entries):
        if entry.get("type") != "assistant":
            continue
        for block in content_blocks(entry):
            if (
                isinstance(block, dict)
                and block.get("type") == "tool_use"
                and block.get("name") == "Bash"
                and "sleep" in json.dumps(block.get("input"))
            ):
                return i, str(block.get("id"))
    return None


def result_of(entries: list[dict[str, Any]], tool_use_id: str) -> int | None:
    for i, entry in enumerate(entries):
        for block in content_blocks(entry):
            if (
                isinstance(block, dict)
                and block.get("type") == "tool_result"
                and block.get("tool_use_id") == tool_use_id
            ):
                return i
    return None


def prompt_entries(entries: list[dict[str, Any]], canary: str) -> list[int]:
    """
    Entries that carry the canary as something given to the model: a user entry
    or an attachment. A queue operation records the CLI's bookkeeping of the
    prompt and is printed, not counted; an assistant entry is the answer.
    """
    found: list[int] = []
    for i, entry in enumerate(entries):
        if entry.get("type") in ("assistant", "queue-operation"):
            continue
        if canary in json.dumps(entry):
            found.append(i)
    return found


def snippet(entry: dict[str, Any], width: int = 90) -> str:
    parts: list[str] = []
    for block in content_blocks(entry):
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append(str(block.get("text")))
        elif block.get("type") == "tool_use":
            parts.append(f"tool_use {block.get('name')} {json.dumps(block.get('input'))}")
        elif block.get("type") == "tool_result":
            parts.append(f"tool_result {json.dumps(block.get('content'))}")
    if not parts:
        attachment = entry.get("attachment")
        if isinstance(attachment, dict):
            parts.append(json.dumps(attachment))
        elif "content" in entry:
            parts.append(json.dumps(entry.get("content")))
    return " | ".join(parts).replace("\n", " ")[:width]


@dataclass
class Reading:
    verdict: str
    why: list[str]


def read_jsonl(entries: list[dict[str, Any]], run: Run, canary: str) -> Reading:
    if run.sent is not Sent.HANDED:
        state = run.sent.name if run.sent is not None else (run.send_error or "never sent")
        return Reading(
            "VOID",
            [f"the second prompt was {state}, so the CLI was never handed it mid-turn"],
        )
    call = sleep_call(entries)
    if call is None:
        return Reading("VOID", ["no Bash tool_use with `sleep` in the JSONL"])
    i_use, use_id = call
    i_result = result_of(entries, use_id)
    if i_result is None:
        return Reading("VOID", [f"the sleep's tool_use (entry {i_use}) has no tool_result"])
    result_ts = parse_ts(entries[i_result])
    why = [f"sleep tool_use at entry {i_use}, its tool_result at entry {i_result}"]
    if result_ts is not None and run.sent_wall is not None:
        lead = (result_ts - run.sent_wall).total_seconds()
        why.append(f"handed {lead:.2f}s before the tool_result's timestamp")
        if lead <= 0:
            return Reading("VOID", [*why, "the send was not mid-turn"])
    else:
        why.append("timestamps missing; mid-turn-ness of the send is not checked")

    carriers = prompt_entries(entries, canary)
    if not carriers:
        return Reading("INCONCLUSIVE", [*why, "no user or attachment entry carries the canary"])
    i_prompt = carriers[0]
    carrier = kind_of(entries[i_prompt])
    why.append(f"first entry carrying the canary as a prompt: {i_prompt} ({carrier})")
    if i_prompt < i_result:
        return Reading("BEFORE-RESULT", why)
    if i_prompt == i_result:
        return Reading("BESIDE-RESULT", [*why, "the canary is inside the tool_result entry itself"])
    between = [i for i in range(i_result + 1, i_prompt) if is_assistant_reply(entries[i])]
    if not between:
        return Reading(
            "BESIDE-RESULT", [*why, "no assistant entry between the tool_result and the prompt"]
        )
    texts = [snippet(entries[i], 40) for i in between]
    return Reading(
        "OWN-TURN",
        [*why, f"assistant entries {between} come first: {texts}"],
    )


def handover_index() -> int | None:
    for i, (_, label, _) in enumerate(TAP.order):
        if label == HANDOVER:
            return i
    return None


def is_root_assistant(label: str) -> bool:
    return label.startswith("AssistantMessage") and "(sidechain)" not in label


def tool_uses(entries: list[dict[str, Any]]) -> list[int]:
    return [
        i
        for i, entry in enumerate(entries)
        if entry.get("type") == "assistant"
        and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content_blocks(entry))
    ]


def read_last_reply(entries: list[dict[str, Any]], run: Run, canary: str) -> Reading:
    """
    ``last-reply``: the result count says whether the canary had a turn of its
    own; the JSONL says where the canary went and that no tool was called.
    """
    if run.sent is not Sent.HANDED:
        state = run.sent.name if run.sent is not None else (run.send_error or "never sent")
        return Reading("VOID", [f"the canary prompt was {state}, so the CLI was never handed it"])
    if run.denied:
        return Reading("VOID", [f"the turn asked the gate for a tool: {run.denied}"])
    carriers = prompt_entries(entries, canary)
    first_carrier = carriers[0] if carriers else len(entries)
    early = [i for i in tool_uses(entries) if i < first_carrier]
    if early:
        return Reading("VOID", [f"tool_use at JSONL entries {early}: that is the tool mode's case"])
    h = handover_index()
    if h is None:
        return Reading("VOID", ["no hand-over was marked in the SDK order"])
    results = [i for i, (_, label, _) in enumerate(TAP.order) if label.startswith("ResultMessage")]
    if any(r < h for r in results):
        return Reading("VOID", ["a ResultMessage was read before the hand-over: the turn was over"])
    first_result = results[0] if results else len(TAP.order)
    deltas = sum(
        count
        for _, label, count in TAP.order[h + 1 : first_result]
        if label == "StreamEvent content_block_delta/text_delta"
    )
    why = [
        f"{len(TAP.results)} ResultMessage(s); {len(TAP.inits)} init frame(s)",
        f"{deltas} root text delta(s) read between the hand-over and the first result"
        + ("" if deltas else ": the reply may have finished streaming before the hand-over"),
    ]
    on_stream = any("<canary>" in label for _, label, _ in TAP.order)
    why.append(f"a UserMessage carrying the canary on the SDK stream: {on_stream}")
    if carriers:
        i = carriers[0]
        answered = [j for j in range(i + 1, len(entries)) if is_assistant_reply(entries[j])]
        why.append(f"canary carried as a prompt at JSONL entry {i} ({kind_of(entries[i])})")
        why.append(f"assistant entries after it: {answered or 'none'}")
    else:
        answered = []
        why.append("no user or attachment entry carries the canary: dropped")
    if len(TAP.results) == 1:
        return Reading("JOINED", why)
    if len(TAP.results) == 2 and carriers and answered:
        return Reading("OWN-TURN", why)
    return Reading("INCONCLUSIVE", why)


def read_order(entries: list[dict[str, Any]], run: Run, canary: str) -> Reading:
    """
    ``order``: whether the root's model is read saying anything between the
    hand-over and the first result after it, which ``Outbox``'s R5 rule
    (``_Prompt.went_on``) takes as the sign the result covers the prompt.
    """
    placement = read_jsonl(entries, run, canary)
    if placement.verdict == "VOID":
        return Reading("VOID", [f"the tool mode's reading is VOID: {placement.why}"])
    h = handover_index()
    if h is None:
        return Reading("VOID", ["no hand-over was marked in the SDK order"])
    r = next(
        (i for i in range(h + 1, len(TAP.order)) if TAP.order[i][1].startswith("ResultMessage")),
        None,
    )
    if r is None:
        return Reading("INCONCLUSIVE", ["no ResultMessage was read after the hand-over"])
    window = [label for _, label, _ in TAP.order[h + 1 : r]]
    root = [i for i, label in enumerate(window) if is_root_assistant(label)]
    tool_result = next(
        (i for i, label in enumerate(window) if label.startswith("UserMessage[ToolResultBlock")),
        None,
    )
    why = [
        f"placement (tool mode): {placement.verdict}",
        f"{len(window)} line(s) between the hand-over (order {h}) and the result (order {r})",
        f"root AssistantMessages in that window: {[window[i] for i in root] or 'none'}",
        f"the sleep's tool_result UserMessage at window line: {tool_result}",
        "root AssistantMessages after it: "
        f"{sum(1 for i in root if tool_result is not None and i > tool_result)}",
        f"a UserMessage carrying the canary in the window: {any('<canary>' in w for w in window)}",
        f"{len(TAP.results)} ResultMessage(s) in all",
    ]
    return Reading("ASSISTANT-BEFORE-RESULT" if root else "NOT", why)


def turn_at(wall: datetime | None) -> str:
    """
    Which turn a JSONL timestamp falls in, counted by the results read before
    it: turn 1 ends with the first result. A JSONL timestamp is the CLI's clock
    and a result's is this process's, on one machine.
    """
    if wall is None:
        return "unknown (no timestamp)"
    ended = sum(1 for seen in TAP.seen_results if seen.wall <= wall)
    return f"turn {ended + 1}"


def canary_lines(entries: list[dict[str, Any]], canary: str) -> list[str]:
    """
    Every JSONL entry that holds the canary, with its kind (a queue operation's
    operation, an attachment's type), its turn, and whether it is the answer:
    printed so the attachment can be read, and not part of the verdict.
    """
    lines: list[str] = []
    for i, entry in enumerate(entries):
        if canary not in json.dumps(entry):
            continue
        role = "answer (model's words)" if is_assistant_reply(entry) else "carrier"
        lines.append(f"entry {i} {kind_of(entry)} in {turn_at(parse_ts(entry))}: {role}")
    return lines


def read_injected(entries: list[dict[str, Any]], run: Run, canary: str) -> Reading:
    """
    ``injected``: how many results follow the hand-over and what their origins
    say, against the JSONL's placing of the canary. One injected result and no
    more means the CLI sends nothing further for the canary, which is the case
    sf-outbox2 part B's "any result ends the owed turn" is built for.
    """
    if run.sent is not Sent.HANDED:
        state = run.sent.name if run.sent is not None else (run.send_error or "never sent")
        return Reading("VOID", [f"the canary prompt was {state}, so the CLI was never handed it"])
    h = handover_index()
    if h is None:
        return Reading("VOID", ["no hand-over was marked in the SDK order"])
    before = [seen for seen in TAP.seen_results if seen.index < h]
    after = [seen for seen in TAP.seen_results if seen.index > h]
    why = [
        "results: "
        + ", ".join(
            f"order {s.index} {s.subtype} origin={s.origin}"
            + (" (before the hand-over)" if s.index < h else "")
            for s in TAP.seen_results
        ),
        f"task_notification messages read at: {[round(t, 2) for t in TAP.notifications]}",
        f"hand-over at order {h}; the injected turn's init at order {TAP.later_init_index}",
    ]
    if any(seen.injected for seen in before):
        return Reading("VOID", [*why, "an injected turn had ended before the hand-over"])
    start = TAP.later_init_index if TAP.later_init_index is not None else h
    early = [
        label
        for _, label, _ in TAP.order[start:h]
        if is_root_assistant(label) and "ToolUseBlock" in label
    ]
    if early:
        return Reading("VOID", [*why, f"the turn had called a tool before the hand-over: {early}"])
    if not after:
        return Reading("INCONCLUSIVE", [*why, "no ResultMessage was read after the hand-over"])
    if not after[0].injected:
        # Either the turn that began at that init was not an injected one, or the
        # CLI stamps a turn the canary joined with the canary's origin. The Outbox
        # pays its count on such a result either way; read the JSONL to tell.
        return Reading(
            "INCONCLUSIVE",
            [
                *why,
                f"the first result after the hand-over has origin {after[0].origin}, "
                "not an injected turn's",
            ],
        )
    turn_tools = [
        label
        for _, label, _ in TAP.order[h : after[0].index]
        if is_root_assistant(label) and "ToolUseBlock" in label
    ]
    why.append(f"root tool calls in the injected turn after the hand-over: {turn_tools or 'none'}")
    carriers = prompt_entries(entries, canary)
    if carriers:
        i = carriers[0]
        answered = [j for j in range(i + 1, len(entries)) if is_assistant_reply(entries[j])]
        why.append(
            f"canary carried as a prompt at JSONL entry {i} ({kind_of(entries[i])}), "
            f"in {turn_at(parse_ts(entries[i]))}"
        )
        why.append(f"root assistant entries after it: {answered or 'none'}")
    else:
        answered = []
        why.append("no user or attachment entry carries the canary: dropped")
    queued = [
        kind_of(entry)
        for entry in entries
        if entry.get("type") == "queue-operation" and canary in json.dumps(entry)
    ]
    why.append(f"queue operations carrying the canary: {queued or 'none'}")
    if len(after) == 1:
        return Reading("JOINED-INJECTED", why)
    if len(after) == 2 and not after[1].injected and carriers and answered:
        return Reading("OWN-TURN", why)
    return Reading("INCONCLUSIVE", why)


# ------------------------------------------------------------------------ report


def print_order() -> None:
    print("\n=== SDK message order (seconds from start; xN folds N identical stream events) ===")
    for i, (at, label, count) in enumerate(TAP.order):
        times = f" x{count}" if count > 1 else ""
        print(f"  [{i:3}] {at:7.2f}  {label}{times}")


def report(
    run: Run,
    canary: str,
    path: Path | None,
    entries: list[dict[str, Any]],
    mode: str = "tool",
) -> None:
    print("\n=== timeline (seconds from start) ===")
    for at, kind, detail in events:
        print(f"  {at:7.2f}  {kind:<20} {detail}")

    print("\n=== run ===")
    print(f"  claude_code_version (init): {sorted(set(TAP.versions)) or 'no init frame seen'}")
    print(f"  session id: {run.session_id}")
    print(f"  cwd: {run.cwd}")
    print(f"  transcript: {path}")
    print(f"  canary: {canary}")
    second = run.sent.name if run.sent is not None else run.send_error or "not sent"
    print(f"  second prompt: {second}")
    if run.sent_wall is not None:
        print(f"  handed at (UTC): {run.sent_wall.isoformat()}")
    if run.denied:
        print(f"  denied at the gate: {run.denied}")
    if run.ended:
        print(f"  root ended: {run.ended}")

    if mode != "tool":
        print_order()

    if path is None or not entries:
        print("\n=== verdict ===")
        print("  INCONCLUSIVE: no JSONL could be read")
        return

    call = sleep_call(entries)
    # ``injected``: the whole session, because the notification and the spawn come
    # before the only root sleep.
    start = 0 if mode == "injected" else max((call[0] if call else 0) - 2, 0)
    print(f"\n=== JSONL entries from {start} ({len(entries)} in all) ===")
    for i in range(start, len(entries)):
        entry = entries[i]
        ts = entry.get("timestamp", "")
        flag = " <canary>" if canary in json.dumps(entry) else ""
        print(f"  [{i:3}] {ts}  {kind_of(entry):<34}{flag}  {snippet(entry, 70)!r}")

    print("\n=== corroboration (stream, not the verdict) ===")
    print(f"  init frames at: {[round(t, 2) for t in TAP.inits]}")
    print(f"  results at:     {[round(t, 2) for t in TAP.results]}")
    print(f"  {FIRST_WORD} in a reply: {run.first_word_at is not None}")
    print(f"  canary in a reply:  {run.canary_at is not None}")
    if mode == "injected":
        print("  results, with origin:")
        for seen in TAP.seen_results:
            print(f"    {seen.at:7.2f}  order {seen.index}  {seen.subtype}  origin={seen.origin}")
        print("  JSONL entries holding the canary:")
        for line in canary_lines(entries, canary) or ["none"]:
            print(f"    {line}")

    if mode == "injected":
        reading = read_injected(entries, run, canary)
        heading = "verdict, injected (results after the hand-over, their origins, the JSONL)"
    elif mode == "last-reply":
        reading = read_last_reply(entries, run, canary)
        heading = "verdict, last-reply (result count and the JSONL)"
    elif mode == "order":
        reading = read_order(entries, run, canary)
        heading = "verdict, order (SDK message order from the hand-over to the result)"
    else:
        reading = read_jsonl(entries, run, canary)
        heading = "verdict (from the JSONL and timestamps)"
    print(f"\n=== {heading} ===")
    print(f"  {reading.verdict}")
    for line in reading.why:
        print(f"    - {line}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--mode", choices=MODES, default="tool")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--sleep", type=int, default=SLEEP_S)
    args = parser.parse_args()
    if args.sleep <= SEND_AFTER_S + 5:
        parser.error(f"--sleep must exceed {SEND_AFTER_S + 5:.0f}s so the send lands mid-sleep")

    cwd = Path(tempfile.mkdtemp(prefix="pptmstr-mid-turn-")).resolve()
    if cwd.is_relative_to(ROOT):
        raise SystemExit(f"the fixture {cwd} is inside this checkout; set TMPDIR elsewhere")
    canary = f"CANARY{uuid.uuid4().hex[:10].upper()}"
    if canary in opening_for(args.mode, args.sleep):
        raise SystemExit("probe defect: the opening prompt carries the canary")
    TAP.canary = canary
    if args.mode == "injected":
        print(f"mode: injected   model: {args.model}")
        print(f"sub-agent sleep: {SUB_SLEEP_S}s   notified turn's sleep: {NOTE_SLEEP_S}s")
        print("send: at the init frame of the first turn after a result")
    elif args.mode == "last-reply":
        print(f"mode: last-reply   model: {args.model}")
        print(f"send after the first text delta: {REPLY_SEND_AFTER_S}s")
    else:
        if args.mode != "tool":
            print(f"mode: {args.mode}")
        print(f"model: {args.model}   sleep: {args.sleep}s   send after approval: {SEND_AFTER_S}s")

    run = Run(cwd)
    drive(run, args.model, args.sleep, canary, args.mode)

    path = (
        Path(run.transcript_path)
        if run.transcript_path
        else projects_dir() / project_key_for_directory(str(cwd)) / f"{run.session_id}.jsonl"
    )
    entries = load_entries(path) if path.exists() else []
    report(run, canary, path if path.exists() else None, entries, args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
