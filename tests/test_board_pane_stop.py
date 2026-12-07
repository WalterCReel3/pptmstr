"""
BOARD: a task the session's lead gave back by stopping its holder, as the pane
draws it.

The stop is a fact on the row (``BoardTask.stopped``, from ``model.Task.stopped``):
the lead ended the holder's claim, the task is open to another claimer, and the
lead said why and what the holder's calls were allowed to write. ``read_board``
says so. Without it here the operator's row is an ordinary pending task with no
holder, and the half-done work is on nobody's screen.

It is not ``owner_label``'s ``[holder, stopped]``, which is a claimer whose run
ended with the task still claimed. Both can be on one row -- a task the stop gave
back, claimed again by an agent whose run then ended -- and the two must read
apart.

Drawn as ``test_board_pane`` draws: with ``imgui`` a ``MagicMock`` for what was
drawn, in what order and in which colour, and in real ImGui frames on the
``test_typeset_views`` rig for the cut, the hover and both renderers.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from types import MappingProxyType
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr.board import text as board_text
from pptmstr.board.rows import BoardTask, board_tasks
from pptmstr.bridge import Bridge
from pptmstr.intents import TaskReleased
from pptmstr.model import AgentState, NodeId, Snapshot, Task, TaskState
from pptmstr.store import _apply
from pptmstr.theme import P
from pptmstr.ui import board_pane, typeset
from tests.test_board_pane import (
    QA,
    ROOT,
    Frames,
    _fake_imgui,
    _Line,
    _spoken,
    at_root,
    board_snapshot,
    record,
)

DEV: NodeId = ("s1", "agent-dev")

NOTE = (
    "the base was wrong, start again from main -- reviewer: files its calls were "
    "allowed to write: src/a.py, src/b.py (a Bash command's writes are not listed)"
)


@pytest.fixture(autouse=True)
def old_renderer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The seam off for every test that did not ask for it, as in ``test_board_pane``:
    a mocked ``imgui`` has no frame for the seam to draw in.
    """
    if "seam" not in request.fixturenames:
        monkeypatch.setattr(typeset, "enabled", lambda pane=None: False)


def _team(*tasks: Task, dev: AgentState = AgentState.DONE) -> Snapshot:
    """
    ``board_snapshot`` with its two agents on record under their roles, so a row
    names each by the name it answers to and the two names differ. The reviewer
    is the one the lead stops; the builder is who claims after it.
    """
    snap = board_snapshot(*tasks)
    reviewer = dataclasses.replace(record(QA), agent_type="reviewer")
    builder = dataclasses.replace(record(DEV), agent_type="builder", state=dev)
    nodes = {**snap.nodes, QA: reviewer, DEV: builder}
    return dataclasses.replace(snap, nodes=MappingProxyType(nodes), order=(ROOT, QA, DEV))


def _stopped(**task: Any) -> Snapshot:
    """
    The reviewer's claim on t1, ended by the lead's stop through the reducer: the
    path ``bus.stop_agent`` takes (``intents.TaskReleased.stop_note``). ``task``
    then rewrites the task, for what became of it after the stop.
    """
    held = Task(
        id="t1",
        title="do t1",
        detail="the spec",
        declared_by=ROOT,
        state=TaskState.CLAIMED,
        claimed_by=QA,
    )
    snap, _ = _apply(
        _team(held), TaskReleased(ROOT, "t1", request_id="r", at=5.0, stop_note=NOTE), 5.0
    )
    released = snap.tasks["t1"]
    # Setup: the reducer took the lead's stop, so the row below is the store's.
    assert released.state is TaskState.PENDING and released.claimed_by is None
    assert [(mark.holder, mark.note) for mark in released.stopped] == [(QA, NOTE)]
    if not task:
        return snap
    later = dataclasses.replace(released, **task)
    return dataclasses.replace(snap, tasks=MappingProxyType({"t1": later}))


def _row(snap: Snapshot) -> BoardTask:
    (row,) = board_tasks(snap, "s1")
    return row


def _holder(snap: Snapshot) -> str:
    ((holder, _),) = _row(snap).stopped
    return holder


# Every character is this many pixels wide to the fake, so a room is a count.
_CHAR = 7.0


def _drawn(
    monkeypatch: pytest.MonkeyPatch,
    snap: Snapshot,
    *,
    opened: bool = False,
    room: float = 10_000.0,
    hovered: bool = False,
) -> MagicMock:
    """
    The pane drawn once into a fake whose text has a width and whose rows have
    ``room`` pixels left on them, with every row open or every row closed and
    the mouse over every item or none.
    """
    fake = MagicMock()
    fake.tree_node_ex.return_value = opened
    fake.calc_text_size.side_effect = lambda s, *a, **k: MagicMock(x=_CHAR * len(s), y=16.0)
    fake.get_content_region_avail.return_value = MagicMock(x=room, y=400.0)
    fake.is_item_hovered.return_value = hovered
    fake.begin_tooltip.return_value = True
    fake.get_font_size.return_value = 16.0
    _fake_imgui(monkeypatch, fake)
    monkeypatch.setattr(board_pane, "section", MagicMock())
    board_pane.draw(snap, at_root(snap), board_pane.BoardState(), Bridge())
    return fake


