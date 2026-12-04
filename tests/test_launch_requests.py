"""
``request_session``, slice 1 (planning/2026-11-24-a-lead-proposes-a-session.md,
S3-S10): the record and its refusals (``launchrequest``), the handler with a
fake shell (``bus.request_session``), the files (``launchrequestfile``), and the
shell's launch (``app._launch_from_request``) on a real pool that starts nothing.

The must-not-break: no session starts from a request but by the operator's
single approve on its row, none is sandboxed other than as its level is
(``requires_containment``), and none gets a grant. The gate's half is in
tests/test_gate.py and the batch forms' in tests/test_review.py.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from pptmstr import bus, launchrequest, launchrequestfile, sessionfile, templates
from pptmstr.bridge import Bridge
from pptmstr.effects import BoardDelivered
from pptmstr.gate import tools as gate_tools
from pptmstr.gate.policy import Policy
from pptmstr.intents import BoardRead
from pptmstr.launchrequest import (
    ASKED_KEY,
    REQUEST_KEY,
    SEEN_AT_KEY,
    Asked,
    Held,
    Launched,
    Refused,
    Request,
    Requester,
)
from pptmstr.model import HoldKind, NewWorktree, NodeId, Snapshot
from pptmstr.store import Store

ROOT: NodeId = ("sess-requester", None)
WORKER: NodeId = ("sess-requester", "agent-w")
CONTAINMENT = '{"sandbox": "the blob"}'

ASKED_ARGS = {
    "branch": "feat-x",
    "task": "Build X.\nEverything it needs to know.",
    "reason": "independent work",
}

PLAN = NewWorktree(
    run_in="/repo",
    main_root="/repo",
    branch="feat-x",
    path="/home/me/.pptmstr/worktrees/repo/feat-x",
    base="0123456789abcdef0123456789abcdef01234567",
)


def clear_park_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The two questions the park asks of a planned worktree (``app._park_holds``): the
    branch and the path are free, and the checkout has no uncommitted changes. For a
    test whose plan is stood in for and names a repository that is not on the disk.
    """
    from pptmstr import worktree

    monkeypatch.setattr(worktree, "preflight", lambda placement, base: worktree.Cleared(base))
    monkeypatch.setattr(worktree, "uncommitted", lambda directory, **kw: False)


def _planned_like_plan(
    request_id: str,
    cwd: str | None,
    branch: str,
    base: str | None = None,
    checkout: str | None = None,
) -> launchrequest.Planned:
    """Where PLAN's rule places ``branch``, as ``_Requesting``'s shell plans it."""
    return launchrequest.Planned(
        PLAN.run_in, PLAN.main_root, branch, f"{PLAN.path.rsplit('/', 1)[0]}/{branch}"
    )


def _released(**over: Any) -> dict[str, Any]:
    """A call as the gate releases it after the operator's single approve."""
    return {
        **ASKED_ARGS,
        bus.FROM_KEY: [ROOT[0], ROOT[1]],
        bus.EDITED_KEY: False,
        bus.CALLED_AT_KEY: 1.0,
        SEEN_AT_KEY: 1_700_000_000.0,
        REQUEST_KEY: "sess-req-toolu_01",
        ASKED_KEY: dict(ASKED_ARGS),
        **over,
    }


# -- the names ---------------------------------------------------------------------


def test_the_gate_the_bus_and_the_record_spell_one_name() -> None:
    """``gate.tools`` spells the name rather than importing it; this holds the three."""
    assert gate_tools.SESSION_REQUEST_TOOL == launchrequest.QUALIFIED
    assert launchrequest.QUALIFIED == bus.qualified(launchrequest.TOOL_NAME)
    assert bus.SESSION_TOOLS == {launchrequest.QUALIFIED}
    assert launchrequest.QUALIFIED in bus.offered_tools(False)
    assert launchrequest.QUALIFIED in bus.offered_tools(True, granted=True)


def test_a_restricted_worker_is_not_offered_the_tool() -> None:
    """Kept out of ``BUS_TOOLS``, which is what a restricted role is given."""
    assert launchrequest.QUALIFIED not in bus.BUS_TOOLS
    assert launchrequest.QUALIFIED not in templates.BUS_TOOL_NAMES
    role = templates.Role("dev", "d", "p", tools=("Read",))
    assert launchrequest.QUALIFIED not in (role.tool_list(contained=True, granted=True) or [])


