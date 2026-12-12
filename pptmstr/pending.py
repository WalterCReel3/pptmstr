"""
What waits on one lead, across its links, its commands and its decisions: the
projection ``read_pending`` reads (``planning/2026-11-20-a-lead-reads-what-is-pending.md``,
Part 1, R1-R5).

**A view, with nothing behind it but the snapshot.** ``pending`` is a pure
function of a snapshot, a session and an instant, as ``board.digest.digest`` and
``why_blocked`` are. Every reading here is one the snapshot already makes --
``owed_answers``, ``peer_unread``, ``withdrawn_untold``, ``questions_unread``,
``awaiting_answer``, ``peer_held``, ``whose_move``, ``Command.unread``,
``Decision.first_delivered_at`` -- filtered to the lead and its links, so it
cannot disagree with the reads it points at.

**It changes nothing, and that is the property it may not break.** Reading peer
mail is what hands it over, reading a command's end is what
``Command.first_delivered_at`` records and reading a decision by id is what its
``first_delivered_at`` records. A summary that set any of them would tell a lead it
read what it only counted. So there is no intent behind this: the projection
holds records and counts, and its text (``pendingtext``) lists unread mail, unread
command ends and unread answers by id and count, never by body.

**A lead's own session's, and only its (R4).** Links the session is a member of;
commands and decisions asked anywhere in the session, the lead's and its
sub-agents', each with its asker: the same records ``read_commands`` and
``read_decisions`` list for a lead (``Snapshot.commands_readable_by``,
``decisions_readable_by``), so the summary shows nothing those reads would not and
leaves out nothing they would. A command whose end nothing records the reading of
(``Command.unread`` None on an ended one: an older build's file) is listed as
such, neither unread nor left out.

**Contracts** (planning/2026-11-20-a-provider-publishes-its-contract.md, R8,
R10): the versions newer than the lead last read (``Snapshot.contract_standing``)
and the forwards it made that its source has passed
(``Snapshot.forwarded_behind``), both derived by the store. What is said of one
version beyond that -- its status, whether its bytes are an earlier version's,
where a forwarded one was first published -- is ``version_note``, which the wake
line, the card and the DETAIL thread read too, so no surface can tell a
version's story differently from another.

**The board is not here** beyond the count of team concerns waiting for the
lead: it is ``read_digest``'s and ``read_board``'s.

**Times.** ``now`` is on the store's clock, the one ``Concern.posted_at``,
``delivered_at``, ``Decision.raised_at`` and a link's ``next_wake_at`` are read from,
and every ``age`` here is ``now`` less one of them. ``Command.asked_at`` is a
wall-clock time, so a command carries no age.

Pure: no SDK, no UI, no clock, no IO, as ``pendingtext`` is.
"""

from __future__ import annotations

from dataclasses import dataclass

from .channels.records import EVERY_CHANNEL, Channel, ChannelId, WhoseMove
from .command import Command
from .model import (
    Answered,
    Concern,
    ContractFold,
    ContractHop,
    ContractStanding,
    Decision,
    Dismissed,
    ForwardedBehind,
    NodeId,
    Snapshot,
)


@dataclass(frozen=True, slots=True)
class VersionNote:
    """
    What every surface says of one version of a contract, read off the store's
    copy of its journal (``Snapshot.contracts``).

    ``changed_after_confirmation`` is the journal's own derivation
    (``ContractFold.changed_after_confirmation``) and is never overridden by
    anything else here: this version's set of (file name, SHA-256) differs from
    that of ``latest_confirmed``, the latest earlier confirmed version (None for
    none). It is false when the bytes equal that version's, and still true when
    they equal only a non-confirmed earlier version's. Files are keyed by name,
    so a rename with the same bytes is a change.

    ``same_bytes_as`` is the newest earlier version whose files have the same
    names and SHA-256s, None for none; ``confirms`` holds when this version is
    confirmed and that one was not. That is how a forwarded version is confirmed
    on a link it was forwarded to: at its origin, and then forwarded again, so
    the target's next version is the same bytes with the confirmed status.

    ``first`` is where a forwarded version's author published it
    (``ContractOrigin.first``), None for a version published on this link, and
    ``hops`` the links it came through to get here.
    """

    link: ChannelId
    name: str
    number: int
    confirmed: bool
    changed_after_confirmation: bool
    latest_confirmed: int | None
    same_bytes_as: int | None
    confirms: bool
    first: ContractHop | None
    hops: int


