"""
A launch with no opening (``model.Restart``,
planning/2026-11-25-a-mode-change-is-a-restart.md R2): the connect sends the
restart's notice and nothing else, the run is said started when that notice is
handed over, and the notice says what ended and, after a narrowing, to wait.

**Not measured here, or anywhere yet:** whether a model handed only the notice
does wait (the record's O2; B7's probe is to read it from a real CLI). These
tests pin what is sent, never what the model does with it.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from claude_agent_sdk import ResultMessage, SystemMessage

from pptmstr import app, bus, commandbus, fleetsync
from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession, LastRan, mode_change_notice, restart_notice
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy, requires_containment
from pptmstr.intents import StateChanged
from pptmstr.model import AgentState, LaunchSpec, Restart
from pptmstr.templates import restart_lines
from pptmstr.transcript import SegmentKind
from pptmstr.waketext import PPTMSTR_SAYS

RESUMED = "11111111-2222-3333-4444-555555555555"
LADDER = tuple(Policy)
WAIT = "wait for the operator's next message"


def _init() -> SystemMessage:
    return SystemMessage(
        subtype="init", data={"type": "system", "subtype": "init", "session_id": RESUMED}
    )


def _result() -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=10,
        duration_api_ms=8,
        is_error=False,
        num_turns=1,
        session_id=RESUMED,
    )


class _Client:
    """Enough of ClaudeSDKClient for ``run()``, keeping every query in order."""

    def __init__(self, messages: list[object]) -> None:
        self._messages = messages
        self.queries: list[object] = []

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        self.queries.append(prompt)

    async def get_context_usage(self) -> dict[str, Any]:
        raise RuntimeError("no CLI attached")

    async def receive_messages(self) -> AsyncIterator[object]:
        for message in self._messages:
            yield message


def _drive(
    session: AgentSession, monkeypatch: pytest.MonkeyPatch, messages: list[object] | None = None
) -> _Client:
    client = _Client([_init(), _result()] if messages is None else messages)
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    return client


def _restarted(was: Policy, now: Policy, **over: object) -> AgentSession:
    contained = requires_containment(now)
    return AgentSession(
        Bridge(),
        task="the session's original task",
        resume=RESUMED,
        policy=now,
        containment=sandbox.containment_settings() if contained else None,
        message=Restart(was=was, was_contained=requires_containment(was)),
        **over,  # type: ignore[arg-type]
    )


# -- what the connect sends --------------------------------------------------------


@pytest.mark.parametrize("now", LADDER)
@pytest.mark.parametrize("was", LADDER)
def test_a_restart_sends_its_notice_and_nothing_else(
    was: Policy, now: Policy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    One query, pptmstr's, and never the task: sent again, it would read as the
    operator asking for the work a second time. The file's ``last_ran`` is not
    told on top of it, even where it differs from the run now.
    """
    # Outside pptmstr's own checkout, where an AUTONOMOUS run may start.
    session = _restarted(was, now, cwd=str(tmp_path), last_ran=LastRan(Policy.PERMISSIVE, True))
    client = _drive(session, monkeypatch)

    assert len(client.queries) == 1
    (sent,) = client.queries
    assert isinstance(sent, str)
    assert sent.startswith(PPTMSTR_SAYS + "\n")
    assert "the session's original task" not in sent
    region = session._write_region() if session.contained else None
    assert sent == restart_notice(session.message, now, session.contained, region)  # type: ignore[arg-type]


def test_the_notice_is_pptmstrs_line_and_the_task_is_never_the_operators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _restarted(Policy.AUTONOMOUS, Policy.STRICT)
    client = _drive(session, monkeypatch)
    (sent,) = client.queries
    t = session.transcript
    texts = [(seg.kind, t.read(seg.start, seg.end)) for seg in t.segments()]
    assert [kind for kind, text in texts if PPTMSTR_SAYS in text] == [SegmentKind.NOTICE]
    assert not any("> the session's original task" in text for _, text in texts)


def test_the_run_is_said_started_when_the_notice_is_handed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Once, and at the hand-over: ``on_started`` is what writes the session's
    file for the run (``app._note_started``), and a restart has no other
    opening for it to wait on. The root leaves SPAWNING by the same hand-over.
    """
    session = _restarted(Policy.STRICT, Policy.PERMISSIVE)
    seen: list[int] = []
    client: _Client | None = None

    def started() -> None:
        assert client is not None
        seen.append(len(client.queries))

    real = _Client.__init__

    def keep(self: _Client, messages: list[object]) -> None:
        nonlocal client
        real(self, messages)
        client = self

    monkeypatch.setattr(_Client, "__init__", keep)
    session.on_started = started
    _drive(session, monkeypatch)

    # Called after the client took the one query, and only once.
    assert seen == [1]
    states = [
        i.state
        for i in session.bridge.drain()
        if isinstance(i, StateChanged) and i.node_id == session.node_id
    ]
    assert AgentState.THINKING in states


def test_a_restart_that_never_connects_is_never_said_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A client whose query raises hands nothing over, so nothing is said started."""
    session = _restarted(Policy.STRICT, Policy.PERMISSIVE)
    told: list[bool] = []
    session.on_started = lambda: told.append(True)

    class _Refusing(_Client):
        async def query(self, prompt: object, session_id: str = "default") -> None:
            raise RuntimeError("transport closed")

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _Refusing([_init()]))
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    assert told == []


# -- what an opening still sends -----------------------------------------------------


