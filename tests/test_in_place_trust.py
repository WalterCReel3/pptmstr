"""
Directory trust on an agent's request for a session in place (report §3 A29, A5 and
A6(a); operator decision 3; x9-inplace's walk and row text).

A session in place has its directory and everything below it as the region it writes.
At a rung that writes unattended (``requires_containment``), the request is held when
the operator has not trusted the directory and the region reaches something worth
saying: a git repository below it (each one's ``.git`` is writable, sandboxed or not),
a look that could not finish, or a sensitive place (the home directory, a dot-directory
or credentials directory under it, a directory on ``$PATH``, pptmstr's own trees). The
hold says what the session could reach and offers "trust this directory and approve" as
one press, beside the lower rung. A trusted directory is not held. Lower rungs are not
held, and their row says what was found.

Real git in scratch directories under ``tmp_path``, through the request path's own
functions: ``app._measure_request`` at park, ``app._plan_requested`` and
``app._launch_from_request`` at release, ``ui.inbox.request_said`` for the row and
``ui.review.apply_remedy`` for the press. The trust store is the suite's redirected
``settings.config_dir()``, never the operator's.

Also here, from the audit's demonstration tests (tests/test_audit_spinoff.py on the
audit branch): D4, the project rules a session in place launches with, and the guards
P1 and P2.
"""

# The fixtures are imported from test_spinoff_in_place and taken by name.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import stat
import time
from pathlib import Path
from typing import Any, cast

import pytest

from pptmstr import app, launchrequest, trust
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Request, Requester
from pptmstr.model import (
    Edit,
    HoldKind,
    InPlace,
    LaunchSpec,
    ProjectRules,
    RequestedInPlace,
    RequestHeld,
)
from pptmstr.ui import inbox, launcher, review
from tests.test_spinoff_holds import _Deciding, hold, parked, pending_for, plans_drawn
from tests.test_spinoff_in_place import (  # noqa: F401 - the fixtures are used by name
    _row,
    claude,
    held,
    here,
    launch,
    plain,
    project,
    steward,
)
from tests.test_spinoff_plan import (  # noqa: F401 - an autouse fixture, used by being here
    ROOT,
    _hermetic_git,
    _state,
    commit,
    git,
    park,
)

AUTONOMOUS = {"policy": "autonomous"}


def repo(path: Path) -> Path:
    """
    A repository initialised at ``path``, made with its parents.
    """
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    return path


@pytest.fixture
def place(tmp_path: Path) -> Path:
    """
    The directory asked for: in no repository, outside the requester's.
    """
    directory = (tmp_path / "place").resolve()
    directory.mkdir()
    return directory


def texts(said: list[tuple[str, str]]) -> list[str]:
    return [text for _, text in said]


def row_of(held_for: RequestHeld, args: dict[str, Any]) -> list[tuple[str, str]]:
    return inbox.request_said(pending_for(held_for, args))


# -- D4 (A6(a)): the project rules a session in place launches with --------------------------


def _released(
    state: Any, monkeypatch: pytest.MonkeyPatch, cwd: Path, args: dict[str, Any]
) -> tuple[object, list[LaunchSpec]]:
    """
    The shell's half of a release, with ``_go`` taking the spec it is handed. Its answer
    is ``_plan_requested``'s refusal when there is one, and ``_launch_from_request``'s
    outcome otherwise, so a refusal from either half reads as one.
    """
    launched: list[LaunchSpec] = []

    async def go(state: Any, spec: LaunchSpec, shape: Any, origin: str) -> Any:
        launched.append(spec)
        return app.LaunchStarted("sess-new")

    monkeypatch.setattr(app, "_go", go)
    state.pool = object()
    asked = launchrequest.stated(args)
    if not isinstance(asked, launchrequest.Asked):
        pytest.fail(f"setup: the call is not one a request states: {asked!r}")
    requester = Requester(ROOT, Policy.STRICT, False, str(cwd))
    planned = app._plan_requested(
        state, "ask", launchrequest.checkout_of(requester, asked), asked.branch, asked.base
    )
    if isinstance(planned, str):
        return planned, launched
    request = Request(
        id="ask",
        requester=requester,
        asked=asked,
        approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
        asked_args=dict(args),
        at=2.0,
        planned=planned,
    )
    return asyncio.run(app._launch_from_request(state, request)), launched


