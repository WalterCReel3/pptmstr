"""
A request's launch refusals are worded for the request path (``app._make_requested``),
and New Task's are unchanged.

``launcher.make_worktree``'s reasons are New Task's: the modal, a press of launch,
a directory to set. A requester has none of them. The real-repository cases run the
request path's git (``read_checkout``, ``plan_worktree``, then ``_make_requested``)
against a checkout built as tests/test_launch_requests_hooks.py builds one; the
wiring cases go through ``app._launch_from_request`` with ``make_worktree`` stood in.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Asked, Request, Requester
from pptmstr.model import NewWorktree
from pptmstr.ui import launcher
from tests.test_launch_requests import launch_as_released
from tests.test_launch_requests_hooks import (  # noqa: F401 - autouse: hermetic git
    _hermetic_git,
    git,
    program,
    ran,
)

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    directory = tmp_path / "marks"
    directory.mkdir()
    return directory


@pytest.fixture
def requester(tmp_path: Path) -> tuple[Path, Path]:
    """
    The operator's main checkout and the requester's linked worktree in it.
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


# Words a requester cannot act on: they belong to New Task.
NEW_TASK_WORDS = ("modal", "press launch", "set the directory", "leave the branch empty")


def _plan(linked: Path, branch: str = "req-branch") -> NewWorktree:
    """
    The park's read and the approve's plan, as the request path makes them.
    """
    with worktree.untrusted():
        read = launcher.read_checkout(str(linked))
    plan = launcher.plan_worktree(read, branch, {})
    assert isinstance(plan, NewWorktree), plan
    return plan


def _new_task_free(reason: str) -> None:
    assert not any(words in reason for words in NEW_TASK_WORDS), reason


def _head(directory: Path) -> str:
    return git(directory, "rev-parse", "HEAD").strip()


# -- against a real repository ----------------------------------------------------------


def test_a_moved_head_says_it_moved_after_the_park(requester: tuple[Path, Path]) -> None:
    _, linked = requester
    plan = _plan(linked)
    (linked / "later.txt").write_text("later\n")
    git(linked, "add", "later.txt")
    git(linked, "commit", "-q", "-m", "later")

    made = app._make_requested(plan)

    assert made == launcher.WorktreeRefused(
        f"the HEAD of {plan.run_in} moved after the request parked: it is no longer "
        f"{plan.base[:12]}, the commit the operator approved (now: {_head(linked)[:12]}), "
        "so nothing was launched; ask again if the session is still wanted"
    )
    assert git(linked, "branch", "--list", "req-branch") == ""


def test_uncommitted_changes_hold_and_say_commit_or_stash(requester: tuple[Path, Path]) -> None:
    _, linked = requester
    plan = _plan(linked)
    (linked / "a.txt").write_text("changed\n")

    made = app._make_requested(plan)

    assert made == launcher.UncommittedFound(
        f"{plan.run_in}, the checkout the worktree is made from, has changes to tracked "
        "files that are not committed, and a request is never launched past them, so "
        "nothing was launched; commit or stash them and ask again"
    )


def test_a_held_reply_says_its_reason_once_and_names_the_base(
    requester: tuple[Path, Path],
) -> None:
    """
    The hold's reason already names the checkout and says what to do, so the
    reply adds nothing to it: a second instruction would name a checkout the
    requester may not have asked from.
    """
    _, linked = requester
    plan = _plan(linked)
    (linked / "a.txt").write_text("changed\n")
    made = app._make_requested(plan)
    assert isinstance(made, launcher.UncommittedFound), made

    said = launchrequest.reply(launchrequest.Held(made.reason))

    assert said == f"No session was started: {made.reason}"
    assert said.count(plan.run_in) == 1 and said.count("ask again") == 1
    assert "own checkout" not in said


def test_a_branch_taken_since_the_park_names_only_the_requests_own(
    requester: tuple[Path, Path],
) -> None:
    _, linked = requester
    plan = _plan(linked)
    git(linked, "branch", "req-branch")

    made = app._make_requested(plan)

    assert made == launcher.WorktreeRefused(
        f"the branch 'req-branch' or the path {plan.path} is in use now, "
        "so nothing was launched; ask again with another branch"
    )


def _smudge_needed(requester: tuple[Path, Path], marks: Path) -> Path:
    """
    tests/test_launch_requests_hooks.py's committed smudge filter.
    """
    main, linked = requester
    git(main, "config", "filter.x.smudge", "./tools/smudge")
    git(main, "config", "filter.x.clean", "cat")
    program(linked / "tools" / "smudge", marks, "smudge")
    (linked / ".gitattributes").write_text("zz.txt filter=x\n")
    (linked / "zz.txt").write_text("z\n")
    git(linked, "add", "-A")
    git(linked, "commit", "-q", "-m", "session")
    for tracked in ("a.txt", ".gitattributes", "zz.txt", "tools/smudge"):
        os.utime(linked / tracked, (1, 1))
    git(linked, "update-index", "--refresh")
    return linked


