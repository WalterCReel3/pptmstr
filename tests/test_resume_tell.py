"""
A resumed lead is told, at its ``SessionSettled``, of every answer, dismissal
and command end that reached its session while it was down, its workers'
included, once per resume and until read (``store.waking._own_ended``).

The wake an answer or an end orders while the lead is down is dropped by the
shell (``app._sendable``), and nothing kept it for later: the lead found out
only by asking. These pin that the settle orders it again, that a read lets it
go, that a wake names at most a few of them and counts the rest
(``waketext.WAKE_OWN_NAMED``), that ``read_pending`` lists an answer on a
channel decision the other lead raised that this lead has not been told of
(``pending.Pending.decisions_across_ended``), and that a peer wake the pool
reports undelivered is ordered again at the lead's next settle.
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

from pptmstr import app, boardfacts, boardlog, commandbus, decisiontext, waketext
from pptmstr.boardlog import Clock
from pptmstr.bridge import Bridge
from pptmstr.command import Command, End, EndUnknown, Run
from pptmstr.driver import NotTaken, Taken
from pptmstr.effects import SessionWoken, WakeReason
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    BoardRestored,
    ChannelLinked,
    CommandRefused,
    CommandRequested,
    CommandsRead,
    CommandsRestored,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionsRead,
    DecisionWakeSent,
    Intent,
    PeerWakeSent,
    SessionSettled,
    StateChanged,
)
from pptmstr.model import (
    AgentState,
    Answered,
    Decision,
    Dismissed,
    NodeId,
    PeerWakes,
    Restore,
    Snapshot,
)
from pptmstr.pending import pending
from pptmstr.pendingtext import pending_text
from pptmstr.settings import Settings
from pptmstr.store import Store, _apply
from pptmstr.ui import command_view, decision_view
from pptmstr.ui.command_view import Line as CommandLine
from pptmstr.ui.command_view import Tone
from pptmstr.ui.decision_view import Line as DecisionLine
from tests.test_peer_wakes import (
    BUILDER,
    LEAD,
    Z_LEAD,
    S,
    Z,
    _ended,
    _resumed,
    decision,
    linked,
    raise_on,
    sent,
    step,
    wake,
)

WALL = 1_790_000_000.0


def _cid(n: int) -> str:
    return f"cmd-20261013T12000{n % 10}Z-{n:012x}"


def _asked(snap: Snapshot, n: int, by: NodeId = BUILDER) -> Snapshot:
    command = Command(
        id=_cid(n), asker=by, asked="make it", reason="why", expects="what", asked_at=WALL + n
    )
    snap, _ = step(snap, CommandRequested(by, command, None, WALL + n))
    return snap


def _raised(snap: Snapshot, did: str, by: NodeId, on: str | None = None) -> Snapshot:
    snap, _ = step(snap, DecisionRaised(by, decision(did, by), request_id="rq", at=3.0, channel=on))
    return snap


_ON_A_LINK = frozenset({WakeReason.PEER_MESSAGE, WakeReason.PEER_STOPPED, WakeReason.CHECK_IN})


def _told(woken: list[SessionWoken]) -> list[tuple[WakeReason, str]]:
    """What a settle's wakes name that is a decision or a command, not a link."""
    return [(w.reason, w.subject_id) for w in woken if w.reason not in _ON_A_LINK]


def _down_with_everything() -> Snapshot:
    """
    ``s`` down, holding an answer to its lead's own decision, a dismissal of a
    channel decision its lead raised itself, an answer to its builder's
    decision and its builder's refused command, all ended while it was down.
    """
    snap = linked()
    snap = _raised(snap, "d-own", LEAD)
    snap = _raised(snap, "d-chan", LEAD, on="brand")
    snap = _raised(snap, "d-wkr", BUILDER)
    snap = _asked(snap, 1)
    snap = _ended(snap, S)
    snap, _ = step(snap, DecisionAnswered("d-own", "yes"), now=6.0)
    snap, _ = step(snap, DecisionDismissed("d-chan"), now=7.0)
    snap, _ = step(snap, DecisionAnswered("d-wkr", "go"), now=8.0)
    snap, _ = step(snap, CommandRefused(_cid(1), "no", WALL + 9.0), now=9.0)
    return snap


