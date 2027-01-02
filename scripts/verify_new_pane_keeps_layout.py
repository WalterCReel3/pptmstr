"""
Does a saved layout that names a pane the code no longer declares cost an operator
their arrangement of the others?

hello_imgui keeps one ini part per layout and rebuilds a layout from the coded
splits when a *declared* window has no ``[Window][<label>]`` entry there (this
script, run over an ini with a declared window's entries stripped, reports panes
moved, so a rebuild is visible to it). An entry for a window nothing declares is
expected to be harmless. This measures that for the OPEN WITH YOU pane, removed
from the app. Adding a pane to a saved layout needs its entry inserted before the
runner reads the ini.

Two runs of hello_imgui over copies of one saved ini, with the window lists
``app._triage_layout`` and ``app._focus_layout`` declare and panes that draw
nothing. Each reads, from Dear ImGui's own window records, which dock node every
pane is in -- in the layout the ini opens on, and again after switching to the
other one.

  control   the declared windows plus a NEW window in BOARD's space, as the app
            declared them before the pane was removed. Where the operator's
            panes are when nothing has changed.
  removed   the declared windows as they are, over the same ini.
            What a first launch without the pane does.

The verdict is computed from those node ids and nothing else: it holds when every
pane ``removed`` has is in the node ``control`` saw it in, in both layouts.

``--seed PATH`` writes the ini to measure: a run with the old window list, with
BOARD dragged out of its coded node into a split of its own in each layout, saved
as hello_imgui saves it on exit. Without it, ``--ini`` is a file from the operator.

**What this does not establish.** The null platform and renderer backends are
used, so no window opened and nothing was drawn: this says which node a pane is
docked in, not what the tab bar looks like or which tab is in front. The display
size is the null backend's, not the size the ini was saved at.

    .venv/bin/python scripts/verify_new_pane_keeps_layout.py --seed INI
    .venv/bin/python scripts/verify_new_pane_keeps_layout.py --ini INI

``--ini`` defaults to the operator's own: ``pptmstr.ini`` under ``XDG_CONFIG_HOME``
when that is absolute and under ``~/.config`` when it is not, which is where
hello_imgui keeps it. It is only ever read, every run is over a copy in a fresh
temporary directory, and the first line of output names the file before it is
opened. ``app.main`` is never run: the runner here is built by hand with an
absolute ini path, so no settings are read and nothing under the configuration
directory or ``~/.claude`` is touched.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

NEW = "OPEN WITH YOU"
BESIDE = "BOARD"
_DRAG_FIRST = 6
_SAMPLE_FIRST = 10
_SWITCH = 30
_DRAG_SECOND = 36
_SAMPLE_SECOND = 40
_EXIT = 45


def _child(ini: Path, declare_new: bool, drag: bool) -> int:
    """
    One run; ``drag`` moves BOARD into a split of its own. Prints
    ``{layout: {label: dock node id}}`` as a line of JSON.
    """
    from imgui_bundle import hello_imgui, imgui

    from pptmstr import app

    labels = ("FLEET", "NEEDS YOU", "CONTEXT", "DETAIL", "BOARD", NEW, "BRIEF", "SESSION", "HEALTH")
    panels = {label: (lambda: None) for label in labels}
    layouts = [app._triage_layout(panels), app._focus_layout(panels)]
    declared = {w.label for layout in layouts for w in layout.dockable_windows}
    if NEW in declared:
        print(f"a layout still declares {NEW}", file=sys.stderr)
        return 2
    if declare_new:
        for layout in layouts:
            space = next(w.dock_space_name for w in layout.dockable_windows if w.label == BESIDE)
            window = hello_imgui.DockableWindow()
            window.label = NEW
            window.dock_space_name = space
            window.gui_function = lambda: None
            # The binding returns a copy of the list, so it is assigned back.
            layout.dockable_windows = [*layout.dockable_windows, window]

    runner = hello_imgui.RunnerParams()
    runner.app_window_params.window_title = "pptmstr"
    runner.imgui_window_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    runner.docking_params = layouts[0]
    runner.alternative_docking_layouts = layouts[1:]
    runner.remember_selected_alternative_layout = True
    runner.ini_folder_type = hello_imgui.IniFolderType.absolute_path
    runner.ini_filename = str(ini)
    runner.platform_backend_type = hello_imgui.PlatformBackendType.null
    runner.renderer_backend_type = hello_imgui.RendererBackendType.null
    runner.fps_idling.enable_idling = False

    def fonts() -> None:
        # The null renderer builds no font atlas, and Dear ImGui asserts on a
        # frame without one unless the backend says it takes textures on demand.
        imgui.get_io().backend_flags |= imgui.BackendFlags_.renderer_has_textures

    seen: dict[str, dict[str, int]] = {}
    frame = [0]

    def sample() -> None:
        docks: dict[str, int] = {}
        for label in labels:
            window = imgui.internal.find_window_by_name(label)
            if window is not None and window.dock_node is not None:
                docks[label] = int(window.dock_id)
            elif window is not None:
                docks[label] = 0
        seen[hello_imgui.current_layout_name()] = docks

    def drag_out() -> None:
        # What dragging a tab to the edge of its node does: a new node beside it.
        window = imgui.internal.find_window_by_name(BESIDE)
        if window is None or window.dock_node is None:
            raise SystemExit(f"{BESIDE} is not docked in {hello_imgui.current_layout_name()}")
        split = imgui.internal.dock_builder_split_node(int(window.dock_id), imgui.Dir.down, 0.4)
        imgui.internal.dock_builder_dock_window(BESIDE, split.id_at_dir)

    def pre_frame() -> None:
        frame[0] += 1
        if drag and frame[0] in (_DRAG_FIRST, _DRAG_SECOND):
            drag_out()
        if frame[0] in (_SAMPLE_FIRST, _SAMPLE_SECOND):
            sample()
        if frame[0] == _SWITCH:
            other = app.FOCUS if hello_imgui.current_layout_name() == app.TRIAGE else app.TRIAGE
            hello_imgui.switch_layout(other)
        if frame[0] == _EXIT:
            runner.app_shall_exit = True

    runner.callbacks.load_additional_fonts = fonts
    runner.callbacks.pre_new_frame = pre_frame
    hello_imgui.run(runner)
    print(json.dumps(seen))
    return 0


def _run(
    saved: Path, base: Path, name: str, *, declare_new: bool, drag: bool = False
) -> tuple[dict[str, Any], Path]:
    """One child over a copy of ``saved``: what it saw, and the copy the run rewrote on exit."""
    work = base / name
    work.mkdir()
    ini = work / "pptmstr.ini"
    if saved.is_file():
        shutil.copyfile(saved, ini)
    done = subprocess.run(
        [
            sys.executable,
            __file__,
            "--child",
            str(ini),
            "--declare",
            "1" if declare_new else "0",
            "--drag",
            "1" if drag else "0",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    if done.returncode != 0:
        raise SystemExit(f"{name} run failed ({done.returncode}):\n{done.stderr[-2000:]}")
    result: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return result, ini


def _show(name: str, seen: dict[str, Any]) -> None:
    for layout, docks in seen.items():
        cells = "  ".join(f"{label}={node:#x}" for label, node in sorted(docks.items()))
        print(f"  {name:8} {layout:7} {cells}")


def _saved_ini() -> Path:
    """
    Where the application's ini is: hello_imgui's ``app_user_config_folder``, which
    on Linux is ``XDG_CONFIG_HOME`` when absolute and ``~/.config`` otherwise.
    """
    raw = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(raw) if raw.startswith("/") else Path.home() / ".config") / "pptmstr.ini"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--ini", type=Path, default=None)
    ap.add_argument("--seed", type=Path, default=None, help="write an ini to measure, here")
    ap.add_argument("--child", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--declare", default="1", help=argparse.SUPPRESS)
    ap.add_argument("--drag", default="0", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.child is not None:
        return _child(args.child, args.declare == "1", args.drag == "1")

    import imgui_bundle

    with tempfile.TemporaryDirectory(prefix="verify-new-pane-") as tmp:
        base = Path(tmp)
        if args.seed is not None:
            seen, ini = _run(args.seed, base, "seed", declare_new=True, drag=True)
            _show("seed", seen)
            shutil.copyfile(ini, args.seed)
            print(f"imgui_bundle {imgui_bundle.__version__}: wrote {args.seed}")
            return 0
        if args.ini is None:
            args.ini = _saved_ini()
            print(f"reading the operator's own saved layout, {args.ini}: copied, never written")
        else:
            print(f"reading the saved layout at {args.ini}: copied, never written")
        if not args.ini.is_file():
            print(f"no saved layout at {args.ini}: nothing to measure")
            return 2
        print(f"imgui_bundle {imgui_bundle.__version__}, null backends, ini copied from {args.ini}")
        control, _ = _run(args.ini, base, "control", declare_new=True)
        removed, _ = _run(args.ini, base, "removed", declare_new=False)
    for name, seen in (("control", control), ("removed", removed)):
        _show(name, seen)

    moved = [
        f"{layout}/{label}: {node:#x} -> {removed.get(layout, {}).get(label, -1):#x}"
        for layout, docks in control.items()
        for label, node in docks.items()
        if label != NEW and removed.get(layout, {}).get(label) != node
    ]
    both = set(control) == {"TRIAGE", "FOCUS"} and set(removed) == {"TRIAGE", "FOCUS"}
    ok = both and not moved
    print(
        f"removed: {'PASS' if ok else 'FAIL'} -- "
        f"{len(moved)} pane(s) moved from where control saw them"
        f"{' (' + '; '.join(moved) + ')' if moved else ''}"
        f"{'' if both else '; not both layouts were sampled'}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
