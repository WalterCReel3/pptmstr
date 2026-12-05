"""
A line of the log no tool entry holds is broken at the pane's width, and no line
of a tool scrolls the whole log sideways.

A tool call and its result are a block where the transcript holds the entry, and
the block scrolls inside itself. Every other literal run -- an error, a tool line
with no entry, a compaction, the text between a run's blocks -- was set unbroken,
so a long one made the whole log scroll sideways. It is now broken at the pane's
edge with every character kept, in the ink of its kind.

What still scrolls the log is a table of a markdown run: the library never breaks
one and cannot scroll it within its block, so the log keeps its scrollbar for it
(``test_a_wide_table_still_scrolls_the_log``).

The pure part reads ``typeset.Part``s; the draw is read from the vertices of a
real frame, as ``tests/test_transcript_pane_wrap.py``'s notice tests do.
"""

from __future__ import annotations

from typing import Any

import pytest

from pptmstr import drawable
from pptmstr.model import Snapshot
from pptmstr.theme import Color, P
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui import transcript_pane, typeset
from pptmstr.ui.transcript_pane import NodeTranscript, RenderMode, TranscriptState, TypesetFeed
from tests import test_typeset_views as rig
from tests.test_transcript_pane import ROOT, session, typeset_state

NARROW = 360.0
LONG = "Read -> " + "|".join(f"col{n:03}" for n in range(60))
INKS = {
    SegmentKind.TOOL_CALL: "accent",
    SegmentKind.TOOL_RESULT: "diff_context",
    SegmentKind.ERROR: "danger",
    SegmentKind.COMPACTION: "warn",
}
UNHELD = tuple(INKS)


def told(kind: SegmentKind, text: str = LONG, closed: bool = True) -> Transcript:
    """A session that wrote ``text`` as ``kind`` with no tool entry behind it."""
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Looking.\n")
    transcript.append(kind, f"{text}\n")
    if closed:
        transcript.append(SegmentKind.OUTPUT, "Done.")
    return transcript


def called(more: tuple[SegmentKind, str] | None = None) -> Transcript:
    """A session whose long Bash call and result are a tool entry's block."""
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Looking.\n")
    transcript.append_tool_call("tu-1", "Bash", {"command": "echo " + "x" * 400})
    transcript.append_tool_result("tu-1", "Bash", "y" * 400, is_error=False)
    if more is not None:
        transcript.append(*more)
    transcript.append(SegmentKind.OUTPUT, "Done.")
    return transcript


def fed(transcript: Transcript) -> TypesetFeed:
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    feed = TypesetFeed()
    feed.advance(cache)
    return feed


def glyphs(text: str) -> int:
    return len("".join(text.split()))


# -- the parts -----------------------------------------------------------------------


@pytest.mark.parametrize("kind", UNHELD)
def test_a_line_no_entry_holds_is_one_wrapped_part_in_its_kinds_ink(kind: SegmentKind) -> None:
    """
    Not literal (never broken): every character as written, in the monospace face
    and the ink the kind has always had, and the run's copy is its text unchanged.
    """
    feed = fed(told(kind))
    (run,) = [run for held in feed.generations for run in held.runs if run.kind is kind]
    assert run.parts == (typeset.Part(LONG, typeset.Kind.WRAPPED_EXACT, INKS[kind]),)
    assert run.text == LONG
    assert run.parts[0].role is typeset.Role.LITERAL


@pytest.mark.parametrize("kind", UNHELD)
def test_an_open_line_is_the_parts_it_is_when_it_closes(kind: SegmentKind) -> None:
    transcript = told(kind, closed=False)
    feed = fed(transcript)
    assert feed.open is not None and feed.open.kind is kind
    opened = feed.open.written
    assert opened is feed.open.written
    transcript.append(SegmentKind.OUTPUT, "Done.")
    (closed,) = [
        run for held in fed(transcript).generations for run in held.runs if run.kind is kind
    ]
    assert closed.parts == opened


def test_a_tool_runs_own_blocks_are_not_wrapped_parts() -> None:
    """A run an entry holds stays the one hosted part its blocks are drawn from."""
    feed = fed(called())
    hosted = [
        run for held in feed.generations for run in held.runs if run.kind is SegmentKind.TOOL_CALL
    ]
    assert [type(run.parts[0]) for run in hosted] == [typeset.views.Hosted]


