"""
The session log's tool blocks: each tool's layout and state as the proofs settle
them (planning/2026-10-15-tool-block-variants.md, "Per-tool proofs"), the viewer
that makes every byte of an entry reachable, the theme's terminal colours, and the
blocks in the pane -- where each is drawn, on both line paths, expanded and not.

Every entry is written as the driver writes one, through
``Transcript.append_tool_call`` and ``append_tool_result``.
"""

from __future__ import annotations

import functools
import json
import sys
from collections.abc import Callable, Iterator, Mapping
from typing import Any, cast

import pytest

from pptmstr import drawable, theme
from pptmstr.intents import AgentSpawned, StateChanged
from pptmstr.model import AgentState, NodeId, Snapshot
from pptmstr.store import Store
from pptmstr.theme import contrast_ratio, relative_luminance
from pptmstr.transcript import OUTPUT_CAP, SegmentKind, ToolEntry, ToolResult, Transcript
from pptmstr.ui import tool_block, transcript_pane, typeset, widgets
from pptmstr.ui.tool_block import LINE_CUT, SHOW_ALL, State
from pptmstr.ui.transcript_pane import NodeTranscript, RenderMode, TranscriptState
from tests import test_typeset_views as rig

LOW = json.loads('"\\udc80"')
NUL = "\x00"
ODD = f"a{NUL}b{LOW}c"


@pytest.fixture(autouse=True)
def seam_off_unless_asked(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The seam off for every test that did not ask for it, as the pane's tests do."""
    if "seam" not in request.fixturenames:
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)


def entry(
    name: str,
    args: dict[str, Any],
    output: object = None,
    *,
    error: bool = False,
    answered: bool = True,
) -> ToolEntry:
    """One call, and its result unless ``answered`` is false, as the driver writes them."""
    transcript = Transcript()
    transcript.append_tool_call("t1", name, args)
    if answered:
        transcript.append_tool_result("t1", name, output, is_error=error)
    found = transcript.tool_entry("t1")
    assert found is not None
    return found


def texts(rows: tuple[tool_block.Row, ...]) -> list[str]:
    return ["".join(span[2] for span in row if span[0] != "tip") for row in rows]


def row_at(rows: list[str], hit: tool_block.Hit) -> str:
    """
    The viewer row ``hit`` is in.
    """
    assert hit.row is not None
    return rows[hit.row]


def caption(block: tool_block.Layout) -> list[str]:
    return [span[2] for span in block.caption]


def numbered(count: int) -> str:
    """A Read result as the CLI writes one: ``cat -n``."""
    return "".join(f"{n:>6}\tline {n}\n" for n in range(1, count + 1))


# -- the state ----------------------------------------------------------------------


def test_a_call_with_no_result_is_running_only_while_its_turn_is() -> None:
    call = entry("Bash", {"command": "sleep 9"}, answered=False)
    assert tool_block.state_of(call, live=True) is State.RUNNING
    assert tool_block.state_of(call, live=False) is State.NO_RESULT
    assert tool_block.state_of(entry("Bash", {"command": "ls"}, "a"), live=True) is State.DONE
    failed = entry("Bash", {"command": "ls"}, "no", error=True)
    assert tool_block.state_of(failed, live=False) is State.ERROR


@pytest.mark.parametrize(
    ("live", "badge", "ink"),
    [(True, "running", "accent"), (False, "no result · turn ended", "dim")],
)
def test_the_badge_says_running_or_no_result_and_draws_only_what_was_asked(
    live: bool, badge: str, ink: str
) -> None:
    block = tool_block.layout(entry("Bash", {"command": "make"}, answered=False), live)
    assert block.caption[-1] == ("caption", ink, badge)
    assert texts(block.head) == ["$ make"] and block.body == () and block.more == ""


# -- each tool, as the proofs draw it -------------------------------------------------


def test_bash_is_the_terminal_and_keeps_the_last_lines() -> None:
    output = "".join(f"out {n}\n" for n in range(40))
    block = tool_block.layout(
        entry(
            "Bash",
            {"command": "pytest -q", "description": "run the tests", "timeout": 120000},
            output,
        ),
        live=False,
    )
    assert block.tool == "Bash" and block.state is State.DONE
    assert caption(block) == ["run the tests", "timeout 2 min", "done"]
    assert "accent" not in [span[1] for span in block.caption], "Bash has no tool word"
    assert texts(block.head) == ["$ pytest -q"]
    assert texts(block.body) == [f"out {n}" for n in range(34, 40)]
    assert block.more == "34 earlier lines" and block.tail


def test_a_failed_command_says_its_exit_code_and_drops_that_line() -> None:
    block = tool_block.layout(
        entry("Bash", {"command": "false"}, "Exit code 2\nboom", error=True), live=False
    )
    assert block.state is State.ERROR and block.caption[-1] == ("caption", "danger", "exit 2")
    assert texts(block.body) == ["boom"]


def test_a_long_command_shows_three_lines_and_says_how_many_more() -> None:
    command = "\n".join(f"step {n}" for n in range(5))
    block = tool_block.layout(entry("Bash", {"command": command}, "ok"), live=False)
    assert texts(block.head) == ["$ step 0", "  step 1", "  step 2", "  … 2 more lines"]
    assert block.more == SHOW_ALL, "what the head left out is in the viewer"


def test_read_is_a_numbered_excerpt_from_the_top() -> None:
    block = tool_block.layout(
        entry("Read", {"file_path": "/a.py", "offset": 1, "limit": 20}, numbered(20)), live=False
    )
    assert caption(block)[:3] == ["read", "lines 1–20", "20 lines"]
    assert texts(block.head) == ["/a.py"]
    assert texts(block.body)[0] == "   1 line 1" and len(block.body) == 6
    assert block.more == "14 more lines" and not block.tail


def test_edit_is_a_diff_in_the_diff_inks() -> None:
    block = tool_block.layout(
        entry(
            "Edit",
            {"file_path": "/a.py", "old_string": "a\nb\nc", "new_string": "a\nB\nc"},
            "The file /a.py has been updated successfully.",
        ),
        live=False,
    )
    assert caption(block)[:3] == ["edit", "+1", "−1"]
    inks = [row[0][1] for row in block.body]
    assert texts(block.body) == [" a", "-b", "+B", " c"] and inks == ["ctx", "del", "add", "ctx"]
    assert "updated" not in " ".join(texts(block.body)), "the result adds nothing to the diff"


def test_write_is_a_preview_marked_new_or_overwritten() -> None:
    content = "".join(f"row {n}\n" for n in range(9))
    made = tool_block.layout(
        entry(
            "Write",
            {"file_path": "/n.py", "content": content},
            "File created successfully at: /n.py",
        ),
        live=False,
    )
    assert ("caption", "add", "new file") in made.caption
    assert texts(made.body)[0] == "+ row 0" and len(made.body) == 5
    assert made.more == "4 more lines in the file"
    over = tool_block.layout(
        entry(
            "Write",
            {"file_path": "/n.py", "content": "x"},
            "The file /n.py has been updated successfully.",
        ),
        live=False,
    )
    assert ("caption", "warn", "overwrote") in over.caption


def test_grep_in_content_mode_puts_each_location_in_accent_and_counts_the_lines() -> None:
    output = "".join(f"src/a.py:{n}:hit {n}\n" for n in range(1, 9))
    block = tool_block.layout(
        entry("Grep", {"pattern": "hit", "output_mode": "content", "-n": True}, output), live=False
    )
    assert texts(block.head) == ["/hit/"]
    assert ("caption", "text", "8 lines") in block.caption
    assert block.body[0][0] == ("mono", "accent", "src/a.py:1")
    assert block.more == "2 more matches"


def test_glob_says_no_matches_in_warn() -> None:
    block = tool_block.layout(entry("Glob", {"pattern": "*.zz"}, "No files found"), live=False)
    assert ("caption", "warn", "no matches") in block.caption and block.body == ()


def test_webfetch_constructs_the_url_and_a_cross_host_redirect_is_named_unverified() -> None:
    url = "https://example.com/" + "p" * 80 + "?q=1"
    done = tool_block.layout(
        entry("WebFetch", {"url": url, "prompt": "what?"}, "One.\nTwo."), live=False
    )
    row = done.head[0]
    assert row[1] == ("mono", "link", "example.com")
    assert "…" in row[2][2] and row[2][2].endswith("?q=1"), "the host and the end are kept"
    assert row[3] == ("tip", "link", url), "the whole url is the tooltip"
    assert texts(done.body) == ["One.", "Two."]
    redirected = tool_block.layout(
        entry(
            "WebFetch",
            {"url": "https://a.example/x", "prompt": "p"},
            "REDIRECT DETECTED: away\n\nRedirect URL (from the server's Location header —"
            " server-supplied, not verified): https://b.example/y\n",
        ),
        live=False,
    )
    assert redirected.caption[-1][2] == "redirect · not fetched"
    assert redirected.body[1][1] == ("mono", "link", "b.example")


def test_websearch_lists_titles_over_urls() -> None:
    links = [{"title": f"T{n}", "url": f"https://s{n}.example/"} for n in range(6)]
    output = f'Web search results for query: "q"\n\nLinks: {json.dumps(links)}\n'
    block = tool_block.layout(entry("WebSearch", {"query": "q"}, output), live=False)
    assert ("caption", "text", "6 results") in block.caption
    assert texts(block.head) == ["“q”"]
    assert texts(block.body)[:2] == ["T0", "https://s0.example/"] and len(block.body) == 8
    assert block.more == "2 more results"


def test_an_agent_shows_its_description_its_prompt_collapsed_and_its_run_in_the_caption() -> None:
    report = [
        {"type": "text", "text": "Found it.\nLine two.\nLine three.\nLine four."},
        {
            "type": "text",
            "text": "agentId: x <usage>subagent_tokens: 9 tool_uses: 4 duration_ms: 12000</usage>",
        },
    ]
    block = tool_block.layout(
        entry(
            "Agent",
            {"description": "find it", "prompt": "look\nhard", "subagent_type": "explore"},
            report,
        ),
        live=False,
    )
    assert caption(block)[:3] == ["agent", "explore", "4 tool uses · 12 s"]
    assert texts(block.head)[0] == "find it"
    assert "2 lines of prompt" in texts(block.head)[1]
    assert texts(block.body) == ["Found it.", "Line two.", "Line three."]
    assert block.more == "1 more line of its report"


def test_todowrite_is_a_checklist() -> None:
    todos = [
        {"content": "a", "status": "completed", "activeForm": "doing a"},
        {"content": "b", "status": "in_progress", "activeForm": "doing b"},
        {"content": "c", "status": "pending", "activeForm": "doing c"},
    ]
    block = tool_block.layout(
        entry("TodoWrite", {"todos": todos}, "Todos have been modified"), live=False
    )
    assert caption(block)[:2] == ["todos", "1 done · 1 doing · 1 to do"]
    assert texts(block.body) == ["[x] a", "[>] doing b", "[ ] c"]


def test_notebookedit_shows_its_source_as_added() -> None:
    block = tool_block.layout(
        entry(
            "NotebookEdit",
            {"notebook_path": "/n.ipynb", "cell_id": "c1", "new_source": "x = 1"},
            "Updated cell",
        ),
        live=False,
    )
    assert caption(block)[:2] == ["notebook", "replace cell c1"]
    assert block.body == ((("mono", "add", "x = 1"),),)


def test_an_mcp_call_names_its_server_and_reads_its_text_blocks_back() -> None:
    block = tool_block.layout(
        entry(
            "mcp__pptmstr__post_concern",
            {"to": "lead", "subject": "s"},
            [{"type": "text", "text": "sent\nto lead"}],
        ),
        live=False,
    )
    assert caption(block)[0] == "mcp · pptmstr"
    assert texts(block.head) == ["post_concern", "to: lead", "subject: s"]
    assert texts(block.body) == ["sent", "to lead"]


def test_a_tool_with_no_block_of_its_own_says_so_in_warn() -> None:
    block = tool_block.layout(entry("Skill", {"skill": "x"}, "done"), live=False)
    assert block.caption[0] == ("caption", "warn", "Skill")
    assert texts(block.head) == ["skill: x"] and texts(block.body) == ["done"]


# -- nothing out of reach, nothing raw ---------------------------------------------


def test_a_line_past_the_cut_is_cut_and_the_whole_is_behind_the_affordance() -> None:
    block = tool_block.layout(entry("Bash", {"command": "cat"}, "x" * 1000), live=False)
    assert len(texts(block.body)[0]) == LINE_CUT and texts(block.body)[0].endswith("…")
    assert block.more == SHOW_ALL


