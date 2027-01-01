"""
A decision awaiting the operator: what its body says, and the box that answers it.

Not a pane. A decision is the fourth kind of obligation and is answered where the
other three are -- at its row in the inbox -- with DETAIL carrying the same body
unclipped. Both draw it through here, so the two cannot word a standing or a
reversibility differently.

**Whose words a line is.** Every text on a ``Decision`` is its asker's: the
situation, the question, what happens if it goes unanswered, what it blocks,
each option and its consequence, its sources, the evidence and the
recommendation. Each is drawn behind the bar that marks a line as not this
application's own, and under a heading that is: as a typeset Markdown document
(``widgets.author_document`` over ``widgets.author_parts``) where the pane the
row is drawn in is typeset that frame (``typeset.enabled``) -- the inbox row and
DETAIL -- and as ImGui's text (``board_pane.author``) everywhere else and
whenever the library cannot draw. The bar is the same function's under either. The
headings, the standing, the reversibility and what became of the asker are
composed here from the record's structure and hold none of its sentences.
Under each text, each id in it that the store resolves is a link of the
application's own, saying what the id names (``fleet_find.draw_glosses``, R6 of
``planning/2026-11-30-decisions-reach-the-operator.md``); the text above it is
handed to the bar as it was written. An option's label is the one text drawn
on a control, its card's press, and it is behind the bar there too
(``board_pane.author_inline``).

**The order is the question first** (``reading``; arm B item 12 of
``planning/2026-12-12-arm-b-ui.md``, approved by the operator over the order of
A.2 and A.4 of ``planning/2026-11-30-decisions-reach-the-operator.md``): the
question, strong; the options as cards, ★ beside the one its asker recommends
(``Decision.recommended``); what happens if the operator does not answer, since
in an unattended session it is what will happen; what is going on, under a
triangle that starts open; for the older shape the evidence and the
recommendation; then the facts -- the tasks it blocks, whether and how it
undoes, whose it is, what it rests on that the operator may not have seen, the
channel it was raised on and what an answer will meet. Each source is glossed
as the id it is and opens its item (``fleet_find.draw_sources``); a path among
them is said to be named and not checked, because nothing here can read the
asker's files. Which sources are
paths is ``model.source_kinds``' to say, the rule the bus checked them by.

**A decision with a body is the asker's one Markdown text** (``Decision.body``): what is
going on, each option and what choosing it changes, and the recommendation, with the
question, what happens if unanswered when stated, the options as the labels the operator
answers with, and the sources when given. It has no evidence or recommendation of its own,
raised no field late, and ``sections`` says nothing of what it did not give.

**A decision raised before a field existed says so.** ``Decision.predates`` names
the fields it lacks; each is drawn as ``RAISED_BEFORE_THE_FIELD`` under its
heading, never as an empty text, and ``predates_line`` lists them among the facts.
Sources stated as none (``()``) are the asker's claim and are drawn as that.

**The options are the presses.** Where the decision is answered -- the inbox
row, and DETAIL where it acts -- a press on an option's card puts its label in
the answer box and arms the box's send (``pick``); the second press is the box's,
never where the first was, so a double click picks and does not send. While the
box holds text a press is greyed (``CLEAR_TO_PICK``). Elsewhere the cards are drawn
and press nothing.

**The recommendation of the older shape is its own block, after the evidence.**
The record holds it apart from the evidence so that what is known can be read
before what the asker wants done with it; ``sections`` keeps the two as two
entries and ``draw_body`` puts a rule between them. Under its options, where
the ★ of the newer shape would be, ``recommendation_line`` says whether there is
one.

**A decision raised on a channel says so among its facts and in every heading.**
Its answer may be read by the lead across the link as well as by its asker, so
the channel, the lead that raised it and who reads the answer are among the
facts (``channel_facts``), and the queue row and DETAIL's heading carry the
short form (``channel_marker``), in view before an answer is
written. A decision with no channel draws neither.

**A raise held at the gate is drawn as the decision it would be**
(``draw_held``, from ``gate.rows.held_decision``): the same order, its cards no
control, under a band naming its asker, every line the gate says of the call
in its ink.

**The answer is final and is sent as typed.** The store keeps the first answer
and ignores a second, so sending is two presses: the first shows what is about to
go and holds the box read-only, the second sends the draft exactly as it stands
-- nothing stripped, nothing joined. An answer with nothing to read in it is not
sendable; closing a decision without answering is what dismiss is for.

**A draft is cleared by the store and by nothing here.** Sending emits the intent
and leaves the draft where it is. It goes when the snapshot shows the decision
answered or dismissed, so a draft whose answer did not land -- its asker withdrew
first -- is still in hand, and is shown beside the withdrawn decision until the
operator discards it.

**A closed decision says what the open one did.** Its row has left the queue, so
DETAIL's list is the only place it is read: the standing, the reversibility and
everything its asker wrote is there, and ``closed_text`` puts the whole of one on the
clipboard, the answer included. What the operator sent and its asker has not
read is said above that list, outside the triangle, and on the asker's card in
the rail: a wake names an answer and does not hand it over, so one can sit.

**Who an answer wakes, and what this module says of it.** Answering or
dismissing orders a wake of the asker's session (``store.decisions._decided``),
which the shell sends its lead once that lead's turn is over, and drops for a
session that is gone, closed, done, cancelled, failed or off the fleet
(``app._send_wakes``, ``app._sendable``). So a lead whose turn has ended is
woken by the answer and is told nothing of it after it stops; a sub-agent is
never woken itself, and the message to its lead says to pass the answer on
(``waketext._relayed``). For a decision raised on a channel the lead across the
link is woken too while the link carries it, and named it at its next settle
if it was down. ``fate_line`` and ``fate_clause`` say this by the asker's fate
and whether it is a lead, and a line is the warning colour only where the
answer will not reach the asker by itself.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from typing import assert_never

from imgui_bundle import icons_fontawesome_6 as fa
from imgui_bundle import imgui

from ..addresses import role_name
from ..bridge import Bridge
from ..effects import peer_identity, peer_text
from ..fleetsearch import Kind
from ..gate.rows import DecisionLine, HeldDecision
from ..intents import DecisionAnswered, DecisionDismissed
from ..model import (
    MAX_ANSWER_CHARS,
    RAISED_BEFORE_THE_FIELD,
    Answered,
    AskerFate,
    Decision,
    DecisionId,
    DecisionOption,
    DecisionOwed,
    Dismissed,
    NodeId,
    Snapshot,
    Standing,
    Withdrawn,
    source_kinds,
)
from ..theme import Color, P
from . import board_pane, fleet_find, typeset, widgets
from .clip import clip
from .widgets import format_elapsed, multiline_input

# One text of a decision as the inbox row shows it. The row is scanned; DETAIL
# has the room, and a text cut here says so and says where the rest is.
ROW_CHARS = 1500
# The same text in DETAIL. A bound on frame cost, as that pane's are.
DETAIL_CHARS = 20_000
# Closed decisions listed for one session, newest first.
_MAX_CLOSED = 20

_ROW_BODY_LINES = 16.0
_ANSWER_BOX_HEIGHT = 72.0

# What a line of the asker's is behind on the clipboard, and what a line of the
# operator's answer is behind. The bus's two marks (``replies._QUOTE``,
# ``replies._ANSWER``) spelled again; a test holds each pair to one answer. Using
# the operator's mark for the asker would make a copied decision read as answered by
# whoever pasted it.
ASKER_MARK = "| "
ANSWER_MARK = "> "


class Act(enum.Enum):
    """The two ways the operator ends a decision. Each takes a second press."""

    SEND = "send"
    DISMISS = "dismiss"


class Surface(enum.Enum):
    """
    Where an answer box is drawn, for the one thing that belongs to the surface and
    not to the decision: an act waiting for its second press.

    ``ROW`` is the inbox row and DETAIL, which follow one cursor and are attended by
    the one call (``inbox.attend``). A surface not under that cursor would need a
    member of its own, since ``attend`` disarms only its own.
    """

    ROW = "row"


@dataclass
class DecisionState:
    """
    What the operator is part-way through, keyed by decision id.

    Presentation state, for the reason ``ReviewState`` gives: a half-typed answer
    is not a fact about the world. Keyed by decision and not by node or by row,
    so moving the cursor to another row and back finds the draft as it was left.
    """

    drafts: dict[DecisionId, str] = field(default_factory=dict)
    # The act waiting for its second press, and the decision it is on, per surface:
    # the inbox attends every frame with the row under its cursor, and an armed
    # press shared with a surface not under that cursor would be disarmed by it
    # before it could be pressed.
    confirming: dict[Surface, tuple[DecisionId, Act]] = field(default_factory=dict)

    def attend(
        self, snap: Snapshot, focused: DecisionId | None, surface: Surface = Surface.ROW
    ) -> None:
        """
        Once per frame, before a decision row is drawn.

        Drops the drafts the store has finished with: a decision that is answered
        or dismissed, and one the store no longer holds. A withdrawn decision
        keeps its draft -- the operator did not choose that ending, and the text
        may be worth more than the question was.

        An act waits for its second press only while its decision is the one the
        ``surface`` is on (``focused``). Left armed across a change of row, the
        second press would be made by somebody who had since read something else.
        Another surface's armed act is not this call's to disarm.
        """
        for decision_id in [d for d in self.drafts if not _keeps_draft(snap, d)]:
            del self.drafts[decision_id]
        _forget(snap)
        armed = self.confirming.get(surface)
        if armed is not None:
            decision = snap.decisions.get(armed[0])
            if decision is None or not decision.is_open or armed[0] != focused:
                del self.confirming[surface]

    def armed(self, surface: Surface = Surface.ROW) -> tuple[DecisionId, Act] | None:
        """The act waiting for its second press on ``surface``, and its decision."""
        return self.confirming.get(surface)

    def arm(self, decision_id: DecisionId, act: Act, surface: Surface = Surface.ROW) -> None:
        """Wait for the second press of ``act`` on ``decision_id`` at ``surface``."""
        self.confirming[surface] = (decision_id, act)

    def disarm(self, surface: Surface = Surface.ROW) -> None:
        self.confirming.pop(surface, None)

    def pending(self, decision_id: DecisionId, surface: Surface = Surface.ROW) -> Act | None:
        """The act waiting for its second press on this decision at ``surface``, if one is."""
        armed = self.confirming.get(surface)
        if armed is None or armed[0] != decision_id:
            return None
        return armed[1]


def _keeps_draft(snap: Snapshot, decision_id: DecisionId) -> bool:
    decision = snap.decisions.get(decision_id)
    if decision is None:
        return False
    return decision.is_open or isinstance(decision.outcome, Withdrawn)


# -- pure helpers, testable without a GL context -------------------------------


@dataclass(frozen=True, slots=True)
class Line:
    """
    One line in this application's own voice. ``warn`` picks the warning colour,
    and is kept for a line that tells the operator something they would not
    otherwise know; ``dim`` the colour of a line that states an absence.
    """

    text: str
    warn: bool = False
    dim: bool = False


NOTHING_WRITTEN = "(its asker left this empty)"


# Under a field the decision was raised before (``Decision.predates``).
BEFORE_THE_FIELD = f"({RAISED_BEFORE_THE_FIELD})"
# Under sources stated as none: the asker's claim, said as the asker's.
SOURCES_NONE = "(its asker says this rests on nothing you have not seen)"


class Slot(enum.Enum):
    """Which of a decision's texts a ``Section`` is, which is what decides how it is drawn."""

    QUESTION = "question"
    OPTIONS = "options"
    UNANSWERED = "unanswered"
    GOING_ON = "going on"
    EVIDENCE = "evidence"
    RECOMMENDATION = "recommendation"
    BLOCKS = "blocks"
    UNDO = "undo"
    SOURCES = "sources"


