"""
What a NEEDS YOU row says about a decision before the operator reads all of it.

An open decision's row says how many items it rests on that the operator may
not have seen, and that DETAIL lists them (planning/2026-11-30-decisions-reach-
the-operator.md, A.4): exactly the count of its ``sources``, nothing for the
stated "rests on nothing you have not seen", and "raised before" for a decision
filed before the field existed -- never a zero.

A ``raise_decision`` parked at the gate is laid out above its body
(``gate.rows.raised_decision``) on the row the operator can approve it from, as
DETAIL lays it out, with the raw arguments still listed under it.

Every case is drawn in a real ImGui frame, through ``draw_through``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from pptmstr.gate.rows import held_decision
from pptmstr.intents import AgentSpawned, ApprovalRequested, DecisionRaised, StateChanged
from pptmstr.model import (
    MAX_DECISION_SOURCES,
    AgentState,
    Decision,
    DecisionOption,
    NodeId,
    PendingApproval,
    Standing,
)
from pptmstr.store import Store
from pptmstr.ui import decision_view, inbox, review, typeset
from pptmstr.ui.compose import ComposeState
from pptmstr.ui.focus import FocusState
from tests.conftest import draw_through
from tests.test_gate_rows_raised_decision import preview

ROOT: NodeId = ("s1", None)
BUILDER: NodeId = ("s1", "agent-b")
RAISE = "mcp__pptmstr__raise_decision"

_ARGS: dict[str, Any] = {
    "situation": "The brand lead asked for the hero image.",
    "question": "Ship the 4 MB hero image?",
    "standing": "operators",
    "if_unanswered": "I stop here.",
    "options": [
        {"choice": "ship it", "consequence": "the page loads 4 MB more"},
        {"choice": "shrink it first", "consequence": "a day's delay"},
    ],
    "sources": ["c-0123456789ab", "planning/hero.md"],
    "channel": "brand",
}


def _decision(sources: tuple[str, ...] | None) -> Decision:
    """A decision with every field, or with ``sources`` None: filed before it existed."""
    return Decision(
        id="d-1",
        asker=BUILDER,
        question="force-push the release tag?",
        blocks=(),
        if_unanswered="the release waits",
        evidence="the tag is public",
        recommendation="do not",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=5.0,
        situation="the tag was cut from the wrong commit",
        options=(
            DecisionOption("force-push", "anyone who fetched it must re-fetch"),
            DecisionOption("cut a new tag", "the version number skips one"),
        ),
        sources=sources,
    )


def _store() -> Store:
    store = Store()
    for node, parent, kind in ((ROOT, None, None), (BUILDER, ROOT, "builder")):
        store.apply(
            AgentSpawned(
                node_id=node,
                parent=parent,
                task="cut the release",
                model="claude-opus-5",
                started_at=0.0,
                agent_type=kind,
            ),
            now=1.0,
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store


def _parked(tool_name: str, args: dict[str, Any]) -> ApprovalRequested:
    return ApprovalRequested(
        ROOT,
        PendingApproval(
            id="p1",
            node=ROOT,
            tool_name=tool_name,
            tool_use_id="tu-p1",
            raw_args=args,
            summary=f"{tool_name}  {args}",
            requested_at=6.0,
        ),
    )


class _Frames:
    """The inbox drawn in real frames, recording every text it puts on screen, in order."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, store: Store) -> None:
        self.store = store
        self.focus = FocusState()
        self.review = review.ReviewState()
        self.decisions = decision_view.DecisionState()
        self.said: list[str] = []
        self._monkeypatch = monkeypatch

    def __enter__(self) -> _Frames:
        self._context = imgui.create_context()
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1280.0, 900.0)
        io.delta_time = 1.0 / 60.0
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        said = self.said

        class Recording:
            def __getattr__(self, name: str) -> object:
                return getattr(imgui, name)

            @staticmethod
            def text_colored(colour: object, text: str) -> None:
                said.append(text)
                imgui.text_colored(colour, text)  # type: ignore[arg-type]

            @staticmethod
            def text_disabled(text: str) -> None:
                said.append(text)
                imgui.text_disabled(text)

            @staticmethod
            def text(text: str) -> None:
                said.append(text)
                imgui.text(text)

        draw_through(self._monkeypatch, Recording())
        return self

    def __exit__(self, *exc: object) -> None:
        imgui.destroy_context(self._context)

    def frame(self) -> list[str]:
        snap = self.store.snapshot()
        self.said.clear()
        imgui.new_frame()
        self.focus.settle(snap)
        imgui.set_next_window_pos(imgui.ImVec2(0.0, 0.0))
        imgui.set_next_window_size(imgui.ImVec2(1200.0, 880.0))
        imgui.begin("needs you")
        inbox.draw(
            snap,
            self.focus,
            self.review,
            ComposeState(),
            MagicMock(),
            MagicMock(),
            50.0,
            decisions=self.decisions,
        )
        imgui.end()
        imgui.end_frame()
        return list(self.said)


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Frames]:
    with _Frames(monkeypatch, _store()) as real:
        yield real


def _drawn(frames: _Frames) -> list[str]:
    """What the third frame drew, the cursor having settled on the only row."""
    frames.frame()
    frames.frame()
    return frames.frame()


# -- the count on a decision's row -------------------------------------------------------


@pytest.mark.parametrize("count", range(2, MAX_DECISION_SOURCES + 1))
def test_the_count_is_every_source_and_says_detail_lists_them(count: int) -> None:
    sources = tuple(f"t-{n:08x}" for n in range(count))
    assert (
        inbox.sources_line(_decision(sources))
        == f"rests on {count} items you may not have seen — DETAIL lists them"
    )


