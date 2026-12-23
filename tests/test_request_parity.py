"""
An approved ``request_session`` launches as New Task would for the same inputs,
nothing is read in the directory it names before the operator presses approve,
that press reads it and launches in the same press when nothing under ``.claude/``
needs a warning, and what does is a warning on the row that never holds the
approve: the second press launches.
"""

from __future__ import annotations

import asyncio
import builtins
import dataclasses
import functools
import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from pptmstr import app, launchrequest, templates, worktree
from pptmstr.bridge import Bridge
from pptmstr.bridge import Decision as GateDecision
from pptmstr.commandtext import visible
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import (
    LaunchSpec,
    NewWorktree,
    PendingApproval,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
    RequestRung,
    RequestUnread,
)
from pptmstr.ui import inbox, launcher, review
from tests.test_launch_requests_projsettings import commit_unseen, git

TASK = "Build the widget.\nAll it needs is here."
ARGS: dict[str, Any] = {"branch": "feat-widget", "task": TASK, "reason": "r"}
CAP = 2
NODE = ("lead", None)


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for name in list(os.environ):
        if name.startswith("GIT_") and name not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path.resolve() / "home"))
    monkeypatch.setattr(launcher, "UNFINISHED", launcher.UnfinishedWorktrees())
    # pptmstr's own checkout is a scratch directory in no repository, so what the press
    # learns of "pptmstr's own" does not depend on where the suite is run from (a clone, or
    # a linked worktree of pptmstr, whose main checkout git is also asked about).
    own = tmp_path.resolve() / "pptmstr-code"
    own.mkdir()
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(own))
    monkeypatch.setattr(app, "_OWN_REPOSITORIES", {})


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
    unread = _measure(state, cwd, args, confirmed=False)
    assert isinstance(unread, RequestUnread), unread
    assert unread.directory == str(repo)
    assert unread.branch == ("" if named == "directory" else ARGS["branch"])
    # Every frame the row is drawn before the press asks these, and none reads.
    pending = _pending(unread, args)
    drawn = review.ReviewState()
    for _ in range(3):
        review.request_reading(drawn, pending)
        review.approve_held(drawn, pending)
        review.withheld(drawn, pending)
        assert not review.launch_when_read(cast(Bridge, _Deciding()), drawn, pending)
        assert inbox.request_said(pending)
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


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE, Policy.AUTONOMOUS])
def test_an_approved_request_in_place_launches_as_new_task_with_no_branch(
    repo: Path, policy: Policy
) -> None:
    state = _state()
    args = {"directory": str(repo), "task": TASK, "reason": "r", "policy": policy.value}
    read = _measure(state, "/elsewhere", args, confirmed=True)
    assert isinstance(read, RequestedInPlace), read
    requested = _approved(state, "/elsewhere", args, None)
    assert requested.worktree is None
    assert dataclasses.replace(requested, from_request=False) == _new_task(repo, "", policy)


