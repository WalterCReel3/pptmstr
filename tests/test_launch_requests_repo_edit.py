"""
An operator's edit of a request's ``repo`` is followed (operator, 2026-11-25: "An
explicit operator edit must be given full power"): the edited checkout is read
again before the approve, the row shows that reading, and the approve launches
from it. No approve is sent while the reading is missing or under way, and a
single press never launches a checkout the row did not show.

Real git in scratch repositories under ``tmp_path``, through the request path's
own functions: ``app._measure_request`` at park, ``app._reread`` for the edit,
``review.resolve`` for each press, ``app._plan_requested`` at release and
``app._make_requested`` on approve.
"""

# The fixtures are imported from test_launch_requests_repo and taken by name.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import functools
import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.bridge import Decision as GateDecision
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import NewWorktree, NodeId, PendingApproval, RequestHeld
from pptmstr.ui import inbox, review
from tests.conftest import draw_through
from tests.test_launch_requests_repo import (  # noqa: F401 - the fixtures are used by name
    ARGS,
    _hermetic_git,
    _state,
    git,
    held,
    marks,
    named,
    park,
    program,
    project,
    ran,
    steward,
)

SID = "sess-steward"
NODE: NodeId = (SID, None)


def _request_tool() -> str:
    from pptmstr.gate.tools import SESSION_REQUEST_TOOL

    return SESSION_REQUEST_TOOL


class _Clock:
    """The monotonic clock ``review`` reads, set by the test: each press and draw happens at it."""

    now = 0.0

    def monotonic(self) -> float:
        return self.now


CLOCK = _Clock()


@pytest.fixture(autouse=True)
def _review_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    CLOCK.now = 0.0
    monkeypatch.setattr(review, "time", CLOCK)


class _Deciding:
    """A bridge that keeps each decision it is sent."""

    def __init__(self) -> None:
        self.decided: dict[str, GateDecision] = {}

    def resolve(self, pending_id: str, decision: GateDecision) -> None:
        self.decided[pending_id] = decision


class _Rereads:
    """
    ``ReviewState.reread`` as the shell's, but answered when the test says:
    each call is kept with an unfinished future, and ``finish`` runs the real
    ``app._reread`` for it and settles the future with what it returned.
    """

    def __init__(self, state: Any) -> None:
        self.state = state
        self.asked: list[
            tuple[PendingApproval, dict[str, object], concurrent.futures.Future[Any]]
        ] = []

    def __call__(self, pending: PendingApproval, args: dict[str, object]) -> Any:
        future: concurrent.futures.Future[Any] = concurrent.futures.Future()
        self.asked.append((pending, dict(args), future))
        return future

    def finish(self, index: int = -1) -> Any:
        from pptmstr.app import _reread

        pending, args, future = self.asked[index]
        answer = asyncio.run(_reread(self.state, pending.id, pending.node, args, confirmed=True))
        future.set_result(answer)
        return answer


def _session(state: Any, cwd: Path) -> None:
    """The requesting session as ``_start_launch`` wires its park measurement."""
    from pptmstr.app import _measure_request

    state.ran[SID] = cast(
        Any,
        SimpleNamespace(cwd=str(cwd), measure_request=functools.partial(_measure_request, state)),
    )


def _parked(state: Any, cwd: Path, args: dict[str, Any], rid: str = "ask") -> PendingApproval:
    """A request parked as the gate parks one: measured, then put on its row."""
    from pptmstr.app import _measure_request

    resolved = asyncio.run(_measure_request(state, rid, str(cwd), args, NODE, confirmed=True))
    return PendingApproval(
        id=rid,
        node=NODE,
        tool_name=_request_tool(),
        tool_use_id="tu-1",
        raw_args=dict(args),
        summary="request_session",
        requested_at=1.0,
        resolved=resolved,
    )


def _shown(rs: review.ReviewState, pending: PendingApproval, frame: int, now: float) -> None:
    """The row drawn whole in ``frame`` at ``now``, as the inbox reports it."""
    rs.pane_drew(review.INBOX, frame, True)
    rs.body_shown(review.INBOX, pending.id, 0, frame, now=now)


