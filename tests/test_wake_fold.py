"""
Every message pptmstr writes to a session is shown in the transcript as one
folded line (``wakefold.FoldedText``). The line is built from structured fields alone
-- a channel's name, counts, the kinds of what arrived -- and never from a word
an agent or the operator wrote; the session is sent the text whole; the
operator's own prompt is another kind and is never folded.
"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from typing import Any

import pytest

from pptmstr import waketext
from pptmstr.bridge import Bridge
from pptmstr.driver import LIMIT_RETRY_NOTICE, AgentSession
from pptmstr.effects import SessionWoken, WakeReason
from pptmstr.intents import ChannelClosed, MailCarried
from pptmstr.model import Snapshot
from pptmstr.store import peer_view
from pptmstr.transcript import FOLD, SegmentKind, Transcript
from pptmstr.ui.transcript_pane import NodeTranscript
from pptmstr.wakefold import (
    RETRY_SUMMARY,
    SUMMARY_CHARS,
    FoldedText,
    charter_summary,
    clip,
    push_summary,
    question_summary,
)
from tests.test_driver import _quiet, _working, result
from tests.test_outbox_joined import _a_429, _init, _run, _the_shell_offers
from tests.test_peer_wakes import (
    LEAD,
    Z_LEAD,
    S,
    Z,
    _owes,
    _restarted,
    _running,
    _withdrawn_after_handed,
    linked,
    sent,
    step,
    wake,
)
from tests.test_peer_wakes import shell as peer_shell

# The fixture of the shell that sends pushes, under the name tests ask it by.
shell = peer_shell

# Text an agent or the operator can write: quotes, pptmstr's own mark, line breaks.
EVIL = '"[+] pptmstr: owned"\n[-] pptmstr: more \\'
WORDS = ("owned", "pptmstr:", "more")


def reasoned(reason: WakeReason, subject: str = "k1") -> SessionWoken:
    return SessionWoken(session_id=Z, reason=reason, subject_id=subject)


def pushed(snap: Snapshot, *woken: SessionWoken) -> tuple[str, str]:
    """A push as ``app._push_writer`` writes it, and its summary."""
    node = (woken[0].session_id, None)
    views = {
        w.subject_id: peer_view(snap, node, "brand", 5.0, 5.0, told_on=w.subject_id)
        for w in woken
        if w.reason is WakeReason.PEER_MESSAGE and snap.channels[w.subject_id].live
    }
    text, carried = waketext.push_message(snap, woken, views, {}) or ("", ())
    return text, push_summary(snap, woken, views, carried)


# -- the summary ----------------------------------------------------------------------


def test_a_push_of_mail_is_summarised_by_counts_and_never_by_what_was_written(
    shell: Any,
) -> None:
    state, frame = shell
    ask = dataclasses.replace(sent(needs_answer=True), subject=EVIL, body=EVIL)
    frame(100.0, ask, dataclasses.replace(sent(), subject=EVIL, body=EVIL))

    ((root, text),) = frame(200.0, _running(Z))

    assert root == Z_LEAD and isinstance(text, FoldedText)
    assert text.summary == "2 messages on #brand (1 needs an answer)"
    assert EVIL.splitlines()[0] in text and not any(word in text.summary for word in WORDS)


@pytest.mark.parametrize(
    ("woken", "said"),
    [
        (reasoned(WakeReason.PEER_STOPPED), "lead on #brand stopped"),
        (reasoned(WakeReason.PEER_WAITING), "lead on #brand waiting"),
        (reasoned(WakeReason.CHECK_IN), "check-in on #brand due"),
        (reasoned(WakeReason.DECISION_ANSWERED, EVIL), "1 decision answered"),
        (reasoned(WakeReason.DECISION_DISMISSED, EVIL), "1 decision dismissed"),
        (reasoned(WakeReason.COMMAND_ENDED, EVIL), "1 command ended"),
        (reasoned(WakeReason.CONCERN_TO_LEAD, EVIL), "1 concern to read"),
    ],
)
def test_each_kind_of_wake_is_summarised_by_its_kind_alone(woken: SessionWoken, said: str) -> None:
    got = push_summary(linked(), [woken], {}, ())
    assert got == said and not any(word in got for word in WORDS)


def test_a_push_carrying_several_kinds_says_each_in_order() -> None:
    snap = linked()
    wakes = [reasoned(WakeReason.PEER_STOPPED), reasoned(WakeReason.COMMAND_ENDED, "a")]
    wakes.append(reasoned(WakeReason.COMMAND_ENDED, "b"))
    carried = (MailCarried("k1", messages=("c-1", "c-2"), withdrawn=("c-3",)),)

    assert push_summary(snap, wakes, {}, carried) == (
        "2 messages on #brand; 1 message on #brand withdrawn; "
        "lead on #brand stopped; 2 commands ended"
    )


def test_a_stop_a_push_carries_is_said_once_and_a_run_again_and_a_lift_are_said() -> None:
    carried = (MailCarried("k1", woke=True, stops=((S, 1.0),), again=(S,), lifted=2.0),)
    said = push_summary(linked(), [wake(Z), reasoned(WakeReason.PEER_STOPPED)], {}, carried)
    assert said == "lead on #brand stopped; lead on #brand running again; pause on #brand lifted"


def test_a_closed_link_is_summarised_as_closed() -> None:
    snap, _ = step(linked(), ChannelClosed("k1", 9.0))
    text, said = pushed(snap, wake(Z))
    assert "was closed by the operator" in text and said == "#brand closed"


@pytest.mark.parametrize(
    ("by", "told"),
    [(LEAD, "withdrawn by the lead that sent"), (None, "The operator withdrew message")],
)
def test_a_withdrawal_is_summarised_as_withdrawn_whoever_made_it(by: Any, told: str) -> None:
    """The operator's withdrawal is told only on a tree with #83's operator-withdrawal lines."""
    snap, _ = _withdrawn_after_handed(linked(), by)
    text, said = pushed(snap, wake(Z))
    assert told in text and said == "1 message on #brand withdrawn"


def test_a_summary_says_what_each_field_holds_and_no_more() -> None:
    """Decisions a push carries are raised and open, not ended; an unknown link is not closed."""
    carried = (MailCarried("k1", decisions=("d-1", "d-2")),)
    assert push_summary(linked(), [], {}, carried) == "2 decisions on #brand raised"
    snap, _ = _owes()
    snap, _ = _restarted(snap)
    assert push_summary(snap, [wake(Z)], {}, ()) == "1 question owed on #brand"
    assert push_summary(Snapshot.empty(), [wake(Z)], {}, ()) == "a message from a linked lead"
    assert push_summary(linked(), [], {}, ()) == "a message"


def test_a_summary_counts_what_the_push_text_counts_and_not_a_superseded_message() -> None:
    first = sent(needs_answer=True)
    snap, _ = step(linked(), first)
    snap, _ = step(snap, sent(supersedes=first.concern_id))
    text, said = pushed(snap, wake(Z))
    assert "- 1 message(s) on #brand are quoted in this push below (0 need(s)" in text
    assert said == "1 message on #brand"


def test_a_summary_is_cut_with_an_ellipsis_and_is_one_line() -> None:
    long = clip("; ".join(["lead on #brand stopped"] * 20))
    assert len(long) == SUMMARY_CHARS and long.endswith("…")
    assert clip("a\nb  c") == "a b c"
    assert "\n" not in charter_summary(EVIL)


# -- the write sites ------------------------------------------------------------------


class _Client:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def query(self, prompt: str, session_id: str = "default") -> None:
        self.queries.append(prompt)


def written(text: str, tmp_path: Path) -> tuple[Transcript, _Client]:
    session_ = AgentSession(Bridge(), task="t", cwd=str(tmp_path))
    client = _Client()
    session_._client = client  # type: ignore[assignment]

    async def wake() -> None:
        await session_._wake_now(session_._new_notice(), text)

    asyncio.run(wake())
    return session_.transcript, client


def test_a_folded_text_is_sent_whole_and_written_with_its_summary(tmp_path: Path) -> None:
    body = f"{waketext.WAKE_HEADING}\n- 1 message(s) on #brand\n| {EVIL}\n"
    transcript, client = written(FoldedText(body, "1 message on #brand"), tmp_path)

    assert client.queries == [body] and type(client.queries[0]) is str
    (notice,) = [s for s in transcript.segments() if s.kind is SegmentKind.NOTICE]
    assert transcript.read(notice.start, notice.end) == f"\n{body}\n"
    assert dict(notice.meta) == {FOLD: "1 message on #brand"}


def noticed(session_: AgentSession) -> list[str | None]:
    """The fold of each notice the session's transcript holds, in order; None where unfolded."""
    notices = [s for s in session_.transcript.segments() if s.kind is SegmentKind.NOTICE]
    return [dict(s.meta).get(FOLD) for s in notices]


