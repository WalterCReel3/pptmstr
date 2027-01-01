"""
The shipped skill ``pptmstr-worktrees``: it is in the plugin directory, its
frontmatter has the shape ``pptmstr-figures``' has, the gate admits it as a shipped
skill, and the git it tells a lead to run does what it says from a linked worktree.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from pptmstr import plugins

SLUG = "pptmstr-worktrees"
HERE = Path(__file__).resolve().parent.parent


def _skill(name: str) -> Path:
    return plugins.root() / "skills" / name / "SKILL.md"


def _frontmatter(path: Path) -> dict[str, str]:
    """
    The ``key: value`` lines between the opening and closing ``---``. The CLI reads
    this as YAML; these skills keep it to one plain scalar per line, which this
    reads without a YAML library.
    """
    text = path.read_text()
    assert text.startswith("---\n"), path
    head, sep, _ = text[4:].partition("\n---\n")
    assert sep, f"{path} has no closing ---"
    fields: dict[str, str] = {}
    for line in head.splitlines():
        key, colon, value = line.partition(": ")
        assert colon and key.isidentifier() and value.strip(), line
        assert key not in fields, key
        fields[key] = value
    return fields


def test_the_skill_ships_in_the_plugin_directory() -> None:
    assert _skill(SLUG).is_file()


def test_its_frontmatter_parses_and_matches_figures() -> None:
    mine = _frontmatter(_skill(SLUG))
    assert set(mine) == set(_frontmatter(_skill(plugins.FIGURES))) == {"name", "description"}
    assert mine["name"] == SLUG
    assert ": " not in mine["description"], "': ' inside a plain YAML scalar fails to parse"


def test_the_gate_admits_it_as_a_shipped_skill() -> None:
    assert plugins.WORKTREES == SLUG
    assert f"{plugins.NAME}:{SLUG}" in plugins.SKILLS


@pytest.mark.parametrize("name", sorted(plugins.SKILLS))
def test_no_shipped_skill_runs_a_command_as_it_loads(name: str) -> None:
    """
    A ``!`command``` line runs when the CLI loads a skill, and the gate admits every
    shipped skill on every rung (``gate.classify._shipped_skill``), so none carries
    one.
    """
    text = _skill(name.removeprefix(f"{plugins.NAME}:")).read_text()
    assert "!`" not in text


def test_it_never_names_the_git_directory() -> None:
    """
    ``.git/info/exclude`` appears only in the sentence forbidding it: in a linked
    worktree ``.git`` is a file.
    """
    text = _skill(SLUG).read_text()
    assert "git rev-parse --git-path info/exclude" in text
    assert (
        text.count(".git/info/exclude")
        == text.count("Never write the literal `.git/info/exclude`")
        == 1
    )


def test_it_says_writing_the_exclude_file_is_unmeasured_and_what_to_do_if_it_fails() -> None:
    """
    The exclude file is in the common git directory, outside a linked worktree's
    own tree; only ``test -w`` has been run against it from a sandbox. The caveat
    sits beside the step it qualifies.
    """
    text = _skill(SLUG).read_text()
    lines = text.splitlines()
    (step,) = [i for i, line in enumerate(lines) if "--git-path info/exclude" in line]
    caveat = lines[step + 1]
    assert "checked by `test -w` only: no append to it has been tried" in caveat
    assert "If the append fails" in caveat
    assert "a directory the repository already ignores (`git check-ignore -q <dir>/`" in caveat


def test_a_requested_lead_is_not_sent_to_request_session() -> None:
    text = _skill(SLUG).read_text()
    _, _, tail = text.partition("## When to use request_session instead")
    assert "A session started from a request cannot call `request_session`" in tail


# -- the git it prescribes, from a linked worktree ---------------------------------


@pytest.fixture
def git_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    """
    No operator configuration and no inherited ``GIT_*`` reach these runs, and the
    repositories are outside this checkout.
    """
    assert not tmp_path.is_relative_to(HERE)
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    env = dict(os.environ)
    env.update(
        LC_ALL="C",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    return env


def _git(env: dict[str, str], cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=True
    )
    return done.stdout.strip()


def test_the_exclude_steps_work_from_a_linked_worktree(
    git_env: dict[str, str], tmp_path: Path
) -> None:
    """
    The session's checkout is itself a linked worktree. The exclude file named by
    ``--git-path`` hides ``.worktrees/`` in that checkout and in the main one, and
    the feature worktree is made and removed with the lead's own git.
    """
    main = tmp_path / "main"
    main.mkdir()
    _git(git_env, main, "init", "-q", "-b", "trunk")
    (main / "f").write_text("x\n")
    _git(git_env, main, "add", "f")
    _git(git_env, main, "commit", "-q", "-m", "f")
    session = tmp_path / "session"
    _git(git_env, main, "worktree", "add", "-q", "-b", "session", str(session))
    assert (session / ".git").is_file()

    exclude = session / _git(git_env, session, "rev-parse", "--git-path", "info/exclude")
    assert exclude.resolve() == (main / ".git" / "info" / "exclude").resolve()
    with exclude.open("a") as handle:
        handle.write(".worktrees/\n")

    _git(git_env, session, "worktree", "add", "-q", ".worktrees/feat-a", "-b", "feat-a")
    assert (session / ".worktrees" / "feat-a" / "f").is_file()
    assert _git(git_env, session, "status", "--porcelain") == ""
    (main / ".worktrees").mkdir()
    (main / ".worktrees" / "stray").write_text("x\n")
    assert _git(git_env, main, "status", "--porcelain") == ""

    _git(git_env, session, "worktree", "remove", ".worktrees/feat-a")
    _git(git_env, session, "branch", "-d", "feat-a")
    assert not (session / ".worktrees" / "feat-a").exists()


def test_the_clone_fallback_commits_in_the_clone_and_fetches_the_branch_back(
    git_env: dict[str, str], tmp_path: Path
) -> None:
    """
    When ``git worktree add`` is refused the skill has the lead clone into
    ``.worktrees/<slug>``, commit there and fetch the branch back. The clone is
    hidden by the same exclude file, and the fetch leaves the checked-out tree alone.
    """
    text = _skill(SLUG).read_text()
    _, _, tail = text.partition("## When `git worktree add` is refused")
    section, _, _ = tail.partition("\n## ")
    for step in (
        "`git clone . .worktrees/<slug>`",
        "`git -C .worktrees/<slug> switch -c <branch>`",
        "`git fetch .worktrees/<slug> <branch>:<branch>`",
        "`rm -r .worktrees/<slug>`",
    ):
        assert step in section

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(git_env, repo, "init", "-q", "-b", "trunk")
    (repo / "f").write_text("x\n")
    _git(git_env, repo, "add", "f")
    _git(git_env, repo, "commit", "-q", "-m", "f")
    exclude = repo / _git(git_env, repo, "rev-parse", "--git-path", "info/exclude")
    with exclude.open("a") as handle:
        handle.write(".worktrees/\n")

    _git(git_env, repo, "clone", "-q", ".", ".worktrees/feat-a")
    clone = repo / ".worktrees" / "feat-a"
    _git(git_env, repo, "-C", ".worktrees/feat-a", "switch", "-q", "-c", "feat-a")
    (clone / "g").write_text("y\n")
    _git(git_env, clone, "add", "g")
    _git(git_env, clone, "commit", "-q", "-m", "g")
    assert _git(git_env, repo, "status", "--porcelain") == ""

    _git(git_env, repo, "fetch", "-q", ".worktrees/feat-a", "feat-a:feat-a")
    assert _git(git_env, repo, "rev-parse", "feat-a") == _git(git_env, clone, "rev-parse", "HEAD")
    assert _git(git_env, repo, "branch", "--show-current") == "trunk"
    assert not (repo / "g").exists()

    shutil.rmtree(clone)
    _git(git_env, repo, "branch", "-D", "feat-a")


def test_the_fallback_check_names_an_ignored_directory_before_it_exists(
    git_env: dict[str, str], tmp_path: Path
) -> None:
    """
    The skill's fallback asks ``git check-ignore -q <dir>/`` of a directory the
    worktrees are not yet in. It answers from the patterns alone, and the trailing
    slash is what lets a directory-only pattern match a path that does not exist.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(git_env, repo, "init", "-q", "-b", "trunk")
    (repo / ".gitignore").write_text("scratch/\n")

    def ignored(path: str) -> bool:
        cmd = ["git", "-C", str(repo), "check-ignore", "-q", path]
        return subprocess.run(cmd, env=git_env).returncode == 0

    assert not (repo / "scratch").exists()
    assert ignored("scratch/")
    assert not ignored(".worktrees/")
