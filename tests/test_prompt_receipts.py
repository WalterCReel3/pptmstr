"""
Every operator message gets a receipt, and one that was not delivered says so and
comes back to the compose box (planning/2026-11-29-a-session-never-fails-silently.md,
A3).

A receipt records only what pptmstr saw. On CLI 2.1.300 a prompt handed during a
running turn is attached beside the next tool result and gets no turn of its own,
and the model may never act on it (planning/2026-11-29-a-session-never-fails-silently.md, A4). So
a prompt handed that way reads as handed during a running turn and is never marked
answered. Only a prompt that opened a turn of its own is marked answered, and only
by the result that ends that turn.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    SystemMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from pptmstr import transcript as tx
from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession, Sent
from pptmstr.gate.policy import Policy
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui.compose import ComposeState
from tests.conftest import draw_through
from tests.test_driver import _WAIT_BOUND_S, _caught_up, _Turns, _working, result

ROOT = ("s1", None)
"""The node ``tests.test_transcript_pane.session`` draws."""


def _run(
    monkeypatch: pytest.MonkeyPatch,
    scenario: Any,
    policy: Policy = Policy.STRICT,
    client: Any = None,
) -> tuple[AgentSession, _Turns, list[tuple[str, str]]]:
    """
    Run a session on a ``_Turns`` client that ``scenario(session, client)``
    drives, then end its stream. Returns the session, the client, and every
    ``(text, why)`` its transcript gave back as undelivered.
    """
    client = client or _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="first", cwd="/w", policy=policy)

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _caught_up(client)
        try:
            await scenario(session, client)
        finally:
            await client.feed.put(None)
            await running

    asyncio.run(main())
    given = [(each.text, each.why) for each in session.transcript.given_back(0)]
    assert session.transcript.given_back_count == len(given)
    return session, client, given


def _status(session: AgentSession, text: str) -> tx.Receipt:
    """The receipt of the one prompt line that reads ``> text``."""
    transcript = session.transcript
    found = [
        r
        for r in transcript.receipts()
        if transcript.read(0, r.line).rstrip("\n").endswith(f"> {text}")
    ]
    assert len(found) == 1, f"one receipt for {text!r}, found {found}"
    return found[0].status


# -- the reproductions -----------------------------------------------------------------


def test_a_prompt_handed_and_never_answered_before_the_run_ends_is_marked_and_given_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Handed between turns: the CLI took it and opened a turn for it, and the
    stream ended before that turn's result. Without a receipt, its ``> text``
    line would stand as though it had been read.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        assert _status(session, "second") is tx.Receipt.HANDED

    session, client, given = _run(monkeypatch, scenario)
    assert client.asked == ["first", "second"]
    assert "> second" in session.transcript.text()
    assert _status(session, "second") is tx.Receipt.UNANSWERED
    assert given == [("second", tx.receipt_line(tx.Receipt.UNANSWERED))]


def test_a_dropped_prompt_comes_back_to_the_box_and_is_not_only_a_log_line() -> None:
    """
    No session to take it: the pool answers ``DROPPED``. The text returns to
    the compose box with the reason, and the operator does not retype it.
    """
    from pptmstr import app

    state = _app_state(Sent.DROPPED)
    try:
        app._send(state, ROOT, "are you there")
        state.bridge.submit(_nothing()).result(timeout=5.0)
        app._read_sends(state)
        assert state.compose.replies[ROOT] == "are you there"
        assert state.compose.returned[ROOT] == app.NOT_CONNECTED
    finally:
        state.bridge.stop()


def test_a_prompt_sent_while_the_spawn_check_holds_the_start_comes_back_and_goes_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The operator's path, from the box through a real pool to its session, while
    that session's start is held in its spawn check: in the read of pptmstr's own
    trees (``region.own_trees``), which the first start in a process makes with
    git, held here until the test lets it go. With no client yet, the send is
    dropped: it writes no line and hands nothing over, and the text is back in the
    box. Sent again once the session reads its stream, it goes after the opening.
    """
    from pptmstr import app, region
    from pptmstr.pool import SessionPool

    entered = threading.Event()
    released = threading.Event()
    real = region.own_trees

    def held(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert released.wait(_WAIT_BOUND_S), "the test never let the start go"
        return real(*args, **kwargs)

    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.own_trees", held)
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    state = _app_state(None)
    state.fleet_writer = MagicMock()
    pool = SessionPool(state.bridge)
    state.pool = pool
    session = AgentSession(state.bridge, task="first", cwd="/w")
    node = session.node_id

    async def submit() -> bool:
        return pool.submit(session)

    try:
        assert state.bridge.submit(submit()).result(timeout=5.0)
        assert entered.wait(_WAIT_BOUND_S), "the start never reached its spawn check"
        app._send(state, node, "early")
        assert state.sends[-1][2].result(timeout=5.0) is Sent.DROPPED
        app._read_sends(state)
        assert state.compose.replies[node] == "early"
        assert state.compose.returned[node] == app.NOT_CONNECTED
        assert "> early" not in session.transcript.text()
        assert client.asked == []

        released.set()
        deadline = time.monotonic() + _WAIT_BOUND_S
        while not client.reading:
            assert time.monotonic() < deadline, "the session never got to a read of its stream"
            time.sleep(0.001)
        app._send(state, node, "early")
        assert state.sends[-1][2].result(timeout=5.0) is Sent.HANDED
        assert client.asked == ["first", "early"]
        assert state.last_sent[node[0]] == "early"
        assert _status(session, "early") is tx.Receipt.HANDED
    finally:
        released.set()
        state.bridge.submit(pool.shutdown()).result(timeout=pool.shutdown_bound_s + 5.0)
        state.bridge.stop()


# -- the receipts ----------------------------------------------------------------------


def test_a_prompt_that_opened_its_own_turn_reads_answered_once_that_turn_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        assert _status(session, "first") is tx.Receipt.HANDED
        await client.feed.put(_working())
        await client.feed.put(result())
        await _caught_up(client)
        assert _status(session, "first") is tx.Receipt.ANSWERED
        assert await session.send("second") is Sent.HANDED
        assert _status(session, "second") is tx.Receipt.HANDED
        await client.feed.put(_working("answering second"))
        await client.feed.put(result())
        await _caught_up(client)
        assert _status(session, "second") is tx.Receipt.ANSWERED

    _, _, given = _run(monkeypatch, scenario)
    assert given == []


def test_a_prompt_handed_during_a_running_turn_is_never_marked_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Measured on CLI 2.1.300: handed during a tool call, the CLI attaches it
    beside that call's result, and the model may never act on it. The stream
    is the measured one (``--mode order``): the tool result, the model going
    on, and the turn's one result, which covers both prompts. That result
    ending the turn is not evidence that the joined prompt was read, so it
    keeps the receipt that says what pptmstr knows; no second result comes.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(
            AssistantMessage(
                content=[ToolUseBlock(id="t1", name="Read", input={"file_path": "/w/x"})],
                model="m",
            )
        )
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        # Joined only once the tool result is read (rule D, sf-outbox2): until
        # then it may yet run as a turn of its own.
        assert _status(session, "second") is tx.Receipt.MID_TURN
        await client.feed.put(UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="x")]))
        await client.feed.put(_working("went on"))
        await client.feed.put(result())
        await _caught_up(client)
        assert _status(session, "first") is tx.Receipt.ANSWERED
        assert _status(session, "second") is tx.Receipt.JOINED

    _, _, given = _run(monkeypatch, scenario)
    assert given == [], "its turn ended while the session lived: nothing to give back"


