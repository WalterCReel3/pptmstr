"""
DETAIL's foot at a narrow and at a short pane, typeset on, in real ImGui frames.

DETAIL in FOCUS is where a parked item is acted on, and its controls are drawn
in the dock window under the body (``detail._foot``), which has no sideways
scrollbar: a press past the right edge cannot be reached. These hold, at 450 and
380 px wide, that every press of an approval, a session request held with a
remedy, a command closed, open, armed and held on a cut script, and a decision
is inside the pane, and that the foot's measured height grows with the lines its
presses flowed onto. At 260 and 200 px tall, that an approval's and a command's
foot gives up the room a decision's answer box would need, so the pane does not
scroll and its heading stays where it is; and at the operator's 750 x 440 that
it keeps the one height for every kind.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Callable
from typing import Any

import pytest

from pptmstr import launchrequest
from pptmstr.command import TIMEOUT_CHOICES_S, ScriptShown
from pptmstr.gate import park as gate_park
from pptmstr.intents import ApprovalRequested, CommandRequested, DecisionRaised
from pptmstr.model import DecisionOption, PendingApproval, RequestHeld
from pptmstr.store import Store
from pptmstr.ui import command_view, decision_view, detail, review, typeset, widgets
from pptmstr.ui.focus import FocusState
from tests import test_command_rows as cr
from tests import test_decision_view as dv

Rect = tuple[float, float, float, float]

# The operator's DETAIL in FOCUS.
OPERATOR = (750.0, 440.0)


class _Bridge:
    def resolve(self, *_: Any) -> None:
        pass

    def emit(self, *_: Any) -> None:
        pass


def _bash(store: Store) -> None:
    raw = {
        "command": "\n".join(f"rsync -a build/stage-{n}/ /srv/stage-{n}/" for n in range(30)),
        "description": "stage every release directory",
    }
    pending = PendingApproval(
        id="p1",
        node=cr.CHILD,
        tool_name="Bash",
        tool_use_id="tu-p1",
        raw_args=raw,
        summary=gate_park.summarize("Bash", raw),
        requested_at=1.0,
        diff="",
        texts=gate_park.diff_texts("Bash", raw),
    )
    store.apply(ApprovalRequested(cr.CHILD, pending), now=1.0)


def _request(store: Store) -> None:
    pending = PendingApproval(
        id="p2",
        node=cr.CHILD,
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-p2",
        raw_args={"branch": "feat-x", "task": "Build X.", "reason": "because"},
        summary="request",
        requested_at=1.0,
        resolved=RequestHeld(
            "the branch is checked out at /home/me/.pptmstr/worktrees/repo/feat-x",
            remedy=("confirm repo /home/me/.pptmstr/worktrees/repository/feat-x-long-name", "{}"),
        ),
    )
    store.apply(ApprovalRequested(cr.CHILD, pending), now=1.0)


def _decision(store: Store) -> None:
    asked = dv.decision(
        "d-1",
        asker=cr.CHILD,
        blocks=(),
        body="Two ways to cut the release.",
        evidence="",
        recommendation="",
        options=(DecisionOption("keep it", ""), DecisionOption("drop it", "")),
        sources=(),
        recommended=0,
    )
    store.apply(DecisionRaised(cr.CHILD, asked), now=2.0)


def _command(store: Store) -> None:
    """A command whose script DETAIL shows cut, which holds run with a reason under it."""
    content = "".join(f"echo {n}\n" for n in range(40))
    script = ScriptShown("/work/tree/s.sh", content, hashlib.sha256(content.encode()).hexdigest())
    asked = dataclasses.replace(cr.asked(1), scripts=(script,))
    store.apply(CommandRequested(cr.CHILD, asked, None, cr.WALL + 5.0), now=5.0)


APPROVAL, REQUEST, DECISION = "approval:p1", "approval:p2", "decision:d-1"
COMMAND = f"command:{cr.cid(1)}"


class Pane:
    """
    DETAIL alone in a window of ``size`` -- FOCUS, so it is the place to act --
    a real ImGui frame at a time, with where each press was drawn in the last
    frame, the window's rectangle, its scroll, and its body's rectangle.
    """

    def __init__(
        self,
        im: Any,
        monkeypatch: pytest.MonkeyPatch,
        size: tuple[float, float],
        on: str,
        *,
        opened: bool = False,
    ) -> None:
        self.im, self.size = im, size
        self.store = cr.team()
        for put in (_bash, _request, _decision, _command):
            put(self.store)
        self.focus = FocusState()
        snap = self.store.snapshot()
        self.focus.settle(snap)
        self.focus.to_obligation(next(o for o in snap.needs_you if o.key == on))
        self.review = review.ReviewState()
        self.decisions = decision_view.DecisionState()
        self.detail = detail.DetailState()
        self.rows = cr.rows(wired=True, opened=cr.cid(1) if opened else None)
        self.title = f"##detail-foot-{on}-{size[0]:.0f}x{size[1]:.0f}"
        self.at: dict[str, Rect] = {}
        self.window: Rect = (0.0, 0.0, 0.0, 0.0)
        self.scroll = self.scroll_max = 0.0
        # How far right anything in the foot reached in the last frame.
        self.foot_right = 0.0
        self.body: Rect = (0.0, 0.0, 0.0, 0.0)
        for name in ("button", "radio_button", "input_text_with_hint"):
            monkeypatch.setattr(im, name, self._recorded(getattr(im, name)))
        real_small = widgets.small_button

        def small_button(label: str) -> bool:
            pressed = bool(real_small(label))
            self.at[label.split("##")[0]] = self._rect()
            return pressed

        monkeypatch.setattr(widgets, "small_button", small_button)
        real_foot = detail._foot

        def foot(state: detail.DetailState, draw: Callable[[], None]) -> None:
            # The window's furthest reach, cleared for the foot and put back after:
            # what the foot alone reached, not the heading or the body above it.
            dc = im.internal.get_current_window().dc
            held = im.ImVec2(dc.cursor_max_pos.x, dc.cursor_max_pos.y)
            dc.cursor_max_pos = im.ImVec2(0.0, held.y)
            real_foot(state, draw)
            self.foot_right = float(dc.cursor_max_pos.x)
            dc.cursor_max_pos = im.ImVec2(max(held.x, self.foot_right), dc.cursor_max_pos.y)

        monkeypatch.setattr(detail, "_foot", foot)

    def _rect(self) -> Rect:
        low, high = self.im.get_item_rect_min(), self.im.get_item_rect_max()
        return (float(low.x), float(low.y), float(high.x), float(high.y))

    def _recorded(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def recorded(label: str, *rest: Any) -> Any:
            answer = real(label, *rest)
            self.at[label.split("##")[0] or label] = self._rect()
            return answer

        return recorded

    def frame(self, count: int = 1) -> None:
        im = self.im
        for _ in range(count):
            typeset.pre_frame()
            im.new_frame()
            self.at.clear()
            im.set_next_window_pos(im.ImVec2(10.0, 10.0))
            im.set_next_window_size(im.ImVec2(*self.size))
            im.begin(self.title)
            try:
                snap = self.store.snapshot()
                self.focus.settle(snap)
                detail.draw(
                    snap,
                    self.focus,
                    self.review,
                    self.detail,
                    100.0,
                    self.decisions,
                    self.rows,
                    _Bridge(),  # type: ignore[arg-type]
                )
                low, size = im.get_window_pos(), im.get_window_size()
                self.window = (low.x, low.y, low.x + size.x, low.y + size.y)
                self.scroll, self.scroll_max = float(im.get_scroll_y()), float(
                    im.get_scroll_max_y()
                )
                (body,) = [
                    w
                    for w in im.get_current_context().windows
                    if w.active
                    and w.name.startswith(self.title + "/##detail_")
                    and "/" not in w.name[len(self.title) + 1 :]
                ]
                self.body = (
                    body.pos.x,
                    body.pos.y,
                    body.pos.x + body.size.x,
                    body.pos.y + body.size.y,
                )
            finally:
                im.end()
                im.render()

    def inside(self, label: str) -> bool:
        """Whether ``label`` was drawn wholly inside the pane's window."""
        x0, y0, x1, y1 = self.at[label]
        left, top, right, bottom = self.window
        return left <= x0 and top <= y0 and x1 <= right + 0.5 and y1 <= bottom + 0.5

    def fits_sideways(self) -> bool:
        """Whether nothing in the foot ran past the window's right edge, less its padding."""
        padding = float(self.im.get_style().window_padding.x)
        return 0.0 < self.foot_right <= self.window[2] - padding + 0.5


