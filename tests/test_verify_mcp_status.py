"""
The containment verifier in scripts/verify_mcp_status.py reads an argv the SDK
lays out either as ``--flag value`` or ``--flag=value`` (claude-agent-sdk 0.2.190
changed to the second), so a plugin directory is reported in both.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_mcp_status.py"


@pytest.fixture(scope="module")
def verifier() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_mcp_status_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        del sys.modules[spec.name]
    return module


CONFIG = json.dumps({"mcpServers": {"probe": {}}})
EXPECTED = {"probe"}


def contained_argv(attached: bool) -> list[str]:
    if attached:
        return ["claude", f"--mcp-config={CONFIG}", "--strict-mcp-config"]
    return ["claude", "--mcp-config", CONFIG, "--strict-mcp-config"]


@pytest.mark.parametrize("attached", [False, True])
def test_a_contained_argv_has_no_problems(verifier: ModuleType, attached: bool) -> None:
    assert verifier.argv_problems(contained_argv(attached), EXPECTED) == []


@pytest.mark.parametrize("extra", [["--plugin-dir", "/x"], ["--plugin-dir=/x"]])
@pytest.mark.parametrize("attached", [False, True])
def test_a_plugin_dir_is_reported_in_either_form(
    verifier: ModuleType, attached: bool, extra: list[str]
) -> None:
    argv = contained_argv(attached) + extra
    assert verifier.argv_problems(argv, EXPECTED) == ["--plugin-dir present"]


def test_a_longer_flag_is_not_the_plugin_dir(verifier: ModuleType) -> None:
    argv = contained_argv(True) + ["--plugin-dir-x=/x"]
    assert verifier.argv_problems(argv, EXPECTED) == []


@pytest.mark.parametrize("attached", [False, True])
def test_a_wrong_or_repeated_mcp_config_is_reported(verifier: ModuleType, attached: bool) -> None:
    argv = contained_argv(attached)
    assert verifier.argv_problems(argv, {"other"}) == [
        "--mcp-config names ['probe'], expected ['other']"
    ]
    again = ([f"--mcp-config={CONFIG}"]) if attached else ["--mcp-config", CONFIG]
    assert verifier.argv_problems(argv + again, EXPECTED) == ["--mcp-config appears 2 times"]
    assert verifier.argv_problems(["claude", "--strict-mcp-config"], EXPECTED) == [
        "--mcp-config appears 0 times"
    ]


def test_a_missing_strict_flag_is_reported(verifier: ModuleType) -> None:
    argv = contained_argv(True)[:-1]
    assert verifier.argv_problems(argv, EXPECTED) == ["--strict-mcp-config absent"]


def test_the_argv_the_installed_sdk_builds_is_contained(verifier: ModuleType) -> None:
    servers = {"probe": {"type": "http", "url": "http://localhost:1"}}
    options = verifier.build_options("m", servers, None, {})
    assert verifier.check_contained(options, EXPECTED) == []
    options.plugins = [{"type": "local", "path": "/x"}]
    assert verifier.check_contained(options, EXPECTED) == ["--plugin-dir present"]