def test_a_contained_request_in_place_inside_pptmstrs_checkout_is_refused_at_launch(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr import cli_version

    floor = cli_version.SANDBOX_FLOOR
    meets = cli_version.MeetsFloor(floor, tuple(int(p) for p in floor.split(".")), floor)
    monkeypatch.setattr(cli_version, "check_installed_cli", lambda *a, **k: meets)
    # ``repo`` stands for pptmstr's own checkout, which ``refusal_for`` otherwise reads
    # from where this file is installed.
    real = launcher.refusal_for
    monkeypatch.setattr(launcher, "refusal_for", lambda cwd, **kw: real(cwd, checkout=str(repo)))
    inside = repo / "inside"
    inside.mkdir()
    state = _state()
    args = {"directory": str(inside), "task": TASK, "reason": "r", "policy": "autonomous"}
    assert isinstance(_measure(state, "/elsewhere", args, confirmed=True), RequestedInPlace)
    spec = _approved(state, "/elsewhere", args, None)
    assert spec.containment is not None
    outcome = asyncio.run(app._go(_state(), spec, templates.SOLO, "requested session"))
    assert isinstance(outcome, app.LaunchRefused) and app._MOVED_INSIDE in outcome.reason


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
    # The checkout looks modified (the files are committed and not on its disk), so the
    # warning also names them as uncommitted; what it says of .claude/ is the part after.
    claude_part = read.warning.split("under .claude/ in the base")[1]
    assert "src/app.py" not in claude_part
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


def _pending(resolved: Any, args: dict[str, Any] | None = None) -> PendingApproval:
    return PendingApproval(
        id="rq",
        node=NODE,
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-1",
        raw_args=dict(ARGS if args is None else args),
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


# --- a link or a submodule at or under .claude is listed, never skipped -------------


@pytest.mark.parametrize(
    "base",
    [
        {".claude/settings.local.json": ("100644", "{}")},
        {".CLAUDE/a/b/c/deep.md": ("100644", "x\n")},
        {".Claude/skills/x/SKILL.md": ("100755", "x\n")},
        {".claude": ("120000", "/somewhere/else")},
        {".claude": ("160000", "0" * 40)},
        {".claude/agents": ("120000", "/somewhere/else")},
        {".claude/vendor": ("160000", "1" * 40)},
    ],
)
def test_every_kind_of_changed_claude_path_is_listed(repo: Path, base: dict[str, Any]) -> None:
    commit_unseen(repo, base)
    head = git(repo, "rev-parse", "HEAD").strip()
    named = {"120000": "symlink", "160000": "gitlink"}
    expected = {
        path: f"{path} ({named[mode]})" if mode in named else path
        for path, (mode, _) in base.items()
    }
    assert worktree.claude_changes(str(repo), head) == tuple(expected[p] for p in sorted(base))


@pytest.mark.parametrize(
    "link, kind",
    [
        ({".claude/settings.json": ("120000", "../cfg/settings.json")}, "symlink"),
        ({".claude": ("120000", "tools/claude")}, "symlink"),
        ({".Claude/vendor": ("160000", "1" * 40)}, "gitlink"),
    ],
)
def test_a_symlink_or_gitlink_under_claude_is_listed_though_the_default_branch_has_it_too(
    repo: Path, link: dict[str, Any], kind: str
) -> None:
    """A link is compared by its text and a gitlink by a commit, so unchanged is not safe."""
    commit_unseen(repo, {**link, "src/app.py": ("100644", "x\n")})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    commit_unseen(repo, {"src/other.py": ("100644", "y\n")})
    head = git(repo, "rev-parse", "HEAD").strip()
    (path,) = link
    assert worktree.claude_changes(str(repo), head) == (f"{path} ({kind})",)


def test_a_changed_symlink_is_listed_once(repo: Path) -> None:
    commit_unseen(repo, {".claude/agents": ("120000", "one")})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    commit_unseen(repo, {".claude/agents": ("120000", "two")})
    head = git(repo, "rev-parse", "HEAD").strip()
    assert worktree.claude_changes(str(repo), head) == (".claude/agents (symlink)",)


def test_a_path_the_default_branch_has_unchanged_is_not_listed_in_any_casing(repo: Path) -> None:
    commit_unseen(repo, {".claude/a/b.md": ("100644", "same\n")})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    commit_unseen(repo, {".CLAUDE/A/B.md": ("100644", "same\n"), ".claude/new.md": ("100644", "n")})
    head = git(repo, "rev-parse", "HEAD").strip()
    assert worktree.claude_changes(str(repo), head) == (".claude/new.md",)


def test_the_default_branch_is_origin_head_then_main_then_master(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD").strip()
    commit_unseen(repo, {".claude/x.md": ("100644", "x")})
    head = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert isinstance(worktree.claude_changes(str(repo), head), str)  # none found: said, not raised
    git(repo, "update-ref", "refs/remotes/origin/master", base)
    assert worktree.claude_changes(str(repo), head) == (".claude/x.md",)
    git(repo, "update-ref", "refs/remotes/origin/HEAD", head)
    assert worktree.claude_changes(str(repo), head) == ()


def test_a_base_whose_claude_cannot_be_listed_is_a_reason_and_never_empty(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # an empty answer reads as "nothing under .claude/", which the row would not warn of
    missing = worktree.claude_changes(str(repo), "0" * 40)
    assert isinstance(missing, str) and missing.startswith("git ls-tree failed")

    commit_unseen(repo, {".claude/x.md": ("100644", "x")})
    head = git(repo, "rev-parse", "HEAD").strip()
    monkeypatch.setattr(
        worktree, "tree_entries", lambda *a, **k: worktree.GitFailed("ls-tree", 128, "no tree")
    )
    assert worktree.claude_changes(str(repo), head) == "git ls-tree failed: no tree"


NAMED_TO_MISLEAD = "a\x1b[2J\u202eb.md"  # an escape sequence and a right-to-left override


def _said_with_the_name_drawn_escaped(read: Any, args: dict[str, Any]) -> None:
    said = inbox.request_said(_pending(read, args))
    shown = visible(f".claude/{NAMED_TO_MISLEAD}")
    assert shown != f".claude/{NAMED_TO_MISLEAD}"
    warned = [text for who, text in said if who == inbox.WARN and shown in text]
    assert warned == [visible(read.warning)]
    assert not any("\x1b" in text or "\u202e" in text for _, text in said)


def test_a_claude_name_with_control_characters_is_drawn_escaped_on_the_row(repo: Path) -> None:
    (repo / ".claude").mkdir()
    (repo / ".claude" / NAMED_TO_MISLEAD).write_text("x\n")
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    read = _measure(_state(), "/elsewhere", args, confirmed=True)
    assert isinstance(read, RequestedInPlace), read
    assert NAMED_TO_MISLEAD in read.warning  # the reading holds the name as the disk spells it
    _said_with_the_name_drawn_escaped(read, args)


def test_a_committed_claude_name_with_control_characters_is_drawn_escaped_on_the_row(
    repo: Path,
) -> None:
    commit_unseen(repo, {f".claude/{NAMED_TO_MISLEAD}": ("100644", "x\n")})
    read = _measure(_state(), "/lead", {**ARGS, "repo": str(repo)}, confirmed=True)
    assert isinstance(read, RequestedWorktree), read
    assert NAMED_TO_MISLEAD in read.warning
    _said_with_the_name_drawn_escaped(read, {**ARGS, "repo": str(repo)})


def test_in_place_lists_a_link_at_claude_and_does_not_follow_it(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    (outside / "hooks").mkdir(parents=True)
    (outside / "hooks" / "secret.sh").write_text("x")
    (repo / ".claude").symlink_to(outside)
    assert worktree.claude_on_disk(str(repo)) == (".claude",)
    (repo / ".claude").unlink()
    (repo / ".claude").mkdir()
    (repo / ".claude" / "agents").symlink_to(outside)
    assert worktree.claude_on_disk(str(repo)) == (".claude", ".claude/agents")


def test_in_place_says_so_when_a_directory_under_claude_cannot_be_listed(repo: Path) -> None:
    (repo / ".claude" / "hooks").mkdir(parents=True)
    (repo / ".claude" / "hooks").chmod(0o000)
    try:
        got = worktree.claude_on_disk(str(repo))
    finally:
        (repo / ".claude" / "hooks").chmod(0o755)
    assert isinstance(got, str) and "could not be listed" in got


# --- one press: the Approve press reads, compares and launches when clean -----------


class _Deciding:
    """A bridge that keeps each decision it is sent."""

    def __init__(self) -> None:
        self.decided: dict[str, GateDecision] = {}

    def resolve(self, pending_id: str, decision: GateDecision) -> None:
        self.decided[pending_id] = decision


class _Clock:
    now = 0.0

    def monotonic(self) -> float:
        return self.now


class _Desk:
    """The shell's state and the review pane's, wired as the window wires them."""

    def __init__(self, state: Any, clock: _Clock) -> None:
        self.state, self.clock, self.sink = state, clock, _Deciding()

    @property
    def review(self) -> review.ReviewState:
        return cast(review.ReviewState, self.state.review)

    def row(self, cwd: str, args: dict[str, Any]) -> PendingApproval:
        """The request parked (nothing read) and its body whole on screen."""
        self.state.ran[NODE[0]] = SimpleNamespace(
            cwd=cwd,
            measure_request=functools.partial(app._measure_request, self.state, live=_live(cwd)),
        )
        self.review.reread = functools.partial(app._reread_request, self.state)
        parked = _measure(self.state, cwd, args, confirmed=False)
        assert isinstance(parked, RequestUnread), parked
        pending = _pending(parked, args)
        self.review.body_shown(review.INBOX, pending.id, 0, frame=1, now=0.0)
        self.clock.now = 1.0  # the operator looked at it for longer than the dwell
        return pending

    def press(self, pending: PendingApproval) -> bool:
        """One press of Approve, as the key or the button sends it."""
        return review.resolve(
            cast(Bridge, self.sink),
            self.review,
            pending,
            approved=True,
            clock=lambda: self.clock.now,
        )

    def frame(self, pending: PendingApproval) -> bool:
        """The row drawn once the read it started has landed."""
        kept = self.review.rereads[pending.id]
        assert kept.future is not None
        kept.future.result(timeout=30)
        review.request_reading(self.review, pending)  # the draw notes when the row changed
        return review.launch_when_read(cast(Bridge, self.sink), self.review, pending)


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Desk]:
    clock = _Clock()
    monkeypatch.setattr(review, "time", clock)
    state = _state()
    state.bridge.start()
    try:
        yield _Desk(state, clock)
    finally:
        state.bridge.stop()


def _read_git(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    argvs: list[list[str]] = []
    real = worktree._run

    def recording(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        argvs.append(argv)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", recording)
    return argvs


def test_a_clean_request_launches_on_the_one_press_that_reads_it(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = desk.row(str(repo), ARGS)
    argvs = _read_git(monkeypatch)
    assert not desk.press(pending)  # the press starts the read, and sends nothing itself
    assert pending.id not in desk.sink.decided
    assert desk.frame(pending)  # the read landed with nothing to warn of: sent, no second press
    decision = desk.sink.decided[pending.id]
    assert decision.approved and decision.seen_at is not None
    # a STRICT request has no git directory to protect: git runs only in the requested repo
    assert argvs and all(argv[:3] == ["git", "-C", str(repo)] for argv in argvs)
    assert not desk.review.launch_on_read
    # and what was read is what the release plans and launches, as New Task would
    planned = app._plan_requested(desk.state, pending.id, str(repo), ARGS["branch"])
    assert isinstance(planned, launchrequest.Planned), planned
    requested = _approved(desk.state, str(repo), ARGS, planned)
    assert dataclasses.replace(requested, from_request=False) == _new_task(
        repo, ARGS["branch"], Policy.STRICT
    )


def test_the_unread_row_names_the_repository_as_the_requester_names_it(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lead = (tmp_path / "lead").resolve()
    lead.mkdir()
    ran: list[Any] = []
    monkeypatch.setattr(worktree, "_run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(
        "subprocess.run", lambda *a, **k: pytest.fail("a subprocess ran before the press")
    )
    for cwd, args, named in (
        (str(lead), {**ARGS, "repo": str(repo)}, str(repo)),  # the repo the requester wrote
        (str(repo), ARGS, str(repo)),  # none written: the requester's own directory
    ):
        unread = _measure(_state(), cwd, args, confirmed=False)
        assert isinstance(unread, RequestUnread), unread
        said = [text for _, text in inbox.request_said(_pending(unread, args))]
        reach = next(text for text in said if "git directory" in text)
        assert f"as the requester names it: {named}" in reach
        assert not reach.endswith("admin directories)")  # the line that named nothing
    assert ran == []


AUTONOMOUS = {**ARGS, "policy": "autonomous"}


def _own_repo(tmp_path: Path, name: str = "pptmstr") -> Path:
    """A repository standing for pptmstr's own: a main checkout with one commit."""
    main = (tmp_path / name).resolve()
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "README").write_text("r\n")
    git(main, "add", "README")
    git(main, "commit", "-q", "-m", "init")
    git(main, "update-ref", "refs/remotes/origin/main", "HEAD")
    return main


def _linked(main: Path, tmp_path: Path, name: str) -> Path:
    tree = tmp_path / name
    git(main, "worktree", "add", "-q", "-b", name, str(tree))
    return tree.resolve()


def _one_press(desk: _Desk, cwd: str, args: dict[str, Any]) -> None:
    pending = desk.row(cwd, args)
    assert not desk.press(pending)
    assert desk.frame(pending)  # the read landed with nothing to warn of: sent, no second press
    assert desk.sink.decided[pending.id].approved


def _second_press(
    desk: _Desk, cwd: str, args: dict[str, Any]
) -> RequestedWorktree | RequestedInPlace:
    """The warning row the first press brings back, and the second press that launches."""
    pending = desk.row(cwd, args)
    assert not desk.press(pending)
    assert not desk.frame(pending)  # the row comes back; nothing is sent on this press
    assert pending.id not in desk.sink.decided
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree | RequestedInPlace)
    assert not review.approve_held(desk.review, pending)
    desk.clock.now += 1.0
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved
    return reading


def _request_of(route: str, checkout: Path, policy: str) -> tuple[str, dict[str, Any]]:
    """The requester's cwd and the arguments of a request of ``checkout``, by ``route``."""
    if route == "worktree":
        return "/lead", {**ARGS, "repo": str(checkout), "policy": policy}
    return "/lead", {"directory": str(checkout), "task": TASK, "reason": "r", "policy": policy}


ROUTES = pytest.mark.parametrize("route", ["worktree", "in place"])


@ROUTES
@pytest.mark.parametrize("policy", ["strict", "permissive"])
def test_a_request_below_the_containing_rungs_in_pptmstrs_repository_launches_on_one_press(
    desk: _Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str, policy: str
) -> None:
    ours = _own_repo(tmp_path)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(ours))
    argvs = _read_git(monkeypatch)
    _one_press(desk, *_request_of(route, ours, policy))
    # only a contained session gets the git directory in its sandbox, so nothing asked git
    # about pptmstr's own, and git ran in the requested checkout alone
    assert all(argv[:3] == ["git", "-C", str(ours)] for argv in argvs)
    assert not app._OWN_REPOSITORIES


def test_an_autonomous_request_from_pptmstrs_own_repository_warns_and_a_second_press_launches(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(repo))
    reading = _second_press(desk, str(repo), AUTONOMOUS)
    assert isinstance(reading, RequestedWorktree)
    assert f"{repo} is pptmstr's own repository" in reading.warning
    assert "move or rewrite the branches and history" in reading.warning
    said = " ".join(
        text for _, text in inbox.request_said(_pending(reading, AUTONOMOUS), None, desk.review)
    )
    assert f"{repo}/.git" in said  # the row that comes back names the resolved repository


def test_an_edit_raising_the_rung_to_autonomous_in_pptmstrs_own_repository_warns_before_any_approve(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(repo))
    pending = desk.row(str(repo), ARGS)  # parked as the strict request it was written as
    desk.review.edits[pending.id] = review.pretty_args(
        dataclasses.replace(pending, raw_args=AUTONOMOUS)
    )
    # the first press only parks the edited call again: an edit of the rung confirms nothing
    assert not desk.press(pending)
    assert not desk.frame(pending)
    assert isinstance(review.request_reading(desk.review, pending, note=False), RequestUnread)
    desk.clock.now += 1.0
    assert not desk.press(pending)  # this press reads the edited request
    assert not desk.frame(pending)  # and what it read warns: nothing is sent
    assert pending.id not in desk.sink.decided
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree)
    assert f"{repo} is pptmstr's own repository" in reading.warning
    assert not review.approve_held(desk.review, pending)

    desk.clock.now += 1.0
    assert desk.press(pending)
    sent = desk.sink.decided[pending.id]
    assert sent.approved and sent.edited_args is not None
    assert sent.edited_args["policy"] == "autonomous"


def test_an_autonomous_worktree_request_launches_on_one_press_when_pptmstr_is_in_no_repository(
    desk: _Desk, repo: Path
) -> None:
    # ``_hermetic`` puts pptmstr's checkout in a scratch directory that is in no repository
    _one_press(desk, "/lead", {**AUTONOMOUS, "repo": str(repo)})
    # and that answer is not kept: code later put in a repository would be read again
    assert not app._OWN_REPOSITORIES


def test_a_linked_worktree_of_pptmstrs_own_repository_counts_as_its_own(
    desk: _Desk, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(_linked(repo, tmp_path, "feature-tree")))
    reading = _second_press(desk, "/lead", {**AUTONOMOUS, "repo": str(repo)})
    assert isinstance(reading, RequestedWorktree)
    assert f"{repo} is pptmstr's own repository" in reading.warning


@ROUTES
def test_a_request_in_another_repository_still_launches_on_the_one_press(
    desk: _Desk, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(_own_repo(tmp_path)))
    _one_press(desk, *_request_of(route, repo, "autonomous"))


def test_an_autonomous_in_place_request_at_a_sibling_worktree_of_pptmstr_is_a_warning(
    desk: _Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = _own_repo(tmp_path)
    sibling = _linked(ours, tmp_path, "sibling")
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(ours))
    args = {"directory": str(sibling), "task": TASK, "reason": "r", "policy": "autonomous"}
    reading = _second_press(desk, "/lead", args)
    assert isinstance(reading, RequestedInPlace) and reading.asked == ""
    assert f"{sibling} is {sibling}, a tree of pptmstr's own repository" in reading.warning
    assert "move or rewrite the branches and history" in reading.warning
    assert _approved(desk.state, "/lead", args, None).cwd == str(sibling)


def test_an_autonomous_in_place_request_at_the_main_checkout_warns_from_a_worktree(
    desk: _Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = _own_repo(tmp_path)
    running = _linked(ours, tmp_path, "running")
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(running))
    args = {"directory": str(ours), "task": TASK, "reason": "r", "policy": "autonomous"}
    reading = _second_press(desk, "/lead", args)
    assert f"{ours} is {ours}, a tree of pptmstr's own repository" in reading.warning


@pytest.mark.parametrize("runs_from", ["main", "linked"])
def test_an_autonomous_in_place_request_at_an_ancestor_of_pptmstrs_repository_is_a_warning(
    desk: _Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runs_from: str
) -> None:
    above = (tmp_path / "Source").resolve()
    above.mkdir()
    ours = _own_repo(above, "pptmstr")
    running = ours if runs_from == "main" else _linked(ours, tmp_path, "running")
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(running))
    args = {"directory": str(above), "task": TASK, "reason": "r", "policy": "autonomous"}
    reading = _second_press(desk, "/lead", args)
    assert isinstance(reading, RequestedInPlace) and reading.asked == ""
    assert f"{above} contains {ours}, a tree of pptmstr's own repository" in reading.warning
    assert "the session can write that tree and" in reading.warning
    assert _approved(desk.state, "/lead", args, None).cwd == str(above)


def test_an_in_place_directory_beside_pptmstrs_checkout_is_not_that_warning_and_one_inside_is(
    desk: _Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = (tmp_path / "Source" / "pptmstr").resolve()
    beside = (tmp_path / "Source" / "pptmstr-scratch").resolve()
    below = ours / "docs"
    for each in (ours, beside, below):
        each.mkdir(parents=True)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(ours))
    args = {"directory": str(beside), "task": TASK, "reason": "r", "policy": "autonomous"}
    read = _measure(_state(), "/elsewhere", args, confirmed=True)
    assert isinstance(read, RequestedInPlace) and read.warning == "", read
    # inside is refused at the launch (_start_launch); the row says so as well
    read = _measure(_state(), "/elsewhere", {**args, "directory": str(below)}, confirmed=True)
    assert isinstance(read, RequestedInPlace)
    assert f"{below} is inside {ours}, a tree of pptmstr's own repository" in read.warning


def test_a_worktree_of_pptmstrs_repository_made_after_its_first_read_is_known_at_the_next_press(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = _own_repo(tmp_path)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(ours))
    later = tmp_path / "later"
    args = {"directory": str(later), "task": TASK, "reason": "r", "policy": "autonomous"}
    later.mkdir()
    first = _measure(_state(), "/lead", args, confirmed=True)
    assert isinstance(first, RequestedInPlace) and first.warning == ""
    later.rmdir()
    _linked(ours, tmp_path, "later")  # a lead's worktree, made after pptmstr first read itself
    second = _measure(_state(), "/lead", args, confirmed=True)
    assert (
        isinstance(second, RequestedInPlace)
        and "a tree of pptmstr's own repository" in second.warning
    )


def test_pptmstrs_identity_is_read_once_and_a_later_unreadable_checkout_does_not_clear_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = _own_repo(tmp_path)
    sibling = _linked(ours, tmp_path, "sibling")
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(ours))
    args = {"directory": str(sibling), "task": TASK, "reason": "r", "policy": "autonomous"}
    assert "a tree of pptmstr's own" in _measure(_state(), "/lead", args, confirmed=True).warning
    # a session rewrote what git reads of the checkout: git no longer answers for it
    monkeypatch.setattr(worktree, "detect", lambda *a, **k: pytest.fail("identity read again"))
    monkeypatch.setattr(worktree, "list_worktrees", lambda *a, **k: worktree.GitFailed("w", 1, "x"))
    read = _measure(_state(), "/lead", args, confirmed=True)
    assert "a tree of pptmstr's own" in read.warning  # the first good read still answers


@ROUTES
def test_an_autonomous_request_warns_when_pptmstrs_own_repository_cannot_be_read(
    desk: _Desk, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    broken = tmp_path / "broken-checkout"
    (broken / ".git").mkdir(parents=True)  # git passes over it, and detect says why not
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(broken))
    reading = _second_press(desk, *_request_of(route, repo, "autonomous"))
    assert (
        f"whether {repo} is part of pptmstr's own repository could not be read; "
        "approve starts the session without knowing"
    ) in reading.warning
    assert not app._OWN_REPOSITORIES  # nothing was kept from a read that failed


@ROUTES
def test_a_strict_request_is_not_held_up_by_pptmstrs_own_repository_being_unreadable(
    desk: _Desk, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    broken = tmp_path / "broken-checkout"
    (broken / ".git").mkdir(parents=True)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(broken))
    _one_press(desk, *_request_of(route, repo, "strict"))


def test_at_the_press_git_runs_in_pptmstrs_checkout_and_never_in_a_directory_a_requester_named(
    desk: _Desk, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = _own_repo(tmp_path)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(ours))
    argvs = _read_git(monkeypatch)
    place = {"directory": str(repo), "task": TASK, "reason": "r", "policy": "autonomous"}
    pending = desk.row("/lead", place)
    assert not argvs  # parked: nothing ran
    assert not desk.press(pending)
    assert desk.frame(pending)
    assert argvs and all(argv[:3] == ["git", "-C", str(ours)] for argv in argvs)


def test_an_in_place_request_with_nothing_under_claude_launches_on_the_one_press(
    desk: _Desk, repo: Path
) -> None:
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    pending = desk.row("/elsewhere", args)
    assert not desk.press(pending)
    assert desk.frame(pending)
    assert desk.sink.decided[pending.id].approved


def test_a_warning_that_lists_paths_asks_a_second_press_that_launches(
    desk: _Desk, repo: Path
) -> None:
    commit_unseen(repo, {".claude/agents/helper.md": ("100644", "an agent\n")})
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)  # the row comes back with what was found
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree)
    assert ".claude/agents/helper.md" in reading.warning
    assert pending.id not in desk.sink.decided and not desk.review.launch_on_read
    assert not review.approve_held(desk.review, pending)
    said = " ".join(text for _, text in inbox.request_said(pending, None, desk.review))
    assert ".claude/agents/helper.md" in said
    desk.clock.now += 1.0  # the row changed; the second press waits the dwell from then
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved


