"""
The built-in presets run outside the sandbox with nobody reading the run, as a
typed grant does. These tests hold `pptmstr.grantpresets` to what that depends
on: a ``gh`` preset is a typed line in every respect but who typed it, the
repository the operator types cannot open a hole or an option, the dependency
check's leading option is granted to its own vector and to no typed line, its
interpreter is never a virtual environment's, and its script never imports a
module it reports on.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from pptmstr import grant, grantpresets
from pptmstr.grant import Fixed, Grant, Hole, Refused, Template

SESSION = "/work/proj"
HOME = "/home/op"
INTERPRETER = "/usr/bin/python3"


def _pattern(source: str) -> grant.Pattern:
    parsed = grant.parse_pattern(source)
    assert isinstance(parsed, grant.Pattern)
    return parsed


def _preset(key: str) -> grantpresets.Preset:
    return grantpresets.BY_KEY[key]


def _gh_keys() -> list[str]:
    return [p.key for p in grantpresets.PRESETS if p.needs_repo]


def _built(key: str, repo: str = "acme/api") -> Template:
    built = grantpresets.template(_preset(key), repo=repo, interpreter=INTERPRETER)
    assert isinstance(built, Template), built
    return built


def _resolve(template: Template, *, writable: tuple[str, ...] = ("/tmp",)) -> Grant | Refused:
    return grant.resolve(
        template,
        session_dir=SESSION,
        writable=writable,
        home=HOME,
        which={"gh": "/usr/bin/gh"}.get,
        realpath=lambda p: p,
    )


def test_the_offered_presets_are_the_four_gh_reads_and_the_dependency_check() -> None:
    assert [p.key for p in grantpresets.PRESETS] == [
        "gh-pr-view",
        "gh-pr-diff",
        "gh-pr-checks",
        "gh-run-view",
        grantpresets.INTERPRETER_KEY,
    ]
    assert set(grantpresets.BY_KEY) == {p.key for p in grantpresets.PRESETS}


@pytest.mark.parametrize("key", _gh_keys())
def test_a_gh_preset_is_exactly_the_line_a_typed_grant_would_be(key: str) -> None:
    """
    Built through ``grant.parse``, so every R2 refusal a typed line meets was
    asked of it, and its line reads back to the same template.
    """
    built = _built(key)
    assert grant.parse(built.line) == built
    assert "--repo" in built.line and "acme/api" in built.line
    assert not grantpresets.is_builtin(built)
    resolved = _resolve(built)
    assert isinstance(resolved, Grant) and resolved.program == "/usr/bin/gh"


@pytest.mark.parametrize("key", _gh_keys())
def test_the_agent_fills_only_the_number(key: str) -> None:
    (hole,) = _built(key).holes
    resolved = _resolve(_built(key))
    assert isinstance(resolved, Grant)
    assert isinstance(resolved.argv({hole.name: "15109"}), tuple)
    for bad in ("acme/other", "1 2", "-1", "12a"):
        assert isinstance(resolved.argv({hole.name: bad}), Refused), bad


def test_the_measured_gh_reads_say_what_was_not_measured() -> None:
    said = {p.key: p.description for p in grantpresets.PRESETS}
    assert "not measured on an open one" in said["gh-pr-checks"]
    assert "fork" in said["gh-pr-diff"]
    assert "log still exists" in said["gh-run-view"]


@pytest.mark.parametrize(
    "repo",
    [
        "",
        "acme",
        "acme/api/x",
        "-acme/api",
        "acme/-api",
        "acme/api {x}",
        "acme/{x}",
        "a/b\nc",
        "a=b/c",
    ],
)
def test_a_repository_that_is_not_owner_slash_name_is_refused(repo: str) -> None:
    built = grantpresets.template(_preset("gh-pr-view"), repo=repo, interpreter=INTERPRETER)
    assert isinstance(built, Refused), repo


def test_the_dependency_check_is_its_own_vector_with_one_hole() -> None:
    built = grantpresets.template(
        _preset(grantpresets.INTERPRETER_KEY), repo="", interpreter=INTERPRETER
    )
    assert isinstance(built, Template)
    assert built.program == INTERPRETER
    assert built.args == grantpresets.INTERPRETER_ARGS
    assert built.args[:2] == ((Fixed("-I"),), (Fixed("-c"),))
    assert [h.name for h in built.holes] == ["modules"]
    assert grantpresets.is_builtin(built)


def test_the_same_vector_typed_is_still_refused() -> None:
    """
    The exemption is the source's vector's, not the shape's: a line typed with
    the interpreter's leading option is refused as any typed line is, and so is
    the preset's own line read back.
    """
    typed = grant.parse("/usr/bin/python3 -I -c x {modules}")
    assert isinstance(typed, Refused) and "option ahead of any subcommand" in typed.reason
    built = _built(grantpresets.INTERPRETER_KEY)
    assert isinstance(grant.parse(built.line), Refused)


@pytest.mark.parametrize(
    "other",
    [
        Template("x", (), INTERPRETER, (*grantpresets.INTERPRETER_ARGS[:2], (Fixed("print(1)"),))),
        Template(
            "x",
            (),
            INTERPRETER,
            (
                *grantpresets.INTERPRETER_ARGS[:3],
                (Hole("modules", _pattern(grant.DEFAULT_PATTERN)),),
            ),
        ),
        Template("x", (("PYTHONPATH", "/work/proj"),), INTERPRETER, grantpresets.INTERPRETER_ARGS),
        Template("x", (), "python3", grantpresets.INTERPRETER_ARGS),
    ],
    ids=["another-script", "a-wider-hole", "an-environment", "a-bare-program"],
)
def test_no_other_vector_shares_the_exemption(other: Template) -> None:
    assert not grantpresets.is_builtin(other)


def test_the_modules_hole_admits_names_and_commas_and_no_dot() -> None:
    """
    No '.': ``find_spec`` of a dotted name imports the parent package, which
    runs its code in a run nobody reads.
    """
    resolved = _resolve(_built(grantpresets.INTERPRETER_KEY))
    assert isinstance(resolved, Grant)
    ran = resolved.argv({"modules": "yaml,markdown,_ssl"})
    assert isinstance(ran, tuple) and ran[-1] == "yaml,markdown,_ssl"
    for bad in ("os.path", "a b", "-m", "a;b", ""):
        assert isinstance(resolved.argv({"modules": bad}), Refused), bad


def test_the_interpreter_is_refused_where_the_session_can_write() -> None:
    built = grantpresets.template(
        _preset(grantpresets.INTERPRETER_KEY), repo="", interpreter="/work/proj/bin/python3"
    )
    assert isinstance(built, Template)
    assert isinstance(_resolve(built), Refused)


def test_the_interpreter_is_looked_up_on_the_system_path_only() -> None:
    asked: list[tuple[str, str]] = []

    def which(name: str, path: str) -> str | None:
        asked.append((name, path))
        return "/usr/bin/python3"

    found = grantpresets.system_interpreter(
        which=which, realpath=lambda p: p, exists=lambda p: False
    )
    assert found == "/usr/bin/python3"
    assert asked == [("python3", grantpresets.SYSTEM_PATH)]
    assert ".venv" not in grantpresets.SYSTEM_PATH


@pytest.mark.parametrize("marker", ["/opt/env/bin/pyvenv.cfg", "/opt/env/pyvenv.cfg"])
def test_a_virtual_environments_interpreter_is_refused(marker: str) -> None:
    found = grantpresets.system_interpreter(
        which=lambda name, path: "/usr/bin/python3",
        realpath=lambda p: "/opt/env/bin/python3",
        exists=lambda p: p == marker,
    )
    assert isinstance(found, Refused) and "virtual environment" in found.reason


def test_no_interpreter_is_a_refusal_and_not_an_absence() -> None:
    found = grantpresets.system_interpreter(
        which=lambda name, path: None, realpath=lambda p: p, exists=lambda p: False
    )
    assert isinstance(found, Refused)
    built = grantpresets.template(_preset(grantpresets.INTERPRETER_KEY), repo="", interpreter=found)
    assert built == found


def _run_script(modules: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", grantpresets.SCRIPT, modules],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_script_reports_found_and_not_found_with_versions() -> None:
    ran = _run_script("json,surely_not_a_module_x,,pytest")
    assert ran.returncode == 0, ran.stderr
    lines = ran.stdout.splitlines()
    assert lines[0].startswith("python ")
    assert "json found" in lines
    assert "surely_not_a_module_x not found" in lines
    assert any(line.startswith("pytest found pytest==") for line in lines)


def test_the_script_never_imports_what_it_reports_on() -> None:
    """``this`` prints the Zen of Python when imported, and only then."""
    ran = _run_script("this")
    assert ran.returncode == 0, ran.stderr
    assert "this found" in ran.stdout
    assert "Beautiful is better than ugly" not in ran.stdout


def test_the_docstring_says_presets_are_not_immune_to_o4() -> None:
    doc = grantpresets.__doc__ or ""
    assert "O4" in doc and "can edit this file" in doc
