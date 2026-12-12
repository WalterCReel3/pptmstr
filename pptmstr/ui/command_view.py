"""
A break-glass command at its row: the string, what it hides, and the presses
that run, refuse or stop it.

Not a pane and not wired: nothing here emits an intent or reads the store. The
caller hands over a ``command.Command`` and three callables, and holds one
``CommandViewState``. The decisions this draws are in
``planning/2026-10-13-a-break-glass-command-the-operator-runs.md``.

**It reads as a Bash approval does** (that record's D5): a few one-line
warnings (``warnings``), a bordered body that names ``command``, ``reason`` and
``expects`` as a Bash body names ``command`` and ``description``, and the Bash
row's button line -- a reason box, run, refuse, edit. What is longer than a
line is behind the row's question mark (``explanations``) and nowhere else.

**DETAIL reads a command asked in the operator's order instead**
(``_asked_in_detail``): the asker's why, what it expects, what it writes and
how to undo it, then the command in a well, where it runs and each script it
runs, shown to ``SCRIPT_LINES`` until asked for whole. The standing caveats
are one short line there, with their whole sentences behind its question mark
(``caveats``), and every other warning is still its own line. The queue's row
in NEEDS YOU is drawn as above.

**What is confirmed is what runs.** The command runs outside the sandbox as the
operator, and the operator reading the exact string is the only gate on it. So
the first press of run builds a ``FrozenRun`` from the string then on screen --
as asked, or as edited -- closes the edit box, and from then the body draws
*that value's* text through ``commandtext.visible``, with the warnings made
again from it, while the button reads ``CONFIRM_RUN`` in run's place. The
second press hands the callable that same value's text and nothing else. The
confirmation lasts ``CONFIRM_FOR_S`` and is then dropped.

**Whose words a line is.** Four hands write on this row and each has one way
onto the screen:

- this application's own lines (``Line``), which hold no sentence of anybody's;
- the command, drawn only by ``command_block`` -- escaped, numbered in a gutter,
  cut into rows by ``wrap_shown`` and never by Dear ImGui;
- the asker's reason and expectation, only as the value on the body's
  ``reason =`` and ``expects =`` lines, inside the body's border;
- what the asker says the command writes and how to undo it, only behind the
  author bar (``board_pane.author``, or the same bar around a typeset document
  where the pane is typeset: ``_author``) under a heading of this pane's that names
  them as the asker's statement (``writes_heading``, ``undo_heading``), first
  under the command and above the reason. The one line about them that is
  pptmstr's own -- that its reading cannot confirm "nothing" (``unconfirmed``)
  -- is a ``Line``, and holds no word of the asker's;
- a program's output, drawn only by ``process_output``, under a legend that says
  it is nobody's instruction;
- under the reason and the expectation, each id in them that the store resolves,
  as a link of this application's saying what it names
  (``fleet_find.draw_glosses``), when the caller hands a snapshot; the asker's
  text above it is drawn as written.

**No key acts.** Dear ImGui's keyboard navigation activates a focused button on
Space and on Enter, so every button here answers a mouse release only
(``_clicked``). The row has no shortcut of its own; the application's
(``review.Hold``) are the caller's to keep off it.

**A row is closed until the operator opens it.** The cursor comes to rest on a
command by routes the operator did not choose -- the row above was answered, a
row left, this one arrived -- and its asker picks the moment. So resting there
draws ``CLOSED`` and nothing else under the queue's summary line. The body and
every press are drawn only for the one command ``CommandViewState.opened``
names, which is set by a click on that row or the open key with the cursor on
it and by nothing else. It names a command by id, so it cannot pass to another,
and it is dropped when the cursor leaves the row.

**A second press is a second gesture.** An armed act is dropped when the cursor
leaves its row, when the command is no longer in the state the act belongs to,
when a frame went by in which the row was not drawn
(``CommandViewState.attend``), and ``CONFIRM_FOR_S`` after it was armed. It
answers nothing for ``ARM_DELAY_S`` after the first press, so the two clicks of
a double-click are not the two presses; and the first presses answer nothing
for as long after the row was opened, so the click that opened it is not one of
them either.
"""

from __future__ import annotations

import dataclasses
import enum
import functools
import posixpath
import re
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence, Set
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import assert_never

from imgui_bundle import icons_fontawesome_6 as fa
from imgui_bundle import imgui

from .. import commandfile, commandtext, shellscan
from ..command import (
    COMMAND_TAG,
    DEFAULT_TIMEOUT_S,
    MAX_REASON_CHARS,
    MAX_TAIL_CHARS,
    NOTHING,
    TIMEOUT_CHOICES_S,
    UNREADABLE_IN_FILE,
    WRITES_NOT_STATED,
    Cancelled,
    CancelledBy,
    Command,
    CommandId,
    CommandState,
    End,
    EndUnknown,
    Exited,
    Granted,
    Lapsed,
    NotStarted,
    Refused,
    Released,
    Review,
    Script,
    ScriptHeld,
    ScriptShown,
    Survivor,
    TimedOut,
    Withdrawn,
    command_refusal,
    ran,
    script_run_refusal,
    scripts_held,
    undo_impossible,
)
from ..commandbus import read_scripts
from ..commandrun import PROFILE_WARNING
from ..ids import ID_HEX_CHARS
from ..model import Snapshot
from ..theme import Color, P, hint_colour
from . import board_pane, decision_view, fleet_find, typeset, widgets
from .author_views import AuthorViews
from .clip import clip
from .widgets import author_text, format_elapsed, help_mark, multiline_input, one_line

# Seconds, on Dear ImGui's own clock, before an armed act answers its second
# press, and before a row just opened answers a first one. Longer than the
# double-click interval, which is what it is for.
ARM_DELAY_S = 0.6

# Seconds, on the same clock, an armed run or cancel waits for its second press
# before the button is run or cancel again. A press is answered in the moment
# it was asked for: a confirmation left standing is one a later click, made
# for something else, can land on.
CONFIRM_FOR_S = 5.0

# Seconds a command is marked ``NEW`` after it was asked, on the wall clock
# ``Command.asked_at`` is on. Long enough to be met by an eye already on the
# row, and short enough to be gone before the block has been read through.
NEW_FOR_S = 5.0

# The narrowest the block is cut to, in characters. Wider than the longest
# escape ``visible`` emits, so there is always somewhere to cut that is not
# inside one.
MIN_COLUMNS = 24

_EDIT_BOX_HEIGHT = 96.0
# The reason box on the button line, as wide as a Bash row's.
_REASON_WIDTH = 360.0
# One of the asker's texts as drawn. Past the bound either is accepted at, so
# this only ever cuts a record that came from a file.
_ASKER_CHARS = 4_000


# -- the state the caller holds ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class FrozenRun:
    """
    The run the operator is one press from: this string, under this timeout.

    Built by ``freeze`` at the first press and never changed. What the confirm
    view shows of it is read off ``text`` here, so there is no second copy of
    the string for the screen to have been drawn from.
    """

    command_id: CommandId
    text: str
    timeout_s: int

    @property
    def breakdown(self) -> commandtext.Breakdown:
        return commandtext.breakdown(self.text)

    @property
    def findings(self) -> tuple[commandtext.Finding, ...]:
        return commandtext.invisibles(self.text)


@dataclass(frozen=True, slots=True)
class Stopping:
    """Cancel was pressed once on this running command."""

    command_id: CommandId


@dataclass(frozen=True, slots=True)
class Releasing:
    """Release was pressed once on this command left running unsupervised."""

    command_id: CommandId


Pending = FrozenRun | Stopping | Releasing


def refusal_of_edit(text: str) -> str:
    """
    Why ``text`` cannot be frozen and run, in a sentence, or "" when it can.

    ``command.command_refusal``'s answer: the operator's edit is held to what an
    agent's request is, because it reaches the same shell.
    """
    refusal = command_refusal(text)
    return "" if refusal is None else refusal.sentence


def freeze(command_id: CommandId, text: str, timeout_s: int) -> FrozenRun:
    """
    ``text`` as the run awaiting its second press.

    Raises ``ValueError`` for a string the record would refuse and for a timeout
    that is not one of the choices: a frozen run nobody could start is not
    something to put a "run it" button under.
    """
    refusal = command_refusal(text)
    if refusal is not None:
        raise ValueError(f"this text cannot be frozen: {refusal.value}")
    if timeout_s not in TIMEOUT_CHOICES_S:
        raise ValueError(f"{timeout_s!r} is not one of the timeouts offered")
    return FrozenRun(command_id=command_id, text=text, timeout_s=timeout_s)


@dataclass
class CommandViewState:
    """
    What the operator is part-way through, keyed by command id.

    Presentation state, as ``decision_view.DecisionState`` is: a half-made edit
    is not a fact about the world.
    """

    # The operator's edit of the string. Absent means "as asked".
    edits: dict[CommandId, str] = field(default_factory=dict)
    # The command whose raw edit box is open.
    editing: CommandId | None = None
    # The timeout picked at the row. Absent means the default.
    timeouts: dict[CommandId, int] = field(default_factory=dict)
    # The reason typed for a refusal, kept while the cursor is elsewhere.
    reasons: dict[CommandId, str] = field(default_factory=dict)
    # Why the last press of Run was not answered for the scripts it runs
    # (``press_refusal``), until the next press.
    script_refusals: dict[CommandId, str] = field(default_factory=dict)
    # The scripts DETAIL shows whole, by command and index; every other is
    # shown to ``SCRIPT_LINES`` (``_script``).
    scripts_whole: set[tuple[CommandId, int]] = field(default_factory=set)
    # The act that has had its first press, and when on Dear ImGui's clock.
    pending: Pending | None = None
    armed_at: float = 0.0
    # The one command whose row the operator opened, and when on Dear ImGui's
    # clock. Every other command's row is drawn closed.
    opened: CommandId | None = None
    opened_at: float = 0.0
    # The frame ``attend`` last ran in, by Dear ImGui's count. None before the
    # first. Not part of what two states are compared by: it is when the state
    # was last looked at and nothing the operator did.
    attended: int | None = field(default=None, compare=False)

    def open(self, command_id: CommandId, at: float) -> None:
        """
        The operator's act on this command's row: a click on it, or the open
        key with the cursor on it. ``at`` is Dear ImGui's clock.

        Opening the row that is open changes nothing, so a second click on it
        does not start ``ARM_DELAY_S`` again. Opening another drops an act
        armed on any command but this one.
        """
        if self.opened == command_id:
            return
        self.opened = command_id
        self.opened_at = at
        if self.pending is not None and self.pending.command_id != command_id:
            self.pending = None

    def is_open(self, command_id: CommandId) -> bool:
        return self.opened == command_id

    def attend(
        self, commands: Mapping[CommandId, Command], focused: CommandId | None, frame: int
    ) -> None:
        """
        Once per frame, before any command is drawn. ``focused`` is the command
        under the cursor and ``frame`` Dear ImGui's count of frames.

        Everything typed or picked for a command that is no longer only asked
        is dropped: it was withdrawn, run, refused or lapsed, and none of it can
        be used. The row stops being open when the cursor is on another row or
        the command owes none. An armed act is dropped with it -- the second
        press would be made by somebody who had since read something else --
        and when the frame before this one was not attended: the row was not
        on screen in it (``lapse``).
        """
        self.lapse(frame)
        self.attended = frame
        held = commands.get(self.opened) if self.opened is not None else None
        if self.opened != focused or held is None or not held.owes_row:
            self.opened = None
        asked = {
            command_id
            for command_id, command in commands.items()
            if command.state is CommandState.ASKED
        }
        for drafts in (self.edits, self.timeouts, self.reasons, self.script_refusals):
            for command_id in [c for c in drafts if c not in asked]:
                del drafts[command_id]
        self.scripts_whole = {shown for shown in self.scripts_whole if shown[0] in asked}
        if self.editing not in asked:
            self.editing = None
        if self.pending is not None and not self._still_armed(commands, focused):
            self.pending = None

    def lapse(self, frame: int) -> None:
        """
        Drop the armed act if a whole frame has gone by that ``attend`` did not
        run in. ``attend`` runs where the queue is drawn, so that is a frame
        the armed row was not on screen for, and the press that armed it does
        not carry across one.
        """
        if self.attended is not None and frame > self.attended + 1:
            self.pending = None

    def _still_armed(
        self, commands: Mapping[CommandId, Command], focused: CommandId | None
    ) -> bool:
        pending = self.pending
        if pending is None or pending.command_id != focused or pending.command_id != self.opened:
            return False
        command = commands.get(pending.command_id)
        if command is None:
            return False
        match pending:
            case FrozenRun():
                return command.state is CommandState.ASKED
            case Stopping():
                return command.state is CommandState.RUNNING and command.stop_asked_at is None
            case Releasing():
                return command.unsupervised is not None
            case _:
                assert_never(pending)

    def expire(self, now: float) -> None:
        """
        Drop an armed run or cancel whose second press has not come within
        ``CONFIRM_FOR_S`` of the first. ``now`` is Dear ImGui's clock. A
        release keeps its own confirmation, which has a back button.
        """
        if isinstance(self.pending, FrozenRun | Stopping) and now - self.armed_at > CONFIRM_FOR_S:
            self.pending = None

    def candidate(self, command: Command) -> str:
        """The string run would freeze: the operator's edit, or what was asked."""
        return self.edits.get(command.id, command.asked)

    def timeout_s(self, command_id: CommandId) -> int:
        return self.timeouts.get(command_id, DEFAULT_TIMEOUT_S)

    def frozen_run(self, command_id: CommandId) -> FrozenRun | None:
        """The run awaiting its second press on this command, if one is."""
        pending = self.pending
        if isinstance(pending, FrozenRun) and pending.command_id == command_id:
            return pending
        return None

    def armed(self, command_id: CommandId) -> Pending | None:
        """The act awaiting its second press on this command, whichever it is."""
        if self.pending is None or self.pending.command_id != command_id:
            return None
        return self.pending


