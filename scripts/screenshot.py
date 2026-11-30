#!/usr/bin/env python3
"""
Run the app for N frames, grab the framebuffer, write a PNG, exit.

Exists so the UI can be looked at without a human in the loop -- which for an
immediate-mode UI is the only way to check that a change did what it claimed.
It runs the same code paths as a normal launch; it only adds a frame-count exit
and a glReadPixels.

The grab reads the back buffer in `before_swap`, which is the one moment its
contents are specified: the frame has been rendered into it and it has not yet
been exchanged. After the swap the back buffer is undefined, and the front
buffer is only readable where the window system keeps one for the client --
Xvfb with Mesa's software rasteriser returns it all black.

With no reachable display, `scripts/xvfb_shot.sh` runs this on an Xvfb.

``--scenario`` reaches the states a bare ``--fake`` run never shows: the launcher
modal and an opened board. A scenario is a generator advanced once per frame. It
moves the application by the route an operator's input takes -- the launcher's own
methods, intents on the bridge, key events -- and yields a name to have that frame
written as ``<out-dir>/<name>.png``. The two things it sets that no method exposes
are ImGui's per-id open flags for a header or a tree row, which is what a click on
the triangle writes, and the launcher's ``scanner`` seam, so the resume list holds
rows that do not depend on the transcripts of whoever runs it.

Every run is against a configuration directory made for it and named on the first
line of output, never the operator's: see ``_scratch_config``. So a capture shows
the default settings and the coded layout whoever takes it; what a run should
differ in goes through ``--argv``. The one thing left where it is, and only for a
run whose ``--argv`` names a ``--task``, is the CLI's own directory, since a real
session cannot start without the credentials in it -- and that run says so first.

PNG is written by hand via zlib rather than pulling in Pillow. The encoder is
twenty lines and this is a dev script -- a dependency here would be paid for by
everyone who installs the project.
"""

from __future__ import annotations

import argparse
import functools
import os
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def write_png(path: Path, width: int, height: int, rgb_rows: list[bytes]) -> None:
    """Minimal truecolour 8-bit PNG, filter type 0 on every row."""
    raw = b"".join(b"\x00" + row for row in rgb_rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def _scratch_config(real_session: bool = False) -> Path:
    """
    Point this process at a configuration nobody owns, and say where it is.

    ``app.main`` reads ``settings.json`` and hands hello_imgui an ini under the
    user's configuration directory before it looks at ``--fake``, and a start that
    is not ``--fake`` also moves every board log there and recalls the fleet
    (``app._start``). On the operator's own directory that is a capture reading
    their settings at best and rearranging their data at worst.

    Three things are moved, and all three before ``pptmstr.app`` is asked for
    anything: ``XDG_CONFIG_HOME``, which ``settings.config_dir`` and hello_imgui's
    ini both resolve from; ``CLAUDE_CONFIG_DIR``, which is where the SDK lists
    transcripts; and ``brief.legacy_root``, the CLI's projects directory, which is
    derived from the home directory and reads neither variable. An
    ``XDG_CONFIG_HOME`` already set is replaced like an unset one: nothing here can
    tell a disposable directory from the one the operator keeps.

    ``real_session`` leaves the last two alone, because the CLI a session spawns
    finds its credentials under ``CLAUDE_CONFIG_DIR``. This application's own
    files -- settings, ini, session files, board logs, briefs -- are moved either
    way.

    The directory is left behind, since the ini and whatever a run recorded are
    the evidence of what it did.
    """
    from pptmstr import brief

    scratch = Path(tempfile.mkdtemp(prefix="pptmstr-shot-config-"))
    config, claude = scratch / "config", scratch / "claude"
    config.mkdir()
    os.environ["XDG_CONFIG_HOME"] = str(config)
    if real_session:
        print(
            "THIS RUN STARTS A REAL SESSION (--task): the CLI's own directory is the"
            " operator's, so its credentials are used and its transcript is written"
            f" there. Only XDG_CONFIG_HOME is moved, to {config},"
            " left in place",
            flush=True,
        )
        return scratch
    (claude / "projects").mkdir(parents=True)
    os.environ["CLAUDE_CONFIG_DIR"] = str(claude)
    brief.legacy_root = lambda: claude / "projects"
    print(
        f"configuration for this run is under {scratch}, left in place:"
        " XDG_CONFIG_HOME, CLAUDE_CONFIG_DIR and the CLI projects root all point there",
        flush=True,
    )
    return scratch


def _starts_a_session(argv: list[str]) -> bool:
    """
    Whether ``app.main`` given ``argv`` launches a session. ``--fake`` beside a
    ``--task`` does not stop it: ``main`` reads the two separately.

    Spelled exactly. argparse would also take ``--ta`` for ``--task``, and a
    spelling this misses is a run with no credentials that fails to start, which is
    the direction to be wrong in.
    """
    return any(a == "--task" or a.startswith("--task=") for a in argv)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "shots" / "shot.png")
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--focus", default=None, help="dockable window to bring to front")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), default=None)
    ap.add_argument("--out-dir", type=Path, default=None, help="where a scenario writes")
    ap.add_argument("--base", type=Path, default=None, help="where a scenario builds fixtures")
    ap.add_argument("--argv", nargs=argparse.REMAINDER, default=[])
    args = ap.parse_args()
    if args.frames < 1:
        ap.error("--frames must be at least 1")
    if args.scenario and (args.out_dir is None):
        ap.error("--scenario needs --out-dir")
    argv = args.argv or ["--fake"]
    _scratch_config(real_session=_starts_a_session(argv))

    from imgui_bundle import hello_imgui, immapp

    from pptmstr import app as pptmstr_app

    real_run = immapp.run
    counter = {"n": 0}
    run = _install(args.scenario, args.out_dir, args.base) if args.scenario else None

    def patched_run(runner: object, *rest: object) -> object:
        user_before = runner.callbacks.before_swap  # type: ignore[attr-defined]
        user_after = runner.callbacks.after_swap  # type: ignore[attr-defined]

        def before_swap() -> None:
            if user_before:
                user_before()
            # The frame is rendered and still in the back buffer. A scenario's shot
            # was named while this frame was drawn, so it is this frame.
            if run is not None:
                if run.shot is not None:
                    _grab(args.out_dir / f"{run.shot}.png")
                    run.shot = None
                return
            # `counter` is the number of frames already swapped, so this is the
            # `--frames`-th frame.
            if counter["n"] == args.frames - 1:
                _grab(args.out)

        def after_swap() -> None:
            if user_after:
                user_after()
            counter["n"] += 1
            if args.focus and counter["n"] == 2:
                hello_imgui.get_runner_params().docking_params.focus_dockable_window(args.focus)
            if run is not None:
                if run.done or time.monotonic() > run.deadline:
                    hello_imgui.get_runner_params().app_shall_exit = True
                return
            if counter["n"] == args.frames:
                hello_imgui.get_runner_params().app_shall_exit = True

        runner.callbacks.before_swap = before_swap  # type: ignore[attr-defined]
        runner.callbacks.after_swap = after_swap  # type: ignore[attr-defined]
        # Idling would make the frame count take wall-clock time proportional to the
        # idle rate, and a screenshot run has no operator to wake it.
        runner.fps_idling.enable_idling = False  # type: ignore[attr-defined]
        return real_run(runner, *rest)

    immapp.run = patched_run  # type: ignore[assignment]
    try:
        code = int(pptmstr_app.main(argv))
    finally:
        immapp.run = real_run  # type: ignore[assignment]
    if run is None:
        return code
    if run.error is not None:
        print(run.error, file=sys.stderr)
        return 1
    if not run.done:
        print(f"scenario {args.scenario} did not finish in {_BUDGET_SECONDS:.0f}s", file=sys.stderr)
        return 1
    return code


