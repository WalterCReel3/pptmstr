"""
The words of a ``read_pending`` reply: ``pending.Pending`` as the lead reads it
(``planning/2026-11-20-a-lead-reads-what-is-pending.md``, R1-R5).

**Five sections, every one present, in R2's order.** An empty section is said by
name, as the digest's slots are, because a section left out reads as one that
does not exist.

**Ids and counts, never a body (R1).** Unread mail is a count per link, an
unread command end and an unread answer are ids; what the lead has not been
handed is not shown, so this reply hands nothing over and every section names
the call that does. The subjects shown are of questions the lead has already
read or itself sent, and the questions of the lead's own decisions: each is an
agent's words, clipped at ``SUBJECT_CHARS`` and put between quotes
(``between_quotes``), under the legend every reply that quotes uses (R5). A
command's string is not shown at all: ``read_commands`` shows it.

**Bounded (R3).** Each list shows at most ``MAX_LISTED`` entries, oldest first,
and says how many more there are and which call returns them. A lead on another
team is named by its session alone (``peer_text`` without card or project), so
no line grows with a card's title; ``read_links`` names it in full. With every
list full and every quoted field at its worst, the reply stays under
``replies._MAX_BOARD_CHARS``, which ``tests/test_pending.py`` holds it to.

Pure: no SDK, no UI, no clock, no IO.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TypeVar, assert_never

from .channels.records import THE_OPERATOR, WITHDRAW_PEER_TOOL, Channel, MoveOwner, WhoseMove
from .channels.text import (
    PAUSE_TEXT_CLIPPED,
    lift_words,
    liveness_said,
    pause_words,
    unhealthy_said,
)
from .effects import between_quotes, peer_identity, peer_text
from .gate.tools import PEER_DECISION_TOOL, PEER_MESSAGE_TOOL
from .model import AbandonedCall, Answered, ForwardedBehind, NodeId, Snapshot, wait_said
from .pending import Aged, Asked, LinkLine, Newer, Pending, SpacedWake, Unread, VersionNote
from .replies import _QUOTE_LEGEND, _age, _argument, _named

# How many entries one list shows before it counts the rest.
MAX_LISTED = 5

# How much of a subject or a decision's question a line shows.
SUBJECT_CHARS = 100

# The words every surface opens a version's changed-after-confirmation clause
# with: the retrospective's §3 row 4, which must never read as routine churn.
CHANGED_AFTER_CONFIRMATION = "CHANGED AFTER CONFIRMATION"

T = TypeVar("T")


def version_words(note: VersionNote, session: Callable[[str], str]) -> str:
    """
    What a surface says of a version beyond its name and number
    (``pending.version_note``), its clauses joined by "; ": its status, then
    ``CHANGED_AFTER_CONFIRMATION`` when it is, then the earlier version its bytes
    equal, then where a forwarded one was first published. ``session`` names a
    session as the surface names one.
    """
    said = ["confirmed" if note.confirmed else "provisional"]
    if note.changed_after_confirmation:
        than = (
            "an earlier confirmed version"
            if note.latest_confirmed is None
            else f"v{note.latest_confirmed}, the latest confirmed"
        )
        said.append(
            f"{CHANGED_AFTER_CONFIRMATION}: it differs from {than}, in a file's "
            "bytes or in which files it holds by name (a rename counts)"
        )
    if note.same_bytes_as is not None:
        if note.confirms:
            where = " at the origin" if note.first is not None else ""
            said.append(
                f"confirmed{where}: the same bytes as v{note.same_bytes_as}, "
                "which was provisional"
            )
        else:
            said.append(f"the same bytes as v{note.same_bytes_as}")
    if note.first is not None:
        first = note.first
        said.append(
            f"first published by session {session(first.publisher[0])} on "
            f"#{_named(first.channel)} as v{first.version}, forwarded through "
            f"{note.hops} link(s)"
        )
    return "; ".join(said)


def newer_words(snap: Snapshot, newer: Newer, session: Callable[[str], str]) -> str:
    """
    A contract version newer than the lead last read, for a lead: which, what
    it read before, what the version is (``version_words``) and the call that
    reads it.
    """
    s = newer.standing
    link = snap.channels.get(s.link)
    name = _named(link.name if link is not None else s.link)
    read = "you have not read a version" if s.read is None else f"you last read v{s.read}"
    return (
        f"#{name}: contract {_named(s.name)}@v{s.latest} ({version_words(newer.note, session)}); "
        f"{read}. read_contract(channel={_argument(name)}, name={_argument(_named(s.name))}) "
        "reads it."
    )


def behind_words(snap: Snapshot, behind: ForwardedBehind) -> str:
    """
    A forward of the lead's whose source has a later version
    (``Snapshot.forwarded_behind``), in ``bus._forwarding_behind``'s terms, with
    the call that forwards the later one.
    """
    names = {
        k: _named(c.name if (c := snap.channels.get(k)) is not None else k)
        for k in (behind.source, behind.target)
    }
    source, target = names[behind.source], names[behind.target]
    return (
        f"#{target} holds {_named(behind.name)} forwarded from #{source} up to its "
        f"v{behind.forwarded}, and #{source} now has v{behind.latest}; the lead at the "
        f"other end of #{target} is not told until it is forwarded: "
        f"forward_contract(from_link={_argument(source)}, name={_argument(_named(behind.name))}, "
        f"version={behind.latest}, to_link={_argument(target)})."
    )


def _clipped(text: str) -> str:
    """An agent's sentence, clipped and between quotes; a cut is said outside them."""
    if len(text) <= SUBJECT_CHARS:
        return between_quotes(text)
    return f"{between_quotes(text[:SUBJECT_CHARS])} (cut at {SUBJECT_CHARS} characters)"


