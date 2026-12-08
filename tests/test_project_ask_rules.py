"""
A requested session's committed ``permissions.ask`` and ``permissions.deny``
rules are listed on its row before the approve, as what its project settings
will deny.

Why an ask rule is a denial: every session runs with
``permission_mode="dontAsk"`` (``driver.AgentSession._options``), which denies
a call an ask rule matches, and a ``PreToolUse`` allow overrides neither an ask
nor a deny rule (https://code.claude.com/docs/en/permission-modes, "Allow only
pre-approved tools with dontAsk mode"; https://code.claude.com/docs/en/permissions,
"Extend permissions with hooks"). ``launchrequest.project_hold`` admits
``permissions`` whole, so before this the row said nothing and the agent met
"don't ask mode" with no reason. That the CLI denies is the documentation's
claim; it is not run here.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from pptmstr import launchrequest
from pptmstr.app import project_rules
from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession
from pptmstr.gate.policy import Policy
from pptmstr.model import (
    NewWorktree,
    ProjectRules,
    RequestedWorktree,
    RequestHeld,
    RequestRung,
)
from pptmstr.ui import inbox
from tests.test_detail_request import _parked as _parked_row
from tests.test_launch_requests_projsettings import (
    _hermetic_git,  # noqa: F401 -- autouse
    _state,
    commit_unseen,
)
from tests.test_launch_requests_projsettings import repo as repo  # the fixture

pytestmark = pytest.mark.usefixtures("git_runs_no_configured_hook")

SETTINGS = ".claude/settings.json"
LOCAL = ".claude/settings.local.json"
ASKING = {"permissions": {"ask": ["Bash(git commit:*)"], "deny": ["Read(./.env)"]}}


def _park(cwd: Path) -> Any:
    from pptmstr.app import _measure_request

    live = launchrequest.Requester(
        node=("s", None), policy=Policy.STRICT, contained=False, cwd=str(cwd), subagent_cap=2
    )
    args = {"branch": "feat-x", "task": "Build X.\nAll it needs.", "reason": "r"}
    return asyncio.run(
        _measure_request(_state(), "ask", str(cwd), args, ("s", None), live=lambda node: live)
    )


def _texts(resolved: Any) -> list[str]:
    return [text for _, text in inbox.request_said(_parked_row(resolved).approval)]


def test_the_session_is_launched_in_dont_ask_mode() -> None:
    # The premise the row's words rest on.
    assert AgentSession(Bridge(), "t")._options().permission_mode == "dontAsk"


# --- the park, against a real commit --------------------------------------------------


def test_a_committed_ask_rule_is_on_the_row_as_a_denial_to_come(repo: Path) -> None:
    commit_unseen(repo, {SETTINGS: ("100644", json.dumps(ASKING))})
    resolved = _park(repo)
    assert isinstance(resolved, RequestedWorktree), resolved
    assert resolved.project_rules == ProjectRules(
        ask=((SETTINGS, "Bash(git commit:*)"),), deny=((SETTINGS, "Read(./.env)"),)
    )
    (line,) = [t for t in _texts(resolved) if "will deny" in t]
    assert line.startswith(
        "this session's project settings will deny: "
        f"Bash(git commit:*) (ask, {SETTINGS}); Read(./.env) (deny, {SETTINGS}). "
    )
    assert "don't-ask mode" in line and "only a commit that removes the rule" in line
    assert "user settings" in line


def test_both_settings_files_are_read_once_each(repo: Path) -> None:
    commit_unseen(
        repo,
        {
            SETTINGS: ("100644", json.dumps({"permissions": {"ask": ["WebFetch"]}})),
            LOCAL: ("100644", json.dumps({"permissions": {"deny": ["Bash(rm:*)"]}})),
        },
    )
    rules = _park(repo).project_rules
    assert rules.ask == ((SETTINGS, "WebFetch"),)
    assert rules.deny == ((LOCAL, "Bash(rm:*)"),)


def test_settings_with_no_rules_say_so(repo: Path) -> None:
    commit_unseen(repo, {SETTINGS: ("100644", json.dumps({"model": "m"}))})
    resolved = _park(repo)
    assert resolved.project_rules == ProjectRules()
    assert any("carry no ask or deny rules" in t for t in _texts(resolved))
    assert not any("will deny" in t for t in _texts(resolved))


def test_no_settings_at_all_say_so_too(repo: Path) -> None:
    resolved = _park(repo)
    assert isinstance(resolved, RequestedWorktree)
    assert any("carry no ask or deny rules" in t for t in _texts(resolved))


def test_a_held_request_lists_no_rules(repo: Path) -> None:
    hooked = {**ASKING, "hooks": {}}
    commit_unseen(repo, {SETTINGS: ("100644", json.dumps(hooked))})
    resolved = _park(repo)
    assert not isinstance(resolved, NewWorktree)
    assert not any("will deny" in t for t in _texts(resolved))


# --- the reading, pure ---------------------------------------------------------------


def _rules(settings: Any, path: str = SETTINGS) -> ProjectRules:
    return project_rules([(path, json.dumps(settings).encode())])


def test_allow_is_not_listed() -> None:
    assert _rules({"permissions": {"allow": ["Bash(ls)"]}}) == ProjectRules()


def test_a_permissions_key_the_row_does_not_read_is_held_at_park_and_never_on_the_row(
    repo: Path,
) -> None:
    # ``project_rules`` reads no key but ask and deny: any other is held by
    # ``launchrequest.project_hold`` before it is asked.
    settings = {"permissions": {"ask": ["WebFetch"], "defaultMode": "default"}}
    commit_unseen(repo, {SETTINGS: ("100644", json.dumps(settings))})
    resolved = _park(repo)
    assert isinstance(resolved, RequestHeld), resolved
    assert "'permissions.defaultMode'" in resolved.reason
    assert not any("yours to judge" in t or "will deny" in t for t in _texts(resolved))


@pytest.mark.parametrize(
    "settings",
    [
        {"permissions": ["Bash"]},
        {"permissions": {"ask": "Bash"}},
        {"permissions": {"deny": ["Bash", 3]}},
        {"permissions": {"ask": None}},
        {"permissions": {"defaultMode": "default"}},
        ["not", "an", "object"],
    ],
)
def test_what_the_hold_would_refuse_is_never_read_in_part(settings: Any) -> None:
    # ``project_hold`` holds each of these before ``project_rules`` is asked,
    # so the row has no "could not be read" line; handed one anyway, it raises.
    raw = json.dumps(settings).encode()
    assert launchrequest.settings_key_hold(raw) is not None
    with pytest.raises(ValueError, match=SETTINGS):
        project_rules([(SETTINGS, raw)])


@pytest.mark.parametrize("raw", [None, b"", b"{not json"])
def test_unreadable_bytes_raise(raw: bytes | None) -> None:
    with pytest.raises(ValueError, match=SETTINGS):
        project_rules([(SETTINGS, raw)])


@pytest.mark.parametrize(
    "settings",
    [{"permissions": ["Bash"]}, {"permissions": {"deny": ["Bash", 3]}}],
)
def test_a_file_that_cannot_be_read_as_rules_is_held_at_park(repo: Path, settings: Any) -> None:
    commit_unseen(repo, {SETTINGS: ("100644", json.dumps(settings))})
    resolved = _park(repo)
    assert isinstance(resolved, RequestHeld), resolved
    assert not any("not known here" in t or "will deny" in t for t in _texts(resolved))


# --- the row ---------------------------------------------------------------------------


def _requested(rules: ProjectRules) -> RequestedWorktree:
    return RequestedWorktree(
        run_in="/r",
        main_root="/r",
        branch="feat-x",
        path="/w/feat-x",
        base="0" * 40,
        rung=RequestRung(Policy.STRICT, False, Policy.STRICT, False),
        project_rules=rules,
    )


def test_the_row_warns_and_draws_requester_text_through_visible() -> None:
    said = inbox.project_rules_said(
        ProjectRules(ask=((SETTINGS, "Bash(x\x1b[2J)"),), deny=((LOCAL, "Read(\x07)"),))
    )
    assert [who for who, _ in said] == [inbox.WARN]
    assert "\x1b" not in said[0][1] and "\x07" not in said[0][1]


def test_the_rules_follow_the_runs_line() -> None:
    texts = _texts(_requested(ProjectRules(deny=((SETTINGS, "WebSearch"),))))
    runs = next(i for i, t in enumerate(texts) if "runs: " in t)
    assert "will deny: WebSearch (deny" in texts[runs + 1]


def test_an_unmeasured_park_says_the_rules_were_not_read() -> None:
    plan = NewWorktree("/r", "/r", "feat-x", "/w/feat-x", "0" * 40)
    assert any("will deny was not read" in t for t in _texts(plan))
