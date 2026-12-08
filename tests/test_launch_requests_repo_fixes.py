"""
Two checkouts a request may not make its worktree from (cf-repo-fixes, after
rev-cf):

- **pptmstr's own repository at a rung that writes unattended.** The worktree is
  placed under ``~/.pptmstr/worktrees``, so the own-checkout refusals that ask
  about the worktree's path pass it; but a contained ``Bash`` in a linked
  worktree writes its main repository's git directory (D2 of
  planning/2026-10-07-a-session-can-run-in-its-own-worktree.md). Asked at park
  and again at release, of ``repo`` and of the requester's own directory alike.
- **A named repository below the requester's own directory**, whose config the
  requester can rewrite between ``worktree.untrusted``'s listings and the git
  call they were made for. The requester's own directory stays allowed.

Real git in scratch repositories under ``tmp_path``; ``launcher.OWN_CHECKOUT`` is
pointed at one of them to stand in for pptmstr's own.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, launchrequest, region, worktree
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Request, Requester
from pptmstr.model import HoldKind, LaunchSpec, NewWorktree, NodeId, RequestHeld
from pptmstr.ui import launcher

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

_HERE = Path(__file__).resolve().parent.parent
ROOT: NodeId = ("sess-asker", None)
RID = "ask"
ARGS: dict[str, Any] = {"branch": "req-branch", "task": "Build X.\nAll it needs.", "reason": "r"}
OWN_WORDS = "which is pptmstr's own repository, or which cannot be resolved at all"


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
    monkeypatch.setattr(region, "_OWN_REPOSITORY", {})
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
    state = state if state is not None else _state()
    return asyncio.run(app._measure_request(state, RID, str(cwd), args))


def _state() -> Any:
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    return app.AppState(store=Store(), bridge=Bridge(), settings=Settings())


def held(answer: object) -> str:
    assert isinstance(answer, RequestHeld), answer
    return answer.reason


# -- pptmstr's own repository -----------------------------------------------------------


def test_autonomous_from_pptmstrs_own_main_checkout_is_held(own: Path, steward: Path) -> None:
    said = held(park(steward, named(own, Policy.AUTONOMOUS)))
    assert said.startswith(
        f"the request would be refused: the worktree would be made from {own}, {OWN_WORDS}"
    )
    assert "autonomous policy writes that repository's git directory" in said


def test_autonomous_from_a_linked_worktree_of_pptmstrs_own_is_held(
    own: Path, steward: Path
) -> None:
    """The repository is the main one whichever of its checkouts is named."""
    said = held(park(steward, named(Path(launcher.OWN_CHECKOUT), Policy.AUTONOMOUS)))
    assert f"made from {own}, {OWN_WORDS}" in said


def test_autonomous_from_a_requester_sitting_in_pptmstrs_own_is_held(own: Path) -> None:
    """``cwd`` alike: no ``repo``, and the requester's directory is a pptmstr checkout."""
    args = {**ARGS, "policy": Policy.AUTONOMOUS.value}
    said = held(park(Path(launcher.OWN_CHECKOUT), args))
    assert f"made from {own}, {OWN_WORDS}" in said


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_a_reviewed_rung_from_pptmstrs_own_is_planned(
    own: Path, steward: Path, policy: Policy
) -> None:
    plan = park(steward, named(own, policy))
    assert isinstance(plan, NewWorktree), plan
    assert plan.main_root == str(own)


def test_autonomous_from_another_repository_is_planned(
    own: Path, steward: Path, tmp_path: Path
) -> None:
    other = repository(tmp_path / "example-project")
    plan = park(steward, named(other, Policy.AUTONOMOUS))
    assert isinstance(plan, NewWorktree), plan


def test_pptmstr_installed_outside_any_repository_holds_only_its_own_tree(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = (tmp_path / "site-packages" / "pptmstr").resolve()
    installed.mkdir(parents=True)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(installed))
    other = repository(tmp_path / "example-project")
    assert isinstance(park(steward, named(other, Policy.AUTONOMOUS)), NewWorktree)
    assert region.own_repository(str(installed), known=True) == (str(installed),)


