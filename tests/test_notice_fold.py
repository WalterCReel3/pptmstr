"""
A notice pptmstr sends a session shows as one line in the transcript, folded, and
opens on a press; the session is sent the whole of it, as before.

A message is folded because the place that wrote it handed it over as a
``wakefold.FoldedText``, never because of how its text begins: the operator's prompt
is its own kind, and a plain text is written unfolded however it begins.
(``tests/test_wake_fold.py`` has the summaries of pushes and wakes.)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from imscribe import TypesetView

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
from pptmstr.ui import transcript_pane, typeset
from pptmstr.ui.transcript_pane import (
    NodeTranscript,
    RenderMode,
    TranscriptState,
    TypesetFeed,
    _guess,
)
from pptmstr.ui.typeset import Role, RoleStyle, Slot
from pptmstr.waketext import PPTMSTR_SAYS
from tests import test_typeset_views as rig
from tests.test_driver_resume import RESUMED, _drive_recording
from tests.test_restart_opening import _drive, _restarted
from tests.test_tool_fingerprint import ALL, _current
from tests.test_transcript_pane import (
    ROOT,
    Pane,
    alternating,
    draw,
    session,
    typeset_state,
)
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


def test_a_plain_text_is_written_without_the_fold(tmp_path: Path) -> None:
    """Only a ``FoldedText`` text is folded: a plain one is not, whatever it opens with."""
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
    """The operator's prompt and a text written with no fold are drawn whole."""
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, f"> {SHORT}\n")
    transcript.append(SegmentKind.NOTICE, f"\n{SHORT}\n")
    snap = session(transcript)
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    assert cache.folds == {} and cache.hosted == set()

    _, _, drawn = scrolls(seam, monkeypatch, snap, TranscriptState(mode=RenderMode.WRAP), P.focus)
    assert drawn == glyphs(SHORT)


def test_the_folds_of_a_run_are_found_by_where_they_start() -> None:
    transcript = Transcript()
    for n in range(3):
        transcript.append(SegmentKind.NOTICE, f"\nnotice {n}\n", ((FOLD, f"s{n}"),))
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    starts = [s.start for s in transcript.segments()]
    assert cache.fold_starts == starts
    assert cache.folds_between(starts[1], starts[2]) == [starts[1]]
    assert cache.folds_between(0, transcript.published_length) == starts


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
    """
    An opened notice is the library's rows, so the view's own ``scroll_to`` brings
    the matching row into view: the log moves, and not to its foot.
    """
    scrolled: list[tuple[int, int | None]] = []
    view_type = TypesetView
    real = view_type.scroll_to

    def scroll_to(self: Any, block: int, offset: int | None = None, **given: Any) -> None:
        scrolled.append((block, offset))
        real(self, block, offset, **given)

    monkeypatch.setattr(view_type, "scroll_to", scroll_to)
    lines = [f"- line {n}" for n in range(300)]
    lines[100] += " zebra"
    view = Pane(seam, monkeypatch, session(folded(text="\n".join(lines))), typeset_state())
    try:
        view.frames(4)
        view.press(view.im.Key.mod_ctrl, view.im.Key.f)
        view.type("zebra")
        view.frames(3)
        assert view.state.find.count == 1 and view.state.expanded
        assert scrolled == [(100, 0)]
        assert 0.0 < view.scroll[0] < view.scroll[1] - 1.0
    finally:
        view.leave()


def test_an_opened_notice_is_set_by_the_library_so_that_it_selects(seam: Any) -> None:
    """In TYPESET an opened notice's text is rows of the library's, one for each line."""
    transcript = folded(text=SHORT)
    state = TranscriptState(mode=RenderMode.TYPESET)
    snap = session(transcript)
    draw(seam, snap, state)
    assert not state.block_views.keys(), "shut, it is one ImGui line"

    state.expanded.add((ROOT, started(transcript)))
    draw(seam, snap, state)
    (key,) = state.block_views.keys()
    assert state.block_views.texts(key) == tuple(SHORT.split("\n"))
    assert state.block_views.view(key) is not None


