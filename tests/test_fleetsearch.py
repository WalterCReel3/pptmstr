"""
Fleet search (``pptmstr.fleetsearch``): what it reads, what it names, how it ranks.

The first three tests answer the question the build plan put first: is a closed
card's board in the store before it is resumed? A card recalled from its file has
none; a card that ran in this process and was then closed keeps its own; and the
one path that brings a board into the store is the pool's take.
"""

from __future__ import annotations

import ast
import dataclasses
import math
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from pptmstr import fleetsearch, tree
from pptmstr.channels.records import Channel
from pptmstr.command import Command
from pptmstr.fleetsearch import PER_SESSION, TOTAL, Field, Kind, matches, search
from pptmstr.intents import (
    AgentFinished,
    AgentRemoved,
    AgentSpawned,
    FailedSessionClosed,
    SessionDetached,
    SessionRecalled,
    TaskDeclared,
)
from pptmstr.model import (
    AgentState,
    Concern,
    Decision,
    NodeId,
    Recalled,
    Snapshot,
    Standing,
    Task,
)
from pptmstr.store import _apply
from pptmstr.ui import projects

ROOT: NodeId = ("sess-1", None)
CHILD: NodeId = ("sess-1", "agent-a")
OTHER: NodeId = ("sess-2", None)
PKG = Path(fleetsearch.__file__).resolve().parent


def spawn(node: NodeId, parent: NodeId | None = None, task: str = "a session") -> AgentSpawned:
    return AgentSpawned(node_id=node, parent=parent, task=task, model="m", started_at=0.0)


def reduced(*steps: tuple[float, object], snap: Snapshot | None = None) -> Snapshot:
    """Apply each intent at its own monotonic instant, so ``state_since`` is chosen."""
    world = snap or Snapshot.empty()
    for at, intent in steps:
        world, _ = _apply(world, intent, at)  # type: ignore[arg-type]
    return world


def declared(task_id: str, title: str, by: NodeId = ROOT, **fields: Any) -> TaskDeclared:
    return TaskDeclared(Task(id=task_id, title=title, **fields), by)


def find(snap: Snapshot, query: str, now: float = 100.0, wall: float = 1e9) -> fleetsearch.Found:
    return search(snap, query, now, wall)


def named(found: fleetsearch.Found) -> list[tuple[NodeId, Kind, str | None]]:
    return [(h.session, h.kind, h.item) for h in found.hits]


# -- is a closed card's board in the store before it is resumed? ------------


def test_a_recalled_card_holds_no_board_and_is_reported_unsearched() -> None:
    """
    (a) A card recalled at startup and never resumed: ``SessionRecalled`` carries no
    board, so nothing of it is in the store, and the answer names it as unloaded
    whether or not the query matched it.
    """
    snap = reduced(
        (0.0, SessionRecalled("cr", "rebuild the parser", "m", Recalled(last_active=10.0))),
        (1.0, spawn(ROOT, task="live work")),
        (2.0, declared("t1", "live task")),
    )
    assert not any(t.belongs_to("cr") for t in snap.tasks.values())

    found = find(snap, "parser")
    assert named(found) == [(("cr", None), Kind.SESSION, None)]
    assert found.unloaded == (("cr", None),)

    unmatched = find(snap, "live")
    assert ("cr", None) not in {h.session for h in unmatched.hits}
    assert unmatched.unloaded == (("cr", None),)


def test_a_card_that_ran_here_and_was_closed_keeps_its_board_and_is_searched() -> None:
    """
    (b) The record's "board not loaded" is wrong for this kind of closed card: the
    store keeps the board of a session closed in this process, so it is searched
    and not reported unloaded.
    """
    snap = reduced(
        (0.0, spawn(ROOT)),
        (1.0, declared("t1", "land PR 4521")),
        (2.0, AgentFinished(ROOT, AgentState.DONE, ended_at=2.0)),
    )
    assert snap.nodes[ROOT].state is AgentState.DONE
    assert snap.nodes[ROOT].recalled is None
    assert "t1" in snap.tasks

    found = find(snap, "4521")
    assert named(found) == [(ROOT, Kind.TASK, "t1")]
    assert found.unloaded == ()


