"""
One selection, one text on the clipboard, whichever way it is copied.

Three paths write a typeset selection: the library's Ctrl+C in a view's own
draw, pptmstr's Ctrl+C for a generation the window did not draw
(``transcript_pane._copy_undrawn``), and the context menu's "copy selection"
(``_draw_typeset_menu``). They are held to the same text here, and the guard the
library puts on its own copy (NUL, surrogates) is held on the two that pptmstr
writes itself.

Headless, as ``test_math_fence`` is: an ImGui context with the library's fonts
(``seam``), so a test that draws is skipped under ``IMSCRIBE_NO_TYPESET=1``, where there
is no library to copy from; the rule for what a view copies is not.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from pptmstr.ui import transcript_pane, typeset, widgets
from pptmstr.ui.typeset import views
from tests import test_typeset_views as rig

SUM = r"\sum_{i=1}^{n} i = \frac{n(n+1)}{2}"
SOURCE = (
    "A [link](https://example.com/x) in a sentence.\n\n"
    "- first\n- second\n\n"
    "```python\nx = 1\n```\n\n"
    f"```math\n{SUM}\n```\n\n"
    "The end.\n"
)
KEY = "doc"
DIRTY = "ab\0cd \udc80 end"
CLEAN = "ab␀cd � end"


@pytest.fixture
def clipboard(seam: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """
    What reaches ``set_clipboard_text``. The real call refuses a lone surrogate, so
    a path that did not guard one would raise here as it does in the product.
    """
    written: list[str] = []
    real = seam.set_clipboard_text

    def capture(text: str) -> None:
        text.encode("utf-8")
        written.append(text)

    monkeypatch.setattr(seam, "set_clipboard_text", capture)
    yield written
    monkeypatch.setattr(seam, "set_clipboard_text", real)


def selected_view(seam: Any) -> tuple[typeset.ViewCache, Any]:
    cache = typeset.ViewCache()
    for _ in range(2):
        rig.frame(seam, lambda: typeset.markdown(cache, KEY, SOURCE))
    view = cache.view(KEY)
    view.select_all()
    return cache, view


def with_ctrl_c(seam: Any, body: Callable[[], object]) -> None:
    """
    One frame in which Ctrl+C is pressed, then the keys let go.
    """
    io = seam.get_io()
    io.add_key_event(seam.Key.mod_ctrl, True)
    io.add_key_event(seam.Key.c, True)
    try:
        rig.frame(seam, body)
    finally:
        io.add_key_event(seam.Key.c, False)
        io.add_key_event(seam.Key.mod_ctrl, False)
        rig.frame(seam, lambda: None)


def undrawn(cache: typeset.ViewCache) -> tuple[Any, Any, Any]:
    """
    ``_copy_undrawn``'s three arguments for a generation holding ``cache``'s view
    that the window did not draw this frame.
    """
    state = transcript_pane.TranscriptState()
    feed = SimpleNamespace(views=cache)
    rows = SimpleNamespace(heights=SimpleNamespace(keys=[KEY]), drawn=[])
    return state, feed, rows


def menu(
    seam: Any,
    monkeypatch: pytest.MonkeyPatch,
    pick: str,
    feed: Any,
    cache: Any = None,
    **fields: Any,
) -> None:
    """
    Open the typeset menu on a frame with ``pick`` chosen from it.
    """
    state = transcript_pane.TranscriptState(**fields)
    cache = SimpleNamespace() if cache is None else cache
    monkeypatch.setattr(widgets, "begin_context_menu", lambda ident: True)
    monkeypatch.setattr(seam, "end_popup", lambda: None)
    monkeypatch.setattr(seam, "menu_item_simple", lambda label: label == pick)
    rig.frame(
        seam,
        lambda: transcript_pane._draw_typeset_menu(state, feed, cache),  # type: ignore[arg-type]
    )


def test_the_three_paths_write_what_the_library_writes(
    seam: Any, monkeypatch: pytest.MonkeyPatch, clipboard: list[str]
) -> None:
    cache, view = selected_view(seam)
    assert view.copy_as is views._formula_copy
    expected = views.copy_of(view)
    # The selection has a link, a list, a code fence and a formula in it.
    for kept in ("first", "x = 1", f"```math\n{SUM}\n```", "link"):
        assert kept in expected
    assert expected == view.copy_as(view)

    with_ctrl_c(seam, lambda: typeset.markdown(cache, KEY, SOURCE))
    assert clipboard == [expected], "the library's own Ctrl+C"
    clipboard.clear()

    state, feed, rows = undrawn(cache)
    with_ctrl_c(seam, lambda: transcript_pane._copy_undrawn(state, feed, rows))
    assert clipboard == [expected], "Ctrl+C on a generation that was not drawn"
    clipboard.clear()

    menu(seam, monkeypatch, "copy selection", feed)
    assert clipboard == [expected], "the menu's copy selection"


def test_a_block_view_that_was_not_drawn_is_copied_the_same_way(
    seam: Any, clipboard: list[str]
) -> None:
    cache, view = selected_view(seam)
    state = transcript_pane.TranscriptState()
    state.block_views = cache
    feed: Any = SimpleNamespace(views=typeset.ViewCache())
    rows: Any = SimpleNamespace(heights=SimpleNamespace(keys=[]), drawn=[])
    with_ctrl_c(seam, lambda: transcript_pane._copy_undrawn(state, feed, rows))
    assert clipboard == [views.copy_of(view)] != [""]


# -- the rule for what a view copies ---------------------------------------------------


def fake(
    *,
    copy_as: Callable[[Any], str] | None,
    copy_format: str,
) -> Any:
    return SimpleNamespace(
        copy_as=copy_as,
        copy_format=copy_format,
        selected_text=lambda: "text",
        selected_markdown=lambda: "markdown",
    )


@pytest.mark.parametrize(
    ("copy_as", "copy_format", "written"),
    [
        (None, "text", "text"),
        (None, "markdown", "markdown"),
        (lambda view: "own", "text", "own"),
        (lambda view: "own", "markdown", "own"),
    ],
)
def test_copy_of_is_the_libraries_rule(
    copy_as: Callable[[Any], str] | None, copy_format: str, written: str
) -> None:
    assert views.copy_of(fake(copy_as=copy_as, copy_format=copy_format)) == written


def test_a_view_with_no_copy_of_its_own_copies_markdown_when_it_is_asked_to(seam: Any) -> None:
    """
    The real library's view: Markdown differs from the text for a list and a link,
    and ``ViewCache.selected`` follows ``copy_format`` as the view's Ctrl+C does.
    """
    import imscribe

    view = imscribe.TypesetView("A [link](https://example.com/x) and\n\n- first\n- second\n")
    cache = typeset.ViewCache()
    rig.frame(seam, lambda: view.draw(palette=typeset.palette(), width_px=500.0))
    view.select_all()
    assert view.copy_as is None
    assert view.copy_format == "text"
    as_text = views.copy_of(view)
    assert as_text == view.selected_text()

    view.set_copy_format("markdown")
    assert views.copy_of(view) == view.selected_markdown()
    assert view.selected_markdown() != view.selected_text(), "this source cannot tell the two apart"

    # ViewCache.selected reads views it holds; hold this one.
    entry = cache._held(KEY, "markdown")
    entry.segments = [views._Segment((0,), view, (0,))]
    assert cache.selected(KEY) == view.selected_markdown()
    view.set_copy_format("text")
    assert cache.selected(KEY) == view.selected_text()


def test_the_markdown_branch_is_what_the_librarys_own_ctrl_c_writes(
    seam: Any, clipboard: list[str]
) -> None:
    """
    A real view with no ``copy_as`` and ``copy_format`` ``"markdown"``: the
    library's own Ctrl+C (draw, ``_handle_keys``, ``_copied``) is the oracle, and
    ``copy_of`` and ``ViewCache.selected`` are held to what it wrote. The source is
    one whose Markdown and text differ, so a rule that read the wrong one fails.
    """
    import imscribe

    view = imscribe.TypesetView(
        "A [link](https://example.com/x) and\n\n- first\n- second\n", copy_format="markdown"
    )

    def draw() -> object:
        return view.draw(palette=typeset.palette(), width_px=500.0)

    rig.frame(seam, draw)
    view.select_all()
    assert view.copy_as is None and view.copy_format == "markdown"
    assert view.selected_markdown() != view.selected_text()

    with_ctrl_c(seam, draw)
    (written,) = clipboard
    assert written == view.selected_markdown() != view.selected_text()
    assert views.copy_of(view) == written

    cache = typeset.ViewCache()
    cache._held(KEY, "markdown").segments = [views._Segment((0,), view, (0,))]
    assert cache.selected(KEY) == written


def test_a_diff_view_copies_what_its_own_ctrl_c_copies_and_the_library_keeps_running(
    seam: Any, clipboard: list[str]
) -> None:
    """
    ``TypesetDiffView`` has no ``copy_format``, and pptmstr makes it with no
    ``copy_as``: its Ctrl+C writes ``selected_text()``. ``copy_of`` must not raise
    on it, and ``ViewCache.selected``, which turns a raise into a stopped library,
    must answer and leave the gate running.
    """
    from pptmstr.gate.diff import DiffText
    from pptmstr.ui.typeset import diffs, gate, themes

    model = diffs.diff_model((DiffText("a\nb\n", "a\nc\n", "/tmp/x.py"),))
    view = gate.diff_view(model, themes.diff_theme())
    assert not hasattr(view, "copy_format") and view.copy_as is None

    def draw() -> object:
        return view.draw(width_px=500.0)

    rig.frame(seam, draw)
    view.select_all()
    assert view.owns_selection and view.selected_text() != ""

    with_ctrl_c(seam, draw)
    assert clipboard == [view.selected_text()]
    assert views.copy_of(view) == view.selected_text()

    cache = typeset.ViewCache()
    cache._held(KEY, "markdown").segments = [views._Segment((0,), view, (0,))]
    assert cache.selected(KEY) == view.selected_text()
    assert gate._GATE.stopping is None


# -- the clipboard's guard -------------------------------------------------------------


def test_the_guard_is_the_libraries(seam: Any) -> None:
    from imscribe.ui.ownership import clipboard_text

    assert typeset.clipboard(DIRTY) == clipboard_text(DIRTY) == CLEAN
    assert typeset.clipboard("plain") == "plain"


def test_a_nul_and_a_surrogate_reach_the_clipboard_sanitised_by_the_undrawn_path(
    seam: Any, monkeypatch: pytest.MonkeyPatch, clipboard: list[str]
) -> None:
    """
    The stand-in for ``ViewCache.selected`` stands in for the source of the text.
    A view whose text the library reads replaces a NUL and a surrogate as it
    reads; a rows view's copy (``_rows_copy``) can carry a lone surrogate (see the
    real-view test below), but a NUL is refused before rows are set, so it reaches
    ``_copy_undrawn`` only through the stand-in. What is asserted is what
    ``_copy_undrawn`` does with the text.
    """
    cache = typeset.ViewCache()
    monkeypatch.setattr(typeset.ViewCache, "selected", lambda self, key: DIRTY)
    state, feed, rows = undrawn(cache)
    with_ctrl_c(seam, lambda: transcript_pane._copy_undrawn(state, feed, rows))
    assert clipboard == [CLEAN]
    clipboard.clear()

    state.block_views = cache
    cache._entries["held"] = views._Entry("markdown", 0)
    empty: Any = SimpleNamespace(views=typeset.ViewCache())
    none: Any = SimpleNamespace(heights=SimpleNamespace(keys=[]), drawn=[])
    with_ctrl_c(seam, lambda: transcript_pane._copy_undrawn(state, empty, none))
    assert clipboard == [CLEAN]


def test_a_nul_and_a_surrogate_reach_the_clipboard_sanitised_by_the_menu(
    seam: Any, monkeypatch: pytest.MonkeyPatch, clipboard: list[str]
) -> None:
    monkeypatch.setattr(typeset.ViewCache, "selected", lambda self, key: DIRTY)
    cache = typeset.ViewCache()
    cache._entries[KEY] = views._Entry("markdown", 0)
    feed = SimpleNamespace(views=cache, visible_text=lambda reasoning: DIRTY)
    menu(seam, monkeypatch, "copy selection", feed)
    assert clipboard == [CLEAN]
    clipboard.clear()

    menu(seam, monkeypatch, "copy block", feed, typeset_target=(None, DIRTY))
    assert clipboard == [CLEAN]
    clipboard.clear()

    menu(seam, monkeypatch, "copy visible", feed)
    assert clipboard == [CLEAN]
    clipboard.clear()

    line = SimpleNamespace(kind=SimpleNamespace(value="agent_text"))
    held = SimpleNamespace(run_bounds=lambda run: (0, 1), lines=[line], run_text=lambda run: DIRTY)
    menu(seam, monkeypatch, "copy agent text (1 line)", feed, held, typeset_target=(0, ""))
    assert clipboard == [CLEAN]


# -- a real view that holds a lone surrogate -------------------------------------------

ROWS = ("first", "mid \udc80 row", "", "last")
"""
Rows as a tool block hands them over. ``literal_unfit`` admits the lone surrogate
(``diffs._hides`` flags neither it nor the empty row), so the library sets this
row, and a copy of it is ``_rows_copy``'s: pptmstr's own text, which the library
never settles.
"""
ROWS_CLEAN = "first\nmid � row\n\nlast"


def selected_rows(seam: Any) -> tuple[typeset.ViewCache, Any]:
    """
    A real ``views.rows`` view of ``ROWS``, drawn, with every row selected, and
    nothing stubbed between it and ``ViewCache.selected``.
    """
    cache = typeset.ViewCache()
    given = tuple((text, ()) for text in ROWS)
    drew: list[bool] = []
    for _ in range(2):
        rig.frame(seam, lambda: drew.append(views.rows(cache, KEY, given)))
    assert drew[-1] is True, "the library set the rows, lone surrogate and all"
    view = cache._entries[KEY].segments[0].view
    view.select_all()
    return cache, view


def test_a_row_the_library_sets_with_a_lone_surrogate_reaches_the_clipboard_sanitised(
    columns_hold: Any, monkeypatch: pytest.MonkeyPatch, clipboard: list[str]
) -> None:
    """
    No stub of ``ViewCache.selected``: the selection is the real view's, and it
    holds the lone surrogate as written, so the guard is all that stands between
    it and ``set_clipboard_text``, which refuses one.
    """
    seam = columns_hold
    cache, view = selected_rows(seam)
    assert cache.selected(KEY) == "\n".join(ROWS) == views.copy_of(view)

    state = transcript_pane.TranscriptState()
    state.block_views = cache
    feed: Any = SimpleNamespace(views=typeset.ViewCache(), visible_text=lambda reasoning: "")
    nothing: Any = SimpleNamespace(heights=SimpleNamespace(keys=[]), drawn=[])
    with_ctrl_c(seam, lambda: transcript_pane._copy_undrawn(state, feed, nothing))
    assert clipboard == [ROWS_CLEAN], "Ctrl+C on a block that was not drawn"
    clipboard.clear()

    menu(seam, monkeypatch, "copy selection", feed, block_views=cache)
    assert clipboard == [ROWS_CLEAN], "the menu's copy selection"
    clipboard.clear()

    # The same view held as a generation's own, which the window did not draw.
    state, feed, rows = undrawn(cache)
    with_ctrl_c(seam, lambda: transcript_pane._copy_undrawn(state, feed, rows))
    assert clipboard == [ROWS_CLEAN], "Ctrl+C on a generation that was not drawn"


def test_a_row_with_a_nul_is_not_set_by_the_library_so_it_is_never_a_selection(
    columns_hold: Any,
) -> None:
    cache = typeset.ViewCache()
    drew: list[bool] = []
    rig.frame(columns_hold, lambda: drew.append(views.rows(cache, KEY, (("a\0b", ()),))))
    assert drew == [False]
    assert views.literal_unfit(views.Part("a\0b", views.Kind.LITERAL)) is not None