# Each kind's foot, and the presses it is acted on with there.
KINDS: dict[str, tuple[str, bool, tuple[str, ...]]] = {
    "approval": (APPROVAL, False, ("##reason", "approve", "reject", "edit")),
    "request": (REQUEST, False, ("##reason", "apply", "reject", "edit")),
    "closed command": (COMMAND, False, (detail.OPEN_COMMAND,)),
    "command": (
        COMMAND,
        True,
        (
            "##reason",
            command_view.RUN,
            command_view.REFUSE,
            command_view.EDIT,
            *(command_view.timeout_label(s) for s in TIMEOUT_CHOICES_S),
        ),
    ),
    "decision": (DECISION, False, (decision_view.SEND, decision_view.DISMISS)),
}


@pytest.mark.parametrize("width", [450.0, 380.0])
@pytest.mark.parametrize("kind", list(KINDS))
def test_every_press_in_the_foot_is_in_the_pane_at_a_narrow_width(
    seam: Any, monkeypatch: pytest.MonkeyPatch, kind: str, width: float
) -> None:
    on, opened, presses = KINDS[kind]
    pane = Pane(seam, monkeypatch, (width, OPERATOR[1]), on, opened=opened)
    pane.frame(4)
    for label in presses:
        assert label in pane.at and pane.inside(label), label
        assert pane.at[label][1] >= pane.body[3], f"{label} is under the body"
    assert pane.fits_sideways(), "nothing in the foot runs past the pane's right edge"
    assert pane.scroll_max == 0.0


