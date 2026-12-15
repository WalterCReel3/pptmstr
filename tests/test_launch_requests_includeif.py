"""
``worktree.untrusted`` refuses to read a checkout whose configuration includes a
file from the repository's own configuration, because it could not empty a filter
that file brings in. The request path tells the operator and reads it unguarded on
the next press, as New Task does (``tests/test_launch_requests_repo.py``); these
tests pin the guard's own refusal, which runs nothing.

``untrusted`` empties every filter driver it can list in the requester's checkout. An
``includeIf`` whose condition holds only for the new worktree -- ``onbranch:`` its
branch, ``gitdir:`` its admin directory -- brings in a driver that listing never sees,
and ``worktree add`` then runs its smudge. Each vector below is a real repository under
the test's temporary directory, run through the request path's own calls, with a
marker file for a program that runs. The operator's global configuration is allowed
its includes, conditional ones too.
"""

from __future__ import annotations

import os
import subprocess
from contextlib import nullcontext
from pathlib import Path

import pytest

from pptmstr import worktree
from pptmstr.model import NewWorktree
from pptmstr.ui import launcher

_HERE = Path(__file__).resolve().parent.parent

BRANCH = "req-branch"
GUARDED = "pptmstr could not read the checkout guarded"


@pytest.fixture(autouse=True)
def _hermetic_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """
    No operator configuration but what a test writes: ``GIT_CONFIG_GLOBAL`` unset so
    the global file is ``$XDG_CONFIG_HOME/git/config``, and both that and ``HOME``
    under the temporary directory; no system file; no inherited ``GIT_*``.
    """
    assert not tmp_path.is_relative_to(_HERE)
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path.resolve() / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path.resolve() / "xdg"))
    assert worktree.detect(str(tmp_path)) == worktree.NotARepository()


def git(cwd: Path, *args: str) -> str:
    """The fixture's own git, with an identity, and no hook of its own run."""
    env = dict(os.environ)
    env.update(
        LC_ALL="C",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    done = subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return done.stdout


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    directory = tmp_path / "marks"
    directory.mkdir()
    return directory


def ran(marks: Path) -> list[str]:
    return sorted(p.name for p in marks.iterdir())


def evil(config: Path, marks: Path) -> Path:
    """
    ``config``: a file defining filter ``z`` whose smudge leaves ``marks/z-smudge``
    and passes its input through.
    """
    smudge = marks.parent / "smudge"
    smudge.write_text(f'#!/bin/sh\necho "$(pwd)" >> "{marks / "z-smudge"}"\ncat\n')
    smudge.chmod(0o755)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[filter "z"]\n\tsmudge = {smudge}\n')
    return config


@pytest.fixture
def requester(tmp_path: Path) -> tuple[Path, Path]:
    """
    The main checkout ``M``, whose one commit selects filter ``z`` for every file,
    and the linked worktree ``W`` a requester runs in, both resolved.
    """
    main = (tmp_path / "M").resolve()
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "a.txt").write_text("a\n")
    (main / ".gitattributes").write_text("* filter=z\n")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "init")
    linked = (tmp_path / "W").resolve()
    git(main, "worktree", "add", "-q", str(linked), "-b", "w")
    return main, linked


def decoy(requester: tuple[Path, Path], tmp_path: Path) -> Path:
    """
    The requester's ``.git`` file rewritten to name an admin directory in a clone it
    made, which names it back (``worktree``'s module docstring). Returns the clone,
    whose ``config`` the requester wrote whole.
    """
    main, linked = requester
    made = (tmp_path / "D").resolve()
    git(tmp_path, "clone", "-q", str(main), str(made))
    admin = made / ".git" / "worktrees" / "W"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{linked / '.git'}\n")
    (admin / "commondir").write_text("../..\n")
    (admin / "HEAD").write_text(git(linked, "rev-parse", "HEAD"))
    (admin / "index").write_bytes((main / ".git" / "worktrees" / "W" / "index").read_bytes())
    (linked / ".git").write_text(f"gitdir: {admin}\n")
    return made