def _texts(fake: MagicMock) -> list[str]:
    return [str(call.args[1]) for call in fake.text_colored.call_args_list]


def _colours(fake: MagicMock) -> dict[str, object]:
    return {str(call.args[1]): call.args[0] for call in fake.text_colored.call_args_list}


# -- the closed row ------------------------------------------------------------


def test_a_task_the_leads_stop_gave_back_says_so_and_why_on_its_closed_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The row as it ships: the lead's stop, whose claim it ended, and the lead's
    reason, on a line of the row and not behind its triangle. Nothing was cut,
    so the mouse over it opens no tooltip.
    """
    snap = _stopped()
    fake = _drawn(monkeypatch, snap, hovered=True)
    texts = _texts(fake)

    line = board_pane.stop_line(_holder(snap), NOTE)
    assert line in texts, texts
    assert line.startswith(f"stopped by the lead, and its claim given back: {_holder(snap)}")
    assert "the base was wrong, start again from main" in line
    fake.begin_tooltip.assert_not_called()


def test_a_stop_longer_than_its_row_is_cut_there_and_the_whole_of_it_is_the_tooltip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    One line however long the lead's account, cut to the room left on it with
    the cut marked, and the whole of it on hover, wrapped at a reading width
    and not at the screen's.
    """
    snap = _stopped()
    line = board_pane.stop_line(_holder(snap), NOTE)
    room = _CHAR * 40
    fake = _drawn(monkeypatch, snap, room=room, hovered=True)

    cut, whole = [t for t in _texts(fake) if t.startswith("stopped by the lead")]
    assert cut.endswith("…") and _CHAR * len(cut) <= room
    assert line.startswith(cut[:-1])
    assert whole == line
    order = [
        name
        for name, *_ in fake.mock_calls
        if name in {"begin_tooltip", "push_text_wrap_pos", "text_colored", "end_tooltip"}
    ]
    at = order.index("begin_tooltip")
    assert order[at : at + 3] == ["begin_tooltip", "push_text_wrap_pos", "text_colored"]
    assert "end_tooltip" in order[at:]
    (wrap,) = [
        call.args[0]
        for call in fake.push_text_wrap_pos.call_args_list
        if call.args and call.args[0] > 0.0
    ]
    assert wrap > 0.0


