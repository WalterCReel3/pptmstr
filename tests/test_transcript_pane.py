"""
Transcript pane: the incremental line cache, the filters, and the typeset feed.

No ImGui until the last section. The cache and the feed are where a transcript pane
gets slow or wrong, and they are plain data -- so they can be tested properly rather
than eyeballed in a screenshot. The last section draws the pane in real frames on
the rig ``tests/test_typeset_views.py`` builds: a context, an atlas, no window.
"""

from __future__ import annotations

import time
from collections.abc import Hashable, Iterator
from typing import Any

import pytest

from pptmstr import drawable, fake_driver
from pptmstr.intents import AgentSpawned
from pptmstr.model import NodeId, Snapshot
from pptmstr.store import Store
from pptmstr.theme import P
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui import transcript_pane, typeset, widgets
from pptmstr.ui.transcript_pane import (
    LogRows,
    NodeTranscript,
    RenderMode,
    TranscriptState,
    TypesetFeed,
    _visible,
    copy_text,
    open_fence,
)
from tests import test_typeset_views as rig


@pytest.fixture(autouse=True)
def old_renderer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The seam off for every test that did not ask for it.

    The faces stay loaded from the first typeset test to the end of the module.
    """
    if "seam" not in request.fixturenames:
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)


def sync(cache: NodeTranscript, transcript: Transcript) -> None:
    cache.sync(transcript, transcript.published_length)


def texts(cache: NodeTranscript) -> list[str]:
    return [line.text for line in cache.lines]


# -- line building -------------------------------------------------------------


def test_splits_on_newlines() -> None:
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "one\ntwo\nthree")
    cache = NodeTranscript()
    sync(cache, t)
    assert texts(cache) == ["one", "two", "three"]


def test_streamed_tokens_do_not_each_become_a_line() -> None:
    """
    The whole point of the cache. A token stream appends a few characters at a
    time; if each append started a row, a paragraph would render as a column.
    """
    t = Transcript()
    cache = NodeTranscript()
    for token in ("Hel", "lo ", "wor", "ld"):
        t.append(SegmentKind.OUTPUT, token)
        sync(cache, t)
    assert texts(cache) == ["Hello world"]


def test_a_kind_change_starts_a_new_line() -> None:
    t = Transcript()
    t.append(SegmentKind.REASONING, "thinking")
    t.append(SegmentKind.OUTPUT, "answer")
    cache = NodeTranscript()
    sync(cache, t)
    assert [(ln.kind, ln.text) for ln in cache.lines] == [
        (SegmentKind.REASONING, "thinking"),
        (SegmentKind.OUTPUT, "answer"),
    ]


def test_incremental_sync_matches_a_single_pass() -> None:
    """
    Syncing every frame must produce exactly what syncing once at the end would.
    A drift here shows up as duplicated or missing text under load only.
    """
    chunks = ["alpha\nbeta", " continued\n", "gamma\n", "delta"]

    live = Transcript()
    incremental = NodeTranscript()
    for chunk in chunks:
        live.append(SegmentKind.OUTPUT, chunk)
        sync(incremental, live)

    whole = Transcript()
    whole.append(SegmentKind.OUTPUT, "".join(chunks))
    at_once = NodeTranscript()
    sync(at_once, whole)

    assert texts(incremental) == texts(at_once)


def test_consumed_only_moves_forward() -> None:
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "abc")
    cache = NodeTranscript()
    sync(cache, t)
    before = list(cache.lines)
    # A stale limit from an earlier frame must be a no-op, not a rewind.
    cache.sync(t, 1)
    assert cache.lines == before
    assert cache.consumed == t.published_length


def test_resync_without_new_bytes_is_a_no_op() -> None:
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "one\ntwo")
    cache = NodeTranscript()
    for _ in range(5):
        sync(cache, t)
    assert texts(cache) == ["one", "two"]


def test_pinned_limit_excludes_later_bytes() -> None:
    """I7: a frame renders the prefix it pinned, not whatever arrived since."""
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "visible\n")
    pinned = t.published_length
    t.append(SegmentKind.OUTPUT, "arrived later")
    cache = NodeTranscript()
    cache.sync(t, pinned)
    assert "arrived later" not in "".join(texts(cache))


def test_trailing_newline_leaves_an_empty_line_to_continue() -> None:
    t = Transcript()
    cache = NodeTranscript()
    t.append(SegmentKind.OUTPUT, "first\n")
    sync(cache, t)
    t.append(SegmentKind.OUTPUT, "second")
    sync(cache, t)
    assert texts(cache) == ["first", "second"]


def test_multiline_tool_call_keeps_its_shape() -> None:
    t = Transcript()
    t.append(SegmentKind.TOOL_CALL, "\nBash(command=pytest -q)\n")
    cache = NodeTranscript()
    sync(cache, t)
    assert "Bash(command=pytest -q)" in texts(cache)


# -- filters -------------------------------------------------------------------


def build(*pairs: tuple[SegmentKind, str]) -> NodeTranscript:
    t = Transcript()
    for kind, text in pairs:
        t.append(kind, text)
        t.close_segment()
    cache = NodeTranscript()
    sync(cache, t)
    return cache


def test_reasoning_can_be_hidden() -> None:
    cache = build((SegmentKind.REASONING, "pondering"), (SegmentKind.OUTPUT, "answer"))
    state = TranscriptState(show_reasoning=False)
    assert [ln.text for ln in _visible(state, cache)] == ["answer"]


def test_reasoning_shown_by_default() -> None:
    """Goal #3: reasoning is the thing this tool exists to surface."""
    cache = build((SegmentKind.REASONING, "pondering"), (SegmentKind.OUTPUT, "answer"))
    assert len(_visible(TranscriptState(), cache)) == 2


def test_find_counts_every_match_ignoring_case_and_keeps_every_line() -> None:
    """
    Find marks and does not filter: every line is still drawn, and each match is
    counted where it is, twice on a line that holds it twice.
    """
    cache = build((SegmentKind.OUTPUT, "Alpha\nbeta GAMMA gamma\nGAMMA"))
    lines = _visible(TranscriptState(), cache)
    assert len(lines) == 3
    assert transcript_pane.line_matches(lines, "gamma") == [1, 1, 2]
    assert transcript_pane.line_matches(lines, "") == []
    assert transcript_pane.line_matches(lines, "delta") == []


def test_find_reaches_only_the_lines_the_reasoning_setting_shows() -> None:
    cache = build((SegmentKind.REASONING, "match me"), (SegmentKind.OUTPUT, "match me too"))
    lines = _visible(TranscriptState(show_reasoning=False), cache)
    assert [line.text for line in lines] == ["match me too"]
    assert transcript_pane.line_matches(lines, "match") == [0]


def test_the_find_rows_place_wraps_and_holds_when_the_matches_change() -> None:
    bar = transcript_pane.FindBar()
    bar.step(1)
    assert bar.current == 0 and not bar.reveal, "nothing to step through"
    bar.needle = "x"
    bar.found(3)
    assert bar.status() == "1 of 3"
    bar.step(-1)
    assert bar.current == 2 and bar.reveal and bar.status() == "3 of 3"
    bar.step(1)
    assert bar.current == 0
    bar.current = 2
    bar.found(2)
    assert bar.current == 1, "the last, where there are fewer"
    bar.found(0)
    assert bar.status() == "no matches" and bar.current == 0
    bar.needle = ""
    assert bar.status() == ""


def test_the_escape_the_find_row_took_is_its_own_until_the_key_is_released() -> None:
    """
    Asked once a frame. The press is the row's on its frame, held or not, and on
    every later frame it is still down; the first frame it is up lets it go, and a
    press after that is not the row's however soon it comes.
    """
    bar = transcript_pane.FindBar()
    assert not bar.spent_escape(1, True), "an Escape the row never took"
    bar.show()
    bar.escape(5)
    assert not bar.open
    assert bar.spent_escape(5, True)
    assert bar.spent_escape(6, True) and bar.spent_escape(40, True), "its repeats"
    assert not bar.spent_escape(41, False)
    assert not bar.spent_escape(42, True), "the next press"

    # A press and its release that reach one frame are the row's all the same.
    bar.escape(50)
    assert bar.spent_escape(50, False)
    assert not bar.spent_escape(51, False) and not bar.spent_escape(52, True)


# -- runs and copying ----------------------------------------------------------


def test_a_kind_change_starts_a_new_run() -> None:
    cache = build(
        (SegmentKind.REASONING, "pondering\nstill pondering\n"),
        (SegmentKind.OUTPUT, "the answer\n"),
    )
    assert [line.run for line in cache.lines] == [0, 0, 1]


def test_streamed_tokens_stay_in_one_run() -> None:
    """
    The unit of a copy is what the agent said, not what a socket happened to
    deliver. A run that fragmented per delta would make copy useless on live output.
    """
    t = Transcript()
    cache = NodeTranscript()
    for token in ("Right, ", "here is ", "the plan.\nStep one"):
        t.append(SegmentKind.OUTPUT, token)
        sync(cache, t)
    assert {line.run for line in cache.lines} == {0}


def test_run_text_round_trips_the_lines() -> None:
    cache = build((SegmentKind.TOOL_RESULT, '{\n  "ok": true\n}\n'))
    assert cache.run_text(0) == '{\n  "ok": true\n}'


def test_run_text_keeps_blank_lines() -> None:
    """A paragraph break is structure. Dropping it reflows the paste."""
    cache = build((SegmentKind.OUTPUT, "first\n\nsecond\n"))
    assert cache.run_text(0) == "first\n\nsecond"


def test_run_bounds_are_contiguous_and_cover_every_line() -> None:
    cache = build(
        (SegmentKind.OUTPUT, "a\nb\n"),
        (SegmentKind.TOOL_CALL, "Bash(ls)\n"),
        (SegmentKind.TOOL_RESULT, "one\ntwo\nthree\n"),
    )
    covered = [cache.run_bounds(run) for run in range(len(cache.run_starts))]
    assert covered == [(0, 2), (2, 3), (3, 6)]


def test_run_text_ignores_the_filters() -> None:
    """
    Copying a run yields what the agent emitted, not the subset the reasoning
    setting is showing.
    """
    cache = build((SegmentKind.REASONING, "pondering\n"), (SegmentKind.OUTPUT, "alpha\nbeta\n"))
    state = TranscriptState(show_reasoning=False)
    assert [line.text for line in _visible(state, cache)] == ["alpha", "beta"]
    assert cache.run_text(0) == "pondering"


def test_copy_visible_follows_the_filters() -> None:
    """The other half of the trade: the button next to the filters obeys them."""
    cache = build((SegmentKind.REASONING, "pondering\n"), (SegmentKind.OUTPUT, "answer\n"))
    state = TranscriptState(show_reasoning=False)
    assert copy_text(_visible(state, cache)) == "answer"


def test_an_unknown_run_is_empty_rather_than_an_error() -> None:
    """
    The context menu latches a run index and can outlive it -- the operator can
    switch node between the right-click and the menu item. Empty beats a traceback
    on the frame path.
    """
    cache = build((SegmentKind.OUTPUT, "a\n"))
    assert cache.run_text(7) == ""
    assert cache.run_bounds(-1) == (0, 0)


def test_a_run_survives_a_segment_split_mid_line() -> None:
    """
    close_segment() can split two same-kind segments in the middle of a line, and
    sync() extends one Line across the split. A run is therefore a maximal same-kind
    span, not a segment -- pinned here because it is the one case where the two
    definitions disagree.
    """
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "half a ")
    t.close_segment()
    t.append(SegmentKind.OUTPUT, "line\n")
    cache = NodeTranscript()
    sync(cache, t)
    assert texts(cache) == ["half a line"]
    assert cache.run_starts == [0]


# -- cache lifetime ------------------------------------------------------------


def test_caches_are_pruned_when_unused() -> None:
    """
    The largest thing this UI holds. One cache per node ever selected is how a long
    session becomes a memory leak.
    """
    state = TranscriptState()
    state.prune(1, now=0.0)
    state.cache_for(("a", None))
    state.cache_for(("b", None))
    assert len(state.caches) == 2

    for frame in range(2, 200):
        state.prune(frame, now=frame / 60.0)
        state.cache_for(("a", None))

    assert ("a", None) in state.caches
    assert ("b", None) not in state.caches


def test_prune_keeps_recently_touched_caches() -> None:
    state = TranscriptState()
    state.prune(1, now=0.0)
    state.cache_for(("a", None))
    state.prune(5, now=4.0 / 60.0)
    assert ("a", None) in state.caches


# -- cost ----------------------------------------------------------------------


def test_steady_state_sync_is_proportional_to_new_output() -> None:
    """
    The property the pane rests on: appending to a large transcript must not cost
    more than appending to a small one. Re-splitting the whole buffer each frame
    would make a long-running agent progressively freeze the UI.
    """
    t = Transcript()
    cache = NodeTranscript()
    for i in range(4000):
        t.append(SegmentKind.OUTPUT, f"line {i}\n")
    sync(cache, t)
    assert len(cache.lines) >= 4000

    started = time.perf_counter()
    for i in range(200):
        t.append(SegmentKind.OUTPUT, f"tail {i}\n")
        sync(cache, t)
    elapsed = time.perf_counter() - started

    # Generous: this is a regression guard against O(n) per frame, not a benchmark.
    # An O(n) implementation takes seconds here.
    assert elapsed < 1.0, f"200 incremental syncs took {elapsed:.2f}s"


def test_a_trailing_newline_does_not_emit_a_blank_row() -> None:
    """
    Regression: "a\\n" splits to ["a", ""], and emitting that empty tail as a row
    double-spaced the whole transcript. A newline terminates a line rather than
    starting a blank one.
    """
    t = Transcript()
    t.append(SegmentKind.REASONING, "Working out where to start.\n")
    t.append(SegmentKind.OUTPUT, "Right, here is the plan.\n")
    cache = NodeTranscript()
    sync(cache, t)
    assert texts(cache) == ["Working out where to start.", "Right, here is the plan."]


def test_a_bare_newline_is_still_a_blank_line() -> None:
    """Deliberate blank lines in output must survive -- only the phantom tail goes."""
    t = Transcript()
    t.append(SegmentKind.OUTPUT, "a\n\nb\n")
    cache = NodeTranscript()
    sync(cache, t)
    assert texts(cache) == ["a", "", "b"]


def test_continuation_stops_at_a_newline_boundary() -> None:
    """
    A chunk ending in a newline closes its line, so the next chunk of the same kind
    starts a new one rather than being glued onto the previous sentence.
    """
    t = Transcript()
    cache = NodeTranscript()
    t.append(SegmentKind.OUTPUT, "finished.\n")
    sync(cache, t)
    t.append(SegmentKind.OUTPUT, "new thought")
    sync(cache, t)
    assert texts(cache) == ["finished.", "new thought"]


