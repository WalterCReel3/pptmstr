"""
The session rail: one card per root session, grouped by project.

Two orderings exist over the same set of sessions and only one of them can be
position. The inbox is urgency order and reorders constantly; the rail is **stable
spatial order** -- project, then spawn order, never re-sorted. A card grid earns its
space only if position is stable enough to build muscle memory, and sorting cards by
urgency would produce motion instead of a map, leaving two inboxes with the worse
one on the left. Urgency rides on a card as a badge, never as position.

The rail is a second input device onto one cursor, not a second selection. The
highlight is derived from the cursor; clicking a card moves the cursor. It does not
filter -- see ``FocusState.to_node`` for why a filtered inbox is defect 2 in a new
coat.

**A card stands for an agent, and a session is a group of cards.** A sub-agent is
not a row inside its parent; it gets a card of its own, from the same renderer, with
the same density classes and the same focus treatment. That is what gives it room
for the things a row could not hold -- its role, its state, its topic, its spend and
its own model, which a role can override.

A group is always top-level, always present, and collapsed by default. Collapsed,
its sub-agents are one bounded marker on the root's card: a count and the state with
the strongest claim. Opened, they are cards bracketed and indented under it. So the
rail re-flows at the model's pace only inside the groups the operator asked to open.

**Two things are filtered at the draw and nowhere else.** A session off the fleet
has no card and is in no count, because ``projects.roots`` does not list it. An
ended sub-agent nothing is waiting on has no card, is in no count and is named
nowhere (``fleet_view.fold``) when the caller asks for that, and no control here
brings it back: the caller's setting is the only switch. Neither touches the snapshot
or the cursor.

**A closed card is not an ended one.** A session recalled from its file
(``AgentRecord.recalled``) was not run by this process, so its card says what the
file recorded and none of what the record's own fields default to: see ``_closed``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import assert_never

from imgui_bundle import imgui

from .. import drawable
from ..channels.records import Channel
from ..model import (
    AgentRecord,
    AgentState,
    EndedHow,
    NodeId,
    Obligation,
    ObligationKind,
    PeerIndex,
    Recalled,
    Snapshot,
    TranscriptPresence,
)
from ..pending import contracts_newer, forwards_behind
from ..pendingtext import CHANGED_AFTER_CONFIRMATION
from ..theme import DISCLOSURE_GLYPH, OBLIGATION_GLYPH, STATE_GLYPH, STATE_LABEL, P
from . import (
    decision_view,
    fleet_find,
    fleet_view,
    launcher,
    projects,
    session_menu,
    widgets,
)
from .focus import FocusState, Scope, covers
from .main_menu import chord_label
from .widgets import (
    RAIN_WIDTH,
    activity_rain,
    context_cell,
    ellipsis,
    format_elapsed,
    one_line,
    phase_seed,
    running_model,
    short_model,
)

# Lines of text one card gets, by density class. Fixed per class, not per card, and
# the same table for a root and for a sub-agent: a card is a card.
#
# Three classes, not two. Splitting on terminality was wrong at scale -- at twenty
# sessions most cards are working-but-not-blocking, and giving those the same height
# as a blocked one fills the rail with the sessions least likely to be acted on.
# Height tracks obligation, so the vertical budget goes to whatever is waiting.
#
# Nothing here keys on sub-agent count, so a *collapsed* group's height never steps
# when its first sub-agent appears -- see _group for what an open one costs.
# A closed card (``AgentRecord.recalled``) is always "ended": see _density.
_LINES = {"blocked": 3.0, "active": 2.0, "ended": 1.0}

_PAD = 6.0
_SMALL_FONT = 12.5
# Gap between the state glyph and the throbber. Tighter than the default item
# spacing on both sides: the two marks are one reading -- what state, and whether it
# is still moving -- and the pair is charged against the task's width.
_RAIN_GAP = 5.0
# The group bracket: how far a sub-agent's card is inset, and the rule that runs down
# the gutter that inset opens up. Containment is carried by both -- the indent makes
# it structural, the rule makes it visible at a glance -- because either alone reads
# as decoration at the rail's width.
_GROUP_INDENT = 14.0
_RULE_W = 3.0
_RULE_X = 4.0
# Slack around the disclosure marker's measured box, and the narrowest that box is
# allowed to get. It is drawn in a 12.5px font, and open it is one caret -- neither a
# pixel-exact nor a seven-pixel target is one an operator can hit.
_HIT_PAD = 3.0
_HIT_MIN_W = 16.0


@dataclass
class RailState:
    """
    Presentation state for the pane. The cursor is not here -- there is one.

    ``expanded`` holds **session** ids, never node ids: a card stands for an agent
    and cannot be opened, so the only thing that opens is the group the cards live
    in. It never enters the store (design §6), for the same reason ``DetailState``
    and ``TranscriptState`` do not.
    """

    # A one-shot, armed by ``arm_scroll`` and spent by the focused card. Not a
    # standing "follow the cursor" flag: ``set_scroll_here_y`` re-pins every frame
    # it is called, so a standing one snaps the view back before any wheel event
    # could be noticed -- the failure ``follow_tail`` documents, and the reason it
    # disengages on input rather than on scroll position. Harmless while every card
    # fit on screen; a card taller than the pane cannot be read past the fold.
    scroll_to_focus: bool = True
    expanded: set[str] = field(default_factory=set)
    # The find row over the cards (``fleet_find``).
    find: fleet_find.FleetFind = field(default_factory=fleet_find.FleetFind)
    _scrolled_to: NodeId | None = None

    def toggle(self, session: str) -> None:
        """
        Open or close one session's sub-agents.

        The only thing that ever changes this set. A session is collapsed until the
        operator opens it, and **nothing closes it again on its own** -- not the
        last sub-agent ending, not the session ending. Expanding by default would
        re-flow the map every time a sub-agent is spawned, and auto-collapsing when
        the fleet drains would yank the operator off what they just opened. Both are
        motion at the model's pace, which is the one thing this pane exists not to
        do; the second is tidiness wearing the same costume (see ``OnNode.pinned``).
        """
        if session in self.expanded:
            self.expanded.discard(session)
        else:
            self.expanded.add(session)

    def arm_scroll(self, cursor: NodeId | None) -> None:
        """
        Ask for one scroll to the focused card, on the frame the cursor moves.

        Keyed on the node rather than the session, so moving between two cards of
        one group re-pins. Full cards are several times taller than the marker they
        replace, so an open group of five overflows the pane on its own -- without
        this the card the cursor just landed on is routinely below the fold.
        """
        if cursor != self._scrolled_to:
            self._scrolled_to = cursor
            self.scroll_to_focus = True

    def prune(self, snap: Snapshot) -> None:
        """
        Forget sessions the snapshot no longer has.

        Presentation state keyed by store identity leaks without this, and a session
        id that came back -- a relaunch reusing one -- would reopen a card nobody
        asked for.
        """
        self.expanded &= {node[0] for node in snap.order}


def _small() -> None:
    imgui.push_font(None, _SMALL_FONT)


def _normal() -> None:
    imgui.pop_font()


def _short_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def card_spend(rec: AgentRecord) -> str:
    """
    The spend slot on a card: what this agent is measured to have spent, and what
    the figure covers.

    A root draws its dollars as the session's, because the CLI's figure covers the
    whole query pipeline, sub-agents included. A sub-agent draws its own input and
    output tokens: no message carries dollars per agent, so its record's dollar
    field is a default and not a reading, and tokens are the spend that is
    counted per agent. Cache reads are left out of the card because they dwarf
    the rest and say little about work done; Details lists them.
    """
    usage = rec.usage
    if rec.node_id[1] is not None:
        return f"{_short_tokens(usage.input_tokens + usage.output_tokens)} tok"
    return f"session ${usage.total_cost_usd:,.2f}"


def _by_session(snap: Snapshot) -> dict[str, list[Obligation]]:
    """
    Obligations indexed by session, built once per frame.

    Everything on a card that counts or badges reads this. Nothing re-derives from
    ``pending``: counting approvals alone is how a project header came to read
    "6 sessions" with no waiting count while that project held a question and a
    crashed session -- defect 1 reproducing itself inside the fix for defect 1.
    """
    out: dict[str, list[Obligation]] = {}
    for obligation in snap.needs_you:
        out.setdefault(obligation.node[0], []).append(obligation)
    return out


def _stopped_on(owed: Sequence[Obligation]) -> list[Obligation]:
    """
    The obligations that mean their node has stopped until the operator acts.

    Every kind but a decision, a command, a held wake and the two about two
    teams. An approval, a question and a failure are read off a node that is
    parked or dead; a decision and a command are records their asker filed, and
    the asker was told to carry on and may be working while either waits. A
    held wake is a wake its lead was not given, and an unanswered peer question
    or held peer mail is news about two teams: none says what that lead is
    doing.
    """
    return [o for o in owed if o.kind not in _ASKER_CARRIES_ON]


# The kinds that are not a state their node is in: a record an agent filed, a
# wake pptmstr held back from a lead that may be busy with anything else, or
# what the operator is told about two teams -- a question left unanswered past
# its age, mail held on a link that is not live, a pause's check-in due -- or a
# call the CLI gave up at the gate, after which its agent carries on.
_ASKER_CARRIES_ON = frozenset(
    {
        ObligationKind.DECISION,
        ObligationKind.COMMAND,
        ObligationKind.WAKE_CHAIN,
        ObligationKind.PEER_QUESTION,
        ObligationKind.PEER_HELD,
        ObligationKind.CHECK_IN,
        ObligationKind.ABANDONED,
    }
)


def _density(rec: AgentRecord, owed: list[Obligation], *, unread: int = 0) -> str:
    """
    Which of the three heights a card is drawn at.

    A card that owes only decisions and commands is not "blocked": nothing on it
    has stopped. It is not "ended" either, whatever its state, because the
    one-line height has no badge and a finished agent's open decision, or a
    command of its that is still running, would then show on no card.

    ``unread`` is the answers this card's agents have not read, and it keeps a
    finished card off the one-line height for the same reason: that height has
    nowhere to say so, and an agent that finished before reading its answer is
    the case the mark is for.
    """
    if rec.recalled is not None:
        # The taller classes draw a spend, a context ring and an elapsed time,
        # none of which this process observed. A recalled record can still owe:
        # a question to its lead or mail held for it (``PeerQuestionUnanswered``,
        # ``PeerMailHeld``) leaves it recalled, since clearing that would make
        # the store take it for a session a wake can reach. Its badges are drawn
        # on the one line (``_card``), beside the file's account.
        return "ended"
    if _stopped_on(owed):
        return "blocked"
    if rec.state in (AgentState.DONE, AgentState.CANCELLED) and not owed and not unread:
        return "ended"
    return "active"


def channel_lines(
    snap: Snapshot, rec: AgentRecord, index: PeerIndex | None = None, *, unrecorded: bool = False
) -> tuple[str, ...]:
    """
    One line per live link a root's session is in, by name: ``#name ↔ peer``,
    how many peer messages on it wait for this lead, when any do, its
    contracts this lead has a version of to read or to forward
    (``contract_marks``), and whose move it is on the link
    (``session_menu.whose_move_text``). Nothing for a sub-agent, and nothing
    for a link that is closed: a closed link is one the operator took out of
    view.

    The name is the operator's and passed the plain-name rule, and it is still
    drawn through ``drawable.text``, as every text that reaches a draw call
    from the store may be. The peer is named as its card is
    (``session_menu.peer_label``).

    ``index`` is the frame's ``Snapshot.peer_index``, built here when none is
    given: a rail drawing every card builds it once and passes it to each.

    ``unrecorded`` is whether this window writes no channel log: each line then
    says, straight after the link's name and ahead of its peer, that the link
    and its conversation last this run only (``session_menu.LINK_UNRECORDED``'s
    words). The rail clips a line at its right end, and a peer's title is a
    session's first prompt, of any length, so only a mark ahead of the peer is
    one an ellipsis never takes before the peer, the counts and whose move.
    """
    return tuple(line for _, line in channel_rows(snap, rec, index, unrecorded=unrecorded))


def channel_rows(
    snap: Snapshot, rec: AgentRecord, index: PeerIndex | None = None, *, unrecorded: bool = False
) -> tuple[tuple[Channel, str], ...]:
    """
    ``channel_lines``, each with the link it is the line of: what a click on
    that line points the cursor at (``FocusState.to_link``).
    """
    if rec.node_id[1] is not None:
        return ()
    me = rec.node_id[0]
    peers_of = snap.peer_index() if index is None else index
    out: list[tuple[Channel, str]] = []
    for link in session_menu.live_links(snap, me):
        peers = ", ".join(session_menu.peer_label(snap, p) for p in sorted(link.members - {me}))
        line = f"#{drawable.text(link.name)}"
        if unrecorded:
            line += f" · {session_menu.LINK_UNRECORDED.words}"
        line += f" ↔ {peers}"
        waiting = peers_of.waiting.get((rec.node_id, link.id), 0)
        if waiting:
            line += f" · {waiting} unread"
        line += "".join(f" · {said}" for said in contract_marks(snap, me, link.id))
        move = snap.whose_move(link, peers_of)
        out.append((link, f"{line} · {session_menu.whose_move_text(snap, move, me)}"))
    return tuple(out)


def contract_marks(snap: Snapshot, session_id: str, link_id: str) -> tuple[str, ...]:
    """
    What a card's line for one link says of its contracts
    (``pending.contracts_newer``, ``pending.forwards_behind``): each contract
    whose latest version this lead has not read, as ``name@vN new``, or with
    ``pendingtext.CHANGED_AFTER_CONFIRMATION`` in place of "new" when it was
    published after a confirmed one, which outranks everything else said of it;
    and each forward of this lead's onto the link whose source has a later
    version. Short, as the line is: DETAIL's thread says the rest.
    """
    out: list[str] = []
    for newer in contracts_newer(snap, session_id, link_id):
        note = newer.note
        if note.changed_after_confirmation:
            what = CHANGED_AFTER_CONFIRMATION
        elif note.confirms:
            where = " at origin" if note.first is not None else ""
            what = f"confirmed{where}, same bytes as v{note.same_bytes_as}"
        else:
            what = "new"
        out.append(f"{drawable.text(note.name)}@v{note.number} {what}")
    for behind in forwards_behind(snap, session_id, link_id):
        if behind.target != link_id:
            continue
        source = snap.channels.get(behind.source)
        out.append(
            f"{drawable.text(behind.name)} forwarded v{behind.forwarded} of "
            f"#{drawable.text(source.name if source is not None else behind.source)}, "
            f"which is at v{behind.latest}"
        )
    return tuple(out)


def _ago(seconds: float) -> str:
    """
    How long ago, in one unit. Truncated, so it never overstates the age.

    Not ``format_elapsed``: that is a running duration read to the second, and
    this is the age of something that may be weeks old.
    """
    total = int(max(0.0, seconds))
    if total < 60:
        return "<1m ago"
    if total < 3600:
        return f"{total // 60}m ago"
    if total < 86400:
        return f"{total // 3600}h ago"
    return f"{total // 86400}d ago"


# What a closed card says when the conversation its file describes is gone.
TRANSCRIPT_GONE = "transcript gone — can only be removed"


def _closed(recalled: Recalled, now_wall: float | None) -> tuple[str, bool]:
    """
    The one line a closed card carries, and whether it is a warning.

    Everything in it is what the session file recorded. The record's own state is
    DONE and its usage is zero because those fields cannot say nothing, so neither
    is read here: "done" and "$0.00" would both be statements about a run this
    process never saw.

    **How it ended is said in the file's terms.** ``ended_how`` None is a session
    that was killed or whose file does not say, and that is not "closed". A session
    that had failed comes back as an ordinary closed card owing nothing, so its
    line says what happened and takes no alarm colour.

    **The age is against a wall clock handed in**, never the frame's monotonic
    ``now``: ``last_active`` is wall seconds (``model.Recalled``). Without both
    readings the age is said to be unknown rather than left off, so a card with no
    age is told apart from one whose age was never asked for.

    A transcript that is gone replaces the line. The session can be neither
    resumed nor forked, and how long ago it closed is no longer what the operator
    needs from the card.
    """
    if recalled.transcript is TranscriptPresence.GONE:
        return TRANSCRIPT_GONE, True
    match recalled.ended_how:
        case EndedHow.CLOSED | EndedHow.SHUTDOWN:
            how = "closed"
        case EndedHow.FAILED:
            how = "failed, then closed"
        case None:
            how = "ended without closing"
        case _:
            assert_never(recalled.ended_how)
    if recalled.last_active is None or now_wall is None:
        return f"{how} · last active not known", False
    return f"{how} · {_ago(now_wall - recalled.last_active)}", False


def _health(rec: AgentRecord) -> None:
    """
    The context ring, on the cards that have a context to report.

    **A sub-agent gets none, and must not get a hollow one.** ``ContextPolled`` fires
    only for a session's own client, there is one client per session, and a sub-agent
    has none to ask -- so the value does not exist. ``context_cell(None)`` does not
    render that absence: it renders an empty ring, ``"--"``, and the tooltip "context
    not yet polled". On a sub-agent that tooltip promises a reading that will never
    arrive, and an empty ring reads as "0% used, healthy", which is the exact opposite
    of a gap. Omitting the slot is the honest rendering, and the width it frees is
    what the model slot is drawn in.

    Keyed on ``node_id[1]``, not ``parent``: an approval arriving for an agent whose
    spawn hook never fired mints a record with ``parent`` unset, and that record is a
    sub-agent whatever it is attached to. Asking ``parent`` hands the hollow ring to
    the one card already flagged as recovered from a failure.
    """
    if rec.node_id[1] is not None:
        return
    context_cell(rec.context)
    imgui.same_line()


# The order a card's badges are drawn in, left to right: what stops work first --
# a parked call, then a dead session, then a turn that ended, then a decision its
# asker may be working past, then a command, which stops nothing either and is
# said again in words under the title (``commands_mark``), then a held wake,
# then the two that tell the operator about two teams, then a link's due
# check-in, then a call given up at the gate.
_BADGE_ORDER = (
    ObligationKind.APPROVAL,
    ObligationKind.FAILURE,
    ObligationKind.QUESTION,
    ObligationKind.DECISION,
    ObligationKind.COMMAND,
    ObligationKind.WAKE_CHAIN,
    ObligationKind.PEER_QUESTION,
    ObligationKind.PEER_HELD,
    ObligationKind.CHECK_IN,
    ObligationKind.ABANDONED,
)


def _badges(owed: Sequence[Obligation]) -> tuple[tuple[ObligationKind, int], ...]:
    """
    What a card's badges say: each kind it owes with how many, in ``_BADGE_ORDER``.

    One badge per kind and not one number under one glyph. A parked call and
    three decisions under the approval mark reads as four calls waiting to be
    approved, and the count is the part of a badge that is acted on.
    """
    return tuple(
        (kind, count) for kind in _BADGE_ORDER if (count := sum(1 for o in owed if o.kind is kind))
    )


# Between two badges on one card, and between the last badge and the title.
_BADGE_GAP = 3.0
_BADGE_PAD = 5.0
# A badge's kind and its box: x0, y0, x1, y1 in screen pixels.
_BadgeSpan = tuple[ObligationKind, float, float, float, float]


def _badge_row(
    owed: Sequence[Obligation],
) -> tuple[list[tuple[ObligationKind, str]], list[float], float]:
    """A card's badges, each one's width, and the row's width with its gaps."""
    badges = [(kind, _badge_text(kind, count)) for kind, count in _badges(owed)]
    widths = [imgui.calc_text_size(text).x + _BADGE_PAD * 2 for _, text in badges]
    return badges, widths, sum(widths) + _BADGE_GAP * max(len(badges) - 1, 0)


