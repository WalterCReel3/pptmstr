"""
The inbox: everything waiting on the operator, oldest first, in one pane.

This is the application. The operator is a bottleneck by design, so the screen is
the bottleneck's work surface -- approvals, questions and failures merged into a
single queue rather than split across a pane, a tree badge and nothing at all.

**The row under the cursor expands in place.** A parked tool call opens its own
diff and approve/reject/edit, a question opens a composer, a failure opens the
error and a way to clear it, a decision opens what its asker wrote and the box
that answers it. Every decision is made here, at the row, so there is never a diff
on screen belonging to a different agent than the one an ``a`` would approve.

**A break-glass command is the exception: the cursor does not open it.** Its row
reads as a Bash approval's (``command_summary``, ``command_view``), and under the
cursor it says which command it is and that it is closed; its body and its presses
are drawn only once the operator has clicked that row or pressed ``OPEN_KEY`` on
it: the cursor arrives on a row by routes the operator did not choose, and this is
the one row whose text runs as them.

Everything in a row is clipped -- fixed columns, ``ellipsis``, fixed-height bodies
-- because this pane is scanned rather than read. The unclipped, wrapped rendering
of the same obligation lives in ``ui/detail.py``, which follows this pane's cursor
and cannot move it. Two surfaces, one cursor, opposite rules about width.

Identity on every row is the session's **task**, qualified by project and, for a
sub-agent, its name. Every root session is called "session"; at twenty sessions the
old queue read "session" on six rows of eight. The fix that landed for the rail's
cards did not generalise here on its own, because the inbox had only ever been
looked at with seven sessions in one project.
"""

from __future__ import annotations

import functools
import math
import os
import re
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, assert_never

from imgui_bundle import imgui

from .. import launchrequest, region, worktree
from ..addresses import role_name
from ..bridge import Bridge
from ..command import (
    COMMAND_TAG,
    Command,
    CommandId,
    CommandState,
    Refused,
    Survivor,
    Withdrawn,
)
from ..commandrun import environment_changes, kill_line, look_line
from ..commandtext import visible
from ..effects import peer_identity, peer_text
from ..gate import park
from ..gate.diff import DiffText, diff_line_kind
from ..gate.rows import command_shown, edited_provenance, is_edit, raised_decision
from ..gate.tools import PEER_MESSAGE_TOOL, states_provenance
from ..intents import (
    AbandonedCallAcknowledged,
    HeldMailDismissed,
    PeerQuestionDismissed,
    WakeChainReleased,
)
from ..model import (
    AbandonCause,
    AbandonedCall,
    AgentRecord,
    AgentState,
    ApprovalNeeded,
    ByHand,
    CallAbandoned,
    CheckInDue,
    CommandOwed,
    Decision,
    DecisionOwed,
    Edit,
    HoldKind,
    InPlace,
    LaunchSpec,
    NewClone,
    NewWorktree,
    NodeId,
    NoRepositoriesFound,
    Obligation,
    PeerMailHeld,
    PeerQuestionUnanswered,
    PendingApproval,
    ProjectRules,
    QuestionPending,
    ReadAgain,
    Remedy,
    RequestedClone,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
    RequestRung,
    SessionFailed,
    Snapshot,
    TranscriptPresence,
    TrustDirectory,
    WakeChainHeld,
    wait_said,
)
from ..theme import OBLIGATION_GLYPH, STATE_GLYPH, P, hint_colour
from ..transcript import Transcript
from ..writematch import (
    CarriesNone,
    CarriesOut,
    DiffersFrom,
    open_write_requests,
    parked_match,
    parked_task_match,
    write_match,
)
from . import command_view, decision_view, projects, review, typeset, widgets
from .author_views import AuthorViews
from .compose import INBOX_BOX, ComposeState, reply_box, said_why, wants_send
from .focus import FocusState
from .widgets import (
    author_text,
    ellipsis,
    ellipsis_by,
    flat_line,
    format_elapsed,
    help_mark,
    multiline_input,
    one_line,
)

# Column origins, measured from the row's left edge. Fixed zones with each field
# ellipsized into its own, rather than laid out with same_line(): letting the fields
# push each other along means a long agent name shifts the wait time under the
# summary, and the summary is the column being scanned down.
_X_GLYPH = 10.0
_X_TITLE = 34.0
_X_QUALIFIER = 254.0
_X_WAIT_END = 458.0
_X_SUMMARY = 476.0

_TITLE_W = _X_QUALIFIER - _X_TITLE - 10.0

# How much of a turn's prose the expanded question row previews in ImGui's own
# text. The box is a fixed 110px, so this only has to be comfortably more than fits.
_PREVIEW_CHARS = 1200
# The typeset preview: the last whole blocks of the turn that come to about this
# many lines of the prose face at ``_PREVIEW_MEASURE`` characters to the line, in a
# view no taller than that many lines. Ten and not the native box's six: the end of
# a turn is as often a table or a list as a sentence, and six lines of either is
# the head of it. A turn that ends on three lines takes three.
_PREVIEW_LINES = 10
_PREVIEW_MEASURE = 96
_QUALIFIER_W = 150.0

_SMALL_FONT = 12.5

# The two spellings the CLI uses for "start a sub-agent". Both are in
# ``gate.tools.REVIEW``, so both park, and a marker that knew only one would be
# silently absent for half the spawns.
_SPAWN_TOOLS = frozenset({"Agent", "Task"})

_SUFFIX = {1: "st", 2: "nd", 3: "rd"}

# The tallest an expanded approval's body gets, in lines of the UI font: the diff
# child's height and a typeset document's cap, so a row costs the queue no more
# under either renderer. A diff the library draws is this many of its own rows,
# under the lines its header says, which are set above it.
_BODY_LINES = 24.0

# The typeset views this pane holds between frames, keyed ``(obligation.key, part)``.
#
# Module-level because ``draw`` is handed no presentation-state object of this
# pane's own: ``review.ReviewState`` is shared with DETAIL -- which draws the same
# parked call in the same frame and must not share a view with this pane, because a
# view holds one scroll position and one origin -- and hanging it on either would
# mean editing a file this pane does not own. Pruned in ``draw`` by the obligations
# still in the queue, the rule ``ReviewState.prune`` applies to everything else
# remembered about an approval.
_VIEWS = typeset.ViewCache()
_VIEW_PARTS = ("diff", "body", "arguments", "preview")

# The parts last made for a view, beside what they were made from, under the view's
# key and pruned with it. Kept because the seam's body classifier reads every line
# of its text, and because a tuple handed to ``typeset.document`` again unchanged
# is compared by identity and not part by part.
_PARTS: dict[Hashable, tuple[object, tuple[typeset.Part, ...]]] = {}

# The preview last cut for a question row, beside the length of the transcript it
# was cut from and where its turn started, under the view's key and pruned with it.
# A transcript is append-only, so a length that has not moved is bytes that have
# not; a turn opened by a prompt sent mid-turn opens where that turn ended, and
# writes nothing, so the start is read as well.
_PREVIEWS: dict[Hashable, tuple[tuple[int, int], int, str]] = {}

# The width of the widest row of a diff, beside the lines it was measured over,
# under the view's key and pruned with it: every row of a whole-file Write is
# measured once and not once a frame.
_WIDTHS: dict[Hashable, tuple[object, float]] = {}

# What a diff drawn as a pane's own rows holds that cannot be seen, as the
# sentence said over those rows (``hidden_in_rows``), beside the unified string
# it was read from, under the view's key and pruned with it: the string is as
# long as the change, and it is read once and not once a frame.
_HIDDEN: dict[Hashable, tuple[str | None, str | None]] = {}

# The bodies the operator asked to have set whole, past the bound ``_typeset_body``
# puts on one, by the view's key and pruned with it.
_WHOLE: set[Hashable] = set()

_NO_DIFF = "no diff for this call - arguments:"
_WITHHELD = "shown as the agent sent it - approve sends YOUR EDIT, which differs"
_WITHHELD_UNPARSED = (
    "shown as the agent sent it - YOUR EDIT is not a JSON object, so approve sends"
    " nothing until it parses"
)
_NOT_ON_SCREEN = "the body above is not on screen - approve is held until it is"

# The bus tools' names as the CLI spells them. ``gate/tools.py`` owns the spelling and
# keeps it private; tests/test_inbox_typeset.py fails if these two drift from it.
_POST_CONCERN = "mcp__pptmstr__post_concern"
_DECLARE_TASK = "mcp__pptmstr__declare_task"

# Calls whose substance is prose rather than a file change: for each, the argument
# that is the prose and the arguments that head it, in reading order. Any argument
# named in neither place is still shown, after these -- see ``describe``.
#
# **The one table.** DETAIL reads which argument is prose from here
# (``prose_argument``), so a call cannot be prose in its row and a literal beside it.
#
# An argument is here when its tool says it is text somebody writes for a reader,
# and each is as its tool's schema has it:
#
# - the bus's ``body`` and ``detail`` (``pptmstr.bus``) and a spawn's ``prompt``;
# - ``ExitPlanMode.plan``, the plan file's markdown, with the file's path;
# - ``SendMessage.message``, "Plain text message content" -- or an object, for the
#   protocol messages, which is then a field like any other value not a string;
# - ``TaskCreate.description``, "What needs to be done", and ``TaskUpdate``'s;
# - ``WebFetch.prompt``, "The prompt to run on the fetched content".
#
# Nothing promises any of them is *markdown*, the bus's included, which is why what
# each is read as is ``typeset.prose_parts``' answer and not this table's.
#
# Never here: an argument that is acted on character for character -- a command, a
# file's content, an edit's strings, a pattern, a path, a URL, a query. A markdown
# reading of ``rm *tmp and old*`` draws no stars.
#
# ``AskUserQuestion`` is not here either: its text is a list of questions each
# with options, not one argument, and is set as the structure it is.
#
# A declaration's provenance (``channel``, ``re``, ``inside_charter``) heads it
# beside the title, when it is given: on a reviewed rung it is what the operator
# judges a peer's request on, and the row's summary carries its mark and channel
# (``gate.park.summarize``).
DESCRIBED: dict[str, tuple[str, tuple[str, ...]]] = {
    _POST_CONCERN: ("body", ("to", "subject", "task_id")),
    _DECLARE_TASK: (
        "detail",
        ("task_id", "title", "channel", "re", "inside_charter", "depends_on", "touches"),
    ),
    "Agent": ("prompt", ("subagent_type", "description")),
    "Task": ("prompt", ("subagent_type", "description")),
    "ExitPlanMode": ("plan", ("planFilePath",)),
    "SendMessage": ("message", ("to", "summary")),
    "TaskCreate": ("description", ("subject", "activeForm")),
    "TaskUpdate": ("description", ("taskId", "subject", "status")),
    "WebFetch": ("prompt", ("url",)),
}
assert _SPAWN_TOOLS <= DESCRIBED.keys()
# Every argument name a described tool declares: the bound on the field column
# (``_field_column``), taken from the tables and never from a call.
_KNOWN_FIELDS = frozenset(name for prose, fields in DESCRIBED.values() for name in (prose, *fields))
_LIST_FIELDS = frozenset({"depends_on", "touches"})

# Where a field's value starts, from the left edge of the block, at the least. A
# block whose longest name is wider at the size being drawn moves its values past
# that name (``_field_column``).
_X_FIELD_VALUE = 120.0


@dataclass
class InboxActions:
    """
    What the expanded row can do. Passed in so this pane touches no session object
    and no event loop -- everything leaves through the Bridge or the pool, on the
    thread that owns them.
    """

    send: Callable[[NodeId, str], None]
    interrupt: Callable[[NodeId], None]
    close: Callable[[NodeId], None]
    dismiss: Callable[[NodeId], None]
    # task, model, cwd, template. The template is carried rather than defaulted:
    # dropping it turns a retry of a team session into a solo one, and nothing on
    # screen would say so.
    relaunch: Callable[[LaunchSpec], None]
    # Bring a session to the front: the cursor on it and its conversation in
    # view. None, for a caller with no layout to bring, draws the button dead.
    go_to: Callable[[NodeId], None] | None = None
    # Open the resume form for a session that is not running, as its card's
    # "Resume…" does. None draws the button dead.
    resume: Callable[[NodeId], None] | None = None


@dataclass(frozen=True, slots=True)
class CommandRows:
    """
    What a break-glass command's row is drawn with that no snapshot holds.

    One value for the inbox and for DETAIL, so the two cannot be handed
    different drafts, shells or clocks.

    ``shell`` and ``stripped_env`` are what the caller found once, at startup
    (``commandrun.shell_for``, ``commandrun.environment_changes``); the
    directory is each session's own and is read off its record (``where``),
    and so is what is taken out of the environment because of that directory.
    ``now`` is the WALL clock: a command's times are written to its files and
    read by another process, so they are not on the frame's monotonic one.

    ``wired`` is whether the three presses reach anything. While it is False
    the row says so and every control on it is drawn disabled: a press that
    armed, confirmed and then did nothing would be a run the operator believed
    they had started.

    ``unrecorded`` is why a command's record is not on disk, in the caller's
    words, for each command that has such a reason. ``restored`` are the
    commands that came from a file and not from an agent in this window: a
    file does not say whether the asker read the result.

    ``on_check`` is the press that has a command left running unsupervised
    looked for again; None draws no such button. ``checked`` is what the last
    look at each found, in the caller's words. ``on_release`` is the second
    press of 'release' on such a command, which lets go of the session it
    holds and signals nothing; None draws no such button.
    """

    state: command_view.CommandViewState
    shell: str | None
    stripped_env: tuple[str, ...]
    actions: command_view.Actions
    now: float
    wired: bool = False
    unrecorded: Mapping[CommandId, str] = field(default_factory=dict)
    restored: AbstractSet[CommandId] = frozenset()
    on_check: Callable[[CommandId], None] | None = None
    checked: Mapping[CommandId, str] = field(default_factory=dict)
    on_release: Callable[[CommandId], None] | None = None


# What a command's row says above its body while ``CommandRows.wired`` is False.
NOT_WIRED = (
    "not wired in this build: nothing here can run, refuse or cancel a command yet."
    " the controls below are drawn and answer nothing"
)
# What stands where the body would be for a caller that handed no ``CommandRows``.
NO_COMMAND_ROWS = "this pane was given nothing to draw a command with"
# Ahead of why a command's record is not on disk.
UNRECORDED = "not recorded on disk - "
# What a session with no directory on its record is said to run in.
NO_DIRECTORY = "(this session's record names no directory)"


# Ahead of a command's summary on its queue row, by how it stands. A Bash
# approval's row is the command; this one is too, said to run outside.
OUTSIDE = "outside the sandbox · "
RUNNING_OUTSIDE = "running outside the sandbox · "
CANCEL_ASKED = "cancel asked · "
UNSUPERVISED = "STILL RUNNING, unsupervised · "


def command_summary(command: Command) -> str:
    """
    A command's queue row: ``gate.park.summarize`` of it as a Bash call, which
    is how a Bash approval's row is made, behind how it stands. The string is
    the one that would run or is running.

    Not ``CommandOwed.summary``, which the store composes from structure alone
    and the digest and the rail read: on this row the command is drawn as a
    Bash command is, through ``commandtext.visible`` and flattened, and the
    row's body has it whole.
    """
    run = command.run
    said = park.summarize("Bash", {"command": command.asked if run is None else run.text})
    if command.unsupervised is not None:
        return UNSUPERVISED + said
    if run is None:
        return OUTSIDE + said
    stopping = CANCEL_ASKED if command.stop_asked_at is not None else ""
    return RUNNING_OUTSIDE + stopping + said


def row_summary(obligation: Obligation) -> str:
    """
    The summary column of a queue row: a command's own (``command_summary``),
    and the store's for every other kind.
    """
    if isinstance(obligation, CommandOwed):
        return command_summary(obligation.command)
    return obligation.summary


def summary_shown(obligation: Obligation, width_px: float) -> str:
    """
    The summary column as drawn in ``width_px``: ``row_summary`` clipped from
    the right, except on a parked call across a link, whose row says the lead
    it reaches ahead of its subject (``PendingApproval.summary_peer``). There
    the description is cut first, in place, so the subject after it is whole
    while the row has room for it beside the description's ellipsis; only past
    that is the row clipped from the right, and the subject with it.
    """
    text = row_summary(obligation)
    span = obligation.approval.summary_peer if isinstance(obligation, ApprovalNeeded) else None
    if span is None or _text_w(text) <= width_px:
        return ellipsis(text, width_px)
    before, peer, after = text[: span[0]], text[span[0] : span[1]], text[span[1] :]
    room = width_px - _text_w(before) - _text_w(after)
    if room >= _text_w("…"):
        return before + ellipsis_by(peer, room, _text_w) + after
    return ellipsis(text, width_px)


def _text_w(text: str) -> float:
    return float(imgui.calc_text_size(text).x)


def command_role(snap: Snapshot, command: Command) -> str:
    """What to call a command's asker: its role on its own session's board."""
    return role_name(snap, command.asker, command.session_id)