@dataclass(frozen=True, slots=True)
class Section:
    """
    One of the asker's texts, under the heading this module gives it.

    ``ids`` is set for a list its asker gave as ids, one to a line of ``text``:
    each is glossed as written (``fleet_find.draw_sources``) rather than
    searched for in the text. ``note`` is a line of this module's own under it.
    """

    slot: Slot
    heading: str
    # The asker's, whole. Never drawn but through ``board_pane.author``.
    text: str
    # What this module says in its place when there is nothing in it to read.
    empty: str = NOTHING_WRITTEN
    ids: tuple[str, ...] | None = None
    note: str | None = None
    # The same text as markdown source, where pptmstr wrote some of the markup
    # around the asker's words (the options' numbers). Set, it is what a typeset
    # draw sets; ``text`` stays what the clipboard and the raw draw have.
    markdown: str | None = None


def asker_role(snap: Snapshot, decision: Decision) -> str:
    """What to call the asker, on one line."""
    return board_pane.one_line(role_name(snap, decision.asker, decision.session_id))


def standing_line(standing: Standing, role: str) -> Line:
    """
    Whose decision it is. A taken one is the warning colour: an answer that
    disagrees with it means work to undo, which an untaken one never does.
    """
    if standing is Standing.OPERATORS:
        return Line("yours to decide: nobody has taken it")
    return Line(f"already taken by {role}, who asks you to ratify it", warn=True)


# A decision its asker says can be undone and gives no undo for
# (planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R8).
REVERSIBLE_CLAIMED = "reversible: claimed, with no undo given"

# Beside every undo an asker gives. The run this came from lost an operator's admin
# access to a change whose undo needed it: a correct undo the change made unreachable.
UNDO_QUESTION = "Does this change remove the access its undo needs?"


def reversible_line(reversible: bool | None, undo: str | None = None) -> Line:
    """
    Whether it can be undone, as its asker states it.

    Only "cannot" is the warning colour: it is the one of the three that changes
    how carefully an answer has to be read. "Did not say" is dim rather than
    plain, so it does not read as the reassuring statement beside it. A "can"
    with no ``undo`` given is ``REVERSIBLE_CLAIMED``, in the warning colour too:
    the reassurance is a claim nobody showed how to make good.
    """
    if reversible is True and not (undo and undo.strip()):
        return Line(REVERSIBLE_CLAIMED, warn=True)
    if reversible is True:
        return Line("its asker says this can be undone, and how: below")
    if reversible is False:
        return Line("its asker says this cannot be undone", warn=True)
    return Line("its asker did not say whether this can be undone", dim=True)


def fate_line(fate: AskerFate, asker: NodeId) -> Line | None:
    """
    What an answer will meet, when its asker is not running. None when it is.

    ``asker`` says whether the asker is its session's lead, the one agent an
    answer wakes (the module docstring). A lead whose turn has ended is woken by
    the answer, so its line is plain; every other line is a warning.

    Closed by ``assert_never``: a fate with no arm here would otherwise draw as
    no line at all, which is what a running asker draws.
    """
    lead = asker[1] is None
    match fate:
        case AskerFate.LIVE:
            return None
        case AskerFate.IDLE if lead:
            return Line(
                "its asker has ended its turn: answering wakes it, with a message"
                " from pptmstr naming this decision"
            )
        case AskerFate.IDLE:
            return Line(
                "its asker has ended its turn and is not woken for an answer: pptmstr"
                " sends its lead a wake instead, asking the lead to pass it on",
                warn=True,
            )
        case AskerFate.STOPPED if lead:
            return Line(
                "its asker has stopped: nothing wakes it for an answer, which it reads"
                " only if its session is resumed and asks for it",
                warn=True,
            )
        case AskerFate.STOPPED:
            return Line(
                "its asker has stopped: pptmstr sends its lead a wake asking it to pass"
                " an answer on, which the asker reads only if it is woken",
                warn=True,
            )
        case AskerFate.UNANNOUNCED:
            return Line(
                "its asker has not been reported as started: it may be working, and"
                " nothing here can say whether it will read an answer",
                warn=True,
            )
        case AskerFate.FAILED if lead:
            return Line(
                "its asker failed: nothing wakes it, and an answer may never be read",
                warn=True,
            )
        case AskerFate.FAILED:
            return Line(
                "its asker failed and will not read an answer: pptmstr sends its lead"
                " a wake, and the lead can read it",
                warn=True,
            )
        case AskerFate.GONE if not lead:
            # Of an earlier run under a root that is running now, or of a
            # session that has left the store, whose lead nothing wakes.
            return Line(
                "its asker is of an earlier run, or its session has left the store, and"
                " will not read an answer: pptmstr sends its session's lead a wake if"
                " that lead is running, and it can read it; dismiss closes this",
                warn=True,
            )
        case AskerFate.GONE:
            return Line(
                "its asker's session was closed: nothing will read an answer,"
                " and dismiss closes this",
                warn=True,
            )
        case _:
            assert_never(fate)


def recommendation_line(decision: Decision) -> Line:
    """
    Whether the asker of a decision in the older shape recommended anything,
    said under its options, where a ★ marks the recommended option of one in
    the shape agents raise now (``Decision.recommended``). That shape's
    recommendation is prose, after what is going on and the evidence, so
    without this its existence is below the fold of every decision with
    evidence worth reading.
    """
    if decision.recommendation.strip():
        return Line("its asker recommends an answer: below, after the evidence")
    return Line("its asker recommends nothing", warn=True)


BLOCKS_NOTHING = "(this blocks nothing on the board)"


def blocks_text(decision: Decision) -> str:
    """
    The tasks the decision blocks, one id to a line; empty when it names none.
    The only reader of ``Decision.blocks`` in this module.

    Each id is its asker's spelling of a task on its board, so it is drawn as the
    asker's and made one line first: an id is not checked for line breaks here.
    """
    return "\n".join(board_pane.one_line(task_id) for task_id in decision.blocks)


