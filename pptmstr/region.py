"""
What a session's region reaches: the git repositories below the directory it starts
in, and the sensitive places that directory is or holds.

**A session's region is its directory and everything below it.** A contained session
writes there, sandboxed or not, and no sandbox setting pptmstr can pass protects a
``.git`` below it on Linux: the CLI drops a glob in ``denyWrite``, binds only the
``config`` and ``hooks`` of a repository one level down, and a ``.git/commondir``
written there points git at another config past both (report §3 A29, x9-inplace,
measured and read on CLI 2.1.300). So what the region reaches is said to the operator,
and at a rung that writes unattended an untrusted directory that reaches anything here
waits for the operator's trust (``trust``).

**The decision** is ``waits_for_trust``, pure, and ``untrusted_reach``, its shell, which
every place that starts a session asks alike: New Task's screen (on a worker), the press
(``app._start_launch``), the spawn (``driver.AgentSession.run``), and an agent's request
at park and release (``app._measure_in_place``, ``app._untrusted_refusal``). Trust is
keyed on the directory's exact real path (``trust.is_trusted``); no ancestor's trust
covers it.

**The walk** (``repositories_below``) is a breadth-first ``scandir`` that follows no
link and counts every entry named ``.git`` -- a directory, a file (a linked worktree's,
a submodule's) or a link -- strictly below the directory. It skips the directory's own
``.git``, which is the checkout's and said with it, and never descends into a ``.git``.
Past ``MAX_ENTRIES`` entries, or at a directory it cannot list, the answer is
``RepositoriesNotKnown``, which is read as reaching repositories (it fails closed).
Measured by x9 on one host: 1,474 entries in 5 ms, 196,742 in 2.8 s. It is blocking, so
it runs on a worker.

What it cannot see: a repository put below the directory after the walk. Each line
that says what was found says so.

**The sensitive places** (``sensitive_cases``, pure, and ``sensitive_here``, its shell)
are the ones report §3 A5 named, where one write gives a program that runs as the
operator, or the operator's keys: the home directory or a directory holding it, a
credentials directory or another dot-directory of the home, a directory on ``$PATH``
or one holding it, and pptmstr's own trees, held or lain in. A worktree pptmstr placed
under ``~/.pptmstr/worktrees`` is the one dot-directory resident that is not one: it is
a checkout pptmstr made for sessions to write.

**What trust does not cover.** Trust is about a directory and what lies below it. A
linked worktree of pptmstr's own repository writes that repository's git directory,
which lies outside the directory, so no trust of the directory lifts that; the request
path holds it as pptmstr's own repository (``app._own_in_place_refusal``).

**The words** (``reach_text``, ``reach_short``) are pure and are what the row, the
hold and the trust store all carry, so what the operator trusts is what they were
shown.
"""

from __future__ import annotations

import collections
import errno
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import assert_never

from . import tree, trust
from .gate.policy import Policy, requires_containment
from .model import (
    NoRepositoriesFound,
    RepositoriesBelow,
    RepositoriesFound,
    RepositoriesNotKnown,
    SensitiveCase,
    SensitiveKind,
)

__all__ = [
    "CREDENTIAL_DIRECTORIES",
    "MAX_ENTRIES",
    "NAMED",
    "Reach",
    "needs_trust",
    "reach_sentences",
    "reach_short",
    "reach_text",
    "repositories_below",
    "repositories_said",
    "sensitive_cases",
    "sensitive_here",
    "sensitive_said",
    "untrusted_reach",
    "untrusted_said",
    "waits_for_trust",
    "worktrees_root",
]

# How many entries the walk reads before it stops and answers that it does not know.
# Read when the walk runs, so a test can lower it. About ten seconds of walking at the
# rate x9 measured, which a park on a worker can afford once.
MAX_ENTRIES = 250_000

# How many repositories the words name by path; the rest are counted.
NAMED = 3

# The dot-directories of the home that hold keys, named as such in the words.
CREDENTIAL_DIRECTORIES = (".ssh", ".gnupg", ".aws")


# -- the walk ----------------------------------------------------------------------


