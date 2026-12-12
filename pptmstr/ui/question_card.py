"""
The one question the operator is asked, kept in front of them until it is answered.

A card in SESSION, between the scrolling log and the composer and a child of
neither: a wake, a notice or a report is a run in the log and cannot move what the
log does not draw. It shows the oldest open decision of the focused session's
agents, as ``decision_view.draw_body`` draws it in the inbox row and DETAIL (a
typeset Markdown document behind the bar of an agent's words, in ``Pane.CONTEXT``'s
switch), with a button for each option the asker offered, the answer box, and how many
more wait behind it. See ``planning/2026-12-03-the-operator-keeps-one-question-in-view.md``
Part 1.

**The set** is the open decisions of the session (``Snapshot.needs_you``'s
``DecisionOwed``, which holds an open decision and nothing else), so a closed,
answered, dismissed or withdrawn one is not in it, and nor is another session's.
A decision raised on a channel by this session's lead is this session's; the lead
across the link reads the answer and gets no card, having asked nothing.

**Which one: the oldest, and the one the card showed last while it is still open.**
Newest-first would put a question under the operator's eyes behind one that has
just arrived. A restored decision is stamped on this run's clock at or before the
reading (``at_of`` in the store's restore) and so sorts ahead of everything raised after the
restore; the pin is what keeps whatever sorts first from displacing the question being
answered. ``CardState`` holds the pin per session.

**The answer is the one in use.** An option button fills the answer box with that
option's words and arms the second press of ``decision_view.Act.SEND``
(``decision_view.pick``, which the option cards of the inbox row and DETAIL press
too): it never sends. The body draws the options as cards that are no control,
for what choosing each changes and the ★; the buttons are the card's presses. The
box then holds exactly what typing the option would have, so what
``read_decisions`` hands the asker is the same bytes. Sending is
``decision_view.draw_answer_box``'s, and emits the intent the inbox row emits.

**Not drawn here.** A withdrawn decision's unsent draft is not shown on the card; it
stays in ``DecisionState.drafts`` and in DETAIL's closed list (``decision_view
._unsent``). Collapsing the card is not offered: it is the way back to a buried
question.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from imgui_bundle import imgui

from ..bridge import Bridge
from ..model import DecisionId, DecisionOwed, Snapshot
from ..theme import P
from . import decision_view, typeset, widgets
from .decision_view import DecisionState, Surface

# The body's height, in lines of text. A function of the font and not of the
# question, so showing the next question does not move the composer under it. In a
# window too short for that, as many lines as are left, and never fewer than the least.
CARD_BODY_LINES = 12
CARD_BODY_LEAST_LINES = 3
# Characters of an option's words drawn on its button; the tooltip has the rest.
LABEL_CHARS = 48

COMPOSER_NOTE = "a message typed in the box below goes to the session and does not answer this"
CLEAR_TO_PICK = decision_view.CLEAR_TO_PICK
BODY_REST = "DETAIL has it too, and copy puts the whole on the clipboard"


@dataclass(frozen=True, slots=True)
class Card:
    """What the card shows, and nothing its draw has to decide."""

    owed: DecisionOwed
    # Further open questions of the session behind this one.
    queued: int
    # What each option button answers, in order: the option's words as the asker gave them.
    answers: tuple[str, ...]

    @property
    def id(self) -> DecisionId:
        return self.owed.decision.id


@dataclass
class CardState:
    """
    The decision each session's card showed last frame, held so it stays the card, and
    how tall its body was, which is what ``draw``'s ``spare`` is measured against.
    """

    pinned: dict[str, DecisionId] = field(default_factory=dict)
    body: float = 0.0


def open_questions(snap: Snapshot, session_id: str) -> tuple[DecisionOwed, ...]:
    """
    The session's open decisions, oldest first (``raised_at``, then id).

    The lead's and every sub-agent's of the session. ``needs_you`` holds a
    decision only while it is open (``store.owing``), so nothing else is filtered.
    """
    return tuple(
        sorted(
            (
                owed
                for owed in snap.needs_you
                if isinstance(owed, DecisionOwed) and owed.decision.session_id == session_id
            ),
            key=lambda owed: (owed.decision.raised_at, owed.decision.id),
        )
    )


def answers(owed: DecisionOwed) -> tuple[str, ...]:
    """
    The words each option button answers with: the option's choice as given, for
    each one that could be sent as an answer (``decision_view.sendable``).
    """
    return tuple(
        option.choice for option in owed.decision.options if decision_view.sendable(option.choice)
    )


def card(snap: Snapshot, session_id: str, pinned: DecisionId | None) -> Card | None:
    """
    The card for ``session_id``, or None when it has no open question.

    ``pinned`` is the decision the card showed last frame: while it is still one
    of the session's open decisions it is the card, whatever else is older.
    """
    waiting = open_questions(snap, session_id)
    if not waiting:
        return None
    shown = next((owed for owed in waiting if owed.decision.id == pinned), waiting[0])
    return Card(owed=shown, queued=len(waiting) - 1, answers=answers(shown))


def header(snap: Snapshot, shown: Card, now: float) -> str:
    """The line of pptmstr's own over the question: who asks, how long ago, what waits."""
    decision = shown.owed.decision
    said = [
        f"question from {decision_view.asker_role(snap, decision)}",
        widgets.format_elapsed(now - shown.owed.since),
    ]
    marker = decision_view.channel_marker(snap, decision)
    if marker is not None:
        said.append(marker)
    if shown.queued:
        said.append(f"{shown.queued} more waiting")
    return " · ".join(said)