def _press(sink: _Deciding, rs: review.ReviewState, pending: PendingApproval, at: float) -> bool:
    CLOCK.now = at
    return review.resolve(cast(Bridge, sink), rs, pending, approved=True, clock=lambda: at)


def _edit(rs: review.ReviewState, pending: PendingApproval, args: dict[str, Any]) -> None:
    rs.edits[pending.id] = json.dumps(args)


def _release(state: Any, cwd: Path, sent: Mapping[str, object], rid: str = "ask") -> Any:
    """``app._plan_requested`` as ``bus.request_session`` calls it, for what was sent."""
    from pptmstr.app import _plan_requested

    asked = launchrequest.stated(sent)
    assert isinstance(asked, launchrequest.Asked), asked
    requester = Requester(NODE, Policy.STRICT, False, str(cwd))
    return _plan_requested(state, rid, launchrequest.checkout_of(requester, asked), asked.branch)


def _said(rs: review.ReviewState, pending: PendingApproval) -> str:
    return "\n".join(text for _, text in inbox.request_said(pending, rs.edits.get(pending.id), rs))


@pytest.fixture
def other(tmp_path: Path, project: Path) -> Path:
    """A second repository, cloned from the first so the two share a history."""
    clone = (tmp_path / "other-project").resolve()
    git(tmp_path, "clone", "-q", str(project), str(clone))
    (clone / "b.txt").write_text("b\n")
    git(clone, "add", "b.txt")
    git(clone, "commit", "-q", "-m", "other")
    return clone


# -- an edit to another repository launches there ---------------------------------------


def test_an_edit_to_another_repo_is_read_shown_and_launched_there(
    steward: Path, project: Path, other: Path
) -> None:
    from pptmstr.app import _make_requested

    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    assert isinstance(pending.resolved, NewWorktree)
    assert pending.resolved.run_in == str(project)

    _edit(rs, pending, named(other))
    _shown(rs, pending, 1, now=0.0)

    # The first press asks for the reading and sends nothing.
    assert not _press(sink, rs, pending, at=10.0)
    assert sink.decided == {}
    assert rs.refusal is not None and rs.refusal.text == review.REREADING
    assert "the read was started" in rs.refusal.text
    assert len(rereads.asked) == 1 and rereads.asked[0][1]["repo"] == str(other)

    answer = rereads.finish()
    assert isinstance(answer, NewWorktree) and answer.run_in == str(other)
    # The row shows the edited repository before any approve is sent.
    CLOCK.now = 19.9
    said = _said(rs, pending)
    assert f"yours to judge: {other}" in said
    assert str(project) not in said
    head = git(other, "rev-parse", "HEAD").strip()
    assert head[:12] in said

    # A press the moment the reading is found is held for the dwell, from then.
    assert not _press(sink, rs, pending, at=20.0)
    assert rs.refusal is not None and rs.refusal.text == review.TOO_SOON
    _shown(rs, pending, 2, now=20.1)
    assert _press(sink, rs, pending, at=21.0)
    sent = sink.decided[pending.id].edited_args
    assert sent is not None and sent["repo"] == str(other)

    planned = _release(state, steward, sent)
    assert isinstance(planned, launchrequest.Planned), planned
    plan = state.request_plans[pending.id]
    assert plan.run_in == str(other) and plan.base == head
    assert _make_requested(plan) is None
    assert Path(plan.path, "b.txt").is_file()
    assert "req-branch" in git(other, "branch", "--list", "req-branch")
    assert git(project, "branch", "--list", "req-branch") == ""