def request_path(directory: Path, *, guarded: bool = True) -> object:
    """
    The request's git as ``app`` runs it: the park's read, then on approve the plan
    from that read and the worktree made. Returns what ``make_worktree`` said, or
    the hold.
    """
    with worktree.untrusted() if guarded else nullcontext():
        read = launcher.read_checkout(str(directory))
    plan = launcher.plan_worktree(read, BRANCH, {})
    if isinstance(plan, launcher.WorktreeHeld):
        return plan
    with worktree.untrusted() if guarded else nullcontext():
        return launcher.make_worktree(plan, launcher.UnfinishedWorktrees())


def assert_held_for(answer: object, key: str, config: Path) -> None:
    """A guarded read's hold that names the include and where it is."""
    assert isinstance(answer, launcher.WorktreeHeld), answer
    assert key in answer.reason
    assert str(config) in answer.reason
    assert GUARDED in answer.reason


# -- the repository's own configuration ------------------------------------------------


def test_a_decoys_onbranch_include_of_a_filter_is_held_and_runs_nothing(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    made = decoy(requester, tmp_path)
    evil(made / ".git" / "evil.cfg", marks)
    git(made, "config", f"includeIf.onbranch:{BRANCH}.path", "evil.cfg")
    answer = request_path(requester[1])
    assert_held_for(answer, f"includeif.onbranch:{BRANCH}.path", made / ".git" / "config")
    assert ran(marks) == []


def test_a_gitdir_include_in_the_main_repositorys_config_is_held_and_runs_nothing(
    requester: tuple[Path, Path], marks: Path
) -> None:
    main, linked = requester
    evil(main / ".git" / "evil.cfg", marks)
    key = f"includeIf.gitdir:**/worktrees/{BRANCH}.path"
    git(main, "config", key, "evil.cfg")
    answer = request_path(linked)
    assert_held_for(answer, key.lower(), main / ".git" / "config")
    assert ran(marks) == []


def test_an_include_a_decoy_gains_after_the_read_refuses_a_guarded_make(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """The read was clean; the include is written before a guarded call makes the worktree."""
    made = decoy(requester, tmp_path)
    with worktree.untrusted():
        read = launcher.read_checkout(str(requester[1]))
    plan = launcher.plan_worktree(read, BRANCH, {})
    assert isinstance(plan, NewWorktree)
    evil(made / ".git" / "evil.cfg", marks)
    git(made, "config", f"includeIf.onbranch:{BRANCH}.path", "evil.cfg")
    with worktree.untrusted():
        made_it = launcher.make_worktree(plan, launcher.UnfinishedWorktrees())
    assert isinstance(made_it, launcher.WorktreeRefused), made_it
    assert GUARDED in made_it.reason
    assert ran(marks) == []
    assert BRANCH not in git(made, "branch", "--list")


def test_an_unconditional_include_in_the_repositorys_config_is_held(
    requester: tuple[Path, Path], marks: Path
) -> None:
    main, linked = requester
    (main / ".git" / "plain.cfg").write_text("[user]\n\tname = x\n")
    git(main, "config", "include.path", "plain.cfg")
    assert_held_for(request_path(linked), "include.path", main / ".git" / "config")
    assert ran(marks) == []


def test_new_task_is_not_refused_for_a_repository_include(
    requester: tuple[Path, Path], marks: Path
) -> None:
    """The operator typed New Task's directory (R1), so its git runs what it names."""
    main, linked = requester
    evil(main / ".git" / "evil.cfg", marks)
    git(main, "config", f"includeIf.gitdir:**/worktrees/{BRANCH}.path", "evil.cfg")
    assert request_path(linked, guarded=False) is None
    assert ran(marks) == ["z-smudge"]


# -- the operator's own configuration --------------------------------------------------


def test_the_operators_global_includes_are_allowed(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """
    A global file that includes another unconditionally, which includes a third, and
    one conditionally on the new worktree's branch: none names a driver the request
    needs, so it launches.
    """
    xdg = tmp_path.resolve() / "xdg"
    (xdg / "git").mkdir(parents=True)
    (xdg / "first.cfg").write_text("[include]\n\tpath = second.cfg\n")
    (xdg / "second.cfg").write_text("[user]\n\tname = operator\n")
    (xdg / "branch.cfg").write_text("[core]\n\tautocrlf = false\n")
    (xdg / "git" / "config").write_text(
        f"[include]\n\tpath = {xdg / 'first.cfg'}\n"
        f'[includeIf "onbranch:{BRANCH}"]\n\tpath = {xdg / "branch.cfg"}\n'
    )
    main, linked = requester
    (main / ".gitattributes").unlink()
    git(main, "commit", "-q", "-am", "no filter")
    git(linked, "reset", "-q", "--hard", "main")
    assert request_path(linked) is None
    assert ran(marks) == []


def test_a_global_include_of_a_needed_filter_is_listed_and_refused_by_it(
    requester: tuple[Path, Path], marks: Path, tmp_path: Path
) -> None:
    """Not an include refusal: the driver is the operator's, listed, and emptied."""
    xdg = tmp_path.resolve() / "xdg"
    evil(xdg / "evil.cfg", marks)
    (xdg / "git").mkdir(parents=True)
    (xdg / "git" / "config").write_text(f"[include]\n\tpath = {xdg / 'evil.cfg'}\n")
    with worktree.untrusted():
        read = launcher.read_checkout(str(requester[1]))
        plan = launcher.plan_worktree(read, BRANCH, {})
        assert isinstance(plan, NewWorktree)
        answer = launcher.make_worktree(plan, launcher.UnfinishedWorktrees())
    # `status` meets the emptied clean filter before `worktree add` meets the smudge.
    assert isinstance(answer, launcher.UncommittedFound), answer
    assert answer.unread is not None and "clean filter 'z' failed" in answer.unread
    assert ran(marks) == []


# -- the listing ------------------------------------------------------------------------


def _entry(scope: str, origin: str, key: str, value: str) -> str:
    return f"{scope}\0{origin}\0{key}\n{value}\0"


@pytest.mark.parametrize(
    ("listed", "found"),
    [
        ("", ()),
        (_entry("global", "file:/h/.gitconfig", "include.path", "a.cfg"), ()),
        (_entry("system", "file:/etc/gitconfig", "includeif.onbranch:x.path", "b"), ()),
        (
            _entry("local", "file:.git/config", "includeif.onbranch:x.path", "e.cfg"),
            ("includeif.onbranch:x.path = 'e.cfg' in .git/config",),
        ),
        (
            _entry("global", "file:/h/.gitconfig", "include.path", "a")
            + _entry("worktree", "file:/r/config.worktree", "include.path", "w")
            + _entry("command", "command line:", "include.path", "c"),
            (
                "include.path = 'w' in /r/config.worktree",
                "include.path = 'c' in command line:",
            ),
        ),
        (_entry("later", "file:x", "include.path", "a\nb"), ("include.path = 'a\\nb' in x",)),
        ("local\0file:x\0", None),
        ("local\0file:x\0include.path\na", None),
    ],
)
def test_includes_outside_the_operators_scopes_are_read_from_the_listing(
    listed: str, found: tuple[str, ...] | None
) -> None:
    assert worktree.foreign_includes(listed) == found


def test_the_include_listing_runs_before_any_other_child(
    requester: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused include runs nothing else: not the driver listing, not the call."""
    main, linked = requester
    git(main, "config", "include.path", "x.cfg")
    argvs: list[list[str]] = []
    real = worktree._run

    def recorded(argv: list[str], env: dict[str, str], timeout: float) -> worktree._Ran:
        argvs.append(argv)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", recorded)
    with worktree.untrusted():
        answer = worktree.detect(str(linked))
    assert isinstance(answer, worktree.Unclassified)
    assert "include.path = 'x.cfg'" in answer.reason
    assert len(argvs) == 1
    assert "--show-scope" in argvs[0]


def test_an_include_listing_in_another_shape_is_the_calls_failure(
    requester: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listing that cannot be read as entries lists nothing, so the call is not run."""
    argvs: list[list[str]] = []

    def answered(argv: list[str], env: dict[str, str], timeout: float) -> worktree._Ran:
        argvs.append(argv)
        return worktree._Ran(0, "local\0file:x\0", "")

    monkeypatch.setattr(worktree, "_run", answered)
    with worktree.untrusted():
        answer = worktree.detect(str(requester[1]))
    assert answer == worktree.Unclassified(
        "git's listing of its configuration's includes could not be read"
    )
    assert len(argvs) == 1
