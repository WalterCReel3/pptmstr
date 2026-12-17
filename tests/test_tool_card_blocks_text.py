"""
A tool block shows a result that is a list of content blocks as its text, not as
the ``repr`` that holds it: in the viewer, and on the collapsed card of every tool
but a Read, whose card draws the ``repr`` as it always has: whole where it fits one
line, and cut at ``LINE_CUT`` where it does not. Find searches the text in the
viewer's rows, so a match in a Read's blocks opens the viewer. The
card's one ``raw`` link is where the text leaves something of the ``repr`` out. A
list of content blocks that holds no text is drawn as its ``repr`` on the card,
and its lines are found there.

A tool's text is never what raises a card: a url, a ``Links:`` line, a count. Nor is
a tool's input: a domain list that is not a list, a line number of any size, a list
nested as deep as JSON reads one.

Every entry is written as the driver writes one, through
``Transcript.append_tool_call`` and ``append_tool_result``.
"""

from __future__ import annotations

import ast
import json
import pprint
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import pytest

from pptmstr import drawable
from pptmstr.transcript import SegmentKind, ToolEntry, ToolResult, Transcript
from pptmstr.ui import tool_block, typeset, widgets
from pptmstr.ui.tool_block import SHOW_ALL
from pptmstr.ui.transcript_pane import TranscriptState
from tests import test_tool_block as tb

REPLY = [f'- task {n}: it\'s "done" and done' for n in range(61)]
IMAGE = {
    "type": "image",
    "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo=" * 40},
}


@pytest.fixture(autouse=True)
def seam_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)


def text_block(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "text", "text": text, **extra}


def rows_of(hits: list[tool_block.Hit]) -> list[int]:
    """
    The viewer rows of ``hits``, every one of which is in a row.
    """
    rows = [h.row for h in hits if h.row is not None]
    assert len(rows) == len(hits)
    return rows


def held(name: str, output: object, args: dict[str, Any] | None = None) -> ToolEntry:
    return tb.entry(name, {} if args is None else args, output)


def result_rows(rows: tuple[tool_block.Row, ...]) -> list[str]:
    """
    The rows under the ``output · N B`` label that are not summary rows of a block.
    """
    said = tb.texts(rows)
    after = said[next(n for n, row in enumerate(said) if row.startswith("output · ")) + 1 :]
    if after and re.fullmatch(r"  \d+ content blocks?:", after[0]):
        after = after[1 + int(after[0].split()[0]) :]
    return after


# -- the text, with real newlines ----------------------------------------------------


@pytest.mark.parametrize(
    "name, args",
    [
        ("mcp__pptmstr__send_to_peer", {"to": "lead", "body": "hello"}),
        ("mcp__pptmstr__read_board", {}),
        ("Agent", {"description": "d", "prompt": "p"}),
        ("Task", {"description": "d", "prompt": "p"}),
    ],
)
def test_a_result_of_one_text_block_is_one_row_a_line_and_no_repr(
    name: str, args: dict[str, Any]
) -> None:
    call = held(name, [text_block("\n".join(REPLY))], args)
    rows = tb.texts(tool_block.viewer_rows(call))
    assert result_rows(tool_block.viewer_rows(call)) == REPLY
    assert not [row for row in rows if "[{'type'" in row or "\\n" in row]
    assert not tool_block.layout(call, live=False).raw, "a plain text block has no raw"
    assert tool_block.viewer_rows(call, raw=True) == tool_block.viewer_rows(call)


def test_the_label_still_says_the_size_of_the_output_as_held() -> None:
    call = held("mcp__srv__t", [text_block("a\nb")])
    assert call.result is not None
    size = len(call.result.output.encode())
    assert tb.texts(tool_block.viewer_rows(call))[0] == f"output · {size:,} B"


def test_a_tool_whose_output_is_the_cli_text_is_shown_as_it_printed_it() -> None:
    printed = repr([text_block("a\nb")])
    call = tb.entry("Bash", {"command": "python -c ..."}, printed)
    rows = tb.texts(tool_block.viewer_rows(call))
    assert rows[-1] == printed, "a Bash command can print a list that parses as blocks"
    assert not [row for row in rows if "content block" in row]
    assert not tool_block.has_raw(call) and not tool_block.layout(call, live=False).raw


DEEP = "[{'a': " + "+".join(["1"] * 20000) + "}]"
MINUSES = "[{'a': " + "-" * 100000 + "1}]"
HUGE = "0x" + "f" * 4000


@pytest.mark.parametrize(
    "printed",
    [
        "[{[1]: 2}]",
        "[{1: " + "[" * 1000 + "]" * 1000 + "}]",
        DEEP,
        MINUSES,
        f"[{{'type': 'image'}}, {{'type': {HUGE}}}]",
        f"[{{'type': 'image', 'source': {{'media_type': {HUGE}, 'data': 1}}}}]",
    ],
    ids=[
        "unhashable key (TypeError)",
        "nested 1000",
        "a long sum",
        "a long run of signs",
        "a type past the digit limit",
        "a media type past the digit limit",
    ],
)
def test_a_result_that_no_literal_reads_or_no_block_can_name_is_the_output_as_held(
    printed: str,
) -> None:
    call = held("mcp__srv__t", printed)
    block = tool_block.layout(call, live=False)
    assert "".join(result_rows(tool_block.viewer_rows(call))) == printed
    assert not tool_block.has_raw(call) and not block.raw
    assert tool_block.find(call, block, "[{") != []


def test_the_digit_limit_is_what_makes_an_int_past_it_unprintable_here() -> None:
    value = ast.literal_eval(HUGE)
    for show in (str, repr, json.dumps):
        with pytest.raises(ValueError):
            show(value)
    assert tool_block._as_text(value) == "<int>", "a value drawn never raises"
    with pytest.raises(ValueError):
        tool_block.block_summary({"type": value})


@pytest.mark.parametrize("printed", ["[{[1]: 2}]", DEEP, f"[{{'type': {HUGE}}}]"])
def test_a_command_that_prints_what_no_literal_reads_is_shown_as_it_printed_it(
    printed: str,
) -> None:
    call = tb.entry("Bash", {"command": "python -c ..."}, printed)
    block = tool_block.layout(call, live=False)
    assert "".join(result_rows(tool_block.viewer_rows(call))) == printed
    assert tool_block.find(call, block, "[{") != []
    assert not tool_block.has_raw(call)


@pytest.mark.parametrize(
    "printed",
    [
        [{"id": 1, "name": "a"}],
        [{"type": "text", "text": "a"}, {"id": 1}],
        [{"type": 3}],
    ],
    ids=["no type", "one block with none", "a type that is not a string"],
)
def test_a_list_of_dicts_that_are_not_all_blocks_is_what_the_tool_printed(
    printed: list[dict[str, Any]],
) -> None:
    call = held("mcp__srv__list", printed)
    assert call.result is not None
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.body) == [call.result.output]
    assert result_rows(tool_block.viewer_rows(call)) == [call.result.output]
    assert not block.raw and not [r for r in tb.texts(tool_block.viewer_rows(call)) if "block" in r]
    assert len(tool_block.find(call, block, "'id'" if "id" in call.result.output else "3")) == 1


def test_a_list_of_one_empty_text_block_is_the_output_as_held() -> None:
    call = held("mcp__srv__t", [text_block("")])
    assert call.result is not None
    assert tb.texts(tool_block.viewer_rows(call))[-1] == call.result.output
    assert not tool_block.layout(call, live=False).raw


def test_a_repr_that_does_not_parse_is_the_output_as_held() -> None:
    call = held("mcp__srv__t", "[{'type': 'text', 'text': 'cut")
    assert result_rows(tool_block.viewer_rows(call)) == ["[{'type': 'text', 'text': 'cut"]
    assert not tool_block.layout(call, live=False).raw


# -- what is not text, and the one raw ---------------------------------------------------


@pytest.mark.parametrize("name", ["mcp__srv__shot", "Read"])
def test_an_image_is_listed_and_raw_shows_the_base64(name: str) -> None:
    call = held(name, [IMAGE])
    assert call.result is not None
    rows = tb.texts(tool_block.viewer_rows(call))
    assert rows[1:3] == ["  1 content block:", "  1. image · image/png · 360 B as base64 480 B"]
    assert len(rows) == 3, "an image holds no text to show"
    assert tool_block.layout(call, live=False).raw
    raw = tb.texts(tool_block.viewer_rows(call, raw=True))
    assert raw[:3] == rows[:3], "the summary rows stay in both states"
    assert "".join(raw[3:]) == call.result.output
    assert "iVBORw0KGgo=" * 40 in call.result.output


def test_an_image_after_text_shows_the_text_and_its_summary_rows() -> None:
    call = held("mcp__srv__shot", [text_block("here\nit is"), IMAGE])
    rows = tb.texts(tool_block.viewer_rows(call))
    assert rows[1] == "  2 content blocks:"
    assert rows[2].startswith("  1. text · ")
    assert rows[-2:] == ["here", "it is"]