def test_a_prompt_handed_during_a_turn_the_run_ends_inside_is_unconfirmed_and_given_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED

    session, _, given = _run(monkeypatch, scenario)
    assert _status(session, "second") is tx.Receipt.UNCONFIRMED
    assert given == [("second", tx.receipt_line(tx.Receipt.UNCONFIRMED))]


def test_a_held_prompt_is_written_at_once_as_queued_and_reads_handed_when_it_goes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Held behind a notice of pptmstr's (``Outbox``): its line is there from the
    send, queued, and not only once it goes.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _caught_up(client)
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        assert await session.send("second") is Sent.HELD
        assert "> second" in session.transcript.text()
        assert _status(session, "second") is tx.Receipt.QUEUED
        await client.feed.put(result())
        await _caught_up(client)
        assert _status(session, "second") is tx.Receipt.QUEUED, "the notice's turn is under way"
        await client.feed.put(result())
        await _caught_up(client)
        assert client.asked[-1] == "second"
        assert _status(session, "second") is tx.Receipt.HANDED

    _run(monkeypatch, scenario, Policy.PERMISSIVE)


def test_a_prompt_still_held_when_the_run_ends_is_not_sent_and_given_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _caught_up(client)
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        assert await session.send("second") is Sent.HELD

    session, client, given = _run(monkeypatch, scenario, Policy.PERMISSIVE)
    assert "second" not in client.asked
    assert _status(session, "second") is tx.Receipt.NOT_SENT
    assert given == [("second", tx.receipt_line(tx.Receipt.NOT_SENT, _ENDED_WAITING))]
    # Its line opens no turn: the line before it is the last one that did.
    assert session.transcript.turn_start() < session.transcript.text().index("> second")


