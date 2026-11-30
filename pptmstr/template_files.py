"""
Team templates the operator writes as TOML files under ``config_dir()/templates/``.

planning/2026-11-20-templates-load-from-configuration.md R1-R6. One file is one
template and its stem is the name. Each file becomes a ``templates.WorkTemplate``
or a ``TemplateRefused`` saying why it did not load, on its own: one bad file
costs that template and nothing else.

**A template is a shape and never a permission** (planning/2026-09-03-a-dangerously-
autonomous-mode.md §6.7). The schema is a closed list, so a key this module does
not read refuses the whole file, naming it: a file that says ``policy =
"autonomous"`` was written by someone who believes it set something, and loading
it anyway would ship a team that differs from its file with nothing on screen.
What comes out is ``WorkTemplate`` and ``Role`` values and no mapping, so nothing
in a file reaches a field ``driver.AgentSession._team`` does not name.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import settings, templates
from .model import EFFORT_LEVELS
from .naming import ROOT_NAMES
from .templates import Role, WorkTemplate

SUFFIX = ".toml"

_TEMPLATE_KEYS = ("description", "lead_prompt", "spawn_order", "role")
_ROLE_KEYS = ("name", "description", "prompt", "tools", "model", "effort")

# A template's name and a role's name are typed by the operator and read back as
# addresses (a role) or as a combo entry and a recorded string (a template).
_NAME = re.compile(r"[a-z][a-z0-9-]*")
# ``builder-2`` is what the second ``builder`` is called (``naming.address_for``),
# so a role of that name would answer for another role's agent.
_INSTANCE_SUFFIX = re.compile(r"-[0-9]+")
# Checked for shape only: ``model_catalog`` probes the network, and loading must not.
# The aliases are the ones ``AgentDefinition.model``'s comment lists.
_MODEL = re.compile(r"(sonnet|opus|haiku|inherit|claude-[a-z0-9][a-z0-9.-]*(\[[a-z0-9]+\])?)")

_BUS_PREFIX = "mcp__pptmstr__"


@dataclass(frozen=True, slots=True)
class TemplateRefused:
    """A template file, or the templates directory, that did not load, and why."""

    path: Path
    reason: str


def templates_dir() -> Path:
    """Where template files are read from. Does not create it."""
    return settings.config_dir() / "templates"


class _Refusal(Exception):
    """Why a file's contents are not a template; caught in ``parse_template``."""


def parse_template(name: str, text: str) -> WorkTemplate | str:
    """
    ``text``, a TOML document, as the template called ``name``, or why it is not one.
    """
    try:
        return _template(name, text)
    except _Refusal as refused:
        return str(refused)


def read_template(path: Path) -> WorkTemplate | TemplateRefused:
    """The template in ``path``, named by its stem, or why it did not load."""
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as err:
        return TemplateRefused(path, f"it could not be read: {err.strerror or err}")
    except UnicodeDecodeError:
        return TemplateRefused(path, "it is not UTF-8 text")
    made = parse_template(path.stem, text)
    return TemplateRefused(path, made) if isinstance(made, str) else made


def load_dir(
    directory: Path,
) -> tuple[tuple[WorkTemplate, ...], tuple[TemplateRefused, ...]]:
    """
    Every ``*.toml`` file directly in ``directory``, in name order, as templates
    and refusals. A directory that does not exist holds none; one that cannot be
    listed is a refusal of its own.
    """
    try:
        paths = sorted(p for p in directory.iterdir() if p.suffix == SUFFIX and not p.is_dir())
    except FileNotFoundError:
        return (), ()
    except OSError as err:
        return (), (TemplateRefused(directory, f"it could not be listed: {err.strerror or err}"),)
    loaded: list[WorkTemplate] = []
    refused: list[TemplateRefused] = []
    for path in paths:
        made = read_template(path)
        if isinstance(made, TemplateRefused):
            refused.append(made)
        else:
            loaded.append(made)
    return tuple(loaded), tuple(refused)


def load_user_templates(directory: Path | None = None) -> tuple[TemplateRefused, ...]:
    """
    Load the operator's templates into ``templates``' registry, and say which did not
    load. Called once at startup, before anything reads ``templates.names()``.
    """
    loaded, refused = load_dir(templates_dir() if directory is None else directory)
    templates.use_loaded(loaded)
    return refused


# -- the schema ----------------------------------------------------------------------


