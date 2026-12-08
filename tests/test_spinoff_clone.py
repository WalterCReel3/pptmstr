"""
A request on pptmstr's own repository can be made a separate clone instead of a
linked worktree (``model.NewClone``, ``worktree.clone_checkout``), offered on the
held row as a second remedy beside the lower rung and never substituted for it.

Run through the request path's own functions with real git in scratch repositories:
``app._measure_request`` at park, ``app._plan_requested`` and
``app._launch_from_request`` at release, ``app._make_requested`` on approve, and
``review`` and ``inbox`` for what the row does with it. The ``own`` fixture is
pptmstr's own repository, run from a linked worktree of it, as this tree is.

Every test whose name states a hazard builds it: a source that plants hooks, a
filter and a decoy; a string that names another repository; a plan forged with
another source.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, cast

import pytest

from pptmstr import app, launchrequest, templates, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import (
    ByHand,
    Edit,
    HoldKind,
    NewClone,
    NewWorktree,
    RequestedClone,
    RequestedWorktree,
    RequestHeld,
    RequestRung,
)
from pptmstr.ui import inbox, launcher, review
from tests import test_approval_rows as rows
from tests.test_spinoff_holds import (
    _Deciding,
    hold,
    parked,
    pending_for,
    plans_drawn,
)
from tests.test_spinoff_holds import (
    marks as marks,  # the fixture
)
from tests.test_spinoff_holds import (
    own as own,  # the fixture
)
from tests.test_spinoff_plan import (  # noqa: F401 - an autouse fixture, used by being here
    BRANCH,
    ROOT,
    _hermetic_git,
    _state,
    commit,
    git,
    named,
)
from tests.test_spinoff_plan import (
    project as project,  # the fixture
)
from tests.test_spinoff_plan import (
    steward as steward,  # the fixture
)

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

RID = "ask"


def clone_args(repo: Path | str, **over: Any) -> dict[str, Any]:
    return named(repo, **{"policy": "autonomous", "checkout": launchrequest.CLONE, **over})


def homed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Where ``worktree.place`` puts a worktree of ``pptmstr``: under a home of its own."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    return home / ".pptmstr" / "worktrees" / "pptmstr"


def clone_of(answer: object) -> RequestedClone:
    assert isinstance(answer, RequestedClone), answer
    return answer


def released(
    state: Any,
    monkeypatch: pytest.MonkeyPatch,
    args: dict[str, Any],
    cwd: Path,
    *,
    policy_of_requester: Policy = Policy.STRICT,
) -> tuple[launchrequest.Outcome | str, list[Any]]:
    """
    The shell's half of a release as ``bus.request_session`` drives it: the plan
    (``_plan_requested``, with the checkout released) and then the launch, with
    ``_go`` taking the spec it is handed.
    """
    launched: list[Any] = []

    async def go(state: Any, spec: Any, shape: Any, origin: str) -> Any:
        launched.append(spec)
        return app.LaunchStarted("sess-new")

    monkeypatch.setattr(app, "_go", go)
    state.pool = object()
    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked), asked
    requester = Requester(ROOT, policy_of_requester, False, str(cwd))
    planned = app._plan_requested(
        state,
        RID,
        launchrequest.checkout_of(requester, asked),
        asked.branch,
        asked.base,
        asked.checkout,
    )
    if isinstance(planned, str):
        return planned, launched
    request = launchrequest.Request(
        id=RID,
        requester=requester,
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=True),
        asked_args=dict(args),
        at=2.0,
        planned=planned,
    )
    return asyncio.run(app._launch_from_request(state, request)), launched


# -- the argument -----------------------------------------------------------------------


def test_checkout_is_an_argument_the_requester_is_not_told_of() -> None:
    from pptmstr import bus

    assert "checkout" not in bus.REQUEST_SESSION.schema["properties"]
    assert "checkout" not in launchrequest.ARGUMENTS
    assert "checkout" in launchrequest.OPERATOR_ARGUMENTS


@pytest.mark.parametrize(
    ("over", "said"),
    [
        ({"checkout": "worktree"}, "checkout is 'clone' or omitted"),
        ({"checkout": 3}, "checkout must be text"),
        ({"branch": None, "directory": "/x", "checkout": "clone"}, "give directory alone"),
    ],
)
def test_checkout_is_clone_or_nothing_and_not_with_a_directory(
    over: dict[str, Any], said: str
) -> None:
    args = {"branch": "b", "task": "t\nu", "reason": "r", **over}
    args = {k: v for k, v in args.items() if v is not None}
    refused = launchrequest.stated(args)
    assert isinstance(refused, str) and said in refused


def test_checkout_clone_is_read_as_asked() -> None:
    asked = launchrequest.stated(
        {"branch": "b", "task": "t\nu", "reason": "r", "checkout": "clone"}
    )
    assert isinstance(asked, launchrequest.Asked) and asked.checkout == launchrequest.CLONE


# -- the plan, and the remedy on the held row --------------------------------------------


def test_autonomous_on_own_is_held_and_offers_the_clone_as_its_second_remedy(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    where = homed(monkeypatch, tmp_path)
    state = _state()
    args = named(own, policy="autonomous")
    held = hold(parked(state, steward, args))

    assert held.kind is HoldKind.OWN_REPO
    assert held.remedy == Edit("approve at permissive", (("policy", "permissive"),), approves=True)
    other = held.alternative
    assert isinstance(other, Edit) and other.approves
    assert other.label == "approve as a separate clone"
    assert other.set == (("checkout", "clone"),)
    clone = clone_of(other.plan)
    assert clone.source == str(own)
    # The row says what is not known, beside the button and in the body.
    assert "unmeasured (M1)" in cast(str, held.line)
    assert "M1" in held.reason and "git fetch" in held.reason
    # It is offered and not substituted: the hold stays, and the plan it keeps is the
    # worktree's.
    assert isinstance(held.plan, RequestedWorktree)
    assert clone.path == held.plan.path and clone.base == held.plan.base
    assert clone.path == str(where / BRANCH)
    assert (clone.rung, clone.project_rules) == (held.plan.rung, held.plan.project_rules)


def test_the_clone_stands_at_the_path_a_worktree_of_that_repository_would(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    where = homed(monkeypatch, tmp_path)
    plain = parked(_state(), steward, named(own, policy="permissive"))
    assert isinstance(plain, NewWorktree)
    clone = clone_of(parked(_state(), steward, clone_args(own)))
    placed_for = worktree.place(worktree.MainCheckout(root=str(own)), BRANCH)
    assert isinstance(placed_for, worktree.Placement)
    assert clone.path == plain.path == placed_for.path == str(where / BRANCH)


def test_a_rung_that_is_not_held_is_offered_no_clone(own: Path, steward: Path) -> None:
    plan = parked(_state(), steward, named(own, policy="permissive"))
    assert isinstance(plan, NewWorktree) and not isinstance(plan, NewClone)


def test_a_clone_is_asked_for_at_any_rung_and_shown_at_that_rung(own: Path, steward: Path) -> None:
    clone = clone_of(parked(_state(), steward, clone_args(own, policy="strict")))
    assert (clone.rung.asked, clone.rung.contained) == (Policy.STRICT, False)
    clone = clone_of(parked(_state(), steward, clone_args(own)))
    assert (clone.rung.asked, clone.rung.contained) == (Policy.AUTONOMOUS, True)


def test_a_session_in_place_is_offered_no_clone(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A clone stands where a worktree would, and a session in place makes none: whatever
    the hold offers instead, none of its remedies is a separate clone.
    """
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(own))
    args = {"directory": str(own), "task": "t\nu", "reason": "r", "policy": "autonomous"}
    held = hold(parked(_state(), steward, args))
    offered = [remedy for remedy in (held.remedy, held.alternative) if remedy is not None]
    assert offered, held
    for remedy in offered:
        assert getattr(remedy, "label", None) != app.CLONE_REMEDY, remedy
        if isinstance(remedy, Edit):
            assert ("checkout", launchrequest.CLONE) not in remedy.set, remedy
            assert not isinstance(remedy.plan, NewClone), remedy
    assert not isinstance(held.plan, NewClone)