EVERYTHING = [
    (WakeReason.DECISION_ANSWERED, "d-own"),
    (WakeReason.DECISION_DISMISSED, "d-chan"),
    (WakeReason.DECISION_ANSWERED, "d-wkr"),
    (WakeReason.COMMAND_ENDED, _cid(1)),
]


# -- items 1 and 2: the settle tells, once per resume, until read ----------------------


def test_a_settle_names_every_answer_and_end_its_session_was_down_for() -> None:
    _, settled = _resumed(_down_with_everything(), S)

    # Decisions by when they ended, then commands; the self-raised channel
    # decision included.
    assert _told(settled) == EVERYTHING


def test_the_settle_names_them_again_at_each_resume_until_each_is_read() -> None:
    snap, first = _resumed(_down_with_everything(), S)
    snap = _ended(snap, S)
    snap, second = _resumed(snap, S)
    assert _told(first) == _told(second) == EVERYTHING

    # Each is read by its asker: the lead its own two, the builder its own.
    for reader, did in ((LEAD, "d-own"), (LEAD, "d-chan"), (BUILDER, "d-wkr")):
        snap, _ = step(snap, DecisionsRead(reader, "rd", 10.0, did))
    snap, _ = step(snap, CommandsRead(BUILDER, "rc", 10.0, _cid(1)))
    snap = _ended(snap, S)

    _, third = _resumed(snap, S)

    assert _told(third) == []


def test_what_is_read_is_not_named_and_what_is_not_still_is() -> None:
    snap = _down_with_everything()
    snap, _ = step(snap, DecisionsRead(LEAD, "rd", 10.0, "d-own"))
    snap, _ = step(snap, CommandsRead(BUILDER, "rc", 10.0, _cid(1)))

    _, settled = _resumed(snap, S)

    assert _told(settled) == [
        (WakeReason.DECISION_DISMISSED, "d-chan"),
        (WakeReason.DECISION_ANSWERED, "d-wkr"),
    ]


def test_a_settle_names_nothing_open_and_nothing_to_a_session_that_cannot_be_woken() -> None:
    snap = linked()
    snap = _raised(snap, "d-open", LEAD)
    snap = _asked(snap, 2)
    snap = _ended(snap, S)

    _, open_only = _resumed(snap, S)
    assert _told(open_only) == []

    # Settled with its root still ended: nothing goes to a session no wake reaches.
    _, down = step(_down_with_everything(), SessionSettled(S))
    assert down == []


def test_the_other_lead_is_not_named_what_this_session_asked() -> None:
    _, settled = _resumed(_ended(_down_with_everything(), Z), Z)

    # z is across the link from d-chan: it is the other lead's, dismissed, and
    # z was never told, so ``_unheard`` names it; nothing of s's own board is.
    assert _told(settled) == [(WakeReason.DECISION_DISMISSED, "d-chan")]


def test_the_shell_keeps_each_and_the_line_says_whose_it_was() -> None:
    snap, settled = _resumed(_down_with_everything(), S)
    told = [w for w in settled if w.reason not in _ON_A_LINK]

    assert all(app._still_to_read(snap, w) for w in told)
    lines = {w.subject_id: waketext.wake_line(snap, w) for w in told}
    assert lines["d-own"] == (
        'decision d-own was answered. read_decisions(decision_id="d-own") returns it.'
    )
    # The lead's own, on a channel: no "which the lead of ... raised".
    assert lines["d-chan"] == (
        'decision d-chan was dismissed. read_decisions(decision_id="d-chan") returns it.'
    )
    assert "which builder" in lines["d-wkr"] and "pass it on" in lines["d-wkr"]
    assert "which builder" in lines[_cid(1)] and "has ended" in lines[_cid(1)]