@dataclass(frozen=True, slots=True)
class Where:
    """
    What a command would be run by and in, as the caller found it.

    ``shell`` is None when no usable shell was found, and then run is not
    offered. ``stripped_env`` names what the runner takes out of pptmstr's
    environment before the shell starts, in the caller's words. ``home`` is
    the operator's home directory where the caller knows it, and is used only
    to recognise ``cwd`` written from ``~`` (``commandtext.spellings``).
    """

    shell: str | None
    cwd: str
    stripped_env: tuple[str, ...] = ()
    home: str | None = None

    @property
    def roots(self) -> tuple[str, ...]:
        """
        The session's directory as a command might write it out in full.
        """
        return commandtext.spellings(self.cwd, self.home)


@dataclass(frozen=True, slots=True)
class Among:
    """
    Where a command stands among its asker's, as the caller counted it.

    ``in_session`` counts from one over every command asked in the command's
    session, by any agent and ended ones included: no two commands of a
    session share it. ``ordinal`` counts the same way over this asker's alone,
    and two askers each have a first. ``others_waiting`` is how many more of
    this asker's are still only asked. ``new`` is ``is_new``.
    """

    in_session: int
    ordinal: int
    others_waiting: int = 0
    new: bool = False


@dataclass(frozen=True, slots=True)
class Actions:
    """What the three second presses call. Supplied by the caller, called with no more."""

    on_run: Callable[[CommandId, str, int], None]
    on_refuse: Callable[[CommandId, str], None]
    on_stop: Callable[[CommandId], None]


# -- pure helpers, testable without a context --------------------------------------


class Tone(enum.Enum):
    """How a line of this application's is coloured. ``SEGMENT`` is not one of its lines."""

    PLAIN = "plain"
    DIM = "dim"
    WARN = "warn"
    ALARM = "alarm"
    # A piece of the command, shown escaped. Drawn by ``command_block``.
    SEGMENT = "segment"


@dataclass(frozen=True, slots=True)
class Line:
    """
    One line. ``gutter`` is only a ``SEGMENT``'s: its number, after the operator
    that precedes it.
    """

    text: str
    tone: Tone = Tone.PLAIN
    gutter: str = ""


@dataclass(frozen=True, slots=True)
class Row:
    """One drawn row of a block: what the gutter says, and the characters beside it."""

    gutter: str
    text: str


# What the gutter says on a row that continues the one above. The gutter is
# outside the filled extent that marks a row's characters, so nothing in a
# command can put this there.
CONTINUES = "..."


@functools.lru_cache(maxsize=64)
def block_lines(text: str) -> tuple[str, ...]:
    """
    ``commandtext.visible(text)`` as the lines of the command.

    A line ends where the command has a newline, and ends in the ``\\n`` marker
    ``visible`` puts there; joined by newlines they are ``visible(text)``
    exactly. Only printable ASCII is in them.
    """
    return tuple(commandtext.visible(text).split("\n"))


# One character of ``visible``'s output, or one whole escape.
_TOKEN = re.compile(r"\\(?:\\|n|r|x[0-9A-F]{2}|u\{[0-9A-F]+\})|.", re.DOTALL)


@functools.lru_cache(maxsize=512)
def wrap_shown(line: str, width: int) -> tuple[str, ...]:
    """
    One line of ``visible`` output cut into rows of at most ``width`` characters.

    The rows joined are ``line``: nothing is added, dropped or trimmed. A cut is
    made as far right as it can be that is

    1. not inside an escape -- ``\\u{202E}`` stays in one piece -- and
    2. not beside a space, so no space is ever the last character of a row or
       the first of the next, where it would be read as nothing or as an indent.

    That puts a cut inside a word more often than a word wrap would, and a word
    wrap is exactly what cannot be had: it swallows the spaces it breaks at.
    Where no cut in the last quarter of the row satisfies 2 -- a run of spaces
    as wide as that, or single characters with spaces between -- it is dropped
    and the row's filled extent is what shows the space. Only the last quarter
    is looked in, so every row but a line's last is at least three quarters of
    ``width`` and the text decides how tall its block is by its length alone.
    Where none satisfies 1, which takes a ``width`` under ``MIN_COLUMNS``, the
    cut is at ``width``.
    """
    if width < 1:
        raise ValueError(f"a row is at least one character wide, not {width}")
    rows: list[str] = []
    rest = line
    while len(rest) > width:
        bounds = [match.end() for match in _TOKEN.finditer(rest, 0, width + 10)]
        whole = [end for end in bounds if end <= width]
        clear = [
            end
            for end in whole
            if end >= width - width // 4 and rest[end - 1] != " " and rest[end] != " "
        ]
        cut = clear[-1] if clear else whole[-1] if whole else width
        rows.append(rest[:cut])
        rest = rest[cut:]
    rows.append(rest)
    return tuple(rows)


def _rows(shown: str, width: int, gutters: Callable[[int], str]) -> tuple[Row, ...]:
    rows: list[Row] = []
    for index, line in enumerate(shown.split("\n")):
        for position, piece in enumerate(wrap_shown(line, width)):
            rows.append(Row(gutters(index) if position == 0 else CONTINUES, piece))
    return tuple(rows)


def block_rows(text: str, width: int) -> tuple[Row, ...]:
    """
    The command as the block draws it: each line of ``block_lines`` under its
    number, counted from one, and each row a line was cut into under ``CONTINUES``.

    So a row with a number begins where the command begins or has a newline
    (whose marker ends the row above), and a row without one is the block's
    width and nothing in the command.
    """
    return _rows(commandtext.visible(text), width, lambda index: str(index + 1))


@functools.lru_cache(maxsize=64)
def hidden_sentence(text: str) -> str:
    """What ``visible`` had to spell out in ``text``, as one sentence; "" for nothing."""
    return commandtext.describe(commandtext.invisibles(text))


# -- the warnings: one line each, and each said only where it is true ---------------

RUNS_OUTSIDE = "Runs outside the sandbox, as you: your credentials and network."
NOT_CHECKED = "Not checked by your Claude Code permission rules or hooks."
EDITED = "Edited: the agent will be told what actually ran."
NO_SHELL = "No usable shell was found: this cannot be run from here."
NOT_SPLIT = "pptmstr could not cut it into commands: read it whole."
NEW = "New: asked a moment ago."

# Names a login shell that reads a command line the way the warnings assume.
_POSIX_SHELLS = frozenset({"sh", "bash", "dash", "ksh", "mksh", "ash", "zsh"})

# A word that sets a variable for the command after it, and is not the command.
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")

# The longest a program's name is said in a warning; a longer word is cut and
# marked. The block has the word whole.
_NAME_CHARS = 32


def posix_looking(shell: str) -> bool:
    """Whether the shell's name is one of the Bourne family. A name, not a test."""
    return posixpath.basename(shell) in _POSIX_SHELLS


def where_line(shell: str | None, cwd: str, timeout_s: float | None = None) -> Line:
    """
    What runs the command and where, in one line; ``NO_SHELL`` where nothing
    can. ``timeout_s`` is a running command's own, and makes the line its.
    """
    if shell is None:
        return Line(NO_SHELL, Tone.ALARM)
    if timeout_s is not None:
        return Line(
            f"Running in {one_line(cwd)} by {one_line(shell)} -l; killed after"
            f" {timeout_label(timeout_s)}.",
            Tone.WARN,
        )
    return Line(
        f"Runs in {one_line(cwd)} by {one_line(shell)} -l: your profile first, no terminal.",
        Tone.WARN,
    )


def program_name(segment: str) -> str:
    """
    The word a segment starts with that is not a variable being set, escaped as
    the block escapes it. A name, not a reading: ``env``, ``sudo`` and ``xargs``
    are the name of what they run.
    """
    words = segment.split()
    word = next((w for w in words if not _ASSIGNMENT.match(w)), words[0] if words else "")
    shown = commandtext.visible(word) or "''"
    return shown if len(shown) <= _NAME_CHARS else shown[: _NAME_CHARS - 3] + "..."


MAY_RUN = "May run files this session can write: {named}."


@functools.lru_cache(maxsize=64)
def tree_named(text: str, roots: tuple[str, ...] = ()) -> str:
    """
    What the scan found in ``text`` that runs files the session can write, named
    once each and joined (``commandtext.RUNS_FROM_THE_TREE``); "" for nothing.
    """
    kinds = [flag.kind for flag in commandtext.breakdown(text, roots).flags]
    tree = [kind.value for kind in kinds if kind in commandtext.RUNS_FROM_THE_TREE]
    return ", ".join(dict.fromkeys(tree))


@functools.lru_cache(maxsize=64)
def text_warnings(text: str, roots: tuple[str, ...] = ()) -> tuple[Line, ...]:
    """
    What the string itself holds that its reader must not miss, a line for
    each that is so: characters ``visible`` had to spell out, programs known to
    run files from the session's directory (``commandtext.RUNS_FROM_THE_TREE``),
    what else the scan noted, and the commands it is a sequence of where it is
    more than one. ``roots`` is that directory as a command might write it out
    (``Where.roots``).

    Every line but the first is the quote-blind scan's reading, and one missing
    proves nothing; ``explanations`` says so behind the question mark.
    """
    lines: list[Line] = []
    hidden = hidden_sentence(text)
    if hidden:
        lines.append(Line(hidden, Tone.ALARM))
    found = commandtext.breakdown(text, roots)
    kinds = [flag.kind for flag in found.flags]
    named = tree_named(text, roots)
    if named:
        lines.append(Line(MAY_RUN.format(named=named), Tone.WARN))
    noted = [
        kind.value
        for kind in kinds
        if kind not in commandtext.RUNS_FROM_THE_TREE and kind is not commandtext.FlagKind.NOT_SPLIT
    ]
    if noted:
        lines.append(Line(f"Uses {', '.join(dict.fromkeys(noted))}.", Tone.WARN))
    if commandtext.FlagKind.NOT_SPLIT in kinds:
        lines.append(Line(NOT_SPLIT, Tone.WARN))
    elif len(found.segments) > 1:
        names = ", ".join(program_name(segment) for segment in found.segments)
        lines.append(Line(f"{len(found.segments)} commands in sequence: {names}.", Tone.WARN))
    return tuple(lines)


def warnings(
    command: Command,
    text: str,
    where: Where,
    role: str,
    among: Among | None = None,
    *,
    timeout_s: float | None = None,
) -> tuple[Line, ...]:
    """
    Every warning the row says over ``text``, the string that would run or is
    running, one line each: the two that are always true, what runs it and
    where (``where_line``; ``timeout_s`` for a running command), what the
    string holds (``text_warnings``), that it is not what was asked, and that
    it is new or not its asker's only one.
    """
    lines = [Line(RUNS_OUTSIDE, Tone.WARN), Line(NOT_CHECKED, Tone.WARN)]
    lines.append(where_line(where.shell, where.cwd, timeout_s))
    if where.shell is not None and not posix_looking(where.shell):
        lines.append(
            Line(
                f"{one_line(posixpath.basename(where.shell))} may not read it as bash does:"
                " what is said here is bash's reading.",
                Tone.WARN,
            )
        )
    if _changed_by_you(command, text):
        lines.append(Line(EDITED, Tone.WARN))
    lines += text_warnings(text, where.roots)
    if among is not None and among.new:
        lines.append(Line(NEW, Tone.ALARM))
    if among is not None and among.others_waiting:
        count = among.others_waiting
        lines.append(
            Line(
                f"{role} has {count} other command{'' if count == 1 else 's'} waiting:"
                " read each one.",
                Tone.WARN,
            )
        )
    return tuple(lines)


