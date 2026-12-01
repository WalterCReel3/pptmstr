"""
Grant templates shipped in pptmstr's source, offered in the New Task dialog for
the operator to pick. None is ever granted by default: a preset reaches a
session only as one the operator ticked, read and resolved there like a typed
grant (planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, O3
and R10b).

Two kinds:

- **The four ``gh`` reads from R1.** The operator types the repository once, as
  ``OWNER/REPO``; the PR or run number is the agent's hole. Each is built by
  ``grant.parse`` from a line, so it passes exactly the refusals a typed line
  does. The repository is held to ``REPO_SHAPE`` before it goes into the line,
  so it cannot open a hole, split an argument or begin an option.
- **R10b's dependency check.** The system interpreter, ``-I -c`` and a fixed
  script, with the module names as one hole. Built directly as a ``Template``,
  never parsed: its fixed script holds spaces, which the line syntax cannot
  write, and its first argument is an option, which R2 refuses ahead of a
  subcommand for git's reason. That exemption is this exact argument vector's
  (``is_builtin``) and no typed line's: the same vector typed is refused.

O4: a session working on pptmstr's own tree can edit this file, and the next
launch of pptmstr offers what it wrote here; that is true of all of pptmstr's
source, the gate included, and is not this module's to solve.

Pure. Finding the interpreter needs a ``PATH`` lookup, a symlink resolution and
an existence check, all passed in.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import grant


@dataclass(frozen=True, slots=True)
class Preset:
    """
    One template the dialog offers. ``key`` is stable and is what a draft holds;
    ``description`` is said under the tick box, picked or not, and says what
    was not measured as plainly as what was.
    """

    key: str
    label: str
    description: str
    needs_repo: bool


# The operator's repository, as ``--repo`` takes it: one owner, one name. Each
# side starts with a letter, digit, '_' or '.', so neither can read as an
# option, and nothing in it is a brace or a space.
REPO_SHAPE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}")
_REPO_SPOT = "OWNER/REPO"

# The R1 measurement (record, "Measured"; operator command
# cmd-20261120T212552Z-8323fded4571, gh 2.98.0, from an empty directory).
_GH_MEASURED = "measured with --repo from an empty directory (gh 2.98.0)"

_GH: dict[str, str] = {
    "gh-pr-view": "gh pr view {number:[0-9]{1,10}} --repo OWNER/REPO"
    " --json state,headRefOid,mergedAt",
    "gh-pr-diff": "gh pr diff {number:[0-9]{1,10}} --repo OWNER/REPO",
    "gh-pr-checks": "gh pr checks {number:[0-9]{1,10}} --repo OWNER/REPO",
    "gh-run-view": "gh run view {run:[0-9]{1,20}} --repo OWNER/REPO --log-failed",
}

INTERPRETER_KEY = "python-modules"

PRESETS: tuple[Preset, ...] = (
    Preset(
        "gh-pr-view",
        "gh pr view: a PR's state, head commit and merge time",
        f"{_GH_MEASURED} on a merged PR",
        needs_repo=True,
    ),
    Preset(
        "gh-pr-diff",
        "gh pr diff: a PR's diff",
        f"{_GH_MEASURED}; not measured on a PR from a fork",
        needs_repo=True,
    ),
    Preset(
        "gh-pr-checks",
        "gh pr checks: a PR's CI checks",
        f"{_GH_MEASURED} on a merged PR; not measured on an open one",
        needs_repo=True,
    ),
    Preset(
        "gh-run-view",
        "gh run view --log-failed: a CI run's failed logs",
        f"{_GH_MEASURED}; not measured on a run whose log still exists",
        needs_repo=True,
    ),
    Preset(
        INTERPRETER_KEY,
        "python3 modules: whether each module is found, and its version",
        "the system interpreter, isolated (-I); reports each module's find_spec and"
        " distribution version and imports none of them",
        needs_repo=False,
    ),
)

BY_KEY: dict[str, Preset] = {p.key: p for p in PRESETS}

# -- the dependency check ---------------------------------------------------------

# Where the system interpreter is looked for: never the operator's PATH, which
# names an activated virtual environment's bin first.
SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"
INTERPRETER_NAME = "python3"

# Top-level module names, comma-separated. No '.': ``find_spec`` of a dotted
# name imports its parent package, which runs that package's code.
MODULES_PATTERN = "[A-Za-z0-9_,]{1,400}"

# Reports, per module, whether ``find_spec`` finds it and the version of each
# distribution that provides it, and never imports it: importing runs the
# module's code, and this run is read by nobody. ``packages_distributions`` is
# looked up, not called blind, because it is missing before Python 3.10.
SCRIPT = (
    "import sys,importlib.util as u,importlib.metadata as m;"
    'print("python",sys.version.split()[0]);'
    'd=getattr(m,"packages_distributions",dict)();'
    '[print(n,"found" if u.find_spec(n) else "not found",'
    '*sorted(f"{x}=={m.version(x)}" for x in set(d.get(n,())))) '
    'for n in sys.argv[1].split(",") if n]'
)

_MODULES = grant.parse_pattern(MODULES_PATTERN)
assert isinstance(_MODULES, grant.Pattern)

# The whole fixed argument vector the leading-option exemption is keyed to.
INTERPRETER_ARGS: tuple[grant.Argument, ...] = (
    (grant.Fixed("-I"),),
    (grant.Fixed("-c"),),
    (grant.Fixed(SCRIPT),),
    (grant.Hole("modules", _MODULES),),
)


def system_interpreter(
    *,
    which: Callable[[str, str], str | None],
    realpath: Callable[[str], str],
    exists: Callable[[str], bool],
) -> str | grant.Refused:
    """
    The system ``python3`` by absolute path, found on ``SYSTEM_PATH``, or why
    there is none to offer. ``which(name, path)`` is a lookup on ``path``.

    Refused where the interpreter resolves into a virtual environment
    (``pyvenv.cfg`` beside it or one directory up, where Python itself looks):
    that environment's packages are the session's to change. Whether it sits in a
    directory the session can write is ``grant.resolve``'s question, asked of it
    like any program.
    """
    found = which(INTERPRETER_NAME, SYSTEM_PATH)
    if found is None or not found.startswith("/"):
        return grant.Refused(f"no {INTERPRETER_NAME} on {SYSTEM_PATH}")
    resolved = PurePosixPath(realpath(found))
    for where in (resolved.parent, resolved.parent.parent):
        if exists(str(where / "pyvenv.cfg")):
            return grant.Refused(f"{found} is a virtual environment's interpreter ({where})")
    return found


def _interpreter_template(interpreter: str) -> grant.Template:
    modules = f"{{modules:{MODULES_PATTERN}}}"
    line = " ".join((interpreter, "-I", "-c", shlex.quote(SCRIPT), modules))
    return grant.Template(line, (), interpreter, INTERPRETER_ARGS)


def is_builtin(template: grant.Template) -> bool:
    """
    Whether ``template`` is the dependency check as this source writes it: the
    one template granted with an option ahead of any subcommand. Keyed to the
    whole argument vector and an absolute program, so no other vector shares
    the exemption.
    """
    return (
        template.args == INTERPRETER_ARGS and not template.env and template.program.startswith("/")
    )


def template(
    preset: Preset, *, repo: str, interpreter: str | grant.Refused
) -> grant.Template | grant.Refused:
    """
    ``preset`` as a template for this launch: a ``gh`` read with ``repo`` in
    its ``--repo``, or the dependency check run by ``interpreter``
    (``system_interpreter``'s answer).
    """
    if preset.key == INTERPRETER_KEY:
        if isinstance(interpreter, grant.Refused):
            return interpreter
        return _interpreter_template(interpreter)
    source = _GH[preset.key]
    if not repo:
        return grant.Refused("type the repository it reads, as OWNER/REPO")
    if REPO_SHAPE.fullmatch(repo) is None:
        return grant.Refused(f"the repository {repo!r} is not OWNER/REPO")
    return grant.parse(source.replace(_REPO_SPOT, repo))


def program_of(preset: Preset, *, interpreter: str | grant.Refused) -> str | grant.Refused:
    """
    The program ``preset`` runs, as ``grant.resolve`` is handed it: what can be
    said of a preset before it is picked or its repository typed.
    """
    if preset.key == INTERPRETER_KEY:
        return interpreter
    return _GH[preset.key].split()[0]
