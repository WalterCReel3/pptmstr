"""
A later mode change supersedes an earlier one still in flight
(planning/2026-11-25-a-mode-change-is-a-restart.md; rev-mode #1).

A restart to a sandboxed level reads the CLI's version before it reaches the
pool, which can take seconds, and ``SessionPool.submit`` retires whatever is
under the id. Without a per-session generation the last *submit* won and not
the last press: a widen still reading the version overturned a brake pressed
after it, and a widen from the lowest level could not be braked at all.

These drive the real ``_restart_as``, ``_go`` and pool over a fake client,
with the version read held on an Event so the window is as wide as a test
needs.
"""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr import app, cli_version
from pptmstr.bridge import Bridge
from pptmstr.cli_version import MeetsFloor
from pptmstr.gate.policy import Policy
from pptmstr.model import AgentState
from pptmstr.store import Store
from pptmstr.ui import health, session_menu
from pptmstr.ui.session_menu import Action
from tests.test_restart_transcript import TIMEOUT, _Fleet, _until
from tests.test_session_menu import ROOT, _wired, record
from tests.test_ui_text import RAN_ROOT, WALL_NOW, run, said_by

_MEETS = MeetsFloor("2.1.251", (2, 1, 251), cli_version.SANDBOX_FLOOR)


@pytest.fixture()
def bridge() -> Iterator[Bridge]:
    b = Bridge()
    b.start()
    try:
        yield b
    finally:
        b.stop()


@pytest.fixture(autouse=True)
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


class _Version:
    """``check_installed_cli`` held until ``release``: the sandboxed restart's window."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked = threading.Event()
        self.gate = threading.Event()
        monkeypatch.setattr(cli_version, "check_installed_cli", self)

    def __call__(self, *a: object, **k: object) -> MeetsFloor:
        self.asked.set()
        assert self.gate.wait(TIMEOUT), "the version read was never released"
        return _MEETS

    def held(self) -> None:
        assert self.asked.wait(TIMEOUT), "the sandboxed restart never read the version"

    def release(self) -> None:
        self.gate.set()


def _settled(fleet: _Fleet) -> None:
    """Every launch has answered and been read, as a frame reads it."""
    for entry in list(fleet.state.launches):
        entry.future.exception(timeout=TIMEOUT)
    app._reap_launches(fleet.state)
    fleet.frame()


def _calm(fleet: _Fleet, clients: int) -> None:
    """``clients`` connects have happened and the last one has said its words."""
    _until(lambda: len(fleet.script.clients) == clients, f"expected {clients} connects")
    _until(lambda: fleet.script.clients[-1].queries, "the last connect never sent")


def test_a_brake_pressed_while_a_widen_reads_the_version_is_not_overturned(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Case A: PERMISSIVE, widen to AUTONOMOUS, then the brake inside the window.
    The brake's restart lands first; the widen's must not retire it when its
    version read returns.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    version = _Version(monkeypatch)
    first = fleet.launch(Policy.PERMISSIVE)
    node = first.node_id

    app._restart_as(fleet.state, node, Policy.AUTONOMOUS)
    version.held()
    app._revoke_policy(fleet.state, node)
    braked = fleet.restarted(first)
    assert braked.policy is Policy.STRICT

    version.release()
    _settled(fleet)

    final = fleet.pool.sessions[node]
    assert final is braked, "the widen's restart did not replace the brake's"
    assert final.policy is Policy.STRICT and not final.contained
    assert len(fleet.script.clients) == 2
    assert app._pending_restart(fleet.state, node) is None
    assert any("superseded" in said for said in fleet.state.not_done)


def test_a_widen_from_the_lowest_level_can_be_braked_while_it_is_in_flight(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Case B: STRICT, widen to AUTONOMOUS. Through the window the session is
    still STRICT live, so a brake measured against the live level did nothing.
    Measured against the pending level it calls the widen off, and the session
    runs on as it was: nothing restarts.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    version = _Version(monkeypatch)
    first = fleet.launch(Policy.STRICT)
    node = first.node_id

    app._restart_as(fleet.state, node, Policy.AUTONOMOUS)
    version.held()
    assert app._pending_restart(fleet.state, node) is Policy.AUTONOMOUS
    assert first.policy is Policy.STRICT, "a widen moves nothing live"

    app._revoke_policy(fleet.state, node)
    assert app._pending_restart(fleet.state, node) is None, "called off at the press"

    version.release()
    _settled(fleet)

    assert fleet.pool.sessions[node] is first
    assert first.policy is Policy.STRICT and not first.contained
    assert len(fleet.script.clients) == 1
    (said,) = fleet.state.not_done
    assert said == (
        "the restart under autonomous was called off: a later mode change superseded it"
    )


def test_the_same_widen_pressed_twice_in_the_window_restarts_once(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    version = _Version(monkeypatch)
    first = fleet.launch(Policy.STRICT)
    node = first.node_id

    app._restart_as(fleet.state, node, Policy.AUTONOMOUS)
    version.held()
    app._restart_as(fleet.state, node, Policy.AUTONOMOUS)
    restarts = [each for each in fleet.state.launches if each.origin == "restart"]
    assert len(restarts) == 1, "the second press asks for nothing new"

    version.release()
    successor = fleet.restarted(first)
    _settled(fleet)

    assert fleet.pool.sessions[node] is successor
    assert successor.policy is Policy.AUTONOMOUS and successor.contained
    assert len(fleet.script.clients) == 2
    assert fleet.state.not_done == []
    assert app._pending_restart(fleet.state, node) is None


def test_of_two_widens_in_the_window_the_later_press_is_the_one_in_force(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    AUTONOMOUS is pressed and held on the version read; PERMISSIVE is pressed
    after it and, needing no sandbox, lands first. The earlier press must not
    retire it when its read returns.
    """
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    version = _Version(monkeypatch)
    first = fleet.launch(Policy.STRICT)
    node = first.node_id

    app._restart_as(fleet.state, node, Policy.AUTONOMOUS)
    version.held()
    app._restart_as(fleet.state, node, Policy.PERMISSIVE)
    later = fleet.restarted(first)
    assert later.policy is Policy.PERMISSIVE

    version.release()
    _settled(fleet)

    assert fleet.pool.sessions[node] is later
    assert later.policy is Policy.PERMISSIVE and not later.contained
    assert len(fleet.script.clients) == 2
    assert any("superseded" in said for said in fleet.state.not_done)


