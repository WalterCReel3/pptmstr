"""
One line under SESSION's log: what waits on the operator, and for how long.

A question is read and answered in DETAIL and never in SESSION, so with DETAIL closed
or showing something else this line is what tells the operator one is open. Everything
else the operator owes is a row in NEEDS YOU, and a check-in due or a parked approval
that nobody opens NEEDS YOU to see can wait a night (§19 of the 2026-11-25 dogfood
feedback). This is the line that says so where the composer is. See
``planning/2026-12-03-the-operator-keeps-one-question-in-view.md`` Part 6, and its
2027-01-01 section for why the question is not drawn here.

**It reads ``Snapshot.needs_you``**, the one projection of what the operator owes,
and not ``pending.pending``, which is a lead's own view composed for the agent. A
call parked for hours is an ``ApprovalNeeded`` with its ``since``.

**What it counts is every row but the focused session's ended turn.** Its open
decisions lead the line, as "N questions open", since nothing else in SESSION says
so; its ended turn is what its composer is for, so that one is left out. A decision
or an ended turn of another session is counted. Approvals, commands and every hold
are counted whichever session they belong to.

**It names no agent's words.** The line is composed here from counts and ages, so
nothing an agent wrote can imitate it (the bar-and-gutter rule of ``ui/typeset``
does not have to be applied to it).

Empty when nothing counts, and still one line high: a line that came and went would
move the composer below it. There is no key that reaches a question, so the line says
"click": a click points the one cursor at the session's open question, or at the
oldest row it counts when there is none (``focus.FocusState.to_obligation``), and
brings DETAIL in front, as a click on a rail badge does. It is drawn while DETAIL is
open as well: it is a count, not a second drawing of the question.

Not drawn where no SESSION dock is: the status bar's "N need you · oldest ..." is
what remains there.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from ..model import (
    RATE_LIMIT_REACHED,
    DecisionId,
    DecisionOwed,
    Obligation,
    ObligationKind,
    SessionFailed,
    Snapshot,
)
from ..theme import P
from . import decision_view, session_menu, widgets
from .focus import FocusState

# What each kind is called, singular and plural, in the order the line lists them:
# what is held for the operator first, which is what goes unseen longest. The short
# names are the line's, so that every count and every age fits a pane of ordinary
# width; the long names are its tooltip's, which says the same counts in full.
_NAMES: tuple[tuple[ObligationKind, str, str, str, str], ...] = (
    (ObligationKind.APPROVAL, "approval", "approvals", "approval", "approvals"),
    (
        ObligationKind.PEER_HELD,
        "held link",
        "held links",
        "link with mail held",
        "links with mail held",
    ),
    (
        ObligationKind.CHECK_IN,
        "check-in due",
        "check-ins due",
        "link check-in due",
        "link check-ins due",
    ),
    (ObligationKind.COMMAND, "command", "commands", "command to run", "commands to run"),
    (
        ObligationKind.DECISION,
        "question elsewhere",
        "questions elsewhere",
        "question in another session",
        "questions in other sessions",
    ),
    (
        ObligationKind.PEER_QUESTION,
        "link question",
        "link questions",
        "unanswered link question",
        "unanswered link questions",
    ),
    (
        ObligationKind.QUESTION,
        "reply due",
        "replies due",
        "session waiting for a reply",
        "sessions waiting for a reply",
    ),
    (
        ObligationKind.FAILURE,
        "failed session",
        "failed sessions",
        "failed session",
        "failed sessions",
    ),
    (
        ObligationKind.ABANDONED,
        "abandoned call",
        "abandoned calls",
        "abandoned call",
        "abandoned calls",
    ),
)

# The focused session's open questions lead the line; what a click does with them is
# the tooltip's.
HERE_ONE = "1 question open, oldest {age}: click to answer it in DETAIL"
HERE_MANY = "{count} questions open, oldest {age}: click to answer them in DETAIL"
HERE_ONE_WHOLE = "1 question from this session's agents, oldest {age}, read and answered in DETAIL"
HERE_MANY_WHOLE = (
    "{count} questions from this session's agents, oldest {age}, "
    "read and answered in DETAIL one at a time"
)
PICK = "click to open the oldest in DETAIL"
PICK_QUESTION = "click to show the question in DETAIL and answer it there"


@dataclass(frozen=True, slots=True)
class Banner:
    """The line, the same counts in full for its tooltip, and the row a click points at."""

    text: str
    # The line with each kind's long name: the tooltip's.
    whole: str
    # The oldest of the rows the line counts.
    oldest: Obligation
    # How many rows it counts, the session's open questions among them.
    count: int
    # The open question a click shows, when the session has one.
    question: DecisionOwed | None = None


def counted(snap: Snapshot, session_id: str | None) -> tuple[Obligation, ...]:
    """
    The rows the banner counts apart from the focused session's open questions, which
    lead the line (``question``): all of ``needs_you`` but its decisions and its ended
    turn. Its ended turn is what its composer is open for: counted, every idle session
    the operator talks to would carry a standing "waiting for a reply" line, and the
    line would stop being read.
    """
    return tuple(
        owed
        for owed in snap.needs_you
        if not (
            session_id is not None
            and owed.node[0] == session_id
            and (isinstance(owed, DecisionOwed) or owed.kind is ObligationKind.QUESTION)
        )
    )


def question(
    snap: Snapshot, session_id: str | None, shown: DecisionId | None
) -> DecisionOwed | None:
    """
    The open question a click shows: ``shown`` while it is still one of the session's
    open decisions, else the oldest. ``shown`` is the decision DETAIL has under the
    cursor, so a question restored ahead of the one being read cannot displace it.
    None when there is no session or it has no open question.
    """
    if session_id is None:
        return None
    waiting = decision_view.open_questions(snap, session_id)
    if not waiting:
        return None
    return next((owed for owed in waiting if owed.decision.id == shown), waiting[0])


def banner(
    snap: Snapshot, session_id: str | None, now: float, shown: DecisionId | None = None
) -> Banner | None:
    """
    The banner for the session in focus, or None when nothing waits that it counts.
    ``now`` is on the store's clock, as every row's ``since`` is; ``shown`` is the
    decision under the cursor (``question``).

    Each kind is a count and the age of the oldest of it: "3 approvals, oldest 8h45m ·
    1 check-in due, oldest 12m00s"; ``whole`` says "1 link check-in due" there. The sessions
    the API's rate limit stopped are one item, whatever their number, naming them: one
    cause is not N failed sessions.
    """
    rows = counted(snap, session_id)
    here = () if session_id is None else decision_view.open_questions(snap, session_id)
    if not rows and not here:
        return None
    stopped = [row for row in rows if isinstance(row, SessionFailed) and row.rate_limited]
    said: list[str] = []
    whole: list[str] = []
    if here:
        age = widgets.format_elapsed(now - min(owed.since for owed in here))
        single = len(here) == 1
        said.append((HERE_ONE if single else HERE_MANY).format(count=len(here), age=age))
        whole.append(
            (HERE_ONE_WHOLE if single else HERE_MANY_WHOLE).format(count=len(here), age=age)
        )
    for kind, one, many, long_one, long_many in _NAMES:
        of_kind = [row for row in rows if row.kind is kind and row not in stopped]
        if not of_kind:
            continue
        age = widgets.format_elapsed(now - min(row.since for row in of_kind))
        single = len(of_kind) == 1
        said.append(f"{len(of_kind)} {one if single else many}, oldest {age}")
        whole.append(f"{len(of_kind)} {long_one if single else long_many}, oldest {age}")
    if stopped:
        names = dict.fromkeys(
            widgets.one_line(session_menu.peer_label(snap, row.node[0])) for row in stopped
        )
        said.append(f"{RATE_LIMIT_REACHED}: stopped {', '.join(names)}")
        whole.append(said[-1])
    return Banner(
        text=" · ".join(said),
        whole=" · ".join(whole),
        oldest=min((*rows, *here), key=lambda row: row.since),
        count=len(rows) + len(here),
        question=question(snap, session_id, shown),
    )


def draw(
    snap: Snapshot,
    focus: FocusState,
    session_id: str | None,
    now: float,
    opened: Callable[[], None] | None = None,
) -> None:
    """
    The banner, if anything counts; its line left empty otherwise, so the composer
    below it does not move as it comes and goes. One line, clipped to the pane with
    its cut marked, the same counts with each kind's long name in a tooltip. A click
    moves the cursor to the session's open question, or else to the oldest row it
    counts, and calls ``opened`` (bring DETAIL in front).
    """
    cursor = focus.obligation(snap)
    held = cursor.decision.id if isinstance(cursor, DecisionOwed) else None
    shown = banner(snap, session_id, now, held)
    if shown is None:
        imgui.dummy(imgui.ImVec2(0.0, imgui.get_text_line_height()))
        return
    imgui.push_style_color(imgui.Col_.text, P.state_awaiting.vec4)
    room = imgui.get_content_region_avail().x
    # The id is fixed: the text changes every minute and must not make a new widget.
    clicked, _ = imgui.selectable(f"{widgets.ellipsis(shown.text, room)}###attention-banner", False)
    imgui.pop_style_color()
    if imgui.is_item_hovered():
        imgui.set_tooltip(f"{shown.whole}\n{PICK if shown.question is None else PICK_QUESTION}")
    if clicked:
        focus.to_obligation(shown.oldest if shown.question is None else shown.question)
        if opened is not None:
            opened()
