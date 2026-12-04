"""
``request_session``: a request with no outcome on record, which pptmstr left by
quitting between ``request.json`` and ``outcome.json``.

The must-not-break: a request that may have launched is never counted as free,
and one that provably did not launch never holds a slot forever. "Provably" is
the disk: the launch makes the branch and then the worktree before any session
exists, so with ``request.json``'s planned path and branch both absent, and no
launch of it in flight here, it started nothing.

Real git, in scratch repositories under ``tmp_path``, with ``HOME`` moved there
so the planned worktree path is too.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from pptmstr import bus, launchrequest, launchrequestfile, worktree
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import (
    Asked,
    ByOperator,
    Launched,
    Open,
    Planned,
    Recorded,
    Refused,
    Request,
    Requester,
)
from pptmstr.model import NewWorktree
from tests.test_launch_requests import ROOT, AnsweringBridge, _released, _Requesting
from tests.test_launch_requests_count import _store

BASE = "0123456789abcdef0123456789abcdef01234567"


def git(cwd: Path, *args: str) -> str:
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
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A main checkout with one commit, and ``HOME`` under ``tmp_path``."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    main = (tmp_path / "repo").resolve()
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    git(main, "commit", "-q", "--allow-empty", "-m", "init")
    return main


def _orphan(request_id: str, planned: Planned | None, cwd: str = "/repo") -> None:
    """A request as a pptmstr that quit mid-launch left it: ``request.json`` alone."""
    request = Request(
        id=request_id,
        requester=Requester(ROOT, Policy.STRICT, False, cwd),
        asked=Asked(branch="b", task="t\nu", reason="r"),
        approval=ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=1.0,
        planned=planned,
    )
    assert isinstance(launchrequestfile.write_request(request), launchrequestfile.Written)


def _real_plan(
    request_id: str,
    cwd: str | None,
    branch: str,
    base: str | None = None,
    checkout: str | None = None,
) -> Planned | str:
    """
    What ``app._plan_requested`` hands the handler: ``plan_worktree`` of the
    checkout as the park read it, inside ``worktree.untrusted``.
    """
    from pptmstr.ui import launcher

    assert cwd is not None
    with worktree.untrusted():
        read = launcher.read_checkout(cwd, base)
    plan = launcher.plan_worktree(read, branch)
    return plan.reason if isinstance(plan, launcher.WorktreeHeld) else Planned.of(plan)


@dataclass
class _Planning(_Requesting):
    """A requester whose shell plans from its real checkout."""

    @property
    def plan_requested(self) -> Any:
        return _real_plan if self.wired else None


def _planned(repo: Path, branch: str) -> Planned:
    planned = _real_plan("", str(repo), branch)
    assert isinstance(planned, Planned)
    return planned


def _orphans(repo: Path, n: int = 3) -> list[Planned]:
    plans = [_planned(repo, f"orphan-{i}") for i in range(n)]
    for i, planned in enumerate(plans):
        _orphan(f"r-orphan-{i}", planned, str(repo))
    return plans


def _ask(session: _Requesting, **over: Any) -> str:
    bridge = AnsweringBridge(_store().snapshot())
    return asyncio.run(bus.request_session(session, bridge, ROOT, _released(**over)))  # type: ignore[arg-type]


def _files(directory: Path) -> list[str]:
    return sorted(str(p.relative_to(directory)) for p in directory.rglob("*"))


# -- what request.json records ---------------------------------------------------------


def test_a_release_records_the_worktree_its_launch_would_make(repo: Path) -> None:
    """
    The path is ``ui.launcher.plan_worktree``'s: the slug under the resolved
    ``placed_under``, and the branch is the one released.
    """
    from pptmstr.ui import launcher

    session = _Planning(cwd=str(repo))
    _ask(session)
    directory = launchrequestfile.request_dir(ROOT[0], "sess-req-toolu_01")
    assert directory is not None
    doc = json.loads((directory / launchrequestfile.REQUEST_NAME).read_text())

    expected = launcher.plan_worktree(launcher.read_checkout(str(repo)), "feat-x")
    assert isinstance(expected, NewWorktree)
    assert doc["planned"] == {
        "run_in": expected.run_in,
        "main_root": expected.main_root,
        "branch": "feat-x",
        "path": expected.path,
    }
    assert session.asked[0].planned == launchrequest.planned_of(doc)


def test_a_directory_that_is_no_checkout_is_refused_and_records_nothing(tmp_path: Path) -> None:
    """No plan, no record: every request.json the handler writes names a plan."""
    session = _Planning(cwd=str(tmp_path))
    said = _ask(session)
    assert said.startswith("No session was started:") and session.asked == []
    directory = launchrequestfile.request_dir(ROOT[0], "sess-req-toolu_01")
    assert directory is None or not (directory / launchrequestfile.REQUEST_NAME).exists()


@pytest.mark.parametrize(
    "doc",
    [
        None,
        {},
        {"planned": None},
        {"planned": {"run_in": "/r", "main_root": "/r", "branch": "b"}},
        {"planned": {"run_in": "/r", "main_root": "/r", "branch": "b", "path": 3}},
        {"planned": {"run_in": "/r", "main_root": "/r", "branch": "", "path": "/w/b"}},
        {"planned": {"run_in": "/r", "main_root": "/r", "branch": "b", "path": "w/b"}},
    ],
)
def test_a_plan_this_build_cannot_read_is_no_plan(doc: object) -> None:
    assert launchrequest.planned_of(doc) is None


# -- the pure count ----------------------------------------------------------------------


def test_only_a_planned_request_found_empty_is_left_out() -> None:
    planned = Planned("/r", "/r", "b", "/w/b")
    held = launchrequest.open_requests(
        (
            Recorded("r-cleared", None, planned),
            Recorded("r-there", None, Planned("/r", "/r", "c", "/w/c")),
            Recorded("r-unplanned", None),
            Recorded("r-done", Refused("no")),
        ),
        lambda _: None,
        parked=0,
        launched_nothing=frozenset({"r-cleared", "r-unplanned"}),
    )
    assert held == Open(unsure=("r-there", "r-unplanned"), worktrees=(("r-there", "/w/c"),))


def test_the_refusal_names_the_worktree_of_a_request_that_may_have_launched() -> None:
    said = launchrequest.count_refusal(
        Open(unsure=("r-a", "r-b"), parked=1, worktrees=(("r-a", "/w/a"),))
    )
    assert said is not None
    assert "request r-a (worktree /w/a), r-b" in said


# -- the handler, against the disk ----------------------------------------------------


def test_requests_that_cannot_have_launched_stop_counting(repo: Path) -> None:
    """Three orphans, nothing of any on disk: the fourth launches, and nothing is written."""
    _orphans(repo)
    where = launchrequestfile.request_dir(ROOT[0], "r-orphan-0")
    assert where is not None
    before = _files(where.parent)

    session = _Planning(cwd=str(repo))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})

    assert len(session.asked) == 1, said
    after = [f for f in _files(where.parent) if not f.startswith("sess-req-new")]
    assert after == before


def test_only_the_requests_found_empty_are_freed(repo: Path) -> None:
    """One orphan's worktree is there: the other two are freed, and it is not."""
    plans = _orphans(repo)
    Path(plans[1].path).mkdir(parents=True)
    for i in (0, 2):
        _orphan(f"r-full-{i}", None, str(repo))

    session = _Planning(cwd=str(repo))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})

    assert session.asked == []
    assert f"r-orphan-1 (worktree {plans[1].path})" in said
    assert "r-orphan-0" not in said and "r-orphan-2" not in said
    assert "r-full-0" in said and "r-full-2" in said


