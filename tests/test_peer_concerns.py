"""
A message between leads is a ``model.Concern`` with a channel, read through its
own inbox and filed under its own record kind.

Three pins, each catching what the others cannot. The kind pin sees what an older
build dispatches on and nothing of the store; the round trip sees the store and
nothing of the kind; the inbox split sees which tool a message reaches. The
fourth test is what the kind buys: a build that predates peer messages reads one
as a record it does not know, never as team mail.
"""

from __future__ import annotations

import dataclasses
import json
import random

import pytest

from pptmstr import boardlog
from pptmstr.boardfacts import outcomes
from pptmstr.boardlog import Clock, Delivered
from pptmstr.channels import facts as channel_facts
from pptmstr.channels.records import AS_OF_OTHER_LINK_REF, EVERY_CHANNEL, PeerRefusal
from pptmstr.command import Command, End, Exited, Refused, Run
from pptmstr.effects import InboxDelivered, PeerSettled
from pptmstr.intents import (
    AgentSpawned,
    BoardRestored,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    ConcernPosted,
    ConcernWithdrawn,
    InboxRead,
    Intent,
    PeerInboxRead,
    PeerSent,
)
from pptmstr.journal import codec
from pptmstr.model import AS_OF_SENT, Concern, ConcernState, MessageStatus, NodeId, Snapshot
from pptmstr.store import _apply

S, Z = "s", "z"
LEAD: NodeId = (S, None)
BUILDER: NodeId = (S, "a1")
Z_LEAD: NodeId = (Z, None)

_WROTE = Clock(wall=10_000.0, monotonic=500.0)
_READ = Clock(wall=10_600.0, monotonic=40.0)
_SHIFT = (_READ.monotonic - _READ.wall) - (_WROTE.monotonic - _WROTE.wall)

# Every kind a build before peer messages decodes. A peer message filed under any
# of these is read by such a build as whatever that kind means there. Written out
# rather than read off ``boardlog.KINDS``, which ``peer-posted`` has joined: a
# set derived from it would let the pin pass with the kind in it.
PRE_PEER_KINDS = frozenset(
    {
        "task-declared",
        "task-claimed",
        "task-released",
        "task-reclaimed",
        "task-version-handed",
        "task-completed",
        "task-closed",
        "task-amended",
        "task-writes-accrued",
        "concern-posted",
        "concern-edited",
        "concern-withdrawn",
        "concerns-delivered",
        "recording-stopped",
    }
)


def started() -> Snapshot:
    snap = Snapshot.empty()
    for node, parent, agent_type in (
        (LEAD, None, None),
        (BUILDER, LEAD, "builder"),
        (Z_LEAD, None, None),
    ):
        spawned = AgentSpawned(
            node_id=node,
            parent=parent,
            task="do a thing",
            model="claude-opus-5",
            started_at=0.0,
            agent_type=agent_type,
            cwd="/w" if parent is None else None,
        )
        snap, _ = _apply(snap, spawned, 0.0)
    return snap


def peer(cid: str = "c-1", **fields: object) -> Concern:
    values: dict[str, object] = {
        "id": cid,
        "sender": LEAD,
        "recipient": Z_LEAD,
        "subject": "subject",
        "body": "body",
        "posted_at": 3.0,
        "channel": "brand",
        "link": "k1",
        "needs_answer": True,
        "re": "c-000000000000",
        "quiet": False,
        "task_id": "t-1",
        "incident": True,
    }
    values.update(fields)
    return Concern(**values)  # type: ignore[arg-type]


def team(cid: str, sender: NodeId, recipient: NodeId, at: float) -> Concern:
    return Concern(cid, sender, recipient, "subject", "body", posted_at=at, channel=None)


def apply(snap: Snapshot, *intents: Intent) -> tuple[Snapshot, list[boardlog.Record]]:
    records: list[boardlog.Record] = []
    for intent in intents:
        after, _ = _apply(snap, intent, 5.0)
        records.extend(f.on_the_wall(_WROTE) for f in outcomes(snap, intent, after, 5.0))
        snap = after
    return snap, records


