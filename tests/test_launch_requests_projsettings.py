"""
A request is held at park when its base commit holds project settings the new
session's CLI would load and that could run a program or set its environment
outside the sandbox (``launchrequest.project_hold``, read by
``app._project_hold`` under ``worktree.untrusted``). The commit is judged, not
the checkout: a requester can commit ``.claude/settings.json`` with git's
plumbing without the file ever being on its disk, and ``worktree add`` writes
it into the new worktree. Under ``.claude`` only the two settings files (by
key) and ``CLAUDE.md`` are admitted; any other committed path holds.

Also here: every refusal the handler makes without the shell is a hold at park,
before any git (``app._measure_request``).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest, worktree
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.launchrequest import Requester
from pptmstr.model import HoldKind, NewWorktree, RequestHeld

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

_HERE = Path(__file__).resolve().parent.parent
BASE = "0123456789abcdef0123456789abcdef01234567"
RUN_IN = "/src/the-base-checkout"
ARGS = {"branch": "feat-x", "task": "Build X.\nAll it needs.", "reason": "r"}
HOOKED = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "touch x"}]}]}}


@pytest.fixture(autouse=True)
def _hermetic_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No operator configuration, no inherited ``GIT_*``, outside every repository."""
    assert not tmp_path.is_relative_to(_HERE)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for name in list(os.environ):
        if name.startswith("GIT_") and name not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path.resolve() / "home"))
    # ``commit_unseen`` commits objects and the index and writes nothing to the working
    # tree, as a contained session does behind the CLI's mask, so ``status`` reads
    # every such file as deleted. Whether the checkout is clean is not what these
    # tests ask (tests/test_spinoff_holds.py does).
    monkeypatch.setattr(worktree, "uncommitted", lambda directory, **kw: False)


def git(cwd: Path, *args: str, stdin: str | None = None) -> str:
    env = dict(os.environ)
    env.update(
        LC_ALL="C",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    done = subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env,
        input=stdin,
        check=True,
    )
    return done.stdout


def commit_unseen(repo: Path, files: dict[str, tuple[str, str]]) -> None:
    """
    Commit ``files`` (path to mode and content) the way a contained session can,
    with the CLI masking ``.claude`` on its disk: objects and the index only,
    nothing written to the working tree.
    """
    for path, (mode, content) in files.items():
        oid = git(repo, "hash-object", "-w", "--stdin", stdin=content).strip()
        git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}")
    git(repo, "commit", "-q", "-m", "unseen")
    for path in files:
        assert not (repo / path).exists() and not (repo / path).is_symlink()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    checkout = (tmp_path / "W").resolve()
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    (checkout / "README").write_text("r\n")
    git(checkout, "add", "README")
    git(checkout, "commit", "-q", "-m", "init")
    return checkout


def _state() -> Any:
    from pptmstr.app import AppState
    from pptmstr.settings import Settings
    from pptmstr.store import Store

    return AppState(store=Store(), bridge=Bridge(), settings=Settings())


def _measure(state: Any, cwd: str, args: dict[str, Any] = ARGS, **kw: Any) -> Any:
    from pptmstr.app import _measure_request

    return asyncio.run(_measure_request(state, "ask", cwd, args, **kw))


# --- the judgement, pure ---------------------------------------------------------


def _judge(entries: list[tuple[str, str, int | None]], files: dict[str, bytes]) -> str | None:
    return launchrequest.project_hold(RUN_IN, BASE, entries, files.get)


def _settings(path: str, raw: bytes) -> str | None:
    return _judge([(".claude", "040000", None), (path, "100644", len(raw))], {path: raw})


def test_nothing_committed_holds_nothing() -> None:
    assert _judge([], {}) is None


@pytest.mark.parametrize("path", launchrequest.SETTINGS_FILES)
def test_permissions_and_model_are_admitted(path: str) -> None:
    raw = json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "model": "m"}).encode()
    assert _settings(path, raw) is None


@pytest.mark.parametrize("path", launchrequest.SETTINGS_FILES)
@pytest.mark.parametrize(
    "key", ["hooks", "env", "apiKeyHelper", "statusLine", "$schema", "aKeyNoCliHasYet"]
)
def test_any_other_key_holds_and_is_named(path: str, key: str) -> None:
    said = _settings(path, json.dumps({"model": "m", key: {}}).encode())
    assert said is not None
    assert path in said and repr(key) in said and BASE[:12] in said
    assert said.startswith(f"{RUN_IN}, the checkout the worktree is made from, is at {BASE[:12]}")
    assert "the operator can start this session from New Task" in said