def where(snap: Snapshot, rows: CommandRows, command: Command) -> command_view.Where:
    """
    What ``command`` would be run by and in: the caller's shell, and the
    directory on the record of the session it was asked in.

    The session's and not the asker's own: a sub-agent has no directory apart
    from its session's, and the session's is where the runner starts the shell.

    What is taken out of the environment is the caller's list and then what
    that directory adds to it (``_taken_out_for``): a search-path entry inside
    the directory is one the runner drops for this session and for no other.
    """
    root = snap.nodes.get((command.session_id, None))
    cwd = root.cwd if root is not None else None
    added = _taken_out_for(cwd, int(rows.now // _DIRECTORY_LOOK_S)) if cwd else ()
    return command_view.Where(
        shell=rows.shell,
        cwd=cwd or NO_DIRECTORY,
        stripped_env=rows.stripped_env + added,
        home=os.path.expanduser("~"),
    )


# How long one look at a session's directory stands, in seconds of the wall
# clock. The look follows the links of every search-path entry, which is a
# read of the disk and not something to do sixty times a second; a link made
# since the last one is on the row within this long.
_DIRECTORY_LOOK_S = 2.0


@functools.lru_cache(maxsize=16)
def _taken_out_for(cwd: str, stamp: int) -> tuple[str, ...]:
    """
    What ``commandrun.environment`` takes out for a command run in ``cwd``
    that it would not take out anywhere: the lines ``environment_changes``
    has with the directory and not without it. **Reads the disk.**

    ``stamp`` is only the cache's: the answer is kept until it changes
    (``_DIRECTORY_LOOK_S``).
    """
    anywhere = set(environment_changes())
    return tuple(line for line in environment_changes(cwd=cwd) if line not in anywhere)


def unrecorded_line(rows: CommandRows | None, command: Command) -> str | None:
    """
    What to say of a command whose record did not reach the disk, or None. On
    one line: the reason is the caller's and may quote an error.
    """
    if rows is None or command.id not in rows.unrecorded:
        return None
    return one_line(f"{UNRECORDED}{rows.unrecorded[command.id]}")


# Nothing on disk says which process holds a command, so this window cannot
# tell a command orphaned by a pptmstr that died from one a second window is
# running and bounding right now. The row is worded to be true of both.
HELD_ELSEWHERE = (
    "if another pptmstr window is running this session, the command is that window's,"
    " and its timeout and its cancel are there: check there before you kill anything."
)

# The button that has a command left running unsupervised looked for again.
CHECK_AGAIN = "check again"
COPY_KILL = "copy the kill line"
COPY_LOOK = "copy the ps line"

# The one line that says what holds the session and the two ways out of it.
WAYS_OUT = (
    f"this holds its session: no other command runs here until it ends ('{CHECK_AGAIN}')"
    " or you release the session"
)
# The two presses that let go of the session, and what stands between them.
RELEASE = "release session..."
CONFIRM_RELEASE = "release - leave it running"
RELEASE_ARMED = "release? nothing is signalled; it runs on, unwatched"
RELEASE_HELP_TITLE = "Releasing a session"
RELEASE_HELP = (
    "A command found running with no pptmstr holding it keeps its session from"
    " running any other command. Two things end that: its processes ending, which"
    f" '{CHECK_AGAIN}' sees, or you releasing the session.",
    "Releasing sends no signal to anything. What was running keeps running, as"
    " you, with nothing of pptmstr's bounding or watching it. Use it for a command"
    " meant to leave something running, such as a server.",
    "The command's record keeps that you released it and how many of its processes"
    " were found at the last look; released.json beside it keeps the line that"
    " shows them. It is not looked for again, and its asker is told.",
)


def survivor_lines(left: Survivor) -> tuple[str, ...]:
    """
    What the row of a command left running unsupervised says above its body.
    Every word is this pane's and every number is from the record and from
    ``/proc``: nothing an agent or a program wrote.

    The two command lines are by themselves, so that each can be read, and
    copied, exactly.

    With the shell there, what is counted is its session and what is said of
    the processes outside it (``Survivor.escaped``) is one more line. With
    the shell gone nothing is its session's by the number alone, and every
    count is of processes that carry the command's tag.
    """
    if not left.shell:
        return _leaderless_lines(left)
    count = f"{left.members} process{'' if left.members == 1 else 'es'}"
    outside = len(left.escaped)
    escaped = (
        (
            f"{outside} more process{'' if outside == 1 else 'es'} of it"
            f" {'is' if outside == 1 else 'are'} alive OUTSIDE that session (pid"
            f" {_pids(left.escaped)}): started with its {COMMAND_TAG} in"
            f" {'its' if outside == 1 else 'their'} environment, after its shell. No"
            " pptmstr ends a process that has left the session; the two lines below"
            " name them too, a whole process group only where every process in it"
            " carries that variable.",
        )
        if outside
        else ()
    )
    return (
        "STILL RUNNING, UNSUPERVISED.",
        f"a pptmstr started this command and no end of it is on record. The session"
        f" its shell leads (pid {left.pid}) still has {count}. This"
        " window does not hold it: no timeout and no cancel of this window's applies,"
        " and it has your credentials and network for as long as it runs.",
        HELD_ELSEWHERE,
        *escaped,
        "to see every process in that session, and that it is this command:",
        look_line(left),
        "to end it, by every process group found in that session:",
        kill_line(left),
        WAYS_OUT,
    )


# How many pids a sentence of a row names. The two command lines name them all.
_MAX_PIDS_SAID = 8


def _pids(pids: tuple[int, ...]) -> str:
    shown = ", ".join(str(pid) for pid in pids[:_MAX_PIDS_SAID])
    more = len(pids) - _MAX_PIDS_SAID
    return shown if more <= 0 else f"{shown} and {more} more"


def _leaderless_lines(left: Survivor) -> tuple[str, ...]:
    """
    ``survivor_lines`` for a command whose shell is gone: what is alive is
    known by the tag in its environment and by nothing else.
    """
    count = f"{left.alive} process{'' if left.alive == 1 else 'es'}"
    where = []
    if left.marked:
        where.append(f"{len(left.marked)} in the session it led")
    if left.escaped:
        where.append(f"{len(left.escaped)} outside it (pid {_pids(left.escaped)})")
    unread = (
        (
            f"{left.unread} more process{'' if left.unread == 1 else 'es'} in that session"
            f" number could not be read - {'it runs' if left.unread == 1 else 'they run'}"
            " as another user, as under sudo, or with an empty environment, as under"
            " env -i - and"
            f" {'is' if left.unread == 1 else 'are'} NOT named below: pptmstr cannot tell"
            f" whether {'it is' if left.unread == 1 else 'they are'} this command's.",
        )
        if left.unread
        else ()
    )
    return (
        "STILL RUNNING, UNSUPERVISED.",
        f"a pptmstr started this command and no end of it is on record. Its shell (pid"
        f" {left.pid}) is gone, and {count} started with its {COMMAND_TAG} in the"
        f" environment, after that shell and in this boot, {'is' if left.alive == 1 else 'are'}"
        f" alive: {' and '.join(where)}. This window does not hold"
        f" {'it' if left.alive == 1 else 'them'}: no timeout and no cancel of this window's"
        " applies, and what runs has your credentials and network for as long as it runs.",
        HELD_ELSEWHERE,
        *unread,
        f"to see {'it' if left.alive == 1 else 'them'}, and that this is the command:",
        look_line(left),
        "to end what carries that variable - a whole process group only where every"
        " process in it does, single processes otherwise:",
        kill_line(left),
        "a process of this command that was started with its environment emptied (env -i,"
        " sudo) is not found this way and is not named.",
        WAYS_OUT,
    )


def _clicked(label: str) -> bool:
    """
    A small button that answers the mouse and nothing else, as every button on
    a command's row does (``command_view``): with keyboard navigation on, Space
    and Enter press a focused button, and no key acts on this row.
    """
    return bool(widgets.small_button(label)) and bool(
        imgui.is_mouse_released(imgui.MouseButton_.left)
    )


def _release(
    rows: CommandRows, command_id: CommandId, on_release: Callable[[CommandId], None], live: bool
) -> None:
    """
    'release', as the command row's run is pressed: the first press arms, a
    confirmation replaces it, and that answers only after
    ``command_view.ARM_DELAY_S`` and only to a mouse release. Dead in a copy
    that is not live, so an armed press has one place to land.
    """
    state = rows.state
    if not live:
        imgui.begin_disabled()
    if isinstance(state.armed(command_id), command_view.Releasing):
        imgui.text_colored(P.warn.vec4, RELEASE_ARMED)
        if command_view._clicked(command_view.BACK):
            state.pending = None
        imgui.same_line()
        if command_view._second_press(state, CONFIRM_RELEASE):
            on_release(command_id)
            state.pending = None
    else:
        if command_view._first_press(state, RELEASE):
            command_view._arm(state, command_view.Releasing(command_id))
        help_mark(f"release:{command_id}", RELEASE_HELP_TITLE, RELEASE_HELP)
    if not live:
        imgui.end_disabled()


def _survivor(rows: CommandRows, command: Command, left: Survivor, live: bool) -> None:
    lines = survivor_lines(left)
    imgui.push_id(f"survivor:{command.id}")
    imgui.push_text_wrap_pos(0.0)
    for index, line in enumerate(lines):
        if line in (look_line(left), kill_line(left)):
            imgui.indent()
            imgui.text_unformatted(line)
            imgui.unindent()
        else:
            imgui.text_colored((P.danger if index < 3 else P.warn).vec4, line)
    said = rows.checked.get(command.id)
    if said is not None:
        imgui.text_colored(P.warn.vec4, one_line(said))
    # Copying is not acting, so these two answer in DETAIL's dead copy as well.
    if _clicked(COPY_LOOK):
        imgui.set_clipboard_text(look_line(left))
    imgui.same_line()
    if _clicked(COPY_KILL):
        imgui.set_clipboard_text(kill_line(left))
    if rows.on_check is not None:
        imgui.same_line()
        if not live:
            imgui.begin_disabled()
        if _clicked(CHECK_AGAIN):
            rows.on_check(command.id)
        if not live:
            imgui.end_disabled()
    if rows.on_release is not None:
        _release(rows, command.id, rows.on_release, live)
    imgui.pop_text_wrap_pos()
    imgui.pop_id()
    imgui.separator()


def draw_command(
    snap: Snapshot,
    rows: CommandRows | None,
    command: Command,
    *,
    wrap: bool = True,
    enabled: bool = True,
    pane: typeset.Pane | None = None,
) -> None:
    """
    The body of a command that owes a row, through ``command_view`` and
    through nothing else: no text of the command, of its asker or of a program
    is drawn by this pane.

    One thing is said above that body, in this pane's own words: for a
    command left running unsupervised, that it is, and the two lines that find
    and end it (``survivor_lines``); the body under it is the ended command's,
    which offers nothing to press and says the same of how it stands.

    A row the operator has not opened (``CommandViewState.is_open``) gets
    neither: ``command_view.draw_row`` draws its closed lines, which say how
    it stands, and nothing of the command.

    ``enabled`` False draws the same body with no button and no box of the
    command's own, and the survivor's dead. DETAIL passes it: the row is where
    the operator acts, and two copies of one armed press would be two places a
    second press could land.
    """
    if rows is None:
        imgui.text_disabled(NO_COMMAND_ROWS)
        return
    if not rows.wired:
        imgui.text_colored(P.warn.vec4, NOT_WIRED)
    unrecorded = unrecorded_line(rows, command)
    if unrecorded is not None:
        imgui.text_colored(P.warn.vec4, unrecorded)
    live = enabled and rows.wired
    left = command.unsupervised
    if left is not None and rows.state.is_open(command.id):
        _survivor(rows, command, left, live)
    if not live:
        imgui.begin_disabled()
    command_view.draw_row(
        rows.state,
        command,
        role=command_role(snap, command),
        where=where(snap, rows, command),
        actions=rows.actions,
        now=rows.now,
        wrap=wrap,
        among=among(snap, rows, command),
        restored=command.id in rows.restored,
        presses=enabled,
        snap=snap,
        pane=pane,
    )
    if not live:
        imgui.end_disabled()


def attend(
    snap: Snapshot,
    focus: FocusState,
    state: review.ReviewState,
    decisions: decision_view.DecisionState,
    commands: CommandRows | None,
) -> None:
    """
    Once per frame, by the one pane the operator acts from -- this one, or
    DETAIL where this one is not on screen (``review.queue_on_screen``) -- and
    before any decision or command is drawn: what lets go of a draft's armed
    press and closes a command's row when the cursor has left it, or when the
    acting pane went a frame without being drawn (``CommandViewState.attend``),
    and what opens the command under the cursor on ``OPEN_KEY``.
    """
    current = focus.obligation(snap)
    decisions.attend(snap, current.decision.id if isinstance(current, DecisionOwed) else None)
    if commands is not None:
        commands.state.attend(
            snap.commands,
            current.command.id if isinstance(current, CommandOwed) else None,
            int(imgui.get_frame_count()),
        )
        if isinstance(current, CommandOwed) and _open_key(state):
            commands.state.open(current.command.id, float(imgui.get_time()))


def among(snap: Snapshot, rows: CommandRows, command: Command) -> command_view.Among:
    """
    Where ``command`` stands among its session's and among its asker's: which
    of each it is, counted from one in the order they were asked, how many
    others of its asker's are still only asked, and whether it was asked a
    moment ago.
    """
    session = sorted(
        (c for c in snap.commands.values() if c.session_id == command.session_id),
        key=lambda c: (c.asked_at, c.id),
    )
    same = [c for c in session if c.asker == command.asker]

    def place(among: list[Command]) -> int:
        return 1 + next((i for i, c in enumerate(among) if c.id == command.id), len(among))

    return command_view.Among(
        in_session=place(session),
        ordinal=place(same),
        others_waiting=sum(1 for c in same if c.id != command.id and c.state is CommandState.ASKED),
        new=command_view.is_new(command, rows.now),
    )


# What follows what left, in the mark a departed row leaves.
NOTHING_UNDER_THE_CURSOR = (
    "nothing is open in its place and the cursor is on no row: j, k or a click on a" " row moves it"
)


def departure_line(snap: Snapshot, left: Obligation, now: float = 0.0) -> str:
    """
    What to say of the row that went from under the cursor, in this pane's
    words: what it was, whose, and -- where the snapshot still says -- why it
    is gone. Nothing its agent wrote is in it.

    ``now`` is the wall clock, read only by a command's own account of how it
    ended.
    """
    role = one_line(role_name(snap, left.node, left.node[0]))
    match left:
        case CommandOwed():
            tail = command_view.id_tail(left.command.id)
            went = _command_went(snap, left, now)
            return f"the command you were reading - {tail} from {role} - {went}"
        case ApprovalNeeded():
            tool = one_line(left.approval.tool_name)
            return (
                f"the approval you were on - {tool} from {role} - is no longer waiting:"
                " it was answered, or its agent ended"
            )
        case QuestionPending():
            return f"the turn you were on - {role} waiting for a reply - is no longer waiting"
        case SessionFailed():
            return f"the failed session you were on - {role} - is no longer in the queue"
        case DecisionOwed():
            return (
                f"the decision you were on - {one_line(left.decision.id)} from {role} - is no"
                " longer waiting: it was answered, dismissed or withdrawn"
            )
        case WakeChainHeld():
            return (
                f"the held wake you were on - #{one_line(left.channel)} for {role} - is no"
                " longer held: you released it or acted on the link, the lead read its"
                " mail, its session ended or was resumed, or the link closed"
            )
        case PeerQuestionUnanswered():
            return (
                f"the unanswered question you were on - #{one_line(left.channel)} for {role}"
                " - is no longer shown: it was answered, or its asker withdrew it, or its"
                " link closed, or its session was resumed before the age, or you dismissed it"
            )
        case PeerMailHeld():
            return (
                f"the held mail you were on - #{one_line(left.channel)} for {role} - is no"
                " longer held: it was handed over, or its link closed, or you dismissed it"
            )
        case CheckInDue():
            return (
                f"the check-in you were on - #{one_line(left.channel)} - is no longer due:"
                " its pause was renewed or lifted, or its link closed"
            )
        case CallAbandoned():
            tool = one_line(left.call.approval.tool_name)
            return f"the abandoned call you were on - {tool} from {role} - was acknowledged"
        case _:
            assert_never(left)


def _command_went(snap: Snapshot, left: CommandOwed, now: float) -> str:
    current = snap.commands.get(left.command.id)
    if current is None:
        return "is no longer on record"
    end = current.end
    if end is None:
        return "is no longer in the queue"
    if isinstance(end.outcome, Withdrawn):
        if end.outcome.stop_reason is not None:
            # The lead's act and not the asker's (``command.Withdrawn.stop_reason``).
            return (
                "was withdrawn when the lead stopped its asker: nothing ran. The lead's "
                f"reason: {one_line(end.outcome.stop_reason)}"
            )
        return "was withdrawn by its asker: nothing ran"
    if isinstance(end.outcome, Refused):
        return "was refused by you: nothing ran"
    return f"has ended: {command_view.row_state(current, now).text}"


def _departed(snap: Snapshot, left: Obligation, now: float) -> None:
    """
    The mark a row leaves where it was when it goes from under the cursor
    (``focus.OnDeparted``): what left, in the frame an open row has, and
    nothing to press.
    """
    imgui.push_text_wrap_pos(0.0)
    imgui.begin_group()
    imgui.indent(10.0)
    imgui.text_colored(P.danger.vec4, departure_line(snap, left, now))
    imgui.text_colored(P.warn.vec4, NOTHING_UNDER_THE_CURSOR)
    imgui.unindent(10.0)
    imgui.end_group()
    imgui.pop_text_wrap_pos()
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    draw = imgui.get_window_draw_list()
    draw.add_rect_filled(low, imgui.ImVec2(low.x + 3.0, high.y), P.focus.u32)
    imgui.spacing()


def _small() -> None:
    imgui.push_font(None, _SMALL_FONT)


def _normal() -> None:
    imgui.pop_font()


def draw(
    snap: Snapshot,
    focus: FocusState,
    state: review.ReviewState,
    compose: ComposeState,
    bridge: Bridge,
    actions: InboxActions,
    now: float,
    wrap: bool = True,
    *,
    decisions: decision_view.DecisionState,
    commands: CommandRows | None = None,
) -> None:
    """
    Build the inbox from one snapshot. Never reads the store.

    ``decisions`` is required. A default would be a fresh one each frame, which
    is an answer box that forgets what was typed into it.

    ``commands`` is None for a caller with nothing to draw a command with, and
    then a command's row says so where its body would be. No default stands in
    for it: a state made here each frame would forget an edit, and a shell
    looked for here would be looked for sixty times a second.
    """
    state.prune({p.id for p in snap.approvals})
    compose.prune(snap)
    if len(_VIEWS) or _PARTS or _PREVIEWS or _WIDTHS or _HIDDEN or _WHOLE:
        live = {(o.key, part) for o in snap.needs_you for part in _VIEW_PARTS}
        _VIEWS.prune(live)
        for stale in _PARTS.keys() - live:
            del _PARTS[stale]
        for stale in _PREVIEWS.keys() - live:
            del _PREVIEWS[stale]
        for stale in _WIDTHS.keys() - live:
            del _WIDTHS[stale]
        for stale in _HIDDEN.keys() - live:
            del _HIDDEN[stale]
        _WHOLE.intersection_update(live)
    # With the other two, ahead of every early return: the frame on which the last
    # decision is answered is one with an empty queue.
    attend(snap, focus, state, decisions, commands)
    current = focus.obligation(snap)
    # What left from under the cursor is said in every state the pane has,
    # ahead of the two that return early: an empty queue is where the last row
    # to leave leaves from.
    gone = focus.departed
    where_gone = gone.position(snap) if gone is not None else None
    wall = commands.now if commands is not None else 0.0

    # Before the empty-queue branch, and the ordering is the whole distinction.
    # ``_zero_state`` answers "a fleet exists and owes you nothing"; this answers
    # "there is no fleet". An early return is what makes them mutually exclusive
    # structurally rather than by the two conditions happening to disagree -- an
    # empty node table also implies an empty ``needs_you``, so a later check would
    # be reachable only by luck of ordering.
    #
    # ``nodes`` rather than ``order``, though ``store.nodes._preorder`` makes the two
    # equivalent: it re-attaches orphans at the root specifically so nothing in the
    # node table can be missing from the walk, and the lengths are therefore always
    # equal. ``nodes`` is asked anyway because it is the primary fact and ``order``
    # is a projection of it. If that recovery ever regressed, keying on the
    # projection would put the no-fleet line over a live fleet -- silently, and
    # over exactly the orphaned sub-agent that was carrying a pending approval.
    #
    # Note this is *not* the same question as ``_zero_state``'s "is anything live":
    # a fleet of five crashed sessions is not an empty application. Those sessions
    # still need to be seen and dismissed, and they keep the queue's empty state.
    #
    # "No fleet" is no session that ran in this window and is still on it
    # (``ran_here``). Closed cards recalled at startup are in the node table from
    # the first frame, and a session the operator removed stays in it, so the
    # table alone would retire the no-fleet state for every user with a history and
    # ``_zero_state`` would count sessions that never ran. The queue is asked as
    # well because the two are no longer the same fact by construction: whatever
    # is owed is drawn, whoever owes it.
    if not snap.needs_you and not ran_here(snap):
        if gone is not None:
            _departed(snap, gone.left, wall)
        _no_fleet()
        return

    if not snap.needs_you:
        if gone is not None:
            _departed(snap, gone.left, wall)
        _zero_state(snap, now)
        return

    imgui.spacing()
    _header(snap, current, now, held=state.hold.held)
    imgui.separator()
    imgui.spacing()

    for index, obligation in enumerate(snap.needs_you):
        # Asked of the cursor again at each row: a click on a row above this
        # one has already moved it, and the mark goes with that click.
        if gone is not None and focus.departed is gone and index == where_gone:
            # Where the row was, ahead of the one that took its position.
            _departed(snap, gone.left, wall)
        _row(
            snap,
            focus,
            state,
            compose,
            bridge,
            actions,
            decisions,
            obligation=obligation,
            expanded=current is not None and obligation.key == current.key,
            now=now,
            wrap=wrap,
            commands=commands,
        )
    if gone is not None and focus.departed is gone and where_gone == len(snap.needs_you):
        _departed(snap, gone.left, wall)

    _batch_controls(snap, focus, state, bridge)


def ran_here(snap: Snapshot) -> tuple[AgentRecord, ...]:
    """
    Every agent that ran in this window and whose session is on the fleet.

    Leaves out a root recalled from its session file (``AgentRecord.recalled``),
    which is a card and not a run, and every record of a session the operator
    took off the fleet (``Snapshot.off_fleet``).
    """
    off = {sid for sid in {nid[0] for nid in snap.nodes} if snap.off_fleet(sid)}
    return tuple(
        rec for nid, rec in snap.nodes.items() if rec.recalled is None and nid[0] not in off
    )


def run_total(snap: Snapshot) -> str:
    """
    The last line of the empty queue: how many agents ran here, and what this
    process has spent.

    **The two halves count different sets, and the line says so when they
    differ.** The count is ``ran_here``: what the operator can see. The spend is
    every record's, a removed session's included, because it was spent in this
    process and a total that fell when a card was removed would be a running
    cost that goes down. A recalled record adds nothing to either: its usage is
    zero and its file's estimate is not this run's (``model.Recalled``).
    """
    shown = ran_here(snap)
    removed = sum(1 for rec in snap.nodes.values() if rec.recalled is None) - len(shown)
    spend = sum(rec.usage.total_cost_usd for rec in snap.nodes.values())
    extra = f", {removed} more removed from the fleet" if removed else ""
    return f"{len(shown)} agents this run{extra} · ${spend:,.2f}"


def _header(snap: Snapshot, current: Obligation | None, now: float, *, held: bool) -> None:
    """
    How many, how long, and what the keyboard does on the open row.

    The third is a sentence, and the pane is as narrow as the operator docks it.
    Where it fits it rides the count's line. Where it does not it takes the lines
    under it, wrapped at the pane's edge: it is the only thing on screen that says
    why a key did nothing, and a window clips what runs past it without a mark.
    """
    oldest = format_elapsed(now - min(o.since for o in snap.needs_you))
    imgui.text_colored(P.state_awaiting.vec4, f"{len(snap.needs_you)} need you")
    imgui.same_line()
    imgui.text_disabled(f"· oldest {oldest}")

    hint = KEYS_HELD if held else header_hint(current)
    imgui.same_line()
    if imgui.calc_text_size(f"· {hint}").x <= imgui.get_content_region_avail().x:
        hint = f"· {hint}"
    else:
        # Ends the count's line where it stands, at the height it already has.
        imgui.new_line()
    imgui.push_text_wrap_pos(0.0)
    if held:
        imgui.text_colored(P.warn.vec4, hint)
    else:
        imgui.text_disabled(hint)
    imgui.pop_text_wrap_pos()


# What the header says while ``review.Hold`` has the shortcuts off. It is the only
# thing on screen that explains a dead ``a``, so it names both ways out.
KEYS_HELD = "keys are off: you were typing in a box · esc or a click turns them back on"


# The one key that is not about the row, said after whatever the row's own keys
# are: it opens the menu of the card the cursor's session has in FLEET
# (``app.CARD_MENU_KEY``, which a test holds this letter to).
MENU_KEY_HINT = "m opens the session's controls"


def keys_hint(current: Obligation | None) -> str:
    """
    What the keyboard does on the row under the cursor.

    Per kind, because the header sits above whichever row is open: "a approve"
    over a decision says a key will answer it, and no key does. Closed by
    ``assert_never`` so a sixth kind is asked what it accepts.
    """
    match current:
        case None:
            return "j/k move"
        case ApprovalNeeded():
            return "j/k move · a approve · r reject · e edit"
        case QuestionPending():
            return "j/k move · reply in the box: Ctrl+Enter sends · no other key acts here"
        case SessionFailed():
            return "j/k move · retry or dismiss with the buttons: no key acts here"
        case DecisionOwed():
            return (
                "j/k move · answer in the box · send and dismiss are buttons,"
                " two presses each: no key acts here"
            )
        case CommandOwed():
            return COMMAND_KEYS
        case WakeChainHeld():
            return "j/k move · go to the lead or wake them with the buttons: no key acts here"
        case PeerQuestionUnanswered():
            return (
                "j/k move · go to or resume the lead, or dismiss, with the buttons: no key"
                " acts here"
            )
        case PeerMailHeld():
            return "j/k move · go to the lead or dismiss with the buttons: no key acts here"
        case CheckInDue():
            return "j/k move · go to the lead with the button: no key acts here"
        case CallAbandoned():
            return "j/k move · go to the session or acknowledge with the buttons: no key acts here"
        case _:
            assert_never(current)


# Over a command's row. One key opens it and none does more: no key runs,
# refuses, edits or cancels a command. Each of those is a button that answers a
# mouse release and nothing else, and run and cancel take two.
COMMAND_KEYS = (
    "j/k move · o or a click on the row opens it · no key acts on a command: its"
    " buttons take the mouse, and run and cancel take two presses"
)

# Opens the command row the cursor is on. A bare letter, as every key that acts
# on what the cursor is on is, and one that ``review.SHORTCUTS``, the card
# menu and the layout keys do not use. Not Enter: that is a layout key, and it
# is what keyboard navigation presses a focused button with.
OPEN_KEY = imgui.Key.o


def _open_key(state: review.ReviewState) -> bool:
    """
    Whether this frame carries the operator's ``OPEN_KEY`` as a shortcut and
    not as prose: ``review.Hold`` let the frame's keys through, no widget has
    the keyboard, no popup is up to take it, and no modifier is down.

    ``Hold.free`` is this frame's answer: the application steps the hold
    before any pane draws. A popup is asked about here because the hold is not
    stepped while a card's menu is open, and ``free`` is then an older frame's.
    """
    io = imgui.get_io()
    if not state.hold.free or io.want_capture_keyboard or io.want_text_input:
        return False
    if io.key_ctrl or io.key_alt or io.key_super:
        return False
    anywhere = int(imgui.PopupFlags_.any_popup_id) | int(imgui.PopupFlags_.any_popup_level)
    if imgui.is_popup_open("", anywhere):
        return False
    return bool(imgui.is_key_pressed(OPEN_KEY, False))


def header_hint(current: Obligation | None) -> str:
    """
    The header's sentence while the keys are on: what they do on the open row
    (``keys_hint``), and then the key that opens the session's controls, which
    is the same on every row and is no row's own.
    """
    return f"{keys_hint(current)} · {MENU_KEY_HINT}"


def identity(snap: Snapshot, obligation: Obligation) -> tuple[str, str]:
    """
    The two strings that say whose obligation this is.

    Title identifies, qualifier disambiguates. A sub-agent's parked call belongs to
    the sub-agent but is only findable via the session that spawned it, so the
    session's task is the headline and the sub-agent's name rides alongside it.

    Public because DETAIL heads its pane with the same two strings. One rule, in the
    pane that owns the queue -- two panes naming the same obligation differently is
    a small version of the defect the single cursor exists to prevent.
    """
    session: NodeId = (obligation.node[0], None)
    root = snap.nodes.get(session)
    node = snap.nodes.get(obligation.node)
    # Both are drawn, and both come from fields held as they arrived (a task and a
    # directory are relaunched with): made drawable here, once, for every caller.
    title = author_text(root.task if root else "") or "session"
    project = author_text(projects.project_key(root.cwd if root else None))
    if obligation.node == session:
        return title, project
    sub = (node.agent_type if node else None) or "sub-agent"
    return title, f"{project} / {sub}"


def channel_marker(snap: Snapshot, obligation: Obligation) -> str | None:
    """
    For a decision raised on a channel between leads, the channel and whether
    its answer crosses the link (``decision_view.channel_marker``). None for
    every other obligation, and for a decision with no channel.

    Public for the reason ``identity`` is: DETAIL's header carries the same
    string, so the row and the pane cannot disagree about who reads an answer.
    """
    if not isinstance(obligation, DecisionOwed):
        return None
    return decision_view.channel_marker(snap, obligation.decision)


def spawn_marker(snap: Snapshot, obligation: Obligation) -> str | None:
    """
    Where a pending spawn sits in its session's fleet, and how much of that fleet is
    running. ``None`` for every obligation that is not a spawn.

    The row this qualifies reads ``spawn builder: <description>``, which is a
    reasonable thing to say yes to twelve times in a row while nobody ever decides
    to run twelve. ``gate.park.summarize`` cannot supply the number -- it is pure,
    and is handed a tool name and its arguments and nothing else -- so the shell
    renders it from the snapshot it already holds.

    **The ordinal.** ``len(fleet) + (spawns queued ahead of this one) + 1``, where
    the fleet is every descendant record of the session and "ahead" is position in
    ``snap.approvals``, which is ordered by how long each has waited. The second
    term is what makes the number honest while the board is still being built: an
    approval nobody has answered has no ``AgentRecord`` yet, so a lead that issues
    three ``Agent`` calls in one breath parks three rows that the record count alone
    would call the first sub-agent three times.

    **The live count.** Fleet members that are not terminal. A queued spawn is not
    running -- it is what the operator is being asked about -- so the two numbers
    move independently, and a session whose sub-agents have all finished reads
    ``4th sub-agent · 0 running``. Terminality is the whole predicate here because
    the question is "is it still working": ``_zero_state`` below spells FAILED out
    separately for a different question, and ``rail._density`` deliberately files a
    crashed agent as blocked rather than ended because a crash is an obligation.

    Scoped to ``obligation.node[0]``. The store holds every session at once, so a
    fleet-wide count would tell the operator about work they are not being asked to
    consent to.
    """
    if not isinstance(obligation, ApprovalNeeded):
        return None
    pending = obligation.approval
    if pending.tool_name not in _SPAWN_TOOLS:
        return None

    session = pending.node[0]
    fleet = snap.subagents_of((session, None))
    queued = [p.id for p in snap.approvals if p.tool_name in _SPAWN_TOOLS and p.node[0] == session]
    ahead = queued.index(pending.id) if pending.id in queued else 0
    running = sum(1 for rec in fleet if not rec.state.is_terminal)
    return f"{_ordinal(len(fleet) + ahead + 1)} sub-agent · {running} running"


# The headline's short form of ``review.MARKED``. The whole sentence stays in the
# expanded body; this is what a collapsed row carries, so a batch approve never sends
# a marked call whose row says nothing about it.
MARKED_MARKER = "marked read-only by you"


def marked_marker(state: review.ReviewState, obligation: Obligation) -> str | None:
    """
    ``MARKED_MARKER`` for an approval whose tool the operator marked read-only
    (``review.marked_read_only``). None for every other obligation.
    """
    if not isinstance(obligation, ApprovalNeeded):
        return None
    return MARKED_MARKER if review.marked_line(state, obligation.approval) is not None else None


def _ordinal(n: int) -> str:
    # 11th, 12th and 13th are the exceptions the last digit gets wrong.
    suffix = "th" if n % 100 in (11, 12, 13) else _SUFFIX.get(n % 10, "th")
    return f"{n}{suffix}"


def _row(
    snap: Snapshot,
    focus: FocusState,
    state: review.ReviewState,
    compose: ComposeState,
    bridge: Bridge,
    actions: InboxActions,
    decisions: decision_view.DecisionState,
    *,
    obligation: Obligation,
    expanded: bool,
    now: float,
    wrap: bool = True,
    commands: CommandRows | None = None,
) -> None:
    draw = imgui.get_window_draw_list()
    line_h = imgui.get_text_line_height_with_spacing()
    colour = P.obligation(obligation.kind)

    imgui.push_id(obligation.key)
    origin = imgui.get_cursor_screen_pos()
    width = imgui.get_content_region_avail().x
    imgui.invisible_button("##row", imgui.ImVec2(max(width, 40.0), line_h + 6.0))
    hovered = imgui.is_item_hovered()
    if imgui.is_item_clicked():
        focus.to_obligation(obligation)
        if isinstance(obligation, CommandOwed) and commands is not None:
            # The click is on this row, so it is this command that opens.
            commands.state.open(obligation.command.id, float(imgui.get_time()))

    lo = imgui.ImVec2(origin.x, origin.y)
    hi = imgui.ImVec2(origin.x + width, origin.y + line_h + 6.0)
    if expanded or hovered:
        draw.add_rect_filled(lo, hi, P.panel_alt.u32)
    if expanded:
        draw.add_rect(lo, hi, P.focus.u32, 0.0, 2.0)
        draw.add_rect_filled(lo, imgui.ImVec2(lo.x + 3.0, hi.y), P.focus.u32)

    title, qualifier = identity(snap, obligation)

    imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + _X_GLYPH, origin.y + 3.0))
    imgui.text_colored(colour.vec4, OBLIGATION_GLYPH[obligation.kind])

    imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + _X_TITLE, origin.y + 3.0))
    imgui.text_colored(P.text_strong.vec4, ellipsis(title, _TITLE_W))

    _small()
    imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + _X_QUALIFIER, origin.y + 5.0))
    imgui.text_colored(P.text_dim.vec4, ellipsis(qualifier, _QUALIFIER_W))
    _normal()

    # The only number here that gets worse on its own, and the queue's sort key.
    wait = format_elapsed(now - obligation.since)
    imgui.set_cursor_screen_pos(
        imgui.ImVec2(origin.x + _X_WAIT_END - imgui.calc_text_size(wait).x, origin.y + 3.0)
    )
    imgui.text_colored(colour.vec4, wait)

    # The marker goes in the summary zone, ahead of the summary, for two reasons.
    # It is the only zone whose width is "whatever the window has left" rather than
    # a fixed slot, so a string that varies in length can live in it without moving
    # any other field along (see the column comment above). And it is the column
    # being scanned, which is where a running total has to be if it is going to
    # change the decision the row is asking for. Accent rather than warn: it is a
    # live value, not an alarm, and the threshold at which twelve becomes too many
    # is the operator's to hold, not this pane's.
    summary_x = _X_SUMMARY
    marker = spawn_marker(snap, obligation)
    if marker is not None:
        imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + summary_x, origin.y + 3.0))
        imgui.text_colored(P.accent.vec4, marker)
        summary_x += imgui.calc_text_size(marker).x + 10.0
    # Warn and not accent: who reads the answer is a fact the summary does not
    # carry, and a decision with no channel draws nothing here.
    channel = channel_marker(snap, obligation)
    if channel is not None:
        imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + summary_x, origin.y + 3.0))
        imgui.text_colored(P.warn.vec4, channel)
        summary_x += imgui.calc_text_size(channel).x + 10.0
    # Accent, as in the expanded body. The summary gives up the width: what the call
    # does is one click away, and that a batch would send it is not.
    marked = marked_marker(state, obligation)
    if marked is not None:
        imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + summary_x, origin.y + 3.0))
        imgui.text_colored(P.accent.vec4, marked)
        summary_x += imgui.calc_text_size(marked).x + 10.0

    imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x + summary_x, origin.y + 3.0))
    imgui.text_colored(P.text.vec4, summary_shown(obligation, max(width - summary_x - 12.0, 40.0)))

    imgui.set_cursor_screen_pos(imgui.ImVec2(origin.x, hi.y))

    if expanded:
        imgui.indent(10.0)
        match obligation:
            case ApprovalNeeded():
                # Its connector's last reading, for a connector call (connectors R5).
                said = review.parked_connector_line(snap, obligation.approval, now)
                if said is not None:
                    imgui.text_colored((P.warn if said.down else P.text_dim).vec4, said.text)
                # Why a batch would send this connector call: the operator's marking.
                marked = review.marked_line(state, obligation.approval)
                if marked is not None:
                    imgui.text_colored(P.accent.vec4, marked)
                write_request(snap, obligation.approval, state.edits.get(obligation.approval.id))
                request_resolution(state, obligation.approval)
                _expand_approval(state, bridge, obligation, wrap=wrap)
            case QuestionPending():
                _expand_question(snap, compose, actions, obligation, wrap=wrap)
            case SessionFailed():
                _expand_failure(snap, actions, obligation)
            case DecisionOwed():
                # Above the body, which scrolls: read whether or not the body is
                # scrolled down to the sources it counts.
                counted = sources_line(obligation.decision)
                if counted is not None:
                    imgui.text_colored(P.accent.vec4, counted)
                decision_view.draw_row(snap, decisions, bridge, obligation, wrap=wrap)
            case CommandOwed():
                draw_command(snap, commands, obligation.command, wrap=wrap, pane=typeset.Pane.INBOX)
            case WakeChainHeld():
                _expand_wake_chain(snap, bridge, actions, obligation)
            case PeerQuestionUnanswered():
                _expand_peer_question(snap, bridge, actions, obligation)
            case PeerMailHeld():
                _expand_peer_held(snap, bridge, actions, obligation)
            case CheckInDue():
                _expand_check_in(snap, actions, obligation)
            case CallAbandoned():
                _expand_abandoned(snap, bridge, actions, obligation)
            case _:
                assert_never(obligation)
        imgui.unindent(10.0)
        imgui.spacing()

    imgui.pop_id()


