"""
The controls on a fleet card: which ones a card offers, and what choosing one does.

A card's menu is mostly a second way to reach levers that already exist -- interrupt
and close from HEALTH and the composers, fork from HEALTH, retry and dismiss from the
failure row in NEEDS YOU. For those it is handed the same callables those surfaces
are (``Actions``), so an item here and the button it stands for cannot come to do
different things. Resume opens the resume form (``ui/resume_form``), which is reached
from here. Five more levers are the menu's own, and no other surface has them: taking
an ended session off the fleet, restarting a running session at a level other than
the lowest, resuming under a chosen level, linking a lead to another (which opens the
link form, ``ui/link_form``) and closing a link it is in. Each of those is an optional
callable, and an item whose callable was not supplied is greyed and says so.

**The Gate rows are** ``gate_menu.rows``, **and nothing here decides what a level
does.** Every row on a running session restarts it (``app._restart_as``). This module
counts what a restart would end (``restart_ends``), turns each row into a line, and
decides one thing more: which rows ask first. The narrowing to the lowest level is
the brake and asks nothing; every other restart asks.

**A menu is labels.** A line is an item's name, and for one that cannot act a few
words of why (``Reason.words``). No sentence is drawn under a line and there is no
question mark in a menu: what an item does at length is ``Item.note``, which is kept
for a guide to be written from and is drawn nowhere. The one place a sentence is
drawn is the question a consequential choice opens (``draw_confirm``), and it is
one sentence.

**Pure above the line, Dear ImGui below it.** ``entries`` says what a card offers and
why an item cannot act; ``choose`` says what choosing one calls. Neither touches
imgui. ``draw_popup`` and ``draw_confirm`` are the thin half.

**An item that cannot act is drawn greyed with its reason, never left out.** A lever
that is missing reads as one this card does not have, and a lever that is present and
does nothing reads as a broken application. The reason, in a few words, is on the
item's own line and not in a tooltip: the menu is reachable from the keyboard, and a
tooltip is not.

**The keys inside the menu are read here.** The application runs Dear ImGui with
keyboard navigation off (``tests/test_review.py`` pins it and says why), so a popup
answers no arrow key, no Enter and no Escape by itself, and does not claim the
keyboard either. ``MenuState.claim_keys`` is how the frame's other readers of bare
keys are told to stand down while a menu is up. The two modals a menu opens need
no such telling: a modal popup claims the keyboard, which every one of those
readers already defers to.
"""

from __future__ import annotations

import dataclasses
import enum
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import assert_never

from imgui_bundle import imgui

from .. import drawable, model
from ..channels.records import THE_OPERATOR, Channel, ChannelId, MoveOwner, WhoseMove
from ..gate.policy import Policy
from ..model import (
    AgentRecord,
    AgentState,
    ConcernState,
    DetachRefusal,
    LaunchSpec,
    NodeId,
    Snapshot,
    TranscriptPresence,
)
from ..theme import STATE_LABEL, P
from . import gate_menu, session_details
from .widgets import RESUME_ITEM, ellipsis, gate_adds

# The popup every card opens, inside that card's own ID scope: one name, one popup
# per card.
POPUP_ID = "##session-menu"
# ``###`` keeps the window's identity while the words in front of it may change.
CONFIRM_TITLE = "Close this session?###session-close"
CHANNEL_CLOSE_TITLE = "Close this channel?###channel-close"
GATE_TITLE = "Change this session's gate?###session-gate"

# The last line of every menu. Nothing else says the menu answers the keyboard,
# and with no item highlighted when it opens nothing would show it either.
KEYS_HINT = "arrows move, Enter chooses, Esc closes"

_HEAD_WIDTH = 300.0
_CONFIRM_WIDTH = 460.0
# The most words of a reason a menu line carries beside its label.
FEW_WORDS = 6


class Reason(str):
    """
    Why an item cannot act, or a line has nothing to offer: the sentence, which
    is this string, and ``words`` -- the few of it a menu line has room for.

    A ``str`` so that everything outside the menu that quotes a reason (a notice
    that something was not done, a log line) goes on quoting the sentence.
    """

    words: str

    def __new__(cls, sentence: str, words: str) -> Reason:
        made = super().__new__(cls, sentence)
        made.words = words
        return made


def few_words(reason: str) -> str:
    """What a menu line draws of ``reason``: its few words, where it has them."""
    return reason.words if isinstance(reason, Reason) else reason


class Action(enum.Enum):
    """
    Everything a card's menu can ask for.

    ``SET_GATE`` and ``RESUME_AS`` are asked for once per rung, and
    ``CLOSE_CHANNEL``, ``PAUSE_LINK`` and ``LIFT_PAUSE`` once per link, so the
    member alone does not say which line was meant: the ``Item`` carries the
    rung or the link, and ``Item.key`` is what tells two of them apart.
    """

    INTERRUPT = "interrupt"
    FORK = "fork"
    # Move the running session's gate to the item's rung, now.
    SET_GATE = "set gate"
    # Open the resume form under the item's rung.
    RESUME_AS = "resume as"
    DETAILS = "details"
    HEALTH = "health"
    CLOSE = "close"
    RESUME = "resume"
    RETRY = "retry"
    DISMISS = "dismiss"
    # Take an ended session off the fleet.
    REMOVE = "remove"
    # Open the link form for this lead. Nothing is linked until it is submitted.
    LINK = "link"
    # Close the item's link, now.
    CLOSE_CHANNEL = "close channel"
    # Open the pause form for the item's link: set a pause, or renew the one in
    # force. Nothing is paused until it is submitted.
    PAUSE_LINK = "pause link"
    # Lift the pause in force on the item's link, now.
    LIFT_PAUSE = "lift pause"
    # Open the charter form for the item's link. Nothing changes until it is
    # submitted.
    EDIT_CHARTER = "edit charter"


class Kind(enum.Enum):
    """Which of the three menus a card gets."""

    LIVE_ROOT = "live root"
    ENDED_ROOT = "ended root"
    SUB_AGENT = "sub-agent"


# What names one choosable line of a menu: its action, and with it the rung for
# the two actions that are offered once per rung, or the link's id for the one
# offered once per link. The bare member for every other item, so a caller that
# means "Fork" says ``Action.FORK``.
Key = Action | tuple[Action, Policy] | tuple[Action, ChannelId]


@dataclass(frozen=True, slots=True)
class Item:
    """
    One line of the menu that can be chosen, or says why it cannot.

    ``refused`` is the reason it cannot act right now, and None when it can.
    ``grouped`` is whether it sits under the ``Heading`` before it. ``rung`` is
    set on a Gate row and on nothing else, and ``channel`` on a Close channel
    row and on nothing else. ``note`` is what choosing it does, at
    length; it is not drawn. ``asks`` is whether choosing it opens a question
    instead of acting, and ``question`` and ``sentence`` are what that question
    shows: the act in words, and its one consequence.
    """

    action: Action
    label: str
    refused: str | None = None
    grouped: bool = False
    rung: Policy | None = None
    note: str = ""
    asks: bool = False
    question: str = ""
    sentence: str = ""
    channel: ChannelId | None = None

    @property
    def enabled(self) -> bool:
        return self.refused is None

    @property
    def key(self) -> Key:
        if self.rung is not None:
            return (self.action, self.rung)
        if self.channel is not None:
            return (self.action, self.channel)
        return self.action

    @property
    def text(self) -> str:
        """
        The line as drawn: the label, and beside it a few words of the reason
        when refused.
        """
        if self.refused is None:
            return self.label
        return f"{self.label}  -  {few_words(self.refused)}"


@dataclass(frozen=True, slots=True)
class Heading:
    """A group's name, above the items that belong to it. Not choosable."""

    label: str