def test_output_dropped_at_the_cap_is_said_on_the_affordance() -> None:
    block = tool_block.layout(
        entry("Bash", {"command": "cat"}, "y" * (OUTPUT_CAP + 10)), live=False
    )
    assert block.more.endswith("· 10 B past the 1 MiB cap")


def test_a_block_with_nothing_left_out_has_no_affordance() -> None:
    assert tool_block.layout(entry("Bash", {"command": "ls"}, "a\nb"), live=False).more == ""


TOOLS = (
    "Bash",
    "Read",
    "Edit",
    "Write",
    "Grep",
    "Glob",
    "WebFetch",
    "WebSearch",
    "Agent",
    "TodoWrite",
    "NotebookEdit",
    "mcp__srv__tool",
    f"Frob{ODD}",
)


def odd_args(name: str) -> dict[str, Any]:
    """Every field a tool's block reads, each holding a NUL and a lone surrogate."""
    text = f"{ODD}\n{ODD}"
    return {
        "command": text,
        "description": ODD,
        "file_path": ODD,
        "old_string": text,
        "new_string": f"{text}!",
        "content": text,
        "pattern": ODD,
        "path": ODD,
        "url": f"https://h/{ODD}",
        "prompt": text,
        "query": ODD,
        "todos": [
            {"content": ODD, "status": s, "activeForm": ODD}
            for s in ("completed", "in_progress", "pending")
        ],
        "notebook_path": ODD,
        "new_source": text,
        f"k{ODD}": ODD,
    }


@pytest.mark.parametrize("name", TOOLS)
@pytest.mark.parametrize("failed", [False, True], ids=["done", "error"])
def test_every_string_a_block_draws_is_drawable(name: str, failed: bool) -> None:
    output = "\n".join([ODD] * 12) + "\nLinks: " + json.dumps([{"title": ODD, "url": ODD}])
    held = entry(name, odd_args(name), output, error=failed)
    block = tool_block.layout(held, live=False)
    drawn = [*tool_block.strings(block), *(s[2] for r in tool_block.viewer_rows(held) for s in r)]
    assert all(not drawable.undrawable(s) for s in drawn), [
        s for s in drawn if drawable.undrawable(s)
    ]
    assert any(drawable.text(ODD) in s for s in drawn), "and the odd text is drawn, written out"


class EveryFieldOdd(Mapping[str, Any]):
    """
    Arguments that hold ``value`` under every key a layout asks for, whatever the
    key: a field a block reads is odd whether or not a test thought to name it.
    Iterated, it is the keys asked for so far and one no tool reads.
    """

    def __init__(self, value: Any) -> None:
        self.value = value
        self.asked: list[str] = [f"k{ODD}"]

    def __getitem__(self, key: str) -> Any:
        if key not in self.asked:
            self.asked.append(key)
        return self.value

    def __contains__(self, key: object) -> bool:
        return True

    def __iter__(self) -> Iterator[str]:
        return iter(list(self.asked))

    def __len__(self) -> int:
        return len(self.asked)


DRAW_DEPTH = 60
"""The frames a draw has on the stack when it lays a block out, at the least."""


def at_depth(frames: int, call: Callable[[], Any]) -> Any:
    """``call``'s result, called with ``frames`` more frames on the stack."""
    return call() if frames == 0 else at_depth(frames - 1, call)


def deepest(opening: str, middle: str, closing: str) -> Any:
    """
    The value ``json.loads`` makes of ``opening * n + middle + closing * n`` for the
    largest ``n`` up to the recursion limit that it accepts where it is called. On
    3.11, whose ``json`` counts against that limit, it is the deepest nesting a tool
    input can have; a layout called from here has a few frames fewer to spare than
    the ``json.loads`` that made it. 3.12 and later read deeper, and here stop at
    the limit. Either is far past ``tool_block.NEST_LIMIT``.
    """
    n = sys.getrecursionlimit()
    while True:
        try:
            return json.loads(opening * n + middle + closing * n)
        except RecursionError:
            n -= 1


@pytest.mark.parametrize("name", TOOLS)
@pytest.mark.parametrize("failed", [False, True], ids=["done", "error"])
@pytest.mark.parametrize(
    "value",
    [
        ODD,
        [ODD, ODD],
        {ODD: ODD},
        True,
        5,
        functools.partial(deepest, "[", "", "]"),
        functools.partial(deepest, '{"a":', "1", "}"),
    ],
    ids=["str", "list", "dict", "bool", "int", "deep list", "deep dict"],
)
def test_every_field_a_block_reads_is_drawn_drawable_named_or_not(
    name: str, failed: bool, value: Any
) -> None:
    """
    Every input value is walked, not a list of the fields known today: the
    arguments answer every key with odd text, so a field a layout reads and draws
    raw is caught however new it is.
    """
    args = EveryFieldOdd(value() if callable(value) else value)
    output = f"{ODD}\n{ODD}"
    held = ToolEntry("t1", name, args, (0, 1), ToolResult(output, 0, failed, 1, 2))
    for live in (False, True):
        block = at_depth(DRAW_DEPTH, functools.partial(tool_block.layout, held, live))
        drawn = [
            *tool_block.strings(block),
            *(s[2] for r in at_depth(DRAW_DEPTH, lambda: tool_block.viewer_rows(held)) for s in r),
        ]
        assert [s for s in drawn if drawable.undrawable(s)] == [], args.asked
    assert len(args.asked) > 1 or name.startswith("mcp__") or name.startswith("Frob"), args.asked


def output_back(rows: tuple[tool_block.Row, ...]) -> str:
    """The output as the viewer's rows hold it, put back together."""
    at = next(n for n, row in enumerate(rows) if row[0][2].startswith("output · "))
    pieces = [row[0][2] for row in rows[at + 1 :]]
    return "".join(pieces)


def test_the_viewer_holds_every_character_of_the_output_and_no_row_is_too_long() -> None:
    output = "short\n" + "w" * (LINE_CUT * 3 + 7) + f"\n{ODD}\n"
    held = entry("Bash", {"command": "cat"}, output)
    rows = tool_block.viewer_rows(held)
    assert all(len(span[2]) <= LINE_CUT + 2 for row in rows for span in row)
    # Every line's pieces in order are the line, made drawable whole.
    assert output_back(rows) == "short" + "w" * (LINE_CUT * 3 + 7) + drawable.text(ODD)
    assert texts(rows)[:2] == ["command:", "  cat"]