# Who wrote each line ``write_request_said`` gives: this pane, the requester (behind
# the author bar), the operator (the charter), or the comparison (a diff line).
PANE, WARN, REQUESTER, OPERATOR, DIFF = "pane", "warn", "requester", "operator", "diff"


def sources_line(decision: Decision) -> str | None:
    """
    The line a decision's row says about its ``sources``: how many items it
    rests on that the operator may not have seen, and that DETAIL lists them
    (planning/2026-11-30-decisions-reach-the-operator.md, A.4).

    The count is ``len(sources)``, which the bus files each once, so it is the
    number of lines DETAIL's sources section draws. ``None`` for ``()``, the
    asker's statement that it rests on nothing the operator has not seen, and
    a sentence with no number for a decision raised before the field: a zero
    there would claim a statement the asker never made.
    """
    if decision.sources is None:
        return "raised before sources existed: what it rests on was never recorded"
    count = len(decision.sources)
    if not count:
        return None
    if count == 1:
        return "rests on 1 item you may not have seen — DETAIL lists it"
    return f"rests on {count} items you may not have seen — DETAIL lists them"


def write_request_said(
    snap: Snapshot, pending: PendingApproval, draft: str | None = None
) -> list[tuple[str, str]]:
    """
    What a parked call's row says about the write requests open for its session
    (planning/2026-11-20-a-lead-that-writes-outward.md, R4), as (who, text): which
    one it carries out, which it differs from and how, or that it carries out none;
    then that request's ``expects`` and ``approver`` as its requester wrote them,
    and its link's charter as the operator typed it. Empty for a session with no
    open request: the row is as it was.

    **It never says a call carries a request out unless the request's text is in
    the call byte for byte** (``writematch.write_match``), and ``approver`` is
    labelled as approving nothing: the approve below is the only approval.

    A request for a session is matched on its ``task`` alone and only when it
    equals the request's text whole (``writematch.task_match``, S14).

    ``draft``, the operator's kept edit, is what approve sends, so for every
    tool the match is of the draft's arguments, said "as edited", and of the
    call as sent only when no edit is kept. A draft that does not parse sends
    nothing, and the row says no match for it.
    """
    session = review.is_session_request(pending)
    edited: dict[str, object] | None = None
    if draft is not None:
        edited = review.parse_edit(draft)
        if edited is None:
            return (
                []
                if not open_write_requests(snap, pending.node[0])
                else [(PANE, "the edit is not valid JSON, so no write request is matched")]
            )
    if session:
        match = parked_task_match(snap, pending, edited)
    elif edited is not None:
        match = write_match(open_write_requests(snap, pending.node[0]), edited)
    else:
        match = parked_match(snap, pending)
    if match is None:
        return []
    edit = "as edited, " if edited is not None else ""
    if isinstance(match, CarriesNone):
        if session:
            return [(PANE, f"{edit}task is the text of no write request open for this session")]
        return [(PANE, f"{edit}carries out no write request open for this session")]
    request = match.request
    assert request.write is not None
    peer = peer_text(peer_identity(snap, request.sender[0]), title_chars=0, project=False)
    link = snap.channels.get(request.link or "")
    on = f"#{one_line(request.channel or '')}"
    said: list[tuple[str, str]]
    if isinstance(match, CarriesOut) and session:
        said = [(PANE, f"{edit}task identical to {request.id} from the lead of {peer} on {on}")]
    elif isinstance(match, CarriesOut):
        said = [
            (
                PANE,
                f"{edit}carries out {request.id} from the lead of {peer} on {on}; text identical",
            )
        ]
    elif session:
        assert isinstance(match, DiffersFrom)
        said = [
            (
                WARN,
                f"{edit}task differs from {request.id} from the lead of {peer} on {on}: "
                "the brief this request carries is not the write request's text. The "
                "difference, the write request first:",
            ),
            *((DIFF, line) for line in match.diff),
        ]
    else:
        assert isinstance(match, DiffersFrom)
        said = [
            (
                WARN,
                f"{edit}differs from {request.id} from the lead of {peer} on {on}: the text this "
                "call carries is not the request's. The difference, the request first:",
            ),
            *((DIFF, line) for line in match.diff),
        ]
    said += [
        (PANE, "what the requester expects to hold, re-read live before writing:"),
        (REQUESTER, request.write.expects),
        (PANE, "approver, as the requester wrote it -- shown only, it approves nothing:"),
        (REQUESTER, request.write.approver),
    ]
    if link is not None and link.charter.strip():
        said += [
            (PANE, f"the charter of {on}, as the operator typed it:"),
            (OPERATOR, link.charter),
        ]
    return said


