"""
HEALTH for a session recalled from its file.

The pane's ordinary reading is of a record this process filled in: a state, a
duration on the store's clock, a context reading, usage. A recalled record has
the defaults of all four, and what is pinned here is that none of them is drawn
as though it were measured -- and that the pane reads no clock of its own.

Drawing is exercised through ``tests/test_ui_text.said_by``, with ``imgui``
replaced: it says what was drawn and which controls, not what it looked like.
"""

from __future__ import annotations

import dataclasses
from unittest.mock import MagicMock

import pytest

from pptmstr.gate.policy import Policy
from pptmstr.intents import ConnectorCallEnded, ConnectorsPolled, ModelReported
from pptmstr.model import (
    ConnectorCall,
    ConnectorHealth,
    ConnectorReading,
    EndedHow,
    LaunchSpec,
    NodeId,
    Recalled,
    Snapshot,
)
from pptmstr.store import Store
from pptmstr.theme import STATE_LABEL
from pptmstr.ui import health, session_menu, widgets
from tests.test_ui_text import (
    CLOSED_ROOT,
    FROM_FILE,
    RAN_ROOT,
    WALL_NOW,
    Said,
    recalled_snapshot,
    run,
    said_by,
)


def _drawn(
    monkeypatch: pytest.MonkeyPatch,
    snap: Snapshot,
    node: NodeId,
    *,
    now_wall: float | None = WALL_NOW,
    policy: Policy | None = None,
    press: str | None = None,
) -> tuple[Said, MagicMock]:
    fork = MagicMock()
    actions = health.HealthActions(
        interrupt=MagicMock(), close=MagicMock(), fork=fork, revoke_policy=MagicMock()
    )
    cell = MagicMock()
    monkeypatch.setattr(health, "context_cell", cell)

    def draw() -> None:
        if press is not None:
            health.imgui.button.side_effect = lambda label, *a: label == press
        health.draw(snap, node, actions, 9_000.0, policy, now_wall)

    said = said_by(monkeypatch, draw, health)
    said.calls.extend("context_cell" for _ in cell.mock_calls)
    return said, fork


def test_a_closed_session_reads_what_its_file_said_under_its_own_names(monkeypatch) -> None:
    said, _ = _drawn(monkeypatch, recalled_snapshot(), CLOSED_ROOT)

    # A task typed on two lines is a title on one.
    assert said.strings[0] == "port the parser"
    assert said.strings[2:] == [
        "closed — not loaded; Resume… to continue",
        "last active: 3h02m ago",
        "its last run ended when it was closed",
        "claude-opus-5",
        "/w/project",
        "gate: permissive, as the session file last recorded",
        "$1.25 as the session file recorded, an estimate; it may double-count across resumes",
        "fork",
    ]
    assert "context_cell" not in said.calls


def test_a_file_that_said_nothing_is_drawn_as_not_known_and_never_as_a_default(
    monkeypatch,
) -> None:
    """
    ``Recalled()`` is every field at "the file did not say". The record beside it
    reads STRICT, zero cost and a start at zero, and none of those is a fact.
    """
    snap = recalled_snapshot(Recalled())
    assert snap.nodes[CLOSED_ROOT].policy is Policy.STRICT

    said, _ = _drawn(monkeypatch, snap, CLOSED_ROOT)

    assert "last active: not known" in said.strings
    assert "gate: not known" in said.strings and not said.has("strict")
    assert not said.has("$") and not said.has("estimate")
    assert said.has("not recorded how its last run ended")


def test_the_age_comes_from_the_wall_clock_it_is_handed_and_no_other(monkeypatch) -> None:
    """
    9000 seconds is the store's clock in ``_drawn``. A duration drawn from it, or
    from a clock the pane read for itself, is the time since boot wearing a
    session's name.
    """
    import time

    monkeypatch.setattr(time, "time", lambda: pytest.fail("the pane read a clock"))
    snap = recalled_snapshot()

    later, _ = _drawn(monkeypatch, snap, CLOSED_ROOT, now_wall=WALL_NOW + 3600.0)
    unknown, _ = _drawn(monkeypatch, snap, CLOSED_ROOT, now_wall=None)

    assert "last active: 4h02m ago" in later.strings
    assert "last active: not known" in unknown.strings
    assert not later.has("2h30m") and not unknown.has("2h30m")