def test_a_result_of_a_mebibyte_on_one_line_is_rows_the_clipper_can_skip() -> None:
    held = entry("Bash", {"command": "cat"}, "z" * OUTPUT_CAP)
    rows = tool_block.viewer_rows(held)
    output = [row for row in rows if row[0][2].startswith("z")]
    assert len(output) == -(-OUTPUT_CAP // LINE_CUT)
    assert sum(len(row[0][2]) for row in output) == OUTPUT_CAP


def test_the_viewer_says_what_the_cap_dropped_and_that_a_call_was_not_seen() -> None:
    transcript = Transcript()
    transcript.append_tool_result("t9", "tool", "v" * (OUTPUT_CAP + 5), is_error=False)
    orphan = transcript.tool_entry("t9")
    assert orphan is not None
    said = texts(tool_block.viewer_rows(orphan))
    assert said[0] == "(the call is not in this transcript)"
    assert said[1].endswith("5 B past the 1 MiB cap were not kept")


# -- the theme's terminal ------------------------------------------------------------

PALETTES = tuple(theme.THEMES.values())
IDS = [p.name for p in PALETTES]
ROLES = ("accent", "warn", "danger", "ok", "diff_add", "diff_remove", "diff_context")


def _mixed8(base: theme.Color, over: theme.Color, alpha: float) -> int:
    v = theme.mixed(base, over, alpha)
    r, g, b = (round(c * 255.0) for c in (v.x, v.y, v.z))
    return theme.col((r << 16) | (g << 8) | b).u32


@pytest.mark.parametrize("palette", PALETTES, ids=IDS)
def test_the_ground_is_the_themes_derived_from_its_pane(palette: theme.Palette) -> None:
    lum = relative_luminance(palette.bg)
    black, white = theme.col(0x000000), theme.col(0xFFFFFF)
    if lum < 0.001:
        expected, outline = _mixed8(palette.bg, palette.text, 0.10), True
    elif lum < 0.05:
        expected, outline = _mixed8(palette.bg, black, 0.60), False
    elif lum < 0.5:
        expected, outline = _mixed8(palette.bg, white, 0.20), False
    else:
        expected, outline = _mixed8(palette.bg, palette.text, 0.06), False
    assert palette.terminal_bg.u32 == expected
    assert palette.terminal_outline is outline
    assert palette.terminal_bg.u32 != theme.col(0x0B0B0C).u32, "never the fixed near-black"
    assert (palette.terminal_text.u32, palette.terminal_dim.u32) == (
        palette.text.u32,
        theme.terminal_ink(palette.text_dim, palette).u32,
    )
    assert 1.05 <= contrast_ratio(palette.terminal_bg, palette.bg), "a step off the pane"


@pytest.mark.parametrize("palette", PALETTES, ids=IDS)
def test_every_ink_a_block_draws_text_in_reads_at_aa_on_its_ground(palette: theme.Palette) -> None:
    ground = palette.terminal_bg
    assert contrast_ratio(palette.terminal_text, ground) >= theme.TERMINAL_FLOOR
    assert contrast_ratio(palette.terminal_dim, ground) >= theme.TERMINAL_FLOOR
    for role in ROLES:
        ink = theme.terminal_ink(getattr(palette, role), palette)
        assert contrast_ratio(ink, ground) >= theme.TERMINAL_FLOOR, role


def test_an_ink_that_reads_is_kept_and_one_that_does_not_is_moved_the_least_way() -> None:
    dark = theme.DARK
    assert theme.terminal_ink(dark.accent, dark).u32 == dark.accent.u32
    kitty = theme.KITTY
    moved = theme.terminal_ink(kitty.accent, kitty)
    assert moved.u32 != kitty.accent.u32 and moved.u32 != kitty.terminal_text.u32
    assert contrast_ratio(moved, kitty.terminal_bg) >= theme.TERMINAL_FLOOR


# -- the pane: which run draws which block ---------------------------------------------

ROOT: NodeId = ("s1", None)


def calls(*pairs: tuple[str, str]) -> Transcript:
    """
    Prose, then each ``(id, output)`` called and answered in turn as the driver does,
    the call line in one run and the result line in the next.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Looking.\n")
    for tool_use_id, output in pairs:
        transcript.append_tool_call(tool_use_id, "Bash", {"command": f"echo {tool_use_id}"})
        transcript.append_tool_result(tool_use_id, "Bash", output, is_error=False)
    transcript.append(SegmentKind.OUTPUT, "Done.\n")
    return transcript


def synced(transcript: Transcript) -> NodeTranscript:
    cache = NodeTranscript()
    cache.sync(transcript, transcript.published_length)
    return cache


def blocks_for(
    transcript: Transcript,
    cache: NodeTranscript,
    *,
    in_turn: bool = False,
    pinned: int | None = None,
) -> transcript_pane._Blocks:
    return transcript_pane._Blocks(
        TranscriptState(),
        ROOT,
        transcript,
        cache,
        transcript.published_length if pinned is None else pinned,
        in_turn,
        16.0,
    )


def runs_of(cache: NodeTranscript, kind: SegmentKind) -> list[int]:
    return [n for n, start in enumerate(cache.run_starts) if cache.lines[start].kind is kind]


def test_a_tool_runs_span_and_whether_it_holds_an_entry_are_kept_with_its_lines() -> None:
    transcript = calls(("a", "one"))
    transcript.append(SegmentKind.TOOL_RESULT, "a line a writer appended by hand\n")
    cache = synced(transcript)
    (call,) = runs_of(cache, SegmentKind.TOOL_CALL)
    results = runs_of(cache, SegmentKind.TOOL_RESULT)
    assert cache.hosted == {call, results[0]}, "the hand-written line holds no entry"
    held = transcript.tool_entry("a")
    assert held is not None and held.call is not None and held.result is not None
    assert cache.run_spans[call] == list(held.call)
    assert cache.run_spans[results[0]] == [held.result.start, held.result.end]
    spans = [tuple(span) for span in cache.run_spans]
    assert spans == sorted(spans) and spans[0][0] == 0
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:], strict=False)), "contiguous"


def test_a_block_is_drawn_at_its_call_and_its_result_line_draws_nothing() -> None:
    transcript = calls(("a", "one"))
    cache = synced(transcript)
    blocks = blocks_for(transcript, cache)
    (call,) = runs_of(cache, SegmentKind.TOOL_CALL)
    (result,) = runs_of(cache, SegmentKind.TOOL_RESULT)
    start, end = cache.run_spans[call]
    pieces = blocks._pieces(start, end)
    assert [(entry.tool_use_id, entry.result is not None) for _, entry, _ in pieces if entry] == [
        ("a", True)
    ]
    assert blocks._pieces(*cache.run_spans[result]) == []


def test_a_result_whose_call_is_above_the_pane_or_unseen_is_drawn_at_its_line() -> None:
    transcript = calls(("a", "one"))
    transcript.append_tool_result("ghost", "tool", "from nowhere", is_error=True)
    cache = synced(transcript)
    blocks = blocks_for(transcript, cache)
    result, orphan = (
        runs_of(cache, SegmentKind.TOOL_RESULT)[0],
        runs_of(cache, SegmentKind.ERROR)[0],
    )
    (piece,) = blocks._pieces(*cache.run_spans[orphan])
    assert piece[1] is not None and piece[1].tool_use_id == "ghost"
    assert blocks._pieces(*cache.run_spans[result]) == []
    blocks.floor = cache.run_spans[result][0]
    (above,) = blocks._pieces(*cache.run_spans[result])
    assert above[1] is not None and above[1].tool_use_id == "a", "its call is above the floor"


def test_bytes_of_a_tool_run_no_entry_holds_are_drawn_as_they_are() -> None:
    transcript = Transcript()
    transcript.append_tool_call("a", "Bash", {"command": "x"})
    transcript.append_tool_result("a", "Bash", "one", is_error=False)
    transcript.append(SegmentKind.TOOL_RESULT, "appended by hand\n")
    cache = synced(transcript)
    blocks = blocks_for(transcript, cache)
    (result,) = runs_of(cache, SegmentKind.TOOL_RESULT)
    assert blocks._pieces(*cache.run_spans[result]) == [
        (cache.run_spans[result][0] + len("Bash -> one\n"), None, "appended by hand")
    ]


def test_a_result_past_the_frames_pinned_length_has_not_arrived() -> None:
    transcript = Transcript()
    transcript.append_tool_call("a", "Bash", {"command": "x"})
    pinned = transcript.published_length
    transcript.append_tool_result("a", "Bash", "late", is_error=False)
    cache = NodeTranscript()
    cache.sync(transcript, pinned)
    blocks = blocks_for(transcript, cache, pinned=pinned)
    (piece,) = blocks._pieces(*cache.run_spans[0])
    assert piece[1] is not None and piece[1].result is None


# -- the pane, drawn -----------------------------------------------------------------


def session(transcript: Transcript, state: AgentState = AgentState.AWAITING_INPUT) -> Snapshot:
    store = Store()
    store.apply(
        AgentSpawned(
            node_id=ROOT,
            parent=None,
            task="t",
            model="claude-sonnet-5",
            started_at=0.0,
            cwd="/x",
            transcript=transcript,
        )
    )
    if state is not AgentState.SPAWNING:
        store.apply(StateChanged(ROOT, state, ""), now=1.0)
    return store.snapshot()


@pytest.fixture
def drawn_blocks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[tool_block.Layout, bool, float]]:
    """Every block drawn: its layout, whether expanded, and how wide it was drawn."""
    seen: list[tuple[tool_block.Layout, bool, float]] = []
    real = tool_block.draw

    def spy(block: tool_block.Layout, **given: Any) -> bool:
        from imgui_bundle import imgui

        room = imgui.get_content_region_avail().x
        pressed = real(block, **given)
        width = imgui.get_item_rect_size().x
        assert width == room, "a block is as wide as the room it is given"
        seen.append((block, bool(given.get("expanded")), width))
        return pressed

    monkeypatch.setattr(tool_block, "draw", spy)
    return seen


def frames(im: Any, snap: Snapshot, state: TranscriptState, count: int = 3) -> None:
    for _ in range(count):
        rig.frame(im, lambda: transcript_pane.draw(snap, state, ROOT))


def wrapped_said(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every line the log drew as wrapped text."""
    from imgui_bundle import imgui

    said: list[str] = []
    real = imgui.text_wrapped

    def spy(text: str) -> None:
        said.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_wrapped", spy)
    return said


def test_without_the_library_each_call_is_one_block_and_its_lines_are_not_drawn(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, drawn_blocks: list[Any]
) -> None:
    transcript = calls(("a", "one"), ("b", "two"))
    said = wrapped_said(monkeypatch)
    frames(imgui, session(transcript), TranscriptState())
    per_frame = len(drawn_blocks) // 3
    assert [b.head[0][0][2] for b, _, _ in drawn_blocks[:per_frame]] == ["$ echo a", "$ echo b"]
    assert all(b.state is State.DONE for b, _, _ in drawn_blocks)
    assert "Looking." in said and "Done." in said
    assert not [s for s in said if "Bash" in s], "no call or result line is drawn as itself"


def test_with_the_library_the_blocks_fall_between_the_runs_it_sets(
    seam: Any, drawn_blocks: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = calls(("a", "one"), ("b", "two"))
    tops: list[float] = []
    real = tool_block.draw

    def at(block: tool_block.Layout, **given: Any) -> bool:
        tops.append(seam.get_cursor_screen_pos().y)
        return real(block, **given)

    monkeypatch.setattr(tool_block, "draw", at)
    state = TranscriptState(mode=RenderMode.TYPESET)
    frames(seam, session(transcript), state)
    assert len(tops) % 2 == 0 and len(tops) >= 2
    first, second = tops[-2:]
    assert first < second
    feed = state.feeds[ROOT]
    texts_set = [text for g in feed.generations for text in feed.views.texts(g.key)]
    assert "Looking." in texts_set[0], "the prose above is the library's"


def test_a_call_whose_turn_is_on_is_running_and_one_from_before_the_last_prompt_is_not(
    imgui: Any, drawn_blocks: list[Any]
) -> None:
    transcript = Transcript()
    transcript.append_tool_call("old", "Bash", {"command": "old"})
    transcript.append(SegmentKind.SYSTEM, "> again\n")
    transcript.append_tool_call("new", "Bash", {"command": "new"})
    frames(imgui, session(transcript, AgentState.RUNNING_TOOL), TranscriptState(), 1)
    states = {b.head[0][0][2]: b.state for b, _, _ in drawn_blocks}
    assert states == {"$ old": State.NO_RESULT, "$ new": State.RUNNING}
    drawn_blocks.clear()
    frames(imgui, session(transcript, AgentState.AWAITING_INPUT), TranscriptState(), 1)
    assert {b.state for b, _, _ in drawn_blocks} == {State.NO_RESULT}


@pytest.mark.parametrize("typeset_on", [False, True], ids=["wrap", "typeset"])
def test_the_affordance_opens_the_viewer_in_place_and_closes_it_again(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    drawn_blocks: list[Any],
    typeset_on: bool,
) -> None:
    im = request.getfixturevalue("seam" if typeset_on else "imgui")
    output = "".join(f"row {n}\n" for n in range(5000))
    transcript = calls(("a", output))
    state = TranscriptState(mode=RenderMode.TYPESET if typeset_on else None)
    snap = session(transcript)
    frames(im, snap, state, 2)
    assert drawn_blocks[-1][0].more == "4,994 earlier lines" and not drawn_blocks[-1][1]

    press = {"4,994 earlier lines##more"}
    real = widgets.link
    linked: list[str] = []

    def link(label: str, *, inks: Any = None, ident: str | None = None) -> bool:
        linked.append(label)
        return real(label, inks=inks, ident=ident) or ident in press

    monkeypatch.setattr(widgets, "link", link)
    frames(im, snap, state, 1)
    assert linked[-1] == tool_block.SHOW_ALL, "the footer's link says what it does"
    press.clear()
    rows: list[str] = []
    real_text = im.text_colored

    def counted(colour: Any, text: str) -> None:
        rows.append(text)
        real_text(colour, text)

    monkeypatch.setattr(im, "text_colored", counted)
    frames(im, snap, state, 2)
    assert drawn_blocks[-1][1], "expanded"
    shown = [row for row in rows if row.startswith("row ")]
    assert 0 < len(shown) <= 2 * (tool_block.VIEWER_ROWS + 4), "the clipper drew what is in sight"

    assert linked[-1] == tool_block.COLLAPSE
    press.add(f"{tool_block.COLLAPSE}##more")
    frames(im, snap, state, 1)
    press.clear()
    frames(im, snap, state, 1)
    assert not drawn_blocks[-1][1], "collapsed again"


@pytest.mark.parametrize("typeset_on", [False, True], ids=["wrap", "typeset"])
def test_a_block_is_as_wide_as_the_log_less_the_bar_where_the_log_overflows(
    request: pytest.FixtureRequest, drawn_blocks: list[Any], typeset_on: bool
) -> None:
    """
    No strip is kept for a bar that is not there (pane-margins): a block is the
    log's measure, which in a long log is the bar's width narrower.
    """
    im = request.getfixturevalue("seam" if typeset_on else "imgui")
    mode = RenderMode.TYPESET if typeset_on else None
    short = calls(("a", "one"))
    frames(im, session(short), TranscriptState(mode=mode))
    narrow = drawn_blocks[-1][2]
    drawn_blocks.clear()
    long = Transcript()
    long.append(SegmentKind.OUTPUT, "".join(f"Paragraph {n}.\n\n" for n in range(200)))
    long.append_tool_call("a", "Bash", {"command": "echo a"})
    long.append_tool_result("a", "Bash", "one", is_error=False)
    frames(im, session(long), TranscriptState(mode=mode), 4)
    assert narrow - drawn_blocks[-1][2] == im.get_style().scrollbar_size


def test_find_without_the_library_counts_what_blocks_hold_and_prose_in_order(
    imgui: Any,
) -> None:
    transcript = calls(("a", "needle in output"))
    transcript.append(SegmentKind.OUTPUT, "a needle in prose\n")
    state = TranscriptState()
    state.find.open, state.find.needle = True, "needle"
    frames(imgui, session(transcript), state, 2)
    assert state.find.count == 2, "the tool output's and the prose's"


def test_find_with_the_library_reaches_into_a_block_in_run_order(seam: Any) -> None:
    transcript = calls(("a", "needle in output"))
    transcript.append(SegmentKind.OUTPUT, "a needle in prose\n")
    state = TranscriptState(mode=RenderMode.TYPESET)
    state.find.open, state.find.needle = True, "needle"
    frames(seam, session(transcript), state, 3)
    feed = state.feeds[ROOT]
    blocks = transcript_pane._Blocks(
        state, ROOT, transcript, state.caches[ROOT], transcript.published_length, False, 16.0
    )
    found = transcript_pane._typeset_found(feed, state.caches[ROOT], blocks, True, "needle")
    assert [type(item).__name__ for item in found] == ["BlockHit", "tuple"], "block, then prose"
    assert state.find.count == 2


def test_a_block_finds_its_collapsed_text_shown_and_its_hidden_output_in_the_viewer() -> None:
    output = "".join(f"row {n}{' needle' if n in (2, 39) else ''}\n" for n in range(40))
    held = entry("Bash", {"command": "make needle"}, output)
    block = tool_block.layout(held, live=False)
    hits = tool_block.find(held, block, "NEEDLE")
    rows = texts(tool_block.viewer_rows(held))
    assert [(row_at(rows, h).strip(), h.shown) for h in hits] == [
        ("make needle", True),
        ("row 2 needle", False),
        ("row 39 needle", True),
    ], "the command and the tail are drawn, row 2 is behind '34 earlier lines'"
    labelled = entry("Bash", {"command": "echo command"}, "")
    found = tool_block.find(labelled, tool_block.layout(labelled, live=False), "command")
    assert len(found) == 1, "the value's, and not the viewer's label 'command:'"


@pytest.mark.parametrize("typeset_on", [False, True], ids=["wrap", "typeset"])
def test_stepping_to_a_match_in_a_blocks_hidden_output_opens_it_at_that_row(
    request: pytest.FixtureRequest, drawn_blocks: list[Any], typeset_on: bool
) -> None:
    im = request.getfixturevalue("seam" if typeset_on else "imgui")
    output = "".join(f"row {n}{' needle' if n == 2 else ''}\n" for n in range(400))
    transcript = calls(("a", output))
    state = TranscriptState(mode=RenderMode.TYPESET if typeset_on else None)
    snap = session(transcript)
    frames(im, snap, state, 2)
    assert not drawn_blocks[-1][1]
    state.find.show()
    state.find.needle = "needle"
    state.find.focus = False
    frames(im, snap, state, 3)
    assert state.find.count == 1
    assert drawn_blocks[-1][1], "the block opened on its viewer"
    assert not state.follow_tail, "and the view was moved for the reader"


@pytest.mark.parametrize("typeset_on", [False, True], ids=["wrap", "typeset"])
def test_stepping_to_a_match_a_collapsed_block_draws_leaves_it_collapsed_and_marks_it(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, typeset_on: bool
) -> None:
    im = request.getfixturevalue("seam" if typeset_on else "imgui")
    marks: list[Any] = []
    real = tool_block.draw

    def spy(block: tool_block.Layout, **given: Any) -> bool:
        marks.append((given.get("expanded"), given.get("mark")))
        return real(block, **given)

    monkeypatch.setattr(tool_block, "draw", spy)
    output = "".join(f"row {n}{' needle' if n == 398 else ''}\n" for n in range(400))
    transcript = calls(("a", output))
    state = TranscriptState(mode=RenderMode.TYPESET if typeset_on else None)
    state.find.show()
    state.find.needle, state.find.focus = "needle", False
    frames(im, session(transcript), state, 3)
    expanded, mark = marks[-1]
    assert state.find.count == 1 and not expanded
    assert mark is not None and mark.ink == transcript_pane._CURRENT_INK and mark.row is None


def test_find_marks_text_a_tool_run_draws_as_itself(imgui: Any) -> None:
    transcript = Transcript()
    transcript.append_tool_call("a", "Bash", {"command": "x"})
    transcript.append_tool_result("a", "Bash", "one", is_error=False)
    transcript.append(SegmentKind.TOOL_RESULT, "a needle appended by hand\n")
    state = TranscriptState()
    state.find.open, state.find.needle = True, "needle"
    frames(imgui, session(transcript), state, 2)
    assert state.find.count == 1


# -- what the operator signed off -----------------------------------------------------


def _probe() -> Any:
    """``scripts/tool_block_probe.py``, whose per-tool proofs the operator signed off."""
    import importlib.util
    import sys
    from pathlib import Path

    if "tool_block_probe" in sys.modules:
        return sys.modules["tool_block_probe"]
    path = Path(__file__).resolve().parent.parent / "scripts" / "tool_block_probe.py"
    spec = importlib.util.spec_from_file_location("tool_block_probe", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["tool_block_probe"] = module
    spec.loader.exec_module(module)
    return module


def _plain(rows: Any) -> list[str]:
    return ["".join(span[2] for span in row if span[0] != "tip") for row in rows]


def _singular(text: str) -> str:
    """The proofs said ``1 lines`` and ``1 more lines``; the block says ``1 line``."""
    import re

    return re.sub(r"(?<![\d,])1 (more )?lines", r"1 \1line", text)


def test_every_proof_cell_is_built_as_the_proof_drew_it() -> None:
    """
    Every cell of the per-tool proofs -- each tool done, its second case, error,
    running and no result -- read from the same entry, says what the proof said:
    the same caption, head and body, and the same affordance, except that a block
    that shortened something with no rows left out offers ``show all`` where the
    proof offered nothing (every byte of an entry is reachable from its block).
    """
    probe = _probe()
    _, cells = probe.build_proof_cases()
    assert len(cells) >= 60
    for cell in cells:
        proof = probe.proof(cell.entry, cell.live)
        block = tool_block.layout(cell.entry, cell.live)
        where = (cell.tool, cell.column)
        assert [_singular(s[2]) for s in proof.caption] == [s[2] for s in block.caption], where
        assert _plain(proof.head) == _plain(block.head), where
        assert _plain(proof.body) == _plain(block.body), where
        assert _singular(proof.more) == block.more or (not proof.more and block.more == SHOW_ALL), (
            where,
            proof.more,
            block.more,
        )


def test_with_the_library_a_result_whose_call_was_left_above_is_drawn_at_its_line(
    seam: Any, drawn_blocks: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The pane took in its last lines only (``_TYPESET_WINDOW``): the call's line is
    above them and the result's is not, so the block is the result's to draw.
    """
    monkeypatch.setattr(transcript_pane, "_TYPESET_WINDOW", 4)
    transcript = Transcript()
    transcript.append_tool_call("a", "Bash", {"command": "echo a"})
    transcript.append(SegmentKind.OUTPUT, "".join(f"prose {n}\n" for n in range(10)))
    transcript.append_tool_result("a", "Bash", "one", is_error=False)
    transcript.append(SegmentKind.OUTPUT, "after\n")
    state = TranscriptState(mode=RenderMode.TYPESET)
    frames(seam, session(transcript), state, 2)
    assert state.feeds[ROOT].skipped > 0, "the call's line is above what was taken in"
    assert [b.head[0][0][2] for b, _, _ in drawn_blocks[-1:]] == ["$ echo a"]
    assert drawn_blocks[-1][0].state is State.DONE


def test_without_the_library_a_result_whose_call_is_above_the_lines_drawn_is_drawn_at_its_line(
    imgui: Any, drawn_blocks: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcript_pane, "_WRAP_WINDOW", 4)
    transcript = Transcript()
    transcript.append_tool_call("a", "Bash", {"command": "echo a"})
    transcript.append(SegmentKind.OUTPUT, "".join(f"prose {n}\n" for n in range(10)))
    transcript.append_tool_result("a", "Bash", "one", is_error=False)
    transcript.append(SegmentKind.OUTPUT, "after\n")
    frames(imgui, session(transcript), TranscriptState(), 1)
    assert [b.head[0][0][2] for b, _, _ in drawn_blocks] == ["$ echo a"]


def test_a_block_is_laid_out_once_though_two_panes_draw_it_every_frame(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The log and CONTEXT draw with one state, both in a frame: what one drew is
    not let go of by the other, so neither lays a block out again.
    """
    built: list[str] = []
    real = tool_block.layout

    def counted(held: ToolEntry, live: bool) -> tool_block.Layout:
        built.append(held.tool_use_id)
        return real(held, live)

    monkeypatch.setattr(tool_block, "layout", counted)
    snap = session(calls(("a", "one")))
    state = TranscriptState()

    def both() -> None:
        transcript_pane.draw(snap, state, ROOT)
        transcript_pane.draw(snap, state, ROOT)

    for _ in range(4):
        rig.frame(imgui, both)
    assert built == ["a"]
    assert len(state.layouts) == 1


# -- a block is part of the log: wheel, follow and the context menu ----------------------


def long_log_with_blocks() -> Transcript:
    """Prose enough to scroll, then calls whose blocks fill the foot of the log."""
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "".join(f"Paragraph {n}.\n\n" for n in range(80)))
    for n in range(8):
        tool_use_id = f"c{n}"
        transcript.append_tool_call(tool_use_id, "Bash", {"command": f"echo {n}"})
        output = "".join(f"out {n}.{k}\n" for k in range(5))
        transcript.append_tool_result(tool_use_id, "Bash", output, is_error=False)
    return transcript


class BlockPane:
    """
    ``tests.test_transcript_pane.Pane``, with where each block was drawn, and every
    menu item the context menu offered.
    """

    def __init__(
        self,
        im: Any,
        monkeypatch: pytest.MonkeyPatch,
        state: TranscriptState,
        transcript: Transcript | None = None,
    ) -> None:
        from tests.test_transcript_pane import Pane

        self.rects: list[tuple[float, float, float, float]] = []
        self.offered: list[str] = []
        real_draw, real_item = tool_block.draw, im.menu_item_simple

        def spy(block: tool_block.Layout, **given: Any) -> bool:
            pressed = real_draw(block, **given)
            low, high = im.get_item_rect_min(), im.get_item_rect_max()
            self.rects.append((low.x, low.y, high.x, high.y))
            return pressed

        def item(label: str, *rest: Any) -> bool:
            self.offered.append(label)
            return bool(real_item(label, *rest))

        monkeypatch.setattr(tool_block, "draw", spy)
        monkeypatch.setattr(im, "menu_item_simple", item)
        self.transcript = long_log_with_blocks() if transcript is None else transcript
        self.pane = Pane(im, monkeypatch, session(self.transcript), state)
        self.im = im

    def frames(self, count: int) -> None:
        self.rects.clear()
        self.pane.frames(count)

    def over_a_block(self) -> tuple[float, float]:
        """The middle of the last block drawn that is wholly inside the log."""
        left, top, right, bottom = self.pane.child
        inside = [r for r in self.rects if r[1] >= top and r[3] <= bottom]
        assert inside, (self.rects, self.pane.child)
        low_x, low_y, high_x, high_y = inside[-1]
        return ((low_x + high_x) / 2, (low_y + high_y) / 2)

    def leave(self) -> None:
        io = self.im.get_io()
        io.add_mouse_button_event(1, False)
        self.pane.leave()


@pytest.fixture
def block_pane(imgui: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    made: list[BlockPane] = []

    def make(state: TranscriptState, transcript: Transcript | None = None) -> BlockPane:
        made.append(BlockPane(imgui, monkeypatch, state, transcript))
        return made[-1]

    yield make
    for each in made:
        each.leave()


@pytest.mark.parametrize("typeset_on", [False, True], ids=["wrap", "typeset"])
def test_a_wheel_up_over_a_block_lets_go_of_the_foot_and_moves_the_view(
    request: pytest.FixtureRequest, block_pane: Any, typeset_on: bool
) -> None:
    if typeset_on:
        request.getfixturevalue("seam")
    view = block_pane(TranscriptState(mode=RenderMode.TYPESET if typeset_on else None))
    view.frames(5)
    assert view.pane.state.follow_tail and view.pane.at_foot()
    io = view.im.get_io()
    io.add_mouse_pos_event(*view.over_a_block())
    view.frames(2)
    io.add_mouse_wheel_event(0.0, 3.0)
    view.frames(3)
    assert not view.pane.state.follow_tail, "a wheel up over a block is a wheel up over the log"
    assert not view.pane.at_foot(), "and the view moved off the foot"


@pytest.mark.parametrize("typeset_on", [False, True], ids=["wrap", "typeset"])
def test_a_right_click_on_a_block_opens_the_logs_menu_with_the_blocks_copy_items(
    request: pytest.FixtureRequest, block_pane: Any, typeset_on: bool
) -> None:
    if typeset_on:
        request.getfixturevalue("seam")
    view = block_pane(TranscriptState(mode=RenderMode.TYPESET if typeset_on else None))
    view.frames(5)
    io = view.im.get_io()
    io.add_mouse_pos_event(*view.over_a_block())
    view.frames(2)
    io.add_mouse_button_event(1, True)
    view.frames(1)
    io.add_mouse_button_event(1, False)
    view.offered.clear()
    view.frames(2)
    assert "copy visible" in view.offered, "the log's menu opened over a block"
    if typeset_on:
        assert "copy block" in view.offered
    assert any(label.startswith("copy tool ") for label in view.offered), view.offered


# -- every byte of an entry: drawn whole, or behind "show all" ---------------------------
#
# Independent of each tool's layout: a block that leaves its affordance off must
# draw every input value and every line of the output. Compared with the whitespace
# taken out, since a block sets columns and rows of its own. The only exceptions
# are the renderings named here, each shown in another form that says the same.


def _flag(value: object) -> bool:
    return isinstance(value, bool)


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _names(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _checklist(value: object) -> bool:
    """Todos each drawn whole: the text not drawn, where there is one, is the one drawn."""
    if not isinstance(value, list):
        return False
    for todo in value:
        if not isinstance(todo, dict) or not set(todo) <= {"content", "status", "activeForm"}:
            return False
        if todo.get("status") not in ("completed", "in_progress", "pending"):
            return False
        if "content" in todo and "activeForm" in todo and todo["content"] != todo["activeForm"]:
            return False
    return True


DERIVED_KEYS: dict[str, dict[str, Callable[[object], bool]]] = {
    "Bash": {"timeout": _number, "run_in_background": _flag, "dangerouslyDisableSandbox": _flag},
    "Read": {"offset": _whole, "limit": _whole},
    "Edit": {"replace_all": _flag},
    "Grep": {
        "-i": _flag,
        "-n": _flag,
        "-o": _flag,
        "multiline": _flag,
        "output_mode": lambda v: isinstance(v, str),
    },
    "WebSearch": {"allowed_domains": _names, "blocked_domains": _names},
    "Agent": {"run_in_background": _flag},
    "Task": {"run_in_background": _flag},
    "TodoWrite": {"todos": _checklist},
}
"""
Input keys a block may show in a form of its own, and the values it can: a
number of milliseconds as minutes, a flag as a word (and a false one as no
word), a list of domains joined, a checklist whose two texts agree.
"""


def _squeezed(text: str) -> str:
    return "".join(text.split())


def _derived_output_line(name: str, line: str, failed: bool) -> bool:
    """Output lines a block says in a form of its own: the exit code, a match count."""
    if name == "Bash" and failed and line.startswith("Exit code "):
        return True
    if name == "Grep" and (line.startswith("Found ") or line == "No files found"):
        return True
    return False


def _text_of_text_blocks(output: str) -> str:
    """
    A result held as the ``repr`` of a list of text blocks and nothing else, as its
    text: the block draws the text and not the list around it. Any other block --
    an image -- keeps the ``repr`` as what has to be drawn.
    """
    import ast

    try:
        blocks = ast.literal_eval(output) if output.startswith("[{") else None
    except (ValueError, SyntaxError):
        return output
    if not isinstance(blocks, list) or not all(
        isinstance(b, dict) and set(b) == {"type", "text"} and b["type"] == "text" for b in blocks
    ):
        return output
    return "\n".join(b["text"] for b in blocks)


def unreached(held: ToolEntry, live: bool = False) -> list[str]:
    """
    What of ``held`` its collapsed block neither draws nor puts behind an
    affordance: the input keys and output lines it leaves out. Empty where the
    affordance is there.
    """
    block = tool_block.layout(held, live)
    if block.more:
        return []
    drawn = _squeezed("\n".join(tool_block.strings(block)))
    name = held.name
    missing: list[str] = []
    for key, value in (held.input or {}).items():
        derived = DERIVED_KEYS.get(name, {}).get(key)
        if derived is not None and derived(value):
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if _squeezed(drawable.text(text)) not in drawn:
            missing.append(f"input {key}")
    result = held.result
    if result is not None:
        output = result.output
        failed = result.is_error
        if failed:
            output = tool_block._unwrap_error(output)
        output = _text_of_text_blocks(output)
        for line in output.splitlines():
            if _derived_output_line(name, line, failed):
                continue
            if _squeezed(drawable.text(line)) not in drawn:
                missing.append(f"output {line[:40]!r}")
    return missing


def test_every_proof_cell_draws_all_of_its_entry_or_offers_show_all() -> None:
    _, cells = _probe().build_proof_cases()
    left = {(c.tool, c.column): unreached(c.entry, c.live) for c in cells}
    assert {where: gone for where, gone in left.items() if gone} == {}


REACH_CASES = [
    (
        "Edit",
        {"file_path": "/a.py", "old_string": "x", "new_string": "y"},
        "The file /a.py has been updated successfully.",
        False,
    ),
    ("Edit", {"file_path": "/a.py", "old_string": "x\n", "new_string": "y"}, "ok", False),
    (
        "Write",
        {"file_path": "/a.py", "content": "one\ntwo"},
        "File created successfully at: /a.py",
        False,
    ),
    (
        "TodoWrite",
        {"todos": [{"content": "write it", "status": "in_progress", "activeForm": "Writing it"}]},
        "Todos have been modified",
        False,
    ),
    (
        "TodoWrite",
        {"todos": [{"content": "wrote it", "status": "completed", "activeForm": "Writing it"}]},
        "ok",
        False,
    ),
    (
        "NotebookEdit",
        {"notebook_path": "/n.ipynb", "cell_id": "c1", "new_source": "x = 1"},
        "Updated cell c1",
        False,
    ),
    (
        "NotebookEdit",
        {"notebook_path": "/n.ipynb", "cell_id": "c1", "new_source": "gone", "edit_mode": "delete"},
        "Deleted cell c1",
        False,
    ),
    ("Bash", {"command": "ls", "frobnicate": "yes"}, "a", False),
    ("Read", {"file_path": "/a.py", "offset": "10"}, "     1\tx", False),
    ("Bash", {"command": "sleep 1", "timeout": "soon"}, "", False),
    (
        "mcp__srv__shot",
        {},
        repr(
            [
                {"type": "text", "text": "here"},
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="},
                },
            ]
        ),
        False,
    ),
]


@pytest.mark.parametrize(("name", "args", "output", "failed"), REACH_CASES)
def test_what_a_block_leaves_out_is_behind_show_all(
    name: str, args: dict[str, Any], output: str, failed: bool
) -> None:
    held = entry(name, args, output, error=failed)
    assert unreached(held) == []


@pytest.mark.parametrize("name", TOOLS)
@pytest.mark.parametrize("failed", [False, True], ids=["done", "error"])
def test_every_tool_with_every_field_draws_all_of_it_or_offers_show_all(
    name: str, failed: bool
) -> None:
    for args in (odd_args(name), {"command": "c", "file_path": "/f", "pattern": "p"}):
        for output in ("one line", "a\nb", ""):
            held = entry(name, args, output, error=failed)
            assert unreached(held) == [], (args, output)


def test_the_viewer_names_a_content_block_that_is_not_text_by_its_type_and_size() -> None:
    data = "iVBORw0KGgo=" * 100
    shot = repr(
        [
            {"type": "text", "text": "here"},
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": data},
            },
        ]
    )
    held = entry("mcp__srv__shot", {}, shot)
    assert tool_block.layout(held, live=False).more == SHOW_ALL, "the image is not drawn"
    said = texts(tool_block.viewer_rows(held))
    at = said.index("  2 content blocks:")
    assert said[at + 1] == "  1. text · 4 characters"
    assert said[at + 2] == f"  2. image · image/png · {900} B as base64 {1.2:.1f} KB"
    assert output_back(tool_block.viewer_rows(held)).endswith("here"), "then its text"
    assert tool_block.layout(held, live=False).raw
    assert output_back(tool_block.viewer_rows(held, raw=True)).endswith(shot[-50:])


# -- a message that ends on its fence is coloured once its turn is over ------------------


def test_a_last_message_ending_on_its_closing_fence_is_coloured_when_the_turn_ends(
    seam: Any,
) -> None:
    from pptmstr.ui.typeset import themes

    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Here it is.\n\n```python\ndef f(x):\n\treturn x\n```")
    state = TranscriptState(mode=RenderMode.TYPESET)
    frames(seam, session(transcript, AgentState.THINKING), state, 2)
    frames(seam, session(transcript, AgentState.AWAITING_INPUT), state, 3)
    feed = state.feeds[ROOT]
    assert feed.open is not None, "the run is the last one, and still the open run"
    view = typeset.stream(feed.views, ("open", feed.open.run)).view
    (block,) = [n for n, text in enumerate(view.texts) if "return x" in str(text)]
    text = str(view.texts[block])
    keyword = themes.syntax_inks().keyword
    coloured = {text[s:e] for s, e, c, *_ in view._colours.get(block, ()) if c == keyword}
    assert {"def", "return"} <= coloured


@pytest.mark.parametrize("palette", PALETTES, ids=IDS)
def test_a_link_in_a_block_is_the_blocks_link_ink_on_its_ground(palette: theme.Palette) -> None:
    """The footer's link is the accent as the block draws its links, on the terminal."""
    theme.set_theme(palette.name)
    inks = tool_block.link_inks()
    ground = palette.terminal_bg
    assert inks.rest.u32 == theme.terminal_ink(palette.accent).u32
    for state in (inks.rest, inks.hovered, inks.pressed, inks.disabled):
        assert contrast_ratio(state, ground) >= theme.LINK_FLOOR


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ("41 more lines", ["41 more lines ·"]),
        (tool_block.SHOW_ALL, []),
        (f"{tool_block.SHOW_ALL} · 12 B past the 1 MiB cap", ["12 B past the 1 MiB cap ·"]),
    ],
    ids=["a-count", "show-all", "past-the-cap"],
)
def test_the_footer_says_what_is_left_out_then_links_show_all_on_the_buttons_id(
    monkeypatch: pytest.MonkeyPatch, more: str, said: list[str]
) -> None:
    from imgui_bundle import imgui

    texts: list[str] = []
    links: list[tuple[str, str | None]] = []

    def link(label: str, *, inks: object = None, ident: str | None = None) -> bool:
        links.append((label, ident))
        return True

    monkeypatch.setattr(imgui, "text_colored", lambda colour, text: texts.append(text))
    monkeypatch.setattr(imgui, "same_line", lambda *args: None)
    monkeypatch.setattr(widgets, "link", link)
    assert tool_block._affordance(more) is True
    assert texts == said
    assert links == [(tool_block.SHOW_ALL, f"{more}##more")]


def test_a_block_out_of_sight_for_a_while_is_not_laid_out_again(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A generation at rest draws none of its blocks: back in sight within the
    feed's keep, the layout made before is used; after it, made again.
    """
    built: list[str] = []
    real = tool_block.layout

    def counted(held: ToolEntry, live: bool) -> tool_block.Layout:
        built.append(held.tool_use_id)
        return real(held, live)

    monkeypatch.setattr(tool_block, "layout", counted)
    snap = session(calls(("a", "one")))
    state = TranscriptState()
    clock = [100.0]

    def shown(draw: bool) -> None:
        state.prune(imgui.get_frame_count(), now=clock[0])
        if draw:
            transcript_pane.draw(snap, state, ROOT)
        else:
            # The pane drew, and this block was not in it: what a draw lets go of.
            held = snap.get(ROOT)
            assert held is not None
            transcript_pane._Blocks(
                state, ROOT, held.transcript, synced(held.transcript), 0, False, 16.0
            ).prune()

    for draw in (True, False, False, False, True):
        rig.frame(imgui, functools.partial(shown, draw))
    assert built == ["a"] and len(state.layouts) == 1
    clock[0] += transcript_pane._FEED_KEEP_S + 1.0

    def let_go() -> None:
        state.prune(imgui.get_frame_count(), now=clock[0])
        transcript = snap.get(ROOT).transcript  # type: ignore[union-attr]
        transcript_pane._Blocks(state, ROOT, transcript, synced(transcript), 0, False, 16.0).prune()

    rig.frame(imgui, let_go)
    assert state.layouts == {}, "and let go of once its feed would be"


# -- a reply sent mid-turn does not end the turn ------------------------------------------


def test_a_reply_sent_while_a_call_runs_leaves_the_call_running(
    imgui: Any, drawn_blocks: list[Any]
) -> None:
    """
    ``AgentSession.send`` writes the prompt line at once, mid-turn too; the turn
    it begins starts when the running one ends. The call is still running.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> build it\n")
    transcript.append_tool_call("slow", "Bash", {"command": "make"})
    transcript.append(SegmentKind.SYSTEM, "\n> and then the docs\n")
    frames(imgui, session(transcript, AgentState.RUNNING_TOOL), TranscriptState(), 1)
    assert {b.head[0][0][2]: b.state for b, _, _ in drawn_blocks} == {"$ make": State.RUNNING}


def test_a_call_with_no_result_has_none_coming_once_its_turn_ended(
    imgui: Any, drawn_blocks: list[Any]
) -> None:
    """
    The turn ends at its result (``Transcript.end_turn``), which the driver writes
    before it says what state the node is in: a frame between the two still reads
    the node mid-turn, and the call is not running.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> build it\n")
    transcript.append_tool_call("slow", "Bash", {"command": "make"})
    transcript.end_turn()
    frames(imgui, session(transcript, AgentState.RUNNING_TOOL), TranscriptState(), 1)
    assert {b.head[0][0][2]: b.state for b, _, _ in drawn_blocks} == {"$ make": State.NO_RESULT}


def test_the_turn_a_reply_waited_for_runs_its_own_calls_and_not_the_last_ones(
    imgui: Any, drawn_blocks: list[Any]
) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> build it\n")
    transcript.append_tool_call("slow", "Bash", {"command": "make"})
    held = transcript.append(SegmentKind.SYSTEM, "\n> and then the docs\n")
    transcript.hold_prompt(held)
    transcript.end_turn()
    transcript.hand_prompt(held)
    transcript.append_tool_call("docs", "Bash", {"command": "make docs"})
    frames(imgui, session(transcript, AgentState.RUNNING_TOOL), TranscriptState(), 1)
    states = {b.head[0][0][2]: b.state for b, _, _ in drawn_blocks}
    assert states == {"$ make": State.NO_RESULT, "$ make docs": State.RUNNING}


def test_a_calls_turn_is_read_at_the_frames_pinned_length() -> None:
    """
    A frame draws the bytes it pinned (I7). A turn that the writer ended and
    opened past them, with bytes since, is not this frame's: the call is still
    running in what it draws.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "\n> build it\n")
    transcript.append_tool_call("slow", "Bash", {"command": "make"})
    pinned = transcript.published_length
    transcript.append(SegmentKind.SYSTEM, "\n> and then the docs\n")
    transcript.end_turn()
    entry = transcript.tool_entry("slow")
    assert entry is not None
    at_pin = blocks_for(transcript, synced(transcript), in_turn=True, pinned=pinned)
    now = blocks_for(transcript, synced(transcript), in_turn=True)
    assert (at_pin._live(entry), now._live(entry)) == (True, False)


def test_a_wheel_over_a_viewer_that_scrolls_is_the_viewers_and_the_log_keeps_following(
    block_pane: Any,
) -> None:
    transcript = long_log_with_blocks()
    transcript.append_tool_call("big", "Bash", {"command": "cat big"})
    transcript.append_tool_result(
        "big", "Bash", "".join(f"big {n}\n" for n in range(500)), is_error=False
    )
    held = transcript.tool_entry("big")
    assert held is not None and held.call is not None
    state = TranscriptState(expanded={(ROOT, held.call[0])})
    view = block_pane(state, transcript)
    view.frames(5)
    assert view.pane.state.follow_tail
    left, top, right, bottom = view.rects[-1]
    io = view.im.get_io()
    # Inside the viewer's well, near the block's foot.
    io.add_mouse_pos_event((left + right) / 2, bottom - 40.0)
    view.frames(2)
    io.add_mouse_wheel_event(0.0, -1.0)
    view.frames(2)
    io.add_mouse_wheel_event(0.0, 1.0)
    following = []
    for _ in range(3):
        view.frames(1)
        following.append(view.pane.state.follow_tail)
    # Not even for a frame: a log let go of at its foot follows again on the next.
    assert following == [True] * 3, "the viewer scrolled, and the log did not leave its foot"


def test_a_right_click_on_a_block_copies_that_blocks_lines(
    block_pane: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = block_pane(TranscriptState())
    copied: list[str] = []
    monkeypatch.setattr(view.im, "set_clipboard_text", copied.append)
    real = view.im.menu_item_simple
    view.frames(5)
    io = view.im.get_io()
    io.add_mouse_pos_event(*view.over_a_block())
    view.frames(2)
    io.add_mouse_button_event(1, True)
    view.frames(1)
    # The harness focuses its window every frame, which closes a popup in the
    # frame after it opens: the item is picked in the frame the menu opens.
    monkeypatch.setattr(
        view.im, "menu_item_simple", lambda label, *r: bool(real(label)) or label == "copy block"
    )
    io.add_mouse_button_event(1, False)
    view.frames(1)
    assert copied and copied[0].startswith("Bash(command=echo 7)"), copied
    assert copied[0].endswith("out 7.4"), "the call's line and the result's"


def test_a_stream_closed_with_its_turn_takes_what_arrives_after_it(seam: Any) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "First part")
    state = TranscriptState(mode=RenderMode.TYPESET)
    frames(seam, session(transcript, AgentState.AWAITING_INPUT), state, 2)
    feed = state.feeds[ROOT]
    assert feed.open is not None
    stream = typeset.stream(feed.views, ("open", feed.open.run))
    assert stream.closed
    transcript.append(SegmentKind.OUTPUT, ", and more.")
    frames(seam, session(transcript, AgentState.THINKING), state, 2)
    stream = typeset.stream(feed.views, ("open", feed.open.run))
    assert stream.text == "First part, and more." and not stream.closed


def test_an_edit_too_long_to_diff_in_a_frame_says_its_sizes_and_offers_show_all() -> None:
    old = "\n".join(f"line {n}" for n in range(3000))
    new = "\n".join(f"line {n}{'!' if n % 10 == 0 else ''}" for n in range(3000))
    block = tool_block.layout(
        entry("Edit", {"file_path": "/a", "old_string": old, "new_string": new}, "ok"), live=False
    )
    assert "3,000 lines → 3,000" in caption(block)
    assert not [s for s in caption(block) if s.startswith(("+", "−"))], "no counts of a part"
    assert texts(block.body)[:2] == ["-line 0", "+line 0!"] and block.more


def test_an_edit_with_one_change_in_a_long_string_is_diffed_whole() -> None:
    old = "\n".join(f"line {n}" for n in range(3000))
    new = old.replace("line 1500\n", "line 1500 changed\n")
    block = tool_block.layout(
        entry("Edit", {"file_path": "/a", "old_string": old, "new_string": new}, "ok"), live=False
    )
    assert caption(block)[1:3] == ["+1", "−1"]
    assert texts(block.body) == [" line 1499", "-line 1500", "+line 1500 changed", " line 1501"]


@pytest.mark.parametrize(
    "todos",
    [
        [{"content": "write it", "status": "in_progress", "activeForm": "Writing it"}],
        [{"content": "wrote it", "status": "completed", "activeForm": "Writing it"}],
        [{"content": "x", "status": "blocked"}],
        [{"content": "x", "status": "pending", "priority": "high"}],
    ],
)
def test_a_running_checklist_that_draws_one_of_two_texts_offers_show_all(
    todos: list[dict[str, str]],
) -> None:
    held = entry("TodoWrite", {"todos": todos}, answered=False)
    assert unreached(held, live=True) == []
    assert tool_block.layout(held, live=True).more == SHOW_ALL


def test_a_running_checklist_drawn_whole_needs_no_affordance() -> None:
    todos = [{"content": "Write it", "status": "in_progress", "activeForm": "Write it"}]
    held = entry("TodoWrite", {"todos": todos}, answered=False)
    assert tool_block.layout(held, live=True).more == ""


# -- positive accounting: what the block drew, and nothing else, is drawn ------------


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("Bash", {"command": "make test", "extra": "make"}),
        ("Bash", {"command": "echo 1", "retries": 1}),
        ("Bash", {"command": "true", "verbose": True}),
        ("Bash", {"command": "ls", "cwd": ""}),
        ("Read", {"file_path": "/a", "mode": "read"}),
    ],
    ids=["value-elsewhere", "number-in-command", "flag-as-json", "empty-value", "caption-word"],
)
def test_an_argument_the_block_does_not_draw_is_behind_show_all_whatever_it_holds(
    name: str, args: dict[str, Any]
) -> None:
    """
    An argument counts as drawn only where the layout drew it, and not where its
    text happens to occur elsewhere in the block: an empty value, a value inside
    the command, a word the caption says.
    """
    output = "     1\tx" if name == "Read" else "ok"
    assert tool_block.layout(entry(name, args, output), live=False).more == SHOW_ALL