# -- the arguments ------------------------------------------------------------------


def test_a_whole_request_reads_with_its_defaults() -> None:
    asked = launchrequest.stated(ASKED_ARGS)
    assert asked == Asked(
        branch="feat-x", task="Build X.\nEverything it needs to know.", reason="independent work"
    )
    assert asked.policy is Policy.STRICT


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"branch": ""}, "branch is required"),
        ({"branch": "two words"}, "one name with no spaces"),
        ({"task": "one line only"}, "task is one line"),
        ({"task": "  "}, "task is required"),
        ({"reason": ""}, "reason is required"),
        ({"template": "no-such-team"}, "is not one this window has"),
        ({"effort": "huge"}, "effort must be one of"),
        ({"policy": "reckless"}, "policy must be one of"),
        ({"model": 5}, "model must be text"),
        ({"grants": ["gh pr view"]}, "grants are typed by the operator in New Task"),
        ({"containment": None}, "containment follows from the requester"),
        ({"cwd": "/etc"}, "never in a named directory"),
        ({"whatever": 1}, "whatever: not an argument of this tool"),
    ],
)
def test_a_request_that_is_not_whole_is_refused_with_why(
    change: dict[str, object], said: str
) -> None:
    refused = launchrequest.stated({**ASKED_ARGS, **change})
    assert isinstance(refused, str)
    assert said in refused


def test_the_gate_stamps_are_not_arguments_to_refuse() -> None:
    assert isinstance(launchrequest.stated(_released()), Asked)


# -- the ceilings (S7) --------------------------------------------------------------


@pytest.mark.parametrize("mine", list(Policy))
@pytest.mark.parametrize("asked", list(Policy))
def test_the_rung_refuses_only_an_autonomous_requester(mine: Policy, asked: Policy) -> None:
    """
    Any rung may be asked for, and its sandbox is the rung's alone (S19,
    tests/test_launch_requests_ceiling.py).
    """
    requester = Requester(ROOT, mine, contained=False, cwd="/repo")
    refused = launchrequest.ceiling_refusal(
        requester, Asked(branch="b", task="t\nu", reason="r", policy=asked)
    )
    assert (refused is not None) is (mine is Policy.AUTONOMOUS)


def test_the_ladder_is_ordered_as_policy_says() -> None:
    order = sorted(Policy, key=launchrequest.rung)
    assert order == [Policy.STRICT, Policy.PERMISSIVE, Policy.AUTONOMOUS]


def test_a_sub_agent_and_a_session_with_no_directory_are_refused() -> None:
    asked = Asked(branch="b", task="t\nu", reason="r")
    worker = launchrequest.ceiling_refusal(Requester(WORKER, Policy.STRICT, False, "/r"), asked)
    assert worker is not None and "only the root" in worker
    nowhere = launchrequest.ceiling_refusal(Requester(ROOT, Policy.STRICT, False, None), asked)
    assert nowhere is not None and "no recorded directory" in nowhere


@pytest.mark.parametrize("requester_contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_the_spec_has_no_grants_and_the_rungs_containment(
    requester_contained: bool, policy: Policy
) -> None:
    """
    S7's and S19's pins: ``grants`` is always empty, and the session is
    contained exactly when its rung needs it -- whatever the request said and
    whatever the requester's containment.
    """
    requester = Requester(ROOT, Policy.AUTONOMOUS, requester_contained, "/repo")
    asked = Asked(branch="feat-x", task="t\nu", reason="r", policy=policy)
    spec = launchrequest.spec_for(
        asked, requester, PLAN, model="m", session_base="/b", containment=CONTAINMENT
    )
    assert spec.grants == ()
    must = policy is Policy.AUTONOMOUS
    assert spec.containment == (CONTAINMENT if must else None)
    assert spec.policy is policy
    assert spec.cwd == PLAN.path and spec.worktree == PLAN
    assert spec.task == asked.task and spec.brief is None and spec.links == ()


