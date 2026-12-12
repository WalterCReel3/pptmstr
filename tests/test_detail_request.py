"""
DETAIL's body for a parked ``request_session``: what pptmstr resolved it to when
it parked, and its hold, in the words the inbox row draws (``inbox.request_said``).

The must-not-break: every surface that can approve a request shows what the
approve will launch and every hold on it. DETAIL acts when the queue is off
screen, so it is such a surface, and it says the same lines under the editor too.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr import launchrequest
from pptmstr.model import ApprovalNeeded, NewWorktree, NodeId, PendingApproval, RequestHeld
from pptmstr.theme import P
from pptmstr.ui import detail, inbox, review, typeset
from tests.conftest import draw_through
from tests.test_launch_requests_row_links import _world

ROOT: NodeId = ("s", None)
PLAN = NewWorktree(
    run_in="/repo",
    main_root="/repo-main",
    branch="feat-x",
    path="/home/me/.pptmstr/worktrees/repo/feat-x",
    base="0123456789abcdef0123456789abcdef01234567",
)
ARGS = {"branch": "feat-x", "task": "Build X.", "reason": "because"}


def _parked(
    resolved: NewWorktree | RequestHeld | None,
    tool: str = launchrequest.QUALIFIED,
) -> ApprovalNeeded:
    return ApprovalNeeded(
        node=ROOT,
        since=1.0,
        summary=tool,
        approval=PendingApproval(
            id="ask",
            node=ROOT,
            tool_name=tool,
            tool_use_id="tu-1",
            raw_args=dict(ARGS),
            summary=tool,
            requested_at=1.0,
            resolved=resolved,
        ),
    )


def _fake(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock()
    fake.get_frame_count.return_value = 1
    fake.button.return_value = False
    fake.input_text_with_hint.return_value = (False, "")
    fake.input_text_multiline.return_value = (False, json.dumps(ARGS))
    fake.calc_text_size.side_effect = lambda s: MagicMock(x=8.0 * len(s), y=16.0)
    draw_through(monkeypatch, fake)
    typeset.configure(typeset=False)
    return fake


def _drawn(fake: MagicMock) -> list[str]:
    return [str(call.args[1]) for call in fake.text_colored.call_args_list]


def _row_says(parked: ApprovalNeeded) -> list[str]:
    return [text for _, text in inbox.request_said(parked.approval)]


@pytest.mark.parametrize(
    "resolved",
    [PLAN, RequestHeld("the branch is checked out at /x"), None],
    ids=["placed", "held", "unmeasured"],
)
@pytest.mark.parametrize("acting", [False, True], ids=["reading", "acting"])
def test_detail_says_every_line_the_row_says(
    monkeypatch: pytest.MonkeyPatch, resolved: Any, acting: bool
) -> None:
    fake = _fake(monkeypatch)
    parked = _parked(resolved)
    said = _row_says(parked)
    assert said
    detail._approval(review.ReviewState(), detail.DetailState(), parked, acts=acting)
    drawn = _drawn(fake)
    for line in said:
        assert line in drawn


def test_detail_shows_the_path_base_and_main_root_claim() -> None:
    """The words the must-not-break names, read from the shared helper."""
    said = " ".join(_row_says(_parked(PLAN)))
    assert PLAN.path in said
    assert PLAN.branch in said and PLAN.base[:12] in said
    assert "as the requester's checkout claims it" in said and PLAN.main_root in said


def test_a_hold_is_drawn_as_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    detail._approval(review.ReviewState(), detail.DetailState(), _parked(RequestHeld("taken")))
    warned = [
        str(call.args[1])
        for call in fake.text_colored.call_args_list
        if call.args[0] is P.warn.vec4
    ]
    assert any("approve is held: taken" in line for line in warned)


def test_the_lines_stay_while_the_call_is_open_for_editing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An edit does not lift a hold, so the editor does not hide it."""
    fake = _fake(monkeypatch)
    parked = _parked(RequestHeld("taken"))
    state = review.ReviewState()
    state.editing = parked.approval.id
    state.edits[parked.approval.id] = json.dumps(ARGS)
    detail._approval(state, detail.DetailState(), parked, acts=True)
    drawn = _drawn(fake)
    for line in _row_says(parked):
        assert line in drawn


