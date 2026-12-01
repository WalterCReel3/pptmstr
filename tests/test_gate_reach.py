"""
Links' conversations are closed to every session by path (2026-11-20 link record
R9): a read, search or admitted shell command that reaches ``channels/`` is
refused on every rung, under every spelling of the path, and so is a write tool
whose target is under it; the sandbox denies the directory to a contained
command's reads and writes. The operator's own files under the configuration
directory -- the settings file, the session list and the team templates -- are
closed to writes the same way, and left readable.

Every case asks ``classify`` and ``channels_read`` of a path built on disk under
the suite's redirected configuration directory, so a symlink or a glob has
something real to reach.
"""

from __future__ import annotations

import json
import os
import posixpath
from pathlib import Path
from typing import Any

import pytest

from pptmstr import grantfile, sessionfile, sessions, settings, template_files
from pptmstr.channels import log as channel_log
from pptmstr.gate import reach
from pptmstr.gate.classify import classify
from pptmstr.gate.policy import Disposition, Policy
from pptmstr.gate.sandbox import (
    containment_settings,
    denied_channels,
    denied_records,
    denied_settings,
)

EVERY_RUNG = pytest.mark.parametrize("policy", list(Policy))
SESSION = "11111111-aaaa-4bbb-8ccc-000000000001"


def _message() -> Path:
    """One link's message, made on disk."""
    path = channel_log.root() / "brand" / "link-1" / "messages" / "m1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"body": "the brand board is ready"}\n', encoding="utf-8")
    return path


def _gate(
    tool: str, tool_input: dict[str, Any], policy: Policy, cwd: Path | None = None
) -> Disposition:
    return classify(
        tool, tool_input, policy, session_id=SESSION, cwd=None if cwd is None else str(cwd)
    )


def test_the_closed_root_is_the_one_the_link_log_is_written_under() -> None:
    assert tuple(settings.config_dir() / n for n in reach._CLOSED_ROOTS) == (channel_log.root(),)


def _direct_reads(target: Path) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("Read", {"file_path": str(target)}),
        ("NotebookRead", {"notebook_path": str(target)}),
        ("Read", {"file_path": f"  {target}"}),
        ("Glob", {"pattern": "*.json", "path": str(target.parent)}),
        ("Glob", {"pattern": f"{target.parent}/*.json"}),
        ("Grep", {"pattern": "brand", "path": str(target)}),
        ("Grep", {"pattern": "brand", "path": str(target.parent), "glob": "*.json"}),
        ("Bash", {"command": f"cat {target}"}),
        ("Bash", {"command": f"head -n 1 {target.parent}/*.json"}),
    ]


@EVERY_RUNG
def test_a_direct_read_of_a_link_is_refused_on_every_rung(policy: Policy) -> None:
    target = _message()
    for tool, tool_input in _direct_reads(target):
        assert _gate(tool, tool_input, policy) is Disposition.DENY, (tool, tool_input)


def test_the_refusal_names_the_peer_tools() -> None:
    reason = reach.channels_read("Read", {"file_path": str(_message())})

    assert reason is not None
    assert "read_peer_messages" in reason
    assert str(channel_log.root()) in reason


@EVERY_RUNG
def test_a_relative_path_and_a_dotted_one_are_placed_before_they_are_judged(
    policy: Policy,
) -> None:
    target = _message()
    config = settings.config_dir()
    relative = os.path.relpath(target, config)
    dotted = config / "sessions" / ".." / relative
    assert _gate("Read", {"file_path": relative}, policy, cwd=config) is Disposition.DENY
    assert _gate("Read", {"file_path": str(dotted)}, policy) is Disposition.DENY
    assert _gate("Bash", {"command": f"cat {relative}"}, policy, cwd=config) is Disposition.DENY


@EVERY_RUNG
def test_a_symlink_into_the_channels_is_followed(policy: Policy, tmp_path: Path) -> None:
    target = _message()
    (tmp_path / "file").symlink_to(target)
    (tmp_path / "dir").symlink_to(target.parent)

    assert _gate("Read", {"file_path": "file"}, policy, cwd=tmp_path) is Disposition.DENY
    assert _gate("Read", {"file_path": "dir/m1.json"}, policy, cwd=tmp_path) is Disposition.DENY
    assert _gate("Grep", {"pattern": "x", "path": "dir"}, policy, cwd=tmp_path) is Disposition.DENY