@pytest.mark.parametrize("step", [-2, 2, 4])
def test_an_opened_notice_is_selectable_at_every_size_of_tool_output(seam: Any, step: int) -> None:
    """A tool block's rows are the library's at the default size only; a notice's at any."""
    typeset.configure(typeset=True, roles={Role.LITERAL: RoleStyle(Slot.MONOSPACE, step)})
    assert typeset.px(Role.LITERAL) != typeset.body_px()
    transcript = folded(text=SHORT)
    state = TranscriptState(mode=RenderMode.TYPESET)
    state.expanded.add((ROOT, started(transcript)))
    for _ in range(3):  # the library sets a size it has not drawn at from the next frame
        draw(seam, session(transcript), state)
    (key,) = state.block_views.keys()
    assert state.block_views.texts(key) == tuple(SHORT.split("\n"))


def test_a_shut_notice_holds_no_view_and_a_find_is_kept_for_it(seam: Any) -> None:
    """The rows go when the notice is shut; its matches are found once for a needle."""
    transcript = folded(text=SHORT)
    state, snap, at = (
        TranscriptState(mode=RenderMode.TYPESET),
        session(transcript),
        started(transcript),
    )
    state.expanded.add((ROOT, at))
    draw(seam, snap, state)
    assert len(state.block_views) == 1
    state.expanded.clear()
    draw(seam, snap, state)
    assert len(state.block_views) == 0

    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    blocks = transcript_pane._Blocks(
        state, ROOT, transcript, cache, transcript.published_length, False, 16.0
    )
    (run,) = cache.hosted
    first = blocks.hits(run, "changed")
    ((needle, _, kept),) = state.block_hits.values()
    assert needle == "changed" and len(first) == len(kept) == 1
    assert (
        blocks.hits(run, "changed") == first
        and state.block_hits[next(iter(state.block_hits))][2] is kept
    )