# -- item 3: the woken session's own items are capped ----------------------------------


def _own(n: int) -> list[SessionWoken]:
    return [SessionWoken(S, WakeReason.DECISION_ANSWERED, f"d-{i}") for i in range(n)]


def test_a_wake_names_a_few_of_its_own_items_and_counts_the_rest() -> None:
    snap = linked()
    message = "\n".join(
        waketext.wake_lines(snap, [*_own(4), SessionWoken(S, WakeReason.COMMAND_ENDED, "c")])
    )

    lines = message.splitlines()
    assert lines[0] == waketext.WAKE_HEADING
    assert [line for line in lines if line.startswith("- decision")] == [
        f'- decision d-{i} was answered. read_decisions(decision_id="d-{i}") returns it.'
        for i in range(waketext.WAKE_OWN_NAMED)
    ]
    assert lines[-1] == (
        "- and 2 more answered or dismissed decision(s) or ended command(s) of your "
        "session: read_pending() lists them."
    )


def test_a_wake_at_the_cap_counts_nothing() -> None:
    message = "\n".join(waketext.wake_lines(linked(), _own(waketext.WAKE_OWN_NAMED)))

    assert "more" not in message
    assert len(message.splitlines()) == 1 + waketext.WAKE_OWN_NAMED


def test_the_own_cap_leaves_the_links_mail_named() -> None:
    from tests.test_peer_wakes import push_text

    snap, (mail,) = step(linked(), sent(by=Z_LEAD))
    message = push_text(snap, *_own(5), mail)

    assert "- 1 message(s) on #brand are quoted" in message
    assert "and 2 more answered or dismissed" in message


# -- item 4: read_pending lists an ended decision across a link, until told -------------


def _across_ended() -> Snapshot:
    snap, _ = step(linked(), raise_on(did="d-x"))
    snap, _ = step(snap, DecisionAnswered("d-x", "yes"), now=6.0)
    return snap


def test_read_pending_lists_an_answer_across_a_link_the_lead_was_not_told_of() -> None:
    snap = _across_ended()
    p = pending(snap, Z, 10.0)

    assert [d.id for d in p.decisions_across_ended] == ["d-x"]
    assert [d.id for d in p.decisions_across] == []
    text = pending_text(snap, p, 10.0)
    assert "Decisions the lead across one of your links raised on it that the operator " in text
    assert 'd-x on #brand by session s: answered; read_decisions(decision_id="d-x")' in text
    # Its own raiser's read lists it among its own, and not across.
    assert [d.id for d in pending(snap, S, 10.0).decisions_across_ended] == []


def test_once_told_read_pending_no_longer_lists_it() -> None:
    snap, _ = step(_across_ended(), DecisionWakeSent(Z, frozenset({"d-x"})))

    assert pending(snap, Z, 10.0).decisions_across_ended == ()


# -- item 5: a wake the pool says no session took is ordered again at the settle -------


def test_a_push_no_session_took_tells_nothing_and_is_ordered_again() -> None:
    from tests.test_peer_wakes import line_of

    snap, _ = step(linked(), sent())
    snap, _ = step(snap, raise_on(did="d-open"))
    assert snap.peer_wakes["k1"].untold_to(Z) == ("d-open",)

    snap, again = step(snap, PeerWakeSent(Z, "k1"))
    assert again == [] and snap.peer_wakes["k1"].untold_to(Z) == ("d-open",)
    snap, again = step(snap, PeerWakeSent(Z, "k1", dropped="no client", undelivered=True))
    assert again == [wake(Z)] and snap.peer_wakes["k1"].untold_to(Z) == ("d-open",)

    snap = _ended(snap, Z)
    snap, settled = _resumed(snap, Z)

    assert wake(Z) in settled
    line = line_of(snap, wake(Z))
    assert "1 message(s) on #brand" in line and "decision d-open was raised on #brand" in line


