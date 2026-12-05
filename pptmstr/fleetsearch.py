"""
Fleet search: which session, and which item in it, holds the words the operator
remembers. ``planning/2026-11-20-fleet-search.md``, R1, R2 and R4.

**It answers "which session was doing X", and nothing else** (R1). A hit names a
root session and, when the words were found inside one, the task, note, decision,
command or link. It does not rank sessions by importance, summarise, or say where
the work stands: that answer needs fresh reads of state the store does not hold, and
it is a coordinator's job, not a projection's.

**What it reads is what a pane draws** (R2), source by source:

=====================  ==================================================  ==================
Source                 Fields searched                                     Drawn by
=====================  ==================================================  ==================
the card               ``card_title``; the project name; a recalled        rail; resume form
                       card's ``Recalled.last_message``
a task                 id, title, detail, property, result, not_run, and   board pane
                       the subject and body of every note on it
a note                 subject and body of a team concern on no task of    board pane
                       the board (``board.rows.board_concerns``)
a decision             id, question, evidence, recommendation,             decision view
                       if_unanswered
a command              id, the asked text, reason, expects                 command view
a link                 name, charter, and the subject and body of every    DETAIL's thread
                       message sent over it
=====================  ==================================================  ==================

Tasks and notes go through ``board.rows`` -- ``Task.belongs_to`` and
``board_concerns`` -- which are the scope the board pane draws, so the two cannot
disagree about whose board a row is on. Team concerns are drawn by the board
pane's concerns section; the record left that unchecked.

**Sessions are the fleet's cards** (``Snapshot.fleet_roots``, which
``ui.projects.roots`` reads too), so a session taken off the fleet is not searched
even though its records are still in the store.

**No sub-agent is named in a hit.** A hit's node is always a root, and a task held,
a decision raised or a command asked by a sub-agent is named by the item. That is
what keeps a sub-agent the fleet view hides (``fleet_view.fold``) out of the answer
without this module knowing the hide setting.

**A recalled card's board is not in the store, so it is not searched, and the
answer says so** (``Found.unloaded``). ``intents.SessionRecalled`` carries no board,
and the one emitter of ``BoardRestored`` is ``app._open_board_log``, which runs when
the pool takes a session -- a launch or a resume. A card that ran in this process
and was then closed keeps its board in the store and is searched like a live one.
The test pins both halves. The "board not loaded" state is computed from what the
store holds, not assumed from ``recalled``, so a future path that brings a closed
card's board in makes it searchable without a change here.

**The project name is read without the disk.** ``projects.project_key`` resolves
``cwd`` through the filesystem; this reads ``AgentRecord.session_base``, which is
that resolution frozen at launch, and falls back to ``cwd`` on a record that has
none. The test pins the two to agree.

**Matching and ranking** (R4). Every word of the query, case-folded, must be a
substring of some field of one hit; a word may not straddle two fields. A hit is
ranked by the best field any word matched in -- card title, then task title, then
everything else -- then by its session's recency, most recent first, then by the
order the pane lists it in. Recency is each record's own clock: a live record's
``state_since`` against the monotonic ``now``, a recalled one's
``Recalled.last_active`` against the wall clock ``wall``, as ``Recalled``'s
docstring requires; a recalled card whose file gave no time sorts last.

**A decision or command hit opens its row when it has one** (``queue_row``,
R7 of ``planning/2026-11-30-decisions-reach-the-operator.md``). An open decision
and an asked or running command are rows of the queue, and choosing the hit puts
the cursor on that row rather than on its session's oldest. One that has ended
has left the queue and is read in its session's history; the hit names no row.

**Bounded, and the cut is counted.** At most ``PER_SESSION`` hits of one session and
``TOTAL`` in all; what each bound left out is in ``Found``, so "N more" can be said.

Pure: reads the snapshot and its arguments, writes nothing, imports no imgui.
"""

from __future__ import annotations

import enum
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .board.rows import board_concerns
from .model import (
    AgentRecord,
    CommandOwed,
    DecisionOwed,
    NodeId,
    Obligation,
    Snapshot,
    card_title,
    project_name,
)

# ``card_title`` and ``project_name`` are model's, re-exported: ``ui.fleet_find``
# names a hit's card the way this module searched it, so it reads both from here.
__all__ = [
    "PER_SESSION",
    "TOTAL",
    "card_title",
    "project_name",
    "Field",
    "Found",
    "Hit",
    "Kind",
    "matches",
    "queue_row",
    "search",
    "words_of",
]