def test_a_closed_session_that_had_failed_says_what_it_said(monkeypatch) -> None:
    failed = dataclasses.replace(FROM_FILE, ended_how=EndedHow.FAILED, error="the API\nsaid\x00 no")
    said, _ = _drawn(monkeypatch, recalled_snapshot(failed), CLOSED_ROOT)

    assert "its last run ended when it failed" in said.strings
    # The NUL is written out where the record entered the store (``store._drawable``).
    assert "it said: the API said\\u0000 no" in said.strings

    # Closed after it failed: the file's end reads closed and keeps the text.
    # Both are said, or the pane calls a session that died an ordinary close.
    closed = dataclasses.replace(failed, ended_how=EndedHow.CLOSED)
    said, _ = _drawn(monkeypatch, recalled_snapshot(closed), CLOSED_ROOT)
    assert "its last run ended when it was closed" in said.strings
    assert "it had failed before it was closed: the API said\\u0000 no" in said.strings
    assert not said.has("it said")

    # An error beside an end that is neither is not that run's failure.
    for how in (EndedHow.SHUTDOWN, None):
        other = dataclasses.replace(failed, ended_how=how)
        said, _ = _drawn(monkeypatch, recalled_snapshot(other), CLOSED_ROOT)
        assert not said.has("it said") and not said.has("it had failed")


def test_fork_is_the_only_lever_on_a_closed_session_and_it_works(monkeypatch) -> None:
    snap = recalled_snapshot()
    said, fork = _drawn(monkeypatch, snap, CLOSED_ROOT, press="fork")

    labels = [s for s in said.strings if s in {"interrupt", "close", "fork", "narrow to strict"}]
    assert labels == ["fork"]
    fork.assert_called_once_with(LaunchSpec.from_record(snap.nodes[CLOSED_ROOT]))
    assert fork.call_args.args[0].template == "feature"


def test_a_file_with_no_task_offers_no_fork_and_says_why(monkeypatch) -> None:
    snap = recalled_snapshot(task="  ")
    said, fork = _drawn(monkeypatch, snap, CLOSED_ROOT, press="fork")

    assert said.strings[0] == health.NO_TASK
    assert session_menu.TASK_NOT_RECORDED in said.strings and "begin_disabled" in said.calls
    fork.assert_not_called()


def test_a_title_that_is_only_the_clis_label_is_not_forked_from_and_says_why(monkeypatch) -> None:
    """
    A session first run under an older build has no task on file, and its card is
    titled with the CLI's summary of the conversation. Fork launches the record's
    task as a prompt in one press, so the button is greyed before the press, with
    the card menu's own reason -- not left live for the app to refuse afterwards.
    """
    labelled = dataclasses.replace(FROM_FILE, task_recorded=False)
    snap = recalled_snapshot(labelled)
    root = snap.nodes[CLOSED_ROOT]
    assert root.task.strip() and root.model.strip(), "a title and a model are both there"

    said, fork = _drawn(monkeypatch, snap, CLOSED_ROOT, press="fork")

    assert "begin_disabled" in said.calls and "end_disabled" in said.calls
    assert session_menu.TASK_NOT_RECORDED in said.strings
    fork.assert_not_called()

    # The control: the same file with its task recorded forks.
    recorded = recalled_snapshot(dataclasses.replace(FROM_FILE, task_recorded=True))
    said, fork = _drawn(monkeypatch, recorded, CLOSED_ROOT, press="fork")
    assert "begin_disabled" not in said.calls and not said.has("not recorded")
    fork.assert_called_once()


def test_health_and_the_card_menu_grey_fork_on_the_same_closed_cards(monkeypatch) -> None:
    """
    One predicate, asked by both. Wherever the menu refuses Fork on a closed card,
    HEALTH refuses it in the same words; and HEALTH's one refusal of its own, a file
    with no model, is said as that and not as a missing task.
    """
    for recalled, file in (
        (FROM_FILE, {}),
        (dataclasses.replace(FROM_FILE, task_recorded=False), {}),
        (dataclasses.replace(FROM_FILE, task_recorded=True), {}),
        (FROM_FILE, {"task": "  "}),
        (Recalled(), {}),
    ):
        root = recalled_snapshot(recalled, **file).nodes[CLOSED_ROOT]
        item = session_menu.find(session_menu.entries(root, None), session_menu.Action.FORK)
        assert item is not None
        assert health.fork_refusal(root) == item.refused, (recalled, file)
        assert (item.refused is not None) == session_menu.task_missing(root)

    no_model = recalled_snapshot(model="").nodes[CLOSED_ROOT]
    assert not session_menu.task_missing(no_model)
    assert health.fork_refusal(no_model) == health.NO_MODEL
    said, fork = _drawn(monkeypatch, recalled_snapshot(model=""), CLOSED_ROOT, press="fork")
    assert health.NO_MODEL in said.strings and "begin_disabled" in said.calls
    fork.assert_not_called()