def test_the_row_reads_a_kept_edit_when_its_editor_is_closed(
    steward: Path,
    project: Path,
    other: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    ``inbox.request_resolution``, which the row and DETAIL both draw, asks for the
    reading of a kept draft; with the editor open on it, it does not, so no
    keystroke runs git.
    """
    from tests.test_detail_request import _drawn, _fake

    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, named(other))
    fake = _fake(monkeypatch)

    rs.editing = pending.id
    inbox.request_resolution(rs, pending)
    assert rereads.asked == []
    assert any("read when approve is pressed or the editor is closed" in t for t in _drawn(fake))

    rs.editing = None
    inbox.request_resolution(rs, pending)
    assert len(rereads.asked) == 1
    assert "being read now" in _said(rs, pending)
    # Asked once while one is under way, however often the row is drawn.
    inbox.request_resolution(rs, pending)
    assert len(rereads.asked) == 1
    rereads.finish()
    fake.text_colored.reset_mock()
    inbox.request_resolution(rs, pending)
    assert any(f"yours to judge: {other}" in t for t in _drawn(fake))


# -- nothing is approved while the reading is missing or under way ----------------------


def test_no_press_is_sent_while_the_edited_repo_is_being_read(
    steward: Path, project: Path, other: Path
) -> None:
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _shown(rs, pending, 1, now=0.0)
    _edit(rs, pending, named(other))

    for at in (10.0, 11.0, 50.0):
        assert not _press(sink, rs, pending, at=at)
        assert rs.refusal is not None and rs.refusal.text == review.REREADING
    assert sink.decided == {}
    assert len(rereads.asked) == 1
    assert review.approve_held(rs, pending)
    # The park's reading is gone from the shell once the reading starts, so a
    # release that somehow arrived now would plan nothing.
    rereads.finish()
    assert state.request_reads["ask"].directory == str(other)


def test_a_single_press_never_launches_a_repo_the_row_did_not_show(
    steward: Path, project: Path, other: Path
) -> None:
    """
    Edited to ``other``, read and shown; edited again to ``project`` and pressed:
    that press asks for a reading of ``project`` and sends nothing, even though
    the dwell on the row had long passed.
    """
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, named(other))
    assert not _press(sink, rs, pending, at=1.0)
    rereads.finish()
    _shown(rs, pending, 1, now=2.0)
    _shown(rs, pending, 2, now=2.1)

    _edit(rs, pending, named(project))
    assert not _press(sink, rs, pending, at=100.0)
    assert rs.refusal is not None and rs.refusal.text == review.REREADING
    assert sink.decided == {}
    assert len(rereads.asked) == 2 and rereads.asked[1][1]["repo"] == str(project)


# -- every park hold applies to the edited repository -----------------------------------


def test_a_hold_on_the_edited_repo_blocks_the_approve(
    steward: Path, project: Path, other: Path
) -> None:
    """The edited checkout commits project settings with hooks: held, as at park."""
    (other / ".claude").mkdir()
    (other / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "x"}]}]}})
    )
    git(other, "add", ".claude/settings.json")
    git(other, "commit", "-q", "-m", "settings")
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, named(other))
    assert not _press(sink, rs, pending, at=1.0)

    answer = rereads.finish()
    assert isinstance(answer, RequestHeld)
    _shown(rs, pending, 1, now=2.0)
    for at in (2.0, 100.0):
        assert not _press(sink, rs, pending, at=at)
        assert rs.refusal is not None
        assert rs.refusal.text == review.REQUEST_HELD + answer.reason
    assert sink.decided == {}
    assert review.approve_held(rs, pending)
    assert "approve is held" in _said(rs, pending)
    # Nothing is kept for the release to plan from.
    assert "ask" not in state.request_reads
    assert isinstance(_release(state, steward, named(other)), str)


def test_an_edit_into_pptmstrs_worktrees_is_held_before_any_git(
    steward: Path, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr.ui import launcher

    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    pending = _parked(state, steward, named(project))
    inside = tmp_path.resolve() / "home" / ".pptmstr" / "worktrees" / "p" / "made"
    inside.mkdir(parents=True)

    def no_git(directory: str) -> Any:
        raise AssertionError(f"git ran in {directory}")

    monkeypatch.setattr(launcher, "read_checkout", no_git)
    _edit(rs, pending, named(inside))
    review.ask_reread(rs, pending)
    answer = rereads.finish()
    assert isinstance(answer, RequestHeld) and "where pptmstr keeps the worktrees" in answer.reason


# -- an edit that removes repo reads the requester's own directory ----------------------


def test_an_edit_that_removes_repo_reads_the_requesters_directory(
    tmp_path: Path, project: Path, other: Path
) -> None:
    """The requester runs in ``project``; the call named ``other``; the edit drops ``repo``."""
    state = _state()
    _session(state, project)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, project, named(other))
    assert isinstance(pending.resolved, NewWorktree) and pending.resolved.run_in == str(other)

    _edit(rs, pending, ARGS)
    assert "the requester's own directory" in _said(rs, pending)
    assert not _press(sink, rs, pending, at=1.0)
    assert "repo" not in rereads.asked[0][1]
    answer = rereads.finish()
    assert isinstance(answer, NewWorktree) and answer.run_in == str(project)
    assert f"yours to judge: {project}" in _said(rs, pending)

    _shown(rs, pending, 1, now=2.0)
    _shown(rs, pending, 2, now=2.1)
    assert _press(sink, rs, pending, at=3.0)
    sent = sink.decided[pending.id].edited_args
    assert sent is not None and "repo" not in sent
    assert isinstance(_release(state, project, sent), launchrequest.Planned)
    assert state.request_plans[pending.id].run_in == str(project)


def test_an_edit_that_removes_repo_from_a_requester_in_no_repository_is_held(
    steward: Path, project: Path
) -> None:
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, ARGS)
    review.ask_reread(rs, pending)
    answer = rereads.finish()
    assert isinstance(answer, RequestHeld) and "repo" in answer.reason


# -- what is not an edit of repo -----------------------------------------------------


def test_an_edit_of_another_field_is_read_again_and_named_as_an_edit_of_the_request(
    steward: Path, project: Path
) -> None:
    """
    An edit of ``branch`` alone is read again, as any edit is, and the row does
    not say ``repo`` was edited. The two-press rule holds for it as for a repo.
    """
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, named(project, branch="other-branch"))
    _shown(rs, pending, 1, now=0.0)
    said = _said(rs, pending)
    assert "request edited: it is read again" in said and "repo edited" not in said

    assert not _press(sink, rs, pending, at=5.0)
    assert rs.refusal is not None and rs.refusal.text == review.REREADING
    assert len(rereads.asked) == 1 and rereads.asked[0][1]["branch"] == "other-branch"
    assert "request edited: it is being read again now" in _said(rs, pending)
    answer = rereads.finish()
    assert isinstance(answer, NewWorktree)
    assert not _press(sink, rs, pending, at=6.0)
    assert rs.refusal is not None and rs.refusal.text == review.TOO_SOON
    _shown(rs, pending, 2, now=6.1)
    assert _press(sink, rs, pending, at=7.0)
    sent = sink.decided[pending.id].edited_args
    assert sent is not None and sent["branch"] == "other-branch"


def test_a_respaced_draft_is_no_edit(steward: Path, project: Path) -> None:
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    rs.edits[pending.id] = json.dumps(dict(reversed(list(named(project).items()))), indent=4)
    _shown(rs, pending, 1, now=0.0)
    assert _press(sink, rs, pending, at=5.0)
    assert rereads.asked == []


def test_a_hold_on_another_field_clears_once_that_field_is_fixed(
    steward: Path, project: Path, other: Path
) -> None:
    """
    rev-op #5.2: a reading held for the task, not the repo, is read again when
    the operator fixes the task, though ``repo`` is the one already read.
    """
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))

    from pptmstr import bus

    # Past the length the park measures and launchrequest.stated does not.
    too_long = "Build X.\n" + "x" * bus.MAX_TEXT_CHARS
    assert isinstance(launchrequest.stated(named(other, task=too_long)), launchrequest.Asked)
    _edit(rs, pending, named(other, task=too_long))
    assert not _press(sink, rs, pending, at=1.0)
    held_for = rereads.finish()
    assert isinstance(held_for, RequestHeld) and "task" in held_for.reason
    _shown(rs, pending, 1, now=2.0)
    assert not _press(sink, rs, pending, at=100.0)
    assert rs.refusal is not None and rs.refusal.text == review.REQUEST_HELD + held_for.reason

    _edit(rs, pending, named(other))
    # Not the stale hold: the fixed call is unread, and the press asks for it.
    assert not review.approve_held(rs, pending)
    assert not _press(sink, rs, pending, at=101.0)
    assert rs.refusal is not None and rs.refusal.text == review.REREADING
    assert len(rereads.asked) == 2 and rereads.asked[1][1] == named(other)
    answer = rereads.finish()
    assert isinstance(answer, NewWorktree) and answer.run_in == str(other)
    _shown(rs, pending, 2, now=102.0)
    assert not _press(sink, rs, pending, at=102.0)
    assert rs.refusal is not None and rs.refusal.text == review.TOO_SOON
    _shown(rs, pending, 3, now=102.1)
    assert _press(sink, rs, pending, at=103.0)
    sent = sink.decided[pending.id].edited_args
    assert sent == named(other)


def test_a_draft_the_tool_refuses_is_read_and_held_with_its_reason(
    steward: Path, project: Path
) -> None:
    """
    The call as edited is what approve sends, so its refusal is the row's hold,
    not the clean reading of the call before it.
    """
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, named(project, branch=""))
    _shown(rs, pending, 1, now=0.0)
    assert not _press(sink, rs, pending, at=5.0)
    answer = rereads.finish()
    assert isinstance(answer, RequestHeld) and "branch is required" in answer.reason
    assert review.approve_held(rs, pending)
    assert sink.decided == {}


def test_dropping_the_draft_after_a_reading_reads_the_call_as_sent_again(
    steward: Path, project: Path, other: Path
) -> None:
    """The shell's reading was replaced by the edit's, so the sent call's checkout is read again."""
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    rereads = _Rereads(state)
    rs.reread = rereads
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, named(other))
    assert not _press(sink, rs, pending, at=1.0)
    rereads.finish()

    del rs.edits[pending.id]
    assert not _press(sink, rs, pending, at=100.0)
    assert rs.refusal is not None and rs.refusal.text == review.REREADING
    assert len(rereads.asked) == 2 and rereads.asked[1][1]["repo"] == str(project)


