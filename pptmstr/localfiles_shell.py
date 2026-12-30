"""
The shell of a link that names a local file: one worker thread that looks at the disk, a
reader that opens a file once by descriptor, a private copier, a map of what is known,
and the opener. The rules are ``localfiles``'s; this module calls them and holds none
of its own. Written for ``planning/2026-12-23-a-link-can-name-a-local-file.md``; the
section numbers are that record's.

**Nothing here runs on the frame thread except bookkeeping.** ``peek`` reads a map,
``request``, ``click`` and ``confirm`` put one job on a queue and return, ``drain`` takes
what the worker has reported, and none of them touches a file, a process or a clock
other than the injected ``now``. The one worker thread (``serialworker.SerialWorker``,
whose ``settle`` must be total, so every job's body is guarded) does the rest. Every
filesystem, process and clock call it makes is a field of ``Ports``, so a test supplies
the desktop; only the copier's directory work calls ``os`` itself, on the directory
``Ports.copy_dir`` names.

A click is two jobs. PREPARE places the path, opens it once with ``O_NOFOLLOW`` and
``O_NONBLOCK``, requires a regular file from ``fstat``, asks the descriptor where it is
(``/proc/self/fd/N``, or ``F_GETPATH`` on macOS) and holds that path to the roots, reads
at most ``HEAD_SIZE`` bytes to classify (``COPY_CAP`` for a copy, whatever ``st_size``
says), applies the refusals (a page's copy is also searched over every byte it holds),
asks ``xdg-mime`` for the type of the exact path that would be launched, and asks
``xdg-mime query default`` for the handler; a type with none is refused, since
``xdg-open`` would fall back to a program the modal cannot name. Its answer is a
``Prepared``, which the confirm modal shows. LAUNCH runs when the operator confirms.
For an ORIGINAL it opens the file again, requires the same path and the same identity
(device, inode, mode, size and both times), repeats every refusal on the file as it is
now, and opens the path once more after the type query to require the identity again,
then starts ``[opener, resolved path]``. For a COPY it requires the copy made in
PREPARE, from the descriptor's own bytes, to be the file it was. A copy's bytes come
only from the one descriptor: nothing is read from the path a second time.

**The identity includes the change time.** Modification time can be set back with
``utime``; the change time cannot, and any write or ``chmod`` moves it.

**What remains for an ORIGINAL hand-off.** The handler opens the path by name some time
after the last check here, from milliseconds to seconds, and whatever can write that
directory can replace the file in that window, including with a symlink to a program.
The checks make a swap pay: the file has to pass the same refusals twice and keep its
identity once, and a swap that is not made by the moment of LAUNCH's last read is
refused. They do not close the window; only a COPY does. A COPY is what a hand-off of
images and PDFs is, and what text and a page become where the directory's writer is
least trusted, if ``localfiles.TEXT_COPY_WHEN_UNATTENDED`` or
``localfiles.HTML_COPY_WHEN_UNATTENDED`` is set (planning record choice 4, decided "Same
as attended": both are off, so a file from an unwatched session, or in a directory an
autonomous session writes, is an ORIGINAL like any other). An HTML page is an ORIGINAL
too, so the window applies to it, and what the browser then does with the page is the
page's: its scripts run (``localfiles.HTML_ATTENDED``, choice 3, decided). What a handler
then does with a file it did not expect was not measured: no handler was launched in
these tests.
A COPY is safe from a writer of the original, not from another process of the same user
that can write the copies' directory, which is ``0700`` and ours but not hidden from the
operator's own account; LAUNCH requires the copy's identity to be what PREPARE wrote,
and that is all it does about them.

The facts map answers a hover without the disk. An answer is kept for the life of the
run when the file exists and for ``NEGATIVE_TTL`` seconds when it does not, at most
``FACTS_MAX`` are held (the one held longest goes first: a look from the frame moves
nothing), at most ``SWEEP_LIMIT`` are asked for in a sweep, and the app starts one a
frame. ``version`` changes when a held answer changes what a view would show, and an
eviction changes nothing, so a view reads again only then. A click that fails drops its
answer.

**Two workers.** Looking at files for a reply's facts is on one thread and everything a
click needs is on another: PREPARE, LAUNCH, the contexts they are made under and the
exit cleanup. A click is never queued behind a reply's hundreds of paths, and a path
that hangs a look (a dead mount under a root) stalls the facts and not the click.
"""

from __future__ import annotations

import enum
import errno
import fcntl
import itertools
import os
import re
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from . import brief, ids, links, localfiles
from .gate.policy import Policy
from .gate.sandbox import DENIED_CREDENTIAL_FILES, denied_channels, denied_records
from .localfiles import (
    COPY_CAP,
    HEAD_SIZE,
    Action,
    Handoff,
    Kind,
    LinkContext,
    Mode,
    Placed,
    Realpath,
    Refused,
    classify,
    containing_root,
    copy_name,
    decide,
    handoff_refusal,
    launch_path_refusal,
    make_context,
    mime_refusal,
    page_refusal,
    parse,
    place,
    under_roots,
    with_csp,
)
from .log import LOG
from .serialworker import CLOSE_TIMEOUT, SerialWorker

if TYPE_CHECKING:
    from .model import AgentRecord, Snapshot
    from .settings import Settings

__all__ = [
    "FACTS_MAX",
    "NEGATIVE_TTL",
    "SWEEP_LIMIT",
    "Fact",
    "FactState",
    "Identity",
    "Launched",
    "LaunchDone",
    "LinkInputs",
    "LocalFiles",
    "Outcome",
    "Places",
    "Ports",
    "Prepared",
    "PrepareDone",
    "Roots",
    "Rungs",
    "confirm_lines",
    "default_places",
    "inputs_for",
    "resolve",
    "roots_for",
    "shown",
]

# How long a "not there" is believed: the commonest miss is a file named in a reply
# before it is on disk.
NEGATIVE_TTL = 10.0
FACTS_MAX = 512
SWEEP_LIMIT = 64

# A copy this old is removed.
COPY_MAX_AGE = 24 * 60 * 60

_CHUNK = 64 * 1024
_REASON_MAX = 200

# The names the copier writes: `copy_name`'s, and the temporary name a copy has until
# it is renamed into place. Nothing else in the directory is ever removed.
_COPY_FILE = re.compile(r"[0-9a-f]{16}\.[a-z]{2,4}")
_COPY_TEMP = re.compile(r"\.[0-9a-f]{16}\.tmp")

