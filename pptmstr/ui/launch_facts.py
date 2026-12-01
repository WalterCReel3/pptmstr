"""
What the launcher reads and words about where a session runs that another
dialog reads too: how git governs a directory (``git_layout``), what a linked
worktree is not given (``WORKTREE_UNSET``), and where a dialog that grew is
moved to (``modal_origin``).

**A leaf of ``ui``: no ImGui, and nothing of ``ui`` imported.** The session's
Details reads all three, and it is imported by ``session_menu``, which the link
form imports, which New Task imports: were these in ``launcher``, Details would
import ``launcher`` and close that ring. ``launcher`` re-exports each name, so
its callers and tests read them where they always have.
"""

from __future__ import annotations

import os
import string
from dataclasses import dataclass
from enum import Enum


def gitdir_pointer(text: str) -> str | None:
    """
    The path a ``.git`` *file* points at, or None when the text is not such a pointer.

    Pure. The file is one line, ``gitdir: <path>``, and the path may be relative to
    the directory holding the file -- a submodule's is.
    """
    first = text.split("\n", 1)[0]
    if not first.startswith("gitdir:"):
        return None
    return first[len("gitdir:") :].strip() or None


def _git_file(directory: str) -> tuple[str, str | None] | None:
    """
    What the ``.git`` *file* in ``directory`` says: the directory it points at,
    resolved, and the shared git directory that one's ``commondir`` names, resolved,
    or None for the second when it has no ``commondir``. None altogether when there
    is no such file or it is not a readable pointer.

    Total. ``ValueError`` is caught beside ``OSError`` because a pointer is bytes off
    a disk: one with a NUL in it is refused by ``open`` with a ``ValueError``, and the
    caller is a draw call.
    """
    dot_git = os.path.join(directory, ".git")
    try:
        if not os.path.isfile(dot_git):
            return None
        with open(dot_git, encoding="utf-8", errors="replace") as handle:
            pointer = gitdir_pointer(handle.read(4096))
        if pointer is None:
            return None
        # ``join`` discards ``directory`` for an absolute pointer, which is the usual
        # kind for a worktree.
        admin = os.path.join(directory, pointer)
        try:
            with open(
                os.path.join(admin, "commondir"), encoding="utf-8", errors="replace"
            ) as handle:
                common = handle.read(4096).strip()
        except OSError:
            common = ""
        shared = os.path.realpath(os.path.join(admin, common)) if common else None
        return os.path.realpath(admin), shared
    except (OSError, ValueError):
        return None


def shared_git_dir(directory: str) -> str | None:
    """
    The git directory a linked worktree at ``directory`` shares with its main
    repository, resolved, or None when ``directory`` is not the root of one.

    **Decided by the ``commondir`` file, not by the shape of the pointer.** A linked
    worktree's ``.git`` is a file pointing at ``<git dir>/worktrees/<name>``, and so,
    by shape, is a submodule checked out at ``worktrees/<name>`` -- its pointer ends
    ``modules/worktrees/<name>``. What git itself keys on is that a worktree's admin
    directory holds a ``commondir`` file naming the shared directory and nothing else's
    does: a submodule's and a ``--separate-git-dir`` repository's have none. Measured
    on git 2.39.5 for a worktree of an ordinary repository, of a bare one and of a
    submodule (present, ``../..``), and for a submodule, a submodule at ``worktrees/x``
    and a separate git dir (absent).

    Blocking, and small: one ``stat`` and at most two reads of a line each, with no
    subprocess. ``worktree.detect`` asks git and is the answer for a caller that is
    off the draw thread; this is for the one that is on it, behind a memo.

    Only the directory itself is asked about, and None is not "an ordinary
    directory": a subdirectory of a worktree has no ``.git`` of its own and answers
    None, and so does a pointer that cannot be read. ``git_layout`` is what says
    which of those a launch directory is.
    """
    read = _git_file(directory)
    return None if read is None else read[1]


def _reads_as_git_dir(path: str) -> bool:
    """
    Whether git would take the directory ``path`` as a repository's git directory.

    git asks three things of one and passes over a ``.git`` that fails any of them,
    carrying on to the parent without a word: an ``objects`` directory, a ``refs``
    directory, and a ``HEAD`` that is either ``ref:`` naming something under
    ``refs/`` or a full object id. Measured on git 2.39.5, each of the three removed
    in turn, and pinned by
    ``test_git_passes_over_a_git_directory_the_read_passes_over``.

    **Stricter than git where the two can differ, never looser.** A ``HEAD`` that is
    a symlink is one git still accepts and this does not. Answering no for a
    directory git would use sends the walk upward, where nothing it can find is told
    "only"; answering yes for one git passes over is what would be.

    Total, for the reason ``_git_file`` is.
    """
    try:
        if not os.path.isdir(os.path.join(path, "objects")):
            return False
        if not os.path.isdir(os.path.join(path, "refs")):
            return False
        with open(os.path.join(path, "HEAD"), encoding="utf-8", errors="replace") as handle:
            head = handle.read(4096).strip()
    except (OSError, ValueError):
        return False
    if head.startswith("ref:"):
        return head[len("ref:") :].lstrip().startswith("refs/")
    return len(head) in (40, 64) and all(c in string.hexdigits for c in head)


