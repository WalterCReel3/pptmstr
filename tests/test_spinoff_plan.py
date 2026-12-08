"""
A request names its base (``base``), and New Task and a request plan one way
(``launcher.plan_worktree``): spinning off a worktree stacked on a branch that is
checked out somewhere else is one approval, and the two routes cannot drift.

The case that failed on 2026-11-30: ``repo`` is the main checkout, which sits on
``main``, and the work builds on ``feat/foundation-and-demo``, checked out in a worktree
pptmstr made and so held as ``repo``. The base of a request is that checkout's
``HEAD``, so the branch can only be named.

Real git in scratch repositories under ``tmp_path``, through the request path's own
functions: ``app._measure_request`` at park, ``app._plan_requested`` at release and
``app._make_requested`` on approve; New Task's entry is ``launcher.read_checkout`` and
``LauncherState.worktree_plan``.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pptmstr import bus, launchrequest, worktree
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import (
    HoldKind,
    NewWorktree,
    NodeId,
    PendingApproval,
    RequestedWorktree,
    RequestHeld,
    RequestRung,
)
from pptmstr.ui import inbox, launcher

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

_HERE = Path(__file__).resolve().parent.parent
ROOT: NodeId = ("sess-steward", None)
BRANCH = "req-branch"
STACKED = "feat/foundation-and-demo"
ARGS: dict[str, Any] = {"branch": BRANCH, "task": "Build X.\nAll it needs.", "reason": "r"}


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
    return done.stdout.strip()


def commit(checkout: Path, name: str) -> str:
    (checkout / name).write_text(f"{name}\n")
    git(checkout, "add", name)
    git(checkout, "commit", "-q", "-m", name)
    return git(checkout, "rev-parse", "HEAD")


@pytest.fixture
def steward(tmp_path: Path) -> Path:
    """The requester's directory: a plain directory, in no repository."""
    directory = (tmp_path / "steward").resolve()
    directory.mkdir()
    return directory


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The repository the work belongs to: a main checkout on ``main``, one commit."""
    checkout = (tmp_path / "example-project").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    commit(checkout, "a.txt")
    return checkout


@pytest.fixture
def placed(tmp_path: Path) -> Path:
    return tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "example-project"


@pytest.fixture
def stacked(project: Path, placed: Path) -> str:
    """
    ``STACKED``: a branch one commit past ``main``, checked out in a worktree pptmstr
    placed, so the main checkout's own ``HEAD`` is not it. Its commit.
    """
    where = placed / "feat-foundation-and-demo"
    git(project, "worktree", "add", "-q", "-b", STACKED, str(where))
    return commit(where, "b.txt")


def _state() -> Any:
    from pptmstr.app import AppState
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    return AppState(store=Store(), bridge=Bridge(), settings=Settings())


def park(state: Any, cwd: Path | None, args: dict[str, Any], rid: str = "ask") -> Any:
    from pptmstr.app import _measure_request

    return asyncio.run(_measure_request(state, rid, None if cwd is None else str(cwd), args))


def release(state: Any, cwd: Path | None, args: dict[str, Any], rid: str = "ask") -> Any:
    """``app._plan_requested`` as ``bus.request_session`` calls it."""
    from pptmstr.app import _plan_requested

    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked), asked
    requester = Requester(ROOT, Policy.STRICT, False, None if cwd is None else str(cwd))
    return _plan_requested(
        state, rid, launchrequest.checkout_of(requester, asked), asked.branch, asked.base
    )


def approve(state: Any, rid: str = "ask") -> Any:
    from pptmstr.app import _make_requested

    return _make_requested(state.request_plans[rid])


def named(repo: Path | str, **over: Any) -> dict[str, Any]:
    return {**ARGS, "repo": str(repo), **over}


def held(answer: object) -> str:
    assert isinstance(answer, RequestHeld), answer
    return answer.reason


# -- the argument ----------------------------------------------------------------------


def test_base_is_an_argument_and_the_schema_offers_it() -> None:
    asked = launchrequest.stated({**ARGS, "base": f"  {STACKED} "})
    assert isinstance(asked, launchrequest.Asked) and asked.base == STACKED
    for omitted in (ARGS, {**ARGS, "base": None}, {**ARGS, "base": "  "}):
        said = launchrequest.stated(omitted)
        assert isinstance(said, launchrequest.Asked) and said.base is None
    properties = bus.REQUEST_SESSION.schema["properties"]
    assert set(properties) == set(launchrequest.ARGUMENTS)
    assert "base" not in bus.REQUEST_SESSION.schema["required"]


@pytest.mark.parametrize(
    "base", ["has space", "tab\there", "new\nline", "-x", "--path-format=x", "a" * 201, "a\x00b"]
)
def test_a_base_that_is_not_one_name_is_refused(base: str) -> None:
    said = launchrequest.stated({**ARGS, "base": base})
    assert isinstance(said, str) and said.startswith("base must be one branch name or commit")


def test_a_base_that_is_not_text_is_refused() -> None:
    assert launchrequest.stated({**ARGS, "base": ["main"]}) == "base must be text, or omitted."


# -- base resolves in the main repository, and is pinned ----------------------------------


def test_a_named_base_is_the_commit_it_names_in_the_main_repository(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    default = park(_state(), steward, named(project))
    assert isinstance(default, NewWorktree)
    assert default.base == git(project, "rev-parse", "main") != stacked
    assert default.base_ref is None

    state = _state()
    plan = park(state, steward, named(project, base=STACKED))

    assert isinstance(plan, NewWorktree), plan
    assert (plan.base, plan.base_ref) == (stacked, STACKED)
    assert (plan.run_in, plan.main_root) == (str(project), str(project))
    assert plan.path == str(placed / BRANCH)
    assert state.request_reads["ask"].base == stacked


def test_stacking_works_whatever_state_the_main_checkout_is_in(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    """
    The main checkout has a tracked change and then a commit the park did not see.
    Neither is asked of a request with a base, and the branch is made at the commit
    the row showed, whose file the new worktree has.
    """
    state = _state()
    assert isinstance(park(state, steward, named(project, base=STACKED)), NewWorktree)
    planned = release(state, steward, named(project, base=STACKED))
    assert isinstance(planned, launchrequest.Planned)
    commit(project, "later.txt")
    (project / "a.txt").write_text("changed\n")

    assert approve(state) is None

    made = placed / BRANCH
    assert git(made, "rev-parse", "HEAD") == stacked
    assert (made / "b.txt").read_text() == "b.txt\n"
    assert not (made / "later.txt").exists()
    assert git(project, "rev-parse", BRANCH) == stacked


def test_without_a_base_the_same_checkout_state_still_refuses(steward: Path, project: Path) -> None:
    """The control of the test above: a default base is the checkout's state, so it is asked."""
    dirty = _state()
    assert isinstance(park(dirty, steward, named(project, branch="dirty")), NewWorktree)
    release(dirty, steward, named(project, branch="dirty"))
    (project / "a.txt").write_text("changed\n")
    assert isinstance(approve(dirty), launcher.UncommittedFound)

    (project / "a.txt").write_text("a.txt\n")
    moved = _state()
    assert isinstance(park(moved, steward, named(project, branch="moved")), NewWorktree)
    release(moved, steward, named(project, branch="moved"))
    commit(project, "later.txt")
    refused = approve(moved)
    assert isinstance(refused, launcher.WorktreeRefused)
    assert "moved after the request parked" in refused.reason


