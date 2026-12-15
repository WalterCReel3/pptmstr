"""
The row of a parked ``request_session``: what pptmstr resolved it to when the
operator pressed approve, the holds that keep its approve from being sent, and the
dwell before its single approve (S11 and S12 of planning/2026-11-24-a-lead-proposes-a-session.md).

The must-not-break: no git runs for a request before the operator's press, which
reads the checkout (``rev-parse`` and ``worktree list``), and a hold blocks the
approve. Git is stood in for throughout, and counted: the press reads the
checkout once and the launch reads it never.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, cast

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.bridge import Decision as GateDecision
from pptmstr.driver import AgentSession
from pptmstr.gate.policy import Policy
from pptmstr.intents import ApprovalRequested
from pptmstr.launchrequest import Asked, Launched, Request, Requester
from pptmstr.model import NewWorktree, NodeId, PendingApproval, RequestHeld, RequestUnread
from pptmstr.ui import command_view, inbox, review
from tests.test_launch_requests import launch_as_released

ROOT: NodeId = ("s", None)
REQUEST_TOOL = launchrequest.QUALIFIED
PLAN = NewWorktree(
    run_in="/repo",
    main_root="/repo",
    branch="feat-x",
    path="/home/me/.pptmstr/worktrees/repo/feat-x",
    base="0123456789abcdef0123456789abcdef01234567",
)
ARGS = {"branch": "feat-x", "task": "Build X.\nMore.", "reason": "because"}


class _Deciding:
    """A bridge that keeps each decision it is sent."""

    def __init__(self) -> None:
        self.decided: dict[str, GateDecision] = {}

    def resolve(self, pending_id: str, decision: GateDecision) -> None:
        self.decided[pending_id] = decision


def _resolve(sink: _Deciding, *args: Any, **kwargs: Any) -> bool:
    return review.resolve(cast(Bridge, sink), *args, **kwargs)


def _pending(
    pid: str = "ask",
    tool: str = REQUEST_TOOL,
    resolved: NewWorktree | RequestHeld | None = PLAN,
) -> PendingApproval:
    return PendingApproval(
        id=pid,
        node=ROOT,
        tool_name=tool,
        tool_use_id="tu-1",
        raw_args=dict(ARGS),
        summary=tool,
        requested_at=1.0,
        resolved=resolved,
    )


# --- the holds and the dwell (review.withheld) --------------------------------


def test_a_held_request_is_not_sent_by_any_approve_and_says_the_holds_words() -> None:
    held = _pending(resolved=RequestHeld("the branch is checked out at /x"))
    state = review.ReviewState()
    state.body_shown(review.INBOX, held.id, 0, frame=1, now=0.0)
    for unread in (False, True):
        sink = _Deciding()
        sent = _resolve(sink, state, held, approved=True, unread=unread, clock=lambda: 100.0)
        assert not sent and not sink.decided
        said = review.refusal_for(state, held.id)
        assert said == review.REQUEST_HELD + "the branch is checked out at /x"
    # A rejection is never held.
    sink = _Deciding()
    assert _resolve(sink, state, held, approved=False)
    assert sink.decided[held.id].approved is False


def test_a_hold_is_only_a_requests() -> None:
    """Another tool's call is never held by a ``resolved`` it should not carry."""
    other = _pending(tool="Bash", resolved=RequestHeld("x"))
    assert review.request_hold(other) is None
    assert review.request_hold(_pending(resolved=PLAN)) is None
    assert review.request_hold(_pending(resolved=None)) is None


@pytest.mark.parametrize(
    ("after", "sent"),
    [
        (0.0, False),
        (command_view.ARM_DELAY_S - 0.01, False),
        (command_view.ARM_DELAY_S + 0.01, True),
    ],
)
def test_the_single_approve_of_a_request_waits_the_dwell(after: float, sent: bool) -> None:
    pending = _pending()
    state, sink = review.ReviewState(), _Deciding()
    state.body_shown(review.INBOX, pending.id, 0, frame=1, now=10.0)
    assert _resolve(sink, state, pending, approved=True, clock=lambda: 10.0 + after) is sent
    if not sent:
        assert review.refusal_for(state, pending.id) == review.TOO_SOON


