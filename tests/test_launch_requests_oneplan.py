"""
``request_session``: one plan of the new worktree, made by the shell at release
(``app._plan_requested``), recorded in ``request.json`` and handed to the
launch, which makes it and plans nothing itself.

The must-not-break: the path, branch and repository recorded for a request are
exactly those its launch used, so the orphan rule (``launchrequestfile.
launched_nothing``) never frees a slot by looking in the wrong repository. Git is
stood in for: the park's read is seeded and ``make_worktree`` records what it
was handed.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from pptmstr import bus, launchrequest, launchrequestfile, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Planned, Refused, Request
from pptmstr.model import HoldKind, NewWorktree, RequestHeld
from pptmstr.ui import launcher
from tests.test_launch_requests import (
    ASKED_ARGS,
    PLAN,
    ROOT,
    AnsweringBridge,
    _app,
    _released,
    _request,
)
from tests.test_launch_requests_untrusted import _new_task_spec, _requested_spec, _started

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


@dataclass
class _Shell:
    """A requester wired to the real shell, as ``app._start_launch`` wires one."""

    state: Any
    cwd: str | None
    policy: Policy = Policy.PERMISSIVE
    contained: bool = False
    subagent_cap: int = 4
    request_refusal: str | None = None
    plan_requested: Any = None
    launch_requested: Any = None

    def __post_init__(self) -> None:
        from pptmstr import app

        self.plan_requested = functools.partial(app._plan_requested, self.state)
        self.launch_requested = functools.partial(app._launch_from_request, self.state)


@dataclass
class _Make:
    """``launcher.make_worktree`` stood in for: what it was handed, made."""

    made: list[NewWorktree] = field(default_factory=list)

    def __call__(self, plan: NewWorktree) -> None:
        self.made.append(plan)


def _drifting(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """
    A ``plan_worktree`` whose path and repository change on every call, as a
    rule changed between two computations would: any second plan differs.
    """
    calls: list[str] = []

    def plan(read: Any, branch: str, unfinished: Any = None) -> NewWorktree:
        calls.append(branch)
        n = len(calls)
        return replace(
            PLAN,
            run_in=f"/repo-{n}",
            main_root=f"/repo-{n}",
            branch=branch,
            path=f"/home/me/.pptmstr/worktrees/repo-{n}/{branch}",
        )

    monkeypatch.setattr(launcher, "plan_worktree", plan)
    return calls


def _parked_read(state: Any, request_id: str, cwd: str) -> None:
    """The checkout read the park took (``app._measure_request``), stood in for."""
    state.request_reads[request_id] = launcher.CheckoutRead(cwd, worktree.NotARepository())


def _release(bridge: Bridge, shell: _Shell, **over: Any) -> str:
    args = _released(links=[], **over)
    return bridge.submit(bus.request_session(shell, AnsweringBridge(), ROOT, args)).result(  # type: ignore[arg-type]
        timeout=5.0
    )


def _recorded_plan(request_id: str = "sess-req-toolu_01") -> dict[str, Any] | None:
    directory = launchrequestfile.request_dir(ROOT[0], request_id)
    if directory is None or not (directory / launchrequestfile.REQUEST_NAME).exists():
        return None
    doc = json.loads((directory / launchrequestfile.REQUEST_NAME).read_text())
    planned = doc["planned"]
    assert isinstance(planned, dict)
    return planned


# -- one plan, recorded and made ----------------------------------------------------------


@pytest.mark.parametrize("edited", [None, "feat-edited"])
def test_what_request_json_records_is_what_make_worktree_received(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, edited: str | None
) -> None:
    """
    Through the real handler and the real shell: the plan is made once, at
    release, for the branch as released, and the launch makes that one. A rule
    that answers differently on a second call cannot part the record from the
    launch, because there is no second call.
    """
    calls = _drifting(monkeypatch)
    make = _Make()
    monkeypatch.setattr(launcher, "make_worktree", make)
    state = _app(bridge)
    shell = _Shell(state, str(tmp_path))
    _parked_read(state, "sess-req-toolu_01", str(tmp_path))

    said = _release(bridge, shell, **({"branch": edited} if edited else {}))

    branch = edited or ASKED_ARGS["branch"]
    assert calls == [branch]
    (made,) = make.made
    assert "session was started" in said and made.path in said
    assert _recorded_plan() == {
        "run_in": made.run_in,
        "main_root": made.main_root,
        "branch": made.branch,
        "path": made.path,
    }
    assert made.branch == branch
    assert state.request_plans == {} and state.request_reads == {}


def test_a_request_with_no_park_reading_is_refused_and_recorded_nowhere(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _drifting(monkeypatch)
    make = _Make()
    monkeypatch.setattr(launcher, "make_worktree", make)
    state = _app(bridge)

    said = _release(bridge, _Shell(state, str(tmp_path)))

    assert said.startswith("No session was started: there is no reading of your checkout")
    assert calls == [] and make.made == []
    assert _recorded_plan() is None
    assert state.request_plans == {}


def test_a_reading_of_another_directory_is_no_reading(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _drifting(monkeypatch)
    state = _app(bridge)
    _parked_read(state, "sess-req-toolu_01", "/elsewhere")

    said = _release(bridge, _Shell(state, str(tmp_path)))

    assert "the reading of your checkout is of /elsewhere and not of" in said
    assert calls == [] and _recorded_plan() is None


def test_a_plan_the_launcher_holds_is_refused_in_its_words_and_recorded_nowhere(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        launcher,
        "plan_worktree",
        lambda read, branch, unfinished: launcher.WorktreeHeld("taken", HoldKind.IN_USE),
    )
    state = _app(bridge)
    _parked_read(state, "sess-req-toolu_01", str(tmp_path))

    said = _release(bridge, _Shell(state, str(tmp_path)))

    assert said == "No session was started: no worktree can be made from your checkout: taken"
    assert _recorded_plan() is None


# -- the launch makes the recorded plan or nothing ---------------------------------------


@pytest.mark.parametrize("recorded", ["other", "none", "unplanned"])
def test_a_launch_whose_plan_is_not_the_recorded_one_makes_nothing(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, recorded: str
) -> None:
    """
    Fail closed: a request naming another plan than the shell kept for it, or
    none, or one the shell never planned, starts nothing, and the kept plan is
    taken all the same so no later launch can use it.
    """
    from pptmstr import app

    make = _Make()
    monkeypatch.setattr(launcher, "make_worktree", make)
    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    state = _app(bridge)
    base = _request()
    request = replace(
        base,
        requester=replace(base.requester, cwd=str(tmp_path)),
    )
    _parked_read(state, request.id, str(tmp_path))
    planned = app._plan_requested(state, request.id, str(tmp_path), request.asked.branch)
    assert planned == Planned.of(PLAN)
    if recorded == "unplanned":
        state.request_plans.clear()
    match recorded:
        case "other":
            handed = replace(request, planned=replace(Planned.of(PLAN), run_in="/somewhere-else"))
        case "none":
            handed = replace(request, planned=None)
        case _:
            handed = replace(request, planned=Planned.of(PLAN))

    outcome = bridge.submit(app._launch_from_request(state, handed)).result(timeout=5.0)

    assert outcome == Refused(
        "the worktree this request records is not the one planned for its launch"
    )
    assert make.made == []
    assert state.request_plans == {} and state.request_reads == {}
    assert not state.pool.sessions


def test_a_refusal_before_the_plan_is_made_leaves_no_plan_behind(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The shell's own refusals (here a model it does not offer) take the plan too."""
    from pptmstr import app

    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    state = _app(bridge)
    base = _request()
    request: Request = replace(
        base,
        requester=replace(base.requester, cwd=str(tmp_path)),
        asked=replace(base.asked, model="no-such-model"),
    )
    _parked_read(state, request.id, str(tmp_path))
    planned = app._plan_requested(state, request.id, str(tmp_path), request.asked.branch)
    assert isinstance(planned, Planned)

    outcome = bridge.submit(
        app._launch_from_request(state, replace(request, planned=planned))
    ).result(timeout=5.0)

    assert isinstance(outcome, Refused) and "not one offered" in outcome.reason
    assert state.request_plans == {} and state.request_reads == {}