def version_note(link: ChannelId, contract: ContractFold, number: int) -> VersionNote | None:
    """``contract``'s version ``number`` on ``link`` as ``VersionNote`` says it; None for none."""
    earlier = [v for v in contract.versions if v.number < number]
    version = next((v for v in contract.versions if v.number == number), None)
    if version is None:
        return None
    ids = sorted((f.name, f.sha256) for f in version.files)
    same = next(
        (v for v in reversed(earlier) if sorted((f.name, f.sha256) for f in v.files) == ids),
        None,
    )
    confirmed = next((v for v in reversed(earlier) if v.confirmed), None)
    origin = version.origin
    return VersionNote(
        link=link,
        name=contract.name,
        number=number,
        confirmed=version.confirmed,
        changed_after_confirmation=contract.changed_after_confirmation(number),
        latest_confirmed=None if confirmed is None else confirmed.number,
        same_bytes_as=None if same is None else same.number,
        confirms=same is not None and version.confirmed and not same.confirmed,
        first=None if origin is None else origin.first,
        hops=0 if origin is None else len(origin.earlier) + 1,
    )


@dataclass(frozen=True, slots=True)
class Newer:
    """A contract version newer than the lead last read (``ContractStanding.newer``)."""

    standing: ContractStanding
    note: VersionNote


def contracts_newer(
    snap: Snapshot, session_id: str, link: ChannelId | None = None
) -> tuple[Newer, ...]:
    """
    Every contract on a live link ``session_id`` is on whose latest version it
    has not read, on ``link`` alone when one is given, by link name and then
    contract name. Pure.
    """
    found: list[Newer] = []
    for standing in snap.contract_standing(session_id):
        if not standing.newer or (link is not None and standing.link != link):
            continue
        contract = snap.contracts.get(standing.link, {}).get(standing.name)
        note = None if contract is None else version_note(standing.link, contract, standing.latest)
        if note is not None:
            found.append(Newer(standing, note))
    return tuple(found)


def forwards_behind(
    snap: Snapshot, session_id: str, link: ChannelId | None = None
) -> tuple[ForwardedBehind, ...]:
    """
    ``Snapshot.forwarded_behind`` for ``session_id``, only those whose source or
    target is ``link`` when one is given.
    """
    return tuple(
        f for f in snap.forwarded_behind(session_id) if link is None or link in (f.source, f.target)
    )


@dataclass(frozen=True, slots=True)
class Aged:
    """
    A peer message, and how long it has stood in the state that puts it here:
    since it was handed over for a question owed or withdrawn, since it was sent
    for one not handed over yet.
    """

    concern: Concern
    age: float


@dataclass(frozen=True, slots=True)
class Unread:
    """
    The peer mail a read by the lead would hand over on one live link now
    (``Snapshot.peer_unread``), counted the way the wake line counts it: how
    many in all, how many ask for an answer, how many were sent quiet. A
    message marked both is counted in both, as the wake line does.
    """

    link: Channel
    count: int
    asking: int
    quiet: int


@dataclass(frozen=True, slots=True)
class Asked:
    """
    A question the lead sent that is owed an answer: ``handed`` False while it
    waits for the peer's read, True once read and unanswered. ``peer_running``
    is whether the recipient's session has a run a wake can reach
    (``Snapshot.wakeable``), so "has not read it" and "cannot read it" are told
    apart.
    """

    concern: Concern
    handed: bool
    peer_running: bool
    age: float


@dataclass(frozen=True, slots=True)
class SpacedWake:
    """
    A member's wake on a link in backoff (``PeerWakes.in_backoff``) that waits
    out its spacing, and for how much longer: ``wait``, in seconds.
    """

    link: Channel
    session: str
    wait: float