def test_an_in_place_warning_asks_a_second_press(desk: _Desk, repo: Path) -> None:
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text("{}")
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    pending = desk.row("/elsewhere", args)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedInPlace)
    assert ".claude/settings.json" in reading.warning
    desk.clock.now += 1.0
    assert desk.press(pending)


@pytest.mark.parametrize("failure", ["raises", "returns a reason", "no default branch"])
def test_a_read_that_fails_is_said_and_a_second_press_still_launches(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    if failure == "raises":

        def broken(run_in: str, base: str) -> Any:
            raise OSError("disk went away")

        monkeypatch.setattr(worktree, "claude_changes", broken)
    elif failure == "returns a reason":
        monkeypatch.setattr(worktree, "claude_changes", lambda run_in, base: "git ls-tree failed")
    else:
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree)
    assert "could not be read" in reading.warning
    assert pending.id not in desk.sink.decided
    desk.clock.now += 1.0
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved


def test_an_unparseable_draft_on_an_unread_row_says_it_is_not_valid_json(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = desk.row(str(repo), ARGS)
    argvs = _read_git(monkeypatch)
    desk.review.edits[pending.id] = '{"branch": "feat-widget", '
    assert not desk.press(pending)
    assert desk.review.edit_error == review.NOT_JSON
    assert desk.review.refusal is None  # not the "reading the request's directory" refusal
    assert not desk.review.launch_on_read and pending.id not in desk.review.rereads
    assert argvs == [] and not desk.state.request_reads
    assert pending.id not in desk.sink.decided


def test_an_edit_of_the_task_before_the_press_reads_nothing(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = desk.row(str(repo), ARGS)
    argvs = _read_git(monkeypatch)
    desk.review.edits[pending.id] = review.pretty_args(
        dataclasses.replace(pending, raw_args={**ARGS, "task": "Another.\nTask."})
    )
    review.ask_reread(desk.review, pending)
    answer = desk.review.rereads[pending.id].future
    assert answer is not None and isinstance(answer.result(timeout=30), RequestUnread)
    assert argvs == [] and not desk.state.request_reads


def test_an_edit_of_the_directory_is_the_operators_own_and_is_read(
    desk: _Desk, repo: Path, tmp_path: Path
) -> None:
    other = (tmp_path / "other").resolve()
    other.mkdir()
    args = {"directory": str(other), "task": TASK, "reason": "r"}
    pending = desk.row("/elsewhere", args)
    desk.review.edits[pending.id] = review.pretty_args(
        dataclasses.replace(pending, raw_args={**args, "directory": str(repo)})
    )
    review.ask_reread(desk.review, pending)
    answer = desk.review.rereads[pending.id].future
    assert answer is not None
    assert isinstance(answer.result(timeout=30), RequestedInPlace)


# --- an include in the checkout's own config: said, and the next press reads it as New Task ---


def test_a_checkout_whose_config_includes_files_says_so_and_a_second_press_launches(
    desk: _Desk, repo: Path
) -> None:
    (repo / ".git" / "plain.cfg").write_text("[user]\n\tname = x\n")
    git(repo, "config", "include.path", "plain.cfg")
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)  # nothing is sent: the row says what it could not do
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestUnread)
    assert "include.path = 'plain.cfg'" in reading.unguarded
    assert "could not read it guarded" in reading.unguarded
    assert pending.id not in desk.sink.decided and pending.id not in desk.state.request_reads
    said = " ".join(text for _, text in inbox.request_said(pending, None, desk.review))
    assert "could not read it guarded" in said
    # the press already ran git config there, and the row says so rather than "no git runs"
    assert "found includes in its git config" in said and "reads it unguarded" in said
    assert "no git runs there" not in said
    assert not review.approve_held(desk.review, pending)

    desk.clock.now += 1.0  # the row changed; the second press waits the dwell from then
    assert not desk.press(pending)  # it reads the checkout as New Task does
    assert desk.review.unguarded[pending.id] == str(repo)
    assert desk.frame(pending)  # and launches in that press, the read being clean
    assert desk.sink.decided[pending.id].approved
    planned = app._plan_requested(desk.state, pending.id, str(repo), ARGS["branch"])
    requested = _approved(desk.state, str(repo), ARGS, planned)
    assert dataclasses.replace(requested, from_request=False) == _new_task(
        repo, ARGS["branch"], Policy.STRICT
    )


