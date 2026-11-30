"""
No test fakes ImGui for one module only: a fake goes through
``tests.conftest.draw_through``, which gives it every module's draws.

A fake set on one module (``monkeypatch.setattr(widgets, "imgui", fake)``) sees
that module's draws and nothing else, so a draw made through a shared helper
reaches the real ImGui unseen and a test measuring what was drawn passes over
it. This reads every test file's syntax tree and fails on each place that
replaces a module's ``imgui`` name outside ``tests/conftest.py``, naming the
file, line and enclosing test.

Setting an attribute *of* ImGui (``monkeypatch.setattr(imgui, "get_io", ...)``,
``"pptmstr.app.imgui.get_frame_count"``) is not such a place: it changes the
one module object every pptmstr module shares, so every draw sees it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

TESTS = Path(__file__).resolve().parent
OWNER = TESTS / "conftest.py"


@dataclass(frozen=True)
class Site:
    """One replacement of a module's ``imgui``: the file, the line, and the enclosing def."""

    file: str
    line: int
    within: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.file, self.within)


def _replaces_imgui(node: ast.AST) -> bool:
    """
    Whether ``node`` swaps some module's ``imgui`` name for another object:
    ``setattr(m, "imgui", x)`` and ``patch.object(m, "imgui", ...)`` by any
    receiver, ``setattr("pkg.mod.imgui", x)`` and ``patch("pkg.mod.imgui")`` by
    dotted name, and ``m.imgui = x``.
    """
    if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(isinstance(t, ast.Attribute) and t.attr == "imgui" for t in targets)
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name not in ("setattr", "object", "patch"):
        return False
    args = node.args
    if len(args) >= 2 and isinstance(args[1], ast.Constant) and args[1].value == "imgui":
        return True
    return (
        len(args) >= 1
        and isinstance(args[0], ast.Constant)
        and isinstance(args[0].value, str)
        and args[0].value.endswith(".imgui")
    )