def _draw_badges(
    draw: imgui.ImDrawList,
    badges: Sequence[tuple[ObligationKind, str]],
    widths: Sequence[float],
    x: float,
    y: float,
    line_h: float,
) -> tuple[_BadgeSpan, ...]:
    """
    ``badges`` left to right from ``x`` on the card line at ``y``. Returns where
    each landed, which is where a click on it is taken (``_badge_at``).
    """
    spans: list[_BadgeSpan] = []
    for (kind, text), badge_w in zip(badges, widths, strict=True):
        lo, hi = imgui.ImVec2(x, y - 1.0), imgui.ImVec2(x + badge_w, y + line_h - 3.0)
        draw.add_rect_filled(lo, hi, P.obligation(kind).u32, 2.0)
        spans.append((kind, lo.x, lo.y, hi.x, hi.y))
        imgui.set_cursor_screen_pos(imgui.ImVec2(x + _BADGE_PAD, y))
        imgui.text_colored(P.bg.vec4, text)
        x += badge_w + _BADGE_GAP
    return tuple(spans)


def _badge_at(spans: Sequence[_BadgeSpan], x: float, y: float) -> ObligationKind | None:
    """
    The kind of the badge at ``(x, y)``, and None between badges and off them.

    Unpadded, unlike the disclosure (``_HIT_PAD``): badges sit ``_BADGE_GAP``
    apart, and a pad would make the gap between two kinds answer for both.
    """
    return next((kind for kind, x0, y0, x1, y1 in spans if x0 <= x <= x1 and y0 <= y <= y1), None)