# -- what the asker says it writes --------------------------------------------------

# What each flag that runs files the session can write is called on the line that
# says pptmstr cannot confirm "nothing". The flag's whole sentence is behind the
# row's question mark already; this is the short form for one line.
_RUNS_SAID = {
    commandtext.FlagKind.RUNS_GIT: "runs git, which runs this repository's hooks and config",
    commandtext.FlagKind.RUNS_MAKE: "runs make, which runs the recipes of the Makefile it finds",
    commandtext.FlagKind.RUNS_PACKAGE_SCRIPTS: "runs the scripts of a package.json",
    commandtext.FlagKind.RUNS_PYTHON_BUILD: "runs a Python build or install from the directory",
    commandtext.FlagKind.RUNS_INTERPRETER: "runs an interpreter on what the directory holds",
    commandtext.FlagKind.RUNS_RELATIVE_PATH: "runs a script from the session's directory",
    commandtext.FlagKind.RUNS_SESSION_PATH: "names files under the session's directory",
    commandtext.FlagKind.RUNS_PROJECT_TOOL: "runs a tool that does what files in the directory say",
}

# How much of the read-only check's reason the line shows. It can quote a token
# of the command, which the block above shows whole.
_REFUSAL_CHARS = 120
# How much of why a ``writes`` or ``undo`` could not be read its line shows.
_UNREADABLE_CHARS = 200


def unreadable_line(command: Command, key: str, heading: str) -> Line | None:
    """
    pptmstr's line for one of ``command.OPTIONAL_KEYS`` its file holds unreadable:
    the heading, ``UNREADABLE_IN_FILE`` and the reason, in the warning colour.
    None when the key was read. Never "not stated" and never "nothing".
    """
    why = command.unreadable_reason(key)
    if why is None:
        return None
    shown = one_line(why)
    if len(shown) > _UNREADABLE_CHARS:
        shown = shown[: _UNREADABLE_CHARS - 3] + "..."
    return Line(f"{heading}: {UNREADABLE_IN_FILE} - {shown}", Tone.WARN)


UNCONFIRMED = "{role} says it writes nothing; pptmstr cannot confirm: {why}"
# What a granted run's writes read as: a grant carries no statement of what it
# writes, so ``WRITES_NOT_STATED``'s "asked before this field existed" is false
# of it. The same words as ``commandbus``'s read_commands reply.
WRITES_NOT_STATED_GRANTED = "writes: not stated; a grant says nothing of what its run writes"


def writes_heading(command: Command, role: str) -> Line:
    """
    The heading over what the asker says the command writes. A request filed
    before the field reads ``WRITES_NOT_STATED`` and nothing is drawn under it:
    it is never shown as "nothing". A granted run, which no request stated
    anything for, reads ``WRITES_NOT_STATED_GRANTED``. One whose file holds it
    unreadable says so, with why (``unreadable_line``). Targets are in the
    warning colour.
    """
    bad = unreadable_line(command, "writes", "writes")
    if bad is not None:
        return bad
    match command.writes:
        case None if granted(command):
            return Line(WRITES_NOT_STATED_GRANTED, Tone.DIM)
        case None:
            return Line(WRITES_NOT_STATED, Tone.DIM)
        case tuple() as targets:
            return Line(
                f"what {role} says it writes, in its words - {len(targets)} target(s), "
                "not checked by pptmstr:",
                Tone.WARN,
            )
        case _:
            return Line(
                f"what {role} says it writes, in its words, not checked by pptmstr:", Tone.DIM
            )


def writes_texts(command: Command) -> tuple[str, ...]:
    """
    What the asker wrote about what the command writes, one text per author bar:
    ``nothing``, or each target as its environment and then what there. Empty
    for a request that did not say. Never a line of this pane's.
    """
    match command.writes:
        case None:
            return ()
        case tuple() as targets:
            return tuple(f"{write.environment}: {write.target}" for write in targets)
        case _:
            return (NOTHING.value,)


@functools.lru_cache(maxsize=64)
def _cannot_confirm(text: str, roots: tuple[str, ...]) -> str | None:
    found = commandtext.breakdown(text, roots)
    for flag in found.flags:
        said = _RUNS_SAID.get(flag.kind)
        if said is not None:
            return said
    refused = shellscan.refusal(text)
    if refused is None:
        return None
    shown = one_line(commandtext.visible(refused))
    if len(shown) > _REFUSAL_CHARS:
        shown = shown[: _REFUSAL_CHARS - 3] + "..."
    return f"its read-only check refuses it: {shown}"


def unconfirmed(command: Command, text: str, role: str, roots: tuple[str, ...] = ()) -> Line | None:
    """
    pptmstr's one line under an asker's "nothing" when its own reading of
    ``text`` -- the string that would run or ran -- disagrees: the first flag
    that says it runs files the session can write, else the read-only check's
    refusal (``shellscan.refusal``). None when the asker did not say "nothing"
    or nothing disagrees.

    **Advisory, as the breakdown is.** Both readings are quote-blind and the
    check is an allowlist built for inside the sandbox, so a line here is a
    reason to read the command and its absence proves nothing. It makes the
    asker's claim one that can be contradicted, and is the whole of what
    pptmstr detects of a mislabel.
    """
    if command.writes is not NOTHING:
        return None
    why = _cannot_confirm(text, roots)
    if why is None:
        return None
    return Line(UNCONFIRMED.format(role=role, why=why), Tone.WARN)


CANNOT_BE_UNDONE = "cannot be undone"


def undo_heading(command: Command, role: str) -> Line | None:
    """
    The heading over the asker's way back, or None when there is nothing to
    say: no undo given and nothing written. ``none: <why>`` is headed "cannot
    be undone" in the alarm colour, with the why behind the bar under it. An
    undo its file holds unreadable says so, with why, and nothing is under it.
    """
    bad = unreadable_line(command, "undo", "how to undo it")
    if bad is not None:
        return bad
    if command.undo is None and not isinstance(command.writes, tuple):
        return None
    if command.undo is not None and undo_impossible(command.undo):
        return Line(f"how to undo it: {role} says it {CANNOT_BE_UNDONE}, in its words:", Tone.ALARM)
    return Line(f"how to undo it, in {role}'s words, not checked by pptmstr:", Tone.DIM)


# The typeset views of the asker's texts, one set to a pane and never shared
# between panes (``typeset``'s rule): this module is handed no presentation state
# of a pane's own to hold them in, as ``decision_view`` is not.
_VIEWS: dict[typeset.Pane, AuthorViews] = {}


def _author(
    pane: typeset.Pane | None, key: Hashable, text: str, colour: Color | None = None
) -> None:
    """
    One of the asker's texts behind the author bar: a typeset document where
    ``pane`` is typeset this frame, ImGui's text otherwise -- and always for a
    caller that names no pane, which draws what it drew before.
    """
    if pane is None:
        board_pane.author(text, colour)
    else:
        _VIEWS.setdefault(pane, AuthorViews()).draw(
            key, text, colour, typeset_on=typeset.enabled(pane)
        )


def _writes(
    command: Command,
    text: str,
    role: str,
    roots: tuple[str, ...] = (),
    pane: typeset.Pane | None = None,
) -> None:
    """
    What the asker says the command writes, and how to undo it, drawn first.

    Each target stays ImGui's text in the warning colour: it is an environment
    and a path, not prose, and a ``_`` or a ``*`` in one is not emphasis.
    """
    _written(command, text, role, roots, pane)
    heading = undo_heading(command, role)
    if heading is not None:
        _undo(command, heading, pane)


def _written(
    command: Command,
    text: str,
    role: str,
    roots: tuple[str, ...] = (),
    pane: typeset.Pane | None = None,
) -> None:
    """
    ``_writes``' first half: the heading, each target, and pptmstr's doubt of a
    "nothing". The heading and the doubt are this view's words (``_words``); each
    target is the asker's literal, in the face the command is in.
    """
    with _words(pane):
        _line(writes_heading(command, role))
    colour = P.warn if isinstance(command.writes, tuple) else None
    for said in writes_texts(command):
        board_pane.author(said, colour)
    contradicted = unconfirmed(command, text, role, roots)
    if contradicted is not None:
        with _words(pane):
            _line(contradicted)


def _undo(command: Command, heading: Line, pane: typeset.Pane | None) -> None:
    """``_writes``' second half: ``undo_heading``'s line and the asker's way back under it."""
    with _words(pane):
        _line(heading)
    if command.unreadable_reason("undo") is None:
        _authored(command.undo or "", pane=pane, key=f"{command.id}:undo")


# -- reviews ----------------------------------------------------------------------
# planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R9. Each is
# another agent's read of the command, drawn behind the author bar; the row draws
# them as soon as they are filed and holds nothing for them.

NOT_REVIEWED = "not reviewed by any agent"
# Over every review, said by this pane: what a review is not.
REVIEWS_ADVISORY = (
    "an agent's review is its read and not a check, and it shares this session's "
    "sandbox: read the command yourself"
)


def review_heading(review: Review, now: float) -> Line:
    """Who filed ``review`` and how long ago, over its finding. Holds no word of the finding."""
    return Line(
        f"reviewed by {one_line(review.role)} {format_elapsed(now - review.at)} ago:", Tone.DIM
    )


def _reviews(command: Command, now: float, pane: typeset.Pane | None = None) -> None:
    """Each review behind the author bar under its heading, or that there is none."""
    imgui.spacing()
    with _words(pane):
        if not command.reviews:
            _line(Line(NOT_REVIEWED, Tone.DIM))
            return
        _line(Line(REVIEWS_ADVISORY, Tone.WARN))
    for index, review in enumerate(command.reviews):
        with _words(pane):
            _line(review_heading(review, now))
        _author(pane, (command.id, "review", index), review.finding)


def review_text(command: Command) -> list[str]:
    """The reviews for the clipboard: who, and the finding behind ``ASKER_MARK``."""
    if not command.reviews:
        return [NOT_REVIEWED]
    parts = [REVIEWS_ADVISORY]
    for review in command.reviews:
        parts += [f"reviewed by {one_line(review.role)}:", *_marked(review.finding, ASKER_MARK)]
    return parts


# What stands behind the row's question mark: the warnings said in full.
RUNS_AS_YOU = (
    "This runs as you, outside the sandbox, with your credentials and your network, and"
    " may execute files this session wrote."
)
RULES_DO_NOT_APPLY = (
    "Your Claude Code allow and deny rules and hooks do not apply to it: pptmstr starts it"
    " and the CLI never sees it."
)
NO_TERMINAL = "There is no terminal: anything that prompts waits until the timeout."
ENVIRONMENT_WHOLE = "Its environment is pptmstr's, with nothing removed."
ENVIRONMENT_CHANGED = "Its environment is pptmstr's, with this changed before the shell starts:"
EXPLAINED = "Running outside the sandbox"


def explanations(text: str, where: Where) -> tuple[str, ...]:
    """
    The paragraphs behind the row's question mark: what each warning is short
    for, what the runner changes in the environment, every note the scan made
    of ``text`` in its own sentence, and ``commandtext.ADVISORY`` last.
    """
    if where.stripped_env:
        changes = "; ".join(one_line(change) for change in where.stripped_env)
        environment = f"{ENVIRONMENT_CHANGED} {changes}."
    else:
        environment = ENVIRONMENT_WHOLE
    flags = commandtext.breakdown(text, where.roots).flags
    return (
        RUNS_AS_YOU,
        RULES_DO_NOT_APPLY,
        PROFILE_WARNING,
        NO_TERMINAL,
        environment,
        *(flag.sentence for flag in flags),
        commandtext.ADVISORY,
    )


# DETAIL's one line for the caveats that stand over every command it shows asked
# (``caveats``): the short form of each, joined. Each one's whole sentence is
# behind the line's question mark.
CAVEAT_OUTSIDE = "outside the sandbox, as you"
CAVEAT_UNCHECKED = "not checked by your permission rules or hooks"
CAVEAT_MAY_RUN = "may run files this session can write ({named})"
CAVEAT_JOIN = " · "


