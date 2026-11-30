"""
``request_session``'s ceilings: any rung may be asked for, and one above the
requester's is contained (S19); no requester running ``AUTONOMOUS`` may ask
(rev-sreq #1); none gets a larger sub-agent cap than its requester (#4); and no
argument -- an underscore key included -- is silently ignored (#6).
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from pptmstr import bus, launchrequest
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Asked, Requester
from pptmstr.model import NewWorktree
from tests.test_launch_requests import ROOT, _call, _released, _Requesting, launch_as_released


class _Capped(_Requesting):
    """The handler's fake session, with the cap the handler reads live."""

    subagent_cap: int = 4


PLAN = NewWorktree(run_in="/r", main_root="/r", branch="b", path="/w/b", base="0" * 40)


def _asked(policy: Policy = Policy.STRICT) -> Asked:
    return Asked(branch="b", task="t\nu", reason="r", policy=policy)


def _spec(requester: Requester, policy: Policy) -> Any:
    return launchrequest.spec_for(
        _asked(policy), requester, PLAN, model="m", session_base=None, containment="{}"
    )


# -- S19: any rung, contained above the requester's ------------------------------------


@pytest.mark.parametrize("requester_contained", [False, True])
@pytest.mark.parametrize("mine", [Policy.STRICT, Policy.PERMISSIVE])
@pytest.mark.parametrize("policy", list(Policy))
def test_any_rung_may_be_asked_and_one_above_the_requesters_is_contained(
    requester_contained: bool, mine: Policy, policy: Policy
) -> None:
    """
    The must-not-break, over the whole ladder: nothing is refused for its rung,
    and a session above its requester never starts uncontained.
    """
    requester = Requester(ROOT, mine, requester_contained, "/r", subagent_cap=4)
    assert launchrequest.ceiling_refusal(requester, _asked(policy)) is None
    spec = _spec(requester, policy)
    assert spec.policy is policy and spec.grants == ()
    if launchrequest.rung(policy) > launchrequest.rung(mine):
        assert spec.containment == "{}"


def test_a_strict_requester_may_ask_for_autonomous_and_it_is_contained() -> None:
    requester = Requester(ROOT, Policy.STRICT, contained=False, cwd="/r", subagent_cap=4)
    assert launchrequest.ceiling_refusal(requester, _asked(Policy.AUTONOMOUS)) is None
    assert _spec(requester, Policy.AUTONOMOUS).containment == "{}"


def test_permissive_from_an_uncontained_strict_requester_is_contained() -> None:
    """
    The case only the rung clause decides: ``PERMISSIVE`` alone never requires
    containment, and New Task starts it uncontained.
    """
    requester = Requester(ROOT, Policy.STRICT, contained=False, cwd="/r", subagent_cap=4)
    assert launchrequest.contained(requester, _asked(Policy.PERMISSIVE))
    assert _spec(requester, Policy.PERMISSIVE).containment == "{}"


@pytest.mark.parametrize("requester_contained", [False, True])
@pytest.mark.parametrize(
    ("mine", "policy"),
    [
        (Policy.STRICT, Policy.STRICT),
        (Policy.PERMISSIVE, Policy.PERMISSIVE),
        (Policy.PERMISSIVE, Policy.STRICT),
    ],
)
def test_an_equal_or_lower_rung_keeps_the_requesters_containment(
    requester_contained: bool, mine: Policy, policy: Policy
) -> None:
    requester = Requester(ROOT, mine, requester_contained, "/r", subagent_cap=4)
    assert _spec(requester, policy).containment == ("{}" if requester_contained else None)


@pytest.mark.parametrize("mine", [Policy.STRICT, Policy.PERMISSIVE])
def test_an_operator_edit_to_autonomous_launches_contained(mine: Policy) -> None:
    session = _Capped(policy=mine, contained=False)
    said = _call(session, _released(policy="autonomous", **{bus.EDITED_KEY: True}))
    (request,) = session.asked
    assert not said.startswith("No session was started."), said
    assert request.asked.policy is Policy.AUTONOMOUS
    assert isinstance(request.approval, launchrequest.ByOperator) and request.approval.edited
    assert _spec(request.requester, request.asked.policy).containment == "{}"


def test_a_requested_permissive_session_from_a_strict_requester_through_the_handler() -> None:
    session = _Capped(policy=Policy.STRICT, contained=False)
    _call(session, _released(policy="permissive"))
    (request,) = session.asked
    assert launchrequest.contained(request.requester, request.asked)


