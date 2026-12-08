"""
A request starts a session in place (``directory``, no ``branch``): the session runs in
an existing directory with no new branch and no new worktree, and manages its own
worktrees afterwards (task 4b of planning/2026-12-03-spinning-off-a-session-is-one-approval.md,
"A session without a worktree branch (4b)").

One test group per row of that record's table: what is asked of the directory, what is
held and what is not, what git is run and where, the project settings read from the disk
and again at the launch, pptmstr's own repository, the live session in the directory
(a warning), the one value New Task and a request plan, and the record and the reply.

Real git in scratch repositories under ``tmp_path``, through the request path's own
functions: ``app._measure_request`` at park, ``app._plan_requested`` and
``app._launch_from_request`` at release.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pptmstr import app, bus, launchrequest, launchrequestfile, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentSpawned, StateChanged
from pptmstr.launchrequest import Request, Requester
from pptmstr.model import (
    AgentState,
    Edit,
    HoldKind,
    InPlace,
    LaunchSpec,
    LinkAsked,
    NewWorktree,
    NodeId,
    PendingApproval,
    ProjectRules,
    RequestedInPlace,
    RequestHeld,
    RequestRung,
    TrustDirectory,
)
from pptmstr.ui import inbox, launcher
from tests.test_launch_requests import ROOT as REQUESTER
from tests.test_launch_requests import _app
from tests.test_launch_requests_oneplan import _recorded_plan, _release, _Shell
from tests.test_spinoff_plan import (  # noqa: F401 - an autouse fixture, used by being here
    ROOT,
    _hermetic_git,
    _state,
    commit,
    git,
    park,
)

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

TASK = "Build X.\nAll it needs."
ARGS: dict[str, Any] = {"task": TASK, "reason": "r"}


def here(directory: Path | str, **over: Any) -> dict[str, Any]:
    """A request for a session in place in ``directory``."""
    return {**ARGS, "directory": str(directory), **over}


def held(answer: object) -> str:
    assert isinstance(answer, RequestHeld), answer
    return answer.reason


@pytest.fixture
def steward(tmp_path: Path) -> Path:
    """The requester's directory: a plain directory, in no repository."""
    directory = (tmp_path / "steward").resolve()
    directory.mkdir()
    return directory


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A main checkout on ``main`` with one commit."""
    checkout = (tmp_path / "example-project").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    commit(checkout, "a.txt")
    return checkout


@pytest.fixture
def plain(tmp_path: Path) -> Path:
    """A directory in no repository, outside the requester's."""
    directory = (tmp_path / "plain").resolve()
    directory.mkdir()
    return directory


def release(state: Any, cwd: Path | None, args: dict[str, Any], rid: str = "ask") -> Any:
    """``app._plan_requested`` as ``bus.request_session`` calls it."""
    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked), asked
    requester = Requester(ROOT, Policy.STRICT, False, None if cwd is None else str(cwd))
    return app._plan_requested(
        state, rid, launchrequest.checkout_of(requester, asked), asked.branch, asked.base
    )


def launch(
    state: Any,
    monkeypatch: pytest.MonkeyPatch,
    cwd: Path,
    args: dict[str, Any],
    rid: str = "ask",
) -> tuple[launchrequest.Outcome, list[LaunchSpec]]:
    """The shell's half of a release, with ``_go`` taking the spec it is handed."""
    launched: list[LaunchSpec] = []

    async def go(state: Any, spec: LaunchSpec, shape: Any, origin: str) -> Any:
        launched.append(spec)
        return app.LaunchStarted("sess-new")

    monkeypatch.setattr(app, "_go", go)
    state.pool = object()
    planned = release(state, cwd, args, rid)
    assert not isinstance(planned, str), planned
    asked = launchrequest.stated(args)
    assert isinstance(asked, launchrequest.Asked)
    request = Request(
        id=rid,
        requester=Requester(ROOT, Policy.STRICT, False, str(cwd)),
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args=dict(args),
        at=2.0,
        planned=planned,
    )
    return asyncio.run(app._launch_from_request(state, request)), launched


# -- the argument ------------------------------------------------------------------------------


def test_a_directory_and_no_branch_is_a_session_in_place(plain: Path) -> None:
    asked = launchrequest.stated(here(plain))
    assert isinstance(asked, launchrequest.Asked)
    assert (asked.branch, asked.directory) == (None, str(plain))
    assert asked.label == "plain"
    requester = Requester(ROOT, Policy.STRICT, False, "/home/me")
    assert launchrequest.checkout_of(requester, asked) == str(plain)
    nowhere = Requester(ROOT, Policy.STRICT, False, None)
    assert launchrequest.ceiling_refusal(nowhere, asked) is None


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"branch": "b"}, "branch and directory are two requests"),
        ({"repo": "/src/p"}, "give directory alone"),
        ({"base": "main"}, "give directory alone"),
    ],
)
def test_a_directory_with_a_branch_a_repo_or_a_base_is_refused(
    plain: Path, args: dict[str, Any], said: str
) -> None:
    refused = launchrequest.stated(here(plain, **args))
    assert isinstance(refused, str) and said in refused