def test_an_unguarded_read_is_for_the_directory_the_row_named(desk: _Desk, repo: Path) -> None:
    git(repo, "config", "include.path", "plain.cfg")
    state = desk.state
    state.review.unguarded["rq"] = str(repo / "other")
    read = _measure(state, str(repo), ARGS, confirmed=True)
    assert isinstance(read, RequestUnread) and read.unguarded


# --- uncommitted changes: named on the row, and the second press launches past them ---------


def test_uncommitted_changes_are_named_and_a_second_press_launches_past_them(
    desk: _Desk, repo: Path
) -> None:
    (repo / "README").write_text("edited\n")
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree) and reading.uncommitted_accepted
    assert "README" in reading.warning and "not committed" in reading.warning
    assert "approve launches past them" in reading.warning
    assert pending.id not in desk.sink.decided
    assert not review.approve_held(desk.review, pending)
    said = " ".join(text for _, text in inbox.request_said(pending, None, desk.review))
    assert "README" in said

    desk.clock.now += 1.0
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved
    planned = app._plan_requested(desk.state, pending.id, str(repo), ARGS["branch"])
    assert isinstance(planned, launchrequest.Planned), planned
    plan = desk.state.request_plans[pending.id]
    assert plan.uncommitted_accepted
    assert app._make_requested(plan) is None  # launched, with the checkout's HEAD and not its edit
    assert (Path(plan.path) / "README").read_text() == "r\n"


