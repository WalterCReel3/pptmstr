"""
A hold on a request is a value with a kind, a one-line reason and, where one
exists, a way forward the row offers beside the disabled approve
(``model.RequestHeld``); and a worktree pptmstr made can be named as ``repo``.

One test for each way a request is held (a table where the cases differ only in
their setup), run through the request path's own functions with real git in scratch
repositories: ``app._measure_request`` at park, ``app._plan_requested`` at release
and ``app._make_requested`` on approve. What the row does with a hold is
``review.approve_line``, ``review.request_reading`` and ``review.apply_remedy``, and
``inbox.approval_controls`` draws it.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import json
import os
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from pptmstr import app, launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.bridge import Decision as GateDecision
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import (
    ByHand,
    Edit,
    HoldKind,
    NewWorktree,
    PendingApproval,
    ReadAgain,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
    TrustDirectory,
)
from pptmstr.ui import inbox, launcher, review
from tests.test_launch_requests_hooks import ignored, program, ran
from tests.test_launch_requests_repo_fixes import _release
from tests.test_spinoff_plan import (  # noqa: F401 - an autouse fixture, used by being here
    ARGS,
    BRANCH,
    ROOT,
    STACKED,
    _hermetic_git,
    _state,
    approve,
    commit,
    git,
    named,
    park,
    release,
)
from tests.test_spinoff_plan import (
    placed as placed,  # the fixture
)
from tests.test_spinoff_plan import (
    project as project,  # the fixture
)
from tests.test_spinoff_plan import (
    stacked as stacked,  # the fixture
)
from tests.test_spinoff_plan import (
    steward as steward,  # the fixture
)

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

OWN_WORDS = "which is pptmstr's own repository, or which cannot be resolved at all"


@pytest.fixture
def marks(tmp_path: Path) -> Path:
    directory = tmp_path / "marks"
    directory.mkdir()
    return directory


def parked(state: Any, cwd: Path, args: dict[str, Any], rid: str = "ask") -> Any:
    """The park as a session that is running and has a rung: the plan is a ``Requested*``."""
    live = Requester(ROOT, Policy.STRICT, False, str(cwd), 2)
    return asyncio.run(
        app._measure_request(state, rid, str(cwd), args, ROOT, live=lambda node: live)
    )


def hold(answer: object) -> RequestHeld:
    assert isinstance(answer, RequestHeld), answer
    return answer


def pending_for(resolved: Any, args: dict[str, Any] | None = None) -> PendingApproval:
    return PendingApproval(
        id="ask",
        node=ROOT,
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-1",
        raw_args=dict(args if args is not None else ARGS),
        summary="s",
        requested_at=1.0,
        resolved=resolved,
    )


def says_why(held: RequestHeld, args: dict[str, Any] | None = None) -> review.HeldLine:
    """
    A disabled approve has one line beside it: asked of every hold here, so none of
    them is a button with nothing said.
    """
    pending = pending_for(held, args)
    state = review.ReviewState()
    assert review.approve_held(state, pending)
    line = review.approve_line(state, pending)
    assert line is not None and line.text.strip() and "\n" not in line.text
    assert line.remedy == held.remedy
    return line


# -- the rung the row offers instead: a pure function, and the one predicate -------------


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("asked", list(Policy))
def test_the_highest_allowed_rung_is_the_highest_one_that_is_not_held(
    asked: Policy, own: bool
) -> None:
    got = launchrequest.highest_allowed(asked, own)
    assert launchrequest.rung(got) <= launchrequest.rung(asked)
    assert not launchrequest.holds_own(got, own)
    between = [
        each
        for each in Policy
        if launchrequest.rung(got) < launchrequest.rung(each) <= launchrequest.rung(asked)
    ]
    assert all(launchrequest.holds_own(each, own) for each in between)


@pytest.mark.parametrize(
    ("asked", "own", "allowed"),
    [
        (Policy.AUTONOMOUS, True, Policy.PERMISSIVE),
        (Policy.PERMISSIVE, True, Policy.PERMISSIVE),
        (Policy.STRICT, True, Policy.STRICT),
        (Policy.AUTONOMOUS, False, Policy.AUTONOMOUS),
    ],
)
def test_the_highest_allowed_rung_today(asked: Policy, own: bool, allowed: Policy) -> None:
    assert launchrequest.highest_allowed(asked, own) is allowed


@pytest.fixture
def own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """pptmstr's own main repository, run from a linked worktree of it, as this tree is."""
    main = (tmp_path / "src" / "pptmstr").resolve()
    main.mkdir(parents=True)
    git(main, "init", "-q", "-b", "main")
    commit(main, "a.txt")
    linked = (tmp_path / "wt" / "pptmstr" / "feature").resolve()
    git(main, "worktree", "add", "-q", "-b", "feature", str(linked))
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(linked))
    monkeypatch.setattr("pptmstr.region._OWN_REPOSITORY", {})
    return main


