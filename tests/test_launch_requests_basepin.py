"""
The base a requested session's worktree is made from is the commit read when its
request parked (S11 of planning/2026-11-24-a-lead-proposes-a-session.md), against a
real repository. The row shows that commit and the worktree is made at it. A
commit the requester makes while the request waits for the operator does not move
it: ``make_worktree`` refuses a ``HEAD`` that is no longer the planned base, so the
request is refused and nothing is made, from either commit.

The park's measurement is ``app._measure_request`` itself, so whatever git the
request path runs at park is the git this runs. The launch is
``app._launch_from_request`` through the real ``_go``, ``launcher.make_worktree``
and a pool at cap 0, which announces the session and starts no CLI.
tests/test_launch_requests.py holds the same property by stub; this is the run.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from pptmstr import app, launchrequest
from pptmstr.app import AppState
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Asked, Launched, Request, Requester
from pptmstr.model import NewWorktree, NodeId
from tests.test_launch_requests import launch_as_released
from tests.test_launch_worktree import (
    _app,
    _head,
    _hermetic,  # noqa: F401 - autouse: HOME, git config
    _home,
)
from tests.test_worktree import commit, git

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

ROOT: NodeId = ("sess-requester", None)
TIMEOUT = 10.0


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """The requester's checkout: a main checkout with one commit on ``main``."""
    root = tmp_path.resolve() / "src" / "repo"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    commit(root, "tracked.txt")
    return root


def _request(request_id: str, cwd: Path, branch: str) -> Request:
    return Request(
        id=request_id,
        requester=Requester(ROOT, Policy.PERMISSIVE, False, str(cwd)),
        asked=Asked(branch=branch, task="Build X.\nMore.", reason="r", policy=Policy.PERMISSIVE),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=2.0,
    )


def _branch_at(checkout: Path, branch: str) -> str | None:
    found = git(checkout, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
    return found.stdout.strip() or None


def _args(branch: str) -> dict[str, str]:
    return {"branch": branch, "task": "Build X.\nMore.", "reason": "r"}


def _park(state: AppState, bridge: Bridge, request_id: str, checkout: Path) -> NewWorktree:
    """The row's resolution, measured as the call parks (``_measure_request``)."""
    shown = bridge.submit(
        app._measure_request(state, request_id, str(checkout), _args("feat-x"))
    ).result(timeout=TIMEOUT)
    assert isinstance(shown, NewWorktree), shown
    return shown


@pytest.mark.parametrize("released_branch", ["feat-x", "feat-edited"])
def test_the_worktree_is_made_at_the_commit_the_row_showed(
    bridge: Bridge, checkout: Path, released_branch: str
) -> None:
    """
    ``feat-edited`` is the operator's edit of the branch on the row: the launch
    re-plans it from the park's reading, so it too starts from the parked commit.
    """
    state = _app(bridge)
    request_id = "sess-req-toolu_01"
    parked_at = _head(checkout)
    shown = _park(state, bridge, request_id, checkout)
    assert shown.base == parked_at

    request = _request(request_id, checkout, released_branch)
    outcome = bridge.submit(launch_as_released(state, request)).result(timeout=TIMEOUT)

    assert isinstance(outcome, Launched), outcome
    assert (outcome.base, outcome.branch) == (parked_at, released_branch)
    made = Path(outcome.path)
    assert _head(made) == parked_at
    assert _branch_at(checkout, released_branch) == parked_at
    assert state.pool is not None
    (session,) = state.pool.sessions.values()
    assert session.cwd == outcome.path
    if released_branch == "feat-x":
        assert outcome.path == shown.path


@pytest.mark.parametrize("released_branch", ["feat-x", "feat-edited"])
def test_a_commit_made_while_parked_refuses_the_launch_and_makes_nothing(
    bridge: Bridge, checkout: Path, released_branch: str
) -> None:
    """
    The requester commits between the park and the approve. No worktree is made
    from the new ``HEAD``, and none from the parked commit either:
    ``make_worktree`` makes one at ``plan.base`` only while the checkout's
    ``HEAD`` still names it, so the request is refused and nothing is on disk.
    """
    state = _app(bridge)
    request_id = "sess-req-toolu_03"
    parked_at = _head(checkout)
    shown = _park(state, bridge, request_id, checkout)
    assert shown.base == parked_at

    moved_to = commit(checkout, "later.txt")
    assert moved_to != parked_at

    request = _request(request_id, checkout, released_branch)
    outcome = bridge.submit(launch_as_released(state, request)).result(timeout=TIMEOUT)

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert f"is no longer {parked_at[:12]}" in outcome.reason
    assert f"now: {moved_to[:12]}" in outcome.reason
    assert _branch_at(checkout, released_branch) is None
    assert not (_home() / ".pptmstr" / "worktrees" / "repo" / released_branch).exists()
    assert state.pool is not None and not state.pool.sessions


def test_the_park_reading_is_taken_once(bridge: Bridge, checkout: Path) -> None:
    """A second launch of the same request has no reading to plan from: it refuses."""
    state = _app(bridge)
    request_id = "sess-req-toolu_02"
    _park(state, bridge, request_id, checkout)
    request = _request(request_id, checkout, "feat-x")
    first = bridge.submit(launch_as_released(state, request)).result(timeout=TIMEOUT)
    assert isinstance(first, Launched), first
    again = bridge.submit(launch_as_released(state, request)).result(timeout=TIMEOUT)
    assert isinstance(again, launchrequest.Refused)
    assert "there is no reading of your checkout to plan from" in again.reason