# -- the handler, with a fake shell -------------------------------------------------


@dataclass
class _Requesting:
    """As much of a session as ``request_session`` reads, and a shell that records."""

    policy: Policy = Policy.PERMISSIVE
    contained: bool = False
    cwd: str | None = "/repo"
    subagent_cap: int = 4
    outcome: launchrequest.Outcome = field(
        default_factory=lambda: Launched("sess-new", PLAN.path, PLAN.branch, PLAN.base)
    )
    asked: list[Request] = field(default_factory=list)
    wired: bool = True
    request_refusal: str | None = None
    # The shell's plan of the worktree (``Team.plan_requested``); by default
    # PLAN's place for the branch released.
    planner: (
        Callable[[str, str | None, str, str | None, str | None], launchrequest.Planned | str] | None
    ) = None

    @property
    def plan_requested(self) -> Any:
        if not self.wired:
            return None
        return self.planner or _planned_like_plan

    @property
    def launch_requested(self) -> Any:
        if not self.wired:
            return None

        async def launch(request: Request) -> launchrequest.Outcome:
            self.asked.append(request)
            return self.outcome

        return launch


def _running_requester() -> Snapshot:
    """A store holding the requester's root, spawned and thinking."""
    from pptmstr.intents import AgentSpawned, StateChanged
    from pptmstr.model import AgentState

    store = Store()
    store.apply(
        AgentSpawned(node_id=ROOT, parent=None, task="t", model="m", started_at=0.0), now=1.0
    )
    store.apply(StateChanged(ROOT, AgentState.THINKING), now=1.0)
    return store.snapshot()


class AnsweringBridge:
    """
    As much of a ``Bridge`` as the handler uses, standing in for the frame: a
    board read is answered at once with ``snapshot``, which the count and the
    links read. Left out, it holds the requester's root, running, as a window
    holds every session that can call the tool.
    """

    def __init__(self, snapshot: Snapshot | None = None) -> None:
        self.snapshot = snapshot if snapshot is not None else _running_requester()
        self._asked: dict[str, asyncio.Future[Any]] = {}

    def ask(self, request_id: str, on_abandon: object) -> asyncio.Future[Any]:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._asked[request_id] = future
        return future

    def emit(self, intent: object) -> None:
        if isinstance(intent, BoardRead):
            self._asked.pop(intent.request_id).set_result(
                BoardDelivered(request_id=intent.request_id, tasks=(), snapshot=self.snapshot)
            )


def _call(
    session: _Requesting,
    args: dict[str, Any],
    node: NodeId = ROOT,
    bridge: AnsweringBridge | None = None,
) -> str:
    answering = bridge if bridge is not None else AnsweringBridge()
    return asyncio.run(bus.request_session(session, answering, node, args))  # type: ignore[arg-type]


def _record(name: str, request_id: str = "sess-req-toolu_01") -> dict[str, Any] | None:
    directory = launchrequestfile.request_dir(ROOT[0], request_id)
    assert directory is not None
    path = directory / name
    return json.loads(path.read_text()) if path.exists() else None


def test_an_approved_request_starts_once_and_is_recorded() -> None:
    session = _Requesting()
    said = _call(session, _released())

    assert len(session.asked) == 1
    assert "session sess-new" in said and PLAN.path in said
    request = _record(launchrequestfile.REQUEST_NAME)
    assert request is not None
    assert request["requester"] == [ROOT[0], None]
    assert request["asked"] == ASKED_ARGS
    assert request["approval"] == {
        "by": "operator",
        "seen_at": 1_700_000_000.0,
        "edited": False,
        "released": ASKED_ARGS,
    }
    outcome = _record(launchrequestfile.OUTCOME_NAME)
    assert outcome is not None and outcome["kind"] == "launched"
    assert outcome["session_id"] == "sess-new" and outcome["base"] == PLAN.base

    again = _call(session, _released())
    assert len(session.asked) == 1
    assert "released once already" in again


