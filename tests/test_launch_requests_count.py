"""
``request_session``, slice 2 (planning/2026-11-24-a-lead-proposes-a-session.md,
S7's count and S8's ``denied.json``).

The must-not-break: the count is derived from records and nodes, never stored.
So every test here builds the two -- files on disk and a snapshot -- and asks;
nothing is restored or remembered between asks.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from pptmstr import launchrequest, launchrequestfile
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, AgentSpawned, ApprovalRequested, StateChanged
from pptmstr.launchrequest import (
    Asked,
    ByOperator,
    Held,
    Launched,
    Open,
    Recorded,
    Refused,
    Request,
    Requester,
)
from pptmstr.model import AgentState, NewWorktree, NodeId, PendingApproval
from pptmstr.store import Store
from tests.test_launch_requests import (
    ROOT,
    AnsweringBridge,
    _call,
    _released,
    _Requesting,
)

BASE = "0123456789abcdef0123456789abcdef01234567"


def _launched(session_id: str) -> Launched:
    return Launched(session_id, f"/w/{session_id}", "b", BASE)


def _on_disk(request_id: str, outcome: launchrequest.Outcome | None) -> None:
    """A request as an earlier release left it: ``request.json``, and its outcome if any."""
    request = Request(
        id=request_id,
        requester=Requester(ROOT, Policy.STRICT, False, "/repo"),
        asked=Asked(branch="b", task="t\nu", reason="r"),
        approval=ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=1.0,
    )
    assert isinstance(launchrequestfile.write_request(request), launchrequestfile.Written)
    if outcome is not None:
        written = launchrequestfile.write_outcome(request, outcome, 2.0)
        assert isinstance(written, launchrequestfile.Written)


def _store(running: tuple[str, ...] = (), closed: tuple[str, ...] = ()) -> Store:
    """The requester's root, sessions ``running`` and sessions the operator ``closed``."""
    store = Store()
    for session_id in (ROOT[0], *running, *closed):
        node: NodeId = (session_id, None)
        store.apply(
            AgentSpawned(node_id=node, parent=None, task="t", model="m", started_at=0.0), now=1.0
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    for session_id in closed:
        store.apply(AgentFinished((session_id, None), AgentState.DONE, ended_at=2.0), now=2.0)
    return store


def _park(store: Store, request_id: str, node: NodeId = ROOT) -> None:
    store.apply(
        ApprovalRequested(
            node,
            PendingApproval(
                id=request_id,
                node=node,
                tool_name=launchrequest.QUALIFIED,
                tool_use_id=f"tu-{request_id}",
                raw_args={"branch": "b"},
                summary="request",
                requested_at=3.0,
            ),
        ),
        now=3.0,
    )


# -- the pure count -------------------------------------------------------------------


def test_what_is_open_is_read_from_the_outcome_and_the_stores_word() -> None:
    states = {"s-live": False, "s-closed": True}
    held = launchrequest.open_requests(
        (
            Recorded("r1", _launched("s-live")),
            Recorded("r2", _launched("s-closed")),
            Recorded("r3", _launched("s-gone")),
            Recorded("r4", None),
            Recorded("r5", Refused("no")),
            Recorded("r6", Held("dirty")),
        ),
        states.get,
        parked=2,
    )
    assert held == Open(live=("s-live",), unsure=("r4",), parked=2)
    assert held.total == 4


def test_the_limit_is_reached_at_three_and_the_refusal_names_what_is_open() -> None:
    assert launchrequest.count_refusal(Open(live=("a", "b")), 3) is None
    said = launchrequest.count_refusal(Open(live=("s-a",), unsure=("r-b",), parked=1), 3)
    assert said is not None
    assert "running: s-a" in said
    assert "may have launched, with no outcome recorded" in said and "request r-b" in said
    assert "1 more of your requests still waiting on the operator" in said


@pytest.mark.parametrize(
    "outcome", [_launched("s-1"), Refused("the pool is shut"), Held("uncommitted changes")]
)
def test_an_outcome_reads_back_as_it_was_written(outcome: launchrequest.Outcome) -> None:
    doc = json.loads(json.dumps(launchrequest.outcome_doc(outcome, 5.0)))
    assert launchrequest.outcome_of(doc) == outcome


@pytest.mark.parametrize(
    "doc",
    [
        None,
        [],
        {"kind": "unanswered"},
        {"kind": "launched", "session_id": "s"},
        {"kind": "refused", "reason": 3},
    ],
)
def test_an_outcome_this_build_cannot_read_is_no_outcome(doc: object) -> None:
    assert launchrequest.outcome_of(doc) is None


# -- the files --------------------------------------------------------------------------


def test_a_requester_with_no_requests_has_none_recorded() -> None:
    assert launchrequestfile.recorded(ROOT[0]) == ()


def test_the_records_are_read_with_every_doubt_counted() -> None:
    """
    A request whose outcome is missing or unreadable reads as no outcome; a
    refusal, which has no ``request.json``, is not a released request at all.
    """
    _on_disk("r-done", _launched("s-1"))
    _on_disk("r-quit", None)
    _on_disk("r-torn", None)
    torn = launchrequestfile.request_dir(ROOT[0], "r-torn")
    assert torn is not None
    (torn / launchrequestfile.OUTCOME_NAME).write_text("{not json")
    denied = launchrequestfile.write_denied(ROOT[0], "r-no", ROOT, {"branch": "b"}, "no", 1.0)
    assert isinstance(denied, launchrequestfile.Written)

    assert launchrequestfile.recorded(ROOT[0]) == (
        Recorded("r-done", _launched("s-1")),
        Recorded("r-quit", None),
        Recorded("r-torn", None),
    )


def test_a_refusal_is_written_once_and_never_beside_a_release() -> None:
    first = launchrequestfile.write_denied(ROOT[0], "r-1", ROOT, {"branch": "b"}, "not now", 9.0)
    assert isinstance(first, launchrequestfile.Written)
    doc = json.loads(first.path.read_text())
    assert (
        doc["by"] == "operator" and doc["reason"] == "not now" and doc["asked"] == {"branch": "b"}
    )
    again = launchrequestfile.write_denied(ROOT[0], "r-1", ROOT, {}, None, 9.0)
    assert again == launchrequestfile.Unwritten(launchrequestfile.ALREADY_RECORDED)

    _on_disk("r-2", None)
    beside = launchrequestfile.write_denied(ROOT[0], "r-2", ROOT, {}, None, 9.0)
    assert isinstance(beside, launchrequestfile.Unwritten) and "released" in beside.reason


# -- the handler ------------------------------------------------------------------------


def _asking(store: Store, cap: int = 3, **over: Any) -> tuple[_Requesting, str]:
    session = _Requesting(request_cap=cap)
    said = _call(session, _released(**over), bridge=AnsweringBridge(store.snapshot()))
    return session, said


def test_three_running_sessions_from_requests_refuse_a_fourth() -> None:
    for n in range(3):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    session, said = _asking(_store(running=("s-0", "s-1", "s-2")))
    assert session.asked == []
    assert said.startswith("No session was started.") and "the limit is 3" in said
    assert launchrequestfile.request_dir(ROOT[0], "sess-req-toolu_01") is not None
    assert all(r.id != "sess-req-toolu_01" for r in _recorded())


def _recorded() -> tuple[Recorded, ...]:
    found = launchrequestfile.recorded(ROOT[0])
    assert not isinstance(found, launchrequestfile.Unread)
    return found


def test_a_session_the_operator_closed_or_removed_no_longer_counts() -> None:
    for n in range(3):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    session, said = _asking(_store(running=("s-0",), closed=("s-1",)))
    assert len(session.asked) == 1, said


def test_a_request_that_may_have_launched_counts_after_a_restart() -> None:
    """
    The state a quit between the approve and ``outcome.json`` leaves: nothing
    in the store knows of it, and it is counted all the same, by its request id.
    """
    _on_disk("r-a", _launched("s-a"))
    _on_disk("r-b", _launched("s-b"))
    _on_disk("r-quit", None)
    session, said = _asking(_store(running=("s-a", "s-b")))
    assert session.asked == []
    assert "request r-quit" in said and "may have launched" in said


def test_other_parked_requests_count_and_the_one_released_does_not() -> None:
    _on_disk("r-a", _launched("s-a"))
    _on_disk("r-b", _launched("s-b"))
    store = _store(running=("s-a", "s-b"))
    _park(store, "sess-req-toolu_01")
    session, said = _asking(store)
    assert len(session.asked) == 1, said

    # Released next, with another of its requests still parked beside it.
    store = _store(running=("s-a", "s-b"))
    _park(store, "sess-req-toolu_02")
    _park(store, "sess-req-other")
    released: dict[str, Any] = {launchrequest.REQUEST_KEY: "sess-req-toolu_02"}
    session, said = _asking(store, **released)
    assert session.asked == []
    assert "1 more of your requests still waiting on the operator" in said


def test_another_sessions_parked_requests_are_not_counted() -> None:
    _on_disk("r-a", _launched("s-a"))
    _on_disk("r-b", _launched("s-b"))
    store = _store(running=("s-a", "s-b", "s-other"))
    _park(store, "other-req", node=("s-other", None))
    session, said = _asking(store)
    assert len(session.asked) == 1, said


def test_a_count_that_could_not_be_made_refuses() -> None:
    class _Silent(AnsweringBridge):
        def emit(self, intent: object) -> None:
            from pptmstr.effects import BoardDelivered
            from pptmstr.intents import BoardRead

            if isinstance(intent, BoardRead):
                self._asked.pop(intent.request_id).set_result(
                    BoardDelivered(request_id=intent.request_id, tasks=(), snapshot=None)
                )

    session = _Requesting()
    said = _call(session, _released(), bridge=_Silent())
    assert session.asked == [] and "did not answer" in said


def test_two_requests_released_at_once_cannot_both_take_the_last_place() -> None:
    """
    The count and the write that makes a request count are one step per
    requester: the second is counted after the first is recorded, as a
    request that may have launched.
    """
    from pptmstr import bus

    _on_disk("r-a", _launched("s-a"))
    _on_disk("r-b", _launched("s-b"))
    store = _store(running=("s-a", "s-b"))
    bridge = AnsweringBridge(store.snapshot())

    class _Launching(_Requesting):
        """
        A shell that puts the session it starts in the store before it answers,
        as the pool does (``test_a_session_launched_a_moment_ago_is_counted_by_the_next_request``),
        so a count read after the outcome is on disk finds it running and not
        absent, which the count takes for a session the operator removed.
        """

        @property
        def launch_requested(self) -> Any:
            async def launch(request: Request) -> launchrequest.Outcome:
                self.asked.append(request)
                node: NodeId = ("sess-new", None)
                store.apply(
                    AgentSpawned(
                        node_id=node,
                        parent=None,
                        task="t",
                        model="m",
                        started_at=0.0,
                    ),
                    now=1.0,
                )
                store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
                bridge.snapshot = store.snapshot()
                return self.outcome

            return launch

    session = _Launching(request_cap=3)

    async def both() -> list[str]:
        return list(
            await asyncio.gather(
                bus.request_session(session, bridge, ROOT, _released()),  # type: ignore[arg-type]
                bus.request_session(
                    session,  # type: ignore[arg-type]
                    bridge,  # type: ignore[arg-type]
                    ROOT,
                    _released(**{launchrequest.REQUEST_KEY: "sess-req-toolu_02"}),
                ),
            )
        )

    said = asyncio.run(both())
    assert len(session.asked) == 1
    assert sum("the limit is 3" in each for each in said) == 1


# -- denied.json, from the queue --------------------------------------------------------


def test_the_operators_refusal_of_a_request_is_recorded_from_the_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Through ``app._observer``'s half: the refusal the store applies, with the
    row it took off the queue. A batch's or a teardown's end writes nothing,
    and an approval writes nothing here.
    """
    from pptmstr.app import AppState, _record_requests
    from pptmstr.intents import ApprovalResolved
    from pptmstr.settings import Settings

    store = _store()
    _park(store, "r-den")
    _park(store, "r-tear")
    _park(store, "r-ok")
    before = store.snapshot()

    submitted: list[Any] = []

    class _Loop:
        def submit(self, coro: Any) -> None:
            submitted.append(asyncio.run(coro))

    state = AppState(store=Store(), bridge=_Loop(), settings=Settings())  # type: ignore[arg-type]
    observe = _record_requests(state)
    observe(before, ApprovalResolved(ROOT, "r-den", approved=False, reason="not now"), before, 0.0)
    observe(
        before,
        ApprovalResolved(ROOT, "r-tear", approved=False, reason="closed", from_operator=False),
        before,
        0.0,
    )
    observe(before, ApprovalResolved(ROOT, "r-ok", approved=True), before, 0.0)

    assert len(submitted) == 1
    den = launchrequestfile.request_dir(ROOT[0], "r-den")
    assert den is not None
    doc = json.loads((den / launchrequestfile.DENIED_NAME).read_text())
    assert doc["reason"] == "not now" and doc["asked"] == {"branch": "b"}
    for other in ("r-tear", "r-ok"):
        path = launchrequestfile.request_dir(ROOT[0], other)
        assert path is not None and not path.exists()


def test_every_batch_is_observed_for_refused_requests() -> None:
    """The half's value is in being called: ``_observer`` runs it."""
    import inspect

    from pptmstr import app

    assert "_record_requests(state)" in inspect.getsource(app._observer)


def test_a_session_launched_a_moment_ago_is_counted_by_the_next_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The claim "absent from the store means not running" rests on the pool
    announcing a fresh session inside ``submit``, before the handler writes its
    outcome and so before the next count's store read is asked. Run on a real
    bridge, store, pool and ``app._go``, with a frame loop standing in: the
    requester at two running sessions launches a third, and the next request is
    refused counting it.
    """
    import threading
    import time

    from pptmstr import app, bus, templates
    from pptmstr.app import AppState, LaunchStarted
    from pptmstr.bridge import Bridge
    from pptmstr.pool import SessionPool
    from pptmstr.settings import Settings
    from pptmstr.ui import launcher

    monkeypatch.setattr(launcher, "make_worktree", lambda plan: None)
    bridge = Bridge()
    bridge.start()
    store = _store(running=("s-a", "s-b"))
    _on_disk("r-a", _launched("s-a"))
    _on_disk("r-b", _launched("s-b"))
    state = AppState(store=store, bridge=bridge, settings=Settings())
    state.pool = SessionPool(bridge, cap=0)
    stop = threading.Event()

    def frames() -> None:
        while not stop.is_set():
            for effect in store.apply_all(bridge.drain()):
                bridge.settle(effect)
            time.sleep(0.005)

    loop = threading.Thread(target=frames, daemon=True)
    loop.start()

    class _Launching(_Requesting):
        @property
        def launch_requested(self) -> Any:
            async def launch(request: Request) -> launchrequest.Outcome:
                self.asked.append(request)
                plan = NewWorktree(
                    run_in="/repo", main_root="/repo", branch="b", path="/tmp", base=BASE
                )
                spec = launchrequest.spec_for(
                    request.asked,
                    request.requester,
                    plan,
                    model="m",
                    session_base="/tmp",
                    containment="{}",
                )
                started = await app._go(state, spec, templates.SOLO, app.REQUEST_ORIGIN)
                assert isinstance(started, LaunchStarted), started
                return Launched(started.session_id, "/tmp", "b", BASE)

            return launch

    try:
        session = _Launching(request_cap=3)
        first = bridge.submit(bus.request_session(session, bridge, ROOT, _released())).result(  # type: ignore[arg-type]
            timeout=5.0
        )
        assert len(session.asked) == 1, first
        second = bridge.submit(
            bus.request_session(
                session,  # type: ignore[arg-type]
                bridge,  # type: ignore[arg-type]
                ROOT,
                _released(**{launchrequest.REQUEST_KEY: "sess-req-toolu_02"}),
            )
        ).result(timeout=5.0)
    finally:
        stop.set()
        loop.join(timeout=5.0)
        bridge.stop()

    assert len(session.asked) == 1
    assert "the limit is 3" in second
    (launched,) = [s for s in state.pool.sessions]
    assert launched[0] in second


# -- the cap is a setting, and its default is none ---------------------------------------


def test_with_no_cap_set_four_open_requests_from_one_requester_are_all_placed() -> None:
    from pptmstr.settings import Settings

    assert Settings().request_cap == 0
    assert launchrequest.count_refusal(Open(live=("a", "b", "c", "d", "e")), 0) is None
    for n in range(4):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    store = _store(running=("s-0", "s-1", "s-2", "s-3"))
    session = _Requesting()
    said = _call(session, _released(), bridge=AnsweringBridge(store.snapshot()))
    assert len(session.asked) == 1, said


def test_with_no_cap_set_an_unreadable_listing_of_earlier_requests_does_not_refuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # With no cap there is nothing to count, so the listing is not asked for; with a cap the
    # same failure refuses, because a count that could not be made is not a count of zero.
    monkeypatch.setattr(
        launchrequestfile, "recorded", lambda *a, **k: launchrequestfile.Unread("EIO")
    )
    store = _store()
    placed = _Requesting()
    said = _call(placed, _released(), bridge=AnsweringBridge(store.snapshot()))
    assert len(placed.asked) == 1, said
    capped = _Requesting(request_cap=3)
    said = _call(capped, _released(), bridge=AnsweringBridge(store.snapshot()))
    assert capped.asked == []
    assert "your earlier requests could not be read, so they could not be counted" in said


def test_with_a_cap_set_the_refusal_is_as_it_was_and_names_that_number() -> None:
    for n in range(4):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    store = _store(running=("s-0", "s-1", "s-2", "s-3"))
    for cap in (3, 4):
        session = _Requesting(request_cap=cap)
        said = _call(session, _released(), bridge=AnsweringBridge(store.snapshot()))
        assert session.asked == []
        assert said.startswith("No session was started.") and f"the limit is {cap}" in said
    session = _Requesting(request_cap=5)
    _call(session, _released(), bridge=AnsweringBridge(store.snapshot()))
    assert len(session.asked) == 1