def predates_line(decision: Decision) -> Line | None:
    """
    Which of the fields ``raise_decision`` requires the decision was raised
    before, in the order they are drawn; None for one that has them all. Dim:
    it explains an absence and asks nothing of the operator.
    """
    missing = decision.predates
    if not missing:
        return None
    return Line(f"raised before these fields existed: {', '.join(missing)}", dim=True)


def standing_facts(decision: Decision, role: str) -> tuple[Line, ...]:
    """
    What is true of a decision open or closed: whose it is, whether it undoes,
    and which fields it was raised before.
    """
    before = predates_line(decision)
    return (
        standing_line(decision.standing, role),
        reversible_line(decision.reversible, decision.undo),
        *(() if before is None else (before,)),
    )


def _lead(snap: Snapshot, session_id: str) -> str:
    """A session's lead as every lead and the operator are told it (``effects.peer_text``)."""
    return board_pane.one_line(peer_text(peer_identity(snap, session_id)))


def channel_readers(snap: Snapshot, decision: Decision) -> tuple[str, ...]:
    """
    The sessions across the link whose lead reads ``decision``'s answer, in id
    order: empty for a decision with no channel, and for one whose link no
    longer carries it.

    ``Snapshot.channel_decision_readable`` is the rule, asked of the link's
    other member, so what this says is what ``decisions_readable_by`` hands
    that lead and nothing this module decides for itself.
    """
    if decision.link is None:
        return ()
    link = snap.channels.get(decision.link)
    if link is None:
        return ()
    return tuple(
        session
        for session in sorted(link.members - {decision.session_id})
        if snap.channel_decision_readable(decision, session)
    )


def _link_live(snap: Snapshot, decision: Decision) -> bool:
    """Whether ``decision``'s link is in the store and live, carrying it or not."""
    link = None if decision.link is None else snap.channels.get(decision.link)
    return link is not None and link.live


def _not_carried(snap: Snapshot, decision: Decision, name: str) -> str:
    """Why a channel decision's answer stays on the asker's side of its link."""
    link = None if decision.link is None else snap.channels.get(decision.link)
    if link is None:
        return f"the link #{name} is no longer in the store"
    if not link.live:
        return f"the link #{name} has been closed"
    return f"the link #{name} does not carry this decision across"


def channel_facts(snap: Snapshot, decision: Decision, role: str) -> tuple[Line, ...]:
    """
    For a decision raised on a channel between leads: which channel, which lead
    raised it, and who reads the answer. Empty for every other decision, which
    is drawn exactly as it was.

    Who reads is ``channel_readers``'s. While the link carries the decision
    the answer is read by both leads, and the lead across the link is named,
    because an answer written for one team is then read by another. Once it
    does not -- the link closed, or gone from the store -- the answer is read
    on the asker's side alone (``decisions_readable_by``), and that is said in
    place of the lead it no longer reaches.

    Each lead is named by ``effects.peer_text``, the description the leads
    themselves are told, whose card title is quoted as the operator's or an
    agent's.
    """
    if decision.channel is None:
        return ()
    name = board_pane.one_line(decision.channel)
    raiser = (
        f"the lead of {_lead(snap, decision.session_id)}"
        if decision.asker[1] is None
        else f"{role}, on the team of the lead of {_lead(snap, decision.session_id)}"
    )
    lines = [Line(f"raised on #{name}, a channel between two leads, by {raiser}")]
    readers = channel_readers(snap, decision)
    if readers:
        across = " and ".join(f"the lead of {_lead(snap, s)}" for s in readers)
        lines.append(
            Line(
                f"your answer is read by both leads: the one that raised it, and {across}",
                warn=True,
            )
        )
    else:
        who = "the lead that raised it" if decision.asker[1] is None else f"{role} and its lead"
        lines.append(
            Line(
                f"{_not_carried(snap, decision, name)}: your answer is read by {who} only,"
                " and not across the link",
                warn=True,
            )
        )
    return tuple(lines)


def channel_marker(snap: Snapshot, decision: Decision) -> str | None:
    """
    The queue row's short form of ``channel_facts``: the channel, and whether
    the answer crosses it. None for a decision with no channel.

    An answer that does not cross is said of the link as ``_not_carried``
    says it: not live, closed or gone from the store; or live and not
    carrying this decision.
    """
    if decision.channel is None:
        return None
    name = board_pane.one_line(decision.channel)
    if channel_readers(snap, decision):
        return f"#{name} · both leads read the answer"
    why = "link does not carry it" if _link_live(snap, decision) else "link not live"
    return f"#{name} · {why}: only its asker's side reads the answer"


def _option_list(options: Sequence[DecisionOption], choice: Callable[[str], str]) -> str:
    lines: list[str] = []
    for number, option in enumerate(options, start=1):
        lines.append(f"{number}. {choice(board_pane.one_line(option.choice))}")
        if option.consequence.strip():
            lines.extend(f"   {line}" for line in option.consequence.splitlines())
    return "\n".join(lines)


def options_text(options: Sequence[DecisionOption]) -> str:
    """
    The options as one numbered list: each choice on a line of its own and, when
    it has one, what choosing it changes under it, indented. Every choice is
    made one line first (``board_pane.one_line``), so no text of an asker's can
    start a second item.
    """
    return _option_list(options, str)


def options_markdown(options: Sequence[DecisionOption]) -> str:
    """
    ``options_text`` as markdown source: each choice is escaped as well
    (``typeset.escape_markdown``), so that whatever it holds -- a ``#``, a ``**``,
    a ``1.`` -- is its characters and cannot start a heading, an emphasis or an
    item of its own. A consequence is the asker's prose, indented as the item's
    own text and read as markdown inside it.
    """
    return _option_list(options, typeset.escape_markdown)


def _options(decision: Decision) -> tuple[Section, ...]:
    """
    The options and what choosing each changes, or that the decision predates
    them; nothing for a decision with a body that offers none, since it has
    no required field to say it lacks.
    """
    heading = "the options:"
    if decision.options:
        return (
            Section(
                Slot.OPTIONS,
                heading,
                options_text(decision.options),
                markdown=options_markdown(decision.options),
            ),
        )
    if decision.body.strip():
        return ()
    return (Section(Slot.OPTIONS, heading, "", BEFORE_THE_FIELD),)


def _sources(snap: Snapshot, decision: Decision) -> tuple[Section, ...]:
    """
    What the decision rests on that the operator may not have seen, one to a
    line. A source is a file when it resolves to nothing its asker can read
    (``model.source_kinds``), so a task id with a dot in it is not one.
    """
    heading = "what this rests on that you may not have seen:"
    if decision.sources is None:
        return (Section(Slot.SOURCES, heading, "", BEFORE_THE_FIELD),)
    if not decision.sources and decision.body.strip():
        return ()
    kinds = source_kinds(snap, decision.asker, decision.sources)
    files = sum(1 for kind in kinds if kind == "path")
    note = (
        None
        if not files
        else f"{files} of these name{'s' if files == 1 else ''} a file: named, not checked"
    )
    return (
        Section(
            Slot.SOURCES,
            heading,
            "\n".join(board_pane.one_line(source) for source in decision.sources),
            SOURCES_NONE,
            ids=decision.sources,
            note=note,
        ),
    )


# The heading of what happens if the operator does not answer, and of what is
# going on, which an open decision draws as a triangle that starts open.
UNANSWERED = "if you do not answer, what happens:"
GOING_ON = "what is going on:"

# Where the question stands in ``sections``: first, as what everything after it
# is read for. The closed list draws it apart, as what it is scanned for.
_QUESTION_AT = 0
# What the operator is asked and what it rests on, in the order read, ahead of
# the facts (``reading``).
_ASKED = (
    Slot.QUESTION,
    Slot.OPTIONS,
    Slot.UNANSWERED,
    Slot.GOING_ON,
    Slot.EVIDENCE,
    Slot.RECOMMENDATION,
)


def sections(snap: Snapshot, decision: Decision) -> tuple[Section, ...]:
    """
    The asker's texts and the tasks it names, in reading order, each under its
    own heading (the module docstring gives the order and why). The headings are
    this module's, one to a text and short: whose words they are is the bar's
    to say, and the facts name the asker once.

    A decision with a body (``Decision.body``) is the question, the options it
    offers as answers, what happens if unanswered when the asker said, what is
    going on, then the blocked tasks, an undo and the sources when it gave them.
    It has no evidence and no recommendation of its own: the body holds both.

    Any other has the evidence and the recommendation after what is going on,
    the recommendation behind a rule: what is known, then what the asker wants
    done with it. An undo, where the asker gave one, is under a heading that
    carries ``UNDO_QUESTION``. A field the decision was raised before is a
    section with no text, which says ``BEFORE_THE_FIELD``.
    """
    question = Section(Slot.QUESTION, "what you are asked:", decision.question)
    unanswered = Section(Slot.UNANSWERED, UNANSWERED, decision.if_unanswered)
    facts = (
        Section(Slot.BLOCKS, "the tasks it blocks:", blocks_text(decision), BLOCKS_NOTHING),
        *(
            ()
            if decision.undo is None
            else (Section(Slot.UNDO, f"how to undo it. {UNDO_QUESTION}", decision.undo),)
        ),
        *_sources(snap, decision),
    )
    if decision.body.strip():
        return (
            question,
            *_options(decision),
            *((unanswered,) if decision.if_unanswered.strip() else ()),
            Section(Slot.GOING_ON, GOING_ON, decision.body),
            *facts,
        )
    situation_empty = BEFORE_THE_FIELD if "situation" in decision.predates else NOTHING_WRITTEN
    return (
        question,
        *_options(decision),
        unanswered,
        Section(Slot.GOING_ON, GOING_ON, decision.situation, situation_empty),
        Section(Slot.EVIDENCE, "the evidence:", decision.evidence),
        Section(
            Slot.RECOMMENDATION,
            "its recommendation, apart from the evidence above:",
            decision.recommendation,
        ),
        *facts,
    )


