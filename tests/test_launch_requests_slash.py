"""
A request's task never opens with a slash (``launchrequest.SLASH_REFUSED``).

The task is sent verbatim as the new session's first user prompt
(``AgentSession.run``'s opening), and the CLI runs a prompt that opens with "/"
as a skill or built-in command without a tool call the gate sees. So the
requester's text would choose what the operator's CLI executes. Refused at park
(``app._measure_request``) and at release (``bus.request_session``), each read
from the arguments as they stand there, so an operator's edit is held to it too.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from pptmstr import app, bus, launchrequest, launchrequestfile
from pptmstr.model import RequestHeld
from tests.test_launch_requests import (
    ASKED_ARGS,
    _call,
    _record,
    _released,
    _Requesting,
)

BODY = "\nEverything it needs to know."


@pytest.mark.parametrize(
    "task",
    [
        "/review" + BODY,
        "  /review" + BODY,
        "\n\t/review" + BODY,
        "\ufeff/review" + BODY,
        "\u200b/review" + BODY,
        "\u2060/review" + BODY,
        " \u200b\u00a0\u2060\ufeff /review" + BODY,
        "\u3000/review" + BODY,
        "/" + BODY,
    ],
    ids=[
        "leading",
        "spaces",
        "newline-tab",
        "bom",
        "zero-width-space",
        "word-joiner",
        "mixed-invisibles",
        "ideographic-space",
        "bare",
    ],
)
def test_a_task_opening_with_a_slash_is_refused(task: str) -> None:
    refused = launchrequest.stated({**ASKED_ARGS, "task": task})
    assert refused == launchrequest.SLASH_REFUSED
    assert "Start the brief with prose" in refused


@pytest.mark.parametrize(
    "task",
    [
        "Run the tests under tests/ and fix what fails." + BODY,
        "Build X.\n/review is the operator's to type, not yours.",
        "Read a/b/c first." + BODY,
        "\u200bRead a/b/c first, then /review it." + BODY,
    ],
)
def test_a_slash_anywhere_but_the_opening_is_allowed(task: str) -> None:
    asked = launchrequest.stated({**ASKED_ARGS, "task": task})
    assert isinstance(asked, launchrequest.Asked)
    assert asked.task == task


def test_an_operator_edit_that_adds_the_slash_starts_nothing() -> None:
    """
    The agent asked in prose; the row was edited to open with a slash. The
    release reads the edited arguments, so the shell is never asked.
    """
    session = _Requesting()
    said = _call(session, _released(task="/review" + BODY, **{bus.EDITED_KEY: True}))
    assert session.asked == []
    assert said == f"No session was started. {launchrequest.SLASH_REFUSED}"
    assert _record(launchrequestfile.REQUEST_NAME) is None


def test_a_slash_task_is_held_at_park_before_any_git() -> None:
    """
    Held on the row, so it is never approvable. ``state`` is never read on
    this path: the refusal is the first thing asked.
    """
    state: Any = None
    held = asyncio.run(
        app._measure_request(state, "req-1", "/nowhere", {**ASKED_ARGS, "task": " /x" + BODY})
    )
    assert isinstance(held, RequestHeld)
    assert launchrequest.SLASH_REFUSED in held.reason