def test_a_worktree_on_disk_refuses_once_the_limit_is_reached(repo: Path) -> None:
    plans = _orphans(repo)
    for planned in plans:
        Path(planned.path).mkdir(parents=True)

    session = _Planning(cwd=str(repo))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})

    assert session.asked == []
    assert "the limit is 3" in said
    for i, planned in enumerate(plans):
        assert f"r-orphan-{i} (worktree {planned.path})" in said


def test_a_branch_made_without_its_worktree_still_counts(repo: Path) -> None:
    """The launch makes the branch first: a quit between the two leaves only it."""
    _orphans(repo)
    for i in range(3):
        git(repo, "branch", f"orphan-{i}")

    session = _Planning(cwd=str(repo))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})
    assert session.asked == [] and "the limit is 3" in said


def test_a_registered_worktree_whose_directory_is_gone_still_counts(repo: Path) -> None:
    plans = _orphans(repo)
    for i, planned in enumerate(plans):
        git(repo, "worktree", "add", "-q", planned.path, "-b", f"orphan-{i}")
        git(repo, "worktree", "lock", planned.path)
        git(repo, "branch", "-m", f"orphan-{i}", f"moved-{i}")
        subprocess.run(["rm", "-rf", planned.path], check=True)

    session = _Planning(cwd=str(repo))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})
    assert session.asked == [] and "the limit is 3" in said