def test_find_says_an_undrawn_argument_is_not_shown_though_its_text_is_drawn() -> None:
    held = entry("Bash", {"command": "make test", "extra": "make"}, "ok")
    block = tool_block.layout(held, live=False)
    rows = texts(tool_block.viewer_rows(held))
    hits = [(row_at(rows, h).strip(), h.shown) for h in tool_block.find(held, block, "make")]
    assert hits == [("make test", True), ("make", False)]


def test_find_tells_a_hidden_line_from_a_drawn_one_with_the_same_text() -> None:
    output = "error\n" + "".join(f"row {n}\n" for n in range(5)) + "error\n"
    held = entry("Bash", {"command": "make"}, output)
    block = tool_block.layout(held, live=False)
    assert block.more == "1 earlier line"
    rows = texts(tool_block.viewer_rows(held))
    hits = tool_block.find(held, block, "error")
    assert [h.shown for h in hits] == [False, True], "the first is behind '1 earlier line'"
    assert row_at(rows, hits[0]) == row_at(rows, hits[1]) == "error"


@pytest.mark.parametrize(
    ("output", "more"),
    [("Found 2 files\na.py\nb.py", ""), ("Found 250 files\na.py\nb.py", SHOW_ALL)],
    ids=["count-drawn", "count-not-drawn"],
)
def test_greps_found_line_is_said_by_the_caption_only_when_its_count_is_the_drawn_one(
    output: str, more: str
) -> None:
    block = tool_block.layout(entry("Grep", {"pattern": "x"}, output), live=False)
    assert ("caption", "text", "2 files") in block.caption
    assert block.more == more


