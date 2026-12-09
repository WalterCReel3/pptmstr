"""
Linked git worktrees: what a directory is, where a new one goes, making one, and
listing them.

``planning/2026-10-07-a-session-can-run-in-its-own-worktree.md`` is the record, and
its "Git traps to design for" table is why the shapes below are what they are. That
pptmstr runs git itself, rather than handing the CLI ``--worktree``, is the lead's
proposal there (R3) and the operator has not ratified it; the placement is the
operator's decision D4. The launcher is the one caller: ``ui/launcher`` reads a
checkout on a worker, and ``app._launch`` makes the worktree off the draw thread and
the asyncio loop (``planning/2026-10-15-ui-rework.md`` W1-W7).

**Constraints on whoever does call it.** These functions run git unsandboxed, as the
operator, in the directory they are given, and git runs other programs.

- *Hooks, from a directory a session can write.* Every git call for a placement runs
  in ``Placement.run_in``, the checkout the request came from. A relative
  ``core.hooksPath`` is resolved against the working tree git is run in, so with
  ``core.hooksPath=.githooks`` and a request from a linked worktree ``W``, the hooks
  are the files in ``W/.githooks``, tracked or not. Measured on git 2.39.5, and
  pinned by ``tests/test_worktree.py``: ``reference-transaction`` there runs, with
  ``W`` as its directory, twice for ``git branch`` and three times for the
  ``update-ref -d`` after a failed add, and ``post-checkout`` there runs in the new
  worktree for a ``worktree add`` that succeeds. No write to
  ``config`` or to the git directory is needed, only a file in a tree the session
  owns. Running in ``main_root`` instead would read the operator's own hooks, at the
  cost of what a base of ``HEAD`` means (``Placement``). With no ``core.hooksPath``
  the hooks are the shared ``hooks/`` of the git directory, the operator's own
  programs, and ``worktree add`` runs them all the same.
- *Filters.* A checkout runs the ``smudge`` or ``process`` command of every filter
  ``.gitattributes`` names and ``config`` defines -- git-lfs is one -- and that
  command is an arbitrary program with the operator's network. Measured: a
  ``filter.<name>.smudge`` in the repository's ``config`` runs during ``create``.
- *The listing is not evidence.* ``list_worktrees`` reports paths git reads from
  files inside the git directory (``worktrees/<id>/gitdir``). The record's D2
  measured a contained session creating a file in another worktree's
  ``worktrees/<id>/`` (n=1); it did not try that directory's ``gitdir``, ``HEAD`` or
  ``index``. What git does with a rewritten ``gitdir`` is measured here (2.39.5,
  pinned by ``tests/test_worktree.py``): the path it names is the path listed, and
  an empty ``.git`` file there is enough for it to be listed as an ordinary
  worktree. A listed path is a claim about where a worktree is, not a directory the
  operator chose, and a caller must not treat it as trusted.
- *Which* ``config`` *is read is whatever the worktree's* ``.git`` *file names.*
  Measured on git 2.39.5, and pinned by ``tests/test_worktree.py``: that one-line
  file is the only thing in a linked worktree saying which repository it belongs to,
  git reads the admin directory it names without asking anything of that directory's
  ``gitdir`` backlink, and leaves the backlink as it found it. So a session that can
  write its own worktree can aim it at another repository's admin directory, or at a
  repository it built, and ``git branch`` and ``worktree add`` then run under that
  repository's ``config`` -- a ``reference-transaction`` hook named by a decoy's
  ``core.hooksPath`` runs for both. ``LinkedWorktree.main_root`` is therefore a claim
  made by the directory asked about. ``detect`` refuses two shapes of it and no
  more: an admin directory whose backlink does not name the worktree, which is
  every repository the session did not author, and a main checkout inside the
  worktree. **A decoy outside the worktree that names it back is reported as**
  ``main_root``; nothing in the worktree says which repository is the real one, so
  a caller that runs git on the strength of ``main_root`` must hold it from
  somewhere a session cannot write. Unmeasured: whether a contained session can
  write the real admin directory's ``gitdir`` or ``commondir``.

So running any of this in a directory an autonomous session has written is running
the operator's git on that session's terms. A requested session's checkout is such a
directory and nobody typed it, so its git runs inside ``untrusted``, where a git child
can start no program its configuration names, or is not run. New Task's does not: the
operator typed the directory, which is the record's ground (R1) for running what it
configures.

**Blocking, and split the way ``tree.py`` and ``cli_version.py`` split.** The
subprocess sits behind six names -- ``detect``, ``list_worktrees``, ``uncommitted``,
``head_commit``, ``preflight`` and ``create`` -- and none of them may be called from the
reducer, a draw call or the asyncio loop. What is decided from git's answer is pure and
takes text: ``classify_checkout``, ``parse_worktree_list``, ``place``, ``placed_under``,
``collision``.

**Nothing here raises, and every answer says which thing happened.** An argument no
process can be started with -- a NUL, a lone surrogate -- is a child that could not be
run, which is a value like any other failure. git's exit codes do not partition its
failures (128 is "not a repository", "inside a git directory", "bare", "no such
directory" and "not a valid branch name" at once; 255 is "branch exists" and "bad
base" at once) and its messages follow the locale, so a mistake the operator can
correct is established by asking git a narrower question first -- a pre-flight -- and
comes back as its own variant. What no pre-flight anticipated comes back as
``GitFailed`` carrying git's own words, and is never folded into one of the named
ones.

**What this module will not do.**

- *Delete a worktree, ever*, or a branch it did not create in the same call (the
  record's D8 keeps removal an operator action). No ``remove``, no ``prune``, no ``gc``.
- *Fetch.* Every child runs with ``GIT_ALLOW_PROTOCOL`` empty, which denies every
  transport, so a checkout in a partial clone fails on its first missing object
  instead of contacting the promisor remote. That covers git itself and nothing git
  starts: a hook or a filter command (above) reaches the network as any program
  does, so "never fetches" is a property of this module's git and not of a call.
- *Choose a base.* ``create`` and ``preflight`` take ``base`` with no default; which
  ref to offer is the record's O1 and is the caller's to answer.
- *Pass* ``--worktree`` *to the CLI*: the record measured a host-made worktree plus the
  CLI's own nesting a second one under the main checkout.

**Why the branch is created by its own call and not by** ``worktree add -b``. Measured
on git 2.39.5, and pinned by ``tests/test_worktree.py``: ``add -b`` creates the branch
first, and when the add then fails -- the path exists, the parent is unwritable, the
path is missing but still registered -- the branch stays behind, so the retry dies on
"a branch named X already exists" and the first cause is gone. Cleaning that up after
``add -b`` means inferring ownership from "absent a moment ago, present now", which is
a guess with a window in it, and a wrong guess deletes somebody's branch. ``git branch``
exits zero only when this call created the ref, so ``create`` runs it and then
``worktree add <path> <branch>``, and removes the branch on a failed add only on that
evidence. Re-measured for the two-step form on 2.39.5: the same four failures leave the
branch and register nothing.

**A ref write stopped at its limit is an unknown, and is reported as one.** ``git
branch`` and ``update-ref -d`` both run the ``reference-transaction`` hook, and its
``committed`` phase comes after the ref is on disk: a hook that blocks there gets git
stopped at ``_REF_WRITE_TIMEOUT`` with the write already made (measured, 2.39.5). So
neither is evidence of anything. A stopped ``git branch`` is ``BranchTimedOut``, with
nothing deleted, and a stopped deletion says in ``kept`` that the branch may or may
not be gone.

**Why a failed add does not always remove the branch.** ``worktree add`` exits with a
``post-checkout`` hook's status. A hook that exits 3 produces a complete, registered
worktree with the branch checked out in it and an exit code of 3 (measured, 2.39.5).
``update-ref -d`` on that branch succeeds and leaves the worktree on a ref that no
longer exists, reporting "No commits yet". So ``create`` reads the registration after
a failure and reports ``AddFailedWorktreeLeft`` with everything intact, and deletes
only a branch no worktree has checked out.

**The deletion is compare-and-delete, of the ref itself.** ``update-ref --no-deref -d
refs/heads/<branch> <oid>`` with the object id the branch was created at: git refuses
it when the ref has moved, so a branch somebody has since pointed elsewhere is kept
and reported. ``--no-deref`` because without it a ref that has become symbolic is
followed and the branch it points at is the one deleted (measured, 2.39.5). With it
git compares the old value through the symbolic ref and deletes the symbolic ref, so
``create`` asks ``symbolic-ref`` first and keeps one it finds. git 2.39 has no single
command that both refuses a symbolic ref and compares a value, so between that
question and the deletion there is a window; what can be lost in it is a symbolic
ref somebody put at this call's branch name, and never the branch it points at.
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

__all__ = [
    "AddFailed",
    "AddFailedBranchLeft",
    "AddFailedPathHeld",
    "AddFailedWorktreeLeft",
    "AddTimedOut",
    "BaseNotACommit",
    "BranchExists",
    "BranchTimedOut",
    "Checkout",
    "Cleared",
    "CreateOutcome",
    "Created",
    "GitFailed",
    "InvalidBranch",
    "LinkedWorktree",
    "MainCheckout",
    "NotARepository",
    "NothingToName",
    "PathExists",
    "PathRegistered",
    "Placed",
    "Placement",
    "Refusal",
    "SlugTaken",
    "SlugUnjudged",
    "Unclassified",
    "WorktreeEntry",
    "classify_checkout",
    "collision",
    "create",
    "detect",
    "foreign_includes",
    "head_commit",
    "limit_refusal",
    "limit_unconfirmed",
    "list_worktrees",
    "parse_worktree_list",
    "place",
    "placed_under",
    "preflight",
    "resolve_base",
    "sanitised",
    "slug_for",
    "uncommitted",
    "untrusted",
]


# ---------------------------------------------------------------------------
# The child process
# ---------------------------------------------------------------------------

# The only `GIT_*` variables a child inherits. Every other one is dropped, whatever it
# is: a process started from a hook or from `rebase -x` carries GIT_INDEX_FILE,
# GIT_PREFIX and their kin, each of which redirects where a repository is looked for or
# what it is taken to contain, and git's own list of them (`rev-parse
# --local-env-vars`) grows and omits GIT_NAMESPACE. What is kept says how the
# operator's git is installed and configured, and nothing about which repository:
#
# - GIT_CONFIG_GLOBAL, GIT_CONFIG_SYSTEM, GIT_CONFIG_NOSYSTEM: which configuration
#   files are the operator's.
# - GIT_EXEC_PATH: where this git keeps its own subprograms.
# - GIT_CEILING_DIRECTORIES: a boundary the operator put on repository discovery.
#   Dropping it would find a repository they fenced off.
# - GIT_DISCOVERY_ACROSS_FILESYSTEM: the other half of that boundary, whether
#   discovery crosses a mount point. It names no repository either, and dropping it
#   would lose a checkout the operator's own git finds.
_KEPT_GIT_ENV = frozenset(
    {
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_SYSTEM",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_EXEC_PATH",
        "GIT_CEILING_DIRECTORIES",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    }
)

# A question git answers from the repository alone. Generous for the same reason
# `cli_version._DEFAULT_TIMEOUT` is: a cold cache must not read as a broken repository.
_QUERY_TIMEOUT = 10.0

# `worktree add` checks out every file and then runs the operator's `post-checkout`
# hook. The record measured 1.8 s for 20,000 files warm, and 2.09 s with a hook that
# sleeps two seconds.
_ADD_TIMEOUT = 120.0

# `git branch` and `update-ref -d` write one ref and run the `reference-transaction`
# hook. Its own name, and read when the call is made, because what such a call reports
# when it is stopped is this number.
_REF_WRITE_TIMEOUT = _QUERY_TIMEOUT


def _child_env() -> dict[str, str]:
    """
    The environment every git child runs in.

    ``LC_ALL=C`` so that the one message this module reads is in the language it is
    matched in, and ``LANGUAGE`` removed because gettext consults it ahead of the
    locale on some builds. No inherited ``GIT_*`` variable outside ``_KEPT_GIT_ENV``
    survives, so the directory argument is the only thing that says which repository,
    index and work tree are meant. An empty ``GIT_ALLOW_PROTOCOL`` allows no transport
    at all, and ``GIT_TERMINAL_PROMPT=0`` turns a credential prompt nobody can see into
    a failure.
    """
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "LANGUAGE" and (not k.startswith("GIT_") or k in _KEPT_GIT_ENV)
    }
    env["LC_ALL"] = "C"
    env["GIT_ALLOW_PROTOCOL"] = ""
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


@dataclass(frozen=True, slots=True)
class _Ran:
    """
    One git child, as it ended. ``returncode`` is None when there is no exit status to
    report -- git could not be started, or was stopped at the timeout -- and ``stderr``
    then holds this module's account of why.
    """

    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False


# Whether the git this thread runs is for a checkout nobody typed (``untrusted``).
_UNTRUSTED: ContextVar[bool] = ContextVar("pptmstr_worktree_untrusted", default=False)


@dataclass(slots=True)
class Untrusted:
    """
    What the git run inside one ``untrusted`` block met, for the caller to word its
    answer by. ``needed_filter`` is whether a child failed in git's own words for a
    filter this module had emptied -- ``smudge filter <name> failed`` or ``clean
    filter '<name>' failed``, measured on git 2.39.5 under ``LC_ALL=C`` -- so the
    checkout needs a program ``untrusted`` will not run. It is a reading of what
    failed, never a reason to run the call again without the emptying.

    ``unfilled`` is the checkout ``create`` ran in a worktree it had registered
    (``_filled``), when that checkout failed or was stopped: the worktree is there with
    the new branch in it, and the failure is the checkout's, not the add's. A caller
    that hands the outcome on in other words (``ui.launcher.make_worktree``) loses
    which step failed, and this keeps it.
    """

    needed_filter: bool = False
    unfilled: AddFailedWorktreeLeft | AddTimedOut | None = None


# The record of the ``untrusted`` block this thread is in, or None outside one.
_RECORD: ContextVar[Untrusted | None] = ContextVar("pptmstr_worktree_record", default=None)

# Every hook event githooks(5) documents, as git master names them (read 2026-12-07).
# From git 2.54 a configuration can run a command on any of them, through the shell,
# wherever ``core.hooksPath`` points: ``hook.<name>.command`` on each
# ``hook.<name>.event``.
_HOOK_EVENTS = (
    "applypatch-msg",
    "pre-applypatch",
    "post-applypatch",
    "pre-commit",
    "pre-merge-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "pre-rebase",
    "post-checkout",
    "post-merge",
    "pre-push",
    "pre-receive",
    "update",
    "proc-receive",
    "post-receive",
    "post-update",
    "reference-transaction",
    "receive-report",
    "push-to-checkout",
    "pre-auto-gc",
    "post-rewrite",
    "sendemail-validate",
    "fsmonitor-watchman",
    "p4-changelist",
    "p4-prepare-changelist",
    "p4-post-changelist",
    "p4-pre-submit",
    "post-index-change",
)

# What every untrusted child is run with, whatever its repository configures: no hook
# from any directory, no fsmonitor program, and none of the threads git starts of its
# own accord. On Linux a thread counts against ``RLIMIT_NPROC`` as a process does, so
# under ``_NO_CHILDREN`` git dies starting one. Measured on git 2.39.5 with 1,200 files:
# ``status`` dies "unable to create threaded lstat" by default (preload-index), and
# "unable to create load_index_extensions thread" for an index ``index.threads`` wrote;
# a checkout with ``checkout.workers`` above 1 dies "cannot fork() for
# checkout--worker". Command scope outranks the repository's values.
#
# ``hook.<event>.enabled=false`` is git's documented switch, from 2.55, for every hook of
# one event, the ones a configuration defines included; older git ignores the key. It is
# not relied on: a repository can make it a switch for one hook alone
# (``hooks_unconfirmed``), so the two children that run without the limit start only
# where a probe saw it hold.
_NO_PROGRAMS: tuple[tuple[str, str], ...] = (
    ("core.hooksPath", os.devnull),
    ("core.fsmonitor", "false"),
    ("core.preloadIndex", "false"),
    ("index.threads", "1"),
    ("checkout.workers", "1"),
    *((f"hook.{event}.enabled", "false") for event in _HOOK_EVENTS),
)

# The prefix every untrusted child starts behind: a Python that sets ``RLIMIT_NPROC``
# to 0, soft and hard, and executes git in its own place. Every program a configuration
# can name -- a filter, an fsmonitor, a hook -- is a process git starts, so whatever the
# configuration says at the moment the child reads it, none starts, and the child cannot
# raise the limit back. Measured on git 2.39.5: a ``clean``, ``smudge`` or ``process``
# filter that is not ``required`` is skipped ("cannot fork"), and one that is fails the
# call in git's own words (``failed_on_filter``). The limit is set in the child after
# ``fork``, by the program it executes, so nothing runs between ``fork`` and ``exec``
# in this threaded process. Python rather than ``prlimit``, which is util-linux and so
# Linux alone, at the cost of a Python start per child, tens of milliseconds; ``-I -S``
# so no environment variable, ``.pth`` file or site directory puts code in front of
# the call.
_NO_CHILDREN = (
    sys.executable,
    "-I",
    "-S",
    "-c",
    "import os,resource,sys; resource.setrlimit(resource.RLIMIT_NPROC,(0,0)); "
    "os.execvp(sys.argv[1],sys.argv[1:])",
)

# What ``limit_unconfirmed`` runs behind the prefix: exit 42 when a fork is refused with
# ``BlockingIOError``, which is EAGAIN, the refusal git's own children meet; 0 when the
# fork is allowed.
_FORK_PROBE = (
    "import os,sys\n"
    "try:\n"
    "    pid = os.fork()\n"
    "except BlockingIOError:\n"
    "    sys.exit(42)\n"
    "if pid == 0:\n"
    "    os._exit(0)\n"
    "os.waitpid(pid, 0)\n"
)
_FORK_REFUSED = 42

# A Python that starts and forks once takes tens of milliseconds (measured: up to 90 ms
# on a loaded host), so a probe still running at this is stuck, not slow.
_PROBE_TIMEOUT = 5.0

# The prefixes ``limit_unconfirmed`` has seen refuse a fork. Only that answer is kept.
_LIMIT_HELD: set[tuple[str, ...]] = set()


def limit_unconfirmed() -> str | None:
    """
    Why a child started behind ``_NO_CHILDREN`` was not seen to be refused a fork of
    its own, in a few words, or None when it was. **Blocking**: one Python child,
    asked until it answers None and then never again for that prefix.

    None only for ``_FORK_REFUSED``. A fork the child was allowed means
    ``RLIMIT_NPROC`` does not bind here -- root, a process with ``CAP_SYS_RESOURCE``
    or ``CAP_SYS_ADMIN``, a system that does not enforce it -- and is said apart from
    whatever kept the probe from answering, a timeout or a Python that cannot start,
    because only the second can pass. An answer other than None is not kept, so one
    that had a passing cause is asked again by the next call.

    The probe is Python and never a shell: bash retries a refused fork with sleeps of
    1, 2, 4 and 8 seconds before it gives up (measured: 15 s), so a shell probe would
    stall a worker wherever ``/bin/sh`` is bash.
    """
    prefix = _NO_CHILDREN
    if prefix in _LIMIT_HELD:
        return None
    try:
        probe = subprocess.run(
            [*prefix, sys.executable, "-I", "-S", "-c", _FORK_PROBE],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_PROBE_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"the check did not answer within {_PROBE_TIMEOUT:g} s"
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return f"the check could not be started: {exc}"
    if probe.returncode == 0:
        if os.geteuid() == 0:
            return "pptmstr runs as root, and the limit does not bind root"
        return "a process started under the limit could still start another"
    if probe.returncode != _FORK_REFUSED:
        return f"the check exited {probe.returncode}, not with the refused fork it looks for"
    _LIMIT_HELD.add(prefix)
    return None


def _limit_holds() -> bool:
    """
    Whether untrusted git may run here: ``limit_unconfirmed`` found nothing.
    """
    return limit_unconfirmed() is None


def limit_refusal(why: str) -> str:
    """
    What a request is told where ``limit_unconfirmed`` answered ``why``: that git was
    not run, the limit it is run under, and where the operator can start the session
    instead. Pure.
    """
    return (
        "git for a checkout an agent named is run only where its process can be kept from "
        "starting any program (a process limit of 0, RLIMIT_NPROC), and here that limit "
        f"could not be confirmed: {why} -- it does not hold for root, for a process with "
        "CAP_SYS_RESOURCE, or on a system that does not enforce it -- so git was not run; "
        "the operator can start this session from New Task"
    )


# What an untrusted call answers, unrun, where ``_limit_holds`` is false. The call does
# not ask the probe again for its words; a caller that wants them asks
# ``limit_unconfirmed`` before its first untrusted git (``app._limit_hold``).
_LIMIT_DOES_NOT_HOLD = limit_refusal("the check did not find a fork refused")

# The name of the hook ``hooks_unconfirmed`` plants, which no hook event has.
_PROBE_HOOK = "pptmstr-probe"

# Why ``hooks_unconfirmed`` refuses where the hook it planted ran.
_HOOKS_RUN = "this git runs hooks from config that pptmstr cannot switch off"

# The git versions, as ``git --version`` prints them, and the overrides, with which
# ``hooks_unconfirmed`` saw no planted hook run. Only that answer is kept.
_HOOKS_HELD: set[tuple[str, tuple[tuple[str, str], ...]]] = set()


def hooks_unconfirmed() -> str | None:
    """
    Why it is not confirmed that ``worktree add --no-checkout``, run as ``create`` runs
    it under ``untrusted`` (the overrides, and no ``_NO_CHILDREN``), runs no hook a
    repository's configuration defines, in a few words, or None when it is.
    **Blocking**: ``git --version``, and while no pass is kept for that version, five
    git children: four that make a scratch repository, and the add in it.

    **Why a probe and not the switch.** git 2.54 runs a hook a configuration defines
    whatever ``core.hooksPath`` says, and the add writes the new worktree's ``HEAD`` in
    a ref transaction, which runs ``reference-transaction``. 2.54 switches off only a
    hook it is told the name of, and the repository chooses the name. 2.55 adds
    ``hook.<event>.enabled`` (in ``_NO_PROGRAMS``), but a name the configuration has
    given a hook is not taken as an event: on git master (``hook.c``,
    ``is_friendly_name``, read 2026-12-07, not run) a repository that also sets
    ``hook.<event>.command`` or ``hook.<event>.parallel`` turns the switch into one for
    its hook of that name, and every other hook on the event runs. So the probe plants
    what such a repository would -- ``_PROBE_HOOK`` on every event in ``_HOOK_EVENTS``,
    its command writing a marker, and a hook named for every event -- and runs the add
    with the same overrides. None only for an add that exited 0 and left no marker: a
    git that has no such hooks, or one on which the switch held.

    A pass is kept for the version ``git --version`` printed, so a git upgraded under
    a running pptmstr is asked again; any other answer is not kept. The probe's answer
    is only as good as its scratch directory is pptmstr's alone: ``mkdtemp`` makes it
    0700, under a name nobody can know beforehand, in pptmstr's temporary directory.
    """
    env = _child_env()
    version = _run(["git", "--version"], env, _QUERY_TIMEOUT)
    held = (version.stdout.strip(), _NO_PROGRAMS)
    if version.returncode == 0 and held in _HOOKS_HELD:
        return None
    try:
        with tempfile.TemporaryDirectory(
            prefix="pptmstr-hooks-", ignore_cleanup_errors=True
        ) as scratch:
            why = _planted_hook_ran(scratch, dict(env, **_config_entries(list(_NO_PROGRAMS))))
    except OSError as exc:
        return f"the check could not write its scratch repository: {exc}"
    if why is None and version.returncode == 0:
        _HOOKS_HELD.add(held)
    return why


def _planted_hook_ran(scratch: str, env: dict[str, str]) -> str | None:
    """
    ``hooks_unconfirmed``'s run in ``scratch``: a repository with one commit on a
    branch, ``_planted`` added to its ``config`` only then, so that nothing before the
    add runs the planted hook, and the add of that branch, as ``create`` gives it.
    **Blocking.** Raises ``OSError`` for a ``config`` that cannot be written.
    """
    repo = os.path.join(scratch, "repo")
    marker = os.path.join(scratch, "ran")
    made = _run(["git", "init", "-q", repo], env, _QUERY_TIMEOUT)
    if made.returncode != 0:
        return f"the check could not make its scratch repository: {_words(made)}"
    tree = _run(["git", "-C", repo, "mktree"], env, _QUERY_TIMEOUT)
    if tree.returncode != 0:
        return f"the check could not make its scratch repository: {_words(tree)}"
    author = {
        f"GIT_{role}_{part}": value
        for role in ("AUTHOR", "COMMITTER")
        for part, value in (("NAME", "pptmstr"), ("EMAIL", "pptmstr@localhost"))
    }
    commit = _run(
        ["git", "-C", repo, "commit-tree", "--no-gpg-sign", "-m", "probe", tree.stdout.strip()],
        dict(env, **author),
        _QUERY_TIMEOUT,
    )
    if commit.returncode != 0:
        return f"the check could not make its scratch repository: {_words(commit)}"
    branch = _run(
        ["git", "-C", repo, "branch", "--no-track", "probe", commit.stdout.strip()],
        env,
        _QUERY_TIMEOUT,
    )
    if branch.returncode != 0:
        return f"the check could not make its scratch repository: {_words(branch)}"
    with open(os.path.join(repo, ".git", "config"), "a", encoding="utf-8") as config:
        config.write(_planted(marker))
    at = os.path.join(scratch, "worktree")
    added = _run(
        ["git", "-C", repo, "worktree", "add", "--no-checkout", "--", at, "probe"],
        env,
        _QUERY_TIMEOUT,
    )
    if os.path.lexists(marker):
        return _HOOKS_RUN
    if added.returncode != 0:
        return f"the check's own worktree add failed: {_words(added)}"
    return None


def _planted(marker: str) -> str:
    """
    What ``hooks_unconfirmed`` adds to its scratch repository's ``config``: the hook
    ``_PROBE_HOOK`` on every event in ``_HOOK_EVENTS``, whose command writes
    ``marker``, and a hook named for every event, with a ``command`` and a
    ``parallel``, the keys that make a name a hook's on git master. Pure.
    """
    command = _config_value(f": >{shlex.quote(marker)}")
    lines = ["", f'[hook "{_PROBE_HOOK}"]', f"\tcommand = {command}"]
    lines += [f"\tevent = {event}" for event in _HOOK_EVENTS]
    for event in _HOOK_EVENTS:
        lines += [f'[hook "{event}"]', f"\tcommand = {command}", "\tparallel = false"]
    return "\n".join(lines) + "\n"


def _config_value(text: str) -> str:
    """
    ``text`` as a double-quoted value in a git ``config`` file. Pure.
    """
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def hooks_refusal(why: str) -> str:
    """
    What ``worktree add --no-checkout`` and ``clone --no-checkout`` answer under
    ``untrusted``, unrun, where ``hooks_unconfirmed`` answered ``why``: that they run
    without the process limit and so only where no configured hook can run in them,
    and where the operator can start the session instead. The park asks the same
    question of a request that would make either, once every hold that reads the
    checkout has answered, and holds it in these words (``app._hooks_hold``), so the
    press meets this only where the answer changed since the park. Pure.
    """
    return (
        "git for a request's new worktree or clone has to start git itself, so it runs "
        "without the process limit, and it is run only where no hook a repository's "
        f"configuration defines can run in it; here {why}, so git was not run; the "
        "operator can start this session from New Task"
    )


# The configuration names that say a filter driver exists, as `git config --name-only`
# prints them: the section and variable lowercased, the driver's name as written.
_FILTER_KEYS = r"^filter\."

# The configuration names that bring another file in: `include.path` and every
# `includeIf.<condition>.path`, as git lowercases their sections.
_INCLUDE_KEYS = r"^include(if)?\."

# The scopes `git config --show-scope` gives the operator's own files, and every file
# they include, however deep: the only configuration an include may come from.
_OPERATOR_SCOPES = frozenset({"global", "system"})


@contextmanager
def untrusted() -> Iterator[Untrusted]:
    """
    Within it, every git child this module starts on this thread runs no program the
    repository's configuration names. For a checkout an agent's request named rather
    than one the operator typed: ``app`` enters it on the worker that reads or makes
    a requested session's worktree. New Task's own git -- the checkout the operator
    typed and the worktree it makes there -- runs outside it. One read runs under it
    outside a request as well: ``region.own_repository`` runs ``detect`` on pptmstr's
    own checkout under it the first time the process asks for pptmstr's own trees --
    New Task's screen or press, a spawn, or a request's park or release, whichever
    comes first -- and keeps any answer git gave, so it is asked again only after an
    ``Unclassified`` one.

    **Why it is needed.** The git calls a request makes run in the requester's
    checkout, unsandboxed, as the operator (the module docstring), and a contained
    session can write that checkout. Measured on git 2.39.5 against the request path
    (``tests/test_launch_requests_hooks.py`` pins each): with ``core.hooksPath`` set to
    a relative directory, ``reference-transaction`` and ``post-checkout`` there run
    from files the session wrote and never committed; a filter whose command is a
    relative path runs a program the session committed, with the new worktree as its
    directory; and through a rewritten ``.git`` file, a decoy repository's hooks and
    ``core.fsmonitor`` run. ``rev-parse`` and ``worktree list`` were not seen to run
    anything; they are covered all the same.

    **What it does.** Every child, the two listings below included, starts behind
    ``_NO_CHILDREN``, unable to start a process or a thread of its own, so no program
    its configuration names runs, whatever that configuration says at the moment the
    child reads it. That, and not the listing, is what stops a filter: a session can
    rewrite ``config`` between a listing and the call it was taken for. Where the
    limit is not seen to hold (``limit_unconfirmed``) no child is run at all and the
    call answers ``_LIMIT_DOES_NOT_HOLD``. Two children are started without it, because
    each must start git itself and neither checks anything out: ``worktree add
    --no-checkout`` (``create``, whose checkout is then its own child, under the
    limit) and ``clone --no-checkout`` (``clone_checkout``). Each is started only where
    ``hooks_unconfirmed`` planted a hook in a repository's configuration and saw such
    an add not run it; elsewhere it answers ``hooks_refusal``, unrun.

    Each child is also given, as ``GIT_CONFIG_COUNT`` entries, which git ranks with
    ``-c`` above every file: ``core.hooksPath`` at ``/dev/null``, ``core.fsmonitor``
    off, git's own threads off, and for every filter driver the configuration git
    reads in that directory defines, empty ``smudge``, ``clean`` and ``process``
    commands and ``required`` on. The drivers are listed by a ``git config`` child
    before each call, in the same directory. What the listing buys is wording: a
    checkout or ``status`` that needed a listed filter fails rather than writing the
    unfiltered bytes as if they were the file, so a request into a git-lfs checkout
    is refused, not launched (``Untrusted.needed_filter``). A listing that fails is
    the call's failure, in git's words, and the call is not run. Environment entries
    rather than ``-c`` because a driver's name may hold ``=``, which ``-c`` would
    split on.

    **An include from the repository's own configuration refuses the call.** The
    drivers are listed in the requester's checkout, and an ``includeIf`` can bring
    one in only for the new worktree -- ``onbranch:`` its branch, ``gitdir:`` its
    path -- so it is not in the listing and is not emptied. Measured on git 2.39.5
    through the request path (``tests/test_launch_requests_includeif.py`` pins
    each): a decoy repository's ``config`` with ``onbranch:<requested branch>``, and
    the main repository's with ``gitdir:**/worktrees/<branch>``, each ran a smudge
    on approve. So before anything else, every ``include.*`` and ``includeIf.*``
    entry is listed with its scope, and one whose scope is not ``global`` or
    ``system`` -- the operator's own files and what they include -- fails the call
    unrun, naming it. Only then is every file in play one the listing read. An
    include the operator keeps in a repository's ``config`` costs that checkout its
    requests; New Task is unaffected.

    **What it does not cover.** A driver an include in the operator's own
    configuration brings in only for the new worktree is not listed, so it is not
    made ``required``: it cannot start under the limit, and a checkout that needed it
    has those files unfiltered rather than refused. The two children started without
    the limit run with the overrides above, so with no hook from a directory and no
    fsmonitor, and with a hook a configuration defines only as far as
    ``hooks_unconfirmed`` saw it kept from running. The ``symbolic-ref`` that
    ``worktree add`` starts on git 2.39 inherits the overrides. The ``upload-pack``
    the clone starts does not: git takes the ``GIT_CONFIG_*`` entries out of its
    environment, starts it through ``/bin/sh``, and it reads the source's
    configuration (measured, 2.39.5). That it starts no program a request can name
    rests on the source being pptmstr's own repository, whose ``config`` a contained
    session cannot write, and on ``upload-pack`` running none: on 2.39.5, with a hook
    directory, an fsmonitor, a pack-objects hook, an alternate-refs command, an ssh
    command, a pager and filters in the source's ``config``, it ran none of them
    (measured). Neither
    child signs, diffs or opens an editor or a pager, and every child has no terminal
    and no transport but the ``file`` one ``clone_checkout`` allows its clone
    (``_child_env``).

    A context variable and not a parameter, so that ``ui/launcher``'s reads and
    ``make_worktree``, which New Task shares, run the same code under it. It is set
    per thread: ``asyncio.to_thread`` hands the worker a copy, so one entered on a
    worker ends with it and reaches nothing the caller starts later.

    It yields an ``Untrusted`` that the block's git fills in, so that a refusal
    which a filter or a failed checkout caused can be worded as one
    (``app._make_requested``).
    """
    record = Untrusted()
    token = _UNTRUSTED.set(True)
    held = _RECORD.set(record)
    try:
        yield record
    finally:
        _RECORD.reset(held)
        _UNTRUSTED.reset(token)


def _config_entries(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """``pairs`` as the ``GIT_CONFIG_COUNT`` variables that give them to a child."""
    entries = {"GIT_CONFIG_COUNT": str(len(pairs))}
    for i, (key, value) in enumerate(pairs):
        entries[f"GIT_CONFIG_KEY_{i}"] = key
        entries[f"GIT_CONFIG_VALUE_{i}"] = value
    return entries


def _filter_drivers(listed: str) -> tuple[str, ...]:
    """
    The driver names in ``git config --name-only -z --get-regexp ^filter\\.`` output,
    each once, in the order listed. A key with no driver name (``filter.x``) names
    none. Pure.
    """
    names: list[str] = []
    for key in listed.split("\0"):
        rest = key[len("filter.") :] if key.startswith("filter.") else ""
        name, dot, _ = rest.rpartition(".")
        if dot and name not in names:
            names.append(name)
    return tuple(names)


def foreign_includes(listed: str) -> tuple[str, ...] | None:
    """
    Each include in ``git config --show-scope --show-origin -z --get-regexp`` output
    that a scope outside ``_OPERATOR_SCOPES`` holds, as ``<key> = '<path>' in
    <origin>``, or None for output not in that shape. Pure.

    An entry is three NUL-ended fields, scope, origin and ``<key>\\n<value>``, measured
    on git 2.39.5; a scope git adds later is not the operator's, so it is foreign.
    """
    if not listed:
        return ()
    fields = listed.split("\0")
    if fields[-1] != "" or (len(fields) - 1) % 3:
        return None
    found: list[str] = []
    for i in range(0, len(fields) - 1, 3):
        scope, origin, entry = fields[i : i + 3]
        if scope not in _OPERATOR_SCOPES:
            key, _, value = entry.partition("\n")
            found.append(f"{key} = {value!r} in {origin.removeprefix('file:')}")
    return tuple(found)


def _refused_includes(found: tuple[str, ...]) -> _Ran:
    """The child ``_without_programs`` answers with in place of a call it refuses."""
    return _Ran(
        None,
        "",
        "your checkout's git configuration includes a file from the repository's own "
        f"configuration ({'; '.join(found)}); an include there can bring in a filter "
        "for the new worktree alone, which a request cannot list and empty beforehand, "
        "so nothing was launched; the operator can start this session from New Task",
    )


def _without_programs(
    directory: str, env: dict[str, str]
) -> tuple[dict[str, str], tuple[str, ...]] | _Ran:
    """
    ``env`` with ``untrusted``'s entries for a child in ``directory``, and the filter
    drivers they empty, or the child to answer the call with: a listing that failed,
    or ``_refused_includes`` for an include the operator's own files did not make.
    **Blocking**: two ``git config``, which read configuration, each behind
    ``_NO_CHILDREN`` as every untrusted child is.
    """
    base = dict(env, **_config_entries(list(_NO_PROGRAMS)))
    includes = _run(
        [
            *_NO_CHILDREN,
            "git",
            "-C",
            directory,
            "config",
            "--show-scope",
            "--show-origin",
            "-z",
            "--get-regexp",
            _INCLUDE_KEYS,
        ],
        base,
        _QUERY_TIMEOUT,
    )
    # 1 is "no such key", which is no include.
    if includes.returncode not in (0, 1):
        return includes
    found = foreign_includes(includes.stdout if includes.returncode == 0 else "")
    if found is None:
        return _Ran(None, "", "git's listing of its configuration's includes could not be read")
    if found:
        return _refused_includes(found)
    listed = _run(
        [
            *_NO_CHILDREN,
            "git",
            "-C",
            directory,
            "config",
            "--name-only",
            "-z",
            "--get-regexp",
            _FILTER_KEYS,
        ],
        base,
        _QUERY_TIMEOUT,
    )
    # 1 is "no such key", which is no driver.
    if listed.returncode not in (0, 1):
        return listed
    pairs = list(_NO_PROGRAMS)
    drivers = _filter_drivers(listed.stdout if listed.returncode == 0 else "")
    for name in drivers:
        pairs += [
            (f"filter.{name}.smudge", ""),
            (f"filter.{name}.clean", ""),
            (f"filter.{name}.process", ""),
            (f"filter.{name}.required", "true"),
        ]
    return dict(env, **_config_entries(pairs)), drivers


def failed_on_filter(stderr: str, drivers: tuple[str, ...]) -> bool:
    """
    Whether ``stderr`` is git failing on one of ``drivers``: ``<path>: smudge filter
    <name> failed`` or ``<path>: clean filter '<name>' failed``, git's ``convert.c``
    wording under ``LC_ALL=C``. Pure.
    """
    return any(
        f"smudge filter {name} failed" in stderr or f"clean filter '{name}' failed" in stderr
        for name in drivers
    )


def _git(
    directory: str,
    *args: str,
    timeout: float = _QUERY_TIMEOUT,
    protocols: str = "",
    starts_git: bool = False,
) -> _Ran:
    """
    Run ``git -C directory args``, under ``untrusted``'s limit and overrides when this
    thread is in it, and not at all there when the limit does not hold. **Blocking.**
    Never raises. A child that fails on a filter it was run without is noted on the
    block's ``Untrusted`` and answered as it failed.

    ``protocols`` is the ``GIT_ALLOW_PROTOCOL`` of this one child, none by default
    (``_child_env``): only ``clone_checkout`` names one, ``file``, for a source
    path it was handed by pptmstr's own location.

    ``starts_git`` runs this one child without ``_NO_CHILDREN``, for the two that
    must start git themselves and check nothing out (``untrusted``), and only where
    ``hooks_unconfirmed`` found nothing; elsewhere the call answers
    ``hooks_refusal``, unrun. Its listings are still limited, and are run before the
    probe is asked, so an include the repository's configuration holds, or a listing
    that fails, refuses the call in its own words and not the probe's.
    """
    env = _child_env()
    if protocols:
        env["GIT_ALLOW_PROTOCOL"] = protocols
    drivers: tuple[str, ...] = ()
    prefix: tuple[str, ...] = ()
    if _UNTRUSTED.get():
        if not _limit_holds():
            return _Ran(None, "", _LIMIT_DOES_NOT_HOLD)
        guarded = _without_programs(directory, env)
        if isinstance(guarded, _Ran):
            return guarded
        env, drivers = guarded
        if starts_git:
            why = hooks_unconfirmed()
            if why is not None:
                return _Ran(None, "", hooks_refusal(why))
        else:
            prefix = _NO_CHILDREN
    ran = _run([*prefix, "git", "-C", directory, *args], env, timeout)
    record = _RECORD.get()
    if record is not None and ran.returncode != 0 and failed_on_filter(ran.stderr, drivers):
        record.needed_filter = True
    return ran


def _run(argv: list[str], env: dict[str, str], timeout: float) -> _Ran:
    """
    Run one git child, behind the prefix ``argv`` starts with if any (``_git``).
    **Blocking.** Never raises.

    ``-C`` rather than the child's cwd, so a directory that does not exist is git's
    exit 128 with a sentence, and the only ``OSError`` left is the program ``argv``
    names being missing or not executable; behind ``_NO_CHILDREN`` a missing git is
    that Python's traceback and exit 1 instead. ``ValueError`` is an argument no
    process can be given: a NUL, or a lone surrogate, which has no encoding.

    **git's exit is what is waited for, and its output goes to files.** A hook that
    leaves a child running hands that child git's stdout and stderr. Read through
    pipes, the answer would not arrive until the child let go of them, and a command
    that had already succeeded would be reported as out of time; a file has no end to
    wait for. Whatever such a child writes after git has exited is not read.

    stdout is decoded the way the filesystem decodes names (``os.fsdecode``), because
    paths in it go back to the filesystem and a name that is not UTF-8 has to survive
    the round trip. stderr is only ever shown, so its bad bytes are replaced.
    """
    try:
        with (
            tempfile.TemporaryFile() as out,
            tempfile.TemporaryFile() as err,
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                env=env,
            ) as proc,
        ):
            try:
                returncode = proc.wait(timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return _Ran(None, "", f"did not finish within {timeout:g}s", timed_out=True)
            stdout = os.pread(out.fileno(), os.fstat(out.fileno()).st_size, 0)
            stderr = os.pread(err.fileno(), os.fstat(err.fileno()).st_size, 0)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return _Ran(None, "", f"git could not be run: {type(exc).__name__}: {exc}")
    return _Ran(returncode, os.fsdecode(stdout), stderr.decode("utf-8", errors="replace"))


def _words(ran: _Ran) -> str:
    """
    What a failed child said, as one line for an operator: its stderr without the
    progress line ``worktree add`` prints first, or its exit status when it said
    nothing.
    """
    lines = [ln.strip() for ln in ran.stderr.splitlines() if ln.strip()]
    said = [ln for ln in lines if not ln.startswith("Preparing worktree")]
    if said:
        return " ".join(said)
    return "(no output)" if ran.returncode is None else f"exit {ran.returncode}, no output"


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NotARepository:
    """
    git looked at the directory and every parent and found no repository, and none of
    the directories it looked in holds a ``.git`` entry.
    """


@dataclass(frozen=True, slots=True)
class MainCheckout:
    """
    The directory is in the main working tree of a repository whose git directory is
    that tree's own ``.git``. ``root`` is the top of the tree, which need not be the
    directory asked about.
    """

    root: str


@dataclass(frozen=True, slots=True)
class LinkedWorktree:
    """
    The directory is in a linked worktree. ``root`` is the top of that worktree and
    ``main_root`` the top of the main checkout whose git directory it shares.

    ``main_root`` **is a claim made by the directory asked about, not a defence.** It
    is read off the worktree's own ``.git`` file, which whoever can write the
    worktree can aim at a repository they built, and ``detect`` reports such a
    repository here when it sits outside the worktree and names it back. A caller
    that runs git on the strength of ``main_root`` holds it from somewhere a
    session cannot write (the module docstring, "Which config is read").
    """

    root: str
    main_root: str


@dataclass(frozen=True, slots=True)
class Unclassified:
    """
    git answered, or failed, in a way that is none of the three above. ``reason`` says
    what was seen, for the operator.

    This is where the arrangements land that the plain reading mislabels: a submodule,
    a bare repository and its worktrees, the inside of a git directory, a separated git
    directory, a broken ``gitdir:`` pointer, a path with a newline in it, a ``.git``
    git would not take as a repository, and a linked worktree whose main repository
    is one of those. A caller that needs "main" or
    "linked" to place a worktree has neither here, and that is the point -- none of
    these has a main checkout to name a worktree after.
    """

    reason: str


Checkout = NotARepository | MainCheckout | LinkedWorktree | Unclassified

_DETECT_ARGS = (
    "rev-parse",
    "--path-format=absolute",
    "--is-inside-work-tree",
    "--show-toplevel",
    "--git-dir",
    "--git-common-dir",
)

# The head of git's sentence for "no repository here or above", under LC_ALL=C. The
# remainder varies: "(or any of the parent directories): .git", or "(or any parent up
# to mount point /x)". A broken `gitdir:` pointer says "not a git repository: <path>"
# and is deliberately not matched.
_NO_REPOSITORY = "fatal: not a git repository (or any"


def classify_checkout(returncode: int | None, stdout: str, stderr: str) -> Checkout:
    """
    What ``git rev-parse`` with ``_DETECT_ARGS`` said about a directory. Pure.

    The plain reading is "git-dir equals git-common-dir means main, different means
    linked, and the shared root is the common dir's parent". Each rule below is a case
    the record measured that reading getting wrong.

    - **Exit 128 is three situations.** Not a repository prints nothing on stdout;
      inside a git directory and a bare repository both print ``false`` before the
      fatal, and this call cannot tell those two apart, so they share one reason that
      names both.
    - **Exit 128 with nothing on stdout is not always "no repository".** A ``.git``
      file pointing nowhere, a directory that does not exist and a repository git
      refuses on ownership all look the same by status and stdout. So the one sentence
      that means "nothing here or above" is matched, under a locale this module set.
      The match can only fail towards ``Unclassified`` with git's words in it.
    - **A submodule's git-dir equals its common dir**, and so does a repository made
      with ``--separate-git-dir``. A main checkout is therefore also required to have
      its git directory at ``<toplevel>/.git``.
    - **A bare repository's worktree has a common dir whose parent is not a
      checkout.** A linked worktree is required to hang off a common dir named
      ``.git``, under its ``worktrees/``. A bare repository that is itself named
      ``.git`` passes this test and is not distinguished.
    - **A path containing a newline** breaks the four-line answer, since ``rev-parse``
      has no NUL-separated form. Anything other than four lines of the expected kinds
      is unclassified.
    """
    if returncode is None:
        return Unclassified(stderr.strip() or "git could not be run")

    lines = stdout.split("\n")
    if lines and lines[-1] == "":
        lines.pop()

    if returncode == 128:
        if not lines and any(ln.startswith(_NO_REPOSITORY) for ln in stderr.splitlines()):
            return NotARepository()
        if lines == ["false"]:
            return Unclassified(
                "inside a git directory or a bare repository; this is not a working tree"
            )
        first = stderr.strip().splitlines()
        return Unclassified(first[0] if first else "git exited 128 and said nothing")
    if returncode != 0:
        first = stderr.strip().splitlines()
        return Unclassified(first[0] if first else f"git exited {returncode} and said nothing")

    if len(lines) != 4 or not all(os.path.isabs(p) for p in lines[1:]):
        return Unclassified(
            "git's answer is not a flag and three absolute paths; "
            "a path with a newline in it reads this way"
        )
    inside, top, git_dir, common = lines
    if inside != "true":
        return Unclassified(f"git reports {top} is not a working tree")

    if git_dir == common:
        if git_dir == os.path.join(top, ".git"):
            return MainCheckout(top)
        return Unclassified(
            f"the git directory of {top} is {git_dir}, not its own .git: "
            "a submodule, or a repository with a separated git directory"
        )

    hangs_off_checkout = os.path.basename(common) == ".git" and os.path.dirname(
        git_dir
    ) == os.path.join(common, "worktrees")
    if not hangs_off_checkout:
        return Unclassified(
            f"{top} is a worktree of {common}, which is not the .git of a main checkout: "
            "a bare repository's worktree, or a submodule's"
        )
    return LinkedWorktree(root=top, main_root=os.path.dirname(common))


def _passed_over(directory: str, answered_for: str | None) -> str | None:
    """
    The nearest ``.git`` entry at or above ``directory`` that git's answer does not
    account for, or None. ``answered_for`` is the top of the working tree git
    answered with, whose own ``.git`` is the one it accepted, and None when git found
    no repository.

    The walk covers the directories git's discovery looks in: upwards from the
    directory, stopping where ``GIT_CEILING_DIRECTORIES`` stops git -- a listed
    directory is not looked in when the walk started below it -- because the child
    keeps that variable and an entry git was fenced off from is not one it passed
    over. Otherwise to the filesystem root, since every directory on the way is one
    whose ``.git`` git would have used had it been sound. git also stops at a mount
    point, unless ``GIT_DISCOVERY_ACROSS_FILESYSTEM`` says otherwise, and this does
    not, so an entry above a mount point is reported although git never saw it: the
    error is towards ``Unclassified``, and ``detect`` words that answer for both.
    """
    try:
        here = os.path.realpath(directory)
        fences = {
            os.path.realpath(fence)
            for fence in os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep)
            if os.path.isabs(fence)
        }
    except (OSError, ValueError):
        return None
    started = here
    while here != answered_for and (here == started or here not in fences):
        entry = os.path.join(here, ".git")
        if os.path.lexists(entry):
            return entry
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    return None


# A backlink is one path. Read to a bound because the file may be one a session
# wrote: PATH_MAX is 4096 on Linux, and this is room for that and its newline.
_BACKLINK_LIMIT = 8192


def _backlink(admin: str) -> str | None:
    """
    The path a worktree's admin directory names in its ``gitdir`` file -- where git
    recorded that worktree's ``.git`` to be -- or None when there is no such file to
    read. A relative one is against the admin directory, as git reads it.

    **Opened without blocking and read only if it is a regular file.** The admin
    directory is whatever the worktree's pointer named, so this file may be a
    session's, and a FIFO there would hold an ordinary open for as long as nobody
    wrote to it.
    """
    try:
        fd = os.open(os.path.join(admin, "gitdir"), os.O_RDONLY | os.O_NONBLOCK)
    except (OSError, ValueError):
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        raw = os.read(fd, _BACKLINK_LIMIT + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    named = os.fsdecode(raw).rstrip("\r\n")
    if not named or len(raw) > _BACKLINK_LIMIT or "\0" in named:
        return None
    return os.path.normpath(os.path.join(admin, named))


def _same_entry(one: str, other: str) -> bool:
    """
    Whether two paths name the same directory entry: the same name in the same
    resolved directory. The last component is deliberately not resolved, so a
    symlink to an entry is not that entry.
    """
    try:
        return os.path.basename(one) == os.path.basename(other) and os.path.realpath(
            os.path.dirname(one)
        ) == os.path.realpath(os.path.dirname(other))
    except (OSError, ValueError):
        return False


def _lies_inside(path: str, directory: str) -> bool:
    """
    Whether ``path`` is ``directory`` or below it, both resolved. A path that cannot be
    resolved is inside: a no is the answer that costs containment.
    """
    try:
        inner, outer = os.path.realpath(path), os.path.realpath(directory)
        return os.path.commonpath([inner, outer]) == outer
    except (OSError, RuntimeError, ValueError):
        return True


def detect(directory: str, *, timeout: float = _QUERY_TIMEOUT) -> Checkout:
    """
    What ``directory`` is to git. **Blocking**: one child process, a second for a
    linked worktree, and a look at the disk for a ``.git`` git did not use.

    The record measured 3-4 ms warm; a cold cache was not measured.

    **git passes over a** ``.git`` **it cannot read as a repository** -- an empty
    directory, one whose ``HEAD`` is not a ref -- and carries on to the parent, with
    no word about it. So a damaged repository with nothing above it gets the same
    sentence as a plain directory, and one inside another checkout is answered for as
    part of that checkout (both measured, 2.39.5). The record measured a contained
    session rewriting a repository's ``HEAD``, and "not a repository" is the answer
    with the fewest rules attached. Neither answer is passed on when a ``.git`` entry
    sits between the directory and whatever git answered with: that is
    ``Unclassified``, naming the entry. A sound ``.git`` above a mount point git
    stopped at is found the same way and gets the same answer, so the reason given
    offers both.

    **git answers for a linked worktree without reading the main repository's**
    ``HEAD`` (measured, 2.39.5): the worktree's own admin directory is what it
    validates, and ``git branch`` and ``worktree add`` go on working from it. So
    ``main_root`` is asked about as well, by the same question, and a linked worktree
    whose main checkout git does not answer for as a main checkout at that path is
    ``Unclassified``. That is git's judgement of the main repository and not a second
    walk: no ``.git`` is looked for around ``main_root``.

    **Nor does git ask whether the repository names the worktree back** (measured,
    2.39.5): it follows the worktree's ``.git`` file to whatever admin directory that
    names. So the admin directory's ``gitdir`` is read here, and a linked worktree it
    does not name is ``Unclassified`` -- a worktree moved without ``git worktree
    repair`` reads this way, and so does a pointer rewritten to another repository's
    worktree. And a main checkout that lies inside the worktree is ``Unclassified``
    whatever it names, because ``place`` would put a new worktree inside the one the
    request came from.

    Neither makes ``main_root`` evidence. A repository built to name the worktree
    back, anywhere outside it, passes all of this (the module docstring, "Which
    config is read").
    """
    ran = _git(directory, *_DETECT_ARGS, timeout=timeout)
    answer = classify_checkout(ran.returncode, ran.stdout, ran.stderr)
    if isinstance(answer, Unclassified):
        return answer
    answered_for = None if isinstance(answer, NotARepository) else answer.root
    entry = _passed_over(directory, answered_for)
    if entry is not None and answered_for is None:
        return Unclassified(
            f"git finds no repository, and {entry} exists: "
            "a damaged or empty git directory reads this way, and so does a sound one "
            "above a mount point with GIT_DISCOVERY_ACROSS_FILESYSTEM unset"
        )
    if entry is not None:
        return Unclassified(
            f"git answers for {answered_for}, and {entry} is nearer: "
            "a damaged or empty git directory is passed over this way"
        )
    if isinstance(answer, LinkedWorktree):
        if _lies_inside(answer.main_root, answer.root):
            return Unclassified(
                f"{answer.root} is a worktree of {answer.main_root}, which lies inside it "
                "or cannot be resolved: a worktree placed beside that checkout could be "
                "inside this one"
            )
        # The third line of the answer `classify_checkout` has just accepted.
        admin = ran.stdout.split("\n")[2]
        backlink = os.path.join(admin, "gitdir")
        named = _backlink(admin)
        if named is None or not _same_entry(named, os.path.join(answer.root, ".git")):
            return Unclassified(
                f"{answer.root} is a worktree of {answer.main_root}, whose record of it, "
                f"{backlink}, "
                + ("is not a file naming a path" if named is None else f"names {named}")
                + ": a worktree moved without `git worktree repair` reads this way, and "
                "so does a .git file rewritten to point at another repository"
            )
        main = _git(answer.main_root, *_DETECT_ARGS, timeout=timeout)
        if classify_checkout(main.returncode, main.stdout, main.stderr) != MainCheckout(
            answer.main_root
        ):
            return Unclassified(
                f"{answer.root} is a worktree of {answer.main_root}, "
                "which git does not read as a main checkout: "
                f"{_words(main) if main.returncode != 0 else 'it answers for something else'}"
            )
    return answer


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorktreeEntry:
    """
    One record of ``git worktree list --porcelain``.

    ``branch`` is the full ref as git prints it (``refs/heads/feat``), and is None for
    a detached ``HEAD`` and for a bare main entry. ``head`` is None only for a bare
    entry.

    ``locked`` and ``prunable`` are None when the worktree is neither, and otherwise
    the reason git gives -- the empty string for a lock taken without one. One field
    each, so "locked" and "why" cannot disagree.
    """

    path: str
    head: str | None = None
    branch: str | None = None
    detached: bool = False
    bare: bool = False
    locked: str | None = None
    prunable: str | None = None


def parse_worktree_list(text: str) -> tuple[WorktreeEntry, ...]:
    """
    The records in the output of ``git worktree list --porcelain -z``. Pure and total.

    With ``-z`` each attribute ends in NUL and each record in a second NUL, and nothing
    is quoted, so a path or a lock reason holding a newline arrives as itself. That is
    the reason for ``-z``: the line form cannot carry such a path.

    An attribute is a label, then optionally a space and a value. A label this does not
    know is skipped, so a newer git that reports more still parses. A record with no
    ``worktree`` attribute is not a worktree and is dropped.
    """
    entries: list[WorktreeEntry] = []
    fields: dict[str, str] = {}

    def close() -> None:
        if "worktree" in fields:
            entries.append(
                WorktreeEntry(
                    path=fields["worktree"],
                    head=fields.get("HEAD"),
                    branch=fields.get("branch"),
                    detached="detached" in fields,
                    bare="bare" in fields,
                    locked=fields.get("locked"),
                    prunable=fields.get("prunable"),
                )
            )
        fields.clear()

    for attribute in text.split("\0"):
        if not attribute:
            close()
            continue
        label, _, value = attribute.partition(" ")
        fields[label] = value
    close()
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class GitFailed:
    """
    A git call ended in a way no pre-flight names. ``step`` is the subcommand,
    ``returncode`` its exit status or None when it never produced one, and ``detail``
    git's own words.

    The catch-all, and deliberately not a refusal: nothing here says the operator made
    a mistake, only that git did not do what was asked.
    """

    step: str
    returncode: int | None
    detail: str


def list_worktrees(
    directory: str, *, timeout: float = _QUERY_TIMEOUT
) -> tuple[WorktreeEntry, ...] | GitFailed:
    """
    Every worktree of the repository ``directory`` belongs to, main first. **Blocking.**

    Every one: the operator's own and any made by hand as well as any ``create`` made.
    No branch prefix or marker is imposed, so nothing in a record says which is which.

    Read from git each time and kept nowhere: an index written by this application
    would have this application's failure modes (the record's "Clean up", after
    ``2026-08-31`` D1). ``-z`` needs git 2.36; an older git exits with a usage error,
    which comes back as ``GitFailed``.
    """
    ran = _git(directory, "worktree", "list", "--porcelain", "-z", timeout=timeout)
    if ran.returncode != 0:
        return GitFailed("worktree list", ran.returncode, _words(ran))
    return parse_worktree_list(ran.stdout)


def uncommitted(directory: str, *, timeout: float = _QUERY_TIMEOUT) -> bool | GitFailed:
    """
    Whether the working tree ``directory`` is in has a change to a tracked file,
    staged or not: what a worktree made from its ``HEAD`` would leave behind.
    **Blocking.**

    ``--untracked-files=no`` because an untracked file is never in such a worktree
    either way, so there is nothing to commit before one is made, and it is not a
    reason to hold a launch. It also overrides a ``status.showUntrackedFiles`` the
    repository's ``config`` sets. ``status`` hashes no untracked file, with or
    without the switch, so it changes which ``clean`` filters run not at all.

    ``--no-optional-locks`` because a plain ``status`` refreshes the index and writes
    it back, and this is a question about the operator's checkout, not a change to it.

    **Unlike** ``rev-parse`` **and** ``worktree list``, ``status`` **runs programs the
    repository's** ``config`` **names**, and no kind of checkout makes that config
    trusted: a linked worktree's ``.git`` can name a repository a session built (the
    module docstring, "Which config is read"), and a main checkout can be a repository
    a session ``git init``-ed. Measured on git 2.39.5, and pinned by
    ``tests/test_worktree.py``: ``core.fsmonitor`` runs, which ``-c
    core.fsmonitor=false`` stops; the ``clean`` filter of a stat-dirty file runs, in a
    linked worktree aimed at a decoy and in a plain main checkout alike, and no switch
    stops it -- a filter's name is the repository's choice. Nor does any question
    short of ``status`` avoid it: ``diff-files`` hashes, and so filters, an entry the
    index records as racily clean, which takes nothing but the index file's mtime;
    ``ls-files --modified`` filters a stat-dirty one. ``diff-index --cached`` and
    ``ls-files --others`` run no filter and do not answer for modified files.

    ``--ignore-submodules=dirty`` because ``status`` otherwise runs ``status`` in
    every populated submodule, under that submodule's own ``config`` -- measured: its
    ``clean`` filter runs, and with the switch git starts no child process at all
    (both pinned). ``dirty`` and not ``all``: a submodule's own changes go unread, and
    a staged or moved gitlink is still listed (measured; ``all`` hides that too).
    ``create`` does not recurse into submodules, so with the switch this reads no
    ``config`` file that ``create`` from the same directory would not. Not the same
    programs, though: this runs the ``clean`` filters the working tree's own
    ``.gitattributes`` choose, an untracked one included, where ``create`` runs the
    ``smudge`` filters the base commit's choose.

    **So for a checkout nobody typed it is asked only inside** ``untrusted``, whose
    child can start no program whatever the configuration says when it is read
    (``_NO_CHILDREN``). There it is asked at a request's park (``app._park_holds``),
    before the operator has seen the row, and again after the press. New Task asks
    it only once the operator has pressed launch, with the trust ``create`` already
    needs of ``directory`` (``ui/launcher``'s ``make_worktree``).
    """
    ran = _git(
        directory,
        "-c",
        "core.fsmonitor=false",
        "--no-optional-locks",
        "status",
        "--porcelain",
        "-z",
        "--untracked-files=no",
        "--ignore-submodules=dirty",
        timeout=timeout,
    )
    if ran.returncode != 0:
        return GitFailed("status", ran.returncode, _words(ran))
    return bool(ran.stdout)


def head_commit(
    directory: str, *, timeout: float = _QUERY_TIMEOUT
) -> str | BaseNotACommit | GitFailed:
    """
    The object id the ``HEAD`` of the working tree ``directory`` is in names, or
    ``BaseNotACommit`` when it names none -- a repository with no commits. **Blocking.**

    The same question ``preflight`` asks of a base, so a commit read here is one
    ``create`` takes as its base unchanged.
    """
    return _resolve_commit(directory, "HEAD", timeout=timeout)


def resolve_base(
    run_in: str, base: str, *, timeout: float = _QUERY_TIMEOUT
) -> str | BaseNotACommit | GitFailed:
    """
    The commit a branch or commit name ``base`` is, in the repository ``run_in`` is
    in, as an object id; ``BaseNotACommit`` when it is none. **Blocking.**

    ``preflight``'s question of a base, asked early so a request's base is pinned to
    the object id the operator sees. ``base`` is an agent's string: it reaches git
    only as one argument behind ``--end-of-options``.
    """
    return _resolve_commit(run_in, base, timeout=timeout)


def _resolve_commit(
    run_in: str, base: str, *, timeout: float = _QUERY_TIMEOUT
) -> str | BaseNotACommit | GitFailed:
    """``preflight``'s step 4: ``base`` as one commit's object id. **Blocking.**"""
    resolved = _git(
        run_in,
        "rev-parse",
        "--verify",
        "--quiet",
        "--end-of-options",
        f"{base}^{{commit}}",
        timeout=timeout,
    )
    if resolved.returncode == 1:
        return BaseNotACommit(base)
    if resolved.returncode != 0:
        return GitFailed("rev-parse", resolved.returncode, _words(resolved))
    commit = resolved.stdout.strip()
    if not _OBJECT_ID.fullmatch(commit):
        return BaseNotACommit(base)
    return commit


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """
    One entry of a commit's tree as ``git ls-tree -l`` lists it: ``mode`` as git
    spells it (``100644``, ``120000`` for a symbolic link, ``160000`` for a
    submodule), ``kind`` (``blob``, ``tree``, ``commit``), the object id, the size
    in bytes of a blob or None for anything else, and the path from the tree's root.
    """

    mode: str
    kind: str
    oid: str
    size: int | None
    path: str


def parse_tree_listing(text: str) -> tuple[TreeEntry, ...] | None:
    """
    The entries of ``git ls-tree -l -z`` output, or None when any record is not
    in its shape. Pure.
    """
    entries: list[TreeEntry] = []
    for record in text.split("\0"):
        if not record:
            continue
        meta, tab, path = record.partition("\t")
        fields = meta.split()
        if not tab or not path or len(fields) != 4:
            return None
        mode, kind, oid, size = fields
        if not _OBJECT_ID.fullmatch(oid):
            return None
        if size == "-":
            entries.append(TreeEntry(mode, kind, oid, None, path))
        elif size.isdigit():
            entries.append(TreeEntry(mode, kind, oid, int(size), path))
        else:
            return None
    return tuple(entries)


def tree_entries(
    run_in: str, commit: str, paths: tuple[str, ...], *, timeout: float = _QUERY_TIMEOUT
) -> tuple[TreeEntry, ...] | GitFailed:
    """
    Every entry of ``commit``'s tree at or under each of ``paths``, directories
    included (``-r -t``), read from the object database and never from a working
    tree. **Blocking**: one ``git ls-tree``, which writes nothing and runs no hook
    or filter.

    For a request's base (``app._measure_request``): what ``create`` would check
    out there, read before anything is checked out.
    """
    ran = _git(
        run_in,
        "ls-tree",
        "-r",
        "-t",
        "-l",
        "-z",
        "--full-tree",
        commit,
        "--",
        *(f":(literal){path}" for path in paths),
        timeout=timeout,
    )
    if ran.returncode != 0:
        return GitFailed("ls-tree", ran.returncode, _words(ran))
    entries = parse_tree_listing(ran.stdout)
    if entries is None:
        return GitFailed("ls-tree", ran.returncode, "its listing could not be read")
    return entries


def blob_bytes(run_in: str, oid: str, *, timeout: float = _QUERY_TIMEOUT) -> bytes | GitFailed:
    """
    The content of the blob ``oid``, exactly as stored. **Blocking**: one ``git
    cat-file blob``, which applies no filter and no ``textconv`` (neither is
    asked for).
    """
    if not _OBJECT_ID.fullmatch(oid):
        return GitFailed("cat-file", None, f"{oid!r} is not an object id")
    ran = _git(run_in, "cat-file", "blob", oid, timeout=timeout)
    if ran.returncode != 0:
        return GitFailed("cat-file", ran.returncode, _words(ran))
    return os.fsencode(ran.stdout)


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------

_NOT_SLUG = re.compile(r"[^A-Za-z0-9-]")
_NOT_ALNUM = re.compile(r"[^A-Za-z0-9]")


def slug_for(branch: str) -> str:
    """
    The directory name for a branch: every character outside ``[A-Za-z0-9-]`` becomes
    ``-``, and dashes at either end are dropped. Empty when nothing is left.

    The CLI's own transcript-directory sanitiser applied early, so the name on disk is
    already the name it would be given. Many branches share a slug (``feat/x``,
    ``feat.x``, ``feat_x``); ``collision`` and the path check in ``preflight`` are what
    notice.
    """
    return _NOT_SLUG.sub("-", branch).strip("-")


def sanitised(path: str) -> str:
    """
    ``path`` as the CLI and the SDK name its transcript directory: every character
    that is not an ASCII letter or digit becomes ``-``.

    Reproduced from ``claude_agent_sdk._internal.sessions._sanitize_path`` because that
    name is private. Up to ``_SLUG_LIMIT`` characters this is the directory's name, and
    two paths that agree here share a transcript directory, which is the fact
    uniqueness is judged on. Past it the name is the first ``_SLUG_LIMIT`` characters
    of this and a hash of the path, and the hash is not reproduced: the SDK's own
    ``_find_project_dir`` records that the CLI and the SDK compute different ones, and
    finds a long path's directory by that prefix alone. ``collision`` is what treats
    the two lengths differently. tests/test_worktree.py holds this and the SDK's
    together.
    """
    return _NOT_ALNUM.sub("-", path)


# ``claude_agent_sdk._internal.sessions.MAX_SANITIZED_LENGTH``: the longest sanitised
# path that is a transcript directory's whole name.
_SLUG_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Placement:
    """
    Where a new worktree for ``branch`` goes, and where git is run to make it.

    ``run_in`` is the top of the checkout the request came from, and it is where every
    git call for this placement runs. Refs are shared by every worktree of a
    repository and ``HEAD`` is not, so a base of ``HEAD`` means the launching
    checkout's -- the same reading ``scripts/worktree.py`` gives it.
    """

    run_in: str
    main_root: str
    branch: str
    path: str


@dataclass(frozen=True, slots=True)
class NothingToName:
    """
    The branch name has no letter or digit in it, so there is no directory name to
    make from it.
    """

    branch: str


Placed = Placement | NothingToName


def place(
    checkout: MainCheckout | LinkedWorktree, branch: str, *, home: str | None = None
) -> Placed:
    """
    The directory a worktree for ``branch`` goes in. No filesystem, no git; ``home``
    is the user's, from the environment, when it is not given.

    ``<home>/.pptmstr/worktrees/<repository's directory name>/<slug>`` -- outside
    every repository, under one home for all of them (D4), from whichever of its
    worktrees the request came. The answer is final as text before anything exists
    on disk, which is what lets a launch resolve its cwd from it ahead of the
    directory being made.

    "The repository" is whatever ``checkout`` says it is. For a ``LinkedWorktree``
    that is ``main_root``, a claim made by the directory that was asked about and
    not a defence: the name is the name of the repository the worktree's ``.git``
    file names, and ``Placement.main_root`` carries the same claim on. Nothing here
    can tell that repository from the one the operator means.

    Two repositories with one directory name share ``<repository>``, so a branch of
    each with one slug is one path. Whether the directory is free is not asked here;
    that needs the disk and the worktree list, and is ``preflight``'s, which refuses
    a path that exists.
    """
    slug = slug_for(branch)
    if not slug:
        return NothingToName(branch)
    main_root = checkout.root if isinstance(checkout, MainCheckout) else checkout.main_root
    path = os.path.join(placed_under(checkout, home=home), slug)
    return Placement(run_in=checkout.root, main_root=main_root, branch=branch, path=path)


def placed_under(checkout: MainCheckout | LinkedWorktree, *, home: str | None = None) -> str:
    """
    The directory every worktree ``place`` places for ``checkout`` is in, whatever
    the branch: ``<home>/.pptmstr/worktrees/<repository's directory name>``. No
    filesystem, no git.
    """
    main_root = checkout.root if isinstance(checkout, MainCheckout) else checkout.main_root
    base = os.path.expanduser("~") if home is None else home
    return os.path.join(base, ".pptmstr", "worktrees", os.path.basename(main_root))


@dataclass(frozen=True, slots=True)
class PathRegistered:
    """
    git already has a worktree registered at exactly this path. ``missing`` is true
    when the directory itself is gone, which is the case a check of the disk alone
    cannot see.

    From ``collision``, which has only the listing, ``missing`` is whether git calls
    the entry prunable -- and git never calls a locked one that, so a locked worktree
    whose directory is gone reads as present there. From ``preflight`` it is the
    disk's answer.
    """

    path: str
    missing: bool


@dataclass(frozen=True, slots=True)
class SlugTaken:
    """
    A different worktree of this repository, at ``other``, sanitises to the same
    transcript directory as ``path``. Sessions in the two would share transcripts and
    briefs.
    """

    path: str
    other: str


@dataclass(frozen=True, slots=True)
class SlugUnjudged:
    """
    ``path`` and a different worktree of this repository, at ``other``, both sanitise
    to more than ``_SLUG_LIMIT`` characters and agree on the first ``_SLUG_LIMIT``.
    Whether sessions in the two would share transcripts is not something this module
    can say.

    Their transcript directories are that shared prefix and a hash each. The hashes
    are the CLI's, which this module does not compute, and the SDK looks a long path's
    directory up by the prefix when its own hash names nothing -- which either
    directory satisfies.
    """

    path: str
    other: str


def collision(
    placement: Placement, entries: tuple[WorktreeEntry, ...]
) -> PathRegistered | SlugTaken | SlugUnjudged | None:
    """
    Whether a registered worktree already has ``placement``'s path, or its sanitised
    form. Pure: paths are compared as text, so a caller holding a path with a symlink
    in it resolves it first (``preflight`` does), because git lists resolved ones.

    Uniqueness is judged on the sanitised form because that is what names the
    transcript directory: ``…/repo-worktrees/feat_x``, made by hand, and
    ``…/repo-worktrees/feat-x`` are different directories and one transcript slug. Only
    worktrees of this repository are known here; a directory that is not one and
    happens to sanitise the same is not seen.

    The sanitised form is the whole name only up to ``_SLUG_LIMIT`` characters
    (``sanitised``). Two forms both past it are ``SlugUnjudged`` when they share the
    prefix and distinct when they do not; one past it and one within it never name the
    same directory, the longer name being the longer.
    """
    for entry in entries:
        if entry.path == placement.path:
            return PathRegistered(placement.path, missing=entry.prunable is not None)
    wanted = sanitised(placement.path)
    for entry in entries:
        theirs = sanitised(entry.path)
        if len(wanted) > _SLUG_LIMIT and len(theirs) > _SLUG_LIMIT:
            if theirs[:_SLUG_LIMIT] == wanted[:_SLUG_LIMIT]:
                return SlugUnjudged(placement.path, entry.path)
        elif theirs == wanted:
            return SlugTaken(placement.path, entry.path)
    return None


# ---------------------------------------------------------------------------
# Pre-flight and creation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InvalidBranch:
    """
    git will not take ``branch`` as a branch name. ``would_be`` is the name git would
    have used instead when it accepted the text and read it as something else --
    ``@{-1}`` names the previously checked-out branch -- and None when it rejected it
    outright.
    """

    branch: str
    would_be: str | None


@dataclass(frozen=True, slots=True)
class BranchExists:
    """
    ``refs/heads/<branch>`` is already there, as a branch or as a symbolic ref --
    including a symbolic ref whose target does not exist, which ``git branch`` would
    write through to create the target. This module only makes new branches.
    """

    branch: str


@dataclass(frozen=True, slots=True)
class BaseNotACommit:
    """
    ``base`` does not name a commit in this repository: no such ref, a ref to
    something that is not one, or text git reads as something other than one object
    (``^main``).
    """

    base: str


@dataclass(frozen=True, slots=True)
class PathExists:
    """
    Something is already at the target path -- a file, a directory, a dangling link.
    An empty directory counts: git would accept one, and whose it is is not known.
    """

    path: str


Refusal = (
    InvalidBranch
    | BranchExists
    | BaseNotACommit
    | PathExists
    | PathRegistered
    | SlugTaken
    | SlugUnjudged
)


@dataclass(frozen=True, slots=True)
class Cleared:
    """
    Every pre-flight passed. ``commit`` is the object id ``base`` resolved to, and is
    what the branch is created at.
    """

    commit: str


_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


# A name `check-ref-format --branch` takes in any directory git can enter. It is the
# control that separates "this name is refused" from "nothing is answered here".
_CONTROL_BRANCH = "x"

# git's exit status for a `die()`: what `check-ref-format --branch` exits with for a
# name it refuses, and what git exits with for a directory it cannot enter.
_DIED = 128


def _as_listed(run_in: str, path: str) -> str:
    """
    ``path`` as ``git worktree list`` prints it once a worktree is there: absolute,
    taken from the directory git runs in, with its symlinks followed. A path the
    filesystem cannot resolve is returned as given, which matches no entry.
    """
    try:
        return os.path.realpath(os.path.join(run_in, path))
    except (OSError, ValueError):
        return path


def preflight(placement: Placement, base: str) -> Cleared | Refusal | GitFailed:
    """
    Ask git the questions whose answers a failed ``worktree add`` would blur.
    **Blocking**: five child processes and one look at the disk.

    In order, each with its own answer:

    1. ``check-ref-format --branch`` -- is the name one git accepts, *and* does git
       read it as that name. The second half is why stdout is compared: the command
       expands ``@{-1}`` to another branch and exits zero. A refused name and a
       directory git cannot enter both exit 128, so that exit is followed by the same
       question about ``_CONTROL_BRANCH``: only when that one passes was it the name.
       Any other ending -- a child killed by a signal has a negative status -- is no
       answer about the name, and is ``GitFailed`` without the control.
    2. ``show-ref --verify refs/heads/<branch>`` -- exit 0 is exists, 1 is absent.
    3. ``symbolic-ref -q refs/heads/<branch>`` -- exit 0 is a symbolic ref, 1 is not
       one. A symbolic ref whose target is missing is absent to ``show-ref``, and
       ``git branch`` creates the *target* through it.
    4. ``rev-parse --verify --end-of-options <base>^{commit}`` -- exit 1 is "no such
       commit", and so is exit 0 with anything but one object id (``^main`` prints a
       negated one). ``--end-of-options`` because a base that starts with a dash is
       otherwise read as an option, and some of those die with exit 128
       (``--path-format=x``, measured on 2.39.5): behind it such a base is a revision
       that does not exist. A git too old to know the flag answers exit 1 for every
       base; ``list_worktrees`` already needs a newer one than that.
    5. Nothing at the path. ``lexists``, so a dangling symlink is something.
    6. No registered worktree with this path or its sanitised form (``collision``),
       the path compared as git lists it (``_as_listed``). A worktree whose directory
       was deleted is still registered, and git refuses its path while the disk says
       it is free.

    A pass is a statement about the moment it was taken. ``create`` runs this itself;
    a caller that pre-flights early to show a refusal sooner still has to read
    ``create``'s outcome.
    """
    run_in, branch = placement.run_in, placement.branch

    named = _git(run_in, "check-ref-format", "--branch", branch)
    if named.returncode is None:
        return GitFailed("check-ref-format", None, _words(named))
    if named.returncode == _DIED:
        control = _git(run_in, "check-ref-format", "--branch", _CONTROL_BRANCH)
        if control.returncode != 0:
            return GitFailed("check-ref-format", named.returncode, _words(named))
        return InvalidBranch(branch, would_be=None)
    if named.returncode != 0:
        return GitFailed("check-ref-format", named.returncode, _words(named))
    read_as = named.stdout.removesuffix("\n")
    if read_as != branch:
        return InvalidBranch(branch, would_be=read_as)

    ref = f"refs/heads/{branch}"
    known = _git(run_in, "show-ref", "--verify", "--quiet", ref)
    if known.returncode == 0:
        return BranchExists(branch)
    if known.returncode != 1:
        return GitFailed("show-ref", known.returncode, _words(known))
    symbolic = _git(run_in, "symbolic-ref", "-q", ref)
    if symbolic.returncode == 0:
        return BranchExists(branch)
    if symbolic.returncode != 1:
        return GitFailed("symbolic-ref", symbolic.returncode, _words(symbolic))

    commit = _resolve_commit(run_in, base)
    if not isinstance(commit, str):
        return commit

    if os.path.lexists(os.path.join(run_in, placement.path)):
        return PathExists(placement.path)

    entries = list_worktrees(run_in)
    if isinstance(entries, GitFailed):
        return entries
    listed = replace(placement, path=_as_listed(run_in, placement.path))
    taken = collision(listed, entries)
    if isinstance(taken, PathRegistered):
        # Step 5 found nothing at the path, which the listing cannot say of a locked
        # entry.
        return PathRegistered(placement.path, missing=True)
    if taken is not None:
        return replace(taken, path=placement.path)
    return Cleared(commit)


@dataclass(frozen=True, slots=True)
class Created:
    """
    The worktree exists at ``path`` with the new ``branch`` checked out at ``commit``.
    """

    path: str
    branch: str
    commit: str


@dataclass(frozen=True, slots=True)
class AddFailed:
    """
    ``worktree add`` failed and nothing of this call remains: no worktree is
    registered at ``path``, and the branch this call created has been removed again.
    A retry meets the same cause, not a leftover.
    """

    path: str
    branch: str
    returncode: int | None
    detail: str


@dataclass(frozen=True, slots=True)
class AddFailedWorktreeLeft:
    """
    ``worktree add`` exited non-zero, or under ``untrusted`` the checkout that follows
    it did (``create``), **and the worktree is registered at** ``path`` with this
    call's branch checked out in it. Nothing was removed.

    The measured ways to get here: a ``post-checkout`` hook exiting non-zero, where
    the checkout is complete and the hook's status is the command's; and under
    ``untrusted`` a checkout that failed after ``worktree add --no-checkout`` had
    registered the worktree, a filter the checkout needed among the causes. Whether
    the tree is usable is not something this module can say, and it is not this
    module's to remove.
    """

    path: str
    branch: str
    commit: str
    returncode: int | None
    detail: str


@dataclass(frozen=True, slots=True)
class AddFailedPathHeld:
    """
    ``worktree add`` failed and a worktree is registered at ``path`` **that is not
    this call's**: it has ``held_by`` checked out -- a full ref, or None for a detached
    ``HEAD`` -- and not ``branch``. That tree is somebody else's and was not touched.

    ``kept`` says what became of the branch this call created: None when it was
    removed again, and otherwise why it is still there, in ``AddFailedBranchLeft``'s
    terms.

    Two branches with one slug arriving together get here: both pass the pre-flight,
    one add wins the directory, and the other finds it taken.
    """

    path: str
    branch: str
    held_by: str | None
    returncode: int | None
    detail: str
    kept: str | None


@dataclass(frozen=True, slots=True)
class AddFailedBranchLeft:
    """
    ``worktree add`` failed, no worktree is known to be at ``path``, and the branch
    this call created was not seen to go. ``detail`` is the add's failure and ``kept``
    is why: the registration could not be read, another worktree has it checked out,
    the name has become a symbolic ref, git refused the deletion because the ref had
    moved, or the deletion was stopped at its limit. In all but the last the branch is
    still there and a retry under the same name will meet ``BranchExists``; a stopped
    deletion may or may not have removed it, and ``kept`` says which case this is.
    """

    path: str
    branch: str
    returncode: int | None
    detail: str
    kept: str


@dataclass(frozen=True, slots=True)
class AddTimedOut:
    """
    ``worktree add`` was still running at ``seconds`` and was stopped. Nothing was
    cleaned up, on purpose.

    Stopping git does not stop the checkout it started: the record measured files
    still arriving a second after a ``kill -9``, with the entry left ``locked
    initializing`` -- which is also what a healthy add in flight looks like. So the
    branch and whatever is at ``path`` are in an unknown state, and both are left for
    the operator.

    ``seconds`` is the limit, and the call returns at it (measured: 2.03 s for a limit
    of 2). It is git's own exit that is timed, so a hook that leaves a process running
    and returns does not get here; a hook that itself runs past the limit does.
    """

    path: str
    branch: str
    seconds: float


@dataclass(frozen=True, slots=True)
class BranchTimedOut:
    """
    ``git branch`` was still running at ``seconds`` and was stopped, before any
    worktree was asked for. **The branch may be there**: git writes the ref and then
    runs the ``reference-transaction`` hook's ``committed`` phase, so a hook that
    blocks is stopped with the ref already on disk (measured, 2.39.5). Nothing was
    deleted, because a ref this call cannot show it created is not this call's to
    remove. A retry under the same name meets ``BranchExists`` when it is there.
    """

    branch: str
    seconds: float


CreateOutcome = (
    Created
    | Refusal
    | GitFailed
    | BranchTimedOut
    | AddFailed
    | AddFailedWorktreeLeft
    | AddFailedPathHeld
    | AddFailedBranchLeft
    | AddTimedOut
)


def create(placement: Placement, base: str, *, timeout: float = _ADD_TIMEOUT) -> CreateOutcome:
    """
    Make a linked worktree at ``placement.path`` on a new branch at ``base``.
    **Blocking**, for as long as a checkout and the operator's ``post-checkout`` hook
    take.

    ``base`` has no default. It is resolved to a commit once, by ``preflight``, and
    the branch is created at that object id: what was checked is what is used, and a
    remote-tracking base sets up no upstream -- which would be a write to the one
    ``config`` file every worktree shares, and the record measured those colliding.

    The sequence is ``preflight``, ``git branch --no-track <branch> <commit>``,
    ``git worktree add -- <path> <branch>``. The module docstring argues the two-step
    form. ``--`` in the add because the path is whatever the placement holds, and
    without it a path of ``--detach`` is a request for a detached worktree somewhere
    else. ``git branch`` needs none: the pre-flight has refused a name that starts
    with a dash, and the commit is an object id.

    **Under** ``untrusted`` **the checkout is a child of its own.** ``worktree add``
    checks out by starting ``git reset --hard`` in the new worktree, and it starts
    ``git symbolic-ref`` before that, so it cannot run behind ``_NO_CHILDREN`` (measured,
    2.39.5: "cannot fork() for symbolic-ref"). So the add is ``worktree add
    --no-checkout``, run without the limit, which checks nothing out and so runs no
    filter, and which runs only where ``hooks_unconfirmed`` saw no hook a configuration
    defines run in one (``_git``); where it is refused, the branch this call made is
    removed as after any add that registered nothing. The checkout is then ``reset
    --hard --no-recurse-submodules`` in the new worktree, behind the limit
    (``_filled``). A checkout that fails there leaves the worktree registered with this
    call's branch in it: ``AddFailedWorktreeLeft``, nothing removed (the record's D8),
    and a filter the checkout needed is one such failure. New Task's add checks out in
    one command, as git does it.

    After a failed add:

    - the worktree is registered with this branch in it → ``AddFailedWorktreeLeft``,
      nothing removed;
    - it is not, and no worktree has the branch checked out → ``update-ref -d`` the
      branch this call made, provided it is still a plain ref at ``commit``
      (``_drop_branch``), and ``AddFailed``;
    - the registration cannot be read, the branch is checked out somewhere, it has
      become a symbolic ref, or the deletion is refused or stopped at its limit →
      ``AddFailedBranchLeft``;
    - somebody else's worktree is registered at the path → ``AddFailedPathHeld``,
      after the same attempt on this call's branch, which it reports;
    - the add ran out of time → ``AddTimedOut``, nothing touched.

    A branch that existed before the call is never reached by any of this:
    ``preflight`` answers ``BranchExists``, and one that appears between the
    pre-flight and ``git branch`` makes ``git branch`` fail, which is ``GitFailed``
    with no deletion. ``git branch`` stopped at ``_REF_WRITE_TIMEOUT`` is
    ``BranchTimedOut``, also with no deletion: whether it made the ref is not known.
    Parent directories git makes on the way to a failed add are left.
    """
    cleared = preflight(placement, base)
    if not isinstance(cleared, Cleared):
        return cleared
    run_in, branch, path = placement.run_in, placement.branch, placement.path

    limit = _REF_WRITE_TIMEOUT
    made = _git(run_in, "branch", "--no-track", branch, cleared.commit, timeout=limit)
    if made.timed_out:
        return BranchTimedOut(branch, limit)
    if made.returncode != 0:
        return GitFailed("branch", made.returncode, _words(made))

    if _UNTRUSTED.get():
        added = _git(
            run_in,
            "worktree",
            "add",
            "--no-checkout",
            "--",
            path,
            branch,
            timeout=timeout,
            starts_git=True,
        )
        if added.returncode == 0:
            return _filled(path, branch, cleared.commit, timeout)
    else:
        added = _git(run_in, "worktree", "add", "--", path, branch, timeout=timeout)
    if added.returncode == 0:
        return Created(path, branch, cleared.commit)
    if added.timed_out:
        return AddTimedOut(path, branch, timeout)
    detail = _words(added)

    entries = list_worktrees(run_in)
    if isinstance(entries, GitFailed):
        return AddFailedBranchLeft(
            path,
            branch,
            added.returncode,
            detail,
            kept=f"whether a worktree was registered could not be read: {entries.detail}",
        )
    ref = f"refs/heads/{branch}"
    listed = _as_listed(run_in, path)
    at_path = next((entry for entry in entries if entry.path == listed), None)
    if at_path is not None and at_path.branch == ref:
        return AddFailedWorktreeLeft(path, branch, cleared.commit, added.returncode, detail)

    kept = _drop_branch(run_in, ref, cleared.commit, entries)
    if at_path is not None:
        return AddFailedPathHeld(path, branch, at_path.branch, added.returncode, detail, kept)
    if kept is not None:
        return AddFailedBranchLeft(path, branch, added.returncode, detail, kept)
    return AddFailed(path, branch, added.returncode, detail)


def _filled(
    path: str, branch: str, commit: str, timeout: float
) -> Created | AddTimedOut | AddFailedWorktreeLeft:
    """
    The checkout of the worktree ``create`` registered at ``path`` with ``worktree add
    --no-checkout``, under ``untrusted``: the ``reset --hard --no-recurse-submodules``
    the add would have started, here a child of its own behind ``_NO_CHILDREN``.
    **Blocking.** A checkout that fails or is stopped leaves the worktree registered,
    and nothing is removed; the outcome is noted on the block's ``Untrusted`` as well
    (``unfilled``), since its kind is the add's and the failed step was the checkout.
    """
    filled = _git(path, "reset", "--hard", "--no-recurse-submodules", "--quiet", timeout=timeout)
    if filled.returncode == 0:
        return Created(path, branch, commit)
    left: AddFailedWorktreeLeft | AddTimedOut = (
        AddTimedOut(path, branch, timeout)
        if filled.timed_out
        else AddFailedWorktreeLeft(path, branch, commit, filled.returncode, _words(filled))
    )
    record = _RECORD.get()
    if record is not None:
        record.unfilled = left
    return left


def _drop_branch(
    run_in: str, ref: str, commit: str, entries: tuple[WorktreeEntry, ...]
) -> str | None:
    """
    Remove the branch a ``create`` made and could not use. **Blocking.** None when it
    is gone, and otherwise why it was kept.

    Kept when a worktree in ``entries`` has it checked out, when the name is now a
    symbolic ref, and when git refuses the compare-and-delete. A deletion stopped at
    ``_REF_WRITE_TIMEOUT`` is neither gone nor kept, and the answer says so. The
    module docstring argues ``--no-deref`` and names the window this leaves.
    """
    holder = next((entry.path for entry in entries if entry.branch == ref), None)
    if holder is not None:
        return f"it is checked out at {holder}"
    symbolic = _git(run_in, "symbolic-ref", "-q", ref)
    if symbolic.returncode == 0:
        return f"it is now a symbolic ref to {symbolic.stdout.strip()}"
    if symbolic.returncode != 1:
        return f"whether it is a symbolic ref could not be read: {_words(symbolic)}"
    limit = _REF_WRITE_TIMEOUT
    dropped = _git(run_in, "update-ref", "--no-deref", "-d", ref, commit, timeout=limit)
    if dropped.timed_out:
        return f"the deletion was stopped at {limit:g}s, and it may or may not be gone"
    if dropped.returncode != 0:
        return f"git would not delete it: {_words(dropped)}"
    return None


# ---------------------------------------------------------------------------
# A separate clone
# ---------------------------------------------------------------------------

# A copy of every object of a repository the size of pptmstr's (about 100 MB), written
# and then checked out: far past a query, well short of an unbounded wait.
_CLONE_TIMEOUT = 300.0


@dataclass(frozen=True, slots=True)
class Cloned:
    """
    The clone exists at ``path`` with the new ``branch`` checked out at ``commit``,
    and its object files are its own: no inode is shared with the source.
    """

    path: str
    branch: str
    commit: str


@dataclass(frozen=True, slots=True)
class CloneFailed:
    """
    ``git clone`` ended non-zero. git removes the directory a failed clone made,
    so nothing of this call is expected at ``path``; the caller still asks the disk
    (``left``), since this module does not claim what git did.
    """

    path: str
    returncode: int | None
    detail: str
    left: bool


@dataclass(frozen=True, slots=True)
class CloneLeft:
    """
    The clone was made at ``path`` and putting ``branch`` at ``commit`` in it
    failed, or was stopped at its limit (``returncode`` None). It was left as it is,
    on purpose: whether the tree is usable is not something this module can say, and
    it is not this module's to remove.
    """

    path: str
    branch: str
    commit: str
    returncode: int | None
    detail: str


CloneOutcome = Cloned | Refusal | GitFailed | CloneFailed | CloneLeft


def clone_checkout(
    source: str, branch: str, base: str, path: str, *, timeout: float = _CLONE_TIMEOUT
) -> CloneOutcome:
    """
    Make a separate clone of the repository at ``source`` at ``path``, with a new
    ``branch`` at ``base`` checked out. **Blocking**, for as long as a copy of every
    object takes.

    **``source`` is never an agent's string.** The caller hands the path pptmstr
    located its own repository at (``app._clone_source``); this module trusts it
    for the one thing it does with it, a local clone, and so allows the ``file``
    transport for that one child (``_git``) where every other child has none.

    **A copy, not a link and not a share** (``git clone --no-hardlinks``). A
    default local clone hardlinks the object files, so a write through the clone's
    path to one of them is a write to the source's: measured on git 2.39.5, an
    in-place overwrite in the clone made ``git fsck`` in the source report
    "object corrupt". ``--shared`` shares nothing on disk but borrows the source's
    objects through ``objects/info/alternates``, so the source's ``gc`` can
    remove what the clone's branch needs. A copy costs the size of ``.git`` and
    gives a clone whose objects are its own, which is what a contained session in
    it must not be able to reach past.

    **No program a request can name runs.** The whole of it is inside ``untrusted``
    whether or not the caller entered it: the clone is made with ``--no-checkout`` so
    the source's ``HEAD`` is not checked out only to be left again, and so checks
    nothing out and can run without ``_NO_CHILDREN`` (it must start
    ``git-upload-pack``; measured, 2.39.5: "cannot fork() for git-upload-pack" behind
    it), and only where ``hooks_unconfirmed`` saw no hook a configuration defines run.
    ``upload-pack`` runs without the overrides, through ``/bin/sh``, on the source's
    configuration, pptmstr's own (``untrusted``, "What it does not cover"). The one
    checkout, of the new branch at ``base``, runs behind the limit, with no hook and no
    filter. A clone inherits none of the source's configuration, so a
    ``core.hooksPath`` or a filter the source's ``config`` holds is not in the new
    repository; the global and system configuration are the operator's own and
    ``untrusted`` empties the drivers they define. A checkout that needed a filter
    fails and is ``CloneLeft`` (``Untrusted.needed_filter``).

    The sequence is ``preflight`` of the branch, ``base`` and ``path`` in the source
    (the branch must be one the source does not have either, since the branch comes
    back to it by ``git fetch <clone> <branch>:<branch>``), ``git clone
    --no-hardlinks --no-checkout``, then ``git checkout -b <branch> <commit>`` in
    the clone, where ``commit`` is what ``preflight`` resolved ``base`` to. The
    clone's ``origin`` is ``source``. Missing parents of ``path`` are made by
    ``git clone``.
    """
    if not _UNTRUSTED.get():
        with untrusted():
            return clone_checkout(source, branch, base, path, timeout=timeout)
    cleared = preflight(Placement(run_in=source, main_root=source, branch=branch, path=path), base)
    if not isinstance(cleared, Cleared):
        return cleared
    commit = cleared.commit
    cloned = _git(
        source,
        "clone",
        "--no-hardlinks",
        "--no-checkout",
        "--",
        source,
        path,
        timeout=timeout,
        protocols="file",
        starts_git=True,
    )
    if cloned.returncode != 0:
        return CloneFailed(path, cloned.returncode, _words(cloned), os.path.lexists(path))
    made = _git(path, "checkout", "-q", "-b", branch, commit, timeout=timeout)
    if made.returncode != 0:
        return CloneLeft(path, branch, commit, made.returncode, _words(made))
    return Cloned(path, branch, commit)