# -- the launcher's refusals reach a requested autonomous launch ----------------------


def _requested_autonomous(path: str) -> Any:
    from pptmstr.gate import sandbox

    requester = Requester(ROOT, Policy.STRICT, contained=False, cwd="/r", subagent_cap=4)
    plan = dataclasses.replace(PLAN, path=path)
    return launchrequest.spec_for(
        _asked(Policy.AUTONOMOUS),
        requester,
        plan,
        model="m",
        session_base=None,
        containment=sandbox.containment_settings(),
    )


def _go(spec: Any, monkeypatch: pytest.MonkeyPatch, check: Any) -> tuple[Any, Any, list[Any]]:
    """
    ``app._go`` for ``spec`` with the CLI's version read answering ``check`` and
    the worktree's git stood in for: the outcome, the state and the plans made.
    """
    from pptmstr import app, templates
    from pptmstr.bridge import Bridge
    from pptmstr.ui import launcher
    from tests.test_launch_requests_untrusted import _app

    made: list[Any] = []
    monkeypatch.setattr(app.cli_version, "check_installed_cli", lambda *a, **k: check)
    monkeypatch.setattr(launcher, "make_worktree", lambda plan: made.append(plan))
    bridge = Bridge()
    bridge.start()
    try:
        state = _app(bridge)
        outcome = bridge.submit(app._go(state, spec, templates.SOLO, "requested session")).result(
            timeout=5.0
        )
    finally:
        bridge.stop()
    return outcome, state, made


def _meets() -> Any:
    from pptmstr import cli_version

    floor = cli_version.SANDBOX_FLOOR
    return cli_version.MeetsFloor(floor, tuple(int(p) for p in floor.split(".")), floor)


def test_a_requested_autonomous_launch_into_pptmstrs_checkout_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr import app
    from pptmstr.ui import launcher

    spec = _requested_autonomous(f"{launcher.OWN_CHECKOUT}/inside")
    outcome, _, made = _go(spec, monkeypatch, _meets())
    assert isinstance(outcome, app.LaunchRefused) and app._MOVED_INSIDE in outcome.reason
    assert made == []


def test_a_requested_autonomous_launch_meets_the_cli_version_floor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from pptmstr import app, cli_version

    below = cli_version.BelowFloor("1.0.0", (1, 0, 0), cli_version.SANDBOX_FLOOR)
    outcome, _, made = _go(_requested_autonomous(str(tmp_path / "w")), monkeypatch, below)
    assert isinstance(outcome, app.LaunchRefused) and "floor" in outcome.reason
    assert made == []


def test_a_requested_autonomous_session_is_held_to_the_own_checkout_rule_at_spawn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """
    Started, it is an ``AUTONOMOUS`` contained session like New Task's, so
    ``AgentSession.run``'s last check before the spawn asks about it too.
    """
    from pptmstr import app, driver

    path = str(tmp_path / "w")
    outcome, state, made = _go(_requested_autonomous(path), monkeypatch, _meets())
    assert isinstance(outcome, app.LaunchStarted), outcome
    session = state.ran[outcome.session_id]
    assert session.policy is Policy.AUTONOMOUS and session.contained
    assert session._uncontained_autonomy() is None
    assert session._own_checkout_refusal() is None
    monkeypatch.setattr(driver, "OWN_CHECKOUT", str(tmp_path))
    assert session._own_checkout_refusal() is not None
    assert [p.path for p in made] == [path]


# -- #1: an autonomous requester ------------------------------------------------------


def test_an_autonomous_requester_raised_while_its_request_was_parked_is_refused() -> None:
    """The reviewer's case: equal rungs at the top are not "not above"."""
    requester = Requester(ROOT, Policy.AUTONOMOUS, contained=True, cwd="/r", subagent_cap=4)
    for asked in Policy:
        refused = launchrequest.ceiling_refusal(requester, _asked(asked))
        assert refused is not None, asked
    said = launchrequest.ceiling_refusal(requester, _asked(Policy.STRICT))
    assert said is not None and "running unattended by choice" in said
    assert "Say in your result what session you would have asked for" in said


def test_the_reviewers_scenario_through_the_handler() -> None:
    """
    Parked by a contained PERMISSIVE session, the operator edits the rung to
    autonomous and raises the session to AUTONOMOUS, then approves. Nothing
    starts.
    """
    session = _Capped(policy=Policy.PERMISSIVE, contained=True)
    session.policy = Policy.AUTONOMOUS
    said = _call(session, _released(policy="autonomous", **{bus.EDITED_KEY: True}))
    assert session.asked == []
    assert said.startswith("No session was started.")
    assert "running unattended by choice" in said