def _template(name: str, text: str) -> WorkTemplate:
    if not _NAME.fullmatch(name):
        raise _Refusal(
            f"its name {name!r} (the file's name without {SUFFIX}) is not lowercase "
            "letters, digits and '-', starting with a letter"
        )
    if name in {built.name for built in templates.BUILT_IN}:
        raise _Refusal(f"{name!r} is a built-in template's name, and a file cannot replace it")
    try:
        table = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise _Refusal(f"it is not valid TOML: {err}") from None
    _closed(table, _TEMPLATE_KEYS, "a template file", "")
    description = _text(table, "description", "")
    if not description.strip():
        raise _Refusal("description is empty")
    lead_prompt = _text(table, "lead_prompt", "")
    raw_roles = table.get("role", [])
    if not isinstance(raw_roles, list) or not all(isinstance(r, dict) for r in raw_roles):
        raise _Refusal("role is not a list of [[role]] tables")
    roles = tuple(_role(raw, index) for index, raw in enumerate(raw_roles, 1))
    seen: set[str] = set()
    for role in roles:
        if role.name in seen:
            raise _Refusal(f"two roles are called {role.name!r}")
        seen.add(role.name)
    spawn_order = _strings(table, "spawn_order", "") or ()
    for entry in spawn_order:
        if entry not in seen:
            raise _Refusal(f"spawn_order names {entry!r}, which is not a role of this template")
    return WorkTemplate(
        name=name,
        description=description,
        lead_prompt=lead_prompt,
        roles=roles,
        spawn_order=spawn_order,
    )


def _role(raw: Mapping[str, Any], index: int) -> Role:
    where = f"role {index}: "
    name = raw.get("name")
    if isinstance(name, str) and name:
        where = f"role {name!r}: "
    _closed(raw, _ROLE_KEYS, "a role", where)
    name = _text(raw, "name", where)
    if not _NAME.fullmatch(name):
        raise _Refusal(
            f"{where}a role's name is an address: lowercase letters, digits and '-', "
            "starting with a letter"
        )
    if name in ROOT_NAMES:
        raise _Refusal(f"{where}{name!r} is what a session's lead answers to")
    if _INSTANCE_SUFFIX.search(name):
        raise _Refusal(
            f"{where}a name ending in '-' and digits is what a second agent of "
            "another role is called"
        )
    description = _text(raw, "description", where)
    prompt = _text(raw, "prompt", where)
    for key, value in (("description", description), ("prompt", prompt)):
        if not value.strip():
            raise _Refusal(f"{where}{key} is empty")
    tools = _strings(raw, "tools", where)
    for tool in tools or ():
        _tool_allowed(tool, where)
    model = raw.get("model")
    if model is not None:
        if not isinstance(model, str) or not _MODEL.fullmatch(model):
            raise _Refusal(
                f"{where}model {model!r} is not sonnet, opus, haiku, inherit or a "
                "claude- model id"
            )
    # One of the levels the SDK lists (``model.EFFORT_LEVELS``), as text: a value
    # it does not list -- an integer budget included -- refuses the file here and
    # never reaches the SDK.
    effort = raw.get("effort")
    if effort is not None and (not isinstance(effort, str) or effort not in EFFORT_LEVELS):
        raise _Refusal(f"{where}effort {effort!r} is not one of {', '.join(EFFORT_LEVELS)}")
    try:
        return Role(
            name=name,
            description=description,
            prompt=prompt,
            tools=tools,
            model=model,
            effort=effort,
        )
    except ValueError as refused:
        # ``Role``'s own rule, whose words already name the role: a role that
        # names a model names an effort.
        raise _Refusal(str(refused)) from None


def _tool_allowed(tool: str, where: str) -> None:
    """
    Refuse a ``tools`` entry a role's list may not hold (R4.3, R4.4).

    ``Role.tool_list`` adds the bus tools itself, the command tools only where the
    session is contained, and the peer tools are a lead's; a list naming any of them
    is redundant or describes a worker its handler refuses. ``Skill`` in a
    restricted list is refused in this build: it would let the role load a skill
    whose command lines run on one approval.
    """
    if not tool.strip():
        raise _Refusal(f"{where}tools holds an empty name")
    if tool.startswith(_BUS_PREFIX):
        raise _Refusal(
            f"{where}tools names {tool!r}: pptmstr's own tools are added to every "
            "role by pptmstr, and are not listed in a template"
        )
    if tool == "Skill" or tool.startswith("Skill("):
        raise _Refusal(
            f"{where}tools names {tool!r}, which this build does not give a role with "
            "a tools list: a skill's command lines run on one approval. A role that "
            "loads skills leaves tools out"
        )


def _closed(table: Mapping[str, Any], allowed: tuple[str, ...], what: str, where: str) -> None:
    unknown = sorted(key for key in table if key not in allowed)
    if unknown:
        listed = ", ".join(repr(key) for key in unknown)
        raise _Refusal(
            f"{where}unknown key {listed}: {what} takes {', '.join(allowed)} and nothing "
            "else, and a template never sets a policy, a permission or containment"
        )


def _text(table: Mapping[str, Any], key: str, where: str) -> str:
    value = table.get(key)
    if value is None:
        raise _Refusal(f"{where}{key} is missing")
    if not isinstance(value, str):
        raise _Refusal(f"{where}{key} is not a string")
    return value


def _strings(table: Mapping[str, Any], key: str, where: str) -> tuple[str, ...] | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _Refusal(f"{where}{key} is not a list of strings")
    return tuple(value)
