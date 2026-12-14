"""
An approved ``request_session`` launches as New Task would for the same inputs,
nothing is read in the directory it names before the operator presses to read
it, and what differs under ``.claude/`` is a warning on the row that never holds
the approve.
"""

from __future__ import annotations

import asyncio
import builtins
import dataclasses
import os
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import (
    LaunchSpec,
    PendingApproval,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
)
from pptmstr.ui import launcher, review
from tests.test_launch_requests_projsettings import commit_unseen, git

TASK = "Build the widget.\nAll it needs is here."
ARGS: dict[str, Any] = {"branch": "feat-widget", "task": TASK, "reason": "r"}
CAP = 2


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for name in list(os.environ):
        if name.startswith("GIT_") and name not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path.resolve() / "home"))
    monkeypatch.setattr(launcher, "UNFINISHED", launcher.UnfinishedWorktrees())


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    checkout = (tmp_path / "acme-widgets").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    (checkout / "README").write_text("r\n")
    git(checkout, "add", "README")
    git(checkout, "commit", "-q", "-m", "init")
    git(checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
    return checkout


def _state() -> Any:
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings(subagent_cap=CAP))
    state.pool = object()  # type: ignore[assignment]  # the launch is intercepted at ``_go``
    return state


def _live(cwd: str, policy: Policy = Policy.STRICT) -> Any:
    return lambda node: Requester(node, policy, False, cwd, CAP)


def _measure(state: Any, cwd: str, args: dict[str, Any], *, confirmed: bool) -> Any:
    return asyncio.run(
        app._measure_request(state, "rq", cwd, args, ("lead", None), confirmed, live=_live(cwd))
    )


# --- nothing is read before the operator's press ----------------------------------


@pytest.mark.parametrize("named", [None, "repo", "directory"])
def test_the_park_runs_no_git_and_reads_nothing_in_the_directory(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, named: str | None
) -> None:
    lead = (tmp_path / "lead").resolve()
    lead.mkdir()
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text("{}")
    args = dict(ARGS)
    cwd = str(repo)
    if named == "repo":
        args["repo"], cwd = str(repo), str(lead)
    elif named == "directory":
        args = {"directory": str(repo), "task": TASK, "reason": "r"}
        cwd = str(lead)
    ran: list[Any] = []
    opened: list[str] = []
    listed: list[str] = []
    real_open, real_scandir = builtins.open, os.scandir

    def spy_open(file: Any, *a: Any, **k: Any) -> Any:
        opened.append(os.fspath(file) if isinstance(file, str | os.PathLike) else str(file))
        return real_open(file, *a, **k)

    def spy_scandir(path: Any = ".") -> Any:
        listed.append(os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(worktree, "_run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(os, "scandir", spy_scandir)
    state = _state()
    held = _measure(state, cwd, args, confirmed=False)
    assert isinstance(held, RequestHeld), held
    assert held.remedy is not None and held.remedy[0] == f"read {repo}"
    assert ran == []
    assert not [p for p in opened + listed if p.startswith(str(repo))]
    assert not state.request_reads


def test_a_named_directory_that_does_not_exist_is_held_by_a_stat(tmp_path: Path) -> None:
    gone = str(tmp_path / "nowhere")
    held = _measure(
        _state(), str(tmp_path), {"directory": gone, "task": TASK, "reason": "r"}, confirmed=False
    )
    assert held == RequestHeld(f"{gone} is not an existing directory")


# --- in place is exclusive of branch, base and repo ---------------------------------


@pytest.mark.parametrize(
    "extra", [{"branch": "feat-widget"}, {"base": "main"}, {"repo": "/src/acme-widgets"}]
)
def test_directory_with_branch_base_or_repo_is_refused_with_a_reason(extra: dict[str, str]) -> None:
    said = launchrequest.stated({"directory": "/src/acme", "task": TASK, "reason": "r", **extra})
    assert isinstance(said, str)
    assert "cannot be given with branch, base or repo" in said


def test_directory_alone_needs_no_branch() -> None:
    said = launchrequest.stated({"directory": "/src/acme", "task": TASK, "reason": "r"})
    assert isinstance(said, launchrequest.Asked)
    assert said.directory == "/src/acme" and said.branch == ""


# --- an approved request is New Task's launch -------------------------------------


def _approved(state: Any, cwd: str, args: dict[str, Any], planned: Any) -> LaunchSpec:
    """Release ``args`` as the handler would and return the spec ``_go`` is handed."""
    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked), asked
    request = launchrequest.Request(
        id="rq",
        requester=Requester(("lead", None), Policy.STRICT, False, cwd, CAP),
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args=dict(args),
        at=0.0,
        planned=planned,
    )
    handed: list[LaunchSpec] = []

    async def go(state: Any, spec: LaunchSpec, shape: Any, origin: str, press: Any = None) -> Any:
        handed.append(spec)
        return app.LaunchStarted("new-session")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app, "_go", go)
        outcome = asyncio.run(app._launch_from_request(state, request))
    assert isinstance(outcome, launchrequest.Launched), outcome
    (spec,) = handed
    return spec