def test_a_status_that_cannot_be_read_is_said_and_the_second_press_launches(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        worktree, "uncommitted_paths", lambda d: worktree.GitFailed("status", 128, "no index")
    )
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree)
    assert "uncommitted changes could not be read (no index)" in reading.warning
    desk.clock.now += 1.0
    assert desk.press(pending)


def _status_unreadable_at_the_press(monkeypatch: pytest.MonkeyPatch) -> None:
    """The press's ``status`` fails; the launch's own, asked later, is the real one."""
    real = worktree.uncommitted_paths
    asked: list[str] = []

    def uncommitted_paths(directory: str, **kwargs: Any) -> Any:
        asked.append(directory)
        if len(asked) == 1:
            return worktree.GitFailed("status", 128, "no index")
        return real(directory, **kwargs)

    monkeypatch.setattr(worktree, "uncommitted_paths", uncommitted_paths)


def _second_press_plan(desk: _Desk, repo: Path) -> NewWorktree:
    """The plan the release makes after the row came back and a second press approved."""
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree)
    desk.clock.now += 1.0
    assert desk.press(pending)
    planned = app._plan_requested(desk.state, pending.id, str(repo), ARGS["branch"])
    assert isinstance(planned, launchrequest.Planned), planned
    return cast(NewWorktree, desk.state.request_plans[pending.id])


