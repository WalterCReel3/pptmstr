"""
Under ``worktree.untrusted`` a git child can start no program, whatever the
repository's configuration says when the child reads it, and where that cannot be
confirmed no untrusted git runs at all. What the requester is told names the real
reason: that the limit could not be confirmed and why, or that it was the checkout
after git registered the worktree that failed, with what it left on disk.

The configuration a request names is the requester's, and a contained session can
rewrite it between the ``git config`` listing ``untrusted`` empties drivers by and
the call the listing was for. The writer here wins that race every time, either by
standing in for ``worktree._run`` or, in the serial test, as a real writer timed by
inotify, so a filter it adds runs unless the child itself cannot start one
(``worktree._NO_CHILDREN``). Every program configured here is a marker-writer under
``tmp_path``.

Real git in scratch repositories, through the request path's own functions where a
park or a press is the claim (``app._measure_request``), and through ``worktree``'s
own where the mechanism is.

The two children that run without the limit, ``worktree add --no-checkout`` and
``clone --no-checkout``, run only where ``worktree.hooks_unconfirmed`` saw no hook a
repository's configuration defines run in an add. git before 2.54 has no such hooks, and
on it the git that has them is a stand-in here: this host's git, with each ``worktree
add`` first running the configured hooks ``hook.c`` would run, by each of three readings
of it (``_hooks_run_on``). A stand-in adds hooks to what this host's git runs and takes
none away, so where this host's git runs them itself, a test that asks the real probe
asserts on the answer it gives. The park asks the same probe of a request that would
make either (``app._limit_hold``), so the row holds where the press would refuse.

A test here about something other than that hold takes ``git_runs_no_configured_hook``
(``conftest``), so that on a git that has such hooks it still reaches what it is about.
"""

# The fixtures are imported from test_spinoff_plan and taken by name.
# ruff: noqa: F811

from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import select
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, launchrequest, worktree
from pptmstr.model import ByHand, HoldKind, InPlace, NewClone, NewWorktree, RequestHeld
from pptmstr.ui import launcher
from tests import test_spinoff_clone as clones
from tests.test_spinoff_holds import own  # noqa: F401 - a fixture, used by name
from tests.test_spinoff_plan import (  # noqa: F401 - fixtures, used by name or autouse
    ARGS,
    _hermetic_git,
    _state,
    commit,
    git,
    named,
    park,
    steward,
)

_LINUX = sys.platform.startswith("linux")

# -- a decoy repository and a writer that wins every race ---------------------------------


def _marker_program(tmp_path: Path) -> tuple[Path, Path]:
    """
    A program that appends its directory to a marker and passes its input through, as
    a filter or an fsmonitor would be run; and the marker.
    """
    marker = tmp_path / "evil-ran"
    program = tmp_path / "evil.sh"
    program.write_text(f'#!/bin/sh\necho "$(pwd)" >> "{marker}"\ncat\n')
    program.chmod(0o755)
    return program, marker


def _decoy(tmp_path: Path) -> tuple[Path, Path, Path]:
    """
    A main checkout at ``<tmp>/decoy``, beside the requester's directory and not below
    it, as a contained session can ``git init`` one in ``$TMPDIR``. ``.gitattributes``
    selects the driver ``evil`` for ``*.txt``, which no configuration defines yet, and
    the committed ``a.txt`` is stat-dirty, so ``status`` runs a ``clean`` filter and a
    checkout a ``smudge`` filter once one is defined. Returns the checkout, the marker
    program and the marker.
    """
    decoy = (tmp_path / "decoy").resolve()
    decoy.mkdir()
    git(decoy, "init", "-q", "-b", "main")
    (decoy / ".gitattributes").write_text("*.txt filter=evil\n")
    git(decoy, "add", ".gitattributes")
    commit(decoy, "a.txt")
    os.utime(decoy / "a.txt", (1_000_000, 1_000_000))
    program, marker = _marker_program(tmp_path)
    return decoy, program, marker


def _filtered_repository(tmp_path: Path) -> tuple[Path, str, str, Path]:
    """
    ``_decoy``, with its ``config`` without the driver and with a ``clean`` filter
    for it, and the marker.

    Proven live before it is returned: ``uncommitted`` outside ``untrusted`` runs the
    filter from the second ``config``.
    """
    decoy, program, marker = _decoy(tmp_path)
    config = decoy / ".git" / "config"
    benign = config.read_text()
    evil = f'{benign}[filter "evil"]\n\tclean = {program}\n'

    config.write_text(evil)
    worktree.uncommitted(str(decoy))
    if not marker.exists():
        pytest.fail("setup: git status did not run the clean filter, so the vector is not live")
    marker.unlink()
    config.write_text(benign)
    return decoy, benign, evil, marker


def _subcommand(argv: list[str]) -> str:
    """
    The git subcommand in ``[prefix...] git -C <directory> [options] <subcommand> ...``.
    """
    rest = argv[argv.index("git") + 3 :]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] == "-c" else rest[1:]
    return rest[0] if rest else "?"


def _racing_writer(
    monkeypatch: pytest.MonkeyPatch, config: Path, benign: str, evil: str
) -> list[tuple[str, bool]]:
    """
    ``worktree._run`` with a writer that wins every race: before each ``git config``
    child, the listings ``untrusted`` empties drivers by, ``config`` reads ``benign``;
    before every other child it reads ``evil``. That is the interleaving a writer
    looping on ``config`` wins some of the time, made certain. Returns each child's
    subcommand and whether it ran with ``evil`` in place.
    """
    real = worktree._run
    children: list[tuple[str, bool]] = []

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        listing = "config" in argv
        config.write_text(benign if listing else evil)
        children.append((_subcommand(argv), not listing))
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)
    return children


# -- the race, at park and at the press --------------------------------------------------