_MIME_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+\-]*/[a-z0-9][a-z0-9!#$&^_.+\-]*")

_OPEN_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


# ---------------------------------------------------------------------------
# What touches the system, injected
# ---------------------------------------------------------------------------


# The kernel's own limit on symlinks followed in one lookup (ELOOP beyond it).
_LINKS_MAX = 40


def _worth_a_look(candidate: PurePosixPath, roots: tuple[str, ...]) -> bool:
    """
    Whether ``candidate`` is inside some root or an ancestor of one: the only places a
    path bound for a root can pass through.
    """
    return any(
        candidate.is_relative_to(root) or PurePosixPath(root).is_relative_to(candidate)
        for root in roots
    )


def resolve(path: str, roots: tuple[str, ...] | None = None) -> str | None:
    """
    ``path`` with its symlinks followed, as the core's ``Realpath`` wants it, or None.

    It walks the path one component at a time with ``lstat`` and ``readlink`` (what
    ``os.path.realpath`` does) and, when ``roots`` are given, stops with no further look
    as soon as the prefix it has reached is neither inside a root nor an ancestor of
    one: a link inside a root that points at ``/net/host`` costs one ``readlink`` and no
    ``lstat`` under ``/net``, so showing a reply cannot make this process reach for a
    host the model named. A component that is not there ends the lookup and the rest is
    taken as written, as ``tree.placed`` does: a file not yet written is still placed.
    More symlinks than the kernel follows (``_LINKS_MAX``) is a loop, and None, as it is
    for ``tree.placed``. ``roots`` None is no bound.
    """
    if not path.startswith("/"):
        path = os.path.join(os.getcwd(), path)
    resolved: list[str] = []
    todo = path.split("/")[::-1]
    links = 0
    there = True
    while todo:
        name = todo.pop()
        if name in ("", "."):
            continue
        if name == "..":
            if resolved:
                resolved.pop()
            continue
        if not there:
            resolved.append(name)
            continue
        candidate = PurePosixPath("/", *resolved, name)
        if roots is not None and not _worth_a_look(candidate, roots):
            return None
        here = str(candidate)
        try:
            found = os.lstat(here)
        except (FileNotFoundError, NotADirectoryError):
            there = False
            resolved.append(name)
            continue
        if not stat.S_ISLNK(found.st_mode):
            resolved.append(name)
            continue
        links += 1
        if links > _LINKS_MAX:
            return None
        target = os.readlink(here)
        if target.startswith("/"):
            resolved.clear()
        todo.extend(target.split("/")[::-1])
    return "/" + "/".join(resolved)


def _open_fd(path: str) -> int:
    return os.open(path, _OPEN_FLAGS)


def _fd_path(fd: int) -> str | None:
    """
    Where the kernel says the open descriptor is, or None. On Linux the target of
    ``/proc/self/fd/N``; on macOS ``F_GETPATH``. Neither is run on macOS here.
    """
    if sys.platform.startswith("linux"):
        try:
            return os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            return None
    getpath = getattr(fcntl, "F_GETPATH", None)
    if getpath is None:
        return None
    try:
        raw: bytes = fcntl.fcntl(fd, getpath, b"\0" * 1024)
    except OSError:
        return None
    return os.fsdecode(raw.split(b"\0", 1)[0])


def _one_line(text: str, limit: int = _REASON_MAX) -> str:
    """
    The first line of ``text``, with anything that is not printable made a space and cut
    to ``limit``: a handler's name and a type are drawn in a modal.
    """
    first = text.strip().splitlines()[0] if text.strip() else ""
    return "".join(ch if ch.isprintable() else " " for ch in first)[:limit].strip()


def _query(argv: list[str]) -> str:
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return _one_line(done.stdout) if done.returncode == 0 else ""


def _xdg_mime(path: str) -> str:
    return _query(["xdg-mime", "query", "filetype", path])


def _xdg_default(mime: str) -> str:
    if _MIME_TYPE.fullmatch(mime) is None:
        return ""
    return _query(["xdg-mime", "query", "default", mime])


def _copy_dir() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    cache = os.environ.get("XDG_CACHE_HOME", "")
    if runtime.startswith("/"):
        base = runtime
    elif cache.startswith("/"):
        base = cache
    else:
        base = os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "pptmstr", "copies")


@dataclass(frozen=True, slots=True)
class Ports:
    """
    Every call the shell makes to the system, so a test needs no desktop. The defaults
    are the real ones. ``head_size`` and ``copy_cap`` are the read bounds.
    """

    open_fd: Callable[[str], int] = _open_fd
    fstat: Callable[[int], os.stat_result] = os.fstat
    read: Callable[[int, int], bytes] = os.read
    close: Callable[[int], None] = os.close
    fd_path: Callable[[int], str | None] = _fd_path
    stat_path: Callable[[str], os.stat_result] = os.stat
    realpath: Realpath = resolve
    xdg_mime: Callable[[str], str] = _xdg_mime
    xdg_default: Callable[[str], str] = _xdg_default
    launch: links.Launch = links._spawn
    now: Callable[[], float] = time.monotonic
    wall: Callable[[], float] = time.time
    platform: str = sys.platform
    copy_dir: Callable[[], str] = _copy_dir
    euid: Callable[[], int] = os.geteuid
    head_size: int = HEAD_SIZE
    copy_cap: int = COPY_CAP


# ---------------------------------------------------------------------------
# What a click comes to
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Identity:
    """
    What a file is to the kernel: if any of it differs between PREPARE and LAUNCH, it is
    not the file the operator was shown.
    """

    dev: int
    ino: int
    mode: int
    size: int
    mtime_ns: int
    ctime_ns: int


def identity_of(st: os.stat_result) -> Identity:
    return Identity(
        dev=st.st_dev,
        ino=st.st_ino,
        mode=st.st_mode,
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        ctime_ns=st.st_ctime_ns,
    )


def _changed(before: Identity, after: Identity) -> tuple[str, ...]:
    """
    Which parts of the identity differ, named for a reason. Empty means the same file.
    """
    names = (
        ("device", before.dev != after.dev),
        ("inode", before.ino != after.ino),
        ("mode", before.mode != after.mode),
        ("size", before.size != after.size),
        ("modification time", before.mtime_ns != after.mtime_ns),
        ("change time", before.ctime_ns != after.ctime_ns),
    )
    return tuple(name for name, differs in names if differs)


@dataclass(frozen=True, slots=True)
class Prepared:
    """
    What the confirm modal shows, and what LAUNCH holds the file to. ``resolved`` is the
    file's own path as the kernel gave it; ``launch_path`` is what the opener will be
    given: the same path for an ORIGINAL, the private copy's for a COPY. ``identity`` is
    of the file at ``launch_path``. ``size`` is the original's. ``written`` is the
    destination as the writer wrote it.
    """

    written: str
    resolved: str
    kind: Kind
    size: int
    mime: str
    handler: str
    mode: Mode
    launch_path: str
    identity: Identity
    scripts_blocked: bool
    unattended: bool
    context: LinkContext
    in_region: bool = False