def test_another_tools_body_gains_no_line(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    parked = _parked(RequestHeld("x"), tool="Bash")
    assert _row_says(parked) == []
    detail._approval(review.ReviewState(), detail.DetailState(), parked)
    drawn = " ".join(_drawn(fake))
    assert "approve is held" not in drawn and "worktree:" not in drawn


# --- the write-request line (inbox.write_request_said, hands R4 and S14) -------


def _hands() -> tuple[Any, ApprovalNeeded]:
    """A connector call that carries out an open write request, as the row reads it."""
    from tests.test_inbox_rail import _hands_snapshot

    snap, parked = _hands_snapshot()
    call = parked("Merged PR 12 :tada:")
    return snap, ApprovalNeeded(node=call.node, since=1.0, summary=call.summary, approval=call)


def test_detail_says_the_write_request_line_the_row_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch)
    snap, parked = _hands()
    said = [text for _, text in inbox.write_request_said(snap, parked.approval)]
    assert said[0].startswith("carries out c-000000000001")
    detail._approval(review.ReviewState(), detail.DetailState(), parked, snap=snap)
    drawn = _drawn(fake)
    assert said[0] in drawn


def test_detail_matches_the_kept_edit_not_the_call_as_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approve sends the kept edit, so DETAIL's line is of the edit, as the row's is."""
    fake = _fake(monkeypatch)
    snap, parked = _hands()
    state = review.ReviewState()
    state.edits[parked.approval.id] = json.dumps({"channel": "#deploys", "text": "lunch?"})
    detail._approval(state, detail.DetailState(), parked, acts=True, snap=snap)
    drawn = _drawn(fake)
    assert "as edited, carries out no write request open for this session" in drawn
    assert not any("carries out c-000000000001" in line for line in drawn)


def test_draw_hands_the_approval_body_the_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wiring: without ``snap`` the body draws no write-request line at all."""
    import dataclasses

    from pptmstr.ui.focus import FocusState

    snap, parked = _hands()
    snap = dataclasses.replace(snap, needs_you=(parked,))
    focus = FocusState()
    focus.to_obligation(parked)
    reached: list[Any] = []
    draw_through(monkeypatch, MagicMock())
    monkeypatch.setattr(detail, "_header", MagicMock())
    monkeypatch.setattr(detail, "_approval", lambda *a, **k: reached.append(k.get("snap")))
    detail.draw(snap, focus, review.ReviewState(), detail.DetailState(), 10.0)
    assert reached == [snap]


# --- read as the operator reads it (planning/2026-12-12-arm-b-ui.md, item 11) ---

SHAPED = {
    **ARGS,
    "task": "Build X.\nThen test it.",
    "template": "feature",
    "model": "claude-sonnet-5",
    "effort": "medium",
    "policy": "autonomous",
    "repo": "/elsewhere",
}