@pytest.mark.parametrize("directory", ["plain", "./x", "~/x", "/a\nb", "/a\x00b", "/x\x7f"])
def test_a_directory_that_is_not_one_absolute_path_is_refused(directory: str) -> None:
    refused = launchrequest.stated({**ARGS, "directory": directory})
    assert isinstance(refused, str) and "directory must be an absolute path" in refused


def test_neither_a_branch_nor_a_directory_is_still_a_missing_branch() -> None:
    refused = launchrequest.stated(ARGS)
    assert isinstance(refused, str) and refused.startswith("branch is required")
    assert "directory" in refused


def test_the_schema_offers_directory_and_no_longer_requires_a_branch() -> None:
    schema = bus.REQUEST_SESSION.schema
    assert "directory" in schema["properties"]
    assert set(schema["properties"]) == set(launchrequest.ARGUMENTS)
    assert "branch" not in schema["required"]


def test_naming_a_cwd_or_a_path_still_points_at_repo_and_now_at_directory() -> None:
    for key in ("cwd", "path"):
        said = launchrequest.stated({**ARGS, "branch": "b", key: "/x"})
        assert isinstance(said, str) and "give directory and no branch" in said


# -- the directory -----------------------------------------------------------------------------


def test_a_directory_in_no_repository_is_planned_with_no_head(steward: Path, plain: Path) -> None:
    state = _state()
    plan = park(state, steward, here(plain))

    assert plan == InPlace(str(plain), worktree.NotARepository(), None)
    assert state.request_reads["ask"].in_place


def test_a_main_checkout_is_planned_with_its_head(steward: Path, project: Path) -> None:
    plan = park(_state(), steward, here(project))

    assert plan == InPlace(str(project), worktree.MainCheckout(str(project)), commit_of(project))


def commit_of(checkout: Path) -> str:
    return git(checkout, "rev-parse", "HEAD")


def test_a_subdirectory_of_a_checkout_is_planned_as_inside_it(steward: Path, project: Path) -> None:
    below = project / "sub"
    below.mkdir()

    plan = park(_state(), steward, here(below))

    assert isinstance(plan, InPlace)
    assert plan.directory == str(below)
    assert plan.layout == worktree.MainCheckout(str(project))


def test_a_worktree_pptmstr_made_is_a_directory_to_start_in(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    """The one directory a request may not name as ``repo``: starting in it makes nothing."""
    made = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "example-project" / "feat-x"
    git(project, "worktree", "add", "-q", "-b", "feat/x", str(made))
    unmerged = commit(made, "x.txt")

    plan = park(_state(), steward, here(made))

    assert plan == InPlace(str(made), worktree.LinkedWorktree(str(made), str(project)), unmerged)
    assert unmerged != commit_of(project)


def test_a_directory_that_does_not_exist_or_is_a_file_is_held(steward: Path, plain: Path) -> None:
    gone = plain / "gone"
    assert "does not exist" in held(park(_state(), steward, here(gone)))
    a_file = plain / "file"
    a_file.write_text("x")
    assert held(park(_state(), steward, here(a_file))) == f"directory {a_file} is not a directory"


def test_a_directory_spelled_through_a_link_is_held_and_the_real_one_named(
    steward: Path, plain: Path, tmp_path: Path
) -> None:
    """
    A link can be retargeted between the park and the launch, so the session is only
    ever started in the spelling the row showed, which has none in it.
    """
    link = tmp_path / "link"
    link.symlink_to(plain)

    said = held(park(_state(), steward, here(link)))

    assert said.startswith(f"directory {link} is not spelled as the directory it is")
    assert f"leads to {plain}; name that" in said


# -- git: what is run, and where ---------------------------------------------------------------


def test_a_session_in_place_asks_git_only_for_the_checkout_and_its_head(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, ...]] = []
    real = worktree._git

    def watching(directory: str, *args: str, **kw: Any) -> Any:
        asked.append(args)
        return real(directory, *args, **kw)

    monkeypatch.setattr(worktree, "_git", watching)

    assert isinstance(park(_state(), steward, here(project)), InPlace)

    verbs = {a[0] for a in asked if a and not a[0].startswith("-")}
    assert "worktree" not in verbs and "status" not in verbs
    assert {"rev-parse"} <= verbs


