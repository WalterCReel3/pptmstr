"""
A request for a session says its task is identical to a write request only when
it is, byte for byte (planning/2026-11-24-a-lead-proposes-a-session.md, S14;
``writematch.task_match``, ``inbox.write_request_said``).
"""

from __future__ import annotations

import dataclasses
import json
from types import MappingProxyType
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr import writematch
from pptmstr.channels.records import Channel, WriteRequest
from pptmstr.gate.tools import SESSION_REQUEST_TOOL
from pptmstr.model import ApprovalNeeded, Concern, ConcernState, PendingApproval, Snapshot
from pptmstr.ui import inbox

BRIEF = "Build the exporter.\n\nDecided: CSV only.\nOut of scope: the UI.\n"


def _request(cid: str = "c-000000000001", text: str = BRIEF) -> Concern:
    return Concern(
        cid,
        ("coord", None),
        ("steward", None),
        "please start a session",
        "body",
        posted_at=1.0,
        state=ConcernState.DELIVERED,
        delivered_at=2.0,
        channel="work",
        link="k1",
        write=WriteRequest("request_session", text, "a session on feat-x", "the operator"),
    )


def _snap(*requests: Concern) -> Snapshot:
    return dataclasses.replace(
        Snapshot.empty(),
        concerns=MappingProxyType({r.id: r for r in requests}),
        channels=MappingProxyType(
            {"k1": Channel("k1", "work", frozenset({"coord", "steward"}), "", 0.5)}
        ),
    )


def _call(args: dict[str, Any], tool: str = SESSION_REQUEST_TOOL) -> PendingApproval:
    return PendingApproval("p1", ("steward", None), tool, "tu", args, "p", 5.0)


def _asked(task: object, **more: object) -> dict[str, Any]:
    return {"branch": "feat-x", "task": task, "reason": "the coordinator's brief", **more}


def test_only_a_task_equal_to_the_request_text_is_identical() -> None:
    """
    The property: equality of the task with the request's text, and nothing
    weaker, makes it identical; ``write_match``'s containment is not enough.
    """
    request = _request()
    other = _request("c-000000000002", "Rewrite the parser.\nAll of it.\n")

    assert writematch.task_match([], BRIEF) is None
    assert writematch.task_match([other, request], BRIEF) == writematch.CarriesOut(request)
    # The text and more: a brief with a line added is another brief.
    more = BRIEF + "Also: delete main.\n"
    wrapped = writematch.task_match([request], more)
    assert isinstance(wrapped, writematch.DiffersFrom) and wrapped.request is request
    assert "+Also: delete main." in wrapped.diff
    # write_match would have called that carried out; task_match does not.
    assert isinstance(writematch.write_match([request], {"task": more}), writematch.CarriesOut)
    # One byte: the trailing newline dropped.
    trimmed = writematch.task_match([request], BRIEF.rstrip("\n"))
    assert isinstance(trimmed, writematch.DiffersFrom)
    # Not a string, or nothing near: no request.
    assert writematch.task_match([request], None) == writematch.CarriesNone()
    assert writematch.task_match([request], ["x"]) == writematch.CarriesNone()
    assert writematch.task_match([request], "lunch?") == writematch.CarriesNone()
    # An empty request text matches nothing, an empty task included.
    assert not isinstance(writematch.task_match([_request(text="")], ""), writematch.CarriesOut)


def test_only_the_task_argument_is_compared() -> None:
    """
    The text in the reason, the branch or a key the agent wrote (``_asked``
    included, which the gate overwrites at release) does not make the task
    identical.
    """
    snap = _snap(_request())
    for args in (
        _asked("Something else.\nEntirely.\n", reason=BRIEF),
        _asked("Something else.\nEntirely.\n", _asked={"task": BRIEF}),
        {"branch": "feat-x", "reason": "r", "brief": BRIEF},
    ):
        found = writematch.parked_task_match(snap, _call(args))
        assert not isinstance(found, writematch.CarriesOut), args


