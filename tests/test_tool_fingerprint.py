"""
A resumed session is told when pptmstr's tools changed under it, and is given
their current text in the notice (planning/2026-11-29-a-session-never-fails-silently.md, A6).

CLI 2.1.300 replays the tool definitions a conversation recorded at its first load,
and a ToolSearch reload does not refresh them (measured with
scripts/verify_tool_replay_on_resume.py).
So the notice cannot point the model at ToolSearch: it carries the current
description and input schema of each changed tool itself.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest

from pptmstr import bus, commandbus, fleetsync, sessionfile
from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession, ToolsUnrecorded, recorded_tools, tools_change_notice
from pptmstr.gate.policy import Policy
from pptmstr.model import LaunchSpec
from pptmstr.replies import Tool
from pptmstr.waketext import PPTMSTR_SAYS
from tests.test_driver_resume import RESUMED, _drive_recording

ALL: tuple[Tool[Any], ...] = (*bus.TOOLS, *commandbus.TOOLS)


def _current() -> dict[str, str]:
    return bus.tools_fingerprint(commandbus.TOOLS)


def _with(index: int, **changed: Any) -> tuple[Tool[Any], ...]:
    tools = list(bus.TOOLS)
    tools[index] = dataclasses.replace(tools[index], **changed)
    return tuple(tools)


# -- 1. the fingerprint ------------------------------------------------------------


def test_the_fingerprint_is_stable_and_names_every_tool_pptmstr_defines() -> None:
    assert bus.tools_fingerprint() == bus.tools_fingerprint()
    assert _current() == _current()
    assert list(bus.tools_fingerprint()) == [spec.name for spec in bus.TOOLS]
    assert list(_current()) == [spec.name for spec in ALL]
    assert all(len(digest) == 64 for digest in _current().values())


@pytest.mark.parametrize(
    "change",
    [
        {"name": "renamed_tool"},
        {"description": "something else"},
        {"schema": {"type": "object", "properties": {}}},
    ],
    ids=["name", "description", "schema"],
)
def test_the_fingerprint_is_read_off_tools_and_moves_with_any_part_of_a_tool(
    change: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pinned against ``bus.TOOLS`` as it is at call time, not a copy taken at import."""
    before = bus.tools_fingerprint()
    first = bus.TOOLS[0].name
    monkeypatch.setattr(bus, "TOOLS", _with(0, **change))
    after = bus.tools_fingerprint()
    # Only the tool that moved has another digest, or another name.
    rest = {n: d for n, d in before.items() if n != first}
    assert {n: d for n, d in after.items() if n != bus.TOOLS[0].name} == rest
    if "name" in change:
        assert first not in after and "renamed_tool" in after
    else:
        assert after[first] != before[first]


def test_a_schemas_key_order_is_not_a_change(monkeypatch: pytest.MonkeyPatch) -> None:
    before = bus.tools_fingerprint()
    spec = bus.TOOLS[0]
    reordered = dict(reversed(list(spec.schema.items())))
    monkeypatch.setattr(bus, "TOOLS", _with(0, schema=reordered))
    assert bus.tools_fingerprint() == before


# -- 2. a resume whose fingerprint differs is told, an unchanged one is not -----------


def test_an_unchanged_resume_opens_exactly_as_it_did(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tools_change_notice(_current(), ALL, _current()) is None
    assert tools_change_notice(None, ALL, _current()) is None
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED, tools_recorded=_current())
    assert _drive_recording(session, monkeypatch).queries == ["carry on"]


def test_a_resume_whose_fingerprint_differs_opens_with_a_notice_naming_what_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = {**_current(), "request_session": "0" * 64, "gone_tool": "1" * 64}
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED, tools_recorded=recorded)
    client = _drive_recording(session, monkeypatch)

    assert len(client.queries) == 2
    notice, opening = client.queries
    assert opening == "carry on"
    assert isinstance(notice, str) and notice.startswith(PPTMSTR_SAYS + "\n")
    assert "`mcp__pptmstr__request_session` changed" in notice
    assert "`mcp__pptmstr__gone_tool` was removed" in notice
    # Only those: an unchanged tool is not named.
    assert "mcp__pptmstr__read_inbox" not in notice
    # It must not send the model to ToolSearch for a refresh that does not happen.
    assert "does not refresh" in notice


def test_a_resume_told_of_both_a_mode_change_and_a_tool_change_gets_one_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.driver import LastRan

    recorded = {**_current(), "read_inbox": "0" * 64}
    session = AgentSession(
        Bridge(),
        task="carry on",
        resume=RESUMED,
        policy=Policy.PERMISSIVE,
        last_ran=LastRan(Policy.STRICT, False),
        tools_recorded=recorded,
    )
    notice, opening = _drive_recording(session, monkeypatch).queries
    assert opening == "carry on"
    assert isinstance(notice, str)
    assert notice.count(PPTMSTR_SAYS) == 1
    assert "different gate" in notice and "`mcp__pptmstr__read_inbox` changed" in notice


# -- 3. a file with no fingerprint is told once ---------------------------------------


def test_a_file_with_no_fingerprint_is_told_the_names_and_not_the_whole_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AgentSession(
        Bridge(), task="carry on", resume=RESUMED, tools_recorded=ToolsUnrecorded()
    )
    notice, opening = _drive_recording(session, monkeypatch).queries
    assert opening == "carry on"
    assert isinstance(notice, str)
    assert notice.startswith(PPTMSTR_SAYS + "\n")
    for spec in bus.TOOLS:
        assert f"`{bus.qualified(spec.name)}`" in notice
    # Names only: no tool's description is carried.
    request = next(spec for spec in bus.TOOLS if spec.name == "request_session")
    assert request.description not in notice
    assert len(notice) < 4000


