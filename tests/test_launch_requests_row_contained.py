"""
The row of a parked ``request_session`` says the rung its session runs under
and whether it is sandboxed, and the launch takes exactly that (S19).

The must-not-break: what the operator approves on the row is what launches.
Each case parks a request through ``app._measure_request`` (git stood in for),
reads the row's "runs:" line (``inbox.request_said``), releases it through
``app._plan_requested`` and ``app._launch_from_request``, and compares the
``LaunchSpec`` handed to ``app._go`` with the line.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Request, Requester
from pptmstr.model import LaunchSpec, PendingApproval, RequestedWorktree, RequestRung
from pptmstr.ui import detail, inbox, review
from tests.test_detail_request import _drawn, _fake
from tests.test_detail_request import _parked as _parked_row
from tests.test_launch_requests_row import ARGS, PLAN, ROOT, _Git, _state

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

RID = "ask"


def _requester(policy: Policy, contained: bool, cwd: str) -> Requester:
    return Requester(node=ROOT, policy=policy, contained=contained, cwd=cwd, subagent_cap=2)


def _park(state: Any, args: dict[str, Any], live: Requester) -> Any:
    from pptmstr.app import _measure_request

    return asyncio.run(_measure_request(state, RID, live.cwd, args, ROOT, live=lambda node: live))


def _pending(resolved: Any, args: dict[str, Any]) -> PendingApproval:
    return PendingApproval(
        id=RID,
        node=ROOT,
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-1",
        raw_args=dict(args),
        summary="s",
        requested_at=1.0,
        resolved=resolved,
    )


def _runs(said: list[tuple[str, str]]) -> tuple[str, str]:
    (line,) = [(who, text) for who, text in said if "runs: " in text]
    return line


def _release(
    state: Any,
    monkeypatch: pytest.MonkeyPatch,
    released: dict[str, Any],
    requester: Requester,
) -> tuple[launchrequest.Outcome, list[LaunchSpec]]:
    """The shell's half of a release, with ``_go`` taking the spec it is handed."""
    from pptmstr import app

    launched: list[LaunchSpec] = []

    async def go(state: Any, spec: LaunchSpec, shape: Any, origin: str) -> Any:
        launched.append(spec)
        return app.LaunchStarted("sess-new")

    monkeypatch.setattr(app, "_go", go)
    monkeypatch.setattr(app.tree, "session_base", lambda path: None)
    state.pool = object()
    asked = launchrequest.stated(released)
    assert isinstance(asked, launchrequest.Asked), asked
    planned = app._plan_requested(
        state, RID, launchrequest.checkout_of(requester, asked), asked.branch
    )
    assert not isinstance(planned, str), planned
    request = Request(
        id=RID,
        requester=requester,
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=released != ARGS),
        asked_args=dict(ARGS),
        at=2.0,
        planned=planned,
    )
    return asyncio.run(app._launch_from_request(state, request)), launched


def _agrees(line: str, spec: LaunchSpec) -> None:
    """The row's words and the launch's spec say the same rung and sandbox."""
    assert f"runs: {spec.policy.value}, " in line
    sandboxed = spec.containment is not None
    assert (", sandboxed" in line) is sandboxed
    assert (", not sandboxed" in line) is not sandboxed


CASES = [
    # (requester rung, requester contained, asked rung, sandboxed, the line said)
    pytest.param(Policy.STRICT, False, Policy.STRICT, False, "runs: strict, not sandboxed",
                 id="equal"),
    pytest.param(Policy.STRICT, False, Policy.PERMISSIVE, False,
                 "runs: permissive, not sandboxed", id="above"),
    pytest.param(Policy.STRICT, False, Policy.AUTONOMOUS, True,
                 "runs: autonomous, sandboxed (autonomous needs it)", id="autonomous"),
    pytest.param(Policy.PERMISSIVE, True, Policy.STRICT, False, "runs: strict, not sandboxed",
                 id="contained-requester"),
    pytest.param(Policy.PERMISSIVE, True, Policy.PERMISSIVE, False,
                 "runs: permissive, not sandboxed", id="contained-requester-permissive"),
    pytest.param(Policy.PERMISSIVE, True, Policy.AUTONOMOUS, True,
                 "runs: autonomous, sandboxed (autonomous needs it)",
                 id="contained-requester-autonomous"),
]  # fmt: skip


@pytest.mark.parametrize(("mine", "contained", "policy", "sandboxed", "why"), CASES)
def test_the_row_says_the_rung_and_sandbox_the_launch_takes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mine: Policy,
    contained: bool,
    policy: Policy,
    sandboxed: bool,
    why: str,
) -> None:
    _Git(monkeypatch)
    state, live = _state(), _requester(mine, contained, str(tmp_path))
    args = {**ARGS, "policy": policy.value}
    resolved = _park(state, args, live)
    assert isinstance(resolved, RequestedWorktree)
    assert resolved.rung == RequestRung(policy, sandboxed, mine, contained)
    who, line = _runs(inbox.request_said(_pending(resolved, args)))
    assert line == why
    # The sandbox is the rung's alone, whatever the requester's rung or containment.
    assert sandboxed is (policy is Policy.AUTONOMOUS)
    # Warned whenever the session is sandboxed and its requester is not.
    assert (who == inbox.WARN) is (sandboxed and not contained)

    outcome, (spec,) = _release(state, monkeypatch, args, live)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert spec.policy is policy
    _agrees(line, spec)