# Every state a session's end reaches the store as: ``AgentFinished`` carries DONE
# (closed), FAILED (an error result, a run that died, a session that never started)
# or CANCELLED (a cancelled run), and RATE_LIMITED is an end it may carry although
# it is not terminal.
ENDS = sorted(
    {s for s in AgentState if s.is_terminal} | {AgentState.RATE_LIMITED}, key=lambda s: s.value
)


@pytest.mark.parametrize("end", ENDS, ids=lambda s: s.value)
def test_a_card_that_ran_here_keeps_its_board_whatever_it_ended_as(end: AgentState) -> None:
    """
    (b) for every end, and for a sub-agent's end under it: ``AgentFinished`` changes
    the record and never the task map, so the board stays in the store, is
    searched, and the card is not reported unloaded.
    """
    snap = reduced(
        (0.0, spawn(ROOT)),
        (0.5, spawn(CHILD, parent=ROOT, task="helper")),
        (1.0, declared("t1", "land PR 4521")),
        (1.5, declared("t2", "child needle 77", by=CHILD)),
        (2.0, AgentFinished(CHILD, end, ended_at=2.0, error="x")),
        (2.5, AgentFinished(ROOT, end, ended_at=2.5, error="x")),
    )
    assert snap.nodes[ROOT].state is end
    assert {"t1", "t2"} <= set(snap.tasks)

    assert named(find(snap, "4521")) == [(ROOT, Kind.TASK, "t1")]
    assert named(find(snap, "needle 77")) == [(ROOT, Kind.TASK, "t2")]
    assert find(snap, "4521").unloaded == ()


def test_a_failed_card_closed_with_no_run_keeps_its_board() -> None:
    """
    The other end the reducer has: ``FailedSessionClosed`` turns a FAILED root with
    no run into DONE, and its board stays and is searched like any closed card's.
    """
    snap = reduced(
        (0.0, spawn(ROOT)),
        (1.0, declared("t1", "land PR 4521")),
        (2.0, AgentFinished(ROOT, AgentState.FAILED, ended_at=2.0, error="died")),
        (3.0, FailedSessionClosed(ROOT, run_held=False)),
    )
    assert snap.nodes[ROOT].state is AgentState.DONE
    found = find(snap, "4521")
    assert named(found) == [(ROOT, Kind.TASK, "t1")]
    assert found.unloaded == ()


def test_a_removed_session_keeps_its_tasks_and_is_not_searched() -> None:
    """
    ``AgentRemoved`` (which nothing emits) takes the record away and leaves the
    tasks. With no root the session is on no fleet, so it is neither searched nor
    reported unloaded: it is gone, not unloaded.
    """
    snap = reduced(
        (0.0, spawn(ROOT)),
        (1.0, declared("t1", "land PR 4521")),
        (2.0, AgentFinished(ROOT, AgentState.DONE, ended_at=2.0)),
        (3.0, AgentRemoved(ROOT)),
    )
    assert ROOT not in snap.nodes
    assert "t1" in snap.tasks
    found = find(snap, "4521")
    assert found.hits == ()
    assert found.unloaded == ()


def test_unloaded_is_read_from_the_store_and_not_from_recalled() -> None:
    """
    Were a board for a recalled card ever in the store, it would be searched and
    not reported unloaded: the answer follows the store, not the record's account.
    """
    snap = reduced((0.0, SessionRecalled("cr", "a task", "m", Recalled())))
    task = Task(id="t9", title="restored needle", declared_by=("cr", None))
    snap = dataclasses.replace(snap, tasks=MappingProxyType({"t9": task}))
    found = find(snap, "needle")
    assert named(found) == [(("cr", None), Kind.TASK, "t9")]
    assert found.unloaded == ()


def _calls_to(name: str) -> set[tuple[str, str]]:
    """Every (module path, enclosing function) in ``pptmstr/`` that constructs ``name``."""
    sites: set[tuple[str, str]] = set()
    for path in sorted(PKG.rglob("*.py")):
        module = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(module):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == name
                ):
                    sites.add((str(path.relative_to(PKG)), fn.name))
    return sites


