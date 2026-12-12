"""
A command run under a grant: the store starts one only against a grant the
operator armed for the asker's own session (``intents.GrantsArmed``,
``intents.CommandGrantedRun``, ``store.commands._granted_run``).

The property held here is the task's must-not-break: no command runs without
either the operator's approval of it or a grant the operator armed for that
very session. Every refusal test checks both that nothing is recorded and that
no ``CommandToRun`` is issued, since the order is what starts a process.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from pptmstr import grant
from pptmstr.command import BY_OPERATOR, Command, CommandState, Granted, Run
from pptmstr.effects import CommandSettled, CommandToRun, Effect
from pptmstr.intents import (
    AgentSpawned,
    CommandApproved,
    CommandGrantedRun,
    CommandRequested,
    GrantsArmed,
    Intent,
)
from pptmstr.model import CommandRefusal, NodeId, Snapshot
from pptmstr.store import Store, _apply

S, T = "cs", "ct"
ROOT: NodeId = (S, None)
WORKER: NodeId = (S, "w1")
OTHER_ROOT: NodeId = (T, None)
OTHER_WORKER: NodeId = (T, "x1")


def _grant(line: str = "gh pr view {number} --repo acme/api", program: str = "/usr/bin/gh") -> Any:
    template = grant.parse(line)
    assert isinstance(template, grant.Template), template
    return grant.Grant(template=template, program=program)


GH_VIEW = _grant()
GH_DIFF = _grant("gh pr diff {number} --repo acme/api")


def cid(n: int) -> str:
    return f"cmd-20261122T000000Z-{n:012x}"


def granted_command(
    n: int,
    asker: NodeId = WORKER,
    *,
    under: Any = GH_VIEW,
    values: tuple[tuple[str, str], ...] = (("number", "15109"),),
    **fields: Any,
) -> Command:
    """A granted run as the handler builds it."""
    approval = Granted(grant=under, values=values)
    run = Run(
        text=approval.text,
        shell="",
        cwd=f"/records/sessions/{asker[0]}/granted/{cid(n)}",
        timeout_s=600,
        started_at=-1.0,
        approval=approval,
    )
    return Command(
        **{
            "id": cid(n),
            "asker": asker,
            "asked": approval.text,
            "reason": "",
            "expects": "",
            "asked_at": -1.0,
            "run": run,
            **fields,
        }
    )


def spawn(node: NodeId, parent: NodeId | None = None) -> AgentSpawned:
    return AgentSpawned(node_id=node, parent=parent, task="t", model="m", started_at=0.0)


def step(snap: Snapshot, *intents: Intent) -> tuple[Snapshot, tuple[Effect, ...]]:
    """Apply in order; the effects are the last intent's."""
    effects: tuple[Effect, ...] = ()
    for intent in intents:
        snap, effects = _apply(snap, intent, 1.0)
    return snap, effects


def world(*armed: Intent) -> Snapshot:
    snap, _ = step(
        Snapshot.empty(),
        spawn(ROOT),
        spawn(WORKER, ROOT),
        spawn(OTHER_ROOT),
        spawn(OTHER_WORKER, OTHER_ROOT),
        *armed,
    )
    return snap


def arm(session: str, *grants: Any) -> GrantsArmed:
    return GrantsArmed(session_id=session, grants=grants, at=10.0)


def run_granted(command: Command, who: NodeId = WORKER) -> CommandGrantedRun:
    return CommandGrantedRun(node_id=who, command=command, request_id="rq", at=100.0)


def refused_with(snap: Snapshot, intent: CommandGrantedRun) -> CommandRefusal | object | None:
    """What the reply says, after checking nothing was recorded or ordered."""
    after, effects = step(snap, intent)
    assert after.commands == snap.commands
    assert not any(isinstance(e, CommandToRun) for e in effects), effects
    (settled,) = effects
    assert isinstance(settled, CommandSettled) and settled.command_id == intent.command.id
    return settled.refusal


# -- the run order ----------------------------------------------------------------


@pytest.mark.parametrize("who", [WORKER, ROOT])
def test_an_armed_grant_is_recorded_running_and_ordered_to_run(who: NodeId) -> None:
    snap = world(arm(S, GH_DIFF, GH_VIEW))
    handed = granted_command(1, who)

    after, effects = step(snap, run_granted(handed, who))

    held = after.commands[cid(1)]
    assert held.state is CommandState.RUNNING
    assert held.asker == who and held.asked_at == 100.0
    assert handed.run is not None
    assert held.run == dataclasses.replace(handed.run, started_at=100.0)
    assert effects == (CommandSettled("rq", cid(1)), CommandToRun(command=held))
    assert not held.edited


def test_the_record_is_built_again_and_nothing_else_handed_in_is_kept() -> None:
    snap = world(arm(S, GH_VIEW))
    handed = granted_command(1, first_delivered_at=5.0, stop_asked_at=4.0)

    after, _ = step(snap, run_granted(handed))

    held = after.commands[cid(1)]
    assert held.first_delivered_at is None and held.stop_asked_at is None


# -- the refusals ----------------------------------------------------------------


def test_an_unarmed_grant_is_refused() -> None:
    assert refused_with(world(), run_granted(granted_command(1))) is CommandRefusal.NOT_ARMED
    armed_another = world(arm(S, GH_DIFF))
    assert refused_with(armed_another, run_granted(granted_command(1))) is (
        CommandRefusal.NOT_ARMED
    )


def test_another_sessions_grant_is_refused() -> None:
    snap = world(arm(T, GH_VIEW))

    assert refused_with(snap, run_granted(granted_command(1))) is CommandRefusal.NOT_ARMED
    # And the session it was armed for runs it.
    _, effects = step(snap, run_granted(granted_command(1, OTHER_WORKER), OTHER_WORKER))
    assert any(isinstance(e, CommandToRun) for e in effects)