# -- (a) the kind pin --------------------------------------------------------------


def test_a_concern_with_a_channel_is_in_no_board_log_and_is_its_links() -> None:
    """
    A peer message is its link's (planning/2026-11-20-a-link-owns-its-conversation.md,
    D1): nothing of it reaches a board log, so no build reading a board can take
    it for team mail, and its link's conversation holds it under a link kind.
    """
    before = started()
    intent = ConcernPosted(LEAD, peer())
    after, records = apply(before, intent)

    assert records == []
    said = channel_facts.said(before, intent, after, 5.0)
    kinds = [json.loads(codec.encode(channel_facts.encode(f)))["kind"] for _, f in said]
    assert kinds == ["link-message-posted"]
    assert kinds[0] not in PRE_PEER_KINDS and kinds[0] not in boardlog.KINDS.by_name


def test_a_concern_without_a_channel_is_still_filed_as_it_always_was() -> None:
    _, records = apply(started(), ConcernPosted(BUILDER, team("c-1", BUILDER, LEAD, 3.0)))

    assert [json.loads(codec.encode(record))["kind"] for record in records] == ["concern-posted"]


def test_the_frozen_list_is_still_decoded_and_never_held_peer_posted() -> None:
    """
    ``PRE_PEER_KINDS`` is the vocabulary of the builds that predate peer
    messages, and it is frozen: it is never extended. A kind added after it is
    unknown to those builds by definition, so the decoder may grow beyond it
    without this failing. What must hold is that every frozen kind is still
    decoded, and that ``peer-posted`` is one of the kinds beyond it.
    """
    assert PRE_PEER_KINDS <= set(boardlog.KINDS.by_name)
    assert "peer-posted" in set(boardlog.KINDS.by_name) - PRE_PEER_KINDS


# -- (b) the end-to-end round trip -------------------------------------------------


def test_a_peer_message_restored_into_another_process_keeps_every_field() -> None:
    """
    ``ConcernPosted``, the facts its link's conversation is given, their text,
    read back, folded and handed to a store holding only the sender's card. One
    message waiting and one already handed over, so the delivery takes the same
    path for a peer message as for any other mark on it.

    ``incident`` is not kept: a link's message record has no field for it, and
    ``send_to_peer`` sets none (``intents.PeerSent``).
    """
    waiting = peer("c-1", incident=False)
    handed = peer(
        "c-2",
        posted_at=3.5,
        state=ConcernState.DELIVERED,
        delivered_at=4.0,
        needs_answer=False,
        re=None,
        quiet=True,
        channel="ops",
        link="k2",
        incident=False,
    )
    snap0 = started()
    first = snap0
    said: list[tuple[channel_facts.LinkKey, channel_facts.Message]] = []
    for intent in (ConcernPosted(LEAD, waiting), ConcernPosted(LEAD, handed)):
        after, _ = _apply(first, intent, 5.0)
        said += [
            (link, dataclasses.replace(fact, at=_WROTE.wall_at(fact.at)))
            for link, fact in channel_facts.said(first, intent, after, 5.0)
        ]
        first = after
    assert [type(f) for _, f in said] == [
        channel_facts.MessagePosted,
        channel_facts.MessagePosted,
        channel_facts.MessagesDelivered,
    ]

    mail: list[Concern] = []
    for link in dict.fromkeys(link for link, _ in said):
        read = [
            channel_facts.decode_message(
                codec.decode(codec.encode(channel_facts.encode(f)), boardlog.KINDS)  # type: ignore[arg-type]
            )
            for k, f in said
            if k == link
        ]
        assert not any(isinstance(r, channel_facts.Malformed) for r in read)
        folded = channel_facts.conversation(link, read, _READ)  # type: ignore[arg-type]
        assert folded.unplaced == 0
        mail += folded.messages

    sender_only, _ = _apply(
        Snapshot.empty(),
        AgentSpawned(node_id=LEAD, parent=None, task="t", model="m", started_at=0.0, cwd="/w"),
        0.0,
    )
    snap, effects = _apply(sender_only, ChannelsRestored((), messages=tuple(mail)), _READ.monotonic)

    assert effects == ()
    for cid in ("c-1", "c-2"):
        held = first.concerns[cid]
        restored = snap.concerns[cid]
        assert restored == dataclasses.replace(
            held,
            posted_at=held.posted_at + _SHIFT,
            delivered_at=None if held.delivered_at is None else held.delivered_at + _SHIFT,
        )
    # Spelled out, so a field that both sides lost to its default cannot pass.
    one, two = snap.concerns["c-1"], snap.concerns["c-2"]
    assert (one.channel, one.link, one.needs_answer, one.re, one.quiet) == (
        "brand",
        "k1",
        True,
        "c-000000000000",
        False,
    )
    assert (two.channel, two.link, two.needs_answer, two.re, two.quiet) == (
        "ops",
        "k2",
        False,
        None,
        True,
    )
    assert (one.state, two.state) == (ConcernState.POSTED, ConcernState.DELIVERED)
    assert snap.peer_inbox_of(Z_LEAD, EVERY_CHANNEL) == (one,)
    assert snap.inbox_of(Z_LEAD) == ()