def test_a_request_reads_as_its_fields_and_then_what_approve_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Branch, task, why and its shape, then every line the row says of what approve
    starts under that heading, then the links. An argument with no field of its
    own is still listed; none that has one is listed twice.
    """
    fake = _fake(monkeypatch)
    parked = _parked(PLAN)
    parked = dataclasses.replace(
        parked, approval=dataclasses.replace(parked.approval, raw_args=dict(SHAPED))
    )
    snap = _world()
    detail._approval(review.ReviewState(), detail.DetailState(), parked, snap=snap)
    drawn = _drawn(fake)

    marks = [
        "feat-x",
        detail.TASK_LABEL,
        "Build X.\nThen test it.",
        detail.WHY_LABEL,
        "because",
        detail.request_shape(SHAPED),
        "repo",
        "/elsewhere",
        detail.REQUEST_STARTS,
        *_row_says(parked),
        *[text for _, text in inbox.request_links_said(snap, parked.approval)],
    ]
    at = [drawn.index(mark) for mark in marks]
    assert at == sorted(at)
    # Not listed as arguments: "task" is drawn once, as its field's label.
    assert drawn.count(detail.TASK_LABEL) == 1
    for name in ("branch", "reason", "template", "model", "effort", "policy"):
        assert name not in drawn


def test_a_requests_warnings_keep_their_ink_under_what_approve_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch)
    parked = _parked(PLAN)
    detail._approval(review.ReviewState(), detail.DetailState(), parked)
    inks = {str(call.args[1]): call.args[0] for call in fake.text_colored.call_args_list}
    for who, text in inbox.request_said(parked.approval):
        assert inks[text] is (P.warn.vec4 if who == inbox.WARN else P.text_dim.vec4), text


def test_the_shape_line_says_what_a_request_does_not_state() -> None:
    assert detail.request_shape(SHAPED) == (
        "template feature · model claude-sonnet-5 · medium effort · asks for autonomous"
    )
    assert detail.request_shape(ARGS) == (
        "no template · the default model · the default effort · no rung asked for: strict"
    )
    assert detail.request_shape({"model": ["a", "b"]}).split(" · ")[1] == "model ['a', 'b']"


def test_a_task_past_the_bound_holds_approve_until_it_is_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch)
    monkeypatch.setattr(review, "SETTLED_LINES", 3)
    parked = _parked(PLAN)
    task = "one\ntwo\nthree\nfour\nfive"
    parked = dataclasses.replace(
        parked, approval=dataclasses.replace(parked.approval, raw_args={**ARGS, "task": task})
    )
    pane = detail.DetailState()
    unset = detail._approval(review.ReviewState(), pane, parked)
    drawn = _drawn(fake)
    assert unset == 2 and "one\ntwo\nthree" in drawn and task not in drawn
    assert "… 2 more lines not set" in drawn

    pane.whole = (parked.key, "request")
    fake.reset_mock()
    assert detail._approval(review.ReviewState(), pane, parked) == 0
    assert task in _drawn(fake)


def test_a_holds_remedy_is_set_in_the_code_face_where_the_foot_is_proportional(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    DETAIL's foot is in the proportional face; the remedy names a path, so it is
    set in the code face there, under the presses. The queue's row is the chrome
    and draws it as it did, beside apply.
    """
    from contextlib import contextmanager

    faces: list[typeset.Weight] = []

    @contextmanager
    def font(weight: typeset.Weight, size: float | None = None) -> Any:
        faces.append(weight)
        yield

    fake = _fake(monkeypatch)
    monkeypatch.setattr(typeset, "font", font)
    held = _parked(RequestHeld("taken", remedy=("confirm repo /r/x", "{}"))).approval

    inbox.approval_controls(review.ReviewState(), MagicMock(), held, 0, code_face=True)
    assert faces == [typeset.Weight.CODE]
    assert _drawn(fake)[-1] == "apply: confirm repo /r/x"
    assert [c.args[0] for c in fake.button.call_args_list] == ["apply###remedy", "reject", "edit"]

    faces.clear()
    fake.reset_mock()
    inbox.approval_controls(review.ReviewState(), MagicMock(), held, 0)
    assert faces == []
    assert [c.args[0] for c in fake.text.call_args_list] == ["confirm repo /r/x"]


def test_detail_sets_its_remedy_in_the_code_face_where_it_is_typeset() -> None:
    """The wiring: DETAIL's foot asks for the code face exactly when its words are proportional."""
    import inspect

    source = inspect.getsource(detail._controls)
    assert "code = typeset.enabled(typeset.Pane.DETAIL)" in source
    assert "code_face=code" in source