def option_label(choice: str) -> str:
    """
    One option's words as a button's text: one line, cut at ``LABEL_CHARS``, and with
    no ``##`` in it, which ImGui would take as the end of the label.
    """
    shown = widgets.one_line(choice).strip()
    while "##" in shown:
        shown = shown.replace("##", "# #")
    if len(shown) > LABEL_CHARS:
        shown = shown[: LABEL_CHARS - 1].rstrip() + "…"
    return shown


def flow(widths: Sequence[float], avail: float, gap: float) -> tuple[int, ...]:
    """
    The index of the button that starts each row, for buttons ``widths`` wide laid
    out left to right in ``avail`` with ``gap`` between. A button wider than a row
    has a row to itself.
    """
    starts: list[int] = []
    used = 0.0
    for index, width in enumerate(widths):
        if index == 0 or used + gap + width > avail:
            starts.append(index)
            used = width
        else:
            used += gap + width
    return tuple(starts)


def draw(
    snap: Snapshot,
    state: CardState,
    decisions: DecisionState,
    bridge: Bridge,
    session_id: str,
    now: float,
    *,
    wrap: bool = True,
    spare: float = math.inf,
) -> None:
    """
    The card, if the session has an open question; nothing otherwise.

    Drawn in SESSION between the log and the composer, so the composer's measured
    room (``app.AppState.composer_room``) includes it. The body is a child of fixed
    height that scrolls inside the card, sideways too, so nothing an agent wrote can
    move the log or the pane.

    ``spare`` is how much taller than last frame's the card may be: what the window
    holds beyond the log's floor and what the card and composer took last frame, so
    negative where they did not fit. The body takes it up or gives it back, between
    its least and ``CARD_BODY_LINES``. Last frame's height cannot move this one's, as
    the composer's cannot move the log's (``app._scrollback_height``).
    """
    shown = card(snap, session_id, state.pinned.get(session_id))
    if shown is None:
        state.pinned.pop(session_id, None)
        state.body = 0.0
        return
    state.pinned[session_id] = shown.id
    decisions.attend(snap, shown.id, Surface.CARD)
    imgui.separator()
    # Per decision, so the body's scroll position is not carried to the next question.
    imgui.push_id(f"question-card:{shown.id}")
    if typeset.enabled(typeset.Pane.CONTEXT):
        typeset.label(header(snap, shown, now), colour=P.text_strong)
    else:
        imgui.text_colored(P.text_strong.vec4, header(snap, shown, now))
    line_h = imgui.get_text_line_height_with_spacing()
    state.body = max(
        CARD_BODY_LEAST_LINES * line_h, min(CARD_BODY_LINES * line_h, state.body + spare)
    )
    if imgui.begin_child(
        "##body",
        imgui.ImVec2(-8.0, state.body),
        imgui.ChildFlags_.borders,
        imgui.WindowFlags_.horizontal_scrollbar,
    ):
        imgui.push_text_wrap_pos(0.0)
        decision_view.draw_body(
            snap,
            shown.owed,
            limit=decision_view.DETAIL_CHARS,
            rest=BODY_REST,
            pane=typeset.Pane.CONTEXT,
        )
        imgui.pop_text_wrap_pos()
    imgui.end_child()
    _options(shown, decisions)
    decision_view.draw_answer_box(
        snap, decisions, bridge, shown.owed, wrap=wrap, surface=Surface.CARD
    )
    imgui.text_disabled(COMPOSER_NOTE)
    imgui.pop_id()


def _options(shown: Card, decisions: DecisionState) -> None:
    """
    A button per option, wrapped to the card's width. Always at least one line high,
    so a question with no options and one with some do not move the box below.
    """
    if not shown.answers:
        imgui.dummy(imgui.ImVec2(0.0, imgui.get_text_line_height_with_spacing()))
        return
    decision_id = shown.id
    taken = decision_view.picks_held(decisions, decision_id)
    labels = [option_label(answer) for answer in shown.answers]
    style = imgui.get_style()
    widths = [imgui.calc_text_size(label).x + style.frame_padding.x * 2 for label in labels]
    starts = flow(widths, imgui.get_content_region_avail().x, style.item_spacing.x)
    if taken:
        imgui.begin_disabled()
    for index, (label, answer) in enumerate(zip(labels, shown.answers, strict=True)):
        if index not in starts:
            imgui.same_line()
        # ``taken`` as well as the click: a disabled button is greyed, and the rule
        # must not rest on what a greyed button reports.
        if imgui.button(f"{label}###option-{index}") and not taken:
            decision_view.pick(decisions, decision_id, answer, Surface.CARD)
        if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
            if taken:
                imgui.set_tooltip(CLEAR_TO_PICK)
            elif label != answer:
                imgui.set_tooltip(widgets.author_text(answer))
    if taken:
        imgui.end_disabled()