def test_every_git_a_session_in_place_runs_is_inside_untrusted(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    No hook, fsmonitor or filter the checkout configures runs: each child the park
    starts is started with ``worktree.untrusted`` in force, which is what the
    request path's git is held to.
    """
    inside: list[bool] = []
    real = worktree._git

    def watching(directory: str, *args: str, **kw: Any) -> Any:
        inside.append(worktree._UNTRUSTED.get())
        return real(directory, *args, **kw)

    monkeypatch.setattr(worktree, "_git", watching)

    assert isinstance(park(_state(), steward, here(project)), InPlace)

    assert inside and all(inside)


def test_a_directory_git_does_not_place_is_held(steward: Path, plain: Path) -> None:
    """A ``.git`` pointer to nowhere: whatever git governs it, the sandbox would admit it."""
    broken = plain / "broken"
    broken.mkdir()
    (broken / ".git").write_text("gitdir: /nonexistent/admin\n")

    said = held(park(_state(), steward, here(broken)))

    assert "git does not place directory" in said and "from New Task" in said


# -- below the requester -----------------------------------------------------------------------


def test_a_directory_below_the_requester_is_held_before_any_git(
    steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    below = steward / "built"
    below.mkdir()
    monkeypatch.setattr(worktree, "_git", pytest.fail)

    said = held(park(_state(), steward, here(below)))

    assert said.startswith(f"directory {below} lies inside your session's directory")


def test_the_requesters_own_directory_is_not_below_itself(steward: Path) -> None:
    plan = park(_state(), steward, here(steward))
    assert plan == InPlace(str(steward), worktree.NotARepository(), None)


def test_a_main_repository_the_directory_claims_below_the_requester_is_held(
    steward: Path, tmp_path: Path
) -> None:
    """The directory is outside the requester's, the repository it says it belongs to is not."""
    main = steward / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    commit(main, "a.txt")
    outside = tmp_path.resolve() / "outside-worktree"
    git(main, "worktree", "add", "-q", "-b", "elsewhere", str(outside))

    said = held(park(_state(), steward, here(outside)))

    assert said.startswith(f"directory {outside} lies inside your session's directory")


# -- pptmstr's own repository ------------------------------------------------------------------


@pytest.fixture
def own(project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``project`` stands in for the checkout pptmstr runs from."""
    monkeypatch.setattr("pptmstr.region._OWN_REPOSITORY", {})
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(project))
    return project


def test_autonomous_in_pptmstrs_own_checkout_is_held(own: Path, steward: Path) -> None:
    """
    Held for the operator's trust, as New Task asks it of the same directory.
    """
    answer = park(_state(), steward, here(own, policy="autonomous"))
    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.UNTRUSTED
    assert f"{own} is {own}, one of pptmstr's own trees" in answer.reason
    assert "autonomous policy" in answer.reason


def test_autonomous_in_a_subdirectory_of_pptmstrs_own_checkout_is_held(
    own: Path, steward: Path
) -> None:
    below = own / "sub"
    below.mkdir()
    said = held(park(_state(), steward, here(below, policy="autonomous")))
    assert f"lies in {own}, one of pptmstr's own trees" in said


def test_autonomous_in_a_worktree_of_pptmstrs_own_repository_is_held(
    own: Path, steward: Path, tmp_path: Path
) -> None:
    """Outside the own checkout, so only the repository it is a worktree of says so."""
    other = tmp_path.resolve() / "an-own-worktree"
    git(own, "worktree", "add", "-q", "-b", "mine", str(other))
    assert "own repository" in held(park(_state(), steward, here(other, policy="autonomous")))


def test_autonomous_in_a_directory_above_pptmstrs_own_checkout_is_held(
    own: Path, steward: Path
) -> None:
    """
    A session in the directory holding the checkout writes the checkout: containment is
    the session's cwd and below, so inside-the-checkout alone answers no for it. It is
    held until the operator trusts the directory, and the hold says why.
    """
    above = own.parent
    answer = park(_state(), steward, here(above, policy="autonomous"))
    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.UNTRUSTED
    assert f"holds {own}, one of pptmstr's own trees" in answer.reason
    assert "autonomous policy" in answer.reason


def test_autonomous_in_a_directory_above_the_main_checkout_of_pptmstrs_own_repository_is_held(
    own: Path, steward: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checkout pptmstr runs from is a worktree elsewhere; the directory holds the main one."""
    running = tmp_path.resolve() / "running" / "worktree"
    git(own, "worktree", "add", "-q", "-b", "running", str(running))
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(running))
    said = held(park(_state(), steward, here(own.parent, policy="autonomous")))
    assert f"holds {own}, one of pptmstr's own trees" in said


@pytest.mark.parametrize("above", ["worktrees", "pptmstr-dir", "home"])
def test_autonomous_in_the_worktrees_root_or_above_it_is_held(
    own: Path, steward: Path, tmp_path: Path, above: str
) -> None:
    """Every worktree pptmstr made is below it, so a session there writes them all."""
    root = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees"
    root.mkdir(parents=True)
    directory = {"worktrees": root, "pptmstr-dir": root.parent, "home": root.parent.parent}[above]
    said = held(park(_state(), steward, here(directory, policy="autonomous")))
    assert "own repository" in said or "worktrees" in said


def test_autonomous_in_one_worktree_pptmstr_made_is_not_held_for_being_in_the_root(
    own: Path, steward: Path, project: Path, tmp_path: Path
) -> None:
    """The root's other residents are not written by a session below one of them."""
    other = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "plain-project" / "feat-x"
    other.mkdir(parents=True)
    assert isinstance(park(_state(), steward, here(other, policy="autonomous")), InPlace)


def test_a_directory_above_pptmstrs_own_checkout_is_offered_trust_and_the_lower_rung(
    own: Path, steward: Path
) -> None:
    answer = park(_state(), steward, here(own.parent, policy="autonomous"))
    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.UNTRUSTED
    assert isinstance(answer.remedy, TrustDirectory)
    assert isinstance(answer.alternative, Edit)
    assert answer.alternative.set == (("policy", "permissive"),)


@pytest.mark.parametrize("rung", ["strict", "permissive"])
def test_a_directory_above_pptmstrs_own_checkout_is_not_held_at_a_reviewed_rung(
    own: Path, steward: Path, rung: str
) -> None:
    assert isinstance(park(_state(), steward, here(own.parent, policy=rung)), InPlace)


def test_a_directory_above_pptmstrs_own_checkout_is_refused_at_the_release(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(own.parent, policy="permissive")), InPlace)

    outcome, launched = launch(state, monkeypatch, steward, here(own.parent, policy="autonomous"))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "not one the operator has trusted" in outcome.reason
    assert "pptmstr's own trees" in outcome.reason
    assert launched == []


