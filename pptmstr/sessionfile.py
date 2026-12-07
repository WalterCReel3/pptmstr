"""
What pptmstr knows about one session, on disk: ``sessions/<session id>/session.json``.

**A session file is decoration, never evidence.** ``sessions.py`` states the rule
and it holds here unchanged: the CLI's transcripts decide which sessions exist, and
a file here adds what a transcript cannot say -- the gate it was granted, whether
it was contained, whether the operator took it off the fleet -- to a session that
does. A file whose transcript is gone describes nothing that can be resumed, and
saying so belongs to whoever holds the transcript listing. Nothing in this module
asks whether a session exists.

**One directory per session, one file per directory, no index.** A write replaces
one session's file whole and touches no other session's, so a window changing one
card cannot undo a change to another. The directory also holds ``board/``, the
session's board log (``board_dir``), ``stops/``, the session's stop journal
(``stops_dir``), and ``stops.count`` beside it, and is where a ``lock`` naming
an owning process goes when two windows on one fleet are guarded against. Every
entry in it other than ``session.json``, ``stops/`` and ``stops.count`` is
ignored here.

**The stop journal is a journal and not a key of this file.** Which sub-agents
the session's lead stopped, and which agent started which, are what the gate
refuses a resumed session's woken agents from (``driver.AgentSession``). A key
here is rewritten whole by every window's ``update``, and one window renaming
over another's between its read and its rename loses the other's change; a stop
lost that way is an agent a restart lets act again. ``journal.files`` appends
one record per file and two writers lose no record.

**A stop journal that lost records reads short, not empty.** ``journal.files``
reads a missing directory as an empty log and a lost tail as a shorter one,
and for a stop journal both are stops lifted. So each append also writes how
many records the journal has reached to ``stops.count``, outside the journal,
and ``read_stops`` calls a journal holding fewer damage. The count is written
after the record lands and is replaced whole, so two writers racing can only
leave it lower than the journal, which hides a loss and never invents one.
Removing ``stops.count`` with the journal, or the session's whole directory, is
not noticed. An append after a lost tail or a lost directory takes the lost
records' places, so a run resumed from a journal read short says so in it
first (``codec.RecordingStopped``), and ``read_stops`` reads that as damage for
good.

**Versioning.** ``format`` is ``FORMAT`` and changes only when a file written by
the new build would be misread by this one. Everything short of that is additive:
a key this build does not know is ignored on read and written back untouched, and
a key the file lacks reads as a default that claims nothing. A file whose
``format`` is newer than ``FORMAT`` is shown from the keys this build knows and is
never written (``SessionFile.writable``), since this build cannot know what its
change would mean to the build that wrote it.

**A file that is there and cannot be read is never replaced.** ``update`` is the
only writer and it refuses, with the reason, whenever ``read`` would not return a
writable record: text that is not JSON, JSON that is not an object, an ``in_fleet``
that is not a bool, a ``session_id`` that is not the directory's name, a newer
``format``, a name that is not a regular file. Each of those is somebody's text --
a later build's, or the operator's with a typo in it -- and a file that parses and
says something else is not a repair of it. The two fatal keys are the two that
change what happens to the session: whether it is on the fleet, and which session
the file is about. Any other known key with a value of the wrong type reads as its
default and is left on disk as it is.

**Nothing here deletes anything.** A session leaves the fleet by ``in_fleet``
becoming false. No function removes a file or a directory but the temp file a
write made for itself.

**Two windows writing one file are last-writer-wins, and the file is never torn.**
A write goes to a temp file in the session's directory, is flushed to the device
and renamed over the name, so a reader sees one writer's whole file or the other's.
``update`` re-reads the file and changes only the keys it was given, so two windows
changing different keys both keep their change -- except when one reads between
the other's read and its rename, where the later rename wins whole. Nothing locks
that interval, and it is also the one in which a file broken by somebody else
after ``update`` read it is renamed over. A file that does not exist yet is
*linked* into place rather than renamed over, so of two windows creating one file
the second merges into the first's, and a name that was free when it was read is
never taken from whatever appeared under it since.

**Nothing here is in the snapshot, nothing here starts a thread, and every function
that touches the disk blocks.** Which thread calls it belongs to whoever wires this.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, assert_never, get_args

from . import jsonfields, settings
from .gate.policy import Policy
from .journal import codec, files
from .model import EFFORT_LEVELS, Effort
from .ondisk import create_once, read_regular, replace

# The format this build writes, and the newest it will write over.
FORMAT = 1

FILE_NAME = "session.json"
_SESSIONS = "sessions"
_BOARD = "board"
_STOPS = "stops"
_STOPS_COUNT = "stops.count"
# The most ``stops.count`` may hold: a decimal count and a newline.
_COUNT_BYTES = 32

# The most a session file may hold. ``update`` refuses to write a longer one and
# ``read`` takes no more than this from a name, so what was written can always be
# read back and a file of any size under the name costs a reader this much memory.
MAX_FILE_BYTES = 1 << 20

# The longest ``last_message`` that is stored. It prefills a form's message box; a
# pasted log is not something an operator sends twice, and it would crowd the file
# towards ``MAX_FILE_BYTES``.
MAX_LAST_MESSAGE = 24_000

# The most directory entries one ``listing`` takes from the root, session or not.
MAX_SESSIONS = 10_000

ENDED_HOW = ("closed", "failed", "shutdown")

# How many times ``update`` starts over when a file it found absent was created
# under it. Each retry is another window's write landing in the same instant.
_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class UnknownPolicy:
    """
    The file does not say which rung the session was granted, in a spelling this
    build knows.

    Its own type and not a member of ``Policy``, so that no reader can act on it
    as a rung: a missing or unrecognised gate is not ``STRICT``, and it is
    certainly not the one the text most resembles. ``stated`` is what the file
    held when that was text, for a reader that shows it.
    """

    stated: str | None = None


@dataclass(frozen=True, slots=True)
class SessionFile:
    """
    One session's file, as this build reads it.

    Every default is what a file without the key reads as, and claims nothing: no
    time, no text, not contained, a gate nobody stated. ``in_fleet`` is the one
    default that says something -- a session with a file is on the fleet until
    the operator removes it.

    The times are wall-clock seconds. "Closed" is not a field: at startup every
    session is closed, and a stored flag would be wrong after a crash and wrong
    under two windows. ``ended_at`` and ``ended_how`` are for display and are
    None for a session that is live or was killed.
    """

    session_id: str
    format: int = FORMAT
    in_fleet: bool = True
    created_at: float | None = None
    launched_at: float | None = None
    last_active: float | None = None
    ended_at: float | None = None
    ended_how: str | None = None
    task: str = ""
    last_message: str | None = None
    model: str = ""
    cwd: str = ""
    session_base: str | None = None
    template: str | None = None
    brief: str | None = None
    policy: Policy | UnknownPolicy = UnknownPolicy()
    # Whether the session's last run was contained. For display only: a resume
    # is contained exactly when its rung requires it (``launcher.resume_spec``).
    # A ``contained_by_request`` key an earlier build wrote is not read, and is
    # kept as any key this build does not know is (``update``).
    contained: bool = False
    subagent_cap: int | None = None
    # The reasoning effort the session was last launched asking for, or None for
    # the model's own default. A level this build does not define reads as None:
    # nothing is sent that the operator did not choose.
    effort: Effort | None = None
    # Whether the session was started from another session's request
    # (``LaunchSpec.from_request``). A resume reads it from here, so a requested
    # session stays one, and may not request, across every resume. A file older
    # than the key reads as False: the operator's own launch.
    from_request: bool = False
    cost_usd: float | None = None
    error: str | None = None
    # pptmstr's tools as the session's last started run was served them, by
    # name to digest (``bus.tools_fingerprint``), written at every started run
    # (``fleetsync.launched``). None where the file has no such key -- an older
    # build wrote it -- or a value that is not a map of text to text: a resume
    # then cannot say which tools changed, only that they may have
    # (``driver.tools_change_notice``). Never hashed: the record is compared,
    # not kept in a set.
    tools: dict[str, str] | None = None
    # The shape of each of those tools -- its description's digest, its
    # required parameters, a digest of each parameter's schema and of the rest of
    # its schema, by tool name
    # (``bus.tools_shapes``) -- written beside ``tools`` so a resume can name
    # the parameters that changed and send the text of those alone
    # (``driver.tools_change_notice``). None where the file has no such key (an
    # older build wrote it) or a value that is not that map: the notice then
    # sends each changed tool whole, as it does for a file with digests only.
    tool_shapes: dict[str, dict[str, Any]] | None = None
    # The session's calls whose wait at the gate ended unanswered and that the
    # operator has not acknowledged (``model.AbandonedCall``), oldest first, as
    # JSON objects of ``ABANDONED_KEYS``: written whole at every change to them
    # (``fleetsync.changes``) and read back at startup (``fleetsync.recall``).
    # ``at`` is wall-clock. ``cause`` is kept as written, so a value a later
    # build wrote is read by whoever translates it. None where the file has no
    # such key, or a value that is not a list. An entry that is not such an
    # object is left out here and kept on disk (``update``).
    abandoned: list[dict[str, Any]] | None = None
    # Not a key: why each part of ``abandoned`` that could not be read was not,
    # one reason per entry, or one for a value that is not a list. An
    # abandoned call is the operator's to be shown, so its reader logs these
    # (``fleetsync.recall``) rather than lose a call without a word.
    abandoned_unread: tuple[str, ...] = ()

    @property
    def writable(self) -> bool:
        """
        Whether ``update`` will write this file: false for one a newer build wrote.
        """
        return self.format <= FORMAT


@dataclass(frozen=True, slots=True)
class Absent:
    """
    No session file is there. The only finding ``update`` creates one over.
    """


@dataclass(frozen=True, slots=True)
class Unreadable:
    """
    Something is under the name and it is not a session file this build can read.
    It is not shown as a session and it is never written over.
    """

    reason: str


Found = SessionFile | Absent | Unreadable


@dataclass(frozen=True, slots=True)
class Written:
    """
    The file is on disk and ``record`` is what it now reads as.

    ``skipped`` names the keys that were given and deliberately left as they were:
    ``task`` when the file already had one, ``last_message`` when the new one is
    over ``MAX_LAST_MESSAGE``.
    """

    path: Path
    record: SessionFile
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Unwritten:
    """
    Nothing was written, the file is as it was, and why.

    A value rather than an exception for the reason ``files.Unwritten`` is one:
    the operator has to be shown it, and a fleet that silently stopped being kept
    is discovered at the next start, by its absence.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class Listing:
    """
    Every session directory under the root, by id, with what its file read as.

    A directory with no ``session.json`` is here as ``Absent``: it is a session
    pptmstr holds something for -- a board log -- and has no file about.

    ``problem`` is not None when this is not the whole root: it could not be
    listed, or it holds more than ``MAX_SESSIONS`` entries.
    """

    sessions: tuple[tuple[str, Found], ...] = ()
    problem: str | None = None