@pytest.mark.parametrize(
    "blocks",
    [
        [text_block("one\ntwo"), text_block("three")],
        [text_block("one\ntwo", annotations={"audience": ["user"]})],
    ],
    ids=["two blocks", "an extra key"],
)
def test_where_the_text_leaves_the_repr_out_raw_shows_the_repr_byte_for_byte(
    blocks: list[dict[str, Any]],
) -> None:
    call = held("mcp__srv__t", blocks)
    assert call.result is not None
    assert tool_block.layout(call, live=False).raw
    pretty = tool_block.viewer_rows(call)
    assert "[{'type'" not in "".join(tb.texts(pretty))
    raw = tool_block.viewer_rows(call, raw=True)
    assert tb.texts(raw)[-1].startswith("[{'type': 'text'")
    assert "".join(result_rows(raw)) == call.result.output


@pytest.mark.parametrize(
    "text",
    ["a\tb", "x\r\ny", "a\xa0b", "a\u200bb", "a\x00b", "a\x1b[0mb"],
    ids=["tab", "crlf", "no-break space", "zero-width space", "NUL", "escape"],
)
def test_one_text_block_the_viewer_changes_or_hides_has_the_raw_link_and_the_repr(
    text: str,
) -> None:
    call = held("mcp__srv__t", [text_block(text)])
    assert call.result is not None
    block = tool_block.layout(call, live=False)
    assert block.raw and block.more == SHOW_ALL, "the link is reachable on a card with no cut"
    raw = tool_block.viewer_rows(call, raw=True)
    assert "".join(result_rows(raw)) == call.result.output
    assert "\\" in "".join(result_rows(raw)), "the repr shows the character as an escape"


def test_one_text_block_of_printable_characters_has_no_raw() -> None:
    call = held("mcp__srv__t", [text_block("naïve — ✓ 日本語\nsecond line")])
    block = tool_block.layout(call, live=False)
    assert not block.raw and not block.more


def test_two_text_blocks_are_their_texts_in_order_one_after_the_other() -> None:
    call = held("mcp__srv__t", [text_block("one\ntwo"), text_block("three")])
    assert result_rows(tool_block.viewer_rows(call)) == ["one", "two", "three"]


def test_the_name_of_a_result_whose_call_was_never_seen_is_a_literal_tool() -> None:
    printed = repr([text_block("a\tb")])
    call = tb.entry("tool", {}, printed)
    assert tb.texts(tool_block.viewer_rows(call))[-1] == printed
    assert not tool_block.has_raw(call)


LITERAL = sorted(tool_block._LITERAL_OUTPUT)


@pytest.mark.parametrize("name", LITERAL)
@pytest.mark.parametrize(
    "printed",
    [
        repr([text_block("hello"), IMAGE]),
        repr([IMAGE]),
        repr([{"id": 1, "name": "a"}]),
        repr([text_block("a\tb")]),
    ],
    ids=["text and image", "image", "dicts", "text"],
)
def test_a_literal_tools_output_is_never_read_as_blocks_whatever_list_it_prints(
    monkeypatch: pytest.MonkeyPatch, name: str, printed: str
) -> None:
    read: list[str] = []
    monkeypatch.setattr(ast, "literal_eval", lambda text: read.append(text))
    call = tb.entry(name, {}, printed)
    block = tool_block.layout(call, live=False)
    viewer = tool_block.viewer_rows(call)
    tool_block.viewer_rows(call, raw=True)
    assert tool_block.has_raw(call) is False and not block.raw
    for needle in ("hello", "base64", "name"):
        tool_block.find(call, block, needle)
        tool_block.find(call, block, needle, opened=True)
    assert read == [], "its output is not parsed at all"
    assert "".join(result_rows(viewer)) == printed
    assert not [row for row in tb.texts(viewer) if "content block" in row]


def test_a_printed_list_of_dicts_is_found_where_the_viewer_shows_it() -> None:
    printed = repr([{"id": n, "name": f"user{n}"} for n in range(100)])
    call = tb.entry("Bash", {"command": "python -c ..."}, printed)
    hits = tool_block.find(call, tool_block.layout(call, live=False), "user99")
    assert len(hits) == 1
    assert "user99" in tb.texts(tool_block.viewer_rows(call))[rows_of(hits)[0]]


def test_the_card_of_a_result_whose_call_was_never_seen_draws_the_repr_and_finds_it_there() -> None:
    call = tb.entry("tool", {}, repr([text_block('it\'s "done"')]))
    assert call.result is not None
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.body) == [call.result.output], "the card draws the repr as held"
    assert "it\\'s" in call.result.output, "which holds the quote escaped"
    assert tool_block.find(call, block, "it's") == []
    hits = tool_block.find(call, block, "it\\'s")
    assert len(hits) == 1 and hits[0].shown
    assert tb.texts(tool_block.viewer_rows(call))[rows_of(hits)[0]] == call.result.output


def test_a_read_of_a_tiny_image_offers_show_all_so_its_summary_and_raw_are_reachable() -> None:
    tiny = {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
    }
    call = held("Read", [tiny], {"file_path": "/x.png"})
    assert call.result is not None and len(call.result.output) < tool_block.LINE_CUT
    block = tool_block.layout(call, live=False)
    assert block.more == SHOW_ALL and block.raw


# -- the link, drawn -------------------------------------------------------------------


class Pane:
    """
    A pane drawing one call, with the links it draws and the ones to press.
    """

    def __init__(self, im: Any, monkeypatch: pytest.MonkeyPatch, *calls: ToolEntry) -> None:
        transcript = Transcript()
        transcript.append(SegmentKind.OUTPUT, "Looking.\n")
        for n, call in enumerate(calls):
            assert call.result is not None
            transcript.append_tool_call(f"t{n}", call.name, dict(call.input or {}))
            transcript.append_tool_result(f"t{n}", call.name, call.result.output, is_error=False)
        self.toggle: set[str] = set()
        self.im = im
        self.snap = tb.session(transcript)
        self.state = TranscriptState()
        self.press: set[str] = set()
        self.links: list[str] = []
        self.draws: list[dict[str, Any]] = []
        real_link = widgets.link
        real_draw = tool_block.draw

        def link(label: str, *, inks: Any = None, ident: str | None = None) -> bool:
            self.links.append(label)
            return real_link(label, inks=inks, ident=ident) or ident in self.press

        def draw(block: tool_block.Layout, **given: Any) -> bool:
            self.draws.append({"block": block, **given})
            return real_draw(block, **given) or block.tool in self.toggle

        monkeypatch.setattr(widgets, "link", link)
        monkeypatch.setattr(tool_block, "draw", draw)

    def frame(self, *press: str, toggle: tuple[str, ...] = ()) -> None:
        """
        One frame, in which the links of ``press`` are pressed and the cards of the
        tools in ``toggle`` are reported pressed (their show all or collapse).
        """
        self.press = set(press)
        self.toggle = set(toggle)
        self.links.clear()
        self.draws.clear()
        tb.frames(self.im, self.snap, self.state, 1)

    def labels(self) -> list[str]:
        return [label for label in self.links if label in (tool_block.RAW, tool_block.PRETTY)]