# -- sf-resume-tell2 item 1: the lead's read lets go of a worker's item that can no -----
# -- longer be read by the worker ---------------------------------------------------


def _spawn(node: NodeId, at: float) -> AgentSpawned:
    return AgentSpawned(
        node_id=node,
        parent=None if node[1] is None else (node[0], None),
        task="do a thing",
        model="claude-opus-5",
        started_at=at,
        agent_type=None if node[1] is None else "builder",
        cwd="/w" if node[1] is None else None,
    )


def _lead_reads_the_workers(snap: Snapshot, at: float = 20.0) -> Snapshot:
    snap, _ = step(snap, DecisionsRead(LEAD, "rd", at, "d-wkr"))
    snap, _ = step(snap, CommandsRead(LEAD, "rc", at, _cid(1)))
    return snap


WORKERS = [(WakeReason.DECISION_ANSWERED, "d-wkr"), (WakeReason.COMMAND_ENDED, _cid(1))]


def _relaunched(snap: Snapshot) -> Snapshot:
    """``s`` launched again after its builder ended: the builder's run is over."""
    snap, _ = step(snap, AgentFinished(BUILDER, AgentState.DONE, 4.0))
    snap, _ = step(snap, _spawn(LEAD, 10.0))
    snap, _ = step(snap, SessionSettled(S))
    return snap


def test_the_leads_read_marks_a_workers_item_once_the_workers_run_has_ended() -> None:
    snap = _relaunched(_down_with_everything())
    assert snap.of_earlier_run(BUILDER)

    snap = _lead_reads_the_workers(snap)

    assert snap.decisions["d-wkr"].first_delivered_at == 20.0
    assert snap.commands[_cid(1)].first_delivered_at == 20.0
    snap = _ended(snap, S)
    snap, _ = step(snap, _spawn(LEAD, 30.0))
    _, settled = step(snap, SessionSettled(S))
    assert [t for t in _told(settled) if t in WORKERS] == []


def test_the_leads_read_marks_a_workers_item_once_the_worker_is_gone() -> None:
    snap = _down_with_everything()
    # A restart: the board names the builder, and this process has no record of it.
    nodes = {nid: rec for nid, rec in snap.nodes.items() if nid != BUILDER}
    restores = {S: Restore(session_id=S, parties={BUILDER: "builder"})}
    snap = dataclasses.replace(snap, nodes=nodes, restores=restores)
    assert snap.left_behind(BUILDER) is not None

    snap = _lead_reads_the_workers(snap)

    assert snap.decisions["d-wkr"].first_delivered_at == 20.0
    assert snap.commands[_cid(1)].first_delivered_at == 20.0


def test_the_leads_read_marks_nothing_while_the_worker_can_still_run() -> None:
    snap, _ = _resumed(_down_with_everything(), S)
    assert not snap.of_earlier_run(BUILDER)

    snap = _lead_reads_the_workers(snap)

    assert snap.decisions["d-wkr"].first_delivered_at is None
    assert snap.commands[_cid(1)].first_delivered_at is None
    snap = _ended(snap, S)
    _, settled = _resumed(snap, S)
    assert [t for t in _told(settled) if t in WORKERS] == WORKERS


def test_a_worker_that_finished_its_turn_in_this_run_can_still_run() -> None:
    """A sub-agent's DONE in the run going now can be woken again, so it is not over."""
    snap, _ = _resumed(_down_with_everything(), S)
    snap, _ = step(snap, AgentFinished(BUILDER, AgentState.DONE, 15.0))
    assert not snap.of_earlier_run(BUILDER)

    snap = _lead_reads_the_workers(snap)

    assert snap.decisions["d-wkr"].first_delivered_at is None
    assert snap.commands[_cid(1)].first_delivered_at is None


