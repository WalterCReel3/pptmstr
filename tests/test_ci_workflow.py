"""
The CI workflow runs the repository's own make targets, and publishes nothing.

`.github/workflows/ci.yml` was written in a session that could not reach
GitHub, and has run on a runner once (GitHub Actions run 47596743044). These
tests hold it to everything that can be checked from inside a checkout:

1.  It reads as YAML, in a subset (below), because `./.venv` has no YAML
    parser and a dev dependency added for one test file is not worth it.
2.  It starts on a push to main and on a pull request into main, and on nothing
    else.
3.  Its one job runs on Ubuntu over every CPython the pinned imtypeset has a
    wheel for, and runs, in this order: bootstrap, the merman check, lint,
    typecheck, lock-gate, the suite with the library, and the suite with it
    switched off.
4.  Every `make <target>` it runs is a target of the `Makefile`, and every
    `NAME=value` it hands to `make` is a name the `Makefile` uses.
5.  Every `run:` is a command a person can paste into a shell: no workflow
    expression inside one.
6.  Every action is named by a full commit hash, from a short list, with the
    version it was read as on the line above; and nothing in the file
    publishes, deploys, uploads or reads a secret.

**The YAML subset.** `read_yaml` below is not a YAML parser. It reads block
mappings, block sequences, plain and quoted scalars on one line, and literal
blocks (`|`), with comments on lines of their own, and it REFUSES everything
else by raising: flow collections, anchors, tags, folded blocks, tabs, a
comment after a value, a plain scalar holding `: ` or ` #`. Scalars stay
strings: `on` is a key named "on" here, where PyYAML makes it `True`, and
`if: false` is the string "false". When `yaml` is importable,
`test_the_reader_agrees_with_a_real_parser_when_there_is_one` compares the two
readings; when it is not, that test passes having compared nothing.

**What this cannot see**, which is most of what could be wrong with a workflow:
whether an action exists at the commit named, whether a package name is right
for the runner's Ubuntu, whether a window opens there, whether the suite passes
there. The header of `ci.yml` says what a runner has confirmed and, under
"NOT confirmed", what it has not.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from imscribe import typesetter

_ROOT = Path(__file__).resolve().parent.parent
_CI = _ROOT / ".github" / "workflows" / "ci.yml"
_MAKEFILE = _ROOT / "Makefile"
_BOOTSTRAP = _ROOT / "bootstrap.sh"

SUPPORTED_PYTHONS = ["3.11", "3.12", "3.13", "3.14"]
"""The CPythons the pinned imtypeset has wheels for (cp311 to cp314)."""

_MATRIX_PYTHON = "${{ matrix.python }}"

# The only actions the file may use. Each has a commit in imscribe's release.yml,
# which is where they were copied from because newer ones could not be looked up
# offline; moving one is a deliberate edit of this list.
ACTIONS = {
    "actions/checkout": "3d3c42e5aac5ba805825da76410c181273ba90b1",
    "actions/setup-python": "5fda3b95a4ea91299a34e894583c3862153e4b97",
}


# ---------------------------------------------------------------------------
# the reader


class NotInTheSubset(ValueError):
    """
    A line `read_yaml` will not guess at.
    """


_KEY = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_.-]*):(?: (.*))?$")


def _scalar(text: str, where: str) -> str | None:
    """
    One scalar from the rest of a line. `None` for an empty value.
    """
    if text == "":
        return None
    if text[0] == '"':
        if len(text) < 2 or text[-1] != '"' or '"' in text[1:-1] or "\\" in text:
            raise NotInTheSubset(f"{where}: a double-quoted scalar with an escape or a tail")
        return text[1:-1]
    if text[0] == "'":
        if len(text) < 2 or text[-1] != "'" or "'" in text[1:-1]:
            raise NotInTheSubset(f"{where}: a single-quoted scalar with a quote inside or a tail")
        return text[1:-1]
    if text[0] in "[{&*!|>%@`,?#-" and not re.match(r"-[^ ]", text):
        raise NotInTheSubset(f"{where}: {text[0]!r} starts something this reader does not read")
    if ": " in text or text.endswith(":") or " #" in text:
        raise NotInTheSubset(f"{where}: a plain scalar holding ': ' or ' #'; quote it")
    return text


def read_yaml(text: str) -> Any:
    """
    The mapping/sequence/string structure of `text`, or `NotInTheSubset`.
    """
    if "\t" in text:
        raise NotInTheSubset("a tab")
    lines: list[tuple[int, str, int]] = []  # indent, content, line number
    for number, line in enumerate(text.split("\n"), start=1):
        if line != line.rstrip():
            raise NotInTheSubset(f"line {number}: trailing white space")
        lines.append((len(line) - len(line.lstrip(" ")), line.strip(), number))

    position = 0

    def skip() -> None:
        nonlocal position
        while position < len(lines) and (
            lines[position][1] == "" or lines[position][1].startswith("#")
        ):
            position += 1

    def literal(parent: int) -> str:
        """
        The lines of a `|` block: everything indented deeper than `parent`.
        """
        nonlocal position
        body: list[tuple[int, str]] = []
        while position < len(lines):
            indent, content, _ = lines[position]
            if content != "" and indent <= parent:
                break
            body.append((indent, content))
            position += 1
        while body and body[-1][1] == "":
            body.pop()
        if not body:
            raise NotInTheSubset("an empty literal block")
        base = min(indent for indent, content in body if content != "")
        return "".join(
            (" " * (indent - base) + content if content else "") + "\n" for indent, content in body
        )

    def value(rest: str | None, indent: int, where: str) -> Any:
        """
        What follows `key:` -- on the line, as a literal block, or nested.
        """
        if rest == "|":
            return literal(indent)
        if rest is not None and rest != "":
            return _scalar(rest, where)
        skip()
        if position < len(lines) and lines[position][0] > indent:
            return block(lines[position][0])
        return None

    def block(indent: int) -> Any:
        skip()
        if lines[position][1].startswith("- ") or lines[position][1] == "-":
            return sequence(indent)
        return mapping(indent, {})

    def mapping(indent: int, into: dict[str, Any]) -> dict[str, Any]:
        nonlocal position
        while True:
            skip()
            if position >= len(lines) or lines[position][0] < indent:
                return into
            at, content, number = lines[position]
            where = f"line {number}"
            if at != indent:
                raise NotInTheSubset(f"{where}: indented {at}, in a mapping at {indent}")
            found = _KEY.match(content)
            if found is None:
                raise NotInTheSubset(f"{where}: not `key: value`: {content!r}")
            key, rest = found.group(1), found.group(2)
            if key in into:
                raise NotInTheSubset(f"{where}: the key {key!r} twice in one mapping")
            position += 1
            into[key] = value(rest, indent, where)

    def sequence(indent: int) -> list[Any]:
        nonlocal position
        items: list[Any] = []
        while True:
            skip()
            if position >= len(lines) or lines[position][0] < indent:
                return items
            at, content, number = lines[position]
            where = f"line {number}"
            if at != indent or not content.startswith("- "):
                raise NotInTheSubset(f"{where}: not an item of the sequence at {indent}")
            inner = content[2:]
            if inner != inner.lstrip(" "):
                raise NotInTheSubset(f"{where}: more than one space after '-'")
            found = _KEY.match(inner)
            if found is None or inner[0] in "\"'":
                position += 1
                items.append(_scalar(inner, where))
                continue
            # `- key: value` opens a mapping whose keys sit two columns in.
            lines[position] = (indent + 2, inner, number)
            items.append(mapping(indent + 2, {}))

    skip()
    if position >= len(lines):
        raise NotInTheSubset("nothing but comments")
    if lines[position][0] != 0:
        raise NotInTheSubset(f"line {lines[position][2]}: the document starts indented")
    document = mapping(0, {})
    skip()
    if position != len(lines):
        raise NotInTheSubset(f"line {lines[position][2]}: not read")
    return document


# ---------------------------------------------------------------------------
# what the tests ask of a workflow


def _workflow() -> dict[str, Any]:
    document = read_yaml(_CI.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _job() -> dict[str, Any]:
    jobs = _workflow()["jobs"]
    assert list(jobs) == ["check"]
    job: dict[str, Any] = jobs["check"]
    return job


def _steps() -> list[dict[str, Any]]:
    steps = _job()["steps"]
    assert isinstance(steps, list) and steps and all(isinstance(step, dict) for step in steps)
    return steps


def _runs() -> list[str]:
    return [step["run"] for step in _steps() if "run" in step]


def _live_text() -> str:
    """
    The file without its whole-line comments, which say what the file does not do.
    """
    return "\n".join(
        line
        for line in _CI.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )


def _commands(run: str) -> list[list[str]]:
    """
    A `run:` as shell words, one list per simple command.

    Rough on purpose: a backslash-newline joins two lines, and `;`, `&&`, `||`,
    `|`, `{`, `}` and a newline end a command. Enough to find the word `make`
    at the head of a command, or after `xvfb-run ...`, and its arguments.
    """
    joined = run.replace("\\\n", " ")
    commands: list[list[str]] = []
    for line in joined.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        current: list[str] = []
        for word in lexer:
            if word in {";", "&&", "||", "|", "{", "}", "&"}:
                if current:
                    commands.append(current)
                current = []
            else:
                current.append(word)
        if current:
            commands.append(current)
    return commands


def _make_calls(run: str) -> list[tuple[list[str], dict[str, str]]]:
    """
    Each `make` in a `run:`: its goals, and its `NAME=value` arguments.
    """
    calls: list[tuple[list[str], dict[str, str]]] = []
    for command in _commands(run):
        if "make" not in command or command[0] not in {"make", "xvfb-run"}:
            continue
        arguments = command[command.index("make") + 1 :]
        goals = [word for word in arguments if "=" not in word and not word.startswith("-")]
        variables = dict(word.split("=", 1) for word in arguments if "=" in word)
        calls.append((goals, variables))
    return calls


def _all_make_calls() -> list[tuple[list[str], dict[str, str]]]:
    return [call for run in _runs() for call in _make_calls(run)]


def _makefile_targets() -> set[str]:
    targets: set[str] = set()
    for line in _MAKEFILE.read_text(encoding="utf-8").splitlines():
        found = re.match(r"([A-Za-z][A-Za-z0-9_-]*)\s*:(?!=)", line)
        if found is not None:
            targets.add(found.group(1))
    return targets


def _makefile_names_variable(name: str) -> bool:
    """
    Whether the Makefile assigns `name` or reads it as `$(name)`.

    `IMSCRIBE_NO_TYPESET` is only ever read: it is imscribe's own switch, and the
    Makefile branches on it.
    """
    text = _MAKEFILE.read_text(encoding="utf-8")
    assigned = re.search(rf"^[ ]*(?:override\s+)?{re.escape(name)}\s*(?:\?=|:=|\+=|=)", text, re.M)
    return assigned is not None or f"$({name})" in text


# ---------------------------------------------------------------------------
# the reader itself


def test_the_reader_reads_the_shapes_the_workflow_uses() -> None:
    text = (
        "# a comment\n"
        "name: CI\n"
        "\n"
        "on:\n"
        "  push:\n"
        "    branches:\n"
        "      - main\n"
        "  pull_request:\n"
        "jobs:\n"
        "  one:\n"
        "    steps:\n"
        '      - name: "a: b"\n'
        "        run: |\n"
        "          first \\\n"
        "            second\n"
        "\n"
        "          third\n"
        "\n"
        "      - uses: actions/checkout@v4\n"
    )
    assert read_yaml(text) == {
        "name": "CI",
        "on": {"push": {"branches": ["main"]}, "pull_request": None},
        "jobs": {
            "one": {
                "steps": [
                    {"name": "a: b", "run": "first \\\n  second\n\nthird\n"},
                    {"uses": "actions/checkout@v4"},
                ],
            }
        },
    }


@pytest.mark.parametrize(
    "text",
    [
        "a: [1, 2]\n",
        "a: {b: c}\n",
        "a: &anchor b\n",
        "a: *alias\n",
        "a: !tag b\n",
        "a: >\n  folded\n",
        "a: |-\n  stripped\n",
        "a: b # a comment after a value\n",
        "a: b: c\n",
        "a: 'it''s'\n",
        'a: "an \\n escape"\n',
        "a:\tb\n",
        "a: b \n",
        "a: b\na: c\n",
        "a:\n  b: c\n   d: e\n",
        "  a: b\n",
        "a:\n  - b\n  c: d\n",
        "- a\n",
        "# only a comment\n",
    ],
)
def test_the_reader_refuses_what_it_would_have_to_guess_at(text: str) -> None:
    with pytest.raises(NotInTheSubset):
        read_yaml(text)


def test_the_reader_agrees_with_a_real_parser_when_there_is_one() -> None:
    """
    With PyYAML importable, its reading and this file's are the same structure.

    `./.venv` has none, and then this compares nothing and passes: a skip would
    change the suite's count for a check that cannot run there. PyYAML reads the
    bare key `on` as `True` and `false`/numbers as their values; both sides are
    brought to strings before comparing.
    """
    ours = _workflow()
    if importlib.util.find_spec("yaml") is None:
        return
    import yaml

    def strings(node: Any) -> Any:
        if isinstance(node, dict):
            return {
                ("on" if key is True else str(key)): strings(item) for key, item in node.items()
            }
        if isinstance(node, list):
            return [strings(item) for item in node]
        if isinstance(node, bool):
            return "true" if node else "false"
        return node if node is None else str(node)

    assert strings(yaml.safe_load(_CI.read_text(encoding="utf-8"))) == ours


# ---------------------------------------------------------------------------
# ci.yml


def test_the_workflow_runs_on_pushes_to_main_and_pull_requests_into_main_only() -> None:
    workflow = _workflow()
    assert workflow["on"] == {
        "push": {"branches": ["main"]},
        "pull_request": {"branches": ["main"]},
    }
    # Nothing is granted to the workflow but reading the repository, and no job
    # asks for more.
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in _job() and "environment" not in _job()
    assert "if" not in _job(), "a job that can be switched off is a gate that can be missed"
    assert workflow["concurrency"] == {
        "group": "ci-${{ github.workflow }}-${{ github.ref }}",
        "cancel-in-progress": "true",
    }


def test_the_job_runs_on_ubuntu_over_every_supported_python() -> None:
    job = _job()
    assert job["runs-on"].startswith("ubuntu-")
    assert job["strategy"] == {"fail-fast": "false", "matrix": {"python": SUPPORTED_PYTHONS}}
    assert _MATRIX_PYTHON in job["name"]
    # A job with no limit holds a runner for six hours when a window hangs.
    assert int(job["timeout-minutes"]) <= 60
    pythons = [
        step["with"]["python-version"]
        for step in _steps()
        if step.get("uses", "").startswith("actions/setup-python@")
    ]
    assert pythons == [_MATRIX_PYTHON]


def test_the_matrix_is_the_range_the_pinned_imtypeset_has_wheels_for() -> None:
    """
    pyproject.toml's marker on imtypeset is `python_version >= '3.11' and < '3.15'`,
    and requires-python is 3.11: the matrix is that range, no wider and no narrower.
    """
    text = (_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.11"' in text
    assert "python_version >= '3.11' and python_version < '3.15'" in text
    assert SUPPORTED_PYTHONS == [f"3.{minor}" for minor in range(11, 15)]


def test_bootstrap_hands_the_matrix_python_to_the_script_and_the_venv_is_checked() -> None:
    """
    `make bootstrap` cannot pass `--python`, and bootstrap.sh would otherwise pick
    the newest interpreter on PATH, which on a runner is its own python3.12 for
    the 3.11 leg. The step names the interpreter setup-python gave, and the step
    after it is red unless ./.venv is the version the leg asked for.
    """
    steps = _steps()
    names = [step["name"] for step in steps]
    bootstrap = next(step for step in steps if step.get("name", "").startswith("bootstrap.sh"))
    assert _commands(bootstrap["run"]) == [["./bootstrap.sh", "--python", "$(command -v python)"]]
    assert "--python)" in _BOOTSTRAP.read_text(encoding="utf-8")
    check = next(step for step in steps if step["name"] == "The venv is the matrix's Python")
    assert names.index(bootstrap["name"]) + 1 == names.index(check["name"])
    assert check["env"] == {"WANT": _MATRIX_PYTHON}
    assert "sys.version_info[:2]" in check["run"] and 'os.environ["WANT"]' in check["run"]


def test_the_venv_check_reads_the_version_the_way_the_matrix_writes_it() -> None:
    """
    The step's one-liner, run here: green for this interpreter's own version and
    red for another, so a leg cannot pass on the wrong Python.
    """
    step = next(s for s in _steps() if s["name"] == "The venv is the matrix's Python")
    words = shlex.split(step["run"].strip())
    assert words[:3] == [".venv/bin/python", "-P", "-c"]
    here = f"{sys.version_info[0]}.{sys.version_info[1]}"
    for want, code in ((here, 0), ("2.7", 1)):
        done = subprocess.run(
            [sys.executable, "-P", "-c", words[3]],
            env={**os.environ, "WANT": want},
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == code, (want, done.stderr)


def test_the_job_runs_the_legs_in_order() -> None:
    """
    Lint, types, the lock, then the suite twice: with the library, and with it
    switched off. The second is the leg `make check` does not have.
    """
    assert _all_make_calls() == [
        (["lint"], {}),
        (["typecheck"], {}),
        (["lock-gate"], {}),
        (["typeset-env"], {}),
        (["test"], {}),
        (["test"], {"IMSCRIBE_NO_TYPESET": "1"}),
    ]
    check = re.search(r"^check:\s*(.*?)\s+##", _MAKEFILE.read_text("utf-8"), re.MULTILINE)
    assert check is not None
    assert check.group(1).split() == ["lint", "typecheck", "lock-gate", "test"]


def test_every_make_target_the_workflow_names_is_a_target_of_the_makefile() -> None:
    targets = _makefile_targets()
    assert {"lint", "typecheck", "lock-gate", "test", "typeset-env"} <= targets  # the reading works
    for goals, _ in _all_make_calls():
        assert goals, "a `make` with no goal runs `help`"
        assert set(goals) <= targets, f"{sorted(set(goals) - targets)} is no target"


def test_every_variable_handed_to_make_is_one_the_makefile_uses() -> None:
    """
    A name the Makefile never reads is accepted by `make` without a word and
    changes nothing, which is how a workflow would go on running the wrong thing.
    """
    handed = {name for _, variables in _all_make_calls() for name in variables}
    assert handed == {"IMSCRIBE_NO_TYPESET"}
    for name in handed:
        assert _makefile_names_variable(name), f"make is handed {name}=, which the Makefile ignores"


def test_no_make_is_missed_by_the_reading() -> None:
    """
    Every command holding the word `make` is `make ...`, `xvfb-run ... make ...`
    (both read as calls), or the package install that names the package.
    """
    for run in _runs():
        holding = [command for command in _commands(run) if "make" in command]
        installs = [command for command in holding if command[:2] == ["sudo", "apt-get"]]
        assert len(holding) - len(installs) == len(_make_calls(run)), run
        assert all(command.count("make") == 1 for command in holding)


def test_the_suite_runs_under_the_display_the_makefile_gives_its_window_targets() -> None:
    """
    `make test` is not wrapped by the Makefile, so the workflow wraps it, with the
    24-bit screen XVFB_RUN names (an 8-bit one gets no OpenGL 3.3 core context).
    With DISPLAY set the Makefile's HEADLESS is 0 and nothing wraps twice.
    """
    makefile = _MAKEFILE.read_text(encoding="utf-8")
    declared = re.search(r"^XVFB_RUN \?= (.*)$", makefile, re.MULTILINE)
    assert declared is not None and "-screen 0 1600x1000x24" in declared.group(1)
    env = _workflow()["env"]
    assert env["LIBGL_ALWAYS_SOFTWARE"] == "1"
    assert env["GALLIUM_DRIVER"] == "llvmpipe"
    assert env["PYTEST_ADDOPTS"] == "-rfEs"  # short summary: failures, errors, skips
    suites = [run for run in _runs() if re.search(r"\bmake test\b", run)]
    assert len(suites) == 2
    for run in suites:
        words = _commands(run)[0]
        assert words[:4] == ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24"], run


def test_the_switched_off_leg_is_checked_to_be_switched_off_before_it_runs() -> None:
    """
    The switch makes imscribe's command line answer `not-installed` (exit 3), with
    imtypeset installed. A leg whose switch did nothing would be the first leg
    again under another name.
    """
    steps = _steps()
    names = [step["name"] for step in steps]
    guard = next(step for step in steps if step["name"].startswith("The switch keeps"))
    assert guard["env"] == {typesetter.DISABLE_VARIABLE: "1"}
    assert ".venv/bin/python -P -m imscribe.typesetter || code=$?" in guard["run"]
    assert 'test "$code" = 3' in guard["run"]
    assert typesetter.EXIT_CODES[typesetter.Kind.NOT_INSTALLED] == 3
    switched = next(name for name in names if name.startswith("make test IMSCRIBE_NO_TYPESET=1"))
    assert names.index(guard["name"]) + 1 == names.index(switched)
    # And the leg with the library names no switch anywhere, in a step or in the workflow.
    with_library = next(name for name in names if name.startswith("make test (the library"))
    first = names.index(with_library)
    loaded = next(step for step in steps if step["name"].startswith("Which imtypeset"))
    assert names.index(loaded["name"]) < first
    assert loaded["run"].rstrip().endswith("\n.venv/bin/python -P -m imscribe.typesetter")
    assert typesetter.DISABLE_VARIABLE not in _workflow().get("env", {})
    for step in steps[: names.index(guard["name"])]:
        assert typesetter.DISABLE_VARIABLE not in step.get("env", {}), step["name"]


def test_a_run_step_is_a_command_a_person_can_paste() -> None:
    """
    No workflow expression inside a `run:`; values arrive through `env:`.
    """
    for run in _runs():
        assert "${{" not in run, run


def test_a_step_either_runs_or_uses_an_action_and_is_named() -> None:
    for step in _steps():
        assert ("run" in step) != ("uses" in step), step
        assert "name" in step, step


def test_every_action_is_named_by_a_commit_and_says_which_version_it_is() -> None:
    """
    A tag can be moved. One action, one commit, from the list above, and one of
    the two lines above each `uses` says the version the commit was read as,
    because a hash alone tells a reader nothing.
    """
    lines = _CI.read_text(encoding="utf-8").splitlines()
    used: dict[str, str] = {}
    for at, line in enumerate(lines):
        found = re.fullmatch(r"\s+uses: (\S+)@(\S+)", line)
        if found is None:
            continue
        name, commit = found.groups()
        assert re.fullmatch(r"[0-9a-f]{40}", commit), line
        used[name] = commit
        above = lines[at - 2 : at]
        assert any(re.fullmatch(r"\s+# v\d+\.\d+\.\d+", one) for one in above), above
    assert used == ACTIONS
    for step in _steps():
        if "uses" in step:
            assert step["uses"].split("@")[0] in ACTIONS, step
    # No cache of any kind: setup-python's `cache:` and an action for one are both absent.
    assert "actions/cache" not in _live_text()


def test_setup_python_is_given_no_cache() -> None:
    """
    bootstrap.sh installs with uv when it is on PATH, which never writes pip's cache
    directory; whether setup-python's post step tolerates that cannot be checked
    offline, so it is not asked to cache.
    """
    for step in _steps():
        if step.get("uses", "").startswith("actions/setup-python@"):
            assert set(step["with"]) == {"python-version"}, step


_ALIVE = "!cancelled()"
_AFTER_THE_VENV = "steps.venv.outcome == 'success'"


def _legs() -> list[dict[str, Any]]:
    """
    The steps after the venv check: the legs that must run whatever the others did.
    """
    steps = _steps()
    at = next(i for i, step in enumerate(steps) if step.get("id") == "venv")
    return steps[at + 1 :]


def test_every_leg_after_the_venv_check_runs_when_another_leg_is_red() -> None:
    """
    A step without `if:` is `if: success()` and is skipped behind a red step, so
    a red lint would hide typecheck, lock-gate and both suites. Each leg says it
    runs unless the run was cancelled, once the venv check passed.
    """
    steps = _steps()
    names = [step["name"] for step in steps]
    venv = next(step for step in steps if step.get("id") == "venv")
    assert venv["name"] == "The venv is the matrix's Python"
    assert "if" not in venv, "the check runs only when bootstrap passed"
    assert (
        names.index(venv["name"])
        == names.index(
            next(step["name"] for step in steps if step["name"].startswith("bootstrap.sh"))
        )
        + 1
    )
    legs = _legs()
    assert [leg["name"].split(" ")[0] for leg in legs] == [
        "merman,",
        "make",
        "make",
        "make",
        "Which",
        "make",
        "The",
        "make",
    ]
    ids = [step["id"] for step in steps if "id" in step]
    assert len(ids) == len(set(ids)) and set(ids) == {"venv", "typeset", "switch"}
    for leg in legs:
        condition = leg.get("if")
        assert condition is not None, f"{leg['name']!r} would be skipped behind a red step"
        terms = [term.strip() for term in condition.split("&&")]
        assert terms[0] == _ALIVE and terms[1] == _AFTER_THE_VENV, leg["name"]
        for term in terms[2:]:
            found = re.fullmatch(r"steps\.(\w+)\.outcome == 'success'", term)
            assert found is not None and found.group(1) in ids, (leg["name"], term)


_MERMAN_STEP = "merman, at the version the repository pins, imports from the venv"


def _merman_code() -> str:
    step = next(s for s in _steps() if s["name"] == _MERMAN_STEP)
    words = shlex.split(step["run"].strip())
    assert words[:3] == [".venv/bin/python", "-P", "-c"] and len(words) == 4
    return words[3]


def test_the_merman_step_follows_the_venv_check_and_reads_the_repositorys_pin() -> None:
    """
    bootstrap.sh only warns when merman does not install, so the step is what
    turns that into a red leg. It runs where the other legs do, straight after
    the venv check, and the version it compares against is read from
    `pptmstr.figures.mermaid.REQUIREMENT`: no second copy of it in ci.yml.
    """
    steps = _steps()
    names = [step["name"] for step in steps]
    assert names.index(_MERMAN_STEP) == names.index("The venv is the matrix's Python") + 1
    step = steps[names.index(_MERMAN_STEP)]
    assert step["if"] == f"{_ALIVE} && {_AFTER_THE_VENV}"
    assert "env" not in step and "id" not in step
    code = _merman_code()
    assert "REQUIREMENT" in code and "DISTRIBUTION" in code
    assert not re.search(r"\d+\.\d+\.\d+", _live_text()), "a version is spelled in ci.yml"
    # The pin it reads is the one bootstrap.sh and pyproject.toml spell.
    from pptmstr.figures import mermaid

    assert f'MERMAID_REQUIREMENT="{mermaid.REQUIREMENT}"' in _BOOTSTRAP.read_text("utf-8")
    assert mermaid.REQUIREMENT == "merman==" + mermaid.REQUIREMENT.partition("==")[2]
    assert mermaid.DISTRIBUTION == "merman"


def _stand_in(root: Path, version: str, imports: bool) -> None:
    """
    A `merman` of this version on a path that comes before site-packages, whether
    or not it imports, so the step is run against each case without the real one.
    """
    (root / "merman").mkdir()
    body = "" if imports else "raise ImportError('no wheel for this platform')\n"
    (root / "merman" / "__init__.py").write_text(body, encoding="utf-8")
    info = root / f"merman-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: merman\nVersion: {version}\n", encoding="utf-8"
    )


@pytest.mark.parametrize(
    ("version", "imports", "code"),
    [("pinned", True, 0), ("0.0.1", True, 1), ("pinned", False, 1)],
    ids=["the pinned version imports", "another version", "the import fails"],
)
def test_the_merman_step_is_red_unless_the_pinned_version_imports(
    tmp_path: Path, version: str, imports: bool, code: int
) -> None:
    from pptmstr.figures import mermaid

    if version == "pinned":
        version = mermaid.REQUIREMENT.partition("==")[2]
    _stand_in(tmp_path, version, imports)
    done = subprocess.run(
        [sys.executable, "-P", "-c", _merman_code()],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == code, done.stderr
    if code and imports:
        assert version in done.stderr and mermaid.REQUIREMENT.partition("==")[2] in done.stderr


def test_each_suite_runs_only_after_the_guard_for_its_library_passed() -> None:
    """
    `make test` needs the typeset step (the library loads with nothing set), and
    `make test IMSCRIBE_NO_TYPESET=1` needs the switch step (imscribe answers 3),
    so a suite never runs against the library it was not meant for. The guard
    before a suite is the one named, and it runs earlier in the job.
    """
    steps = _steps()
    names = [step["name"] for step in steps]
    wanted = {"make test (the library": "typeset", "make test IMSCRIBE_NO_TYPESET=1": "switch"}
    for prefix, guard in wanted.items():
        suite = next(step for step in steps if step["name"].startswith(prefix))
        assert f"steps.{guard}.outcome == 'success'" in suite["if"], suite["name"]
        guarded = next(step for step in steps if step.get("id") == guard)
        assert names.index(guarded["name"]) < names.index(suite["name"])
    for leg in _legs():
        if not leg["name"].startswith("make test"):
            assert leg["if"].count("&&") == 1, f"{leg['name']!r} waits on more than the venv"


def test_the_checkout_leaves_no_token_behind() -> None:
    checkouts = [s for s in _steps() if s.get("uses", "").startswith("actions/checkout@")]
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["persist-credentials"] == "false"


def test_nothing_in_the_workflow_publishes_deploys_or_reads_a_secret() -> None:
    """
    Read from the file's live lines: the header says what the file does not do.
    """
    live = _live_text().lower()
    for word in (
        "publish",
        "deploy",
        "pypi",
        "twine",
        "upload",
        "release",
        "secrets.",
        "id-token",
        "gh-action",
        "environment:",
        "workflow_dispatch",
        "workflow_run",
        "tags:",
    ):
        assert word not in live, word
    assert ".venv/bin/python -m pip" not in live and "pip install" not in live


def _header_paragraph(heading: str) -> str:
    """
    The header's comment paragraph that starts `# <heading>`, as one line of text.

    A paragraph runs to the next comment line with nothing after the `#`; the
    header is the comment lines before the first line that is not one.
    """
    header: list[str] = []
    for line in _CI.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#"):
            break
        header.append(line[1:].strip())
    for at, line in enumerate(header):
        if line.startswith(heading):
            end = next((i for i in range(at, len(header)) if header[i] == ""), len(header))
            return " ".join(header[at:end])
    return ""


def test_the_header_says_what_has_not_run_on_a_runner() -> None:
    """
    The header keeps an account of what a runner has not confirmed, under the
    heading `NOT confirmed:`, and the account is about a runner. Deleting it, or
    emptying it, is the edit this fails on; its wording is free.
    """
    unconfirmed = _header_paragraph("NOT confirmed:")
    assert len(unconfirmed.split()) > 20, "the header has no account of what has not run"
    assert "runner" in unconfirmed
    text = _CI.read_text(encoding="utf-8")
    assert "release.yml" in text, "the header says where the commits were copied from"