def reading(snap: Snapshot, owed: DecisionOwed) -> tuple[Line | Section, ...]:
    """
    An open decision whole, in the order it is drawn and copied: what it asks
    (``sections`` up to the recommendation) and then its facts.

    Under the options of a decision in the older shape, whether its asker
    recommends anything (``recommendation_line``), where the ★ of one in the
    newer shape is. The facts are the tasks it blocks, whether it undoes and
    how, whose it is and which fields it predates, its sources, the channel it
    was raised on and who reads the answer (``channel_facts``), and what an
    answer will meet (``fate_line``). The channel is short in every heading the
    decision has -- the queue row's and DETAIL's -- so who else
    reads the answer is in view before the answer is written.
    """
    decision = owed.decision
    role = asker_role(snap, decision)
    parts = sections(snap, decision)
    said: list[Line | Section] = []
    for part in parts:
        if part.slot in _ASKED:
            said.append(part)
            if part.slot is Slot.OPTIONS and not decision.body.strip():
                said.append(recommendation_line(decision))
    held = {part.slot: part for part in parts}
    before = predates_line(decision)
    fate = fate_line(owed.asker, decision.asker)
    said += [
        held[Slot.BLOCKS],
        reversible_line(decision.reversible, decision.undo),
        *((held[Slot.UNDO],) if Slot.UNDO in held else ()),
        standing_line(decision.standing, role),
        *(() if before is None else (before,)),
        *((held[Slot.SOURCES],) if Slot.SOURCES in held else ()),
        *channel_facts(snap, decision, role),
        *(() if fate is None else (fate,)),
    ]
    return tuple(said)


def outcome_label(decision: Decision, now: float) -> str:
    """How a decision ended and how long ago, or that it has not."""
    outcome = decision.outcome
    if outcome is None:
        return "open"
    age = format_elapsed(now - outcome.at)
    if isinstance(outcome, Answered):
        return f"answered by you {age} ago"
    if isinstance(outcome, Dismissed):
        return f"dismissed by you {age} ago, with no answer"
    if outcome.reason:
        return f"withdrawn {age} ago, with no answer: {board_pane.one_line(outcome.reason)}"
    return f"withdrawn by its asker {age} ago, with no answer"


def delivery_label(decision: Decision, role: str, now: float) -> Line | None:
    """
    Whether the asker has been handed what the operator did. None for a
    decision the operator did nothing to: one still open, and one withdrawn.

    Unread is the warning colour. A wake names an answer and does not hand it
    over, and a sub-agent's reaches it only through its lead, so an answer can
    sit: this line is the only place that shows.

    A sub-agent's is stamped by its own read, or by its lead's once it can no
    longer run (``store._read_by_whom_it_reaches``), and the record does not say
    which, so the line names both. A root's is stamped by its own read alone.
    """
    outcome = decision.outcome
    if isinstance(outcome, Answered):
        what = "answer"
    elif isinstance(outcome, Dismissed):
        what = "dismissal"
    else:
        return None
    if decision.first_delivered_at is None:
        return Line(f"{what} not yet read by {role}", warn=True)
    age = format_elapsed(now - decision.first_delivered_at)
    if decision.asker[1] is not None:
        return Line(
            f"{what} first handed over {age} ago, to {role} or, once {role} could no longer"
            f" run, to its lead"
        )
    return Line(f"{what} first read by {role} {age} ago")


def closed_label(decision: Decision, role: str, now: float) -> str:
    """The line a closed decision is listed under."""
    return f"{board_pane.one_line(decision.id)} from {role}: {outcome_label(decision, now)}"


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


def closed(snap: Snapshot, session_id: str) -> tuple[Decision, ...]:
    """Every decision of a session that has ended, most recently ended first."""
    ended = [
        (d.outcome.at, d.id, d)
        for d in snap.decisions.values()
        if d.session_id == session_id and d.outcome is not None
    ]
    return tuple(d for _, _, d in sorted(ended, key=lambda e: (e[0], e[1]), reverse=True))


def closed_heading(count: int) -> str:
    return f"decisions closed in this session ({count})"


def unread(snap: Snapshot, session_id: str) -> tuple[Decision, ...]:
    """
    The session's decisions the operator ended and their asker has not been
    handed: answered or dismissed, with no delivery stamp. Oldest ending first.
    """
    waiting = [
        d
        for d in reversed(closed(snap, session_id))
        if isinstance(d.outcome, Answered | Dismissed) and d.first_delivered_at is None
    ]
    return tuple(waiting)


def unread_answers(snap: Snapshot, askers: Callable[[NodeId], bool]) -> int:
    """
    How many answers are waiting to be read by an asker ``askers`` accepts.

    Answers only. A dismissal nobody has read costs its asker nothing it was
    waiting for; an answer nobody has read is work proceeding without it.
    """
    return sum(
        1
        for d in snap.decisions.values()
        if isinstance(d.outcome, Answered) and d.first_delivered_at is None and askers(d.asker)
    )


def unread_mark(count: int) -> str:
    """What a rail card says of answers its agent has not read."""
    return f"{count} answer{'' if count == 1 else 's'} unread"


def unread_lines(snap: Snapshot, session_id: str) -> tuple[Line, ...]:
    """
    One line for each asker that has not read what the operator did, drawn above
    the closed list and outside its triangle.
    """
    by_asker: dict[tuple[str, str], list[str]] = {}
    for decision in unread(snap, session_id):
        what = "answered" if isinstance(decision.outcome, Answered) else "dismissed"
        by_asker.setdefault((what, asker_role(snap, decision)), []).append(
            board_pane.one_line(decision.id)
        )
    return tuple(
        Line(f"{what}, not yet read by {role}: {', '.join(ids)}", warn=True)
        for (what, role), ids in by_asker.items()
    )


def sendable(draft: str) -> bool:
    """
    Whether a draft may be sent as an answer.

    One with nothing in it to read may not. The store would keep it -- ``""`` is
    an answer there -- and the asker would be handed an answer that says nothing,
    for good. The draft is judged on a stripped copy and sent as it is. Nor may
    one longer than the store takes: see ``too_long_hint``.
    """
    return bool(draft.strip()) and len(draft) <= MAX_ANSWER_CHARS


def too_long_hint(draft: str) -> str:
    """
    What the box says of a draft past ``model.MAX_ANSWER_CHARS``, with the count.

    The store refuses such an answer and has nobody to tell, so the refusal is
    made here, before the first press, where the operator can still shorten it.
    """
    return (
        f"{len(draft) - MAX_ANSWER_CHARS:,} characters over the {MAX_ANSWER_CHARS:,} limit;"
        " shorten it to send"
    )


EMPTY_HINT = "type an answer to send, or dismiss without one"
# Where the options are presses that fill the box (``pick``).
OPTIONS_HINT = "press an option or type an answer to send it, or dismiss without one"
YOUR_ANSWER = "your answer:"
EMPTY_ANSWER = "(the answer on record is empty)"
ANSWER_FROM_ROW = "answer or dismiss from its row in the inbox"

SEND = "send answer..."
DISMISS = "dismiss..."
CONFIRM = {Act.SEND: "send", Act.DISMISS: "dismiss"}
BACK = "keep editing"


def fate_clause(fate: AskerFate, role: str, asker: NodeId) -> str | None:
    """
    What an answer or a dismissal will meet, said at the second press in one
    short clause. None when it reaches its asker by itself: a running asker
    reads it when it next asks, and a lead whose turn has ended is woken by it.

    Shorter than ``fate_line``, which says the same thing among the facts and
    may have scrolled out of the row's body by the time the operator presses.
    """
    lead = asker[1] is None
    match fate:
        case AskerFate.LIVE:
            return None
        case AskerFate.IDLE if lead:
            return None
        case AskerFate.IDLE:
            return f"{role} has ended its turn and is not woken; its lead is, to pass this on"
        case AskerFate.STOPPED if lead:
            return f"{role} has stopped, is not woken, and reads this only if resumed"
        case AskerFate.STOPPED:
            return f"{role} has stopped; pptmstr wakes its lead to pass this on"
        case AskerFate.UNANNOUNCED:
            return f"{role} has not been reported as started, and may not read this"
        case AskerFate.FAILED if lead:
            return f"{role} failed, is not woken, and may never read this"
        case AskerFate.FAILED:
            return f"{role} failed and will not read this; pptmstr wakes its lead, which can"
        case AskerFate.GONE if not lead:
            return f"{role} is gone and will not read this; its lead can, if it is running"
        case AskerFate.GONE:
            return f"{role}'s session is closed, and nothing will read this"
        case _:
            assert_never(fate)