def test_the_dwell_is_the_command_views() -> None:
    assert command_view.ARM_DELAY_S == 0.6
    assert str(command_view.ARM_DELAY_S) in review.TOO_SOON


def test_another_call_has_no_dwell() -> None:
    pending = _pending(tool="Bash", resolved=None)
    state, sink = review.ReviewState(), _Deciding()
    state.body_shown(review.INBOX, pending.id, 0, frame=1, now=10.0)
    assert _resolve(sink, state, pending, approved=True, clock=lambda: 10.0)


def test_the_dwell_starts_again_when_the_body_left_the_screen_or_was_short() -> None:
    """
    The hazard is a row drawn whole for one frame between two presses; one drawn
    long ago and scrolled back to is the same row new to the eye.
    """
    state = review.ReviewState()
    state.body_shown(review.INBOX, "ask", 0, frame=1, now=0.0)
    state.body_shown(review.DETAIL, "ask", 0, frame=2, now=0.5)
    assert state.whole_since["ask"] == (0.0, 2)
    # A frame with no draw of it: a new run.
    state.body_shown(review.INBOX, "ask", 0, frame=4, now=5.0)
    assert state.whole_since["ask"] == (5.0, 4)
    # Drawn short: no run at all.
    state.body_shown(review.INBOX, "ask", 3, frame=5, now=6.0)
    assert "ask" not in state.whole_since
    state.body_shown(review.INBOX, "ask", 0, frame=6, now=7.0)
    assert state.whole_since["ask"] == (7.0, 6)
    state.prune(set())
    assert not state.whole_since


# --- what the row says (inbox.request_said) -----------------------------------


def test_the_row_shows_the_path_the_pinned_base_and_main_root_as_a_claim() -> None:
    said = inbox.request_said(_pending())
    texts = [text for _, text in said]
    assert any(PLAN.path in t for t in texts)
    assert any(PLAN.base[:12] in t and "a commit made since refuses the launch" in t for t in texts)
    (claim,) = [(who, t) for who, t in said if PLAN.main_root in t and "claims" in t]
    assert claim[0] == inbox.WARN
    assert not any("after approve" in t and "uncommitted" in t for t in texts)


def test_the_row_says_a_hold_in_its_words_and_nothing_for_another_tool() -> None:
    said = inbox.request_said(_pending(resolved=RequestHeld("taken\udc80")))
    assert said == [
        (inbox.WARN, "starts nothing as it stands, and approve is held: taken\\u{DC80}")
    ]
    assert inbox.request_said(_pending(tool="Bash", resolved=None)) == []
    unmeasured = inbox.request_said(_pending(resolved=None))
    assert len(unmeasured) == 1 and "starts nothing" in unmeasured[0][1]


def test_a_held_request_has_no_approve_button_and_a_plan_has_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import MagicMock

    from tests.conftest import draw_through

    fake = MagicMock()
    fake.input_text_with_hint.return_value = (False, "")
    fake.button.return_value = False
    draw_through(monkeypatch, fake)
    state = review.ReviewState()
    inbox.approval_controls(state, MagicMock(), _pending(resolved=RequestHeld("x")), 0)
    assert not fake.begin_disabled.called
    assert [c.args[0] for c in fake.button.call_args_list] == ["reject", "edit"]
    fake.reset_mock()
    inbox.approval_controls(state, MagicMock(), _pending(resolved=PLAN), 0)
    assert fake.begin_disabled.call_args.args == (False,)


# --- measured once at the press, on the shell (app._measure_request) ----------


