"""
Where a prompt handed during a running turn lands is settled by what follows the
hand-over (measured on CLI 2.1.300, 2026-11-30, ``scripts/verify_mid_turn_query.py
--mode order`` and ``--mode last-reply``, quoted in
``planning/2026-11-29-a-session-never-fails-silently.md``, A4):

- Handed during a tool call, it joins that turn beside the tool result, and the
  turn's one result covers it. In SDK order after the hand-over: the tool
  result's ``UserMessage``, a root ``AssistantMessage``, then the result.
- Handed during the turn's last reply, with no tool call after it, it runs next
  as a turn of its own: two results and two ``init`` frames. The text read
  between the hand-over and the first result is the same reply still streaming.

So a prompt joined only if a tool result was read after its hand-over and before
the turn's result. One that did not is still owed its own turn: the outbox
(``Outbox``) keeps its author the owner and holds the other author's prompts
behind it (sb-4), its receipt does not read answered before its own turn ends,
and the transcript opens its turn at that turn's ``init``.

A result ends the turn in progress whatever its origin, including one the CLI
injected by itself: a prompt handed after a task-notification turn's ``init``
and before its tool call joined that turn, and its one result carried the
injected ``origin`` (``--mode injected``, cmd-20261130T195428Z-fe2a4b99b24a, quoted
in ``planning/2026-11-29-a-session-never-fails-silently.md``, A4). And a prompt whose
hand-over raised owes nothing, and a result read while the sub-agent drain was
ending is not lost.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    StreamEvent,
    SystemMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from pptmstr import transcript as tx
from pptmstr.bridge import Bridge
from pptmstr.driver import (
    _CUT_SHORT,
    _ERROR_RESULT,
    _HANDED_INTO_ERROR,
    _NOT_YET_HANDED,
    _NOT_YET_HANDED_TOOL,
    _RUN_ENDED,
    _WITHHELD,
    LIMIT_HOLD_MAX_S,
    LIMIT_RETRY_NOTICE,
    AgentSession,
    Author,
    NotTaken,
    Outbox,
    Sent,
    Taken,
    _Held,
    _Notice,
    not_taken,
)
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, StateChanged
from pptmstr.model import AgentState
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.waketext import PPTMSTR_SAYS
from tests.test_driver import _quiet, _Turns, _working, rate, result

INJECTED = {"kind": "task-notification"}


async def _nothing() -> bool:
    return True


def _took(fate: Taken | NotTaken) -> bool:
    return isinstance(fate, Taken)


async def _fate(session: AgentSession, text: Any) -> bool:
    """Whether ``session.wake(text)`` was taken, for a test that does not ask why."""
    return _took(await session.wake(text))


def _held(author: Author) -> _Held:
    return _Held(author, _nothing, None)


def _init() -> SystemMessage:
    return SystemMessage(subtype="init", data={"type": "system", "subtype": "init"})


def _delta(text: str = "more of the same reply ") -> StreamEvent:
    return StreamEvent(
        uuid="u",
        session_id="s",
        event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
    )


def _tool_use(tool_id: str = "t1") -> AssistantMessage:
    return AssistantMessage(
        content=[ToolUseBlock(id=tool_id, name="Read", input={"file_path": "/w/x"})], model="m"
    )


def _tool_result(tool_id: str = "t1") -> UserMessage:
    return UserMessage(content=[ToolResultBlock(tool_use_id=tool_id, content="x")])


# -- the outbox --------------------------------------------------------------------------


def test_a_prompt_handed_during_the_last_reply_is_owed_a_turn_of_its_own() -> None:
    """
    The last-reply sequence: no tool result after the hand-over, so the first
    result ends the turn it was handed into and not its own. The operator still
    owns what is owed, and the notice waits for the second result.
    """
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_delta())
    assert outbox.admit(Author.OPERATOR), "the same author goes at once"
    notice = _held(Author.PPTMSTR)
    assert not outbox.admit(Author.PPTMSTR)
    outbox.hold(notice)
    for _ in range(503):
        outbox.observe(_delta())
    outbox.observe(_working("the same reply, whole"))
    assert outbox.observe(result()) is None, "sb-4: the operator's own turn is still to run"
    assert (outbox.owed, outbox.author) == (1, Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_working("answering the second"))
    assert outbox.observe(result()) is notice
    assert (outbox.owed, outbox.author) == (1, Author.PPTMSTR)


def test_a_prompt_handed_during_a_tool_call_joins_and_owes_nothing_more() -> None:
    """The tool-call sequence: the tool result after the hand-over is the join."""
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_tool_use())
    assert outbox.admit(Author.OPERATOR)
    notice = _held(Author.PPTMSTR)
    assert not outbox.admit(Author.PPTMSTR), "sb-4: not into the operator's turn"
    outbox.hold(notice)
    outbox.observe(_tool_result())
    outbox.observe(_working("went on"))
    assert outbox.observe(result()) is notice
    assert (outbox.owed, outbox.author) == (1, Author.PPTMSTR), "the notice's own turn"


def test_a_sub_agents_tool_result_is_not_the_root_turn_taking_a_prompt() -> None:
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_delta())
    assert outbox.admit(Author.OPERATOR)
    worker = UserMessage(
        content=[ToolResultBlock(tool_use_id="w1", content="x")], parent_tool_use_id="agent-1"
    )
    outbox.observe(worker)
    outbox.observe(result())
    assert outbox.owed == 1


def test_prompts_handed_before_their_turn_is_seen_go_in_it_together() -> None:
    """
    The CLI takes every prompt waiting in its queue when it starts a turn (sb-4),
    so two handed before anything of that turn was read owe one result.
    """
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_working())
    outbox.observe(result())
    assert outbox.owed == 0


def test_the_other_authors_prompt_is_held_while_a_turn_of_ours_is_under_way() -> None:
    """sb-4 holds for the turn in progress: the notice would join the operator's."""
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    for message in (_init(), _working(), _working("still")):
        outbox.observe(message)
        assert not outbox.admit(Author.PPTMSTR)


def test_a_result_ends_the_turn_in_progress_whatever_its_origin() -> None:
    """
    The reviewer's stall (rv-sf-outbox): a wake handed before an injected turn's
    first message was read joins that turn beside its tool result, and the
    injected result is the only one that comes. It ends what was owed.
    """
    outbox = Outbox()
    assert outbox.admit(Author.PPTMSTR)
    outbox.observe(_init())
    outbox.observe(_tool_use())
    outbox.observe(_tool_result())
    outbox.observe(_working())
    outbox.observe(result(origin=INJECTED))
    assert outbox.owed == 0
    assert outbox.admit(Author.OPERATOR)


@pytest.mark.parametrize("joined", [True, False], ids=["tool-result", "no-tool-result"])
def test_a_prompt_handed_during_an_injected_turn_is_settled_by_rule_d(joined: bool) -> None:
    outbox = Outbox()
    outbox.observe(_init())
    outbox.observe(_tool_use() if joined else _delta())
    assert outbox.admit(Author.OPERATOR), "nothing of ours is owed"
    notice = _held(Author.PPTMSTR)
    assert not outbox.admit(Author.PPTMSTR)
    outbox.hold(notice)
    if joined:
        outbox.observe(_tool_result())
        outbox.observe(_working())
        assert outbox.observe(result(origin=INJECTED)) is notice
        return
    assert outbox.observe(result(origin=INJECTED)) is None
    assert (outbox.owed, outbox.author) == (1, Author.OPERATOR)
    outbox.observe(_init())
    assert outbox.observe(result()) is notice