_ENDED_WAITING = "the session ended while it waited its turn"


class _Refusing(_Turns):
    """A client that refuses every prompt after the opening."""

    async def query(self, prompt: str, session_id: str = "default") -> None:
        if self.asked:
            raise ConnectionError("pipe closed")
        await super().query(prompt, session_id)


def test_a_prompt_whose_hand_over_raised_is_not_sent_and_given_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _caught_up(client)
        with pytest.raises(ConnectionError):
            await session.send("second")

    session, _, given = _run(monkeypatch, scenario, client=_Refusing())
    why = "ConnectionError: pipe closed"
    assert _status(session, "second") is tx.Receipt.NOT_SENT
    assert given == [("second", tx.receipt_line(tx.Receipt.NOT_SENT, why))]


def test_the_runs_opening_is_marked_and_never_given_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The opening is the session's task, which the card and the resume form keep.
    It is not something the operator typed into the reply box.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _caught_up(client)

    session, _, given = _run(monkeypatch, scenario)
    assert _status(session, "first") is tx.Receipt.UNANSWERED
    assert given == []


def test_a_resume_message_not_delivered_comes_back_to_the_box_as_its_receipt_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    sf-a3c part C. A resume's message is the operator's text, and nothing else
    keeps it: the resume form reads ``last_sent``, which only a hand-over of the
    reply box writes. Undelivered, it goes back to the box, so the receipt's
    "back in the box" is true of it as of any other prompt.
    """
    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(
        Bridge(), task="the task", cwd="/w", resume="sess-old", message="carry on"
    )

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _caught_up(client)
        await client.feed.put(
            SystemMessage(
                subtype="init", data={"type": "system", "subtype": "init", "session_id": "sess-old"}
            )
        )
        await client.feed.put(_working())
        await _caught_up(client)
        await client.feed.put(None)
        await running

    asyncio.run(main())
    assert client.asked == ["carry on"]
    assert _status(session, "carry on") is tx.Receipt.UNANSWERED
    given = [(each.text, each.why) for each in session.transcript.given_back(0)]
    assert given == [("carry on", tx.receipt_line(tx.Receipt.UNANSWERED))]
    assert "back in the box" in tx.receipt_line(tx.Receipt.UNANSWERED)


def test_an_interrupted_turn_does_not_mark_its_prompt_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(terminal_reason="aborted_streaming"))
        await _caught_up(client)
        assert _status(session, "first") is tx.Receipt.HANDED

    _, _, given = _run(monkeypatch, scenario)
    assert given == [], "its turn ended: it was delivered"


def test_a_failed_turn_leaves_its_prompt_to_be_given_back_when_the_run_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _caught_up(client)
        assert _status(session, "second") is tx.Receipt.HANDED

    session, _, given = _run(monkeypatch, scenario)
    assert _status(session, "second") is tx.Receipt.UNANSWERED
    assert given == [("second", tx.receipt_line(tx.Receipt.UNANSWERED))]


def test_every_receipt_reads_as_one_of_four_words() -> None:
    """
    The must-not-break: each message reads as queued, handed, answered or not
    delivered, and the undelivered ones are exactly those given back.
    """
    words = ("queued", "handed", "answered", "not delivered")
    heads = {
        status: next(w for w in words if tx.receipt_line(status).startswith(w))
        for status in tx.Receipt
    }
    assert heads == {
        tx.Receipt.QUEUED: "queued",
        tx.Receipt.HANDED: "handed",
        tx.Receipt.MID_TURN: "handed",
        tx.Receipt.JOINED: "handed",
        tx.Receipt.ANSWERED: "answered",
        tx.Receipt.UNANSWERED: "not delivered",
        tx.Receipt.UNCONFIRMED: "not delivered",
        tx.Receipt.NOT_SENT: "not delivered",
    }
    assert {s for s in tx.Receipt if s.undelivered} == {
        tx.Receipt.UNANSWERED,
        tx.Receipt.UNCONFIRMED,
        tx.Receipt.NOT_SENT,
    }
    assert "running turn" in tx.receipt_line(tx.Receipt.JOINED)
    assert "not known" in tx.receipt_line(tx.Receipt.JOINED)


# -- the transcript --------------------------------------------------------------------


def test_receipts_are_read_by_the_span_their_lines_end_in_and_the_last_mark_stands() -> None:
    t = Transcript()
    a = t.append(SegmentKind.SYSTEM, "\n> a\n")
    t.mark_prompt(a, tx.Receipt.QUEUED)
    b = t.append(SegmentKind.SYSTEM, "\n> b\n")
    t.mark_prompt(b, tx.Receipt.HANDED)
    t.mark_prompt(a, tx.Receipt.HANDED)
    t.mark_prompt(a, tx.Receipt.ANSWERED)
    assert [(r.line, r.status) for r in t.receipts()] == [
        (a, tx.Receipt.ANSWERED),
        (b, tx.Receipt.HANDED),
    ]
    assert [r.line for r in t.receipts(a, b)] == [b]
    assert [r.line for r in t.receipts(0, a)] == [a]
    assert t.receipts(b, b + 10) == ()


def test_a_receipt_is_kept_only_for_a_prompt_line() -> None:
    t = Transcript()
    end = t.append(SegmentKind.OUTPUT, "not a prompt\n")
    with pytest.raises(ValueError):
        t.mark_prompt(end, tx.Receipt.HANDED)


# -- the shell -------------------------------------------------------------------------


async def _nothing() -> None:
    return None


def _app_state(answer: Sent | None) -> Any:
    """
    An ``AppState`` whose pool answers every send with ``answer``, or that has
    no pool when ``answer`` is None. Its bridge is started.
    """
    from pptmstr import app
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    bridge = Bridge()
    bridge.start()
    state = app.AppState(store=Store(), bridge=bridge, settings=Settings())
    if answer is not None:
        pool = MagicMock()

        async def send(node: object, text: str, on_handed: object = None) -> Sent:
            return answer

        pool.send = send
        state.pool = pool
    return state


def test_a_send_with_no_pool_comes_back_to_the_box_at_once() -> None:
    from pptmstr import app

    state = _app_state(None)
    try:
        app._send(state, ROOT, "anyone?")
        assert state.compose.replies[ROOT] == "anyone?"
        assert state.compose.returned[ROOT] == app.NOT_CONNECTED
    finally:
        state.bridge.stop()


@pytest.mark.parametrize("answer", [Sent.HANDED, Sent.HELD])
def test_a_send_the_pool_took_or_held_leaves_the_box_empty(answer: Sent) -> None:
    from pptmstr import app

    state = _app_state(answer)
    try:
        app._send(state, ROOT, "go")
        state.bridge.submit(_nothing()).result(timeout=5.0)
        app._read_sends(state)
        assert ROOT not in state.compose.replies
        assert ROOT not in state.compose.returned
        assert state.sends == []
    finally:
        state.bridge.stop()


def test_a_raised_send_is_left_to_the_session_that_wrote_its_line() -> None:
    from pptmstr import app

    state = _app_state(None)
    pool = MagicMock()

    async def send(node: object, text: str, on_handed: object = None) -> Sent:
        raise ConnectionError("pipe closed")

    pool.send = send
    state.pool = pool
    try:
        app._send(state, ROOT, "go")
        state.bridge.submit(_nothing()).result(timeout=5.0)
        app._read_sends(state)
        assert ROOT not in state.compose.replies and state.sends == []
    finally:
        state.bridge.stop()


def test_given_back_text_goes_ahead_of_a_draft_typed_since_and_loses_neither() -> None:
    compose = ComposeState(replies={ROOT: "a new thought"})
    compose.give_back(ROOT, "the lost one", "not delivered: why")
    assert compose.replies[ROOT] == "the lost one\n\na new thought"
    assert compose.returned[ROOT] == "not delivered: why"


def test_the_box_takes_what_a_sessions_transcript_gave_back_once() -> None:
    from tests.test_transcript_pane import session

    transcript = Transcript()
    end = transcript.append(SegmentKind.SYSTEM, "\n> lost\n")
    transcript.mark_prompt(end, tx.Receipt.UNANSWERED, give_back="lost")
    kept = transcript.append(SegmentKind.SYSTEM, "\n> kept\n")
    transcript.mark_prompt(kept, tx.Receipt.UNANSWERED)
    snap = session(transcript)
    compose = ComposeState()
    compose.settle(snap)
    assert compose.replies[ROOT] == "lost"
    assert compose.returned[ROOT] == tx.receipt_line(tx.Receipt.UNANSWERED)
    compose.replies[ROOT] = ""
    compose.settle(snap)
    assert compose.replies[ROOT] == "", "taken once"

    # A new run under the node has a transcript of its own, counted from zero.
    again = Transcript()
    line = again.append(SegmentKind.SYSTEM, "\n> again\n")
    again.mark_prompt(line, tx.Receipt.NOT_SENT, "x", give_back="again")
    compose.settle(session(again))
    assert compose.replies[ROOT] == "again"


def test_the_frame_reads_given_back_text_after_the_apply_and_before_any_pane() -> None:
    """
    Read off the source, as the frame's other pins are: ``begin_frame`` needs a
    GL context.
    """
    from pptmstr import app

    frame = inspect.getsource(app.begin_frame)
    apply = frame.index("apply_intents(state)")
    assert apply < frame.index("_read_sends(state)") < frame.index("state.focus.settle(")
    assert apply < frame.index("state.compose.settle(state.frame_snap)")
    assert frame.index("state.compose.settle(") < frame.index("state.focus.settle(")


# -- drawn -----------------------------------------------------------------------------


def _said(fake: MagicMock) -> list[str]:
    return [
        str(arg)
        for call in fake.mock_calls
        for arg in call.args
        if isinstance(arg, str) and arg.strip()
    ]


def test_the_composer_says_why_the_text_in_its_box_came_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import compose, widgets
    from tests.test_transcript_pane import session

    snap = session(Transcript())
    state = ComposeState()
    state.give_back(ROOT, "the lost one", tx.receipt_line(tx.Receipt.UNANSWERED))
    fake = MagicMock()
    fake.button.return_value = False
    fake.get_font_size.return_value = 16.0
    monkeypatch.setattr(widgets, "multiline_input", lambda label, text, *a, **k: (False, text))
    # The real clip measures with the font, which a mock has none of.
    monkeypatch.setattr(compose, "ellipsis", lambda text, width: text)
    draw_through(monkeypatch, fake)
    sent: list[str] = []
    compose.draw_conversation(
        snap,
        state,
        ROOT,
        send=lambda node, text: sent.append(text),
        interrupt=lambda node: None,
        close=lambda node: None,
    )
    said = _said(fake)
    assert any(tx.receipt_line(tx.Receipt.UNANSWERED) in line for line in said)
    assert state.replies[ROOT] == "the lost one"

    # Sent again, the reason goes with it.
    fake.button.side_effect = lambda label, *a: label == "send"
    compose.draw_conversation(
        snap,
        state,
        ROOT,
        send=lambda node, text: sent.append(text),
        interrupt=lambda node: None,
        close=lambda node: None,
    )
    assert sent == ["the lost one"]
    assert ROOT not in state.returned


def _receipted() -> Transcript:
    t = Transcript()
    end = t.append(SegmentKind.SYSTEM, "\n> are you there\n")
    t.mark_prompt(end, tx.Receipt.UNCONFIRMED)
    t.append(SegmentKind.OUTPUT, "Here.\n")
    return t


@pytest.mark.parametrize("mode", ["RAW", "WRAP"])
def test_the_log_draws_a_prompts_receipt_under_it_in_the_line_modes(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from pptmstr.ui import transcript_pane
    from pptmstr.ui.transcript_pane import RenderMode, TranscriptState
    from tests import test_typeset_views as rig
    from tests.test_transcript_pane import session

    seen: list[str] = []

    class Spy:
        def __getattr__(self, name: str) -> Any:
            real = getattr(imgui, name)
            if not name.startswith("text"):
                return real

            def said(*args: Any) -> Any:
                seen.extend(a for a in args if isinstance(a, str))
                return real(*args)

            return said

    snap = session(_receipted())
    state = TranscriptState(mode=RenderMode[mode])
    draw_through(monkeypatch, Spy())
    rig.frame(imgui, lambda: transcript_pane.draw(snap, state, ROOT))
    mark = transcript_pane.receipt_mark(tx.receipt_line(tx.Receipt.UNCONFIRMED))
    assert mark in seen
    assert seen.index(mark) > seen.index("> are you there")
    assert seen.index(mark) < seen.index("Here.")


def test_the_typeset_log_draws_a_prompts_receipt_and_redraws_it_when_it_moves(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr.ui import transcript_pane
    from tests.test_transcript_pane import draw, session, typeset_state

    seen: list[str] = []
    real = seam.text_unformatted

    def text_unformatted(text: str, *args: Any) -> None:
        seen.append(text)
        real(text, *args)

    monkeypatch.setattr(seam, "text_unformatted", text_unformatted)
    transcript = _receipted()
    snap = session(transcript)
    state = typeset_state()
    draw(seam, snap, state)
    assert transcript_pane.receipt_mark(tx.receipt_line(tx.Receipt.UNCONFIRMED)) in seen

    # The prompt's run is closed, in a generation; its mark still follows the
    # transcript.
    (line,) = [r.line for r in transcript.receipts()]
    transcript.mark_prompt(line, tx.Receipt.ANSWERED)
    seen.clear()
    draw(seam, snap, state)
    assert transcript_pane.receipt_mark(tx.receipt_line(tx.Receipt.ANSWERED)) in seen
    assert transcript_pane.receipt_mark(tx.receipt_line(tx.Receipt.UNCONFIRMED)) not in seen


# -- given back into a box the operator is typing in ----------------------------------


def _box_frames(
    im: Any,
    monkeypatch: pytest.MonkeyPatch,
    store: Any,
    state: ComposeState,
    node: Any,
    frames: int,
) -> list[tuple[bool, str]]:
    """
    Draw the composer for ``node`` in ``frames`` real frames. For each, whether
    the ##reply box was active and the text it showed: ImGui shows its own copy
    while the box is active and the caller's string otherwise.
    """
    from pptmstr.ui import compose, widgets
    from tests import test_typeset_views as rig

    shown: list[tuple[bool, str]] = []
    real = widgets.multiline_input

    def box(label: str, value: str, *args: Any, **kwargs: Any) -> Any:
        out = real(label, value, *args, **kwargs)
        active = im.is_item_active()
        held = im.internal.get_input_text_state(im.get_item_id()) if active else None
        shown.append((active, held.get_text() if held is not None else out[1]))
        return out

    monkeypatch.setattr(widgets, "multiline_input", box)
    for _ in range(frames):
        rig.frame(
            im,
            lambda: compose.draw_conversation(
                store.snapshot(),
                state,
                node,
                send=lambda *_: None,
                interrupt=lambda *_: None,
                close=lambda *_: None,
            ),
        )
    monkeypatch.setattr(widgets, "multiline_input", real)
    return shown


@pytest.mark.parametrize("ends", [False, True], ids=["dropped, box live", "run end, box disabled"])
def test_text_given_back_while_the_operator_is_in_the_box_is_neither_overwritten_nor_hidden(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, ends: bool
) -> None:
    """
    After a send the composer puts the caret back in the box, so the box is
    active when an answer of ``DROPPED`` comes back a frame later, and when the
    run ends and gives a held prompt back. ImGui keeps an active box's text as
    its own and writes it over the caller's string; the given-back text must
    survive that and be what the box shows.
    """
    from pptmstr.intents import AgentFinished
    from pptmstr.model import AgentState
    from pptmstr.store import Store
    from tests import test_typeset_views as rig
    from tests.test_ui_text import RAN_ROOT, run

    # The context is the module's: no box is left active by an earlier test.
    rig.frame(imgui, imgui.internal.clear_active_id)
    store = Store()
    run(store)
    state = ComposeState(focus_reply=True)
    before = _box_frames(imgui, monkeypatch, store, state, RAN_ROOT, 2)
    assert before[-1] == (True, ""), "the frame sequence this pins: the box is active"

    if ends:
        store.apply(AgentFinished(RAN_ROOT, AgentState.DONE, ended_at=4.0), now=4.0)
    state.give_back(RAN_ROOT, "the lost one", "not delivered: why")
    after = _box_frames(imgui, monkeypatch, store, state, RAN_ROOT, 3)

    assert state.replies[RAN_ROOT] == "the lost one"
    assert [text for _, text in after] == ["the lost one"] * 3


# -- a resume that replaces the run that held the text --------------------------------


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def _resumed_over_a_live_run(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, message: Any
) -> tuple[Any, AgentSession, AgentSession]:
    """
    A live run whose operator prompt is handed and unanswered, resumed with
    ``message`` (a non-Restart spec: a new transcript). No frame is drawn from
    the send until the successor has run, so whatever the old run gave back as
    it ended and the successor's announce reach the frame together, as they do
    when the done callback announces in the same loop pass.
    """
    from pptmstr import app
    from pptmstr.model import LaunchSpec
    from tests.test_restart_transcript import _Fleet, _until

    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.PERMISSIVE)
    node = first.node_id
    app._send(fleet.state, node, "my words")
    _until(lambda: "my words" in fleet.script.clients[0].queries, "never handed")
    app._launch(
        fleet.state,
        LaunchSpec(
            task="the task",
            model="claude-sonnet-5",
            cwd=str(fleet.work),
            policy=Policy.PERMISSIVE,
            resume=first.session_id,
            message=message,
        ),
        origin="resume",
    )
    _until(
        lambda: (now := fleet.pool.sessions.get(node)) not in (None, first)
        and "the successor's words" in now.transcript.text(),
        "the resume never ran",
    )
    successor = fleet.pool.sessions[node]
    fleet.frame()
    app._read_sends(fleet.state)
    fleet.state.compose.settle(fleet.state.store.snapshot())
    return fleet, first, successor


def test_a_resume_that_replaces_a_live_run_brings_its_undelivered_text_back_marked(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """
    The old run gives its unanswered prompt back onto its own transcript as it
    unwinds, and the successor's announce puts a new transcript on the record
    in the same loop pass. The text still reaches the box, and the card the
    operator reads still shows the prompt's line with its mark.
    """
    fleet, first, successor = _resumed_over_a_live_run(bridge, monkeypatch, tmp_path, "carry on")
    node = first.node_id
    shown = fleet.state.store.snapshot().nodes[node].transcript
    assert shown is successor.transcript is not first.transcript
    assert first.transcript.given_back_count == 1, "the old run gave it back as it ended"

    # The successor's own resume message comes back too when its run ends before
    # answering it, as any operator text does (sf-outbox2, part E). Whether it
    # does depends on whether the first run's session file was on disk when the
    # resume read it: if so, a tools notice goes first, the resume message is
    # held behind that notice's turn, and the scripted stream ends after it.
    (resumed,) = [
        r for r in shown.receipts() if shown.read(0, r.line).rstrip("\n").endswith("> carry on")
    ]
    reasons = [tx.receipt_line(tx.Receipt.UNCONFIRMED)]
    texts = ["my words"]
    if resumed.status is not tx.Receipt.ANSWERED:
        assert resumed.status is tx.Receipt.UNANSWERED
        reasons.append(tx.receipt_line(tx.Receipt.UNANSWERED))
        texts.append("carry on")
    assert fleet.state.compose.replies.get(node) == "\n\n".join(texts)
    assert fleet.state.compose.returned.get(node) == "\n".join(reasons)
    (line,) = [
        r for r in shown.receipts() if shown.read(0, r.line).rstrip("\n").endswith("> my words")
    ]
    assert line.status is tx.Receipt.UNCONFIRMED

    # Taken once: a later frame gives nothing back again.
    fleet.state.compose.replies[node] = ""
    fleet.state.compose.settle(fleet.state.store.snapshot())
    assert fleet.state.compose.replies[node] == ""


def _given_back_once(text: str) -> Transcript:
    t = Transcript()
    end = t.append(SegmentKind.SYSTEM, f"\n> {text}\n")
    t.mark_prompt(end, tx.Receipt.UNANSWERED, give_back=text)
    return t


@pytest.mark.parametrize("predecessor", ["still ending", "already ended"])
def test_a_replacement_run_that_cannot_be_announced_leaves_the_given_back_text_for_the_box(
    bridge: Bridge, predecessor: str
) -> None:
    """
    The successor's announce raises, so it never gets a row and the old run's
    transcript stays on the card. What that run gave back is still its to give:
    the next frame's settle of the card puts it in the box. Both of the pool's
    paths: the successor held behind a run still ending (admitted from the done
    callback) and the predecessor that had ended by itself (``submit`` direct).
    """
    from pptmstr.pool import SessionPool
    from tests.test_pool import StubSession, _set, run_on, wait_until
    from tests.test_transcript_pane import session

    class CannotAnnounce(StubSession):
        def announce(self) -> None:
            raise RuntimeError("no row")

    pool = SessionPool(bridge, cap=2)
    hold = asyncio.Event() if predecessor == "still ending" else None
    first = StubSession(ROOT[0], hold)
    first.transcript = _given_back_once("my words")
    successor = CannotAnnounce(ROOT[0])

    async def submit(s: StubSession) -> None:
        pool.submit(s)  # type: ignore[arg-type]

    run_on(bridge, submit(first))
    if hold is None:
        wait_until(lambda: first.finished and pool.running_count == 0)
        with pytest.raises(RuntimeError, match="no row"):
            run_on(bridge, submit(successor))
    else:
        wait_until(lambda: first.started)
        run_on(bridge, submit(successor))  # held behind the run it cancelled
        wait_until(lambda: first.finished and pool.session_for(ROOT) is None)
    assert pool.session_for(ROOT) is None, "the successor has no row and is not findable"

    compose = ComposeState()
    compose.settle(session(first.transcript))
    assert compose.replies.get(ROOT) == "my words"
    assert compose.returned.get(ROOT) == tx.receipt_line(tx.Receipt.UNANSWERED)
    run_on(bridge, pool.shutdown())
    if hold is not None:
        run_on(bridge, _set(hold))


# -- several given back, and a card taken off the fleet --------------------------------


def _given_back_twice(first: str, second: str) -> Transcript:
    t = Transcript()
    a = t.append(SegmentKind.SYSTEM, f"\n> {first}\n")
    t.mark_prompt(a, tx.Receipt.UNANSWERED, give_back=first)
    b = t.append(SegmentKind.SYSTEM, f"\n> {second}\n")
    t.mark_prompt(b, tx.Receipt.NOT_SENT, "x", give_back=second)
    return t


def test_two_prompts_given_back_with_the_same_text_are_both_kept_with_both_reasons() -> None:
    """
    "yes" sent twice is two messages, and each was not delivered for its own
    reason: neither copy nor either reason is folded into the other.
    """
    from tests.test_transcript_pane import session

    compose = ComposeState()
    compose.settle(session(_given_back_twice("yes", "yes")))
    assert compose.replies[ROOT] == "yes\n\nyes"
    assert compose.returned[ROOT].splitlines() == [
        tx.receipt_line(tx.Receipt.UNANSWERED),
        tx.receipt_line(tx.Receipt.NOT_SENT, "x"),
    ]

    # Given back again onto a box that still holds the same text: both kept.
    compose = ComposeState(replies={ROOT: "yes"})
    compose.give_back(ROOT, "yes", "not delivered: again")
    assert compose.replies[ROOT] == "yes\n\nyes"


def test_prompts_given_back_together_keep_the_order_they_were_sent_in() -> None:
    from tests.test_transcript_pane import session

    compose = ComposeState(replies={ROOT: "typed since"})
    compose.settle(session(_given_back_twice("sent first", "sent second")))
    assert compose.replies[ROOT] == "sent first\n\nsent second\n\ntyped since"


def test_a_session_taken_off_the_fleet_keeps_the_text_given_back_to_its_box() -> None:
    """
    Taking a card off the fleet (``SessionDetached``) keeps its record in the
    snapshot, so the box's text is not pruned with it. ``prune`` drops only a
    node no record has, which ``AgentRemoved`` alone makes and nothing emits.
    """
    from pptmstr.store import Store
    from tests.test_ui_text import REMOVED_ROOT, run_and_remove

    store = Store()
    run_and_remove(store)
    compose = ComposeState()
    compose.give_back(REMOVED_ROOT, "the lost one", "not delivered: why")
    compose.prune(store.snapshot())
    assert compose.replies[REMOVED_ROOT] == "the lost one"
    assert compose.returned[REMOVED_ROOT] == "not delivered: why"


def test_what_the_box_took_is_not_carried_and_what_was_carried_is_not_taken_again() -> None:
    """
    The two takers of a run's given-back prompts, the box and a successor's
    transcript, each get a prompt once, whichever reads first.
    """
    earlier = _given_back_twice("one", "two")
    assert [g.text for g in earlier.take_given_back()] == ["one", "two"]
    later = Transcript()
    later.carry_given_back(earlier)
    assert later.given_back_count == 0 and later.text() == ""

    earlier = _given_back_twice("one", "two")
    later.carry_given_back(earlier)
    assert earlier.take_given_back() == ()
    assert [(g.text, g.status) for g in later.take_given_back()] == [
        ("one", tx.Receipt.UNANSWERED),
        ("two", tx.Receipt.NOT_SENT),
    ]
    assert [r.status for r in later.receipts()] == [tx.Receipt.UNANSWERED, tx.Receipt.NOT_SENT]
    assert later.text() == "\n> one\n\n> two\n"
    # A record of the run before, not prompts to this one: they open no turn,
    # so the run's own opening opens its own and joins none.
    opening = later.append(SegmentKind.SYSTEM, "\n> carry on\n")
    assert later.turn_start() == opening and later.turn_open()