@dataclass(frozen=True, slots=True)
class Line:
    """
    Something the menu says and nobody chooses: the rung a session is on now, or
    why a group has no rows. ``note`` is the rest of it, which is not drawn, as an
    item's is not.
    """

    label: str
    note: str = ""
    grouped: bool = True

    @property
    def text(self) -> str:
        """The line as drawn: the label, in its few words where it is a reason."""
        return few_words(self.label)


@dataclass(frozen=True, slots=True)
class Rule:
    """A separator."""


Entry = Item | Heading | Line | Rule

# Why an item that acts on a running session cannot: nothing this window holds is
# running it. Every such lever is a lookup in the pool by session id, and a lookup
# that misses does nothing and says nothing.
NOT_HELD = Reason("no running session is held for this card", "no running session held")
# Why an item whose callable ``Actions`` was built without cannot act.
NOT_WIRED = Reason("not wired in this build", "not wired in this build")
NO_TURN = Reason("no turn is under way", "no turn under way")
ALREADY_DISMISSED = Reason("already dismissed from NEEDS YOU", "already dismissed")

# The words for Resume's own item, which the lines that send the operator to it
# repeat: ``widgets.RESUME_ITEM``, the name every pane's closed line uses for it.
RESUME_LABEL = RESUME_ITEM
# Close on a session that is mid-turn. The ellipsis is the promise of a second
# step before anything ends, in the character every other such item uses.
CLOSE_ASKS_LABEL = "Close…"
# Why Fork and Retry cannot start a session from a card: the record's title is
# not the task the session was launched with (``task_missing``).
TASK_NOT_RECORDED = Reason(
    f"its original task is not recorded — {RESUME_LABEL} instead",
    f"task not recorded, {RESUME_LABEL} instead",
)
# What Close does on a failed session, by whether a process is still attached.
CLOSE_FAILED_RUN = "a process is still attached to it: closing ends that process"
CLOSE_FAILED_NO_RUN = "its run is over: closing marks it ended, after which it can be removed"
GATE_NOT_HELD = Reason(f"gate not known - {NOT_HELD}", f"not known, {NOT_HELD.words}")
GATE_NOT_KNOWN = Reason(
    f"gate not known - {RESUME_LABEL} to choose", f"not known, {RESUME_LABEL} to choose"
)
# Said under the rows of a running session whose containment nobody reported.
# The rows are then the ones for a session with none: a rung that needs it is
# offered as a resume, which is right for either answer, and never as a live
# move, which is refused for one of them.
CONTAINMENT_NOT_KNOWN = Reason(
    "containment not known - the rows are those of a session without it",
    "containment not known",
)

REMOVE_LABEL = "Remove from fleet"
# Why a session cannot leave the fleet yet, by the store's reason for refusing.
# ``FAILED_NOT_CLOSED`` names closing without naming a control: the session's
# run may be over with nothing left on screen that closes it.
REMOVAL_REFUSED = {
    DetachRefusal.NO_SUCH_SESSION: Reason(
        "the store holds no session under this id", "no such session"
    ),
    DetachRefusal.NOT_ENDED: Reason(
        "an agent of this session is still running", "an agent is still running"
    ),
    DetachRefusal.FAILED_NOT_CLOSED: Reason(
        "it failed and has not been closed — close it first", "close it first"
    ),
    DetachRefusal.OWES: Reason(
        "it still needs you — answer or dismiss its rows first", "it still needs you"
    ),
}
STORE_NOT_ASKED = Reason(
    "not known whether anything of it is still running or owed", "not known yet"
)
RUN_ATTACHED = Reason("a process is still attached to it", "a process is still attached")
RUN_NOT_KNOWN = Reason("not known whether a process is still attached", "process state not known")

LINK_LABEL = "Link leads…"
# Why Link leads cannot open its form: a link joins two leads running in this
# window (``Snapshot.link_refusal``), and the form would have nothing to offer.
# Nothing about either lead's board is asked: a link keeps its own log.
NO_PEER = Reason("no other lead is running in this window to link to", "no other running lead")
# Why a lead the link form lists cannot be chosen, said on its greyed row
# (``link_candidates``). The two a store refuses a member for, told apart by
# what the operator can do about each.
PEER_RECALLED = "not running in this window: resume it first"
PEER_ENDED = "it has ended"
# What the operator is told of a link in a window that writes no channel log:
# the sentence when it is made, the words on its card line (``rail.channel_rows``).
# board_log off or --fake leave ``AppState.channel_writer`` None, and the next
# start restores nothing of the link or its conversation.
LINK_UNRECORDED = Reason(
    "not recorded in this window: this link and its conversation last this run only",
    "not recorded: this run only",
)

# The rung ``Actions.revoke_policy`` narrows to. A Gate row for it is that
# lever, which HEALTH also has, and not ``Actions.set_policy``.
_REVOKED_TO = tuple(Policy)[0]


def pending_line(pending: Policy) -> str:
    """What a card and HEALTH say of a restart pressed and not yet in the pool."""
    return f"restarting under {pending.value}\u2026"


def call_off_note(pending: Policy) -> str:
    """
    What the brake does to a session running at the lowest level with a
    restart pending: calls it off (``app._restart_as``). Nothing restarts, so
    nothing it is doing ends.
    """
    return (
        f"Calls off the restart under {pending.value}. The session goes on under "
        f"{_REVOKED_TO.value} as it is, and nothing it is doing ends."
    )


@dataclass(frozen=True, slots=True)
class Facts:
    """
    What a menu is told that neither the record nor the live gate reading says.
    Every field defaults to "nobody said", and an item that needs one that
    nobody said is greyed with that as its reason.

    ``snap`` is the frame's snapshot, asked whether the session may leave the
    fleet (``Snapshot.detach_refusal``). ``run_held`` is the shell's half of the
    same question: whether the pool still has a run under the session's id.
    ``contained`` is whether the running process was started with containment,
    as the driver's guard judges it (``session_details.is_contained``).
    ``wired`` is which of the menu's own levers ``Actions`` has a callable for
    (``Actions.wired``). ``pending`` is the level a restart of the session was
    pressed for and has not yet reached the pool (``app._pending_restart``), or
    None.
    """

    snap: Snapshot | None = None
    run_held: bool | None = None
    contained: bool | None = None
    wired: frozenset[Action] = frozenset()
    pending: Policy | None = None


# A menu nobody told anything.
NOTHING_SAID = Facts()


def kind_of(rec: AgentRecord) -> Kind:
    """
    Read off ``node_id[1]`` and not ``parent``, as ``rail._card`` does and for its
    reason: a record recovered without its spawn has no parent and is a sub-agent.
    """
    if rec.node_id[1] is not None:
        return Kind.SUB_AGENT
    return Kind.ENDED_ROOT if rec.state.is_terminal else Kind.LIVE_ROOT


def task_missing(rec: AgentRecord) -> bool:
    """
    Whether a record's ``task`` is not something to start a new session from:
    it is empty, or it is the CLI's own label for a conversation whose
    original task nothing recorded -- a summary, a first prompt, or the bare id
    (``AgentRecord.titled_by_label``). That is true of a closed card recalled
    from a session file with no task, and stays true of the session when it is
    resumed.

    Fork and Retry both launch ``LaunchSpec.from_record``, whose prompt is the
    record's task, in one step with no form in front of it.
    """
    return not rec.task.strip() or rec.titled_by_label


def mid_turn(rec: AgentRecord) -> bool:
    """
    Whether a turn of this session is under way: it has not ended, and it is not
    waiting for the operator's next message.

    A session parked on an approval or on its sub-agents is mid-turn -- the turn it
    is in has not finished -- and so is one that has not connected yet.
    """
    return not rec.state.is_terminal and rec.state is not AgentState.AWAITING_INPUT


