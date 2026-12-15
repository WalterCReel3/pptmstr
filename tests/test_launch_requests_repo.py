"""
A request may name the checkout its worktree is made from (``repo``, K3 of
planning/2026-11-24-a-lead-proposes-a-session.md), so a requester whose own
directory is no repository -- a steward run from a parent directory -- can still
have a session started on one. pptmstr still places the worktree. The named
checkout is read when the operator presses approve, every git call of that read
runs inside ``worktree.untrusted``, and the worktree is then made as New Task
makes it, with the holds New Task has.

Real git in scratch repositories under ``tmp_path``, through the request path's
own functions: ``app._measure_request`` for the press's read, ``app._plan_requested``
at release and ``app._make_requested`` on approve.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import NewWorktree, NodeId, PendingApproval, RequestHeld, RequestUnread
from pptmstr.ui import inbox, launcher

_HERE = Path(__file__).resolve().parent.parent
ROOT: NodeId = ("sess-steward", None)
BRANCH = "req-branch"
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


def git(cwd: Path, *args: str, stdin: str | None = None) -> str:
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
        input=stdin,
        check=True,
    )
    return done.stdout


@pytest.fixture
def steward(tmp_path: Path) -> Path:
    """The requester's directory: a plain directory, in no repository."""
    directory = (tmp_path / "steward").resolve()
    directory.mkdir()
    return directory


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The repository the work belongs to: a main checkout with one commit."""
    checkout = (tmp_path / "example-project").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    (checkout / "a.txt").write_text("a\n")
    git(checkout, "add", "a.txt")
    git(checkout, "commit", "-q", "-m", "init")
    return checkout


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    directory = tmp_path / "marks"
    directory.mkdir()
    return directory


def program(path: Path, marks: Path, label: str) -> Path:
    """An executable that leaves ``marks/<label>`` and passes its input through."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho "$(pwd)" >> "{marks / label}"\ncat\n')
    path.chmod(0o755)
    return path


def ran(marks: Path) -> list[str]:
    return sorted(p.name for p in marks.iterdir())


def _state() -> Any:
    from pptmstr.app import AppState
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    return AppState(store=Store(), bridge=Bridge(), settings=Settings())


def park(
    state: Any, cwd: Path | None, args: dict[str, Any], rid: str = "ask", confirmed: bool = True
) -> Any:
    """
    ``app._measure_request`` for a call from a requester in ``cwd``: with
    ``confirmed``, the read the Approve press makes; without, the park.
    """
    from pptmstr.app import _measure_request

    cwd_ = None if cwd is None else str(cwd)
    return asyncio.run(_measure_request(state, rid, cwd_, args, confirmed=confirmed))


def release(state: Any, cwd: Path | None, args: dict[str, Any], rid: str = "ask") -> Any:
    """``app._plan_requested`` as ``bus.request_session`` calls it, for ``args`` as released."""
    from pptmstr.app import _plan_requested

    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked), asked
    requester = Requester(ROOT, Policy.STRICT, False, None if cwd is None else str(cwd))
    return _plan_requested(
        state,
        rid,
        launchrequest.checkout_of(requester, asked),
        asked.branch,
        home=requester.cwd,
    )


def approve(state: Any, rid: str = "ask") -> Any:
    """What ``_launch_from_request`` hands ``_start_launch`` for a request: the kept plan, made."""
    from pptmstr.app import _make_requested

    return _make_requested(state.request_plans[rid])


def named(repo: Path | str, **over: Any) -> dict[str, Any]:
    return {**ARGS, "repo": str(repo), **over}


def held(answer: object) -> str:
    assert isinstance(answer, RequestHeld), answer
    return answer.reason


# -- what the request says (pure) -------------------------------------------------------


def test_repo_is_an_argument_read_as_given() -> None:
    asked = launchrequest.stated(named("/src/example-project"))
    assert isinstance(asked, launchrequest.Asked)
    assert asked.repo == "/src/example-project"
    omitted = launchrequest.stated(ARGS)
    assert isinstance(omitted, launchrequest.Asked) and omitted.repo is None