def test_an_unknown_base_is_held_with_its_name_and_the_repository(
    steward: Path, project: Path
) -> None:
    state = _state()
    said = held(park(state, steward, named(project, base="feat/nope")))

    assert said == (
        f"no worktree can be made from your checkout: the base 'feat/nope' is not a commit "
        f"in {project}, the main repository: name a branch or a commit that exists there"
    )
    assert "ask" not in state.request_reads


@pytest.mark.parametrize("base", ["main:a.txt", "main^{tree}", "^main"])
def test_a_base_that_names_no_commit_is_held(steward: Path, project: Path, base: str) -> None:
    assert "is not a commit" in held(park(_state(), steward, named(project, base=base)))


def test_the_base_is_pinned_and_a_branch_that_moved_since_does_not_move_it(
    steward: Path, project: Path, stacked: str, placed: Path
) -> None:
    state = _state()
    plan = park(state, steward, named(project, base=STACKED))
    assert isinstance(plan, NewWorktree)
    git(project, "update-ref", f"refs/heads/{STACKED}", git(project, "rev-parse", "main"))

    assert isinstance(release(state, steward, named(project, base=STACKED)), launchrequest.Planned)
    assert state.request_plans["ask"].base == stacked == plan.base


def test_a_released_base_that_is_not_the_one_read_is_refused(
    steward: Path, project: Path, stacked: str
) -> None:
    state = _state()
    assert isinstance(park(state, steward, named(project, base=STACKED)), NewWorktree)

    for other in (None, "main"):
        args = named(project, **({} if other is None else {"base": other}))
        said = release(state, steward, args)
        assert isinstance(said, str) and "the base released" in said
    assert "ask" not in state.request_plans
    assert isinstance(release(state, steward, named(project, base=STACKED)), launchrequest.Planned)