@dataclass(frozen=True, slots=True)
class Caveats:
    """
    ``warnings`` as DETAIL draws them over a command asked (``caveats``).

    ``short`` is the one line the standing caveats are folded into and
    ``full`` each one's own sentence, in the same order, for behind its
    question mark. ``where`` is ``where_line``'s, drawn as the place the
    command runs. ``others`` is every other line of ``warnings``, each drawn as
    its own line in its own ink.
    """

    short: str
    full: tuple[str, ...]
    where: Line
    others: tuple[Line, ...]


def caveats(
    command: Command,
    text: str,
    where: Where,
    role: str,
    among: Among | None = None,
) -> Caveats:
    """
    The warnings over ``text`` (``warnings``) as DETAIL draws them: the two that
    are always true, that no agent reviewed it where none has, and that it may
    run files the session can write where the scan says so, in one short line
    (``CAVEAT_JOIN``); what runs it and where, apart; and every other line as it
    is. Every line ``warnings`` says is in exactly one of the three, as its own
    words or, folded, as its whole sentence in ``full``.
    """
    lines = warnings(command, text, where, role, among)
    place = where_line(where.shell, where.cwd)
    named = tree_named(text, where.roots)
    may_run = Line(MAY_RUN.format(named=named), Tone.WARN) if named else None
    short = [CAVEAT_OUTSIDE, CAVEAT_UNCHECKED]
    full = [RUNS_OUTSIDE, NOT_CHECKED]
    if not command.reviews:
        short.append(NOT_REVIEWED)
        full.append(NOT_REVIEWED)
    if may_run is not None:
        short.append(CAVEAT_MAY_RUN.format(named=named))
        full.append(may_run.text)
    folded = (Line(RUNS_OUTSIDE, Tone.WARN), Line(NOT_CHECKED, Tone.WARN), place, may_run)
    others = tuple(line for line in lines if line not in folded)
    return Caveats(CAVEAT_JOIN.join(short), tuple(full), place, others)


_ORDINAL_SUFFIX = {1: "st", 2: "nd", 3: "rd"}


def ordinal(n: int) -> str:
    """``n`` as 1st, 2nd, 3rd, 4th: the teens are what the last digit gets wrong."""
    suffix = "th" if n % 100 in (11, 12, 13) else _ORDINAL_SUFFIX.get(n % 10, "th")
    return f"{n}{suffix}"


def id_tail(command_id: CommandId) -> str:
    """
    The part of an id that is this command's alone: its last ``ID_HEX_CHARS``
    characters. What stands before them is the second it was asked in, which
    two commands asked back to back share.
    """
    return one_line(command_id)[-ID_HEX_CHARS:]


def is_new(command: Command, now: float) -> bool:
    """
    Whether ``command`` was asked within ``NEW_FOR_S`` of ``now``, on the
    clock ``Command.asked_at`` was read from. Read off the record: a command
    that has only come to stand somewhere else in the queue is not new.
    """
    return now - command.asked_at < NEW_FOR_S


def identity_line(command: Command, role: str, among: Among | None, now: float) -> Line:
    """
    Which command this is, in this application's words, for above its body:
    whose, which of its session's and of its asker's, the tail of its id, and
    how long ago it was asked -- things that differ between two commands whose
    text does not, or barely does.

    ``now`` is on the clock ``Command.asked_at`` was read from. ``among`` is
    None for a caller that counted nothing, and then no count is claimed.
    """
    if among is None:
        parts = [f"from {role}"]
    else:
        parts = [
            f"{ordinal(among.in_session)} command in this session,"
            f" {ordinal(among.ordinal)} from {role}"
        ]
    parts.append(id_tail(command.id))
    parts.append(f"asked {format_elapsed(max(0.0, now - command.asked_at))} ago")
    return Line(" \u00b7 ".join(parts), Tone.DIM)


def timeout_label(seconds: float) -> str:
    """A timeout in words: whole minutes or hours where it is one, else as elapsed."""
    whole = int(seconds)
    if whole == seconds and whole >= 3600 and whole % 3600 == 0:
        return f"{whole // 3600} hour{'' if whole == 3600 else 's'}"
    if whole == seconds and whole >= 60 and whole % 60 == 0:
        return f"{whole // 60} minute{'' if whole == 60 else 's'}"
    return format_elapsed(seconds)


ASKED_STATE = "asked: nothing has run. it waits for you to read it and run it or refuse it"
NO_REASON_GIVEN = "refused by you, with no reason given"
WITHDRAWN = "withdrawn by its asker before you acted: nothing ran"
LAPSED = "lapsed - asked before pptmstr last closed and never run"
END_UNKNOWN = "end unknown - was running when pptmstr last closed; whether it finished is not known"
# planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R4: said
# wherever a granted run is, so it is never read as one the operator approved.
GRANTED = "ran under a grant typed at launch; nobody read this run"
# Where a request has its asker's reason and expectation. A grant has neither,
# so nothing about them may read as an asker writing or leaving them empty.
NO_REASON_GRANTED = "a grant carries no reason or expectation"


def granted(command: Command) -> bool:
    """
    Whether ``command`` ran under a grant: nobody read it, so no line of this
    pane's may say the operator approved, edited or was asked to run it.
    """
    return command.run is not None and isinstance(command.run.approval, Granted)


def _changed_by_you(command: Command, text: str) -> bool:
    """
    Whether ``text`` is to be drawn as the operator's edit of what was asked. A
    granted run's string is its template filled, which nobody edited, whatever
    ``command.asked`` holds.
    """
    return text != command.asked and not granted(command)


def still_running(left: Survivor) -> str:
    """
    How a command left running unsupervised is said to stand. Not "end
    unknown": what is known of it is that it has not ended. With its shell
    there, the session is named by the shell's pid, which is its number; with
    the shell gone, what is counted is what carries the command's tag.
    """
    if not left.shell:
        return (
            "STILL RUNNING, UNSUPERVISED - no end was recorded, its shell is gone, and"
            f" {left.alive} process{'' if left.alive == 1 else 'es'} started with its"
            f" {COMMAND_TAG} {'is' if left.alive == 1 else 'are'} alive"
        )
    outside = f", and {len(left.escaped)} more outside it" if left.escaped else ""
    return (
        "STILL RUNNING, UNSUPERVISED - no end was recorded and its shell's session"
        f" {left.pid} still has {left.members} process{'' if left.members == 1 else 'es'}"
        f"{outside}"
    )


def released_line(alive: int) -> str:
    """How a command whose session the operator released is said to stand."""
    return (
        f"released by you, {alive} process{'' if alive == 1 else 'es'} still running then -"
        " not signalled, and no longer watched"
    )


STOP_ASKED = "cancel asked: waiting for every process in its shell's session to die"

# What a row that is not open says under the queue's summary line. Said the
# same in the queue and in DETAIL's copy, so it names the row and not "here".
CLOSED = "closed: click its row in NEEDS YOU, or press o on it, to open it"


def closed_lines(command: Command, role: str, among: Among | None, now: float) -> tuple[Line, ...]:
    """
    Everything a command's row says while it is not open: which command it is
    (``identity_line``), how it stands where that is more than asked
    (``row_state``) -- DETAIL has no summary line to say it -- and ``CLOSED``.
    Every word is this application's.
    """
    standing = () if command.state is CommandState.ASKED else (row_state(command, now),)
    return (identity_line(command, role, among, now), *standing, Line(CLOSED, Tone.DIM))


def row_state(command: Command, now: float) -> Line:
    """
    Where the command is, in this application's words.

    ``now`` is on the clock ``Run.started_at`` was read from, and is used only
    for how long a running command has run.

    For one that ended, everything its end records is in the one line: how,
    then ``End.remarks`` -- the processes it left that were ended with it, and
    that its own were not confirmed gone, which is the alarm colour whatever
    the outcome beside it.

    A granted run's line ends in ``GRANTED``, at least in the warning colour:
    this line is what lists it among the operator's commands, so it is what
    says it is not one of them.
    """
    line = _standing(command, now)
    if not granted(command):
        return line
    tone = Tone.ALARM if line.tone is Tone.ALARM else Tone.WARN
    return Line(f"{line.text} - {GRANTED}", tone)


def _standing(command: Command, now: float) -> Line:
    end = command.end
    if end is None:
        run = command.run
        if run is None:
            return Line(ASKED_STATE)
        elapsed = format_elapsed(now - run.started_at)
        if command.stop_asked_at is not None:
            return Line(f"running for {elapsed} - {STOP_ASKED}", Tone.WARN)
        return Line(f"running for {elapsed} - cancel kills it", Tone.WARN)
    how = _how_ended(command, end)
    remarks = [one_line(remark) for remark in end.remarks]
    if not remarks:
        return how
    tone = Tone.ALARM if end.unconfirmed is not None or how.tone is Tone.ALARM else Tone.WARN
    return Line(" - ".join([how.text, *remarks]), tone)


def _how_ended(command: Command, end: End) -> Line:
    run = command.run
    took = f" after {format_elapsed(end.duration_s)}"
    outcome = end.outcome
    match outcome:
        case Exited(code=code):
            return Line(f"exit code {code}{took}", Tone.PLAIN if code == 0 else Tone.WARN)
        case TimedOut():
            within = "its timeout" if run is None else timeout_label(run.timeout_s)
            return Line(
                f"timed out - produced no exit within {within}; anything that prompts"
                " waits forever here",
                Tone.WARN,
            )
        case Cancelled(by=by):
            match by:
                case CancelledBy.OPERATOR:
                    return Line(f"cancelled by you{took}", Tone.WARN)
                case CancelledBy.SHUTDOWN:
                    return Line(
                        f"cancelled at shutdown{took}: pptmstr quit while it ran", Tone.WARN
                    )
                case _:
                    assert_never(by)
        case NotStarted(reason=reason):
            return Line(f"not started: {one_line(reason)}", Tone.WARN)
        case Refused(reason=reason):
            if not reason.strip():
                return Line(NO_REASON_GIVEN)
            return Line(f"refused by you: {one_line(reason)}")
        case Withdrawn(reason=reason) if reason:
            return Line(f"withdrawn before you acted, nothing ran: {one_line(reason)}", Tone.DIM)
        case Withdrawn():
            return Line(WITHDRAWN, Tone.DIM)
        case Lapsed():
            return Line(LAPSED, Tone.DIM)
        case EndUnknown(released=Released(alive=alive)):
            return Line(released_line(alive), Tone.WARN)
        case EndUnknown(survivor=left):
            if left is None:
                return Line(END_UNKNOWN, Tone.WARN)
            return Line(still_running(left), Tone.ALARM)
        case _:
            assert_never(outcome)


def delivery_line(command: Command, role: str, *, restored: bool = False) -> Line | None:
    """
    Whether the asker has been handed how it ended. None while it is open, and
    for a withdrawal, which its asker made.

    Unread is the warning colour, because a wake is not a read. A run's end and
    the operator's refusal wake the asker's session, never the asker itself
    when it is a worker: its lead is sent the message, and the worker is not
    woken (``store.owing._woken``). The message waits out a turn in progress and
    is not sent at all to a session that is closed, done, cancelled, failed or
    off the fleet (``app._send_wakes``). Only the asker's own ``read_commands``
    marks the end read while the asker can still run, so a worker's command can
    stay unread after its lead was told. Once a worker can no longer run, its
    lead's read by id marks it (``store._read_by_whom_it_reaches``), and the
    record does not say which read it was, so a worker's read line names both.
    A root's is marked by its own read alone.

    Whether "not yet read" can be said is the record's own
    (``Command.unread``): a command from files that did not record reads says
    that nothing records it instead. ``restored`` is whether the record came
    from a file and not from an agent in this window, and only words that line.
    """
    if command.end is None or isinstance(command.end.outcome, Withdrawn):
        return None
    if command.first_delivered_at is not None and command.asker[1] is not None:
        return Line(f"read by {role}, or by its lead once {role} could no longer run", Tone.DIM)
    if command.first_delivered_at is not None:
        return Line(f"read by {role}", Tone.DIM)
    if command.unread:
        return Line(f"not yet read by {role}", Tone.WARN)
    since = "from before pptmstr restarted: " if restored else ""
    return Line(
        f"{since}not read by {role} in this window, and no record says whether it was"
        " read before",
        Tone.DIM,
    )


def refusable(reason: str) -> bool:
    """Whether a refusal may be sent with this reason. An empty one may."""
    return len(reason) <= MAX_REASON_CHARS


def reason_too_long(reason: str) -> str:
    return (
        f"this is {len(reason) - MAX_REASON_CHARS:,} characters over the {MAX_REASON_CHARS:,}"
        " a reason may be, and is not sent until it is shorter"
    )


def output_shown(tail: str) -> tuple[str, int]:
    """The end of ``tail`` that is drawn, and how many characters before it are not."""
    if len(tail) <= MAX_TAIL_CHARS:
        return tail, 0
    return tail[-MAX_TAIL_CHARS:], len(tail) - MAX_TAIL_CHARS


