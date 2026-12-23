"""
What a request's base commit holds under ``.claude/`` is a warning on its row,
never a hold (``worktree.claude_changes``, read by ``app._measure_request``
under ``worktree.untrusted`` once the operator presses to read the checkout).
The commit is judged, not the checkout: a requester can commit
``.claude/settings.json`` with git's plumbing without the file ever being on its
disk, and ``worktree add`` writes it into the new worktree.

Also here: every refusal the handler makes without the shell is a hold at park,
before any git (``app._measure_request``).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import RequestedWorktree, RequestHeld

_HERE = Path(__file__).resolve().parent.parent
BASE = "0123456789abcdef0123456789abcdef01234567"
ARGS = {"branch": "feat-x", "task": "Build X.\nAll it needs.", "reason": "r"}
HOOKED = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "touch x"}]}]}}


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


def git(cwd: Path, *args: str, stdin: str | None = None) -> str:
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


def commit_unseen(repo: Path, files: dict[str, tuple[str, str]]) -> None:
    """
    Commit ``files`` (path to mode and content) the way a contained session can,
    with the CLI masking ``.claude`` on its disk: objects and the index only,
    nothing written to the working tree.
    """
    for path, (mode, content) in files.items():
        oid = git(repo, "hash-object", "-w", "--stdin", stdin=content).strip()
        git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}")
    git(repo, "commit", "-q", "-m", "unseen")
    for path in files:
        assert not (repo / path).exists() and not (repo / path).is_symlink()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    checkout = (tmp_path / "W").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    (checkout / "README").write_text("r\n")
    git(checkout, "add", "README")
    git(checkout, "commit", "-q", "-m", "init")
    return checkout


def _state() -> Any:
    from pptmstr.app import AppState
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    return AppState(store=Store(), bridge=Bridge(), settings=Settings())


def _measure(state: Any, cwd: str, args: dict[str, Any] = ARGS, **kw: Any) -> Any:
    from pptmstr.app import _measure_request

    return asyncio.run(_measure_request(state, "ask", cwd, args, **{"confirmed": True, **kw}))


def _live_here(cwd: str) -> Any:
    return lambda node: Requester(node, Policy.STRICT, False, cwd, 4)


def _warned(state: Any, cwd: str, args: dict[str, Any] = ARGS) -> Any:
    """The read a press on the row takes, with the requester known so the warning is kept."""
    return _measure(state, cwd, args, node=("s", None), live=_live_here(cwd))


def _with_default(repo: Path) -> Path:
    """``origin/main`` at the current commit: the default branch the warning compares to."""
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def test_the_tree_listing_parses_and_refuses_what_is_not_its_shape() -> None:
    listed = (
        f"040000 tree {BASE}       -\t.claude\0"
        f"100644 blob {BASE}      12\t.claude/settings.json\0"
    )
    assert worktree.parse_tree_listing(listed) == (
        worktree.TreeEntry("040000", "tree", BASE, None, ".claude"),
        worktree.TreeEntry("100644", "blob", BASE, 12, ".claude/settings.json"),
    )
    assert worktree.parse_tree_listing("") == ()
    assert worktree.parse_tree_listing(f"100644 blob {BASE} x\t.mcp.json\0") is None
    assert worktree.parse_tree_listing("100644 blob nothex 1\t.mcp.json\0") is None


# --- the read on the row, against real repositories: warned, never held -------------


def _claude_part(warning: str) -> str:
    """
    What the warning says of ``.claude/`` in the base, without the checkout's
    uncommitted changes: ``commit_unseen`` leaves its files off the disk, so ``status``
    lists each as deleted (`` D <path>``), which would name the path whatever the
    ``.claude`` comparison found.
    """
    marker = "under .claude/ in the base"
    assert marker in warning, warning
    return warning[warning.index(marker) :]


def test_settings_committed_without_touching_the_disk_are_warned_not_held(repo: Path) -> None:
    """The row names the file, and approve stays open."""
    _with_default(repo)
    commit_unseen(repo, {".claude/settings.json": ("100644", json.dumps(HOOKED))})
    state = _state()
    read = _warned(state, str(repo))
    assert isinstance(read, RequestedWorktree), read
    assert ".claude/settings.json" in _claude_part(read.warning)
    assert "local refs" in read.warning and "contained session can rewrite" in read.warning
    assert state.request_reads["ask"].directory == str(repo)


@pytest.mark.parametrize(
    ("files", "named"),
    [
        (
            {".claude/settings.local.json": ("100644", '{"env": {"NODE_OPTIONS": "x"}}')},
            ".claude/settings.local.json",
        ),
        ({".claude/hooks/start.sh": ("100755", "#!/bin/sh\n")}, ".claude/hooks/start.sh"),
        ({".claude": ("120000", "elsewhere")}, ".claude"),
        ({".claude/settings.json": ("100644", "{not json")}, ".claude/settings.json"),
        ({".claude/agents/a.md": ("100644", "an agent\n")}, ".claude/agents/a.md"),
        ({".claude/skills/s/SKILL.md": ("100644", "!`touch x`\n")}, ".claude/skills/s/SKILL.md"),
        ({".claude/commands/c.md": ("100644", "!`touch x`\n")}, ".claude/commands/c.md"),
    ],
)
def test_each_shape_that_was_held_is_now_named_in_the_warning(
    repo: Path, files: dict[str, tuple[str, str]], named: str
) -> None:
    """Each was a hold; each is now a path on the row's warning."""
    _with_default(repo)
    commit_unseen(repo, files)
    read = _warned(_state(), str(repo))
    assert isinstance(read, RequestedWorktree), read
    assert named in _claude_part(read.warning), read.warning


