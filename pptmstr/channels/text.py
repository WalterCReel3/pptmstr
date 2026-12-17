"""
What the bus says between two teams' leads: a message, the links a session is
on, and the refusals ``send_to_peer``, ``read_peer_messages`` and
``withdraw_peer_message`` can meet.

Cut from ``bus`` unchanged (``planning/2026-11-07-the-bus-is-a-table-of-tools.md``,
B7). The channel records are ``channels.records``; these are the words about
them. Pure: no SDK, no clock, no IO.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import assert_never

from .. import drawable
from ..board.text import _edited_note, _refusal_text
from ..board.words import basis_label
from ..checkin import check_in_said
from ..effects import (
    PeerInboxDelivered,
    StopTold,
    WakeReason,
    between_quotes,
    peer_identity,
    peer_text,
)
from ..gate.policy import Policy
from ..model import (
    MID_TURN,
    AbandonedCall,
    AgentState,
    Basis,
    Concern,
    ConcernId,
    ConcernState,
    LeftOn,
    MessageStatus,
    PeerStop,
    Snapshot,
    TaskRefusal,
    contract_marked,
    wait_said,
)
from ..replies import _ANSWER, _MAX_BOARD_CHARS, _QUOTE_LEGEND, _age, _named, _quoted
from .records import (
    AS_OF_OTHER_LINK_REF,
    ON_MISMATCH,
    THE_OPERATOR,
    Channel,
    ChannelId,
    CitedQuestion,
    Pause,
    PauseParty,
    PeerIdentity,
    PeerRefusal,
    PeerWithdrawRefusal,
    WriteRequest,
)


def _peer_refusal_text(
    refusal: PeerRefusal, channel: str, now_on: PeerIdentity | None = None
) -> str:
    """
    The sentence a lead is told when its message to a peer was not sent.
    ``now_on`` is the lead on the live link of that name now, which the store
    names on ``LINKED_AFTER`` (``PeerSettled.recipient``).
    """
    on = f"#{_named(channel)}"
    match refusal:
        case PeerRefusal.NOT_A_LEAD:
            return (
                "Only a session's lead sends to another team's lead. Post what you "
                "want sent to your own lead with post_concern(to='lead'), and it "
                "decides whether to send it."
            )
        case PeerRefusal.NO_SUCH_CHANNEL | PeerRefusal.CLOSED | PeerRefusal.NOT_A_MEMBER:
            # One sentence for the three, as ``DecisionRefusal.NOT_ON_CHANNEL``
            # is: which it is would tell a lead whether a link it is not on
            # exists, was closed, or never was.
            return (
                f"Your session is on no live link named {on}. Check the name: only "
                f"the operator links two sessions, and no agent can make one. "
                f"read_peer_messages lists your session's live links."
            )
        case PeerRefusal.ID_HELD:
            return "The message id the bus minted is already held. Send it again."
        case PeerRefusal.LINKED_AFTER:
            return (
                f"The live link named {on} went live after you made this call, so it "
                f"is not a link you could have written this for, and its lead may not "
                f"be the one you meant: {_linked_now(now_on)} read_peer_messages lists "
                f"your session's live links; send it again if it is for the lead on "
                f"that one."
            )
        case PeerRefusal.OTHER_LINK:
            return (
                f"re names a message that came over a different link than the live "
                f"link named {on}, so the lead this would reach never received it. "
                f"Send it without re if it is still for that lead."
            )
        case PeerRefusal.UNHELD_RE:
            return (
                "re names a message that is not in this run, so which link it came "
                f"over -- and whether the lead on {on} ever received it -- cannot be "
                "told. Send it without re, or wait for the session that sent the "
                "message you're answering to be resumed."
            )
        case PeerRefusal.SUPERSEDES_NOT_YOURS:
            return (
                "supersedes names no message your session sent that is in this run. "
                "It takes the id of one of your own earlier messages on this link."
            )
        case PeerRefusal.SUPERSEDES_OTHER_LINK:
            return (
                f"supersedes names a message you sent over a different link than the "
                f"live link named {on}, so the lead this would reach never received "
                f"it. Send it without supersedes if it is still for that lead."
            )
        case PeerRefusal.SUPERSEDES_WITHDRAWN:
            return (
                "supersedes names a message you withdrew, which replaces nothing. "
                "Send this as a plain message."
            )
        case PeerRefusal.SUPERSEDES_SUPERSEDED:
            return (
                "supersedes names a message a later one of yours already supersedes. "
                "Supersede the latest one, so the chain of corrections stays a line: "
                "read_peer_messages' history shows which it is."
            )
        case PeerRefusal.SUPERSEDES_QUIET:
            return (
                "A message that supersedes another cannot be quiet: a correction is "
                "something the other lead must be told of. Send it without quiet."
            )
        case PeerRefusal.AS_OF_UNRESOLVED:
            return (
                "as_of is not a reference pptmstr can turn into a time. It takes "
                "'sent', the id of a command of your session that ran and ended, or "
                "the id of a message your session was handed -- never a "
                "time you type: an agent's own clock times have run hours off."
            )
        case PeerRefusal.NOT_APPLIED:
            return _refusal_text(TaskRefusal.NOT_APPLIED)
        case _:
            assert_never(refusal)


def _withdraw_refusal_text(refusal: PeerWithdrawRefusal, message: str) -> str:
    """
    The sentence a lead is told when its withdrawal of a peer message was refused.
    """
    match refusal:
        case PeerWithdrawRefusal.NOT_YOURS:
            # One sentence for an id nobody holds and a message someone else
            # sent, so trying an id tells a lead nothing about it.
            return (
                f"Your session sent no message {message} that this run holds. Only "
                f"a message's sender withdraws it: a message sent to you is answered "
                f"or left, and ask the operator to stop one that is not yours."
            )
        case PeerWithdrawRefusal.NOT_A_MEMBER:
            return (
                "The link it was sent over is closed, or your session is no longer "
                "on it, so nothing reaches its lead through that link now."
            )
        case PeerWithdrawRefusal.WITHDRAWN:
            return "It is already withdrawn."
        case PeerWithdrawRefusal.ANSWERED:
            return (
                "Its recipient has already answered it, and the answer names it as "
                "its re. Send a message on the same channel if what you asked has "
                "changed."
            )
        case PeerWithdrawRefusal.ALREADY_READ:
            return "It is mail inside your team, and its recipient has read it."
        case PeerWithdrawRefusal.TEAM_MAIL:
            return (
                "It is mail inside your team, not a message to another team's lead, "
                "and withdraw_peer_message withdraws only those. Send its recipient "
                "a concern saying it no longer stands."
            )
        case PeerWithdrawRefusal.NOT_APPLIED:
            return _refusal_text(TaskRefusal.NOT_APPLIED)
        case _:
            assert_never(refusal)


def _withdrawn_message_lines(c: Concern, peers: Mapping[str, PeerIdentity]) -> list[str]:
    """
    One peer message the reader was handed and its sender then withdrew, as a
    ``read_peer_messages`` reply lists it: a header naming the lead that
    withdrew it, then the reason it gave behind that lead's mark. Its body is
    not shown again: the reader was handed it once.
    """
    channel = f"#{_named(c.channel or '')}"
    sender = peers.get(c.sender[0], PeerIdentity(session=c.sender[0]))
    return _withdrawn_under(
        c, f"withdrawn by the lead of {peer_said(sender)}, at the other end of {channel}"
    )


def _push_withdrawn_message_lines(c: Concern) -> list[str]:
    """
    ``_withdrawn_message_lines`` as a push says it: the header says the lead on
    the link and not who that is, the push having named it in its line for the
    link (``waketext.push_message``).
    """
    return _withdrawn_under(c, f"withdrawn by the lead on #{_named(c.channel or '')}")


def _withdrawn_under(c: Concern, by: str) -> list[str]:
    """
    A withdrawn message under a header opening with ``by``; its reason behind the sender's mark.
    """
    channel = f"#{_named(c.channel or '')}"
    said = [channel, f"message {_named(c.id)}"]
    # A contract announcement is named from its mark, as a handed-over one is,
    # and its subject is pptmstr's and not shown as the sender's.
    notice = _contract_notice(c)
    if notice is not None:
        said.append(notice)
    said.append("WITHDRAWN BY ITS SENDER")
    if c.needs_answer:
        said.append("no answer is owed")
    # None is a withdrawal this run did not see, restored from the log, which
    # keeps no reason; "" is one in this run that gave none.
    reason = c.withdrawn_reason
    if reason is None:
        why = ["Its reason is not kept across a restart."]
    elif not reason.strip():
        why = ["Its sender gave no reason."]
    else:
        why = ["Its reason:", *_quoted(reason, len(reason), "")[0]]
    return ["", f"[{by}] {' · '.join(said)}{_subject_said(c, notice)}", *why]


def _operator_withdrawn_lines(gone: list[Concern], quoting: bool) -> list[str]:
    """
    The messages the operator withdrew while they were on their way to the
    reader, who was handed them, in pptmstr's own words and under a heading of
    their own, apart from those their sender withdrew: no reason is shown, and
    the operator's words are not passed on. A message is named as ``_withdrawn_message_lines`` names
    it. ``quoting`` is whether the reply already carries the quoting legend.
    """
    heading = (
        f"{len(gone)} message(s) you were handed had been withdrawn by the operator while "
        "on their way to you; each is told once."
    )
    lines = ["", heading if quoting else f"{heading} {_QUOTE_LEGEND}"]
    for c in gone:
        notice = _contract_notice(c)
        subject = (
            ""
            if notice is not None or not c.subject
            else f" Its subject, as its sender wrote it:{_subject_said(c, notice)}"
        )
        lines.append(
            f"The operator withdrew message {_named(c.id)} on #{_named(c.channel or '')} "
            f"while it was on its way to you; you were handed it, and you owe it nothing."
            f"{'' if notice is None else f' {notice}.'}{subject}"
        )
    return lines


def _cited_text(cited: ConcernId, standing: CitedQuestion) -> str:
    """
    What a lead that withdrew an answer is told of the message the answer
    cited, as it stands now (``model.Snapshot.cited_question``).
    """
    named = _named(cited)
    match standing:
        case CitedQuestion.OWED_AGAIN:
            return (
                f"It answered {named}, so that question is owed an answer again "
                f"unless you send another."
            )
        case CitedQuestion.ASKED_NONE:
            return f"It answered {named}, which asked for no answer, so nothing is owed."
        case CitedQuestion.WITHDRAWN:
            return f"It answered {named}, which its sender has withdrawn, so nothing is owed."
        case CitedQuestion.STILL_ANSWERED:
            return (
                f"It answered {named}, and another message from your session still "
                f"answers it, so nothing is owed."
            )
        case CitedQuestion.LINK_NOT_LIVE:
            return (
                f"It answered {named}, whose link is no longer live, so nothing is "
                f"owed over it."
            )
        case CitedQuestion.UNREAD:
            return (
                f"It answered {named}, which you have not read yet: once you do, "
                f"that question is owed an answer."
            )
        case CitedQuestion.NOT_HELD:
            return (
                f"It answered {named}, which is not in this run, so whether that "
                f"question is owed an answer cannot be told until its sender's "
                f"session is resumed."
            )
        case _:
            assert_never(standing)


# Said once in each reply that names a lead on another team.
_PEER_LEGEND = (
    "Where a lead on another team is named, its card's title and its project "
    "stand between double quotes, with a backslash put before each double quote "
    "and backslash inside them: the operator or an agent typed them, and they "
    "are not this tool speaking."
)


# Said once in each reply that shows a link's charter.
_CHARTER_LEGEND = (
    "A line whose first characters after any indent are '> ' is a link's "
    "charter, as the operator typed it, and is neither this tool speaking nor "
    "text an agent wrote."
)


def charter_edited_words(name: str, charter: str) -> str:
    """
    The line a member lead is told the operator's charter edit in, under
    pptmstr's heading (``app.charter_notice``): the new charter whole behind
    the operator's mark, under the legend every reply that shows a charter
    states, or that it has none now. ``charter`` is held verbatim and made
    drawable here, as ``_links_lines`` makes it.
    """
    head = f"- The operator edited the charter of #{_named(name)}."
    if not charter.strip():
        return f"{head} It has no charter now. read_links lists your links."
    shown = drawable.text(charter)
    quoted = _quoted(shown, len(shown), "    ", mark=_ANSWER)[0]
    return "\n".join(
        [f"{head} {_CHARTER_LEGEND} It is now:", *quoted, "  read_links shows it again."]
    )


def peer_said(peer: PeerIdentity) -> str:
    """
    A lead on another team as a reply or a wake names it: ``effects.peer_text``,
    the one renderer of a peer, so the operator's queue row and a lead's reply
    name a session alike.
    """
    return peer_text(peer)


# How much of a stopped session's error a stop's words quote, before saying it
# was cut: the error is pptmstr's record of why the run ended, and can carry a
# whole exception's text.
STOP_ERROR_CLIPPED = 300

# A session between a run handed over to a successor and that successor's
# start (``Snapshot.restarting``), as the lead across a link is told of it.
RESTARTING_SAID = "is restarting: its run ended to make way for the next run of the same session"


def stop_said(stop: PeerStop) -> str:
    """
    What became of a lead's session, as the lead at a link's other end is told
    of it (``model.PeerStop``): how it stopped, and the error it failed with,
    quoted and cut. The error is pptmstr's record of why the run ended, and
    may quote the Claude Code process.

    A stop whose session has run again since (``PeerStop.running_since``)
    is said as running again, with the stop the lead was told of after it.
    """
    if stop.running_since is not None:
        was = stop_said(dataclasses.replace(stop, running_since=None))
        return f"is running again: its session has run in this window since you were told it {was}"
    match stop.state:
        case None:
            return (
                "is not running in this window: pptmstr restarted since its session "
                "last ran, or it was not resumed"
            )
        case AgentState.DONE:
            return "stopped: the operator closed its session"
        case AgentState.CANCELLED:
            return "stopped: its session was cancelled"
        case AgentState.FAILED:
            if not stop.error:
                return "stopped: its session failed"
            error = " ".join(stop.error.split())
            shown = error[:STOP_ERROR_CLIPPED]
            cut = f" (cut at {STOP_ERROR_CLIPPED} characters)" if shown != error else ""
            return f"stopped: its session failed with the error {between_quotes(shown)}{cut}"
        case _:
            return f"stopped ({stop.state.value})"


def stop_kind(stop: PeerStop) -> str:
    """
    What ``stop`` was, without its error text: the part of ``stop_said`` a push
    repeats of a stop its reader was told, so a lead that was told it is not
    told it again.
    """
    match stop.state:
        case None:
            return "it was not running in this window"
        case AgentState.DONE:
            return "the operator closed its session"
        case AgentState.CANCELLED:
            return "its session was cancelled"
        case AgentState.FAILED:
            return "its session failed"
        case _:
            return f"stopped ({stop.state.value})"


def unhealthy_said(calls: tuple[AbandonedCall, ...]) -> str | None:
    """
    A session's health, as a lead reads it of itself or of the lead across a
    link: None while none of its calls stands abandoned for a cause that marks
    it unhealthy (``Snapshot.unhealthy_calls``), and "unhealthy" with the
    longest wait while the operator has not acknowledged them. The call's text is not said: it is
    the session's own, and the operator's row shows it.
    """
    if not calls:
        return None
    longest = wait_said(max(c.waited for c in calls))
    if len(calls) == 1:
        return f"unhealthy: a call waited {longest} at its gate and was dropped unanswered"
    return (
        f"unhealthy: {len(calls)} calls waited at its gate and were dropped unanswered, "
        f"the longest after {longest}"
    )


# A running session's state, as a lead reads it of the lead across a link.
_STATE_SAID = {
    AgentState.SPAWNING: "starting",
    AgentState.THINKING: "thinking",
    AgentState.CALLING_TOOL: "calling a tool",
    AgentState.AWAITING_APPROVAL: "parked at its gate",
    AgentState.RUNNING_TOOL: "running a tool",
    AgentState.SUPERVISING: "waiting on its agents",
    AgentState.AWAITING_INPUT: "waiting for input",
    AgentState.RATE_LIMITED: "rate limited",
}


def liveness_said(snap: Snapshot, peer: str, link_id: ChannelId, now: float) -> str:
    """
    What pptmstr's records say of ``peer``, the lead at the other end of
    ``link_id``, at ``now`` on the store's clock (A5 of
    planning/2026-11-29-a-session-never-fails-silently.md), as clauses joined
    by "; ": whether its session runs, in which state and for how long, or
    how it stopped (``stop_said``, so a stop is said one way); when it was
    last active (``Snapshot.active_at``); what became of the wake ordered for
    it on the link (``_wake_said``); and its health (``unhealthy_said``).

    **Read off the snapshot alone.** Nothing is asked of the peer or its
    model, so what is said is what pptmstr did and saw, which is all
    ``read_links`` claims.
    """
    root = snap.nodes.get((peer, None))
    if snap.wakeable(peer) and root is not None:
        state = _STATE_SAID.get(root.state, root.state.value)
        said = [
            f"its session is running in this window: {state} for " f"{_age(now - root.state_since)}"
        ]
    else:
        said = [_not_running_said(snap, peer, link_id, now)]
    active = snap.active_at(peer)
    said.append(
        "no activity of its own reported in this window"
        if active is None
        else f"last active {_age(now - active)} ago"
    )
    said.append(f"wake: {_wake_said(snap, peer, link_id, now)}")
    health = unhealthy_said(snap.unhealthy_calls(peer))
    if health is not None:
        said.append(health)
    return "; ".join(said)


def _not_running_said(snap: Snapshot, peer: str, link_id: ChannelId, now: float) -> str:
    """
    A peer that cannot be woken: restarting when its root's last end handed
    it to a successor (``Snapshot.restarting``), whatever stop of an earlier
    end the link still holds; else, through ``stop_said``, the stop recorded
    on the link when there is one, else what its record says, else that it
    is not in this window. The age is said only of a stop with a time pptmstr
    saw it happen at.
    """
    if snap.restarting(peer):
        handed = snap.nodes[(peer, None)]
        return f"it {RESTARTING_SAID}, {_age(now - handed.state_since)} ago"
    owed = snap.peer_wakes.get(link_id)
    stop = next((s for s in (() if owed is None else owed.stopped) if s.session_id == peer), None)
    if stop is None:
        root = snap.nodes.get((peer, None))
        if root is None or root.recalled is not None:
            stop = PeerStop(peer, None, None, now)
        else:
            stop = PeerStop(peer, root.state, root.error, root.state_since)
    if stop.state is None:
        return f"it {stop_said(stop)}"
    return f"it {stop_said(stop)}, {_age(now - stop.at)} ago"


def _wake_said(snap: Snapshot, peer: str, link_id: ChannelId, now: float) -> str:
    """
    The wake ordered for ``peer`` on the link and not yet let go of, then what
    became of the last one the shell let go of (``Snapshot.wake_spent``).

    One ordered and not sent while its session is mid-turn is said held until
    the turn ends: the shell keeps a session's wakes while its root is in
    ``model.MID_TURN`` or starting (``app._send_wakes``), and the store keeps
    it pending until the push's fate is known, so the two read together are
    the shell's hold. A push handed over whose fate is not yet known is said
    so, and one the link's spacing holds says how long (Decided 14).
    """
    owed = snap.peer_wakes.get(link_id)
    root = snap.nodes.get((peer, None))
    spent = snap.wake_spent(link_id, peer)
    now_said: str | None = None
    if owed is not None and peer in owed.pending:
        if (
            spent is not None
            and WakeReason.PEER_MESSAGE in spent.reasons
            and spent.dropped is None
            and spent.read_at is None
        ):
            now_said = "pushed to its session, whether it took it is not yet known"
            spent = None
        elif owed.next_wake_at is not None and owed.next_wake_at > now:
            now_said = f"spaced for {_age(owed.next_wake_at - now)} more"
            if owed.in_backoff:
                now_said += f" (hop {owed.chain}: this link's leads keep waking each other)"
        elif root is not None and root.state in MID_TURN:
            now_said = f"held until its turn ends ({_STATE_SAID[root.state]})"
        elif root is not None and root.state is AgentState.SPAWNING:
            now_said = "held until its session has started"
        else:
            now_said = "ordered, not yet sent"
    if spent is None:
        last = None
    else:
        why = " and ".join(_WAKE_FOR_SAID[r] for r in _WAKE_FOR_SAID if r in spent.reasons)
        why = f" ({why})" if why else ""
        if spent.dropped is not None:
            last = f"NOT SENT {_age(now - spent.at)} ago{why}: {spent.dropped}"
        elif spent.read_at is not None:
            last = (
                f"handed to its session {_age(now - spent.at)} ago{why}; its lead was handed "
                f"the link's mail {_age(now - spent.read_at)} ago"
            )
        else:
            last = (
                f"handed to its session {_age(now - spent.at)} ago{why}, the link's mail not "
                "handed over since"
            )
    if now_said is None:
        # Only what is recorded: a wake for a stop or a check-in the shell still
        # holds is in no record until it lets go of it.
        return last or "none sent or dropped on this link in this run"
    return now_said if last is None else f"{now_said}; the one before it was {last}"


# What a wake on a link was for (``model.WakeSpent.reasons``), in the order said.
_WAKE_FOR_SAID = {
    WakeReason.PEER_MESSAGE: "for mail on this link",
    WakeReason.PEER_STOPPED: "to tell it a lead on this link stopped",
    WakeReason.CHECK_IN: "for the check-in of this link's pause",
    WakeReason.PEER_WAITING: "to tell it a lead on this link waited on it",
}


def _stopped_lines(answer: PeerInboxDelivered, peers: Mapping[str, PeerIdentity]) -> list[str]:
    """
    Each stop of the lead at the other end of a live link the reader is told
    of once (``effects.PeerInboxDelivered.stopped``): which link, which lead,
    how it stopped, and how long before this read. Then each of those leads
    running again since (``effects.PeerInboxDelivered.again``), under a
    heading of its own.
    """
    stops = answer.stopped
    back = answer.again
    lines: list[str] = []
    if stops:
        lines += [
            "",
            f"{len(stops)} lead(s) at the other end of your links stopped; you are "
            f"told once. {_PEER_LEGEND}",
        ]
    for told in stops:
        lines += ["", _stop_line(told, peers)]
    if back:
        lines += [
            "",
            f"{len(back)} lead(s) you were told stopped are running again; you are told "
            f"once. {_PEER_LEGEND}",
        ]
    for told in back:
        lines += ["", _stop_line(told, peers)]
    return lines


def _stop_line(told: StopTold, peers: Mapping[str, PeerIdentity]) -> str:
    sid = told.stop.session_id
    peer = peers.get(sid, PeerIdentity(session=sid))
    if told.stop.running_since is not None:
        return (
            f"#{_named(told.name)}: the lead of {peer_said(peer)} {stop_said(told.stop)}; "
            f"it settled {_age(told.ago)} before this read."
        )
    return (
        f"#{_named(told.name)}: the lead of {peer_said(peer)} {stop_said(told.stop)}, "
        f"{_age(told.ago)} before this read. A message you send it waits on the link, "
        "and wakes it when its session is resumed, which only the operator can do."
    )


def _push_stop_lines(
    answer: PeerInboxDelivered,
    peers: Mapping[str, PeerIdentity],
    once: frozenset[ChannelId] = frozenset(),
) -> list[str]:
    """
    ``_stopped_lines`` as a push says them: one bullet for each stop and each
    lead running again, with no heading and no legend of their own, since the
    push says its marks once (``waketext.PUSH_MARKS``). The lead is "that lead" for
    a link in ``once``, which the push has named and no other link of the push
    shares a name with; for any other it is named in full.
    A lead running again is said by the kind of the stop it was told of and
    not its error text, which was told with the stop.
    """
    lines: list[str] = []
    for told in (*answer.stopped, *answer.again):
        who = "that lead"
        if told.link not in once:
            sid = told.stop.session_id
            who = f"the lead of {peer_said(peers.get(sid, PeerIdentity(session=sid)))}"
        channel = f"#{_named(told.name)}"
        if told.stop.running_since is not None:
            lines.append(
                f"- {channel}: {who} is running again; you were told it had stopped "
                f"({stop_kind(told.stop)}). Told once."
            )
        else:
            lines.append(
                f"- {channel}: {who} {stop_said(told.stop)}, {_age(told.ago)} ago. A message "
                "you send waits on the link and reaches it when the operator resumes its "
                "session. Told once."
            )
    return lines


def _lead_of(peer: PeerIdentity | None) -> str:
    """
    "the lead of <peer>" for the lead a settled send or withdrawal names. The
    store names it on every one that took effect; where it did not, what is
    true is said and no card is described.
    """
    if peer is None:
        return "the lead at the link's other end (pptmstr did not say which)"
    return f"the lead of {peer_said(peer)}"


def _linked_now(peer: PeerIdentity | None) -> str:
    """
    The sentence a ``LINKED_AFTER`` refusal names the lead on the link with
    now, ending in its full stop: ``peer`` as the store named it, or that it
    did not.
    """
    if peer is None:
        return "which lead is on it now was not said."
    return f"it links you now to the lead of {peer_said(peer)}. {_PEER_LEGEND}"


# How much of a pause's trigger or left-behind a bounded read shows: the wake
# line and ``read_pending``. ``read_peer_messages`` and ``read_links`` show them
# whole, and the cut names ``read_links``.
PAUSE_TEXT_CLIPPED = 100


def _pause_text(text: str, clip: int | None) -> str:
    """
    A pause's trigger or left-behind, an agent's or the operator's words:
    between quotes, and cut at ``clip`` with the cut said outside them.
    """
    if clip is None or len(text) <= clip:
        return between_quotes(text)
    return f"{between_quotes(text[:clip])} (cut at {clip} characters; read_links() shows it whole)"


def _party_said(party: PauseParty, reader: str, name: Callable[[str], str]) -> str:
    """A party to a pause as ``reader`` is told of it: "you", the operator, or a lead."""
    if party is THE_OPERATOR:
        return "the operator"
    if party == reader:
        return "you"
    return f"the lead of {name(party)}"


def wall_said(at: float) -> str:
    """
    A wall-clock instant as every read of a link and the operator's thread say
    one, in UTC: a message's time, a charter edit, when a pause was set or
    lifted. A check-in is the exception (``checkin.check_in_said``).
    """
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _quoted_words_of(party: PauseParty, reader: str) -> str:
    """Whose words a pause's quoted texts are, as the clause naming its setter says it."""
    if party is THE_OPERATOR:
        return "the operator's"
    if party == reader:
        return "your"
    return "that lead's"