def request_links_said(
    snap: Snapshot, pending: PendingApproval, draft: str | None = None
) -> list[tuple[str, str]]:
    """
    The peer each link of a parked ``request_session`` reaches, as (who, text)
    in ``write_request_said``'s terms: "link #steward → session 8d938753, card
    ...; made as #feat-x-1a2b3c". Empty for every other call.

    A link's name is the requester's, and was read as the peer itself; so each
    is resolved here, in ``snap``, by ``launchrequest.resolve_links`` -- what the
    release asks of the store -- for the kept edit ``draft`` when it parses,
    since that is what approve sends, with the agent's own arguments, as a pane
    may read them (``PendingApproval.args``), as what it wrote. The peer is
    named as every lead is told it (``lead_named``). A link that cannot be made
    is one warning in the refusal's whole words, which are the operator's to
    read: approve would start nothing.
    """
    if not review.is_session_request(pending):
        return []
    edited = review.parse_edit(draft) if draft is not None else None
    args = edited if edited is not None else pending.args
    named = launchrequest.links_stated(args.get("links"))
    if isinstance(named, str):
        return [(WARN, f"links: approve would start nothing: {visible(named)}")]
    branch = args.get("branch")
    links = launchrequest.resolve_links(
        named,
        snap=snap,
        requester=pending.node[0],
        request_id=pending.id,
        branch=branch.strip() if isinstance(branch, str) else "",
        written=launchrequest.links_written(pending.args),
    )
    if isinstance(links, launchrequest.LinksRefused):
        return [
            (WARN, f"links: approve would start nothing as they stand: {visible(links.detail)}")
        ]
    entries = (launchrequest.Itself(),) if named is None else named
    said: list[tuple[str, str]] = []
    for entry, link in zip(entries, links, strict=True):
        match entry:
            case launchrequest.Itself():
                through = f"{launchrequest.SELF} (the requester)"
            case launchrequest.ByLink(name=name):
                through = f"#{name}"
            case launchrequest.ToSession():
                through = "added on this row"
            case _:
                assert_never(entry)
        said.append(
            (
                PANE,
                f"link {through} → {lead_named(snap, link.link.peer)}; made as "
                f"#{link.link.name}",
            )
        )
    return said


# The typeset views of the inbox row's write-request texts. DETAIL draws the same
# request in the same frame and holds its own (``detail._REQUESTERS``): one set to
# a pane and never shared between panes (``typeset``'s rule).
_REQUESTERS = AuthorViews()


def write_request(snap: Snapshot, pending: PendingApproval, draft: str | None = None) -> None:
    """
    ``draw_write_request`` for the inbox row: a requester's text is a document
    where ``typeset.enabled(Pane.INBOX)`` this frame.
    """
    draw_write_request(
        snap, pending, draft, _REQUESTERS, typeset_on=typeset.enabled(typeset.Pane.INBOX)
    )


def draw_write_request(
    snap: Snapshot,
    pending: PendingApproval,
    draft: str | None,
    requesters: AuthorViews,
    *,
    typeset_on: bool,
) -> None:
    """
    ``write_request_said``, drawn: each hand in its own colour, a requester's text
    behind the author bar, then the peer each link of a request for a session
    reaches (``request_links_said``). The inbox row and DETAIL both draw it, with
    the kept edit as ``draft``.

    A requester's text is a typeset document behind the same bar when
    ``typeset_on`` -- the caller's own pane is typeset this frame, which each pane
    asks for itself -- held in that pane's ``requesters``, and ImGui's text
    otherwise.
    """
    said = write_request_said(snap, pending, draft)
    said += request_links_said(snap, pending, draft)
    for index, (who, text) in enumerate(said):
        match who:
            case "requester":
                requesters.draw((pending.id, index), text, typeset_on=typeset_on)
            case "operator":
                imgui.text_colored(P.text.vec4, author_text(text))
            case "diff":
                imgui.text_colored(P.text_dim.vec4, visible(text))
            case "warn":
                _warning(text)
            case _:
                imgui.text_colored(P.text_dim.vec4, text)


def request_said(
    pending: PendingApproval,
    draft: str | None = None,
    state: review.ReviewState | None = None,
) -> list[tuple[str, str]]:
    """
    What a request for a session's row says of what pptmstr resolved it to
    when it parked (S11), as (who, text) in ``write_request_said``'s terms.
    Empty for every other call.

    The rung it runs under and whether it is sandboxed (``runs_said``), second,
    for the operator's kept edit ``draft`` when there is one, since that is
    what approve sends. Then what its committed project settings will deny
    (``project_rules_said``), so the approve is not where it is learned.

    The placed path and the base commit, pinned at park, so a commit the
    requester makes while it waits does not change what is approved; the main
    repository, **shown as a claim**, since for a linked worktree it is what the
    requester's own ``.git`` names and nobody typed it; that the session can
    write that repository's git directory (``git_reach_said``); the checkout it is
    made from, **shown as the operator's to judge**, since the requester chose
    it whether it named it as ``repo`` or left it to its own directory -- and the
    pane reads no argument to tell which (tests/test_drawable.py); and that
    uncommitted changes are asked only after the approve. A hold is said in its own words,
    and ``review.withheld`` holds the approve on it. Paths are drawn through
    ``visible``: they are the disk's and the requester's, not this program's.

    Given ``state``, what is said is ``review.request_reading``'s: once the
    operator's edit names another ``repo``, the reading of that checkout, and
    until there is one, that it is being read and approve is held. Without it,
    the reading taken at park.
    """
    if not review.is_session_request(pending):
        return []
    resolved = pending.resolved if state is None else review.request_reading(state, pending)
    if isinstance(resolved, review.Rereading):
        where = "the requester's own directory" if resolved.repo is None else visible(resolved.repo)
        doing = (
            "being read now"
            if resolved.asked
            else "read when approve is pressed or the editor is closed"
        )
        if not resolved.repo_edited:
            doing = (
                "being read again now"
                if resolved.asked
                else "read again when approve is pressed or the editor is closed"
            )
            said = [
                (
                    WARN,
                    f"request edited: it is {doing}, and approve is held until this "
                    "row shows what it resolves to",
                )
            ]
        else:
            said = [
                (
                    WARN,
                    f"repo edited to {where}: that checkout is {doing}, and approve is "
                    "held until this row shows what it resolves to",
                )
            ]
        # The rung the draft asks for is pure to say, so it is said while the rest
        # is read: from the park's reading of the requester, as before any re-read.
        if isinstance(pending.resolved, RequestedWorktree | RequestedClone | RequestedInPlace):
            said.append(runs_said(pending.resolved.rung, draft))
        return said
    if isinstance(resolved, RequestHeld):
        stood = held_said(resolved)
        for remedy in remedies_said(pending, state, resolved):
            stood.extend(remedy.lines)
        return stood
    if isinstance(resolved, NewWorktree | NewClone | InPlace):
        return plan_lines(resolved, draft)
    return [
        (
            WARN,
            "no worktree was read for this request when it parked: approving it starts nothing",
        )
    ]


def held_said(held: RequestHeld) -> list[tuple[str, str]]:
    """
    What a held request's row says of the hold, above its remedies' plans
    (``remedies_said``): the hold in its own words, and the way forward when it is
    done elsewhere (``_way_forward``).
    """
    said = [(WARN, f"starts nothing as it stands, and approve is held: {visible(held.reason)}")]
    way = _way_forward(held.remedy)
    if way is not None:
        said.append((PANE, way))
    return said


def worktree_said(resolved: NewWorktree, draft: str | None) -> list[tuple[str, str]]:
    """
    What approving a request as a new worktree does, as (who, text) lines: the one line
    first (``plan_said``); the checkout git runs in, **the operator's to judge**; the
    rung and whether it is sandboxed (``runs_said``) and what its committed project
    settings will deny (``project_rules_said``); the base; the main repository **as
    the requester's checkout claims it**, and that the session can write its git
    directory (``git_reach_said``); and whether uncommitted changes were asked.
    """
    runs = (
        runs_said(resolved.rung, draft)
        if isinstance(resolved, RequestedWorktree)
        else (
            WARN,
            "the rung it runs under and whether it is sandboxed were not measured "
            "when it parked",
        )
    )
    rules = (
        project_rules_said(resolved.project_rules)
        if isinstance(resolved, RequestedWorktree)
        else [
            (
                WARN,
                "what its committed project settings will deny was not read when it parked",
            )
        ]
    )
    named = resolved.base_ref is not None
    return [
        plan_said(resolved, runs),
        (
            WARN,
            (
                "git runs in the main repository, yours to judge: "
                if named
                else "made from the checkout the requester chose, yours to judge: "
            )
            + visible(resolved.run_in),
        ),
        runs,
        *rules,
        (
            PANE,
            (
                f"the base is pinned: {visible(resolved.base_ref or '')} was that commit in "
                "the main repository when it parked, so nothing made since moves it"
                if named
                else "the base is read from the checkout's HEAD when it parked; a commit made "
                "since refuses the launch rather than moving the base"
            ),
        ),
        (
            WARN,
            f"main repository, as the requester's checkout claims it: "
            f"{visible(resolved.main_root)}",
        ),
        git_reach_said(resolved.main_root),
        (
            PANE,
            (
                "no checkout's HEAD or uncommitted changes are asked: the base is the "
                "pinned commit"
                if named
                else "the checkout had no uncommitted changes to tracked files when it "
                "parked; they are asked again after approve, and hold the launch then"
            ),
        ),
    ]


def plan_lines(plan: NewWorktree | NewClone | InPlace, draft: str | None) -> list[tuple[str, str]]:
    """
    Everything a row says of approving ``plan``, as (who, text) lines, the one line
    (``plan_line``) first: ``worktree_said``, ``clone_said`` or ``in_place_said`` by
    the kind of plan. ``draft`` is the operator's kept edit of the call, which can name
    another rung.
    """
    match plan:
        case NewClone():
            return clone_said(plan, draft)
        case InPlace():
            return in_place_said(plan, draft)
        case NewWorktree():
            return worktree_said(plan, draft)
    assert_never(plan)


def plan_line(plan: NewWorktree | NewClone | InPlace) -> tuple[str, str]:
    """
    The one line that says what approving ``plan`` does, as (who, text): the policy
    first, then the repository, the base commit and the placement (a worktree's path, a
    clone's path and the source it copies and where its branch comes back, or the
    directory a session starts in). The first of the plan's own lines (``plan_lines``),
    so a row that offers the plan as a button says what the row of the plan says.
    """
    return plan_lines(plan, None)[0]


@dataclass(frozen=True)
class RemedySaid:
    """
    What a held row says of one of its one-press remedies: the button's ``remedy``, the
    ``plan`` pressing it approves, and the ``lines`` that say that plan, its button's
    label at the head of the first.
    """

    remedy: Edit | TrustDirectory
    plan: NewWorktree | NewClone | InPlace
    lines: tuple[tuple[str, str], ...]


def remedies_said(
    pending: PendingApproval, state: review.ReviewState | None, held: RequestHeld
) -> list[RemedySaid]:
    """
    What the row says of each one-press remedy of ``held`` (``review.remedy_plans``):
    its button's label at the head of the plan's one line, then the rest of what an
    unheld row of that plan says (``plan_lines``) -- the checkout and the main
    repository, the rung, the project settings' rules, what the session can write of
    git and what else its region reaches, the live sessions already in its directory.
    Those buttons edit the call and approve in the one press, so these lines are the
    only place the operator sees what they start; ``review.plan_refusal`` holds the
    press until they have been on screen whole (``request_resolution``).

    Less what the hold's own reason says, which the row draws above them
    (``_said_by_hold``).
    """
    said = []
    for remedy, plan in review.remedy_plans(state, pending, held):
        (who, first), *rest = plan_lines(plan, None)
        told = _said_by_hold(held, plan)
        lines = ((who, f"{remedy.label}: {first}"), *(line for line in rest if line not in told))
        said.append(RemedySaid(remedy, plan, lines))
    return said


def _said_by_hold(
    held: RequestHeld, plan: NewWorktree | NewClone | InPlace
) -> list[tuple[str, str]]:
    """
    The lines of ``plan`` that ``held``'s reason already carries, which a remedy's lines
    do not say again. Matched as the lines themselves, made from ``plan`` here, and never
    as text found in the reason: the reason holds the requester's paths.

    - A clone is offered only by the hold on pptmstr's own repository, and its reason
      says the clone's isolation is unmeasured (``app.CLONE_OFFER``): the clone's M1
      line (``CLONE_M1``).
    - A hold for a directory the operator has not trusted carries what the directory
      reaches whole in its reason (``app._trust_hold``, ``region.reach_text``): the
      repositories found below and the sensitive places (``_region_said``).
    """
    if isinstance(plan, NewClone):
        return [CLONE_M1]
    if held.kind is HoldKind.UNTRUSTED and isinstance(plan, InPlace):
        return _region_said(plan)
    return []


def remedy_plans_said(
    pending: PendingApproval, state: review.ReviewState | None, held: RequestHeld
) -> list[tuple[str, str]]:
    """
    ``remedies_said``' lines, one remedy after another.
    """
    return [line for said in remedies_said(pending, state, held) for line in said.lines]