# -- (c) the inbox split -----------------------------------------------------------


def _mailbag(seed: int) -> Snapshot:
    """Team and peer mail to every node, in every state, posted in no order."""
    rng = random.Random(seed)
    nodes = (LEAD, BUILDER, Z_LEAD)
    snap = started()
    for n in range(30):
        state = rng.choice((ConcernState.POSTED,) * 3 + (ConcernState.DELIVERED,))
        channel = rng.choice((None, "brand", "ops"))
        # A peer message runs between two sessions' leads, the only way the
        # store files one (``model.peer_addressed``).
        sender, recipient = (
            rng.choice(((LEAD, Z_LEAD), (Z_LEAD, LEAD)))
            if channel is not None
            else (rng.choice(nodes), rng.choice(nodes))
        )
        concern = Concern(
            f"c-{n}",
            sender,
            recipient,
            "subject",
            "body",
            posted_at=rng.uniform(0.0, 10.0),
            state=state,
            delivered_at=1.0 if state is ConcernState.DELIVERED else None,
            channel=channel,
            link=None if channel is None else f"k-{channel}",
        )
        snap, _ = _apply(snap, ConcernPosted(concern.sender, concern), 5.0)
    return snap


@pytest.mark.parametrize("seed", range(20))
def test_the_two_inboxes_split_the_waiting_mail_with_nothing_in_both(seed: int) -> None:
    snap = _mailbag(seed)

    for node in (LEAD, BUILDER, Z_LEAD):
        mine = snap.inbox_of(node)
        peers = snap.peer_inbox_of(node, EVERY_CHANNEL)
        waiting = {
            c.id
            for c in snap.concerns.values()
            if c.recipient == node and c.state is ConcernState.POSTED
        }
        assert {c.id for c in mine} & {c.id for c in peers} == set()
        assert {c.id for c in mine} | {c.id for c in peers} == waiting
        assert all(c.channel is None for c in mine)
        assert all(c.channel is not None for c in peers)
        for box in (mine, peers):
            assert [c.posted_at for c in box] == sorted(c.posted_at for c in box)
        by_channel = [c.id for name in ("brand", "ops") for c in snap.peer_inbox_named(node, name)]
        assert sorted(by_channel) == sorted(c.id for c in peers)