def test_pptmstrs_own_repository_unreadable_holds_autonomous_and_is_asked_again(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unreadable = (tmp_path / "pptmstr").resolve()
    unreadable.mkdir()
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(unreadable))
    asked: list[str] = []

    def detect(directory: str, **_: Any) -> worktree.Checkout:
        asked.append(directory)
        return worktree.Unclassified("git could not be run")

    other = repository(tmp_path / "example-project")
    monkeypatch.setattr(worktree, "detect", detect)
    assert app._own_repository_refusal(Policy.AUTONOMOUS, str(other)) is not None
    assert app._own_repository_refusal(Policy.AUTONOMOUS, str(other)) is not None
    # Not kept: a read that failed once is made again.
    assert asked == [str(unreadable), str(unreadable)]
    assert app._own_repository_refusal(Policy.PERMISSIVE, str(other)) is None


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


def test_an_edit_to_autonomous_on_pptmstrs_own_is_refused_at_release(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parked at permissive and approved with the rung edited up: nothing launches."""
    state = _state()
    assert isinstance(park(steward, named(own, Policy.PERMISSIVE), state), NewWorktree)
    requester = Requester(ROOT, Policy.STRICT, False, str(steward))
    outcome, launched = _release(state, monkeypatch, named(own, Policy.AUTONOMOUS), requester)
    assert isinstance(outcome, launchrequest.Refused), outcome
    assert f"made from {own}, {OWN_WORDS}" in outcome.reason
    assert launched == []


def test_the_release_launches_the_same_request_at_permissive(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(steward, named(own, Policy.PERMISSIVE), state), NewWorktree)
    requester = Requester(ROOT, Policy.STRICT, False, str(steward))
    outcome, (spec,) = _release(state, monkeypatch, named(own, Policy.PERMISSIVE), requester)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert spec.policy is Policy.PERMISSIVE


# -- a repository below the requester's directory --------------------------------------


def _no_git(directory: str) -> Any:
    raise AssertionError(f"git was run in {directory}")


def test_a_repo_built_inside_the_requesters_directory_is_held_before_any_git(
    steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = repository(steward / "decoy")
    monkeypatch.setattr(launcher, "read_checkout", _no_git)
    said = held(park(steward, named(nested)))
    assert said == (
        f"repo {nested} lies inside your session's directory ({steward}), whose files you "
        "can rewrite while the worktree is being made, so no worktree is made from it; "
        "omit repo to use your own directory's checkout, or name one outside it"
    )


def test_a_link_out_of_the_requesters_directory_to_one_inside_it_is_held(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = repository(steward / "decoy")
    link = tmp_path / "elsewhere"
    link.symlink_to(nested)
    monkeypatch.setattr(launcher, "read_checkout", _no_git)
    assert "lies inside your session's directory" in held(park(steward, named(link)))


def test_a_worktree_outside_whose_repository_is_inside_the_requesters_directory_is_held(
    steward: Path, tmp_path: Path
) -> None:
    """Its config is the nested repository's, which the requester can rewrite."""
    nested = repository(steward / "decoy")
    outside = (tmp_path / "outside").resolve()
    git(nested, "worktree", "add", "-q", "-b", "side", str(outside))
    said = held(park(steward, named(outside)))
    assert said.startswith(f"repo {outside} lies inside your session's directory ({steward})")


def test_a_repo_swapped_inside_after_the_first_look_is_held_by_gits_answer(
    steward: Path, tmp_path: Path
) -> None:
    """The check after the read is of git's root, not of the path as named."""
    nested = repository(steward / "decoy")
    read = launcher.read_checkout(str(nested))
    named_as = dataclasses.replace(read, directory=str(tmp_path / "x"))
    said = app._unusable_repo(named_as, str(steward))
    assert said is not None and "lies inside your session's directory" in said.reason
    assert said.kind is HoldKind.BELOW_REQUESTER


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