@dataclass(frozen=True, slots=True)
class Launched:
    """
    The opener was started with ``path``.
    """

    path: str


@dataclass(frozen=True, slots=True)
class PrepareDone:
    ticket: int
    destination: str
    result: Prepared | Refused


@dataclass(frozen=True, slots=True)
class LaunchDone:
    ticket: int
    result: Launched | Refused


@dataclass(frozen=True, slots=True)
class Gone:
    """
    A job that asked for nothing to be shown was given up. The frame ignores it.
    """

    ticket: int


Outcome = PrepareDone | LaunchDone | Gone


# ---------------------------------------------------------------------------
# The reader
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Open:
    fd: int
    path: str
    stat: os.stat_result

    @property
    def identity(self) -> Identity:
        return identity_of(self.stat)


def _not_a_file(mode: int) -> str:
    for test, what in (
        (stat.S_ISDIR, "a directory"),
        (stat.S_ISFIFO, "a FIFO"),
        (stat.S_ISSOCK, "a socket"),
        (stat.S_ISCHR, "a character device"),
        (stat.S_ISBLK, "a block device"),
    ):
        if test(mode):
            return what
    return "not a regular file"


def _why_open(error: OSError) -> str:
    if error.errno == errno.ELOOP:
        return "the file is a symbolic link, which is not opened"
    if error.errno == errno.ENOENT:
        return "the file does not exist"
    if error.errno == errno.ENXIO:
        return "the path is a socket or device, not a regular file"
    return f"the file could not be opened: {_one_line(os.strerror(error.errno or 0))}"


def _fd_path_refusal(path: str | None, context: LinkContext, expected: str | None) -> str | None:
    """
    Why where the descriptor is does not pass, or None. It is the core's ``under_roots``
    asked of the descriptor's own path, which closes what ``O_NOFOLLOW`` leaves open: a
    parent directory swapped for a symlink after the path was placed. With ``expected``
    the descriptor must be at that very path.
    """
    if path is None:
        return "the system could not say where the opened file is"
    refusal = under_roots(path, context)
    if refusal is not None:
        return refusal
    if expected is not None and path != expected:
        return "the file is no longer at the path it was shown at"
    return None


@contextmanager
def _opened(
    path: str, context: LinkContext, ports: Ports, expected: str | None = None
) -> Iterator[_Open | Refused]:
    """
    ``path`` opened once and checked on the descriptor: a regular file, not deleted, at
    a path under a root. A ``Refused`` instead when any of that fails. The descriptor is
    closed on exit.
    """
    try:
        fd = ports.open_fd(path)
    except OSError as error:
        yield Refused(_why_open(error))
        return
    try:
        yield _inspect(fd, context, ports, expected)
    finally:
        try:
            ports.close(fd)
        except OSError:
            pass


def _inspect(fd: int, context: LinkContext, ports: Ports, expected: str | None) -> _Open | Refused:
    try:
        st = ports.fstat(fd)
    except OSError as error:
        return Refused(
            f"the file could not be examined: {_one_line(os.strerror(error.errno or 0))}"
        )
    if not stat.S_ISREG(st.st_mode):
        return Refused(f"the path is {_not_a_file(st.st_mode)}, not a regular file")
    if st.st_nlink == 0:
        return Refused("the file was deleted")
    where = ports.fd_path(fd)
    refusal = _fd_path_refusal(where, context, expected)
    if refusal is not None or where is None:
        return Refused(refusal or "the system could not say where the opened file is")
    return _Open(fd=fd, path=where, stat=st)


def _size(count: int) -> str:
    mib = 1024 * 1024
    return f"{count // mib} MiB" if count >= mib else f"{count} bytes"


def _read(ports: Ports, fd: int, limit: int) -> bytes | Refused:
    """
    At most ``limit`` bytes from ``fd``, however large the file says it is or grows to be.
    """
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        try:
            chunk = ports.read(fd, min(_CHUNK, limit - total))
        except OSError as error:
            return Refused(
                f"the file could not be read: {_one_line(os.strerror(error.errno or 0))}"
            )
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)[:limit]


# ---------------------------------------------------------------------------
# The copier
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Copy:
    path: str
    identity: Identity