def _grab(out: Path) -> None:
    from imgui_bundle import imgui
    from OpenGL import GL

    io = imgui.get_io()
    width = int(io.display_size.x * io.display_framebuffer_scale.x)
    height = int(io.display_size.y * io.display_framebuffer_scale.y)

    GL.glPixelStorei(GL.GL_PACK_ALIGNMENT, 1)
    GL.glReadBuffer(GL.GL_BACK)
    data = GL.glReadPixels(0, 0, width, height, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)
    if not isinstance(data, bytes):
        data = bytes(data)

    stride = width * 3
    # OpenGL's origin is bottom-left and PNG's is top-left, so the rows come out
    # upside down unless reversed here.
    rows = [data[y * stride : (y + 1) * stride] for y in range(height - 1, -1, -1)]
    out.parent.mkdir(parents=True, exist_ok=True)
    write_png(out, width, height, rows)
    print(f"wrote {out} ({width}x{height})")


# -- scenarios -----------------------------------------------------------------

# Wall-clock, not frames: a scenario waits on worker threads -- the session scan,
# ``claude --version`` -- and with idling off a frame count says nothing about time.
_BUDGET_SECONDS = 180.0

# What a scenario yields each frame: None to wait, or the name to write that frame as.
Steps = Iterator[str | None]


class _Run:
    """
    One scenario in flight. Read by ``after_swap``, written by the overlay hook.
    """

    def __init__(self) -> None:
        self.steps: Steps | None = None
        self.shot: str | None = None
        self.done = False
        self.error: str | None = None
        self.deadline = time.monotonic() + _BUDGET_SECONDS


def _install(name: str, out_dir: Path, base: Path | None) -> _Run:
    """
    Advance ``name`` once per frame, ahead of ``app._draw_overlays``.

    That function is the hook because it is the one callback handed the
    ``AppState`` that draws the launcher, and it runs after every docked window:
    what a step changes is drawn whole on the next frame and never half on this one.

    An exception is kept and ends the run. ``app.guarded`` wraps the callback this
    sits inside and logs what a panel raises, which for a scenario would be a run
    that never finishes and never says why.
    """
    from pptmstr import app as pptmstr_app

    out_dir.mkdir(parents=True, exist_ok=True)
    if base is None:
        base = Path(tempfile.mkdtemp(prefix="pptmstr-shot-"))
    base.mkdir(parents=True, exist_ok=True)
    fixtures = Path(tempfile.mkdtemp(prefix="fx-", dir=base))
    run = _Run()
    real = pptmstr_app._draw_overlays

    def overlays(state: Any) -> None:
        if not run.done:
            try:
                if run.steps is None:
                    run.steps = SCENARIOS[name](state, fixtures)
                run.shot = next(run.steps)
            except StopIteration:
                run.done = True
            except Exception:  # noqa: BLE001 - reported by main, with its frames
                run.error = traceback.format_exc()
                run.done = True
        real(state)

    pptmstr_app._draw_overlays = overlays
    return run


def _frames(count: int = 8) -> Steps:
    """
    Let that many frames draw. An auto-resizing window takes two to settle.
    """
    for _ in range(count):
        yield None


def _until(what: str, done: Callable[[], bool], seconds: float = 30.0) -> Steps:
    end = time.monotonic() + seconds
    while not done():
        if time.monotonic() > end:
            raise TimeoutError(f"waited {seconds:.0f}s for {what}")
        yield None


def _press(key: Any) -> Steps:
    from imgui_bundle import imgui

    imgui.get_io().add_key_event(key, True)
    yield None
    imgui.get_io().add_key_event(key, False)
    yield None