def test_nobody_but_the_asker_and_its_sessions_lead_marks_it() -> None:
    snap = _relaunched(_down_with_everything())
    other: NodeId = (S, "a2")
    snap, _ = step(snap, _spawn(other, 11.0))

    snap, _ = step(snap, DecisionsRead(other, "rd", 20.0, "d-wkr"))
    snap, _ = step(snap, CommandsRead(other, "rc", 20.0, _cid(1)))
    snap, _ = step(snap, DecisionsRead(Z_LEAD, "rd", 20.0, "d-wkr"))

    assert snap.decisions["d-wkr"].first_delivered_at is None
    assert snap.commands[_cid(1)].first_delivered_at is None


class _Roles:
    def role_of(self, node: NodeId) -> str | None:
        return {LEAD: "lead", BUILDER: "builder"}.get(node)


def _gone_builder() -> Snapshot:
    """``s`` after a restart: its builder is named by the board and has no record."""
    snap = _down_with_everything()
    nodes = {nid: rec for nid, rec in snap.nodes.items() if nid != BUILDER}
    restores = {S: Restore(session_id=S, parties={BUILDER: "builder"})}
    return dataclasses.replace(snap, nodes=nodes, restores=restores)


def _read_through_the_tool(snap: Snapshot, reader: NodeId) -> tuple[Snapshot, list[str]]:
    """``reader`` calls read_commands for the builder's command; what it put on disk."""
    store = Store()
    store._snapshot = snap
    marked: list[str] = []
    bridge = Bridge()
    bridge.start()
    try:
        pending_read = bridge.submit(
            commandbus.read_commands(
                _Roles(),
                bridge,
                reader,
                {"command_id": _cid(1)},
                where=lambda command: None,
                mark=lambda command, at: marked.append(command.id),
            )
        )
        deadline = time.monotonic() + 5.0
        while not pending_read.done():
            assert time.monotonic() < deadline, "read_commands was never answered"
            for effect in store.apply_all(bridge.drain(), now=20.0):
                bridge.settle(effect)
        pending_read.result(timeout=5.0)
    finally:
        bridge.stop()
    return store.snapshot(), marked


def test_the_leads_read_of_a_gone_workers_command_outlives_a_restart() -> None:
    """
    The stamp is put on disk (``commandbus.record_delivered``) for what the
    store says it marked, so the command restored after the next restart is
    read and is not named at every settle from then on.
    """
    snap, marked = _read_through_the_tool(_gone_builder(), LEAD)

    assert marked == [_cid(1)]
    stamped = snap.commands[_cid(1)]
    assert stamped.first_delivered_at is not None

    # The restart: the command is read back from its files, stamp included.
    again = _ended(_gone_builder(), S)
    again = dataclasses.replace(
        again, commands={cid: c for cid, c in again.commands.items() if cid != _cid(1)}
    )
    again, _ = step(again, CommandsRestored(S, (stamped,)))
    _, settled = _resumed(again, S)

    assert (WakeReason.COMMAND_ENDED, _cid(1)) not in _told(settled)


def test_the_leads_read_of_a_running_workers_command_puts_nothing_on_disk() -> None:
    snap, _ = _resumed(_down_with_everything(), S)

    after, marked = _read_through_the_tool(snap, LEAD)

    assert marked == []
    assert after.commands[_cid(1)].first_delivered_at is None


# -- sf-resume-tell2 item 2: a pool-dropped wake leaves its ended decision untold ------


class _Pool:
    def __init__(self) -> None:
        self.woken: list[tuple[NodeId, str]] = []
        self.takes = True

    async def wake(
        self,
        node_id: NodeId,
        text: str | Callable[[], Awaitable[str | None]],
    ) -> Taken | NotTaken:
        written = text if isinstance(text, str) else await text()
        self.woken.append((node_id, written or ""))
        return Taken() if self.takes and written is not None else NotTaken("not taken")


async def _nothing() -> None:
    return None