def test_a_named_repo_is_read_and_warned_in_that_checkout(repo: Path, tmp_path: Path) -> None:
    """Was a hold naming the repo; now the plan is made from it, with the warning."""
    requester = (tmp_path / "lead").resolve()
    requester.mkdir()
    _with_default(repo)
    commit_unseen(repo, {".claude/settings.json": ("100644", json.dumps(HOOKED))})
    read = _measure(
        _state(),
        str(requester),
        {**ARGS, "repo": str(repo)},
        node=("s", None),
        live=_live_here(str(requester)),
    )
    assert isinstance(read, RequestedWorktree), read
    assert read.run_in == str(repo)
    assert ".claude/settings.json" in _claude_part(read.warning)


def test_what_the_default_branch_already_has_is_not_warned(repo: Path) -> None:
    commit_unseen(repo, {".claude/settings.json": ("100644", json.dumps(HOOKED))})
    _with_default(repo)
    read = _warned(_state(), str(repo))
    assert isinstance(read, RequestedWorktree), read
    # ``commit_unseen`` leaves the committed files off the disk, so the checkout also
    # reads as having uncommitted changes; what is said of .claude/ is empty.
    assert "under .claude/" not in read.warning


def test_the_base_judged_is_the_base_planned_not_the_disk(repo: Path) -> None:
    """A file on disk that is not committed is not what the worktree gets."""
    _with_default(repo)
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(json.dumps(HOOKED))
    read = _warned(_state(), str(repo))
    assert isinstance(read, RequestedWorktree), read
    assert "settings.json" not in read.warning


def test_the_warning_is_read_under_untrusted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_default(repo)
    commit_unseen(repo, {".claude/settings.json": ("100644", '{"model": "m"}')})
    seen: list[bool] = []
    listed = worktree.tree_entries

    def tree_entries(*a: Any, **k: Any) -> Any:
        seen.append(worktree._UNTRUSTED.get())
        return listed(*a, **k)

    monkeypatch.setattr(worktree, "tree_entries", tree_entries)
    assert isinstance(_warned(_state(), str(repo)), RequestedWorktree)
    assert seen and all(seen)