@pytest.mark.parametrize(
    ("mine", "asked", "edited", "sandboxed"),
    [
        (Policy.STRICT, Policy.STRICT, Policy.PERMISSIVE, False),
        (Policy.PERMISSIVE, Policy.STRICT, Policy.AUTONOMOUS, True),
        (Policy.PERMISSIVE, Policy.AUTONOMOUS, Policy.PERMISSIVE, False),
        (Policy.STRICT, Policy.PERMISSIVE, Policy.AUTONOMOUS, True),
    ],
)
def test_an_edited_policy_is_recomputed_on_the_row_and_launched_as_shown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mine: Policy,
    asked: Policy,
    edited: Policy,
    sandboxed: bool,
) -> None:
    """
    No git and nothing async: the edit is the draft approve sends, and the rule
    -- the rung's alone -- is asked again of it.
    """
    _Git(monkeypatch)
    state, live = _state(), _requester(mine, False, str(tmp_path))
    args = {**ARGS, "policy": asked.value}
    resolved = _park(state, args, live)
    assert isinstance(resolved, RequestedWorktree)
    draft_args = {**args, "policy": edited.value}
    draft = json.dumps(draft_args)
    _, line = _runs(inbox.request_said(_pending(resolved, args), draft))
    assert line.startswith(f"as edited, runs: {edited.value}, ")
    # The row as sent says otherwise, so the edit is what changed it.
    _, unedited = _runs(inbox.request_said(_pending(resolved, args)))
    assert unedited.startswith(f"runs: {asked.value}, ")

    outcome, (spec,) = _release(state, monkeypatch, draft_args, live)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert spec.policy is edited and (spec.containment is not None) is sandboxed
    _agrees(line, spec)


def test_a_draft_naming_the_same_rung_or_unparsed_says_the_line_as_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _Git(monkeypatch)
    live = _requester(Policy.STRICT, False, str(tmp_path))
    args = {**ARGS, "policy": "permissive"}
    pending = _pending(_park(_state(), args, live), args)
    as_sent = _runs(inbox.request_said(pending))
    same = json.dumps({**args, "task": "Build Y.\nMore."})
    assert _runs(inbox.request_said(pending, same)) == as_sent
    assert _runs(inbox.request_said(pending, "{not json")) == as_sent


def test_a_draft_the_handler_would_refuse_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _Git(monkeypatch)
    live = _requester(Policy.STRICT, False, str(tmp_path))
    pending = _pending(_park(_state(), dict(ARGS), live), ARGS)
    refused = json.dumps({**ARGS, "policy": "root"})
    (said,) = [t for _, t in inbox.request_said(pending, refused) if "as edited" in t]
    assert said.startswith("as edited, the request would be refused at approve: ")
    assert isinstance(launchrequest.stated(json.loads(refused)), str)


@pytest.mark.parametrize(("policy", "sandboxed"), [("permissive", False), ("autonomous", True)])
def test_a_requester_rung_moved_while_parked_launches_as_the_row_said(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, policy: str, sandboxed: bool
) -> None:
    """
    The requester's rung decides nothing about the sandbox, so a move of it
    while the request waits cannot make the launch differ from the row.
    """
    _Git(monkeypatch)
    state, cwd = _state(), str(tmp_path)
    args = {**ARGS, "policy": policy}
    resolved = _park(state, args, _requester(Policy.STRICT, False, cwd))
    _, line = _runs(inbox.request_said(_pending(resolved, args)))
    outcome, (spec,) = _release(state, monkeypatch, args, _requester(Policy.PERMISSIVE, True, cwd))
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert (spec.containment is not None) is sandboxed
    _agrees(line, spec)


def test_a_park_without_the_requester_says_the_rung_was_not_measured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pptmstr.app import _measure_request

    _Git(monkeypatch)
    state = _state()
    resolved = asyncio.run(_measure_request(state, RID, str(tmp_path), ARGS))
    assert resolved == PLAN and not isinstance(resolved, RequestedWorktree)
    said = inbox.request_said(_pending(resolved, ARGS))
    assert said[0][1].startswith("policy not measured when it parked; ")
    runs = next(text for who, text in said if "were not measured" in text)
    assert (inbox.WARN, runs) in said


def test_detail_draws_the_edited_line_the_row_draws(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DETAIL can approve the draft, so it says the rung the draft launches."""
    resolved = RequestedWorktree(
        run_in=PLAN.run_in,
        main_root=PLAN.main_root,
        branch=PLAN.branch,
        path=PLAN.path,
        base=PLAN.base,
        rung=RequestRung(Policy.STRICT, False, Policy.STRICT, False),
    )
    parked = _parked_row(resolved)
    state = review.ReviewState()
    state.editing = parked.approval.id
    state.edits[parked.approval.id] = json.dumps({**ARGS, "policy": "autonomous"})
    fake = _fake(monkeypatch)
    detail._approval(state, detail.DetailState(), parked, None)
    drawn = _drawn(fake)
    assert "as edited, runs: autonomous, sandboxed (autonomous needs it)" in drawn
    assert "runs: strict, not sandboxed" not in drawn