def test_a_checkout_git_cannot_read_keeps_counting(tmp_path: Path) -> None:
    gone = str(tmp_path / "gone")
    for i in range(3):
        _orphan(f"r-orphan-{i}", Planned(gone, gone, f"orphan-{i}", f"{gone}-wt/{i}"))
    session = _Requesting(cwd=str(tmp_path))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})
    assert session.asked == [] and "the limit is 3" in said


def test_a_record_with_no_plan_keeps_counting(repo: Path) -> None:
    """A ``request.json`` written before plans were recorded: nothing to look at."""
    for i in range(3):
        _orphan(f"r-old-{i}", None, str(repo))
    session = _Planning(cwd=str(repo))
    said = _ask(session, **{launchrequest.REQUEST_KEY: "sess-req-new"})
    assert session.asked == [] and "request r-old-0, r-old-1, r-old-2" in said


def test_the_disk_is_asked_only_when_the_count_would_refuse(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Planned] = []
    real = launchrequestfile.launched_nothing

    def counting(planned: Planned) -> bool:
        asked.append(planned)
        return real(planned)

    monkeypatch.setattr(launchrequestfile, "launched_nothing", counting)
    _orphans(repo, n=2)
    _ask(_Planning(cwd=str(repo)), **{launchrequest.REQUEST_KEY: "sess-req-a"})
    assert asked == []

    _orphan("r-orphan-2", _planned(repo, "orphan-2"), str(repo))
    _ask(_Planning(cwd=str(repo)), **{launchrequest.REQUEST_KEY: "sess-req-b"})
    assert len(asked) == 3


