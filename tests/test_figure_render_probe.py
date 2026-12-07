"""
``scripts/figure_render_probe.py`` names what it takes from ``pptmstr`` and from
``imscribe``, and a name that has been renamed away leaves an arm that fails only
when someone runs it.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

PROBE = Path(__file__).resolve().parent.parent / "scripts" / "figure_render_probe.py"
OWN_LIBRARIES = {"pptmstr", "imscribe"}


def _importable(name: str) -> bool:
    try:
        importlib.import_module(name)
    except ImportError:
        return False
    return True


def stale_names(source: str) -> list[str]:
    """
    Every ``import a.b`` and ``from a.b import c`` in ``source`` naming one of
    ``OWN_LIBRARIES`` whose target does not resolve. ``from a import c`` resolves when
    ``c`` is an attribute of ``a`` or a submodule of it.
    """
    stale: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            stale += [
                alias.name
                for alias in node.names
                if alias.name.split(".")[0] in OWN_LIBRARIES and not _importable(alias.name)
            ]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            if module.split(".")[0] not in OWN_LIBRARIES:
                continue
            if not _importable(module):
                stale.append(module)
                continue
            owner = importlib.import_module(module)
            stale += [
                f"{module}.{alias.name}"
                for alias in node.names
                if not hasattr(owner, alias.name) and not _importable(f"{module}.{alias.name}")
            ]
    return stale


def test_every_name_the_probe_takes_from_its_own_libraries_exists() -> None:
    assert stale_names(PROBE.read_text()) == []


def test_the_checker_flags_a_stale_name_in_either_import_form() -> None:
    source = (
        "import pptmstr.no_such_module\n"
        "from pptmstr import no_such_name\n"
        "from imscribe import Face, no_such_face\n"
        "from pptmstr.no_such_module import anything\n"
        "import json\n"
        "from json import no_such_json_name\n"
    )
    assert stale_names(source) == [
        "pptmstr.no_such_module",
        "pptmstr.no_such_name",
        "imscribe.no_such_face",
        "pptmstr.no_such_module",
    ]


def test_the_checker_accepts_a_submodule_and_an_existing_attribute() -> None:
    assert (
        stale_names(
            "import pptmstr.worktree\nfrom pptmstr import worktree\nfrom imscribe import Face\n"
        )
        == []
    )
