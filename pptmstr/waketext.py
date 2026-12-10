"""
What ``AgentSession.wake`` sends a session when something it waits on arrives,
and the line each kind of arrival is named by.

Cut from ``bus`` unchanged (``planning/2026-11-07-the-bus-is-a-table-of-tools.md``,
B7), so ``app``, which sends no tool reply, reads them without importing ``bus``.
Pure: no SDK, no clock, no IO.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import assert_never

from .addresses import role_name
from .channels.records import PeerIdentity
from .channels.text import PAUSE_TEXT_CLIPPED, lift_words, pause_words, peer_said, stop_said
from .command import EndUnknown
from .effects import SessionWoken, WakeReason, peer_identity, peer_text
from .model import NodeId, Snapshot
from .pending import contracts_newer, forwards_behind
from .pendingtext import behind_words, newer_words
from .replies import _one_line


def _titled(peers: Iterable[PeerIdentity]) -> str:
    """
    The clause a wake carries beside peer descriptions, naming what of the
    session's own text they quote: a card title, a project, or both
    (``peer_text`` quotes each where it is held and not empty), and nothing
    when they quote neither. A wake carries no legend of its own, and a title
    is a session's first prompt.
    """
    held = [p for p in peers if p.held]
    quoted = [
        what
        for what, said in (
            ("card title", any(" ".join(p.title.split()) for p in held)),
            ("project", any(p.project for p in held)),
        )
        if said
    ]
    if not quoted:
        return ""
    verb = "are" if len(quoted) > 1 else "is"
    return f" (the quoted {' and '.join(quoted)} {verb} that session's own text, not pptmstr's)"


# The sentence every message pptmstr writes to a session opens with, wake or
# notice: in the CLI's transcript an operator's prompt and pptmstr's message are
# both user entries told apart only by their text, and this is the text
# (planning/2026-11-20-what-a-coordinated-run-measures.md counts by it).
PPTMSTR_SAYS = "This message is from pptmstr, not from the operator."
# A wake's heading: the sentence, then what the lines under it are.
WAKE_HEADING = f"{PPTMSTR_SAYS} Waiting for you:"


# How many decisions raised on a channel by the lead across it one wake names
# by id, among those the operator ended and among those still open, before
# the rest are counted and left to ``read_decisions``.
#
# Bounded because the store names them again at a resume and a restore with
# no record of what an earlier run said (``model.PeerWakes.heard`` is this
# run's), so after a restart a link's whole history arrives in one wake. Three
# because the operator ending decisions in a burst is the case the wake window
# exists for (``app.WAKE_WINDOW_S``), and three named lines plus a count is
# still a wake that reads at a glance. The ids past it are one call away, in
# the list ``read_decisions`` returns with no id, and a lead that acts on one
# reads it by id whether it was named or not.
WAKE_DECISIONS_NAMED = 3


# How many of the woken session's own decisions answered or dismissed and
# commands ended one wake names, its workers' included, before the rest are
# counted and left to ``read_pending``. The same bound for the same reason: a
# settle names every one its session has not read (``store.waking._own_ended``),
# and a sub-agent's stays unread until that sub-agent reads it, so a resume can
# bring a backlog. ``read_pending`` lists each by id with its asker.
WAKE_OWN_NAMED = WAKE_DECISIONS_NAMED


# How many questions a lead was handed on a link and owes an answer to its
# settle's wake names by id (``Snapshot.peer_owing``) before the rest are
# counted. The same bound for the same reason: the ids past it are in the
# reply ``read_peer_messages`` gives on that channel, each with its text.
WAKE_QUESTIONS_NAMED = WAKE_DECISIONS_NAMED


def answer_asked(question: str, channel: str) -> str:
    """
    What "ask it to answer" sends the lead owing an answer: the question by id,
    never its text, as no wake carries a message's.
    """
    name = _one_line(channel)
    return (
        f"{WAKE_HEADING}\n- The operator asks you, through pptmstr, to answer question "
        f'{_one_line(question)} on #{name}: read_peer_messages(channel="{name}") returns it. '
        "Answer with send_to_peer(channel, re=<message id>)."
    )


def wake_message(snap: Snapshot, wakes: Sequence[SessionWoken]) -> str:
    """
    One message for every wake a session is owed at once: the heading, then a
    line for each thing to read, in the order the store gave them, each said
    once however many times it was woken for.

    Short and factual, and each line names the call that returns what arrived,
    so the session spends its turn reading it and not asking where it is.

    The operator's answers and dismissals of decisions the lead across a
    channel raised are named up to ``WAKE_DECISIONS_NAMED`` and the rest
    counted on one line after them, which names the lead of each session that
    raised one of the counted. The session's own answered or dismissed
    decisions and ended commands, together, are named up to
    ``WAKE_OWN_NAMED`` and the rest counted on a line that points at
    ``read_pending``.
    """
    lines = [WAKE_HEADING]
    seen: set[tuple[WakeReason, str]] = set()
    folded: dict[str, int] = {}
    named = 0
    own = 0
    own_folded = 0
    for wake in wakes:
        key = (wake.reason, wake.subject_id)
        if key in seen:
            continue
        seen.add(key)
        if _across_a_link(snap, wake):
            if named >= WAKE_DECISIONS_NAMED:
                raiser = snap.decisions[wake.subject_id].session_id
                folded[raiser] = folded.get(raiser, 0) + 1
                continue
            named += 1
        elif wake.reason in _OWN:
            if own >= WAKE_OWN_NAMED:
                own_folded += 1
                continue
            own += 1
        lines.append(f"- {wake_line(snap, wake)}")
    if own_folded:
        lines.append(
            f"- and {own_folded} more answered or dismissed decision(s) or ended command(s) "
            "of your session: read_pending() lists them."
        )
    if folded:
        peers = [peer_identity(snap, raiser) for raiser in sorted(folded)]
        who = " and ".join(f"the lead of {peer_said(peer)}" for peer in peers)
        lines.append(
            f"- and {sum(folded.values())} more decision(s) that {who}{_titled(peers)} "
            "raised were answered or dismissed; read_decisions to see them."
        )
    return "\n".join(lines)


# The reasons a wake names one of the woken session's own items by, when it
# is not a decision the lead across a channel raised (``_across_a_link``).
_OWN = frozenset(
    {WakeReason.DECISION_ANSWERED, WakeReason.DECISION_DISMISSED, WakeReason.COMMAND_ENDED}
)


def _across_a_link(snap: Snapshot, wake: SessionWoken) -> bool:
    """
    Whether ``wake`` is for the operator ending a decision that the lead
    across a channel raised: one of those ``wake_message`` folds past its cap.
    """
    if wake.reason not in (WakeReason.DECISION_ANSWERED, WakeReason.DECISION_DISMISSED):
        return False
    decision = snap.decisions.get(wake.subject_id)
    return (
        decision is not None
        and decision.channel is not None
        and decision.session_id != wake.session_id
    )


def wake_line(snap: Snapshot, wake: SessionWoken) -> str:
    """
    The line of a wake for one thing: what happened to which id, and the call
    that returns it. An id, and a role an agent's address names, are each one
    line (``_one_line``).
    """
    said = _one_line(wake.subject_id)
    match wake.reason:
        case WakeReason.DECISION_ANSWERED | WakeReason.DECISION_DISMISSED:
            how = "answered" if wake.reason is WakeReason.DECISION_ANSWERED else "dismissed"
            decision = snap.decisions.get(wake.subject_id)
            whose = _relayed(snap, decision.asker if decision is not None else None)
            if decision is not None and decision.channel is not None:
                if decision.session_id != wake.session_id:
                    peer = peer_identity(snap, decision.session_id)
                    whose = (
                        f" on #{_one_line(decision.channel)}, which the lead of "
                        f"{peer_said(peer)}{_titled([peer])} raised,"
                    )
            return (
                f'decision {said}{whose} was {how}. read_decisions(decision_id="{said}") '
                "returns it."
            )
        case WakeReason.COMMAND_ENDED:
            command = snap.commands.get(wake.subject_id)
            whose = _relayed(snap, command.asker if command is not None else None)
            if (
                command is not None
                and command.end is not None
                and isinstance(command.end.outcome, EndUnknown)
            ):
                # Restored from files with a run and no recorded end, or looked
                # for again: it may have finished, failed, or still be running.
                return (
                    f"command {said}{whose}: its end is not known, since pptmstr stopped "
                    f'while it ran. read_commands(command_id="{said}") says what was found.'
                )
            return (
                f'command {said}{whose} has ended. read_commands(command_id="{said}") '
                "returns how."
            )
        case WakeReason.CONCERN_TO_LEAD:
            sender = wake.sender
            who = "a worker" if sender is None else _one_line(_role(snap, sender))
            return f"{who} sent you a concern. read_inbox() returns it."
        case WakeReason.PEER_MESSAGE:
            return peer_wake_line(snap, wake)
        case WakeReason.CHECK_IN:
            return check_in_wake_line(snap, wake)
        case WakeReason.PEER_STOPPED:
            return stopped_wake_line(snap, wake)
        case WakeReason.PEER_WAITING:
            return waiting_wake_line(snap, wake)
        case _:
            assert_never(wake.reason)


def peer_wake_line(snap: Snapshot, wake: SessionWoken) -> str:
    """
    A peer message's wake (Decided 10): how many messages wait for the lead on
    the link -- and of them how many ask for an answer and how many were sent
    quiet, so a lead can tell a question from an acknowledgement before it
    reads -- counted when the wake is sent and not when it was ordered, so a
    burst coalesced into one wake is counted whole, and which lead is at the
    link's other end (``channels.text.peer_said``), its card's title and project quoted as
    typed and said to be that session's own text (``_titled``). Never a
    message's text, nor its sender's words in any form: what a linked lead
    wrote is read with ``read_peer_messages``, quoted as theirs. The link's
    pause, and a lift not yet told, are said after the contracts
    (``pause_wake_clauses``), their texts quoted and cut.

    The decisions raised on the link that the lead is owed a wake for
    (``Snapshot.peer_untold``) are named after the count, by id and never by
    their text, and the count is left out when nothing but those waits. At
    most ``WAKE_DECISIONS_NAMED`` are named and the rest counted. The shell
    reports every one of them as told (``app._say_peer_wakes_spent``), the
    counted ones too: a wake left owed for them would be asked again, counted
    toward the link's chain, for decisions this line already sent the lead to
    ``read_decisions`` for.

    A settle's wake names the questions the lead was handed on the link and
    has not answered (``Snapshot.peer_owing``), by id, at most
    ``WAKE_QUESTIONS_NAMED`` and the rest counted, and says that a read of
    the channel lists them again; the count is left out when nothing else
    waits. Nothing is reported told for them: the store names them only at a
    settle, an asker's restore or the operator's release of a held wake
    (``model.PeerWakes.owing``).
    """
    link = snap.channels.get(wake.subject_id)
    if link is None:
        return "a linked lead sent you a message. read_peer_messages() returns it."
    if not link.live:
        return closed_wake_line(snap, wake.session_id, link.id)
    name = _one_line(link.name)
    # A message a later one supersedes is handed over as one line pointing at
    # its replacement (R5 of planning/2026-11-20-a-message-says-what-it-supersedes.md),
    # and is not counted: the correction is what waits.
    superseded = snap.superseded()
    unread = [c for c in snap.peer_unread(wake.session_id, link) if c.id not in superseded]
    count = len(unread)
    untold = [_one_line(did) for did in snap.peer_untold(wake.session_id, link)]
    owing = [_one_line(cid) for cid in snap.peer_owing(wake.session_id, link)]
    asking = sum(1 for c in unread if c.needs_answer)
    quiet = sum(1 for c in unread if c.quiet)
    said = [
        f"{count} unread on #{name} ({asking} need(s) an answer, {quiet} quiet); "
        f'call read_peer_messages(channel="{name}"), which returns it.'
    ]
    if (untold or owing) and not count:
        said = []
    others = sorted(link.members - {wake.session_id}) or sorted(link.members)
    peers = [peer_identity(snap, m) for m in others]
    who = " and ".join(f"the lead of {peer_said(peer)}" for peer in peers)
    said.append(f"#{name} links you to {who}{_titled(peers)}.")
    said += contract_wake_clauses(snap, wake.session_id, link.id)
    said += pause_wake_clauses(snap, wake.session_id, link.id)
    if owing:
        named = ", ".join(owing[:WAKE_QUESTIONS_NAMED])
        more = len(owing) - WAKE_QUESTIONS_NAMED
        said.append(
            f"You were handed question(s) {named}"
            + (f" and {more} more" if more > 0 else "")
            + f" on #{name} and have not answered: read_peer_messages("
            f'channel="{name}") lists them again, marked as already read and still '
            "owed. Answer with send_to_peer(channel, re=<message id>)."
        )
    for did in untold[:WAKE_DECISIONS_NAMED]:
        said.append(
            f"decision {did} was raised on #{name} by the lead linked to you. "
            f'read_decisions(decision_id="{did}") returns it.'
        )
    if len(untold) > WAKE_DECISIONS_NAMED:
        said.append(
            f"and {len(untold) - WAKE_DECISIONS_NAMED} more raised on #{name} by the lead "
            "linked to you; read_decisions to see them."
        )
    return " ".join(said)


def check_in_wake_line(snap: Snapshot, wake: SessionWoken) -> str:
    """
    A pause's check-in wake (R10 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md): the check-in of the
    pause on the link has passed and the woken lead owns it, so it is that
    lead's to say whether the wait is over. The pause is said as every wake
    says it (``pause_wake_clauses``), its texts quoted and cut, with the call
    that renews or lifts it. A pause renewed or lifted between the order and
    the send has nothing left to say; the shell drops that wake
    (``app._still_to_read``), and this line says so if it is ever asked.
    """
    link = snap.channels.get(wake.subject_id)
    if link is None or snap.pause_on(link.id) is None:
        return "a pause you own was renewed or lifted before this wake; nothing is due."
    name = _one_line(link.name)
    return " ".join(
        [
            f"the pause on #{name} has reached its check-in, and you are its owner: it is "
            "yours to say whether what it waits for has happened.",
            *pause_wake_clauses(snap, wake.session_id, link.id),
            f'pause_link(channel="{name}") renews it with a new check-in, and '
            f'pause_link(channel="{name}", lift=true) lifts it. This is said once per '
            "check-in.",
        ]
    )


def pause_wake_clauses(snap: Snapshot, session_id: str, link_id: str) -> list[str]:
    """
    What a peer wake on one link says of its pause (R9, R11 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md): the pause in force,
    and a lift the lead is still to be told of. The trigger and left-behind are
    quoted and cut (``channels.text.pause_words``) and said to be a party's own
    words. A wake marks no lift told: the lead's next ``read_peer_messages``
    does, as for a closed link, since the shell reports a wake it dropped as it
    does one it sent.
    """

    def session(sid: str) -> str:
        return peer_text(peer_identity(snap, sid), title_chars=0, project=False)

    quoted = "Quoted below are the words of whoever set the link's pause, not pptmstr's."
    said: list[str] = []
    pause = snap.pause_on(link_id)
    if pause is not None:
        said += [quoted, pause_words(pause, session_id, session, PAUSE_TEXT_CLIPPED)]
    for lid, lifted in snap.lifts_untold_to(session_id):
        if lid == link_id:
            if pause is None:
                said.append(quoted)
            said.append(
                lift_words(lifted, session_id, session, PAUSE_TEXT_CLIPPED)
                + " read_peer_messages() marks you told."
            )
    return said


def contract_wake_clauses(snap: Snapshot, session_id: str, link_id: str) -> list[str]:
    """
    What a peer wake on one link says of its contracts (R8, R10 of
    planning/2026-11-20-a-provider-publishes-its-contract.md), apart from the
    message count, since an announcement is counted there as any message is:
    each contract on the link whose latest version the lead has not read, with
    what that version is (``pendingtext.version_words``: a change after
    confirmation is said in its own words), and each forward of the lead's,
    to or from the link, whose source has moved on. The words are
    ``read_pending``'s, so the two cannot tell it differently.
    """

    def session(sid: str) -> str:
        return peer_text(peer_identity(snap, sid), title_chars=0, project=False)

    return [
        *(newer_words(snap, n, session) for n in contracts_newer(snap, session_id, link_id)),
        *(behind_words(snap, f) for f in forwards_behind(snap, session_id, link_id)),
    ]


def _role(snap: Snapshot, node: NodeId) -> str:
    return role_name(snap, node, node[0])


def _relayed(snap: Snapshot, asker: NodeId | None) -> str:
    """
    For what a sub-agent asked, the words that say whose it was and that the
    lead is the one woken: the sub-agent has no turn of its own to wake.
    """
    if asker is None or asker[1] is None:
        return ""
    role = _one_line(_role(snap, asker))
    return f", which {role} asked (it is not woken; pass it on)"


def stopped_wake_line(snap: Snapshot, wake: SessionWoken) -> str:
    """
    The wake a stop of the lead at a link's other end orders
    (``model.PeerWakes.stopped``): which link, which lead, and how it stopped
    (``channels.text.stop_said``). A wake marks nothing told: the lead's next
    ``read_peer_messages`` does, as for a close, since the shell reports a
    wake it dropped as it does one it sent.
    """
    link = snap.channels.get(wake.subject_id)
    owed = snap.peer_wakes.get(wake.subject_id)
    stops = () if owed is None else owed.stops_untold_to(wake.session_id)
    if link is None or not stops:
        return "a linked lead stopped. read_peer_messages() says which."
    name = _one_line(link.name)
    peers = [peer_identity(snap, stop.session_id) for stop in stops]
    said = [
        f"#{name}: the lead of {peer_said(peer)} {stop_said(stop)}."
        for peer, stop in zip(peers, stops, strict=True)
    ]
    return (
        " ".join(said)
        + f"{_titled(peers)} A message you send it waits on the link until its session is "
        "resumed. read_peer_messages() marks you told."
    )


def waiting_wake_line(snap: Snapshot, wake: SessionWoken) -> str:
    """
    The wake a linked lead's wait orders (``store.waking._wait_due``): who waited
    on the woken lead, how many minutes, and on which link.
    """
    link = snap.channels[wake.subject_id]
    peer = peer_identity(snap, sorted(link.members - {wake.session_id} or link.members)[0])
    return (
        f"the lead of {peer_said(peer)}{_titled([peer])} has waited on you "
        f"{round(wake.waited_s / 60)} min on #{_one_line(link.name)}. "
        "read_peer_history() returns its last message."
    )


def closed_wake_line(snap: Snapshot, session_id: str, link_id: str) -> str:
    """
    The wake a link closed with mail left on it orders for each of its leads
    (``model.PeerWakes.closed_untold``): how it closed, whom it linked, and
    what it left each way, counted -- the ids are in the next
    ``read_peer_messages``, which is what marks the lead told. Never a
    message's text.

    A link a relink's sweep closed is said to be an earlier link under its
    name, closed when the operator relinked it, since the lead may hold a
    live link under the same name now. One whose conversation the sweep
    could not read is said to leave unanswered mail unknown, and no count is
    said for it (``Snapshot.closed_left``).
    """
    link = snap.channels[link_id]
    name = _one_line(link.name)
    left = snap.closed_left(link_id, session_id)
    peer = peer_identity(snap, sorted(link.members - {session_id} or link.members)[0])
    whom = f"which linked you to the lead of {peer_said(peer)}{_titled([peer])}"
    wakes = snap.peer_wakes.get(link_id)
    if wakes is not None and wakes.closed_swept:
        said = [
            f"#{name}: an earlier link under this name, {whom}, was closed when the "
            "operator relinked it."
        ]
    else:
        said = [f"#{name}, {whom}, was closed by the operator."]
    if left is not None and left.unknown:
        said.append(
            "Its conversation could not be read, so unanswered mail on it is unknown; "
            "none of it can be handed over or answered on it now."
        )
        said.append("read_peer_messages() says so and marks you told.")
        return " ".join(said)
    if left is not None:
        said.append(
            f"It left {len(left.unread_by_you)} message(s) you had not read, "
            f"{len(left.unread_by_peer)} of yours that lead had not read, "
            f"{len(left.you_owe)} question(s) you owe an answer to and "
            f"{len(left.owed_you)} of yours it had not answered; none of them can "
            "be handed over or answered on it now."
        )
    said.append("read_peer_messages() lists them by id and marks you told.")
    return " ".join(said)