def test_a_session_in_place_does_not_launch_on_project_rules_other_than_the_row_showed(
    steward: Path, plain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    D4. Parked with a deny rule, which the row lists as what the session's project
    settings will deny; the rule is gone before the approve lands. A reading that parses
    is still not the one the operator was shown.
    """
    claude(plain, "settings.json", '{"permissions": {"deny": ["Bash(rm:*)"]}}')
    state = _state()
    plan = parked(state, steward, here(plain))
    shown = ProjectRules(deny=((".claude/settings.json", "Bash(rm:*)"),))
    if not (isinstance(plan, RequestedInPlace) and plan.project_rules == shown):
        pytest.fail(f"setup: the park did not plan the deny rule the row lists: {plan!r}")
    claude(plain, "settings.json", '{"permissions": {"deny": []}}')

    outcome, launched = _released(state, monkeypatch, steward, here(plain))

    assert launched == [], f"launched on rules the row did not show: {outcome!r}"
    assert isinstance(outcome, launchrequest.Refused)
    assert "project settings" in outcome.reason and "Bash(rm:*)" in outcome.reason


def test_project_rules_the_row_showed_still_launch(
    steward: Path, plain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    D4's control: the same rules at the release as at the park launch.
    """
    claude(plain, "settings.json", '{"permissions": {"deny": ["Bash(rm:*)"]}}')
    state = _state()
    assert isinstance(parked(state, steward, here(plain)), RequestedInPlace)

    outcome, launched = _released(state, monkeypatch, steward, here(plain))

    assert isinstance(outcome, launchrequest.LaunchedInPlace), outcome
    assert len(launched) == 1


def test_a_release_whose_park_kept_no_rules_is_refused(
    steward: Path, place: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    With no rules the row showed to compare with, nothing is launched on a guess.
    """
    state = _state()
    assert isinstance(parked(state, steward, here(place)), RequestedInPlace)
    state.request_rules.clear()

    outcome, launched = _released(state, monkeypatch, steward, here(place))

    assert launched == [] and isinstance(outcome, launchrequest.Refused)
    assert "were not kept" in outcome.reason


def test_autonomous_in_a_subdirectory_of_an_installed_pptmstr_is_held(
    plain: Path, steward: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    P1 (kills M4d: the inside-an-own-tree case dropped from ``region.sensitive_here``).
    When pptmstr is installed outside any repository, lying inside its tree is the only
    thing holding an autonomous session in a directory below pptmstr's own files:
    nothing is below the directory and it is no other sensitive place. It is held for
    the operator's trust, as New Task asks it, and a trust of the directory lifts it.
    """
    monkeypatch.setattr("pptmstr.region._OWN_REPOSITORY", {})
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(plain))
    below = plain / "gate"
    below.mkdir()

    answer = park(_state(), steward, here(below, **AUTONOMOUS))

    assert isinstance(answer, RequestHeld) and answer.kind is HoldKind.UNTRUSTED
    assert f"lies in {plain}, one of pptmstr's own trees" in answer.reason
    trust.grant(below, "seen")
    assert isinstance(park(_state(), steward, here(below, **AUTONOMOUS)), InPlace)


def test_a_directory_inside_a_requester_whose_directory_is_spelled_through_a_link_is_held(
    tmp_path: Path,
) -> None:
    """
    P2 (kills M3d: the requester's ``cwd`` taken with ``os.path.abspath`` instead of
    ``os.path.realpath``). The requester's directory is recorded through a link, and the
    directory asked for lies inside the link's target.
    """
    real = (tmp_path / "real-steward").resolve()
    real.mkdir()
    link = tmp_path.resolve() / "link-steward"
    link.symlink_to(real)
    inside = real / "inside"
    inside.mkdir()

    answer = park(_state(), link, here(inside))

    assert isinstance(answer, RequestHeld), answer
    assert answer.kind is HoldKind.BELOW_REQUESTER


# -- the walk ----------------------------------------------------------------------------------


def test_the_walk_names_each_repository_below_shallowest_first_and_not_the_directorys_own(
    place: Path,
) -> None:
    """
    x9-T7's walk: a main checkout's own ``.git`` is not one below it; nested ones are.
    """
    from pptmstr import region
    from pptmstr.model import RepositoriesFound

    repo(place)
    repo(place / "z")
    repo(place / "vendor" / "R")
    repo(place / "a" / "b" / "c" / "Deep")

    found = region.repositories_below(str(place))

    assert found == RepositoriesFound(
        (str(place / "z"), str(place / "vendor" / "R"), str(place / "a" / "b" / "c" / "Deep"))
    )


def test_a_git_file_or_link_below_counts(place: Path, tmp_path: Path) -> None:
    """
    x9-T5: a linked worktree's or submodule's ``.git`` is a file, and a link counts too.
    """
    from pptmstr import region
    from pptmstr.model import RepositoriesFound

    elsewhere = repo((tmp_path / "elsewhere").resolve())
    commit(elsewhere, "a.txt")
    git(elsewhere, "worktree", "add", "-q", "-b", "wt", str(place / "wt"))
    (place / "linked").mkdir()
    (place / "linked" / ".git").symlink_to(elsewhere / ".git")

    assert (place / "wt" / ".git").is_file()
    assert region.repositories_below(str(place)) == RepositoriesFound(
        (str(place / "linked"), str(place / "wt"))
    )


def test_a_linked_directory_is_not_followed(place: Path, tmp_path: Path) -> None:
    """
    x9-T6: a link to a repository outside is outside the region a sandbox writes.
    """
    from pptmstr import region
    from pptmstr.model import NoRepositoriesFound

    outside = repo((tmp_path / "outside").resolve())
    (place / "to-outside").symlink_to(outside)

    assert region.repositories_below(str(place)) == NoRepositoriesFound()


def test_the_walk_never_descends_into_a_git_directory(place: Path) -> None:
    from pptmstr import region
    from pptmstr.model import RepositoriesFound

    repo(place / "R")
    (place / "R" / ".git" / "modules" / "inner" / ".git").mkdir(parents=True)

    assert region.repositories_below(str(place)) == RepositoriesFound((str(place / "R"),))


def test_an_empty_directory_has_none_below(place: Path) -> None:
    from pptmstr import region
    from pptmstr.model import NoRepositoriesFound

    (place / "notes.txt").write_text("x")

    assert region.repositories_below(str(place)) == NoRepositoriesFound()


def test_past_the_cap_the_walk_is_not_known(place: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    x9-T8's walk: the cap is read when the walk runs.
    """
    from pptmstr import region
    from pptmstr.model import RepositoriesNotKnown

    for each in range(50):
        (place / f"f{each}").write_text("x")
    monkeypatch.setattr(region, "MAX_ENTRIES", 10)

    found = region.repositories_below(str(place))

    assert isinstance(found, RepositoriesNotKnown) and found.visited > 10
    assert "10" in found.why


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a directory whatever its mode")
def test_a_directory_that_cannot_be_listed_makes_the_walk_not_known(place: Path) -> None:
    from pptmstr import region
    from pptmstr.model import RepositoriesNotKnown

    locked = place / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        found = region.repositories_below(str(place))
    finally:
        locked.chmod(stat.S_IRWXU)

    assert isinstance(found, RepositoriesNotKnown) and str(locked) in found.why


# -- the hold at park ----------------------------------------------------------------------------


def test_a_held_autonomous_request_names_the_nested_repositories(
    steward: Path, place: Path
) -> None:
    """
    x9-T1: both, the one past the CLI's own one-level scan included.
    """
    repo(place / "a" / "R")
    repo(place / "p" / "q" / "r" / "s" / "R2")

    answer = hold(parked(_state(), steward, here(place, **AUTONOMOUS)))

    assert answer.kind is HoldKind.UNTRUSTED
    assert str(place / "a" / "R") in answer.reason
    assert str(place / "p" / "q" / "r" / "s" / "R2") in answer.reason
    assert "2 git repositories" in answer.reason
    assert answer.line is not None and "2 git repositories" in answer.line


def test_a_lower_rung_parks_with_a_warning_naming_the_repositories(
    steward: Path, place: Path
) -> None:
    """
    x9-T2: not held, and the row's reach line is a warning that names them.
    """
    repo(place / "a" / "R")
    repo(place / "p" / "q" / "r" / "s" / "R2")

    plan = parked(_state(), steward, here(place, policy="permissive"))

    assert isinstance(plan, RequestedInPlace), plan
    said = _row(plan)
    warned = [text for who, text in said if who == inbox.WARN and "git repositories" in text]
    assert len(warned) == 1
    assert "2 git repositories" in warned[0]
    assert str(place / "a" / "R") in warned[0] and str(place / "p" / "q") in warned[0]
    assert not any("no git directory to reach" in text for text in texts(said))


def test_an_empty_directory_says_none_was_found_and_not_that_there_is_nothing_to_reach(
    steward: Path, place: Path
) -> None:
    """
    x9-T3.
    """
    plan = parked(_state(), steward, here(place))

    assert isinstance(plan, RequestedInPlace), plan
    said = _row(plan)
    assert not any("no git directory to reach" in text for text in texts(said))
    (line,) = [(who, text) for who, text in said if "no git repository was found" in text]
    assert line[0] == inbox.PANE and "one put there later is writable too" in line[1]


def test_a_git_file_below_holds_an_autonomous_request(
    steward: Path, place: Path, tmp_path: Path
) -> None:
    """
    x9-T5, at park: kills a walk that counts only a ``.git`` that is a directory.
    """
    elsewhere = repo((tmp_path / "elsewhere").resolve())
    commit(elsewhere, "a.txt")
    git(elsewhere, "worktree", "add", "-q", "-b", "wt", str(place / "wt"))

    answer = hold(parked(_state(), steward, here(place, **AUTONOMOUS)))

    assert answer.kind is HoldKind.UNTRUSTED and str(place / "wt") in answer.reason


def test_a_link_to_a_repository_outside_does_not_hold(
    steward: Path, place: Path, tmp_path: Path
) -> None:
    """
    x9-T6, at park.
    """
    (place / "to-outside").symlink_to(repo((tmp_path / "outside").resolve()))

    assert isinstance(parked(_state(), steward, here(place, **AUTONOMOUS)), RequestedInPlace)


def test_nested_repositories_in_a_main_checkout_hold_and_its_own_git_is_not_one(
    steward: Path, project: Path
) -> None:
    """
    x9-T7, at park: the checkout's own ``.git`` is the line about the checkout.
    """
    repo(project / "vendor" / "R")

    answer = hold(parked(_state(), steward, here(project, **AUTONOMOUS)))

    assert answer.kind is HoldKind.UNTRUSTED
    assert "1 git repository below" in answer.reason
    assert str(project / "vendor" / "R") in answer.reason


def test_a_main_checkout_with_nothing_nested_is_not_held(steward: Path, project: Path) -> None:
    assert isinstance(parked(_state(), steward, here(project, **AUTONOMOUS)), RequestedInPlace)


def test_a_walk_past_its_cap_holds_autonomous_and_warns_at_a_lower_rung(
    steward: Path, place: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    x9-T8: fails closed, and says why at a rung that is not held.
    """
    from pptmstr import region

    for each in range(50):
        (place / f"f{each}").write_text("x")
    monkeypatch.setattr(region, "MAX_ENTRIES", 10)

    answer = hold(parked(_state(), steward, here(place, **AUTONOMOUS)))
    plan = parked(_state(), steward, here(place, policy="permissive"))

    assert answer.kind is HoldKind.UNTRUSTED and "is not known" in answer.reason
    assert isinstance(plan, RequestedInPlace)
    assert any(who == inbox.WARN and "is not known" in text for who, text in _row(plan))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """
    ``$HOME``, as ``_hermetic_git`` sets it, made.
    """
    directory = Path(os.environ["HOME"])
    assert directory.is_relative_to(tmp_path)
    directory.mkdir(exist_ok=True)
    return directory


@pytest.mark.parametrize(
    ("where", "words"),
    [
        ("home", "your home directory"),
        ("above-home", "your home directory"),
        ("ssh", "credentials directory"),
        ("gnupg", "credentials directory"),
        ("config", "dot-directory of your home"),
        ("on-path", "a directory on $PATH"),
        ("holds-path", "a directory on $PATH"),
        ("own-trees", "pptmstr's own"),
    ],
)
def test_a_sensitive_directory_holds_an_autonomous_request(
    steward: Path,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    words: str,
) -> None:
    """
    A5: an unattended request in place in one of these directories is held for the
    operator's trust.
    """
    tools = (tmp_path / "tools").resolve()
    (tools / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", f"{tools / 'bin'}{os.pathsep}{os.environ['PATH']}")
    installed = (tmp_path / "holder" / "pptmstr").resolve()
    installed.mkdir(parents=True)
    monkeypatch.setattr("pptmstr.region._OWN_REPOSITORY", {})
    monkeypatch.setattr(launcher, "OWN_CHECKOUT", str(installed))
    directory = {
        "home": home,
        "above-home": home.parent / "above",
        "ssh": home / ".ssh",
        "gnupg": home / ".gnupg" / "private-keys-v1.d",
        "config": home / ".config" / "systemd" / "user",
        "on-path": tools / "bin",
        "holds-path": tools,
        "own-trees": installed.parent,
    }[where]
    if where == "above-home":
        # A directory holding the home directory, made so: ``$HOME`` moved below it.
        directory.mkdir()
        moved = directory / "home"
        moved.mkdir()
        monkeypatch.setenv("HOME", str(moved))
    directory.mkdir(parents=True, exist_ok=True)

    answer = hold(parked(_state(), steward, here(directory, **AUTONOMOUS)))

    assert answer.kind is HoldKind.UNTRUSTED
    assert words in answer.reason


@pytest.mark.parametrize("rung", ["strict", "permissive"])
def test_a_sensitive_directory_is_not_held_at_a_lower_rung(
    steward: Path, home: Path, rung: str
) -> None:
    """
    PERMISSIVE in place stays an open question (decisions, Open): not held here.
    """
    (home / ".ssh").mkdir()

    plan = parked(_state(), steward, here(home / ".ssh", policy=rung))

    assert isinstance(plan, RequestedInPlace), plan
    assert any(who == inbox.WARN and "credentials directory" in text for who, text in _row(plan))


def test_a_worktree_pptmstr_made_is_not_held_for_lying_under_a_dot_directory(
    steward: Path, home: Path
) -> None:
    """
    Its region is the one checkout pptmstr placed there for sessions to write.
    """
    made = home / ".pptmstr" / "worktrees" / "plain-project" / "feat-x"
    made.mkdir(parents=True)

    assert isinstance(parked(_state(), steward, here(made, **AUTONOMOUS)), RequestedInPlace)


def test_a_trusted_directory_is_not_held(steward: Path, place: Path) -> None:
    repo(place / "a" / "R")
    assert hold(parked(_state(), steward, here(place, **AUTONOMOUS))).kind is HoldKind.UNTRUSTED

    trust.grant(place, "what the operator was shown")
    plan = parked(_state(), steward, here(place, **AUTONOMOUS))

    assert isinstance(plan, RequestedInPlace), plan
    assert any("1 git repository" in text for text in texts(_row(plan)))


def test_the_hold_offers_trust_and_approve_and_the_lower_rung(steward: Path, place: Path) -> None:
    repo(place / "a" / "R")
    state = _state()
    args = here(place, **AUTONOMOUS)

    answer = hold(parked(state, steward, args))

    from pptmstr.model import TrustDirectory

    assert isinstance(answer.remedy, TrustDirectory)
    assert answer.remedy.directory == str(place) and answer.remedy.label.startswith("trust ")
    assert answer.alternative == Edit("approve at permissive", (("policy", "permissive"),), True)
    assert isinstance(answer.plan, RequestedInPlace) and answer.plan.directory == str(place)
    assert "worktree" in answer.reason
    # The release plans from the reading kept at park, as for every hold a press lifts.
    assert state.request_reads["ask"].directory == str(place)
    pending = pending_for(answer, args)
    assert review.approve_held(review.ReviewState(), pending)
    line = review.approve_line(review.ReviewState(), pending)
    assert line is not None and line.remedy == answer.remedy


def test_the_row_of_the_hold_says_the_reach_text_the_trust_records(
    steward: Path, place: Path
) -> None:
    repo(place / "a" / "R")
    args = here(place, **AUTONOMOUS)
    answer = hold(parked(_state(), steward, args))

    from pptmstr.model import TrustDirectory

    assert isinstance(answer.remedy, TrustDirectory)
    said = texts(row_of(answer, args))
    assert any(answer.remedy.shown in text for text in said)
    assert str(place / "a" / "R") in answer.remedy.shown
    # Exactly the reach lines the row of the plan it approves draws: what is trusted is
    # what the session there reaches, and not the hold's other words.
    assert isinstance(answer.plan, RequestedInPlace)
    assert answer.remedy.shown == ". ".join(texts(inbox.in_place_reach_said(answer.plan)))


# -- the release ----------------------------------------------------------------------------------


def test_a_repository_added_between_park_and_approve_is_refused_at_release(
    steward: Path, place: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    x9-T4.
    """
    state = _state()
    assert isinstance(parked(state, steward, here(place, **AUTONOMOUS)), RequestedInPlace)
    repo(place / "b" / "R3")

    outcome, launched = launch(state, monkeypatch, steward, here(place, **AUTONOMOUS))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert str(place / "b" / "R3") in outcome.reason and launched == []


def test_a_rung_raised_by_an_edit_is_held_at_release_for_what_the_directory_reaches(
    steward: Path, place: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo(place / "a" / "R")
    state = _state()
    assert isinstance(parked(state, steward, here(place, policy="permissive")), RequestedInPlace)

    outcome, launched = launch(state, monkeypatch, steward, here(place, **AUTONOMOUS))

    assert isinstance(outcome, launchrequest.Refused), outcome
    assert "not one the operator has trusted" in outcome.reason and launched == []


def test_a_trusted_directory_holding_repositories_launches_unattended(
    steward: Path, place: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo(place / "a" / "R")
    trust.grant(place, "what the operator was shown")
    state = _state()
    assert isinstance(parked(state, steward, here(place, **AUTONOMOUS)), RequestedInPlace)

    outcome, launched = launch(state, monkeypatch, steward, here(place, **AUTONOMOUS))

    assert isinstance(outcome, launchrequest.LaunchedInPlace), outcome
    assert [spec.policy for spec in launched] == [Policy.AUTONOMOUS]


# -- the press: trust this directory and approve ---------------------------------------------------


def _armed(pending: Any) -> review.ReviewState:
    """
    A row whose body and remedy plans have been whole on screen for longer than the dwell.
    """
    rs = review.ReviewState()
    plans_drawn(rs, pending, since=time.monotonic() - 10.0)
    rs.body_shown(review.INBOX, pending.id, 0, frame=1, now=time.monotonic() - 10.0)
    return rs


def trust_remedy(answer: RequestHeld) -> Any:
    """
    The hold's "trust this directory and approve", asserted to be one.
    """
    from pptmstr.model import TrustDirectory

    assert isinstance(answer.remedy, TrustDirectory), answer.remedy
    return answer.remedy


def test_trust_and_approve_grants_with_the_rows_reach_text_and_approves(
    steward: Path,
    place: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    repo(place / "a" / "R")
    state = _state()
    args = here(place, **AUTONOMOUS)
    answer = hold(parked(state, steward, args))
    pending = pending_for(answer, args)
    row = texts(row_of(answer, args))
    remedy = trust_remedy(answer)
    rs = _armed(pending)
    sink = _Deciding()
    assert not trust.is_trusted(place)

    review.apply_remedy(cast(Bridge, sink), rs, pending, remedy)

    sent = sink.decided[pending.id]
    assert sent.approved and sent.edited_args is None  # the call as the agent made it
    assert trust.store_path().is_relative_to(tmp_path_factory.getbasetemp())
    entry = trust.load()[str(place)]
    assert entry.shown == remedy.shown and any(entry.shown in text for text in row)
    assert review.request_reading(rs, pending) == answer.plan
    # The release asks again, and finds the directory trusted.
    outcome, launched = launch(state, monkeypatch, steward, args)
    assert isinstance(outcome, launchrequest.LaunchedInPlace), outcome
    assert [spec.policy for spec in launched] == [Policy.AUTONOMOUS]


def test_trust_and_approve_waits_for_its_plan_to_have_been_shown(
    steward: Path, place: Path
) -> None:
    repo(place / "a" / "R")
    args = here(place, **AUTONOMOUS)
    answer = hold(parked(_state(), steward, args))
    pending = pending_for(answer, args)
    rs = review.ReviewState()
    rs.body_shown(review.INBOX, pending.id, 0, frame=1, now=time.monotonic() - 10.0)
    sink = _Deciding()

    review.apply_remedy(cast(Bridge, sink), rs, pending, trust_remedy(answer))

    assert sink.decided == {} and not trust.is_trusted(place)
    assert rs.refusal is not None and rs.refusal.text == review.PLAN_TOO_SOON


def test_a_trust_that_cannot_be_recorded_approves_nothing_and_says_why(
    steward: Path, place: Path
) -> None:
    repo(place / "a" / "R")
    args = here(place, **AUTONOMOUS)
    answer = hold(parked(_state(), steward, args))
    pending = pending_for(answer, args)
    store = trust.store_path()
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("{not a store")
    rs = _armed(pending)
    sink = _Deciding()

    review.apply_remedy(cast(Bridge, sink), rs, pending, trust_remedy(answer))

    assert sink.decided == {}
    assert rs.refusal is not None and "was not written over" in rs.refusal.text
    assert store.read_text() == "{not a store"
    assert isinstance(review.request_reading(rs, pending), RequestHeld)


def test_trust_pressed_on_one_row_lifts_another_row_for_that_directory_only(
    steward: Path, place: Path, tmp_path: Path
) -> None:
    """
    Asked once: a second request for the directory is not asked to trust it again.
    """
    repo(place / "a" / "R")
    other = (tmp_path / "other").resolve()
    repo(other / "R")
    args, other_args = here(place, **AUTONOMOUS), here(other, **AUTONOMOUS)
    answer = hold(parked(_state(), steward, args))
    first = pending_for(answer, args)
    second = dataclasses.replace(pending_for(hold(parked(_state(), steward, args)), args), id="2")
    elsewhere = dataclasses.replace(
        pending_for(hold(parked(_state(), steward, other_args)), other_args), id="3"
    )
    rs = _armed(first)

    review.apply_remedy(cast(Bridge, _Deciding()), rs, first, trust_remedy(answer))

    assert isinstance(review.request_reading(rs, second), RequestedInPlace)
    assert isinstance(review.request_reading(rs, elsewhere), RequestHeld)


def test_the_lower_rung_of_the_trust_hold_is_read_purely(steward: Path, place: Path) -> None:
    repo(place / "a" / "R")
    args = here(place, **AUTONOMOUS)
    answer = hold(parked(_state(), steward, args))
    pending = pending_for(answer, args)
    rs = review.ReviewState()
    rs.edits[pending.id] = json.dumps({**args, "policy": "permissive"})

    lifted = review.request_reading(rs, pending, now=1.0)

    assert isinstance(lifted, RequestedInPlace) and isinstance(answer.plan, InPlace)
    assert (lifted.rung.asked, lifted.rung.contained) == (Policy.PERMISSIVE, False)
    assert lifted.directory == answer.plan.directory