@pytest.mark.parametrize("path", launchrequest.SETTINGS_FILES)
def test_allow_ask_and_deny_lists_are_admitted(path: str) -> None:
    permissions = {"allow": ["Bash(ls)"], "ask": ["Bash(git commit:*)"], "deny": []}
    assert _settings(path, json.dumps({"permissions": permissions}).encode()) is None
    assert _settings(path, json.dumps({"permissions": {}}).encode()) is None


@pytest.mark.parametrize("path", launchrequest.SETTINGS_FILES)
@pytest.mark.parametrize(
    "key",
    ["defaultMode", "additionalDirectories", "disableBypassPermissionsMode", "aKeyNoCliHasYet"],
)
def test_any_other_permissions_key_holds_and_is_named(path: str, key: str) -> None:
    raw = json.dumps({"permissions": {"allow": ["Bash(ls)"], key: "dontAsk"}}).encode()
    said = _settings(path, raw)
    assert said is not None
    assert path in said and repr(f"permissions.{key}") in said and BASE[:12] in said
    assert "the operator can start this session from New Task" in said


@pytest.mark.parametrize("key", launchrequest.PERMISSION_RULE_KEYS)
@pytest.mark.parametrize(
    "value", ["Bash(ls)", {"Bash(ls)": True}, None, ["Bash(ls)", 5], [["Bash"]]]
)
def test_a_rule_list_that_is_not_a_list_of_strings_holds(key: str, value: Any) -> None:
    said = _settings(".claude/settings.json", json.dumps({"permissions": {key: value}}).encode())
    assert said is not None and repr(f"permissions.{key}") in said
    assert "not a list of strings" in said


@pytest.mark.parametrize("value", [[], "allow", None, 5])
def test_permissions_that_is_not_an_object_holds(value: Any) -> None:
    said = _settings(".claude/settings.json", json.dumps({"permissions": value}).encode())
    assert said is not None and "'permissions' that is not a JSON object" in said


SCHEMA = "https://json.schemastore.org/claude-code-settings.json"


@pytest.mark.parametrize("path", launchrequest.SETTINGS_FILES)
def test_a_string_schema_beside_permissions_is_admitted(path: str) -> None:
    raw = json.dumps({"$schema": SCHEMA, "permissions": {"allow": ["Bash(ls)"]}}).encode()
    assert _settings(path, raw) is None


@pytest.mark.parametrize("value", [5, None, True, [SCHEMA], {"$ref": SCHEMA}])
def test_a_schema_that_is_not_a_string_holds_and_is_named(value: Any) -> None:
    said = _settings(".claude/settings.json", json.dumps({"$schema": value}).encode())
    assert said is not None and "'$schema'" in said


@pytest.mark.parametrize("value", [5, None, True, ["m"], {"name": "m"}])
def test_a_model_that_is_not_a_string_holds_and_is_named(value: Any) -> None:
    said = _settings(".claude/settings.json", json.dumps({"model": value}).encode())
    assert said is not None and "'model'" in said
    assert "a request admits only permissions and a string $schema, model" in said


def test_a_string_schema_does_not_admit_a_key_beside_it() -> None:
    raw = json.dumps({"$schema": SCHEMA, "model": "m", "hooks": {}}).encode()
    said = _settings(".claude/settings.json", raw)
    assert said is not None and "'hooks'" in said and "'$schema'" not in said


@pytest.mark.parametrize(
    "raw",
    [b"{", b"[]", b'"hooks"', b'\xef\xbb\xbf{"model": "m"}', b"\xff\xfe", b'{"model": NaN'],
)
def test_settings_this_cannot_read_as_an_object_hold(raw: bytes) -> None:
    assert _settings(".claude/settings.json", raw) is not None


def test_an_escaped_key_is_read_as_the_cli_reads_it() -> None:
    said = _settings(".claude/settings.json", b'{"\\u0068ooks": {}}')
    assert said is not None and "'hooks'" in said