def test_an_interrupted_turn_owes_nothing_for_a_prompt_handed_into_it() -> None:
    """
    Whether the CLI still runs a prompt queued behind an interrupt is not
    measured, so the outbox counts one result too few there, not one too many.
    """
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_delta())
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(result(terminal_reason="aborted_streaming"))
    assert outbox.owed == 0


def test_a_prompt_that_never_went_lets_go_what_was_held_behind_it() -> None:
    """Part A: a hand-over that raised is un-counted, and the next held prompt goes."""
    outbox = Outbox()
    boom = _held(Author.OPERATOR)
    assert outbox.admit(Author.OPERATOR, boom)
    notice = _held(Author.PPTMSTR)
    assert not outbox.admit(Author.PPTMSTR)
    outbox.hold(notice)
    assert outbox.uncount(boom) is notice
    assert (outbox.owed, outbox.author) == (1, Author.PPTMSTR)


def test_a_prompt_that_never_went_is_un_counted_wherever_the_stream_moved_it() -> None:
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    outbox.observe(_init())
    outbox.observe(_delta())
    boom = _held(Author.OPERATOR)
    assert outbox.admit(Author.OPERATOR, boom)
    outbox.observe(result())
    assert outbox.owed == 1, "owed its own turn"
    assert outbox.uncount(boom) is None
    assert outbox.owed == 0


def test_un_counting_a_prompt_others_share_the_turn_with_leaves_the_turn_owed() -> None:
    outbox = Outbox()
    assert outbox.admit(Author.OPERATOR)
    boom = _held(Author.OPERATOR)
    assert outbox.admit(Author.OPERATOR, boom)
    assert outbox.uncount(boom) is None
    assert (outbox.owed, outbox.author) == (1, Author.OPERATOR)


# -- the transcript ----------------------------------------------------------------------


def test_a_prompt_written_mid_turn_joins_it_and_opens_no_turn_of_its_own() -> None:
    t = Transcript()
    t.append(SegmentKind.SYSTEM, "\n> build it\n")
    began = t.published_length
    t.append(SegmentKind.OUTPUT, "building. ")
    t.append(SegmentKind.SYSTEM, "\n> and then the docs\n")
    t.append(SegmentKind.OUTPUT, "built.")
    t.end_turn()
    assert t.turn() == (began, False), "the one result ended the one turn"
    t.end_turn()
    assert t.turn() == (began, False)


def test_a_notice_written_mid_turn_joins_it_too() -> None:
    t = Transcript()
    t.append(SegmentKind.SYSTEM, "\n> go\n")
    began = t.published_length
    t.append(SegmentKind.NOTICE, "\nnotice\n")
    t.end_turn()
    assert t.turn() == (began, False)


def test_a_held_prompt_opens_its_turn_when_it_is_handed_and_not_where_it_was_written() -> None:
    t = Transcript()
    t.append(SegmentKind.NOTICE, "\nnotice\n")
    line = t.append(SegmentKind.SYSTEM, "\n> held\n")
    t.hold_prompt(line)
    t.append(SegmentKind.OUTPUT, "reading the notice")
    t.end_turn()
    ended = t.published_length
    assert not t.turn_open()
    t.hand_prompt(line)
    assert t.turn() == (ended, True)
    t.append(SegmentKind.OUTPUT, "for held")
    t.end_turn()
    assert t.turn_prose() == "for held"


def test_a_held_prompt_never_handed_opens_no_turn() -> None:
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "between turns")
    t.end_turn()
    before = t.turn()
    line = t.append(SegmentKind.SYSTEM, "\n> held\n")
    t.hold_prompt(line)
    assert t.turn() == before
    t.end_turn()
    assert t.turn() == before


# -- the receipts' words -----------------------------------------------------------------


def test_the_receipts_say_what_rule_d_knows() -> None:
    """
    JOINED is set only once a tool result followed the hand-over; until then a
    prompt handed mid-turn may yet run as its own turn, and HANDED is true of
    one handed between turns and of one that runs next as its own.
    """
    joined = tx.receipt_line(tx.Receipt.JOINED)
    assert "tool result" in joined and "not known" in joined
    mid = tx.receipt_line(tx.Receipt.MID_TURN)
    assert mid.startswith("handed") and "tool result" in mid and "its own" in mid
    handed = tx.receipt_line(tx.Receipt.HANDED)
    assert "its own" in handed and "between turns" not in handed


# -- the session -------------------------------------------------------------------------


def _run(
    monkeypatch: pytest.MonkeyPatch,
    scenario: Any,
    policy: Policy = Policy.STRICT,
    client: _Turns | None = None,
) -> tuple[AgentSession, _Turns, list[tuple[str, str]]]:
    """
    Run a session on a ``_Turns`` client that ``scenario(session, client)``
    drives, then end its stream. Returns the session, the client and every
    ``(text, why)`` the transcript gave back.
    """
    client = client or _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="first", cwd="/w", policy=policy)

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        try:
            await scenario(session, client)
        finally:
            await client.feed.put(None)
            await running

    asyncio.run(main())
    given = [(each.text, each.why) for each in session.transcript.given_back(0)]
    return session, client, given


def _status(session: AgentSession, text: str) -> tx.Receipt:
    transcript = session.transcript
    found = [
        r
        for r in transcript.receipts()
        if transcript.read(0, r.line).rstrip("\n").endswith(f"> {text}")
    ]
    assert len(found) == 1, f"one receipt for {text!r}, found {found}"
    return found[0].status


def _notices(client: _Turns) -> int:
    return sum(p.startswith(PPTMSTR_SAYS) for p in client.asked)


def test_the_last_reply_sequence_runs_the_prompt_as_its_own_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Measured ``--mode last-reply``: handed while the reply streams, 503 deltas
    of that reply, a result, then a second ``init`` and result. The notice due
    meanwhile waits for the second; the prompt is answered by the second only,
    and its turn opens at the second ``init``.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_init())
        await client.feed.put(_delta("the reply begins "))
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        assert _status(session, "second") is tx.Receipt.MID_TURN
        session.set_policy(Policy.STRICT)
        await _quiet()
        for _ in range(503):
            await client.feed.put(_delta())
        await client.feed.put(_working("the same reply, whole"))
        await client.feed.put(result())
        await _quiet()
        assert session._outbox.owed == 1
        assert _notices(client) == 0, "sb-4: the operator's own turn is still to run"
        assert _status(session, "first") is tx.Receipt.ANSWERED
        assert _status(session, "second") is tx.Receipt.HANDED, "not answered before its turn"
        assert not session.transcript.turn_open()

        await client.feed.put(_init())
        await _quiet()
        opened = session.transcript.published_length
        assert session.transcript.turn() == (opened, True), "its turn opens at its own init"
        assert session.transcript.turn_opened_by() is SegmentKind.SYSTEM
        await client.feed.put(_working("answering the second"))
        await client.feed.put(result())
        await _quiet()
        assert _status(session, "second") is tx.Receipt.ANSWERED
        assert _notices(client) == 1, "the notice goes at the second result"

    _, _, given = _run(monkeypatch, scenario, Policy.PERMISSIVE)
    assert given == []