def confirm_lines(act: Act, role: str, fate: AskerFate, asker: NodeId) -> tuple[Line, ...]:
    """
    What the second press is about to do: one line, in the text colour.

    The finality is said here and nowhere before the first press. A second line,
    in the warning colour, only when what is sent will not reach the asker by
    itself (``fate_clause``) -- that is the one thing at this step the operator
    may not already know.
    """
    if act is Act.SEND:
        ask = Line(f"send this to {role}? answers can't be changed.")
    else:
        ask = Line(f"dismiss without answering? {role} is told.")
    news = fate_clause(fate, role, asker)
    return (ask,) if news is None else (ask, Line(news, warn=True))


def draft_line(draft: str) -> str:
    """What DETAIL says of an answer typed at the row and not sent."""
    return f"your draft is {len(draft):,} characters and has not been sent"


WITHDRAWN_DRAFT = "it was withdrawn with this draft of yours unsent:"
EVERYTHING_ASKED = "everything its asker wrote###asked"
COPY = "copy"


def copy_all(count: int) -> str:
    return f"copy all {count} closed decisions"


def _marked(text: str, mark: str) -> list[str]:
    return [f"{mark}{line}" for line in board_pane.author_text(text).splitlines()]


def _part_text(part: Section) -> list[str]:
    said = ["", part.heading]
    said += _marked(part.text, ASKER_MARK) if part.text.strip() else [part.empty]
    if part.note is not None:
        said.append(part.note)
    return said


def _section_text(snap: Snapshot, decision: Decision) -> list[str]:
    return [line for part in sections(snap, decision) for line in _part_text(part)]


def plain_text(snap: Snapshot, owed: DecisionOwed) -> list[str]:
    """
    The decision for the clipboard, whole, in the order it is drawn (``reading``).

    The clipboard has no bar to put beside the asker's lines, so each one is
    behind ``ASKER_MARK`` and no line of this module's own is.
    """
    said: list[str] = []
    for item in reading(snap, owed):
        said += [item.text] if isinstance(item, Line) else _part_text(item)
    # Each section is set off by a blank line, and the first needs none.
    return said[1:] if said[:1] == [""] else said


def closed_text(snap: Snapshot, decision: Decision, now: float) -> list[str]:
    """
    A closed decision for the clipboard, whole: how it ended, whether its asker
    has read that, everything the asker wrote, and the answer as it was sent.
    """
    role = asker_role(snap, decision)
    parts = [closed_label(decision, role, now)]
    delivery = delivery_label(decision, role, now)
    if delivery is not None:
        parts.append(delivery.text)
    parts += [line.text for line in standing_facts(decision, role)]
    parts += _section_text(snap, decision)
    answer = decision.answer
    if answer is not None:
        parts += ["", YOUR_ANSWER]
        # split and not splitlines: an answer is sent as typed, and one that ends
        # in a line break did end in one.
        parts += (
            [f"{ANSWER_MARK}{line}" for line in board_pane.author_text(answer).split("\n")]
            if answer
            else [EMPTY_ANSWER]
        )
    return parts


# -- drawing -------------------------------------------------------------------


def _line(line: Line, pane: typeset.Pane | None = None) -> None:
    colour = P.warn if line.warn else P.text_dim if line.dim else P.text
    with _own(pane, line.text):
        imgui.text_colored(colour.vec4, line.text)


# The typeset views of the decisions drawn, one cache to a pane and never shared
# between panes (``typeset``'s rule), held here for the reason ``inbox._VIEWS`` is:
# ``draw`` is handed no presentation state of this pane's own. A decision's
# texts never change, so each is read into parts once and the same tuple is
# handed to the view every frame, which is what lets the view compare nothing.
_VIEWS: dict[typeset.Pane, typeset.ViewCache] = {}
_PARTS: dict[tuple[typeset.Pane, DecisionId, str], tuple[str, tuple[typeset.Part, ...]]] = {}


def _parts(
    pane: typeset.Pane, decision_id: DecisionId, heading: str, source: str
) -> tuple[typeset.Part, ...]:
    """The parts of ``source``, read again only when it is not the text last read."""
    held = _PARTS.get((pane, decision_id, heading))
    if held is None or held[0] != source:
        held = (source, widgets.author_parts(source))
        _PARTS[(pane, decision_id, heading)] = held
    return held[1]


def _forget(snap: Snapshot) -> None:
    """Let go of the views and parts of every decision the store no longer holds."""
    for stale in [key for key in _PARTS if key[1] not in snap.decisions]:
        del _PARTS[stale]
    for pane, views in _VIEWS.items():
        views.prune({(key[1], key[2]) for key in _PARTS if key[0] is pane})


@dataclass(frozen=True, slots=True)
class _Typeset:
    """Where one text of a decision is drawn as a typeset document, and as what."""

    pane: typeset.Pane
    decision_id: DecisionId
    heading: str
    markdown: str | None = None


def _authored(
    snap: Snapshot,
    key: str,
    text: str,
    limit: int,
    rest: str,
    empty: str = NOTHING_WRITTEN,
    ids: tuple[str, ...] | None = None,
    typeset_as: _Typeset | None = None,
    colour: Color | None = None,
) -> None:
    """
    One of the asker's texts, behind the bar, with its bound announced, and under
    it each id in what was shown that the store resolves (``fleet_find
    .draw_glosses``), or each of ``ids`` when the text is a list of them
    (``fleet_find.draw_sources``). ``key`` tells this text's glosses from
    another's.

    With ``typeset_as`` and ``typeset.enabled`` for its pane **in this frame**, the
    text is a document of ``widgets.author_parts`` drawn by
    ``widgets.author_document``, which is the same bar; otherwise ImGui's text
    behind ``widgets.author``, in ``colour`` where one is given, so what the
    library cannot draw is drawn whole. A list of ids is never markdown. The
    glosses read the text as written, and never the escaped source.
    """
    if not text.strip():
        with _own(None if typeset_as is None else typeset_as.pane, empty):
            imgui.text_disabled(empty)
        return
    shown, dropped = clip(text, limit)
    if typeset_as is not None and ids is None and typeset.enabled(typeset_as.pane):
        source = shown
        if typeset_as.markdown is not None:
            source, _ = clip(typeset_as.markdown, limit)
        parts = _parts(typeset_as.pane, typeset_as.decision_id, typeset_as.heading, source)
        if parts:
            views = _VIEWS.setdefault(typeset_as.pane, typeset.ViewCache())
            widgets.author_document(views, (typeset_as.decision_id, typeset_as.heading), parts)
        else:
            board_pane.author(shown, colour)
    else:
        board_pane.author(shown, colour)
    if dropped:
        imgui.text_colored(P.warn.vec4, f"... {dropped:,} more characters not shown here - {rest}")
    if ids is not None:
        fleet_find.draw_sources(snap, ids, key)
    else:
        fleet_find.draw_glosses(snap, shown, key)


def strong_markdown(text: str) -> str:
    """
    ``text`` as markdown set strong, a line at a time: each line with a letter
    or a digit in it inside ``**``, so code spans in it are still code, and
    each other line escaped (``typeset.escape_markdown``), since a line of
    asterisks or dashes wrapped in ``**`` is a rule and not its characters.
    """
    return "\n".join(
        (f"**{line.strip()}**" if any(c.isalnum() for c in line) else typeset.escape_markdown(line))
        for line in text.splitlines()
    )


@dataclass(frozen=True, slots=True)
class Picking:
    """
    Where a decision's option cards are presses: the drafts a press fills, and
    the surface whose second press it arms. Absent, the cards are drawn and
    pressed by nothing.
    """

    state: DecisionState
    surface: Surface


# Said on a greyed option while the answer box holds text, which a press would
# put out of the box.
CLEAR_TO_PICK = "clear the box to pick one"


def picks_held(state: DecisionState, decision_id: DecisionId) -> bool:
    """
    Whether a press on an option is held: the answer box has text in it,
    typed or put there by a press already made, and a press would replace it.
    """
    return bool(state.drafts.get(decision_id))


def pick(state: DecisionState, decision_id: DecisionId, answer: str, surface: Surface) -> None:
    """
    An option pressed: the box is filled with ``answer``, the option's words
    as its asker gave them, and the send waits for its second press
    (``draw_answer_box``), which sends what the box holds. A press never sends.
    """
    state.drafts[decision_id] = answer
    state.arm(decision_id, Act.SEND, surface)