# -- the typeset feed: plain data ------------------------------------------------


def fed(*pairs: tuple[SegmentKind, str]) -> tuple[TypesetFeed, NodeTranscript, Transcript]:
    t = Transcript()
    for kind, text in pairs:
        t.append(kind, text)
    cache = NodeTranscript()
    sync(cache, t)
    feed = TypesetFeed()
    feed.advance(cache)
    return feed, cache, t


def shown(feed: TypesetFeed) -> list[tuple[SegmentKind, str]]:
    """Every run the feed holds, closed then open, as (kind, text as fed)."""
    runs = [(run.kind, run.text) for run in feed.runs]
    if feed.open is not None:
        runs.append((feed.open.kind, feed.open.text))
    return runs


def parts_of(feed: TypesetFeed, show_reasoning: bool = True) -> list[typeset.Part]:
    """The parts of every generation, oldest first."""
    return [part for held in feed.generations for part in held.parts(show_reasoning)]


def accounted(feed: TypesetFeed) -> int:
    """Every line the feed says it has passed: skipped, held closed, or open."""
    return feed.skipped + feed.held + (feed.open.lines if feed.open is not None else 0)


def test_prose_is_markdown_a_prompt_is_as_written_and_the_rest_is_wrapped() -> None:
    """
    A tool result is full of ``_`` and ``*``. Read as markdown it would lose them
    and gain emphasis nobody wrote. A prompt is what was sent, in the prose role:
    every character of it, the ``>`` that marks it as the operator's included.
    A tool line no entry holds, an error and a compaction are as written too, and
    broken at the pane's edge (never a line the log scrolls sideways to).
    """
    feed, _, _ = fed(
        (SegmentKind.REASONING, "thinking *hard*\n"),
        (SegmentKind.OUTPUT, "# Title\n"),
        (SegmentKind.TOOL_CALL, "\nRead(file_path=a_b.py)\n"),
        (SegmentKind.TOOL_RESULT, '{"__init__": "*x*"}\n'),
        (SegmentKind.ERROR, "boom\n"),
        (SegmentKind.SYSTEM, "> again\n"),
        (SegmentKind.COMPACTION, "compacted\n"),
        (SegmentKind.OUTPUT, "tail"),
    )
    parts = parts_of(feed)
    assert [(part.kind, part.colour) for part in parts] == [
        (typeset.Kind.MARKDOWN, "text_dim"),
        (typeset.Kind.MARKDOWN, None),
        (typeset.Kind.WRAPPED_EXACT, "accent"),
        (typeset.Kind.WRAPPED_EXACT, "diff_context"),
        (typeset.Kind.WRAPPED_EXACT, "danger"),
        (typeset.Kind.WRAPPED_EXACT, "text_dim"),
        (typeset.Kind.WRAPPED_EXACT, "warn"),
    ]
    assert parts[5] == typeset.Part(
        "> again", typeset.Kind.WRAPPED_EXACT, "text_dim", role=typeset.Role.PROSE
    )
    # Literal text is exactly what was written, less the newlines around it.
    assert parts[2].text == "Read(file_path=a_b.py)"
    assert parts[3].text == '{"__init__": "*x*"}'
    assert feed.open is not None and feed.open.kind is SegmentKind.OUTPUT
    assert feed.open.text == "tail"


def test_a_kind_change_closes_the_open_run_and_an_open_fence_with_it() -> None:
    """
    One unbalanced fence in a model message must not style the rest of the session
    as code: the fence ends with the run it was opened in.
    """
    feed, _, _ = fed(
        (SegmentKind.OUTPUT, "before\n```py\nx = 1\n"),
        (SegmentKind.TOOL_CALL, "Bash(ls)\n"),
        (SegmentKind.OUTPUT, "after the tool, *prose* again\n"),
    )
    assert [part.text for part in parts_of(feed)] == ["before\n```py\nx = 1\n", "Bash(ls)"]
    assert feed.open is not None
    assert feed.open.text == "after the tool, *prose* again\n"
    assert open_fence(feed.open.text.split("\n")) is None


def test_the_feed_is_the_same_however_the_bytes_were_chunked() -> None:
    script = [
        (SegmentKind.REASONING, "plan\nmore plan\n"),
        (SegmentKind.OUTPUT, "# Title\n\nSome *prose* here\nand more.\n\n```py\nx = 1\n```\n"),
        (SegmentKind.TOOL_CALL, "Read(x)\n"),
        (SegmentKind.OUTPUT, "the end, with no newline"),
    ]
    whole, _, _ = fed(*script)

    t = Transcript()
    cache = NodeTranscript()
    feed = TypesetFeed()
    for kind, text in script:
        for start in range(0, len(text), 3):
            t.append(kind, text[start : start + 3])
            sync(cache, t)
            feed.advance(cache)
            # A frame with nothing new in between, as most frames are.
            feed.advance(cache)
    assert shown(feed) == shown(whole)
    # A closed literal run is held without the newlines around it.
    assert shown(feed) == [script[0], script[1], (SegmentKind.TOOL_CALL, "Read(x)"), script[3]]
    assert [run.lines for run in feed.runs] == [2, 8, 1]
    assert accounted(feed) == feed.next_line == 11


def test_a_line_left_open_by_a_kind_change_is_ended() -> None:
    """
    The next run starts a new line whether or not this one ended in a newline, so
    the run that is closing gets the newline its last line never had.
    """
    t = Transcript()
    cache = NodeTranscript()
    feed = TypesetFeed()
    t.append(SegmentKind.OUTPUT, "half a li")
    sync(cache, t)
    feed.advance(cache)
    assert feed.open is not None and feed.open.text == "half a li"
    t.append(SegmentKind.OUTPUT, "ne")
    t.append(SegmentKind.ERROR, "boom")
    sync(cache, t)
    feed.advance(cache)
    assert shown(feed) == [(SegmentKind.OUTPUT, "half a line\n"), (SegmentKind.ERROR, "boom")]


def test_the_parts_are_one_object_until_a_run_closes_or_the_filter_moves() -> None:
    """
    The seam compares nothing when it is handed the same sequence, and compares
    every part when it is not. A new tuple a frame would be the second, every frame.
    """
    t = Transcript()
    cache = NodeTranscript()
    feed = TypesetFeed()
    t.append(SegmentKind.REASONING, "plan\n")
    t.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    t.append(SegmentKind.OUTPUT, "answer ")
    sync(cache, t)
    feed.advance(cache)
    (held,) = feed.generations
    first = held.parts(True)
    assert len(first) == 2

    for token in ("is ", "forty ", "two\n"):
        t.append(SegmentKind.OUTPUT, token)
        sync(cache, t)
        feed.advance(cache)
        assert held.parts(True) is first

    without = held.parts(False)
    assert [part.text for part in without] == ["Read(x)"]
    assert held.parts(False) is without
    # One run for each part, so a block can be traced to the run it came from.
    assert [run.run for run in held.shown(False)] == [1]

    t.append(SegmentKind.TOOL_CALL, "Bash(ls)\n")
    sync(cache, t)
    feed.advance(cache)
    assert feed.generations == [held]
    grown = held.parts(True)
    assert grown is not first and len(grown) == 3
    # The parts that were there are the same objects: the seam finds them built.
    assert all(a is b for a, b in zip(grown, first, strict=False))


def test_hidden_reasoning_is_left_out_closed_or_open() -> None:
    feed, _, _ = fed(
        (SegmentKind.REASONING, "first thought\n"),
        (SegmentKind.OUTPUT, "said\n"),
        (SegmentKind.REASONING, "second thought, still arriving"),
    )
    assert feed.shown_open(True) is feed.open
    assert feed.shown_open(False) is None
    assert feed.visible_text(True) == "first thought\nsaid\nsecond thought, still arriving"
    assert feed.visible_text(False) == "said"


def test_a_long_transcript_is_typeset_from_its_last_window_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Layout is paid per line on the frame a node is first shown. Unbounded, that
    frame is seconds on a long session; bounded silently, the operator cannot know
    there is more.
    """
    monkeypatch.setattr(transcript_pane, "_TYPESET_WINDOW", 5)
    pairs = [(SegmentKind.OUTPUT, f"paragraph {n}\n") for n in range(8)]
    pairs.insert(4, (SegmentKind.TOOL_CALL, "Read(x)\n"))
    feed, cache, _ = fed(*pairs)
    assert len(cache.lines) == 9
    assert feed.skipped == 4
    # The last five lines: the tool call, then paragraphs 4 to 7.
    assert shown(feed) == [
        (SegmentKind.TOOL_CALL, "Read(x)"),
        (SegmentKind.OUTPUT, "paragraph 4\nparagraph 5\nparagraph 6\nparagraph 7\n"),
    ]
    assert accounted(feed) == 9


def test_a_window_that_starts_inside_a_fence_reopens_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Cut inside a fence, the code would be set as prose and the closing fence would
    open one over everything after it.
    """
    monkeypatch.setattr(transcript_pane, "_TYPESET_WINDOW", 3)
    feed, _, _ = fed(
        (SegmentKind.OUTPUT, "intro\n```python\na = 1\nb = 2\nc = 3\n```\nafter\n"),
    )
    assert feed.skipped == 4
    assert feed.open is not None
    assert feed.open.text == "```python\nc = 3\n```\nafter\n"
    assert open_fence(feed.open.text.split("\n")) is None
    # The line put back to open the fence is not one of the transcript's.
    assert feed.open.lines == 3


def test_a_window_that_starts_outside_a_fence_adds_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(transcript_pane, "_TYPESET_WINDOW", 2)
    feed, _, _ = fed((SegmentKind.OUTPUT, "```sh\nls\n```\none\ntwo\n"))
    assert feed.open is not None and feed.open.text == "one\ntwo\n"


def test_a_burst_larger_than_the_window_restarts_the_feed_at_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A sub-agent's whole message arrives at once. What is skipped must be above
    everything shown, so the row that announces it is true: nothing typeset before
    the burst is kept with a hole after it.
    """
    monkeypatch.setattr(transcript_pane, "_TYPESET_WINDOW", 4)
    feed, cache, t = fed((SegmentKind.OUTPUT, "early\n"), (SegmentKind.TOOL_CALL, "Read(x)\n"))
    assert feed.skipped == 0 and len(feed.runs) == 1
    t.append(SegmentKind.TOOL_RESULT, "".join(f"row {n}\n" for n in range(10)))
    sync(cache, t)
    feed.advance(cache)
    assert feed.skipped == 8
    assert shown(feed) == [(SegmentKind.TOOL_RESULT, "row 6\nrow 7\nrow 8\nrow 9\n")]
    assert feed.generations == []


@pytest.mark.parametrize(
    ("lines", "opener"),
    [
        (["text", "```py", "x"], "```py"),
        (["```py", "x", "```", "after"], None),
        (["~~~", "```", "still code"], "~~~"),
        (["````", "```", "still code"], "````"),
        (["```a`b", "not a fence: a backtick in the info string"], None),
        (["    ```", "indented four: code, not a fence"], None),
        (["```", "x", "``` trailing", "an info string cannot close"], "```"),
    ],
)
def test_open_fence(lines: list[str], opener: str | None) -> None:
    assert open_fence(lines) == opener


# -- the typeset feed: what it holds ---------------------------------------------


def alternating(runs: int) -> list[tuple[SegmentKind, str]]:
    """``runs`` runs, two lines of prose and one of tool call by turns."""
    return [
        (
            (SegmentKind.OUTPUT, f"Paragraph {n}, first line.\nIts second line.\n")
            if n % 2 == 0
            else (SegmentKind.TOOL_CALL, f"Read(file_{n}.py)\n")
        )
        for n in range(runs)
    ]


def test_closed_runs_fill_one_generation_and_then_start_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A generation is what the feed can drop whole, so it must not be the whole feed.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 6)
    feed, _, _ = fed(*alternating(13))
    # Three lines a pair of runs: a generation takes runs until it holds six.
    assert [[run.run for run in held.runs] for held in feed.generations] == [
        [0, 1, 2, 3],
        [4, 5, 6, 7],
        [8, 9, 10, 11],
    ]
    assert [held.lines for held in feed.generations] == [6, 6, 6]
    assert len({held.key for held in feed.generations}) == 3
    assert feed.held == 18 and accounted(feed) == feed.next_line == 20


def test_the_oldest_generation_is_dropped_past_the_bound_and_its_lines_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The window bounds one ``advance``. Without a bound on the feed, a transcript
    watched while it streams holds every run it was ever shown.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 6)
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", 12)
    feed, _, _ = fed(*alternating(13))
    oldest, rows = feed.generations[0], LogRows()
    rows.heights.measured[oldest.key] = 77.0
    # One a call, and not below the bound.
    assert transcript_pane._trim(feed, rows) == 77.0
    assert feed.skipped == 6 and feed.held == 12
    assert oldest not in feed.generations
    assert transcript_pane._trim(feed, rows) == 0.0
    assert len(feed.generations) == 2
    assert accounted(feed) == feed.next_line
    # Never drawn, it took the room its estimate gave it in the window's tops.
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", 6)
    rows.heights.keys, rows.heights.tops = [feed.generations[0].key], [0.0, 123.0]
    assert transcript_pane._trim(feed, rows) == 123.0


def test_a_generation_on_screen_is_kept_until_the_feed_holds_twice_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Dropping the oldest lines takes them from under an operator who scrolled up to
    read them. That is put off, and not for ever. On screen in the other log
    showing the session is on screen.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 6)
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", 8)
    feed, _, _ = fed(*alternating(9))
    assert feed.held == 12
    oldest = feed.generations[0].key
    rows = feed.logs[1] = LogRows()
    other = feed.logs[2] = LogRows(drawn=[oldest])
    assert transcript_pane._trim(feed, rows) == 0.0 and feed.skipped == 0

    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", 5)
    rows.heights.measured[oldest] = 40.0
    other.heights.measured[oldest] = 30.0
    assert transcript_pane._trim(feed, rows) == 40.0 and feed.skipped == 6
    assert oldest not in other.heights.measured


def test_the_only_generation_is_never_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", 2)
    feed, _, _ = fed(*alternating(5))
    assert len(feed.generations) == 1 and feed.held > 2
    assert transcript_pane._trim(feed, LogRows()) == 0.0
    assert len(feed.generations) == 1


# -- the typeset feed: lifetime --------------------------------------------------


def test_a_feed_outlives_its_line_cache_and_is_not_fed_the_same_text_twice() -> None:
    """
    The line cache is dropped two seconds after a node was last shown and built
    again on return. A feed whose cursor went back to zero with it would hand every
    line to a run that already has them.
    """
    t = Transcript()
    t.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    t.append(SegmentKind.OUTPUT, "one\ntwo\nthr")
    node: NodeId = ("a", None)
    state = TranscriptState()
    state.prune(1, now=100.0)
    cache = state.cache_for(node)
    sync(cache, t)
    feed = state.feed_for(node)
    feed.advance(cache)
    assert feed.open is not None and feed.open.text == "one\ntwo\nthr"

    state.prune(2, now=100.0 + transcript_pane._CACHE_KEEP_S + 0.1)
    assert node not in state.caches
    assert state.feeds[node] is feed

    t.append(SegmentKind.OUTPUT, "ee\nfour\n")
    rebuilt = state.cache_for(node)
    assert rebuilt is not cache
    sync(rebuilt, t)
    again = state.feed_for(node)
    assert again is feed
    again.advance(rebuilt)
    assert feed.open.text == "one\ntwo\nthree\nfour\n"
    assert len(feed.runs) == 1


@pytest.mark.parametrize("fps", [9.0, 60.0, 144.0])
def test_a_feed_and_a_line_cache_are_kept_for_seconds_whatever_the_frame_rate(fps: float) -> None:
    """
    The application idles at nine frames a second and works at sixty. A lifetime
    counted in frames is a minute at one rate and nearly seven at the other.
    """
    state = TranscriptState()
    state.prune(0, now=50.0)
    state.cache_for(("a", None))
    state.feed_for(("a", None))
    gone: dict[str, float] = {}
    frame = 0
    while len(gone) < 2:
        frame += 1
        elapsed = frame / fps
        state.prune(frame, now=50.0 + elapsed)
        if ("a", None) not in state.caches:
            gone.setdefault("cache", elapsed)
        if ("a", None) not in state.feeds:
            gone.setdefault("feed", elapsed)
        assert elapsed < 600.0
    assert gone["cache"] == pytest.approx(transcript_pane._CACHE_KEEP_S, abs=2.0 / fps)
    assert gone["feed"] == pytest.approx(transcript_pane._FEED_KEEP_S, abs=2.0 / fps)


def test_a_node_being_shown_keeps_its_feed_and_one_that_is_not_loses_it() -> None:
    state = TranscriptState()
    state.prune(1, now=10.0)
    state.feed_for(("a", None))
    state.feed_for(("b", None))
    horizon = transcript_pane._FEED_KEEP_S
    state.prune(2, now=10.0 + horizon - 1.0)
    state.feed_for(("a", None))
    state.prune(3, now=10.0 + horizon)
    assert set(state.feeds) == {("a", None), ("b", None)}
    state.prune(4, now=10.0 + horizon + 0.5)
    assert set(state.feeds) == {("a", None)}


def test_the_clock_is_the_monotonic_one_when_none_is_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The application passes a frame number and no clock. The wiring: with the real
    clock a cache shown this frame is kept and one last shown long ago is not.
    """
    state = TranscriptState()
    state.prune(1)
    assert state.now == pytest.approx(time.monotonic(), abs=1.0)
    state.cache_for(("a", None))
    state.caches[("b", None)] = NodeTranscript(last_shown=state.now - 3600.0)
    state.prune(2)
    assert set(state.caches) == {("a", None)}