# -- the draw ------------------------------------------------------------------------


def scrolls(
    im: Any,
    monkeypatch: pytest.MonkeyPatch,
    snap: Snapshot,
    state: TranscriptState,
    ink: Color | None = None,
) -> tuple[float, list[float], int]:
    """
    The log drawn in a dock ``NARROW`` pixels wide, for the frame after the first:
    how far the log's own child scrolls sideways, how far each child inside it did
    (a tool block's), and how many quads were drawn in ``ink`` (a glyph is one).
    """
    seen: list[tuple[float, int]] = []
    real = im.end_child

    def end_child() -> None:
        buffer = im.get_window_draw_list().vtx_buffer
        drawn = 0
        for at in range(0, buffer.size() - 3, 4):
            if ink is not None and all(buffer[at + n].col == ink.u32 for n in range(4)):
                drawn += 1
        seen.append((im.get_scroll_max_x(), drawn))
        real()

    def dock() -> None:
        im.begin_child("##narrow-dock", im.ImVec2(NARROW, 500.0))
        transcript_pane.draw(snap, state, ROOT)
        im.end_child()

    monkeypatch.setattr(im, "end_child", end_child)
    for _ in range(2):
        seen.clear()
        rig.frame(im, dock)
    monkeypatch.setattr(im, "end_child", real)
    # Closed last but one: the dock closes the log's parent, last of all.
    *blocks, (log, drawn), _dock = seen
    return log, [block for block, _ in blocks], drawn


@pytest.mark.parametrize("closed", [True, False], ids=["closed", "open"])
@pytest.mark.parametrize("kind", UNHELD)
def test_a_long_line_no_entry_holds_does_not_scroll_the_log_and_every_glyph_is_drawn(
    seam: Any, monkeypatch: pytest.MonkeyPatch, kind: SegmentKind, closed: bool
) -> None:
    log, blocks, drawn = scrolls(
        seam,
        monkeypatch,
        session(told(kind, closed=closed)),
        typeset_state(),
        getattr(P, INKS[kind]),
    )
    assert log == 0.0 and blocks == []
    assert drawn == glyphs(drawable.text(LONG))


def test_a_tool_block_scrolls_inside_itself_and_not_the_log(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The line stays readable in full: the block holds all of it, a bar away."""
    log, blocks, _ = scrolls(seam, monkeypatch, session(called()), typeset_state())
    assert log == 0.0
    assert blocks and max(blocks) > 0.0


def test_the_text_between_a_runs_blocks_is_broken_at_the_edge_too(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A line in a tool run that no entry's call or result covers belongs to no block
    to scroll in.
    """
    log, blocks, drawn = scrolls(
        seam,
        monkeypatch,
        session(called((SegmentKind.TOOL_CALL, f"{LONG}\n"))),
        typeset_state(),
        P.accent,
    )
    assert log == 0.0
    assert blocks and max(blocks) > 0.0
    assert drawn >= glyphs(drawable.text(LONG))


@pytest.mark.parametrize("mode", [RenderMode.TYPESET, RenderMode.WRAP])
def test_every_mode_breaks_a_line_no_entry_holds(
    seam: Any, monkeypatch: pytest.MonkeyPatch, mode: RenderMode
) -> None:
    state = TranscriptState(mode=mode)
    log, _, _ = scrolls(seam, monkeypatch, session(told(SegmentKind.TOOL_RESULT)), state)
    assert log == 0.0
    assert state.shown_mode() is mode


def test_without_the_library_a_line_no_entry_holds_is_broken_too(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
    state = TranscriptState(mode=RenderMode.WRAP)
    log, _, _ = scrolls(imgui, monkeypatch, session(told(SegmentKind.ERROR)), state)
    assert log == 0.0


def test_a_wide_table_still_scrolls_the_log(seam: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The one thing the log's scrollbar is for: the library never breaks a table and
    cannot scroll it within its own block, so it reaches past the pane (measured:
    a fence of 300 columns does not). If this fails because it no longer does, the
    log's horizontal scrollbar can go.
    """
    transcript = Transcript()
    transcript.append(
        SegmentKind.OUTPUT, f"Here:\n\n| a | b |\n|---|---|\n| {'y' * 200} | 1 |\n\nDone."
    )
    log, _, _ = scrolls(seam, monkeypatch, session(transcript), typeset_state())
    assert log > 0.0