def test_only_the_pools_take_brings_a_board_into_the_store() -> None:
    """
    (c) ``BoardRestored`` is built in one place, ``app._open_board_log``, which runs
    when the pool takes a session. Nothing in ``fleetsync`` (or anywhere else) brings
    a closed card's board in. If this fails, a new restore path exists, and whether
    a recalled card is still "unloaded" has to be read again: ``Found.unloaded`` is
    computed from what the store holds, so it stays truthful, but the record's
    reasoning will not be.
    """
    assert _calls_to("BoardRestored") == {("app.py", "_open_board_log")}


# -- what is searched -----------------------------------------------------------


def test_a_session_taken_off_the_fleet_is_not_searched() -> None:
    snap = reduced(
        (0.0, spawn(ROOT, task="find me")),
        (1.0, declared("t1", "find me too")),
        (2.0, AgentFinished(ROOT, AgentState.DONE, ended_at=2.0)),
        (3.0, SessionDetached("sess-1")),
    )
    assert snap.off_fleet("sess-1")
    assert "t1" in snap.tasks
    assert find(snap, "find").hits == ()


def test_no_hit_names_a_sub_agent_and_its_task_is_named_under_the_root() -> None:
    """
    A sub-agent that has ended is the one ``fleet_view.fold`` hides. Its task title
    matches the query; no hit names it, and the task it declared is a hit on the
    root's board.
    """
    snap = reduced(
        (0.0, spawn(ROOT, task="lead")),
        (1.0, AgentSpawned(CHILD, ROOT, "quiet builder", "m", 1.0, agent_type="quiet")),
        (2.0, declared("t1", "quiet work", by=CHILD)),
        (3.0, AgentFinished(CHILD, AgentState.DONE, ended_at=3.0)),
    )
    found = find(snap, "quiet")
    assert named(found) == [(ROOT, Kind.TASK, "t1")]
    assert all(h.session[1] is None for h in found.hits)


def test_every_source_a_pane_draws_is_searched() -> None:
    snap = reduced(
        (0.0, spawn(ROOT, task="lead")),
        (0.5, spawn(OTHER, task="peer")),
        (
            1.0,
            declared("t1", "title", detail="alpha-detail", property="beta-property"),
        ),
    )
    # A result and not_run arrive with a completion; set on the record directly.
    done = dataclasses.replace(snap.tasks["t1"], result="gamma-result", not_run="delta-notrun")
    snap = dataclasses.replace(snap, tasks=MappingProxyType({"t1": done}))
    note_on_task = Concern(
        "c1", ROOT, ROOT, "eps-subject", "zeta-body", 1.0, task_id="t1", channel=None
    )
    loose = Concern("c2", ROOT, ROOT, "etaone-subject", "theta-body", 1.0, channel=None)
    link = Channel("k1", "iota-link", frozenset({"sess-1", "sess-2"}), "kappa-charter", 1.0)
    mail = Concern(
        "c3", OTHER, ROOT, "lambda-subject", "mu-body", 2.0, channel="iota-link", link="k1"
    )
    decision = Decision(
        id="d1",
        asker=CHILD,
        question="nu-question",
        blocks=(),
        if_unanswered="xi-unanswered",
        evidence="omicron-evidence",
        recommendation="pi-recommendation",
        standing=Standing.TAKEN,
        reversible=True,
        raised_at=1.0,
        body="upsilon-body",
    )
    command = Command("m1", ROOT, "rho-asked", "sigma-reason", "tau-expects", 1.0)
    snap = dataclasses.replace(
        snap,
        concerns=MappingProxyType({"c1": note_on_task, "c2": loose, "c3": mail}),
        channels=MappingProxyType({"k1": link}),
        decisions=MappingProxyType({"d1": decision}),
        commands=MappingProxyType({"m1": command}),
    )

    expect = {
        "alpha": (Kind.TASK, "t1"),
        "beta": (Kind.TASK, "t1"),
        "gamma": (Kind.TASK, "t1"),
        "delta": (Kind.TASK, "t1"),
        "eps": (Kind.TASK, "t1"),
        "zeta": (Kind.TASK, "t1"),
        "etaone": (Kind.NOTE, "c2"),
        "theta": (Kind.NOTE, "c2"),
        "nu-": (Kind.DECISION, "d1"),
        "xi-": (Kind.DECISION, "d1"),
        "omicron": (Kind.DECISION, "d1"),
        "pi-": (Kind.DECISION, "d1"),
        "upsilon": (Kind.DECISION, "d1"),
        "rho": (Kind.COMMAND, "m1"),
        "sigma": (Kind.COMMAND, "m1"),
        "tau": (Kind.COMMAND, "m1"),
    }
    for word, (kind, item) in expect.items():
        assert named(find(snap, word)) == [(ROOT, kind, item)], word

    # A link is named on each member's card, and its mail is searched with it.
    for word in ("iota", "kappa", "lambda", "mu-"):
        assert sorted(named(find(snap, word))) == sorted(
            [(ROOT, Kind.LINK, "k1"), (OTHER, Kind.LINK, "k1")]
        ), word