# -- values at the boundary -------------------------------------------------------


def _flag(value: object) -> Any:
    return value if isinstance(value, bool) else jsonfields.BAD


def _how(value: object) -> Any:
    return value if isinstance(value, str) and value in ENDED_HOW else jsonfields.BAD


def _rung(value: object) -> Any:
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return Policy(value)
    return jsonfields.BAD


def _level(value: object) -> Any:
    return value if isinstance(value, str) and value in EFFORT_LEVELS else jsonfields.BAD


def _digests(value: object) -> Any:
    if isinstance(value, dict) and all(
        isinstance(name, str) and isinstance(digest, str) for name, digest in value.items()
    ):
        return dict(value)
    return jsonfields.BAD


def _shapes(value: object) -> Any:
    """
    ``tool_shapes`` as written: a map of tool name to an object whose
    ``description`` and ``other`` are text, whose ``required`` is a list of text and whose
    ``parameters`` maps text to text. Anything else is ``BAD`` whole, since a
    shape half read would name changes that did not happen.
    """
    if not isinstance(value, dict):
        return jsonfields.BAD
    shapes: dict[str, dict[str, Any]] = {}
    for name, shape in value.items():
        if not (
            isinstance(name, str)
            and isinstance(shape, dict)
            and isinstance(shape.get("description"), str)
            and isinstance(shape.get("other"), str)
            and isinstance(shape.get("required"), list)
            and all(isinstance(each, str) for each in shape["required"])
            and _digests(shape.get("parameters")) is not jsonfields.BAD
        ):
            return jsonfields.BAD
        shapes[name] = {
            "description": shape["description"],
            "other": shape["other"],
            "required": list(shape["required"]),
            "parameters": dict(shape["parameters"]),
        }
    return shapes


