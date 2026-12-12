"""
The approval gate end to end, without an SDK subprocess.

Drives ``AgentSession._pre_tool_use`` directly on a real Bridge and a real Store,
which is the whole path that matters: classify, park, block, resolve, release. The
CLI's role in that chain was verified separately by scripts/verify_hook_timeout.py.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from claude_agent_sdk.types import (
    HookContext,
    HookJSONOutput,
    PreToolUseHookInput,
    PreToolUseHookSpecificOutput,
    SubagentStartHookInput,
    SyncHookJSONOutput,
)

from pptmstr import driver as driver_module
from pptmstr.bridge import Bridge, Decision
from pptmstr.driver import AgentSession
from pptmstr.gate.classify import classify
from pptmstr.gate.policy import Disposition, Policy
from pptmstr.model import AgentState
from pptmstr.store import Store

TIMEOUT = 5.0
CTX: HookContext = {"signal": None}


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def hook_input(tool_name: str, **args: object) -> PreToolUseHookInput:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": dict(args),
        "tool_use_id": "tu-1",
        "session_id": "s",
        "transcript_path": "/tmp/t.jsonl",
        "cwd": "/tmp",
    }


def specific_of(output: HookJSONOutput) -> PreToolUseHookSpecificOutput:
    """The PreToolUse payload, which is the only variant the gate answers with."""
    sync = cast(SyncHookJSONOutput, output)
    return cast(PreToolUseHookSpecificOutput, sync["hookSpecificOutput"])


def decision_of(output: HookJSONOutput) -> str:
    return specific_of(output)["permissionDecision"]


def reason_of(output: HookJSONOutput) -> str:
    return specific_of(output)["permissionDecisionReason"]


def updated_input_of(output: HookJSONOutput) -> dict[str, Any]:
    return specific_of(output)["updatedInput"]


def pump(store: Store, bridge: Bridge, until: Callable[[], bool], timeout: float = TIMEOUT) -> None:
    """Stand in for the frame loop: drain and apply until a condition holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        store.apply_all(bridge.drain())
        if until():
            return
        time.sleep(0.01)
    store.apply_all(bridge.drain())
    raise AssertionError("condition not reached")


# -- the non-blocking paths ----------------------------------------------------


def test_reads_are_allowed_without_parking(bridge: Bridge) -> None:
    session = AgentSession(bridge, "task")
    out = bridge.submit(
        session._pre_tool_use(hook_input("Read", file_path="/x"), None, CTX)
    ).result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"
    assert bridge.parked_count == 0


def test_headless_denies_rather_than_hanging(bridge: Bridge) -> None:
    """
    With no operator attached, a tool needing approval must fail closed immediately.
    Leaving it to hit the six-hour timeout would look like a hang.
    """
    session = AgentSession(bridge, "task", interactive=False)
    out = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    ).result(timeout=TIMEOUT)
    assert decision_of(out) == "deny"
    assert "no operator" in reason_of(out)


# -- parking and release -------------------------------------------------------


def test_write_parks_the_agent_and_reaches_the_store(bridge: Bridge) -> None:
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()

    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="hello"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    snap = store.snapshot()
    assert len(snap.approvals) == 1
    pending = snap.approvals[0]
    assert pending.tool_name == "Write"
    assert pending.diff is not None
    assert snap.nodes[session.node_id].state is AgentState.AWAITING_APPROVAL
    # I8: the app can idle while an agent waits on a human.
    assert snap.any_active is False
    assert not task.done()

    assert bridge.resolve(pending.id, Decision(approved=True))
    out = task.result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"

    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert store.snapshot().nodes[session.node_id].pending == ()