def test_a_notice_larger_than_the_window_leaves_the_feed_a_generation_that_is_drawn(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A feed that starts inside a notice holds only the lines of it from there, so
    the guess takes away only those, and never goes below nothing.
    """
    text = "\n".join(f"- a line of the notice, number {n}" for n in range(450))
    transcript = folded(text=text)
    state = TranscriptState(mode=RenderMode.TYPESET)
    drawn: list[str] = []
    real = seam.text_colored

    def text_colored(ink: object, line: str) -> object:
        drawn.append(line)
        return real(ink, line)

    monkeypatch.setattr(seam, "text_colored", text_colored)
    draw(seam, session(transcript), state)
    feed = state.feeds[ROOT]
    assert 0 < feed.skipped < 450
    (held,) = feed.generations
    anchor = started(transcript)
    assert _guess(500.0, lambda at: False)(held) > 0.0
    assert _guess(500.0, lambda at: at == anchor)(held) > 0.0
    assert held.inked >= 1 and held.chars > 0
    assert any(line.startswith("[+] pptmstr: ") for line in drawn)


def test_the_guess_is_told_which_notices_are_open(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[Any] = []
    real = transcript_pane._guess

    def guess(wide: float, opened: Any) -> Any:
        told.append(opened)
        return real(wide, opened)

    monkeypatch.setattr(transcript_pane, "_guess", guess)
    transcript = folded(text=SHORT)
    state, snap, at = (
        TranscriptState(mode=RenderMode.TYPESET),
        session(transcript),
        started(transcript),
    )
    draw(seam, snap, state)
    assert not told[-1](at)
    state.expanded.add((ROOT, at))
    draw(seam, snap, state)
    assert told[-1](at) and not told[-1](at + 1)


def test_ctrl_c_copies_the_selection_of_an_opened_notice_scrolled_out_of_the_window(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    transcript = folded(*alternating(61), text=SHORT)
    copied: list[str] = []
    state, snap, io = typeset_state(), session(transcript), seam.get_io()
    state.expanded.add((ROOT, started(transcript)))
    monkeypatch.setattr(seam, "set_clipboard_text", copied.append)
    scroll = [0.0]
    monkeypatch.setattr(transcript_pane, "_handle_scroll", lambda _: seam.set_scroll_y(scroll[0]))
    for _ in range(3):
        draw(seam, snap, state)
    key: Any
    (key,) = state.block_views.keys()
    view = state.block_views.view(key)
    view.select_all()
    scroll[0] = 1e9
    try:
        for _ in range(3):
            draw(seam, snap, state)
        assert state.block_frames.get(key[0]) != seam.get_frame_count()
        io.add_key_event(seam.Key.mod_ctrl, True)
        io.add_key_event(seam.Key.c, True)
        draw(seam, snap, state)
        assert copied == [view.selected_text()] != [""]
    finally:
        io.add_key_event(seam.Key.c, False)
        io.add_key_event(seam.Key.mod_ctrl, False)
        view.clear_selection()
        rig.frame(seam, lambda: None)


def test_a_folded_notice_is_guessed_at_one_line_until_it_is_opened(seam: Any) -> None:
    """A generation not drawn yet counts a shut notice as its summary, an open one as its text."""
    text = "\n".join(f"- a line of the notice, number {n}" for n in range(300))
    unfolded = Transcript()
    unfolded.append(SegmentKind.OUTPUT, "Looking.\n")
    unfolded.append(SegmentKind.NOTICE, f"\n{text}\n")
    unfolded.append(SegmentKind.OUTPUT, "Done.")

    def generation(transcript: Transcript) -> Any:
        cache = NodeTranscript()
        cache.sync(transcript, transcript.published_length)
        feed = TypesetFeed()
        feed.advance(cache)
        (only,) = feed.generations
        return only

    anchor = started(folded(text=text))
    held = generation(folded(text=text))
    shut = _guess(500.0, lambda at: False)(held)
    opened = _guess(500.0, lambda at: at == anchor)(held)
    whole = _guess(500.0, lambda at: False)(generation(unfolded))
    assert shut < 0.05 * opened and opened == pytest.approx(whole, rel=0.02)


def test_a_find_keeps_a_notice_and_a_tool_card_apart_in_the_one_cache(seam: Any) -> None:
    """
    Folded notices and tool cards keep their matches side by side in
    ``block_hits``: a card's with whether it was open, a notice's as found shut.
    Opening the card finds it again; the notice's matches are kept as they were.
    """
    card_text = repr([{"type": "text", "text": "the needle is in the card"}])
    transcript = folded(text=f"{PPTMSTR_SAYS}\nthe needle is in the notice")
    transcript.append_tool_call("t0", "mcp__srv__t", {})
    transcript.append_tool_result("t0", "mcp__srv__t", card_text, is_error=False)
    call = next(s.start for s in transcript.segments() if s.kind is SegmentKind.TOOL_CALL)
    state = TranscriptState(mode=RenderMode.TYPESET)

    def find() -> int:
        cache = NodeTranscript()
        cache.sync(transcript, transcript.published_length)
        blocks = transcript_pane._Blocks(
            state, ROOT, transcript, cache, transcript.published_length, False, 16.0
        )
        return sum(len(blocks.hits(run, "needle")) for run in cache.hosted)

    assert find() == 2, "one in the notice and one in the card"
    keys: list[Any] = list(state.block_hits)
    notice = next(key for key in keys if key[-1] == "fold")
    card = next(key for key in keys if key[-1] != "fold")
    assert state.block_hits[notice][:2] == ("needle", False)
    assert state.block_hits[card][:2] == ("needle", False)
    shut_notice = state.block_hits[notice][2]
    assert [hit.row for hit in shut_notice] == [1]

    state.expanded.add((ROOT, call))
    assert find() == 2, "the open card's viewer holds the needle once"
    assert state.block_hits[card][:2] == ("needle", True), "found again, open"
    assert state.block_hits[notice][2] is shut_notice, "the notice's matches are kept"