def test_a_closed_sessions_cost_is_said_with_the_caveat_details_gives_it(monkeypatch) -> None:
    """
    The file's figure is summed across runs and a resume can count a turn twice.
    Details says so beside the number; the same number here said less.
    """
    from pptmstr.ui import session_details

    said, _ = _drawn(monkeypatch, recalled_snapshot(), CLOSED_ROOT)
    (cost,) = [s for s in said.strings if s.startswith("$1.25")]
    caveat = "it may double-count across resumes"
    assert caveat in cost and "an estimate" in cost

    rows = session_details._spend_rows(recalled_snapshot(), recalled_snapshot().nodes[CLOSED_ROOT])
    assert any(caveat in str(row) for row in rows), "the words are Details' words"


def test_a_session_that_ran_here_is_drawn_as_it_always_was(monkeypatch) -> None:
    """The control: the closed reading is the recalled record's and nobody else's."""
    store = Store()
    run(store, cost=2.0)
    said, _ = _drawn(monkeypatch, store.snapshot(), RAN_ROOT, policy=Policy.STRICT)

    assert "$2.00" in said.strings and said.has(" in · ") and "gate: strict" in said.strings
    assert "context_cell" in said.calls
    assert {"interrupt", "close", "fork"} <= set(said.strings)
    assert not said.has("closed —") and not said.has("session file")
    assert health.recalled_lines(store.snapshot().nodes[RAN_ROOT], WALL_NOW) == ()


# A reported id the alias "claude-sonnet-5" might resolve to, date stamp and all.
_REPORTED = "claude-sonnet-5-1-20261101"


def test_the_running_model_is_the_reported_one_once_there_is_one() -> None:
    store = Store()
    run(store)
    asked = store.snapshot().nodes[RAN_ROOT]
    assert widgets.running_model(asked) == "claude-sonnet-5"

    store.apply(ModelReported(RAN_ROOT, _REPORTED))
    reported = store.snapshot().nodes[RAN_ROOT]
    assert reported.model == "claude-sonnet-5", "the asked model is still on the record"
    assert widgets.running_model(reported) == _REPORTED


def test_the_health_line_names_the_asked_model_until_one_is_reported(monkeypatch) -> None:
    store = Store()
    run(store)
    before, _ = _drawn(monkeypatch, store.snapshot(), RAN_ROOT)
    assert "claude-sonnet-5" in before.strings

    store.apply(ModelReported(RAN_ROOT, _REPORTED))
    after, _ = _drawn(monkeypatch, store.snapshot(), RAN_ROOT)
    assert "claude-sonnet-5-1" in after.strings, "the reported id, its date stamp dropped"
    assert "claude-sonnet-5" not in after.strings


def test_a_recalled_sessions_model_line_reads_through_the_same_helper() -> None:
    """
    A recalled record never takes a report (the store refuses one), so the line is
    the file's model. The record is built with one here only to show the line
    reads ``running_model`` and not the asked field directly.
    """
    root = recalled_snapshot().nodes[CLOSED_ROOT]
    assert "claude-opus-5" in health.recalled_lines(root, WALL_NOW)

    told = dataclasses.replace(root, model_reported="claude-opus-5-5")
    lines = health.recalled_lines(told, WALL_NOW)
    assert "claude-opus-5-5" in lines and "claude-opus-5" not in lines