def entries(
    rec: AgentRecord, policy: Policy | None, facts: Facts = NOTHING_SAID
) -> tuple[Entry, ...]:
    """
    The menu for one card.

    ``policy`` is the gate the session behind the card is answering with on this
    frame, or None when no session in the pool holds it -- the live reading
    ``app._policy_of`` takes, which is also what says whether the levers that act
    on a running session have anything to act on. ``facts`` is everything else
    the shell knows.
    """
    kind = kind_of(rec)
    match kind:
        case Kind.SUB_AGENT:
            return (Item(Action.DETAILS, "Details"),)
        case Kind.LIVE_ROOT:
            return _live_root(rec, policy, facts)
        case Kind.ENDED_ROOT:
            return _ended_root(rec, policy, facts)
        case _:
            assert_never(kind)


def _live_root(rec: AgentRecord, policy: Policy | None, facts: Facts) -> tuple[Entry, ...]:
    held = policy is not None
    turn = mid_turn(rec)
    interrupt: Reason | None
    if not held:
        interrupt = NOT_HELD
    elif not turn:
        interrupt = NO_TURN
    else:
        interrupt = None
    return (
        Item(Action.INTERRUPT, "Interrupt", interrupt),
        # A running session can be titled by a label too: one resumed from a
        # card whose file recorded no task.
        Item(Action.FORK, "Fork", TASK_NOT_RECORDED if task_missing(rec) else None),
        *_gate(rec, policy, facts, live=True),
        Item(Action.DETAILS, "Details"),
        Item(Action.HEALTH, "Health"),
        *_links(rec, facts),
        Rule(),
        Item(Action.CLOSE, CLOSE_ASKS_LABEL if turn else "Close", None if held else NOT_HELD),
    )


def _ended_root(rec: AgentRecord, policy: Policy | None, facts: Facts) -> tuple[Entry, ...]:
    recalled = rec.recalled
    if recalled is not None and recalled.transcript is TranscriptPresence.GONE:
        # Nothing to resume and nothing to fork a resume from: the conversation
        # is not there. What is left is to read about it, to close the links
        # its card still draws, and to take it away.
        return (Item(Action.DETAILS, "Details"), *_links(rec, facts), *_removal(rec, policy, facts))
    no_task = TASK_NOT_RECORDED if task_missing(rec) else None
    out: list[Entry] = [
        Item(Action.RESUME, RESUME_LABEL),
        Item(Action.FORK, "Fork", no_task),
        *_gate(rec, policy, facts, live=process_attached(policy, facts)),
        Item(Action.DETAILS, "Details"),
    ]
    if rec.state is AgentState.FAILED:
        out += [
            Rule(),
            Item(Action.RETRY, "Retry in a new session", no_task),
            Item(
                Action.DISMISS,
                "Dismiss",
                ALREADY_DISMISSED if rec.acknowledged else None,
            ),
            _close_failed(facts),
        ]
    out += _links(rec, facts)
    out += _removal(rec, policy, facts)
    return tuple(out)


def process_attached(policy: Policy | None, facts: Facts) -> bool:
    """
    Whether an ended root still has a process whose gate can be read and moved:
    the pool says a run is held under its id, and a session object answers for
    its gate. That is a session that failed with its client still connected.

    Its Gate group is then the one a running session gets. "The gate this
    session last ran under; it is not running" is false of that process, the
    rung on its record is stale if it was narrowed while it ran, and a move
    made on the session object does gate whatever the process does next.
    """
    return facts.run_held is True and policy is not None


def _close_failed(facts: Facts) -> Item:
    """
    Close, on a session that failed. A failed session is not over for good until
    it is closed -- its next message would make it an ordinary session again --
    and one that is not over for good cannot be removed from the fleet.

    What closing does depends on whether a process is still attached, which is
    the shell's to say, and the item's note says which it will be: with one, the
    process is ended; with none, the session is marked ended
    (``intents.FailedSessionClosed``). Where nobody said, the item cannot act:
    the two are different acts and it does not guess between them.
    """
    if facts.run_held is None:
        return Item(Action.CLOSE, "Close", RUN_NOT_KNOWN)
    return Item(
        Action.CLOSE, "Close", note=CLOSE_FAILED_RUN if facts.run_held else CLOSE_FAILED_NO_RUN
    )


def _gate(rec: AgentRecord, policy: Policy | None, facts: Facts, *, live: bool) -> list[Entry]:
    """
    The Gate group: one line per rung, from ``gate_menu.rows``.

    The rung the rows are measured from is the session object's for a running
    session, because a session that was narrowed is on the narrowed rung
    whatever its record was launched under. ``live`` is that case, which
    includes an ended root with a process still attached
    (``process_attached``). For any other ended one it is the rung last granted
    (``AgentRecord.granted_policy``). Where neither is known there
    are no rows: a row is a move from somewhere, and a guess at the somewhere
    would mislabel every one of them.
    """
    out: list[Entry] = [Heading("Gate")]
    if live:
        if policy is None:
            return [*out, Line(GATE_NOT_HELD)]
        here = policy
    else:
        granted = rec.granted_policy
        if granted is None:
            return [*out, Line(GATE_NOT_KNOWN)]
        here = granted
    # ``contained`` is not read for a session that is not running: its next
    # process has not been started with anything yet.
    ends = restart_ends(rec, facts.snap) if live else None
    # A restart in flight is said, and the rows stay measured from the level
    # the process is running at, which is what each of them would restart.
    # The lowest level's row is the brake whatever is pending: where the
    # process already runs there, choosing it calls the pending restart off.
    pending = facts.pending if live else None
    off: str | None = None
    if pending is not None:
        out.append(Line(pending_line(pending)))
        if pending is not _REVOKED_TO:
            off = call_off_note(pending)
    for row in gate_menu.rows(here, facts.contained is True, live, adds=gate_adds, ends=ends):
        if off is not None and row.kind is gate_menu.Kind.CURRENT and row.rung is _REVOKED_TO:
            out.append(
                Item(
                    Action.SET_GATE,
                    f"{_REVOKED_TO.value}  call off",
                    grouped=True,
                    rung=_REVOKED_TO,
                    note=off,
                )
            )
            continue
        out.append(_gate_entry(row, facts))
    if live and facts.contained is None:
        out.append(Line(CONTAINMENT_NOT_KNOWN))
    return out


def restart_ends(rec: AgentRecord, snap: Snapshot | None) -> gate_menu.Ends | None:
    """
    What a restart of ``rec``'s session would end, read off ``snap``: whether a
    turn is under way (``mid_turn``), the approvals parked on the root and on
    every sub-agent, and the sub-agents that have not ended. None without a
    snapshot, since the sub-agents are only in one.
    """
    if snap is None:
        return None
    subs = snap.subagents_of(rec.node_id)
    return gate_menu.Ends(
        turn=mid_turn(rec),
        parked=len(rec.pending) + sum(len(sub.pending) for sub in subs),
        workers=sum(1 for sub in subs if not sub.state.is_terminal),
    )


def _gate_entry(row: gate_menu.Row, facts: Facts) -> Entry:
    kind = row.kind
    match kind:
        case gate_menu.Kind.CURRENT:
            return Line(row.short, row.consequence)
        case gate_menu.Kind.RESTART:
            action = Action.SET_GATE
            wired = row.rung is _REVOKED_TO or action in facts.wired
        case gate_menu.Kind.CONTINUE_AS:
            action = Action.RESUME_AS
            wired = action in facts.wired
        case _:
            assert_never(kind)
    # Every restart ends work, so it takes a second step: the menu line is a
    # level's name, and the question is where what the move ends is said. The
    # one exception is the narrowing to the lowest level, which is the brake,
    # and a question in front of a brake is latency (R4c). A resume of a
    # session that has ended does not ask either: the row opens the resume
    # form, which shows the level and starts nothing until its own button is
    # pressed, and a question in front of that form would be a confirmation of
    # a confirmation.
    asks = kind is gate_menu.Kind.RESTART and row.rung is not _REVOKED_TO
    return Item(
        action,
        row.short,
        None if wired else NOT_WIRED,
        grouped=True,
        rung=row.rung,
        note=row.consequence,
        asks=asks,
        question=row.label,
        sentence=row.sentence,
    )