def test_one_source_is_one_item_and_detail_lists_it() -> None:
    assert (
        inbox.sources_line(_decision(("planning/hero.md",)))
        == "rests on 1 item you may not have seen — DETAIL lists it"
    )


def test_a_stated_nothing_says_nothing() -> None:
    assert inbox.sources_line(_decision(())) is None


def test_a_decision_raised_before_sources_says_so_and_counts_nothing() -> None:
    said = inbox.sources_line(_decision(None))
    assert said is not None
    assert "raised before" in said and "sources" in said
    assert not any(ch.isdigit() for ch in said), "no count, not even a zero"
    # Not the stated "nothing unseen" either: the asker never said what it rests on.
    assert "never recorded" in said


@pytest.mark.parametrize(
    "sources", [("c-0123456789ab", "planning/hero.md", "t-0000abcd"), ("planning/hero.md",)]
)
def test_the_row_draws_the_count_above_the_body_it_points_past(
    frames: _Frames, sources: tuple[str, ...]
) -> None:
    decision = _decision(sources)
    frames.store.apply(DecisionRaised(BUILDER, decision), now=5.0)

    drawn = _drawn(frames)

    line = inbox.sources_line(decision)
    assert line is not None
    assert drawn.count(line) == 1
    # Above the scrolled body, so it is read whether or not the body is scrolled
    # down to its sources: the situation is the body's first text.
    assert drawn.index(line) < drawn.index(decision.situation)
    # Exact: the body lists each source the count counts, one to a line.
    (listed,) = [text for text in drawn if sources[0] in text]
    assert listed.splitlines() == list(sources)


def test_a_row_whose_asker_states_nothing_unseen_draws_no_count(frames: _Frames) -> None:
    frames.store.apply(DecisionRaised(BUILDER, _decision(())), now=5.0)

    drawn = _drawn(frames)

    assert decision_view.SOURCES_NONE in drawn, "the row drawn is the decision's"
    assert not [text for text in drawn if text.startswith("rests on")]


def test_a_row_raised_before_sources_says_so_and_not_zero(frames: _Frames) -> None:
    decision = _decision(None)
    frames.store.apply(DecisionRaised(BUILDER, decision), now=5.0)

    drawn = _drawn(frames)

    line = inbox.sources_line(decision)
    assert line is not None and drawn.count(line) == 1
    assert drawn.index(line) < drawn.index(decision.situation)
    assert not [text for text in drawn if text.startswith("rests on")]


# -- a parked raise_decision, on the row it is approved from -----------------------------


# The band over a held raise of the builder's, which is what the row draws first.
BAND = decision_view.held_band("lead")


def _block(args: dict[str, Any]) -> list[str]:
    """What the row draws of a held raise, in its order (``preview``), band first."""
    held = held_decision(RAISE, args)
    assert held is not None
    return preview(held, "lead")


def _in_order(drawn: list[str], wanted: list[str]) -> int:
    """Where the last of ``wanted`` was drawn, each found after the one before it."""
    at = -1
    for text in wanted:
        at = drawn.index(text, at + 1)
    return at


def test_a_parked_decision_is_laid_out_above_its_arguments(frames: _Frames) -> None:
    frames.store.apply(_parked(RAISE, _ARGS), now=6.0)

    drawn = _drawn(frames)

    block = _block(_ARGS)
    assert "Ship the 4 MB hero image?" in block and "a day's delay" in block
    end = _in_order(drawn, block)
    # The raw arguments are still listed, under the block.
    assert drawn.index(inbox._NO_DIFF) > end
    args = inbox.argument_rows(RAISE, _ARGS)
    assert args and all(row in drawn[end:] for row in args)


def test_a_parked_decision_missing_a_field_says_it_is_refused(frames: _Frames) -> None:
    args = {key: value for key, value in _ARGS.items() if key != "sources"}
    frames.store.apply(_parked(RAISE, args), now=6.0)

    drawn = _drawn(frames)

    block = _block(args)
    assert any("which the bus refuses" in text for text in block)
    _in_order(drawn, block)


def test_the_block_is_drawn_under_the_typeset_renderer_too(
    frames: _Frames, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library's own body is stubbed: the block is drawn ahead of it either way."""
    monkeypatch.setattr(typeset, "enabled", lambda pane: pane is typeset.Pane.INBOX)
    bodies: list[str] = []

    def body(state: object, pending: PendingApproval, key: str) -> int:
        bodies.append(pending.id)
        return 0

    monkeypatch.setattr(inbox, "_typeset_body", body)
    frames.store.apply(_parked(RAISE, _ARGS), now=6.0)

    drawn = _drawn(frames)

    assert bodies, "the typeset body was the one drawn"
    _in_order(drawn, _block(_ARGS))


def test_another_call_has_no_decision_block(frames: _Frames) -> None:
    frames.store.apply(_parked("Bash", {"command": "git push"}), now=6.0)

    drawn = _drawn(frames)

    assert any("git push" in text for text in drawn), "the row drawn is the call's"
    assert BAND not in drawn


def test_an_edit_in_progress_draws_the_draft_and_not_the_agents_block(frames: _Frames) -> None:
    """
    The editor stands where the body stood, and what approve sends is the
    draft: a block of the agent's arguments over it would describe a call that
    is not the one being approved.
    """
    frames.store.apply(_parked(RAISE, _ARGS), now=6.0)
    frames.review.editing = "p1"
    frames.review.edits["p1"] = review.pretty_args(_parked(RAISE, _ARGS).pending)

    assert BAND not in _drawn(frames)
    assert frames.review.editing == "p1"

    frames.review.editing = None
    assert BAND in _drawn(frames), "the same row, its body drawn, has the block"
