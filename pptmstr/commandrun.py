"""
Running a break-glass command: the operator's login shell, given exactly the
string that was approved, bounded, killable, and never waited on by a frame.
Or a granted one: the grant's program, given exactly its argument vector,
under the same bounds.

**What runs.** ``[run.shell, "-l", "-c", run.text]``, as an argument list. There
is no ``shell=True`` and no quoting layer, so the argument after ``-c`` is
``run.text`` as the operator approved it, encoded as the file system encoding
(UTF-8 here). Standard input is ``/dev/null``; standard output and error are one
pipe; the shell leads a new session, and so a new process group; the directory is
``run.cwd``; the environment is ``environment()`` of pptmstr's own, for that
directory and that command: one variable in it, ``COMMAND_TAG``, is set to a
value made for this run.

**What runs for a granted run** (``Run.approval`` is ``Granted``) is
``Granted.argv`` itself, as the argument list: the resolved program first, then
each argument of the template, with each hole's value as exactly one argument
(``grant.Grant.argv``). No shell reads any of it, so no value is split,
expanded or run. The directory is one made empty for this run alone, under
the session's records (``granted_cwd``), which the sandbox denies writing
(``gate.sandbox.denied_record_writes``): there is no repository there whose
configuration names a program to run. The environment is ``environment()``
of pptmstr's own with the template's own entries (``grant.Template.env``,
typed by the operator) laid over it before anything is taken out, and nothing
the asker gave. No login shell runs, so no profile does. A program that looks
another up on ``PATH`` finds it in pptmstr's own ``PATH`` less what
``environment()`` takes out, which for a granted run is also every entry
inside a directory the session can write (``SessionWritable``); a runner that
cannot say what those are starts no granted run. Everything after
``Popen`` -- the session it leads, the log, the wind-down, the end -- is
the same as for the operator's run.

**The order of things, for one command.** ``Runner.start`` reserves the
session's one slot and returns; everything else is on two threads of the
command's own. The *worker* waits, keeps the clock and kills. The *reader* moves
the pipe into the log. They are two so that a log that cannot be written -- the
one thing here that can block without a bound -- holds up neither the timeout
nor a stop.

1. ``commandfile.write_run``. Nothing is started before this returns
   ``Written``, which is after the record is flushed to the device and linked
   under its name. An ``Unwritten`` run ends as ``NotStarted`` and starts nothing.
2. ``commandfile.open_log``, then ``Popen``. Either failing is ``NotStarted``.
   Whether the command has been stopped or given up is asked before the log
   is made and again as the last thing before ``Popen``; asked for by then, no
   process is started. An ``abandon`` that arrives while ``Popen`` is at work
   is acted on the moment it returns: the process existed, and is killed.
3. ``commandfile.write_started``: the pid, which is the session's number and
   the group's, what tells this process from a later one with its pid, and
   a digest of the tag everything it starts carries. A
   pptmstr that dies after this leaves a record the process can be found from
   (``survivor``). A record that could not be written is ``Ended.started``.
4. Output is read as it comes. The first ``max_log_bytes`` go to ``output.log``;
   the rest is counted and dropped, and the last ``tail_bytes`` of everything
   are kept in memory and written to ``output.tail`` when the log was cut.
   The tag's value is taken out of all of it first (``_Withheld``).
5. The shell exits, or ``Run.timeout_s`` passes, or ``stop`` or ``close`` asks.
6. **The session is ended, whichever of those it was.** Every process group
   that has a live process of the shell's session is sent ``SIGTERM`` and
   given ``grace_s``, all of it, to go; then ``SIGKILL``, again at every look
   until the session is empty. The grace is cut short only by the whole
   session being gone, never by the shell being gone: a shell with no trap
   dies of ``SIGTERM`` at once, and what it started -- the ``make`` of
   ``cd x && make`` -- is what needed the time. After a shell that exited by
   itself this is what makes "ended" mean that nothing the command started
   in its session is left; how many processes it took is ``End.leftover``.
7. The pipe is read for at most ``drain_s`` more and closed. A process that
   left the session and holds the pipe is not waited for.
8. What carries the command's tag outside the session is looked for, once,
   and is ``End.escaped``; what could not be read for it there and is tied
   to the command is ``End.unreadable``. Nothing is sent to either.
9. ``commandfile.write_end``, and then the callback, **on the worker thread**.

**Exactly one end for each command handed over.** Every path out of the worker
goes through one place that writes the end and calls the callback, a failure of
the runner itself included: before a process exists that is ``NotStarted``, and
after, ``EndUnknown`` with the session killed. A command given up
(``abandon``) follows the same line: ``NotStarted`` when no process had been
started, and ``EndUnknown`` when one had. A command id is taken once; the
same id handed over again is ignored, not ended a second time. ``Ended.record``
says whether ``end.json`` was written, and an ``Unwritten`` there is to be shown:
the end happened and the disk does not say so.

**One running command per session.** A second for a session that has one is not
queued: its run is recorded, and it ends as ``NotStarted``. The reducer treats a
second approval as a no-op, so this is the shell being told plainly when that
did not hold.

**Which processes are a command's.** Those whose *session* is the one the shell
leads, found by reading ``/proc``. Not those of its process group: a job of a
shell with job control has a group of its own, and so has whatever coreutils
``timeout`` runs (it calls ``setpgid(0, 0)``), and both stay in the session
(measured: after ``killpg`` on the shell's group, ``timeout 60 sleep 50`` and
its ``sleep`` are alive, with the shell's session and another group). The
shell is not reaped until the last signal has been sent, so its pid, which is
the session's number and its own group's, cannot be given to another process
while this module still signals; that is also why "is it empty" is asked of
``/proc`` and not of ``killpg(pgid, 0)``, which answers for the unreaped shell
(measured: it succeeds on a group that is one zombie).

Where ``/proc`` cannot be read -- there is none, or the read failed -- the
session cannot be counted and only the shell's own group can be signalled:
every wind-down then takes the whole grace, ``End.leftover`` is None, and
``survivor`` answers ``NotLooked``. ``End.unconfirmed`` says that nothing but
the shell was seen to go, and why. A read that failed is a fact about that
command's look, and is said on its end with the error (``uncounted``); a
``/proc`` that is there and cannot be stat'd is such a read, not a host
without one. A host with no ``/proc`` is a fact about every command, and is
said (``HOST_UNCOUNTED``) on the first end of each asker's commands that
meets it -- the asker, not the session: a sub-agent does not read its
sibling's ends -- and on every end that was a kill; a later command of that
asker that exited by itself carries no ``unconfirmed``. Its ``leftover`` is
None all the same,
which is "not counted", so nothing it carries says its processes were seen
to go.

**The tag.** The shell is started with ``COMMAND_TAG`` in its environment, set
to a value made for that run alone (``mint_tag``, 256 bits from the system's
source), and what it starts inherits that. It is the second way a process
is known to be a command's, for the two places the session cannot say: when
the shell is gone and its session's number may be anyone's, and when a
process has left the session with ``setsid``. A process is the command's by
its tag when ``/proc/<pid>/environ`` has an entry of that name whose value
has the SHA-256 that ``started.json`` records (compared in constant time)
**and** the process started in the boot ``started.json`` records, no earlier
than the shell did. The boot is compared once for the whole look (``boot_id``,
which is the same for every process there is); the start time is the
process's own ``starttime`` against the shell's, both in ticks since that
boot, and equal counts, since a child may be forked within the tick its
parent started in.

**The value is a secret, and pptmstr writes it nowhere.** Whoever holds it
can start a process that is taken for the command's. A command's id is not
one: it is the name of a directory a contained session can list. So the
record holds the digest and identification digests what it reads; the value
is in no record, log line, row or reply; the line that says the variable was
already set does not say to what; and the reader takes the value out of the
output on its way to the log and the tail, whole or split across two reads,
putting a mark of the same length in its place so that every count of bytes
stands (``_Withheld``). Three things that does not close:

- **A command that writes its tag in another form.** ``env | base64``, the
  value reversed, a character to a line: none is the value, and all of it
  goes to the log, which its asker reads. What the asker then holds is the
  tag of its *own* command. With it a process of the asker's is taken for
  that command's and for no other: an ``End.escaped`` on it, and at a later
  start a ``Survivor`` that holds the asker's own session.
- **A command approved to read another's.** A command runs as the operator
  outside any sandbox, where ``/proc/<pid>/environ`` of every process of the
  operator's can be read. One that prints another running command's
  environment prints that command's tag, and only its own is taken out of
  its output. That is in the text the operator approves. A contained
  session's own processes cannot do it: they are in a pid namespace of
  their own (measured 2026-10-13, ``/proc`` there lists five processes).
- **A pptmstr that is itself a process of a command.** It has that command's
  value in its own environment, and so has every CLI it starts.
  ``environment`` takes it out of what this pptmstr's commands are given;
  nothing in this module takes it out of what its sessions are given.

**Only what is identified is named, and only what was read is said.** A line
that kills, and a count of "this command's processes", are made only from
processes known by the session of a shell that is there or by the tag. A
process whose environment could not be read is neither the command's nor
not. Which of those are *said* is decided by what ties them to the command,
since on any machine most processes that cannot be read are another user's
daemons and nothing of the command's:

- **The session number of a shell that is gone.** Unread there is counted
  (``Survivor.unread``, ``Unidentified.unread``) and never makes an answer
  ``Gone``.
- **The control group the shell was started in** (``Started.cgroup``). A
  process is in its parent's until something moves it, and ``setsid`` does
  not, nor a change of user, nor ``prctl(PR_SET_DUMPABLE, 0)``; the file
  that names it, ``/proc/<pid>/cgroup``, is read of a process whose
  environment is refused (measured, Linux 6.1, an undumpable process of the
  same user; of another user's it is the documented mode of the file and
  was not run here). So a process that started no earlier than the shell,
  is in that group, and could not be read, is counted: ``End.unreadable``
  at the end of a run, and at a later look ``Unidentified.outside``, which
  is never ``Gone``. ``eval $(ssh-agent)`` leaves exactly this. **It is a
  tie and not an identification**: everything else that cannot be read and
  was started in that group in that time is counted with it -- whatever
  else was started from the terminal pptmstr runs in -- and pptmstr names
  none of it as the command's and gives no line that kills it.
- **Nothing else.** A process that cannot be read and has been moved to
  another control group (``systemd-run``, a new login session), or whose
  command's record holds no group, is tied to the command by nothing that
  can be read. It is not counted, and ``Gone`` says so in its words
  (``NONE_TAGGED``) rather than leaving it to be assumed.

**pptmstr signals nothing by the tag.** Every signal of this module's goes to
the session of an unreaped shell. What the tag finds outside that session is
counted and shown, at the end of a run (``End.escaped``) and at a later
start (``Survivor.escaped``), and ending it is the operator's.

What the tag cannot see:

- **An environment that was emptied.** ``env -i`` and ``sudo``, whose default
  is to reset the environment, start a process without it. Such a process is
  found only while it is in the session of a shell that is there. One whose
  environment is empty altogether is unread, as below, since that is also
  what a process is for an instant while it execs.
- **An environment that cannot be read.** ``environ`` is readable by the
  process's own user: a child that runs as another user (``sudo``, a setuid
  program) and one that has made itself undumpable give ``EACCES``. One
  larger than ``MAX_ENVIRON_BYTES`` is not read to its end. Each is unread,
  not absent.
- **What a process is now.** ``environ`` is the block the process was started
  with. A process may overwrite it in its own memory, and ``setenv`` does not
  change it: a program that removes the variable for its children hides them.
- **Any machine but Linux.** There is no ``/proc/<pid>/environ`` elsewhere,
  and no look is made.

What a contained session can still do to another session's command, knowing
none of its tag: start a process that cannot be read (its own, made
undumpable) in the control group pptmstr and that command share. It is then
counted as unread beside that command -- an ``End.unreadable``, or an
``Unidentified`` where the answer would have been ``Gone`` -- and never as
the command's: no ``Survivor`` comes of it, so no row, no hold on the other
session and no line that kills.

**Gone, and not known, are two answers.** ``survivor`` says ``Gone`` only for
what it saw: another boot; or an empty session, or the shell's pid in other
hands, with no tagged process that could be read and no unread one tied to
it. A ``/proc`` that could not
be read is ``NotLooked``, and processes in the session with the shell gone
and no tag among them are ``Unidentified``, which is not named as the command
and is never paired with a line that kills.

**What is not guaranteed.**

- A process that leaves the session survives all of it: a child that calls
  ``setsid``, or double-forks into its own session, is in no group this
  module signals and outlives the command's end, the timeout, a stop and
  pptmstr. "Nothing left" is always "nothing left in the shell's session",
  and what was seen outside it by its tag is ``End.escaped``. A command that
  is meant to leave something running has to say so that way, in the text
  the operator reads.
- A pptmstr that is killed outright leaves the command running with no timeout
  and writes no end. ``PR_SET_PDEATHSIG`` is not used to prevent it, for three
  reasons. It reaches the shell alone, and a shell killed by a signal leaves
  what it started running, now without the process the record names. It is
  tied to the thread that forked, not to pptmstr. And setting it takes code
  run between ``fork`` and ``exec`` (``preexec_fn``), which ``subprocess``
  documents as unsafe in a process with threads, as this one is. What there is
  instead: the session's number is on disk before anything else is done with
  the process, and ``survivor`` finds it at the next start.
- A command whose shell has died and whose other processes have not, found
  after pptmstr itself died, is known by its tag or not at all: where no
  process that could be read carries it, it is ``Unidentified``, reported
  and not named. So is every such command whose record has no tag.
- ``close`` returns after its bound whether or not every session is dead. What
  it names as unconfirmed has no end yet; its worker is a daemon thread and
  records one only if the process outlives it.
- A session sent ``SIGKILL`` that is still there ``REAP_S`` later is ended
  anyway, with ``End.unconfirmed`` saying so, and named by ``close``.
- A reader that never comes back from a write to the log is left behind with
  the pipe and the log open. The end is recorded without it.
- A shell that is not POSIX is run all the same: the operator's login shell is
  the decision. ``Shell.posix`` is there so the row can say that the breakdown
  it shows is bash's reading and not that shell's.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import hmac
import io
import os
import pwd
import secrets
import select
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from . import commandfile, grant, sessionfile
from .command import (
    COMMAND_TAG,
    MAX_CGROUP_CHARS,
    MAX_REMARK_PIDS,
    MAX_TAIL_CHARS,
    MAX_TAIL_LINES,
    Cancelled,
    CancelledBy,
    Command,
    CommandId,
    End,
    EndUnknown,
    Exited,
    Granted,
    NotStarted,
    Outcome,
    Started,
    Survivor,
    TimedOut,
    ps_line,
)
from .model import NodeId

# Between ``SIGTERM`` and ``SIGKILL``.
KILL_GRACE_S = 2.0

# How long the pipe is read after the shell is gone.
DRAIN_S = 1.0

# How long a shell sent ``SIGKILL`` is waited for before it is ended unreaped.
REAP_S = 5.0

# How often a worker looks at its process, the clock and what it has been asked.
# It is also the most a stop waits before the signal is sent.
TICK_S = 0.05

CLOSE_TIMEOUT = 5.0

SESSION_BUSY = "another command of this session is running"
RUNNER_CLOSED = "pptmstr was shutting down"

_CHUNK = 1 << 16

# The shells whose reading of a command string is the one the row's breakdown
# shows, by the name of the program.
_POSIX_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})


# -- which shell ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shell:
    """
    The program a command is given to. ``source`` is where it was named:
    ``"SHELL"`` or ``"passwd"``. ``posix`` is whether its name is one of the
    shells that read a command string as bash does.
    """

    path: str
    posix: bool
    source: str


@dataclass(frozen=True, slots=True)
class NoShell:
    """
    Nothing names a shell that can be run, and why. Run is then not offered.
    """

    reason: str


def passwd_shell() -> str | None:
    """
    The login shell in this user's password entry, or None when there is none.
    """
    try:
        return pwd.getpwuid(os.getuid()).pw_shell or None
    except KeyError:
        return None


# Under a session's records: the directory each granted run is started in is
# made here, one for each command, by its id.
GRANTED_DIR = "granted"


@dataclass(frozen=True, slots=True)
class SessionWritable:
    """
    Every directory one session can write: ``session_dir``, where it was
    launched, and ``others``, its sandbox's write allowlist. What
    ``grant.resolve`` and ``grant.refuse_workdir`` take, and what a granted run
    takes off its search paths.
    """

    session_dir: str
    others: tuple[str, ...] = ()

    @property
    def directories(self) -> tuple[str, ...]:
        return (self.session_dir, *self.others)


# Why a granted run is not started when the runner cannot say what its session
# writes: without that, nothing bounds where its programs are found.
WRITABLE_UNKNOWN = (
    "the directories this session can write are not known here, so where a granted"
    " run finds its programs cannot be bounded"
)


def granted_cwd(session_id: str, command_id: str, root: Path | None = None) -> Path | None:
    """
    The directory a granted run is started in, ``<session's records>/granted/
    <command id>``, or None for ids that have no directory. Pure: the runner
    makes it, empty, just before the run, and refuses a run whose ``cwd`` is
    not this. Whoever builds a granted ``Run`` gives it this ``cwd``.
    """
    if commandfile.command_dir(session_id, command_id, root) is None:
        return None
    directory = sessionfile.session_dir(session_id, root)
    return None if directory is None else directory / GRANTED_DIR / command_id


def _unusable(path: str) -> str | None:
    """
    Why ``path`` is not a shell that can be run, or None.
    """
    if not os.path.isabs(path):
        return "is not an absolute path"
    if not os.path.isfile(path):
        return "is not a file"
    if not os.access(path, os.X_OK):
        return "is not executable"
    return None


def shell_for(
    environ: Mapping[str, str] | None = None,
    passwd_lookup: Callable[[], str | None] = passwd_shell,
) -> Shell | NoShell:
    """
    The operator's login shell: ``$SHELL`` when that is an absolute path to an
    executable file, else the password entry's on the same terms, else
    ``NoShell`` saying what each of the two was.

    A relative ``$SHELL`` is not looked up on ``PATH``: which program that is
    would depend on the directory and the environment at the moment of the run.
    """
    env = os.environ if environ is None else environ
    tried: list[str] = []
    for source, path in (("SHELL", env.get("SHELL")), ("passwd", passwd_lookup())):
        where = "$SHELL" if source == "SHELL" else "the password entry's shell"
        if not path:
            tried.append(f"{where} is not set")
            continue
        problem = _unusable(path)
        if problem is None:
            return Shell(path=path, posix=os.path.basename(path) in _POSIX_SHELLS, source=source)
        tried.append(f"{where} ({path}) {problem}")
    return NoShell("; ".join(tried))


# -- which environment ------------------------------------------------------------

# A non-interactive bash sources the file ``BASH_ENV`` names before the command,
# and a POSIX shell the one ``ENV`` names. Inherited from wherever pptmstr was
# started, either could name a file the contained session can write.
_SOURCED_BY_A_SHELL = ("BASH_ENV", "ENV")


def _venv_bin(environ: Mapping[str, str]) -> str | None:
    venv = environ.get("VIRTUAL_ENV")
    return os.path.normpath(os.path.join(venv, "bin")) if venv else None


def _is_venv_bin(entry: str, venv_bin: str | None) -> bool:
    return venv_bin is not None and os.path.normpath(entry) == venv_bin


def _is_relative(entry: str) -> bool:
    """
    Whether an entry of a search path is looked up from the current directory:
    an empty one, ``.``, and every other that is not absolute. The directory a
    command runs in is the session's, which the session's agents write.
    """
    return not os.path.isabs(entry)


# The variables that list directories a program is found in ahead of the ones
# the system would use: a command for the shell, a shared object for the
# loader, a module for the three interpreters. An entry of any of them that is
# a directory the session writes is a file of the session's run in place of the
# operator's. ``LD_PRELOAD``, ``ZDOTDIR`` and their like name one thing and not
# a search, are set by nobody but the operator, and are passed as they are.
_SEARCHED = ("PATH", "LD_LIBRARY_PATH", "PYTHONPATH", "NODE_PATH", "PERL5LIB")


def _is_inside(entry: str, base: str) -> bool:
    """
    Whether an absolute entry, with its links followed, is ``base`` or under
    it. ``base`` is the command's directory with its own links followed.
    """
    real = os.path.realpath(entry)
    return real == base or real.startswith(base.rstrip(os.sep) + os.sep)


_Sorted = tuple[list[str], list[str], list[str], list[str], list[str]]


def _sorted_out(
    environ: Mapping[str, str], cwd: str | None, writable: Iterable[str] = ()
) -> dict[str, _Sorted]:
    """
    Each search path that is set, as five lists of its entries in their order:
    kept, not absolute, inside ``cwd``, pptmstr's virtualenv's ``bin`` (``PATH``
    only), and inside one of ``writable`` and not ``cwd``. **Reads the disk**
    when ``cwd`` or ``writable`` is given: every absolute entry, and each of
    those directories, has its links followed.
    """
    venv_bin = _venv_bin(environ)
    base = None if cwd is None else os.path.realpath(cwd)
    bases = tuple(dict.fromkeys(os.path.realpath(w) for w in writable))
    found = {}
    for name in _SEARCHED:
        if name not in environ:
            continue
        kept: list[str] = []
        relative: list[str] = []
        inside: list[str] = []
        venv: list[str] = []
        written: list[str] = []
        for entry in environ[name].split(os.pathsep):
            if _is_relative(entry):
                relative.append(entry)
            elif name == "PATH" and _is_venv_bin(entry, venv_bin):
                venv.append(entry)
            elif base is not None and _is_inside(entry, base):
                inside.append(entry)
            elif any(_is_inside(entry, b) for b in bases):
                written.append(entry)
            else:
                kept.append(entry)
        found[name] = (kept, relative, inside, venv, written)
    return found


def mint_tag() -> str:
    """
    A value for ``COMMAND_TAG``, for one run: 64 hexadecimal digits from the
    system's source of randomness. **Not to be written anywhere**: see the
    module's account of the tag.
    """
    return secrets.token_hex(32)


def tag_digest(value: str | bytes) -> str:
    """
    What a record holds of a tag's value (``Started.tag``): its SHA-256, in
    hexadecimal. A value is 256 random bits, so nothing finds it from this.
    """
    return hashlib.sha256(os.fsencode(value)).hexdigest()


def environment(
    environ: Mapping[str, str] | None = None,
    cwd: str | None = None,
    tag: str | None = None,
    *,
    writable: Iterable[str] = (),
) -> dict[str, str]:
    """
    What a command runs in: pptmstr's environment without the virtualenv pptmstr
    itself was started from, without what would let a file in the session's
    directory run before or instead of the command, and with ``COMMAND_TAG``
    set to ``tag``, the value made for this run (``mint_tag``).

    ``COMMAND_TAG`` is set to ``tag``, whatever it was: a pptmstr that is
    itself a process of a command -- one started from another pptmstr -- has
    that command's value there, and a command that kept it would be found as
    part of the other. With no ``tag`` it is unset for the same reason.

    ``VIRTUAL_ENV`` is dropped and every ``PATH`` entry that is that
    virtualenv's ``bin`` is taken out. A login shell does neither by itself, and
    with them ``python`` and ``pip`` in the operator's command would be
    pptmstr's. ``BASH_ENV`` and ``ENV`` are dropped.

    From each of ``_SEARCHED`` every entry is taken out that is not an absolute
    path, the empty one among them, and every one that is ``cwd`` or inside it
    once its links are followed: ``<cwd>/node_modules/.bin``, a ``bin`` a
    directory hook put there. So is every one inside a directory of
    ``writable``, which for a granted run is every directory the session can
    write (``SessionWritable``): its ``cwd`` is not the session's, and a
    ``bin`` of the session's on pptmstr's own ``PATH`` -- a virtualenv's, one
    direnv put there -- would otherwise supply the program a granted one looks
    up by name. One of them left with no entry is unset. The rest is passed as
    it is, each list in its order.

    ``PATH`` is never left unset or empty: it is then ``os.defpath``. A shell
    reads an empty ``PATH`` as the current directory, and bash given none at
    all searches a default of its own that ends in ``.`` (both measured, bash
    5.2.15: ``x`` runs ``./x`` under ``PATH=`` and under no ``PATH``).

    Pure when ``cwd`` is None and ``writable`` empty, which is the part that
    does not depend on the session; otherwise it **reads the disk** to follow
    links.

    This is the environment the shell *starts* with. A login shell then runs
    the operator's profile, in the session's directory, and what that reads --
    and puts back on ``PATH`` -- is not this function's to bound.
    """
    env = dict(os.environ if environ is None else environ)
    sorted_out = _sorted_out(env, cwd, writable)
    env.pop("VIRTUAL_ENV", None)
    for name in _SOURCED_BY_A_SHELL:
        env.pop(name, None)
    for name, (kept, _relative, _inside, _venv, _written) in sorted_out.items():
        if kept:
            env[name] = os.pathsep.join(kept)
        else:
            del env[name]
    env.setdefault("PATH", os.defpath)
    env.pop(COMMAND_TAG, None)
    if tag is not None:
        env[COMMAND_TAG] = tag
    return env


_TAG_WHY = (
    "everything the command starts inherits it, and it is how pptmstr tells what the"
    " command left running"
)
_TAG_VALUE = "a value made for this run, which pptmstr shows and records nowhere"
TAG_SET = f"{COMMAND_TAG} is set, which you did not set, to {_TAG_VALUE}: {_TAG_WHY}"
# What it was set to is not said: under a pptmstr that is itself a process of
# a command, that is the other command's tag.
TAG_OVERWRITTEN = (
    f"{COMMAND_TAG}, which was already set, is overwritten with {_TAG_VALUE}: {_TAG_WHY}"
)


def _entries(count: int) -> str:
    return "entry" if count == 1 else "entries"


def environment_changes(
    environ: Mapping[str, str] | None = None,
    cwd: str | None = None,
    *,
    writable: Iterable[str] = (),
) -> tuple[str, ...]:
    """
    What ``environment`` changes in ``environ`` for a command run in ``cwd``,
    with ``writable`` taken off as well, one line each, for the row: what it
    takes out, and last the one variable it sets, which is there for every
    command. With no ``cwd`` it is what is changed whatever the directory is.
    """
    env = os.environ if environ is None else environ
    sorted_out = _sorted_out(env, cwd, writable)
    lines: list[str] = []
    if env.get("VIRTUAL_ENV"):
        lines.append(f"VIRTUAL_ENV ({env['VIRTUAL_ENV']}) is unset")
    elif "VIRTUAL_ENV" in env:
        lines.append("VIRTUAL_ENV (empty) is unset")
    if "PATH" in sorted_out and sorted_out["PATH"][3]:
        lines.append(f"{_venv_bin(env)} is taken off PATH")
    for name in _SOURCED_BY_A_SHELL:
        if name in env:
            lines.append(
                f"{name} ({env[name]}) is unset: a shell would run that file before the command"
            )
    for name, (kept, relative, inside, _venv, written) in sorted_out.items():
        reader = "a shell" if name == "PATH" else "a program"
        if relative:
            shown = ", ".join(repr(e) for e in dict.fromkeys(relative))
            lines.append(
                f"{len(relative)} {name} {_entries(len(relative))} not an absolute "
                f"path ({shown}) {'is' if len(relative) == 1 else 'are'} taken off: {reader} looks "
                "each up in the directory the command runs in"
            )
        if inside:
            shown = ", ".join(repr(e) for e in dict.fromkeys(inside))
            lines.append(
                f"{len(inside)} {name} {_entries(len(inside))} inside the directory the "
                f"command runs in ({shown}) {'is' if len(inside) == 1 else 'are'} taken off: "
                "this session writes the files there"
            )
        if written:
            shown = ", ".join(repr(e) for e in dict.fromkeys(written))
            lines.append(
                f"{len(written)} {name} {_entries(len(written))} inside a directory this "
                f"session can write ({shown}) {'is' if len(written) == 1 else 'are'} taken off: "
                "the session could have put the program there"
            )
        if not kept and name != "PATH":
            lines.append(f"{name} is unset: no entry of it is left")
    if "PATH" not in sorted_out or not sorted_out["PATH"][0]:
        why = "no entry of it is left" if "PATH" in env else "none was set"
        lines.append(
            f"PATH is set to {os.defpath}: {why}, and a shell with none searches the"
            " current directory"
        )
    lines.append(TAG_OVERWRITTEN if COMMAND_TAG in env else TAG_SET)
    return tuple(lines)


# A sentence for the row's standing lines, beside the one that says the command
# runs as the operator: nothing in this module can make it untrue.
PROFILE_WARNING = (
    "Your shell profile runs first, in this directory: a profile hook that reads files "
    "from the current directory -- direnv, mise, a dotenv plugin -- reads files this "
    "session wrote."
)


# -- the tail ---------------------------------------------------------------------


def cut_tail(data: bytes) -> str:
    """
    The end of an output as ``End.tail`` holds it: decoded with what is not
    UTF-8 replaced, then its last ``MAX_TAIL_LINES`` lines, then the last
    ``MAX_TAIL_CHARS`` characters of those.
    """
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    if len(lines) > MAX_TAIL_LINES:
        text = "".join(lines[-MAX_TAIL_LINES:])
    return text[-MAX_TAIL_CHARS:]


# -- which processes are alive ----------------------------------------------------

_PROC = "/proc"


@dataclass(frozen=True, slots=True)
class _Process:
    pid: int
    state: str
    group: int
    session: int
    start_ticks: int
    kernel: bool = False


# ``PF_KTHREAD`` in the flags of ``/proc/<pid>/stat``: a thread of the kernel's.
_KERNEL_THREAD = 0x00200000


def _process(pid: int) -> _Process | None:
    """
    One process as ``/proc/<pid>/stat`` gives it, or None when there is none.
    ``OSError`` when there may be one and it could not be read: a file that
    cannot be opened for want of a descriptor is not a process that has gone.
    """
    try:
        with open(f"{_PROC}/{pid}/stat", "rb") as handle:
            stat = handle.read()
    except (FileNotFoundError, ProcessLookupError):
        # The second is a read of a process that went between the two calls.
        return None
    try:
        # The name, in parentheses, may itself hold spaces and parentheses.
        fields = stat.rsplit(b")", 1)[1].split()
        return _Process(
            pid=pid,
            state=fields[0].decode("ascii", "replace"),
            group=int(fields[2]),
            session=int(fields[3]),
            start_ticks=int(fields[19]),
            kernel=bool(int(fields[6]) & _KERNEL_THREAD),
        )
    except (ValueError, IndexError) as exc:
        raise OSError(f"{_PROC}/{pid}/stat is not what a process's is") from exc


def _alive() -> list[_Process] | None:
    """
    Every process that is not a zombie, or None where there is no ``/proc`` to
    ask. ``OSError`` when there is one and it could not be read through: the
    answer is then not known, and is not "none". One file read per process.
    """
    # Not ``os.path.exists``: it answers False for a stat that was refused,
    # and a /proc that is there and cannot be read is not one that is absent.
    try:
        os.stat(f"{_PROC}/self/stat")
    except FileNotFoundError:
        return None
    found = []
    for name in os.listdir(_PROC):
        if name.isdigit():
            process = _process(int(name))
            if process is not None and process.state not in "ZX":
                found.append(process)
    return found


def _session(sid: int) -> list[_Process] | None:
    """
    Every process whose session is ``sid`` and that is not a zombie, on the
    terms of ``_alive``.
    """
    alive = _alive()
    return None if alive is None else [p for p in alive if p.session == sid]


# The most of a ``/proc/<pid>/environ`` that is read. What ``execve`` accepts
# for arguments and environment together is at most three quarters of 8 MiB
# (``_STK_LIM``), so no process was started with more; one whose ``environ``
# is longer has pointed that file at some other part of its memory.
MAX_ENVIRON_BYTES = 8 << 20

_TAG_NAME = os.fsencode(COMMAND_TAG) + b"="


def _carries(pid: int, digest: str) -> bool | None:
    """
    Whether the environment process ``pid`` was started with has an entry
    named ``COMMAND_TAG`` whose value's ``tag_digest`` is ``digest``, or None
    when that could not be read: the process is another user's or has made
    itself unreadable (``EACCES``), it went during the read, what was read was
    empty, or it is longer than ``MAX_ENVIRON_BYTES``. ``OSError`` for any
    other failure, which says nothing of the process.

    None is not False. An environment that could not be read is not one
    without the entry, and one that was not read to its end is not either:
    the bound is on a file whose length the process itself decides.

    Empty is read a second time, ``_EXEC_S`` later, and is unread if it is
    empty again. A process reads as empty for the moment in which ``execve``
    has given it its new memory and not yet its new environment (measured,
    Linux 6.1: a child of ``sh`` that execs ``env`` read in a loop was empty
    and then whole in 280 of 300 runs, for at most 0.45 ms), and that moment,
    taken for "does not carry it", would make a command that
    is running read as gone. One that stays empty was started with nothing --
    ``env -i`` -- and is not known to be anyone's.
    """
    for again in (True, False):
        try:
            with open(f"{_PROC}/{pid}/environ", "rb") as handle:
                block = handle.read(MAX_ENVIRON_BYTES + 1)
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            return None
        if len(block) > MAX_ENVIRON_BYTES:
            return None
        if block:
            # Every entry of the name is compared, and none is skipped once
            # one has matched: how long this takes says nothing of the value.
            found = False
            for entry in block.split(b"\0"):
                if entry.startswith(_TAG_NAME):
                    held = hashlib.sha256(entry[len(_TAG_NAME) :]).hexdigest()
                    found |= hmac.compare_digest(held, digest)
            return found
        if again:
            time.sleep(_EXEC_S)
    return None


def _cgroup(pid: int) -> str | None:
    """
    ``/proc/<pid>/cgroup`` as text, or None when it could not be read, is
    empty, or is longer than a record holds. Never raises: this is asked only
    to tie a process to a command, and one not tied is one not counted.
    """
    try:
        with open(f"{_PROC}/{pid}/cgroup", "rb") as handle:
            raw = handle.read(MAX_CGROUP_CHARS + 1)
        text = raw.decode("utf-8").strip()
    except (OSError, ValueError):
        return None
    return text if 0 < len(text) <= MAX_CGROUP_CHARS and len(raw) <= MAX_CGROUP_CHARS else None


# How long an environment that read as empty is left before it is read again.
_EXEC_S = 0.002


@dataclass(frozen=True, slots=True)
class _Tagged:
    """
    What a read of every candidate's environment found: the pids that carry a
    command's tag, the pids that could not be read, and which of those are
    ``tied`` to the command by the control group its shell was started in.
    """

    carry: frozenset[int]
    unread: frozenset[int]
    tied: frozenset[int] = frozenset()


def _tagged(alive: list[_Process], started: Started) -> _Tagged:
    """
    Which of ``alive`` are ``started``'s command's by its tag: the processes
    whose environment has an entry with the digest ``started.tag`` and that
    started no earlier than the shell did. **The caller has checked that this
    is the boot the record was written in**; every start time read here is
    then on the shell's clock, ticks since that boot, and a process of the
    command -- the shell's child, or a child of one -- cannot have a smaller
    one.

    A process that started before the shell is not read: it is not the
    command's, whatever it carries. One file read for each of the others, and
    one more for each that could not be read, where the record has a control
    group: its own, and it is ``tied`` when that is the shell's. A thread of
    the kernel's is never tied; it is in the root group, and so is a shell
    on a machine that has made no groups. ``OSError`` as ``_carries``.
    """
    assert started.tag is not None and started.start_ticks is not None
    carry: set[int] = set()
    unread: set[int] = set()
    tied: set[int] = set()
    for process in alive:
        if process.start_ticks < started.start_ticks:
            continue
        carries = _carries(process.pid, started.tag)
        if carries is None:
            unread.add(process.pid)
            if (
                started.cgroup is not None
                and not process.kernel
                and _cgroup(process.pid) == started.cgroup
            ):
                tied.add(process.pid)
        elif carries:
            carry.add(process.pid)
    return _Tagged(carry=frozenset(carry), unread=frozenset(unread), tied=frozenset(tied))


def _still(processes: list[_Process]) -> frozenset[int]:
    """
    The pids of ``processes`` that are there now, each read again: alive, and
    with the start time it was listed with. ``OSError`` as ``_process``.

    A listing is a moment ago. What is about to be named on a line that kills
    is read once more, so that a process that exited since -- the shell is
    the likely one, when a look and its exit meet -- is not named.
    """
    there: set[int] = set()
    for listed in processes:
        now = _process(listed.pid)
        if now is not None and now.state not in "ZX" and now.start_ticks == listed.start_ticks:
            there.add(listed.pid)
    return frozenset(there)


def _aim(alive: list[_Process], carry: frozenset[int]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """
    What a signal is sent to for every process in ``carry`` to get it and no
    other: the process groups whose every live process is in ``carry``, and
    the pids of those in a group that holds anything else. Both ascending.

    A group is named by a tag only when it is the tag's all through. A process
    may move itself into any group of its session, the group pptmstr is in
    among them, and a line that named the group of every tagged process would
    then end whatever that process had chosen to stand beside.
    """
    mixed = {p.group for p in alive if p.pid not in carry}
    groups = {p.group for p in alive if p.pid in carry and p.group > 1} - mixed
    pids = {p.pid for p in alive if p.pid in carry and p.group not in groups}
    return tuple(sorted(groups)), tuple(sorted(pids))


# The most of an error's text ``uncounted`` quotes.
_MAX_WHY_CHARS = 100


def _counted(sid: int) -> tuple[int, ...] | str:
    """
    ``session_members``, or why there is no answer: ``NO_PROC`` where this
    host has no ``/proc``, and otherwise the error the read through it met.
    Never raises.
    """
    try:
        found = _session(sid)
    except OSError as exc:
        why = f"{type(exc).__name__}: {exc}"
        return why if len(why) <= _MAX_WHY_CHARS else why[: _MAX_WHY_CHARS - 3] + "..."
    return NO_PROC if found is None else tuple(p.pid for p in found)


def session_members(sid: int) -> tuple[int, ...] | None:
    """
    The pids of the live processes in a session -- a zombie is not one -- or
    None where that cannot be told: no ``/proc``, or one that could not be
    read. Never raises. Reads ``/proc`` once through.
    """
    found = _counted(sid)
    return None if isinstance(found, str) else found


def _groups(processes: list[_Process]) -> tuple[int, ...]:
    """
    The process groups ``processes`` are in, ascending. A group of 0 is one
    this pid namespace cannot see, and 0 and 1 given to ``killpg`` are this
    process's own group and every process there is: neither is ever named.
    """
    return tuple(sorted({p.group for p in processes if p.group > 1}))


def _boot_id() -> str | None:
    try:
        with open(f"{_PROC}/sys/kernel/random/boot_id", encoding="ascii") as handle:
            return handle.read().strip() or None
    except (OSError, ValueError):
        return None


def started_now(pid: int, at: float, tag: str | None = None) -> Started:
    """
    The record of a process this process has just started and not reaped, which
    leads its own session and group. ``tag`` is the digest of the value its
    environment was given (``tag_digest``), when it was given one.
    """
    try:
        process = _process(pid)
    except OSError:
        process = None
    return Started(
        pid=pid,
        pgid=pid,
        at=at,
        start_ticks=None if process is None else process.start_ticks,
        boot_id=_boot_id(),
        tag=tag,
        cgroup=_cgroup(pid),
    )


def outside(started: Started) -> tuple[tuple[int, ...], tuple[int, ...]] | None:
    """
    The live processes outside the session ``started``'s shell led, as two
    lists of pids, each ascending: those that carry its tag -- what the
    command started that left with ``setsid`` -- and those that could not be
    read for it and are tied to the command (``_tagged``), which are not
    known to be its. None when they could not be looked for: no tag or no
    start time on the record, no ``/proc``, or one that could not be read.

    **For the process that started the command and is still running**: which
    boot this is, is not asked. Never raises. Reads ``/proc`` once through and
    the environment of every process that started after the shell: not for a
    thread that draws, and not with a lock held.
    """
    if started.tag is None or started.start_ticks is None:
        return None
    try:
        alive = _alive()
        if alive is None:
            return None
        tagged = _tagged(alive, started)
    except OSError:
        return None
    apart = [p.pid for p in alive if p.session != started.pid]
    return (
        tuple(sorted(pid for pid in apart if pid in tagged.carry)),
        tuple(sorted(pid for pid in apart if pid in tagged.tied)),
    )


def escaped(started: Started) -> tuple[int, ...] | None:
    """
    The pids that carry ``started``'s tag outside its shell's session: the
    first of ``outside``, on its terms.
    """
    found = outside(started)
    return None if found is None else found[0]


@dataclass(frozen=True, slots=True)
class Gone:
    """
    A command's process was looked for and nothing that could be known to be
    its, or tied to it, is alive. ``why`` is what showed it, in pptmstr's
    words, and for a command with a tag it ends by saying what such a look
    does not find (``NONE_TAGGED``).

    This does not change: a command seen gone is gone at every later look, and
    the number it had is from then on some other process's.
    """

    why: str


@dataclass(frozen=True, slots=True)
class Unidentified:
    """
    ``members`` processes are alive in session ``session``, which is the number
    of the session a command's shell led, the shell is not among them, and
    none of them is known to be the command's.

    They are what the command left running, or they are another program's: a
    session's number is its leader's pid, which is handed out again once the
    whole session has gone, and a later process given it that starts a session
    and exits leaves exactly this. So nothing here is named as the command's,
    and nothing built on this prints a line that kills it.

    ``looked`` is whether the record held a tag to know them by
    (``Started.tag``). It did not in a record written before commands were
    given one, and nothing then tells one leaderless session from another.
    Where it did, none of the processes that could be read carries it, and
    ``unread`` is how many could not be read: those may be the command's -- a
    child that runs as another user is one, and so is one that was started
    with its environment emptied.

    ``outside`` are the pids of the processes in no session of the command's
    that could not be read and are tied to it by the control group its shell
    was started in (``_tagged``). With any, ``members`` may be 0: the session
    is empty, or its number is another leader's, and these are why the answer
    is not ``Gone``.
    """

    session: int
    members: int
    unread: int = 0
    looked: bool = False
    outside: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class NotLooked:
    """
    Whether anything of a command is alive could not be told, and ``reason``
    is why: no ``/proc``, one that could not be read, or a record without the
    two facts that tell a process from a later one with its number. Not "gone".
    """

    reason: str


Looked = Survivor | Gone | Unidentified | NotLooked

NO_PROC = "there is no /proc here to look in"
NOT_ON_RECORD = (
    "its record does not hold when its shell started, which is what tells that process"
    " from a later one with its pid"
)
ANOTHER_BOOT = "the machine has been restarted since it was started"
NUMBER_REUSED = "its shell's pid now belongs to a process that started at another time"
NOTHING_ALIVE = "no process is alive in the session its shell led"
# Added to the two above for a command that has a tag. What was read, and no more.
NONE_TAGGED = (
    f", and no process whose environment could be read carries its {COMMAND_TAG}. Not found"
    " by that: a process started with its environment emptied; and one that cannot be read"
    " -- another user's, or one that made itself unreadable, as ssh-agent does -- once it"
    " has left the control group its shell was started in, or where its record names none"
)


def survivor(started: Started) -> Looked:
    """
    What is alive, now, of the command whose shell ``started`` names.

    Two things say that a process is the command's. **Its session**, while the
    shell is there: the shell led one, a process it started is in it whatever
    group it has moved to, and a session's number is not handed out again
    while its leader exists. **Its tag** (``started.tag``), wherever it is: an
    environment that holds exactly that entry, in a process that started in
    the boot on the record and no earlier than the shell. Every process is
    listed once and the environment is read of each that started late enough.

    - ``Survivor`` with ``shell`` when the shell itself is still there -- alive
      or an unreaped zombie -- under its pid with its start time, in the boot
      the record was written in, and its session has a live process. The
      processes listed *before* the shell was seen are that session's and
      nobody else's. Tagged processes of other sessions are its ``escaped``.
    - ``Survivor`` without ``shell`` when the shell is not there and a tagged
      process is: in the session number it led (``marked``), unless that
      number is now another leader's, or anywhere else (``escaped``). Nothing
      without the tag is counted or aimed at (``_aim``), and members of that
      session number that could not be read are ``unread``. Each tagged
      process is read once more before it is named (``_still``).
    - ``Gone`` when the record is of another boot; and, with no tagged process
      found, when the session has no live process or the shell's pid is now
      another process's: that pid was free to be given away, which it is not
      while the session lives.
    - ``Unidentified`` when processes are in the session, the shell is not,
      and none of them is known by a tag: the record has none, or none that
      could be read carries it. And, whatever the session holds, when no
      tagged process was found and a process that could not be read is tied
      to the command (``Unidentified.outside``).
    - ``NotLooked`` when none of this could be read.

    Never raises. Reads ``/proc`` once through, and for a record with a tag
    one environment for each process that started after the shell: not for a
    thread that draws, and not with a lock held.
    """
    if started.start_ticks is None or started.boot_id is None:
        return NotLooked(NOT_ON_RECORD)
    try:
        alive = _alive()
        if alive is None:
            return NotLooked(NO_PROC)
        boot_id = _boot_id()
        if boot_id is None:
            return NotLooked(f"{_PROC}/sys/kernel/random/boot_id could not be read")
        if boot_id != started.boot_id:
            return Gone(ANOTHER_BOOT)
        tagged = None if started.tag is None else _tagged(alive, started)
        # After the listing, not before: see the docstring.
        leader = _process(started.pid)
    except OSError as exc:
        return NotLooked(f"/proc could not be read: {type(exc).__name__}: {exc}")
    members = [p for p in alive if p.session == started.pid]
    reused = leader is not None and leader.start_ticks != started.start_ticks
    if tagged is None:
        if reused:
            return Gone(NUMBER_REUSED)
        if not members:
            return Gone(NOTHING_ALIVE)
        if leader is None:
            return Unidentified(session=started.pid, members=len(members))
        return Survivor(
            pid=started.pid, pgid=started.pgid, members=len(members), groups=_groups(members)
        )

    # A session number that is another leader's holds nothing of this command's
    # session: what carries the tag there is outside it, as anywhere else.
    inside = [] if reused else members
    within = {p.pid for p in inside}
    outside = [p for p in alive if p.pid in tagged.carry and p.pid not in within]
    if leader is not None and not reused and members:
        groups, pids = _aim(alive, frozenset(p.pid for p in outside))
        return Survivor(
            pid=started.pid,
            pgid=started.pgid,
            members=len(members),
            groups=tuple(sorted({*_groups(members), *groups})),
            pids=pids,
            escaped=tuple(sorted(p.pid for p in outside)),
        )
    try:
        carry = _still([p for p in alive if p.pid in tagged.carry])
    except OSError as exc:
        return NotLooked(f"/proc could not be read: {type(exc).__name__}: {exc}")
    outside = [p for p in outside if p.pid in carry]
    marked = [p for p in inside if p.pid in carry]
    unread = sum(1 for p in inside if p.pid in tagged.unread)
    if marked or outside:
        groups, pids = _aim(alive, carry)
        return Survivor(
            pid=started.pid,
            pgid=started.pgid,
            members=len(marked),
            groups=groups,
            pids=pids,
            escaped=tuple(sorted(p.pid for p in outside)),
            marked=tuple(sorted(p.pid for p in marked)),
            shell=False,
            unread=unread,
        )
    tied = tuple(sorted(tagged.tied - within))
    if tied or inside:
        return Unidentified(
            session=started.pid, members=len(inside), unread=unread, looked=True, outside=tied
        )
    return Gone((NUMBER_REUSED if reused else NOTHING_ALIVE) + NONE_TAGGED)


def kill_line(found: Survivor) -> str:
    """
    The command that ends a survivor, for the operator to copy: a signal to
    every process group and every single process it names (``Survivor.groups``,
    ``Survivor.pids``). A process that moves to a new group afterwards is not
    reached by it, and is there at the next look.
    """
    aimed = [f"-{group}" for group in found.groups] + [str(pid) for pid in found.pids]
    return "kill -- " + " ".join(aimed or [f"-{found.pgid}"])


def _look_line(session: int) -> str:
    # ``-s`` and not ``-g``: procps reads a ``-g`` list that is all digits as
    # sessions too, and says in its manual that other ``ps`` read it as groups.
    return f"ps -o pid,pgid,lstart,args -s {session}"


def look_line(found: Survivor) -> str:
    """
    The command that shows what a survivor is, to read before killing: every
    process of the session its shell led while the shell is there, and every
    process known by its tag, by pid.
    """
    if not found.shell:
        return ps_line(found.marked + found.escaped)
    listed = ",".join(str(pid) for pid in found.escaped)
    # ``ps`` shows what either selection names.
    return _look_line(found.pid) + (f" -p {listed}" if listed else "")


def unidentified_line(found: Unidentified) -> str:
    """
    What a record says of processes that may or may not be its command's
    (``End.unconfirmed``). It names how to look and gives nothing to kill with.
    """
    count = f"{found.members} process{'' if found.members == 1 else 'es'}"
    if not found.looked:
        why = "nothing on record tells the two apart"
    elif found.unread:
        why = (
            f"none that could be read carries its {COMMAND_TAG}, and {found.unread} could"
            " not be read"
        )
    else:
        why = f"none of them carries its {COMMAND_TAG}"
    beside = ""
    if found.outside:
        shown = found.outside[:MAX_REMARK_PIDS]
        more = len(found.outside) - len(shown)
        beside = (
            f"{len(found.outside)} process{'' if len(found.outside) == 1 else 'es'} started"
            f" after it, in the control group it was started in, cannot be read for its"
            f" {COMMAND_TAG} (pid {', '.join(str(pid) for pid in shown)}"
            f"{f' and {more} more' if more else ''}): what it left running, or something"
            f" else started beside it. To see: {ps_line(shown)}"
        )
    nothing = " -- pptmstr names nothing to kill, because it cannot say this is the command"
    if not found.members:
        return (
            f"its shell (pid {found.session}) is gone, and no process that could be read"
            f" carries its {COMMAND_TAG}. {beside}{nothing}"
        )
    return (
        f"its shell (pid {found.session}) is gone and {count}"
        f" {'is' if found.members == 1 else 'are'} alive in the session number it led."
        " That is what it left running, or another program's: the number is handed out"
        f" again once a session has gone, and {why}."
        f" To see what is there: {_look_line(found.session)}"
        f"{f'. Also, {beside}' if beside else ''}{nothing}"
    )


# -- the runner -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ended:
    """
    One command's end, as the callback is given it.

    ``command`` is the command that was handed over with ``end`` set, and
    ``stop_asked_at`` when a stop reached it. ``record`` is what
    ``commandfile.write_end`` answered.

    ``started`` is what ``commandfile.write_started`` answered, and None when
    no process was started. An ``Unwritten`` there cost this command nothing,
    since its end is known; it is what would have left a command that outlived
    pptmstr with no record to be found from, and so it is to be shown.

    ``taken_out`` is ``environment_changes`` for this run in its directory:
    what the shell was not given, and the one variable it was. Empty when no
    process was started.
    """

    command: Command
    record: commandfile.Written | commandfile.Unwritten
    started: commandfile.Written | commandfile.Unwritten | None = None
    taken_out: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Unconfirmed:
    """
    A command ``close`` could not confirm dead within its bound. ``pid`` is the
    shell's, and its session's, or None when no process had been started.
    """

    command_id: CommandId
    pid: int | None
    reason: str


NOT_RECORDED_IN_TIME = "its end had not been recorded in time"


# What stands in an output where the value of ``COMMAND_TAG`` was. As long as
# a value is (``mint_tag``), so that taking one out moves no byte after it and
# every count of what was written, logged and kept is of the output itself.
WITHHELD = b"<" + b" PPTMSTR_COMMAND value, withheld by pptmstr ".center(62, b"-") + b">"


class _Withheld:
    """
    Takes every occurrence of ``secret`` out of a stream given in pieces, a
    ``WITHHELD`` in its place, whether a piece holds it whole or two pieces
    hold it between them.

    The end of what it has been given is kept back for as long as it could be
    the start of the secret -- at most one byte less than the secret -- and
    is given out with the next piece, or by ``rest`` when there is no next.
    So what comes out is what went in, byte for byte and in order, but for
    the secret; only later, by at most that much.

    **Exactly the secret, and nothing else.** The same value in another
    encoding, or with anything between its bytes, is passed.
    """

    def __init__(self, secret: bytes) -> None:
        if len(secret) != len(WITHHELD):
            raise ValueError("a mark is put in place of a value of its own length")
        self._secret = secret
        self._held = b""

    def feed(self, piece: bytes) -> bytes:
        # The mark holds a byte no value does and ends with one, so nothing
        # it is put beside can make a value with it.
        data = (self._held + piece).replace(self._secret, WITHHELD)
        keep = 0
        for length in range(min(len(self._secret) - 1, len(data)), 0, -1):
            if data.endswith(self._secret[:length]):
                keep = length
                break
        self._held = data[len(data) - keep :]
        return data[: len(data) - keep]

    def rest(self) -> bytes:
        held, self._held = self._held, b""
        return held


class _Output:
    """
    The pipe of one command, moved into its log on a thread of its own, with
    ``withheld`` -- the value of the command's tag -- taken out on the way
    (``_Withheld``): neither the log nor what is kept for the tail holds it.

    The thread owns the pipe and the log and is the only thing that closes
    either, so nothing closes a descriptor under a read or a write. It ends at
    the pipe's end, or at the moment ``finish`` gives it. A write to the log
    that does not return keeps the thread and both descriptors, and nothing
    else: the counts are taken before the write and read under a lock.
    """

    def __init__(
        self,
        name: str,
        pipe: IO[bytes],
        log: io.FileIO,
        max_log_bytes: int,
        tail_bytes: int,
        withheld: bytes | None = None,
    ) -> None:
        self._filter = None if withheld is None else _Withheld(withheld)
        self._log_ok = True
        self._pipe = pipe
        self._log = log
        self._max_log_bytes = max_log_bytes
        self._tail_bytes = tail_bytes
        self._lock = threading.Lock()
        self._total = self._logged = 0
        self._kept = bytearray()
        self._stop_by: float | None = None
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._read, name=name, daemon=True)

    def start(self) -> None:
        """
        ``RuntimeError`` when no thread can be made; the pipe and the log are
        then closed here, nothing else being left to do it.
        """
        try:
            self._thread.start()
        except RuntimeError:
            self._close()
            raise

    def _close(self) -> None:
        for held in (self._pipe, self._log):
            with contextlib.suppress(OSError):
                held.close()
        self._done.set()

    def _read(self) -> None:
        fd = self._pipe.fileno()
        # ``poll`` and not ``select``, which cannot take a descriptor numbered
        # past 1023. A hang-up is reported as an event, and read as the end.
        poller = select.poll()
        poller.register(fd, select.POLLIN)
        try:
            while True:
                with self._lock:
                    stop_by = self._stop_by
                if stop_by is not None and time.monotonic() >= stop_by:
                    return
                if not poller.poll(TICK_S * 1000):
                    continue
                chunk = os.read(fd, _CHUNK)
                if not chunk:
                    return
                with self._lock:
                    self._total += len(chunk)
                self._keep(chunk if self._filter is None else self._filter.feed(chunk))
        finally:
            try:
                # What was kept back as the possible start of the value, at
                # whichever way out this is.
                if self._filter is not None:
                    self._keep(self._filter.rest())
            finally:
                self._close()

    def _keep(self, data: bytes) -> None:
        """
        Put ``data``, which no longer holds the value, with what is kept for
        the tail and, while there is room and the log takes it, in the log.
        """
        if not data:
            return
        with self._lock:
            self._kept += data
            if len(self._kept) > 2 * self._tail_bytes:
                del self._kept[: -self._tail_bytes]
            room = self._max_log_bytes - self._logged
        if self._log_ok and room > 0:
            wrote = self._write(data[:room])
            self._log_ok = wrote == min(room, len(data))
            with self._lock:
                self._logged += wrote

    def _write(self, data: bytes) -> int:
        """
        Put ``data`` in the log and say how many bytes of it went in. A write
        may take fewer than it was given, so it is asked again for the rest;
        one that takes none, or fails, ends it. What is counted as logged is
        what the file holds, which is what decides whether a tail is kept.
        """
        done = 0
        while done < len(data):
            try:
                wrote = self._log.write(data[done:])
            except OSError:
                break
            if not wrote:
                break
            done += wrote
        return done

    def finish(self, within: float) -> bool:
        """
        Have the reading stop ``within`` seconds from now if the pipe has not
        ended by then, and wait for it. False when the thread did not come back,
        which is a write to the log that has not returned.
        """
        with self._lock:
            if self._stop_by is None:
                self._stop_by = time.monotonic() + within
        return self._done.wait(within + 4 * TICK_S)

    def taken(self) -> tuple[int, int, bytes]:
        """
        How many bytes were read, how many of them are in the log, and the last
        ``tail_bytes`` of them. The first counts what the command wrote; the
        other two are of that with the tag's value marked out, which is the
        same length.
        """
        with self._lock:
            return self._total, self._logged, bytes(self._kept[-self._tail_bytes :])


@dataclass(slots=True)
class _Job:
    """
    One command in a worker's hands. Everything but ``command`` and the last
    four, which are the worker's alone, is read and written with the runner's
    lock held. ``record`` is what ``started`` was asked to write.

    ``released`` is set before the shell is reaped: from then its pid is not
    this command's, and nothing signals it.
    """

    command: Command
    refusal: str | None
    stop_at: float | None = None
    abandoned: bool = False
    process: subprocess.Popen[bytes] | None = None
    output: _Output | None = None
    released: bool = False
    run_recorded: bool = False
    started: commandfile.Written | commandfile.Unwritten | None = None
    taken_out: tuple[str, ...] = ()
    record: Started | None = None

    @property
    def pid(self) -> int | None:
        return None if self.process is None else self.process.pid


def _exited(pid: int) -> bool:
    """
    Whether the child has exited, without reaping it.

    Unreaped, it keeps its pid from being given to another process, and with
    it the number of the session and of the group it leads: a signal sent
    after this says True reaches what is left of this command or nothing.
    """
    try:
        return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:
        return True


def _signal_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def _signal_session(sid: int, sig: int) -> None:
    """
    Send ``sig`` to every process group that has a live process of the session
    ``sid``, and to the group ``sid`` itself whether or not it could be seen.
    **Only while the shell that leads the session is unreaped**: that is what
    makes the session, and the shell's own group, this command's.

    By group and not by pid, so that a group is signalled as one thing and a
    process forked inside it mid-way is not missed. A group other than the
    shell's is named by a number read a moment earlier; should it empty and
    its number be given to a new group leader in that moment, the signal goes
    there. That takes the pid counter going all the way round between two
    lines of this function.

    Where ``/proc`` cannot be read the shell's own group is all that is
    reached, and the caller is the one that knows to say so.
    """
    for group in _session_groups(sid):
        _signal_group(group, sig)


def _session_groups(sid: int) -> list[int]:
    """
    The process groups ``_signal_session`` signals for the session ``sid``,
    ascending. Reads ``/proc`` once through, and never raises.
    """
    try:
        members = _session(sid)
    except OSError:
        members = None
    return sorted({sid, *_groups(members or [])})


def uncounted(why: str) -> str:
    """
    ``End.unconfirmed`` for a command whose session could not be counted on a
    host that has a ``/proc``: the read failed, and ``why`` is how.
    """
    return (
        f"what was alive in its session could not be counted ({why}), so only its shell's"
        " own process group is known to have been signalled, and nothing was seen to go"
        " but the shell"
    )


# ``End.unconfirmed`` where this host has no ``/proc``. At most 280 characters,
# so that it is shown whole behind "NOT CONFIRMED DEAD: " where a reply cuts a
# remark (``commandbus._MAX_REMARK_CHARS``).
HOST_UNCOUNTED = (
    "this host has no /proc, so pptmstr counts no command's processes: only the shell's own"
    " process group is signalled, and only the shell is seen to go. Said once to you:"
    " a later command of yours that exits by itself is no more confirmed, and is not marked"
)


class Runner:
    """
    Runs commands, a worker thread and a reader thread each. ``start``,
    ``stop``, ``abandon`` and ``close`` may be called from any thread. The first
    three perform no IO and do not wait: what ``abandon`` kills is found and
    signalled on a thread of its own.

    ``on_end`` is called once for each command ``start`` took, **on that
    command's worker thread**, after its end is written. It must not block for
    long -- the worker's slot for the session is already free, but the thread
    is not -- and whatever it raises goes to ``threading.excepthook``.

    ``root`` is the sessions root, as ``commandfile`` takes it. ``environ`` is
    what ``environment()`` is applied to, read when a command starts; None is
    this process's. ``clock`` gives ``End.at`` and a stop's time; durations and
    the timeout are measured on ``time.monotonic``.

    ``writable`` answers, for a session id, every directory that session can
    write (``SessionWritable``), or None when it cannot say. It is asked once
    for each granted run, **on that command's worker thread**, so it must not
    block. A granted run is not started when it is not given or answers None:
    the run's directory is refused if it is one of those (``grant.
    refuse_workdir``), and every entry inside one is taken off each search path
    (``environment``), so a program the session wrote is neither the one run
    nor one the run finds by name. The operator's runs are not asked about.

    ``tail_bytes`` is at least 1: what is kept in memory of an output is cut
    back to it, and nothing can be cut back to none.
    """

    def __init__(
        self,
        on_end: Callable[[Ended], None],
        *,
        root: Path | None = None,
        environ: Mapping[str, str] | None = None,
        writable: Callable[[str], SessionWritable | None] | None = None,
        clock: Callable[[], float] = time.time,
        grace_s: float = KILL_GRACE_S,
        drain_s: float = DRAIN_S,
        max_log_bytes: int = commandfile.MAX_LOG_BYTES,
        tail_bytes: int = commandfile.MAX_TAIL_FILE_BYTES,
    ) -> None:
        if tail_bytes < 1 or tail_bytes > commandfile.MAX_TAIL_FILE_BYTES:
            raise ValueError(
                f"tail_bytes is {tail_bytes!r}: from 1 to {commandfile.MAX_TAIL_FILE_BYTES}"
            )
        if max_log_bytes < 0:
            raise ValueError(f"max_log_bytes is {max_log_bytes!r}")
        self._on_end = on_end
        self._root = root
        self._environ = environ
        self._writable = writable
        self._clock = clock
        self._drain_s = drain_s
        self._max_log_bytes = max_log_bytes
        self._tail_bytes = tail_bytes
        self._changed = threading.Condition(threading.Lock())
        # Read and written only with ``_changed`` held, down to ``_unreaped``.
        self._grace_s = grace_s
        self._closed = False
        self._jobs: dict[CommandId, _Job] = {}
        self._session: dict[str, CommandId] = {}
        self._taken: set[CommandId] = set()
        self._unreaped: list[Unconfirmed] = []
        # The askers an end has already told that this host has no /proc.
        self._told_uncountable: set[NodeId] = set()

    # -- the owner's side ----------------------------------------------------------

    def start(self, command: Command) -> None:
        """
        Take one approved command and return. Its end comes through ``on_end``.

        ``ValueError`` for a command with no ``run`` or with an ``end``: neither
        is a run being handed over, and an end produced for one would be made
        up. A command id this runner has already taken is ignored.

        After ``close``, and for a session that has a command running, the
        command is still taken: its run is recorded and it ends ``NotStarted``.
        """
        if command.run is None or command.end is not None:
            raise ValueError("a runner is handed a command that has a run and no end")
        with self._changed:
            if command.id in self._taken:
                return
            self._taken.add(command.id)
            # Only the session's slot is settled here. Whether the runner is
            # closed is asked by the worker, once the run is recorded.
            refusal: str | None = None
            if command.session_id in self._session:
                refusal = SESSION_BUSY
            else:
                self._session[command.session_id] = command.id
            job = _Job(command=command, refusal=refusal)
            self._jobs[command.id] = job
        worker = threading.Thread(
            target=self._work, args=(job,), name=f"command-{command.id}", daemon=True
        )
        try:
            worker.start()
        except RuntimeError:
            # No thread could be made. The end is still owed, so it is produced
            # here, on the caller's thread, with the IO that takes.
            job.refusal = job.refusal or "no thread could be started to run it"
            self._work(job)

    def stop(self, command_id: CommandId, at: float | None = None) -> None:
        """
        Ask for a running command's session to be killed, and return. It ends as
        ``Cancelled(OPERATOR)``, or as whatever it had already ended as.

        ``at`` is when the operator asked, and is what the end records as
        ``stop_asked_at``; None is now. An id that is not running, and a second
        stop, do nothing.

        A stop that arrives after the shell has exited by itself, while what
        the shell left behind is being ended, is too late to be what ended the
        command: the outcome stays ``Exited`` and the stop is recorded beside
        it. What it asked for is what is already being done, and the end is
        not reported until it is.
        """
        with self._changed:
            job = self._jobs.get(command_id)
            if job is not None and job.stop_at is None:
                job.stop_at = self._clock() if at is None else at

    def abandon(self, command_id: CommandId) -> bool:
        """
        Give up on a command whose end has been declared without this runner:
        its session's slot is free when this returns, and every process group
        found in its shell's session is sent ``SIGKILL`` from a thread started
        here (``_kill_session``), since finding them reads ``/proc`` once
        through and the caller draws. Where no thread can be made they are
        found and signalled before this returns.

        For the owner that stopped waiting (the store ended it ``EndUnknown``).
        If the worker does come back and a process had been started, the end it
        records is ``EndUnknown`` too, so the file and the store say the same
        thing. Where no process existed yet none is started, and the end it
        records is ``NotStarted``: the file then says more than the store,
        which was told only that nothing had been heard, and it is the file
        that is read at the next start.

        False for an id this runner does not hold -- never taken, or ended
        already -- and nothing is signalled then: there is no process this
        runner can still name.
        """
        with self._changed:
            job = self._jobs.get(command_id)
            if job is None:
                return False
            if job.abandoned:
                return True
            job.abandoned = True
            session = job.command.session_id
            if self._session.get(session) == command_id:
                del self._session[session]
            pid = None if job.process is None else job.process.pid
        if pid is not None:
            killer = threading.Thread(
                target=self._kill_session,
                args=(job, pid),
                name=f"command-abandon-{command_id}",
                daemon=True,
            )
            try:
                killer.start()
            except RuntimeError:
                self._kill_session(job, pid)
        return True

    def _kill_session(self, job: _Job, pid: int) -> None:
        """
        Send ``SIGKILL`` to every process group of the session ``pid`` leads,
        for a command that was given up, unless the shell has been reaped.

        The groups are read from ``/proc`` with no lock held. The signals are
        sent with it, so the worker cannot reap the shell -- and free its pid
        -- between the test and the signal; and a shell that is unreaped then
        was unreaped while the groups were read, so they are its session's.
        """
        groups = _session_groups(pid)
        with self._changed:
            if not job.released:
                for group in groups:
                    _signal_group(group, signal.SIGKILL)

    def close(self, timeout: float = CLOSE_TIMEOUT) -> tuple[Unconfirmed, ...]:
        """
        Kill every running command's session, wait at most ``timeout`` seconds for
        their ends to be written and delivered, and return what could not be
        confirmed dead.

        Each ends as ``Cancelled(SHUTDOWN)`` unless it had already been stopped
        or timed out. The time between ``SIGTERM`` and ``SIGKILL`` is shortened
        to half of ``timeout`` when that is less, so that the kill fits inside
        the bound. May be called again: it waits again, for whatever is left.
        After the first call ``start`` runs nothing.
        """
        timeout = max(timeout, 0.0)
        with self._changed:
            self._closed = True
            self._grace_s = min(self._grace_s, timeout / 2)
            self._changed.wait_for(lambda: not self._jobs, timeout=timeout)
            left = tuple(
                Unconfirmed(job.command.id, job.pid, NOT_RECORDED_IN_TIME)
                for job in self._jobs.values()
            )
            unreaped = tuple(self._unreaped)
            self._unreaped.clear()
        return unreaped + left

    # -- the worker's side ---------------------------------------------------------

    def _work(self, job: _Job) -> None:
        try:
            end = self._attempt(job)
        except Exception as exc:
            # The one place a failure of the runner itself becomes an end.
            why = f"the runner failed: {type(exc).__name__}: {exc}"
            if job.process is None:
                end = End(outcome=NotStarted(why), at=self._clock())
            else:
                end = End(outcome=EndUnknown(), at=self._clock(), unconfirmed=self._give_up(job))
        with self._changed:
            stop_at = job.stop_at
        command = dataclasses.replace(job.command, end=end, stop_asked_at=stop_at)
        # With no ``run.json`` of this runner's the disk can only take an end
        # that says nothing was approved there, which a ``NotStarted`` may be.
        on_disk = (
            command
            if job.run_recorded
            else dataclasses.replace(command, run=None, stop_asked_at=None)
        )
        record = commandfile.write_end(on_disk, self._root)
        with self._changed:
            del self._jobs[command.id]
            if self._session.get(command.session_id) == command.id:
                del self._session[command.session_id]
            self._changed.notify_all()
        self._on_end(
            Ended(command=command, record=record, started=job.started, taken_out=job.taken_out)
        )

    def _give_up(self, job: _Job) -> str | None:
        """
        Kill the session of a command the worker failed on, without any of the
        steps that may be what failed. Why it was not seen to die, or None.
        """
        process = job.process
        assert process is not None
        with self._changed:
            released = job.released
            # Nothing signals this pid after the wait below has reaped it.
            job.released = True
        unconfirmed: str | None = None
        if not released:
            unconfirmed = self._kill_until_empty(
                job, process.pid, lambda: process.poll() is not None
            )
            try:
                process.wait(timeout=REAP_S)
            except subprocess.TimeoutExpired:
                unconfirmed = unconfirmed or self._not_seen_to_exit(job, process.pid, None)
        if job.output is not None:
            job.output.finish(self._drain_s)
        return unconfirmed

    def _asked(self, job: _Job) -> Outcome | None:
        """
        What the worker has been asked to end the command as, or None.
        """
        with self._changed:
            if job.abandoned:
                return EndUnknown()
            if job.stop_at is not None:
                return Cancelled(CancelledBy.OPERATOR)
            if self._closed:
                return Cancelled(CancelledBy.SHUTDOWN)
        return None

    def _attempt(self, job: _Job) -> End:
        command = job.command
        run = command.run
        assert run is not None

        written = commandfile.write_run(command, self._root)
        if isinstance(written, commandfile.Unwritten):
            return self._not_started(f"the run could not be recorded: {written.reason}")
        job.run_recorded = True
        if job.refusal is not None:
            return self._not_started(job.refusal)
        asked = self._asked(job)
        if asked is not None:
            return self._not_started(_before_it_started(asked))
        argv: list[str]
        base: Mapping[str, str] | None
        taken: tuple[str, ...] = ()
        match run.approval:
            case Granted() as granted:
                writes = None if self._writable is None else self._writable(command.session_id)
                if writes is None:
                    return self._not_started(WRITABLE_UNKNOWN)
                refusal = self._granted_refusal(command, granted, writes)
                if refusal is not None:
                    return self._not_started(refusal)
                argv = list(granted.argv)
                ours = os.environ if self._environ is None else self._environ
                base = {**ours, **dict(granted.grant.template.env)}
                taken = writes.directories
            case _:
                if not os.path.isdir(run.cwd):
                    return self._not_started(f"the directory {run.cwd} is not there")
                problem = _unusable(run.shell)
                if problem is not None:
                    return self._not_started(f"the shell {run.shell} {problem}")
                argv = [run.shell, "-l", "-c", run.text]
                base = self._environ

        log = commandfile.open_log(command.session_id, command.id, self._root)
        if isinstance(log, commandfile.Unwritten):
            return self._not_started(f"{commandfile.LOG_NAME} could not be created: {log.reason}")
        try:
            taken_out = environment_changes(base, run.cwd, writable=taken)
            # Held by this frame and by the reader that takes it out of the
            # output, and by nothing that is written, shown or raised.
            value = mint_tag()
            env = environment(base, run.cwd, value, writable=taken)
            # Asked a second time, as the last thing before the process: every
            # step since the first asking reads or writes a disk, and may have
            # taken any length of time.
            asked = self._asked(job)
            if asked is not None:
                log.close()
                return self._not_started(_before_it_started(asked))
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                cwd=run.cwd,
                env=env,
                bufsize=0,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log.close()
            return self._not_started(f"{type(exc).__name__}: {exc}")
        except BaseException:
            log.close()
            raise
        assert process.stdout is not None
        output = _Output(
            f"command-output-{command.id}",
            process.stdout,
            log,
            self._max_log_bytes,
            self._tail_bytes,
            os.fsencode(value),
        )
        job.taken_out = taken_out
        with self._changed:
            job.process = process
            job.output = output
            # An ``abandon`` that came while ``Popen`` was at work found no
            # process to kill, and nothing else kills for it at once. Either it
            # saw the process or this sees it: the lock is what orders the two.
            given_up = job.abandoned
        if given_up:
            self._kill_session(job, process.pid)
        began = time.monotonic()
        # Before anything else is done with the process. Not needed to run it,
        # so a failure here stops nothing: the record is then one a survivor
        # cannot be found from, and ``Ended.started`` says so.
        job.record = started_now(process.pid, self._clock(), tag_digest(value))
        job.started = commandfile.write_started(
            command.session_id, command.id, job.record, self._root
        )
        output.start()
        return self._follow(job, process, output, began, run.timeout_s)

    def _not_started(self, reason: str) -> End:
        return End(outcome=NotStarted(reason), at=self._clock())

    def _granted_refusal(
        self, command: Command, granted: Granted, writes: SessionWritable
    ) -> str | None:
        """
        Why a granted run cannot be started, or None once its directory has
        been made, empty, for it. The directory is made here and nowhere
        else, so a directory that is already there was not made for this
        run, and may hold anything.

        The program is checked against ``writes`` again, as found and with its
        links followed: ``grant.resolve`` checked it at launch, and a link
        on its way may have been changed since.
        """
        run = command.run
        assert run is not None
        expected = granted_cwd(command.session_id, command.id, self._root)
        if expected is None or run.cwd != str(expected):
            return f"a granted run runs only in the empty directory made for it, not {run.cwd}"
        refused = grant.refuse_workdir(
            run.cwd,
            session_dir=writes.session_dir,
            writable=writes.others,
            realpath=os.path.realpath,
        )
        if refused is not None:
            return refused.reason
        program = granted.argv[0]
        problem = _unusable(program)
        if problem is not None:
            return f"the program {program} {problem}"
        dirs = writes.directories
        bases = tuple(dict.fromkeys([*dirs, *(os.path.realpath(d) for d in dirs)]))
        for candidate in dict.fromkeys((program, os.path.realpath(program))):
            for base in bases:
                if candidate == base or candidate.startswith(base.rstrip(os.sep) + os.sep):
                    return f"the program {candidate} is inside {base}, which the session can write"
        try:
            parent = expected.parent
            parent.mkdir(mode=0o700, exist_ok=True)
            if parent.is_symlink() or not parent.is_dir():
                return f"{parent} is not a directory of pptmstr's"
            expected.mkdir(mode=0o700)
        except FileExistsError:
            return f"{expected} is there already, and was not made for this run"
        except OSError as exc:
            return f"{expected} could not be made: {type(exc).__name__}: {exc}"
        return None

    def _not_seen_to_exit(self, job: _Job, pid: int, left: int | None) -> str:
        with self._changed:
            self._unreaped.append(Unconfirmed(job.command.id, pid, "sent SIGKILL and not gone"))
        what = (
            f"the shell (pid {pid})"
            if left is None
            else f"{left} process{'' if left == 1 else 'es'} of it"
        )
        return (
            f"every process group found in its session {pid} was sent SIGKILL, and {what} had"
            f" not gone {REAP_S:g} seconds later"
        )

    def _wind_down(self, job: _Job, pid: int) -> str | None:
        """
        End what is alive of the shell's session: ``SIGTERM`` to every group
        of it, the grace, then ``SIGKILL`` to whatever groups it still has,
        again at each look until it has none. None once the session is seen
        to be empty, and otherwise why it was not.

        The shell is unreaped throughout, so every signal here reaches this
        command's session or nothing.
        """
        _signal_session(pid, signal.SIGTERM)
        with self._changed:
            kill_at = time.monotonic() + self._grace_s
        while True:
            now = time.monotonic()
            with self._changed:
                # ``close`` may have shortened the grace since, and an owner
                # that gave up has no use for one.
                kill_at = now if job.abandoned else min(kill_at, now + self._grace_s)
            if _counted(pid) == ():
                return None
            if now >= kill_at:
                break
            time.sleep(TICK_S)
        return self._kill_until_empty(job, pid, lambda: _exited(pid))

    def _kill_until_empty(self, job: _Job, pid: int, gone: Callable[[], bool]) -> str | None:
        """
        ``SIGKILL`` to every group of the session ``pid`` leads, again after
        each look, until a look finds it empty, for at most ``REAP_S``. None
        once it is seen to be empty, and otherwise why it was not. ``gone``
        says whether the shell has exited, which is all that can be seen of a
        session that cannot be counted. The shell must be unreaped.
        """
        reap_by = time.monotonic() + REAP_S
        while True:
            # Each time round: a process may have made itself a group between
            # the last listing and the last signal.
            _signal_session(pid, signal.SIGKILL)
            members = _counted(pid)
            if members == ():
                return None
            # Where the session cannot be counted the shell is what can be
            # seen, and its going is all that was seen.
            if isinstance(members, str) and gone():
                return HOST_UNCOUNTED if members == NO_PROC else uncounted(members)
            if time.monotonic() >= reap_by:
                left = None if isinstance(members, str) else len(members)
                return self._not_seen_to_exit(job, pid, left)
            time.sleep(TICK_S)

    def _host_uncounted(self, job: _Job, *, killed: bool) -> str | None:
        """
        ``HOST_UNCOUNTED``, on the first end of the job's asker to meet a host
        with no ``/proc`` and on every end that was a kill; None on a later
        one of that asker whose shell exited by itself. Keyed by asker and not
        by session, because an end is read by the agent that asked it: a
        sub-agent never sees the note on its sibling's. A kill not seen to
        take is that command's own risk, and is said each time.
        """
        asker = job.command.asker
        with self._changed:
            told = asker in self._told_uncountable
            self._told_uncountable.add(asker)
        return None if told and not killed else HOST_UNCOUNTED

    def _follow(
        self,
        job: _Job,
        process: subprocess.Popen[bytes],
        output: _Output,
        began: float,
        timeout_s: float,
    ) -> End:
        """
        Wait and kill until nothing of the command is left, and say how it ended.
        """
        pid = process.pid
        forced: Outcome | None = None
        while not _exited(pid):
            forced = self._asked(job)
            if forced is None and time.monotonic() - began >= timeout_s:
                forced = TimedOut()
            if forced is not None:
                break
            time.sleep(TICK_S)

        leftover: int | None = None
        unconfirmed: str | None = None
        if forced is None:
            members = session_members(pid)
            leftover = None if members is None else len(members)
            if leftover != 0:
                unconfirmed = self._wind_down(job, pid)
        else:
            unconfirmed = self._wind_down(job, pid)
        if unconfirmed == HOST_UNCOUNTED:
            unconfirmed = self._host_uncounted(job, killed=forced is not None)
        output.finish(self._drain_s)

        code: int | None = None
        if _exited(pid):
            with self._changed:
                job.released = True
            code = process.wait()
        with self._changed:
            if job.abandoned:
                forced, leftover = EndUnknown(), None
        outcome: Outcome
        if forced is not None:
            outcome = forced
        else:
            assert code is not None
            outcome = Exited(code)
        duration = time.monotonic() - began
        # Last, so that what is counted is what outlived the end, and with no
        # lock held: it reads a file for every process on the machine.
        apart = None if job.record is None else outside(job.record)
        total, logged, tail = output.taken()
        if total > logged:
            commandfile.write_tail(job.command.session_id, job.command.id, tail, self._root)
        return End(
            outcome=outcome,
            at=self._clock(),
            duration_s=duration,
            output_bytes=total,
            tail=cut_tail(tail),
            leftover=leftover,
            unconfirmed=unconfirmed,
            escaped=None if apart is None else apart[0],
            unreadable=() if apart is None else apart[1],
        )


def _before_it_started(asked: Outcome) -> str:
    """
    Why a command that was asked to end before any process existed was not started.
    """
    if isinstance(asked, EndUnknown):
        return "pptmstr had stopped waiting for it before it was started"
    if asked == Cancelled(CancelledBy.OPERATOR):
        return "stopped before it was started"
    return RUNNER_CLOSED