def repositories_below(directory: str, *, limit: int | None = None) -> RepositoriesBelow:
    """
    The git repositories strictly below ``directory``, shallowest first, each as the
    directory holding its ``.git`` entry. ``directory`` is taken as given and should
    be resolved; every path in the answer is spelled from it. ``limit`` is the cap on
    entries read, ``MAX_ENTRIES`` when not given. **Blocking**.

    No link is followed: a link below ``directory`` leads out of the region the sandbox
    writes, so a repository it points at is not one the session reaches through it. A
    ``.git`` that is itself a link is counted, as is one that is a file, without
    reading either. Names are sorted in each directory, so the answer is the same for
    the same tree.
    """
    cap = MAX_ENTRIES if limit is None else limit
    found: list[str] = []
    visited = 0
    waiting = collections.deque([directory])
    while waiting:
        here = waiting.popleft()
        try:
            with os.scandir(here) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except OSError as error:
            return RepositoriesNotKnown(
                visited, f"{here} could not be listed: {error.strerror or error}"
            )
        for entry in entries:
            visited += 1
            if visited > cap:
                return RepositoriesNotKnown(visited, f"more than {cap} entries below it")
            if entry.name == ".git":
                if here != directory:
                    found.append(here)
                continue
            try:
                descend = entry.is_dir(follow_symlinks=False)
            except OSError as error:
                return RepositoriesNotKnown(
                    visited, f"{entry.path} could not be read: {error.strerror or error}"
                )
            if descend:
                waiting.append(entry.path)
    return RepositoriesFound(tuple(found)) if found else NoRepositoriesFound()


# -- the sensitive places: the core --------------------------------------------------


def _at_or_below(path: str, top: str) -> bool:
    """Whether the absolute ``path`` is ``top`` or lies below it, by components."""
    try:
        return os.path.commonpath([path, top]) == top
    except ValueError:
        return False


def sensitive_cases(
    directory: str,
    *,
    home: str | None,
    on_path: Iterable[str],
    worktrees_root: str | None,
) -> tuple[SensitiveCase, ...]:
    """
    The sensitive places ``directory`` is, lies in or holds, apart from pptmstr's own
    trees (``sensitive_here`` asks those, since they are found on the disk). Pure:
    every path is absolute and already resolved; ``home`` is None when there is none,
    ``on_path`` the ``$PATH`` entries, and ``worktrees_root`` where pptmstr places the
    worktrees it makes.

    - The home directory, or a directory holding it (``SensitiveKind.HOME``).
    - Below the home, a directory in a dot-directory of it: ``CREDENTIAL_DIRECTORIES``
      as ``CREDENTIALS``, any other as ``DOT_DIRECTORY``, named by the dot-directory.
      Not a directory strictly below ``worktrees_root``, which is one worktree's.
    - A ``$PATH`` entry that is the directory or lies below it (``ON_PATH``): the
      session can put a program there that runs in place of another. A directory
      inside a ``$PATH`` entry is not one: what is written there is not on the path.
    """
    cases: list[SensitiveCase] = []
    if home is not None and _at_or_below(home, directory):
        cases.append(SensitiveCase(SensitiveKind.HOME, home, is_it=home == directory))
    elif home is not None and _at_or_below(directory, home):
        first = os.path.relpath(directory, home).split(os.sep)[0]
        placed = (
            worktrees_root is not None
            and directory != worktrees_root
            and _at_or_below(directory, worktrees_root)
        )
        if first.startswith(".") and not placed:
            top = os.path.join(home, first)
            kind = (
                SensitiveKind.CREDENTIALS
                if first in CREDENTIAL_DIRECTORIES
                else SensitiveKind.DOT_DIRECTORY
            )
            cases.append(SensitiveCase(kind, top, is_it=top == directory))
    for entry in dict.fromkeys(on_path):
        if _at_or_below(entry, directory):
            cases.append(SensitiveCase(SensitiveKind.ON_PATH, entry, is_it=entry == directory))
    return tuple(cases)


# -- the sensitive places: the shell -------------------------------------------------


