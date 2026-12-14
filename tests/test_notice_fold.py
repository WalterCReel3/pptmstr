"""
A notice pptmstr sends a session shows as one line in the transcript, folded, and
opens on a press; the session is sent the whole of it, as before.

Only ``AgentSession.notify`` writes a folded notice: its text is pptmstr's alone.
A wake carries what agents and the operator wrote, and the operator's prompt is
its own kind, so neither is folded however it begins.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from pptmstr.bridge import Bridge
from pptmstr.driver import (
    AgentSession,
    LastRan,
    _one_notice,
    mode_change_notice,
    notice_summary,
    tools_change_notice,
)
from pptmstr.gate.policy import Policy
from pptmstr.theme import P
from pptmstr.transcript import FOLD, SegmentKind, Transcript
from pptmstr.ui.transcript_pane import NodeTranscript, RenderMode, TranscriptState
from pptmstr.waketext import PPTMSTR_SAYS
from tests import test_typeset_views as rig
from tests.test_driver_resume import RESUMED, _drive_recording
from tests.test_restart_opening import _drive, _restarted
from tests.test_tool_fingerprint import ALL, _current
from tests.test_transcript_pane import ROOT, draw, session
from tests.test_transcript_tool_wrap import glyphs, scrolls

CHANGED = {**_current(), "request_session": "0" * 64, "gone_tool": "1" * 64}
NOTICE = tools_change_notice(CHANGED, ALL, _current()) or ""
SUMMARY = "tools changed: request_session, gone_tool"
# Short enough to be drawn whole in the dock the draw tests use.
SHORT = (
    f"{PPTMSTR_SAYS}\n- `mcp__pptmstr__a` changed. Its description now reads:\n  Reads.\n"
    "- `mcp__pptmstr__b` is new."
)
LINE = f"[+] pptmstr: {notice_summary(SHORT)}"


def folded(*more: tuple[SegmentKind, str], text: str = NOTICE) -> Transcript:
    """A session that was sent ``text``, written as ``notify`` writes it."""
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Looking.\n")
    transcript.append(SegmentKind.NOTICE, f"\n{text}\n", ((FOLD, notice_summary(text)),))
    for kind, text in more:
        transcript.append(kind, text)
    transcript.append(SegmentKind.OUTPUT, "Done.")
    return transcript


class _Client:
    async def query(self, prompt: object, session_id: str = "default") -> None:
        pass


def started(transcript: Transcript) -> int:
    return next(s.start for s in transcript.segments() if s.kind is SegmentKind.NOTICE)


# -- what is sent, and what is kept ---------------------------------------------------


def test_the_session_is_sent_the_whole_notice_and_the_transcript_folds_a_copy_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_ = AgentSession(Bridge(), task="carry on", resume=RESUMED, tools_recorded=CHANGED)
    client = _drive_recording(session_, monkeypatch)

    sent, _ = client.queries
    assert sent == NOTICE and len(NOTICE) > 1000
    (notice,) = [s for s in session_.transcript.segments() if s.kind is SegmentKind.NOTICE]
    assert session_.transcript.read(notice.start, notice.end) == f"\n{NOTICE}\n"
    assert dict(notice.meta) == {FOLD: SUMMARY}


def test_a_summary_names_the_tools_and_otherwise_cuts_the_first_line() -> None:
    assert notice_summary(NOTICE) == SUMMARY
    moved = mode_change_notice(LastRan(Policy.STRICT, False), Policy.PERMISSIVE, False, live=True)
    assert moved is not None
    assert notice_summary(moved).startswith("The operator moved this session's gate")
    long = notice_summary(f"{PPTMSTR_SAYS}\n- {'word ' * 40}\n- more")
    assert len(long) == 100 and long.endswith("\u2026")


def test_a_resume_that_moved_the_gate_says_so_in_the_one_line_with_the_tools() -> None:
    moved = mode_change_notice(LastRan(Policy.STRICT, False), Policy.PERMISSIVE, False)
    both = _one_notice(moved, NOTICE)
    assert both is not None and both.count(PPTMSTR_SAYS) == 1
    assert notice_summary(both) == f"permissions changed; {SUMMARY}"


def test_a_restart_is_sent_its_notice_whole_and_folds_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_ = _restarted(
        Policy.AUTONOMOUS, Policy.STRICT, cwd=str(tmp_path), tools_recorded=CHANGED
    )
    (sent,) = _drive(session_, monkeypatch).queries
    assert isinstance(sent, str) and "- `mcp__pptmstr__request_session` changed." in sent
    (notice,) = [s for s in session_.transcript.segments() if s.kind is SegmentKind.NOTICE]
    assert session_.transcript.read(notice.start, notice.end) == f"\n{sent}\n"
    assert dict(notice.meta) == {FOLD: f"permissions changed; {SUMMARY}"}


def test_a_wake_is_written_without_the_fold(tmp_path: Path) -> None:
    """A wake's text carries what agents and the operator wrote: never folded."""
    session_ = AgentSession(Bridge(), task="t", cwd=str(tmp_path))
    session_._client = _Client()  # type: ignore[assignment]

    async def wake() -> None:
        await session_._wake_now(session_._new_notice(), f"{PPTMSTR_SAYS} Waiting for you: x")

    asyncio.run(wake())
    (notice,) = [s for s in session_.transcript.segments() if s.kind is SegmentKind.NOTICE]
    assert notice.meta == ()