def test_a_resume_with_an_opening_sends_exactly_what_it_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The must-not-break: the mode notice when the gate moved, then the message."""
    session = AgentSession(
        Bridge(),
        task="title",
        resume=RESUMED,
        policy=Policy.PERMISSIVE,
        message="ok, carry on",
        last_ran=LastRan(Policy.STRICT, False),
    )
    client = _drive(session, monkeypatch, [_init(), _result(), _result()])
    assert client.queries == [
        mode_change_notice(LastRan(Policy.STRICT, False), Policy.PERMISSIVE, False),
        "ok, carry on",
    ]


def test_a_fresh_launch_still_opens_with_its_task(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AgentSession(Bridge(), task="do the work")
    assert _drive(session, monkeypatch, [_init(), _result()]).queries == ["do the work"]


# -- what the notice says ------------------------------------------------------------


@pytest.mark.parametrize("now", LADDER)
@pytest.mark.parametrize("was", LADDER)
def test_the_notice_says_the_change_what_ended_and_to_wait_after_a_narrowing(
    was: Policy, now: Policy
) -> None:
    narrowed = LADDER.index(now) < LADDER.index(was)
    text = restart_notice(
        Restart(was=was, was_contained=requires_containment(was)), now, requires_containment(now)
    )
    assert text.startswith(PPTMSTR_SAYS + "\n")
    lines = text.splitlines()[1:]
    assert all(line.startswith("- ") for line in lines)
    # The operator changed the mode, and what it is now.
    assert "The operator" in lines[0]
    assert f"`{now.value}`" in lines[0]
    if was is not now:
        assert f"from `{was.value}` to `{now.value}`" in lines[0]
    else:
        assert "same mode" in lines[0]
    # What ended with the old process.
    assert "turn in progress" in text
    assert "approvals waiting for the operator were dropped" in text
    assert "every worker" in text
    # The sandbox and the gate as they now stand.
    sandboxed = "run inside a sandbox" in text and "do not run inside a sandbox" not in text
    assert sandboxed is requires_containment(now)
    # Wait after a narrowing, and only then.
    assert (WAIT in text) is narrowed
    assert ("Carry on" in text) is not narrowed


def _changed_tools() -> dict[str, str]:
    """A recorded fingerprint naming one tool whose digest is not this build's."""
    return {**bus.tools_fingerprint(commandbus.TOOLS), "request_session": "0" * 64}


def test_the_tools_text_sits_between_the_gate_and_the_closing_line() -> None:
    """
    Under the one ``PPTMSTR_SAYS`` and after the gate, so the instruction the
    notice closes with is still its last line, however long the tools text is.
    """
    tools = PPTMSTR_SAYS + "\n- a tools line\n  an indented line of a description"
    restart = Restart(Policy.AUTONOMOUS, True)
    bare = restart_notice(restart, Policy.STRICT, False).splitlines()
    told = restart_notice(restart, Policy.STRICT, False, tools=tools).splitlines()
    assert told == [
        *bare[:-1],
        "- a tools line",
        "  an indented line of a description",
        bare[-1],
    ]
    assert restart_notice(restart, Policy.STRICT, False, tools=None).splitlines() == bare


@pytest.mark.parametrize(
    ("was", "now"),
    [(was, now) for was in LADDER for now in LADDER if LADDER.index(now) < LADDER.index(was)],
)
def test_a_narrowing_restart_whose_tools_changed_ends_with_the_wait(
    was: Policy, now: Policy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The change is told once, and the wait stays the opening's last line: a
    block of tool definitions after "make no calls" would be the last thing the
    session reads before it decides what to do.
    """
    session = _restarted(was, now, cwd=str(tmp_path), tools_recorded=_changed_tools())
    (sent,) = _drive(session, monkeypatch).queries
    assert isinstance(sent, str)
    _, _, then = restart_lines(was, now)
    assert WAIT in then
    assert sent.endswith("\n- " + then)
    assert sent.count(PPTMSTR_SAYS) == 1
    assert sent.count("`mcp__pptmstr__request_session` changed") == 1
    assert sent.index("`mcp__pptmstr__request_session` changed") < sent.index(then)


def test_the_notice_comes_from_the_templates_wording() -> None:
    changed, ended, then = restart_lines(Policy.AUTONOMOUS, Policy.STRICT)
    text = restart_notice(Restart(Policy.AUTONOMOUS, True), Policy.STRICT, False)
    for line in (changed, ended, then):
        assert line in text


# -- what the shell records of a restart's opening -----------------------------------


def test_a_restart_leaves_the_files_last_message_alone() -> None:
    spec = LaunchSpec(
        task="title", model="m", resume=RESUMED, message=Restart(Policy.AUTONOMOUS, True)
    )
    change = fleetsync.launched(spec, RESUMED, Policy.STRICT, False, 1.0)
    assert "last_message" not in change.keys
    resumed = LaunchSpec(task="title", model="m", resume=RESUMED, message="carry on")
    assert fleetsync.launched(resumed, RESUMED, Policy.STRICT, False, 1.0).keys[
        "last_message"
    ] == fleetsync._message("carry on")


@pytest.mark.parametrize(
    ("message", "expected"),
    [(Restart(Policy.AUTONOMOUS, True), "what the operator last sent"), ("again", "again")],
)
def test_a_restart_leaves_what_the_window_last_sent(message: object, expected: str) -> None:
    submitted: list[object] = []
    state = SimpleNamespace(
        last_sent={RESUMED: "what the operator last sent"},
        gate_writes=threading.Lock(),
        fleet_writer=SimpleNamespace(submit=submitted.append),
    )
    session = SimpleNamespace(
        session_id=RESUMED, policy=Policy.STRICT, containment=None, subagent_cap=2
    )
    spec = LaunchSpec(task="title", model="m", resume=RESUMED, message=message)  # type: ignore[arg-type]
    app._note_started(state, spec, session)  # type: ignore[arg-type]
    assert state.last_sent[RESUMED] == expected
    assert len(submitted) == 1