@pytest.mark.parametrize("repo", ["example-project", "./x", "~/x", "/a\nb", "/a\x00b", "/x\x7f"])
def test_a_repo_that_is_not_one_absolute_path_is_refused(repo: str) -> None:
    said = launchrequest.stated(named(repo))
    assert isinstance(said, str) and "repo must be an absolute path" in said


def test_a_repo_that_is_not_text_is_refused() -> None:
    said = launchrequest.stated({**ARGS, "repo": ["/x"]})
    assert said == "repo must be text, or omitted."


@pytest.mark.parametrize("key", ["cwd", "path"])
def test_naming_where_the_session_runs_is_still_refused_and_points_at_directory_and_repo(
    key: str,
) -> None:
    said = launchrequest.stated({**ARGS, key: "/x"})
    assert isinstance(said, str)
    assert f"{key}: name an existing directory to start in with directory" in said
    assert "with repo" in said


def test_the_checkout_is_the_named_repo_else_the_requesters_directory() -> None:
    mine = Requester(ROOT, Policy.STRICT, False, "/home/me/steward")
    asked = launchrequest.stated(ARGS)
    other = launchrequest.stated(named("/src/p"))
    assert isinstance(asked, launchrequest.Asked) and isinstance(other, launchrequest.Asked)
    assert launchrequest.checkout_of(mine, asked) == "/home/me/steward"
    assert launchrequest.checkout_of(mine, other) == "/src/p"


def test_no_directory_and_no_repo_is_refused_naming_repo_and_a_repo_lifts_it() -> None:
    nowhere = Requester(ROOT, Policy.STRICT, False, None)
    asked = launchrequest.stated(ARGS)
    other = launchrequest.stated(named("/src/p"))
    assert isinstance(asked, launchrequest.Asked) and isinstance(other, launchrequest.Asked)
    said = launchrequest.ceiling_refusal(nowhere, asked)
    assert said is not None and "repo argument" in said
    assert launchrequest.ceiling_refusal(nowhere, other) is None


# -- the park, against real repositories --------------------------------------------------


def test_a_requester_outside_any_repository_with_no_repo_is_held_naming_repo(
    steward: Path,
) -> None:
    state = _state()
    said = held(park(state, steward, ARGS))
    assert str(steward) in said and "not in a git repository" in said
    assert "repo argument" in said
    assert "clear the branch" not in said
    assert not state.request_reads


