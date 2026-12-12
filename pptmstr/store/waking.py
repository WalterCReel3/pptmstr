"""
Waking a lead for its peer mail (Decided 10): ``Snapshot.peer_wakes``, the
wakes a step orders, and the obligations a link owes the operator.

Pure: no SDK, no clock, no IO. Nothing outside ``pptmstr.store`` imports it
(``tests/test_layers.py``); ``store._apply`` is the step it is part of.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from types import MappingProxyType

from ..channels.records import THE_OPERATOR, WITHDRAW_PEER_TOOL, Channel, ChannelId
from ..effects import Effect, SessionWoken, WakeReason
from ..gate.tools import peer_channel
from ..intents import (
    AgentFinished,
    ApprovalRequested,
    ApprovalResolved,
    BoardRestored,
    ChannelClosed,
    ChannelsRestored,
    ConcernEdited,
    ConcernWithdrawn,
    DecisionAnswered,
    DecisionDismissed,
    DecisionRaised,
    DecisionWakeSent,
    Intent,
    LinkCharterEdited,
    LinkCheckInDue,
    LinkPaused,
    LinkPauseLifted,
    LinkSwept,
    LinkWaitDue,
    MailCarried,
    PeerInboxRead,
    PeerMailHanded,
    PeerSent,
    PeerWakeSent,
    SessionSettled,
    StateChanged,
)
from ..model import (
    AgentState,
    Answered,
    CheckInDue,
    CheckInTold,
    Concern,
    Decision,
    DecisionId,
    Dismissed,
    NodeId,
    Obligation,
    PeerMailHeld,
    PeerQuestionUnanswered,
    PeerStop,
    PeerWakes,
    Snapshot,
    WakeSpent,
    wake_spacing,
    why_held,
)
from .peers import _read_covers


def _peer_waking(
    before: Snapshot, intent: Intent, world: Snapshot, now: float
) -> tuple[Snapshot, tuple[Effect, ...]]:
    """
    ``world`` with what ``intent`` did to waking (``Snapshot.peer_wakes``), and
    the wakes it orders. **Delivery first**: a message that is not ``quiet``
    wakes the lead it reaches, so no message waits on a lead remembering to
    look (Decided 10).

    - **What wakes.** A message filed by ``PeerSent`` that is not quiet wakes
      its recipient's session. So does mail already waiting, at a session's
      ``SessionSettled`` (its link mail and its restore are in the store) and,
      for a running peer, at a member's ``BoardRestored``.
    - **A decision raised on a channel wakes the other members' leads**
      through the same per-link wake (``PeerWakes.untold``), whose push names
      it by id beside the mail: an agent's act like a message, so it is
      coalesced with the link's mail and spaced with it. The decisions
      still open on its links are named again to a lead at its
      ``SessionSettled``, and to its peers at an asker's
      ``BoardRestored``. The operator's answer is not this: it wakes every
      member apart from this, uncounted (``_decided``).
    - **An answer a lead was down for is named at its resume.** A channel
      decision the other lead raised, answered or dismissed while this lead's
      session could not be woken, is named to it at its ``SessionSettled``
      with a wake of the answer's own reason, uncounted. A lead is marked as
      told (``PeerWakes.heard``) when the shell sends it a wake naming one
      (``DecisionWakeSent``), whether that was the operator's answer or a
      settle, so each is named once a run; a wake the shell dropped, its
      session failing or closed first, marks nothing. An asker's
      ``BoardRestored`` that brings back ones it raised names them to its
      running peers in the same way. Nothing is logged, so
      after a restart every ended decision on a live link is named again at
      the lead's first resume: repetition bounded by resumes, taken over
      growing the log with a read receipt. How many one wake names is bounded
      where its text is written (``waketext.WAKE_DECISIONS_NAMED``).
    - **So is what its own session was handed and has not read** (``_own_ended``):
      at a ``SessionSettled``, a wake for every decision raised in the
      session, on its board or a channel, that the operator answered or
      dismissed, and every command that ended, each not yet read by its
      asker, its workers' included. Uncounted, and named at each settle until read: the
      read receipt is the decision's or the command's own, and is logged.
    - **Coalesced per link, from the order to the push's fate** (Decided 14).
      A session pending on a link is not woken again on it: the push carries
      what is waiting when it is handed over. Its fate ends it: taken
      (``PeerMailHanded``), it is delivered and told, and the link is ordered
      again while actionable mail or a decision owed remains, which is how a
      push past its budget is followed by the next; not taken
      (``PeerWakeSent.undelivered``), the link is ordered again while anything
      is owed. A wake the shell dropped at its due ends it with nothing
      ordered, and so does a ``PeerInboxRead`` by its lead for the links the
      read covered and that owe it no decision, or the link having nothing
      left for it to read (a withdrawal). Every push after the first waits
      out the link's spacing (``PeerWakes.next_wake_at``).
    - **Who can be woken** is ``_wakeable``'s: what a session that is not
      there to be woken was owed is forgotten, and asked again at its next
      ``SessionSettled``. Its mail stays waiting in the store.
    - **A resume clears what its lead was owed on every link and wakes it.**
      At ``SessionSettled`` the session is let go of (``PeerWakes.without``):
      pending and owed decisions. Its wake is then asked again, spaced as the
      link is. The chain itself is left as it is.
    - **A question the lead read and has not answered is named at its
      settle.** A lead that owes an answer on a live link
      (``Snapshot.owed_answers``) is woken on it at its ``SessionSettled``,
      with nothing else waiting, and the push names those questions by id
      (``PeerWakes.owing``). Only this asks it: the push's fate lets it go
      and asks nothing again for it, so a lead that ends its turn without
      answering is not woken for them before its next settle.
    - **The backoff.** An actionable message a lead sends on a link from a
      turn that link's own push opened (``PeerWakes.woke``) is a hop on it;
      any other actionable send on it starts the chain again, and so does the
      operator acting on the link (``_moved``), which also ends its spacing
      at once. From ``PEER_WAKE_CHAIN`` hops the spacing grows
      (``model.wake_spacing``). Nothing is held: mail goes, later.

    - **A link closed with mail left on it is told to both its leads**
      (``PeerWakes.closed_untold``, ``Snapshot.left_on``): each member running
      at the close is woken on it once, uncounted, and one that is down is
      woken at its next ``SessionSettled``. Its next ``read_peer_messages``,
      on any channel, lets it go: the shell reports a dropped wake as it does
      a sent one, so a wake alone is not taken as told. No row is
      raised for it (planning/2026-10-18-building-the-inter-lead-channel.md):
      the operator saw the counts when they confirmed the close. Who is
      still to be told is kept in the link's told log, and a restart hands
      it back (``ChannelsRestored.untold``), so a lead down at the close and
      not resumed before pptmstr restarts is told at its settle after it. An
      earlier link a relink's sweep closed with mail on it reaches the store
      as it is swept (``LinkSwept``) and is told the same way, as swept
      (``PeerWakes.closed_swept``); one whose conversation the sweep could not
      read is told as well, with what it left unknown
      (``PeerWakes.closed_unknown``), and never as having left nothing.

    - **A session that stops is told on every live link it is on**
      (``PeerWakes.stopped``, A1 of
      planning/2026-11-29-a-session-never-fails-silently.md): a root's
      ``AgentFinished`` that ends a run that could be woken records the stop,
      with its state and error, for the lead at each link's other end, and
      wakes that lead once, uncounted, if it is running
      (``WakeReason.PEER_STOPPED``); one that is down is woken at its next
      ``SessionSettled``. A lead that settles while a link's other member is
      not in this window at all -- pptmstr restarted, and it was not resumed
      -- is told that too, once. Its next ``read_peer_messages``, on any
      channel, lets it go, as for a close. The stopped session's own settle
      lets its stop go: it is running again. Kept in the link's told log, and
      a restart hands it back (``ChannelsRestored.stopped``).
      A stop a lead was already told of is not dropped silently when its
      session settles again, or its failed run takes up work again with no
      settle (a root's ``StateChanged``, ``ApprovalRequested`` or
      ``ApprovalResolved`` that takes it off FAILED): it moves to
      ``Snapshot.again``, and the lead's
      next ``read_peer_messages`` tells it the peer is running again. That
      orders no wake and is not logged: a lead that believes its peer stopped
      is at worst one read behind, and never woken for good news. A running
      lead woken for the stop and not yet read is told so too when the
      failed run goes on, and the stream's end re-asserting that failure
      wakes it no second time (``_stopped``).

    - **What became of each wake is kept** (``Snapshot.wakes_spent``, A5):
      the shell's ``PeerWakeSent`` records it handed to its session or
      dropped, with the shell's reason and what it was for, its mail, a stop
      or a check-in; the push's fate marks it dropped when its session did
      not take it (``PeerWakeSent.undelivered``); and its lead's read of the
      link, or the push taken, records when its mail was handed over. Kept
      for a closed link as for a live one. ``read_links`` and
      ``read_pending`` say it; nothing here reads it.

    - **A pause's check-in is told once** (``_check_in_due``): to its owner's
      lead by a wake of its own, or to the operator as a ``CheckInDue`` row.
      A check-in a member lead set or renewed counts toward the chain, and in
      backoff goes to the operator instead, so a lead renewing with near
      check-ins cannot keep a link awake; one the operator set does not
      count and wakes its owner in backoff too. Neither resets it.

    A wake is only ever ordered here for a session with a message on the link
    that is not quiet and that the link would hand over now, a decision on
    it still owed, or, at its settle, a question on it owed an answer. Quiet
    mail rides the next push or read, and wakes nobody.
    """
    wakes = {
        lid: kept
        for lid, held in world.peer_wakes.items()
        if (kept := _still_owed(world, lid, held)) is not None
    }
    # Each ask is a session, its link, and whether it names the questions the
    # lead owes an answer to (``PeerWakes.owing``).
    asked: list[tuple[str, Channel, bool]] = []
    woken: list[Effect] = []
    again = list(world.again)
    spent_by = dict(world.wakes_spent)
    match intent:
        case PeerSent():
            filed = world.concerns.get(intent.concern_id)
            if (
                intent.concern_id not in before.concerns
                and filed is not None
                and not filed.quiet
                and filed.link is not None
                and filed.link in world.channels
            ):
                asked.append((filed.recipient[0], world.channels[filed.link], False))
                # A hop when sent from a turn the link's own push opened.
                hopped = wakes.get(filed.link, PeerWakes())
                hop = filed.sender[0] in hopped.woke
                if hopped.chain or hop:
                    wakes[filed.link] = dataclasses.replace(
                        hopped, chain=hopped.chain + 1 if hop else 0
                    )
        case DecisionRaised():
            raised = world.decisions.get(intent.decision.id)
            if intent.decision.id not in before.decisions and raised is not None:
                asked.extend((sid, link, False) for sid, link in _to_tell(world, wakes, (raised,)))
        case PeerInboxRead():
            if intent.node_id[1] is None:
                reader = intent.node_id[0]
                # Any read tells the lead every closed link it was still to
                # be told of (``effects.PeerInboxDelivered.closed``).
                for lid in world.closed_untold_to(reader):
                    # This read is the one the close's wake asked for.
                    last = spent_by.get((lid, reader))
                    if last is not None and last.read_at is None:
                        spent_by[(lid, reader)] = dataclasses.replace(last, read_at=now)
                # And every stop of a peer it was still to be told of
                # (``effects.PeerInboxDelivered.stopped``), and that every peer
                # it was told stopped and that settled since is running again
                # (``Snapshot.again``).
                again = _told(world, wakes, again, reader)
                for link in _read_covers(world, reader, intent.channel):
                    last = spent_by.get((link.id, reader))
                    if last is not None and last.read_at is None:
                        spent_by[(link.id, reader)] = dataclasses.replace(last, read_at=now)
                    # A read of the link's mail is not a read of the decisions
                    # raised on it: a wake still owed for one stays as it is,
                    # though no longer for the questions the read listed again.
                    if link.id not in wakes:
                        continue
                    if wakes[link.id].untold_to(reader):
                        wakes[link.id] = dataclasses.replace(
                            wakes[link.id], owing=wakes[link.id].owing - {reader}
                        )
                    else:
                        wakes[link.id] = wakes[link.id].without(reader)
        case PeerWakeSent():
            key = (intent.link_id, intent.session_id)
            last = spent_by.get(key)
            sent_on = world.channels.get(intent.link_id)
            mail = WakeReason.PEER_MESSAGE in intent.reasons
            if intent.undelivered:
                # The push's fate: its session did not take it. Only the record
                # it names is marked; the shell sends this only for the push
                # its record is about (``app._read_wake_outcomes``).
                if last is not None and last.dropped is None:
                    spent_by[key] = dataclasses.replace(last, dropped=intent.dropped)
            elif sent_on is not None and sent_on.live:
                spent_by[key] = WakeSpent(now, intent.dropped, reasons=intent.reasons)
                spaced = wakes.get(intent.link_id, PeerWakes())
                if mail and intent.dropped is None and intent.session_id in spaced.pending:
                    # Handed to the pool: the link's spacing starts, and the
                    # session stays pending until the push's fate.
                    wakes[intent.link_id] = dataclasses.replace(
                        spaced, next_wake_at=now + wake_spacing(spaced.chain)
                    )
            # A close's wake (a link not live) marks nothing of
            # ``closed_untold``: only the lead's read or a push taken lets it
            # go. A wake for a stop or a check-in is not the one held pending
            # here, and its own mark keeps it to one.
            if (
                sent_on is not None
                and sent_on.live
                and mail
                and (intent.undelivered or intent.dropped)
            ):
                if intent.link_id in wakes:
                    spent = wakes[intent.link_id]
                    wakes[intent.link_id] = dataclasses.replace(
                        spent,
                        pending=spent.pending - {intent.session_id},
                        owing=spent.owing - {intent.session_id},
                    )
                if intent.undelivered:
                    asked.append((intent.session_id, sent_on, False))
        case PeerMailHanded():
            reader = intent.session_id
            for push in intent.carried:
                handed_on = world.channels.get(push.link_id)
                if handed_on is None:
                    continue
                again = _told(world, wakes, again, reader, push)
                handed = wakes.get(handed_on.id, PeerWakes())
                handed = dataclasses.replace(
                    handed,
                    untold=tuple(
                        (sid, did)
                        for sid, did in handed.untold
                        if sid != reader or did not in push.decisions
                    ),
                )
                if push.woke:
                    handed = dataclasses.replace(
                        handed,
                        pending=handed.pending - {reader},
                        owing=handed.owing - {reader},
                        woke=handed.woke | {reader},
                    )
                    first = spent_by.get((handed_on.id, reader))
                    if first is not None and first.read_at is None:
                        spent_by[(handed_on.id, reader)] = dataclasses.replace(first, read_at=now)
                    if handed_on.live:
                        asked.append((reader, handed_on, False))
                wakes[handed_on.id] = handed
        case SessionSettled():
            # A resume lets go of what the session was pending on and wakes the
            # lead. The decisions still open on its links are named to it again:
            # nothing records what an earlier run was told or read. So are the
            # questions it was handed and owes an answer to, once: any reply it
            # sent in an earlier run is in the link mail handed to the store
            # ahead of this (``app._launch``).
            for link in world.channels_of(intent.session_id):
                if link.id in wakes:
                    wakes[link.id] = wakes[link.id].without(intent.session_id)
                owes = bool(world.owed_answers(intent.session_id, link))
                asked.append((intent.session_id, link, owes))
            _to_tell(
                world,
                wakes,
                tuple(d for d in world.decisions.values() if d.is_open),
                only=intent.session_id,
            )
            woken.extend(_unheard(world, wakes, intent.session_id))
            # And every answer, dismissal and command end its own session was
            # handed while down and has not read, its workers' included.
            woken.extend(_own_ended(world, intent.session_id))
            # Running again, so no stop of this session is owed to anyone, and
            # a stop of the other member it is to be told of is woken for.
            woken.extend(_settled_stops(world, wakes, again, intent.session_id, now))
            # A lead down when a link of its was closed with mail on it is told
            # now, once per link, uncounted.
            if _wakeable(world, intent.session_id):
                woken.extend(
                    SessionWoken(
                        session_id=intent.session_id,
                        reason=WakeReason.PEER_MESSAGE,
                        subject_id=lid,
                    )
                    for lid in world.closed_untold_to(intent.session_id)
                    if lid in wakes
                )
        case AgentFinished():
            woken.extend(_stopped(before, world, wakes, again, intent, now))
        case StateChanged() | ApprovalRequested() | ApprovalResolved():
            # A root that failed and took up work again in the same run, with
            # no settle: what its leads were told of its stop is no longer true.
            # A status update moves a FAILED root, and so does a call parked or
            # resolved on it (the store's arms hold only a final state), with
            # no status update first if the CLI starts a turn itself and its
            # hook lands before its message. Two lookups, and on only a
            # not-wakeable root becoming wakeable, since these are frequent.
            sid = intent.node_id[0]
            if intent.node_id[1] is None and not before.wakeable(sid) and world.wakeable(sid):
                for link in world.channels_of(sid):
                    _ran_again(world, wakes, again, link, sid, now, bounced=True)
            # Its turn is over, whether it now waits for input or supervises
            # workers: what it sends next is no reply from a push's turn.
            if (
                isinstance(intent, StateChanged)
                and intent.node_id[1] is None
                and intent.state in (AgentState.AWAITING_INPUT, AgentState.SUPERVISING)
            ):
                for lid, woken_on in wakes.items():
                    if sid in woken_on.woke:
                        wakes[lid] = dataclasses.replace(woken_on, woke=woken_on.woke - {sid})
        case ChannelClosed():
            shut = world.channels.get(intent.channel_id)
            was = before.channels.get(intent.channel_id)
            if (
                shut is not None
                and not shut.live
                and was is not None
                and was.live
                and any(world.left_on(shut.id, m) is not None for m in shut.members)
            ):
                wakes[shut.id] = dataclasses.replace(
                    wakes.get(shut.id, PeerWakes()), closed_untold=frozenset(shut.members)
                )
                woken.extend(
                    SessionWoken(session_id=m, reason=WakeReason.PEER_MESSAGE, subject_id=shut.id)
                    for m in sorted(shut.members)
                    if _wakeable(world, m)
                )
        case ChannelsRestored():
            # Who a closed link's told log says is still to be told, and how the
            # link closed, carried across a restart: its settle then wakes it,
            # and its read lets it go, as for a close in this run. A link this
            # run already set it for keeps what this run set.
            for cid, members in intent.untold:
                shut = world.channels.get(cid)
                if shut is None or shut.live or not members & shut.members:
                    continue
                if wakes.get(cid, PeerWakes()).closed_untold:
                    continue
                wakes[cid] = dataclasses.replace(
                    wakes.get(cid, PeerWakes()),
                    closed_untold=members & shut.members,
                    closed_swept=cid in intent.untold_swept,
                    closed_unknown=cid in intent.untold_unknown,
                )
            # A stop the told log says is still to be told, carried across a
            # restart, for a live link whose stopped member it names. A stop
            # this run recorded for that session is its own.
            for cid, carried in intent.stopped:
                on = world.channels.get(cid)
                if on is None or not on.live or carried.session_id not in on.members:
                    continue
                owed = wakes.get(cid, PeerWakes())
                if any(s.session_id == carried.session_id for s in owed.stopped):
                    continue
                to_tell = carried.untold & (on.members - {carried.session_id})
                if to_tell:
                    wakes[cid] = dataclasses.replace(
                        owed, stopped=(*owed.stopped, dataclasses.replace(carried, untold=to_tell))
                    )
            # A check-in the told log says was told, carried across a restart
            # while its pause is the one in force, so the shell's word that it
            # passed tells nobody again; told to the operator, its row is back.
            # A mark this run set is its own.
            for cid, set_at, check_in, to_operator in intent.checked_in:
                pause = world.pause_on(cid)
                if pause is None or (pause.set_at, pause.check_in) != (set_at, check_in):
                    continue
                if wakes.get(cid, PeerWakes()).check_in is not None:
                    continue
                wakes[cid] = dataclasses.replace(
                    wakes.get(cid, PeerWakes()),
                    check_in=CheckInTold(pause, now, to_operator=to_operator),
                )
        case LinkSwept():
            # A link a relink's sweep closed with mail on it, held here first
            # by this step, is told as a close in this run is: who its told log
            # names, each woken now if running and at its settle if not, until
            # its read lets it go. The sweep judged what was left from the
            # link's own log, so the store's mail is not asked again.
            shut = world.channels.get(intent.channel.id)
            members = frozenset() if shut is None else intent.untold & shut.members
            if (
                shut is not None
                and not shut.live
                and shut.id not in before.channels
                and members
                and not wakes.get(shut.id, PeerWakes()).closed_untold
            ):
                wakes[shut.id] = dataclasses.replace(
                    wakes.get(shut.id, PeerWakes()),
                    closed_untold=members,
                    closed_swept=True,
                    closed_unknown=intent.unknown,
                )
                woken.extend(
                    SessionWoken(session_id=m, reason=WakeReason.PEER_MESSAGE, subject_id=shut.id)
                    for m in sorted(members)
                    if _wakeable(world, m)
                )
        case DecisionWakeSent():
            _heard(world, wakes, intent.session_id, intent.decisions)
        case BoardRestored():
            restored = frozenset(world.decisions) - frozenset(before.decisions)
            for link in world.channels_of(intent.session_id):
                for peer in sorted(link.members - {intent.session_id}):
                    # Never owing: a board log holds no link mail
                    # (``store.restore`` passes over a concern on a channel), and
                    # a team concern carries no ``re``, so a restore adds no
                    # question and answers none. The link's mail, and with it
                    # what a lead owes, reaches the store at a launch
                    # (``app.LinkMail``).
                    asked.append((peer, link, False))
                    woken.extend(_unheard(world, wakes, peer, among=restored))
            _to_tell(
                world,
                wakes,
                tuple(
                    d
                    for did, d in world.decisions.items()
                    if did not in before.decisions and d.is_open
                ),
            )
        case LinkCheckInDue():
            woken.extend(_check_in_due(world, wakes, intent, now))
        case LinkWaitDue():
            woken.extend(_wait_due(world, wakes, intent, now))
        case _:
            pass
    for lid in _moved(before, intent, world, wakes):
        # The operator is looking at this link: its chain starts again, and a
        # push it spaces goes at the shell's next frame.
        wakes[lid] = dataclasses.replace(wakes[lid], chain=0, next_wake_at=None)
    for session_id, link, owes in asked:
        owed = wakes.get(link.id, PeerWakes())
        if (
            session_id in owed.pending
            or not _wakeable(world, session_id)
            or (
                all(c.quiet for c in world.peer_unread(session_id, link))
                and not owed.untold_to(session_id)
                and not owes
            )
        ):
            continue
        wakes[link.id] = dataclasses.replace(
            owed,
            pending=owed.pending | {session_id},
            owing=owed.owing | {session_id} if owes else owed.owing,
        )
        woken.append(
            SessionWoken(session_id=session_id, reason=WakeReason.PEER_MESSAGE, subject_id=link.id)
        )
    kept_wakes = {lid: w for lid, w in wakes.items() if w != PeerWakes()}
    # What is done on a link the store no longer holds live is not said of it.
    kept_again = tuple(
        (lid, stop) for lid, stop in again if (on := world.channels.get(lid)) and on.live
    )
    # What became of a wake is kept for a closed link too: ``read_links`` lists
    # one, and its close orders a wake of its own.
    kept_spent = {key: w for key, w in spent_by.items() if key[0] in world.channels}
    if (
        kept_wakes == dict(world.peer_wakes)
        and kept_again == world.again
        and kept_spent == dict(world.wakes_spent)
    ):
        return world, tuple(woken)
    return (
        dataclasses.replace(
            world,
            peer_wakes=MappingProxyType(kept_wakes),
            again=kept_again,
            wakes_spent=MappingProxyType(kept_spent),
        ),
        tuple(woken),
    )


def _to_tell(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    decisions: Iterable[Decision],
    only: str | None = None,
) -> list[tuple[str, Channel]]:
    """
    Put each of ``decisions`` raised on a link in ``wakes`` as owed to every
    member's lead across the link that reads it and can be woken
    (``PeerWakes.untold``), or to ``only``'s alone, and return each session and
    link a wake is now owed on. A decision already owed is not owed twice.
    """
    owing: list[tuple[str, Channel]] = []
    for decision in sorted(decisions, key=lambda d: (d.raised_at, d.id)):
        link = None if decision.link is None else world.channels.get(decision.link)
        if link is None or not link.live:
            continue
        for member in sorted(link.members - {decision.session_id}):
            if only is not None and member != only:
                continue
            if not world.channel_decision_readable(decision, member):
                continue
            if not _wakeable(world, member):
                continue
            owed = wakes.get(link.id, PeerWakes())
            if (member, decision.id) in owed.untold:
                continue
            wakes[link.id] = dataclasses.replace(owed, untold=(*owed.untold, (member, decision.id)))
            owing.append((member, link))
    return owing


def _stopped(
    before: Snapshot,
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    again: list[tuple[ChannelId, PeerStop]],
    intent: AgentFinished,
    now: float,
) -> list[SessionWoken]:
    """
    Record a root's stop on every live link its session is on, for the lead at
    each link's other end, and wake each of those that is running, once per
    link, uncounted. Only a run that could be woken and no longer can has
    stopped: a second ``AgentFinished`` for a run already ended, or one for a
    recalled card the store drops, records nothing. A sub-agent's ends nothing
    a peer can see.

    It replaces any earlier stop of the session on the link, so what is told
    is the latest, and any word still to be told that it was running again
    (``Snapshot.again``), which is no longer true.

    **A stop is its end's own outcome** -- state, error and ``ended_at``
    (``PeerStop.ended_at``) -- so the stream's end re-asserting a failure
    (``AgentSession.run`` re-emits the same intent) is not a new stop, and a
    second failure of the same run with the same error text is. A lead whose
    last word of the session is that same stop -- it is still on the link, or
    the lead has not yet read that the session ran again since -- is not told
    it again; one that read the session was running again is.

    A lead that had been woken for the stop and not read it when its run
    left FAILED (``PeerStop.unread``) and has read nothing since gets the
    same stop back to read, not a new one. It is woken again unless the
    shell has said it handed over a wake for a stop since
    (``_stop_wake_handed``): a first wake the shell dropped while the stop
    was gone needs this one, and one it still holds is sent as one line with
    it (``waketext.wake_lines``). A wake handed over in the frame before,
    whose word (``PeerWakeSent``) reaches the store after this end, is not
    seen here, and that lead is woken twice.

    **A run handed over to a successor under its id is not a stop**
    (``AgentFinished.handed_over``: a mode-change restart, a relaunch, a
    resume over a running session). Nothing is recorded or told: the root's
    record says it (``Snapshot.restarting``), on every link. If no successor
    starts, the pool says what did happen -- the operator's close of the held
    successor, or its failure to start -- and that end is told, although the
    root it ends has already ended.
    """
    session_id = intent.node_id[0]
    if intent.node_id[1] is not None or intent.handed_over:
        return []
    ended = before.wakeable(session_id) and not world.wakeable(session_id)
    if not ended and not before.restarting(session_id):
        return []
    outcome = (intent.state, intent.error, intent.ended_at)
    still_believed = {
        lid: s
        for lid, s in again
        if s.session_id == session_id and (s.state, s.error, s.ended_at) == outcome
    }
    again[:] = [(lid, s) for lid, s in again if s.session_id != session_id]
    woken: list[SessionWoken] = []
    for link in world.channels_of(session_id):
        others = link.members - {session_id}
        if not others:
            continue
        owed = wakes.get(link.id, PeerWakes())
        if any(
            s.session_id == session_id and (s.state, s.error, s.ended_at) == outcome
            for s in owed.stopped
        ):
            continue
        # Told of this stop and not yet of the run after it: told already. Woken
        # for it and not yet read when the run went on: still to read it.
        believed = still_believed.get(link.id)
        to_tell = others - (frozenset() if believed is None else believed.untold)
        to_read = frozenset() if believed is None else believed.unread & others
        stop = PeerStop(
            session_id,
            intent.state,
            intent.error,
            now if believed is None else believed.at,
            frozenset(to_tell | to_read),
            ended_at=intent.ended_at,
        )
        wakes[link.id] = dataclasses.replace(
            owed,
            stopped=(*(s for s in owed.stopped if s.session_id != session_id), stop),
        )
        woken.extend(
            SessionWoken(session_id=m, reason=WakeReason.PEER_STOPPED, subject_id=link.id)
            for m in sorted(to_tell | to_read)
            if _wakeable(world, m)
            and (m in to_tell or not _stop_wake_handed(world, link.id, m, stop.at))
        )
    return woken


def _stop_wake_handed(world: Snapshot, link_id: ChannelId, session_id: str, since: float) -> bool:
    """
    Whether the last wake the shell let go of for ``session_id`` on
    ``link_id`` was for a stop, at ``since`` or later, and handed to its
    session (``Snapshot.wakes_spent``): one the shell or the pool said
    dropped does not count.
    """
    last = world.wakes_spent.get((link_id, session_id))
    return (
        last is not None
        and WakeReason.PEER_STOPPED in last.reasons
        and last.dropped is None
        and last.at >= since
    )


def _ran_again(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    again: list[tuple[ChannelId, PeerStop]],
    link: Channel,
    session_id: str,
    now: float,
    *,
    bounced: bool = False,
) -> None:
    """
    ``session_id`` runs again: let go of its stop on ``link``, and put it in
    ``again`` for each lead already told of it, who is to be told it runs
    again.

    At a settle, a lead not yet told of the stop is told nothing. When the
    failed run itself went on (``bounced``), a running lead not yet told of
    it has been woken for it, so it is told the run went on too, and kept as
    not having read the stop (``PeerStop.unread``): the stream's end
    re-asserting that same failure hands the stop back to it to read, with
    no second wake (``_stopped``). A lead that is down was woken for
    nothing, is told nothing, and is told that end as a new stop.
    """
    owed = wakes.get(link.id, PeerWakes())
    own = next((s for s in owed.stopped if s.session_id == session_id), None)
    if own is None:
        return
    wakes[link.id] = dataclasses.replace(
        owed, stopped=tuple(s for s in owed.stopped if s.session_id != session_id)
    )
    again[:] = [(lid, s) for lid, s in again if (lid, s.session_id) != (link.id, session_id)]
    others = link.members - {session_id}
    # Told already: everyone it was for but who is still to be told.
    told = others - own.untold
    unread = (
        frozenset(m for m in own.untold & others if _wakeable(world, m)) if bounced else frozenset()
    )
    if told | unread:
        again.append(
            (
                link.id,
                dataclasses.replace(own, untold=told | unread, unread=unread, running_since=now),
            )
        )


def _settled_stops(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    again: list[tuple[ChannelId, PeerStop]],
    session_id: str,
    now: float,
) -> list[SessionWoken]:
    """
    At ``session_id``'s ``SessionSettled``, on each live link it is on: let go
    of its own stop, since it is running again (``_ran_again``); record the
    other member as not running when it cannot be woken, is not restarting
    (``Snapshot.restarting``) and has no stop recorded -- pptmstr restarted
    and it was not resumed, or it ended before this run's record of it -- for
    ``session_id`` alone to be told; and wake ``session_id`` once per link
    with a stop it is still to be told of.
    """
    woken: list[SessionWoken] = []
    for link in world.channels_of(session_id):
        _ran_again(world, wakes, again, link, session_id, now)
        owed = wakes.get(link.id, PeerWakes())
        stops = list(owed.stopped)
        for other in sorted(link.members - {session_id}):
            if (
                _wakeable(world, other)
                or world.restarting(other)
                or any(s.session_id == other for s in stops)
            ):
                continue
            record = world.get((other, None))
            shown = record is not None and record.recalled is None
            stops.append(
                PeerStop(
                    other,
                    record.state if shown and record is not None else None,
                    record.error if shown and record is not None else None,
                    now,
                    frozenset({session_id}),
                )
            )
        if tuple(stops) != owed.stopped:
            wakes[link.id] = dataclasses.replace(owed, stopped=tuple(stops))
        if any(session_id in s.untold for s in stops) and _wakeable(world, session_id):
            woken.append(
                SessionWoken(
                    session_id=session_id, reason=WakeReason.PEER_STOPPED, subject_id=link.id
                )
            )
    return woken


def _told(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    again: list[tuple[ChannelId, PeerStop]],
    reader: str,
    carried: MailCarried | None = None,
) -> list[tuple[ChannelId, PeerStop]]:
    """
    Mark ``reader`` told of what is told once -- a close with mail left on
    it, a peer's stop, and a peer running again -- in ``wakes``, and answer
    ``again`` so marked. A read tells every one (``carried`` None); a push
    the session took tells what it carried on its link, as written at its
    hand-over, so what came after is still told (``intents.MailCarried``),
    and never a close: a closed link's push hands nothing over.
    """

    def names(lid: ChannelId) -> bool:
        return carried is None or carried.link_id == lid

    for lid in world.closed_untold_to(reader) if carried is None else ():
        if lid in wakes:
            wakes[lid] = dataclasses.replace(
                wakes[lid], closed_untold=wakes[lid].closed_untold - {reader}
            )
    for lid, owed in list(wakes.items()):
        if not names(lid):
            continue
        stopped = tuple(
            (
                dataclasses.replace(s, untold=s.untold - {reader})
                if carried is None or (s.session_id, s.at) in carried.stops
                else s
            )
            for s in owed.stopped
        )
        if stopped != owed.stopped:
            wakes[lid] = dataclasses.replace(owed, stopped=stopped)
    marked: list[tuple[ChannelId, PeerStop]] = []
    for lid, stop in again:
        if names(lid) and (carried is None or stop.session_id in carried.again):
            stop = dataclasses.replace(
                stop, untold=stop.untold - {reader}, unread=stop.unread - {reader}
            )
        if stop.untold:
            marked.append((lid, stop))
    return marked


def _check_in_due(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    intent: LinkCheckInDue,
    now: float,
) -> list[SessionWoken]:
    """
    Tell the check-in ``intent`` names once (R10 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md), and mark it told
    (``PeerWakes.check_in``). Nothing, for a pause no longer in force with
    that ``set_at`` and check-in, or one already told.

    - **Its owner's lead, by a wake** (``WakeReason.CHECK_IN``), when the
      owner is a member whose session can be woken. Not coalesced with the
      link's mail wake (``PeerWakes.pending``): it says something else, and
      the mark is what keeps it to one.
    - **The operator, as a ``CheckInDue`` row** (``_owing_check_ins``), when
      the operator owns it, the owner's session cannot be woken, or a member
      lead set it and the link is in backoff (``PeerWakes.in_backoff``). Fixed
      here: an owner resumed later has the row and not a wake.
    - **The backoff.** A check-in a member lead set or renewed
      (``Pause.set_by``) counts toward the link's chain, so a lead renewing
      with near check-ins cannot keep waking itself or its peer: in backoff
      the check-in goes to the operator. One the operator set does not count,
      and wakes its owner in backoff too. No check-in wake resets the chain.
    """
    lid = intent.channel_id
    pause = world.pause_on(lid)
    if pause is None or (pause.set_at, pause.check_in) != (intent.set_at, intent.check_in):
        return []
    owed = wakes.get(lid, PeerWakes())
    if owed.check_in is not None and owed.check_in.pause == pause:
        return []
    owner = pause.owner
    counted = pause.set_by is not THE_OPERATOR
    if not isinstance(owner, str) or not _wakeable(world, owner) or (counted and owed.in_backoff):
        wakes[lid] = dataclasses.replace(owed, check_in=CheckInTold(pause, now, to_operator=True))
        return []
    wakes[lid] = dataclasses.replace(
        owed,
        chain=owed.chain + counted,
        check_in=CheckInTold(pause, now, to_operator=False),
    )
    return [SessionWoken(session_id=owner, reason=WakeReason.CHECK_IN, subject_id=lid)]


def _wait_due(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    intent: LinkWaitDue,
    now: float,
) -> list[SessionWoken]:
    """
    Wake the other lead once for the wait ``intent`` names and mark it
    (``PeerWakes.waited``). Nothing for one marked or no longer in
    ``Snapshot.lead_waits``. Not coalesced with mail, nor counted in the chain,
    and not put off by backoff: the shell says a wait when the link's spacing
    allows it (``app._check_for_waiting_leads``), and one dropped here is not
    said again.
    """
    key = (intent.link_id, intent.message_id)
    wait = next((w for w in world.lead_waits() if (w.link, w.message) == key), None)
    owed = wakes.get(intent.link_id, PeerWakes())
    if wait is None or wait.lead != intent.lead or owed.waited == wait.message:
        return []
    wakes[wait.link] = dataclasses.replace(owed, waited=wait.message)
    return [SessionWoken(wait.other, WakeReason.PEER_WAITING, wait.link, waited_s=now - wait.since)]


def _heard(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    session_id: str,
    named: AbstractSet[DecisionId],
) -> None:
    """
    Mark each of ``named`` that is a channel decision the lead across a live
    link raised, and that has ended, as told to ``session_id``'s lead
    (``PeerWakes.heard``): the shell sent it a wake naming them
    (``intents.DecisionWakeSent``).

    Marked once a session took the wake, and not at the order: the shell
    holds a wake for its window, and longer for a session still starting,
    and drops it if the session fails or is closed meanwhile, and the pool
    may then find no client to hand it to (``app._read_wake_outcomes``). A
    decision whose wake was dropped either way stays unmarked, and
    ``_unheard`` names it at the session's next ``SessionSettled``.
    """
    for did in sorted(named):
        decision = world.decisions.get(did)
        if decision is None or decision.is_open or decision.session_id == session_id:
            continue
        link = None if decision.link is None else world.channels.get(decision.link)
        if (
            link is None
            or not link.live
            or not world.channel_decision_readable(decision, session_id)
        ):
            continue
        owed = wakes.get(link.id, PeerWakes())
        wakes[link.id] = dataclasses.replace(owed, heard=owed.heard | {(session_id, did)})


def _unheard(
    world: Snapshot,
    wakes: dict[ChannelId, PeerWakes],
    session_id: str,
    among: AbstractSet[DecisionId] | None = None,
) -> list[SessionWoken]:
    """
    A wake for each channel decision on ``session_id``'s live links that the
    lead across the link raised and the operator answered or dismissed, and
    that ``session_id``'s lead has not been told of in this run, oldest
    ending first. Uncounted, like the open decisions a settle names: the
    operator's act, read at a resume or a restore. ``among`` limits it to
    those decisions: an asker's restore names only what it brought back.

    Naming one does not mark it told: the shell does, once it sends the wake
    (``intents.DecisionWakeSent``, ``_heard``). A second settle or restore
    before then names it again, and the shell sends a session's held wakes
    as one message that names each decision once (``waketext.wake_lines``).

    A withdrawn decision is not named: its asker took it back, and nothing
    was decided for the other lead to act on. How many one wake names is
    ``waketext.wake_lines``'s to bound.
    """
    if not _wakeable(world, session_id):
        return []
    ended: list[tuple[float, Decision]] = []
    for link in world.channels_of(session_id):
        owed = wakes.get(link.id, PeerWakes())
        for decision in world.decisions.values():
            match decision.outcome:
                case Answered(at=at) | Dismissed(at=at):
                    pass
                case _:
                    continue
            if (
                decision.link == link.id
                and (among is None or decision.id in among)
                and decision.session_id != session_id
                and (session_id, decision.id) not in owed.heard
                and world.channel_decision_readable(decision, session_id)
            ):
                ended.append((at, decision))
    named: list[SessionWoken] = []
    for _, decision in sorted(ended, key=lambda e: (e[0], e[1].id)):
        reason = (
            WakeReason.DECISION_ANSWERED
            if isinstance(decision.outcome, Answered)
            else WakeReason.DECISION_DISMISSED
        )
        named.append(SessionWoken(session_id=session_id, reason=reason, subject_id=decision.id))
    return named


def _own_ended(world: Snapshot, session_id: str) -> list[SessionWoken]:
    """
    A wake for each decision raised in ``session_id``'s session that the
    operator answered or dismissed and its asker has not read
    (``Decision.first_delivered_at``), by when it ended, then one for each
    command asked in it whose end its asker has not read (``Command.unread``),
    by when it was asked. The lead's and its sub-agents' alike, and a channel
    decision the lead raised itself among them: ``_unheard`` names only the
    other lead's.

    The answer's or the end's own wake (``store.decisions._decided``,
    ``store.owing._woken``) is dropped by the shell for a session that cannot
    be woken (``app._sendable``) and kept nowhere, so a lead down for it is
    told here, at its settle. Nothing is marked: the read receipt is already
    kept (``DecisionsRead``, ``CommandsRead``, both logged), so each is named
    again at every settle until it is read, and never after. A sub-agent's is
    marked read by its own read while it can still run, and by the lead's
    read by id once it cannot (``store._read_by_whom_it_reaches``): the wake
    line tells the lead whose it is and to pass it on (``waketext._relayed``),
    and a wake names a bounded number of them (``waketext.WAKE_OWN_NAMED``).

    A command whose end is not known (``EndUnknown``: pptmstr stopped while it
    ran) is named as well, and its line says the end is not known rather than
    that it ended (``waketext.wake_line``).

    A command with no record of whether its end was handed over
    (``Command.unread`` None: an older build's file) is not named, as
    ``read_pending`` lists it apart.
    """
    if not _wakeable(world, session_id):
        return []
    decided: list[tuple[float, Decision, WakeReason]] = []
    for decision in world.decisions.values():
        if decision.session_id != session_id or decision.first_delivered_at is not None:
            continue
        match decision.outcome:
            case Answered(at=at):
                decided.append((at, decision, WakeReason.DECISION_ANSWERED))
            case Dismissed(at=at):
                decided.append((at, decision, WakeReason.DECISION_DISMISSED))
            case _:
                pass
    named = [
        SessionWoken(session_id=session_id, reason=reason, subject_id=decision.id)
        for _, decision, reason in sorted(decided, key=lambda e: (e[0], e[1].id))
    ]
    named.extend(
        SessionWoken(session_id=session_id, reason=WakeReason.COMMAND_ENDED, subject_id=c.id)
        for c in sorted(world.commands.values(), key=lambda c: (c.asked_at, c.id))
        if c.session_id == session_id and c.unread is True
    )
    return named


def _still_owed(world: Snapshot, link_id: ChannelId, owed: PeerWakes) -> PeerWakes | None:
    """
    ``owed`` with every session that can no longer be woken let go of, and
    every pending session with nothing left on the link to wake it for no
    longer pending, or None when its link is gone. A closed link hands nothing
    over, so it has nothing to wake anybody for: all it keeps is
    ``closed_untold``, and None once that is empty.

    Nothing left to wake it for is a withdrawal of the last message that is
    not quiet, which is the last the wake was for: quiet mail still unread
    wakes nobody. The shell drops that wake unsent (``app._still_to_read``),
    and a session left pending for it would have every later message on the
    link coalesced into a wake nobody sends.

    The told check-in (``PeerWakes.check_in``) is kept only while its pause
    is the one in force on the link.

    A decision owed (``PeerWakes.untold``) that has ended -- answered,
    dismissed or withdrawn -- or that its lead can no longer read is owed no
    longer: an answer or a dismissal orders a wake of its own (``_decided``),
    and a withdrawn question is nothing to wake a lead for.

    A settle's wake for questions owed (``PeerWakes.owing``) is owed no longer
    once its lead owes none of them: a message from its session answers each.
    """
    link = world.channels.get(link_id)
    if link is None:
        return None
    if owed.check_in is not None and world.pause_on(link_id) != owed.check_in.pause:
        # Renewed, lifted or closed since it was told: a renewal is a new
        # pause, with its own check-in to tell.
        owed = dataclasses.replace(owed, check_in=None)
    if not link.live:
        # A closed link hands nothing over and wakes nobody for mail; all it
        # keeps is which of its leads are still to be told it closed, and how.
        if not owed.closed_untold:
            return None
        return PeerWakes(
            closed_untold=owed.closed_untold,
            closed_swept=owed.closed_swept,
            closed_unknown=owed.closed_unknown,
        )
    still = tuple(
        (sid, did)
        for sid, did in owed.untold
        if (decided := world.decisions.get(did)) is not None
        and decided.is_open
        and world.channel_decision_readable(decided, sid)
    )
    if still != owed.untold:
        owed = dataclasses.replace(owed, untold=still)
    owing = frozenset(sid for sid in owed.owing if world.owed_answers(sid, link))
    if owing != owed.owing:
        owed = dataclasses.replace(owed, owing=owing)
    woke = frozenset(sid for sid in owed.woke if _wakeable(world, sid))
    if woke != owed.woke:
        owed = dataclasses.replace(owed, woke=woke)
    for session_id in sorted(owed.pending | {sid for sid, _ in owed.untold}):
        if not _wakeable(world, session_id):
            owed = owed.without(session_id)
        elif (
            session_id in owed.pending
            and all(c.quiet for c in world.peer_unread(session_id, link))
            and not owed.untold_to(session_id)
            and session_id not in owed.owing
        ):
            owed = dataclasses.replace(owed, pending=owed.pending - {session_id})
    return owed


def _wakeable(world: Snapshot, session_id: str) -> bool:
    """
    Whether ``session_id`` has a run a wake can reach (``Snapshot.wakeable``).
    The same test the shell sends a wake under (``app._sendable``), asked here
    so that a wake the shell would drop is never left pending.
    """
    return world.wakeable(session_id)


def _moved(
    before: Snapshot, intent: Intent, world: Snapshot, wakes: Mapping[ChannelId, PeerWakes]
) -> tuple[ChannelId, ...]:
    """
    Every link among ``wakes`` that ``intent`` moved, which starts its chain
    again. **Only the operator acting on that link moves it**: an approval or
    a refusal of a parked call that reaches across it (``gate.tools.peer_channel``,
    or for a withdrawal, which names no channel, the withdrawn message's link
    as ``Snapshot.parked_link`` finds it), an answer or a dismissal of a decision raised
    on it, an edit or a withdrawal of a message sent over it that changed the
    message, a pause set, renewed or lifted on it from the link's menu
    (``LinkPaused``, ``LinkPauseLifted`` with no node), and its charter edited
    from the link's menu (``LinkCharterEdited``).

    - **Only the operator's.** A park the CLI aborted at its timeout, or one a
      teardown cancelled, settles with nobody having looked
      (``ApprovalResolved.from_operator``). An edit or a withdrawal counts
      only with no node on it, which is how the operator's is told from an
      agent's (as on ``TaskAmended``), and only when it changed the message's
      body or state: one of a message already handed over is not applied,
      and nobody saw anything new. A pause, a lift or a charter edit counts
      likewise only with no node, and only when the store applied it.
    - **Scoped to the link** and not to its members' sessions: the operator
      approving a builder's write in one of them has not seen what the two
      leads are saying to each other. What the operator types into a lead's
      session is not a fact of the store, and is not counted.

    Nothing an agent does moves it, because the backoff is there for two
    agents that keep each other busy, and anything they alone can produce
    they can produce every round. That includes a completed task naming the
    link in its provenance: a lead can declare, claim and complete one with no
    other agent and no operator involved. Nor do claims, declarations, or
    either team's other work, which would keep two leads talking past each
    other while their workers build from ever being surfaced. A refused call
    changes nothing, and is not progress either.
    """
    if not wakes:
        return ()
    match intent:
        case ApprovalResolved():
            if not intent.from_operator:
                return ()
            rec = before.nodes.get(intent.node_id)
            parked = rec.pending_by_id(intent.pending_id) if rec is not None else None
            if parked is None:
                return ()
            if parked.tool_name == WITHDRAW_PEER_TOOL:
                # It names no channel: its link is the withdrawn message's.
                on = before.parked_link(parked)
                return (on,) if on is not None and on in wakes else ()
            name = peer_channel(parked.tool_name, parked.raw_args)
            return tuple(
                lid for lid in wakes if name is not None and world.channels[lid].name == name
            )
        case DecisionAnswered() | DecisionDismissed():
            decided = world.decisions.get(intent.decision_id)
            on = None if decided is None else decided.link
            return (on,) if on is not None and on in wakes else ()
        case LinkPaused() | LinkPauseLifted():
            # The operator's, from the link's menu, and only when it was applied.
            if intent.node_id is not None or before.pauses.get(
                intent.channel_id
            ) == world.pauses.get(intent.channel_id):
                return ()
            return (intent.channel_id,) if intent.channel_id in wakes else ()
        case LinkCharterEdited():
            # The operator's alone, from the link's menu, and only when applied.
            had = before.channels.get(intent.channel_id)
            has = world.channels.get(intent.channel_id)
            if intent.node_id is not None or had is None or has is None:
                return ()
            if had.charter == has.charter:
                return ()
            return (intent.channel_id,) if intent.channel_id in wakes else ()
        case ConcernEdited() | ConcernWithdrawn():
            if intent.node_id is not None:
                return ()
            was, message = before.concerns.get(intent.concern_id), world.concerns.get(
                intent.concern_id
            )
            if message is None or was is None:
                return ()
            if (was.body, was.state) == (message.body, message.state):
                return ()
            over = message.link
            return (over,) if over is not None and over in wakes else ()
        case _:
            return ()


def _owing_check_ins(world: Snapshot) -> Snapshot:
    """
    ``world`` with a ``CheckInDue`` row in ``needs_you`` for every link whose
    told check-in went to the operator (``CheckInTold.to_operator``), at its
    place by age. Derived from ``peer_wakes`` on every step, so it leaves
    exactly when the mark does: at a renewal, a lift or
    the link's close (``_still_owed``). Nothing dismisses it.
    """
    owed: list[Obligation] = []
    for lid, wakes in world.peer_wakes.items():
        told = wakes.check_in
        link = world.channels.get(lid)
        if told is None or not told.to_operator or link is None:
            continue
        pause = told.pause
        owner = pause.owner
        if not isinstance(owner, str):
            node: NodeId = (pause.paused, None)
            why = "you own it"
        else:
            node = (owner, None)
            if wakes.in_backoff:
                why = f"its owner, the lead of {owner[:8]}, is on a link in backoff"
            elif not _wakeable(world, owner):
                why = f"its owner, the lead of {owner[:8]}, is not running"
            else:
                why = f"its owner, the lead of {owner[:8]}, could not be woken when it passed"
        owed.append(
            CheckInDue(
                node=node,
                since=told.at,
                summary=(
                    f"#{link.name}: the pause on {pause.paused[:8]} reached its check-in and "
                    f"{why} - renew or lift it from the link's menu"
                ),
                link=lid,
                channel=link.name,
            )
        )
    if not owed:
        return world
    return dataclasses.replace(
        world, needs_you=tuple(sorted((*world.needs_you, *owed), key=lambda o: o.since))
    )


def _owing_peer_mail(world: Snapshot) -> Snapshot:
    """
    ``world`` with a ``PeerQuestionUnanswered`` row for every question still
    owed an answer that the shell said is past its age or whose recipient's
    session is not running (``_wakeable``), and for every question not yet
    read whose recipient's session is not running (Decided 4: read or not,
    a lead that is not running cannot answer); and a ``PeerMailHeld`` row
    for every lead and link with held peer mail the operator has not
    dismissed, each at its place by age. Derived on every step, so a row
    leaves exactly when what raised it does.

    **The two kinds do not overlap.** A question row is for a question its
    own link hands over (``Snapshot.questions_unread``,
    ``Snapshot.awaiting_answer``), and a held-mail row for mail it does not
    (``Snapshot.peer_held``): an unread question on a link this run does not
    hold is counted in its held-mail row and raises no question row.

    **Mail on a link closed in its log raises no row.** A link in the store
    and not live has a close in its log, in this run or an earlier one:
    either the operator's (``ChannelClosed``) or the one the writer's sweep
    writes into every earlier log under a name when the operator links that
    name again (``channels.ChannelWriter._sweep``). The store cannot tell the
    two apart (``LinkClosed`` carries no provenance), so a swept link that was
    whole and live, one withheld at startup or another window's, goes silent
    too, though nobody closed it on purpose. Either way a closed link is never
    live again, so its mail can never be handed over and its row would return
    after every restart. The mail stays in the
    store and its link's log, and ``read_peer_messages`` still reports it
    held. Mail on a link this run does not hold (withheld, or not restored)
    or on a live link that does not hand it over still raises one.

    ``questions_aged`` and ``held_dismissed`` are cut here to what still
    stands: a question answered or whose link closed, and mail handed over or
    withdrawn, are let go of. So a question whose only answer is withdrawn
    later is owed again, and the shell measures its age afresh from delivery,
    which has passed: its row returns at once.

    ``questions_dismissed`` is cut to the rows that would still be raised for
    the reason they were dismissed for (``PeerQuestionUnanswered.running``). A
    row dismissed while its lead's session was down lets go at a resume, which
    ends that row, so the question raises a row again if its age then passes.
    """
    awaiting = {c.id: c for c in world.awaiting_answer()}
    aged = frozenset(cid for cid in world.questions_aged if cid in awaiting)
    held = world.peer_held()
    dismissed = frozenset(c.id for c in held if c.id in world.held_dismissed)
    asked: list[PeerQuestionUnanswered] = []
    for question in world.questions_unread():
        assert question.link is not None and question.channel is not None
        if _wakeable(world, question.recipient[0]):
            # A running lead is woken for it, and the age runs from its read.
            continue
        asked.append(
            PeerQuestionUnanswered(
                node=question.recipient,
                since=question.posted_at,
                summary=(
                    f"#{question.channel}: a question from the lead linked to "
                    f"{question.recipient[0][:8]} is unread and unanswered - its session "
                    "is not running"
                ),
                question=question.id,
                link=question.link,
                channel=question.channel,
                running=False,
                delivered=False,
            )
        )
    for cid, question in sorted(awaiting.items()):
        assert question.link is not None and question.channel is not None
        # A recipient whose session cannot be woken will not answer however long
        # the age is, so its question is shown at once (Decided 4). Asked of the
        # session state on every step, so a resume puts the question back under
        # the age, which the shell measures from delivery.
        running = _wakeable(world, question.recipient[0])
        if running and cid not in aged:
            continue
        # Not "unanswered" while the session is down: its lead read the
        # question, and an answer it sent in an earlier run reaches the store
        # only with the link mail handed over at a launch of one of the link's
        # members (``app.LinkMail``, ``Snapshot.awaiting_answer``).
        why = (
            "is unanswered past its age"
            if running
            else "has no answer in this run - its session is not running"
        )
        asked.append(
            PeerQuestionUnanswered(
                node=question.recipient,
                since=question.delivered_at or 0.0,
                summary=(
                    f"#{question.channel}: a question from the lead linked to "
                    f"{question.recipient[0][:8]} {why}"
                ),
                question=cid,
                link=question.link,
                channel=question.channel,
                running=running,
            )
        )
    raised = {(row.question, row.running) for row in asked}
    shut = frozenset(d for d in world.questions_dismissed if d in raised)
    owed: list[Obligation] = [row for row in asked if (row.question, row.running) not in shut]
    by_lead: dict[tuple[str, ChannelId], list[Concern]] = {}
    for message in held:
        if message.link is None or message.id in dismissed:
            continue
        over = world.channels.get(message.link)
        if over is None or over.live:
            by_lead.setdefault((message.recipient[0], message.link), []).append(message)
    for (session_id, lid), messages in sorted(by_lead.items()):
        # A link the store holds is named by its own name; only one it does
        # not hold is known by the name its messages give it.
        over = world.channels.get(lid)
        channel = over.name if over is not None else messages[0].channel or ""
        why = why_held(world, lid, messages)
        owed.append(
            PeerMailHeld(
                node=(session_id, None),
                since=messages[0].posted_at,
                summary=(
                    f"#{channel}: {len(messages)} message(s) for {session_id[:8]} held - "
                    f"the link {why}, so nothing hands them over"
                ),
                link=lid,
                channel=channel,
                messages=tuple(m.id for m in messages),
                why=why,
            )
        )
    if (
        aged == world.questions_aged
        and dismissed == world.held_dismissed
        and shut == world.questions_dismissed
        and not owed
    ):
        return world
    return dataclasses.replace(
        world,
        questions_aged=aged,
        held_dismissed=dismissed,
        questions_dismissed=shut,
        needs_you=tuple(sorted((*world.needs_you, *owed), key=lambda o: o.since)),
    )