def test_with_no_shell_an_edited_repo_is_held(steward: Path, project: Path) -> None:
    state = _state()
    _session(state, steward)
    rs = review.ReviewState()
    sink = _Deciding()
    pending = _parked(state, steward, named(project))
    _edit(rs, pending, ARGS)
    _shown(rs, pending, 1, now=0.0)
    assert not _press(sink, rs, pending, at=5.0)
    assert rs.refusal is not None and rs.refusal.text.startswith(review.REQUEST_HELD)


def test_the_shell_hook_answers_none_with_no_loop_and_a_hold_for_a_gone_session(
    steward: Path, project: Path
) -> None:
    from pptmstr.app import _reread, _reread_request

    state = _state()
    pending = _parked(state, steward, named(project))
    assert _reread_request(state, pending, named(project)) is None
    gone = asyncio.run(_reread(state, pending.id, pending.node, named(project), confirmed=True))
    assert isinstance(gone, RequestHeld) and "not running here" in gone.reason
    assert "ask" not in state.request_reads


def test_the_shell_hook_reads_on_the_loop(steward: Path, project: Path, other: Path) -> None:
    """Through a started bridge, as the draw thread asks it."""
    from pptmstr.app import _reread_request

    state = _state()
    _session(state, steward)
    pending = _parked(state, steward, named(project))
    state.bridge.start()
    try:
        future = _reread_request(state, pending, named(other))
        assert future is not None
        answer = future.result(timeout=30)
    finally:
        state.bridge.stop()
    assert isinstance(answer, NewWorktree) and answer.run_in == str(other)
    assert state.request_reads["ask"].directory == str(other)