def test_a_cut_stop_the_mouse_is_not_over_opens_no_tooltip(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _drawn(monkeypatch, _stopped(), room=_CHAR * 40, hovered=False)

    fake.begin_tooltip.assert_not_called()


# -- the opened row ------------------------------------------------------------


def test_an_opened_row_says_whose_claim_the_stop_ended_and_quotes_the_leads_account_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The heading is the pane's and names the holder; the account under it is the
    lead's reason and the holder's paths, so it is drawn behind the author's bar,
    whole, and nowhere bare -- the cut line is the closed row's alone.
    """
    snap = _stopped()
    lines = _spoken(monkeypatch, snap, at_root(snap))

    heading = _Line(board_pane.stop_heading(_holder(snap)), False)
    account = _Line(NOTE, True)
    assert heading in lines and account in lines, lines
    assert lines.index(account) == lines.index(heading) + 1
    assert not any(NOTE in line.text for line in lines if not line.quoted)


def test_an_opened_row_bounds_a_long_account_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    long = "x" * (board_pane._MAX_STOP_CHARS + 50)
    (mark,) = _stopped().tasks["t1"].stopped
    snap = _stopped(stopped=(dataclasses.replace(mark, note=long),))
    texts = _texts(_drawn(monkeypatch, snap, opened=True))

    assert "x" * board_pane._MAX_STOP_CHARS in texts
    assert long not in texts
    assert "... 50 more character(s) not shown" in texts


# -- apart from a holder whose run ended -----------------------------------------


def _with_owner(texts: list[str]) -> list[str]:
    return [t for t in texts if t.startswith("[")]


def test_a_released_row_names_no_holder_and_is_not_drawn_as_a_run_that_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The stop gave the claim back, so the row has no holder: no owner label at
    all, and the reviewer is named only on the lead's-stop line.
    """
    snap = _stopped()
    texts = _texts(_drawn(monkeypatch, snap))

    assert _with_owner(texts) == []
    assert not any(", stopped]" in t for t in texts)
    assert sum(_holder(snap) in t for t in texts) == 1


def test_a_holder_whose_run_ended_is_not_drawn_as_stopped_by_the_lead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The other "stopped": still claimed, the claimer's run over. That row keeps
    its owner label and says nothing of the lead.
    """
    held = Task(id="t1", title="do t1", declared_by=ROOT, state=TaskState.CLAIMED, claimed_by=DEV)
    snap = _team(held, dev=AgentState.DONE)
    texts = _texts(_drawn(monkeypatch, snap))

    assert _with_owner(texts) == [board_pane.owner_label(_row(snap))]
    assert _with_owner(texts)[0].endswith(", stopped]")
    assert not any("by the lead" in t for t in texts)


def test_a_row_claimed_again_after_the_stop_by_an_agent_whose_run_ended_says_both_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The stopped reviewer is named on the lead's-stop line, the builder whose run
    ended on the owner label, and neither line names the other.
    """
    snap = _stopped(state=TaskState.CLAIMED, claimed_by=DEV)
    row = _row(snap)
    claimer = row.owner
    # Setup: two agents, two names, and the claimer's run is over.
    assert row.owner_gone and claimer is not None and claimer != _holder(snap)
    texts = _texts(_drawn(monkeypatch, snap))

    (owner,) = _with_owner(texts)
    assert owner == f"[{claimer}, stopped]"
    (stop,) = [t for t in texts if t.startswith("stopped by the lead")]
    assert _holder(snap) in stop and claimer not in stop
    assert _holder(snap) not in owner


# -- colour --------------------------------------------------------------------


@pytest.mark.parametrize("opened", [False, True], ids=["closed", "opened"])
def test_a_stop_on_unfinished_work_is_a_warning_and_on_finished_work_it_is_history(
    monkeypatch: pytest.MonkeyPatch, opened: bool
) -> None:
    """
    Unfinished, the row is work the lead pulled back with something half-written
    behind it: the warning colour. Finished by another claimer, the row's own
    standing says what is owed, and the stop is how it got there.
    """
    pending = _stopped()
    done = _stopped(state=TaskState.COMPLETED, claimed_by=DEV, result="rebuilt from main")
    said = board_pane.stop_heading if opened else (lambda h: board_pane.stop_line(h, NOTE))

    assert _colours(_drawn(monkeypatch, pending, opened=opened))[said(_holder(pending))] is (
        P.warn.vec4
    )
    assert _colours(_drawn(monkeypatch, done, opened=opened))[said(_holder(done))] is (
        P.text_dim.vec4
    )


# -- one wording with read_board ------------------------------------------------


def test_the_pane_says_a_stop_in_the_words_read_board_says_it_in() -> None:
    """
    The team reads the same row through ``read_board``; the operator and the
    team must not be told one stop two ways.
    """
    snap = _stopped()
    row = _row(snap)

    assert board_pane.stop_heading(_holder(snap)) in board_text._board_line(row)


def test_a_holders_name_with_a_line_break_is_drawn_on_the_panes_line_as_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _stopped()
    row = _row(snap)
    broken = dataclasses.replace(row, stopped=(("rev\niewer", NOTE),))

    flat = board_pane.flat_task(broken)

    assert flat.stopped == (("rev iewer", NOTE),)


# -- in real frames, under either renderer ---------------------------------------


@pytest.fixture
def frames(seam: Any, monkeypatch: pytest.MonkeyPatch) -> Frames:
    return Frames(seam, monkeypatch)


@pytest.fixture
def stop_at(frames: Frames, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """
    The middle of the lead's-stop line, in screen pixels, as the last frame drew it.
    """
    im = frames.im
    where: dict[str, Any] = {}
    drawn = im.text_colored

    def text(colour: Any, string: str) -> None:
        drawn(colour, string)
        if string.startswith("stopped by the lead") and "middle" not in where:
            lo, hi = im.get_item_rect_min(), im.get_item_rect_max()
            where["middle"] = ((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0)

    monkeypatch.setattr(im, "text_colored", text)
    yield where


@pytest.mark.parametrize("set_by_library", [False, True], ids=["native", "typeset"])
def test_in_dear_imgui_the_stop_is_cut_on_a_closed_row_whole_on_hover_and_whole_when_opened(
    frames: Frames, stop_at: dict[str, Any], set_by_library: bool
) -> None:
    """
    The typeset branch is drawn wherever the library can draw, so a line only
    the native row has is one the operator loses for the library being there.
    """
    typeset.configure(typeset=set_by_library, mono=False)
    assert typeset.enabled(typeset.Pane.BOARD) is set_by_library
    im = frames.im
    snap = _stopped()
    line = board_pane.stop_line(_holder(snap), NOTE)

    closed = frames.draw(snap, width=320.0)
    (cut,) = [s for s in closed if s.startswith("stopped by the lead")]
    assert cut.endswith("…") and line.startswith(cut[:-1])

    im.get_io().add_mouse_pos_event(*stop_at["middle"])
    frames.draw(snap, width=320.0)
    hovered = frames.draw(snap, width=320.0)
    assert line in hovered, hovered
    im.get_io().add_mouse_pos_event(-1.0, -1.0)
    frames.draw(snap, width=320.0)

    opened = frames.draw(snap, "t1", width=320.0)
    assert board_pane.stop_heading(_holder(snap)) in opened
    assert not any(s.startswith("stopped by the lead") and "·" in s for s in opened)
    if set_by_library:
        shown = {frames.shown(key) for key in frames.pane.views.keys()}
        assert NOTE in shown, shown
    else:
        assert NOTE in opened