def removal_refused(rec: AgentRecord, policy: Policy | None, facts: Facts) -> str | None:
    """
    Why an ended session cannot be taken off the fleet right now, or None when
    it can.

    Two halves, and both have to say yes. The store's: nothing of the session
    can act and nothing of it is owed (``Snapshot.detach_refusal``). The
    shell's: the pool has no run under its id, which no snapshot holds. A half
    nobody answered is a refusal that says so, not a yes.
    """
    if Action.REMOVE not in facts.wired:
        return NOT_WIRED
    if facts.snap is None:
        return STORE_NOT_ASKED
    refusal = facts.snap.detach_refusal(rec.node_id[0])
    if refusal is not None:
        return REMOVAL_REFUSED[refusal]
    if facts.run_held:
        return RUN_ATTACHED
    if facts.run_held is None:
        # Nobody asked the pool. A gate reading is a session object the pool
        # holds, which is as near to an answer as there is; it is not read
        # where the pool did answer, because the pool keeps the object of a
        # session whose run ended by itself.
        return RUN_ATTACHED if policy is not None else RUN_NOT_KNOWN
    return None


def _removal(rec: AgentRecord, policy: Policy | None, facts: Facts) -> list[Entry]:
    """
    "Remove from fleet": a rule and the item, on an ended root and nowhere else.
    """
    return [Rule(), Item(Action.REMOVE, REMOVE_LABEL, removal_refused(rec, policy, facts))]


@dataclass(frozen=True, slots=True)
class LinkCandidate:
    """
    One lead the link form lists: its root, why it cannot be chosen, or None
    when it can, and the names of the live links it already shares with the
    form's lead -- which do not stop another link under another name.
    """

    rec: AgentRecord
    refused: str | None = None
    linked_as: tuple[str, ...] = ()


def link_candidates(snap: Snapshot, session_id: str) -> tuple[LinkCandidate, ...]:
    """
    Every other session's lead the store holds, in the store's order, which is
    spawn order: the ones ``session_id`` could be linked to now, and the rest
    with the reason they cannot (``Snapshot.link_refusal``'s reading of
    running) -- **none is left out without its reason**. A card recalled from
    its file has no process in this window and can be resumed; a lead that
    ended in this run cannot be linked again.
    """
    shared: dict[str, list[str]] = {}
    for channel in live_links(snap, session_id):
        for member in channel.members - {session_id}:
            shared.setdefault(member, []).append(channel.name)
    out: list[LinkCandidate] = []
    for node, rec in snap.nodes.items():
        if node[1] is not None or node[0] == session_id:
            continue
        refused = None
        if rec.state.is_final:
            refused = PEER_RECALLED if rec.recalled is not None else PEER_ENDED
        out.append(LinkCandidate(rec, refused, tuple(shared.get(node[0], ()))))
    return tuple(out)


def link_peers(snap: Snapshot, session_id: str) -> tuple[AgentRecord, ...]:
    """The leads ``session_id`` could be linked to now (``link_candidates``)."""
    return tuple(c.rec for c in link_candidates(snap, session_id) if c.refused is None)


def unlinkable_agents(snap: Snapshot, session_id: str) -> int:
    """
    How many agents inside other sessions the store holds: never offered, since
    a link joins two leads, and counted on one greyed row of the form rather
    than listed one by one under the leads that can be.
    """
    return sum(1 for node in snap.nodes if node[1] is not None and node[0] != session_id)


def link_refused(rec: AgentRecord, facts: Facts) -> str | None:
    """
    Why Link leads cannot open its form for ``rec``'s session, or None when it
    can. Only what holds of the card: the name and the charter are the form's
    to refuse, and a refusal that arrives after the form is submitted is the
    form's to show.
    """
    if Action.LINK not in facts.wired:
        return NOT_WIRED
    if facts.snap is None:
        return STORE_NOT_ASKED
    if not link_peers(facts.snap, rec.node_id[0]):
        return NO_PEER
    return None


def live_links(snap: Snapshot, session_id: str) -> tuple[Channel, ...]:
    """Every live link ``session_id`` is a member of, by name."""
    return tuple(
        sorted(
            (c for c in snap.channels.values() if c.live and session_id in c.members),
            key=lambda c: (c.name, c.id),
        )
    )


@dataclass(frozen=True, slots=True)
class LeftFor:
    """
    What a link holds for one member's lead that a close would leave: messages
    sent to it that it has not read, and questions it was handed and has not
    answered (``Snapshot.awaiting_answer``).
    """

    session: str
    unread: int
    unanswered: int


def left_on_link(snap: Snapshot, link_id: ChannelId) -> tuple[LeftFor, ...]:
    """
    What closing ``link_id`` now would leave behind, member by member, or
    nothing when nothing is: the counts a close confirms with. Nothing for a
    link that is not live -- there is no close to confirm.
    """
    link = snap.channels.get(link_id)
    if link is None or not link.live:
        return ()
    owed = [c for c in snap.awaiting_answer() if c.link == link_id]
    left: list[LeftFor] = []
    for member in sorted(link.members):
        unread = sum(
            1
            for c in snap.concerns.values()
            if c.link == link_id
            and c.state is ConcernState.POSTED
            and c.recipient == (member, None)
        )
        unanswered = sum(1 for c in owed if c.recipient[0] == member)
        if unread or unanswered:
            left.append(LeftFor(member, unread, unanswered))
    return tuple(left)


def channel_close_text(snap: Snapshot, link_id: ChannelId) -> str | None:
    """
    The consequence a close of ``link_id`` would have, as its confirmation says
    it, or None when nothing is left on the link and no pause is in force on it.
    Each lead is named by its card (``peer_label``) with its own counts, so
    neither side's is hidden in a sum. A pause in force is named, since a close
    ends it (R12 of planning/2026-11-20-a-lead-reads-what-is-pending.md).
    """
    left = left_on_link(snap, link_id)
    pause = snap.pause_on(link_id)
    if not left and pause is None:
        return None
    link = snap.channels[link_id]
    name = drawable.text(link.name)
    lines: list[str] = []
    if left:
        lines.append(f"Closing #{name} leaves mail on it that nothing will hand over afterwards:")
        for each in left:
            said = []
            if each.unread:
                said.append(f"{each.unread} message(s) it has not read")
            if each.unanswered:
                said.append(f"{each.unanswered} question(s) it read and has not answered")
            lines.append(f"- for {peer_label(snap, each.session)}: {' and '.join(said)}")
        lines.append("Both leads are told what was left when it closes.")
    if pause is not None:
        lines.append(
            f"#{name} is paused: {peer_label(snap, pause.paused)} waits for its trigger. "
            "Closing the link ends the pause with it."
        )
    return "\n".join(lines)


def _links(rec: AgentRecord, facts: Facts) -> list[Entry]:
    """
    The link group under a rule: "Link leads…" on a root the store would link
    (``Snapshot.link_refusal`` takes any state that is not final, so a FAILED
    one too, which can still answer), and a close per live link it is in.
    Nothing, rule included, when there is neither.

    A FAILED root whose transcript is gone is offered "Link leads…" as well,
    though nothing may be left to answer: it matches what the store accepts.
    """
    group: list[Entry] = []
    if not rec.state.is_final:
        group.append(Item(Action.LINK, LINK_LABEL, link_refused(rec, facts)))
    group += _channel_closes(rec, facts)
    group += _channel_pauses(rec, facts)
    group += _channel_charters(rec, facts)
    return [Rule(), *group] if group else []