@pytest.mark.parametrize(
    "seen",
    [None, "1700000000", True, [1.0]],
)
def test_a_release_without_the_gates_seen_instant_starts_nothing(seen: object) -> None:
    """
    S4's last line: the handler is handed whatever the release carried, and a
    model-written stamp is what reaches it if the gate's overwrite were ever
    skipped. Only a number the gate wrote passes, and the shell is never asked.
    """
    session = _Requesting()
    said = _call(session, _released(**{SEEN_AT_KEY: seen}))
    assert session.asked == []
    assert said == f"No session was started. {launchrequest.UNSEEN}"
    assert _record(launchrequestfile.REQUEST_NAME) is None


def test_a_model_written_seen_instant_does_not_survive_the_gate() -> None:
    """
    The forgery through the real stamp: the model puts a seen instant and a
    request id in its own arguments, the call is released by anything but the
    single approve (here the stamp with no ``seen_at``), and the handler refuses.
    """
    from pptmstr.driver import AgentSession

    forged = {**ASKED_ARGS, SEEN_AT_KEY: 1_700_000_000.0, REQUEST_KEY: "sess-forged"}
    stamped = AgentSession(Bridge(), "t")._stamp_bus_call(launchrequest.QUALIFIED, forged, ROOT)
    assert stamped is not None
    session = _Requesting()
    said = _call(session, dict(stamped))
    assert session.asked == []
    assert launchrequest.UNSEEN in said


@pytest.mark.parametrize(
    ("session", "args", "node", "said"),
    [
        (_Requesting(policy=Policy.AUTONOMOUS), {}, ROOT, "running unattended by choice"),
        # An operator's edit adding grants.
        (_Requesting(), {"grants": ["gh pr view *"]}, ROOT, "grants are typed"),
        (_Requesting(), {}, WORKER, "only the root"),
        (_Requesting(cwd=None), {}, ROOT, "no recorded directory"),
        (_Requesting(wired=False), {}, ROOT, "starts no session from a request"),
        (_Requesting(), {"task": "x" * bus.MAX_TEXT_CHARS + "\nmore"}, ROOT, "limit is"),
    ],
)
def test_every_refusal_is_decided_before_the_shell_is_asked(
    session: _Requesting, args: dict[str, Any], node: NodeId, said: str
) -> None:
    answer = _call(session, _released(**args), node)
    assert session.asked == []
    assert answer.startswith("No session was started.")
    assert said in answer
    assert _record(launchrequestfile.REQUEST_NAME) is None


def test_the_rung_is_read_from_the_live_session_at_release() -> None:
    """
    ``policy`` is the session's own property, read when the call is released:
    a session moved down after it asked is recorded where it is now. The rung
    it asked for is now above its own, which no longer sandboxes the session.
    """
    session = _Requesting(policy=Policy.PERMISSIVE)
    session.policy = Policy.STRICT
    _call(session, _released(policy="permissive"))
    (request,) = session.asked
    assert request.requester.policy is Policy.STRICT
    assert not launchrequest.contained(request.asked)


@pytest.mark.parametrize(
    ("outcome", "kind", "said"),
    [
        (Refused("the pool is shut"), "refused", "No session was started: the pool is shut"),
        (Held("uncommitted changes"), "held", "No session was started: uncommitted changes"),
    ],
)
def test_a_launch_that_started_nothing_is_said_and_recorded(
    outcome: launchrequest.Outcome, kind: str, said: str
) -> None:
    session = _Requesting(outcome=outcome)
    assert said in _call(session, _released())
    recorded = _record(launchrequestfile.OUTCOME_NAME)
    assert recorded is not None and recorded["kind"] == kind


def test_a_shell_that_raises_is_recorded_as_a_refusal() -> None:
    class _Raising(_Requesting):
        @property
        def launch_requested(self) -> Any:
            async def launch(request: Request) -> launchrequest.Outcome:
                raise RuntimeError("boom")

            return launch

    said = _call(_Raising(), _released())
    assert "RuntimeError: boom" in said
    recorded = _record(launchrequestfile.OUTCOME_NAME)
    assert recorded is not None and recorded["kind"] == "refused"


