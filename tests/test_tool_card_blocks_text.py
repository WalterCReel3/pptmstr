"""
A tool block's viewer shows a result that is a list of content blocks as its text,
not as the ``repr`` that holds it, with the card's one ``raw`` link where the
text leaves something of the ``repr`` out (tool-cards item 1).

Every entry is written as the driver writes one, through
``Transcript.append_tool_call`` and ``append_tool_result``.
"""

from __future__ import annotations

import ast
import re
from typing import Any

import pytest

from pptmstr.transcript import SegmentKind, ToolEntry, Transcript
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


@pytest.mark.parametrize("printed", ["[{[1]: 2}]", "[{1: " + "[" * 1000 + "]" * 1000 + "}]"])
def test_a_command_that_prints_what_no_literal_reads_is_shown_as_it_printed_it(
    printed: str,
) -> None:
    call = tb.entry("Bash", {"command": "python -c ..."}, printed)
    tool_block.layout(call, live=False)
    assert "".join(result_rows(tool_block.viewer_rows(call))) == printed
    assert not tool_block.has_raw(call)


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


@pytest.mark.parametrize("name", ["Bash", "Grep", "tool"])
def test_a_literal_tools_output_that_is_a_list_with_an_image_is_read_as_blocks(name: str) -> None:
    call = tb.entry(name, {}, repr([text_block("hello"), IMAGE]))
    assert call.result is not None
    rows = tb.texts(tool_block.viewer_rows(call))
    assert rows[1] == "  2 content blocks:" and rows[-1] == "hello"
    assert tool_block.layout(call, live=False).raw
    raw = tool_block.viewer_rows(call, raw=True)
    assert "".join(result_rows(raw)) == call.result.output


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

    def __init__(self, im: Any, monkeypatch: pytest.MonkeyPatch, call: ToolEntry) -> None:
        transcript = Transcript()
        transcript.append(SegmentKind.OUTPUT, "Looking.\n")
        transcript.append_tool_call("t1", call.name, dict(call.input or {}))
        assert call.result is not None
        transcript.append_tool_result("t1", call.name, call.result.output, is_error=False)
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
            return real_draw(block, **given)

        monkeypatch.setattr(widgets, "link", link)
        monkeypatch.setattr(tool_block, "draw", draw)

    def frame(self, *press: str) -> None:
        self.press = set(press)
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
    """Expand the one card, then press what is given in the frame after."""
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
    lines = [f"line {n}" for n in range(10)]
    call = held("mcp__srv__t", [text_block("\n".join(lines))])
    pane = Pane(imgui, monkeypatch, call)
    pane.frame()
    find_in(pane, "line 1")
    assert pane.state.find.count == 1
    mark = pane.draws[-1]["mark"]
    assert not pane.draws[-1]["expanded"] and mark is not None and mark.row is None
    pane.frame(f"{pane.draws[-1]['block'].more}##more")
    pane.frame()
    assert pane.draws[-1]["expanded"]
    mark = pane.draws[-1]["mark"]
    assert mark is not None and mark.row is not None
    assert tb.texts(pane.draws[-1]["viewer"]())[mark.row] == "line 1"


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
        ("Bash", [IMAGE], "base64"),
    ],
    ids=["read png", "image only", "empty text and image", "tool reference", "agent", "bash image"],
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

    monkeypatch.setattr(ast, "literal_eval", counting)
    call = held("mcp__srv__t", [text_block("once only\nsecond"), IMAGE], {"q": "x"})
    block = tool_block.layout(call, live=False)
    tool_block.viewer_rows(call)
    tool_block.viewer_rows(call, raw=True)
    for needle in ("o", "on", "once", "base64", "zzz"):
        tool_block.find(call, block, needle)
    tool_block.layout(call, live=False)
    assert len(read) == 1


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