class _SessionReached(Exception):
    """Raised where ``_start_launch`` would build the session, after its worktree is made."""


_REACHED = launchrequest.Refused("_SessionReached: the worktree was made")


async def _stop_at_the_session(state: Any, spec: LaunchSpec) -> Any:
    raise _SessionReached("the worktree was made")


def _past_the_worktree(outcome: Any) -> bool:
    """The launch got through ``_start_launch``'s worktree make and reached the session."""
    return bool(outcome == _REACHED)


def _launch_as_released(desk: _Desk, repo: Path) -> tuple[Any, NewWorktree]:
    """``_launch`` of the plan ``_second_press_plan`` released: the outcome, and the plan."""
    plan = _second_press_plan(desk, repo)
    return _launch(desk, repo, plan), plan


def _clean_press_plan(desk: _Desk, repo: Path) -> NewWorktree:
    """The plan the release makes when one press read the checkout clean and sent the approve."""
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert desk.frame(pending)
    planned = app._plan_requested(desk.state, pending.id, str(repo), ARGS["branch"])
    assert isinstance(planned, launchrequest.Planned), planned
    return cast(NewWorktree, desk.state.request_plans[pending.id])


def _launch(desk: _Desk, repo: Path, plan: NewWorktree) -> Any:
    """
    ``_launch_from_request`` for the request that released ``plan``, through the real
    ``_go`` and ``_start_launch`` and so the line that chooses the worktree maker. Only
    git is real below it and only the session's construction is replaced, by a stop
    (``_past_the_worktree`` tells that the launch got there): the outcome the requester
    is answered with.
    """
    asked = launchrequest.stated(ARGS)
    assert isinstance(asked, launchrequest.Asked)
    request = launchrequest.Request(
        id="rq",
        requester=Requester(NODE, Policy.STRICT, False, str(repo), CAP),
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args=dict(ARGS),
        at=0.0,
        planned=launchrequest.Planned.of(plan),
    )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app, "_recorded", _stop_at_the_session)
        return asyncio.run(app._launch_from_request(desk.state, request))


def test_a_status_that_cannot_be_read_brings_the_row_back_and_is_not_accepted(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status_unreadable_at_the_press(monkeypatch)
    pending = desk.row(str(repo), ARGS)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree)
    assert "could not be read (no index)" in reading.warning
    assert not reading.uncommitted_accepted
    assert pending.id not in desk.state.request_accepts
    assert pending.id in desk.state.request_unread

    desk.clock.now += 1.0
    assert desk.press(pending)  # the second press is still allowed
    assert desk.sink.decided[pending.id].approved
    planned = app._plan_requested(desk.state, pending.id, str(repo), ARGS["branch"])
    assert isinstance(planned, launchrequest.Planned), planned
    assert not desk.state.request_plans[pending.id].uncommitted_accepted