def clone_said(plan: NewClone, draft: str | None) -> list[tuple[str, str]]:
    """
    What approving a request as a separate clone does, as (who, text) lines: the one
    line first (the policy, the clone's path, the repository it copies, the branch and
    the base commit, where the branch comes back), the rung, the project settings'
    rules, what the clone is, and that what the clone's isolation rests on is
    **unmeasured** (M1, ``CLONE_M1``), which every row of a clone says.

    The source is pptmstr's own repository as pptmstr located it (``app._clone_source``),
    never a string the requester wrote, and is shown as that. The clone has its own
    ``.git`` and its objects are copied, so a session in it cannot write the running
    copy's git directory; what has not been measured is whether it can replace the
    clone's own ``.git`` as a directory entry, which would make a later ``git fetch`` or
    ``git status`` as the operator in the clone run the session's configuration
    (``scripts/verify_worktree_containment.py --only clone``).
    """
    if isinstance(plan, RequestedClone):
        runs = runs_said(plan.rung, draft)
        rules = project_rules_said(plan.project_rules)
    else:
        runs = (
            WARN,
            "the rung it runs under and whether it is sandboxed were not measured "
            "when it parked",
        )
        rules = [
            (WARN, "what its committed project settings will deny was not read when it parked")
        ]
    who, said = runs
    came = "HEAD of the checkout" if plan.base_ref is None else plan.base_ref
    return [
        (
            who,
            f"policy {_policy_said(said)}; will make a separate clone at "
            f"{visible(plan.path)}, a copy of {visible(plan.source)}, on new branch "
            f"{visible(plan.branch)} from {plan.base[:12]} ({visible(came)}); returns by "
            f"{visible(launchrequest.fetch_command(plan.path, plan.branch))}",
        ),
        runs,
        *rules,
        (
            PANE,
            f"{visible(plan.source)} is pptmstr's own repository as pptmstr locates it, "
            "not a path the requester wrote. The clone has its own .git, its objects copied "
            "and shared with nothing, and is registered nowhere in the original: the session "
            "cannot write the running copy's git directory. The branch comes back by "
            f"{visible(launchrequest.fetch_command(plan.path, plan.branch))}, "
            "run in the original, which checks every object it receives, and no plain git "
            "inside the clone",
        ),
        CLONE_M1,
    ]


# The line every row of a clone ends on: what its isolation rests on is unmeasured.
CLONE_M1 = (
    WARN,
    "not measured (M1): whether a contained session can replace the clone's own .git, "
    "which would make the operator's git in the clone run the session's configuration. "
    "Run scripts/verify_worktree_containment.py --only clone before relying on it. The "
    "base is pinned: no checkout's HEAD or uncommitted changes are asked",
)


def _way_forward(remedy: Remedy | None) -> str | None:
    """
    The line a hold's body gives for a remedy that is not a button: what the operator
    does elsewhere (``ByHand``). An ``Edit`` and ``ReadAgain`` are the buttons
    ``approval_controls`` draws, and a hold with none says nothing here, since its
    reason is the requester's to act on.
    """
    if isinstance(remedy, ByHand):
        return f"way forward: {visible(remedy.how)}"
    return None


def plan_said(plan: NewWorktree, runs: tuple[str, str]) -> tuple[str, str]:
    """
    What approving a request does, in one line, as (who, text): the policy, the
    placement path, the repository (``main_root``, **a claim**, as the row says
    beside it), and the base commit and where it came from. Drawn from the plan and
    from ``runs``, ``runs_said``'s line, so it says what the lines around it say and
    cannot be another worktree than theirs. The colour is ``runs``': a session
    sandboxed when its requester is not is a warning.

    **The policy first**, ahead of the paths and the branch, which are as long as the
    disk and the requester make them: on the first line of the wrapped text, whatever
    the pane's width.
    """
    who, said = runs
    policy = _policy_said(said)
    came = "HEAD of the checkout" if plan.base_ref is None else plan.base_ref
    return (
        who,
        f"policy {policy}; will make {visible(plan.path)}, a worktree of "
        f"{visible(plan.main_root)}, on new branch {visible(plan.branch)} from "
        f"{plan.base[:12]} ({visible(came)})",
    )


def _policy_said(runs: str) -> str:
    """The rung and sandbox half of ``runs_said``'s text, for a row's one line."""
    if "runs: " in runs:
        return runs.split("runs: ", 1)[1]
    if runs.startswith("as edited, the request would be refused"):
        return "none, the draft would be refused"
    return "not measured when it parked"


def in_place_said(resolved: InPlace, draft: str | None) -> list[tuple[str, str]]:
    """
    What a request that starts a session in an existing directory says of it
    when it parked, as (who, text) in ``write_request_said``'s terms: no
    worktree is made, so the lines are the directory, what it is to git, its
    ``HEAD`` as a fact and not a pin, the rung and whether it is sandboxed, on
    one line first (``in_place_line``); then the rung, what its project settings
    deny, what the session can write of git and what else its region reaches
    (``in_place_reach_said``), and a warning for each live session already running
    in the directory (``RequestedInPlace.live_here``).
    """
    if isinstance(resolved, RequestedInPlace):
        runs = runs_said(resolved.rung, draft)
        rules = project_rules_said(resolved.project_rules)
        live = resolved.live_here
    else:
        runs = (
            WARN,
            "the rung it runs under and whether it is sandboxed were not measured "
            "when it parked",
        )
        rules = [
            (
                WARN,
                "what its project settings will deny was not read when it parked",
            )
        ]
        live = ()
    said = [in_place_line(resolved, runs), runs, *rules, *in_place_reach_said(resolved)]
    if live:
        named = ", ".join(visible(each) for each in live)
        said.append(
            (
                WARN,
                f"{len(live)} live session{'s' if len(live) != 1 else ''} already "
                f"run{'s' if len(live) == 1 else ''} in this directory ({named}): two "
                "sessions in one directory get no protection from each other. A "
                "worktree instead: ask with a branch, and repo if it is not your own "
                "directory, and no directory",
            )
        )
    said.append(
        (
            PANE,
            "no branch or worktree is made: the session manages its own worktrees. "
            "HEAD is shown as read when it parked, not pinned; the directory's project "
            "settings are read again at the launch",
        )
    )
    return said


def in_place_line(plan: InPlace, runs: tuple[str, str]) -> tuple[str, str]:
    """
    What approving a request with a directory does, in one line, as (who, text):
    the policy with whether it is sandboxed, from ``runs``, first; then the
    directory, what git says it is (a checkout and which kind), and its ``HEAD``
    (``plan_said``'s form of the same line for a worktree).
    """
    who, said = runs
    return (
        who,
        f"policy {_policy_said(said)}; will start a session in {visible(plan.directory)}, "
        f"{_layout_said(plan)}{_head_said(plan)}",
    )


def _layout_said(plan: InPlace) -> str:
    """What git says ``plan``'s directory is, in a few words. **A claim** for a linked worktree."""
    layout = plan.layout
    match layout:
        case worktree.MainCheckout(root=root):
            if root == plan.directory:
                return "the main checkout of its repository"
            return f"inside the main checkout at {visible(root)}"
        case worktree.LinkedWorktree(root=root, main_root=main_root):
            of = f"of {visible(main_root)}, as its .git claims"
            if root == plan.directory:
                return f"a linked worktree {of}"
            return f"inside the linked worktree at {visible(root)} {of}"
        case worktree.NotARepository():
            return "not in a git repository"
        case worktree.Unclassified(reason=reason):
            return f"not placed by git ({visible(reason)})"
    assert_never(layout)


def _head_said(plan: InPlace) -> str:
    """``plan``'s ``HEAD`` as ", HEAD <commit>", or why there is none, or nothing."""
    head = plan.head
    match head:
        case None:
            return ""
        case str():
            return f", HEAD {head[:12]}"
        case worktree.BaseNotACommit():
            return ", HEAD names no commit yet"
        case worktree.GitFailed(detail=detail):
            return f", HEAD could not be read ({visible(detail)})"
    assert_never(head)


def in_place_reach_said(plan: InPlace) -> list[tuple[str, str]]:
    """
    What a session started in ``plan``'s directory can write of git, and what else its
    region reaches, as (who, text) lines, said sandboxed or not.

    First the directory's own repository, by its layout (``_own_repository_said``): in
    a linked worktree the git directory it shares with its main repository; in a main
    checkout the whole working tree and its ``.git``; for a directory in no repository,
    no line, since the first line of the row says so. Being in no repository says
    nothing of what lies below.

    Then the git repositories found below the directory when it parked
    (``RequestedInPlace.repositories``, in ``region.repositories_said``'s words): a
    warning naming them, a warning that the look could not finish, or a plain line
    that none was found and that one put there later is writable too. A plan that
    was not walked says so as a warning. Then each sensitive place the directory is or
    holds (``RequestedInPlace.sensitive``), a warning each. These are the sentences of
    ``region.reach_text``, the text a held request's trust records.
    """
    own = _own_repository_said(plan)
    return [*(() if own is None else (own,)), *_region_said(plan)]


def _region_said(plan: InPlace) -> list[tuple[str, str]]:
    """
    ``in_place_reach_said``'s lines after the directory's own repository: the
    repositories found below it, and each sensitive place it is or holds.
    """
    said: list[tuple[str, str]] = []
    below = plan.repositories if isinstance(plan, RequestedInPlace) else None
    if below is None:
        said.append((WARN, "what git repositories lie below it was not looked for when it parked"))
    else:
        who = PANE if isinstance(below, NoRepositoriesFound) else WARN
        said.append((who, visible(region.repositories_said(plan.directory, below))))
    if isinstance(plan, RequestedInPlace):
        said.extend(
            (WARN, visible(region.sensitive_said(plan.directory, case))) for case in plan.sensitive
        )
    return said


def _own_repository_said(plan: InPlace) -> tuple[str, str] | None:
    """
    What a session started in ``plan``'s directory can write of the repository the
    directory itself is in, as (who, text), or None for one in no repository.
    """
    layout = plan.layout
    match layout:
        case worktree.LinkedWorktree(main_root=main_root):
            return git_reach_said(main_root)
        case worktree.MainCheckout(root=root):
            if root == plan.directory:
                return (
                    WARN,
                    "the session can write this whole checkout, its git directory "
                    f"included, sandboxed or not: {visible(os.path.join(root, '.git'))} "
                    "(refs and HEAD, the index, objects, every worktree's admin "
                    "directory; a sandbox protects hooks/ and config there)",
                )
            return (
                WARN,
                f"the session starts below the checkout at {visible(root)}: what its "
                "Bash can write of that checkout's git directory from here is not "
                "measured",
            )
        case worktree.NotARepository():
            return None
        case worktree.Unclassified():
            return (WARN, "what git governs this directory with is not known")
    assert_never(layout)


# Why an ask rule is a denial here, and what does and does not let a call through.
# The user's own settings load too and are not read by the row, so it says so.
_DENY_RULES_WHY = (
    "Every pptmstr session runs in the CLI's don't-ask mode, so an ask rule refuses "
    "and nobody is asked, and neither the gate nor an approval overrides either kind; "
    "only a commit that removes the rule lets those calls through. Rules in your own "
    "user settings apply too and are not listed here"
)


def project_rules_said(rules: ProjectRules) -> list[tuple[str, str]]:
    """
    What a requested session's committed project settings will deny, as (who,
    text) in ``write_request_said``'s terms: each ask and deny rule with the file
    it is in, why an ask rule is a denial under ``dontAsk`` and what lets a call
    through. One line that the settings carry none when they carry none, so a
    row that lists nothing has still said it looked. Rules and paths are the
    requester's text, drawn through ``visible``.
    """
    listed = [
        f"{visible(rule)} ({kind}, {visible(path)})"
        for kind, entries in (("ask", rules.ask), ("deny", rules.deny))
        for path, rule in entries
    ]
    said: list[tuple[str, str]] = []
    if listed:
        said.append(
            (
                WARN,
                f"this session's project settings will deny: {'; '.join(listed)}. "
                f"{_DENY_RULES_WHY}",
            )
        )
    else:
        said.append(
            (
                PANE,
                "its committed project settings carry no ask or deny rules; rules in "
                "your own user settings apply too and are not listed here",
            )
        )
    return said


def git_reach_said(main_root: str) -> tuple[str, str]:
    """
    What a requested session can write outside its own worktree, as (who, text):
    the git directory it shares with ``main_root``, sandboxed or not.

    A linked worktree shares its main repository's git directory, and the
    sandbox admits it (``launcher.session_writable``); a contained session in
    one was measured moving the main checkout's branch, rewriting its ``HEAD``
    and index, deleting objects and writing another worktree's admin directory
    (``planning/2026-10-07-a-session-can-run-in-its-own-worktree.md`` D2). So
    the approve can grant a reach into a repository the requester itself cannot
    write, and nothing else on the row says it. A warning, unconditionally: an
    unsandboxed session reaches it too.
    """
    shared = os.path.join(main_root, ".git")
    return (
        WARN,
        f"the session can write the main repository's git directory, sandboxed or not: "
        f"{visible(shared)} (refs and HEAD, the index, objects, other worktrees' "
        "admin directories)",
    )


def runs_said(rung: RequestRung, draft: str | None) -> tuple[str, str]:
    """
    The rung a requested session runs under and whether it is sandboxed, as
    (who, text): "runs: autonomous, sandboxed (autonomous needs it)".

    Whether it is sandboxed is ``launchrequest.contained``'s answer, the rule
    the launch applies, and it is the rung's alone (S19): measured at park for
    the call as sent, and asked again here of a kept edit ``draft`` that names
    another rung, which is pure. A draft the handler would refuse says so.

    A warning when the session is sandboxed and its requester is not: an X
    server and a venv interpreter stop working under the sandbox
    (``gate.policy.requires_containment``).
    """
    policy, contained, edit = rung.asked, rung.contained, ""
    edited = review.parse_edit(draft) if draft is not None else None
    if edited is not None:
        asked = launchrequest.stated(edited)
        if isinstance(asked, str):
            return (WARN, f"as edited, the request would be refused at approve: {visible(asked)}")
        if asked.policy is not rung.asked:
            policy, contained = asked.policy, launchrequest.contained(asked)
            edit = "as edited, "
    if not contained:
        return (PANE, f"{edit}runs: {policy.value}, not sandboxed")
    who = PANE if rung.requester_contained else WARN
    return (who, f"{edit}runs: {policy.value}, sandboxed ({policy.value} needs it)")


def request_resolution(state: review.ReviewState, pending: PendingApproval) -> None:
    """
    ``request_said``, drawn, for the operator's kept edit and the reading it
    asked for. The inbox row and DETAIL both draw it, so the two surfaces that
    can approve a request say the same words; both are handed ``state``, so
    neither can leave the edit out.

    With the editor closed, a kept edit of ``repo`` is read here
    (``review.ask_reread``), so the row shows what the approve would launch
    before it is pressed.

    Every line is wrapped to the pane: the paths in them are as long as the disk
    and the requester make them. **A one-press remedy's plan is recorded as shown
    (``ReviewState.plan_shown``, which ``review.plan_refusal`` holds the press on)
    only in a frame that drew every line of it whole** (``_drawn_whole``), its
    button's label and the warnings under it alike: what the press approves is
    those lines, and no other surface says them.
    """
    if not review.is_session_request(pending):
        return
    if state.editing != pending.id:
        review.ask_reread(state, pending)
    reading = review.request_reading(state, pending)
    if not isinstance(reading, RequestHeld):
        for who, text in request_said(pending, state.edits.get(pending.id), state):
            _said_line(who, text)
        return
    for who, text in held_said(reading):
        _said_line(who, text)
    frame = int(imgui.get_frame_count())
    for said in remedies_said(pending, state, reading):
        (who, text), *rest = said.lines
        _said_line(who, text)
        whole = _drawn_whole()
        imgui.indent(12.0)
        for who, text in rest:
            _said_line(who, text)
            whole = _drawn_whole() and whole
        imgui.unindent(12.0)
        if whole:
            state.plan_shown(pending.id, said.remedy.label, said.plan, frame)


def _said_line(who: str, text: str) -> None:
    """
    One of ``request_said``'s lines, wrapped to the pane, in its writer's colour.
    """
    imgui.push_text_wrap_pos(0.0)
    imgui.text_colored((P.warn if who == WARN else P.text_dim).vec4, text)
    imgui.pop_text_wrap_pos()


def _drawn_whole() -> bool:
    """
    Whether the item just drawn lay inside the pane from its left edge to its right:
    within the clip rect it was drawn under, the pane's or one pushed inside it. Text
    wrapped to the pane does, unless the pane is narrower than a glyph or something
    has clipped it narrower than the wrap.

    Across only. A line scrolled above or below the pane's view counts, as a body's
    lines do (``ReviewState.body_shown``): the operator scrolls to it, and the press
    is beneath the body, so a check of the view would hold every row taller than its
    pane.
    """
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    clip = imgui.get_window_draw_list()
    return bool(low.x >= clip.get_clip_rect_min().x and high.x <= clip.get_clip_rect_max().x)


def _expand_approval(
    state: review.ReviewState,
    bridge: Bridge,
    obligation: ApprovalNeeded,
    *,
    wrap: bool = True,
) -> None:
    """
    The diff and the three decisions, at the point in the queue where the call sits.

    This is what removes the second pane: the row *is* the detail, so there is no
    cursor in a diff view that can be pointed at a different agent than the queue's.
    """
    pending = obligation.approval
    # Lines of the body this frame did not put on screen: none, unless the
    # typesetting library stopped under it (``ViewCache.unbuilt``) or the body is
    # past the bound and its end has not been asked for (``_unset_tail``).
    unset = 0

    if state.editing == pending.id:
        # The draft, in ImGui's own input and all of it: ``unset`` stays zero.
        editor(state, pending, wrap=wrap)
    else:
        # Both above the body under either renderer: the native one is also what is
        # drawn when the faces did not load.
        if edit_withheld(state, pending):
            _warning(withheld_notice(state.edits[pending.id]))
            # The row above shows the provenance as the agent stated it, and the
            # board keeps what the draft states, less any charter mark.
            dropped = edit_provenance(state, pending)
            if dropped is not None:
                _warning(dropped)
        # The gate predicts this from its own read of the file at park time; the
        # tool is what decides, on the file as it is when the call runs.
        #
        if pending.shown_args is not None:
            _warning(review.ESCAPED)
        for reason in refusals(pending):
            _warning(f"may not apply: {reason}")
        for said in shown_as_new(pending.texts):
            _warning(said)
        draw_raised_decision(pending)
        if typeset.enabled(typeset.Pane.INBOX):
            unset = _typeset_body(state, pending, obligation.key)
        else:
            _native_body(state, pending, obligation.key)
    # What every approve path is answered from (``review.withheld``), the keys'
    # on the next frame and this row's own button on this one.
    state.body_shown(review.INBOX, pending.id, unset, int(imgui.get_frame_count()))
    approval_controls(state, bridge, pending, unset)


# The ink of each line of a parked decision's block (``gate.rows.DecisionLine``):
# the asker's words in the body ink, this tool's headings and notes apart from them.
DECISION_INK = {"heading": "text_dim", "said": "text", "note": "accent", "refused": "warn"}