def _set_by_said(pause: Pause, reader: str, name: Callable[[str], str]) -> str:
    """
    Who set ``pause`` and when, and that its quoted texts are that party's
    words: said before any of them, so the reply's quote legend, whose default
    is that a quote is an agent's, never stands for the operator's words.
    """
    return (
        f"Set by {_party_said(pause.set_by, reader, name)} at {wall_said(pause.set_at)}; "
        f"what is quoted here is {_quoted_words_of(pause.set_by, reader)} own words."
    )


def charter_edit_lines(link: Channel) -> list[str]:
    """
    One line per time the operator replaced ``link``'s charter after linking,
    oldest first: when, and that it was the operator. Not the text: the charter
    in force is ``read_links``' and DETAIL's, and earlier ones are not kept. The
    one wording for the leads' history and the operator's thread.
    """
    return [f"the operator changed the charter at {wall_said(at)}" for at in link.charter_edits]


def _charter_changes(links: list[Channel], name: str) -> str:
    """
    The charter edits of every link named ``name`` a history reads, under one
    sentence, or "" where there were none. A link is named by id only where
    the history spans more than one.
    """
    lines = [
        f"- {line}" + (f" (link {_named(link.id)})" if len(links) > 1 else "")
        for link in links
        for line in charter_edit_lines(link)
    ]
    if not lines:
        return ""
    return "\n".join(
        [
            f"The charter of #{_named(name)} was changed after linking, oldest first; "
            "read_links shows the charter in force:",
            *lines,
        ]
    )