@pytest.fixture
def shell() -> Iterator[Any]:
    """``s`` and ``z`` running, linked as #brand, through the frame loop."""
    bridge = Bridge()
    bridge.start()
    store = Store()
    for node in (LEAD, Z_LEAD):
        store.apply(_spawn(node, 0.0), now=0.0)
        store.apply(StateChanged(node, AgentState.AWAITING_INPUT), now=0.0)
    store.apply(ChannelLinked("k1", "brand", frozenset({S, Z}), "c", 1.0), now=1.0)
    state = app.AppState(store=store, bridge=bridge, settings=Settings())
    state.pool = _Pool()  # type: ignore[assignment]

    def frame(at: float, *intents: Intent) -> Snapshot:
        state.frame_now = at
        for intent in intents:
            bridge.emit(intent)
        # The push is written from a read of the store, and its fate said after.
        for _ in range(3):
            app.apply_intents(state)
            bridge.submit(_nothing()).result(timeout=5)
        snap: Snapshot = state.store.snapshot()
        return snap

    try:
        yield state, frame
    finally:
        bridge.stop()


def _answered_across(state: Any, frame: Any, takes: bool) -> Snapshot:
    """``s`` raises d-x on #brand, z is woken for it, then the operator answers it."""
    frame(10.0, raise_on(did="d-x"))
    frame(10.0 + app.WAKE_WINDOW_S)
    state.pool.takes = takes
    frame(20.0, DecisionAnswered("d-x", "yes"))
    snap: Snapshot = frame(20.0 + app.WAKE_WINDOW_S)
    assert any(
        root == Z_LEAD and "d-x" in text and "answered" in text for root, text in state.pool.woken
    )
    return snap


def test_a_dropped_wake_for_an_ended_channel_decision_is_named_at_the_leads_settle(
    shell: Any,
) -> None:
    state, frame = shell
    snap = _answered_across(state, frame, takes=False)

    assert (Z, "d-x") not in snap.peer_wakes.get("k1", PeerWakes()).heard
    assert [d.id for d in pending(snap, Z, 30.0).decisions_across_ended] == ["d-x"]

    frame(30.0, AgentFinished(Z_LEAD, AgentState.DONE, 30.0))
    frame(31.0, _spawn(Z_LEAD, 31.0))
    frame(32.0, SessionSettled(Z))

    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-x") in state.wakes.get(Z, [])


def test_a_delivered_wake_for_an_ended_channel_decision_is_told_once(shell: Any) -> None:
    state, frame = shell
    snap = _answered_across(state, frame, takes=True)

    assert (Z, "d-x") in snap.peer_wakes["k1"].heard
    assert pending(snap, Z, 30.0).decisions_across_ended == ()

    frame(30.0, AgentFinished(Z_LEAD, AgentState.DONE, 30.0))
    frame(31.0, _spawn(Z_LEAD, 31.0))
    frame(32.0, SessionSettled(Z))

    assert SessionWoken(Z, WakeReason.DECISION_ANSWERED, "d-x") not in state.wakes.get(Z, [])


# -- sf-resume-tell2 item 3: an end that is not known is not said to have happened -----


def _restored_unknown(survivor: bool = False) -> Snapshot:
    """``s`` holds a builder's command restored with no recorded end, unread."""
    run = Run(text="make it", shell="/bin/sh", cwd="/", timeout_s=600, started_at=WALL)
    command = Command(
        id=_cid(7),
        asker=BUILDER,
        asked="make it",
        reason="why",
        expects="what",
        asked_at=WALL,
        run=run,
        end=End(outcome=EndUnknown(), at=WALL + 1.0),
    )
    snap = _ended(linked(), S)
    snap, _ = step(snap, CommandsRestored(S, (command,)))
    assert snap.commands[_cid(7)].unread is True
    return snap


def test_a_restored_command_whose_end_is_unknown_is_named_and_not_said_to_have_ended() -> None:
    snap, settled = _resumed(_restored_unknown(), S)

    (named,) = [w for w in settled if w.reason is WakeReason.COMMAND_ENDED]
    line = waketext.wake_line(snap, named)

    assert "has ended" not in line
    assert "its end is not known" in line
    assert f'read_commands(command_id="{_cid(7)}") says what was found' in line
    assert "which builder" in line


