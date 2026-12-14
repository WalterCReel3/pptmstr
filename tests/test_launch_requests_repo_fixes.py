"""
A request naming pptmstr's own repository is planned as New Task plans it, at every
rung: a plain linked worktree, never a clone, and not held. A contained session
started inside pptmstr's own checkout is refused where the launch is made
(``app._start_launch``), as New Task refuses it, and not at the request.

Real git in scratch repositories under ``tmp_path``; ``launcher.OWN_CHECKOUT`` is
pointed at one of them to stand in for pptmstr's own.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, launchrequest, worktree
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Request, Requester
from pptmstr.model import LaunchSpec, NewWorktree, NodeId
from pptmstr.ui import launcher

_HERE = Path(__file__).resolve().parent.parent
ROOT: NodeId = ("sess-asker", None)
RID = "ask"
ARGS: dict[str, Any] = {"branch": "req-branch", "task": "Build X.\nAll it needs.", "reason": "r"}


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


def git(cwd: Path, *args: str) -> str:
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


def repository(path: Path) -> Path:
    """A main checkout with one commit at ``path``."""
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("a\n")
    git(path, "add", "a.txt")
    git(path, "commit", "-q", "-m", "init")
    return path.resolve()


@pytest.fixture
def own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    pptmstr's own main repository, run from a linked worktree of it, as this tree
    is: ``launcher.OWN_CHECKOUT`` is the linked worktree.
    """
    main = repository(tmp_path / "src" / "pptmstr")
    linked = (tmp_path / "wt" / "pptmstr" / "feature").resolve()
    git(main, "worktree", "add", "-q", "-b", "feature", str(linked))
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(linked))
    return main


@pytest.fixture
def steward(tmp_path: Path) -> Path:
    directory = (tmp_path / "steward").resolve()
    directory.mkdir()
    return directory


def named(repo: Path, policy: Policy = Policy.STRICT) -> dict[str, Any]:
    return {**ARGS, "repo": str(repo), "policy": policy.value}


def park(cwd: Path, args: dict[str, Any], state: Any = None) -> Any:
    """The read the Approve press makes (``confirmed``)."""
    state = state if state is not None else _state()
    return asyncio.run(app._measure_request(state, RID, str(cwd), args, confirmed=True))


def _state() -> Any:
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    return app.AppState(store=Store(), bridge=Bridge(), settings=Settings())


# -- pptmstr's own repository ------------------------------------------------------------


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("named_as", ["main", "linked", "requester"])
def test_pptmstrs_own_repository_is_planned_as_new_task_plans_it_at_every_rung(
    own: Path, steward: Path, named_as: str, policy: Policy
) -> None:
    """
    Whichever checkout of the repository is named, or none (the requester's own
    directory), and at whatever rung, the plan is the one New Task makes.
    """
    linked = Path(launcher.OWN_CHECKOUT)
    asked = {"main": named(own, policy), "linked": named(linked, policy)}
    cwd = linked if named_as == "requester" else steward
    args = asked.get(named_as, {**ARGS, "policy": policy.value})
    checkout = {"main": own, "linked": linked, "requester": linked}[named_as]

    plan = park(cwd, args)

    assert isinstance(plan, NewWorktree), plan
    assert plan == launcher.plan_worktree(launcher.read_checkout(str(checkout)), "req-branch", {})
    assert plan.main_root == str(own)


def test_autonomous_from_another_repository_is_planned(
    own: Path, steward: Path, tmp_path: Path
) -> None:
    other = repository(tmp_path / "example-project")
    assert isinstance(park(steward, named(other, Policy.AUTONOMOUS)), NewWorktree)


def _release(
    state: Any, monkeypatch: pytest.MonkeyPatch, released: dict[str, Any], requester: Requester
) -> tuple[launchrequest.Outcome, list[LaunchSpec]]:
    """The shell's half of a release, with ``_go`` taking the spec it is handed."""
    launched: list[LaunchSpec] = []

    async def go(state: Any, spec: LaunchSpec, shape: Any, origin: str) -> Any:
        launched.append(spec)
        return app.LaunchStarted("sess-new")

    monkeypatch.setattr(app, "_go", go)
    state.pool = object()
    asked = launchrequest.stated(released)
    assert isinstance(asked, launchrequest.Asked), asked
    planned = app._plan_requested(
        state, RID, launchrequest.checkout_of(requester, asked), asked.branch
    )
    assert not isinstance(planned, str), planned
    request = Request(
        id=RID,
        requester=requester,
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=True),
        asked_args=dict(released),
        at=2.0,
        planned=planned,
    )
    return asyncio.run(app._launch_from_request(state, request)), launched


def test_an_edit_to_autonomous_on_pptmstrs_own_launches_the_parked_worktree_at_release(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parked at permissive as a worktree, approved with the rung edited up."""
    state = _state()
    parked = park(steward, named(own, Policy.PERMISSIVE), state)
    assert isinstance(parked, NewWorktree)
    requester = Requester(ROOT, Policy.STRICT, False, str(steward))
    outcome, (spec,) = _release(state, monkeypatch, named(own, Policy.AUTONOMOUS), requester)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert spec.policy is Policy.AUTONOMOUS
    assert spec.worktree == parked


def test_the_release_launches_the_same_request_at_permissive(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(steward, named(own, Policy.PERMISSIVE), state), NewWorktree)
    requester = Requester(ROOT, Policy.STRICT, False, str(steward))
    outcome, (spec,) = _release(state, monkeypatch, named(own, Policy.PERMISSIVE), requester)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert spec.policy is Policy.PERMISSIVE


# -- a repository near the requester's directory ----------------------------------------


def test_the_requesters_own_checkout_is_still_a_requests_checkout(
    tmp_path: Path, steward: Path
) -> None:
    mine = repository(tmp_path / "mine")
    # Omitted, and named as itself: both are the requester's own directory.
    assert isinstance(park(mine, ARGS), NewWorktree)
    assert isinstance(park(mine, named(mine)), NewWorktree)
    # And a checkout beside the requester's directory, not below it.
    other = repository(tmp_path / "example-project")
    assert isinstance(park(steward, named(other)), NewWorktree)


def test_a_requester_in_a_subdirectory_may_name_its_checkouts_root(tmp_path: Path) -> None:
    """The root is above the requester's directory, which is not below it."""
    mine = repository(tmp_path / "mine")
    (mine / "sub").mkdir()
    plan = park(mine / "sub", named(mine))
    assert isinstance(plan, NewWorktree), plan


def test_a_repository_below_the_requesters_directory_is_planned_as_new_task_plans_it(
    steward: Path,
) -> None:
    nested = repository(steward / "decoy")

    plan = park(steward, named(nested))

    assert isinstance(plan, NewWorktree), plan
    assert plan == launcher.plan_worktree(launcher.read_checkout(str(nested)), "req-branch", {})