RECOMMENDED = "recommended"
_CARD_PADDING = (10.0, 6.0)
_CARD_ROUNDING = 5.0


def _own(pane: typeset.Pane | None, text: str) -> AbstractContextManager[None]:
    """
    ``_face`` for this module's own words: the proportional face in DETAIL
    alone, whose words are all set in it (``detail._words``). NEEDS YOU's row
    keeps the chrome's face for its own, as the rest of the queue does.
    """
    return _face(pane if pane is typeset.Pane.DETAIL else None, text, typeset.Weight.REGULAR)


@contextmanager
def _face(pane: typeset.Pane | None, text: str, weight: typeset.Weight) -> Iterator[None]:
    """
    ``text`` set in the typeset family's proportional ``weight`` where ``pane``
    is typeset this frame and the face has every character in it; in the
    chrome's face otherwise, since a native line has no fallback
    (``typeset.font``) and a character the face lacks would be drawn as its
    replacement.
    """
    if pane is None or not typeset.enabled(pane):
        yield
        return
    with typeset.font(weight, float(imgui.get_font_size())):
        font = imgui.get_font()
        if all(font.is_glyph_in_font(ord(c)) for c in text if not c.isspace()):
            yield
            return
    yield


def _card(
    key: str,
    number: int,
    label: str | None,
    *,
    recommended: bool,
    pane: typeset.Pane | None,
    body: Callable[[], None],
    press: bool | None = None,
    picked: bool = False,
    held: str | None = None,
) -> bool:
    """
    One option as a card: its number, its label strong, ★ when its asker
    recommends it, and under them ``body`` -- what choosing it changes, or what
    is said of it. Answers whether it was pressed this frame.

    ``press`` None is a card that is no control at all; False a press that is
    greyed, ``held`` its tooltip; True a live one. The press is the card's whole
    face, submitted after what is drawn in it, so a link under it is still the
    link's. ``picked`` is the card whose words the answer box holds, armed:
    drawn in the selection's colour.
    """
    imgui.push_id(key)
    imgui.push_style_color(imgui.Col_.child_bg, P.panel_alt.vec4)
    imgui.push_style_color(imgui.Col_.border, (P.focus if picked else P.border).vec4)
    imgui.push_style_var(imgui.StyleVar_.child_rounding, _CARD_ROUNDING)
    imgui.push_style_var(imgui.StyleVar_.child_border_size, 2.0 if picked else 1.0)
    imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(*_CARD_PADDING))
    flags = (
        int(imgui.ChildFlags_.borders)
        | int(imgui.ChildFlags_.auto_resize_y)
        | int(imgui.ChildFlags_.always_use_window_padding)
    )
    pressed = False
    if imgui.begin_child("##card", imgui.ImVec2(-8.0, 0.0), flags):
        # A child is a window of its own, and starts with no wrap.
        imgui.push_text_wrap_pos(0.0)
        top = imgui.get_cursor_pos()
        with _own(pane, str(number)):
            imgui.text_disabled(str(number))
        beside = True
        if label is not None:
            imgui.same_line()
            shown = board_pane.one_line(label)
            with _face(pane, shown, typeset.Weight.BOLD):
                # The asker's words, behind the bar; the card's wrap position
                # wraps a long label under itself, and the bar spans it.
                room = float(imgui.get_content_region_avail().x)
                beside = float(imgui.calc_text_size(shown).x) < room * 0.6
                board_pane.author_inline(shown, P.text_strong)
        if recommended:
            # Beside a label with room after it, and under a long one: a
            # wrapped label has no end on its first line to sit after.
            if beside:
                imgui.same_line()
            # The star is an icon, in the chrome's face only.
            imgui.text_colored(P.accent.vec4, fa.ICON_FA_STAR)
            imgui.same_line()
            with _own(pane, RECOMMENDED):
                imgui.text_colored(P.accent.vec4, RECOMMENDED)
        body()
        imgui.pop_text_wrap_pos()
        if press is not None:
            bottom = imgui.get_cursor_pos()
            width = max(1.0, float(imgui.get_content_region_avail().x))
            height = max(1.0, float(bottom.y - top.y - imgui.get_style().item_spacing.y))
            imgui.set_cursor_pos(top)
            if not press:
                imgui.begin_disabled()
            # ``press`` and not the click alone: a disabled button is greyed, and
            # the rule must not rest on what a greyed button reports.
            pressed = bool(imgui.invisible_button(f"option {number}", imgui.ImVec2(width, height)))
            pressed = pressed and press
            if not press:
                imgui.end_disabled()
            if press and imgui.is_item_hovered():
                low = imgui.get_window_pos()
                size = imgui.get_window_size()
                imgui.get_window_draw_list().add_rect(
                    low,
                    imgui.ImVec2(low.x + size.x, low.y + size.y),
                    P.accent.u32,
                    _CARD_ROUNDING,
                    2.0,
                )
            elif held is not None and imgui.is_item_hovered(
                imgui.HoveredFlags_.allow_when_disabled
            ):
                imgui.set_tooltip(held)
    imgui.end_child()
    imgui.pop_style_var(3)
    imgui.pop_style_color(2)
    imgui.pop_id()
    return pressed


def _option_cards(
    snap: Snapshot,
    decision: Decision,
    *,
    limit: int,
    rest: str,
    pane: typeset.Pane | None,
    picking: Picking | None,
) -> None:
    """
    The options as cards, ★ on the one its asker recommends
    (``Decision.recommended``), and none picked until one is pressed. With
    ``picking`` each card whose words could be sent (``sendable``) is a press
    that picks it (``pick``), greyed while the box holds text; without, each is
    drawn and is no control.
    """
    held = picking is not None and picks_held(picking.state, decision.id)
    armed = None if picking is None else picking.state.pending(decision.id, picking.surface)
    draft = "" if picking is None else picking.state.drafts.get(decision.id, "")
    for index, option in enumerate(decision.options):
        heading = f"option {index + 1}"

        def consequence(option: DecisionOption = option, heading: str = heading) -> None:
            if option.consequence.strip():
                _authored(
                    snap,
                    f"{decision.id}:{heading}",
                    option.consequence,
                    limit,
                    rest,
                    typeset_as=None if pane is None else _Typeset(pane, decision.id, heading),
                )

        press = None if picking is None else (sendable(option.choice) and not held)
        if _card(
            f"option:{index}",
            index + 1,
            option.choice,
            recommended=decision.recommended == index,
            pane=pane,
            body=consequence,
            press=press,
            picked=armed is Act.SEND and draft == option.choice,
            held=CLEAR_TO_PICK if held else None,
        ):
            assert picking is not None
            pick(picking.state, decision.id, option.choice, picking.surface)


def _question(
    snap: Snapshot,
    decision: Decision,
    part: Section,
    limit: int,
    rest: str,
    pane: typeset.Pane | None,
) -> None:
    """The question, first and strong, behind the bar: the line everything under it is read for."""
    _authored(
        snap,
        f"{decision.id}:{part.heading}",
        part.text,
        limit,
        rest,
        part.empty,
        typeset_as=(
            None
            if pane is None
            else _Typeset(pane, decision.id, part.heading, strong_markdown(part.text))
        ),
        colour=P.text_strong,
    )


def draw_body(
    snap: Snapshot,
    owed: DecisionOwed,
    *,
    limit: int,
    rest: str,
    pane: typeset.Pane | None = None,
    picking: Picking | None = None,
) -> None:
    """
    Everything the asker wrote and the facts, in ``reading``'s order: the
    question, the options as cards, what happens unanswered, what is going on
    under a triangle that starts open, and the facts. Draws no control but the
    cards, and those only with ``picking``.

    ``rest`` finishes the line that says a text was cut: where the whole of it
    is, from wherever this is being drawn. ``pane`` is the pane whose switch
    decides whether the asker's texts are typeset (``typeset.enabled``); none draws
    them all as ImGui's text.
    """
    decision = owed.decision
    imgui.push_id(f"decision-body:{decision.id}")
    for item in reading(snap, owed):
        if isinstance(item, Line):
            _line(item, pane)
            continue
        imgui.spacing()
        if item.slot is Slot.QUESTION:
            _question(snap, decision, item, limit, rest, pane)
        elif item.slot is Slot.OPTIONS and decision.options:
            _option_cards(snap, decision, limit=limit, rest=rest, pane=pane, picking=picking)
        elif item.slot is Slot.GOING_ON:
            # Open until the operator shuts it, and shut for that decision only.
            imgui.set_next_item_open(True, imgui.Cond_.once)
            with _own(pane, item.heading):
                opened = imgui.tree_node_ex(
                    f"{item.heading}###going-on", int(imgui.TreeNodeFlags_.span_avail_width)
                )
            if opened:
                _section(snap, decision, item, limit=limit, rest=rest, pane=pane, heading=False)
                imgui.tree_pop()
        else:
            _section(snap, decision, item, limit=limit, rest=rest, pane=pane)
    imgui.pop_id()