def sites(path: Path) -> list[Site]:
    """Every replacement of a module's ``imgui`` in ``path``, with its innermost enclosing def."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[Site] = []

    def walk(node: ast.AST, within: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = within
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = f"{within}.{child.name}" if within else child.name
            if _replaces_imgui(child):
                found.append(Site(path.name, getattr(child, "lineno", 0), inner or "<module>"))
            walk(child, inner)

    walk(tree, "")
    return found


def every_site() -> list[Site]:
    """Every site in every test file but ``conftest.py``, which owns ``draw_through``."""
    return [site for path in sorted(TESTS.glob("*.py")) if path != OWNER for site in sites(path)]


# Sites shown not to hide a draw, by file and enclosing def, each with how.
ALLOWED: dict[tuple[str, str], str] = {
    ("test_detail.py", "test_a_command_marks_its_own_line_breaks_apart_from_the_panes"): (
        "detail.widgets is replaced wholesale beside detail.imgui, so nothing the"
        " approval draws reaches another module (kept deliberately by seams-2)"
    ),
    ("test_detail.py", "test_the_thread_draws_one_bar_down_each_typeset_text"): (
        "a pass-through spy on widgets' draw list alone, over the real ImGui; every"
        " draw still happens (kept deliberately by seams-2)"
    ),
    **{
        ("test_main_menu.py", name): (
            "the imgui tripwire over this file found no draw leaving main_menu (seams-2)"
        )
        for name in (
            "test_the_draw_hands_back_what_was_chosen_and_draws_each_item_as_modelled",
            "test_a_refused_item_is_never_handed_back",
            "test_the_draw_says_which_menu_was_open",
            "test_a_title_with_hashes_in_it_is_drawn_whole",
        )
    },
}

# Sites written before this guard and never run under the tripwire: seams-2
# moved eleven files onto ``draw_through`` and these are in others. Not shown
# to be sound and not shown to hide anything. An entry is removed when its site
# is converted or audited; none is added.
UNAUDITED: frozenset[tuple[str, str]] = frozenset(
    {
        ("test_app.py", "_Drawn.__enter__"),
        ("test_board_pane.py", "_CloseFrames.__enter__"),
        ("test_brief_pane.py", "drawn_with"),
        ("test_decision_view.py", "Screen.__init__"),
        ("test_fleet_empty.py", "_Line.__init__"),
        ("test_help_mark.py", "_Frames.__init__"),
        ("test_help_mark.py", "test_a_notice_is_one_row_however_long_its_line"),
        ("test_inbox_rail.py", "_stub_row_imgui"),
        ("test_inbox_rail.py", "_stub_imgui"),
        ("test_inbox_rail.py", "test_the_rail_prunes_before_it_gives_up_on_an_empty_snapshot"),
        (
            "test_inbox_rail.py",
            "test_the_inbox_keeps_a_draft_across_frames_and_rows_and_drops_it_once_answered",
        ),
        ("test_inbox_rail.py", "test_the_approval_keys_do_nothing_on_a_decision_row"),
        ("test_inbox_rail.py", "_real_ellipsis"),
        ("test_inbox_rail.py", "test_the_empty_queue_lists_each_session_on_one_line"),
        ("test_inbox_rail.py", "_header_rects"),
        (
            "test_inbox_rail.py",
            "test_the_empty_queue_draws_the_run_total_and_lists_no_closed_card",
        ),
        (
            "test_inbox_rail.py",
            "test_the_expanded_approval_draws_those_rows_and_no_other_form_of_the_command",
        ),
        ("test_inbox_rail.py", "_batch_labels"),
        ("test_inbox_splash.py", "_branch"),
        ("test_inbox_splash.py", "test_the_splash_asks_fit_size_rather_than_choosing_a_size"),
        ("test_inbox_splash.py", "test_the_art_is_skipped_when_it_does_not_fit"),
        ("test_inbox_splash.py", "_art_calls"),
        ("test_inbox_splash.py", "test_the_hint_names_the_chord_rather_than_only_colouring_it"),
        (
            "test_inbox_splash.py",
            "test_the_quote_never_drops_a_character_below_the_readable_floor",
        ),
        ("test_launcher.py", "_RealFrames.__init__"),
        ("test_peer_surfacing.py", "_expanded"),
        ("test_peer_surfacing.py", "_seven_px"),
        ("test_small_button.py", "recording"),
        ("test_splash_quote.py", "_quote_calls"),
        ("test_ui_text.py", "measured"),
        ("test_ui_text.py", "said_by"),
    }
)


def test_no_test_fakes_imgui_for_one_module() -> None:
    """Every site outside ``conftest.py`` is a named exception; a new one fails here."""
    new = [s for s in every_site() if s.key not in ALLOWED and s.key not in UNAUDITED]
    assert not new, (
        "a fake set on one module's imgui misses every draw made through another;"
        " hand it to tests.conftest.draw_through instead:\n"
        + "\n".join(f"  tests/{s.file}:{s.line} in {s.within}" for s in new)
    )


def test_every_named_exception_is_still_a_site() -> None:
    """
    An exception whose site is gone is removed from its list, so the lists only
    shrink and a later site cannot reuse a name that no longer needs one.
    """
    found = {s.key for s in every_site()}
    assert not ALLOWED.keys() & UNAUDITED
    assert sorted((ALLOWED.keys() | UNAUDITED) - found) == []


def test_each_way_of_replacing_a_modules_imgui_is_found_and_reaching_into_imgui_is_not(
    tmp_path: Path,
) -> None:
    source = tmp_path / "test_forms.py"
    source.write_text(
        "def by_receiver(monkeypatch, widgets, fake):\n"
        "    monkeypatch.setattr(widgets, 'imgui', fake)\n"
        "def by_name(monkeypatch, fake):\n"
        "    monkeypatch.setattr('pptmstr.ui.widgets.imgui', fake)\n"
        "def by_patch_object(mock, detail, fake):\n"
        "    with mock.patch.object(detail, 'imgui', fake):\n"
        "        pass\n"
        "def by_patch(mock):\n"
        "    with mock.patch('pptmstr.ui.rail.imgui'):\n"
        "        pass\n"
        "def by_builtin(rail, fake):\n"
        "    setattr(rail, 'imgui', fake)\n"
        "def by_assignment(rail, fake):\n"
        "    rail.imgui = fake\n"
        "class Rig:\n"
        "    def __init__(self, monkeypatch, inbox, fake):\n"
        "        monkeypatch.setattr(inbox, 'imgui', fake)\n"
        "def into_imgui(monkeypatch, imgui):\n"
        "    monkeypatch.setattr(imgui, 'get_io', lambda: None)\n"
        "    monkeypatch.setattr('pptmstr.app.imgui.get_frame_count', lambda: 1)\n"
        "    monkeypatch.setattr(imgui_bundle, 'hello_imgui', None)\n",
        encoding="utf-8",
    )
    assert [(s.line, s.within) for s in sites(source)] == [
        (2, "by_receiver"),
        (4, "by_name"),
        (6, "by_patch_object"),
        (9, "by_patch"),
        (12, "by_builtin"),
        (14, "by_assignment"),
        (17, "Rig.__init__"),
    ]