def _window(prefix: str) -> Any:
    """
    The ImGui window whose name starts with ``prefix``. A child's name is its
    parent's, a slash, its own label and a hash, so a child is found by the front.
    """
    from imgui_bundle import imgui

    for window in imgui.get_current_context().windows:
        if window.name.startswith(prefix):
            return window
    raise LookupError(f"no window named {prefix}*")


def _set_open(window: Any, label: str, opened: bool) -> None:
    """
    What a click on a header's or a tree row's triangle writes: the open flag ImGui
    keeps for that id in the window's own storage.
    """
    window.state_storage.set_int(window.get_id(label), int(opened))


def _pages(window: Any, name: str) -> Steps:
    """
    ``window`` from where it stands to its end: ``name`` as it is, then one more
    frame for each screenful under it, then back to the top.

    A page is what is on screen, which for a window hanging off the bottom of the
    display is less than the window is tall.
    """
    from imgui_bundle import imgui

    yield name
    page = 1
    while window.scroll.y < window.scroll_max.y - 1.0:
        bottom = min(window.inner_rect.max.y, imgui.get_io().display_size.y)
        step = max(40.0, (bottom - window.inner_rect.min.y) * 0.85)
        imgui.internal.set_scroll_y(window, min(window.scroll.y + step, window.scroll_max.y))
        yield from _frames(3)
        page += 1
        yield f"{name}-page-{page}"
    imgui.internal.set_scroll_y(window, 0.0)
    yield from _frames(3)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=shot", "-c", "user.email=shot@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _layouts(root: Path) -> dict[str, str]:
    """
    One directory per git layout the launcher words differently, built with real git.

    Named the length real ones are. The containment paragraph quotes these paths,
    and a fixture called ``a/b`` would say nothing about how it wraps.
    """
    source = root / "Source"
    plain = root / "scratch" / "notes-on-the-catalogue"
    repo = source / "orbital-mechanics-toolkit"
    beside = source / "orbital-mechanics-toolkit-worktrees" / "tle-checksum"
    nested = repo / ".claude" / "worktrees" / "tle-fixed-width"
    bare = source / "orbital-archive.git"
    of_bare = source / "orbital-archive-worktrees" / "hotfix"
    for made in (plain, repo, beside.parent, of_bare.parent):
        made.mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start")
    (repo / "tle").mkdir()
    _git(repo, "worktree", "add", "-q", "-b", "tle-checksum", str(beside))
    (beside / "tle").mkdir()
    relinked = source / "orbital-mechanics-toolkit-worktrees" / "tle-epoch"
    relinked.symlink_to(beside, target_is_directory=True)
    _git(repo, "worktree", "add", "-q", "-b", "tle-fixed-width", str(nested))
    _git(source, "clone", "-q", "--bare", str(repo), str(bare))
    _git(bare, "worktree", "add", "-q", "-b", "hotfix", str(of_bare))
    return {
        "no-git": str(plain),
        "repo-root": str(repo),
        "repo-subdirectory": str(repo / "tle"),
        "worktree-beside": str(beside),
        "worktree-beside-subdirectory": str(beside / "tle"),
        "worktree-nested": str(nested),
        "worktree-of-bare": str(of_bare),
        # A path that is a directory only through a link, to the worktree beside it.
        "relinked": str(relinked),
        # Never made: where a removed worktree's sessions say they were recorded.
        "gone": str(beside.parent / "removed-last-week"),
    }


def _session_rows(layouts: dict[str, str], live: str | None = None) -> tuple[Any, ...]:
    """
    A resume listing with one row per answer ``launcher.launch_directory`` has, and
    after those a row under the id ``live`` when one is given: a session the
    application is running, as the listing shows one.
    """
    from pptmstr.sessions import SessionRow

    now = int(time.time() * 1000)
    minute = 60_000

    def row(n: int, cwd: str | None, branch: str | None, label: str, age: int, **more: Any) -> Any:
        return SessionRow(
            session_id=more.pop("session_id", f"0c9d1f6e-5b7a-4e2c-9a41-{n:012d}"),
            cwd=cwd,
            git_branch=branch,
            summary=label,
            first_prompt=None,
            created_at=now - age * minute - minute,
            last_modified=now - age * minute,
            tag=None,
            **more,
        )

    running = (
        ()
        if live is None
        else (row(6, layouts["repo-root"], "main", "chase a flaky test", 0, session_id=live),)
    )
    return (
        row(1, layouts["repo-root"], "main", "wire the checksum beside the parser", 12),
        row(
            2,
            layouts["worktree-beside"],
            "tle-checksum",
            "The TLE parser is fixed-width. Every field is positional, so a split on "
            "whitespace is wrong\non the lines where a value runs into its neighbour.",
            95,
            bookmarked=True,
        ),
        row(3, layouts["gone"], "removed-last-week", "profile the hot loop", 60 * 26),
        row(4, None, None, "a transcript that recorded no directory", 60 * 24 * 9),
        row(5, layouts["relinked"], "tle-epoch", "read the epoch as a two-digit year", 60 * 5),
        *running,
    )


def _live_root(state: Any) -> str | None:
    """
    The id of a session the application is running, by the rule ``app._live_sessions``
    marks one: a root that has not ended. None before the fleet is seeded.
    """
    from pptmstr import app as pptmstr_app

    return next(iter(sorted(pptmstr_app._live_sessions(state.frame_snap))), None)


def _open_launcher(state: Any) -> Steps:
    state.launcher.request_open()
    yield from _until("the launcher to open", lambda: state.launcher.is_open)
    yield from _frames()


def _launcher_body() -> Any:
    """
    The scrolling child New Task's fields are drawn in. The session list's header
    is an item of it, and it is what scrolls: the modal itself does not.
    """
    from pptmstr.ui import launcher

    return _window(f"{launcher.TITLE}/{launcher.BODY_ID}")