def test_an_edited_request_records_both_what_was_asked_and_what_was_released() -> None:
    session = _Requesting()
    _call(session, _released(**{"policy": "permissive", bus.EDITED_KEY: True}))
    request = _record(launchrequestfile.REQUEST_NAME)
    assert request is not None
    assert request["asked"] == ASKED_ARGS
    assert request["approval"]["edited"] is True
    assert request["approval"]["released"]["policy"] == "permissive"
    assert session.asked[0].asked.policy is Policy.PERMISSIVE


# -- the files ------------------------------------------------------------------------


def _request(request_id: str = "sess-req-toolu_01") -> Request:
    return Request(
        id=request_id,
        requester=Requester(ROOT, Policy.STRICT, False, "/repo"),
        asked=Asked(branch="b", task="t\nu", reason="r"),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=2.0,
    )


@pytest.mark.parametrize("request_id", ["", "..", "../x", "a/b", ".hidden", "x" * 200])
def test_a_request_id_that_could_leave_its_directory_names_none(request_id: str) -> None:
    assert launchrequestfile.request_dir(ROOT[0], request_id) is None
    written = launchrequestfile.write_request(_request(request_id))
    assert isinstance(written, launchrequestfile.Unwritten)


def test_no_outcome_is_recorded_for_a_request_that_was_not() -> None:
    ended = launchrequestfile.write_outcome(_request(), Refused("x"), 3.0)
    assert isinstance(ended, launchrequestfile.Unwritten)
    assert "no request.json" in ended.reason


def test_each_file_is_written_once() -> None:
    request = _request()
    assert isinstance(launchrequestfile.write_request(request), launchrequestfile.Written)
    again = launchrequestfile.write_request(request)
    assert again == launchrequestfile.Unwritten(launchrequestfile.ALREADY_RECORDED)
    assert isinstance(
        launchrequestfile.write_outcome(request, Refused("x"), 3.0), launchrequestfile.Written
    )
    assert launchrequestfile.write_outcome(request, Refused("y"), 4.0) == (
        launchrequestfile.Unwritten(launchrequestfile.ALREADY_RECORDED)
    )
    directory = launchrequestfile.request_dir(ROOT[0], request.id)
    assert directory is not None
    assert directory.parent.parent == sessionfile.session_dir(ROOT[0])
    assert json.loads((directory / "outcome.json").read_text())["reason"] == "x"


# -- the shell ------------------------------------------------------------------------


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def _app(bridge: Bridge) -> Any:
    """
    Enough application to run a launch through, as tests/test_launch_policy.py
    builds it: a pool at cap 0 registers and announces a session but starts no
    CLI.
    """
    from pptmstr.app import AppState
    from pptmstr.pool import SessionPool
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    state = AppState(store=Store(), bridge=bridge, settings=Settings())
    state.pool = SessionPool(bridge, cap=0)
    return state