def test_a_recalled_cards_last_message_and_project_are_searched() -> None:
    snap = reduced(
        (
            0.0,
            SessionRecalled(
                "cr",
                "a task",
                "m",
                Recalled(last_message="please rerun the flaky test"),
                cwd="/work/holond-site/sub",
                session_base="/work/holond-site",
            ),
        ),
    )
    assert named(find(snap, "flaky")) == [(("cr", None), Kind.SESSION, None)]
    assert named(find(snap, "holond-site")) == [(("cr", None), Kind.SESSION, None)]
    assert find(snap, "sub").hits == ()


# -- matching -------------------------------------------------------------------


def test_every_word_must_match_and_none_may_straddle_two_fields() -> None:
    snap = reduced(
        (0.0, spawn(ROOT, task="lead")),
        (1.0, declared("t1", "Fix the parser", detail="ticket ABC-12")),
    )
    assert named(find(snap, "FIX abc-12")) == [(ROOT, Kind.TASK, "t1")]
    assert find(snap, "fix nothing").hits == ()
    # "parser" ends one field and "ticket" begins the next; "rticket" is in neither.
    assert find(snap, "rticket").hits == ()


def test_an_empty_query_finds_nothing_and_an_empty_filter_hides_nothing() -> None:
    snap = reduced((0.0, spawn(ROOT, task="lead")))
    assert find(snap, "   ").hits == ()
    assert matches("", "anything")
    assert matches("  ", "")
    assert not matches("x", "")


# -- ranking and bounds -----------------------------------------------------------


def test_card_title_ranks_before_task_title_before_other_text() -> None:
    snap = reduced(
        (0.0, spawn(ROOT, task="other work")),
        (0.0, spawn(OTHER, task="widget session")),
        (1.0, declared("t1", "widget task", detail="widget again")),
        (2.0, declared("t2", "plain", detail="widget detail")),
    )
    found = find(snap, "widget")
    assert [(h.session, h.item, h.field) for h in found.hits] == [
        (OTHER, None, Field.CARD_TITLE),
        (ROOT, "t1", Field.TASK_TITLE),
        (ROOT, "t2", Field.TEXT),
    ]


def test_recency_breaks_ties_each_on_its_own_clock() -> None:
    """
    A live record's ``state_since`` is read against the monotonic ``now``, a recalled
    card's ``last_active`` against the wall clock. A recalled card whose file gave no
    time sorts last.
    """
    snap = reduced(
        (10.0, spawn(ROOT, task="shared name")),
        (90.0, spawn(OTHER, task="shared name")),
        (0.0, SessionRecalled("old", "shared name", "m", Recalled(last_active=1000.0))),
        (0.0, SessionRecalled("fresh", "shared name", "m", Recalled(last_active=1995.0))),
        (0.0, SessionRecalled("timeless", "shared name", "m", Recalled())),
    )
    found = search(snap, "shared", now=100.0, wall=2000.0)
    # Ages: fresh 5, OTHER 10, ROOT 90, old 1000, timeless inf.
    assert [h.session[0] for h in found.hits] == ["fresh", "sess-2", "sess-1", "old", "timeless"]