class _Git:
    """``launcher.read_checkout`` stood in for, and counted."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, plan: Any = PLAN) -> None:
        from pptmstr.ui import launcher

        self.read: list[str] = []
        self.planned: list[tuple[Any, str]] = []

        def read_checkout(directory: str, base_ref: str = "HEAD") -> Any:
            self.read.append(directory)
            return launcher.CheckoutRead(directory, worktree.MainCheckout(directory))

        def plan_worktree(read: Any, branch: str, unfinished: Any) -> Any:
            self.planned.append((read, branch))
            return plan

        monkeypatch.setattr(launcher, "read_checkout", read_checkout)
        monkeypatch.setattr(launcher, "plan_worktree", plan_worktree)
        # The planned base differs from the default branch under no ``.claude/`` path.
        monkeypatch.setattr(worktree, "claude_changes", lambda *a, **k: ())
        monkeypatch.setattr(worktree, "uncommitted_paths", lambda *a, **k: ())


def _state(fake: bool = False) -> Any:
    from pptmstr.app import AppState
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    state = AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.fake = fake
    return state


def test_the_press_reads_the_checkout_once_and_keeps_it_by_the_requests_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr.app import _measure_request

    git, state = _Git(monkeypatch), _state()
    unread = asyncio.run(_measure_request(state, "ask", str(tmp_path), ARGS))
    assert isinstance(unread, RequestUnread)
    assert git.read == [] and not state.request_reads
    resolved = asyncio.run(_measure_request(state, "ask", str(tmp_path), ARGS, confirmed=True))
    assert resolved == PLAN
    assert git.read == [str(tmp_path)]
    assert state.request_reads["ask"].directory == str(tmp_path)


def test_a_worktree_that_cannot_be_planned_is_a_hold_in_the_launchers_words(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr.app import _measure_request
    from pptmstr.ui import launcher

    _Git(monkeypatch, plan=launcher.WorktreeHeld("taken"))
    resolved = asyncio.run(_measure_request(_state(), "ask", str(tmp_path), ARGS, confirmed=True))
    assert resolved == RequestHeld("no worktree can be made from your checkout: taken")


@pytest.mark.parametrize(
    ("cwd", "args", "fake", "said"),
    [
        ("/x", {**ARGS, "branch": ""}, False, "branch is required"),
        ("/x", {**ARGS, "grants": ["x"]}, False, "grants"),
        (None, ARGS, False, "no recorded directory"),
        ("/x", ARGS, True, "--fake"),
    ],
)
def test_no_git_runs_for_a_request_that_cannot_launch(
    monkeypatch: pytest.MonkeyPatch, cwd: str | None, args: dict[str, Any], fake: bool, said: str
) -> None:
    from pptmstr.app import _measure_request

    git, state = _Git(monkeypatch), _state(fake)
    resolved = asyncio.run(_measure_request(state, "ask", cwd, args))
    assert isinstance(resolved, RequestHeld) and said in resolved.reason
    assert git.read == [] and not state.request_reads


def test_the_launch_plans_from_the_presss_read_and_runs_no_git(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Press, then launch: one read in all, and the base the row showed is the one
    launched. An operator's edited branch is planned from the same read.
    """
    from pptmstr import app
    from pptmstr.app import _measure_request

    git, state = _Git(monkeypatch), _state()
    state.pool = object()
    handed: list[Any] = []

    async def go(state: Any, spec: Any, shape: Any, origin: str) -> Any:
        handed.append(spec)
        return app.LaunchStarted("new-session")

    monkeypatch.setattr(app, "_go", go)
    asyncio.run(_measure_request(state, "ask", str(tmp_path), ARGS, confirmed=True))
    read = state.request_reads["ask"]
    request = Request(
        id="ask",
        requester=Requester(ROOT, Policy.STRICT, False, str(tmp_path)),
        asked=Asked(branch="feat-edited", task="t\nu", reason="r"),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=True),
        asked_args=dict(ARGS),
        at=2.0,
    )
    outcome = asyncio.run(launch_as_released(state, request))

    assert outcome == Launched("new-session", PLAN.path, PLAN.branch, PLAN.base)
    assert git.read == [str(tmp_path)]
    assert git.planned[-1] == (read, "feat-edited")
    assert "ask" not in state.request_reads
    (spec,) = handed
    assert spec.worktree == PLAN