def test_a_team_read_hands_over_no_peer_message_and_files_no_delivery_for_one() -> None:
    """
    ``read_inbox`` is the team's tool. A peer message waiting beside a concern
    is neither handed over by it nor marked delivered in the store or the log.
    """
    snap, _ = apply(
        started(),
        ConcernPosted(Z_LEAD, peer("c-1", sender=Z_LEAD, recipient=LEAD)),
        ConcernPosted(BUILDER, team("c-2", BUILDER, LEAD, 4.0)),
    )
    assert set(snap.concerns) == {"c-1", "c-2"}

    after, effects = _apply(snap, InboxRead(LEAD, request_id="r1", at=6.0), 6.0)
    facts = outcomes(snap, InboxRead(LEAD, request_id="r1", at=6.0), after, 6.0)

    (answer,) = effects
    assert isinstance(answer, InboxDelivered)
    assert [c.id for c in answer.concerns] == ["c-2"]
    assert after.concerns["c-1"].state is ConcernState.POSTED
    assert [f.record for f in facts] == [Delivered(6.0, ("c-2",))]


# -- (d) a build that predates peer messages -----------------------------------------


def test_peer_mail_an_earlier_build_filed_in_a_board_log_is_read_past_whole() -> None:
    """
    R8 (planning/2026-11-20-a-link-owns-its-conversation.md): a board log an
    earlier build wrote holds ``peer-posted`` and the delivery naming it. Its
    board restores whole and is not refused, and the message is not placed:
    mail of a link made before conversations were kept delivers nothing (D2).
    """
    posted = boardlog.PeerPosted(
        at=_WROTE.wall,
        concern_id="c-1",
        sender="lead",
        recipient="lead",
        subject="subject",
        body="body",
        channel="brand",
        link="k1",
        task_id=None,
        basis=None,
        incident=False,
        sender_id=(S,),
        recipient_id=(Z,),
        needs_answer=True,
        re=None,
        quiet=False,
    )
    records: list[boardlog.Record] = [
        posted,
        Delivered(_WROTE.wall + 1.0, ("c-1",)),
        boardlog.PeerRetracted(_WROTE.wall + 2.0, "c-1"),
    ]
    read = [codec.decode(codec.encode(record), boardlog.KINDS) for record in records]
    board = boardlog.restore(r for r in read if not isinstance(r, codec.Malformed))
    assert not board.short and len(board.concerns) == 1

    snap, _ = _apply(started(), BoardRestored(S, board, _READ), _READ.monotonic)

    report = snap.restores[S]
    assert report.unplaced == () and not report.short and report.adoptable
    assert "c-1" not in snap.concerns
    assert report.concerns == 0


# -- supersedes, status, as_of and source (msg-1) -----------------------------------


M1, M2, M3, M4 = (f"c-00000000000{n}" for n in range(1, 5))
CMD = "cmd-20261120T120000Z-0123456789ab"
# The bus's two readings at a send: the store's clock and the wall clock.
SENT_AT, SENT_WALL = 50.0, 1_700_000_050.0


def _linked(*more: Intent) -> Snapshot:
    snap = started()
    for intent in (ChannelLinked("k1", "brand", frozenset({S, Z}), "charter", 1.0), *more):
        snap, _ = _apply(snap, intent, 2.0)
    return snap


def _send(
    snap: Snapshot, cid: str, sender: NodeId = LEAD, at: float = SENT_AT, **fields: object
) -> tuple[Snapshot, PeerRefusal | None]:
    sent = PeerSent(sender, "rq", cid, "brand", "subject", "body", at, **fields)  # type: ignore[arg-type]
    after, effects = _apply(snap, sent, at)
    (settled,) = [e for e in effects if isinstance(e, PeerSettled)]
    return after, settled.refusal


def _read(snap: Snapshot, reader: NodeId = Z_LEAD) -> Snapshot:
    after, _ = _apply(snap, PeerInboxRead(reader, "rq", 60.0, "brand"), 60.0)
    return after


