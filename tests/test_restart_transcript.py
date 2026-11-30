"""
A restarted session's card keeps what the operator was reading
(planning/2026-11-25-a-mode-change-is-a-restart.md; the 2026-10-07 O4
"changed mode" display, as far as one line goes).

Every mode change is a restart (``app._restart_as``), and the successor is a
new ``AgentSession``. It is handed the transcript of the session it replaces
(``app._carried_transcript``) and opens its run with one line saying where the
restart happened and under which level it continues
(``Transcript.append_restart``), so the card neither blanks nor runs the two
runs together. A fresh launch is unchanged: a new transcript and no line.

**One announce per run.** The pool announces a session when it takes it
(``SessionPool._admit``), and ``run`` announced it again. The second
``AgentSpawned`` rebuilt the root's record whole -- after its launcher had
armed its grants and settled it -- and a held session's ``on_announced`` ran
twice. ``run`` now announces only a session nothing has.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock

from pptmstr import app
from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession, restart_line
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, AgentSpawned
from pptmstr.model import LaunchSpec, Restart
from pptmstr.pool import SessionPool
from pptmstr.settings import Settings
from pptmstr.store import Store
from pptmstr.transcript import SegmentKind, Transcript

TIMEOUT = 5.0


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


@pytest.fixture(autouse=True)
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def _until(what: Any, why: str) -> None:
    deadline = time.monotonic() + TIMEOUT
    while not what():
        assert time.monotonic() < deadline, why
        time.sleep(0.005)


# -- the line, and what it does to the turns ------------------------------------------


@pytest.mark.parametrize(
    ("was", "now", "words"),
    [
        (Policy.AUTONOMOUS, Policy.STRICT, "restarted under strict (narrowed from autonomous)"),
        (Policy.STRICT, Policy.AUTONOMOUS, "restarted under autonomous (widened from strict)"),
        (Policy.PERMISSIVE, Policy.PERMISSIVE, "restarted under permissive"),
    ],
)
def test_the_line_names_the_level_it_continues_under_and_the_one_it_left(
    was: Policy, now: Policy, words: str
) -> None:
    line = restart_line(Restart(was=was, was_contained=False), now)
    assert line == f"\n--- {words} ---\n"


def test_the_line_ends_the_earlier_runs_turn_and_drops_what_it_never_answered() -> None:
    """
    The earlier run was cut mid-turn with a prompt queued behind it. Neither
    is the successor's: its own notice opens its first turn, and that turn's
    prose is the successor's alone.
    """
    t = Transcript()
    t.append(SegmentKind.SYSTEM, "\nthe task\n")
    t.append(SegmentKind.OUTPUT, "the earlier run's words")
    t.append(SegmentKind.SYSTEM, "\nqueued behind it\n")
    assert t.turn_open()

    t.append_restart("\n--- restarted under strict (narrowed from permissive) ---\n")
    assert not t.turn_open(), "the earlier run's turn ended where the line begins"
    *_, line = t.segments()
    assert line.kind is SegmentKind.COMPACTION
    assert t.read(line.start, line.end).strip() == (
        "--- restarted under strict (narrowed from permissive) ---"
    )

    t.append(SegmentKind.NOTICE, "\nthe notice\n")
    assert t.turn_open() and t.turn_start() == t.published_length
    t.append(SegmentKind.OUTPUT, "the successor's words")
    assert t.turn_prose() == "the successor's words"
    t.end_turn()
    assert not t.turn_open(), "nothing queued by the earlier run opens a turn now"


def test_the_line_is_a_segment_of_its_own_on_either_side() -> None:
    t = Transcript()
    t.append(SegmentKind.COMPACTION, "\n--- context compacted; earlier reasoning discarded ---\n")
    t.append_restart("\n--- restarted under strict (narrowed from permissive) ---\n")
    t.append(SegmentKind.COMPACTION, "\n--- context compacted; earlier reasoning discarded ---\n")
    assert [s.kind for s in t.segments()] == [SegmentKind.COMPACTION] * 3


def test_on_a_transcript_nothing_was_sent_to_the_line_opens_no_turn() -> None:
    t = Transcript()
    t.append_restart("\n--- restarted under strict ---\n")
    t.append(SegmentKind.NOTICE, "\nthe notice\n")
    assert t.turn_start() == t.published_length


# -- through a real pool --------------------------------------------------------------


class _Script:
    """
    A fake ``ClaudeSDKClient`` per connect. The first run says one line and waits
    to be cancelled; every later one answers its notice and ends its turn.
    """

    def __init__(self) -> None:
        self.clients: list[_Client] = []
        self.session_id = ""
        # Run as the first client is left, which is inside the earlier run's
        # unwinding and before its end.
        self.first_exits: Callable[[], object] | None = None

    def __call__(self, **_: object) -> _Client:
        client = _Client(self, len(self.clients))
        self.clients.append(client)
        return client


class _Client:
    def __init__(self, script: _Script, number: int) -> None:
        self.script = script
        self.number = number
        self.queries: list[object] = []

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        if self.number == 0 and self.script.first_exits is not None:
            self.script.first_exits()
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        self.queries.append(prompt)

    async def get_context_usage(self) -> dict[str, object]:
        raise RuntimeError("no CLI attached")

    async def interrupt(self) -> None:
        return None

    async def receive_messages(self) -> Any:
        sid = self.script.session_id
        yield SystemMessage(
            subtype="init", data={"type": "system", "subtype": "init", "session_id": sid}
        )
        words = "the earlier run's words" if self.number == 0 else "the successor's words"
        yield AssistantMessage(content=[TextBlock(text=words)], model="claude-sonnet-5")
        if self.number == 0:
            await asyncio.Event().wait()
        yield ResultMessage(
            subtype="success",
            duration_ms=10,
            duration_api_ms=8,
            is_error=False,
            num_turns=1,
            session_id=sid,
        )


class _Fleet:
    """A real ``AppState`` and ``SessionPool`` over ``_Script``, noting every intent."""

    def __init__(self, bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.script = _Script()
        monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", self.script)
        monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
        self.seen: list[object] = []
        drain = bridge.drain

        def noting(max_items: int = 10_000) -> list[object]:
            taken = drain(max_items)
            self.seen.extend(taken)
            return taken  # type: ignore[return-value]

        bridge.drain = noting  # type: ignore[method-assign,assignment]
        self.state = app.AppState(store=Store(), bridge=bridge, settings=Settings())
        self.pool = SessionPool(bridge, cap=4)
        self.state.pool = self.pool
        self.work = tmp_path / "work"
        self.work.mkdir()

    def frame(self) -> None:
        app.apply_intents(self.state)

    def launch(self, policy: Policy) -> AgentSession:
        app._launch(
            self.state,
            LaunchSpec(task="the task", model="claude-sonnet-5", cwd=str(self.work), policy=policy),
        )
        _until(lambda: self.pool.sessions, "the launch never reached the pool")
        first = next(iter(self.pool.sessions.values()))
        self.script.session_id = first.session_id

        def said() -> bool:
            self.frame()
            rec = self.state.store.snapshot().nodes.get(first.node_id)
            return rec is not None and "the earlier run's words" in rec.transcript.text()

        _until(said, "the first run never said its line")
        return first

    def restarted(self, first: AgentSession) -> AgentSession:
        node = first.node_id

        def answered() -> bool:
            self.frame()
            now = self.pool.sessions.get(node)
            rec = self.state.store.snapshot().nodes.get(node)
            return (
                now is not None
                and now is not first
                and rec is not None
                and "the successor's words" in rec.transcript.text()
            )

        _until(answered, "the successor never answered")
        self.frame()
        return self.pool.sessions[node]

    def spawned(self, session: AgentSession) -> list[int]:
        return [
            i
            for i, it in enumerate(self.seen)
            if isinstance(it, AgentSpawned) and it.node_id == session.node_id
        ]


def test_a_brake_keeps_the_earlier_text_and_marks_where_the_restart_happened(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The must-not-break line, through the real ``_restart_as``, ``_go`` and pool:
    the card shows the earlier run's words, then the line, then the successor's
    notice and words, in that order, in the one transcript the record holds.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    earlier = fleet.state.store.snapshot().nodes[first.node_id].transcript

    app._revoke_policy(fleet.state, first.node_id)
    successor = fleet.restarted(first)

    rec = fleet.state.store.snapshot().nodes[first.node_id]
    assert successor.transcript is earlier and rec.transcript is earlier
    text = rec.transcript.text()
    marker = "--- restarted under strict (narrowed from permissive) ---"
    assert text.count(marker) == 1
    assert (
        text.index("the earlier run's words")
        < text.index(marker)
        < text.index("the successor's words")
    )
    (notice,) = fleet.script.clients[1].queries
    assert isinstance(notice, str)
    assert text.index(marker) < text.index(notice.splitlines()[0])
    # The successor's turn is its own: what it said, not the earlier run's.
    assert rec.transcript.turn_prose() == "the successor's words"


def test_nothing_the_earlier_run_writes_as_it_ends_lands_after_the_line(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The line is written when the successor's run starts, which the pool holds
    behind the earlier run's end, and not when the successor is built. Here
    the earlier run writes a line as its client is left, after the successor
    exists and before that run has ended.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    fleet.script.first_exits = lambda: first.transcript.append(
        SegmentKind.ERROR, "\nthe earlier run's last line\n"
    )
    app._revoke_policy(fleet.state, first.node_id)
    successor = fleet.restarted(first)

    ended = next(
        i
        for i, it in enumerate(fleet.seen)
        if isinstance(it, AgentFinished) and it.node_id == first.node_id
    )
    assert fleet.spawned(successor)[-1] > ended
    text = successor.transcript.text()
    assert text.index("the earlier run's last line") < text.index("--- restarted under strict")


def test_a_widen_restart_says_widened(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.STRICT)
    app._restart_as(fleet.state, first.node_id, Policy.PERMISSIVE)
    successor = fleet.restarted(first)
    text = successor.transcript.text()
    assert "--- restarted under permissive (widened from strict) ---" in text
    assert "the earlier run's words" in text


def test_a_fresh_launch_has_a_transcript_of_its_own_and_no_line(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    text = first.transcript.text()
    assert "restarted under" not in text
    assert [s for s in first.transcript.segments() if s.kind is SegmentKind.COMPACTION] == []


def test_a_resume_that_is_not_a_restart_carries_nothing(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Only a ``Restart`` is carried: a resume with the operator's own message
    is built as it always was.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    app._launch(
        fleet.state,
        LaunchSpec(
            task="the task",
            model="claude-sonnet-5",
            cwd=str(fleet.work),
            policy=Policy.PERMISSIVE,
            resume=first.session_id,
            message="carry on",
        ),
        origin="resume",
    )
    _until(
        lambda: fleet.pool.sessions.get(first.node_id) not in (None, first),
        "the resume never reached the pool",
    )
    resumed = fleet.pool.sessions[first.node_id]
    assert resumed.transcript is not first.transcript
    assert "restarted under" not in resumed.transcript.text()


# -- one announce per run -------------------------------------------------------------


def test_each_run_is_announced_once(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    assert len(fleet.spawned(first)) == 1
    app._revoke_policy(fleet.state, first.node_id)
    successor = fleet.restarted(first)
    assert len(fleet.spawned(successor)) == 2, "one for each run"


def test_a_held_sessions_launcher_hears_of_its_announce_once(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    A session the pool held behind an ending run is announced when it is
    admitted. ``run`` announcing it again called its ``on_announced`` a second
    time, and so emitted its launcher's grants, settle and links twice.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    heard: list[None] = []
    successor = AgentSession(bridge, "the task", cwd=str(fleet.work), resume=first.session_id)
    successor.on_announced = lambda: heard.append(None)

    async def submit() -> bool:
        return fleet.pool.submit(successor)

    assert bridge.submit(submit()).result(TIMEOUT)
    _until(lambda: len(fleet.script.clients) == 2, "the held session never connected")
    _until(lambda: fleet.script.clients[1].queries, "the held session never sent")
    assert len(heard) == 1


def test_a_run_nothing_announced_still_announces_itself(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``run`` outside a pool, as a caller with no pool starts one."""
    script = _Script()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", script)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(bridge, "the task", cwd=str(tmp_path))
    script.session_id = session.session_id
    running = bridge.submit(session.run())
    try:
        _until(lambda: session.announced, "run never announced the session")
    finally:
        running.cancel()
    seen = bridge.drain(10_000)
    assert sum(1 for it in seen if isinstance(it, AgentSpawned)) == 1
