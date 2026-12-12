"""
``request_session``'s count of open sessions counts only those doing work or
that might be (``launchrequest.at_rest``).

The must-not-break: the cap still bounds sessions that are doing work or might
be, and a request that may have launched is never counted as free. So every
state but the one that is idle is held to count, and a root at rest still
counts while anything is in flight under it or towards it.
"""

from __future__ import annotations

import dataclasses

import pytest

from pptmstr import launchrequest
from pptmstr.intents import AgentFinished, AgentSpawned, StateChanged
from pptmstr.launchrequest import Recorded
from pptmstr.model import PEER_WAKE_CHAIN, AgentState, NodeId, PeerWakes
from pptmstr.store import Store
from tests.test_launch_requests import ROOT
from tests.test_launch_requests_count import _asking, _launched, _on_disk, _park

# The one state a root may be in and be at rest: its turn is over and the
# session waits on its operator. Every other non-final state is a turn under
# way, a call in flight, sub-agents running, a pause that resumes itself, or a
# failure whose client may still answer (``model.FINAL_STATES``).
IDLE = frozenset({AgentState.AWAITING_INPUT})


def _world(**states: AgentState) -> Store:
    """The requester's root, running, and one root per session id in ``states``."""
    store = Store()
    for session_id, state in ((ROOT[0], AgentState.THINKING), *states.items()):
        node: NodeId = (session_id, None)
        store.apply(
            AgentSpawned(
                node_id=node, parent=None, task=f"t {session_id}", model="m", started_at=0.0
            ),
            now=1.0,
        )
        if state in (AgentState.DONE, AgentState.CANCELLED):
            store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
            store.apply(AgentFinished(node, state, ended_at=2.0), now=2.0)
        elif state is not AgentState.SPAWNING:
            store.apply(StateChanged(node, state), now=1.0)
    return store


@pytest.mark.parametrize("state", list(AgentState))
def test_every_state_is_at_rest_only_when_idle_or_final(state: AgentState) -> None:
    snap = _world(s=state).snapshot()
    assert snap.nodes[("s", None)].state is state
    assert launchrequest.at_rest(snap, "s") is (state in IDLE or state.is_final)


def test_a_session_the_store_does_not_hold_is_neither() -> None:
    assert launchrequest.at_rest(_world().snapshot(), "gone") is None


def test_an_idle_root_with_a_sub_agent_still_running_counts() -> None:
    store = _world(s=AgentState.AWAITING_INPUT)
    worker: NodeId = ("s", "agent-1")
    store.apply(
        AgentSpawned(node_id=worker, parent=("s", None), task="w", model="m", started_at=1.0),
        now=1.0,
    )
    store.apply(StateChanged(worker, AgentState.RUNNING_TOOL), now=1.0)
    assert store.snapshot().nodes[("s", None)].state is AgentState.AWAITING_INPUT
    assert launchrequest.at_rest(store.snapshot(), "s") is False

    store.apply(AgentFinished(worker, AgentState.DONE, ended_at=2.0), now=2.0)
    assert launchrequest.at_rest(store.snapshot(), "s") is True


def test_an_idle_root_with_a_call_parked_counts() -> None:
    store = _world(s=AgentState.AWAITING_INPUT)
    _park(store, "s-parked", node=("s", None))
    assert launchrequest.at_rest(store.snapshot(), "s") is False


@pytest.mark.parametrize(
    "wakes",
    [
        PeerWakes(pending=frozenset({"s"})),
        PeerWakes(chain=PEER_WAKE_CHAIN, pending=frozenset({"s"}), next_wake_at=1e9),
    ],
    ids=["pending", "spaced"],
)
def test_an_idle_root_a_peer_wake_is_on_its_way_to_counts(wakes: PeerWakes) -> None:
    snap = _world(s=AgentState.AWAITING_INPUT).snapshot()
    waking = dataclasses.replace(snap, peer_wakes={"link-1": wakes})
    assert launchrequest.at_rest(waking, "s") is False
    other = dataclasses.replace(snap, peer_wakes={"link-1": PeerWakes(pending=frozenset({"x"}))})
    assert launchrequest.at_rest(other, "s") is True


def test_the_pure_count_leaves_out_a_session_at_rest() -> None:
    rest = {"s-idle": True, "s-busy": False}
    held = launchrequest.open_requests(
        (Recorded("r1", _launched("s-idle")), Recorded("r2", _launched("s-busy"))),
        rest.get,
        parked=0,
    )
    assert held.live == ("s-busy",)


# -- through the handler ------------------------------------------------------------


def test_three_sessions_waiting_on_their_operator_do_not_refuse_a_fourth() -> None:
    """
    The defect: a requester whose three requested sessions had all finished
    their turns, their reports long landed, was refused a fourth.
    """
    for n in range(3):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    store = _world(**{f"s-{n}": AgentState.AWAITING_INPUT for n in range(3)})
    session, said = _asking(store)
    assert len(session.asked) == 1, said


def test_one_working_beside_two_at_rest_still_leaves_room() -> None:
    for n in range(3):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    store = _world(
        **{"s-0": AgentState.RUNNING_TOOL, "s-1": AgentState.AWAITING_INPUT},
        **{"s-2": AgentState.SUPERVISING},
    )
    session, said = _asking(store)
    assert len(session.asked) == 1, said


def test_three_working_still_refuse_a_fourth() -> None:
    working = (AgentState.AWAITING_APPROVAL, AgentState.SUPERVISING, AgentState.FAILED)
    for n in range(3):
        _on_disk(f"r-{n}", _launched(f"s-{n}"))
    store = _world(**{f"s-{n}": state for n, state in enumerate(working)})
    session, said = _asking(store)
    assert session.asked == []
    assert "the limit is 3" in said and "running: s-0, s-1, s-2" in said


def test_requests_that_may_have_launched_count_however_idle_the_rest_are() -> None:
    _on_disk("r-idle", _launched("s-idle"))
    for n in range(3):
        _on_disk(f"r-quit-{n}", None)
    session, said = _asking(_world(**{"s-idle": AgentState.AWAITING_INPUT}))
    assert session.asked == []
    assert "may have launched" in said and "s-idle" not in said