def test_a_named_repo_from_a_directory_in_no_repository_is_placed_and_made(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    """The dogfood route: a steward outside every repository names the project."""
    state = _state()
    head = git(project, "rev-parse", "HEAD").strip()

    plan = park(state, steward, named(project))

    assert isinstance(plan, NewWorktree), plan
    placed = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "example-project"
    assert (plan.run_in, plan.main_root, plan.base) == (str(project), str(project), head)
    assert plan.path == str(placed / BRANCH)
    assert state.request_reads["ask"].directory == str(project)

    planned = release(state, steward, named(project))
    assert planned == launchrequest.Planned.of(plan)
    assert approve(state) is None
    assert (placed / BRANCH / "a.txt").read_text() == "a\n"
    assert BRANCH in git(project, "branch", "--list", BRANCH)


def test_the_row_shows_the_named_checkout_as_the_operators_to_judge(
    steward: Path, project: Path
) -> None:
    """
    First, and as a warning: the checkout is the requester's choice whether it named
    it or left it to its own directory, and the pane reads no argument to tell which.
    """
    plan = park(_state(), steward, named(project))
    assert isinstance(plan, NewWorktree)
    said = inbox.request_said(
        PendingApproval(
            id="ask",
            node=ROOT,
            tool_name=launchrequest.QUALIFIED,
            tool_use_id="tu-1",
            raw_args=named(project),
            summary="s",
            requested_at=1.0,
            resolved=plan,
        )
    )
    assert said[0] == (
        inbox.WARN,
        f"made from the checkout the requester chose, yours to judge: {project}",
    )
    assert (inbox.PANE, f"worktree: {plan.path}") in said


def test_a_relative_repo_is_held_before_any_git(
    steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher, "read_checkout", _no_git)
    said = held(park(_state(), steward, named("example-project")))
    assert said.startswith("the request would be refused: repo must be an absolute path")


def _no_git(directory: str, base_ref: str = "HEAD") -> Any:
    raise AssertionError(f"git was run in {directory}")


def test_a_repo_that_is_a_subdirectory_of_a_checkout_is_planned_as_new_task_plans_it(
    steward: Path, project: Path
) -> None:
    (project / "sub").mkdir()
    sub = project / "sub"

    plan = park(_state(), steward, named(sub))

    assert isinstance(plan, NewWorktree), plan
    assert plan == launcher.plan_worktree(launcher.read_checkout(str(sub)), BRANCH, {})


def test_a_repo_in_no_repository_is_held(steward: Path, tmp_path: Path) -> None:
    plain = (tmp_path / "plain").resolve()
    plain.mkdir()
    said = held(park(_state(), steward, named(plain)))
    assert said == f"repo {plain} is not in a git repository: git finds none there"


def test_a_bare_repository_is_held(steward: Path, project: Path, tmp_path: Path) -> None:
    bare = (tmp_path / "bare.git").resolve()
    git(tmp_path, "clone", "-q", "--bare", str(project), str(bare))
    said = held(park(_state(), steward, named(bare)))
    assert said.startswith(f"no worktree can be made from repo {bare}: ")
    assert "not a working tree" in said


def test_a_hold_on_the_requesters_own_checkout_says_your_checkout(
    project: Path, tmp_path: Path
) -> None:
    bare = (tmp_path / "bare.git").resolve()
    git(tmp_path, "clone", "-q", "--bare", str(project), str(bare))
    state = _state()

    said = held(park(state, bare, ARGS))

    assert said.startswith("no worktree can be made from your checkout: ")
    assert "not a working tree" in said
    # A repo that is the requester's own directory is still its own checkout.
    assert held(park(state, bare, named(bare))) == said


def test_a_hold_at_release_names_the_repo_the_request_named(steward: Path, project: Path) -> None:
    taken = launcher.plan_worktree(launcher.read_checkout(str(project)), BRANCH, {})
    assert isinstance(taken, NewWorktree)
    assert launcher.make_worktree(taken) is None
    state = _state()
    assert isinstance(park(state, steward, named(project, branch="free")), NewWorktree)

    # The operator edited the branch to one the read shows is already a worktree.
    said = release(state, steward, named(project))

    assert isinstance(said, str)
    assert said.startswith(f"no worktree can be made from repo {project}: ")


def test_a_release_of_an_edited_repo_that_was_not_read_again_is_refused(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    """
    An edit of repo is followed by reading it again before the approve
    (tests/test_launch_requests_repo_edit.py); a release that reaches the handler
    without that reading is refused, and nothing is read after the approve.
    """
    other = (tmp_path / "other").resolve()
    git(tmp_path, "clone", "-q", str(project), str(other))
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)

    said = release(state, steward, named(other))

    assert isinstance(said, str)
    assert said.startswith(f"the reading of your checkout is of {project} and not of {other}")
    assert "no checkout is read after the approve" in said
    assert not state.request_plans


def test_a_release_dropping_repo_that_was_not_read_again_is_refused_too(
    steward: Path, project: Path
) -> None:
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)
    said = release(state, steward, ARGS)
    assert isinstance(said, str) and f"the reading of your checkout is of {project}" in said


# -- a named repository is read untrusted, then made from as New Task makes it ------------