def _badge_text(kind: ObligationKind, count: int) -> str:
    return f"{OBLIGATION_GLYPH[kind]} {count}"


def _draw_unread(unread: int) -> None:
    """
    Beside the state label, that an answer the operator sent has not been read.

    On this line and not among the badges: a badge is what the operator owes,
    and this is the reverse. The topic is drawn after it and is the string that
    gives way.
    """
    if not unread:
        return
    imgui.same_line()
    imgui.text_colored(P.warn.vec4, decision_view.unread_mark(unread))


def commands_waiting(owed: Sequence[Obligation]) -> int:
    """How many of a card's obligations are commands, asked or running."""
    return sum(1 for o in owed if o.kind is ObligationKind.COMMAND)


def commands_mark(count: int) -> str:
    """What a card says, in words, of the commands waiting on the operator."""
    return f"{count} command{'' if count == 1 else 's'} waiting"


def _draw_commands(count: int) -> None:
    """
    Beside the state label, that a command asked from this card is waiting.

    In words as well as a badge, and in the alarm colour: the badge is a glyph
    and a number among up to four others, and this is the one thing on a card
    that asks the operator to run something as themselves. The topic is drawn
    after it and is the string that gives way.
    """
    if not count:
        return
    imgui.same_line()
    imgui.text_colored(P.obligation(ObligationKind.COMMAND).vec4, commands_mark(count))