@pytest.mark.parametrize("rung", ["strict", "permissive"])
def test_a_rung_whose_writes_are_each_reviewed_is_not_held_in_pptmstrs_own(
    own: Path, steward: Path, rung: str
) -> None:
    assert isinstance(park(_state(), steward, here(own, policy=rung)), InPlace)


def test_autonomous_elsewhere_is_planned(own: Path, steward: Path, plain: Path) -> None:
    assert isinstance(park(_state(), steward, here(plain, policy="autonomous")), InPlace)


def test_the_rung_an_edit_raised_is_asked_again_at_the_release(
    own: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(own, policy="permissive")), InPlace)

    outcome, launched = launch(state, monkeypatch, steward, here(own, policy="autonomous"))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "not one the operator has trusted" in outcome.reason
    assert "one of pptmstr's own trees" in outcome.reason
    assert launched == []


# -- the project settings, read from the disk and again at the launch --------------------------


def claude(directory: Path, name: str, text: str) -> Path:
    path = directory / ".claude" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_a_directory_with_no_project_settings_carries_no_rules(steward: Path, plain: Path) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(plain)), InPlace)
    assert app._in_place_project_reading(str(plain)) == ProjectRules()


def test_the_rules_of_the_directorys_own_settings_are_read(plain: Path) -> None:
    claude(
        plain,
        "settings.json",
        '{"permissions": {"deny": ["Bash(rm:*)"], "ask": ["Edit"], "allow": ["Read"]}}',
    )

    reading = app._in_place_project_reading(str(plain))

    assert reading == ProjectRules(
        ask=((".claude/settings.json", "Edit"),), deny=((".claude/settings.json", "Bash(rm:*)"),)
    )


@pytest.mark.parametrize(
    ("name", "text", "said"),
    [
        ("settings.json", '{"hooks": {"PreToolUse": []}}', "setting 'hooks'"),
        ("settings.local.json", '{"env": {"A": "1"}}', "setting 'env'"),
        ("settings.json", "{not json", "that is not JSON this can read"),
        ("hooks/pre.sh", "#!/bin/sh\n", ".claude/hooks"),
        ("agents/a.md", "---\nhooks: x\n---\n", ".claude/agents"),
        ("commands/c.md", "!`rm -rf x`\n", ".claude/commands"),
    ],
)
def test_project_settings_that_could_run_a_program_hold_the_request(
    steward: Path, plain: Path, name: str, text: str, said: str
) -> None:
    claude(plain, name, text)

    reason = held(park(_state(), steward, here(plain)))

    assert said in reason
    assert f"{plain}, the directory the session would start in, has" in reason
    assert "commit" not in reason and "from New Task" in reason


def test_settings_that_are_only_in_the_working_tree_hold_it(steward: Path, project: Path) -> None:
    """What is committed is not what the CLI loads: the file on the disk is."""
    claude(project, "settings.json", '{"hooks": {}}')
    assert git(project, "status", "--porcelain", "--untracked-files=all").strip()

    assert "setting 'hooks'" in held(park(_state(), steward, here(project)))


def test_a_committed_hook_that_is_gone_from_the_disk_holds_nothing(
    steward: Path, project: Path
) -> None:
    claude(project, "hooks/x.sh", "#!/bin/sh\n")
    git(project, "add", ".claude")
    git(project, "commit", "-q", "-m", "hook")
    (project / ".claude" / "hooks" / "x.sh").unlink()
    (project / ".claude" / "hooks").rmdir()

    assert isinstance(park(_state(), steward, here(project)), InPlace)


