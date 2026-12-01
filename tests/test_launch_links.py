"""
New Task's links against two questions rev-nl left open (reviewer-6's F1, and the
held launch on the real pool).

**F1.** A link New Task asked for is queued behind its session's announce and ahead
of its run, and becomes live only when the draw thread applies it. A send is refused
``LINKED_AFTER`` when the link went live at or after the gate's stamp of the call
(``Snapshot.linked_after``). The store dates a launch's link from its session's
announce (``ChannelLinked.in_force_from``), so a first ``send_to_peer`` stamped before
the frame that applies the link is still filed; a link from the link form is dated
from that frame, and a call stamped before it is refused.

**The held launch.** A resume submitted while its id's earlier run is still ending
is held by ``SessionPool`` and announced from ``_admit_successor``; its links ride
``on_announced``. A held session that is discarded -- closed again, or resumed
again -- is never announced; the pool calls its ``on_discarded`` instead, and each
of its links is said not made and taken out of ``AppState.launch_links``.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app
from pptmstr.intents import (
    AgentSpawned,
    ChannelLinked,
    ChannelsRestored,
    PeerSent,
    StateChanged,
)
from pptmstr.model import AgentState, Concern, LaunchSpec, LinkAsked
from tests.test_app import _nothing, _Process, _Relaunching

_PEER = "lead-peer"
_SENT = "c-0000000000f1"


def _a_running_peer(process: _Process) -> None:
    process.bridge.emit(AgentSpawned((_PEER, None), None, "the api lead", "m", 0.0, cwd="/p"))
    process.bridge.emit(StateChanged((_PEER, None), AgentState.THINKING))
    process.frame()


def _launch_linked(process: _Process) -> str:
    """A new session launched with one link to the peer, its link queued and not applied."""
    spec = LaunchSpec(
        task="coordinate the api lead",
        model="claude-sonnet-5",
        cwd="/tmp",
        links=(LinkAsked(_PEER, "api", ""),),
    )
    before = set(process.sessions)
    process.app._launch(process.state, spec)
    for entry in process.state.launches:
        entry.future.result(timeout=5.0)
    process.bridge.submit(_nothing()).result(timeout=5.0)
    [node] = set(process.sessions) - before
    return node[0]


def _first_send(session_id: str, called_at: float) -> PeerSent:
    """The session's first ``send_to_peer`` on its start-up link, as the bus emits it."""
    return PeerSent(
        (session_id, None),
        "rq-f1",
        _SENT,
        "api",
        "hello",
        "the contract is in",
        at=called_at,
        called_at=called_at,
    )


def test_a_first_send_stamped_after_the_link_was_applied_is_filed(tmp_path: Path) -> None:
    """The control: the frame applied the link before the gate stamped the call."""
    with _Process(tmp_path) as process:
        _a_running_peer(process)
        started = _launch_linked(process)
        process.frame()
        process.bridge.emit(_first_send(started, time.monotonic()))
        process.frame()
        snap = process.state.store.snapshot()

    assert _SENT in snap.concerns


def test_a_first_send_stamped_before_the_frame_that_applies_the_link_is_filed(
    tmp_path: Path,
) -> None:
    """
    The window F1 names: the link is on the queue ahead of the call, but no frame
    has drained it when the gate stamps the call. Both are applied in one batch,
    the link first, and the batch's ``now`` is later than the stamp.
    """
    with _Process(tmp_path) as process:
        _a_running_peer(process)
        started = _launch_linked(process)
        process.bridge.emit(_first_send(started, time.monotonic()))
        process.frame()
        applied = list(process.applied)
        snap = process.state.store.snapshot()

    kinds = [type(i) for i in applied]
    assert kinds.index(ChannelLinked) < kinds.index(PeerSent), "the link was queued first"
    assert [c.name for c in snap.channels_of(started) if c.live] == ["api"]
    assert _SENT in snap.concerns, "refused LINKED_AFTER against its own start-up link"


def test_a_send_stamped_before_the_frame_that_applies_a_link_form_link_is_refused(
    tmp_path: Path,
) -> None:
    """
    The other half of the property: a link made from the link form is dated from
    the frame that applies it, so a call the gate stamped before that frame is not
    authorised by it.
    """
    lead = "lead-later"
    with _Process(tmp_path) as process:
        _a_running_peer(process)
        process.bridge.emit(AgentSpawned((lead, None), None, "the web lead", "m", 0.0, cwd="/p"))
        process.bridge.emit(StateChanged((lead, None), AgentState.THINKING))
        process.frame()
        linked = app.link_leads(process.state, "api", frozenset({lead, _PEER}), "")
        assert isinstance(linked, ChannelLinked) and linked.in_force_from is None
        process.bridge.emit(_first_send(lead, time.monotonic()))
        process.frame()
        snap = process.state.store.snapshot()

    assert [c.name for c in snap.channels_of(lead) if c.live] == ["api"]
    assert _SENT not in snap.concerns


# -- the held launch, on the real pool ----------------------------------------------


def _relaunch_linked(harness: _Relaunching, session_id: str) -> None:
    spec = LaunchSpec(
        task="build the thing",
        model="claude-sonnet-5",
        cwd="/tmp",
        resume=session_id,
        links=(LinkAsked(_PEER, "api", ""),),
    )
    harness.process.app._launch(harness.state, spec)
    for entry in harness.state.launches:
        entry.future.exception(timeout=5.0)


def _started_and_running(
    process: _Process, monkeypatch: pytest.MonkeyPatch
) -> tuple[_Relaunching, str]:
    harness = _Relaunching(process, monkeypatch)
    _a_running_peer(process)
    process.launch()
    [session_id] = [sid for sid in harness.state.ran]
    harness.frames()
    return harness, session_id