def test_a_grant_is_matched_whole_and_not_by_its_line() -> None:
    """The same line resolved to another program is another grant."""
    snap = world(arm(S, GH_VIEW))
    planted = _grant(program="/home/me/bin/gh")

    assert planted.template == GH_VIEW.template
    assert refused_with(snap, run_granted(granted_command(1, under=planted))) is (
        CommandRefusal.NOT_ARMED
    )


def test_an_asker_cannot_run_a_command_it_names_another_as_asking() -> None:
    snap = world(arm(S, GH_VIEW))

    assert refused_with(snap, run_granted(granted_command(1, ROOT), WORKER)) is (
        CommandRefusal.ANOTHER_ASKER
    )


def test_a_run_that_is_not_granted_is_refused() -> None:
    snap = world(arm(S, GH_VIEW))
    operators = Run(text="make", shell="/bin/sh", cwd="/w", timeout_s=600, started_at=1.0)

    for handed in (
        granted_command(1, run=None),
        granted_command(1, run=operators, asked="make"),
        granted_command(1, asked="gh pr view 1 --repo acme/api"),
    ):
        assert refused_with(snap, run_granted(handed)) is CommandRefusal.NOT_GRANTED


def test_one_command_of_a_session_runs_at_a_time_granted_or_not() -> None:
    snap, _ = step(world(arm(S, GH_VIEW)), run_granted(granted_command(1)))

    assert refused_with(snap, run_granted(granted_command(2))) is (
        CommandRefusal.ALREADY_RUNNING_IN_SESSION
    )


def test_an_id_already_held_or_malformed_and_a_bad_timeout_are_refused() -> None:
    snap, _ = step(world(arm(S, GH_VIEW)), CommandRequested(WORKER, granted_command(1), None, 1.0))
    assert refused_with(snap, run_granted(granted_command(1))) is CommandRefusal.ALREADY_ASKED
    malformed = dataclasses.replace(granted_command(2), id="../../etc")
    assert refused_with(snap, run_granted(malformed)) is CommandRefusal.BAD_ID
    slow = granted_command(3)
    assert slow.run is not None
    slow = dataclasses.replace(slow, run=dataclasses.replace(slow.run, timeout_s=7.0))
    assert refused_with(snap, run_granted(slow)) is CommandRefusal.BAD_TIMEOUT


# -- arming -----------------------------------------------------------------------


def test_only_the_operator_arms_and_the_set_replaces_what_was_armed() -> None:
    snap = world(arm(S, GH_VIEW))
    by_agent = GrantsArmed(session_id=S, grants=(GH_DIFF,), at=11.0, node_id=WORKER)

    assert step(snap, by_agent)[0] is snap
    replaced, _ = step(snap, arm(S, GH_DIFF))
    assert replaced.nodes[ROOT].armed_grants == (GH_DIFF,)
    disarmed, _ = step(replaced, arm(S))
    assert refused_with(disarmed, run_granted(granted_command(1, under=GH_DIFF))) is (
        CommandRefusal.NOT_ARMED
    )


def test_more_grants_than_a_session_may_have_and_an_unknown_session_arm_nothing() -> None:
    snap = world()
    too_many = tuple(_grant(f"gh pr view {{number}} --repo acme/r{i}") for i in range(13))
    assert len(too_many) > grant.MAX_TEMPLATES

    assert step(snap, arm(S, *too_many))[0] is snap
    assert step(snap, arm("nobody", GH_VIEW))[0] is snap


def test_a_resumed_session_has_nothing_armed_until_armed_again() -> None:
    """O1: a grant not confirmed again at resume is not offered."""
    snap, _ = step(world(arm(S, GH_VIEW)), spawn(ROOT))

    assert snap.nodes[ROOT].armed_grants == ()
    assert refused_with(snap, run_granted(granted_command(1))) is CommandRefusal.NOT_ARMED


# -- the operator's path ----------------------------------------------------------


def test_an_operator_approval_is_unchanged_by_armed_grants() -> None:
    asked = granted_command(1, run=None, asked="make install")
    snap, _ = step(world(arm(S, GH_VIEW)), CommandRequested(WORKER, asked, None, 1.0))

    after, effects = step(
        snap, CommandApproved(cid(1), "make install", "/bin/zsh", "/w", 600, 200.0)
    )

    held = after.commands[cid(1)]
    assert held.run is not None and held.run.approval == BY_OPERATOR
    assert effects == (CommandToRun(command=held),)
    # An agent still cannot approve, armed grants or not.
    agent_approval = CommandApproved(
        cid(1), "make install", "/bin/zsh", "/w", 600, 200.0, node_id=WORKER
    )
    assert step(snap, agent_approval)[0] is snap


# -- through the store's door -----------------------------------------------------


def test_a_grant_is_held_and_run_as_typed_even_where_drawable_would_rewrite_it() -> None:
    """
    ``store._drawable`` writes again the backslash of a written-out escape. A
    grant is matched and run as typed, so it is not rewritten on the way in,
    armed or carried by a run.
    """
    odd = _grant("gh api {path} --jq .a\\u0000")
    store = Store()
    for intent in (spawn(ROOT), spawn(WORKER, ROOT), arm(S, odd)):
        store.apply(intent)

    store.apply(run_granted(granted_command(1, under=odd, values=(("path", "repos/a"),))))

    held = store.snapshot().commands[cid(1)]
    assert held.run is not None and isinstance(held.run.approval, Granted)
    assert held.run.approval.grant == odd
    assert held.run.approval.argv[-1] == ".a\\u0000"