def test_a_message_stating_none_of_the_fields_is_filed_and_logged_as_before() -> None:
    """
    The property's first half: no field stated is no field held, and the link's
    record of such a message -- or of one written before the fields existed,
    which has none of their keys -- reads back as the same message.
    """
    sent = PeerSent(LEAD, "rq", M1, "brand", "subject", "body", SENT_AT, needs_answer=True)
    before = _linked()
    snap, _ = _apply(before, sent, SENT_AT)
    held = snap.concerns[M1]
    assert (held.supersedes, held.status, held.as_of, held.as_of_wall, held.source) == (None,) * 5

    (posted,) = [
        f
        for _, f in channel_facts.said(before, sent, snap, SENT_AT)
        if isinstance(f, channel_facts.MessagePosted)
    ]
    new_keys = ("supersedes", "status", "as_of", "as_of_wall", "source")
    written = json.loads(channel_facts.encode(posted).text)  # type: ignore[union-attr]
    assert all(written[k] is None for k in new_keys)
    older = {k: v for k, v in written.items() if k not in new_keys}
    record = codec.Unrecognised(at=posted.at, kind=posted.KIND, text=json.dumps(older))
    assert channel_facts.decode_message(record) == posted


def test_a_superseded_question_is_owed_by_nobody_and_listed_unread_by_nobody() -> None:
    """The property's second half, over every list of owed questions."""
    snap, _ = _send(_linked(), M1, needs_answer=True)
    unread_question = snap
    snap = _read(snap)
    assert [c.id for c in snap.awaiting_answer()] == [M1]

    snap, refusal = _send(snap, M2, at=70.0, supersedes=M1)
    assert refusal is None
    assert snap.superseded()[M1].id == M2
    assert snap.awaiting_answer() == ()
    assert snap.owed_answers(Z, EVERY_CHANNEL) == ()
    left = snap.left_on("k1", Z)
    assert left is None or M1 not in left.you_owe

    # Unread when superseded: not listed as an unread question either.
    before, _ = _send(unread_question, M2, at=70.0, supersedes=M1)
    assert unread_question.questions_unread() != () and before.questions_unread() == ()


def test_the_new_message_owes_an_answer_in_its_own_right_when_it_asks_for_one() -> None:
    snap, _ = _send(_linked(), M1, needs_answer=True)
    snap, _ = _send(_read(snap), M2, at=70.0, supersedes=M1, needs_answer=True)
    snap = _read(snap)
    assert [c.id for c in snap.awaiting_answer()] == [M2]


def test_a_correction_withdrawn_before_it_was_read_never_arrived_and_after_it_still_stands() -> (
    None
):
    snap, _ = _send(_read(_send(_linked(), M1, needs_answer=True)[0]), M2, at=70.0, supersedes=M1)
    unread_then_gone, _ = _apply(snap, ConcernWithdrawn(M2, node_id=LEAD, peer_only=True), 71.0)
    assert M1 not in unread_then_gone.superseded()
    assert [c.id for c in unread_then_gone.awaiting_answer()] == [M1]

    read = _read(snap)
    read_then_gone, _ = _apply(read, ConcernWithdrawn(M2, node_id=LEAD, peer_only=True), 71.0)
    assert read_then_gone.concerns[M2].state is ConcernState.WITHDRAWN
    assert read_then_gone.superseded()[M1].id == M2
    assert read_then_gone.awaiting_answer() == ()