def test_a_resume_held_behind_its_ending_run_links_at_its_announce_on_the_real_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``SessionPool`` holds the resume (``_succeeding``) until the run it replaces
    has unwound, then ``_admit_successor`` announces it, and ``on_announced``
    emits its settle and its link: behind its own ``AgentSpawned``, ahead of the
    first thing its run says, and applied live.
    """
    with _Process(tmp_path) as process:
        harness, session_id = _started_and_running(process, monkeypatch)
        root = (session_id, None)
        _relaunch_linked(harness, session_id)
        harness.frames()
        held = [i for i in process.applied if isinstance(i, ChannelLinked)]
        assert held == [], "a link was queued before its held session was announced"

        # The link is stamped when the announce emits it, not at the press: no
        # earlier than the unwind that lets the held session be announced.
        released = time.time()
        harness.unwind.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not any(
            isinstance(i, ChannelLinked) for i in process.applied
        ):
            harness.frames(1)
        harness.frames()
        applied = list(process.applied)
        snap = harness.state.store.snapshot()
        left = dict(harness.state.launch_links)
        said = list(harness.state.not_done)

    announce = max(
        n for n, i in enumerate(applied) if isinstance(i, AgentSpawned) and i.node_id == root
    )
    [linked] = [n for n, i in enumerate(applied) if isinstance(i, ChannelLinked)]
    first = next(
        n
        for n, i in enumerate(applied)
        if n > announce and isinstance(i, StateChanged) and i.node_id == root
    )
    assert announce < linked < first
    stamped = applied[linked]
    assert isinstance(stamped, ChannelLinked) and stamped.at >= released
    assert [c.name for c in snap.channels_of(session_id) if c.live] == ["api"]
    assert left == {} and said == []


@pytest.mark.parametrize("discard", ["closed-again", "resumed-again"])
def test_a_held_launch_the_pool_discards_says_its_links_were_not_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, discard: str
) -> None:
    """
    The property: a link the operator pressed is never silently dropped. A held
    resume is discarded by a second close of its row, or replaced by another
    resume; either way the operator should hear that its link was not made, and
    nothing should be left waiting on an announce that will not come.
    """
    with _Process(tmp_path) as process:
        harness, session_id = _started_and_running(process, monkeypatch)
        root = (session_id, None)
        _relaunch_linked(harness, session_id)
        harness.frames()
        pool: Any = harness.state.pool
        if discard == "closed-again":
            process.bridge.submit(pool.close(root)).result(timeout=5.0)
        else:
            spec = LaunchSpec(
                task="build the thing", model="claude-sonnet-5", cwd="/tmp", resume=session_id
            )
            process.app._launch(harness.state, spec)
            for entry in harness.state.launches:
                entry.future.exception(timeout=5.0)
        harness.frames()
        harness.unwind.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and pool.has_run(root) and discard == "closed-again":
            harness.frames(1)
        harness.frames(5)
        applied = list(process.applied)
        left = dict(harness.state.launch_links)
        said = list(harness.state.not_done)

    assert not any(isinstance(i, ChannelLinked) for i in applied)
    assert left == {}, f"launch_links still holds {left}"
    assert any("#api" in line for line in said), f"nothing said; not_done is {said}"


@pytest.mark.parametrize("discard", ["closed-again", "resumed-again"])
def test_link_mail_waiting_for_a_discarded_held_resume_arrives_at_the_next_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, discard: str
) -> None:
    """
    The property: mail waiting for a session is never dropped by a launch that
    did not happen. A held resume that the pool discards is never announced, so
    the mail it would have handed over is still waiting for whichever launch of
    the session is announced next, and arrives behind that launch's announce.
    """
    with _Process(tmp_path) as process:
        harness, session_id = _started_and_running(process, monkeypatch)
        root = (session_id, None)
        mail = Concern(
            "c-0000000000a1",
            (_PEER, None),
            root,
            "the contract",
            "it is in",
            posted_at=1.0,
            channel="api",
            link="k-mail",
        )
        harness.state.link_mail = app.LinkMail((mail,))
        _relaunch_linked(harness, session_id)
        harness.frames()
        pool: Any = harness.state.pool
        again = LaunchSpec(
            task="build the thing", model="claude-sonnet-5", cwd="/tmp", resume=session_id
        )
        if discard == "closed-again":
            process.bridge.submit(pool.close(root)).result(timeout=5.0)
            harness.frames()
            harness.unwind.set()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and pool.has_run(root):
                harness.frames(1)
            assert len(harness.state.link_mail) == 1, "the discarded launch took the mail"
        process.app._launch(harness.state, again)
        for entry in harness.state.launches:
            entry.future.exception(timeout=5.0)
        harness.frames()
        harness.unwind.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not any(
            isinstance(i, ChannelsRestored) and i.messages for i in process.applied
        ):
            harness.frames(1)
        harness.frames()
        applied = list(process.applied)
        left = len(harness.state.link_mail)

    handed = [n for n, i in enumerate(applied) if isinstance(i, ChannelsRestored) and i.messages]
    assert len(handed) == 1, "the mail was never handed to the store"
    (at,) = handed
    assert applied[at] == ChannelsRestored(channels=(), messages=(mail,))
    announce = max(
        n for n, i in enumerate(applied) if isinstance(i, AgentSpawned) and i.node_id == root
    )
    assert announce < at, "handed over ahead of the announce that admits it"
    assert left == 0