def _claim(state: AgentState) -> int:
    """
    How much of the operator's attention a sub-agent in this state has a claim on.

    A ``match`` with ``assert_never`` rather than a table: this is read inside a
    draw call, and a lookup that missed a member would raise there and take the
    frame down rather than the card. Adding a state is a type error at this line
    instead.
    """
    match state:
        case AgentState.AWAITING_APPROVAL:
            return 6
        case AgentState.FAILED:
            return 5
        case AgentState.RATE_LIMITED:
            return 4
        case AgentState.AWAITING_INPUT:
            return 3
        case AgentState.CALLING_TOOL | AgentState.RUNNING_TOOL | AgentState.THINKING:
            return 2
        # Below working. A supervising agent is reachable and worth showing, but it
        # is not blocked on anything the operator holds -- ranking it with
        # AWAITING_INPUT would put "you could talk to this" above a sibling that is
        # actually stopped and waiting. Only a root reaches this state today; the arm
        # is what keeps the match total, and the rank is what it would mean if a
        # sub-agent ever fanned out of its own.
        case AgentState.SUPERVISING:
            return 1
        case AgentState.SPAWNING:
            return 1
        case AgentState.DONE | AgentState.CANCELLED:
            return 0
        case _:
            assert_never(state)


def _subs_signal(
    subs: Sequence[AgentRecord], owed: list[Obligation], *, expanded: bool = False
) -> tuple[str, AgentState] | None:
    """
    What a card says about its sub-agents in one bounded string, or None for a
    session that has none.

    **Collapsed**, a count and the state with the strongest claim -- not one label
    per sub-agent. The width varies only with the number of digits, where a label per
    sub grows without bound: at the rail's share of the window three of them run past
    the card border. Losing per-sub detail is the right trade, because the question a
    collapsed card has to answer is only whether there is anything in it.

    **Open, the caret alone.** The count answers "is there anything in here", and that
    question stops being live the moment the members are on screen underneath, each
    showing its own state and its own badge. Keeping it there spends width saying what
    the next four cards already say -- and it is the topic that pays, which is the one
    string on the card saying what this agent is actually doing. Same trade as the
    context ring's width going to the model: a slot that has stopped carrying anything
    gives its space to one that does.

    The glyph is the disclosure either way, so it has to say which way the group is
    open. A marker that always pointed right would be an affordance that lies about
    the state it controls, on the one card whose group is already on screen.
    """
    if not subs:
        return None
    owed_nodes = [o.node for o in _stopped_on(owed)]
    waiting = sum(1 for sub in subs if sub.node_id in owed_nodes)
    worst = max(subs, key=lambda sub: _claim(sub.state)).state
    if expanded:
        return DISCLOSURE_GLYPH[True], worst
    text = f"{DISCLOSURE_GLYPH[False]} {len(subs)} sub" + ("" if len(subs) == 1 else "s")
    if waiting:
        text += f" · {waiting} waiting"
    return text, worst


def _subs_width(signal: tuple[str, AgentState] | None) -> float:
    """
    What the marker will occupy, including the gap ``same_line`` puts before it.

    Measured in the font it is drawn in, so the caller can charge it against a
    budget that is spent absolutely rather than by cursor advance.
    """
    if signal is None:
        return 0.0
    _small()
    width = imgui.calc_text_size(signal[0]).x + imgui.get_style().item_spacing.x
    _normal()
    return width


def _draw_subs(signal: tuple[str, AgentState] | None) -> tuple[float, float, float, float] | None:
    """
    Put the marker beside whatever was drawn last, and return the box it landed in.

    The box is returned rather than the marker being an ``invisible_button``,
    because it sits *inside* a card whose own button was submitted first, and in this
    build the first item claims the hover: a second one stacked on it would need
    ``set_next_item_allow_overlap`` and the one-frame lag that comes with it. The
    marker is the only target this applies to. A sub-agent's card is a sibling in the
    group rather than something inside the parent's box, so it is an ordinary item
    with an ordinary button and ImGui routes its clicks.
    """
    if signal is None:
        return None
    text, worst = signal
    imgui.same_line()
    _small()
    lo = imgui.get_cursor_screen_pos()
    size = imgui.calc_text_size(text)
    imgui.text_colored(P.state(worst).vec4, text)
    _normal()

    # Open, the drawn text is a single caret a few pixels wide, and a hit box
    # measured from it is not a target anyone can hit -- while being the only
    # affordance that closes the group. So the box has a floor.
    #
    # It grows **leftwards**, into the state label, rather than rightwards into the
    # topic. Both neighbours resolve a click as "select this card", so an overshoot
    # either way is harmless in itself; but the topic is the field the freed width
    # was just given to, and a toggle fired by someone aiming at it would undo the
    # reading this change exists to restore. An overshoot onto the state label costs
    # nothing an operator would notice.
    right = lo.x + size.x
    return right - max(size.x, _HIT_MIN_W), lo.y, right, lo.y + size.y


def _on_marker(box: tuple[float, float, float, float] | None) -> bool:
    """Whether the pointer is over the disclosure. Padded; see ``_HIT_PAD``."""
    if box is None:
        return False
    x0, y0, x1, y1 = box
    at = imgui.get_mouse_pos()
    return x0 - _HIT_PAD <= at.x <= x1 + _HIT_PAD and y0 - _HIT_PAD <= at.y <= y1 + _HIT_PAD


@dataclass(frozen=True, slots=True)
class _Box:
    """
    Where a card landed, computed once so the shared tail can close it out without
    re-deriving geometry per density class.
    """

    # The card's own top-left, with any group indent already applied.
    origin: imgui.ImVec2
    # Where the *next* card starts, indent removed. A group indents its sub-agents
    # but must not indent each one relative to the last.
    outer_x: float
    right: float
    height: float
    # The card's channel lines with their links (``channel_rows``), drawn
    # last, at its foot.
    links: tuple[tuple[Channel, str], ...] = ()
    # Why an ended sub-agent is drawn (``fleet_view.Folded.kept_line``), on the
    # line above the channel lines.
    kept: str | None = None