def _close_launcher(state: Any) -> Steps:
    from imgui_bundle import imgui

    yield from _press(imgui.Key.escape)
    yield from _until("the launcher to close", lambda: not state.launcher.is_open)
    yield from _frames(3)


def _resume(state: Any, fixtures: Path) -> Steps:
    """
    The resume section: the list, and what New Task says under the header for each
    kind of picked row, with the message for the session in the task box.
    """
    from pptmstr.ui import launcher

    layouts = _layouts(fixtures)
    # The live row is live by the application's own reading of its store, which is
    # what hands ``launcher.draw`` its ``live`` set: nothing here says which row is.
    yield from _until("a running session in the fake fleet", lambda: _live_root(state) is not None)
    rows = _session_rows(layouts, live=_live_root(state))
    here, elsewhere, gone, unrecorded, relinked, running = rows
    launcher.draw = functools.partial(  # type: ignore[assignment]
        launcher.draw, scanner=lambda cwd: (rows, {})
    )
    draft = state.launcher
    draft.cwd = layouts["repo-root"]
    draft.task = "Carry on from the checksum: the fixed-width fields are next."
    yield from _open_launcher(state)
    yield from _until("the session scan", lambda: bool(draft.picker.rows))
    yield "01-launcher-as-opened"

    modal = _launcher_body()
    _set_open(modal, launcher._RESUME_ID, True)
    yield from _frames()
    yield "02-resume-list-nothing-picked"
    for name, picked in (
        ("03-resume-picked-recorded-in-another-directory", elsewhere),
        ("04-resume-picked-recorded-in-the-field-directory", here),
        ("05-resume-picked-directory-gone", gone),
        ("06-resume-picked-no-directory-recorded", unrecorded),
        ("08-resume-picked-recorded-through-a-link", relinked),
        ("09-resume-picked-open-here-now", running),
    ):
        draft.picker.pick(None, draft.cwd)
        draft.picker.pick(picked, draft.cwd)
        yield from _frames()
        yield from _pages(modal, name)
    for name, picked in (
        ("07-resume-picked-directory-gone-header-closed", gone),
        ("09-resume-picked-open-here-now-header-closed", running),
    ):
        draft.picker.pick(None, draft.cwd)
        draft.picker.pick(picked, draft.cwd)
        _set_open(modal, launcher._RESUME_ID, False)
        yield from _frames()
        yield name


_TWO_LINE_TASK = (
    "Move the checksum out of the parser and beside it.\n"
    "A parser that validates cannot be reused on a record not yet checksummed."
)


def _containment(state: Any, fixtures: Path) -> Steps:
    """
    The top rung's section in every git layout the launcher words differently, in a
    modal that was opened on the ordinary rung first -- which is the order an
    operator meets it in, since a launch puts the dial back.
    """
    from pptmstr.gate.policy import Policy

    layouts = _layouts(fixtures)
    draft = state.launcher
    draft.task = _TWO_LINE_TASK
    draft.cwd = layouts["no-git"]
    yield from _open_launcher(state)
    modal = _launcher_body()
    yield "10-gate-strict-before-the-dial-is-turned"
    draft.policy = Policy.AUTONOMOUS
    yield from _frames(3)
    yield "11-contain-no-git-while-the-cli-is-being-read"
    yield from _until("claude --version", lambda: draft.version_gate.answered, 60.0)
    yield from _frames()
    yield from _pages(modal, "12-contain-no-git-as-the-dial-left-it")

    # A cancel keeps the draft, the rung included, so the next open is the modal
    # appearing at its full height rather than growing to it. The layouts are read
    # from that one, where the whole section can be scrolled into view.
    yield from _close_launcher(state)
    yield from _open_launcher(state)
    for name, layout in (
        ("13-contain-no-git", "no-git"),
        ("14-contain-repo-root", "repo-root"),
        ("15-contain-repo-subdirectory", "repo-subdirectory"),
        ("16-contain-worktree-beside-root", "worktree-beside"),
        ("17-contain-worktree-beside-subdirectory", "worktree-beside-subdirectory"),
        ("18-contain-worktree-nested", "worktree-nested"),
        ("19-contain-worktree-of-bare", "worktree-of-bare"),
    ):
        draft.cwd = layouts[layout]
        yield from _frames()
        yield from _pages(modal, name)
    draft.cwd = "."
    yield from _frames()
    yield from _pages(modal, "20-contain-refused-own-checkout")

    yield from _close_launcher(state)
    draft.task = "Move the checksum out of the parser."
    draft.cwd = layouts["repo-root"]
    yield from _open_launcher(state)
    yield from _pages(modal, "21-contain-held-on-a-one-line-task")
    yield from _close_launcher(state)
    draft.task = _TWO_LINE_TASK
    rows = _session_rows(layouts)
    draft.picker.pick(rows[2], draft.cwd)
    yield from _open_launcher(state)
    yield from _pages(modal, "22-contain-resume-picked-directory-gone")
    draft.picker.pick(None, draft.cwd)
    draft.picker.pick(rows[1], draft.cwd)
    yield from _frames()
    yield from _pages(modal, "23-contain-resume-picked-worktree-beside")


def _refused_launch(state: Any, spec: Any, draft: Any, origin: str = "launch") -> None:
    """
    Put one launch through ``app._launch`` so that it starts nothing.

    The pool is detached for the call, which is the refusal ``_launch`` makes
    without constructing a session: no CLI is spawned and nothing is written. The
    reason on screen is the one that path gives, and ``_reap_launches`` reports it
    on the next frame as it reports any other.
    """
    from pptmstr import app as pptmstr_app

    pool, state.pool = state.pool, None
    try:
        pptmstr_app._launch(state, spec, draft, origin=origin)
    finally:
        state.pool = pool