# Each entry of ``abandoned``, by key, and how its value is read. Keys beyond
# these are dropped on read, and so on the next write of the list.
ABANDONED_KEYS: dict[str, Callable[[object], Any]] = {
    "id": jsonfields.text,
    "agent": lambda v: None if v is None else jsonfields.text(v),
    "tool": jsonfields.text,
    "tool_use_id": jsonfields.text,
    "summary": jsonfields.text,
    "waited": jsonfields.number,
    "at": jsonfields.number,
    "cause": jsonfields.text,
}


def _abandoned_entry(entry: object) -> dict[str, Any] | str:
    """
    One entry of ``abandoned`` holding every ``ABANDONED_KEYS`` key with its
    type, or why it does not: an entry with a part missing cannot be shown as
    the call.
    """
    if not isinstance(entry, dict):
        return f"not an object but {_kind(entry)}"
    read: dict[str, Any] = {}
    for key, read_value in ABANDONED_KEYS.items():
        if key not in entry:
            return f"no {key!r}"
        got = read_value(entry[key])
        if got is jsonfields.BAD:
            return f"{key!r} is {jsonfields.shown(entry[key])}"
        read[key] = got
    return read


def _abandoned(value: object) -> Any:
    """
    The entries of a list that each read (``_abandoned_entry``), or ``BAD`` for
    a value that is not a list. **One malformed entry costs itself and no
    other**, where a wrong type costs any other key whole: each entry is a call
    the operator is owed a row for. ``_abandoned_unread`` names what was left.
    """
    if not isinstance(value, list):
        return jsonfields.BAD
    return [read for read in map(_abandoned_entry, value) if not isinstance(read, str)]