def draw(
    snap: Snapshot,
    focus: FocusState,
    state: RailState,
    now: float,
    menu: session_menu.Wiring | None = None,
    *,
    hide_ended: bool = False,
    now_wall: float | None = None,
    new_task: Callable[[], None] | None = None,
    link_opened: Callable[[], None] | None = None,
    obligation_opened: Callable[[], None] | None = None,
    task_opened: Callable[[str, str], None] | None = None,
    links_unrecorded: bool = False,
    history_opened: Callable[[], None] | None = None,
) -> None:
    """
    Build the rail from one snapshot. Never reads the store.

    Under the cards -- or alone, on a fleet with none -- a quiet line that
    invites more work: "New Task", a link, and the chord New Task answers to
    (``new_task_line``). ``new_task`` is what the link does, the menu's New Task
    itself as the shell hands it; None draws no line, since there is nothing for
    it to do.

    ``menu`` is what a card's context menu is drawn with -- its state, the actions
    it calls and the live gate reading (``session_menu.Wiring``). None draws cards
    that have no menu.

    ``hide_ended`` leaves out every ended sub-agent that nothing is waiting on
    (``fleet_view.fold``): no card, no count, no mention. ``now_wall`` is
    ``time.time()`` as the frame read it, and is what a closed card's age is measured
    against; ``now`` is monotonic and cannot be.

    ``link_opened`` is called after a click on a card's channel line has pointed
    the cursor at that link, so the shell can bring the pane that draws its
    thread in front. None does nothing more than the pointing.

    ``obligation_opened`` is called after a click on a card's badge has pointed
    the cursor at the oldest obligation of that badge's kind (``_tail``), so the
    shell can bring DETAIL in front. None does nothing more than the pointing.

    Over the cards, the find row (``fleet_find``), which ``/`` opens. Choosing
    one of its hits points the cursor as a click on that hit's card does;
    ``task_opened`` is then called with the session and task id of a task hit,
    so the shell can open that board row. None does nothing more than the
    pointing. ``history_opened`` is called after a decision or command that
    has left the queue is chosen, so the shell can bring the history that
    reveals it in front (``fleet_find.choose``); None does nothing more. A hit
    that opens a thread or a queue row calls ``link_opened`` or
    ``obligation_opened``, as a card's channel line or badge does.

    ``links_unrecorded`` is whether this window writes no channel log, so every
    link on a card is this run's alone; each channel line says so
    (``channel_rows``).
    """
    # Before the empty-rail return, not after: an empty snapshot is the one case
    # where every id in the set is stale.
    state.prune(snap)
    # The one source for everything here that iterates or counts roots, so the
    # empty text, a header's count and the cards cannot disagree. It leaves out
    # sessions off the fleet (``projects.roots``), and a project with none left.
    fleet = projects.group_roots(snap)
    # Keyed on what is drawn and not on ``snap.order``: a fleet whose every session
    # was removed has records and no card, and would otherwise be a blank pane.
    if not fleet:
        imgui.text_disabled(NO_SESSIONS)
        if new_task is not None:
            imgui.spacing()
            new_task_line(new_task)
        return

    fleet_find.handle_key(state.find, imgui)
    fleet_find.draw(
        snap,
        focus,
        state.find,
        now,
        now_wall if now_wall is not None else time.time(),
        state.expanded,
        task_opened,
        imgui,
        history_opened=history_opened,
        link_opened=link_opened,
        obligation_opened=obligation_opened,
    )

    owed_by_session = _by_session(snap)
    # Every card's channel lines read this one, built for this frame alone.
    peers = snap.peer_index()
    cursor = focus.node(snap)
    state.arm_scroll(cursor)

    for project, roots in fleet:
        _project_header(snap, project, roots, owed_by_session)
        for root in roots:
            _group(
                snap,
                focus,
                state,
                rec=snap.nodes[root],
                owed=owed_by_session.get(root[0], []),
                cursor=cursor,
                now=now,
                menu=menu,
                hide_ended=hide_ended,
                now_wall=now_wall,
                link_opened=link_opened,
                obligation_opened=obligation_opened,
                peers=peers,
                links_unrecorded=links_unrecorded,
            )
    if new_task is not None:
        imgui.spacing()
        new_task_line(new_task)


NO_SESSIONS = "no sessions"
NEW_TASK = "New Task"


def new_task_label() -> str:
    """
    The quiet line's words after the link: the chord the menu's New Task shows,
    read from the binding its handler is given (``launcher.CHORD``), so the
    line cannot name a key that does nothing.
    """
    return f" · {chord_label(launcher.CHORD)}"


def new_task_line(new_task: Callable[[], None]) -> None:
    """
    "New Task · Ctrl+N", quiet: "New Task" a link that does what the menu's New
    Task does (``new_task``), and the chord in the dim ink.
    """
    _small()
    if widgets.link(f"{NEW_TASK}##fleet-new-task"):
        new_task()
    imgui.same_line(0.0, 0.0)
    imgui.text_disabled(new_task_label())
    _normal()


def header_counts(snap: Snapshot, roots: Sequence[NodeId]) -> str:
    """
    A project's count of sessions, with the closed ones counted apart.

    A closed card is a session this process has not run, and "3 sessions" over two
    of them reads as three things that might be working.
    """
    closed = sum(1 for root in roots if snap.nodes[root].recalled is not None)
    ran = len(roots) - closed
    sessions = f"{ran} session{'' if ran == 1 else 's'}"
    if not closed:
        return sessions
    if not ran:
        return f"{closed} closed"
    return f"{sessions} · {closed} closed"


def _project_header(
    snap: Snapshot,
    project: str,
    roots: list[NodeId],
    owed_by_session: dict[str, list[Obligation]],
) -> None:
    imgui.spacing()
    _small()
    # The key is a directory's name, held as the directory is (a session's ``cwd``).
    imgui.text_colored(P.text_strong.vec4, one_line(project.upper()))
    imgui.same_line()
    imgui.text_colored(P.text_dim.vec4, header_counts(snap, roots))
    # The union, not the approvals. See _by_session.
    waiting = sum(len(owed_by_session.get(root[0], ())) for root in roots)
    if waiting:
        imgui.same_line()
        imgui.text_colored(P.state_awaiting.vec4, f"· {waiting} waiting")
    _normal()
    imgui.spacing()


def _group(
    snap: Snapshot,
    focus: FocusState,
    state: RailState,
    *,
    rec: AgentRecord,
    owed: list[Obligation],
    cursor: NodeId | None,
    now: float,
    menu: session_menu.Wiring | None = None,
    hide_ended: bool = False,
    now_wall: float | None = None,
    link_opened: Callable[[], None] | None = None,
    obligation_opened: Callable[[], None] | None = None,
    peers: PeerIndex | None = None,
    links_unrecorded: bool = False,
) -> None:
    """
    One session: the root's card, and -- when open -- a card per sub-agent under it.

    **What an open group costs, stated plainly.** Its membership is append-only --
    nothing reaps a terminal sub-agent, ``Snapshot.subagents_of`` applies no state
    filter, and ``snap.order`` is never reordered -- but its height is the sum of the
    cards drawn, and that moves with sub-agent *state*. Density classes apply per
    card, so a member parking on an approval promotes its own card a whole class --
    ``active`` to ``blocked``, two lines to three -- and a member finishing demotes it
    to ``ended`` and takes two away. Every card below the one that moved, in this
    group and in every group and project under it, moves with it.

    That is accepted rather than worked around. ``_LINES`` already does exactly this
    every time a root changes state, so it is the existing behaviour applied to more
    cards rather than a new kind of motion -- and it only reaches a group the operator
    opened, which is what makes it the operator's own pace rather than the model's.

    **With ``hide_ended``, an ended member nothing is waiting on is not a member
    here at all** (``fleet_view.fold`` is the rule). Everything below is computed from
    the members that are left, so such a sub-agent has no card, the collapsed marker
    does not count it, and a session whose every sub-agent is hidden draws as a
    session that has none: no marker, nothing to open. So an open group also shrinks
    at the model's pace, one card at a time, and that is the operator's decision over
    the argument above for this one kind of member
    (``planning/2026-10-13-a-fleet-that-survives-the-window.md``, D6, D8 and D9): a
    fleet that survives the window fills with finished sub-agents, and one that owes
    nothing and holds nothing is the cheapest thing on the pane to give up. The
    store's membership is as append-only as it was, and a member that is woken is
    drawn again on the next frame because nothing here remembers having hidden it.

    **The cursor does not keep a card.** It can be on a sub-agent that is hidden --
    the operator was on the card when it ended -- and the root's card lights for it
    (``_lit``), as it does for every member while the group is collapsed. Nothing
    here moves the cursor.
    """
    folded = fleet_view.fold(snap, rec.node_id, cursor, hide_ended)
    shown = set(folded.drawn)
    subs = [sub for sub in snap.subagents_of(rec.node_id) if sub.node_id in shown]
    # A session with nothing to draw in it cannot be open, whatever the set says.
    # The set is left alone: a session whose members were all hidden opens again
    # when one is woken, and one expanded by a relaunch reusing its id before it
    # has spawned anything opens when it does.
    expanded = bool(subs) and rec.node_id[0] in state.expanded
    if expanded:
        cursor = _lit(cursor, rec.node_id, shown)
    left = imgui.get_cursor_screen_pos().x

    # One scope for the root's card, and everything it does follows from it: which
    # obligations badge it, which density it takes, whether it lights, and what
    # clicking it selects. Deriving those separately is what let a click and a
    # highlight name different agents.
    #
    # **Collapsed it is session-wide.** The root's card is then the only surface the
    # session has, and a badge that omitted a parked sub-agent is the reported defect
    # again. The marker is not a substitute: it counts *agents* where the badge counts
    # *obligations*, so one sub-agent sitting on three calls reads "1 waiting" beside
    # a badge of 3, and dropping the badge would take the outstanding-call count off
    # the rail entirely.
    #
    # **Open it is the root alone.** The member that owns the obligation now has a
    # card, which takes the badge and the blocked height. "Height tracks obligation"
    # comes out better for it: the obligation is rendered where it lives, and the root
    # drops to active rather than being sized for someone else's parked call.
    scope = Scope.AGENT if expanded else Scope.SESSION
    root_bottom = _card(
        snap,
        focus,
        state,
        rec=rec,
        owed=[o for o in owed if covers(scope, rec.node_id, o.node)],
        now=now,
        signal=_subs_signal(subs, owed, expanded=expanded),
        cursor=cursor,
        scope=scope,
        indent=0.0,
        menu=menu,
        now_wall=now_wall,
        link_opened=link_opened,
        obligation_opened=obligation_opened,
        peers=peers,
        links_unrecorded=links_unrecorded,
    )
    if not expanded:
        return

    bottom = root_bottom
    for sub in subs:
        bottom = _card(
            snap,
            focus,
            state,
            rec=sub,
            # A member is only ever itself: it has a card, so nothing else has to
            # stand in for it.
            owed=[o for o in owed if covers(Scope.AGENT, sub.node_id, o.node)],
            now=now,
            signal=None,
            cursor=cursor,
            scope=Scope.AGENT,
            indent=_GROUP_INDENT,
            menu=menu,
            link_opened=link_opened,
            obligation_opened=obligation_opened,
            peers=peers,
            kept=folded.kept_line(sub.node_id),
        )
    _bracket(left, root_bottom, bottom)


