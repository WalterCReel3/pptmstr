"""
The shared composer wrapper: what flags it hands ImGui. And the virtual list.

Drawing is not what is under test -- that needs a GL context and would only assert
that ImGui works. What is worth pinning is the flag arithmetic, because it is the
part that can regress silently: a wrapper that dropped the caller's flags would
still render a perfectly good text box, just one where Tab no longer indents and
Ctrl+Enter no longer sends.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from imgui_bundle import imgui

from pptmstr.ui import widgets

WORD_WRAP = int(imgui.InputTextFlags_.word_wrap)
TAB = int(imgui.InputTextFlags_.allow_tab_input)
CTRL_ENTER_NEWLINE = int(imgui.InputTextFlags_.ctrl_enter_for_new_line)

ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str) -> ModuleType:
    """
    ``scripts/<name>.py`` as a module, loaded by path.

    ``scripts/`` has no ``__init__.py``, so mypy knows each file by its bare name;
    ``from scripts.x import y`` would give it a second name and abort the run.
    """
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_submit_binding_is_enter_returns_true_without_the_inverter() -> None:
    """
    The binding is defined by a flag that is *absent*, which is the kind of thing a
    later edit adds back while "completing" the mask. Setting
    ``ctrl_enter_for_new_line`` silently swaps the two keys: Enter would send a
    half-written prompt and Ctrl+Enter would insert the newline. Nothing else in the
    app would fail, and no test that only checks flags survive wrapping would notice.
    """
    assert widgets.CTRL_ENTER_SUBMITS & int(imgui.InputTextFlags_.enter_returns_true)
    assert not widgets.CTRL_ENTER_SUBMITS & CTRL_ENTER_NEWLINE


@pytest.fixture()
def captured(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record what would have been passed to ImGui, and return a plausible result."""
    calls: list[dict[str, Any]] = []

    def fake(label: str, value: str, size: Any, flags: int) -> tuple[bool, str]:
        calls.append({"label": label, "value": value, "size": size, "flags": flags})
        return (False, value)

    monkeypatch.setattr(imgui, "input_text_multiline", fake)
    return calls


def test_wrap_on_sets_the_flag(captured: list[dict[str, Any]]) -> None:
    widgets.multiline_input("##a", "text", imgui.ImVec2(-1, 80), wrap=True)
    assert captured[0]["flags"] & WORD_WRAP


def test_wrap_off_leaves_it_clear(captured: list[dict[str, Any]]) -> None:
    widgets.multiline_input("##a", "text", imgui.ImVec2(-1, 80), wrap=False)
    assert not captured[0]["flags"] & WORD_WRAP


def test_caller_flags_survive_wrapping(captured: list[dict[str, Any]]) -> None:
    """
    The Ctrl+Enter submit binding rides in on ``flags``. Wrapping augments that
    mask; it must not replace it.
    """
    widgets.multiline_input("##a", "text", imgui.ImVec2(-1, 80), wrap=True, flags=TAB)
    flags = captured[0]["flags"]
    assert flags & TAB
    assert flags & WORD_WRAP


def test_caller_flags_survive_without_wrapping(captured: list[dict[str, Any]]) -> None:
    widgets.multiline_input("##a", "text", imgui.ImVec2(-1, 80), wrap=False, flags=TAB)
    assert captured[0]["flags"] == TAB


def test_value_and_label_pass_through(captured: list[dict[str, Any]]) -> None:
    widgets.multiline_input("##reply", "half-typed", imgui.ImVec2(-8.0, 54.0), wrap=True)
    assert captured[0]["label"] == "##reply"
    assert captured[0]["value"] == "half-typed"


def test_caller_flags_are_not_mutated_across_calls(captured: list[dict[str, Any]]) -> None:
    """
    ``flags |= ...`` on a parameter rebinds rather than mutates, but the int being
    an IntFlag makes that easy to get wrong on a later edit -- and the symptom would
    be wrapping that sticks on after the menu toggles it off.
    """
    widgets.multiline_input("##a", "t", imgui.ImVec2(-1, 80), wrap=True, flags=TAB)
    widgets.multiline_input("##a", "t", imgui.ImVec2(-1, 80), wrap=False, flags=TAB)
    assert captured[1]["flags"] == TAB


# -- the activity throbber -----------------------------------------------------
#
# Only the motion is under test. Whether the cells land on the right pixels needs a
# GL context and would assert that ImGui works; what can regress silently is the
# arithmetic that decides whether anything is lit at all.


def test_a_lit_cell_is_always_on_the_field() -> None:
    for i in range(2000):
        for column, row, intensity, _head in widgets.rain_cells(i * 0.007):
            assert 0 <= column < widgets._RAIN_COLS
            assert 0 <= row < widgets._RAIN_ROWS
            assert 0.0 <= intensity <= 1.0


def test_every_column_always_has_exactly_one_head() -> None:
    """
    The whole point of the wrapped trail. If this can fail the field can go dark, and
    a throbber that stops is worse than no throbber -- it says the session died.
    """
    for i in range(4000):
        heads = [(c, r) for c, r, _i, head in widgets.rain_cells(i * 0.006) if head]
        assert sorted(c for c, _r in heads) == list(range(widgets._RAIN_COLS))