def test_the_fingerprint_is_recorded_at_every_started_run_so_the_notice_comes_once() -> None:
    spec = LaunchSpec(task="t", model="m", resume=RESUMED)
    change = fleetsync.launched(spec, RESUMED, Policy.STRICT, False, 1.0)
    assert change.keys["tools"] == _current()

    written = sessionfile.update(RESUMED, change.keys)
    assert isinstance(written, sessionfile.Written), written
    read = sessionfile.read(RESUMED)
    assert isinstance(read, sessionfile.SessionFile)
    assert read.tools == _current()
    assert recorded_tools(read) == _current()
    assert tools_change_notice(recorded_tools(read), ALL, _current()) is None


def test_what_the_file_says_of_its_tools_is_read_three_ways() -> None:
    assert recorded_tools(None) is None
    older = sessionfile.SessionFile(session_id=RESUMED)
    assert older.tools is None
    assert recorded_tools(older) == ToolsUnrecorded()
    # A value that is not a map of name to digest claims nothing it can be compared on.
    bad: object
    for bad in ([], {"a": 1}, "x", {"a": ["b"]}):
        found = sessionfile.decode({"tools": bad}, session_id=RESUMED)
        assert isinstance(found, sessionfile.SessionFile)
        assert found.tools is None


def test_the_launch_reads_the_recorded_tools_from_the_sessions_own_file() -> None:
    """What ``app._launch`` hands the session: the file as ``app._recorded`` reads it."""
    import asyncio
    from types import SimpleNamespace

    from pptmstr import app

    def told(fake: bool = False) -> object:
        state = SimpleNamespace(fake=fake)
        spec = LaunchSpec(task="t", model="m", resume=RESUMED)
        return recorded_tools(asyncio.run(app._recorded(state, spec)))  # type: ignore[arg-type]

    assert told() is None  # no file: nothing pptmstr served was loaded
    sessionfile.update(RESUMED, {"task": "t"})
    assert told() == ToolsUnrecorded()
    sessionfile.update(RESUMED, {"tools": _current()})
    assert told() == _current()
    assert told(fake=True) is None


# -- 4. the notice carries the current text ------------------------------------------


def test_the_notice_carries_the_current_description_and_schema_of_a_changed_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = _current()
    index = next(i for i, spec in enumerate(bus.TOOLS) if spec.name == "request_session")
    marker = "MARKER-the-current-text-of-request-session."
    old = bus.TOOLS[index]
    monkeypatch.setattr(bus, "TOOLS", _with(index, description=old.description + " " + marker))

    session = AgentSession(Bridge(), task="carry on", resume=RESUMED, tools_recorded=recorded)
    notice, _ = _drive_recording(session, monkeypatch).queries
    assert isinstance(notice, str)

    assert marker in notice
    assert json.dumps(old.schema, sort_keys=True) in notice
    assert "out of date" in notice


# -- 5. a restart compares the tools as a resume does --------------------------------
#
# A restart resumes the same session id (``launcher.restart_spec``), so the run it
# starts writes the current fingerprint to the file (``fleetsync.launched``) just
# as a resume does. A restart of a session whose file is stale -- one restarted
# while queued or still connecting, before its own resume notice was handed over --
# must tell the change, or the write uses the notice up untold.


def _restart(tools_recorded: object) -> AgentSession:
    from pptmstr.gate.policy import requires_containment
    from pptmstr.model import Restart

    assert not requires_containment(Policy.STRICT)
    return AgentSession(
        Bridge(),
        task="the session's original task",
        resume=RESUMED,
        policy=Policy.STRICT,
        message=Restart(was=Policy.PERMISSIVE, was_contained=False),
        tools_recorded=tools_recorded,  # type: ignore[arg-type]
    )


def test_a_restart_of_a_session_whose_tools_changed_carries_the_tools_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.driver import restart_notice

    recorded = {**_current(), "request_session": "0" * 64}
    session = _restart(recorded)
    (sent,) = _drive_recording(session, monkeypatch).queries

    # One turn: the restart's own notice with the tools' lines inside it, ahead
    # of the instruction it closes with (tests/test_restart_opening.py).
    assert isinstance(sent, str) and sent.count(PPTMSTR_SAYS) == 1
    tools = tools_change_notice(recorded, bus.served(False, commandbus.TOOLS, False), _current())
    told = restart_notice(session.message, Policy.STRICT, False, tools=tools)  # type: ignore[arg-type]
    assert sent == told
    assert sent.count("`mcp__pptmstr__request_session` changed") == 1
    assert "does not refresh" in sent
    assert "the session's original task" not in sent


def test_a_restart_of_an_older_build_session_carries_the_names_only_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (sent,) = _drive_recording(_restart(ToolsUnrecorded()), monkeypatch).queries
    assert isinstance(sent, str)
    assert sent.count(PPTMSTR_SAYS) == 1
    assert "recorded nothing of the tools it served" in sent


def test_a_restart_whose_tools_are_unchanged_opens_exactly_as_it_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.driver import restart_notice

    for recorded in (_current(), None):
        session = _restart(recorded)
        sent = _drive_recording(session, monkeypatch).queries
        assert sent == [restart_notice(session.message, Policy.STRICT, False)]  # type: ignore[arg-type]