def _channel_closes(rec: AgentRecord, facts: Facts) -> list[Entry]:
    """
    "Close channel #name", once per live link the card's session is in, on a
    root. A link can be closed whenever it is visible, whatever its members
    are doing, so nothing but the wiring greys it. It does not ask first, as
    removal does not: a close takes the link out of view and deletes nothing,
    and the name can be linked again.
    """
    if facts.snap is None:
        return []
    refused = None if Action.CLOSE_CHANNEL in facts.wired else NOT_WIRED
    return [
        Item(
            Action.CLOSE_CHANNEL,
            f"Close channel #{drawable.text(c.name)}",
            refused,
            channel=c.id,
        )
        for c in live_links(facts.snap, rec.node_id[0])
    ]


def _channel_pauses(rec: AgentRecord, facts: Facts) -> list[Entry]:
    """
    Per live link the card's session is in, on a root: "Pause #name…" when it
    holds no pause in force, and otherwise "Renew pause on #name…" and "Lift
    pause on #name" (planning/2026-11-20-a-lead-reads-what-is-pending.md,
    R11). The operator may pause, renew and lift any link, whatever its
    members are doing, so nothing but the wiring greys them. The ellipsis is
    the form that comes before anything is set; a lift does not ask first, as
    a close does not: it takes nothing away, and a pause can be set again.
    """
    if facts.snap is None:
        return []
    pausing = None if Action.PAUSE_LINK in facts.wired else NOT_WIRED
    lifting = None if Action.LIFT_PAUSE in facts.wired else NOT_WIRED
    group: list[Entry] = []
    for c in live_links(facts.snap, rec.node_id[0]):
        name = drawable.text(c.name)
        if facts.snap.pause_on(c.id) is None:
            group.append(Item(Action.PAUSE_LINK, f"Pause #{name}…", pausing, channel=c.id))
            continue
        group.append(Item(Action.PAUSE_LINK, f"Renew pause on #{name}…", pausing, channel=c.id))
        group.append(Item(Action.LIFT_PAUSE, f"Lift pause on #{name}", lifting, channel=c.id))
    return group


def _channel_charters(rec: AgentRecord, facts: Facts) -> list[Entry]:
    """
    "Edit charter of #name…", once per live link the card's session is in, on
    a root. Only the operator edits a charter, from here: no tool offers it to a
    lead. Nothing but the wiring greys it, whatever the members are doing; the
    ellipsis is the form that comes before anything changes.
    """
    if facts.snap is None:
        return []
    refused = None if Action.EDIT_CHARTER in facts.wired else NOT_WIRED
    return [
        Item(
            Action.EDIT_CHARTER,
            f"Edit charter of #{drawable.text(c.name)}…",
            refused,
            channel=c.id,
        )
        for c in live_links(facts.snap, rec.node_id[0])
    ]


def find(
    offered: tuple[Entry, ...],
    action: Action,
    rung: Policy | None = None,
    channel: ChannelId | None = None,
) -> Item | None:
    """
    The item for ``action`` in a menu, or None when the menu does not offer it.
    ``rung`` picks among the items of an action offered once per rung, and
    without it the first is returned. ``channel`` picks among those offered
    once per link, and is matched exactly: without it no item of a link is
    returned, so a choice that does not say which link closes none.
    """
    return next(
        (
            e
            for e in offered
            if isinstance(e, Item)
            and e.action is action
            and (rung is None or e.rung is rung)
            and e.channel == channel
        ),
        None,
    )


def at(offered: tuple[Entry, ...], key: Key | None) -> Item | None:
    """The item with this key, or None."""
    return next((e for e in offered if isinstance(e, Item) and e.key == key), None)


def step(offered: tuple[Entry, ...], cursor: Key | None, delta: int) -> Key | None:
    """
    Where the keyboard's highlight goes from ``cursor``: over the items that can
    act, wrapping, and from nothing to the first one going down or the last going
    up. None when no item can act.

    A highlight on an item that has since stopped being able to act counts as no
    highlight. The menu is rebuilt from the snapshot on every frame, and the item
    under the highlight can be refused by something the session did.
    """
    able = [e.key for e in offered if isinstance(e, Item) and e.enabled]
    if not able:
        return None
    if cursor not in able:
        return able[0] if delta >= 0 else able[-1]
    return able[(able.index(cursor) + delta) % len(able)]


@dataclass(frozen=True, slots=True)
class Actions:
    """
    What the menu calls. Each is the callable its existing control is handed:
    ``app._card_actions`` builds this from the functions ``app._panels`` gives
    HEALTH, NEEDS YOU and the composers.

    ``resume`` opens the resume form for the card's session; ``health`` brings
    HEALTH to the card's session. ``close`` on a failed session with no process
    left marks it ended instead of asking the pool (``app._close``).

    The last five are the menu's own levers. None is one this build has not
    supplied, and its items are greyed with ``NOT_WIRED``. ``detach`` takes the
    session off the fleet. ``resume_as`` opens the resume form for the record's
    session under a rung, and starts nothing; ``resume`` opens the same form
    under the lowest. ``set_policy`` restarts a running
    session at a level (``app._restart_as``): it is called outside every ImGui
    begin/end pair, and it is where a refused restart is said -- nothing here
    catches. ``revoke_policy`` is the same restart at the lowest level. ``link``
    opens the link form for the record's session, and links nothing.
    ``close_channel`` closes a link by its id, and is where a close that cannot
    be written is said. ``pause_link`` opens the pause form for a link by its
    id, and pauses nothing; ``lift_pause`` lifts a link's pause in force.
    ``edit_charter`` opens the charter form for a link by its id, and changes
    nothing.
    """

    interrupt: Callable[[NodeId], None]
    close: Callable[[NodeId], None]
    fork: Callable[[LaunchSpec], None]
    revoke_policy: Callable[[NodeId], None]
    relaunch: Callable[[LaunchSpec], None]
    dismiss: Callable[[NodeId], None]
    resume: Callable[[AgentRecord], None]
    health: Callable[[NodeId], None]
    detach: Callable[[NodeId], None] | None = None
    resume_as: Callable[[AgentRecord, Policy], None] | None = None
    set_policy: Callable[[NodeId, Policy], None] | None = None
    link: Callable[[AgentRecord], None] | None = None
    close_channel: Callable[[ChannelId], None] | None = None
    pause_link: Callable[[ChannelId], None] | None = None
    lift_pause: Callable[[ChannelId], None] | None = None
    edit_charter: Callable[[ChannelId], None] | None = None

    @property
    def wired(self) -> frozenset[Action]:
        """Which of the menu's own levers have a callable (``Facts.wired``)."""
        supplied = {
            Action.REMOVE: self.detach,
            Action.RESUME_AS: self.resume_as,
            Action.SET_GATE: self.set_policy,
            Action.LINK: self.link,
            Action.CLOSE_CHANNEL: self.close_channel,
            Action.PAUSE_LINK: self.pause_link,
            Action.LIFT_PAUSE: self.lift_pause,
            Action.EDIT_CHARTER: self.edit_charter,
        }
        return frozenset(action for action, call in supplied.items() if call is not None)


@dataclass(frozen=True, slots=True)
class GateAsk:
    """
    A Gate row that was chosen and is waiting on its second step.

    ``label`` is the act in words and ``consequence`` its one sentence
    (``gate_menu.Row.label`` and ``.sentence``), as the row stood when it was
    chosen. ``live`` is whether the session was running then; a question asked
    of a session that has since ended, or started, is about a row that is no
    longer in its menu.

    ``now`` and ``contained`` are the level and sandbox the row was measured
    from, kept so the sentence of a restart can be built again on each frame
    with what it would end by then (``gate_ask_sentence``); None for a row that
    restarts nothing.
    """

    node: NodeId
    action: Action
    rung: Policy
    label: str
    consequence: str
    live: bool
    now: Policy | None = None
    contained: bool = False