@pytest.mark.parametrize("policy", list(Policy))
def test_the_refusal_and_the_rung_the_row_offers_read_one_predicate(
    own: Path, policy: Policy
) -> None:
    refused = app._own_repository_refusal(policy, str(own)) is not None
    assert refused is launchrequest.holds_own(policy, True)
    allowed = launchrequest.highest_allowed(policy, True)
    assert app._own_repository_refusal(allowed, str(own)) is None


# -- own repository --------------------------------------------------------------------


def test_autonomous_on_pptmstrs_own_is_held_with_the_rung_as_its_remedy_and_keeps_its_plan(
    own: Path, steward: Path
) -> None:
    state = _state()
    args = named(own, policy="autonomous")
    held = hold(parked(state, steward, args))

    assert held.kind is HoldKind.OWN_REPO
    assert OWN_WORDS in held.reason
    # The separate clone is its second remedy (tests/test_spinoff_clone.py); the line
    # beside the button says it is unproven.
    assert held.line == (
        "autonomous would let the session write pptmstr's own git directory; "
        + app.CLONE_UNMEASURED
    )
    assert held.remedy == Edit("approve at permissive", (("policy", "permissive"),), approves=True)
    assert held.alternative is not None
    assert isinstance(held.plan, RequestedWorktree)
    assert held.plan.main_root == str(own) and held.plan.rung.asked is Policy.AUTONOMOUS
    # The reading the release plans from is kept, though the row is held.
    assert state.request_reads["ask"].directory == str(own)
    says_why(held, args)


def plans_drawn(rs: review.ReviewState, pending: PendingApproval, *, since: float) -> None:
    """The row drew every one-press remedy's plan, from ``since`` on, in frame 1."""
    reading = review.request_reading(rs, pending, note=False)
    assert isinstance(reading, RequestHeld)
    for remedy, plan in review.remedy_plans(rs, pending, reading):
        rs.plan_shown(pending.id, remedy.label, plan, 1, now=since)


def test_the_press_edits_the_rung_and_approves_once_the_body_has_been_whole_for_the_dwell(
    own: Path, steward: Path
) -> None:
    import time

    state = _state()
    args = named(own, policy="autonomous")
    held = hold(parked(state, steward, args))
    pending = pending_for(held, args)
    rs = review.ReviewState()
    sink = _Deciding()
    remedy = held.remedy
    assert isinstance(remedy, Edit)

    # Too soon: the edit is kept, nothing is sent, and the row says why.
    plans_drawn(rs, pending, since=time.monotonic() - 10.0)
    rs.body_shown(review.INBOX, pending.id, 0, frame=1, now=time.monotonic())
    review.apply_remedy(cast(Bridge, sink), rs, pending, remedy)
    assert not sink.decided and rs.refusal is not None and rs.refusal.text == review.TOO_SOON
    assert json.loads(rs.edits[pending.id])["policy"] == "permissive"

    # The body whole for longer than the dwell (the run starts again with a fresh state).
    rs = review.ReviewState()
    plans_drawn(rs, pending, since=time.monotonic() - 10.0)
    rs.body_shown(review.INBOX, pending.id, 0, frame=1, now=time.monotonic() - 10.0)
    review.apply_remedy(cast(Bridge, sink), rs, pending, remedy)
    sent = sink.decided[pending.id]
    assert sent.approved and sent.edited_args == {**args, "policy": "permissive"}
    assert sent.edited_args != dict(pending.raw_args)  # the edit the gate stamps


def test_the_rung_edit_is_read_purely_and_any_other_edit_is_read_again(
    own: Path, steward: Path
) -> None:
    state = _state()
    args = named(own, policy="autonomous")
    held = hold(parked(state, steward, args))
    pending = pending_for(held, args)

    def reading(edit: dict[str, Any]) -> object:
        rs = review.ReviewState()
        rs.edits[pending.id] = json.dumps(edit)
        return review.request_reading(rs, pending, now=1.0)

    lifted = reading({**args, "policy": "permissive"})
    assert isinstance(lifted, RequestedWorktree)
    assert (lifted.rung.asked, lifted.rung.contained) == (Policy.PERMISSIVE, False)
    assert lifted.path == held.plan.path  # type: ignore[union-attr]
    # Not the remedy's rung, or more than the remedy's field: read again, as any edit is.
    assert isinstance(reading({**args, "policy": "strict"}), review.Rereading)
    assert isinstance(
        reading({**args, "policy": "permissive", "branch": "another"}), review.Rereading
    )
    assert isinstance(reading({**args, "policy": "autonomous", "reason": "x"}), review.Rereading)