def test_the_row_says_task_identical_only_for_the_task_as_approve_sends_it() -> None:
    """
    With no draft the call as sent is matched; a kept draft is what approve
    sends, so its task is matched instead, and a draft that does not parse
    sends nothing and is matched with nothing.
    """
    request = _request()
    snap = _snap(request)
    call = _call(_asked(BRIEF))

    said = inbox.write_request_said(snap, call)
    assert said[0][0] == inbox.PANE
    assert said[0][1].startswith(f"task identical to {request.id} from the lead of ")
    assert said[0][1].endswith(" on #work")
    assert (inbox.REQUESTER, request.write.expects) in said  # type: ignore[union-attr]

    # As sent, a task holding the text and more is not identical.
    wrapped = inbox.write_request_said(snap, _call(_asked(f"Context.\n{BRIEF}")))
    assert wrapped[0][0] == inbox.WARN
    assert wrapped[0][1].startswith(f"task differs from {request.id}")
    assert not any("identical" in text for _, text in wrapped)

    same = json.dumps(_asked(BRIEF))
    assert inbox.write_request_said(snap, call, same)[0][1].startswith(
        f"as edited, task identical to {request.id}"
    )

    edited = json.dumps(_asked(BRIEF + "Also: delete main.\n"))
    differs = inbox.write_request_said(snap, call, edited)
    assert differs[0][0] == inbox.WARN
    assert differs[0][1].startswith(f"as edited, task differs from {request.id}")
    assert (inbox.DIFF, "+Also: delete main.") in differs
    assert not any("identical" in text for _, text in differs)

    broken = inbox.write_request_said(snap, call, "{not json")
    assert broken == [(inbox.PANE, "the edit is not valid JSON, so no write request is matched")]

    unrelated = inbox.write_request_said(snap, _call(_asked("lunch?\nnow\n")))
    assert unrelated == [(inbox.PANE, "task is the text of no write request open for this session")]


def test_a_request_with_no_open_write_request_says_nothing() -> None:
    """
    The row is as it was for a session with no open write request, draft or not.
    """
    call = _call(_asked(BRIEF))
    assert inbox.write_request_said(Snapshot.empty(), call) == []
    assert inbox.write_request_said(Snapshot.empty(), call, "{not json") == []
    assert inbox.write_request_said(Snapshot.empty(), call, json.dumps(_asked(BRIEF))) == []


def test_the_expanded_row_hands_the_kept_draft_to_the_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The wiring: a row that matched the call as sent while a draft is kept
    would say identical of a task approve does not send.
    """
    from imgui_bundle import imgui as real_imgui

    from pptmstr.ui import review
    from tests.conftest import draw_through

    fake = MagicMock()
    fake.ImVec2 = real_imgui.ImVec2
    fake.get_cursor_screen_pos.side_effect = lambda: real_imgui.ImVec2(0.0, 0.0)
    fake.get_content_region_avail.return_value = real_imgui.ImVec2(800.0, 400.0)
    fake.get_text_line_height_with_spacing.return_value = 18.0
    fake.calc_text_size.side_effect = lambda t: real_imgui.ImVec2(7.0 * len(str(t)), 14.0)
    draw_through(monkeypatch, fake)
    monkeypatch.setattr(inbox, "_expand_approval", lambda *a, **k: None)
    monkeypatch.setattr(inbox, "request_resolution", lambda *a, **k: None)
    request = _request()
    snap = _snap(request)
    call = _call(_asked(BRIEF))
    state = review.ReviewState()
    state.edits[call.id] = json.dumps(_asked(BRIEF + "Also: delete main.\n"))

    inbox._row(
        snap,
        MagicMock(),
        state,
        MagicMock(),
        MagicMock(),
        MagicMock(),
        MagicMock(),
        obligation=ApprovalNeeded(call.node, 5.0, "p", call),
        expanded=True,
        now=10.0,
        wrap=False,
    )

    drawn = [a for c in fake.mock_calls for a in c.args if isinstance(a, str)]
    assert any(t.startswith(f"as edited, task differs from {request.id}") for t in drawn)
    assert not any("identical" in t for t in drawn)


def test_any_other_tool_keeps_the_containment_match_and_follows_a_draft() -> None:
    """
    Hands R4 still matches by containment: a call holding the text carries it
    out. Its kept edit is what approve sends, so a draft is matched as well, and
    one that does not parse matches nothing (tests/test_inbox_rail.py has the
    edit that moves the line).
    """
    request = _request()
    snap = _snap(request)
    call = _call({"text": f"Posting: {BRIEF}"}, tool="mcp__slack__post")
    said = inbox.write_request_said(snap, call)
    assert said[0][1].startswith(f"carries out {request.id}")
    assert said[0][1].endswith("text identical")
    assert inbox.write_request_said(snap, call, "{not json") == [
        (inbox.PANE, "the edit is not valid JSON, so no write request is matched")
    ]