def test_a_feed_ahead_of_its_lines_starts_again() -> None:
    """
    Fewer lines than were fed is another transcript under the same node. Nothing
    from the old one may stay on screen above the new one.
    """
    feed, _, _ = fed((SegmentKind.OUTPUT, "a\nb\nc\n"), (SegmentKind.TOOL_CALL, "Read(x)\n"))
    assert feed.next_line == 4
    other = Transcript()
    other.append(SegmentKind.OUTPUT, "new\n")
    cache = NodeTranscript()
    sync(cache, other)
    feed.advance(cache)
    assert shown(feed) == [(SegmentKind.OUTPUT, "new\n")]
    assert feed.skipped == 0


# -- the mode --------------------------------------------------------------------


def test_the_log_is_typeset_with_the_seam_and_wrapped_lines_without(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    No renderer is chosen: TYPESET where the seam draws, and the pane as it was
    before there was a seam where it does not. Reasoning is shown to begin with.
    """
    state = TranscriptState()
    assert state.mode is None and state.show_reasoning
    assert state.shown_mode() is RenderMode.WRAP
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: True)
    assert state.shown_mode() is RenderMode.TYPESET is transcript_pane.DEFAULT_MODE
    assert state.mode is None, "the default is derived and never written back"


def test_a_draw_that_names_reasoning_is_what_tells_the_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    ``Settings.show_reasoning`` reaches the pane through the draw, before the early
    return for a pane with nothing selected; a draw that names none leaves it.
    """
    state = TranscriptState()
    snap = Store().snapshot()
    monkeypatch.setattr(transcript_pane.imgui, "text_disabled", lambda text: None)

    transcript_pane.draw(snap, state, None, show_reasoning=False)
    assert state.show_reasoning is False
    transcript_pane.draw(snap, state, None)
    assert state.show_reasoning is False
    transcript_pane.draw(snap, state, None, show_reasoning=True)
    assert state.show_reasoning is True


def test_a_chosen_mode_is_drawn_and_typeset_only_while_the_seam_can_draw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Without the seam TYPESET is WRAP. The operator's choice is not overwritten by
    that, so the seam coming back returns them to it.
    """
    state = TranscriptState(mode=RenderMode.TYPESET)
    assert state.shown_mode() is RenderMode.WRAP
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: True)
    assert state.shown_mode() is RenderMode.TYPESET
    assert state.mode is RenderMode.TYPESET
    for chosen in (RenderMode.RAW, RenderMode.WRAP):
        state.mode = chosen
        assert state.shown_mode() is chosen
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
        assert state.shown_mode() is chosen
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: True)


# -- the pane, drawn -------------------------------------------------------------

ROOT: NodeId = ("s1", None)
LAST_LINE = "should that stay with its caller?"
STOPPED = "imtypeset stopped: the library said no"


def session(transcript: Transcript) -> Snapshot:
    """One root session."""
    store = Store()
    store.apply(
        AgentSpawned(
            node_id=ROOT,
            parent=None,
            task="the session the test draws",
            model="claude-sonnet-5",
            started_at=0.0,
            cwd="/x",
            transcript=transcript,
        )
    )
    return store.snapshot()


def typeset_state(**fields: Any) -> TranscriptState:
    return TranscriptState(mode=RenderMode.TYPESET, **fields)


def open_stream(state: TranscriptState) -> Any:
    feed = state.feeds[ROOT]
    assert feed.open is not None
    return typeset.stream(feed.views, ("open", feed.open.run))


def report() -> Transcript:
    """The fake fleet's settled session: every kind, and the markdown report."""
    transcript = Transcript()
    for kind, text in fake_driver._REPORT_SCRIPT:
        transcript.append(kind, text)
    return transcript


def draw(im: Any, snap: Snapshot, state: TranscriptState) -> None:
    rig.frame(im, lambda: transcript_pane.draw(snap, state, ROOT))


@pytest.fixture(autouse=True)
def log_at_its_top(request: pytest.FixtureRequest) -> None:
    """
    Every test with the seam draws the log in the one child window, and ImGui keeps
    its scroll from the test before: each starts as a log just opened, at its top.
    """
    if "seam" in request.fixturenames:
        draw(request.getfixturevalue("seam"), session(Transcript()), typeset_state())


def only_log(feed: TypesetFeed) -> LogRows:
    """
    How the one log a test draws in draws the feed.
    """
    (rows,) = feed.logs.values()
    return rows


def is_literal(view: Any) -> bool:
    """
    Whether a view of the library's holds one literal run: one host code block.
    """
    return len(view.blocks) == 1 and isinstance(view.blocks[0], rig.imscribe.MarkdownCode)


def block_texts(feed: TypesetFeed) -> list[str]:
    """
    What the feed's views were handed to set, top to bottom: each block of a view
    of the library's and each literal run whole, the generations and then the
    open run.
    """
    keys = [held.key for held in feed.generations if held.key in feed.views]
    if feed.open is not None and ("open", feed.open.run) in feed.views:
        keys.append(("open", feed.open.run))
    assert set(keys) == set(feed.views.keys()), "a view nothing draws is held"
    return [text for key in keys for text in feed.views.texts(key)]


def paragraphs(count: int, tag: str) -> str:
    """``count`` paragraphs of three source lines each, no two alike."""
    return "".join(
        f"Paragraph {n} of {tag}, long enough to be broken over more than one line of the pane.\n"
        f"Its second line says a little more about {tag} and about {n}.\n\n"
        for n in range(count)
    )


def library_views_drawn(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """
    Every view of the library's that is drawn from here on, by ``id``: a stream
    view's draw goes through a settled view's.
    """
    drawn: set[int] = set()
    for kind in (rig.imscribe.TypesetView, rig.imscribe.TypesetStreamView):
        real = kind.draw

        def spy(self: Any, _real: Any = real, **given: Any) -> bool:
            drawn.add(id(self))
            return bool(_real(self, **given))

        monkeypatch.setattr(kind, "draw", spy)
    return drawn


def test_the_settled_report_is_one_document_and_the_open_run_and_shows_all_of_it(
    seam: Any,
) -> None:
    """
    Closed runs under one key, the open run under another: not a key per run.
    And nothing a markdown reader would hide is hidden: the report has a tag, a
    generic, an unclosed comment opener and a ``<details>`` line with more below it.
    """
    state = typeset_state()
    snap = session(report())
    draw(seam, snap, state)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    (held,) = feed.generations
    assert feed.open is not None
    assert set(feed.views.keys()) == {held.key, ("open", feed.open.run)}
    assert feed.skipped == 0
    for key in feed.views.keys():
        assert feed.views.unbuilt(key) == 0, key
    # Every markdown run is a view of its own; a run set as written is a code block's.
    markdown = [run for run in held.runs if run.parts[0].kind is typeset.Kind.MARKDOWN]
    prose = [view for view in feed.views.views(held.key) if not is_literal(view)]
    assert markdown and len(prose) == len(markdown)
    text = "\n".join(block_texts(feed))
    for needle in ("<lead>", "Optional<int>", "<!--", "<details>", LAST_LINE):
        assert needle in text, needle
    assert text.rstrip().endswith(LAST_LINE)


def test_identifiers_keep_their_underscores_and_dollars_are_not_math(seam: Any) -> None:
    """
    ``__init__`` set as a bold "init" is the defect the old renderer disabled
    underscore emphasis to avoid, and ``$PATH=$HOME`` is a shell line, not a formula.
    """
    state = typeset_state()
    draw(seam, session(report()), state)
    text = "\n".join(block_texts(state.feeds[ROOT]))
    for needle in ("__init__", "__post_init__", "foo_bar_baz", "parse_line_1", "$PATH=$HOME/bin"):
        assert needle in text, needle


def test_a_report_streamed_a_token_a_frame_ends_as_the_settled_one(seam: Any) -> None:
    """
    The same blocks, once each, whether the report was there on the first frame or
    arrived in pieces across four hundred of them.
    """
    settled = typeset_state()
    draw(seam, session(report()), settled)

    transcript = Transcript()
    snap = session(transcript)
    streamed = typeset_state()
    for kind, text in fake_driver._REPORT_SCRIPT:
        step = 23 if kind in (SegmentKind.OUTPUT, SegmentKind.REASONING) else len(text)
        for start in range(0, len(text), step):
            transcript.append(kind, text[start : start + step])
            draw(seam, snap, streamed)
    feed = streamed.feeds[ROOT]
    assert block_texts(feed) == block_texts(settled.feeds[ROOT])
    assert LAST_LINE in block_texts(feed)[-1]
    assert accounted(feed) == feed.next_line


def test_returning_to_a_pruned_node_keeps_its_views_and_feeds_nothing_twice(seam: Any) -> None:
    state = typeset_state()
    snap = session(report())
    state.prune(1, now=5.0)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    before = block_texts(feed)
    held = {key: feed.views.views(key) for key in feed.views.keys()}
    assert all(held.values())

    state.prune(2, now=5.0 + transcript_pane._CACHE_KEEP_S + 0.1)
    assert ROOT not in state.caches
    draw(seam, snap, state)
    assert state.feeds[ROOT] is feed
    assert {key: feed.views.views(key) for key in feed.views.keys()} == held
    assert block_texts(feed) == before


def test_the_stream_does_not_scroll_the_pane_follow_has_one_owner(seam: Any) -> None:
    """
    ``widgets.follow_tail`` pins the pane and lets go on an upward wheel. A stream
    that also followed would pull the view back on the frame the pane let go.
    """
    state = typeset_state()
    draw(seam, session(report()), state)
    assert open_stream(state).view is not None
    assert open_stream(state).following is False


def test_hiding_reasoning_redraws_without_it_and_shows_all_of_it_again(seam: Any) -> None:
    """
    An open reasoning run that is hidden has no view. Shown again, it is set
    with everything that arrived meanwhile.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.REASONING, "A closed thought.\n")
    transcript.append(SegmentKind.OUTPUT, "Said aloud.\n")
    transcript.append(SegmentKind.REASONING, "An open thou")
    snap = session(transcript)
    state = typeset_state(show_reasoning=False)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    assert block_texts(feed) == ["Said aloud."]

    transcript.append(SegmentKind.REASONING, "ght, finished.\n")
    draw(seam, snap, state)
    assert block_texts(feed) == ["Said aloud."]
    state.show_reasoning = True
    draw(seam, snap, state)
    assert block_texts(feed) == ["A closed thought.", "Said aloud.", "An open thought, finished."]


def test_with_the_seam_off_the_pane_draws_as_it_did(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The other half of the wiring: nothing reaches the seam, no feed is made, and
    the mode drawn is WRAP, for a state nobody chose a mode in and for one left in
    TYPESET.
    """
    calls: list[str] = []
    for name in ("document", "stream", "plain"):
        monkeypatch.setattr(typeset, name, lambda *a, _name=name, **k: calls.append(_name))
    wrapped: list[str] = []
    real = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        wrapped.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    for state in (TranscriptState(), typeset_state()):
        wrapped.clear()
        draw(imgui, session(report()), state)
        assert calls == [] and state.feeds == {}
        assert state.shown_mode() is RenderMode.WRAP
        assert any(LAST_LINE in text for text in wrapped)


def test_a_feed_does_not_outlive_the_seam(seam: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A feed holds the library's views. Switched off, the pane lets them go in its
    next frame and does not wait the minute a feed is kept for; switched on again
    the lines are set again, all of them.
    """
    # Held at its top, where the window meets the generation: at the foot it does not.
    monkeypatch.setattr(transcript_pane, "_handle_scroll", lambda _: seam.set_scroll_y(0.0))
    state = typeset_state()
    snap = session(report())
    draw(seam, snap, state)
    before = block_texts(state.feeds[ROOT])
    with monkeypatch.context() as off:
        off.setattr(typeset, "enabled", lambda pane=None: False)
        draw(seam, snap, state)
        assert state.feeds == {}
    draw(seam, snap, state)
    assert block_texts(state.feeds[ROOT]) == before


def test_the_frame_the_library_stops_in_says_so_and_the_next_is_wrapped_lines(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The library can stop inside a draw, with the pane already in its typeset
    branch. That frame says why where the text would be; the next is the pane's
    own renderer with every line, and no view of the stopped library is kept.
    """
    from imscribe import typesetter

    state = typeset_state()
    snap = session(report())
    draw(seam, snap, state)
    assert state.shown_mode() is RenderMode.TYPESET

    said: list[str] = []
    wrapped: list[str] = []
    with monkeypatch.context() as stop:
        down: list[bool] = []

        def stopped(self: Any, **given: Any) -> bool:
            # As the library does it: switched off, and then the view raises.
            down.append(True)
            raise rig.imscribe.TypesetUnavailable(STOPPED)

        ready = typesetter.ready
        stop.setattr(typesetter, "ready", lambda: not down and ready())
        for kind in (rig.imscribe.TypesetView, rig.imscribe.TypesetStreamView):
            stop.setattr(kind, "draw", stopped)
        unformatted, text_wrapped = seam.text_unformatted, seam.text_wrapped
        stop.setattr(
            seam, "text_unformatted", lambda text: (said.append(text), unformatted(text))[1]
        )
        stop.setattr(
            seam, "text_wrapped", lambda text: (wrapped.append(text), text_wrapped(text))[1]
        )

        draw(seam, snap, state)
        assert f"typeset text stopped: {STOPPED}" in said
        assert wrapped == [], "half of each renderer in one frame"

        draw(seam, snap, state)
        assert not typeset.enabled(typeset.Pane.CONTEXT)
        assert state.shown_mode() is RenderMode.WRAP and state.mode is RenderMode.TYPESET
        assert state.feeds == {}
        assert any(LAST_LINE in text for text in wrapped)
    assert typeset.load_fonts(rig.BOLD), "a load is the way back"
    draw(seam, snap, state)
    assert state.shown_mode() is RenderMode.TYPESET
    assert LAST_LINE in block_texts(state.feeds[ROOT])[-1]


def test_the_right_click_target_over_a_hosted_table_is_the_table_and_its_run(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The table's child answers, once ImGui's hover (the frame before's) has caught up.
    """
    state = typeset_state(follow_tail=False, held=True)
    seam.get_io().add_mouse_pos_event(80.0, 140.0)
    monkeypatch.setattr(transcript_pane, "_handle_scroll", lambda _: seam.set_scroll_y(1e9))
    for _ in range(5):
        draw(seam, session(report()), state)
    run, block = state.typeset_target or (0, "")
    assert block.startswith("Input\tLines") and "NOAA 19" in state.caches[ROOT].run_text(run or 0)


def test_a_right_click_offers_the_block_and_the_run_under_the_mouse_and_the_selection(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The menu is built from what the seam says is under the mouse, latched while the
    popup is closed: opening it moves the hover onto the popup. The run is copied
    from the lines, whole, as the line modes copy it.
    """
    state = typeset_state(follow_tail=False, held=True)
    snap = session(report())
    io = seam.get_io()
    offered: list[str] = []
    copied: list[str] = []
    monkeypatch.setattr(seam, "set_clipboard_text", copied.append)
    selecting: Any = None
    try:
        io.add_mouse_pos_event(80.0, 140.0)
        with monkeypatch.context() as foot:
            # At the log's foot, wherever the test before left this window's log.
            foot.setattr(transcript_pane, "_handle_scroll", lambda _: seam.set_scroll_y(1e9))
            # A hosted table is hovered from the frame after it moves under the mouse.
            for _ in range(4):
                draw(seam, snap, state)
        feed = state.feeds[ROOT]
        (held,) = feed.generations
        assert state.typeset_target is not None
        run, pointed = state.typeset_target
        assert run is not None and pointed
        cache = state.caches[ROOT]
        start, end = cache.run_bounds(run)
        assert pointed.split()[0] in cache.run_text(run)
        assert not any(pointed.split()[0] in cache.run_text(n) for n in range(run))
        kind = cache.lines[start].kind.value.replace("_", " ")
        run_item = f"copy {kind} ({end - start} line{'' if end - start == 1 else 's'})"

        selecting = feed.views.views(held.key)[0]
        selecting.select_all()
        io.add_mouse_button_event(1, True)
        draw(seam, snap, state)
        io.add_mouse_button_event(1, False)
        draw(seam, snap, state)

        def labelled(pick: str | None = None) -> None:
            real = seam.menu_item_simple

            def item(label: str) -> bool:
                offered.append(label)
                return bool(real(label)) or label == pick

            seam.menu_item_simple = item
            try:
                transcript_pane.draw(snap, state, ROOT)
            finally:
                seam.menu_item_simple = real

        rig.frame(seam, labelled)
        assert offered == ["copy selection", "copy block", run_item, "copy visible"]
        # Latched: the target is the block that was clicked, not the popup's hover.
        assert state.typeset_target == (run, pointed)
        for pick in ("copy selection", "copy block", run_item):
            rig.frame(seam, lambda pick=pick: labelled(pick))
        assert copied == [selecting.selected_text(), pointed, cache.run_text(run)]
        assert copied[0], "nothing was selected: the first item copied nothing"
    finally:
        io.add_mouse_button_event(1, False)
        io.add_mouse_pos_event(-1.0, -1.0)
        if selecting is not None:
            selecting.clear_selection()
        # A popup nobody submits is closed by ImGui; later tests start without one.
        for _ in range(2):
            rig.frame(seam, lambda: None)


def test_the_library_stopping_under_an_open_menu_leaves_the_menu_and_the_frame_whole(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The menu reads the selection between the popup's begin and its end, inside
    the log's child, and reading it is a call into the library. If the library
    has stopped, the menu offers no selection and everything else it had, the
    popup and the child are closed, and the next frame is wrapped lines.
    """
    state = typeset_state(follow_tail=False, held=True)
    snap = session(report())
    io = seam.get_io()
    offered: list[str] = []
    selecting: Any = None

    def stopped() -> str:
        raise rig.imscribe.TypesetUnavailable(STOPPED)

    def labelled() -> None:
        real = seam.menu_item_simple
        outer = seam.internal.get_current_window().name
        seam.menu_item_simple = lambda label: (offered.append(label), real(label))[1]
        try:
            transcript_pane.draw(snap, state, ROOT)
        finally:
            seam.menu_item_simple = real
        assert seam.internal.get_current_window().name == outer, "a window was left open"

    try:
        io.add_mouse_pos_event(80.0, 140.0)
        for _ in range(3):
            draw(seam, snap, state)
        (held,) = state.feeds[ROOT].generations
        selecting = state.feeds[ROOT].views.views(held.key)[0]
        selecting.select_all()
        io.add_mouse_button_event(1, True)
        draw(seam, snap, state)
        io.add_mouse_button_event(1, False)
        draw(seam, snap, state)
        rig.frame(seam, labelled)
        assert offered[0] == "copy selection" and offered[-1] == "copy visible"

        offered.clear()
        with monkeypatch.context() as stop:
            stop.setattr(selecting, "selected_text", stopped)
            rig.frame(seam, labelled)
        assert "copy selection" not in offered and offered[-1] == "copy visible"

        draw(seam, snap, state)
        assert not typeset.enabled(typeset.Pane.CONTEXT)
        assert state.shown_mode() is RenderMode.WRAP
    finally:
        io.add_mouse_button_event(1, False)
        io.add_mouse_pos_event(-1.0, -1.0)
        if selecting is not None:
            selecting.clear_selection()
        for _ in range(2):
            rig.frame(seam, lambda: None)
        assert typeset.load_fonts(rig.BOLD), "a load is the way back"


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (SegmentKind.TOOL_RESULT, "total 3\ndrwxr-xr-x  a\n-rw-r--r--  b"),
        (SegmentKind.OUTPUT, "A paragraph that is said aloud."),
    ],
)
def test_the_run_under_the_mouse_is_found_whoever_draws_it_open_or_closed(
    seam: Any, kind: SegmentKind, text: str
) -> None:
    """
    A literal run is ImGui's text and a markdown run the library's, and a right
    click means the same over either. A literal run is found across the whole
    width of the pane, so a line of two characters is not a sliver to aim at.
    """
    transcript = Transcript()
    transcript.append(kind, text + "\n")
    snap = session(transcript)
    state = typeset_state(follow_tail=False, held=True)
    io = seam.get_io()
    tops: list[float] = []
    real = transcript_pane._draw_typeset

    def spy(*args: Any) -> None:
        tops.append(seam.get_cursor_screen_pos().y)
        real(*args)

    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(transcript_pane, "_draw_typeset", spy)
            draw(seam, snap, state)
        # A few pixels into the first line; far to the right of a literal one.
        x = 500.0 if kind is not SegmentKind.OUTPUT else 60.0
        io.add_mouse_pos_event(x, tops[-1] + 12.0)
        for _ in range(2):
            draw(seam, snap, state)
        assert state.typeset_target == (0, text)

        other = SegmentKind.TOOL_CALL if kind is SegmentKind.OUTPUT else SegmentKind.OUTPUT
        transcript.append(other, "And then something else.\n")
        for _ in range(2):
            draw(seam, snap, state)
        assert [run.run for run in state.feeds[ROOT].runs] == [0]
        assert state.typeset_target == (0, text)
    finally:
        io.add_mouse_pos_event(-1.0, -1.0)
        rig.frame(seam, lambda: None)


def test_a_block_is_traced_to_its_run_through_the_reasoning_filter(seam: Any) -> None:
    """
    The document holds only the parts the filter lets through, so its part numbers
    are not the generation's run numbers.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.REASONING, "A thought.\n")
    transcript.append(SegmentKind.OUTPUT, "Said aloud.\n")
    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    transcript.append(SegmentKind.OUTPUT, "open")
    state = typeset_state(show_reasoning=False)
    snap = session(transcript)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    (held,) = feed.generations
    assert feed.views.texts(held.key) == ("Said aloud.", "Read(x)")
    assert transcript_pane._typeset_run(feed, held.key, 0, False) == 1
    assert transcript_pane._typeset_run(feed, held.key, 1, False) == 2
    assert transcript_pane._typeset_run(feed, held.key, 7, False) is None
    assert transcript_pane._typeset_run(feed, ("open", 3), 0, False) == 3
    state.show_reasoning = True
    draw(seam, snap, state)
    assert feed.views.texts(held.key) == ("A thought.", "Said aloud.", "Read(x)")
    assert transcript_pane._typeset_run(feed, held.key, 0, True) == 0


def test_an_open_run_shows_its_last_character_and_is_not_closed(seam: Any) -> None:
    """
    A turn ends on "All done!" and the session then waits, for as long as it waits.
    The stream is left open -- the same run can go on -- and shows all of it.
    """
    for said in ("All done!", "see <", "a `"):
        transcript = Transcript()
        transcript.append(SegmentKind.OUTPUT, said)
        state = typeset_state()
        snap = session(transcript)
        for _ in range(3):
            draw(seam, snap, state)
        assert not open_stream(state).closed
        assert block_texts(state.feeds[ROOT]) == [said]


def test_a_run_that_goes_on_after_a_pause_is_appended_to_and_never_set_again(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Setting a stream again is its whole layout again. An open run is only ever
    appended to, however long it sat.
    """
    again: list[int] = []
    real = typeset.Stream._forget
    monkeypatch.setattr(typeset.Stream, "_forget", lambda self: (again.append(1), real(self))[1])
    transcript = Transcript()
    state = typeset_state()
    snap = session(transcript)
    transcript.append(SegmentKind.OUTPUT, "First sentence!")
    for _ in range(30):
        draw(seam, snap, state)
    handle = open_stream(state)
    view = handle.view
    transcript.append(SegmentKind.OUTPUT, " Second sentence.\n\nA new paragraph")
    draw(seam, snap, state)
    assert open_stream(state) is handle and handle.view is view
    assert handle.text == "First sentence! Second sentence.\n\nA new paragraph"
    assert block_texts(state.feeds[ROOT]) == ["First sentence! Second sentence.", "A new paragraph"]
    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    draw(seam, snap, state)
    assert again == []
    assert block_texts(state.feeds[ROOT]) == [
        "First sentence! Second sentence.",
        "A new paragraph",
        "Read(x)",
    ]


def test_what_arrives_is_on_screen_in_the_frame_it_is_drawn(seam: Any) -> None:
    """
    Nothing is paced: each frame's view holds every word the transcript had when
    the frame began, for a token a frame and for a tail that is long on the first.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Word 0")
    state = typeset_state()
    snap = session(transcript)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    for n in range(1, 31):
        transcript.append(SegmentKind.OUTPUT, f" {n}")
        draw(seam, snap, state)
        assert block_texts(feed) == ["Word 0 " + " ".join(str(m) for m in range(1, n + 1))]
        assert feed.views.unbuilt(("open", 0)) == 0

    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, paragraphs(60, "the tail"))
    state = typeset_state()
    draw(seam, session(transcript), state)
    texts = block_texts(state.feeds[ROOT])
    assert [text.startswith(f"Paragraph {n} of the tail") for n, text in enumerate(texts)] == [
        True
    ] * 60


def test_two_identical_runs_are_both_drawn_and_each_can_be_selected(seam: Any) -> None:
    """
    An agent reads the same file twice and says the same sentence twice. The seam
    reads equal parts once; the log still has two of each, each with its own
    place and its own selection.
    """
    transcript = Transcript()
    said = "The same sentence, said again.\n"
    for _ in range(2):
        transcript.append(SegmentKind.OUTPUT, said)
        transcript.append(SegmentKind.TOOL_CALL, "Read(file_path=same.py)\n")
    transcript.append(SegmentKind.OUTPUT, "the end")
    state = typeset_state(follow_tail=False, held=True)
    snap = session(transcript)
    for _ in range(2):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    (held,) = feed.generations
    assert feed.views.texts(held.key) == (
        "The same sentence, said again.",
        "Read(file_path=same.py)",
        "The same sentence, said again.",
        "Read(file_path=same.py)",
    )
    assert [transcript_pane._typeset_run(feed, held.key, n, True) for n in range(4)] == [0, 1, 2, 3]
    first, second = [view for view in feed.views.views(held.key) if not is_literal(view)]
    assert first is not second and first.origin[1] < second.origin[1]
    assert [feed.views.part_at(held.key, 0, view) for view in (first, second)] == [0, 2]
    try:
        second.select_all()
        assert second.selected_text() == "The same sentence, said again."
        assert feed.views.selected(held.key) == "The same sentence, said again."
        assert not first.owns_selection
    finally:
        second.clear_selection()


def test_an_open_literal_run_is_set_as_it_arrives_and_keeps_its_unfinished_line(
    seam: Any,
) -> None:
    """
    A result arriving a token at a time is one wrapped part, whole lines and the
    line still arriving alike, under one key.
    """
    transcript = Transcript()
    state = typeset_state()
    snap = session(transcript)
    transcript.append(SegmentKind.OUTPUT, "Looking.\n")
    seen: list[str] = []
    for token in ("\nrow one, ", "first half", " and second\n", "row two", ", more", "\n", "row 3"):
        transcript.append(SegmentKind.TOOL_RESULT, token)
        draw(seam, snap, state)
        (text,) = state.feeds[ROOT].views.texts(("open", 1))
        seen.append(text)
    feed = state.feeds[ROOT]
    assert seen == [
        "row one, ",
        "row one, first half",
        "row one, first half and second",
        "row one, first half and second\nrow two",
        "row one, first half and second\nrow two, more",
        "row one, first half and second\nrow two, more",
        "row one, first half and second\nrow two, more\nrow 3",
    ]
    (written,) = feed.views.views(("open", 1))
    assert is_literal(written) and written.code_overflow == "wrap"
    assert block_texts(feed) == ["Looking.", seen[-1]]

    transcript.append(SegmentKind.OUTPUT, "Done.")
    draw(seam, snap, state)
    assert block_texts(feed) == ["Looking.", seen[-1], "Done."]
    assert ("open", 1) not in feed.views


# -- the pane, drawn: a run that closes --------------------------------------------


def run_tops(monkeypatch: pytest.MonkeyPatch, seam: Any) -> dict[int, list[float]]:
    """
    Where the open run's view is drawn, on screen, frame by frame: by run.
    """
    tops: dict[int, list[float]] = {}
    real = transcript_pane._draw_run

    def spy(views: Any, run: Any, live: Any, *rest: Any) -> None:
        tops.setdefault(run.run, []).append(seam.get_cursor_screen_pos().y)
        real(views, run, live, *rest)

    monkeypatch.setattr(transcript_pane, "_draw_run", spy)
    return tops


def test_a_markdown_run_that_closes_is_in_its_document_that_frame_where_it_was(
    seam: Any,
) -> None:
    """
    The seam reads and lays out a part in the call that draws it, so a run that
    closes has no frame in which it is neither its own view nor in the document,
    and none in which it is both. Nothing on screen moves for it.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "A few words first.\n")
    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    transcript.append(SegmentKind.OUTPUT, paragraphs(40, "the long run"))
    transcript.append(SegmentKind.OUTPUT, "```py\nnever_closed = 1\n")
    # Not following: the pane stays at its top.
    state = typeset_state(follow_tail=False, held=True)
    snap = session(transcript)
    for _ in range(2):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    (held,) = feed.generations
    was = open_stream(state).view.origin
    assert not open_stream(state).closed

    transcript.append(SegmentKind.TOOL_CALL, "Bash(ls)\n")
    draw(seam, snap, state)
    assert feed.generations == [held] and [run.run for run in held.runs] == [0, 1, 2]
    assert set(feed.views.keys()) == {held.key, ("open", 3)}
    assert feed.views.views(held.key)[-1].origin == was
    texts = block_texts(feed)
    # A fence the run left open ends with the run.
    assert sum("never_closed = 1" in text for text in texts) == 1
    assert sum(text.startswith("Paragraph 39 of the long run") for text in texts) == 1
    assert texts[-1] == "Bash(ls)"


def test_a_markdown_run_under_another_does_not_move_when_it_closes(seam: Any) -> None:
    """
    What a model says straight after it thinks: two markdown runs with nothing
    between them. Set as blocks of one view they would be the library's block
    gap apart, and the second was ImGui's item spacing under the first while it
    was arriving: it would step down as it closed, at every such turn.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.REASONING, "A thought, closed.\n")
    transcript.append(SegmentKind.OUTPUT, "Said aloud, still open")
    state = typeset_state(follow_tail=False, held=True)
    snap = session(transcript)
    for _ in range(2):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    stream = open_stream(state).view
    was = (stream.origin, stream.set_lines()[0].baseline)

    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    for _ in range(2):
        draw(seam, snap, state)
    (held,) = feed.generations
    thought, said = feed.views.views(held.key)
    assert list(said.texts) == ["Said aloud, still open"]
    assert (said.origin, said.set_lines()[0].baseline) == was
    assert thought.origin[1] < said.origin[1]


@pytest.mark.parametrize("who", ["library", "imgui"])
def test_a_literal_run_that_closes_stays_where_it_was(
    seam: Any, monkeypatch: pytest.MonkeyPatch, who: str
) -> None:
    """
    Open, a literal run is the last thing in the pane; closed, a part of a
    document with more under it. Its lines are at the same height in both,
    whoever sets them: the library, or ImGui where the library is not asked to.
    """
    rows = "row one\nrow two\nrow three"
    at: list[float] = []
    if who == "imgui":
        monkeypatch.setattr(typeset.views, "literal_unfit", lambda part: "is refused here")
    real = seam.text_unformatted
    real_view = rig.imscribe.TypesetView.draw

    def text_unformatted(text: str) -> None:
        if text == rows:
            at.append(seam.get_cursor_screen_pos().y)
        real(text)

    def view_draw(self: Any, **given: Any) -> bool:
        if who == "library" and tuple(self.texts) == (rows,):
            at.append(seam.get_cursor_screen_pos().y)
        return bool(real_view(self, **given))

    monkeypatch.setattr(seam, "text_unformatted", text_unformatted)
    monkeypatch.setattr(rig.imscribe.TypesetView, "draw", view_draw)
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Looking.\n")
    transcript.append(SegmentKind.TOOL_RESULT, rows)
    state = typeset_state(follow_tail=False, held=True)
    snap = session(transcript)
    for _ in range(2):
        draw(seam, snap, state)
    transcript.append(SegmentKind.OUTPUT, "Done.")
    for _ in range(2):
        draw(seam, snap, state)
    assert len(at) == 4 and len(set(at)) == 1


def test_runs_closing_every_frame_leave_one_view_of_their_own_and_their_room(
    seam: Any,
) -> None:
    """
    Each run that closes is in its document in the frame it closes, wherever the
    document is: the only key that is not a generation's is the open run's.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "A few words first.\n")
    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    transcript.append(SegmentKind.OUTPUT, paragraphs(40, "the tall run"))
    state = typeset_state()
    snap = session(transcript)
    for _ in range(3):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    own: list[int] = []
    extents: list[float] = []
    for kind, text in alternating(24)[1:]:
        transcript.append(kind, text)
        draw(seam, snap, state)
        (held,) = feed.generations
        own.append(len(feed.views) - len(feed.generations))
        extents.append(only_log(feed).heights.measured[held.key])
    assert max(own) == 1
    assert all(later > earlier for earlier, later in zip(extents, extents[1:], strict=False))


def test_a_hidden_reasoning_run_is_never_drawn_open_or_closed(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tops = run_tops(monkeypatch, seam)
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Said first.\n")
    transcript.append(SegmentKind.REASONING, "A thought nobody asked to see")
    state = typeset_state(show_reasoning=False)
    snap = session(transcript)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    assert ("open", 1) not in feed.views and 1 not in tops
    transcript.append(SegmentKind.REASONING, ", and more of it.\n")
    transcript.append(SegmentKind.OUTPUT, "Said after.")
    for _ in range(2):
        draw(seam, snap, state)
        assert 1 not in tops
    assert block_texts(feed) == ["Said first.", "Said after."]


# -- the pane, drawn: a watched transcript -----------------------------------------


def watched(seam: Any, state: TranscriptState, runs: int) -> tuple[Snapshot, Transcript]:
    """A transcript drawn as each of ``runs`` runs arrives, and twice more."""
    transcript = Transcript()
    snap = session(transcript)
    for kind, text in alternating(runs):
        transcript.append(kind, text)
        draw(seam, snap, state)
    for _ in range(2):
        draw(seam, snap, state)
    return snap, transcript


def test_a_transcript_watched_while_it_streams_stays_bounded_and_says_what_it_dropped(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", 60)
    said: list[str] = []
    real = widgets.small_button
    monkeypatch.setattr(widgets, "small_button", lambda text: (said.append(text), real(text))[1])
    state = typeset_state()
    held: list[int] = []
    keys: list[int] = []
    transcript = Transcript()
    snap = session(transcript)
    for kind, text in alternating(200):
        transcript.append(kind, text)
        draw(seam, snap, state)
        feed = state.feeds[ROOT]
        held.append(feed.held)
        keys.append(len(feed.views))
    # Never twice the bound, and the bound itself once the oldest lines have
    # scrolled out of the pane.
    assert max(held) <= 2 * 60
    assert max(held[100:]) <= 60 + 2
    # A key for each generation and one for the open run: what was dropped took
    # its views with it.
    assert len(feed.generations) <= 62 // 12 + 1
    assert max(keys) <= 2 * 60 // 12 + 2 and keys[-1] == len(feed.generations) + 1
    assert feed.skipped >= 300 - 62
    assert accounted(feed) == feed.next_line == 300
    assert f"{feed.skipped:,} earlier lines##earlier" in said[-3:]
    # What is left is the end of the transcript, in order and once.
    texts = block_texts(feed)
    assert texts[-1] == "Read(file_199.py)"
    numbers = [int(text.split()[1].rstrip(",")) for text in texts if text.startswith("Paragraph")]
    assert numbers == list(range(numbers[0], 200, 2)) and len(numbers) >= 8


def test_the_log_draws_the_generations_in_its_window_and_is_as_tall_as_all_of_them(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The scrollback is most of a log and a generation is a view for every markdown
    run in it. Only those in the window are drawn (``widgets.virtual_rows``), and
    the pane is as tall as if every one had been.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    tall: list[float] = []
    real = transcript_pane._handle_scroll
    monkeypatch.setattr(
        transcript_pane,
        "_handle_scroll",
        lambda state: (tall.append(seam.get_cursor_pos_y()), real(state))[1],
    )
    state = typeset_state()
    snap, _ = watched(seam, state, 61)
    feed = state.feeds[ROOT]
    assert len(feed.generations) >= 5
    held = sum(len(feed.views.views(key)) for key in feed.views.keys())

    drawn = library_views_drawn(monkeypatch)
    draw(seam, snap, state)
    left = [each for each in feed.generations if each.key not in only_log(feed).drawn]
    assert len(left) >= 2, "everything is in the pane: nothing would be tested"
    assert len(drawn) == held - sum(len(feed.views.views(each.key)) for each in left)
    rested = tall[-1]

    # Every generation drawn.
    monkeypatch.setattr(widgets, "visible", lambda tops, top, bottom: range(len(tops) - 1))
    drawn.clear()
    draw(seam, snap, state)
    assert len(drawn) == held
    assert tall[-1] == rested


def test_a_run_closing_into_the_generation_across_the_top_moves_nothing_on_screen(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Scrolled up inside the newest generation, the operator reads it as runs close
    into it below: it grows at its foot, so what is in the window stays put.
    """
    state = typeset_state()
    snap, transcript = watched(seam, state, 81)
    (held,) = state.feeds[ROOT].generations
    up = lambda _: seam.set_scroll_y(seam.get_scroll_max_y() - 300.0)  # noqa: E731
    monkeypatch.setattr(transcript_pane, "_handle_scroll", up)
    draw(seam, snap, state)
    tops: list[float] = []
    views = state.feeds[ROOT].views
    monkeypatch.setattr(
        transcript_pane, "_handle_scroll", lambda _: tops.append(views.views(held.key)[0].origin[1])
    )
    draw(seam, snap, state)
    lines = held.lines
    transcript.append(SegmentKind.OUTPUT, paragraphs(4, "the added run"))
    transcript.append(SegmentKind.TOOL_CALL, "Read(after.py)\n")
    for _ in range(3):
        draw(seam, snap, state)
    assert tops[0] < 0.0 and held.lines > lines and tops == [tops[0]] * 4


def test_two_logs_of_one_session_at_two_widths_each_hold_what_is_on_screen(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    SESSION and CONTEXT can show one node: one feed, drawn in two windows of
    different widths in every frame. Drawing it in one must not unmeasure the
    rows of the other, or a log scrolled up shows other text than it did.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    transcript = Transcript()
    for kind, text in alternating(61):
        transcript.append(kind, text)
    state, snap = typeset_state(), session(transcript)

    def frame(panes: int) -> None:
        typeset.pre_frame()
        seam.new_frame()
        for name, left, wide in (("##wide", 10.0, 700.0), ("##narrow", 720.0, 420.0))[:panes]:
            seam.set_next_window_pos(seam.ImVec2(left, 10.0))
            seam.set_next_window_size(seam.ImVec2(wide, 600.0))
            seam.begin(name, None, 0)
            transcript_pane.draw(snap, state, ROOT)
            seam.end()
        seam.render()

    for _ in range(3):
        frame(1)
    scroll = transcript_pane._handle_scroll
    # Read down from the top to the middle, so the rows above the window are measured.
    for at in (0.0, 0.25, 0.5):
        monkeypatch.setattr(
            transcript_pane,
            "_handle_scroll",
            lambda _, at=at: seam.set_scroll_y(seam.get_scroll_max_y() * at),
        )
        frame(1)
    state.follow_tail, state.held = False, True
    monkeypatch.setattr(transcript_pane, "_handle_scroll", scroll)
    real = transcript_pane._draw_generation
    seen: list[list[tuple[Hashable, float]]] = []

    def spy(views: Any, generation: Any, *rest: Any) -> None:
        if seam.internal.get_current_window().name.startswith("##wide/"):
            seen[-1].append((generation.key, seam.get_cursor_screen_pos().y))
        real(views, generation, *rest)

    monkeypatch.setattr(transcript_pane, "_draw_generation", spy)
    for panes in (1, 2, 2, 2, 2):
        seen.append([])
        frame(panes)
    assert seen[0][0][0] != state.feeds[ROOT].generations[0].key and not state.follow_tail
    assert seen == [seen[0]] * 5


@pytest.mark.parametrize("following", [True, False])
def test_dropping_a_generation_moves_nothing_on_screen(
    seam: Any, monkeypatch: pytest.MonkeyPatch, following: bool
) -> None:
    """
    The dropped lines are above the pane and take their room with them. The scroll
    position a frame is drawn at is the last frame's, so for one frame everything
    below would sit that much too high: a blink, each time.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    state = typeset_state()
    snap, _ = watched(seam, state, 61)
    feed = state.feeds[ROOT]
    assert len(feed.generations) >= 5 and feed.skipped == 0

    if not following:
        # Scrolled up to somewhere in the middle, and left there.
        state.follow_tail = False
        real = transcript_pane._handle_scroll
        monkeypatch.setattr(
            transcript_pane,
            "_handle_scroll",
            lambda state: seam.set_scroll_y(seam.get_scroll_max_y() * 0.6),
        )
        draw(seam, snap, state)
        monkeypatch.setattr(transcript_pane, "_handle_scroll", real)
        for _ in range(2):
            draw(seam, snap, state)
        assert state.follow_tail is False
        assert feed.generations[0].key not in only_log(feed).drawn

    tops = run_tops(monkeypatch, seam)
    for _ in range(2):
        draw(seam, snap, state)
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", feed.held - 1)
    for _ in range(4):
        draw(seam, snap, state)
    assert feed.skipped > 0 and len(feed.generations) >= 3
    (open_run,) = tops
    assert len(tops[open_run]) == 6
    assert tops[open_run] == pytest.approx([tops[open_run][0]] * 6, abs=0.01)
    assert state.follow_tail is following


def test_a_generation_dropped_as_a_line_arrives_leaves_the_tail_pinned(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Following, the end of the text sits at the bottom of the pane one frame after
    it grows. A drop in the frame it grew must not cost a second one.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    state = typeset_state()
    snap, transcript = watched(seam, state, 61)
    feed = state.feeds[ROOT]
    ends: list[float] = []
    real = transcript_pane._handle_scroll
    monkeypatch.setattr(
        transcript_pane,
        "_handle_scroll",
        lambda state: (ends.append(seam.get_cursor_screen_pos().y), real(state))[1],
    )
    for _ in range(2):
        draw(seam, snap, state)
    transcript.append(SegmentKind.OUTPUT, "\nA paragraph more.\n\nAnd another.\n")
    monkeypatch.setattr(transcript_pane, "_TYPESET_KEEP", feed.held - 1)
    for _ in range(3):
        draw(seam, snap, state)
    assert feed.skipped > 0
    pinned, _, grown, after, later = ends
    assert grown > pinned + 20.0, "the text did not grow in the frame of the drop"
    assert after == later == pinned


# -- the pane, drawn: the controls -------------------------------------------------


def sub_agent(transcript: Transcript) -> tuple[Snapshot, NodeId]:
    """A root session and one sub-agent of it, whose transcript this is."""
    store = Store()
    node: NodeId = ("s1", "agent-1")
    for node_id, parent in ((ROOT, None), (node, ROOT)):
        store.apply(
            AgentSpawned(
                node_id=node_id,
                parent=parent,
                task="the session the test draws",
                model="claude-sonnet-5",
                started_at=0.0,
                cwd="/x",
                transcript=transcript if parent is not None else Transcript(),
            )
        )
    return store.snapshot(), node


def said_at(
    im: Any, monkeypatch: pytest.MonkeyPatch, state: TranscriptState, snap: Snapshot, node: NodeId
) -> dict[str, float]:
    """Every dim or coloured native line of one frame, and how far in it started."""
    notes: dict[str, float] = {}
    disabled, coloured = im.text_disabled, im.text_colored
    monkeypatch.setattr(
        im,
        "text_disabled",
        lambda text: (notes.setdefault(text, im.get_cursor_pos_x()), disabled(text))[1],
    )
    monkeypatch.setattr(
        im,
        "text_colored",
        lambda ink, text: (notes.setdefault(text, im.get_cursor_pos_x()), coloured(ink, text))[1],
    )
    rig.frame(im, lambda: transcript_pane.draw(snap, state, node))
    monkeypatch.setattr(im, "text_disabled", disabled)
    monkeypatch.setattr(im, "text_colored", coloured)
    return notes


SUB_AGENT_NOTE = "sub-agent: complete messages only, not live"


def test_the_sub_agent_note_has_a_row_of_its_own(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "A checksum, and a line without one.\n")
    snap, node = sub_agent(transcript)
    state = TranscriptState(mode=RenderMode.TYPESET)
    plain = said_at(seam, monkeypatch, state, snap, node)
    assert plain[SUB_AGENT_NOTE] == min(plain.values())


def test_with_the_seam_off_the_note_has_a_row_of_its_own_too(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "A checksum, and a line without one.\n")
    snap, node = sub_agent(transcript)
    notes = said_at(imgui, monkeypatch, TranscriptState(), snap, node)
    assert notes[SUB_AGENT_NOTE] == min(notes.values())


def test_in_a_narrow_dock_a_note_is_broken_and_not_cut_off(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    "sub-agent: co" is what a 290 pixel dock showed of the note, and "not live" is
    the half of it that matters.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "A checksum, and a line without one.\n")
    snap, node = sub_agent(transcript)
    state = typeset_state()
    rects: dict[str, tuple[float, float]] = {}
    edge: list[float] = []
    coloured = seam.text_colored

    def measured(text: str) -> None:
        rects[text] = (seam.get_item_rect_max().x, seam.get_item_rect_size().y)

    monkeypatch.setattr(
        seam, "text_colored", lambda ink, text: (coloured(ink, text), measured(text))[1]
    )

    def narrow() -> None:
        seam.begin_child("##narrow-dock", seam.ImVec2(250.0, 500.0))
        edge.append(seam.get_window_pos().x + seam.get_window_size().x)
        transcript_pane.draw(snap, state, node)
        seam.end_child()

    rig.frame(seam, narrow)
    line = seam.get_text_line_height()
    right, tall = rects[SUB_AGENT_NOTE]
    assert right <= edge[0]
    assert tall >= 2 * line


# -- a session recalled from its file has no transcript loaded -----------------------
#
# Drawn through ``tests/test_ui_text.said_by``: what was said and which controls
# were offered, not what it looked like.


def _drawn(monkeypatch, snap, node, **kw):  # type: ignore[no-untyped-def]
    from pptmstr.ui import transcript_pane
    from tests.test_ui_text import said_by

    state = TranscriptState()
    said = said_by(
        monkeypatch, lambda: transcript_pane.draw(snap, state, node, **kw), transcript_pane
    )
    return said, state


def test_a_recalled_session_says_it_is_not_loaded_and_offers_no_controls(monkeypatch) -> None:
    """
    Its transcript is empty because nothing read it. The filters, the copy button
    and "(nothing yet)" over that are a session that ran here and has not spoken.
    """
    from tests.test_ui_text import CLOSED_ROOT, recalled_snapshot

    said, state = _drawn(monkeypatch, recalled_snapshot(), CLOSED_ROOT)

    assert said.strings == ["closed — not loaded; Resume… to continue"]
    assert not {"checkbox", "radio_button", "input_text_with_hint", "small_button"} & set(
        said.calls
    )
    # And no cache: there is nothing to keep lines of.
    assert state.caches == {}


def test_the_closed_line_carries_the_transcripts_path_when_the_pane_is_handed_one(
    monkeypatch,
) -> None:
    from tests.test_ui_text import CLOSED_ROOT, recalled_snapshot

    said, _ = _drawn(
        monkeypatch,
        recalled_snapshot(),
        CLOSED_ROOT,
        closed_path="/home/u/.claude/projects/-w\n-project/sess-closed.jsonl",
    )

    assert said.strings == [
        "closed — not loaded; Resume… to continue",
        "transcript: /home/u/.claude/projects/-w -project/sess-closed.jsonl",
    ]


def test_a_recalled_session_whose_transcript_is_gone_is_not_told_to_resume(monkeypatch) -> None:
    import dataclasses

    from pptmstr.model import TranscriptPresence
    from tests.test_ui_text import CLOSED_ROOT, FROM_FILE, recalled_snapshot

    gone = dataclasses.replace(FROM_FILE, transcript=TranscriptPresence.GONE)
    said, _ = _drawn(monkeypatch, recalled_snapshot(gone), CLOSED_ROOT)

    (line,) = said.strings
    assert "gone" in line and "Resume" not in line


def test_a_path_is_not_drawn_for_a_session_that_ran_here(monkeypatch) -> None:
    """
    The control, and the other half of the parameter: a session with a transcript
    loaded draws it, with its controls, whatever path the caller holds.
    """
    from pptmstr.store import Store
    from tests.test_ui_text import RAN_ROOT, run

    store = Store()
    run(store)
    said, state = _drawn(monkeypatch, store.snapshot(), RAN_ROOT, closed_path="/somewhere.jsonl")

    assert "(nothing yet)" in said.strings and "small_button" in said.calls
    assert not said.has("closed —") and not said.has("/somewhere.jsonl")
    assert RAN_ROOT in state.caches


# -- a prompt is set as prose ------------------------------------------------------
#
# A prompt is the SYSTEM run ``AgentSession.send`` writes: ``> `` and what was sent.
# What a frame drew is read from the vertices of the log's own child window: a
# glyph is one quad there, in the run's ink, and ImGui leaves out a glyph that is
# outside the window's clip rect, so a line cut off at the pane's edge is a
# glyph short and a line that runs past it is a glyph to the right of it.

PROMPT = (
    "Glob **/*.py for every caller of <b>parse_line</b> and keep R&amp;D's note in view: "
    "the logs are under C:\\_work\\*.log,\tone tab in, and a NUL arrived as \x00 in one "
    "and as \\u0000 in the last of them, so read every one of them before you change anything."
)
HELD = drawable.text("> " + PROMPT)
"""
The prompt as the log holds it: the NUL as ``\\u0000``, and the ``\\u0000`` typed
as ``\\u005cu0000`` so the two are told apart (``drawable``).
"""
NARROW = 360.0


def prompted(prompt: str = PROMPT, *after: tuple[SegmentKind, str]) -> Transcript:
    """A session that was sent ``prompt``, as ``AgentSession.send`` writes it."""
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, f"\n> {prompt}\n")
    transcript.append(SegmentKind.OUTPUT, "Reading them now.\n")
    for kind, text in after:
        transcript.append(kind, text)
    return transcript


def glyphs(text: str) -> int:
    """How many glyphs ``text`` is drawn with: one for each character but a space."""
    return len("".join(text.split()))


def drawn_narrow(
    im: Any, monkeypatch: pytest.MonkeyPatch, snap: Snapshot, state: TranscriptState
) -> dict[str, Any]:
    """
    The log drawn in a dock ``NARROW`` pixels wide, for the frame after the first:
    of its own child window, how far it scrolls sideways, its right edge, and the
    quads drawn in a prompt's ink, each as its left, right and top.
    """
    ink = P.text_dim.u32
    seen: list[dict[str, Any]] = []
    real = im.end_child

    def end_child() -> None:
        buffer = im.get_window_draw_list().vtx_buffer
        quads = []
        for at in range(0, buffer.size() - 3, 4):
            corners = [buffer[at + n] for n in range(4)]
            if all(corner.col == ink for corner in corners):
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
    # The log's own child closes first, inside the dock.
    return seen[0]


def assert_set_as_prose(drawn: dict[str, Any]) -> None:
    """
    Every glyph of the prompt and its mark is drawn, none past the pane's edge,
    on more lines than one, and the log has nothing to scroll to sideways.
    """
    quads = drawn["quads"]
    assert drawn["scroll_x"] == 0.0
    assert len(quads) == glyphs(HELD)
    assert max(right for _, right, _ in quads) <= drawn["right"]
    assert len({round(top) for _, _, top in quads}) >= 4


@pytest.mark.parametrize("mode", [RenderMode.TYPESET, RenderMode.WRAP])
def test_a_long_prompt_is_broken_at_the_panes_width_and_every_glyph_drawn(
    seam: Any, monkeypatch: pytest.MonkeyPatch, mode: RenderMode
) -> None:
    """
    The operator's words, drawn as the agent's are, and not as one unbroken code
    line the log scrolls sideways to.
    """
    state = TranscriptState(mode=mode)
    assert_set_as_prose(drawn_narrow(seam, monkeypatch, session(prompted()), state))
    assert state.shown_mode() is mode


def test_without_the_library_a_long_prompt_is_broken_at_the_panes_width_too(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = TranscriptState(mode=RenderMode.WRAP)
    assert_set_as_prose(drawn_narrow(imgui, monkeypatch, session(prompted()), state))


def handed(im: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float]]:
    """
    Every text ImGui is handed to draw whole from here on, with the screen height
    it was drawn at.
    """
    seen: list[tuple[str, float]] = []
    real = im.text_unformatted

    def text_unformatted(text: str, *args: Any) -> None:
        seen.append((text, float(im.get_cursor_screen_pos().y)))
        real(text, *args)

    monkeypatch.setattr(im, "text_unformatted", text_unformatted)
    return seen


def test_a_prompt_is_every_character_sent_in_the_prose_face_and_no_view_of_the_librarys(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    No reader sees a prompt: what ImGui is handed is the mark and what was sent,
    the glob's stars, the tag, the entity and the backslashes as they were, and
    the library holds no view of it.
    """
    seen = handed(seam, monkeypatch)
    state = typeset_state()
    draw(seam, session(prompted()), state)
    feed = state.feeds[ROOT]
    (held,) = feed.generations
    assert feed.views.texts(held.key)[0] == HELD
    assert feed.views.views(held.key) == ()
    assert [text for text, _ in seen if text.startswith("> ")] == [HELD]
    assert feed.visible_text(True).startswith(HELD)


AS_SENT = [
    "# Plan\n\nThen go.",
    "- step\n- another step",
    "1. one\n2. two",
    "> quoted",
    "run `code` first",
    "see [a](b) for it",
    "**bold** as typed",
    "    ",
    "above\n      \nbelow, and   three spaces",
    "glob **/*.py and <b>tags</b>",
]
"""
Prompts a markdown reader would take structure from, and a line of only spaces.
"""


@pytest.mark.parametrize("sent", AS_SENT)
def test_typeset_sets_every_character_of_a_prompt(
    seam: Any, monkeypatch: pytest.MonkeyPatch, sent: str
) -> None:
    """
    A prompt reads as it was written: TYPESET hands ImGui the mark and what was
    sent, character for character -- no heading, list, quote, code span, link or
    emphasis taken from the operator's own text, and no space lost.
    """
    logged = "> " + sent
    seen = handed(seam, monkeypatch)
    draw(seam, session(prompted(sent)), typeset_state())
    typeset_set = [text for text, _ in seen if text.startswith(">")]
    assert typeset_set == [logged]


def test_a_prompt_keeps_its_mark_in_wrap(imgui: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    WRAP's wrapped line of a prompt starts with the mark, and the stars of a glob
    are drawn as typed.
    """
    sent = "glob **/*.py and **/*.md\nthen stop\n\n- and say *what* you found"
    wrapped: list[str] = []
    real_wrapped = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        wrapped.append(text)
        real_wrapped(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    snap = session(prompted(sent))
    rig.frame(
        imgui, lambda: transcript_pane.draw(snap, TranscriptState(mode=RenderMode.WRAP), ROOT)
    )
    assert "> glob **/*.py and **/*.md" in wrapped


def test_a_long_tool_result_no_entry_holds_beside_a_prompt_is_broken_at_the_edge(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A tool line no entry holds is as written, every character of it, and broken
    at the pane's edge: the log has nothing to scroll sideways to.
    """
    result = "Read -> " + "|".join(f"col{n:03}" for n in range(60))
    snap = session(prompted("short", (SegmentKind.TOOL_RESULT, f"{result}\n")))
    state = typeset_state()
    drawn = drawn_narrow(seam, monkeypatch, snap, state)
    assert drawn["scroll_x"] == 0.0
    assert result in block_texts(state.feeds[ROOT])


def test_a_prompt_that_closes_stays_where_it_was(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Open, a prompt is the last thing in the log, a document of its own; closed,
    a part of the generation's. It is at the same place in both, and set the same.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Asked for more.\n")
    transcript.append(SegmentKind.SYSTEM, f"\n> {PROMPT}\n")
    state = typeset_state(follow_tail=False, held=True)
    snap = session(transcript)
    seen = handed(seam, monkeypatch)
    for _ in range(2):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    assert feed.views.texts(("open", 1)) == (HELD,)
    was = [drawn for drawn in seen if drawn[0] == HELD][-1]

    transcript.append(SegmentKind.OUTPUT, "Reading.")
    seen.clear()
    for _ in range(2):
        draw(seam, snap, state)
    (held,) = feed.generations
    assert feed.views.texts(held.key)[-1] == HELD
    assert [drawn for drawn in seen if drawn[0] == HELD][-1] == was
    assert ("open", 1) not in feed.views


# -- following, the earlier lines and find, in real frames ---------------------------
#
# The pane in a window of its own, driven by ImGui's own input: a wheel, a drag of
# the scrollbar, a chord, typed characters. What scrolled is read inside the log's
# child, where ``_handle_scroll`` runs.

PANE = (700.0, 500.0)


class Pane:
    """
    The pane drawn a frame at a time, with where each small button landed, what the
    log's child scrolled to, and every line RAW drew.
    """

    def __init__(
        self, im: Any, monkeypatch: pytest.MonkeyPatch, snap: Snapshot, state: TranscriptState
    ) -> None:
        self.im, self.snap, self.state = im, snap, state
        self.buttons: dict[str, tuple[float, float]] = {}
        self.scroll = (0.0, 0.0)
        self.child = (0.0, 0.0, 0.0, 0.0)
        self.raw: list[str] = []
        self.focus_pane = True
        self.composer = False
        self.typed = ""
        self.focus_composer = False
        self.composer_active = False
        self.node = ROOT
        real_button, real_scroll, real_coloured = (
            widgets.small_button,
            transcript_pane._handle_scroll,
            im.text_colored,
        )

        def small_button(label: str, *args: Any) -> bool:
            out = real_button(label, *args)
            low, high = im.get_item_rect_min(), im.get_item_rect_max()
            self.buttons[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            return bool(out)

        def handle_scroll(state: TranscriptState) -> None:
            real_scroll(state)
            self.scroll = (im.get_scroll_y(), im.get_scroll_max_y())
            pos, size = im.get_window_pos(), im.get_window_size()
            self.child = (pos.x, pos.y, pos.x + size.x, pos.y + size.y)

        def text_colored(ink: Any, text: str) -> None:
            self.raw.append(text)
            real_coloured(ink, text)

        monkeypatch.setattr(widgets, "small_button", small_button)
        monkeypatch.setattr(transcript_pane, "_handle_scroll", handle_scroll)
        monkeypatch.setattr(im, "text_colored", text_colored)

    def frame(self) -> None:
        im = self.im
        typeset.pre_frame()
        im.new_frame()
        self.buttons.clear()
        self.raw.clear()
        try:
            im.set_next_window_pos(im.ImVec2(10.0, 10.0))
            im.set_next_window_size(im.ImVec2(*PANE))
            if self.focus_pane:
                im.set_next_window_focus()
            im.begin("##pane")
            transcript_pane.draw(self.snap, self.state, self.node)
            if self.composer:
                if self.focus_composer:
                    im.set_keyboard_focus_here()
                    self.focus_composer = False
                _, self.typed = im.input_text("##composer", self.typed)
                self.composer_active = im.is_item_active()
            im.end()
            if not self.focus_pane:
                im.set_next_window_pos(im.ImVec2(800.0, 10.0))
                im.set_next_window_size(im.ImVec2(200.0, 100.0))
                im.set_next_window_focus()
                im.begin("##elsewhere")
                im.end()
        finally:
            im.render()

    def frames(self, count: int) -> None:
        for _ in range(count):
            self.frame()

    def press(self, *keys: Any) -> None:
        io = self.im.get_io()
        for key in keys:
            io.add_key_event(key, True)
        self.frame()
        for key in reversed(keys):
            io.add_key_event(key, False)
        self.frame()

    def type(self, text: str) -> None:
        """
        ``text`` typed, and the frames for it to be found and the scroll it asked
        for to be applied: ImGui scrolls a window at the start of the next frame.
        """
        self.im.get_io().add_input_characters_utf8(text)
        self.frames(3)

    def wheel(self, by: float) -> None:
        io = self.im.get_io()
        left, top, right, bottom = self.child
        io.add_mouse_pos_event((left + right) / 2, (top + bottom) / 2)
        self.frame()
        io.add_mouse_wheel_event(0.0, by)
        self.frames(3)

    def click(self, label: str) -> None:
        io = self.im.get_io()
        assert label in self.buttons, (label, sorted(self.buttons))
        io.add_mouse_pos_event(*self.buttons[label])
        self.frame()
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frames(2)

    def at_foot(self) -> bool:
        return self.scroll[0] >= self.scroll[1] - 1.0

    def leave(self) -> None:
        io = self.im.get_io()
        io.add_mouse_pos_event(-1.0, -1.0)
        io.add_mouse_button_event(0, False)
        for key in (self.im.Key.mod_ctrl, self.im.Key.mod_shift, self.im.Key.f, self.im.Key.escape):
            io.add_key_event(key, False)
        self.frames(2)


def numbered(count: int, needle: tuple[int, ...] = ()) -> Transcript:
    """``count`` output lines, ``line N``, with "checksum" on the lines named."""
    transcript = Transcript()
    transcript.append(
        SegmentKind.OUTPUT,
        "".join(f"line {n}{' checksum' if n in needle else ''}\n" for n in range(count)),
    )
    return transcript


@pytest.fixture
def pane(imgui: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    made: list[Pane] = []

    def make(transcript: Transcript, state: TranscriptState | None = None) -> Pane:
        held = Pane(imgui, monkeypatch, session(transcript), state or TranscriptState())
        made.append(held)
        return held

    yield make
    for each in made:
        each.leave()


def test_following_is_on_at_the_foot_off_on_a_wheel_up_and_on_again_at_the_foot(
    pane: Any,
) -> None:
    transcript = numbered(200)
    view = pane(transcript)
    view.frames(4)
    assert view.state.follow_tail and view.at_foot()

    view.wheel(3.0)
    assert not view.state.follow_tail and not view.at_foot()
    transcript.append(SegmentKind.OUTPUT, "".join(f"more {n}\n" for n in range(50)))
    view.frames(3)
    assert not view.state.follow_tail and not view.at_foot(), "new lines leave the reader be"

    view.wheel(-200.0)
    assert view.state.follow_tail and view.at_foot()
    transcript.append(SegmentKind.OUTPUT, "".join(f"last {n}\n" for n in range(50)))
    view.frames(3)
    assert view.at_foot(), "and it follows again"


def test_a_drag_of_the_scrollbar_lets_go_of_the_foot(pane: Any) -> None:
    """
    With no checkbox, the scrollbar is the other way off the foot, and while the
    pane follows it puts the view back at the foot every frame.
    """
    view = pane(numbered(200))
    view.frames(4)
    assert view.state.follow_tail
    io = view.im.get_io()
    left, top, right, bottom = view.child
    io.add_mouse_pos_event(right - 4.0, bottom - 12.0)
    view.frame()
    io.add_mouse_button_event(0, True)
    view.frame()
    for step in range(1, 6):
        io.add_mouse_pos_event(right - 4.0, bottom - 12.0 - 40.0 * step)
        view.frame()
    io.add_mouse_button_event(0, False)
    view.frames(2)
    assert not view.state.follow_tail and not view.at_foot()


def test_following_holds_in_the_typeset_log(seam: Any, pane: Any) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, paragraphs(30, "the watch"))
    view = pane(transcript, typeset_state())
    view.frames(5)
    assert view.state.follow_tail and view.at_foot()
    view.wheel(3.0)
    assert not view.state.follow_tail and not view.at_foot()
    view.wheel(-500.0)
    assert view.state.follow_tail and view.at_foot()


def test_the_earlier_lines_of_wrapped_lines_are_shown_and_left_again(pane: Any) -> None:
    """
    WRAP draws its last ``_WRAP_WINDOW`` lines. The rest are one click away, in
    RAW, opened on the last line left out; ``back to latest`` returns to the foot.
    """
    view = pane(numbered(transcript_pane._WRAP_WINDOW + 100))
    view.frames(3)
    assert view.state.shown_mode() is RenderMode.WRAP
    # The button is above the first line drawn, where the operator scrolls to.
    view.wheel(2000.0)
    view.click("100 earlier lines##earlier")
    view.frames(2)

    assert view.state.mode is RenderMode.RAW
    assert "line 99" in view.raw and "line 100" in view.raw, "where WRAP began, at the foot"
    assert f"line {transcript_pane._WRAP_WINDOW + 99}" not in view.raw
    assert not view.state.follow_tail
    view.wheel(-2000.0)
    assert view.state.follow_tail, "following holds in the earlier-lines view as well"
    view.wheel(3.0)

    view.click("back to latest")
    view.frames(2)
    assert view.state.mode is None and view.state.shown_mode() is RenderMode.WRAP
    assert view.state.follow_tail and view.at_foot()


def test_the_lines_above_the_typeset_window_are_reached_and_left_again(
    seam: Any, pane: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcript_pane, "_TYPESET_WINDOW", 60)
    view = pane(numbered(200), typeset_state())
    view.frames(3)
    skipped = view.state.feeds[ROOT].skipped
    assert skipped == 140

    view.click(f"{skipped} earlier lines##earlier")
    view.frames(2)
    assert view.state.mode is RenderMode.RAW
    assert f"line {skipped - 1}" in view.raw and "line 199" not in view.raw

    view.click("back to latest")
    view.frames(3)
    assert view.state.shown_mode() is RenderMode.TYPESET and view.state.follow_tail
    assert view.at_foot()


def test_ctrl_f_opens_find_over_the_pane_and_escape_closes_it(pane: Any) -> None:
    view = pane(numbered(20))
    view.frames(2)
    im = view.im

    view.press(im.Key.mod_ctrl, im.Key.f)
    assert view.state.find.open
    assert view.state.find.active, "the field has the keyboard"
    view.press(im.Key.escape)
    assert not view.state.find.open


@pytest.mark.parametrize("keys", ["f", "shift", "alt"])
def test_f_alone_or_under_another_modifier_opens_nothing(pane: Any, keys: str) -> None:
    view = pane(numbered(20))
    view.frames(2)
    im = view.im
    chord = {
        "f": (im.Key.f,),
        "shift": (im.Key.mod_ctrl, im.Key.mod_shift, im.Key.f),
        "alt": (im.Key.mod_ctrl, im.Key.mod_alt, im.Key.f),
    }[keys]
    view.press(*chord)
    assert not view.state.find.open


def test_ctrl_f_is_not_the_panes_while_another_window_has_the_focus(pane: Any) -> None:
    view = pane(numbered(20))
    view.focus_pane = False
    view.frames(3)
    view.press(view.im.Key.mod_ctrl, view.im.Key.f)
    assert not view.state.find.open


def test_ctrl_f_is_left_to_a_text_field_being_typed_in(pane: Any) -> None:
    """
    A composer in the pane's own window, as the session pane has one: the pane is
    focused, and the field being typed in keeps the chord.
    """
    view = pane(numbered(20))
    view.composer = True
    view.focus_composer = True
    view.frames(3)
    assert view.composer_active
    view.press(view.im.Key.mod_ctrl, view.im.Key.f)
    assert not view.state.find.open and view.composer_active


def test_find_in_wrapped_lines_counts_steps_and_scrolls_to_the_match(pane: Any) -> None:
    """
    Typed into the field: every match counted, the first brought into view and
    following off; Enter is the next and Shift+Enter the one before, wrapping.
    """
    view = pane(numbered(300, needle=(10, 150, 151)))
    view.frames(3)
    assert view.at_foot()
    im = view.im
    view.press(im.Key.mod_ctrl, im.Key.f)
    view.type("CHECKSUM")
    bar = view.state.find
    assert bar.needle == "CHECKSUM" and bar.count == 3 and bar.status() == "1 of 3"
    assert not view.state.follow_tail and not view.at_foot()
    first = view.scroll[0]

    view.press(im.Key.enter)
    view.frames(1)
    assert bar.status() == "2 of 3" and view.scroll[0] > first
    # Shift held as a hand holds it, down a frame before Enter: ImGui trickles a
    # modifier and a key that change in one frame into separate frames.
    io = im.get_io()
    io.add_key_event(im.Key.mod_shift, True)
    view.frame()
    view.press(im.Key.enter)
    assert bar.status() == "1 of 3"
    # Enter gives the field up and it is given the keyboard back; an Enter in the
    # first frame it has it again is not seen (ImGui), so a hand's pace.
    view.frames(2)
    view.press(im.Key.enter)
    io.add_key_event(im.Key.mod_shift, False)
    view.frame()
    assert bar.status() == "3 of 3", "before the first is the last"
    assert bar.active, "Enter left the keyboard with the field"
    view.frames(5)
    assert not view.state.follow_tail, "held until the operator scrolls"


def test_find_in_the_earlier_lines_view_reaches_every_line(pane: Any) -> None:
    view = pane(numbered(transcript_pane._WRAP_WINDOW + 100, needle=(5, 450)))
    view.frames(2)
    view.state.find.show()
    view.state.find.needle = "checksum"
    view.frames(2)
    assert view.state.find.count == 1, "WRAP searches the lines it draws"
    view.wheel(2000.0)
    view.click("100 earlier lines##earlier")
    view.frames(2)
    assert view.state.find.count == 2


def test_find_in_typeset_text_marks_every_match_and_scrolls_to_the_current(
    seam: Any, pane: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The library's find: each view handed the marks of its matches, and the current
    one brought into view by the view's own ``scroll_to``.
    """
    marked: list[tuple[int, int]] = []
    scrolled: list[tuple[int, int | None]] = []
    view_type = rig.imscribe.TypesetView
    real_marks, real_scroll = view_type.set_marks, view_type.scroll_to

    def set_marks(self: Any, marks: Any = None) -> None:
        marked.append((id(self), len(marks or ())))
        real_marks(self, marks)

    def scroll_to(self: Any, block: int, offset: int | None = None, **given: Any) -> None:
        scrolled.append((block, offset))
        real_scroll(self, block, offset, **given)

    monkeypatch.setattr(view_type, "set_marks", set_marks)
    monkeypatch.setattr(view_type, "scroll_to", scroll_to)
    transcript = Transcript()
    transcript.append(
        SegmentKind.OUTPUT,
        "The first checksum is here.\n\n"
        + paragraphs(30, "the middle")
        + "A Checksum, and another checksum.\n",
    )
    view = pane(transcript, typeset_state())
    view.frames(4)
    assert view.at_foot()

    view.press(view.im.Key.mod_ctrl, view.im.Key.f)
    view.type("checksum")
    view.frames(3)
    bar = view.state.find
    assert bar.count == 3 and bar.status() == "1 of 3"
    assert sum(count for _, count in marked) >= 3 and bar.marked
    assert scrolled and scrolled[-1][1] == len("The first ")
    assert not view.state.follow_tail and not view.at_foot(), "the first match is at the top"

    holding = {ident for ident, count in marked if count}
    marked.clear()
    view.press(view.im.Key.escape)
    view.frames(2)
    assert not bar.open and bar.marked == {}
    assert holding and holding <= {
        ident for ident, count in marked if count == 0
    }, "the marks go with the row, from every view that had them"


class _Described:
    """
    What ``typeset.find_matches`` reads of a library view: its texts and each block's role.
    """

    def __init__(self, *blocks: tuple[str, str]) -> None:
        self.texts = [text for _, text in blocks]
        self.roles = [role for role, _ in blocks]

    def block_role(self, number: int) -> str:
        return self.roles[number]


class _Views:
    def __init__(self, held: dict[str, tuple[_Described, ...]]) -> None:
        self.held = held

    def views(self, key: str) -> tuple[_Described, ...]:
        return self.held.get(key, ())


def test_the_seams_find_reads_code_and_tables_as_code_and_marks_the_current_match_apart(
    seam: Any,
) -> None:
    """
    A line break in prose is a space to a needle, and in a code block or a table it
    is not. The current match's mark is the last one handed, in a colour of its own.
    """
    view = _Described(
        ("CODE", "first\nsecond"),
        ("TABLE", "first\nsecond"),
        ("PARAGRAPH", "first\nsecond"),
    )
    other = _Described(("PARAGRAPH", "First second"))
    views: Any = _Views({"a": (view,), "b": (other,)})

    found = typeset.find_matches(views, ["a", "missing", "b"], "first second")
    assert [(key, match.block) for key, _, match in found] == [("a", 2), ("b", 0)]
    assert typeset.find_matches(views, ["a"], "") == []

    matches = [match for _, _, match in typeset.find_matches(views, ["a"], "first")]
    assert [match.block for match in matches] == [0, 1, 2]
    marks = typeset.find_marks(matches, 1)
    plain = typeset.find_marks(matches, None)
    assert marks[-1].range == ((1, 0), (1, len("first")))
    assert marks[-1].color != marks[0].color, "the current match is marked apart"
    assert {mark.color for mark in plain} == {marks[0].color} and marks[-1] not in plain


def test_find_in_typeset_text_reaches_what_the_library_sets_and_not_a_prompt(
    seam: Any, pane: Any
) -> None:
    """
    Closed runs and the open one, prose, and an error, which is a code block broken
    to the measure. A prompt is ImGui's text in this mode and is not searched.
    """
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "closed prose checksum here.\n")
    transcript.append(SegmentKind.ERROR, "ERROR  " + "x  " * 90 + "checksum failed\n")
    transcript.append(SegmentKind.SYSTEM, "\n> prompt with checksum\n")
    transcript.append(SegmentKind.OUTPUT, "open prose checksum.\n")
    view = pane(transcript, typeset_state())
    view.frames(3)
    view.state.find.show()
    view.state.find.needle = "checksum"
    view.frames(3)
    found = transcript_pane._typeset_matches(view.state.feeds[ROOT], True, "checksum")
    assert [key for key, _, _ in found] == [("closed", 1), ("closed", 1), ("open", 3)]
    assert view.state.find.count == 3


def test_find_reaches_a_generation_never_drawn_and_draws_it_to_show_the_match(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The log draws the generations in its window, so one above it may never have
    been drawn: the find reads it all the same, and going to its match draws it.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    transcript = Transcript()
    for kind, text in alternating(61):
        transcript.append(kind, text)
    state = typeset_state()
    snap = session(transcript)
    for _ in range(3):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    unseen = next(held for held in feed.generations if held.key not in feed.views)

    state.find.show()
    state.find.needle = f"paragraph {unseen.runs[0].run},"
    draw(seam, snap, state)
    assert state.find.count == 1 and unseen.key in only_log(feed).drawn
    (marked,) = state.find.marked.values()
    assert marked[0] is feed.views.views(unseen.key)[0]
    for _ in range(3):
        draw(seam, snap, state)
    assert unseen.key in only_log(feed).drawn and not state.follow_tail


def test_ctrl_c_copies_a_selection_scrolled_out_of_the_window(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A view reads Ctrl+C in its own draw, and a generation out of the window has none.
    """
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    transcript, copied, io = Transcript(), [], seam.get_io()
    for kind, text in alternating(61):
        transcript.append(kind, text)
    state, snap = typeset_state(), session(transcript)
    monkeypatch.setattr(seam, "set_clipboard_text", copied.append)
    for _ in range(3):
        draw(seam, snap, state)
    feed = state.feeds[ROOT]
    key = only_log(feed).drawn[-1]
    selecting = feed.views.views(key)[0]
    selecting.select_all()
    monkeypatch.setattr(transcript_pane, "_handle_scroll", lambda _: seam.set_scroll_y(0.0))
    try:
        for _ in range(3):
            draw(seam, snap, state)
        assert key not in only_log(feed).drawn
        io.add_key_event(seam.Key.mod_ctrl, True)
        io.add_key_event(seam.Key.c, True)
        draw(seam, snap, state)
        assert copied == [selecting.selected_text()] != [""]
    finally:
        io.add_key_event(seam.Key.c, False)
        io.add_key_event(seam.Key.mod_ctrl, False)
        selecting.clear_selection()
        rig.frame(seam, lambda: None)


# -- following a log that does not overflow, a node switch, Escape in the field -------

OTHER: NodeId = ("s2", None)


def sessions(first: Transcript, second: Transcript) -> Snapshot:
    """Two root sessions, ``ROOT`` and ``OTHER``."""
    store = Store()
    for node, transcript in ((ROOT, first), (OTHER, second)):
        store.apply(
            AgentSpawned(
                node_id=node,
                parent=None,
                task=f"the session {node[0]}",
                model="claude-sonnet-5",
                started_at=0.0,
                cwd="/x",
                transcript=transcript,
            )
        )
    return store.snapshot()


def _short_log_follows_once_it_grows(view: Any, transcript: Transcript, more: str) -> None:
    view.frames(3)
    assert view.scroll[1] == 0.0, "the log does not overflow"
    view.wheel(1.0)
    transcript.append(SegmentKind.OUTPUT, more)
    view.frames(4)
    assert view.scroll[1] > 0.0, "it does now"
    assert view.state.follow_tail and view.at_foot()


def test_a_wheel_over_a_log_that_does_not_overflow_does_not_stop_following(pane: Any) -> None:
    """
    There is nothing above a log that fits to read, so a wheel there is no
    asking to leave the foot: the log is at its foot, and follows when it grows.
    """
    transcript = numbered(3)
    _short_log_follows_once_it_grows(
        pane(transcript), transcript, "".join(f"more {n}\n" for n in range(200))
    )


def test_a_wheel_over_a_typeset_log_that_does_not_overflow_does_not_stop_following(
    seam: Any, pane: Any
) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "One short paragraph.\n\n")
    _short_log_follows_once_it_grows(
        pane(transcript, typeset_state()), transcript, paragraphs(40, "the growth")
    )


def test_a_match_shown_on_a_short_log_is_followed_again_after_a_wheel(pane: Any) -> None:
    """
    A match brought into view holds following off until the operator scrolls. On
    a log that fits, the wheel is the scroll there is, and it gives following back.
    """
    transcript = numbered(3, needle=(1,))
    view = pane(transcript)
    view.frames(2)
    view.state.find.show()
    view.state.find.needle = "checksum"
    view.frames(3)
    assert view.state.find.count == 1 and not view.state.follow_tail
    view.wheel(-1.0)
    transcript.append(SegmentKind.OUTPUT, "".join(f"more {n}\n" for n in range(200)))
    view.frames(4)
    assert view.state.follow_tail and view.at_foot()


def test_a_node_switched_to_opens_at_its_latest_text_following(pane: Any) -> None:
    """
    The earlier-lines view and a scroll away from the foot are about the session
    they were opened on. The next one starts where a session starts: at its foot.
    """
    count = transcript_pane._WRAP_WINDOW + 100
    view = pane(numbered(count))
    view.snap = sessions(numbered(count), numbered(count))
    view.frames(3)
    view.wheel(2000.0)
    view.click("100 earlier lines##earlier")
    view.frames(2)
    assert view.state.mode is RenderMode.RAW and not view.state.follow_tail

    view.node = OTHER
    view.frames(3)
    assert view.state.mode is None and view.state.shown_mode() is RenderMode.WRAP
    assert view.state.follow_tail and view.at_foot()


def test_a_match_shown_on_one_node_does_not_hold_the_next(pane: Any) -> None:
    """
    The row stays open and keeps its needle across a switch; the place it found
    and the hold it put on following were the other session's.
    """
    view = pane(numbered(300))
    view.snap = sessions(numbered(300, needle=(10,)), numbered(300, needle=(20, 30)))
    view.frames(2)
    view.state.find.show()
    view.state.find.needle = "checksum"
    view.frames(3)
    assert view.state.held and not view.state.follow_tail and not view.at_foot()

    view.node = OTHER
    view.frames(3)
    bar = view.state.find
    assert bar.open and bar.needle == "checksum" and bar.count == 2 and bar.current == 0
    assert view.state.follow_tail and not view.state.held and view.at_foot()


def test_escape_in_the_find_field_keeps_what_was_typed(pane: Any) -> None:
    """
    ImGui's Escape in a field puts back the text it held when it took the keyboard.
    The row's needle is kept for the next ``Ctrl+F``, and that is what was typed.
    """
    view = pane(numbered(20, needle=(3,)))
    view.frames(2)
    im = view.im
    view.press(im.Key.mod_ctrl, im.Key.f)
    view.type("checksum")
    assert view.state.find.active and view.state.find.needle == "checksum"
    view.press(im.Key.escape)
    assert not view.state.find.open
    assert view.state.find.needle == "checksum"
    view.press(im.Key.mod_ctrl, im.Key.f)
    assert view.state.find.open and view.state.find.needle == "checksum"


def test_a_generation_never_drawn_is_estimated_from_what_it_holds(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long generation estimates taller than a short one, each near what it measures."""
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    transcript = Transcript()
    for turn in range(8):
        transcript.append(SegmentKind.OUTPUT, paragraphs(4 if turn % 2 else 20, f"{turn}"))
        transcript.append(SegmentKind.TOOL_CALL, f"Read(file_{turn}.py)\n")
    state, snap = typeset_state(), session(transcript)
    draw(seam, snap, state)
    feed = state.feeds[ROOT]
    rows = only_log(feed)
    held, tops = feed.generations, rows.heights.tops
    guess = {g.key: high - low for g, low, high in zip(held, tops, tops[1:], strict=False)}
    left = [each.key for each in held if each.key not in rows.drawn]
    monkeypatch.setattr(widgets, "visible", lambda tops, top, bottom: range(len(tops) - 1))
    draw(seam, snap, state)
    assert len(left) >= 4 and guess[left[1]] > 3 * guess[left[0]]
    assert all(0.8 < rows.heights.measured[key] / guess[key] < 1.25 for key in left)


def test_scrolling_up_through_generations_never_drawn_keeps_the_text_in_place(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A height replaces its estimate as it meets the window: the text moves by the notch."""
    monkeypatch.setattr(transcript_pane, "_GENERATION_LINES", 12)
    snap, _ = watched(seam, state := typeset_state(), 121)
    feed, io = state.feeds[ROOT], seam.get_io()
    rows = only_log(feed)
    rows.heights.epoch = ()  # Every height is forgotten, as at a new width.
    io.add_mouse_pos_event(80.0, 140.0)
    steps: list[dict[Any, float]] = []
    for _ in range(14):
        io.add_mouse_wheel_event(0.0, 1.0)
        draw(seam, snap, state)
        draw(seam, snap, state)  # The scroll a height asks for is taken a frame later.
        steps.append({key: feed.views.views(key)[0].origin[1] for key in rows.drawn})
    by = [b[k] - a[k] for a, b in zip(steps, steps[1:], strict=False) for k in a.keys() & b.keys()]
    assert len(rows.heights.measured) >= 6 and len(by) > 20 and max(by) - min(by) <= 2.0