def test_the_release_launches_the_edited_rung_from_the_kept_reading_and_refuses_a_stale_one(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requester = Requester(ROOT, Policy.STRICT, False, str(steward))

    state = _state()
    assert isinstance(parked(state, steward, named(own, policy="autonomous")), RequestHeld)
    outcome, (spec,) = _release(state, monkeypatch, named(own, policy="permissive"), requester)
    assert isinstance(outcome, launchrequest.Launched), outcome
    assert spec.policy is Policy.PERMISSIVE

    # The kept reading is a worktree's plan and nothing more: a release that still asks
    # for the held rung plans from it, and is refused where the hold is asked again.
    stale = _state()
    assert isinstance(parked(stale, steward, named(own, policy="autonomous")), RequestHeld)
    outcome, launched = _release(stale, monkeypatch, named(own, policy="autonomous"), requester)
    assert isinstance(outcome, launchrequest.Refused), outcome
    assert OWN_WORDS in outcome.reason and launched == []


def test_a_rung_that_is_not_held_is_not_offered_another(own: Path, steward: Path) -> None:
    assert isinstance(parked(_state(), steward, named(own, policy="permissive")), NewWorktree)


def test_autonomous_in_pptmstrs_own_directory_is_held_with_the_same_remedy_and_plan(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    pptmstr's own checkout, in place, is held for the operator's trust as New Task
    asks it: trusting the directory and approving in one press, or the lower rung,
    each keeping the plan read at park.
    """
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(own))
    args = {"directory": str(own), "task": "t\nu", "reason": "r", "policy": "autonomous"}
    state = _state()
    held = hold(parked(state, steward, args))

    assert held.kind is HoldKind.UNTRUSTED
    assert isinstance(held.remedy, TrustDirectory)
    assert (held.remedy.label, held.remedy.directory) == (app.TRUST_REMEDY, str(own))
    assert held.alternative == Edit(
        "approve at permissive", (("policy", "permissive"),), approves=True
    )
    assert isinstance(held.plan, RequestedInPlace) and held.plan.directory == str(own)
    assert "pptmstr's own trees" in held.line  # type: ignore[operator]
    assert state.request_reads["ask"].in_place
    says_why(held, args)


# -- a branch or a path that is taken ---------------------------------------------------


def _taken(project: Path, placed: Path, how: str) -> None:
    if how == "branch":
        git(project, "branch", BRANCH)
    elif how == "path":
        (placed / BRANCH).mkdir(parents=True)
    elif how == "checked out elsewhere":
        git(project, "worktree", "add", "-q", "-b", BRANCH, str(placed.parent / "elsewhere"))
    else:
        raise AssertionError(how)


@pytest.mark.parametrize(
    ("how", "line"),
    [
        ("branch", f"the branch {BRANCH!r} already exists"),
        ("path", "is taken"),
        ("checked out elsewhere", f"a worktree is already at the path or on the branch {BRANCH!r}"),
    ],
)
def test_a_taken_branch_or_path_is_held_at_park_with_the_next_free_name(
    steward: Path, project: Path, placed: Path, how: str, line: str
) -> None:
    _taken(project, placed, how)
    state = _state()
    held = hold(park(state, steward, named(project)))

    assert held.kind is HoldKind.IN_USE
    assert line in (held.line or "")
    assert held.remedy == Edit(f"use branch {BRANCH}-2", (("branch", f"{BRANCH}-2"),))
    assert "ask" not in state.request_reads
    says_why(held)

    # The edit is read again like any, and plans.
    plan = park(state, steward, named(project, branch=f"{BRANCH}-2"))
    assert isinstance(plan, NewWorktree) and plan.branch == f"{BRANCH}-2"
    assert plan.path == str(placed / f"{BRANCH}-2")


def test_the_next_free_name_skips_the_names_that_are_taken_too(
    steward: Path, project: Path
) -> None:
    git(project, "branch", BRANCH)
    git(project, "branch", f"{BRANCH}-2")
    held = hold(park(_state(), steward, named(project)))
    assert held.remedy == Edit(f"use branch {BRANCH}-3", (("branch", f"{BRANCH}-3"),))


def test_with_no_free_name_the_requester_is_the_way_forward(steward: Path, project: Path) -> None:
    for each in ["", *[f"-{n}" for n in range(2, 10)]]:
        git(project, "branch", f"{BRANCH}{each}")
    held = hold(park(_state(), steward, named(project)))
    assert held.kind is HoldKind.IN_USE and isinstance(held.remedy, ByHand)
    says_why(held)


def test_an_in_use_outcome_on_approve_claims_nothing_about_when_it_was_taken(
    steward: Path, project: Path
) -> None:
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)
    release(state, steward, named(project))
    git(project, "branch", BRANCH)
    refused = approve(state)
    assert isinstance(refused, launcher.WorktreeRefused)
    assert refused.reason.startswith(f"the branch {BRANCH!r} or the path ")
    assert "is in use now" in refused.reason and "after the request parked" not in refused.reason


# -- uncommitted changes to tracked files ------------------------------------------------


def test_uncommitted_changes_are_held_at_park_and_the_remedy_leaves_them_behind(
    steward: Path, project: Path, placed: Path
) -> None:
    (project / "a.txt").write_text("changed\n")
    state = _state()
    held = hold(park(state, steward, named(project)))

    assert held.kind is HoldKind.UNCOMMITTED
    assert held.line == f"{project} has uncommitted changes the worktree will not have"
    assert held.remedy == Edit("leave them behind: base main", (("base", "refs/heads/main"),))
    says_why(held)

    # Applied, the edited call reads again and plans from the commit, with no question of
    # the checkout's working tree.
    plan = park(state, steward, named(project, base="refs/heads/main"))
    assert isinstance(plan, NewWorktree) and plan.base_ref == "refs/heads/main"
    assert plan.run_in == str(project) and plan.path == str(placed / BRANCH)


def test_a_change_to_an_untracked_file_is_not_held(steward: Path, project: Path) -> None:
    (project / "new.txt").write_text("new\n")
    assert isinstance(park(_state(), steward, named(project)), NewWorktree)


def test_a_named_base_asks_nothing_of_a_dirty_checkout(steward: Path, project: Path) -> None:
    (project / "a.txt").write_text("changed\n")
    assert isinstance(park(_state(), steward, named(project, base="main")), NewWorktree)


def test_a_checkout_that_is_not_on_a_branch_is_left_behind_by_its_commit(
    steward: Path, project: Path
) -> None:
    git(project, "checkout", "-q", "--detach")
    (project / "a.txt").write_text("changed\n")
    held = hold(park(_state(), steward, named(project)))
    sha = git(project, "rev-parse", "HEAD")
    assert held.remedy == Edit(f"leave them behind: base {sha[:12]}", (("base", sha),))


def test_status_that_cannot_be_read_is_held_with_a_read_again(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        worktree, "uncommitted", lambda directory, **kw: worktree.GitFailed("status", 128, "boom")
    )
    held = hold(park(_state(), steward, named(project)))
    assert held.kind is HoldKind.UNREAD and held.remedy == ReadAgain()
    assert "boom" in held.reason
    says_why(held)


def test_a_checkout_that_dirtied_after_the_park_is_still_held_on_approve(
    steward: Path, project: Path
) -> None:
    state = _state()
    assert isinstance(park(state, steward, named(project)), NewWorktree)
    release(state, steward, named(project))
    (project / "a.txt").write_text("changed\n")
    refused = approve(state)
    assert isinstance(refused, launcher.UncommittedFound)
    assert "commit or stash them and ask again" in refused.reason


# -- project settings, includes and filters ----------------------------------------------


def test_project_settings_a_request_may_not_load_are_held_with_new_task_as_the_way(
    steward: Path, project: Path
) -> None:
    hooks = project / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "x.sh").write_text("#!/bin/sh\n")
    git(project, "add", ".claude")
    git(project, "commit", "-q", "-m", "hooks")
    held = hold(park(_state(), steward, named(project)))
    assert held.kind is HoldKind.PROJECT
    assert held.remedy == ByHand("start it from New Task")
    says_why(held)


def test_a_checkout_that_needs_a_filter_is_held_with_new_task_as_the_way(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def needs_one(placement: Any, base: str) -> Any:
        record = worktree._RECORD.get()
        assert record is not None  # asked inside ``worktree.untrusted``
        record.needed_filter = True
        return worktree.Cleared(base)

    monkeypatch.setattr(worktree, "preflight", needs_one)
    held = hold(park(_state(), steward, named(project)))
    assert held.kind is HoldKind.PROJECT and held.reason == app.REQUEST_NEEDS_FILTER
    assert held.remedy == ByHand("start it from New Task")
    says_why(held)


# -- the checkout is not one to start from ----------------------------------------------


def test_a_directory_in_no_repository_is_held(steward: Path, tmp_path: Path) -> None:
    plain = (tmp_path / "plain").resolve()
    plain.mkdir()
    held = hold(park(_state(), steward, named(plain)))
    assert held.kind is HoldKind.NO_CHECKOUT
    says_why(held)


def test_a_subdirectory_of_a_checkout_is_held_and_the_top_level_is_the_remedy(
    steward: Path, project: Path
) -> None:
    (project / "sub").mkdir()
    held = hold(park(_state(), steward, named(project / "sub")))
    assert held.kind is HoldKind.NO_CHECKOUT
    assert held.remedy == Edit(f"name {project}", (("repo", str(project)),))
    says_why(held)


def test_a_bare_repository_is_held(steward: Path, project: Path, tmp_path: Path) -> None:
    bare = (tmp_path / "bare.git").resolve()
    git(tmp_path, "clone", "-q", "--bare", str(project), str(bare))
    held = hold(park(_state(), steward, named(bare)))
    assert held.kind is HoldKind.NO_CHECKOUT
    says_why(held)


def test_a_base_that_is_no_commit_is_held(steward: Path, project: Path) -> None:
    held = hold(park(_state(), steward, named(project, base="feat/nope")))
    assert held.kind is HoldKind.BASE
    says_why(held)


def test_a_repository_below_the_requester_is_held(steward: Path) -> None:
    nested = steward / "decoy"
    nested.mkdir()
    git(nested, "init", "-q", "-b", "main")
    commit(nested, "a.txt")
    held = hold(park(_state(), steward, named(nested)))
    assert held.kind is HoldKind.BELOW_REQUESTER
    says_why(held)


@pytest.mark.parametrize(
    "args",
    [
        {**ARGS, "branch": ""},
        {**ARGS, "grants": ["x"]},
        {**ARGS, "task": "x" * 100_000},
    ],
)
def test_a_call_the_handler_would_refuse_is_held_as_refused(
    steward: Path, project: Path, args: dict[str, Any]
) -> None:
    held = hold(park(_state(), steward, {**args, "repo": str(project)}))
    assert held.kind is HoldKind.REFUSED
    says_why(held)


def test_nothing_that_can_start_a_session_is_held_as_unavailable() -> None:
    state = _state()
    state.fake = True
    held = hold(park(state, Path("/x"), dict(ARGS)))
    assert held.kind is HoldKind.UNAVAILABLE
    says_why(held)


def test_a_directory_named_by_a_link_is_held_and_its_real_spelling_is_the_remedy(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    link = tmp_path / "link"
    link.symlink_to(project)
    args = {"directory": str(link), "task": "t\nu", "reason": "r"}
    held = hold(park(_state(), steward, args))
    assert held.kind is HoldKind.REFUSED
    assert held.remedy == Edit(f"name {project}", (("directory", str(project)),))
    says_why(held, args)


# -- a worktree pptmstr made, named as ``repo`` -----------------------------------------


def test_a_worktree_pptmstr_made_is_a_checkout_to_stack_on(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    where = placed / "feat-foundation-and-demo"
    state = _state()
    plan = parked(state, steward, named(where))

    assert isinstance(plan, RequestedWorktree), plan
    assert plan.base == stacked  # the worktree's HEAD, not the main checkout's
    assert (plan.main_root, plan.run_in) == (str(project), str(where))
    assert plan.path == str(placed / BRANCH)
    row = [text for _, text in inbox.request_said(pending_for(plan))]
    assert row[0].startswith(
        f"policy strict, not sandboxed; will make {placed / BRANCH}, a worktree of {project}"
    )
    assert f"from {stacked[:12]} (HEAD of the checkout)" in row[0]
    assert not any(text.startswith("worktree: ") for text in row)


def test_a_dirty_worktree_is_held_and_its_branch_is_the_remedy(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    where = placed / "feat-foundation-and-demo"
    (where / "b.txt").write_text("changed\n")
    state = _state()
    held = hold(park(state, steward, named(where)))

    assert held.kind is HoldKind.UNCOMMITTED
    assert held.remedy == Edit(
        f"leave them behind: base {STACKED}", (("base", f"refs/heads/{STACKED}"),)
    )
    says_why(held)
    plan = park(state, steward, named(where, base=f"refs/heads/{STACKED}"))
    assert isinstance(plan, NewWorktree) and plan.base == stacked
    assert plan.run_in == str(project)  # git runs in the main repository from here on


def test_a_worktree_with_a_named_base_runs_no_git_in_it_after_the_first_read(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    where = placed / "feat-foundation-and-demo"
    (where / "b.txt").write_text("changed\n")
    plan = park(_state(), steward, named(where, base="main"))
    assert isinstance(plan, NewWorktree) and plan.run_in == str(project)
    assert plan.base == git(project, "rev-parse", "main")


def test_a_worktree_not_placed_for_its_repository_is_held_and_the_main_repository_is_the_remedy(
    steward: Path, project: Path, placed: Path
) -> None:
    astray = placed.parent / "somewhere-else" / "w"
    git(project, "worktree", "add", "-q", "-b", "stray", str(astray))
    held = hold(park(_state(), steward, named(astray)))

    assert held.kind is HoldKind.WORKTREE_AS_REPO
    assert held.remedy == Edit(
        f"stack on it from {project}", (("repo", str(project)), ("base", "refs/heads/stray"))
    )
    assert "was not placed for" in (held.line or "")
    says_why(held)


def test_a_worktree_outside_pptmstrs_root_is_not_held_for_where_it_is(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    outside = (tmp_path / "mine").resolve()
    git(project, "worktree", "add", "-q", "-b", "mine", str(outside))
    assert isinstance(park(_state(), steward, named(outside)), NewWorktree)


def test_a_worktree_its_main_repository_does_not_list_is_held(
    steward: Path, project: Path, placed: Path, stacked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    where = placed / "feat-foundation-and-demo"
    real = worktree.list_worktrees
    monkeypatch.setattr(
        worktree,
        "list_worktrees",
        lambda directory, **kw: () if directory == str(project) else real(directory, **kw),
    )
    held = hold(park(_state(), steward, named(where)))
    assert held.kind is HoldKind.WORKTREE_AS_REPO
    assert f"{project} does not list {where} as one of its worktrees" == held.line
    says_why(held)


def test_a_worktree_whose_main_repository_cannot_be_listed_is_held_with_a_read_again(
    steward: Path, project: Path, placed: Path, stacked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    where = placed / "feat-foundation-and-demo"
    real = worktree.list_worktrees
    monkeypatch.setattr(
        worktree,
        "list_worktrees",
        lambda directory, **kw: (
            worktree.GitFailed("worktree list", 128, "boom")
            if directory == str(project)
            else real(directory, **kw)
        ),
    )
    held = hold(park(_state(), steward, named(where)))
    assert held.kind is HoldKind.UNREAD and held.remedy == ReadAgain()
    says_why(held)


def _aimed_at_a_decoy(project: Path, where: Path, decoy: Path) -> None:
    """
    ``where``'s ``.git`` rewritten to name an admin directory in a clone the
    requester made, which names it back: the module docstring's decoy.
    """
    git(decoy.parent, "clone", "-q", str(project), str(decoy))
    admin = decoy / ".git" / "worktrees" / "w"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{where / '.git'}\n")
    (admin / "commondir").write_text("../..\n")
    (admin / "HEAD").write_text(git(where, "rev-parse", "HEAD"))
    (admin / "index").write_bytes(
        (project / ".git" / "worktrees" / where.name / "index").read_bytes()
    )
    (where / ".git").write_text(f"gitdir: {admin}\n")


@pytest.fixture
def made(project: Path, placed: Path) -> Path:
    """A worktree pptmstr made, with one commit of its own."""
    where = placed / "w"
    git(project, "worktree", "add", "-q", "-b", "w", str(where))
    commit(where, "b.txt")
    return where


def test_a_decoy_the_worktree_was_aimed_at_runs_no_program_in_the_request_path(
    steward: Path, project: Path, placed: Path, made: Path, tmp_path: Path, marks: Path
) -> None:
    """
    A repository the requester built outside the worktree, named for the repository the
    worktree is placed under so that the placement check passes, with a hook, a
    monitor and a filter of its own. The park and the approve run none of them
    (``worktree.untrusted``), and the row says whose repository it is.
    """
    decoy = (tmp_path / "decoys" / project.name).resolve()
    decoy.parent.mkdir()
    _aimed_at_a_decoy(project, made, decoy)
    for hook in ("post-checkout", "reference-transaction"):
        program(decoy / ".git" / "hooks" / hook, marks, f"hook-{hook}")
    git(decoy, "config", "core.fsmonitor", str(program(tmp_path / "fsmonitor", marks, "fsmonitor")))
    git(decoy, "config", "filter.y.clean", str(program(tmp_path / "cleaner", marks, "clean")))
    (decoy / ".git" / "info" / "attributes").write_text("b.txt filter=y\n")
    os.utime(made / "b.txt", (1, 1))

    state = _state()
    plan = parked(state, steward, named(made))
    if isinstance(plan, RequestHeld):  # ``status`` wanted the filter: held, nothing ran
        assert plan.kind in (HoldKind.PROJECT, HoldKind.UNCOMMITTED, HoldKind.UNREAD)
    else:
        assert plan.main_root == str(decoy)
        row = [text for _, text in inbox.request_said(pending_for(plan))]
        assert f"main repository, as the requester's checkout claims it: {decoy}" in row
        release(state, steward, named(made))
        approve(state)
    assert ran(marks) == []


def test_without_untrusted_the_decoys_programs_do_run(
    project: Path, made: Path, tmp_path: Path, marks: Path
) -> None:
    """The control of the test above: the same decoy, asked outside ``untrusted``."""
    decoy = (tmp_path / "decoys" / project.name).resolve()
    decoy.parent.mkdir()
    _aimed_at_a_decoy(project, made, decoy)
    git(decoy, "config", "filter.y.clean", str(program(tmp_path / "cleaner", marks, "clean")))
    (decoy / ".git" / "info" / "attributes").write_text("b.txt filter=y\n")
    os.utime(made / "b.txt", (1, 1))
    worktree.uncommitted(str(made))
    assert ran(marks) == ["clean"]


def test_a_decoy_named_for_another_repository_is_held_as_not_placed_for_it(
    steward: Path, project: Path, made: Path, tmp_path: Path
) -> None:
    decoy = (tmp_path / "decoys" / "other-name").resolve()
    decoy.parent.mkdir()
    _aimed_at_a_decoy(project, made, decoy)
    held = hold(park(_state(), steward, named(made)))
    assert held.kind is HoldKind.WORKTREE_AS_REPO
    assert "was not placed for" in (held.line or "")


def test_a_relative_hooks_path_in_a_worktree_pptmstr_made_runs_nothing(
    steward: Path, project: Path, placed: Path, made: Path, marks: Path
) -> None:
    """E6 of the planning record: the operator names ``.githooks``, and the worktree holds them."""
    git(project, "config", "core.hooksPath", ".githooks")
    for hook in ("post-checkout", "reference-transaction"):
        program(made / ".githooks" / hook, marks, f"W-{hook}")
    ignored(project, ".githooks/")

    state = _state()
    plan = park(state, steward, named(made))
    assert isinstance(plan, NewWorktree), plan
    release(state, steward, named(made))
    assert approve(state) is None
    assert (placed / BRANCH).is_dir()
    assert ran(marks) == []


def test_that_hook_runs_when_the_worktree_is_made_outside_untrusted(
    steward: Path, project: Path, placed: Path, made: Path, marks: Path
) -> None:
    """The control of the test above."""
    git(project, "config", "core.hooksPath", ".githooks")
    for hook in ("post-checkout", "reference-transaction"):
        program(made / ".githooks" / hook, marks, f"W-{hook}")
    ignored(project, ".githooks/")
    plan = park(_state(), steward, named(made))
    assert isinstance(plan, NewWorktree)
    assert launcher.make_worktree(plan, launcher.UnfinishedWorktrees()) is None
    assert ran(marks) != []


# -- a request that names no repo: the repository its checkout claims --------------------


def test_the_main_repository_a_requesters_worktree_claims_is_held_when_it_lies_below_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd = (tmp_path / "steward").resolve()
    cwd.mkdir()
    below = str(cwd / "decoy")
    (cwd / "decoy").mkdir()
    read = launcher.CheckoutRead(str(cwd), worktree.LinkedWorktree(root=str(cwd), main_root=below))
    held = app._claimed_main_below(read, str(cwd))
    assert held is not None and held.kind is HoldKind.BELOW_REQUESTER
    assert below in held.reason and "claims" in held.reason
    says_why(held)

    # And through the park, where it holds the request before a plan is made.
    monkeypatch.setattr(launcher, "read_checkout", lambda directory, **kw: read)
    answer = asyncio.run(app._measure_request(_state(), "ask", str(cwd), dict(ARGS)))
    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.BELOW_REQUESTER


def test_the_requesters_own_worktree_whose_repository_is_elsewhere_is_not_held(
    steward: Path, project: Path, placed: Path, stacked: str
) -> None:
    where = placed / "feat-foundation-and-demo"
    plan = park(_state(), where, dict(ARGS))
    assert isinstance(plan, NewWorktree) and plan.main_root == str(project)


# -- the row ----------------------------------------------------------------------------


class _Deciding:
    """A bridge that keeps each decision it is sent."""

    def __init__(self) -> None:
        self.decided: dict[str, GateDecision] = {}

    def resolve(self, pending_id: str, decision: GateDecision) -> None:
        self.decided[pending_id] = decision


def test_a_request_being_read_again_has_a_line_beside_its_disabled_approve() -> None:
    pending = pending_for(dataclasses.replace(_plan(), path="/x"))
    state = review.ReviewState()
    state.rereads["ask"] = review.Reread(
        None, concurrent.futures.Future(), args={**ARGS, "reason": "old"}, repo_edited=False
    )
    assert review.approve_held(state, pending)
    line = review.approve_line(state, pending)
    assert line is not None and "being read" in line.text and line.remedy is None


def test_a_request_that_is_not_held_has_no_line() -> None:
    state = review.ReviewState()
    assert review.approve_line(state, pending_for(_plan())) is None
    assert review.approve_line(state, pending_for(None)) is None


def _plan() -> NewWorktree:
    return NewWorktree(
        run_in="/repo",
        main_root="/repo",
        branch="feat-x",
        path="/home/me/.pptmstr/worktrees/repo/feat-x",
        base="0123456789abcdef0123456789abcdef01234567",
    )


def _drawn(
    monkeypatch: pytest.MonkeyPatch, held: RequestHeld, pressed: str | None
) -> tuple[Any, Any]:
    from tests.conftest import draw_through

    fake = MagicMock()
    fake.input_text_with_hint.return_value = (False, "")
    fake.button.side_effect = lambda label: label == pressed
    draw_through(monkeypatch, fake)
    state, bridge = review.ReviewState(), MagicMock()
    inbox.approval_controls(state, bridge, pending_for(held), 0)
    return fake, state


def _texts(fake: Any) -> list[str]:
    return [call.args[1] for call in fake.text_colored.call_args_list if len(call.args) > 1]


def test_the_row_draws_the_reason_and_the_remedy_beside_the_disabled_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = RequestHeld(
        "long reason",
        HoldKind.OWN_REPO,
        Edit("approve at permissive", (("policy", "permissive"),), approves=True),
        line="autonomous would write it",
        plan=_plan(),
    )
    fake, state = _drawn(monkeypatch, held, pressed=None)
    assert fake.begin_disabled.call_args.args == (True,)
    assert "held: autonomous would write it" in _texts(fake)
    assert "approve at permissive##remedy" in [c.args[0] for c in fake.button.call_args_list]

    # Pressed with the plan it approves never drawn: nothing is edited or asked.
    fake, state = _drawn(monkeypatch, held, pressed="approve at permissive##remedy")
    assert "ask" not in state.edits
    assert state.refusal is not None and state.refusal.text == review.PLAN_TOO_SOON


def test_a_hold_with_a_way_done_elsewhere_says_it_beside_the_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = RequestHeld("r", HoldKind.PROJECT, ByHand("start it from New Task"), line="settings")
    fake, _ = _drawn(monkeypatch, held, pressed=None)
    assert "held: settings -- start it from New Task" in _texts(fake)
    assert not [c for c in fake.button.call_args_list if c.args[0].endswith("##remedy")]


def test_a_hold_with_no_remedy_still_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    fake, _ = _drawn(monkeypatch, RequestHeld("because", HoldKind.REFUSED), pressed=None)
    assert "held: because" in _texts(fake)


def test_a_read_again_remedy_asks_for_the_same_call_to_be_read_again() -> None:
    state = review.ReviewState()
    asked: list[dict[str, object]] = []

    def reread(pending: PendingApproval, args: dict[str, object]) -> Any:
        asked.append(args)
        return concurrent.futures.Future()

    state.reread = reread
    pending = pending_for(RequestHeld("x", HoldKind.UNREAD, ReadAgain()))
    review.apply_remedy(cast(Bridge, _Deciding()), state, pending, ReadAgain())
    assert asked == [dict(ARGS)]
    # One at a time: a reading in flight is not asked for twice.
    review.apply_remedy(cast(Bridge, _Deciding()), state, pending, ReadAgain())
    assert len(asked) == 1
    assert isinstance(review.request_reading(state, pending), review.Rereading)


# -- the row's one line comes first ------------------------------------------------------


def test_the_one_line_is_first_and_the_older_lines_it_makes_redundant_are_gone() -> None:
    plan = RequestedWorktree(
        **{f.name: getattr(_plan(), f.name) for f in dataclasses.fields(_plan())},
        rung=launchrequest_rung(),
    )
    said = inbox.request_said(pending_for(plan))
    texts = [text for _, text in said]
    assert texts[0].startswith(
        f"policy strict, not sandboxed; will make {plan.path}, a worktree of {plan.main_root}"
    )
    assert not any(text.startswith("worktree: ") for text in texts)
    assert not any(text.startswith(f"branch {plan.branch} from") for text in texts)


def launchrequest_rung() -> Any:
    from pptmstr.model import RequestRung

    return RequestRung(
        asked=Policy.STRICT, contained=False, requester=Policy.STRICT, requester_contained=False
    )
