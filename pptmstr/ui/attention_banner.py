"""
One line above the pinned question: what else waits on the operator, and for how long.

The question card (``ui/question_card``) is the one open question of the focused
session. Everything else the operator owes is a row in NEEDS YOU, and a held wake or
a parked approval that nobody opens NEEDS YOU to see can wait a night (§19 of the
2026-11-25 dogfood feedback). This is the line that says so where the composer is.
See ``planning/2026-12-03-the-operator-keeps-one-question-in-view.md`` Part 6.

**It reads ``Snapshot.needs_you``**, the one projection of what the operator owes,
and not ``pending.pending``, which is a lead's own view composed for the agent. A
held wake is a ``WakeChainHeld`` row there; a call parked for hours is an
``ApprovalNeeded`` with its ``since``.

**What it counts is every row but what the focused session already shows.** Its
decisions are the card's (the card's "N more waiting" counts the rest) and its ended
turn is what its composer is for, so those two are left out; a decision or an ended
turn of another session is counted. Approvals, commands and every hold are counted
whichever session they belong to, since neither the card nor the composer shows them.

**It names no agent's words.** The line is composed here from counts and ages, so
nothing an agent wrote can imitate it (the bar-and-gutter rule of ``ui/typeset``
does not have to be applied to it).

Empty when nothing counts, and still one line high: a line that came and went would
move the card and the composer below it. A click points the one cursor at the oldest row it
counts (``focus.FocusState.to_obligation``) and brings DETAIL in front, as a click on
a rail badge does.

Not drawn where no SESSION dock is: the status bar's "N need you · oldest ..." is
what remains there.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from ..model import (
    RATE_LIMIT_REACHED,
    DecisionOwed,
    Obligation,
    ObligationKind,
    SessionFailed,
    Snapshot,
)
from ..theme import P
from . import session_menu, widgets
from .focus import FocusState

# What each kind is called, singular and plural, in the order the line lists them:
# what is held for the operator first, which is what goes unseen longest.
_NAMES: tuple[tuple[ObligationKind, str, str], ...] = (
    (ObligationKind.APPROVAL, "approval", "approvals"),
    (ObligationKind.WAKE_CHAIN, "link wake held", "link wakes held"),
    (ObligationKind.PEER_HELD, "link with mail held", "links with mail held"),
    (ObligationKind.CHECK_IN, "link check-in due", "link check-ins due"),
    (ObligationKind.COMMAND, "command to run", "commands to run"),
    (ObligationKind.DECISION, "question in another session", "questions in other sessions"),
    (ObligationKind.PEER_QUESTION, "unanswered link question", "unanswered link questions"),
    (ObligationKind.QUESTION, "session waiting for a reply", "sessions waiting for a reply"),
    (ObligationKind.FAILURE, "failed session", "failed sessions"),
    (ObligationKind.ABANDONED, "abandoned call", "abandoned calls"),
)

PICK = "click to open the oldest in NEEDS YOU"


@dataclass(frozen=True, slots=True)
class Banner:
    """The line, and the row a click on it points the cursor at."""

    text: str
    # The oldest of the rows the line counts.
    oldest: Obligation
    # How many rows it counts.
    count: int


def counted(snap: Snapshot, session_id: str | None) -> tuple[Obligation, ...]:
    """
    The rows the banner counts: all of ``needs_you`` but the two the focused session
    already shows. Its own decisions are the card's, and its own ended turn is what its
    composer is open for: counted, every idle session the operator talks to would carry
    a standing "waiting for a reply" line, and the line would stop being read.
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


def banner(snap: Snapshot, session_id: str | None, now: float) -> Banner | None:
    """
    The banner for the session in focus, or None when nothing but its own question
    waits. ``now`` is on the store's clock, as every row's ``since`` is.

    Each kind is a count and the age of the oldest of it: "3 approvals, oldest 8h45m ·
    1 link wake held, oldest 12m00s". The sessions the API's rate limit stopped are one
    item, whatever their number, naming them: one cause is not N failed sessions.
    """
    rows = counted(snap, session_id)
    if not rows:
        return None
    stopped = [row for row in rows if isinstance(row, SessionFailed) and row.rate_limited]
    said: list[str] = []
    for kind, one, many in _NAMES:
        of_kind = [row for row in rows if row.kind is kind and row not in stopped]
        if not of_kind:
            continue
        age = widgets.format_elapsed(now - min(row.since for row in of_kind))
        said.append(f"{len(of_kind)} {one if len(of_kind) == 1 else many}, oldest {age}")
    if stopped:
        names = dict.fromkeys(
            widgets.one_line(session_menu.peer_label(snap, row.node[0])) for row in stopped
        )
        said.append(f"{RATE_LIMIT_REACHED}: stopped {', '.join(names)}")
    return Banner(
        text=" · ".join(said),
        oldest=min(rows, key=lambda row: row.since),
        count=len(rows),
    )


def draw(
    snap: Snapshot,
    focus: FocusState,
    session_id: str | None,
    now: float,
    opened: Callable[[], None] | None = None,
) -> None:
    """
    The banner, if anything counts; its line left empty otherwise, so the card and the
    composer below it do not move as it comes and goes. One line, clipped to the pane
    with its cut marked, the whole in a tooltip. A click moves the cursor to the oldest
    row it counts and calls ``opened`` (bring DETAIL in front).
    """
    shown = banner(snap, session_id, now)
    if shown is None:
        imgui.dummy(imgui.ImVec2(0.0, imgui.get_text_line_height()))
        return
    imgui.push_style_color(imgui.Col_.text, P.state_awaiting.vec4)
    room = imgui.get_content_region_avail().x
    # The id is fixed: the text changes every minute and must not make a new widget.
    clicked, _ = imgui.selectable(f"{widgets.ellipsis(shown.text, room)}###attention-banner", False)
    imgui.pop_style_color()
    if imgui.is_item_hovered():
        imgui.set_tooltip(f"{shown.text}\n{PICK}")
    if clicked:
        focus.to_obligation(shown.oldest)
        if opened is not None:
            opened()