def test_the_tool_call_sequence_joins_the_prompt_and_its_result_covers_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Measured ``--mode order``: the tool result, the model going on, one result."""

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_init())
        await client.feed.put(_tool_use())
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        assert _status(session, "second") is tx.Receipt.MID_TURN
        session.set_policy(Policy.STRICT)
        await _quiet()
        await client.feed.put(_tool_result())
        await _quiet()
        assert _status(session, "second") is tx.Receipt.JOINED
        await client.feed.put(_working("went on"))
        await client.feed.put(result())
        await _quiet()
        assert _notices(client) == 1, "the turn's one result ends what was owed"
        assert _status(session, "second") is tx.Receipt.JOINED

    session, _, given = _run(monkeypatch, scenario, Policy.PERMISSIVE)
    assert _status(session, "second") is tx.Receipt.JOINED
    assert given == [], "covered by its turn's result: nothing to give back"


def test_a_joined_prompt_with_no_model_message_after_its_tool_result_is_not_covered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_init())
        await client.feed.put(_tool_use())
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        await client.feed.put(_tool_result())
        await client.feed.put(result(terminal_reason="aborted_tools"))
        await _quiet()
        assert _status(session, "second") is tx.Receipt.JOINED
        # A later turn's words are not about it: its turn is over.
        assert await session.send("third") is Sent.HANDED
        await client.feed.put(_init())
        await client.feed.put(_working("answering third"))
        await client.feed.put(result())
        await _quiet()

    session, _, given = _run(monkeypatch, scenario)
    assert _status(session, "second") is tx.Receipt.UNCONFIRMED
    assert _status(session, "third") is tx.Receipt.ANSWERED
    assert given == [("second", tx.receipt_line(tx.Receipt.UNCONFIRMED))]


def test_a_notice_due_behind_a_joined_prompt_goes_at_the_turns_one_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The stall sf-outbox removed, in the measured joined shape: the operator's
    second message joined beside the tool result, the CLI sends one result, and
    the notice due behind it goes then, not at a second result that never comes.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_tool_use())
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert client.asked == ["first", "second"], "sb-4: the notice waits for the turn"
        await client.feed.put(_tool_result())
        await client.feed.put(_working("answering both"))
        await client.feed.put(result())
        await _quiet()
        assert len(client.asked) == 3 and client.asked[2].startswith(PPTMSTR_SAYS)

    _run(monkeypatch, scenario, Policy.PERMISSIVE)


@pytest.mark.parametrize("joined", [True, False], ids=["tool-result", "no-tool-result"])
def test_a_prompt_handed_during_an_injected_turn_is_joined_or_handed_never_answered_by_it(
    monkeypatch: pytest.MonkeyPatch, joined: bool
) -> None:
    """
    Part B. The CLI injected a turn (a task-notification) after the opening's
    turn ended; the operator types into it. Rule D decides: a tool result after
    the hand-over joins it to the injected turn, whose result then ends what is
    owed; without one it runs next as its own turn, and the notice due meanwhile
    waits for that. Never answered by a turn it was not in.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        await client.feed.put(_init())
        await client.feed.put(_tool_use() if joined else _delta())
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert _notices(client) == 0
        if joined:
            await client.feed.put(_tool_result())
            await client.feed.put(_working())
        await client.feed.put(result(origin=INJECTED))
        await _quiet()
        if joined:
            assert _status(session, "second") is tx.Receipt.JOINED
            assert _notices(client) == 1
            return
        assert _status(session, "second") is tx.Receipt.HANDED
        assert _notices(client) == 0, "sb-4: its own turn is still to run"
        await client.feed.put(_init())
        await client.feed.put(_working("answering second"))
        await client.feed.put(result())
        await _quiet()
        assert _status(session, "second") is tx.Receipt.ANSWERED
        assert _notices(client) == 1

    _run(monkeypatch, scenario, Policy.PERMISSIVE)


