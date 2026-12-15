"""
Git run for a checkout a request named runs no program its requester could have
written, inside ``worktree.untrusted`` (rev-sreq #2).

Each vector is a real repository under the test's temporary directory, built the way
a contained requester could build it, and run through the request's chain of calls:
``launcher.read_checkout``, then ``plan_worktree`` and ``make_worktree``, every one
inside ``worktree.untrusted`` (``request_path``). A program that runs leaves a marker
file. The wiring half asserts what ``app`` puts inside ``untrusted``: the reads the
Approve press makes (the checkout and the ``.claude/`` comparison), and not the
worktree's creation, which is New Task's, nor New Task's own calls.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Asked, Request, Requester
from pptmstr.model import LaunchSpec, NewWorktree
from pptmstr.ui import launcher
from tests.test_launch_requests import launch_as_released

_HERE = Path(__file__).resolve().parent.parent

# Every hook name git runs, as `githooks(5)` lists them for 2.39.
HOOKS = (
    "applypatch-msg pre-applypatch post-applypatch pre-commit pre-merge-commit "
    "prepare-commit-msg commit-msg post-commit pre-rebase post-checkout post-merge "
    "pre-push pre-receive update proc-receive post-receive post-update "
    "reference-transaction push-to-checkout pre-auto-gc post-rewrite sendemail-validate "
    "fsmonitor-watchman p4-changelist p4-prepare-changelist p4-post-changelist "
    "p4-pre-submit post-index-change"
).split()


@pytest.fixture(autouse=True)
def _hermetic_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """
    tests/test_worktree.py's isolation: no operator configuration, no inherited
    ``GIT_*``, and a temporary directory outside every repository.
    """
    assert not tmp_path.is_relative_to(_HERE)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for name in list(os.environ):
        if name.startswith("GIT_") and name not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path.resolve() / "home"))
    assert worktree.detect(str(tmp_path)) == worktree.NotARepository()


def git(cwd: Path, *args: str) -> str:
    """The fixture's own git, with an identity, and no hook of its own run."""
    env = dict(os.environ)
    env.update(
        LC_ALL="C",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    done = subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return done.stdout


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    directory = tmp_path / "marks"
    directory.mkdir()
    return directory


def program(path: Path, marks: Path, label: str) -> Path:
    """An executable that leaves ``marks/<label>`` and passes its input through."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho "$(pwd) $*" >> "{marks / label}"\ncat\n')
    path.chmod(0o755)
    return path


def every_hook(directory: Path, marks: Path, label: str) -> None:
    for hook in HOOKS:
        program(directory / hook, marks, f"{label}-{hook}")


def ran(marks: Path) -> list[str]:
    return sorted(p.name for p in marks.iterdir())


@pytest.fixture
def requester(tmp_path: Path) -> tuple[Path, Path]:
    """
    The operator's main checkout ``M`` with one commit, and the linked worktree
    ``W`` a requester runs in, both resolved.
    """
    main = (tmp_path / "M").resolve()
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "a.txt").write_text("a\n")
    git(main, "add", "a.txt")
    git(main, "commit", "-q", "-m", "init")
    linked = (tmp_path / "W").resolve()
    git(main, "worktree", "add", "-q", str(linked), "-b", "w")
    return main, linked


def ignored(main: Path, pattern: str) -> None:
    """What the requester writes into ``info/exclude``, so ``status`` reads clean."""
    with (main / ".git" / "info" / "exclude").open("a") as f:
        f.write(pattern + "\n")


def request_path(directory: Path, *, guarded: bool = True) -> object:
    """
    The request's chain: the checkout read, then the plan from that read and the
    worktree made, each inside ``untrusted`` when ``guarded``. ``app`` wraps the read
    only; the creation is wrapped here to pin what the wrapper covers for any git
    call. Returns what ``make_worktree`` said, or the hold.
    """
    with worktree.untrusted() if guarded else nullcontext():
        read = launcher.read_checkout(str(directory))
    plan = launcher.plan_worktree(read, "req-branch", {})
    if isinstance(plan, launcher.WorktreeHeld):
        return plan
    with worktree.untrusted() if guarded else nullcontext():
        return launcher.make_worktree(plan, launcher.UnfinishedWorktrees())


# -- the vectors ------------------------------------------------------------------------


def _relative_hooks(requester: tuple[Path, Path], marks: Path) -> Path:
    """The operator's ``core.hooksPath=.githooks``; the requester writes ``W/.githooks``."""
    main, linked = requester
    git(main, "config", "core.hooksPath", ".githooks")
    every_hook(linked / ".githooks", marks, "W")
    ignored(main, ".githooks/")
    return linked


def test_without_untrusted_the_requesters_hooks_run(
    requester: tuple[Path, Path], marks: Path
) -> None:
    """The measurement the fix answers, and New Task's behaviour, which is unchanged."""
    linked = _relative_hooks(requester, marks)
    assert request_path(linked, guarded=False) is None
    assert ran(marks) == ["W-post-checkout", "W-reference-transaction"]


def test_a_relative_hooks_path_in_the_requesters_checkout_runs_nothing(
    requester: tuple[Path, Path], marks: Path
) -> None:
    linked = _relative_hooks(requester, marks)
    assert request_path(linked) is None
    assert ran(marks) == []


def _decoy(requester: tuple[Path, Path], tmp_path: Path) -> Path:
    """
    The requester's ``.git`` file rewritten to name an admin directory in a clone it
    made, which names it back: the module docstring's decoy. Returns the clone.
    """
    main, linked = requester
    decoy = (tmp_path / "D").resolve()
    git(tmp_path, "clone", "-q", str(main), str(decoy))
    admin = decoy / ".git" / "worktrees" / "W"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{linked / '.git'}\n")
    (admin / "commondir").write_text("../..\n")
    (admin / "HEAD").write_text(git(linked, "rev-parse", "HEAD"))
    (admin / "index").write_bytes((main / ".git" / "worktrees" / "W" / "index").read_bytes())
    (linked / ".git").write_text(f"gitdir: {admin}\n")
    return decoy


def test_a_decoy_repositorys_hooks_do_not_run(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    decoy = _decoy(requester, tmp_path)
    every_hook(decoy / ".git" / "hooks", marks, "DECOY")
    assert request_path(requester[1]) is None
    assert ran(marks) == []


def test_a_decoy_repositorys_fsmonitor_does_not_run(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    decoy = _decoy(requester, tmp_path)
    watcher = program(tmp_path / "fsmonitor", marks, "fsmonitor")
    git(decoy, "config", "core.fsmonitor", str(watcher))
    assert request_path(requester[1]) is None
    assert ran(marks) == []


def test_a_smudge_filter_the_requester_committed_does_not_run_and_refuses(
    requester: tuple[Path, Path], marks: Path
) -> None:
    """
    The operator's filter names a relative command, and the requester commits the
    program and the attribute that selects it. The checkout runs it in the new
    worktree, where the committed program is. Under ``untrusted`` it does not run,
    and the worktree that needed it is not made.
    """
    main, linked = requester
    git(main, "config", "filter.x.smudge", "./tools/smudge")
    git(main, "config", "filter.x.clean", "cat")
    program(linked / "tools" / "smudge", marks, "smudge")
    (linked / ".gitattributes").write_text("zz.txt filter=x\n")
    (linked / "zz.txt").write_text("z\n")
    git(linked, "add", "-A")
    git(linked, "commit", "-q", "-m", "session")
    # Older than the index, so `status` hashes nothing and the add is what is tested.
    for tracked in ("a.txt", ".gitattributes", "zz.txt", "tools/smudge"):
        os.utime(linked / tracked, (1, 1))
    git(linked, "update-index", "--refresh")

    made = request_path(linked)

    assert ran(marks) == []
    assert isinstance(made, launcher.WorktreeRefused), made
    assert "smudge filter x failed" in made.reason


def test_a_clean_filter_the_requester_selected_does_not_run_in_status(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """
    The operator's filter, chosen for a tracked file by ``info/attributes``, which a
    contained requester can write, and the file made stat-dirty: the request's
    ``status`` would run its ``clean``. It does not, and the launch is held.
    """
    main, linked = requester
    cleaner = program(tmp_path / "cleaner", marks, "clean")
    git(main, "config", "filter.y.clean", str(cleaner))
    (main / ".git" / "info" / "attributes").write_text("a.txt filter=y\n")
    os.utime(linked / "a.txt", (1, 1))

    made = request_path(linked)

    assert ran(marks) == []
    assert isinstance(made, launcher.UncommittedFound), made
    assert "could not be read" in made.reason


def test_a_long_running_process_filter_does_not_run(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """``process`` is asked for ahead of ``smudge`` and ``clean``, so it is emptied too."""
    main, linked = requester
    git(main, "config", "filter.p.process", str(program(tmp_path / "proc", marks, "process")))
    (main / ".git" / "info" / "attributes").write_text("a.txt filter=p\n")

    made = request_path(linked)

    assert ran(marks) == []
    assert made is not None


def test_a_driver_name_holding_an_equals_sign_is_still_neutralised(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """
    ``-c`` would split this name at its ``=``; the environment entries do not.
    Nothing is made: ``status`` meets the driver first and cannot say.
    """
    main, linked = requester
    smudger = program(tmp_path / "smudger", marks, "smudge")
    cleaner = program(tmp_path / "cleaner", marks, "clean")
    with (main / ".git" / "config").open("a") as f:
        f.write(f'[filter "a=b"]\n\tsmudge = {smudger}\n\tclean = {cleaner}\n')
    (main / ".git" / "info" / "attributes").write_text("a.txt filter=a=b\n")

    made = request_path(linked)

    assert ran(marks) == []
    assert isinstance(made, launcher.UncommittedFound), made
    assert "clean filter 'a=b' failed" in made.reason


def test_a_read_of_a_sound_checkout_says_the_same_under_untrusted(
    requester: tuple[Path, Path],
) -> None:
    """``untrusted`` changes what runs, not what a reading of a sound checkout says."""
    main, linked = requester
    plain = launcher.read_checkout(str(linked))
    with worktree.untrusted():
        guarded = launcher.read_checkout(str(linked))
    assert guarded == plain
    assert guarded.checkout == worktree.LinkedWorktree(root=str(linked), main_root=str(main))
    assert isinstance(guarded.head, str)


def test_untrusted_is_left_behind_on_exit(requester: tuple[Path, Path], marks: Path) -> None:
    linked = _relative_hooks(requester, marks)
    with worktree.untrusted():
        assert worktree._UNTRUSTED.get() is True
    assert worktree._UNTRUSTED.get() is False
    assert request_path(linked, guarded=False) is None
    assert "W-post-checkout" in ran(marks)


def test_a_driver_listing_that_fails_is_the_calls_failure(tmp_path: Path) -> None:
    """A directory git cannot enter answers in git's words, and nothing else is run."""
    with worktree.untrusted():
        answer = worktree.detect(str(tmp_path / "missing"))
    assert isinstance(answer, worktree.Unclassified)
    assert "cannot change to" in answer.reason


@pytest.mark.parametrize(
    ("listed", "names"),
    [
        ("", ()),
        ("filter.x.smudge\0filter.x.clean\0", ("x",)),
        ("filter.a.b.process\0filter.lfs.required\0", ("a.b", "lfs")),
        ("filter.noname\0", ()),
        ("filter.a=b.smudge\0", ("a=b",)),
    ],
)
def test_driver_names_are_read_from_the_listing(listed: str, names: tuple[str, ...]) -> None:
    assert worktree._filter_drivers(listed) == names


# -- the wiring -------------------------------------------------------------------------


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def _app(bridge: Bridge) -> Any:
    from pptmstr.app import AppState
    from pptmstr.pool import SessionPool
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    state = AppState(store=Store(), bridge=bridge, settings=Settings())
    state.pool = SessionPool(bridge, cap=0)
    return state


def test_the_press_reads_the_requesters_checkout_under_untrusted(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr import app

    seen: list[bool] = []

    def read(directory: str, base_ref: str = "HEAD") -> launcher.CheckoutRead:
        seen.append(worktree._UNTRUSTED.get())
        return launcher.CheckoutRead(directory, worktree.NotARepository())

    monkeypatch.setattr(launcher, "read_checkout", read)
    state = _app(bridge)
    asked = {"branch": "feat-x", "task": "t\nu", "reason": "r"}
    bridge.submit(
        app._measure_request(state, "req-1", str(tmp_path), asked, confirmed=True)
    ).result(timeout=5.0)
    assert seen == [True]


PLAN = NewWorktree(
    run_in="/repo",
    main_root="/repo",
    branch="feat-x",
    path="/home/me/.pptmstr/worktrees/repo/feat-x",
    base="0123456789abcdef0123456789abcdef01234567",
)


def test_the_press_compares_claude_and_asks_for_changes_under_untrusted(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr import app

    seen: list[bool] = []

    def read(directory: str, base_ref: str = "HEAD") -> launcher.CheckoutRead:
        return launcher.CheckoutRead(directory, worktree.MainCheckout(directory))

    def compare(run_in: str, base: str) -> tuple[str, ...]:
        seen.append(worktree._UNTRUSTED.get())
        return ()

    def status(run_in: str) -> tuple[str, ...]:
        seen.append(worktree._UNTRUSTED.get())
        return ()

    monkeypatch.setattr(launcher, "read_checkout", read)
    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(worktree, "claude_changes", compare)
    monkeypatch.setattr(worktree, "uncommitted_paths", status)
    state = _app(bridge)
    asked = {"branch": "feat-x", "task": "t\nu", "reason": "r"}
    resolved = bridge.submit(
        app._measure_request(state, "req-1", str(tmp_path), asked, confirmed=True)
    ).result(timeout=5.0)
    assert resolved == PLAN
    assert seen == [True, True]
    assert worktree._UNTRUSTED.get() is False


def test_the_approve_makes_the_worktree_as_new_task_does(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[bool] = []
    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(
        launcher, "make_worktree", lambda plan: seen.append(worktree._UNTRUSTED.get())
    )
    state = _app(bridge)
    request = Request(
        id="sess-req-toolu_01",
        requester=Requester(("sess-requester", None), Policy.PERMISSIVE, False, str(tmp_path)),
        asked=Asked(branch="feat-x", task="t\nu", reason="r", policy=Policy.PERMISSIVE),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=2.0,
    )
    state.request_reads[request.id] = launcher.CheckoutRead(
        str(tmp_path), worktree.NotARepository()
    )
    outcome = bridge.submit(launch_as_released(state, request)).result(timeout=5.0)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert seen == [False]
    assert worktree._UNTRUSTED.get() is False


def test_new_task_makes_its_worktree_as_before(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr import app, templates

    seen: list[bool] = []
    monkeypatch.setattr(
        launcher, "make_worktree", lambda plan: seen.append(worktree._UNTRUSTED.get())
    )
    state = _app(bridge)
    spec = LaunchSpec(task="t", model="m", cwd=PLAN.path, worktree=PLAN)
    outcome = bridge.submit(app._go(state, spec, templates.SOLO, "launch")).result(timeout=5.0)
    assert isinstance(outcome, app.LaunchStarted), outcome
    assert seen == [False]