@pytest.mark.parametrize(
    ("output", "error", "answered", "live"),
    [
        ("The file /a has been updated successfully.", False, True, False),
        ("String to replace not found", True, True, False),
        (None, False, False, True),
    ],
    ids=["done", "error", "running"],
)
def test_an_edit_that_only_drops_a_trailing_newline_offers_show_all(
    output: str | None, error: bool, answered: bool, live: bool
) -> None:
    args = {"file_path": "/a", "old_string": "x\n", "new_string": "y"}
    held = entry("Edit", args, output, error=error, answered=answered)
    assert tool_block.layout(held, live).more == SHOW_ALL


@pytest.mark.parametrize(
    ("ms", "said"),
    [
        (1234567, "timeout 1234567 ms"),
        (1500, "timeout 1500 ms"),
        (2000, "timeout 2 s"),
        (120000, "timeout 2 min"),
        (90000, "timeout 90 s"),
        (1500.5, "timeout 1500.5 ms"),
    ],
)
def test_a_bash_timeout_is_said_exactly(ms: float, said: str) -> None:
    block = tool_block.layout(entry("Bash", {"command": "x", "timeout": ms}, "ok"), live=False)
    assert said in caption(block)
    assert block.more == ""


@pytest.mark.parametrize(
    ("name", "args", "output"),
    [
        ("Bash", {"command": "ls", "description": "list", "timeout": 2000}, "a\n\nb"),
        ("Bash", {"command": "", "run_in_background": False}, ""),
        ("Read", {"file_path": "/a", "offset": 1, "limit": 2, "pages": "1"}, numbered(2)),
        ("Edit", {"file_path": "/a", "old_string": "x", "new_string": "y"}, None),
        ("Edit", {"file_path": "/a", "old_string": "x\ny", "new_string": ""}, None),
        ("Write", {"file_path": "/a", "content": "one\ntwo"}, None),
        ("Grep", {"pattern": "p", "path": "src", "glob": "*.py", "-i": True}, "Found 1 file\na"),
        ("Grep", {"pattern": "p", "output_mode": "content", "-C": 2}, "a:1:x\n\na:3:y"),
        ("Glob", {"pattern": "*.zz", "path": "/"}, "No files found"),
        ("WebFetch", {"url": "https://h/p", "prompt": "what?"}, "One.\n\nTwo."),
        ("Agent", {"description": "d", "prompt": "p", "model": "m"}, "Done.\n\nAll."),
        ("NotebookEdit", {"notebook_path": "/n", "cell_id": "c", "new_source": "x"}, None),
        ("mcp__s__t", {"a": "1", "b": 2}, [{"type": "text", "text": "sent\nok"}]),
        ("Frob", {"a": "1"}, "done"),
    ],
)
def test_a_block_that_drew_every_line_of_its_entry_needs_no_affordance(
    name: str, args: dict[str, Any], output: object
) -> None:
    """
    The other side of the account: each layout records what it draws, so an
    entry it draws all of -- a running call where the result is one the block
    does not draw -- has no affordance.
    """
    held = entry(name, args, output, answered=output is not None)
    assert tool_block.layout(held, live=output is None).more == ""


