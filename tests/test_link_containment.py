"""
``read_links`` says whether the lead at a link's other end is contained, beside
its gate rung, from its session's announce and nothing else.

A coordinator told only "attended (gate: strict)" assumed a sandbox its peer did
not have, warned it a write would be denied, then reported the absent denial as
an inconsistency. Unknown is said and never read as either answer.
"""

from __future__ import annotations

import time

import pytest

from pptmstr.bridge import Bridge
from pptmstr.channels import text as channel_text
from pptmstr.driver import AgentSession
from pptmstr.gate.policy import Policy
from pptmstr.gate.sandbox import containment_settings
from pptmstr.intents import AgentSpawned, ChannelLinked
from pptmstr.model import NodeId
from pptmstr.store import Store

HUB = "hub-session"
PEER = "peer-session"
STRANGER = "stranger-session"


def _spawned(session: str, contained: bool | None, policy: Policy | None = None) -> AgentSpawned:
    return AgentSpawned(
        node_id=(session, None),
        parent=None,
        task="t",
        model="m",
        started_at=0.0,
        cwd="/w",
        policy=policy,
        contained=contained,
    )


def _linked(contained: bool | None, policy: Policy | None = None) -> Store:
    store = Store()
    store.apply(_spawned(HUB, True))
    store.apply(_spawned(PEER, contained, policy))
    store.apply(ChannelLinked("k1", "work", frozenset({HUB, PEER}), "c", 1.0))
    return store


def _peer_line(store: Store) -> str:
    text = channel_text.links_text(store.snapshot(), HUB, now=time.monotonic())
    (line,) = [ln for ln in text.splitlines() if ln.startswith(("  It is attended", "  It runs"))]
    return line


def test_a_contained_peer_is_said_to_be_contained() -> None:
    assert _peer_line(_linked(True)).startswith("  It is attended (gate: strict, contained: yes): ")


def test_a_peer_not_contained_is_said_not_to_be() -> None:
    assert _peer_line(_linked(False)).startswith("  It is attended (gate: strict, contained: no): ")
    assert _peer_line(_linked(False, Policy.AUTONOMOUS)).startswith(
        "  It runs unattended (gate: autonomous, contained: no): "
    )


def test_a_peer_whose_containment_was_not_announced_is_unknown_not_guessed() -> None:
    line = _peer_line(_linked(None))
    assert "contained: unknown" in line
    assert "contained: yes" not in line and "contained: no" not in line


def test_a_sub_agent_inherits_its_sessions_containment_and_false_is_not_dropped() -> None:
    store = Store()
    store.apply(_spawned(PEER, False))
    sub: NodeId = (PEER, "a1")
    store.apply(AgentSpawned(node_id=sub, parent=(PEER, None), task="x", model="m", started_at=0.0))
    assert store.snapshot().nodes[sub].contained is False


def test_containment_is_shown_for_linked_peers_only() -> None:
    """
    The rung's rule carries to containment: a running session on no link with the
    reader is never named, so nothing of its boundary reaches the reader.
    """
    store = _linked(True)
    store.apply(_spawned(STRANGER, False))
    text = channel_text.links_text(store.snapshot(), HUB, now=time.monotonic())
    assert STRANGER not in text
    assert text.count("contained: ") == 1
    assert "contained: no" not in text


@pytest.mark.parametrize("containment", [containment_settings(), None], ids=["contained", "not"])
def test_the_announce_carries_the_containment_the_session_was_started_with(
    containment: str | None,
) -> None:
    """
    End to end from ``AgentSession``: holding the setting and announcing it are
    different claims, and only the announce reaches ``read_links``.
    """
    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, "t", containment=containment)
        session.announce()
        spawns: list[AgentSpawned] = []
        for _ in range(200):
            spawns = [i for i in bridge.drain() if isinstance(i, AgentSpawned)]
            if spawns:
                break
            time.sleep(0.005)
    finally:
        bridge.stop()
    store = Store()
    for intent in spawns:
        store.apply(intent)
    assert store.snapshot().nodes[session.node_id].contained is session.contained
    assert session.contained is (containment is not None)