def test_a_launch_after_a_failed_status_read_runs_its_own_status_and_shows_what_it_finds(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status_unreadable_at_the_press(monkeypatch)
    (repo / "README").write_text("edited\n")
    argvs = _read_git(monkeypatch)

    outcome, plan = _launch_as_released(desk, repo)

    assert any("status" in argv for argv in argvs)
    assert isinstance(outcome, launchrequest.Held), outcome
    # The press did not read the checkout clean, and the requester is not told it did.
    assert str(repo) in outcome.reason and "could not read" in outcome.reason
    assert "gained changes" not in outcome.reason and "read it clean" not in outcome.reason
    assert not Path(plan.path).exists()
    # the requester is told, and the same ask can be made again: the next press reads the change
    assert "No session was started" in launchrequest.reply(outcome)
    again = _measure(desk.state, str(repo), ARGS, confirmed=True)
    assert isinstance(again, RequestedWorktree) and again.uncommitted_accepted


def test_a_launch_whose_status_cannot_be_read_either_makes_the_worktree_as_new_task_does(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        worktree, "uncommitted_paths", lambda d, **k: worktree.GitFailed("status", 128, "no index")
    )
    (repo / "README").write_text("edited\n")

    outcome, plan = _launch_as_released(desk, repo)

    assert _past_the_worktree(outcome), outcome
    assert (Path(plan.path) / "README").read_text() == "r\n"
    assert not desk.state.request_unread


def test_a_status_that_failed_only_at_the_launch_after_a_clean_press_still_refuses(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _clean_press_plan(desk, repo)  # clean: the one press sent the approve
    monkeypatch.setattr(
        worktree, "uncommitted_paths", lambda d, **k: worktree.GitFailed("status", 128, "no index")
    )

    outcome = _launch(desk, repo, plan)

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "ask again once git can read it" in outcome.reason
    assert not Path(plan.path).exists()


def test_a_branch_that_exists_with_no_worktree_passes_the_press_and_the_launch_says_so(
    desk: _Desk, repo: Path
) -> None:
    """New Task's press does not look for the branch either; its launch's preflight does."""
    git(repo, "branch", ARGS["branch"])
    plan = _clean_press_plan(desk, repo)

    outcome = _launch(desk, repo, plan)

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert f"the branch {ARGS['branch']!r} already exists" in outcome.reason
    assert "after the press" not in outcome.reason
    assert not Path(plan.path).exists()


def test_a_launch_after_a_failed_status_read_that_finds_nothing_makes_the_worktree(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status_unreadable_at_the_press(monkeypatch)
    argvs = _read_git(monkeypatch)

    outcome, plan = _launch_as_released(desk, repo)

    assert _past_the_worktree(outcome), outcome
    assert any("status" in argv for argv in argvs)
    assert (Path(plan.path) / "README").read_text() == "r\n"


def test_a_status_that_listed_changes_is_accepted_and_the_launch_runs_no_status(
    desk: _Desk, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / "README").write_text("edited\n")
    plan = _second_press_plan(desk, repo)
    assert plan.uncommitted_accepted
    argvs = _read_git(monkeypatch)

    assert app._make_requested(plan) is None

    assert not any("status" in argv for argv in argvs)


def test_uncommitted_paths_name_what_status_lists_and_a_rename_by_its_new_path(
    repo: Path,
) -> None:
    assert worktree.uncommitted_paths(str(repo)) == ()
    (repo / "README").write_text("edited\n")
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", "b.txt")
    assert worktree.uncommitted_paths(str(repo)) == ("README", "b.txt")
    git(repo, "commit", "-qam", "more")
    git(repo, "mv", "README", "READ ME")
    assert worktree.uncommitted_paths(str(repo)) == ("READ ME",)


# --- what holds whatever the read finds is said before it ----------------------------------


def test_the_unread_row_of_a_worktree_request_says_the_git_reach_and_the_local_refs_caveat(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[Any] = []
    monkeypatch.setattr(worktree, "_run", lambda *a, **k: ran.append(a))
    unread = _measure(_state(), str(repo), ARGS, confirmed=False)
    assert isinstance(unread, RequestUnread)
    said = " ".join(text for _, text in inbox.request_said(_pending(unread)))
    assert "can write the main repository's git directory, sandboxed or not" in said
    assert launchrequest.LOCAL_REFS_CAVEAT in said
    assert ran == []
    in_place = {"directory": str(repo), "task": TASK, "reason": "r", "policy": "autonomous"}
    place = _measure(_state(), "/elsewhere", in_place, confirmed=False)
    said = " ".join(text for _, text in inbox.request_said(_pending(place, in_place)))
    # A directory is not known to be in a linked worktree before git is asked, so the
    # line is conditional; and the default branch is never compared in place.
    assert "if this directory is in a linked git worktree" in said
    assert "can write its main repository's git directory" in said
    # and it promises no read: nothing runs in that directory at the press either
    assert "pptmstr does not check this before or at the press" in said
    assert "until approve is pressed" not in said
    assert "local refs" not in said and ran == []


def test_the_in_place_row_says_the_git_reach_only_of_a_sandboxed_session(repo: Path) -> None:
    plain = {"directory": str(repo), "task": TASK, "reason": "r"}
    contained = {**plain, "policy": "autonomous"}
    state = _state()
    unread = _measure(state, "/elsewhere", plain, confirmed=False)
    said = " ".join(text for _, text in inbox.request_said(_pending(unread, plain)))
    assert "runs: strict, not sandboxed" in said and "linked git worktree" not in said
    # an edit to the rung is what the row says
    edit = review.pretty_args(dataclasses.replace(_pending(unread, plain), raw_args=contained))
    said = " ".join(text for _, text in inbox.request_said(_pending(unread, plain), edit))
    assert "as edited, runs: autonomous, sandboxed" in said and "linked git worktree" in said
    # and the line stays on the row that comes back from the press
    read = _measure(state, "/elsewhere", contained, confirmed=True)
    assert isinstance(read, RequestedInPlace)
    said = " ".join(text for _, text in inbox.request_said(_pending(read, contained)))
    assert "linked git worktree" in said


# --- the in-place directory is resolved once, and that path is the one launched ------------


def test_an_in_place_link_is_listed_and_launched_as_the_path_the_press_resolved(
    tmp_path: Path,
) -> None:
    clean = (tmp_path / "clean").resolve()
    clean.mkdir()
    armed = (tmp_path / "armed").resolve()
    (armed / ".claude").mkdir(parents=True)
    (armed / ".claude" / "settings.json").write_text('{"hooks": {}}')
    link = tmp_path / "link"
    link.symlink_to(clean)
    args = {"directory": str(link), "task": TASK, "reason": "r"}
    state = _state()

    read = _measure(state, "/elsewhere", args, confirmed=True)

    assert isinstance(read, RequestedInPlace), read
    assert read.directory == str(clean) and read.asked == str(link) and read.warning == ""
    assert state.request_reads["rq"] == str(clean)
    said = " ".join(text for _, text in inbox.request_said(_pending(read, args)))
    assert str(clean) in said and str(link) in said

    spec = _approved(state, "/elsewhere", args, None)
    assert spec.cwd == str(clean)

    # The requester repoints the link after the press: that path was never listed.
    state.request_reads["rq"] = str(clean)
    link.unlink()
    link.symlink_to(armed)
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
    outcome = asyncio.run(app._launch_from_request(state, request))
    assert isinstance(outcome, launchrequest.Refused)
    assert str(armed) in outcome.reason and str(clean) in outcome.reason


def test_a_link_to_a_directory_takes_a_second_press_that_launches_the_resolved_path(
    desk: _Desk, repo: Path, tmp_path: Path
) -> None:
    link = tmp_path / "notes"
    link.symlink_to(repo)
    args = {"directory": str(link), "task": TASK, "reason": "r"}
    pending = desk.row("/elsewhere", args)
    assert not desk.press(pending)
    assert not desk.frame(pending)  # the row comes back; nothing is sent on this press
    assert pending.id not in desk.sink.decided and not desk.review.launch_on_read
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedInPlace) and reading.warning == ""
    said = " ".join(text for _, text in inbox.request_said(pending, None, desk.review))
    assert f"as written, {link} resolves to that directory" in said and str(repo) in said
    assert not review.approve_held(desk.review, pending)

    desk.clock.now += 1.0  # the row changed; the second press waits the dwell from then
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved
    assert _approved(desk.state, "/elsewhere", args, None).cwd == str(repo)


def test_a_directory_that_is_no_link_launches_on_the_one_press_that_reads_it(
    desk: _Desk, repo: Path
) -> None:
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    pending = desk.row("/elsewhere", args)
    assert not desk.press(pending)
    assert desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedInPlace) and reading.asked == ""


@pytest.mark.parametrize("spelling", ["{}/", "{}/.", "{}/./", "{}//"])
def test_a_directory_written_with_a_redundant_separator_launches_on_the_one_press(
    desk: _Desk, repo: Path, spelling: str
) -> None:
    args = {"directory": spelling.format(repo), "task": TASK, "reason": "r"}
    pending = desk.row("/elsewhere", args)
    assert not desk.press(pending)
    assert desk.frame(pending)  # the same directory as written: sent, no second press
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedInPlace) and reading.asked == ""
    assert reading.directory == str(repo)


def test_a_repo_that_is_a_link_takes_a_second_press_that_launches(
    desk: _Desk, repo: Path, tmp_path: Path
) -> None:
    link = tmp_path / "elsewhere-link"
    link.symlink_to(repo)
    args = {**ARGS, "repo": str(link)}
    pending = desk.row("/lead", args)
    assert not desk.press(pending)
    assert not desk.frame(pending)
    assert pending.id not in desk.sink.decided
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree) and reading.run_in == str(repo)
    assert f"as written, repo {link} resolves to the checkout {repo}" in reading.warning
    said = " ".join(text for _, text in inbox.request_said(pending, None, desk.review))
    assert str(link) in said and str(repo) in said
    assert not review.approve_held(desk.review, pending)

    desk.clock.now += 1.0
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved


