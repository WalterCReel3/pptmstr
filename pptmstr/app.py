"""
Application shell: runner setup, docking layout, and the frame loop (design §4.1).

The frame loop is the whole architecture in eight lines -- drain intents, apply
them, take exactly one snapshot, build from it, set the idle predicate. Everything
else in this package exists to keep those five steps honest.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import dataclasses
import functools
import gc
import json
import math
import os
import queue
import signal
import stat
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, NamedTuple, TypeVar, assert_never

from imgui_bundle import hello_imgui, imgui, immapp

from . import (
    boardfacts,
    boardlog,
    boardsync,
    bus,
    cli_version,
    commandfile,
    commandrun,
    configfiles,
    drawable,
    effects,
    fleetsync,
    grantfile,
    ids,
    launchrequest,
    launchrequestfile,
    layout_ini,
    links,
    model_catalog,
    naming,
    region,
    sessionfile,
    template_files,
    templates,
    theme,
    tree,
    trust,
    waketext,
    worktree,
)
from . import brief as brief_mod
from . import settings as settings_mod
from . import version as version_mod
from .bridge import Bridge
from .channels import contracts as channel_contracts
from .channels import facts as channel_facts
from .channels import log as channel_log
from .channels import text as channel_text
from .channels.records import ChannelId, LinkRefusal, Pause, is_channel_name
from .command import (
    COMMAND_TAG,
    Command,
    CommandId,
    CommandState,
    End,
    EndOwed,
    EndUnknown,
    FromFile,
    NotStarted,
    Released,
    RequestOwed,
    Survivor,
    owed_records,
)
from .command import Withdrawn as CommandWithdrawnEnd
from .driver import AgentSession, LastRan, Sent, UncontainedAutonomy, recorded_tools
from .fake_driver import FakeDriver
from .figures import render as figure_render
from .gate import sandbox
from .gate.policy import Policy, requires_containment
from .intents import (
    ApprovalResolved,
    BoardRestored,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    CommandApproved,
    CommandEnded,
    CommandRefused,
    CommandsRestored,
    CommandStopAsked,
    DecisionWakeSent,
    FailedSessionClosed,
    FailureAcknowledged,
    GrantsArmed,
    Intent,
    LinkCharterEdited,
    LinkCheckInDue,
    LinkPauseLifted,
    LinkSwept,
    PeerQuestionAged,
    PeerWakeSent,
    SessionDetached,
    SessionSettled,
)
from .journal import codec
from .journal import files as journal_files
from .log import LOG
from .model import (
    EFFORT_LEVELS,
    MAX_COMMAND_REFUSAL_CHARS,
    MID_TURN,
    AgentRecord,
    AgentState,
    ByHand,
    Concern,
    ConcernId,
    DecisionId,
    DetachRefusal,
    Edit,
    HoldKind,
    InPlace,
    LaunchSpec,
    NewClone,
    NewWorktree,
    NodeId,
    PeerStop,
    PendingApproval,
    ProjectRules,
    ReadAgain,
    RepositoriesBelow,
    RequestedClone,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
    RequestResolution,
    RequestRung,
    Restart,
    SensitiveCase,
    Snapshot,
    TranscriptPresence,
    TrustDirectory,
)
from .pool import SessionPool
from .sessions import SessionRow
from .store import Observer, Store
from .theme import P
from .transcript import Receipt, SegmentKind, Transcript, receipt_line
from .ui import (
    attention_banner,
    board_pane,
    brief_pane,
    charter_form,
    command_view,
    compose,
    decision_view,
    detail,
    digest_pane,
    health,
    inbox,
    launcher,
    link_form,
    main_menu,
    panes,
    pause_form,
    question_card,
    rail,
    resume_form,
    review,
    session_details,
    session_menu,
    settings_dialog,
    tabs,
    transcript_pane,
    typeset,
    widgets,
)
from .ui import focus as focus_mod
from .ui.launcher import CheckoutRead
from .ui.typeset import figure_host
from .ui.widgets import flat_line, format_elapsed

# The two arrangements of C. Same panels in both; the rail is in the same place in
# each, and the cursor survives the switch. That shared anchor is the whole
# mitigation for mode disorientation -- without it this is worse than either
# arrangement alone.
TRIAGE = "TRIAGE"
FOCUS = "FOCUS"
# The key that switches to each layout: read by ``_handle_layout_keys`` and shown
# beside the layout in the View menu (``main_menu``), so the two cannot disagree.
LAYOUT_KEYS: dict[str, int] = {TRIAGE: int(imgui.Key.tab), FOCUS: int(imgui.Key.enter)}


@dataclass(frozen=True, slots=True)
class LaunchStarted:
    """
    The session was handed to the pool, under ``session_id``. Not that it runs:
    the pool may hold it at its cap, and its announce comes when it is taken.
    """

    session_id: str


@dataclass(frozen=True, slots=True)
class LaunchRefused:
    """
    Nothing was handed to the pool, and why, in words fit to put in front of the
    operator beside the draft they pressed launch on.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class LaunchHeldOnChanges:
    """
    Nothing was handed to the pool because the checkout a worktree was to be made
    from has uncommitted changes, or ``status`` could not say (``launcher.
    UncommittedFound``), and for no other reason. The draft goes back accepting
    them, so the operator's next press of it launches.
    """

    reason: str


# What ``_launch``'s coroutine returns. A value and not an exception or a log line:
# the decision is made on the asyncio thread, after the modal has closed, and the
# only thing that travels back to the draw thread is what the coroutine returns.
LaunchOutcome = LaunchStarted | LaunchRefused | LaunchHeldOnChanges


@dataclass(frozen=True, slots=True)
class _Superseded(LaunchRefused):
    """
    A restart a later mode change of the same session replaced before it
    reached the pool. Its ``reason`` is the whole sentence: the words a refused
    restart is said under (``_InFlight.restarted``) say what its gate is now,
    which the later press may have moved.
    """


@dataclass(frozen=True, slots=True)
class _PendingRestart:
    """
    A restart pressed and not yet in the pool: the press it was (its place in
    ``AppState.restart_counts``) and the level it goes to. What a session's gate
    is measured from while it is in flight (``_asked_level``).
    """

    count: int
    level: Policy


@dataclass(frozen=True, slots=True)
class _InFlight:
    """
    A launch whose outcome has not been read yet: the future ``Bridge.submit``
    returned for it, the draft the modal pressed it from if the modal did, and the
    word for where it came from.

    ``resumed`` is set for a launch the resume form pressed: the session it
    resumes and the form's draft, which is where a failure of it is handed back
    (``ResumeForms.report_failure``) instead of to the launcher.

    ``restarted`` is set for a restart (``_restart_as``): the words its refusal
    is said under on the "Not done" notice. A restart is pressed from a gate
    row, so it has no form and no draft to go back to.
    """

    future: concurrent.futures.Future[LaunchOutcome]
    draft: launcher.Draft | None
    origin: str
    resumed: tuple[str, resume_form.Draft] | None = None
    restarted: str | None = None
    # The session id and press a restart is (``_PendingRestart.count``), so
    # reading its outcome can say it is no longer pending.
    press: tuple[str, int] | None = None


@dataclass(frozen=True, slots=True)
class CommandHost:
    """
    What a break-glass command would be run by, as found at startup: the
    operator's login shell, or None when nothing names one that can be run, and
    what the runner takes out of pptmstr's environment first, in words.

    ``no_shell`` is why there is none, in ``commandrun``'s words, and None when
    there is one.
    """

    shell: str | None
    stripped_env: tuple[str, ...]
    no_shell: str | None = None


def _command_host() -> CommandHost:
    """
    Look once for the shell and the environment a command would be given.

    At startup and never in a frame: finding the shell stats a file and reads
    the password database.
    """
    found = commandrun.shell_for()
    stripped = commandrun.environment_changes()
    if isinstance(found, commandrun.Shell):
        return CommandHost(shell=found.path, stripped_env=stripped)
    return CommandHost(shell=None, stripped_env=stripped, no_shell=found.reason)


@dataclass(frozen=True, slots=True)
class CommandFileReport:
    """
    What became of one record of a command: ``name`` is the file
    (``commandfile.REQUEST_NAME``, ``END_NAME`` or ``STARTED_NAME``) and
    ``result`` what the write answered.
    """

    command_id: CommandId
    name: str
    result: commandfile.Written | commandfile.Unwritten


@dataclass(frozen=True, slots=True)
class CommandShortfalls:
    """
    What reading sessions' command records back fell short by, as counts: the
    log has each one's reason. ``unreadable`` are command directories that gave
    no command, ``newer`` commands a later build wrote a file of, and
    ``unlisted`` sessions whose ``commands/`` was not read whole.
    """

    unreadable: int = 0
    newer: int = 0
    unlisted: int = 0


_FILES_CLOSED = "pptmstr was shutting down"

_Write = Callable[[Command, Path | None], commandfile.Written | commandfile.Unwritten]


class CommandFiles:
    """
    The records of a break-glass command that the runner does not write, kept
    off the draw thread: ``request.json`` when a command is asked, and
    ``end.json`` for an end no process came before -- refused, withdrawn, or
    approved and never handed to a runner. ``run.json`` and every other end are
    the runner's own, written on its command's worker.

    **One worker, in the order submitted**, started by the first submit, so a
    command's request is on disk before anything queued behind it. ``request``
    and ``end`` queue and return; ``drain`` hands the draw thread what was
    settled since it last asked. ``report`` may be called from any thread: the
    runner's callback says through it that an end it wrote did not land.

    It also holds which sessions have had their records read back in this
    process (``claim_restore``), so each is read once, and what those reads
    fell short by (``shortfalls``): both are written by the recall worker and
    by the asyncio thread, under one lock, and ``shortfalls`` is replaced whole.

    A daemon, as the other writers' workers are: a write held by a dead mount
    must not hold the exit, and ``close`` waits a bounded time for it.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = root
        self.shortfalls = CommandShortfalls()
        self._jobs: queue.SimpleQueue[tuple[_Write, Command, str] | None] = queue.SimpleQueue()
        self._reports: queue.SimpleQueue[CommandFileReport] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._closed = False
        self._restored: set[str] = set()

    def request(self, command: Command) -> None:
        """Queue ``request.json`` for a command that was just asked."""
        self._submit(commandfile.write_request, command, commandfile.REQUEST_NAME)

    def end(self, command: Command) -> None:
        """Queue ``end.json`` for a command that ended with no run recorded."""
        self._submit(commandfile.write_end, command, commandfile.END_NAME)

    def report(self, report: CommandFileReport) -> None:
        self._reports.put(report)

    def drain(self) -> tuple[CommandFileReport, ...]:
        out: list[CommandFileReport] = []
        while True:
            try:
                out.append(self._reports.get_nowait())
            except queue.Empty:
                return tuple(out)

    def claim_restore(self, session_id: str) -> bool:
        """
        Whether the caller is the one to read ``session_id``'s records back:
        True once per session, and False ever after.
        """
        with self._lock:
            if session_id in self._restored:
                return False
            self._restored.add(session_id)
            return True

    def fell_short(self, unreadable: int, newer: int, unlisted: int) -> None:
        with self._lock:
            held = self.shortfalls
            self.shortfalls = CommandShortfalls(
                unreadable=held.unreadable + unreadable,
                newer=held.newer + newer,
                unlisted=held.unlisted + unlisted,
            )

    def close(self, timeout: float) -> bool:
        """
        Let the worker finish what is queued, for at most ``timeout`` seconds.
        False when it had not finished. Nothing is written after this: a later
        submit is reported unwritten.
        """
        with self._lock:
            self._closed = True
            worker = self._worker
        if worker is None:
            return True
        self._jobs.put(None)
        worker.join(timeout)
        return not worker.is_alive()

    def _submit(self, write: _Write, command: Command, name: str) -> None:
        with self._lock:
            closed = self._closed
            if not closed and self._worker is None:
                self._worker = threading.Thread(
                    target=self._work, name="command-files", daemon=True
                )
                self._worker.start()
        if closed:
            self.report(CommandFileReport(command.id, name, commandfile.Unwritten(_FILES_CLOSED)))
            return
        self._jobs.put((write, command, name))

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            write, command, name = job
            result: commandfile.Written | commandfile.Unwritten
            try:
                result = write(command, self.root)
            except Exception as exc:  # noqa: BLE001 - one record's failure must not end the worker
                result = commandfile.Unwritten(f"{type(exc).__name__}: {exc}")
            self.report(CommandFileReport(command.id, name, result))


# Why an approved command is ended at once in a process with no runner.
_NO_RUNNER = "this build is not running commands: "
_NO_RUNNER_FAKE = "the fake driver runs nothing on this machine"
_NO_RUNNER_NONE = "no runner was started"

# How long past its own timeout a command handed to the runner is waited for
# before the shell ends it itself (``_check_for_overdue_commands``). The runner
# needs, beyond the timeout, the time between its two signals, its wait for the
# shell to be reaped, its last read of the pipe and two small writes; the rest
# is margin for a disk that is slow and not dead.
COMMAND_OVERDUE_S = commandrun.KILL_GRACE_S + commandrun.REAP_S + commandrun.DRAIN_S + 60.0

OVERDUE = (
    "pptmstr's runner reported no end for it within its timeout and"
    f" {COMMAND_OVERDUE_S:.0f}s more"
)


def _new_command_runner(state: AppState) -> commandrun.Runner:
    """
    The runner of this process's commands, on the fleet writer's root, which is
    where a session's other files are. A granted run's directories are looked up
    in ``state.session_writable``, which only ``_launch`` fills, so a session
    launched without grants has its granted runs refused.
    """
    return commandrun.Runner(
        _command_ended(state),
        root=state.fleet_writer.root,
        writable=state.session_writable.get,
    )


def _command_ended(state: AppState) -> Callable[[commandrun.Ended], None]:
    """
    The runner's callback: a command's end, put on the queue as the intent that
    closes it, and a report when the runner could not write ``end.json`` or
    ``started.json``. Processes it started that outlived it in a session of
    their own are logged. What was taken out of the environment for this command's
    directory, beyond what is taken out for every directory and shown on its
    row, is logged: the row is drawn before the directory is looked at.

    **Called on the command's worker thread.** ``Bridge.emit`` is a put on a
    ``queue.Queue`` and is the crossing every other thread uses; the report is a
    put on a ``SimpleQueue``. Neither blocks, and nothing here touches the store
    or a pane. It raises nothing: the runner hands what a callback raises to
    ``threading.excepthook``, and the intent would be lost with it.
    """

    def on_end(ended: commandrun.Ended) -> None:
        try:
            end = ended.command.end
            if end is None:
                return
            state.bridge.emit(CommandEnded(ended.command.id, end))
            files = state.command_files
            if files is not None and isinstance(ended.record, commandfile.Unwritten):
                files.report(
                    CommandFileReport(ended.command.id, commandfile.END_NAME, ended.record)
                )
            if files is not None and isinstance(ended.started, commandfile.Unwritten):
                files.report(
                    CommandFileReport(ended.command.id, commandfile.STARTED_NAME, ended.started)
                )
            if end.escaped_remark is not None:
                LOG.warn("command", f"{ended.command.id}: {end.escaped_remark}")
            host = state.command_host
            shown = () if host is None else host.stripped_env
            for line in ended.taken_out:
                if line not in shown:
                    LOG.warn("command", f"{ended.command.id} was run without it: {line}")
        except Exception as exc:  # noqa: BLE001 - see the docstring: this must not raise
            LOG.error("command", f"a command's end was not reported: {type(exc).__name__}: {exc}")

    return on_end


def _end_unstarted(state: AppState, command: Command, reason: str) -> None:
    """
    End, as ``NotStarted``, a command the store ordered run and no runner took.
    On the draw thread.

    The end goes through the queue like the runner's, and is applied on the
    next frame. Its ``end.json`` is queued here and says nothing was approved:
    no ``run.json`` was written for it, and an end that follows a run is
    refused without one (``commandfile.write_end``).
    """
    end = End(outcome=NotStarted(reason), at=time.time())
    state.command_handed.pop(command.id, None)
    state.bridge.emit(CommandEnded(command.id, end))
    LOG.error("command", f"{command.id} was approved and did not start: {reason}")
    _not_done(state, f"{command.id} was approved and did not start: {reason}")
    files = state.command_files
    if files is not None:
        files.end(dataclasses.replace(command, run=None, stop_asked_at=None, end=end))


def _run_command(state: AppState, command: Command) -> None:
    """
    Carry out the store's order to run ``command``: hand it to the runner, or
    end it here. **Every order ends in one of the two**, so no command is left
    running with nothing behind it.

    ``Runner.start`` reserves a slot, starts a thread and returns: no file is
    touched and nothing is waited for, except where no thread can be made at
    all, which the runner answers by producing the end on this thread.

    What is handed over is the record the store built from the approval, whole:
    the string, the shell, the directory and the timeout are its ``run``'s.
    """
    runner = state.command_runner
    if runner is None:
        why = _NO_RUNNER_FAKE if state.fake else _NO_RUNNER_NONE
        _end_unstarted(state, command, _NO_RUNNER + why)
        return
    try:
        runner.start(command)
    except Exception as exc:  # noqa: BLE001 - an order that raised is still owed an end
        LOG.debug("command", traceback.format_exc())
        _end_unstarted(state, command, f"the runner did not take it: {type(exc).__name__}: {exc}")
        return
    bound = command.run.timeout_s if command.run is not None else 0.0
    state.command_handed[command.id] = time.monotonic() + bound + COMMAND_OVERDUE_S


def _stop_command(state: AppState, command_id: CommandId) -> None:
    """
    Carry out the store's order to kill a running command. The end is the
    runner's to report; this only asks.
    """
    runner = state.command_runner
    if runner is None:
        return
    try:
        runner.stop(command_id, at=time.time())
    except Exception as exc:  # noqa: BLE001 - said to the operator, who believes it was asked
        reason = f"{type(exc).__name__}: {exc}"
        LOG.error("command", f"{command_id}: the cancel did not reach the runner: {reason}")
        _not_done(
            state,
            f"{command_id} was not cancelled: the runner could not be asked ({reason});"
            " its timeout still ends it",
        )


def _check_for_overdue_commands(state: AppState, now: float | None = None) -> None:
    """
    End, as ``EndUnknown``, a command that was handed to the runner and that
    the runner has reported no end for ``COMMAND_OVERDUE_S`` past its timeout.

    The runner ends everything it takes, and this is for the case where that
    did not hold -- its worker died, or is held by a write that will not
    return. Without it such a command is "running" for good: its row stays, its
    session can run nothing else, and no cancel reaches a worker that is gone.
    ``EndUnknown`` is the honest end: the process may have finished, may have
    been killed, and may be alive. Nothing is written for it, since no
    ``end.json`` is what that outcome means on disk. The runner is told to give
    the command up (``_abandon_command``), and the end it records if its worker
    ever returns is ``EndUnknown`` too.

    On the monotonic clock, as the runner's timeout is: the wall clock moves
    across a suspend and the timeout does not.
    """
    if not state.command_handed:
        return
    snap = state.frame_snap
    if snap is None:
        return
    now = time.monotonic() if now is None else now
    for command_id, due in list(state.command_handed.items()):
        held = snap.commands.get(command_id)
        if held is None or held.state is not CommandState.RUNNING:
            del state.command_handed[command_id]
        elif now >= due:
            del state.command_handed[command_id]
            state.bridge.emit(CommandEnded(command_id, End(outcome=EndUnknown(), at=time.time())))
            LOG.error("command", f"{command_id}: {OVERDUE}; it is shown as ended, end unknown")
            killed = _abandon_command(state, command_id)
            _not_done(state, f"{command_id}: {OVERDUE}. {killed}")


def _check_for_due_check_ins(state: AppState, now: float | None = None) -> None:
    """
    Say to the store that a pause's check-in has passed
    (``intents.LinkCheckInDue``, R10 of
    planning/2026-11-20-a-lead-reads-what-is-pending.md), once for each pause
    in force whose check-in is at or before ``now`` and that the store has not
    marked told (``model.PeerWakes.check_in``). The store decides whom it is
    told to, and tells it once whatever this says; ``check_ins_said`` only
    keeps this from saying it on every frame before the apply.

    On the wall clock, unlike ``_check_for_overdue_commands``' monotonic one:
    a check-in is a wall-clock instant the operator or a lead named as a date,
    so a suspend that passes it has passed it.
    """
    snap = state.frame_snap
    if snap is None:
        return
    now = state.frame_wall if now is None else now
    due: set[tuple[str, float, float]] = set()
    for link_id in snap.pauses:
        pause = snap.pause_on(link_id)
        if pause is None or now < pause.check_in:
            continue
        told = snap.peer_wakes.get(link_id)
        if told is not None and told.check_in is not None and told.check_in.pause == pause:
            continue
        due.add((link_id, pause.set_at, pause.check_in))
    for key in sorted(due - state.check_ins_said):
        state.bridge.emit(LinkCheckInDue(*key))
    state.check_ins_said = due


ABANDONED = (
    "Every process group found in its shell's session is being sent SIGKILL and its session"
    " here can be given another command; whether anything of it survived was not seen"
)
NOT_ABANDONED = "It may still be running: the runner could not be told to give it up"
NOT_HELD = (
    "It may still be running: the runner no longer holds it, so there was nothing it" " could kill"
)


def _abandon_command(state: AppState, command_id: CommandId) -> str:
    """
    Have the runner give up a command the store has just ended without it, and
    say what that did. The runner frees the session's slot and kills what it
    finds in the shell's session from a thread of its own (``Runner.abandon``):
    without that the store would show the session free while the runner turned
    every later command of it away.
    """
    runner = state.command_runner
    if runner is None:
        return NOT_ABANDONED
    try:
        held = runner.abandon(command_id)
    except Exception as exc:  # noqa: BLE001 - said to the operator in the same notice
        LOG.error("command", f"{command_id}: not abandoned: {type(exc).__name__}: {exc}")
        return NOT_ABANDONED
    return ABANDONED if held else NOT_HELD


def _record_commands(state: AppState) -> Observer:
    """
    The commands' half of the observer: what each applied step means for a
    command's files (``command.owed_records``), queued for ``CommandFiles``,
    and which commands came from a file (``AppState.command_restored``).

    The one thing read off the intent is whether the step is a restore; the
    rest is the difference between the two snapshots' commands.

    **It does not raise**, for the reason ``_record_board`` gives. A step it
    could not derive is a record a command does not get, said once.
    """

    def observe(before: Snapshot, intent: Intent, after: Snapshot, now: float) -> None:
        if after.commands is before.commands:
            return
        try:
            files = state.command_files
            restoring = isinstance(intent, CommandsRestored)
            for owed in owed_records(before.commands, after.commands, restoring=restoring):
                match owed:
                    case FromFile(command_id):
                        state.command_restored.add(command_id)
                    case RequestOwed(asked):
                        if files is not None:
                            state.command_pending.add(asked.id)
                            files.request(asked)
                    case EndOwed(ended):
                        if files is not None:
                            files.end(ended)
                    case _:
                        assert_never(owed)
        except Exception as exc:  # noqa: BLE001 - see the docstring: this must not raise
            reason = f"{type(exc).__name__}: {exc}"
            if state.command_observer_failed != reason:
                state.command_observer_failed = reason
                LOG.error("command", f"a command's record could not be derived: {reason}")
                LOG.debug("command", traceback.format_exc())

    return observe


_RECORD_OF = {
    commandfile.REQUEST_NAME: "what was asked",
    commandfile.END_NAME: "how it ended",
    commandfile.STARTED_NAME: "which process it became",
}


def _read_command_reports(state: AppState) -> None:
    """
    Fold what ``CommandFiles`` settled since the last frame into what the rows
    are drawn with, on the draw thread: a request that is now on disk may be
    run, and a record that did not land is kept, in words, for its row and for
    DETAIL. The first failure of a command is the one kept, and it is logged
    once.
    """
    files = state.command_files
    if files is None:
        return
    for report in files.drain():
        if report.name == commandfile.REQUEST_NAME:
            state.command_pending.discard(report.command_id)
        if isinstance(report.result, commandfile.Written):
            continue
        if report.command_id in state.command_unrecorded:
            continue
        what = _RECORD_OF.get(report.name, report.name)
        said = f"{what} is not recorded on disk: {report.result.reason}"
        state.command_unrecorded[report.command_id] = said
        LOG.error("command", f"{report.command_id}: {said}")


NOT_RUN = "not run: "
NOT_REFUSED = "not refused: "
NOT_CANCELLED = "not cancelled: "
NO_SESSION_DIRECTORY = (
    "this session's record names no directory, and a command runs in its session's"
)
REQUEST_UNRECORDED = "nothing runs without a record of what was asked, and this command has none"
REQUEST_PENDING = (
    "what was asked is still being written to disk, and nothing runs before it is."
    " Press run again"
)
NO_LONGER_ASKED = "it is no longer waiting for you"
NO_LONGER_RUNNING = "it is not running"


def _approve_command(state: AppState, command_id: CommandId, text: str, timeout_s: int) -> None:
    """
    The row's second press of Run: send the operator's approval, or say why
    nothing was sent.

    **The store is asked first** (``Snapshot.command_approval_refusal``), on
    the snapshot the frame was drawn from. The reducer's arm is a silent no-op
    for an approval it would not apply, and nobody is parked on one to be told.

    The shell is the one found at startup and the directory is the session's
    own, read off its root's record: the tool told the agent the command runs
    in the session's directory. A command whose request is not on disk is not
    approved here, although the runner would end it ``NotStarted`` for the same
    reason: that would spend the asker's request on a failure this already
    knows of, and the operator can refuse it with the reason instead.
    """
    snap = state.frame_snap
    if snap is None:
        return
    refusal = snap.command_approval_refusal(command_id, text, timeout_s)
    if refusal is not None:
        _not_done(state, NOT_RUN + (_ended_first(snap, command_id) or refusal.sentence))
        return
    host = state.command_host
    if host is None or host.shell is None:
        why = "no shell was looked for" if host is None else (host.no_shell or "no usable shell")
        _not_done(state, f"{NOT_RUN}there is no shell to give it to ({why})")
        return
    root = snap.nodes.get((snap.commands[command_id].session_id, None))
    cwd = root.cwd if root is not None else None
    if not cwd:
        _not_done(state, NOT_RUN + NO_SESSION_DIRECTORY)
        return
    if command_id in state.command_unrecorded:
        _not_done(state, f"{NOT_RUN}{REQUEST_UNRECORDED} ({state.command_unrecorded[command_id]})")
        return
    if command_id in state.command_pending:
        _not_done(state, NOT_RUN + REQUEST_PENDING)
        return
    state.bridge.emit(
        CommandApproved(
            command_id=command_id,
            text=text,
            shell=host.shell,
            cwd=cwd,
            timeout_s=timeout_s,
            at=time.time(),
        )
    )
    state.command_approving.add(command_id)


WITHDRAWN_FIRST = "its asker withdrew it before it could run"
NOT_APPLIED = (
    "the approval was not applied, and nothing was started. Read the row again: it"
    " says where the command stands now"
)


def _ended_first(snap: Snapshot, command_id: CommandId) -> str | None:
    """
    Why a command the operator pressed Run on has no run, when the reason is
    that it ended first, or None.
    """
    held = snap.commands.get(command_id)
    if held is None or held.end is None or held.run is not None:
        return None
    if isinstance(held.end.outcome, CommandWithdrawnEnd):
        return WITHDRAWN_FIRST
    return None


def _check_for_unstarted_runs(state: AppState) -> None:
    """
    Say so when an approval the operator sent started nothing.

    The row asks the store before it sends (``_approve_command``), on the
    snapshot the frame was drawn from, and the asker's withdrawal may already
    be in the queue behind that snapshot. The reducer then applies the
    withdrawal and drops the approval without a word, and the operator, who
    pressed Run twice, would be left believing a command ran.

    Called once a frame after the queue is applied, so every id here was sent
    in an earlier frame and has been through the reducer.
    """
    if not state.command_approving:
        return
    snap = state.frame_snap
    if snap is None:
        return
    sent, state.command_approving = state.command_approving, set()
    for command_id in sorted(sent):
        held = snap.commands.get(command_id)
        if held is not None and held.run is not None:
            continue
        _not_done(state, NOT_RUN + (_ended_first(snap, command_id) or NOT_APPLIED))


def _refuse_command(state: AppState, command_id: CommandId, reason: str) -> None:
    """
    The row's second press of Refuse. A reason over the store's bound is not
    sent and not cut: the arm would drop it without a word.
    """
    snap = state.frame_snap
    if snap is None:
        return
    held = snap.commands.get(command_id)
    if held is None or held.state is not CommandState.ASKED:
        _not_done(state, NOT_REFUSED + NO_LONGER_ASKED)
        return
    if len(reason) > MAX_COMMAND_REFUSAL_CHARS:
        _not_done(
            state,
            f"{NOT_REFUSED}the reason is {len(reason) - MAX_COMMAND_REFUSAL_CHARS:,} characters"
            f" over the {MAX_COMMAND_REFUSAL_CHARS:,} one may be. Nothing was sent",
        )
        return
    state.bridge.emit(CommandRefused(command_id=command_id, reason=reason, at=time.time()))


def _cancel_command(state: AppState, command_id: CommandId) -> None:
    """The row's second press of Cancel, for a command that is running."""
    snap = state.frame_snap
    if snap is None:
        return
    held = snap.commands.get(command_id)
    if held is None or held.state is not CommandState.RUNNING:
        _not_done(state, NOT_CANCELLED + NO_LONGER_RUNNING)
        return
    state.bridge.emit(CommandStopAsked(command_id=command_id, at=time.time()))


def _command_rows(state: AppState) -> inbox.CommandRows | None:
    """
    What the inbox and DETAIL draw a command with this frame, or None when no
    shell was looked for.

    The three presses are the operator's and reach the store as intents; what
    the store then orders is carried out by ``apply_intents``. With no shell
    the view offers no Run, and refuse still works.
    """
    host = state.command_host
    if host is None:
        return None
    restored: AbstractSet[CommandId] = state.command_restored
    return inbox.CommandRows(
        state=state.commands,
        shell=host.shell,
        stripped_env=host.stripped_env,
        actions=command_view.Actions(
            on_run=lambda command_id, text, timeout_s: _approve_command(
                state, command_id, text, timeout_s
            ),
            on_refuse=lambda command_id, reason: _refuse_command(state, command_id, reason),
            on_stop=lambda command_id: _cancel_command(state, command_id),
        ),
        now=state.frame_wall,
        wired=True,
        unrecorded=state.command_unrecorded,
        restored=restored,
        on_check=lambda command_id: _check_survivor(state, command_id),
        checked=state.command_checked,
        on_release=lambda command_id: _release_survivor(state, command_id),
    )


@dataclass
class AppState:
    """
    Everything the callbacks need. Not application state in the store's sense -- it
    is the wiring, plus the presentation state the store deliberately does not own.
    """

    store: Store
    bridge: Bridge
    settings: settings_mod.Settings
    # One cursor. It is either on an obligation or on a node, and whichever it is
    # on, the other is derived -- see ui/focus.py for why two were unfixable.
    focus: focus_mod.FocusState = field(default_factory=focus_mod.FocusState)
    # The card an open Session menu was opened for; None while it is closed.
    menu_latch: main_menu.Latch | None = None
    review: review.ReviewState = field(default_factory=review.ReviewState)
    detail_pane_state: detail.DetailState = field(default_factory=detail.DetailState)
    compose: compose.ComposeState = field(default_factory=compose.ComposeState)
    # The operator's unsent answers to decisions, typed at the inbox row and read
    # by DETAIL: one object, so the two panes cannot hold different drafts.
    decisions: decision_view.DecisionState = field(default_factory=decision_view.DecisionState)
    # The question each session's pinned card showed last frame, so an older one
    # that turns up cannot displace the one being answered.
    question_card: question_card.CardState = field(default_factory=question_card.CardState)
    # What the operator is part-way through on a break-glass command's row: an
    # edit, a timeout, an armed press. One object for the inbox and DETAIL.
    commands: command_view.CommandViewState = field(default_factory=command_view.CommandViewState)
    # The shell a command would be given to and what is taken out of its
    # environment, looked for once by ``_start``. None is a state nothing looked
    # for, and then no pane is handed anything to draw a command with
    # (``_command_rows``): "no usable shell" is a finding, and this is not one.
    command_host: CommandHost | None = None
    # The one runner of break-glass commands in this process, or None: this is
    # the fake driver's run. With none, an order to run is ended at once
    # (``_run_command``).
    command_runner: commandrun.Runner | None = None
    # Every directory each session launched with grants can write, by session
    # id (``launcher.session_writable``): what the runner bounds a granted run's
    # search paths by. Written by ``_launch`` on the asyncio thread and read by
    # the runner's worker with one ``get`` of a frozen value, with no lock. A
    # session with no entry has its granted runs refused.
    session_writable: dict[str, commandrun.SessionWritable] = field(default_factory=dict)
    # The writer of the command records the runner does not write, or None
    # under the fake driver, which records nothing.
    command_files: CommandFiles | None = None
    # Commands whose ``request.json`` is queued and not yet reported. Run is
    # not sent for one of these. Draw thread only, as the three below are.
    command_pending: set[CommandId] = field(default_factory=set)
    # Why a command's record is not on disk, in words, by command: the first
    # failure of each. Shown on its row and in DETAIL.
    command_unrecorded: dict[CommandId, str] = field(default_factory=dict)
    # The commands that reached the store from a file and not from an agent in
    # this window. A file does not say whether the asker read the result.
    command_restored: set[CommandId] = field(default_factory=set)
    # When each command handed to the runner is overdue, on the monotonic
    # clock. See ``_check_for_overdue_commands``.
    command_handed: dict[CommandId, float] = field(default_factory=dict)
    # Each pause whose check-in has been said passed (``intents.LinkCheckInDue``)
    # and that the store has not yet marked told, as (link, set_at, check_in),
    # so a frame before the apply does not say it again. See
    # ``_check_for_due_check_ins``.
    check_ins_said: set[tuple[str, float, float]] = field(default_factory=set)
    # The approvals sent since the queue was last applied, to be looked for in
    # the next snapshot. See ``_check_for_unstarted_runs``.
    command_approving: set[CommandId] = field(default_factory=set)
    # What the last look for each command left running unsupervised found, in
    # words, and the looks that have answered and not been read yet: a look
    # reads ``/proc`` and a file, on a thread of its own.
    command_checked: dict[CommandId, str] = field(default_factory=dict)
    command_checks: queue.SimpleQueue[tuple[CommandId, str]] = field(
        default_factory=queue.SimpleQueue
    )
    # The command observer's last failure, so one that fails on every step is
    # said once. See ``_record_commands``.
    command_observer_failed: str | None = None
    launcher: launcher.LauncherState = field(default_factory=launcher.LauncherState)
    settings_dialog: settings_dialog.DialogState = field(
        default_factory=settings_dialog.DialogState
    )
    # Every session's resume form, and which one is up. Its own modal and not
    # the launcher's: see ``ui/resume_form``.
    resume: resume_form.ResumeForms = field(default_factory=resume_form.ResumeForms)
    # The link form a card's "Link leads…" opens (``ui/link_form``).
    link: link_form.LinkForms = field(default_factory=link_form.LinkForms)
    # The pause form a card's "Pause #name…" opens (``ui/pause_form``).
    pause: pause_form.PauseForms = field(default_factory=pause_form.PauseForms)
    # The charter form a card's "Edit charter of #name…" opens (``ui/charter_form``).
    charter: charter_form.CharterForms = field(default_factory=charter_form.CharterForms)
    # Which models the launcher offers. Probed once on a worker at startup and the list
    # in code until that answers, so it is readable from the first frame and there is no
    # "not yet known" state for a caller to draw.
    catalog: model_catalog.Catalog = field(default_factory=model_catalog.Catalog)
    rail: rail.RailState = field(default_factory=rail.RailState)
    # The card menus of the fleet pane, and the two modals they open: Details and
    # the close confirmation. One object, which is also what the frame asks
    # whether its keys belong to an open menu (``_handle_keys``).
    cards: session_menu.MenuState = field(default_factory=session_menu.MenuState)
    board: board_pane.BoardState = field(default_factory=board_pane.BoardState)
    brief: brief_pane.BriefState = field(default_factory=brief_pane.BriefState)
    transcripts: transcript_pane.TranscriptState = field(
        default_factory=transcript_pane.TranscriptState
    )
    # How tall SESSION's composer and the separator above it were last frame,
    # which is what the scrollback above them leaves room for (``_scrollback_height``).
    # Until a frame has measured it, a little more than the one measured at the
    # defaults: 152 px of composer and 11 of separator at 1500x900.
    composer_room: float = 170.0
    frame: int = 0
    # Set when the palette changes; consumed at the top of the next frame. See
    # _apply_theme_if_dirty for why this cannot simply happen in post_init.
    theme_dirty: bool = True
    runner: hello_imgui.RunnerParams | None = None
    # The snapshot for the frame currently being built. Read once in pre_new_frame
    # and handed to every panel, so two panels can never disagree about the world.
    frame_snap: Snapshot | None = None
    frame_now: float = 0.0
    # The wall clock, read once beside ``frame_now``. What a closed card's "3h
    # ago" is measured against: its times are a file's, and the monotonic clock
    # above means nothing to the process that wrote them.
    frame_wall: float = 0.0
    # The health card's reconnect presses, each drawn until a reading answers it.
    reconnect_asks: health.ReconnectAsks = field(default_factory=health.ReconnectAsks)
    # When the parked-future count first exceeded what the queue is showing.
    # None while they agree. See _check_for_lost_approvals.
    lost_since: float | None = None
    lost_reported: bool = False
    # Same idea for the bus's crossing. See _check_for_stranded_requests.
    stranded_since: float | None = None
    stranded_reported: bool = False
    # Latched while the frame loop is not draining and agents are parked behind it.
    # No "since" of its own: Bridge stamps every drain, so the age is a fact the
    # Bridge already holds and a second copy here would be one more thing to keep
    # true. See _check_for_drain_stall.
    stall_reported: bool = False
    driver: FakeDriver | None = None
    pool: SessionPool | None = None
    # Every launch whose outcome has not been read yet. Appended by ``_launch``, which
    # the command line's tasks call on the asyncio thread and everything else calls on
    # the draw thread; read and emptied by ``_reap_launches`` on the draw thread. It
    # is unlocked, and what makes that sound is in ``_reap_launches``.
    launches: list[_InFlight] = field(default_factory=list)
    # Layout asked for on the command line, applied once the runner is up.
    # switch_layout needs a live runner, so it cannot happen during setup.
    pending_layout: str | None = None
    # A pane to bring to the front of its tab bar, by its label, applied at the
    # top of the next frame after any layout switch asked for with it -- the pane
    # may exist only in the layout being switched to.
    pending_pane: str | None = None
    # The one appender of board logs in this process, or None when no board is
    # recorded: ``Settings.board_log`` is off, or this is the fake driver. None
    # is the whole of the switch -- with no writer nothing is loaded, submitted
    # or created. See ``_record_board``.
    board_writer: boardsync.BoardWriter | None = None
    # The one appender of channel logs, or None where nothing is recorded --
    # ``Settings.board_log`` off, or the fake driver -- in which case a link and
    # its mail are this run's alone. See ``_record_channels``.
    channel_writer: channel_log.ChannelWriter | None = None
    # Link mail read at startup and not yet handed to the store: what each
    # link's conversation holds, until a session it is from or to is launched
    # (``LinkMail``, ``_launch``).
    link_mail: LinkMail = field(default_factory=lambda: LinkMail())
    # Why startup could not look at the channel logs, or None when it could.
    # Every link is refused while it is set: a link there may be live under the
    # name asked for, and "could not look" is not "none" (``link_leads``).
    channels_unlisted: str | None = None
    # The links New Task asked for with a launch, by channel id, each with the
    # session the launch started and the peer: put here on the asyncio thread
    # before its ``ChannelLinked`` is emitted, and taken off on the draw thread
    # when the store applies it, so a refusal is said as a launch's
    # (``_record_channels``). The queue between them orders the two.
    launch_links: dict[str, tuple[str, str]] = field(default_factory=dict)
    # The requester's checkout as each parked ``request_session`` read it, by
    # the park's id (which is the request's id): written when the call parks
    # (``_measure_request``), planned from at release (``_plan_requested``)
    # and taken by the launch (``_launch_from_request``), on the asyncio thread
    # each time. The plan is made from this and no second read, so the base is
    # the commit the row showed. Only a request ``_measure_request`` did not hold keeps one.
    # An operator's edit of ``repo`` replaces it with a reading of the edited
    # checkout before the approve (``_reread``), or drops it for a held one.
    # It is never taken, and stays for the life of the window -- one small
    # read each -- when the request is denied, abandoned (timed out, or its
    # session ended while it was parked), refused by the handler at release
    # before the shell is asked (the seen stamp, the arguments, the ceiling,
    # the links, the count), or cancelled after the read.
    request_reads: dict[str, CheckoutRead] = field(default_factory=dict)
    # The project rules each parked request for a session in place was read with, by
    # the park's id: the ones its row lists. Written beside its reading in
    # ``request_reads`` (``_measure_in_place``), dropped with it (``_reread``) and taken
    # by the launch (``_launch_from_request``), which refuses when the directory's
    # settings read then carry other rules (``_in_place_release_hold``). A worktree's
    # rules are its base commit's, which nothing moves, so it keeps none here.
    request_rules: dict[str, ProjectRules] = field(default_factory=dict)
    # The worktree each released request's launch makes, by its id: planned once
    # from ``request_reads`` before the handler records it (``_plan_requested``)
    # and taken by its launch (``_launch_from_request``), on the asyncio thread
    # both times, so ``request.json`` and the launch name one plan. It stays,
    # one small plan each, for a release the handler refuses after planning --
    # the count, or a record it cannot write or that a release of the same id
    # wrote first.
    request_plans: dict[str, NewWorktree | NewClone | InPlace] = field(default_factory=dict)
    # The links of a held launch the pool discarded before announcing it
    # (``AgentSession.on_discarded``): put here on the asyncio thread, and said
    # and taken out of ``launch_links`` on the draw thread
    # (``_say_discarded_links``), since no ``ChannelLinked`` of theirs will come.
    links_discarded: queue.SimpleQueue[ChannelLinked] = field(default_factory=queue.SimpleQueue)
    # Why ``settings.board_log`` is off when that is not what the file says: what
    # ``settings.read`` could not read at startup. None for a clean read. It is
    # the reason the pane gives for an unrecorded board, and what ``_save`` hands
    # ``settings.save`` so that the fail-safe value is never written back.
    board_log_unread: settings_mod.BoardLogUnread | None = None
    # The first save ``settings.save`` refused, kept because the operator is told
    # of it once (``_save``) and the status bar goes on saying it. None while
    # every save has been taken.
    unsaved: settings_mod.Unsaved | None = None
    # The operator's template files that did not load at startup, each with its
    # reason (``template_files.TemplateRefused``): logged once there, and kept
    # for the surfaces that choose a template to say.
    templates_refused: tuple[template_files.TemplateRefused, ...] = ()
    # What is known of each session's log, by session id. The asyncio thread adds
    # a session when its launch is taken by the pool and never touches the entry
    # again; the draw thread replaces entries that exist and adds none. So no key
    # has two writers, and it is unlocked for the reason ``launches`` is.
    board_logs: dict[str, board_pane.LogState] = field(default_factory=dict)
    # The addresses each restored session's log had for its earlier agents, kept
    # because a session is read back once per process and may be relaunched more
    # than once: every later run under the id is constructed with the same table.
    # Read and written on the asyncio thread only.
    restored_addresses: dict[str, dict[str, str | None]] = field(default_factory=dict)
    # The newest session the pool took under each id. A relaunch under an id this
    # process has already run is constructed with that run's address table
    # (``_carried_addresses``): the store still holds the earlier run's sub-agent
    # records and the board names them, so a driver that started an empty table
    # would hand their names out again. Kept after the pool lets a session go,
    # because the records are. Written on the asyncio thread only, which is the
    # thread a session's table changes on. The draw thread reads one entry of it,
    # in ``_held``, for the facts Details shows that only the session object has:
    # one lookup, and attributes that are each written whole.
    ran: dict[str, AgentSession] = field(default_factory=dict)
    # The one writer of session files in this process. Always there, the fake
    # driver's run included, because it is also what answers "when was this
    # session last active" (``FleetWriter.last_active``). It writes only for a
    # session it was told to admit, and ``fake`` is what stops the telling.
    fleet_writer: fleetsync.FleetWriter = field(default_factory=fleetsync.FleetWriter)
    # Whether this is the scripted driver's run. No session is admitted to the
    # fleet writer and no fleet is recalled: a file written here would come back
    # at the next real start as a card for a session the CLI never had.
    fake: bool = False
    # What ``boardsync.migrate`` did at startup, or None when it was not run:
    # board logging is off, or this is the fake driver. Read for the reason a
    # session's log was left at the old path (``_left_behind``).
    migration: boardsync.Migration | None = None
    # What the session files said the fleet was, or None until the recall worker
    # has answered -- and for good under the fake driver. Assigned once and
    # whole by that worker; the draw thread reads the reference.
    fleet: fleetsync.Fleet | None = None
    # Where the CLI's naming puts each recalled session's transcript, by session
    # id, for the line a closed card's transcript pane draws. Worked out by the
    # recall worker, because the naming resolves the directory, and assigned
    # whole before the first recalled card is emitted.
    closed_paths: dict[str, str] = field(default_factory=dict)
    # The last refusal the store gave to taking each session off the fleet, by
    # session id. An entry is dropped when a later ask for the session is taken.
    # Written by ``apply_intents`` alone.
    detach_refused: dict[str, DetachRefusal] = field(default_factory=dict)
    # Wakes the store ordered and not yet sent, by session id, in the order
    # given, and when each session's is sent (``_hold_wake``, ``_send_wakes``).
    # Written by ``apply_intents`` alone.
    wakes: dict[str, list[effects.SessionWoken]] = field(default_factory=dict)
    wake_due: dict[str, float] = field(default_factory=dict)
    # Each wake said handed to its session whose pool answer is not yet in,
    # by session id and link id: the hand-over's future, which answers why no
    # session took it, or None when one did (``_read_wake_outcomes``). A later
    # word on the same session and link replaces it, so an answer is only
    # said of the wake the store's record is about. Written on the draw thread.
    wakes_handed: dict[tuple[str, ChannelId], concurrent.futures.Future[str | None]] = field(
        default_factory=dict
    )
    # Each wake handed to its session that named channel decisions answered or
    # dismissed, whose pool answer is not yet in: the session, the decisions,
    # and the hand-over's future. Said named (``intents.DecisionWakeSent``)
    # only once that answers that a session took it (``_read_wake_outcomes``).
    # Written on the draw thread.
    decisions_handed: list[
        tuple[str, frozenset[DecisionId], concurrent.futures.Future[str | None]]
    ] = field(default_factory=list)
    # One timer per question between leads that is owed an answer
    # (``Snapshot.awaiting_answer``): when it is due, on the store's clock, or
    # ``math.inf`` once its ``PeerQuestionAged`` is sent. ``question_seq`` is
    # the store's ``seq`` they were last armed against. Written by
    # ``apply_intents`` alone (``_age_questions``).
    question_due: dict[ConcernId, float] = field(default_factory=dict)
    question_seq: int = -1
    # The fleet observer's last failure, so one that fails on every step is said
    # once. See ``_record_fleet``.
    fleet_observer_failed: str | None = None
    # Why the recall worker ended without an answer, or None. ``fleet`` stays
    # None then, which is also what it is before the worker has answered, so
    # this is what tells the status bar the closed cards are not coming.
    recall_failed: str | None = None
    # The last text each session was handed in this window, by session id: the
    # opening text of its latest run that reached the CLI, or a later send its
    # client took. What the resume form's message box opens with for a session
    # that ran here; a closed card's comes from its file (``Recalled``). Written
    # on the asyncio thread, one whole string per key; the draw thread reads one
    # entry when a form is opened.
    last_sent: dict[str, str] = field(default_factory=dict)
    # Each operator message handed to the asyncio thread whose answer is not
    # yet read: the node, the text, and the send's future (``_send``). Read on
    # the draw thread each frame (``_read_sends``), and only there.
    sends: list[tuple[NodeId, str, concurrent.futures.Future[Sent]]] = field(default_factory=list)
    # What a card's control was asked to do and did not, in words, oldest first:
    # a removal the store or the pool refused, a gate move the driver or the
    # directory refused. Shown until dismissed (``_draw_not_done``). Appended
    # and cleared on the draw thread only.
    not_done: list[str] = field(default_factory=list)
    # Each link whose log the operator has been told is behind, with when they
    # were last told (``time.monotonic``), until the writer holds nothing for
    # it (``_watch_links_behind``).
    links_behind: dict[channel_facts.LinkKey, float] = field(default_factory=dict)
    # The watched links a fact of which was given up on while they were behind:
    # when one clears it is not said to have every fact written.
    links_lost: set[channel_facts.LinkKey] = field(default_factory=set)
    # How many frames the notice for ``not_done`` has been drawn for; its keys
    # are read from the second, as a card's confirmation reads its own.
    not_done_frames: int = 0
    # Held across "read or move a session's gate, then queue what the file is
    # to say of it". Two threads do that: the draw thread moves a gate and
    # queues the move, and the asyncio thread reads the gate a run started
    # under and queues the launch. The writer keeps the later of two values
    # queued for one key, so the read and its queueing must not straddle the
    # other thread's move and its queueing, or the file keeps the older rung.
    # Nothing blocks with it held: a queueing performs no IO.
    gate_writes: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # Per session id, how many mode changes the operator has pressed
    # (``_restart_as``), and the restart still on its way to the pool, if any
    # (``_PendingRestart``). A restart reaches ``SessionPool.submit`` only if
    # no later press has moved the count, so the last press is the one in
    # force and not the last submit. Both are read and written only with
    # ``restart_lock`` held: by the draw thread at a press, and by the loop
    # across the check and the submit, which it does with no await between,
    # so a press lands wholly before a submit or wholly after it. The draw
    # thread also reads ``pending_restarts`` alone, one entry, for display.
    # Nothing blocks with the lock held: a submit and a press perform no IO.
    restart_counts: dict[str, int] = field(default_factory=dict)
    pending_restarts: dict[str, _PendingRestart] = field(default_factory=dict)
    restart_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


# Why no board is recorded in a process that has no writer, for the board pane:
# the two that are somebody's choice. The third is ``AppState.board_log_unread``.
_LOG_SWITCHED_OFF = "switched off: board_log in settings.json"
_LOG_FAKE = "the fake driver's boards are not logged"


def apply_intents(state: AppState) -> None:
    """
    Drain the queue, apply it, answer what it asked, and hand what it did to
    the board log and to the session files. The part of a frame that changes the
    store, and the only production caller of ``Store.apply_all``.

    **No file is touched here.** ``_record_board``, ``_record_fleet`` and
    ``_record_commands`` derive values and queue them, and each writer's
    ``drain`` copies a list under a lock no write holds; the writes are on the
    writers' own threads. An order to run a command is handed to the runner,
    which does everything for it on a thread of that command's own.

    **The observer is built whether or not a board is recorded.** A session's
    file is written with ``board_log`` off as well, and the two halves fail
    apart: see ``_observer``.
    """
    writer = state.board_writer
    # Ahead of the drain, so the pool's answer on a wake is applied in this batch.
    _read_wake_outcomes(state)
    # One clock for the whole batch, the same one the frame is built against, so a
    # node's state_since and the wait times drawn from it agree to the frame.
    settled = state.store.apply_all(
        state.bridge.drain(), now=state.frame_now, observe=_observer(state, writer)
    )
    if not state.links_discarded.empty():
        _say_discarded_links(state, state.store.snapshot())
    # Answered here, in the same breath as the apply that produced them. Every
    # effect corresponds to an intent this batch applied, so nothing is replied to
    # speculatively and nothing survives the frame -- which is what keeps a bus
    # request from becoming a second kind of lost approval.
    for effect in settled:
        if isinstance(effect, effects.SessionDetachSettled):
            # The operator's own ask and not an agent's: nobody is parked on it,
            # so it is kept for the surface that asked and the bridge is not
            # handed an effect it has no request for.
            _note_detach(state, effect)
            continue
        if isinstance(effect, effects.CommandToRun):
            # An order to this shell and not an answer to anybody. Handed to
            # the bridge it would be dropped, and the command would be running
            # with nothing behind it.
            _run_command(state, effect.command)
            continue
        if isinstance(effect, effects.CommandToStop):
            _stop_command(state, effect.command_id)
            continue
        if isinstance(effect, effects.SessionWoken):
            # An order to this shell, as the two above are.
            _hold_wake(state, effect)
            continue
        state.bridge.settle(effect)
    _send_wakes(state)
    _age_questions(state)
    if writer is not None:
        _read_board_reports(state, writer.drain())
    if state.channel_writer is not None:
        _read_channel_reports(state.channel_writer.drain(), state)
        _watch_links_behind(state, state.channel_writer, time.monotonic())
    _read_fleet_reports(state.fleet_writer.drain())
    _read_command_reports(state)


WAKE_WINDOW_S = 2.0
"""
How long a session's first wake waits for more before it is sent. Each wake
costs the session a turn, and an operator answering three decisions in a row
answers them seconds apart: this makes the three one message, and holds none
of them longer than this.
"""

# A session in one of these has no turn to be woken into.
_UNWAKEABLE = frozenset({AgentState.DONE, AgentState.CANCELLED, AgentState.FAILED})

# A root in one of these is inside a turn. A wake handed to it now is attached
# beside the turn's next tool result and can be consumed without being acted on;
# with no tool call left it runs as a turn of its own after this one, on mail
# the turn may have read since (CLI 2.1.300, the A4 "Measured again" paragraph
# of planning/2026-11-29-a-session-never-fails-silently.md). Nothing can take
# it back from the CLI, nor from the driver's ``Outbox`` where it may be held,
# so it is kept until the turn ends and then gets a turn of its own
# (``_send_wakes``). SUPERVISING is not among them: its own turn is over, and a
# prompt sent to it runs now
# (ANSWERED-IN-WAIT-LOOP, the comment on ``AgentState.SUPERVISING``). The
# model's, so that what ``read_links`` says of a wake held is what this does.
_MID_TURN = MID_TURN


def _hold_wake(state: AppState, wake: effects.SessionWoken) -> None:
    """
    Keep ``wake`` with any others its session is owed, to be sent as one when
    the first of them is ``WAKE_WINDOW_S`` old (``_send_wakes``).
    """
    held = state.wakes.setdefault(wake.session_id, [])
    if not held:
        state.wake_due[wake.session_id] = state.frame_now + WAKE_WINDOW_S
    held.append(wake)


def _send_wakes(state: AppState) -> None:
    """
    Send each session whose wakes are due one message of pptmstr's naming all
    of them (``waketext.wake_message``), through the pool to its live client
    (``SessionPool.wake``).

    **Only a session that is there to read it.** One whose root is gone,
    closed (a card recalled from its file), off the fleet, or done, cancelled
    or failed is sent nothing, and its wakes are let go of: the panes still
    show what was answered. A session resumed later is woken at its settle
    (``intents.SessionSettled``), once its restore is in the store, for its
    peer mail, for every answer, dismissal and command end of its own
    session not yet read (``store.waking._own_ended``), and for every channel
    decision the other lead raised that ended without its being told
    (``store.waking._unheard``). The pool sends nothing either to a session
    with no connected client, and writes nothing for it.

    **A session still starting is waited for**, its wakes kept to a later
    frame: its client may not be connected yet, and a wake the pool drops for
    that would leave the store holding a peer wake as pending that nobody
    sent.

    **A session mid-turn is waited for too** (``_MID_TURN``). On CLI 2.1.300
    what is handed to it now is attached beside the turn's next tool result,
    where the model can consume it without acting on it and nothing would say
    so; with no tool call left, it runs as a turn of its own after this one,
    which a ``read_peer_messages`` later in the turn leaves opening on mail
    already read (the A4 "Measured again" paragraph of
    ``planning/2026-11-29-a-session-never-fails-silently.md``). Neither can be
    taken back. Kept until the turn ends, the wakes get a turn of their own and
    are checked against the store then, as below. The store's pending
    wake stays pending meanwhile, so mail arriving in the turn coalesces into
    it and the session is still woken at the end for what it has not read.

    **A peer message's wake that has nothing left to read is not sent**: its
    lead read the channel between the order and now, and a line saying "0
    unread" would cost it a turn for nothing.

    **Every peer wake let go of is said** (``intents.PeerWakeSent``), sent or
    dropped, with the mail a sent line counted: the store keeps its session
    pending on the link until then, and coalesces only between the order and
    this. **The channel decisions a message names as answered or dismissed
    are said** (``intents.DecisionWakeSent``) once a session took it, and
    those of one dropped, here or by the pool, are not: the store names those
    again at the session's next resume.

    **Sent means handed to the pool** (``Bridge.submit`` returned), and the
    peer word is said only after that, so it cannot mark as told what was
    never handed over. With no pool the wakes are dropped. A submit the bridge
    refuses (its loop not running) keeps them for a later frame, unsaid. The
    pool's answer comes later (``_read_wake_outcomes``): a wake no session
    took is said dropped then, and what its peer word marked told stays told
    -- the settle orders that mail and those open decisions again -- while
    its decisions answered or dismissed are never said named.
    """
    due = [sid for sid, at in state.wake_due.items() if at <= state.frame_now]
    if not due:
        return
    snap = state.store.snapshot()
    for session_id in due:
        root: NodeId = (session_id, None)
        record = snap.get(root)
        if record is not None and (
            record.state is AgentState.SPAWNING or record.state in _MID_TURN
        ):
            continue
        held = state.wakes.pop(session_id, [])
        del state.wake_due[session_id]
        sendable = _sendable(snap, session_id)
        owed = [wake for wake in held if sendable and _still_to_read(snap, wake)]
        pool = state.pool
        if not owed or pool is None:
            # Nothing goes, so every peer wake is said dropped and no decision
            # is said named.
            why: str | None = None
            if pool is None:
                why = "no session pool"
            elif not sendable:
                why = "its session was not there to be woken"
            for key in _say_peer_wakes_spent(state, snap, held, [], why):
                state.wakes_handed.pop(key, None)
            continue
        try:
            handed = state.bridge.submit(
                _wake(pool, root=root, text=waketext.wake_message(snap, owed))
            )
        except RuntimeError as exc:
            # The bridge's loop is not running, so nothing was handed over: the
            # wakes are kept for a later frame, as a starting session's are, and
            # nothing is said of them yet.
            LOG.warn("app", f"wake for {session_id} not handed to the pool, kept: {exc}")
            state.wakes[session_id] = [*held, *state.wakes.get(session_id, [])]
            state.wake_due[session_id] = state.frame_now + WAKE_WINDOW_S
            continue
        for key, went in _say_peer_wakes_spent(state, snap, held, owed).items():
            # The record this word writes is the one a later pool answer is about.
            state.wakes_handed.pop(key, None)
            if went:
                state.wakes_handed[key] = handed
        named = _decisions_named(snap, owed)
        if named:
            state.decisions_handed.append((session_id, named, handed))


def _sendable(snap: Snapshot, session_id: str) -> bool:
    """
    Whether ``session_id`` is there to be sent a wake: a root in the store, not
    a card recalled from its file, not done, cancelled or failed, and on the
    fleet.

    Must agree with the store's ``store.waking._wakeable``, which asks it to never
    leave a peer wake pending that this would drop. Were this to refuse a
    session the store would wake, each drop is said (``intents.PeerWakeSent``)
    with nothing covered, the store asks a counted wake again, and the link's
    chain climbs one a wake window until it is held, for a lead nobody could
    wake. They agree because off the fleet implies a root in a final state
    (``Snapshot.detach_refusal``), which the store refuses already.
    """
    record = snap.get((session_id, None))
    return not (
        record is None
        or record.recalled is not None
        or record.state in _UNWAKEABLE
        or snap.off_fleet(session_id)
    )


# Why a peer wake was let go of unsent when its session could have been sent one
# (``_still_to_read``): its mail had nothing left to read, the stop it told of was
# let go of, or the pause a check-in told of was no longer the one in force on the
# link. The store keeps no word of which let a stop go, so ``_STOP_LET_GO`` names
# every way ``store.waking`` does.
_NOTHING_LEFT = "nothing was left to read on the link when it was due"
_STOP_LET_GO = (
    "the stop it told of was no longer to be told when it was due: read, its "
    "session running again, or its link closed"
)
_PAUSE_MOVED = (
    "the pause its check-in told of was no longer in force when it was due: "
    "renewed, lifted, or ended with its link"
)


def _nothing_left(reasons: AbstractSet[effects.WakeReason]) -> str:
    """Why the wakes for ``reasons`` on one link were let go of unsent, each in its own words."""
    told = {effects.WakeReason.CHECK_IN, effects.WakeReason.PEER_STOPPED}
    said = [_NOTHING_LEFT] if reasons - told else []
    if effects.WakeReason.PEER_STOPPED in reasons:
        said.append(_STOP_LET_GO)
    if effects.WakeReason.CHECK_IN in reasons:
        said.append(_PAUSE_MOVED)
    return "; ".join(said)


# The wakes whose subject is a link: what ``read_links`` says of a link's wake.
_LINK_WAKES = frozenset(
    {
        effects.WakeReason.PEER_MESSAGE,
        effects.WakeReason.PEER_STOPPED,
        effects.WakeReason.CHECK_IN,
    }
)


def _say_peer_wakes_spent(
    state: AppState,
    snap: Snapshot,
    held: list[effects.SessionWoken],
    sent: list[effects.SessionWoken],
    why: str | None = None,
) -> dict[tuple[str, ChannelId], bool]:
    """
    Tell the store of each link a wake ``held`` let go of was for, with what
    it was for (``_LINK_WAKES``): those among ``sent`` once, as handed over,
    with the mail the line counted and the decisions it named; the rest once,
    as dropped, with ``why``, or when it is None with what each dropped
    reason had left to say (``_nothing_left``). The dropped word goes first,
    so a link woken for one thing and not another is recorded as woken.

    Answers each session and link it said a word on, and whether that word
    was handed over: ``_send_wakes`` keeps the hand-over for those until the
    pool answers (``AppState.wakes_handed``).
    """
    said: dict[tuple[str, ChannelId], bool] = {}
    for link_id in dict.fromkeys(w.subject_id for w in held if w.reason in _LINK_WAKES):
        session_id = held[0].session_id
        link = snap.channels.get(link_id)
        wanted = frozenset(w.reason for w in held if w.subject_id == link_id) & _LINK_WAKES
        going = (
            frozenset()
            if link is None
            else frozenset(w.reason for w in sent if w.subject_id == link_id) & _LINK_WAKES
        )
        said[(session_id, link_id)] = False
        if wanted - going:
            dropped = _nothing_left(wanted - going) if why is None else why
            state.bridge.emit(
                PeerWakeSent(session_id, link_id, dropped=dropped, reasons=wanted - going)
            )
        if link is None or not going:
            continue
        mail = effects.WakeReason.PEER_MESSAGE in going
        covered = (
            frozenset(c.id for c in snap.peer_unread(session_id, link)) if mail else frozenset()
        )
        told = frozenset(snap.peer_untold(session_id, link)) if mail else frozenset()
        state.bridge.emit(PeerWakeSent(session_id, link_id, covered, told, reasons=going))
        said[(session_id, link_id)] = True
    return said


def _read_wake_outcomes(state: AppState) -> None:
    """
    Say each wake the pool has answered that no session took
    (``PeerWakeSent.undelivered``), and forget each one answered. On the draw
    thread, ahead of the frame's drain: the hand-over's own word was emitted
    from this thread in an earlier frame, so the store applies it first.

    And say the channel decisions each wake a session took named
    (``intents.DecisionWakeSent``). One no session took, or whose hand-over
    was cancelled, says nothing of them, so the store names them again at
    the lead's next settle (``store.waking._unheard``) and ``read_pending``
    lists them meanwhile.
    """
    for key, handed in list(state.wakes_handed.items()):
        if not handed.done():
            continue
        del state.wakes_handed[key]
        why = _undelivered(handed)
        if why is not None:
            state.bridge.emit(PeerWakeSent(key[0], key[1], dropped=why, undelivered=True))
    waiting = []
    for session_id, named, handed in state.decisions_handed:
        if not handed.done():
            waiting.append((session_id, named, handed))
        elif _undelivered(handed) is None:
            state.bridge.emit(DecisionWakeSent(session_id, named))
    state.decisions_handed = waiting


def _undelivered(handed: concurrent.futures.Future[str | None]) -> str | None:
    """Why the answered hand-over ``handed`` reached no session, or None when one took it."""
    if handed.cancelled():
        return "its hand-over was cancelled, and whether a session took it is not known"
    return handed.result()


def _decisions_named(snap: Snapshot, sent: list[effects.SessionWoken]) -> frozenset[DecisionId]:
    """
    The decisions raised on a channel that the message ``sent`` names as
    answered or dismissed, those folded past ``waketext.WAKE_DECISIONS_NAMED``
    included, as the folded ids of a peer line count as told. Said to the
    store once a session took the message (``_read_wake_outcomes``), which
    marks them told to its lead (``PeerWakes.heard``) -- later than a peer
    wake's ``told``, which is said at the hand-over: a decision once ended is
    named at a settle only while it is not marked, so a mark made for a wake
    nobody received would leave the lead told of it by nothing but
    ``read_decisions``.
    """
    return frozenset(
        w.subject_id
        for w in sent
        if w.reason in (effects.WakeReason.DECISION_ANSWERED, effects.WakeReason.DECISION_DISMISSED)
        and (decision := snap.decisions.get(w.subject_id)) is not None
        and decision.link is not None
    )


def _still_to_read(snap: Snapshot, wake: effects.SessionWoken) -> bool:
    """
    Whether ``wake`` still names something to wake for: every wake does but a
    pause's check-in, whose pause may have been renewed or lifted since, a
    peer's stop, which the lead may have read or whose session may have
    resumed since, and a peer message's, whose link may have been read, or closed, since it was
    ordered, whose messages that are not quiet may have been withdrawn,
    whose decisions may have ended, and whose questions owed an answer
    (``Snapshot.peer_owing``) may have been answered. Quiet mail alone wakes nobody, here as in
    the store (``store.waking._still_owed``).
    """
    if wake.reason is effects.WakeReason.CHECK_IN:
        # Owed while the pause it told of is still the one in force: renewed or
        # lifted since, there is no check-in left to say.
        owed = snap.peer_wakes.get(wake.subject_id)
        told = None if owed is None else owed.check_in
        return told is not None and told.pause == snap.pause_on(wake.subject_id)
    if wake.reason is effects.WakeReason.PEER_STOPPED:
        # Owed while the lead is still to be told of a stop on the link: its
        # read, or the stopped session resuming, lets it go.
        owed = snap.peer_wakes.get(wake.subject_id)
        return owed is not None and bool(owed.stops_untold_to(wake.session_id))
    if wake.reason is not effects.WakeReason.PEER_MESSAGE:
        return True
    link = snap.channels.get(wake.subject_id)
    if link is not None and not link.live:
        # The wake a close with mail left on it ordered: still owed while the
        # lead has not been told (``model.PeerWakes.closed_untold``).
        return link.id in snap.closed_untold_to(wake.session_id)
    return link is not None and bool(
        any(not c.quiet for c in snap.peer_unread(wake.session_id, link))
        or snap.peer_untold(wake.session_id, link)
        or snap.peer_owing(wake.session_id, link)
    )


def _age_questions(state: AppState) -> None:
    """
    Tell the store of each question between leads that has gone unanswered
    for ``Settings.peer_answer_age_s`` since its lead was handed it
    (``intents.PeerQuestionAged``, Decided 11): a one-shot timer each, so the
    row reaches NEEDS YOU on time while every session is idle and nothing
    else is applied.

    **Armed from the store, not from an event.** A question is armed when the
    store first shows it owed an answer: when its lead reads it, and when a
    restore brings back one handed over in an earlier run, whose
    ``delivered_at`` the restore put on this run's clock, so the age still
    runs from delivery and one already past it fires at once. A timer whose
    question is no longer owed (answered, its link closed, or already
    surfaced) is let go of, so an answer withdrawn later arms it again.

    The store is asked again only when it has moved (``Snapshot.seq``); between
    moves, this compares the frame's clock with what is armed. The age is read
    when a question is armed: a changed setting reaches the questions armed
    after it.
    """
    snap = state.store.snapshot()
    if snap.seq != state.question_seq:
        state.question_seq = snap.seq
        owed = {
            c.id: c.delivered_at or 0.0
            for c in snap.awaiting_answer()
            if c.id not in snap.questions_aged
        }
        for gone in [cid for cid in state.question_due if cid not in owed]:
            del state.question_due[gone]
        for cid, delivered in owed.items():
            # One whose word went and that is owed and not aged again was let go
            # of and owed anew within one batch (an answer applied and withdrawn
            # around the word): it is armed again, as one let go of across two
            # batches would be.
            if state.question_due.get(cid, math.inf) == math.inf:
                state.question_due[cid] = delivered + state.settings.peer_answer_age_s
    for cid, due in state.question_due.items():
        if due <= state.frame_now:
            state.bridge.emit(PeerQuestionAged(cid))
            state.question_due[cid] = math.inf


def charter_notice(name: str, charter: str) -> str:
    """
    What a member lead is sent when the operator edits its link's charter: a
    message of pptmstr's (``waketext.WAKE_HEADING``) over the edit as
    ``channels.text.charter_edited_words`` says it. Pure. The heading is put on
    here because ``waketext`` imports ``channels.text``.
    """
    return f"{waketext.WAKE_HEADING}\n{channel_text.charter_edited_words(name, charter)}"


def _tell_charter(state: AppState, before: Snapshot, intent: Intent, after: Snapshot) -> None:
    """
    Send each member lead running now the charter the operator just edited
    (``charter_notice``), through the pool as a wake is sent. Read off the two
    snapshots with ``channels.facts.charter_facts``, the derivation its record
    is written by, so an edit the store refused tells nobody.

    **Only a lead that is there to read it** (``_sendable``), and not one still
    starting, whose client may not be connected. A lead not running at the edit
    is not told later: it reads the charter in force in ``read_links``. That is
    the accepted cost of sending from the shell rather than keeping an untold
    mark in the store. With no pool nobody is told, and a submit the bridge
    refuses is logged.
    """
    if not isinstance(intent, LinkCharterEdited):
        return
    if not channel_facts.charter_facts(before, intent, after):
        return
    link = after.channels[intent.channel_id]
    text = charter_notice(link.name, link.charter)
    pool = state.pool
    for member in sorted(link.members):
        record = after.get((member, None))
        if record is None or record.state is AgentState.SPAWNING or not _sendable(after, member):
            continue
        if pool is None:
            LOG.info("channel", f"#{link.name}: no pool to tell {member} of the charter edit")
            continue
        try:
            state.bridge.submit(_wake(pool, root=(member, None), text=text))
        except RuntimeError as exc:
            LOG.warn("channel", f"#{link.name}: {member} was not told of the charter edit: {exc}")


# Why a wake handed to the pool reached no session (``SessionPool.wake``).
_NO_CLIENT = "the pool had no connected client of its session to hand it to"


async def _wake(pool: SessionPool, *, root: NodeId, text: str) -> str | None:
    """
    Hand ``text`` to ``root``'s session, and answer why it did not reach one,
    or None when a connected client took it (``_read_wake_outcomes``).
    """
    try:
        took = await pool.wake(root, text)
    except Exception as exc:
        LOG.warn("agent", f"wake for {root[0]} raised; nothing was sent: {exc!r}")
        return f"handing it to its session raised {type(exc).__name__}: {exc}"
    if not took:
        LOG.info("agent", f"{root[0]} had no client to wake; nothing was sent")
        return _NO_CLIENT
    return None


def _note_detach(state: AppState, effect: effects.SessionDetachSettled) -> None:
    """
    Keep what the store said to an ask to take a session off the fleet: the
    refusal, for whichever surface shows it, or nothing once the ask was taken.
    """
    if effect.refusal is None:
        state.detach_refused.pop(effect.session_id, None)
        return
    state.detach_refused[effect.session_id] = effect.refusal
    LOG.warn(
        "fleet",
        f"{effect.session_id} was not removed from the fleet: {effect.refusal.name}",
    )
    # The menu greys the item while the store would refuse, so this is an ask
    # that was good when it was drawn and not when it was applied.
    _not_done(state, f"not removed from the fleet: {session_menu.REMOVAL_REFUSED[effect.refusal]}")


def _not_done(state: AppState, what: str) -> None:
    """
    Put a control's refusal in front of the operator (``_draw_not_done``). On
    the draw thread. The same sentence twice in a row is said once.
    """
    if not state.not_done or state.not_done[-1] != what:
        state.not_done.append(what)


def _observer(state: AppState, writer: boardsync.BoardWriter | None) -> Observer:
    """
    The observer one batch is applied under: the board log's half, when a board
    is recorded, then the session files', then the commands', then the session
    requests'.

    **Halves that cannot fail each other.** Each catches everything it
    raises, for the reason ``_record_board`` gives, and each in its own handler:
    the board half's ends every board log for the run, which is the right answer
    to a fact that could not be derived and the wrong one to a session file that
    could not be.
    """
    board = None if writer is None else _record_board(state, writer)
    linked = _record_channels(state)
    fleet = _record_fleet(state)
    commands = _record_commands(state)
    requests = _record_requests(state)

    def observe(before: Snapshot, intent: Intent, after: Snapshot, now: float) -> None:
        if board is not None:
            board(before, intent, after, now)
        linked(before, intent, after, now)
        fleet(before, intent, after, now)
        commands(before, intent, after, now)
        requests(before, intent, after, now)

    return observe


def _record_requests(state: AppState) -> Observer:
    """
    The session requests' half of the observer: a request for a session the
    operator refused on its row, written as its ``denied.json``
    (``launchrequestfile.write_denied``) on a worker, from the row the
    refusal took off the queue.

    Only the operator's refusal. A park nobody answered -- aborted at the
    CLI's hook timeout, or cancelled because the session or the window closed
    (``from_operator`` False) -- writes nothing, as a quit under any parked
    call leaves nothing; an approved request is recorded by its handler.
    Nothing under ``--fake``, which writes no files.

    **It does not raise**, for ``_record_board``'s reason: a refusal that could
    not be recorded is logged, and the queue goes on.
    """

    def observe(before: Snapshot, intent: Intent, after: Snapshot, now: float) -> None:
        if state.fake or not isinstance(intent, ApprovalResolved):
            return
        if intent.approved or not intent.from_operator:
            return
        try:
            pending = next((p for p in before.approvals if p.id == intent.pending_id), None)
            if pending is None or pending.tool_name != launchrequest.QUALIFIED:
                return
            write = functools.partial(
                launchrequestfile.write_denied,
                pending.node[0],
                pending.id,
                pending.node,
                dict(pending.raw_args),
                intent.reason,
                time.time(),
            )
            state.bridge.submit(_denied(write, pending.id))
        except Exception as exc:  # noqa: BLE001 - the queue is worth more than this record
            LOG.error(
                "app",
                f"a refused session request was not recorded: {type(exc).__name__}: {exc}",
            )

    return observe


async def _denied(
    write: Callable[[], launchrequestfile.Written | launchrequestfile.Unwritten], request_id: str
) -> None:
    """Run ``write`` on a worker and log a refusal it could not record."""
    written = await asyncio.to_thread(write)
    if isinstance(written, launchrequestfile.Unwritten):
        LOG.warn(
            "app", f"the refusal of session request {request_id} was not recorded: {written.reason}"
        )


def _record_channels(state: AppState) -> Observer:
    """
    The channel logs' half of the observer: each applied link or close, as the
    fact ``channels.facts.outcomes`` reads off the store, and each change to a
    peer message, as ``channels.facts.said`` reads it, queued for the channel
    writer; and a link the store refused, said with the reason.

    A message fact carries the store's monotonic stamp and is queued on the wall
    clock, converted by one reading per batch taken on the first, as the board
    half converts its facts (``boardfacts.Fact.on_the_wall``).

    The refusal is worked out from the snapshot the act met
    (``Snapshot.link_refusal``), the same derivation the reducer refused it by,
    so no effect carries it.

    **It does not raise**, for ``_record_board``'s reason; a failure to derive
    is a fact missing from a channel log, and is said.
    """

    reading: list[boardlog.Clock] = []

    def observe(before: Snapshot, intent: Intent, after: Snapshot, now: float) -> None:
        try:
            _tell_charter(state, before, intent, after)
            launched = None
            if isinstance(intent, ChannelLinked):
                launched = state.launch_links.pop(intent.channel_id, None)
            if isinstance(intent, ChannelLinked) and intent.channel_id not in after.channels:
                refusal = before.link_refusal(intent.channel_id, intent.name, intent.members)
                if refusal is not None:
                    LOG.warn("channel", f"the leads were not linked: {refusal.value}")
                    # The form, or New Task, asked the same question of the
                    # frame it was pressed on, so this is a link that was good
                    # then and not when it was applied; the dialog has closed.
                    _not_done(
                        state,
                        (
                            _launch_link_refused(after, intent.name, launched, refusal)
                            if launched is not None
                            else f"#{intent.name}: the leads were not linked: {refusal.value}"
                        ),
                    )
            writer = state.channel_writer
            if writer is None:
                # Nothing in this window writes a channel log, so a link made
                # here and its mail are gone at the next start: said, not
                # refused (planning/2026-11-20-a-link-owns-its-conversation.md).
                if isinstance(intent, ChannelLinked) and intent.channel_id in after.channels:
                    _not_done(state, f"#{intent.name}: {session_menu.LINK_UNRECORDED}")
                return
            for link, fact in channel_facts.outcomes(before, intent, after):
                writer.submit(link, fact)
            for link, message in channel_facts.said(before, intent, after, now):
                if not reading:
                    reading.append(boardlog.Clock(wall=time.time(), monotonic=time.monotonic()))
                writer.submit(link, dataclasses.replace(message, at=reading[0].wall_at(message.at)))
            # A pause's times are wall clock already (``channels.facts.paused_facts``),
            # as a charter edit's is.
            for link, pause_fact in channel_facts.paused_facts(before, intent, after):
                writer.submit(link, pause_fact)
            for link, edit in channel_facts.charter_facts(before, intent, after):
                writer.submit(link, edit)
            # Who of a closed link's leads is still to be told, for the next start.
            for link, tell in channel_facts.told_facts(before, intent, after, time.time()):
                writer.submit(link, tell)
        except Exception as exc:  # noqa: BLE001 - see the docstring: this must not raise
            LOG.error(
                "channel",
                f"a channel fact could not be derived ({type(exc).__name__}: {exc}); its log"
                " is short that fact",
            )
            LOG.debug("channel", traceback.format_exc())

    return observe


def _read_channel_reports(
    reports: tuple[channel_log.Report, ...], state: AppState | None = None
) -> None:
    """
    Say each link fact that is not in its log yet or never will be, and what
    each relink's sweep did, on the draw thread. The next start reads a link as
    its log was left.

    **Put in front of the operator as well**, with ``state``
    (``_not_done``): a link whose log falls behind, and a link or a close the
    operator made that holds for this run only, is about an act of theirs, and
    a line in LOG is in a pane that is not resident. So is a sweep that left an earlier link it
    could not close, or could not list the name's links: an earlier link may
    then read live at the next start. Not at shutdown, which passes no state:
    there is no frame left to show it in. What each notice says is
    ``_not_written``'s and ``_sweep_notices``'.
    """
    for report in reports:
        match report:
            case channel_log.Outcome():
                _read_outcome(report, state)
            case channel_log.Swept():
                _read_sweep(report, state)
            case _:
                assert_never(report)


def _read_outcome(report: channel_log.Outcome, state: AppState | None) -> None:
    """
    Say a submitted fact that is not in its log yet, or never will be; one that
    landed is not said.

    **Deferred** -- held by the writer and tried again -- is said once per link
    when it first falls behind (``_watch_links_behind`` says the rest). **Not
    appended** is a fact given up on: the writer closed first, or no try can
    land it. It is said as what it costs. A link already watched as behind
    stays watched, since the writer goes on past the lost fact and may still
    hold later ones; it is marked as having lost one, so that when it clears
    it is never said to have every fact written.
    """
    match report.result:
        case channel_log.Appended():
            return
        case channel_log.Deferred(reason=reason):
            LOG.warn(
                "channel",
                f"{report.link}: a {type(report.fact).__name__} did not reach the link's"
                f" log yet and is being tried again: {reason}",
            )
            if state is not None and report.link not in state.links_behind:
                state.links_behind[report.link] = time.monotonic()
                _not_done(state, _behind_notice(report.link, None, reason))
            return
        case channel_log.NotAppended(reason=reason):
            # ``state`` is None only from ``_close_channel_log``, at shutdown,
            # and sessions are still running then, so a message ``send_to_peer``
            # replied ``bus.HANDED`` to can land here. There is no frame left to
            # show a notice in and LOG is held in memory only: the operator is
            # not told of that loss, whatever the reply promised.
            if state is not None:
                if report.link in state.links_behind:
                    state.links_lost.add(report.link)
                _not_done(state, _not_written(report.link, type(report.fact), reason))
            LOG.error(
                "channel",
                f"{report.link}: a {type(report.fact).__name__} did not reach the link's"
                f" log: {reason}",
            )
        case _:
            assert_never(report.result)


# How long a link's log may stay behind before the operator is told again, with
# the last failure's words: long enough for a passing failure (a full disk being
# cleared, a mount coming back) to clear under the writer's retries
# (``channels.log.RETRY_SECONDS``), short enough that a failure that never
# clears -- a file where the link's ``messages`` directory should be -- is said
# again within the minute. Said again each time this much more has passed.
BEHIND_RETOLD_S = 60.0


def _behind_notice(
    link: channel_facts.LinkKey, held: channel_log.Behind | None, reason: str
) -> str:
    """What the operator is told of a link whose log is behind what was submitted."""
    waiting = "" if held is None else f"{held.waiting} fact(s) "
    return (
        f"#{link.name}: its log is behind -- {waiting}not yet written"
        f" ({drawable.text(reason)}); pptmstr keeps trying, and until they land a restart"
        " reads the link as its log stands"
    )


def _watch_links_behind(state: AppState, writer: channel_log.ChannelWriter, now: float) -> None:
    """
    Once a frame, after the writer's reports: each link the operator was told
    is behind either caught up -- said, and no longer watched -- or is still
    behind, and is said again, with how much and the last failure, every
    ``BEHIND_RETOLD_S``. A link is said to have every fact written only when
    the writer holds nothing for it and no fact of it was given up on since it
    fell behind; one that lost a fact (``AppState.links_lost``) is said to
    have nothing left held, and the lost fact's own notice stands.
    """
    for link, told_at in list(state.links_behind.items()):
        held = writer.behind(link)
        if held is None:
            del state.links_behind[link]
            if link in state.links_lost:
                state.links_lost.discard(link)
                _not_done(
                    state,
                    f"#{link.name}: nothing is held for its log any more; every fact for it is"
                    " written except what was said not to be",
                )
                LOG.info("channel", f"{link}: its log has caught up, short of a fact given up on")
                continue
            _not_done(state, f"#{link.name}: its log has caught up; every fact for it is written")
            LOG.info("channel", f"{link}: its log has caught up")
            continue
        if now - told_at >= BEHIND_RETOLD_S:
            state.links_behind[link] = now
            _not_done(state, _behind_notice(link, held, held.reason))
            LOG.warn(
                "channel",
                f"{link}: its log is still behind: {held.waiting} fact(s) held since"
                f" {time.strftime('%H:%M:%S', time.localtime(held.since))}: {held.reason}",
            )


def _read_sweep(report: channel_log.Swept, state: AppState | None) -> None:
    """
    Say what the sweep for ``report.made`` did: the earlier links it closed, in
    LOG, and each it could not close, or that it could list none, in LOG and in
    front of the operator. Every line names the earlier link or says none was
    tried; none says ``made``'s own close failed, since nothing closed it.

    Each earlier link it closed with mail left on it, or whose conversation it
    could not read, is handed to the store (``LinkSwept``, with ``unknown``
    for the second), so its leads are told in this run, not only after the next
    start. Not at shutdown, which passes no state: the link's told log holds who
    is to be told, and the next start reads it.
    """
    made, name = report.made, report.made.name
    if state is not None:
        for notice in _sweep_notices(report):
            _not_done(state, notice)
        if not isinstance(report.closes, channel_log.Unlisted):
            for close in report.closes:
                if close.channel is not None and (close.left or close.unknown):
                    state.bridge.emit(
                        LinkSwept(
                            channel=close.channel,
                            untold=close.channel.members,
                            unknown=close.unknown,
                        )
                    )
            # A close the sweep owed that is held to be tried again leaves that
            # earlier link's log behind, watched as any link's is.
            for close in report.closes:
                if (
                    isinstance(close.result, channel_log.Deferred)
                    and close.link not in state.links_behind
                ):
                    state.links_behind[close.link] = time.monotonic()
                    _not_done(state, _behind_notice(close.link, None, close.result.reason))
    closes = report.closes
    if isinstance(closes, channel_log.Unlisted):
        LOG.error(
            "channel",
            f"{made}: was linked, and no earlier link under #{name} was checked or closed:"
            f" the links under #{name} could not be listed ({closes.reason})",
        )
        return
    closed = [str(c.link) for c in closes if isinstance(c.result, channel_log.Appended)]
    if closed:
        LOG.info(
            "channel",
            f"{made}: was linked, and closed the earlier link{'s' if len(closed) > 1 else ''}"
            f" under #{name} that could read live again: {', '.join(closed)}",
        )
    for close in closes:
        if isinstance(close.result, channel_log.NotAppended | channel_log.Deferred):
            LOG.error(
                "channel",
                f"{close.link}: the close owed it when {made} was linked did not reach its"
                f" log: {close.result.reason}",
            )


# What an earlier link a sweep did not close may do at the next start, said
# without the new link's state, which the report does not know (``_sweep_notices``).
_LEFT_LIVE = (
    "{what} may read live at the next start, and if the link just made reads live"
    " then too, the next start withholds every live link under #{name}"
)


def _sweep_notices(report: channel_log.Swept) -> list[str]:
    """
    What the operator is told of a sweep: one notice when the name's links
    could not be listed, one per earlier link it could not close, and nothing
    for a close that landed.

    Read off the report alone, never the store, and so worded to be true
    whatever became of the link just made by the time it drains: the operator
    may have closed it, and its own creation may not have reached its log
    (``_not_written``, the next report drained). Each says what the earlier
    links may do at the next start and leaves the new link's state alone:

    - Unlisted: whether any earlier link needed closing is unknown, so one
      left live may read live at the next start. Several live links under a
      name are all withheld, so that is said as conditional on the new link
      still reading live then, which it does not once closed or never written.
    - An earlier link's close given up on: the notice names the link by when
      it was made and says it is not the one just linked, since the two share
      a name, and that it may read live at the next start, on the same terms.
      One held to be tried again is not this: its link is watched as behind
      (``_read_sweep``, ``_watch_links_behind``).
    """
    name = report.made.name
    closes = report.closes
    if isinstance(closes, channel_log.Unlisted):
        return [
            f"#{name} was linked, but the earlier links under #{name} could not be listed"
            f" ({drawable.text(closes.reason)}), so none was checked or closed; until #{name}"
            f" is linked again, {_LEFT_LIVE.format(what='any of them left live', name=name)}"
        ]
    said: list[str] = []
    for close in closes:
        made = (
            "its creation unreadable"
            if close.created_at is None
            else f"made {time.strftime('%Y-%m-%d %H:%M', time.localtime(close.created_at))}"
        )
        if close.left or close.unknown:
            said.append(_swept_with_mail(name, made, close))
        if not isinstance(close.result, channel_log.NotAppended):
            continue
        said.append(
            f"an earlier link under #{name} ({made}, not the one just linked) could not be"
            f" closed: {drawable.text(close.result.reason)}; until #{name} is linked again,"
            f" {_LEFT_LIVE.format(what='it', name=name)}"
        )
    return said


def _swept_with_mail(name: str, made: str, close: channel_log.SweptClose) -> str:
    """
    What the operator is told of an earlier link a relink's sweep closed with
    mail left on it, while they are there: how much each way, between which
    sessions, and that its leads are told in this run (``LinkSwept``), and
    whether a restart before they read still tells them (the link's told log,
    ``channels.facts.LinkLeftUntold``) or leaves that to the operator.

    One whose conversation could not be read (``SweptClose.unknown``) is said
    to be that, with no count: what it left is unknown, and its leads are told
    so all the same.
    """
    if close.unknown:
        members = () if close.channel is None else close.channel.members
        head = (
            f"an earlier link under #{name} ({made}, not the one just linked) was closed by"
            f" this relink, and its conversation could not be read, so whether it left"
            f" messages unread or questions unanswered between the leads of sessions"
            f" {' and '.join(sorted(members))} is unknown"
        )
    else:
        unread = {cid for left in close.left for cid in left.unread_by_you}
        owed = {cid for left in close.left for cid in left.you_owe}
        # ``left_on`` counts both ways, so every member has an entry once
        # anything is left, and the entries' peers are the members.
        sessions = " and ".join(sorted({left.peer for left in close.left}))
        head = (
            f"an earlier link under #{name} ({made}, not the one just linked) was closed by"
            f" this relink with {len(unread)} message(s) unread and {len(owed)} question(s)"
            f" unanswered between the leads of sessions {sessions}"
        )
    match close.told:
        case channel_log.NotAppended(reason=reason):
            return (
                f"{head}; each lead is told at its next settle or read in this run, but the"
                f" record that they are to be told did not reach its log"
                f" ({drawable.text(reason)}), so a lead not told before pptmstr next starts"
                " is not told after it: tell them yourself"
            )
        case channel_log.Deferred(reason=reason):
            return (
                f"{head}; each lead is told at its next settle or read; the record that they"
                f" are to be told is not written yet ({drawable.text(reason)}) and pptmstr"
                " keeps trying, and until it lands a restart forgets who is still to be told"
            )
        case _:
            return f"{head}; each lead is told at its next settle or read"


def _not_written(link: channel_facts.LinkKey, kind: type, reason: str) -> str:
    """
    What the operator is told of a link fact that did not reach its log: one
    sentence for a close refused before it was queued (``close_channel``) and
    for one the writer reported, so the two read as one thing said.
    """
    what = drawable.text(reason)
    if kind is channel_facts.LinkClosed:
        return (
            f"#{link.name}: closed for this run only; the close did not reach the link's"
            f" log ({what}), and the next start reads the link as its log left it"
        )
    if kind is channel_facts.LinkCreated:
        return (
            f"#{link.name}: linked for this run only; the link did not reach its log"
            f" ({what}), and the next start does not restore it"
        )
    return f"#{link.name}: a {kind.__name__} did not reach the link's log ({what})"


def _launch_link_refused(
    snap: Snapshot, name: str, launched: tuple[str, str], refusal: LinkRefusal
) -> str:
    """
    A link New Task asked for that the store refused at the new session's
    announce, said naming both sessions: the operator pressed New Task and not
    Link leads, and the session runs unlinked (the start-linked record's R5).
    """
    started, peer = launched
    return (
        f"#{name}: {session_menu.peer_label(snap, started)} was started but not linked to"
        f" {session_menu.peer_label(snap, peer)}: {refusal.value}"
    )


def _link_pressed(state: AppState, name: str, members: frozenset[str], charter: str) -> str | None:
    """
    The link form's submit (``link_form.Link``): ``link_leads``, and why it
    emitted nothing, or None when it emitted the link.
    """
    linked = link_leads(state, name, members, charter)
    return linked.reason if isinstance(linked, channel_log.Refused) else None


def link_leads(
    state: AppState, name: str, members: frozenset[str], charter: str
) -> ChannelLinked | channel_log.Refused:
    """
    Emit the operator's link of ``members`` as a channel called ``name``, and
    return it; or emit nothing, say why, and return the refusal.

    What only the shell has goes in here: a fresh uuid and the wall-clock time.
    The store refuses what ``Snapshot.link_refusal`` refuses, and
    ``_record_channels`` says why. Neither member's board is asked about: a
    link keeps its own log (planning/2026-11-20-a-link-owns-its-conversation.md,
    R1).

    The link gets a log of its own under the fresh id, so a name whose earlier
    links were closed, or were lost to a log that could not be read, is linked
    afresh. **Two refusals live here, not in the store**, because only the
    shell knows of them:

    - a charter longer than ``channels.log.CHARTER_CHARS``, whose first fact would
      come close to the size a record may be, and fail to land;
    - any link while startup could not list the channel logs
      (``AppState.channels_unlisted``): a live link under ``name`` may be in
      what it could not see.
    """
    linked = _link_intent(state, name, members, charter)
    if isinstance(linked, ChannelLinked):
        state.bridge.emit(linked)
    return linked


def _link_intent(
    state: AppState, name: str, members: frozenset[str], charter: str
) -> ChannelLinked | channel_log.Refused:
    """
    ``link_leads`` but for the emit: the intent with its minted id and time, or
    the shell's refusal, said. Safe from the asyncio thread, which ``_launch``
    builds a launch's links on: ``channels_unlisted`` is set once at startup.
    A launch's link is stamped again at its session's announce
    (``_emit_announced``).
    """
    refused = link_form.shell_refusal(charter, channel_log.CHARTER_CHARS, state.channels_unlisted)
    if refused is not None:
        LOG.warn("channel", f"#{name}: the leads were not linked: {refused}")
        return channel_log.Refused(refused)
    return ChannelLinked(
        channel_id=ids.channel(),
        name=name,
        members=members,
        charter=charter,
        at=time.time(),
    )


def close_channel(state: AppState, channel_id: str) -> None:
    """
    Emit the operator's close of the channel ``channel_id``, now.

    Nothing refuses it here: the writer takes every fact and holds one that
    does not land to try again (``channels.log.ChannelWriter``), so what
    becomes of the close's append is said by the frame that drains its report
    -- a link that falls behind (``_read_outcome``), and one whose close is
    given up on, in the words ``_not_written`` has. This does not wait for the
    append: it is called on the draw thread, and the append is a durable flush
    that a hung mount would hold the frame on.
    """
    state.bridge.emit(ChannelClosed(channel_id=channel_id, at=time.time()))


def _restore_channels() -> tuple[channel_log.Restored, ...] | channel_log.Unlisted:
    """
    Read every link's log, once, and say each link withheld from the store and
    why: a log short or stopped, or several links live under one name. A
    withheld link is never live (``channels.log.restore_all``); its log is still
    there to read.

    ``Unlisted`` -- the logs could not be listed -- is said too, and is not
    "no links": ``_start`` keeps the reason, and every link is refused for the
    run (``link_leads``).

    **Synchronous, in the startup slot where board logs are migrated**: before
    any writer exists and before any session can start, so the links are the
    first thing the store applies and nothing is ordered against them.
    Unbounded on a mount that hangs, like the migration, so the line before the
    read is what a start that stops here is attributed to.
    """
    LOG.info(
        "channel",
        f"reading channel logs under {channel_log.root()}"
        " (a start that stops here is waiting on that directory)",
    )
    restored = channel_log.restore_all(channel_log.FileChannels())
    if isinstance(restored, channel_log.Unlisted):
        LOG.error(
            "channel",
            f"the channel logs could not be listed, so no link is restored and none can be"
            f" made this run: {restored.reason}",
        )
        return restored
    for each in restored:
        if each.withheld is not None:
            LOG.warn("channel", f"{each.link}: restored as not live: {each.withheld}")
    return restored


def _discard_links(state: AppState, links: tuple[ChannelLinked, ...]) -> None:
    """
    A held launch's ``on_discarded``: queue its links for the draw thread to say
    (``_say_discarded_links``). On the asyncio thread.
    """
    for linked in links:
        state.links_discarded.put(linked)


def _say_discarded_links(state: AppState, snap: Snapshot) -> None:
    """
    Say each link of a held launch the pool discarded, and take it out of
    ``launch_links``, where nothing else would: its ``ChannelLinked`` is never
    emitted. On the draw thread, beside the refusals ``_record_channels`` says.
    """
    while True:
        try:
            linked = state.links_discarded.get_nowait()
        except queue.Empty:
            return
        launched = state.launch_links.pop(linked.channel_id, None)
        LOG.warn("channel", f"#{linked.name}: the leads were not linked: the launch was discarded")
        _not_done(
            state,
            (
                _launch_link_discarded(snap, linked.name, launched)
                if launched is not None
                else f"#{linked.name}: the leads were not linked: {_DROPPED}"
            ),
        )


def _launch_link_discarded(snap: Snapshot, name: str, launched: tuple[str, str]) -> str:
    """
    A link New Task asked for with a resume the pool held behind its ending run
    and then dropped, unannounced, said naming both sessions as a refusal at the
    announce is (``_launch_link_refused``).
    """
    started, peer = launched
    return (
        f"#{name}: {session_menu.peer_label(snap, started)} was not linked to"
        f" {session_menu.peer_label(snap, peer)}: {_DROPPED}"
    )


# Why a held launch's link was never made.
_DROPPED = (
    "its relaunch was dropped before it started, closed or resumed again while it"
    " waited for the run before it to end"
)


def _emit_announced(bridge: Bridge, intents: tuple[Intent, ...]) -> None:
    """
    Emit what a launch queues behind its session's announce, in order, as one
    callback (``AgentSession.on_announced``).

    A ``ChannelLinked`` is stamped here, at the announce, and not when it was
    built: a resume the pool holds behind its ending run is announced long after
    the press, and a link time earlier than the session's start would be one
    nothing was linked at. Both of its times are taken here: ``at`` for the log,
    and ``in_force_from`` on the gate's clock, which every call of the session
    is stamped after -- the run starts only once it is announced. Not at the
    press: for a held resume that would date the link before the peer could
    know of it, by as long as the hold lasts.
    """
    for each in intents:
        if isinstance(each, ChannelLinked):
            each = dataclasses.replace(each, at=time.time(), in_force_from=time.monotonic())
        bridge.emit(each)


def _emit_launch(
    state: AppState, session_id: str, ahead: tuple[Intent, ...], behind: tuple[Intent, ...]
) -> None:
    """
    A launch's ``on_announced``: ``ahead``, then the link mail ``session_id`` is
    a party to, then ``behind`` (``_emit_announced``).

    The mail -- read at startup from the links' own logs (``LinkMail``) -- goes
    behind the root's announce, because the store places it only beside a card,
    and ahead of the ``SessionSettled`` that ``behind`` opens with, so mail
    waiting for a resumed lead wakes it as mail sent in this run would.

    **It is taken here, at the announce, and not when the launch was pressed.** A
    resume the pool holds behind its ending run and then discards -- its row
    closed again, or resumed again -- is never announced, so its mail stays in
    ``LinkMail`` for the launch of the session that is.
    """
    mail = state.link_mail.take(session_id)
    restored: tuple[Intent, ...] = (ChannelsRestored(channels=(), messages=mail),) if mail else ()
    _emit_announced(state.bridge, (*ahead, *restored, *behind))


# What startup says of a link made before a link kept its conversation.
_RELINK = (
    "it was made before a link kept its conversation, so it delivers nothing:"
    " link the leads again"
)


def _read_conversations(
    restored: tuple[channel_log.Restored, ...],
    log: channel_log.ChannelLog,
    clock: boardlog.Clock,
) -> tuple[tuple[channel_log.Restored, ...], tuple[Concern, ...]]:
    """
    Every restored link's conversation, read once at startup beside the links,
    and the links again with each one made before a link kept its conversation
    withheld from the store.

    **A link made before that is never live** (planning/2026-11-20-a-link-owns-its-conversation.md,
    D2, R8): it has no ``messages`` directory (``Conversation.kept``), its mail
    was filed in board logs this build reads past, and a message sent over it
    now would be the only half of a conversation anything keeps. So it is
    withheld as a short or stopped log is, and said; relinking its name makes a
    new link and the sweep closes the old one. Nothing is copied or deleted.

    The mail of every other link that folds to a channel is returned, withheld
    or not: a message a link will not hand over is held mail, shown as such
    (``Snapshot.peer_held``). A conversation that could not be read whole, or
    holds records no writer of this build appended, is said, and what was read
    before the break is kept. A message whose sender or recipient is not one of
    its link's members is one ``send_to_peer`` never sends, and is dropped and
    said.
    """
    links: list[channel_log.Restored] = []
    mail: list[Concern] = []
    for each in restored:
        channel = each.channel
        if channel is None:
            links.append(each)
            continue
        read = log.conversation(each.link)
        if not read.kept:
            if each.withheld is None:
                LOG.warn("channel", f"{each.link}: restored as not live: {_RELINK}")
                each = dataclasses.replace(each, withheld=_RELINK)
            links.append(each)
            continue
        links.append(each)
        folded = channel_facts.conversation(each.link, read.said, clock)
        if read.broken is not None:
            LOG.warn("channel", f"{each.link}: its conversation was read short: {read.broken}")
        if folded.unplaced:
            LOG.warn(
                "channel",
                f"{each.link}: {folded.unplaced} record(s) of its conversation were not applied",
            )
        between = [m for m in folded.messages if {m.sender[0], m.recipient[0]} <= channel.members]
        if len(between) < len(folded.messages):
            LOG.warn(
                "channel",
                f"{each.link}: {len(folded.messages) - len(between)} message(s) of its"
                " conversation name a party that is not one of the link's members, and"
                " were dropped",
            )
        mail.extend(between)
    return tuple(links), tuple(mail)


def _read_pauses(
    restored: tuple[channel_log.Restored, ...], log: channel_log.ChannelLog
) -> tuple[tuple[ChannelId, Pause], ...]:
    """
    The pause each restored link holds, read once at startup beside its
    conversation and folded against its members (``channels.facts.paused``),
    by link id: lifted ones included, since a lift is told to both members.
    A link that folds to no channel has none. A pause log read short, or
    holding records no writer of this build appended, is said, and what was
    read before the break is kept.

    Handed to the store with the links (``ChannelsRestored.pauses``), which
    places one only on a link it holds: a withheld link's pause is never in
    force.
    """
    found: list[tuple[ChannelId, Pause]] = []
    for each in restored:
        if each.channel is None:
            continue
        read = log.pauses(each.link)
        if read.broken is not None:
            LOG.warn("channel", f"{each.link}: its pauses were read short: {read.broken}")
        folded = channel_facts.paused(each.link, read.said, each.channel.members)
        if folded.unplaced:
            LOG.warn(
                "channel",
                f"{each.link}: {folded.unplaced} record(s) of its pauses were not applied",
            )
        if folded.pause is not None:
            found.append((each.channel.id, folded.pause))
    return tuple(found)


class _Told(NamedTuple):
    """
    ``_read_told``'s answer, as ``ChannelsRestored`` takes it: who is still to
    be told on each closed link, and which of those links a relink's sweep
    closed and which it could not read the conversation of.
    """

    untold: tuple[tuple[ChannelId, frozenset[str]], ...] = ()
    swept: frozenset[ChannelId] = frozenset()
    unknown: frozenset[ChannelId] = frozenset()


def _read_told(restored: tuple[channel_log.Restored, ...], log: channel_log.ChannelLog) -> _Told:
    """
    Each restored closed link's leads still to be told it closed with mail on
    it, and how it closed, read once at startup beside its pauses and folded
    against its members (``channels.facts.untold``), by link id. A live link,
    and one that folds to no channel, has none to tell. A told log read short,
    or holding records no writer of this build appended, is said, and what was
    read before the break is kept: a lead it names is told, and a tell lost to
    the break is told again, which errs toward telling.

    Handed to the store with the links (``ChannelsRestored.untold``,
    ``untold_swept``, ``untold_unknown``).
    """
    found: list[tuple[ChannelId, frozenset[str]]] = []
    swept: set[ChannelId] = set()
    unknown: set[ChannelId] = set()
    for each in restored:
        if each.channel is None or each.channel.live:
            continue
        read = log.told(each.link)
        if read.broken is not None:
            LOG.warn("channel", f"{each.link}: its tells were read short: {read.broken}")
        folded = channel_facts.untold(each.link, read.said, each.channel.members)
        if folded.unplaced:
            LOG.warn(
                "channel",
                f"{each.link}: {folded.unplaced} record(s) of its tells were not applied",
            )
        if folded.members:
            found.append((each.channel.id, folded.members))
            if folded.swept:
                swept.add(each.channel.id)
            if folded.unknown:
                unknown.add(each.channel.id)
    return _Told(tuple(found), frozenset(swept), frozenset(unknown))


def _read_remembered(
    restored: tuple[channel_log.Restored, ...], log: channel_log.ChannelLog
) -> tuple[
    tuple[tuple[ChannelId, float, frozenset[str]], ...],
    tuple[tuple[ChannelId, float, float, bool], ...],
]:
    """
    Each restored live link's leads still to be told of a lift, and its latest
    check-in told, read once at startup from its told log and folded against
    its members (``channels.facts.remembered``), by link id. A closed link has
    no pause in force to tell of: its told log is ``_read_told``'s. A told log
    read short, or holding records no writer of this build appended, is said,
    and what was read before the break is kept: a tell lost to the break is
    told again, which errs toward telling.

    Handed to the store with the links (``ChannelsRestored.lifts``,
    ``ChannelsRestored.checked_in``), which takes each only while the pause
    the link restores with is the one it was told of.
    """
    lifts: list[tuple[ChannelId, float, frozenset[str]]] = []
    checked_in: list[tuple[ChannelId, float, float, bool]] = []
    for each in restored:
        if each.channel is None or not each.channel.live:
            continue
        read = log.told(each.link)
        if read.broken is not None:
            LOG.warn("channel", f"{each.link}: its tells were read short: {read.broken}")
        folded = channel_facts.remembered(each.link, read.said, each.channel.members)
        if folded.unplaced:
            LOG.warn(
                "channel",
                f"{each.link}: {folded.unplaced} record(s) of its tells were not applied",
            )
        if folded.lift is not None:
            lifts.append((each.channel.id, *folded.lift))
        if folded.check_in is not None:
            checked_in.append((each.channel.id, *folded.check_in))
    return tuple(lifts), tuple(checked_in)


def _read_stopped(
    restored: tuple[channel_log.Restored, ...],
    log: channel_log.ChannelLog,
    clock: boardlog.Clock,
) -> tuple[tuple[ChannelId, PeerStop], ...]:
    """
    Each restored live link's stops of a member still to be told to the lead
    at its other end, read once at startup from its told log and folded
    against its members (``channels.facts.stops_untold``), by link id, each
    stop's wall-clock time put on this run's clock by ``clock``. A closed
    link tells its close instead: its told log is ``_read_told``'s. A told log
    read short, or holding records no writer of this build appended, is said,
    and what was read before the break is kept: a tell lost to the break is
    told again, which errs toward telling.

    Handed to the store with the links (``ChannelsRestored.stopped``).
    """
    found: list[tuple[ChannelId, PeerStop]] = []
    for each in restored:
        if each.channel is None or not each.channel.live:
            continue
        read = log.told(each.link)
        if read.broken is not None:
            LOG.warn("channel", f"{each.link}: its tells were read short: {read.broken}")
        folded = channel_facts.stops_untold(each.link, read.said, each.channel.members)
        if folded.unplaced:
            LOG.warn(
                "channel",
                f"{each.link}: {folded.unplaced} record(s) of its stop tells were not applied",
            )
        found.extend(
            (each.channel.id, dataclasses.replace(stop, at=clock.monotonic_at(stop.at)))
            for stop in folded.stops
        )
    return tuple(found)


def _read_charters(
    restored: tuple[channel_log.Restored, ...], log: channel_log.ChannelLog
) -> tuple[channel_log.Restored, ...]:
    """
    ``restored`` with each link's charter replaced by the latest edit the
    operator made after linking (``channels.facts.chartered``), read once at
    startup, so the store is handed each link with the charter it has now. A
    link never edited keeps the charter it was made with. A charter log read
    short, or holding records no writer of this build appended, is said, and
    the edits read before the break are applied.
    """
    found: list[channel_log.Restored] = []
    for each in restored:
        if each.channel is None:
            found.append(each)
            continue
        read = log.charters(each.link)
        if read.broken is not None:
            LOG.warn("channel", f"{each.link}: its charter edits were read short: {read.broken}")
        folded = channel_facts.chartered(each.link, read.said)
        if folded.unplaced:
            LOG.warn(
                "channel",
                f"{each.link}: {folded.unplaced} record(s) of its charter edits were not applied",
            )
        if folded.charter is None:
            found.append(each)
            continue
        found.append(
            dataclasses.replace(
                each,
                channel=dataclasses.replace(
                    each.channel, charter=folded.charter, charter_edits=folded.edits
                ),
            )
        )
    return tuple(found)


def _read_contracts(
    restored: tuple[channel_log.Restored, ...], root: Path
) -> tuple[tuple[ChannelId, tuple[channel_contracts.Contract, ...]], ...]:
    """
    Every contract of each restored link the store is handed, as its journal on
    disk folds (``channels.contracts.read``), by link id: read once at startup
    beside its conversation, so what each member has yet to read is derived
    after a restart as it was before it (``Snapshot.contract_standing``). A
    withheld link has none
    here, since the store never holds it. ``root`` is where the links'
    directories are (``channels.log.root``).

    A journal read short, records that could not be applied, and version
    directories with no record are said; what was read before the break is
    handed over. A contract with no version placed is left out: it has nothing
    to show.
    """
    found: list[tuple[ChannelId, tuple[channel_contracts.Contract, ...]]] = []
    for each in restored:
        if each.channel is None or each.withheld is not None:
            continue
        link = each.link
        if not (is_channel_name(link.name) and is_channel_name(link.link_id)):
            continue
        link_dir = root / link.name / link.link_id
        held: list[channel_contracts.Contract] = []
        for name in channel_contracts.names(link_dir):
            read = channel_contracts.read(link_dir, name)
            if read.broken is not None:
                LOG.warn(
                    "channel", f"{link}: contract {name}'s journal was read short: {read.broken}"
                )
            if read.contract.unplaced:
                LOG.warn(
                    "channel",
                    f"{link}: {read.contract.unplaced} record(s) of contract {name}'s journal"
                    " were not applied",
                )
            if read.unrecorded:
                LOG.warn(
                    "channel",
                    f"{link}: contract {name} has bytes without a record:"
                    f" v{', v'.join(map(str, read.unrecorded))}",
                )
            if read.contract.versions:
                held.append(read.contract)
        if held:
            found.append((each.channel.id, tuple(held)))
    return tuple(found)


class LinkMail:
    """
    Link mail the store has not been handed: every message read from the links'
    conversations at startup, until a session it is from or to is launched.

    **The store holds no message between two sessions without a card**
    (planning/2026-11-20-a-link-owns-its-conversation.md, R5), so a message
    waits here until one of its two sessions is launched in this window, and is
    then taken once. A session that never comes back under its id leaves its
    mail here for the run, and in its link's log.

    Filled on the main thread before the bridge runs and taken from the asyncio
    thread a launch runs on, so under a lock.
    """

    def __init__(self, messages: tuple[Concern, ...] = ()) -> None:
        self._lock = threading.Lock()
        self._held = list(messages)

    def take(self, session_id: str) -> tuple[Concern, ...]:
        """Every held message ``session_id`` sent or was sent, now no longer held."""
        with self._lock:
            mine = [m for m in self._held if session_id in (m.sender[0], m.recipient[0])]
            self._held = [m for m in self._held if m not in mine]
        return tuple(mine)

    def __len__(self) -> int:
        with self._lock:
            return len(self._held)


def _record_fleet(state: AppState) -> Observer:
    """
    The session files' half of the observer: what each applied step means for a
    session's file (``fleetsync.changes``), queued for the fleet writer.

    Derived for every step and submitted for every session. Which of them have a
    file is the writer's to know: it drops a change for a session it was never
    told to admit, which is every session of the scripted driver.

    The wall clock is read once per batch, on the first step, as the board
    half's is.

    **It does not raise, and a failure stops nothing.** The step that could not
    be derived is one write a file does not get; the next step is derived as
    usual, because each change says what is true after it and not what moved.
    Said once per distinct failure and not once per step.
    """
    wall: list[float] = []

    def observe(before: Snapshot, intent: Intent, after: Snapshot, now: float) -> None:
        try:
            if not wall:
                wall.append(time.time())
            for change in fleetsync.changes(before, intent, after, wall[0]):
                state.fleet_writer.submit(change)
        except Exception as exc:  # noqa: BLE001 - see the docstring: this must not raise
            reason = f"{type(exc).__name__}: {exc}"
            if state.fleet_observer_failed != reason:
                state.fleet_observer_failed = reason
                LOG.error(
                    "fleet",
                    f"a session file change could not be derived ({reason}); the file"
                    " keeps what it said until that session's next change",
                )
                LOG.debug("fleet", traceback.format_exc())

    return observe


def _read_fleet_reports(reports: tuple[fleetsync.Report, ...]) -> None:
    """
    Say what the fleet writer settled since the last frame that the operator is
    owed a line for, on the draw thread.

    A session whose file is not this build's to write is said once: the writer
    reports the latch once. A change of whether a session is on the fleet that
    did not reach its file is said every time, because the next start will show
    the fleet as it was before the operator changed it. Any other write that did
    not land is the file missing a time or a cost, and is in the debug log.
    """
    for report in reports:
        match report:
            case fleetsync.Latched(session_id=session_id, reason=reason):
                LOG.warn(
                    "fleet",
                    f"{session_id}: its session file is not written again in this run:"
                    f" {reason}",
                )
            case fleetsync.Outcome(session_id=session_id, result=result):
                if report.written:
                    continue
                assert isinstance(result, sessionfile.Unwritten)
                if report.lost_fleet:
                    LOG.error(
                        "fleet",
                        f"{session_id}: whether it is on the fleet"
                        f" ({report.keys['in_fleet']}) did not reach its session file, so"
                        f" the next start may show it as it was: {result.reason}",
                    )
                else:
                    LOG.debug("fleet", f"{session_id}: session file not written: {result.reason}")
            case _:
                assert_never(report)


def _record_board(state: AppState, writer: boardsync.BoardWriter) -> Observer:
    """
    The observer one batch is applied under: each applied intent's board facts,
    queued for the log of the session they belong to.

    **A restore is settled here, in the order it was applied.** The store's
    report on a ``BoardRestored`` is the first moment anything knows whether the
    log may be appended to (``Restore.adoptable``), and the session's own first
    record can be the next intent in the same batch. So the log is adopted, or
    the session marked unrecorded, on the step that applied the restore.

    **Only** ``Fact.on_the_wall`` **is queued.** The record ``outcomes`` builds
    carries the store's monotonic stamp, which counts from boot and means
    nothing to the process that restores it. The reading it is converted with
    is taken once per batch, on the first fact, which is after the frame's own
    clock and so after every stamp in the batch.

    **It does not raise.** ``Store.apply_all`` abandons the whole batch when its
    observer does, and by then the intents are out of the queue: every agent
    parked on one of them would wait on an answer nothing will send. A fact
    that could not be derived is a hole in a log, so it ends the recording of
    every session being recorded -- which session it was is what could not be
    derived -- and the logs are told so.
    """
    reading: list[boardlog.Clock] = []

    def observe(before: Snapshot, intent: Intent, after: Snapshot, now: float) -> None:
        try:
            if isinstance(intent, BoardRestored):
                _settle_restore(state, writer, intent.session_id, after)
            for fact in boardfacts.outcomes(before, intent, after, now):
                entry = state.board_logs.get(fact.session_id)
                if entry is None:
                    continue
                if entry.awaiting:
                    # The queue's order rules this out for a session this process
                    # launched. Were it to happen the fact is in no log, and a
                    # log adopted afterwards would be missing it from its middle.
                    state.board_logs[fact.session_id] = dataclasses.replace(
                        entry,
                        awaiting=False,
                        why_not="its board changed before its log had been applied",
                    )
                    continue
                if not entry.recording:
                    continue
                if not reading:
                    reading.append(boardlog.Clock(wall=time.time(), monotonic=time.monotonic()))
                writer.submit(fact.session_id, fact.on_the_wall(reading[0]))
        except Exception as exc:  # noqa: BLE001 - see the docstring: this must not raise
            reason = f"a board fact could not be derived ({type(exc).__name__}: {exc})"
            LOG.error("board", f"{reason}; every board log is closed for this run")
            LOG.debug("board", traceback.format_exc())
            _stop_recording_everything(state, writer, reason)

    return observe


def _settle_restore(
    state: AppState, writer: boardsync.BoardWriter, session_id: str, after: Snapshot
) -> None:
    """
    Decide, from the store's report, whether a resumed session's log is this
    process's to append to.

    Adopted only when the read found the whole log in the session's own
    directory and the report says a record written behind the log would come
    from a reducer that holds everything the log says. Anything less and
    the session runs unrecorded for the life of the process, with the reason
    kept for the pane: appending would put a second history behind a board
    nobody restored.

    Only for a session whose restore this process is waiting on. A
    ``BoardRestored`` for any other is not this function's to act on.
    """
    entry = state.board_logs.get(session_id)
    if entry is None or not entry.awaiting:
        return
    # What the read already found is first: a log with records in a second
    # place, or only at the legacy path, is not appended to whatever the store
    # made of the half that was read (``boardsync.Found.unrecorded``).
    why = entry.why_not or board_pane.unrecorded_reason(after.restores.get(session_id))
    if why:
        LOG.warn("board", f"{session_id} is running unrecorded: {why}")
        state.board_logs[session_id] = dataclasses.replace(entry, awaiting=False, why_not=why)
        return
    writer.adopt(session_id)
    state.board_logs[session_id] = dataclasses.replace(entry, awaiting=False, recording=True)


def _stop_recording_everything(state: AppState, writer: boardsync.BoardWriter, reason: str) -> None:
    """
    End the recording of every session being recorded, and queue the record
    that makes each log say so (``codec.RecordingStopped``).

    ``marked`` starts False and is corrected when the marker's own outcome is
    read: until then nothing on disk says the log ends early.
    """
    for session_id, entry in list(state.board_logs.items()):
        if not entry.recording:
            continue
        state.board_logs[session_id] = dataclasses.replace(
            entry, recording=False, stopped=True, marked=False, why_not=reason
        )
        writer.submit(
            session_id,
            codec.RecordingStopped(at=time.time(), reason=reason[: codec.MARKER_REASON_CHARS]),
        )


def _landed(result: journal_files.Written | journal_files.Unwritten | None) -> bool | None:
    """
    Whether a stop marker is on disk where a restore will read it, or None when
    none was attempted.
    """
    if result is None:
        return None
    return isinstance(result, journal_files.Written) and result.gap is None


def _read_board_reports(state: AppState, reports: tuple[boardsync.Report, ...]) -> None:
    """
    Fold what the writer settled since the last frame into ``board_logs``, on
    the draw thread.

    Kept as state and not shown as events: the writer's list is emptied by the
    read, so a line drawn from one frame's reports would be on screen for one
    frame. A session's entry therefore counts every record of its that a
    restore will not read back, and holds the reason its recording stopped for
    as long as the session is on screen.

    A stop is logged once, when it is read. The writer reports it once.
    """
    for report in reports:
        entry = state.board_logs.get(report.session_id)
        match report:
            case boardsync.Stopped(reason=reason, marker=marker):
                LOG.error(
                    "board",
                    f"{report.session_id} is no longer being recorded: {reason}",
                )
                if entry is not None:
                    state.board_logs[report.session_id] = dataclasses.replace(
                        entry, recording=False, stopped=True, marked=_landed(marker), why_not=reason
                    )
            case boardsync.Outcome(record=record, result=result):
                if entry is None:
                    continue
                if isinstance(record, codec.RecordingStopped):
                    # The shell's own marker (``_stop_recording_everything``).
                    state.board_logs[report.session_id] = dataclasses.replace(
                        entry, marked=_landed(result)
                    )
                elif not report.kept:
                    state.board_logs[report.session_id] = dataclasses.replace(
                        entry, unkept=entry.unkept + 1
                    )
            case _:
                assert_never(report)


def board_logging(state: AppState) -> board_pane.Logging:
    """
    What the board pane is told about the logs, for this frame.
    """
    if state.board_log_unread is not None:
        # Before the two below: ``board_log`` is off here as well, and "switched
        # off" would say the operator chose it.
        return board_pane.Logging(
            unread=f"{state.board_log_unread.value} ({settings_mod.settings_path()})"
        )
    if state.board_writer is None:
        return board_pane.Logging(
            off=_LOG_SWITCHED_OFF if not state.settings.board_log else _LOG_FAKE
        )
    return board_pane.Logging(sessions=state.board_logs)


def begin_frame(state: AppState) -> None:
    """
    Runs before any panel draws.

    Order is the invariant: intents are applied *before* the snapshot is taken (I4),
    and the snapshot is taken exactly once (I2). Calling store.snapshot() again in a
    panel is a bug even when it looks harmless, because the two results can differ
    and the frame then renders torn state.
    """
    state.frame += 1

    _apply_theme_if_dirty(state)
    # Between frames: the only place the atlas is added to, and the only moment
    # ImGui's font size is the UI font's and not one a pane pushed.
    typeset.pre_frame()
    _keep_baked_sizes()
    # Every frame, figure or none on screen: the render process's timeout is
    # enforced here, and laid-out diagrams arrive here, between frames.
    figure_host.pump()
    # Its own reading, not ``frame_now``: that one is taken straight before the
    # apply, below, so a collection here cannot fall between it and the apply.
    _keep_gc_settled(time.monotonic())
    if state.pending_layout is not None:
        hello_imgui.switch_layout(state.pending_layout)
        state.pending_layout = None
    if state.pending_pane is not None:
        pane, state.pending_pane = state.pending_pane, None
        if state.runner is not None:
            # After the switch above, so the name is looked up in the layout that
            # is now current. A name that layout does not have is left alone.
            state.runner.docking_params.focus_dockable_window(pane)
    # Read after the theme, atlas and layout work and straight before the apply,
    # because the frame's instant is also the reducer's ``now``: a link is live
    # since that reading (``Snapshot.channel_since``), and a reading taken
    # before work the frame does first would date it earlier than any agent
    # could have seen it.
    state.frame_now = time.monotonic()
    state.frame_wall = time.time()
    apply_intents(state)
    state.frame_snap = state.store.snapshot()
    # Before any pane draws a box, so a message given back is in it this frame.
    _read_sends(state)
    state.compose.settle(state.frame_snap)
    state.cards.prune(state.frame_snap)
    state.transcripts.prune(state.frame)
    # Before anything draws, so no pane can render a cursor pointing at an
    # obligation that was answered between frames. In FOCUS it never takes the
    # operator to another session (``FocusState.settle``'s ``keep_session``);
    # read after the layout switch above, so it is the layout this frame draws.
    # With no runner there is no layout to name, and none is FOCUS.
    in_focus = state.runner is not None and hello_imgui.current_layout_name() == FOCUS
    state.focus.settle(state.frame_snap, keep_session=in_focus)
    _check_for_overdue_commands(state)
    _check_for_due_check_ins(state)
    _check_for_unstarted_runs(state)
    _read_survivor_checks(state)
    _feed_read_only(state)
    _feed_grants(state)
    # Shortcuts are handled once per frame, before any panel draws, so they behave
    # the same whichever pane happens to have focus.
    _handle_keys(state)


def _feed_read_only(state: AppState) -> None:
    """
    Hand the batch approves the connector tools the operator marked read-only,
    once a frame before any key or pane can approve: ``Settings`` is the only
    source, so a marking reaches a batch only from the operator's own settings,
    and an edit to them counts from the next frame.
    """
    state.review.read_only = frozenset(state.settings.read_only_connector_tools)


def _feed_grants(state: AppState) -> None:
    """
    Hand New Task and the resume forms whether grants are offered, once a frame
    before either is drawn or pressed.

    **The settings file answers, not the copy read at start-up**
    (``settings.launch_grants_now``): a hand edit to ``launch_grants`` reaches the
    next frame in either direction, and ``state.settings`` is brought to it so
    nothing else reads an older value. The one setting that changes outside
    ``_apply_settings``, because nothing in the app can change it.
    """
    on = settings_mod.launch_grants_now()
    if on != state.settings.launch_grants:
        state.settings = state.settings.merged(launch_grants=on)
    state.launcher.grants_enabled = on
    state.resume.allow_grants(on)


def _handle_keys(state: AppState) -> None:
    """
    The frame's bare keys: the approval shortcuts, then the card menu's key and
    the layout keys.

    One function because the later ones need what the first decided. ``review.Hold``
    is stepped once a frame, inside ``review.handle_keys``, and whether that step
    let the keys through is the answer for every bare key in the application --
    the Enter, Tab or Escape of a sentence whose text box was removed is no more a
    layout key than its ``a`` is an approval, and its ``m`` opens no menu.

    **An Escape a find row took is not theirs**, on the frame it closed the row
    or on a repeat of that press while it is held (``FindBar.spent_escape``, and
    the rail's ``FleetFind.spent_escape``): it was aimed at the row, and read here
    it would also cancel an argument edit, dropping what was typed, or leave
    FOCUS. One answer, asked once, for every reader below.

    **An open card menu takes all of them.** Keyboard navigation is off, so an
    open popup does not claim the keyboard and reads no key by itself: the menu
    reads its own arrows, Enter and Escape as it draws. Left to this function as
    well, the Enter that chooses an item would switch the layout and an ``a``
    pressed over an open menu would approve a call. The hold is not stepped on
    those frames either. A menu takes no text, so there is no typing for it to
    miss, and a hold that was standing when the menu opened is still standing
    when it closes. Details and the close confirmation are modal popups, which do
    claim the keyboard, and the readers below defer to that as they do for the
    launcher.
    """
    # Before anything returns, and both rows asked every frame: asking is what lets
    # a press a find row took go once it is released (``FindBar.spent_escape``).
    frame = imgui.get_frame_count()
    down = imgui.is_key_down(imgui.Key.escape)
    in_transcript = state.transcripts.find.spent_escape(frame, down)
    in_rail = state.rail.find.spent_escape(frame, down)
    spent = in_transcript or in_rail
    busy = state.cards.claim_keys()
    snap = state.frame_snap
    if snap is None or busy:
        return
    review.handle_keys(snap, state.focus, state.review, state.bridge, escape_spent=spent)
    if not state.review.hold.free:
        return
    _handle_card_key(state)
    _handle_layout_keys(state, escape_spent=spent)


def _keep_baked_sizes() -> None:
    """
    Keep every font size ImGui has rasterised from being discarded and moved
    (``theme.keep_baked_sizes`` says why), after the seam's turn: a change of
    family or of size is known by then, and is what lets go of the old sizes.

    Whatever it raises is logged once and the frame goes on. This runs ahead of
    the intents, and a frame that applies none is worse than one whose glyphs
    may come out at the wrong size.
    """
    try:
        theme.keep_baked_sizes(typeset.gate.epoch())
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        if _PANEL_ERRORS.get("baked sizes") != detail:
            _PANEL_ERRORS["baked sizes"] = detail
            LOG.error("ui", f"baked sizes: {detail}")
            LOG.debug("ui", traceback.format_exc())


GC_QUIET_S = 3.0
"""
How long the pointer, the wheel and every widget must have been still before the
collector may be settled (``_keep_gc_settled``): long enough that a drag or a
scroll has ended, as hello_imgui's own idling waits after the last event.
"""

GC_SETTLE_EVERY_S = 300.0
"""
The least time between two settlings after the one at start-up. A settling is a
full collection over the whole heap, and costs what a gen-2 pause costs (about
0.15 ms per thousand tracked objects here); every five minutes of a quiet pane
keeps what a session has added since out of the next drag's way.
"""


@dataclass
class _GcSettling:
    """
    When input was last seen, and when the collector was last settled: ``None``
    until ``main``'s first settling, so nothing outside the application freezes.
    """

    input_at: float = 0.0
    settled_at: float | None = None


_GC = _GcSettling()


def gc_settle_due(now: float, input_at: float, settled_at: float | None) -> bool:
    """
    Whether the collector should be settled now: never before the application has
    settled it once, then when the input has been quiet ``GC_QUIET_S`` and the last
    settling is ``GC_SETTLE_EVERY_S`` old.
    """
    if settled_at is None:
        return False
    return now - input_at >= GC_QUIET_S and now - settled_at >= GC_SETTLE_EVERY_S


def _settle_gc() -> None:
    """
    Collect everything, then freeze what survives (``gc.freeze``), so the gen-2
    collections the frame's allocations set off walk only what has been made since.

    **Why.** A figure's build allocates tens of thousands of ``ImVec2``, which sets
    off gen-2 collections during a drag, and each walks every tracked object in the
    process: 106-127 ms each over a session's heap of 650,000 objects, the frame
    stalled throughout; frozen, under 1 ms (2026-10-22,
    ``shots/native-cost/gc_drag.py``). Raised thresholds only postpone that pause to
    a later frame. Unfreezing first lets a frozen object that has since become
    cyclic garbage be collected, so memory does not grow across settlings.
    """
    gc.unfreeze()
    gc.collect()
    gc.freeze()


def _keep_gc_settled(now: float) -> None:
    """
    Note input, and settle the collector when it is due (``gc_settle_due``). Never
    raises: a frame without it only risks a pause.
    """
    try:
        if imgui.get_current_context() is not None:
            io = imgui.get_io()
            if (
                io.mouse_delta.x
                or io.mouse_delta.y
                or io.mouse_wheel
                or io.mouse_wheel_h
                or imgui.is_any_mouse_down()
                or imgui.is_any_item_active()
            ):
                _GC.input_at = now
        if gc_settle_due(now, _GC.input_at, _GC.settled_at):
            started = time.perf_counter()
            _settle_gc()
            _GC.settled_at = now
            LOG.debug("app", f"collector settled in {(time.perf_counter() - started) * 1e3:.0f} ms")
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        if _PANEL_ERRORS.get("gc") != detail:
            _PANEL_ERRORS["gc"] = detail
            LOG.error("ui", f"collector settling: {detail}")


# Opens the focused card's menu. A bare letter, like every other key that acts on
# what the cursor is on, and one that ``review.SHORTCUTS`` and the layout keys do
# not use.
CARD_MENU_KEY = imgui.Key.m


def _handle_card_key(state: AppState) -> None:
    """
    ``m`` opens the menu of the card the cursor is on. Reached only on a frame
    whose keys ``review.Hold`` let through: see ``_handle_keys``.

    Only asked for here. The fleet pane opens it, on the card it draws as
    focused, and an ask no card takes is gone at the next frame
    (``MenuState.claim_keys``). Not with a modifier down: Ctrl+M is not this key.
    """
    io = imgui.get_io()
    if _modal_up(state) or io.want_capture_keyboard:
        return
    if io.key_ctrl or io.key_alt or io.key_super:
        return
    if imgui.is_key_pressed(CARD_MENU_KEY, False):
        state.cards.open_from_key = True


def _modal_up(state: AppState) -> bool:
    """
    Whether one of the application's own forms is up: New Task, the resume
    form or the settings dialog. Each is a modal whose focus can sit on a combo,
    where the keyboard is not captured and a bare key would otherwise reach the
    frame as well (see ``_handle_layout_keys``). Last frame's value, for the
    reason given there.
    """
    return state.launcher.is_open or state.resume.is_open or state.settings_dialog.is_open


def _handle_layout_keys(state: AppState, *, escape_spent: bool = False) -> None:
    """
    Tab triages, Enter focuses, Esc returns. Reached only on a frame whose keys
    ``review.Hold`` let through: see ``_handle_keys``.

    Esc is shared with "cancel the edit I am in the middle of", and the edit wins:
    yanking the layout out from under someone mid-diff is the failure mode this
    whole two-mode design has to avoid, and an operator pressing Esc over an open
    argument editor means the editor.

    A modal wins over both: any of ``_modal_up``'s.
    ``want_capture_keyboard`` covers the usual case -- the launcher's task box has
    the keyboard -- but not a modal whose focus sits on a combo, where Esc would
    otherwise dismiss the modal *and* change layout in the same frame. ``is_open``
    here is last frame's value, which is the one that matches the frame the
    operator was looking at when they pressed the key.

    ``escape_spent`` is an Escape the find row took (``_handle_keys``): not one
    that returns.

    A chord is not one of these keys. Ctrl+Tab is ImGui's own window switcher and
    Ctrl+Enter sends a prompt; neither captures the keyboard while the mouse is over
    a typeset view, which submits no item, so with only the capture guard both would
    also change the layout. The same rule as ``review.handle_keys``.
    """
    snap = state.frame_snap
    io = imgui.get_io()
    if snap is None or _modal_up(state) or io.want_capture_keyboard:
        return
    if io.key_ctrl or io.key_alt or io.key_super:
        return
    current = hello_imgui.current_layout_name()
    if imgui.is_key_pressed(imgui.Key(LAYOUT_KEYS[TRIAGE])) and current != TRIAGE:
        hello_imgui.switch_layout(TRIAGE)
    elif imgui.is_key_pressed(imgui.Key(LAYOUT_KEYS[FOCUS])) and current != FOCUS:
        hello_imgui.switch_layout(FOCUS)
    elif (
        imgui.is_key_pressed(imgui.Key.escape)
        and current == FOCUS
        and state.review.editing is None
        and not escape_spent
    ):
        hello_imgui.switch_layout(TRIAGE)


# Last error each panel reported, so a panel failing every frame logs once rather
# than 60 times a second and flushes the ring buffer of everything useful.
_PANEL_ERRORS: dict[str, str] = {}


def guarded(name: str, draw: Callable[[], None]) -> Callable[[], None]:
    """
    Wrap a panel so a bug in it cannot take the application down with it.

    This matters more here than in most UIs. The window owns every live agent
    session and every parked approval, so an unhandled exception in one panel's
    draw code destroys work that is not recoverable -- an operator loses running
    agents to a rendering bug in a pane they were not even looking at.

    Safe only because ImGui error recovery is enabled in post_init. Catching
    mid-draw leaves the ImGui stack unbalanced (a begin_child with no end_child),
    and with recovery asserts on that aborts the process -- trading one crash for
    another. With recovery on, the stack is unwound where the exception is caught,
    back to what it was when the panel was entered, and ImGui logs what was left
    open. So the failure is drawn in the panel's own window and not inside a child
    the raise left open, where it is clipped and may be scrolled out of sight, and
    the caller's ``end`` ends the window it began.

    Between frames, as ``pre_new_frame`` is called, there is no current window:
    nothing to unwind, and nowhere to draw -- ImGui's ``ErrorRecoveryStoreState``
    reads the window unchecked, and a text call raises. There the log is the
    whole of what the guard says.

    What was raised is drawn through ``drawable``: an exception can quote the very
    text a text call refused, and this is the one place a second raise has nothing
    above it to catch it.

    A pane that shows parked calls says more than that it failed (``_reviewing``):
    what it had on screen is not known, so nothing is approved until it draws.
    """

    def wrapper() -> None:
        context = imgui.get_current_context()
        entered: imgui.internal.ErrorRecoveryState | None = None
        if context is not None and context.current_window is not None:
            entered = imgui.internal.ErrorRecoveryState()
            imgui.internal.error_recovery_store_state(entered)
        try:
            draw()
        except Exception as exc:
            detail = drawable.text(f"{type(exc).__name__}: {exc}")
            if _PANEL_ERRORS.get(name) != detail:
                _PANEL_ERRORS[name] = detail
                LOG.error("ui", f"{name}: {detail}")
                LOG.debug("ui", traceback.format_exc())
            if entered is None:
                return
            imgui.internal.error_recovery_try_to_recover_state(entered)
            imgui.text_colored(P.danger.vec4, f"{name} failed to draw")
            imgui.text_wrapped(detail)
            imgui.text_disabled("the rest of the app, and every running agent, is unaffected")
            if name in _REVIEW_PANES:
                imgui.push_text_wrap_pos(0.0)
                imgui.text_colored(P.warn.vec4, _APPROVE_HELD)
                imgui.pop_text_wrap_pos()

    return wrapper


# The panes that show a parked call, by the label each is docked under, and the
# name each reports to the review state by. A draw of one of these that raises
# holds every approve (``review.withheld``).
_REVIEW_PANES = {panes.NEEDS_YOU.title: review.INBOX, panes.DETAIL.title: review.DETAIL}

_APPROVE_HELD = (
    "nothing is approved while this pane cannot draw: a, A and the approve buttons "
    "send nothing. r rejects the call under the cursor at once when it is the queue "
    "that cannot draw, and closing a session ends its parked calls."
)


def _reviewing(state: AppState, label: str, draw: Callable[[], None]) -> Callable[[], None]:
    """
    A pane that shows parked calls, telling the review state how each draw of it
    came out, and raising what the pane raised for ``guarded`` to say.

    Here, around the pane's own function, and not in ``guarded``: that one wraps
    every callback the runner has and holds no state, and this is the wiring of
    two particular panes to the state that decides an approve. A draw that returns
    is one that reached its end, which is all "whole" means here -- how much of a
    body it set is the pane's own report (``ReviewState.body_shown``).
    """
    pane = _REVIEW_PANES[label]

    def wrapper() -> None:
        frame = int(imgui.get_frame_count())
        try:
            draw()
        except Exception:
            state.review.pane_drew(pane, frame, False)
            raise
        state.review.pane_drew(pane, frame, True)

    return wrapper


# How long the counts may disagree before it is treated as a lost approval rather
# than the ordinary lag between a gate parking and the UI applying its intent.
_LOST_APPROVAL_GRACE_S = 3.0

# A bus request is answered by the frame that applies its intent, so it should be
# outstanding for a fraction of one frame. This is generous by three orders of
# magnitude on purpose: it is a wedge detector, not a latency budget.
_STRANDED_REQUEST_GRACE_S = 5.0

# How long the frame loop may go without draining, with agents parked behind it,
# before the host is reported wedged.
#
# Long enough that nothing a live host does reaches it: idling runs at fps_idle and
# still drains every frame, and even a pathological single-frame stall is orders of
# magnitude under this. Short enough to be worth having -- the failure it names cost
# ~18h in session 7f0b40c2, and the whole complaint about APPROVAL_TIMEOUT_S as a
# host-death backstop is that six hours is not a detection latency, it is an outage.
_DRAIN_STALL_S = 30.0

# How often the loop-side watchdog wakes. Each tick is three integer comparisons
# and a subtraction against thresholds measured in seconds, so this is a resolution
# choice and not a cost one.
_WATCHDOG_POLL_S = 1.0


async def watch(state: AppState) -> None:
    """
    Run every watchdog, on the asyncio loop, forever.

    **This lives here rather than in ``begin_frame`` because the frame loop is one
    of the things being watched.** All three of these checks were previously called
    from the frame loop, which makes them unable to report the failure that matters
    most: a UI thread that has died or wedged stops draining, stops applying
    intents, and stops running its own watchdogs in the same instant. The evidence
    is a park nobody answers, and the thread that would have said so is the thread
    that is gone.

    The asyncio loop is the right host because it is where the parked agents
    themselves are: if it is dead too, there is nothing left to warn about.

    Reads the store and never writes it. ``Store`` is documented as not thread-safe
    and that is about writes -- ``snapshot()`` is a single attribute read of a
    frozen value, which is exactly what a watchdog on another thread can afford to
    take. Every mutation still happens on the frame loop.

    One clock reading per tick, taken here rather than inside each check, so three
    warnings raised on the same tick describe the same instant. Passing it in is
    also what makes the thresholds testable at all: they are measured in tens of
    seconds and no test can afford to wait one out.

    A tick that raises is logged and the loop continues. An exception escaping this
    coroutine kills the task and takes all three watchdogs with it, silently, which
    is the one failure mode a watchdog cannot have -- the same reason ``guarded``
    exists for the draw path.
    """
    while True:
        await asyncio.sleep(_WATCHDOG_POLL_S)
        try:
            now = time.monotonic()
            _check_for_lost_approvals(state, now)
            _check_for_stranded_requests(state, now)
            _check_for_drain_stall(state, now)
        except Exception as exc:
            LOG.error("watchdog", f"{type(exc).__name__}: {exc}")


def _stalled_transcripts(snap: Snapshot) -> tuple[Transcript, ...]:
    """
    Where to write a host-stall warning so the operator meets it on the way back in.

    The nodes with approvals on screen first, because a stall is a fact about the
    call they are holding. When the store shows none, the drain that would have put
    them there is the thing that stopped -- so the session roots take it instead,
    and the warning is not lost for being unable to name its node.

    Not a root recalled from its session file. Nothing runs behind a closed
    card, so no approval of its can be parked, and the warning would be the only
    text in a transcript that was never loaded.
    """
    parked = tuple(dict.fromkeys(p.node for p in snap.approvals))
    nodes = parked or tuple(
        n for n in snap.order if n[1] is None and n in snap.nodes and snap.nodes[n].recalled is None
    )
    return tuple(snap.nodes[n].transcript for n in nodes if n in snap.nodes)


def _check_for_drain_stall(state: AppState, now: float | None = None) -> None:
    """
    Agents are parked at the gate and nothing is taking the queue: the host is wedged.

    **Warn only. This must never deny.** Its false-positive mode is an OS suspend or
    a closed lid, which stalls the drain and the clock together and is precisely the
    overnight park the gate exists to protect -- a deny arm here would auto-refuse
    the approvals the mechanism was built to keep alive. Whether host-fully-dead
    self-detects, and so whether a deny arm is ever needed, is probe P2's question
    and is not answered here.

    The two conditions are both necessary. A stalled drain with nothing parked is an
    idle application and says nothing; parked approvals with a live drain is the
    ordinary state of an operator who has not looked yet, and is I8 working.

    Latched, so a wedged host logs once rather than once per poll for as long as it
    stays wedged; cleared as soon as a drain lands, so a recovered host can report
    again if it wedges twice.
    """
    at = time.monotonic() if now is None else now
    parked = state.bridge.parked_count
    stalled_for = state.bridge.drain_stalled_for(at)
    if parked == 0 or stalled_for < _DRAIN_STALL_S:
        state.stall_reported = False
        return
    if state.stall_reported:
        return
    state.stall_reported = True
    LOG.error(
        "gate",
        f"the frame loop has not drained for {stalled_for:.0f}s with {parked} approval(s) "
        "parked - this host looks wedged, and no approval can be answered until it "
        "recovers. Nothing has been denied",
    )
    for transcript in _stalled_transcripts(state.store.snapshot()):
        transcript.append(
            SegmentKind.ERROR,
            f"\n--- the pptmstr host stopped draining {stalled_for:.0f}s ago with "
            f"{parked} approval(s) parked; no decision has been made ---\n",
        )


def _check_for_stranded_requests(state: AppState, now: float | None = None) -> None:
    """
    A bus request that outlives several frames was dropped.

    Unlike a parked approval, this has no surface at all -- an agent awaiting
    ``claim_task`` is not an obligation and appears nowhere in ``needs_you``, by
    design. So there is nothing on screen that would look wrong.

    Worth a watchdog because the store commits the domain change at *apply* time
    while the answer travels separately: a lost effect leaves the board reading
    "claimed" while the agent that claimed it was eventually told, at shutdown,
    that there was nothing to claim. The two disagree and neither side complains.

    Found by the `research` template reviewing this codebase, which is the first
    thing the team feature has been used for.

    ``now`` is the clock to measure against, defaulting to the frame's. A caller
    that already has one reading passes it, so every check in a sweep agrees about
    the instant it is describing.
    """
    at = state.frame_now if now is None else now
    outstanding = state.bridge.asking_count
    if outstanding == 0:
        state.stranded_since = None
        state.stranded_reported = False
        return
    if state.stranded_since is None:
        state.stranded_since = at
        return
    waited = at - state.stranded_since
    if waited >= _STRANDED_REQUEST_GRACE_S and not state.stranded_reported:
        state.stranded_reported = True
        LOG.error(
            "bus",
            f"{outstanding} bus request(s) unanswered for {waited:.0f}s - "
            "an agent is blocked on a reply the frame loop never settled",
        )


def _check_for_lost_approvals(state: AppState, now: float | None = None) -> None:
    """
    Every parked agent must be visible as something the operator can answer.

    The Bridge knows how many agents are blocked on a future; the store knows how
    many approvals are on screen. They should agree. When the Bridge is holding
    more than the queue shows, an agent is blocked behind an approval nobody can
    reach -- which is a permanent hang that looks like the agent simply stopped.

    Worth checking rather than trusting, because every way this can happen is a
    silent one: an intent for a node the store never learned about, a dropped
    emit, an ordering assumption that does not hold. The failure has no natural
    symptom, so it needs an unnatural one.

    Debounced: parking registers the future before the intent reaches the store,
    so the counts legitimately disagree for a frame or two.

    Reads the store directly rather than the frame's snapshot. Off the frame loop
    there is no frame, and a host whose UI thread has stopped applying intents is
    the case this is worth the most in -- the parked approvals pile up on the Bridge
    while the store's view of them stays exactly where the last drain left it.
    """
    at = state.frame_now if now is None else now
    snap = state.store.snapshot()
    parked = state.bridge.parked_count
    # Approvals only, not the whole obligation list: this compares parked futures to
    # what the operator can reach, and a question or a crash has no future behind it.
    visible = len(snap.approvals)

    if parked <= visible:
        state.lost_since = None
        state.lost_reported = False
        return

    if state.lost_since is None:
        state.lost_since = at
        return
    if at - state.lost_since < _LOST_APPROVAL_GRACE_S:
        return
    if not state.lost_reported:
        state.lost_reported = True
        LOG.error(
            "gate",
            f"{parked - visible} agent(s) blocked on an approval that is not in the "
            "queue - they cannot be answered and will hang until the hook times out",
        )


def _apply_theme_if_dirty(state: AppState) -> None:
    """
    Push the palette into ImGuiStyle, at most once per theme change.

    This cannot live in ``post_init``, which is the obvious home for it.
    hello_imgui applies its own built-in theme (``tweaked_theme``, defaulting to
    darcula_darker) as part of runner setup, and there is no "none" among the
    options -- so a style set in post_init is overwritten before the first frame
    and the app silently wears hello_imgui's theme instead of ours. Doing it at the
    top of a frame lands after that.

    Still a per-change operation, not a per-frame one: ImGuiStyle persists across
    frames, and rewriting fifty colours every frame to achieve nothing would be a
    real cost on a path that runs at 60fps.
    """
    if not state.theme_dirty:
        return
    theme.apply_style()
    if state.runner is not None:
        state.runner.imgui_window_params.background_color = P.bg.vec4
    state.theme_dirty = False


def _containment_refusal(check: cli_version.FloorCheck) -> str | None:
    """
    Why a contained launch cannot proceed against this version reading, or None.

    Pure, so the three outcomes can be exercised without spawning anything.

    ``Unreadable`` refuses. ``planning/2026-09-03-a-dangerously-autonomous-mode.md``
    §8c measured that the CLI accepts an unrecognised settings key silently, so a CLI
    that cannot be interrogated is a CLI that may ignore every sandbox key in
    ``spec.containment`` and start a session the operator believes is contained.
    ``cli_version`` keeps "could not tell" separate from "checked and fine" precisely
    so this decision can be made here rather than collapsed there.
    """
    match check:
        case cli_version.MeetsFloor():
            return None
        case cli_version.BelowFloor(version=version, floor=floor):
            return (
                f"the CLI reports {version}, below the {floor} floor for the sandbox keys "
                "this mode sets - an older CLI accepts them silently and runs uncontained"
            )
        case cli_version.Unreadable(detail=detail, floor=floor):
            return (
                f"the CLI version could not be read ({detail}), so the {floor} floor for "
                "the sandbox keys this mode sets cannot be confirmed"
            )
        case _:
            assert_never(check)


def _live_sessions(snap: Snapshot | None) -> frozenset[str]:
    """
    The ids of the sessions on screen that have not ended: every root whose state is
    not terminal.

    What New Task's session list marks and the resume form warns about, because a
    session resumed under one of these ids ends the run that holds it. Read from the
    snapshot and not from the pool: a root that has not ended is what the operator
    sees as running, and the pool's own table also holds sessions whose run is over.

    A walk over the node table, so it is for a frame the launcher is drawn on and
    not for every frame.
    """
    if snap is None:
        return frozenset()
    return frozenset(
        node[0] for node, rec in snap.nodes.items() if node[1] is None and not rec.state.is_terminal
    )


def _resume_ends(state: AppState, showing: str | None) -> frozenset[str]:
    """
    The ids a surface that resumes ``showing`` warns about: the sessions a
    resume would end a run of. Every root that has not ended
    (``_live_sessions``), and ``showing`` itself when the pool still has a run
    under its id. ``showing`` is the session on the resume form, or the one
    picked in New Task's session list; None is neither.

    The second is a session that failed with its process still attached -- an
    error result leaves the client connected -- or one closed a moment ago and
    still being ended. Its root is terminal, so the snapshot does not call it
    live, and pressing resume ends that process all the same
    (``SessionPool.submit``). Asked of the pool for the one session about to
    be resumed and not for every card.
    """
    live = _live_sessions(state.frame_snap)
    pool = state.pool
    if showing is None or showing in live or pool is None:
        return live
    return live | {showing} if pool.has_run((showing, None)) else live


@dataclass(frozen=True, slots=True)
class _Unreadable:
    """A session's log could not be read at all, and why."""

    reason: str


@dataclass(frozen=True, slots=True)
class _Logged:
    """
    What reading a resumed session's log gave, and the one reading of both
    clocks taken when it was read (``intents.BoardRestored.clock``).

    ``unrecorded`` is ``boardsync.Found.unrecorded``: why nothing may be
    appended for the session whatever the store makes of ``board``, or None
    when its own directory holds everything that was found for it.
    """

    board: boardlog.Board | boardsync.NoLog | _Unreadable
    clock: boardlog.Clock
    unrecorded: str | None = None


def _read_log(writer: boardsync.BoardWriter, session_id: str) -> _Logged:
    """
    Read one session's log, from the two places ``writer`` looks. Runs on a
    worker thread: it lists directories and reads every file in one.

    ``boardsync.find`` and not ``load``: where the board was read, and whether
    it may be appended behind, are the half of the answer this launch acts on.

    Whatever the read raises is a value. A launch is worth more than its log, so
    a log that cannot be read is a session that runs unrecorded and says so, not
    a launch that is refused.
    """
    board: boardlog.Board | boardsync.NoLog | _Unreadable
    unrecorded: str | None = None
    try:
        found = boardsync.find(session_id, writer.root, writer.legacy)
        board, unrecorded = found.board, found.unrecorded
    except Exception as exc:  # noqa: BLE001 - reported as the reason it is
        board = _Unreadable(f"{type(exc).__name__}: {exc}")
    return _Logged(board, boardlog.Clock(wall=time.time(), monotonic=time.monotonic()), unrecorded)


def _left_behind(state: AppState, session_id: str) -> str | None:
    """
    Why the move at startup left this session's log at the old path, or None
    when it left none there: ``boardsync.Left.reason`` for the entry of that
    name.
    """
    migration = state.migration
    if migration is None:
        return None
    return next((left.reason for left in migration.left if left.name == session_id), None)


def _why_unrecorded(state: AppState, session_id: str, unrecorded: str) -> str:
    """
    ``boardsync.Found.unrecorded`` as the pane is given it: the reason, and
    after it what the move at startup said of the session's old directory when
    that is why there are two places.
    """
    left = _left_behind(state, session_id)
    if left is None:
        return unrecorded
    return f"{unrecorded}. Log left at the old path when pptmstr started: {left}"


def _newest(board: boardlog.Board) -> float | None:
    """
    The latest wall-clock time a restored board carries, or None for one that
    carries none. What the pane calls "written up to": the board shows no later
    fact, which is not a claim that the log holds no later record.
    """
    times: list[float] = []
    for task in board.tasks:
        times += [version.at for version in task.versions]
        times += [at for at in (task.completed_at, task.released_at) if at is not None]
    for concern in board.concerns:
        times.append(concern.posted_at)
        if concern.delivered_at is not None:
            times.append(concern.delivered_at)
    return max(times, default=None)


def _addresses_of(board: boardlog.Board, session_id: str) -> dict[str, str | None]:
    """
    Every address a logged board has for a sub-agent of ``session_id``, with
    the agent id it belonged to: what ``AgentSession`` is constructed with so a
    new agent is never given an earlier agent's name.

    A party an older log knows by address alone is in it with no id. Nothing can
    be handed that address back, and nothing else may take it either.

    Built by ``naming.reserved``, as the board's own copy of this table is from
    the ``Restore.parties`` the store makes of the same log (``addresses._addresses``):
    the driver allocates from this one and the board names agents from that one,
    so they have to be one table.
    """
    named: list[tuple[str, str | None]] = [
        (address, node[1])
        for node, address in board.addresses
        if node[0] == session_id and node[1] is not None
    ]

    def bare(party: boardlog.Party | None) -> None:
        if isinstance(party, str):
            named.append((party, None))

    for task in board.tasks:
        for party in (task.declared_by, task.holder, *task.held_by, *task.released_by):
            bare(party)
        for version in task.versions:
            bare(version.by)
    for concern in board.concerns:
        bare(concern.sender)
        bare(concern.recipient)
    return naming.reserved(named)


def _carried_addresses(state: AppState, session_id: str | None) -> dict[str, str | None]:
    """
    The address table a session is constructed with: nothing for a new id, and
    for a resumed one every address its earlier agents answered to -- what the
    log read in this process names (``_addresses_of``) and what the last run of
    it in this process had in its own table, which is the log's plus whatever
    that run allocated.

    One table and not the first that is found, because the two are different
    facts about the same names and ``naming.reserved`` is what says how they
    combine.
    """
    if session_id is None:
        return {}
    earlier = state.ran.get(session_id)
    tables = (
        state.restored_addresses.get(session_id, {}),
        {} if earlier is None else earlier.addresses(),
    )
    return naming.reserved(pair for table in tables for pair in table.items())


def _open_board_log(state: AppState, session_id: str, logged: _Logged | None) -> None:
    """
    Decide how a session the pool has just taken is recorded, and hand a logged
    board to the store. On the asyncio thread, **with no await between
    ``pool.submit`` returning and this**.

    That is the ordering guarantee. ``Bridge.to_ui`` is one queue with one
    consumer, and a session emits a bus intent only from a handler the SDK runs
    as a task, which cannot run until this coroutine next yields. So a
    ``BoardRestored`` emitted here is behind the root's announce -- which
    ``submit`` emits itself and which says nothing of a board -- and ahead of
    everything else the session will ever say.

    **After the pool's answer and not before it**, so a launch the pool refused
    restores nothing: a board in the store with no row to show it would hold
    its ids against every other session. A session that is taken and then fails
    to start -- refused for its directory by ``AgentSession.run``, a CLI that
    does not connect -- has been announced, so its row stays, failed, and the
    board is drawn on it.

    ``logged`` is None for a session that did not resume: its id was minted for
    this launch, so no log can exist under it, and it is adopted outright.

    **A log the read found in two places, or only at the legacy path, is never
    adopted** (``_Logged.unrecorded``). What was read is still restored, so the
    board is on screen; the session runs unrecorded with the reason, which names
    both directories, as one whose restore came back short does.

    **A session this process already has an entry for is left exactly as it is.**
    That is a relaunch under an id this window has already run: the store holds
    that board and is ahead of the disk by whatever the writer has queued, so
    the log on disk is a prefix of it and this process is its only writer.
    Reading it back would show the store a board that differs from its own, and
    the store's refusal of that is indistinguishable from the same id open in a
    second window. The cost is that a second window writing to that log is not
    noticed here; the next restore reads it as contested.
    """
    writer = state.board_writer
    if writer is None or session_id in state.board_logs:
        return
    directory = writer.directory(session_id)
    if directory is None:
        state.board_logs[session_id] = board_pane.LogState(
            directory="",
            recording=False,
            why_not="its session id is not one directory name, so it has no log",
        )
        return
    entry = board_pane.LogState(directory=str(directory))
    board = None if logged is None else logged.board
    unrecorded = (
        None
        if logged is None or logged.unrecorded is None
        else _why_unrecorded(state, session_id, logged.unrecorded)
    )
    match board:
        case None | boardsync.NoLog():
            if unrecorded is not None:
                LOG.warn("board", f"{session_id} is running unrecorded: {unrecorded}")
                state.board_logs[session_id] = dataclasses.replace(
                    entry, recording=False, why_not=unrecorded
                )
                return
            writer.adopt(session_id)
            state.board_logs[session_id] = entry
        case _Unreadable(reason=reason):
            LOG.warn("board", f"{session_id} is running unrecorded: {reason}")
            state.board_logs[session_id] = dataclasses.replace(
                entry, recording=False, why_not=f"its log could not be read ({reason})"
            )
        case boardlog.Board():
            assert logged is not None
            state.board_logs[session_id] = dataclasses.replace(
                entry,
                recording=False,
                awaiting=True,
                # Read by ``_settle_restore`` when the store has applied the
                # board: a reason here is what keeps the log from being adopted.
                why_not=unrecorded or "",
                newest=_newest(board),
                stops=tuple(stop.reason for stop in board.stopped),
            )
            state.bridge.emit(BoardRestored(session_id, board, logged.clock))
        case _:
            assert_never(board)


def _board_log_unopened(state: AppState, session_id: str, exc: Exception) -> None:
    """
    Say that a session the pool has taken runs with no board log, because
    opening one raised.

    The entry is what stops the rest: no fact of the session is handed to the
    writer, a board that was read and not handed to the store is not waited
    for, and a relaunch under the id does not read the log back against a store
    that never held it. The pane says why from the same entry.
    """
    reason = f"{type(exc).__name__}: {exc}"
    LOG.error(
        "board",
        f"{session_id} started and is running unrecorded: its board log could not be "
        f"opened ({reason})",
    )
    LOG.debug("board", traceback.format_exc())
    entry = state.board_logs.get(session_id) or board_pane.LogState(directory="")
    state.board_logs[session_id] = dataclasses.replace(
        entry,
        recording=False,
        awaiting=False,
        why_not=f"its log could not be opened ({reason})",
    )


# What a ``--task`` launch calls itself, and the one origin a template name no
# template has is run as solo for (``_launch``).
CLI_ORIGIN = "command-line task"

# What ``_start_launch`` refuses a spec whose cwd is not absolute with.
RELATIVE_CWD = (
    "{cwd!r} is not an absolute directory, and a session is never started in "
    "whatever directory pptmstr itself runs in"
)


def _launch(
    state: AppState,
    spec: LaunchSpec,
    draft: launcher.Draft | None = None,
    *,
    origin: str = "launch",
    resumed: tuple[str, resume_form.Draft] | None = None,
    restarted: str | None = None,
    press: tuple[str, int] | None = None,
) -> None:
    """
    Start a session. Safe from the UI thread; the pool is touched on the loop.

    ``press`` is a restart's session id and its place among that session's
    mode changes (``_restart_as``): the pool is handed it only if no later
    press has been made by then (``_start_launch``).

    The future is kept, and ``_reap_launches`` tells the launcher if no session
    started. ``draft`` is what the launcher modal was showing when it was pressed, so
    that it can be handed back; a relaunch, a fork and a task from the command line
    have none and name themselves in ``origin`` instead, which is the word the
    launcher's notice uses for a failure that is not about the text under it.
    ``resumed`` is the resume form's equivalent of ``draft``: the session and
    the form's draft, so a resume that starts nothing goes back to that form.
    A resume pressed in New Task carries New Task's ``draft`` like any launch
    from there, and goes back to New Task.

    **Every resume comes through here whatever surface pressed it**, and is
    treated alike: the session is announced under ``spec.task`` and sent
    ``spec.message`` when the spec has one, no brief is written for it
    (``_seed_brief``), and it passes each check a launch passes. A spec whose
    title is only a label is given the task the session's file recorded, where
    one did (``_recorded_title``).

    Takes the whole spec rather than loose arguments. ``relaunch`` and ``fork`` build
    one from an ``AgentRecord``, and row 9's defect was that they could build a
    partial one without the type system noticing -- a template dropped from a
    positional list started a team session solo. A field missing from a ``LaunchSpec``
    is a field the constructor names.

    A None ``template`` still means solo, defaulted here rather than at each call
    site because a record that is not a session root carries None and a caller that
    had to remember the fallback is a caller that can forget it.
    """
    pool = state.pool
    if pool is None:
        # Decided already, and reported the way every other outcome is so that this
        # function touches the launcher from no thread but the one that draws it.
        LOG.error("app", f"a {origin} in {spec.cwd} had no session pool to start in")
        decided: concurrent.futures.Future[LaunchOutcome] = concurrent.futures.Future()
        decided.set_result(LaunchRefused("there is no session pool to start it in"))
        state.launches.append(_InFlight(decided, draft, origin, resumed, restarted, press))
        return
    if not spec.model:
        # A record recalled from a file that names no model. The launch is worth
        # more than the field, and the log says which model it was given.
        spec = dataclasses.replace(spec, model=model_catalog.DEFAULT_MODEL)
        LOG.info("app", f"that {origin} named no model; started with {spec.model}")
    # An unknown name falls back to solo on the command line alone, where the
    # parser has already refused a name no template has (``_template_refusal``).
    # From a dialog or a card -- a resume, a relaunch, a fork of a session whose
    # template this run does not have -- it is refused with why, and the draft goes
    # back: a session never runs as a different team than it was shown as (the
    # templates record's R10).
    named = templates.by_name(spec.template) if spec.template else None
    if spec.template and named is None and origin != CLI_ORIGIN:
        missing = (
            f"this session ran as {spec.template!r}, which this run does not have; "
            "choose its team before launching it"
        )
        LOG.warn("app", f"a {origin} in {spec.cwd} was refused: {missing}")
        unrun: concurrent.futures.Future[LaunchOutcome] = concurrent.futures.Future()
        unrun.set_result(LaunchRefused(missing))
        state.launches.append(_InFlight(unrun, draft, origin, resumed, restarted, press))
        return
    shape = named or templates.SOLO

    state.launches.append(
        _InFlight(
            state.bridge.submit(_go(state, spec, shape, origin, press)),
            draft,
            origin,
            resumed,
            restarted,
            press,
        )
    )


async def _go(
    state: AppState,
    spec: LaunchSpec,
    shape: templates.WorkTemplate,
    origin: str,
    press: tuple[str, int] | None = None,
) -> LaunchOutcome:
    """
    Every way this ends without a session is a ``LaunchRefused``, an unexpected
    exception included: the caller reads a value, and an exception left on a
    future nobody is obliged to inspect is a launch that vanished.
    """
    try:
        return await _start_launch(state, spec, shape, origin, press)
    except Exception as exc:  # noqa: BLE001 - reported as the refusal it is
        reason = f"{type(exc).__name__}: {exc}"
        LOG.error("app", f"a {origin} in {spec.cwd} failed before it started: {reason}")
        # Beside the one line and not in it, as ``guarded`` does for a panel:
        # the reason is what the launcher shows the operator, and a bug on this
        # path is only locatable from the frames.
        LOG.debug("app", traceback.format_exc())
        return LaunchRefused(reason)


def _carried_transcript(state: AppState, spec: LaunchSpec) -> Transcript | None:
    """
    The transcript a restart's session continues, or None for a new one.

    Only a ``Restart``: a mode change ends a process the operator was reading
    and starts its successor on the same card, and a new transcript there
    blanks the card at the brake, the press it matters most for. The
    successor's announce points the record at the transcript it holds, so
    holding this one keeps the text. A resume with the operator's message
    (the resume form, New Task) is built with a new one as it always was.

    Read on the loop, where the pool is written, from whatever session the
    pool holds under the id: the run being replaced, or a successor already
    held behind it, which holds the same transcript.
    """
    pool = state.pool
    if not isinstance(spec.message, Restart) or spec.resume is None or pool is None:
        return None
    before = pool.session_for((spec.resume, None))
    return None if before is None else before.transcript


async def _start_launch(
    state: AppState,
    spec: LaunchSpec,
    shape: templates.WorkTemplate,
    origin: str,
    press: tuple[str, int] | None = None,
) -> LaunchOutcome:
    pool = state.pool
    # Every launch, resume, restart and request passes here, so this is where a
    # relative cwd -- ``LaunchSpec``'s default ".", or ``from_record``'s for a
    # record that names no directory -- is refused rather than resolved against
    # this process's directory. A restart carries its cwd verbatim
    # (``launcher.restart_spec``), so a relative one would start the session
    # wherever pptmstr happens to run, and record every absolute write as
    # unplaced (``model.relative_write``).
    if not os.path.isabs(spec.cwd):
        LOG.error("app", f"refused a {origin} with a relative directory {spec.cwd!r}")
        return LaunchRefused(RELATIVE_CWD.format(cwd=spec.cwd))
    # Whatever built the spec: ``Settings.launch_grants`` is what lets a launch arm
    # a grant, and this is the one place every launch passes. The file is asked,
    # on a worker, and not the copy read at start-up. First, so a refused spec
    # leaves no worktree and reads no CLI version behind it.
    if spec.grants and not await asyncio.to_thread(settings_mod.launch_grants_now):
        LOG.error("app", f"refused a {origin} with grants in {spec.cwd}: launch_grants is off")
        return LaunchRefused("grants are switched off: launch_grants in settings.json")
    if spec.containment is not None:
        # Read on a worker, awaited here. ``check_installed_cli`` spawns
        # ``claude --version`` and waits up to ten seconds for it, so the two
        # threads it must not run on are the frame loop -- I7, and the reason
        # ``ui/launcher`` scans sessions on a worker -- and this asyncio loop,
        # which hosts every live session, the gate's parked futures and the
        # watchdogs that report on them. ``driver`` places ``tag_session`` the
        # same way for the same reason.
        #
        # Only for a contained launch: an ordinary one neither pays for the
        # subprocess nor can be refused by it.
        #
        # No path is passed because nothing on this path sets
        # ``ClaudeAgentOptions.cli_path``, so the SDK resolves the binary by the
        # rule ``cli_version.resolve_cli_path`` reproduces. Setting that option
        # anywhere in this launch means passing the same path here, or the
        # version read describes a binary the session will not spawn.
        refusal = _containment_refusal(await asyncio.to_thread(cli_version.check_installed_cli))
        if refusal is not None:
            LOG.error("app", f"refused a contained launch in {spec.cwd}: {refusal}")
            return LaunchRefused(refusal)
        # The one trust decision (``region.untrusted_reach``), asked again here of
        # the string the session is about to be started with, on a worker since it
        # walks the directory, and after the await above rather than before it. New
        # Task read it when the screen was drawn, and the version read can take
        # seconds: a directory whose trust was removed, that now leads elsewhere,
        # or that now holds a repository starts nothing. New Task runs such a draft
        # one rung down because the operator is looking at it, and nobody is
        # looking at this. A worktree or clone the launch makes below is not made
        # yet, so it is not walked (``fresh``).
        #
        # Every launch passes here, a resume, a restart and an agent's request
        # among them, so each is held to the decision New Task's screen shows.
        #
        # Not the last word, and not the guarantee. The pool may queue this
        # session at its cap or hold it behind a run that is still ending, for
        # as long as other sessions live, so ``AgentSession.run`` asks again
        # immediately before it spawns and that is the check a start cannot get
        # past (``driver.UntrustedRegion``, which also says what remains across
        # the process boundary). This one is kept for what it alone can do:
        # refuse before a session exists, so the operator gets the draft back in
        # the launcher and not a failed row with a brief seeded for it.
        reach = await asyncio.to_thread(
            launcher.read_trust, spec.policy, spec.cwd, spec.worktree is not None
        )
        if reach is not None:
            said = region.untrusted_said(spec.policy, reach)
            LOG.error("app", f"refused a contained launch in {spec.cwd}: {said}")
            return LaunchRefused(said)
    # The worktree ``spec.cwd`` names, made before the session exists: the
    # session, its brief and its announce all read the cwd before any process
    # does. After the containment checks, so a launch they refuse makes nothing.
    # On a worker for the reason the version read is: ``git worktree add`` checks
    # out every file and runs the operator's hooks.
    #
    # A refusal holds the launch with git's reason and the draft goes back; the
    # session is never started anywhere else instead.
    #
    # A request's worktree is made from a checkout nobody typed, so its git runs
    # none of the programs that checkout configures (``_make_requested``).
    # Chosen by the spec and never by ``origin``, which is a log label.
    if spec.worktree is not None:
        if state.fake:
            return LaunchRefused("--fake makes no worktrees; clear the branch to launch")
        if spec.from_request:
            made = await asyncio.to_thread(_make_requested, spec.worktree)
        elif isinstance(spec.worktree, NewClone):
            # A clone's source is pptmstr's own location and is only ever planned for
            # a request (``_plan_requested``); a launch that is not one makes none.
            return LaunchRefused("a separate clone is made only for a requested session")
        else:
            made = await asyncio.to_thread(launcher.make_worktree, spec.worktree)
        match made:
            case None:
                LOG.info("app", f"worktree at {spec.cwd} on {spec.worktree.branch} is ready")
            case launcher.WorktreeRefused(reason=reason):
                LOG.error("app", f"refused a launch into a worktree at {spec.cwd}: {reason}")
                return LaunchRefused(reason)
            case launcher.UncommittedFound(reason=reason):
                LOG.warn("app", f"held a launch into a worktree at {spec.cwd}: {reason}")
                return LaunchHeldOnChanges(reason)
            case _:
                assert_never(made)
    # The grants New Task showed, read again against the directory the
    # session starts in now that it exists, worktree included: one that is
    # now refused, or now runs another program than the one shown, starts
    # nothing, and the draft goes back. Only a contained session is offered
    # a granted run, so grants on any other launch are refused outright.
    writable: commandrun.SessionWritable | None = None
    if spec.grants:
        if spec.containment is None:
            return LaunchRefused("grants were given to a launch that is not contained")
        writable = await asyncio.to_thread(launcher.launch_writable, spec.cwd)
        regranted = await asyncio.to_thread(launcher.regrant_refusal, spec.grants, writable)
        if regranted is not None:
            LOG.error("app", f"refused a launch with grants in {spec.cwd}: {regranted}")
            return LaunchRefused(regranted)
    # Before the session exists, because it is constructed with what the log
    # says: the addresses its earlier agents answered to. Read on a worker for
    # the reason the version is.
    #
    # Only for a resume, and only for an id this process has no entry for --
    # ``_open_board_log`` says why a known one is not read back. A session
    # that is not resuming reads no log at all.
    logged: _Logged | None = None
    stops: sessionfile.StopTable | None = None
    if spec.resume is not None:
        # The stops its earlier runs recorded, every time and whatever this
        # process holds of the session: a resume built without them treats
        # every earlier agent as stopped (``AgentSession``). A stop is appended
        # before ``stop_subagents`` returns, so a restart reads its own.
        stops = await asyncio.to_thread(sessionfile.read_stops, spec.resume)
        writer = state.board_writer
        if writer is not None and spec.resume not in state.board_logs:
            logged = await asyncio.to_thread(_read_log, writer, spec.resume)
            if isinstance(logged.board, boardlog.Board):
                state.restored_addresses[spec.resume] = _addresses_of(logged.board, spec.resume)
        # Its commands too, and here for the same reason: before the pool
        # has the session, so what its files hold is on the queue ahead of
        # anything its run asks.
        if state.command_files is not None:
            await asyncio.to_thread(_restore_commands, state, spec.resume)
    addresses = _carried_addresses(state, spec.resume)
    # Read before the session exists and so before this run's own record of
    # itself (``_note_started``) replaces what the file says about the last.
    recorded = await _recorded(state, spec)
    titled = _recorded_title(spec, recorded)
    last_ran = _last_ran(recorded)
    session = AgentSession(
        state.bridge,
        titled.task,
        model=spec.model,
        cwd=spec.cwd,
        # Travels with cwd: the pair is what a write is placed against, and a
        # launch that carried one without the other would measure the session
        # in units nothing else agrees with.
        session_base=spec.session_base,
        containment=spec.containment,
        brief=spec.brief,
        template=shape,
        # The launch's own number when it named one, the operator's setting
        # otherwise. Tested against `is None` and never for truth: `0` is a
        # session that may not spawn at all, and `or` would quietly replace that
        # deliberate answer with the setting it was chosen instead of.
        subagent_cap=(
            state.settings.subagent_cap if spec.subagent_cap is None else spec.subagent_cap
        ),
        # From the operator's settings rather than the spec: which MCP servers
        # exist is a property of the machine they are sitting at, not of the piece
        # of work they just typed.
        connectors=state.settings.admitted_connectors,
        # Travels with containment, as it does on the spec: at the top rung the
        # policy releases ``Bash`` from the gate and the containment is the only
        # thing bounding what a released ``Bash`` reaches, so a session given one
        # without the other is half an arrangement nobody chose.
        #
        # The last point the spec is read for the rung, too: from here the session
        # owns its policy and the live value is the only one a display may use.
        # Rendering the spec would keep showing the rung the operator asked for at
        # launch after the session had left it.
        policy=spec.policy,
        resume=spec.resume,
        stops=stops,
        restored_addresses=addresses,
        message=spec.message,
        task_is_label=titled.task_is_label,
        last_ran=last_ran,
        tools_recorded=recorded_tools(recorded),
        # None sends no ``--effort``: the model's own default.
        effort=spec.effort,
        # The tuple ``GrantsArmed`` below puts in the store: the session's
        # bus offers ``run_granted`` with these, and the store runs only these.
        grants=spec.grants,
        # What ``send_to_peer`` tells the agent of where a message is kept:
        # the window's channel writer, or None where nothing records a link.
        link_log=state.channel_writer,
        transcript=_carried_transcript(state, spec),
    )
    # The links New Task asked for, built now that the session has its id
    # and before anything is written for it: a shell refusal here -- New Task
    # checked the same before the press -- starts nothing and the draft goes
    # back with its rows, as every refusal above does.
    linking: list[tuple[ChannelLinked, str]] = []
    for asked in spec.links:
        built = _link_intent(
            state, asked.name, frozenset({session.session_id, asked.peer}), asked.charter
        )
        if isinstance(built, channel_log.Refused):
            return LaunchRefused(f"#{asked.name} could not be linked: {built.reason}")
        linking.append((built, asked.peer))
    # The grants a new session is launched with, kept for its resumes to
    # show again (``grantfile``; O1, "They need a re-review"): kept, never
    # armed from. Only a new launch writes them, so every resume reviews
    # what was typed at launch. Ahead of the pool's answer for
    # ``_seed_brief``'s reason, and on a worker because it is IO; a file
    # that cannot be written costs the resumes their review, and the
    # session still runs with the grants it was shown. Each is kept as
    # ``grantfile.entry_of`` keeps it: a built-in preset by its key, since
    # its display line does not parse back, and anything else as its line.
    if spec.grants and spec.resume is None and not state.fake:
        entries = tuple(grantfile.entry_of(each.template) for each in spec.grants)
        kept = await asyncio.to_thread(grantfile.write, session.session_id, entries)
        if isinstance(kept, grantfile.Unwritten):
            LOG.warn(
                "app",
                f"the grants of {session.session_id} were not kept for its resumes: "
                f"{kept.reason}",
            )
    # Ahead of the pool's answer, so a launch the pool then refuses leaves the
    # directory this wrote behind it, under a session id nothing ran as. The
    # order is fixed from the other side: ``submit`` announces, and the announce
    # carries the path. The refusal is not asked for first because ``submit`` is
    # the only thing that says whether the pool takes a session, and a second
    # question put ahead of it would be the same fact with two readers to keep
    # in step. The window is a contained launch whose version read was still
    # out when the application began to quit.
    _seed_brief(session, shape, scratch=state.fake)
    # Before the pool has it: ``submit`` announces, the announce is applied
    # on the draw thread, and a change derived from it for a session the
    # writer has not been told of is dropped. Admitting creates nothing, so
    # a launch the pool then refuses leaves no file.
    if not state.fake:
        state.fleet_writer.admit(session.session_id)
    # What the store is not told of a run -- the text it was opened with,
    # its gate, whether it is contained, its cap -- is said when the run
    # has reached the CLI and not here. The pool may discard this session
    # before it starts, and ``AgentSession.run`` may refuse it; a file that
    # already held this launch's message would have the resume form offer a
    # message nobody was sent, under a gate nothing ran with.
    session.on_started = lambda: _note_started(state, titled, session)
    # How this session's own requests for a session are started
    # (``bus.request_session``): through here, as every launch is -- except
    # for a session a request started. Requests are one deep, so every
    # requested session is one approve from a session the operator started:
    # the gate refuses its requests before they park, in their own words, and
    # it has no callback for one to reach.
    if spec.from_request:
        session.request_refusal = launchrequest.FROM_A_REQUESTED_SESSION
    else:
        session.launch_requested = functools.partial(_launch_from_request, state)
        session.plan_requested = functools.partial(_plan_requested, state)
        # What resolves such a request as it parks, for its row (S11).
        session.measure_request = functools.partial(
            _measure_request,
            state,
            requester=session.session_id,
            live=functools.partial(_requester_now, session),
        )
    # A restart a later mode change has replaced stops here, and the check and
    # the submit are one step under ``restart_lock`` with no await between:
    # ``submit`` retires whatever is under the id, so a stale restart handed
    # to it would end the run the operator's later press started (``_restart_as``).
    with state.restart_lock:
        if press is not None and state.restart_counts.get(press[0]) != press[1]:
            LOG.info("app", f"{press[0]}: a restart under {spec.policy.value} was superseded")
            return _Superseded(
                f"the restart under {spec.policy.value} was called off: "
                "a later mode change superseded it"
            )
        taken = pool is not None and pool.submit(session)
    if not taken:
        # The version read above is awaited, so a launch pressed before the
        # window closed can arrive here after the pool has begun shutting down.
        LOG.warn("app", f"that {origin} in {spec.cwd} started nothing: the pool is shut")
        return LaunchRefused("the application is shutting down, so no session was started")
    state.ran[session.session_id] = session
    # A resume with no grants leaves no earlier run's directories behind.
    if writable is None:
        state.session_writable.pop(session.session_id, None)
    else:
        state.session_writable[session.session_id] = writable
    # Nothing may be awaited between the pool's answer and this call.
    #
    # Caught here and not left to ``_go``: the pool has taken the session, so
    # an exception from this point is not a launch that started nothing, and
    # ``_go`` would hand the launcher a refusal for a session that is running.
    try:
        _open_board_log(state, session.session_id, logged)
    except Exception as exc:  # noqa: BLE001 - the session runs; say its board is unrecorded
        _board_log_unopened(state, session.session_id, exc)
    # The grants, first behind the announce: the root's ``AgentSpawned``
    # builds the record they are armed on, so armed any earlier they would
    # arm nothing, and ahead of ``SessionSettled`` so a session woken by
    # mail waiting for it already has them. Link mail goes between the two
    # (``_emit_launch``).
    ahead: tuple[Intent, ...] = (
        (GrantsArmed(session.session_id, spec.grants, time.time()),) if spec.grants else ()
    )
    # ``SessionSettled``, straight behind the restore on the same queue, and
    # so applied after it: peer mail already waiting wakes the session only
    # once its board is in the store. Emitted whether or not a board was
    # restored or is recorded: link mail is kept in the links' own logs,
    # never in a board log.
    #
    # And behind the session's own announce. A session the pool holds
    # behind a run still ending under its id is not announced yet, and the
    # root in the store is that run's: settled now, it would be woken
    # through the held session, which has no client, or found ended and
    # owed nothing. So it is settled when the pool announces it, which is
    # after that run's end and after the restore emitted above.
    #
    # The links New Task was pressed with, straight behind it and in
    # row order: after the announce, so the new root is in the store when
    # each is applied, and before the run's first line, which ``submit``
    # left to a task that has not run yet -- so before any tool call of the
    # session's reaches the store (the start-linked record's R4). Noted
    # before they are queued, so a refusal is said as a launch's.
    for linked, peer in linking:
        state.launch_links[linked.channel_id] = (session.session_id, peer)
    behind: tuple[Intent, ...] = (
        SessionSettled(session.session_id),
        *(linked for linked, _ in linking),
    )
    announced = functools.partial(_emit_launch, state, session.session_id, ahead, behind)
    if session.announced:
        announced()
    else:
        session.on_announced = announced
        # A held session the pool drops -- its row closed again, or resumed
        # again -- is never announced, and its links are said not made.
        if linking:
            session.on_discarded = functools.partial(
                _discard_links, state, tuple(linked for linked, _ in linking)
            )
    # Behind the pool's answer, so that the log says a launch happened only for
    # one the pool took: a refusal by the version check, by the pool, or by an
    # exception out of either has returned or raised above this line. Which of
    # the two words it is is worth one: a resumed session runs under an id that
    # already has a transcript, so "launched" alone would leave the log unable
    # to explain why a node appeared with history behind it.
    opening = "resumed" if spec.resume else "launched"
    LOG.info("app", f"{opening} in {spec.cwd} as {shape.name}: {titled.task[:60]}")
    return LaunchStarted(session.session_id)


# What a session started from a request calls itself in the log
# (``_launch_from_request``). A label only: what tells ``_start_launch`` the
# launch came from a request is ``LaunchSpec.from_request``.
REQUEST_ORIGIN = "requested session"


_A = TypeVar("_A")
_T = TypeVar("_T")


def _untrusted(work: Callable[[_A], _T], argument: _A) -> _T:
    """
    ``work(argument)`` with every git child it starts inside
    ``worktree.untrusted``: no hook, fsmonitor or filter the checkout configures
    runs. **Blocking**; for the worker ``asyncio.to_thread`` gives it, so the
    setting ends with that worker's copy of the context.

    For a request's git, at park and on approve: the checkout is the
    requester's, which a contained session can write, and nobody typed it
    (the ``worktree`` module docstring).
    """
    with worktree.untrusted():
        return work(argument)


# What a requester is told when its checkout needed a filter to be made from.
REQUEST_NEEDS_FILTER = (
    "your checkout needs a filter driver (git-lfs is one) to check out its files or to "
    "read their status, and request_session runs no program a requester's checkout "
    "configures, so nothing was launched; the operator can start this session from "
    "New Task"
)


def _limit_hold() -> RequestHeld | None:
    """
    The hold for a host where the process limit untrusted git runs under could not be
    confirmed (``worktree.limit_unconfirmed``), or None. **Blocking**: the probe, until
    it answers yes once in this process. Asked before a park's first git, since every
    read at park relies on the limit, and so that the row says why no git ran: a read
    that was never made comes back as ``worktree.Unclassified``, which the row would
    word as a directory git does not place.
    """
    why = worktree.limit_unconfirmed()
    if why is None:
        return None
    return RequestHeld(
        worktree.limit_refusal(why),
        HoldKind.UNAVAILABLE,
        ByHand(_FROM_NEW_TASK),
        line="no git was run: the process limit a request's git needs could not be "
        f"confirmed ({why})",
    )


def _hooks_hold() -> RequestHeld | None:
    """
    The hold for a request whose plan is a new worktree or a clone, where
    ``worktree.hooks_unconfirmed`` has not confirmed that the child the press makes it
    with runs no hook a repository's configuration defines, or None. That child is one
    of the two ``untrusted`` starts without the limit (``worktree add --no-checkout``,
    ``clone --no-checkout``), so the press would refuse it (``worktree.hooks_refusal``),
    and the row says so before the operator presses anything. **Blocking**: ``git
    --version`` once a pass is kept, and the probe until then.

    Asked at park only once every hold that reads the checkout has answered, just
    before a plan is kept (``_measure_request``). Those reads run behind the limit
    (``_limit_hold``) and so start nothing a configuration names, whatever this answer
    is; asked after them, each of their holds keeps its own reason and its own way
    forward on a git whose probe refuses, where this hold's New Task would lift no
    refusal and make no clone. A session in place makes neither child, so is not asked.
    """
    why = worktree.hooks_unconfirmed()
    if why is None:
        return None
    return RequestHeld(
        worktree.hooks_refusal(why),
        HoldKind.UNAVAILABLE,
        ByHand(_FROM_NEW_TASK),
        line=f"no worktree or clone is made for a request on this git: {why}",
    )


def _left_registered(plan: NewWorktree, *, ended: str = "failed", left: str = "as they are") -> str:
    """
    What a request's checkout that ``ended`` after git had registered its worktree
    left on disk, and how, for the operator to remove (``Untrusted.unfilled``). Pure.
    """
    return (
        f"git had registered the worktree at {plan.path}, on the new branch {plan.branch!r}, "
        f"before its checkout {ended}, and both were left {left} for the operator to remove"
    )


def _exit_said(code: int | None) -> str:
    """
    A git child's exit as a refusal says it: None is no exit status at all.
    """
    return "no exit status" if code is None else f"exit {code}"


def _make_requested(
    plan: NewWorktree | NewClone,
) -> launcher.WorktreeRefused | launcher.UncommittedFound | None:
    """
    ``launcher.make_worktree`` for a request, inside ``worktree.untrusted``, with
    every refusal worded for the requester. **Blocking**, for ``_start_launch``'s
    worker, as ``_untrusted`` is. A ``NewClone`` is made by ``_make_clone_requested``
    instead, which asks its own refusal first.

    ``make_worktree``'s own reasons are New Task's: they speak of the modal, of
    pressing launch again, and of setting the directory, none of which a
    requester has. Each is chosen here by the fields ``make_worktree`` sets, not
    by its sentences, so this is the one place the request path's words live:

    - a filter was needed (``Untrusted.needed_filter``): refused, whatever the
      outcome, since ``untrusted`` runs none and nothing is retried without it. A
      filter ``status`` needed is met before anything is made (``UncommittedFound``).
      One the checkout needed is met after git has registered the worktree
      (``worktree.create``); the worktree and its branch are left as they are (the
      record's D8), and the refusal names them for the operator to remove;
    - the checkout failed, or was stopped, for any other reason after git had
      registered the worktree (``Untrusted.unfilled``): refused, saying it was the
      checkout, in git's words, and naming what was left, as for a filter;
    - ``HEAD`` moved since the park: refused, and the requester may ask again;
    - uncommitted changes to tracked files: held, as New Task is, but a request
      has no press that accepts them, so the requester is told to commit or stash
      and ask again. Every reason names ``plan.run_in``, the checkout the worktree
      is made from, which is the ``repo`` a request named and not its own directory;
    - ``status`` unreadable for any other reason: refused, with git's words;
    - the path or the branch in use: refused, naming only the request's own branch
      and path and claiming nothing of when it was taken (the park asks the same
      question, ``_park_holds``, so a request that parked was not held for it then,
      but a path or a branch another launch took since reads the same way);
    - any other refusal: git's failure as ``make_worktree`` words it, which
      offers nothing to press.
    """
    if isinstance(plan, NewClone):
        return _make_clone_requested(plan)
    with worktree.untrusted() as met:
        made = launcher.make_worktree(plan)
    if made is None:
        return None
    left = met.unfilled
    if met.needed_filter:
        if left is not None:
            return launcher.WorktreeRefused(f"{REQUEST_NEEDS_FILTER}; {_left_registered(plan)}")
        return launcher.WorktreeRefused(REQUEST_NEEDS_FILTER)
    nothing = "so nothing was launched"
    match left:
        case worktree.AddFailedWorktreeLeft(returncode=code, detail=detail):
            return launcher.WorktreeRefused(
                f"the checkout of the new worktree failed ({_exit_said(code)}): {detail}; "
                f"{_left_registered(plan)}, {nothing}"
            )
        case worktree.AddTimedOut(seconds=seconds):
            return launcher.WorktreeRefused(
                f"the checkout of the new worktree was stopped after {seconds:g}s; "
                + _left_registered(
                    plan, ended="was stopped", left="as they are, in a state not known,"
                )
                + f", {nothing}"
            )
        case None:
            pass
    match made:
        case launcher.WorktreeRefused(moved_to=moved_to, in_use=in_use):
            if moved_to is not None:
                return launcher.WorktreeRefused(
                    f"the HEAD of {plan.run_in} moved after the request parked: it is no longer "
                    f"{plan.base[:12]}, the commit the operator approved (now: {moved_to}), "
                    f"{nothing}; ask again if the session is still wanted"
                )
            if in_use:
                return launcher.WorktreeRefused(
                    f"the branch {plan.branch!r} or the path {plan.path} is in use now, "
                    f"{nothing}; ask again with another branch"
                )
            return made
        case launcher.UncommittedFound(unread=unread):
            if unread is not None:
                return launcher.WorktreeRefused(
                    f"whether {plan.run_in} has uncommitted changes could not be read "
                    f"({unread}), {nothing}; ask again once git can read it"
                )
            return launcher.UncommittedFound(
                f"{plan.run_in}, the checkout the worktree is made from, has changes to "
                f"tracked files that are not committed, and a request is never launched "
                f"past them, {nothing}; commit or stash them and ask again"
            )
        case _:
            assert_never(made)


def _make_clone_requested(plan: NewClone) -> launcher.WorktreeRefused | None:
    """
    Make the separate clone ``plan`` asks for and return None, or why none was
    made, in the requester's words. **Blocking**, for ``_start_launch``'s worker.

    First ``_clone_refusal``: the source is cloned only while it is still pptmstr's
    own repository as pptmstr locates it, whatever the plan says. Then
    ``worktree.clone_checkout``, inside ``worktree.untrusted``: no hook, fsmonitor or
    filter runs, and a filter that was needed refuses the launch
    (``REQUEST_NEEDS_FILTER``), as it does for a worktree, naming the clone it was
    needed in, which is left. A branch or path taken since the park, and a clone that
    failed or was left half made, each refuse and say which; nothing here retries or
    removes anything.
    """
    refusal = _clone_refusal(plan)
    if refusal is not None:
        return launcher.WorktreeRefused(refusal)
    with worktree.untrusted() as met:
        made = worktree.clone_checkout(plan.source, plan.branch, plan.base, plan.path)
    if isinstance(made, worktree.Cloned):
        return None
    nothing = "so nothing was launched"
    if met.needed_filter:
        if isinstance(made, worktree.CloneLeft):
            return launcher.WorktreeRefused(
                f"{REQUEST_NEEDS_FILTER}; the clone of {plan.source} had been made at "
                f"{plan.path} before the checkout of the branch {plan.branch!r} in it "
                "failed, and it was left as it is for the operator to remove"
            )
        return launcher.WorktreeRefused(REQUEST_NEEDS_FILTER)
    match made:
        case worktree.CloneFailed(returncode=code, detail=detail, left=left):
            kept = f"; something is at {plan.path} and was not removed" if left else ""
            return launcher.WorktreeRefused(
                f"git could not clone {plan.source} to {plan.path} ({_exit_said(code)}): "
                f"{detail}{kept}, {nothing}"
            )
        case worktree.CloneLeft(returncode=code, detail=detail):
            return launcher.WorktreeRefused(
                f"the clone of {plan.source} was made at {plan.path} but putting the branch "
                f"{plan.branch!r} at {plan.base[:12]} in it failed ({_exit_said(code)}): "
                f"{detail}; the clone was left as it is for the operator to remove, {nothing}"
            )
        case _:
            # preflight's: the branch or path is taken now, or git could not answer.
            reason = launcher.worktree_refusal(made, plan.branch, plan.path)
            in_use = isinstance(made, launcher.IN_USE)
            if in_use:
                return launcher.WorktreeRefused(
                    f"the branch {plan.branch!r} or the path {plan.path} is in use now, "
                    f"{nothing}; ask again with another branch",
                    in_use=True,
                )
            return launcher.WorktreeRefused(f"{reason}, {nothing}")


def _project_reading(plan: NewWorktree) -> str | ProjectRules:
    """
    Why the worktree ``plan`` places must not be launched for the project
    settings its base commit holds (``launchrequest.project_hold``), or, when
    nothing holds it, the permission rules those settings carry
    (``project_rules``). **Blocking**: one ``git ls-tree`` of the base, and one
    ``git cat-file`` for each settings file it lists, in ``plan.run_in``; each
    file is read once and both questions are asked of the same bytes. For a
    worker inside ``worktree.untrusted``.
    """
    listed = worktree.tree_entries(plan.run_in, plan.base, launchrequest.PROJECT_PATHS)
    if isinstance(listed, worktree.GitFailed):
        return (
            f"the project settings of {plan.run_in}, the checkout the worktree is made "
            f"from, could not be read: {listed.detail}"
        )
    by_path = {entry.path: entry for entry in listed}
    kept: dict[str, bytes | None] = {}

    def read(path: str) -> bytes | None:
        if path not in kept:
            content = worktree.blob_bytes(plan.run_in, by_path[path].oid)
            kept[path] = None if isinstance(content, worktree.GitFailed) else content
        return kept[path]

    held = launchrequest.project_hold(
        plan.run_in, plan.base, [(e.path, e.mode, e.size) for e in listed], read
    )
    if held is not None:
        return held
    return project_rules(
        [(path, read(path)) for path in launchrequest.SETTINGS_FILES if path in by_path]
    )


# How many names a branch is tried under, ``<branch>-2`` onward, for the one the row
# offers when the branch or its path is taken.
_FREE_BRANCH_TRIES = 8


def _next_free_branch(read: launcher.CheckoutRead, branch: str) -> str | None:
    """
    The first of ``<branch>-2``, ``<branch>-3``... that a worktree can be made on
    now, or None: planned from ``read`` (``launcher.plan_worktree``, so the path is
    ``worktree.place``'s and the worktrees git has registered are the park's) and
    pre-flighted (``worktree.preflight``, which sees a branch that exists with no
    worktree). **Blocking**, so for a worker inside ``worktree.untrusted``.
    """
    unfinished = launcher.UNFINISHED.snapshot()
    for number in range(2, _FREE_BRANCH_TRIES + 2):
        candidate = f"{branch}-{number}"
        plan = launcher.plan_worktree(read, candidate, unfinished)
        if not isinstance(plan, NewWorktree):
            continue
        placement = worktree.Placement(
            run_in=plan.run_in, main_root=plan.main_root, branch=plan.branch, path=plan.path
        )
        outcome = worktree.preflight(placement, plan.base)
        if isinstance(outcome, worktree.Cleared):
            return candidate
        if not isinstance(outcome, launcher.IN_USE):
            return None
    return None


def _in_use_hold(reason: str, line: str, read: launcher.CheckoutRead, branch: str) -> RequestHeld:
    """
    The hold for a branch or a placed path that is taken: ``reason`` and the one
    ``line`` beside the button, and the remedy of asking for the next free name
    (``_next_free_branch``), or, when none is free, only that the requester asks
    again. **Blocking**, so for a worker inside ``worktree.untrusted``.
    """
    free = _next_free_branch(read, branch)
    remedy = (
        Edit(f"use branch {free}", (("branch", free),))
        if free is not None
        else ByHand("ask again with another branch name: none of the next few is free")
    )
    return RequestHeld(reason, HoldKind.IN_USE, remedy, line=line)


def _held_by_plan(held: tuple[launcher.CheckoutRead, str, launcher.WorktreeHeld]) -> RequestHeld:
    """
    ``launcher.plan_worktree``'s hold as a request's: its words once
    (``_no_worktree``), its kind, and for a worktree already at the path or on the
    branch the remedy of the next free branch. **Blocking** for that, so for a
    worker inside ``worktree.untrusted``.
    """
    read, branch, plan = held
    reason = _no_worktree(plan)
    if plan.kind is HoldKind.IN_USE:
        return _in_use_hold(
            reason, f"a worktree is already at the path or on the branch {branch!r}", read, branch
        )
    return RequestHeld(reason, plan.kind)


def _park_holds(parked: tuple[launcher.CheckoutRead, NewWorktree]) -> RequestHeld | None:
    """
    The two questions ``launcher.make_worktree`` asks after the press, asked at
    park so the row can show them with a way forward: whether the branch and path
    are free (``worktree.preflight``), and, for a base that is the checkout's
    ``HEAD``, whether the checkout has uncommitted changes to tracked files that the
    worktree will not have (``worktree.uncommitted``). **Blocking**, so for a
    worker; it opens its own ``worktree.untrusted`` block, since a filter the
    checkout needs (``Untrusted.needed_filter``) is a hold of its own.

    ``status`` runs under ``untrusted``, whose child can start no process, so it
    cannot run a program the checkout names whatever its configuration says when
    ``status`` reads it, and this is before the operator has seen the row; a checkout
    that needs a filter the listing found fails and is held
    (``REQUEST_NEEDS_FILTER``). A named base asks neither
    ``HEAD`` nor ``status``: it is an object pinned at park. The release asks both
    again (``_make_requested``), since either can change while the call is parked.

    The remedies are edits of the call: the next free branch for a taken name, and
    for uncommitted changes a ``base`` naming the commit the checkout holds, which
    is the worktree made without them, as New Task's accepted press makes it.
    """
    read, plan = parked
    placement = worktree.Placement(
        run_in=plan.run_in, main_root=plan.main_root, branch=plan.branch, path=plan.path
    )
    with worktree.untrusted() as met:
        outcome = worktree.preflight(placement, plan.base)
        dirty: bool | worktree.GitFailed = False
        if isinstance(outcome, worktree.Cleared) and plan.base_ref is None:
            dirty = worktree.uncommitted(plan.run_in)
        in_use = (
            _in_use_hold(
                launcher.worktree_refusal(outcome, plan.branch, plan.path) or "",
                _in_use_line(outcome, plan),
                read,
                plan.branch,
            )
            if isinstance(outcome, launcher.IN_USE)
            else None
        )
    if met.needed_filter:
        return RequestHeld(
            REQUEST_NEEDS_FILTER,
            HoldKind.PROJECT,
            ByHand(_FROM_NEW_TASK),
            line="the checkout needs a filter driver, and a request runs none",
        )
    if in_use is not None:
        return in_use
    if not isinstance(outcome, worktree.Cleared):
        reason = launcher.worktree_refusal(outcome, plan.branch, plan.path) or ""
        if isinstance(outcome, worktree.GitFailed):
            return RequestHeld(reason, HoldKind.UNREAD, ReadAgain(), line=reason)
        if isinstance(outcome, worktree.BaseNotACommit):
            return RequestHeld(reason, HoldKind.BASE)
        return RequestHeld(reason, HoldKind.REFUSED)
    if isinstance(dirty, worktree.GitFailed):
        return RequestHeld(
            f"whether {plan.run_in} has uncommitted changes could not be read "
            f"({dirty.detail}), so no worktree was planned",
            HoldKind.UNREAD,
            ReadAgain(),
            line=f"git could not say whether {plan.run_in} has uncommitted changes",
        )
    if dirty:
        return _uncommitted_hold(read, plan)
    return None


def _in_use_line(outcome: worktree.CreateOutcome, plan: NewWorktree) -> str:
    """The short form beside the button of why a branch or a path is taken."""
    match outcome:
        case worktree.BranchExists():
            return f"the branch {plan.branch!r} already exists"
        case worktree.PathExists() | worktree.PathRegistered():
            return f"the path {plan.path} is taken"
        case _:
            return f"another worktree's transcript directory would be shared with {plan.path}"


def _branch_ref(branch: str) -> str:
    """
    ``branch`` as the full name of the branch, for a remedy that fills ``base`` with it.
    A bare ``main`` is resolved by ``git rev-parse`` as ``refs/main``, then
    ``refs/tags/main``, and only then ``refs/heads/main``, so a tag of that name, which
    the requester can make, would be the base the operator approves in place of the
    branch the remedy names.
    """
    return branch if branch.startswith("refs/") else f"refs/heads/{branch}"


def _uncommitted_hold(read: launcher.CheckoutRead, plan: NewWorktree) -> RequestHeld:
    """
    The hold for a checkout with uncommitted changes to tracked files, whose remedy
    is to name as ``base`` the branch it has checked out, or its commit when it is on
    none: the worktree is then made from that commit in the main repository, with
    the changes left behind, which is what New Task's second press accepts.
    """
    held = next((e.branch for e in _entries(read) if e.path == plan.run_in), None)
    named = _branch_ref(held) if held is not None else plan.base
    shown = held.removeprefix("refs/heads/") if held is not None else plan.base[:12]
    return RequestHeld(
        f"{plan.run_in}, the checkout the worktree is made from, has changes to tracked "
        "files that are not committed, and the worktree will not have them",
        HoldKind.UNCOMMITTED,
        Edit(f"leave them behind: base {shown}", (("base", named),)),
        line=f"{plan.run_in} has uncommitted changes the worktree will not have",
    )


def _project_hold(plan: NewWorktree) -> str | None:
    """``_project_reading``'s hold, or None when nothing holds the launch."""
    reading = _project_reading(plan)
    return reading if isinstance(reading, str) else None


def project_rules(files: Sequence[tuple[str, bytes | None]]) -> ProjectRules:
    """
    The ask and deny rules of each settings file, as ``(path, bytes)`` that
    ``launchrequest.project_hold`` has already admitted (``ProjectRules``).
    ``allow`` is not read: under ``dontAsk`` nothing an allow rule admits gets
    past pptmstr's own gate.

    **Only ever asked of what ``project_hold`` admitted**, and it holds every
    file that could not be read as rules -- unreadable bytes, a file that is
    not a JSON object, a ``permissions`` key but ``allow``, ``ask`` and
    ``deny``, a rule list holding anything but strings -- so there is nothing
    unread for the row to say. ``_project_reading`` asks both of the same
    bytes. Handed a file the hold would refuse, this raises ``ValueError``
    rather than reading it in part, since a file read in part understates what
    the row says the CLI denies; a raise while a request parks is a hold
    (``AgentSession`` reads a failed ``measure_request`` as one). Pure.
    """
    ask: list[tuple[str, str]] = []
    deny: list[tuple[str, str]] = []
    for path, raw in files:
        held = "it could not be read" if raw is None else launchrequest.settings_key_hold(raw)
        if held is not None or raw is None:
            raise ValueError(f"{path} is not settings project_hold admits: {held}")
        permissions = json.loads(raw.decode("utf-8")).get("permissions", {})
        ask.extend((path, rule) for rule in permissions.get("ask", []))
        deny.extend((path, rule) for rule in permissions.get("deny", []))
    return ProjectRules(ask=tuple(ask), deny=tuple(deny))


def _requester_now(session: AgentSession, node: NodeId) -> launchrequest.Requester:
    """
    The requester as ``bus.request_session`` builds it at release, read live
    from ``session`` for the park's ``node``: what ``_measure_request`` holds
    the handler's own refusals to.
    """
    return launchrequest.Requester(
        node=node,
        policy=session.policy,
        contained=session.contained,
        cwd=session.cwd,
        subagent_cap=session.subagent_cap,
    )


async def _measure_request(
    state: AppState,
    request_id: str,
    cwd: str | None,
    args: Mapping[str, Any],
    node: NodeId | None = None,
    *,
    requester: str | None = None,
    live: Callable[[NodeId], launchrequest.Requester] | None = None,
) -> RequestResolution:
    """
    What a parked ``request_session`` resolves to, for its row:
    ``AgentSession.measure_request`` for every session ``_start_launch``
    builds, awaited as the call parks (S11 of
    planning/2026-11-24-a-lead-proposes-a-session.md).

    **Every refusal the handler can make without the shell is asked first**,
    and is a hold, so a request that will be refused at release is not
    approvable and runs no git: the arguments (``launchrequest.stated``), the
    task's length, and -- given the park's ``node`` and ``live``, which
    ``_start_launch`` binds to the session -- ``launchrequest.ceiling_refusal``
    of the requester as it stands now: a sub-agent, no directory and no ``repo``,
    a requester running ``AUTONOMOUS``. Then ``--fake``, and the links.
    Each is asked again at release; the count of open requests is asked only
    there, since it reads the disk and changes while the call is parked.

    **The links are checked before any git** (S13), against the store as it
    stands (``launchrequest.resolve_links``; every link at park is the agent's
    own), and with the shell's own refusal (``link_form.shell_refusal``) -- and
    again at release by the handler, where an operator's edit is met.
    ``requester`` is the session id ``_start_launch`` binds; a caller that
    names none is asked nothing about links here, and the release still is.

    **A request with a** ``directory`` **and no** ``branch`` starts a session in
    that existing directory and makes no worktree: after the links it is
    ``_measure_in_place``'s, which reads the directory and holds it its own way.

    **The checkout** is the request's ``repo`` when it names one, else ``cwd``,
    the requester's directory (``launchrequest.checkout_of``). A named ``repo``
    is held before any git when it resolves below ``cwd`` (``_below_requester``),
    and after the read unless git answers for it as a checkout's top level that is
    not below ``cwd`` and, for a linked worktree, whose main repository lists it
    and which was placed for that repository (``_unusable_repo``,
    ``_worktree_as_repo_hold``): a worktree pptmstr made is a checkout to stack
    on, wherever it lies. A requester that names no ``repo`` and sits in a linked
    worktree whose claimed main repository lies below its directory is held too
    (``_claimed_main_below``). A ``cwd`` in no repository is held with words that
    name ``repo`` (``_no_repository``). A named repository is no more trusted than ``cwd``:
    the requester chose it, so everything below runs in it exactly as it would
    in ``cwd``. Whichever it is, a rung that writes unattended is held when its
    main repository is pptmstr's own (``_own_repository_refusal``, asked again
    at release of the rung as released).

    **The git it runs**, on a worker and inside ``worktree.untrusted``
    (``_untrusted``), in that checkout, once the process limit that git runs under is
    confirmed (``_limit_hold``, which holds the request, naming why, where it is not):

    - ``launcher.read_checkout``: ``rev-parse`` (``worktree.detect``, run
      again in ``main_root`` for a linked worktree), ``rev-parse`` of ``HEAD``
      and ``worktree list``;
    - ``_project_hold``, on the planned base: ``ls-tree`` of ``.claude`` and
      ``.mcp.json``, and ``cat-file blob`` of each settings file listed;
    - and before each of those, ``untrusted``'s own two: ``git config
      --show-scope --show-origin -z --get-regexp ^include(if)?\\.``, which
      refuses an include from the repository's configuration, then ``git
      config --name-only -z --get-regexp ^filter\\.``, which lists the
      drivers it empties.

    Then, once planned, the two questions ``make_worktree`` asks after the press
    (``_park_holds``): ``worktree.preflight``, so a taken branch or path is a hold
    with the next free name as its remedy, and, for a base that is the checkout's
    ``HEAD``, ``status`` (``--untracked-files=no``), under ``untrusted``, which
    empties every filter, so no program the checkout names runs; both are asked
    again after the press.

    **Every hold is a** ``RequestHeld`` **with a kind** (``HoldKind``), the one
    line the row draws beside the disabled approve, and the way forward where one
    exists (``Edit``, ``ReadAgain``, ``ByHand``). Pptmstr's own repository at a
    rung that writes unattended is the one a pure edit of the call lifts, so it is
    judged after every other hold that reads the checkout and keeps its plan
    (``_own_hold``).

    **Whether the press may start its add or its clone is asked last**
    (``_hooks_hold``), once every hold that reads the checkout has answered: the
    unusable ``repo``, the claimed main repository below ``cwd``,
    ``launcher.plan_worktree``'s holds, the project settings, ``_park_holds``, a clone
    of a repository that is not pptmstr's own, and pptmstr's own repository. A plan
    that is a clone is asked it as a worktree is. So on a git where
    ``worktree.hooks_unconfirmed`` refuses, every one of those holds keeps its own kind
    and words, and only a request that would otherwise be planned is held for the
    probe, with New Task as the way. Each keeps its remedy too, but for a remedy that
    approves with no new park, which would go straight to the press and meet the
    probe's refusal there: pptmstr's own repository's two, which on such a git give way
    to New Task (``_own_hold``). Every other edit is read again, and that park meets
    this hold.

    **A named** ``base`` is resolved in the main repository the checkout belongs
    to (``launcher.read_checkout``) and pinned there as a commit: every git call
    after that runs in the main repository, the checkout's ``HEAD`` is not read,
    and the approve asks neither that nor ``status``, since the base is an object
    no state of a checkout moves. A name that is no commit is a hold.

    **A separate clone** (``checkout`` is ``launchrequest.CLONE``) of pptmstr's own
    repository is the one other shape the answer takes: ``launcher.plan_clone`` of
    the worktree it would have been, at any rung, from the source
    ``_clone_source`` locates and never from the request's strings. A hold for
    pptmstr's own repository offers it as its second remedy (``_own_hold``).

    The answer is the worktree ``launcher.plan_worktree`` places, kept by the
    park's id for ``_plan_requested`` to plan from at release, or a
    ``RequestHeld`` that holds the approve: any refusal above, the launcher's
    ``WorktreeHeld`` said once as no worktree from your checkout
    (``_no_worktree``), or project settings the base commit holds
    that a requested session may not load (``launchrequest.project_hold``).
    A held request keeps no reading.

    **Given the requester** (``node`` and ``live``), the worktree is a
    ``RequestedWorktree``: it carries the rung asked for and whether the session
    is sandboxed, by ``launchrequest.contained`` -- the rung's alone -- which
    the row draws (``ui.inbox.request_said``). It carries too the ask and deny rules of the settings
    files ``_project_reading`` admitted (``project_rules``), which the row lists
    as what the session's project settings will deny.
    """
    asked = launchrequest.stated(args)
    if isinstance(asked, str):
        return RequestHeld(f"the request would be refused: {asked}", HoldKind.REFUSED)
    too_long = launchrequest.length_refusal("task", asked.task, bus.MAX_TEXT_CHARS)
    if too_long is not None:
        return RequestHeld(f"the request would be refused: {too_long}", HoldKind.REFUSED)
    now = live(node) if node is not None and live is not None else None
    if now is not None:
        beyond = launchrequest.ceiling_refusal(now, asked)
        if beyond is not None:
            return RequestHeld(f"the request would be refused: {beyond}", HoldKind.REFUSED)
    source = asked.repo if asked.repo is not None else cwd
    if source is None:
        return RequestHeld(
            f"the requesting session has no recorded directory; {launchrequest.NAME_A_REPO}",
            HoldKind.REFUSED,
        )
    if state.fake:
        return RequestHeld(
            "--fake makes no worktrees, so it starts no requested session", HoldKind.UNAVAILABLE
        )
    if requester is not None:
        links = launchrequest.resolve_links(
            asked.links,
            snap=state.store.snapshot(),
            requester=requester,
            request_id=request_id,
            branch=asked.label,
            written=asked.links or (),
        )
        if isinstance(links, launchrequest.LinksRefused):
            return RequestHeld(f"the request would be refused: {links.detail}", HoldKind.REFUSED)
        # The agent writes no charter, so only the listing can refuse here.
        unlinkable = link_form.shell_refusal("", 0, state.channels_unlisted) if links else None
        if unlinkable is not None:
            return RequestHeld(
                f"the request's links cannot be made: {unlinkable}", HoldKind.REFUSED
            )
    if asked.directory is not None:
        return await _measure_in_place(state, request_id, asked, cwd, now)
    if asked.branch is None:
        return RequestHeld("the request would be refused: branch is required", HoldKind.REFUSED)
    if (
        asked.repo is not None
        and cwd is not None
        and await asyncio.to_thread(_below_requester, asked.repo, cwd)
    ):
        return RequestHeld(_in_requester(asked.repo, cwd), HoldKind.BELOW_REQUESTER)
    unconfirmed = await asyncio.to_thread(_limit_hold)
    if unconfirmed is not None:
        return unconfirmed
    reader = (
        launcher.read_checkout
        if asked.base is None
        else functools.partial(launcher.read_checkout, base=asked.base)
    )
    read = await asyncio.to_thread(_untrusted, reader, source)
    if asked.repo is not None:
        unusable = await asyncio.to_thread(
            _untrusted, functools.partial(_unusable_repo, cwd=cwd), read
        )
        if unusable is not None:
            return unusable
    elif cwd is not None:
        claimed = await asyncio.to_thread(_claimed_main_below, read, cwd)
        if claimed is not None:
            return claimed
    unfinished = launcher.UNFINISHED.snapshot()
    plan = launcher.plan_worktree(read, asked.branch, unfinished)
    if isinstance(plan, launcher.WorktreeHeld):
        if isinstance(read.checkout, worktree.NotARepository):
            return RequestHeld(
                _no_repository(read.directory, asked.repo is not None), HoldKind.NO_CHECKOUT
            )
        return await asyncio.to_thread(_untrusted, _held_by_plan, (read, asked.branch, plan))
    reading = await asyncio.to_thread(_untrusted, _project_reading, plan)
    if isinstance(reading, str):
        return RequestHeld(reading, HoldKind.PROJECT, ByHand(_FROM_NEW_TASK))
    parked = await asyncio.to_thread(_park_holds, (read, plan))
    if parked is not None:
        return parked
    resolved: NewWorktree = plan
    if now is not None:
        resolved = RequestedWorktree(
            **{f.name: getattr(plan, f.name) for f in fields(plan)},
            rung=RequestRung(
                asked=asked.policy,
                contained=launchrequest.contained(asked),
                requester=now.policy,
                requester_contained=now.contained,
            ),
            project_rules=reading,
        )
    if asked.checkout is not None:
        # A separate clone was asked for, which only the operator's remedy does: the gate
        # takes ``checkout`` out of a requester's call
        # (``launchrequest.without_operator_arguments``), so it is here only in a call
        # the operator edited. Of pptmstr's own repository only, and at any rung, since
        # the session then writes its own ``.git`` and not the running copy's.
        source = await asyncio.to_thread(_clone_source, plan.main_root)
        if source is None:
            return RequestHeld(
                f"checkout={asked.checkout} makes a separate clone of pptmstr's own "
                f"repository, as pptmstr locates it, and {plan.main_root} is not that "
                "repository, or it could not be read",
                HoldKind.REFUSED,
                ByHand("omit checkout: a worktree is made of any other repository"),
                line="a separate clone is made only of pptmstr's own repository",
            )
        hooks = await asyncio.to_thread(_hooks_hold)
        if hooks is not None:
            return hooks
        state.request_reads[request_id] = read
        return _clone_of(resolved, source)
    # After every other hold that reads the checkout, so that a request held for
    # something that has no way forward on the row is not shown one that leads nowhere:
    # the plan it keeps is one that is whole.
    own = await asyncio.to_thread(_own_repository_refusal, asked.policy, plan.main_root)
    if own is not None:
        # Its remedies approve with no new park, so the probe is asked before they are
        # chosen, once the reason is known.
        unmade = await asyncio.to_thread(worktree.hooks_unconfirmed)
        if unmade is not None:
            return _own_hold(asked.policy, own, resolved, unmade=unmade)
        source = await asyncio.to_thread(_clone_source, plan.main_root)
        clone = None if source is None else _clone_of(resolved, source)
        state.request_reads[request_id] = read
        return _own_hold(asked.policy, own, resolved, clone=clone)
    hooks = await asyncio.to_thread(_hooks_hold)
    if hooks is not None:
        return hooks
    state.request_reads[request_id] = read
    return resolved


async def _measure_in_place(
    state: AppState,
    request_id: str,
    asked: launchrequest.Asked,
    cwd: str | None,
    now: launchrequest.Requester | None,
) -> RequestResolution:
    """
    What a parked request with a ``directory`` and no ``branch`` resolves to:
    the session starts in that existing directory, with no new branch or
    worktree, and manages any worktrees itself. Called by ``_measure_request``
    once the arguments, the ceiling and the links are judged, and answers as it
    does: the plan, kept by the park's id for ``_plan_requested``, or a
    ``RequestHeld``.

    Less operator git than a worktree request, and every hold that does not
    depend on a worktree being made stays (the table of "A session without a
    worktree branch" in planning/2026-12-03-spinning-off-a-session-is-one-approval.md):

    - **the directory** must exist, be a directory and be spelled as the
      directory it is (``_in_place_directory_hold``), before any git;
    - **not below the requester** (``_below_requester``), before any git, and
      neither the root of its checkout nor the main repository it claims
      (``_unusable_in_place``): their files can be rewritten while the launch is
      made. The requester's own directory is not below itself;
    - **git** is asked only ``worktree.detect`` and the ``HEAD`` of the checkout
      (``launcher.read_checkout`` with ``in_place``), on a worker inside
      ``worktree.untrusted`` as every request's git is, and only once that git's
      process limit is confirmed (``_limit_hold``). A directory git does not
      place is held: whatever it is, the shared git directory a sandbox admits
      for a linked worktree would be the one a ``.git`` there names;
    - **a linked worktree of pptmstr's own repository**, for a rung that writes
      unattended (``_own_in_place_refusal``), asked again at release. Trust does not
      lift it: the session would write that repository's git directory, outside the
      directory trusted;
    - **the project settings** the directory holds now (``_in_place_project_reading``),
      read from the disk with no link followed and again at the launch, since there
      is no snapshot to hold them still. A contained requester cannot write
      ``.claude/**``; an uncontained one has each write reviewed. The rules they
      carry are kept beside the reading (``AppState.request_rules``), and the launch
      refuses other ones;
    - **what the region reaches**, walked on the worker at every rung and carried on
      ``RequestedInPlace`` for the row: the git repositories below the directory
      (``region.repositories_below``) and the sensitive places it is, holds or lies
      in (``region.sensitive_here``), pptmstr's own checkout among them. The
      session's region is its directory and everything below, and no sandbox
      setting pptmstr can pass protects a ``.git`` down there (report §3 A29). At a
      rung that writes unattended, a directory the operator has not trusted that
      reaches any of them is held (``_untrusted_reach``, ``_trust_hold``), with
      "trust this directory and approve" as one press, as New Task asks the same
      trust; asked again at release;
    - and a warning, not a hold: the live sessions already running in the
      directory (``RequestedInPlace.live_here``).

    The count, depth, links, rung and dwell are the request's, as for a worktree.
    """
    directory = asked.directory
    assert directory is not None
    unusable = await asyncio.to_thread(_in_place_directory_hold, directory)
    if unusable is not None:
        return unusable
    if cwd is not None and await asyncio.to_thread(_below_requester, directory, cwd):
        return RequestHeld(
            _in_requester_directory(directory, cwd),
            HoldKind.BELOW_REQUESTER,
            line=f"{directory} lies inside the requester's directory",
        )
    unconfirmed = await asyncio.to_thread(_limit_hold)
    if unconfirmed is not None:
        return unconfirmed
    read = await asyncio.to_thread(
        _untrusted, functools.partial(launcher.read_checkout, in_place=True), directory
    )
    held = await asyncio.to_thread(_unusable_in_place, read, cwd)
    if held is not None:
        return held
    plan = launcher.plan_in_place(read)
    if isinstance(plan, launcher.WorktreeHeld):
        return RequestHeld(plan.reason, plan.kind)
    reading = await asyncio.to_thread(_in_place_project_reading, directory)
    if isinstance(reading, str):
        return RequestHeld(reading, HoldKind.PROJECT, ByHand(_FROM_NEW_TASK))
    below = await asyncio.to_thread(region.repositories_below, plan.directory)
    sensitive = await asyncio.to_thread(_sensitive, plan.directory)
    state.request_reads[request_id] = read
    state.request_rules[request_id] = reading
    resolved: InPlace = plan
    if now is not None:
        resolved = RequestedInPlace(
            directory=plan.directory,
            layout=plan.layout,
            head=plan.head,
            rung=RequestRung(
                asked=asked.policy,
                contained=launchrequest.contained(asked),
                requester=now.policy,
                requester_contained=now.contained,
            ),
            project_rules=reading,
            live_here=launchrequest.sessions_in(state.store.snapshot(), plan.directory),
            repositories=below,
            sensitive=sensitive,
        )
    own = await asyncio.to_thread(_own_in_place_refusal, asked.policy, plan)
    if own is not None:
        return _own_hold(asked.policy, own, resolved, in_place=True)
    if await asyncio.to_thread(_untrusted_reach, asked.policy, plan.directory, below, sensitive):
        return _trust_hold(asked.policy, plan.directory, below, sensitive, resolved)
    return resolved


def _directory_held(directory: str) -> tuple[str, str | None] | None:
    """
    Why ``directory`` is no place to start a session in, as ``(words, the spelling
    to name instead)``, or None. **Blocking** (it stats the disk), so for a worker;
    no git.

    It must exist and be a directory, and be named as it is spelled once its
    links are resolved: the session starts in the spelling it is handed, and a
    link a requester can retarget between the park and the launch would put it
    somewhere the row did not show. The words give the spelling to use, which is
    the second item when that is the whole fix.
    """
    try:
        mode = os.stat(directory).st_mode
        resolved = os.path.realpath(directory)
    except (OSError, ValueError):
        return f"directory {directory} does not exist, or cannot be read", None
    if not stat.S_ISDIR(mode):
        return f"directory {directory} is not a directory", None
    if resolved != directory:
        return (
            f"directory {directory} is not spelled as the directory it is: a link, a "
            f"trailing component or '..' leads to {resolved}; name that, so the session "
            "starts where the operator is shown",
            resolved,
        )
    return None


def _in_place_directory_hold(directory: str) -> RequestHeld | None:
    """
    ``_directory_held`` as a hold: with the remedy of naming the spelling it gives.
    **Blocking**, so for a worker.
    """
    held = _directory_held(directory)
    if held is None:
        return None
    words, spelled = held
    return RequestHeld(
        words,
        HoldKind.REFUSED,
        None if spelled is None else Edit(f"name {spelled}", (("directory", spelled),)),
        line=words.split(";")[0],
    )


def _in_requester_directory(directory: str, cwd: str) -> str:
    """A request whose ``directory`` lies inside its requester's directory, as its hold says it."""
    return (
        f"directory {directory} lies inside your session's directory ({cwd}), whose files "
        "you can rewrite while the session is being started there, so no session is "
        "started in it; name a directory outside it, or your own"
    )


def _unusable_in_place(read: launcher.CheckoutRead, cwd: str | None) -> RequestHeld | None:
    """
    Why the directory ``read`` is of is not one to start a session in, from what
    git said of it, or None. **Blocking** (``_below_requester``), so for a worker.

    A directory in no repository is not held here. Being in none says nothing of
    what lies below it: repositories there are writable, ``.git`` and all, and
    ``_measure_in_place`` walks for them (``region.repositories_below``). One git
    does not place (a submodule, a bare repository, a ``.git`` that does not name it
    back) is held, and so is one whose checkout root, or whose main repository as
    the directory claims it, lies
    below ``cwd`` (``_below_requester``): a repository the requester built there
    can be rewritten while the session starts.
    """
    directory = read.directory
    checkout = read.checkout
    match checkout:
        case worktree.NotARepository():
            return None
        case worktree.Unclassified(reason=reason):
            return RequestHeld(
                f"git does not place directory {directory} as a checkout or as outside "
                f"every repository ({reason}), so a session is not started in it from a "
                f"request; the operator can {_FROM_NEW_TASK}",
                HoldKind.NO_CHECKOUT,
                ByHand(_FROM_NEW_TASK),
                line=f"git does not place {directory} as a checkout",
            )
        case worktree.MainCheckout(root=root) | worktree.LinkedWorktree(root=root):
            main = checkout.main_root if isinstance(checkout, worktree.LinkedWorktree) else root
            if cwd is not None and (_below_requester(root, cwd) or _below_requester(main, cwd)):
                return RequestHeld(
                    _in_requester_directory(directory, cwd),
                    HoldKind.BELOW_REQUESTER,
                    line=f"the checkout of {directory} lies inside the requester's directory",
                )
            return None
    assert_never(checkout)


def _main_root_of(layout: worktree.Checkout) -> str | None:
    """The main checkout of the repository ``layout`` is in, or None for a directory in none."""
    match layout:
        case worktree.MainCheckout(root=root):
            return root
        case worktree.LinkedWorktree(main_root=main_root):
            return main_root
        case worktree.NotARepository() | worktree.Unclassified():
            return None
    assert_never(layout)


def _own_in_place_refusal(policy: Policy, plan: InPlace) -> str | None:
    """
    Why a session at ``policy`` may not start in ``plan``'s directory, or None:
    ``_own_repository_refusal`` for a session in place. **Blocking**, so for a
    worker.

    Held when a rung that writes unattended would have the session start in a
    linked worktree of pptmstr's own repository (``_holds_own_repository`` of the
    main checkout it shares a git directory with). A contained ``Bash`` there writes
    that git directory -- refs, ``HEAD``, objects, every other worktree's admin
    directory, the one pptmstr runs from among them -- and it lies outside the
    directory, so **trust does not lift it**: a trust is of a directory and what lies
    below it, and the words a trust is given on (``region.reach_text``) never name
    that git directory. A worktree a request would make from that repository is held
    for the same writes (``_own_repository_refusal``). A lower rung is not held,
    because each of its writes is reviewed.

    A directory **inside** one of pptmstr's trees (its checkout, the main checkout of
    its repository), or one that **is or holds** one, writes only what lies below it,
    and is held as an untrusted directory is (``_untrusted_reach``: the
    ``SensitiveKind.IN_OWN_TREES`` and ``OWN_TREES`` cases), so the operator can trust
    it once it has been said, as New Task asks the same.
    """
    if not requires_containment(policy):
        return None
    if not isinstance(plan.layout, worktree.LinkedWorktree):
        return None
    if not _holds_own_repository(policy, plan.layout.main_root):
        return None
    return (
        f"the directory {plan.directory} is a worktree of pptmstr's own repository, "
        f"whose git directory a session under the {policy.value} policy writes without "
        "asking, outside the directory, so it was not started; trusting the directory "
        "does not cover that. Ask for a lower rung, whose writes are each reviewed"
    )


def _own_trees() -> tuple[str, ...]:
    """
    pptmstr's own trees at a request's park and release: ``region.own_trees``, which
    New Task's screen, the press and the spawn ask too. **Blocking** (git once a
    process), so for a worker.
    """
    return region.own_trees(launcher.OWN_CHECKOUT)


def _sensitive(directory: str) -> tuple[SensitiveCase, ...]:
    """
    The sensitive places a session's region at ``directory`` is, holds or lies in
    (``region.sensitive_here``), pptmstr's own trees (``_own_trees``) and the
    worktrees root among them. **Blocking** (git once a process, and ``realpath``),
    so for a worker.
    """
    root = _worktrees_root()
    return region.sensitive_here(directory, own_trees=(*_own_trees(), root), worktrees_root=root)


def _untrusted_reach(
    policy: Policy,
    directory: str,
    below: RepositoriesBelow,
    sensitive: Sequence[SensitiveCase],
) -> bool:
    """
    Whether a session at ``policy`` in ``directory`` is held until the operator
    trusts the directory: the one trust decision (``region.waits_for_trust``) on the
    reach the park walked, with the trust read from the store now. **Blocking** (the
    store), so for a worker.

    A lower rung is not held, because each of its writes is reviewed. Whether
    ``PERMISSIVE`` in place needs the same is the operator's open question
    (research/MERGE-AUDIT-26-27-DECISIONS.md, "Open"), so it is not held here.
    """
    if not requires_containment(policy):
        return False
    return region.waits_for_trust(
        policy, trusted=trust.is_trusted(directory), below=below, sensitive=sensitive
    )


# The label of the button that trusts a held directory and approves the request.
TRUST_REMEDY = "trust this directory and approve"


def _trust_hold(
    policy: Policy,
    directory: str,
    below: RepositoriesBelow,
    sensitive: Sequence[SensitiveCase],
    plan: InPlace,
) -> RequestHeld:
    """
    The hold for a directory the operator has not trusted at ``policy``, which keeps
    ``plan``. It says what the session could reach (``region.reach_text``), and offers
    two ways through: trusting the directory and approving, in one press
    (``TrustDirectory``, whose ``shown`` is that same text and is what the store
    records), and the rung below, whose writes are each reviewed (``Edit`` that
    approves, read purely by ``review._lifted_by_remedy``). A worktree instead is the
    requester's to ask for, so the words name it. The release asks the trust and the
    reach again (``_launch_from_request``).
    """
    said = region.reach_text(directory, below, sensitive)
    rung = launchrequest.highest_allowed(policy, True)
    reason = (
        f"{directory} is not a directory you have trusted, and a session under the "
        f"{policy.value} policy writes there without asking. {said}. Trust it and approve "
        f"if that is what you mean to allow, or approve at {rung.value}, whose writes are "
        "each reviewed; a worktree instead is the requester's to ask for (a branch, and "
        "repo if it is not its own directory, and no directory)"
    )
    return RequestHeld(
        reason,
        HoldKind.UNTRUSTED,
        TrustDirectory(TRUST_REMEDY, directory, said),
        line=(
            f"not trusted, and {policy.value} would let the session write "
            f"{region.reach_short(below, sensitive)}"
        ),
        plan=plan,
        alternative=Edit(f"approve at {rung.value}", (("policy", rung.value),), approves=True),
    )


def _untrusted_refusal(policy: Policy, directory: str) -> str | None:
    """
    The one trust decision asked again at release (``region.untrusted_reach``), with
    the region walked again, as the requester is told it: the directory may hold a
    repository it did not at park, or have lost its trust. **Blocking** (the walk, the
    store), so for a worker; the walk only for a rung that writes unattended in a
    directory that is not trusted.
    """
    reach = region.untrusted_reach(policy, directory, own_trees=_own_trees())
    if reach is None:
        return None
    return (
        f"the directory {directory} is not one the operator has trusted, and a session "
        f"under the {policy.value} policy writes there without asking: {reach.text}; so "
        "it was not started. Ask for a lower rung, whose writes are each reviewed, or "
        "for a worktree"
    )


# More entries than a ``.claude`` holds that a request would admit: it admits two
# settings files and one instructions file, so a listing this long is held, not read.
_MAX_PROJECT_ENTRIES = 1000


def _lstat_entries(directory: str) -> list[tuple[str, str, int | None]] | str:
    """
    What is at ``.claude`` in ``directory`` now, as ``(path, mode, size)`` in the
    modes ``git ls-tree`` lists (``launchrequest.project_hold``): from ``lstat``
    and ``scandir`` with no link followed, directories descended, paths from
    ``directory``. A string, the reason, when it cannot be listed or holds more
    than ``_MAX_PROJECT_ENTRIES``. **Blocking**.
    """
    entries: list[tuple[str, str, int | None]] = []

    def mode_of(info: os.stat_result) -> str:
        if stat.S_ISDIR(info.st_mode):
            return "040000"
        if stat.S_ISLNK(info.st_mode):
            return "120000"
        if stat.S_ISREG(info.st_mode):
            return "100755" if info.st_mode & 0o111 else "100644"
        return "000000"

    def walk(relative: str) -> str | None:
        try:
            info = os.lstat(os.path.join(directory, relative))
        except FileNotFoundError:
            return None
        except OSError as exc:
            return f"{relative} could not be read: {type(exc).__name__}: {exc}"
        size = info.st_size if stat.S_ISREG(info.st_mode) else None
        entries.append((relative, mode_of(info), size))
        if len(entries) > _MAX_PROJECT_ENTRIES:
            return f"{relative} and more: over {_MAX_PROJECT_ENTRIES} entries under .claude"
        if not stat.S_ISDIR(info.st_mode):
            return None
        try:
            with os.scandir(os.path.join(directory, relative)) as listing:
                names = sorted(entry.name for entry in listing)
        except OSError as exc:
            return f"{relative} could not be listed: {type(exc).__name__}: {exc}"
        for name in names:
            failed = walk(f"{relative}/{name}")
            if failed is not None:
                return failed
        return None

    failed = walk(".claude")
    return entries if failed is None else failed


def _read_plain_file(path: str, limit: int) -> bytes | None:
    """
    At most ``limit`` + 1 bytes of the regular file at ``path`` with no link
    followed, or None when it is not one or cannot be read: opened
    ``O_NOFOLLOW | O_NONBLOCK`` and checked once open, so a file replaced by a
    link or a pipe since it was listed is refused and never waited on.
    **Blocking**.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(limit + 1)
    except OSError:
        return None
    finally:
        os.close(fd)


def _in_place_project_reading(directory: str) -> str | ProjectRules:
    """
    ``_project_reading`` for a session started in ``directory`` as it is on the
    disk now: why it must not be launched for the project settings it holds
    (``launchrequest.project_hold`` with no base), or, when nothing holds it, the
    permission rules those settings carry (``project_rules``). **Blocking**.

    The settings are read from ``.claude`` itself with no link followed
    (``_lstat_entries``, ``_read_plain_file``), because the CLI loads what is
    there when it starts and no commit holds it still. Asked at park and again
    at the launch (``_launch_from_request``), which closes the window to the
    launch; it cannot close the one between this read and the CLI's own. A
    session that can write ``.claude/**`` can change it in that window: a
    contained one cannot (``gate.sandbox`` protects the path), and an uncontained
    one has each write reviewed. No git is run.
    """
    listed = _lstat_entries(directory)
    if isinstance(listed, str):
        return (
            f"the project settings of {directory}, the directory the session would "
            f"start in, could not be read: {listed}"
        )
    present = {path for path, _, _ in listed}
    kept: dict[str, bytes | None] = {}
    limit = launchrequest.MAX_SETTINGS_BYTES

    def read(path: str) -> bytes | None:
        if path not in kept:
            raw = _read_plain_file(os.path.join(directory, path), limit)
            kept[path] = raw if raw is not None and len(raw) <= limit else None
        return kept[path]

    held = launchrequest.project_hold(directory, None, listed, read)
    if held is not None:
        return held
    return project_rules(
        [(path, read(path)) for path in launchrequest.SETTINGS_FILES if path in present]
    )


# How ``launcher.plan_worktree`` opens a hold for a checkout it cannot classify.
# A request's hold says what cannot be made once, in the requester's terms.
_THIS_DIRECTORY = "no worktree can be made from this directory: "
_YOUR_CHECKOUT = "no worktree can be made from your checkout: "


def _no_worktree(held: launcher.WorktreeHeld) -> str:
    """``held`` as a requester is told it: no worktree from its checkout, once."""
    return _YOUR_CHECKOUT + held.reason.removeprefix(_THIS_DIRECTORY)


def _worktrees_root() -> str:
    """Where ``worktree.placed_under`` puts every worktree pptmstr makes, resolved."""
    return region.worktrees_root()


def _inside_worktrees(path: str) -> bool:
    """
    Whether ``path``, resolved, is ``_worktrees_root`` or below it. **Blocking**
    (it resolves links on the disk), so for a worker.
    """
    try:
        inner, outer = os.path.realpath(path), _worktrees_root()
        return os.path.commonpath([inner, outer]) == outer
    except (OSError, ValueError):
        return True


# What a hold with no remedy on the row says where New Task is the way: it runs git as
# the operator typed it, which a request's git is not (``worktree.untrusted``).
_FROM_NEW_TASK = "start it from New Task"


def _worktree_as_repo_hold(
    read: launcher.CheckoutRead, checkout: worktree.LinkedWorktree
) -> RequestHeld | None:
    """
    Why the linked worktree ``checkout``, named as ``repo``, is not one a request
    may make its worktree from, or None. **Blocking** (it asks git to list the
    main repository's worktrees), so for a worker inside ``worktree.untrusted``.

    A pptmstr-made worktree is a checkout like any other here, so that work can be
    stacked on the branch it holds, and what its ``main_root`` says is a claim
    (``worktree.LinkedWorktree``), judged from both sides:

    - the main repository ``detect`` found must list it among its worktrees, which
      is git's answer from the main repository's side (``worktree.list_worktrees``),
      not the worktree's own ``.git`` file's;
    - one under ``~/.pptmstr/worktrees`` must be where pptmstr puts a worktree of
      that repository, ``<root>/<repository's directory name>/<slug>``
      (``worktree.placed_under``): a worktree that is elsewhere under the root was
      not placed for that repository, and a decoy only has to be named for one to
      pass, so this is a weak anchor and the first of a pair, not a defence.

    Neither is evidence of the main repository: no program runs on either answer
    (``worktree.untrusted``), and the row shows the repository as the claim it is.
    The remedy is the way the same work is stacked from the main repository: name it
    as ``repo`` and the branch the worktree holds as ``base``.
    """
    root, main = checkout.root, checkout.main_root
    held_branch = next((e.branch for e in _entries(read) if e.path == root), None)
    named_base = (
        _branch_ref(held_branch)
        if held_branch is not None
        else read.head if isinstance(read.head, str) else None
    )
    fix = Edit(
        f"stack on it from {main}",
        (("repo", main),) + ((("base", named_base),) if named_base is not None else ()),
    )
    placed = os.path.join(_worktrees_root(), os.path.basename(main))
    if _inside_worktrees(root) and os.path.dirname(root) != placed:
        return RequestHeld(
            f"repo {root} is under {_worktrees_root()}, where pptmstr keeps the worktrees "
            f"it makes, but not in {placed}, where it puts a worktree of {main}, the "
            "repository its .git file names: it was not placed for that repository",
            HoldKind.WORKTREE_AS_REPO,
            fix,
            line=f"{root} was not placed for {main}, the repository it claims",
        )
    listed = worktree.list_worktrees(main)
    if isinstance(listed, worktree.GitFailed):
        return RequestHeld(
            f"the worktrees of {main}, the main repository repo {root} claims, could not "
            f"be read: {listed.detail}",
            HoldKind.UNREAD,
            ReadAgain(),
            line=f"git could not list the worktrees of {main}",
        )
    if os.path.realpath(root) not in {os.path.realpath(entry.path) for entry in listed}:
        return RequestHeld(
            f"repo {root} says it is a worktree of {main}, and {main} does not list it "
            "among its worktrees: the two disagree about which repository it belongs to",
            HoldKind.WORKTREE_AS_REPO,
            fix,
            line=f"{main} does not list {root} as one of its worktrees",
        )
    return None


def _entries(read: launcher.CheckoutRead) -> tuple[worktree.WorktreeEntry, ...]:
    """The worktrees ``read`` listed, or none when git could not list them."""
    return read.entries if isinstance(read.entries, tuple) else ()


def _claimed_main_below(read: launcher.CheckoutRead, cwd: str) -> RequestHeld | None:
    """
    Why a request that names no ``repo`` may not be planned from the checkout of
    its own directory, or None: that checkout is a linked worktree whose main
    repository, as the worktree claims it (``worktree.LinkedWorktree``), lies below
    ``cwd``. **Blocking** (``_below_requester``), so for a worker.

    A requester sitting in a linked worktree is the requester's own checkout and
    stays allowed (``_unusable_repo``), but git is run in ``main_root`` once the base
    is a pinned commit, and a repository the requester built below its own
    directory can be rewritten between ``worktree.untrusted``'s listings and the
    call they were made for: the same reason a named ``repo`` below ``cwd`` is held.
    """
    checkout = read.checkout
    if isinstance(checkout, worktree.LinkedWorktree) and _below_requester(checkout.main_root, cwd):
        return RequestHeld(
            f"the main repository your checkout claims, {checkout.main_root}, lies inside "
            f"your session's directory ({cwd}), whose files you can rewrite while the "
            "worktree is being made, so no worktree is made from it; name a checkout "
            "outside your directory with repo",
            HoldKind.BELOW_REQUESTER,
            line=f"the repository your checkout claims lies inside {cwd}",
        )
    return None


def _no_repository(directory: str, named: bool) -> str:
    """
    A request's hold when the checkout it read is in no repository: for the
    requester's own directory, the way out is to name one with ``repo``, not New
    Task's "clear the branch".
    """
    if named:
        return f"repo {directory} is not a git checkout's top level: git finds no repository there"
    return (
        f"your session's directory ({directory}) is not in a git repository, so there "
        f"is no checkout to make the new session's worktree from; {launchrequest.NAME_A_REPO}"
    )


def _below_requester(path: str, cwd: str) -> bool:
    """
    Whether ``path``, resolved, lies strictly below ``cwd``, the requester's
    directory, resolved. **Blocking** (it resolves links on the disk), so for a
    worker. A path that cannot be resolved answers yes.

    Strictly: ``cwd`` itself is the requester's own checkout, whose
    ``.git/config`` the sandbox protects (D2 of
    planning/2026-10-07-a-session-can-run-in-its-own-worktree.md). A repository
    below it is not: its requester can have built it and can rewrite its config
    between ``worktree.untrusted``'s listings and the git call they were made
    for.
    """
    try:
        inner, outer = os.path.realpath(path), os.path.realpath(cwd)
        return inner != outer and os.path.commonpath([inner, outer]) == outer
    except (OSError, ValueError):
        return True


def _in_requester(repo: str, cwd: str) -> str:
    """A request whose ``repo`` lies inside its requester's directory, as its hold says it."""
    return (
        f"repo {repo} lies inside your session's directory ({cwd}), whose files you "
        "can rewrite while the worktree is being made, so no worktree is made from "
        "it; omit repo to use your own directory's checkout, or name one outside it"
    )


def _own_repository() -> tuple[str, ...] | None:
    """
    pptmstr's own trees for ``launcher.OWN_CHECKOUT`` (``region.own_repository``), or
    None when git cannot read them, which ``_own_repository_refusal`` takes as
    unknown. **Blocking**, so for a worker; under ``worktree.untrusted`` like every
    other git call on the request path, and kept for the process, so the release
    asks no git.
    """
    return region.own_repository(launcher.OWN_CHECKOUT)


def _in_own_repository(main_root: str) -> bool:
    """
    Whether the repository whose main checkout is ``main_root`` is pptmstr's own:
    ``main_root`` lies inside one of its trees (``_own_repository``), or those
    cannot be read, which is answered as yes. Inside rather than equal, as
    ``tree.lies_inside_checkout`` asks, which also answers yes to a path it cannot
    resolve. **Blocking**, so for a worker.
    """
    own = _own_repository()
    return own is None or any(tree.lies_inside_checkout(main_root, each) for each in own)


def _holds_own_repository(policy: Policy, main_root: str) -> bool:
    """
    Whether a session at ``policy`` in a repository whose main checkout is
    ``main_root`` is held for pptmstr's own repository (``launchrequest.holds_own``):
    the one predicate the worktree refusal (``_own_repository_refusal``), the one
    for a session in place (``_own_in_place_refusal``) and the rung the row offers
    instead (``launchrequest.highest_allowed``) all read. The repository is read
    only for a rung that could be held. **Blocking**, so for a worker.
    """
    return requires_containment(policy) and launchrequest.holds_own(
        policy, _in_own_repository(main_root)
    )


def _own_repository_refusal(policy: Policy, main_root: str) -> str | None:
    """
    Why a request at ``policy`` may not make its worktree from the repository
    whose main checkout is ``main_root``, or None. **Blocking** (``_own_repository``,
    and ``tree.lies_inside_checkout`` resolves on the disk), so for a worker.

    The worktree a request makes is placed under ``~/.pptmstr/worktrees``, so the
    trust decision (``region.untrusted_reach``) at the press and the spawn finds it
    reaching nothing, wherever it was made from. But a contained ``Bash`` in a linked worktree
    writes its main repository's git directory (D2 of
    planning/2026-10-07-a-session-can-run-in-its-own-worktree.md): refs,
    ``HEAD``, index, objects, and every other worktree's admin directory, the
    one pptmstr runs from among them. So a rung that writes unattended
    (``requires_containment``) is refused when ``main_root`` lies in one of
    pptmstr's own trees, or when those cannot be read; a lower rung is not,
    because each of its writes is reviewed. ``main_root`` is git's common
    directory's parent (``worktree.classify_checkout``), so it is the repository
    the session would write, whichever checkout of it was named.
    """
    if not _holds_own_repository(policy, main_root):
        return None
    return (
        f"the worktree would be made from {main_root}, which is pptmstr's own "
        f"repository, or which cannot be resolved at all, and a session under the "
        f"{policy.value} policy writes that repository's git directory without "
        "asking, so it was not started; ask for a lower rung, whose writes are each "
        "reviewed"
    )


def _own_hold(
    policy: Policy,
    refusal: str,
    plan: NewWorktree | InPlace,
    *,
    in_place: bool = False,
    clone: NewClone | None = None,
    unmade: str | None = None,
) -> RequestHeld:
    """
    The hold for pptmstr's own repository at ``policy``, which keeps ``plan``: the
    one hold a pure edit of the call lifts. Its remedy is the rung the request may
    have instead (``launchrequest.highest_allowed``, asked with the hold's own
    cause), which changes only what the operator is asked to approve, so the plan,
    read once, stands and the row offers it as one press that edits ``policy`` and
    approves (``model.Edit.approves``). ``review.request_reading`` re-judges the edit
    purely, and the release asks the refusal again of the rung as released
    (``_launch_from_request``).

    **A separate clone is the second remedy**, given as ``clone`` when pptmstr
    locates its own repository where the request's is (``_clone_of``): offered, not
    substituted, beside the lower rung. It changes the shape of the plan and not one
    field of it, so its edit carries the plan it lifts to (``Edit.plan``) and the
    release asks its own refusal again (``_clone_refusal``). Whether a contained
    session can replace a clone's own ``.git`` (M1 of
    planning/2026-12-03-spinning-off-a-session-is-one-approval.md) is unmeasured, and
    the hold says so beside the button.

    **Neither is offered where the press would make no worktree or clone**: ``unmade``
    is ``worktree.hooks_unconfirmed``'s refusal (``_hooks_hold``). Both remedies
    approve with no new park, so each press would go straight to the press and meet
    ``worktree.hooks_refusal`` there. The hold keeps its kind and its reason, offers
    New Task as the way through, and says on its line why the two are absent. It keeps
    no plan, since only a remedy that approves reads one (``review._lifted_by_remedy``).
    """
    rung = launchrequest.highest_allowed(policy, True)
    reaches = (
        "write in pptmstr's own repository" if in_place else "write pptmstr's own git directory"
    )
    reason = f"the request would be refused: {refusal}"
    line = f"{policy.value} would let the session {reaches}"
    if unmade is not None:
        return RequestHeld(
            reason,
            HoldKind.OWN_REPO,
            ByHand(_FROM_NEW_TASK),
            line=f"{line}; on this git no worktree or clone is made for a request: {unmade}",
        )
    alternative = None
    if clone is not None:
        alternative = Edit(
            CLONE_REMEDY, (("checkout", launchrequest.CLONE),), approves=True, plan=clone
        )
        reason += f"; {CLONE_OFFER}"
        line += f"; {CLONE_UNMEASURED}"
    return RequestHeld(
        reason,
        HoldKind.OWN_REPO,
        Edit(f"approve at {rung.value}", (("policy", rung.value),), approves=True),
        line=line,
        plan=plan,
        alternative=alternative,
    )


# The remedy button that approves the request as a separate clone, and the sentences
# that go with it. M1 is the question a clone's isolation rests on: whether a contained
# session can replace its ``.git`` as a directory entry. Nobody has measured it, so
# every row that offers or shows a clone says it is open.
#
# The label heads the remedy's plan line (``inbox.remedies_said``), so it is kept short
# enough that the policy after it ends on the first visual line in NEEDS YOU at a 1280 px
# window (654 px, 81 columns of the product's font): what the clone is and how its branch
# returns are the plan line's and the hold reason's to say.
CLONE_REMEDY = "approve as a separate clone"
CLONE_UNMEASURED = (
    "a clone is not proven: whether a contained session can replace its .git is " "unmeasured (M1)"
)
CLONE_OFFER = (
    "a separate clone of pptmstr's own repository can be approved instead, with its own "
    ".git and its objects copied, so that the session cannot write the running copy's "
    "git directory, and the branch comes back by git fetch; "
    + CLONE_UNMEASURED
    + ": run scripts/verify_worktree_containment.py --only clone before relying on it"
)


def _clone_source(main_root: str, *, known: bool = False) -> str | None:
    """
    The repository to clone for a request whose repository is ``main_root``, or
    None: the main checkout of pptmstr's own repository **as pptmstr locates it**
    (``_own_repository``, read from where this code is), and only when ``main_root`` is
    that repository. Never a path a requester wrote: ``main_root`` only selects whether
    to offer the clone, and what is cloned is what this returns.

    ``known`` answers from what ``_own_repository`` has already read and runs no git,
    for the release on the asyncio thread; a process that has read none answers None.
    **Blocking** otherwise (git, and ``realpath``), so for a worker. None as well when
    pptmstr is not in a repository at all, as an installed package is not: there is
    nothing to clone.
    """
    own = region.own_repository(launcher.OWN_CHECKOUT, known=known)
    if own is None or len(own) < 2:
        return None
    source = own[-1]
    try:
        same = os.path.realpath(main_root) == os.path.realpath(source)
    except (OSError, ValueError):
        return None
    return source if same else None


def _clone_refusal(plan: NewClone, *, known: bool = False) -> str | None:
    """
    Why a separate clone may not be made from ``plan.source``, or None: it is still
    pptmstr's own repository as pptmstr locates it now (``_clone_source``). Asked at
    release and again as the clone is made, so a plan carrying any other source, however
    it came to, makes nothing. For a worker, or with ``known`` on the asyncio thread.
    """
    if _clone_source(plan.source, known=known) is None:
        return (
            f"a separate clone is made only of pptmstr's own repository as pptmstr locates "
            f"it, and {plan.source} is not that, or it could not be read, so nothing was "
            "launched"
        )
    return None


def _clone_of(resolved: NewWorktree, source: str) -> NewClone:
    """
    The clone that stands where the worktree ``resolved`` would be made
    (``launcher.plan_clone``), carrying the rung and project rules of ``resolved``
    when it has them, so the row draws it as it draws a worktree. Pure.
    """
    clone = launcher.plan_clone(resolved, source)
    if isinstance(resolved, RequestedWorktree):
        return RequestedClone(
            **{f.name: getattr(clone, f.name) for f in fields(clone)},
            rung=resolved.rung,
            project_rules=resolved.project_rules,
        )
    return clone


def _unusable_repo(read: launcher.CheckoutRead, cwd: str | None = None) -> RequestHeld | None:
    """
    Why the checkout a request named as ``repo`` is not one to make its worktree
    from, or None, before ``launcher.plan_worktree`` is asked. **Blocking**
    (``_below_requester``, and git for a linked worktree), so for a worker inside
    ``worktree.untrusted``.

    It must be a checkout's top level, and, given ``cwd``, the requester's
    directory, neither it nor its main checkout may lie below that directory
    (``_below_requester``). The requester's own directory is held to neither: it may
    be anywhere in its checkout, as it always could. A linked worktree, one pptmstr
    made included, is a checkout like any other and is judged from both sides
    (``_worktree_as_repo_hold``); where it lies is no longer a hold, the weak
    category the hold was. Asked before any git that reads the checkout's own
    repository, so a repository below ``cwd`` is refused before it is listed.
    """
    top = f"repo {read.directory} is not a git checkout's top level"
    checkout = read.checkout
    match checkout:
        case worktree.NotARepository():
            return RequestHeld(
                _no_repository(read.directory, named=True),
                HoldKind.NO_CHECKOUT,
                line=f"git finds no repository at {read.directory}",
            )
        case worktree.Unclassified(reason=reason):
            return RequestHeld(
                f"no worktree can be made from repo {read.directory}: {reason}",
                HoldKind.NO_CHECKOUT,
                line=f"git does not place {read.directory} as a checkout",
            )
        case worktree.MainCheckout(root=root) | worktree.LinkedWorktree(root=root):
            if read.below is not None:
                return RequestHeld(
                    f"{top}: it lies inside the checkout at {root}; name that instead",
                    HoldKind.NO_CHECKOUT,
                    Edit(f"name {root}", (("repo", root),)),
                    line=f"{read.directory} is inside the checkout at {root}",
                )
            main = checkout.main_root if isinstance(checkout, worktree.LinkedWorktree) else root
            if cwd is not None and (_below_requester(root, cwd) or _below_requester(main, cwd)):
                return RequestHeld(
                    _in_requester(read.directory, cwd),
                    HoldKind.BELOW_REQUESTER,
                    line=f"{read.directory} lies inside the requester's directory",
                )
            if isinstance(checkout, worktree.LinkedWorktree):
                return _worktree_as_repo_hold(read, checkout)
            return None
    assert_never(checkout)


def _reread_request(
    state: AppState, pending: PendingApproval, args: Mapping[str, Any]
) -> concurrent.futures.Future[RequestResolution] | None:
    """
    Read again the checkout a parked request names once the operator has edited
    its ``repo`` (``review.ReviewState.reread``, asked on the draw thread):
    ``args`` are the arguments approve would send. Started on the asyncio
    thread and answered by the future, which the row polls; None when the loop
    is not running.
    """
    try:
        return state.bridge.submit(_reread(state, pending.id, pending.node, args))
    except RuntimeError:
        return None


async def _reread(
    state: AppState, request_id: str, node: NodeId, args: Mapping[str, Any]
) -> RequestResolution:
    """
    ``_reread_request`` on the asyncio thread: the requesting session's own
    park measurement (``AgentSession.measure_request``, bound to
    ``_measure_request``) of the edited arguments, from its directory, so every
    hold the park asks is asked again of the edited checkout and the git runs
    as it did there, on a worker inside ``worktree.untrusted``.

    The park's reading is dropped first, with the project rules kept beside it, so a
    reading that ends in a hold leaves none and the release refuses for want of one;
    one that does not replaces it, and the release plans from it.
    """
    state.request_reads.pop(request_id, None)
    state.request_rules.pop(request_id, None)
    session = state.ran.get(node[0])
    measure = None if session is None else session.measure_request
    if session is None or measure is None:
        return RequestHeld(
            "the edited repository could not be read: the session that asked is not running here",
            HoldKind.UNAVAILABLE,
        )
    try:
        return await measure(request_id, session.cwd, dict(args), node)
    except Exception as exc:  # noqa: BLE001 - a hold, as the park's own failure is
        LOG.error("app", f"an edited session request could not be resolved: {exc!r}")
        return RequestHeld(
            f"the edited request could not be resolved: {exc}", HoldKind.UNREAD, ReadAgain()
        )


def _plan_requested(
    state: AppState,
    request_id: str,
    cwd: str | None,
    branch: str | None,
    base: str | None = None,
    checkout: str | None = None,
) -> launchrequest.Planned | launchrequest.PlannedInPlace | str:
    """
    The worktree a released request's launch makes, or the directory a session
    in place starts in (no ``branch``), or why there is none:
    ``AgentSession.plan_requested`` for every session ``_start_launch`` lets
    request, called by ``bus.request_session`` on the asyncio thread before it
    records the request, so ``request.json`` names this plan.

    Planned from the checkout as ``_measure_request`` read it when the call
    parked, and nothing read since: the base is the commit the row showed, and
    no git runs here. ``branch`` is the one released, so a branch the operator
    edited is placed as edited; the edit cannot move the base. The plan is kept
    by the request's id for ``_launch_from_request`` to make, which plans
    nothing itself. A request with no such read, or a read of another
    directory, is refused.

    ``cwd`` is the checkout as released (``launchrequest.checkout_of``): the
    request's ``repo``, or the requester's directory. An operator's edit of
    ``repo`` is followed by reading the edited checkout before the approve
    (``_reread_request``), which replaces the reading here, so the plan is made
    from the checkout the row showed and no git runs past the approve. A
    released checkout, or ``base``, that is not the one read -- an approve that
    reached the handler without the row's reading of it -- is refused, not read
    here: the base is the commit that name was when it parked, and the edit of
    ``branch`` is the only one a plan takes without a new reading. So is a reading
    of the other kind: one taken for a session in place is not a worktree's, and a
    worktree's has not read the settings of the directory a session in place would
    start in.
    """
    read = state.request_reads.get(request_id)
    if read is not None and read.in_place != (branch is None):
        return (
            "the reading of your request is of "
            + ("a session in place" if read.in_place else "a new worktree")
            + " and the request released is of "
            + ("a new worktree" if read.in_place else "a session in place")
            + ", so there is nothing the operator was shown to start; ask again if the "
            "session is still wanted"
        )
    if read is not None and read.base_asked != base:
        return (
            f"the reading of your checkout is of the base {read.base_asked!r} and not of "
            f"{base!r}, the base released, so there is no commit the operator was shown to "
            "make the worktree from, and none is read after the approve; ask again if the "
            "session is still wanted"
        )
    if read is None or cwd is None or read.directory != cwd:
        if read is None or cwd is None:
            return (
                "there is no reading of your checkout to plan from -- none was taken, "
                "or an edit of the request on the operator's row replaced it and its "
                "reading has not landed -- so there is no worktree the operator was "
                "shown to make, and no checkout is read after the approve; ask again "
                "if the session is still wanted"
            )
        return (
            f"the reading of your checkout is of {read.directory} and not of {cwd}, "
            "the checkout released, so there is no worktree the operator was shown to "
            "make from it, and no checkout is read after the approve; ask again if the "
            "session is still wanted"
        )
    plan = launcher.plan_launch(read, branch, launcher.UNFINISHED.snapshot())
    if isinstance(plan, launcher.WorktreeHeld):
        return _no_worktree(plan)
    if checkout == launchrequest.CLONE:
        # The released call asks for a separate clone, of the source the park located
        # (read from what it kept, since no git runs here): a clone of anything else, or
        # of a read taken for a session in place, is no plan.
        source = (
            _clone_source(plan.main_root, known=True) if isinstance(plan, NewWorktree) else None
        )
        if source is None or not isinstance(plan, NewWorktree):
            return (
                "the request asks for a separate clone of pptmstr's own repository, and "
                "the repository the operator was shown is not that one, or pptmstr's own "
                "location was not read when it parked, so nothing was launched; ask again "
                "if the session is still wanted"
            )
        plan = launcher.plan_clone(plan, source)
    state.request_plans[request_id] = plan
    return launchrequest.planned_for(plan)


async def _launch_from_request(
    state: AppState, request: launchrequest.Request
) -> launchrequest.Outcome:
    """
    Start the session ``request`` asks for, and answer once the pool has it or
    something refused it. ``AgentSession.launch_requested`` for every session
    ``_start_launch`` builds, so it runs on the asyncio thread, inside the
    requester's own call.

    Everything the bus handler can decide without the shell it decides first:
    the operator's seen stamp, the arguments, the requester's node, rung and
    directory (``bus.request_session``). What is left needs this window: the
    model against its catalog, the template against what it has loaded, and
    the worktree ``_plan_requested`` planned before the handler recorded the
    request, which is the one ``request.json`` names (no git runs here, but for
    a session in place, whose ``worktree.detect`` is asked again,
    ``_in_place_release_hold``). A request with no such plan, or a plan that is not
    the recorded one, is refused.

    Then the launch every surface makes (``_go``): containment checks, the
    worktree made, the brief seeded for a team, the pool. **The answer is the
    pool's, not the announce's**: a pool at its cap holds a session for as long
    as other sessions live, and the requester's turn is not held for that. No
    launcher draft is involved, so nothing is handed to New Task either way.
    """
    asked, requester = request.asked, request.requester
    # Taken before anything can refuse, so no refusal leaves them behind. The
    # plan is the one the handler recorded, made once by ``_plan_requested`` and
    # not again: a launch that made any other worktree than ``request.json``
    # names would leave the count judging the wrong repository.
    state.request_reads.pop(request.id, None)
    shown_rules = state.request_rules.pop(request.id, None)
    plan = state.request_plans.pop(request.id, None)
    if launchrequest.checkout_of(requester, asked) is None:
        return launchrequest.Refused("the requesting session has no recorded directory")
    if state.pool is None:
        return launchrequest.Refused("there is no session pool to start it in")
    if state.fake:
        return launchrequest.Refused("--fake makes no worktrees, so it starts no requested session")
    model = asked.model or model_catalog.DEFAULT_MODEL
    if asked.model is not None and asked.model not in state.catalog.models:
        offered = ", ".join(state.catalog.models)
        return launchrequest.Refused(f"model {asked.model!r} is not one offered here: {offered}")
    shape = templates.by_name(asked.template) if asked.template else templates.SOLO
    if shape is None:
        return launchrequest.Refused(f"template {asked.template!r} is not one this window has")
    if plan is None or launchrequest.planned_for(plan) != request.planned:
        return launchrequest.Refused(
            "the worktree this request records is not the one planned for its launch"
        )
    # Asked again of the rung as released, which an operator's edit may have
    # raised since the park asked it.
    if isinstance(plan, InPlace):
        # No snapshot holds a directory still, so what it is and what it holds are read
        # again here, as late as this side can, before the rung is judged on them.
        changed = await asyncio.to_thread(_in_place_release_hold, plan, shown_rules)
        if changed is not None:
            return launchrequest.Refused(changed)
        own = await asyncio.to_thread(_own_in_place_refusal, asked.policy, plan)
        if own is None:
            own = await asyncio.to_thread(_untrusted_refusal, asked.policy, plan.directory)
    elif isinstance(plan, NewClone):
        # The clone is the one way past the own-repository hold, and only when its
        # source is still pptmstr's own, and when the call released asks for it.
        own = await asyncio.to_thread(_clone_refusal, plan)
        if own is None and asked.checkout != launchrequest.CLONE:
            own = "the plan is a separate clone and the request released does not ask for one"
        if own is None and not request.approval.edited:
            # The gate takes ``checkout`` out of a requester's call, so a clone that
            # arrives unedited is one the operator did not set.
            own = (
                "the plan is a separate clone, which only the operator's own edit of the "
                "call asks for, and the call was released as the requester wrote it"
            )
    else:
        own = await asyncio.to_thread(_own_repository_refusal, asked.policy, plan.main_root)
    if own is not None:
        return launchrequest.Refused(own)
    # The shell's own refusals of a link, asked here rather than left to
    # ``_start_launch``, whose words name the link: one the operator added is
    # said to the requester without its name, its peer or why.
    for each in request.links:
        unlinkable = link_form.shell_refusal(
            each.link.charter, channel_log.CHARTER_CHARS, state.channels_unlisted
        )
        if unlinkable is None:
            continue
        LOG.warn(
            "app",
            f"request {request.id} started nothing: #{each.link.name} (with "
            f"{each.link.peer}) could not be linked: {unlinkable}",
        )
        if each.said is None:
            return launchrequest.Refused(launchrequest.OPERATORS_LINK)
        return launchrequest.Refused(f"#{each.link.name} could not be linked: {unlinkable}")
    started_in = plan.directory if isinstance(plan, InPlace) else plan.path
    session_base = await asyncio.to_thread(tree.session_base, started_in)
    spec = launchrequest.spec_for(
        asked,
        requester,
        plan,
        model=model,
        session_base=session_base,
        containment=sandbox.containment_settings(),
        setting_cap=state.settings.subagent_cap,
        links=request.links,
    )
    LOG.info(
        "app",
        f"{requester.node[0]} asked for a session "
        + (f"in {plan.directory}" if isinstance(plan, InPlace) else f"on {plan.branch}")
        + f" and the operator approved it (request {request.id})",
    )
    outcome = await _go(state, spec, shape, REQUEST_ORIGIN)
    match outcome:
        case LaunchStarted(session_id=session_id):
            if isinstance(plan, InPlace):
                return launchrequest.LaunchedInPlace(session_id, plan.directory)
            if isinstance(plan, NewClone):
                return launchrequest.LaunchedClone(
                    session_id, plan.path, plan.branch, plan.base, plan.source
                )
            return launchrequest.Launched(session_id, plan.path, plan.branch, plan.base)
        case LaunchRefused(reason=reason):
            return launchrequest.Refused(reason)
        case LaunchHeldOnChanges(reason=reason):
            return launchrequest.Held(reason)
        case _:
            assert_never(outcome)


def _in_place_release_hold(plan: InPlace, shown: ProjectRules | None) -> str | None:
    """
    Why a session in place may no longer start in ``plan``'s directory now the
    operator has approved, or None: the directory as ``_in_place_directory_hold`` sees
    it, what git places it as (``worktree.detect`` again, inside ``worktree.untrusted``,
    which must be what the row showed), and its project settings as
    ``_in_place_project_reading`` reads them, all again. **Blocking**, so for a worker.

    The layout is what the sandbox's reach is made from: a linked worktree's session
    may write the git directory its ``.git`` pointer names, and a requester that could
    write the directory can plant that pointer between the park and the approve. Only
    ``detect`` is run, as at the park; the ``HEAD`` shown is a fact and is not compared.

    The settings must carry the rules ``shown``, the ones read at park and listed on the
    row (``AppState.request_rules``): a reading that parses is not enough, since rules
    removed since then would launch unseen. None, a park that kept no rules, is refused
    too, since there is nothing the operator was shown to compare with. This closes the
    window up to here and not the one to the CLI's own read.
    """
    directory = plan.directory
    held = _directory_held(directory)
    if held is not None:
        return f"{held[0]}, now that the request is approved, so nothing was started"
    layout = _untrusted(worktree.detect, directory)
    if layout != plan.layout:
        return (
            f"git places {directory} as {layout!r}, and placed it as {plan.layout!r} when "
            "the request parked, so nothing was started"
        )
    reading = _in_place_project_reading(directory)
    if isinstance(reading, str):
        return f"{reading} (read again at the launch), so nothing was started"
    if shown is None:
        return (
            f"the project settings of {directory} were not kept when the request parked, "
            "so there are no rules the operator was shown to launch on, and nothing was "
            "started"
        )
    if reading != shown:
        return (
            f"the project settings of {directory} carry other rules now than the ones the "
            f"operator was shown: {_rules_said(shown)} then, {_rules_said(reading)} now; so "
            "nothing was started"
        )
    return None


def _rules_said(rules: ProjectRules) -> str:
    """
    ``rules`` in a few words for a refusal: each rule with its kind and file, or none.
    """
    each = [f"ask {text} ({path})" for path, text in rules.ask] + [
        f"deny {text} ({path})" for path, text in rules.deny
    ]
    return ", ".join(each) if each else "no rules"


async def _recorded(state: AppState, spec: LaunchSpec) -> sessionfile.SessionFile | None:
    """
    The file of the session ``spec`` resumes, read once for everything a resume
    takes from it (``_recorded_title``, ``_last_ran``), or None.

    Read on a worker, as everything else a resume reads before it starts is.
    None for a launch that resumes nothing, under ``--fake`` (which writes no
    files), and for a file that is absent or unreadable.
    """
    if spec.resume is None or state.fake:
        return None
    found = await asyncio.to_thread(sessionfile.read, spec.resume)
    return found if isinstance(found, sessionfile.SessionFile) else None


def _recorded_title(spec: LaunchSpec, recorded: sessionfile.SessionFile | None) -> LaunchSpec:
    """
    ``spec`` under the task its session's file recorded, when ``spec`` resumes a
    session and has only a label for a title; ``spec`` itself otherwise.

    A resume pressed in New Task knows the session by a row of the CLI's
    listing, which carries a summary of the conversation and no task
    (``LauncherState.resumed``), and the announce puts the spec's title on the
    card. For a session this application ran before and no longer shows -- one
    removed from the fleet in an earlier run -- the file is the one place the
    task still is.

    A file that is absent, unreadable or records no task leaves the label
    standing: the card then says its title is no task, and Fork and Retry
    refuse it. A title that is a task is never replaced.
    """
    if recorded is None or not spec.task_is_label or not recorded.task.strip():
        return spec
    return dataclasses.replace(spec, task=recorded.task, task_is_label=False)


def _last_ran(recorded: sessionfile.SessionFile | None) -> LastRan | None:
    """
    What the resumed session was gated and contained by on its last run, as its
    file says, or None where there is no file or it states no rung: with nothing
    recorded there is no change to tell the session of
    (``driver.mode_change_notice``). The rung is the file's last word on it,
    which ``fleetsync.gate_changed`` keeps current through a run as well as at
    its start.
    """
    if recorded is None or not isinstance(recorded.policy, Policy):
        return None
    return LastRan(recorded.policy, recorded.contained, recorded.cwd or None)


def _note_started(state: AppState, spec: LaunchSpec, session: AgentSession) -> None:
    """
    A run reached the CLI and was handed its opening text: say in the session's
    file what it was started with (``fleetsync.launched``), and keep the text as
    the last thing this window sent the session.

    ``AgentSession.on_started`` for every session ``_launch`` builds, so it runs
    on the asyncio thread, once per run. The gate is the session's own at this
    moment and not the spec's: it can have been moved between the launch and
    the connect, and the file says what the run is under. Read and queued
    under ``AppState.gate_writes``, so a move made on the draw thread is queued
    wholly before this or wholly after it and the later value is the gate's.
    """
    # A restart's opening is pptmstr's notice: the operator sent nothing, and
    # what they last sent stays the last thing sent.
    if not isinstance(spec.message, Restart):
        state.last_sent[session.session_id] = spec.task if spec.message is None else spec.message
    with state.gate_writes:
        state.fleet_writer.submit(
            fleetsync.launched(
                spec,
                session.session_id,
                session.policy,
                session_details.is_contained(session.containment),
                time.time(),
                subagent_cap=session.subagent_cap,
            )
        )


def _launch_ended(
    future: concurrent.futures.Future[LaunchOutcome],
) -> LaunchRefused | LaunchHeldOnChanges | None:
    """
    Why a finished launch started no session, or None when it started one.

    Total over the three ways a future ends. ``_go`` turns its own exceptions into a
    ``LaunchRefused``, so the other two arms are a coroutine cancelled by the loop
    shutting down and anything that escaped regardless; neither is a session, and
    both are refusals. The outcome is handed on as its variant, not as its words:
    what the launcher does with it depends on which it is.
    """
    if future.cancelled():
        return LaunchRefused("the launch was cancelled before a session started")
    exc = future.exception()
    if exc is not None:
        return LaunchRefused(f"{type(exc).__name__}: {exc}")
    outcome = future.result()
    match outcome:
        case LaunchStarted():
            return None
        case LaunchRefused() | LaunchHeldOnChanges():
            return outcome
        case _:
            assert_never(outcome)


def _why_not_started(future: concurrent.futures.Future[LaunchOutcome]) -> str | None:
    """
    ``_launch_ended``'s words alone, or None for a launch that started a session.
    For saying and for tests; nothing decides on it.
    """
    ended = _launch_ended(future)
    return None if ended is None else ended.reason


def _reap_launches(state: AppState) -> None:
    """
    Read the outcome of every launch that has one, on the draw thread.

    This is the crossing, and it is the one ``Bridge.submit`` already provides: the
    concurrent future it returns "for cancellation and error reporting". The frame
    polls it rather than blocking on it. An intent through the store is the other
    road across and the wrong one here -- a launch that started nothing changes no
    fact the snapshot holds, and a launcher draft is presentation state the store
    deliberately does not own.

    A started launch is dropped and nothing else happens: the session is the pool's
    from there, and its node is where the operator sees it. A launch that started
    nothing goes to ``LauncherState.report_failure`` with its draft, or with None and
    the word for where it came from. The launcher is the surface for those too: it is
    the one place that reopens itself, and a relaunch that did nothing has no row, no
    node and no pane of its own to be shown in.

    A resume pressed from the resume form goes back to that session's form
    instead, with the form's draft (``ResumeForms.report_failure``): the text
    belongs on the surface that resumes that session, and New Task would offer
    a fresh one. Only when no such form exists any more is it the launcher's.

    **The list is shared with the asyncio thread and is not locked.** The loop only
    appends; this iterates a copy and removes the entries it has read, one at a time.
    Assigning a filtered list back instead would drop an entry appended between the
    copy and the assignment, which is a launch nobody ever reads.

    Costs a truth test on an empty list on every frame that has nothing in flight.
    """
    if not state.launches:
        return
    for entry in list(state.launches):
        if not entry.future.done():
            continue
        state.launches.remove(entry)
        if entry.press is not None:
            _press_settled(state, entry.press)
        ended = _launch_ended(entry.future)
        match ended:
            case None:
                continue
            case LaunchRefused(reason=reason):
                accept = False
            case LaunchHeldOnChanges(reason=reason):
                accept = True
            case _:
                assert_never(ended)
        if isinstance(ended, _Superseded):
            _not_done(state, reason)
            continue
        if entry.restarted is not None:
            _not_done(state, f"{entry.restarted}: {reason}")
            continue
        if entry.resumed is not None and _resume_failed(state, *entry.resumed, reason):
            continue
        state.launcher.report_failure(entry.draft, reason, entry.origin, accept_uncommitted=accept)


def _form_up(state: AppState, but: str | None = None) -> bool:
    """
    Whether one of the application's modals other than the "Not done" notice is
    up or has been asked for: New Task, a resume form, Details, a card menu's
    question, or the settings dialog. ``but`` names a session whose own resume
    form does not count.

    **What must not be opened over.** Every one of these is a popup opened at
    the root, and Dear ImGui holds one popup per level: opening a second closes
    the first, with whatever the operator was doing in it. Last frame's values,
    which is what each modal's own flag is.
    """
    cards = state.cards
    resume = state.resume
    return (
        state.launcher.is_open
        or (resume.busy and resume.showing != but)
        or cards.details.node is not None
        or cards.confirming is not None
        or cards.gating is not None
        or cards.closing is not None
        or state.link.busy
        or state.pause.busy
        or state.charter.busy
        or state.settings_dialog.is_open
    )


def _resume_failed(state: AppState, session_id: str, draft: resume_form.Draft, reason: str) -> bool:
    """
    Tell the operator a resume pressed from the resume form started nothing, and
    put what they typed back on that session's form. False when no such form
    exists any more, and nothing was said.

    **At once when nothing else is up**: the form is asked for again with the
    reason over the message. **Otherwise by the "Not done" notice**, which
    waits for whatever is up to be put away (``_draw_not_done``). The refusal
    can arrive seconds after the press -- a contained resume reads the CLI's
    version first -- and by then the operator may be in New Task, Details,
    another session's form or a notice; reopening the form there would close
    what they are in (``_form_up``), and saying nothing would leave a card that
    stays closed for no reason on screen. The session's own form being up is
    neither case: the failure is drawn on it.
    """
    resume = state.resume
    if resume.on_screen(session_id):
        return resume.report_failure(session_id, draft, reason)
    in_the_way = _form_up(state) or bool(state.not_done)
    if not resume.report_failure(session_id, draft, reason, show=not in_the_way):
        return False
    if in_the_way:
        rec = state.store.snapshot().get((session_id, None))
        name = flat_line(rec.task).strip() if rec is not None else ""
        LOG.warn("app", f"the resume of {session_id} did not start: {reason}")
        _not_done(
            state,
            f"the resume of {name[:80] or session_id} did not start: {reason}. What you "
            f"typed is kept on its resume form: {session_menu.RESUME_LABEL} on its card.",
        )
    return True


def _seed_brief(
    session: AgentSession, shape: templates.WorkTemplate, *, scratch: bool = False
) -> None:
    """
    Write the launch text as the session's first premise, for a team.

    **This is where the premises already are.** The record that asked for a brief
    diagnoses the gap as *"the premises the operator means are not in project
    memory -- they are in the launch text box"*: that text reaches the lead as its
    first user message and reaches a worker through nothing but the lead choosing to
    re-express it. Writing it here is what makes it addressable, and it costs the
    operator no new habit -- they already typed it.

    Between construction and ``pool.submit``, which is the only window where the
    session id exists and nothing has spawned yet. ``submit`` announces, ``run``
    connects, and a worker cannot be told a path that was not set before either.

    Skipped for a solo session, which has no workers to seed, and skipped when the
    operator named a directory -- that is a session pointed at an existing brief,
    typically a fork inheriting its parent's, and seeding over it would bury the
    premises it was launched to continue.

    **Nothing is written for a resume.** Its text is the next message of a
    conversation and not the premises of one, and the directory this would
    write to is the session's own, since a resume keeps its id: the entry would
    be appended to the brief the session already has. A resumed team that was
    handed no directory is given that one when it exists (``brief.existing_dir``,
    which also finds one written under the legacy layout), so its workers are
    still told where the premises are whichever surface resumed it; when neither
    exists the session runs with no brief, as it did.

    ``scratch`` is ``--fake``'s: the brief is written under a new temporary
    directory and a resume looks for none, because that run writes nothing into
    the configuration directory and reads nothing a real run left there.

    A failure does not stop the launch. The work the operator asked for is worth
    more than the seeding of it, and the log says which happened rather than
    leaving a team quietly unbriefed.
    """
    if not shape.roles or session.brief or not session.task.strip():
        return
    if session.resume is not None:
        existing = (
            None if scratch else brief_mod.existing_dir(session.session_id, session.cwd or ".")
        )
        if existing is not None:
            session.brief = str(existing)
        return
    root = Path(tempfile.mkdtemp(prefix="pptmstr-fake-briefs-")) if scratch else None
    directory = brief_mod.session_dir(session.session_id, root)
    if directory is None:
        LOG.warn("app", f"no brief seeded: {session.session_id!r} is not a session id")
        return
    try:
        brief_mod.write_entry(directory, session.task)
    except OSError as exc:
        LOG.warn("app", f"no brief seeded ({exc}); workers will not be told one exists")
        return
    session.brief = str(directory)
    LOG.info("app", f"seeded brief at {directory}")


def _policy_of(state: AppState, node: NodeId | None) -> Policy | None:
    """
    The gate policy the session behind a node is answering with right now, or None
    if no session holds it.

    Read off the session and never off the record or the spec: it narrows when the
    phase ends, so any copy taken earlier describes a session that has already
    moved. One dict lookup on the draw thread, in the same class as the pool counts
    the status bar reads -- the attribute is monotone and written as a whole
    constant, so a torn schedule can only show the wider value one frame longer.
    """
    pool = state.pool
    if pool is None or node is None:
        return None
    session = pool.session_for(node)
    return None if session is None else session.policy


def _revoke_policy(state: AppState, node: NodeId | None) -> None:
    """
    Narrow a session to ``STRICT`` and restart it there (``_restart_as``): the
    brake, on HEALTH and the card menu.

    Called straight from the draw thread instead of through the Bridge, so the
    live narrow lands in the press's own frame and not one hop later. A node no
    session holds is passed over without a word, as the brake has always been.
    """
    pool = state.pool
    if pool is None or node is None or pool.session_for(node) is None:
        return
    _restart_as(state, node, Policy.STRICT)


def _note_gate(state: AppState, node: NodeId, session: AgentSession) -> None:
    """
    Say in the session's file that its gate is the one ``session`` holds now
    (``fleetsync.gate_changed``). Called with ``AppState.gate_writes`` held, by
    the two functions that move a gate.

    **Only for a session with a run.** The pool keeps the object of a session
    whose run ended by itself, and moving that object's gate moves nothing: no
    process is gated by it, and the next run is built from a spec. The file's
    gate is the rung the session last *ran* under, which a closed card and the
    resume form both show, so a move made after the run is not written.
    """
    pool = state.pool
    if pool is None or not pool.has_run(node):
        return
    state.fleet_writer.submit(fleetsync.gate_changed(node[0], session.policy))


def _set_policy(state: AppState, node: NodeId, rung: Policy) -> None:
    """
    Restart a session at ``rung`` (``_restart_as``), for the card menu's gate
    row. On the draw thread, for ``_revoke_policy``'s reason, and called by the
    card menu outside every ImGui begin/end pair, which is what lets the menu
    say a refusal.
    """
    _restart_as(state, node, rung)


def _running_of(session: AgentSession) -> launcher.Running | None:
    """
    The live session's facts as ``launcher.restart_spec`` takes them, or None
    for a session with no directory of its own to restart in.

    **Read before anything moves the gate.** ``policy`` and ``contained`` are
    what the restart's notice compares the new level against, and a narrowing
    sets the lower level live first: read after it, the notice would say the
    mode did not change, and would drop the narrowing's "wait".

    A session constructed with no directory ran in whatever directory this
    process had, and restarting it in this process's directory now is the
    defect ``restart_spec`` exists to rule out, so it is not restarted.
    """
    if session.cwd is None:
        return None
    return launcher.Running(
        session_id=session.session_id,
        task=session.task,
        task_is_label=session.task_is_label,
        model=session.model,
        cwd=session.cwd,
        session_base=session.session_base,
        template=session.template.name,
        brief=session.brief,
        effort=session.effort,
        subagent_cap=session.subagent_cap,
        policy=session.policy,
        contained=session.contained,
        request_refusal_set=session.request_refusal is not None,
    )


def _restart_as(state: AppState, node: NodeId, level: Policy) -> None:
    """
    Move a session to ``level`` by ending its process and resuming it there
    (planning/2026-11-25-a-mode-change-is-a-restart.md, B3), or say why not
    (``_not_done``).

    **A narrowing is in force before this returns** (R4a). The lower level is
    set live on the running process first -- a narrowing cannot raise -- and
    written to the session's file, and only then is the restart asked for. The
    restart can take seconds to bite (a sandboxed spec reads the CLI's version
    first, up to ten), and the gate goes on judging calls through that wait.
    If the restart is then refused, the live narrow stands: the session keeps
    running at the lower level, is told so by its own notice
    (``AgentSession._tell_policy``), and the operator is told the restart did
    not happen.

    **A widening moves nothing live.** ``launcher.refusal_for`` is asked first
    for a level that needs the sandbox: the part of the trust decision that can
    be answered on this thread, a directory inside pptmstr's own checkout that
    the operator has not trusted. A refusal there, or one by ``_go`` -- whose
    ``_start_launch`` asks the whole decision, the walk included, before the
    pool ends anything -- leaves the running process at its level.

    The restart is ``restart_spec`` through ``_launch``, so it passes every
    check a launch passes, and ``SessionPool.submit`` holds the successor
    unannounced behind the run it ends.

    **The last press is the one in force.** Each press is counted
    (``AppState.restart_counts``), and a restart reaches the pool only if no
    later press has been made by then (``_start_launch``). A move is measured
    from the level last asked for (``_asked_level``): the pending restart's
    while one is in flight, the session's otherwise. So a press to the level
    the session is running at, made while a restart elsewhere is pending, calls
    that restart off and restarts nothing -- the brake on a session widened
    from the lowest level is that -- and a press to the pending level again
    asks for nothing new. A press this refuses outright (no session, no
    directory) is no mode change and supersedes nothing.

    **Only a session with a run is restarted.** The pool keeps the object of a
    session whose run ended by itself, and a restart of that would resume a
    session nobody asked to resume. Its object's gate is moved as it always
    was and its file is not written (``_note_gate``); the resume form is how
    it runs again.

    Run with ``restart_lock`` held throughout, so the session read here is the
    one the pool holds after any submit the loop has made, and no submit lands
    between that read and the count it is measured against.
    """
    with state.restart_lock:
        _restart_locked(state, node, level)


def _restart_locked(state: AppState, node: NodeId, level: Policy) -> None:
    """``_restart_as`` with ``restart_lock`` held."""
    pool = state.pool
    session = None if pool is None else pool.session_for(node)
    if pool is None or session is None:
        _not_done(state, f"the gate was not moved to {level.value}: {session_menu.NOT_HELD}")
        return
    sid = node[0]
    before = session.policy
    pending = state.pending_restarts.get(sid)
    if level is (before if pending is None else pending.level):
        return
    if not pool.has_run(node):
        _supersede(state, sid)
        _move_unrun(state, node, session, level)
        return
    running = _running_of(session)
    narrowing = tuple(Policy).index(level) < tuple(Policy).index(before)
    if not narrowing and level is not before and requires_containment(level):
        refusal = launcher.refusal_for(session.cwd or ".", named="this session's directory")
        if refusal is not None:
            LOG.warn("app", f"{node[0]} was not moved to {level.value}: {refusal}")
            _not_done(state, f"the gate was not moved to {level.value}: {refusal}")
            return
    press = _supersede(state, sid)
    if level is before:
        # Only a pending restart makes this a move at all (above): calling it
        # off is the whole of it, and the process has not left this level.
        assert pending is not None
        LOG.info(
            "app",
            f"{sid}: the restart under {pending.level.value} is called off; "
            f"it stays at {before.value}",
        )
        return
    if narrowing:
        with state.gate_writes:
            session.set_policy(level)
            LOG.info("app", f"{node[0]}: gate narrowed live from {before.value} to {level.value}")
            _note_gate(state, node, session)
    if running is None:
        said = _not_restarted(level, narrowing)
        LOG.warn("app", f"{node[0]}: {said}: it has no recorded directory")
        _not_done(state, f"{said}: this session has no recorded directory to restart in")
        return
    spec = launcher.restart_spec(
        running, level, recorded_from_request=launcher.recorded_from_request(running.session_id)
    )
    LOG.info("app", f"{node[0]}: restarting from {before.value} under {level.value}")
    state.pending_restarts[sid] = _PendingRestart(press, level)
    _launch(
        state,
        spec,
        origin="restart",
        restarted=_not_restarted(level, narrowing),
        press=(sid, press),
    )


def _supersede(state: AppState, session_id: str) -> int:
    """
    Count a mode change of ``session_id``: every restart of it still on its
    way to the pool is superseded, and none is pending. Returns this press's
    count. With ``restart_lock`` held.
    """
    count = state.restart_counts.get(session_id, 0) + 1
    state.restart_counts[session_id] = count
    state.pending_restarts.pop(session_id, None)
    return count


def _press_settled(state: AppState, press: tuple[str, int]) -> None:
    """
    A restart's outcome has been read: it is in the pool or refused, and not
    pending, unless a later press has replaced it as the pending one.
    """
    session_id, count = press
    with state.restart_lock:
        pending = state.pending_restarts.get(session_id)
        if pending is not None and pending.count == count:
            del state.pending_restarts[session_id]


def _pending_restart(state: AppState, node: NodeId) -> Policy | None:
    """
    The level a restart of ``node``'s session pressed and not yet read back
    is going to, or None: what HEALTH and the card show as "restarting under"
    and measure their gate rows from. One dict read on the draw thread.
    """
    pending = state.pending_restarts.get(node[0])
    return None if pending is None else pending.level


def _not_restarted(level: Policy, narrowing: bool) -> str:
    """
    What a refused restart is said as, ahead of the reason. After a narrowing
    the live narrow stands, and the sentence says so, since the operator's
    next question is whether the brake held.
    """
    if narrowing:
        return (
            f"the session was not restarted under {level.value}; its gate is "
            f"{level.value} live, and its briefing still describes the mode it left"
        )
    return f"the session was not restarted under {level.value}, and its gate did not move"


def _move_unrun(state: AppState, node: NodeId, session: AgentSession, level: Policy) -> None:
    """
    Move the gate of a session object no run is behind: live, because there is
    no process to restart. Not written to its file, for ``_note_gate``'s reason.

    **Said on success too**, as ``UNRUN_MOVED``: the row pressed said
    "restarts", and nothing was restarted, so the operator is told what
    happened instead, as a refused restart is.
    """
    with state.gate_writes:
        try:
            session.set_policy(level)
        except UncontainedAutonomy as exc:
            LOG.warn("app", f"{node[0]} was not moved to {level.value}: {exc}")
            _not_done(state, f"the gate was not moved to {level.value}: {exc}")
            return
    LOG.info("app", f"{node[0]}: gate moved to {level.value} on a session with no run")
    _not_done(state, UNRUN_MOVED.format(level=level.value))


# What ``_move_unrun`` says when it has moved the gate.
UNRUN_MOVED = (
    "the session was not restarted: its run has already ended, so there was no "
    "process to restart. Its gate here is {level}; the resume form is how it runs again"
)


def _relaxed_count(state: AppState) -> int:
    """
    How many live sessions are running under something other than ``STRICT``.

    ``list()`` rather than a walk of the values: the pool is mutated on the asyncio
    thread, and the copy completes without yielding to it where a loop over the view
    can be interrupted mid-iteration.
    """
    pool = state.pool
    if pool is None:
        return 0
    return sum(1 for s in list(pool.sessions.values()) if s.policy is not Policy.STRICT)


def _session_action(state: AppState, coro_factory: Callable[[SessionPool], object]) -> None:
    """Run a pool operation on the asyncio thread."""
    pool = state.pool
    if pool is None:
        return
    state.bridge.submit(coro_factory(pool))  # type: ignore[arg-type]


# What the session controls do, once each. Every surface that offers one of these
# -- HEALTH, the failure row and the composer in NEEDS YOU, the SESSION pane, a
# card's menu -- is handed these functions, so no two of them can come to differ.


def _interrupt(state: AppState, node: NodeId) -> None:
    _session_action(state, lambda p: p.interrupt(node))


def _reconnect(state: AppState, node: NodeId, name: str) -> None:
    """
    The health card's reconnect press: ask the session holding ``node`` to
    reconnect its admitted connector ``name`` (``AgentSession.reconnect_connector``,
    which refuses any other name). The operator's act only; no tool reaches it.
    """

    async def ask(pool: SessionPool) -> None:
        session = pool.session_for(node)
        refused = (
            "no session holds it" if session is None else await session.reconnect_connector(name)
        )
        if refused is not None:
            LOG.warn("connector", f"{name}: not reconnected: {refused}")
            # Onto the card's note of the press; ``ReconnectAsks`` locks the write
            # against the draw thread's read.
            state.reconnect_asks.refused(node, name, refused)

    _session_action(state, ask)


def _close(state: AppState, node: NodeId) -> None:
    """
    Close a session: end its run through the pool, which reports the end.

    **A session that failed and has no run left is closed in the store
    instead** (``intents.FailedSessionClosed``). The pool has nothing to end
    for it and would report nothing, and its root would stay in FAILED, which
    is an end a later message undoes and so one the session can never leave the
    fleet from. Whether a run is left is the pool's answer, read here at the
    click (``SessionPool.has_run``), and the intent carries it.

    The pool is not asked to close that one as well: it would find only the
    ended session object, and a resume of the session racing this would be the
    run it ended.
    """
    pool = state.pool
    snap = state.frame_snap
    root = None if snap is None else snap.get((node[0], None))
    if (
        pool is not None
        and root is not None
        and root.state is AgentState.FAILED
        and not pool.has_run(node)
    ):
        state.bridge.emit(FailedSessionClosed((node[0], None), run_held=False))
        return
    _session_action(state, lambda p: p.close(node))


def _detach(state: AppState, node: NodeId) -> None:
    """
    Take an ended session off the fleet: its card goes, and its file says so,
    so that it is not recalled at the next start. Nothing is deleted.

    **The pool is asked first, and with a run under the id nothing is asked of
    the store.** The store's own rule covers what a snapshot holds -- every
    agent of the session ended for good, nothing owed -- and a snapshot does not
    hold whether a process is attached: a session that failed keeps its client,
    and one being relaunched is announced only when the run before it has gone.
    The store's answer comes back as an effect (``_note_detach``), and the file
    is written from the step that took the session off (``fleetsync.changes``).
    """
    pool = state.pool
    if pool is not None and pool.has_run(node):
        _not_done(state, f"not removed from the fleet: {session_menu.RUN_ATTACHED}")
        return
    state.bridge.emit(SessionDetached(node[0]))


def _from_a_label(state: AppState, spec: LaunchSpec, what: str) -> bool:
    """
    Whether ``spec`` would open a new session with a title for a prompt, having
    said so if it would (``_not_done``).

    Fork and Retry start ``LaunchSpec.from_record``, whose prompt is the
    record's task, and for a session whose original task nothing recorded that
    is the CLI's label for the conversation (``AgentRecord.titled_by_label``):
    a paid session instructed by a summary, in one click. Asked here, of the
    spec, because these two functions are what every surface is handed -- a
    card's menu greys the item first, and the failure row and HEALTH's footer
    hand a spec over with nothing asked of the record.
    """
    if not spec.task_is_label:
        return False
    _not_done(state, f"not {what}: {session_menu.TASK_NOT_RECORDED}")
    return True


FORK_GRANTS_REFUSED = "not forked: a fork starts with no grants armed"


def _fork(state: AppState, spec: LaunchSpec) -> None:
    """
    Start a new session from another's record (``LaunchSpec.from_record``).

    **A fork carrying grants is refused, not launched without them.** A grant
    is armed for one session by the operator who saw it, and a fork is a new
    session nobody has armed anything for, so ``from_record`` leaves grants
    out. A spec that arrives here with some was built by a surface that broke
    that rule; emptying them would launch something other than what that
    surface showed, so nothing starts and the operator is told. A fork that
    needs grants is a New Task, where they are typed and shown.
    """
    if spec.grants:
        LOG.error("app", f"refused a fork carrying {len(spec.grants)} grant(s) in {spec.cwd}")
        _not_done(state, FORK_GRANTS_REFUSED)
        return
    if not _from_a_label(state, spec, "forked"):
        _launch(state, spec, origin="fork")


def _fork_of(state: AppState, node: NodeId | None, spec: LaunchSpec) -> None:
    """
    Fork the session behind ``node``, for a surface that builds the spec from
    the record without asking anything of it (HEALTH).

    Not from a card whose title is only the CLI's label for the conversation,
    or is empty (``session_menu.task_missing``): that string is no prompt, and
    this would start a paid session with it in one click. The card's own menu
    greys the item for the same reason; here it is said after the press. The
    record is asked as well as the spec (``_from_a_label``) because an empty
    task is a fact about the record that no spec says.
    """
    snap = state.frame_snap
    root = None if snap is None or node is None else snap.get((node[0], None))
    if root is not None and session_menu.task_missing(root):
        _not_done(state, f"not forked: {session_menu.TASK_NOT_RECORDED}")
        return
    _fork(state, spec)


RELAUNCH_GRANTS_REFUSED = "not relaunched: a relaunch starts with no grants armed"


def _relaunch(state: AppState, spec: LaunchSpec) -> None:
    """
    Start a session again from its record (Retry, ``LaunchSpec.from_record``).

    **A relaunch carrying grants is refused, not launched without them**, as a
    fork is (``_fork``). Grants are re-reviewed before they are armed again, so
    a relaunch arms none of its own accord: the resume form shows them again,
    and a fresh launch types them. A spec that arrives here with some was built
    by a surface that broke that rule, so nothing starts and the operator is
    told.
    """
    if spec.grants:
        LOG.error("app", f"refused a relaunch carrying {len(spec.grants)} grant(s) in {spec.cwd}")
        _not_done(state, RELAUNCH_GRANTS_REFUSED)
        return
    if not _from_a_label(state, spec, "relaunched"):
        _launch(state, spec, origin="relaunch")


def _dismiss(state: AppState, node: NodeId) -> None:
    state.bridge.emit(FailureAcknowledged(node))


NOT_CONNECTED = receipt_line(Receipt.NOT_SENT, "the session is not connected")
"""
Why a message the pool had no connected session for is back in the box: the
receipt a prompt with a line would have had (``Receipt.NOT_SENT``).
"""


def _send(state: AppState, node: NodeId, text: str) -> None:
    """
    Send a session the operator's message, and note it in the session's file as
    the last thing they sent it (``fleetsync.sent``).

    **Noted only once a client has taken the text** (``AgentSession.send``'s
    ``on_handed``). A session that has not connected, one whose run is over,
    and a relaunch held behind a run that is still ending all drop the text,
    and the last of them does it under a row that reads live. One the session's
    outbox holds behind a notice of pptmstr's is noted when it is handed over,
    and never if the run ends first, when its transcript says it was not sent.
    A hand-over that raised is not noted either. The message box of the resume
    form opens with what is noted here, one press from being sent again.

    **A dropped message comes back to the box** (``ComposeState.give_back``),
    read from the send's answer a frame later (``_read_sends``), or at once
    with no pool to send it. One the session wrote a line for and then did not
    deliver comes back through its transcript (``ComposeState.settle``).

    On the asyncio thread, at the hand-over, as the send is.
    """

    def handed() -> None:
        state.last_sent[node[0]] = text
        state.fleet_writer.submit(fleetsync.sent(node[0], text, time.time()))

    pool = state.pool
    if pool is None:
        state.compose.give_back(node, text, NOT_CONNECTED)
        return
    state.sends.append((node, text, state.bridge.submit(pool.send(node, text, on_handed=handed))))


def _read_sends(state: AppState) -> None:
    """
    Read the answers of the sends that have one, and give a dropped message
    back to its box. One that raised was given back by its session, which
    wrote its line, and the rest went or are held.
    """
    waiting = []
    for node, text, future in state.sends:
        if not future.done():
            waiting.append((node, text, future))
        elif not future.cancelled() and future.exception() is None:
            if future.result() is Sent.DROPPED:
                state.compose.give_back(node, text, NOT_CONNECTED)
    state.sends = waiting


def _open_resume(state: AppState, rec: AgentRecord, rung: Policy | None = None) -> None:
    """
    Open the resume form for a card's session: the menu's "Resume…", and with
    ``rung`` its "Resume as …" and "Continue as …". Nothing is started from
    here; the form's own button is the step that resumes. **The one way the
    form opens**: a session picked in New Task's session list is resumed by New
    Task (``_launcher_pressed``).

    What the form shows as facts is read here, once, from whichever of two
    places knows the session:

    - **A closed card** (``AgentRecord.recalled``): its session file's account,
      which the recall worker put on the record. Nothing is read from disk on
      this thread. A field the file did not have is given as not known and
      never as the record field's default: no team recorded is
      ``resume_form.UnknownTeam`` and not solo, no gate is
      ``sessionfile.UnknownPolicy`` and not strict, and a title that is only
      the CLI's label for the conversation is passed as a label
      (``AgentRecord.titled_by_label``), so the resume announces the session
      under the title its card has and still says it is no task.
    - **A session this window ran**: its record, the session object for the
      gate, containment and cap it holds now, and the last text this window
      sent it (``AppState.last_sent``).

    The gate the form opens on is strict unless ``rung`` names one, whatever
    the session last ran under (``ResumeForms.open_for``).
    """
    session_id = rec.node_id[0]
    recalled = rec.recalled
    # A team this run does not have is the form's to ask about, never solo
    # (the templates record's R10).
    template: str | None | resume_form.UnknownTeam = (
        resume_form.UnknownTeam()
        if rec.template is None
        else (
            rec.template
            if templates.by_name(rec.template) is not None
            else resume_form.UnknownTeam(recorded=rec.template)
        )
    )
    policy: Policy | sessionfile.UnknownPolicy
    if recalled is not None:
        policy = recalled.policy or sessionfile.UnknownPolicy()
        contained = recalled.contained is True
        cap = recalled.subagent_cap
        last = recalled.last_message
    else:
        held = _held(state, rec.node_id)
        session = state.ran.get(session_id)
        policy = rec.policy if held is None else held.policy
        contained = held is not None and held.contained
        cap = None if session is None else session.subagent_cap
        last = state.last_sent.get(session_id)
    state.resume.open_for(
        session_id=session_id,
        cwd=rec.cwd or "",
        task=rec.task,
        task_is_label=rec.titled_by_label,
        template=template,
        policy=policy,
        contained=contained,
        model=rec.model,
        effort=rec.effort,
        subagent_cap=cap,
        brief=rec.brief,
        last_message=last,
        as_policy=rung,
    )


def _launcher_pressed(state: AppState, spec: LaunchSpec, draft: launcher.Draft) -> None:
    """
    New Task's launch button: hand its spec to ``_launch`` with the draft a
    failure is returned to. A new session's spec goes as it is.

    **A resume's is given the title its card has.** New Task builds a resume
    from a row of the CLI's listing, so its spec is titled by the CLI's label
    for the conversation (``LauncherState.resumed``). The announce replaces the
    session's record with one carrying the spec's title, so for a session the
    store has a record of -- on the fleet, live or closed, or removed from it
    in this window -- the label would rename the card. The record's own task
    goes instead, with the record's word on whether it is one. A session the
    store has no record of keeps the label here, and ``_launch`` asks its file.

    The message, the directory, the gate and everything chosen in New Task are
    the spec's and are not touched: both surfaces that resume build their spec
    through ``launcher.resume_spec``, and this is the same ``_launch``.
    """
    if spec.resume is not None:
        rec = state.store.snapshot().get((spec.resume, None))
        if rec is not None:
            spec = dataclasses.replace(spec, task=rec.task, task_is_label=rec.titled_by_label)
    _launch(state, spec, draft)


def _resume_pressed(state: AppState, pressed: resume_form.Launch) -> None:
    """
    The resume form's button: hand its spec to ``_launch``, with the session and
    the draft a failure is returned to.

    ``pressed.spec`` carries the typed text as ``message`` and the session's own
    task as ``task`` (``resume_form.press``), and nothing here rewrites either.
    """
    assert pressed.spec.resume is not None
    _launch(state, pressed.spec, origin="resume", resumed=(pressed.spec.resume, pressed.draft))


def _show_health(state: AppState, node: NodeId) -> None:
    """
    Bring HEALTH to a card's session: the cursor on that session, the layout that
    has the pane, and the pane in front of its tab-mates.

    HEALTH follows the cursor and is not pointed anywhere by itself, so moving
    the cursor is the whole of "to that session" -- what a click on the card
    does, through the same call. A session that owes something puts the cursor on
    what it owes, as that click would.
    """
    snap = state.frame_snap
    if snap is None:
        return
    state.focus.to_node(snap, (node[0], None), scope=focus_mod.Scope.SESSION)
    if hello_imgui.current_layout_name() != FOCUS:
        state.pending_layout = FOCUS
    state.pending_pane = panes.HEALTH.title


def _go_to_session(state: AppState, node: NodeId) -> None:
    """
    Bring a session to the front from a row that names it: the cursor on that
    session, through the call a click on its card makes, FOCUS, whose main
    space is the session's conversation (``_focus_layout``), and SESSION in
    front of whatever the operator has docked beside it there. A session that
    owes something puts the cursor on what it owes, as that click would, and
    the conversation follows the cursor.
    """
    snap = state.frame_snap
    if snap is None:
        return
    state.focus.to_node(snap, (node[0], None), scope=focus_mod.Scope.SESSION)
    if hello_imgui.current_layout_name() != FOCUS:
        state.pending_layout = FOCUS
    state.pending_pane = panes.SESSION.title


def _show_thread(state: AppState) -> None:
    """
    Bring DETAIL in front after a click on a card's channel line, which has
    already pointed the cursor at the link (``rail._tail``): DETAIL draws the
    link's thread, and in FOCUS it shares its space with HEALTH. The layout is
    left as it is, since both layouts dock DETAIL.
    """
    state.pending_pane = panes.DETAIL.title


def _show_owed(state: AppState) -> None:
    """
    Bring DETAIL in front after a click on a card's badge, which has already
    pointed the cursor at the obligation it announces (``rail._tail``) -- in
    FOCUS only, where DETAIL is the one place to act on it. In TRIAGE that place
    is the queue's row, which the cursor already opens, and DETAIL is left
    behind whatever the operator had in front.
    """
    if hello_imgui.current_layout_name() == FOCUS:
        state.pending_pane = panes.DETAIL.title


def _show_task(state: AppState, session_id: str, task_id: str) -> None:
    """
    Open a task's board row and bring BOARD in front, after a fleet search hit on
    that task has already pointed the cursor at its session
    (``fleet_find.choose``). BOARD follows the cursor, so the row is opened on the
    board it will draw next. The layout is left as it is: both layouts dock BOARD.
    """
    state.board.open_row(session_id, task_id)
    state.pending_pane = panes.BOARD.title


def _show_digest(state: AppState) -> None:
    """
    Bring DIGEST in front after a decision or command that has left the queue
    was chosen (``fleet_find.choose``), which has pointed the cursor at its
    session and kept the item for that session's history to reveal. DIGEST
    follows the cursor, so the history it draws next is that session's.
    """
    state.pending_pane = panes.DIGEST.title


def _resume_session(state: AppState, node: NodeId) -> None:
    """
    Open the resume form for the session a row names, as its card's
    "Resume…" does (``_open_resume``). Nothing for a session the store holds
    no root for: there is no card to resume from.
    """
    snap = state.frame_snap
    rec = None if snap is None else snap.get((node[0], None))
    if rec is not None:
        _open_resume(state, rec)


def _card_actions(state: AppState) -> session_menu.Actions:
    """
    What a card's menu calls: the functions the other surfaces are handed.
    """
    return session_menu.Actions(
        interrupt=lambda node: _interrupt(state, node),
        close=lambda node: _close(state, node),
        fork=lambda spec: _fork(state, spec),
        revoke_policy=lambda node: _revoke_policy(state, node),
        relaunch=lambda spec: _relaunch(state, spec),
        dismiss=lambda node: _dismiss(state, node),
        resume=lambda rec: _open_resume(state, rec),
        health=lambda node: _show_health(state, node),
        detach=lambda node: _detach(state, node),
        resume_as=lambda rec, rung: _open_resume(state, rec, rung),
        set_policy=lambda node, rung: _set_policy(state, node, rung),
        link=lambda rec: state.link.open_for(rec.node_id[0]),
        close_channel=lambda channel_id: _close_channel_pressed(state, channel_id),
        pause_link=lambda channel_id: state.pause.open_for(channel_id, state.frame_snap),
        lift_pause=lambda channel_id: lift_pause(state, channel_id),
        edit_charter=lambda channel_id: state.charter.open_for(channel_id, state.frame_snap),
    )


def lift_pause(state: AppState, channel_id: ChannelId) -> None:
    """
    A card's "Lift pause on #name": the operator lifts the link's pause in
    force, at the wall clock now. The store records the operator as the
    lifter, and does nothing where no pause is in force by the time it is
    applied (``intents.LinkPauseLifted``).
    """
    state.bridge.emit(LinkPauseLifted(channel_id, time.time()))


def _close_channel_pressed(state: AppState, channel_id: str) -> None:
    """A card's "Close channel #name": ``close_channel``, which says any refusal."""
    close_channel(state, channel_id)


def _card_wiring(state: AppState) -> session_menu.Wiring:
    """
    What the fleet pane draws card menus with: the actions, and the four
    things a menu asks that no record says.

    ``running`` is the pool's answer to "is a run attached to this session"
    (``SessionPool.has_run``), which is the shell's half of whether a card may
    leave the fleet and of what Close does to a failed one. With no pool there
    is no run. ``contained`` is ``_held``'s, the driver guard's notion.
    ``pending`` is a restart in flight (``_pending_restart``).
    """
    pool = state.pool

    def contained(node: NodeId) -> bool | None:
        held = _held(state, node)
        return None if held is None else held.contained

    return session_menu.Wiring(
        state=state.cards,
        actions=_card_actions(state),
        gate=lambda node: _policy_of(state, node),
        snap=state.frame_snap,
        running=lambda node: pool is not None and pool.has_run(node),
        contained=contained,
        pending=lambda node: _pending_restart(state, node),
    )


def _held(state: AppState, node: NodeId) -> session_details.Held | None:
    """
    What the session object behind a node says right now, for Details, or None
    when this window holds none for it: the fake driver's sessions, which are
    never in the pool, and a session recalled from its file, which this process
    has not run. Details reads the second from the record (``AgentRecord.recalled``)
    and says its facts are the session file's.

    The pool's session while it has one, and otherwise the last one it took
    under the id (``AppState.ran``): the object of a session closed in this
    window still says whether it was contained and where its transcript is.

    ``contained`` is the driver guard's notion and not "a settings string was
    given": a blank one is no containment (``session_details.is_contained``).
    """
    pool = state.pool
    session = None if pool is None else pool.session_for(node)
    running = session is not None
    if session is None:
        session = state.ran.get(node[0])
    if session is None:
        return None
    return session_details.Held(
        policy=session.policy,
        contained=session_details.is_contained(session.containment),
        transcript=session.transcript_path,
        running=running,
    )


def _draw_card_overlays(state: AppState) -> None:
    """
    The two modals a card's menu opens, at root level for the launcher's reason.

    The disk is read here and once: on the frame Details is asked for, for the
    node it was asked for (``session_details.look``). Everything else in the
    modal is rebuilt from the frame's snapshot.
    """
    snap = state.frame_snap
    if snap is None:
        return
    cards = state.cards
    session_menu.draw_confirm(cards, snap, _card_actions(state), lambda n: _policy_of(state, n))
    link_form.draw(
        state.link,
        snap,
        link=lambda name, members, charter: _link_pressed(state, name, members, charter),
        charter_cap=channel_log.CHARTER_CHARS,
        wrap=state.settings.wrap_inputs,
    )
    pause_form.draw(
        state.pause,
        snap,
        emit=state.bridge.emit,
        now=time.time,
        wrap=state.settings.wrap_inputs,
    )
    charter_form.draw(
        state.charter,
        snap,
        emit=state.bridge.emit,
        now=time.time,
        charter_cap=channel_log.CHARTER_CHARS,
        wrap=state.settings.wrap_inputs,
    )
    details = cards.details
    node = details.node
    if node is None:
        return
    held = _held(state, node)
    rec = snap.get(node)
    if details.looked is None and rec is not None:
        details.looked = session_details.look(rec, None if held is None else held.transcript)
    shown = session_details.view(
        snap,
        node,
        held=held,
        looked=details.looked,
        logging=board_logging(state),
        now=state.frame_now,
        wall_now=time.time(),
        # The root's, which is the only activity the writer is told of. Not
        # read for a recalled session: its row is its file's.
        last_active=state.fleet_writer.last_active(node[0]) if node[1] is None else None,
    )
    session_details.draw(details, shown)


# ``###`` keeps the window's identity whatever the words in front of it.
NOT_DONE_TITLE = "Not done###not-done"
_NOT_DONE_WIDTH = 520.0


def _draw_not_done(state: AppState) -> None:
    """
    What a card's control was asked to do and did not, until it is dismissed.

    A modal, at root level with the other things a card's menu opens. A refusal
    here is of something the operator pressed: the menu that offered it has
    closed, the card looks as it did, and a line in LOG is in a pane that is
    not resident. **It waits for any other modal to be put away** (``_form_up``):
    a refusal can arrive while the operator is in one -- a resume refused after
    its version read, a removal the store refused -- and a popup opened at the
    root closes the one already there. Enter or Escape dismisses, from the second frame on, for
    the reason a card's confirmation waits one (``MenuState.confirm_frames``).
    """
    if not state.not_done:
        state.not_done_frames = 0
        return
    if state.not_done_frames == 0:
        if _form_up(state):
            # Its turn comes when that is put away. Opened now it would close
            # it, and the lines lose nothing by waiting.
            return
        imgui.open_popup(NOT_DONE_TITLE)
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(_NOT_DONE_WIDTH, 0.0), imgui.ImVec2(_NOT_DONE_WIDTH, viewport.work_size.y)
    )
    opened, _ = imgui.begin_popup_modal(NOT_DONE_TITLE, None, imgui.WindowFlags_.always_auto_resize)
    if not opened:
        # Something closed it from outside. The lines are kept and asked for
        # again: an unread refusal is the one thing this must not drop.
        state.not_done_frames = 0
        return
    listening = state.not_done_frames > 0
    state.not_done_frames += 1
    imgui.push_text_wrap_pos(0.0)
    for line in state.not_done:
        imgui.text_colored(P.warn.vec4, line)
        imgui.spacing()
    imgui.pop_text_wrap_pos()
    dismissed = bool(imgui.button("ok"))
    imgui.same_line()
    imgui.text_disabled("Enter or Esc dismisses")
    if listening:
        dismissed = dismissed or bool(
            imgui.is_key_pressed(imgui.Key.enter, False)
            or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
            or imgui.is_key_pressed(imgui.Key.escape)
        )
    if dismissed:
        state.not_done.clear()
        state.not_done_frames = 0
        imgui.close_current_popup()
    imgui.end_popup()


def _menus(state: AppState) -> None:
    """
    The menu bar: built from the frame's facts (``main_menu``), and what was
    chosen carried out after every menu is closed.

    **An open menu takes the frame's bare keys**, as an open card menu does, and
    through the same flag (``MenuState.shown``, read by ``claim_keys``): the
    Session menu holds the focused card's items, and a ``k`` that moved the cursor
    under it would rebuild it for another card, which the next click would then
    act on. Any menu, not only Session: an ``a`` pressed over an open Theme menu
    approves nothing either.

    **An open Session menu is the card's it was opened for** (``state.menu_latch``),
    not the cursor's: the cursor also moves with no key pressed -- work arriving
    in another session takes an unpinned cursor to it (``FocusState.settle``) --
    and a menu that followed it would put that session's Interrupt under a
    pointer aimed at this one's. Latched on the frame the bar is first seen
    open, from the facts that frame was drawn with; it cannot be clicked earlier,
    since the click that opens it is not also one on an item. Held while any
    menu is open, not only Session: the pointer sliding along an open bar to
    View and back reopens Session with no click, and that is the same opening
    (``main_menu.opening`` carries it over the frame ImGui yields between the
    two, with neither drawn). Let go when the bar has no menu open, so each
    opening is for the card the cursor is on then.
    """
    facts = _menu_facts(state)
    menus = main_menu.build(facts)
    drawn = main_menu.draw(menus)
    held = drawn.open is not None or (state.menu_latch is not None and main_menu.opening(menus))
    state.menu_latch = main_menu.Latch(facts.card) if held else None
    if drawn.open is not None:
        state.cards.shown = True
    if drawn.chosen is not None:
        _perform(state, drawn.chosen)


def _menu_facts(state: AppState) -> main_menu.Facts:
    """
    What the menu bar is built from, read each frame: a pane added to the runner
    after setup is listed as soon as it is there.

    The card is the latched one while the bar is open (``_menus``), the cursor's
    otherwise. A latched card that has left the fleet is still the card -- the
    record last read -- with every item refused, rather than whichever card
    the cursor fell to. Find opens the row of the log the panes draw, and they
    follow the cursor, so it is refused while the cursor is off the latched card.
    """
    runner = hello_imgui.get_runner_params()
    windows = tuple(
        main_menu.Window(window.label, window.is_visible)
        for window in runner.docking_params.dockable_windows
        if window.include_in_view_menu and window.can_be_closed
    )
    card = None
    find_refused = None
    snap = state.frame_snap
    latch = state.menu_latch
    if latch is None:
        node = state.focus.node(snap) if snap is not None else None
    else:
        node = None if latch.card is None else latch.card.record.node_id
    record = snap.get(node) if snap is not None and node is not None else None
    if snap is not None and record is not None and snap.off_fleet(record.node_id[0]):
        record = None
    if latch is not None and latch.card is not None and record is None:
        card = dataclasses.replace(latch.card, gone=main_menu.CARD_GONE)
        find_refused = main_menu.CARD_GONE
    elif snap is not None and record is not None:
        wiring = _card_wiring(state)
        card = main_menu.Card(
            record,
            session_menu.entries(record, wiring.gate(record.node_id), wiring.facts(record.node_id)),
        )
        if latch is not None and state.focus.node(snap) != record.node_id:
            find_refused = main_menu.FIND_NOT_SHOWN
        else:
            find_refused = _find_refused(runner, snap, record)
    return main_menu.Facts(
        settings=state.settings,
        layout=hello_imgui.current_layout_name(),
        layouts=tuple(LAYOUT_KEYS.items()),
        windows=windows,
        status_bar=runner.imgui_window_params.show_status_bar,
        card=card,
        typeset_available=typeset.available(),
        typeset_obtainable=typeset.obtainable(),
        typeset_reason=typeset.unavailable_reason() or typeset.diff_renderer(),
        find_refused=find_refused,
    )


_LOG_PANES = (panes.CONTEXT.title, panes.SESSION.title)
"""The panes that draw the focused card's log with its find row."""


def _find_refused(
    runner: hello_imgui.RunnerParams, snap: Snapshot, record: AgentRecord
) -> str | None:
    """
    Why no pane can take a find for ``record`` now, or None. The log panes follow
    the cursor, so a find asked for is the focused card's; it is drawn where the
    pane draws the log, which it does not for a session recalled from its file
    (``widgets.closed_line``), and nowhere when neither log pane is shown.
    """
    if widgets.closed_line(snap.get((record.node_id[0], None))) is not None:
        return main_menu.FIND_NO_LOG
    shown = {window.label for window in runner.docking_params.dockable_windows if window.is_visible}
    if not shown.intersection(_LOG_PANES):
        return main_menu.FIND_NO_PANE
    return None


def _perform(state: AppState, act: main_menu.Act) -> None:
    """
    What choosing a menu item does: each the function its other control calls.
    """
    match act:
        case main_menu.NewTask():
            state.launcher.request_open()
        case main_menu.OpenSettings():
            state.settings_dialog.request_open()
        case main_menu.SwitchLayout(name=name):
            # At the next frame's start, where every other switch is made.
            state.pending_layout = name
        case main_menu.ResetLayout():
            hello_imgui.get_runner_params().docking_params.layout_reset = True
        case main_menu.ShowWindow(label=label, visible=visible):
            for window in hello_imgui.get_runner_params().docking_params.dockable_windows:
                if window.label == label:
                    window.is_visible = visible
        case main_menu.ShowStatusBar(visible=visible):
            hello_imgui.get_runner_params().imgui_window_params.show_status_bar = visible
        case main_menu.CardChoice(node=node, action=action, rung=rung, channel=channel):
            record = state.frame_snap.get(node) if state.frame_snap is not None else None
            if record is None:
                return
            wiring = _card_wiring(state)
            session_menu.choose(
                action,
                record,
                wiring.gate(node),
                state.cards,
                wiring.actions,
                rung=rung,
                channel=channel,
                facts=wiring.facts(node),
            )
        case main_menu.ShowEndedSubagents(shown=shown):
            _switch_hide_ended(state, not shown)
        case main_menu.FindText():
            # The pane opens the row, and gives its field the keyboard, as it
            # draws: what the pane's own Ctrl+F does.
            state.transcripts.find.show()
        case main_menu.SetTheme(name=name):
            _switch_theme(state, name)
        case main_menu.WrapComposers(on=on):
            _switch_wrap(state, on)
        case main_menu.TypesetText(on=on):
            _switch_typeset(state, typeset_on=on)
        case _:
            assert_never(act)


_TYPESET_FIELDS = (
    "typeset",
    "typeset_family",
    "typeset_roles",
    "typeset_panes",
    "typeset_scale",
)
"""
The settings the seam is told. A change to any of them is one ``configure``.
"""


def _apply_settings(state: AppState, new: settings_mod.Settings) -> None:
    """
    Make ``new`` the settings: save them, and carry out what the difference means.

    **The one place a setting changes after start-up,** but for ``launch_grants``,
    which no control here can change and which the file answers for
    (``_feed_grants``). The menu and the settings
    dialog both end here, so a setting cannot be saved by one of them and applied
    by the other. What has to happen is read off the difference between the two
    values rather than passed in by the caller: a caller that had to say "and tell
    the seam" is a caller that can forget to, and the setting would then hold until
    restart, which for typeset text makes the comparison the switch exists for a
    comparison of two launches.

    Saved at the point of mutation rather than on exit: a preference that survives
    only a clean shutdown is one that silently resets after the first crash.

    Settings equal to the ones in force do nothing at all -- no write, no
    ``configure`` -- which is what makes a control safe to draw every frame.
    """
    old = state.settings
    if new == old:
        return
    state.settings = new
    _save(state)
    moved = [
        each.name for each in fields(new) if getattr(new, each.name) != getattr(old, each.name)
    ]
    if "theme" in moved:
        theme.set_theme(new.theme)
        state.theme_dirty = True
    if any(name in moved for name in _TYPESET_FIELDS):
        _configure_typeset(new)
    if "concurrency_cap" in moved:
        cap = new.concurrency_cap

        async def resize(pool: SessionPool) -> None:
            # On the loop, where every other mutation of the pool happens. Raising
            # it starts queued sessions; lowering it stops nothing that is running.
            pool.set_cap(cap)

        _session_action(state, resize)
    if "fps_idle" in moved and state.runner is not None:
        state.runner.fps_idling.fps_idle = new.fps_idle
    LOG.info("settings", _described(new, moved))


def _described(settings: settings_mod.Settings, moved: list[str]) -> str:
    """
    One log line for a change: each field that moved and what it is now, with the
    structured ones summarised rather than printed.
    """
    said = []
    for name in moved:
        match name:
            case "typeset_roles":
                said.append(f"{len(settings.typeset_roles)} role(s) set apart")
            case "typeset_panes":
                off = ", ".join(pane for pane, on in settings.typeset_panes if not on)
                said.append(f"panes off: {off or 'none'}")
            case "admitted_connectors":
                said.append(f"{len(settings.admitted_connectors)} connector(s)")
            case _:
                said.append(f"{name} {getattr(settings, name)!r}")
    return ", ".join(said)


def _switch_theme(state: AppState, name: str) -> None:
    _apply_settings(state, state.settings.merged(theme=name))


def _switch_wrap(state: AppState, wrap: bool) -> None:
    _apply_settings(state, state.settings.merged(wrap_inputs=wrap))


def _switch_typeset(
    state: AppState,
    *,
    typeset_on: bool | None = None,
    scale: float | None = None,
    family: str | None = None,
    role: tuple[str, str | None, int | None] | None = None,
    pane: tuple[str, bool] | None = None,
) -> None:
    """
    Change how text is set: the menu's switch, and what a test or a script reaches
    for. ``_apply_settings`` saves it and tells the seam in the same breath.

    ``role`` is a role's name with the slot and the step to give it, either left
    ``None`` to keep what it has; ``pane`` is a pane's name and whether it is on.
    """
    changed = state.settings
    if typeset_on is not None:
        changed = changed.merged(typeset=typeset_on)
    if scale is not None:
        changed = changed.merged(typeset_scale=scale)
    if family is not None:
        changed = changed.merged(typeset_family=family)
    if role is not None:
        changed = changed.with_role(role[0], slot=role[1], step=role[2])
    if pane is not None:
        changed = changed.with_pane(*pane)
    _apply_settings(state, changed)


def _configure_typeset(settings: settings_mod.Settings) -> None:
    """
    Hand the seam everything the settings say about typeset text. The settings keep
    names; the seam owns what they mean and drops one it does not know.
    """
    typeset.configure(
        typeset=settings.typeset,
        scale=settings.typeset_scale,
        proportional=settings.typeset_family,
        roles=typeset.roles_from(
            (each.role, each.slot, each.step) for each in settings.typeset_roles
        ),
        panes=typeset.panes_from(settings.typeset_panes),
    )


def _switch_hide_ended(state: AppState, hide: bool) -> None:
    """
    Hide ended sub-agents from the fleet pane, or draw them all, persisting
    immediately as ``_switch_wrap`` does. Which ones are hidden is the fleet
    pane's to decide (``ui/fleet_view``); nothing leaves the store.
    """
    _apply_settings(state, state.settings.merged(hide_ended_subagents=hide))


def _save(state: AppState) -> None:
    """
    Persist ``state.settings``, and say so when that is refused.

    The only caller of ``settings.save``, so the reason a read left behind
    reaches every save. A refusal changes nothing for the run -- the theme the
    operator picked is on screen -- which is why it has to be said: the change
    is gone at the next start and nothing else would show it. Logged once, at
    the first refusal, and latched for the status bar; every later change in
    this run is refused for the same reason.
    """
    refused = settings_mod.save(state.settings, unread=state.board_log_unread)
    if refused is not None and state.unsaved is None:
        state.unsaved = refused
        LOG.error("settings", refused.told)


@dataclass(frozen=True, slots=True)
class FleetCounts:
    """
    What the status bar says of the fleet. ``text`` is the count; ``focusable``
    is whether Enter has a session to go to.
    """

    text: str
    focusable: bool


def fleet_counts(snap: Snapshot) -> FleetCounts:
    """
    How many agents ran in this window and are on the fleet, and beside it how
    many closed cards there are. Pure.

    A closed card is a session this process has not run, and "5 agents" over
    four of them reads as five things that might be working. A session the
    operator removed is in neither number. ``focusable`` is a root among the
    first: the cursor rests on nothing else by default (``FocusState.settle``),
    so with only closed cards Enter would open FOCUS on no session.
    """
    ran = inbox.ran_here(snap)
    closed = sum(
        1
        for node, rec in snap.nodes.items()
        if rec.recalled is not None and not snap.off_fleet(node[0])
    )
    text = f"{len(ran)} agents" + (f" · {closed} closed" if closed else "")
    return FleetCounts(text, any(rec.node_id[1] is None for rec in ran))


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def startup_shortfalls(
    migration: boardsync.Migration | None,
    fleet: fleetsync.Fleet | None,
    recall_failed: str | None = None,
    commands: CommandShortfalls | None = None,
) -> str | None:
    """
    Everything startup could not do, as one status-bar segment, or None when
    there is nothing. Pure. Counts and kinds; the log has each one's reason.

    From the board logs' move: logs left at the old path, the ones among them
    whose session has a log at both, and a legacy directory that could not be
    listed. From the recall: session files that are there and cannot be read, a
    sessions directory that was not read whole, and a listing of the CLI's
    transcripts that failed, which leaves every closed card unable to say
    whether it can be resumed. ``recall_failed`` is a recall that gave no
    answer at all: its worker raised, and no closed card was put back.
    ``commands`` is what reading sessions' command records back fell short by,
    at the recall and at each resume since.
    """
    parts: list[str] = []
    if migration is not None:
        twice = sum(1 for left in migration.left if left.twice)
        once = len(migration.left) - twice
        if once:
            parts.append(_count(once, "board log", "board logs") + " left at the old path")
        if twice:
            parts.append(_count(twice, "board log", "board logs") + " in two places")
        unlinked = sum(1 for moved in migration.moved if moved.unlinked is not None)
        if unlinked:
            parts.append(_count(unlinked, "moved board log", "moved board logs") + " not linked")
        if migration.unlisted is not None:
            parts.append("old board logs not listed")
    if fleet is not None:
        if fleet.unreadable:
            parts.append(
                _count(len(fleet.unreadable), "session file", "session files") + " unreadable"
            )
        if fleet.problem is not None:
            parts.append("session files not all read")
        if fleet.unlisted is not None:
            parts.append("transcripts not listed")
    if recall_failed is not None:
        parts.append("closed sessions not recalled")
    if commands is not None:
        if commands.unreadable:
            parts.append(
                _count(commands.unreadable, "command record", "command records") + " unreadable"
            )
        if commands.newer:
            parts.append(
                _count(commands.newer, "command record", "command records") + " from a newer build"
            )
        if commands.unlisted:
            parts.append("command records not all read")
    if not parts:
        return None
    return "at startup: " + ", ".join(parts) + " (see LOG)"


def _status_bar(state: AppState) -> None:
    snap = state.frame_snap
    if snap is None:
        return
    waiting = len(snap.needs_you)
    counted = fleet_counts(snap)
    active = snap.any_active

    imgui.text_disabled(counted.text)
    imgui.same_line()
    imgui.text_disabled("|")
    imgui.same_line()
    if waiting:
        # The one number worth colouring here: it is the only thing in this bar that
        # is waiting on the operator rather than reporting on the machine.
        #
        # It counts obligations, not approvals. Counting approvals is what let this
        # read "nothing awaiting review" while a session sat on an unanswered
        # question and another had crashed -- the bar was reporting on one of the
        # three ways an agent can be blocked and implying it had checked all three.
        oldest = format_elapsed(state.frame_now - min(o.since for o in snap.needs_you))
        imgui.text_colored(P.state_awaiting.vec4, f"{waiting} need you")
        imgui.same_line()
        imgui.text_disabled(f"(oldest {oldest})")
    else:
        imgui.text_colored(P.ok.vec4, "nothing needs you")
        if hello_imgui.current_layout_name() == TRIAGE and counted.focusable:
            # Suggest, never switch. Yanking the layout out from under someone
            # mid-diff is the failure mode a two-mode design has to avoid, and an
            # emptying queue is exactly when the operator is most likely to be
            # still reading the thing they just answered.
            imgui.same_line()
            imgui.text_disabled("- Enter to focus a session")
    imgui.same_line()
    imgui.text_disabled("|")
    imgui.same_line()
    imgui.text_disabled("running" if active else f"idle @ {state.settings.fps_idle:g}fps")
    if state.lost_reported:
        # Loud on purpose: this means an agent is stuck somewhere the operator
        # cannot reach it, and the whole point is that it has no other symptom.
        imgui.same_line()
        imgui.text_colored(
            P.danger.vec4,
            f"| {state.bridge.parked_count - len(snap.approvals)} blocked, not in queue",
        )
    if state.pool is not None:
        imgui.same_line()
        imgui.text_disabled("|")
        imgui.same_line()
        queued = state.pool.queued_count
        running, cap = state.pool.running_count, state.pool.cap
        text = f"{running}/{cap} sessions"
        if queued:
            text += f", {queued} queued"
        if running >= cap:
            # At cap a launch silently becomes a queue entry rather than a session.
            # Not a refusal, but the one reading of this counter the operator cannot
            # afford to skim, so it is the one reading that is not grey.
            imgui.text_colored(P.warn.vec4, text)
        else:
            imgui.text_disabled(text)
        # In the status bar because it is the one surface both layouts keep. HEALTH
        # names the session and carries the lever, but it is a FOCUS pane, so on its
        # own a widened gate would be invisible from the layout the operator works
        # the queue in.
        relaxed = _relaxed_count(state)
        if relaxed:
            imgui.same_line()
            imgui.text_colored(P.warn.vec4, f"| {relaxed} on a widened gate")
    if state.unsaved is not None:
        # The log line is said once and LOG is not a resident pane; this is what
        # is still there when the operator next looks.
        imgui.same_line()
        imgui.text_colored(P.warn.vec4, f"| settings not saved: {state.unsaved.why.value}")
    short = startup_shortfalls(
        state.migration,
        state.fleet,
        state.recall_failed,
        None if state.command_files is None else state.command_files.shortfalls,
    )
    if short is not None:
        # One segment for everything startup could not do, for the reason the
        # one above is here: each was logged once, and this is what stays.
        imgui.same_line()
        imgui.text_colored(P.warn.vec4, f"| {short}")


def _split(initial: str, new: str, direction: imgui.Dir, ratio: float) -> hello_imgui.DockingSplit:
    """
    Splits are declared parent-first: each carves a new named space off one that
    already exists, so a space has to be created before it can be split again.
    """
    s = hello_imgui.DockingSplit()
    s.initial_dock = initial
    s.new_dock = new
    s.direction = direction
    s.ratio = ratio
    return s


FLEET_MIN_CHARS = 40
"""
The fleet pane's least width, in the UI font's character advance (Inconsolata
is monospace): 320 px at 16 px. The narrowest at which a card's badges, the
start of its title and its cost fit without overlap, measured in the running
app (shots/fleet-dock/probe_widths.py, 2026-10-16): the first line of a card
owing three kinds of obligation takes 233 px besides its title -- three badges
of 50-54 px, the gaps, the throbber, the pads -- and a title start ("audi…") is
40 px, so a card needs 273 px. The pane's window padding (8 px each side) and
its scrollbar (16 px) make 305 px for a session's card, and a sub-agent's card,
indented 14 px, needs 319 px.
"""

FLEET_MAX_CHARS = 64
"""
The fleet pane's greatest width, in the same advance: 512 px at 16 px. Past it a
card gains nothing it is scanned for. A card is one line of title and one of
state, and at this width the title line holds about thirty characters beside
three badges and fifty-five beside none, and the state line a topic of fifty:
the first line of a task as an operator types one, and a topic as a session
writes one. Every pixel past that comes out of the queue or the conversation,
which are the panes read at length.
"""

FLEET_NODE_FLAGS = (
    int(imgui.DockNodeFlags_.no_undocking)
    | int(imgui.DockNodeFlags_.no_docking_split)
    | int(imgui.internal.DockNodeFlagsPrivate_.no_docking_over_me)
    | int(imgui.internal.DockNodeFlagsPrivate_.no_window_menu_button)
)
"""
The fleet's dock node: it cannot be undocked, no pane is docked into it as a tab
or splits it, and it has no window menu -- the menu that offers "hide tab bar",
which would take the pane's "fleet" header with it. Its tab bar stays: no
``no_tab_bar``, no ``auto_hide_tab_bar``. Set on the split for a layout made
from code and again on every frame (``_hold_fleet``), because ImGui keeps none
of the first three in a saved layout.
"""


def fleet_bounds(advance: float) -> tuple[float, float]:
    """The fleet pane's least and greatest width in pixels, for a font of ``advance``."""
    return FLEET_MIN_CHARS * advance, FLEET_MAX_CHARS * advance


def fleet_width(width: float, advance: float) -> float:
    """``width`` held between ``fleet_bounds``."""
    low, high = fleet_bounds(advance)
    return min(max(width, low), high)


def _hold_fleet() -> None:
    """
    Inside the fleet pane, every frame: its dock node keeps ``FLEET_NODE_FLAGS``,
    and its width, whether dragged or read from a saved layout, is put back
    between ``fleet_bounds``.

    **By the node's width asked for (``size_ref``), a frame late.** ImGui gives
    a dock splitter no greatest size, and sets the width a drag asks for on the
    node; the next frame lays the node out from that, so a width written here
    is the one that frame lays out. The pane is the rail beside a node holding
    the central one, which ImGui sizes from its sibling's width asked for and
    gives the rest. A drag past a bound shows for the frame it is made in and
    no longer. A pane that is not docked -- a layout saved floating, before
    the flags -- is left as it is.
    """
    window = imgui.internal.get_current_window()
    node = window.dock_node
    if node is None or node.is_floating_node():
        return
    if node.local_flags & FLEET_NODE_FLAGS != FLEET_NODE_FLAGS:
        node.set_local_flags(node.local_flags | FLEET_NODE_FLAGS)
    asked = node.size_ref.x if node.size_ref.x > 0.0 else node.size.x
    held = fleet_width(asked, float(imgui.calc_text_size("M").x))
    if held != asked:
        node.size_ref = imgui.ImVec2(held, node.size_ref.y)


def _fleet_window(fn: Callable[[], None]) -> hello_imgui.DockableWindow:
    """
    The fleet pane, in either layout: held in its node (``_hold_fleet``), and
    with no close: a pane that cannot be docked again once closed is not one
    to offer to close.
    """

    def held() -> None:
        _hold_fleet()
        fn()

    w = _window(panes.FLEET.title, "RailSpace", held)
    w.can_be_closed = False
    w.is_visible = True
    # Shown whatever a saved layout says: one saved with the pane closed, from
    # before it could not be, would otherwise hide it with no way to show it,
    # as the View menu lists only the panes that can be closed.
    w.remember_is_visible = False
    return w


def _rail_split() -> hello_imgui.DockingSplit:
    """The rail's split, the same in both layouts, its node made with ``FLEET_NODE_FLAGS``."""
    split = _split("MainDockSpace", "RailSpace", imgui.Dir.left, 0.21)
    split.node_flags = FLEET_NODE_FLAGS
    return split


def _window(
    label: str, dock: str, fn: Callable[[], None], flags: int = 0
) -> hello_imgui.DockableWindow:
    w = hello_imgui.DockableWindow()
    w.label = label
    w.dock_space_name = dock
    w.gui_function = guarded(label, fn)
    w.imgui_window_flags = flags
    return w


SESSION_FLAGS = int(imgui.WindowFlags_.no_scrollbar)
"""
SESSION's own window flags. Its scrollback is a child that scrolls, sized to
leave the composer the rest, so the pane itself never has anything to scroll by
a bar. It can hold more than its room for the frame the composer grows in,
because the composer is measured a frame late (``_scrollback_height``); a bar
of the pane's own shown for that would narrow the scrollback, and every line of
the log would be set again, twice, as it came and went.
"""


def _closed_path(state: AppState, node: NodeId | None) -> str | None:
    """
    Where the CLI keeps the transcript of the closed session behind ``node``,
    for the transcript pane's line, or None. One dict lookup: the paths were
    worked out by the recall worker (``_recall_fleet``).
    """
    return None if node is None else state.closed_paths.get(node[0])


_SCROLLBACK_FLOOR = 80.0


def _scrollback_height(avail: float, composer_room: float) -> float:
    """
    How tall SESSION's scrollback is: the room the pane has, less what its composer
    took last frame, and never less than a few lines.

    Measured and not a constant, because the composer is as tall as what it says:
    two lines for a sub-agent, one for a session that ended, the reply box and its
    buttons for one that runs. A fixed reserve under the real height is what made
    the pane overflow and scroll. Last frame's height cannot move this one's: the
    composer's height does not depend on how tall the scrollback is, so the two do
    not chase each other.
    """
    return max(avail - composer_room, _SCROLLBACK_FLOOR)


def _log_text_edges() -> compose.TextEdges | None:
    """
    Where the log just drawn in the current window ran its text this frame, read
    off the log's own child window: inside its padding, which is the margin its
    text mode chose, and inside its vertical bar where ImGui showed one. None when
    no log was drawn here this frame (a session not loaded, a scrollback clipped).

    Read and not worked out again from ``transcript_pane``'s rules, so the composer
    under it cannot drift from what the log did: the bar comes and goes a frame
    after the text outgrows the log, and the margin follows the text mode's size.
    Unscrolled, so a typeset log scrolled sideways moves neither edge.
    """
    # Asked of the context and not of get_current_window, which asserts where there
    # is no window: a draw that was handed no frame has no log either.
    context = imgui.get_current_context()
    here = None if context is None else context.current_window
    if here is None:
        return None
    # The id the log's child is begun under (transcript_pane._begin_log). ImGui
    # empties a window's child list at its first begin of each frame, so whatever
    # is listed was drawn in this one.
    ident = imgui.get_id("##transcript")
    for child in here.dc.child_windows:
        if child.child_id == ident:
            left = child.pos.x + child.window_padding.x
            right = child.pos.x + child.size.x - child.scrollbar_sizes.x - child.window_padding.x
            return compose.TextEdges(left, right)
    return None


def _panels(state: AppState) -> dict[str, Callable[[], None]]:
    """
    Every pane's draw function, built once and shared by both layouts.

    The same objects appear in TRIAGE and FOCUS. A pane that existed twice would be
    two panes that happened to look alike, and the scroll position, the half-typed
    reply and the expanded row would all reset on every mode switch.
    """

    def rail_pane() -> None:
        # frame_snap is set in pre_new_frame, which always runs before a panel
        # draws. Guarded anyway rather than asserted: a panel is not the place to
        # discover a callback-ordering change.
        if state.frame_snap is not None:
            rail.draw(
                state.frame_snap,
                state.focus,
                state.rail,
                state.frame_now,
                _card_wiring(state),
                hide_ended=state.settings.hide_ended_subagents,
                now_wall=state.frame_wall,
                new_task=lambda: _perform(state, main_menu.NewTask()),
                link_opened=lambda: _show_thread(state),
                obligation_opened=lambda: _show_owed(state),
                task_opened=lambda session_id, task_id: _show_task(state, session_id, task_id),
                links_unrecorded=state.channel_writer is None,
                history_opened=lambda: _show_digest(state),
            )

    def inbox_pane() -> None:
        if state.frame_snap is None or state.pool is None:
            return
        inbox.draw(
            state.frame_snap,
            state.focus,
            state.review,
            state.compose,
            state.bridge,
            inbox.InboxActions(
                send=lambda node, text: _send(state, node, text),
                interrupt=lambda node: _interrupt(state, node),
                close=lambda node: _close(state, node),
                dismiss=lambda node: _dismiss(state, node),
                relaunch=lambda spec: _relaunch(state, spec),
                go_to=lambda node: _go_to_session(state, node),
                resume=lambda node: _resume_session(state, node),
            ),
            state.frame_now,
            wrap=state.settings.wrap_inputs,
            decisions=state.decisions,
            commands=_command_rows(state),
        )

    def context_pane() -> None:
        # Follows the cursor. Not independently selectable -- that second selection
        # is exactly what let an operator approve one agent's write while reading
        # another agent's transcript.
        if state.frame_snap is not None:
            node = state.focus.node(state.frame_snap)
            transcript_pane.draw(
                state.frame_snap,
                state.transcripts,
                node,
                _closed_path(state, node),
                show_reasoning=state.settings.show_reasoning,
            )

    def detail_pane() -> None:
        # Follows the cursor, exactly as CONTEXT does, and for the same reason: a
        # pane here that could be pointed somewhere else is the old DETAIL, and the
        # old DETAIL is how an operator approved one agent's write while reading
        # another agent's diff.
        if state.frame_snap is not None:
            detail.draw(
                state.frame_snap,
                state.focus,
                state.review,
                state.detail_pane_state,
                state.frame_now,
                state.decisions,
                _command_rows(state),
                state.bridge,
                wrap=state.settings.wrap_inputs,
                now_wall=state.frame_wall,
            )

    def board_pane_fn() -> None:
        # Follows the cursor, like DETAIL and CONTEXT. A board that held still while
        # the cursor moved would need a pointer of its own, and that second pointer
        # is what this layout deleted.
        if state.frame_snap is not None:
            board_pane.draw(
                state.frame_snap, state.focus, state.board, state.bridge, board_logging(state)
            )

    def digest_pane_fn() -> None:
        # Follows the cursor, as BOARD does: it is that session's board, read,
        # and its history, drawn from the inbox's drafts and command state.
        if state.frame_snap is not None:
            digest_pane.draw(
                state.frame_snap,
                state.focus,
                state.frame_now,
                state.decisions,
                _command_rows(state),
            )

    def brief_pane_fn() -> None:
        # Follows the cursor, like every other pane in this space. A brief belongs
        # to one session and there is no second cursor to point at another.
        if state.frame_snap is not None:
            brief_pane.draw(state.frame_snap, state.focus, state.brief)

    def session_pane() -> None:
        """FOCUS: the conversation, with its composer, in one pane."""
        if state.frame_snap is None:
            return
        node = state.focus.node(state.frame_snap)
        session = (node[0], None) if node else None
        height = _scrollback_height(imgui.get_content_region_avail().y, state.composer_room)
        log = None
        if imgui.begin_child("##scrollback", imgui.ImVec2(0, height)):
            transcript_pane.draw(
                state.frame_snap,
                state.transcripts,
                node,
                _closed_path(state, node),
                show_reasoning=state.settings.show_reasoning,
            )
            log = _log_text_edges()
        imgui.end_child()
        below = imgui.get_content_region_avail().y
        if session is not None:
            attention_banner.draw(
                state.frame_snap,
                state.focus,
                session[0],
                state.frame_now,
                opened=lambda: _show_owed(state),
            )
            question_card.draw(
                state.frame_snap,
                state.question_card,
                state.decisions,
                state.bridge,
                session[0],
                state.frame_now,
                wrap=state.settings.wrap_inputs,
            )
        imgui.separator()
        compose.draw_conversation(
            state.frame_snap,
            state.compose,
            session,
            send=lambda n, text: _send(state, n, text),
            interrupt=lambda n: _interrupt(state, n),
            close=lambda n: _close(state, n),
            wrap=state.settings.wrap_inputs,
            log=log,
        )
        state.composer_room = below - imgui.get_content_region_avail().y

    def health_pane() -> None:
        if state.frame_snap is None:
            return
        node = state.focus.node(state.frame_snap)
        health.draw(
            state.frame_snap,
            node,
            health.HealthActions(
                interrupt=lambda node: _interrupt(state, node),
                close=lambda node: _close(state, node),
                fork=lambda spec: _fork_of(state, node, spec),
                revoke_policy=lambda node: _revoke_policy(state, node),
                reconnect=lambda node, name: _reconnect(state, node, name),
                asks=state.reconnect_asks,
            ),
            state.frame_now,
            _policy_of(state, node),
            now_wall=state.frame_wall,
            pending=None if node is None else _pending_restart(state, node),
        )

    return {
        panes.FLEET.title: rail_pane,
        panes.NEEDS_YOU.title: _reviewing(state, panes.NEEDS_YOU.title, inbox_pane),
        panes.CONTEXT.title: context_pane,
        panes.DETAIL.title: _reviewing(state, panes.DETAIL.title, detail_pane),
        panes.BOARD.title: board_pane_fn,
        panes.DIGEST.title: digest_pane_fn,
        panes.BRIEF.title: brief_pane_fn,
        panes.SESSION.title: session_pane,
        panes.HEALTH.title: health_pane,
        panes.LOG.title: _log_panel,
    }


def _draw_overlays(state: AppState) -> None:
    """
    Root-level drawing, after every docked window.

    The launcher lives here rather than in a panel for two reasons: a popup opened
    inside a docked window is scoped to that window, and the shortcut that opens it
    has to be evaluated inside a frame, which rules out ``begin_frame`` where the
    rest of the key handling lives. The settings dialog is here for both reasons
    too, and ahead of the pool check: it needs no pool.

    The pane tabs are painted first, into each dock's host window: every modal
    drawn below is a later window and covers them (``tabs``). Under a guard of
    their own, since the overlays' guard wraps this whole function: a painter that
    raises leaves ImGui's own tabs showing, and every modal below still drawn.
    """
    guarded("pane tabs", tabs.draw)()
    launcher.handle_shortcut(state.launcher)
    # Not over another modal (``_form_up``) or the "Not done" notice: two modals
    # opened from the root replace each other. The dialog itself being up does not
    # block the chord, which closes it again.
    settings_dialog.handle_shortcut(
        state.settings_dialog,
        blocked=not state.settings_dialog.is_open and (_form_up(state) or bool(state.not_done)),
    )
    settings_dialog.draw(
        state.settings_dialog,
        state.settings,
        lambda change: _apply_settings(state, settings_dialog.changed(state.settings, change)),
    )
    # Ahead of the return for want of a pool: Details needs none.
    _draw_card_overlays(state)
    _draw_not_done(state)
    # Ahead of the draw, so a launch that failed is on screen the frame it is known,
    # and ahead of the return below, so one refused for want of a pool is still read.
    _reap_launches(state)
    pool = state.pool
    if pool is None:
        return
    # Started here rather than before the first frame: the probe is a network call and
    # the list in code is already drawable, so waiting on it would trade a usable
    # launcher for a slower splash. `request` is a no-op after the first one.
    state.catalog.request()
    state.catalog.poll()
    # What the team combo says of the files that did not load at this start.
    state.launcher.templates_refused = state.templates_refused
    launcher.draw(
        state.launcher,
        running=pool.running_count,
        queued=pool.queued_count,
        cap=pool.cap,
        launch=lambda spec, draft: _launcher_pressed(state, spec, draft),
        wrap=state.settings.wrap_inputs,
        # The setting in force, which the modal both states and offers to override for
        # one launch. Without it the cap section has no number to name and the override
        # box has nothing to be an override of -- `launcher._cap_line` refuses to
        # substitute a plausible one, so this argument is what puts the figure on
        # screen at all.
        subagent_cap=state.settings.subagent_cap,
        models=state.catalog.models,
        # With the picked session's own run counted, so a pick that would end a
        # process the snapshot no longer calls live says so as the form does.
        live=(
            _resume_ends(state, state.launcher.picker.selected)
            if state.launcher.is_open
            else frozenset()
        ),
        # What the link rows offer and are checked against, and the shell's own
        # two refusals of a link (``link_leads``).
        snap=state.frame_snap,
        charter_cap=channel_log.CHARTER_CHARS,
        links_unlisted=state.channels_unlisted,
    )
    # Beside the launcher and under its rules: root level, and a press here
    # reaches ``_launch`` as a press there does. Asked for by a card and by
    # nothing drawn above (``_open_resume``).
    resume_form.draw(
        state.resume,
        launch=lambda pressed: _resume_pressed(state, pressed),
        wrap=state.settings.wrap_inputs,
        subagent_cap=state.settings.subagent_cap,
        models=state.catalog.models,
        live=_resume_ends(state, state.resume.showing) if state.resume.is_open else frozenset(),
    )


def _triage_layout(panels: dict[str, Callable[[], None]]) -> hello_imgui.DockingParams:
    """
    A: the queue is the application.

    The operator is a bottleneck by design, so the screen is the bottleneck's work
    surface. One centre pane merging approvals, questions and failures, and a rail
    that is scanned rather than browsed. Every *decision* is made at the row under
    the cursor, so no second pane can be pointed at a different agent than the one
    an ``a`` would approve -- DETAIL is a wider rendering of that same row, not a
    second selection. Dispatch is not here at all: it is Ctrl+N, from either layout,
    because intent belongs to a session rather than to an arrangement of the screen.
    """
    params = hello_imgui.DockingParams()
    params.layout_name = TRIAGE
    d = imgui.Dir
    params.docking_splits = [
        _rail_split(),
        # 0.40 starved the inbox: identity, wait and call summary all have to fit
        # between the rail and this pane, and the summary is what got cut.
        _split("MainDockSpace", "ContextSpace", d.right, 0.32),
    ]
    params.dockable_windows = [
        _fleet_window(panels[panes.FLEET.title]),
        _window(panes.NEEDS_YOU.title, "MainDockSpace", panels[panes.NEEDS_YOU.title]),
        # First tab in the space, and deliberately in front of CONTEXT: the pane
        # answering "what exactly am I approving" outranks the one answering "what
        # was this agent doing beforehand", and the queue is what the operator is
        # here for. A tab-mate rather than a fourth split -- the 0.32 width was
        # already chosen so the inbox keeps room for identity, wait and summary.
        _window(panes.DETAIL.title, "ContextSpace", panels[panes.DETAIL.title]),
        # Behind DETAIL as a starting position: the queue is what the operator is
        # here for, and a team's board is context for a decision rather than the
        # decision. Only a default -- layout_condition is first_use_ever, so an
        # operator who wants the board in its own split drags it there once and the
        # ini keeps it. Absent in the common case without any layout help -- most
        # sessions are solo, and the pane draws its own "not a team" line rather
        # than an empty table.
        _window(panes.BOARD.title, "ContextSpace", panels[panes.BOARD.title]),
        # The tab after BOARD: a reading of that board, organised with it and not
        # in it. Declared in BOARD's space in both layouts, and ``main`` is what
        # puts it in BOARD's node for a layout saved before it existed.
        _window(panes.DIGEST.title, "ContextSpace", panels[panes.DIGEST.title]),
        # Behind BOARD. A brief is written once and amended rarely, where the board
        # moves every few minutes -- the resident tab should be the one that changes.
        _window(panes.BRIEF.title, "ContextSpace", panels[panes.BRIEF.title]),
        _window(panes.CONTEXT.title, "ContextSpace", panels[panes.CONTEXT.title]),
        # Reachable, not resident. LOG is a debugging surface, and its old status as
        # tab-mate to the review queue -- in front of it, at that -- was precisely
        # the inversion this layout exists to correct.
        _window(panes.LOG.title, "ContextSpace", panels[panes.LOG.title]),
    ]
    return params


def _focus_layout(panels: dict[str, Callable[[], None]]) -> hello_imgui.DockingParams:
    """
    B: the conversation is the application.

    The unit of work is a session and an approval is part of that conversation. The
    rail stays exactly where it is in TRIAGE, which is the shared anchor that keeps
    the mode switch from being disorienting.
    """
    params = hello_imgui.DockingParams()
    params.layout_name = FOCUS
    d = imgui.Dir
    params.docking_splits = [
        _rail_split(),
        _split("MainDockSpace", "HealthSpace", d.right, 0.26),
    ]
    params.dockable_windows = [
        _fleet_window(panels[panes.FLEET.title]),
        _window(panes.SESSION.title, "MainDockSpace", panels[panes.SESSION.title], SESSION_FLAGS),
        _window(panes.HEALTH.title, "HealthSpace", panels[panes.HEALTH.title]),
        # Behind HEALTH here, in front of CONTEXT in TRIAGE. The pane is the same
        # object either way; what differs is what the arrangement is for. FOCUS is
        # for steering one session, and its facts -- cost, cwd, context headroom --
        # are the ones worth resident space.
        _window(panes.DETAIL.title, "HealthSpace", panels[panes.DETAIL.title]),
        # FOCUS is for steering one session, and a team's board is a fact about
        # that session in the same class as its cost and its context headroom --
        # which is why it sits with HEALTH here rather than with the queue.
        _window(panes.BOARD.title, "HealthSpace", panels[panes.BOARD.title]),
        _window(panes.DIGEST.title, "HealthSpace", panels[panes.DIGEST.title]),
        _window(panes.BRIEF.title, "HealthSpace", panels[panes.BRIEF.title]),
        _window(panes.LOG.title, "HealthSpace", panels[panes.LOG.title]),
    ]
    return params


def _keep_saved_layouts(ini: Path) -> None:
    """
    Give a layout saved before DIGEST existed an entry for it, in BOARD's node, so
    that hello_imgui does not rebuild the operator's arrangement from code on the
    first launch that declares the pane (``layout_ini``).

    Before the runner starts, because the runner reads the file once it does. A
    file that cannot be read or replaced is said in the log and the app starts:
    the cost is that rebuild, which is a layout to drag back and not a session lost.
    """
    try:
        done = layout_ini.keep_layout_for(ini, panes.DIGEST.title, panes.BOARD.title)
    except (OSError, UnicodeDecodeError) as exc:
        LOG.warn(
            "app",
            f"the saved layout in {ini} could not be given an entry for DIGEST"
            f" ({type(exc).__name__}: {exc}); the layouts may come up as the default ones",
        )
        return
    if done is not None:
        LOG.info("app", done)


def _log_panel() -> None:
    """Orchestrator diagnostics. Agent output belongs in that agent's transcript."""
    entries, _ = LOG.snapshot()
    for entry in entries[-400:]:
        colour = {
            "DEBUG": P.text_dim,
            "INFO": P.text_dim,
            "WARN": P.warn,
            "ERROR": P.danger,
        }[entry.level.name]
        imgui.text_colored(colour.vec4, f"[{entry.source}] {entry.text}")


# How much longer than the pool's own bound the draw thread waits for
# ``SessionPool.shutdown`` to return. The pool gives up by itself and says which
# run it gave up on; this covers the hop to the loop and back.
_SHUTDOWN_MARGIN_S = 5.0


def _before_exit() -> None:
    """
    The runner's last call with the GL and ImGui contexts still current.

    The text library's context goes before the ImGui context its fonts are on.
    Figures hold no GL object (``figure_host`` draws on the draw list), so
    nothing of theirs is released here; their render child is ended in
    ``_shut_down``.
    """
    typeset.unload()


def _shut_down(state: AppState) -> None:
    """
    End the sessions, then the loop they run on.

    The bridge is stopped whatever the pool's shutdown does. ``Bridge.stop`` is
    what releases the parked approvals and cancels whatever is left on the loop, so
    a shutdown that times out or raises is the case that needs it most.
    """
    try:
        figure_render.shutdown()
        _close_board_log(state)
        _close_channel_log(state)
        _close_fleet(state)
        _close_commands(state)
        if state.driver is not None:
            state.driver.stop()
        if state.pool is not None:
            # Cancel sessions before the loop dies, so no CLI subprocess outlives
            # the window that was supervising it.
            state.bridge.submit(state.pool.shutdown()).result(
                timeout=state.pool.shutdown_bound_s + _SHUTDOWN_MARGIN_S
            )
    finally:
        state.bridge.stop()


def _close_channel_log(state: AppState) -> None:
    """
    Let the channel writer finish what is queued, for at most
    ``serialworker.CLOSE_TIMEOUT``, and log every fact that did not reach its log.
    Beside ``_close_board_log`` and for its reasons; it raises nothing.
    """
    writer = state.channel_writer
    if writer is None:
        return
    try:
        _read_channel_reports(writer.close())
    except Exception as exc:  # noqa: BLE001 - the shutdown behind this must still run
        LOG.error("channel", f"the channel logs could not be closed: {type(exc).__name__}: {exc}")


def _close_board_log(state: AppState) -> None:
    """
    Let the writer finish what is queued, for at most ``serialworker.CLOSE_TIMEOUT``,
    and log every record that did not reach its log.

    Ahead of the pool's shutdown and not behind it. The frame loop has returned,
    so no further fact will be derived and the queue is as long as it will get;
    waiting behind the pool would spend the writer's seconds on a session that
    will not end. The quit is therefore bounded by this wait plus the pool's.

    It raises nothing: the pool's shutdown and ``Bridge.stop`` come after it,
    and a failure to flush a log must not leave a CLI subprocess running.
    """
    writer = state.board_writer
    if writer is None:
        return
    try:
        reports = writer.close()
    except Exception as exc:  # noqa: BLE001 - the shutdown behind this must still run
        LOG.error("board", f"the board logs could not be closed: {type(exc).__name__}: {exc}")
        return
    lost: dict[str, list[str]] = {}
    for report in reports:
        if isinstance(report, boardsync.Outcome) and not report.kept:
            reason = (
                report.result.reason
                if isinstance(report.result, journal_files.Unwritten)
                else "written behind a break in the log"
            )
            lost.setdefault(report.session_id, []).append(reason)
    for session_id, reasons in lost.items():
        LOG.error(
            "board",
            f"{len(reasons)} board record(s) of {session_id} are not in its log at exit:"
            f" {reasons[0]}",
        )


def _close_fleet(state: AppState) -> None:
    """
    Say in each live session's file that pptmstr quit with it running, let the
    fleet writer finish for at most ``fleetsync.CLOSE_TIMEOUT``, and log every
    write that did not land.

    Beside the board log's close and ahead of the pool's shutdown, for that
    function's reasons: the frame loop has returned, so nothing further will be
    derived, and the wait must not be spent behind a session that will not end.
    The live sessions are the roots the store holds that have not ended. A
    session the pool goes on to end is not observed ending -- no frame applies
    it -- so this is the only end its file gets.

    It raises nothing, as ``_close_board_log`` does not.
    """
    writer = state.fleet_writer
    try:
        live = sorted(_live_sessions(state.store.snapshot()))
        for change in fleetsync.shutdown(live, time.time()):
            writer.submit(change)
        reports = writer.close()
    except Exception as exc:  # noqa: BLE001 - the shutdown behind this must still run
        LOG.error("fleet", f"the session files could not be closed: {type(exc).__name__}: {exc}")
        return
    for report in reports:
        if isinstance(report, fleetsync.Outcome) and not report.written:
            assert isinstance(report.result, sessionfile.Unwritten)
            LOG.error(
                "fleet",
                f"{report.session_id}: its session file was not written at exit"
                f" ({', '.join(sorted(report.keys))}): {report.result.reason}",
            )
    _read_fleet_reports(tuple(r for r in reports if isinstance(r, fleetsync.Latched)))


# How long the quit waits for command records still queued to reach the disk.
_COMMAND_FILES_CLOSE_S = 2.0


def _close_commands(state: AppState) -> None:
    """
    Kill every running command's process group and wait a bounded time for
    their ends (``Runner.close``), and log what could not be confirmed dead.

    **Quitting kills what is running; closing a session does not.** Each
    command ends ``Cancelled(SHUTDOWN)`` in its ``end.json``, written by the
    runner on that command's worker. The ``CommandEnded`` each one emits is
    applied by no frame, because none follows: the file is the record, and the
    next start reads it. A command that is only asked gets no end here and
    reads back as lapsed.

    The queued records go first, for at most ``_COMMAND_FILES_CLOSE_S``: a
    ``request.json`` still queued is what a run's record follows. Ahead of the
    pool's shutdown, for ``_close_board_log``'s reasons, and it raises nothing,
    as that does not. The quit is longer by at most the two bounds.
    """
    try:
        files = state.command_files
        if files is not None and not files.close(_COMMAND_FILES_CLOSE_S):
            LOG.error("command", "command records were still being written at exit")
        runner = state.command_runner
        if runner is None:
            return
        running = [
            c.id
            for c in state.store.snapshot().commands.values()
            if c.state is CommandState.RUNNING
        ]
        unconfirmed = runner.close(commandrun.CLOSE_TIMEOUT)
        if running:
            LOG.warn(
                "command",
                f"{len(running)} running command(s) were killed at exit"
                f" ({', '.join(running)}); how each ended is in its {commandfile.END_NAME}",
            )
        for left in unconfirmed:
            LOG.error(
                "command",
                f"{left.command_id} could not be confirmed dead at exit"
                f" (its shell's session {left.pid}): {left.reason}",
            )
        _record_unconfirmed(state, unconfirmed)
    except Exception as exc:  # noqa: BLE001 - the shutdown behind this must still run
        LOG.error("command", f"the commands could not be closed: {type(exc).__name__}: {exc}")


def _record_unconfirmed(state: AppState, unconfirmed: Iterable[commandrun.Unconfirmed]) -> None:
    """
    Put on disk, beside each command's own record, that pptmstr quit without
    seeing it end. The log this is also said to is in memory and on a standard
    output nobody may be reading, and both are gone with the window; the next
    start reads this (``commandfile.write_unconfirmed``).

    Only for a command whose end was not recorded. One that was killed and not
    seen to go has an ``end.json`` that says so itself.
    """
    files = state.command_files
    if files is None:
        return
    snap = state.store.snapshot()
    for left in unconfirmed:
        if left.reason != commandrun.NOT_RECORDED_IN_TIME:
            continue
        held = snap.commands.get(left.command_id)
        if held is None:
            continue
        written = commandfile.write_unconfirmed(
            held.session_id,
            held.id,
            f"pptmstr quit, sent its shell's session SIGTERM, and did not see it end:"
            f" {left.reason}",
            time.time(),
            left.pid,
            files.root,
        )
        if isinstance(written, commandfile.Unwritten):
            LOG.error("command", f"{held.id}: that was not recorded either: {written.reason}")


def _look(command: Command, root: Path | None) -> commandrun.Looked | None:
    """
    What is alive on this machine, now, of a run nobody recorded the end of.
    None when there is nothing to look for: the command is not such a run --
    one the operator released (``released.json``) is not, since that is read
    into its outcome -- no ``started.json`` names its process, or a
    ``gone.json`` says an earlier look saw that process gone. **Reads the disk
    and ``/proc``.**

    A process seen gone is not looked for again. Its pid is handed out to
    something else in time, and a record asked about at every start would in
    the end be asked about a process that only has its number.
    """
    end = command.end
    if end is None or end.outcome != EndUnknown():
        return None
    started = commandfile.read_started(command.session_id, command.id, root)
    if started is None:
        return None
    if commandfile.read_gone(command.session_id, command.id, root) is not None:
        return None
    return commandrun.survivor(started)


def _as_found(command: Command, found: commandrun.Looked, root: Path | None) -> Command:
    """
    ``command``, a run with no recorded end, as a look at the machine leaves
    it. **Writes ``gone.json``** for a process seen gone.

    A file never says a process is alive (``commandfile.read_command``); this
    is where the machine's answer is put on the record. Found -- with its
    shell, or by the tag its processes carry -- the command is one left
    running unsupervised: still ended, never runnable, and owed a row that
    says how to end it. Processes found in its session number with no shell
    and no tag are not known to be the command's: the record says what was
    found (``End.unconfirmed``) and names no survivor, so no row offers to
    kill them. Gone, and not looked for, both leave it a plain
    ``EndUnknown``, which claims nothing about what is alive.
    """
    end = command.end
    assert end is not None
    match found:
        case Survivor():
            outcome = EndUnknown(survivor=found)
            return dataclasses.replace(command, end=dataclasses.replace(end, outcome=outcome))
        case commandrun.Gone(why=why):
            written = commandfile.write_gone(command.session_id, command.id, why, time.time(), root)
            if (
                isinstance(written, commandfile.Unwritten)
                and written.reason != commandfile.ALREADY_RECORDED
            ):
                LOG.warn(
                    "command",
                    f"{command.id}: that its process is gone was not recorded, so it is"
                    f" looked for again at the next start: {written.reason}",
                )
            return command
        case commandrun.Unidentified():
            said = commandrun.unidentified_line(found)
            unconfirmed = said if end.unconfirmed is None else f"{end.unconfirmed}. Also: {said}"
            return dataclasses.replace(
                command, end=dataclasses.replace(end, unconfirmed=unconfirmed)
            )
        case commandrun.NotLooked():
            return command
        case _:
            assert_never(found)


STILL_THERE = "looked again: it is still there"
GONE = "looked again: it was not found, and how it ended is not known: "
# After a ``Gone`` of a record with no tag, which is found by its session alone.
GONE_UNTAGGED = ". A process that left that session with setsid is not something pptmstr can find"

UNIDENTIFIED = (
    "looked again: its shell is gone and what is in its session cannot be said to be this"
    " command, so there is no kill line; its record says what was found"
)
NOT_LOOKED = "could not look again, so this row is as it was: "
RECORD_UNREADABLE = "the record of its process can no longer be read"


def _check_survivor(state: AppState, command_id: CommandId) -> None:
    """
    The row's 'check again' for a command left running unsupervised: look for
    its session once more, off this thread, and put what was found on the
    queue.

    Found, the record is brought up to date. Gone, the command becomes a plain
    ``EndUnknown``: its row leaves the queue and its session may be given
    another command, and ``gone.json`` is written so that it is not looked for
    again. Found without its shell and without a process that carries its tag,
    it becomes an ``EndUnknown`` whose record says what is there and offers
    nothing to kill it with. **Not looked for --
    ``/proc`` could not be read -- nothing is put on the queue**: the row and
    the hold on its session stay as they were, and the line under the row says
    why. A look that fails is not a look that found nothing.

    No ``end.json`` is written by any of these: how the command ended is
    still not known.
    """
    snap = state.frame_snap
    held = None if snap is None else snap.commands.get(command_id)
    files = state.command_files
    if held is None or held.unsupervised is None or held.end is None:
        return
    root = None if files is None else files.root
    plain = dataclasses.replace(held, end=dataclasses.replace(held.end, outcome=EndUnknown()))

    def look() -> None:
        try:
            found = _look(plain, root) or commandrun.NotLooked(RECORD_UNREADABLE)
            if isinstance(found, commandrun.NotLooked):
                state.command_checks.put((command_id, NOT_LOOKED + found.reason))
                return
            now = _as_found(plain, found, root)
            assert now.end is not None
            state.bridge.emit(CommandEnded(command_id, now.end))
            state.command_checks.put((command_id, _looked_again(found)))
        except Exception as exc:  # noqa: BLE001 - a look that failed is said, not raised
            state.command_checks.put((command_id, f"{NOT_LOOKED}{type(exc).__name__}: {exc}"))

    threading.Thread(target=look, name=f"command-check-{command_id}", daemon=True).start()


def _release_survivor(state: AppState, command_id: CommandId) -> None:
    """
    The row's second press of 'release' on a command left running
    unsupervised: the operator lets go of the session it holds, and leaves
    what is running to run. **Nothing is signalled**, and nothing is looked
    for again.

    What is recorded is what the operator was shown: the count of the last
    look (``Released.alive``) and, in ``released.json``, the line that finds
    those processes. Not a fresh look -- a look now could find something
    other than what the operator decided on. The file is written before the
    store is told, off this thread, and a file that could not be written is
    logged and released all the same: the session is let go of in this
    window, and the next start raises the row again.
    """
    snap = state.frame_snap
    held = None if snap is None else snap.commands.get(command_id)
    left = None if held is None else held.unsupervised
    if held is None or left is None or held.end is None:
        return
    released = Released(at=time.time(), alive=left.alive)
    end = dataclasses.replace(held.end, outcome=EndUnknown(released=released))
    look = commandrun.look_line(left)
    files = state.command_files
    session_id = held.session_id

    def record() -> None:
        try:
            if files is not None:
                written = commandfile.write_released(
                    session_id, command_id, released, look, files.root
                )
                if isinstance(written, commandfile.Unwritten):
                    LOG.error(
                        "command",
                        f"{command_id}: its release was not recorded, so the next start shows"
                        f" it again: {written.reason}",
                    )
            LOG.warn(
                "command",
                f"{session_id}: {command_id} released by the operator with {left.alive}"
                f" process(es) still running, not signalled and no longer watched: {look}",
            )
        finally:
            state.bridge.emit(CommandEnded(command_id, end))

    threading.Thread(target=record, name=f"command-release-{command_id}", daemon=True).start()


def _looked_again(found: Survivor | commandrun.Gone | commandrun.Unidentified) -> str:
    """
    What the line under a row says a second look found.
    """
    match found:
        case Survivor():
            return STILL_THERE
        case commandrun.Gone(why=why):
            tagged = why.endswith(commandrun.NONE_TAGGED) or why == commandrun.ANOTHER_BOOT
            return GONE + why + ("" if tagged else GONE_UNTAGGED)
        case commandrun.Unidentified():
            return UNIDENTIFIED
        case _:
            assert_never(found)


def _read_survivor_checks(state: AppState) -> None:
    """Take what the looks that have answered found. On the draw thread."""
    while True:
        try:
            command_id, said = state.command_checks.get_nowait()
        except queue.Empty:
            return
        state.command_checked[command_id] = f"{said} ({time.strftime('%H:%M:%S')})"


def _log_look(session_id: str, command_id: CommandId, found: commandrun.Looked) -> None:
    """
    Say in the log what a start found of a run with no recorded end, where
    that is something the operator has to act on or was not told.
    """
    match found:
        case Survivor():
            outside = f", and {len(found.escaped)} outside it" if found.escaped else ""
            what = (
                f"its shell's session {found.pid}, {found.members} process(es){outside}"
                if found.shell
                else f"its shell (pid {found.pid}) is gone and {found.alive} process(es)"
                f" started with its {COMMAND_TAG} are alive"
            )
            LOG.error(
                "command",
                f"{session_id}: {command_id} is STILL RUNNING with nothing holding it:"
                f" {what}. To end it: {commandrun.kill_line(found)}",
            )
        case commandrun.Unidentified():
            LOG.error(
                "command", f"{session_id}: {command_id}: {commandrun.unidentified_line(found)}"
            )
        case commandrun.NotLooked(reason=reason):
            # Where nothing can ever be looked for, saying so of every record at
            # every start says nothing.
            if reason not in (commandrun.NO_PROC, commandrun.NOT_ON_RECORD):
                LOG.warn(
                    "command",
                    f"{session_id}: {command_id} has no recorded end and could not be looked"
                    f" for, so whether it is still running is not known: {reason}",
                )
        case commandrun.Gone():
            pass
        case _:
            assert_never(found)


def _restore_commands(state: AppState, session_id: str) -> None:
    """
    Read one session's command records back and put what they hold on the
    queue (``intents.CommandsRestored``). **Blocks on the disk**: called on the
    recall worker, and on a worker thread from a resume.

    Once per session per process (``CommandFiles.claim_restore``): after the
    first read this window holds everything the files do, and the store skips
    a command it already has.

    Nothing comes back open -- ``commandfile.restore`` yields only ended
    commands, and the store refuses a batch that holds any other. A run with
    no recorded end is looked for on this machine (``_look``), and one found
    alive comes back ended all the same, as a command left running
    unsupervised. What could not be read is logged here, once, and counted for
    the status bar.

    **A command this window already holds is not looked for.** A session
    resumed in the window that is running its command has that command on disk
    as a run with no end, and its process alive: found, it would be reported
    as running with nothing holding it while this window's runner holds it.
    The store skips such a record, and so does the look.
    """
    files = state.command_files
    if files is None or not files.claim_restore(session_id):
        return
    restored = commandfile.restore(session_id, files.root)
    if restored.commands:
        held = state.store.snapshot().commands
        looked = []
        for command in restored.commands:
            found = None if command.id in held else _look(command, files.root)
            if found is None:
                looked.append(command)
                continue
            looked.append(_as_found(command, found, files.root))
            _log_look(session_id, command.id, found)
        state.bridge.emit(CommandsRestored(session_id, tuple(looked)))
    for command_id, reason in restored.unreadable:
        LOG.warn(
            "command",
            f"{session_id}: the record of {command_id} cannot be read, so it is not shown"
            f" and its files are left as they are: {reason}",
        )
    for command_id in restored.newer:
        LOG.warn(
            "command",
            f"{session_id}: {command_id} has a file written by a newer build; it is read"
            " from the keys this one knows",
        )
    if restored.problem is not None:
        LOG.warn("command", f"{session_id}: its commands were not all read: {restored.problem}")
    if restored.unreadable or restored.newer or restored.problem is not None:
        files.fell_short(
            len(restored.unreadable), len(restored.newer), int(restored.problem is not None)
        )


# What lists the sessions the CLI can resume, for the recall: every project's
# transcripts. ``fleetsync.recall``'s own default, named so ``_start`` can be
# handed another.
Lister = Callable[[], Iterable[SessionRow]]


# Where the README says what to do about a board log left at the old path, by
# the heading it is under. A test holds this to a heading the README has.
README_BOARD_LOG_HEADING = "The board is written to disk, and nothing deletes it"
_README_BOARD_LOG = f"README, '{README_BOARD_LOG_HEADING}'"


def _migrate_board_logs() -> boardsync.Migration:
    """
    Carry the board logs kept under the old path to their sessions' own
    directories (``boardsync.migrate``), and say what was not carried.

    **Synchronous, once, before the window opens and before any writer exists**:
    a log read or appended to while this ran could be reached by either name.
    One listing and a rename per entry, and unbounded on a mount that hangs --
    so the line before the call is what a start that never finishes is
    attributed to.
    """
    LOG.info(
        "board",
        f"moving board logs from {boardsync.legacy_root()} to {sessionfile.root()}"
        " (one rename each; a start that stops here is waiting on that directory)",
    )
    migration = boardsync.migrate()
    if migration.unlisted is not None:
        LOG.error(
            "board",
            f"{boardsync.legacy_root()} could not be listed, so no board log was moved"
            f" ({migration.unlisted}); a session resumed from one there runs unrecorded",
        )
    for moved in migration.moved:
        if moved.unlinked is not None:
            LOG.warn(
                "board",
                f"{moved.session_id}: its board log was moved to {moved.target}, and no"
                f" link could be left at {moved.source} ({moved.unlinked}); another pptmstr"
                " appending by the old name starts a second history there",
            )
    for left in migration.left:
        LOG.warn(
            "board",
            f"{left.name}: its board log was left at the old path {left.source}:"
            f" {left.reason}."
            + (
                " It has records in two places and runs unrecorded when resumed, until one"
                f" history is left ({_README_BOARD_LOG})"
                if left.twice
                else " It is read from there and runs unrecorded when resumed, until that"
                f" directory is moved ({_README_BOARD_LOG})"
            ),
        )
    if migration.moved:
        LOG.info("board", f"moved {len(migration.moved)} board log(s)")
    return migration


def _recall_fleet(state: AppState, list_sessions: Lister | None) -> None:
    """
    Read the session files and put each session that is on the fleet back as a
    closed card. **The body of the recall worker**: ``fleetsync.recall`` reads a
    file per session and then lists every transcript the CLI holds.

    Each card is an intent through the bridge, so the store builds it on the
    draw thread like any other record, in the order the files gave: most
    recently active first. The fleet writer is told of the session before the
    card is emitted, since removing the card is a change to that file.

    Each recalled session's command records are read back behind its card
    (``_restore_commands``), every one of them ended.

    **A card is all this makes of a session.** Nothing is handed to the pool, no board log is
    read and nothing is added to ``board_logs``: a session with an entry there
    would have its log skipped when it is resumed (``_launch``).

    Where the CLI's naming puts each transcript is worked out here, because the
    naming resolves the directory, and assigned whole before the first card:
    the pane that draws it looks a path up and computes none. Not for a session
    the CLI no longer lists, whose card says the transcript is gone.

    Everything that fell short is logged once, here, and ``state.fleet`` is what
    the status bar goes on saying it from.
    """
    try:
        root = state.fleet_writer.root
        fleet = (
            fleetsync.recall(root)
            if list_sessions is None
            else fleetsync.recall(root, list_sessions)
        )
        paths: dict[str, str] = {}
        for card in fleet.sessions:
            if card.cwd and card.recalled.transcript is not TranscriptPresence.GONE:
                try:
                    where = session_details.transcript_for(card.cwd, card.session_id)
                    paths[card.session_id] = str(where)
                except Exception:  # noqa: BLE001 - the card is worth more than its path
                    continue
        state.closed_paths = paths
        for card in fleet.sessions:
            state.fleet_writer.admit(card.session_id)
            state.bridge.emit(card)
        _say_recall(fleet)
        # After the cards and before the answer is published: a reader that
        # waits for ``fleet`` finds every restored command already queued.
        for card in fleet.sessions:
            try:
                _restore_commands(state, card.session_id)
            except Exception as exc:  # noqa: BLE001 - the cards are worth more than this
                LOG.error(
                    "command",
                    f"{card.session_id}: its commands could not be read back:"
                    f" {type(exc).__name__}: {exc}",
                )
        state.fleet = fleet
    except Exception as exc:  # noqa: BLE001 - a worker's exception is otherwise never seen
        reason = f"{type(exc).__name__}: {exc}"
        LOG.error("fleet", f"the fleet could not be recalled: {reason}")
        LOG.debug("fleet", traceback.format_exc())
        # Kept for the status bar: the log line is said once, and ``fleet``
        # staying None is also what a recall still on its way looks like.
        state.recall_failed = reason


def _say_recall(fleet: fleetsync.Fleet) -> None:
    """
    One line for what was recalled and one for each way the recall fell short.
    """
    gone = sum(1 for s in fleet.sessions if s.recalled.transcript is TranscriptPresence.GONE)
    LOG.info(
        "fleet",
        f"recalled {len(fleet.sessions)} closed session(s)"
        + (f", {gone} with no transcript left" if gone else "")
        + (f", {len(fleet.killed)} that never recorded an end" if fleet.killed else "")
        + (f"; {len(fleet.detached)} removed from the fleet earlier" if fleet.detached else ""),
    )
    for session_id, reason in fleet.unreadable:
        LOG.warn(
            "fleet",
            f"{session_id}: its session file cannot be read, so it has no card and the"
            f" file is left as it is: {reason}",
        )
    if fleet.problem is not None:
        LOG.warn("fleet", f"the session files were not all read: {fleet.problem}")
    if fleet.unlisted is not None:
        LOG.warn(
            "fleet",
            "the CLI's transcripts could not be listed, so no closed card can say whether"
            f" its session can still be resumed: {fleet.unlisted}",
        )


def _ensure_config_files(state: AppState) -> None:
    """
    Make the operator's settings, session list and templates directory exist
    under the configuration directory (``configfiles.ensure_config_files``), so
    a contained session's sandbox binds over a real file and directory and
    cannot make either itself. Never overwrites: a file already there is the
    operator's. What could not be made, or a ``templates`` that is not a
    directory, is said in LOG and in front of the operator, and left as it is.
    """
    # The settings file's directory is the configuration directory, asked at the
    # call (tests/test_settings.py holds the two together). Asked through it
    # because a function that calls ``config_dir`` is taken there for a path
    # deriver and called with nothing, and this one makes directories.
    for unmade in configfiles.ensure_config_files(settings_mod.settings_path().parent):
        LOG.warn("app", f"{unmade.path}: {unmade.reason}")
        _not_done(
            state,
            f"pptmstr's configuration: {drawable.text(str(unmade.path))}:"
            f" {drawable.text(unmade.reason)}",
        )


def _start(
    args: argparse.Namespace,
    found: settings_mod.Loaded,
    *,
    list_sessions: Lister | None = None,
) -> AppState:
    """
    The state a process begins with: what the settings file said, the command
    line over it, a board writer only where a board is to be recorded, and the
    closed fleet on its way.

    ``found.board_log_unread`` is kept beside the settings and not folded into
    them. ``board_log`` is already off wherever it is set, so no writer is built;
    the reason is what tells the pane this was not the operator's choice and
    tells ``_save`` not to write it back.

    **The order is the content.**

    1. The board logs are moved, where a board is to be recorded, before any
       writer exists and before anything can be resumed (``_migrate_board_logs``).
       Then every channel log is read (``_restore_channels``), and the links
       are the first intent queued, once the bridge exists.
    2. The state and its writers are built. Neither writer touches the disk
       until it is handed something. Before either, the operator's config
       files are made to exist where absent (``_ensure_config_files``), ahead
       of any session that could launch contained.
    3. The recall worker is started, last: it emits into a bridge that exists
       and admits to a writer that exists. Its cards arrive on whichever frame
       follows its read; a launch that beats one wins, since a recall replaces
       no record (``intents.SessionRecalled``).

    Under the fake driver none of the three touches the disk: no move, no board
    writer, no recall, and a fleet writer that is told of no session. Nor is
    there a command runner or a writer of command records: a command approved
    there is ended at once as never started.

    ``list_sessions`` is the lister the recall asks; None is every transcript
    the CLI holds, which is the operator's real ``~/.claude/projects``.
    """
    loaded = found.settings
    if args.theme:
        loaded = loaded.merged(theme=args.theme)
    if args.fps_idle is not None:
        loaded = loaded.merged(fps_idle=args.fps_idle)
    if args.cap is not None:
        loaded = loaded.merged(concurrency_cap=args.cap)

    recorded = loaded.board_log and not args.fake
    migration = _migrate_board_logs() if recorded else None
    restored = _restore_channels() if recorded else None
    mail: tuple[Concern, ...] = ()
    pauses: tuple[tuple[ChannelId, Pause], ...] = ()
    told = _Told()
    lifts: tuple[tuple[ChannelId, float, frozenset[str]], ...] = ()
    checked_in: tuple[tuple[ChannelId, float, float, bool], ...] = ()
    stopped: tuple[tuple[ChannelId, PeerStop], ...] = ()
    contracts: tuple[tuple[ChannelId, tuple[channel_contracts.Contract, ...]], ...] = ()
    if restored is not None and not isinstance(restored, channel_log.Unlisted):
        restored, mail = _read_conversations(
            restored,
            channel_log.FileChannels(),
            boardlog.Clock(wall=time.time(), monotonic=time.monotonic()),
        )
        pauses = _read_pauses(restored, channel_log.FileChannels())
        told = _read_told(restored, channel_log.FileChannels())
        lifts, checked_in = _read_remembered(restored, channel_log.FileChannels())
        stopped = _read_stopped(
            restored,
            channel_log.FileChannels(),
            boardlog.Clock(wall=time.time(), monotonic=time.monotonic()),
        )
        restored = _read_charters(restored, channel_log.FileChannels())
        contracts = _read_contracts(restored, channel_log.root())

    state = AppState(
        store=Store(),
        bridge=Bridge(),
        settings=loaded,
        board_log_unread=found.board_log_unread,
        fake=bool(args.fake),
        migration=migration,
        link_mail=LinkMail(mail),
    )
    state.pool = SessionPool(state.bridge, cap=state.settings.concurrency_cap)
    # How an operator's edit of a request's ``repo`` is read before its approve.
    state.review.reread = functools.partial(_reread_request, state)
    if not args.fake:
        # Before any session exists, so before any can launch contained.
        _ensure_config_files(state)
    if recorded:
        # Builds nothing on disk: a session's directory is made by its first record.
        state.board_writer = boardsync.BoardWriter()
        state.channel_writer = channel_log.ChannelWriter(channel_log.FileChannels())
    if isinstance(restored, channel_log.Unlisted):
        state.channels_unlisted = restored.reason
    elif restored is not None:
        # First in the queue: ahead of every recalled card and every launch.
        state.bridge.emit(
            ChannelsRestored(
                channels=tuple(
                    each.channel
                    for each in restored
                    if each.channel is not None and each.withheld is None
                ),
                pauses=pauses,
                untold=told.untold,
                untold_swept=told.swept,
                untold_unknown=told.unknown,
                lifts=lifts,
                checked_in=checked_in,
                stopped=stopped,
                contracts=contracts,
            )
        )
    state.pending_layout = args.layout
    state.command_host = _command_host()
    if state.command_host.no_shell is not None:
        LOG.warn(
            "command",
            f"no command an agent asks for can be run from here: {state.command_host.no_shell}",
        )
    if not args.fake:
        # Neither touches the disk or starts a thread until it is handed
        # something. On the fleet writer's root, which is where a session's
        # other files are.
        state.command_files = CommandFiles(state.fleet_writer.root)
        state.command_runner = _new_command_runner(state)
        # A daemon, as the writers' workers are: a listing held by a dead mount
        # must not hold the exit.
        threading.Thread(
            target=_recall_fleet, args=(state, list_sessions), name="fleet-recall", daemon=True
        ).start()
    return state


# The signals that end pptmstr as closing its window does. Without a handler
# ``SIGTERM`` and ``SIGHUP`` kill the process where it stands: no ``finally``, so
# nothing closes the runner, and a running command is left with no timeout and
# no window. ``SIGINT`` without one is Python's ``KeyboardInterrupt``, raised in
# whichever frame callback runs next and thrown through the window loop's C++.
EXIT_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


def exit_on_signals(request_exit: Callable[[], None]) -> Callable[[], None]:
    """
    Have each of ``EXIT_SIGNALS`` ask the window loop to end, so that the
    ``finally`` in ``main`` runs and ``_shut_down`` kills what is running.
    Returns what ``main`` calls once the loop has returned.

    The handler takes no lock: Python runs it on the main thread between two
    bytecodes, which may be inside anything. The first thing it does is put the
    default action back for **every** one of the signals, so that the second
    signal, whichever it is, kills a shutdown that has hung -- a terminal that
    closes sends ``SIGHUP`` and a session manager follows with ``SIGTERM``.
    For ``SIGINT`` that is the kernel's default and not Python's.

    After the loop has returned the handler asks for nothing:
    ``request_exit`` belongs to a loop that no longer exists, and the shutdown
    the signal wants is already under way. The first signal then only arms the
    second.

    **What this does not cover.** ``SIGKILL`` and the kernel's out-of-memory
    killer cannot be handled, and a crash in native code runs nothing. After
    those a command is still running; its record names its shell's session,
    and the next start finds it (``_look``).
    """
    loop_over = False

    def handler(signum: int, frame: object) -> None:
        for each in EXIT_SIGNALS:
            signal.signal(each, signal.SIG_DFL)
        if not loop_over:
            request_exit()

    def the_loop_returned() -> None:
        nonlocal loop_over
        loop_over = True

    for signum in EXIT_SIGNALS:
        signal.signal(signum, handler)
    return the_loop_returned


def _ask_window_to_close() -> None:
    hello_imgui.get_runner_params().app_shall_exit = True


def _text_overrides(
    args: argparse.Namespace, loaded: settings_mod.Settings
) -> settings_mod.Settings:
    """
    The command line's say over how text is set, for this run and not saved, as
    ``_start`` gives it the say over the theme, the idle rate and the cap.

    Apart from ``_start`` because only ``main``'s parser declares these four: a
    caller of ``_start`` that builds its own command line names none of them.
    """
    if args.typeset is not None:
        loaded = loaded.merged(typeset=args.typeset == "on")
    if args.prose is not None:
        loaded = loaded.merged(
            **settings_mod.legacy_faces("mono" if args.prose == "mono" else "roboto")
        )
    if args.faces is not None:
        loaded = loaded.merged(**settings_mod.legacy_faces(args.faces))
    if args.text_scale is not None:
        loaded = loaded.merged(typeset_scale=args.text_scale)
    return loaded


def _load_user_templates(
    directory: Path | None = None,
) -> tuple[template_files.TemplateRefused, ...]:
    """
    Load the operator's template files into the registry, once, before anything
    reads ``templates.names()`` (the templates record's R8), and log one line for
    each file that did not load and why (R7).

    **Never stops the app.** A file that refuses is a value the loader returns;
    anything else the load raises is caught here, said, and the run goes on
    with the built-in templates alone -- a malformed file costs that template,
    never the start.
    """
    where = template_files.templates_dir() if directory is None else directory
    try:
        refused = template_files.load_user_templates(directory)
    except Exception as exc:  # noqa: BLE001 - a template file must not stop the start
        LOG.error(
            "templates",
            f"the template files under {where} were not loaded, and only the built-in"
            f" templates are offered: {type(exc).__name__}: {exc}",
        )
        templates.use_loaded(())
        return (template_files.TemplateRefused(where, f"{type(exc).__name__}: {exc}"),)
    for each in refused:
        LOG.warn("templates", f"template {each.path.name} was not loaded: {each.reason}")
    return refused


def _template_refusal(name: str, refused: tuple[template_files.TemplateRefused, ...]) -> str | None:
    """
    Why ``--template name`` cannot be used, or None when it names a template
    that loaded: the file's own reason when a file of that name refused (R7),
    and the templates there are otherwise.
    """
    if templates.by_name(name) is not None:
        return None
    for each in refused:
        if each.path.stem == name:
            return f"template {name!r} was not loaded from {each.path}: {each.reason}"
    return f"no template is called {name!r}; the templates are {', '.join(templates.names())}"


def main(argv: list[str] | None = None) -> int:
    # Ahead of the parser, which lists the templates: loaded once, so their
    # order is the same for the whole run (R8).
    refused_templates = _load_user_templates()
    ap = argparse.ArgumentParser(description="pptmstr - multi-agent orchestrator")
    # Answered by `pptmstr.__main__` before this module is imported; declared
    # here so that --help lists it and a caller of this function gets the same.
    ap.add_argument(
        "--version",
        action="store_true",
        help="print what is running and what the tree pins, open no window, and exit",
    )
    ap.add_argument("--theme", default=None, help="override the persisted theme")
    ap.add_argument("--fake", action="store_true", help="run the fake driver (no SDK, no cost)")
    ap.add_argument(
        "--task",
        action="append",
        default=None,
        help="run a real agent on this task; repeat for concurrent sessions",
    )
    ap.add_argument("--model", default=None, help="model for --task")
    ap.add_argument(
        "--effort",
        default=None,
        choices=EFFORT_LEVELS,
        help="reasoning effort for --task; absent is the model's own default",
    )
    ap.add_argument("--cap", type=int, default=None, help="max concurrent sessions")
    ap.add_argument("--cwd", default=".", help="working directory for --task sessions")
    ap.add_argument(
        "--template",
        default="solo",
        # Not ``choices``: a name whose file refused is answered with that file's
        # reason (``_template_refusal``), not argparse's "invalid choice".
        metavar="{" + ",".join(templates.names()) + "}",
        help="team shape for --task sessions",
    )
    ap.add_argument("--fps-idle", type=float, default=None)
    # Like --theme: overrides for this run, not saved. A screenshot run has a
    # throwaway HOME and reads nobody's settings, so comparing the two renderers
    # from the command line needs a way to say which one.
    ap.add_argument(
        "--typeset",
        choices=("on", "off"),
        default=None,
        help="set text through the layout library, or with the renderers before it",
    )
    ap.add_argument(
        "--prose",
        choices=("proportional", "mono"),
        default=None,
        help="typeset prose proportional, or every role monospace (--faces mono)",
    )
    ap.add_argument(
        "--faces",
        choices=tuple(settings_mod.LEGACY_FACES),
        default=None,
        help="a named set of role choices, as a saved typeset_faces is read; wins over --prose",
    )
    ap.add_argument(
        "--text-scale",
        type=float,
        default=None,
        help="typeset text's size as a multiple of the UI font's",
    )
    ap.add_argument(
        "--layout",
        default=None,
        choices=(TRIAGE, FOCUS),
        help=f"start in {TRIAGE} (the queue) or {FOCUS} (one conversation)",
    )
    args = ap.parse_args(argv)
    if args.version:
        return version_mod.main()
    unusable = _template_refusal(args.template, refused_templates)
    if unusable is not None:
        ap.error(unusable)

    state = _start(args, settings_mod.read())
    state.templates_refused = refused_templates
    state.settings = _text_overrides(args, state.settings)
    theme.set_theme(state.settings.theme)
    _configure_typeset(state.settings)

    runner = hello_imgui.RunnerParams()
    runner.app_window_params.window_title = "pptmstr"
    runner.app_window_params.window_geometry.size = (1500, 900)
    runner.app_window_params.restore_previous_geometry = True
    runner.imgui_window_params.show_menu_bar = True
    runner.imgui_window_params.show_menu_app = False
    # Our own View, drawn by ``_menus``: hello_imgui's is drawn first whatever is
    # asked, and its labels and items are not ours to choose (``main_menu``).
    runner.imgui_window_params.show_menu_view = False
    runner.imgui_window_params.show_menu_view_themes = False
    runner.imgui_window_params.show_status_bar = True
    runner.imgui_window_params.show_status_fps = False
    runner.imgui_window_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    runner.imgui_window_params.background_color = P.bg.vec4
    panels = _panels(state)
    runner.docking_params = _triage_layout(panels)
    runner.alternative_docking_layouts = [_focus_layout(panels)]
    runner.remember_selected_alternative_layout = True
    state.runner = runner
    runner.ini_folder_type = hello_imgui.IniFolderType.app_user_config_folder
    # None is a runner that keeps no ini, and then there is no saved layout to keep.
    ini = hello_imgui.ini_settings_location(runner)
    if ini is not None:
        _keep_saved_layouts(Path(ini))

    runner.fps_idling.enable_idling = True
    runner.fps_idling.fps_idle = state.settings.fps_idle

    def post_init() -> None:
        # Recover from an unbalanced ImGui stack instead of aborting the process.
        # This is what makes `guarded` safe: a panel that raises mid-draw leaves a
        # child or table open, and the default behaviour is to assert and die.
        io = imgui.get_io()
        io.config_error_recovery = True
        io.config_error_recovery_enable_assert = False
        io.config_error_recovery_enable_debug_log = True
        io.config_error_recovery_enable_tooltip = False
        LOG.info("app", f"theme {state.settings.theme}")
        # Once the modules, the fonts and the window are made: what start-up built
        # stays, and the collector stops walking it (``_settle_gc``).
        _settle_gc()
        _GC.settled_at = _GC.input_at = time.monotonic()

    def pre_frame() -> None:
        begin_frame(state)
        # Full speed while anything is genuinely working; idle while everything is
        # done or parked on the operator. AWAITING_APPROVAL counts as idle, which is
        # I8 showing up as a CPU number rather than a claim.
        snap = state.frame_snap
        working = snap is not None and snap.any_active
        runner.fps_idling.enable_idling = not working

    runner.callbacks.load_additional_fonts = typeset.load_application_fonts
    runner.callbacks.post_init = post_init
    # Guarded too: an exception here would stop intents being applied, which is
    # bad, but killing the window loses every session, which is worse.
    runner.callbacks.pre_new_frame = guarded("frame", pre_frame)
    runner.callbacks.show_menus = guarded("menu", lambda: _menus(state))
    runner.callbacks.show_status = guarded("status bar", lambda: _status_bar(state))
    runner.callbacks.post_render_dockable_windows = guarded(
        "overlays", lambda: _draw_overlays(state)
    )

    runner.callbacks.before_exit = _before_exit

    state.bridge.start()
    # On the loop, not on the frame loop: the frame loop is one of the things being
    # watched, and a watchdog dies with the thread it runs on. See `watch`.
    state.bridge.submit(watch(state))
    if args.fake:
        state.driver = FakeDriver(state.bridge)
        state.bridge.submit(state.driver.run())
    if args.task:

        _cli_cwd = os.path.realpath(os.path.expanduser(args.cwd))

        async def launch_initial() -> None:
            # Submitting from the loop thread keeps every mutation of the pool on
            # one thread, so it needs no lock of its own.
            for task_text in args.task:
                _launch(
                    state,
                    LaunchSpec(
                        task=task_text,
                        model=args.model or model_catalog.DEFAULT_MODEL,
                        # Resolved for the same reason `LauncherState.spec` resolves
                        # it: a relative cwd makes every absolute write unplaced and
                        # the divergence reading silently empty. `--cwd` defaults to
                        # ".", so the headless path is the one most likely to hit it.
                        cwd=_cli_cwd,
                        session_base=tree.session_base(_cli_cwd),
                        template=args.template,
                        effort=args.effort,
                    ),
                    origin=CLI_ORIGIN,
                )

        state.bridge.submit(launch_initial())
        LOG.info("app", f"{len(args.task)} task(s), cap {state.settings.concurrency_cap}")

    # A click on a link in any markdown view goes through the link policy, and a
    # link it refuses says why under the mouse. Before the loop, where no view
    # exists yet: a change of handler makes every view again (``follow_links``).
    typeset.follow_links(links.follow, refusal=links.followable)
    figure_render.install(typeset.figure_fonts)
    the_loop_returned = exit_on_signals(_ask_window_to_close)
    try:
        immapp.run(runner)
    finally:
        the_loop_returned()
        _shut_down(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