class _Copier:
    """
    Private copies in one directory that is ``0700``, ours and not a symlink, checked
    each time it is used. A copy is written to a temporary name and renamed into place
    through the directory's descriptor, ``0600``, with no execute bit.
    """

    def __init__(self, ports: Ports) -> None:
        self._ports = ports
        self._lock = threading.Lock()
        self._made: set[str] = set()

    def _directory(self) -> tuple[int, str] | Refused:
        """
        The directory opened by descriptor and its path, or why it is not ours.
        """
        path = self._ports.copy_dir()
        created = False
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            try:
                os.mkdir(path, 0o700)
                created = True
            except FileExistsError:
                pass
            fd = os.open(path, _DIR_FLAGS)
        except OSError as error:
            if error.errno == errno.ELOOP or error.errno == errno.ENOTDIR:
                return Refused("the folder for copies is a symbolic link or not a folder")
            return Refused(f"the folder for copies is not usable: {_one_line(str(error))}")
        try:
            if created:
                os.fchmod(fd, 0o700)
            st = os.fstat(fd)
            where = self._ports.fd_path(fd)
            path = os.path.normpath(path)
            if where != path:
                refusal = (
                    "the folder for copies is not at its own path: a parent is a symbolic link"
                )
            elif st.st_uid != self._ports.euid():
                refusal = "the folder for copies is not owned by this user"
            elif stat.S_IMODE(st.st_mode) != 0o700:
                refusal = "the folder for copies is not private (0700)"
            else:
                return fd, path
            os.close(fd)
            return Refused(refusal)
        except OSError as error:
            os.close(fd)
            return Refused(f"the folder for copies is not usable: {_one_line(str(error))}")

    def write(self, name: str, data: bytes) -> _Copy | Refused:
        opened = self._directory()
        if isinstance(opened, Refused):
            return opened
        dfd, directory = opened
        temporary = f".{ids.scratch()}.tmp"
        try:
            self._sweep(dfd)
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=dfd,
            )
            renamed = False
            try:
                os.fchmod(fd, 0o600)
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
                os.replace(temporary, name, src_dir_fd=dfd, dst_dir_fd=dfd)
                renamed = True
                # The identity is of the file this descriptor holds, and not of whatever
                # the name is now: a writer that swapped the name in between is seen at
                # LAUNCH, because the name no longer holds this inode.
                st = os.fstat(fd)
            except BaseException:
                try:
                    os.unlink(name if renamed else temporary, dir_fd=dfd)
                except OSError:
                    pass
                raise
            finally:
                os.close(fd)
        except OSError as error:
            return Refused(f"the copy could not be written: {_one_line(str(error))}")
        finally:
            os.close(dfd)
        with self._lock:
            self._made.add(name)
        return _Copy(path=os.path.join(directory, name), identity=identity_of(st))

    def verify(self, path: str, identity: Identity) -> str | None:
        """
        Why the copy at ``path`` is not the one PREPARE wrote, or None.
        """
        opened = self._directory()
        if isinstance(opened, Refused):
            return opened.reason
        dfd, directory = opened
        try:
            if os.path.dirname(path) != directory:
                return "the copy is not in the folder for copies"
            st = os.stat(os.path.basename(path), dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            return "the copy is gone"
        except OSError as error:
            return f"the copy could not be examined: {_one_line(str(error))}"
        finally:
            os.close(dfd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != self._ports.euid():
            return "the copy is not a regular file of this user"
        if stat.S_IMODE(st.st_mode) != 0o600:
            return "the copy is not 0600"
        changed = _changed(identity, identity_of(st))
        if changed:
            return "the copy changed since it was made: " + ", ".join(changed)
        return None

    def discard(self, path: str) -> None:
        """
        Remove a copy that was made and not offered.
        """
        opened = self._directory()
        if isinstance(opened, Refused):
            return
        dfd, _ = opened
        try:
            os.unlink(os.path.basename(path), dir_fd=dfd)
        except OSError:
            pass
        finally:
            os.close(dfd)

    def _sweep(self, dfd: int) -> None:
        """
        Remove what this module wrote and is a day old. Nothing else is touched.
        """
        cutoff = self._ports.wall() - COPY_MAX_AGE
        try:
            names = os.listdir(dfd)
        except OSError:
            return
        for name in names:
            if not (_COPY_FILE.fullmatch(name) or _COPY_TEMP.fullmatch(name)):
                continue
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                if stat.S_ISREG(st.st_mode) and st.st_mtime < cutoff:
                    os.unlink(name, dir_fd=dfd)
            except OSError:
                continue

    def remove_made(self) -> None:
        """
        Remove every copy this run made, and any that is a day old.
        """
        opened = self._directory()
        if isinstance(opened, Refused):
            return
        dfd, _ = opened
        try:
            with self._lock:
                names, self._made = self._made, set()
            for name in names:
                try:
                    os.unlink(name, dir_fd=dfd)
                except OSError:
                    continue
            self._sweep(dfd)
        except OSError:
            pass
        finally:
            os.close(dfd)


# ---------------------------------------------------------------------------
# PREPARE and LAUNCH
# ---------------------------------------------------------------------------


def _prepare(
    destination: str, context: LinkContext, ports: Ports, copier: _Copier
) -> Prepared | Refused:
    ref = parse(destination)
    if ref is None:
        return Refused("the destination does not name a local file")
    if isinstance(ref, Refused):
        return ref
    placed = place(ref, context, ports.realpath)
    if isinstance(placed, Refused):
        return placed
    with _opened(placed.resolved, context, ports) as opened:
        if isinstance(opened, Refused):
            return opened
        head = _read(ports, opened.fd, ports.head_size)
        if isinstance(head, Refused):
            return head
        kind = classify(opened.path, head)
        # The route is not known until ``decide``; a page's refresh and ESC are asked of
        # every byte of a copy in ``_stage``, and are not asked of an original.
        refusal = handoff_refusal(kind, head, opened.stat.st_mode, page_policy=False)
        if refusal is not None:
            return Refused(refusal)
        root = containing_root(opened.path, context) or placed.root
        action: Action = decide(Placed(ref, opened.path, root), kind, context)
        if isinstance(action, Refused):
            return action
        return _stage(destination, context, ports, copier, opened, head, kind, action)


def _stage(
    destination: str,
    context: LinkContext,
    ports: Ports,
    copier: _Copier,
    opened: _Open,
    head: bytes,
    kind: Kind,
    action: Handoff,
) -> Prepared | Refused:
    """
    Make what is to be launched (a copy, from the descriptor's bytes, or nothing for an
    original), then ask the system what type it is and what opens it.
    """
    launch_path = opened.path
    identity = opened.identity
    copied: _Copy | None = None
    if action.mode is Mode.COPY:
        rest = _read(ports, opened.fd, max(ports.copy_cap + 1 - len(head), 0))
        if isinstance(rest, Refused):
            return rest
        data = head + rest
        if len(data) > ports.copy_cap:
            return Refused(f"the file is larger than {_size(ports.copy_cap)}")
        if action.scripts_blocked:
            # PREPARE and LAUNCH pass ``page_policy=False``, so this is the copy's one
            # page check, over every byte it is made of: a redirect or an ESC anywhere
            # is found here.
            refusal = page_refusal(data)
            if refusal is not None:
                return Refused(refusal)
            data = with_csp(data)
        name = copy_name(kind, data)
        if name is None:
            return Refused(f"the file looks like {kind.value}, which is not copied")
        written = copier.write(name, data)
        if isinstance(written, Refused):
            return written
        copied = written
        launch_path, identity = written.path, written.identity
    result = _typed(destination, context, ports, opened, kind, action, launch_path, identity)
    if isinstance(result, Refused) and copied is not None:
        copier.discard(copied.path)
    return result


def _typed(
    destination: str,
    context: LinkContext,
    ports: Ports,
    opened: _Open,
    kind: Kind,
    action: Handoff,
    launch_path: str,
    identity: Identity,
) -> Prepared | Refused:
    refusal = launch_path_refusal(launch_path)
    if refusal is not None:
        return Refused(refusal)
    mime = ports.xdg_mime(launch_path)
    refusal = mime_refusal(kind, mime)
    if refusal is not None:
        return Refused(refusal)
    said = mime.split(";", 1)[0].strip().lower()
    handler = _one_line(ports.xdg_default(said))
    if not handler:
        return Refused(
            f"no handler is registered for {shown(said)}; xdg-open would fall back to a"
            " program it cannot name"
        )
    return Prepared(
        written=destination,
        resolved=opened.path,
        kind=kind,
        size=opened.stat.st_size,
        mime=said,
        handler=handler,
        mode=action.mode,
        launch_path=launch_path,
        identity=identity,
        scripts_blocked=action.scripts_blocked,
        unattended=action.unattended,
        context=context,
        in_region=action.in_region,
    )


def _original_refusal(prepared: Prepared, ports: Ports) -> str | None:
    """
    Why the original is no longer the file the operator was shown, or None. The file is
    opened again and everything PREPARE asked is asked of it as it is now.
    """
    context = prepared.context
    with _opened(prepared.resolved, context, ports, expected=prepared.resolved) as opened:
        if isinstance(opened, Refused):
            return opened.reason
        changed = _changed(prepared.identity, opened.identity)
        if changed:
            return "the file changed since it was shown: " + ", ".join(changed)
        head = _read(ports, opened.fd, ports.head_size)
        if isinstance(head, Refused):
            return head.reason
        kind = classify(opened.path, head)
        if kind is not prepared.kind:
            return f"the file now looks like {kind.value}"
        refusal = handoff_refusal(kind, head, opened.stat.st_mode, page_policy=False)
        if refusal is not None:
            return refusal
        refusal = mime_refusal(kind, ports.xdg_mime(opened.path))
        if refusal is not None:
            return refusal
        root = containing_root(opened.path, context) or ""
        ref = parse(prepared.written)
        if ref is None or isinstance(ref, Refused):
            return "the destination no longer names a local file"
        action = decide(Placed(ref, opened.path, root), kind, context)
        if isinstance(action, Refused):
            return action.reason
        if action.mode is not Mode.ORIGINAL:
            return "the file is now handed over as a copy"
        refusal = launch_path_refusal(opened.path)
        if refusal is not None:
            return refusal
    return _unchanged_since_asked(prepared, ports)


def _unchanged_since_asked(prepared: Prepared, ports: Ports) -> str | None:
    """
    Why the file is not the one shown, asked once more, or None. ``xdg-mime`` takes tens
    of milliseconds, and a file swapped while it ran passed every check before it: the
    path is opened again, since the descriptor of the first open keeps the old file
    whatever the name is now.
    """
    with _opened(prepared.resolved, prepared.context, ports, expected=prepared.resolved) as opened:
        if isinstance(opened, Refused):
            return opened.reason
        changed = _changed(prepared.identity, opened.identity)
        if changed:
            return "the file changed while the system was asked about it: " + ", ".join(changed)
    return None


def _launch(prepared: Prepared, ports: Ports, copier: _Copier) -> Launched | Refused:
    if prepared.mode is Mode.ORIGINAL:
        reason = _original_refusal(prepared, ports)
    else:
        reason = copier.verify(prepared.launch_path, prepared.identity)
    if reason is None:
        reason = launch_path_refusal(prepared.launch_path)
    if reason is not None:
        LOG.warn("localfile", f"not opened {prepared.launch_path!r}: {reason}")
        return Refused(reason)
    argv = links.opener_argv(prepared.launch_path, ports.platform)
    if argv is None:
        return Refused(f"no link opener is known on {ports.platform}")
    try:
        ports.launch(argv)
    except FileNotFoundError:
        return Refused(f"{argv[0]} was not found")
    except Exception as exc:  # noqa: BLE001 -- settle must be total
        return Refused(_failure("the file could not be opened", exc))
    LOG.info("localfile", f"opened {prepared.launch_path!r}")
    return Launched(prepared.launch_path)


def _failure(what: str, exc: BaseException) -> str:
    try:
        said = str(exc)
    except Exception:  # noqa: BLE001 -- an exception whose text cannot be made
        said = ""
    return _one_line(f"{what}: {type(exc).__name__}: {said}")


# ---------------------------------------------------------------------------
# What is known without asking the disk
# ---------------------------------------------------------------------------


class FactState(enum.Enum):
    EXISTS = "a file"
    MISSING = "not there"
    NOT_A_FILE = "not a regular file"
    REFUSED = "not opened"


@dataclass(frozen=True, slots=True)
class Fact:
    """
    What the worker found out about one destination: whether it names a regular file,
    where, and under which root, or why it will not be opened. ``checked_at`` is on
    ``Ports.now``'s clock.
    """

    state: FactState
    resolved: str
    root: str
    reason: str
    checked_at: float

    @property
    def positive(self) -> bool:
        return self.state is FactState.EXISTS


FactKey = tuple[LinkContext, str]


class _Facts:
    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._entries: OrderedDict[FactKey, Fact] = OrderedDict()
        self._version = 0

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def get(self, key: FactKey) -> Fact | None:
        """
        The held answer, or None. Moves nothing: the frame asks every frame for what it
        draws, and an order made by looking would hold what is drawn and push out what
        is not, for another view to ask again.
        """
        with self._lock:
            fact = self._entries.get(key)
            if fact is None:
                return None
            if not fact.positive and self._now() - fact.checked_at >= NEGATIVE_TTL:
                del self._entries[key]
                return None
            return fact

    def put(self, key: FactKey, fact: Fact) -> None:
        """
        Hold ``fact``. The version moves when a view that read with another answer, or
        with none, would show something else: a changed answer, or a first one that says
        a file is there or is not. A first answer that says only that it will not be
        opened, or is not a file, shows what no answer showed. Pushing one out to make
        room moves nothing.
        """
        with self._lock:
            before = self._entries.get(key)
            if before is None:
                seen = fact.state in (FactState.EXISTS, FactState.MISSING)
            else:
                seen = (before.state, before.resolved) != (fact.state, fact.resolved)
            if seen:
                self._version += 1
            self._entries[key] = fact
            self._entries.move_to_end(key)
            while len(self._entries) > FACTS_MAX:
                self._entries.popitem(last=False)

    def drop(self, key: FactKey) -> None:
        with self._lock:
            if self._entries.pop(key, None) is not None:
                self._version += 1


def _look(destination: str, context: LinkContext, ports: Ports) -> Fact:
    """
    What is true of ``destination`` for ``context``, from the disk. No content is read.
    """
    now = ports.now()

    def fact(state: FactState, resolved: str = "", root: str = "", reason: str = "") -> Fact:
        return Fact(state, resolved, root, reason, now)

    ref = parse(destination)
    if ref is None:
        return fact(FactState.REFUSED, reason="the destination does not name a local file")
    if isinstance(ref, Refused):
        return fact(FactState.REFUSED, reason=ref.reason)
    placed = place(ref, context, ports.realpath)
    if isinstance(placed, Refused):
        return fact(FactState.REFUSED, reason=placed.reason)
    try:
        st = ports.stat_path(placed.resolved)
    except (FileNotFoundError, NotADirectoryError):
        return fact(FactState.MISSING, placed.resolved, placed.root)
    except OSError as error:
        reason = f"the file could not be examined: {_one_line(os.strerror(error.errno or 0))}"
        return fact(FactState.REFUSED, placed.resolved, placed.root, reason)
    if not stat.S_ISREG(st.st_mode):
        return fact(FactState.NOT_A_FILE, placed.resolved, placed.root, _not_a_file(st.st_mode))
    return fact(FactState.EXISTS, placed.resolved, placed.root)


# ---------------------------------------------------------------------------
# Where a session's links may reach
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Places:
    """
    The directories of pptmstr's own that links may reach, and the credential paths
    they never may, as text and with no filesystem call. ``denied`` is every
    credential path the sandbox denies a session, ``~`` expanded.
    """

    home: str
    worktrees: str
    briefs: str
    denied: tuple[str, ...]


def default_places() -> Places:
    """
    This process's: the home directory, the directory pptmstr makes worktrees under
    (``<home>/.pptmstr/worktrees``), the briefs directory (``brief.default_root``) and
    the sandbox's credential paths. Reads the environment and nothing on disk.
    """
    home = os.path.expanduser("~")
    secrets = (*DENIED_CREDENTIAL_FILES, denied_records(), denied_channels())
    return Places(
        home=home,
        worktrees=os.path.join(home, ".pptmstr", "worktrees"),
        briefs=str(brief.default_root()),
        denied=tuple(os.path.expanduser(each) for each in secrets),
    )


@dataclass(frozen=True, slots=True)
class LinkInputs:
    """
    What a session's context is made from, as text read off the snapshot with no
    filesystem call, so the frame can build one every frame and compare it. ``base``
    is the writing session's directory; ``unattended`` says nobody watched it;
    ``fleet`` is every session's directory, ``autonomous`` those of the AUTONOMOUS
    ones, and ``extra`` is ``Settings.extra_link_roots``. Each is as the record holds
    it, not resolved: ``roots_for`` does that.
    """

    base: str | None
    unattended: bool
    fleet: tuple[str, ...]
    autonomous: tuple[str, ...]
    extra: tuple[str, ...]


def _directory(record: AgentRecord) -> str | None:
    return record.session_base or record.cwd or None


@dataclass(frozen=True, slots=True)
class Rungs:
    """
    The sessions that have run with nobody watching in this window, by session id, as
    the app has seen them: ``unattended`` ran under AUTONOMOUS or under no rung anyone
    knew (a recalled session's), ``autonomous`` under AUTONOMOUS. A session's words and
    files are made under the rung it runs at the time, and a record carries only the
    rung it has now, so what a link is trusted for is what the least-watched rung it
    has run under allows: the brake (a restart under STRICT) does not make what an
    autonomous session wrote any more trustworthy than it was. Kept by the app, one fact
    per session id, and never forgotten while the process runs.

    Not known: a session that ran AUTONOMOUS in an earlier process and is recalled with a
    session file that says STRICT. Its file does not say what it ran under before.
    """

    unattended: frozenset[str] = frozenset()
    autonomous: frozenset[str] = frozenset()

    def after(self, fleet: Snapshot) -> Rungs:
        """
        These, and every session ``fleet`` shows running unattended now. The same object
        when nothing is added.
        """
        unattended, autonomous = set(self.unattended), set(self.autonomous)
        for record in fleet.nodes.values():
            granted = record.granted_policy
            if granted is None or granted is Policy.AUTONOMOUS:
                unattended.add(record.node_id[0])
            if granted is Policy.AUTONOMOUS:
                autonomous.add(record.node_id[0])
        if len(unattended) == len(self.unattended) and len(autonomous) == len(self.autonomous):
            return self
        return Rungs(frozenset(unattended), frozenset(autonomous))

    def having_run_autonomous(self, session_id: str) -> Rungs:
        """
        These with ``session_id`` added: called as a session is taken off AUTONOMOUS, so
        that no frame has to have drawn it there first.
        """
        if session_id in self.autonomous:
            return self
        return Rungs(self.unattended | {session_id}, self.autonomous | {session_id})


def inputs_for(
    record: AgentRecord, fleet: Snapshot, settings: Settings, seen: Rungs = Rungs()
) -> LinkInputs:
    """
    The inputs for a link in ``record``'s words. A session counts as unattended if it
    runs AUTONOMOUS now or has run so in this window (``seen``), and a recalled one with
    no recorded rung is unattended too: nothing says it was watched. The directories of
    the sessions that run or have run AUTONOMOUS are the unattended regions.
    """
    nodes = tuple(fleet.nodes.values())
    return LinkInputs(
        base=_directory(record),
        unattended=(
            record.granted_policy in (None, Policy.AUTONOMOUS)
            or record.node_id[0] in seen.unattended
        ),
        fleet=tuple(dict.fromkeys(each for r in nodes if (each := _directory(r)))),
        autonomous=tuple(
            dict.fromkeys(
                each
                for r in nodes
                if (r.granted_policy is Policy.AUTONOMOUS or r.node_id[0] in seen.autonomous)
                and (each := _directory(r))
            )
        ),
        extra=settings.extra_link_roots,
    )


@dataclass(frozen=True, slots=True)
class Roots:
    """
    ``roots`` are where an attended session's links may open files; ``unattended_roots``
    where an unattended one's may (the same, unless ``localfiles.UNATTENDED_ROOTS_NARROWER``
    is on); ``unattended_regions`` the directories an autonomous session can write. All
    resolved, and none of them too wide.
    """

    roots: tuple[str, ...]
    unattended_roots: tuple[str, ...]
    unattended_regions: tuple[str, ...]


def _too_wide(resolved: str, home: str) -> bool:
    """
    Whether a directory is ``/``, the home directory or an ancestor of it, compared as
    path components: a root that wide is every file the operator has.
    """
    return resolved == "/" or PurePosixPath(home).is_relative_to(PurePosixPath(resolved))


def _admitted(
    path: str, what: str, home: str, places: Places, realpath: Realpath, *, warn: bool
) -> str | None:
    """
    ``path`` resolved if it may be a root, else None. A path that is not absolute, that
    cannot be placed, or that is too wide is not, and is logged: ``warn`` for what the
    operator wrote (``extra_link_roots``), a line at info for a session's directory.
    """
    if path == "~" or path.startswith("~/"):
        path = places.home + path[1:]
    resolved = realpath(path, None) if path.startswith("/") and "\x00" not in path else None
    log = LOG.warn if warn else LOG.info
    if resolved is None:
        log(
            "link", f"{what} {path[:200]!r} is not a root: it is not a directory that can be placed"
        )
        return None
    if _too_wide(resolved, home):
        log(
            "link",
            f"{what} {path[:200]!r} is not a root: it is the home folder, or above it,"
            " and links under it could reach any file",
        )
        return None
    return resolved


def _roots(inputs: LinkInputs, places: Places, realpath: Realpath) -> Roots:
    home = realpath(places.home, None) or places.home

    def session(path: str) -> str | None:
        return _admitted(path, "the session folder", home, places, realpath, warn=False)

    def own(path: str) -> str | None:
        return _admitted(path, "the folder of pptmstr's", home, places, realpath, warn=False)

    def extra(path: str) -> str | None:
        return _admitted(path, "extra_link_roots entry", home, places, realpath, warn=True)

    def kept(found: list[str | None]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(each for each in found if each is not None))

    mine = None if inputs.base is None else session(inputs.base)
    briefs = own(places.briefs)
    attended = kept(
        [
            mine,
            *(session(each) for each in inputs.fleet),
            own(places.worktrees),
            briefs,
            *(extra(each) for each in inputs.extra),
        ]
    )
    return Roots(
        roots=attended,
        unattended_roots=(
            kept([mine, briefs]) if localfiles.UNATTENDED_ROOTS_NARROWER else attended
        ),
        unattended_regions=kept([session(each) for each in inputs.autonomous]),
    )


def roots_for(
    record: AgentRecord,
    fleet: Snapshot,
    settings: Settings,
    *,
    places: Places | None = None,
    realpath: Realpath = resolve,
    seen: Rungs = Rungs(),
) -> Roots:
    """
    Where ``record``'s links may open files: the one place the root set is made
    (planning record 3.4, choice 2, option B).

    An attended session's roots are, once each and in this order, its own directory,
    every session's directory in the fleet, pptmstr's worktrees directory, the briefs
    directory and ``Settings.extra_link_roots``. An unattended session's are the same
    (choice 4, decided "Same as attended"); with ``localfiles.UNATTENDED_ROOTS_NARROWER``
    on they are its own directory and the briefs directory. ``unattended_regions`` are the
    directories of the AUTONOMOUS sessions.

    **The guard.** A directory that is ``/``, the home directory or an ancestor of it is
    in none of them, whoever's it is, and an ``extra_link_roots`` entry refused so is
    logged: one session started in the home directory would otherwise make option B
    into option C for the whole fleet. The home is the one ``realpath`` gives, and so is
    each directory, so the guard does not depend on how either is spelled.

    This reads the filesystem (``realpath``): it is the worker's to call, never the
    frame's. The frame holds ``inputs_for`` and asks ``LocalFiles.context``.
    """
    return _roots(inputs_for(record, fleet, settings, seen), places or default_places(), realpath)


def _context_of(inputs: LinkInputs, places: Places, realpath: Realpath) -> LinkContext:
    roots = _roots(inputs, places, realpath)
    return make_context(
        inputs.base,
        roots.roots,
        realpath,
        unattended=inputs.unattended,
        unattended_roots=roots.unattended_roots,
        denied=places.denied,
        unattended_regions=roots.unattended_regions,
        home=places.home,
        guarded=True,
    )


# ---------------------------------------------------------------------------
# What the operator is shown
# ---------------------------------------------------------------------------

_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


def shown(text: str) -> str:
    """
    ``text`` with every character that cannot be seen, or that moves what is around it,
    written as ``\\u{XXXX}``, so what is drawn is what it is. A resolved path is made
    by the file system and not by the writer: a symlink's target can hold a newline, a
    bidirectional override or a lone surrogate that no ImGui text call takes.
    Everything else, accented letters included, is as it is.
    """
    return "".join(
        (
            f"\\u{{{ord(ch):X}}}"
            if (unicodedata.category(ch) in _HIDDEN or (ch != " " and ch.isspace()))
            else ch
        )
        for ch in text
    )


_PAGE_BLOCKED = "scripts blocked in this copy; links in the page can still open other pages"
_REGION = "in a folder an autonomous session can write: the file could be swapped before it opens"
_PAGE_SCRIPTS = "opens the original; its scripts will run in your browser, with your network"


def confirm_lines(prepared: Prepared) -> tuple[tuple[str, str], ...]:
    """
    What the confirm modal says of a click, as (label, text) pairs, drawable as they are:
    the resolved path, the destination as written, what it is, how big, the type the
    system reports, what opens it, whether it is the original or a copy, and what a page
    may do. Nothing here is the writer's text but ``written``, and that is ``shown``.
    """
    lines = [
        ("opens", shown(prepared.resolved)),
        ("written as", shown(prepared.written)),
        ("kind", prepared.kind.value),
        ("size", _size(prepared.size)),
        ("type", shown(prepared.mime) or "unknown"),
        ("opened by", shown(prepared.handler) or "an unknown handler"),
    ]
    if prepared.mode is Mode.ORIGINAL:
        lines.append(("given", f"{prepared.mode.value}: what the program saves is saved to it"))
    else:
        lines.append(("given", f"{prepared.mode.value}: edits go nowhere"))
        lines.append(("copy", shown(prepared.launch_path)))
    if prepared.kind is Kind.HTML:
        lines.append(("page", _PAGE_BLOCKED if prepared.scripts_blocked else _PAGE_SCRIPTS))
    if prepared.in_region:
        lines.append(("where", _REGION))
    if prepared.unattended:
        lines.append(("from", "a session nobody was watching"))
    return tuple(lines)


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _FactJob:
    destination: str
    context: LinkContext


@dataclass(frozen=True, slots=True)
class _PrepareJob:
    destination: str
    context: LinkContext


@dataclass(frozen=True, slots=True)
class _LaunchJob:
    prepared: Prepared


@dataclass(frozen=True, slots=True)
class _CleanupJob:
    pass


@dataclass(frozen=True, slots=True)
class _ContextJob:
    inputs: LinkInputs


_Job = _FactJob | _PrepareJob | _LaunchJob | _CleanupJob | _ContextJob

CONTEXTS_MAX = 32


class LocalFiles:
    """
    The frame's handle: ``peek`` and ``request`` for a hover, ``click`` and ``confirm``
    for a click and its confirmation, ``drain`` for what the worker has settled, and
    ``close`` once at exit. None of them touches the disk or starts a process.
    """

    def __init__(self, ports: Ports | None = None, places: Places | None = None) -> None:
        self._ports = Ports() if ports is None else ports
        self._places = default_places() if places is None else places
        self._copier = _Copier(self._ports)
        self._facts = _Facts(self._ports.now)
        # A click's own jobs, and the contexts they are made under.
        self._worker: SerialWorker[int, _Job, Outcome] = SerialWorker(
            "localfiles", self._settle, self._given_up
        )
        # The looks a reply's links ask for, which may be hundreds.
        self._looker: SerialWorker[int, _Job, Outcome] = SerialWorker(
            "localfiles-facts", self._settle, self._given_up
        )
        self._tickets = itertools.count(1)
        self._lock = threading.Lock()
        self._asked: set[FactKey] = set()
        self._swept = 0
        # Contexts made on the worker, by their inputs; None is one that could not be
        # made, kept so that it is not asked for again every frame.
        self._contexts: OrderedDict[LinkInputs, LinkContext | None] = OrderedDict()
        self._building: set[LinkInputs] = set()

    # -- the frame's side ---------------------------------------------------

    @property
    def version(self) -> int:
        """
        Changes when a held answer changes: a view that read with another reads again.
        """
        return self._facts.version

    def peek(self, destination: str, context: LinkContext) -> Fact | None:
        """
        What is known of ``destination`` now, or None. Reads memory and nothing else.
        """
        return self._facts.get((context, destination))

    def context(self, inputs: LinkInputs) -> LinkContext | None:
        """
        The context for ``inputs``, or None while the worker is making it (or could not).
        Its paths are resolved on the disk, which is the worker's work: the first asking
        queues it and answers None, and a later frame has the answer. The same inputs are
        the same context, so what ``peek`` holds for it is kept across frames.
        """
        with self._lock:
            if inputs in self._contexts:
                self._contexts.move_to_end(inputs)
                return self._contexts[inputs]
            if inputs in self._building:
                return None
            self._building.add(inputs)
        self._worker.submit(next(self._tickets), _ContextJob(inputs))
        return None

    def hover(self, destination: str, context: LinkContext) -> str | None:
        """
        What the tooltip says under a link in a view that has ``context``, or None when
        ``destination`` does not name a local file (``links.followable`` speaks then).
        "checking..." until the worker has looked, then the path as written and as it
        resolves, or why it will not be opened. Memory and a queue, never the disk.
        """
        ref = parse(destination)
        if ref is None:
            return None
        if isinstance(ref, Refused):
            return f"not opened: {ref.reason}"
        fact = self.peek(destination, context)
        if fact is None:
            self.request(destination, context)
            return "checking\u2026"
        where = shown(fact.resolved)
        match fact.state:
            case FactState.EXISTS:
                return f"{shown(destination)} -> {where}"
            case FactState.MISSING:
                return f"not opened: there is no file at {where}"
            case FactState.NOT_A_FILE:
                return f"not opened: {where} is {fact.reason}"
            case FactState.REFUSED:
                return f"not opened: {shown(fact.reason)}"

    def new_sweep(self) -> None:
        """
        Start counting a new pass over the views' links: ``request`` asks for at most
        ``SWEEP_LIMIT`` per pass, and what is left over is asked for on the next. The
        app calls it once a frame, so the bound is per frame whatever number of views
        read in it.
        """
        with self._lock:
            self._swept = 0

    def request(self, destination: str, context: LinkContext) -> bool:
        """
        Ask the worker to find out about ``destination``, unless it is known, already
        asked, or the sweep is full. True when a job was queued.
        """
        key = (context, destination)
        with self._lock:
            if key in self._asked or self._facts.get(key) is not None:
                return False
            if self._swept >= SWEEP_LIMIT:
                return False
            self._swept += 1
            self._asked.add(key)
        self._looker.submit(next(self._tickets), _FactJob(destination, context))
        return True

    def click(self, destination: str, context: LinkContext) -> int:
        """
        Queue PREPARE for a click and return its ticket. Exactly one job.
        """
        ticket = next(self._tickets)
        self._worker.submit(ticket, _PrepareJob(destination, context))
        return ticket

    def confirm(self, prepared: Prepared) -> int:
        """
        Queue LAUNCH for a confirmed ``Prepared`` and return its ticket. Exactly one job.
        """
        ticket = next(self._tickets)
        self._worker.submit(ticket, _LaunchJob(prepared))
        return ticket

    def drain(self) -> tuple[Outcome, ...]:
        """
        What the worker has settled since the last call, oldest first. Never waits.
        """
        return self._worker.drain() + self._looker.drain()

    def close(self, timeout: float = CLOSE_TIMEOUT) -> tuple[Outcome, ...]:
        """
        Remove this run's copies on the worker, stop taking jobs, and return what is left.
        """
        self._worker.submit(next(self._tickets), _CleanupJob())
        settled = self._worker.close(timeout)
        # What is still being looked at is given up and not waited for: nothing in it
        # is owed to anyone, and a look held by a dead mount must not hold the exit.
        return settled + self._looker.close(0.0)

    # -- the worker's side --------------------------------------------------

    def _settle(self, ticket: int, job: _Job) -> tuple[Outcome, ...]:
        """
        One job's reports. Total: whatever a job raises is a refusal of that job.
        """
        try:
            return self._run(ticket, job)
        except Exception as exc:  # noqa: BLE001 -- an exception here would end the worker
            return self._failed(ticket, job, _failure("the check failed", exc))

    def _run(self, ticket: int, job: _Job) -> tuple[Outcome, ...]:
        ports = self._ports
        match job:
            case _FactJob():
                key = (job.context, job.destination)
                try:
                    self._facts.put(key, _look(job.destination, job.context, ports))
                finally:
                    self._forget(key)
                return ()
            case _PrepareJob():
                prepared = _prepare(job.destination, job.context, ports, self._copier)
                if isinstance(prepared, Refused):
                    self._facts.drop((job.context, job.destination))
                return (PrepareDone(ticket, job.destination, prepared),)
            case _LaunchJob():
                launched = _launch(job.prepared, ports, self._copier)
                if isinstance(launched, Refused):
                    self._facts.drop((job.prepared.context, job.prepared.written))
                return (LaunchDone(ticket, launched),)
            case _CleanupJob():
                self._copier.remove_made()
                return ()
            case _ContextJob():
                made = _context_of(job.inputs, self._places, ports.realpath)
                self._keep(job.inputs, made)
                return ()

    def _keep(self, inputs: LinkInputs, made: LinkContext | None) -> None:
        with self._lock:
            self._building.discard(inputs)
            self._contexts[inputs] = made
            self._contexts.move_to_end(inputs)
            while len(self._contexts) > CONTEXTS_MAX:
                self._contexts.popitem(last=False)

    def _forget(self, key: FactKey) -> None:
        with self._lock:
            self._asked.discard(key)

    def _failed(self, ticket: int, job: _Job, reason: str) -> tuple[Outcome, ...]:
        match job:
            case _FactJob():
                self._forget((job.context, job.destination))
                return ()
            case _PrepareJob():
                return (PrepareDone(ticket, job.destination, Refused(reason)),)
            case _LaunchJob():
                return (LaunchDone(ticket, Refused(reason)),)
            case _CleanupJob():
                return ()
            case _ContextJob():
                self._keep(job.inputs, None)
                return ()

    def _given_up(self, ticket: int, job: _Job, reason: str) -> Outcome:
        match job:
            case _FactJob():
                self._forget((job.context, job.destination))
                return Gone(ticket)
            case _PrepareJob():
                return PrepareDone(ticket, job.destination, Refused(reason))
            case _LaunchJob():
                return LaunchDone(ticket, Refused(reason))
            case _CleanupJob() | _ContextJob():
                return Gone(ticket)