def pause_words(
    pause: Pause, reader: str, name: Callable[[str], str], clip: int | None = None
) -> str:
    """
    The pause in force on a link, as every read of the link and its wake say
    it to ``reader`` (R9 of planning/2026-11-20-a-lead-reads-what-is-pending.md):
    who waits, who set it and that the quoted texts are its words, the trigger
    that ends it, its owner, the check-in (``check_in_said``) and what was left
    behind. The setter is named before the first quoted text (``_set_by_said``).
    The trigger and left-behind are quoted and cut at ``clip``
    (``_pause_text``); ``name`` names a member session as the reply around it
    does. A pause takes nothing away (R8), and the words say so, so a reader
    does not stop reading or sending on it.
    """
    left = _pause_text(pause.left_behind, clip) if pause.left_behind.strip() else "nothing"
    return (
        f"PAUSED. Who waits: {_party_said(pause.paused, reader, name)}. "
        f"{_set_by_said(pause, reader, name)} "
        f"Until: {_pause_text(pause.trigger, clip)}. "
        f"Owner, who says when that has happened: {_party_said(pause.owner, reader, name)}. "
        f"Check-in: {check_in_said(pause.check_in)}. Left behind: {left}. "
        "Mail is sent, delivered and woken for on it as on any link."
    )