def test_find_says_a_drawn_line_of_an_argument_is_shown_and_a_hidden_one_is_not() -> None:
    content = "".join(f"row {n} needle\n" for n in range(7)).rstrip("\n")
    held = entry("Write", {"file_path": "/a", "content": content}, answered=False)
    block = tool_block.layout(held, live=True)
    assert block.more == "2 more lines in the file"
    assert [h.shown for h in tool_block.find(held, block, "needle")] == [True] * 5 + [False] * 2


def test_find_says_no_line_of_an_unwrapped_error_is_shown() -> None:
    """
    The rows of an error the block unwrapped are not the output's lines in
    place, so none is counted as drawn, and a find opens the viewer to them.
    """
    held = entry(
        "Read", {"file_path": "/a"}, "<tool_use_error>no such file</tool_use_error>", error=True
    )
    block = tool_block.layout(held, live=False)
    assert texts(block.body) == ["no such file"]
    assert [h.shown for h in tool_block.find(held, block, "no such")] == [False]


def test_find_says_a_line_the_block_cut_is_not_shown() -> None:
    held = entry("Bash", {"command": "cat"}, "x" * (LINE_CUT * 2) + "needle")
    block = tool_block.layout(held, live=False)
    assert texts(block.body)[0].endswith("…")
    assert [h.shown for h in tool_block.find(held, block, "needle")] == [False]


