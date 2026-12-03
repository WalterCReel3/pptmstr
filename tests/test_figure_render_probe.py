"""
``scripts/figure_render_probe.py`` names what it takes from ``pptmstr``, and a name
that has been renamed away leaves an arm that fails only when someone runs it.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

PROBE = Path(__file__).resolve().parent.parent / "scripts" / "figure_render_probe.py"


def test_every_name_the_probe_takes_from_pptmstr_exists() -> None:
    imports = [
        node
        for node in ast.walk(ast.parse(PROBE.read_text()))
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "pptmstr"
    ]
    missing = [
        f"{node.module}.{alias.name}"
        for node in imports
        for alias in node.names
        if not hasattr(importlib.import_module(node.module or ""), alias.name)
    ]
    assert missing == []