def _parked(state: Any, request: Request, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The checkout read the park took (``app._measure_request``), stood in for,
    and git made to fail if the launch reads it again: it plans from this.
    """
    from pptmstr import worktree
    from pptmstr.ui import launcher

    def no_second_read(directory: str) -> Any:
        raise AssertionError(f"read {directory} again after the approve")

    monkeypatch.setattr(launcher, "read_checkout", no_second_read)
    assert request.requester.cwd is not None
    state.request_reads[request.id] = launcher.CheckoutRead(
        request.requester.cwd, worktree.NotARepository()
    )


async def launch_as_released(state: Any, request: Request) -> launchrequest.Outcome:
    """
    The shell's half of a release as ``bus.request_session`` drives it: the
    plan (``app._plan_requested``), refused in its words when there is none,
    then the launch handed the request recording that plan.
    """
    from pptmstr import app

    planned = app._plan_requested(state, request.id, request.requester.cwd, request.asked.branch)
    if isinstance(planned, str):
        return Refused(planned)
    return await app._launch_from_request(state, replace(request, planned=planned))


def _wait_for(pool: Any, count: int) -> list[Any]:
    deadline = time.monotonic() + 5.0
    while len(pool.sessions) < count and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(pool.sessions) >= count
    return list(pool.sessions.values())


def test_every_session_the_shell_launches_is_wired_to_start_its_requests(
    bridge: Bridge,
) -> None:
    """The callback's value is entirely in being set; this asserts it is."""
    from pptmstr.app import _launch
    from pptmstr.model import LaunchSpec

    state = _app(bridge)
    _launch(state, LaunchSpec(task="lead", model="m", cwd="/tmp"))
    (session,) = _wait_for(state.pool, 1)
    assert session.launch_requested is not None


def test_the_shell_starts_the_requested_session_and_answers_with_its_id(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    End to end through ``_start_launch`` with git stood in for: the worktree is
    planned from the requester's checkout, made, and the pool takes the session.
    The answer comes when the pool has it, carrying its id.
    """
    from pptmstr.ui import launcher

    made: list[NewWorktree] = []
    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(launcher, "make_worktree", lambda plan: made.append(plan))
    state = _app(bridge)
    request = Request(
        id="sess-req-toolu_01",
        requester=Requester(ROOT, Policy.PERMISSIVE, False, str(tmp_path)),
        asked=Asked(branch="feat-x", task="Build X.\nMore.", reason="r", policy=Policy.PERMISSIVE),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=2.0,
    )
    _parked(state, request, monkeypatch)

    outcome = bridge.submit(launch_as_released(state, request)).result(timeout=5.0)

    assert made == [PLAN]
    (started,) = _wait_for(state.pool, 1)
    assert outcome == Launched(started.session_id, PLAN.path, PLAN.branch, PLAN.base)
    assert started.task == "Build X.\nMore."
    assert started.grants == ()
    assert started.policy is Policy.PERMISSIVE
    assert started.containment is None
    assert started.cwd == PLAN.path


def test_a_contained_requesters_strict_session_reaches_the_launch_uncontained_and_ungranted(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    What ``_go`` is handed, so no CLI version is read: no grants (S7), and the
    rung's containment, not the requester's (S19).
    """
    from pptmstr import app
    from pptmstr.ui import launcher

    handed: list[Any] = []

    async def go(state: Any, spec: Any, shape: Any, origin: str) -> Any:
        handed.append(spec)
        return app.LaunchHeldOnChanges("dirty")

    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(app, "_go", go)
    request = Request(
        id="sess-req-toolu_02",
        requester=Requester(ROOT, Policy.STRICT, True, str(tmp_path)),
        asked=Asked(branch="feat-x", task="t\nu", reason="r"),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=2.0,
    )
    state = _app(bridge)
    _parked(state, request, monkeypatch)
    outcome = bridge.submit(launch_as_released(state, request)).result(timeout=5.0)

    assert outcome == Held("dirty")
    (spec,) = handed
    assert spec.containment is None and spec.grants == ()
    assert spec.policy is Policy.STRICT


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        (Asked(branch="b", task="t\nu", reason="r", model="no-such-model"), "not one offered"),
        (Asked(branch="b", task="t\nu", reason="r", template="no-such"), "not one this window"),
    ],
)
def test_the_shell_refuses_what_only_it_can_check(
    bridge: Bridge, asked: Asked, said: str, tmp_path: Path
) -> None:

    request = Request(
        id="sess-req-toolu_03",
        requester=Requester(ROOT, Policy.STRICT, False, str(tmp_path)),
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=2.0,
    )
    from pptmstr import app

    state = _app(bridge)
    outcome = bridge.submit(app._launch_from_request(state, request)).result(timeout=5.0)
    assert isinstance(outcome, Refused) and said in outcome.reason
    assert not state.pool.sessions


def test_a_worktree_that_cannot_be_planned_is_refused_with_the_launchers_words(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr.ui import launcher

    monkeypatch.setattr(
        launcher,
        "plan_worktree",
        lambda read, branch, unfinished: launcher.WorktreeHeld("taken", HoldKind.IN_USE),
    )
    request = _request()
    request = Request(
        id=request.id,
        requester=Requester(ROOT, Policy.STRICT, False, str(tmp_path)),
        asked=request.asked,
        approval=request.approval,
        asked_args={},
        at=2.0,
    )
    state = _app(bridge)
    _parked(state, request, monkeypatch)
    outcome = bridge.submit(launch_as_released(state, request)).result(timeout=5.0)
    assert outcome == Refused("no worktree can be made from your checkout: taken")
    assert not state.pool.sessions
