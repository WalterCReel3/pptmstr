"""
Which ids in a text name something the store holds, and what each names: the
projection the operator's panes gloss ids with
(``planning/2026-11-30-decisions-reach-the-operator.md``, A.3, R6, and O3).

**For the operator's eyes only.** A gloss is drawn and never stored, sent or
written: nothing here goes into a tool reply, a prompt, a record or a log, and
only ``pptmstr/ui`` imports this module (``tests/test_idgloss.py`` holds that). A
title stored beside an id would be a second copy of text that changes -- a task's
title is replaced with its specification -- and an agent shown one would learn a
title it may not read (the channel record's Decided 12).

**The text is never altered.** ``spans`` cuts it into plain runs and glossed ids,
and the pieces put back together are the text character for character. What a
gloss says is drawn by the pane apart from the author's words.

**What counts as an id (O3, decided in this build).** A token is a run of ASCII
letters, digits, ``_`` and ``-`` that starts and ends on a letter or digit, with
no letter, digit, ``_``, ``-``, ``.``, ``/``, ``\\`` or ``@`` straight before it,
and none of ``_``, ``-``, a letter or a digit straight after it, nor a ``.``,
``/`` or ``@`` that a letter or digit follows. So a path (``tests/sf-a5.py``),
an address and a longer token (``sf-a5c``) are not read as the id inside them,
while one that ends a sentence or sits in brackets or backticks is. A token is
looked up only when it holds a letter and a hyphen or a digit: every id
pptmstr mints does (``ids.FORMS``), and the board's task ids that do not were,
when the store's ids were listed for this rule, two of 469 (``gate`` and
``idgloss``). Without it, a task named like a word would gloss every use of the
word. A date holds no letter, and a label inside a record (``M1``, ``A4``)
differs in case from any task id like it; matching is exact.

**What it resolves.** A token is looked up as a decision, a command, a concern and
a task, each by its exact key. A concern is a team note (``Kind.NOTE``) or a
message between leads (``Kind.LINK``, carrying its link's id, which is what
fleet search names a thread by). **Exactly one record must answer**: a token two
records answer to -- an agent naming its task with an id the store minted for
something else -- is left as written, as is one nothing answers to. Every map
is keyed by id and the task map is fleet-wide, so there is no other way for one
token to be ambiguous.

**A gloss is a fleet-search hit**, so a click on one goes where a hit goes
(``ui.fleet_find.choose``). A hit names a card, so a record whose session has none
-- off the fleet, or gone -- is left as written. A sub-agent's record is named by
its session's root, as fleet search names it.

**Planning-record names are not resolved.** The store holds no record of them and
a title read from disk is IO on the frame path; the record names this half of
R6's ask as openable only, and that is a pane's to do, not this projection's.

Reads the snapshot and its arguments and nothing else; no clock, no IO, and no
drawing library.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .fleetsearch import Field, Hit, Kind
from .model import NodeId, Snapshot

__all__ = ["Glossed", "Plain", "Span", "glossed", "resolve", "spans"]


@dataclass(frozen=True, slots=True)
class Plain:
    """Text that names nothing, exactly as written."""

    text: str


@dataclass(frozen=True, slots=True)
class Glossed:
    """
    An id as written (``text``), the hit it resolves to, and what kind of record
    it is in a word the pane can say (``what``). ``hit.label`` is store text,
    unescaped: draw it through a helper that takes any ``str``.
    """

    text: str
    hit: Hit
    what: str


Span = Plain | Glossed

# ``[0-9A-Za-z]`` and not ``\w``: an id is ASCII, and ``\w`` in a ``str`` pattern
# is every Unicode letter. The look-behind and look-ahead do use ``\w``, so a
# token joined to a letter of any script is not read as standing alone.
_TOKEN = re.compile(
    r"(?<![\w./\\@-])" r"[0-9A-Za-z](?:[0-9A-Za-z_-]*[0-9A-Za-z])?" r"(?![\w-])(?![./@][0-9A-Za-z])"
)
_LETTER = re.compile(r"[A-Za-z]")
_HYPHEN_OR_DIGIT = re.compile(r"[-0-9]")


def _looked_up(token: str) -> bool:
    """O3: a token is looked up only when it holds a letter and a hyphen or a digit."""
    return _LETTER.search(token) is not None and _HYPHEN_OR_DIGIT.search(token) is not None


def _root(node: NodeId) -> NodeId:
    return (node[0], None)


def resolve(snap: Snapshot, token: str, cards: frozenset[NodeId]) -> Glossed | None:
    """
    What ``token`` names, when exactly one record answers to it and its session
    is one of ``cards`` (``Snapshot.fleet_roots``); None otherwise.
    """
    found: list[tuple[NodeId, Kind, str, str, str]] = []
    decision = snap.decisions.get(token)
    if decision is not None:
        found.append((decision.asker, Kind.DECISION, token, decision.question, "decision"))
    command = snap.commands.get(token)
    if command is not None:
        found.append((command.asker, Kind.COMMAND, token, command.asked, "command"))
    concern = snap.concerns.get(token)
    if concern is not None:
        if concern.link is not None:
            found.append((concern.sender, Kind.LINK, concern.link, concern.subject, "message"))
        else:
            found.append((concern.sender, Kind.NOTE, token, concern.subject, "note"))
    task = snap.tasks.get(token)
    if task is not None and task.declared_by is not None:
        found.append((task.declared_by, Kind.TASK, token, task.title, "task"))
    elif task is not None:
        # On nobody's board (``Task.belongs_to``), so it has no card to open; it
        # still answers to the token, so it still makes another answer ambiguous.
        return None
    if len(found) != 1:
        return None
    node, kind, item, label, what = found[0]
    root = _root(node)
    if root not in cards:
        return None
    return Glossed(token, Hit(root, kind, item, label, Field.TEXT), what)


def spans(snap: Snapshot, text: str) -> tuple[Span, ...]:
    """
    ``text`` cut into plain runs and glossed ids. Joined, the spans' texts are
    ``text`` exactly.
    """
    cards = frozenset(snap.fleet_roots())
    out: list[Span] = []
    at = 0
    for match in _TOKEN.finditer(text):
        token = match.group()
        if not _looked_up(token):
            continue
        glossed_token = resolve(snap, token, cards)
        if glossed_token is None:
            continue
        if match.start() > at:
            out.append(Plain(text[at : match.start()]))
        out.append(glossed_token)
        at = match.end()
    if at < len(text):
        out.append(Plain(text[at:]))
    return tuple(out)


def glossed(snap: Snapshot, text: str) -> tuple[Glossed, ...]:
    """Each id in ``text`` that resolves, once, in the order first written."""
    seen: set[str] = set()
    out: list[Glossed] = []
    for span in spans(snap, text):
        if isinstance(span, Glossed) and span.text not in seen:
            seen.add(span.text)
            out.append(span)
    return tuple(out)