def _failure(state: Any, fixtures: Path) -> Steps:
    """
    The notice over a launch that started nothing, through each thing it can say
    about that launch's draft.

    A press is replayed as the calls ``launcher.draw`` makes on one -- ``press``
    for the spec, the draft taken, ``launched``, the modal closed -- with
    ``_refused_launch`` standing where the callback is.
    """
    from imgui_bundle import imgui

    layouts = _layouts(fixtures)
    draft = state.launcher
    draft.task = _TWO_LINE_TASK
    draft.cwd = layouts["repo-root"]
    yield from _open_launcher(state)
    spec = draft.press()
    if spec is None:
        raise RuntimeError("the press found another rung than the one on screen")
    pressed = draft.draft()
    draft.launched()
    yield from _close_launcher(state)
    _refused_launch(state, spec, pressed)
    yield from _until("the failed launch to reopen the launcher", lambda: draft.is_open)
    yield from _frames()
    yield "30-failure-draft-loaded"

    imgui.get_io().add_input_characters_utf8(" Leave the propagator alone.")
    yield from _frames()
    yield "31-failure-typed-over-restore-offered"

    draft.launched()
    yield from _frames()
    yield "32-failure-pressed-past"

    imgui.get_io().add_input_characters_utf8(" And say which lines moved.")
    yield from _frames()
    draft.restore_failed()
    yield from _frames()
    yield "33-failure-restored-one-set-aside"

    draft.discard_failed()
    yield from _frames()
    yield "34-set-aside-only"

    _refused_launch(state, spec, None, origin="relaunch")
    _refused_launch(state, spec, pressed)
    yield from _until("two more failures", lambda: len(draft.failures) == 2)
    yield from _frames()
    yield "35-failure-not-from-this-window-one-waiting"


def _team(state: Any) -> Any:
    """
    The root of the fake fleet's one team session, or None before it is seeded.
    """
    snap = state.frame_snap
    if snap is None:
        return None
    return next((n for n, rec in snap.nodes.items() if rec.template == "feature"), None)


def _board(state: Any, fixtures: Path) -> Steps:
    """
    The board pane over finished rows in every standing a result and a not-run list
    can have and an incident, and the DIGEST pane docked with it, with the lead's
    mark part-way down it.

    The digest leads with the decisions taken without the operator: the fake
    fleet's answered one and an open one filed here, so both of its lines are
    drawn. Its folded rest is shot shut, as it starts, and once open.

    Everything on the board gets there as an intent on the bridge.
    """
    from imgui_bundle import hello_imgui

    from pptmstr.intents import (
        ConcernPosted,
        DecisionRaised,
        DigestRead,
        TaskClaimRequested,
        TaskCompleted,
        TaskDeclared,
    )
    from pptmstr.model import Basis, Concern, Decision, Standing, Task, TaskState
    from pptmstr.ui.focus import Scope

    yield from _until("the fake team's board", lambda: _team(state) is not None)
    yield from _until("the fake board's own rows", lambda: "t5" in state.frame_snap.tasks)
    root = _team(state)
    builder = next(
        n
        for n, rec in state.frame_snap.nodes.items()
        if n[0] == root[0] and rec.agent_type == "builder"
    )
    emit = state.bridge.emit

    def finish(task: Task, **said: Any) -> None:
        emit(TaskDeclared(task, node_id=root))
        emit(TaskClaimRequested(builder, request_id=f"shot-claim-{task.id}", task_id=task.id))
        emit(TaskCompleted(builder, task.id, at=time.monotonic(), **said))

    finish(
        Task(
            id="t12",
            title="move the checksum beside the parser",
            detail=(
                "The parser validates as it reads, so it cannot be reused on a record "
                "that has not been checksummed yet. Split the two."
            ),
            # Files no other row names. A declared overlap is a derived dependency,
            # and one on t2 -- claimed for the whole run -- is a row that never
            # becomes claimable.
            touches=("tle/verify.py", "tle/columns.py"),
            declared_at=6.0,
            basis=Basis.RELAYED,
            property="parse() never raises on a line whose checksum is wrong.",
        ),
        result=(
            "verify.py holds verify(); parse.py no longer imports it. Established by "
            "reading both modules and the three call sites."
        ),
        basis=Basis.READ,
        not_run=(
            "The test suite, and the catalogue import that calls parse() on unchecked " "records."
        ),
    )
    finish(
        Task(id="t13", title="pin the column table", declared_at=7.0, basis=Basis.READ),
        result="The offsets are asserted against the format document, field by field.",
        not_run="",
    )
    finish(
        Task(id="t14", title="reject a short line", declared_at=8.0),
        result="A 68-character line is reported with its line number; 3 new tests pass.",
        basis=Basis.RUN,
    )
    finish(Task(id="t10", title="rename the fixtures directory", declared_at=10.0))
    emit(
        ConcernPosted(
            builder,
            Concern(
                id="shot-c1",
                sender=builder,
                recipient=root,
                subject="tests/test_parse.py was written outside t14's declared files",
                body=(
                    "t14 declares tle/parse.py only. The three new tests went into "
                    "tests/test_parse.py, which t3 owns and nobody holds."
                ),
                posted_at=time.monotonic(),
                task_id="t14",
                basis=Basis.RUN,
                incident=True,
                channel=None,
            ),
        )
    )
    yield from _until(
        "the added rows to finish",
        lambda: all(
            state.frame_snap.tasks[t].state is TaskState.COMPLETED
            for t in ("t12", "t13", "t14", "t10")
            if t in state.frame_snap.tasks
        )
        and "t10" in state.frame_snap.tasks,
    )
    # The lead reads a digest, and then something else finishes: the mark is drawn
    # with entries on both sides of it.
    emit(DigestRead(root, request_id="shot-digest", at=time.monotonic()))
    yield from _frames(3)
    finish(
        Task(id="t11", title="note the split in the changelog", declared_at=11.0),
        result="One line under Unreleased.",
        basis=Basis.READ,
        not_run="",
    )
    emit(
        DecisionRaised(
            builder,
            Decision(
                id="shot-d3",
                asker=builder,
                question=(
                    "I kept the old fixtures beside the renamed ones rather than delete "
                    "them.\nTwo tests still import from the old path. Keep them for now?"
                ),
                blocks=(),
                if_unanswered="They stay until those tests move.",
                evidence="tests/test_columns.py and tests/test_verify.py import from fixtures/.",
                recommendation="Keep them; t10's rename is done either way.",
                standing=Standing.TAKEN,
                reversible=True,
                raised_at=0.0,
            ),
            at=time.monotonic(),
        )
    )
    yield from _until("the taken decision", lambda: "shot-d3" in state.frame_snap.decisions)
    yield from _frames(3)

    def show(label: str) -> Steps:
        hello_imgui.get_runner_params().docking_params.focus_dockable_window(label)
        state.focus.to_node(state.frame_snap, root, scope=Scope.SESSION)
        yield from _frames()

    def show_board() -> Steps:
        yield from show("BOARD")

    def digest(name: str) -> Steps:
        # A tab of its own in BOARD's space: brought to the front, shot, and the
        # board put back in front for the shots after it.
        yield from show("DIGEST")
        yield from _pages(_window("DIGEST/##digest"), name)
        yield from show_board()

    def opened(*labels: str) -> Steps:
        pane = _window("BOARD/##board")
        for label in ("t1", "t2", "t5", "t6", "t7", "t8", "t10", "t11", "t12", "t13", "t14"):
            _set_open(pane, f"###{label}", label in labels)
        yield from _frames()

    yield from show_board()
    yield from _pages(_window("BOARD/##board"), "40-board-triage-every-row-closed")
    yield from digest("41-digest-triage")
    yield from _click_taken(state, show)
    yield from opened("t1", "t12")
    yield from _pages(_window("BOARD/##board"), "42-board-triage-t1-t12-open")
    yield from opened("t13", "t14", "t10")
    yield from _pages(_window("BOARD/##board"), "43-board-triage-t13-t14-t10-open")
    yield from opened("t2")
    yield "44-board-triage-t2-open-with-its-concern"
    state.board.editing = "t12"
    yield from opened("t12")
    yield "45-board-triage-t12-amend-editor"
    state.board.editing = None

    yield from opened()
    state.pending_layout = "FOCUS"
    yield from _frames()
    yield from show_board()
    yield from _pages(_window("BOARD/##board"), "46-board-focus-every-row-closed")
    yield from opened("t12", "t13")
    yield from _pages(_window("BOARD/##board"), "47-board-focus-t12-t13-open")
    yield from digest("48-digest-focus")

    from pptmstr.ui import digest_pane

    yield from show("DIGEST")
    _set_open(_window("DIGEST/##digest"), f"###{digest_pane.rest_id(root[0])}", True)
    yield from _frames()
    yield from _pages(_window("DIGEST/##digest"), "49-digest-focus-rest-open")


