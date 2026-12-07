"""
What a parked request's row must have shown before it is approved, by a press or by a
key (research/MERGE-AUDIT-26-27.md A2, A3, A17), and what a command's departed row says
of a withdrawal the lead's stop made.

- **A held ``a`` approves once.** ``review.handle_keys`` reads it without key repeat, and
  answers it only from a reading of the frame before, which is a reading taken with the
  cursor on the row: a row the cursor has just reached is not approved on what a pane
  drew of it on an earlier visit.
- **A one-press remedy's plan is drawn wrapped, the policy first, with everything an
  unheld row of that plan says**, and counts as shown only in a frame that drew every
  line of it whole.

The key tests drive a headless ImGui context with real key repeat; the row tests draw in
a real one with the product's font (``tests/conftest.py``'s ``imgui``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from pptmstr import app, launchrequest, region, worktree
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentSpawned, ApprovalRequested, ApprovalResolved, CommandWithdrawn
from pptmstr.model import (
    ApprovalNeeded,
    Edit,
    NewWorktree,
    NodeId,
    PendingApproval,
    ProjectRules,
    RepositoriesFound,
    RequestedClone,
    RequestedInPlace,
    RequestedWorktree,
    RequestHeld,
    RequestRung,
    Snapshot,
    TrustDirectory,
)
from pptmstr.store import Store
from pptmstr.ui import inbox, review
from pptmstr.ui.focus import FocusState
from tests.test_command_rows import CHILD, WALL, cid, owed_commands, request, team
from tests.test_command_rows import ROOT as LEAD
from tests.test_review_keys import RecordingBridge

ROOT: NodeId = ("s1", None)

# -- a held a ------------------------------------------------------------------------


@contextmanager
def headless() -> Iterator[None]:
    """
    A headless ImGui context, as ``tests/test_review_keys.py``'s ``frame`` fixture
    makes one: its own per run here, since a key held in one run is still down in
    the next.
    """
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(800, 600)
    io.delta_time = 1 / 60
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        yield
    finally:
        imgui.destroy_context(ctx)


@contextmanager
def frame() -> Iterator[None]:
    imgui.new_frame()
    try:
        yield
    finally:
        imgui.end_frame()


def worktree_request(pid: str, *, at: float) -> PendingApproval:
    """
    A parked request for a session that pptmstr resolved to a worktree at park.
    """
    return PendingApproval(
        id=pid,
        node=ROOT,
        tool_name=launchrequest.QUALIFIED,
        tool_use_id=f"tu-{pid}",
        raw_args={"branch": f"feat-{pid}", "task": "Build X.", "reason": "because"},
        summary=launchrequest.QUALIFIED,
        requested_at=at,
        resolved=NewWorktree(
            run_in="/repo",
            main_root="/repo",
            branch=f"feat-{pid}",
            path=f"/home/me/.pptmstr/worktrees/repo/feat-{pid}",
            base="0123456789abcdef0123456789abcdef01234567",
        ),
    )


class Window:
    """
    Two parked requests, p1 above p2, driven in the order ``app`` keeps each frame
    as far as a parked row goes: the store's snapshot; the cursor settled on it
    (``FocusState.settle``, which follows a row that left to the row that took its
    place); the keys (``review.handle_keys``); then the inbox, which prunes what
    left the queue, draws only the row under the cursor expanded (``inbox.py``'s
    ``expanded``) and reports that row's body whole (``ReviewState.body_shown``).
    """

    def __init__(self) -> None:
        self.store = Store()
        self.store.apply(
            AgentSpawned(
                node_id=ROOT,
                parent=None,
                task="a task",
                model="claude-sonnet-5",
                started_at=0.0,
                cwd="/repo",
            ),
            now=0.0,
        )
        for at, pid in ((1.0, "p1"), (2.0, "p2")):
            self.store.apply(ApprovalRequested(ROOT, worktree_request(pid, at=at)), now=at)
        self.focus = FocusState()
        self.state = review.ReviewState()
        self.bridge = RecordingBridge()

    def point_at(self, pid: str) -> None:
        """
        The operator put the cursor on ``pid``'s row.
        """
        row = next(
            o
            for o in self.store.snapshot().needs_you
            if isinstance(o, ApprovalNeeded) and o.approval.id == pid
        )
        self.focus.to_obligation(row)

    def settle(self) -> Snapshot:
        snap = self.store.snapshot()
        self.focus.settle(snap)
        return snap

    def under_cursor(self, snap: Snapshot) -> str | None:
        current = self.focus.obligation(snap)
        return current.approval.id if isinstance(current, ApprovalNeeded) else None

    def keys(self, snap: Snapshot) -> None:
        review.handle_keys(snap, self.focus, self.state, self.bridge)  # type: ignore[arg-type]

    def draw(self, snap: Snapshot, now: float | None = None) -> None:
        self.state.prune({p.id for p in snap.approvals})
        at = int(imgui.get_frame_count())
        shown = self.under_cursor(snap)
        if shown is not None:
            self.state.body_shown(review.INBOX, shown, 0, at, now)
        self.state.pane_drew(review.INBOX, at, True)

    def frame(self, now: float | None = None) -> None:
        with frame():
            snap = self.settle()
            self.keys(snap)
            self.draw(snap, now)

    def release(self, pid: str) -> None:
        """
        The gate released ``pid``'s agent and said so: the row leaves the queue.
        """
        self.store.apply(ApprovalResolved(ROOT, pid, approved=True), now=3.0)

    def approved(self) -> list[str]:
        return [pid for pid, decision in self.bridge.resolved if decision.approved]


def visited_then_back_on_p1(window: Window) -> float:
    """
    p2 opened for half a second a minute ago, then the cursor back on p1 for a second:
    p2 has a whole reading from an earlier visit, and every dwell is long spent. Returns
    the clock those frames were drawn at, a minute in the past.
    """
    io = imgui.get_io()
    then = time.monotonic() - 60.0
    window.point_at("p2")
    for _ in range(30):
        window.frame(now=then)
        then += io.delta_time
    window.point_at("p1")
    for _ in range(60):
        window.frame(now=then)
        then += io.delta_time
    return then


def a_held_onto_p2() -> Window:
    """
    The operator approves p1 with ``a`` and keeps ``a`` down while p1's agent is
    released; the cursor then follows to p2, which was opened on an earlier visit.
    Returns the window as it is after the frame the cursor landed on p2, which is the
    frame whose keys are read before any pane has drawn p2 under the cursor.

    The release can arrive on any frame. It is delivered here on the first frame
    whose ``a`` ImGui reports as a repeat of the held key; at 60 frames a second
    and ImGui's default repeat (0.275 s, then every 0.05 s), one frame in three
    once the key has been down a quarter second is such a frame.
    """
    io = imgui.get_io()
    window = Window()
    visited_then_back_on_p1(window)

    io.add_key_event(imgui.Key.a, True)
    window.frame()
    if window.approved() != ["p1"]:
        pytest.fail(f"setup: the press of a over p1 sent {window.approved()}, not p1")

    for _ in range(60):
        with frame():
            repeat = imgui.is_key_pressed(imgui.Key.a) and not imgui.is_key_pressed(
                imgui.Key.a, repeat=False
            )
            if repeat:
                window.release("p1")
            snap = window.settle()
            if repeat:
                if window.under_cursor(snap) != "p2":
                    pytest.fail(f"setup: the cursor is on {window.under_cursor(snap)}, not p2")
                if imgui.get_io().want_capture_keyboard:
                    pytest.fail("setup: an ImGui item has the keyboard, so no key acts")
            window.keys(snap)
            window.draw(snap)
        if repeat:
            return window
    pytest.fail("setup: ImGui reported no repeat of the held a within a second")


def test_a_held_a_does_not_approve_the_next_request_before_it_is_drawn_under_the_cursor() -> None:
    """
    The frame the cursor lands on p2 reads the keys before the inbox draws p2, so
    nothing on that frame says p2 is on screen. Approving it there approves a
    request for a session -- an in-place one or a clone among them -- whose plan the
    operator has not been shown since the cursor reached it.
    """
    with headless():
        window = a_held_onto_p2()

    assert window.approved() == ["p1"], (
        "a held a approved p2 on the frame the cursor landed on it, before any pane drew "
        "it there, on the reading of its earlier visit"
    )


def test_a_held_a_does_not_approve_the_next_request_however_long_it_is_held() -> None:
    """
    Held on past the landing, p2 is drawn under the cursor every frame and its dwell
    runs out after ``ARM_DELAY_S`` (real time: the dwell is the monotonic clock's). A
    repeating key would approve it then and again on every repeat while it stays
    parked. One press is one approve: only a new press sends p2, and the control
    makes it.
    """
    with headless():
        io = imgui.get_io()
        window = a_held_onto_p2()
        p2 = next(p for p in window.store.snapshot().approvals if p.id == "p2")
        repeats = 0
        for _ in range(42):
            time.sleep(io.delta_time)
            with frame():
                if imgui.is_key_pressed(imgui.Key.a) and not imgui.is_key_pressed(
                    imgui.Key.a, repeat=False
                ):
                    repeats += 1
                snap = window.settle()
                window.keys(snap)
                window.draw(snap)
        held_for = window.approved()

        if repeats < 5:
            pytest.fail(f"setup: ImGui reported {repeats} repeats of the held a")
        still = review.withheld(window.state, p2)
        if still is not None:
            pytest.fail(f"setup: p2 is still held after the hold: {still}")
        io.add_key_event(imgui.Key.a, False)
        window.frame()
        io.add_key_event(imgui.Key.a, True)
        window.frame()
        if window.approved()[len(held_for) :] != ["p2"]:
            pytest.fail(f"control: a new press over p2 sent {window.approved()[len(held_for):]}")

    assert held_for == ["p1"], f"a held for {42 / 60:.2f}s sent {held_for}"


def test_a_new_press_on_the_frame_the_cursor_reaches_a_row_does_not_approve_it() -> None:
    """
    ``j`` and ``a`` together, fresh: the cursor reaches p2 inside ``handle_keys``, and
    ``a`` is read there. p2's only reading is a minute old, from an earlier visit, and
    whole, with its dwell long spent; it is not a reading of p2 under the cursor now.
    The control is the next frame's press, after the inbox drew p2: it sends.
    """
    with headless():
        io = imgui.get_io()
        window = Window()
        then = visited_then_back_on_p1(window)
        io.add_key_event(imgui.Key.j, True)
        io.add_key_event(imgui.Key.a, True)
        window.frame(now=then)
        on_landing = window.approved()
        if window.under_cursor(window.settle()) != "p2":
            pytest.fail("setup: j did not move the cursor to p2")
        refused = review.refusal_for(window.state, "p2")

        io.add_key_event(imgui.Key.j, False)
        io.add_key_event(imgui.Key.a, False)
        window.frame(now=then)
        io.add_key_event(imgui.Key.a, True)
        window.frame(now=then)
        after = window.approved()[len(on_landing) :]
        if after != ["p2"]:
            pytest.fail(f"control: a press after p2 was drawn sent {after}")

    assert on_landing == [], "a approved p2 on the reading of its earlier visit"
    assert refused == review.NOT_DRAWN


def test_a_key_counts_only_a_reading_of_the_frame_before() -> None:
    """
    The keys are read before the panes draw, so the newest reading there can be is the
    frame before's; one older is of a frame in which no pane drew the call. A button,
    pressed in the frame that drew the body, and the batch forms, which never needed a
    reading, give no frame or are not asked.
    """
    call = PendingApproval(
        id="w1",
        node=ROOT,
        tool_name="Write",
        tool_use_id="tu-w1",
        raw_args={"path": "w1"},
        summary="Write w1",
        requested_at=1.0,
    )
    state = review.ReviewState()
    state.body_shown(review.INBOX, "w1", 0, frame=10)

    assert review.withheld(state, call, frame=11) is None
    assert review.withheld(state, call, frame=12) == review.NOT_DRAWN
    assert review.withheld(state, call) is None
    assert review.withheld(state, call, unread=True, frame=12) is None


# -- a remedy's plan, drawn --------------------------------------------------------------

OWN = "/home/me/Source/pptmstr"
BASE = "0123456789abcdef0123456789abcdef01234567"
TASK = "Build X.\nThen test it."
RULES = ProjectRules(deny=((".claude/settings.json", "Bash(rm:*)"),))
AUTONOMOUS = RequestRung(Policy.AUTONOMOUS, True, Policy.AUTONOMOUS, True)


def parked_as(held: RequestHeld | RequestedInPlace, args: dict[str, Any]) -> PendingApproval:
    return PendingApproval(
        id="p1",
        node=ROOT,
        tool_name=launchrequest.QUALIFIED,
        tool_use_id="tu-p1",
        raw_args=args,
        summary=launchrequest.QUALIFIED,
        requested_at=1.0,
        resolved=held,
    )


def own_repo_held(branch: str = "feat") -> tuple[RequestHeld, PendingApproval]:
    """
    A request at autonomous for a worktree of pptmstr's own repository, held as
    ``app._own_hold`` holds it: the lower rung, and a separate clone beside it.
    """
    path = f"/home/me/.pptmstr/worktrees/pptmstr/{branch}"
    plan = RequestedWorktree(
        run_in=OWN,
        main_root=OWN,
        branch=branch,
        path=path,
        base=BASE,
        rung=AUTONOMOUS,
        project_rules=RULES,
    )
    clone = RequestedClone(
        source=OWN, branch=branch, path=path, base=BASE, rung=AUTONOMOUS, project_rules=RULES
    )
    held = app._own_hold(
        Policy.AUTONOMOUS, "autonomous writes pptmstr's own git directory", plan, clone=clone
    )
    args = {"branch": branch, "task": TASK, "reason": "because", "policy": "autonomous"}
    return held, parked_as(held, args)


DIRECTORY = "/home/me/proj"
BELOW = RepositoriesFound(("/home/me/proj/a", "/home/me/proj/b"))


def in_place(rung: RequestRung = AUTONOMOUS) -> RequestedInPlace:
    return RequestedInPlace(
        directory=DIRECTORY,
        layout=worktree.NotARepository(),
        rung=rung,
        project_rules=RULES,
        live_here=("sess-live",),
        repositories=BELOW,
    )


def in_place_args() -> dict[str, Any]:
    return {"directory": DIRECTORY, "task": TASK, "reason": "because", "policy": "autonomous"}


def untrusted_held() -> tuple[RequestHeld, PendingApproval]:
    """
    A request at autonomous in a directory with two repositories below it that the
    operator has not trusted, held as ``app._trust_hold`` holds it.
    """
    held = app._trust_hold(Policy.AUTONOMOUS, DIRECTORY, BELOW, (), in_place())
    return held, parked_as(held, in_place_args())


def label_of(remedy: object) -> str:
    assert isinstance(remedy, Edit | TrustDirectory)
    return remedy.label


def unheld_lines(plan: Any, args: dict[str, Any]) -> list[tuple[str, str]]:
    """
    What the row of a request that resolved to ``plan`` says, unheld.
    """
    return inbox.request_said(parked_as(plan, args))


def test_each_remedy_says_what_an_unheld_row_of_its_plan_says() -> None:
    """
    The lower rung's press approves a worktree at permissive: its lines are that row's
    lines, the checkout and main repository claims, the project rules and the git reach
    among them, under the label. The clone's are the clone row's, but for its M1 line,
    which the hold's reason already says, once.
    """
    held, pending = own_repo_held()
    row = inbox.request_said(pending)
    texts = [text for _, text in row]
    assert inbox.git_reach_said(OWN) in row, "the lower rung's press grants a reach unsaid"
    assert sum("Bash(rm:*)" in text for text in texts) == 2, "a press's rules unsaid"
    assert sum("(M1)" in text for text in texts) == 1
    assert "(M1)" in texts[0] and texts[0].startswith("starts nothing as it stands")

    rung, clone = inbox.remedies_said(pending, None, held)
    assert rung.remedy == held.remedy and isinstance(rung.plan, RequestedWorktree)
    assert rung.plan.rung.asked is Policy.PERMISSIVE
    unheld = unheld_lines(rung.plan, {})
    assert rung.lines[0] == (unheld[0][0], f"{label_of(held.remedy)}: {unheld[0][1]}")
    assert list(rung.lines[1:]) == unheld[1:]
    texts = [text for _, text in rung.lines]
    assert any("Bash(rm:*)" in text for text in texts)
    assert inbox.git_reach_said(OWN) in rung.lines

    assert clone.remedy == held.alternative and isinstance(clone.plan, RequestedClone)
    unheld = unheld_lines(clone.plan, {})
    assert unheld[-1] == inbox.CLONE_M1
    assert list(clone.lines[1:]) == unheld[1:-1]
    assert any("Bash(rm:*)" in text for _, text in clone.lines)


# What the directory reaches, as the row and the trust hold's reason say it.
REACH = region.repositories_said(DIRECTORY, BELOW)


def test_an_untrusted_directorys_remedies_say_its_rules_and_live_sessions() -> None:
    """
    Both presses start a session in the directory: the trust at autonomous, the lower
    rung at permissive. Each says the project rules and the live session there, as the
    unheld row does; what the directory reaches is the hold's reason, said once.
    """
    held, pending = untrusted_held()
    assert REACH in held.reason
    row = [text for _, text in inbox.request_said(pending)]
    assert sum("Bash(rm:*)" in text for text in row) == 2, "a press's rules unsaid"
    live = "1 live session already runs in this directory"
    assert sum(live in text for text in row) == 2, "a press's live session unsaid"
    assert sum(REACH in text for text in row) == 1

    trust, lower = inbox.remedies_said(pending, None, held)
    reach = [(inbox.WARN, REACH)]
    for said, policy in ((trust, Policy.AUTONOMOUS), (lower, Policy.PERMISSIVE)):
        assert isinstance(said.plan, RequestedInPlace) and said.plan.rung.asked is policy
        unheld = unheld_lines(said.plan, in_place_args())
        assert list(said.lines[1:]) == [line for line in unheld[1:] if line not in reach]
        texts = [text for _, text in said.lines]
        assert texts[0].startswith(f"{label_of(said.remedy)}: policy {policy.value}, ")
        assert any("Bash(rm:*)" in text for text in texts)
        assert any(live in text for text in texts)


def test_an_own_repository_hold_in_place_says_what_its_lower_rung_reaches() -> None:
    """
    Held in place for pptmstr's own repository, the reason names no reach: the lower
    rung's lines say the repositories below the directory themselves.
    """
    held = app._own_hold(
        Policy.AUTONOMOUS, "inside pptmstr's own repository", in_place(), in_place=True
    )
    pending = parked_as(held, in_place_args())
    assert REACH not in held.reason
    assert (inbox.WARN, REACH) in inbox.request_said(pending)

    (lower,) = inbox.remedies_said(pending, None, held)
    assert (inbox.WARN, REACH) in lower.lines


# The product's font is 8 px a column at 16 px; this is NEEDS YOU's usable width at a
# 1280 px viewport (dt-spinoff's GAP-2 measurement, from the dock split ratios).
NEEDS_YOU = 654.0


def drawn(
    im: Any,
    monkeypatch: pytest.MonkeyPatch,
    state: review.ReviewState,
    pending: PendingApproval,
    *,
    inside: Callable[[Callable[[], None]], None] = lambda draw: draw(),
) -> list[tuple[str, float, Any, Any, Any]]:
    """
    One real frame of ``inbox.request_resolution`` in a window whose content is
    ``NEEDS_YOU`` wide, drawn ``inside`` whatever the caller wraps it in. Each line it
    drew, as (text, the width it had to wrap in, its rect's two corners, and the clip
    rect's far corner).
    """
    lines: list[tuple[str, float, Any, Any, Any]] = []
    real = im.text_colored

    def spy(colour: Any, text: str) -> None:
        width = im.get_content_region_avail().x
        real(colour, text)
        far = im.get_window_draw_list().get_clip_rect_max()
        lines.append((text, width, im.get_item_rect_min(), im.get_item_rect_max(), far))

    monkeypatch.setattr(im, "text_colored", spy)
    padding = im.get_style().window_padding.x
    im.new_frame()
    im.set_next_window_pos(im.ImVec2(10.0, 10.0))
    im.set_next_window_size(im.ImVec2(NEEDS_YOU + 2 * padding, 780.0))
    # No scrollbar: one left by a taller frame before would narrow the wrap by its width.
    im.begin("##approval-rows", None, im.WindowFlags_.no_scrollbar.value)
    try:
        inside(lambda: inbox.request_resolution(state, pending))
    finally:
        im.end()
        im.render()
    return lines


def on_first_line(im: Any, text: str, word: str, width: float) -> bool:
    """
    Whether ``word`` ends on the first line ``text`` wraps to at ``width``: the text up
    to the space after it lays out on one line, so the wrap breaks after it.
    """
    end = text.index(" ", text.index(word) + len(word))
    return bool(im.calc_text_size(text[:end], None, False, width).y <= im.get_text_line_height())


def test_a_remedy_line_wraps_with_its_policy_on_its_first_line(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A 200-character branch makes the lower rung's line some 600 characters: unwrapped it
    ran far past any pane and the policy was its last words. Wrapped, every line of every
    remedy lies inside the pane, the rung and whether it is sandboxed are on the first
    line, and each plan is recorded as shown.
    """
    held, pending = own_repo_held("b" * 200)
    state = review.ReviewState()

    lines = drawn(imgui, monkeypatch, state, pending)

    label = label_of(held.remedy)
    text, width, low, high, far = next(line for line in lines if line[0].startswith(label))
    assert text.startswith(f"{label}: policy permissive, not sandboxed; will make ")
    assert "b" * 200 in text
    assert width == pytest.approx(NEEDS_YOU, abs=1.0)
    assert high.y - low.y >= 3 * imgui.get_text_line_height()
    assert on_first_line(imgui, text, "policy permissive", width)
    assert on_first_line(imgui, text, "not sandboxed", width)
    for text, _, _, high, far in lines:
        assert high.x <= far.x, f"past the pane: {text[:60]}"
    assert set(state.plans_shown[pending.id]) == {label, label_of(held.alternative)}


def test_a_remedy_plan_clipped_across_is_not_recorded_as_shown(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A clip rect narrower than the wrap cuts the long lines of both plans, each one's label
    line among them: nothing is recorded, so ``review.plan_refusal`` holds the press. The
    same frame unclipped records both.
    """
    held, pending = own_repo_held("b" * 200)
    labels = (label_of(held.remedy), label_of(held.alternative))

    def narrowed(draw: Callable[[], None]) -> None:
        imgui.push_clip_rect(imgui.ImVec2(0.0, 0.0), imgui.ImVec2(300.0, 2000.0), True)
        try:
            draw()
        finally:
            imgui.pop_clip_rect()

    clipped = review.ReviewState()
    lines = drawn(imgui, monkeypatch, clipped, pending, inside=narrowed)
    cut = [text for text, _, _, high, far in lines if high.x > far.x]
    assert all(any(text.startswith(f"{label}: ") for text in cut) for label in labels)
    assert pending.id not in clipped.plans_shown

    whole = review.ReviewState()
    drawn(imgui, monkeypatch, whole, pending)
    assert set(whole.plans_shown[pending.id]) == {
        label_of(held.remedy),
        label_of(held.alternative),
    }


def test_one_line_of_a_remedy_cut_short_keeps_that_plan_unshown(
    imgui: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The plan counts only whole: the lower rung's git reach warning cut, and its label
    line whole, is that plan not shown; the clone's lines, all whole, are.
    """
    held, pending = own_repo_held()
    reach = inbox.git_reach_said(OWN)[1]
    drawing: list[str] = []
    real = inbox._said_line

    def note(who: str, text: str) -> None:
        drawing.append(text)
        real(who, text)

    monkeypatch.setattr(inbox, "_said_line", note)
    monkeypatch.setattr(inbox, "_drawn_whole", lambda: drawing[-1] != reach)
    state = review.ReviewState()

    imgui.new_frame()
    imgui.begin("##approval-rows-cut")
    try:
        inbox.request_resolution(state, pending)
    finally:
        imgui.end()
        imgui.render()

    assert reach in drawing
    assert set(state.plans_shown[pending.id]) == {label_of(held.alternative)}


# -- a command the lead's stop withdrew ----------------------------------------------------


def test_a_command_the_leads_stop_withdrew_says_so_and_why_where_its_row_was() -> None:
    """
    The mark a departed command's row leaves says who took it back: the lead's stop
    with the lead's reason, never "by its asker", which is the asker's own withdrawal.
    """
    store = team()
    request(store, 1, now=2.0)
    request(store, 2, now=3.0)
    first, second = owed_commands(store.snapshot())
    store.apply(
        CommandWithdrawn(LEAD, cid(1), None, WALL + 9.0, stop_reason="wrong migration"), now=9.0
    )
    store.apply(CommandWithdrawn(CHILD, cid(2), None, WALL + 9.5), now=9.5)
    after = store.snapshot()

    stopped = inbox.departure_line(after, first)
    assert stopped.endswith(
        "was withdrawn when the lead stopped its asker: nothing ran. The lead's reason: "
        "wrong migration"
    )
    assert "by its asker" not in stopped
    assert inbox.departure_line(after, second).endswith("was withdrawn by its asker: nothing ran")
