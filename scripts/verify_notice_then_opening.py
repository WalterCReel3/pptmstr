#!/usr/bin/env python3
"""
Does the CLI take the mode notice and the opening text, sent back to back at
connect, as two turns run in order?

``AgentSession.run`` sends a resumed session whose gate or containment moved a
notice (``mode_change_notice``, by ``wake``) and then the operator's opening
text (by ``send``): two consecutive ``client.query`` calls before anything is
read from the CLI. ``send``'s docstring says a query while a turn runs is
supported; nobody had watched the bundled CLI take two at connect. The CLI may
run them as two turns (intended), treat the second as an interruption of the
first, or take both as one turn.

**The path driven is production's, not a copy of it.** Two launches through
``AgentSession`` against a real ``Bridge``, in a fresh temporary cwd:

  seed    fresh session, one turn, closed. Exists to be resumed.
  resume  ``resume=<seed id>``, ``last_ran=LastRan(PERMISSIVE, False)``, run under
          STRICT and not contained, ``message=OPENING``. So ``run`` itself builds
          and sends the notice, then the opening -- nothing here sends either.

The only instrument is a tap on ``_check_identity``, which ``run`` calls with
every raw SDK message before anything else touches it. Approvals are refused
at once: the notice invites no tool call and the opening forbids one, and a
call parked on nobody would stall the turn being measured.

**Verdicts**, from the resume leg's raw messages:

  TWO-TURNS-IN-ORDER  two ResultMessages, neither an error nor aborted; the
                      canary is in the second turn's text and not the first's
  INTERRUPTED         the first ResultMessage is aborted (terminal_reason
                      ``aborted_*``) or an error, and a second follows
  MERGED              one ResultMessage only, and the canary is in it
  REORDERED           two clean turns, but the canary is in the first
  INCONCLUSIVE        anything else; the timeline says what was seen

Needs a logged-in ``claude`` CLI and the network. Each run costs two short
turns plus the resumed one.

Usage:  .venv/bin/python scripts/verify_notice_then_opening.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    UserMessage,
)

from pptmstr.bridge import Bridge, Decision  # noqa: E402
from pptmstr.driver import AgentSession, LastRan, mode_change_notice  # noqa: E402
from pptmstr.gate.policy import Policy  # noqa: E402
from pptmstr.model import ApprovalNeeded  # noqa: E402
from pptmstr.store import Store  # noqa: E402
from pptmstr.transcript import SegmentKind  # noqa: E402

CANARY = "BANANA"
SEED_PROMPT = "Reply with exactly the word READY and nothing else. Do not call any tool."
OPENING = (
    f"Reply with exactly the word {CANARY} and nothing else. "
    "Do not call any tool. Do not mention any earlier message."
)
BEFORE = LastRan(policy=Policy.PERMISSIVE, contained=False)
NOW_POLICY = Policy.STRICT
NOW_CONTAINED = False

DEADLINE_S = 240.0
# How long to keep reading after the first result for a second, and after the
# second for a third that would say something else happened.
SECOND_WAIT_S = 90.0
SETTLE_S = 15.0


@dataclass
class Turn:
    """The assistant text read before one ResultMessage, and that result."""

    texts: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    result: ResultMessage | None = None

    def text(self) -> str:
        return " ".join(self.texts) + " " + ((self.result.result or "") if self.result else "")


@dataclass
class Tap:
    t0: float
    timeline: list[tuple[float, str, str]] = field(default_factory=list)
    turns: list[Turn] = field(default_factory=lambda: [Turn()])

    def mark(self, kind: str, detail: str = "") -> None:
        self.timeline.append((time.monotonic() - self.t0, kind, detail))

    def take(self, message: object) -> None:
        turn = self.turns[-1]
        if isinstance(message, SystemMessage):
            self.mark("system", message.subtype)
        elif isinstance(message, UserMessage):
            content = message.content
            shown = content if isinstance(content, str) else f"[{len(content)} blocks]"
            self.mark("user", _short(shown))
        elif isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    turn.texts.append(block.text)
                    self.mark("assistant/text", _short(block.text))
                elif isinstance(block, ToolUseBlock):
                    turn.tools.append(block.name)
                    self.mark("assistant/tool", block.name)
        elif isinstance(message, ResultMessage):
            turn.result = message
            self.mark(
                "RESULT",
                f"subtype={message.subtype} is_error={message.is_error} "
                f"terminal_reason={message.terminal_reason} num_turns={message.num_turns} "
                f"result={_short(message.result or '')!r}",
            )
            self.turns.append(Turn())
        else:
            self.mark(type(message).__name__)

    def results(self) -> list[Turn]:
        return [turn for turn in self.turns if turn.result is not None]


def _short(text: str, limit: int = 100) -> str:
    return text.strip().replace("\n", " ")[:limit]


class TappedSession(AgentSession):
    """An AgentSession whose every raw message is also handed to a Tap."""

    tap: Tap | None = None

    def _check_identity(self, message: object) -> None:
        if self.tap is not None:
            self.tap.take(message)
        super()._check_identity(message)


def drive(make: Callable[[Bridge], TappedSession], tap: Tap, *, want_results: int) -> TappedSession:
    """
    Run one launch on its own Bridge with the app's frame loop: drain, apply,
    settle, refuse every approval. Returns once ``want_results`` results are in
    and nothing more arrived for SETTLE_S, or the second has not come
    SECOND_WAIT_S after the first, or at DEADLINE_S.
    """
    bridge = Bridge()
    bridge.start()
    store = Store()
    session = make(bridge)
    session.tap = tap
    session.announce()
    running = bridge.submit(session.run())
    refused: set[str] = set()
    deadline = time.monotonic() + DEADLINE_S
    last_count = 0
    last_change = time.monotonic()
    try:
        while time.monotonic() < deadline:
            for effect in store.apply_all(bridge.drain()):
                bridge.settle(effect)
            for obligation in store.snapshot().needs_you:
                if isinstance(obligation, ApprovalNeeded) and obligation.approval.id not in refused:
                    refused.add(obligation.approval.id)
                    tap.mark("refused", obligation.summary)
                    bridge.resolve(
                        obligation.approval.id,
                        Decision(approved=False, reason="no tool calls in this probe"),
                    )
            count = len(tap.results())
            if count != last_count:
                last_count, last_change = count, time.monotonic()
            quiet = time.monotonic() - last_change
            if running.done():
                tap.mark("run", "session ended")
                break
            if count >= want_results and quiet > SETTLE_S:
                break
            if 0 < count < want_results and quiet > SECOND_WAIT_S:
                tap.mark("gave-up", f"{count} result(s), none more in {SECOND_WAIT_S:.0f}s")
                break
            time.sleep(0.01)
    finally:
        session.teardown_requested = True
        for effect in store.apply_all(bridge.drain()):
            bridge.settle(effect)
        bridge.stop()
    if running.done() and not running.cancelled() and running.exception() is not None:
        tap.mark("run-raised", repr(running.exception()))
    return session


def verdict(turns: list[Turn]) -> tuple[str, str]:
    def aborted(turn: Turn) -> bool:
        assert turn.result is not None
        reason = turn.result.terminal_reason or ""
        return turn.result.is_error or reason.startswith("aborted")

    if not turns:
        return "INCONCLUSIVE", "no ResultMessage arrived"
    first = turns[0]
    if len(turns) == 1:
        if CANARY in first.text() and not aborted(first):
            return "MERGED", "one turn answered both messages"
        return "INCONCLUSIVE", "one result, and the canary is not in it (or it aborted)"
    second = turns[1]
    if aborted(first):
        return "INTERRUPTED", "the first turn ended aborted or in error and a second followed"
    if aborted(second):
        return "INCONCLUSIVE", "the second turn ended aborted or in error"
    in_first, in_second = CANARY in first.text(), CANARY in second.text()
    if in_second and not in_first:
        return "TWO-TURNS-IN-ORDER", "notice answered first, opening second, both clean"
    if in_first and not in_second:
        return "REORDERED", "the opening was answered in the first turn"
    return "INCONCLUSIVE", f"canary in first={in_first} second={in_second}"


def main() -> int:
    notice = mode_change_notice(BEFORE, NOW_POLICY, NOW_CONTAINED)
    assert notice is not None, "the arrangement chosen must produce a notice"
    cwd = tempfile.mkdtemp(prefix="pptmstr-notice-probe-")
    print(f"cwd {cwd}")

    t0 = time.monotonic()
    seed_tap = Tap(t0)
    seed = drive(
        lambda bridge: TappedSession(bridge, task=SEED_PROMPT, cwd=cwd), seed_tap, want_results=1
    )
    seed_id = seed.session_id
    print(f"seed session {seed_id}: {len(seed_tap.results())} result(s)")
    _print_timeline("seed", seed_tap)
    seeded = [t for t in seed_tap.results() if t.result is not None and not t.result.is_error]
    if not seeded:
        print("\n=== verdict ===\n  INCONCLUSIVE: the seed session never finished a clean turn.")
        return 1

    tap = Tap(time.monotonic())
    resumed = drive(
        lambda bridge: TappedSession(
            bridge,
            task=SEED_PROMPT,
            cwd=cwd,
            resume=seed_id,
            policy=NOW_POLICY,
            message=OPENING,
            last_ran=BEFORE,
        ),
        tap,
        want_results=2,
    )

    notices = [s for s in resumed.transcript.segments() if s.kind is SegmentKind.NOTICE]
    prompts = [s for s in resumed.transcript.segments() if s.kind is SegmentKind.SYSTEM]
    print("\n=== what run() sent (pptmstr transcript) ===")
    print(f"  NOTICE segments: {len(notices)}; SYSTEM segments: {len(prompts)}")
    print("  notice text:")
    for line in notice.splitlines():
        print(f"    | {line}")
    print(f"  opening text: {OPENING!r}")

    _print_timeline("resume", tap)
    results = tap.results()
    print("\n=== turns (resume leg) ===")
    for i, turn in enumerate(results, 1):
        assert turn.result is not None
        print(
            f"  turn {i}: terminal_reason={turn.result.terminal_reason} "
            f"is_error={turn.result.is_error} tools={turn.tools} "
            f"canary={CANARY in turn.text()} text={_short(turn.text(), 160)!r}"
        )
    name, why = verdict(results)
    if not notices:
        name, why = "INCONCLUSIVE", "run() sent no notice, so the path was not exercised"
    print(f"\n=== verdict ===\n  {name}: {why}")
    return 0


def _print_timeline(leg: str, tap: Tap) -> None:
    print(f"\n=== {leg} timeline (seconds from leg start) ===")
    for at, kind, detail in tap.timeline:
        print(f"  {at:7.2f}  {kind:<16} {detail}")


if __name__ == "__main__":
    raise SystemExit(main())