def _left_for_the_operator(plan: NewWorktree) -> launcher.WorktreeRefused:
    """
    The refusal for a checkout that needed a filter. Under ``untrusted`` the checkout
    fails after git has registered the worktree (``worktree.create``), which is left
    where it is and named.
    """
    return launcher.WorktreeRefused(
        f"{app.REQUEST_NEEDS_FILTER}; git had registered the worktree at {plan.path}, "
        f"on the new branch {plan.branch!r}, before its checkout failed, and both were "
        "left as they are for the operator to remove"
    )


def _registered(plan: NewWorktree) -> bool:
    """
    Whether a worktree on ``plan``'s branch is registered at ``plan``'s path.
    """
    entries = worktree.list_worktrees(plan.run_in)
    assert not isinstance(entries, worktree.GitFailed), entries
    return any(
        os.path.realpath(entry.path) == os.path.realpath(plan.path)
        and entry.branch == f"refs/heads/{plan.branch}"
        for entry in entries
    )


def test_a_checkout_that_needs_a_smudge_filter_is_refused_in_the_requests_words(
    requester: tuple[Path, Path], marks: Path
) -> None:
    linked = _smudge_needed(requester, marks)
    plan = _plan(linked)

    made = app._make_requested(plan)

    assert made == _left_for_the_operator(plan)
    assert _registered(plan)
    assert ran(marks) == []