def _new_task(cwd: Path, branch: str, policy: Policy) -> LaunchSpec:
    form = launcher.LauncherState(
        task=TASK, cwd=str(cwd), branch=branch, policy=policy, subagent_cap=CAP
    )
    worker = form.checkout.want(launcher.field_directory(form.cwd), reader=launcher.read_checkout)
    if worker is not None:
        worker.join(timeout=10.0)
    form.checkout.poll()
    return form.spec()


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.AUTONOMOUS])
def test_an_approved_worktree_request_launches_as_new_task(repo: Path, policy: Policy) -> None:
    state = _state()
    args = {**ARGS, "policy": policy.value}
    read = _measure(state, str(repo), args, confirmed=True)
    assert isinstance(read, RequestedWorktree), read
    planned = app._plan_requested(state, "rq", str(repo), ARGS["branch"])
    assert isinstance(planned, launchrequest.Planned), planned
    requested = _approved(state, str(repo), args, planned)
    # The one difference kept: a requested session may not request another.
    assert requested.from_request
    assert dataclasses.replace(requested, from_request=False) == _new_task(
        repo, ARGS["branch"], policy
    )


def test_an_approved_request_in_place_launches_as_new_task_with_no_branch(repo: Path) -> None:
    state = _state()
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    read = _measure(state, "/elsewhere", args, confirmed=True)
    assert isinstance(read, RequestedInPlace), read
    requested = _approved(state, "/elsewhere", args, None)
    assert requested.worktree is None
    assert dataclasses.replace(requested, from_request=False) == _new_task(repo, "", Policy.STRICT)


def test_an_in_place_request_not_read_on_the_row_is_refused(repo: Path) -> None:
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked)
    request = launchrequest.Request(
        id="rq",
        requester=Requester(("lead", None), Policy.STRICT, False, "/elsewhere", CAP),
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args=args,
        at=0.0,
    )
    outcome = asyncio.run(app._launch_from_request(_state(), request))
    assert isinstance(outcome, launchrequest.Refused)
    assert "was not read on the operator's row" in outcome.reason


# --- the warning -------------------------------------------------------------------


def test_the_warning_lists_changed_claude_paths_in_any_casing(repo: Path) -> None:
    commit_unseen(
        repo,
        {
            ".Claude/settings.json": ("100644", '{"hooks": {}}'),
            ".claude/agents/helper.md": ("100644", "an agent\n"),
            "src/app.py": ("100644", "print()\n"),
        },
    )
    head = git(repo, "rev-parse", "HEAD").strip()
    assert worktree.claude_changes(str(repo), head) == (
        ".Claude/settings.json",
        ".claude/agents/helper.md",
    )
    read = _measure(_state(), str(repo), ARGS, confirmed=True)
    assert isinstance(read, RequestedWorktree), read
    assert ".Claude/settings.json" in read.warning and ".claude/agents/helper.md" in read.warning
    assert "src/app.py" not in read.warning
    assert "local refs" in read.warning and "contained session can rewrite" in read.warning


def test_a_path_changed_on_the_default_branch_under_another_casing_is_still_named(
    repo: Path,
) -> None:
    commit_unseen(repo, {".claude/settings.json": ("100644", "{}")})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    commit_unseen(repo, {".CLAUDE/settings.json": ("100644", '{"hooks": {}}')})
    head = git(repo, "rev-parse", "HEAD").strip()
    assert ".CLAUDE/settings.json" in worktree.claude_changes(str(repo), head)


def test_in_place_lists_what_is_under_claude_on_disk_in_any_casing(repo: Path) -> None:
    (repo / ".Claude" / "hooks").mkdir(parents=True)
    (repo / ".Claude" / "hooks" / "start.sh").write_text("#!/bin/sh\n")
    listed = worktree.claude_on_disk(str(repo))
    assert listed == (".Claude", ".Claude/hooks", ".Claude/hooks/start.sh")
    read = _measure(
        _state(),
        "/elsewhere",
        {"directory": str(repo), "task": TASK, "reason": "r"},
        confirmed=True,
    )
    assert isinstance(read, RequestedInPlace), read
    assert ".Claude/hooks/start.sh" in read.warning


def _pending(resolved: Any) -> PendingApproval:
    return PendingApproval(
        id="rq",
        node=("lead", None),
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-1",
        raw_args=dict(ARGS),
        summary="",
        requested_at=1.0,
        resolved=resolved,
    )


def test_a_warning_that_fails_is_said_and_does_not_hold_the_approve(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(run_in: str, base: str) -> Any:
        raise OSError("disk went away")

    monkeypatch.setattr(worktree, "claude_changes", broken)
    state = _state()
    read = _measure(state, str(repo), ARGS, confirmed=True)
    assert isinstance(read, RequestedWorktree), read
    assert "could not be read" in read.warning and "disk went away" in read.warning
    assert "rq" in state.request_reads
    assert not review.approve_held(review.ReviewState(), _pending(read))
    assert review.approve_held(review.ReviewState(), _pending(RequestHeld("held")))
