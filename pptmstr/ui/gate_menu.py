"""
The Gate menu's rows: for each level, what choosing it would do to this session.

A function of four facts -- the level the session answers with now, whether its CLI
process was started with the sandbox, whether it is running, and what of it is in
flight -- and of the ladder in ``gate/policy.py``. It draws nothing and calls
nothing, so the table can be tested whole without a window.

**Every move on a running session is a restart.** Choosing another level ends the
CLI process and resumes the same session id under a spec rebuilt for that level
(``app._restart_as``; planning/2026-11-25-a-mode-change-is-a-restart.md). Nothing is
moved in place: the environment, the system prompt, the worker prompts and the
sandbox are all fixed when a process starts, so a restart is the only move after
which every one of them describes the level the session is on.

**What a restart ends is said on the row, counted.** The turn in progress, the
approvals the session is parked on and its workers all die with the process
(``Ends``). A row is built from those counts as they stand, so the question in front
of a move names what that move will end and not what a move might.

**The level decides the sandbox.** A process is sandboxed exactly when its level
``requires_containment``, so a restart across that line adds or removes the sandbox,
and the row says which: that changes what the agent can reach, and the level's name
does not say it.

**A narrowing bites before the restart does.** The lower level is set on the
running process at once and the restart follows (R4a), so the brake is in force
from the next tool call the gate judges, however long the restart takes. A widening
moves nothing until the restarted process is up.

**A session that is not running is resumed through the form.** Its rows open the
resume form under the level chosen (``Kind.CONTINUE_AS``) and start nothing.

**A row is three things, and the menu draws the shortest.** ``short`` is the line in
the menu: the level's name, a word after it where it is the level in force, and a
suffix where choosing it does something other than switch at once. ``sentence`` is the
one sentence the question in front of a move shows. ``consequence`` is the whole of
what choosing the row changes, which ``sentence`` is part of; it is what a guide to
this menu would be written from, and HEALTH draws it under its brake.

**Level order is ``Policy``'s definition order**, lowest first, which that enum
documents as ordered by how much is released. Nothing here names a level. Which row
asks before it acts is not decided here: the menu asks for every restart but the
narrowing to the lowest level, which is the brake (``session_menu._gate_entry``).

Imports no imgui. What a level releases is ``widgets.gate_adds``'s answer, which is
asked of the real classifier; that module imports imgui, so the caller hands the
function in rather than this one importing it.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass

from ..gate.policy import Policy, requires_containment

__all__ = ["ASKS", "LAST_RUN", "NOW", "RESTART", "RESTARTS", "Ends", "Kind", "Row", "rows"]

# What a level lets run unattended, as short labels: ``widgets.gate_adds``.
Adds = Callable[[Policy], tuple[str, ...]]

# After the level a running session is on.
NOW = " (now)"
# After the current row of a session that is not running: the level is the one its
# last run had, and nothing is in force.
LAST_RUN = " (last run)"
# After a level that is not switched to at once: a question or a form comes first.
ASKS = "…"
# After a level a running session reaches by being restarted.
RESTART = "  restart"
# The same, where a question comes first.
RESTARTS = RESTART + ASKS


class Kind(enum.Enum):
    """What choosing a row does."""

    # The level the session answers with now. Shown, not chosen.
    CURRENT = "current"
    # Another level, for a running session: end its process and resume it there.
    RESTART = "restart"
    # Another level, for a session that is not running: the resume form under it.
    CONTINUE_AS = "continue_as"


@dataclass(frozen=True, slots=True)
class Ends:
    """
    What of a running session a restart would end: whether a turn is under way,
    how many approvals it is parked on, and how many of its workers have not
    ended. Counted over the root and every sub-agent, since all of them go with
    the one process.
    """

    turn: bool
    parked: int
    workers: int


@dataclass(frozen=True, slots=True)
class Row:
    """
    One level, and what is said about choosing it.

    ``short`` is the menu's line. ``label`` names the act in words, for the
    question asked before it. ``sentence`` is the one sentence of ``consequence``
    that question shows: what the move does to the session. ``consequence`` is
    the whole account.
    """

    rung: Policy
    kind: Kind
    label: str
    consequence: str
    short: str
    sentence: str

    @property
    def acts(self) -> bool:
        """Whether choosing this row does anything."""
        return self.kind is not Kind.CURRENT


def rows(
    policy_now: Policy,
    contained: bool,
    live: bool,
    *,
    adds: Adds,
    ends: Ends | None = None,
) -> tuple[Row, ...]:
    """
    One row per level, lowest first.

    ``policy_now`` is the level the session answers with: the session object's for
    a running one, the last one granted for an ended one. ``contained`` is whether
    the running process was started with the sandbox; it is not read for an ended
    session, whose next process has not been started with anything yet. ``live`` is
    whether there is a running process to restart. ``ends`` is what of that
    process is in flight, or None where nobody counted it, and then a restart row
    names every kind of thing it may end without a number.

    ``adds`` is ``widgets.gate_adds``.
    """
    ladder = tuple(Policy)
    here = ladder.index(policy_now)
    return tuple(
        _row(rung, policy_now, _direction(index, here), contained, live, adds, ends)
        for index, rung in enumerate(ladder)
    )


def _direction(index: int, here: int) -> int:
    return (index > here) - (index < here)


def _row(
    rung: Policy,
    now: Policy,
    direction: int,
    contained: bool,
    live: bool,
    adds: Adds,
    ends: Ends | None,
) -> Row:
    name = rung.value
    if direction == 0:
        return _current(rung, live, adds)
    if not live:
        sentence = f"Opens the resume form under {name}; nothing starts until you send from it."
        return Row(
            rung,
            Kind.CONTINUE_AS,
            f"Resume as {name}…",
            f"{sentence} {_standing(rung, adds)}",
            f"{name}{ASKS}",
            sentence,
        )
    lowest = rung is tuple(Policy)[0]
    tail = f"it ends {_ended(ends)}, and {_sandbox(contained, rung)}."
    if direction < 0:
        returned = _without(adds(now), adds(rung))
        back = f"{_listed(returned)} wait for you again" if returned else f"{name} is in force"
        sentence = f"Narrows the gate to {name} at once and restarts the session under it; {tail}"
        moved = f"From the next tool call the gate judges, {back}."
        label = f"Narrow to {name} and restart"
    else:
        added = _without(adds(rung), adds(now))
        more = f"{_listed(added)} run without asking" if added else f"{name} is in force"
        sentence = f"Restarts the session under {name}; {tail}"
        moved = f"Once the restarted session is up, {more}; until then the gate does not move."
        label = f"Widen to {name} and restart"
    return Row(
        rung,
        Kind.RESTART,
        label,
        f"{sentence} {moved} It resumes with a briefing for {name}.",
        f"{name}{RESTART if lowest else RESTARTS}",
        sentence,
    )


def _ended(ends: Ends | None) -> str:
    """What a restart ends, as the object of "it ends"."""
    if ends is None:
        return "any turn in progress, the approvals it is waiting on and its workers"
    parts: list[str] = []
    if ends.turn:
        parts.append("the turn in progress")
    if ends.parked:
        parts.append(_counted(ends.parked, "approval", "approvals") + " waiting")
    if ends.workers:
        parts.append(_counted(ends.workers, "worker", "workers"))
    if not parts:
        return "nothing, since nothing is in flight"
    return _listed(tuple(parts))


def _counted(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _sandbox(contained: bool, rung: Policy) -> str:
    """What a restart under ``rung`` does to the sandbox of a process ``contained`` or not."""
    wanted = requires_containment(rung)
    if wanted and not contained:
        return "it adds the sandbox"
    if contained and not wanted:
        return "it removes the sandbox"
    return "it stays sandboxed" if wanted else "it stays unsandboxed"


def _current(rung: Policy, live: bool, adds: Adds) -> Row:
    standing = _standing(rung, adds)
    if live:
        return Row(
            rung,
            Kind.CURRENT,
            f"{rung.value} (now)",
            f"The gate this session answers with. {standing}",
            f"{rung.value}{NOW}",
            standing,
        )
    return Row(
        rung,
        Kind.CURRENT,
        f"{rung.value} (as last granted)",
        f"The gate this session last ran under; it is not running. {standing}",
        f"{rung.value}{LAST_RUN}",
        standing,
    )


def _standing(rung: Policy, adds: Adds) -> str:
    """What ``rung`` releases, as a sentence about the level and not about a move."""
    released = adds(rung)
    if not released:
        return f"Under {rung.value} nothing off the standing allowlist runs without asking."
    return f"Under {rung.value}, {_listed(released)} run without asking."


def _without(labels: tuple[str, ...], taken: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(label for label in labels if label not in taken)


def _listed(labels: tuple[str, ...]) -> str:
    if len(labels) == 1:
        return labels[0]
    return f"{', '.join(labels[:-1])} and {labels[-1]}"