def test_a_command_with_a_known_end_is_still_said_to_have_ended() -> None:
    snap, settled = _resumed(_down_with_everything(), S)
    (named,) = [w for w in settled if w.reason is WakeReason.COMMAND_ENDED]

    assert "has ended" in waketext.wake_line(snap, named)


# -- sf-resume-tell2 item 4: read_pending's empty sentence names every list it checked -


def test_read_pendings_empty_operator_sentence_names_the_ended_decisions_across() -> None:
    snap = linked()
    text = pending_text(snap, pending(snap, Z, 10.0), 10.0)

    assert "none is open across your links" not in text
    assert (
        "THE OPERATOR'S: nothing. No command or decision of your session is open or "
        "unread, no decision the lead across one of your links raised on it is open, "
        "or answered or dismissed without your being told, no wake is spaced in backoff "
        "on them, and no call of yours was given up at the gate."
    ) in text


# -- sf-resume-tell3: a lead's read of a gone worker's decision survives a restart ------


def _logged(snap: Snapshot, intent: Intent, now: float = 5.0) -> tuple[Snapshot, list[Any]]:
    """``intent`` applied, and the records the shell files for it in ``s``'s board log."""
    after, _ = _apply(snap, intent, now)
    facts = boardfacts.outcomes(snap, intent, after, now)
    return after, [f.record for f in facts if f.session_id == S]


def _worker_answered_then_gone() -> tuple[Snapshot, list[Any]]:
    """
    ``s``'s builder raised a decision the operator answered while ``s`` was down,
    and pptmstr restarted: the builder is named by the board and has no record.
    """
    records: list[Any] = []
    snap = linked()
    for intent in (
        DecisionRaised(BUILDER, decision("d-wkr", BUILDER), request_id="rq", at=3.0),
        AgentFinished(LEAD, AgentState.DONE, 4.0),
        DecisionAnswered("d-wkr", "go"),
    ):
        snap, filed = _logged(snap, intent)
        records += filed
    nodes = {nid: rec for nid, rec in snap.nodes.items() if nid != BUILDER}
    restores = {S: Restore(session_id=S, parties={BUILDER: "builder"})}
    snap = dataclasses.replace(snap, nodes=nodes, restores=restores)
    assert snap.left_behind(BUILDER) is not None
    return snap, records


def _restarted_from(records: list[Any]) -> list[tuple[WakeReason, str]]:
    """What ``s``'s settle names after a restart that restores its board from ``records``."""
    snap = Snapshot.empty()
    snap, _ = step(snap, _spawn(LEAD, 30.0))
    clock = Clock(wall=WALL, monotonic=30.0)
    snap, _ = step(snap, BoardRestored(S, boardlog.restore(records), clock))
    assert snap.decisions["d-wkr"].outcome is not None
    _, settled = step(snap, SessionSettled(S))
    return _told(settled)


def test_an_unread_answer_of_a_gone_worker_is_named_again_after_a_restart() -> None:
    """The control: without a read, the restored answer is still owed to the lead."""
    _, records = _worker_answered_then_gone()

    assert (WakeReason.DECISION_ANSWERED, "d-wkr") in _restarted_from(records)


def test_the_leads_read_of_a_gone_workers_decision_outlives_a_restart() -> None:
    """
    The DecisionsRead arm stamps it, the shell files that in the board log
    (``boardfacts.outcomes``, ``boardlog.AnswerDelivered``), and the board
    restored after the next restart holds the stamp, so the lead is not told
    of it again at every settle.
    """
    snap, records = _worker_answered_then_gone()

    snap, filed = _logged(snap, DecisionsRead(LEAD, "rd", 20.0, "d-wkr"))
    records += filed

    assert snap.decisions["d-wkr"].first_delivered_at == 20.0
    assert any(isinstance(r, boardlog.AnswerDelivered) for r in filed)
    assert (WakeReason.DECISION_ANSWERED, "d-wkr") not in _restarted_from(records)