def test_intensity_falls_off_behind_the_head() -> None:
    """
    The head is the brightest cell in its column and the trail dims away from it.
    Inverting this draws a drop that climbs, which is the one thing rain must not do.
    """
    for i in range(500):
        by_column: dict[int, list[tuple[float, bool]]] = {}
        for column, _row, intensity, head in widgets.rain_cells(i * 0.013):
            by_column.setdefault(column, []).append((intensity, head))
        for lit in by_column.values():
            brightest = max(lit)
            assert brightest[1], "the brightest cell in a column must be its head"
            assert sum(1 for _i, head in lit if head) == 1


def test_the_columns_do_not_march_in_step() -> None:
    """
    Equal or harmonic periods make the three columns resolve into one moving row,
    which reads as a progress bar rather than as rain.
    """
    for a, b in ((0, 1), (0, 2), (1, 2)):
        ratio = widgets._RAIN_FALL[a] / widgets._RAIN_FALL[b]
        for harmonic in (0.5, 1.0, 1.5, 2.0):
            assert abs(ratio - harmonic) > 0.05


def test_two_cards_do_not_fall_in_lockstep() -> None:
    a = widgets.phase_seed("s1:")
    b = widgets.phase_seed("s2:")
    assert a != b
    assert widgets.rain_cells(4.0, a) != widgets.rain_cells(4.0, b)


def test_a_seed_is_stable_across_processes() -> None:
    """
    Pinned literally, not just for self-consistency: ``hash()`` would satisfy an
    equality check within one run and still be salted differently on the next.
    """
    assert widgets.phase_seed("s1:agent-a") == pytest.approx(494 / 997)


# -- virtual_rows -----------------------------------------------------------------


def test_visible_is_the_rows_that_meet_the_window() -> None:
    tops = [0.0, 10.0, 20.0, 20.0, 35.0]  # four rows, the third of no height
    assert widgets.visible(tops, -5.0, 5.0) == range(0, 1)
    assert widgets.visible(tops, 12.0, 21.0) == range(1, 4)
    assert widgets.visible(tops, 10.0, 20.0) == range(0, 2), "a row ending at the top is drawn"
    assert widgets.visible(tops, 40.0, 50.0) == range(4, 4)
    assert widgets.visible([0.0], 0.0, 100.0) == range(0)


def test_a_last_row_first_drawn_across_the_top_and_shorter_than_its_estimate_ends_cleanly(
    imgui: Any,
) -> None:
    """
    A row first drawn across the window's top holds the rows under it where they
    were, by moving the cursor back by its change. Shorter than its estimate, that
    moves the cursor down, and as the last row nothing follows to take the cursor:
    ImGui refuses a child whose cursor was set past its content and left there.
    The content still ends where the estimate put it, for that frame.
    """
    rows = [(0, 20.0), (1, 20.0), (2, 100.0)]  # key, lines estimated; each is 100 px
    heights = widgets.RowHeights()
    ended: list[float] = []

    def frame(scroll: float | None) -> None:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(10.0, 10.0))
        imgui.set_next_window_size(imgui.ImVec2(400.0, 240.0))
        imgui.begin("##last-row")
        if scroll is not None:
            imgui.set_next_window_scroll(imgui.ImVec2(-1.0, scroll))
        imgui.begin_child("##rows", imgui.ImVec2(0.0, 200.0))
        draw = lambda row: imgui.dummy(imgui.ImVec2(10.0, 100.0))  # noqa: E731
        widgets.virtual_rows(rows, lambda row: row[0], draw, heights, lines=lambda row: row[1])
        child = imgui.internal.get_current_window()
        ended.append(child.dc.cursor_max_pos.y - child.dc.cursor_start_pos.y)
        imgui.end_child()
        imgui.end()
        imgui.render()

    frame(0.0)
    assert list(heights.measured) == [0]
    frame(1000.0)  # Inside the last row, as its estimate places it.
    tops = heights.tops
    assert tops[2] < 1000.0 < tops[3] and heights.measured[2] < tops[3] - tops[2]
    assert ended[-1] == tops[3] - imgui.get_style().item_spacing.y


def test_the_stress_board_and_thread_draw_only_the_rows_in_their_window(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``scripts/bench_panes.py``'s stress fixture, 200 tasks and 2,000 messages,
    each in a window 700 px tall: a list draws the rows in the window, from the
    first frame on, and holds room for the rest.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.ui import board_pane, detail, typeset
    from pptmstr.ui.focus import FocusState, Scope

    monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)
    drawn: list[str] = []
    for module, name in ((board_pane, "_task_row"), (detail, "_thread_message")):
        real = getattr(module, name)

        def counted(*a: Any, n: str = name, f: Any = real) -> Any:
            drawn.append(n)
            return f(*a)

        monkeypatch.setattr(module, name, counted)
    snap = _load_script("bench_panes").stress_snapshot()
    focus = FocusState()
    focus.to_node(snap, ("stress-1", None), scope=Scope.SESSION)
    board, thread = board_pane.BoardState(), detail.DetailState()
    # A 700 px window holds 41 lines: a task row is one or two, a message a dozen.
    panes: dict[str, tuple[Callable[[], object], int]] = {
        "_task_row": (lambda: board_pane.draw(snap, focus, board, Bridge()), 45),
        "_thread_message": (lambda: detail.thread(snap, snap.channels["k1"], 1e4, thread), 10),
    }
    for name, (draw, most) in panes.items():
        for _ in range(3):
            drawn.clear()
            typeset.pre_frame()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(10.0, 10.0))
            imgui.set_next_window_size(imgui.ImVec2(900.0, 700.0))
            imgui.begin(f"##stress-{name}")
            draw()
            imgui.end()
            imgui.render()
            assert 0 < len(drawn) <= most, name
