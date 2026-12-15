"""
An untracked file does not hold a launch. A worktree made from ``HEAD`` never has
the checkout's untracked files, so there is nothing for the operator or a requester
to commit before one is made; only a change to a tracked file -- staged or not --
is left behind, and only that holds (``worktree.uncommitted``). New Task and the
request path share that one question, so both follow the same rule.

Real git in scratch repositories under ``tmp_path``, through the request path's
own functions (as ``tests/test_launch_requests_repo.py`` drives them) and through
``launcher.make_worktree`` for New Task.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.model import NewWorktree
from pptmstr.ui import launcher
from tests.test_launch_requests_repo import BRANCH, _state, approve, git, named, park, release

_HERE = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _hermetic_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No operator configuration, no inherited ``GIT_*``, outside every repository."""
    assert not tmp_path.is_relative_to(_HERE)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for name in list(os.environ):
        if name.startswith("GIT_") and name not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path.resolve() / "home"))
    assert worktree.detect(str(tmp_path)) == worktree.NotARepository()


@pytest.fixture
def steward(tmp_path: Path) -> Path:
    """The requester's directory: a plain directory, in no repository."""
    directory = (tmp_path / "steward").resolve()
    directory.mkdir()
    return directory


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The checkout the request names as ``repo``: one commit of ``a.txt``."""
    checkout = (tmp_path / "example-project").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    (checkout / "a.txt").write_text("a\n")
    git(checkout, "add", "a.txt")
    git(checkout, "commit", "-q", "-m", "init")
    return checkout


def _parked(steward: Path, project: Path) -> tuple[Any, NewWorktree]:
    """A request naming ``project``, parked and released, ready to approve."""
    state = _state()
    plan = park(state, steward, named(project))
    assert isinstance(plan, NewWorktree), plan
    assert release(state, steward, named(project)) == launchrequest.Planned.of(plan)
    return state, plan


@pytest.mark.parametrize(
    "change, holds",
    [("untracked", False), ("modified", True), ("staged", True), ("deleted", True)],
)
def test_only_a_change_to_a_tracked_file_is_uncommitted(
    project: Path, change: str, holds: bool
) -> None:
    if change == "untracked":
        (project / "stray.txt").write_text("s\n")
    elif change == "modified":
        (project / "a.txt").write_text("changed\n")
    elif change == "staged":
        (project / "new.txt").write_text("n\n")
        git(project, "add", "new.txt")
    else:
        (project / "a.txt").unlink()
    assert worktree.uncommitted(str(project)) is holds


def test_an_untracked_file_does_not_hold_a_requested_launch(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    (project / "stray.txt").write_text("s\n")
    state, plan = _parked(steward, project)

    assert approve(state) is None
    made = Path(plan.path)
    assert (made / "a.txt").read_text() == "a\n"
    assert not (made / "stray.txt").exists()


def _statuses(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []
    real = worktree._run

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        if "status" in argv:
            seen.append(argv)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)
    return seen


def test_a_tracked_change_the_press_found_is_launched_past_by_the_approve(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The press that reads the checkout runs the one ``status`` New Task runs, and a
    change it finds is on the row (``test_request_parity``); the approve that follows
    has accepted it, as New Task's second press does, and asks nothing again.
    """
    (project / "a.txt").write_text("changed\n")
    statuses = _statuses(monkeypatch)
    state = _state()
    plan = park(state, steward, named(project))
    assert isinstance(plan, NewWorktree) and plan.uncommitted_accepted
    assert len(statuses) == 1 and "--untracked-files=no" in statuses[0]
    planned = release(state, steward, named(project))
    assert planned == launchrequest.Planned.of(plan)

    assert approve(state) is None

    assert len(statuses) == 1
    made = Path(plan.path)
    assert (made / "a.txt").read_text() == "a\n"


def test_a_tracked_change_after_a_clean_press_still_holds_the_launch_naming_the_checkout(
    steward: Path, project: Path
) -> None:
    """
    A change the press did not see is not one the operator accepted: the launch's own
    ``status`` holds it, naming the checkout the worktree is made from -- here the
    ``repo`` the request named, not the requester's own directory.
    """
    state, plan = _parked(steward, project)
    assert not plan.uncommitted_accepted
    (project / "a.txt").write_text("changed\n")

    made = approve(state)

    assert isinstance(made, launcher.UncommittedFound), made
    assert made.unread is None
    assert str(project) in made.reason and "your checkout" not in made.reason
    assert "gained changes" in made.reason
    assert not Path(plan.path).exists()
    assert str(project) in launchrequest.reply(launchrequest.Held(made.reason))


def test_an_untracked_file_does_not_hold_new_task(steward: Path, project: Path) -> None:
    """New Task asks the same question, so it follows the same rule."""
    (project / "stray.txt").write_text("s\n")
    _, plan = _parked(steward, project)

    assert launcher.make_worktree(plan) is None
    assert (Path(plan.path) / "a.txt").exists()


def test_new_task_still_holds_on_a_tracked_change(steward: Path, project: Path) -> None:
    (project / "a.txt").write_text("changed\n")
    plan = launcher.plan_worktree(launcher.read_checkout(str(project)), BRANCH, {})
    assert isinstance(plan, NewWorktree)

    made = launcher.make_worktree(plan)

    assert isinstance(made, launcher.UncommittedFound) and made.unread is None
    assert not Path(plan.path).exists()


def test_an_untracked_file_a_clean_filter_names_runs_no_filter(
    project: Path, tmp_path: Path
) -> None:
    """
    The clean filters ``status`` runs are those of stat-dirty tracked files, as
    before: an untracked file is never hashed, so its filter does not run.
    """
    marker = tmp_path / "clean-ran"
    program = tmp_path / "clean.sh"
    program.write_text(f'#!/bin/sh\ntouch "{marker}"\ncat\n')
    program.chmod(0o755)
    git(project, "config", "filter.probe.clean", str(program))
    (project / ".gitattributes").write_text("*.probe filter=probe\n")
    git(project, "add", ".gitattributes")
    git(project, "commit", "-q", "-m", "attributes")
    marker.unlink(missing_ok=True)
    (project / "stray.probe").write_text("s\n")

    assert worktree.uncommitted(str(project)) is False
    assert not marker.exists()