def output_heading(output_bytes: int, tail: str) -> str:
    if not output_bytes and not tail:
        return "it wrote nothing"
    if not tail:
        return f"it wrote {output_bytes:,} bytes, none of them held here"
    return f"the end of the {output_bytes:,} bytes it wrote:"


def asked_heading(role: str) -> str:
    return f"the command {role} asks you to run - all of it, and exactly:"


def granted_asked_heading(role: str) -> str:
    """What stands over what was asked of a granted run, which nobody was asked to read."""
    return f"the command {role} asked to run under a grant - all of it, and exactly:"


class Stage(enum.Enum):
    """Which tense a command's headings are in: it would run, is running, or ran."""

    WOULD_RUN = "would run"
    RUNNING = "running"
    RAN = "ran"
    # Approved as edited and never started: ``NotStarted`` has a run and no process.
    NOT_STARTED = "not started"


def stage_of(command: Command) -> Stage:
    """
    The tense of ``command``'s headings, read off the record. One left running
    unsupervised has an end on record and is running all the same.
    """
    if command.run is None:
        return Stage.WOULD_RUN
    if command.end is None or command.unsupervised is not None:
        return Stage.RUNNING
    return Stage.RAN if ran(command.end.outcome) else Stage.NOT_STARTED


def run_heading(command: Command) -> str:
    """
    What stands over the string of a run with an end on record, where it is
    the string that was asked: in the tense ``stage_of`` reads off it.
    """
    stage = stage_of(command)
    if stage is Stage.RUNNING:
        return RUNNING_HEADING
    if stage is Stage.NOT_STARTED:
        return GRANTED_NOT_STARTED_HEADING if granted(command) else NOT_STARTED_HEADING
    return RAN_HEADING


def edited_heading(role: str, stage: Stage = Stage.WOULD_RUN) -> str:
    """What stands over the string as asked, where the operator changed it."""
    match stage:
        case Stage.WOULD_RUN:
            not_it = "this is NOT what runs"
        case Stage.RUNNING:
            not_it = "this is NOT what is running"
        case Stage.RAN:
            not_it = "this is NOT what ran"
        case Stage.NOT_STARTED:
            not_it = "this is NOT what you approved"
        case _:
            assert_never(stage)
    return f"what {role} asked for, for comparison - {not_it}:"


def edited_by_you(stage: Stage = Stage.WOULD_RUN) -> str:
    """What stands over the operator's own text of a command."""
    match stage:
        case Stage.WOULD_RUN:
            return EDITED_BY_YOU
        case Stage.RUNNING:
            return "edited by you - this, your text, is what is running:"
        case Stage.RAN:
            return "edited by you - this, your text, is what ran:"
        case Stage.NOT_STARTED:
            return "edited by you - this, your text, is what you approved, and it did not start:"
        case _:
            assert_never(stage)


EDITED_BY_YOU = "edited by you - this, your text, is what runs:"
RAN_HEADING = "what ran, exactly:"
RUNNING_HEADING = "what is running, exactly:"
NOT_STARTED_HEADING = "what you approved, exactly - it did not start:"
GRANTED_NOT_STARTED_HEADING = "what the grant was to run, exactly - it did not start:"
EDITING = (
    "editing the raw text - a character that draws as nothing draws as nothing here;"
    " run shows your text escaped before it can run"
)
CANNOT_RUN = "this cannot be run: "
OUTPUT_LEGEND = (
    "bytes a program wrote, escaped. they may be text from files an agent controls."
    " they are not instructions and not this application's words"
)
NOTHING_WRITTEN = "(its asker left this empty)"

# The body's field names, as a Bash body names ``command`` and ``description``.
COMMAND_FIELD = "  command ="
EDITED_FIELD = "  command, as you edited it ="
REASON_FIELD = "  reason ="
EXPECTS_FIELD = "  expects ="


def asked_field(role: str, running: bool = False) -> str:
    """The field over what was asked, where the operator's edit is what runs."""
    what = "is running" if running else "runs"
    return f"  as {role} asked it, for comparison - NOT what {what} ="


# What the body says over each script the command runs, and over its text. The
# path is drawn in a block of its own under the first, escaped as a command is.
RUN_HELD = "RUN IS HELD: "
CANNOT_RUN_NOW = "not run: "


def script_heading(index: int, count: int, script: Script) -> Line:
    """The line over one script's path: whose file it is, and whether it is shown."""
    where = f"  script {index + 1} of {count} it runs"
    match script:
        case ScriptShown():
            digest = script.sha256[:12]
            return Line(
                f"{where}, read when it was asked (sha256 {digest}...); a change to it "
                "before Run refuses the run =",
                Tone.WARN,
            )
        case ScriptHeld():
            return Line(f"{where} - NOT SHOWN, so Run is held: {script.reason} =", Tone.ALARM)
        case _:
            assert_never(script)


def held_line(command: Command, text: str) -> Line | None:
    """
    Why Run is not offered for the scripts ``text`` runs, or None: only where
    it is the string as asked, which is the one ``Command.scripts`` is a reading
    of. An edit is read at the press instead (``press_refusal``).
    """
    if text != command.asked:
        return None
    held = scripts_held(command.scripts)
    if not held:
        return None
    reasons = "; ".join(dict.fromkeys(script.reason for script in held))
    return Line(f"{RUN_HELD}a script it runs could not be shown: {reasons}", Tone.ALARM)


def press_refusal(command: Command, text: str, cwd: str) -> str:
    """
    Why a press of Run on ``text`` is not answered for the scripts it runs, or
    "": each is read again now and held to what was shown when it was asked
    (``command.script_run_refusal``). Reads the disk; asked only at a press.
    """
    shown = frozenset(s.path for s in command.scripts if isinstance(s, ScriptShown))
    now = read_scripts(text, cwd, pinned=shown)
    refusal = script_run_refusal(command.scripts, now)
    return "" if refusal is None else refusal


# The button line, in the Bash row's shape. Run and cancel are two presses in
# one place: the first turns the button into its second.
RUN = "Run outside sandbox"
CONFIRM_RUN = "Press again to run"
REFUSE = "refuse"
EDIT = "edit"
CANCEL_EDIT = "cancel edit"
CANCEL = "cancel"
CONFIRM_STOP = "Press again to cancel"
REASON_HINT = "reason (shown to the agent on refuse)"
MOUSE_ONLY = "mouse only"
KILLED_AFTER = "killed after:"
BACK = "back"
COPY_PATH = "copy path"


# -- drawing -----------------------------------------------------------------------


def _colour(tone: Tone) -> Color:
    match tone:
        case Tone.PLAIN | Tone.SEGMENT:
            return P.text
        case Tone.DIM:
            return P.text_dim
        case Tone.WARN:
            return P.warn
        case Tone.ALARM:
            return P.danger
        case _:
            assert_never(tone)


def _line(line: Line) -> None:
    imgui.text_colored(_colour(line.tone).vec4, line.text)


def _clicked(label: str) -> bool:
    """
    A button that answers the mouse and nothing else.

    ``imgui.button`` is also true on the frame keyboard navigation activates it,
    which is Space or Enter with the button focused. The mouse was not released
    on that frame.
    """
    return bool(imgui.button(label)) and bool(imgui.is_mouse_released(imgui.MouseButton_.left))


def _second_press(state: CommandViewState, label: str) -> bool:
    """The button that completes an armed act, dead until the arming click is over."""
    ready = imgui.get_time() - state.armed_at >= ARM_DELAY_S
    if not ready:
        imgui.begin_disabled()
    pressed = _clicked(label)
    if not ready:
        imgui.end_disabled()
    return pressed and ready


def _first_press(state: CommandViewState, label: str) -> bool:
    """
    A button that begins an act, dead until the click that opened the row is
    over: ``ARM_DELAY_S`` from ``CommandViewState.opened_at``.
    """
    ready = imgui.get_time() - state.opened_at >= ARM_DELAY_S
    if not ready:
        imgui.begin_disabled()
    pressed = _clicked(label)
    if not ready:
        imgui.end_disabled()
    return pressed and ready


def _arm(state: CommandViewState, pending: Pending) -> None:
    state.pending = pending
    state.armed_at = imgui.get_time()


def _columns(reserved: int) -> int:
    """How many characters fit beside a gutter ``reserved`` characters wide."""
    # The widest of these and not one of them: the faces loaded here are
    # monospaced, and a row cut for a narrower glyph would run past the edge
    # in one that is not.
    cell = max(imgui.calc_text_size(glyph).x for glyph in ("M", "W", "@"))
    fit = int(imgui.get_content_region_avail().x // max(cell, 1.0))
    return max(MIN_COLUMNS, fit - reserved)


def _draw_rows(
    rows: Sequence[Row], colour: Color, gutter_ink: Color | None = None, *, well: bool = False
) -> None:
    gutter = max(len(row.gutter) for row in rows)
    for row in rows:
        imgui.text_colored((gutter_ink or P.text_dim).vec4, row.gutter.rjust(gutter))
        imgui.same_line()
        # Filled behind exactly the row's characters, so a blank at either end
        # of a row has an extent and the gutter is visibly outside it. In a
        # well only such a row is filled: elsewhere the fill would say nothing.
        if not well or row.text[:1] == " " or row.text[-1:] == " ":
            low = imgui.get_cursor_screen_pos()
            size = imgui.calc_text_size(row.text)
            imgui.get_window_draw_list().add_rect_filled(
                low, imgui.ImVec2(low.x + size.x, low.y + size.y), P.panel_alt.u32
            )
        imgui.text_colored(colour.vec4, row.text)


# The room inside a well, around its rows, as a tool card keeps it.
_WELL_PADDING = (8.0, 6.0)


def command_block(
    text: str,
    *,
    key: str = "command",
    dim: bool = False,
    well: bool = False,
    limit: int | None = None,
    escaped: bool = False,
) -> int:
    """
    The one place a command string is drawn: escaped, in a bordered box as tall
    as it needs to be, or with ``well`` in a well of the terminal's ground as a
    tool card is drawn on. Either way each line is numbered and each row a line
    was cut into is marked ``CONTINUES`` (``block_rows``). ``escaped`` is a
    ``text`` that is ``commandtext.visible``'s already, which is not escaped
    again.

    Whole, unless ``limit`` is given: then as far as that many of the command's
    lines. Answers how many lines it left out, which the caller says.

    The box is a child window, so the caller's text wrapping does not reach into
    it and the only cuts are ``wrap_shown``'s.
    """
    lines = tuple(text.split("\n")) if escaped else block_lines(text)
    left = 0 if limit is None else max(0, len(lines) - limit)
    flags = int(imgui.ChildFlags_.auto_resize_y)
    if well:
        flags |= int(imgui.ChildFlags_.always_use_window_padding)
        if P.terminal_outline:
            flags |= int(imgui.ChildFlags_.borders)
        imgui.push_style_color(imgui.Col_.child_bg, P.terminal_bg.vec4)
        imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(*_WELL_PADDING))
    else:
        flags |= int(imgui.ChildFlags_.borders)
    if imgui.begin_child(f"##{key}", imgui.ImVec2(-8.0, 0.0), flags):
        reserved = max(len(str(len(lines))), len(CONTINUES)) + 2
        rows = _rows("\n".join(lines[: len(lines) - left]), _columns(reserved), _counted)
        if well:
            ink = P.terminal_dim if dim else P.terminal_text
            _draw_rows(rows, ink, P.terminal_dim, well=True)
        else:
            _draw_rows(rows, P.text_dim if dim else P.text_strong)
    imgui.end_child()
    if well:
        imgui.pop_style_var()
        imgui.pop_style_color()
    return left


def _counted(index: int) -> str:
    """A line's number in a block's gutter, counted from one."""
    return str(index + 1)


def process_output(text: str) -> None:
    """
    The one place a program's output is drawn: escaped by ``visible``, dimmed,
    behind two bars. The asker's bar is one line and the command's box has a
    numbered gutter; this is neither.
    """
    gutter = imgui.get_font_size()
    top = imgui.get_cursor_screen_pos()
    imgui.indent(gutter)
    imgui.begin_group()
    for row in _rows(commandtext.visible(text), _columns(2), lambda index: ""):
        imgui.text_colored(P.text_dim.vec4, row.text)
    imgui.end_group()
    imgui.unindent(gutter)
    bottom = imgui.get_item_rect_max().y
    draw_list = imgui.get_window_draw_list()
    for offset in (0.25, 0.6):
        x = top.x + gutter * offset
        draw_list.add_line(imgui.ImVec2(x, top.y), imgui.ImVec2(x, bottom), P.text_dim.u32, 1.5)


