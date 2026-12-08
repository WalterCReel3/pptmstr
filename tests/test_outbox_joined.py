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
from pptmstr.driver import AgentSession, Author, Outbox, Sent, _Held
from pptmstr.gate.policy import Policy
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.waketext import PPTMSTR_SAYS
from tests.test_driver import _caught_up, _quiet, _Turns, _working, result

INJECTED = {"kind": "task-notification"}


async def _nothing() -> bool:
    return True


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
        await _caught_up(client)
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
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        assert _status(session, "second") is tx.Receipt.MID_TURN
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        for _ in range(503):
            await client.feed.put(_delta())
        await client.feed.put(_working("the same reply, whole"))
        await client.feed.put(result())
        await _caught_up(client)
        assert session._outbox.owed == 1
        assert _notices(client) == 0, "sb-4: the operator's own turn is still to run"
        assert _status(session, "first") is tx.Receipt.ANSWERED
        assert _status(session, "second") is tx.Receipt.HANDED, "not answered before its turn"
        assert not session.transcript.turn_open()

        await client.feed.put(_init())
        await _caught_up(client)
        opened = session.transcript.published_length
        assert session.transcript.turn() == (opened, True), "its turn opens at its own init"
        assert session.transcript.turn_opened_by() is SegmentKind.SYSTEM
        await client.feed.put(_working("answering the second"))
        await client.feed.put(result())
        await _caught_up(client)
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
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        assert _status(session, "second") is tx.Receipt.MID_TURN
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        await client.feed.put(_tool_result())
        await _caught_up(client)
        assert _status(session, "second") is tx.Receipt.JOINED
        await client.feed.put(_working("went on"))
        await client.feed.put(result())
        await _caught_up(client)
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
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        await client.feed.put(_tool_result())
        await client.feed.put(result(terminal_reason="aborted_tools"))
        await _caught_up(client)
        assert _status(session, "second") is tx.Receipt.JOINED
        # A later turn's words are not about it: its turn is over.
        assert await session.send("third") is Sent.HANDED
        await client.feed.put(_init())
        await client.feed.put(_working("answering third"))
        await client.feed.put(result())
        await _caught_up(client)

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
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        assert client.asked == ["first", "second"], "sb-4: the notice waits for the turn"
        await client.feed.put(_tool_result())
        await client.feed.put(_working("answering both"))
        await client.feed.put(result())
        await _caught_up(client)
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
        await _caught_up(client)
        await client.feed.put(_init())
        await client.feed.put(_tool_use() if joined else _delta())
        await _caught_up(client)
        assert await session.send("second") is Sent.HANDED
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        assert _notices(client) == 0
        if joined:
            await client.feed.put(_tool_result())
            await client.feed.put(_working())
        await client.feed.put(result(origin=INJECTED))
        await _caught_up(client)
        if joined:
            assert _status(session, "second") is tx.Receipt.JOINED
            assert _notices(client) == 1
            return
        assert _status(session, "second") is tx.Receipt.HANDED
        assert _notices(client) == 0, "sb-4: its own turn is still to run"
        await client.feed.put(_init())
        await client.feed.put(_working("answering second"))
        await client.feed.put(result())
        await _caught_up(client)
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
        await _caught_up(client)
        assert await session.wake(f"{PPTMSTR_SAYS} mail") is True
        await client.feed.put(_init())
        await client.feed.put(_tool_use())
        await client.feed.put(_tool_result())
        await client.feed.put(_working())
        await client.feed.put(result(origin=INJECTED))
        await _caught_up(client)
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
        await _caught_up(client)
        sending = asyncio.ensure_future(session.send("boom"))
        await _caught_up(client)
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        assert _notices(client) == 0, "held behind boom"
        client.go.set()
        with pytest.raises(ConnectionError):
            await sending
        await _caught_up(client)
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
    import time

    client = _ResultDuringHandOver()

    async def scenario(session: AgentSession, c: _Turns) -> None:
        client.session = session
        await client.feed.put(_working())
        await _caught_up(client)
        session.set_policy(Policy.STRICT)
        await _caught_up(client)
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        await client.feed.put(result())
        await _caught_up(client)
        assert _notices(client) == 1, "the notice, before the drain"
        assert await session.send("second") is Sent.HELD
        await client.feed.put(result())
        await _caught_up(client)
        await _caught_up(client)
        assert client.asked[-1] == "second"
        assert not session._live_subagents
        assert _status(session, "second") is tx.Receipt.ANSWERED
        assert session._outbox.owed == 0

    _, _, given = _run(monkeypatch, scenario, Policy.PERMISSIVE, client)
    assert given == []