PER_SESSION = 5
TOTAL = 40


class Kind(enum.Enum):
    """What a hit names inside its session, or ``SESSION`` for the card itself."""

    SESSION = "session"
    TASK = "task"
    NOTE = "note"
    DECISION = "decision"
    COMMAND = "command"
    LINK = "link"


class Field(enum.IntEnum):
    """The rank of the best field a hit matched in; lower ranks first."""

    CARD_TITLE = 0
    TASK_TITLE = 1
    TEXT = 2


@dataclass(frozen=True, slots=True)
class Hit:
    """
    One place the query was found.

    ``session`` is always a root on the fleet. ``item`` is the id of the task,
    note, decision, command or link, and None for ``Kind.SESSION``. ``label`` is
    what the item is titled by where it is drawn: the card title, the task title,
    the note's subject, the decision's question, the asked command, the link's
    name. It is store text, unescaped: draw it through a helper that takes any
    ``str``.

    ``message`` is, on a ``Kind.LINK`` hit, the one message of the thread it
    names (``label`` is then that message's subject): the thread is opened at
    it. None everywhere else, and on a hit that names the whole thread, which
    is every hit ``search`` makes.
    """

    session: NodeId
    kind: Kind
    item: str | None
    label: str
    field: Field
    message: str | None = None


@dataclass(frozen=True, slots=True)
class Found:
    """
    The answer to one query.

    ``more`` is, per session id, how many of its hits ``PER_SESSION`` left out;
    ``more_total`` how many more ``TOTAL`` left out after that. ``unloaded`` is
    every root whose card was recalled from its file and whose board is not in the
    store, in fleet order: those boards were not searched, matched or not.
    """

    hits: tuple[Hit, ...]
    more: Mapping[str, int]
    more_total: int
    unloaded: tuple[NodeId, ...]


_NOTHING = Found((), MappingProxyType({}), 0, ())


def words_of(query: str) -> tuple[str, ...]:
    """The query's words, case-folded, in the order typed."""
    return tuple(w.casefold() for w in query.split())


def matches(query: str, *texts: str) -> bool:
    """
    Whether every word of ``query`` is in one of ``texts``, case-folded.

    An empty query matches everything: a filter with nothing typed hides nothing.
    """
    folded = [t.casefold() for t in texts]
    return all(any(w in t for t in folded) for w in words_of(query))


def search(snap: Snapshot, query: str, now: float, wall: float) -> Found:
    """
    Every hit for ``query`` across the fleet, ranked and bounded.

    ``now`` is the monotonic clock the store stamps with; ``wall`` is wall-clock
    seconds, for a recalled card's times. An empty query finds nothing.
    """
    words = words_of(query)
    if not words:
        return _NOTHING

    ranked: list[tuple[Field, float, int, Hit]] = []
    unloaded: list[NodeId] = []
    position = 0
    for root in snap.fleet_roots():
        rec = snap.nodes[root]
        sid = root[0]
        age = _age(rec, now, wall)
        loaded = _board_held(snap, sid)
        if rec.recalled is not None and not loaded:
            unloaded.append(root)
        for kind, item, label, fields in _sources(snap, rec):
            best = _best(words, fields)
            if best is None:
                continue
            ranked.append((best, age, position, Hit(root, kind, item, label, best)))
            position += 1

    ranked.sort(key=lambda r: (r[0], r[1], r[2]))

    per: dict[str, int] = {}
    more: dict[str, int] = {}
    kept: list[Hit] = []
    for *_, hit in ranked:
        sid = hit.session[0]
        if per.get(sid, 0) >= PER_SESSION:
            more[sid] = more.get(sid, 0) + 1
            continue
        per[sid] = per.get(sid, 0) + 1
        kept.append(hit)

    return Found(
        hits=tuple(kept[:TOTAL]),
        more=MappingProxyType(more),
        more_total=max(0, len(kept) - TOTAL),
        unloaded=tuple(unloaded),
    )


def queue_row(snap: Snapshot, hit: Hit) -> Obligation | None:
    """
    The row of the queue ``hit`` names: the open decision or the asked or
    running command whose id is its item. None for every other kind, and for a
    decision or command that has left the queue.
    """
    for owed in snap.needs_you:
        if hit.kind is Kind.DECISION and isinstance(owed, DecisionOwed):
            if owed.decision.id == hit.item:
                return owed
        elif hit.kind is Kind.COMMAND and isinstance(owed, CommandOwed):
            if owed.command.id == hit.item:
                return owed
    return None