def test_find_says_a_line_an_edits_diff_left_out_is_not_shown() -> None:
    old = "keep 0\nkeep 1\nchange\nkeep 3\nkeep 4"
    held = entry(
        "Edit",
        {"file_path": "/a", "old_string": old, "new_string": old.replace("change", "changed")},
        answered=False,
    )
    block = tool_block.layout(held, live=True)
    assert texts(block.body) == [" keep 1", "-change", "+changed", " keep 3"]
    assert [h.shown for h in tool_block.find(held, block, "keep 0")] == [False, False]


# -- a block's rows are the library's, and selectable ------------------------------------
#
# In TYPESET the head's and body's rows in the code face are set by the library
# (``tool_block.draw``'s ``select``, ``typeset.views.rows``): each glyph where ImGui
# drew it, in the ink ImGui drew it in, and the block as tall as it was. Read back
# from the draw list's glyph quads and from the views; nobody reads a pixel.


def _faces() -> tool_block.Faces:
    px = typeset.body_px()
    small = float(round(px * 0.8))
    return tool_block.Faces(
        mono=lambda: typeset.font(typeset.Weight.CODE, px),
        prose=lambda: typeset.font(typeset.Weight.REGULAR, px),
        caption=lambda: typeset.font(typeset.Weight.REGULAR, small),
    )


FAILED = entry(
    "Bash",
    {"command": "pytest -q tests/test_parse.py"},
    "Exit code 1\n\nFAILED tests/x.py::boom - AssertionError\n\n1 failed, 37 passed in 0.41s",
    error=True,
)
"""A failed run: a red rule, a blank output line, and rows in more than one ink."""


class Drawn:
    """
    One block drawn alone in the test window, in the frame's own draw data: every
    glyph quad of it as its left, top and colour, its rectangle, and where it left
    the cursor.
    """

    def __init__(self, seam: Any, block: tool_block.Layout, select: Any) -> None:
        self.glyphs: list[tuple[float, float, int]] = []
        self.rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self.after = 0.0

        def body() -> None:
            tool_block.draw(block, key="k", faces=_faces(), select=select)
            low, high = seam.get_item_rect_min(), seam.get_item_rect_max()
            self.rect = (low.x, low.y, high.x, high.y)
            self.after = float(seam.get_cursor_screen_pos().y)

        for _ in range(3):
            rig.frame(seam, body)
        white = seam.get_font_tex_uv_white_pixel()
        lists = seam.get_draw_data().cmd_lists
        left, top, right, bottom = self.rect
        for n in range(lists.size()):
            buffer = lists[n].vtx_buffer
            for at in range(0, buffer.size() - 3, 4):
                corners = [buffer[at + k] for k in range(4)]
                uv = corners[0].uv
                if uv.x == white.x and uv.y == white.y:
                    continue
                x = min(c.pos.x for c in corners)
                y = min(c.pos.y for c in corners)
                if left <= x < right and top <= y < bottom:
                    self.glyphs.append((round(x, 2), round(y, 2), int(corners[0].col)))
        self.glyphs.sort()


EDIT_OLD = "keep 0\nkeep 1\nchange\nkeep 3\nkeep 4"
SET = {
    "failed bash": FAILED,
    "edit": entry(
        "Edit",
        {
            "file_path": "/a/b.py",
            "old_string": EDIT_OLD,
            "new_string": EDIT_OLD.replace("change", "changed"),
        },
        "ok",
    ),
    "read": entry("Read", {"file_path": "/a/b.py"}, numbered(9)),
    "grep": entry("Grep", {"pattern": "x", "output_mode": "content"}, "a.py:3:x = 1\nb.py:9:y = x"),
    "webfetch": entry("WebFetch", {"url": "https://example.com/a", "prompt": "sum"}, "A page."),
}
"""
Blocks whose rows are in one ink a row (a failed run's, an edit's diff), in two
inks a row (Read's numbers, Grep's locations), and a block with no row the
library sets: a link with a tooltip and prose rows (WebFetch).
"""


@pytest.mark.parametrize("held", SET.values(), ids=SET.keys())
def test_a_blocks_rows_set_by_the_library_are_every_glyph_and_ink_imgui_drew(
    seam: Any, held: ToolEntry
) -> None:
    """
    The same block with its rows ImGui's and with them the library's: every glyph
    on the same pixel in the same ink, the block as tall, and the cursor left
    where it was. So each row's inks -- the error's, the dim lines, a diff's,
    a number's beside its line -- are as they were, and nothing under the block
    moves. A row in the prose face or with a tooltip stays ImGui's.
    """
    block = tool_block.layout(held, live=False)
    imgui_s = Drawn(seam, block, None)
    cache = typeset.ViewCache()
    library_s = Drawn(seam, block, (cache, "b"))
    selectable = [row for row in (*block.head, *block.body) if tool_block._selectable(row)]
    assert bool(cache.keys()) == bool(selectable)
    assert all(cache.views(key) for key in cache.keys()), "every run is the library's"
    assert library_s.rect == imgui_s.rect
    assert library_s.after == imgui_s.after
    assert imgui_s.glyphs and library_s.glyphs == imgui_s.glyphs
    inks = {ink for row in selectable for _, ink, text in row if text.strip()}
    drawn = {ink for _, _, ink in library_s.glyphs}
    assert {tool_block._ink(name).u32 for name in inks} <= drawn


def _point(view: Any, block: int, column: int) -> tuple[float, float]:
    """
    On screen, a quarter into the cell of ``column`` of row ``block`` of a view,
    half way down its line: a caret there is before that column.
    """
    (line,) = view.set_lines(block, block + 1)
    cell = typeset.face_font("CODE").get_font_baked(typeset.body_px()).get_char_advance(ord("x"))
    left, top = view.origin
    return (left + line.left + (column + 0.25) * cell, top + (line.top + line.bottom) / 2)


def _drag(im: Any, draw: Callable[[], None], start: tuple[float, float], end: Any) -> None:
    """A press at ``start``, a move to ``end`` and a release, each a frame of ImGui's input."""
    io = im.get_io()
    io.add_mouse_pos_event(*start)
    draw()
    io.add_mouse_button_event(0, True)
    draw()
    io.add_mouse_pos_event(*end)
    draw()
    io.add_mouse_button_event(0, False)
    draw()


@pytest.mark.parametrize(
    ("held", "first", "last", "expected"),
    [
        (FAILED, (1, 7), (1, 17), "tests/x.py"),
        (FAILED, (1, 0), (3, 1), "FAILED tests/x.py::boom - AssertionError\n\n1"),
        (SET["read"], (1, 0), (2, 3), "   2 line 2\n   3"),
        (SET["edit"], (1, 0), (2, 8), "-change\n+changed"),
    ],
    ids=["within a line", "across a blank line", "across two inks", "across a diff"],
)
def test_a_drag_over_a_blocks_output_selects_exactly_the_characters_drawn(
    seam: Any, held: ToolEntry, first: tuple[int, int], last: tuple[int, int], expected: str
) -> None:
    """
    A drag with ImGui's own input over the body's rows, from one row and column
    to another: what the log's menu copies (``ViewCache.selected``) and what
    Ctrl+C copies (the view's ``copy_as``) are the characters dragged over, a
    blank row empty and one line break between rows.
    """
    block = tool_block.layout(held, live=False)
    cache = typeset.ViewCache()

    def draw() -> None:
        rig.frame(
            seam, lambda: tool_block.draw(block, key="k", faces=_faces(), select=(cache, "b"))
        )

    draw()
    draw()
    key = ("b", "body", 0)
    (view,) = cache.views(key)
    _drag(seam, draw, _point(view, *first), _point(view, *last))
    assert cache.selected(key) == expected
    assert view.copy_as(view) == expected


def test_a_blank_row_is_set_as_a_line_and_copied_as_nothing(seam: Any) -> None:
    """
    The library sets an empty block as nothing: no line and no place in a copy.
    A blank row is a line all the same, and a copy of everything has it empty.
    """
    block = tool_block.layout(FAILED, live=False)
    cache = typeset.ViewCache()
    rig.frame(seam, lambda: tool_block.draw(block, key="k", faces=_faces(), select=(cache, "b")))
    (view,) = cache.views(("b", "body", 0))
    assert len(view.set_lines()) == len(block.body)
    view.select_all()
    assert cache.selected(("b", "body", 0)) == "\n".join(texts(block.body))
    assert texts(block.body)[0] == "", "the case is a blank row"


def test_a_row_the_library_would_not_set_as_written_leaves_its_run_imgui_s(seam: Any) -> None:
    held = entry("Bash", {"command": "printf"}, "zero​width\nplain")
    block = tool_block.layout(held, live=False)
    assert "zero​width" in texts(block.body)
    imgui_s = Drawn(seam, block, None)
    cache = typeset.ViewCache()
    library_s = Drawn(seam, block, (cache, "b"))
    assert cache.views(("b", "head", 0)), "the command is the library's"
    assert not cache.views(("b", "body", 0)), "the output is ImGui's, every row of it"
    assert library_s.glyphs == imgui_s.glyphs and library_s.rect == imgui_s.rect


def test_a_block_drawn_twice_in_a_frame_is_imgui_s_the_second_time(seam: Any) -> None:
    """The log and CONTEXT over one node: the second draw is the rows as ImGui's."""
    block = tool_block.layout(FAILED, live=False)
    cache = typeset.ViewCache()
    heights: list[float] = []

    def twice() -> None:
        for pane in ("log", "context"):
            top = seam.get_cursor_screen_pos().y
            tool_block.draw(block, key=pane, faces=_faces(), select=(cache, "b"))
            heights.append(seam.get_cursor_screen_pos().y - top)

    rig.frame(seam, twice)
    assert heights[0] == heights[1]
    assert len(cache.views(("b", "body", 0))) == 1