def test_healths_narrow_says_what_the_card_menus_row_for_it_says(monkeypatch) -> None:
    """
    One lever on two surfaces, described by one account: the menu's row keeps it
    as its note (drawn in no menu) and HEALTH draws it under its control: the gate
    narrows at once, the session restarts, and the restart's briefing is for strict.
    """
    from pptmstr.ui import session_menu

    store = Store()
    run(store, cost=2.0)
    snap = store.snapshot()
    root = snap.nodes[RAN_ROOT]

    for policy in (Policy.PERMISSIVE, Policy.AUTONOMOUS):
        facts = session_menu.Facts(snap=snap, contained=root.contained is True)
        row = session_menu.find(
            session_menu.entries(root, policy, facts), session_menu.Action.SET_GATE, Policy.STRICT
        )
        assert row is not None and row.label == "strict  restart" and not row.asks
        assert row.question == "Narrow to strict and restart"
        note = health.narrow_note(policy, root, snap)
        assert note == row.note
        assert note is not None and note.startswith(
            "Narrows the gate to strict at once and restarts the session under it;"
        )
        assert note.endswith("It resumes with a briefing for strict.")
        said, _ = _drawn(monkeypatch, snap, RAN_ROOT, policy=policy)
        assert "narrow to strict" in said.strings and note in said.strings

    # Nothing to narrow, no control and no sentence about one.
    assert health.narrow_note(Policy.STRICT) is None and health.narrow_note(None) is None
    said, _ = _drawn(monkeypatch, snap, RAN_ROOT, policy=Policy.STRICT)
    assert "narrow to strict" not in said.strings and not said.has("briefing")


def test_healths_narrow_says_what_the_restart_ends_and_that_it_drops_the_sandbox() -> None:
    """
    The brake restarts the session, so its note counts what that ends -- off
    the snapshot, sub-agents included -- and, from the sandboxed level, says
    the restarted process is not sandboxed.
    """
    from pptmstr.intents import AgentSpawned, ApprovalRequested, StateChanged
    from pptmstr.model import AgentState, PendingApproval

    store = Store()
    worker: NodeId = (RAN_ROOT[0], "agent-w")
    for node, parent in ((RAN_ROOT, None), (worker, RAN_ROOT)):
        store.apply(
            AgentSpawned(
                node_id=node,
                parent=parent,
                task="t",
                model="claude-sonnet-5",
                started_at=1.0,
                cwd="/w/project",
                policy=None if parent else Policy.AUTONOMOUS,
                contained=None if parent else True,
            ),
            now=1.0,
        )
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    for pid, node in (("p1", RAN_ROOT), ("p2", worker)):
        store.apply(
            ApprovalRequested(
                node,
                PendingApproval(
                    id=pid,
                    node=node,
                    tool_name="Bash",
                    tool_use_id=f"tu-{pid}",
                    raw_args={"command": "make"},
                    summary="Bash  make",
                    requested_at=2.0,
                ),
            ),
            now=2.0,
        )
    snap = store.snapshot()
    root = snap.nodes[RAN_ROOT]
    assert root.contained is True

    note = health.narrow_note(Policy.AUTONOMOUS, root, snap)
    assert note is not None
    assert "it ends the turn in progress, 2 approvals waiting and 1 worker," in note
    assert "it removes the sandbox." in note
    untold = health.narrow_note(Policy.AUTONOMOUS)
    assert untold is not None and "any turn in progress" in untold


# -- connector health (planning/2026-11-20-connectors-report-their-health.md, R5) ----

# ``_drawn`` draws at this store clock.
_NOW = 9_000.0


def _with_connectors(store: Store) -> None:
    """slack read connected then failed; jira read connected, and its last call failed."""
    store.apply(
        ConnectorsPolled(
            RAN_ROOT,
            (
                ConnectorReading("slack", "connected", None, 8_000.0),
                ConnectorReading("jira", "connected", None, 8_000.0),
            ),
            8_000.0,
        ),
        now=8_000.0,
    )
    store.apply(
        ConnectorsPolled(
            RAN_ROOT,
            (
                ConnectorReading("slack", "failed", "proxy said no\nsecond line", 8_900.0),
                ConnectorReading("jira", "connected", None, 8_900.0),
            ),
            8_900.0,
        ),
        now=8_900.0,
    )
    store.apply(
        ConnectorCallEnded(
            RAN_ROOT, ConnectorCall("jira", False, "\n  500 upstream\nmore", 8_990.0)
        ),
        now=8_990.0,
    )