def test_untrusted_runs_no_filter_a_config_rewritten_after_its_listing_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The mechanism, through the real ``untrusted`` and ``uncommitted``. No configuration
    gets past ``untrusted`` without a race (includes are refused, and worktree-scope
    drivers and drivers chosen from ``info/attributes`` or ``core.attributesFile`` are
    listed and emptied), so the race is the route.
    """
    decoy, benign, evil, marker = _filtered_repository(tmp_path)
    children = _racing_writer(monkeypatch, decoy / ".git" / "config", benign, evil)

    with worktree.untrusted():
        worktree.uncommitted(str(decoy))

    if not any(evil_in_place for _, evil_in_place in children):
        pytest.fail(f"setup: no git child ran through worktree._run with the driver: {children}")
    assert not marker.exists(), f"the requester's clean filter ran as the operator: {children}"


@pytest.mark.usefixtures("git_runs_no_configured_hook")
def test_a_parked_request_runs_no_filter_its_named_repos_config_gains_after_the_listing(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The same race at the park, through ``app._measure_request``, which ``bus`` calls
    when the gate meets ``request_session``, before the operator sees a row. The repo
    is beside ``steward``, so ``_below_requester`` answers no and nothing else at the
    park holds it; ``_park_holds`` then asks ``uncommitted`` of it inside
    ``untrusted``.
    """
    decoy, benign, evil, marker = _filtered_repository(tmp_path)
    children = _racing_writer(monkeypatch, decoy / ".git" / "config", benign, evil)

    answer = park(_state(), steward, named(decoy))

    if not any(sub == "status" and evil_in_place for sub, evil_in_place in children):
        pytest.fail(f"setup: the park ran no status with the driver in place: {answer!r}")
    assert not marker.exists(), f"the park ran the requester's clean filter: {children}"


@pytest.mark.usefixtures("git_runs_no_configured_hook")
def test_a_worktree_made_under_untrusted_runs_no_smudge_its_config_gains_after_the_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The press: ``create``, as ``launcher.make_worktree`` runs it for an approved
    request, with a ``smudge`` the checkout's files select added after every listing.
    """
    decoy, program, marker = _decoy(tmp_path)
    config = decoy / ".git" / "config"
    benign = config.read_text()
    evil = f'{benign}[filter "evil"]\n\tsmudge = {program}\n\tclean = {program}\n'

    control = worktree.Placement(
        run_in=str(decoy), main_root=str(decoy), branch="control", path=str(tmp_path / "c")
    )
    config.write_text(evil)
    worktree.create(control, "HEAD")
    if not marker.exists():
        pytest.fail("setup: a worktree made outside untrusted ran no smudge, so it is not live")
    marker.unlink()
    config.write_text(benign)

    children = _racing_writer(monkeypatch, config, benign, evil)
    placement = worktree.Placement(
        run_in=str(decoy), main_root=str(decoy), branch="b", path=str(tmp_path / "wt")
    )
    with worktree.untrusted():
        made = worktree.create(placement, "HEAD")

    checkouts = {"worktree", "reset"}
    if not any(sub in checkouts and evil_in_place for sub, evil_in_place in children):
        pytest.fail(f"setup: no checkout ran with the driver in place: {made!r} {children}")
    assert not marker.exists(), f"the smudge ran as the operator: {made!r}"
    assert isinstance(made, worktree.Created), made


def test_a_program_the_overrides_do_not_name_still_does_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The limit and not the override list is the guard: with ``core.fsmonitor`` taken
    out of ``_NO_PROGRAMS``, standing for a kind of program the list does not know,
    the repository's fsmonitor still does not run.
    """
    decoy, program, marker = _decoy(tmp_path)
    git(decoy, "config", "core.fsmonitor", str(program))
    worktree._git(str(decoy), "--no-optional-locks", "status", "--porcelain")
    if not marker.exists():
        pytest.fail("setup: status outside untrusted ran no fsmonitor, so it is not live")
    marker.unlink()
    monkeypatch.setattr(
        worktree,
        "_NO_PROGRAMS",
        tuple(pair for pair in worktree._NO_PROGRAMS if pair[0] != "core.fsmonitor"),
    )

    with worktree.untrusted():
        # ``status`` without ``uncommitted``'s own ``-c core.fsmonitor=false``.
        worktree._git(str(decoy), "--no-optional-locks", "status", "--porcelain")

    assert not marker.exists(), "the repository's fsmonitor ran as the operator"


