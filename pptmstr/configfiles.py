"""
The operator's files under the configuration directory, made to exist before a
contained session starts.

``settings.json``, ``sessions.json`` and ``templates/`` are each denied to a
contained command's writes (``gate.sandbox.denied_settings``), and each may not be
there yet: settings are saved on the operator's first change, and the other two
are made when first used. The CLI holds a ``denyWrite`` entry that is absent at
launch by binding ``/dev/null`` read-only at the path, which keeps the real file
from being made. Whether that bind leaves a placeholder on the host is not
established (planning/2026-11-20-a-lead-that-writes-outward.md, "Settings are the
operator's to write"). Making all three first takes both questions away: the
sandbox then binds over a real file and a real directory.

Each file is made as ``{}``, which ``settings.read`` reads as the defaults and
``sessions.load_overlay`` as no marks. Nothing here overwrites, deletes or
repairs: what is already at a name is the operator's, or is something this module
cannot tell from theirs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import ondisk

__all__ = ["EMPTY", "FILES", "TEMPLATES", "Unmade", "ensure_config_files"]

# ``settings.settings_path`` and ``sessions.overlay_path``, and
# ``template_files.templates_dir``, as names under the configuration directory.
# tests/test_configfiles.py holds them to those functions.
FILES = ("settings.json", "sessions.json")
TEMPLATES = "templates"

# What a file made here holds: an empty JSON object, which both readers take as
# nothing set.
EMPTY = b"{}\n"


@dataclass(frozen=True, slots=True)
class Unmade:
    """
    A path that is not what a contained launch needs it to be, and why.
    """

    path: Path
    reason: str


def ensure_config_files(directory: Path) -> tuple[Unmade, ...]:
    """
    Make ``directory``, ``templates/`` in it, and ``settings.json`` and
    ``sessions.json`` in it where each is absent, and say what could not be made.

    A file is linked in whole (``ondisk.create_once``), so a name that appears is
    never short and one that is taken is never written. A ``templates`` that is
    there and is not a directory is reported and left: it may be a placeholder a
    sandbox left, or something of the operator's, and this module cannot tell
    which. An empty tuple means all three are there as a launch needs them.
    """
    unmade: list[Unmade] = []
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        return (Unmade(directory, f"it could not be made: {err.strerror or err}"),)
    templates = directory / TEMPLATES
    try:
        templates.mkdir(exist_ok=True)
    except FileExistsError:
        unmade.append(Unmade(templates, "it is there and is not a directory; left as it is"))
    except OSError as err:
        unmade.append(Unmade(templates, f"it could not be made: {err.strerror or err}"))
    for name in FILES:
        target = directory / name
        if target.exists() or target.is_symlink():
            continue
        try:
            ondisk.create_once(directory, (name,), EMPTY)
        except FileExistsError:
            continue
        except OSError as err:
            unmade.append(Unmade(target, f"it could not be made: {err.strerror or err}"))
    return tuple(unmade)
