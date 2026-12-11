"""
The cursor. Singular, and that is the whole point.

The layout this replaces had two: ``view.selected`` was a NodeId that DETAIL
followed, ``review.selected`` was a pending-approval id that TRANSCRIPT and TALK
followed, nothing constrained them to agree, and no pixel indicated when they did
not. An operator could approve a write belonging to one agent while reading the
transcript of another, and both panes looked correct.

That is not fixable by being careful, because the two values were independently
assignable by design. It is fixed by there being one value, with everything else
derived from it:

    the cursor names an obligation, or -- when there is nothing to answer -- a node.
    Whichever it names, the other is computed, never stored.

It can also name a link between leads, whose thread DETAIL draws (``OnLink``). That
names no obligation, so no approve key answers for anything under it.

Identity is a key, never an index. ``needs_you`` is sorted by age and reorders
whenever anything arrives or is answered, so a positional cursor would quietly
retarget itself between frames (I6) -- and this is the cursor that decides which
agent an ``approve`` keystroke applies to.
"""

from __future__ import annotations

import enum
from collections import deque
from dataclasses import dataclass, field
from typing import Any, assert_never

from ..channels.records import Channel, ChannelId
from ..model import CommandOwed, NodeId, Obligation, ObligationKind, Snapshot


class Scope(enum.Enum):
    """
    What a cursor target answers for: itself, or everything in its session.

    **Passed, never inferred, and that is the whole point.** ``node[1] is None`` says
    a node is a root. It cannot say whether that root is standing in for its whole
    session -- which a *collapsed* group's card does, because its sub-agents have no
    card of their own -- or standing only for itself, which the same card does the
    moment the group opens and they get one. No NodeId can express that difference,
    because it is a fact about what is on screen rather than about the node.

    Inferring it meant the highlight and the click each worked it out separately, and
    they disagreed: clicking an open root resolved session-wide, selected one of its
    members, lit *that* card and scrolled away from the one that was clicked. Two
    expansion-aware code paths is how that got in; one scope value shared by both is
    what stops it coming back.
    """

    AGENT = "agent"
    SESSION = "session"


def covers(scope: Scope, node: NodeId, other: NodeId) -> bool:
    """
    Whether ``other`` is an agent that ``node`` answers for under ``scope``.

    The single predicate. A rail card derives its highlight, its click, its badge and
    its density from one call to this with one scope value, so it cannot light for
    one agent and select another.
    """
    return other[0] == node[0] if scope is Scope.SESSION else other == node


def _on_fleet(snap: Snapshot, node: NodeId) -> bool:
    """Whether ``node`` exists and its session has not been taken off the fleet."""
    return node in snap.nodes and not snap.off_fleet(node[0])


def _ran_here(snap: Snapshot, node: NodeId) -> bool:
    """
    Whether ``node`` is the root of a session this process ran and that is on
    the fleet: what an unchosen cursor may rest on.
    """
    record = snap.nodes[node]
    return record.parent is None and record.recalled is None and not snap.off_fleet(node[0])


@dataclass(frozen=True, slots=True)
class OnObligation:
    """Pointed at something waiting on the operator."""

    key: str


@dataclass(frozen=True, slots=True)
class OnNode:
    """
    Pointed at a session rather than at something it is asking for.

    ``pinned`` separates the two ways this happens, and they must not behave alike:

    * **Pinned** -- the operator clicked a card with no obligations. A deliberate
      "show me this session", which is also the gesture that opens FOCUS. It holds
      even when work arrives, because yanking someone off the session they just
      asked for is the same failure as auto-switching the layout under them.
    * **Unpinned** -- nowhere better to point. Either nothing has ever needed
      attention, or the operator just cleared the last obligation. This yields to
      the queue the moment there is a queue again.

    Without the distinction the unpinned case sticks: the cursor settles on a node
    during the seconds before the first agent asks for anything, and then never
    moves to the inbox. The rail highlights a card, the inbox lists rows with none
    of them expanded, and every pixel looks correct.
    """

    node: NodeId
    pinned: bool = False