def test_a_status_that_needs_a_clean_filter_is_refused_not_held(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """
    New Task holds this one; a request has no press that accepts it.
    """
    main, linked = requester
    git(main, "config", "filter.y.clean", str(program(tmp_path / "cleaner", marks, "clean")))
    (main / ".git" / "info" / "attributes").write_text("a.txt filter=y\n")
    os.utime(linked / "a.txt", (1, 1))

    made = app._make_requested(_plan(linked))

    assert made == launcher.WorktreeRefused(app.REQUEST_NEEDS_FILTER)
    assert ran(marks) == []


def test_a_needed_filter_is_never_tried_again_without_the_emptying(
    requester: tuple[Path, Path], marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    One ``make_worktree``, inside ``untrusted``, and the refusal is its answer.
    """
    linked = _smudge_needed(requester, marks)
    plan = _plan(linked)
    real = launcher.make_worktree
    calls: list[bool] = []

    def counted(p: NewWorktree) -> object:
        calls.append(worktree._UNTRUSTED.get())
        return real(p)

    monkeypatch.setattr(launcher, "make_worktree", counted)
    made = app._make_requested(plan)
    assert calls == [True]
    assert made == _left_for_the_operator(plan)
    assert ran(marks) == []


def test_a_filter_listed_but_not_needed_launches(requester: tuple[Path, Path]) -> None:
    """
    A driver the checkout never selects (git-lfs installed globally) refuses nothing.
    """
    main, linked = requester
    git(main, "config", "filter.lfs.smudge", "git-lfs smudge -- %f")
    git(main, "config", "filter.lfs.required", "true")
    assert app._make_requested(_plan(linked)) is None


def test_new_tasks_words_and_outcomes_are_unchanged(requester: tuple[Path, Path]) -> None:
    """
    ``make_worktree`` outside ``untrusted`` answers exactly as it did, with the
    new fields set beside the same reason.
    """
    _, linked = requester
    plan = _plan(linked)
    (linked / "a.txt").write_text("changed\n")
    held = launcher.make_worktree(plan, launcher.UnfinishedWorktrees())
    assert held == launcher.UncommittedFound(
        f"{linked} has uncommitted changes, and the worktree will not have them -- "
        "nothing was made; press launch again to launch without them"
    )
    git(linked, "commit", "-q", "-am", "later")
    moved = launcher.make_worktree(plan, launcher.UnfinishedWorktrees())
    now = _head(linked)[:12]
    assert moved == launcher.WorktreeRefused(
        f"the HEAD of {linked} is no longer {plan.base[:12]}, the commit the modal showed "
        f"(now: {now}) -- nothing was made, and the modal reads the checkout again",
        moved_to=now,
    )
    fresh = _plan(linked)
    git(linked, "branch", "req-branch")
    taken = launcher.make_worktree(fresh, launcher.UnfinishedWorktrees())
    assert taken == launcher.WorktreeRefused(
        "a branch named 'req-branch' already exists -- name a new branch, or, to "
        "continue on it, set the directory to a worktree that has it checked out "
        "and leave the branch empty",
        in_use=True,
    )


def test_a_status_git_cannot_read_carries_gits_words(
    requester: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``unread`` is set from the failed ``status`` and nothing else, and a request
    is refused with those words rather than held.
    """
    _, linked = requester
    plan = _plan(linked)
    failed = worktree.GitFailed("status", 128, "fatal: index file corrupt")
    monkeypatch.setattr(worktree, "uncommitted", lambda directory: failed)

    held = launcher.make_worktree(plan, launcher.UnfinishedWorktrees())
    assert isinstance(held, launcher.UncommittedFound)
    assert held.unread == "fatal: index file corrupt"
    assert held.reason.endswith("press launch again to launch anyway")

    made = app._make_requested(plan)
    assert made == launcher.WorktreeRefused(
        f"whether {plan.run_in} has uncommitted changes could not be read "
        "(fatal: index file corrupt), so nothing was launched; ask again once git can "
        "read it"
    )


# -- the record a filter failure leaves -------------------------------------------------


@pytest.mark.parametrize(
    ("stderr", "drivers", "failed"),
    [
        ("fatal: zz.txt: smudge filter x failed\n", ("x",), True),
        ("fatal: a.txt: clean filter 'a=b' failed\n", ("a=b",), True),
        ("fatal: zz.txt: smudge filter x failed\n", ("y",), False),
        ("fatal: zz.txt: smudge filter x failed\n", (), False),
        ("fatal: a branch named 'x' already exists\n", ("x",), False),
    ],
)
def test_a_filter_failure_is_git_naming_a_driver_it_was_run_without(
    stderr: str, drivers: tuple[str, ...], failed: bool
) -> None:
    assert worktree.failed_on_filter(stderr, drivers) is failed


def test_the_record_is_the_blocks_own(requester: tuple[Path, Path], marks: Path) -> None:
    linked = _smudge_needed(requester, marks)
    plan = _plan(linked)
    with worktree.untrusted() as met:
        launcher.make_worktree(plan, launcher.UnfinishedWorktrees())
    assert met.needed_filter
    with worktree.untrusted() as clean:
        launcher.read_checkout(str(linked))
    assert not clean.needed_filter
    assert worktree._RECORD.get() is None


# -- through the request path, make_worktree stood in -----------------------------------


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


PLAN = NewWorktree(
    run_in="/repo",
    main_root="/repo",
    branch="feat-x",
    path="/home/me/.pptmstr/worktrees/repo/feat-x",
    base="0123456789abcdef0123456789abcdef01234567",
)


def _launched(bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, made: Any) -> Any:
    from pptmstr.app import AppState
    from pptmstr.pool import SessionPool
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(launcher, "make_worktree", lambda plan: made)
    state = AppState(store=Store(), bridge=bridge, settings=Settings())
    state.pool = SessionPool(bridge, cap=0)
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
    return bridge.submit(launch_as_released(state, request)).result(timeout=5.0)


def test_the_request_path_answers_in_its_own_words(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    held = _launched(
        bridge,
        monkeypatch,
        tmp_path,
        launcher.UncommittedFound("New Task's words; press launch again"),
    )
    assert isinstance(held, launchrequest.Held), held
    assert "commit or stash them and ask again" in held.reason
    _new_task_free(held.reason)

    moved = _launched(
        bridge,
        monkeypatch,
        tmp_path,
        launcher.WorktreeRefused("the commit the modal showed", moved_to="fedcba987654"),
    )
    assert isinstance(moved, launchrequest.Refused), moved
    assert "HEAD of /repo moved after the request parked" in moved.reason
    assert "now: fedcba987654" in moved.reason
    _new_task_free(moved.reason)

    unread = _launched(
        bridge,
        monkeypatch,
        tmp_path,
        launcher.UncommittedFound("press launch again to launch anyway", unread="index.lock"),
    )
    assert isinstance(unread, launchrequest.Refused), unread
    assert "could not be read (index.lock)" in unread.reason
    _new_task_free(unread.reason)

    taken = _launched(
        bridge,
        monkeypatch,
        tmp_path,
        launcher.WorktreeRefused("set the directory ... leave the branch empty", in_use=True),
    )
    assert isinstance(taken, launchrequest.Refused), taken
    assert "ask again with another branch" in taken.reason
    _new_task_free(taken.reason)


def test_any_other_refusal_is_gits_failure_as_it_was(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    said = "git worktree add failed (exit 128): disk full -- the branch was removed again"
    refused = _launched(bridge, monkeypatch, tmp_path, launcher.WorktreeRefused(said))
    assert refused == launchrequest.Refused(said)