@dataclass
class MenuState:
    """
    Presentation state for the card menus and the two modals they open. One object,
    on ``AppState``; nothing here enters the store.

    At most one popup is open at a time, so the highlight is one value and not one
    per card. What is kept per card is by node id.
    """

    # The key was pressed on this frame: the focused card opens its menu and
    # clears this. Written by ``claim_keys`` every frame, so an ask no card took
    # -- the fleet pane was not drawn, nothing has the cursor -- does not wait for
    # one that will.
    open_from_key: bool = False
    # A card's menu was drawn on this frame. Read and cleared by ``claim_keys``;
    # a flag only its drawer sets cannot be left standing by a pane that stopped
    # being drawn.
    shown: bool = False
    # The card whose menu the key opened, which is held beside that card rather
    # than where the pointer happens to be. None for a menu the mouse opened.
    keyed: NodeId | None = None
    # The item the keyboard is on, or None before an arrow key has been pressed.
    # A menu starts on nothing, however it was opened: its first item is
    # Interrupt on a working session, and a menu that opened with that
    # highlighted would make ``m`` then Enter abandon a turn.
    cursor: Key | None = None
    # The session a close is being confirmed for, or None.
    confirming: NodeId | None = None
    # How many frames that confirmation has been drawn for. Its keys are read
    # from the second: the Enter that chose "Close…" is still down on the first.
    confirm_frames: int = 0
    # The Gate row being confirmed, or None, and its own count of frames.
    gating: GateAsk | None = None
    gating_frames: int = 0
    # The link a close is being confirmed for, or None, and its own count of
    # frames (``_confirm_channel_close``).
    closing: ChannelId | None = None
    closing_frames: int = 0
    details: session_details.DetailsState = field(default_factory=session_details.DetailsState)

    def claim_keys(self) -> bool:
        """
        Once per frame, before anything reads a bare key. Whether this frame's
        keys belong to a card's menu -- it was on screen when the key went down
        -- and so to nobody else.
        """
        busy = self.shown
        self.shown = False
        self.open_from_key = False
        return busy

    def prune(self, snap: Snapshot) -> None:
        """Let go of anything kept for a node the snapshot no longer has."""
        if self.keyed is not None and self.keyed not in snap.nodes:
            self.keyed = None
        if self.confirming is not None and self.confirming not in snap.nodes:
            self.confirming = None
            self.confirm_frames = 0
        if self.gating is not None and self.gating.node not in snap.nodes:
            self.gating = None
            self.gating_frames = 0
        if self.closing is not None and self.closing not in snap.channels:
            self.closing = None
            self.closing_frames = 0
        self.details.prune(snap)


def choose(
    action: Action,
    rec: AgentRecord,
    policy: Policy | None,
    state: MenuState,
    actions: Actions,
    *,
    rung: Policy | None = None,
    channel: ChannelId | None = None,
    facts: Facts = NOTHING_SAID,
) -> None:
    """
    Do what choosing ``action`` on ``rec``'s card does. ``rung`` says which line
    of an action offered once per rung, and ``channel`` which of one offered
    once per link.

    Asked of the menu as it stands now, so an item the card does not offer, or
    offers refused, does nothing: the frame that drew the item and the keypress
    that chose it are not always the same frame. Which of the menu's own levers
    can act is read off ``actions`` and not off ``facts.wired``.

    **Close does not close a session that is mid-turn.** It asks ``draw_confirm``
    to, and the session is closed by the answer. None of the controls this stands
    beside confirms anything, so the second step is the menu's own. A Gate row
    that ``asks`` is the same: nothing moves until ``draw_confirm`` is answered.
    """
    facts = dataclasses.replace(facts, wired=actions.wired)
    item = find(entries(rec, policy, facts), action, rung, channel)
    if item is None or not item.enabled:
        return
    node = rec.node_id
    match action:
        case Action.INTERRUPT:
            actions.interrupt(node)
        case Action.FORK:
            actions.fork(LaunchSpec.from_record(rec))
        case Action.SET_GATE | Action.RESUME_AS:
            if item.rung is None:
                return
            if item.asks:
                state.gating = GateAsk(
                    node,
                    action,
                    item.rung,
                    item.question,
                    item.sentence,
                    not rec.state.is_terminal,
                    now=policy if action is Action.SET_GATE else None,
                    contained=facts.contained is True,
                )
                state.gating_frames = 0
            else:
                _move_gate(action, rec, item.rung, actions)
        case Action.REMOVE:
            if actions.detach is not None:
                actions.detach(node)
        case Action.LINK:
            if actions.link is not None:
                actions.link(rec)
        case Action.CLOSE_CHANNEL:
            if actions.close_channel is None or item.channel is None:
                return
            # Straight away only where the snapshot says nothing is left on the
            # link and no pause is in force on it; otherwise the confirmation
            # reads both off the frame it is drawn on, and closes at once itself
            # if there is neither by then.
            if facts.snap is not None and channel_close_text(facts.snap, item.channel) is None:
                actions.close_channel(item.channel)
            else:
                state.closing = item.channel
                state.closing_frames = 0
        case Action.PAUSE_LINK:
            if actions.pause_link is not None and item.channel is not None:
                actions.pause_link(item.channel)
        case Action.LIFT_PAUSE:
            if actions.lift_pause is not None and item.channel is not None:
                actions.lift_pause(item.channel)
        case Action.EDIT_CHARTER:
            if actions.edit_charter is not None and item.channel is not None:
                actions.edit_charter(item.channel)
        case Action.DETAILS:
            state.details.ask(node)
        case Action.HEALTH:
            actions.health(node)
        case Action.CLOSE:
            if mid_turn(rec):
                state.confirming = node
                state.confirm_frames = 0
            else:
                actions.close(node)
        case Action.RESUME:
            actions.resume(rec)
        case Action.RETRY:
            # The two calls the failure row's "retry in a new session" makes, in
            # its order: a fresh session from the same record, and the failure
            # cleared from the queue.
            actions.relaunch(LaunchSpec.from_record(rec))
            actions.dismiss(node)
        case Action.DISMISS:
            actions.dismiss(node)
        case _:
            assert_never(action)


def _move_gate(action: Action, rec: AgentRecord, rung: Policy, actions: Actions) -> None:
    """
    What a Gate row does once nothing stands between it and doing it.
    """
    if action is Action.RESUME_AS:
        if actions.resume_as is not None:
            actions.resume_as(rec, rung)
    elif rung is _REVOKED_TO:
        actions.revoke_policy(rec.node_id)
    elif actions.set_policy is not None:
        actions.set_policy(rec.node_id, rung)


def gate_ask_stands(ask: GateAsk, rec: AgentRecord | None, level: Policy | None = None) -> bool:
    """
    Whether a Gate row's question is still about a row its card offers: the
    session is there, and is running or not as it was when the row was chosen,
    and a restart's question was measured from the level the session is at
    now (``level``, the live reading). A restart that landed, or a narrowing,
    while the question was up makes its sentence about another move, and
    Enter would do something other than it says, so the question goes.
    """
    if rec is None or rec.state.is_terminal is ask.live:
        return False
    return ask.now is None or ask.now is level


def gate_ask_sentence(ask: GateAsk, rec: AgentRecord, snap: Snapshot) -> str:
    """
    The one sentence a Gate row's question shows, on this frame.

    For a restart it is built again from ``snap``, because what it names --
    the turn, the approvals waiting, the workers -- can change while the
    question is up, and a count from the frame it was chosen on would be a
    count of something else by the time Enter is pressed. Anything else is the
    sentence the row was chosen with.
    """
    if ask.now is None:
        return ask.consequence
    rows = gate_menu.rows(
        ask.now, ask.contained, True, adds=gate_adds, ends=restart_ends(rec, snap)
    )
    return next(
        (r.sentence for r in rows if r.rung is ask.rung and r.kind is gate_menu.Kind.RESTART),
        ask.consequence,
    )


def confirm_text(rec: AgentRecord) -> str:
    """
    What the close confirmation says about the session it is about to end: one
    sentence, the consequence.

    Re-read each frame, because the turn it was asked over can finish while the
    question is on screen, and then the sentence about a turn is no longer true.
    """
    if mid_turn(rec):
        return (
            f"This session is mid-turn ({STATE_LABEL[rec.state]}): closing ends its run "
            "where it stands, and a tool call in flight or an approval it is waiting on "
            "goes with it."
        )
    return (
        "The turn this was asked over has ended since: closing ends the session and "
        "frees its slot."
    )