def test_hits_are_bounded_per_session_and_in_all_and_the_cut_is_counted() -> None:
    steps: list[tuple[float, object]] = [(0.0, spawn(ROOT, task="lead"))]
    steps += [(1.0, declared(f"t{i}", f"needle {i}")) for i in range(PER_SESSION + 3)]
    snap = reduced(*steps)
    found = find(snap, "needle")
    assert len(found.hits) == PER_SESSION
    assert found.more == {"sess-1": 3}
    assert found.more_total == 0

    many: list[tuple[float, object]] = [
        (0.0, spawn((f"s{i}", None), task="needle")) for i in range(TOTAL + 2)
    ]
    wide = find(reduced(*many), "needle")
    assert len(wide.hits) == TOTAL
    assert wide.more_total == 2
    assert wide.more == {}


# -- one name for a session, and the fleet's cards ----------------------------------


@pytest.mark.parametrize(
    ("task", "cwd", "base", "project"),
    [
        ("deploy lead", "/w/acme/sub", "/w/acme", "acme"),
        ("deploy lead", "/w/acme/sub", None, "sub"),
        ("", "/", None, "/"),
        ("", None, None, ""),
    ],
)
def test_the_card_the_search_hit_and_the_peer_identity_name_a_session_alike(
    task: str, cwd: str | None, base: str | None, project: str
) -> None:
    """
    One record, named by the fleet card, by a search hit on it and by the
    identity another lead is shown. The peer's title is the card's except where
    the card falls back to the session id: the peer's description says the id
    already, so its title is then empty.
    """
    from pptmstr.effects import peer_identity
    from pptmstr.ui.session_menu import card_title

    snap = reduced((0.0, AgentSpawned(ROOT, None, task, "m", 0.0, cwd=cwd, session_base=base)))
    rec = snap.nodes[ROOT]
    card = card_title(rec)
    assert card == (task or ROOT[0])

    (hit,) = [h for h in search(snap, card, 1.0, 0.0).hits if h.kind is Kind.SESSION]
    assert hit.label == card == fleetsearch.card_title(rec)

    peer = peer_identity(snap, ROOT[0])
    assert peer.title == task
    assert peer.project == fleetsearch.project_name(rec) == project


def test_the_sessions_searched_are_the_fleets_cards() -> None:
    """
    A live root, a sub-agent, a recalled card and a root taken off the fleet: the
    cards are the live root and the recalled one, and fleet search reads those
    and no other session.
    """
    snap = reduced(
        (0.0, spawn(ROOT, task="lead")),
        (0.5, spawn(OTHER, task="other lead")),
        (1.0, AgentSpawned(CHILD, ROOT, "builder", "m", 1.0)),
        (1.5, SessionRecalled("old", "recalled", "m", Recalled())),
        (2.0, AgentFinished(OTHER, AgentState.DONE, ended_at=2.0)),
        (3.0, SessionDetached(OTHER[0])),
    )
    assert snap.off_fleet(OTHER[0])
    assert snap.fleet_roots() == (ROOT, ("old", None))
    assert projects.roots(snap) == [ROOT, ("old", None)]
    # The task of the session taken off the fleet is in the store and not found.
    assert fleetsearch.search(snap, "other lead", 3.0, 0.0).hits == ()
    assert [h.session for h in fleetsearch.search(snap, "lead", 3.0, 0.0).hits] == [ROOT]


def test_project_name_is_project_keys_without_the_disk(tmp_path: Path) -> None:
    cwd = tmp_path / "proj" / "deeper"
    cwd.mkdir(parents=True)
    snap = reduced(
        (
            0.0,
            AgentSpawned(
                ROOT, None, "t", "m", 0.0, cwd=str(cwd), session_base=tree.session_base(str(cwd))
            ),
        )
    )
    assert fleetsearch.project_name(snap.nodes[ROOT]) == projects.project_key(str(cwd))


def test_an_unknown_age_is_infinite_not_zero() -> None:
    snap = reduced((0.0, SessionRecalled("cr", "x", "m", Recalled())))
    assert fleetsearch._age(snap.nodes[("cr", None)], 0.0, 0.0) == math.inf
