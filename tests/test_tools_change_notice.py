"""
A resumed session is told which parameters of a changed tool moved, and is sent
the text of those alone (``driver.tools_change_notice``).

The must-not-break: a resumed session is never told its old tool definitions are
current when they changed, and an old session file still loads. So a change the
recorded shape does not account for -- the description aside, anything outside
the parameters -- sends the tool whole, and a file with digests only is sent
every changed tool whole, as before.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from pptmstr import bus, commandbus, fleetsync, sessionfile
from pptmstr.driver import RecordedTools, ToolsUnrecorded, recorded_tools, tools_change_notice
from pptmstr.gate.policy import Policy
from pptmstr.model import LaunchSpec
from pptmstr.replies import Tool

SID = "0b9c6a52-5c1e-4d7b-9f0e-2f3f6f1f7a10"


async def _handler(*_: Any) -> str:
    return ""


def _tool(
    properties: dict[str, Any],
    required: tuple[str, ...] = (),
    description: str = "does the thing",
    **schema: Any,
) -> Tool[Any]:
    return Tool(
        "demo",
        description,
        {"type": "object", "properties": properties, "required": list(required), **schema},
        _handler,
    )


BEFORE = _tool(
    {
        "keep": {"type": "string", "description": "unchanged"},
        "retype": {"type": "string"},
        "drop": {"type": "string"},
        "later": {"type": "string"},
    },
    required=("keep", "later"),
)


def _recorded(spec: Tool[Any], shapes: bool = True) -> RecordedTools:
    return RecordedTools(
        {spec.name: bus.tool_digest(spec)}, {spec.name: bus.tool_shape(spec)} if shapes else None
    )


def _notice(now: Tool[Any], recorded: Any) -> str:
    said = tools_change_notice(recorded, [now], {now.name: bus.tool_digest(now)})
    assert said is not None
    return said


def _changed(**over: Any) -> Tool[Any]:
    """``BEFORE`` with its properties, required list or description replaced."""
    properties = dict(over.pop("properties", BEFORE.schema["properties"]))
    return _tool(
        properties,
        over.pop("required", tuple(BEFORE.schema["required"])),
        over.pop("description", BEFORE.description),
        **over,
    )


# -- the shape ---------------------------------------------------------------------


def test_a_shape_names_the_parameters_and_digests_each_and_moves_with_each_part() -> None:
    shape = bus.tool_shape(BEFORE)
    assert sorted(shape["parameters"]) == ["drop", "keep", "later", "retype"]
    assert shape["required"] == ["keep", "later"]
    assert bus.tool_shape(BEFORE) == shape
    other = bus.tool_shape(_changed(description="else"))
    assert other["description"] != shape["description"]
    assert other["parameters"] == shape["parameters"] and other["other"] == shape["other"]
    assert bus.tool_shape(_changed(additionalProperties=False))["other"] != shape["other"]


def test_every_tool_pptmstr_defines_has_a_shape_beside_its_digest() -> None:
    shapes = bus.tools_shapes(commandbus.TOOLS)
    assert shapes.keys() == bus.tools_fingerprint(commandbus.TOOLS).keys()
    assert json.loads(json.dumps(shapes)) == shapes


# -- the notice names what moved ----------------------------------------------------


def test_the_notice_names_added_removed_changed_and_required_parameters() -> None:
    props = dict(BEFORE.schema["properties"])
    props.pop("drop")
    props["retype"] = {"type": "integer"}
    props["fresh"] = {"type": "boolean", "description": "FRESH-TEXT"}
    now = _changed(properties=props, required=("keep", "fresh"))

    said = _notice(now, _recorded(BEFORE))

    assert "`mcp__pptmstr__demo` changed." in said
    assert "Parameters added" in said and "`fresh`" in said and "FRESH-TEXT" in said
    assert "Parameters changed" in said and json.dumps({"type": "integer"}) in said
    assert "Parameters removed: `drop`." in said
    assert "Now required: `fresh`." in said
    assert "No longer required: `later`." in said
    # What did not move is not sent: neither the parameter nor the description.
    assert "unchanged" not in said and "does the thing" not in said
    assert "input schema now is" not in said
    assert "out of date" in said


def test_a_changed_description_is_sent_and_the_parameters_are_not() -> None:
    said = _notice(_changed(description="now does another thing"), _recorded(BEFORE))
    assert "Its description now reads:" in said and "now does another thing" in said
    assert "Parameters" not in said
    assert "input schema now is" not in said


def test_a_change_outside_the_parameters_sends_the_tool_whole() -> None:
    said = _notice(_changed(additionalProperties=False), _recorded(BEFORE))
    assert "Its input schema now is:" in said and "additionalProperties" in said
    assert "Its description now reads:" in said


def test_a_changed_tool_with_no_recorded_shape_is_sent_whole_as_before() -> None:
    now = _changed(properties={"keep": {"type": "string"}}, required=())
    for recorded in (_recorded(BEFORE, shapes=False), {BEFORE.name: bus.tool_digest(BEFORE)}):
        said = _notice(now, recorded)
        assert "Its description now reads:" in said and "Its input schema now is:" in said


def test_a_tool_the_shapes_do_not_hold_is_sent_whole_and_the_rest_by_parameter() -> None:
    other = dataclasses.replace(_changed(), name="other")
    recorded = RecordedTools(
        {BEFORE.name: bus.tool_digest(BEFORE), "other": "0" * 64},
        {BEFORE.name: bus.tool_shape(BEFORE)},
    )
    now = _changed(properties={**BEFORE.schema["properties"], "fresh": {"type": "string"}})
    said = tools_change_notice(
        recorded, [now, other], {now.name: bus.tool_digest(now), "other": "x"}
    )
    assert said is not None
    assert "Parameters added" in said
    assert "`mcp__pptmstr__other` changed." in said and "Its input schema now is:" in said


def test_a_tool_that_did_not_change_is_not_named_whatever_was_recorded() -> None:
    assert tools_change_notice(_recorded(BEFORE), [BEFORE], {BEFORE.name: "x"}) is None


# -- the record ---------------------------------------------------------------------


def test_the_shapes_are_written_at_every_started_run_and_read_back(tmp_path: Path) -> None:
    spec = LaunchSpec(task="t", model="m", resume=SID)
    change = fleetsync.launched(spec, SID, Policy.STRICT, False, 1.0)
    assert change.keys["tool_shapes"] == bus.tools_shapes(commandbus.TOOLS)

    written = sessionfile.update(SID, change.keys, tmp_path)
    assert isinstance(written, sessionfile.Written), written
    read = sessionfile.read(SID, tmp_path)
    assert isinstance(read, sessionfile.SessionFile)
    assert read.tool_shapes == bus.tools_shapes(commandbus.TOOLS)
    told = recorded_tools(read)
    assert isinstance(told, RecordedTools) and told.shapes == read.tool_shapes
    assert told == bus.tools_fingerprint(commandbus.TOOLS)


def test_an_older_file_with_digests_only_still_loads_and_is_sent_whole(tmp_path: Path) -> None:
    older = sessionfile.decode({"tools": {BEFORE.name: "0" * 64}}, session_id=SID)
    assert isinstance(older, sessionfile.SessionFile)
    assert older.tool_shapes is None
    told = recorded_tools(older)
    assert isinstance(told, RecordedTools) and told.shapes is None
    said = _notice(BEFORE, told)
    assert "Its input schema now is:" in said

    nothing = recorded_tools(sessionfile.SessionFile(session_id=SID))
    assert nothing == ToolsUnrecorded()


def test_shapes_that_are_malformed_read_as_none_and_cost_no_other_key() -> None:
    good = bus.tool_shape(BEFORE)
    bad: list[object] = [
        [],
        {"demo": "x"},
        {"demo": {**good, "required": "keep"}},
        {"demo": {**good, "required": [1]}},
        {"demo": {**good, "parameters": {"a": 1}}},
        {"demo": {**good, "other": 3}},
        {"demo": {k: v for k, v in good.items() if k != "description"}},
        {"demo": good, "bad": {}},
    ]
    for value in bad:
        found = sessionfile.decode({"tool_shapes": value, "task": "t"}, session_id=SID)
        assert isinstance(found, sessionfile.SessionFile)
        assert found.tool_shapes is None, value
        assert found.task == "t"
    ok = sessionfile.decode({"tool_shapes": {"demo": good}}, session_id=SID)
    assert isinstance(ok, sessionfile.SessionFile) and ok.tool_shapes == {"demo": good}