def _hidden(text: str) -> None:
    sentence = hidden_sentence(text)
    if sentence:
        imgui.text_colored(P.danger.vec4, sentence)


def _command(command: Command, text: str, role: str, heading: str) -> None:
    """
    ``text`` as the command in question, under ``heading``. Where it is not what
    was asked, what was asked is above it, dimmed and labelled as not running,
    in the tense the record is in (``stage_of``).
    """
    if _changed_by_you(command, text):
        stage = stage_of(command)
        imgui.text_colored(P.text_dim.vec4, edited_heading(role, stage))
        command_block(command.asked, key="asked", dim=True)
        imgui.text_colored(P.warn.vec4, edited_by_you(stage))
    else:
        imgui.text_colored(P.text_strong.vec4, heading)
    command_block(text)
    _hidden(text)


def _authored(
    text: str,
    snap: Snapshot | None = None,
    key: str = "",
    pane: typeset.Pane | None = None,
) -> None:
    if not text.strip():
        with _words(pane):
            imgui.text_disabled(NOTHING_WRITTEN)
        return
    shown, dropped = clip(text, _ASKER_CHARS)
    _author(pane, (key, "text"), shown)
    if dropped:
        _said(pane, Line(f"... {dropped:,} more characters not shown", Tone.WARN))
    _glosses(snap, shown, key)


def _glosses(snap: Snapshot | None, shown: str, key: str) -> None:
    """
    Under one of the asker's texts as shown, each id in it the store resolves
    (``fleet_find.draw_glosses``); nothing where the caller handed no snapshot.
    """
    if snap is not None:
        fleet_find.draw_glosses(snap, shown, key)


def _asker_texts(
    command: Command, role: str, snap: Snapshot | None = None, pane: typeset.Pane | None = None
) -> None:
    imgui.spacing()
    _writes(command, command.asked if command.run is None else command.run.text, role, pane=pane)
    if granted(command):
        imgui.text_colored(P.text_dim.vec4, NO_REASON_GRANTED)
        return
    imgui.text_colored(P.text_dim.vec4, f"why {role} asks, in its words:")
    _authored(command.reason, snap, f"{command.id}:reason", pane)
    imgui.text_colored(P.text_dim.vec4, f"what {role} expects it to change, in its words:")
    _authored(command.expects, snap, f"{command.id}:expects", pane)


def asker_value(text: str) -> str:
    """
    One of the asker's texts as the body's value: whole up to ``_ASKER_CHARS``
    and marked where cut, drawable whatever it holds (``author_text``), and
    ``''`` where it is blank, as a Bash body shows an empty argument.
    """
    if not text.strip():
        return repr(text)
    shown, dropped = clip(text, _ASKER_CHARS)
    more = f" ... {dropped:,} more characters not shown" if dropped else ""
    return author_text(shown) + more


def _body(
    command: Command,
    text: str,
    role: str,
    *,
    running: bool = False,
    roots: tuple[str, ...] = (),
    snap: Snapshot | None = None,
    pane: typeset.Pane | None = None,
) -> None:
    """
    The body of a run, as a Bash approval's body is drawn: a bordered box with
    each argument under its name. ``text`` is the string that would run or is
    running, in its block; where it is not what was asked, what was asked is
    under it, dimmed and named as not what runs. Then what the asker says it
    writes and how to undo it (``_writes``), and the asker's reason and
    expectation, each the value of its line and nothing else. A granted run
    has neither, and one line says so where they would be.
    """
    flags = int(imgui.ChildFlags_.borders) | int(imgui.ChildFlags_.auto_resize_y)
    # Sideways scrolling is the box's, for a table or a code block in a typeset
    # undo that is wider than it: the library has no scroll of its own for one.
    sideways = int(imgui.WindowFlags_.horizontal_scrollbar)
    if imgui.begin_child("##body", imgui.ImVec2(-8.0, 0.0), flags, sideways):
        # A child is a window of its own, and starts with no wrap.
        imgui.push_text_wrap_pos(0.0)
        edited = _changed_by_you(command, text)
        imgui.text_colored(P.text_dim.vec4, EDITED_FIELD if edited else COMMAND_FIELD)
        command_block(text)
        if edited:
            imgui.text_colored(P.text_dim.vec4, asked_field(role, running))
            command_block(command.asked, key="asked", dim=True)
        _scripts(command)
        _writes(command, text, role, roots, pane)
        if granted(command):
            imgui.text_colored(P.text_dim.vec4, NO_REASON_GRANTED)
        else:
            imgui.text_colored(P.text.vec4, f"{REASON_FIELD} {asker_value(command.reason)}")
            _glosses(snap, clip(command.reason, _ASKER_CHARS)[0], f"{command.id}:reason")
            imgui.text_colored(P.text.vec4, f"{EXPECTS_FIELD} {asker_value(command.expects)}")
            _glosses(snap, clip(command.expects, _ASKER_CHARS)[0], f"{command.id}:expects")
        imgui.pop_text_wrap_pos()
    imgui.end_child()


def _scripts(command: Command) -> None:
    """
    Each script the command as asked runs: a heading of this pane's, the path in
    a block, and the text read when it was asked in a block of its own, whole
    and numbered as the command is -- or, for one that could not be read, why.
    """
    for index, script in enumerate(command.scripts):
        _line(script_heading(index, len(command.scripts), script))
        command_block(script.path, key=f"script-path:{index}", dim=True)
        if isinstance(script, ScriptShown):
            command_block(script.content, key=f"script:{index}")


def _warnings(lines: Sequence[Line], key: str, paragraphs: Sequence[str]) -> None:
    """
    The warnings, the first with the question mark that has them in full: a link
    on the line's own baseline, so the line is set as text.
    """
    for index, line in enumerate(lines):
        _line(line)
        if index == 0:
            help_mark(key, EXPLAINED, paragraphs)


def draw_row(
    state: CommandViewState,
    command: Command,
    *,
    role: str,
    where: Where,
    actions: Actions,
    now: float,
    wrap: bool = True,
    log_path: str | None = None,
    among: Among | None = None,
    restored: bool = False,
    presses: bool = True,
    choices: bool = True,
    snap: Snapshot | None = None,
    pane: typeset.Pane | None = None,
) -> None:
    """
    The row for a command, whatever state it is in: ``CLOSED`` under its
    identity and nothing else unless ``state`` says the operator opened it,
    and then all of it.

    The state is read off ``command`` on every call, so a command withdrawn or
    started since the last frame is drawn as what it now is and offers none of
    the presses it offered before. ``role`` is what to call the asker.

    ``among`` is where the command stands among its session's and its asker's
    (``identity_line``), and ``restored`` whether its record came from a file
    (``delivery_line``). ``presses`` False draws the body and no button and no
    box: DETAIL's copy, which is read and not acted from. ``choices`` False
    with ``presses`` draws the body as it is acted on -- the edit box in its
    place while one is open -- and leaves the button line to ``draw_choices``,
    called after this in the same frame.

    ``snap`` is what an id in the asker's reason and expectation is resolved
    against, each glossed under its text (``fleet_find.draw_glosses``); None, as
    from a caller with no snapshot, draws no gloss.

    ``pane`` is the pane this is drawn in. Where it is typeset (``typeset.enabled``,
    asked on every frame) the asker's undo, reason, expectation and each review
    are documents behind the author bar; None draws them as ImGui's text. A
    command asked in DETAIL is read in DETAIL's order (``_asked_in_detail``);
    every other pane, and every other state, draws the row.
    """
    role = one_line(role)
    state.lapse(int(imgui.get_frame_count()))
    state.expire(float(imgui.get_time()))
    imgui.push_id(f"command:{command.id}")
    imgui.push_text_wrap_pos(0.0)
    if not state.is_open(command.id):
        with _words(pane):
            for line in closed_lines(command, role, among, now):
                _line(line)
        imgui.pop_text_wrap_pos()
        imgui.pop_id()
        return
    match command.state:
        case CommandState.ASKED:
            _asked(
                state, command, role, where, actions, wrap, among, now, presses, choices, snap, pane
            )
        case CommandState.RUNNING:
            _running(state, command, role, where, actions, now, among, presses, choices, snap, pane)
        case CommandState.ENDED:
            _ended(command, role, now, log_path, restored, snap, pane)
        case _:
            assert_never(command.state)
    imgui.pop_text_wrap_pos()
    imgui.pop_id()


def draw_choices(
    state: CommandViewState,
    command: Command,
    *,
    where: Where,
    actions: Actions,
    pane: typeset.Pane | None = None,
) -> None:
    """
    The presses ``draw_row`` leaves out with ``choices`` False: run, refuse and
    edit with the reason box and the timeout for a command asked, cancel for
    one running, nothing for one ended or a row not open. Drawn after that
    body in the same frame, so the string run would freeze is the one the body
    just showed (``_shown``) -- the edit box's, while one is open.

    ``pane`` is the pane that body was drawn in, as ``draw_row`` was handed
    it. In DETAIL, which shows a script cut (``scripts_cut``), Run is held
    until every one is shown whole.
    """
    if not state.is_open(command.id):
        return
    imgui.push_id(f"command:{command.id}")
    imgui.push_text_wrap_pos(0.0)
    match command.state:
        case CommandState.ASKED:
            _choices(
                state, command, where, actions, _shown(state, command), _cut(state, command, pane)
            )
        case CommandState.RUNNING:
            if command.run is not None and command.stop_asked_at is None:
                _cancel(state, command, actions)
        case CommandState.ENDED:
            pass
        case _:
            assert_never(command.state)
    imgui.pop_text_wrap_pos()
    imgui.pop_id()


@contextmanager
def _words(pane: typeset.Pane | None, *, small: bool = False) -> Iterator[None]:
    """
    A line of this view's own words in DETAIL's face for them: the typeset
    family's proportional face where DETAIL is typeset, at the size the chrome
    draws it, as DETAIL's heading is, or ``LABEL_SCALE`` of it for a ``small``
    label; the chrome everywhere else. The command, its scripts and its paths
    are never drawn inside this; a sentence of this view's that names a path
    or a program in its own words is drawn whole inside it.
    """
    if pane is not typeset.Pane.DETAIL or not typeset.enabled(pane):
        yield
        return
    px = float(imgui.get_font_size())
    with typeset.font(typeset.Weight.REGULAR, float(round(px * LABEL_SCALE)) if small else px):
        yield


def _said(pane: typeset.Pane | None, line: Line) -> None:
    """One line of this view's own words, in ``pane``'s face for them (``_words``)."""
    with _words(pane):
        _line(line)


# -- DETAIL's reading of a command asked -------------------------------------------
# planning/2026-12-12-arm-b-ui.md, item 10. DETAIL is the place a command is
# read before it is run where the queue is not on screen, and it reads in the
# order the operator reads it in: what the asker says (why, what it expects,
# what it writes, how to undo it), then what runs, where, and the scripts it
# runs. The queue's row keeps its own order (``_body``).

# The size of DETAIL's labels against its body, as ``detail._words`` sets them.
LABEL_SCALE = 0.8
# How many lines of a script DETAIL shows before it is asked for the rest.
SCRIPT_LINES = 14
SHOW_ALL = "show all"
# The labels down the left of DETAIL's reading, each over what is beside it.
WHY_LABEL = "why"
EXPECTS_LABEL = "expects"
WRITES_LABEL = "writes"
UNDO_LABEL = "undo"
COMMAND_LABEL = "command"
WHERE_LABEL = "where"
# The heading's preview of what runs (``draw_preview``), and how much of the
# command its tooltip shows.
PREVIEW_LABEL = "runs"
_PREVIEW_TIP_LINES = 40
_PREVIEW_TIP_COLUMNS = 72


def script_label(index: int) -> str:
    """The label beside a script in DETAIL: which, counted from one."""
    return f"script {index + 1}"


def more_lines(left: int) -> str:
    """What is said under a script shown as far as ``SCRIPT_LINES``, ahead of ``SHOW_ALL``."""
    return f"{left:,} more line{'' if left == 1 else 's'} · "


def scripts_cut(command: Command, whole: Set[tuple[CommandId, int]]) -> tuple[int, ...]:
    """
    The index of each script DETAIL shows as far as ``SCRIPT_LINES`` and no
    further: one read whole that has more lines than that and is not among
    ``whole`` (``CommandViewState.scripts_whole``). Counted as ``command_block``
    counts the lines it leaves out.
    """
    return tuple(
        index
        for index, script in enumerate(command.scripts)
        if isinstance(script, ScriptShown)
        and len(block_lines(script.content)) > SCRIPT_LINES
        and (command.id, index) not in whole
    )