def test_a_named_repos_hooks_do_not_run_at_the_read_and_run_at_the_approve_as_in_new_task(
    steward: Path, project: Path, marks: Path
) -> None:
    """
    The operator's ``core.hooksPath=.githooks`` in the named checkout, and hooks
    there, ignored so the checkout reads clean. The press's read runs none of them;
    the worktree the approve makes runs the ones New Task's runs.
    """
    git(project, "config", "core.hooksPath", ".githooks")
    for hook in ("post-checkout", "reference-transaction"):
        program(project / ".githooks" / hook, marks, hook)
    with (project / ".git" / "info" / "exclude").open("a") as f:
        f.write(".githooks/\n")
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)
    assert ran(marks) == []
    assert isinstance(release(state, steward, named(project)), launchrequest.Planned)

    assert approve(state) is None
    made_by_request = ran(marks)
    assert made_by_request == ["post-checkout", "reference-transaction"]

    for mark in marks.iterdir():
        mark.unlink()
    plan = launcher.plan_worktree(launcher.read_checkout(str(project)), "control", {})
    assert isinstance(plan, NewWorktree)
    assert launcher.make_worktree(plan) is None
    assert ran(marks) == made_by_request


def test_a_named_repos_own_include_is_said_and_the_next_press_reads_and_launches_as_new_task(
    steward: Path, project: Path, marks: Path
) -> None:
    """
    The guard cannot read a checkout whose own config includes other files, so the
    press says so on the row and approves nothing; the press after it reads the
    checkout as New Task does, and the worktree is made as New Task makes it.
    """
    smudge = program(marks.parent / "smudge", marks, "z-smudge")
    (project / ".git" / "evil.cfg").write_text(f'[filter "z"]\n\tsmudge = {smudge}\n')
    (project / ".gitattributes").write_text("* filter=z\n")
    git(project, "add", ".gitattributes")
    git(project, "commit", "-q", "-m", "attributes")
    key = f"includeIf.gitdir:**/worktrees/{BRANCH}.path"
    git(project, "config", key, "evil.cfg")
    state = _state()

    first = park(state, steward, named(project))

    assert isinstance(first, RequestUnread), first
    assert first.directory == str(project) and first.branch == BRANCH
    # git names a repository's own config relative to the directory it ran in.
    assert f"{key.lower()} = 'evil.cfg' in .git/config" in first.unguarded
    assert "could not read it guarded" in first.unguarded
    assert "approve again to read it without the guard" in first.unguarded
    assert ran(marks) == [] and not state.request_reads

    # Another directory is not the one the operator was told of: still guarded.
    state.review.unguarded["ask"] = str(project / "elsewhere")
    assert isinstance(park(state, steward, named(project)), RequestUnread)

    state.review.unguarded["ask"] = str(project)
    plan = park(state, steward, named(project))
    assert isinstance(plan, NewWorktree), plan
    assert isinstance(release(state, steward, named(project)), launchrequest.Planned)
    assert approve(state) is None
    assert ran(marks) == ["z-smudge"]
    assert (Path(plan.path) / "a.txt").exists()