def test_a_notice_is_its_own_segment_and_a_wake_after_it_is_not_in_it() -> None:
    transcript = folded((SegmentKind.NOTICE, "\nWaiting for you: x\n"))
    notices = [s for s in transcript.segments() if s.kind is SegmentKind.NOTICE]
    assert len(notices) == 2 and [bool(s.meta) for s in notices] == [True, False]


# -- the pane -------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [RenderMode.TYPESET, RenderMode.WRAP])
def test_a_folded_notice_draws_one_line_and_opens_to_its_whole_text(
    seam: Any, monkeypatch: pytest.MonkeyPatch, mode: RenderMode
) -> None:
    transcript = folded(text=SHORT)
    snap = session(transcript)
    ink = P.focus
    _, _, shut = scrolls(seam, monkeypatch, snap, TranscriptState(mode=mode), ink)
    assert shut == glyphs(LINE)

    state = TranscriptState(mode=mode)
    state.expanded.add((ROOT, started(transcript)))
    _, _, open_ = scrolls(seam, monkeypatch, snap, state, ink)
    assert open_ == glyphs(LINE) + glyphs(SHORT)


def test_an_open_notice_at_the_size_of_several_real_tools_is_drawn_whole(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Every character of about 8 KB is handed to the text call, in the order it was
    written, and the call cuts none of a line twice as wide as the widest of them.
    """
    moved = {name: "0" * 64 for name in list(_current())[:5]}
    notice = tools_change_notice({**_current(), **moved}, ALL, _current()) or ""
    assert len(notice) > 8000
    transcript = folded(text=notice)
    state = TranscriptState(mode=RenderMode.WRAP)
    state.expanded.add((ROOT, started(transcript)))
    drawn: list[str] = []
    real = seam.text_colored

    def record(ink: Any, text: str) -> None:
        drawn.append(text)
        real(ink, text)

    monkeypatch.setattr(seam, "text_colored", record)
    draw(seam, session(transcript), state)
    (summary,) = [text for text in drawn if text.startswith("[-] pptmstr: ")]
    assert "\n".join(drawn[drawn.index(summary) + 1 :]) == notice

    wide = 2 * max(len(line) for line in notice.splitlines())
    heights: list[float] = []

    def measure() -> None:
        seam.push_text_wrap_pos(0.0)
        for text in ("x" * wide, "x" * (wide // 2), "x" * (wide - wide // 2)):
            real(P.focus.vec4, text)
            heights.append(seam.get_item_rect_size().y)
        seam.pop_text_wrap_pos()

    rig.frame(seam, measure)
    assert heights[1] > 0 and heights[0] > 1.9 * heights[1]


def test_a_notice_that_was_not_folded_is_drawn_whole_whatever_it_opens_with(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator's prompt and a wake carry others' text: nothing of it is folded."""
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, f"> {SHORT}\n")
    transcript.append(SegmentKind.NOTICE, f"\n{SHORT}\n")
    snap = session(transcript)
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    assert cache.folds == {} and cache.hosted == set()

    _, _, drawn = scrolls(seam, monkeypatch, snap, TranscriptState(mode=RenderMode.WRAP), P.focus)
    assert drawn == glyphs(SHORT)


def test_the_folded_line_and_the_operators_prompt_never_begin_with_the_same_mark() -> None:
    prompt = "\n> pptmstr: " + notice_summary(SHORT)
    assert prompt.strip().startswith(">") and not LINE.startswith(">")
    assert LINE.split()[0] in {"[+]", "[-]"}


def test_a_press_on_the_line_opens_it_and_a_second_closes_it(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = folded()
    state = TranscriptState(mode=RenderMode.TYPESET)
    snap = session(transcript)
    pressed = [False]
    monkeypatch.setattr(seam, "is_item_clicked", lambda *_: pressed[0])
    at = (ROOT, started(transcript))
    for press, opened in ((False, False), (True, True), (False, True), (True, False)):
        pressed[0] = press
        draw(seam, snap, state)
        assert (at in state.expanded) is opened


def test_find_opens_a_folded_notice_it_hits_inside(seam: Any) -> None:
    transcript = folded()
    state = TranscriptState(mode=RenderMode.TYPESET)
    snap = session(transcript)
    draw(seam, snap, state)
    state.find.show()
    state.find.needle, state.find.focus = "ToolSearch", False
    for _ in range(3):
        draw(seam, snap, state)
    assert state.find.count == 1
    assert (ROOT, started(transcript)) in state.expanded


def test_find_scrolls_to_the_line_a_match_is_on_in_an_open_notice(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = folded(text=f"{NOTICE}\n- a line far below: zebra")
    state = TranscriptState(mode=RenderMode.TYPESET)
    snap = session(transcript)
    armed, reached = [False], []
    scroll, ink = seam.set_scroll_here_y, seam.text_colored

    def set_scroll(fraction: float) -> None:
        armed[0] = armed[0] or fraction == 1.0 / 3.0
        scroll(fraction)

    def text_colored(colour: Any, text: str) -> None:
        if armed[0]:
            reached.append(text)
            armed[0] = False
        ink(colour, text)

    monkeypatch.setattr(seam, "set_scroll_here_y", set_scroll)
    monkeypatch.setattr(seam, "text_colored", text_colored)
    draw(seam, snap, state)
    state.find.show()
    state.find.needle, state.find.focus = "zebra", False
    for _ in range(3):
        draw(seam, snap, state)
    assert reached == ["- a line far below: zebra"]
