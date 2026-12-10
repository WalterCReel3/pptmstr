"""
The line over the composer, and the line over its box when a message came back.

Both are one line whatever the state: the box under them moves when their height
does, and a state line that wraps at a narrow pane pushes the input down a line
each time the state changes. The wording is ``compose.state_line`` and
``compose.why_line``, pure, so every variant is checked without a frame.
"""

from __future__ import annotations

import pytest

from pptmstr.model import AgentState, NodeId
from pptmstr.ui import compose
from pptmstr.ui.compose import STATE_LINE_MAX, ComposeState, Tone, state_line, why_line

EVERY_VARIANT = [(state, notice) for state in AgentState for notice in (False, True)]


@pytest.mark.parametrize(("state", "notice"), EVERY_VARIANT)
def test_every_state_line_is_one_short_line(state: AgentState, notice: bool) -> None:
    line = state_line(state, notice_turn=notice)

    assert line.text and "\n" not in line.text
    assert len(line.text) <= STATE_LINE_MAX, line.text
    assert "\n" not in line.detail


@pytest.mark.parametrize(
    ("state", "notice", "said"),
    [
        (AgentState.THINKING, False, "a message now joins this turn"),
        (AgentState.RUNNING_TOOL, False, "joins this turn"),
        (AgentState.THINKING, True, "held until pptmstr's notice is answered"),
        (AgentState.SUPERVISING, True, "held until pptmstr's notice is answered"),
        (AgentState.SPAWNING, False, "not connected yet; a message comes back"),
        (AgentState.SUPERVISING, False, "supervising - a message is read now"),
        (AgentState.AWAITING_INPUT, False, "this session is waiting for you"),
        (AgentState.RATE_LIMITED, False, "retrying by itself; a message now runs next"),
        (AgentState.DONE, False, "it can no longer be messaged"),
    ],
)
def test_the_line_says_where_a_message_sent_now_goes(
    state: AgentState, notice: bool, said: str
) -> None:
    assert said in state_line(state, notice_turn=notice).text


def test_what_the_short_line_leaves_out_is_in_its_tooltip() -> None:
    """The mid-turn line says "or runs next"; the tooltip says why it is not known which."""
    mid = state_line(AgentState.THINKING, notice_turn=False)
    held = state_line(AgentState.THINKING, notice_turn=True)

    assert "otherwise" in mid.detail and "a turn of its own" in mid.detail
    assert "then gets a turn of its own" in held.detail


def test_a_session_waiting_for_the_operator_is_inked_to_say_so() -> None:
    assert state_line(AgentState.AWAITING_INPUT, notice_turn=False).tone is Tone.AWAITING
    assert state_line(AgentState.SUPERVISING, notice_turn=False).tone is Tone.SUPERVISING


# -- the line over the box -------------------------------------------------------------


def test_one_reason_is_the_line_as_it_is() -> None:
    assert why_line("not delivered: the session is not connected") == (
        "not delivered: the session is not connected"
    )


def test_several_reasons_are_one_line_with_how_many_follow() -> None:
    line = why_line("queued: first\nnot delivered: second\nnot delivered: third\n")

    assert line == "queued: first (+2 more)"
    assert "\n" not in line


def test_no_reason_is_no_line() -> None:
    assert why_line("") == "" and why_line("\n \n") == ""


def test_the_whole_of_what_came_back_is_the_tooltip(monkeypatch: pytest.MonkeyPatch) -> None:
    """The line is the first reason; every reason is there on hover."""
    from tests.test_ui_text import said_by

    node: NodeId = ("n", None)
    state = ComposeState()
    state.returned[node] = "first reason\nsecond reason"

    said = said_by(monkeypatch, lambda: compose.said_why(state, node, width=300.0), compose)

    assert said.has("first reason (+1 more)")
    assert said.has("first reason\nsecond reason")
    assert "set_tooltip" in said.calls


def test_nothing_came_back_draws_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_ui_text import said_by

    said = said_by(
        monkeypatch, lambda: compose.said_why(ComposeState(), ("n", None), width=300.0), compose
    )

    assert said.strings == [] and said.calls == []
