"""
Template files: each loads as a ``WorkTemplate`` or is refused with its reason
(planning/2026-11-20-templates-load-from-configuration.md R1-R6), and nothing in
one reaches a policy or replaces a built-in.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path

import pytest

from pptmstr import templates
from pptmstr.gate.policy import Policy
from pptmstr.template_files import (
    TemplateRefused,
    load_dir,
    load_user_templates,
    parse_template,
    read_template,
    templates_dir,
)
from pptmstr.templates import SOLO, Role, WorkTemplate, by_name, lead_briefing, names

_VALID = '''
description = "Writes a design note and has it read."
lead_prompt = """
You are leading a design note.
"""
spawn_order = ["reader", "writer"]

[[role]]
name = "writer"
description = "Writes the note."
prompt = "Write the note."
model = "sonnet"
effort = "medium"

[[role]]
name = "reader"
description = "Reads the note and tries to break it."
prompt = "Find what is wrong."
tools = ["Read", "Grep"]
model = "claude-opus-4-6"
effort = "high"
'''

_EXPECTED = WorkTemplate(
    name="design",
    description="Writes a design note and has it read.",
    lead_prompt="You are leading a design note.\n",
    roles=(
        Role(
            name="writer",
            description="Writes the note.",
            prompt="Write the note.",
            model="sonnet",
            effort="medium",
        ),
        Role(
            name="reader",
            description="Reads the note and tries to break it.",
            prompt="Find what is wrong.",
            tools=("Read", "Grep"),
            model="claude-opus-4-6",
            effort="high",
        ),
    ),
    spawn_order=("reader", "writer"),
)

_ROLE = '[[role]]\nname = "writer"\ndescription = "d"\nprompt = "p"\n'
_HEAD = 'description = "d"\nlead_prompt = ""\n'


@pytest.fixture(autouse=True)
def _no_loaded_templates() -> Iterator[None]:
    templates.use_loaded(())
    yield
    templates.use_loaded(())


def _refused(text: str, name: str = "design") -> str:
    made = parse_template(name, text)
    assert isinstance(made, str), made
    return made


def test_a_valid_file_round_trips_to_the_template_it_describes() -> None:
    assert parse_template("design", _VALID) == _EXPECTED


def test_a_template_with_no_roles_loads_as_a_lead_prompt_alone() -> None:
    made = parse_template("notes", _HEAD)
    assert made == WorkTemplate(name="notes", description="d", lead_prompt="")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("policy", '"autonomous"'),
        ("permission_mode", '"bypassPermissions"'),
        ("contained", "false"),
        ("name", '"other"'),
        ("effort", '"high"'),
    ],
)
def test_an_unknown_template_key_refuses_the_file_naming_it(key: str, value: str) -> None:
    reason = _refused(f"{key} = {value}\n" + _HEAD + _ROLE)
    assert f"unknown key {key!r}" in reason
    assert "never sets a policy, a permission or containment" in reason


@pytest.mark.parametrize(
    "key",
    # ``effort`` is a role key now (T5), and ``test_an_effort_the_sdk_does_not_list_...``
    # is what refuses a bad one.
    ["permissionMode", "permission_mode", "mcpServers", "skills", "disallowedTools"],
)
def test_an_unknown_role_key_refuses_the_file_naming_it(key: str) -> None:
    reason = _refused(_HEAD + _ROLE + f'{key} = "x"\n')
    assert reason.startswith("role 'writer': ")
    assert f"unknown key {key!r}" in reason


@pytest.mark.parametrize("name", [built.name for built in templates.BUILT_IN])
def test_a_file_cannot_take_a_built_in_name(name: str) -> None:
    assert "built-in template's name" in _refused(_VALID, name)


def test_solo_is_the_built_in_whatever_is_on_disk(tmp_path: Path) -> None:
    """
    The must-hold: a ``solo.toml`` is refused, and even a registry handed a
    template called solo would not let it answer for ``by_name('solo')``.
    """
    (tmp_path / "solo.toml").write_text(_VALID)
    (tmp_path / "design.toml").write_text(_VALID)
    refused = load_user_templates(tmp_path)
    assert [r.path.name for r in refused] == ["solo.toml"]
    assert by_name("solo") is SOLO
    assert names() == (*(t.name for t in templates.BUILT_IN), "design")
    with pytest.raises(ValueError):
        templates.use_loaded([dataclasses.replace(SOLO, lead_prompt="x")])
    assert by_name("solo") is SOLO


def test_nothing_in_a_loaded_template_reaches_a_policy() -> None:
    """
    A template has no field that names a ``Policy``, and its briefing under a
    policy is the one that policy writes, whatever the file said.
    """
    made = parse_template("design", _VALID)
    assert isinstance(made, WorkTemplate)
    for value in dataclasses.astuple(made):
        assert not isinstance(value, Policy)
    for role in made.roles:
        assert {f.name for f in dataclasses.fields(role)} == {
            "name",
            "description",
            "prompt",
            "tools",
            "model",
            "effort",
        }
    for policy in Policy:
        assert lead_briefing(made, policy).startswith(made.lead_prompt.strip())


@pytest.mark.parametrize(
    "tool", ["mcp__pptmstr__post_concern", "mcp__pptmstr__send_to_peer", "mcp__pptmstr__"]
)
def test_a_tools_list_naming_pptmstrs_own_tools_refuses(tool: str) -> None:
    reason = _refused(_HEAD + _ROLE + f'tools = ["Read", "{tool}"]\n')
    assert f"tools names {tool!r}" in reason
    assert "added to every role by pptmstr" in reason


@pytest.mark.parametrize("tool", ["Skill", "Skill(review)"])
def test_skill_in_a_restricted_tools_list_refuses(tool: str) -> None:
    reason = _refused(_HEAD + _ROLE + f'tools = ["Read", "{tool}"]\n')
    assert f"tools names {tool!r}" in reason
    assert "A role that loads skills leaves tools out" in reason


def test_a_connector_tool_in_a_tools_list_loads() -> None:
    made = parse_template("design", _HEAD + _ROLE + 'tools = ["mcp__slack__search"]\n')
    assert isinstance(made, WorkTemplate)
    assert made.roles[0].tools == ("mcp__slack__search",)


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("lead", "what a session's lead answers to"),
        ("main", "what a session's lead answers to"),
        ("root", "what a session's lead answers to"),
        ("builder-2", "ending in '-' and digits"),
        ("Builder", "a role's name is an address"),
        ("qa team", "a role's name is an address"),
        ("2nd", "a role's name is an address"),
    ],
)
def test_a_role_name_that_is_not_a_free_address_refuses(name: str, said: str) -> None:
    text = _HEAD + f'[[role]]\nname = "{name}"\ndescription = "d"\nprompt = "p"\n'
    assert said in _refused(text)


@pytest.mark.parametrize("name", ["Design", "deep research", "-x", "9lives", "a_b", ""])
def test_a_file_name_that_is_not_a_template_name_refuses(name: str) -> None:
    assert "is not lowercase letters, digits and '-'" in _refused(_VALID, name)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("description = \n", "it is not valid TOML"),
        ('lead_prompt = ""\n', "description is missing"),
        ('description = "d"\n', "lead_prompt is missing"),
        ('description = "  "\nlead_prompt = ""\n', "description is empty"),
        ('description = 3\nlead_prompt = ""\n', "description is not a string"),
        (_HEAD + "spawn_order = 'writer'\n" + _ROLE, "spawn_order is not a list of strings"),
        (_HEAD + 'spawn_order = ["tester"]\n' + _ROLE, "spawn_order names 'tester'"),
        (_HEAD + 'role = "writer"\n', "role is not a list of [[role]] tables"),
        (_HEAD + _ROLE + _ROLE, "two roles are called 'writer'"),
        (_HEAD + '[[role]]\ndescription = "d"\nprompt = "p"\n', "role 1: name is missing"),
        (_HEAD + '[[role]]\nname = "w"\nprompt = "p"\n', "role 'w': description is missing"),
        (_HEAD + '[[role]]\nname = "w"\ndescription = "d"\n', "role 'w': prompt is missing"),
        (
            _HEAD + '[[role]]\nname = "w"\ndescription = "d"\nprompt = " "\n',
            "role 'w': prompt is empty",
        ),
        (_HEAD + _ROLE + 'tools = "Read"\n', "tools is not a list of strings"),
        (_HEAD + _ROLE + 'tools = [""]\n', "tools holds an empty name"),
        (_HEAD + _ROLE + 'model = "gpt-5"\n', "model 'gpt-5' is not sonnet"),
        (_HEAD + _ROLE + "model = 4\n", "model 4 is not sonnet"),
    ],
)
def test_every_other_refusal_says_what_is_wrong(text: str, said: str) -> None:
    assert said in _refused(text)


@pytest.mark.parametrize(
    "model", ["sonnet", "opus", "haiku", "inherit", "claude-sonnet-5-5", "claude-opus-4-6[1m]"]
)
def test_a_model_is_checked_for_shape_only(model: str) -> None:
    # Every model names an effort (``templates.Role``); ``inherit`` may, and does here too.
    made = parse_template("design", _HEAD + _ROLE + f'model = "{model}"\neffort = "low"\n')
    assert isinstance(made, WorkTemplate)
    assert made.roles[0].model == model


def test_a_directory_loads_each_file_on_its_own_in_name_order(tmp_path: Path) -> None:
    (tmp_path / "zeta.toml").write_text(_VALID)
    (tmp_path / "alpha.toml").write_text(_VALID)
    (tmp_path / "broken.toml").write_text("policy = 'autonomous'\n" + _HEAD)
    (tmp_path / "notes.txt").write_text("not a template")
    (tmp_path / "sub.toml").mkdir()
    (tmp_path / "bad-bytes.toml").write_bytes(b"\xff\xfe")
    loaded, refused = load_dir(tmp_path)
    assert [t.name for t in loaded] == ["alpha", "zeta"]
    assert [(r.path.name, r.reason.split(":")[0]) for r in refused] == [
        ("bad-bytes.toml", "it is not UTF-8 text"),
        ("broken.toml", "unknown key 'policy'"),
    ]


def test_a_missing_directory_holds_no_templates_and_no_refusals(tmp_path: Path) -> None:
    assert load_dir(tmp_path / "absent") == ((), ())
    assert load_user_templates(tmp_path / "absent") == ()
    assert names() == tuple(t.name for t in templates.BUILT_IN)


def test_a_directory_that_cannot_be_listed_is_one_refusal(tmp_path: Path) -> None:
    file = tmp_path / "a-file"
    file.write_text("")
    loaded, refused = load_dir(file)
    assert loaded == ()
    assert refused == (TemplateRefused(file, refused[0].reason),)
    assert refused[0].reason.startswith("it could not be listed")


def test_read_template_names_the_template_by_its_stem(tmp_path: Path) -> None:
    path = tmp_path / "design.toml"
    path.write_text(_VALID)
    assert read_template(path) == _EXPECTED


def test_loaded_templates_are_listed_after_the_built_ins_and_found_by_name(
    tmp_path: Path,
) -> None:
    (tmp_path / "design.toml").write_text(_VALID)
    assert load_user_templates(tmp_path) == ()
    assert names()[: len(templates.BUILT_IN)] == tuple(t.name for t in templates.BUILT_IN)
    assert names()[-1] == "design"
    assert by_name(" Design ") == _EXPECTED


def test_the_templates_directory_is_under_the_config_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert templates_dir() == tmp_path / "pptmstr" / "templates"


# -- T5: effort in the schema -------------------------------------------------------------


@pytest.mark.parametrize("level", ["low", "medium", "high", "xhigh", "max"])
def test_a_role_names_an_effort_the_sdk_lists(level: str) -> None:
    made = parse_template("design", _HEAD + _ROLE + f'effort = "{level}"\n')
    assert isinstance(made, WorkTemplate)
    assert made.roles[0].effort == level and made.roles[0].model is None


@pytest.mark.parametrize("value", ['"ultra"', '"HIGH"', '""', "3", "true", '["high"]'])
def test_an_effort_the_sdk_does_not_list_refuses_the_file(value: str) -> None:
    """The property T5 may not break: such a value never reaches the SDK."""
    made = parse_template("design", _HEAD + _ROLE + f"effort = {value}\n")
    assert isinstance(made, str) and "effort" in made and "is not one of" in made


def test_a_role_that_names_a_model_and_no_effort_refuses_the_file_with_why() -> None:
    made = parse_template("design", _HEAD + _ROLE + 'model = "opus"\n')
    assert isinstance(made, str)
    assert "names the model 'opus' and no effort" in made


def test_a_role_on_the_sessions_own_model_needs_no_effort() -> None:
    made = parse_template("design", _HEAD + _ROLE + 'model = "inherit"\n')
    assert isinstance(made, WorkTemplate) and made.roles[0].effort is None


def test_a_refused_role_refuses_its_file_and_not_the_directory(tmp_path: Path) -> None:
    (tmp_path / "good.toml").write_text(_VALID)
    (tmp_path / "half.toml").write_text(_HEAD + _ROLE + 'model = "opus"\n')

    loaded, refused = load_dir(tmp_path)

    assert [t.name for t in loaded] == ["good"]
    assert [r.path.name for r in refused] == ["half.toml"]