def test_the_named_repos_git_runs_inside_untrusted(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every git child the park starts in the named checkout runs under the guard."""
    seen: list[tuple[str, bool]] = []
    real = worktree._run

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        seen.append(
            (argv[argv.index("-C") + 1] if "-C" in argv else "?", "GIT_CONFIG_COUNT" in env)
        )
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)
    assert isinstance(park(_state(), steward, named(project)), NewWorktree)
    assert seen and all(guarded for _, guarded in seen), seen
    assert {where for where, _ in seen} <= {str(project)}, seen


# -- base: the branch is made at the commit-ish the request names -------------------------


@pytest.fixture
def stacked(project: Path) -> str:
    """A branch ``side`` one commit ahead of ``main`` (still checked out); its commit."""
    git(project, "switch", "-q", "-c", "side")
    (project / "b.txt").write_text("b\n")
    git(project, "add", "b.txt")
    git(project, "commit", "-q", "-m", "side")
    side = git(project, "rev-parse", "HEAD").strip()
    git(project, "switch", "-q", "main")
    return side


def test_a_base_makes_the_branch_at_that_commit_and_not_at_head(
    steward: Path, project: Path, stacked: str
) -> None:
    state = _state()
    args = named(project, base="side")

    plan = park(state, steward, args)
    assert isinstance(plan, NewWorktree)
    assert (plan.base, plan.base_ref) == (stacked, "side")
    row = PendingApproval(
        "ask", ROOT, launchrequest.QUALIFIED, "tu-1", args, "s", 1.0, resolved=plan
    )
    assert any("(base side)" in text for _, text in inbox.request_said(row))
    assert isinstance(release(state, steward, args), launchrequest.Planned)

    # The checkout's HEAD moving is no reason to refuse: the ref asked for is what is held.
    git(project, "commit", "-q", "--allow-empty", "-m", "later")
    assert approve(state) is None
    assert git(project, "rev-parse", BRANCH).strip() == stacked
    assert git(project, "rev-parse", "main").strip() != stacked


def test_a_base_that_moves_between_park_and_press_refuses_naming_the_ref(
    steward: Path, project: Path, stacked: str
) -> None:
    state = _state()
    assert isinstance(park(state, steward, named(project, base="side")), NewWorktree)
    assert isinstance(release(state, steward, named(project, base="side")), launchrequest.Planned)
    git(project, "branch", "-f", "side", "main")

    refused = approve(state)

    assert isinstance(refused, launcher.WorktreeRefused)
    assert f"the side of {project} is no longer" in refused.reason
    assert BRANCH not in git(project, "branch", "--list", BRANCH)


def test_a_park_with_a_base_runs_only_read_only_git(
    steward: Path, project: Path, stacked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing before the approve may run a filter, a hook or write a ref (S4)."""
    subcommands: set[str] = set()
    real = worktree._run

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        rest = argv[argv.index("-C") + 2 :]
        words = [w for i, w in enumerate(rest) if not w.startswith("-") and rest[i - 1] != "-c"]
        subcommands.add(" ".join(words[:2]) if words[0] in ("worktree", "cat-file") else words[0])
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)
    assert isinstance(park(_state(), steward, named(project, base="side")), NewWorktree)
    # ``status`` is the press's question about uncommitted changes, run inside ``untrusted``,
    # which empties every filter the checkout names and turns off hooks and fsmonitor.
    assert subcommands <= {
        "config",
        "rev-parse",
        "worktree list",
        "ls-tree",
        "cat-file blob",
        "status",
    }


# -- the handler: the checkout it plans from is the one released --------------------------


def test_the_handler_plans_and_records_from_the_named_repo() -> None:
    from tests.test_launch_requests import _call, _record, _released, _Requesting

    asked_for: list[str | None] = []

    def planner(request_id: str, cwd: str | None, branch: str) -> launchrequest.Planned:
        asked_for.append(cwd)
        return launchrequest.Planned(
            "/src/p", "/src/p", branch, "/h/.pptmstr/worktrees/p/" + branch
        )

    session = _Requesting(cwd=None, planner=planner)
    said = _call(session, _released(repo="/src/p"))

    assert asked_for == ["/src/p"], said
    assert len(session.asked) == 1 and session.asked[0].asked.repo == "/src/p"
    request = _record("request.json")
    assert request is not None
    assert request["approval"]["released"]["repo"] == "/src/p"
    assert request["planned"]["run_in"] == "/src/p"


def test_the_handler_refuses_no_directory_and_no_repo_naming_repo() -> None:
    from tests.test_launch_requests import _call, _released, _Requesting

    session = _Requesting(cwd=None)
    said = _call(session, _released())
    assert said.startswith("No session was started") and "repo argument" in said
    assert not session.asked