class WorktreeKind(Enum):
    """
    Which linked worktree a ``LinkedWorktree`` is, by where it sits and what it is a
    worktree of. One of the four was measured.
    """

    # Outside the main checkout of an ordinary repository: the worktree
    # ``planning/2026-10-07-a-session-can-run-in-its-own-worktree.md`` D2 ran its
    # contained sessions in, and the only one.
    BESIDE = "beside"
    # Inside the main checkout's own tree, which is where the CLI's ``--worktree``
    # puts one. D2 lists it as not tested.
    NESTED = "nested"
    # The main checkout's tree is inside the worktree's: a worktree added at a
    # directory above the repository it belongs to. Its root is not under the main
    # checkout, which is all ``NESTED`` asks, and it is not beside it either: the
    # checkout whose files D2 saw refused from outside lies within the session's
    # own directory here, and so does the shared git directory. No fixture.
    AROUND = "around"
    # The shared git directory is not a checkout's ``.git``: a worktree of a bare
    # repository, of a submodule or of a ``--separate-git-dir`` repository. D2 had no
    # fixture for any of them, and none of them has the main checkout its sentences
    # are about.
    UNORDINARY = "unordinary"


@dataclass(frozen=True, slots=True)
class LinkedWorktree:
    """
    The launch directory is a linked git worktree's root, or lies under one.

    ``root`` is the worktree's root and ``shared`` the git directory it shares with
    its main repository, both resolved. ``at_root`` is whether the launch directory
    is ``root`` itself. A contained session was measured in one place only: at the
    root of a worktree whose ``kind`` is ``BESIDE``.
    """

    shared: str
    root: str
    at_root: bool

    @property
    def main_checkout(self) -> str | None:
        """
        The main checkout this worktree belongs to, or None when the shared git
        directory is not a checkout's ``.git`` and there is none to name.
        """
        if os.path.basename(self.shared) != ".git":
            return None
        return os.path.dirname(self.shared)

    @property
    def kind(self) -> WorktreeKind:
        """
        Derived from the two paths, which are already resolved, so it costs no read.

        A bare repository that is itself a directory named ``.git`` reads as an
        ordinary one here. What that worktree is then told is D2's wide statement,
        which claims more reach for ``Bash`` than the unmeasured wording does and not
        less.
        """
        main = self.main_checkout
        if main is None:
            return WorktreeKind.UNORDINARY
        if self.root == main or self.root.startswith(main.rstrip(os.sep) + os.sep):
            return WorktreeKind.NESTED
        if main.startswith(self.root.rstrip(os.sep) + os.sep):
            return WorktreeKind.AROUND
        return WorktreeKind.BESIDE


@dataclass(frozen=True, slots=True)
class OutsideGit:
    """
    The git directory governing the launch directory lies outside it, and the layout
    is not a linked worktree: a submodule, a ``--separate-git-dir`` repository, a
    subdirectory of a checkout, or a pointer whose target has no ``commondir``.

    ``git_dir`` is that directory, resolved.
    """

    git_dir: str


@dataclass(frozen=True, slots=True)
class UnreadGit:
    """
    A ``.git`` entry stands at or above the launch directory that is neither a git
    directory git would use nor a readable pointer to one, and nothing above it
    answers instead. What governs the directory is not known from here.

    ``entry`` is that ``.git`` path: a file that is not a ``gitdir:`` line, or the
    nearest directory git passes over -- see ``_reads_as_git_dir``.
    """

    entry: str


# How git governs a launch directory, as far as it bears on what the containment
# section may say. None is the two layouts ``scripts/verify_sandbox_gate.py`` speaks
# for: a directory under no git at all, and a checkout or clone launched at its root
# with its ``.git`` directory inside it.
GitLayout = LinkedWorktree | OutsideGit | UnreadGit | None


