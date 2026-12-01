"""
The write request a parked call carries out.

planning/2026-11-20-a-lead-that-writes-outward.md, R4. pptmstr's comparison of two
texts it holds -- a request's and the call's arguments -- and nothing the lead that
makes the call says about which request it serves.

Pure: no SDK, no UI, no clock, no IO. It lives outside ``gate`` because no module
of the gate reads a write request's text (tests/test_peer_tools.py pins that), and
outside the panes so that they draw the result rather than read the call's
arguments themselves.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .model import Concern, ConcernState, NodeId, PendingApproval, Snapshot


@dataclass(frozen=True, slots=True)
class CarriesOut:
    """
    The request's text appears byte for byte in one of the call's string arguments.
    """

    request: Concern


@dataclass(frozen=True, slots=True)
class DiffersFrom:
    """
    No request's text appears in the call, and this one's is the nearest: the call
    is drawn as differing from it, with ``diff`` (the request's text first).
    """

    request: Concern
    diff: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CarriesNone:
    """
    Write requests are open for the session, and the call carries out none of them.
    """


WriteMatch = CarriesOut | DiffersFrom | CarriesNone

# How near a text must be to a request's to be drawn as differing from it rather
# than as carrying out none: ``difflib``'s ratio, 0 to 1. A guess at "the same post,
# edited" and stated as one; it never makes a call read as carrying a request out.
NEAR_RATIO = 0.5
# The most lines of a diff a row draws; the rest is counted.
MAX_DIFF_LINES = 40


def open_write_requests(snap: Snapshot, session_id: str) -> tuple[Concern, ...]:
    """
    The write requests open for ``session_id``'s lead, oldest first: a peer
    message to it carrying one, over a live link, not withdrawn, not superseded,
    and not yet answered by its session.
    """
    lead: NodeId = (session_id, None)
    superseded = snap.superseded()
    return tuple(
        sorted(
            (
                c
                for c in snap.concerns.values()
                if c.write is not None
                and c.recipient == lead
                and c.state is not ConcernState.WITHDRAWN
                and c.id not in superseded
                and c.link is not None
                and (on := snap.channels.get(c.link)) is not None
                and on.live
                and not snap.is_answered(c)
            ),
            key=lambda c: (c.posted_at, c.id),
        )
    )


def _strings(value: object) -> list[str]:
    """
    Every string ``value`` holds, at any depth of mappings and sequences.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, list | tuple):
        return [s for item in value for s in _strings(item)]
    return []


def write_match(requests: Sequence[Concern], raw_args: Mapping[str, Any]) -> WriteMatch | None:
    """
    Which of ``requests`` a parked call with ``raw_args`` carries out, or None
    when no request is open and the row says nothing.

    **A call carries a request out only when the request's text appears byte for
    byte in one of the call's string arguments** -- a command line included -- and
    never on anything else: no target, no approver, no word of the lead that
    made the call. A text that is near and not the same is ``DiffersFrom`` the
    nearest, with the diff, so the operator sees exactly what changed; a file the
    call posts from is a path and not the text, and matches nothing.
    """
    if not requests:
        return None
    values = _strings(raw_args)
    for request in requests:
        assert request.write is not None
        if request.write.text and any(request.write.text in v for v in values):
            return CarriesOut(request)
    return _nearest(requests, values)


def task_match(requests: Sequence[Concern], task: object) -> WriteMatch | None:
    """
    Which of ``requests`` a ``request_session`` call whose ``task`` argument is
    ``task`` carries out, or None when no request is open
    (planning/2026-11-24-a-lead-proposes-a-session.md, S14).

    **Stricter than ``write_match``: the task must equal the request's text,
    whole and byte for byte.** The task is the new session's entire brief, so a
    task that holds the request's text and more is a different brief, and is
    ``DiffersFrom`` it with the diff. Only ``task`` is compared -- not the branch,
    the reason or a key the agent added -- and nothing about who made the call.
    The task is compared as given, before the handler strips its ends, so this
    says what the argument is and not what the brief becomes.
    """
    if not requests:
        return None
    if not isinstance(task, str):
        return CarriesNone()
    for request in requests:
        assert request.write is not None
        if request.write.text and request.write.text == task:
            return CarriesOut(request)
    return _nearest(requests, [task])


def _nearest(requests: Sequence[Concern], values: Sequence[str]) -> WriteMatch:
    """
    The request whose text is nearest one of ``values``, with the diff, or
    ``CarriesNone`` when none is within ``NEAR_RATIO``.
    """
    best: tuple[float, Concern, str] | None = None
    for request in requests:
        assert request.write is not None
        for v in values:
            ratio = difflib.SequenceMatcher(None, request.write.text, v).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, request, v)
    if best is None or best[0] < NEAR_RATIO:
        return CarriesNone()
    _, request, value = best
    assert request.write is not None
    diff = list(
        difflib.unified_diff(
            request.write.text.splitlines(),
            value.splitlines(),
            "the request",
            "this call",
            lineterm="",
            n=1,
        )
    )
    if len(diff) > MAX_DIFF_LINES:
        diff = [*diff[:MAX_DIFF_LINES], f"... {len(diff) - MAX_DIFF_LINES} more line(s)"]
    return DiffersFrom(request, tuple(diff))


def parked_match(snap: Snapshot, pending: PendingApproval) -> WriteMatch | None:
    """
    ``write_match`` of the requests open for ``pending``'s session against the
    call as it was sent: the route by which a pane learns what a parked call
    carries out without reading ``raw_args`` itself (tests/test_drawable.py).
    """
    return write_match(open_write_requests(snap, pending.node[0]), pending.raw_args)


def parked_task_match(
    snap: Snapshot, pending: PendingApproval, edited: Mapping[str, Any] | None = None
) -> WriteMatch | None:
    """
    ``task_match`` of the requests open for ``pending``'s session against the
    ``task`` the approve would release: the operator's ``edited`` arguments when
    a draft is kept, since approve sends those, and otherwise the call as sent.
    """
    args = pending.raw_args if edited is None else edited
    return task_match(open_write_requests(snap, pending.node[0]), args.get("task"))