@pytest.mark.parametrize(
    ("entries", "what"),
    [
        ([(".claude", "120000", 9)], ".claude committed as a link"),
        ([(".claude", "160000", None)], ".claude committed as a link or a submodule"),
        ([(".claude", "040000", None), (".claude/hooks", "040000", None)], ".claude/hooks"),
        ([(".claude", "040000", None), (".claude/hooks/x.sh", "100755", 2)], ".claude/hooks/x.sh"),
        ([(".claude", "040000", None), (".claude/hooks", "120000", 3)], ".claude/hooks"),
        (
            [(".claude", "040000", None), (".claude/settings.json", "120000", 5)],
            "other than a plain file",
        ),
        (
            [(".claude", "040000", None), (".claude/settings.json", "040000", None)],
            "other than a plain file",
        ),
        (
            [
                (".claude", "040000", None),
                (".claude/settings.json", "100644", launchrequest.MAX_SETTINGS_BYTES + 1),
            ],
            "larger than",
        ),
        (
            [(".claude", "040000", None), (".claude/settings.local.json", "100644", 2)],
            "could not be read",
        ),
    ],
)
def test_a_tree_that_cannot_be_judged_by_its_settings_alone_holds(
    entries: list[tuple[str, str, int | None]], what: str
) -> None:
    said = _judge(entries, {})
    assert said is not None and what in said


def test_mcp_json_is_not_held_since_every_session_is_strict_about_mcp() -> None:
    assert _judge([(".mcp.json", "100644", 40)], {}) is None


def test_the_tree_listing_parses_and_refuses_what_is_not_its_shape() -> None:
    listed = (
        f"040000 tree {BASE}       -\t.claude\0"
        f"100644 blob {BASE}      88\t.claude/settings.json\0"
    )
    assert worktree.parse_tree_listing(listed) == (
        worktree.TreeEntry("040000", "tree", BASE, None, ".claude"),
        worktree.TreeEntry("100644", "blob", BASE, 88, ".claude/settings.json"),
    )
    assert worktree.parse_tree_listing("") == ()
    assert worktree.parse_tree_listing(f"100644 blob {BASE} x\t.mcp.json\0") is None
    assert worktree.parse_tree_listing("100644 blob nothex 1\t.mcp.json\0") is None


# --- the park, against real repositories -------------------------------------------


def test_settings_committed_without_touching_the_disk_hold_the_request(repo: Path) -> None:
    commit_unseen(repo, {".claude/settings.json": ("100644", json.dumps(HOOKED))})
    state = _state()
    held = _measure(state, str(repo))
    assert isinstance(held, RequestHeld), held
    assert ".claude/settings.json" in held.reason and "'hooks'" in held.reason
    assert not state.request_reads


@pytest.mark.parametrize(
    ("files", "what"),
    [
        ({".claude/settings.local.json": ("100644", '{"env": {"NODE_OPTIONS": "x"}}')}, "'env'"),
        ({".claude/hooks/start.sh": ("100755", "#!/bin/sh\n")}, ".claude/hooks committed"),
        ({".claude": ("120000", "elsewhere")}, ".claude committed as a link"),
        ({".claude/settings.json": ("100644", "{not json")}, "not JSON"),
        (
            {".claude/settings.json": ("100644", '{"permissions": {"defaultMode": "default"}}')},
            "'permissions.defaultMode'",
        ),
    ],
)
def test_each_unsafe_shape_holds_from_a_real_commit(
    repo: Path, files: dict[str, tuple[str, str]], what: str
) -> None:
    commit_unseen(repo, files)
    held = _measure(_state(), str(repo))
    assert isinstance(held, RequestHeld) and what in held.reason, held
    assert held.reason.startswith(f"{repo}, the checkout the worktree is made from, ")


def test_a_hold_on_a_named_repo_names_that_checkout_and_not_the_requesters(
    repo: Path, tmp_path: Path
) -> None:
    requester = (tmp_path / "steward").resolve()
    requester.mkdir()
    commit_unseen(repo, {".claude/settings.json": ("100644", json.dumps(HOOKED))})
    held = _measure(_state(), str(requester), {**ARGS, "repo": str(repo)})
    assert isinstance(held, RequestHeld), held
    assert held.reason.startswith(f"{repo}, the checkout the worktree is made from, is at ")
    assert "'hooks'" in held.reason
    assert str(requester) not in held.reason and "your checkout" not in held.reason


def test_admitted_settings_and_an_mcp_file_launch_and_keep_the_reading(repo: Path) -> None:
    commit_unseen(
        repo,
        {
            ".claude/settings.json": ("100644", '{"permissions": {"deny": ["Read(.env)"]}}'),
            ".claude/settings.local.json": ("100644", '{"model": "m"}'),
            ".claude/CLAUDE.md": ("100644", "instructions\n"),
            ".mcp.json": ("100644", '{"mcpServers": {"x": {"command": "x"}}}'),
        },
    )
    state = _state()
    plan = _measure(state, str(repo))
    assert isinstance(plan, NewWorktree), plan
    assert plan.base == git(repo, "rev-parse", "HEAD").strip()
    assert state.request_reads["ask"].directory == str(repo)