def _section(
    snap: Snapshot,
    decision: Decision,
    part: Section,
    *,
    limit: int,
    rest: str,
    pane: typeset.Pane | None = None,
    heading: bool = True,
) -> None:
    """
    One of the asker's texts under its heading; the recommendation behind a
    rule, which is what keeps it from reading as the evidence's last paragraph.
    """
    if part.slot is Slot.RECOMMENDATION:
        imgui.separator()
    if heading:
        with _own(pane, part.heading):
            imgui.text_colored(P.text_dim.vec4, part.heading)
    key = f"{decision.id}:sources" if part.ids is not None else f"{decision.id}:{part.heading}"
    _authored(
        snap,
        key,
        part.text,
        limit,
        rest,
        part.empty,
        part.ids,
        None if pane is None else _Typeset(pane, decision.id, part.heading, part.markdown),
    )
    if part.note is not None:
        with _own(pane, part.note):
            imgui.text_disabled(part.note)


def _sections(
    snap: Snapshot,
    decision: Decision,
    parts: tuple[Section, ...],
    *,
    limit: int,
    rest: str,
    pane: typeset.Pane | None = None,
) -> None:
    """Each of the asker's texts under its heading, the recommendation behind a rule."""
    for part in parts:
        imgui.spacing()
        _section(snap, decision, part, limit=limit, rest=rest, pane=pane)


def draw_row(
    snap: Snapshot,
    state: DecisionState,
    bridge: Bridge,
    owed: DecisionOwed,
    *,
    wrap: bool = True,
    answer: bool = True,
) -> None:
    """
    The expanded inbox row: the body in a box that scrolls, its option cards
    the row's presses, and the answer box under it. ``answer`` False leaves the
    box out, for a pane that draws it apart, after this in the same frame
    (``draw_answer_box``): a press on a card arms the send that box shows.
    """
    line_h = imgui.get_text_line_height_with_spacing()
    # Sideways scrolling is the box's own: a fenced block or a table wider than the
    # row makes the library's document reach past it (``typeset``'s package
    # docstring), and the box is what it scrolls inside.
    if imgui.begin_child(
        "##body",
        imgui.ImVec2(-8.0, _ROW_BODY_LINES * line_h),
        imgui.ChildFlags_.borders,
        imgui.WindowFlags_.horizontal_scrollbar,
    ):
        imgui.push_text_wrap_pos(0.0)
        draw_body(
            snap,
            owed,
            limit=ROW_CHARS,
            rest="DETAIL shows more of it",
            pane=typeset.Pane.INBOX,
            picking=Picking(state, Surface.ROW),
        )
        imgui.pop_text_wrap_pos()
    imgui.end_child()
    if answer:
        imgui.spacing()
        draw_answer_box(snap, state, bridge, owed, wrap=wrap)


# The ink of each line of a held raise (``gate.rows.DecisionLine``): the asker's
# words in the body ink, this tool's headings and notes apart from them, and what
# the bus will refuse in the warning colour.
DECISION_INK = {"heading": "text_dim", "said": "text", "note": "accent", "refused": "warn"}


def held_band(asker: str) -> str:
    """What heads a held raise: whose it is, and that it is not yet a question."""
    return f"held at the gate: {asker} wants to ask you this"


def held_asker(snap: Snapshot | None, node: NodeId) -> str:
    """What to call the agent whose raise is held, on one line; "an agent" with no store."""
    if snap is None:
        return "an agent"
    return board_pane.one_line(role_name(snap, node, node[0]))


def _band(text: str, colour: Color, pane: typeset.Pane | None) -> None:
    """A line on the panel's ground with a rule of ``colour`` down its left, in ``colour``."""
    pad = imgui.get_style().frame_padding
    across, down = float(pad.x), float(pad.y)
    low = imgui.get_cursor_screen_pos()
    width = float(imgui.get_content_region_avail().x)
    high = imgui.ImVec2(low.x + width, low.y + imgui.get_text_line_height() + 2.0 * down)
    draw = imgui.get_window_draw_list()
    draw.add_rect_filled(low, high, P.panel_alt.u32, 4.0)
    draw.add_rect_filled(low, imgui.ImVec2(low.x + 3.0, high.y), colour.u32)
    imgui.set_cursor_screen_pos(imgui.ImVec2(low.x + 3.0 + across, low.y + down))
    with _own(pane, text):
        shown = widgets.ellipsis(text, width - 3.0 - 2.0 * across)
        imgui.text_colored(colour.vec4, shown)
    if shown != text and imgui.is_item_hovered():
        imgui.set_tooltip(text)
    imgui.set_cursor_screen_pos(imgui.ImVec2(low.x, high.y))
    imgui.dummy(imgui.ImVec2(0.0, imgui.get_style().item_spacing.y))


def _held_lines(
    lines: Sequence[DecisionLine],
    pane: typeset.Pane | None,
    *,
    said: Color | None = None,
    top: int = 0,
) -> None:
    """
    Lines of a held raise, each in its ink (``DECISION_INK``) at its depth less
    ``top``; a heading shallower than ``top`` is the group's, which the layout
    has said in its own way, and is not drawn again. The asker's words are
    behind the bar, in ``said`` where one is given, and as written: in DETAIL
    in the proportional face where it has every character, never as markdown.
    """
    for line in lines:
        if line.kind == "heading" and line.depth < top:
            continue
        # indent(0.0) is ImGui's default step, not none.
        step = 12.0 * max(0, line.depth - top)
        if step:
            imgui.indent(step)
        with _own(pane, line.text):
            if line.kind == "said":
                board_pane.author(line.text, said)
            else:
                imgui.text_colored(getattr(P, DECISION_INK[line.kind]).vec4, line.text)
        if step:
            imgui.unindent(step)


def draw_held(
    held: HeldDecision, asker: str, colour: Color, *, pane: typeset.Pane | None = None
) -> None:
    """
    A held ``raise_decision`` drawn as the decision it would be (``draw_body``'s
    order), under a band naming its asker in ``colour``: the question, the
    options as cards that are no control -- ★ on the one ``recommended`` names
    -- what happens unanswered, what is going on, then the facts.

    A preview of what the operator would be asked, read from the call's
    arguments before the bus has read them: every line the gate says of the
    call is here (``gate.rows.held_decision``), each in its ink, what the bus
    will refuse among them. Drawn as ImGui's text under either renderer, as
    the rest of an approval is.
    """
    _band(held_band(asker), colour, pane)
    imgui.push_text_wrap_pos(0.0)
    with _face(pane, "".join(line.text for line in held.question), typeset.Weight.BOLD):
        _held_lines(held.question, None, said=P.text_strong, top=1)
    _held_lines(held.options, pane, top=1)
    for index, option in enumerate(held.offered):

        def said(lines: tuple[DecisionLine, ...] = option.lines) -> None:
            # A card is its option's structure, so none of its lines is indented.
            _held_lines(lines, pane, top=3)

        imgui.spacing()
        _card(
            f"held-option:{index}",
            index + 1,
            option.label,
            recommended=held.recommended == index,
            pane=pane,
            body=said,
        )
    if held.if_unanswered:
        imgui.spacing()
        with _own(pane, UNANSWERED):
            imgui.text_colored(P.text_dim.vec4, UNANSWERED)
        _held_lines(held.if_unanswered, pane, top=1)
    imgui.spacing()
    imgui.set_next_item_open(True, imgui.Cond_.once)
    with _own(pane, GOING_ON):
        opened = imgui.tree_node_ex(
            f"{GOING_ON}###held-going-on", int(imgui.TreeNodeFlags_.span_avail_width)
        )
    if opened:
        _held_lines(held.going_on, pane, top=1)
        imgui.tree_pop()
    _held_lines(held.facts, pane)
    imgui.pop_text_wrap_pos()