def _abandoned_unread(value: object) -> tuple[str, ...]:
    """Why each part of an ``abandoned`` value that ``_abandoned`` left out was."""
    if value is None:
        return ()
    if not isinstance(value, list):
        return (f"'abandoned' is not a list but {_kind(value)}",)
    return tuple(
        f"'abandoned' entry {at}: {read}"
        for at, read in enumerate(map(_abandoned_entry, value))
        if isinstance(read, str)
    )


def _or_null(inner: Callable[[object], Any]) -> Callable[[object], Any]:
    return lambda value: None if value is None else inner(value)


# Every key but the two the directory and the build decide (``session_id``,
# ``format``): how its value is read, and what a file without it reads as.
# ``tests/test_sessionfile.py`` holds this against the fields of ``SessionFile``.
_FIELDS: dict[str, tuple[Callable[[object], Any], Any]] = {
    "in_fleet": (_flag, True),
    "created_at": (jsonfields.number, None),
    "launched_at": (jsonfields.number, None),
    "last_active": (jsonfields.number, None),
    "ended_at": (_or_null(jsonfields.number), None),
    "ended_how": (_or_null(_how), None),
    "task": (jsonfields.text, ""),
    "last_message": (_or_null(jsonfields.text), None),
    "model": (jsonfields.text, ""),
    "cwd": (jsonfields.text, ""),
    "session_base": (_or_null(jsonfields.text), None),
    "template": (_or_null(jsonfields.text), None),
    "brief": (_or_null(jsonfields.text), None),
    "policy": (_rung, UnknownPolicy()),
    "contained": (_flag, False),
    "subagent_cap": (_or_null(jsonfields.whole), None),
    "effort": (_or_null(_level), None),
    "from_request": (_flag, False),
    "cost_usd": (_or_null(jsonfields.number), None),
    "error": (_or_null(jsonfields.text), None),
    "tools": (_or_null(_digests), None),
    "tool_shapes": (_or_null(_shapes), None),
    "abandoned": (_or_null(_abandoned), None),
}