def test_a_card_has_one_raw_that_switches_its_result_and_pretty_goes_back(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("mcp__srv__t", [text_block("one"), text_block("two")])
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    pane.frame()
    assert pane.draws[-1]["block"].more == SHOW_ALL, "the boundary is only in the viewer"
    assert pane.labels() == [], "collapsed, the card has no raw"
    pane.frame(f"{SHOW_ALL}##more")
    pane.frame()
    assert pane.draws[-1]["expanded"] and pane.labels() == [tool_block.RAW]
    assert tb.texts(pane.draws[-1]["viewer"]())[-2:] == ["one", "two"]
    pane.frame(f"{tool_block.RAW}##raw")
    pane.frame()
    assert pane.labels() == [tool_block.PRETTY], "one link, and it says the way back"
    assert tb.texts(pane.draws[-1]["viewer"]())[-1].startswith("[{'type': 'text'")
    pane.frame(f"{tool_block.RAW}##raw")
    pane.frame()
    assert pane.labels() == [tool_block.RAW]
    assert tb.texts(pane.draws[-1]["viewer"]())[-2:] == ["one", "two"]


def test_a_card_with_nothing_to_switch_has_no_raw(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("mcp__srv__t", [text_block("\n".join(REPLY))])
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    pane.frame(f"{pane.draws[-1]['block'].more}##more")
    pane.frame()
    assert pane.draws[-1]["expanded"]
    assert pane.labels() == []


def test_the_pane_finds_the_reprs_text_only_while_the_card_shows_it(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("mcp__srv__t", [text_block("one"), text_block("two")])
    pane = Pane(imgui, monkeypatch, call)
    pane.state.find.show()
    pane.state.find.needle, pane.state.find.focus = "'type'", False
    pane.frame()
    pane.frame()
    assert pane.state.find.count == 0, "the rows show the text, not the repr"
    pane.state.find.needle = "two"
    pane.frame()
    pane.frame()
    assert pane.state.find.count == 1
    pane.frame(f"{SHOW_ALL}##more")
    pane.state.find.needle = "'type'"
    pane.frame(f"{tool_block.RAW}##raw")
    pane.frame()
    pane.frame()
    assert pane.labels() == [tool_block.PRETTY]
    assert pane.state.find.count == 2, "and in the raw state the rows are the repr's"


def open_card(pane: Pane, *press: str) -> None:
    """
    Expand the one card, then press what is given in the frame after, and draw
    once more so that what was pressed has taken effect.
    """
    pane.frame()
    pane.frame(f"{SHOW_ALL}##more")
    pane.frame()
    assert pane.draws[-1]["expanded"]
    if press:
        pane.frame(*press)
        pane.frame()


def find_in(pane: Pane, needle: str) -> None:
    pane.state.find.show()
    pane.state.find.needle, pane.state.find.focus = needle, False
    pane.frame()
    pane.frame()


def test_raw_does_not_survive_collapse_and_find_tests_what_the_collapsed_card_draws(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("mcp__srv__t", [text_block('it\'s "done"'), text_block("x")])
    pane = Pane(imgui, monkeypatch, call)
    open_card(pane, f"{tool_block.RAW}##raw")
    assert pane.labels() == [tool_block.PRETTY] and pane.state.raw
    pane.frame(f"{tool_block.COLLAPSE}##more")
    pane.frame()
    assert not pane.draws[-1]["expanded"] and not pane.state.raw
    find_in(pane, "it's")
    assert pane.state.find.count == 1, "the card draws it's, which the repr holds as it\\'s"
    assert not pane.draws[-1]["expanded"], "a line the card draws opens nothing"
    pane.frame(f"{SHOW_ALL}##more")
    pane.frame()
    assert pane.draws[-1]["expanded"] and not pane.draws[-1]["raw"]
    assert pane.labels() == [tool_block.RAW], "it opens in the pretty state"


def test_an_open_card_marks_and_scrolls_to_a_match_on_a_line_the_collapsed_card_draws(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = [f"line {n}" for n in range(100)]
    call = held("mcp__srv__t", [text_block("\n".join(lines))])
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    find_in(pane, "line 1")
    mark = pane.draws[-1]["mark"]
    assert not pane.draws[-1]["expanded"] and mark is not None and mark.row is None
    pane.frame(f"{pane.draws[-1]['block'].more}##more")
    pane.frame()
    assert pane.draws[-1]["expanded"]
    scrolled: list[float] = []
    monkeypatch.setattr(imgui, "set_scroll_y", scrolled.append)
    pane.state.find.needle = "line 2"
    pane.state.find.reveal = True
    marks = []
    for _ in range(2):
        pane.frame()
        marks.append(pane.draws[-1]["mark"])
    revealed = [m for m in marks if m is not None and m.reveal]
    assert len(revealed) == 1 and revealed[0].row is not None
    assert tb.texts(pane.draws[-1]["viewer"]())[revealed[0].row] == "line 2"
    assert len(scrolled) == 1, "the viewer was scrolled to the row, once"


# -- find ----------------------------------------------------------------------------


def test_find_marks_the_row_that_holds_a_word_of_the_reply() -> None:
    reply = "\n".join(["alpha", "beta needle", "gamma"])
    call = held("mcp__pptmstr__read_board", [text_block(reply)], {})
    hits = tool_block.find(call, tool_block.layout(call, live=False), "NEEDLE")
    assert len(hits) == 1
    assert tb.texts(tool_block.viewer_rows(call))[rows_of(hits)[0]] == "beta needle"


def test_find_tests_the_text_a_row_shows_and_not_the_repr_that_escapes_it() -> None:
    reply = 'it\'s "done"\nand it\'s "done" again'
    call = held("mcp__pptmstr__send_to_peer", [text_block(reply)], {"to": "lead", "body": "x"})
    assert call.result is not None
    assert (
        "it's" not in call.result.output and "it\\'s" in call.result.output
    ), "the repr escapes it"
    assert "it's" not in str(call.input)
    hits = tool_block.find(call, tool_block.layout(call, live=False), "it's")
    rows = tb.texts(tool_block.viewer_rows(call))
    assert [rows[n] for n in rows_of(hits)] == ['it\'s "done"', 'and it\'s "done" again']


def test_find_does_not_find_the_reprs_wrapper_in_the_text_and_does_in_raw() -> None:
    call = held("mcp__srv__t", [text_block("one"), text_block("two")])
    block = tool_block.layout(call, live=False)
    assert tool_block.find(call, block, "'type'") == []
    hits = tool_block.find(call, block, "'type'", raw=True)
    assert len(hits) == 2 and not any(h.shown for h in hits)
    rows = tb.texts(tool_block.viewer_rows(call, raw=True))
    assert all("'type'" in rows[n] for n in rows_of(hits))


def test_find_in_a_summary_row_finds_nothing() -> None:
    call = held("mcp__srv__shot", [text_block("here"), IMAGE])
    assert tool_block.find(call, tool_block.layout(call, live=False), "image/png") == []


@pytest.mark.parametrize(
    "name, blocks, needle",
    [
        ("Read", [IMAGE], "base64"),
        ("mcp__srv__shot", [IMAGE], "base64"),
        ("mcp__srv__shot", [text_block(""), IMAGE], "image/png"),
        ("ToolSearch", [{"type": "tool_reference", "tool_name": "mcp__a__b"}], "mcp__a__b"),
        ("Agent", [IMAGE], "'type'"),
    ],
    ids=["read png", "image only", "empty text and image", "tool reference", "agent"],
)
def test_find_finds_what_the_collapsed_card_draws_where_the_blocks_hold_no_text(
    name: str, blocks: list[dict[str, Any]], needle: str
) -> None:
    call = held(name, blocks, {"file_path": "/x.png"} if name == "Read" else {})
    block = tool_block.layout(call, live=False)
    drawn = " ".join(tb.texts(block.body))
    assert needle in drawn, "the collapsed card draws it"
    hits = tool_block.find(call, block, needle)
    assert hits and all(h.shown and h.row is None for h in hits)
    assert tool_block.find(call, block, needle.upper()) == hits, "ignoring case"


def test_find_does_not_find_the_part_of_a_repr_the_collapsed_card_cuts_off() -> None:
    call = held("Read", [IMAGE], {"file_path": "/x.png"})
    block = tool_block.layout(call, live=False)
    assert tool_block.find(call, block, "}}]") == []
    hits = tool_block.find(call, block, "}}]", raw=True)
    assert len(hits) == 1 and not hits[0].shown, "the raw state holds it, and opens the viewer"


def test_the_pane_finds_a_png_reads_repr_on_the_card_and_opens_nothing(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("Read", [IMAGE], {"file_path": "/x.png"})
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    find_in(pane, "base64")
    assert pane.state.find.count == 1
    assert not pane.draws[-1]["expanded"] and pane.draws[-1]["mark"] is not None


def test_a_result_is_read_back_once_however_often_it_is_laid_out_viewed_and_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read: list[str] = []
    real = ast.literal_eval

    def counting(text: str) -> Any:
        read.append(text)
        return real(text)

    tool_block._PARSED.clear()
    monkeypatch.setattr(ast, "literal_eval", counting)
    call = held("mcp__srv__t", [text_block("once only\nsecond"), IMAGE], {"q": "x"})
    block = tool_block.layout(call, live=False)
    tool_block.viewer_rows(call)
    tool_block.viewer_rows(call, raw=True)
    for needle in ("o", "on", "once", "base64", "zzz"):
        tool_block.find(call, block, needle)
    tool_block.layout(call, live=False)
    assert len(read) == 1


def test_find_counts_each_line_the_card_draws_once_where_a_repr_repeats_itself() -> None:
    output = pprint.pformat([IMAGE, IMAGE, IMAGE, IMAGE], width=30)
    assert output.count("'type': 'image'") == 4 and ast.literal_eval(output)
    call = held("mcp__srv__shot", output)
    block = tool_block.layout(call, live=False)
    drawn = "\n".join(tb.texts(block.body))
    assert 0 < drawn.count("'type': 'image'") < 4, "the card draws part of the repr"
    hits = tool_block.find(call, block, "'type': 'image'")
    assert hits == [tool_block.Hit(None, True)] * drawn.count("'type': 'image'")
    assert len(tool_block.find(call, block, "'type'")) == drawn.count("'type'")


@pytest.mark.parametrize(
    "name, hits",
    [("mcp__srv__shot", 1), ("Read", 1)],
)
def test_a_text_that_is_a_viewer_row_and_part_of_a_drawn_line_is_one_hit(
    name: str, hits: int
) -> None:
    call = held(name, [text_block("hello"), IMAGE], {"file_path": "/x.png"})
    block = tool_block.layout(call, live=False)
    assert "hello" in "".join(tb.texts(block.body))
    assert len(tool_block.find(call, block, "hello")) == hits


@pytest.mark.parametrize(
    "text, needle",
    [
        ("foo\n" + "x" * 400 + "\nfoo bar", "foo"),
        ("C:\\x hello", "hello"),
        ("foo\n" + "x" * 400 + "\nfoo", "foo"),
        ("a\tb\tneedle", "needle"),
        ('it\'s "done"', "it's"),
    ],
    ids=["text past a long line", "a backslash", "repeated text", "a tab", "both quote kinds"],
)
def test_a_read_card_draws_the_repr_of_its_blocks_and_each_needle_is_found_in_the_viewer_once(
    text: str, needle: str
) -> None:
    call = held("Read", [text_block(text), IMAGE], {"file_path": "/x.png"})
    block = tool_block.layout(call, live=False)
    assert "'type'" in "".join(tb.texts(block.body)), "the card draws the repr"
    assert block.apart == (), "the repr is not searched: the viewer holds the text"
    hits = tool_block.find(call, block, needle)
    assert len(hits) == text.count(needle) > 0
    assert all(not h.shown and h.row is not None for h in hits)
    rows = tb.texts(tool_block.viewer_rows(call))
    assert all(needle in rows[n] for n in rows_of(hits))


def drew(block: tool_block.Layout) -> list[tuple[str, str, str]]:
    """
    The spans of the card's body, in order.
    """
    return [span for row in block.body for span in row]


def test_a_read_card_of_blocks_draws_the_repr_cut_and_captioned_as_it_always_did() -> None:
    mixed = held("Read", [text_block("a\nb\nc"), IMAGE], {"file_path": "/x.png"})
    only = held("Read", [IMAGE], {"file_path": "/x.png"})
    for call in (mixed, only):
        assert call.result is not None
        block = tool_block.layout(call, live=False)
        output = call.result.output
        assert len(output) > tool_block.LINE_CUT
        assert drew(block) == [("mono", "dim", output[: tool_block.LINE_CUT - 1] + "…")]
        assert tb.caption(block) == ["read", "whole file", "1 line", "done"]
        assert block.more == SHOW_ALL
    plain = held("Read", "     1\tfirst\n     2\tsecond\n     3\t", {"file_path": "/x"})
    block = tool_block.layout(plain, live=False)
    assert drew(block) == [
        ("mono", "dim", "   1 "),
        ("mono", "text", "first"),
        ("mono", "dim", "   2 "),
        ("mono", "text", "second"),
        ("mono", "dim", "   3 "),
        ("mono", "text", ""),
    ]
    assert tb.caption(block) == ["read", "whole file", "3 lines", "done"]
    assert block.more == ""


def test_a_read_card_of_blocks_that_fits_its_line_is_the_repr_whole() -> None:
    tiny = {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
    }
    call = held("Read", [text_block("a\nb\nc"), tiny], {"file_path": "/x.png"})
    assert call.result is not None and len(call.result.output) < tool_block.LINE_CUT
    block = tool_block.layout(call, live=False)
    assert drew(block) == [("mono", "dim", call.result.output)]
    assert tb.caption(block)[2] == "1 line"
    (hit,) = tool_block.find(call, block, "b")
    assert hit.row is not None and not hit.shown, "the viewer has it, and the card does not"
    assert (None, 0) not in block.shown, "the repr is not the line the viewer shows"


def test_the_cut_mark_of_a_card_is_not_text_the_entry_holds() -> None:
    call = held("Read", [IMAGE], {"file_path": "/x.png"})
    block = tool_block.layout(call, live=False)
    (card,) = tb.texts(block.body)
    assert card.endswith("…") and block.apart == (card[:-1],)
    assert tool_block.find(call, block, "…") == []
    assert tool_block.find(call, block, card[-2:]) == []
    tail = card[-20:-1]
    assert tool_block.find(call, block, tail) == [tool_block.Hit(None, True)] * card.count(tail)


def test_an_ellipsis_the_entry_holds_in_the_part_the_card_draws_is_found() -> None:
    holds = {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png…", "data": "A" * 500},
    }
    call = held("Read", [holds], {"file_path": "/x.png"})
    block = tool_block.layout(call, live=False)
    (card,) = tb.texts(block.body)
    assert card.endswith("…") and card.count("…") == 2
    assert tool_block.find(call, block, "…") == [tool_block.Hit(None, True)]
    assert tool_block.find(call, block, "png…") == [tool_block.Hit(None, True)]


def test_a_read_card_with_text_past_its_cut_finds_it_in_its_viewer_row_and_opens_it() -> None:
    lines = [f"line {n}" for n in range(20)]
    call = held("Read", [IMAGE, text_block("\n".join(lines))], {"file_path": "/x.png"})
    block = tool_block.layout(call, live=False)
    assert "line 19" not in "".join(tb.texts(block.body))
    hits = tool_block.find(call, block, "line 19")
    assert len(hits) == 1 and not hits[0].shown and hits[0].row is not None
    assert tb.texts(tool_block.viewer_rows(call))[hits[0].row] == "line 19"


def test_a_line_the_card_drew_is_searched_as_drawn_and_not_made_drawable_again() -> None:
    blocks = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png\\u0000", "data": "AAAA"},
        }
    ]
    call = held("mcp__srv__shot", blocks)
    block = tool_block.layout(call, live=False)
    (drawn,) = block.apart
    assert "\\u005cu0000" in drawn, "a backslash before a u0000 is written out when it is drawn"
    assert len(tool_block.find(call, block, "\\u005cu0000")) == 1
    assert tool_block.find(call, block, "\\u005cu005c") == [], "that is not what the card draws"


def test_an_open_card_finds_only_what_its_viewer_draws() -> None:
    png = held("Read", [IMAGE], {"file_path": "/x.png"})
    block = tool_block.layout(png, live=False)
    assert len(tool_block.find(png, block, "base64")) == 1
    assert tool_block.find(png, block, "base64", opened=True) == []
    text = held("Read", [text_block("hello"), IMAGE], {"file_path": "/x.png"})
    block = tool_block.layout(text, live=False)
    hits = tool_block.find(text, block, "hello", opened=True)
    assert len(hits) == 1 and hits[0].row is not None
    assert tb.texts(tool_block.viewer_rows(text))[hits[0].row] == "hello"


def test_the_pane_counts_a_pngs_repr_while_the_card_is_collapsed_and_not_once_open(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("Read", [IMAGE], {"file_path": "/x.png"})
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    find_in(pane, "base64")
    assert pane.state.find.count == 1
    pane.frame(f"{SHOW_ALL}##more")
    pane.frame()
    pane.frame()
    assert pane.draws[-1]["expanded"] and pane.state.find.count == 0
    pane.frame(f"{tool_block.COLLAPSE}##more")
    pane.frame()
    pane.frame()
    assert pane.state.find.count == 1


def test_a_card_that_opens_by_the_find_keeps_the_match_the_operator_was_sent_to(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = [f"line {n}" for n in range(20)]
    call = held("Read", [text_block("\n".join(lines)), IMAGE], {"file_path": "/x.png"})
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    bar = pane.state.find
    bar.show()
    bar.needle, bar.focus = "line", False
    bar.current = 12
    scrolled: list[float] = []
    monkeypatch.setattr(imgui, "set_scroll_y", scrolled.append)
    marks = []
    for _ in range(3):
        pane.frame()
        marks.append(pane.draws[-1]["mark"])
    assert not pane.draws[-1]["block"].apart, "the card draws the repr, which no match is in"
    assert pane.draws[-1]["expanded"], "no match is in a line the card draws, so it opens"
    assert (bar.current, bar.count) == (12, 20)
    revealed = [m for m in marks if m is not None and m.reveal]
    assert len(revealed) == 1 and revealed[0].row is not None
    assert tb.texts(pane.draws[-1]["viewer"]())[revealed[0].row] == "line 12"
    assert len(scrolled) == 1
    assert marks[-1] is not None and marks[-1].row == revealed[0].row, "and it stays current"


def test_the_current_match_stays_put_when_an_earlier_card_is_opened_and_closed_by_hand(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    png = held("Read", [IMAGE], {"file_path": "/x.png"})
    shell = held("Bash", "base64 base64 base64\nend", {"command": "echo"})
    pane = Pane(imgui, monkeypatch, png, shell)
    pane.frame()
    find_in(pane, "base64")
    bar = pane.state.find
    assert bar.count == 4, "one in the png's repr, and three in the output"
    bar.current = 2
    pane.frame(toggle=("Read",))
    pane.frame()
    pane.frame()
    assert pane.draws[0]["expanded"] and bar.count == 3
    assert bar.current == 1, "still the second of the output's three"
    pane.frame(toggle=("Read",))
    pane.frame()
    pane.frame()
    assert not pane.draws[0]["expanded"] and bar.count == 4
    assert bar.current == 2


def test_the_current_match_stays_put_when_an_earlier_card_is_switched_to_raw_and_back(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    shot = held("mcp__srv__t", [text_block("x"), IMAGE])
    shell = held("Bash", "base64 base64 base64\nend", {"command": "echo"})
    pane = Pane(imgui, monkeypatch, shot, shell)
    pane.frame(toggle=("mcp__srv__t",))
    pane.frame()
    find_in(pane, "base64")
    bar = pane.state.find
    assert pane.draws[0]["expanded"] and bar.count == 3, "the open pretty card shows no base64"
    bar.current = 1
    pane.frame()
    pane.draws[0]["on_raw"]()
    pane.frame()
    pane.frame()
    assert bar.count > 3, "the raw rows hold the repr, base64 and all"
    assert bar.current == bar.count - 2, "still the second of the output's three"
    pane.draws[0]["on_raw"]()
    pane.frame()
    pane.frame()
    assert (bar.count, bar.current) == (3, 1)


def test_a_current_match_in_the_repr_an_opened_card_no_longer_draws_is_left_to_the_clamp(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell = held("Bash", "base64 base64 base64\nend", {"command": "echo"})
    png = held("Read", [IMAGE], {"file_path": "/x.png"})
    pane = Pane(imgui, monkeypatch, shell, png)
    pane.frame()
    find_in(pane, "base64")
    bar = pane.state.find
    assert bar.count == 4
    bar.current = 3
    pane.frame(toggle=("Read",))
    pane.frame()
    pane.frame()
    assert pane.draws[1]["expanded"] and bar.count == 3
    assert bar.current == 2, "the repr's match is gone: the last of the output's three"
    assert bar.holds is None


def test_a_reveal_that_opens_an_image_only_card_drops_the_reprs_matches_and_keeps_its_place(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = held("mcp__srv__shot", [IMAGE], {"note": "x\ny\nimage here"})
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    scrolled: list[float] = []
    monkeypatch.setattr(imgui, "set_scroll_y", scrolled.append)
    bar = pane.state.find
    bar.show()
    bar.needle, bar.focus = "image", False
    pane.frame()
    block = pane.draws[-1]["block"]
    assert block.apart and (None, 2) not in block.shown, "the card draws the repr, not the note"
    repr_matches = sum(line.casefold().count("image") for line in block.apart)
    assert repr_matches > 1 and bar.count == 1 + repr_matches
    marks = [pane.draws[-1]["mark"]]
    for _ in range(2):
        pane.frame()
        marks.append(pane.draws[-1]["mark"])
    assert pane.draws[-1]["expanded"], "the first match is in a line the card does not draw"
    assert (bar.current, bar.count) == (0, 1), "the repr's matches are gone, this one is not"
    revealed = [m for m in marks if m is not None and m.reveal]
    assert len(revealed) == 1 and revealed[0].row is not None
    assert tb.texts(pane.draws[-1]["viewer"]())[revealed[0].row] == "  image here"
    assert len(scrolled) == 1


def test_a_log_of_block_lists_is_read_once_each_however_many_finds_visit_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read: list[str] = []
    real = ast.literal_eval

    def counting(text: str) -> Any:
        read.append(text)
        return real(text)

    tool_block._PARSED.clear()
    monkeypatch.setattr(ast, "literal_eval", counting)
    calls = [held("mcp__srv__t", [text_block(f"entry {n}"), IMAGE]) for n in range(100)]
    blocks = [tool_block.layout(call, live=False) for call in calls]
    for needle in ("entry", "entry 9", "zzz"):
        for call, block in zip(calls, blocks, strict=True):
            tool_block.find(call, block, needle)
    assert len(read) == 100


def test_the_parses_kept_are_weighed_in_estimated_bytes_and_the_oldest_go_first() -> None:
    first, second, third = (f"{n}" + "x" * 19 for n in range(3))
    each = tool_block._weight(first, ())
    kept = tool_block._Parsed(limit=2 * each + each // 2)
    for output in (first, second):
        kept.put(output, ())
    assert kept.get(first) == ((),)
    kept.put(third, ())
    assert kept.get(second) is None and kept.get(first) == ((),) and kept.get(third) == ((),)
    big = "x" * 1000
    kept.put(big, ())
    assert kept.get(big) is None and kept.held == 2 * each


def test_a_character_is_weighed_by_the_bytes_it_takes_and_each_block_adds_a_constant() -> None:
    plain, emoji = "a" * 100, "\U0001f600" * 100
    assert tool_block._weight(emoji, ()) > 3 * tool_block._weight(plain, ())
    blocks = (text_block(""),) * 10
    assert tool_block._weight(plain, blocks) == tool_block._weight(plain, ()) + (
        10 * tool_block._BLOCK_BYTES
    )


def test_a_key_kept_again_is_weighed_once() -> None:
    kept = tool_block._Parsed(limit=10_000)
    for _ in range(3):
        kept.put("x" * 20, ())
    assert kept.held == tool_block._weight("x" * 20, ())


# -- a line is searched whole, whatever pieces the viewer draws it in -----------------


def piece_rows(call: ToolEntry) -> list[int]:
    """
    The viewer rows of the output's lines, in order: one a piece.
    """
    rows = tool_block.viewer_rows(call)
    return list(range(len(rows) - len(result_rows(rows)), len(rows)))


def test_a_needle_across_the_pieces_of_a_read_cards_tab_line_is_found_on_its_first_piece() -> None:
    call = held("Read", [text_block("\t" + "z" * 390 + "needle"), IMAGE], {"file_path": "/x"})
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    assert tb.texts(tool_block.viewer_rows(call))[first].endswith("ne")
    assert tb.texts(tool_block.viewer_rows(call))[second] == "edle"
    assert "needle" not in "".join(tb.texts(block.body)), "the card draws the line cut"
    assert tool_block.find(call, block, "needle") == [tool_block.Hit(first, False)]


def test_a_needle_across_the_pieces_of_a_numbered_read_line_is_found_and_the_card_draws_it() -> (
    None
):
    call = held("Read", "     1\t" + "z" * 390 + "needle", {"file_path": "/x"})
    block = tool_block.layout(call, live=False)
    first, _ = piece_rows(call)
    assert "needle" in "".join(tb.texts(block.body)), "the card draws the text whole"
    assert tool_block.find(call, block, "needle") == [tool_block.Hit(first, True)]


def test_a_needle_across_the_pieces_of_an_agent_paragraph_is_found_and_the_card_draws_it() -> None:
    call = held("Agent", [text_block("y" * 398 + "needle")], {"description": "d", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    first, _ = piece_rows(call)
    assert "needle" in "".join(tb.texts(block.body))
    assert tool_block.find(call, block, "needle") == [tool_block.Hit(first, True)]


def test_a_needle_in_the_part_a_cut_line_is_drawn_in_is_one_hit_and_opens_the_viewer() -> None:
    output = "     1\t" + "x" * 390 + "needle" + "x" * 396
    call = held("Read", output, {"file_path": "/x"})
    assert len(output.expandtabs(8)) == 800
    block = tool_block.layout(call, live=False)
    first, _ = piece_rows(call)
    drawn = "".join(tb.texts(block.body))
    assert drawn.endswith("…") and "needle" in drawn, "the card cuts the line after it"
    assert tool_block.find(call, block, "needle") == [tool_block.Hit(first, False)]
    assert (None, 0) not in block.shown, "a cut line is not drawn whole"
    again = output + "\n     2\t" + "y" * 394 + "needle"
    call = held("Read", again, {"file_path": "/x"})
    block = tool_block.layout(call, live=False)
    rows = piece_rows(call)
    assert len(rows) == 4
    assert tool_block.find(call, block, "needle") == [
        tool_block.Hit(rows[0], False),
        tool_block.Hit(rows[3], True),
    ]


def test_each_occurrence_of_a_needle_in_a_long_line_is_one_hit_on_the_piece_it_starts_in() -> None:
    line = "needle" + "a" * 392 + "needle" + "b" * 390 + "needle"
    call = held("mcp__srv__t", [text_block(line)])
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    assert [m for m in range(len(line)) if line.startswith("needle", m)] == [0, 398, 794]
    assert [(h.row, h.shown) for h in tool_block.find(call, block, "NEEDLE")] == [
        (first, False),
        (first, False),
        (second, False),
    ]


def test_matches_that_overlap_are_counted_as_the_pane_counts_them_across_a_boundary_too() -> None:
    line = "b" * 398 + "aaaaa" + "b" * 3
    call = held("mcp__srv__t", [text_block(line)])
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    assert line.count("aa") == 2, "str.count does not count a match inside the one before it"
    assert [h.row for h in tool_block.find(call, block, "AA")] == [first, second]


def test_a_needle_across_three_pieces_is_one_hit_on_the_first() -> None:
    line = "a" + "b" * 400 + "c"
    assert len(line) == 402
    call = held("mcp__srv__t", [text_block("x" * 399 + line + "x")])
    block = tool_block.layout(call, live=False)
    rows = piece_rows(call)
    assert len(rows) == 3
    assert tool_block.find(call, block, line) == [tool_block.Hit(rows[0], False)]
    assert tool_block.find(call, block, line + "d") == []


def test_a_needle_across_two_pieces_of_an_input_value_is_found_on_the_first() -> None:
    call = held("mcp__srv__t", [text_block("out")], {"q": "x" * 397 + "needle"})
    block = tool_block.layout(call, live=False)
    rows = tb.texts(tool_block.viewer_rows(call))
    (hit,) = tool_block.find(call, block, "needle")
    assert hit.row is not None and rows[hit.row].endswith("nee")
    assert rows[hit.row + 1] == "  dle"


def test_a_needle_with_a_tab_expanded_as_the_viewer_draws_it_is_found() -> None:
    call = held("Read", "a\tb", {"file_path": "/x"})
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.body) == ["a       b"], "the card draws the line as the viewer does"
    (hit,) = tool_block.find(call, block, "a       b")
    assert hit.shown and hit.row is not None
    assert tb.texts(tool_block.viewer_rows(call))[hit.row] == "a       b"
    assert tool_block.find(call, block, "a\tb") == []


def test_a_read_cards_line_number_is_cut_like_its_text() -> None:
    call = held("Read", "9" * 100_000 + "\tx", {"file_path": "/f.dat"})
    block = tool_block.layout(call, live=False)
    (row,) = block.body
    assert len(row[0][2]) <= tool_block.LINE_CUT + 2 and row[0][2].strip().endswith("…")
    assert sum(len(span[2]) for span in row) <= 2 * tool_block.LINE_CUT + 4
    (hit,) = tool_block.find(call, block, "x")
    assert not hit.shown, "a cut line is not drawn whole"


# -- a card's press and a needle changed in the same frame --------------------------


def test_a_card_pressed_in_the_frame_the_needle_changes_notes_no_match_of_the_old_needle(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell = held("Bash", "base64 base64 base64\nend", {"command": "echo"})
    pane = Pane(imgui, monkeypatch, shell)
    pane.frame()
    find_in(pane, "end")
    bar = pane.state.find
    assert (bar.count, bar.current) == (1, 0)
    typed = iter([(False, "e")])
    real = imgui.input_text_with_hint
    monkeypatch.setattr(
        imgui, "input_text_with_hint", lambda *a, **k: next(typed, None) or real(*a, **k)
    )
    pane.frame(toggle=("Bash",))
    assert bar.needle == "e" and bar.holds is None, "the old needle's first match is not noted"
    pane.frame()
    assert (bar.count, bar.current) == (5, 0), "and the new needle starts at its own first"


# -- Layout.shown --------------------------------------------------------------------


def test_the_lines_an_mcp_card_draws_are_shown_and_the_ones_it_hides_are_not() -> None:
    lines = [f"line {n}" for n in range(10)]
    call = held("mcp__srv__t", [text_block("\n".join(lines))])
    block = tool_block.layout(call, live=False)
    assert block.more, "the card hides lines"
    drawn = tool_block.SHOWN["mcp"]
    assert block.shown == {(None, n) for n in range(drawn)}
    near = tool_block.find(call, block, "line 1")
    far = tool_block.find(call, block, "line 7")
    assert [h.shown for h in near] == [True] and [h.shown for h in far] == [False]


def test_the_lines_an_agent_report_draws_are_shown() -> None:
    call = held("Agent", [text_block("first\n\nsecond")], {"description": "d", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert {(None, 0), (None, 2)} <= block.shown


def test_a_line_of_text_the_layout_reads_differently_is_not_shown() -> None:
    call = held("mcp__srv__t", [text_block("a\rb\nc")])
    block = tool_block.layout(call, live=False)
    assert not any(where[0] is None for where in block.shown)


def test_an_unwrapped_error_still_counts_no_line_as_shown() -> None:
    call = tb.entry("mcp__srv__t", {}, "<tool_use_error>nope</tool_use_error>", error=True)
    block = tool_block.layout(call, live=False)
    assert not any(where[0] is None for where in block.shown)


# -- a line is made drawable once and then cut, never the pieces on their own -------


def drawn_count(block: tool_block.Layout, needle: str) -> int:
    """
    How many times the collapsed card draws ``needle``, ignoring case.
    """
    return "".join(tb.texts(block.body)).casefold().count(needle.casefold())


def test_a_backslash_that_ends_a_piece_is_drawn_as_the_whole_line_draws_it() -> None:
    line = "y" * 399 + "\\u005cu0000"
    call = held("Agent", [text_block(line)], {"description": "d", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    assert tb.texts(block.body) == [drawable.text(line)]
    rows = tb.texts(tool_block.viewer_rows(call))
    assert rows[first] + rows[second] == drawable.text(line)
    for needle in ("\\u005cu005c", "\\u005cu005cu0000"):
        assert drawn_count(block, needle) == 1
        assert tool_block.find(call, block, needle) == [tool_block.Hit(first, True)]
    assert tool_block.find(call, block, "u0000") == [tool_block.Hit(second, True)]


def test_a_written_out_escape_is_found_once_where_the_card_draws_it_once() -> None:
    line = "\x00" + "y" * 398 + "\\u0000"
    call = held("Agent", [text_block(line)], {"description": "d", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.body) == ["\\u0000" + "y" * 398 + "\\u005cu0000"]
    for needle in ("\\u0000", "\\u005cu0000", "u0000"):
        assert len(tool_block.find(call, block, needle)) == drawn_count(block, needle)
    assert drawn_count(block, "\\u0000") == 1


def test_a_numbered_read_line_whose_backslash_ends_a_piece_is_found_as_drawn() -> None:
    line = "     1\t" + "z" * 391 + "\\u005cu0000"
    call = held("Read", line, {"file_path": "/x"})
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    rows = tb.texts(tool_block.viewer_rows(call))
    assert rows[first] + rows[second] == drawable.text(line.expandtabs(8))
    assert tool_block.find(call, block, "\\u005cu005c") == [tool_block.Hit(first, False)]
    assert tool_block.find(call, block, "u0000") == [tool_block.Hit(second, False)]


def test_a_cut_line_is_made_drawable_before_it_is_cut() -> None:
    line = "x" * 394 + "\\u0000" + "x" * 100
    call = held("Bash", line, {"command": "c"})
    block = tool_block.layout(call, live=False)
    drawn = "".join(tb.texts(block.body))
    assert drawn.endswith("x" * 394 + "\\u005…"), "the escape is written out whole, then cut"
    first, _ = piece_rows(call)
    assert tool_block.find(call, block, "\\u005") == [tool_block.Hit(first, False)]


def test_a_line_cut_where_an_escape_would_have_been_made_still_finds_what_it_draws() -> None:
    line = "x" * 394 + "\\u0000" + "x" * 100
    call = held("Bash", line, {"command": "c"})
    block = tool_block.layout(call, live=False)
    for needle in ("\\u000", "\\u005"):
        assert (drawn_count(block, needle) == 1) == bool(tool_block.find(call, block, needle))


# -- an Agent's text is drawn tab-expanded, as the viewer shows it ------------------


def test_an_agent_paragraph_and_description_are_drawn_tab_expanded() -> None:
    call = held("Agent", [text_block("a\tb")], {"description": "c\td", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.body) == ["a       b"]
    assert "c       d" in tb.texts(block.head)
    for needle in ("a       b", "c       d"):
        (hit,) = tool_block.find(call, block, needle)
        assert hit.shown and hit.row is not None
        assert needle in tb.texts(tool_block.viewer_rows(call))[hit.row]


# -- a match is placed by the case-folded lengths ------------------------------------


def test_a_match_after_a_character_that_folds_longer_is_on_the_piece_it_starts_in() -> None:
    call = held("mcp__srv__t", [text_block("ß" + "y" * 397 + "ab" + "c" * 10)])
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    assert tb.texts(tool_block.viewer_rows(call))[first].endswith("ab")
    assert tool_block.find(call, block, "b") == [tool_block.Hit(first, False)]
    assert tool_block.find(call, block, "bc") == [tool_block.Hit(first, False)]
    assert tool_block.find(call, block, "c") == [tool_block.Hit(second, False)] * 10


def test_an_argument_and_a_url_are_made_drawable_before_the_card_cuts_them() -> None:
    call = held("mcp__srv__t", [text_block("out")], {"q": "t" * 66 + "\\u0000"})
    block = tool_block.layout(call, live=False)
    assert f"q: {'t' * 66}\\u005…" in tb.texts(block.head)
    url = "https://h.example/" + "a" * 12 + "\\u0000" + "b" * 100
    call = held("WebFetch", "page", {"url": url, "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert "/" + "a" * 12 + "\\u005…" in "".join(tb.texts(block.head))


def test_a_needle_is_found_in_text_of_any_case_in_a_line_of_pieces() -> None:
    call = held("mcp__srv__t", [text_block("A" * 398 + "NeedLE" + "STRASSE ß")])
    block = tool_block.layout(call, live=False)
    first, second = piece_rows(call)
    assert tool_block.find(call, block, "needle") == [tool_block.Hit(first, False)]
    assert tool_block.find(call, block, "E SS") == [tool_block.Hit(second, False)]


# -- no tool's text raises the card ---------------------------------------------------

UNBALANCED = "http://[::1"


def test_a_url_urlsplit_cannot_read_is_one_link_row_of_the_whole_of_it() -> None:
    with pytest.raises(ValueError):
        urlsplit(UNBALANCED)
    call = held("WebFetch", "page", {"url": UNBALANCED, "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.head)[0] == UNBALANCED
    assert block.head[0][0][1] == "link" and block.head[0][1] == ("tip", "link", UNBALANCED)
    assert ("url", 0) in block.shown
    (hit,) = tool_block.find(call, block, "[::1")
    assert hit.shown and hit.row is not None


def test_a_search_result_holding_such_a_url_draws_it_and_counts_its_result() -> None:
    links = json.dumps([{"title": "t", "url": UNBALANCED}])
    call = held("WebSearch", f"Links: {links}", {"query": "q"})
    block = tool_block.layout(call, live=False)
    assert "1 result" in tb.caption(block)
    assert tb.texts(block.body) == ["t", UNBALANCED]
    assert tool_block.find(call, block, "[::1")


def test_a_redirect_naming_such_a_url_draws_it_as_the_server_gave_it() -> None:
    output = (
        "REDIRECT DETECTED: The URL redirects to a different host.\n\n"
        f"Redirect URL (from the server's Location header, unverified): {UNBALANCED}\n"
        "Status: 301"
    )
    call = held("WebFetch", output, {"url": "http://a.example/", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.body)[1] == UNBALANCED
    assert tool_block.find(call, block, "[::1")


def test_a_url_with_a_tab_in_its_host_is_drawn_as_written_and_found_there() -> None:
    url = "https://a.exa\tmple/p"
    call = held("WebFetch", "page", {"url": url, "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert tb.texts(block.head)[0] == url, "not the host with the tab dropped, then the path"
    assert tool_block.find(call, block, "examplee") == []
    (hit,) = tool_block.find(call, block, "mple/p")
    assert hit.shown, "and the row draws it"


@pytest.mark.parametrize(
    "url",
    [
        "http://[::1",
        "http://[",
        "https://a.exa\tmple/p",
        "https://a.example\n/p",
        "ftp://",
        "://x",
        "http://",
        "x",
        "",
        "http://\u2100.com/p",
        "http://a.example/" + "b" * 300,
    ],
)
def test_no_url_makes_a_card_raise_and_the_row_holds_the_url_it_drew(url: str) -> None:
    for call in (
        held("WebFetch", "page", {"url": url, "prompt": "p"}),
        held("WebSearch", "Links: " + json.dumps([{"title": "t", "url": url}]), {"query": "q"}),
    ):
        block = tool_block.layout(call, live=False)
        tool_block.find(call, block, "a")
        row = tb.texts(block.head)[0] if call.name == "WebFetch" else tb.texts(block.body)[1]
        if len(url) <= 80:
            assert row == drawable.text(url)


def test_a_url_with_an_upper_case_scheme_is_still_split_into_its_parts() -> None:
    call = held("WebFetch", "page", {"url": "HTTPS://Example.com/p?q=1", "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert [span[1] for span in block.head[0]] == ["dim", "link", "dim", "link"]
    assert tb.texts(block.head)[0].lower() == "https://example.com/p?q=1"


def test_a_urls_middle_is_cut_where_it_splits() -> None:
    url = "https://a.example/" + "b" * 200
    call = held("WebFetch", "page", {"url": url, "prompt": "p"})
    block = tool_block.layout(call, live=False)
    assert [span[1] for span in block.head[0]] == ["dim", "link", "dim", "link"]
    assert "…" in block.head[0][2][2] and ("url", 0) not in block.shown


@pytest.mark.parametrize(
    "links",
    [
        "[" * 100_000,
        '[{"a":' * 50_000,
        '{"a": 1}',
        "[1, null, [], {}]",
        '[{"title": null, "url": 5}, {"title": [1], "url": {"a": 1}}]',
        "[" + "9" * 5000 + "]",
    ],
    ids=["deep list", "deep objects", "an object", "not dicts", "odd values", "a huge int"],
)
def test_no_links_line_makes_a_search_card_raise(links: str) -> None:
    call = held("WebSearch", f"Links: {links}", {"query": "q"})
    block = tool_block.layout(call, live=False)
    tool_block.find(call, block, "a")
    assert any("result" in text for text in tb.caption(block))


def links_holding(depth: int) -> str:
    """
    A ``Links:`` line of one link, nested ``depth`` deep, the list and the link among them.
    """
    inner = "[" * (depth - 2) + "]" * (depth - 2)
    return 'Links: [{"title": "t", "url": "https://a.example/", "x": ' + inner + "}]"


@pytest.mark.parametrize(
    "depth, said",
    [
        (tool_block.NEST_LIMIT, "1 result"),
        (tool_block.NEST_LIMIT + 1, "0 results"),
        (2000, "0 results"),
    ],
    ids=["to the limit", "one past it", "past where json reads on 3.11"],
)
def test_a_links_line_nested_past_the_limit_is_no_links_on_every_interpreter(
    depth: int, said: str
) -> None:
    block = lay_deep(held("WebSearch", links_holding(depth), {"query": "q"}))
    assert said in tb.caption(block)


def test_a_count_too_long_to_read_is_not_a_count() -> None:
    digits = "9" * 5000
    grep = held("Grep", f"Found {digits} files\na\nb", {"pattern": "p"})
    block = tool_block.layout(grep, live=False)
    assert "2 files" in tb.caption(block) and "a" in tb.texts(block.body)
    for usage in (
        f"1 tool_uses: {digits} duration_ms: 3",
        f"1 tool_uses: 2 duration_ms: {digits}",
        "1 tool_uses: 2 duration_ms: " + "9" * 400,
    ):
        report = f"report\n<usage>subagent_tokens: {usage}</usage>"
        agent = held("Agent", report, {"description": "d", "prompt": "p"})
        block = tool_block.layout(agent, live=False)
        assert not any("tool uses" in text for text in tb.caption(block))
        assert tool_block.find(agent, block, "report")


def test_a_count_that_can_be_read_is_drawn() -> None:
    report = "report\n<usage>subagent_tokens: 1 tool_uses: 12 duration_ms: 3400</usage>"
    agent = held("Agent", report, {"description": "d", "prompt": "p"})
    assert "12 tool uses · 3 s" in tb.caption(tool_block.layout(agent, live=False))
    grep = held("Grep", "Found 2 files\na\nb", {"pattern": "p"})
    block = tool_block.layout(grep, live=False)
    assert (
        tb.texts(block.body) == ["a", "b"] and block.more == ""
    ), "the count line is the caption's"


# -- no input value makes a card raise ----------------------------------------------


@pytest.mark.parametrize("key, word", [("allowed_domains", "only"), ("blocked_domains", "not")])
@pytest.mark.parametrize(
    "value, said",
    [
        (["a.com", "b.org"], "a.com, b.org"),
        ("a.com", "a.com"),
        (True, "true"),
        (5, "5"),
        ([1, 2], "[1, 2]"),
        ({"a": 1}, '{"a": 1}'),
    ],
    ids=["strings", "a string", "true", "a number", "numbers", "an object"],
)
def test_a_domains_value_is_joined_only_as_a_list_of_strings(
    key: str, word: str, value: Any, said: str
) -> None:
    call = held("WebSearch", "Links: []", {"query": "q", key: value})
    block = tool_block.layout(call, live=False)
    assert f"{word} {said}" in tb.caption(block)
    tool_block.find(call, block, "a")


def read_caption(**args: Any) -> list[str]:
    call = held("Read", tb.numbered(2), {"file_path": "x", **args})
    block = tool_block.layout(call, live=False)
    tool_block.find(call, block, "9")
    tool_block.viewer_rows(call)
    return tb.caption(block)


def test_a_read_offset_and_limit_are_numbers_where_they_have_at_most_15_digits() -> None:
    assert "lines 2–10" in read_caption(offset=2, limit=9)
    assert "from line 7" in read_caption(offset=7)
    assert "first 3 lines" in read_caption(limit=3)
    wide = 10**14
    assert f"lines {wide}–{2 * wide - 1}" in read_caption(offset=wide, limit=wide)
    assert "whole file" in read_caption(offset="5", limit=None), "a string is not a line number"


@pytest.mark.parametrize(
    "offset, limit, said",
    [
        (2, int("9" * 4300), ["from line 2", "limit " + "9" * 4300]),
        (10**15, 3, ["first 3 lines", f"offset {10**15}"]),
        (True, False, ["offset true", "limit false"]),
        (-(10**15), None, [f"offset -{10**15}"]),
    ],
    ids=["a sum past the digit limit", "16 digits", "bools", "16 digits negative"],
)
def test_a_read_offset_or_limit_that_is_not_a_line_number_is_drawn_as_text(
    offset: Any, limit: Any, said: list[str]
) -> None:
    caption = read_caption(offset=offset, limit=limit)
    assert all(text in caption for text in said), caption
    assert not any(text.startswith("lines ") for text in caption), caption
    assert "whole file" not in caption


def test_a_read_offset_that_is_drawn_as_text_is_not_said_whole_by_the_caption() -> None:
    said = held("Read", tb.numbered(2), {"file_path": "x", "offset": 5})
    assert tool_block.layout(said, live=False).more == ""
    text = held("Read", tb.numbered(2), {"file_path": "x", "offset": 10**15})
    assert tool_block.layout(text, live=False).more == SHOW_ALL


def lay_deep(call: ToolEntry) -> tool_block.Layout:
    """``call`` laid out and searched with as many frames below it as a draw has."""

    def run() -> tool_block.Layout:
        block = tool_block.layout(call, live=False)
        tool_block.find(call, block, "x")
        tool_block.viewer_rows(call)
        return block

    block: tool_block.Layout = tb.at_depth(tb.DRAW_DEPTH, run)
    return block


def test_a_list_nested_as_deep_as_json_reads_makes_no_card_raise() -> None:
    deep = tb.deepest("[", "", "]")
    for name in tb.TOOLS:
        args = {"pattern": "p", "-A": deep, "pages": deep, "q": deep}
        lay_deep(ToolEntry("t1", name, args, (0, 1), ToolResult("x\nLinks: []", 0, False, 1, 2)))
    grep = ToolEntry("t1", "Grep", {"pattern": "p", "-A": deep}, (0, 1), None)
    assert "-A <list>" in tb.caption(lay_deep(grep)), "a value nested past the limit is its type"


def nested(depth: int, wrap: Any) -> Any:
    """
    ``1`` inside ``depth`` containers, each made by ``wrap`` of the one inside it.
    """
    value: Any = 1
    for _ in range(depth):
        value = wrap(value)
    return value


def mixed(value: Any) -> Any:
    """
    A list around ``value`` where it is a dict, and a dict around it otherwise.
    """
    return [value] if isinstance(value, dict) else {"k": value}


SHAPES = pytest.mark.parametrize(
    "wrap",
    [lambda v: [v], lambda v: {"k": v}, mixed],
    ids=["list", "dict", "list and dict"],
)


def viewer_value(call: ToolEntry, key: str) -> str:
    """
    ``key``'s value as the viewer's rows hold it, its pieces put back together.
    """
    rows = tb.texts(tool_block.viewer_rows(call))
    at = rows.index(f"{key}:") + 1
    pieces = []
    while at < len(rows) and rows[at].startswith("  "):
        pieces.append(rows[at][2:])
        at += 1
    return "".join(pieces)


@SHAPES
def test_a_value_nested_to_the_limit_is_its_text_and_one_past_it_its_type(wrap: Any) -> None:
    """
    The same on every interpreter: nothing here is deep enough for any supported
    one's ``repr`` or ``json.dumps`` to give up, so the limit is the card's own.
    """
    at = nested(tool_block.NEST_LIMIT, wrap)
    past = wrap(at)
    kind = type(past).__name__

    def grep(value: Any) -> ToolEntry:
        return ToolEntry("t1", "Grep", {"pattern": "p", "-A": value}, (0, 1), None)

    assert f"-A {repr(at)}" in tb.caption(lay_deep(grep(at)))
    assert f"-A <{kind}>" in tb.caption(lay_deep(grep(past)))
    assert viewer_value(grep(at), "-A") == json.dumps(at)
    assert viewer_value(grep(past), "-A") == f"<{kind}>"


def test_a_dict_key_is_counted_in_how_deep_a_value_nests() -> None:
    key = nested(tool_block.NEST_LIMIT - 1, lambda v: frozenset([v]))
    grep = ToolEntry("t1", "Grep", {"pattern": "p", "-A": {key: 1}}, (0, 1), None)
    assert f"-A {repr({key: 1})}" in tb.caption(lay_deep(grep))
    deeper = ToolEntry("t1", "Grep", {"pattern": "p", "-A": {frozenset([key]): 1}}, (0, 1), None)
    assert "-A <dict>" in tb.caption(lay_deep(deeper))


def test_a_value_that_holds_itself_is_its_type() -> None:
    held_in_itself: list[Any] = []
    held_in_itself.append(held_in_itself)
    grep = ToolEntry("t1", "Grep", {"pattern": "p", "-A": held_in_itself}, (0, 1), None)
    assert "-A <list>" in tb.caption(lay_deep(grep))
    assert viewer_value(grep, "-A") == "<list>"


class Counted(list[Any]):
    """
    A list that counts the walks made of it.
    """

    walks = 0

    def __iter__(self) -> Iterator[Any]:
        self.walks += 1
        return super().__iter__()


def test_a_value_that_holds_itself_twice_is_walked_once_a_level() -> None:
    """
    A walk that kept each container as often as the level above holds it would
    walk this one twice as often each level: a million times by the twentieth, and
    at ``NEST_LIMIT`` more often than any memory holds the levels for.
    """
    twice = Counted()
    twice.extend([twice, twice])
    assert tool_block._nests_past(twice, 20)
    assert twice.walks <= 20
    grep = ToolEntry("t1", "Grep", {"pattern": "p", "-A": twice}, (0, 1), None)
    assert "-A <Counted>" in tb.caption(lay_deep(grep))
    assert viewer_value(grep, "-A") == "<Counted>"


class Unwalkable(list[Any]):
    """
    A list that raises when it is walked, though its ``repr`` does not.
    """

    def __iter__(self) -> Iterator[Any]:
        raise RuntimeError("not walked")


class UnwalkableDict(dict[str, Any]):
    """
    A dict whose values raise when they are walked, though its ``repr`` does not.
    """

    def values(self) -> Any:
        raise RuntimeError("not walked")


@pytest.mark.parametrize("value", [Unwalkable([1]), UnwalkableDict(k=1)], ids=["list", "dict"])
def test_a_value_whose_walk_raises_is_its_type(value: Any) -> None:
    grep = ToolEntry("t1", "Grep", {"pattern": "p", "-A": value}, (0, 1), None)
    kind = type(value).__name__
    assert f"-A <{kind}>" in tb.caption(lay_deep(grep))
    assert viewer_value(grep, "-A") == f"<{kind}>"


def todo_of(content: Any, active_form: Any) -> ToolEntry:
    """
    A TodoWrite call of one pending item, whose two texts are these.
    """
    item = {"status": "pending", "content": content, "activeForm": active_form}
    return ToolEntry("t1", "TodoWrite", {"todos": [item]}, (0, 1), None)


@pytest.mark.parametrize(
    "depth, more",
    [(tool_block.NEST_LIMIT, ""), (tool_block.NEST_LIMIT + 1, SHOW_ALL)],
    ids=["to the limit", "one past it"],
)
def test_two_equal_todo_texts_are_one_text_only_to_the_limit(depth: int, more: str) -> None:
    """
    The two are separate lists, so ``==`` descends them and is not answered by
    identity. Nothing here is deep enough for any supported interpreter's ``==``
    to give up, so the limit is the card's own.
    """
    block = lay_deep(todo_of(nested(depth, lambda v: [v]), nested(depth, lambda v: [v])))
    assert block.more == more


def test_two_equal_todo_texts_nested_as_deep_as_json_reads_make_no_card_raise() -> None:
    block = lay_deep(todo_of(tb.deepest("[", "", "]"), tb.deepest("[", "", "]")))
    assert tb.texts(block.body) == ["[ ] <list>"]
    assert block.more == SHOW_ALL


@pytest.mark.parametrize(
    "status, text, mark", [("pending", "content", "[ ]"), ("in_progress", "activeForm", "[>]")]
)
@pytest.mark.parametrize(
    "depth, more",
    [(tool_block.NEST_LIMIT, ""), (tool_block.NEST_LIMIT + 1, SHOW_ALL)],
    ids=["to the limit", "one past it"],
)
def test_a_lone_todo_text_is_said_whole_only_to_the_limit(
    status: str, text: str, mark: str, depth: int, more: str
) -> None:
    """
    An item with only the text its row draws is said whole by the row while that
    text is drawn as itself; one past the limit the row draws its type, so the
    card offers the viewer.
    """
    item = {"status": status, text: nested(depth, lambda v: [v])}
    block = lay_deep(ToolEntry("t1", "TodoWrite", {"todos": [item]}, (0, 1), None))
    [row] = tb.texts(block.body)
    assert (row == f"{mark} <list>") == (depth > tool_block.NEST_LIMIT)
    assert block.more == more
