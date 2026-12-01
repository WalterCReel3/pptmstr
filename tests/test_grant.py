"""
A grant runs outside the sandbox with nobody reading the run. These tests hold
`pptmstr.grant` to what that depends on: the program and the working directory
are never inside a directory the session can write, a value fills exactly one
argument and can never become an option, and every R2 refusal fires on the input
it names.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from pptmstr import grant
from pptmstr.grant import Fixed, Grant, Hole, Refused, Template

SESSION = "/work/proj"
HOME = "/home/op"
WRITABLE = ("/tmp/claude", "/work/proj/.venv")


Which = Callable[[str], str | None]
Realpath = Callable[[str], str]


def _which(table: dict[str, str]) -> Which:
    return lambda name: table.get(name)


def _realpath(links: dict[str, str] | None = None) -> Realpath:
    table = links or {}
    return lambda p: table.get(p, p)


def _resolve(
    line: str,
    *,
    which: Which | None = None,
    realpath: Realpath | None = None,
    session: str = SESSION,
    writable: tuple[str, ...] = WRITABLE,
) -> Grant | Refused:
    template = grant.parse(line)
    assert isinstance(template, Template), template
    return grant.resolve(
        template,
        session_dir=session,
        writable=writable,
        home=HOME,
        which=which or _which({"gh": "/usr/bin/gh"}),
        realpath=realpath or _realpath(),
    )


def _granted(line: str, **kw: Any) -> Grant:
    g = _resolve(line, **kw)
    assert isinstance(g, Grant), g
    return g


# -- the record's examples parse and run as written --------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "gh pr view {number} --repo acme/api --json state,headRefOid,mergedAt",
        "gh pr diff {number} --repo acme/api",
        "gh pr checks {number} --repo acme/api",
        "gh run view {run} --repo acme/api --log-failed",
    ],
)
def test_the_records_gh_templates_are_granted(line: str) -> None:
    _granted(line)


def test_a_profile_entry_is_kept_as_environment_and_not_as_an_argument() -> None:
    g = _granted(
        "AWS_PROFILE=ro-infra aws ec2 describe-instances --instance-ids {id}",
        which=_which({"aws": "/usr/bin/aws"}),
    )
    assert g.template.env == (("AWS_PROFILE", "ro-infra"),)
    assert g.argv({"id": "i-123"}) == (
        "/usr/bin/aws",
        "ec2",
        "describe-instances",
        "--instance-ids",
        "i-123",
    )


def test_argv_is_the_template_with_each_hole_one_argument() -> None:
    g = _granted("gh pr view {number} --repo acme/api --json state")
    assert g.argv({"number": "15109"}) == (
        "/usr/bin/gh",
        "pr",
        "view",
        "15109",
        "--repo",
        "acme/api",
        "--json",
        "state",
    )


# -- a value cannot become an option or more than one argument ---------------------


@pytest.mark.parametrize("value", ["-x", "--output=f", "--upload-pack=sh"])
def test_a_value_beginning_with_a_dash_is_refused(value: str) -> None:
    # A pattern that admits '-' anywhere still never lets a value lead with one.
    g = _granted("gh pr view {number:[a-z0-9=-]{1,40}} --repo acme/api")
    assert isinstance(g.argv({"number": value}), Refused)


@pytest.mark.parametrize("value", ["1 --web", "1\t2", "1;rm", "", "a" * 201, "1\n2"])
def test_a_value_outside_the_default_pattern_is_refused(value: str) -> None:
    g = _granted("gh pr view {number} --repo acme/api")
    assert isinstance(g.argv({"number": value}), Refused)


def test_missing_and_unknown_values_are_refused_and_named() -> None:
    g = _granted("gh pr view {number} --repo acme/api")
    missing = g.argv({})
    extra = g.argv({"number": "1", "repo": "x"})
    assert isinstance(missing, Refused) and "number" in missing.reason
    assert isinstance(extra, Refused) and "repo" in extra.reason


def test_an_embedded_hole_after_an_equals_fills_part_of_one_argument() -> None:
    g = _granted("gh pr list --repo={repo}")
    assert g.argv({"repo": "acme/api"}) == ("/usr/bin/gh", "pr", "list", "--repo=acme/api")


# -- R2: refused at grant time -----------------------------------------------------


@pytest.mark.parametrize(
    ("line", "says"),
    [
        ("./gh pr view {n}", "relative"),
        ("bin/gh pr view {n}", "relative"),
        ("git -c core.pager=sh log", "option ahead"),
        ("python3 -I -c print(1)", "option ahead"),
        ("gh {sub} {n}", "subcommand"),
        ("{prog} pr view", "program"),
        ("gh pr list --repo={r:[a-z=/]{1,40}}", "admits '='"),
        ("gh pr list -{flag}", "option's name"),
        ("gh pr list --{flag}", "option's name"),
        ("gh pr view {n} {n}", "twice"),
        ("gh pr view {a}{b}", "side by side"),
        ("gh pr view {N}", "no name"),
        ("gh pr view {n:\\d+}", "pattern"),
        ("gh pr view {n:[^a]{1,4}}", "class"),
        ("gh pr view {n:[a-z]{0,4}}", "1 <= m"),
        ("gh pr view {n:[a-z]{1,4000}}", "1 <= m"),
        ("gh pr view {n:[z-a]{1,4}}", "backwards"),
        ("gh pr view x}", "outside a hole"),
        ("gh pr view {n}\x00", "control"),
        ("AWS_PROFILE={p} aws s3 ls", "environment"),
        ("AWS_PROFILE=x", "no program"),
        ("", "no program"),
    ],
)
def test_a_line_r2_refuses_is_refused_for_its_reason(line: str, says: str) -> None:
    refused = grant.parse(line)
    assert isinstance(refused, Refused)
    assert says in refused.reason


@pytest.mark.parametrize("source", ["[ a]{1,4}", "[\x7f]{1,4}", "[a\t]{1,4}"])
def test_a_pattern_admitting_a_space_or_unprintable_is_refused(source: str) -> None:
    assert isinstance(grant.parse_pattern(source), Refused)


def test_a_default_pattern_hole_after_equals_is_accepted_as_r2_writes_it() -> None:
    # R2 refuses `--repo={r}` "unless its pattern excludes =", and the default
    # pattern does exclude it.
    assert "=" not in grant.parse_pattern(grant.DEFAULT_PATTERN).chars  # type: ignore[union-attr]
    assert isinstance(grant.parse("gh pr list --repo={r}"), Template)


def test_more_than_twelve_templates_are_refused_whole() -> None:
    lines = [f"gh pr view {{n}} --repo acme/r{i}" for i in range(grant.MAX_TEMPLATES)]
    assert isinstance(grant.parse_all(lines), tuple)
    assert isinstance(grant.parse_all([*lines, "gh pr diff {n} --repo acme/x"]), Refused)


def test_one_bad_line_refuses_the_set_and_says_which() -> None:
    refused = grant.parse_all(["gh pr view {n} --repo a/b", "", "./x run"])
    assert isinstance(refused, Refused) and refused.reason.startswith("line 3:")


# -- the program and working directory are never session-writable ------------------


def test_a_program_in_the_session_directory_is_refused() -> None:
    assert isinstance(_resolve("/work/proj/bin/tool status"), Refused)


def test_a_bare_name_that_path_finds_in_a_writable_directory_is_refused() -> None:
    which = _which({"pytest": "/work/proj/.venv/bin/pytest"})
    assert isinstance(_resolve("pytest run", which=which), Refused)


def test_a_symlink_outside_that_points_into_the_session_is_refused() -> None:
    # /usr/local/bin/gh is outside every writable directory by its spelling; it
    # is the file it resolves to that runs.
    which = _which({"gh": "/usr/local/bin/gh"})
    realpath = _realpath({"/usr/local/bin/gh": "/work/proj/tools/gh"})
    refused = _resolve("gh pr view {n}", which=which, realpath=realpath)
    assert isinstance(refused, Refused) and "/work/proj" in refused.reason


def test_a_session_directory_reached_by_a_symlink_is_writable_under_both_names() -> None:
    realpath = _realpath({"/link/proj": "/work/proj"})
    refused = _resolve("/work/proj/tool run", session="/link/proj", realpath=realpath)
    assert isinstance(refused, Refused)


def test_a_writable_directory_beside_the_session_is_honoured() -> None:
    assert isinstance(_resolve("/tmp/claude/gh pr view {n}"), Refused)


def test_a_program_merely_sharing_a_prefix_with_a_writable_directory_is_granted() -> None:
    # /work/project is not inside /work/proj.
    assert isinstance(_resolve("/work/project/gh pr view {n}"), Grant)


def test_a_session_launched_in_home_gets_no_grants() -> None:
    refused = _resolve("gh pr view {n}", session=HOME)
    assert isinstance(refused, Refused) and "home" in refused.reason


def test_a_program_not_on_path_is_refused() -> None:
    assert isinstance(_resolve("gh pr view {n}", which=_which({})), Refused)


def test_the_resolved_path_is_what_runs() -> None:
    which = _which({"gh": "/usr/local/bin/gh"})
    realpath = _realpath({"/usr/local/bin/gh": "/opt/gh/2.98/bin/gh"})
    g = _granted("gh pr view {n}", which=which, realpath=realpath)
    assert g.program == "/opt/gh/2.98/bin/gh"
    assert g.argv({"n": "1"})[0] == "/opt/gh/2.98/bin/gh"  # type: ignore[index]


@pytest.mark.parametrize("cwd", ["/work/proj/empty", "/tmp/claude/x", "relative/dir", SESSION])
def test_a_working_directory_the_session_can_write_is_refused(cwd: str) -> None:
    refused = grant.refuse_workdir(
        cwd, session_dir=SESSION, writable=WRITABLE, realpath=_realpath()
    )
    assert isinstance(refused, Refused)


def test_a_working_directory_that_resolves_into_the_session_is_refused() -> None:
    realpath = _realpath({"/records/s1/empty": "/work/proj/empty"})
    refused = grant.refuse_workdir(
        "/records/s1/empty", session_dir=SESSION, writable=WRITABLE, realpath=realpath
    )
    assert isinstance(refused, Refused)


def test_a_records_directory_outside_the_session_is_an_accepted_working_directory() -> None:
    assert (
        grant.refuse_workdir(
            "/home/op/.config/pptmstr/sessions/s1/grant-cwd",
            session_dir=SESSION,
            writable=WRITABLE,
            realpath=_realpath(),
        )
        is None
    )


# -- the parsed value says what was typed ------------------------------------------


def test_an_embedded_hole_is_a_fixed_piece_then_a_hole() -> None:
    template = grant.parse("gh pr list --repo={repo}")
    assert isinstance(template, Template)
    piece_fixed, piece_hole = template.args[2]
    assert piece_fixed == Fixed("--repo=")
    assert isinstance(piece_hole, Hole) and piece_hole.name == "repo"


def test_a_custom_pattern_is_parsed_into_its_characters_and_bounds() -> None:
    template = grant.parse("gh run view {run:[0-9]{1,20}} --repo a/b")
    assert isinstance(template, Template)
    (hole,) = template.holes
    assert hole.pattern.chars == frozenset("0123456789")
    assert (hole.pattern.low, hole.pattern.high) == (1, 20)