@dataclass(frozen=True, slots=True)
class LinkLine:
    """
    One of the lead's links as the links section shows it: its peer, whose
    move it is (``Snapshot.whose_move``) and the mail held back each way
    (``Snapshot.peer_held``). Whether the peer's session runs is not kept
    here: the text says it once, with how it stopped, from the snapshot
    (``channels.text.liveness_said``).
    """

    link: Channel
    peer: str
    move: WhoseMove
    held_to_you: int
    held_from_you: int


@dataclass(frozen=True, slots=True)
class Pending:
    """
    Everything waiting on ``session_id``'s lead, in R2's order and each list
    oldest first.

    *Owed by you*: ``owed`` (questions handed over and unanswered),
    ``unread`` (mail waiting, one entry per live link with any),
    ``withdrawn`` (messages withdrawn after the lead read them, not yet told),
    ``contracts`` (versions newer than the lead last read) and ``forwarded``
    (forwards of the lead's whose source has a later version).

    *Owed to you*: ``asked``, the lead's questions not yet handed over, then
    those handed over and unanswered.

    *The operator's*, each the whole session's: ``commands_open`` (asked or
    running), ``commands_unread`` (ended, the end not handed over),
    ``commands_unknown`` (ended, and nothing records whether the end was handed
    over), ``decisions_open``, ``decisions_unread``
    (answered or dismissed, not read by id), ``decisions_across`` (open
    decisions the lead across one of the lead's links raised on it),
    ``decisions_across_ended`` (those the operator answered or dismissed and
    this lead has not been told of, ``_across_ended``) and ``wakes_spaced``
    (either member's, on the lead's links in backoff, which the operator's
    act on the link ends).

    *Your links*: ``links``, live ones and closed ones that still hold mail.

    *Your inbox*: ``inbox``, the count of team concerns waiting.
    """

    session_id: str
    owed: tuple[Aged, ...]
    unread: tuple[Unread, ...]
    withdrawn: tuple[Aged, ...]
    contracts: tuple[Newer, ...]
    forwarded: tuple[ForwardedBehind, ...]
    asked: tuple[Asked, ...]
    commands_open: tuple[Command, ...]
    commands_unread: tuple[Command, ...]
    commands_unknown: tuple[Command, ...]
    decisions_open: tuple[Decision, ...]
    decisions_unread: tuple[Decision, ...]
    decisions_across: tuple[Decision, ...]
    decisions_across_ended: tuple[Decision, ...]
    wakes_spaced: tuple[SpacedWake, ...]
    links: tuple[LinkLine, ...]
    inbox: int


def _own_links(snap: Snapshot, session_id: str) -> list[Channel]:
    """Every link the session is a member of, live first, then by name and age."""
    return sorted(
        (c for c in snap.channels.values() if session_id in c.members),
        key=lambda c: (not c.live, c.name, c.created_at, c.id),
    )


def _peer_of(link: Channel, session_id: str) -> str:
    others = sorted(link.members - {session_id})
    return others[0] if others else session_id


def _across_ended(snap: Snapshot, session_id: str) -> tuple[Decision, ...]:
    """
    Every decision the lead across one of ``session_id``'s live links raised on
    it, that the operator answered or dismissed, that ``session_id``'s lead may
    read, and that it has not been told of in this run (``PeerWakes.heard``),
    oldest ending first: what ``store.waking._unheard`` names at its settle.
    A decision has no read receipt for the lead across the link, so "not told"
    is the nearest truth. One whose wake the shell dropped unsent is still
    listed, as ``_unheard`` names it again; one handed to a session the pool
    then had no client for is taken as told (``app._say_decisions_named``).
    """
    ended: list[tuple[float, Decision]] = []
    for d in snap.decisions.values():
        match d.outcome:
            case Answered(at=at) | Dismissed(at=at):
                pass
            case _:
                continue
        link = None if d.link is None else snap.channels.get(d.link)
        if (
            link is None
            or not link.live
            or session_id not in link.members
            or d.session_id == session_id
            or not snap.channel_decision_readable(d, session_id)
        ):
            continue
        told = snap.peer_wakes.get(link.id)
        if told is not None and (session_id, d.id) in told.heard:
            continue
        ended.append((at, d))
    return tuple(d for _, d in sorted(ended, key=lambda e: (e[0], e[1].id)))