# -- #4: the sub-agent cap -----------------------------------------------------------


@pytest.mark.parametrize(("mine", "setting", "expected"), [(0, 8, 0), (2, 8, 2), (9, 3, 3)])
def test_a_requested_session_never_gets_a_larger_cap_than_its_requester_or_the_setting(
    mine: int, setting: int, expected: int
) -> None:
    requester = Requester(ROOT, Policy.STRICT, contained=False, cwd="/r", subagent_cap=mine)
    spec = launchrequest.spec_for(
        _asked(),
        requester,
        PLAN,
        model="m",
        session_base=None,
        containment="{}",
        setting_cap=setting,
    )
    assert spec.subagent_cap == expected


def test_without_the_setting_the_requesters_cap_is_the_ceiling() -> None:
    requester = Requester(ROOT, Policy.STRICT, contained=False, cwd="/r", subagent_cap=1)
    spec = launchrequest.spec_for(
        _asked(), requester, PLAN, model="m", session_base=None, containment="{}"
    )
    assert spec.subagent_cap == 1


def test_a_requester_built_without_a_cap_gives_a_session_that_may_not_spawn() -> None:
    """The default refuses the widening rather than guessing a number."""
    requester = Requester(ROOT, Policy.STRICT, contained=False, cwd="/r")
    spec = launchrequest.spec_for(
        _asked(), requester, PLAN, model="m", session_base=None, containment="{}"
    )
    assert spec.subagent_cap == 0


def test_the_handler_reads_the_requesters_cap_live() -> None:
    session = _Capped()
    session.subagent_cap = 2
    _call(session, _released())
    (request,) = session.asked
    assert request.requester.subagent_cap == 2


# -- #6: underscore keys ------------------------------------------------------------


@pytest.mark.parametrize("key", ["_grants", "_cwd", "_containment", "_x"])
def test_an_underscore_key_that_is_not_a_gate_stamp_is_refused(key: str) -> None:
    refused = launchrequest.stated({**_released(), key: "anything"})
    assert isinstance(refused, str) and key in refused


def test_the_gate_stamps_are_the_ones_the_gate_writes() -> None:
    """
    Spelled in ``launchrequest`` for the import order (``bus`` imports it), and
    held here to the names ``driver.AgentSession._stamp_bus_call`` writes.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    stamped = AgentSession(Bridge(), "t")._stamp_bus_call(
        launchrequest.QUALIFIED, {"branch": "b"}, ROOT
    )
    assert stamped is not None
    written = {k for k in stamped if k.startswith("_")}
    assert written == set(launchrequest.GATE_STAMPS)
    assert {bus.FROM_KEY, bus.EDITED_KEY, bus.CALLED_AT_KEY} <= set(launchrequest.GATE_STAMPS)
    assert isinstance(launchrequest.stated({**_released(), **_stamps(stamped)}), Asked)


def _stamps(stamped: Any) -> dict[str, Any]:
    return {k: v for k, v in stamped.items() if k.startswith("_")}


@pytest.mark.parametrize(("mine", "setting", "expected"), [(1, 8, 1), (9, 3, 3)])
def test_the_shell_hands_the_operators_setting_to_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, mine: int, setting: int, expected: int
) -> None:
    """The setting half of the min is applied only where the shell passes it."""
    from pptmstr import app
    from pptmstr.bridge import Bridge
    from pptmstr.launchrequest import ByOperator, Request
    from pptmstr.ui import launcher
    from tests.test_launch_requests import _app, _parked

    handed: list[Any] = []

    async def go(state: Any, spec: Any, shape: Any, origin: str) -> Any:
        handed.append(spec)
        return app.LaunchRefused("stop here")

    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(app, "_go", go)
    bridge = Bridge()
    bridge.start()
    try:
        state = _app(bridge)
        state.settings = dataclasses.replace(state.settings, subagent_cap=setting)
        request = Request(
            id="sess-req-cap",
            requester=Requester(ROOT, Policy.STRICT, False, str(tmp_path), subagent_cap=mine),
            asked=_asked(),
            approval=ByOperator(seen_at=1.0, edited=False),
            asked_args={},
            at=2.0,
        )
        _parked(state, request, monkeypatch)
        bridge.submit(launch_as_released(state, request)).result(timeout=5.0)
    finally:
        bridge.stop()
    (spec,) = handed
    assert spec.subagent_cap == expected