def test_a_supersession_is_refused_for_each_reason_r2_gives() -> None:
    base, _ = _send(_linked(), M1)
    theirs, _ = _send(base, M2, sender=Z_LEAD)
    assert _send(theirs, M3, supersedes=M2)[1] is PeerRefusal.SUPERSEDES_NOT_YOURS
    assert _send(base, M3, supersedes="c-00000000000f")[1] is PeerRefusal.SUPERSEDES_NOT_YOURS
    assert _send(base, M3, supersedes=M1, quiet=True)[1] is PeerRefusal.SUPERSEDES_QUIET

    gone, _ = _apply(base, ConcernWithdrawn(M1, node_id=LEAD, peer_only=True), 51.0)
    assert _send(gone, M3, supersedes=M1)[1] is PeerRefusal.SUPERSEDES_WITHDRAWN

    once, refusal = _send(base, M2, at=60.0, supersedes=M1)
    assert refusal is None
    assert _send(once, M3, at=61.0, supersedes=M1)[1] is PeerRefusal.SUPERSEDES_SUPERSEDED
    # The chain goes on from the latest.
    assert _send(once, M3, at=61.0, supersedes=M2)[1] is None

    # Another link's message, under a name that was closed and linked again.
    moved, _ = _apply(base, ChannelClosed("k1", 62.0), 62.0)
    moved, _ = _apply(moved, ChannelLinked("k2", "brand", frozenset({S, Z}), "charter", 63.0), 63.0)
    assert _send(moved, M3, at=70.0, supersedes=M1)[1] is PeerRefusal.SUPERSEDES_OTHER_LINK
    # Refused, each files nothing.
    assert M3 not in _send(base, M3, supersedes=M1, quiet=True)[0].concerns


def _with_command(snap: Snapshot, session: str, ran: bool) -> Snapshot:
    run = Run(text="gh pr view 1", shell="/bin/sh", cwd="/w", timeout_s=600, started_at=1.0)
    end = End(Exited(0), at=1_700_000_010.0) if ran else End(Refused("no"), at=1_700_000_010.0)
    command = Command(
        id=CMD,
        asker=(session, None),
        asked="gh pr view 1",
        reason="r",
        expects="e",
        asked_at=1_700_000_000.0,
        run=run if ran else None,
        end=end,
    )
    return dataclasses.replace(snap, commands={CMD: command})


def test_as_of_resolves_to_a_time_pptmstr_holds_and_is_kept_beside_the_reference() -> None:
    snap, refusal = _send(_linked(), M1, as_of=AS_OF_SENT, wall_at=SENT_WALL)
    assert refusal is None
    assert (snap.concerns[M1].as_of, snap.concerns[M1].as_of_wall) == (AS_OF_SENT, SENT_WALL)

    ran = _with_command(_linked(), S, ran=True)
    snap, refusal = _send(ran, M1, as_of=CMD, wall_at=SENT_WALL)
    assert refusal is None and snap.concerns[M1].as_of_wall == 1_700_000_010.0

    # A message the sender was handed on this link: its send time, on the wall clock.
    theirs, _ = _send(_linked(), M1, sender=Z_LEAD, at=20.0)
    handed = _read(theirs, LEAD)
    snap, refusal = _send(handed, M2, as_of=M1, wall_at=SENT_WALL)
    assert refusal is None
    assert snap.concerns[M2].as_of_wall == SENT_WALL - (SENT_AT - 20.0)


