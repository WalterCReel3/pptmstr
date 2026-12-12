"""
The row of a parked ``request_session`` names the peer each of its links
reaches, not only the name the requester gave it (``inbox.request_links_said``).

The must-not-break: the row shows every link's resolved peer before the
approve. A link named ``steward`` was read by the operator as "linked to the
steward" when it reached the lead at the other end of the requester's own
``#steward``; so the peer is said by its card and session id, resolved as the
release resolves it (``launchrequest.resolve_links``).
"""

from __future__ import annotations

import inspect
import json
import uuid

from pptmstr import launchrequest
from pptmstr.intents import AgentSpawned, ChannelLinked, StateChanged
from pptmstr.model import AgentState, NodeId, PendingApproval, Snapshot
from pptmstr.store import Store
from pptmstr.ui import inbox

ME = "sess-requester-0001"
COORDINATOR = "c0c0c0c0-aaaa-bbbb-cccc-000000000001"
OTHER = "f00dfeed-aaaa-bbbb-cccc-000000000002"
ARGS = {"branch": "feat-x", "task": "Build X.\nMore.", "reason": "because"}


def _world() -> Snapshot:
    store = Store()
    for session_id, task in (
        (ME, "the requester"),
        (COORDINATOR, "coordinator"),
        (OTHER, "project-a"),
    ):
        node: NodeId = (session_id, None)
        store.apply(
            AgentSpawned(node_id=node, parent=None, task=task, model="m", started_at=0.0), now=1.0
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    store.apply(
        ChannelLinked(
            channel_id=str(uuid.uuid4()),
            name="steward",
            members=frozenset({ME, COORDINATOR}),
            charter="",
            at=1.0,
        ),
        now=1.0,
    )
    return store.snapshot()


def _pending(**args: object) -> PendingApproval:
    return PendingApproval(
        id="sess-req-toolu_01",
        node=(ME, None),
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-1",
        raw_args={**ARGS, **args},
        summary="request",
        requested_at=1.0,
    )


def _text(said: list[tuple[str, str]]) -> str:
    return "\n".join(text for _, text in said)


def test_the_rows_other_lines_never_named_the_peer_a_link_reaches() -> None:
    """The defect as it stood: the link's name was on the row, its peer nowhere."""
    pending = _pending(links=["steward"])
    others = inbox.write_request_said(_world(), pending) + inbox.request_said(pending)
    assert COORDINATOR[:8] not in _text(others)


def test_a_link_by_name_says_the_peer_it_reaches_by_card_and_session() -> None:
    said = inbox.request_links_said(_world(), _pending(links=["steward"]))
    text = _text(said)
    assert "#steward" in text
    assert f"session {COORDINATOR[:8]}" in text and 'card "coordinator"' in text
    assert all(who == inbox.PANE for who, _ in said)


def test_no_links_named_says_the_default_link_to_the_requester() -> None:
    text = _text(inbox.request_links_said(_world(), _pending()))
    assert launchrequest.SELF in text and f"session {ME[:8]}" in text


def test_every_link_is_said_with_the_name_the_launch_gives_it() -> None:
    pending = _pending(links=[launchrequest.SELF, "steward"])
    said = inbox.request_links_said(_world(), pending)
    resolved = launchrequest.resolve_links(
        (launchrequest.Itself(), launchrequest.ByLink("steward")),
        snap=_world(),
        requester=ME,
        request_id=pending.id,
        branch="feat-x",
        written=(),
    )
    assert isinstance(resolved, tuple) and len(resolved) == 2
    lines = [text for _, text in said if text.startswith("link ")]
    assert len(lines) == 2
    for line, each in zip(lines, resolved, strict=True):
        assert f"#{each.link.name}" in line and f"session {each.link.peer[:8]}" in line


def test_a_session_the_operator_adds_on_the_row_is_said_from_the_edit() -> None:
    draft = json.dumps({**ARGS, "links": ["steward", {"session": OTHER}]})
    text = _text(inbox.request_links_said(_world(), _pending(links=["steward"]), draft))
    assert f"session {OTHER[:8]}" in text and 'card "project-a"' in text
    assert "added on this row" in text


def test_a_link_that_cannot_be_made_is_a_warning_that_approve_starts_nothing() -> None:
    said = inbox.request_links_said(_world(), _pending(links=["nowhere"]))
    assert [who for who, _ in said] == [inbox.WARN]
    assert "#nowhere" in said[0][1] and "would start nothing" in said[0][1]


def test_another_call_says_nothing_of_links() -> None:
    other = PendingApproval(
        id="p",
        node=(ME, None),
        tool_name="Bash",
        tool_use_id="tu",
        raw_args={"links": ["steward"]},
        summary="Bash",
        requested_at=1.0,
    )
    assert inbox.request_links_said(_world(), other) == []


def test_both_surfaces_that_approve_draw_the_links() -> None:
    """The inbox row and DETAIL both draw ``draw_write_request``, which draws these."""
    assert "request_links_said(snap, pending, draft)" in inspect.getsource(inbox.draw_write_request)
    assert "draw_write_request(" in inspect.getsource(inbox.write_request)