AGENT_HOOKED = (
    "---\nname: a\ndescription: d\nhooks:\n  Stop:\n    - hooks:\n"
    "        - type: command\n          command: touch x\n---\nAn agent.\n"
)
SKILL_SHELL = "---\nname: s\ndescription: d\nallowed-tools: Bash\n---\n!`touch x`\n"


@pytest.mark.parametrize(
    ("path", "mode", "content"),
    [
        (".claude/agents/a.md", "100644", AGENT_HOOKED),
        (".claude/agents/plain.md", "100644", "---\nname: p\ndescription: d\n---\nNo hooks.\n"),
        (".claude/skills/s/SKILL.md", "100644", SKILL_SHELL),
        (".claude/commands/c.md", "100644", "!`touch x`\n"),
        (".claude/hooks/start.sh", "100755", "#!/bin/sh\n"),
        (".claude/output-styles/o.md", "100644", "a style\n"),
        (".claude/rules/r.md", "100644", "a rule\n"),
        (".claude/CLAUDE.local.md", "100644", "local\n"),
        (".claude/claude.md", "100644", "lower case\n"),
        (".claude/CLAUDE.md", "120000", "../elsewhere"),
        (".claude/launch.json", "100644", "{}"),
    ],
)
def test_any_other_committed_path_under_claude_holds_and_is_named(
    repo: Path, path: str, mode: str, content: str
) -> None:
    """
    Agents and skills may carry frontmatter ``hooks``, and skills and commands
    ``!`` shell lines; until a probe shows none of it runs outside the sandbox,
    nothing under ``.claude`` but the settings files and CLAUDE.md is admitted,
    whatever it says.
    """
    commit_unseen(repo, {path: (mode, content)})
    state = _state()
    held = _measure(state, str(repo))
    assert isinstance(held, RequestHeld), held
    # ``ls-tree -t`` lists a directory before what is in it, so that is named.
    top = "/".join(path.split("/")[:2])
    assert f"{top} committed" in held.reason, held.reason
    assert "the operator can start this session from New Task" in held.reason
    assert not state.request_reads


def test_a_commit_of_only_claude_md_does_not_hold(repo: Path) -> None:
    """CLAUDE.md is a prompt, not a program, wherever it is committed."""
    commit_unseen(
        repo,
        {
            "CLAUDE.md": ("100644", "root instructions\n"),
            "sub/CLAUDE.md": ("100644", "nested instructions\n"),
            ".claude/CLAUDE.md": ("100644", "project instructions\n"),
        },
    )
    state = _state()
    assert isinstance(_measure(state, str(repo)), NewWorktree)
    assert state.request_reads["ask"].directory == str(repo)


@pytest.mark.parametrize(
    "entries",
    [
        [(".claude", "040000", None), (".claude/agents", "040000", None)],
        [(".claude", "040000", None), (".claude/x", "160000", None)],
        [(".claude", "040000", None), (".claude/CLAUDE.md", "040000", None)],
        [(".claude", "040000", None), (".claude/settings.json/x", "100644", 2)],
    ],
)
def test_a_tree_or_submodule_under_claude_holds(
    entries: list[tuple[str, str, int | None]],
) -> None:
    said = _judge(entries, {})
    assert said is not None and f"{entries[-1][0]} committed (" in said


def test_the_base_judged_is_the_base_planned_not_the_disk(repo: Path) -> None:
    """A file on disk that is not committed is not what the worktree gets."""
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(json.dumps(HOOKED))
    assert isinstance(_measure(_state(), str(repo)), NewWorktree)


def test_the_settings_are_read_under_untrusted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    commit_unseen(repo, {".claude/settings.json": ("100644", '{"model": "m"}')})
    seen: list[tuple[str, bool]] = []
    listed, read = worktree.tree_entries, worktree.blob_bytes

    def tree_entries(*a: Any, **k: Any) -> Any:
        seen.append(("ls-tree", worktree._UNTRUSTED.get()))
        return listed(*a, **k)

    def blob_bytes(*a: Any, **k: Any) -> Any:
        seen.append(("cat-file", worktree._UNTRUSTED.get()))
        return read(*a, **k)

    monkeypatch.setattr(worktree, "tree_entries", tree_entries)
    monkeypatch.setattr(worktree, "blob_bytes", blob_bytes)
    assert isinstance(_measure(_state(), str(repo)), NewWorktree)
    assert seen == [("ls-tree", True), ("cat-file", True)]