def draw_raised_decision(pending: PendingApproval) -> None:
    """
    A parked ``raise_decision`` laid out as the operator will be asked it
    (``gate.rows.raised_decision``), under a "decision" heading; nothing for
    any other call. The row draws it above the body, which still lists every
    argument uncut, so approving from here shows what DETAIL shows.

    Wrapped and not clipped, unlike the rest of the row: every line is a text
    being approved, and the asker's words are kept whole by the gate.
    """
    laid_out = raised_decision(pending.tool_name, pending.args)
    if laid_out is None:
        return
    widgets.section("decision")
    imgui.push_text_wrap_pos(0.0)
    for line in laid_out:
        # indent(0.0) is ImGui's default step, not none.
        step = 12.0 * line.depth
        if step:
            imgui.indent(step)
        imgui.text_colored(getattr(P, DECISION_INK[line.kind]).vec4, line.text)
        if step:
            imgui.unindent(step)
    imgui.pop_text_wrap_pos()
    imgui.spacing()


def approval_controls(
    state: review.ReviewState, bridge: Bridge, pending: PendingApproval, unset: int
) -> None:
    """
    What a parked call is acted on with, under its body: the edit's error, an
    approve that was not sent, the reason, and approve, reject and edit. The
    queue's row draws it, and DETAIL where the row is not on screen, so the two
    are one set of controls and not two (``review.queue_on_screen``).

    ``unset`` is how many lines of the body the pane drawing it did not put on
    screen this frame: approve is not pressable while any are, and
    ``review.resolve`` asks ``review.withheld`` either way.
    """
    imgui.spacing()
    if state.edit_error:
        imgui.text_colored(P.danger.vec4, state.edit_error)
    not_sent = review.refusal_for(state, pending.id)
    if not_sent is not None:
        _warning(not_sent)

    if state.focus_reason:
        imgui.set_keyboard_focus_here()
        state.focus_reason = False
    imgui.set_next_item_width(360.0)
    with hint_colour(imgui, dialog=False):
        changed, reason = imgui.input_text_with_hint(
            "##reason", "reason (shown to the agent on reject)", state.reasons.get(pending.id, "")
        )
    if changed:
        state.reasons[pending.id] = reason

    imgui.same_line()
    # Not clickable while this row's body is not on screen, which is the button
    # showing what ``review.resolve`` would answer; the decision is made there,
    # for the click as for the ``a`` key.
    imgui.begin_disabled(unset > 0 or review.approve_held(state, pending))
    if imgui.button("approve"):
        review.resolve(bridge, state, pending, approved=True)
    imgui.end_disabled()
    imgui.same_line()
    if imgui.button("reject"):
        review.resolve(bridge, state, pending, approved=False)
    imgui.same_line()
    if state.editing == pending.id:
        if imgui.button("cancel edit"):
            state.editing = None
            state.edits.pop(pending.id, None)
            state.edit_error = None
            # This frame's reading was of the draft in its editor. With the draft
            # gone approve sends the agent's call, whose body this row has not
            # drawn since: there is no reading of that until the next frame.
            state.bodies.pop(pending.id, None)
            state.whole_since.pop(pending.id, None)
    elif imgui.button("edit"):
        state.editing = pending.id
        state.edits.setdefault(pending.id, review.pretty_args(pending))
    imgui.same_line()
    _small()
    imgui.text_colored(P.text_dim.vec4, "a / r / e")
    _normal()
    if unset > 0:
        _warning(_NOT_ON_SCREEN)
    held = review.approve_line(state, pending)
    if held is not None:
        _held_beside(state, bridge, pending, held)


def _held_beside(
    state: review.ReviewState, bridge: Bridge, pending: PendingApproval, held: review.HeldLine
) -> None:
    """
    Why approve is disabled, in the one line under the buttons, and the way forward
    on the same line: the remedy a hold offers as a button of its own (``Edit``,
    ``ReadAgain``, ``TrustDirectory``), or the words of one that is done elsewhere
    (``ByHand``). A held approve is never disabled with nothing said.
    """
    remedy = held.remedy
    if isinstance(remedy, Edit | ReadAgain | TrustDirectory):
        label = remedy.label
        if imgui.button(f"{visible(label)}##remedy"):
            review.apply_remedy(bridge, state, pending, remedy)
        imgui.same_line()
    other = held.alternative
    if isinstance(other, Edit | ReadAgain | TrustDirectory):
        if imgui.button(f"{visible(other.label)}##alternative"):
            review.apply_remedy(bridge, state, pending, other)
        imgui.same_line()
    text = f"held: {visible(held.text)}"
    if isinstance(remedy, ByHand):
        text += f" -- {visible(remedy.how)}"
    _warning(text)


def _warning(text: str) -> None:
    """
    One line the approver must not miss, wrapped to the pane and not clipped by it.
    """
    imgui.push_text_wrap_pos(0.0)
    imgui.text_colored(P.warn.vec4, text)
    imgui.pop_text_wrap_pos()


def _native_body(state: review.ReviewState, pending: PendingApproval, key: str) -> None:
    """
    What the call would do, in ImGui's own text: its unified diff a line to a row,
    or its arguments. Over the rows, what they hold that cannot be seen
    (``hidden_in_rows``).
    """
    lines = _diff_lines(state, pending)
    if lines:
        view = (key, "diff")
        hidden = hidden_in_rows(view, pending)
        if hidden is not None:
            _warning(hidden)
        _diff_rows(lines, view)
    else:
        _native_arguments(pending)


def hidden_in_rows(view: Hashable, pending: PendingApproval) -> str | None:
    """
    The sentence a pane says over a diff it draws with its own rows, having not
    asked ``typeset.diff`` for it: that the diff holds invisible, bidirectional
    or control characters, and which (``typeset.diff_own_rows_warning``).
    ``None`` for a diff that holds none. For this row and for DETAIL.

    ImGui draws a bidirectional override, a byte-order mark and a C1 control
    with the glyph it draws for a letter its font lacks, and a zero-width space
    as nothing, so the rows alone do not show that one is there.

    **Said only where ``typeset.diff`` was not called for the diff in this
    frame**: handed a diff it gives back to its pane, that says the same
    sentence itself, and a pane saying it as well would say it twice.

    **Asked of the string the rows are made from, which is the store's
    drawable one, and not of the arguments as the agent sent them.** A lone
    surrogate or a NUL is in these rows as ``\\uXXXX``, six characters of
    ASCII that an approver reads, so it is not among what cannot be seen and
    this names neither; the line over a call holding one is the pane's
    ``review.ESCAPED``, which is said where the arguments hold it.

    Read from the unified string once for as long as the record holds that
    string, and not once a frame.
    """
    held = _HIDDEN.get(view)
    if held is None or held[0] is not pending.diff:
        held = _HIDDEN[view] = (pending.diff, typeset.diff_own_rows_warning(pending))
    return held[1]


def _diff_lines(state: review.ReviewState, pending: PendingApproval) -> list[str]:
    """
    The call's unified diff as lines, split once per pending item and not once
    per frame; empty for a call with nothing diff-shaped.

    A whole-file Write produces a diff as long as the file, and re-splitting it
    sixty times a second is work proportional to the change being reviewed --
    backwards, since the large diffs are the ones stared at longest.
    """
    lines = state.diff_lines.get(pending.id)
    if lines is None:
        lines = (pending.diff.splitlines() or [""]) if pending.diff else []
        state.diff_lines[pending.id] = lines
    return lines


def _widest(view: Hashable, lines: Sequence[str]) -> float:
    """
    The width of the widest of ``lines`` in the current font, measured again only
    when ``lines`` is another object: ``_diff_lines`` hands back the same list
    for as long as the call is in the queue.
    """
    held = _WIDTHS.get(view)
    if held is None or held[0] is not lines:
        wide = max((imgui.calc_text_size(line).x for line in lines), default=0.0)
        held = _WIDTHS[view] = (lines, wide)
    return held[1]


def _diff_rows(lines: Sequence[str], view: Hashable) -> None:
    """
    A unified diff a line to a row in ImGui's own text, in a child that fits it
    up to ``_BODY_LINES``. **This pane's own renderer of a diff**: drawn with
    typeset text off, and with it on wherever the library's diff view is not
    (``_typeset_body``).

    A short diff that still needs scrolling is the thing that makes an operator
    stop reading them, so the child is no taller than its lines.

    **A row is not broken, and the child says when one runs past its edge.** The
    wheel scrolls a child sideways whether or not it has a scrollbar, so the end
    of a long row is reachable either way; the scrollbar is what shows there is
    an end to reach, on the row whose approve releases it. It is drawn only when
    a row is wider than the child, and the child is then taller by the bar, so
    that the bar does not cover a line of a diff that otherwise fits.
    """
    line_h = imgui.get_text_line_height_with_spacing()
    style = imgui.get_style()
    inner = imgui.get_content_region_avail().x - 8.0 - 2.0 * style.window_padding.x
    bar = style.scrollbar_size if _widest(view, lines) > inner else 0.0
    body_h = min(_BODY_LINES * line_h, line_h * len(lines) + 10.0 + bar)
    if imgui.begin_child(
        "##body",
        imgui.ImVec2(-8.0, body_h),
        imgui.ChildFlags_.borders,
        imgui.WindowFlags_.horizontal_scrollbar,
    ):
        colours = {
            "add": P.diff_add,
            "remove": P.diff_remove,
            "meta": P.accent,
            "context": P.diff_context,
        }
        clipper = imgui.ListClipper()
        clipper.begin(len(lines))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                line = lines[index]
                # The +/- gutter stays in the text regardless of colour: the
                # non-hue channel is what keeps a diff readable in high
                # contrast and to a colour-deficient operator (6.1).
                imgui.text_colored(colours[diff_line_kind(line)].vec4, line or " ")
        clipper.end()
    imgui.end_child()


def argument_text(value: object) -> str:
    """
    One argument as the approver reads it: a string is itself, never its ``repr``.

    A ``repr`` escapes a command's quotes and folds its line breaks into ``\\n``, so
    what is read is not what would run. Anything that is not a string is its
    ``repr``, and so is a string with nothing visible in it, which would otherwise
    be drawn as nothing at all.
    """
    return value if isinstance(value, str) and value.strip() else repr(value)


def _native_arguments(pending: PendingApproval) -> None:
    """
    The arguments of a call with nothing diff-shaped to show, each wrapped to the
    pane and all of it reachable: the block is as tall as its text up to the body
    cap and scrolls past it.

    No diff is a real answer, not a gap: a Bash command has nothing diff-shaped to
    show, and inventing one would be worse than the args.
    """
    style = imgui.get_style()
    shown = argument_rows(pending.tool_name, pending.args, review.shown_command(pending))
    # Measured at the width the text will have, so that the block is sized by the
    # lines wrapping makes. The scrollbar's width is left out of the measure: it is
    # there only when the text is already taller than the cap.
    inner = max(imgui.get_content_region_avail().x - 8.0 - 2.0 * style.window_padding.x, 40.0)
    tall = imgui.get_text_line_height() + sum(
        style.item_spacing.y + imgui.calc_text_size(text, None, False, inner).y for text in shown
    )
    cap = _BODY_LINES * imgui.get_text_line_height_with_spacing()
    body_h = min(cap, tall + 2.0 * style.window_padding.y)
    if imgui.begin_child("##body", imgui.ImVec2(-8.0, body_h), imgui.ChildFlags_.borders):
        imgui.text_colored(P.text_dim.vec4, _NO_DIFF)
        imgui.push_text_wrap_pos(0.0)
        for text in shown:
            imgui.text_colored(P.text.vec4, text)
        imgui.pop_text_wrap_pos()
    imgui.end_child()


def argument_parts(
    raw_args: Mapping[str, object], tool_name: str | None = None, command: str | None = None
) -> tuple[typeset.Part, ...]:
    """
    A call's arguments as one document: each name dim and tight over its value,
    which is set whitespace-exact and broken to the window at any column. A
    Bash command is ``command`` where it is given (``review.shown_command``)
    and otherwise ``gate.rows.command_shown`` of the value, as on every approval
    surface: broken at the edge, a break the command makes would otherwise be
    one the window made.

    That form for every value and not only a command: an argument of a call this
    pane has no reading for is approved as it is, so none of it may be collapsed
    and none of it may run past the edge of a window that does not scroll sideways.

    **Not the form the seam gives the role** (``typeset.multiline_kind``), under
    which DETAIL sets a value of several lines unbroken and scrolls to it. This is
    the row the approve button is on, twenty-four lines tall: a command set
    unbroken here ends at the row's edge with a scrollbar at the foot of a capped
    child, which may itself be scrolled out of sight, and the words past the edge
    are then approved unread. Broken at the edge, every word is in the body the
    operator already scrolls down.
    """
    role = typeset.Role.ARGUMENT
    parts: list[typeset.Part] = []
    for name, value in raw_args.items():
        parts.append(
            typeset.Part(name or '""', typeset.Kind.LITERAL, "text_dim", tight=True, role=role)
        )
        shown = _command_text(tool_name, name, value, command)
        text = argument_text(value) if shown is None else shown
        parts.append(typeset.Part(text, typeset.Kind.WRAPPED_EXACT, role=role))
    return tuple(parts)


def _parts(
    view: Hashable, source: object, make: Callable[[], tuple[typeset.Part, ...]]
) -> tuple[typeset.Part, ...]:
    """
    The parts of ``view``, made again only when ``source`` is another object.

    Identity is the test because a parked call is a frozen record: the same
    arguments are the same objects for as long as the call is in the queue.
    """
    held = _PARTS.get(view)
    if held is None or held[0] is not source:
        held = _PARTS[view] = (source, make())
    return held[1]


@dataclass(frozen=True, slots=True)
class Description:
    """
    A parked call read as a short header and a piece of prose.

    ``fields`` are ``(argument name, value as shown)``. ``body`` is the prose, or
    ``""`` when the call carries none.
    """

    fields: tuple[tuple[str, str], ...]
    body: str


def describe(pending: PendingApproval) -> Description | None:
    """
    The header fields and the prose of a call whose substance is prose
    (``DESCRIBED``): a concern, a task declaration, a spawn, a plan. ``None`` for
    any other call.

    **Every argument lands somewhere.** The ones ``DESCRIBED`` names come first, in
    its order; the rest follow in the call's own. An argument this pane has never
    heard of is still part of what an approval releases, and a header that listed
    only the expected names would be a place to put one where the approver cannot
    see it. For the same reason the prose argument is the body only when it is a
    non-blank string: anything else is shown among the fields as its ``repr``.

    Pure, and cheap enough per frame: it copies a handful of references and joins
    two short lists. The prose itself is not copied.
    """
    shape = DESCRIBED.get(pending.tool_name)
    if shape is None:
        return None
    prose, leading = shape
    args = pending.args
    raw = args.get(prose)
    body = raw if isinstance(raw, str) and raw.strip() else ""
    names = [name for name in leading if name in args]
    names += [name for name in args if name not in leading and (name != prose or not body)]
    return Description(tuple((name, _field_text(name, args[name])) for name in names), body)


def prose_argument(tool_name: str) -> str | None:
    """
    The argument of this tool that is prose by the tool's contract, if it has one.
    """
    shape = DESCRIBED.get(tool_name)
    return None if shape is None else shape[0]


def _field_text(name: str, value: object) -> str:
    """
    A string as itself and a list of names joined, each only where the bus declares
    that type; anything else as its ``repr``, so a value of a type its argument
    should not have looks like what it is rather than like the value it resembles.
    """
    if name in _LIST_FIELDS:
        if isinstance(value, list | tuple) and value:
            items = [item for item in value if isinstance(item, str)]
            if len(items) == len(value):
                return ", ".join(items)
        return repr(value)
    return value if isinstance(value, str) else repr(value)


def _field_column(names: Iterable[str]) -> float:
    """
    Where a block's field values start: ``_X_FIELD_VALUE``, or past its longest
    name by the item spacing when that name is wider in the font being drawn.
    Measured, because the size is the frame's and the names are the table's.

    **No further than the longest name a tool declares** (``_KNOWN_FIELDS``).
    ``describe`` lists every argument, names the agent made up included, and a
    column measured from one of those has no bound: past ``left + wide`` it puts
    every value on the row beyond its own wrap position, off the pane. A longer
    name runs under its value instead, and the value is still read.
    """
    known = max(imgui.calc_text_size(name).x for name in _KNOWN_FIELDS)
    widest = max((imgui.calc_text_size(name).x for name in names), default=0.0)
    return max(_X_FIELD_VALUE, min(widest, known) + imgui.get_style().item_spacing.x)


def edit_provenance(state: review.ReviewState, pending: PendingApproval) -> str | None:
    """
    What approving the operator's draft does to the provenance the call states
    (``gate.rows.edited_provenance``), or None: with no draft, with one that does
    not parse -- ``review.resolve`` sends nothing then -- and where the board
    keeps what is drawn.

    Both sides are read by ``review.parse_edit``, the parse ``resolve`` sends:
    the draft, and the arguments as the editor opens on them
    (``review.pretty_args``). That second one is ``raw_args`` -- what the gate
    compares a draft with -- by a JSON round trip, which gives back what came
    from JSON, without a pane reading ``raw_args`` itself. Serialises the
    arguments, so asked only of a declaration with a draft: the tool is checked
    before anything is parsed, because the open editor asks this every frame.
    """
    if not states_provenance(pending.tool_name):
        return None
    draft = state.edits.get(pending.id)
    parsed = None if draft is None else review.parse_edit(draft)
    if parsed is None:
        return None
    sent = review.parse_edit(review.pretty_args(pending))
    if sent is None:
        return None
    return edited_provenance(pending.tool_name, sent, parsed)


def edit_withheld(state: review.ReviewState, pending: PendingApproval) -> bool:
    """
    Whether the operator holds an edit of these arguments that the row is not showing.

    The body under a closed editor is drawn from the call as the agent made it,
    while ``review.resolve`` sends the draft. They differ whenever a draft outlives
    its editor -- ``e`` on another row moves the editor and keeps this one's text --
    and then ``a`` approves something other than the diff above it.

    Whether the draft differs is ``draft_is_edit``'s: ``gate.rows.is_edit``, the
    rule the gate stamps by.
    """
    draft = state.edits.get(pending.id)
    if draft is None or state.editing == pending.id:
        return False
    return draft_is_edit(draft, pending)


def draft_parses(draft: str) -> bool:
    """
    Whether ``review.resolve`` would send ``draft`` at all: it sends a draft
    that parses as a JSON object, and refuses any other ("not valid JSON - not
    sent"). A draft that does not is an edit (``draft_is_edit``) that approve
    does not send, and the panes say that rather than "approve sends YOUR EDIT".
    """
    return review.parse_edit(draft) is not None


def withheld_notice(draft: str) -> str:
    """What the row says above the call it draws while ``draft`` is withheld."""
    return _WITHHELD if draft_parses(draft) else _WITHHELD_UNPARSED