def _lit(cursor: NodeId | None, root: NodeId, shown: set[NodeId]) -> NodeId | None:
    """
    The node whose card the cursor lights in the open group of ``root``.

    The cursor itself, unless it is on a sub-agent of this session that has no
    card: then the root, whose card is the only surface that sub-agent has. So the
    cursor is never on something the pane does not show, and the menu key has a
    card to open on. ``shown`` is the sub-agents drawn.
    """
    if cursor is None or cursor[0] != root[0] or cursor == root or cursor in shown:
        return cursor
    return root


def _bracket(left: float, top: float, bottom: float) -> None:
    """
    The rule down an open group's gutter, drawn after its members.

    After, so it is never clipped by a card painted over it; in the gutter the indent
    opens up, so it never paints over one either.

    ``text_dim`` rather than ``border``: a card's own border is the weakest line on
    the pane by design, and a bracket drawn in it disappeared against the panel at
    the rail's width -- an indent with an invisible rule is the containment cue
    halved. Deliberately not a state colour, which would put a mark that changes at
    the model's pace on the one element whose job is to say what belongs to what.
    """
    imgui.get_window_draw_list().add_rect_filled(
        imgui.ImVec2(left + _RULE_X, top),
        imgui.ImVec2(left + _RULE_X + _RULE_W, bottom),
        P.text_dim.u32,
    )