def test_a_session_with_no_connectors_draws_exactly_what_it_drew(monkeypatch) -> None:
    """
    The property: health adds its section and nothing else. A session without
    connectors draws no connector line, and the same session with them draws the
    same strings and calls with the section added.
    """
    bare = Store()
    run(bare)
    said_bare, _ = _drawn(monkeypatch, bare.snapshot(), RAN_ROOT, policy=Policy.STRICT)
    assert health.connector_rows(bare.snapshot().nodes[RAN_ROOT], _NOW) == ()
    assert "connectors" not in said_bare.strings

    held = Store()
    run(held)
    _with_connectors(held)
    said_held, _ = _drawn(monkeypatch, held.snapshot(), RAN_ROOT, policy=Policy.STRICT)

    added = said_held.strings
    start = added.index("connectors")
    section = added[start : start + 6]
    assert section == [
        "connectors",
        "  slack",
        "failed, no connected reading for 1m40s: proxy said no",
        "  jira",
        "connected",
        "    last call failed, 10s ago: 500 upstream",
    ]
    assert added[:start] + added[start + 6 :] == said_bare.strings


def test_the_card_state_is_not_the_connectors_state(monkeypatch) -> None:
    """A dead connector colours its row; the session's own state label stays."""
    store = Store()
    run(store)
    _with_connectors(store)
    root = store.snapshot().nodes[RAN_ROOT]
    rows = health.connector_rows(root, _NOW)
    assert [(r.name, r.failing) for r in rows] == [("slack", True), ("jira", True)]

    said, _ = _drawn(monkeypatch, store.snapshot(), RAN_ROOT)
    assert STATE_LABEL[root.state] in said.strings


def _health(
    reading: ConnectorReading | None,
    down_since: float | None = None,
    call: ConnectorCall | None = None,
) -> ConnectorHealth:
    return ConnectorHealth("slack", reading, down_since, call)


@pytest.mark.parametrize(
    ("reading", "down_since", "said"),
    [
        (None, None, "not read yet"),
        (ConnectorReading("slack", "connected", None, 100.0), None, "connected"),
        (
            ConnectorReading("slack", "needs-auth", None, 90.0),
            40.0,
            "needs-auth, no connected reading for 1m00s",
        ),
        # An unknown reading is never worded as a failure: pptmstr's read is what failed.
        (
            ConnectorReading("slack", None, "Control request timeout: mcp_status", 90.0),
            70.0,
            "unknown, no connected reading for 30s: Control request timeout: mcp_status",
        ),
        # A word a later CLI adds is shown as it came.
        (
            ConnectorReading("slack", "sleeping", "", 90.0),
            90.0,
            "sleeping, no connected reading for 10s",
        ),
        # An error is cut to its first line with anything on it.
        (
            ConnectorReading("slack", "failed", "\n\n  bad   gateway \n trace", 90.0),
            90.0,
            "failed, no connected reading for 10s: bad gateway",
        ),
    ],
)
def test_the_connection_is_said_in_the_clis_word(
    reading: ConnectorReading | None, down_since: float | None, said: str
) -> None:
    assert health.connection_text(_health(reading, down_since), 100.0) == said


def test_the_last_call_is_said_apart_from_the_connection() -> None:
    connected = ConnectorReading("slack", "connected", None, 99.0)
    assert health.call_text(_health(connected), 100.0) is None
    ok = ConnectorCall("slack", True, None, 95.0)
    assert health.call_text(_health(connected, call=ok), 100.0) == "last call ok, 5s ago"
    failed = ConnectorCall("slack", False, None, 40.0)
    assert health.call_text(_health(connected, call=failed), 100.0) == "last call failed, 1m00s ago"


# -- the reconnect lever (connectors R8) ----------------------------------------------


def test_a_connector_not_connected_offers_reconnect_by_its_own_name(monkeypatch) -> None:
    """
    Only a row whose last reading is not connected carries the button, and its
    press asks for that connector of that session by name and for nothing else.
    """
    from pptmstr.ui import widgets

    store = Store()
    run(store)
    _with_connectors(store)
    rows = health.connector_rows(store.snapshot().nodes[RAN_ROOT], _NOW)
    asked: list[tuple[NodeId, str]] = []

    def draw() -> None:
        widgets.small_button.side_effect = lambda label, *a: label.startswith("reconnect##")  # type: ignore[attr-defined]
        health._connectors(rows, RAN_ROOT, lambda node, name: asked.append((node, name)))

    said = said_by(monkeypatch, draw, health)

    labels = [s for s in said.strings if s.startswith(health.RECONNECT)]
    assert labels == ["reconnect##connector:slack"]
    assert asked == [(RAN_ROOT, "slack")]