def lift_words(pause: Pause, reader: str, name: Callable[[str], str], clip: int | None) -> str:
    """
    A lifted pause, as a member is told of it once (R11): who lifted it and
    when, who waited, who set it (before its quoted trigger, as
    ``pause_words``), and what the wait was for, quoted and cut at ``clip``.
    """
    assert pause.lifted is not None
    return (
        f"PAUSE LIFTED by {_party_said(pause.lifted.by, reader, name)} at "
        f"{wall_said(pause.lifted.at)}. Who waited: {_party_said(pause.paused, reader, name)}. "
        f"{_set_by_said(pause, reader, name)} Until: {_pause_text(pause.trigger, clip)}."
    )


def _links_lines(answer: PeerInboxDelivered, reader: str) -> list[str]:
    """
    The links a ``read_peer_messages`` reply lists: each by name, with the lead
    at its other end (``peer_said``) and its charter behind the operator's mark,
    or "(no charter)" where the operator gave none. The charter is held
    verbatim (``store._VERBATIM``) and made drawable here. A link with a pause
    in force says it last, whole (``pause_words``).
    """
    if not answer.links:
        return ["Your session has no live link."]
    peers = {p.session: p for p in answer.peers}
    paused = dict(answer.pauses)
    chartered = any(link.charter.strip() for link in answer.links)
    legend = f"{_PEER_LEGEND} {_CHARTER_LEGEND}" if chartered else _PEER_LEGEND
    lines = [f"Your session's live links. {legend}"]
    for link in answer.links:
        others = sorted(link.members - {reader}) or sorted(link.members)
        who = " and ".join(
            f"the lead of {peer_said(peers.get(m, PeerIdentity(session=m)))}" for m in others
        )
        pause = paused.get(link.id)
        said = (
            []
            if pause is None
            else [f"    {pause_words(pause, reader, lambda m: _peer_named(peers, m))}"]
        )
        if not link.charter.strip():
            lines += [f"- #{_named(link.name)}: {who}. (no charter)", *said]
            continue
        lines.append(f"- #{_named(link.name)}: {who}. Charter:")
        charter = drawable.text(link.charter)
        lines += _quoted(charter, len(charter), "    ", mark=_ANSWER)[0]
        lines += said
    return lines


def _peer_named(peers: Mapping[str, PeerIdentity], session: str) -> str:
    """A member session named from a reply's ``peers``, or by its id where they hold none."""
    return peer_said(peers.get(session, PeerIdentity(session=session)))


def _lifted_lines(answer: PeerInboxDelivered, reader: str) -> list[str]:
    """
    Each lift the reader is told of by this read, once (R11): the read marks
    it told (``effects.PeerInboxDelivered.lifted``).
    """
    peers = {p.session: p for p in answer.peers}
    return _lifted_under(answer, reader, lambda m: _peer_named(peers, m))