def _age(rec: AgentRecord, now: float, wall: float) -> float:
    """
    Seconds since the session last moved, each on its own clock; ``inf`` when a
    recalled card's file gave no time, so it sorts after every one that did.
    """
    if rec.recalled is not None:
        last = rec.recalled.last_active
        return math.inf if last is None else max(0.0, wall - last)
    return max(0.0, now - rec.state_since)


def _board_held(snap: Snapshot, session_id: str) -> bool:
    """Whether anything of ``session_id``'s board is in the store."""
    return any(t.belongs_to(session_id) for t in snap.tasks.values()) or bool(
        board_concerns(snap, session_id)
    )


_Fields = tuple[tuple[Field, str], ...]


def _best(words: tuple[str, ...], fields: _Fields) -> Field | None:
    """
    The best-ranked field any word was found in, when every word was found in some
    field; None otherwise.
    """
    folded = [(f, text.casefold()) for f, text in fields if text]
    best: Field | None = None
    for word in words:
        found = [f for f, text in folded if word in text]
        if not found:
            return None
        lowest = min(found)
        best = lowest if best is None else min(best, lowest)
    return best


def _sources(snap: Snapshot, rec: AgentRecord) -> Iterable[tuple[Kind, str | None, str, _Fields]]:
    """Every searchable item of one root's session, in the order its panes list them."""
    sid = rec.node_id[0]
    title = card_title(rec)
    card: list[tuple[Field, str]] = [(Field.CARD_TITLE, title), (Field.TEXT, project_name(rec))]
    if rec.recalled is not None and rec.recalled.last_message:
        card.append((Field.TEXT, rec.recalled.last_message))
    yield Kind.SESSION, None, title, tuple(card)

    concerns = board_concerns(snap, sid)
    notes_on: dict[str, list[tuple[Field, str]]] = {}
    loose = []
    for c in concerns:
        if c.task_id is not None and not c.task_missing:
            notes_on.setdefault(c.task_id, []).extend(
                ((Field.TEXT, c.subject), (Field.TEXT, c.body))
            )
        else:
            loose.append(c)

    tasks = sorted(
        (t for t in snap.tasks.values() if t.belongs_to(sid)), key=lambda t: t.declared_at
    )
    for t in tasks:
        fields: list[tuple[Field, str]] = [
            (Field.TASK_TITLE, t.title),
            (Field.TEXT, t.id),
            (Field.TEXT, t.detail),
            (Field.TEXT, t.property),
            (Field.TEXT, t.result),
            (Field.TEXT, t.not_run or ""),
        ]
        fields.extend(notes_on.get(t.id, ()))
        yield Kind.TASK, t.id, t.title, tuple(fields)

    for c in loose:
        yield Kind.NOTE, c.id, c.subject, ((Field.TEXT, c.subject), (Field.TEXT, c.body))

    decisions = sorted(
        (d for d in snap.decisions.values() if d.asker[0] == sid), key=lambda d: d.raised_at
    )
    for d in decisions:
        yield Kind.DECISION, d.id, d.question, (
            (Field.TEXT, d.id),
            (Field.TEXT, d.question),
            (Field.TEXT, d.body),
            (Field.TEXT, d.evidence),
            (Field.TEXT, d.recommendation),
            (Field.TEXT, d.if_unanswered),
        )

    commands = sorted(
        (c for c in snap.commands.values() if c.asker[0] == sid), key=lambda c: c.asked_at
    )
    for cmd in commands:
        yield Kind.COMMAND, cmd.id, cmd.asked, (
            (Field.TEXT, cmd.id),
            (Field.TEXT, cmd.asked),
            (Field.TEXT, cmd.reason),
            (Field.TEXT, cmd.expects),
        )

    links = sorted(
        (ch for ch in snap.channels.values() if sid in ch.members), key=lambda ch: ch.created_at
    )
    for link in links:
        mail: list[tuple[Field, str]] = [(Field.TEXT, link.name), (Field.TEXT, link.charter)]
        for message in snap.concerns.values():
            if message.is_peer and message.link == link.id:
                mail.extend(((Field.TEXT, message.subject), (Field.TEXT, message.body)))
        yield Kind.LINK, link.id, link.name, tuple(mail)