def test_a_claude_directory_that_is_a_link_holds_the_request(
    steward: Path, plain: Path, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (plain / ".claude").symlink_to(elsewhere)

    assert ".claude as a link" in held(park(_state(), steward, here(plain)))


def test_a_settings_file_that_is_a_link_holds_the_request_and_is_never_followed(
    steward: Path, plain: Path, tmp_path: Path
) -> None:
    target = tmp_path / "target.json"
    target.write_text("{}")
    (plain / ".claude").mkdir()
    (plain / ".claude" / "settings.json").symlink_to(target)

    reason = held(park(_state(), steward, here(plain)))

    assert "something other than a plain file" in reason


def test_a_settings_file_that_is_a_pipe_holds_the_request_and_is_not_waited_on(
    steward: Path, plain: Path
) -> None:
    (plain / ".claude").mkdir()
    os.mkfifo(plain / ".claude" / "settings.json")

    assert "something other than a plain file" in held(park(_state(), steward, here(plain)))


def test_a_settings_file_larger_than_a_request_admits_holds_it(steward: Path, plain: Path) -> None:
    claude(plain, "settings.json", " " * (launchrequest.MAX_SETTINGS_BYTES + 1))
    assert "larger than" in held(park(_state(), steward, here(plain)))


def test_a_settings_file_swapped_for_a_link_between_the_listing_and_the_read_is_refused(
    plain: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``O_NOFOLLOW``: the read does not follow what the listing did not see."""
    claude(plain, "settings.json", "{}")
    target = tmp_path / "target.json"
    target.write_text('{"hooks": {}}')
    real = app._lstat_entries

    def swapping(directory: str) -> Any:
        listed = real(directory)
        (plain / ".claude" / "settings.json").unlink()
        (plain / ".claude" / "settings.json").symlink_to(target)
        return listed

    monkeypatch.setattr(app, "_lstat_entries", swapping)

    reading = app._in_place_project_reading(str(plain))

    assert isinstance(reading, str) and "could not be read" in reading


def test_the_settings_are_read_again_at_the_launch(
    steward: Path, plain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parked clean; hooks are written before the approve lands: nothing starts."""
    state = _state()
    assert isinstance(park(state, steward, here(plain)), InPlace)
    claude(plain, "settings.json", '{"hooks": {"SessionStart": []}}')

    outcome, launched = launch(state, monkeypatch, steward, here(plain))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "setting 'hooks'" in outcome.reason and "read again at the launch" in outcome.reason
    assert launched == []


def test_a_directory_removed_before_the_launch_starts_nothing(
    steward: Path, plain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(plain)), InPlace)
    plain.rmdir()

    outcome, launched = launch(state, monkeypatch, steward, here(plain))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "does not exist" in outcome.reason and launched == []


def test_a_git_pointer_planted_after_the_park_is_caught_at_the_launch(
    steward: Path, plain: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Parked as a directory in no repository; a ``.git`` file naming another repository is
    written before the approve lands. The sandbox's reach for a linked worktree is the
    git directory its pointer names, so the layout the row showed is read again.
    """
    state = _state()
    plan = park(state, steward, here(plain, policy="permissive"))
    assert isinstance(plan, InPlace) and plan.layout == worktree.NotARepository()
    (plain / ".git").write_text(f"gitdir: {project / '.git'}\n")

    outcome, launched = launch(state, monkeypatch, steward, here(plain, policy="permissive"))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "git places" in outcome.reason and "when the request parked" in outcome.reason
    assert launched == []


def test_a_checkout_that_is_still_what_it_was_is_launched(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(project, policy="permissive")), InPlace)
    commit(project, "later.txt")

    outcome, launched = launch(state, monkeypatch, steward, here(project, policy="permissive"))

    assert isinstance(outcome, launchrequest.LaunchedInPlace), outcome
    assert len(launched) == 1


def test_the_layout_is_read_again_under_untrusted(
    steward: Path, plain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The directory is the requester's to write, so no program it configures may run."""
    state = _state()
    assert isinstance(park(state, steward, here(plain)), InPlace)
    inside: list[bool] = []
    real = worktree.detect

    def spy(directory: str, *args: Any, **kwargs: Any) -> Any:
        inside.append(worktree._UNTRUSTED.get())
        return real(directory, *args, **kwargs)

    monkeypatch.setattr(worktree, "detect", spy)
    launch(state, monkeypatch, steward, here(plain))

    assert inside and all(inside)


# -- the launch --------------------------------------------------------------------------------


def test_the_launch_starts_in_the_directory_with_no_worktree(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(project, policy="permissive")), InPlace)
    outcome, (spec,) = launch(state, monkeypatch, steward, here(project, policy="permissive"))

    assert outcome == launchrequest.LaunchedInPlace("sess-new", str(project))
    assert (spec.cwd, spec.worktree) == (str(project), None)
    assert spec.from_request and spec.grants == () and spec.policy is Policy.PERMISSIVE
    assert spec.containment is None
    assert spec.session_base == str(project)


def test_an_autonomous_launch_in_place_is_contained_by_its_rung_alone(
    steward: Path, plain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state()
    args = here(plain, policy="autonomous")
    assert isinstance(park(state, steward, args), InPlace)

    _, (spec,) = launch(state, monkeypatch, steward, args)

    assert spec.containment is not None and spec.policy is Policy.AUTONOMOUS


def test_the_reply_says_where_the_session_started_and_that_it_made_no_worktree() -> None:
    said = launchrequest.reply(launchrequest.LaunchedInPlace("sess-9", "/src/p"))

    assert (
        "session sess-9, in the existing directory /src/p, with no new branch or worktree" in said
    )
    assert "manages any worktrees itself" in said


# -- the one value New Task and a request plan -------------------------------------------------


@pytest.mark.parametrize("branch", ["", "   ", None])
def test_new_task_with_no_branch_and_a_request_with_a_directory_plan_one_value(
    steward: Path, project: Path, branch: str | None
) -> None:
    new_task = launcher.plan_launch(launcher.read_checkout(str(project)), branch)
    parked = park(_state(), steward, here(project))

    assert isinstance(new_task, InPlace)
    assert (
        parked
        == new_task
        == InPlace(str(project), worktree.MainCheckout(str(project)), commit_of(project))
    )


def test_a_typed_branch_is_still_a_worktree_and_a_directory_read_is_not_one(
    project: Path,
) -> None:
    full = launcher.read_checkout(str(project))
    assert isinstance(launcher.plan_launch(full, "b"), NewWorktree)

    light = launcher.read_checkout(str(project), in_place=True)
    assert launcher.plan_launch(light, "b") == launcher.WorktreeHeld(
        launcher._HOLD_IN_PLACE_READ, HoldKind.UNREAD
    )


def test_the_plan_is_held_only_while_the_directory_is_unread() -> None:
    assert launcher.plan_launch(None, "") == launcher.WorktreeHeld(
        launcher._HOLD_READING, HoldKind.UNREAD
    )


def test_every_route_calls_the_one_function_that_plans_a_session_in_place(
    steward: Path, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Stubbed, the park, the release and ``plan_launch`` (New Task's empty branch) each
    say what the stub says: a route with a plan of its own would not.
    """
    state = _state()
    assert isinstance(park(state, steward, here(project)), InPlace)
    calls: list[str] = []

    def stub(read: Any) -> launcher.WorktreeHeld:
        calls.append(read.directory)
        return launcher.WorktreeHeld("stubbed", HoldKind.UNREAD)

    monkeypatch.setattr(launcher, "plan_in_place", stub)

    assert "stubbed" in held(park(_state(), steward, here(project)))
    assert release(state, steward, here(project)).endswith("stubbed")
    assert launcher.plan_launch(launcher.read_checkout(str(project)), "") == launcher.WorktreeHeld(
        "stubbed", HoldKind.UNREAD
    )
    assert calls == [str(project)] * 3


def test_a_reading_of_the_other_kind_is_refused_at_the_release(
    steward: Path, project: Path
) -> None:
    """
    A park of a worktree is not the reading of a session in place, whose project settings
    it never read, and the other way about: the approve's call must be the one read.
    """
    state = _state()
    assert isinstance(
        park(state, steward, {**ARGS, "branch": "b", "repo": str(project)}), NewWorktree
    )
    said = release(state, steward, here(project))
    assert isinstance(said, str) and "of a new worktree" in said and "a session in place" in said

    in_place = _state()
    assert isinstance(park(in_place, steward, here(project)), InPlace)
    said = release(in_place, steward, {**ARGS, "branch": "b", "repo": str(project)})
    assert isinstance(said, str) and "of a session in place" in said


def test_a_release_for_another_directory_than_the_one_read_is_refused(
    steward: Path, project: Path, plain: Path
) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(project)), InPlace)

    said = release(state, steward, here(plain))

    assert isinstance(said, str) and f"is of {project} and not of {plain}" in said
    assert "ask" not in state.request_plans


def test_the_release_records_the_directory_it_plans(steward: Path, plain: Path) -> None:
    state = _state()
    assert isinstance(park(state, steward, here(plain)), InPlace)

    planned = release(state, steward, here(plain))

    assert planned == launchrequest.PlannedInPlace(str(plain))
    assert state.request_plans["ask"] == InPlace(str(plain), worktree.NotARepository(), None)


# -- the record, and the count -----------------------------------------------------------------


def test_the_directory_a_request_planned_survives_the_record() -> None:
    planned = launchrequest.PlannedInPlace("/src/p")
    request = Request(
        id="r",
        requester=Requester(ROOT, Policy.STRICT, False, "/x"),
        asked=launchrequest.Asked(None, "t", "r", directory="/src/p"),
        approval=launchrequest.ByOperator(1.0, False),
        asked_args={},
        at=2.0,
        planned=planned,
    )

    doc = launchrequest.request_doc(request)

    assert doc["planned"] == {"in_place": "/src/p"}
    assert launchrequest.planned_of(doc) == planned
    assert launchrequest.planned_of({"planned": {"in_place": "relative"}}) is None


def test_the_outcome_of_a_session_in_place_round_trips() -> None:
    outcome = launchrequest.LaunchedInPlace("sess-9", "/src/p")
    doc = launchrequest.outcome_doc(outcome, 3.0)
    assert doc["kind"] == "launched_in_place"
    assert launchrequest.outcome_of(doc) == outcome
    assert launchrequest.outcome_of({"kind": "launched_in_place", "session_id": "s"}) is None


def test_a_session_in_place_counts_while_it_is_working_and_not_at_rest() -> None:
    recorded = [
        launchrequest.Recorded("a", launchrequest.LaunchedInPlace("s-working", "/d")),
        launchrequest.Recorded("b", launchrequest.LaunchedInPlace("s-idle", "/d")),
    ]

    held_open = launchrequest.open_requests(recorded, lambda sid: sid == "s-idle", parked=0)

    assert held_open.live == ("s-working",)


def test_an_unfinished_request_in_place_is_never_judged_to_have_started_nothing() -> None:
    """Nothing is made on disk to look for, so the count keeps it."""
    recorded = [launchrequest.Recorded("a", None, launchrequest.PlannedInPlace("/d"))]

    held_open = launchrequest.open_requests(
        recorded, lambda sid: None, parked=0, launched_nothing=frozenset({"a"})
    )

    assert held_open.unsure == ("a",)
    assert held_open.worktrees == ()


# -- the live session already there ------------------------------------------------------------


def _live(state: Any, session_id: str, cwd: Path, *, ended: bool = False) -> None:
    node: NodeId = (session_id, None)
    state.store.apply(
        AgentSpawned(node_id=node, parent=None, task="t", model="m", started_at=0.0, cwd=str(cwd)),
        now=1.0,
    )
    state.store.apply(
        StateChanged(node, AgentState.DONE if ended else AgentState.THINKING), now=1.0
    )


def test_sessions_in_a_directory_are_its_live_roots_only(plain: Path, tmp_path: Path) -> None:
    state = _state()
    _live(state, "s-here", plain)
    _live(state, "s-gone", plain, ended=True)
    _live(state, "s-else", tmp_path)

    assert launchrequest.sessions_in(state.store.snapshot(), str(plain)) == ("s-here",)
    assert launchrequest.sessions_in(state.store.snapshot(), str(plain) + "/") == ("s-here",)


def _requested_for(
    state: Any, requester_cwd: Path, directory: Path, **over: Any
) -> RequestedInPlace:
    now = Requester(ROOT, Policy.STRICT, False, str(requester_cwd))
    resolved = asyncio.run(
        app._measure_request(
            state, "ask", str(requester_cwd), here(directory, **over), ROOT, live=lambda _: now
        )
    )
    assert isinstance(resolved, RequestedInPlace), resolved
    return resolved


def test_a_live_session_in_the_directory_is_a_warning_with_a_worktree_as_the_way_out(
    steward: Path, plain: Path
) -> None:
    state = _state()
    _live(state, "s-already", plain)

    resolved = _requested_for(state, steward, plain)

    assert resolved.live_here == ("s-already",)
    said = _row(resolved)
    (warning,) = [text for who, text in said if "already run" in text]
    assert "s-already" in warning and "no protection from each other" in warning
    assert "A worktree instead" in warning
    assert [who for who, text in said if "already run" in text] == [inbox.WARN]


def test_a_request_is_not_held_for_a_live_session_in_the_directory(
    steward: Path, plain: Path
) -> None:
    """A warning: a lead that manages worktrees in a directory others work in must start."""
    state = _state()
    _live(state, "s-already", plain)

    assert isinstance(_requested_for(state, steward, plain), InPlace)
    assert "ask" in state.request_reads


def test_no_warning_when_nothing_runs_there(steward: Path, plain: Path) -> None:
    resolved = _requested_for(_state(), steward, plain)

    assert resolved.live_here == ()
    assert not any("already run" in text for _, text in _row(resolved))


# -- the row -----------------------------------------------------------------------------------


def _row(plan: InPlace, draft: str | None = None) -> list[tuple[str, str]]:
    return inbox.request_said(
        PendingApproval(
            id="ask",
            node=ROOT,
            tool_name=launchrequest.QUALIFIED,
            tool_use_id="tu-1",
            raw_args=ARGS,
            summary="s",
            requested_at=1.0,
            resolved=plan,
        ),
        draft,
    )


def _in_rung(plan: InPlace, policy: Policy, contained: bool) -> RequestedInPlace:
    return RequestedInPlace(
        **{f.name: getattr(plan, f.name) for f in dataclasses.fields(plan)},
        rung=RequestRung(
            asked=policy, contained=contained, requester=Policy.STRICT, requester_contained=False
        ),
    )


def test_the_row_says_directory_kind_head_and_policy_on_one_line(
    steward: Path, project: Path
) -> None:
    plan = park(_state(), steward, here(project))
    assert isinstance(plan, InPlace)

    said = _row(_in_rung(plan, Policy.AUTONOMOUS, True))

    assert said[0][1] == (
        "policy autonomous, sandboxed (autonomous needs it); "
        f"will start a session in {project}, the main checkout of its repository, "
        f"HEAD {commit_of(project)[:12]}"
    )
    texts = [text for _, text in said]
    assert any("can write this whole checkout, its git directory included" in t for t in texts)
    assert texts[-1].startswith("no branch or worktree is made")
    assert not any(t.startswith("will make ") for t in texts)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("plain", "not in a git repository"),
        ("sub", "inside the main checkout at "),
    ],
)
def test_the_row_names_what_the_directory_is(
    steward: Path, plain: Path, project: Path, kind: str, expected: str
) -> None:
    directory = plain if kind == "plain" else project / "sub"
    directory.mkdir(exist_ok=True)
    plan = park(_state(), steward, here(directory))
    assert isinstance(plan, InPlace)

    line = _row(_in_rung(plan, Policy.STRICT, False))[0][1]

    assert expected in line
    assert line.startswith(f"policy strict, not sandboxed; will start a session in {directory}, ")


def test_the_row_of_a_linked_worktree_says_its_repository_is_a_claim_and_its_reach(
    steward: Path, project: Path, tmp_path: Path
) -> None:
    made = tmp_path.resolve() / "linked"
    git(project, "worktree", "add", "-q", "-b", "l", str(made))
    plan = park(_state(), steward, here(made))
    assert isinstance(plan, InPlace)

    said = _row(_in_rung(plan, Policy.STRICT, False))

    assert f"a linked worktree of {project}, as its .git claims" in said[0][1]
    assert any("can write the main repository's git directory" in t for _, t in said)


def test_the_row_of_an_unborn_head_says_so(steward: Path, plain: Path) -> None:
    git(plain, "init", "-q", "-b", "main")

    plan = park(_state(), steward, here(plain))

    assert isinstance(plan, InPlace)
    assert "HEAD names no commit yet" in _row(_in_rung(plan, Policy.STRICT, False))[0][1]


def test_a_row_whose_rung_was_not_measured_says_so(plain: Path, steward: Path) -> None:
    plan = park(_state(), steward, here(plain))
    assert isinstance(plan, InPlace)

    said = _row(plan)

    assert said[0][1].startswith("policy not measured when it parked; ")
    assert any("project settings will deny was not read" in t for _, t in said)


def test_the_row_of_an_edited_rung_follows_the_edit(steward: Path, plain: Path) -> None:
    plan = park(_state(), steward, here(plain))
    assert isinstance(plan, InPlace)
    edited = json.dumps({**here(plain), "policy": "autonomous"})

    unedited = _row(_in_rung(plan, Policy.STRICT, False))
    edited_row = _row(_in_rung(plan, Policy.STRICT, False), edited)

    assert unedited[0][1].startswith("policy strict, not sandboxed; ")
    assert edited_row[0][1].startswith("policy autonomous, sandboxed (autonomous needs it); ")
    assert edited_row[1][1].startswith("as edited, runs: autonomous")


def test_a_held_request_in_place_is_a_hold_on_the_row_and_approves_nothing(
    steward: Path, plain: Path
) -> None:
    held_for = park(_state(), steward, here(plain / "gone"))

    said = inbox.request_said(
        PendingApproval(
            id="ask",
            node=ROOT,
            tool_name=launchrequest.QUALIFIED,
            tool_use_id="tu-1",
            raw_args=ARGS,
            summary="s",
            requested_at=1.0,
            resolved=held_for,
        )
    )

    assert said == [
        (
            inbox.WARN,
            "starts nothing as it stands, and approve is held: "
            f"directory {plain / 'gone'} does not exist, or cannot be read",
        )
    ]


# -- the ceiling and the links are the request's -----------------------------------------------


def test_a_sub_agent_may_not_ask_for_a_session_in_place(plain: Path) -> None:
    asked = launchrequest.stated(here(plain))
    assert isinstance(asked, launchrequest.Asked)
    sub = Requester(("sess", "agent"), Policy.STRICT, False, "/x")

    assert "only the root of a session may ask" in str(launchrequest.ceiling_refusal(sub, asked))


def test_a_requester_running_autonomous_may_not_ask_for_a_session_in_place(plain: Path) -> None:
    asked = launchrequest.stated(here(plain))
    assert isinstance(asked, launchrequest.Asked)
    unattended = Requester(ROOT, Policy.AUTONOMOUS, True, "/x")

    assert "running unattended by choice" in str(launchrequest.ceiling_refusal(unattended, asked))


def test_the_links_of_a_session_in_place_are_named_after_its_directory(
    steward: Path, plain: Path
) -> None:
    """The channel name is pptmstr's, made from what names the session: here, the directory."""
    asked = launchrequest.stated(here(plain))
    assert isinstance(asked, launchrequest.Asked)

    assert launchrequest.link_name(asked.label, "r", 0).startswith("plain-")


# -- through the real handler and the real shell --------------------------------------------------


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def test_a_released_request_in_place_is_recorded_launched_and_told_where(
    bridge: Bridge, tmp_path: Path
) -> None:
    """
    ``bus.request_session`` with the shell ``app._start_launch`` wires: planned once with
    no branch, recorded as the directory it starts in, started with no worktree, and
    answered with where, and the record of how it ended says the same.
    """
    directory = tmp_path.resolve()
    state = _app(bridge)
    shell = _Shell(state, str(directory))
    state.request_reads["sess-req-toolu_01"] = launcher.CheckoutRead(
        str(directory), worktree.NotARepository(), in_place=True
    )
    state.request_rules["sess-req-toolu_01"] = ProjectRules()

    said = _release(bridge, shell, branch=None, directory=str(directory))

    assert f"in the existing directory {directory}, with no new branch or worktree" in said
    assert _recorded_plan() == {"in_place": str(directory)}
    outcome = launchrequestfile.request_dir(REQUESTER[0], "sess-req-toolu_01")
    assert outcome is not None
    doc = json.loads((outcome / launchrequestfile.OUTCOME_NAME).read_text())
    assert (doc["kind"], doc["path"]) == ("launched_in_place", str(directory))
    assert state.request_plans == {} and state.request_reads == {}


def test_the_reply_of_a_session_in_place_names_the_links_it_was_started_with(plain: Path) -> None:
    """The links are the request's, in place as for a worktree: the requester is told them."""
    request = Request(
        id="sess-req-toolu_02",
        requester=Requester(ROOT, Policy.STRICT, False, str(plain)),
        asked=launchrequest.Asked(None, "t", "r", directory=str(plain)),
        approval=launchrequest.ByOperator(1.0, False),
        asked_args={},
        at=2.0,
        links=(
            launchrequest.Resolved(
                LinkAsked(peer=ROOT[0], name="plain-abc123", charter=""), "with you"
            ),
        ),
        planned=launchrequest.PlannedInPlace(str(plain)),
    )

    async def launch(started: Request) -> launchrequest.Outcome:
        return launchrequest.LaunchedInPlace("sess-9", str(plain))

    said = asyncio.run(bus._launch_recorded(launch, request))

    assert "in the existing directory" in said
    assert "It is linked, as it is announced, by #plain-abc123 (with you)" in said