def _click_taken(state: Any, show: Callable[[str], Steps]) -> Steps:
    """
    A real click, through ImGui's input queue, on the first line under the
    digest's heading -- the open decision taken without the operator -- and the
    NEEDS YOU row it opens. Fails the run if the cursor did not land on it.
    Leaves BOARD in front, as ``digest`` does.
    """
    from imgui_bundle import imgui

    yield from show("DIGEST")
    pane = _window("DIGEST/##digest")
    io = imgui.get_io()
    x = pane.inner_rect.min.x + 40.0
    y = pane.inner_rect.min.y + imgui.get_text_line_height_with_spacing() * 1.5
    io.add_mouse_pos_event(x, y)
    yield None
    io.add_mouse_button_event(0, True)
    yield None
    io.add_mouse_button_event(0, False)
    yield from _frames()
    owed = state.focus.obligation(state.frame_snap)
    if owed is None or owed.key != "decision:shot-d3":
        raise RuntimeError(f"the click on the taken decision left the cursor on {owed!r}")
    yield "41-digest-triage-clicked-taken"
    io.add_mouse_pos_event(-1.0, -1.0)
    # The board back in front, for the shots after this one.
    yield from show("BOARD")


def _spend(state: Any, fixtures: Path) -> Steps:
    """
    The fake team after a turn that cost something, banked as the real driver
    banks it: tokens on each agent that spent them, and the result's dollars on
    the lead alone, because the CLI reports dollars for the whole session and never
    per agent. The fake driver itself accrues nothing, so without this every card
    reads zero.

    Shot with the team's group open and HEALTH on the lead, then Details on a
    worker and on the lead.
    """
    from imgui_bundle import hello_imgui

    from pptmstr.intents import UsageAccrued
    from pptmstr.model import UsageRollup
    from pptmstr.ui.focus import Scope

    yield from _until("the fake team", lambda: _team(state) is not None)
    root = _team(state)
    yield from _until("the team's workers", lambda: len(state.frame_snap.subagents_of(root)) >= 3)
    workers = [rec.node_id for rec in state.frame_snap.subagents_of(root)]
    emit = state.bridge.emit
    emit(UsageAccrued(root, UsageRollup(input_tokens=8_200, output_tokens=1_900)))
    for at, worker in enumerate(workers):
        spent = (41_000, 12_500, 0)[at % 3]
        emit(UsageAccrued(worker, UsageRollup(input_tokens=spent, output_tokens=spent // 6)))
    emit(UsageAccrued(root, UsageRollup(total_cost_usd=1.87)))
    yield from _until(
        "the lead's dollars", lambda: state.frame_snap.nodes[root].usage.total_cost_usd > 1.0
    )

    # HEALTH is resident in FOCUS only.
    state.pending_layout = "FOCUS"
    yield from _frames()
    state.rail.expanded.add(root[0])
    hello_imgui.get_runner_params().docking_params.focus_dockable_window("HEALTH")
    state.focus.to_node(state.frame_snap, root, scope=Scope.SESSION)
    yield from _frames()
    yield "60-spend-fleet-and-health"

    state.cards.details.ask(workers[0])
    yield from _frames(6)
    yield "61-spend-details-worker"
    state.cards.details.close()
    yield from _frames()

    state.cards.details.ask(root)
    yield from _frames(6)
    yield "62-spend-details-lead"
    state.cards.details.close()
    yield from _frames()


_LINK_A = "a11a0b7c-2f3a-4c11-8e90-5d1e0b7c0001"
_LINK_B = "b22b4e19-8d6c-4f02-b7a3-5d1e0b7c0002"
_LONG_TITLE = (
    "Rewrite the operator runbook for the ingest cluster so that every alert names "
    "its dashboard, its owner and the first command to run, then check each one "
    "against last quarter's incidents"
)

# Peer bodies as a lead writes them: a table, a list, code spans and a fence.
_PEER_BODIES = (
    (
        _LINK_A,
        "the pages that still name the old alerts",
        "Three pages link to alerts your runbook renames:\n\n"
        "| page | alert | since |\n"
        "| --- | --- | --- |\n"
        "| `/status` | `ingest_lag_high` | March |\n"
        "| `/ops/ingest` | `ingest_rows_dropped` | May |\n"
        "| `/help/alerts` | both | June |\n\n"
        "Tell me the **new names** and I change them in one commit.",
    ),
    (
        _LINK_B,
        "new names, and one that goes away",
        "The renames:\n\n"
        "- `ingest_lag_high` becomes `ingest_lag_over_slo`\n"
        "- `ingest_rows_dropped` becomes `ingest_stage_dropped_rows`, and it now "
        "carries the *stage* as a label\n"
        "- `ingest_backfill_slow` is **removed**; nothing pages on it\n\n"
        "The check I ran:\n\n"
        "```sh\n"
        "grep -rn 'ingest_' alerts/ | wc -l\n"
        "```\n\n"
        "Leave `/help/alerts` until I say the page owner signed off.",
    ),
    (
        _LINK_A,
        "done, two of three",
        "1. `/status` and `/ops/ingest` point at the new names.\n"
        "2. `/help/alerts` is untouched, as asked.\n\n"
        "> Your list says the stage is a label; the page shows it as a column.\n\n"
        "Plain line after the quote, with a `code span` at its end.",
    ),
)


def _badge_clicks(state: Any) -> Steps:
    """
    A real click on a question badge and on a decision badge, each on a card
    that shows a badge of another kind beside it, so the click has a kind to
    tell apart. The badges' boxes are read from what ``rail._draw_badges``
    returns as it draws, over one frame; the cursor is checked to have landed
    on the badge's kind.
    """
    from imgui_bundle import imgui

    from pptmstr.model import ObligationKind
    from pptmstr.ui import rail

    drawn: list[tuple[Any, ...]] = []
    real = rail._draw_badges

    def recording(*args: Any) -> Any:
        spans = real(*args)
        drawn.extend(spans)
        return spans

    rail._draw_badges = recording  # type: ignore[assignment]
    try:
        io = imgui.get_io()
        for n, kind in enumerate((ObligationKind.QUESTION, ObligationKind.DECISION)):
            drawn.clear()
            yield None
            # A card whose badges include this kind beside another kind.
            rows: dict[float, list[tuple[Any, ...]]] = {}
            for span in drawn:
                rows.setdefault(span[2], []).append(span)
            target = next(
                (s for row in rows.values() if len(row) > 1 for s in row if s[0] is kind), None
            )
            if target is None:
                raise RuntimeError(f"no card shows a {kind.value} badge beside another kind")
            _, x0, y0, x1, y1 = target
            io.add_mouse_pos_event((x0 + x1) / 2, (y0 + y1) / 2)
            yield None
            io.add_mouse_button_event(0, True)
            yield None
            # Where ImGui took the press. On a live display the window system's
            # own pointer and focus events share the input queue with these, and
            # either can move the press off the badge or clear it; under
            # scripts/xvfb_shot.sh nothing else writes to it.
            pressed = (io.mouse_pos.x, io.mouse_pos.y, imgui.is_mouse_down(0), io.app_focus_lost)
            io.add_mouse_button_event(0, False)
            yield from _frames()
            owed = state.focus.obligation(state.frame_snap)
            if owed is None or owed.kind is not kind:
                px, py, down, lost = pressed
                raise RuntimeError(
                    f"the {kind.value} badge's click left the cursor on {owed!r}; the badge is"
                    f" at x {x0:.0f}..{x1:.0f}, y {y0:.0f}..{y1:.0f} and ImGui took the press"
                    f" at ({px:.0f}, {py:.0f}), button down {down}, focus lost {lost}"
                )
            yield f"70{'ab'[n]}-badge-{kind.name.lower()}-clicked"
            io.add_mouse_pos_event(-1.0, -1.0)
            yield from _frames(2)
    finally:
        rail._draw_badges = real


def _link(state: Any, fixtures: Path) -> Steps:
    """
    This round's changed UI, none of which a bare ``--fake`` run reaches: the
    fake team's card with its badges; the Link leads form with a long-titled
    peer in the dropped rows, hovered, and as the chosen preview, hovered; and
    the link's thread in DETAIL with Markdown bodies inside the provenance bar.

    Two leads of its own are spawned as intents, so the long title and the
    projects are this script's and not the fake fleet's. The list is dropped
    and the combo hovered by real pointer events, and each is checked to have
    landed; the chosen peer is set on the form as a row's click sets it. The
    peer messages are filed as ``ConcernPosted`` in the shape a restore files
    them, since the bus's ``PeerSent`` needs a running session.
    """
    from imgui_bundle import imgui

    from pptmstr import app as pptmstr_app
    from pptmstr import ids
    from pptmstr.channels import log as channel_log
    from pptmstr.intents import AgentSpawned, ConcernPosted, StateChanged
    from pptmstr.model import AgentState, Concern
    from pptmstr.ui import link_form, panes, session_menu

    yield from _until("the fake team", lambda: _team(state) is not None)
    yield from _frames()
    yield "70-card-badges"
    yield from _badge_clicks(state)

    emit = state.bridge.emit
    for sid, task, project in (
        (_LINK_A, "brand pages", "brandsite"),
        (_LINK_B, _LONG_TITLE, "ingest-runbooks-and-alert-catalogue"),
    ):
        cwd = fixtures / project
        cwd.mkdir()
        emit(AgentSpawned((sid, None), None, task, "m", time.time(), cwd=str(cwd)))
        emit(StateChanged((sid, None), AgentState.THINKING))
    yield from _until(
        "the two leads",
        lambda: all((sid, None) in state.frame_snap.nodes for sid in (_LINK_A, _LINK_B)),
    )

    state.link.open_for(_LINK_A)
    yield from _until("the link form", lambda: state.link.is_open)
    yield from _frames()
    io = imgui.get_io()
    form = _window(link_form.TITLE)
    # The combo is the first framed item, under the one line naming this lead.
    start = form.dc.cursor_start_pos
    combo_y = start.y + imgui.get_text_line_height_with_spacing() + imgui.get_frame_height() / 2
    io.add_mouse_pos_event(start.x + 120.0, combo_y)
    yield None
    io.add_mouse_button_event(0, True)
    yield None
    io.add_mouse_button_event(0, False)
    yield from _frames()
    if not state.link.dropped:
        raise RuntimeError(f"the click at y={combo_y:.0f} did not drop the peer list")
    io.add_mouse_pos_event(-1.0, -1.0)
    yield from _frames(3)
    yield "71-link-form-list-dropped"

    rows = session_menu.link_candidates(state.frame_snap, _LINK_A)
    at = next(i for i, c in enumerate(rows) if c.rec.node_id[0] == _LINK_B)
    line = imgui.get_text_line_height_with_spacing()
    spacing = imgui.get_style().item_spacing.y
    above = sum(line * (2 if link_form.candidate_note(c) else 1) + spacing for c in rows[:at])
    # The filter box fs-3 put at the top of the dropped list stands above the rows.
    form_now = state.link.form
    if form_now is not None and form_now.filter is not None:
        above += imgui.get_frame_height() + spacing
    combo = _window("##Combo_")
    io.add_mouse_pos_event(
        combo.dc.cursor_start_pos.x + 60.0, combo.dc.cursor_start_pos.y + above + line / 2
    )
    yield from _frames()
    yield "72-link-form-long-row-hovered"

    # A click on the form's own heading line, outside the list, puts the list up.
    io.add_mouse_pos_event(start.x + 300.0, start.y + line / 2)
    yield None
    io.add_mouse_button_event(0, True)
    yield None
    io.add_mouse_button_event(0, False)
    io.add_mouse_pos_event(-1.0, -1.0)
    yield from _frames()
    if state.link.dropped or state.link.form is None:
        raise RuntimeError("a click beside the list did not put it up, or closed the form")
    state.link.form.peer = _LINK_B
    yield from _frames()
    yield "73-link-form-long-peer-chosen"

    io.add_mouse_pos_event(start.x + 120.0, combo_y)
    yield from _frames()
    yield "74-link-form-chosen-peer-hovered"
    io.add_mouse_pos_event(-1.0, -1.0)
    yield from _frames(3)

    yield from _press(imgui.Key.escape)
    yield from _until("the link form to close", lambda: not state.link.is_open)
    linked = pptmstr_app.link_leads(
        state,
        "ingest-alerts",
        frozenset({_LINK_A, _LINK_B}),
        "Keep the brand site's alert pages in step with the runbook's alert names.",
    )
    if isinstance(linked, channel_log.Refused):
        raise RuntimeError(f"the link was refused: {linked.reason}")
    yield from _until("the link", lambda: linked.channel_id in state.frame_snap.channels)
    for n, (sender, subject, body) in enumerate(_PEER_BODIES):
        recipient = _LINK_B if sender == _LINK_A else _LINK_A
        emit(
            ConcernPosted(
                (sender, None),
                Concern(
                    id=ids.concern(),
                    sender=(sender, None),
                    recipient=(recipient, None),
                    subject=subject,
                    body=body,
                    posted_at=time.time() + n,
                    channel=linked.name,
                    link=linked.channel_id,
                ),
            )
        )
    yield from _until(
        "the peer messages",
        lambda: sum(c.link == linked.channel_id for c in state.frame_snap.concerns.values())
        == len(_PEER_BODIES),
    )
    state.focus.to_link(state.frame_snap.channels[linked.channel_id], (_LINK_A, None))
    state.pending_pane = panes.DETAIL.title
    yield from _frames()
    yield from _pages(_window("DETAIL/##thread"), "75-link-thread-markdown")


SCENARIOS: dict[str, Callable[[Any, Path], Steps]] = {
    "resume": _resume,
    "containment": _containment,
    "failure": _failure,
    "board": _board,
    "spend": _spend,
    "link": _link,
}


if __name__ == "__main__":
    raise SystemExit(main())