@pytest.mark.parametrize("width", [450.0, 380.0])
def test_an_armed_run_and_an_armed_answer_are_in_the_pane_at_a_narrow_width(
    seam: Any, monkeypatch: pytest.MonkeyPatch, width: float
) -> None:
    pane = Pane(seam, monkeypatch, (width, OPERATOR[1]), COMMAND, opened=True)
    command_view._arm(pane.rows.state, command_view.freeze(cr.cid(1), cr.ASKED, 600))
    pane.frame(4)
    assert pane.inside(command_view.CONFIRM_RUN) and pane.inside(command_view.EDIT)
    assert pane.fits_sideways() and pane.scroll_max == 0.0

    pane = Pane(seam, monkeypatch, (width, OPERATOR[1]), DECISION)
    pane.decisions.drafts["d-1"] = "keep it"
    pane.decisions.arm("d-1", decision_view.Act.SEND)
    pane.frame(4)
    assert pane.inside(decision_view.CONFIRM[decision_view.Act.SEND])
    assert pane.inside(decision_view.BACK)
    assert pane.fits_sideways() and pane.scroll_max == 0.0


@pytest.mark.parametrize("kind", ["approval", "command"])
def test_the_foot_is_measured_with_the_lines_its_presses_flowed_onto(
    seam: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    on, opened, _ = KINDS[kind]
    wide = Pane(seam, monkeypatch, OPERATOR, on, opened=opened)
    wide.frame(4)
    narrow = Pane(seam, monkeypatch, (380.0, OPERATOR[1]), on, opened=opened)
    narrow.frame(4)
    # The presses that sat beside the reason box are a line under it.
    assert narrow.detail.foot_drawn >= wide.detail.foot_drawn + seam.get_frame_height()


@pytest.mark.parametrize("height", [260.0, 200.0])
@pytest.mark.parametrize("kind", ["approval", "closed command"])
def test_a_short_pane_keeps_its_heading_and_the_kinds_own_foot(
    seam: Any, monkeypatch: pytest.MonkeyPatch, kind: str, height: float
) -> None:
    """
    Too short for the heading, the one height and a body of a few lines, the
    foot is the controls' own: the body has a line or more and not ImGui's
    least, every press is in the pane, and the pane does not scroll, its
    heading with it.
    """
    on, opened, presses = KINDS[kind]
    pane = Pane(seam, monkeypatch, (OPERATOR[0], height), on, opened=opened)
    pane.frame(4)
    for label in presses:
        assert pane.inside(label), label
    assert pane.scroll_max == 0.0 and pane.scroll == 0.0
    assert pane.body[3] - pane.body[1] >= seam.get_text_line_height_with_spacing()


def test_at_the_operators_size_every_kind_keeps_the_one_height(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """750 x 440 has room for the one height: the body's edge is where it is for every kind."""
    bottoms = set()
    for on, opened, _ in KINDS.values():
        pane = Pane(seam, monkeypatch, OPERATOR, on, opened=opened)
        pane.frame(4)
        assert pane.scroll_max == 0.0, on
        bottoms.add(round(pane.body[3], 1))
    assert len(bottoms) == 1, bottoms