def draft_is_edit(draft: str, pending: PendingApproval) -> bool:
    """
    Whether approving ``draft`` sends something other than the call as the agent
    made it: ``gate.rows.is_edit`` of the draft as ``review.resolve`` parses it
    and the arguments the gate parked, the rule the gate stamps
    ``bus.EDITED_KEY`` by. A draft that only reflows or reorders the JSON is not
    an edit; one that changes a value's type is.

    The parked side is read as ``edit_provenance`` reads it, through the text the
    editor opens on (``review.pretty_args``): ``raw_args`` by a JSON round trip,
    which gives back what came from JSON, without a pane reading ``raw_args``
    itself.

    A draft that does not parse is one: ``review.resolve`` sends nothing for it,
    and the call drawn is still not what ``a`` acts on.

    Serialises the arguments, which for a whole-file Write is the file; asked only
    while a draft exists.
    """
    parsed = review.parse_edit(draft)
    if parsed is None:
        return True
    parked = review.parse_edit(review.pretty_args(pending))
    return parked is None or is_edit(parsed, parked)


def refusals(pending: PendingApproval) -> tuple[str, ...]:
    """
    Each distinct reason the gate's read gives for this call's edit having no place
    to land, in the order the parts give them.
    """
    reasons = (text.will_not_apply for text in pending.texts or ())
    return tuple(dict.fromkeys(reason for reason in reasons if reason))


def shown_as_new(texts: Sequence[DiffText] | None) -> tuple[str, ...]:
    """
    One line for each file a call would replace whose content could not be read
    as text -- a binary, a directory, no permission -- and whose diff is
    therefore every line added, exactly as for a file being created.

    Said by the row and by DETAIL above the diff, whoever draws it: the unified
    string cannot tell the two apart, and the library's file header, which
    can, is cut at its view's edge. An Edit of such a file is already said, as
    a reason it may not apply.
    """
    return tuple(
        f"{part.label or '(no path)'}: this file exists and is not readable as text - "
        "the diff shows it as new"
        for part in texts or ()
        if part.unreadable and part.will_not_apply is None
    )


def _typeset_body(state: review.ReviewState, pending: PendingApproval, key: str) -> int:
    """
    What the call would do, with its prose set through the seam: its diff, or its
    description, or failing both its arguments. Answers how many lines of it
    this frame did not put on screen, which holds the row's approve button:
    what the library stopped short of (``ViewCache.unbuilt``), and the end of a
    body longer than one frame should set unasked (``_unset_tail``).

    **The diff is the library's diff view where the library that is running
    keeps a column** (``library_diff``: a measurement, this call's texts, and
    a bound on what one frame is asked to make), no taller than ``_BODY_LINES``
    of its own rows, scrolling inside itself past that and sideways to a long
    row by its own bar. **Otherwise, and whenever that view is not what draws
    this diff** (``typeset.diff`` answers ``None``, having said why), **it is
    this pane's own rows** (``_diff_rows``), as it is without the library.
    A diff the library stopped under, or set less of than it was handed, is
    counted as not on screen, like a body.
    **Arguments are literal text**, which the seam hands to ImGui. **A
    description's prose is set by the library**: a concern's body, a task's
    detail, a spawn's prompt, a plan.

    **No child of this pane's own around a document.** A capped one opens its
    own when it is taller than the cap, and a second scrolling child around
    that would be two wheels and two scrollbars for one body. That child
    scrolls sideways as well as down: a word the library cannot break runs past
    its edge, and the seam tells the child how far.

    **The gate's prediction is said by the row**, above this body, under either
    renderer.
    """
    line_h = imgui.get_text_line_height_with_spacing()
    wide = imgui.get_content_region_avail().x - 8.0
    cap = _BODY_LINES * line_h

    lines = _diff_lines(state, pending)
    if lines:
        view = (key, "diff")
        held = library_diff(state, pending)
        if held is not None:
            # The prediction is the row's to say, above: the view's copy would
            # be in a header row, which is cut at the row's edge.
            shown = typeset.diff(
                _VIEWS,
                view,
                held,
                height_cap=_BODY_LINES * typeset.diff_row_height(),
                width=wide,
                warning=False,
            )
            if shown is not None:
                return _VIEWS.unbuilt(view) or 0
        else:
            # ``typeset.diff`` says this itself over a diff it hands back.
            hidden = hidden_in_rows(view, pending)
            if hidden is not None:
                _warning(hidden)
        _diff_rows(lines, view)
        return 0
    described = describe(pending)
    if described is None:
        imgui.text_colored(P.text_dim.vec4, _NO_DIFF)
        raw = pending.args
        typeset.document(
            _VIEWS,
            (key, "arguments"),
            _parts(
                (key, "arguments"),
                raw,
                lambda: argument_parts(raw, pending.tool_name, review.shown_command(pending)),
            ),
            width=wide,
            height_cap=cap - line_h,
        )
        return _VIEWS.unbuilt((key, "arguments")) or 0

    # The fields are text on the pane's own ground, with no band of their own to
    # stand off the row's focus rectangle the way a diff's file header does.
    imgui.spacing()
    top = imgui.get_cursor_pos_y()
    left = imgui.get_cursor_pos_x()
    # In the chrome's font, names and values both: a native line has one font
    # and no fallback, and the proportional face has no arrow, tick or box
    # rule, so a subject set in it shows a replacement glyph where the agent
    # wrote one. These are words being approved.
    column = _field_column(name for name, _ in described.fields)
    for name, value in described.fields:
        imgui.text_colored(P.text_dim.vec4, name)
        imgui.same_line(left + column)
        # Wrapped, not ellipsized: a subject is short enough that this is one line,
        # and when it is not, the rest of it is still something being approved.
        imgui.push_text_wrap_pos(left + wide)
        imgui.text_colored(P.text_strong.vec4, value or '""')
        imgui.pop_text_wrap_pos()
    body = described.body
    if body:
        # The fields come out of the cap, down to a floor: a call with many
        # arguments still gets a readable window onto its prose.
        used = imgui.get_cursor_pos_y() - top
        room = max(cap - used, 8.0 * line_h)
        # ``prose_parts`` and not markdown outright: the seam's one rule for what a
        # body somebody wrote is read as, so this body reads here as it does in
        # DETAIL, on the board and in the brief.
        view = (key, "body")
        more = _unset_tail(view, body)
        typeset.document(
            _VIEWS,
            view,
            _parts(view, body, lambda: typeset.prose_parts(_head(body) if more else body)),
            width=wide,
            height_cap=room,
        )
        if more:
            _offer_whole(view, more)
        return (_VIEWS.unbuilt(view) or 0) + more
    return 0


def library_diff(state: review.ReviewState, pending: PendingApproval) -> typeset.ParkedDiff | None:
    """
    What a pane hands ``typeset.diff`` for this call, or ``None`` where the
    pane draws the call's diff with its own rows. For this row and for DETAIL,
    which ask the same thing of the same call.

    ``None`` where the library's diff view is not what draws a diff
    (``typeset.diff_adopted``, ``typeset.diff_draws``), and **where making the
    library's model would stall the frame that asked for it**: the model is
    ``difflib`` over the lines the call changes, a second and a half for
    changes scattered through 20,000 lines (``typeset.diffs`` has the
    measurement), and the pane's own rows are the whole diff already, made
    when the call parked. Past ``review.SETTLED_LINES`` of such lines the pane
    says so in one line, draws its rows, and offers the library's view; the
    answer is the call's and not the pane's, so asking once is asking for
    both. Nothing is held on it: every row is on screen either way.

    One ``ParkedDiff`` a call, kept in ``state`` until the call leaves the
    queue: both panes draw the model it makes, each in a view of its own.
    """
    if not (typeset.diff_adopted() and typeset.diff_draws(pending)):
        return None
    held = state.diffs.get(pending.id)
    if not isinstance(held, typeset.ParkedDiff):
        held = state.diffs[pending.id] = typeset.ParkedDiff(pending.texts or ())
    if held.work > review.SETTLED_LINES and pending.id not in state.diff_whole:
        _warning(
            f"this diff is the pane's own rows: the library's view of it would match "
            f"{held.work:,} changed lines in one frame"
        )
        if widgets.small_button("use the library's view"):
            state.diff_whole.add(pending.id)
        return None
    return held


def _head(body: str) -> str:
    """
    The start of a body, as far as the bound both panes hold a text to unasked.
    """
    return review.head_lines(body, review.SETTLED_LINES)[0]


def _unset_tail(view: Hashable, body: str) -> int:
    """
    How many lines at the end of ``body`` this row leaves unset: none under
    ``review.SETTLED_LINES``, and none once the operator has asked for all of it.

    A text is read and laid out whole in the frame that first draws it, so a body
    past the bound would stall the queue on the frame the cursor reached its row,
    unasked. Counted a line the way ``review.head_lines`` splits one.
    """
    if view in _WHOLE:
        return 0
    return max(body.count("\n") + 1 - review.SETTLED_LINES, 0)


def _offer_whole(view: Hashable, more: int) -> None:
    """
    Under a body set as far as the bound: how much is not, and the button that
    sets it.

    **The rest is set here and not left to DETAIL**, which holds its own view of
    the call to the same bound and is asked separately. The lines not set are
    reported as not on screen (``_typeset_body``), which holds the approve until
    they are asked for.
    """
    total = review.SETTLED_LINES + more
    _warning(
        f"… {more:,} more lines not set: all {total:,} would be read and laid out in one frame"
    )
    if widgets.small_button(f"set all {total:,} lines"):
        _WHOLE.add(view)
        _PARTS.pop(view, None)


def _command_text(
    tool_name: str | None, key: str, value: object, command: str | None
) -> str | None:
    """
    An argument as ``gate.rows.command_shown`` draws it, or ``None`` for one that
    is not a Bash command: ``command`` where it is given, which is of the
    command as sent (``review.shown_command``), and otherwise of ``value``.
    """
    if tool_name is None:
        return None
    if key == "command" and command is not None:
        return command
    return command_shown(tool_name, key, value)


def argument_rows(tool_name: str, args: Mapping[str, Any], command: str | None = None) -> list[str]:
    """
    The arguments of a call with no diff, as the items ``_native_arguments``
    draws, each wrapped to the pane.

    A Bash command is drawn as ``gate.rows.command_shown`` spells it, a row for
    every line of it under its key, each line but the last ending in the
    newline marker: in a body that wraps, a break the command makes and one the
    pane makes are otherwise the same thing on screen, and a second command
    reads as the tail of the first.

    Every other value is one item, as ``argument_text`` has it.
    """
    rows: list[str] = []
    for key, value in args.items():
        shown = _command_text(tool_name, key, value, command)
        if shown is None:
            rows.append(f"  {key} = {argument_text(value)}")
            continue
        rows.append(f"  {key} =")
        rows += [f"    {line}" for line in shown.split("\n")]
    return rows


def editor(state: review.ReviewState, pending: PendingApproval, *, wrap: bool = True) -> None:
    """
    The draft of a parked call's corrected arguments, in an input of its own: what
    `e` opens, on the queue's row or in DETAIL where the row is not on screen.

    Under the input, what approving the draft does to the provenance the call
    states (``edit_provenance``). Both panes draw this, and approve sits right
    under it (``approval_controls``), so the line is in view while the operator
    decides.
    """
    pid = pending.id
    imgui.text_colored(P.focus.vec4, "editing arguments - approve runs the corrected call")
    changed, text = multiline_input(
        "##edit",
        state.edits.get(pid, ""),
        imgui.ImVec2(-8.0, 140.0),
        wrap=wrap,
        flags=int(imgui.InputTextFlags_.allow_tab_input),
    )
    if changed:
        state.edits[pid] = text
        state.edit_error = None
    dropped = edit_provenance(state, pending)
    if dropped is not None:
        _warning(dropped)


def _expand_question(
    snap: Snapshot,
    compose: ComposeState,
    actions: InboxActions,
    obligation: QuestionPending,
    *,
    wrap: bool = True,
) -> None:
    """
    A composer, and a way out.

    ``close`` sits here beside ``send`` because replying is not the only resolution
    and often not the likely one. A batch of parallel research sessions all end
    their turn at once, and the dominant action on each is to read it and close it
    -- and until the session is closed its pool slot is not freed, so the next
    queued session never starts. An inbox offering only a reply box would mean
    leaving the pane to reap every finished session, for a reason the inbox does
    not show.
    """
    node = obligation.node
    record = snap.nodes.get(node)
    if record is None:
        return

    if typeset.enabled(typeset.Pane.INBOX):
        _typeset_preview(record.transcript, obligation.key)
    else:
        _native_preview(record.transcript)
    _reply(compose, actions, node, wrap=wrap)


def _native_preview(transcript: Transcript) -> None:
    """
    The end of the turn's prose in ImGui's own text, in a box of a fixed height.
    """
    # The turn's prose, clipped from the end: the ask is what a turn finishes on,
    # and this box is scanned rather than read. DETAIL carries the whole of it.
    tail = transcript.turn_prose()[-_PREVIEW_CHARS:]
    if imgui.begin_child("##body", imgui.ImVec2(-8.0, 110.0), imgui.ChildFlags_.borders):
        if tail.strip():
            imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
            imgui.text_colored(P.text.vec4, tail)
            imgui.pop_text_wrap_pos()
        else:
            imgui.text_colored(P.text_dim.vec4, "no output on this turn")
    imgui.end_child()


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
# A line that is a row of its own however wide the pane: a list item, a heading,
# a quote, a table row.
_OWN_ROW = re.compile(r"\s*(?:[-*+]\s|\d{1,9}[.)]\s|#{1,6}\s|>|\|)")


def markdown_blocks(source: Sequence[str]) -> list[tuple[int, int]]:
    """
    Where a markdown text can be cut: its blocks, each as the index of its first
    line and one past its last.

    A block is a run of lines between blank ones. A fence is in one block from its
    opening line to its closing one with its blank lines, and a fence nobody closed
    runs to the end, as a markdown reader has it. Whatever touches a fence with no
    blank line between is in the fence's block.
    """
    blocks: list[tuple[int, int]] = []
    start: int | None = None
    fence: str | None = None
    for number, line in enumerate(source):
        if fence is not None:
            closing = line.strip()
            if closing.startswith(fence) and not closing.strip(fence[0]):
                fence = None
            continue
        opened = _FENCE.match(line)
        if opened is not None:
            fence = opened.group(1)
        elif not line.strip():
            if start is not None:
                blocks.append((start, number))
                start = None
            continue
        if start is None:
            start = number
    if start is not None:
        blocks.append((start, len(source)))
    return blocks


def preview_tail(
    prose: str, lines: int = _PREVIEW_LINES, measure: int = _PREVIEW_MEASURE
) -> tuple[str, int]:
    """
    The end of a turn's prose cut where markdown can be cut, and how many lines of
    the turn are ahead of the cut.

    A cut at a character count lands inside a fence, a list or a table, and what
    follows it then reads as something else: the second half of a fence is prose
    and the prose after it is code. So the turn is taken a **block** at a time --
    a run of lines between blank ones, a fence whole with its blank lines -- from
    the end, for as long as the blocks taken come to no more than ``lines`` rows
    at ``measure`` characters to the row.

    Two things take it past that, and the view's cap is what bounds them on
    screen:

    - **The last block is always taken, whole**, whatever its length: a turn that
      ends on a sixty-line fence is previewed as that fence, scrolled.
    - **The cut is never above an indented block.** Indented lines belong to
      whatever is over them -- a list item's second paragraph, a nested item --
      and set without it they are a code block. The cut moves up to the first
      block that starts at the margin.

    The rows are an estimate and only decide where the cut goes: a paragraph is
    its characters over the measure, and a line that is a row of its own (a list
    item, a table row, a line of a fence) is one row or its own length over the
    measure. Pure; no character of what is taken is altered.
    """
    if not prose.strip():
        return "", 0
    source = prose.rstrip().split("\n")
    blocks = markdown_blocks(source)

    def rows(first: int, stop: int) -> float:
        block = source[first:stop]
        if any(_OWN_ROW.match(line) or _FENCE.match(line) for line in block):
            return float(sum(max(1, math.ceil(len(line) / measure)) for line in block))
        return float(max(1, math.ceil(sum(len(line) + 1 for line in block) / measure)))

    taken = len(blocks) - 1
    used = rows(*blocks[taken])
    while taken > 0:
        # Half a row for the air between two blocks.
        more = rows(*blocks[taken - 1]) + 0.5
        if used + more > lines:
            break
        used += more
        taken -= 1
    while taken > 0 and source[blocks[taken][0]].startswith((" ", "\t")):
        taken -= 1
    first = blocks[taken][0]
    return "\n".join(source[first:]), first


def _typeset_preview(transcript: Transcript, key: str) -> None:
    """
    The end of the turn's prose, set through the seam: whole blocks, under a line
    saying how much of the turn is above them.

    **Markdown outright, and not ``typeset.prose_parts``.** That rule is for a body
    nothing promises is markdown. This is the agent's own output, which DETAIL and
    the context log both read as markdown, and DETAIL shows the same turn beside
    this row: one text read two ways in one frame is the thing a single rule per
    kind of text is for.

    As tall as its text up to ``_PREVIEW_LINES`` of the prose face, and scrolling
    past that. Reported to no one (``review.body_shown``): a question is not an
    approval, and nothing is decided on this text that DETAIL does not show whole.
    """
    view = (key, "preview")
    at = (transcript.published_length, transcript.turn_start())
    held = _PREVIEWS.get(view)
    if held is None or held[0] != at:
        cut, ahead = preview_tail(transcript.turn_prose())
        held = _PREVIEWS[view] = (at, ahead, cut)
    _, dropped, tail = held
    if not tail:
        imgui.text_colored(P.text_dim.vec4, "no output on this turn")
        return
    imgui.spacing()
    if dropped:
        _small()
        imgui.text_colored(
            P.text_dim.vec4, f"… {dropped:,} earlier lines of this turn - DETAIL has all of it"
        )
        _normal()
    typeset.markdown(
        _VIEWS,
        view,
        tail,
        width=imgui.get_content_region_avail().x - 8.0,
        height_cap=_PREVIEW_LINES * typeset.line_height(role=typeset.Role.PROSE),
    )