def decode(obj: object, *, session_id: str) -> SessionFile | Unreadable:
    """
    Read a parsed JSON value as the file of the session whose directory is
    ``session_id``. Total: any value gives a record or a reason, and nothing raises.

    Unknown keys are ignored. A missing key reads as its default, and so does a
    known key whose value is of the wrong type -- with three exceptions, each
    ``Unreadable``:

    - ``in_fleet`` that is not a bool. Its default is true, so reading ``"false"``
      as the default would put back a session the operator removed.
    - ``session_id`` that is not ``session_id``. The file is about another session,
      or was copied here by hand.
    - ``format`` that is not a whole number of at least 1, since whether the file
      is newer than this build cannot be told.

    A ``policy`` this build does not know is ``UnknownPolicy`` and never a rung.
    A ``format`` above ``FORMAT`` gives a record whose ``writable`` is false.
    """
    if not isinstance(obj, dict):
        return Unreadable(f"not a JSON object but {_kind(obj)}")
    fmt = obj.get("format", FORMAT)
    if jsonfields.whole(fmt) is jsonfields.BAD or fmt < 1:
        return Unreadable("'format' is not a whole number of at least 1")
    stated = obj.get("session_id", session_id)
    if stated != session_id:
        return Unreadable(
            f"'session_id' is {jsonfields.shown(stated)}, which is not the name of its directory"
        )
    values: dict[str, Any] = {}
    for key, (read_value, default) in _FIELDS.items():
        if key not in obj:
            continue
        value = read_value(obj[key])
        if value is not jsonfields.BAD:
            values[key] = value
        elif key == "in_fleet":
            return Unreadable(
                f"'in_fleet' is {jsonfields.shown(obj[key])}, which is not true or false"
            )
        elif key == "policy":
            values[key] = UnknownPolicy(obj[key] if isinstance(obj[key], str) else None)
        else:
            values[key] = default
    unread = _abandoned_unread(obj.get("abandoned"))
    if unread:
        values["abandoned_unread"] = unread
    return SessionFile(session_id=session_id, format=fmt, **values)


def _kind(value: object) -> str:
    if value is None:
        return "null"
    return {bool: "a bool", list: "a list", str: "text"}.get(type(value), "a number")


# -- paths ------------------------------------------------------------------------


def _under(root: Path | None) -> Path:
    # Through the module and at call time: a test redirects ``settings.config_dir``,
    # and a name bound by ``from``-import, or a path computed at import, would be
    # the operator's real directory.
    return root if root is not None else settings.config_dir() / _SESSIONS


def root() -> Path:
    """
    The directory every session's directory is in. Does not create it.
    """
    return _under(None)


def session_dir(session_id: str, root: Path | None = None) -> Path | None:
    """
    Where pptmstr keeps what it knows about one session, or None for an id that
    is not exactly one directory name (``files.session_dir`` has the rule).
    """
    return files.session_dir(_under(root), session_id)


def file_path(session_id: str, root: Path | None = None) -> Path | None:
    """
    The session's ``session.json``, or None for an id that has no directory.
    """
    directory = session_dir(session_id, root)
    return None if directory is None else directory / FILE_NAME


def board_dir(session_id: str, root: Path | None = None) -> Path | None:
    """
    The session's board log, or None for an id that has no directory.
    """
    directory = session_dir(session_id, root)
    return None if directory is None else directory / _BOARD


def stops_dir(session_id: str, root: Path | None = None) -> Path | None:
    """
    The session's stop journal, or None for an id that has no directory.
    """
    directory = session_dir(session_id, root)
    return None if directory is None else directory / _STOPS


# -- reading ----------------------------------------------------------------------


def _not_an_id(session_id: str) -> str:
    return f"{jsonfields.shown(session_id)} is not a session id: it is not one directory name"


def _load(path: Path) -> dict[str, Any] | Absent | Unreadable:
    """
    The object in the file, before any key is interpreted.
    """
    try:
        held = read_regular(path, MAX_FILE_BYTES)
    except (FileNotFoundError, NotADirectoryError):
        return Absent()
    except OSError as exc:
        return Unreadable(f"{type(exc).__name__}: {exc}")
    try:
        obj = json.loads(held.decode("utf-8"), parse_constant=jsonfields.not_json)
    except (ValueError, RecursionError) as exc:
        return Unreadable(f"not JSON ({type(exc).__name__}: {jsonfields.shown(str(exc))})")
    if not isinstance(obj, dict):
        return Unreadable(f"not a JSON object but {_kind(obj)}")
    return obj


def read(session_id: str, root: Path | None = None) -> Found:
    """
    One session's file: the record, ``Absent``, or ``Unreadable`` with the reason.

    **Never raises and never waits**, whatever is under the name: a FIFO, a link,
    a directory and a file over ``MAX_FILE_BYTES`` are each ``Unreadable``, as is
    an id that is not one directory name. ``Absent`` means nothing is there at
    all, and is the only answer ``update`` will create a file on.
    """
    try:
        path = file_path(session_id, root)
        if path is None:
            return Unreadable(_not_an_id(session_id))
        found = _load(path)
        if isinstance(found, (Absent, Unreadable)):
            return found
        return decode(found, session_id=session_id)
    except (OSError, ValueError, RuntimeError) as exc:
        return Unreadable(f"{type(exc).__name__}: {exc}")