def test_the_disk_is_asked_inside_worktree_untrusted(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both git reads are of the requester's checkout, which nobody typed."""
    seen: list[tuple[str, bool]] = []
    detect, preflight = worktree.detect, worktree.preflight

    def watched_detect(directory: str, **kw: Any) -> worktree.Checkout:
        seen.append(("detect", worktree._UNTRUSTED.get()))
        return detect(directory, **kw)

    def watched_preflight(placement: worktree.Placement, base: str) -> Any:
        seen.append(("preflight", worktree._UNTRUSTED.get()))
        return preflight(placement, base)

    monkeypatch.setattr(worktree, "detect", watched_detect)
    monkeypatch.setattr(worktree, "preflight", watched_preflight)
    _orphans(repo)
    seen.clear()
    # A shell that plans without git, so every read seen is the handler's own:
    # the disk look, and no detect, since the plan is the shell's.
    _ask(_Requesting(cwd=str(repo)), **{launchrequest.REQUEST_KEY: "sess-req-new"})
    assert ("preflight", True) in seen
    assert "detect" not in {what for what, _ in seen}
    assert all(untrusted for _, untrusted in seen)


# -- a launch in flight -------------------------------------------------------------------


@dataclass
class _Blocked(_Planning):
    """A shell whose launch waits on ``go``, as a worktree being made does."""

    go: asyncio.Event | None = None
    started: asyncio.Event | None = None
    calls: list[Request] = field(default_factory=list)

    @property
    def launch_requested(self) -> Any:
        async def launch(request: Request) -> launchrequest.Outcome:
            self.asked.append(request)
            assert self.go is not None and self.started is not None
            self.started.set()
            await self.go.wait()
            return Refused("stopped by the test")

        return launch


def test_a_launch_in_flight_counts_though_nothing_of_it_is_on_disk_yet(repo: Path) -> None:
    """
    Its ``request.json`` is written and its branch and worktree are not yet:
    the disk alone would call it free. A second release of the same id, refused
    as already recorded, does not take the mark away.
    """
    for planned in _orphans(repo, n=1):
        Path(planned.path).mkdir(parents=True)
    bridge = AnsweringBridge(_store().snapshot())

    async def run() -> tuple[str, str, str, str]:
        first = _Blocked(cwd=str(repo), go=asyncio.Event(), started=asyncio.Event())
        assert first.started is not None and first.go is not None
        flying = asyncio.create_task(
            bus.request_session(first, bridge, ROOT, _released())  # type: ignore[arg-type]
        )
        await first.started.wait()
        again = await bus.request_session(
            _Planning(cwd=str(repo)),  # type: ignore[arg-type]
            bridge,  # type: ignore[arg-type]
            ROOT,
            _released(),
        )
        # A third request whose worktree is there brings the count to the limit.
        third = _planned(repo, "orphan-third")
        Path(third.path).mkdir(parents=True)
        _orphan("r-orphan-third", third, str(repo))
        other = _Planning(cwd=str(repo))
        refused = await bus.request_session(
            other,  # type: ignore[arg-type]
            bridge,  # type: ignore[arg-type]
            ROOT,
            _released(**{launchrequest.REQUEST_KEY: "sess-req-second"}),
        )
        assert other.asked == []
        first.go.set()
        done = await flying
        # Refused and recorded: its slot is free again.
        later = _Planning(cwd=str(repo))
        freed = await bus.request_session(
            later,  # type: ignore[arg-type]
            bridge,  # type: ignore[arg-type]
            ROOT,
            _released(**{launchrequest.REQUEST_KEY: "sess-req-third"}),
        )
        assert len(later.asked) == 1, freed
        return again, refused, done, freed

    again, refused, done, _ = asyncio.run(run())
    assert "released once already" in again
    assert "the limit is 3" in refused and "sess-req-toolu_01" in refused
    assert "stopped by the test" in done
    assert bus._LAUNCHING == set()


def test_a_launch_that_raises_is_no_longer_in_flight(repo: Path) -> None:
    @dataclass
    class _Raising(_Planning):
        @property
        def launch_requested(self) -> Any:
            async def launch(request: Request) -> launchrequest.Outcome:
                raise RuntimeError("boom")

            return launch

    said = _ask(_Raising(cwd=str(repo)))
    assert "boom" in said
    assert bus._LAUNCHING == set()


# -- the count lock ------------------------------------------------------------------------


def test_the_count_lock_is_contended_from_two_event_loops() -> None:
    """
    A lock waited on in one ``asyncio.run`` belongs to that loop; the next run,
    contending the same session id, gets its own.
    """

    async def contend() -> None:
        lock = bus._counting("sess-contended")
        async with lock:
            waiter = asyncio.create_task(_take(lock))
            await asyncio.sleep(0)
            assert not waiter.done()
        await waiter

    async def _take(lock: asyncio.Lock) -> None:
        async with lock:
            pass

    asyncio.run(contend())
    asyncio.run(contend())


def test_a_launched_outcome_needs_no_disk_look(repo: Path) -> None:
    """``recorded`` reads a plan only for a request with no outcome."""
    planned = _planned(repo, "done")
    request = Request(
        id="r-done",
        requester=Requester(ROOT, Policy.STRICT, False, str(repo)),
        asked=Asked(branch="done", task="t\nu", reason="r"),
        approval=ByOperator(seen_at=1.0, edited=False),
        asked_args={},
        at=1.0,
        planned=planned,
    )
    assert isinstance(launchrequestfile.write_request(request), launchrequestfile.Written)
    launched = Launched("s-1", planned.path, "done", BASE)
    assert isinstance(
        launchrequestfile.write_outcome(request, launched, 2.0), launchrequestfile.Written
    )
    _orphan("r-quit", planned, str(repo))
    assert launchrequestfile.recorded(ROOT[0]) == (
        Recorded("r-done", launched),
        Recorded("r-quit", None, planned),
    )