# -- sf-resume-tell3: no text says the worker read what its lead may have read ---------


HANDED_TO_YOU = "to builder or, once that agent could no longer run, to you"


def _decision_read_by_lead() -> Decision:
    snap, _ = _worker_answered_then_gone()
    snap, _ = step(snap, DecisionsRead(LEAD, "rd", 20.0, "d-wkr"))
    return snap.decisions["d-wkr"]


def test_the_leads_whole_read_of_a_workers_answer_does_not_say_the_worker_read_it() -> None:
    read = _decision_read_by_lead()

    whole = decisiontext._decisions_text((read,), "d-wkr", 25.0, LEAD, lambda n: "builder")

    assert "builder first read" not in whole
    assert f"The operator's answer, first handed over 5 second(s) ago, {HANDED_TO_YOU}:" in whole


def test_the_leads_list_of_a_workers_answer_does_not_say_the_worker_read_it() -> None:
    read = _decision_read_by_lead()

    listed = decisiontext._decisions_text((read,), None, 25.0, LEAD, lambda n: "builder")

    assert "builder first read" not in listed
    assert (
        f"The operator answered, and the answer was first handed over 5 second(s) ago, "
        f"{HANDED_TO_YOU}: "
    ) in listed


def test_a_dismissal_the_lead_reads_is_worded_the_same_way() -> None:
    dismissed = dataclasses.replace(
        _decision_read_by_lead(), outcome=Dismissed(at=8.0), first_delivered_at=20.0
    )

    whole = decisiontext._decisions_text((dismissed,), "d-wkr", 25.0, LEAD, lambda n: "builder")

    assert (
        f"The operator closed it without answering, first handed over 5 second(s) ago, "
        f"{HANDED_TO_YOU}. No answer exists."
    ) in whole


def test_a_channel_decision_is_still_said_to_be_read_by_the_lead_that_raised_it() -> None:
    """A lead's decision is stamped by its own read alone, so who read it is known."""
    raised = dataclasses.replace(
        decision("d-z", Z_LEAD),
        channel="brand",
        link="k1",
        outcome=Answered("go", at=8.0),
        first_delivered_at=20.0,
    )

    whole = decisiontext._decisions_text((raised,), "d-z", 25.0, LEAD, lambda n: "lead")

    assert "first read 5 second(s) ago:" in whole
    assert "handed over" not in whole


def test_the_leads_read_of_a_workers_command_does_not_say_the_worker_read_it() -> None:
    snap, _ = _read_through_the_tool(_gone_builder(), LEAD)
    stamped = snap.commands[_cid(1)]
    assert stamped.first_delivered_at is not None
    now = stamped.first_delivered_at + 5.0

    whole = commandbus.commands_text((stamped,), _cid(1), now, LEAD, lambda n: "builder")

    assert "builder first read" not in whole
    assert f"How it ended was first handed over 5 second(s) ago, {HANDED_TO_YOU}." in whole


def test_the_panes_say_a_workers_read_may_have_been_its_leads() -> None:
    worker = dataclasses.replace(_decision_read_by_lead(), first_delivered_at=70.0)
    own = dataclasses.replace(worker, asker=LEAD)

    assert decision_view.delivery_label(worker, "builder", 100.0) == DecisionLine(
        "answer first handed over 30s ago, to builder or, once builder could no longer run,"
        " to its lead"
    )
    assert decision_view.delivery_label(own, "lead", 100.0) == DecisionLine(
        "answer first read by lead 30s ago"
    )

    snap, _ = _read_through_the_tool(_gone_builder(), LEAD)
    command = snap.commands[_cid(1)]
    lead_own = dataclasses.replace(command, asker=LEAD)
    assert command_view.delivery_line(command, "builder") == CommandLine(
        "read by builder, or by its lead once builder could no longer run", Tone.DIM
    )
    assert command_view.delivery_line(lead_own, "lead") == CommandLine("read by lead", Tone.DIM)