@pytest.mark.parametrize("cwd", ["unread", "other"])
def test_a_launch_with_no_parked_read_of_its_checkout_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cwd: str
) -> None:
    from pptmstr import app
    from pptmstr.ui import launcher

    git, state = _Git(monkeypatch), _state()
    state.pool = object()

    async def go(*_: Any) -> Any:
        raise AssertionError("launched")

    monkeypatch.setattr(app, "_go", go)
    if cwd == "other":
        state.request_reads["ask"] = launcher.CheckoutRead("/elsewhere", worktree.NotARepository())
    request = Request(
        id="ask",
        requester=Requester(ROOT, Policy.STRICT, False, str(tmp_path)),
        asked=Asked(branch="feat-x", task="t\nu", reason="r"),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args=dict(ARGS),
        at=2.0,
    )
    outcome = asyncio.run(launch_as_released(state, request))
    assert isinstance(outcome, launchrequest.Refused)
    assert "no checkout is read after the approve" in outcome.reason
    assert git.read == []


def test_every_session_the_shell_launches_is_wired_to_measure_its_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.app import _launch
    from pptmstr.model import LaunchSpec
    from pptmstr.pool import SessionPool

    bridge = Bridge()
    bridge.start()
    try:
        state = _state()
        state.bridge = bridge
        state.pool = SessionPool(bridge, cap=0)
        _launch(state, LaunchSpec(task="lead", model="m", cwd="/tmp"))
        deadline = time.monotonic() + 5.0
        while not state.pool.sessions and time.monotonic() < deadline:
            time.sleep(0.01)
        (session,) = state.pool.sessions.values()
        assert session.measure_request is not None
    finally:
        bridge.stop()


# --- the gate's park (driver.AgentSession._park) ------------------------------


def _real_park(
    session: AgentSession, bridge: Bridge, tool: str, args: dict[str, Any]
) -> PendingApproval:
    bridge.submit(session._park(tool, args, "tu-1", session.node_id))
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        requested = [i for i in bridge.drain() if isinstance(i, ApprovalRequested)]
        if requested:
            return requested[0].pending
        time.sleep(0.005)
    raise AssertionError("the park emitted nothing")


def test_the_park_holds_the_resolution_on_the_row_for_a_request_only() -> None:
    bridge = Bridge()
    bridge.start()
    try:
        asked: list[tuple[str, str | None, dict[str, Any]]] = []

        async def measure(pid: str, cwd: str | None, args: Any, node: Any, confirmed: bool) -> Any:
            asked.append((pid, cwd, dict(args)))
            return PLAN

        session = AgentSession(bridge, task="lead", cwd="/w")
        session.measure_request = measure
        pending = _real_park(session, bridge, REQUEST_TOOL, dict(ARGS))
        assert pending.resolved == PLAN
        assert asked == [(pending.id, "/w", ARGS)]

        other = AgentSession(bridge, task="lead", cwd="/w")
        other.measure_request = measure
        assert _real_park(other, bridge, "Bash", {"command": "ls"}).resolved is None
        assert len(asked) == 1
    finally:
        bridge.stop()


def test_a_measurement_that_raises_parks_the_request_held() -> None:
    bridge = Bridge()
    bridge.start()
    try:

        async def measure(pid: str, cwd: str | None, args: Any, node: Any, confirmed: bool) -> Any:
            raise OSError("boom")

        session = AgentSession(bridge, task="lead", cwd="/w")
        session.measure_request = measure
        pending = _real_park(session, bridge, REQUEST_TOOL, dict(ARGS))
        assert isinstance(pending.resolved, RequestHeld) and "boom" in pending.resolved.reason
    finally:
        bridge.stop()
