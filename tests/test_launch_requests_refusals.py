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
)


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
    The press's read and the approve's plan, as the request path makes them.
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


def test_a_moved_head_says_it_is_no_longer_the_commit_the_press_read(
    requester: tuple[Path, Path],
) -> None:
    _, linked = requester
    plan = _plan(linked)
    (linked / "later.txt").write_text("later\n")
    git(linked, "add", "later.txt")
    git(linked, "commit", "-q", "-m", "later")

    made = app._make_requested(plan)

    assert made == launcher.WorktreeRefused(
        f"the HEAD of {plan.run_in} is no longer {plan.base[:12]}, the commit the press "
        f"read and the operator approved (now: {_head(linked)[:12]}), "
        "so nothing was launched; ask again if the session is still wanted"
    )
    assert git(linked, "branch", "--list", "req-branch") == ""


def test_changes_the_press_did_not_see_hold_and_say_commit_or_stash(
    requester: tuple[Path, Path],
) -> None:
    _, linked = requester
    plan = _plan(linked)
    (linked / "a.txt").write_text("changed\n")

    made = app._make_requested(plan)

    assert made == launcher.UncommittedFound(
        f"{plan.run_in}, the checkout the worktree is made from, gained changes to tracked "
        "files that are not committed after the press read it clean, so "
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


def test_a_branch_taken_since_the_press_names_only_the_requests_own(
    requester: tuple[Path, Path],
) -> None:
    _, linked = requester
    plan = _plan(linked)
    git(linked, "branch", "req-branch")

    made = app._make_requested(plan)

    assert made == launcher.WorktreeRefused(
        f"the branch 'req-branch' already exists, or its path {plan.path} or its worktree "
        "name is already in use, so nothing was launched; ask again with another branch"
    )


def test_the_worktree_is_made_outside_untrusted_as_new_task_makes_it(
    requester: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    One ``make_worktree``, run plain: the checkout is the operator's to have
    approved, and no filter is emptied for a request that New Task would not.
    """
    _, linked = requester
    plan = _plan(linked)
    real = launcher.make_worktree
    calls: list[bool] = []

    def counted(p: NewWorktree) -> object:
        calls.append(worktree._UNTRUSTED.get())
        return real(p)

    monkeypatch.setattr(launcher, "make_worktree", counted)
    assert app._make_requested(plan) is None
    assert calls == [False]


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
    assert "HEAD of /repo is no longer" in moved.reason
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