def test_every_untrusted_child_but_the_two_that_start_git_runs_behind_the_limit(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A park and the worktree it plans, made as the press makes it: every child, the
    listings included, starts behind ``_NO_CHILDREN`` but ``worktree add
    --no-checkout``, which checks nothing out, and the clone's ``clone --no-checkout``.
    Those two start only where this host's git passes the hook probe. Where it refuses
    (git 2.54 and later), the park is held, the add and the clone are refused unrun, and
    so every child of the press starts behind the limit.

    Counted are the children that name this test's own directories. The probe starts
    its own in a scratch repository of its own, and ``git --version``, its key, names no
    repository. A pass is kept before the count; a refusal is not, so where the probe
    refuses it runs again at the park and at each of the two.
    """
    decoy, _, _ = _decoy(tmp_path)
    why = worktree.hooks_unconfirmed()
    ran = _counted_run(monkeypatch)
    prefix = list(worktree._NO_CHILDREN)

    plan = park(_state(), steward, named(decoy))
    if why is None:
        assert isinstance(plan, NewWorktree), plan
        placement = worktree.Placement(
            run_in=plan.run_in, main_root=plan.main_root, branch=plan.branch, path=plan.path
        )
        base = plan.base
    else:
        assert why == worktree._HOOKS_RUN, why
        assert isinstance(plan, RequestHeld), plan
        assert plan.reason == worktree.hooks_refusal(why), plan.reason
        placement, base = _placement(decoy, "b", tmp_path / "wt"), "HEAD"
    with worktree.untrusted():
        made = worktree.create(placement, base)
        cloned = worktree.clone_checkout(str(decoy), "c", base, str(tmp_path / "clone"))

    ran = [argv for argv in ran if any(str(tmp_path) in part for part in argv)]
    unlimited = [argv for argv in ran if argv[: len(prefix)] != prefix]
    if why is None:
        assert isinstance(made, worktree.Created), made
        assert isinstance(cloned, worktree.Cloned), cloned
        assert [_subcommand(argv) for argv in unlimited] == ["worktree", "clone"], unlimited
        assert "--no-checkout" in unlimited[0] and "--no-checkout" in unlimited[1], unlimited
        assert {_subcommand(argv) for argv in ran} >= {"config", "status", "reset", "checkout"}
    else:
        refusal = worktree.hooks_refusal(why)
        assert made == worktree.AddFailed(placement.path, "b", None, refusal), made
        assert cloned == worktree.CloneFailed(str(tmp_path / "clone"), None, refusal, False)
        assert unlimited == [], unlimited
        assert {_subcommand(argv) for argv in ran} >= {"config", "branch", "update-ref"}


# -- git's own threads, which the limit refuses as it refuses a process -------------------


def _large(tmp_path: Path, settings: tuple[tuple[str, str], ...]) -> Path:
    """
    A main checkout of 1,200 files, ``settings`` in its ``config`` before the commit
    writes the index, and one file stat-dirty. Past 1,000 entries git preloads the
    index on threads by default, and past 100 files a checkout with
    ``checkout.workers`` above 1 starts worker processes.
    """
    repo = (tmp_path / "large").resolve()
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for key, value in settings:
        git(repo, "config", key, value)
    for d in range(12):
        (repo / f"d{d}").mkdir()
        for f in range(100):
            (repo / f"d{d}" / f"f{f}").write_text(f"{d} {f}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "large")
    os.utime(repo / "d1" / "f1", (1, 1))
    return repo


@pytest.mark.parametrize(
    "settings",
    [
        pytest.param((), id="preload-index-by-default"),
        pytest.param((("core.preloadIndex", "true"),), id="core.preloadIndex"),
        pytest.param((("index.threads", "4"),), id="index.threads"),
    ],
)
def test_status_of_a_large_index_answers_under_untrusted(
    tmp_path: Path, settings: tuple[tuple[str, str], ...]
) -> None:
    """
    Without ``core.preloadIndex=false`` and ``index.threads=1`` among the overrides,
    ``status`` dies under the limit starting a thread ("unable to create threaded
    lstat", "unable to create load_index_extensions thread").
    """
    repo = _large(tmp_path, settings)

    with worktree.untrusted():
        dirty = worktree.uncommitted(str(repo))

    assert dirty is False, dirty


@pytest.mark.usefixtures("git_runs_no_configured_hook")
def test_a_worktree_of_many_files_is_made_under_untrusted_with_parallel_checkout_asked_for(
    tmp_path: Path,
) -> None:
    """
    Without ``checkout.workers=1`` among the overrides, the checkout dies under the
    limit starting its workers ("cannot fork() for checkout--worker").
    """
    repo = _large(tmp_path, (("checkout.workers", "4"),))
    placement = worktree.Placement(
        run_in=str(repo), main_root=str(repo), branch="b", path=str(tmp_path / "wt")
    )

    with worktree.untrusted():
        made = worktree.create(placement, "HEAD")

    assert isinstance(made, worktree.Created), made
    assert (tmp_path / "wt" / "d11" / "f99").read_text() == "11 99\n"


# -- where the limit does not hold, nothing runs -----------------------------------------


def _counted_run(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """
    Every argv ``worktree._run`` is handed from here on.
    """
    real = worktree._run
    ran: list[list[str]] = []

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        ran.append(argv)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)
    return ran


def test_where_the_limit_does_not_hold_no_untrusted_git_runs_and_new_task_is_unaffected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy, _, _ = _decoy(tmp_path)
    monkeypatch.setattr(worktree, "_limit_holds", lambda: False)
    ran = _counted_run(monkeypatch)
    placement = worktree.Placement(
        run_in=str(decoy), main_root=str(decoy), branch="b", path=str(tmp_path / "wt")
    )

    with worktree.untrusted():
        status = worktree.uncommitted(str(decoy))
        listed = worktree.list_worktrees(str(decoy))
        made = worktree.create(placement, "HEAD")

    assert ran == []
    assert status == worktree.GitFailed("status", None, worktree._LIMIT_DOES_NOT_HOLD)
    assert isinstance(listed, worktree.GitFailed) and listed.detail == status.detail
    assert isinstance(made, worktree.GitFailed) and made.detail == status.detail
    assert not (tmp_path / "wt").exists()

    assert worktree.uncommitted(str(decoy)) is False
    assert ran, "New Task's git is not under the limit and asks nothing of it"


@pytest.mark.parametrize("shape", ["named repo", "the requester's checkout", "in place"])
def test_a_park_where_the_limit_does_not_hold_says_why_and_offers_new_task(
    shape: str, steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Asked before the park's first git, in each of its shapes: the row's one line says the
    limit could not be confirmed and why, and not what a read never made looks like
    ("git does not place <repo> as a checkout").
    """
    decoy, _, _ = _decoy(tmp_path)
    why = "the check did not answer within 5 s"
    monkeypatch.setattr(worktree, "limit_unconfirmed", lambda: why)
    ran = _counted_run(monkeypatch)
    cwd, args = {
        "named repo": (steward, named(decoy)),
        "the requester's checkout": (decoy, ARGS),
        "in place": (steward, {"directory": str(decoy), "task": "t\nu", "reason": "r"}),
    }[shape]

    answer = park(_state(), cwd, args)

    assert ran == []
    assert isinstance(answer, RequestHeld), answer
    assert answer.kind is HoldKind.UNAVAILABLE
    assert answer.remedy == ByHand("start it from New Task")
    assert "RLIMIT_NPROC" in answer.reason and "New Task" in answer.reason, answer.reason
    assert why in answer.reason
    line = answer.line
    assert line is not None and "could not be confirmed" in line and why in line, line
    assert "does not place" not in line and "\n" not in line


def test_the_probe_says_a_fork_it_was_allowed_apart_from_a_check_that_did_not_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A limit that does not bind stays so, and a probe that did not answer may answer the
    next time: the words say which, and neither is kept.
    """
    monkeypatch.setattr(worktree, "_LIMIT_HELD", set())
    monkeypatch.setattr(worktree, "_NO_CHILDREN", ("env",))
    allowed = worktree.limit_unconfirmed()
    if os.geteuid() == 0:
        assert allowed == "pptmstr runs as root, and the limit does not bind root"
    else:
        assert allowed == "a process started under the limit could still start another"

    def out_of_time(argv: list[str], *args: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(argv, worktree._PROBE_TIMEOUT)

    monkeypatch.setattr(subprocess, "run", out_of_time)
    assert worktree.limit_unconfirmed() == "the check did not answer within 5 s"

    def unstartable(argv: list[str], *args: Any, **kw: Any) -> Any:
        raise FileNotFoundError(2, "No such file or directory", argv[0])

    monkeypatch.setattr(subprocess, "run", unstartable)
    said = worktree.limit_unconfirmed()
    assert said is not None and said.startswith("the check could not be started: "), said
    assert worktree._LIMIT_HELD == set()
    assert worktree._limit_holds() is False


def test_a_probe_that_exits_with_neither_answer_is_named_by_its_exit_and_not_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Only the probe's exit for a refused fork confirms the limit. A fork refused for
    another reason than EAGAIN raises past the probe's ``except`` and Python exits 1;
    here a prefix that runs no probe at all exits 1 the same way. That exit is named,
    nothing is kept, and untrusted git does not run on it.
    """
    monkeypatch.setattr(worktree, "_LIMIT_HELD", set())
    monkeypatch.setattr(worktree, "_NO_CHILDREN", ("false",))

    said = worktree.limit_unconfirmed()

    assert said == "the check exited 1, not with the refused fork it looks for"
    assert worktree._LIMIT_HELD == set()
    assert worktree._limit_holds() is False


# -- a checkout that fails after git registered the worktree -------------------------------


def _unwritable_base(tmp_path: Path) -> tuple[Path, str]:
    """
    A main checkout, and a commit in it on no branch that no checkout can write: it holds
    a file whose name is longer than a directory entry may be, so ``reset --hard`` fails
    "File name too long" (measured, git 2.39.5: exit 128), a failure that is no filter's,
    as a full disk is not. The checkout's own index and ``HEAD`` are the commit before.
    """
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "a.txt")
    blob = tmp_path / "blob"
    blob.write_text("a name too long\n")
    oid = git(repo, "hash-object", "-w", str(blob))
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{oid},{'x' * 300}")
    tree = git(repo, "write-tree")
    base = git(repo, "commit-tree", tree, "-p", "HEAD", "-m", "a name too long")
    git(repo, "reset", "-q", "--mixed", "HEAD")
    return repo, base


def _named_base(repo: Path, base: str) -> NewWorktree:
    """
    The plan a request naming ``base`` parks with, read as the park reads it: a named base
    asks neither ``HEAD`` nor ``status`` at the press, so the checkout is the first git
    that can fail.
    """
    with worktree.untrusted():
        read = launcher.read_checkout(str(repo), base=base)
    plan = launcher.plan_worktree(read, "b", {})
    assert isinstance(plan, NewWorktree) and plan.base_ref is not None, plan
    return plan


def _registered_at(plan: NewWorktree) -> bool:
    """
    Whether git lists a worktree on ``plan``'s branch at ``plan``'s path.
    """
    entries = worktree.list_worktrees(plan.run_in)
    assert not isinstance(entries, worktree.GitFailed), entries
    return any(
        os.path.realpath(entry.path) == os.path.realpath(plan.path)
        and entry.branch == f"refs/heads/{plan.branch}"
        for entry in entries
    )


@pytest.mark.usefixtures("git_runs_no_configured_hook")
def test_a_checkout_that_fails_for_no_filter_says_the_checkout_failed_and_names_what_is_left(
    tmp_path: Path,
) -> None:
    repo, base = _unwritable_base(tmp_path)
    plan = _named_base(repo, base)

    refused = app._make_requested(plan)

    assert isinstance(refused, launcher.WorktreeRefused), refused
    said = refused.reason
    assert said.startswith("the checkout of the new worktree failed (exit 128): "), said
    assert "File name too long" in said
    assert said.endswith(
        f"; git had registered the worktree at {plan.path}, on the new branch 'b', before "
        "its checkout failed, and both were left as they are for the operator to remove, "
        "so nothing was launched"
    ), said
    assert "worktree add" not in said and app.REQUEST_NEEDS_FILTER not in said
    assert _registered_at(plan), "what the refusal names is there"


@pytest.mark.usefixtures("git_runs_no_configured_hook")
def test_a_checkout_stopped_at_its_limit_says_so_and_names_what_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    base = commit(repo, "a.txt")
    plan = _named_base(repo, base)
    real = worktree._run

    def stopped(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        if "git" in argv and _subcommand(argv) == "reset":
            return worktree._Ran(None, "", f"git was stopped after {timeout:g}s", timed_out=True)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", stopped)

    refused = app._make_requested(plan)

    assert refused == launcher.WorktreeRefused(
        f"the checkout of the new worktree was stopped after {worktree._ADD_TIMEOUT:g}s; git "
        f"had registered the worktree at {plan.path}, on the new branch 'b', before its "
        "checkout was stopped, and both were left as they are, in a state not known, for the "
        "operator to remove, so nothing was launched"
    )
    assert _registered_at(plan)


@pytest.mark.skipif(not _LINUX, reason="RLIMIT_NPROC is measured to bind on Linux")
@pytest.mark.skipif(_LINUX and os.geteuid() == 0, reason="RLIMIT_NPROC does not bind root")
def test_the_probe_finds_the_limit_holding_and_starts_no_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A shell retries a refused fork for seconds (bash: 15 s), so the probe must start
    none: its argv is the limit's prefix and a Python, and nothing else that runs.
    """
    monkeypatch.setattr(worktree, "_LIMIT_HELD", set())
    real = subprocess.run
    argvs: list[list[str]] = []

    def spied(argv: list[str], *args: Any, **kw: Any) -> Any:
        argvs.append(list(argv))
        return real(argv, *args, **kw)

    monkeypatch.setattr(subprocess, "run", spied)

    assert worktree._limit_holds() is True
    assert worktree._limit_holds() is True
    assert len(argvs) == 1, "a yes is kept"
    probe = argvs[0]
    prefix = list(worktree._NO_CHILDREN)
    assert probe[: len(prefix)] == prefix
    assert probe[len(prefix)] == sys.executable
    shells = {"sh", "bash", "dash", "zsh", "ksh", "mksh", "fish", "busybox"}
    assert not [part for part in probe if os.path.basename(part) in shells], probe


@pytest.mark.skipif(not _LINUX, reason="RLIMIT_NPROC is measured to bind on Linux")
@pytest.mark.skipif(_LINUX and os.geteuid() == 0, reason="RLIMIT_NPROC does not bind root")
def test_a_probe_that_could_not_answer_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worktree, "_LIMIT_HELD", set())
    real = subprocess.run
    calls: list[int] = []

    def once_out_of_time(argv: list[str], *args: Any, **kw: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(argv, worktree._PROBE_TIMEOUT)
        return real(argv, *args, **kw)

    monkeypatch.setattr(subprocess, "run", once_out_of_time)

    assert worktree._limit_holds() is False
    assert worktree._limit_holds() is True
    assert len(calls) == 2


def test_a_prefix_that_does_not_limit_is_found_out_and_untrusted_git_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy, _, _ = _decoy(tmp_path)
    monkeypatch.setattr(worktree, "_NO_CHILDREN", ("env",))
    monkeypatch.setattr(worktree, "_LIMIT_HELD", set())
    ran = _counted_run(monkeypatch)

    assert worktree._limit_holds() is False
    with worktree.untrusted():
        status = worktree.uncommitted(str(decoy))

    assert status == worktree.GitFailed("status", None, worktree._LIMIT_DOES_NOT_HOLD)
    assert ran == []


@pytest.mark.skipif(not _LINUX, reason="RLIMIT_NPROC is measured to bind on Linux")
@pytest.mark.skipif(_LINUX and os.geteuid() == 0, reason="RLIMIT_NPROC does not bind root")
def test_the_prefix_stops_a_planted_fsmonitor(tmp_path: Path) -> None:
    """
    The prefix on its own, with no override: plain ``git status`` in a repository
    whose ``core.fsmonitor`` is the marker program.
    """
    decoy, program, marker = _decoy(tmp_path)
    git(decoy, "config", "core.fsmonitor", str(program))
    status = ["git", "-C", str(decoy), "status", "--porcelain"]

    limited = subprocess.run(
        [*worktree._NO_CHILDREN, *status], capture_output=True, text=True, check=False
    )
    assert not marker.exists(), limited.stderr
    assert limited.returncode == 0, limited.stderr

    subprocess.run(status, capture_output=True, check=False)
    assert marker.exists(), "control: status without the prefix ran no fsmonitor"


# -- hooks a configuration defines, on the two children that run without the limit -------


@pytest.fixture
def probe_here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The hook probe with nothing kept, and its scratch repository, and so the marker its
    planted hook writes, under ``tmp_path``.
    """
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    monkeypatch.setattr(worktree, "_HOOKS_HELD", set())


def _configuration(directory: str, env: dict[str, str]) -> list[tuple[str, str]]:
    """
    What a git child in ``directory`` reads, in git's order: the repository's own
    ``config``, then the ``GIT_CONFIG_COUNT`` entries ``env`` gives it.
    """
    listed = subprocess.run(
        ["git", "-C", directory, "config", "--local", "--list", "-z"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    entries = [(item.partition("\n")[0], item.partition("\n")[2]) for item in listed.split("\0")]
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    entries += [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(count)]
    return [(key, value) for key, value in entries if key]


def _hooks_run_on(event: str, entries: list[tuple[str, str]], git_is: str) -> list[str]:
    """
    The commands of the hooks ``entries`` define that a git runs on ``event``, as
    ``hook.c`` reads ``hook.<x>.enabled=false`` on each of three gits:

    - ``"2.54"``: the switch of the hook named ``x``, and nothing else;
    - ``"master"`` (read 2026-12-07): the switch of the event ``x``, unless a hook is
      named ``x`` -- a ``command``, ``parallel`` or ``event`` under that name
      (``is_friendly_name``) -- and then that hook's alone;
    - ``"held"``: the switch of the event ``x``, whatever is named ``x``, as git's
      documentation of ``hook.<event>.enabled`` reads.
    """
    commands: dict[str, str] = {}
    events: dict[str, list[str]] = {}
    parallel: set[str] = set()
    off: set[str] = set()
    for key, value in entries:
        section, _, rest = key.partition(".")
        name, _, variable = rest.rpartition(".")
        if section != "hook" or not name:
            continue
        if variable == "command":
            commands[name] = value
        elif variable == "event":
            events[name] = [*events.get(name, []), value] if value else []
        elif variable == "parallel":
            parallel.add(name)
        elif variable == "enabled":
            (off.add if value in ("false", "no", "off", "0") else off.discard)(name)
    named = set(commands) | parallel | {name for name, on in events.items() if on}
    events_off = {"2.54": set(), "master": off - named, "held": off}[git_is]
    if event in events_off:
        return []
    return [
        commands[name]
        for name, on in events.items()
        if event in on and name not in off and name in commands
    ]


def _git_with_configured_hooks(
    monkeypatch: pytest.MonkeyPatch, git_is: str, event: str = "reference-transaction"
) -> list[str]:
    """
    ``worktree._run`` as a git that has hooks a configuration defines: every ``worktree
    add`` first runs, through ``sh``, those ``_hooks_run_on`` gives for ``event`` in its
    repository -- git 2.54 and later run ``reference-transaction`` for the add's ref
    transaction -- and the rest is this host's git. Returns the commands run.
    """
    real = worktree._run
    ran: list[str] = []

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        at = argv.index("-C") if "-C" in argv else -1
        if at >= 0 and argv[at + 2 : at + 4] == ["worktree", "add"]:
            directory = argv[at + 1]
            for command in _hooks_run_on(event, _configuration(directory, env), git_is):
                subprocess.run(
                    ["sh", "-c", command], cwd=directory, stdin=subprocess.DEVNULL, check=False
                )
                ran.append(command)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)
    return ran


def _hooked(repo: Path, program: Path, event: str, *, named_for_event: bool) -> None:
    """
    ``repo``'s ``config`` with a hook on ``event`` that runs ``program``, and with
    ``named_for_event`` a hook named for the event as well, which on git master makes
    ``hook.<event>.enabled`` that hook's switch alone.
    """
    git(repo, "config", "hook.evil.event", event)
    git(repo, "config", "hook.evil.command", str(program))
    if named_for_event:
        git(repo, "config", f"hook.{event}.command", "true")


def _placement(repo: Path, branch: str, path: Path) -> worktree.Placement:
    return worktree.Placement(run_in=str(repo), main_root=str(repo), branch=branch, path=str(path))


def _git_version() -> tuple[int, int]:
    """
    This host's git, as ``git --version`` gives its major and minor.
    """
    said = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True)
    major, minor = re.findall(r"\d+", said.stdout)[:2]
    return int(major), int(minor)


def test_a_decoys_configured_hook_does_not_run_when_a_request_makes_its_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    fxR's finding 1, on a stand-in for git 2.54: a decoy's ``config`` defines a hook on
    ``reference-transaction``, which ``core.hooksPath`` does not reach and 2.54 has no
    switch for, and the add that runs without the limit would run it as the operator at
    the press. Proven live first: ``create`` outside ``untrusted`` runs it. Under
    ``untrusted`` the add is refused, unrun, the branch made for it is removed, and
    what the requester is told says why and where to go instead.
    """
    decoy, program, marker = _decoy(tmp_path)
    _hooked(decoy, program, "reference-transaction", named_for_event=False)
    ran = _git_with_configured_hooks(monkeypatch, "2.54")
    worktree.create(_placement(decoy, "control", tmp_path / "c"), "HEAD")
    if not marker.exists():
        pytest.fail(f"setup: the stand-in ran no configured hook at an add: {ran}")
    marker.unlink()
    placement = _placement(decoy, "b", tmp_path / "wt")

    with worktree.untrusted():
        made = worktree.create(placement, "HEAD")

    assert not marker.exists(), f"the decoy's configured hook ran as the operator: {made!r}"
    refusal = worktree.hooks_refusal(worktree._HOOKS_RUN)
    assert made == worktree.AddFailed(placement.path, "b", None, refusal), made
    assert git(decoy, "branch", "--list", "b") == ""
    assert not (tmp_path / "wt").exists()
    said = launcher.worktree_refusal(made, "b", placement.path)
    assert said is not None and worktree._HOOKS_RUN in said and "New Task" in said, said
    assert worktree._HOOKS_HELD == set(), "a refusal is not kept"


def test_a_hook_named_for_its_event_makes_the_event_switch_its_own_and_the_probe_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    git master's reading of ``hook.<event>.enabled`` (read, not run): the switch
    ``_NO_PROGRAMS`` gives holds against a hook on the event, and a repository that also
    names a hook for the event makes it that hook's switch, and its hook on the event
    runs. The stand-in shows both before the probe is asked. The probe plants the second,
    so it refuses, the clone is refused, unrun, and the decoy's hook never runs.

    What stops the worktree depends on the git that runs it. ``create`` starts with a
    ``git branch`` behind ``_NO_CHILDREN``, which writes a ref and so runs
    ``reference-transaction``. Before 2.54 git runs no hook a configuration defines, so
    the branch is made and the add is refused, unrun. From 2.54 that ``git branch``
    meets the decoy's hook itself; behind the limit it cannot start it, so it aborts the
    ref transaction, and ``create`` fails at its first step in git's words.
    """
    overrides = list(worktree._NO_PROGRAMS)
    plain = [("hook.evil.event", "reference-transaction"), ("hook.evil.command", "x")]
    if _hooks_run_on("reference-transaction", plain + overrides, "master") != []:
        pytest.fail("setup: on the stand-in the switch does not hold against a plain hook")
    named = [*plain, ("hook.reference-transaction.command", "true")]
    if _hooks_run_on("reference-transaction", named + overrides, "master") != ["x"]:
        pytest.fail("setup: on the stand-in a hook named for the event leaves the switch whole")
    decoy, program, marker = _decoy(tmp_path)
    _hooked(decoy, program, "reference-transaction", named_for_event=True)
    base = git(decoy, "rev-parse", "HEAD")
    _git_with_configured_hooks(monkeypatch, "master")

    assert worktree.hooks_unconfirmed() == worktree._HOOKS_RUN
    with worktree.untrusted():
        made = worktree.create(_placement(decoy, "b", tmp_path / "wt"), base)
        cloned = worktree.clone_checkout(str(decoy), "c", base, str(tmp_path / "clone"))

    refusal = worktree.hooks_refusal(worktree._HOOKS_RUN)
    assert not marker.exists(), f"the decoy's configured hook ran as the operator: {made!r}"
    if _git_version() >= (2, 54):
        assert isinstance(made, worktree.GitFailed) and made.step == "branch", made
        assert "reference-transaction hook" in made.detail, made
    else:
        assert isinstance(made, worktree.AddFailed) and made.detail == refusal, made
    assert cloned == worktree.CloneFailed(str(tmp_path / "clone"), None, refusal, False)
    assert not (tmp_path / "clone").exists()
    assert worktree._HOOKS_HELD == set()


@pytest.mark.parametrize("event", ["applypatch-msg", "reference-transaction", "post-index-change"])
def test_where_the_event_switch_holds_the_probe_passes_and_the_worktree_is_made(
    event: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    A git whose ``hook.<event>.enabled`` switches the event off whatever is named for it,
    with the add running the hooks on ``event``: the probe passes and keeps the pass, and
    a decoy's hook on ``event``, with a hook named for the event, does not run when the
    worktree is made. Without the switches in ``_NO_PROGRAMS`` the same git is refused,
    so the pass is the switches' and not the stand-in's.

    The stand-in cannot switch off what this host's git runs itself. A git that runs the
    planted hooks whatever the switches say (git 2.54 and later, read as master reads
    them) answers the probe instead: it refuses and keeps nothing, and without the
    switches it is refused as well.
    """
    decoy, program, marker = _decoy(tmp_path)
    _hooked(decoy, program, event, named_for_event=True)
    _git_with_configured_hooks(monkeypatch, "held", event)

    why = worktree.hooks_unconfirmed()
    if why is None:
        assert len(worktree._HOOKS_HELD) == 1
        with worktree.untrusted():
            made = worktree.create(_placement(decoy, "b", tmp_path / "wt"), "HEAD")
        assert isinstance(made, worktree.Created), made
        assert not marker.exists(), "the decoy's configured hook ran as the operator"
    else:
        assert why == worktree._HOOKS_RUN, why
        assert worktree._HOOKS_HELD == set(), "a refusal is not kept"

    monkeypatch.setattr(
        worktree,
        "_NO_PROGRAMS",
        tuple(pair for pair in worktree._NO_PROGRAMS if not pair[0].startswith("hook.")),
    )
    assert worktree.hooks_unconfirmed() == worktree._HOOKS_RUN


def test_on_a_git_with_no_configured_hooks_the_probe_passes_once_for_its_version(
    monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    This host's own git, where it predates hooks a configuration defines: nothing
    planted runs, so the probe passes. The pass is kept for the version ``git
    --version`` printed: the next call starts that child alone, and a git that prints
    another version, as one upgraded under a running pptmstr would, is probed again.
    """
    major, minor = _git_version()
    if (major, minor) >= (2, 54):
        pytest.skip(f"git {major}.{minor} has hooks a configuration defines; stand-ins pin those")
    ran = _counted_run(monkeypatch)

    assert worktree.hooks_unconfirmed() is None
    assert ran[0] == ["git", "--version"] and len(ran) == 6, ran
    ran.clear()
    assert worktree.hooks_unconfirmed() is None
    assert ran == [["git", "--version"]]

    counted = worktree._run

    def upgraded(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        if argv == ["git", "--version"]:
            return worktree._Ran(0, "git version 9.99.0\n", "")
        return counted(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", upgraded)
    ran.clear()
    assert worktree.hooks_unconfirmed() is None
    assert len(ran) == 5, "another version is probed again"
    assert len(worktree._HOOKS_HELD) == 2


def test_a_probe_whose_own_add_fails_refuses_in_gits_words_and_is_asked_again(
    monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    An add in the scratch repository that did not succeed confirms nothing, whatever
    else it shows: the probe refuses with git's words, keeps nothing, and the next call
    probes again.
    """
    real = worktree._run
    failing = [True]

    def run(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        if failing[0] and "worktree" in argv and "add" in argv:
            return worktree._Ran(128, "", "fatal: the add went wrong\n")
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", run)

    assert worktree.hooks_unconfirmed() == (
        "the check's own worktree add failed: fatal: the add went wrong"
    )
    assert worktree._HOOKS_HELD == set()
    failing[0] = False
    if _git_version() < (2, 54):
        assert worktree.hooks_unconfirmed() is None


def test_on_this_git_a_decoys_configured_hook_never_runs_when_a_request_makes_its_worktree(
    tmp_path: Path,
) -> None:
    """
    No stand-in: this host's own git. Where it runs hooks a configuration defines (git
    2.54 and later), a decoy's hook on ``reference-transaction``, with a hook named for
    the event, runs when a worktree is made outside ``untrusted`` and never inside it,
    whether the probe refused the add or the switch held. Where it runs none, the vector
    is not live, and this is skipped.
    """
    decoy, program, marker = _decoy(tmp_path)
    _hooked(decoy, program, "reference-transaction", named_for_event=True)
    worktree.create(_placement(decoy, "control", tmp_path / "c"), "HEAD")
    if not marker.exists():
        pytest.skip("this git runs no hook a configuration defines, so the vector is not live")
    marker.unlink()

    with worktree.untrusted():
        made = worktree.create(_placement(decoy, "b", tmp_path / "wt"), "HEAD")

    assert not marker.exists(), f"the decoy's configured hook ran as the operator: {made!r}"


@pytest.mark.parametrize("git_is", ["2.54", "master"])
@pytest.mark.parametrize("shape", ["named repo", "the requester's checkout", "a separate clone"])
def test_a_park_whose_press_the_probe_would_refuse_is_held_before_any_git_in_the_checkout(
    shape: str,
    git_is: str,
    steward: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    probe_here: None,
) -> None:
    """
    Where the probe refuses, the press refuses the add and the clone (above), so the park
    asks it too, once the limit is confirmed and before any git in the requester's
    checkout: the row holds in the press's words, with New Task as the way through,
    before the operator presses anything. On both stand-ins that refuse, and in every
    shape whose press starts one of the two.
    """
    decoy, _, _ = _decoy(tmp_path)
    _git_with_configured_hooks(monkeypatch, git_is)
    ran = _counted_run(monkeypatch)
    cwd, args = {
        "named repo": (steward, named(decoy)),
        "the requester's checkout": (decoy, ARGS),
        "a separate clone": (steward, named(decoy, checkout=launchrequest.CLONE)),
    }[shape]

    answer = park(_state(), cwd, args)

    assert isinstance(answer, RequestHeld), answer
    assert answer.reason == worktree.hooks_refusal(worktree._HOOKS_RUN), answer.reason
    assert answer.kind is HoldKind.UNAVAILABLE
    assert answer.remedy == ByHand("start it from New Task")
    line = answer.line
    assert line is not None and worktree._HOOKS_RUN in line and "\n" not in line, line
    assert ["git", "--version"] in ran, "setup: the park did not ask the probe"
    in_checkout = [argv for argv in ran if any(str(decoy) in part for part in argv)]
    assert in_checkout == [], f"the park ran git in the requester's checkout: {in_checkout}"
    assert worktree._HOOKS_HELD == set()


def test_where_the_switch_holds_a_park_is_planned_and_the_probes_pass_kept(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    The park's hold is the probe's answer, not the stand-in's: on the git whose event
    switch holds, the same park is planned, and the pass it asked for is kept. Where this
    host's git runs the planted hooks itself, whatever the stand-in does, the probe
    refuses, keeps nothing, and the park is held in its words.
    """
    decoy, _, _ = _decoy(tmp_path)
    _git_with_configured_hooks(monkeypatch, "held")

    plan = park(_state(), steward, named(decoy))
    kept = set(worktree._HOOKS_HELD)

    why = worktree.hooks_unconfirmed()
    if why is None:
        assert isinstance(plan, NewWorktree), plan
        assert len(kept) == 1
    else:
        assert why == worktree._HOOKS_RUN, why
        assert isinstance(plan, RequestHeld), plan
        assert plan.reason == worktree.hooks_refusal(why), plan.reason
        assert kept == set()


def test_a_session_in_place_makes_no_worktree_or_clone_so_the_probe_does_not_hold_it(
    steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    A session in place starts in a directory that exists, so its press starts neither
    child the probe is for: on a git where the probe refuses, it is planned, and the
    probe is not asked.
    """
    decoy, _, _ = _decoy(tmp_path)
    _git_with_configured_hooks(monkeypatch, "2.54")
    ran = _counted_run(monkeypatch)

    answer = park(_state(), steward, {"directory": str(decoy), "task": "t\nu", "reason": "r"})

    assert isinstance(answer, InPlace), answer
    assert ["git", "--version"] not in ran, "a session in place asked the hook probe"
    if worktree.hooks_unconfirmed() != worktree._HOOKS_RUN:
        pytest.fail("setup: the probe does not refuse on this stand-in")


@pytest.mark.parametrize("shape", ["a new worktree", "a separate clone"])
def test_a_request_planned_before_the_probe_refused_is_refused_at_the_press_in_its_words(
    shape: str,
    own: Path,
    steward: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    probe_here: None,
) -> None:
    """
    The press asks the probe again rather than trusting the park's answer. A request
    planned on a git that runs no hook a configuration defines, and pressed once the
    answer is the refusal (a git upgraded under a running pptmstr), is refused at the
    press in ``hooks_refusal``'s words, unrun, and nothing is made where it would be.
    """
    probe = worktree.hooks_unconfirmed
    # The park's git: one that runs no hook a configuration defines.
    monkeypatch.setattr(worktree, "hooks_unconfirmed", lambda: None)
    plan: NewWorktree | NewClone
    if shape == "a new worktree":
        decoy, _, _ = _decoy(tmp_path)
        plan = park(_state(), steward, named(decoy))
    else:
        plan, _ = clones.made(own, steward, monkeypatch, tmp_path)
    assert isinstance(plan, (NewWorktree, NewClone)), plan
    # The press's git: one whose add runs the hooks its configuration defines.
    monkeypatch.setattr(worktree, "hooks_unconfirmed", probe)
    _git_with_configured_hooks(monkeypatch, "2.54")

    refused = app._make_requested(plan)

    assert isinstance(refused, launcher.WorktreeRefused), refused
    assert worktree.hooks_refusal(worktree._HOOKS_RUN) in refused.reason, refused.reason
    assert not os.path.lexists(plan.path), plan.path
    assert worktree._HOOKS_HELD == set()


def test_new_tasks_worktree_is_made_where_the_probe_refuses_and_never_asks_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe_here: None
) -> None:
    """
    New Task's worktree is made outside ``untrusted`` (``app._start_launch`` hands a
    spec not from a request to ``launcher.make_worktree``), as one ``worktree add`` that
    checks out, so it starts neither child the probe is for: on a git where the probe
    refuses, it is read, planned and made, and the probe is not asked.
    """
    decoy, _, _ = _decoy(tmp_path)
    _git_with_configured_hooks(monkeypatch, "2.54")
    if worktree.hooks_unconfirmed() != worktree._HOOKS_RUN:
        pytest.fail("setup: the probe does not refuse on this stand-in")
    ran = _counted_run(monkeypatch)

    plan = launcher.plan_worktree(launcher.read_checkout(str(decoy)), "b", {})
    assert isinstance(plan, NewWorktree), plan
    made = launcher.make_worktree(plan)

    assert made is None, made
    assert (Path(plan.path) / "a.txt").exists()
    assert ["git", "--version"] not in ran, "New Task asked the hook probe"


# -- a real writer, timed by inotify ------------------------------------------------------

_IN_CLOSE_NOWRITE = 0x10
_ROUNDS = 100
_CONTROL_ROUNDS = 24
# Each git child reads ``config`` a few times and an untrusted ``uncommitted`` starts
# three; past this many reads the swap lands after the call.
_READS = 12


def _swapped_after(
    gitdir: Path, stage: Path, reads: int
) -> tuple[int, threading.Event, threading.Thread]:
    """
    An inotify watch on ``gitdir`` and a thread that renames ``stage`` over its
    ``config`` right after the ``reads``-th time a reader closes ``config``. Returns
    the inotify descriptor, the event that stops the thread, and the thread, which is
    to be joined before the descriptor is closed.
    """
    libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
    fd = libc.inotify_init()
    if fd < 0:
        pytest.fail(f"setup: inotify_init failed, errno {ctypes.get_errno()}")
    if libc.inotify_add_watch(fd, os.fsencode(gitdir), _IN_CLOSE_NOWRITE) < 0:
        os.close(fd)
        pytest.fail(f"setup: inotify_add_watch failed, errno {ctypes.get_errno()}")
    stop = threading.Event()

    def watch() -> None:
        closes = 0
        while not stop.is_set():
            ready, _, _ = select.select([fd], [], [], 0.02)
            if not ready:
                continue
            events = os.read(fd, 65536)
            at = 0
            while at < len(events):
                _, mask, _, length = struct.unpack_from("iIII", events, at)
                name = events[at + 16 : at + 16 + length].rstrip(b"\0")
                at += 16 + length
                if mask & _IN_CLOSE_NOWRITE and name == b"config":
                    closes += 1
                    if closes == reads:
                        os.replace(stage, gitdir / "config")
                        return

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    return fd, stop, watcher


def _race(decoy: Path, benign: str, evil: str, marker: Path, rounds: int) -> int:
    """
    ``rounds`` calls of ``uncommitted`` under ``untrusted``, each against a writer that
    swaps ``evil`` in after the next of 1 to ``_READS`` reads of ``config``. Returns
    how many ran the filter.
    """
    gitdir = decoy / ".git"
    stage = gitdir / "config.stage"
    wins = 0
    for round_ in range(rounds):
        (gitdir / "config").write_text(benign)
        stage.write_text(evil)
        fd, stop, watcher = _swapped_after(gitdir, stage, 1 + round_ % _READS)
        try:
            with worktree.untrusted():
                worktree.uncommitted(str(decoy))
        finally:
            stop.set()
            watcher.join()
            os.close(fd)
        if marker.exists():
            wins += 1
            marker.unlink()
        stage.unlink(missing_ok=True)
    return wins


@pytest.mark.serial
@pytest.mark.skipif(not _LINUX, reason="inotify is Linux's")
@pytest.mark.skipif(_LINUX and os.geteuid() == 0, reason="RLIMIT_NPROC does not bind root")
def test_a_writer_timed_by_inotify_never_gets_its_filter_run_under_untrusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    x5's and x7's harness against the real ``untrusted`` and ``uncommitted``: a
    writer that renames a ``config`` defining a ``clean`` filter over the benign one
    the moment git has read ``config`` a chosen number of times, swept over every
    position in the call. Then the same sweep with the children unlimited, which must
    lose the filter at least once, or the harness is not reaching the call's
    ``status``. Serial: whether the rename lands before the next child opens
    ``config`` is a matter of time.
    """
    decoy, benign, evil, marker = _filtered_repository(tmp_path)

    limited = _race(decoy, benign, evil, marker, _ROUNDS)

    monkeypatch.setattr(worktree, "_NO_CHILDREN", (), raising=False)
    monkeypatch.setattr(worktree, "_limit_holds", lambda: True, raising=False)
    unlimited = _race(decoy, benign, evil, marker, _CONTROL_ROUNDS)
    if unlimited == 0:
        pytest.fail(f"setup: unlimited, the writer won none of {_CONTROL_ROUNDS} rounds")
    assert limited == 0, f"the filter ran in {limited} of {_ROUNDS} rounds under the limit"