def test_a_requester_in_a_linked_worktree_runs_git_in_the_main_repository_for_a_base(
    steward: Path,
    project: Path,
    tmp_path: Path,
    stacked: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The requester's directory is a linked worktree, a tree its session writes. With
    its HEAD as the base git runs there, as it always did; with a named base nothing
    after the park's first look runs there, so a relative ``core.hooksPath`` or an
    index the session wrote is never the operator's git's to meet.
    """
    mine = tmp_path.resolve() / "mine"
    git(project, "worktree", "add", "-q", "-b", "mine", str(mine))
    own = park(_state(), mine, ARGS)
    assert isinstance(own, NewWorktree) and own.run_in == str(mine) and own.base_ref is None

    state = _state()
    plan = park(state, mine, {**ARGS, "base": STACKED})

    assert isinstance(plan, NewWorktree), plan
    assert (plan.run_in, plan.main_root, plan.base) == (str(project), str(project), stacked)
    assert isinstance(release(state, mine, {**ARGS, "base": STACKED}), launchrequest.Planned)
    ran_in: list[str] = []
    real = worktree._git

    def watching(directory: str, *args: str, **kw: Any) -> Any:
        ran_in.append(directory)
        return real(directory, *args, **kw)

    monkeypatch.setattr(worktree, "_git", watching)

    assert approve(state) is None
    # The new worktree's checkout is a child of its own, run in the worktree it fills,
    # which pptmstr placed; nothing runs in ``mine``.
    assert ran_in and set(ran_in) == {str(project), plan.path}


# -- one planning function ------------------------------------------------------------------


@pytest.mark.parametrize("base", [None, STACKED, "main"])
def test_new_task_and_a_request_give_the_same_plan_for_the_same_inputs(
    steward: Path, project: Path, stacked: str, base: str | None
) -> None:
    """
    New Task reads the checkout and plans from the read, on the draw; a request does
    the same on its park, then again at release for the branch as released. All three
    are one value.
    """
    new_task = launcher.plan_worktree(launcher.read_checkout(str(project), base), BRANCH)
    assert isinstance(new_task, NewWorktree)

    state = _state()
    args = named(project, **({} if base is None else {"base": base}))
    parked = park(state, steward, args)
    released = release(state, steward, args)

    assert parked == new_task
    assert state.request_plans["ask"] == new_task
    assert released == launchrequest.Planned.of(new_task)


def test_a_hold_is_the_same_hold_on_both_routes(steward: Path, project: Path) -> None:
    held_for_new_task = launcher.plan_worktree(
        launcher.read_checkout(str(project), "feat/nope"), BRANCH
    )
    assert isinstance(held_for_new_task, launcher.WorktreeHeld)
    said = held(park(_state(), steward, named(project, base="feat/nope")))
    assert said == "no worktree can be made from your checkout: " + held_for_new_task.reason


def test_both_routes_call_the_one_planning_function(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Where the shared function's value is in being called, this is the test that the
    request's park, its release and New Task's draw each call it: stubbed, every
    one of them says what the stub says, and a route that planned a worktree of its
    own would not.
    """
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)
    calls: list[str] = []

    def stub(read: Any, branch: str, unfinished: Any = None) -> launcher.WorktreeHeld:
        calls.append(branch)
        return launcher.WorktreeHeld("stubbed", HoldKind.UNREAD)

    monkeypatch.setattr(launcher, "plan_worktree", stub)

    assert "stubbed" in held(park(_state(), steward, named(project)))
    assert (
        release(state, steward, named(project))
        == "no worktree can be made from your checkout: stubbed"
    )
    draft = launcher.LauncherState(task="x", cwd=str(project), branch="b")
    draft.checkout.read = launcher.read_checkout(str(project))
    assert draft.worktree_plan() == launcher.WorktreeHeld("stubbed", HoldKind.UNREAD)
    assert calls == [BRANCH, BRANCH, "b"]


