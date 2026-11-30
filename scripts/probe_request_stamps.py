#!/usr/bin/env python3
"""
Do the gate's out-of-schema stamps on ``request_session`` reach its handler?

``bus.request_session`` refuses any call without a numeric ``_seen_at`` and a
park id under ``_request_id``. Neither is in the tool's schema: the gate adds
them, with ``_asked`` and ``bus.EDITED_KEY``, through ``updatedInput``
(``driver.AgentSession._stamp_bus_call``). ``scripts/verify_message_bus.py``
measured that one flat string key added that way arrives on a bare SDK server;
whether these keys -- a float, a park id, a nested object, a bool -- arrive
through the real driver, gate and bus server is the claim this run makes. If
the CLI drops them, every request is refused UNSEEN: closed, and dead.

One real session on the cheapest model, through the real ``AgentSession``,
``Bridge`` and ``Store``, at ``Policy.STRICT`` so every call parks. The loop
below is the frame loop with the UI taken out. A parked ``request_session`` is
approved through ``ui.review.resolve`` with ``unread=False``, as the call's own
row does: a pane reports its body whole on every frame, and the one approve is
pressed on the first frame past ``ARM_DELAY_S`` of that unbroken run (S12's
dwell, which refuses an earlier press as ``TOO_SOON``); the second such call is
approved with an edit to its ``reason``. Every other parked call is refused, so
the model changes nothing.

The third call is approved with an edit that adds a ``links`` entry which is an
object -- ``{"session", "charter"}``, the shape an operator adds on the row
(``launchrequest.ToSession``) -- naming the requester's own session, the one
session sure to be running. The tool's schema allows a string or an object
there; whether the CLI validates an edited ``updatedInput`` against it, or
keeps an array of objects intact, is the second claim this run makes. Its
verdict compares the ``links`` the handler received with the ``links`` the
edit sent.

Recorded, from the wire and not from the model's narration:

- what the gate returned as ``updatedInput`` for the tool (``driver._allow_with``);
- the raw arguments the bus handler was handed (a wrapper on the registered
  ``request_session`` handler, called before the real one);
- the ``Request`` the shell callback received. The callback is a stub that
  starts nothing and answers ``Refused``, so no worktree or session is made.

Records the handler writes go under a temporary ``XDG_CONFIG_HOME``.

Usage:  .venv/bin/python scripts/probe_request_stamps.py
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Before pptmstr is imported: every record the run writes lands here.
_CONFIG = tempfile.mkdtemp(prefix="probe-request-stamps-")
os.environ["XDG_CONFIG_HOME"] = _CONFIG

from pptmstr import bus, driver, launchrequest  # noqa: E402
from pptmstr.bridge import Bridge, Decision  # noqa: E402
from pptmstr.bus import EDITED_KEY  # noqa: E402
from pptmstr.driver import AgentSession  # noqa: E402
from pptmstr.gate.policy import Policy  # noqa: E402
from pptmstr.model import AgentState, ApprovalNeeded  # noqa: E402
from pptmstr.store import Store  # noqa: E402
from pptmstr.ui import review  # noqa: E402
from pptmstr.ui.command_view import ARM_DELAY_S  # noqa: E402

MODEL = "haiku"
TOOL = launchrequest.QUALIFIED
STAMPS = (
    launchrequest.SEEN_AT_KEY,
    launchrequest.REQUEST_KEY,
    launchrequest.ASKED_KEY,
    EDITED_KEY,
)
EDITED_REASON = "edited by the probe operator"
# The call whose approve adds an operator's link object, and its branch: the
# key the report finds that call's arguments by.
LINK_CALL = 3
LINK_BRANCH = "probe/stamp-c"
LINK_CHARTER = "added by the probe operator"

PROMPT = (
    "This is a test of a tool. Do exactly this and use no other tool.\n"
    f"1. Call {TOOL} with branch 'probe/stamp-a', reason 'probe call a', and task "
    "'Probe session A.\\nIt does nothing.' (two lines).\n"
    f"2. Whatever that call replies, call {TOOL} again with branch 'probe/stamp-b', "
    "reason 'probe call b', and task 'Probe session B.\\nIt does nothing.' (two lines).\n"
    f"3. Whatever that call replies, call {TOOL} again with branch '{LINK_BRANCH}', "
    "reason 'probe call c', and task 'Probe session C.\\nIt does nothing.' (two lines).\n"
    "Then reply with the single word finished."
)

observed: dict[str, list[Any]] = {
    "parked": [],  # (pending id, raw args as the agent wrote them)
    "released": [],  # (pending id, edited, sent)
    "refused": [],  # tool names of every other parked call
    "updated_input": [],  # what the gate handed the CLI for TOOL
    "handler_args": [],  # what the bus handler was handed
    "handler_reply": [],
    "launched": [],  # the Request the stub was handed
    "links_sent": [],  # the links the third call's edit sent
}


def _wrap_handler() -> None:
    """
    Put a recorder in front of the registered ``request_session`` handler.
    ``bus.build_server`` reads ``bus.TOOLS`` when the session starts, so this
    has to run first.
    """
    real = bus.REQUEST_SESSION.handler

    async def recording(session: Any, bridge: Bridge, me: Any, args: dict[str, Any]) -> str:
        observed["handler_args"].append(copy.deepcopy(dict(args)))
        reply = await real(session, bridge, me, args)
        observed["handler_reply"].append(reply)
        return reply

    wrapped = dataclasses.replace(bus.REQUEST_SESSION, handler=recording)
    tools = tuple(wrapped if t is bus.REQUEST_SESSION else t for t in bus.TOOLS)
    if tools == bus.TOOLS:
        raise SystemExit("request_session is not in bus.TOOLS; the probe would record nothing")
    bus.TOOLS = tools


def _wrap_allow() -> None:
    """Record what the gate returns as ``updatedInput`` for the tool."""
    real = driver._allow_with

    def recording(edited_args: Mapping[str, Any] | None) -> Any:
        answer = real(edited_args)
        if edited_args is not None and launchrequest.SEEN_AT_KEY in edited_args:
            observed["updated_input"].append(copy.deepcopy(dict(edited_args)))
        return answer

    driver._allow_with = recording


async def _stub_launch(request: launchrequest.Request) -> launchrequest.Outcome:
    observed["launched"].append(request)
    return launchrequest.Refused("the probe's stub launcher starts nothing")


def _decide(
    store: Store, bridge: Bridge, state: review.ReviewState, frame: int, requester: str
) -> None:
    for obligation in store.snapshot().needs_you:
        if not isinstance(obligation, ApprovalNeeded):
            continue
        pending = obligation.approval
        if pending.id in {r[0] for r in observed["released"]} | set(observed["refused"]):
            continue
        if pending.tool_name != TOOL:
            observed["refused"].append(pending.id)
            bridge.resolve(
                pending.id, Decision(approved=False, reason="The probe allows one tool only.")
            )
            continue
        parked = [p for p, _ in observed["parked"]]
        if pending.id not in parked:
            observed["parked"].append((pending.id, dict(pending.raw_args)))
            parked.append(pending.id)
            _edit(state, pending.id, dict(pending.raw_args), len(parked), requester)
        # What a pane reports on every frame it draws the whole body: an unbroken
        # run, whose start withheld() reads the dwell against (S12).
        state.body_shown("probe", pending.id, 0, frame)
        if time.monotonic() - state.whole_since[pending.id][0] <= ARM_DELAY_S:
            continue
        # One press, past the dwell, on the call's own row: unread False.
        which = parked.index(pending.id) + 1
        sent = review.resolve(bridge, state, pending, approved=True, unread=False)
        observed["released"].append(
            (pending.id, which in (2, LINK_CALL), sent, state.refusal, state.edit_error)
        )


def _edit(
    state: review.ReviewState, pending_id: str, args: dict[str, Any], which: int, requester: str
) -> None:
    """
    The operator's edit, if the ``which``-th request gets one. The second is
    approved with an edit, so EDITED_KEY has a True to carry.
    """
    if which == 2:
        args["reason"] = EDITED_REASON
        state.edits[pending_id] = json.dumps(args)
    elif which == LINK_CALL:
        # What an operator's edit adds on the row: a link to a running session,
        # as an object. The agent wrote no links, so the handler takes this
        # entry as the operator's.
        args["links"] = [{"session": requester, "charter": LINK_CHARTER}]
        observed["links_sent"].append(copy.deepcopy(args["links"]))
        state.edits[pending_id] = json.dumps(args)


def main() -> int:
    _wrap_handler()
    _wrap_allow()
    bridge = Bridge()
    bridge.start()
    store = Store()
    session = AgentSession(bridge, task=PROMPT, model=MODEL, cwd=str(ROOT), policy=Policy.STRICT)
    session.launch_requested = _stub_launch
    session.announce()
    running = bridge.submit(session.run())
    state = review.ReviewState()

    frame = 0
    # The root's state each time it changes: what a run that never reaches the
    # tool was doing instead.
    states: list[tuple[float, str]] = []
    started = time.monotonic()
    deadline = started + 300
    try:
        while not running.done() and time.monotonic() < deadline:
            frame += 1
            root = store.snapshot().get(session.node_id)
            if root is not None and (not states or states[-1][1] != root.state.value):
                states.append((round(time.monotonic() - started, 1), root.state.value))
            if root is not None and root.state is AgentState.FAILED:
                break
            # AWAITING_INPUT is the turn's end, so the third call, if the model
            # made it, has already been answered by then.
            if (
                root is not None
                and root.state is AgentState.AWAITING_INPUT
                and len(observed["handler_reply"]) >= 2
            ):
                break
            for effect in store.apply_all(bridge.drain()):
                bridge.settle(effect)
            _decide(store, bridge, state, frame, session.session_id)
            time.sleep(0.01)
        if running.done():
            running.result(timeout=30)
        timed_out = time.monotonic() >= deadline
    except Exception as exc:  # noqa: BLE001 - a probe reports rather than raises
        print(f"run failed: {type(exc).__name__}: {exc}")
        timed_out = False
    finally:
        for effect in store.apply_all(bridge.drain()):
            bridge.settle(effect)
        bridge.stop()

    root = store.snapshot().get(session.node_id)
    print(f"root states (seconds, state): {states}")
    if root is not None:
        print(
            f"root at the end: state={root.state.value} error={root.error!r} "
            f"model_reported={root.model_reported!r}"
        )
        # The end of what the session said, raw: a refusal from the CLI or the
        # API arrives here as text and nowhere else.
        print(f"root transcript, its last 2000 chars:\n{root.transcript.tail(2000)}")
    report(timed_out)
    return 0


def _cli_version() -> str:
    try:
        done = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=30)
        return done.stdout.strip() or done.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unknown ({exc})"


def _show(title: str, items: list[Any]) -> None:
    print(f"\n=== {title} ===")
    if not items:
        print("  (none)")
    for item in items:
        print(json.dumps(item, indent=2, default=repr))


def report(timed_out: bool) -> None:
    import claude_agent_sdk

    print(f"claude CLI on PATH: {_cli_version()}")
    print(f"claude_agent_sdk: {claude_agent_sdk.__version__}")
    print(f"model: {MODEL}; records under {_CONFIG}")
    if timed_out:
        print("TIMED OUT after 300s")
    _show("parked request_session calls (raw args)", observed["parked"])
    _show(
        "released through review.resolve (id, edited, sent, refusal, edit_error)",
        observed["released"],
    )
    _show("other parked calls refused", observed["refused"])
    _show("updatedInput the gate returned", observed["updated_input"])
    _show("arguments the bus handler received", observed["handler_args"])
    _show("handler replies", observed["handler_reply"])
    _show(
        "Request the stub launcher received",
        [dataclasses.asdict(r) for r in observed["launched"]],
    )

    print("\n=== verdict (computed from the handler's arguments) ===")
    handled = observed["handler_args"]
    if not handled:
        print("INCONCLUSIVE: the handler never ran.")
        return
    for i, args in enumerate(handled, 1):
        present = {k: (k in args) for k in STAMPS}
        print(
            f"call {i}: "
            + ", ".join(f"{k}={'present' if v else 'ABSENT'}" for k, v in present.items())
        )
        if launchrequest.SEEN_AT_KEY in args:
            seen_type = type(args[launchrequest.SEEN_AT_KEY]).__name__
            print(f"        {launchrequest.SEEN_AT_KEY} type={seen_type}")
        if launchrequest.ASKED_KEY in args:
            asked_type = type(args[launchrequest.ASKED_KEY]).__name__
            print(f"        {launchrequest.ASKED_KEY} type={asked_type}")
        if EDITED_KEY in args:
            print(f"        {EDITED_KEY}={args[EDITED_KEY]!r}")
        print(f"        all keys: {sorted(args)}")
    all_there = all(all(k in a for k in STAMPS) for a in handled)
    # The reason edit's verdict, read off the calls it was made on: the link
    # call is edited too, and is reported on its own below.
    edited_true = any(a.get(EDITED_KEY) is True for a in handled if a.get("branch") != LINK_BRANCH)
    print(f"Every stamp reached the handler on every call: {all_there}")
    print(f"EDITED_KEY arrived True on an edited release: {edited_true}")
    print(f"The stub launcher was reached {len(observed['launched'])} time(s).")
    _link_verdict(handled)


def _link_verdict(handled: list[dict[str, Any]]) -> None:
    """
    Whether the link object the third call's edit added reached the handler
    unchanged, compared with the ``links`` the edit sent.
    """
    print("\n=== verdict: an edit that adds a link object (computed from the wire) ===")
    sent = observed["links_sent"]
    if not sent:
        print("INCONCLUSIVE: the third call never parked, so no link object was sent.")
        return
    print(f"links the edit sent: {json.dumps(sent[0])}")
    gate = [u["links"] for u in observed["updated_input"] if "links" in u]
    print(f"links in updatedInput: {json.dumps(gate, default=repr)}")
    calls = [a for a in handled if a.get("branch") == LINK_BRANCH]
    if not calls:
        print("The handler never received the third call: the edited input did not arrive.")
        return
    received = calls[0].get("links", "ABSENT")
    print(f"links the handler received: {json.dumps(received, default=repr)}")
    print(f"The link object reached the handler unchanged: {received == sent[0]}")
    if EDITED_KEY in calls[0]:
        print(f"        {EDITED_KEY}={calls[0][EDITED_KEY]!r}")
    reached = [r for r in observed["launched"] if r.asked.branch == LINK_BRANCH]
    print(
        "The stub launcher received the third call's Request: "
        + (f"yes, links={[dataclasses.asdict(x) for x in reached[0].links]!r}" if reached else "no")
    )


if __name__ == "__main__":
    raise SystemExit(main())