def _resolved(path: str) -> str | None:
    """
    ``path`` resolved, or None when it cannot be: a NUL in it, or a symlink loop
    along it, which leaves it with no location, as ``tree.lies_inside_checkout``
    reads one. ``realpath`` does not raise on a loop, so the stat after it is what
    finds one. A path nothing is at yet resolves.
    """
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):
        return None
    try:
        os.stat(real)
    except OSError as error:
        if error.errno == errno.ELOOP:
            return None
    return real


def sensitive_here(
    directory: str, *, own_trees: Sequence[str], worktrees_root: str
) -> tuple[SensitiveCase, ...]:
    """
    ``sensitive_cases`` for ``directory`` on this machine, the trees of ``own_trees``
    it is or holds (``SensitiveKind.OWN_TREES``), and the first of them it lies inside
    (``SensitiveKind.IN_OWN_TREES``). **Blocking** (it resolves paths on the disk).

    The home is ``~`` as the environment gives it, and ``$PATH`` this process's, each
    entry resolved. A relative ``$PATH`` entry, the empty one included, names whatever
    directory a shell is in when it runs, so it is no one directory a region can be
    said to hold, and is left out.

    Both questions about an own tree are ``tree.lies_inside_checkout``'s, one each way
    round, so a tree that cannot be resolved is counted as held. ``worktrees_root`` is
    never lain inside: a directory below it is one worktree pptmstr made, which a
    session is placed in to write, and the root's other residents are not below it.
    One case is kept for lying inside, since the trees nest (a linked checkout inside
    its main one) and one sentence says it. A ``directory`` that cannot be resolved is
    ``SensitiveKind.UNRESOLVED`` and nothing else is asked of it.
    """
    real = _resolved(directory)
    if real is None:
        return (SensitiveCase(SensitiveKind.UNRESOLVED, directory, is_it=True),)
    spelled = os.path.expanduser("~")
    home = _resolved(spelled) if os.path.isabs(spelled) else None
    on_path = [
        resolved
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if os.path.isabs(entry) and (resolved := _resolved(entry)) is not None
    ]
    root = _resolved(worktrees_root)
    cases = list(sensitive_cases(real, home=home, on_path=on_path, worktrees_root=root))
    inside: SensitiveCase | None = None
    for each in dict.fromkeys(own_trees):
        if tree.lies_inside_checkout(each, real):
            cases.append(
                SensitiveCase(SensitiveKind.OWN_TREES, each, is_it=_resolved(each) == real)
            )
        elif inside is None and _resolved(each) != root and tree.lies_inside_checkout(real, each):
            inside = SensitiveCase(SensitiveKind.IN_OWN_TREES, each)
    if inside is not None:
        cases.append(inside)
    return tuple(cases)


# -- the words -----------------------------------------------------------------------


def needs_trust(below: RepositoriesBelow, sensitive: Sequence[SensitiveCase]) -> bool:
    """
    Whether a region that reaches ``below`` and ``sensitive`` is one an unattended
    session waits on the operator's trust for: a repository below it, a walk that could
    not finish, or any sensitive place.
    """
    return not isinstance(below, NoRepositoriesFound) or bool(sensitive)


def _repositories(count: int) -> str:
    return f"{count} git {'repository' if count == 1 else 'repositories'}"


def repositories_said(directory: str, below: RepositoriesBelow) -> str:
    """
    What ``below`` means for a session whose region is ``directory``, as one sentence
    with no full stop: the repositories it can write, ``NAMED`` of them by path and the
    rest counted; that none was found and one put there later is writable too; or that
    it is not known, and why.
    """
    match below:
        case RepositoriesFound(paths=paths):
            named = ", ".join(paths[:NAMED])
            if len(paths) > NAMED:
                named += f" and {len(paths) - NAMED} more"
            return (
                f"the session can write the {_repositories(len(paths))} below {directory}, "
                f"each one's .git included, sandboxed or not: {named}. The sandbox "
                "protects only some of their config and hooks, and a .git/commondir "
                "written there points git at another config, so your own git in them "
                "runs what that names"
            )
        case NoRepositoriesFound():
            return (
                f"no git repository was found below {directory} when it was read, its own "
                ".git aside; one put there later is writable too, .git and all"
            )
        case RepositoriesNotKnown(visited=visited, why=why):
            return (
                f"whether git repositories lie below {directory} is not known: the look "
                f"stopped after {visited} entries ({why}), and any there are writable, "
                ".git and all"
            )
    assert_never(below)