def listing(root: Path | None = None) -> Listing:
    """
    Every session directory under the root, in id order, with ``read``'s answer
    for each. Never raises.

    A root that does not exist is an empty listing: a first launch. Entries that
    are not directories, links to directories, and directories whose name is not
    a session id are skipped. No more than ``MAX_SESSIONS`` entries are taken,
    and ``problem`` says when there were more.

    It reads one file per session and blocks for all of them.
    """
    try:
        base = _under(root)
        ids: list[str] = []
        with os.scandir(base) as entries:
            taken = list(itertools.islice(entries, MAX_SESSIONS + 1))
        for entry in taken[:MAX_SESSIONS]:
            with contextlib.suppress(OSError):
                if (
                    entry.is_dir(follow_symlinks=False)
                    and files.session_dir(base, entry.name) is not None
                ):
                    ids.append(entry.name)
    except FileNotFoundError:
        return Listing()
    except (OSError, ValueError, RuntimeError) as exc:
        return Listing(problem=f"{type(exc).__name__}: {exc}")
    return Listing(
        sessions=tuple((session_id, read(session_id, base)) for session_id in sorted(ids)),
        problem=(
            f"more than the {MAX_SESSIONS} entries a listing takes; the rest are not shown"
            if len(taken) > MAX_SESSIONS
            else None
        ),
    )


# -- writing ----------------------------------------------------------------------


def _checked(changes: Mapping[str, object]) -> dict[str, Any] | Unwritten:
    """
    ``changes`` as the JSON values they are written as, or the first one that is
    not something a session file holds.

    Refused here and not at the next read, because a value ``decode`` would not
    take is a file this module wrote and then would not write again.
    """
    out: dict[str, Any] = {}
    for key, given in changes.items():
        if key in ("session_id", "format"):
            return Unwritten(f"{key!r} is not changed: the directory and the build decide it")
        if key not in _FIELDS:
            return Unwritten(
                f"{jsonfields.shown(key)} is not a key of {FILE_NAME} this build writes"
            )
        decoded = _FIELDS[key][0](given.value if isinstance(given, Policy) else given)
        if decoded is jsonfields.BAD or (key == "abandoned" and _abandoned_unread(given)):
            return Unwritten(f"{key!r} cannot be {jsonfields.shown(given)}")
        # As it reads back: a whole number given for a time is written as a float.
        out[key] = decoded.value if isinstance(decoded, Policy) else decoded
    return out


def _unread_entries(held: object) -> list[object]:
    """
    The entries of an ``abandoned`` value on disk that this build cannot read,
    as they are: kept by a write of the list, as a key it does not know is.
    """
    if not isinstance(held, list):
        return []
    return [entry for entry in held if isinstance(_abandoned_entry(entry), str)]


def update(
    session_id: str, changes: Mapping[str, object], root: Path | None = None
) -> Written | Unwritten:
    """
    Set the given keys of one session's file, keeping every other key the file
    has, known to this build or not. Never raises.

    The file is read again here and the object on disk is what the keys are set
    on, so a key a later build wrote -- at the top or nested in a value -- is
    written back as it was. ``format`` and ``session_id`` are written when the
    file lacks them and are not otherwise touched. The session's directory is
    made if it is not there.

    **Refused, with nothing written and the bytes on disk as they were**, when:

    - something is under the name that ``read`` calls ``Unreadable``, or the
      file's ``format`` is newer than ``FORMAT``;
    - the id is not one directory name;
    - a key is not one this build writes, or its value is not of the key's type
      (``policy`` takes a ``Policy`` or its value; a rung this build does not
      know cannot be written);
    - the result would be over ``MAX_FILE_BYTES``;
    - the write itself fails. The temp file is removed and the old file is whole.

    **Two keys are given and may be left as they were**, and ``Written.skipped``
    names them when they are:

    - ``task`` is the first launch's text and the card's title. Once the file
      has one that is not empty, it is never overwritten.
    - ``last_message`` longer than ``MAX_LAST_MESSAGE`` characters is not
      stored, and neither is a part of it: the file keeps the one it had.

    **One key is merged.** ``abandoned`` replaces the entries this build reads
    and keeps, after them, every entry of the file's list it cannot read: each
    may be a call the operator is owed, and only a person can say it is not.

    Flushed to the device before it is named, so the file survives the machine as
    well as the process. The directory entry is not flushed: losing it leaves the
    previous file, whole.
    """
    try:
        return _update(session_id, changes, root)
    except (OSError, ValueError, RuntimeError) as exc:
        return Unwritten(f"{type(exc).__name__}: {exc}")