def test_a_restart_nothing_superseded_is_not_held_back(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    version = _Version(monkeypatch)
    version.release()
    first = fleet.launch(Policy.PERMISSIVE)

    app._restart_as(fleet.state, first.node_id, Policy.AUTONOMOUS)
    successor = fleet.restarted(first)
    _settled(fleet)

    assert successor.policy is Policy.AUTONOMOUS and successor.contained
    assert fleet.state.not_done == []
    assert app._pending_restart(fleet.state, first.node_id) is None


def test_a_pending_restart_that_is_refused_is_no_longer_pending(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A restart refused before the pool is not shown as in flight for good."""
    fleet = _Fleet(bridge, monkeypatch, tmp_path)
    first = fleet.launch(Policy.STRICT)

    async def refused(*a: Any, **k: Any) -> app.LaunchRefused:
        return app.LaunchRefused("no")

    monkeypatch.setattr(app, "_start_launch", refused)
    app._restart_as(fleet.state, first.node_id, Policy.AUTONOMOUS)
    _settled(fleet)

    assert app._pending_restart(fleet.state, first.node_id) is None
    (said,) = fleet.state.not_done
    assert said.endswith(": no")


# -- what HEALTH and the card show while a restart is in flight -----------------------


def _menu_facts(pending: Policy | None) -> session_menu.Facts:
    return session_menu.Facts(
        snap=None,
        run_held=True,
        contained=False,
        wired=_wired().wired,
        pending=pending,
    )


def test_the_card_says_a_restart_is_pending_and_its_brake_calls_it_off() -> None:
    """
    Case B on the card: the process runs STRICT, so the lowest row would be
    the current level and nothing to choose. With a widen pending it is the
    brake, at one click, and it calls the widen off.
    """
    rec = record(ROOT)
    facts = _menu_facts(Policy.AUTONOMOUS)
    offered = session_menu.entries(rec, Policy.STRICT, facts)

    lines = [e.label for e in offered if isinstance(e, session_menu.Line)]
    assert "restarting under autonomous…" in lines
    brake = session_menu.find(offered, Action.SET_GATE, Policy.STRICT, None)
    assert brake is not None and brake.enabled and not brake.asks
    assert brake.note == session_menu.call_off_note(Policy.AUTONOMOUS)

    actions = _wired()
    state = session_menu.MenuState()
    session_menu.choose(
        Action.SET_GATE, rec, Policy.STRICT, state, actions, rung=Policy.STRICT, facts=facts
    )
    assert actions.revoke_policy.call_args_list == [((ROOT,),)]  # type: ignore[attr-defined]
    assert state.gating is None


@pytest.mark.parametrize("pending", [None, Policy.STRICT])
def test_with_nothing_to_call_off_the_lowest_row_is_the_current_level(
    pending: Policy | None,
) -> None:
    """A brake's own restart pending is not something the brake calls off."""
    offered = session_menu.entries(record(ROOT), Policy.STRICT, _menu_facts(pending))
    assert session_menu.find(offered, Action.SET_GATE, Policy.STRICT, None) is None


def test_above_the_lowest_level_the_brake_is_the_restart_it_always_was() -> None:
    offered = session_menu.entries(record(ROOT), Policy.PERMISSIVE, _menu_facts(Policy.AUTONOMOUS))
    brake = session_menu.find(offered, Action.SET_GATE, Policy.STRICT, None)
    assert brake is not None and not brake.asks
    assert brake.note != session_menu.call_off_note(Policy.AUTONOMOUS)


@pytest.mark.parametrize(
    ("policy", "pending", "drawn"),
    [
        (None, None, False),
        (None, Policy.AUTONOMOUS, False),
        (Policy.STRICT, None, False),
        (Policy.STRICT, Policy.STRICT, False),
        (Policy.STRICT, Policy.AUTONOMOUS, True),
        (Policy.STRICT, Policy.PERMISSIVE, True),
        (Policy.PERMISSIVE, None, True),
        (Policy.PERMISSIVE, Policy.STRICT, True),
    ],
)
def test_healths_brake_is_drawn_while_there_is_a_level_to_leave_or_a_restart_to_call_off(
    policy: Policy | None, pending: Policy | None, drawn: bool
) -> None:
    assert health.brake_drawn(policy, pending) is drawn


def test_healths_note_under_the_brake_says_it_calls_the_restart_off() -> None:
    assert health.narrow_note(Policy.STRICT, pending=Policy.AUTONOMOUS) == (
        session_menu.call_off_note(Policy.AUTONOMOUS)
    )
    assert health.narrow_note(Policy.STRICT, pending=Policy.STRICT) is None
    assert health.narrow_note(Policy.STRICT) is None


def test_health_draws_the_pending_restart_and_the_brake(monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store()
    run(store, cost=2.0)
    revoke = MagicMock()
    actions = health.HealthActions(
        interrupt=MagicMock(), close=MagicMock(), fork=MagicMock(), revoke_policy=revoke
    )
    monkeypatch.setattr(health, "context_cell", MagicMock())

    def draw() -> None:
        health.imgui.button.side_effect = (  # type: ignore[attr-defined]
            lambda label, *a: label == "narrow to strict"
        )
        health.draw(
            store.snapshot(),
            RAN_ROOT,
            actions,
            9_000.0,
            Policy.STRICT,
            WALL_NOW,
            pending=Policy.AUTONOMOUS,
        )

    said = said_by(monkeypatch, draw, health)
    assert "gate: strict" in said.strings
    assert "restarting under autonomous…" in said.strings
    assert session_menu.call_off_note(Policy.AUTONOMOUS) in said.strings
    assert revoke.call_args_list == [((RAN_ROOT,),)]


# -- a question whose level went stale goes --------------------------------------------


def test_a_restarts_question_stands_only_while_the_level_it_was_measured_from_does() -> None:
    ask = session_menu.GateAsk(
        ROOT, Action.SET_GATE, Policy.AUTONOMOUS, "l", "c", live=True, now=Policy.PERMISSIVE
    )
    running = record(ROOT, AgentState.THINKING)
    assert session_menu.gate_ask_stands(ask, running, Policy.PERMISSIVE)
    assert not session_menu.gate_ask_stands(ask, running, Policy.STRICT)
    assert not session_menu.gate_ask_stands(ask, running, None)
    # A question that restarts nothing was measured from no level.
    resume = dataclasses.replace(ask, action=Action.RESUME_AS, live=False, now=None)
    assert session_menu.gate_ask_stands(resume, record(ROOT, AgentState.DONE), None)
