"""
``launcher.restart_spec``: the spec that ends a running session and resumes it
under another level (planning/2026-11-25-a-mode-change-is-a-restart.md, R1 as
revised 2026-11-29). Its sandbox is the target level's and nothing else's, its
facts are the live session's, and it opens with no text of the operator's.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

from pptmstr import sessionfile
from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy, requires_containment
from pptmstr.model import Restart
from pptmstr.ui import launcher
from pptmstr.ui.launcher import Running, restart_spec

SESSION = "11111111-2222-3333-4444-555555555555"


def running(**over: object) -> Running:
    base = Running(
        session_id=SESSION,
        task="build the thing",
        task_is_label=False,
        model="claude-test-model",
        cwd="/work/session/dir",
        session_base="/work/session",
        template="feature",
        brief="/briefs/abc",
        effort="high",
        subagent_cap=3,
        policy=Policy.STRICT,
        contained=False,
        request_refusal_set=False,
    )
    return replace(base, **over)  # type: ignore[arg-type]


@pytest.mark.parametrize("target", list(Policy))
@pytest.mark.parametrize("start_contained", [False, True])
@pytest.mark.parametrize("start", list(Policy))
def test_the_sandbox_is_the_target_levels_from_every_start(
    start: Policy, start_contained: bool, target: Policy
) -> None:
    """
    Every start level, sandboxed or not, against every target: the spec is
    sandboxed exactly when the target level requires it. A sandboxed
    AUTONOMOUS session restarted to STRICT or PERMISSIVE is not, by the
    operator's rule, and an unsandboxed one restarted to AUTONOMOUS is.
    """
    spec = restart_spec(
        running(policy=start, contained=start_contained), target, recorded_from_request=False
    )
    assert spec.policy is target
    if requires_containment(target):
        assert spec.containment == sandbox.containment_settings()
        assert sandbox.is_contained(spec.containment)
    else:
        assert spec.containment is None
    # The level and sandbox it leaves, for the notice; never the operator's text.
    assert spec.message == Restart(was=start, was_contained=start_contained)
    assert spec.resume == SESSION
    assert spec.grants == ()
    assert spec.links == ()
    assert spec.worktree is None


@pytest.mark.parametrize(
    ("live", "recorded", "expected"),
    [(False, False, False), (True, False, True), (False, True, True), (True, True, True)],
)
def test_either_the_live_session_or_its_file_makes_it_a_requested_one(
    live: bool, recorded: bool, expected: bool
) -> None:
    spec = restart_spec(
        running(request_refusal_set=live), Policy.STRICT, recorded_from_request=recorded
    )
    assert spec.from_request is expected


def test_every_fact_is_the_live_sessions() -> None:
    facts = running(task_is_label=True, effort=None, template=None, brief=None, subagent_cap=0)
    spec = restart_spec(facts, Policy.PERMISSIVE, recorded_from_request=False)
    assert spec.task == facts.task
    assert spec.task_is_label is True
    assert spec.model == facts.model
    assert spec.template is None
    assert spec.brief is None
    assert spec.effort is None
    # Zero is a session that may not spawn, and is carried as zero.
    assert spec.subagent_cap == 0


def test_the_cwd_and_base_are_the_sessions_and_never_the_launchers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The 2026-10-07 O1 defect was a resume started in the launcher's
    directory. Here pptmstr runs somewhere else entirely and the session's
    base is not what ``tree.session_base`` would derive from its cwd: both
    are carried as the live session has them, not recomputed.
    """
    monkeypatch.chdir(tmp_path)
    spec = restart_spec(running(), Policy.STRICT, recorded_from_request=False)
    assert spec.cwd == "/work/session/dir"
    assert spec.session_base == "/work/session"
    assert spec.cwd != os.getcwd()
    unset = restart_spec(running(session_base=None), Policy.STRICT, recorded_from_request=False)
    assert unset.session_base is None


def test_it_reads_nothing_from_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pure: the caller reads the file mark (``recorded_from_request``)."""

    def no(*_a: object, **_k: object) -> object:
        raise AssertionError("restart_spec read the session file")

    monkeypatch.setattr(sessionfile, "read", no)
    monkeypatch.setattr(launcher.tree, "session_base", no)
    restart_spec(running(), Policy.AUTONOMOUS, recorded_from_request=True)


def test_a_launch_with_no_opening_must_resume() -> None:
    spec = restart_spec(running(), Policy.STRICT, recorded_from_request=False)
    with pytest.raises(ValueError, match="no opening"):
        replace(spec, resume=None)
