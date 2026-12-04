"""
A notice of pptmstr's wraps at the pane's width, and never scrolls the log sideways.

A NOTICE run is ``AgentSession.wake``'s message to a session. It was set as a
literal, which is never broken, so one long paragraph of it made the whole log
scroll sideways. It is now broken at the pane's edge in every mode, in its own
ink, and with no ``>``: a notice must not read as the operator's message, and no
character of it is lost. A tool's lines stay literal -- their columns are content.

The pure part reads ``typeset.Part``s; the draw is read from the vertices of a
real frame, as ``tests/test_transcript_pane.py``'s prompt tests do.
"""

from __future__ import annotations

from typing import Any

import pytest

from pptmstr import drawable
from pptmstr.model import Snapshot
from pptmstr.theme import P
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui import transcript_pane, typeset
from pptmstr.ui.transcript_pane import NodeTranscript, RenderMode, TranscriptState, TypesetFeed
from tests import test_typeset_views as rig
from tests.test_transcript_pane import ROOT, session, typeset_state

NOTICE = (
    "pptmstr: your request cmd-3 was approved and ran. Read `read_commands(cmd-3)` for its "
    "result before you go on; the *stdout* is under C:\\_work\\*.log, and the decisions "
    "dq-1, dq-2 and dq-3 are answered too, so read every answer before you change anything."
)
NARROW = 360.0


def noticed(*after: tuple[SegmentKind, str]) -> Transcript:
    """A session that was told ``NOTICE``, as ``AgentSession.wake`` writes it."""
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Waiting on the request.\n")
    transcript.append(SegmentKind.NOTICE, f"\n{NOTICE}\n")
    for kind, text in after:
        transcript.append(kind, text)
    return transcript


def fed(transcript: Transcript) -> TypesetFeed:
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    feed = TypesetFeed()
    feed.advance(cache)
    return feed


# -- the parts -----------------------------------------------------------------------


def test_a_notice_is_one_wrapped_part_in_its_own_ink_exactly_as_written() -> None:
    """
    Not literal (never broken), not a prompt's prose face or dim ink, and no mark:
    the text is every character the notice was written with, less the newlines
    around it, and markup in it is read as none.
    """
    feed = fed(noticed((SegmentKind.OUTPUT, "On it.")))
    notice = [part for held in feed.generations for part in held.parts(True)][1]
    assert notice == typeset.Part(NOTICE, typeset.Kind.WRAPPED_EXACT, "focus")
    assert notice.role is typeset.Role.LITERAL
    assert notice.colour != "text_dim" and not notice.text.startswith(">")


def test_a_notice_is_not_dressed_as_the_operators_prompt() -> None:
    """
    The two are set apart by face, ink and mark, so neither can be taken for the other.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, f"\n> {NOTICE}\n")
    transcript.append(SegmentKind.NOTICE, f"\n{NOTICE}\n")
    transcript.append(SegmentKind.OUTPUT, "x")
    prompt, notice = [part for held in fed(transcript).generations for part in held.parts(True)]
    assert prompt.text.startswith("> ") and not notice.text.startswith(">")
    assert (prompt.role, prompt.colour) != (notice.role, notice.colour)


def test_a_notice_with_nothing_in_it_is_no_part() -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.NOTICE, "\n  \n")
    transcript.append(SegmentKind.OUTPUT, "x")
    (run,) = fed(transcript).runs
    assert run.kind is SegmentKind.NOTICE and run.parts == () and run.text == "  "


def test_an_open_notice_is_the_parts_it_is_when_it_closes() -> None:
    """
    Open or closed, a notice is the same part (the log must not shift as it closes),
    and an open one is the same tuple until more arrives.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.NOTICE, f"\n{NOTICE}\n")
    feed = fed(transcript)
    assert feed.open is not None and feed.open.kind is SegmentKind.NOTICE
    opened = feed.open.notice
    assert opened is feed.open.notice
    transcript.append(SegmentKind.OUTPUT, "x")
    closed = fed(transcript)
    assert closed.runs[0].parts == opened


# -- the draw ------------------------------------------------------------------------


def glyphs(text: str) -> int:
    return len("".join(text.split()))


def drawn_narrow(
    im: Any, monkeypatch: pytest.MonkeyPatch, snap: Snapshot, state: TranscriptState, ink: Any
) -> dict[str, Any]:
    """
    The log drawn in a dock ``NARROW`` pixels wide, for the frame after the first:
    how far the log's own child scrolls sideways, its right edge, and the quads
    drawn in ``ink``, each as its left, right and top.
    """
    seen: list[dict[str, Any]] = []
    real = im.end_child

    def end_child() -> None:
        buffer = im.get_window_draw_list().vtx_buffer
        quads = []
        for at in range(0, buffer.size() - 3, 4):
            corners = [buffer[at + n] for n in range(4)]
            if all(corner.col == ink.u32 for corner in corners):
                xs = [corner.pos.x for corner in corners]
                quads.append((min(xs), max(xs), min(corner.pos.y for corner in corners)))
        seen.append(
            {
                "scroll_x": im.get_scroll_max_x(),
                "right": im.get_window_pos().x + im.get_window_size().x,
                "quads": quads,
            }
        )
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
    return seen[0]


def assert_wrapped(drawn: dict[str, Any]) -> None:
    """
    Every glyph of the notice is drawn in its ink, none past the pane's edge, on
    several lines, and the log has nothing to scroll to sideways.
    """
    quads = drawn["quads"]
    assert drawn["scroll_x"] == 0.0
    assert len(quads) == glyphs(drawable.text(NOTICE))
    assert max(right for _, right, _ in quads) <= drawn["right"]
    assert len({round(top) for _, _, top in quads}) >= 4


@pytest.mark.parametrize("mode", [RenderMode.TYPESET, RenderMode.WRAP])
def test_a_long_notice_is_broken_at_the_panes_width_and_every_glyph_drawn(
    seam: Any, monkeypatch: pytest.MonkeyPatch, mode: RenderMode
) -> None:
    state = TranscriptState(mode=mode)
    drawn = drawn_narrow(seam, monkeypatch, session(noticed()), state, P.focus)
    assert_wrapped(drawn)
    assert state.shown_mode() is mode


def test_a_long_notice_in_the_open_run_is_broken_at_the_panes_width_too(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The notice is the last run: the one a stream draws while more may arrive."""
    transcript = Transcript()
    transcript.append(SegmentKind.NOTICE, f"\n{NOTICE}\n")
    drawn = drawn_narrow(seam, monkeypatch, session(transcript), typeset_state(), P.focus)
    assert_wrapped(drawn)


def test_without_the_library_a_long_notice_is_broken_at_the_panes_width_too(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
    state = TranscriptState(mode=RenderMode.WRAP)
    assert_wrapped(drawn_narrow(imgui, monkeypatch, session(noticed()), state, P.focus))


def test_a_tool_result_beside_a_notice_is_still_the_one_thing_that_scrolls_sideways(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Only code and a tool's columns keep their width: with the notice alone the log
    does not scroll, and with a long tool line after it, it does.
    """
    result = "Read -> " + "|".join(f"col{n:03}" for n in range(60))
    alone = drawn_narrow(seam, monkeypatch, session(noticed()), typeset_state(), P.focus)
    beside = drawn_narrow(
        seam,
        monkeypatch,
        session(noticed((SegmentKind.TOOL_RESULT, f"{result}\n"))),
        typeset_state(),
        P.focus,
    )
    assert alone["scroll_x"] == 0.0
    assert beside["scroll_x"] > 0.0
    assert len(beside["quads"]) == len(alone["quads"])