def draw_answer_box(
    snap: Snapshot,
    state: DecisionState,
    bridge: Bridge,
    owed: DecisionOwed,
    *,
    wrap: bool = True,
    surface: Surface = Surface.ROW,
) -> None:
    """
    The draft, and the two presses that end the decision.

    The box holds the draft and the draft is stored from it every frame. While an
    act waits for its second press the box is read-only and its value is not
    stored back, so what is sent is what was on screen when the first press was
    made.
    """
    decision = owed.decision
    role = asker_role(snap, decision)
    pending = state.pending(decision.id, surface)
    draft = state.drafts.get(decision.id, "")

    imgui.push_id(f"decision:{decision.id}")
    flags = int(imgui.InputTextFlags_.allow_tab_input)
    if pending is not None:
        flags |= int(imgui.InputTextFlags_.read_only)
    _, typed = multiline_input(
        "##answer", draft, imgui.ImVec2(-8.0, _ANSWER_BOX_HEIGHT), wrap=wrap, flags=flags
    )
    # Escape in a text box puts back what it held when the caret entered it, and
    # hands that back as this frame's value. Storing it would be Escape deleting
    # the draft, so that one frame's value is not kept.
    if pending is None and not imgui.is_key_pressed(imgui.Key.escape):
        draft = typed
        state.drafts[decision.id] = draft

    imgui.push_text_wrap_pos(0.0)
    if pending is None:
        ready = sendable(draft)
        if not ready:
            imgui.begin_disabled()
        # ``ready`` and not the click alone: a disabled button is greyed, and the
        # rule must not rest on what a greyed button reports.
        if imgui.button(SEND) and ready:
            state.arm(decision.id, Act.SEND, surface)
        if not ready:
            imgui.end_disabled()
        widgets.flow(widgets.button_width(DISMISS))
        if imgui.button(DISMISS):
            state.arm(decision.id, Act.DISMISS, surface)
        # Nothing said under a sendable draft: that an answer is final is said once,
        # at the second press. Under one that is not, why send is greyed. A line
        # either way, the one the second press's text takes, so arming moves nothing.
        if not ready and draft.strip():
            imgui.text_colored(P.warn.vec4, too_long_hint(draft))
        elif not ready:
            imgui.text_disabled(OPTIONS_HINT if decision.options else EMPTY_HINT)
        else:
            imgui.dummy(imgui.ImVec2(0.0, imgui.get_text_line_height()))
    else:
        # Above the buttons and not beside them: the second press's button is
        # never where the first press's was, so a double click is one press.
        # One line, whatever is said: the whole of it is the tooltip.
        said = confirm_lines(pending, role, owed.asker, decision.asker)
        warn = any(line.warn for line in said)
        imgui.text_colored(
            (P.warn if warn else P.text).vec4,
            widgets.ellipsis(
                " ".join(line.text for line in said), imgui.get_content_region_avail().x
            ),
        )
        if imgui.is_item_hovered():
            imgui.set_tooltip("\n".join(line.text for line in said))
        if imgui.button(CONFIRM[pending]):
            # node_id stays None on both: that is what marks them as the
            # operator's, and the store applies neither from anybody else.
            if pending is Act.SEND:
                bridge.emit(DecisionAnswered(decision_id=decision.id, answer=draft))
            else:
                bridge.emit(DecisionDismissed(decision_id=decision.id))
            state.disarm(surface)
        widgets.flow(widgets.button_width(BACK))
        if imgui.button(BACK):
            state.disarm(surface)
    imgui.pop_text_wrap_pos()
    imgui.pop_id()


def answer_box_height() -> float:
    """
    How far ``draw_answer_box`` moves the cursor down in the current font and
    style, armed or not: the box, the line of presses, and the one line under
    them that a second press's words take, each with the spacing after it.
    """
    style = imgui.get_style()
    return (
        _ANSWER_BOX_HEIGHT
        + float(imgui.get_frame_height())
        + float(imgui.get_text_line_height())
        + 3.0 * float(style.item_spacing.y)
    )


def draw_detail(
    snap: Snapshot,
    state: DecisionState | None,
    owed: DecisionOwed,
    *,
    acts: bool = False,
) -> None:
    """
    DETAIL's body for the decision under the cursor: all of it, and no control.

    ``acts`` is DETAIL being the place to act, the queue not being on screen:
    its option cards are then presses (``Picking``), DETAIL draws the row's
    own answer box (``draw_answer_box``) at its foot, and nothing is said here
    in its place. Otherwise the line that sends
    the operator to the row, under the draft the row holds. Whole either way:
    ``DETAIL_CHARS`` is more than any text of a decision may be
    (``MAX_DECISION_TEXT_CHARS``), so nothing is answered from DETAIL that was
    not drawn.
    """
    acting = acts and state is not None
    draw_body(
        snap,
        owed,
        limit=DETAIL_CHARS,
        rest="copy puts the whole on the clipboard",
        pane=typeset.Pane.DETAIL,
        picking=Picking(state, Surface.ROW) if acting and state is not None else None,
    )
    if acting:
        return
    imgui.spacing()
    imgui.separator()
    draft = "" if state is None else state.drafts.get(owed.decision.id, "")
    if draft:
        with _own(typeset.Pane.DETAIL, draft_line(draft)):
            imgui.text_colored(P.text.vec4, draft_line(draft))
    with _own(typeset.Pane.DETAIL, ANSWER_FROM_ROW):
        imgui.text_disabled(ANSWER_FROM_ROW)


def draw_closed(snap: Snapshot, state: DecisionState | None, session_id: str, now: float) -> None:
    """
    The session's closed decisions, behind a triangle that starts closed. Draws
    nothing for a session with none.

    This is where an answered decision is read after its row has left the queue:
    the question, the answer as it was sent, and whether its asker has read it.

    A decision the operator chose elsewhere -- a source's link, a gloss -- is
    revealed here once (``fleet_find.to_reveal``): the list and its own
    "everything its asker wrote" are opened and it is scrolled to. One older
    than the ``_MAX_CLOSED`` the list draws is drawn after them. Only when it is
    one of this session's; otherwise it is left to ``open_pane.draw_history``,
    which settles a reveal its lists did not draw.
    """
    ended = closed(snap, session_id)
    if not ended:
        return
    asked = fleet_find.to_reveal(Kind.DECISION)
    shown, dropped = board_pane.bound_rows(ended, _MAX_CLOSED, keep=lambda d: d.id == asked)
    reveal = asked if any(d.id == asked for d in shown) else None
    imgui.spacing()
    # Outside the triangle, which starts shut: an answer its asker has not read
    # is the one fact about a closed decision that is still the operator's to act on.
    for line in unread_lines(snap, session_id):
        _line(line)
    label = f"{closed_heading(len(ended))}###closed-decisions"
    if reveal is not None:
        imgui.set_next_item_open(True)
    if not imgui.tree_node_ex(label, int(imgui.TreeNodeFlags_.span_avail_width)):
        return
    imgui.push_text_wrap_pos(0.0)
    if widgets.small_button(copy_all(len(ended))):
        # Every one, the ones past the bound below included: the bound is on what
        # a frame draws, and the clipboard has no frame.
        whole: list[str] = []
        for decision in ended:
            whole += [*closed_text(snap, decision, now), "", "----", ""]
        imgui.set_clipboard_text("\n".join(whole))
    for decision in shown:
        role = asker_role(snap, decision)
        imgui.push_id(f"closed:{decision.id}")
        imgui.spacing()
        imgui.text_colored(P.text_strong.vec4, closed_label(decision, role, now))
        delivery = delivery_label(decision, role, now)
        if delivery is not None:
            _line(delivery)
        if widgets.small_button(COPY):
            imgui.set_clipboard_text("\n".join(closed_text(snap, decision, now)))
        if decision.id == reveal:
            imgui.set_scroll_here_y(0.0)
            fleet_find.revealed()
        parts = sections(snap, decision)
        question = parts[_QUESTION_AT]
        imgui.text_colored(P.text_dim.vec4, question.heading)
        _authored(
            snap,
            f"closed:{decision.id}",
            decision.question,
            ROW_CHARS,
            "copy puts the whole on the clipboard",
        )
        answer = decision.answer
        if answer is not None:
            imgui.text_colored(P.text_dim.vec4, YOUR_ANSWER)
            if answer:
                # Behind the bar as well: it is the operator's and not an agent's,
                # and it is still not a line of this pane's.
                board_pane.author(answer)
            else:
                imgui.text_disabled(EMPTY_ANSWER)
        _unsent(state, decision)
        # The rest of what the open decision showed, one press away so the list
        # stays a list: the question and the answer are what it is scanned for.
        if decision.id == reveal:
            imgui.set_next_item_open(True)
        if imgui.tree_node_ex(EVERYTHING_ASKED, int(imgui.TreeNodeFlags_.span_avail_width)):
            for fact in standing_facts(decision, role):
                _line(fact)
            _sections(
                snap,
                decision,
                parts[:_QUESTION_AT] + parts[_QUESTION_AT + 1 :],
                limit=ROW_CHARS,
                rest="copy puts the whole on the clipboard",
            )
            imgui.tree_pop()
        imgui.pop_id()
    if dropped:
        imgui.text_colored(
            P.text_dim.vec4,
            f"... {dropped} earlier closed decision(s) not shown"
            f" - {copy_all(len(ended))} has them",
        )
    imgui.pop_text_wrap_pos()
    imgui.tree_pop()


def _unsent(state: DecisionState | None, decision: Decision) -> None:
    """A draft that outlived its decision, and the way to let go of it."""
    if state is None or not isinstance(decision.outcome, Withdrawn):
        return
    draft = state.drafts.get(decision.id, "")
    if not draft:
        return
    imgui.text_colored(P.warn.vec4, WITHDRAWN_DRAFT)
    board_pane.author(draft)
    if widgets.small_button("copy draft"):
        imgui.set_clipboard_text(draft)
    imgui.same_line()
    if widgets.small_button("discard draft"):
        del state.drafts[decision.id]
