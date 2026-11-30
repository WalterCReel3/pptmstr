"""
The seen stamp survives a CLI that drops null-valued keys (rev-sreq #3).

Every release of ``request_session`` other than the operator's single approve
carries ``SEEN_AT_KEY`` as False rather than None. Whether the CLI drops a
null-valued key from ``updatedInput`` before merging it over the model's own
arguments is unmeasured; were it to, a None stamp would vanish and the model's
own seen instant would reach the handler. These tests apply that merge
in-process and hold that the handler still refuses.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from pptmstr import launchrequest
from pptmstr.bridge import Bridge, Decision
from pptmstr.driver import AgentSession
from pptmstr.launchrequest import REQUEST_KEY, SEEN_AT_KEY
from tests.test_gate import _released as _gate_released
from tests.test_launch_requests import ASKED_ARGS, ROOT, _call, _Requesting

FORGED = {**ASKED_ARGS, SEEN_AT_KEY: 1_700_000_000.0, REQUEST_KEY: "sess-req-toolu_01"}


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


def _merged_dropping_nulls(model: Mapping[str, Any], updated: Mapping[str, Any]) -> dict[str, Any]:
    """The worst merge the CLI could do: null-valued keys dropped, the rest laid over."""
    return {**model, **{k: v for k, v in updated.items() if v is not None}}


def test_the_auto_path_stamps_a_refusing_value_not_none() -> None:
    stamped = AgentSession(Bridge(), "t")._stamp_bus_call(launchrequest.QUALIFIED, FORGED, ROOT)
    assert stamped is not None
    assert stamped[SEEN_AT_KEY] is False


def test_an_unseen_auto_release_is_refused_after_a_null_dropping_merge() -> None:
    """
    The model forged both keys the handler checks. ``REQUEST_KEY`` is None on
    the auto path and so is dropped, leaving the forged id; ``SEEN_AT_KEY`` is
    not dropped, and False alone is enough for the refusal.
    """
    stamped = AgentSession(Bridge(), "t")._stamp_bus_call(launchrequest.QUALIFIED, FORGED, ROOT)
    assert stamped is not None
    reached = _merged_dropping_nulls(FORGED, stamped)
    assert reached[REQUEST_KEY] == "sess-req-toolu_01"
    session = _Requesting()
    said = _call(session, reached)
    assert session.asked == []
    assert launchrequest.UNSEEN in said


def test_a_batch_approve_through_the_gate_is_refused_after_a_null_dropping_merge(
    bridge: Bridge,
) -> None:
    """An approve without the row's seen instant, released by the real gate."""
    released, _, sent = _gate_released(bridge, lambda _: Decision(approved=True), FORGED)
    assert released[SEEN_AT_KEY] is False
    session = _Requesting()
    said = _call(session, _merged_dropping_nulls(sent, released))
    assert session.asked == []
    assert launchrequest.UNSEEN in said


def test_the_single_approve_still_carries_its_seen_instant(bridge: Bridge) -> None:
    released, _, _ = _gate_released(bridge, lambda _: Decision(approved=True, seen_at=42.5), FORGED)
    assert released[SEEN_AT_KEY] == 42.5