# -- the row ------------------------------------------------------------------------------


def _row(plan: NewWorktree, **over: Any) -> list[tuple[str, str]]:
    return inbox.request_said(
        PendingApproval(
            id="ask",
            node=ROOT,
            tool_name=launchrequest.QUALIFIED,
            tool_use_id="tu-1",
            raw_args=ARGS,
            summary="s",
            requested_at=1.0,
            resolved=plan,
        ),
        **over,
    )


def _requested(plan: NewWorktree, policy: Policy, contained: bool) -> RequestedWorktree:
    from dataclasses import fields

    return RequestedWorktree(
        **{f.name: getattr(plan, f.name) for f in fields(plan)},
        rung=RequestRung(
            asked=policy, contained=contained, requester=Policy.STRICT, requester_contained=False
        ),
    )


def test_the_row_says_repository_base_path_and_policy_on_one_line(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    plan = park(_state(), steward, named(project, base=STACKED))
    assert isinstance(plan, NewWorktree)
    said = _row(_requested(plan, Policy.AUTONOMOUS, True))

    (line,) = [text for _, text in said if "; will make " in text]
    assert said[0][1] == line
    assert not any(text.startswith("worktree: ") for _, text in said)
    assert line == (
        f"policy autonomous, sandboxed (autonomous needs it); will make {placed / BRANCH}, a "
        f"worktree of {project}, on new branch {BRANCH} from {stacked[:12]} ({STACKED})"
    )
    texts = [text for _, text in said]
    assert not any("uncommitted changes in the checkout" in text for text in texts)
    assert not any("a commit made since refuses" in text for text in texts)


def test_the_row_of_a_default_base_says_it_is_the_checkouts_head(
    steward: Path, project: Path
) -> None:
    plan = park(_state(), steward, named(project))
    assert isinstance(plan, NewWorktree)
    said = _row(_requested(plan, Policy.STRICT, False))

    (line,) = [text for _, text in said if "; will make " in text]
    assert line.startswith("policy strict, not sandboxed; will make ")
    assert line.endswith(f"from {plan.base[:12]} (HEAD of the checkout)")
    texts = [text for _, text in said]
    assert any("a commit made since refuses the launch" in text for text in texts)
    assert any("asked again after approve" in text for text in texts)


def test_the_line_says_so_when_the_rung_was_not_measured(steward: Path, project: Path) -> None:
    plan = park(_state(), steward, named(project))
    assert isinstance(plan, NewWorktree)

    (line,) = [text for _, text in _row(plan) if "; will make " in text]

    assert line.startswith("policy not measured when it parked; ")