@pytest.mark.parametrize(
    ("setup", "as_of", "wall_at", "refusal"),
    [
        ("linked", "14:02", SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
        ("linked", "2026-11-20T14:02", SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
        ("linked", AS_OF_SENT, None, PeerRefusal.AS_OF_UNRESOLVED),
        ("linked", CMD, SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
        ("refused command", CMD, SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
        ("their command", CMD, SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
        ("not handed", M1, SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
        ("own message", M1, SENT_WALL, PeerRefusal.AS_OF_UNRESOLVED),
    ],
)
def test_an_as_of_pptmstr_cannot_resolve_is_refused_and_files_nothing(
    setup: str, as_of: str, wall_at: float | None, refusal: PeerRefusal
) -> None:
    snap = {
        "linked": _linked(),
        "refused command": _with_command(_linked(), S, ran=False),
        "their command": _with_command(_linked(), Z, ran=True),
        "not handed": _send(_linked(), M1, sender=Z_LEAD, at=20.0)[0],
        "own message": _send(_linked(), M1, at=20.0)[0],
    }[setup]
    after, said = _send(snap, M2, as_of=as_of, wall_at=wall_at)
    assert said is refusal and M2 not in after.concerns


def _handed_then_relinked(subject: str = "subject", body: str = "body") -> Snapshot:
    """
    LEAD handed Z's ``M1`` over k1, then k1 closed and the same pair linked
    again as k2 under the same name: ``M1`` is a message LEAD was handed on
    another of its links.
    """
    theirs, _ = _apply(_linked(), PeerSent(Z_LEAD, "rq", M1, "brand", subject, body, 20.0), 20.0)
    handed = _read(theirs, LEAD)
    moved, _ = _apply(handed, ChannelClosed("k1", 62.0), 62.0)
    moved, _ = _apply(moved, ChannelLinked("k2", "brand", frozenset({S, Z}), "charter", 63.0), 63.0)
    return moved


def test_an_as_of_naming_another_links_message_resolves_to_its_time_and_stores_the_marker() -> None:
    after, refusal = _send(_handed_then_relinked(), M2, at=70.0, as_of=M1, wall_at=SENT_WALL)
    assert refusal is None
    held = after.concerns[M2]
    assert held.link == "k2"
    assert (held.as_of, held.as_of_wall) == (AS_OF_OTHER_LINK_REF, SENT_WALL - (70.0 - 20.0))


def test_an_as_of_on_another_link_writes_no_byte_of_that_message_into_this_links_record() -> None:
    """
    The must-not-break, at the store and at the link's record: neither the
    other link's message id, nor its subject, nor its body reaches the new
    message, held or written.
    """
    subject, body = "zebra-quartz-subject", "obsidian-lantern-body"
    before = _handed_then_relinked(subject, body)
    sent = PeerSent(LEAD, "rq", M2, "brand", "s", "b", 70.0, as_of=M1, wall_at=SENT_WALL)
    after, _ = _apply(before, sent, 70.0)
    held = after.concerns[M2]
    written = [
        channel_facts.encode(fact).text  # type: ignore[union-attr]
        for _, fact in channel_facts.said(before, sent, after, 70.0)
    ]
    assert written
    for text in (repr(held), *written):
        for leaked in (M1, subject, body):
            assert leaked not in text


def test_an_as_of_naming_another_links_message_never_handed_is_still_refused() -> None:
    theirs, _ = _send(_linked(), M1, sender=Z_LEAD, at=20.0)
    moved, _ = _apply(theirs, ChannelClosed("k1", 62.0), 62.0)
    moved, _ = _apply(moved, ChannelLinked("k2", "brand", frozenset({S, Z}), "charter", 63.0), 63.0)
    after, refusal = _send(moved, M2, at=70.0, as_of=M1, wall_at=SENT_WALL)
    assert refusal is PeerRefusal.AS_OF_UNRESOLVED and M2 not in after.concerns


def test_the_fields_ride_the_links_message_record_and_restore_as_stated() -> None:
    snap, _ = _send(_linked(), M1)
    sent = PeerSent(
        LEAD,
        "rq",
        M2,
        "brand",
        "subject",
        "body",
        70.0,
        supersedes=M1,
        status=MessageStatus.CONFIRMED,
        as_of=AS_OF_SENT,
        source="acme/api#12 @ 3f2a",
        wall_at=SENT_WALL,
    )
    after, _ = _apply(snap, sent, 70.0)
    (posted,) = [
        f
        for _, f in channel_facts.said(snap, sent, after, 70.0)
        if isinstance(f, channel_facts.MessagePosted)
    ]
    assert (posted.supersedes, posted.status, posted.as_of, posted.as_of_wall, posted.source) == (
        M1,
        "confirmed",
        AS_OF_SENT,
        SENT_WALL,
        "acme/api#12 @ 3f2a",
    )
    assert channel_facts.decode_message(channel_facts.encode(posted)) == posted
    # A status word this build does not define reads as unstated, not as damage.
    odd = dataclasses.replace(posted, status="settled")
    assert channel_facts.decode_message(channel_facts.encode(odd)) == odd
