"""
A launch from a request is told apart by ``LaunchSpec.from_request``, which
``launchrequest.spec_for`` sets, and never by the origin ``_start_launch`` logs
it under. The field keeps requests one deep: a session a request started has no
callback to start another, and its own requests are refused at the gate in their
own words. It does not change how the worktree is made: that is New Task's, with
no untrusted git.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from pptmstr import launchrequest, templates, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Asked, Requester
from pptmstr.model import LaunchSpec, NewWorktree
from pptmstr.ui import launcher

PLAN = NewWorktree(
    run_in="/repo",
    main_root="/repo",
    branch="feat-x",
    path="/home/me/.pptmstr/worktrees/repo/feat-x",
    base="0123456789abcdef0123456789abcdef01234567",
)

# The label ``_launch_from_request`` logs under, New Task's, and one nobody
# uses yet: none of them may decide which git runs.
ORIGINS = ["requested session", "launch", "some later caller"]

ASKED = {"branch": "feat-y", "task": "Build Y.\nAll it needs.", "reason": "r"}


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def _app(bridge: Bridge, settings: Any = None) -> Any:
    from pptmstr.app import AppState
    from pptmstr.pool import SessionPool
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    state = AppState(store=Store(), bridge=bridge, settings=settings or Settings())
    state.pool = SessionPool(bridge, cap=0)
    return state


def _requested_spec() -> LaunchSpec:
    """What ``_launch_from_request`` hands ``_go`` for an uncontained requester."""
    requester = Requester(("sess-requester", None), Policy.PERMISSIVE, False, "/repo")
    asked = Asked(branch="feat-x", task="t\nu", reason="r", policy=Policy.PERMISSIVE)
    return launchrequest.spec_for(
        asked, requester, PLAN, model="m", session_base=None, containment="{}"
    )


def _new_task_spec() -> LaunchSpec:
    return LaunchSpec(task="t", model="m", cwd=PLAN.path, worktree=PLAN)


def _started(
    bridge: Bridge,
    spec: LaunchSpec,
    origin: str,
    monkeypatch: pytest.MonkeyPatch,
    settings: Any = None,
) -> tuple[Any, list[bool]]:
    """
    ``_go`` with ``make_worktree`` stood in for, returning the session it
    started and whether each worktree was made under ``worktree.untrusted``.
    """
    from pptmstr import app

    seen: list[bool] = []
    monkeypatch.setattr(
        launcher, "make_worktree", lambda plan: seen.append(worktree._UNTRUSTED.get())
    )
    state = _app(bridge, settings)
    outcome = bridge.submit(app._go(state, spec, templates.SOLO, origin)).result(timeout=5.0)
    assert isinstance(outcome, app.LaunchStarted), outcome
    return state.ran[outcome.session_id], seen


def test_only_spec_for_sets_from_request() -> None:
    assert _requested_spec().from_request is True
    assert _new_task_spec().from_request is False
    assert LaunchSpec(task="t", model="m").from_request is False


@pytest.mark.parametrize("origin", ORIGINS)
def test_a_request_built_spec_makes_its_worktree_as_new_task_does_under_any_origin(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    _, seen = _started(bridge, _requested_spec(), origin, monkeypatch)
    assert seen == [False]
    assert worktree._UNTRUSTED.get() is False


@pytest.mark.parametrize("origin", ORIGINS)
def test_a_new_task_spec_does_not_take_the_untrusted_path_under_any_origin(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    _, seen = _started(bridge, _new_task_spec(), origin, monkeypatch)
    assert seen == [False]


@pytest.mark.parametrize("origin", ORIGINS)
def test_the_worktree_maker_is_chosen_by_from_request_under_any_origin(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    from pptmstr import app

    requested, new_task = _requested_spec(), _new_task_spec()
    chosen = app._worktree_maker(requested)
    assert isinstance(chosen, functools.partial) and chosen.func is app._make_requested
    assert app._worktree_maker(new_task) is launcher.make_worktree

    # and ``_go`` makes each spec's worktree with that maker, whatever it logs the launch as
    made: list[str] = []
    monkeypatch.setattr(launcher, "make_worktree", lambda plan: made.append("new task"))
    monkeypatch.setattr(
        app, "_make_requested", lambda plan, past_unread=False: made.append("request")
    )
    state = _app(bridge)
    for spec, maker in ((requested, "request"), (new_task, "new task")):
        outcome = bridge.submit(app._go(state, spec, templates.SOLO, origin)).result(timeout=5.0)
        assert isinstance(outcome, app.LaunchStarted), outcome
        assert made == [maker]
        made.clear()


def _gated(bridge: Bridge, session: Any) -> str:
    """
    A ``request_session`` call through ``session``'s gate; it must be refused
    without parking, and the refusal's words are returned.
    """
    call = {
        "hook_event_name": "PreToolUse",
        "tool_name": launchrequest.QUALIFIED,
        "tool_input": dict(ASKED),
        "tool_use_id": "tu-1",
        "session_id": "s",
        "transcript_path": "/tmp/t.jsonl",
        "cwd": "/tmp",
    }
    out = bridge.submit(session._pre_tool_use(call, None, {})).result(timeout=5.0)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert bridge.parked_count == 0
    said: str = out["hookSpecificOutput"]["permissionDecisionReason"]
    return said


def test_a_requested_sessions_request_is_refused_at_the_gate_without_parking(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Attended and under a rung that parks a request, so only the session's
    origin refuses it. No callback either, so nothing is measured or started.
    """
    from pptmstr.app import REQUEST_ORIGIN

    session, _ = _started(bridge, _requested_spec(), REQUEST_ORIGIN, monkeypatch)
    assert session.interactive and session.policy is Policy.PERMISSIVE
    assert session.launch_requested is None and session.measure_request is None
    assert session.request_refusal == launchrequest.FROM_A_REQUESTED_SESSION
    assert launchrequest.FROM_A_REQUESTED_SESSION in _gated(bridge, session)


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("interactive", [True, False])
def test_the_refusal_is_in_its_own_words_whatever_else_would_refuse(
    bridge: Bridge, policy: Policy, interactive: bool
) -> None:
    """Ahead of the unattended and headless refusals, which say to use the result."""
    from pptmstr.driver import AgentSession

    session = AgentSession(bridge, "t", policy=policy, interactive=interactive, containment="{}")
    session.request_refusal = launchrequest.FROM_A_REQUESTED_SESSION
    said = _gated(bridge, session)
    assert launchrequest.FROM_A_REQUESTED_SESSION in said
    assert "Say in your result" not in said


