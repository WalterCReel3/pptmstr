"""
The one line a message of pptmstr's to a session is folded to in the
transcript (``planning/archive/2026-12-14-every-pptmstr-message-folds.md``).

A message is folded because the place that writes it hands it over as a
``FoldedText``, never because of how its text begins. The summary is built here from
structured fields alone -- a channel's name, counts, and the kinds of what
arrived -- and never from a word an agent or the operator wrote (a card's title,
a message's subject or body, a decision's or command's text), so a summary can
only ever be pptmstr speaking. The session is sent the text, whole.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .channels.records import ChannelId
from .effects import PeerInboxDelivered, SessionWoken, WakeReason
from .intents import MailCarried
from .model import Snapshot

SUMMARY_CHARS = 120
"""The most a summary is, ``…`` included."""

RETRY_SUMMARY = "rate limit reset; continuing"
ANSWER_ASKED_SUMMARY = "the operator asks you to answer a question"


class FoldedText(str):
    """
    A message of pptmstr's to a session: the text the session is sent, whole, which
    is the string itself, carrying ``summary``, the line the transcript shows it as
    until the operator opens it.

    A ``str`` so that it travels wherever a message does (``SessionPool.wake``,
    ``AgentSession.wake``, a held and resent text) without any of them changing,
    and compares equal to the text it holds. What is built from it with a string
    operation is a plain ``str``, which is written unfolded: a summary is never
    carried onto text it was not built for.
    """

    summary: str

    def __new__(cls, text: str, summary: str) -> FoldedText:
        folded = super().__new__(cls, text)
        folded.summary = summary
        return folded


def clip(summary: str) -> str:
    """``summary`` cut to ``SUMMARY_CHARS`` with ``…``, on one line."""
    one = " ".join(summary.split())
    return one if len(one) <= SUMMARY_CHARS else one[: SUMMARY_CHARS - 1] + "…"


def charter_summary(channel: str) -> str:
    """The summary of the notice a member lead is sent when ``channel``'s charter is edited."""
    return clip(f"charter of #{_name(channel)} edited")


def question_summary(channel: str) -> str:
    """The summary of the operator's ask that a lead answer a question on ``channel``."""
    return clip(f"{ANSWER_ASKED_SUMMARY} on #{_name(channel)}")


def push_summary(
    snap: Snapshot,
    wakes: Sequence[SessionWoken],
    views: Mapping[ChannelId, PeerInboxDelivered],
    carried: Sequence[MailCarried],
) -> str:
    """
    The summary of a push written for ``wakes``, which carried ``carried``
    (``waketext.push_message``) out of the links' ``views``: what each link
    carried (messages, and how many need an answer; withdrawals, stops, runs
    again, a lifted pause, decisions raised on it), then what the wakes alone
    tell (a closed link, questions still owed on a link, a check-in, a wait, a
    decision answered or dismissed, a command ended, a concern to read). Pure,
    and read from the objects the push was written from and not from its text.
    """
    parts: list[str] = []
    told_on = {c.link_id for c in carried if c.woke}
    superseded = snap.superseded()
    for c in carried:
        where = f" on {_link(snap, c.link_id)}"
        # As the push's text counts them: a message a later one supersedes is
        # quoted as a pointer to its replacement and is not one that waits.
        counted = {m for m in c.messages if m not in superseded}
        if counted:
            asking = _needing_answers(views.get(c.link_id), counted)
            said = f"{_n(len(counted), 'message')}{where}"
            if asking:
                said += f" ({asking} {'needs' if asking == 1 else 'need'} an answer)"
            parts.append(said)
        if c.withdrawn:
            parts.append(f"{_n(len(c.withdrawn), 'message')}{where} withdrawn")
        if c.stops:
            parts.append(f"{_leads(len(c.stops))}{where} stopped")
        if c.again:
            parts.append(f"{_leads(len(c.again))}{where} running again")
        if c.lifted is not None:
            parts.append(f"pause{where} lifted")
        if c.decisions:
            parts.append(f"{_n(len(c.decisions), 'decision')}{where} raised")
    seen: set[tuple[WakeReason, str]] = set()
    counts: dict[WakeReason, int] = {}
    for wake in wakes:
        key = (wake.reason, wake.subject_id)
        if key in seen:
            continue
        seen.add(key)
        link = snap.channels.get(wake.subject_id)
        match wake.reason:
            case WakeReason.PEER_MESSAGE:
                if link is None:
                    parts.append("a message from a linked lead")
                elif not link.live:
                    parts.append(f"{_link(snap, wake.subject_id)} closed")
                elif owing := snap.peer_owing(wake.session_id, link):
                    parts.append(f"{_n(len(owing), 'question')} owed on {_link(snap, link.id)}")
            case WakeReason.PEER_STOPPED:
                if wake.subject_id not in told_on:
                    parts.append(f"lead on {_link(snap, wake.subject_id)} stopped")
            case WakeReason.CHECK_IN:
                parts.append(f"check-in on {_link(snap, wake.subject_id)} due")
            case WakeReason.PEER_WAITING:
                parts.append(f"lead on {_link(snap, wake.subject_id)} waiting")
            case _:
                counts[wake.reason] = counts.get(wake.reason, 0) + 1
    for reason, label in _COUNTED:
        if n := counts.get(reason, 0):
            parts.append(f"{_n(n, label[0])} {label[1]}")
    return clip("; ".join(parts) or "a message")


# The wakes that name an item of the woken session's own, summarised by kind and
# count alone: the noun and what became of it.
_COUNTED = (
    (WakeReason.DECISION_ANSWERED, ("decision", "answered")),
    (WakeReason.DECISION_DISMISSED, ("decision", "dismissed")),
    (WakeReason.COMMAND_ENDED, ("command", "ended")),
    (WakeReason.CONCERN_TO_LEAD, ("concern", "to read")),
)


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _leads(count: int) -> str:
    return "lead" if count == 1 else f"{count} leads"


def _name(channel: str) -> str:
    """A channel's name (plain, ``channels.records.is_channel_name``), on one line and cut."""
    return clip(channel)[:64]


def _link(snap: Snapshot, link_id: ChannelId) -> str:
    """The link as the summary says it: ``#name``, or ``a link`` when the store has none."""
    link = snap.channels.get(link_id)
    return "a link" if link is None else f"#{_name(link.name)}"


def _needing_answers(view: PeerInboxDelivered | None, ids: set[str]) -> int:
    """How many of the messages ``ids`` in ``view`` ask for an answer."""
    if view is None:
        return 0
    return sum(1 for c in view.concerns or () if c.id in ids and c.needs_answer)
