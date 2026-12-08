"""
Approval decisions: the draft state behind a review, and the way one leaves.

Not a pane. The queue and the diff live in ``inbox.py``, where an approval is one
of three kinds of obligation and its diff opens inside the row rather than in a
second pane with a second cursor. What is left here is the part that is about
*deciding* rather than about drawing: the half-typed rejection reason, the edited
arguments, the batch forms, and the keyboard.

Driven by the keyboard. The layout matters less than not reaching for the mouse
forty times an hour: j/k move, a approves, r rejects, e edits. Buttons stay for
discovery.

Everything here is presentation state (design §6). The decision leaves through the
Bridge, and the store learns about it when the gate emits ApprovalResolved -- so
what is rendered is always what the agent actually saw, never an optimistic guess.
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field

from imgui_bundle import imgui

from .. import launchrequest, trust
from ..bridge import Bridge, Decision
from ..gate.policy import requires_containment
from ..gate.rows import command_shown
from ..gate.tools import SESSION_REQUEST_TOOL, connector, markable
from ..model import (
    ApprovalNeeded,
    Edit,
    HoldKind,
    InPlace,
    NewClone,
    NewWorktree,
    NodeId,
    PendingApproval,
    ReadAgain,
    Remedy,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
    RequestResolution,
    Snapshot,
    TrustDirectory,
)
from . import fleet_view, health
from .command_view import ARM_DELAY_S
from .focus import FocusState

# Keys that act on the selected item. Kept in one place because the help line and
# the handler must not drift apart.
SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("j / k", "next / previous"),
    ("a", "approve"),
    ("r", "reject"),
    ("e", "edit arguments"),
    ("A", "approve all from this agent"),
    ("esc", "cancel edit / confirm; after typing, makes these keys act again"),
)

# How many lines of one text a pane puts on screen unasked; past it the pane sets
# the head and offers the rest (``head_lines``). A text handed to the typesetting
# library is read and laid out whole in the frame that first draws it, 33 ms for
# each thousand lines of markdown (``profile_seam.py``, in git history at ``5a547fb``;
# ``HANDOFF-advtext.md`` has the table): four frames at
# this bound, once, and a stall the operator did not ask for past it -- so they
# are asked.
#
# Here, and not in either pane that applies it: DETAIL and the inbox row show one
# parked call and must cut its body at one place, ``detail`` imports ``inbox``, and
# what the cut costs is this module's -- the lines a pane leaves unset are what it
# reports to ``ReviewState.body_shown``, and ``withheld`` holds the approve on them.
SETTLED_LINES = 2000

# The two panes that show a parked call, as each names itself to ``body_shown`` and
# ``pane_drew``.
INBOX, DETAIL = "inbox", "detail"

NOT_DRAWN = (
    "not sent - this call's body had not been drawn since the cursor reached it when "
    "approve was asked for; ask again"
)
NOT_WHOLE = (
    "not sent - this call's body was not all on screen when approve was asked for; "
    "ask again once it is"
)
# Said above a parked call's body by each pane that draws it, where the arguments
# drawn are not character for character the ones sent (``PendingApproval.args``).
# ``printf '\\udc80'`` is a command a shell understands, so the escape alone would
# read as something the agent typed.
ESCAPED = (
    "not all of this is text: the arguments hold a code unit that is no character "
    "(a lone surrogate, a NUL), or a backslash that spells the escape of one. A "
    "Bash command spells each out as its row does (a NUL \\x00, a lone surrogate "
    "\\u{DC80}, a backslash doubled); any other argument draws each as \\uXXXX, "
    "and such a backslash as \\u005c. Approve sends the call as the agent made it."
)
# Said of the single approve of a request for a session pressed sooner than
# ``ARM_DELAY_S`` after its body was first whole on screen (S12): ``a`` pressed
# twice approves the row above and then this one, drawn whole for one frame
# between. ``command_view`` answers the same hazard with the same delay.
TOO_SOON = (
    f"not sent - a session is started only once its request has been whole on screen "
    f"for {ARM_DELAY_S:g}s; ask again"
)
# Said of the one-press remedy (``apply_remedy``) of a held request, pressed before the plan
# it approves had been on screen whole for ``ARM_DELAY_S``: the press approves what the
# remedy makes of the call, which the row drew beside the button
# (``inbox.request_said``), and the dwell is on that plan and not on the call's body.
PLAN_TOO_SOON = (
    f"not sent - the plan this button approves has not been on screen whole for "
    f"{ARM_DELAY_S:g}s: it is drawn on this row beside the button; ask again"
)
# Said of "trust this directory and approve" (``TrustDirectory``) when the trust could not
# be recorded (``trust.grant`` raised), ahead of why: nothing is approved on a trust the
# store does not hold, since the next request there would be held with no reason given.
NOT_TRUSTED = "not sent - the directory was not trusted, so nothing was approved: "
# Said of an approve of a request for a session that pptmstr resolved to no
# worktree when it parked (``PendingApproval.resolved``), ahead of the hold's words.
REQUEST_HELD = "not sent - this request starts nothing as it stands: "
# Said of an approve of a request the operator edited, while the edited call has
# not been read (``request_reading``).
REREADING = (
    "not sent - re-reading the edited request: the read was started, so approve "
    "again once this row shows what it resolves to"
)
# Said of an approve by any route, a batch included, and worded for all of them.
PANE_FAILED = (
    "not sent - a pane that shows parked calls failed to draw when approve was asked "
    "for, and nothing is approved over one; reject still works"
)


@dataclass(frozen=True, slots=True)
class Refusal:
    """
    An approve that was asked for and not sent: the pending ids it covered, and why.

    Worded in the past tense on purpose. It is a record of one request, shown on the
    rows it covered until a decision is sent or it is cancelled, and it stays true
    after the body it was refused over is on screen.
    """

    asked: frozenset[str]
    text: str


@dataclass
class Hold:
    """
    Whether the letter keys are the operator's shortcuts or the operator's prose.

    A text box can stop existing under the person typing in it: the decision is
    withdrawn by its asker, the parked call is settled by its agent ending, the
    session closes. The queue's cursor then lands on the next row, Dear ImGui lets
    go of the keyboard one frame later, and nothing the operator did marks the
    moment -- the next ``a`` of a sentence would approve a call nobody read. So
    having the keyboard free is not enough to act on a key.

    **The rule.** Once a text box has had the keyboard, no shortcut acts until the
    operator has shown they are no longer typing, and there are two ways to show
    it: Escape, or a mouse click. Neither can be part of a sentence. It is one rule
    for every text box in the application and for every way a box goes, because
    it asks only what the keyboard was last doing and never which box or why.

    What it costs: an operator who types anything -- a reason, a reply, an edit --
    presses Escape or clicks once before ``j``/``k``/``a`` answer again, including
    after a reply sent with Ctrl+Enter, since sending puts the caret back in the
    box, and after ``r`` or ``e``, which open a box (``begin``). ``held`` is what
    the inbox reads to say so, so dead keys are explained.

    A click made while the box still has the keyboard counts if the box is not
    there on the next frame: that is clicking a button to leave it. A click made
    in a box that then stays is followed by a frame of typing, which re-arms.
    """

    # A text box has had the keyboard and nothing since has shown the typing over.
    typing: bool = False
    # ``typing``, in a frame where no text box has the keyboard: the keys are dead
    # and the operator is owed the reason.
    held: bool = False
    # Whether the last frame a text box had the keyboard carried Escape or a click.
    _leaving: bool = False
    # What the last ``step`` answered: whether a bare key may act on this frame.
    # Kept because the step is taken once a frame and more than its caller acts
    # on keys (``app._handle_keys``), and no reading of ``typing`` afterwards
    # tells the frame that ends a hold from one nothing was typed before.
    free: bool = True

    def step(self, *, text_input: bool, gesture: bool) -> bool:
        """
        Once per frame. Whether a shortcut may act on this frame's keys, which is
        also left in ``free`` until the next step.

        ``text_input`` is whether a text box has the keyboard; ``gesture`` is
        whether Escape or a mouse button went down this frame. The frame that ends
        a hold acts on nothing either: the Escape that ends it is not also the
        Escape that cancels an edit on a row the cursor was moved to.
        """
        self.free = self._stepped(text_input, gesture)
        return self.free

    def begin(self) -> None:
        """
        A shortcut has just opened a text box: the hold starts at that keypress.

        A box asked for on this frame has the keyboard a frame or more later, or
        only once it is clicked, and until then no text box has it -- so the
        first letters of what the operator types next would be read as
        shortcuts, and a reason beginning with ``a`` approved the call it was
        rejecting. From here the keys are prose until Escape or a click, as
        after any typing, whether or not the box ever takes the keyboard.
        """
        self.typing = True
        self.held = False
        self._leaving = False
        self.free = False

    def _stepped(self, text_input: bool, gesture: bool) -> bool:
        if text_input:
            self.typing = True
            self.held = False
            self._leaving = gesture
            return False
        if not self.typing:
            return True
        if gesture or self._leaving:
            self.typing = False
            self.held = False
            self._leaving = False
        else:
            self.held = True
        return False


@dataclass
class Reread:
    """
    One reading of a request asked for by an operator's edit of it
    (``ask_reread``). ``args`` is the call it read, the edited one; ``repo`` is
    its ``repo``, None for the requester's own directory or for a call
    ``launchrequest.stated`` refuses, and ``repo_edited`` is ``Rereading``'s,
    kept for the row while it is read; ``future`` is the shell's answer, None
    when nothing could be asked. ``seen_at`` is the monotonic instant a pane or
    an approve first found it answered: the dwell runs from there, since the
    row changed then (``withheld``).
    """

    repo: str | None
    future: concurrent.futures.Future[RequestResolution] | None
    seen_at: float | None = None
    args: dict[str, object] | None = None
    repo_edited: bool = True


@dataclass(frozen=True)
class Rereading:
    """
    A request whose released call is not the one its row's reading is of:
    nothing about it is approvable until that call is read. ``asked`` is
    whether a reading is under way; when not, the approve, or the row drawn with
    the editor closed, asks for it. ``repo`` is the released call's ``repo``,
    None for the requester's own directory; ``repo_edited`` is whether it is
    another than the one read, which is what the row names, since an edit of
    another field reads the same checkout again.
    """

    repo: str | None
    asked: bool
    repo_edited: bool = True


@dataclass
class ReviewState:
    """
    UI-side state for the review loop, keyed by pending id and pruned when an item
    leaves the queue.

    The edit buffer is deliberately here rather than in the store: a half-typed
    correction is not a fact about the world, and an approval that gets cancelled
    must take its draft with it.
    """

    reasons: dict[str, str] = field(default_factory=dict)
    edits: dict[str, str] = field(default_factory=dict)
    # Diff text split into lines, cached per pending id. Pruned with the rest.
    diff_lines: dict[str, list[str]] = field(default_factory=dict)
    # A parked call's diff as the typeset seam holds it (``typeset.ParkedDiff``),
    # per pending id: one for every pane that draws the call, so that the model
    # behind it is made once and not once a pane. Opaque here; ``inbox.
    # library_diff`` makes and reads it.
    diffs: dict[str, object] = field(default_factory=dict)
    # The calls whose diff the operator asked to have made past the bound
    # (``inbox.library_diff``).
    diff_whole: set[str] = field(default_factory=set)
    editing: str | None = None
    edit_error: str | None = None
    focus_reason: bool = False
    # Set when a global approve-all has been asked for but not yet confirmed.
    # Approving everything across every agent is the one action here that can
    # write things the operator never looked at, so it does not happen on one
    # keystroke -- see confirm_global_approve.
    confirming_global: bool = False
    # Whether the keys are shortcuts yet. Here and not in ``handle_keys``' caller
    # because the inbox header says when they are not, and reads it from this.
    hold: Hold = field(default_factory=Hold)
    # What each pane last saw of each parked call's body: pending id -> pane ->
    # (the ImGui frame it drew the body in, source lines of it that frame did not
    # put on screen). A reading and not a fact: it is as old as the pane's last
    # draw of that body, and ``handle_keys`` runs before any pane draws, so the
    # newest it can be is the frame before. Nothing in the snapshot implies it --
    # whether a text was set is the seam's and differs between two panes showing
    # one call -- so it is held here, written by ``body_shown`` and read only by
    # ``unset_lines``.
    bodies: dict[str, dict[str, tuple[int, int]]] = field(default_factory=dict)
    # How each pane that shows parked calls last came out of its draw: pane ->
    # (the ImGui frame, whether it drew to its end). Written by ``pane_drew`` on
    # every frame the pane is drawn, and as old as ``bodies`` is, for the same
    # reason. Read only by ``failed_panes``.
    panes: dict[str, tuple[int, bool]] = field(default_factory=dict)
    # Since when each parked call's body has been whole on screen without a
    # break: pending id -> (the monotonic instant it first was, the newest
    # frame any pane drew it whole). A frame skipped, or a pane drawing it
    # short, starts it again. Written by ``body_shown``; read by ``withheld``
    # for the dwell on a request for a session (``TOO_SOON``).
    whole_since: dict[str, tuple[float, int]] = field(default_factory=dict)
    refusal: Refusal | None = None
    # The connector tools the operator marked read-only
    # (``Settings.read_only_connector_tools``), as the shell last handed them
    # here. What the batch approves read, and nothing else: see ``batch_split``.
    read_only: frozenset[str] = frozenset()
    # How a request whose ``repo`` the operator edited is read again
    # (``ask_reread``): handed the call and the arguments approve would send, it
    # starts the park's measurement of them on the asyncio thread and answers
    # its future, or None where nothing can (the session that asked is gone).
    # Set by the shell (``app._reread_request``); None where there is no shell,
    # and then an edited ``repo`` is held.
    reread: (
        Callable[
            [PendingApproval, dict[str, object]],
            concurrent.futures.Future[RequestResolution] | None,
        ]
        | None
    ) = None
    # The last reading of each request an edited ``repo`` asked for, by pending
    # id. Beside the draft because it is the draft's: it is what the row says
    # and the approve is judged on once the draft's ``repo`` is the one read
    # (``request_reading``). Kept when the draft is dropped, since the shell's
    # reading was replaced by it.
    rereads: dict[str, Reread] = field(default_factory=dict)
    # The plan each one-press remedy of a held request would approve, as the row last drew
    # it: pending id -> remedy label -> (the plan, the monotonic instant it first was drawn
    # without a break, the newest frame it was drawn in). Written by ``plan_shown``, read
    # by ``plan_refusal``.
    plans_shown: dict[str, dict[str, tuple[object, float, int]]] = field(default_factory=dict)
    # The directories the operator trusted from a held row in this window
    # (``TrustDirectory``, ``apply_remedy``), each recorded in the trust store by then. A
    # row held as ``HoldKind.UNTRUSTED`` on one of them reads as its kept plan
    # (``request_reading``), so a directory is trusted once and not once a request.
    # Not the store itself, which is a file and is not read on every frame: a trust
    # removed from the file by hand while a row is up is found by the release, which
    # reads the store again (``app._launch_from_request``).
    trusted: set[str] = field(default_factory=set)

    def plan_shown(
        self, pending_id: str, label: str, plan: object, frame: int, now: float | None = None
    ) -> None:
        """
        A pane drew the plan the remedy ``label`` of this request would approve, in
        ``frame``. The run is unbroken while the same plan is drawn in consecutive
        frames; another plan, or a frame skipped, starts it again at ``now`` (the
        monotonic clock when not given).
        """
        kept = self.plans_shown.setdefault(pending_id, {})
        run = kept.get(label)
        if run is None or run[0] != plan or run[2] < frame - 1:
            kept[label] = (plan, time.monotonic() if now is None else now, frame)
        else:
            kept[label] = (plan, run[1], max(run[2], frame))

    def body_shown(
        self, pane: str, pending_id: str, unbuilt: int, frame: int, now: float | None = None
    ) -> None:
        """
        A pane drew this call's body in ``frame`` with ``unbuilt`` source lines of it
        not on screen: the lines past ``SETTLED_LINES`` that have not been asked
        for, under either renderer, and every line of a text the typesetting
        library stopped under (``typeset.ViewCache.unbuilt``).

        ``now`` is the monotonic clock, read here when not given: the start of
        ``whole_since`` when this draw begins an unbroken run of whole ones.
        """
        self.bodies.setdefault(pending_id, {})[pane] = (frame, unbuilt)
        if unbuilt > 0:
            self.whole_since.pop(pending_id, None)
            return
        run = self.whole_since.get(pending_id)
        if run is None or run[1] < frame - 1:
            self.whole_since[pending_id] = (time.monotonic() if now is None else now, frame)
        else:
            self.whole_since[pending_id] = (run[0], max(run[1], frame))

    def pane_drew(self, pane: str, frame: int, whole: bool) -> None:
        """
        A pane that shows parked calls was drawn in ``frame``, to its end or --
        ``whole`` false -- as far as whatever it raised.
        """
        self.panes[pane] = (frame, whole)

    def prune(self, live_ids: set[str]) -> None:
        for stale in [k for k in self.reasons if k not in live_ids]:
            del self.reasons[stale]
        for stale in [k for k in self.edits if k not in live_ids]:
            del self.edits[stale]
        for stale in [k for k in self.diff_lines if k not in live_ids]:
            del self.diff_lines[stale]
        for stale in [k for k in self.diffs if k not in live_ids]:
            del self.diffs[stale]
        self.diff_whole &= live_ids
        for stale in [k for k in self.bodies if k not in live_ids]:
            del self.bodies[stale]
        for stale in [k for k in self.whole_since if k not in live_ids]:
            del self.whole_since[stale]
        for stale in [k for k in self.rereads if k not in live_ids]:
            del self.rereads[stale]
        for stale in [k for k in self.plans_shown if k not in live_ids]:
            del self.plans_shown[stale]
        if self.refusal is not None and not (self.refusal.asked & live_ids):
            self.refusal = None
        if self.editing is not None and self.editing not in live_ids:
            self.editing = None
            self.edit_error = None


def head_lines(text: str, limit: int) -> tuple[str, int]:
    """
    The first ``limit`` lines of a text, and how many follow them.

    For text that is read from the top. The count is what a pane says it left
    unset, and what holds an approve when the text is a parked call's body.
    """
    if text.count("\n") < limit:
        return text, 0
    lines = text.split("\n")
    return "\n".join(lines[:limit]), len(lines) - limit


def unset_lines(state: ReviewState, pending_id: str) -> int | None:
    """
    How much of this call's body was missing when it was last on screen: ``None``
    when no pane has drawn it, zero when every pane showing it had all of it.

    The most any pane read, among the panes that drew it in the newest frame any of
    them did or the one before. Two panes show one call in views of their own, and
    one being whole does not make the other so; a pane that has stopped drawing
    the call -- its tab is behind another, the layout changed -- has a reading
    that says nothing about what is on screen now, and is passed over. The frame
    before counts because a click is settled part-way through a frame, after one
    pane has drawn and before the other has.
    """
    seen = state.bodies.get(pending_id)
    if not seen:
        return None
    newest = max(frame for frame, _ in seen.values())
    return max(unbuilt for frame, unbuilt in seen.values() if frame >= newest - 1)


def failed_panes(state: ReviewState) -> tuple[str, ...]:
    """
    The panes showing parked calls whose last draw raised, among those drawn in the
    newest frame any of them was or the one before.

    The same window ``unset_lines`` reads a body by, and for its reasons: the keys
    are read before any pane draws, a click is settled part-way through a frame,
    and a pane that is no longer drawn -- its tab went behind another while it was
    failing -- says nothing about what is on screen now.
    """
    if not state.panes:
        return ()
    newest = max(frame for frame, _ in state.panes.values())
    return tuple(
        pane
        for pane, (frame, whole) in sorted(state.panes.items())
        if not whole and frame >= newest - 1
    )


def queue_on_screen(state: ReviewState, frame: int) -> bool:
    """
    Whether NEEDS YOU, the queue whose rows act, was drawn in ``frame`` or the
    one before: what decides that DETAIL is the place to act (``detail.draw``).

    **In each layout there is exactly one place to act on a parked item**
    (planning/2026-10-15-ui-rework.md, "DETAIL acts in FOCUS only"). Read off
    the queue's own last draw (``ReviewState.panes``, ``app._reviewing``) and
    not off the layout's name: FOCUS docks no NEEDS YOU, so there DETAIL acts,
    but the operator can open NEEDS YOU in FOCUS or close it in TRIAGE, and the
    name would then say one place where there were two, or none. The frame
    before counts because the panes draw in an order of the runner's: DETAIL
    drawn ahead of the queue in a frame sees the queue's reading of the last.
    """
    drew = state.panes.get(INBOX)
    return drew is not None and drew[0] >= frame - 1


def request_hold(pending: PendingApproval) -> str | None:
    """
    Why pptmstr resolved this request for a session to no worktree when it
    parked, in the hold's words; None for any other call, and for a request it
    resolved to one or did not measure (a session with no shell to measure it,
    whose launch then refuses for want of the read).
    """
    if not is_session_request(pending) or not isinstance(pending.resolved, RequestHeld):
        return None
    return pending.resolved.reason


class _Unread:
    """A ``repo`` that cannot be said: the arguments do not parse, or are refused."""


_UNREAD = _Unread()


def _repo_of(args: dict[str, object] | None) -> str | None | _Unread:
    """The ``repo`` ``args`` name, None for none, or ``_UNREAD`` when they state no request."""
    if args is None:
        return _UNREAD
    asked = launchrequest.stated(args)
    return _UNREAD if isinstance(asked, str) else asked.repo


def _released_args(state: ReviewState, pending: PendingApproval) -> dict[str, object] | None:
    """
    The arguments approve would send for ``pending``: the operator's draft when
    there is one, else the call as the agent made it, by the JSON round trip
    ``edit_provenance`` reads it by. None for a draft that does not parse,
    which ``resolve`` does not send.
    """
    draft = state.edits.get(pending.id)
    return parse_edit(pretty_args(pending) if draft is None else draft)


def request_reading(
    state: ReviewState, pending: PendingApproval, now: float | None = None, *, note: bool = True
) -> RequestResolution | Rereading | None:
    """
    What a request for a session resolves to as approve would now send it:
    ``pending.resolved``, taken at park, until the operator's edit changes the
    call in any field; from then on the reading that edit asked for
    (``ask_reread``), or ``Rereading`` while there is none of the call approve
    would send. ``pending.resolved`` for any other call.

    **Any field and not only ``repo``**, because the park measures more than the
    checkout: the task's length, the rung asked against the requester's
    ceiling, the links. A hold on one of those stays the row's reading until the
    call is read again, so an operator who fixed the field would be shown, and
    held by, a hold the call no longer has.

    Compared as parsed arguments, so a draft that only re-spaces the call is no
    edit. Measured against the last call read and not against the call as sent,
    because a reading replaces the shell's (``app._reread_request``): a draft
    edited back to the parked call is read again. A draft that does not parse
    asks for nothing, since approve sends nothing for it.

    The first time a reading is found answered, ``now`` (the monotonic clock
    when not given) is kept as when the row changed, for the dwell; not with
    ``note`` False, for a caller that only asks whether to read.

    **A hold for an untrusted directory reads as its kept plan once the operator
    has trusted that directory from a row** (``ReviewState.trusted``,
    ``TrustDirectory``): nothing of the call changed, so nothing is read again, and
    the release asks the trust once more of the store.
    """
    reading = _reading(state, pending, now, note=note)
    if (
        isinstance(reading, RequestHeld)
        and reading.kind is HoldKind.UNTRUSTED
        and reading.plan is not None
        and isinstance(reading.remedy, TrustDirectory)
        and reading.remedy.directory in state.trusted
    ):
        return reading.plan
    return reading


def _reading(
    state: ReviewState, pending: PendingApproval, now: float | None, *, note: bool
) -> RequestResolution | Rereading | None:
    """
    ``request_reading`` before the operator's trust is read into it.
    """
    if not is_session_request(pending):
        return pending.resolved
    kept = state.rereads.get(pending.id)
    released = _released_args(state, pending)
    read = kept.args if kept is not None else _released_args_as_sent(pending)
    in_flight = kept is not None and kept.future is not None and not kept.future.done()
    if released is not None and read is not None and released != read:
        lifted = _lifted_by_remedy(released, read, _last_reading(pending, kept))
        if lifted is not None:
            return lifted
        repo, was = _repo_of(released), _repo_of(read)
        edited = not isinstance(repo, _Unread) and not isinstance(was, _Unread) and repo != was
        return Rereading(None if isinstance(repo, _Unread) else repo, in_flight, edited)
    if kept is None:
        return pending.resolved
    if kept.future is None:
        return RequestHeld(
            "the edited repository could not be read: nothing here can read it for the "
            "session that asked",
            HoldKind.UNAVAILABLE,
        )
    if in_flight:
        return Rereading(kept.repo, True, kept.repo_edited)
    if note and kept.seen_at is None:
        kept.seen_at = time.monotonic() if now is None else now
    try:
        return kept.future.result()
    except Exception as exc:  # noqa: BLE001 - a hold, so the approve stays held
        return RequestHeld(
            f"the edited repository could not be read: {exc}", HoldKind.UNREAD, ReadAgain()
        )


def _last_reading(pending: PendingApproval, kept: Reread | None) -> RequestResolution | None:
    """
    The reading the call as last read resolved to, if it is there: the park's for
    a call not read again, the answer of the last reading otherwise, and None while
    one is in flight or when it ended in an error.
    """
    if kept is None:
        return pending.resolved
    if kept.future is None or not kept.future.done():
        return None
    try:
        return kept.future.result()
    except Exception:  # noqa: BLE001 - no reading, so no remedy is judged against it
        return None


def _lifted_by_remedy(
    released: Mapping[str, object],
    read: Mapping[str, object],
    last: RequestResolution | None,
) -> NewWorktree | NewClone | InPlace | None:
    """
    What the call ``released`` resolves to when it differs from the call ``read``
    only by a remedy a hold offered as one press (``Edit.approves``), judged
    without reading anything again, or None for every other edit.

    Two holds are of that kind, both at a rung that writes unattended: pptmstr's own
    repository (``HoldKind.OWN_REPO``), which offers two, and a directory the operator
    has not trusted (``HoldKind.UNTRUSTED``), whose edit is the lower rung beside its
    trust. **The lower rung**: what git
    was asked at park does not depend on the rung, so the plan the hold kept stands,
    with the rung it is now asked at, and the sandbox the rung needs
    (``launchrequest.contained``). **A separate clone**: a different kind of plan and
    not one field of the worktree's, carried by the remedy itself (``Edit.plan``) and
    shown at the rung the call still asks, which is the rung the hold was read at, since
    nothing but the remedy's own field changed. Only a remedy's own fields, set to
    exactly its own values: any other edit, or the same field to another value, is
    read again like any edit. The release asks again of what it launches
    (``app._launch_from_request``: the rung's refusal, or for the clone that its source
    is still pptmstr's own), so this is what the row shows and not what lets the
    launch through.
    """
    if not (
        isinstance(last, RequestHeld)
        and last.kind in (HoldKind.OWN_REPO, HoldKind.UNTRUSTED)
        and last.plan is not None
    ):
        return None
    changed = {key for key in released.keys() | read.keys() if released.get(key) != read.get(key)}
    asked = launchrequest.stated(released)
    if isinstance(asked, str):
        return None
    for remedy in (last.remedy, last.alternative):
        if not (isinstance(remedy, Edit) and remedy.approves):
            continue
        wanted = dict(remedy.set)
        if changed != set(wanted) or any(released.get(k) != v for k, v in wanted.items()):
            continue
        if remedy.plan is not None:
            return remedy.plan if isinstance(remedy.plan, NewClone) else None
        # Both holds are of a rung that writes unattended, so a rung that still is
        # one is held as the park held it.
        if requires_containment(asked.policy):
            return None
        plan = last.plan
        if isinstance(plan, RequestedWorktree | RequestedInPlace):
            rung = dataclasses.replace(
                plan.rung, asked=asked.policy, contained=launchrequest.contained(asked)
            )
            return dataclasses.replace(plan, rung=rung)
        return plan
    return None


def _released_args_as_sent(pending: PendingApproval) -> dict[str, object] | None:
    """The call as the agent made it, by ``_released_args``' round trip."""
    return parse_edit(pretty_args(pending))


def approve_held(state: ReviewState, pending: PendingApproval) -> bool:
    """
    Whether a row's approve button is drawn disabled: a request whose reading
    is a hold, or whose edited checkout is being read. An edited ``repo`` not
    yet asked for leaves it pressable, since the press is what asks
    (``resolve``); ``withheld`` still answers the press.
    """
    if not is_session_request(pending):
        return False
    reading = request_reading(state, pending)
    if isinstance(reading, Rereading):
        return reading.asked
    return isinstance(reading, RequestHeld)


@dataclass(frozen=True)
class HeldLine:
    """
    The one line a row draws beside a disabled approve, and the way forward it offers:
    ``remedy`` is None where only the requester can change the call.
    """

    text: str
    remedy: Remedy | None = None
    alternative: Remedy | None = None


def approve_line(state: ReviewState, pending: PendingApproval) -> HeldLine | None:
    """
    Why approve is disabled on this row (``approve_held``), in one line, with the
    remedy a hold offers; None when approve is not held. **Every row whose approve
    is held has a line** (``tests/test_spinoff_holds.py`` asks it of each way a
    request is held), so a disabled button never stands with nothing beside it.
    """
    if not is_session_request(pending):
        return None
    reading = request_reading(state, pending, note=False)
    if isinstance(reading, Rereading):
        if not reading.asked:
            return None
        return HeldLine("the edited request is being read; approve is held until the row shows it")
    if isinstance(reading, RequestHeld):
        return HeldLine(reading.line or reading.reason, reading.remedy, reading.alternative)
    return None


def remedy_plans(
    state: ReviewState | None, pending: PendingApproval, held: RequestHeld
) -> list[tuple[Edit | TrustDirectory, NewWorktree | NewClone | InPlace]]:
    """
    The plan each one-press remedy of ``held`` (``Edit.approves``, ``TrustDirectory``)
    would approve, in the order the row offers them: what the call resolves to once the
    remedy's fields are set (``_lifted_by_remedy``), or, for the trust, the plan the
    hold kept, since it edits nothing. That is what the row draws beside the button and
    what ``plan_refusal`` holds the press to. ``state`` is the operator's draft of the
    call, or the call as the agent made it for None. Pure.
    """
    args = _released_args(state, pending) if state is not None else _released_args_as_sent(pending)
    if args is None:
        return []
    plans: list[tuple[Edit | TrustDirectory, NewWorktree | NewClone | InPlace]] = []
    for remedy in (held.remedy, held.alternative):
        if isinstance(remedy, TrustDirectory):
            if held.kind is HoldKind.UNTRUSTED and held.plan is not None:
                plans.append((remedy, held.plan))
            continue
        if isinstance(remedy, Edit) and remedy.approves:
            plan = _lifted_by_remedy({**args, **dict(remedy.set)}, args, held)
            if plan is not None:
                plans.append((remedy, plan))
    return plans


def plan_refusal(
    state: ReviewState,
    pending: PendingApproval,
    remedy: Edit | TrustDirectory,
    now: float | None = None,
) -> str | None:
    """
    Why the one-press ``remedy`` may not be pressed yet, or None. The press approves
    the plan the remedy makes of the call (``remedy_plans``), which the operator was
    shown nothing of until the row drew it beside the button; so, as the single
    approve waits on its body (``withheld``), it waits ``ARM_DELAY_S`` from when that
    plan was first on screen, unbroken, and refuses one never drawn or drawn in a frame
    other than the panes' newest or the one before. ``now`` is the monotonic clock when
    not given.
    """
    reading = request_reading(state, pending, now, note=False)
    if not isinstance(reading, RequestHeld):
        return PLAN_TOO_SOON
    plan = next(
        (plan for each, plan in remedy_plans(state, pending, reading) if each == remedy), None
    )
    run = state.plans_shown.get(pending.id, {}).get(remedy.label)
    seen = state.bodies.get(pending.id)
    if plan is None or run is None or run[0] != plan or not seen:
        return PLAN_TOO_SOON
    if run[2] < max(frame for frame, _ in seen.values()) - 1:
        return PLAN_TOO_SOON
    at = time.monotonic() if now is None else now
    return PLAN_TOO_SOON if at - run[1] < ARM_DELAY_S else None


def apply_remedy(
    bridge: Bridge,
    state: ReviewState,
    pending: PendingApproval,
    remedy: Edit | ReadAgain | TrustDirectory,
    *,
    clock: Callable[[], float] = time.monotonic,
    grant: Callable[[str, str], None] | None = None,
) -> None:
    """
    The press of a hold's remedy button. An ``Edit`` sets its fields in the operator's
    draft of the call (the one approve would send, as the editor holds it) and the
    row reads the edited call again like any edit; an ``Edit`` that ``approves`` is
    then approved at once, through ``resolve``, so the body must be whole and the
    dwell run as for any approve (``withheld``) and a refusal is left on the row; and
    first, **the plan the press approves must have been on screen whole for the dwell**
    (``plan_refusal``), since the body the dwell is kept on is the call's and not what
    the remedy makes of it. ``ReadAgain`` reads the same call once more. The edit stamp
    is the gate's, set when approve sends arguments that differ from the agent's.

    **"Trust this directory and approve"** (``TrustDirectory``) waits on its plan's dwell
    the same way, then records the trust with the text the hold showed (``grant``,
    ``trust.grant`` when not given, on this thread, the one that answers the operator),
    and approves the call as the agent made it. A trust the store did not take approves
    nothing and says why on the row (``NOT_TRUSTED``): the operator pressed for both.
    """
    match remedy:
        case ReadAgain():
            read_again(state, pending)
        case TrustDirectory(directory=directory, shown=shown):
            early = plan_refusal(state, pending, remedy, clock())
            if early is not None:
                state.refusal = Refusal(frozenset({pending.id}), early)
                return
            try:
                (trust.grant if grant is None else grant)(directory, shown)
            except (OSError, TypeError) as error:
                state.refusal = Refusal(frozenset({pending.id}), f"{NOT_TRUSTED}{error}")
                return
            state.trusted.add(directory)
            state.refusal = None
            resolve(bridge, state, pending, approved=True, clock=clock)
        case Edit(set=fields, approves=approves):
            import json

            args = _released_args(state, pending)
            if args is None:
                state.edit_error = "arguments are not valid JSON - not edited"
                return
            if approves:
                early = plan_refusal(state, pending, remedy, clock())
                if early is not None:
                    state.refusal = Refusal(frozenset({pending.id}), early)
                    return
            state.edits[pending.id] = json.dumps({**args, **dict(fields)}, indent=2, sort_keys=True)
            state.refusal = None
            if approves:
                resolve(bridge, state, pending, approved=True, clock=clock)


def read_again(state: ReviewState, pending: PendingApproval) -> None:
    """
    Read the call approve would send once more, though it is unchanged: for a hold
    git could not answer (``ReadAgain``). One at a time, as ``ask_reread`` is.
    """
    kept = state.rereads.get(pending.id)
    if kept is not None and kept.future is not None and not kept.future.done():
        return
    args = _released_args(state, pending)
    if args is None or state.reread is None:
        return
    repo = _repo_of(args)
    state.rereads[pending.id] = Reread(
        None if isinstance(repo, _Unread) else repo,
        state.reread(pending, args),
        args=dict(args),
        repo_edited=False,
    )


def ask_reread(state: ReviewState, pending: PendingApproval) -> None:
    """
    Read a request's edited call, when its row's reading is of another and
    none is under way (``request_reading``). One at a time
    per request, so readings land in the order they were asked and the shell's
    is always the newest. Asked by the approve (``resolve``) and by the row drawn
    with the editor closed, never by a keystroke: each read runs git in the
    checkout named, and a path half typed names one nobody meant.
    """
    reading = request_reading(state, pending, note=False)
    if not isinstance(reading, Rereading) or reading.asked:
        return
    args = _released_args(state, pending)
    if args is None:
        return
    future = state.reread(pending, args) if state.reread is not None else None
    state.rereads[pending.id] = Reread(
        reading.repo, future, args=dict(args), repo_edited=reading.repo_edited
    )


def withheld(
    state: ReviewState,
    pending: PendingApproval,
    *,
    unread: bool = False,
    now: float | None = None,
    frame: int | None = None,
) -> str | None:
    """
    Why this call may not be approved yet, or ``None`` when it may. Every approve
    path asks here and nowhere else.

    **A pane that shows parked calls failed to draw** (``failed_panes``), and then
    nothing is approved, this call or another, read or not. What such a pane had
    on screen when it raised is not known: a reading it made before raising is of
    a body that may have been drawn over by the failure notice or cut off under
    it, a call further down its queue was not drawn at all, and the batch forms
    count on a list that was not finished. So it is not asked which call the
    failure was under.

    Two things can stand between a call and its approver's eyes. **Its body was
    never drawn**: the keys are read before the panes draw, so on the frame the
    cursor lands on a row there is no reading for it, and "no reading" must not
    mean "nothing missing". **Its body was drawn and is not on screen**: a pane
    sets a body past ``SETTLED_LINES`` only that far until it is asked for the
    rest, and the typesetting library can stop inside a draw, when the pane
    shows a sentence where the text would be. So a call is approved only once
    every pane showing it had all of its body on screen the last time it drew it.

    **A reading from an earlier visit is not one of this visit**, when the keys ask
    (``frame``, the ImGui frame ``handle_keys`` reads them in). A pane draws a parked
    call's body only on the row under the cursor -- the inbox's expanded row, DETAIL's
    ``focus.obligation`` -- and the keys are read before any pane draws, so a reading
    of the frame before was taken with the cursor on the row. An older one is of a
    visit the cursor has since left, and the row the cursor reached on this frame has
    been drawn under it by no pane yet: either way the key is answered ``NOT_DRAWN``.
    A row's own button is pressed in the frame that drew the body above it, so it
    gives no ``frame``.

    ``unread`` is the batch forms' question. They approve calls nobody opened, by
    design and behind a count, so for them a body never drawn is not a reason; a
    body known not to have been on screen still is. They never ask it of a
    connector call, which they do not send (``_approve_batch``).

    **A request for a session has two more** (S11, S12), asked by every route
    though a batch never sends one. A hold pptmstr resolved it to at park
    (``request_hold``) holds it for good: what would be launched is not there to
    approve. And its single approve waits ``ARM_DELAY_S`` after its body was
    first whole on screen (``ReviewState.whole_since``, read against ``now``,
    the monotonic clock when not given).

    **An operator's edit of it is followed** by reading the edited call again
    (``request_reading``): until the row shows that reading nothing is
    approved (``REREADING``), its hold holds the approve as a park's does, and
    the dwell runs again from when it was first found answered.
    """
    if failed_panes(state):
        return PANE_FAILED
    reading = request_reading(state, pending, now)
    if isinstance(reading, Rereading):
        return REREADING
    if is_session_request(pending) and isinstance(reading, RequestHeld):
        return REQUEST_HELD + reading.reason
    unset = unset_lines(state, pending.id)
    if unset is None:
        return None if unread else NOT_DRAWN
    if frame is not None and not unread:
        newest = max(at for at, _ in state.bodies[pending.id].values())
        if newest < frame - 1:
            return NOT_DRAWN
    if unset > 0:
        return NOT_WHOLE
    if is_session_request(pending) and not unread:
        run = state.whole_since.get(pending.id)
        at = time.monotonic() if now is None else now
        kept = state.rereads.get(pending.id)
        since = None if run is None else run[0]
        if since is not None and kept is not None and kept.seen_at is not None:
            since = max(since, kept.seen_at)
        if since is None or at - since < ARM_DELAY_S:
            return TOO_SOON
    return None


def refusal_for(state: ReviewState, pending_id: str) -> str | None:
    """
    What to say on this call's row about an approve that was not sent, if one was.
    """
    refusal = state.refusal
    return refusal.text if refusal is not None and pending_id in refusal.asked else None


def marked_read_only(read_only: Collection[str], pending: PendingApproval) -> bool:
    """
    Whether ``pending`` is a call to a connector tool the operator marked
    read-only, by its whole name (``gate.tools.markable``). A name in
    ``read_only`` that is not markable marks nothing, whoever put it there.
    """
    return pending.tool_name in read_only and markable(pending.tool_name)


# What a marked call's row says, so the operator sees why a batch would send it.
MARKED = "marked read-only by you in settings: a batch approve sends it"


def marked_line(state: ReviewState, pending: PendingApproval) -> str | None:
    """``MARKED`` for a call to a tool the operator marked read-only, else None."""
    return MARKED if marked_read_only(state.read_only, pending) else None


def batch_split(
    approvals: Iterable[PendingApproval], read_only: Collection[str] = frozenset()
) -> tuple[list[PendingApproval], list[PendingApproval]]:
    """
    The calls a batch approve may send, and the calls it leaves parked, each in
    queue order. What the batch buttons count.

    Held: every connector call (``gate.tools.connector``) but one to a tool the
    operator marked read-only (``read_only``, ``marked_read_only``), and only that
    exact tool, since no marking names a server or a pattern; and **every request
    for a session** (``gate.tools.SESSION_REQUEST_TOOL``), which no marking
    reaches. A batch sends with ``unread`` True and so carries no seen instant,
    and the request's handler would refuse it (``launchrequest.UNSEEN``); held
    here, it stays on its row for the single approve that starts it.
    """
    sendable: list[PendingApproval] = []
    held: list[PendingApproval] = []
    for p in approvals:
        kept = is_session_request(p) or (
            connector(p.tool_name) and not marked_read_only(read_only, p)
        )
        (held if kept else sendable).append(p)
    return sendable, held


def is_session_request(pending: PendingApproval) -> bool:
    """Whether ``pending`` asks the operator to start a session (``launchrequest``)."""
    return pending.tool_name == SESSION_REQUEST_TOOL


def requests_in(held: Iterable[PendingApproval]) -> int:
    """How many of ``held`` are requests for a session, for ``held_back``."""
    return sum(1 for p in held if is_session_request(p))


def held_back(count: int, requests: int = 0) -> str:
    """
    Why a batch left ``count`` calls parked, ``requests`` of them requests for a
    session and the rest connector calls, worded for the row and the batch
    controls alike.
    """
    parts = []
    connectors = count - requests
    if connectors:
        calls = "call" if connectors == 1 else "calls"
        parts.append(
            f"{connectors} connector {calls} left parked - a call that can reach a person "
            "outside the tree is approved only on its own row, with its body on screen"
        )
    if requests:
        asks = "request" if requests == 1 else "requests"
        parts.append(
            f"{requests} session {asks} left parked - a session is started only by "
            "approving its request on its own row, with its body on screen"
        )
    return "; ".join(parts)


def _approve_batch(bridge: Bridge, state: ReviewState, batch: list[PendingApproval]) -> int:
    """
    Send every call of ``batch`` but its connector calls, or none of it. Returns
    how many were sent.

    A connector call is never sent by a batch, read or not, unless the operator
    marked its tool read-only (``state.read_only``, ``batch_split``): its text can
    reach a person, and the batch forms approve what nobody opened. It stays
    parked with a refusal on its row saying so, which is also what keeps the
    operator from believing the queue was cleared.

    None, when any other body in it is known not to have been on screen: a batch
    that went out without that one call would leave the operator believing the
    agent's queue was cleared, and the refusal names the calls that held it.
    None, too, while a pane that shows parked calls is failing to draw.
    """
    if batch and failed_panes(state):
        state.refusal = Refusal(frozenset(p.id for p in batch), PANE_FAILED)
        return 0
    sendable, held = batch_split(batch, state.read_only)
    short = [p for p in sendable if withheld(state, p, unread=True) is not None]
    if short:
        names = "; ".join(p.summary for p in short)
        aside = f"; {held_back(len(held), requests_in(held))}" if held else ""
        state.refusal = Refusal(
            frozenset(p.id for p in batch),
            f"none sent - {len(short)} of these {len(sendable)} calls had a body that was not "
            f"all on screen when approve all was asked for ({names}); open it, then ask "
            f"again{aside}",
        )
        return 0
    sent = sum(resolve(bridge, state, p, approved=True, unread=True) for p in sendable)
    if held:
        state.refusal = Refusal(
            frozenset(p.id for p in held),
            f"{sent} sent; {held_back(len(held), requests_in(held))}",
        )
    return sent


def approve_all_for_node(bridge: Bridge, snap: Snapshot, state: ReviewState, node: NodeId) -> int:
    """
    Approve every pending call from one agent.

    Scoped batching is defensible in a way the global form is not: one agent's
    queue is usually one coherent piece of work, and the operator has just been
    reading its diffs. Returns how many were sent.
    """
    return _approve_batch(bridge, state, [p for p in snap.approvals if p.node == node])


def approve_everything(bridge: Bridge, snap: Snapshot, state: ReviewState) -> int:
    """
    Approve the entire queue across every agent. Only reachable after a confirm.

    This is in genuine tension with the premise -- "nothing is written until a human
    approves it" and "approve twelve things with one key" do not fully coexist. It
    exists because being the bottleneck for a fleet defeats the tool, and it is
    gated behind an explicit confirmation showing the count because the failure mode
    is silent and unrecoverable.
    """
    sent = _approve_batch(bridge, state, list(snap.approvals))
    state.confirming_global = False
    return sent


def resolve(
    bridge: Bridge,
    state: ReviewState,
    pending: PendingApproval,
    *,
    approved: bool,
    unread: bool = False,
    wall: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    frame: int | None = None,
) -> bool:
    """
    Send the decision, and answer whether it was sent. The store is not touched
    here -- the gate emits ApprovalResolved once the agent has actually been
    released, so the queue never shows an approval the agent did not receive.

    An approval is not sent while ``withheld`` has a reason, and the reason is left
    in ``state.refusal`` for the panes to say. A rejection is always sent: refusing
    a call does not need its body whole.

    **An approve sent with ``unread`` False carries ``Decision.seen_at``**, the
    ``wall`` clock at the press: ``withheld`` has just said every pane showing the
    call had its whole body on screen, and this is the call's own row. That is the
    only decision that carries it -- a batch asks with ``unread`` True, a refusal
    is not an approve -- and a connector call resolved with it is what leaves a
    seen record (``boardlog.Seen``). It says the body was on screen, not that it
    was read. ``clock`` is the monotonic clock ``withheld``'s dwell is read on, and
    ``frame`` the ImGui frame a key asks in (``withheld``).
    """
    if approved:
        # The approve is what follows an edited ``repo`` with a reading, when the
        # row has not already asked for it; ``withheld`` then holds it until the
        # row shows the reading.
        ask_reread(state, pending)
        reason = withheld(state, pending, unread=unread, now=clock(), frame=frame)
        if reason is not None:
            state.refusal = Refusal(frozenset({pending.id}), reason)
            return False
    edited = None
    if approved and pending.id in state.edits:
        parsed = parse_edit(state.edits[pending.id])
        if parsed is None:
            state.edit_error = "arguments are not valid JSON - not sent"
            return False
        edited = parsed
    bridge.resolve(
        pending.id,
        Decision(
            approved=approved,
            reason=state.reasons.get(pending.id) or None,
            edited_args=edited,
            seen_at=wall() if approved and not unread else None,
        ),
    )
    state.edit_error = None
    state.refusal = None
    return True


def parse_edit(text: str) -> dict[str, object] | None:
    import json

    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def handle_keys(
    snap: Snapshot,
    focus: FocusState,
    state: ReviewState,
    bridge: Bridge,
    *,
    escape_spent: bool = False,
) -> None:
    """
    Keyboard shortcuts, active only when the keys cannot be somebody's prose.

    Two guards, and they answer different questions. ``want_capture_keyboard`` is
    this frame: a widget has the keyboard, so typing the letter 'a' into a
    rejection reason does not approve the thing being rejected. ``Hold`` is the
    frames after: a text box that had the keyboard may have been removed from
    under the typist, and the keyboard being free again says nothing about
    whether they have noticed.

    j/k walk the whole inbox, not just the approvals in it. Skipping over questions
    and failures would make the two obligation kinds that have no other surface
    unreachable from the keyboard, which is most of the way back to them having no
    surface at all. The action keys below then do nothing on a row that is not an
    approval, which is the right kind of nothing: the cursor is still where the
    operator put it, and the expanded row shows what it *can* do.

    The letters are bindings for the bare key only. ``want_capture_keyboard`` says
    whether an ImGui *item* has the keyboard, and a view that handles its own
    chords without submitting one -- select-all and copy over a diff -- leaves it
    false, so Ctrl+A would otherwise arrive here as ``a`` and approve what was
    being selected. Shift is not a chord in this sense: it is the difference
    between ``a`` and ``A``. Escape is exempt because cancelling is the safe
    direction and should not depend on which modifiers happen to be down.

    This runs before any pane draws, so ``a`` is answered from what the panes showed
    in the frame before (``withheld``, given this frame): a body that was not on
    screen, one never drawn, or one last drawn on an earlier visit -- the row the
    cursor reached on this very frame -- is not approved. ``r`` and ``e`` ask nothing
    of the body.

    **``a`` is read without ImGui's key repeat**, alone of the letters. Held, it would
    approve again a quarter second in and every 50 ms after: the row the cursor
    follows to once the one approved leaves, as soon as that row's dwell is spent,
    with nothing to say the operator read it, and the batch form whatever arrived in
    the agent's queue meanwhile. One press is one approve.

    ``r`` asks for a reason, in the field on the inbox row, and the row's button
    sends it. Where the inbox failed to draw there is no field and no button, and
    a call that cannot be refused is an agent parked until its session is closed:
    there ``r`` sends the rejection itself, with whatever reason was already typed.

    ``escape_spent`` is an Escape another control took (``app._handle_keys``): it
    cancels nothing here, and an edit open under it keeps what was typed. It still
    counts as the gesture that ends a hold: the operator pressed it, and it shows
    they are no longer typing whichever control it was aimed at.
    """
    io = imgui.get_io()
    free = state.hold.step(text_input=bool(io.want_text_input), gesture=_stopped_typing())
    if not free or io.want_capture_keyboard:
        return
    chord = io.key_ctrl or io.key_alt or io.key_super
    frame = int(imgui.get_frame_count())

    def letter(key: imgui.Key, repeat: bool = True) -> bool:
        return not chord and imgui.is_key_pressed(key, repeat)

    escape = not escape_spent and bool(imgui.is_key_pressed(imgui.Key.escape))

    if letter(imgui.Key.j):
        focus.move(snap, 1)
    if letter(imgui.Key.k):
        focus.move(snap, -1)

    if escape:
        state.editing = None
        state.confirming_global = False
        state.edit_error = None
        state.refusal = None

    current = focus.obligation(snap)
    if not isinstance(current, ApprovalNeeded):
        return
    pending = current.approval

    # The keys that open a text box come first and end the frame's shortcuts:
    # what is typed next is for the box, and an ``a`` that shares the frame with
    # one of them is the start of it (``Hold.begin``). ``r`` where the inbox failed
    # to draw opens no box -- it sends the rejection -- and ends them too.
    opened = False
    if letter(imgui.Key.r):
        if INBOX in failed_panes(state):
            resolve(bridge, state, pending, approved=False)
            return
        state.focus_reason = True
        opened = True
    if letter(imgui.Key.e):
        state.editing = pending.id
        state.edits.setdefault(pending.id, pretty_args(pending))
        opened = True
    if opened:
        state.hold.begin()
        return

    if letter(imgui.Key.a, repeat=False):
        # Shift+A is the batch form, scoped to the focused agent. Tested as one
        # branch rather than two ifs: an unguarded pair fires both, so Shift+A
        # would approve the focused call *and* everything beside it.
        if io.key_shift:
            approve_all_for_node(bridge, snap, state, pending.node)
        else:
            resolve(bridge, state, pending, approved=True, frame=frame)
    if escape:
        state.edits.pop(pending.id, None)


def _stopped_typing() -> bool:
    """Whether this frame carries Escape or a mouse press: see ``Hold``."""
    return bool(imgui.is_key_pressed(imgui.Key.escape)) or any(
        bool(imgui.is_mouse_clicked(button))
        for button in (imgui.MouseButton_.left, imgui.MouseButton_.right, imgui.MouseButton_.middle)
    )


def pretty_args(pending: PendingApproval) -> str:
    import json

    return json.dumps(dict(pending.raw_args), indent=2, sort_keys=True)


def shown_command(pending: PendingApproval) -> str | None:
    """
    A Bash call's command as every approval surface draws it, or ``None`` for a
    call that has none: ``gate.rows.command_shown`` of the command as the agent
    sent it, which is what the queue row's summary is made from.

    Of ``raw_args`` and not of the drawable twin, and the one reader of it that
    draws. ``commandtext.visible`` emits printable ASCII and newline only, so
    what it returns is drawable whatever the command held. Made from the twin
    it would escape twice: a lone surrogate the twin spells ``\\udc80`` would be
    drawn ``\\\\udc80``, which is how the row spells a backslash the agent typed,
    and two surfaces would show one string for two commands.
    """
    return command_shown(pending.tool_name, "command", pending.raw_args.get("command"))


def call_connector(snap: Snapshot, pending: PendingApproval) -> str | None:
    """
    The name of the connector, among those ``pending``'s session holds, whose tool
    ``pending`` calls, or None. The CLI prefixes a server's tools with the name it
    was given (``Session._mcp_servers``), so the name is matched as the whole
    ``mcp__<name>__`` prefix; of two that both match, the longer is the server.
    """
    if not connector(pending.tool_name):
        return None
    root = snap.get((pending.node[0], None))
    if root is None:
        return None
    names = [h.name for h in root.connectors if pending.tool_name.startswith(f"mcp__{h.name}__")]
    return max(names, key=len, default=None)


@dataclass(frozen=True, slots=True)
class ParkedConnector:
    """
    What a parked connector call's row says of its connector, and whether to say
    it in the warning colour: either signal failing (``fleet_view.connector_down``,
    the card marker's rule).
    """

    text: str
    down: bool


def parked_connector_line(
    snap: Snapshot, pending: PendingApproval, now: float
) -> ParkedConnector | None:
    """
    What the parked call's connector last read as, beside the call (R5), or None
    to draw nothing: a call that is not a connector's, or a session holding no
    connector health at all, draws as it did before connectors had any.

    A connector call in a session that holds health for others but not this one
    is said to have no reading: the operator is deciding whether to let a call
    run, and a blank is not the same as a reading that was fine. ``now`` is the
    store's clock, as every time on a record is.
    """
    if not connector(pending.tool_name):
        return None
    root = snap.get((pending.node[0], None))
    if root is None or not root.connectors:
        return None
    name = call_connector(snap, pending)
    if name is None:
        return ParkedConnector("its connector: no reading yet", down=False)
    held = next(h for h in root.connectors if h.name == name)
    line = f"{name}: {health.connection_text(held, now)}"
    call = health.call_text(held, now)
    return ParkedConnector(
        line if call is None else f"{line}; {call}", down=fleet_view.connector_down(held)
    )