def _update(
    session_id: str, changes: Mapping[str, object], root: Path | None
) -> Written | Unwritten:
    directory = session_dir(session_id, root)
    if directory is None:
        return Unwritten(_not_an_id(session_id))
    checked = _checked(changes)
    if isinstance(checked, Unwritten):
        return checked
    path = directory / FILE_NAME

    for _ in range(_ATTEMPTS):
        found = _load(path)
        if isinstance(found, Unreadable):
            return Unwritten(f"{FILE_NAME} is left as it is: {found.reason}")
        raw: dict[str, Any] = {} if isinstance(found, Absent) else found
        before = decode(raw, session_id=session_id)
        if isinstance(before, Unreadable):
            return Unwritten(f"{FILE_NAME} is left as it is: {before.reason}")
        if not before.writable:
            return Unwritten(
                f"{FILE_NAME} is left as it is: a newer build wrote it"
                f" (format {before.format}, and this build writes {FORMAT})"
            )

        skipped: list[str] = []
        for key, value in checked.items():
            if key == "task" and before.task:
                skipped.append(key)
            elif key == "last_message" and value is not None and len(value) > MAX_LAST_MESSAGE:
                skipped.append(key)
            elif key == "abandoned" and value is not None:
                raw[key] = [*value, *_unread_entries(raw.get(key))]
            else:
                raw[key] = value
        raw.setdefault("format", FORMAT)
        raw.setdefault("session_id", session_id)
        after = decode(raw, session_id=session_id)
        if isinstance(after, Unreadable):
            return Unwritten(after.reason)

        # ASCII out, so a lone surrogate the file held as an escape goes back as
        # one instead of failing to encode.
        data = (json.dumps(raw, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("ascii")
        if len(data) > MAX_FILE_BYTES:
            return Unwritten(f"{len(data)} bytes, over the {MAX_FILE_BYTES} a session file may be")
        directory.mkdir(parents=True, exist_ok=True)
        if isinstance(found, Absent):
            # Linked, not renamed: the name was free when it was read, and a
            # rename would replace whatever has been put there since without
            # reading it.
            try:
                create_once(directory, (FILE_NAME,), data)
            except FileExistsError:
                continue
        else:
            replace(path, data, durable=True)
        return Written(path=path, record=after, skipped=tuple(skipped))
    return Unwritten(f"{FILE_NAME} kept being created by another writer; not written")


# -- the stop journal -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AgentStopped:
    """
    The session's lead stopped one of its sub-agents
    (``driver.AgentSession.stop_subagents``), and why. Nothing lifts a stop, so
    there is no record of one ending.
    """

    KIND: ClassVar[str] = "agent-stopped"

    at: float
    agent_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class AgentSpawnedBy:
    """
    A sub-agent the session attributed to the sub-agent whose Agent call started
    it (``driver.AgentSession._spawned_by``). A stop reaches an agent's children
    by this, so a stop of the parent after a restart reaches a child started
    before it.
    """

    KIND: ClassVar[str] = "agent-spawned-by"

    at: float
    agent_id: str
    parent: str


StopFact = AgentStopped | AgentSpawnedBy
StopRecord = StopFact | codec.RecordingStopped | codec.Unrecognised

# The stop journal's table: what ``files.read`` decodes it under.
STOP_KINDS: codec.Kinds[StopRecord] = codec.kinds(*get_args(StopFact))


@dataclass(frozen=True, slots=True)
class StopTable:
    """
    What a session's stop journal says, folded: each stopped agent and the reason
    it was first stopped for, and each attributed child and its parent.

    ``damage`` is why the journal could not be read to its end, or None. The
    records before it are here; what came after is not, and a reader that cannot
    tell which agents those were has to say so rather than act as if it knew.
    """

    stopped: dict[str, str]
    spawned_by: dict[str, str]
    damage: str | None = None


@dataclass(frozen=True, slots=True)
class StopWritten(files.Written):
    """
    A record is in the stop journal (``files.Written``), and ``uncounted`` is why
    ``stops.count`` could not be raised to include it, or None. Not counted, the
    record going missing later is not noticed by ``read_stops``.
    """

    uncounted: str | None = None


def _count_path(session_id: str, root: Path | None) -> Path | None:
    directory = session_dir(session_id, root)
    return None if directory is None else directory / _STOPS_COUNT


def record_stop(
    session_id: str,
    record: StopFact | codec.RecordingStopped,
    root: Path | None = None,
) -> StopWritten | files.Unwritten:
    """
    Append one record to the session's stop journal, then raise ``stops.count``
    to include it. Never raises.

    ``codec.RecordingStopped`` is the session saying the journal may be missing
    a stop (``driver.AgentSession._record_stop_fact``), which ``read_stops``
    reads as damage from then on.

    Blocks on the listing and the flushes ``files.append`` and the count's
    replace do, milliseconds, on the thread that calls it.
    """
    directory = stops_dir(session_id, root)
    counted = _count_path(session_id, root)
    if directory is None or counted is None:
        return files.Unwritten(_not_an_id(session_id))
    written = files.append(directory, record)
    if isinstance(written, files.Unwritten):
        return written
    uncounted = None
    try:
        replace(counted, f"{written.ordinal + 1}\n".encode("ascii"), durable=True)
    except (OSError, ValueError) as exc:
        uncounted = f"{type(exc).__name__}: {exc}"
    return StopWritten(written.ordinal, written.path, written.gap, uncounted)


def _counted(session_id: str, root: Path | None) -> int | str | None:
    """
    How many records ``stops.count`` says the journal reached; None when there
    is no count, which claims nothing; the reason as text when it is there and
    cannot be read.
    """
    path = _count_path(session_id, root)
    if path is None:
        return None
    try:
        text = read_regular(path, _COUNT_BYTES).decode("ascii").strip()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as exc:
        return f"{_STOPS_COUNT} could not be read ({type(exc).__name__}: {exc})"
    if not (text.isascii() and text.isdigit()):
        return f"{_STOPS_COUNT} does not hold a count ({jsonfields.shown(text)})"
    return int(text)


def read_stops(session_id: str, root: Path | None = None) -> StopTable:
    """
    The session's stop journal, folded (``StopTable``). Never raises.

    A journal that does not exist, with no ``stops.count``, is an empty table: a
    session whose lead stopped nobody. A kind this build does not know is
    skipped, since it is a later build's statement this one cannot act on; that
    is not damage.

    Damage is, besides a record that is missing or does not decode
    (``files.read``): a ``codec.RecordingStopped``, which a run that found the
    journal short, or failed to append to it, wrote before carrying on; fewer
    records than ``stops.count`` says the journal reached, a missing directory
    included; and a ``stops.count`` that cannot be read.
    """
    directory = stops_dir(session_id, root)
    if directory is None:
        return StopTable({}, {}, _not_an_id(session_id))
    log = files.read(directory, STOP_KINDS)
    stopped: dict[str, str] = {}
    spawned_by: dict[str, str] = {}
    short: str | None = None
    for ordinal, record in enumerate(log.records):
        match record:
            case AgentStopped():
                stopped.setdefault(record.agent_id, record.reason)
            case AgentSpawnedBy():
                spawned_by.setdefault(record.agent_id, record.parent)
            case codec.RecordingStopped():
                if short is None:
                    short = (
                        f"record {ordinal} says a stop may be missing before it: {record.reason}"
                    )
            case codec.Unrecognised():
                pass
            case _:
                assert_never(record)
    damage = None
    if log.damage is not None:
        damage = f"record {log.damage.ordinal}: {log.damage.reason}" + (
            f", and {log.damage.unread} after it unread" if log.damage.unread else ""
        )
    elif short is not None:
        damage = short
    else:
        counted = _counted(session_id, root)
        if isinstance(counted, str):
            damage = counted
        elif counted is not None and counted > len(log.records):
            damage = (
                f"{_STOPS_COUNT} says {counted} records were written and "
                f"{len(log.records)} are there"
            )
    return StopTable(stopped, spawned_by, damage)