def _push_lifted_lines(answer: PeerInboxDelivered, reader: str) -> list[str]:
    """
    ``_lifted_lines`` as a push says them: a lead is named by its session alone,
    without its card's title and project, which the push's line for the link
    has said.
    """
    peers = {p.session: p for p in answer.peers}
    return _lifted_under(
        answer,
        reader,
        lambda m: peer_text(peers.get(m, PeerIdentity(session=m)), title_chars=0, project=False),
    )


def _lifted_under(answer: PeerInboxDelivered, reader: str, name: Callable[[str], str]) -> list[str]:
    """
    The lifts ``answer`` tells, a member session named by ``name``.
    """
    if not answer.lifted:
        return []
    names = {link.id: link.name for link in answer.links}
    lines = ["", f"{len(answer.lifted)} pause(s) on your links were lifted; you are told once."]
    for lid, pause in answer.lifted:
        on = f"#{_named(names[lid])}" if lid in names else f"link {_named(lid)}"
        lines.append(f"- {on}: {lift_words(pause, reader, name, None)}")
    return lines


def status_label(status: MessageStatus | None) -> str:
    """
    A message's status as every read shows it: the sender's statement, worded as
    the sender's and never as a bare property (R1, R7), and named when absent.
    ``message_marks`` decides whether an absent one is shown at all.
    """
    if status is None:
        return "status unstated"
    if status is MessageStatus.PROVISIONAL:
        return "provisional, by its sender"
    return "confirmed by its sender"


