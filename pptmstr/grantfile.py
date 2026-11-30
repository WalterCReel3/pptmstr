"""
The grants a session was launched with, on disk: ``sessions/<session id>/grants.json``.

**Kept so a resume can show them, never so a resume can arm them.** The operator
ruled (O1, ``dq-1de0e4d755c2``) "They need a re-review": the grants typed at
launch are kept with the session, and a resume shows each one to the operator
and arms none until they confirm it in that resume's window
(planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R3). What
is kept is each template line as the operator typed it, not its resolution: a
resume parses and resolves every line again (``grant.parse``, ``grant.resolve``),
because the directory the session runs in decides what the session can write,
and so which programs may be granted, and it may have changed since.

**A built-in preset is kept by its key, not its line.** The dependency check
(``grantpresets.is_builtin``) is built directly as a template, and its line is a
display rendering ``grant.parse`` refuses: a leading option and a quoted script.
It is kept as ``{"preset": key, "program": path}`` (``PresetEntry``), and a
resume rebuilds it from ``grantpresets`` by key and re-checks ``is_builtin``,
so the exemption it carries comes from pptmstr's source and never from this
file. Every other grant, the ``gh`` presets included, is kept as its line: those
lines parse back to the same template.

**Its own file, with its own format, beside ``session.json``.** A grant is a
permission and the session file is decoration (``sessionfile``), so the two are
read by different rules: an unreadable session file still lets a session be
resumed, and an unreadable grants file arms nothing.

**Written once, at a new launch, and never over anything.** ``write`` links the
file into place and refuses a name that is taken (``ondisk.create_once``). A
resume does not write it, so dropping a grant in one resume's window does not
drop it from the next resume's review: every resume reviews what was typed at
launch.

**Versioning**, as ``commandfile.FORMAT``: a key this build does not know is
ignored, and a file whose ``format`` is newer than ``FORMAT`` is never armed from.
Unlike a command record it is not shown either: what a newer build meant by a
grant line is the thing this build cannot know, and showing a line it would not
arm adds nothing to the review. A preset entry is additive at format 1: a build
from before it reads a file holding one as not a list of lines, so as
``Unreadable`` whole, and arms nothing from it. Inside a preset entry no key is
ignored: an entry with one this build does not know is not one it can vouch for,
and the file is ``Unreadable``.

**Who else can write it.** No session. The directory is under the sessions
root, which a contained session's sandbox denies to ``Bash``
(``gate.sandbox.denied_record_writes``), and the gate refuses a write tool whose
target is any session's grants file on every rung, the session's own included
(``gate.reach.grants_written``), rather than parking it for the operator with
the other records: a session that wrote here would be granting itself. Whatever
is here, nothing is armed until the operator confirms it at resume.

Every function that touches the disk blocks. Nothing here starts a thread.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import grant, grantpresets, jsonfields, sessionfile
from .ondisk import create_once, read_regular

# The format this build writes, and the newest it will arm from.
FORMAT = 1

FILE_NAME = "grants.json"

# Twelve lines (``grant.MAX_TEMPLATES``) of a few hundred characters each fit
# with room to spare; a file over this is not one pptmstr wrote.
MAX_FILE_BYTES = 1 << 16


_PRESET_KEYS = frozenset({"preset", "program"})


@dataclass(frozen=True, slots=True)
class PresetEntry:
    """
    A built-in preset as kept: its ``grantpresets`` key and the program it was
    launched with. Neither is trusted at resume: the template is rebuilt from
    the key, and the program is checked against the one found now.
    """

    key: str
    program: str


# One kept grant: a line as typed, or a built-in preset by key.
Entry = str | PresetEntry


@dataclass(frozen=True, slots=True)
class Kept:
    """
    The grants the session was launched with, in the order armed. An empty
    tuple is a file that says the session had none.
    """

    entries: tuple[Entry, ...]


def entry_of(template: grant.Template) -> Entry:
    """
    How ``template`` is kept: by key where it is the built-in dependency check,
    whose line does not parse back, and as its line otherwise.
    """
    if grantpresets.is_builtin(template):
        return PresetEntry(grantpresets.INTERPRETER_KEY, template.program)
    return template.line


def shown(entry: Entry) -> str:
    """``entry`` as one line of text, for the review to name it by."""
    if isinstance(entry, PresetEntry):
        return f"built-in preset {entry.key!r}, run by {entry.program}"
    return entry


def _entry(obj: object) -> Entry | None:
    """One entry from the file, or None for one that is neither form."""
    if isinstance(obj, str):
        return obj
    if (
        isinstance(obj, dict)
        and obj.keys() == _PRESET_KEYS
        and isinstance(obj["preset"], str)
        and isinstance(obj["program"], str)
    ):
        return PresetEntry(obj["preset"], obj["program"])
    return None


@dataclass(frozen=True, slots=True)
class Absent:
    """No grants file: a session launched without grants, or before this build."""


@dataclass(frozen=True, slots=True)
class Unreadable:
    """
    Something is under the name and nothing is armed from it: not JSON, not
    this shape, a newer format, or not a regular file. ``reason`` is shown on
    the resume form as it is.
    """

    reason: str


Found = Kept | Absent | Unreadable


@dataclass(frozen=True, slots=True)
class Written:
    path: Path


@dataclass(frozen=True, slots=True)
class Unwritten:
    """Nothing was written, and why."""

    reason: str


def path(session_id: str, root: Path | None = None) -> Path | None:
    """
    The session's grants file, or None for an id that has no directory
    (``sessionfile.session_dir``).
    """
    directory = sessionfile.session_dir(session_id, root)
    return None if directory is None else directory / FILE_NAME


def decode(obj: object) -> Kept | Unreadable:
    """
    The entries in a parsed file, or why none are taken. Every entry or none:
    a file that holds one entry this build cannot take is not a review of the
    others, since the operator would be shown fewer grants than were armed. A
    preset entry whose key this build does not know is taken, and the review
    refuses it alone.
    """
    if not isinstance(obj, dict):
        return Unreadable("it is not a JSON object")
    fmt = obj.get("format")
    if not isinstance(fmt, int) or isinstance(fmt, bool):
        return Unreadable(f"its format is {jsonfields.shown(fmt)}, not a number")
    if fmt > FORMAT:
        return Unreadable(f"a newer build wrote it (format {fmt}; this build reads {FORMAT})")
    held = obj.get("grants")
    if not isinstance(held, list):
        return Unreadable("its grants are not a list")
    entries = tuple(_entry(each) for each in held)
    if any(each is None for each in entries):
        return Unreadable("its grants are not each a line or a built-in preset")
    if len(entries) > grant.MAX_TEMPLATES:
        return Unreadable(
            f"it holds {len(entries)} grants; a session takes at most {grant.MAX_TEMPLATES}"
        )
    return Kept(tuple(each for each in entries if each is not None))


def read(session_id: str, root: Path | None = None) -> Found:
    """
    The session's kept grants, ``Absent``, or ``Unreadable`` with the reason.
    Never raises: what is under the name decides nothing but what the resume
    form says.
    """
    try:
        where = path(session_id, root)
        if where is None:
            return Unreadable(f"{jsonfields.shown(session_id)} is not a session id")
        try:
            held = read_regular(where, MAX_FILE_BYTES)
        except (FileNotFoundError, NotADirectoryError):
            return Absent()
        except OSError as exc:
            return Unreadable(f"{type(exc).__name__}: {exc}")
        try:
            obj = json.loads(held.decode("utf-8"), parse_constant=jsonfields.not_json)
        except (ValueError, RecursionError) as exc:
            return Unreadable(f"not JSON ({type(exc).__name__})")
        return decode(obj)
    except (OSError, ValueError, RuntimeError) as exc:
        return Unreadable(f"{type(exc).__name__}: {exc}")


def encode(entries: tuple[Entry, ...]) -> bytes:
    """
    The file for ``entries``. ASCII out, so a character JSON escapes goes as an
    escape and the file reads back as the same entries.
    """
    grants = [
        {"preset": each.key, "program": each.program} if isinstance(each, PresetEntry) else each
        for each in entries
    ]
    obj = {"format": FORMAT, "grants": grants}
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("ascii")


def write(
    session_id: str, entries: tuple[Entry, ...], root: Path | None = None
) -> Written | Unwritten:
    """
    Keep ``entries`` (``entry_of`` each armed template) as the grants
    ``session_id`` was launched with. Never over a file that is there, whatever
    it holds: the grants are written once, at the launch that armed them. Never
    raises.
    """
    try:
        directory = sessionfile.session_dir(session_id, root)
        if directory is None:
            return Unwritten(f"{jsonfields.shown(session_id)} is not a session id")
        if len(entries) > grant.MAX_TEMPLATES:
            return Unwritten(
                f"{len(entries)} grants; a session takes at most {grant.MAX_TEMPLATES}"
            )
        data = encode(entries)
        if len(data) > MAX_FILE_BYTES:
            return Unwritten(f"{len(data)} bytes, over the {MAX_FILE_BYTES} a grants file may be")
        directory.mkdir(parents=True, exist_ok=True)
        try:
            linked = create_once(directory, (FILE_NAME,), data)
        except FileExistsError:
            return Unwritten(f"a {FILE_NAME} is already there, and it is left as it is")
        return Written(linked.path)
    except (OSError, ValueError, RuntimeError) as exc:
        return Unwritten(f"{type(exc).__name__}: {exc}")