# -- the wiring -------------------------------------------------------------------------------


def test_a_session_that_may_request_is_given_the_shells_plan(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr import app

    session, _ = _started(bridge, _new_task_spec(), "launch", monkeypatch)
    assert session.plan_requested is not None
    assert session.plan_requested.func is app._plan_requested
    requested, _ = _started(bridge, _requested_spec(), "requested session", monkeypatch)
    assert requested.plan_requested is None and requested.launch_requested is None


def test_a_shell_that_plans_nothing_starts_nothing(tmp_path: Path) -> None:
    """A ``Team`` with a launch and no plan: refused before anything is recorded."""

    @dataclass
    class _Unplanned:
        cwd: str | None
        policy: Policy = Policy.PERMISSIVE
        contained: bool = False
        subagent_cap: int = 4
        request_refusal: str | None = None
        plan_requested: None = None

        @property
        def launch_requested(self) -> Any:
            async def launch(request: Request) -> launchrequest.Outcome:
                raise AssertionError("launched")

            return launch

    import asyncio

    said = asyncio.run(
        bus.request_session(_Unplanned(str(tmp_path)), AnsweringBridge(), ROOT, _released())  # type: ignore[arg-type]
    )
    assert said == "No session was started. This window plans no worktree for a request."
    assert _recorded_plan() is None


# -- the park's hold says it once -------------------------------------------------------------


def test_a_checkout_git_cannot_classify_is_held_with_one_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    ``plan_worktree`` opens an ``Unclassified`` hold with "no worktree can be
    made from this directory"; the request's hold says "from your checkout"
    instead, and once.
    """
    import asyncio

    from pptmstr import app
    from pptmstr.app import AppState
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    reason = "your checkout's git configuration includes a file (x)"
    monkeypatch.setattr(
        launcher,
        "read_checkout",
        lambda directory: launcher.CheckoutRead(directory, worktree.Unclassified(reason)),
    )
    state = AppState(store=Store(), bridge=None, settings=Settings())  # type: ignore[arg-type]

    held = asyncio.run(app._measure_request(state, "ask", str(tmp_path), ASKED_ARGS))

    assert held == RequestHeld(
        f"no worktree can be made from your checkout: {reason}", HoldKind.NO_CHECKOUT
    )
    assert isinstance(held, RequestHeld)
    assert held.reason.count("no worktree can be made") == 1
    # The same words at release, from the same rule.
    state.request_reads["ask"] = launcher.CheckoutRead(str(tmp_path), worktree.Unclassified(reason))
    planned = app._plan_requested(state, "ask", str(tmp_path), "feat-x")
    assert planned == held.reason


def test_new_tasks_wording_is_unchanged() -> None:
    held = launcher.plan_worktree(
        launcher.CheckoutRead("/d", worktree.Unclassified("odd")), "feat-x"
    )
    assert held == launcher.WorktreeHeld(
        "no worktree can be made from this directory: odd", HoldKind.NO_CHECKOUT
    )


def test_any_other_hold_is_said_from_your_checkout_once() -> None:
    from pptmstr import app

    said = app._no_worktree(
        launcher.WorktreeHeld("the checkout's HEAD is not a commit", HoldKind.NO_CHECKOUT)
    )
    assert said == "no worktree can be made from your checkout: the checkout's HEAD is not a commit"