def test_a_repo_an_agent_named_is_held_before_any_git_runs_in_it(
    steward: Path, project: Path, marks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy = project.parent / "decoy"
    git(project.parent, "clone", "-q", str(project), str(decoy))
    git(decoy, "config", "core.fsmonitor", str(program(decoy / "fsmonitor", marks, "fsmonitor")))
    argvs: list[list[str]] = []
    real = worktree._run

    def recording(argv: list[str], env: dict[str, str], timeout: float) -> Any:
        argvs.append(argv)
        return real(argv, env, timeout)

    monkeypatch.setattr(worktree, "_run", recording)
    state = _state()
    held = park(state, steward, named(decoy), confirmed=False)
    assert isinstance(held, RequestHeld) and "named by an agent" in held.reason
    assert not argvs and not ran(marks) and "ask" not in state.request_reads
    assert isinstance(park(state, steward, ARGS), RequestHeld)  # own directory: not a repository
    assert argvs


def test_another_spelling_of_the_requesters_own_directory_is_held(project: Path) -> None:
    link = project.parent / "link"
    link.symlink_to(project)
    for spelling in (link, f"{project}/."):
        assert "named by an agent" in held(
            park(_state(), project, named(spelling), confirmed=False)
        )
    assert isinstance(park(_state(), project, named(project), confirmed=False), NewWorktree)


def test_an_edit_of_repo_confirms_it_and_an_edit_of_another_field_does_not(
    steward: Path, project: Path
) -> None:
    from pptmstr.app import _reread, _reread_request

    state = _state()
    _session(state, steward)
    pending = _parked(state, steward, named(project))
    confirmed = asyncio.run(_reread(state, "ask", NODE, named(project), confirmed=True))
    assert isinstance(confirmed, NewWorktree)
    state.bridge.start()
    try:
        task = _reread_request(state, pending, {**named(project), "task": "Another.\nTask."})
        assert task is not None and "named by an agent" in str(task.result(timeout=30))
    finally:
        state.bridge.stop()


# -- a hold's remedy ---------------------------------------------------------------------


def _row(state: Any, cwd: Path, args: dict[str, Any]) -> PendingApproval:
    """A request parked with its ``repo`` unconfirmed, read again on the loop as the shell does."""
    from pptmstr.app import _reread_request

    _session(state, cwd)
    state.review.reread = functools.partial(_reread_request, state)
    resolved = park(state, cwd, args, confirmed=False)
    return dataclasses.replace(_parked(state, cwd, args), resolved=resolved)


def _draw(monkeypatch: pytest.MonkeyPatch, state: Any, row: PendingApproval) -> list[str]:
    """
    The row's controls with the remedy pressed: the buttons drawn, then the texts.
    """
    fake = MagicMock()
    fake.input_text_with_hint.return_value = (False, "")
    fake.button.side_effect = lambda label, *_: label.endswith("###remedy")
    draw_through(monkeypatch, fake)
    bridge = MagicMock()
    inbox.approval_controls(state.review, bridge, row, 0)
    assert not bridge.method_calls
    drawn = fake.button.call_args_list + fake.text.call_args_list
    return [call.args[0] for call in drawn]


def test_a_remedy_approves_nothing_and_the_row_then_shows_the_edited_reading(
    monkeypatch: pytest.MonkeyPatch, project: Path, tmp_path: Path
) -> None:
    git(project, "worktree", "add", "-q", "-b", "taken", str(tmp_path / "there"))
    state = _state()
    row = _row(state, project, {**ARGS, "branch": "taken"})
    assert isinstance(row.resolved, RequestHeld) and row.resolved.remedy is not None
    resolve = MagicMock()
    monkeypatch.setattr(review, "resolve", resolve)
    state.bridge.start()
    try:
        buttons = _draw(monkeypatch, state, row)
        state.review.rereads[row.id].future.result(timeout=30)
    finally:
        state.bridge.stop()
    plan = review.request_reading(state.review, row)
    resolve.assert_not_called()
    assert buttons == ["apply###remedy", "reject", "edit", "use branch taken-2"]  # no approve
    assert isinstance(plan, NewWorktree) and plan.branch == "taken-2"


def test_the_remedy_of_an_unconfirmed_repo_confirms_that_path_and_an_agent_cannot(
    monkeypatch: pytest.MonkeyPatch, project: Path, steward: Path
) -> None:
    from pptmstr.app import _reread_request

    state = _state()
    row = _row(state, steward, named(project))
    state.bridge.start()
    try:
        stamped = _reread_request(state, row, {**named(project), "_edited": True})
        assert stamped is not None and "named by an agent" in str(stamped.result(timeout=30))
        assert "ask" not in state.review.confirmed
        _draw(monkeypatch, state, row)
        state.review.rereads[row.id].future.result(timeout=30)
    finally:
        state.bridge.stop()
    plan = review.request_reading(state.review, row)
    assert isinstance(plan, NewWorktree) and plan.run_in == str(project)
    assert state.review.confirmed == {"ask"}