def test_in_typeset_a_drag_over_a_block_is_offered_and_copied_by_the_logs_menu(
    seam: Any, block_pane: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The pane gives its blocks the library (``_Blocks.select``) in TYPESET, and its
    menu's "copy selection" copies a block's selection as it copies a run's.
    """
    view = block_pane(TranscriptState(mode=RenderMode.TYPESET))
    view.frames(5)
    views = view.pane.state.block_views
    assert views.keys(), "the blocks' rows are the library's"
    left, top, right, bottom = view.pane.child
    seen = [
        (key, held)
        for key in views.keys()
        if key[1] == "body"
        for held in views.views(key)
        if held.origin is not None and top < held.origin[1] < bottom - 40
    ]
    key, row_view = seen[-1]
    _drag(seam, lambda: view.frames(1), _point(row_view, 1, 0), _point(row_view, 2, 7))
    copied: list[str] = []
    monkeypatch.setattr(view.im, "set_clipboard_text", copied.append)
    real = view.im.menu_item_simple
    io = view.im.get_io()
    io.add_mouse_button_event(1, True)
    view.frames(1)
    # The harness focuses its window every frame, which closes a popup in the
    # frame after it opens: the item is picked in the frame the menu opens.
    monkeypatch.setattr(
        view.im,
        "menu_item_simple",
        lambda label, *r: bool(real(label)) or label == "copy selection",
    )
    io.add_mouse_button_event(1, False)
    view.frames(1)
    rows = [str(text) for text in row_view.texts]
    assert rows[1].startswith("out ") and len(rows[2]) == 7, rows
    assert copied == [f"{rows[1]}\n{rows[2]}"]


def test_a_blocks_views_go_with_its_layout_and_with_the_seam(seam: Any) -> None:
    """
    A block's views are kept while its layout is (``_Blocks.prune``) and no longer,
    and all of them go when the seam is off: views nothing draws, or views of a
    library that stopped.
    """
    snap = session(calls(("a", "one")))
    state = TranscriptState(mode=RenderMode.TYPESET)
    clock = [100.0]
    for _ in range(3):
        rig.frame(seam, lambda: transcript_pane.draw(snap, state, ROOT))
    assert state.block_views.keys() and state.layouts
    assert {cast(tuple[Any, ...], key)[0] for key in state.block_views.keys()} <= set(state.layouts)
    clock[0] += 10.0 * transcript_pane._FEED_KEEP_S

    def let_go() -> None:
        state.prune(seam.get_frame_count(), now=clock[0])
        transcript = snap.get(ROOT).transcript  # type: ignore[union-attr]
        transcript_pane._Blocks(state, ROOT, transcript, synced(transcript), 0, False, 16.0).prune()

    rig.frame(seam, let_go)
    assert state.layouts == {} and not state.block_views.keys()
    for _ in range(2):
        rig.frame(seam, lambda: transcript_pane.draw(snap, state, ROOT))
    assert state.block_views.keys()
    typeset.configure(typeset=False)
    rig.frame(seam, lambda: transcript_pane.draw(snap, state, ROOT))
    assert not state.block_views.keys()


def test_a_block_out_of_sight_while_the_log_narrows_keeps_its_height(seam: Any) -> None:
    """
    A view out of sight rests, claiming the measure it was last drawn at. When a
    scrollbar takes room from the window meanwhile, that is wider than the block,
    and a block whose extent followed the view would grow a scrollbar of its own
    and be that much taller. Its extent is its rows' text, as ImGui's is.
    """
    block = tool_block.layout(entry("Bash", {"command": "tree"}, "a\n├── b\n└── c"), live=False)
    heights: dict[bool, list[float]] = {False: [], True: []}

    def body(selectable: bool, select: Any) -> None:
        tool_block.draw(block, key=f"narrows{selectable}", faces=_faces(), select=select)
        low, high = seam.get_item_rect_min(), seam.get_item_rect_max()
        heights[selectable].append(high.y - low.y)

    for selectable, select in ((False, None), (True, (typeset.ViewCache(), "b"))):
        # In sight, then below the window: the lead makes the window scroll.
        for lead in (0.0, 0.0, 900.0, 900.0, 900.0, 0.0):
            rig.frame(seam, functools.partial(body, selectable, select), lead=lead)
    assert heights[True] == heights[False], heights


# -- a block breaks its lines to its width and does not scroll sideways -----------------
#
# Every row and the caption are broken at the block's right edge, by the library
# where it sets the rows (``views.rows`` with ``wrap``) and by ImGui where it does
# not (``tool_block._flow``); only the expanded viewer, whose clipper takes a row
# as one line, scrolls sideways in its own well.

NARROW = 360.0
WIDE = 690.0
LONG_COMMAND = "gh pr checks 49 -R example/pptmstr --json link,state -q " + " ".join(
    f"'.[{n}] | select(.state==\"FAILURE\")'" for n in range(6)
)
LONG_OUTPUT = "\n".join(
    f"#{n} OPEN base=ui/l-detail-history MERGEABLE/CLEAN https://example.com/runs/{n}"
    for n in range(3)
)
LONG = entry(
    "Bash",
    {"command": LONG_COMMAND, "description": "Show why the PRs failed " * 4},
    LONG_OUTPUT,
)
"""A call whose description, command and every output line are wider than ``NARROW``."""


class Card:
    """
    One block drawn in a child ``wide`` pixels across (or as wide as ``wide`` says
    for each frame), for ``frames`` frames: every glyph quad of it as its left,
    right, top and colour, every quad in the border ink (the rule), the block's
    rectangle, and how far each child the block opens can scroll sideways, by name.
    """

    def __init__(
        self,
        im: Any,
        block: tool_block.Layout,
        select: Any,
        wide: float | Callable[[int], float],
        *,
        frames: int = 3,
        expanded: bool = False,
        viewer: Callable[[], Any] | None = None,
    ) -> None:
        self.glyphs: list[tuple[float, float, float, int]] = []
        self.ruled: list[tuple[float, float, float]] = []
        self.rect = (0.0, 0.0, 0.0, 0.0)
        self.sideways: dict[str, float] = {}
        real = im.end_child

        def end_child() -> None:
            name = str(im.internal.get_current_window().name).rsplit("/", 1)[-1]
            self.sideways[name.split("_", 1)[0]] = float(im.get_scroll_max_x())
            real()

        def body(at: int) -> None:
            width = wide(at) if callable(wide) else wide
            real_begin("##card-dock", im.ImVec2(width, 560.0))
            tool_block.draw(
                block, key="k", faces=_faces(), select=select, expanded=expanded, viewer=viewer
            )
            low, high = im.get_item_rect_min(), im.get_item_rect_max()
            self.rect = (low.x, low.y, high.x, high.y)
            real()

        real_begin = im.begin_child
        im.end_child = end_child
        try:
            for at in range(frames):
                self.sideways.clear()
                rig.frame(im, functools.partial(body, at))
        finally:
            im.end_child = real
        white = im.get_font_tex_uv_white_pixel()
        border = theme.P.border.u32
        lists = im.get_draw_data().cmd_lists
        left, top, right, bottom = self.rect
        for n in range(lists.size()):
            buffer = lists[n].vtx_buffer
            for at in range(0, buffer.size() - 3, 4):
                corners = [buffer[at + k] for k in range(4)]
                xs = [c.pos.x for c in corners]
                ys = [c.pos.y for c in corners]
                if not (left <= min(xs) < right and top < min(ys) < bottom - 1.0):
                    continue
                colour = int(corners[0].col)
                if all(int(c.col) == border for c in corners):
                    self.ruled.append((min(xs), max(xs), min(ys)))
                    continue
                uv = corners[0].uv
                if uv.x == white.x and uv.y == white.y:
                    continue
                self.glyphs.append((min(xs), max(xs), min(ys), colour))
        self.glyphs.sort(key=lambda g: (g[2], g[0]))

    @property
    def tall(self) -> float:
        return self.rect[3] - self.rect[1]

    def lines(self) -> list[list[tuple[float, float, float, int]]]:
        """
        The glyphs a line at a time, top to bottom, each line left to right: a
        glyph's top is where its own shape starts, so a line is the glyphs whose
        tops are within a few pixels of the line's first.
        """
        lines: list[list[tuple[float, float, float, int]]] = []
        for glyph in self.glyphs:
            if lines and glyph[2] - lines[-1][0][2] < 13.0:
                lines[-1].append(glyph)
            else:
                lines.append([glyph])
        return [sorted(line) for line in lines]


def _chars(*texts: str) -> int:
    return sum(len("".join(text.split())) for text in texts)


def _select(on: bool) -> Any:
    return (typeset.ViewCache(), "b") if on else None


@pytest.mark.parametrize("library", [False, True], ids=["imgui", "library"])
def test_a_block_breaks_every_line_to_its_width_and_does_not_scroll_sideways(
    seam: Any, library: bool
) -> None:
    """
    The caption, the command and every output line wider than the block are
    broken inside it: no glyph past its right edge, every glyph drawn, and the
    block scrolls neither itself nor anything inside it sideways.
    """
    block = tool_block.layout(LONG, live=False)
    card = Card(seam, block, _select(library), NARROW)
    left, _, right, _ = card.rect
    assert card.glyphs and max(g[1] for g in card.glyphs) <= right
    assert min(g[0] for g in card.glyphs) >= left
    said = [text for _, _, text in block.caption] + [" · "] * (len(block.caption) - 1)
    assert len(card.glyphs) == _chars(*said, *texts(block.head), *texts(block.body))
    assert len(card.lines()) > len(block.caption) + len(block.head) + len(block.body)
    caption = tool_block._ink("dim").u32
    assert card.lines()[1][0][3] == caption, "the caption is broken onto a second line"
    assert card.sideways.get("##tool") == 0.0, card.sideways


def test_the_librarys_broken_row_hangs_its_continuation_and_copies_as_one_line(
    seam: Any,
) -> None:
    """
    A command broken by the library: its continuation lines start right of its
    first, and a copy of it is the command as given, with no break in it.
    """
    block = tool_block.layout(entry("Bash", {"command": LONG_COMMAND}, "ok"), live=False)
    cache = typeset.ViewCache()
    Card(seam, block, (cache, "b"), NARROW)
    (view,) = cache.views(("b", "head", 0))
    lines = view.set_lines()
    assert len(lines) > 1, "the command is broken"
    assert all(line.left > lines[0].left for line in lines[1:])
    view.select_all()
    assert cache.selected(("b", "head", 0)) == f"$ {LONG_COMMAND}"
    assert view.copy_as(view) == f"$ {LONG_COMMAND}"


def _under(card: Card) -> float:
    """How far the block reaches under the top of its last glyph, the same glyph however set."""
    return card.rect[3] - card.lines()[-1][-1][2]


@pytest.mark.parametrize("library", [False, True], ids=["imgui", "library"])
def test_a_block_whose_lines_are_broken_stands_as_tall_as_they_are(
    seam: Any, library: bool
) -> None:
    """
    The block ends the same distance under its last line whether its rows were
    broken or not, so nothing under it is drawn over or pushed down, and the log's
    list measures the height the block draws.
    """
    block = tool_block.layout(entry("Bash", {"command": "make"}, LONG_OUTPUT), live=False)
    narrow = Card(seam, block, _select(library), NARROW)
    wide = Card(seam, block, _select(library), WIDE)
    assert len(narrow.lines()) > len(wide.lines()), "the narrow block's rows are broken"
    assert _under(narrow) == pytest.approx(_under(wide), abs=0.01)


@pytest.mark.parametrize("library", [False, True], ids=["imgui", "library"])
def test_a_block_takes_its_new_height_when_the_log_narrows(seam: Any, library: bool) -> None:
    """
    Drawn wide, then narrow: two frames on, the block is as tall as one only ever
    drawn narrow, its rows broken again at the new width.
    """
    block = tool_block.layout(entry("Bash", {"command": "make"}, LONG_OUTPUT), live=False)
    moved = Card(seam, block, _select(library), lambda at: WIDE if at < 3 else NARROW, frames=5)
    fresh = Card(seam, block, _select(library), NARROW)
    assert moved.tall == fresh.tall
    assert len(moved.lines()) == len(fresh.lines())
    assert _under(moved) == pytest.approx(_under(fresh), abs=0.01)


def test_imgui_hangs_a_rows_last_span_under_itself_past_its_number(seam: Any) -> None:
    """
    A Read row is a line number and its text in two inks: broken by ImGui, the
    text's continuation starts under the text, not under the number.
    """
    line = "x = some_function_name(argument_one, argument_two, argument_three) + more(n)"
    block = tool_block.layout(
        entry("Read", {"file_path": "/a.py"}, f"     1\t{line}\n"), live=False
    )
    card = Card(seam, block, None, NARROW)
    text, dim = tool_block._ink("text").u32, tool_block._ink("dim").u32
    _, head, *body = card.lines()
    assert {g[3] for g in head} == {text}, "the path"
    (number,) = [g for g in body[0] if g[3] == dim]
    assert len(body) > 1, "the line is broken"
    starts = {min(g[0] for g in ln if g[3] == text) for ln in body}
    assert len(starts) == 1 and starts.pop() > number[1], "every line of it under its first"


@pytest.mark.parametrize("library", [False, True], ids=["imgui", "library"])
def test_a_rule_divides_the_command_from_the_output_and_only_where_there_is_output(
    seam: Any, library: bool
) -> None:
    block = tool_block.layout(entry("Bash", {"command": "make"}, "built\nok"), live=False)
    card = Card(seam, block, _select(library), WIDE)
    (rule,) = card.ruled
    head = [g for g in card.glyphs if g[3] == tool_block._ink("text").u32]
    body = [g for g in card.glyphs if g[3] == tool_block._ink("dim").u32 and g[2] > rule[2]]
    assert head and body
    assert max(g[2] for g in head) < rule[2] < min(g[2] for g in body)
    assert rule[1] - rule[0] > 0.9 * (card.rect[2] - card.rect[0]), "across the block"
    running = tool_block.layout(entry("Bash", {"command": "make"}, answered=False), live=True)
    assert Card(seam, running, _select(library), WIDE).ruled == []


def test_the_expanded_viewer_alone_scrolls_sideways_in_its_own_well(seam: Any) -> None:
    """
    The viewer's clipper takes every row as one line tall, so its rows are not
    broken: a long line scrolls the viewer, and the block around it still does not.
    """
    held = entry("Bash", {"command": "make"}, "y" * 300)
    block = tool_block.layout(held, live=False)
    rows = tool_block.viewer_rows(held)
    card = Card(seam, block, None, NARROW, expanded=True, viewer=lambda: rows)
    assert card.sideways.get("##viewer", 0.0) > NARROW, "the line runs on, a well's width past"
    assert card.sideways.get("##tool") == 0.0, card.sideways
