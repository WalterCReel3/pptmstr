"""
Which directories the operator trusts an unattended session to work in.

**What trust means.** The operator lets a session on a rung that writes unattended
(``Policy.requires_containment``) have a trusted directory as its working region,
whatever lies below it. It is a decision about the directory and not about one
session: it is asked once, the first time such a session would write there, and
remembered (CLAUDE.md, "The operator is the authority on their own machine").

**Where it is kept, and who writes it.** One file, ``trust.json`` under
``settings.config_dir()``, beside the records pptmstr already keeps from sessions.
Only ``grant`` writes it, and ``grant`` is pptmstr's own call on the operator's
press, never a tool call. No session writes it, contained or not: the sandbox denies
it to a contained command's writes (``gate.sandbox.denied_trust``), and the gate
refuses every write tool that names it, on every rung
(``gate.classify.trust_written``). A session that could write it could grant itself
trust.

**Keyed on the resolved real path at the time of the grant.** A symlink to a
trusted directory is trusted, because it resolves to the key. A link re-pointed
after the grant, or a trusted directory moved elsewhere, is not trusted at its new
place, because the key is where the directory was when the operator was shown it.

**Exactly that directory: a difference from Claude Code, known and kept.** A
directory below a trusted one is not trusted by it. Claude Code's rule, as read from
the CLI the SDK bundles, is wider in one way and bounded in two: a working directory
is trusted when it or a directory above it holds an accepted entry; the walk up
goes no higher than the root of the git repository it is in; and trust at the home
directory lasts the session and is never persisted. Exact matching never trusts
more than the operator was shown, which the upward walk can: a linked worktree's
session writes its main repository's git directory, which a summary of a
directory above it does not list, and the walk without its two bounds would make
one trust of ``~`` cover every directory below it. Adopting Claude Code's rule is a
change to ``trusts`` alone, with the git root found by the shell and passed in; the
file's format does not change.

**The file.** ``{"version": 1, "directories": {"<realpath>": {"trusted_at":
"<ISO-8601 UTC>", "shown": "<the reach summary the operator saw>"}}}``. It is
written whole and atomically, by ``ondisk.replace``, flushed before the rename.

**Nothing is trusted unless the file says so plainly.** A missing file, one that
cannot be read, one that is not exactly this shape, or one of another version
trusts nothing, and ``load`` never raises. The file is read only as a regular file
under its own name (``ondisk.read_regular``): a link at that name leads wherever it
points, possibly somewhere a session writes, so it is read as unreadable.

**There is no revocation in the UI.** Deleting a directory's entry from the file,
or the file itself, revokes trust.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import ondisk, settings

__all__ = [
    "FILE_NAME",
    "MAX_FILE_BYTES",
    "VERSION",
    "Trust",
    "encoded",
    "grant",
    "granted",
    "is_trusted",
    "load",
    "parsed",
    "store_path",
    "trusts",
]

FILE_NAME = "trust.json"
VERSION = 1

# The most a store may be before it is read as unreadable. Each entry is a path and
# a reach summary, so this is thousands of directories; a file past it is not one
# pptmstr wrote.
MAX_FILE_BYTES = 1 << 22


@dataclass(frozen=True, slots=True)
class Trust:
    """
    One trusted directory's entry: when the operator trusted it, as ISO-8601 in UTC,
    and the reach summary they were shown when they did.
    """

    trusted_at: str
    shown: str


@dataclass(frozen=True, slots=True)
class _Unreadable:
    """
    A store that is there and says nothing this module can read, and why.
    """

    why: str


# -- the core: no IO, no clock --------------------------------------------------


def trusts(directories: Mapping[str, Trust], real: str) -> bool:
    """
    Whether ``directories`` trusts the directory whose resolved real path is
    ``real``. ``real`` is already resolved; ``is_trusted`` resolves it.
    """
    return real in directories


def parsed(data: bytes) -> dict[str, Trust] | None:
    """
    The directories a store's bytes trust, or None when they are not a version-1
    store.

    All or nothing: one entry that is not an object holding a string ``trusted_at``
    and a string ``shown`` makes the whole file unreadable, rather than leaving the
    rest trusted on a guess about what the operator meant. ``version`` must be the
    integer 1, so ``true`` and ``1.0`` are not it. Keys other than these are ignored.
    """
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict):
        return None
    version = document.get("version")
    if type(version) is not int or version != VERSION:
        return None
    entries = document.get("directories")
    if not isinstance(entries, dict):
        return None
    directories: dict[str, Trust] = {}
    for directory, entry in entries.items():
        if not isinstance(entry, dict):
            return None
        trusted_at, shown = entry.get("trusted_at"), entry.get("shown")
        if not isinstance(trusted_at, str) or not isinstance(shown, str):
            return None
        directories[directory] = Trust(trusted_at=trusted_at, shown=shown)
    return directories


def granted(
    directories: Mapping[str, Trust], real: str, shown: str, now: datetime
) -> dict[str, Trust]:
    """
    ``directories`` with ``real`` trusted at ``now``, having been shown ``shown``.
    A directory trusted again keeps the newer time and summary. ``now`` must be
    timezone-aware.
    """
    at = now.astimezone(UTC).isoformat(timespec="seconds")
    return {**directories, real: Trust(trusted_at=at, shown=shown)}


def encoded(directories: Mapping[str, Trust]) -> bytes:
    """
    ``directories`` as the store's bytes: sorted, indented JSON and a newline.

    ASCII, with everything else escaped. A directory name that is not UTF-8 is held
    by Python as surrogate escapes, and ``\\udcxx`` written out reads back as the
    same string, which a UTF-8 encoding of it would refuse to write.
    """
    document = {
        "version": VERSION,
        "directories": {
            directory: {"trusted_at": entry.trusted_at, "shown": entry.shown}
            for directory, entry in directories.items()
        },
    }
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("ascii")


# -- the shell ------------------------------------------------------------------


def store_path() -> Path:
    """
    Where the store is: ``trust.json`` under ``settings.config_dir()``, asked
    through the module at call time so a test's redirect of it reaches here.
    """
    return settings.config_dir() / FILE_NAME


def _stored(path: Path) -> dict[str, Trust] | _Unreadable:
    """
    The directories the store at ``path`` trusts, none when nothing is there, or
    why what is there cannot be read.
    """
    try:
        data = ondisk.read_regular(path, MAX_FILE_BYTES)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        return _Unreadable(f"it cannot be read ({error})")
    directories = parsed(data)
    if directories is None:
        return _Unreadable(f"it is not a version-{VERSION} trust store")
    return directories


def load() -> Mapping[str, Trust]:
    """
    The directories the operator trusts. Empty when the store is missing,
    unreadable, malformed or of another version. Never raises.
    """
    try:
        found = _stored(store_path())
    except (OSError, RuntimeError, ValueError):
        return {}
    return {} if isinstance(found, _Unreadable) else found


def is_trusted(directory: str | os.PathLike[str]) -> bool:
    """
    Whether the operator trusts ``directory``, resolved to its real path here,
    symlinks followed; a relative one is resolved from this process's working
    directory. Never raises: a path that cannot be resolved is not trusted.
    """
    try:
        real = os.path.realpath(directory)
    except (OSError, ValueError):
        return False
    return trusts(load(), real)


def grant(directory: str | os.PathLike[str], shown: str) -> None:
    """
    Record that the operator trusts ``directory``, keyed on its real path now,
    having been shown ``shown``, the summary of what a session there can reach.

    Raises ``OSError`` when the trust is not recorded, and a caller shows it: an
    operator who pressed "trust" and is asked again next time without being told
    why has been blocked without a reason. It is not recorded when:

    - ``directory`` is not a directory;
    - the store is there and cannot be read. It is left as it is, not written over:
      it may be the operator's hand edit with a typo, or a newer pptmstr's file,
      and either holds trust this would erase. The message names the file, so the
      operator can fix or delete it;
    - the write fails. The previous file is left whole and no staged file is left
      behind.

    The store is read, changed and written whole, so two grants at once can lose
    one of them. Call this only from the one thread that answers the operator.
    """
    if not isinstance(shown, str):
        raise TypeError(f"shown must be the summary's text, not {type(shown).__name__}")
    try:
        real = os.path.realpath(directory)
    except ValueError as error:
        raise NotADirectoryError(errno.ENOTDIR, f"not a directory to trust ({error})") from error
    if not os.path.isdir(real):
        raise NotADirectoryError(errno.ENOTDIR, "not a directory to trust", real)
    target = store_path()
    found = _stored(target)
    if isinstance(found, _Unreadable):
        raise OSError(
            f"{target} was not written over: {found.why}, so nothing in it is trusted. "
            f"Fix or delete it, then trust the directory again"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    data = encoded(granted(found, real, shown, datetime.now(UTC)))
    ondisk.replace(target, data, durable=True)