def pending(snap: Snapshot, session_id: str, now: float) -> Pending:
    """
    What waits on ``session_id``'s lead in ``snap`` at ``now`` (the store's
    clock). Pure: reads the snapshot and nothing else, and marks nothing.
    """
    lead: NodeId = (session_id, None)
    links = _own_links(snap, session_id)
    live = [c for c in links if c.live]
    mine = {c.id for c in links}

    owed = tuple(
        Aged(c, now - (c.delivered_at or now)) for c in snap.owed_answers(session_id, EVERY_CHANNEL)
    )
    unread: list[Unread] = []
    for link in live:
        waiting = snap.peer_unread(session_id, link)
        if waiting:
            unread.append(
                Unread(
                    link,
                    len(waiting),
                    sum(1 for c in waiting if c.needs_answer),
                    sum(1 for c in waiting if c.quiet),
                )
            )
    withdrawn = tuple(
        Aged(c, now - (c.delivered_at or now))
        for c in snap.withdrawn_untold(session_id, [c.id for c in live])
    )

    asked = tuple(
        Asked(c, False, snap.wakeable(c.recipient[0]), now - c.posted_at)
        for c in snap.questions_unread()
        if c.sender == lead
    ) + tuple(
        Asked(c, True, snap.wakeable(c.recipient[0]), now - (c.delivered_at or now))
        for c in snap.awaiting_answer()
        if c.sender == lead
    )

    commands = sorted(
        (c for c in snap.commands.values() if c.session_id == session_id),
        key=lambda c: (c.asked_at, c.id),
    )
    decisions = sorted(
        (d for d in snap.decisions.values() if d.session_id == session_id),
        key=lambda d: (d.raised_at, d.id),
    )
    across = sorted(
        (
            d
            for d in snap.decisions.values()
            if d.is_open and d.link in mine and d.session_id != session_id
        ),
        key=lambda d: (d.raised_at, d.id),
    )

    spaced_wakes = sorted(
        (
            SpacedWake(link, sid, wakes.next_wake_at - now)
            for link in links
            if (wakes := snap.peer_wakes.get(link.id)) is not None
            and wakes.in_backoff
            and wakes.next_wake_at is not None
            and wakes.next_wake_at > now
            for sid in sorted(wakes.pending)
        ),
        key=lambda h: (-h.wait, h.link.id, h.session),
    )

    held = snap.peer_held()
    index = snap.peer_index()
    lines: list[LinkLine] = []
    for link in links:
        on = [c for c in held if c.link == link.id]
        to_you = sum(1 for c in on if c.recipient[0] == session_id)
        from_you = sum(1 for c in on if c.sender[0] == session_id)
        if not link.live and not (to_you or from_you):
            continue
        peer = _peer_of(link, session_id)
        lines.append(LinkLine(link, peer, snap.whose_move(link, index), to_you, from_you))

    return Pending(
        session_id=session_id,
        owed=owed,
        unread=tuple(unread),
        withdrawn=withdrawn,
        contracts=contracts_newer(snap, session_id),
        forwarded=forwards_behind(snap, session_id),
        asked=asked,
        commands_open=tuple(c for c in commands if c.is_open),
        commands_unread=tuple(c for c in commands if c.unread is True),
        commands_unknown=tuple(c for c in commands if c.end is not None and c.unread is None),
        decisions_open=tuple(d for d in decisions if d.is_open),
        decisions_unread=tuple(
            d
            for d in decisions
            if isinstance(d.outcome, Answered | Dismissed) and d.first_delivered_at is None
        ),
        decisions_across=tuple(across),
        decisions_across_ended=_across_ended(snap, session_id),
        wakes_spaced=tuple(spaced_wakes),
        links=tuple(lines),
        inbox=len(snap.inbox_of(lead)),
    )