@dataclass(frozen=True, slots=True)
class OnDeparted:
    """
    Pointed at where a command's row was, and at nothing that can be answered.

    The command under the cursor left the queue: its agent withdrew it, it was
    refused, it ended. ``left`` is that obligation as the cursor last saw it,
    so the queue can say what went.

    **Nothing takes its place under the cursor.** A command's row is the one
    row whose presses all take the mouse, so the press that follows its going
    is a mouse button already on its way down -- and the row that slides into
    the position, opened there, would put its own buttons under it: an
    approval's ``approve`` where ``run it`` was. So this target names no
    obligation, yields to nothing that arrives, and is left only by an act of
    the operator's -- ``move``, ``to_obligation``, ``to_node``.

    It is not what keeps a command from being read unasked. The cursor may come
    to rest on a command by any route, and a command's row shows none of its
    text until the operator opens that row (``command_view.CommandViewState``).

    ``after`` is the keys of the rows that stood below it when it went, in
    their order. Where it was is ahead of the first of them still in the queue
    (``position``): a key and not an index, because the queue goes on changing
    under a mark that stays.
    """

    left: Obligation
    after: tuple[str, ...] = ()

    def position(self, snap: Snapshot) -> int:
        """
        Where in ``snap``'s queue the row was: the index of the row it would
        stand ahead of, and the queue's length when every row that was below
        it has gone too.
        """
        below = set(self.after)
        return next(
            (i for i, o in enumerate(snap.needs_you) if o.key in below), len(snap.needs_you)
        )


@dataclass(frozen=True, slots=True)
class OnLink:
    """
    Pointed at a link between leads: its thread, which DETAIL draws. Reached by
    a click on one of a card's channel lines.

    ``node`` is the card the line was on. It is what the panes that follow a
    session keep following, and what lights that card, so reading a link does
    not take the operator off the session it was reached from.

    **It is a pin**, as a pinned ``OnNode`` is: the operator asked to read this,
    so nothing that arrives in the queue takes the cursor off it. It is left only
    by an act of the operator's -- ``move``, ``to_obligation``, ``to_node``, or
    another line.

    ``name`` is the link's name when it was pointed at, so that a link the store
    no longer holds can still be said by name (``FocusState.link_gone``). Read
    for nothing else: while the store holds the link, its own record is what is
    drawn.
    """

    link: ChannelId
    node: NodeId
    name: str


Target = OnObligation | OnNode | OnDeparted | OnLink


def keepable(target: Target) -> bool:
    """Whether the operator chose ``target``: not a mark (``OnDeparted``) or an unpinned node."""
    if isinstance(target, OnNode):
        return target.pinned
    return not isinstance(target, OnDeparted)


def encode_pin(pin: Target) -> dict[str, Any] | None:
    """
    ``pin`` as plain JSON; None for one that does not outlive the process (an
    obligation's key names a parked call or question of this run).
    """
    match pin:
        case OnNode(node=node):
            return {"kind": "node", "node": list(node)}
        case OnLink(link=link, node=node, name=name):
            return {"kind": "link", "link": link, "node": list(node), "name": name}
        case OnObligation() | OnDeparted():
            return None
        case _:
            assert_never(pin)


def decode_pin(raw: object) -> Target | None:
    """
    The pin ``encode_pin`` wrote as ``raw``; None for anything else, never an error.
    """
    match raw:
        case {"kind": "node", "node": [str() as session, (str() | None) as agent]}:
            return OnNode((session, agent), pinned=True)
        case {
            "kind": "link",
            "link": str() as link,
            "node": [str() as session, (str() | None) as agent],
            "name": str() as name,
        }:
            return OnLink(link, (session, agent), name)
        case _:
            return None