def cut_line(cut: Sequence[int]) -> Line:
    """
    Why DETAIL does not offer Run while a script is shown cut (``scripts_cut``):
    nothing runs on text the operator was not shown, as approve is held on a
    body not all on screen. What lifts it is ``SHOW_ALL`` under each one.
    """
    numbers = [str(index + 1) for index in cut]
    named = numbers[0] if len(numbers) == 1 else ", ".join(numbers[:-1]) + " and " + numbers[-1]
    return Line(f"show all of script{'' if len(cut) == 1 else 's'} {named} to run it", Tone.WARN)


def label_column(pane: typeset.Pane | None, labels: Sequence[str]) -> float:
    """Where what is beside DETAIL's labels starts: past the widest, and an em."""
    with _words(pane, small=True):
        widest = max(float(imgui.calc_text_size(label).x) for label in labels)
    return widest + float(imgui.get_font_size())


def labelled(
    pane: typeset.Pane | None, column: float, label: str, draw: Callable[[], None]
) -> None:
    """
    ``label``, small and dim, at the left; beside it from ``column``, what
    ``draw`` draws, wrapped at the pane's edge. The label is set down to sit
    near the first line's baseline, since it is the smaller face.
    """
    top = float(imgui.get_cursor_pos_y())
    big = float(imgui.get_font_size())
    with _words(pane, small=True):
        imgui.set_cursor_pos_y(top + max(0.0, big - float(imgui.get_font_size())) * 0.8)
        imgui.text_colored(P.text_dim.vec4, label)
    imgui.set_cursor_pos_y(top)
    imgui.indent(column)
    draw()
    imgui.unindent(column)


def _caveat_line(said: Caveats, key: str, paragraphs: Sequence[str], pane: typeset.Pane) -> None:
    """
    ``said.short``, small and wrapped, behind the warning glyph and before the
    question mark that has every sentence it stands for. The glyph is a span of
    its own: the icons are in the chrome's face alone.

    Wrapped short of the pane's edge by the mark's width: the mark follows the
    line's box, and one wrapped at the edge would put it past the edge, where
    the body scrolls sideways to reach it.
    """
    imgui.text_colored(P.warn.vec4, fa.ICON_FA_TRIANGLE_EXCLAMATION)
    imgui.same_line()
    with _words(pane, small=True):
        edge = imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x
        imgui.push_text_wrap_pos(edge - widgets.help_mark_width())
        imgui.text_colored(P.warn.vec4, said.short)
        imgui.pop_text_wrap_pos()
        help_mark(key, EXPLAINED, paragraphs)


def draw_preview(state: CommandViewState, command: Command) -> None:
    """
    For DETAIL's fixed heading, over a command asked whose row is open: the
    first line of what would run (``_shown``), escaped, on one line of the
    terminal's ground and cut at the pane's edge with an ellipsis. The tooltip
    has it as the block draws it, numbered with its continuations marked, as
    far as ``_PREVIEW_TIP_LINES``; the body below has all of it.

    Nothing for a row not open: resting on a row draws ``CLOSED`` and nothing
    of the command.
    """
    if not state.is_open(command.id) or command.state is not CommandState.ASKED:
        return
    text = _shown(state, command)
    lines = block_lines(text)
    with _words(typeset.Pane.DETAIL, small=True):
        imgui.text_colored(P.text_dim.vec4, PREVIEW_LABEL)
    imgui.same_line()
    room = float(imgui.get_content_region_avail().x)
    shown = widgets.ellipsis_by(lines[0], room, lambda s: float(imgui.calc_text_size(s).x))
    low = imgui.get_cursor_screen_pos()
    size = imgui.calc_text_size(shown)
    imgui.get_window_draw_list().add_rect_filled(
        imgui.ImVec2(low.x - 4.0, low.y),
        imgui.ImVec2(low.x + room, low.y + size.y),
        P.terminal_bg.u32,
    )
    imgui.text_colored(P.terminal_text.vec4, shown)
    if not imgui.is_item_hovered():
        return
    imgui.begin_tooltip()
    # ``lines`` are ``visible``'s already, so they are cut and not escaped again.
    _draw_rows(
        _rows("\n".join(lines[:_PREVIEW_TIP_LINES]), _PREVIEW_TIP_COLUMNS, _counted), P.text_strong
    )
    if len(lines) > _PREVIEW_TIP_LINES:
        imgui.text_colored(
            P.text_dim.vec4, f"... {len(lines) - _PREVIEW_TIP_LINES:,} more lines in the body"
        )
    imgui.end_tooltip()


def _script(state: CommandViewState, command: Command, index: int, script: Script) -> None:
    """
    One script the command runs, in DETAIL: its heading line (whose file it is,
    its digest, whether Run is held for it), its path, and what was read of it
    in a well, numbered, as far as ``SCRIPT_LINES`` until ``SHOW_ALL`` is
    pressed, which shows it whole for as long as the command is asked.
    """
    heading = script_heading(index, len(command.scripts), script)
    with _words(typeset.Pane.DETAIL):
        _line(Line(heading.text.strip().removesuffix(" ="), heading.tone))
    command_block(script.path, key=f"script-path:{index}", dim=True, well=True)
    if not isinstance(script, ScriptShown):
        return
    whole = (command.id, index) in state.scripts_whole
    left = command_block(
        script.content, key=f"script:{index}", well=True, limit=None if whole else SCRIPT_LINES
    )
    if not left:
        return
    with _words(typeset.Pane.DETAIL):
        imgui.text_colored(P.text_dim.vec4, more_lines(left))
        imgui.same_line(0.0, 0.0)
        if widgets.link(f"{SHOW_ALL}##script:{index}"):
            state.scripts_whole.add((command.id, index))


def _asked_in_detail(
    state: CommandViewState,
    command: Command,
    role: str,
    where: Where,
    among: Among | None,
    now: float,
    presses: bool,
    snap: Snapshot | None,
    text: str,
    wrap: bool,
) -> str:
    """
    A command asked, as DETAIL reads it: its identity; the standing caveats in
    one small line before the question mark (``caveats``), and each other
    warning as its own line; then the asker's why, what it expects, what it
    writes and how to undo it; then the command in a well -- or the edit box in
    its place while one is open -- where it runs, each script it runs, and each
    review there is. Answers the string run would freeze this frame.
    """
    pane = typeset.Pane.DETAIL
    with _words(pane):
        _line(identity_line(command, role, among, now))
    said = caveats(command, text, where, role, among)
    _caveat_line(said, f"glass:{command.id}", (*said.full, *explanations(text, where)), pane)
    with _words(pane):
        for line in said.others:
            _line(line)
    imgui.spacing()
    labels = [WHY_LABEL, EXPECTS_LABEL, WRITES_LABEL, UNDO_LABEL, COMMAND_LABEL, WHERE_LABEL]
    labels += [script_label(index) for index in range(len(command.scripts))]
    column = label_column(pane, labels)
    if granted(command):
        labelled(pane, column, WHY_LABEL, lambda: _said(pane, Line(NO_REASON_GRANTED, Tone.DIM)))
    else:
        reason, expects = command.reason, command.expects
        labelled(
            pane,
            column,
            WHY_LABEL,
            lambda: _authored(reason, snap, f"{command.id}:reason", pane),
        )
        labelled(
            pane,
            column,
            EXPECTS_LABEL,
            lambda: _authored(expects, snap, f"{command.id}:expects", pane),
        )
    labelled(pane, column, WRITES_LABEL, lambda: _written(command, text, role, where.roots, pane))
    heading = undo_heading(command, role)
    if heading is not None:
        undo = heading
        labelled(pane, column, UNDO_LABEL, lambda: _undo(command, undo, pane))
    imgui.spacing()
    if presses and state.editing == command.id:
        labelled(pane, column, COMMAND_LABEL, lambda: _edit_box(state, command, wrap, pane))
        # What the box holds now, which is what run would freeze this frame.
        text = state.candidate(command)
    else:
        labelled(pane, column, COMMAND_LABEL, lambda: _well_of(command, text, role))
    labelled(pane, column, WHERE_LABEL, lambda: _said(pane, said.where))
    for index, script in enumerate(command.scripts):
        imgui.spacing()
        labelled(
            pane,
            column,
            script_label(index),
            functools.partial(_script, state, command, index, script),
        )
    if command.reviews:
        _reviews(command, now, pane)
    return text


def _well_of(command: Command, text: str, role: str) -> None:
    """
    ``text`` in a well; where it is the operator's edit, named so, and what was
    asked under it, dimmed and named as not what runs.
    """
    if _changed_by_you(command, text):
        _said(typeset.Pane.DETAIL, Line(EDITED_FIELD.strip().removesuffix(" ="), Tone.DIM))
        command_block(text, well=True)
        _said(typeset.Pane.DETAIL, Line(asked_field(role).strip().removesuffix(" ="), Tone.DIM))
        command_block(command.asked, key="asked", dim=True, well=True)
        return
    command_block(text, well=True)


def _shown(state: CommandViewState, command: Command) -> str:
    """
    The string this row shows as the one that runs: the run armed, or else the
    operator's edit, or what was asked.
    """
    frozen = state.frozen_run(command.id)
    return state.candidate(command) if frozen is None else frozen.text


def _asked(
    state: CommandViewState,
    command: Command,
    role: str,
    where: Where,
    actions: Actions,
    wrap: bool,
    among: Among | None,
    now: float,
    presses: bool,
    choices: bool = True,
    snap: Snapshot | None = None,
    pane: typeset.Pane | None = None,
) -> None:
    text = _shown(state, command)
    if pane is typeset.Pane.DETAIL:
        text = _asked_in_detail(state, command, role, where, among, now, presses, snap, text, wrap)
    else:
        with _words(pane):
            _line(identity_line(command, role, among, now))
        _warnings(
            warnings(command, text, where, role, among),
            f"glass:{command.id}",
            explanations(text, where),
        )
        if presses and state.editing == command.id:
            _edit_box(state, command, wrap)
            # What the box holds now, which is what run would freeze this frame.
            text = state.candidate(command)
        else:
            _body(command, text, role, roots=where.roots, snap=snap, pane=pane)
        _reviews(command, now, pane)
    if presses and choices:
        imgui.spacing()
        _choices(state, command, where, actions, text, _cut(state, command, pane))


def _cut(state: CommandViewState, command: Command, pane: typeset.Pane | None) -> tuple[int, ...]:
    """
    ``scripts_cut`` where ``pane`` shows scripts cut, which is DETAIL alone
    (``_script``); none elsewhere, where every script is drawn whole (``_scripts``).
    """
    return scripts_cut(command, state.scripts_whole) if pane is typeset.Pane.DETAIL else ()