def test_a_wake_that_joined_an_injected_turn_does_not_hold_the_operator_forever(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    rv-sf-outbox finding 1: a wake handed at rest, an injected turn already
    started, the wake joined beside its tool result, and the injected result the
    only one to come. The operator's next prompt goes at once.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        assert await session.wake(f"{PPTMSTR_SAYS} mail") == Taken()
        await client.feed.put(_init())
        await client.feed.put(_tool_use())
        await client.feed.put(_tool_result())
        await client.feed.put(_working())
        await client.feed.put(result(origin=INJECTED))
        await _quiet()
        assert await session.send("next") is Sent.HANDED

    _run(monkeypatch, scenario)


class _Raises(_Turns):
    """A client whose hand-over of ``boom`` waits for ``go``, then raises."""

    def __init__(self) -> None:
        super().__init__()
        self.go = asyncio.Event()

    async def query(self, prompt: str, session_id: str = "default") -> None:
        if prompt == "boom":
            await self.go.wait()
            raise ConnectionError("pipe closed")
        await super().query(prompt, session_id)


def test_a_notice_held_behind_a_prompt_whose_hand_over_raised_goes_while_the_run_lives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Part A. While ``boom``'s hand-over is under way a notice is due and held
    behind it (sb-4). The hand-over raises, so no result will come for it: the
    notice goes then, and not when the run ends.
    """
    client = _Raises()

    async def scenario(session: AgentSession, c: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        sending = asyncio.ensure_future(session.send("boom"))
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert _notices(client) == 0, "held behind boom"
        client.go.set()
        with pytest.raises(ConnectionError):
            await sending
        await _quiet()
        assert _notices(client) == 1, "boom owes nothing, so the notice goes"
        assert session._outbox.author is Author.PPTMSTR

    session, _, given = _run(monkeypatch, scenario, Policy.PERMISSIVE, client)
    assert _status(session, "boom") is tx.Receipt.NOT_SENT
    assert [text for text, _ in given] == ["boom"]


class _ResultDuringHandOver(_Turns):
    """
    A client whose hand-over of ``second`` is where the workers finish and that
    prompt's own result comes back, with the hand-over still to return.
    """

    session: AgentSession

    async def query(self, prompt: str, session_id: str = "default") -> None:
        await super().query(prompt, session_id)
        if prompt == "second":
            # The one message the drain's read in flight takes.
            self.feed.put_nowait(result())
            await _quiet()
            self.session._live_subagents.clear()


def test_a_result_read_as_the_drain_ends_is_not_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Part C (rv-sf-outbox finding 4). The drain has its next read in flight while
    a held prompt is handed over; that read completes and the workers finish
    during the hand-over. What it read is still the session's to take.
    """
    client = _ResultDuringHandOver()

    async def scenario(session: AgentSession, c: _Turns) -> None:
        client.session = session
        await client.feed.put(_working())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        await client.feed.put(result())
        await _quiet()
        assert _notices(client) == 1, "the notice, before the drain"
        assert await session.send("second") is Sent.HELD
        await client.feed.put(result())
        await _quiet()
        await _quiet()
        assert client.asked[-1] == "second"
        assert not session._live_subagents
        assert _status(session, "second") is tx.Receipt.ANSWERED
        assert session._outbox.owed == 0

    _, _, given = _run(monkeypatch, scenario, Policy.PERMISSIVE, client)
    assert given == []


# -- a push's fate (Decided 14) ------------------------------------------------------------


def _fates(monkeypatch: pytest.MonkeyPatch, turn: Any) -> list[bool]:
    """
    A first push taken between turns, and a second handed during the turn it
    opened, after ``turn(client)`` has fed that turn; each push's fate.
    """
    fates: list[bool] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        fates.append(_took(await session.wake(f"{PPTMSTR_SAYS} first")))
        await client.feed.put(_init())
        await client.feed.put(_tool_use())
        await _quiet()
        second = asyncio.ensure_future(_fate(session, f"{PPTMSTR_SAYS} second"))
        await _quiet()
        await turn(client)
        await _quiet()
        if second.done():
            fates.append(second.result())

    _run(monkeypatch, scenario)
    return fates


def test_a_push_that_joined_beside_a_tool_result_was_not_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def joined(client: _Turns) -> None:
        await client.feed.put(_tool_result())
        await client.feed.put(_working())
        await client.feed.put(result())

    assert _fates(monkeypatch, joined) == [True, False]


def test_a_push_handed_into_a_turns_last_reply_runs_next_and_was_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def runs_next(client: _Turns) -> None:
        await client.feed.put(_working("the reply, with no tool call after the push"))
        await client.feed.put(result())
        await client.feed.put(_init())

    assert _fates(monkeypatch, runs_next) == [True, True]


@pytest.mark.parametrize("held", [False, True], ids=["handed-mid-turn", "held"])
def test_a_push_out_or_held_when_the_run_ends_was_not_taken(
    monkeypatch: pytest.MonkeyPatch, held: bool
) -> None:
    """Handed into a turn no result ends, or held behind the operator's prompt."""
    fate: list[asyncio.Future[bool]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        if held:
            assert await session.send("the operator's") is Sent.HANDED
        else:
            assert await session.wake(f"{PPTMSTR_SAYS} first") == Taken()
        await client.feed.put(_init())
        await _quiet()
        fate.append(asyncio.ensure_future(_fate(session, f"{PPTMSTR_SAYS} second")))
        await _quiet()
        assert not fate[0].done()
        assert (_notices(client) == 0) is held

    _run(monkeypatch, scenario)
    assert fate[0].result() is False


def test_a_push_runs_next_only_once_its_turn_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    """A result says the push is queued; it was taken when the turn it runs as opens."""
    states: list[bool] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        assert await session.wake(f"{PPTMSTR_SAYS} first") == Taken()
        await client.feed.put(_init())
        await _quiet()
        second = asyncio.ensure_future(_fate(session, f"{PPTMSTR_SAYS} second"))
        await client.feed.put(_working("the last reply"))
        await client.feed.put(result())
        await _quiet()
        states.append(second.done())
        await client.feed.put(_init())
        await _quiet()
        states.append(second.done() and second.result())

    _run(monkeypatch, scenario)
    assert states == [False, True]


@pytest.mark.parametrize("ended", ["error result", "stream end"])
def test_a_push_queued_behind_a_result_the_run_ends_on_was_not_taken(
    monkeypatch: pytest.MonkeyPatch, ended: str
) -> None:
    """A push queued behind a result that ends the run, or is an error, was never seen to run."""
    fate: list[asyncio.Future[bool]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        assert await session.wake(f"{PPTMSTR_SAYS} first") == Taken()
        await client.feed.put(_init())
        await _quiet()
        fate.append(asyncio.ensure_future(_fate(session, f"{PPTMSTR_SAYS} second")))
        await client.feed.put(_working("the last reply"))
        if ended == "error result":
            await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        else:
            await client.feed.put(result())
        await _quiet()
        assert (ended == "error result") is fate[0].done()

    _run(monkeypatch, scenario)
    assert fate[0].result() is False


class _StuckPoll(_Turns):
    """A client whose context poll waits for ``go`` once ``stuck``."""

    stuck = False

    async def get_context_usage(self) -> dict[str, Any]:
        if self.stuck:
            await asyncio.Event().wait()
        return await super().get_context_usage()


def _held_behind_the_operator(client: _Turns, wake: Any, *, answer: bool = False) -> Any:
    """
    A scenario handing the operator's prompt, then ``wake``, which is held behind
    it. The future answers whether it was taken, or with ``answer`` what
    ``wake`` answered.
    """

    async def scenario(session: AgentSession, c: _Turns) -> asyncio.Future[Any]:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        assert await session.send("the operator's") is Sent.HANDED
        await client.feed.put(_init())
        await _quiet()
        held = asyncio.ensure_future(session.wake(wake) if answer else _fate(session, wake))
        await _quiet()
        assert not held.done() and _notices(client) == 0
        return held

    return scenario


def test_a_push_popped_when_the_run_is_cancelled_at_the_context_poll_is_not_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The result releases the held push, and the run is cancelled at the context
    poll that comes before its hand-over: its waker still hears, so the next
    push to the session is not blocked behind a fate that never comes.
    """
    client = _StuckPoll()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="first", cwd="/w", policy=Policy.STRICT)

    async def main() -> bool:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        held = await _held_behind_the_operator(client, f"{PPTMSTR_SAYS} mail")(session, client)
        client.stuck = True
        await client.feed.put(_working("answering"))
        await client.feed.put(result())
        await _quiet()
        assert not held.done() and _notices(client) == 0, "popped, and stuck before its hand-over"
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        return await asyncio.wait_for(held, 1)

    assert asyncio.run(main()) is False
    assert session._notices == set()


async def _mid_turn_of_a_push(session: AgentSession, client: _Turns) -> None:
    """A first push taken between turns, and the turn it opened under way at a tool call."""
    await client.feed.put(_working())
    await client.feed.put(result())
    await _quiet()
    assert await session.wake(f"{PPTMSTR_SAYS} first") == Taken()
    await client.feed.put(_init())
    await client.feed.put(_tool_use())
    await _quiet()


def _failed(session: AgentSession) -> bool:
    """Whether the session said it failed."""
    return any(
        isinstance(i, AgentFinished) and i.state is AgentState.FAILED
        for i in session.bridge.drain()
    )


def test_a_push_whose_text_raises_is_not_taken_and_the_session_is_not_stalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def raises() -> str | None:
        raise RuntimeError("the board read failed")

    client = _Turns()
    held: list[asyncio.Future[bool]] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        held.append(await _held_behind_the_operator(client, raises)(session, client))
        await client.feed.put(_working("answering"))
        await client.feed.put(result())
        await _quiet()
        assert held[0].done() and held[0].result() is False
        assert session._failure is None and not _failed(session)

    session, _, _ = _run(monkeypatch, scenario, client=client)
    assert session._notices == set() and session._notices_out == []


def test_a_push_whose_text_raises_while_it_is_out_is_settled_by_the_hand_over_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Counted into the turn under way and then failing to render: the notice is
    settled False there and then, with the run still going, so the render is
    inside the ``try`` and not left to the run's end.
    """
    gate = asyncio.Event()

    async def raises_late() -> str | None:
        await gate.wait()
        raise RuntimeError("the board read failed")

    fate: list[asyncio.Future[bool]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        fate.append(asyncio.ensure_future(_fate(session, raises_late)))
        await _quiet()
        assert session._notices_out and not fate[0].done()
        gate.set()
        await _quiet()
        assert fate[0].done() and fate[0].result() is False
        assert session._notices_out == [] and session._notices == set()
        assert session._failure is None and not _failed(session)

    _run(monkeypatch, scenario)


def test_a_held_push_whose_hand_over_is_cancelled_says_the_run_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cause is recorded where the cancel lands, not guessed when the waker reads it."""
    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="first", cwd="/w", policy=Policy.STRICT)

    async def writes_for_ever() -> str | None:
        await asyncio.Event().wait()
        return None

    async def main() -> Taken | NotTaken:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        held = await _held_behind_the_operator(client, writes_for_ever, answer=True)(
            session, client
        )
        await client.feed.put(_working("answering"))
        await client.feed.put(result())
        await _quiet()
        assert not held.done(), "popped, and its text still being written"
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        return await asyncio.wait_for(held, 1)

    assert asyncio.run(main()) == NotTaken(_RUN_ENDED)


def test_a_held_push_whose_hand_over_raises_says_what_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Refuses(_Turns):
        async def query(self, prompt: str, session_id: str = "default") -> None:
            if prompt.startswith(PPTMSTR_SAYS):
                raise BrokenPipeError("closed")
            await super().query(prompt, session_id)

    client = Refuses()
    held: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        held.append(
            await _held_behind_the_operator(client, f"{PPTMSTR_SAYS} mail", answer=True)(
                session, client
            )
        )
        await client.feed.put(_working("answering"))
        await client.feed.put(result())
        await _quiet()

    _run(monkeypatch, scenario, client=client)
    assert held[0].result() == NotTaken("handing it over raised BrokenPipeError")


def test_a_push_released_by_an_error_result_is_not_handed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error result stands: pptmstr hands over none of what it releases."""
    client = _Turns()
    held: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        held.append(
            await _held_behind_the_operator(client, f"{PPTMSTR_SAYS} mail", answer=True)(
                session, client
            )
        )
        await client.feed.put(_working("answering"))
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()

    session, _, _ = _run(monkeypatch, scenario, client=client)
    assert held[0].result() == NotTaken(_WITHHELD)
    assert _notices(client) == 0, "never handed over"
    assert session._notices == set() and not session._outbox.held


@pytest.mark.parametrize(
    ("read", "cause"),
    [
        pytest.param(
            lambda: result(is_error=True, subtype="error_during_execution"),
            _NOT_YET_HANDED,
            id="error",
        ),
        pytest.param(_tool_result, _NOT_YET_HANDED_TOOL, id="tool-result"),
    ],
)
def test_a_push_in_flight_when_a_result_is_read_says_it_was_not_yet_handed(
    monkeypatch: pytest.MonkeyPatch, read: Any, cause: str
) -> None:
    """
    Counted into the turn, and its text still being written when the result is
    read: the text is finished after it and the client is not asked for it, and
    its cause says pptmstr had not handed it, not that it joined a turn or that
    the turn ended in an error.
    """
    gate = asyncio.Event()

    async def late() -> str | None:
        await gate.wait()
        return f"{PPTMSTR_SAYS} mail"

    fate: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        fate.append(asyncio.ensure_future(session.wake(late)))
        await _quiet()
        await client.feed.put(read())
        await _quiet()
        gate.set()
        await _quiet()
        assert fate[0].done() and fate[0].result() == NotTaken(cause)
        assert _notices(client) == 1, "only the first push was handed"

    _run(monkeypatch, scenario)


def test_a_push_offered_while_an_error_stands_is_withheld(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Between turns, with nobody to release it: pptmstr does not hand it over."""
    fate: list[Taken | NotTaken] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        fate.append(await session.wake(f"{PPTMSTR_SAYS} mail"))
        assert _notices(client) == 0, "never handed over"

    _run(monkeypatch, scenario)
    assert fate == [NotTaken(_WITHHELD)]


def test_a_push_whose_text_is_written_as_an_error_result_is_read_is_withheld(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Pins the check right before the query (``_wake_now``): no error stood when
    the push's text was begun, and one has been read by the time it is written,
    so nothing is handed into it.
    """
    gate = asyncio.Event()

    async def late() -> str | None:
        await gate.wait()
        return f"{PPTMSTR_SAYS} mail"

    fate: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        fate.append(asyncio.ensure_future(session.wake(late)))
        await _quiet()
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        gate.set()
        await _quiet()
        assert _notices(client) == 0, "never handed over"

    _run(monkeypatch, scenario)
    assert fate[0].result() == NotTaken(_WITHHELD)


class _SlowQuery(_Turns):
    """A client whose hand-over of pptmstr's words waits for ``gate``."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()

    async def query(self, prompt: str, session_id: str = "default") -> None:
        if prompt.startswith(PPTMSTR_SAYS):
            await self.gate.wait()
        await super().query(prompt, session_id)


def test_a_push_handed_as_an_error_result_is_read_settles_not_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Pins the check after the hand-over (``_wake_now``): no error stood when the
    client was asked, and one has been read by the time it has taken it.
    Nothing else settles it, since no result is read after it.
    """
    client = _SlowQuery()
    fate: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        fate.append(asyncio.ensure_future(session.wake(f"{PPTMSTR_SAYS} mail")))
        await _quiet()
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        client.gate.set()
        await _quiet()
        assert _notices(client) == 1, "handed over, so the cause is not that it was withheld"
        assert session._withheld == [f"{PPTMSTR_SAYS} mail"], "kept, to be sent after a good result"

    _run(monkeypatch, scenario, client=client)
    assert fate[0].result() == NotTaken(_HANDED_INTO_ERROR)


def test_a_push_queued_behind_a_result_that_is_an_error_settles_with_that_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Pins the check in ``_answered`` alone: a push already handed into the turn is
    settled by the error result, not left to run next. The hand-over check cannot
    answer for it, since it ran before the result was read.
    """
    fate: list[asyncio.Future[bool]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        fate.append(asyncio.ensure_future(_fate(session, f"{PPTMSTR_SAYS} second")))
        await _quiet()
        assert _notices(client) == 2 and not fate[0].done(), "handed, and not yet known"
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert fate[0].done() and fate[0].result() is False

    _run(monkeypatch, scenario)


def _a_429(client: _Turns, resets_in: float | None, *, result_first: bool = False) -> Any:
    """
    What feeds the rate limit's rejection (a reset ``resets_in`` seconds ahead,
    if known) and the failed result, in either order.
    """

    async def feed() -> None:
        failed = result(is_error=True, errors=[], api_error_status=429)
        if result_first:
            await client.feed.put(failed)
        if resets_in is not None:
            await client.feed.put(rate("rejected", int(time.time() + resets_in)))
        if not result_first:
            await client.feed.put(failed)

    return feed()


def _never_wakes(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rate-limit retry that is armed and never reaches its reset."""

    async def forever(delay: float) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr("pptmstr.driver._sleep", forever)


@pytest.mark.parametrize(
    "resets_in",
    [None, LIMIT_HOLD_MAX_S + 3600.0, 600.0],
    ids=["reset-unknown", "reset-too-far", "held"],
)
@pytest.mark.parametrize("result_first", [False, True], ids=["rejection-first", "result-first"])
def test_pushes_a_rate_limit_releases_are_not_handed_over(
    monkeypatch: pytest.MonkeyPatch, resets_in: float | None, result_first: bool
) -> None:
    """
    Whether the limit is reported or held for a retry, and whichever of its
    rejection and its result is read first, an error result stands: the two
    pushes it releases are never handed over and neither is taken.
    """
    _never_wakes(monkeypatch)
    client = _Turns()
    held: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        held.append(
            await _held_behind_the_operator(client, f"{PPTMSTR_SAYS} mail", answer=True)(
                session, client
            )
        )
        held.append(asyncio.ensure_future(session.wake(f"{PPTMSTR_SAYS} more mail")))
        await _quiet()
        await client.feed.put(_working("answering"))
        await _a_429(client, resets_in, result_first=result_first)
        await _quiet()
        assert session._failure is not None

    session, _, _ = _run(monkeypatch, scenario, client=client)
    assert [f.result() for f in held] == [NotTaken(_WITHHELD)] * 2
    assert _notices(client) == 0, "never handed over"
    assert session._notices == set() and not session._outbox.held


@pytest.mark.parametrize("result_first", [False, True], ids=["rejection-first", "result-first"])
def test_a_push_offered_between_the_retrys_wake_and_a_good_result_is_withheld(
    monkeypatch: pytest.MonkeyPatch, result_first: bool
) -> None:
    """
    The retry's wake is the only push handed while the limit's error stands, and
    that error is cleared by the next good result, the retry's own turn's:
    a push offered before it is withheld, and one offered after it is taken.
    """

    async def at_once(delay: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr("pptmstr.driver._sleep", at_once)
    fate: list[Taken | NotTaken] = []

    async def mail() -> str | None:
        return f"{PPTMSTR_SAYS} mail"

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _a_429(client, 600.0, result_first=result_first)
        await _quiet()
        assert client.asked[-1] == LIMIT_RETRY_NOTICE
        assert session._failure is not None
        fate.append(await session.wake(mail))
        assert client.asked[-1] == LIMIT_RETRY_NOTICE, "withheld, not handed"
        await client.feed.put(_init())
        await client.feed.put(_working("back"))
        await client.feed.put(result())
        await _quiet()
        assert session._failure is None, "the retry's turn ended well"
        fate.append(await session.wake(mail))
        assert _notices(client) == 1, "handed once: link mail is not kept"

    _run(monkeypatch, scenario)
    assert fate == [NotTaken(_WITHHELD), Taken()]


def test_the_retry_after_a_held_rate_limit_is_handed_over_and_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retry's own wake counts: it is the one the armed retry exists to send."""

    async def at_once(delay: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr("pptmstr.driver._sleep", at_once)

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _a_429(client, 600.0)
        await _quiet()
        assert client.asked[-1] == LIMIT_RETRY_NOTICE
        assert not _failed(session), "the retry's wake was taken, so the failure is not reported"

    _run(monkeypatch, scenario)


@pytest.mark.parametrize("result_first", [False, True], ids=["rejection-first", "result-first"])
def test_a_retry_wake_whose_retry_was_cancelled_is_not_handed(
    monkeypatch: pytest.MonkeyPatch, result_first: bool
) -> None:
    """
    The reset passes while the operator's prompt is under way, so the retry's
    wake is held behind it. That turn ends in a 429 with a later reset, whichever
    of its rejection and its result is read first, and "the limit has reset" is
    never said into the new limit. Rejection first, the new retry replaces the
    old one: cancelling it cancels the future its wake waits on, and a wake whose
    fate is settled is not handed (``_wake_now``). Result first, the result
    releases the wake before the rejection is read, and it is withheld, for the
    newer failure stands (``_error_stands``): the old retry then reports nothing,
    since the failure it was armed for has been replaced. Nor is it kept: the new
    retry covers it.
    """
    reset_passes = asyncio.Event()
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)
        await (reset_passes if len(sleeps) == 1 else asyncio.Event()).wait()

    monkeypatch.setattr("pptmstr.driver._sleep", sleep)
    notices: list[_Notice] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        made = session._new_notice

        def record() -> _Notice:
            notices.append(made())
            return notices[-1]

        session._new_notice = record  # type: ignore[method-assign]
        await client.feed.put(_working())
        await _a_429(client, 600.0)
        await _quiet()
        assert len(sleeps) == 1, "the first retry is armed"
        assert await session.send("the operator's") is Sent.HANDED
        await client.feed.put(_init())
        await _quiet()
        reset_passes.set()
        await _quiet()
        assert len(notices) == 1 and not notices[0].fate.done(), "held behind the prompt"
        await client.feed.put(_working("answering"))
        await _a_429(client, 1200.0, result_first=result_first)
        await _quiet()
        assert len(sleeps) == 2, "a retry for the new reset is armed"
        assert LIMIT_RETRY_NOTICE not in client.asked, "the limit has not reset"
        if result_first:
            assert notices[0].fate.done() and notices[0].why == _WITHHELD
            assert not _failed(session), "the replaced failure is not reported again"
        else:
            assert notices[0].fate.cancelled(), "its waiter was cancelled with its retry"
        assert session._withheld == [] and session._notices == set()

    _run(monkeypatch, scenario)


def test_a_retry_wake_is_withheld_by_a_later_error_that_is_not_a_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The retry armed for a rate limit is not cancelled by a later error that is
    no rate limit. The reset passes while the operator's prompt is under way, so
    the retry's wake exists before the error is read, held behind that prompt.
    The error then ends the prompt's turn, and the wake is withheld: the failure
    standing is reported, not the one the retry was armed for. Read before the
    reset, the same error is the failure the wake carries and is not withheld (a
    known limit, see the delivery note).
    """
    reset_passes = asyncio.Event()

    async def sleep(delay: float) -> None:
        await reset_passes.wait()

    monkeypatch.setattr("pptmstr.driver._sleep", sleep)
    notices: list[_Notice] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        made = session._new_notice

        def record() -> _Notice:
            notices.append(made())
            return notices[-1]

        session._new_notice = record  # type: ignore[method-assign]
        await client.feed.put(_working())
        await _a_429(client, 600.0)
        await _quiet()
        assert await session.send("the operator's") is Sent.HANDED
        await client.feed.put(_init())
        await _quiet()
        reset_passes.set()
        await _quiet()
        assert len(notices) == 1 and not notices[0].fate.done(), "held behind the prompt"
        session.bridge.drain()
        await client.feed.put(_working("answering"))
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert LIMIT_RETRY_NOTICE not in client.asked, "the limit has not reset into anything"
        assert notices[0].fate.done() and notices[0].why == _WITHHELD
        failed = [
            i
            for i in session.bridge.drain()
            if isinstance(i, AgentFinished) and i.state is AgentState.FAILED
        ]
        assert failed == [session._failure], "only the failure standing is reported"

    _run(monkeypatch, scenario)


def test_a_rate_limit_read_in_the_drain_hands_over_no_push(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The drain, which the workers keep running, releases held pushes as the run loop does."""
    client = _Turns()
    held: list[asyncio.Future[bool]] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        await client.feed.put(_working())
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        await client.feed.put(result())
        await _quiet()
        assert await session.send("the operator's") is Sent.HANDED
        await client.feed.put(_init())
        await _quiet()
        held.append(asyncio.ensure_future(_fate(session, f"{PPTMSTR_SAYS} mail")))
        await _quiet()
        assert not held[0].done() and _notices(client) == 0
        await client.feed.put(_working("answering"))
        await _a_429(client, None)
        await _quiet()

    _run(monkeypatch, scenario, client=client)
    assert held[0].result() is False
    assert _notices(client) == 0, "never handed over"


async def _why_not_taken(session: AgentSession, text: Any, then: Any = None) -> Taken | NotTaken:
    """The answer to ``text``, once ``then`` has run after it was offered."""
    fate = asyncio.ensure_future(session.wake(text))
    await _quiet()
    if then is not None:
        await then()
        await _quiet()
    return await asyncio.wait_for(fate, 1)


def test_a_push_not_taken_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    said: dict[str, Taken | NotTaken] = {}

    async def scenario(session: AgentSession, client: _Turns) -> None:
        async def joined() -> None:
            await client.feed.put(_tool_result())
            await client.feed.put(_working())
            await client.feed.put(result())

        async def error() -> None:
            await client.feed.put(result(is_error=True, subtype="error_during_execution"))

        async def cut() -> None:
            await client.feed.put(result(terminal_reason="aborted_tools"))

        async def raises() -> str | None:
            raise RuntimeError("the board read failed")

        for name, text, then in (
            ("joined", f"{PPTMSTR_SAYS} a", joined),
            ("render", raises, None),
            ("cut", f"{PPTMSTR_SAYS} c", cut),
            ("error", f"{PPTMSTR_SAYS} b", error),
        ):
            await _mid_turn_of_a_push(session, client)
            said[name] = await _why_not_taken(session, text, then)
            # Back to rest: the next scenario opens its own turn.
            await client.feed.put(result())
            await _quiet()
            session._failure = None

    _run(monkeypatch, scenario)
    assert said == {
        "joined": NotTaken(not_taken("it joined a turn beside a tool result")),
        "render": NotTaken("writing the push raised RuntimeError"),
        "cut": NotTaken(_CUT_SHORT),
        "error": NotTaken(_ERROR_RESULT),
    }


def test_a_push_the_run_ends_on_and_one_with_no_client_say_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fate: list[asyncio.Future[Taken | NotTaken]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        fate.append(asyncio.ensure_future(session.wake(f"{PPTMSTR_SAYS} second")))
        await _quiet()

    _run(monkeypatch, scenario)
    assert fate[0].result() == NotTaken(_RUN_ENDED)

    idle = AgentSession(Bridge(), task="first", cwd="/w", policy=Policy.STRICT)
    assert asyncio.run(idle.wake(f"{PPTMSTR_SAYS} x")) == NotTaken(not_taken("there was no client"))


def _the_shell_offers(session: AgentSession, which: str) -> list[str]:
    """
    What ``app._ask_answer`` or ``app._tell_charter`` (``which``) offers the
    session as ``s``'s root, run on the loop as the bridge would: the texts, in
    order. The pool is the session for ``s`` and refuses any other root.
    """
    import types

    from pptmstr import app
    from pptmstr.intents import LinkCharterEdited
    from pptmstr.store import _apply
    from tests.test_app import _charter_linked

    offered: list[str] = []

    async def wake(root: Any, text: Any) -> Taken | NotTaken:
        if root != ("s", None):
            return NotTaken("no session")
        offered.append(text)
        return await session.wake(text)

    state = types.SimpleNamespace(
        pool=types.SimpleNamespace(wake=wake),
        bridge=types.SimpleNamespace(submit=asyncio.ensure_future),
    )
    if which == "ask":
        row = types.SimpleNamespace(node=("s", None), question="q1", channel="brand")
        app._ask_answer(state, row)  # type: ignore[arg-type]
    else:
        before = _charter_linked()
        intent = LinkCharterEdited("k1", "posts\nvia hub", 3.0)
        after, _ = _apply(before, intent, 3.0)
        app._tell_charter(state, before, intent, after)  # type: ignore[arg-type]
    return offered


@pytest.mark.parametrize("which", ["ask", "charter"])
def test_a_wake_the_operator_asked_for_waits_out_an_error_and_is_sent_once(
    monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """
    The ask-to-answer wake and the charter tell are plain texts, which no store
    order sends again: offered during a hold, each waits for the next good
    result and is then handed over once, and not again at the results after.
    """
    seen: list[list[str]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        offered = _the_shell_offers(session, which)
        await _quiet()
        (text,) = offered[:1]
        seen.append([p for p in client.asked if p == text])
        await client.feed.put(_init())
        await client.feed.put(_working("back"))
        await client.feed.put(result())
        await _quiet()
        seen.append([p for p in client.asked if p == text])
        for _ in range(2):
            await client.feed.put(_init())
            await client.feed.put(result())
            await _quiet()
        seen.append([p for p in client.asked if p == text])

    _run(monkeypatch, scenario)
    assert [len(each) for each in seen] == [0, 1, 1]


def test_a_text_withheld_again_by_a_later_error_waits_for_the_good_result_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kept again and not lost: sent at the next good result, once."""
    text = f"{PPTMSTR_SAYS} operator edit"
    counts: list[int] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert await session.wake(text) == NotTaken(_WITHHELD)
        # An error is read before the first good result's resend has run.
        await client.feed.put(result())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        counts.append(client.asked.count(text))
        await client.feed.put(result())
        await _quiet()
        counts.append(client.asked.count(text))

    _run(monkeypatch, scenario)
    assert counts == [0, 1]


def test_a_push_that_is_a_callable_is_not_kept_when_it_is_withheld(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The store orders a push again: the session holds nothing for it."""

    async def push() -> str | None:
        return f"{PPTMSTR_SAYS} mail"

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert await session.wake(push) == NotTaken(_WITHHELD)
        assert session._withheld == [], "nothing kept for a push"
        await client.feed.put(result())
        await _quiet()
        assert _notices(client) == 0, "and nothing sent after the good result"

    _run(monkeypatch, scenario)


@pytest.mark.parametrize(
    ("read", "cause", "kept"),
    [
        pytest.param(
            lambda: result(is_error=True, subtype="error_during_execution"),
            _NOT_YET_HANDED,
            True,
            id="error",
        ),
        pytest.param(_tool_result, _NOT_YET_HANDED_TOOL, False, id="tool-result"),
    ],
)
def test_a_text_in_flight_when_a_result_is_read_is_handed_anyway_and_says_what_was_read(
    monkeypatch: pytest.MonkeyPatch, read: Any, cause: str, kept: bool
) -> None:
    """
    The client is mid-hand-over when the result is read (``_SlowQuery``), and
    its text goes out once it is let go: the push may really be handed there.
    The cause says what pptmstr read; after an error result the plain text is
    kept, so it can be sent twice, and after a tool result it is not.
    """
    text = f"{PPTMSTR_SAYS} ask"
    client = _SlowQuery()
    fate: list[asyncio.Future[Taken | NotTaken]] = []
    counts: list[int] = []

    async def scenario(session: AgentSession, c: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        await client.feed.put(_init())
        await client.feed.put(_delta())
        await _quiet()
        fate.append(asyncio.ensure_future(session.wake(text)))
        await _quiet()
        await client.feed.put(read())
        await _quiet()
        client.gate.set()
        await _quiet()
        assert session._withheld == ([text] if kept else [])
        await client.feed.put(result())
        await _quiet()
        counts.append(client.asked.count(text))

    _run(monkeypatch, scenario, client=client)
    assert fate[0].result() == NotTaken(cause)
    assert counts == [2 if kept else 1]


def test_a_text_handed_into_a_turn_that_ends_in_an_error_is_sent_again_after_a_good_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The error read after the hand-over settles it not taken, and the text is kept."""
    text = f"{PPTMSTR_SAYS} ask"
    counts: list[int] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        fate = asyncio.ensure_future(session.wake(text))
        await _quiet()
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert fate.result() == NotTaken(_ERROR_RESULT)
        assert session._withheld == [text]
        await client.feed.put(_init())
        await client.feed.put(result())
        await _quiet()
        counts.append(client.asked.count(text))

    _run(monkeypatch, scenario)
    assert counts == [2], "handed in the turn, and sent again after the good result"


def test_the_limit_retrys_own_text_is_never_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reset it announces has passed by the next good result: it is not sent again."""

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        fate = asyncio.ensure_future(session.wake(LIMIT_RETRY_NOTICE))
        await _quiet()
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert fate.result() == NotTaken(_ERROR_RESULT)
        assert session._withheld == []

    _run(monkeypatch, scenario)


def test_a_text_kept_twice_while_an_error_stands_is_sent_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Repeated presses and edits of one text, and a different one beside it. A
    text kept again moves to the end, so the last one sent is the newest.
    """
    ask, other = f"{PPTMSTR_SAYS} ask", f"{PPTMSTR_SAYS} other"
    kept: list[list[str]] = []
    counts: list[tuple[int, int]] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        for text in (ask, other, ask):
            assert await session.wake(text) == NotTaken(_WITHHELD)
        kept.append(list(session._withheld))
        await client.feed.put(_init())
        await client.feed.put(result())
        await _quiet()
        counts.append((client.asked.count(ask), client.asked.count(other)))

    _run(monkeypatch, scenario)
    assert kept == [[other, ask]] and counts == [(1, 1)]


@pytest.mark.parametrize("in_the_drain", [False, True], ids=["run-loop", "drain"])
def test_a_kept_text_is_sent_at_once_while_the_workers_run(
    monkeypatch: pytest.MonkeyPatch, in_the_drain: bool
) -> None:
    """
    After SUPERVISING is said, the run loop's and the drain's good results each
    send what was kept (``_send_withheld``): the workers' wait does not hold it
    to the end of the drain, which may be hours.
    """
    text = f"{PPTMSTR_SAYS} ask"
    counts: list[int] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        if in_the_drain:
            await client.feed.put(result())
            await _quiet()
            await client.feed.put(_init())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert await session.wake(text) == NotTaken(_WITHHELD)
        assert session._failure is not None
        await client.feed.put(_init())
        await client.feed.put(result())
        await _quiet()
        counts.append(client.asked.count(text))

    _run(monkeypatch, scenario)
    assert counts == [1]


def test_a_text_cut_short_or_left_at_the_run_end_is_not_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Only an error result keeps a text: a turn cut short, a cancel inside the
    query and a run that ends with the text out do not.
    """
    text = f"{PPTMSTR_SAYS} ask"
    kept: list[str | None] = []
    fate: list[asyncio.Future[Taken | NotTaken]] = []
    client = _SlowQuery()
    client.gate.set()

    async def scenario(session: AgentSession, c: _Turns) -> None:
        real = session._keep

        def keep(notice: _Notice) -> None:
            kept.append(notice.text)
            real(notice)

        session._keep = keep  # type: ignore[method-assign]
        await _mid_turn_of_a_push(session, client)
        fate.append(asyncio.ensure_future(session.wake(text)))
        await _quiet()
        await client.feed.put(result(terminal_reason="aborted_tools"))
        await _quiet()
        await client.feed.put(result())
        await _quiet()
        client.gate.clear()
        waiter = asyncio.ensure_future(session.wake(text))
        await _quiet()
        waiter.cancel()
        await _quiet()
        fate.append(waiter)
        client.gate.set()
        await _mid_turn_of_a_push(session, client)
        fate.append(asyncio.ensure_future(session.wake(text)))
        await _quiet()

    _run(monkeypatch, scenario, client=client)
    assert fate[0].result() == NotTaken(_CUT_SHORT)
    assert fate[1].cancelled()
    assert fate[2].result() == NotTaken(_RUN_ENDED)
    assert kept == []


def test_a_text_whose_waiter_was_cancelled_is_not_kept_by_the_error_that_follows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Handed during a turn, its fate waits for that turn's result. Its waiter is
    cancelled, which cancels the fate, so the error result settles nothing and
    keeps nothing.
    """
    text = f"{PPTMSTR_SAYS} ask"

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await _mid_turn_of_a_push(session, client)
        waiter = asyncio.ensure_future(session.wake(text))
        await _quiet()
        assert text in client.asked and not waiter.done(), "handed, and waiting on the result"
        waiter.cancel()
        await _quiet()
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert session._withheld == []

    _run(monkeypatch, scenario)


class _SlowContext(_Turns):
    """A client whose context poll yields before it answers, as the control round trip does."""

    async def get_context_usage(self) -> dict[str, Any]:
        await _quiet()
        return await super().get_context_usage()


def test_a_kept_text_is_sent_after_the_state_of_the_good_result_is_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The run loop awaits the context poll between a good result and saying
    AWAITING_INPUT. A resent turn's THINKING comes after it and is never
    overwritten by it.
    """
    text = f"{PPTMSTR_SAYS} ask"
    states: list[AgentState] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        assert await session.wake(text) == NotTaken(_WITHHELD)
        session.bridge.drain()
        await client.feed.put(_init())
        await client.feed.put(result())
        for _ in range(3):
            await _quiet()
        assert client.asked.count(text) == 1
        states.extend(i.state for i in session.bridge.drain() if isinstance(i, StateChanged))

    _run(monkeypatch, scenario, client=_SlowContext())
    assert AgentState.AWAITING_INPUT in states
    assert states[-1] is AgentState.THINKING


@pytest.mark.parametrize("result_first", [False, True], ids=["rejection-first", "result-first"])
def test_a_rate_limit_whose_rejection_names_no_reset_withholds_and_arms_no_retry(
    monkeypatch: pytest.MonkeyPatch, result_first: bool
) -> None:
    """A rejection with no reset is no hold: the error stands, reported, with no retry armed."""
    fate: list[Taken | NotTaken] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        failed = result(is_error=True, errors=[], api_error_status=429)
        for message in (failed, rate("rejected")) if result_first else (rate("rejected"), failed):
            await client.feed.put(message)
        await _quiet()
        assert session._failure is not None and session._limit_retry is None
        fate.append(await session.wake(f"{PPTMSTR_SAYS} mail"))
        assert _notices(client) == 0, "never handed over"

    _run(monkeypatch, scenario)
    assert fate == [NotTaken(_WITHHELD)]


def test_a_push_not_taken_is_settled_with_a_cause() -> None:
    async def main() -> None:
        notice = _Notice(asyncio.get_running_loop().create_future())
        with pytest.raises(ValueError):
            notice.settle_not_taken("")
        assert not notice.fate.done()

    asyncio.run(main())
