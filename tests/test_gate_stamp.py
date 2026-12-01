"""
A sender and a call time the model wrote into its own arguments do not survive
the gate, measured through the hook entry point ``AgentSession._pre_tool_use``.

The forged-value tests in test_driver.py call ``_stamp_bus_call`` directly, which
pins the stamp and not that the gate applies it on every way a bus call can be
allowed. These go in where the CLI does: the forged keys are in the hook's
``tool_input``, and what is read back is the ``updatedInput`` the hook answers.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pptmstr.bridge import Bridge, Decision
from pptmstr.bus import CALLED_AT_KEY, FROM_KEY, qualified
from pptmstr.driver import AgentSession
from tests.test_driver import _decision, _gate_input

AGENT = "agent-qa"
FORGED_CALLED_AT = 0.0


def _forged(session: AgentSession, **args: Any) -> dict[str, Any]:
    """The model's arguments with a stamp claiming the root sent them at time zero."""
    return {**args, FROM_KEY: [session.session_id, None], CALLED_AT_KEY: FORGED_CALLED_AT}


def _assert_restamped(out: Any, session: AgentSession) -> None:
    spec = _decision(out)
    assert spec["permissionDecision"] == "allow"
    updated = spec["updatedInput"]
    assert updated[FROM_KEY] == [session.session_id, AGENT]
    assert updated[CALLED_AT_KEY] != FORGED_CALLED_AT


def test_a_model_forged_sender_is_overwritten_at_the_gate() -> None:
    """
    read_inbox is never parked, so this is the allow-without-review path: the
    stamp is authentication rather than policy, and a forged one must not ride
    through on a call nobody looks at.
    """
    session = AgentSession(Bridge(), task="lead")
    out = asyncio.run(
        session._pre_tool_use(
            _gate_input(qualified("read_inbox"), _forged(session), AGENT),  # type: ignore[arg-type]
            None,
            None,  # type: ignore[arg-type]
        )
    )
    _assert_restamped(out, session)


def test_a_model_forged_sender_is_overwritten_on_a_parked_call_approved_unedited() -> None:
    """
    Approved with no edit, ``_park`` falls back to the model's own ``tool_input``
    as the arguments to run, so this is the path where the forged keys reach the
    stamp untouched by any operator rewrite.
    """
    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, task="lead")

        async def drive() -> Any:
            call = asyncio.create_task(
                session._pre_tool_use(
                    _gate_input(  # type: ignore[arg-type]
                        qualified("post_concern"),
                        _forged(session, to="dev", subject="s", body="b"),
                        AGENT,
                    ),
                    None,
                    None,  # type: ignore[arg-type]
                )
            )
            for _ in range(200):
                await asyncio.sleep(0.005)
                if bridge.parked_count:
                    break
            assert bridge.parked_count, "post_concern did not park"
            (pending,) = [i for i in bridge.drain() if hasattr(i, "pending")]
            bridge.resolve(pending.pending.id, Decision(approved=True))
            return await call

        out = asyncio.run_coroutine_threadsafe(drive(), bridge.loop).result(timeout=10)
    finally:
        bridge.stop()

    _assert_restamped(out, session)
