"""
A request may name the checkout its worktree is made from (``repo``, K3 of
planning/2026-11-24-a-lead-proposes-a-session.md), so a requester whose own
directory is no repository -- a steward run from a parent directory -- can still
have a session started on one. pptmstr still places the worktree; the named
checkout is read at park and shown on the row, and every git call against it runs
inside ``worktree.untrusted`` with every hold a requester's own checkout meets.

Real git in scratch repositories under ``tmp_path``, through the request path's
own functions: ``app._measure_request`` at park, ``app._plan_requested`` at
release and ``app._make_requested`` on approve.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import NewWorktree, NodeId, PendingApproval, RequestHeld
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
    """``app._measure_request`` for a call from a requester in ``cwd``, a named repo confirmed."""
    from pptmstr.app import _measure_request

    cwd_ = None if cwd is None else str(cwd)
    return asyncio.run(_measure_request(state, rid, cwd_, args, confirmed=confirmed))


def release(state: Any, cwd: Path | None, args: dict[str, Any], rid: str = "ask") -> Any:
    """``app._plan_requested`` as ``bus.request_session`` calls it, for ``args`` as released."""
    from pptmstr.app import _plan_requested

    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked), asked
    requester = Requester(ROOT, Policy.STRICT, False, None if cwd is None else str(cwd))
    return _plan_requested(state, rid, launchrequest.checkout_of(requester, asked), asked.branch)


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


@pytest.mark.parametrize("key", ["cwd", "path", "directory"])
def test_naming_where_the_session_runs_is_still_refused_and_points_at_repo(key: str) -> None:
    said = launchrequest.stated({**ARGS, key: "/x"})
    assert isinstance(said, str)
    assert f"{key}: the session runs in a new worktree pptmstr places" in said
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


def test_a_repo_that_is_a_subdirectory_of_a_checkout_is_held(steward: Path, project: Path) -> None:
    (project / "sub").mkdir()
    said = held(park(_state(), steward, named(project / "sub")))
    assert said == (
        f"repo {project / 'sub'} is not a git checkout's top level: it lies inside the "
        f"checkout at {project}; name that instead"
    )


def test_a_repo_in_no_repository_is_held(steward: Path, tmp_path: Path) -> None:
    plain = (tmp_path / "plain").resolve()
    plain.mkdir()
    said = held(park(_state(), steward, named(plain)))
    assert said == f"repo {plain} is not a git checkout's top level: git finds no repository there"


def test_a_bare_repository_is_held(steward: Path, project: Path, tmp_path: Path) -> None:
    bare = (tmp_path / "bare.git").resolve()
    git(tmp_path, "clone", "-q", "--bare", str(project), str(bare))
    said = held(park(_state(), steward, named(bare)))
    assert said.startswith(f"no worktree can be made from repo {bare}: ")
    assert "not a working tree" in said


def test_a_repo_inside_pptmstrs_worktrees_is_held_before_any_git(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inside = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "p" / "made"
    inside.mkdir(parents=True)
    monkeypatch.setattr(launcher, "read_checkout", _no_git)
    said = held(park(_state(), steward, named(inside)))
    assert said.startswith(f"repo {inside} is inside ")
    assert "where pptmstr keeps the worktrees it makes for sessions" in said


def test_a_link_into_pptmstrs_worktrees_is_held_as_where_it_leads(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inside = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "p" / "made"
    inside.mkdir(parents=True)
    link = tmp_path / "innocent"
    link.symlink_to(inside)
    monkeypatch.setattr(launcher, "read_checkout", _no_git)
    assert "where pptmstr keeps the worktrees" in held(park(_state(), steward, named(link)))


def test_a_checkout_git_answers_for_inside_pptmstrs_worktrees_is_held(
    tmp_path: Path,
) -> None:
    """
    The path is judged again as git resolved it, so a link swapped between the first
    look and the read still cannot make a request from one of pptmstr's worktrees.
    """
    from pptmstr.app import _unusable_repo

    inside = str(tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "p" / "made")
    read = launcher.CheckoutRead("/elsewhere", worktree.MainCheckout(inside))
    said = _unusable_repo(read)
    assert said is not None and "where pptmstr keeps the worktrees" in said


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


# -- every hold meets a named repository as it meets the requester's own ---------------


def test_a_named_repos_hooks_do_not_run_on_approve(
    steward: Path, project: Path, marks: Path
) -> None:
    """
    The operator's ``core.hooksPath=.githooks`` in the named checkout, and hooks
    there, ignored so the checkout reads clean: the vector sreq-hooks measured.
    """
    git(project, "config", "core.hooksPath", ".githooks")
    for hook in ("post-checkout", "reference-transaction"):
        program(project / ".githooks" / hook, marks, hook)
    with (project / ".git" / "info" / "exclude").open("a") as f:
        f.write(".githooks/\n")
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)
    assert isinstance(release(state, steward, named(project)), launchrequest.Planned)

    assert approve(state) is None
    assert ran(marks) == []

    # The same checkout, made from without ``untrusted``, runs them: the vector is live.
    plan = launcher.plan_worktree(launcher.read_checkout(str(project)), "control", {})
    assert isinstance(plan, NewWorktree)
    assert launcher.make_worktree(plan) is None
    assert ran(marks) == ["post-checkout", "reference-transaction"]


def test_a_named_repos_committed_smudge_filter_does_not_run_and_refuses(
    steward: Path, project: Path, marks: Path
) -> None:
    git(project, "config", "filter.x.smudge", "./tools/smudge")
    git(project, "config", "filter.x.clean", "cat")
    program(project / "tools" / "smudge", marks, "smudge")
    (project / ".gitattributes").write_text("zz.txt filter=x\n")
    (project / "zz.txt").write_text("z\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "filter")
    for tracked in ("a.txt", ".gitattributes", "zz.txt", "tools/smudge"):
        os.utime(project / tracked, (1, 1))
    git(project, "update-index", "--refresh")
    state = _state()
    plan = park(state, steward, named(project))
    assert isinstance(plan, NewWorktree), plan
    assert isinstance(release(state, steward, named(project)), launchrequest.Planned)

    made = approve(state)

    assert ran(marks) == []
    assert isinstance(made, launcher.WorktreeRefused), made
    assert not Path(plan.path).exists()


def test_a_named_repos_own_include_is_held_at_park(
    steward: Path, project: Path, marks: Path
) -> None:
    smudge = program(marks.parent / "smudge", marks, "z-smudge")
    (project / ".git" / "evil.cfg").write_text(f'[filter "z"]\n\tsmudge = {smudge}\n')
    key = f"includeIf.gitdir:**/worktrees/{BRANCH}.path"
    git(project, "config", key, "evil.cfg")
    state = _state()

    said = held(park(state, steward, named(project)))

    # git names a repository's own config relative to the directory it ran in.
    assert said.startswith(f"no worktree can be made from repo {project}: ")
    assert f"{key.lower()} = 'evil.cfg' in .git/config" in said
    assert "the operator can start this session from New Task" in said
    assert ran(marks) == [] and not state.request_reads


def test_a_named_repos_committed_project_settings_hold_at_park(
    steward: Path, project: Path
) -> None:
    hooked = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}]}}
    oid = git(project, "hash-object", "-w", "--stdin", stdin=json.dumps(hooked)).strip()
    git(project, "update-index", "--add", "--cacheinfo", f"100644,{oid},.claude/settings.json")
    git(project, "commit", "-q", "-m", "settings")
    state = _state()

    said = held(park(state, steward, named(project)))

    assert ".claude/settings.json" in said and "'hooks'" in said
    assert not state.request_reads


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
    assert f"the side of {project} moved after the request parked" in refused.reason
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
    assert subcommands <= {"config", "rev-parse", "worktree list", "ls-tree", "cat-file blob"}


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