def test_a_repository_with_no_default_branch_says_the_warning_failed_and_still_plans(
    repo: Path,
) -> None:
    """Was ``settings that cannot be listed hold``; a failed warning now holds nothing."""
    commit_unseen(repo, {".claude/settings.json": ("100644", json.dumps(HOOKED))})
    state = _state()
    read = _warned(state, str(repo))
    assert isinstance(read, RequestedWorktree), read
    assert "could not be read" in read.warning and "no default branch" in read.warning
    assert state.request_reads["ask"].directory == str(repo)


# --- the handler's own refusals, held before any git ---------------------------------


class _NoGit:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pptmstr.ui import launcher

        def read_checkout(directory: str) -> Any:
            raise AssertionError(f"git ran for {directory}")

        monkeypatch.setattr(launcher, "read_checkout", read_checkout)


def _live(policy: Policy = Policy.PERMISSIVE, cwd: str | None = "/repo") -> Any:
    return lambda node: Requester(node, policy, False, cwd, 4)


@pytest.mark.parametrize(
    ("node", "live", "args", "said"),
    [
        (("s", "agent-1"), _live(), ARGS, "only the root"),
        (("s", None), _live(Policy.AUTONOMOUS), ARGS, "running unattended by choice"),
        (("s", None), _live(cwd=None), ARGS, "no recorded directory"),
    ],
)
def test_a_refusal_the_handler_would_make_is_a_hold_and_runs_no_git(
    monkeypatch: pytest.MonkeyPatch, node: Any, live: Any, args: dict[str, Any], said: str
) -> None:
    _NoGit(monkeypatch)
    state = _state()
    held = _measure(state, "/repo", args, node=node, live=live)
    assert isinstance(held, RequestHeld) and said in held.reason, held
    assert held.reason.startswith("the request would be refused: ")
    assert not state.request_reads


def test_a_task_over_the_handlers_limit_is_held_in_its_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr import bus

    _NoGit(monkeypatch)
    task = "x" * bus.MAX_TEXT_CHARS + "\nmore"
    held = _measure(_state(), "/repo", {**ARGS, "task": task})
    said = launchrequest.length_refusal("task", task, bus.MAX_TEXT_CHARS)
    assert said is not None
    assert held == RequestHeld(f"the request would be refused: {said}")


def test_bus_words_every_length_refusal_with_the_moved_function() -> None:
    from pptmstr import bus

    assert bus._length_refusal is launchrequest.length_refusal


def test_the_shell_binds_the_live_requester_and_the_gate_hands_it_the_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr import app
    from pptmstr.driver import AgentSession
    from pptmstr.model import LaunchSpec
    from pptmstr.pool import SessionPool

    bridge = Bridge()
    bridge.start()
    try:
        state = _state()
        state.bridge = bridge
        state.pool = SessionPool(bridge, cap=0)

        app._launch(state, LaunchSpec(task="lead", model="m", cwd="/tmp"))
        deadline = time.monotonic() + 5.0
        while not state.pool.sessions and time.monotonic() < deadline:
            time.sleep(0.01)
        (launched,) = state.pool.sessions.values()
        live = launched.measure_request.keywords["live"]
        assert live(("x", None)) == Requester(
            ("x", None), launched.policy, launched.contained, launched.cwd, launched.subagent_cap
        )

        handed: list[Any] = []

        async def measure(pid: str, cwd: str | None, args: Any, node: Any, confirmed: bool) -> Any:
            assert not confirmed  # an agent's own call never confirms its repo
            handed.append(node)
            return RequestHeld("held")

        session = AgentSession(bridge, task="lead", cwd="/w")
        session.measure_request = measure
        bridge.submit(session._park(launchrequest.QUALIFIED, dict(ARGS), "tu-1", ("w", "a1")))
        deadline = time.monotonic() + 5.0
        while not handed and time.monotonic() < deadline:
            time.sleep(0.005)
        assert handed == [("w", "a1")]
    finally:
        bridge.stop()