def sensitive_said(directory: str, case: SensitiveCase) -> str:
    """What ``case`` means for a session whose region is ``directory``, as one sentence."""
    path = case.path
    match case.kind:
        case SensitiveKind.HOME:
            where = "is your home directory" if case.is_it else f"holds your home directory, {path}"
            return (
                f"{directory} {where}: everything in it is the session's to write, the "
                "settings, keys and startup files of the programs you run among them"
            )
        case SensitiveKind.CREDENTIALS:
            where = "is" if case.is_it else "lies in"
            return (
                f"{directory} {where} {path}, a credentials directory: the session can add "
                "or replace the keys there"
            )
        case SensitiveKind.DOT_DIRECTORY:
            where = "is" if case.is_it else "lies in"
            return (
                f"{directory} {where} {path}, a dot-directory of your home, where programs "
                "keep settings and startup files that run as you"
            )
        case SensitiveKind.ON_PATH:
            where = "is" if case.is_it else "holds"
            return (
                f"{directory} {where} {path}, a directory on $PATH: a program the session "
                "writes there runs in place of the one you meant"
            )
        case SensitiveKind.OWN_TREES:
            where = "is" if case.is_it else "holds"
            return (
                f"{directory} {where} {path}, one of pptmstr's own trees (its checkout, its "
                "repository, or the root of the worktrees it makes): the session can write "
                "pptmstr's own code, or other sessions' worktrees"
            )
        case SensitiveKind.IN_OWN_TREES:
            return (
                f"{directory} lies in {path}, one of pptmstr's own trees (its checkout or "
                "its repository): the session can write pptmstr's own code below it, the "
                "gate that decides what the next session may do among it"
            )
        case SensitiveKind.UNRESOLVED:
            return (
                f"{directory} cannot be resolved, so what a session there could reach is "
                "not known"
            )
    assert_never(case.kind)


def reach_sentences(
    directory: str, below: RepositoriesBelow, sensitive: Sequence[SensitiveCase]
) -> list[str]:
    """
    Everything a session whose region is ``directory`` reaches, one sentence each
    with no full stop: ``repositories_said``, then each sensitive place
    (``sensitive_said``). A request's row and New Task's trust prompt draw them one to
    a line.
    """
    return [repositories_said(directory, below), *(sensitive_said(directory, c) for c in sensitive)]


def reach_text(directory: str, below: RepositoriesBelow, sensitive: Sequence[SensitiveCase]) -> str:
    """
    ``reach_sentences`` joined with full stops and none at the end. The hold carries
    it whole, and the trust store records it as what was shown.
    """
    return ". ".join(reach_sentences(directory, below, sensitive))


# What each sensitive place is called in a short line.
_SHORT = {
    SensitiveKind.HOME: "your home directory",
    SensitiveKind.CREDENTIALS: "a credentials directory",
    SensitiveKind.DOT_DIRECTORY: "a dot-directory of your home",
    SensitiveKind.ON_PATH: "a directory on $PATH",
    SensitiveKind.OWN_TREES: "pptmstr's own trees",
    SensitiveKind.IN_OWN_TREES: "pptmstr's own code",
    SensitiveKind.UNRESOLVED: "a directory that cannot be resolved",
}


def reach_short(below: RepositoriesBelow, sensitive: Sequence[SensitiveCase]) -> str:
    """
    ``reach_text`` in a few words, for the one line beside a held approve: the count of
    repositories, or that what lies below is not known, then each kind of sensitive
    place once. "nothing below it" when there is neither.
    """
    parts: list[str] = []
    match below:
        case RepositoriesFound(paths=paths):
            parts.append(f"{_repositories(len(paths))} below it, .git and all")
        case RepositoriesNotKnown():
            parts.append("whatever lies below it, which is not known")
        case NoRepositoriesFound():
            pass
    parts.extend(dict.fromkeys(_SHORT[case.kind] for case in sensitive))
    return ", ".join(parts) if parts else "nothing below it"


# -- the decision --------------------------------------------------------------------