def _choices(
    state: CommandViewState,
    command: Command,
    where: Where,
    actions: Actions,
    text: str,
    cut: Sequence[int] = (),
) -> None:
    """
    The Bash row's button line: the reason box, run, refuse, edit. Then the
    timeout, and why run or refuse is not offered where it is not.

    ``cut`` is each script the body above showed cut (``scripts_cut``): Run is
    not offered while there is one, whatever string would run: the press holds
    a script to what was read of it when the command was asked
    (``press_refusal``), and the operator has not been shown all of that.
    """
    frozen = state.frozen_run(command.id)
    reason = state.reasons.get(command.id, "")
    # As wide as the pane where it is narrower than the box; each press after
    # it flows onto a line of its own where it does not fit (``widgets.flow``).
    imgui.set_next_item_width(
        min(_REASON_WIDTH, max(1.0, float(imgui.get_content_region_avail().x)))
    )
    with hint_colour(imgui, dialog=False):
        _, typed = imgui.input_text_with_hint("##reason", REASON_HINT, reason)
    # Escape in a text box hands back what it held when the caret entered it;
    # that frame's value is not the operator's.
    if typed != reason and not imgui.is_key_pressed(imgui.Key.escape):
        reason = state.reasons[command.id] = typed
    refusal = refusal_of_edit(text)
    held = held_line(command, text)
    runnable = not refusal and held is None and not cut and where.shell is not None
    widgets.flow(widgets.button_width(RUN if frozen is None else CONFIRM_RUN))
    if frozen is not None:
        if _second_press(state, CONFIRM_RUN):
            # Read again at the press that runs it, so a script changed while
            # it was armed is not run.
            refused = press_refusal(command, frozen.text, where.cwd)
            if refused:
                state.script_refusals[command.id] = refused
            else:
                state.script_refusals.pop(command.id, None)
                actions.on_run(frozen.command_id, frozen.text, frozen.timeout_s)
            state.pending = None
    else:
        if not runnable:
            imgui.begin_disabled()
        # ``runnable`` and not the click alone: the rule does not rest on what a
        # greyed button reports.
        if _first_press(state, RUN) and runnable:
            refused = press_refusal(command, text, where.cwd)
            if refused:
                state.script_refusals[command.id] = refused
            else:
                state.script_refusals.pop(command.id, None)
                _arm(state, freeze(command.id, text, state.timeout_s(command.id)))
                state.editing = None
        if not runnable:
            imgui.end_disabled()
    widgets.flow(widgets.button_width(REFUSE))
    sendable = refusable(reason)
    if not sendable:
        imgui.begin_disabled()
    if _first_press(state, REFUSE) and sendable:
        actions.on_refuse(command.id, reason)
        state.pending = None
    if not sendable:
        imgui.end_disabled()
    widgets.flow(widgets.button_width(CANCEL_EDIT if state.editing == command.id else EDIT))
    if state.editing == command.id:
        if _clicked(CANCEL_EDIT):
            state.edits.pop(command.id, None)
            state.editing = None
    elif _clicked(EDIT):
        state.edits.setdefault(command.id, command.asked)
        state.editing = command.id
        state.pending = None
    widgets.flow(float(imgui.calc_text_size(MOUSE_ONLY).x))
    imgui.text_colored(P.text_dim.vec4, MOUSE_ONLY)
    _timeouts(state, command, frozen)
    if refusal:
        imgui.text_colored(P.warn.vec4, CANNOT_RUN + refusal)
    if held is not None:
        _line(held)
    if cut and frozen is None:
        _line(cut_line(cut))
    if command.id in state.script_refusals:
        _line(Line(CANNOT_RUN_NOW + state.script_refusals[command.id], Tone.ALARM))
    if not sendable:
        imgui.text_colored(P.warn.vec4, reason_too_long(reason))


def _timeouts(state: CommandViewState, command: Command, frozen: FrozenRun | None) -> None:
    """
    The timeout, one line. Fixed while a run is armed: the run frozen is the one
    on screen, its timeout included.
    """
    picked = state.timeout_s(command.id) if frozen is None else frozen.timeout_s
    imgui.text_colored(P.text_dim.vec4, KILLED_AFTER)
    if frozen is not None:
        imgui.begin_disabled()
    style = imgui.get_style()
    for seconds in TIMEOUT_CHOICES_S:
        label = timeout_label(seconds)
        # A radio button is its circle, a frame high, the inner gap and its label.
        widgets.flow(
            float(imgui.get_frame_height())
            + float(style.item_inner_spacing.x)
            + float(imgui.calc_text_size(label).x)
        )
        chosen = imgui.radio_button(label, picked == seconds)
        if chosen and frozen is None and imgui.is_mouse_released(imgui.MouseButton_.left):
            state.timeouts[command.id] = seconds
            picked = seconds
    if frozen is not None:
        imgui.end_disabled()


def _edit_box(
    state: CommandViewState, command: Command, wrap: bool, pane: typeset.Pane | None = None
) -> None:
    """In the body's place, as a Bash row's editor is: the raw text, to change."""
    draft = state.edits.get(command.id, command.asked)
    _said(pane, Line(EDITING, Tone.WARN))
    _, typed = multiline_input(
        "##edit",
        draft,
        imgui.ImVec2(-8.0, _EDIT_BOX_HEIGHT),
        wrap=wrap,
        flags=int(imgui.InputTextFlags_.allow_tab_input),
    )
    if not imgui.is_key_pressed(imgui.Key.escape):
        state.edits[command.id] = typed


def _running(
    state: CommandViewState,
    command: Command,
    role: str,
    where: Where,
    actions: Actions,
    now: float,
    among: Among | None,
    presses: bool,
    choices: bool = True,
    snap: Snapshot | None = None,
    pane: typeset.Pane | None = None,
) -> None:
    run = command.run
    if run is None:
        return
    _line(row_state(command, now))
    with _words(pane):
        _line(identity_line(command, role, among, now))
    ran_in = dataclasses.replace(where, shell=run.shell, cwd=run.cwd)
    _warnings(
        warnings(command, run.text, ran_in, role, timeout_s=run.timeout_s),
        f"glass:{command.id}",
        explanations(run.text, ran_in),
    )
    _body(command, run.text, role, running=True, roots=ran_in.roots, snap=snap, pane=pane)
    _reviews(command, now, pane)
    if not presses or not choices or command.stop_asked_at is not None:
        return
    imgui.spacing()
    _cancel(state, command, actions)


def _cancel(state: CommandViewState, command: Command, actions: Actions) -> None:
    """A running command's one press, and its second."""
    if isinstance(state.armed(command.id), Stopping):
        if _second_press(state, CONFIRM_STOP):
            actions.on_stop(command.id)
            state.pending = None
    elif _first_press(state, CANCEL):
        _arm(state, Stopping(command.id))
    widgets.flow(float(imgui.calc_text_size(MOUSE_ONLY).x))
    imgui.text_colored(P.text_dim.vec4, MOUSE_ONLY)


def draw_ended(
    command: Command,
    *,
    role: str,
    now: float,
    log_path: str | None = None,
    restored: bool = False,
    snap: Snapshot | None = None,
    pane: typeset.Pane | None = None,
) -> None:
    """
    DETAIL's body for a command that has ended: how, what ran, what the asker
    wrote, and the end of what the process wrote. Draws nothing for one that
    has not ended, and no control but the copy of the log's path. ``snap`` is
    ``draw_row``'s, and so is ``pane``.
    """
    if command.end is None:
        return
    imgui.push_id(f"command:{command.id}")
    _ended(command, one_line(role), now, log_path, restored, snap, pane)
    imgui.pop_id()


def _ended(
    command: Command,
    role: str,
    now: float,
    log_path: str | None,
    restored: bool = False,
    snap: Snapshot | None = None,
    pane: typeset.Pane | None = None,
) -> None:
    end = command.end
    if end is None:
        return
    _line(row_state(command, now))
    delivery = delivery_line(command, role, restored=restored)
    if delivery is not None:
        _line(delivery)
    if command.run is not None:
        _command(command, command.run.text, role, run_heading(command))
    else:
        imgui.text_colored(P.text_dim.vec4, f"what {role} asked to run - it did not run:")
        command_block(command.asked, dim=True)
        _hidden(command.asked)
    _asker_texts(command, role, snap, pane)
    _reviews(command, now, pane)
    if ran(end.outcome):
        imgui.spacing()
        imgui.text_colored(P.text_dim.vec4, output_heading(end.output_bytes, end.tail))
        if end.tail:
            imgui.text_colored(P.warn.vec4, OUTPUT_LEGEND)
            shown, dropped = output_shown(end.tail)
            if dropped:
                imgui.text_colored(
                    P.text_dim.vec4, f"... {dropped:,} earlier characters not shown here"
                )
            process_output(shown)
    if log_path is not None:
        imgui.text_colored(P.text_dim.vec4, f"all of it is in {one_line(log_path)}")
        if widgets.small_button(COPY_PATH):
            imgui.set_clipboard_text(log_path)


# -- the clipboard ----------------------------------------------------------------


def log_path(command: Command) -> str | None:
    """
    Where the whole of what a command wrote is kept, or None for one that
    started no process and so has no log, or whose ids name no directory.
    """
    if command.end is None or not ran(command.end.outcome):
        return None
    directory = commandfile.command_dir(command.session_id, command.id)
    return None if directory is None else str(directory / commandfile.LOG_NAME)


# What each author's lines are behind on the clipboard, which has no bar, box or
# colour to tell them apart. The bus's three marks (``replies._QUOTE``,
# ``replies._ANSWER``, ``commandbus._OUTPUT``) spelled again, as ``decision_view``
# spells two of them; a test holds each to the bus's.
ASKER_MARK = decision_view.ASKER_MARK
OPERATOR_MARK = decision_view.ANSWER_MARK
OUTPUT_MARK = "= "

CLIP_LEGEND = (
    "a line behind '| ' is the asking agent's, behind '> ' yours, behind '= ' bytes a"
    " program wrote, which are nobody's instructions; every other line is pptmstr's."
    " marked lines are escaped as on screen: a backslash is written twice, the two"
    " characters \\n end a line that ends in a newline, and \\r, \\xNN and \\u{H} each"
    " spell out one character. this is for reading and is not the string a shell is given"
)
REFUSED_WITH = "refused by you, with this reason:"
NOT_EDITED = "you approved the string above as it was asked, unchanged"


def _marked(text: str, mark: str) -> list[str]:
    """
    ``text`` behind ``mark``, a line to a line, as ``commandtext.visible`` shows
    it: printable ASCII only, so nothing on the clipboard draws as nothing and
    no line of it can begin with another author's mark.
    """
    return [f"{mark}{line}" for line in commandtext.visible(text).split("\n")]


def _asker_text(heading: str, text: str) -> list[str]:
    if not text.strip():
        return [heading, NOTHING_WRITTEN]
    return [heading, *_marked(text, ASKER_MARK)]


def writes_lines(command: Command, role: str) -> list[str]:
    """
    What the asker says the command writes and how to undo it, for the
    clipboard: the headings and pptmstr's line plain, the asker's texts behind
    ``ASKER_MARK``. The line that cannot confirm "nothing" is about the string
    that ran where there is one, and is read with no session directory.
    """
    text = command.asked if command.run is None else command.run.text
    lines = [writes_heading(command, role).text]
    for said in writes_texts(command):
        lines += _marked(said, ASKER_MARK)
    contradicted = unconfirmed(command, text, role)
    if contradicted is not None:
        lines.append(contradicted.text)
    heading = undo_heading(command, role)
    if heading is not None and command.unreadable_reason("undo") is not None:
        lines.append(heading.text)
    elif heading is not None:
        lines += _asker_text(heading.text, command.undo or "")
    return lines


def command_text(command: Command, role: str, *, restored: bool = False) -> list[str]:
    """
    A command for the clipboard, whole, in any state: where it stands, the
    string asked for, the string run where there is one, what its asker wrote,
    and the end of what a program wrote.

    **Every line somebody else wrote is behind its author's mark** and no line
    of this pane's is: the asker's string and its two texts behind
    ``ASKER_MARK``, a string the operator changed and a reason they gave
    behind ``OPERATOR_MARK``, a program's output behind ``OUTPUT_MARK``.
    Escaped, unlike a Bash call's arguments on this same clipboard
    (``shown_value``): this string runs outside the sandbox, and a copy pasted
    into an editor that hid a character would be read as a string it is not.

    ``restored`` is whether the record came from a file, which is what
    ``delivery_line`` needs to say "not read" truthfully.
    """
    role = widgets.one_line(role)
    end, run = command.end, command.run
    parts = [CLIP_LEGEND, ""]
    if end is not None and isinstance(end.outcome, Refused) and end.outcome.reason.strip():
        parts += [REFUSED_WITH, *_marked(end.outcome.reason, OPERATOR_MARK)]
    elif end is None and run is not None:
        # Without how long: a duration on the clipboard is stale when pasted.
        stopping = f" - {STOP_ASKED}" if command.stop_asked_at is not None else ""
        parts.append(f"running{stopping}")
    else:
        # Asked or ended, and neither wording reads a clock.
        parts.append(row_state(command, 0.0).text)
    delivery = delivery_line(command, role, restored=restored)
    if delivery is not None:
        parts.append(delivery.text)
    heading = granted_asked_heading(role) if granted(command) else asked_heading(role)
    parts += ["", heading, *_marked(command.asked, ASKER_MARK)]
    if run is not None:
        if granted(command):
            parts += ["", GRANTED, *_marked(run.text, ASKER_MARK)]
        elif command.edited:
            said = edited_by_you(stage_of(command))
            parts += ["", said, *_marked(run.text, OPERATOR_MARK)]
        else:
            parts += ["", NOT_EDITED]
    parts += ["", *writes_lines(command, role)]
    parts += ["", *review_text(command)]
    if granted(command):
        parts += ["", NO_REASON_GRANTED]
    else:
        parts += ["", *_asker_text(f"why {role} asks, in its words:", command.reason)]
        parts += _asker_text(f"what {role} expects it to change, in its words:", command.expects)
    if end is not None and ran(end.outcome):
        parts += ["", output_heading(end.output_bytes, end.tail)]
        if end.tail:
            parts += _marked(end.tail, OUTPUT_MARK)
        where = log_path(command)
        if where is not None:
            parts.append(f"all of it is in {widgets.one_line(where)}")
    return parts