def _card(
    snap: Snapshot,
    focus: FocusState,
    state: RailState,
    *,
    rec: AgentRecord,
    owed: list[Obligation],
    now: float,
    signal: tuple[str, AgentState] | None,
    cursor: NodeId | None,
    scope: Scope,
    indent: float,
    menu: session_menu.Wiring | None = None,
    now_wall: float | None = None,
    link_opened: Callable[[], None] | None = None,
    obligation_opened: Callable[[], None] | None = None,
    peers: PeerIndex | None = None,
    links_unrecorded: bool = False,
    kept: str | None = None,
) -> float:
    """
    One agent, root or sub-agent, drawn the same way. Returns its bottom edge.

    ``kept`` is why an ended sub-agent is drawn with "hide ended" on
    (``fleet_view.Folded.kept_line``), drawn as one more line at its foot above
    any channel lines: the setting hides ended sub-agents, so one it does not
    hide says what holds it.

    A closed card -- a root recalled from its session file -- is the one-line
    height with ``_closed``'s line where the state and the spend would be.

    ``scope`` decides both whether this card is the cursor's and what clicking it
    selects, from the one value its group handed down -- see ``focus.Scope``.

    Which kind of agent it is comes from ``node_id[1]``, not from ``parent``. The two
    come apart on the recovered-placeholder path (``store._apply``'s
    ``ApprovalRequested`` arm), which mints a record for a sub-agent whose spawn
    hook never fired and leaves ``parent`` None when the
    root is not in the table -- so ``parent`` answers "is it attached", and the
    question here is "is it a sub-agent". It buys two differences and no others: a
    sub-agent gets no context ring, and the width that frees goes to its model.
    """
    is_sub = rec.node_id[1] is not None
    focused = cursor is not None and covers(scope, rec.node_id, cursor)
    # The same scope as everything else on the card: collapsed, a root's card
    # speaks for its sub-agents' unread answers as it does for their parked calls.
    unread = decision_view.unread_answers(snap, lambda asker: covers(scope, rec.node_id, asker))
    density = _density(rec, owed, unread=unread)
    # Under the density's own lines, one each: a card's height is still fixed by
    # what it holds, and a link is something it holds.
    links = channel_rows(snap, rec, peers, unrecorded=links_unrecorded)

    draw = imgui.get_window_draw_list()
    line_h = imgui.get_text_line_height_with_spacing()
    height = line_h * (_LINES[density] + len(links) + (kept is not None)) + _PAD * 2

    outer = imgui.get_cursor_screen_pos()
    width = max(imgui.get_content_region_avail().x - indent, 40.0)
    origin = imgui.ImVec2(outer.x + indent, outer.y)
    imgui.set_cursor_screen_pos(origin)

    imgui.push_id(f"{rec.node_id[0]}:{rec.node_id[1] or ''}")
    imgui.invisible_button("##card", imgui.ImVec2(width, height))
    hovered = imgui.is_item_hovered()
    # Latched, and acted on at the bottom of this function: a click on the disclosure
    # means something different from a click on the card, and the disclosure's box is
    # not known until it has been drawn.
    clicked = imgui.is_item_clicked()
    # The context menu opens on the release, as Dear ImGui's own do. A press over
    # a card under another card's open menu closes that menu, so by the release
    # this card is hoverable again and the second menu opens in one gesture.
    asked = hovered and imgui.is_mouse_released(imgui.MouseButton_.right)
    marker: tuple[float, float, float, float] | None = None
    spans: tuple[_BadgeSpan, ...] = ()

    lo = imgui.ImVec2(origin.x, origin.y)
    hi = imgui.ImVec2(origin.x + width, origin.y + height)
    box = _Box(origin=origin, outer_x=outer.x, right=hi.x, height=height, links=links, kept=kept)

    # Focus is an outline and an edge bar, never a fill.
    #
    # Filling the focused card with P.selection is the obvious choice and it is
    # wrong: every other mark on a card is a saturated state colour, and in
    # high_contrast the selection fill is saturated too, so the sub-agent pips and
    # the state label lose their figure/ground the moment a card becomes current.
    # Constant fill means a card reads identically whether or not it is focused,
    # which is the property that matters when the colours on it are load-bearing
    # (design 6.1). Only rendering all three required themes showed this.
    draw.add_rect_filled(lo, hi, (P.panel_alt if hovered else P.panel).u32)
    # add_rect is (col, rounding, thickness) in this binding, not the C++
    # (col, rounding, flags, thickness) -- the same transposition widgets.py
    # documents for path_stroke. Passing the C++ order typechecks and throws.
    draw.add_rect(lo, hi, (P.focus if focused else P.border).u32, 0.0, 2.0 if focused else 1.0)
    if focused:
        draw.add_rect_filled(lo, imgui.ImVec2(lo.x + 3.0, hi.y), P.focus.u32)
        if state.scroll_to_focus:
            # Drag the rail to the current card, once. Without any of this the
            # derived highlight is a lie at any real N: the inbox happily selects an
            # obligation whose session is entirely below the fold, and the one pane
            # meant to say "here is where this came from" shows nothing.
            #
            # Spending the one-shot here is what lets the operator then scroll. The
            # anchor is this card's full-height button, so a card taller than the
            # pane would otherwise be held at 45% into itself every frame and the
            # rows past the fold could be neither read nor clicked.
            imgui.set_scroll_here_y(0.45)
            state.scroll_to_focus = False

    inner_x = origin.x + _PAD + 4.0
    y = origin.y + _PAD
    # A recalled record is DONE because the field cannot say nothing, and the
    # colour of a finished run on it would be that default speaking.
    colour = P.text_dim if rec.recalled is not None else P.state(rec.state)

    # Glyph, then the throbber for anything genuinely working. It rides beside the
    # state glyph rather than in the badge slot on the right because that slot is the
    # obligation's, and a session can be both working and owing the operator
    # something -- a sub-agent parked on approval under a thinking root is the common
    # case. Motion competing with the hand for the same eight pixels would trade the
    # signal that must be acted on for the one that only has to be believed.
    imgui.set_cursor_screen_pos(imgui.ImVec2(inner_x, y))
    imgui.text_colored(colour.vec4, STATE_GLYPH[rec.state])
    working = rec.state.is_active
    if working:
        imgui.same_line(0.0, _RAIN_GAP)
        activity_rain(now, colour, phase_seed(f"{rec.node_id[0]}:{rec.node_id[1] or ''}"))
    imgui.same_line()

    if density == "ended":
        if rec.recalled is not None:
            # The file's account, right-aligned, and the title in what is left. No
            # spend: the file's figure is an estimate of a run this process did not
            # see, and Details is where it is shown with that said beside it.
            fact, warns = _closed(rec.recalled, now_wall)
            _small()
            fact_w = imgui.calc_text_size(fact).x
            _normal()
            badges, widths, badges_w = _badge_row(owed)
            owes_w = badges_w + _BADGE_GAP if badges else 0.0
            title = session_menu.card_title(rec)
            imgui.text_colored(
                P.text_dim.vec4,
                ellipsis(title, width - 54.0 - _PAD - fact_w - owes_w - _subs_width(signal)),
            )
            marker = _draw_subs(signal)
            _small()
            imgui.set_cursor_screen_pos(imgui.ImVec2(hi.x - _PAD - owes_w - fact_w, y + 2.0))
            imgui.text_colored((P.warn if warns else P.text_dim).vec4, fact)
            _normal()
            spans = _draw_badges(draw, badges, widths, hi.x - _PAD - badges_w, y, line_h)
        else:
            # One line, and no model on it: the two slots an ended card has left are
            # what it became and what it cost. A model that no longer runs anything is
            # history, and this is the one density with no room to spare for it.
            label, spend = STATE_LABEL[rec.state], card_spend(rec)
            _small()
            fact_w = (
                imgui.calc_text_size(label).x
                + imgui.get_style().item_spacing.x
                + imgui.calc_text_size(spend).x
            )
            _normal()
            imgui.text_colored(
                P.text_dim.vec4,
                ellipsis(
                    session_menu.card_title(rec),
                    width - 54.0 - _PAD - fact_w - _subs_width(signal),
                ),
            )
            marker = _draw_subs(signal)
            _small()
            imgui.set_cursor_screen_pos(imgui.ImVec2(hi.x - _PAD - fact_w, y + 2.0))
            imgui.text_colored(P.text_dim.vec4, label)
            imgui.same_line()
            imgui.text_colored(P.text_dim.vec4, spend)
            _normal()
        return _tail(
            snap,
            focus,
            state,
            rec,
            box,
            marker,
            spans,
            scope=scope,
            hovered=hovered,
            clicked=clicked,
            menu=menu,
            asked=asked,
            focused=focused,
            link_opened=link_opened,
            obligation_opened=obligation_opened,
        )

    badges, widths, badges_w = _badge_row(owed)
    # What one badge took, as a floor: a card with one kind is laid out as it was.
    title_room = width - (_PAD * 2 + 30.0) - (max(52.0, badges_w + 16.0) if owed else 42.0)
    if working:
        title_room -= _RAIN_GAP + RAIN_WIDTH
    imgui.text_colored(P.text_strong.vec4, ellipsis(session_menu.card_title(rec), title_room))

    if badges:
        spans = _draw_badges(draw, badges, widths, hi.x - _PAD - badges_w, y, line_h)
    else:
        elapsed = format_elapsed(
            (rec.ended_at if rec.ended_at is not None else now) - rec.started_at
        )
        _small()
        imgui.set_cursor_screen_pos(
            imgui.ImVec2(hi.x - _PAD - imgui.calc_text_size(elapsed).x, y + 2.0)
        )
        imgui.text_colored(P.text_dim.vec4, elapsed)
        _normal()

    topic_colour = P.danger if rec.state is AgentState.FAILED else P.text_dim
    spend = card_spend(rec)
    # Every card's own model, not its session's. A role can override it and
    # ``Role.model`` rides on ``AgentSpawned``, so on a sub-agent this is the slot
    # that says which. It is the id the CLI reported once there is one, as the
    # health pane shows it (``widgets.running_model``).
    model = short_model(running_model(rec)).replace("claude-", "")

    if density == "active":
        # One line for everything it is doing: health, state, topic, spend -- and, on
        # a sub-agent, the model in the space the ring would have taken. An agent that
        # wants nothing gets a reading, not a dossier.
        y += line_h
        imgui.set_cursor_screen_pos(imgui.ImVec2(inner_x, y + 2.0))
        _health(rec)
        _small()
        imgui.text_colored(colour.vec4, STATE_LABEL[rec.state])
        marker = _draw_subs(signal)
        _draw_commands(commands_waiting(owed))
        _draw_unread(unread)
        # A connector down is the session's and not its state (connectors R5).
        down = fleet_view.connector_marker(rec)
        if down is not None:
            imgui.same_line()
            imgui.text_colored(P.warn.vec4, down)
        imgui.same_line()
        spend_w = imgui.calc_text_size(spend).x
        model_w = imgui.calc_text_size(model).x + 6.0 if is_sub else 0.0
        # Read off the cursor, so the marker's width is charged automatically and
        # the topic is the one string on the line that gives way.
        room = hi.x - _PAD - spend_w - model_w - 8.0 - imgui.get_cursor_screen_pos().x
        imgui.text_colored(topic_colour.vec4, ellipsis(rec.topic, max(room, 20.0)))
        if is_sub:
            imgui.set_cursor_screen_pos(imgui.ImVec2(hi.x - _PAD - spend_w - model_w, y + 3.0))
            imgui.text_colored(P.text_dim.vec4, model)
        imgui.set_cursor_screen_pos(imgui.ImVec2(hi.x - _PAD - spend_w, y + 3.0))
        imgui.text_colored(P.text_dim.vec4, spend)
        _normal()
        return _tail(
            snap,
            focus,
            state,
            rec,
            box,
            marker,
            spans,
            scope=scope,
            hovered=hovered,
            clicked=clicked,
            menu=menu,
            asked=asked,
            focused=focused,
            link_opened=link_opened,
            obligation_opened=obligation_opened,
        )

    y += line_h
    imgui.set_cursor_screen_pos(imgui.ImVec2(inner_x, y))
    _small()
    imgui.text_colored(colour.vec4, STATE_LABEL[rec.state])
    marker = _draw_subs(signal)
    _draw_commands(commands_waiting(owed))
    _draw_unread(unread)
    # A connector down is the session's and not its state (connectors R5).
    down = fleet_view.connector_marker(rec)
    if down is not None:
        imgui.same_line()
        imgui.text_colored(P.warn.vec4, down)
    imgui.same_line()
    avail = width - (_PAD * 2 + 8.0) - (imgui.get_cursor_screen_pos().x - inner_x)
    imgui.text_colored(topic_colour.vec4, ellipsis(rec.topic, avail))
    _normal()

    # Health, model and spend side by side but never merged: context answers "should
    # I retire this session", cost answers "what has it spent", and a widget that
    # blends them answers neither (design 2.4).
    y += line_h
    imgui.set_cursor_screen_pos(imgui.ImVec2(inner_x, y + 2.0))
    _health(rec)
    _small()
    imgui.text_colored(P.text_dim.vec4, model)
    imgui.set_cursor_screen_pos(imgui.ImVec2(hi.x - _PAD - imgui.calc_text_size(spend).x, y + 3.0))
    imgui.text_colored(P.text.vec4, spend)
    _normal()

    return _tail(
        snap,
        focus,
        state,
        rec,
        box,
        marker,
        spans,
        scope=scope,
        hovered=hovered,
        clicked=clicked,
        menu=menu,
        asked=asked,
        focused=focused,
        link_opened=link_opened,
        obligation_opened=obligation_opened,
    )