def _session(snap: Snapshot, session_id: str) -> str:
    return peer_text(peer_identity(snap, session_id), title_chars=0, project=False)


def _link(link: Channel) -> str:
    return f"#{_named(link.name)}"


def _listed(heading: str, items: Sequence[T], line: Callable[[T], str], rest: str) -> list[str]:
    """
    ``heading`` with the count, then at most ``MAX_LISTED`` lines, then how many
    more there are and ``rest``, the call that returns them. Nothing at all for
    an empty list: the section says it is empty in one sentence of its own.
    """
    if not items:
        return []
    lines = [f"  {heading} ({len(items)}):"]
    lines += [f"  - {line(item)}" for item in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lines.append(f"  - and {len(items) - MAX_LISTED} more; {rest}")
    return lines


def _owed_by_you(snap: Snapshot, p: Pending) -> list[str]:
    def owed(a: Aged) -> str:
        c = a.concern
        return (
            f"{_named(c.id)} on #{_named(c.channel or '')} from {_session(snap, c.sender[0])}, "
            f"handed to you {_age(a.age)} ago: {_clipped(c.subject)}"
        )

    def unread(u: Unread) -> str:
        return (
            f"{_link(u.link)}: {u.count} message(s) ({u.asking} need(s) an answer, "
            f"{u.quiet} quiet); read_peer_messages(channel={_argument(_named(u.link.name))}) hands "
            f"them over."
        )

    def withdrawn(a: Aged) -> str:
        c = a.concern
        return (
            f"{_named(c.id)} on #{_named(c.channel or '')} from {_session(snap, c.sender[0])}: "
            f"{_clipped(c.subject)}"
        )

    body = (
        _listed(
            "Questions you were handed and have not answered",
            p.owed,
            owed,
            "read_peer_messages() lists every one again.",
        )
        + _listed(
            "Links with mail waiting for you to read",
            p.unread,
            unread,
            "read_links() counts each link's.",
        )
        + _listed(
            "Messages withdrawn after you read them, not yet told",
            p.withdrawn,
            withdrawn,
            "read_peer_messages() tells you of each.",
        )
        + _listed(
            "Contract versions newer than you last read",
            p.contracts,
            lambda n: newer_words(snap, n, lambda s: _session(snap, s)),
            "read_contract(channel=...) lists each link's contracts.",
        )
        + _listed(
            "Contracts you forwarded whose source has a later version",
            p.forwarded,
            lambda f: behind_words(snap, f),
            "read_contract(channel=...) on either link says each again.",
        )
    )
    if not body:
        return [
            "OWED BY YOU: nothing. No question waits for your answer, no mail waits "
            "on a live link, no withdrawal is untold, no contract version waits for "
            "your read and nothing you forwarded is behind its source."
        ]
    return ["OWED BY YOU:", *body]


def _owed_to_you(snap: Snapshot, p: Pending) -> list[str]:
    def asked(a: Asked) -> str:
        c = a.concern
        running = "its session is running" if a.peer_running else "its session is not running"
        state = (
            f"read {_age(a.age)} ago and not answered"
            if a.handed
            else f"sent {_age(a.age)} ago and not yet read"
        )
        return (
            f"{_named(c.id)} on #{_named(c.channel or '')} to {_session(snap, c.recipient[0])} "
            f"({running}), {state}: {_clipped(c.subject)}"
        )

    body = _listed(
        "Your questions owed an answer",
        p.asked,
        asked,
        'read_peer_history(channel="...") shows every message on a link.',
    )
    if not body:
        return ["OWED TO YOU: nothing. No question you sent waits for an answer."]
    return ["OWED TO YOU:", *body]


def _by(asker: NodeId, session_id: str) -> str:
    """Who asked a command or raised a decision, as the lead reads it."""
    if asker == (session_id, None):
        return "asked by you"
    return f"asked by your agent {_named(asker[1] or '')}"


def _the_operators(snap: Snapshot, p: Pending) -> list[str]:
    def wake(h: SpacedWake) -> str:
        whose = "yours" if h.session == p.session_id else f"{_session(snap, h.session)}'s"
        return (
            f"{_link(h.link)}: {whose}, spaced {_age(h.wait)} more; the link's leads keep "
            f"waking each other, and the operator's act on it ends the spacing."
        )

    def abandoned(c: AbandonedCall) -> str:
        return (
            f"{_named(c.approval.tool_name)}, {_by(c.node, p.session_id)}, waited "
            f"{wait_said(c.waited)} with nobody answering and its wait ended {c.ended_said}; "
            f"{c.outcome_said}, so {_remake_said(c)}: {_clipped(c.approval.summary)}"
        )

    health = unhealthy_said(snap.unhealthy_calls(p.session_id))
    body = (
        _listed(
            "Your session's calls whose wait at the gate ended unanswered, until the "
            "operator acknowledges them",
            snap.abandoned_by(p.session_id),
            abandoned,
            "the operator's queue shows every one.",
        )
        + _listed(
            "Your session's commands asked or running",
            p.commands_open,
            lambda c: f"{_named(c.id)}, {_by(c.asker, p.session_id)}: {c.state.value}",
            "read_commands() lists every one.",
        )
        + _listed(
            "Your session's commands ended whose end its asker has not read",
            p.commands_unread,
            lambda c: (
                f"{_named(c.id)}, {_by(c.asker, p.session_id)}: "
                f"read_commands(command_id={_argument(_named(c.id))}) reads it"
            ),
            "read_commands() lists every one.",
        )
        + _listed(
            "Your session's commands ended with no record of whether the end was read",
            p.commands_unknown,
            lambda c: (
                f"{_named(c.id)}, {_by(c.asker, p.session_id)}: recorded by an older build; "
                f"read_commands(command_id={_argument(_named(c.id))}) reads it"
            ),
            "read_commands() lists every one.",
        )
        + _listed(
            "Your session's decisions open",
            p.decisions_open,
            lambda d: f"{_named(d.id)}, {_by(d.asker, p.session_id)}: {_clipped(d.question)}",
            "read_decisions() lists every one.",
        )
        + _listed(
            "Your session's decisions the operator ended that their asker has not read",
            p.decisions_unread,
            lambda d: (
                f"{_named(d.id)}, {_by(d.asker, p.session_id)}: "
                f"{'answered' if isinstance(d.outcome, Answered) else 'dismissed'}; "
                f"read_decisions(decision_id={_argument(_named(d.id))}) reads it"
            ),
            "read_decisions() lists every one.",
        )
        + _listed(
            "Decisions open that the lead across one of your links raised on it",
            p.decisions_across,
            lambda d: (
                f"{_named(d.id)} on #{_named(d.channel or '')} by {_session(snap, d.session_id)}"
            ),
            "read_decisions() lists every one.",
        )
        + _listed(
            "Decisions the lead across one of your links raised on it that the operator "
            "answered or dismissed and you have not been told of",
            p.decisions_across_ended,
            lambda d: (
                f"{_named(d.id)} on #{_named(d.channel or '')} by {_session(snap, d.session_id)}: "
                f"{'answered' if isinstance(d.outcome, Answered) else 'dismissed'}; "
                f"read_decisions(decision_id={_argument(_named(d.id))}) reads it"
            ),
            "read_decisions() lists every one.",
        )
        + _listed(
            "Wakes spaced on your links in backoff",
            p.wakes_spaced,
            wake,
            "the operator's queue shows every one.",
        )
    )
    if not body:
        return [
            "THE OPERATOR'S: nothing. No command or decision of your session is open "
            "or unread, no decision the lead across one of your links raised on it is "
            "open, or answered or dismissed without your being told, no wake is spaced in "
            "backoff on them, and no call of yours was given up at the gate."
        ]
    head = "THE OPERATOR'S:" if health is None else f"THE OPERATOR'S: your session is {health}."
    return [head, *body]


def _remake_said(call: AbandonedCall) -> str:
    """
    What the model is told to do about a call whose wait ended unanswered. One
    the CLI did not run can be made again as it was; one that may have run may
    do its work twice, so it is checked first, by the read that shows it where
    pptmstr has one.
    """
    if call.ran is False:
        return "make it again if it is still wanted"
    check = "check whether it took effect before making it again"
    tool = call.approval.tool_name
    if tool in (PEER_MESSAGE_TOOL, WITHDRAW_PEER_TOOL):
        return f'{check} (read_peer_history(channel="...") shows what the link holds)'
    if tool == PEER_DECISION_TOOL:
        return f"{check} (read_decisions() lists your session's decisions)"
    if tool == _BUS_PREFIX + "request_command":
        return f"{check} (read_commands() lists your session's commands)"
    if tool.startswith(_BUS_PREFIX) and (tool.endswith("_task") or tool.endswith("_concern")):
        return f"{check} (read_board() shows the board)"
    return check


# The prefix every pptmstr bus tool's name has, as the CLI names it.
_BUS_PREFIX = PEER_MESSAGE_TOOL.rsplit("__", 1)[0] + "__"


def _move(snap: Snapshot, move: WhoseMove, session_id: str) -> str:
    match move.owner:
        case MoveOwner.OPERATOR:
            return "the operator's move"
        case MoveOwner.MEMBER:
            if move.session == session_id:
                return "your move"
            return f"{_session(snap, move.session or '')}'s move"
        case MoveOwner.UNREACHABLE:
            if move.session == session_id:
                return "your move, and your session is not running"
            # That its session is not running, and how it stopped, is the
            # line's "That lead:" clause (``channels.text.liveness_said``).
            return f"{_session(snap, move.session or '')}'s move"
        case MoveOwner.PAUSED:
            assert move.pause is not None
            owner = move.pause.owner
            if owner is THE_OPERATOR:
                return "paused, and the operator says when it resumes"
            if owner == session_id:
                return "paused, and you say when it resumes"
            return f"paused, and {_session(snap, owner)} says when it resumes"
        case MoveOwner.IDLE:
            return "nobody's move"
        case _:
            assert_never(move.owner)


def _your_links(snap: Snapshot, p: Pending, now: float) -> list[str]:
    def link(line: LinkLine) -> str:
        # A5: what pptmstr's records say of the lead across the link, after
        # everything else the line says, and the one place the line says
        # whether that lead's session runs.
        return f"{_link_said(line)} That lead: {liveness_said(snap, line.peer, line.link.id, now)}."

    def _link_said(line: LinkLine) -> str:
        state = "live" if line.link.live else "closed"
        said = (
            f"{_link(line.link)} ({state}) to {_session(snap, line.peer)}: "
            f"{_move(snap, line.move, p.session_id)}"
        )
        if line.held_to_you or line.held_from_you:
            said += (
                f"; held back by the link: {line.held_to_you} to you, "
                f"{line.held_from_you} from you"
            )
        # R9: the pause in force is said whoever's move it is, cut as every
        # quoted field of this reply is.
        pause = snap.pause_on(line.link.id)
        if pause is None:
            return said + "."
        named = pause_words(pause, p.session_id, lambda m: _session(snap, m), PAUSE_TEXT_CLIPPED)
        return f"{said}. {named}"

    body = _listed("Your links", p.links, link, "read_links() lists every one.")
    lifted = _lifts_untold(snap, p)
    if not body:
        return [
            "YOUR LINKS: none. Your session is on no live link, and no closed one " "holds mail.",
            *lifted,
        ]
    return ["YOUR LINKS:", *body, *lifted]


def _lifts_untold(snap: Snapshot, p: Pending) -> list[str]:
    """
    R11: a lift is told on a member's next read, and a lift orders no wake
    (R8), so this read mentions each one ``p``'s lead is still to be told of.
    It mentions without telling: ``read_pending`` marks nothing (R1), and
    ``read_peer_messages`` is the read that marks it told.
    """
    untold = snap.lifts_untold_to(p.session_id)
    if not untold:
        return []
    return [
        f"{len(untold)} lifted pause(s) on your links you have not been told of; "
        "read_peer_messages() tells you and marks you told, and this reply marks nothing:",
        *(
            f"  - {_link(snap.channels[lid])}: "
            f"{lift_words(pause, p.session_id, lambda m: _session(snap, m), PAUSE_TEXT_CLIPPED)}"
            for lid, pause in untold[:MAX_LISTED]
        ),
        *(
            [f"  ... and {len(untold) - MAX_LISTED} more; read_peer_messages() tells them."]
            if len(untold) > MAX_LISTED
            else []
        ),
    ]


def _your_inbox(p: Pending) -> list[str]:
    if not p.inbox:
        return ["YOUR INBOX: empty. No concern from your team waits for you."]
    return [f"YOUR INBOX: {p.inbox} concern(s) from your team wait; read_inbox() returns them."]


def pending_text(snap: Snapshot, p: Pending, now: float) -> str:
    """
    A ``read_pending`` reply for ``p``, which must be ``pending.pending`` of
    ``snap``; ``snap`` is read to name sessions and for the pause in force on
    each link listed (``Snapshot.pause_on``). Says that it marked nothing
    read, and what each empty section means.

    ``now`` is the instant ``p`` was taken at, on the store's clock, and each
    link listed says at it what pptmstr's records show of the lead across it
    (``channels.text.liveness_said``).
    """
    paused = any(snap.pause_on(line.link.id) is not None for line in p.links[:MAX_LISTED]) or bool(
        snap.lifts_untold_to(p.session_id)
    )
    quoted = bool(p.owed or p.withdrawn or p.asked or p.decisions_open or paused)
    legend = f" {_QUOTE_LEGEND}" if quoted else ""
    lines = [
        "What waits on you now, across your links, commands and decisions. This "
        "reply marks nothing read: what it counts is handed over only by the call "
        f"each section names.{legend}",
        "",
        *_owed_by_you(snap, p),
        "",
        *_owed_to_you(snap, p),
        "",
        *_the_operators(snap, p),
        "",
        *_your_links(snap, p, now),
        "",
        *_your_inbox(p),
    ]
    return "\n".join(lines)