def test_no_reconnect_is_drawn_without_the_lever_or_when_every_connector_is_connected(
    monkeypatch,
) -> None:
    store = Store()
    run(store)
    _with_connectors(store)
    rows = health.connector_rows(store.snapshot().nodes[RAN_ROOT], _NOW)
    without = said_by(monkeypatch, lambda: health._connectors(rows), health)
    assert not any(s.startswith(health.RECONNECT) for s in without.strings)

    up = tuple(dataclasses.replace(r, connected=True) for r in rows)
    said = said_by(monkeypatch, lambda: health._connectors(up, RAN_ROOT, lambda n, s: None), health)
    assert not any(s.startswith(health.RECONNECT) for s in said.strings)


# -- a reconnect press is acknowledged until a reading answers it ---------------------


def _clock(wall: float) -> str:
    import time

    return time.strftime("%H:%M:%S", time.localtime(wall))


def _press_slack(
    monkeypatch: pytest.MonkeyPatch, snap: Snapshot, asks: health.ReconnectAsks, *, press: bool
) -> Said:
    """HEALTH for RAN_ROOT at ``_NOW``, with slack's reconnect pressed or not."""
    from pptmstr.ui import widgets

    actions = health.HealthActions(
        interrupt=MagicMock(),
        close=MagicMock(),
        fork=MagicMock(),
        revoke_policy=MagicMock(),
        reconnect=MagicMock(),
        asks=asks,
    )
    monkeypatch.setattr(health, "context_cell", MagicMock())

    def pressed(label: str, *a: object) -> bool:
        return press and label.startswith("reconnect##")

    def draw() -> None:
        widgets.small_button.side_effect = pressed  # type: ignore[attr-defined]
        health.draw(snap, RAN_ROOT, actions, _NOW, None, WALL_NOW)

    return said_by(monkeypatch, draw, health)


def _asked_lines(said: Said) -> list[str]:
    return [s.strip() for s in said.strings if s.strip().startswith("reconnect asked")]


def test_a_reconnect_press_is_said_on_its_row_until_a_later_reading_lands(monkeypatch) -> None:
    """
    The press is noted through ``draw``'s own actions (the wiring, not only the
    unit), drawn under slack and not jira, and gone once a reading taken after
    it is in the store -- even one that still says failed. Nothing cleared it:
    the reading outranks it.
    """
    store = Store()
    run(store)
    _with_connectors(store)
    asks = health.ReconnectAsks()

    pressed = _press_slack(monkeypatch, store.snapshot(), asks, press=True)
    assert asks.get(RAN_ROOT, "slack") == health.ReconnectAsk(_NOW, WALL_NOW)
    assert asks.get(RAN_ROOT, "jira") is None
    line = f"reconnect asked {_clock(WALL_NOW)}"
    assert _asked_lines(pressed) == [line]
    # Under slack's row, ahead of jira's.
    assert pressed.strings.index("  slack") < pressed.strings.index(f"    {line}")
    assert pressed.strings.index(f"    {line}") < pressed.strings.index("  jira")

    # A later frame with no new reading still says it.
    waiting = _press_slack(monkeypatch, store.snapshot(), asks, press=False)
    assert _asked_lines(waiting) == [line]

    store.apply(
        ConnectorsPolled(
            RAN_ROOT,
            (
                ConnectorReading("slack", "failed", "proxy said no", _NOW + 5.0),
                ConnectorReading("jira", "connected", None, _NOW + 5.0),
            ),
            _NOW + 5.0,
        ),
        now=_NOW + 5.0,
    )
    answered = _press_slack(monkeypatch, store.snapshot(), asks, press=False)
    assert _asked_lines(answered) == []
    assert any(s.startswith("failed") for s in answered.strings)


def test_a_refused_reconnect_says_why_and_never_that_the_connector_is_up(monkeypatch) -> None:
    store = Store()
    run(store)
    _with_connectors(store)
    asks = health.ReconnectAsks()
    _press_slack(monkeypatch, store.snapshot(), asks, press=True)

    asks.refused(RAN_ROOT, "slack", "the session is not running\ntraceback")
    said = _press_slack(monkeypatch, store.snapshot(), asks, press=False)
    assert _asked_lines(said) == [
        f"reconnect asked {_clock(WALL_NOW)}, not reconnected: the session is not running"
    ]

    # A refusal for a connector never pressed is not invented into a line.
    asks.refused(RAN_ROOT, "jira", "nope")
    assert asks.get(RAN_ROOT, "jira") is None