def _tail(
    snap: Snapshot,
    focus: FocusState,
    state: RailState,
    rec: AgentRecord,
    box: _Box,
    marker: tuple[float, float, float, float] | None,
    badges: Sequence[_BadgeSpan] = (),
    *,
    scope: Scope,
    hovered: bool,
    clicked: bool,
    menu: session_menu.Wiring | None = None,
    asked: bool = False,
    focused: bool = False,
    link_opened: Callable[[], None] | None = None,
    obligation_opened: Callable[[], None] | None = None,
) -> float:
    """
    What every density class does once it has drawn its own reading: resolve the
    frame's click, draw the card's menu if it is open, close the card out, and
    report where it ended.

    Four targets share this card's one ``invisible_button`` -- the disclosure,
    each badge, each channel line, and everything else -- so the click is
    resolved in one place and they are mutually exclusive. A disclosure that also
    selected is one gesture doing two things, and the one it does second is the
    one nobody asked for.

    **A badge selects what it announces**: the oldest obligation of its kind
    under the card's scope (``FocusState.to_kind``), which is what its count
    counts. The card body selects the oldest of any kind, and a badge that did
    the same would put a parked call under the cursor of an operator who clicked
    the decision badge beside it. ``obligation_opened`` is then called so the
    shell can bring DETAIL in front, where FOCUS acts on it.

    Only the disclosure, the badges and the channel lines need this. A sub-agent's card is a
    sibling in the group with a button of its own, so ImGui routes its clicks and
    nothing here has to know it exists.
    """
    _draw_kept(box)
    _draw_links(box)
    on_marker = hovered and _on_marker(marker)
    mouse = imgui.get_mouse_pos()
    on_badge = _badge_at(badges, mouse.x, mouse.y) if hovered and not on_marker else None
    on_link = _link_at(box, mouse.y) if hovered and not on_marker and on_badge is None else None
    if on_marker or on_badge is not None or on_link is not None:
        imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

    if clicked:
        if on_marker:
            state.toggle(rec.node_id[0])
        elif on_badge is not None:
            # A badge drawn from this frame's snapshot always finds its kind;
            # should it not, the cursor stays and nothing is brought forward.
            if focus.to_kind(snap, rec.node_id, on_badge, scope=scope):
                if obligation_opened is not None:
                    obligation_opened()
        elif on_link is not None:
            # A channel line is the link's and not the card's: its thread, in
            # DETAIL, read from this card.
            focus.to_link(on_link, rec.node_id)
            if link_opened is not None:
                link_opened()
        else:
            # The same scope the highlight was derived from, so the card that
            # lights and the card that was clicked are the same card by construction.
            focus.to_node(snap, rec.node_id, scope=scope)

    if menu is not None:
        # Inside the card's ID scope, so each card's popup is its own. The menu
        # acts on the card it was opened on and does not move the cursor: the
        # cursor is what an approval key answers for, and a right-click that
        # moved it would retarget that key as a side effect of looking.
        session_menu.draw_popup(
            menu,
            rec,
            by_mouse=asked,
            focused=focused,
            # Under the card's first line, inset past the focus bar: a menu the
            # key opened is beside the card it belongs to wherever the pointer is.
            anchor=(box.origin.x + 24.0, box.origin.y + imgui.get_text_line_height() + _PAD),
        )

    _end(box.outer_x, box.origin.y, box.height)
    imgui.pop_id()
    return box.origin.y + box.height


def _draw_kept(box: _Box) -> None:
    """
    The card's kept line, in the small face and dim as a channel line is: it is
    a standing fact about the card, and what it names is acted on elsewhere.
    """
    if box.kept is None:
        return
    line_h = imgui.get_text_line_height_with_spacing()
    x = box.origin.x + _PAD + 4.0
    _small()
    imgui.set_cursor_screen_pos(imgui.ImVec2(x, _links_top(box, line_h) - line_h + 2.0))
    imgui.text_colored(
        P.text_dim.vec4, ellipsis(drawable.text(box.kept), max(box.right - _PAD - x, 20.0))
    )
    _normal()


def _draw_links(box: _Box) -> None:
    """
    The card's channel lines, at its foot in the rows its height was given for
    them, in the small face and dim: a link is a standing fact about the card
    and not something it owes.
    """
    if not box.links:
        return
    line_h = imgui.get_text_line_height_with_spacing()
    x = box.origin.x + _PAD + 4.0
    y = _links_top(box, line_h)
    room = max(box.right - _PAD - x, 20.0)
    _small()
    for _, line in box.links:
        imgui.set_cursor_screen_pos(imgui.ImVec2(x, y + 2.0))
        imgui.text_colored(P.text_dim.vec4, ellipsis(line, room))
        y += line_h
    _normal()


def _links_top(box: _Box, line_h: float) -> float:
    """Where the card's first channel line is drawn (``_draw_links``)."""
    return box.origin.y + box.height - _PAD - line_h * len(box.links)


def _link_at(box: _Box, y: float) -> Channel | None:
    """
    The link whose channel line is at height ``y`` on the card, the rows
    ``_draw_links`` drew them in, and None above the first and below the last.
    """
    if not box.links:
        return None
    line_h = imgui.get_text_line_height_with_spacing()
    row = int((y - _links_top(box, line_h)) // line_h)
    return box.links[row][0] if 0 <= row < len(box.links) else None


def _end(outer_x: float, top: float, height: float) -> None:
    """
    Return the cursor to just after the card and claim the inter-card gap.

    ``outer_x`` is the group's left edge, not the card's: a card indented inside a
    group must leave the cursor where the *next* card starts, or each member would be
    indented relative to the last and the group would walk off the right of the pane.

    The gap has to be a real item (Dummy) rather than a cursor offset: moving the
    cursor past the last submitted item does not grow the window's content bounds,
    and ImGui asserts on that rather than silently clipping.
    """
    imgui.set_cursor_screen_pos(imgui.ImVec2(outer_x, top + height))
    imgui.dummy(imgui.ImVec2(1.0, 4.0))
