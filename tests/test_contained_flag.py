"""
"Contained" means the ``--settings`` string enables a sandbox the CLI refuses to
run without, not that the string has something in it.

``enabled`` alone is not that: without ``failIfUnavailable`` a host missing the
sandbox's dependencies runs the process unsandboxed after a stderr warning, so
settings that enable a sandbox but do not require it are not contained.

The same string can carry settings that have nothing to do with a sandbox, such
as ``disableAllHooks`` or ``autoMemoryDirectory``. A session started with only
those must not be reported as contained on its card, in its briefing or in
``read_links``, and its guard must not admit a rung that requires containment.
The driver and the session-details modal ask one function, and these tests
check that they give the same answer.
"""

from __future__ import annotations

import json

import pytest

from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession, UncontainedAutonomy
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy, requires_containment
from pptmstr.gate.sandbox import containment_settings
from pptmstr.ui import session_details


def _with(**extra: object) -> str:
    """``containment_settings()`` with further top-level keys beside its sandbox."""
    return json.dumps({**json.loads(containment_settings()), **extra})


CONTAINED = {
    "containment_settings": containment_settings(),
    "with_disable_all_hooks": _with(disableAllHooks=True),
    "with_auto_memory_directory": _with(autoMemoryDirectory="/m"),
    "minimal_required": '{"sandbox": {"enabled": true, "failIfUnavailable": true}}',
}

NOT_CONTAINED = {
    "none": None,
    "empty": "",
    "blank": " \n\t",
    "garbage": "not json {",
    "truncated": containment_settings()[:-1],
    "empty_object": "{}",
    "disable_all_hooks": '{"disableAllHooks": true}',
    "auto_memory_directory": '{"autoMemoryDirectory": "/m"}',
    "sandbox_without_enabled": '{"sandbox": {}}',
    "sandbox_disabled": '{"sandbox": {"enabled": false}}',
    "enabled_not_a_bool": '{"sandbox": {"enabled": "true"}}',
    "enabled_one": '{"sandbox": {"enabled": 1}}',
    "enabled_without_fail_if_unavailable": '{"sandbox": {"enabled": true}}',
    "fail_if_unavailable_false": '{"sandbox": {"enabled": true, "failIfUnavailable": false}}',
    "fail_if_unavailable_not_a_bool": (
        '{"sandbox": {"enabled": true, "failIfUnavailable": "true"}}'
    ),
    "fail_if_unavailable_without_enabled": '{"sandbox": {"failIfUnavailable": true}}',
    "sandbox_not_an_object": '{"sandbox": true}',
    "top_level_list": '[{"sandbox": {"enabled": true}}]',
    "top_level_string": '"sandbox"',
    "null": "null",
}


@pytest.mark.parametrize("settings", list(CONTAINED.values()), ids=list(CONTAINED))
def test_settings_that_enable_a_sandbox_are_contained(settings: str) -> None:
    assert sandbox.is_contained(settings) is True


@pytest.mark.parametrize("settings", list(NOT_CONTAINED.values()), ids=list(NOT_CONTAINED))
def test_settings_that_do_not_enable_a_sandbox_are_not(settings: str | None) -> None:
    assert sandbox.is_contained(settings) is False


def _containment_with(key: str, value: object = ...) -> str:
    """
    ``containment_settings()`` with its sandbox's ``key`` removed, or set to ``value``.
    """
    settings = json.loads(containment_settings())
    if value is ...:
        del settings["sandbox"][key]
    else:
        settings["sandbox"][key] = value
    return json.dumps(settings)


def test_containment_settings_writes_what_contained_requires() -> None:
    block = json.loads(containment_settings())["sandbox"]
    assert block["enabled"] is True
    assert block["failIfUnavailable"] is True
    assert sandbox.is_contained(containment_settings()) is True


@pytest.mark.parametrize(
    "settings",
    [
        _containment_with("failIfUnavailable"),
        _containment_with("failIfUnavailable", False),
        _containment_with("enabled"),
        _containment_with("enabled", False),
    ],
    ids=["no_fail_if_unavailable", "fail_if_unavailable_false", "no_enabled", "enabled_false"],
)
def test_the_real_settings_less_either_key_are_not_contained(settings: str) -> None:
    assert sandbox.is_contained(settings) is False


ALL = {**CONTAINED, **NOT_CONTAINED}


@pytest.mark.parametrize("settings", list(ALL.values()), ids=list(ALL))
def test_the_driver_and_the_modal_give_one_answer(settings: str | None) -> None:
    session = AgentSession(Bridge(), "t", containment=settings)
    expected = sandbox.is_contained(settings)
    assert session.contained is expected
    assert session_details.is_contained(settings) is expected


@pytest.mark.parametrize("settings", list(NOT_CONTAINED.values()), ids=list(NOT_CONTAINED))
def test_a_rung_that_requires_containment_is_refused_without_a_sandbox(
    settings: str | None,
) -> None:
    needing = [rung for rung in Policy if requires_containment(rung)]
    assert needing
    for rung in needing:
        session = AgentSession(Bridge(), "t", containment=settings)
        with pytest.raises(UncontainedAutonomy):
            session.set_policy(rung)