# ---------------------------------------------------------------------------
# Dear ImGui
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Wiring:
    """
    What the fleet pane is handed to draw menus with: the state, the actions, and
    the live gate reading for a node (``app._policy_of``).

    The rest is what ``Facts`` is built from, each None until the shell supplies
    it. ``snap`` is the frame's snapshot. ``running`` is whether the pool holds
    a run under a node's session. ``contained`` is whether the session object
    behind a node was started with containment
    (``session_details.is_contained`` of its settings string), or None where no
    session object is held. ``pending`` is the level a restart in flight is
    going to (``app._pending_restart``).
    """

    state: MenuState
    actions: Actions
    gate: Callable[[NodeId], Policy | None]
    snap: Snapshot | None = None
    running: Callable[[NodeId], bool] | None = None
    contained: Callable[[NodeId], bool | None] | None = None
    pending: Callable[[NodeId], Policy | None] | None = None

    def facts(self, node: NodeId) -> Facts:
        return Facts(
            snap=self.snap,
            run_held=None if self.running is None else self.running(node),
            contained=None if self.contained is None else self.contained(node),
            wired=self.actions.wired,
            pending=None if self.pending is None else self.pending(node),
        )


def draw_popup(
    wiring: Wiring,
    rec: AgentRecord,
    *,
    by_mouse: bool,
    focused: bool,
    anchor: tuple[float, float],
) -> None:
    """
    Open this card's menu if it was asked for, and draw it while it is open.

    Called once per card per frame, inside the card's ID scope and after the card
    is drawn. ``by_mouse`` is a right button released over the card; ``focused`` is
    whether the cursor's highlight is on it, which is the card the key opens.
    ``anchor`` is where a menu the key opened is put: the pointer can be anywhere.
    """
    state = wiring.state
    node = rec.node_id
    if by_mouse:
        state.keyed = None
        state.cursor = None
        imgui.open_popup(POPUP_ID)
    elif focused and state.open_from_key:
        state.open_from_key = False
        state.keyed = node
        state.cursor = None
        imgui.open_popup(POPUP_ID)

    if state.keyed == node:
        imgui.set_next_window_pos(imgui.ImVec2(*anchor), imgui.Cond_.always)
    if not imgui.begin_popup(POPUP_ID):
        if state.keyed == node:
            state.keyed = None
        return
    state.shown = True

    policy = wiring.gate(node)
    facts = wiring.facts(node)
    offered = entries(rec, policy, facts)
    # Which card this is. The menu does not move the cursor, so the card it
    # belongs to need not be the highlighted one.
    imgui.text_disabled(ellipsis(card_title(rec), _HEAD_WIDTH))
    imgui.separator()

    chosen: Item | None = None
    if imgui.is_key_pressed(imgui.Key.down_arrow):
        state.cursor = step(offered, state.cursor, 1)
    if imgui.is_key_pressed(imgui.Key.up_arrow):
        state.cursor = step(offered, state.cursor, -1)
    if imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(
        imgui.Key.keypad_enter, False
    ):
        under = at(offered, state.cursor)
        if under is not None and under.enabled:
            chosen = under
    close = bool(imgui.is_key_pressed(imgui.Key.escape))

    for entry in offered:
        match entry:
            case Rule():
                imgui.separator()
            case Heading(label=label):
                imgui.text_disabled(label)
            case Line():
                if entry.grouped:
                    imgui.indent()
                imgui.text_disabled(entry.text)
                if entry.grouped:
                    imgui.unindent()
            case Item():
                if entry.grouped:
                    imgui.indent()
                if not entry.enabled:
                    imgui.begin_disabled()
                rung = "" if entry.rung is None else f"-{entry.rung.value}"
                link = "" if entry.channel is None else f"-{entry.channel}"
                clicked, _ = imgui.selectable(
                    f"{entry.text}##{entry.action.value}{rung}{link}",
                    entry.enabled and state.cursor == entry.key,
                )
                if not entry.enabled:
                    imgui.end_disabled()
                if entry.grouped:
                    imgui.unindent()
                if clicked:
                    chosen = entry
            case _:
                assert_never(entry)

    imgui.separator()
    imgui.text_disabled(KEYS_HINT)

    if chosen is not None or close:
        state.keyed = None
        state.cursor = None
        imgui.close_current_popup()
    imgui.end_popup()
    # After the popup is closed out: a lever that raised between the begin and
    # the end would leave the frame unbalanced for the rest of its draw.
    if chosen is not None:
        choose(
            chosen.action,
            rec,
            policy,
            state,
            wiring.actions,
            rung=chosen.rung,
            channel=chosen.channel,
            facts=facts,
        )


def card_title(rec: AgentRecord) -> str:
    """
    The one string on a fleet card that tells two of them apart, and the headline
    of the card's menu and of the main menu's session section: one rule, so the
    three name a session alike. Here and not in ``rail`` because this is the lowest
    of the three modules; ``rail`` and ``main_menu`` both import it.

    A root is titled by its task -- every root record is named "session", so the name
    cannot do it. A sub-agent is titled by its **role**, which is what the operator
    spawned and the thing its siblings differ by. The driver happens to set ``task``
    to the same string for a sub-agent today; reading ``agent_type`` says which fact
    is meant rather than resting on the two staying equal. A record with neither --
    a session file that recorded no task -- is titled by its session id, the one
    name nothing else has.
    """
    return model.card_title(rec)


def peer_label(snap: Snapshot, session_id: str) -> str:
    """
    What a lead is called where another lead's link names it: the link form's
    choice and a card's channel line. Its card's title (``card_title``), or its
    session id where the store holds no root for it.
    """
    rec = snap.get((session_id, None))
    return drawable.text(session_id if rec is None else card_title(rec))


def whose_move_text(snap: Snapshot, move: WhoseMove, me: str) -> str:
    """
    Whose move it is on a link, as the card of ``me``, one of its members,
    says it: "waiting on you" for the operator, "waiting on this lead" or
    "waiting on <peer>" for a member's lead, the same with ", not running"
    when that session cannot be woken, "paused, <owner> says when it
    resumes" for a pause in force with nothing owed (R9), and "idle". Derived each frame from
    ``Snapshot.whose_move``; a lead is named by ``peer_label``, as a card's
    channel line names it.

    Here and not in either pane that says it -- the rail's channel line and
    DETAIL's thread -- because a pane's module is no other pane's to import.
    DETAIL reads a link from no member's side, and passes ``""``, which names
    no session, so every lead is named by its card.
    """
    match move.owner:
        case MoveOwner.OPERATOR:
            return "waiting on you"
        case MoveOwner.IDLE:
            return "idle"
        case MoveOwner.MEMBER | MoveOwner.UNREACHABLE:
            assert move.session is not None
            who = "this lead" if move.session == me else peer_label(snap, move.session)
            down = ", not running" if move.owner is MoveOwner.UNREACHABLE else ""
            return f"waiting on {who}{down}"
        case MoveOwner.PAUSED:
            assert move.pause is not None
            owner = move.pause.owner
            if owner is THE_OPERATOR:
                who = "you say"
            elif owner == me:
                who = "this lead says"
            else:
                who = f"{peer_label(snap, owner)} says"
            return f"paused, {who} when it resumes"
    assert_never(move.owner)


def draw_confirm(
    state: MenuState,
    snap: Snapshot,
    actions: Actions,
    gate: Callable[[NodeId], Policy | None] | None = None,
) -> None:
    """
    The second step of the three things a menu does not do at one keypress:
    closing a session that was mid-turn when it was asked, a Gate row that
    ``asks``, and closing a link with mail left on it.

    At root level, with the launcher, and for its reason: a popup opened inside a
    docked window goes with that window. At most one of them is up: each is
    asked from a menu, and a modal is in front of every card.
    """
    _confirm_close(state, snap, actions)
    _confirm_gate(state, snap, actions, gate)
    _confirm_channel_close(state, snap, actions)