def worktrees_root() -> str:
    """
    Where ``worktree.placed_under`` puts every worktree pptmstr makes, resolved:
    ``~/.pptmstr/worktrees``. **Blocking** (``realpath``).
    """
    return os.path.realpath(os.path.join(os.path.expanduser("~"), ".pptmstr", "worktrees"))


@dataclass(frozen=True, slots=True)
class Reach:
    """
    What a session's region reaches in a directory the operator has not trusted, as
    ``untrusted_reach`` read it: the repositories below it and the sensitive places it
    is, holds or lies in. ``directory`` is the real path, which trust is keyed on and
    the words name.
    """

    directory: str
    below: RepositoriesBelow
    sensitive: tuple[SensitiveCase, ...]

    @property
    def text(self) -> str:
        """``reach_text``: what the operator is shown, and what a grant records."""
        return reach_text(self.directory, self.below, self.sensitive)

    @property
    def short(self) -> str:
        """``reach_short``, for the one line beside a held or lowered launch."""
        return reach_short(self.below, self.sensitive)


def waits_for_trust(
    policy: Policy,
    *,
    trusted: bool,
    below: RepositoriesBelow,
    sensitive: Sequence[SensitiveCase],
) -> bool:
    """
    The decision, pure: whether a session at ``policy`` waits for the operator to trust
    its directory before it starts. It does at a rung that writes unattended
    (``requires_containment``), in a directory not ``trusted``, whose region reaches
    something (``needs_trust``). A lower rung never does: each of its writes is
    reviewed.
    """
    return requires_containment(policy) and not trusted and needs_trust(below, sensitive)


def untrusted_reach(
    policy: Policy, directory: str, *, own_trees: Sequence[str], fresh: bool = False
) -> Reach | None:
    """
    ``waits_for_trust`` for a session at ``policy`` in ``directory`` on this machine: the
    ``Reach`` the operator is to be shown and asked to trust, or None when the session
    may start as it is. **Blocking** (the trust store, ``realpath``, the walk), so for a
    worker.

    Read in the decision's order and no further than it needs: a rung whose writes are
    reviewed reads nothing, and a trusted directory is not walked. Trust is asked of the
    real path. ``own_trees`` are pptmstr's own trees as the caller locates them; the
    worktrees root is added here, so every caller asks about it.

    ``fresh`` is for a directory the launch has not made yet, a new worktree or clone.
    It is not walked, and is taken to hold no repository: a commit cannot hold a
    ``.git``, and git puts none in a checkout it makes unless it checks a submodule out
    with it. The spawn asks again once the directory exists, and walks it then.

    A directory with no location is neither walked nor trusted, and waits: one that
    cannot be resolved (a NUL in it), and one that is not absolute -- a relative path,
    or a ``~user`` naming nobody, left as typed -- which would be resolved against
    this process's directory, a place the operator never named.
    """
    if not requires_containment(policy):
        return None
    real = _resolved(directory) if os.path.isabs(directory) else None
    if real is None:
        return Reach(
            directory,
            RepositoriesNotKnown(0, f"{directory!r} cannot be resolved"),
            (SensitiveCase(SensitiveKind.UNRESOLVED, directory, is_it=True),),
        )
    if trust.is_trusted(real):
        return None
    root = worktrees_root()
    sensitive = sensitive_here(real, own_trees=(*own_trees, root), worktrees_root=root)
    below = NoRepositoriesFound() if fresh else repositories_below(real)
    if not waits_for_trust(policy, trusted=False, below=below, sensitive=sensitive):
        return None
    return Reach(real, below, sensitive)


def untrusted_said(policy: Policy, reach: Reach) -> str:
    """
    Why a session at ``policy`` in ``reach.directory`` was not started, in the
    operator's words, where the press or the spawn finds it waiting for trust: what it
    would reach, and the two ways through.
    """
    return (
        f"{reach.directory} is not a directory you have trusted, and a session under the "
        f"{policy.value} policy writes there without asking: {reach.text}. So it was not "
        "started: trust the directory from New Task if that is what you mean to allow, "
        "or start it at a lower rung, whose writes are each reviewed"
    )
