"""
A break-glass command on disk: ``sessions/<session id>/commands/<command id>/``.

**The layout.** One directory per command, named by its id, holding at most
ten files and one review per reviewer, each of which is written once::

    request.json      what the agent asked, and when
    run.json          what was approved and by whom: the string, the shell, the
                      bound; or the grant, its values and the argument vector
    started.json      the process that came of it: its pid, its group, when it began,
                      and the environment entry everything it starts carries
    end.json          how it ended, and the end of what it printed
    unconfirmed.json  pptmstr quit before it saw the end, and why it did not see it
    gone.json         a later pptmstr looked for the process and saw it was not there
    released.json     the operator let go of the session a process found running held
    delivered.json    when its asker was first handed how it ended
    output.log        what the process wrote, from the start, up to MAX_LOG_BYTES
    output.tail       the last MAX_TAIL_FILE_BYTES of it, only when the log was cut
    review-<role>.json  one agent's read of the command (``command.Review``), as it
                      filed it: who, the role it had, its finding, when; a
                      second agent under the same role -- a later run hands
                      role names out again -- writes review-<role>.2.json

The state of a command is which of ``request.json``, ``run.json`` and
``end.json`` exist. There is no status key to disagree with them, and no file is
a later version of another.

``started.json``, ``unconfirmed.json``, ``gone.json``, ``released.json`` and
``delivered.json`` change no state. The
first exists because ``run.json`` is on disk before the process is, and so
cannot name it: it is what lets a process that outlived pptmstr be found from
its record. The second is what a quitting pptmstr leaves for a command it could
not wait for, and it is read only while there is no ``end.json`` -- an end
written after it is the better account. The third is what stops the looking:
a pid is handed out again once its process has gone, so a record that is
looked for at every start would sooner or later be matched against a process
that only has its number, and a process seen gone once stays gone. It is not an
end -- how the command ended is as unknown as it was. The fourth stops the
looking too, and is read into the outcome (``EndUnknown.released``): the
operator saw the process alive and chose to leave it running, so it holds the
session no longer and is not raised again, and what was found then is kept for
whoever asks later. The fifth is ``Command.first_delivered_at``, written by a
read and not by the operator or the runner, as ``boardlog.AnswerDelivered`` is
for a decision and for the same reason: without it a command restored after a
restart would tell its asker that an end it has read was never read. None of
the five is needed to read a command, so one that cannot be read is read as
absent and makes nothing unreadable.

**Whether a missing ``delivered.json`` means unread** is said by ``request.json``:
a build that writes ``delivered.json`` puts ``"reads_recorded": true`` in every
request it writes (``READS_RECORDED_KEY``). A command without that key was
recorded by a build that kept reads in memory only, so the absence of the file
says nothing about it, and it reads with ``Command.delivery_kept`` False. So does
one whose ``delivered.json`` is there and cannot be read. Adding the key needs
no new ``FORMAT``: a build that does not know it ignores it and reads the
request as it always did.

**What the command writes** is ``"writes"`` in ``request.json``: the string
``"nothing"``, or a list of ``{"environment", "target"}`` objects; ``"undo"``
beside it is the asker's way back. Both are the asker's statements. Neither is
written when the command did not state it, and a request without ``"writes"``
reads as ``Command.writes`` None -- "not stated" -- and never as ``NOTHING``. The
same reasoning as ``reads_recorded`` keeps ``FORMAT`` at 1: an older build
ignores the keys and claims nothing about what the command writes.

**A ``writes`` or ``undo`` that is present and malformed marks that key, not the
command.** Neither is needed to say what ran, and a request is the record of a
command that may have run outside the sandbox: hiding it for an optional key
would cost the operator that record. So the key reads as None, and
``Command.unreadable`` holds it with the reason, which every reader draws as
``UNREADABLE_IN_FILE`` -- never as "not stated" and never as ``NOTHING``. Every
other key of ``request.json`` keeps the rule below: missing or mistyped, the
command is unreadable. This is how a file reads, not what is written; ``FORMAT``
is unchanged.

**Every file is created once and nothing is overwritten or deleted.** A JSON file
is written whole to a temp name in the command's directory, flushed to the device,
and *linked* to its name; ``output.log`` is opened with ``O_EXCL``. Both fail in
the kernel on a name that is taken, so a second write of any file is
``Unwritten`` and the first one's bytes are as they were. No function here
removes anything but the temp file a write made for itself. These records say
what ran on the operator's machine, outside the sandbox, and a record of that
which could be replaced would be worth less than none.

**Nothing is read back open.** ``read_command`` returns a command that has ended
or a reason, whatever is in the directory: a request with no end reads as
``Lapsed`` and a run with no end as ``EndUnknown``. An asked command is a row
with a Run button and a running one is a row that says a process is alive, and
both are facts about this process and the window the operator is looking at. A
file is not evidence of either -- so no file, however it got there, becomes a
row that can be pressed. The synthesised end is not written back: it is what the
absence of ``end.json`` means, and writing it would turn "pptmstr did not see
this end" into a record that says somebody did.

**Versioning.** Each JSON file carries ``format``, which is ``FORMAT`` and
changes only when a file written by the new build would be misread by this one.
A key this build does not know is ignored. A file whose ``format`` is newer is
read from the keys this build knows, is named in ``Restored.newer``, and nothing
is added to its directory by this build.

**A granted run is ``run.json`` of ``GRANTED_FORMAT``**, and every other file,
and the operator's run, stays at ``FORMAT``. Because a newer file is read from
the keys a build knows, a newer format alone would not stop a build that
predates grants from showing a granted run as the operator's: it would read
``text`` and ``shell`` and make a ``Run``. So a granted ``run.json`` holds
neither. It holds ``"approval"``, with the template as typed, its resolved
program, the values and the argument vector. A build that predates grants finds
no ``text``, and names the command unreadable and newer instead of showing it.
A ``run.json`` with no ``"approval"`` is the operator's, and one of ``FORMAT``
that has one was not written by any build. A granted run is never asked, so
nothing else writes its ``request.json``: ``write_run`` writes it first, on the
runner's thread, and so it is on disk before the run that follows it. A required
key that is missing or of the wrong type makes that file unreadable, with the
reason; the command it belongs to is then reported and not shown, and every other
command is unaffected.

**Two pptmstr windows.** Exclusive create is the whole of the arrangement: of two
writers of one file the second is refused and told, and neither tears the other.
What it does not order is two *different* files. One window recording a refusal
while another records a run can leave ``run.json`` beside an ``end.json`` that
says there was no run; each write checks for the other's file first, nothing
locks the interval between the check and the link, and a directory that loses
that race reads as ``Unreadable`` -- never as open, and never as a guess.

**Nothing here is in the snapshot, nothing here starts a thread, and every function
that touches the disk blocks.** Which thread calls it belongs to whoever wires this.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import itertools
import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, assert_never

from . import drawable, jsonfields, sessionfile
from .command import (
    BY_OPERATOR,
    MAX_CGROUP_CHARS,
    NOTHING,
    Approval,
    Cancelled,
    CancelledBy,
    Command,
    End,
    EndUnknown,
    Exited,
    Granted,
    Lapsed,
    NotStarted,
    Outcome,
    Refused,
    Released,
    Review,
    Run,
    Started,
    TimedOut,
    Withdrawn,
    Writes,
    WriteTarget,
    is_tag_digest,
)
from .grant import Grant
from .grant import Refused as GrantRefused
from .grant import parse as parse_template
from .ids import is_command_id
from .ondisk import create_once, read_regular, sync_directory

# The format this build writes, and the newest whose directory it adds to.
FORMAT = 1
# The format of a granted run's ``run.json``, which no build before grants can read.
GRANTED_FORMAT = 2
# In ``run.json``: who approved the run, written only for a granted one.
APPROVAL_KEY = "approval"

COMMANDS_DIR = "commands"
REQUEST_NAME = "request.json"
RUN_NAME = "run.json"
END_NAME = "end.json"
STARTED_NAME = "started.json"
UNCONFIRMED_NAME = "unconfirmed.json"
GONE_NAME = "gone.json"
RELEASED_NAME = "released.json"
DELIVERED_NAME = "delivered.json"
# In ``request.json``: this command's first read is recorded in ``DELIVERED_NAME``.
READS_RECORDED_KEY = "reads_recorded"
# In ``request.json``: what the asker says the command writes, and how to undo it.
# Either may be absent, and an absent ``writes`` is "not stated", never "nothing".
WRITES_KEY = "writes"
UNDO_KEY = "undo"
LOG_NAME = "output.log"
TAIL_NAME = "output.tail"

# The most one JSON file may hold. A write refuses a longer one and a read takes
# no more than this from a name, so what was written can always be read back.
# Text is written as ASCII escapes, at most twelve bytes a character, and the
# longest text any of the three holds is a few thousand characters.
MAX_JSON_BYTES = 1 << 18

# How much of a command's output is kept from its start, and how much of its end
# is kept beside that when the start did not hold all of it.
MAX_LOG_BYTES = 8 << 20
MAX_TAIL_FILE_BYTES = 64 << 10

# The most directory entries one ``restore`` takes from ``commands/``.
MAX_COMMANDS = 10_000

ALREADY_RECORDED = "already recorded"


@dataclass(frozen=True, slots=True)
class Written:
    """
    The file is on disk under ``path``, whole, and was not there before.
    """

    path: Path


@dataclass(frozen=True, slots=True)
class Unwritten:
    """
    Nothing was written, whatever was there is as it was, and why.

    A value rather than an exception for the reason ``journal.files.Unwritten`` is
    one. ``reason`` is ``ALREADY_RECORDED`` exactly when the name was taken.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class Unreadable:
    """
    The directory does not hold a command this build can read, and why. It is
    reported and never shown as a command.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class Restored:
    """
    What one session's ``commands/`` holds.

    ``commands`` are in the order they were asked, and every one of them has
    ended. ``unreadable`` pairs an id with the reason its directory gave no
    command. ``newer`` names the commands, readable or not, that a later build
    wrote a file of. ``problem`` is not None when this is not the whole
    directory: it could not be listed, or it holds more than ``MAX_COMMANDS``
    entries.
    """

    commands: tuple[Command, ...] = ()
    unreadable: tuple[tuple[str, str], ...] = ()
    newer: tuple[str, ...] = ()
    problem: str | None = None


# -- paths ------------------------------------------------------------------------


def commands_dir(session_id: str, root: Path | None = None) -> Path | None:
    """
    Where a session's commands are kept, or None for an id that has no directory.
    """
    directory = sessionfile.session_dir(session_id, root)
    return None if directory is None else directory / COMMANDS_DIR


def command_dir(session_id: str, command_id: str, root: Path | None = None) -> Path | None:
    """
    One command's directory, or None when either id is not one.

    ``ids.is_command_id`` is what stands between ``command_id`` and a path, and
    it is asked here so that no function of this module can join anything else.
    """
    base = commands_dir(session_id, root)
    if base is None or not is_command_id(command_id):
        return None
    return base / command_id


def _no_directory(session_id: str, command_id: object) -> str:
    shown = f"{jsonfields.shown(session_id)} / {jsonfields.shown(command_id)}"
    return f"{shown} does not name a command's directory"


def _is_real_dir(path: Path) -> bool:
    # ``lstat``: a link to a directory is not a directory this module made.
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _is_regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


# -- values at the boundary -------------------------------------------------------


def _pids(value: object) -> Any:
    if isinstance(value, list) and all(
        jsonfields.whole(pid) is not jsonfields.BAD for pid in value
    ):
        return tuple(value)
    return jsonfields.BAD


def _node(value: object) -> Any:
    if (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and (value[1] is None or isinstance(value[1], str))
    ):
        return (value[0], value[1])
    return jsonfields.BAD


def _asked(obj: dict[str, Any], key: str) -> str:
    """
    A text of the request or the run: what an agent asked, why, what it expects,
    and the string approved. Each is held as it is written, and the bus and the
    approval refuse a NUL and a lone surrogate in every one of them, so a file that
    holds either was edited or written by something else. Refused here, before
    anything draws it or quotes it in a reply that could not be sent.

    The directory and the shell are not read with this: a directory whose name is
    not UTF-8 is a lone surrogate in a ``str``, and is a directory.
    """
    text: str = _need(obj, key, jsonfields.text)
    if drawable.undrawable(text):
        raise ValueError(
            f"{key!r} holds a NUL or a lone surrogate, which nothing pptmstr asks or "
            "runs holds: the file was edited, or written by something that is not pptmstr"
        )
    return text


def _optional_asked(obj: dict[str, Any], key: str) -> str | None:
    """
    ``_asked`` for a key a request from an older build does not have: None when
    it is absent or null.
    """
    return None if obj.get(key) is None else _asked(obj, key)


def _marked(
    obj: dict[str, Any], key: str, read: Callable[[dict[str, Any]], Any]
) -> tuple[Any, tuple[str, str] | None]:
    """
    One of ``OPTIONAL_KEYS`` read by ``read``: its value and None, or None and
    ``(key, reason)`` when the file holds a value ``read`` refuses. The reason
    names the key: a refusal of a part of it (a target's ``environment``) does
    not on its own.
    """
    try:
        return read(obj), None
    except ValueError as exc:
        why = str(exc)
        return None, (key, why if repr(key) in why else f"in {key!r}, {why}")


def _writes(obj: dict[str, Any]) -> Writes | None:
    """
    What the request says the command writes: ``NOTHING``, its targets, or None
    when it does not say -- a request written before ``writes`` existed. None is
    never read as ``NOTHING``. A value that is there and is neither raises:
    nothing pptmstr writes holds one (``_marked`` turns that into a mark).
    """
    raw = obj.get(WRITES_KEY)
    if raw is None:
        return None
    if raw == NOTHING.value:
        return NOTHING
    if not isinstance(raw, list) or not raw:
        raise ValueError(
            f"{WRITES_KEY!r} is {jsonfields.shown(raw)}, which is neither "
            f"{NOTHING.value!r} nor a list of targets"
        )
    targets: list[WriteTarget] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"a target in {WRITES_KEY!r} is {jsonfields.shown(item)}")
        targets.append(WriteTarget(_asked(item, "environment"), _asked(item, "target")))
    return tuple(targets)


def _writes_obj(writes: Writes) -> str | list[dict[str, str]]:
    if writes is NOTHING:
        return NOTHING.value
    return [{"environment": w.environment, "target": w.target} for w in writes]


def _need(obj: dict[str, Any], key: str, read: Callable[[object], Any]) -> Any:
    """
    A required key's value. ``ValueError`` when it is missing or not of its type.
    """
    if key not in obj:
        raise ValueError(f"no {key!r}")
    value = read(obj[key])
    if value is jsonfields.BAD:
        raise ValueError(f"{key!r} is {jsonfields.shown(obj[key])}")
    return value


def _optional(obj: dict[str, Any], key: str, read: Callable[[object], Any]) -> Any:
    """
    A key's value, or None when it is absent or null. ``ValueError`` when it is
    there and not of its type.
    """
    return None if obj.get(key) is None else _need(obj, key, read)


# -- outcomes ---------------------------------------------------------------------


def _outcome_obj(outcome: Outcome) -> dict[str, Any]:
    match outcome:
        case Exited(code=code):
            return {"kind": "exited", "code": code}
        case TimedOut():
            return {"kind": "timed_out"}
        case Cancelled(by=by):
            return {"kind": "cancelled", "by": by.value}
        case NotStarted(reason=reason):
            return {"kind": "not_started", "reason": reason}
        case Refused(reason=reason):
            return {"kind": "refused", "reason": reason}
        case Withdrawn(stop_reason=None):
            return {"kind": "withdrawn"}
        case Withdrawn(stop_reason=stop_reason):
            return {"kind": "withdrawn", "stop_reason": stop_reason}
        case Lapsed():
            return {"kind": "lapsed"}
        case EndUnknown():
            return {"kind": "end_unknown"}
        case _:
            assert_never(outcome)


def _by(value: object) -> Any:
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return CancelledBy(value)
    return jsonfields.BAD


def _outcome(value: object) -> Outcome:
    """
    The outcome an ``end.json`` states. ``ValueError`` for anything else: a kind
    this build does not know is not read as the one it most resembles.
    """
    if not isinstance(value, dict):
        raise ValueError(f"'outcome' is {jsonfields.shown(value)}")
    kind = value.get("kind")
    if kind == "exited":
        return Exited(code=_need(value, "code", jsonfields.whole))
    if kind == "timed_out":
        return TimedOut()
    if kind == "cancelled":
        return Cancelled(by=_need(value, "by", _by))
    if kind == "not_started":
        return NotStarted(reason=_need(value, "reason", jsonfields.text))
    if kind == "refused":
        return Refused(reason=_need(value, "reason", jsonfields.text))
    if kind == "withdrawn":
        # No key is the asker's own withdrawal, which is also what a file written
        # before the key reads as.
        return Withdrawn(stop_reason=_optional(value, "stop_reason", jsonfields.text))
    if kind == "lapsed":
        return Lapsed()
    if kind == "end_unknown":
        return EndUnknown()
    raise ValueError(f"an outcome of kind {jsonfields.shown(kind)}")


# -- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Doc:
    """
    One JSON file's object, and whether a later build wrote it.
    """

    obj: dict[str, Any]
    newer: bool


def _doc(directory: Path, name: str) -> _Doc | None:
    """
    The object in one of a command's JSON files, None when no such name exists,
    and ``ValueError`` -- whose text begins with the file's name -- for anything
    that is there and is not a JSON object with a ``format`` this build can place.
    """
    try:
        held = read_regular(directory / name, MAX_JSON_BYTES)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"{name}: {type(exc).__name__}: {exc}") from None
    try:
        obj = json.loads(held.decode("utf-8"), parse_constant=jsonfields.not_json)
    except (ValueError, RecursionError) as exc:
        raise ValueError(
            f"{name}: not JSON ({type(exc).__name__}: {jsonfields.shown(str(exc))})"
        ) from None
    if not isinstance(obj, dict):
        raise ValueError(f"{name}: not a JSON object")
    fmt = jsonfields.whole(obj.get("format"))
    if fmt is jsonfields.BAD or fmt < 1:
        raise ValueError(f"{name}: 'format' is {jsonfields.shown(obj.get('format'))}")
    return _Doc(obj=obj, newer=fmt > newest_format(name))


def newest_format(name: str) -> int:
    """
    The newest ``format`` of the file ``name`` that this build reads as its own.
    """
    return GRANTED_FORMAT if name == RUN_NAME else FORMAT


def _in_file(name: str, doc: _Doc, exc: ValueError) -> ValueError:
    later = f" (format {doc.obj['format']}, newer than this build's {FORMAT})" if doc.newer else ""
    return ValueError(f"{name}: {exc}{later}")


def _own_id(doc: _Doc, command_id: str) -> None:
    stated = _need(doc.obj, "id", jsonfields.text)
    if stated != command_id:
        raise ValueError(f"'id' is {jsonfields.shown(stated)}, and the directory is {command_id}")


def _run(doc: _Doc, command_id: str) -> Run:
    _own_id(doc, command_id)
    fmt = doc.obj["format"]
    approval = _approval(doc.obj.get(APPROVAL_KEY))
    if fmt == FORMAT and approval is not BY_OPERATOR:
        raise ValueError(f"a format {FORMAT} run has an {APPROVAL_KEY!r}, and none is written so")
    if fmt == GRANTED_FORMAT and approval is BY_OPERATOR:
        raise ValueError(f"a format {GRANTED_FORMAT} run has no {APPROVAL_KEY!r}")
    cwd = _need(doc.obj, "cwd", jsonfields.text)
    timeout_s = _need(doc.obj, "timeout_s", jsonfields.number)
    started_at = _need(doc.obj, "started_at", jsonfields.number)
    if isinstance(approval, Granted):
        return Run(
            text=approval.text,
            shell="",
            cwd=cwd,
            timeout_s=timeout_s,
            started_at=started_at,
            approval=approval,
        )
    return Run(
        text=_asked(doc.obj, "text"),
        shell=_need(doc.obj, "shell", jsonfields.text),
        cwd=cwd,
        timeout_s=timeout_s,
        started_at=started_at,
    )


def _approval_obj(granted: Granted) -> dict[str, Any]:
    return {
        "kind": "granted",
        "template": granted.grant.template.line,
        "program": granted.grant.program,
        "values": dict(granted.values),
        "argv": list(granted.argv),
    }


def _approval(value: object) -> Approval:
    """
    The approval a ``run.json``'s ``"approval"`` states; ``BY_OPERATOR`` for
    none. The template is parsed again and filled with the values, and the
    vector that gives must be the one on record: a record that disagrees with
    itself says nothing about what ran.
    """
    if value is None:
        return BY_OPERATOR
    if not isinstance(value, dict):
        raise ValueError(f"{APPROVAL_KEY!r} is {jsonfields.shown(value)}")
    kind = value.get("kind")
    if kind != "granted":
        raise ValueError(f"{APPROVAL_KEY!r} is of kind {jsonfields.shown(kind)}")
    line = _asked(value, "template")
    program = _need(value, "program", jsonfields.text)
    values = _need(value, "values", _text_map)
    argv = _need(value, "argv", _text_list)
    template = parse_template(line)
    if isinstance(template, GrantRefused):
        raise ValueError(f"its template does not parse: {template.reason}")
    for text in (*values.values(), *argv):
        if drawable.undrawable(text):
            raise ValueError(f"{APPROVAL_KEY!r} holds a NUL or a lone surrogate")
    granted = Granted(grant=Grant(template=template, program=program), values=tuple(values.items()))
    if granted.argv != tuple(argv):
        raise ValueError("its 'argv' is not its template filled with its values")
    return granted


def _text_map(value: object) -> Any:
    if isinstance(value, dict) and all(isinstance(v, str) for v in value.values()):
        return dict(value)
    return jsonfields.BAD


def _text_list(value: object) -> Any:
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
        return list(value)
    return jsonfields.BAD


def _end(doc: _Doc, command_id: str) -> tuple[End, float | None]:
    """
    The end an ``end.json`` states, and when a stop was asked, which the file
    holds because it is a fact about how the command came to end.
    """
    _own_id(doc, command_id)
    end = End(
        outcome=_outcome(doc.obj.get("outcome")),
        at=_need(doc.obj, "at", jsonfields.number),
        duration_s=_need(doc.obj, "duration_s", jsonfields.number),
        output_bytes=_need(doc.obj, "output_bytes", jsonfields.whole),
        tail=_need(doc.obj, "tail", jsonfields.text),
        # Absent from a record written before each was kept, and None then.
        leftover=_optional(doc.obj, "leftover", jsonfields.whole),
        unconfirmed=_optional(doc.obj, "unconfirmed", jsonfields.text),
        escaped=_optional(doc.obj, "escaped", _pids),
        unreadable=_optional(doc.obj, "unreadable", _pids) or (),
    )
    stop = doc.obj.get("stop_asked_at")
    return end, (None if stop is None else _need(doc.obj, "stop_asked_at", jsonfields.number))


def _missing_end(
    asked_at: float, run: Run | None, unconfirmed: str | None, released: Released | None = None
) -> End:
    """
    What the absence of ``end.json`` means. The time is the last one the files
    state: nothing recorded when pptmstr stopped looking.
    """
    if run is None:
        return End(outcome=Lapsed(), at=asked_at)
    outcome = EndUnknown(released=released)
    return End(outcome=outcome, at=run.started_at, unconfirmed=unconfirmed)


def _released(directory: Path, command_id: str) -> Released | None:
    """
    What ``released.json`` says, or None when there is none that can be read.
    """
    try:
        doc = _doc(directory, RELEASED_NAME)
        if doc is None:
            return None
        _own_id(doc, command_id)
        return Released(
            at=_need(doc.obj, "at", jsonfields.number),
            alive=_need(doc.obj, "alive", jsonfields.whole),
        )
    except (OSError, ValueError, RuntimeError):
        return None


def _left_unconfirmed(directory: Path, command_id: str) -> str | None:
    """
    What ``unconfirmed.json`` says, or None when there is none that can be read.
    """
    try:
        doc = _doc(directory, UNCONFIRMED_NAME)
        if doc is None:
            return None
        _own_id(doc, command_id)
        return _need(doc.obj, "reason", jsonfields.text) or None
    except ValueError:
        return None


def _delivered(directory: Path, command_id: str) -> tuple[float | None, bool]:
    """
    When ``delivered.json`` says the asker was first handed the end, or None
    when there is none that can be read; and whether there is a file under that
    name that cannot be read, which is a record of a read nobody can date.
    """
    try:
        doc = _doc(directory, DELIVERED_NAME)
        if doc is None:
            return None, False
        _own_id(doc, command_id)
        at: float = _need(doc.obj, "at", jsonfields.number)
        return at, False
    except (OSError, ValueError, RuntimeError):
        return None, True


# A review's file is named for its reviewer's role when the role is a plain name,
# and for a digest of the reviewer's node when it is not: the name is a path, and
# what a session calls an agent is not held to a path's rules anywhere else.
REVIEW_PREFIX = "review-"
_PLAIN_ROLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# How many agents under one role name a command's reviews hold: the name and
# ``.2`` to this. A role name is handed out again in each run of a session, so
# this is the runs that reviewed one command under one name.
_REVIEW_NAMES = 64


def review_name(review: Review) -> str:
    """The file ``review`` is written under, beside ``request.json``."""
    if _PLAIN_ROLE.fullmatch(review.role):
        return f"{REVIEW_PREFIX}{review.role}.json"
    node = json.dumps([review.reviewer[0], review.reviewer[1]])
    return f"{REVIEW_PREFIX}agent-{hashlib.sha256(node.encode()).hexdigest()[:16]}.json"


def _review_names(review: Review) -> tuple[str, ...]:
    """
    Every name ``review`` may be written under, in the order tried: its own
    (``review_name``), then that name with ``.2``, ``.3`` and on before
    ``.json``. A plain role holds no ``.``, so no role's own name is another's
    numbered one.
    """
    first = review_name(review)
    stem = first.removesuffix(".json")
    return (first, *(f"{stem}.{n}.json" for n in range(2, _REVIEW_NAMES + 1)))


def _reviewer_in(directory: Path, name: str) -> tuple[str, str | None] | None:
    """The reviewer the review file ``name`` names, or None when it names none readably."""
    try:
        doc = _doc(directory, name)
        return None if doc is None else _need(doc.obj, "reviewer", _node)
    except (OSError, ValueError, RuntimeError):
        return None


def write_review(
    session_id: str, command_id: str, review: Review, root: Path | None = None
) -> Written | Unwritten:
    """
    Record one agent's review of the command ``command_id`` of ``session_id``.
    Never raises.

    Refused without a ``request.json``, as every file after it is. A review is
    written once per reviewer: one whose reviewer already has a file under its
    role's names is ``Unwritten`` and the first stands. **Another agent under
    the same role name** -- a later run of the session hands role names out
    again -- takes the next free numbered name (``_review_names``), so a review
    the store accepted is never lost to a name another agent took.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        refusal = _refusal_to_add(directory, REQUEST_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        data = _encoded(
            {
                "format": FORMAT,
                "id": command_id,
                "reviewer": [review.reviewer[0], review.reviewer[1]],
                "role": review.role,
                "finding": review.finding,
                "at": review.at,
            }
        )
        names = _review_names(review)
        if any(_reviewer_in(directory, name) == review.reviewer for name in names):
            return Unwritten(ALREADY_RECORDED)
        return _create_first(directory, names, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def _reviews(directory: Path, session_id: str, command_id: str) -> tuple[Review, ...]:
    """
    The reviews in ``directory``, oldest first, one per reviewer. A review is not
    needed to read a command, so one that cannot be read -- or names a reviewer
    of another session -- is left out and makes nothing unreadable, as
    ``delivered.json`` is.
    """
    try:
        names = sorted(
            entry.name
            for entry in os.scandir(directory)
            if entry.name.startswith(REVIEW_PREFIX) and entry.name.endswith(".json")
        )
    except OSError:
        return ()
    held: dict[tuple[str, str | None], Review] = {}
    for name in names:
        try:
            doc = _doc(directory, name)
            if doc is None:
                continue
            _own_id(doc, command_id)
            reviewer = _need(doc.obj, "reviewer", _node)
            if reviewer[0] != session_id:
                continue
            review = Review(
                reviewer=reviewer,
                role=_asked(doc.obj, "role"),
                finding=_asked(doc.obj, "finding"),
                at=_need(doc.obj, "at", jsonfields.number),
            )
        except (OSError, ValueError, RuntimeError):
            continue
        if reviewer not in held or review.at < held[reviewer].at:
            held[reviewer] = review
    return tuple(sorted(held.values(), key=lambda r: (r.at, r.role)))


def _read(session_id: str, command_id: str, root: Path | None) -> tuple[Command | Unreadable, bool]:
    """
    ``read_command``'s answer, and whether any file there is a later build's.
    """
    newer = False
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unreadable(_no_directory(session_id, command_id)), False
        if not _is_real_dir(directory):
            return Unreadable("no such command directory"), False

        # All three are opened before any is interpreted, so ``newer`` is known
        # even when the first of them is what makes the directory unreadable.
        docs: dict[str, _Doc | None] = {}
        problems: list[str] = []
        for name in (REQUEST_NAME, RUN_NAME, END_NAME):
            try:
                docs[name] = _doc(directory, name)
            except ValueError as exc:
                docs[name] = None
                problems.append(str(exc))
        newer = any(doc is not None and doc.newer for doc in docs.values())
        if problems:
            return Unreadable("; ".join(problems)), newer

        request = docs[REQUEST_NAME]
        if request is None:
            return Unreadable(f"no {REQUEST_NAME}"), newer
        try:
            _own_id(request, command_id)
            asker = _need(request.obj, "asker", _node)
            if asker[0] != session_id:
                raise ValueError(
                    f"'asker' is of session {jsonfields.shown(asker[0])}, not this one"
                )
            asked = _asked(request.obj, "asked")
            reason = _asked(request.obj, "reason")
            expects = _asked(request.obj, "expects")
            writes, bad_writes = _marked(request.obj, WRITES_KEY, _writes)
            undo, bad_undo = _marked(
                request.obj, UNDO_KEY, lambda obj: _optional_asked(obj, UNDO_KEY)
            )
            asked_at = _need(request.obj, "asked_at", jsonfields.number)
        except ValueError as exc:
            raise _in_file(REQUEST_NAME, request, exc) from None

        run: Run | None = None
        run_doc = docs[RUN_NAME]
        if run_doc is not None:
            try:
                run = _run(run_doc, command_id)
            except ValueError as exc:
                raise _in_file(RUN_NAME, run_doc, exc) from None

        stop_asked_at: float | None = None
        end_doc = docs[END_NAME]
        if end_doc is None:
            end = _missing_end(
                asked_at,
                run,
                None if run is None else _left_unconfirmed(directory, command_id),
                None if run is None else _released(directory, command_id),
            )
        else:
            try:
                end, stop_asked_at = _end(end_doc, command_id)
            except ValueError as exc:
                raise _in_file(END_NAME, end_doc, exc) from None

        # ``end`` is never None here, which is the property: the record built
        # from files has ended. ``Command`` refuses the pairs of run and end
        # that describe nothing, and that refusal is a reason like any other.
        delivered_at, spoiled = _delivered(directory, command_id)
        return (
            Command(
                id=command_id,
                asker=asker,
                asked=asked,
                reason=reason,
                expects=expects,
                asked_at=asked_at,
                run=run,
                stop_asked_at=stop_asked_at,
                end=end,
                first_delivered_at=delivered_at,
                # Anything but ``true`` is no promise: a build that did not
                # write the key, or a file nobody of ours wrote.
                delivery_kept=request.obj.get(READS_RECORDED_KEY) is True and not spoiled,
                writes=writes,
                undo=undo,
                reviews=_reviews(directory, session_id, command_id),
                unreadable=tuple(
                    (key, f"{REQUEST_NAME}: {why}")
                    for key, why in (bad for bad in (bad_writes, bad_undo) if bad is not None)
                ),
            ),
            newer,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        text = str(exc) if type(exc) is ValueError else f"{type(exc).__name__}: {exc}"
        return Unreadable(text), newer


def read_command(
    session_id: str, command_id: str, root: Path | None = None
) -> Command | Unreadable:
    """
    One command, rebuilt from the files that exist, or the reason there is none.

    **Never raises, never waits, and never returns an open command.** With no
    ``end.json`` the end is ``Lapsed`` when only the request exists and
    ``EndUnknown`` when a run does, timed at the last moment the files state.
    A file that is present and cannot be read -- not JSON, not regular, over
    ``MAX_JSON_BYTES``, a required key missing or mistyped, an ``id`` that is
    not the directory's, an asker of another session -- makes the command
    ``Unreadable``, with the file named, as does a set of files ``Command``
    refuses to mean anything (an ``end.json`` of a refusal beside a
    ``run.json``). ``output.log`` and ``output.tail`` are not opened.

    ``first_delivered_at`` is what ``delivered.json`` says, and None when
    there is none or it cannot be read. ``delivery_kept`` is True only when
    ``request.json`` says reads are recorded and no ``delivered.json`` is
    there unread, so a command whose end was read by a build that did not
    write the file reads as "no record", never as unread. Whether the
    process of an ``EndUnknown`` is still there is not asked here
    (``EndUnknown.survivor`` is None): that is a fact about the machine and not
    about these files, and ``read_started`` hands over what it takes to ask.
    """
    return _read(session_id, command_id, root)[0]


def read_started(session_id: str, command_id: str, root: Path | None = None) -> Started | None:
    """
    The process a command's run became, as ``started.json`` states it, or None
    when there is no such file or it cannot be read. Never raises, never waits.

    **A ``tag`` that is not a digest reads as no tag** (``is_tag_digest``), and
    the rest of the record is read all the same. A build before this one wrote
    the entry itself there, ``PPTMSTR_COMMAND=<command id>``, which is a value
    anything that can list this directory knows: a process found by it is not
    known to be the command's, so nothing is looked for by it. Such a command
    is then found by its shell's session or not at all, as one with no tag is.
    A ``cgroup`` that is not text of a record's length reads as none.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None or not _is_real_dir(directory):
            return None
        doc = _doc(directory, STARTED_NAME)
        if doc is None:
            return None
        _own_id(doc, command_id)
        # Each absent from the record of a command started without it.
        tag = _optional(doc.obj, "tag", jsonfields.text)
        cgroup = _optional(doc.obj, "cgroup", jsonfields.text)
        return Started(
            pid=_need(doc.obj, "pid", jsonfields.whole),
            pgid=_need(doc.obj, "pgid", jsonfields.whole),
            at=_need(doc.obj, "at", jsonfields.number),
            start_ticks=_optional(doc.obj, "start_ticks", jsonfields.whole),
            boot_id=_optional(doc.obj, "boot_id", jsonfields.text),
            tag=tag if is_tag_digest(tag) else None,
            cgroup=cgroup if cgroup and len(cgroup) <= MAX_CGROUP_CHARS else None,
        )
    except (OSError, ValueError, RuntimeError):
        return None


def read_gone(session_id: str, command_id: str, root: Path | None = None) -> str | None:
    """
    Why a command's process is known to be gone, as ``gone.json`` states it, or
    None when there is no such file or it cannot be read: the process is then
    still to be looked for. Never raises, never waits.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None or not _is_real_dir(directory):
            return None
        doc = _doc(directory, GONE_NAME)
        if doc is None:
            return None
        _own_id(doc, command_id)
        return _need(doc.obj, "why", jsonfields.text) or None
    except (OSError, ValueError, RuntimeError):
        return None


def read_released(session_id: str, command_id: str, root: Path | None = None) -> Released | None:
    """
    The operator's release of the session a command found running held, as
    ``released.json`` states it, or None when there is no such file or it
    cannot be read. Never raises, never waits.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None or not _is_real_dir(directory):
            return None
        return _released(directory, command_id)
    except (OSError, ValueError, RuntimeError):
        return None


def restore(session_id: str, root: Path | None = None) -> Restored:
    """
    Every command under a session, in the order asked. Never raises.

    A session with no ``commands/`` is an empty answer. Entries that are not
    directories, links to directories, and names that are not command ids are
    skipped. No more than ``MAX_COMMANDS`` entries are taken, and ``problem``
    says when there were more. Reads up to three small files per command and
    blocks for all of them.
    """
    try:
        base = commands_dir(session_id, root)
        if base is None:
            return Restored(problem=f"{jsonfields.shown(session_id)} is not a session id")
        ids: list[str] = []
        with os.scandir(base) as entries:
            taken = list(itertools.islice(entries, MAX_COMMANDS + 1))
        for entry in taken[:MAX_COMMANDS]:
            with contextlib.suppress(OSError):
                if is_command_id(entry.name) and entry.is_dir(follow_symlinks=False):
                    ids.append(entry.name)
    except FileNotFoundError:
        return Restored()
    except (OSError, ValueError, RuntimeError) as exc:
        return Restored(problem=f"{type(exc).__name__}: {exc}")

    commands: list[Command] = []
    unreadable: list[tuple[str, str]] = []
    later: list[str] = []
    for command_id in sorted(ids):
        found, newer = _read(session_id, command_id, root)
        if newer:
            later.append(command_id)
        if isinstance(found, Unreadable):
            unreadable.append((command_id, found.reason))
        else:
            commands.append(found)
    commands.sort(key=lambda command: (command.asked_at, command.id))
    return Restored(
        commands=tuple(commands),
        unreadable=tuple(unreadable),
        newer=tuple(later),
        problem=(
            f"more than the {MAX_COMMANDS} entries a restore takes; the rest are not shown"
            if len(taken) > MAX_COMMANDS
            else None
        ),
    )


def tail(session_id: str, command_id: str, root: Path | None = None) -> str:
    """
    The end of what a command printed: ``output.tail`` when there is one, else
    the last ``MAX_TAIL_FILE_BYTES`` of ``output.log``. Empty when there is
    neither, or what is there is not a regular file. Never raises, never waits.

    Bytes that are not UTF-8 -- a character cut at the start among them -- are
    replaced. At most ``MAX_TAIL_FILE_BYTES`` are read whatever the files hold,
    and an ``output.tail`` that exists is the answer even when it cannot be
    read: the log beside it was cut, so its last bytes are not the end.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None or not _is_real_dir(directory):
            return ""
        held = b""
        for name in (TAIL_NAME, LOG_NAME):
            path = directory / name
            if not os.path.lexists(path):
                continue
            with contextlib.suppress(OSError):
                held = _last_bytes(path, MAX_TAIL_FILE_BYTES)
            break
        return held.decode("utf-8", errors="replace")
    except (OSError, ValueError, RuntimeError):
        return ""


def _last_bytes(path: Path, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        status = os.fstat(fd)
        if not stat.S_ISREG(status.st_mode):
            raise OSError(f"{path.name} is not a regular file")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            handle.seek(max(0, status.st_size - limit))
            return handle.read(limit)
    finally:
        if fd != -1:
            os.close(fd)


# -- writing ----------------------------------------------------------------------


def _encoded(obj: dict[str, Any]) -> bytes:
    # ASCII escapes, so the file is bytes any tool shows and a lone surrogate in
    # an agent's text has an encoding. ``allow_nan`` off: NaN is not JSON, and
    # ``_doc`` would refuse to read it back.
    data = (json.dumps(obj, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode("ascii")
    if len(data) > MAX_JSON_BYTES:
        raise ValueError(f"{len(data)} bytes, over the {MAX_JSON_BYTES} a record may be")
    return data


def _create(directory: Path, name: str, data: bytes) -> Written | Unwritten:
    """
    Put ``data`` under ``name``, whole, if and only if the name is free, and
    flush the directory so the name survives the machine as well as the file.

    ``create_once`` with one name: it refuses a name that exists, whatever is
    under it, and the bytes are on the device before the name is.
    """
    try:
        linked = create_once(directory, (name,), data)
    except FileExistsError:
        return Unwritten(ALREADY_RECORDED)
    sync_directory(directory)
    return Written(linked.path)


def _create_first(directory: Path, names: tuple[str, ...], data: bytes) -> Written | Unwritten:
    """``_create`` over several names: ``data`` under the first that is free."""
    try:
        linked = create_once(directory, names, data)
    except FileExistsError:
        return Unwritten(f"every one of the {len(names)} names it may take is taken")
    sync_directory(directory)
    return Written(linked.path)


def _refusal_to_add(directory: Path, predecessor: str) -> str | None:
    """
    Why nothing may be added to this directory after ``predecessor``, or None.
    """
    if not _is_real_dir(directory) or not _is_regular(directory / predecessor):
        return f"no {predecessor}: nothing was recorded that this follows"
    for name in (REQUEST_NAME, RUN_NAME, END_NAME):
        try:
            doc = _doc(directory, name)
        except ValueError:
            continue
        if doc is not None and doc.newer:
            return f"{name} was written by a newer build, and this one adds nothing beside it"
    return None


_WRITE_ERRORS = (OSError, ValueError, TypeError, RuntimeError)


def _failed(exc: BaseException) -> Unwritten:
    return Unwritten(f"{type(exc).__name__}: {exc}")


def _request_data(command: Command) -> bytes:
    request: dict[str, Any] = {
        "format": FORMAT,
        "id": command.id,
        "asker": [command.asker[0], command.asker[1]],
        "asked": command.asked,
        "reason": command.reason,
        "expects": command.expects,
        "asked_at": command.asked_at,
        READS_RECORDED_KEY: True,
    }
    # Left out when the command does not say, so the file does not say either.
    if command.writes is not None:
        request[WRITES_KEY] = _writes_obj(command.writes)
    if command.undo is not None:
        request[UNDO_KEY] = command.undo
    return _encoded(request)


def _granted_request(command: Command, root: Path | None) -> str | None:
    """
    Why the ``request.json`` of a granted run is not on disk as this run's, or
    None once it is. Written here, since nothing asked for the run; one already
    there is this run's only when its bytes are the ones this would write.
    """
    written = write_request(command, root)
    if isinstance(written, Written):
        return None
    if written.reason != ALREADY_RECORDED:
        return f"{REQUEST_NAME} could not be written: {written.reason}"
    directory = command_dir(command.session_id, command.id, root)
    if directory is None:
        return _no_directory(command.session_id, command.id)
    try:
        held = read_regular(directory / REQUEST_NAME, MAX_JSON_BYTES)
    except OSError as exc:
        return f"{REQUEST_NAME} is there and could not be read: {exc}"
    if held != _request_data(command):
        return f"{REQUEST_NAME} is there and is not this granted run's"
    return None


def write_request(command: Command, root: Path | None = None) -> Written | Unwritten:
    """
    Record what was asked. Makes the command's directory, and is the only
    function that does. Never raises.

    Only the request's own fields are written, whatever else ``command`` holds.
    """
    try:
        directory = command_dir(command.session_id, command.id, root)
        if directory is None:
            return Unwritten(_no_directory(command.session_id, command.id))
        data = _request_data(command)
        # 0700: the directory will hold what a command printed, as the operator.
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            directory.mkdir(mode=0o700)
        if not _is_real_dir(directory):
            return Unwritten(f"{directory.name} is there and is not a directory")
        result = _create(directory, REQUEST_NAME, data)
        sync_directory(directory.parent)
        return result
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_run(command: Command, root: Path | None = None) -> Written | Unwritten:
    """
    Record the approval: ``command.run``. Never raises. A granted run is
    written as ``GRANTED_FORMAT`` and the operator's as ``FORMAT``.

    Refused when there is no ``request.json`` (a run cannot be recorded for a
    command never requested) and when there is an ``end.json`` (it ended). A
    granted run's request is written here first (``_granted_request``).
    """
    try:
        run = command.run
        if run is None:
            return Unwritten("the command has no run to record")
        directory = command_dir(command.session_id, command.id, root)
        if directory is None:
            return Unwritten(_no_directory(command.session_id, command.id))
        if isinstance(run.approval, Granted):
            unrequested = _granted_request(command, root)
            if unrequested is not None:
                return Unwritten(unrequested)
        refusal = _refusal_to_add(directory, REQUEST_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        if os.path.lexists(directory / END_NAME):
            return Unwritten(f"{END_NAME} is there: the command ended, and nothing runs after that")
        fields: dict[str, Any]
        match run.approval:
            case Granted() as granted:
                # No "text" and no "shell": see "A granted run" in the module's
                # docstring.
                fields = {"format": GRANTED_FORMAT, APPROVAL_KEY: _approval_obj(granted)}
            case _:
                fields = {"format": FORMAT, "text": run.text, "shell": run.shell}
        data = _encoded(
            {
                **fields,
                "id": command.id,
                "cwd": run.cwd,
                "timeout_s": run.timeout_s,
                "started_at": run.started_at,
            }
        )
        return _create(directory, RUN_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_end(command: Command, root: Path | None = None) -> Written | Unwritten:
    """
    Record how it ended: ``command.end``, and ``stop_asked_at``. Never raises.

    An end of a command that has a run follows ``run.json`` and is refused
    without it. An end of one that has none -- refused, withdrawn, lapsed, never
    started -- follows ``request.json``, and is refused when a ``run.json`` is
    there, since the two together would say a run both was and was not approved.
    """
    try:
        end = command.end
        if end is None:
            return Unwritten("the command has no end to record")
        directory = command_dir(command.session_id, command.id, root)
        if directory is None:
            return Unwritten(_no_directory(command.session_id, command.id))
        refusal = _refusal_to_add(directory, REQUEST_NAME if command.run is None else RUN_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        if command.run is None and os.path.lexists(directory / RUN_NAME):
            return Unwritten(f"{RUN_NAME} is there, and this end says nothing was approved")
        data = _encoded(
            {
                "format": FORMAT,
                "id": command.id,
                "outcome": _outcome_obj(end.outcome),
                "at": end.at,
                "duration_s": end.duration_s,
                "output_bytes": end.output_bytes,
                "tail": end.tail,
                "stop_asked_at": command.stop_asked_at,
                "leftover": end.leftover,
                "unconfirmed": end.unconfirmed,
                "escaped": None if end.escaped is None else list(end.escaped),
                "unreadable": list(end.unreadable),
            }
        )
        return _create(directory, END_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_started(
    session_id: str, command_id: str, started: Started, root: Path | None = None
) -> Written | Unwritten:
    """
    Record the process a run became. Never raises.

    Refused without a ``run.json``: a process is only ever a run's. Written
    after the process exists, since before that there is no pid to write, so a
    pptmstr that dies between the two leaves a run with no ``started.json`` --
    which reads as it always did, ``EndUnknown`` with nothing to look for.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        refusal = _refusal_to_add(directory, RUN_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        data = _encoded(
            {
                "format": FORMAT,
                "id": command_id,
                "pid": started.pid,
                "pgid": started.pgid,
                "at": started.at,
                "start_ticks": started.start_ticks,
                "boot_id": started.boot_id,
                "tag": started.tag,
                "cgroup": started.cgroup,
            }
        )
        return _create(directory, STARTED_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_gone(
    session_id: str, command_id: str, why: str, at: float, root: Path | None = None
) -> Written | Unwritten:
    """
    Record that the process ``started.json`` names was looked for at ``at`` and
    seen to be gone, and what showed it. Never raises.

    Refused without a ``started.json``, since there was then nothing to look
    for, and with an empty ``why``, which would read back as no record.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        if not why:
            return Unwritten("no reason was given for saying it is gone")
        refusal = _refusal_to_add(directory, STARTED_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        data = _encoded({"format": FORMAT, "id": command_id, "why": why, "at": at})
        return _create(directory, GONE_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_released(
    session_id: str,
    command_id: str,
    released: Released,
    look: str,
    root: Path | None = None,
) -> Written | Unwritten:
    """
    Record that the operator let go of the session this command's process,
    found running with no end on record, was holding; how many of its
    processes the last look found (``Released.alive``); and ``look``, the line
    that showed them, for whoever later asks what was left running. Never
    raises.

    Refused without a ``started.json``, since nothing could have been found
    running, and when there is an ``end.json``: the command's end is then
    recorded and nothing of it was left to release.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        refusal = _refusal_to_add(directory, STARTED_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        if os.path.lexists(directory / END_NAME):
            return Unwritten(f"{END_NAME} is there: its end was recorded")
        data = _encoded(
            {
                "format": FORMAT,
                "id": command_id,
                "at": released.at,
                "alive": released.alive,
                "look": look,
            }
        )
        return _create(directory, RELEASED_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_unconfirmed(
    session_id: str,
    command_id: str,
    reason: str,
    at: float,
    pid: int | None = None,
    root: Path | None = None,
) -> Written | Unwritten:
    """
    Record that pptmstr quit without seeing this command end, and why. Never
    raises.

    Refused without a ``run.json``, and when there is an ``end.json``: the end
    is then recorded, and this would say it was not.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        refusal = _refusal_to_add(directory, RUN_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        if os.path.lexists(directory / END_NAME):
            return Unwritten(f"{END_NAME} is there: its end was recorded")
        data = _encoded(
            {"format": FORMAT, "id": command_id, "reason": reason, "at": at, "pid": pid}
        )
        return _create(directory, UNCONFIRMED_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_delivered(
    session_id: str, command_id: str, at: float, root: Path | None = None
) -> Written | Unwritten:
    """
    Record that the asker was first handed how the command ended, at ``at``.
    Never raises.

    Refused without a ``request.json``. It does not wait for ``end.json``: an
    end that no process came before is queued by another writer and may land
    after this, and an end that never lands is read as one all the same
    (``read_command``). A second write is ``ALREADY_RECORDED`` and the first
    stamp stands, which is what *first* delivered means.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        refusal = _refusal_to_add(directory, REQUEST_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        data = _encoded({"format": FORMAT, "id": command_id, "at": at})
        return _create(directory, DELIVERED_NAME, data)
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def open_log(session_id: str, command_id: str, root: Path | None = None) -> io.FileIO | Unwritten:
    """
    Create ``output.log`` and return it open for writing, unbuffered, so that
    what a running command has printed is in the file and not in this process.
    Never raises.

    Exclusive, as every file here: a log that exists is ``Unwritten``. Refused
    without a ``run.json``, since output is only ever a run's. Holding it to
    ``MAX_LOG_BYTES`` is the writer's to do -- this hands over a descriptor.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        refusal = _refusal_to_add(directory, RUN_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        # ``O_EXCL`` with ``O_CREAT`` fails on any name that exists, a link
        # among them, whether or not what it points at does.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
        try:
            fd = os.open(directory / LOG_NAME, flags, 0o600)
        except FileExistsError:
            return Unwritten(ALREADY_RECORDED)
        return io.FileIO(fd, "wb")
    except _WRITE_ERRORS as exc:
        return _failed(exc)


def write_tail(
    session_id: str, command_id: str, data: bytes, root: Path | None = None
) -> Written | Unwritten:
    """
    Record the last bytes of an output whose log was cut. Never raises.

    Refused without an ``output.log`` and when ``data`` is over
    ``MAX_TAIL_FILE_BYTES``: a longer one would be read back short, from its
    end, as something other than what was written.
    """
    try:
        directory = command_dir(session_id, command_id, root)
        if directory is None:
            return Unwritten(_no_directory(session_id, command_id))
        if len(data) > MAX_TAIL_FILE_BYTES:
            return Unwritten(f"{len(data)} bytes, over the {MAX_TAIL_FILE_BYTES} a tail may be")
        refusal = _refusal_to_add(directory, LOG_NAME)
        if refusal is not None:
            return Unwritten(refusal)
        return _create(directory, TAIL_NAME, bytes(data))
    except _WRITE_ERRORS as exc:
        return _failed(exc)