def _confirm_close(state: MenuState, snap: Snapshot, actions: Actions) -> None:
    """
    Enter confirms and Escape cancels, read from the second frame on -- see
    ``MenuState.confirm_frames``. A session that has ended since has nothing left
    to close, and the question goes away.
    """
    node = state.confirming
    if node is None:
        return
    rec = snap.get(node)
    if rec is None or rec.state.is_terminal:
        if state.confirm_frames and imgui.begin_popup_modal(CONFIRM_TITLE)[0]:
            imgui.close_current_popup()
            imgui.end_popup()
        state.confirming = None
        state.confirm_frames = 0
        return

    if state.confirm_frames == 0:
        imgui.open_popup(CONFIRM_TITLE)
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(_CONFIRM_WIDTH, 0.0), imgui.ImVec2(_CONFIRM_WIDTH, viewport.work_size.y)
    )
    opened, _ = imgui.begin_popup_modal(CONFIRM_TITLE, None, imgui.WindowFlags_.always_auto_resize)
    if not opened:
        state.confirming = None
        state.confirm_frames = 0
        return
    listening = state.confirm_frames > 0
    state.confirm_frames += 1

    imgui.push_text_wrap_pos(0.0)
    imgui.text_colored(P.text_strong.vec4, ellipsis(rec.task, _CONFIRM_WIDTH - 24.0))
    imgui.spacing()
    imgui.text_colored(P.warn.vec4, confirm_text(rec))
    imgui.pop_text_wrap_pos()
    imgui.spacing()

    confirmed = bool(imgui.button("close session"))
    imgui.same_line()
    cancelled = bool(imgui.button("cancel"))
    imgui.same_line()
    imgui.text_disabled("Enter closes it, Esc cancels")
    if listening:
        confirmed = confirmed or bool(
            imgui.is_key_pressed(imgui.Key.enter, False)
            or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
        )
        cancelled = cancelled or bool(imgui.is_key_pressed(imgui.Key.escape))

    # Cancel wins a frame that carries both.
    if cancelled or confirmed:
        if confirmed and not cancelled:
            actions.close(node)
        state.confirming = None
        state.confirm_frames = 0
        imgui.close_current_popup()
    imgui.end_popup()


def _confirm_channel_close(state: MenuState, snap: Snapshot, actions: Actions) -> None:
    """
    The second step of "Close channel #name" on a link with mail left on it or
    a pause in force: the counts, each lead's own, and the pause, read off this
    frame's snapshot (``channel_close_text``). A link with neither by the first
    frame closes at once, and one no longer live has
    nothing to close; either way the question goes away. Enter confirms and
    Escape cancels from the second frame, as for a session's close.
    """
    link_id = state.closing
    if link_id is None:
        return
    text = channel_close_text(snap, link_id)
    link = snap.channels.get(link_id)
    if text is None or link is None or not link.live:
        if state.closing_frames and imgui.begin_popup_modal(CHANNEL_CLOSE_TITLE)[0]:
            imgui.close_current_popup()
            imgui.end_popup()
        if state.closing_frames == 0 and link is not None and link.live:
            if actions.close_channel is not None:
                actions.close_channel(link_id)
        state.closing = None
        state.closing_frames = 0
        return

    if state.closing_frames == 0:
        imgui.open_popup(CHANNEL_CLOSE_TITLE)
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(_CONFIRM_WIDTH, 0.0), imgui.ImVec2(_CONFIRM_WIDTH, viewport.work_size.y)
    )
    opened, _ = imgui.begin_popup_modal(
        CHANNEL_CLOSE_TITLE, None, imgui.WindowFlags_.always_auto_resize
    )
    if not opened:
        state.closing = None
        state.closing_frames = 0
        return
    listening = state.closing_frames > 0
    state.closing_frames += 1

    imgui.push_text_wrap_pos(0.0)
    imgui.text_unformatted(text)
    imgui.pop_text_wrap_pos()
    imgui.spacing()

    confirmed = bool(imgui.button("close channel"))
    imgui.same_line()
    cancelled = bool(imgui.button("cancel"))
    imgui.same_line()
    imgui.text_disabled("Enter closes it, Esc cancels")
    if listening:
        confirmed = confirmed or bool(
            imgui.is_key_pressed(imgui.Key.enter, False)
            or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
        )
        cancelled = cancelled or bool(imgui.is_key_pressed(imgui.Key.escape))

    # Cancel wins a frame that carries both.
    if cancelled or confirmed:
        if confirmed and not cancelled and actions.close_channel is not None:
            actions.close_channel(link_id)
        state.closing = None
        state.closing_frames = 0
        imgui.close_current_popup()
    imgui.end_popup()


def gate_confirm_button(ask: GateAsk) -> str:
    """What the confirming button of a Gate row's question is called."""
    if ask.action is Action.RESUME_AS:
        return "open the resume form"
    return f"restart as {ask.rung.value}"


def _confirm_gate(
    state: MenuState,
    snap: Snapshot,
    actions: Actions,
    gate: Callable[[NodeId], Policy | None] | None,
) -> None:
    """
    The second step of a Gate row that ``asks``: a restart of a running
    session at a level other than the lowest.

    It shows the act as it was chosen, and the one sentence of what it does as
    of this frame (``gate_ask_sentence``). A session that has ended since, or
    started, no longer has that row, and the question goes away unanswered.

    Enter confirms and Escape cancels, from the second frame on, as for a close.
    The lever is pulled after the popup is closed out, for the reason
    ``draw_popup`` gives.
    """
    ask = state.gating
    if ask is None:
        return
    rec = snap.get(ask.node)
    level = None if gate is None else gate(ask.node)
    if rec is None or not gate_ask_stands(ask, rec, level):
        if state.gating_frames and imgui.begin_popup_modal(GATE_TITLE)[0]:
            imgui.close_current_popup()
            imgui.end_popup()
        state.gating = None
        state.gating_frames = 0
        return

    if state.gating_frames == 0:
        imgui.open_popup(GATE_TITLE)
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(_CONFIRM_WIDTH, 0.0), imgui.ImVec2(_CONFIRM_WIDTH, viewport.work_size.y)
    )
    opened, _ = imgui.begin_popup_modal(GATE_TITLE, None, imgui.WindowFlags_.always_auto_resize)
    if not opened:
        state.gating = None
        state.gating_frames = 0
        return
    listening = state.gating_frames > 0
    state.gating_frames += 1

    imgui.push_text_wrap_pos(0.0)
    imgui.text_colored(P.text_strong.vec4, ellipsis(rec.task, _CONFIRM_WIDTH - 24.0))
    imgui.spacing()
    imgui.text_colored(P.text.vec4, ask.label)
    imgui.text_colored(P.warn.vec4, gate_ask_sentence(ask, rec, snap))
    imgui.pop_text_wrap_pos()
    imgui.spacing()

    confirmed = bool(imgui.button(gate_confirm_button(ask)))
    imgui.same_line()
    cancelled = bool(imgui.button("cancel"))
    imgui.same_line()
    imgui.text_disabled("Enter confirms, Esc cancels")
    if listening:
        confirmed = confirmed or bool(
            imgui.is_key_pressed(imgui.Key.enter, False)
            or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
        )
        cancelled = cancelled or bool(imgui.is_key_pressed(imgui.Key.escape))

    # Cancel wins a frame that carries both.
    if cancelled or confirmed:
        state.gating = None
        state.gating_frames = 0
        imgui.close_current_popup()
    imgui.end_popup()
    if confirmed and not cancelled:
        _move_gate(ask.action, rec, ask.rung, actions)