# -- the hazard: a string that names another repository ---------------------------------


def test_a_clone_of_a_repository_that_is_not_pptmstrs_own_is_refused_and_makes_nothing(
    own: Path, steward: Path, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    where = homed(monkeypatch, tmp_path)
    state = _state()
    refused = hold(parked(state, steward, clone_args(project, policy="strict")))
    assert refused.kind is HoldKind.REFUSED
    assert "is not that repository" in refused.reason
    assert isinstance(refused.remedy, ByHand)
    assert "RID" not in state.request_reads and RID not in state.request_reads
    assert not where.exists()


def test_a_link_to_another_repository_is_not_the_source(
    own: Path, steward: Path, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``repo`` is a link whose name is pptmstr's own and whose target is a decoy."""
    homed(monkeypatch, tmp_path)
    link = tmp_path / "links" / "pptmstr"
    link.parent.mkdir()
    link.symlink_to(project)
    held = hold(parked(_state(), steward, clone_args(link, policy="strict")))
    assert held.kind is HoldKind.REFUSED


def test_a_link_to_pptmstrs_own_is_cloned_from_where_pptmstr_located_it(
    own: Path, steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    homed(monkeypatch, tmp_path)
    link = tmp_path / "links" / "elsewhere"
    link.parent.mkdir()
    link.symlink_to(own)
    clone = clone_of(parked(_state(), steward, clone_args(link, policy="strict")))
    assert clone.source == str(own) != str(link)


def test_the_source_is_the_one_pptmstr_located_whatever_checkout_of_it_is_named(
    own: Path, steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request names the worktree pptmstr runs from; the source is the main checkout."""
    homed(monkeypatch, tmp_path)
    linked = launcher.OWN_CHECKOUT
    assert linked != str(own)
    clone = clone_of(parked(_state(), steward, clone_args(linked, policy="strict")))
    assert clone.source == str(own)


def test_a_plan_forged_with_another_source_is_refused_before_anything_is_cloned(
    own: Path, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    where = homed(monkeypatch, tmp_path)
    app._own_repository()
    base = git(project, "rev-parse", "HEAD").strip()
    forged = NewClone(source=str(project), branch=BRANCH, path=str(where / BRANCH), base=base)
    assert app._clone_refusal(forged) is not None
    refused = app._make_requested(forged)
    assert isinstance(refused, launcher.WorktreeRefused) and "is not that" in refused.reason
    assert not where.exists()


def test_pptmstr_in_no_repository_has_nothing_to_clone(
    steward: Path, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed package: git finds no repository, so there is no source."""
    installed = tmp_path / "site-packages" / "pptmstr"
    installed.mkdir(parents=True)
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(installed))
    monkeypatch.setattr("pptmstr.region._OWN_REPOSITORY", {})
    assert app._clone_source(str(project)) is None
    assert app._clone_source(str(installed)) is None


# -- the pure lift on the row, and the press --------------------------------------------


def test_the_clone_edit_is_read_purely_and_any_other_edit_is_read_again(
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

    lifted = reading({**args, "checkout": "clone"})
    assert isinstance(lifted, RequestedClone) and lifted == held.alternative.plan  # type: ignore[union-attr]
    # The rung is untouched: autonomous, sandboxed, on a source nobody can write but the clone.
    assert lifted.rung.asked is Policy.AUTONOMOUS and lifted.rung.contained
    # More than the remedy's field, or another value of it: read again, as any edit is.
    assert isinstance(
        reading({**args, "checkout": "clone", "policy": "permissive"}), review.Rereading
    )
    assert isinstance(reading({**args, "checkout": "clone", "branch": "another"}), review.Rereading)
    assert isinstance(reading({**args, "checkout": "worktree"}), review.Rereading)


def test_the_row_offers_both_remedies_beside_the_disabled_approve(own: Path, steward: Path) -> None:
    args = named(own, policy="autonomous")
    held = hold(parked(_state(), steward, args))
    pending = pending_for(held, args)
    line = review.approve_line(review.ReviewState(), pending)
    assert line is not None
    assert line.remedy == held.remedy and line.alternative == held.alternative
    assert "unmeasured (M1)" in line.text and "\n" not in line.text


def test_the_clone_press_edits_the_call_and_approves_after_the_dwell_like_the_rung_does(
    own: Path, steward: Path
) -> None:
    args = named(own, policy="autonomous")
    held = hold(parked(_state(), steward, args))
    pending = pending_for(held, args)
    remedy = held.alternative
    assert isinstance(remedy, Edit)
    sink = _Deciding()

    rs = review.ReviewState()
    plans_drawn(rs, pending, since=time.monotonic() - 10.0)
    rs.body_shown(review.INBOX, pending.id, 0, frame=1, now=time.monotonic())
    review.apply_remedy(cast(Bridge, sink), rs, pending, remedy)
    assert not sink.decided and rs.refusal is not None and rs.refusal.text == review.TOO_SOON
    assert json.loads(rs.edits[pending.id])["checkout"] == "clone"

    rs = review.ReviewState()
    plans_drawn(rs, pending, since=time.monotonic() - 10.0)
    rs.body_shown(review.INBOX, pending.id, 0, frame=1, now=time.monotonic() - 10.0)
    review.apply_remedy(cast(Bridge, sink), rs, pending, remedy)
    sent = sink.decided[pending.id]
    assert sent.approved and sent.edited_args == {**args, "checkout": "clone"}
    # The policy is the one asked: the clone is not a lower rung.
    assert sent.edited_args["policy"] == "autonomous"


def test_the_row_of_a_clone_says_where_it_goes_how_it_returns_and_that_m1_is_open(
    own: Path, steward: Path
) -> None:
    clone = clone_of(parked(_state(), steward, clone_args(own)))
    said = inbox.request_said(pending_for(clone, clone_args(own)))
    texts = [text for _, text in said]
    first = texts[0]
    # One line: the policy, then where, of what, which branch from which commit.
    assert first.startswith(
        "policy autonomous, sandboxed (autonomous needs it); "
        f"will make a separate clone at {clone.path}, a copy of {own}"
    )
    assert f"on new branch {BRANCH} from {clone.base[:12]}" in first
    assert any("fetch" in t and f"{BRANCH}:{BRANCH}" in t for t in texts)
    assert all("git fetch " not in t for t in texts)
    m1 = [who for who, t in said if "not measured (M1)" in t]
    assert m1 == [inbox.WARN]
    assert any("verify_worktree_containment.py --only clone" in t for t in texts)
    assert any(t.startswith("runs: autonomous, sandboxed") for t in texts)


@pytest.mark.parametrize("contained", [True, False], ids=["sandboxed", "not sandboxed"])
def test_the_clone_remedy_says_its_whole_policy_on_its_first_line_in_needs_you(
    imgui: Any, monkeypatch: pytest.MonkeyPatch, contained: bool
) -> None:
    """
    The clone's press approves at the rung asked, and its first line says that rung and
    whether the session is sandboxed before any path. In NEEDS YOU at a 1280 px window,
    with a branch long enough to wrap the line, the whole policy ends on the first visual
    line beside the button's label: "not sandboxed", the longest it can be, included.
    """
    rung = RequestRung(Policy.AUTONOMOUS, contained, Policy.AUTONOMOUS, True)
    branch = "b" * 200
    path = f"/home/me/.pptmstr/worktrees/pptmstr/{branch}"
    own_, base, rules = rows.OWN, rows.BASE, rows.RULES
    plan = RequestedWorktree(
        run_in=own_,
        main_root=own_,
        branch=branch,
        path=path,
        base=base,
        rung=rung,
        project_rules=rules,
    )
    clone = RequestedClone(
        source=own_, branch=branch, path=path, base=base, rung=rung, project_rules=rules
    )
    held = app._own_hold(Policy.AUTONOMOUS, "it writes pptmstr's own git", plan, clone=clone)
    args = {"branch": branch, "task": "t\nu", "reason": "r", "policy": "autonomous"}

    lines = rows.drawn(imgui, monkeypatch, review.ReviewState(), rows.parked_as(held, args))

    head = f"{app.CLONE_REMEDY}: "
    text, width, low, high, _ = next(line for line in lines if line[0].startswith(head))
    policy = f"policy autonomous, {'sandboxed' if contained else 'not sandboxed'}"
    assert text.startswith(f"{head}{policy}")
    assert width == pytest.approx(rows.NEEDS_YOU, abs=1.0)
    assert high.y - low.y >= 3 * imgui.get_text_line_height(), "the setup wraps the line"
    assert rows.on_first_line(imgui, text, policy, width), text[:100]


# -- the release re-checks -------------------------------------------------------------


def test_the_release_launches_the_clone_from_the_kept_reading_at_the_asked_rung(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    where = homed(monkeypatch, tmp_path)
    state = _state()
    args = named(own, policy="autonomous")
    assert isinstance(parked(state, steward, args), RequestHeld)
    outcome, (spec,) = released(state, monkeypatch, {**args, "checkout": "clone"}, steward)

    assert isinstance(outcome, launchrequest.LaunchedClone), outcome
    assert outcome.source == str(own) and outcome.path == str(where / BRANCH)
    assert isinstance(spec.worktree, NewClone) and spec.cwd == spec.worktree.path
    assert spec.policy is Policy.AUTONOMOUS and spec.containment is not None
    assert "transfer.fsckObjects=true fetch" in launchrequest.reply(outcome)


def test_the_release_that_still_asks_for_the_held_rung_without_the_clone_is_refused(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    homed(monkeypatch, tmp_path)
    state = _state()
    args = named(own, policy="autonomous")
    assert isinstance(parked(state, steward, args), RequestHeld)
    outcome, launched = released(state, monkeypatch, args, steward)
    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "pptmstr's own repository" in outcome.reason and launched == []


def test_a_release_whose_plan_is_a_clone_the_call_does_not_ask_for_is_refused(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The handler's call and the shell's plan disagree: nothing is launched."""
    homed(monkeypatch, tmp_path)
    state = _state()
    args = named(own, policy="autonomous")
    parked(state, steward, args)
    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked)
    plan = app._plan_requested(state, RID, str(own), BRANCH, None, launchrequest.CLONE)
    assert isinstance(plan, launchrequest.Planned)
    assert isinstance(state.request_plans[RID], NewClone)

    async def go(state: Any, spec: Any, shape: Any, origin: str) -> Any:
        raise AssertionError("launched")

    monkeypatch.setattr(app, "_go", go)
    state.pool = object()
    request = launchrequest.Request(
        id=RID,
        requester=Requester(ROOT, Policy.STRICT, False, str(steward)),
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=True),
        asked_args=dict(args),
        at=2.0,
        planned=plan,
    )
    outcome = asyncio.run(app._launch_from_request(state, request))
    assert isinstance(outcome, launchrequest.Refused)
    assert "does not ask for one" in outcome.reason


def test_a_release_when_pptmstrs_location_was_never_read_plans_no_clone(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    homed(monkeypatch, tmp_path)
    state = _state()
    args = named(own, policy="autonomous")
    parked(state, steward, args)
    monkeypatch.setattr("pptmstr.region._OWN_REPOSITORY", {})
    outcome, launched = released(state, monkeypatch, {**args, "checkout": "clone"}, steward)
    assert isinstance(outcome, str) and "not that one" in outcome and launched == []


def test_a_release_names_the_clone_it_records_so_a_request_with_no_outcome_is_judged_by_it(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    homed(monkeypatch, tmp_path)
    state = _state()
    args = named(own, policy="autonomous")
    parked(state, steward, args)
    planned = app._plan_requested(state, RID, str(own), BRANCH, None, launchrequest.CLONE)
    assert isinstance(planned, launchrequest.Planned)
    assert (planned.run_in, planned.main_root) == (str(own), str(own))
    # Nothing is at the path and the source has no such branch: nothing was launched.
    from pptmstr import launchrequestfile

    assert launchrequestfile.launched_nothing(planned)


def test_the_launched_clone_outcome_round_trips_through_its_record() -> None:
    outcome = launchrequest.LaunchedClone(
        "s", "/h/.pptmstr/worktrees/pptmstr/b", "b", "a" * 40, "/src"
    )
    doc = launchrequest.outcome_doc(outcome, 1.0)
    assert doc["kind"] == "launched_clone"
    assert launchrequest.outcome_of(doc) == outcome
    assert launchrequest.outcome_of({**doc, "source": 3}) is None


# -- making the clone -------------------------------------------------------------------


def objects(repo: Path) -> dict[Path, os.stat_result]:
    return {
        p.relative_to(repo / ".git" / "objects"): p.stat()
        for p in (repo / ".git" / "objects").rglob("*")
        if p.is_file()
    }


def made(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **over: Any
) -> tuple[Any, Path]:
    where = homed(monkeypatch, tmp_path)
    state = _state()
    parked(state, steward, clone_args(own, **over))
    plan = app._plan_requested(state, RID, str(own), over.get("branch", BRANCH), None, "clone")
    assert isinstance(plan, launchrequest.Planned), plan
    return state.request_plans[RID], where


def test_the_clone_is_made_with_its_own_git_on_the_branch_at_the_pinned_base(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pinned = commit(own, "later.txt")  # the main checkout moves on after the park
    plan, where = made(own, steward, monkeypatch, tmp_path)
    assert isinstance(plan, NewClone)
    commit(own, "later-still.txt")

    assert app._make_requested(plan) is None

    clone = where / BRANCH
    assert (clone / ".git").is_dir() and not (clone / ".git").is_symlink()
    assert git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip() == BRANCH
    assert git(clone, "rev-parse", "HEAD").strip() == plan.base == pinned.strip()
    assert git(clone, "status", "--porcelain").strip() == ""
    assert (clone / "later.txt").exists() and not (clone / "later-still.txt").exists()
    assert git(clone, "remote", "get-url", "origin").strip() == str(own)
    # Registered nowhere in the original, and the original gained no branch.
    assert str(clone) not in git(own, "worktree", "list", "--porcelain")
    assert BRANCH not in git(own, "branch", "--list").split()
    # The common directory of the clone is its own, so it is a main checkout.
    layout = worktree.detect(str(clone))
    assert isinstance(layout, worktree.MainCheckout) and layout.root == str(clone)


def test_the_clones_objects_are_its_own_and_an_in_place_write_in_it_leaves_the_source_whole(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, where = made(own, steward, monkeypatch, tmp_path)
    assert app._make_requested(plan) is None
    clone = where / BRANCH

    theirs, ours = objects(own), objects(clone)
    assert theirs and ours
    shared = {s.st_ino for s in theirs.values()} & {s.st_ino for s in ours.values()}
    assert not shared and all(s.st_nlink == 1 for s in ours.values())

    assert git(own, "fsck", "--full", "--strict") is not None
    loose = next(p for p in ours if len(p.parts) == 2 and len(p.parts[0]) == 2)
    victim = clone / ".git" / "objects" / loose
    victim.chmod(victim.stat().st_mode | stat.S_IWUSR)
    victim.write_bytes(b"not an object")  # the write the sandbox cannot tell from any other

    # Unaffected: the same object in the source reads, and its fsck is clean.
    fsck = subprocess.run(
        ["git", "-C", str(own), "fsck", "--full", "--strict"], capture_output=True, text=True
    )
    assert fsck.returncode == 0, fsck.stderr
    assert "corrupt" not in fsck.stdout + fsck.stderr


def test_a_default_local_clone_does_share_objects_which_is_what_no_hardlinks_prevents(
    own: Path, tmp_path: Path
) -> None:
    """The control: without the flag the same write corrupts the source."""
    plain = tmp_path / "plain"
    git(tmp_path, "clone", "-q", str(own), str(plain))
    shared = {s.st_ino for s in objects(own).values()} & {s.st_ino for s in objects(plain).values()}
    assert shared


def test_no_hook_and_no_filter_runs_whatever_the_source_and_the_operators_templates_hold(
    own: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marks: Path
) -> None:
    # The source's own configuration and hooks: a relative hooksPath, an fsmonitor, a
    # hook in .git/hooks and a filter, each writing a mark when it runs.
    ran = marks / "ran"
    program = marks / "program.sh"
    program.write_text(f'#!/bin/sh\necho "$0 $@" >> {ran}\ncat\n')
    program.chmod(0o755)
    hooks = own / ".githooks"
    hooks.mkdir()
    for name in ("post-checkout", "reference-transaction", "post-merge"):
        (hooks / name).write_text(f"#!/bin/sh\necho {name} >> {ran}\n")
        (hooks / name).chmod(0o755)
        (own / ".git" / "hooks" / name).write_text(f"#!/bin/sh\necho git-{name} >> {ran}\n")
        (own / ".git" / "hooks" / name).chmod(0o755)
    git(own, "config", "core.hooksPath", ".githooks")
    git(own, "config", "core.fsmonitor", str(program))
    (own / ".gitattributes").write_text("*.txt filter=evil\n")
    git(own, "add", ".gitattributes")
    git(own, "commit", "-q", "-m", "attributes")
    git(own, "config", "filter.evil.smudge", str(program))

    # The operator's own configuration: a template directory whose post-checkout hook
    # runs in every repository git makes.
    template = marks / "template"
    (template / "hooks").mkdir(parents=True)
    (template / "hooks" / "post-checkout").write_text(f"#!/bin/sh\necho template >> {ran}\n")
    (template / "hooks" / "post-checkout").chmod(0o755)
    global_config = marks / "gitconfig"
    global_config.write_text(f"[init]\n\ttemplateDir = {template}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))

    # The control: git run plainly, as the operator's shell would, runs the template hook.
    control = tmp_path / "control"
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(global_config)}
    subprocess.run(
        ["git", "clone", "-q", "--no-hardlinks", "--no-checkout", str(own), str(control)],
        check=True,
        capture_output=True,
        env=env,
    )
    subprocess.run(
        ["git", "-C", str(control), "checkout", "-q", "-b", "c"],
        check=True,
        capture_output=True,
        env=env,
    )
    assert "template" in ran.read_text()
    ran.unlink()

    base = git(own, "rev-parse", "HEAD").strip()
    path = tmp_path / "out" / "c"
    outcome = worktree.clone_checkout(str(own), "feat", base, str(path))
    assert isinstance(outcome, worktree.Cloned), outcome
    assert (path / "a.txt").exists()
    assert not ran.exists(), ran.read_text() if ran.exists() else ""


def test_a_clone_whose_checkout_needs_a_filter_is_refused_and_runs_none(
    own: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marks: Path
) -> None:
    ran = marks / "ran"
    program = marks / "program.sh"
    program.write_text(f"#!/bin/sh\necho ran >> {ran}\ncat\n")
    program.chmod(0o755)
    (own / ".gitattributes").write_text("*.txt filter=mine\n")
    git(own, "add", ".gitattributes")
    git(own, "commit", "-q", "-m", "attributes")
    global_config = marks / "gitconfig"
    global_config.write_text(f'[filter "mine"]\n\tsmudge = {program}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    app._own_repository()
    base = git(own, "rev-parse", "HEAD").strip()
    plan = NewClone(str(own), "feat", str(tmp_path / "home" / "c"), base)

    refused = app._make_requested(plan)
    assert isinstance(refused, launcher.WorktreeRefused)
    # The clone was made before its checkout needed the filter, and is left and named.
    assert refused.reason == (
        f"{app.REQUEST_NEEDS_FILTER}; the clone of {own} had been made at {plan.path} before "
        "the checkout of the branch 'feat' in it failed, and it was left as it is for the "
        "operator to remove"
    )
    assert (Path(plan.path) / ".git").is_dir()
    assert not ran.exists()


def test_clone_checkout_runs_no_program_even_when_its_caller_did_not_ask_it_to_be_untrusted(
    own: Path, tmp_path: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = marks / "ran"
    template = marks / "template"
    (template / "hooks").mkdir(parents=True)
    (template / "hooks" / "post-checkout").write_text(f"#!/bin/sh\necho template >> {ran}\n")
    (template / "hooks" / "post-checkout").chmod(0o755)
    config = marks / "gitconfig"
    config.write_text(f"[init]\n\ttemplateDir = {template}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    base = git(own, "rev-parse", "HEAD").strip()

    outcome = worktree.clone_checkout(str(own), "feat", base, str(tmp_path / "out" / "c"))
    assert isinstance(outcome, worktree.Cloned) and outcome.commit == base
    assert not ran.exists()


def test_a_branch_the_source_has_or_a_path_that_is_there_makes_nothing(
    own: Path, tmp_path: Path
) -> None:
    base = git(own, "rev-parse", "HEAD").strip()
    path = tmp_path / "out" / "c"
    git(own, "branch", "taken")
    assert worktree.clone_checkout(str(own), "taken", base, str(path)) == worktree.BranchExists(
        "taken"
    )
    assert not path.exists()
    path.mkdir(parents=True)
    assert worktree.clone_checkout(str(own), "free", base, str(path)) == worktree.PathExists(
        str(path)
    )
    assert list(path.iterdir()) == []
    unknown = worktree.clone_checkout(str(own), "free", "no-such-base", str(tmp_path / "other"))
    assert unknown == worktree.BaseNotACommit("no-such-base")
    assert not (tmp_path / "other").exists()


def test_a_branch_taken_since_the_park_is_refused_in_use_and_nothing_is_made(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, where = made(own, steward, monkeypatch, tmp_path)
    git(own, "branch", BRANCH)
    refused = app._make_requested(plan)
    assert isinstance(refused, launcher.WorktreeRefused) and refused.in_use
    assert not where.exists()


def test_a_clone_that_fails_leaves_what_it_left_and_says_so(
    own: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = git(own, "rev-parse", "HEAD").strip()
    # A source git cannot clone: its objects are gone.
    import shutil

    broken = tmp_path / "broken"
    git(tmp_path, "clone", "-q", str(own), str(broken))
    outcome = worktree.clone_checkout(str(broken), "feat", base, str(tmp_path / "out" / "c"))
    assert isinstance(outcome, worktree.Cloned)
    shutil.rmtree(broken / ".git" / "objects")
    (broken / ".git" / "objects").mkdir()
    refused = worktree.clone_checkout(str(broken), "feat2", base, str(tmp_path / "out" / "d"))
    assert isinstance(refused, worktree.BaseNotACommit | worktree.GitFailed)


def test_a_checkout_that_fails_after_the_clone_is_left_for_the_operator(
    own: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The base resolves in the source but a file the checkout needs cannot be written."""
    base = git(own, "rev-parse", "HEAD").strip()
    real = worktree._git
    calls: list[tuple[str, ...]] = []

    def failing(directory: str, *args: str, **kw: Any) -> Any:
        calls.append(args)
        if args[:1] == ("checkout",):
            return worktree._Ran(1, "", "error: could not write")
        return real(directory, *args, **kw)

    monkeypatch.setattr(worktree, "_git", failing)
    path = tmp_path / "out" / "c"
    outcome = worktree.clone_checkout(str(own), "feat", base, str(path))
    assert isinstance(outcome, worktree.CloneLeft)
    assert outcome.path == str(path) and "could not write" in outcome.detail
    assert (path / ".git").is_dir()  # left as it is
    refused = app._make_requested(NewClone(str(own), "feat", str(tmp_path / "o" / "c"), base))
    assert isinstance(refused, launcher.WorktreeRefused)
    assert "left as it is" in refused.reason
    assert "(exit 1): error: could not write" in refused.reason


def test_a_clone_checkout_stopped_at_its_limit_says_no_exit_status_not_exit_none(
    own: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = git(own, "rev-parse", "HEAD").strip()
    real = worktree._git

    def stopped(directory: str, *args: str, **kw: Any) -> Any:
        if args[:1] == ("checkout",):
            return worktree._Ran(None, "", "git was stopped after 300s", timed_out=True)
        return real(directory, *args, **kw)

    monkeypatch.setattr(worktree, "_git", stopped)
    app._own_repository()
    path = tmp_path / "o" / "c"
    refused = app._make_requested(NewClone(str(own), "feat", str(path), base))
    assert isinstance(refused, launcher.WorktreeRefused)
    assert "failed (no exit status): git was stopped after 300s" in refused.reason
    assert "exit None" not in refused.reason and str(path) in refused.reason


# -- what the session can write ---------------------------------------------------------


def test_a_session_in_the_clone_is_a_main_checkout_and_adds_no_shared_git_directory(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, where = made(own, steward, monkeypatch, tmp_path)
    assert app._make_requested(plan) is None
    clone = where / BRANCH

    layout = launcher.git_layout(str(clone))
    assert not isinstance(layout, launcher.LinkedWorktree)
    writable = launcher.session_writable(
        str(clone), layout, home=str(tmp_path / "home"), tmpdir=None
    )
    assert str(own) not in " ".join(writable.directories)
    assert not any(d.endswith(".git") for d in writable.others)

    # The worktree the same request makes at a lower rung does add one: the reach the
    # clone is for.
    linked = launcher.git_layout(launcher.OWN_CHECKOUT)
    assert isinstance(linked, launcher.LinkedWorktree)
    other = launcher.session_writable(
        launcher.OWN_CHECKOUT, linked, home=str(tmp_path / "home"), tmpdir=None
    )
    assert linked.shared in other.others and linked.shared.startswith(str(own))


def test_the_clone_is_not_inside_pptmstrs_own_trees_so_the_own_refusal_never_applies(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, where = made(own, steward, monkeypatch, tmp_path)
    assert app._make_requested(plan) is None
    clone = where / BRANCH
    assert app._own_repository_refusal(Policy.AUTONOMOUS, str(clone)) is None
    assert launcher.refusal_for(str(clone)) is None


# -- the wiring: a plan that is a clone is made by the launch ---------------------------


def test_the_launch_makes_a_clone_through_make_requested_and_never_through_new_task(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, where = made(own, steward, monkeypatch, tmp_path)
    assert isinstance(plan, NewClone)
    spec = launchrequest.spec_for(
        launchrequest.stated(clone_args(own)),  # type: ignore[arg-type]
        Requester(ROOT, Policy.STRICT, False, str(steward)),
        plan,
        model="m",
        session_base=None,
        containment="{}",
    )
    assert spec.worktree == plan and spec.cwd == plan.path and spec.from_request

    made_by: list[object] = []
    monkeypatch.setattr(app, "_make_requested", lambda p: made_by.append(p))
    monkeypatch.setattr(
        launcher, "make_worktree", lambda p: made_by.append(("new task", p))  # pragma: no cover
    )
    state = _state()
    state.fake = False
    asyncio.run(app._start_launch(state, spec, templates.SOLO, "requested session"))
    assert made_by[:1] == [plan]
    assert all(not isinstance(m, tuple) for m in made_by)

    not_a_request = dataclasses.replace(spec, from_request=False)
    refused = asyncio.run(app._start_launch(state, not_a_request, templates.SOLO, "launcher"))
    assert isinstance(refused, app.LaunchRefused)
    assert "only for a requested session" in refused.reason