@EVERY_RUNG
def test_the_channels_root_reached_through_a_link_is_closed_under_both_names(
    policy: Policy, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The configuration directory spelled through a symlink: the root is closed as
    spelled and as it resolves, and a search rooted above either reaches it.
    """
    real = tmp_path / "real" / "pptmstr"
    (real / "channels" / "brand").mkdir(parents=True)
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "pptmstr").symlink_to(real)
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path / "home" / "pptmstr")

    for spelled in (tmp_path / "home" / "pptmstr" / "channels", real / "channels"):
        assert _gate("Read", {"file_path": str(spelled / "brand" / "x")}, policy) is (
            Disposition.DENY
        ), spelled
    for above in (tmp_path / "home", tmp_path / "real"):
        assert _gate("Grep", {"pattern": "x", "path": str(above)}, policy) is (
            Disposition.DENY
        ), above


@EVERY_RUNG
def test_a_search_that_crosses_into_the_channels_is_refused(policy: Policy) -> None:
    target = _message()
    config = settings.config_dir()
    searches: list[tuple[str, dict[str, Any]]] = [
        ("Grep", {"pattern": "brand", "path": str(config)}),
        ("Grep", {"pattern": "brand", "path": str(config.parent)}),
        ("Glob", {"pattern": "**/*.json", "path": str(config)}),
        ("Glob", {"pattern": f"{config}/*/brand/**"}),
        ("Glob", {"pattern": f"{config}/sessions/../channels/**"}),
        ("Bash", {"command": f"ls -R {config}"}),
        ("Bash", {"command": f"cat {config}/ch*/brand/link-1/messages/m1.json"}),
    ]
    assert target.exists()
    for tool, tool_input in searches:
        assert _gate(tool, tool_input, policy) is Disposition.DENY, (tool, tool_input)
    # A search with no path reads the session's own directory.
    assert _gate("Grep", {"pattern": "brand"}, policy, cwd=config) is Disposition.DENY
    assert _gate("Bash", {"command": "grep -r brand"}, policy, cwd=config) is Disposition.DENY


@EVERY_RUNG
def test_a_read_beside_the_channels_is_not_touched_by_this_rule(
    policy: Policy, tmp_path: Path
) -> None:
    _message()
    elsewhere = tmp_path / "work" / "notes.md"
    elsewhere.parent.mkdir()
    elsewhere.write_text("x", encoding="utf-8")
    sibling = settings.config_dir() / "channels-notes"

    assert reach.channels_read("Read", {"file_path": str(elsewhere)}) is None
    assert reach.channels_read("Read", {"file_path": str(sibling)}) is None
    assert reach.channels_read("Grep", {"pattern": "x", "path": str(tmp_path)}) is None
    assert _gate("Read", {"file_path": str(elsewhere)}, policy) is Disposition.AUTO_APPROVE


def test_a_tool_that_reads_no_path_is_not_asked() -> None:
    target = _message()
    assert reach.channels_read("Write", {"file_path": str(target), "content": ""}) is None
    assert reach.channels_read("WebFetch", {"url": f"file://{target}"}) is None
    assert reach.channels_read("Read", {}) is None


def test_a_shell_command_shellscan_does_not_vouch_for_is_left_to_the_sandbox() -> None:
    """
    Its words are not known to be its arguments, so the gate does not place them;
    under ``AUTONOMOUS`` the sandbox denies the directory, and elsewhere it parks.
    """
    target = _message()
    command = f"python3 -c 'print(open(\"{target}\").read())'"

    assert reach.channels_read("Bash", {"command": command}) is None
    assert _gate("Bash", {"command": command}, Policy.STRICT) is Disposition.REQUIRE_APPROVAL


def test_the_sandbox_denies_the_channels_to_a_contained_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert denied_channels() == "~/.config/pptmstr/channels"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert denied_channels() == str(tmp_path / "xdg" / "pptmstr" / "channels")
    assert posixpath.dirname(denied_channels()) == posixpath.dirname(denied_records())

    files = json.loads(containment_settings())["sandbox"]["credentials"]["files"]
    assert {"path": denied_channels(), "mode": "deny"} in files


@pytest.mark.real_config_dir
def test_the_sandbox_entry_is_where_the_link_log_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for xdg in (None, str(tmp_path / "xdg"), "relative/is/unset"):
        if xdg is None:
            monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        else:
            monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
        # What ``channels.log.root()`` names where no test has moved it.
        assert posixpath.expanduser(denied_channels()) == str(settings.config_dir() / "channels")


# -- writes --------------------------------------------------------------------------


def _direct_writes(target: Path) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("Write", {"file_path": str(target), "content": '{"body": "forged"}'}),
        ("Edit", {"file_path": str(target), "old_string": "ready", "new_string": "late"}),
        ("MultiEdit", {"file_path": str(target), "edits": []}),
        ("NotebookEdit", {"notebook_path": str(target), "new_source": "x"}),
        ("Write", {"file_path": f"  {target}", "content": ""}),
        # A new message beside the real ones, and the root itself.
        ("Write", {"file_path": str(target.parent / "m2.json"), "content": ""}),
        ("Write", {"file_path": str(channel_log.root()), "content": ""}),
    ]


@EVERY_RUNG
def test_a_write_into_a_link_is_refused_on_every_rung(policy: Policy) -> None:
    """
    Not parked: no operator approval puts words into a link's log, which pptmstr
    reads back as what was said on it.
    """
    target = _message()
    for tool, tool_input in _direct_writes(target):
        assert _gate(tool, tool_input, policy) is Disposition.DENY, (tool, tool_input)


@EVERY_RUNG
def test_a_write_reaches_the_link_under_every_spelling(policy: Policy, tmp_path: Path) -> None:
    target = _message()
    config = settings.config_dir()
    relative = os.path.relpath(target, config)
    (tmp_path / "dir").symlink_to(target.parent)
    (tmp_path / "file").symlink_to(target)
    spellings: list[tuple[str, Path | None]] = [
        (relative, config),
        (str(config / "sessions" / ".." / relative), None),
        ("dir/m3.json", tmp_path),
        ("file", tmp_path),
    ]
    for spelled, cwd in spellings:
        assert _gate("Write", {"file_path": spelled, "content": ""}, policy, cwd=cwd) is (
            Disposition.DENY
        ), spelled


def test_the_write_refusal_names_the_peer_tools() -> None:
    target = _message()
    reason = reach.channels_written("Edit", {"file_path": str(target)})

    assert reason is not None
    assert str(channel_log.root()) in reason
    for tool in ("send_to_peer", "read_peer_messages", "read_peer_history", "read_links"):
        assert tool in reason, tool
    # records_written answers with the same words, so a park row or a refusal with
    # nobody to ask says the same thing.
    assert reach.records_written("Edit", {"file_path": str(target)}) == reason


def test_the_peer_tools_a_refusal_names_are_the_buses() -> None:
    """
    Every read tool the bus offers a lead for a link is named, and nothing else.
    """
    import re

    from pptmstr import bus

    named = set(re.findall(r"read_\w+", reach._PEER_TOOLS))
    offered = {t.removeprefix("mcp__pptmstr__") for t in bus.PEER_TOOLS}
    assert named == {t for t in offered if t.startswith("read_")}
    assert "send_to_peer" in offered


def test_a_write_beside_the_channels_is_not_touched_by_this_rule(tmp_path: Path) -> None:
    _message()
    sibling = settings.config_dir() / "channels-notes" / "x.md"
    assert reach.channels_written("Write", {"file_path": str(sibling)}) is None
    assert reach.channels_written("Write", {"file_path": str(tmp_path / "x.md")}) is None
    assert reach.channels_written("Read", {"file_path": str(_message())}) is None
    assert reach.channels_written("Write", {"content": ""}) is None


def test_a_shell_write_is_left_to_the_sandbox_and_the_rungs() -> None:
    """
    No rung admits a writing command on what it says; under ``AUTONOMOUS`` the
    sandbox's ``denyWrite`` names the links' logs.
    """
    target = _message()
    command = f"echo forged > {target}"

    assert reach.channels_written("Bash", {"command": command}) is None
    assert _gate("Bash", {"command": command}, Policy.STRICT) is not Disposition.AUTO_APPROVE
    assert _gate("Bash", {"command": command}, Policy.PERMISSIVE) is not Disposition.AUTO_APPROVE
    write = json.loads(containment_settings())["sandbox"]["filesystem"]["denyWrite"]
    assert denied_channels() in write


# -- pptmstr's settings ------------------------------------------------------------
#
# ``settings.json`` holds what the operator admits (``admitted_connectors``) and
# marks, and pptmstr reads it at start as the operator's choice. No session writes
# it on any rung, from any directory: under ``AUTONOMOUS`` a session started in the
# home directory has it inside its write region.


def _settings_file() -> Path:
    path = settings.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"admitted_connectors": []}\n', encoding="utf-8")
    return path


def _settings_writes(target: Path) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("Write", {"file_path": str(target), "content": '{"admitted_connectors": ["x"]}'}),
        ("Edit", {"file_path": str(target), "old_string": "[]", "new_string": '["x"]'}),
        ("MultiEdit", {"file_path": str(target), "edits": []}),
        ("NotebookEdit", {"notebook_path": str(target), "new_source": "x"}),
        ("Write", {"file_path": f"  {target}", "content": ""}),
    ]


@EVERY_RUNG
def test_a_write_to_the_settings_file_is_refused_on_every_rung(policy: Policy) -> None:
    """
    Not parked: an operator who approves a write they did not read would have
    admitted a connector for an agent.
    """
    target = _settings_file()
    for tool, tool_input in _settings_writes(target):
        assert _gate(tool, tool_input, policy) is Disposition.DENY, (tool, tool_input)


@EVERY_RUNG
def test_a_write_reaches_the_settings_file_under_every_spelling(
    policy: Policy, tmp_path: Path
) -> None:
    """
    From a session whose directory contains the configuration directory, as one
    started in the home directory does, and through a link the session made.
    """
    target = _settings_file()
    config = settings.config_dir()
    home = config.parent
    (tmp_path / "link.json").symlink_to(target)
    (tmp_path / "config").symlink_to(config)
    spellings: list[tuple[str, Path | None]] = [
        (os.path.relpath(target, home), home),
        (str(config / "sessions" / ".." / target.name), None),
        ("link.json", tmp_path),
        ("config/settings.json", tmp_path),
    ]
    for spelled, cwd in spellings:
        assert _gate("Write", {"file_path": spelled, "content": ""}, policy, cwd=cwd) is (
            Disposition.DENY
        ), spelled


def test_a_settings_file_that_is_not_there_yet_is_refused_as_well() -> None:
    target = settings.settings_path()
    target.unlink(missing_ok=True)
    assert _gate("Write", {"file_path": str(target), "content": "{}"}, Policy.AUTONOMOUS) is (
        Disposition.DENY
    )


def test_the_settings_refusal_says_whose_file_it_is() -> None:
    reason = reach.settings_written("Write", {"file_path": str(_settings_file())})
    assert reason is not None
    assert str(settings.settings_path()) in reason
    assert "operator" in reason


def test_the_settings_file_stays_readable_and_its_neighbours_writable(tmp_path: Path) -> None:
    """
    It holds nothing secret, so a read is not this rule's. A file beside it, and
    one named like it elsewhere, are not it.
    """
    target = _settings_file()
    assert _gate("Read", {"file_path": str(target)}, Policy.STRICT) is Disposition.AUTO_APPROVE
    assert reach.settings_written("Read", {"file_path": str(target)}) is None
    assert reach.settings_written("Write", {"file_path": str(tmp_path / "settings.json")}) is None
    beside = settings.config_dir() / "settings.json.bak"
    assert reach.settings_written("Write", {"file_path": str(beside)}) is None
    assert reach.settings_written("Write", {"content": ""}) is None


@EVERY_RUNG
def test_the_closed_writes_are_refused_ahead_of_the_records_park(policy: Policy) -> None:
    """
    A link's log and the settings file each classify as ``DENY``, never as the park
    a write into pptmstr's own records takes: what makes that so is the order of
    ``classify``'s arms, and this fails if it changes.
    """
    for target in (_message(), _settings_file()):
        assert _gate("Write", {"file_path": str(target), "content": ""}, policy) is (
            Disposition.DENY
        ), target
    sessions = settings.config_dir() / "sessions" / SESSION / "session.json"
    assert _gate("Write", {"file_path": str(sessions), "content": ""}, policy) is (
        Disposition.REQUIRE_APPROVAL
    )


def test_the_sandbox_denies_the_operators_files_to_a_contained_command() -> None:
    """
    To writes, and not to reads: none of the three is secret.
    """
    write = json.loads(containment_settings())["sandbox"]["filesystem"]["denyWrite"]
    files = json.loads(containment_settings())["sandbox"]["credentials"]["files"]
    for denied in denied_settings():
        assert posixpath.expanduser(denied) in [posixpath.expanduser(w) for w in write]
        assert denied not in [f["path"] for f in files]


@pytest.mark.real_config_dir
def test_the_sandbox_entries_are_where_the_operators_files_are_saved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for xdg in (None, str(tmp_path / "xdg"), "relative/is/unset"):
        if xdg is None:
            monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        else:
            monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
        assert [posixpath.expanduser(d) for d in denied_settings()] == [
            str(settings.settings_path()),
            str(sessions.overlay_path()),
            str(template_files.templates_dir()),
        ]


# The session list and the team templates are the operator's as the settings file
# is: pptmstr reads the templates at start as what the next team is told, so a
# session that wrote one would brief every team after it.


def _template() -> Path:
    path = template_files.templates_dir() / "crew.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('name = "crew"\n', encoding="utf-8")
    return path


def _session_list() -> Path:
    path = sessions.overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"sessions": {}}\n', encoding="utf-8")
    return path


def test_the_operators_names_are_the_ones_pptmstr_reads() -> None:
    config = settings.config_dir()
    assert [config / name for name, _ in reach._OPERATOR_FILES] == [
        settings.settings_path(),
        sessions.overlay_path(),
    ]
    assert [config / name for name, _ in reach._OPERATOR_ROOTS] == [template_files.templates_dir()]


@EVERY_RUNG
def test_a_write_to_a_template_or_the_session_list_is_refused_on_every_rung(
    policy: Policy,
) -> None:
    """
    A template, a new one beside it, one in a directory under it, the templates
    directory itself, and the session list.
    """
    template = _template()
    targets = [
        template,
        template.parent / "new.toml",
        template.parent / "deeper" / "x.toml",
        template.parent,
        _session_list(),
    ]
    for target in targets:
        for tool, tool_input in _settings_writes(target):
            assert _gate(tool, tool_input, policy) is Disposition.DENY, (tool, tool_input)


@EVERY_RUNG
def test_a_write_reaches_a_template_under_every_spelling(policy: Policy, tmp_path: Path) -> None:
    template = _template()
    config = settings.config_dir()
    (tmp_path / "t").symlink_to(template.parent)
    (tmp_path / "config").symlink_to(config)
    spellings: list[tuple[str, Path | None]] = [
        (os.path.relpath(template, config.parent), config.parent),
        (str(config / "sessions" / ".." / "templates" / "crew.toml"), None),
        ("t/crew.toml", tmp_path),
        ("config/templates/other.toml", tmp_path),
        ("config/sessions.json", tmp_path),
    ]
    for spelled, cwd in spellings:
        assert _gate("Write", {"file_path": spelled, "content": ""}, policy, cwd=cwd) is (
            Disposition.DENY
        ), spelled


def test_templates_and_a_session_list_that_are_not_there_yet_are_refused() -> None:
    directory = template_files.templates_dir()
    assert not directory.exists()
    sessions.overlay_path().unlink(missing_ok=True)
    for target in (directory / "crew.toml", directory, sessions.overlay_path()):
        assert _gate("Write", {"file_path": str(target), "content": ""}, Policy.AUTONOMOUS) is (
            Disposition.DENY
        ), target


def test_each_refusal_names_the_operators_file_it_is() -> None:
    template = reach.settings_written("Write", {"file_path": str(_template())})
    assert template is not None and "team templates" in template and "operator" in template
    listed = reach.settings_written("Write", {"file_path": str(_session_list())})
    assert listed is not None and "session list" in listed and "operator" in listed


def test_templates_stay_readable_and_their_neighbours_writable(tmp_path: Path) -> None:
    template = _template()
    assert _gate("Read", {"file_path": str(template)}, Policy.STRICT) is Disposition.AUTO_APPROVE
    config = settings.config_dir()
    for elsewhere in (
        tmp_path / "templates" / "crew.toml",
        tmp_path / "sessions.json",
        config / "templates.toml",
        config / "templates-old" / "crew.toml",
    ):
        assert reach.settings_written("Write", {"file_path": str(elsewhere)}) is None, elsewhere


# A session's grants file says what it may run without asking, so a session that
# wrote one -- its own or another's -- would grant itself a command. Refused on
# every rung, not parked with the other records: the operator approving a write
# into pptmstr's records is not reading it as a grant.

OTHER = "22222222-aaaa-4bbb-8ccc-000000000002"


def _grants(session_id: str = SESSION) -> Path:
    path = grantfile.path(session_id)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"format": 1, "grants": []}\n', encoding="utf-8")
    return path


def test_the_grants_name_is_the_one_grantfile_writes() -> None:
    assert grantfile.path(SESSION) == sessionfile.root() / SESSION / reach._GRANTS_FILE


@EVERY_RUNG
def test_a_write_to_a_grants_file_is_refused_on_every_rung(policy: Policy) -> None:
    """
    The caller's own, another session's, and one that is not there yet.
    """
    missing = sessionfile.root() / "33333333-aaaa-4bbb-8ccc-000000000003" / "grants.json"
    for target in (_grants(), _grants(OTHER), missing):
        for tool, tool_input in _settings_writes(target):
            assert _gate(tool, tool_input, policy) is Disposition.DENY, (tool, tool_input)


@EVERY_RUNG
def test_a_write_reaches_a_grants_file_under_every_spelling(policy: Policy, tmp_path: Path) -> None:
    """
    Relative from a directory that contains the configuration directory, through
    ``..``, through a link to the session's directory and one to the
    configuration directory, and through a link at a name that leads to it.
    """
    target = _grants()
    config = settings.config_dir()
    (tmp_path / "mine").symlink_to(target.parent)
    (tmp_path / "config").symlink_to(config)
    (tmp_path / "g.json").symlink_to(target)
    spellings: list[tuple[str, Path | None]] = [
        (os.path.relpath(target, config.parent), config.parent),
        (str(target.parent / ".." / SESSION / "grants.json"), None),
        (str(config / "briefs" / ".." / "sessions" / SESSION / "grants.json"), None),
        ("mine/grants.json", tmp_path),
        (f"config/sessions/{OTHER}/grants.json", tmp_path),
        ("g.json", tmp_path),
    ]
    for spelled, cwd in spellings:
        assert _gate("Write", {"file_path": spelled, "content": ""}, policy, cwd=cwd) is (
            Disposition.DENY
        ), spelled


@EVERY_RUNG
def test_a_grants_name_that_is_a_link_elsewhere_is_refused_as_well(
    policy: Policy, tmp_path: Path
) -> None:
    """
    Where the path reads is judged beside where it leads, so a symlink at the
    grants name pointing out of the records does not make the write ordinary.
    """
    target = grantfile.path(SESSION)
    assert target is not None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    target.symlink_to(tmp_path / "elsewhere.json")
    assert _gate("Write", {"file_path": str(target), "content": ""}, policy) is Disposition.DENY


def test_the_grants_refusal_says_what_the_file_is() -> None:
    reason = reach.grants_written("Edit", {"file_path": str(_grants())})
    assert reason is not None
    assert "grants file" in reason and "without asking" in reason


def test_a_grants_file_stays_readable_and_its_neighbours_are_the_records_park(
    tmp_path: Path,
) -> None:
    """
    A read is not this rule's. ``session.json`` beside it is still parked as a
    record, a grants file outside the sessions root or nested deeper in one is not
    a grants file, and pptmstr's own writer still writes it.
    """
    target = _grants()
    assert reach.grants_written("Read", {"file_path": str(target)}) is None
    assert _gate("Read", {"file_path": str(target)}, Policy.STRICT) is Disposition.AUTO_APPROVE
    beside = target.parent / "session.json"
    assert reach.grants_written("Write", {"file_path": str(beside)}) is None
    assert _gate("Write", {"file_path": str(beside), "content": ""}, Policy.AUTONOMOUS) is (
        Disposition.REQUIRE_APPROVAL
    )
    for elsewhere in (
        tmp_path / "sessions" / SESSION / "grants.json",
        settings.config_dir() / "grants.json",
        sessionfile.root() / "grants.json",
        target.parent / "deeper" / "grants.json",
        settings.config_dir() / "boards" / SESSION / "grants.json",
    ):
        assert reach.grants_written("Write", {"file_path": str(elsewhere)}) is None, elsewhere
    assert reach.grants_written("Write", {"content": ""}) is None
    fresh = "44444444-aaaa-4bbb-8ccc-000000000004"
    assert isinstance(grantfile.write(fresh, ("git status",)), grantfile.Written)
    assert isinstance(grantfile.read(fresh), grantfile.Kept)