@dataclass
class _Refusing:
    """A session a request started, as much of it as the handler reads."""

    policy: Policy = Policy.PERMISSIVE
    contained: bool = False
    cwd: str | None = "/repo"
    subagent_cap: int = 4
    launch_requested: None = None
    request_refusal: str | None = launchrequest.FROM_A_REQUESTED_SESSION


def test_the_handler_says_the_same_words_for_a_call_that_reaches_it() -> None:
    from pptmstr import bus

    args = {
        **ASKED,
        launchrequest.SEEN_AT_KEY: 1_700_000_000.0,
        launchrequest.REQUEST_KEY: "sess-req-toolu_01",
    }
    said = asyncio.run(
        bus.request_session(_Refusing(), None, ("sess-requested", None), args)  # type: ignore[arg-type]
    )
    assert said == f"No session was started. {launchrequest.FROM_A_REQUESTED_SESSION}"


def test_the_words_say_what_the_requested_session_can_do_instead() -> None:
    words = launchrequest.FROM_A_REQUESTED_SESSION
    assert "started from a request cannot request another" in words
    assert "Ask the session that requested you" in words
    # Not every requested session is linked to its requester.
    assert "if you have one" in words


def test_a_session_is_given_the_request_cap_the_setting_holds_when_it_launches(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr.settings import Settings

    session, _ = _started(bridge, _new_task_spec(), "launch", monkeypatch)
    assert session.request_cap == 0
    session, _ = _started(bridge, _new_task_spec(), "launch", monkeypatch, Settings(request_cap=5))
    assert session.request_cap == 5


@pytest.mark.parametrize("origin", ORIGINS)
def test_a_new_task_session_can_request_under_any_origin(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    from pptmstr import app

    session, _ = _started(bridge, _new_task_spec(), origin, monkeypatch)
    assert session.launch_requested is not None
    assert session.launch_requested.func is app._launch_from_request
    assert session.measure_request.func is app._measure_request
    assert session.request_refusal is None
    # Attended and under a rung that parks it: the gate lets its request park.
    assert session._no_reviewer_reason(launchrequest.QUALIFIED) is None