def _reply(
    compose: ComposeState,
    actions: InboxActions,
    node: NodeId,
    *,
    wrap: bool = True,
) -> None:
    """
    The composer under a question's preview, and the ways out of the turn.
    """
    imgui.spacing()
    said_why(compose, node)
    # The same draft and the same given-back text as SESSION's box, so the same
    # box (``compose.reply_box``): it reloads what comes back while the caret is
    # in it, and Escape here never changes the draft.
    submitted, draft, fresh = reply_box(
        compose, node, INBOX_BOX, imgui.ImVec2(-8.0, 54.0), wrap=wrap
    )
    _small()
    imgui.text_colored(P.text_dim.vec4, "Ctrl+Enter sends, Enter for a new line")
    _normal()

    if wants_send(submitted, imgui.button("send"), draft):
        if fresh:
            # Held: the text that came back is on screen from this frame.
            compose.focus_reply = True
        else:
            actions.send(node, draft.strip())
            compose.sent(node)
    imgui.same_line()
    if imgui.button("interrupt"):
        actions.interrupt(node)
    imgui.same_line()
    if imgui.button("close session"):
        actions.close(node)
    imgui.same_line()
    _small()
    imgui.text_colored(P.text_dim.vec4, "closing frees the slot; finishing a turn does not")
    _normal()


def _expand_failure(snap: Snapshot, actions: InboxActions, obligation: SessionFailed) -> None:
    record = snap.nodes.get(obligation.node)
    if imgui.begin_child("##body", imgui.ImVec2(-8.0, 70.0), imgui.ChildFlags_.borders):
        imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
        imgui.text_colored(P.danger.vec4, author_text(obligation.error or "no detail recorded"))
        imgui.pop_text_wrap_pos()
    imgui.end_child()

    imgui.spacing()
    if record is not None and imgui.button("retry in a new session"):
        # Same task, same directory, same model, same team shape. A crashed session
        # cannot be resumed -- its subprocess is gone -- so the honest offer is a
        # fresh one carrying the same instructions, not a "resume" that would be a
        # new session wearing the old one's name.
        actions.relaunch(LaunchSpec.from_record(record))
        actions.dismiss(obligation.node)
    imgui.same_line()
    if imgui.button("dismiss"):
        actions.dismiss(obligation.node)
    imgui.same_line()
    _small()
    imgui.text_colored(
        P.text_dim.vec4, "dismiss clears it from here; the session stays in the rail"
    )
    _normal()


def lead_named(snap: Snapshot, session_id: str) -> str:
    """
    A lead on a link as the operator's rows name it: the description every
    lead is told it by (``effects.peer_text``), drawable.
    """
    return one_line(peer_text(peer_identity(snap, session_id)))


def go_to_label(node: NodeId) -> str:
    """
    The button that brings ``node``'s session to the front.
    """
    return f"go to session {one_line(node[0][:8])}"


def resume_label(node: NodeId) -> str:
    """
    The button that opens the resume form for ``node``'s session.
    """
    return f"resume session {one_line(node[0][:8])}"


def resumable(snap: Snapshot, node: NodeId) -> bool:
    """
    Whether ``node``'s session has a card to resume from: a root the store
    holds whose conversation is not known to be gone, the rule its card's
    menu offers "Resume…" under (``session_menu._ended_root``).
    """
    rec = snap.get((node[0], None))
    return rec is not None and not (
        rec.recalled is not None and rec.recalled.transcript is TranscriptPresence.GONE
    )


def _press(label: str, act: Callable[[NodeId], None] | None, node: NodeId, live: bool) -> None:
    """
    A button that calls ``act`` with ``node``, drawn dead when it cannot.
    """
    dead = act is None or not live
    if dead:
        imgui.begin_disabled()
    pressed = imgui.button(label)
    if dead:
        imgui.end_disabled()
    elif pressed and act is not None:
        act(node)


def _go_to(snap: Snapshot, actions: InboxActions, node: NodeId) -> None:
    """
    "go to session <head>", live while the store holds a card for the session.
    """
    _press(go_to_label(node), actions.go_to, node, snap.get((node[0], None)) is not None)


def _expand_wake_chain(
    snap: Snapshot, bridge: Bridge, actions: InboxActions, obligation: WakeChainHeld
) -> None:
    """
    A held wake: what was held and why, and the act it asks for. Releasing
    is safe to do in one press -- it wakes leads to read mail that is already
    theirs -- so it is not armed as a decision's send is. "go to" beside it
    brings the held lead's session to the front.
    """
    imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
    imgui.text_colored(
        P.text.vec4,
        f"The leads on #{one_line(obligation.channel)} have woken each other many times in"
        " a row with no act of yours on this link, so pptmstr stopped waking them. Their"
        " messages are kept and wait to be read; only the wake is held.",
    )
    imgui.text_colored(
        P.text_dim.vec4, f"Held for the lead of {lead_named(snap, obligation.node[0])}."
    )
    imgui.pop_text_wrap_pos()
    imgui.spacing()
    _go_to(snap, actions, obligation.node)
    imgui.same_line()
    if imgui.button("wake them"):
        bridge.emit(WakeChainReleased(link_id=obligation.link))
    imgui.same_line()
    _small()
    imgui.text_colored(
        P.text_dim.vec4,
        "wakes every lead held on this link and starts its count again",
    )
    _normal()


def peer_question_leads(snap: Snapshot, obligation: PeerQuestionUnanswered) -> str:
    """
    Which two leads a question row is about, each named as every lead is told
    it (``lead_named``): the one it waits on, and the one that asked.
    """
    asked = snap.concerns.get(obligation.question)
    waits = f"It waits on the lead of {lead_named(snap, obligation.node[0])}"
    if asked is None:
        return f"{waits}."
    return f"{waits}; the lead of {lead_named(snap, asked.sender[0])} asked it."


def _expand_peer_question(
    snap: Snapshot, bridge: Bridge, actions: InboxActions, obligation: PeerQuestionUnanswered
) -> None:
    """
    An unanswered question between leads: what it says about the two teams,
    who they are, and the acts it takes. The lead that asked is not told of
    this row (Decided 11); the lead asked sees it only by pulling its digest.

    "go to" the lead it waits on while its session is running, and "resume"
    it, through the card's resume form, while it is not. "dismiss" drops the
    row for this run and touches nothing else: the question is still owed.
    """
    imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
    imgui.text_colored(P.text.vec4, _peer_question_body(obligation))
    imgui.text_colored(P.text_dim.vec4, peer_question_leads(snap, obligation))
    imgui.pop_text_wrap_pos()
    imgui.spacing()
    if obligation.running:
        _go_to(snap, actions, obligation.node)
    else:
        _press(
            resume_label(obligation.node),
            actions.resume,
            obligation.node,
            resumable(snap, obligation.node),
        )
    imgui.same_line()
    if imgui.button("dismiss"):
        bridge.emit(
            PeerQuestionDismissed(concern_id=obligation.question, running=obligation.running)
        )
    imgui.same_line()
    _small()
    imgui.text_colored(
        P.text_dim.vec4,
        "dismiss drops the row for this run; the question is still owed and the lead"
        " still answers it",
    )
    _normal()


def _peer_question_body(obligation: PeerQuestionUnanswered) -> str:
    """
    What ``_expand_peer_question`` says: why the row is up -- the age passed,
    or the lead's session is not running, which does not wait for the age,
    whether or not it read the question first -- who can see the row, and
    what ends it.

    A question the lead read before its session stopped is not said to be
    unanswered: an answer it sent is in its own log, which is not read until
    the session is resumed (``Snapshot.awaiting_answer``).
    """
    asked = (
        f"The lead across #{one_line(obligation.channel)} asked this lead a question that"
        " needs an answer"
    )
    if not obligation.delivered:
        why = (
            ", and its session is not running, so it has not read it and cannot answer;"
            " this row does not wait for the age set in settings."
        )
        ends = (
            "It ends when the lead answers it or the link is closed; if the session is"
            " resumed first, its lead is woken for it, and the age runs from when it"
            " reads it."
        )
    elif obligation.running:
        why = (
            ". It was handed over longer ago than the age set in settings, and no answer"
            " has been sent."
        )
        ends = "It ends when the lead answers it or the link is closed."
    else:
        why = (
            ". Its lead read it, and its session is not running. No answer is in this"
            " run, but it may already have answered in an earlier one: that answer would"
            " be in its own log, which is not read until the session is resumed. This"
            " row does not wait for the age set in settings."
        )
        ends = (
            "It ends when the session is resumed with an answer in its log, when the"
            " lead answers it, or when the link is closed; resumed without one, the"
            " question is held to the age from its delivery again."
        )
    # The row is in the digest of the recipient's session alone
    # (``board.digest._waiting``), and only a running session can call read_digest. A
    # resume takes a not-running row away, or makes it the running one past
    # the age, before the lead can make a call, so only the running variant
    # can say the digest lists it.
    told = (
        "The lead that asked is not told of this row, and no wake carries it; this"
        " lead's read_digest lists it."
        if obligation.running
        else "The lead that asked is not told of this row, and no wake carries it."
    )
    return f"{asked}{why} {told} {ends}"


def _expand_peer_held(
    snap: Snapshot, bridge: Bridge, actions: InboxActions, obligation: PeerMailHeld
) -> None:
    """
    Peer mail no link will hand over in this run: what is held and why, and
    the acts the row takes. Dismissing keeps the mail and drops only the
    row, so it is safe in one press, as releasing a held wake is. "go to"
    beside it brings the lead the mail is for to the front.
    """
    imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
    imgui.text_colored(
        P.text.vec4,
        f"{len(obligation.messages)} message(s) from the lead across"
        f" #{one_line(obligation.channel)} wait for this lead, and the link they were sent"
        f" over {obligation.why}. They are kept in the store and in their sender's log.",
    )
    imgui.text_colored(
        P.text_dim.vec4, f"They are for the lead of {lead_named(snap, obligation.node[0])}."
    )
    imgui.pop_text_wrap_pos()
    imgui.spacing()
    _go_to(snap, actions, obligation.node)
    imgui.same_line()
    if imgui.button("dismiss"):
        bridge.emit(HeldMailDismissed(concerns=frozenset(obligation.messages)))
    imgui.same_line()
    _small()
    imgui.text_colored(
        P.text_dim.vec4, "drops the row and keeps the mail; mail held later raises it again"
    )
    _normal()


def check_in_body(snap: Snapshot, obligation: CheckInDue) -> str:
    """
    What a due check-in's row says when it opens: whose pause it is, that its
    check-in passed with nobody but the operator to tell, and what ends it.
    Nothing a lead wrote: the trigger and what was left behind are read where
    the pause is drawn, quoted as the setter's.
    """
    channel = one_line(obligation.channel)
    pause = snap.pause_on(obligation.link)
    if pause is None:
        return f"The pause on #{channel} is no longer in force."
    owner = pause.owner
    whose = (
        "You own it, so it is yours to say whether what it waits for has happened."
        if not isinstance(owner, str)
        else (
            f"Its owner is the lead of {lead_named(snap, owner)}, which could not be woken"
            " for it: its session was not running, or its wakes on this link were held."
        )
    )
    return (
        f"The pause on #{channel}, on the lead of {lead_named(snap, pause.paused)}, has"
        f" reached its check-in. {whose} pptmstr tells a check-in once. This row ends"
        " when the pause is renewed with a new check-in or lifted, from the link's menu"
        " or by either lead, or when the link closes; it cannot be dismissed."
    )


def _expand_check_in(snap: Snapshot, actions: InboxActions, obligation: CheckInDue) -> None:
    """
    A due check-in: what is due and what ends it, and "go to" the lead the row
    names. Renewing and lifting are the link's menu's, where the pause is set.
    """
    imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
    imgui.text_colored(P.text.vec4, check_in_body(snap, obligation))
    imgui.pop_text_wrap_pos()
    imgui.spacing()
    _go_to(snap, actions, obligation.node)


def abandoned_body(snap: Snapshot, obligation: CallAbandoned) -> str:
    """
    What an abandoned call's row says when it opens: that it waited with
    nobody answering until its wait ended, how it ended as far as pptmstr can
    tell, what is known of whether it ran and how the operator can check, and
    whether its session reads as unhealthy until this is acknowledged.

    Only what the operator can reach is pointed at: a link's history is in its
    pane, and ``read_peer_history`` is an agent's tool.
    """
    call = obligation.call
    if call.cause is AbandonCause.TIMEOUT:
        how = f"so the CLI gave it up {call.ended_said}"
    else:
        how = f"and its wait ended {call.ended_said}"
    said = [
        f"This call waited {wait_said(call.waited)} at the gate and nobody answered it,"
        f" {how}. Its row left the queue then. Of the call, {call.outcome_said}."
    ]
    if call.ran is None and call.approval.tool_name == PEER_MESSAGE_TOOL:
        said.append(
            "The link's history in its pane shows whether the message arrived, and the"
            " lead it was for can check too."
        )
    elif call.ran is None:
        said.append("Check whether it took effect before having it made again.")
    said.append(_told_said(call))
    if (call.node[0], None) not in snap.nodes:
        said.append(f"It was made in session {call.node[0]}, which has no card in this window.")
    if call.marks_unhealthy:
        said.append(
            "Until you acknowledge it, its session reads as unhealthy to itself and to"
            " the leads linked to it."
        )
    else:
        said.append(
            "Its run ended under it, which its linked leads are told as a stop, so it"
            " marks the session as nothing more."
        )
    return " ".join(said)


def _told_said(call: AbandonedCall) -> str:
    """
    What the call's agent was told of it, as far as pptmstr knows: the CLI's
    words at a timeout; at a cancel, whatever the CLI said, if it said
    anything; and at a run's end possibly nothing, the CLI having gone with it.
    """
    if call.cause is AbandonCause.TIMEOUT:
        return "Its agent was told only the CLI's words, and was not told of this row."
    if call.cause is AbandonCause.RUN_ENDED:
        return (
            "Its run ended with the call waiting, so its agent may have been told"
            " nothing of it, and was not told of this row."
        )
    return "Its agent was told whatever the CLI said of the cancel, and was not told of this row."


def _expand_abandoned(
    snap: Snapshot, bridge: Bridge, actions: InboxActions, obligation: CallAbandoned
) -> None:
    """
    A call whose wait at the gate ended unanswered: what is known of it, and the
    acts the row takes; the call itself is the row's summary. Acknowledging drops
    the row and any unhealthy mark and resends nothing, so it is one press.
    """
    imgui.push_text_wrap_pos(imgui.get_content_region_avail().x)
    imgui.text_colored(P.text.vec4, abandoned_body(snap, obligation))
    imgui.pop_text_wrap_pos()
    imgui.spacing()
    _go_to(snap, actions, obligation.node)
    imgui.same_line()
    if imgui.button("acknowledge"):
        bridge.emit(AbandonedCallAcknowledged(pending_id=obligation.call.approval.id))
    imgui.same_line()
    _small()
    dropped = "the row and the unhealthy mark" if obligation.call.marks_unhealthy else "the row"
    imgui.text_colored(P.text_dim.vec4, f"drops {dropped}; nothing is resent")
    _normal()


def _batch_controls(
    snap: Snapshot, focus: FocusState, state: review.ReviewState, bridge: Bridge
) -> None:
    """
    Batch approval, scoped by default and global behind a confirm.

    Only ever counts approvals, and says so. This is the one place where saying
    "3 pending" while the inbox says "5 need you" is correct rather than a
    regression -- the button acts on tool calls, and a question is not one.
    """
    approvals = snap.approvals
    if not approvals:
        return

    imgui.separator()
    # A refused approve is said on the open row of a call it covered. Here when
    # there is no such row: the cursor is on a question, a failure, or nothing.
    refusal = state.refusal
    current = focus.obligation(snap)
    on_row = isinstance(current, ApprovalNeeded) and (
        refusal is not None and current.approval.id in refusal.asked
    )
    if refusal is not None and not on_row:
        _warning(refusal.text)
    # The counts are of what a batch would send: connector calls are left parked
    # by both forms unless the operator marked the tool read-only
    # (``review.batch_split``), and the line below says how many.
    sendable, held = review.batch_split(approvals, state.read_only)
    if held:
        _small()
        imgui.text_colored(P.text_dim.vec4, review.held_back(len(held), review.requests_in(held)))
        _normal()
    if not sendable:
        state.confirming_global = False
        return
    node = focus.node(snap)
    if node is not None:
        scoped = sum(1 for p in sendable if p.node == node)
        if scoped:
            record = snap.nodes.get(node)
            label = (record.agent_type if record else None) or "this agent"
            if imgui.button(f"approve all {scoped} from {label}"):
                review.approve_all_for_node(bridge, snap, state, node)
            imgui.same_line()

    total = len(sendable)
    if state.confirming_global:
        imgui.text_colored(P.danger.vec4, f"approve all {total} without reading them?")
        imgui.same_line()
        if imgui.button("yes, approve all"):
            review.approve_everything(bridge, snap, state)
        imgui.same_line()
        if imgui.button("cancel"):
            state.confirming_global = False
    elif imgui.button(f"approve all {total} pending calls..."):
        state.confirming_global = True


# -- no fleet ---------------------------------------------------------------------
#
# Two empty states live in this pane and they are not the same emptiness.
# ``_zero_state`` below is a fleet that exists and owes nothing -- it answers "what is
# everyone doing". This one is a fleet that does not exist, which has no "everyone"
# to report on. How to start one is the fleet pane's to say (``rail.new_task_line``),
# so this says only that nothing is waiting.

NO_FLEET = "nothing needs you."


def _no_fleet() -> None:
    """The pane with no fleet: one quiet line, and nothing to act on."""
    imgui.spacing()
    imgui.text_disabled(NO_FLEET)


def _zero_state(snap: Snapshot, now: float) -> None:
    """
    An empty queue is the feature, not a blank pane.

    It turns the centre into "nothing needs you -- here is what everyone is doing",
    which is the other half of the operator's loop and the moment they are deciding
    what to start next.
    """
    imgui.spacing()
    imgui.text_colored(P.ok.vec4, f"{STATE_GLYPH[AgentState.DONE]}  nothing needs you")
    imgui.text_colored(P.text_dim.vec4, "agents run until they need to change something.")
    imgui.spacing()
    imgui.separator()
    imgui.spacing()

    live = [
        snap.nodes[n]
        for n in projects.roots(snap)
        if not snap.nodes[n].state.is_terminal and snap.nodes[n].state is not AgentState.FAILED
    ]
    if not live:
        imgui.text_colored(P.text_dim.vec4, "nothing is running either. start something below.")
        return

    imgui.text_colored(P.text_strong.vec4, "what everyone is doing")
    imgui.spacing()
    for record in live:
        imgui.text_colored(P.state(record.state).vec4, f"  {STATE_GLYPH[record.state]}")
        imgui.same_line()
        imgui.text_colored(P.text.vec4, ellipsis(record.task, 320.0))
        imgui.same_line()
        imgui.text_colored(P.text_dim.vec4, f"- {flat_line(record.topic)}")

    imgui.spacing()
    imgui.separator()
    imgui.spacing()
    imgui.text_colored(P.text_dim.vec4, run_total(snap))