def obligation_by_key(snap: Snapshot, key: str) -> Obligation | None:
    """The obligation of ``snap``'s queue with this key, if it is still there."""
    return next((o for o in snap.needs_you if o.key == key), None)


def resolves(snap: Snapshot, target: Target) -> bool:
    """Whether what ``target`` names is still there to be shown in ``snap``."""
    match target:
        case OnObligation(key=key):
            return obligation_by_key(snap, key) is not None
        case OnNode(node=node):
            return _on_fleet(snap, node)
        case OnLink(link=link):
            return link in snap.channels
        case OnDeparted():
            return False
        case _:
            assert_never(target)


@dataclass
class FocusState:
    """
    Presentation state, not store state: where the operator is looking.

    ``_index`` is a memory of where the cursor sat in the queue, kept **only** so
    that a row leaving from under the cursor is followed from where it was: by
    the row that took its place, or, for a command, by a mark of what left
    (``OnDeparted``). It is never the identity -- resolution always goes
    through the key first, and this is consulted only once the key has stopped
    matching anything.
    """

    target: Target | None = None
    _index: int = 0
    # The node the cursor was last resolved to. Not a second cursor: nothing reads
    # it to answer "where is the cursor". It exists so that answering the last
    # obligation leaves the operator looking at the session they just dealt with,
    # instead of being thrown to the top of the tree at the moment the queue empties.
    _last_node: NodeId | None = None
    # The obligation the cursor's key named when it was last resolved or
    # pointed. What ``OnDeparted`` is built from once the key matches nothing.
    _seen: Obligation | None = None
    # What the operator chose and left, and what was stepped back over: targets,
    # never what they rendered, so a step shows the thing as it now is.
    back: deque[Target] = field(default_factory=lambda: deque(maxlen=20))
    ahead: list[Target] = field(default_factory=list)
    pins: list[Target] = field(default_factory=list)

    # -- resolution ------------------------------------------------------------

    def obligation(self, snap: Snapshot) -> Obligation | None:
        """The obligation under the cursor, if it is on one and it still exists."""
        if not isinstance(self.target, OnObligation):
            return None
        return obligation_by_key(snap, self.target.key)

    def node(self, snap: Snapshot) -> NodeId | None:
        """
        The node under the cursor. **Derived**, never stored alongside the
        obligation -- storing it is what let the two disagree.

        Never a node of a session that is off the fleet (``Snapshot.off_fleet``),
        whatever the target still names: every pane that follows the cursor asks
        here, and such a session is drawn nowhere. Asked here as well as in
        ``settle`` so that it holds for a snapshot ``settle`` has not seen.
        """
        current = self.obligation(snap)
        if current is not None:
            return current.node
        if isinstance(self.target, OnNode) and _on_fleet(snap, self.target.node):
            return self.target.node
        if isinstance(self.target, OnDeparted) and _on_fleet(snap, self.target.left.node):
            # The session just dealt with, so the panes that follow the cursor
            # stay where the operator was looking.
            return self.target.left.node
        if isinstance(self.target, OnLink) and _on_fleet(snap, self.target.node):
            return self.target.node
        return None

    def link(self, snap: Snapshot) -> Channel | None:
        """The link under the cursor, if it is on one and the store still holds it."""
        if not isinstance(self.target, OnLink):
            return None
        return snap.channels.get(self.target.link)

    def link_gone(self, snap: Snapshot) -> OnLink | None:
        """
        The cursor's link target when the store no longer holds that link, and
        None otherwise. The target stays where it was, as ``OnDeparted`` does:
        what was being read went, and nothing else is put in front of the
        operator in its place.
        """
        target = self.target
        if isinstance(target, OnLink) and target.link not in snap.channels:
            return target
        return None

    @property
    def departed(self) -> OnDeparted | None:
        """Where the row under the cursor was, if it left and the operator has not moved since."""
        return self.target if isinstance(self.target, OnDeparted) else None

    def index(self, snap: Snapshot) -> int | None:
        """Position in the queue, for the rendering pass. Not identity."""
        if not isinstance(self.target, OnObligation):
            return None
        return next(
            (i for i, o in enumerate(snap.needs_you) if o.key == self.target.key),
            None,
        )

    def owed_by(
        self, snap: Snapshot, node: NodeId, scope: Scope, kind: ObligationKind | None = None
    ) -> Obligation | None:
        """
        The oldest obligation ``node`` answers for under ``scope``, if any; of
        ``kind`` alone when it is given.
        """
        owed = [
            o
            for o in snap.needs_you
            if covers(scope, node, o.node) and (kind is None or o.kind is kind)
        ]
        return min(owed, key=lambda o: o.since) if owed else None

    # -- movement --------------------------------------------------------------

    def settle(self, snap: Snapshot, *, keep_session: bool = False) -> None:
        """
        Keep the cursor on something real. Called once per frame, before drawing.

        Three cases, and the second is the one that makes the inbox feel right:

        * still valid -- remember where it sits, and leave it alone.
        * pointed at an obligation that has just left the queue -- land on
          whatever now occupies that position, so a run of approvals can be
          worked without the cursor jumping back to the top between each one.
          **Unless a command is what left**: then the cursor rests on where
          the row was and on no row (``OnDeparted``), until the operator moves
          it. A command may be what is landed on: its row is closed until the
          operator opens it.
        * pointed at nothing, with work waiting -- take the oldest.

        **Nothing chooses a closed card, and nothing stays on a removed one.**
        With no queue the cursor defaults to the first session this process ran
        that is still on the fleet, and to nothing when there is none: a session
        recalled from its file (``AgentRecord.recalled``) has no transcript, no
        board and no health to show, so landing on the oldest of them at startup
        would open every pane on "not loaded". The operator can still point at
        one, and a click holds. A session taken off the fleet
        (``Snapshot.off_fleet``) is dropped as a target, pinned or not: the pin
        said "show me this" about a card that is no longer drawn. That check
        follows the return to ``_last_node`` below, so it is also what keeps
        the cursor from going back to one.

        A link target (``OnLink``) is left as it is, whatever arrives and
        whether or not the store still holds its link (``link_gone``).

        **``keep_session`` is FOCUS** (planning/2026-11-20-focus-keeps-the-
        operator-on-one-session.md). There the operator works one session
        through DETAIL and nothing on screen lists the other sessions' rows,
        so landing on "whatever now occupies that position" would swap the
        session under them unannounced. With it set, nothing here moves the
        cursor to another session: an obligation that leaves is followed only
        by another of the same session's, and with none the cursor stays on
        the session; a session the cursor merely rests on takes its own new
        work and nobody else's. Passed by the caller from the layout's name,
        not read off whether NEEDS YOU is drawn (``review.queue_on_screen``):
        the rule is about the layout the operator chose, and TRIAGE keeps
        landing on the next row whichever panes are open. A cursor that names
        nothing still takes the queue's oldest -- no session is held then.
        """
        if isinstance(self.target, OnObligation):
            at = self.index(snap)
            if at is not None:
                self._index = at
                self._seen = snap.needs_you[at]
            elif (left := self._left()) is not None:
                self.target = OnDeparted(left, tuple(o.key for o in snap.needs_you[self._index :]))
            elif keep_session and (held := self._held_node()) is not None:
                # Unpinned, so leaving FOCUS for TRIAGE hands the cursor back to
                # the queue as a resolve there would have.
                nearest = self._nearest_in_session(snap, held[0])
                if nearest is not None:
                    self._point(nearest)
                else:
                    self.target = OnNode(held)
            elif snap.needs_you:
                self._index = min(self._index, len(snap.needs_you) - 1)
                self._point(snap.needs_you[self._index])
            else:
                # Nothing left to answer. Stay on the session just dealt with rather
                # than blanking, so clearing the queue does not also throw away
                # where the operator was looking. _last_node still holds the
                # previous frame's reading, which is exactly the one wanted here.
                self.target = OnNode(self._last_node) if self._last_node else None

        if isinstance(self.target, OnNode):
            if not _on_fleet(snap, self.target.node):
                self.target = None
            elif snap.needs_you and not self.target.pinned:
                # Nothing chose this node; the queue did not exist when the cursor
                # landed here. Now it does, so it takes precedence -- prefer this
                # node's own oldest obligation, and otherwise drop to None so the
                # block below takes the queue's oldest.
                #
                # Deliberately not `to_node`. That pins when the node owes nothing,
                # which is right for a click and wrong here: a pin is the operator
                # saying "show me this", and nothing was said. Routing through it
                # made an unpinned cursor pin *itself* the moment work arrived in
                # any other session, which is precisely the stuck cursor OnNode is
                # split in two to prevent.
                # Inferred here, and only here. A bare OnNode has no card behind it
                # to say what it stands for -- nothing chose it -- so the node's own
                # shape is the only information available, and a root preferring its
                # session keeps the cursor near where the operator was looking. A
                # card must not infer; see Scope.
                node = self.target.node
                owed = self.owed_by(snap, node, Scope.SESSION if node[1] is None else Scope.AGENT)
                if owed is None and keep_session:
                    # FOCUS: the session is what is held, so a sub-agent's
                    # siblings are still in it; another session's rows are not.
                    owed = self.owed_by(snap, node, Scope.SESSION)
                if owed is not None:
                    self._point(owed)
                elif not keep_session:
                    self.target = None
                at = self.index(snap)
                self._index = at if at is not None else 0

        if self.target is None:
            if snap.needs_you:
                self._index = 0
                self._point(snap.needs_you[0])
            else:
                first = next((n for n in snap.order if _ran_here(snap, n)), None)
                self.target = OnNode(first) if first is not None else None

        # Recorded from the resolved cursor, not from whichever branch ran, so it is
        # set however the cursor got where it is.
        resolved = self.node(snap)
        if resolved is not None:
            self._last_node = resolved

    def _held_node(self) -> NodeId | None:
        """
        The node of the obligation that has just gone from under the cursor:
        the one ``_seen`` names when it is that obligation, and otherwise the
        node the cursor last resolved to.
        """
        seen = self._seen
        if seen is not None and isinstance(self.target, OnObligation):
            if seen.key == self.target.key:
                return seen.node
        return self._last_node

    def _nearest_in_session(self, snap: Snapshot, session: str) -> Obligation | None:
        """
        ``session``'s row nearest where the cursor sat: the first of its rows at
        or below that position, and otherwise the last above it -- so a run of
        one session's rows is worked in queue order, as TRIAGE works the queue.
        """
        rows = [(i, o) for i, o in enumerate(snap.needs_you) if o.node[0] == session]
        below = [o for i, o in rows if i >= self._index]
        if below:
            return below[0]
        return rows[-1][1] if rows else None

    def _left(self) -> CommandOwed | None:
        """
        The command that has just gone from under the cursor, with a queue
        left or without one; None when what went was not a command, and the
        next row may take the cursor.
        """
        seen = self._seen
        if not isinstance(seen, CommandOwed) or not isinstance(self.target, OnObligation):
            return None
        # A key no snapshot resolved for this cursor: nothing was on screen
        # under it, so there is nothing to say has gone.
        return seen if seen.key == self.target.key else None

    def move(self, snap: Snapshot, delta: int) -> None:
        """
        Step through the queue. Clamped, not wrapped.

        From where a row was (``OnDeparted``), a step down lands on the row
        that took its position and a step up on the one above it -- each
        clamped as any step is, so from where the first row was both land on
        the first row, and from where the last was both land on the last.
        """
        if not snap.needs_you:
            return
        last = len(snap.needs_you) - 1
        if isinstance(self.target, OnDeparted):
            at = self.target.position(snap)
            nxt = max(0, min(last, at + delta - 1 if delta > 0 else at + delta))
        else:
            found = self.index(snap)
            nxt = 0 if found is None else max(0, min(last, found + delta))
        self._index = nxt
        self.to_obligation(snap.needs_you[nxt])

    def to_obligation(self, obligation: Obligation) -> None:
        self.select(OnObligation(obligation.key))
        self._seen = obligation

    def _point(self, obligation: Obligation) -> None:
        """Rest on ``obligation``, unrecorded: ``settle``'s own move."""
        self.target = OnObligation(obligation.key)
        self._seen = obligation

    def to_link(self, link: Channel, node: NodeId) -> None:
        """Point at ``link``'s thread, from the card of ``node`` (``OnLink``)."""
        self.select(OnLink(link.id, node, link.name))

    def to_kind(self, snap: Snapshot, node: NodeId, kind: ObligationKind, *, scope: Scope) -> bool:
        """
        Point at the oldest obligation of ``kind`` that ``node`` answers for under
        ``scope``: what a click on a card's badge for that kind does. False, and
        the cursor left where it was, when there is none -- a badge drawn from a
        snapshot the store has since moved past -- because the badge announced
        that kind and nothing else may stand in for it.

        An operator act like ``to_node``, so it may change session in FOCUS too
        (``settle``'s ``keep_session`` holds against what nobody asked for). A
        command it lands on is not opened: its row stays closed until the
        operator opens it there (``command_view.CommandViewState``).
        """
        owed = self.owed_by(snap, node, scope, kind)
        if owed is None:
            return False
        self.to_obligation(owed)
        return True

    def to_node(self, snap: Snapshot, node: NodeId, *, scope: Scope) -> None:
        """
        Point at an agent, by way of the oldest obligation it answers for.

        This is what a click on a rail card does. It moves the one cursor; it does
        **not** filter the inbox. A filtered inbox can hide the oldest item in the
        application while still looking like the inbox, which is defect 2 coming back
        wearing a different coat -- scoping is available one level up, on the project
        header, where it is a deliberate act that can announce itself.

        ``scope`` is required rather than defaulted. A default is the inference this
        parameter exists to remove, and it would be silently wrong for exactly the
        caller that forgot to think about it.
        """
        owed = self.owed_by(snap, node, scope)
        if owed is not None:
            self.to_obligation(owed)
        else:
            # Pinned: an explicit ask for a session with nothing waiting. This is
            # the gesture that opens FOCUS, and it must survive work arriving
            # elsewhere or FOCUS would be unusable whenever the queue is not empty.
            self.select(OnNode(node, pinned=True))

    def select(self, new: Target) -> None:
        """
        The operator selects ``new``: what the cursor leaves goes on ``back`` and
        ``ahead`` is gone. ``settle`` and the steps below move without recording.
        """
        if self.target != new:
            if self.target is not None and keepable(self.target):
                self.back.append(self.target)
            self.ahead.clear()
        self.target = new

    def go_back(self, snap: Snapshot) -> bool:
        """Step to the latest earlier target that still resolves; False when none."""
        return self._step(snap, forward=False)

    def go_ahead(self, snap: Snapshot) -> bool:
        """Step to the latest target stepped back over that still resolves."""
        return self._step(snap, forward=True)

    def _step(self, snap: Snapshot, *, forward: bool) -> bool:
        """Move to the last of the trail that resolves, dropping those that do not."""
        source, other = (self.ahead, self.back) if forward else (self.back, self.ahead)
        while source:
            target = source.pop()
            if resolves(snap, target):
                if self.target is not None and keepable(self.target):
                    other.append(self.target)
                self.target = target
                return True
        return False

    def toggle_pin(self) -> None:
        """Pin the target under the cursor, or unpin it when it is pinned."""
        if self.target in self.pins:
            self.pins.remove(self.target)  # type: ignore[arg-type]
        elif self.target is not None and keepable(self.target):
            self.pins.append(self.target)