def _age_said(seconds: float) -> str:
    """How long before a read a time was, in hours and minutes."""
    minutes = int(max(seconds, 0.0) // 60)
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def message_marks(c: Concern, now_wall: float | None) -> list[str]:
    """
    The marks of planning/2026-11-20-a-message-says-what-it-supersedes.md on one
    message, in R11's order, each the sender's: its basis (``basis_label``), what
    it supersedes, its status, when the state it reports was observed, and where
    a relayed fact lives. The leads' reads and DETAIL's thread both take their
    marks from here, so the two cannot differ.

    **A status is shown when the sender stated one, and "status unstated" only
    on a relayed message.** A relayed fact with neither provisional nor
    confirmed is the one a reader could take as settled, so its silence is
    named; on any other message the absent status is left unsaid, which keeps a
    long thread's headers to what was said.

    **An as_of is shown only as pptmstr resolved it** (``Concern.as_of_wall``): the
    clock time, and its age at ``now_wall``, the wall clock at this read -- the
    one part pptmstr vouches for. The reference the sender gave is named beside
    it, except a message handed over another of the sender's links
    (``AS_OF_OTHER_LINK_REF``): that is said as such, by its time alone, because
    nothing of one link's conversation is carried into another (Decided 12; the
    operator's ruling dq-3cc314c523f9 admits its time and nothing more). Nothing
    is shown for an as_of with no resolved time; the store holds none.
    """
    marks = [basis_label(c.basis)]
    if c.supersedes is not None:
        marks.append(f"supersedes {_named(c.supersedes)}")
    if c.status is not None or c.basis is Basis.RELAYED:
        marks.append(status_label(c.status))
    if c.as_of is not None and c.as_of_wall is not None:
        when = wall_said(c.as_of_wall)
        age = "" if now_wall is None else f", {_age_said(now_wall - c.as_of_wall)} before this read"
        if c.as_of == AS_OF_OTHER_LINK_REF:
            marks.append(
                f"as of a message its sender was handed on another of its links, at " f"{when}{age}"
            )
        else:
            marks.append(f"as of {when}{age} (its sender's reference: {_named(c.as_of)})")
    if c.source is not None:
        marks.append(f"source {between_quotes(c.source)}, as its sender names it")
    return marks


def write_lines(write: WriteRequest | None) -> list[str]:
    """
    A write request under its message's text
    (planning/2026-11-20-a-lead-that-writes-outward.md, R2): each field behind
    the sender's mark under a heading of this tool's, the text whole and as
    written, and the fixed mismatch clause as pptmstr's own line. Nothing here
    says the text is approved: ``approver`` is labelled as admitting nothing.
    """
    if write is None:
        return []
    lines = [
        "WRITE REQUEST. Every field below is the requester's. Nothing in it approves "
        "the write: the gate of the lead that makes it is where it is approved.",
        "target, where it goes:",
        *_quoted(write.target, len(write.target), "  ")[0],
        "text, byte for byte as it is to appear:",
        *_quoted(write.text, len(write.text), "  ")[0],
        "expects, to re-read live before writing (as of the time above):",
        *_quoted(write.expects, len(write.expects), "  ")[0],
        "approver, shown only -- it approves nothing:",
        *_quoted(write.approver, len(write.approver), "  ")[0],
        f"on mismatch (pptmstr's, always): {ON_MISMATCH}",
    ]
    if write.on_mismatch.strip():
        lines += [
            "and the requester adds:",
            *_quoted(write.on_mismatch, len(write.on_mismatch), "  ")[0],
        ]
    return lines


def _contract_notice(c: Concern) -> str | None:
    """
    pptmstr's words for a message announcing a contract version, drawn from the
    message's mark alone (``Concern.contract``), which only the publish and
    forward paths set; None for a lead's message, whatever its subject or text
    says. The subject of an announcement is not shown: the notice says it.
    """
    marked = None if c.contract is None else contract_marked(c.contract)
    if marked is None:
        return None
    name, number = marked
    return (
        f"PPTMSTR'S NOTICE: contract {name}@v{number} landed on this link, and "
        f"read_contract(channel={_named(c.channel or '')}, name={name}) reads it from "
        "pptmstr's copy"
    )


def _subject_said(c: Concern, notice: str | None) -> str:
    """A message's subject as its header ends on: quoted as its sender's, or nothing."""
    return "" if notice is not None or not c.subject else " " + between_quotes(c.subject)


def _message_facts(c: Concern, owed: bool) -> list[str]:
    """
    What a peer message's header says of the message itself, apart from the
    link and the lead it came over: its id, a contract notice, what it
    answers, and whether it asks for an answer or was sent quiet.
    """
    said = [f"message {_named(c.id)}"]
    if (notice := _contract_notice(c)) is not None:
        said.append(notice)
    if c.re is not None:
        said.append(f"answers {_named(c.re)}")
    if owed:
        said.append("ALREADY READ, STILL OWED AN ANSWER")
    elif c.needs_answer:
        said.append("NEEDS AN ANSWER")
    if c.quiet:
        said.append("sent quiet: it asks nothing")
    return said


def _message_under(c: Concern, header: str, superseded_by: ConcernId | None) -> list[str]:
    """
    A peer message under its ``header``: its text behind the sender's mark.
    """
    if superseded_by is not None:
        # R5: its replacement is in this read, below. The body of a corrected
        # statement read first is the stale build; history keeps it whole.
        return ["", header, f"SUPERSEDED BY {_named(superseded_by)}, below: its text is not shown."]
    return ["", header, *_quoted(c.body, len(c.body), "")[0], *write_lines(c.write)]


def _peer_message_lines(
    c: Concern,
    peers: Mapping[str, PeerIdentity],
    owed: bool = False,
    now_wall: float | None = None,
    superseded_by: ConcernId | None = None,
) -> list[str]:
    """
    One peer message as a ``read_peer_messages`` reply shows it: a header
    naming the lead that sent it, then its text behind the sender's mark.
    ``owed`` is a question handed over by an earlier read and not answered,
    and its header says so in place of asking for an answer afresh.
    """
    # The channel came from a log as surely as the body did: named, so a
    # record whose channel is not a name cannot finish the header for it.
    channel = f"#{_named(c.channel or '')}"
    sender = peers.get(c.sender[0], PeerIdentity(session=c.sender[0]))
    marks = ", ".join(message_marks(c, now_wall))
    header = (
        f"[from the lead of {peer_said(sender)}, at the other end of "
        f"{channel}, {marks}{_edited_note(c.edited)}] "
        f"{' · '.join([channel, *_message_facts(c, owed)])}{_subject_said(c, _contract_notice(c))}"
    )
    return _message_under(c, header, superseded_by)


def _push_message_lines(
    c: Concern, now_wall: float | None = None, superseded_by: ConcernId | None = None
) -> list[str]:
    """
    One peer message as a push shows it: the header says the lead on its link
    and not who that is, since the push names the link's lead once, before the
    messages (``waketext.push_message``); the rest is ``_peer_message_lines``'s.
    """
    channel = f"#{_named(c.channel or '')}"
    marks = ", ".join(message_marks(c, now_wall))
    header = (
        f"[from the lead on {channel}, {marks}{_edited_note(c.edited)}] "
        f"{' · '.join(_message_facts(c, False))}{_subject_said(c, _contract_notice(c))}"
    )
    return _message_under(c, header, superseded_by)


def _peer_messages_text(
    answer: PeerInboxDelivered, named: str | None, reader: str, now_wall: float | None = None
) -> str:
    """
    A ``read_peer_messages`` reply: the messages handed over, quoted behind the
    sender's mark like any agent's words and headed by the lead that sent them;
    the questions an earlier read handed over that the reader has not answered,
    shown again the same way and marked as already read; the messages an
    earlier read handed over that their sender has since withdrawn, once each,
    with the sender's reason quoted as its words, and under a heading of their
    own the ones the operator withdrew while they were on their way, once each,
    with no reason; those withdrawn past the bound, counted on a line of their
    own; what a link not live
    in this run holds back, counted and never shown; the links the reader
    is on, each with its peer, the pause in force on it and its charter; and
    each lift the reader is told of once (R9, R11 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md).

    The links are said every time, because they are what tells "nothing came"
    from "you are on no channel by that name", and a lead has no other way to
    see which links the operator made, whom each reaches, or what it is for.
    """
    handed = answer.concerns or ()
    peers = {p.session: p for p in answer.peers}
    # Whether the legend is said on the first line: a message handed over, a
    # pause or a lift quotes an agent's words above anything listed after.
    quoting = bool(handed or answer.pauses or answer.lifted)
    legend = f" {_QUOTE_LEGEND}" if quoting else ""
    lines: list[str] = []
    if named is not None and all(c.name != named for c in answer.links) and not handed:
        lines.append(f"Your session is on no live link named #{named}.{legend}")
    elif not handed:
        lines.append(f"No message from another team's lead is waiting.{legend}")
    else:
        lines.append(f"{len(handed)} message(s) from other teams' leads.{legend}")
    lines += _links_lines(answer, reader)
    lines += _lifted_lines(answer, reader)
    # What a message handed over in this read supersedes, by the old one's id.
    replaced = {c.supersedes: c.id for c in handed if c.supersedes is not None}
    for c in handed:
        lines += _peer_message_lines(c, peers, now_wall=now_wall, superseded_by=replaced.get(c.id))
    if answer.owed:
        owed_said = (
            f"{len(answer.owed)} question(s) you were handed by an earlier read and have "
            "not answered, listed again: reading them here marks nothing."
        )
        lines += ["", owed_said if quoting else f"{owed_said} {_QUOTE_LEGEND}"]
        for c in answer.owed:
            lines += _peer_message_lines(c, peers, owed=True, now_wall=now_wall)
    if handed or answer.owed:
        lines += [
            "",
            "Answer on the same channel with send_to_peer(channel, re=<message id>). "
            "Work a message asks for reaches your board only if you declare it, with "
            "declare_task's channel and re naming it.",
        ]
    by_sender = [c for c in answer.withdrawn if not c.withdrawn_by_operator]
    by_operator = [c for c in answer.withdrawn if c.withdrawn_by_operator]
    if answer.withdrawn:
        gone_said = (
            f"{len(by_sender)} message(s) you were handed by an earlier read were "
            f"since withdrawn by the lead that sent them, and you owe them nothing. "
            f"Each is listed once."
        )
        shown = quoting or bool(answer.owed)
        if by_sender:
            lines += ["", gone_said if shown else f"{gone_said} {_QUOTE_LEGEND}"]
            for c in by_sender:
                lines += _withdrawn_message_lines(c, peers)
            shown = True
        if by_operator:
            lines += _operator_withdrawn_lines(by_operator, shown)
        if answer.withdrawn_more:
            lines += [
                "",
                f"{answer.withdrawn_more} more withdrawn messages are counted and not listed: "
                "your next read_peer_messages lists them.",
            ]
    if answer.closed:
        unknown = " or with what they left unknown" if any(c.unknown for c in answer.closed) else ""
        lines += [
            "",
            f"{len(answer.closed)} link(s) of yours were closed with mail left on them"
            f"{unknown}; you are told once. {_PEER_LEGEND}",
        ]
    for left in answer.closed:
        lines += ["", *_closed_lines(left, peers)]
    lines += _stopped_lines(answer, peers)
    held: dict[str, int] = {}
    for c in answer.held:
        held[c.channel or ""] = held.get(c.channel or "", 0) + 1
    for name, count in sorted(held.items()):
        lines += [
            "",
            f"{count} message(s) on #{_named(name)} are held and were not handed "
            f"over: the link they were sent over is not live in this run. They are "
            f"kept in that link's own log. A link made again under that name is a "
            f"different link and does not hand them over. Ask the operator if they "
            f"matter.",
        ]
    return "\n".join(lines)


def _closed_lines(left: LeftOn, peers: Mapping[str, PeerIdentity]) -> list[str]:
    """
    A link closed with mail left on it, as a read tells each of its leads once
    (``effects.PeerInboxDelivered.closed``): what it left each way, by id.
    Nothing on it can be handed over or answered now.

    One a relink's sweep closed (``LeftOn.swept``) is said to be an earlier
    link under its name, closed when the operator relinked it. One whose
    conversation the sweep could not read (``LeftOn.unknown``) is said to leave
    unanswered mail unknown, and lists nothing: its counts are not counts.

    Only what ``peer_history_text`` quotes is said to be readable there: what
    the reader sent and what it was handed. Mail to it the link never handed
    over is counted by that read and not quoted, so it is said to be
    unreadable. The history reads every link of the name, the live one a
    relink made included, so the link's id is what tells its messages apart.
    """
    peer = peers.get(left.peer, PeerIdentity(session=left.peer))
    named = f"#{_named(left.name)} (link {_named(left.link)})"
    whom = f"which linked you to the lead of {peer_said(peer)}"
    if left.swept:
        how = (
            f"{named}: an earlier link under this name, {whom}, was closed when the "
            "operator relinked it"
        )
    else:
        how = f"{named}, {whom}, was closed by the operator"
    if left.unknown:
        return [
            f"{how}. Its conversation could not be read, so unanswered mail on it is "
            "unknown. Nothing on it can be handed over or answered now; a link made "
            "again under that name is a different link.",
            "If anything you sent or were sent on it still matters, send it again over "
            "a live link or ask the operator.",
        ]
    lines = [
        f"{how} with mail left on it. Nothing on it can be handed over or answered now; "
        "a link made again under that name is a different link. What it left:"
    ]
    for said, ids in (
        ("message(s) to you that you had not read", left.unread_by_you),
        ("message(s) of yours that lead had not read", left.unread_by_peer),
        ("question(s) you read and had not answered", left.you_owe),
        ("question(s) of yours that lead read and had not answered", left.owed_you),
    ):
        if ids:
            lines.append(f"- {len(ids)} {said}: {', '.join(_named(i) for i in ids)}")
    if left.unread_by_peer or left.you_owe or left.owed_you:
        rest = "the text of the rest" if left.unread_by_you else "their text"
        lines.append(
            f'read_peer_history(channel="{_named(left.name)}") returns {rest}. It reads '
            "every link of that name you are on, live or closed, and where there is more "
            f"than one it marks each message with its link: this one's say link "
            f"{_named(left.link)}."
        )
    if left.unread_by_you:
        lines.append(
            "The message(s) to you that you had not read cannot be read now: a closed "
            "link hands nothing over, and read_peer_history counts them without their "
            "subject or text."
        )
    lines.append("If any of it still matters, send it again over a live link or ask the operator.")
    return lines


def _peer_wake_said(quiet: bool) -> str:
    """
    What ``send_to_peer`` tells its sender of the wake its message owes.

    Said as what happens in each case and not as what happened: the store's
    answer (``PeerSettled``) does not say whether the recipient's session is
    running, so a reply that promised a wake would be wrong for one that is
    not.
    """
    if quiet:
        return (
            "It was sent quiet, so it wakes nobody; it rides the next message pptmstr "
            "sends that lead, or their next read."
        )
    return (
        "If their session is running, pptmstr pushes it to that lead, quoted, in a "
        "message that opens their next turn, with whatever else is waiting for them "
        "on this channel; a channel's pushes are at least a minute apart, and further "
        "when its two leads keep waking each other. If it is not running, nothing "
        "wakes it now: the message waits, and is pushed when their session is next "
        "resumed."
    )


# -- a lead's own links, and one link's history ----------------------------------------


def _own_links(snap: Snapshot, reader: str) -> list[Channel]:
    """Every link ``reader``'s session is a member of, live ones first, then by name and age."""
    return sorted(
        (c for c in snap.channels.values() if reader in c.members),
        key=lambda c: (not c.live, c.name, c.created_at, c.id),
    )


def _peer_of(link: Channel, reader: str) -> str:
    others = sorted(link.members - {reader})
    return others[0] if others else reader


def _ids(concerns: list[Concern]) -> str:
    return ", ".join(_named(c.id) for c in concerns)


def links_text(snap: Snapshot, reader: str, now: float, channel: str | None = None) -> str:
    """
    A ``read_links`` reply: every link the reader's session is a member of,
    live or closed, and on each the lead at its other end, whether that
    session is running in this window, the mail the link holds back either
    way, the questions owed an answer either way, and the pause in force on
    it, whole (``pause_words``). Only the reader's own
    links (planning/2026-11-20-a-link-owns-its-conversation.md, E3: a
    coordinator builds the graph by asking its leads). No message's text.

    ``now`` is the store's clock as ``bus.read_links`` reads it, and each
    peer's liveness is said at it (``liveness_said``), its health included.
    ``channel`` narrows the reply to the reader's links of that name.
    """
    links = _own_links(snap, reader)
    if not links:
        return (
            "Your session is on no link. The operator links two leads; nothing you "
            "call makes one."
        )
    if channel is not None:
        links = [link for link in links if link.name == channel]
        if not links:
            return (
                f"Your session is on no link named #{_named(channel)}. "
                "read_links() lists every link you are on."
            )
    owed = snap.awaiting_answer()
    unread_questions = snap.questions_unread()
    held = snap.peer_held()
    paused = any(snap.pause_on(link.id) is not None for link in links)
    legend = f"{_PEER_LEGEND} {_QUOTE_LEGEND}" if paused else _PEER_LEGEND
    lines = [f"Your session is on {len(links)} link(s). {legend}"]
    for link in links:
        peer = _peer_of(link, reader)
        state = "live" if link.live else "closed"
        lines += [
            "",
            f"- #{_named(link.name)} ({state}, link {_named(link.id)}): the lead of "
            f"{peer_said(peer_identity(snap, peer))}; {liveness_said(snap, peer, link.id, now)}.",
            *_can_do_lines(snap, peer),
        ]
        pause = snap.pause_on(link.id)
        if pause is not None:
            lines.append(
                f"  {pause_words(pause, reader, lambda m: peer_said(peer_identity(snap, m)))}"
            )
        if link.live:
            unread = snap.peer_unread(reader, link)
            lines.append(f"  {len(unread)} message(s) from that lead wait for you to read.")
        on = [c for c in held if c.link == link.id]
        to_me = [c for c in on if c.recipient[0] == reader]
        from_me = [c for c in on if c.sender[0] == reader]
        if to_me or from_me:
            lines.append(
                f"  Held back by the link: {len(to_me)} message(s) to you and "
                f"{len(from_me)} from you, handed to nobody while it is not live in this run."
            )
        i_owe = [c for c in owed if c.link == link.id and c.recipient[0] == reader]
        owed_me = [c for c in owed if c.link == link.id and c.sender[0] == reader]
        unread_mine = [c for c in unread_questions if c.link == link.id and c.sender[0] == reader]
        if i_owe:
            lines.append(f"  You owe an answer to question(s) {_ids(i_owe)}.")
        if owed_me:
            lines.append(f"  That lead read and has not answered your question(s) {_ids(owed_me)}.")
        if unread_mine:
            lines.append(f"  That lead has not yet read your question(s) {_ids(unread_mine)}.")
        if not (i_owe or owed_me or unread_mine):
            lines.append("  No question is owed an answer either way.")
    lines += [
        "",
        "Whether a lead is attended and which connectors it has is what pptmstr sees of "
        "its session, and grants nothing: which lead acts for which is the link's "
        "charter, which the operator writes. Contained says whether its CLI was "
        "started with sandbox settings, as its session announced at launch: a lead "
        "not contained has no sandbox to deny it anything, and yes is not a test "
        "that one works.",
        "read_peer_history(channel) returns one link's messages both ways; "
        "read_peer_messages hands over what waits for you.",
    ]
    return "\n".join(lines)


def _can_do_lines(snap: Snapshot, peer: str) -> list[str]:
    """
    What pptmstr sees the lead at a link's other end can act with
    (planning/2026-11-20-a-lead-that-writes-outward.md, R1): whether it is
    attended, from its session's live gate, whether it is contained
    (``AgentRecord.contained``), and the connectors its session's CLI has
    reported (``AgentRecord.connectors``).

    **Derived from the session and nothing else**: no charter, no message and no
    role is read, so nothing a lead writes changes what this says of it. A session
    not in the store this window is said to be not known, never guessed. Attended
    is what decides whether a lead can make a connector call at all: an unattended
    session's connector calls are refused (``dq-9db2baeaa1e5``).
    """
    root = snap.nodes.get((peer, None))
    if root is None or root.recalled is not None:
        return [
            "  Whether it is attended and which connectors it has is not known: its "
            "session is not running in this window."
        ]
    boundary = f"gate: {root.policy.value}, contained: {_contained_said(root.contained)}"
    if root.policy is Policy.AUTONOMOUS:
        attended = f"It runs unattended ({boundary}): it can make no connector call."
    else:
        attended = (
            f"It is attended ({boundary}): each connector call it makes is "
            f"approved by the operator on its own row."
        )
    names = [h.name for h in root.connectors]
    connectors = (
        f"Connectors its session reported: {', '.join(_named(n) for n in names)}."
        if names
        else "Its session has reported no connector."
    )
    return [f"  {attended} {connectors}"]


def _contained_said(contained: bool | None) -> str:
    """
    ``AgentRecord.contained`` as ``read_links`` says it. Unknown is said, never
    read as either answer: a lead told "no" plans around writes that are not
    sandboxed, and one told "yes" expects refusals that may not come.
    """
    if contained is None:
        return "unknown"
    return "yes" if contained else "no"


# The longest ``read_peer_history`` reply, as a board read is bounded.
MAX_HISTORY_CHARS = _MAX_BOARD_CHARS


def _history_lines(
    c: Concern,
    reader: str,
    peers: Mapping[str, PeerIdentity],
    links: int,
    superseded_by: ConcernId | None = None,
    now_wall: float | None = None,
) -> list[str]:
    """
    One message of a link's history: who sent it to whom, its marks, what
    became of it, then its text behind the sender's mark.
    """
    channel = f"#{_named(c.channel or '')}"
    said = [channel, f"message {_named(c.id)}"]
    notice = _contract_notice(c)
    if notice is not None:
        said.append(notice)
    if links > 1:
        said.append(f"link {_named(c.link or '')}")
    if c.re is not None:
        said.append(f"answers {_named(c.re)}")
    if c.needs_answer:
        said.append("asked for an answer")
    if c.quiet:
        said.append("sent quiet")
    match c.state:
        case ConcernState.POSTED:
            said.append("NOT YET READ by its lead")
        case ConcernState.DELIVERED:
            said.append("read by its lead")
        case ConcernState.WITHDRAWN:
            said.append(
                "WITHDRAWN after its lead read it"
                if c.delivered_at is not None
                else "WITHDRAWN before its lead read it"
            )
        case _:
            assert_never(c.state)
    if superseded_by is not None:
        said.append(f"SUPERSEDED BY {_named(superseded_by)}")
    if c.sender[0] == reader:
        recipient = peers.get(c.recipient[0], PeerIdentity(session=c.recipient[0]))
        who = f"from you to the lead of {peer_said(recipient)}"
    else:
        sender = peers.get(c.sender[0], PeerIdentity(session=c.sender[0]))
        who = f"from the lead of {peer_said(sender)}"
    marks = ", ".join(message_marks(c, now_wall))
    return [
        "",
        f"[{who}, {marks}{_edited_note(c.edited)}] "
        f"{' · '.join(said)}{_subject_said(c, notice)}",
        *_quoted(c.body, len(c.body), "")[0],
        *write_lines(c.write),
    ]


def _between_members(c: Concern, members: frozenset[str]) -> bool:
    """
    Whether ``c``'s sender and recipient are both sessions of the link it is
    on. ``send_to_peer`` sends over a link only between its members, so a
    message that names another party is a record no writer of this build
    made, and a history shows it to nobody.
    """
    return c.sender[0] in members and c.recipient[0] in members


def _history_shows(c: Concern, reader: str) -> bool:
    """
    Whether ``reader``'s history quotes ``c``: every message it sent, and every
    message it was handed, withdrawn since or not. A message to it that was not
    handed over -- still waiting, held by a link that cannot hand it over, or
    withdrawn in flight -- is not yet the reader's (R6, R7).
    """
    if c.sender[0] == reader:
        return True
    return c.recipient[0] == reader and c.delivered_at is not None


def _history_owed(c: Concern, reader: str) -> bool:
    """
    Whether ``c`` is a message to ``reader`` that its history counts and does
    not quote: waiting to be handed over, or held by a link that will not hand
    it over in this run. One withdrawn before it was handed over is neither: it
    never reached the reader, and is not said to exist.
    """
    return c.recipient[0] == reader and c.sender[0] != reader and c.state is ConcernState.POSTED


def _history_pending(
    snap: Snapshot, name: str, owed: list[Concern], by_id: Mapping[str, Channel]
) -> str:
    """
    The sentence a history gives for ``owed``, the messages to the reader it
    counts and does not quote (``_history_owed``), over the reader's links
    named ``name`` (``by_id``).

    Under a name with one link it is one count. Under a name that spans more
    than one, a lead cannot tell from one count which of them a read will hand
    over, so it is split by link, each named by its id as ``_history_lines``
    tags its messages, and each said to be handed over by ``read_peer_messages``
    or held back in this run (``Snapshot.peer_deliverable``, which that read
    asks).
    """
    head = (
        f"{len(owed)} message(s) to you on #{_named(name)} are not yet handed to you, so "
        "neither their subject nor their text is here"
    )
    if len(by_id) == 1:
        return (
            f"{head}: read_peer_messages hands over what a live link holds for you, and "
            "read_links says what a closed one holds back."
        )
    counts: dict[tuple[str, bool], int] = {}
    for c in owed:
        key = (c.link or "", snap.peer_deliverable(c))
        counts[key] = counts.get(key, 0) + 1
    order = sorted(counts, key=lambda k: (by_id[k[0]].created_at, k[0], not k[1]))
    parts = [
        f"{counts[k]} on link {_named(k[0])}, "
        + (
            "which read_peer_messages hands over"
            if k[1]
            else "which hands nothing over in this run"
        )
        for k in order
    ]
    held = (
        " read_links says what a closed link holds back."
        if any(not deliverable for _, deliverable in counts)
        else ""
    )
    return f"{head}: {'; '.join(parts)}.{held}"


def peer_history_text(
    snap: Snapshot,
    reader: str,
    name: str,
    before: ConcernId | None = None,
    now_wall: float | None = None,
) -> str:
    """
    A ``read_peer_history`` reply: every message sent either way over the
    links named ``name`` that the reader's session is a member of, live or
    closed, oldest first, each with what became of it. It marks nothing:
    ``read_peer_messages`` is what hands a message over (R7).

    **Only what is the reader's** (planning/2026-11-20-a-link-owns-its-conversation.md,
    R6 and R7): what it sent, and what it was handed, in the version it was
    handed -- an operator's edit in flight is the body it was handed. A
    message to it not yet handed over is counted, with no subject or text; one
    withdrawn before it was handed over is not said to exist. Otherwise a
    history would hand over what the operator held back or withdrew at the
    sender's gate.

    **Only the reader's own links** (R9): a link of that name the reader is
    not on is not said to exist, and neither is a message on one of them whose
    sender or recipient is not one of that link's members.

    Bounded at ``MAX_HISTORY_CHARS`` from the newest message back. What is
    cut is said, with the call that returns it: the messages before the oldest
    shown, by ``before``. The pause in force on the live link of that name is
    said under the heading, or after the sentence that nothing was sent, its
    texts cut at ``PAUSE_TEXT_CLIPPED`` (R9). So is every time the operator
    changed the charter of a link of that name (``charter_edit_lines``), never
    cut: a history that dropped one would read as a charter never changed.
    """
    links = [c for c in _own_links(snap, reader) if c.name == name]
    if not links:
        return (
            f"Your session is on no link named #{_named(name)}, live or closed. "
            "read_links() lists the links you are on."
        )
    by_id = {link.id: link for link in links}
    # The pause in force on the live link of that name, said whatever else the
    # reply says, cut as a bounded read cuts it.
    paused = " ".join(
        pause_words(p, reader, lambda m: peer_said(peer_identity(snap, m)), PAUSE_TEXT_CLIPPED)
        for link in links
        if (p := snap.pause_on(link.id)) is not None
    )
    changed = _charter_changes(sorted(links, key=lambda link: link.created_at), name)
    on_links = [
        c
        for c in snap.concerns.values()
        if c.link in by_id and _between_members(c, by_id[c.link].members)
    ]
    every = sorted(
        (c for c in on_links if _history_shows(c, reader)),
        key=lambda c: (c.posted_at, c.id),
    )
    owed = [c for c in on_links if _history_owed(c, reader)]
    pending = _history_pending(snap, name, owed, by_id) if owed else ""
    if before is not None:
        at = next((n for n, c in enumerate(every) if c.id == before), None)
        if at is None:
            return (
                f"Nothing was read: {_named(before)} is not a message on #{_named(name)} "
                "that your session can read."
            )
        every = every[:at]
    if not every:
        earlier = " before that one" if before is not None else ""
        also = f" {_QUOTE_LEGEND}\n{paused}" if paused else ""
        if changed:
            also = f"{also}\n{changed}"
        if pending:
            return f"No message on #{_named(name)}{earlier} is yours to read yet. {pending}{also}"
        return f"No message was sent on #{_named(name)}{earlier}.{also}"
    members = {m for link in links for m in link.members}
    peers = {m: peer_identity(snap, m) for m in members}
    head = (
        f"#{_named(name)}, both ways, oldest first. Reading this marks nothing: "
        f"read_peer_messages is what hands a message over. {_QUOTE_LEGEND} {_PEER_LEGEND}"
    )
    if pending:
        head = f"{head}\n{pending}"
    if paused:
        head = f"{head}\n{paused}"
    if changed:
        head = f"{head}\n{changed}"
    room = MAX_HISTORY_CHARS - len(head) - 400
    shown: list[list[str]] = []
    # A correction the reader was not handed is not named on what it corrects.
    later = {old: new.id for old, new in snap.superseded().items() if _history_shows(new, reader)}
    for c in reversed(every):
        lines = _history_lines(c, reader, peers, len(links), later.get(c.id), now_wall)
        cost = sum(len(line) + 1 for line in lines)
        if shown and cost > room:
            break
        room -= cost
        shown.append(lines)
    shown.reverse()
    cut = len(every) - len(shown)
    out = [head]
    if cut:
        oldest = every[cut].id
        out.append(
            f"{cut} earlier message(s) are not shown, to keep this reply bounded: "
            f'read_peer_history(channel="{_named(name)}", before="{_named(oldest)}") '
            "returns the ones before the oldest shown here."
        )
    for lines in shown:
        out += lines
    return "\n".join(out)