def _polled(store: Store, at: float) -> None:
    """A routine poll at ``at`` that still finds slack failed."""
    store.apply(
        ConnectorsPolled(
            RAN_ROOT,
            (
                ConnectorReading("slack", "failed", "proxy said no", at),
                ConnectorReading("jira", "connected", None, at),
            ),
            at,
        ),
        now=at,
    )


def test_a_refusal_after_a_routine_poll_is_still_drawn_until_a_later_reading(
    monkeypatch,
) -> None:
    """
    The hazard: a poll lands between the press and the session's answer. That
    reading postdates the press, so it answers the bare "asked" line; the
    refusal that follows it is newer than the reading, so it is drawn, and only
    a reading taken after the refusal clears it. Without the refusal's own stamp
    the press would have been refused with nothing on screen to say so.
    """
    store = Store()
    run(store)
    _with_connectors(store)
    asks = health.ReconnectAsks()
    _press_slack(monkeypatch, store.snapshot(), asks, press=True)

    _polled(store, _NOW + 5.0)
    assert _asked_lines(_press_slack(monkeypatch, store.snapshot(), asks, press=False)) == []

    asks.refused(RAN_ROOT, "slack", "the session is not running", at=_NOW + 7.0)
    refused = _press_slack(monkeypatch, store.snapshot(), asks, press=False)
    assert _asked_lines(refused) == [
        f"reconnect asked {_clock(WALL_NOW)}, not reconnected: the session is not running"
    ]

    _polled(store, _NOW + 10.0)
    assert _asked_lines(_press_slack(monkeypatch, store.snapshot(), asks, press=False)) == []


def test_a_refusal_given_no_time_is_stamped_on_the_stores_clock() -> None:
    import time

    asks = health.ReconnectAsks()
    asks.asked(RAN_ROOT, "slack", 1.0, None)
    before = time.monotonic()
    asks.refused(RAN_ROOT, "slack", "no")
    ask = asks.get(RAN_ROOT, "slack")
    assert ask is not None and ask.refused_at is not None
    assert before <= ask.refused_at <= time.monotonic()


def test_no_acknowledgement_is_drawn_without_somewhere_to_note_the_press(monkeypatch) -> None:
    store = Store()
    run(store)
    _with_connectors(store)
    rows = health.connector_rows(store.snapshot().nodes[RAN_ROOT], _NOW)
    asked: list[tuple[NodeId, str]] = []

    def draw() -> None:
        from pptmstr.ui import widgets

        widgets.small_button.side_effect = lambda label, *a: label.startswith("reconnect##")  # type: ignore[attr-defined]
        health._connectors(rows, RAN_ROOT, lambda node, name: asked.append((node, name)))

    said = said_by(monkeypatch, draw, health)
    assert asked == [(RAN_ROOT, "slack")]
    assert _asked_lines(said) == []


@pytest.mark.parametrize(
    ("ask", "read_at", "said"),
    [
        (None, 50.0, None),
        # No reading yet, and one taken before the press: the press stands.
        (health.ReconnectAsk(100.0, None), None, "reconnect asked"),
        (health.ReconnectAsk(100.0, None), 99.0, "reconnect asked"),
        # A reading taken at or after the press answers it.
        (health.ReconnectAsk(100.0, None), 100.0, None),
        (health.ReconnectAsk(100.0, None), 160.0, None),
        (
            health.ReconnectAsk(100.0, None, "'x' is not a connector admitted to this session"),
            None,
            "reconnect asked, not reconnected: 'x' is not a connector admitted to this session",
        ),
        # A refusal recorded after a reading outlasts it; one at or before does not.
        (
            health.ReconnectAsk(100.0, None, "no", 130.0),
            120.0,
            "reconnect asked, not reconnected: no",
        ),
        (health.ReconnectAsk(100.0, None, "no", 130.0), 130.0, None),
        (health.ReconnectAsk(100.0, None, "no", 110.0), 120.0, None),
    ],
)
def test_the_ask_line_lasts_until_a_reading_taken_after_it(
    ask: health.ReconnectAsk | None, read_at: float | None, said: str | None
) -> None:
    assert health.ask_line(ask, read_at) == said