def test_rejection_carries_the_reason_to_the_model(bridge: Bridge) -> None:
    """
    §5.3: a rejection that explains itself is worth far more than a bare denial --
    proven live in step 3, where the agent adapted rather than retrying blindly.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(session._pre_tool_use(hook_input("Bash", command="rm -rf /"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    bridge.resolve(pending.id, Decision(approved=False, reason="never do that"))
    out = task.result(timeout=TIMEOUT)

    assert decision_of(out) == "deny"
    assert reason_of(out).endswith("never do that")


def test_a_rejection_does_not_read_as_the_tools_output(bridge: Bridge) -> None:
    """
    The reason arrives at the model in the slot a successful call's output arrives
    in, so for Bash the operator's words are indistinguishable from stdout unless
    something says otherwise. The frame is the only thing that says otherwise.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(session._pre_tool_use(hook_input("Bash", command="git push"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    bridge.resolve(pending.id, Decision(approved=False, reason="use the release target"))
    reason = reason_of(task.result(timeout=TIMEOUT))

    assert "did not run" in reason
    assert "not Bash's output" in reason
    assert "human operator" in reason
    assert reason.index("human operator") < reason.index("use the release target")


def test_a_policy_denial_is_not_attributed_to_the_operator(bridge: Bridge) -> None:
    """
    A denial no human was asked about must not claim one refused it: an agent told
    the operator objected will wait or ask, where the truth is that the session
    cannot run this call at all and it should say so and move on.
    """
    session = AgentSession(bridge, "task", interactive=False)
    out = bridge.submit(session._pre_tool_use(hook_input("Bash", command="ls"), None, CTX)).result(
        timeout=TIMEOUT
    )

    reason = reason_of(out)
    assert "no human asked" in reason
    assert "human operator" not in reason
    assert "not Bash's output" in reason


def test_edit_then_approve_substitutes_the_arguments(bridge: Bridge) -> None:
    """
    The §5.3 capability: fix a wrong path and run the corrected call, rather than
    rejecting and waiting for the agent to try again.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/wrong", content="x"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    bridge.resolve(
        pending.id,
        Decision(approved=True, edited_args={"file_path": "/right", "content": "x"}),
    )
    out = task.result(timeout=TIMEOUT)

    assert decision_of(out) == "allow"
    assert updated_input_of(out)["file_path"] == "/right"


def test_plain_approval_sends_no_updated_input(bridge: Bridge) -> None:
    """Absent, not an echo of the original -- so the CLI runs what the agent asked."""
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(session._pre_tool_use(hook_input("Bash", command="ls"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    out = task.result(timeout=TIMEOUT)
    assert "updatedInput" not in specific_of(out)


def test_one_parked_agent_does_not_block_another(bridge: Bridge) -> None:
    """I8 at the gate level, not just the Bridge level."""
    store = Store()
    blocked = AgentSession(bridge, "blocked")
    other = AgentSession(bridge, "other")
    blocked.announce()

    slow = bridge.submit(
        blocked._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    fast = bridge.submit(other._pre_tool_use(hook_input("Read", file_path="/y"), None, CTX))
    assert decision_of(fast.result(timeout=TIMEOUT)) == "allow"
    assert not slow.done()

    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=False))
    slow.result(timeout=TIMEOUT)


def test_cancellation_clears_the_pending_row(bridge: Bridge) -> None:
    """
    The CLI's per-hook timeout arrives as a cancellation of the gate coroutine
    (verified in scripts/verify_hook_timeout.py). Leaving the row in the store would
    show the operator an approval that can never be answered.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    task.cancel()
    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert store.snapshot().nodes[session.node_id].pending == ()


def test_shutdown_releases_a_parked_gate() -> None:
    """A gate awaiting at shutdown must not leave a future nobody completes."""
    b = Bridge()
    b.start()
    session = AgentSession(b, "task")
    outcome: list[str] = []
    done = threading.Event()

    async def gate() -> None:
        out = await session._pre_tool_use(hook_input("Bash", command="ls"), None, CTX)
        outcome.append(decision_of(out))
        done.set()

    b.submit(gate())
    deadline = time.monotonic() + TIMEOUT
    while b.parked_count == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert b.parked_count == 1

    b.stop()
    assert done.wait(TIMEOUT)
    assert outcome == ["deny"]


# -- an approval must never be lost --------------------------------------------


def test_approval_for_an_unannounced_node_is_recovered(bridge: Bridge) -> None:
    """
    A dropped ApprovalRequested is a permanent hang: the agent blocks on a future
    only the operator can complete, and nothing appears in the queue to explain
    why. A sub-agent whose SubagentStart did not fire is how this happens.

    Every other intent for an unknown node is a no-op -- deliberately. This one
    cannot be, so it recovers a placeholder row instead.
    """
    from pptmstr.intents import ApprovalRequested
    from pptmstr.model import PendingApproval

    store = Store()
    ghost = ("sess-x", "agent-never-announced")
    store.apply(
        ApprovalRequested(
            ghost,
            PendingApproval(
                id="p1",
                node=ghost,
                tool_name="Write",
                tool_use_id="tu",
                raw_args={"file_path": "/tmp/x"},
                summary="Write /tmp/x",
                requested_at=1.0,
            ),
        )
    )
    snap = store.snapshot()
    assert len(snap.approvals) == 1
    assert snap.approvals[0].id == "p1"
    assert snap.nodes[ghost].state is AgentState.AWAITING_APPROVAL


def test_a_recovered_approval_can_be_resolved_normally(bridge: Bridge) -> None:
    """Recovery is worthless if the placeholder cannot then be answered."""
    store = Store()
    session = AgentSession(bridge, "task")
    # Deliberately no announce(): the node is unknown to the store.
    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    assert bridge.resolve(pending.id, Decision(approved=True))
    assert decision_of(task.result(timeout=TIMEOUT)) == "allow"


def test_parked_futures_and_visible_queue_agree(bridge: Bridge) -> None:
    """
    The invariant the watchdog checks. Bridge.parked_count is how many agents are
    blocked; approvals is how many the operator can answer. A gap means a
    permanent hang with no other symptom.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    bridge.submit(session._pre_tool_use(hook_input("Bash", command="ls"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    assert bridge.parked_count == len(store.snapshot().approvals)


# -- a dead gate must not be mistaken for a patient one --------------------------
#
# Session <session-h> spent three consecutive six-hour cycles parked against a host
# that never answered, and could not tell that from an operator who had not looked
# yet. The two facts a model needs to separate them are who ended the park and
# whether anything is still consuming the queue.


def test_a_park_the_host_ends_names_the_host_and_not_the_operator() -> None:
    """
    The frame loop stops, the host goes down under a parked approval, and the model
    is told the host ended it -- not that a human refused it.

    ``_DENIAL`` puts a source in front of every reason and the source is the whole
    signal. An agent told the operator declined its call rewrites the call and comes
    back; against a host that has stopped there is nothing to come back to, and that
    retry is the six-hour cycle this item exists to break.

    This drives the teardown path: the frame loop stops draining, and the process
    then tears the Bridge down, which is what ``main``'s finally clause does when
    ``immapp.run`` returns or raises. A frame loop that wedges *without* the process
    exiting ends its parks through the CLI's per-hook timeout instead, which arrives
    as a cancellation -- see ``_park``, which cannot answer that one.
    """
    b = Bridge()
    b.start()
    store = Store()
    session = AgentSession(b, "task")
    session.announce()
    refusal: list[str] = []
    done = threading.Event()

    async def gate() -> None:
        out = await session._pre_tool_use(hook_input("Bash", command="git push"), None, CTX)
        refusal.append(reason_of(out))
        done.set()

    b.submit(gate())
    # The frame loop is alive up to here: the approval is drained, applied, and on
    # screen where the operator could have answered it.
    pump(store, b, lambda: bool(store.snapshot().approvals))
    assert b.parked_count == 1

    # And now it is not. Nothing drains from this point; the host follows it down.
    b.stop()
    assert done.wait(TIMEOUT)

    reason = refusal[0]
    assert "human operator" not in reason
    assert "host" in reason
    # The drain age is what separates a host torn down a moment after the operator
    # quit from one whose consumer had been gone for hours.
    assert "not drained for" in reason
    assert "no longer an operator" in reason


def test_an_operators_refusal_still_reads_as_the_operators() -> None:
    """
    The other half of the same claim: widening the attribution must not have made
    every denial say "host". A refusal a human actually gave is still theirs.
    """
    b = Bridge()
    b.start()
    try:
        store = Store()
        session = AgentSession(b, "task")
        session.announce()
        task = b.submit(session._pre_tool_use(hook_input("Bash", command="git push"), None, CTX))
        pump(store, b, lambda: bool(store.snapshot().approvals))
        b.resolve(store.snapshot().approvals[0].id, Decision(approved=False, reason="not that"))
        reason = reason_of(task.result(timeout=TIMEOUT))
    finally:
        b.stop()

    assert "human operator" in reason
    assert "host" not in reason


def test_a_stalled_host_warns_loudly_and_denies_nothing(bridge: Bridge) -> None:
    """
    The drain-stall watchdog's entire output is a warning. It must never settle a
    parked future, at any stall length.

    Its false-positive mode is an OS suspend or a closed lid, which is exactly the
    overnight park decision 1 of 2026-08-22-an-approval-parked-overnight protects. A
    deny arm here would auto-refuse the approvals the mechanism exists to keep alive,
    and whether one is ever needed is probe P2's question, not this code's.

    Both clock shapes are driven, because "no deny" is trivially true of a function
    that does nothing and the two shapes together pin what it does do:

      suspended -- the drain stamp and the clock advance together, as CLOCK_MONOTONIC
                   does across a suspend. No warning, and nothing settled.
      wedged    -- the clock advances alone. A warning, and still nothing settled.
    """
    from pptmstr.app import _check_for_drain_stall
    from pptmstr.intents import ApprovalResolved
    from pptmstr.log import LOG
    from pptmstr.settings import Settings

    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    parked_id = store.snapshot().approvals[0].id

    from pptmstr.app import AppState

    state = AppState(store=store, bridge=bridge, settings=Settings())

    def observables() -> tuple[int, bool, tuple[str, ...]]:
        """Everything that would move if a deny had happened, and nothing else."""
        queued = bridge.drain()
        store.apply_all(queued)
        return (
            bridge.parked_count,
            task.done(),
            tuple(p.id for p in store.snapshot().approvals),
        )

    # Ten hours of suspend: the machine was asleep, so neither clock ran. The
    # timestamp is placed rather than waited for -- the threshold is measured in
    # tens of seconds and there is no seam that fakes the clock for both sides.
    resumed_at = bridge._last_drain_at + 10 * 60 * 60
    bridge._last_drain_at = resumed_at
    before = len(LOG.snapshot()[0])
    _check_for_drain_stall(state, resumed_at + 0.5)

    assert state.stall_reported is False
    assert len(LOG.snapshot()[0]) == before
    assert observables() == (1, False, (parked_id,))

    # Same ten hours, but only the clock moved: nothing has taken the queue.
    _check_for_drain_stall(state, resumed_at + 10 * 60 * 60)

    assert state.stall_reported is True
    warnings = [e for e in LOG.snapshot()[0][before:] if e.level.name == "ERROR"]
    assert warnings, "a wedged host with an approval parked must be reported"
    assert "Nothing has been denied" in warnings[-1].text

    # The point of the whole test: the warning changed nothing the agent depends on.
    assert observables() == (1, False, (parked_id,))
    assert not any(isinstance(i, ApprovalResolved) for i in bridge.drain())

    bridge.resolve(parked_id, Decision(approved=True))
    task.result(timeout=TIMEOUT)


def _resolution_of(bridge: Bridge, cancel: Callable[[], object]) -> str:
    """Cancel a parked gate and return the reason the cleared row carries."""
    from pptmstr.intents import ApprovalResolved

    cancel()
    deadline = time.monotonic() + TIMEOUT
    seen: list[ApprovalResolved] = []
    while time.monotonic() < deadline and not seen:
        seen += [i for i in bridge.drain() if isinstance(i, ApprovalResolved)]
        time.sleep(0.01)
    assert seen, "a cancelled park must clear its row"
    return seen[0].reason or ""


def test_a_hook_the_cli_aborted_is_not_recorded_as_a_decision(bridge: Bridge) -> None:
    """
    A park that ends in a cancellation nobody asked for is the host failing, and the
    row it clears must not read like the operator's session ending.

    The gate coroutine is cancelled by the CLI aborting the hook (at its timeout,
    measured, scripts/verify_hook_timeout.py, or short of it), by the run ending
    under it, or by a teardown. ``teardown_requested`` is the caller's own statement
    that it asked, and it is the only thing that tells a teardown from the rest -- a
    bare "cancelled" makes an expected close and the <session-h> failure the same word.
    Cancelled here at once, the wait is short of the timeout, so it is said as the
    CLI's cancel and not as its timeout (``model.AbandonCause``).

    This is the operator's surface. The model gets nothing distinguishing on this
    path, because the CLI has aborted the hook the answer would travel back through.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    reason = _resolution_of(bridge, task.cancel)

    assert "no answer" in reason
    assert "the CLI cancelled this hook short of its timeout" in reason
    assert "closed" not in reason
    # And the cancellation propagates rather than being answered. Deliberate, and
    # pinned so that turning it into a returned denial is a decision somebody makes
    # rather than one that slips in: whether the CLI still delivers a value returned
    # from a hook it has already aborted is unmeasured, and suppressing the
    # cancellation takes this coroutine out of the teardown the loop relies on.
    assert task.cancelled()


def test_a_park_ended_by_closing_the_session_says_so(bridge: Bridge) -> None:
    """The other arm: a teardown the pool asked for is not a host failure."""
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    session.teardown_requested = True

    reason = _resolution_of(bridge, task.cancel)

    assert "this session was closed" in reason
    assert "CLI aborted" not in reason


def test_taking_the_queue_is_what_says_the_frame_loop_is_alive(bridge: Bridge) -> None:
    """
    The stall watchdog's whole evidence is the drain stamp, and every test above
    places that stamp by hand. This is the one that pins the frame loop to it.

    Stamped on every drain, including one that finds the queue empty. The signal is
    "something is taking the queue", not "something was queued": an idle application
    drains at ``fps_idle`` and finds nothing almost every time, and a stamp that
    advanced only on a non-empty drain would read that as a dead host.
    """
    time.sleep(0.05)
    at = time.monotonic()
    before = bridge.drain_stalled_for(at)
    assert before >= 0.05

    assert bridge.drain() == []
    after = bridge.drain_stalled_for(at)

    assert after < before
    assert after <= 0.0


def test_a_stalled_host_writes_the_warning_where_the_operator_will_find_it(
    bridge: Bridge,
) -> None:
    """
    A log line is not enough on its own: the log is a ring buffer the operator has
    to go and look at, and the transcript is what they are already reading when they
    come back to a session that has not moved.
    """
    from pptmstr.app import AppState, _check_for_drain_stall
    from pptmstr.settings import Settings
    from pptmstr.transcript import SegmentKind

    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    state = AppState(store=store, bridge=bridge, settings=Settings())
    _check_for_drain_stall(state, bridge._last_drain_at + 10 * 60 * 60)

    transcript = store.snapshot().nodes[session.node_id].transcript
    errors = [s for s in transcript.segments() if s.kind is SegmentKind.ERROR]
    assert errors, "the stall must reach the transcript of the node holding the approval"
    assert "stopped draining" in transcript.read(errors[-1].start, errors[-1].end)


def test_an_idle_host_with_nothing_parked_is_not_reported(bridge: Bridge) -> None:
    """
    Both conditions are necessary. A stalled drain with nothing parked is an
    application nobody is using, and a watchdog that cried about it would be muted
    long before the one real occurrence.
    """
    from pptmstr.app import AppState, _check_for_drain_stall
    from pptmstr.settings import Settings

    state = AppState(store=Store(), bridge=bridge, settings=Settings())
    _check_for_drain_stall(state, bridge._last_drain_at + 10 * 60 * 60)
    assert state.stall_reported is False


def test_every_watchdog_runs_somewhere_that_outlives_the_frame_loop() -> None:
    """
    Source-level and start-level both, because either alone passes while the
    watchdogs are dead.

    The frame loop is what these three watch, so a check called from ``begin_frame``
    reports nothing in the one case it exists for. Moving them onto the asyncio loop
    is only worth anything if something actually starts the task -- STYLE.md's
    "a watchdog nothing calls is worse than no watchdog" applies just as well to the
    new home as to the old one, so the task is started here for real rather than
    grepped for.
    """
    import inspect

    from pptmstr.app import AppState, main, watch
    from pptmstr.settings import Settings

    body = inspect.getsource(watch)
    assert "_check_for_lost_approvals(state, now)" in body
    assert "_check_for_stranded_requests(state, now)" in body
    assert "_check_for_drain_stall(state, now)" in body
    # Reads its own clock. A body measuring against state.frame_now would freeze
    # with the frame loop and never cross a grace threshold -- passing every unit
    # test that hands it a clock by hand, and reporting nothing in production.
    assert "time.monotonic()" in body
    assert "state.bridge.submit(watch(state))" in inspect.getsource(main)

    b = Bridge()
    b.start()
    try:
        state = AppState(store=Store(), bridge=b, settings=Settings())
        future = b.submit(watch(state))
        # Still running one poll interval later: the task was scheduled and did not
        # die on its first tick.
        time.sleep(0.2)
        assert not future.done()
    finally:
        future.cancel()
        b.stop()


# -- the operator's rewrite is recorded, not just applied -------------------------
#
# `Concern.edited` is documented as the reason a concern is a record at all, and its
# only reducer writer -- the `ConcernEdited` arm -- has no emitter anywhere in
# pptmstr/. The operator's rewrite reaches the bus handler as ordinary edited
# arguments, so a Concern built from them was indistinguishable from one the sender
# wrote. These drive the real gate and the real MCP server rather than the reducer.


def _post_concern_hook(**args: object) -> PreToolUseHookInput:
    from pptmstr.bus import qualified

    return hook_input(qualified("post_concern"), **args)


def _run_handler(session: AgentSession, arguments: dict[str, Any]) -> None:
    """Feed the gate's approved arguments to the real post_concern handler."""
    import asyncio

    from pptmstr import commandbus
    from pptmstr.bus import build_server
    from tests.mcp_wire import call_tool

    server = build_server(session, commandbus.TOOLS)["instance"]
    result = asyncio.run(call_tool(server, "post_concern", arguments))
    assert not result.is_error, result.content


def _approved_args(
    bridge: Bridge, store: Store, session: AgentSession, decision: Decision
) -> dict[str, Any]:
    task = bridge.submit(
        session._pre_tool_use(
            _post_concern_hook(to="lead", subject="retry loop", body="original"), None, CTX
        )
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, decision)
    out = task.result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"
    return dict(updated_input_of(out))


def test_a_concern_the_operator_rewrote_is_recorded_as_edited(bridge: Bridge) -> None:
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    pump(store, bridge, lambda: bool(store.snapshot().nodes))

    args = _approved_args(
        bridge,
        store,
        session,
        Decision(
            approved=True,
            edited_args={"to": "lead", "subject": "retry loop", "body": "narrowed by the operator"},
        ),
    )
    _run_handler(session, args)
    pump(store, bridge, lambda: bool(store.snapshot().concerns))

    (concern,) = store.snapshot().concerns.values()
    assert concern.body == "narrowed by the operator"
    assert concern.edited


def test_a_concern_approved_untouched_is_not_marked_edited(bridge: Bridge) -> None:
    """
    The hazard that makes this a task rather than a line: the sender stamp is
    itself a rewrite of the arguments, so a comparison made after stamping would
    mark every approved concern as edited.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    pump(store, bridge, lambda: bool(store.snapshot().nodes))

    args = _approved_args(bridge, store, session, Decision(approved=True))
    _run_handler(session, args)
    pump(store, bridge, lambda: bool(store.snapshot().concerns))

    (concern,) = store.snapshot().concerns.values()
    assert concern.body == "original"
    assert not concern.edited


def test_opening_the_editor_and_changing_nothing_is_not_an_edit(bridge: Bridge) -> None:
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    pump(store, bridge, lambda: bool(store.snapshot().nodes))

    args = _approved_args(
        bridge,
        store,
        session,
        Decision(
            approved=True,
            edited_args={"to": "lead", "subject": "retry loop", "body": "original"},
        ),
    )
    _run_handler(session, args)
    pump(store, bridge, lambda: bool(store.snapshot().concerns))

    (concern,) = store.snapshot().concerns.values()
    assert not concern.edited


def test_a_sender_supplied_edit_stamp_is_overwritten(bridge: Bridge) -> None:
    """
    Same reason FROM_KEY is gate-written: a sender that could set this could claim
    the operator had vetted a message the operator never saw.

    The input must *contain* the forged key. An earlier version of this test
    passed `{"to": "lead"}` and asserted the absence of a key nobody had supplied,
    which is true of the defective code as well -- the stamp is a copy of the
    model's own arguments, so the only thing worth asserting is that a value
    already in there gets overwritten.
    """
    from pptmstr.bus import EDITED_KEY, qualified
    from pptmstr.driver import AgentSession as S

    session = S(bridge, "task")
    forged = {"to": "lead", "subject": "x", "body": "y", EDITED_KEY: True}
    stamped = session._stamp_bus_call(qualified("post_concern"), forged, ("s1", None))

    assert stamped is not None
    assert stamped[EDITED_KEY] is False


def test_the_gate_records_a_real_edit_on_the_same_key(bridge: Bridge) -> None:
    """The other half: overwriting must not make the honest case unreportable."""
    from pptmstr.bus import EDITED_KEY, qualified
    from pptmstr.driver import AgentSession as S

    session = S(bridge, "task")
    stamped = session._stamp_bus_call(
        qualified("post_concern"), {"to": "lead"}, ("s1", None), edited=True
    )

    assert stamped is not None
    assert stamped[EDITED_KEY] is True


def test_a_forged_edit_stamp_does_not_reach_the_concern(bridge: Bridge) -> None:
    """
    The same forgery through the whole path rather than one method: a model puts
    the key in its own arguments, the operator approves without touching it, and
    the stored record must still say nobody rewrote it.
    """
    from pptmstr.bus import EDITED_KEY

    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    pump(store, bridge, lambda: bool(store.snapshot().nodes))

    task = bridge.submit(
        session._pre_tool_use(
            _post_concern_hook(
                to="lead", subject="retry loop", body="original", **{EDITED_KEY: True}
            ),
            None,
            CTX,
        )
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    out = task.result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"

    _run_handler(session, dict(updated_input_of(out)))
    pump(store, bridge, lambda: bool(store.snapshot().concerns))

    (concern,) = store.snapshot().concerns.values()
    assert not concern.edited


# -- the spawn join (§3) -------------------------------------------------------
#
# `Agent` is in REVIEW, so a spawn always passes through the gate with a human in
# it. Nothing drove _pre_tool_use for an Agent call before these tests, which is why
# an entry could be left behind by a refusal without anything noticing.


def _agent_hook(
    tool_use_id: str = "tu-agent", subagent_type: str = "reviewer"
) -> PreToolUseHookInput:
    call = hook_input("Agent", description="review the diff", subagent_type=subagent_type)
    call["tool_use_id"] = tool_use_id
    return call


def _start_hook(agent_id: str, agent_type: str) -> SubagentStartHookInput:
    return {
        "hook_event_name": "SubagentStart",
        "agent_id": agent_id,
        "agent_type": agent_type,
        "session_id": "s",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }


def _approve_a_spawn(
    session: AgentSession, store: Store, bridge: Bridge, tool_use_id: str, role: str = "reviewer"
) -> HookJSONOutput:
    """One spawn all the way through the gate, approved."""
    task = bridge.submit(session._pre_tool_use(_agent_hook(tool_use_id, role), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    out = task.result(timeout=TIMEOUT)
    pump(store, bridge, lambda: not store.snapshot().approvals)
    return out


def test_an_approved_spawn_is_admitted_to_the_ledger(bridge: Bridge) -> None:
    """
    The positive control. Skipping the admission on the approved path too would look
    correct and would silently route every sub-agent's progress and usage to the
    root instead.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(session._pre_tool_use(_agent_hook(), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    assert decision_of(task.result(timeout=TIMEOUT)) == "allow"
    assert session._pending_spawns == {"reviewer": ["tu-agent"]}


def test_a_rejected_spawn_admits_nothing(bridge: Bridge) -> None:
    """
    A dead tool_use_id left behind by a refusal is joined to whichever sub-agent
    starts next, and that sub-agent's real messages then miss the map. It also
    occupies a slot the cap counts, for the session's life.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(session._pre_tool_use(_agent_hook(), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=False, reason="no"))
    assert decision_of(task.result(timeout=TIMEOUT)) == "deny"
    assert session._pending_spawns == {}


def test_a_cancelled_spawn_admits_nothing(bridge: Bridge) -> None:
    """The six-hour hook timeout arrives as a cancellation, and the tool never runs."""
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    task = bridge.submit(session._pre_tool_use(_agent_hook(), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    task.cancel()
    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert session._pending_spawns == {}


def test_a_headless_spawn_admits_nothing(bridge: Bridge) -> None:
    """No operator means the call is denied, so no SubagentStart will ever follow."""
    session = AgentSession(bridge, "task", interactive=False)
    out = bridge.submit(session._pre_tool_use(_agent_hook(), None, CTX)).result(timeout=TIMEOUT)
    assert decision_of(out) == "deny"
    assert session._pending_spawns == {}


def test_a_refused_spawn_does_not_steal_the_next_ones_join(bridge: Bridge) -> None:
    """
    The composed case the note describes: refuse one Agent call, approve the next,
    and the join must name the call that actually ran.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()

    refused = bridge.submit(session._pre_tool_use(_agent_hook("tu-dead"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=False))
    refused.result(timeout=TIMEOUT)

    _approve_a_spawn(session, store, bridge, "tu-live")

    assert session._pending_spawns == {"reviewer": ["tu-live"]}


def test_a_calls_own_tool_use_id_is_used_even_while_another_spawn_waits(bridge: Bridge) -> None:
    """
    Two spawns can sit in the gate at once, and the operator answers in whatever
    order suits. Recording the id on entry made the second overwrite the first, so
    whichever was approved first bound the wrong id and the other bound none.

    Both ids have to survive, in the order the operator released them: the ledger is
    consumed FIFO, so an approval that appended out of order would hand the first
    sub-agent to start the other call's id.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()

    first = bridge.submit(session._pre_tool_use(_agent_hook("tu-first"), None, CTX))
    pump(store, bridge, lambda: len(store.snapshot().approvals) == 1)
    second = bridge.submit(session._pre_tool_use(_agent_hook("tu-second"), None, CTX))
    pump(store, bridge, lambda: len(store.snapshot().approvals) == 2)

    by_id = {p.tool_use_id: p.id for p in store.snapshot().approvals}
    bridge.resolve(by_id["tu-second"], Decision(approved=True))
    second.result(timeout=TIMEOUT)
    assert session._pending_spawns == {"reviewer": ["tu-second"]}

    bridge.resolve(by_id["tu-first"], Decision(approved=True))
    first.result(timeout=TIMEOUT)
    assert session._pending_spawns == {"reviewer": ["tu-second", "tu-first"]}


def test_an_edited_spawn_is_filed_under_the_role_that_will_run(bridge: Bridge) -> None:
    """
    Edit-then-approve runs the operator's arguments, so SubagentStart reports the
    role they typed. Filing the call under the role the model asked for would leave
    the started sub-agent unjoined and the edited entry stranded.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()

    task = bridge.submit(session._pre_tool_use(_agent_hook("tu-edited", "reviewer"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(
        store.snapshot().approvals[0].id,
        Decision(
            approved=True, edited_args={"description": "build it", "subagent_type": "builder"}
        ),
    )
    assert decision_of(task.result(timeout=TIMEOUT)) == "allow"

    assert session._pending_spawns == {"builder": ["tu-edited"]}


# -- the cap (2026-08-14-a-role-runs-one-agent, phase 4) ------------------------


def test_a_burst_of_spawns_is_capped_before_any_of_them_starts(bridge: Bridge) -> None:
    """
    The burst the cap exists to bound. Every Agent hook can be answered before the
    first SubagentStart fires, so a count taken from the live set alone reads zero
    for all of them and admits the lot.
    """
    store = Store()
    session = AgentSession(bridge, "task", subagent_cap=2)
    session.announce()

    _approve_a_spawn(session, store, bridge, "tu-1")
    _approve_a_spawn(session, store, bridge, "tu-2")
    assert session._live_subagents == set()

    out = bridge.submit(session._pre_tool_use(_agent_hook("tu-3"), None, CTX)).result(
        timeout=TIMEOUT
    )
    assert decision_of(out) == "deny"
    # Refused at the hook, so it never reached the operator: parking a call the
    # session has already decided against would ask a human to approve nothing.
    assert bridge.parked_count == 0
    assert not store.snapshot().approvals


def test_the_cap_refusal_says_what_the_lead_can_do_instead(bridge: Bridge) -> None:
    """
    A capacity refusal is a timing problem, not a spelling one. A message that does
    not name the ceiling or the alternative gets the same call retried verbatim.
    """
    store = Store()
    session = AgentSession(bridge, "task", subagent_cap=1)
    session.announce()
    _approve_a_spawn(session, store, bridge, "tu-1")

    out = bridge.submit(session._pre_tool_use(_agent_hook("tu-2"), None, CTX)).result(
        timeout=TIMEOUT
    )
    reason = reason_of(out)
    assert "cap is 1" in reason
    assert "the call itself is fine" in reason
    assert "depends_on" in reason


def test_a_finished_subagent_frees_a_slot(bridge: Bridge) -> None:
    """
    The cap counts what is outstanding, not what the session has ever run. Counting
    _seen_subagents -- the set the resume signal reads, which never shrinks -- would
    make the ceiling a lifetime quota that wedges the session.
    """
    store = Store()
    session = AgentSession(bridge, "task", subagent_cap=1)
    session.announce()
    _approve_a_spawn(session, store, bridge, "tu-1")

    bridge.submit(session._subagent_start(_start_hook("a-1", "reviewer"), None, CTX)).result(
        timeout=TIMEOUT
    )
    assert session._live_subagents == {"a-1"}
    denied = bridge.submit(session._pre_tool_use(_agent_hook("tu-2"), None, CTX)).result(
        timeout=TIMEOUT
    )
    assert decision_of(denied) == "deny"

    bridge.submit(
        session._subagent_stop(
            {
                "hook_event_name": "SubagentStop",
                "agent_id": "a-1",
                "agent_type": "reviewer",
                "agent_transcript_path": "/tmp/a-1.jsonl",
                "stop_hook_active": False,
                "last_assistant_message": "done",
                "session_id": "s",
                "cwd": "/tmp",
                "transcript_path": "/tmp/t.jsonl",
            },
            None,
            CTX,
        )
    ).result(timeout=TIMEOUT)

    assert decision_of(_approve_a_spawn(session, store, bridge, "tu-3")) == "allow"


def test_the_cap_gates_spawns_and_nothing_else(bridge: Bridge) -> None:
    """
    Everything else has to keep working while the session is full -- a worker that
    cannot read a file because the lead is at its agent ceiling is a wedge, not a
    bound.
    """
    store = Store()
    session = AgentSession(bridge, "task", subagent_cap=0)
    session.announce()

    out = bridge.submit(
        session._pre_tool_use(hook_input("Read", file_path="/x"), None, CTX)
    ).result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"
    assert not store.snapshot().approvals


def test_a_spawn_from_inside_a_subagent_counts_against_the_cap(bridge: Bridge) -> None:
    """
    The ceiling is per session, and a sub-agent's own spawn adds to that session's
    population exactly as the root's does. The nested SubagentStart arrives under its
    own agent_id and `_subagent_start` puts it in `_live_subagents` without asking who
    its parent is (measured, scripts/verify_nested_spawn.py), so a nested spawn
    admitted past the ceiling pushes the session over it.

    Refused rather than parked, for the reason every capacity refusal is: a call this
    session has already decided it will not run is not a decision worth interrupting
    someone for.
    """
    session = AgentSession(bridge, "task", subagent_cap=0)
    session.announce()

    nested = _agent_hook("tu-nested")
    nested["agent_id"] = "a-1"
    out = bridge.submit(session._pre_tool_use(nested, None, CTX)).result(timeout=TIMEOUT)

    assert decision_of(out) == "deny"
    assert session._pending_spawns == {}


def test_a_spawn_from_inside_a_subagent_stays_out_of_the_spawn_ledger(bridge: Bridge) -> None:
    """
    The cap and the ledger ask different questions of the same call, which is why two
    predicates read it. The ledger pairs a pending Agent call with the SubagentStart
    that follows it, keyed by role and popped FIFO -- and a nested start is not
    attributable to the parent's entry, so admitting one would hand the wrong
    sub-agent to the wrong approval.

    Below the ceiling the nested call is allowed and the ledger stays empty.
    """
    store = Store()
    session = AgentSession(bridge, "task", subagent_cap=4)
    session.announce()

    nested = _agent_hook("tu-nested")
    nested["agent_id"] = "a-1"
    task = bridge.submit(session._pre_tool_use(nested, None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))

    assert decision_of(task.result(timeout=TIMEOUT)) == "allow"
    assert session._pending_spawns == {}


# -- the session's policy, and its scope --------------------------------------
#
# What a preset *admits* is `gate.classify.classify`'s business and is pinned in
# test_approval.py. What is pinned here is the driver's half: which policy each
# node's call is classified under, and that nothing but the operator ever
# changes which policy a session holds (2026-09-21 -- see the comment at the
# `classify` call site in `_gate_tool_use` for why the automatic version was
# removed).
#
# The two helpers below are the seam between those halves. They replace
# `classify` so that these tests state a fact about the gate rather than about
# whichever preset happens to be filled in -- a behavioural test written against
# the real PERMISSIVE arm would assert nothing on the day that arm is empty, and
# would start silently re-testing `gate/classify.py` on the day it is not.


def _watch_policies(monkeypatch: pytest.MonkeyPatch) -> list[Policy]:
    """
    Record the policy each `classify` call is made under, deciding as usual.

    Calls through to the real function rather than replacing it, so a change to
    `classify`'s signature breaks this loudly instead of being absorbed.
    """
    seen: list[Policy] = []

    def spy(tool_name, tool_input, policy=Policy.STRICT, **scope):  # type: ignore[no-untyped-def]
        seen.append(policy)
        return classify(tool_name, tool_input, policy, **scope)

    monkeypatch.setattr(driver_module, "classify", spy)
    return seen


# The command `_permissive_admits_bash` treats as one the classifier could not
# vouch for. Its text is arbitrary and deliberately so: the stub decides it, not
# `shellscan`, so no test here turns on whether the real table happens to refuse
# any particular string.
UNVERIFIABLE_BASH = "make test 2>&1 | tail -40"


def _permissive_admits_bash(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Stand in for a preset that admits something, without coupling these tests
    to which real command the table happens to admit on any given day.

    The stub decides every `Bash` call itself rather than consulting the real
    table for any of them, and it needs both verdicts: `_bash`'s default
    command auto-approves, and `UNVERIFIABLE_BASH` requires approval, so a test
    can produce a parked Bash deterministically. Deferring either to
    `shellscan` would couple these tests to a table that moves for unrelated
    reasons, and the coupling would be invisible until the row changed.
    Reproducing the table here is equally out: that is `shellscan`'s test
    file's job, and a second copy is a copy to keep true.
    """

    def stub(tool_name, tool_input, policy=Policy.STRICT, **scope):  # type: ignore[no-untyped-def]
        if policy is Policy.PERMISSIVE and tool_name == "Bash":
            if str(tool_input.get("command") or "") == UNVERIFIABLE_BASH:
                return Disposition.REQUIRE_APPROVAL
            return Disposition.AUTO_APPROVE
        return classify(tool_name, tool_input, policy, **scope)

    monkeypatch.setattr(driver_module, "classify", stub)


def _bash(bridge: Bridge, session: AgentSession, command: str = "git status") -> str:
    """The gate's verdict on one root Bash call, run to completion."""
    out = bridge.submit(
        session._pre_tool_use(hook_input("Bash", command=command), None, CTX)
    ).result(timeout=TIMEOUT)
    return decision_of(out)


def test_a_session_is_strict_unless_it_was_launched_otherwise(bridge: Bridge) -> None:
    """
    The default is off, and it is off at the constructor rather than by the
    launcher remembering to pass it. Every existing call site builds a session
    without naming a policy.
    """
    assert AgentSession(bridge, "task").policy is Policy.STRICT


def test_the_gate_classifies_under_the_policy_the_session_holds(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The wiring, asserted where it can be seen. A session holding a policy that
    never reaches `classify` is a dial connected to nothing, and every
    behavioural test of it would pass on the day the preset is still empty.
    """
    seen = _watch_policies(monkeypatch)
    # Headless so the call resolves whichever way the real `classify` decides it:
    # what is asserted is the policy it was decided under, not the decision.
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE, interactive=False)
    session.announce()
    _bash(bridge, session)
    assert seen == [Policy.PERMISSIVE]


def test_a_subagent_inherits_the_roots_policy(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    2026-09-24, reversing 2026-08-11 §4 for this rung. `shellscan` is re-run
    fail-closed against every sub-agent command, so the claim the rung rests on
    is re-established per call and does not weaken with fan-out.

    Asserted on the policy the call is classified under rather than on the
    verdict, because those differ only while a preset admits something, and this
    guarantee must not lapse in the window where none does.
    """
    seen = _watch_policies(monkeypatch)
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE, interactive=False)
    session.announce()

    nested = hook_input("Bash", command="git status")
    nested["agent_id"] = "a-1"
    bridge.submit(session._pre_tool_use(nested, None, CTX)).result(timeout=TIMEOUT)

    assert seen == [Policy.PERMISSIVE]


def test_the_same_command_is_admitted_for_the_root_and_for_a_subagent(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Inheritance from the other side: one command, one session, one verdict, and
    which node asked makes no difference.

    The test above reads the argument `classify` was given, which is what keeps
    it honest while no preset admits anything. This one reads the gate's answer,
    which is what an operator would see.
    """
    _permissive_admits_bash(monkeypatch)
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE, interactive=False)
    session.announce()

    nested = hook_input("Bash", command="git status")
    nested["agent_id"] = "a-1"
    out = bridge.submit(session._pre_tool_use(nested, None, CTX)).result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"

    assert _bash(bridge, session) == "allow"


def test_a_subagent_spawn_still_parks_under_permissive(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The condition the inheritance argument rests on, pinned so a later widening
    of the rung cannot remove it silently.

    2026-08-11 §4's objection was that one approval relaxes the gate for an
    unbounded number of downstream calls. The answer is that the spawn is still
    an approval, so N agents cost N of them and the operator bounds fleet size
    below `subagent_cap`. Auto-approving `Task` here would restore §4's objection
    with nothing left answering it.
    """
    _permissive_admits_bash(monkeypatch)
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE, interactive=False)
    session.announce()

    out = bridge.submit(
        session._pre_tool_use(hook_input("Task", subagent_type="Explore"), None, CTX)
    ).result(timeout=TIMEOUT)
    assert decision_of(out) == "deny"


def test_an_empty_agent_id_is_treated_as_a_subagent_and_not_as_the_root(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Nothing validates `agent_id` -- it is whatever `data.get` returned -- and no
    probe has established whether an empty string is reachable. Under truthiness
    it would read as the root and hand a sub-agent the wider policy, which is the
    one direction this boundary must not fail in.

    **No rung on today's ladder makes that observable.** `STRICT` is the only one
    that does not inherit, and narrowing `STRICT` to `STRICT` is a no-op, so
    `_policy_for` returns the same value down both arms for every policy that
    exists (2026-09-24). The non-inheriting rung is supplied here rather than
    waiting for a fourth one to be added, because the `is not None` this pins is
    what that rung would arrive to and there would otherwise be nothing holding
    it in place.
    """
    monkeypatch.setattr(driver_module, "inherits_to_subagents", lambda policy: False)
    _permissive_admits_bash(monkeypatch)
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE, interactive=False)
    session.announce()

    anonymous = hook_input("Bash", command="git status")
    anonymous["agent_id"] = ""
    out = bridge.submit(session._pre_tool_use(anonymous, None, CTX)).result(timeout=TIMEOUT)

    assert decision_of(out) == "deny"


def test_nothing_but_the_operator_changes_the_policy(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    2026-08-11 §3 specified an automatic end to a relaxed phase, on the first
    call the policy would not admit. That was reversed on 2026-09-21, by §3's
    own argument: it rejects a time box and a call-count box because "both
    expire for reasons the operator cannot see", and an automatic revoke is
    that same class of event -- the operator did not choose it and could not
    see it happen.

    This replaces the whole family of tests this file used to have for the
    automatic version -- one per shape of call that supposedly ended the
    phase. There is no longer a shape of call that does, so there is one test
    walking every shape this session can produce and asserting that none of
    them touch `.policy`. `subagent_cap=0` throughout, so the capacity-refusal
    case is reachable without a second session; nothing else here spawns, so
    the cap costs nothing.
    """
    _permissive_admits_bash(monkeypatch)
    store = Store()
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE, subagent_cap=0)
    session.announce()

    assert _bash(bridge, session) == "allow"
    assert session.policy is Policy.PERMISSIVE

    # A Bash the allowlist could not verify. `shellscan` refuses every
    # pipeline (08-11 §2 scope (b)) and has no verdict meaning "this command
    # acts", so this parks for a reason unrelated to whether the session has
    # started acting.
    unverifiable = bridge.submit(
        session._pre_tool_use(hook_input("Bash", command=UNVERIFIABLE_BASH), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    assert session.policy is Policy.PERMISSIVE
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    unverifiable.result(timeout=TIMEOUT)
    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert session.policy is Policy.PERMISSIVE

    # A Write: the clearest act in the design, and the call the operator was
    # actually present for. Approving it is not evidence the session should be
    # trusted with more, and nothing here reads it as such.
    write = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path="/tmp/x", content="y"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    assert session.policy is Policy.PERMISSIVE
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    write.result(timeout=TIMEOUT)
    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert session.policy is Policy.PERMISSIVE

    # A message to another agent. It changes what that agent does next, which
    # is why `REVIEW` gates the send rather than the read -- and gating it is
    # not the same fact as ending this session's own phase.
    message = bridge.submit(
        session._pre_tool_use(
            hook_input("mcp__pptmstr__post_concern", to="lead", subject="s", body="b"),
            None,
            CTX,
        )
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    assert session.policy is Policy.PERMISSIVE
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    message.result(timeout=TIMEOUT)
    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert session.policy is Policy.PERMISSIVE

    # A sub-agent's own Write. Classified under STRICT regardless of the
    # root's policy (`test_a_subagent_does_not_inherit_the_roots_policy`), so
    # it was never going to touch the root's -- confirmed rather than assumed.
    nested = hook_input("Write", file_path="/tmp/y", content="z")
    nested["agent_id"] = "a-1"
    nested_call = bridge.submit(session._pre_tool_use(nested, None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=False))
    nested_call.result(timeout=TIMEOUT)
    pump(store, bridge, lambda: not store.snapshot().approvals)
    assert session.policy is Policy.PERMISSIVE

    # A spawn refused by the cap, denied before `classify` ever runs
    # (2026-09-03 §7's ordering) -- never classified under any policy at all,
    # and still no touch to `.policy`.
    capped = bridge.submit(session._pre_tool_use(_agent_hook("tu-capped"), None, CTX)).result(
        timeout=TIMEOUT
    )
    assert decision_of(capped) == "deny"
    assert session.policy is Policy.PERMISSIVE


def test_the_operator_can_narrow_the_policy_at_any_time(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The one termination that exists now. Nothing about it changed except that
    it is no longer racing an automatic one: the operator narrows directly,
    at any point, and there is no boundary call to wait for because nothing
    ends the phase on its own.
    """
    _permissive_admits_bash(monkeypatch)
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE)
    session.announce()

    assert _bash(bridge, session) == "allow"
    session.revoke_policy()
    session.revoke_policy()  # idempotent; a second click is not an error

    assert session.policy is Policy.STRICT
    store = Store()
    parked = bridge.submit(session._pre_tool_use(hook_input("Bash", command="ls"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    parked.result(timeout=TIMEOUT)


def test_the_operator_can_widen_the_policy_at_any_time(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The half of the 2026-09-21 reversal that a narrow-only dial could not have
    given the operator. Under the old design a session narrowed once -- by the
    gate automatically, or by the operator -- had no way back except starting
    a new session, because every widening happened at launch. Removing the
    automatic narrowing made that survivable for a session that is never
    narrowed; it did nothing for one that is. `set_policy` closes it: the
    operator's control now moves in both directions, at any point in a
    session's life, not only at the start of one.
    """
    seen = _watch_policies(monkeypatch)
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    initial = session.policy
    assert initial is Policy.STRICT

    # STRICT parks a command PERMISSIVE would auto-approve.
    parked = bridge.submit(session._pre_tool_use(hook_input("Bash", command="ls"), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=True))
    parked.result(timeout=TIMEOUT)
    pump(store, bridge, lambda: not store.snapshot().approvals)

    session.set_policy(Policy.PERMISSIVE)
    session.set_policy(Policy.PERMISSIVE)  # idempotent; a second click is not an error
    assert session.policy is Policy.PERMISSIVE

    assert _bash(bridge, session) == "allow"
    assert Policy.PERMISSIVE in seen


# -- another session's records ---------------------------------------------------


def _another_sessions_log() -> str:
    from pptmstr import sessionfile

    return str(sessionfile.root() / "22222222-aaaa-4bbb-8ccc-000000000002" / "output.log")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("Read", lambda log: {"file_path": log}),
        ("NotebookRead", lambda log: {"notebook_path": log}),
        ("Grep", lambda log: {"pattern": "token", "path": log}),
        ("Glob", lambda log: {"pattern": log.replace("output.log", "*")}),
    ],
)
def test_a_read_of_another_sessions_records_waits_for_the_operator(
    bridge: Bridge, tool: str, arguments: Callable[[str], dict[str, object]]
) -> None:
    """
    The wiring: the hook a real call arrives at parks it, the row the operator
    answers from says what it reads, and the operator's yes is still a yes.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()

    waiting = bridge.submit(
        session._pre_tool_use(hook_input(tool, **arguments(_another_sessions_log())), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    assert pending.tool_name == tool
    assert "session's records · " in pending.summary
    bridge.resolve(pending.id, Decision(approved=True))
    assert decision_of(waiting.result(timeout=TIMEOUT)) == "allow"


@pytest.mark.parametrize("policy", list(Policy))
def test_a_read_of_another_sessions_records_is_refused_where_nobody_is_asked(
    bridge: Bridge, policy: Policy
) -> None:
    """
    On every rung, the unattended one included: with no operator to ask, the
    read does not run.
    """
    session = AgentSession(bridge, "task", interactive=False, policy=policy)

    out = bridge.submit(
        session._pre_tool_use(hook_input("Read", file_path=_another_sessions_log()), None, CTX)
    ).result(timeout=TIMEOUT)

    assert decision_of(out) == "deny"
    assert bridge.parked_count == 0


def test_a_permissive_shell_read_of_another_sessions_records_parks(bridge: Bridge) -> None:
    """
    An uncontained session has no sandbox, so this gate is all there is between
    an admitted `cat` and the file.
    """
    store = Store()
    session = AgentSession(bridge, "task", policy=Policy.PERMISSIVE)
    session.announce()
    assert _bash(bridge, session) == "allow"

    waiting = bridge.submit(
        session._pre_tool_use(
            hook_input("Bash", command=f"cat {_another_sessions_log()}"), None, CTX
        )
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    assert "session's records · cat " in store.snapshot().approvals[0].summary
    bridge.resolve(store.snapshot().approvals[0].id, Decision(approved=False, reason="no"))
    assert decision_of(waiting.result(timeout=TIMEOUT)) == "deny"


def _own_log(session: AgentSession) -> str:
    from pptmstr import sessionfile

    return str(sessionfile.root() / session.session_id / "commands" / "c1" / "output.log")


@pytest.mark.parametrize("policy", list(Policy))
def test_a_session_reads_its_own_records_without_being_asked(
    bridge: Bridge, policy: Policy
) -> None:
    """
    The gate tells the session's directory from another's by the id the driver
    holds, so this is the test that the driver hands it over: without it nothing
    under the root is the caller's, and the log `read_commands` names would park.
    """
    session = AgentSession(bridge, "task", interactive=False, policy=policy)

    out = bridge.submit(
        session._pre_tool_use(hook_input("Read", file_path=_own_log(session)), None, CTX)
    ).result(timeout=TIMEOUT)

    assert decision_of(out) == "allow"


def test_a_relative_read_is_measured_from_the_sessions_directory_not_the_payloads(
    bridge: Bridge, tmp_path: Path
) -> None:
    """
    `hook_input` says the call came from `/tmp`. The session was launched in
    another session's records, which is where `output.log` is read from.
    """
    from pptmstr import sessionfile

    theirs = sessionfile.root() / "22222222-aaaa-4bbb-8ccc-000000000002"
    theirs.mkdir(parents=True)
    inside = AgentSession(bridge, "task", interactive=False, cwd=str(theirs))
    outside = AgentSession(bridge, "task", interactive=False, cwd=str(tmp_path))

    def read(session: AgentSession) -> str:
        call = session._pre_tool_use(hook_input("Read", file_path="output.log"), None, CTX)
        return decision_of(bridge.submit(call).result(timeout=TIMEOUT))

    assert read(inside) == "deny"
    assert read(outside) == "allow"


@pytest.mark.parametrize(
    ("policy", "nobody"),
    [
        (Policy.STRICT, "no operator is attached"),
        (Policy.PERMISSIVE, "no operator is attached"),
        (Policy.AUTONOMOUS, "unattended by choice"),
    ],
)
def test_the_refusal_names_the_records_and_not_an_unrecognised_tool(
    bridge: Bridge, policy: Policy, nobody: str
) -> None:
    """
    Under the unattended rung the standing reason tells the agent to use a tool
    this build recognises. The tool here is `Read`; what was refused is the path.
    """
    session = AgentSession(bridge, "task", interactive=False, policy=policy)

    out = bridge.submit(
        session._pre_tool_use(hook_input("Read", file_path=_another_sessions_log()), None, CTX)
    ).result(timeout=TIMEOUT)

    reason = reason_of(out)
    assert decision_of(out) == "deny"
    assert "another session's records" in reason and nobody in reason
    assert session.session_id in reason
    assert "does not recognise" not in reason


def test_the_parked_row_says_another_sessions_once_the_driver_names_its_own(
    bridge: Bridge,
) -> None:
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()

    waiting = bridge.submit(
        session._pre_tool_use(hook_input("Read", file_path=_another_sessions_log()), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    assert pending.summary.startswith("another session's records · Read ")
    bridge.resolve(pending.id, Decision(approved=False, reason="no"))
    waiting.result(timeout=TIMEOUT)


# -- writes into the records -----------------------------------------------------
#
# pptmstr reads its records back as the truth about a session: a forged `end.json`
# changes what the operator is shown and what a restart restores. So no rung lets a
# write under either records root through unasked, the writer's own directory
# included. Under the unattended rung "asked" is nobody, and the write is refused.

THEIRS = "22222222-aaaa-4bbb-8ccc-000000000002"

_WRITES: list[tuple[str, Callable[[str], dict[str, object]]]] = [
    ("Write", lambda path: {"file_path": path, "content": "{}"}),
    ("Edit", lambda path: {"file_path": path, "old_string": "a", "new_string": "b"}),
    ("MultiEdit", lambda path: {"file_path": path, "edits": []}),
    ("NotebookEdit", lambda path: {"notebook_path": path, "new_source": ""}),
]


def _record_targets(session: AgentSession) -> dict[str, str]:
    from pptmstr import boardsync, sessionfile

    root = sessionfile.root()
    return {
        "own": str(root / session.session_id / "commands" / "x" / "end.json"),
        "other": str(root / THEIRS / "commands" / "x" / "end.json"),
        "legacy": str(boardsync.legacy_root() / THEIRS / "000001.json"),
        "own legacy": str(boardsync.legacy_root() / session.session_id / "000001.json"),
    }


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("where", ["home", "project"])
def test_no_rung_lets_a_write_into_the_records_through_unasked(
    bridge: Bridge,
    policy: Policy,
    where: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A session started in the home directory has the records inside the
    directory its writes are bounded to, so the write bound alone lets the
    unattended rung write any session's `end.json`, its own among them.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    project = tmp_path / "Source" / "proj"
    project.mkdir(parents=True)
    cwd = tmp_path if where == "home" else project
    session = AgentSession(bridge, "task", interactive=False, policy=policy, cwd=str(cwd))

    for target, path in _record_targets(session).items():
        for tool, arguments in _WRITES:
            out = bridge.submit(
                session._pre_tool_use(hook_input(tool, **arguments(path)), None, CTX)
            ).result(timeout=TIMEOUT)
            assert decision_of(out) == "deny", (target, tool)
    assert bridge.parked_count == 0


def test_a_write_into_the_records_parks_with_the_row_saying_whose_they_are(
    bridge: Bridge,
) -> None:
    """
    The wiring: the hook hands `classify` and `summarize` the session's own
    directory, the write parks, and the operator's yes is still a yes.
    """
    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    own = _record_targets(session)["own"]

    waiting = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path=own, content="{}"), None, CTX)
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))

    pending = store.snapshot().approvals[0]
    assert pending.summary.startswith("pptmstr's own records · Write ")
    bridge.resolve(pending.id, Decision(approved=True))
    assert decision_of(waiting.result(timeout=TIMEOUT)) == "allow"


# -- the dial's probes -----------------------------------------------------------


def test_the_kept_probe_answers_are_the_classifiers_on_every_rung(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr.ui import widgets

    monkeypatch.chdir(tmp_path)
    widgets._gate_answers.cache_clear()
    for policy in Policy:
        kept = widgets._gate_answers(policy)
        for (label, tool, arguments), (kept_label, got) in zip(
            widgets._GATE_PROBES, kept, strict=True
        ):
            assert kept_label == label
            assert got is classify(tool, arguments, policy), (policy, label)
            assert got is classify(tool, arguments, policy, cwd=widgets._PROBE_CWD)
        assert widgets._gate_answers(policy) is kept


def test_the_probes_do_not_depend_on_where_pptmstr_was_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Started in the home directory, this process's directory contains the
    records and the links' conversations, and an admitted shell read run there
    is a read of them: refused outright, because no session reads a link by path.
    """
    from pptmstr.ui import widgets

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    widgets._gate_answers.cache_clear()

    assert classify("Bash", {"command": "git status"}, Policy.PERMISSIVE) is Disposition.DENY
    assert widgets.gate_adds(Policy.PERMISSIVE) == ("shell reads",)
    widgets._gate_answers.cache_clear()


def test_the_probes_ask_the_classifier_once_per_rung(monkeypatch: pytest.MonkeyPatch) -> None:
    from pptmstr.ui import widgets

    asked: list[Policy] = []

    def counted(tool: str, arguments: object, policy: Policy, **kw: object) -> Disposition:
        asked.append(policy)
        return classify(tool, arguments, policy, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(widgets, "classify", counted)
    widgets._gate_answers.cache_clear()
    for _frame in range(3):
        widgets.gate_adds(Policy.PERMISSIVE)
        widgets.gate_parks(Policy.PERMISSIVE)

    assert asked == [Policy.PERMISSIVE] * len(widgets._GATE_PROBES)
    widgets._gate_answers.cache_clear()


@pytest.mark.parametrize(
    ("policy", "nobody"),
    [
        (Policy.STRICT, "no operator is attached"),
        (Policy.AUTONOMOUS, "unattended by choice"),
    ],
)
def test_a_refused_write_into_the_records_names_them_and_not_an_unrecognised_tool(
    bridge: Bridge, policy: Policy, nobody: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    session = AgentSession(bridge, "task", interactive=False, policy=policy, cwd=str(tmp_path))
    own = _record_targets(session)["own"]

    out = bridge.submit(
        session._pre_tool_use(hook_input("Write", file_path=own, content="{}"), None, CTX)
    ).result(timeout=TIMEOUT)

    reason = reason_of(out)
    assert decision_of(out) == "deny"
    assert "pptmstr's own records" in reason and nobody in reason and own in reason
    assert "does not recognise" not in reason


def test_every_review_tool_is_released_under_autonomous() -> None:
    """
    ``classify``'s docstring says that under ``AUTONOMOUS`` every call but the
    listed ``REQUIRE_APPROVAL`` and ``DENY`` arms auto-approves. That is true only
    while ``REVIEW`` is a subset of ``AUTONOMOUS_AUTO``: a tool added to the one
    and not the other would park under the mode with the docstring still saying
    it cannot.
    """
    from pptmstr.gate.tools import AUTONOMOUS_AUTO, REVIEW

    missing = sorted(REVIEW - AUTONOMOUS_AUTO)
    assert not missing, (
        f"{missing} are in REVIEW and not AUTONOMOUS_AUTO, so classify's docstring"
        " (pptmstr/gate/classify.py, 'every other call auto-approves') is false"
    )


@pytest.mark.parametrize("policy", list(Policy))
def test_a_contract_sent_to_another_lead_parks_where_a_peer_message_does(policy: Policy) -> None:
    """
    The contract plan's R11: publishing is gated like ``send_to_peer``, by the
    sender's rung, and a forward is the same send made by the forwarder (R10).
    Reading and confirming are classified as ``read_peer_messages`` is. Held per
    rung against the tool each is gated like, so neither can drift from it, and
    against the dispositions themselves, so a change to ``send_to_peer`` cannot
    carry the contract tools with it unseen.
    """
    from pptmstr.bus import qualified

    def disposition(name: str) -> Disposition:
        return classify(qualified(name), {}, policy)

    sent = Disposition.AUTO_APPROVE if policy is Policy.AUTONOMOUS else Disposition.REQUIRE_APPROVAL
    assert disposition("send_to_peer") is sent
    assert disposition("publish_contract") is sent
    assert disposition("forward_contract") is sent
    assert disposition("read_peer_messages") is Disposition.AUTO_APPROVE
    assert disposition("read_contract") is Disposition.AUTO_APPROVE
    assert disposition("confirm_contract") is Disposition.AUTO_APPROVE


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize(
    ("into", "writes"),
    [(None, False), ("vendor/api", True), ("", True), (7, True)],
    ids=["absent", "path", "blank", "not-text"],
)
def test_a_contract_read_that_copies_files_parks_where_a_write_does(
    policy: Policy, into: object, writes: bool
) -> None:
    """
    ``read_contract`` with ``into`` copies a version's files into the caller's
    tree, so on every rung it meets what the caller's own ``Write`` there
    meets: parked on ``STRICT`` and ``PERMISSIVE``, released under
    ``AUTONOMOUS``. Without ``into`` it hands text only and is automatic.
    "Names ``into``" is the handler's reading -- anything but absent or None
    -- so a value the handler then refuses parks too.
    """
    from pptmstr.bus import qualified

    args: dict[str, object] = {"channel": "brand", "name": "api"}
    if into is not None:
        args["into"] = into
    write = classify("Write", {"file_path": "/w/vendor/api/x", "content": "x"}, policy, cwd="/w")
    got = classify(qualified("read_contract"), args, policy, cwd="/w")
    if writes:
        assert got is write
        assert got is (
            Disposition.AUTO_APPROVE
            if policy is Policy.AUTONOMOUS
            else Disposition.REQUIRE_APPROVAL
        )
    else:
        assert got is Disposition.AUTO_APPROVE
    # An explicit None is what absent is to the handler.
    assert classify(qualified("read_contract"), {**args, "into": None}, policy) is (
        Disposition.AUTO_APPROVE
    )


@pytest.mark.parametrize("policy", list(Policy))
def test_a_pause_parks_where_a_peer_message_does(policy: Policy) -> None:
    """
    ``pause_link`` puts text on a link that the other lead reads, so it is
    gated as ``send_to_peer`` is: seen on a reviewed rung, and released under
    ``AUTONOMOUS``, where an unlisted tool would park for an absent operator.
    Held against ``send_to_peer`` and against the dispositions themselves, for
    a set and a lift alike.
    """
    from pptmstr.bus import qualified

    sent = Disposition.AUTO_APPROVE if policy is Policy.AUTONOMOUS else Disposition.REQUIRE_APPROVAL
    assert classify(qualified("send_to_peer"), {}, policy) is sent
    for args in (
        {"channel": "brand", "paused": "me", "trigger": "t"},
        {"channel": "brand", "lift": True},
    ):
        assert classify(qualified("pause_link"), args, policy) is sent


# -- run_granted --------------------------------------------------------------------


@pytest.mark.parametrize("policy", list(Policy))
def test_a_granted_run_is_let_through_on_every_rung_for_the_store_to_judge(
    policy: Policy,
) -> None:
    """
    The operator's read of a granted run is the grant they typed at launch, so the
    call is not parked for a second one, on any rung: parked, it would wait on a
    person nobody expects, and an unattended session has none. What it lets
    through is a call and not a run -- the store starts one only against a grant
    armed for the asker's session (``tests/test_commandbus.py``) -- whatever the
    call says it names.
    """
    for tool_input in ({"grant": 1, "values": {"number": "1"}}, {"grant": "anything"}, {}):
        assert classify("mcp__pptmstr__run_granted", tool_input, policy) is Disposition.AUTO_APPROVE


def test_only_the_bus_run_granted_is_let_through() -> None:
    """A connector's tool of the same name is reviewed as any connector's is."""
    assert classify("mcp__other__run_granted", {}) is Disposition.REQUIRE_APPROVAL


# -- a publish's file sizes ---------------------------------------------------------


def test_a_publishs_sizes_are_measured_where_the_handler_places_each_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``gate.park.contract_sizes`` places each path as ``bus._given_path`` does:
    relative to the session's directory, ``~`` expanded, symlinks followed by
    the stat. Anything it cannot size as a regular file is None, which the row
    says cannot be read. Keyed by the path exactly as given.
    """
    from pptmstr.gate.park import contract_sizes
    from pptmstr.gate.tools import PEER_PUBLISH_TOOL

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "h.txt").write_bytes(b"h" * 7)
    (tmp_path / "a.yaml").write_bytes(b"x" * 5000)
    (tmp_path / "dir").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "a.yaml")
    (tmp_path / "dangling").symlink_to(tmp_path / "gone")
    files = [
        "a.yaml",
        str(tmp_path / "a.yaml"),
        "~/h.txt",
        "link",
        "missing",
        "dir",
        "dangling",
        "nul\x00",
        3,
    ]
    sizes = contract_sizes(PEER_PUBLISH_TOOL, {"files": files}, cwd=str(tmp_path))
    assert sizes == {
        "a.yaml": 5000,
        str(tmp_path / "a.yaml"): 5000,
        "~/h.txt": 7,
        "link": 5000,
        "missing": None,
        "dir": None,
        "dangling": None,
        "nul\x00": None,
    }
    # Only a publish is measured, and only a list of files.
    assert contract_sizes("Write", {"files": ["a.yaml"]}, cwd=str(tmp_path)) is None
    assert contract_sizes(PEER_PUBLISH_TOOL, {"files": "a.yaml"}, cwd=str(tmp_path)) is None


def test_a_parked_publish_shows_its_sizes_at_park_and_after_the_store_composes_it_again(
    bridge: Bridge, tmp_path: Path
) -> None:
    """
    The driver measures once at park and holds the reading on the record
    (``PendingApproval.measured``); the store composes a publish's row again
    from the call whenever a link changes (``store.approvals._peer_row``), and
    the sizes must survive that, or the row the operator approves from loses
    what it sends and how big under their eye. The call itself carries no
    sizes: ``raw_args`` is what the agent sent.
    """
    from pptmstr.gate.tools import PEER_PUBLISH_TOOL
    from pptmstr.intents import AgentSpawned, ChannelClosed, ChannelLinked
    from pptmstr.store import _apply

    (tmp_path / "a").write_bytes(b"x" * 5000)
    store = Store()
    session = AgentSession(bridge, "task", policy=Policy.STRICT, cwd=str(tmp_path))
    session.announce()
    pump(store, bridge, lambda: session.node_id in store.snapshot().nodes)
    store.apply_all(
        [
            AgentSpawned(
                node_id=("z", None), parent=None, task="t", model="m", started_at=0.0, cwd="/w"
            ),
            ChannelLinked("k1", "brand", frozenset({session.session_id, "z"}), "c", 1.0),
        ]
    )
    files = ["a", "gone"]
    assert classify(PEER_PUBLISH_TOOL, {"files": files}, Policy.STRICT) is (
        Disposition.REQUIRE_APPROVAL
    )

    task = bridge.submit(
        session._pre_tool_use(
            hook_input(PEER_PUBLISH_TOOL, channel="brand", name="api", files=files), None, CTX
        )
    )
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    pending = store.snapshot().approvals[0]

    sized = ': 2 file(s) "a" 4.9 KB, "gone" cannot be read'
    assert pending.measured == {"a": 5000, "gone": None}
    # The store composed the row again on the call's arrival, naming the lead.
    assert pending.summary.startswith("publish api to the lead on #brand (session z")
    assert pending.summary.endswith(sized), pending.summary
    assert pending.raw_args["files"] == files
    assert "measured" not in pending.raw_args and "sizes" not in pending.raw_args

    # A link that changes rewrites the row, and the sizes are still on it as far
    # as the row's width holds them. The file changing after the park does not
    # change them: they are the park's.
    (tmp_path / "a").write_bytes(b"x")
    snap, _ = _apply(store.snapshot(), ChannelClosed("k1", 2.0), 2.0)
    closed = snap.nodes[session.node_id].pending[0]
    assert closed.summary.startswith(
        'publish api to the lead on #brand (it reaches no lead now): 2 file(s) "a" 4.9 KB, '
    ), closed.summary
    assert closed.measured is pending.measured
    assert closed.raw_args is pending.raw_args

    assert bridge.resolve(pending.id, Decision(approved=False, reason="no"))
    task.result(timeout=TIMEOUT)


def test_a_publish_row_says_an_unreadable_file_cannot_be_read(tmp_path: Path) -> None:
    """
    What ``contract_sizes`` could not size is on the row as such, and a size
    the park measured is on it beside its file; the row the driver composes
    with the reading is the one ``compose`` gives with it, so the store's
    re-compose cannot say otherwise.
    """
    from pptmstr.gate.park import contract_sizes, summary_of
    from pptmstr.gate.rows import compose
    from pptmstr.gate.tools import PEER_PUBLISH_TOOL

    (tmp_path / "small").write_bytes(b"x" * 12)
    (tmp_path / "dir").mkdir()
    args = {"channel": "brand", "name": "api", "files": ["small", "dir", "gone"]}
    measured = contract_sizes(PEER_PUBLISH_TOOL, args, cwd=str(tmp_path))
    row = summary_of(PEER_PUBLISH_TOOL, args, 300, cwd=str(tmp_path), measured=measured)
    assert row.text == (
        'publish api to the lead on #brand: 3 file(s) "small" 12 B, '
        '"dir" cannot be read, "gone" cannot be read'
    )
    assert row == compose(PEER_PUBLISH_TOOL, args, 300, sizes=measured)
    # With no reading, the row names the files and claims no size.
    assert summary_of(PEER_PUBLISH_TOOL, args, 300, cwd=str(tmp_path)).text == (
        'publish api to the lead on #brand: 3 file(s) "small", "dir", "gone"'
    )


# -- a request for a session (S4, S5) ----------------------------------------------

_ASKED = {
    "branch": "feat-x",
    "task": "Build X.\nEverything it needs to know.",
    "reason": "independent work",
}


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize(
    "args",
    [
        _ASKED,
        {},
        {**_ASKED, "dry_run": True, "channel": "brand", "into": "x", "reason": "r"},
    ],
)
def test_a_request_for_a_session_needs_approval_on_every_rung(
    policy: Policy, args: dict[str, object]
) -> None:
    """
    S5: in no table, so no rung releases it -- ``AUTONOMOUS`` included, which
    releases the whole of ``REVIEW``. The arguments that turn other bus calls
    into reads or dry runs change nothing here.
    """
    from pptmstr.gate.tools import AUTO, AUTONOMOUS_AUTO, BUS_AUTO, REVIEW, SESSION_REQUEST_TOOL

    assert classify(SESSION_REQUEST_TOOL, args, policy) is Disposition.REQUIRE_APPROVAL
    assert SESSION_REQUEST_TOOL not in AUTO | BUS_AUTO | REVIEW | AUTONOMOUS_AUTO


@pytest.mark.parametrize(
    ("policy", "interactive", "why"),
    [
        (Policy.AUTONOMOUS, True, "running unattended by choice"),
        (Policy.STRICT, False, "no operator is attached"),
        (Policy.AUTONOMOUS, False, "running unattended by choice"),
    ],
)
def test_a_request_nobody_can_approve_is_refused_in_its_own_words(
    bridge: Bridge, policy: Policy, interactive: bool, why: str
) -> None:
    """
    Not the generic sentence, which says the calls still needing approval under
    ``AUTONOMOUS`` are ones this build does not recognise: this one it knows.
    """
    from pptmstr.launchrequest import QUALIFIED

    session = AgentSession(bridge, "task", policy=policy, interactive=interactive, containment="{}")
    out = bridge.submit(session._pre_tool_use(hook_input(QUALIFIED, **_ASKED), None, CTX)).result(
        timeout=TIMEOUT
    )
    said = reason_of(out)
    assert decision_of(out) == "deny"
    assert bridge.parked_count == 0
    assert "request_session is refused: a new session is started only by the operator" in said
    assert why in said
    assert "does not recognise" not in said
    assert "Say in your result what session you would have asked for" in said


def _released(
    bridge: Bridge, decision: Callable[[str], Decision], args: dict[str, object]
) -> tuple[dict[str, object], str, dict[str, object]]:
    """
    Park a request for a session on an attended ``STRICT`` session, answer it
    with ``decision(pending_id)``, and return what the gate released, the
    park's id and the arguments the model sent.
    """
    from pptmstr.launchrequest import QUALIFIED

    store = Store()
    session = AgentSession(bridge, "task")
    session.announce()
    pump(store, bridge, lambda: bool(store.snapshot().nodes))
    task = bridge.submit(session._pre_tool_use(hook_input(QUALIFIED, **args), None, CTX))
    pump(store, bridge, lambda: bool(store.snapshot().approvals))
    pending = store.snapshot().approvals[0]
    assert bridge.resolve(pending.id, decision(pending.id))
    out = task.result(timeout=TIMEOUT)
    assert decision_of(out) == "allow"
    return dict(updated_input_of(out)), pending.id, args


def test_the_single_approve_stamps_its_seen_instant_and_the_park_into_the_release(
    bridge: Bridge,
) -> None:
    """
    A model that wrote the three stamps itself gains nothing: each is
    overwritten with what the gate knows. ``_asked`` is the model's own
    arguments, its forged stamps left out, and the release is the operator's edit.
    """
    from pptmstr.launchrequest import ASKED_KEY, REQUEST_KEY, SEEN_AT_KEY

    forged = {**_ASKED, SEEN_AT_KEY: 1.0, REQUEST_KEY: "s-forged", ASKED_KEY: {"x": 1}}
    edit = {**_ASKED, "policy": "permissive"}
    released, pending_id, sent = _released(
        bridge, lambda _: Decision(approved=True, edited_args=edit, seen_at=99.5), forged
    )

    assert released[SEEN_AT_KEY] == 99.5
    assert released[REQUEST_KEY] == pending_id != "s-forged"
    assert released[ASKED_KEY] == _ASKED
    assert released["policy"] == "permissive"
    assert released["_edited"] is True


def test_an_approve_that_saw_nothing_releases_a_request_with_no_seen_instant(
    bridge: Bridge,
) -> None:
    """
    A batch approve, or anything else that resolves the park without the row's
    single approve, carries no seen instant; a forged one does not survive it.
    """
    from pptmstr.launchrequest import SEEN_AT_KEY

    released, _, _ = _released(
        bridge, lambda _: Decision(approved=True), {**_ASKED, SEEN_AT_KEY: 12345.0}
    )
    assert released[SEEN_AT_KEY] is False


def test_the_auto_path_would_stamp_a_request_unseen(bridge: Bridge) -> None:
    """
    No rung admits the call today; were one to, the stamp it went out with says
    nobody saw it, over whatever the model wrote.
    """
    from pptmstr.launchrequest import QUALIFIED, REQUEST_KEY, SEEN_AT_KEY

    session = AgentSession(bridge, "task")
    stamped = session._stamp_bus_call(
        QUALIFIED, {**_ASKED, SEEN_AT_KEY: 5.0, REQUEST_KEY: "r-1"}, ("s1", None)
    )
    assert stamped is not None
    assert stamped[SEEN_AT_KEY] is False and stamped[REQUEST_KEY] is None