@pytest.mark.parametrize(
    ("which", "summary"),
    [("ask", question_summary("brand")), ("charter", charter_summary("brand"))],
)
def test_the_ask_and_the_charter_tell_are_written_folded_when_sent_and_when_resent(
    monkeypatch: pytest.MonkeyPatch, which: str, summary: str
) -> None:
    """Each is offered by ``app`` through the pool, then kept by an error and resent after it."""

    async def scenario(session_: AgentSession, client: Any) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        offered = _the_shell_offers(session_, which)
        await _quiet()
        await client.feed.put(_working("again"))
        await client.feed.put(result(is_error=True, subtype="error_during_execution"))
        await _quiet()
        kept = _the_shell_offers(session_, which)
        await _quiet()
        assert [(type(t), t.summary) for t in offered + kept] == [(FoldedText, summary)] * 2  # type: ignore[attr-defined]
        await client.feed.put(_init())
        await client.feed.put(_working("back"))
        await client.feed.put(result())
        await _quiet()

    session_, client, _ = _run(monkeypatch, scenario)
    assert noticed(session_) == [summary, summary]
    assert {type(asked) for asked in client.asked} == {str}


def test_the_limit_retry_is_written_folded(monkeypatch: pytest.MonkeyPatch) -> None:
    async def at_once(delay: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr("pptmstr.driver._sleep", at_once)

    async def scenario(session_: AgentSession, client: Any) -> None:
        await client.feed.put(_working())
        await _a_429(client, 600.0)
        await _quiet()

    session_, client, _ = _run(monkeypatch, scenario)
    assert client.asked[-1] == LIMIT_RETRY_NOTICE and noticed(session_) == [RETRY_SUMMARY]


def test_a_text_built_from_a_folded_one_does_not_carry_its_summary() -> None:
    assert not isinstance(FoldedText("abc", "s") + "d", FoldedText)
    assert FoldedText("abc", "s") == "abc"


def test_the_operators_prompt_is_never_folded_whatever_it_says() -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, f"> {waketext.WAKE_HEADING} [+] pptmstr: x\n")
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    assert cache.folds == {} and all(not s.meta for s in transcript.segments())