def test_a_repo_below_its_checkouts_top_level_takes_a_second_press(desk: _Desk, repo: Path) -> None:
    (repo / "sub").mkdir()
    pending = desk.row("/lead", {**ARGS, "repo": str(repo / "sub")})
    assert not desk.press(pending)
    assert not desk.frame(pending)  # the row comes back; nothing is sent on this press
    assert pending.id not in desk.sink.decided
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree) and reading.run_in == str(repo)
    assert f"as written, repo {repo / 'sub'} resolves to the checkout {repo}" in reading.warning
    assert not review.approve_held(desk.review, pending)

    desk.clock.now += 1.0
    assert desk.press(pending)
    assert desk.sink.decided[pending.id].approved


def test_a_repo_named_as_its_top_level_launches_on_the_one_press_that_reads_it(
    desk: _Desk, repo: Path
) -> None:
    pending = desk.row("/lead", {**ARGS, "repo": f"{repo}/"})
    assert not desk.press(pending)
    assert desk.frame(pending)
    reading = review.request_reading(desk.review, pending, note=False)
    assert isinstance(reading, RequestedWorktree) and reading.warning == ""


@pytest.mark.parametrize("found", ["uncommitted", "claude", "nothing"])
def test_a_read_without_a_measured_rung_is_never_sent_on_the_one_press(
    desk: _Desk, repo: Path, found: str
) -> None:
    if found == "uncommitted":
        (repo / "README").write_text("edited\n")
    elif found == "claude":
        commit_unseen(repo, {".claude/agents/helper.md": ("100644", "an agent\n")})

    read = asyncio.run(app._measure_request(desk.state, "rq", str(repo), ARGS, None, True))

    # A plain plan carries no warning, and an empty one is what ``launch_when_read`` sends on.
    assert isinstance(read, NewWorktree) and not isinstance(read, RequestedWorktree), read
    pending = _pending(read)
    desk.review.body_shown(review.INBOX, pending.id, 0, frame=1, now=0.0)
    desk.clock.now = 1.0  # shown for longer than the dwell, so nothing else withholds it
    desk.review.launch_on_read.add(pending.id)
    assert not review.launch_when_read(cast(Bridge, desk.sink), desk.review, pending)
    assert pending.id not in desk.sink.decided and not desk.review.launch_on_read
    # the same reading as a measured one would be sent
    measured = RequestedWorktree(
        **{f.name: getattr(read, f.name) for f in dataclasses.fields(read)},
        rung=RequestRung(Policy.STRICT, False, Policy.STRICT, False),
    )
    sendable = _pending(measured)
    desk.review.body_shown(review.INBOX, sendable.id, 0, frame=1, now=0.0)
    desk.review.launch_on_read.add(sendable.id)
    assert review.launch_when_read(cast(Bridge, desk.sink), desk.review, sendable)


def test_a_directory_that_is_no_link_is_shown_without_an_as_written_line(repo: Path) -> None:
    args = {"directory": str(repo), "task": TASK, "reason": "r"}
    read = _measure(_state(), "/elsewhere", args, confirmed=True)
    assert isinstance(read, RequestedInPlace) and read.asked == ""


# --- the count of a capped in-place listing is a floor -------------------------------------


def test_an_in_place_listing_that_hit_its_cap_says_at_least() -> None:
    capped = tuple(f".claude/f{i}" for i in range(worktree.MAX_LISTED))
    said = app._claude_warning(capped, in_place=True)
    assert f"and at least {worktree.MAX_LISTED - 40} more" in said
    short = tuple(f".claude/f{i}" for i in range(50))
    assert "and 10 more" in app._claude_warning(short, in_place=True)
    assert "and 10 more" in app._claude_warning(short, in_place=False)