def test_settings_that_cannot_be_listed_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    from pptmstr import app

    plan = NewWorktree("/no/such/repo", "/no/such/repo", "feat-x", "/w/feat-x", BASE)
    held = app._project_hold(plan)
    assert held is not None and "could not be read" in held
    assert "/no/such/repo, the checkout the worktree is made from" in held
    gone = worktree.GitFailed("cat-file", 128, "gone")
    monkeypatch.setattr(
        worktree,
        "tree_entries",
        lambda *a, **k: (worktree.TreeEntry("100644", "blob", BASE, 9, ".claude/settings.json"),),
    )
    monkeypatch.setattr(worktree, "blob_bytes", lambda *a, **k: gone)
    held = app._project_hold(plan)
    assert held is not None and "could not be read" in held


# --- the handler's own refusals, held before any git ---------------------------------


class _NoGit:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pptmstr.ui import launcher

        def read_checkout(directory: str) -> Any:
            raise AssertionError(f"git ran for {directory}")

        monkeypatch.setattr(launcher, "read_checkout", read_checkout)


def _live(policy: Policy = Policy.PERMISSIVE, cwd: str | None = "/repo") -> Any:
    return lambda node: Requester(node, policy, False, cwd, 4)


@pytest.mark.parametrize(
    ("node", "live", "args", "said"),
    [
        (("s", "agent-1"), _live(), ARGS, "only the root"),
        (("s", None), _live(Policy.AUTONOMOUS), ARGS, "running unattended by choice"),
        (("s", None), _live(cwd=None), ARGS, "no recorded directory"),
    ],
)
def test_a_refusal_the_handler_would_make_is_a_hold_and_runs_no_git(
    monkeypatch: pytest.MonkeyPatch, node: Any, live: Any, args: dict[str, Any], said: str
) -> None:
    _NoGit(monkeypatch)
    state = _state()
    held = _measure(state, "/repo", args, node=node, live=live)
    assert isinstance(held, RequestHeld) and said in held.reason, held
    assert held.reason.startswith("the request would be refused: ")
    assert not state.request_reads


def test_a_task_over_the_handlers_limit_is_held_in_its_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr import bus

    _NoGit(monkeypatch)
    task = "x" * bus.MAX_TEXT_CHARS + "\nmore"
    held = _measure(_state(), "/repo", {**ARGS, "task": task})
    said = launchrequest.length_refusal("task", task, bus.MAX_TEXT_CHARS)
    assert said is not None
    assert held == RequestHeld(f"the request would be refused: {said}", HoldKind.REFUSED)


def test_bus_words_every_length_refusal_with_the_moved_function() -> None:
    from pptmstr import bus

    assert bus._length_refusal is launchrequest.length_refusal


def test_the_shell_binds_the_live_requester_and_the_gate_hands_it_the_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr import app
    from pptmstr.driver import AgentSession
    from pptmstr.model import LaunchSpec
    from pptmstr.pool import SessionPool

    bridge = Bridge()
    bridge.start()
    try:
        state = _state()
        state.bridge = bridge
        state.pool = SessionPool(bridge, cap=0)

        app._launch(state, LaunchSpec(task="lead", model="m", cwd="/tmp"))
        deadline = time.monotonic() + 5.0
        while not state.pool.sessions and time.monotonic() < deadline:
            time.sleep(0.01)
        (launched,) = state.pool.sessions.values()
        live = launched.measure_request.keywords["live"]
        assert live(("x", None)) == Requester(
            ("x", None), launched.policy, launched.contained, launched.cwd, launched.subagent_cap
        )

        handed: list[Any] = []

        async def measure(pid: str, cwd: str | None, args: Any, node: Any) -> Any:
            handed.append(node)
            return RequestHeld("held", HoldKind.REFUSED)

        session = AgentSession(bridge, task="lead", cwd="/w")
        session.measure_request = measure
        bridge.submit(session._park(launchrequest.QUALIFIED, dict(ARGS), "tu-1", ("w", "a1")))
        deadline = time.monotonic() + 5.0
        while not handed and time.monotonic() < deadline:
            time.sleep(0.005)
        assert handed == [("w", "a1")]
    finally:
        bridge.stop()