def git_layout(directory: str) -> GitLayout:
    """
    Which git layout ``directory`` is in, found by walking up to the nearest ``.git``.

    **The walk is what keeps "only" off a directory nothing was measured for.**
    ``shared_git_dir`` answers for a directory that holds its own ``.git``; git
    answers for every directory beneath one, and a session launched in a
    subdirectory of a worktree is as much in that worktree as one launched at its
    root. So the nearest ``.git`` at or above ``directory`` that git would use decides,
    the way git's own discovery does, and anything but the two measured-narrow layouts
    is told apart from them.

    **A ``.git`` directory git would not use does not answer.** git passes over one
    that is empty or has no valid ``HEAD`` and keeps walking, so a directory holding
    such a thing is governed from above -- by a worktree or a checkout it is merely
    a subdirectory of -- and taking its ``.git`` at its word would tell it "only".
    The walk passes over it as git does. When nothing above answers either, the
    entry is reported as ``UnreadGit`` rather than as no git at all: a directory
    with a broken repository in it is not one the narrow measurement was taken for.

    A ``.git`` *file* that is not a readable pointer stops the walk, as it stops
    git's -- git refuses the directory outright rather than looking further up.

    A ``.git`` directory reached through a symlink is outside the checkout it
    governs and is reported as such. A bare repository's own directory and a
    repository named only by ``GIT_DIR`` have no ``.git`` entry to find and read as
    no git at all.

    Blocking, and bounded by the depth of the path: two ``stat`` calls a level, the
    reads ``_reads_as_git_dir`` makes at a level holding a ``.git`` directory and
    the ones ``shared_git_dir`` makes at a level holding a file, with no subprocess.
    For the draw thread behind a memo, as that is.

    Total. A directory that cannot be resolved at all answers None; no session
    starts in one, so nothing is claimed about it by the launch that would have.
    """
    try:
        start = os.path.realpath(directory)
    except (OSError, ValueError):
        return None
    here = start
    passed_over: str | None = None
    while True:
        dot_git = os.path.join(here, ".git")
        if os.path.isfile(dot_git):
            read = _git_file(here)
            if read is None:
                return UnreadGit(dot_git)
            admin, shared = read
            if shared is None:
                return OutsideGit(admin)
            return LinkedWorktree(shared=shared, root=here, at_root=here == start)
        if os.path.isdir(dot_git):
            if _reads_as_git_dir(dot_git):
                resolved = os.path.realpath(dot_git)
                if here == start and resolved == dot_git:
                    return None
                return OutsideGit(resolved)
            if passed_over is None:
                passed_over = dot_git
        parent = os.path.dirname(here)
        if parent == here:
            return None if passed_over is None else UnreadGit(passed_over)
        here = parent


# What a linked worktree is not given, said wherever a session in one is
# described: the modal before the press and the session's Details after. True of
# any linked worktree, not only one this launcher made, since git never carries
# ignored files into one. 2026-10-07 D6: pptmstr sets nothing up and guesses
# nothing, so this names no command and nothing found in the project -- "set up"
# means something different in every one.
WORKTREE_UNSET = (
    "git carries no git-ignored files (a virtualenv, local config) into a linked "
    "worktree, so it may need setting up before tests or builds run"
)
WORKTREE_UNSET_HELP = (
    "A linked worktree holds what is committed and nothing else: no git-ignored "
    "files, such as a virtualenv, installed dependencies or local config, and none of "
    "another worktree's untracked files or uncommitted changes.",
    "pptmstr does not set a worktree up and does not say how: what that takes is the "
    "project's, and the operator's or the session's to do. Under a contained mode the "
    "session may be unable to install anything, so setting up may have to happen "
    "before it runs.",
)


def modal_origin(
    pos: tuple[float, float],
    size: tuple[float, float],
    area_pos: tuple[float, float],
    area_size: tuple[float, float],
) -> tuple[float, float] | None:
    """
    Where to move a window at ``pos`` of ``size`` so that it lies inside the area,
    or None when it already does.

    The modal is centred when it appears and grows downward afterwards -- the top
    rung adds a section, an opened session list adds rows -- and a window that grows from a fixed
    origin grows off the bottom of the display, taking the launch button with it.
    Scrolling does not bring that back: the body scrolls inside the window, and the
    part of the window that is off the display stays off it.

    On an axis where the window is larger than the area its start is put at the
    area's, which is the end the title bar is at. ``draw`` bounds the height to the
    area's so that case is a window being resized under it, for a frame.
    """

    def along(at: float, extent: float, low: float, room: float) -> float:
        if extent >= room:
            return low
        return min(max(at, low), low + room - extent)

    moved = (
        along(pos[0], size[0], area_pos[0], area_size[0]),
        along(pos[1], size[1], area_pos[1], area_size[1]),
    )
    return None if moved == pos else moved
