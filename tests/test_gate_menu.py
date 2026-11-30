"""
The Gate menu's rows, and that they agree with the restart they describe.

Every move on a running session is a restart (``app._restart_as``). The table says
so, each row says what the restart ends and what it does to the sandbox, and the
sandbox half is held against ``launcher.restart_spec`` -- the spec the restart is
actually built from -- so the row and the launch cannot come to disagree.
"""

from __future__ import annotations

import ast
import itertools
import pathlib

import pytest

from pptmstr.gate import sandbox
from pptmstr.gate.policy import Policy, requires_containment
from pptmstr.ui import gate_menu, launcher
from pptmstr.ui.gate_menu import Ends, Kind, Row, rows
from pptmstr.ui.widgets import gate_adds

S, P, A = Policy.STRICT, Policy.PERMISSIVE, Policy.AUTONOMOUS
CUR, RESTART, CONT = Kind.CURRENT, Kind.RESTART, Kind.CONTINUE_AS
LOWEST = tuple(Policy)[0]

EVERY_CASE = list(itertools.product(Policy, (False, True), (False, True)))
ENDS: tuple[Ends | None, ...] = (
    None,
    Ends(turn=False, parked=0, workers=0),
    Ends(turn=True, parked=0, workers=0),
    Ends(turn=True, parked=1, workers=1),
    Ends(turn=True, parked=2, workers=3),
    Ends(turn=False, parked=0, workers=2),
)


def menu(policy: Policy, contained: bool, live: bool, ends: Ends | None = None) -> tuple[Row, ...]:
    return rows(policy, contained, live, adds=gate_adds, ends=ends)


def row_for(policy: Policy, contained: bool, rung: Policy, ends: Ends | None = None) -> Row:
    (row,) = [r for r in menu(policy, contained, True, ends) if r.rung is rung]
    return row


# -- the table -------------------------------------------------------------------

# (policy now, live) -> kind per level, in ladder order. Containment changes no
# kind: every move on a running process is a restart, sandboxed or not.
TABLE: dict[tuple[Policy, bool], tuple[Kind, Kind, Kind]] = {
    (S, True): (CUR, RESTART, RESTART),
    (P, True): (RESTART, CUR, RESTART),
    (A, True): (RESTART, RESTART, CUR),
    (S, False): (CUR, CONT, CONT),
    (P, False): (CONT, CUR, CONT),
    (A, False): (CONT, CONT, CUR),
}


def test_the_table_covers_every_case() -> None:
    assert {(policy, live) for policy, _, live in EVERY_CASE} == set(TABLE)
    assert tuple(Policy) == (S, P, A), "the table's columns are the ladder, lowest first"


@pytest.mark.parametrize("case", EVERY_CASE, ids=lambda c: f"{c[0].value}-{c[1]}-{c[2]}")
def test_the_whole_table(case: tuple[Policy, bool, bool]) -> None:
    policy, _, live = case
    got = menu(*case)

    assert tuple(row.rung for row in got) == tuple(Policy), "one row per level, in ladder order"
    assert tuple(row.kind for row in got) == TABLE[(policy, live)]


@pytest.mark.parametrize("case", EVERY_CASE, ids=lambda c: f"{c[0].value}-{c[1]}-{c[2]}")
def test_no_row_offers_the_current_rung_as_an_action(case: tuple[Policy, bool, bool]) -> None:
    policy = case[0]
    got = menu(*case)

    current = [row for row in got if row.kind is Kind.CURRENT]
    assert [row.rung for row in current] == [policy], "exactly one row is the gate now"
    for row in got:
        assert row.acts is (row.rung is not policy)
        if row.rung is policy:
            for verb in ("Narrow", "Widen", "Restart", "Resume"):
                assert verb not in row.label


def test_an_ended_session_offers_no_restart() -> None:
    for policy, contained in itertools.product(Policy, (False, True)):
        got = menu(policy, contained, False)

        assert {row.kind for row in got} == {Kind.CURRENT, Kind.CONTINUE_AS}
        assert menu(policy, True, False) == menu(policy, False, False)
        assert menu(policy, False, False, Ends(True, 3, 3)) == menu(policy, False, False)
        for row in got:
            if row.kind is Kind.CONTINUE_AS:
                assert row.label == f"Resume as {row.rung.value}…"
                assert "nothing starts until you send" in row.consequence


# -- every row says what it will do ------------------------------------------------


@pytest.mark.parametrize("ends", ENDS)
@pytest.mark.parametrize("case", EVERY_CASE, ids=lambda c: f"{c[0].value}-{c[1]}-{c[2]}")
def test_every_row_says_what_choosing_it_does_on_one_line(
    case: tuple[Policy, bool, bool], ends: Ends | None
) -> None:
    for row in menu(*case, ends):
        assert row.label.strip() and row.consequence.strip()
        assert "\n" not in row.label and "\n" not in row.consequence
        assert row.rung.value in row.label, "the row names its level"
        assert row.consequence.endswith(".")


@pytest.mark.parametrize("case", EVERY_CASE, ids=lambda c: f"{c[0].value}-{c[1]}-{c[2]}")
def test_a_rows_menu_line_is_its_rung_and_a_suffix_where_it_does_not_switch_at_once(
    case: tuple[Policy, bool, bool],
) -> None:
    """
    The menu draws ``short`` and nothing else of a row: the level's name, a word
    on the level in force, and a suffix on a row that does something other than
    switch at once. A restart says so on every row; the one to the lowest level
    is the brake and carries no "…", because nothing is asked before it.
    """
    _, _, live = case
    for row in menu(*case):
        name = row.rung.value
        match row.kind:
            case Kind.CURRENT:
                assert row.short == name + (gate_menu.NOW if live else gate_menu.LAST_RUN)
            case Kind.RESTART:
                suffix = gate_menu.RESTART if row.rung is LOWEST else gate_menu.RESTARTS
                assert row.short == name + suffix
            case Kind.CONTINUE_AS:
                assert row.short == name + gate_menu.ASKS


@pytest.mark.parametrize("ends", ENDS)
@pytest.mark.parametrize("case", EVERY_CASE, ids=lambda c: f"{c[0].value}-{c[1]}-{c[2]}")
def test_a_rows_one_sentence_is_one_sentence_of_what_it_says_at_length(
    case: tuple[Policy, bool, bool], ends: Ends | None
) -> None:
    """
    What the question in front of a move shows is one sentence, and it is taken
    from the whole account rather than written beside it, so the two cannot come
    to say different things.
    """
    for row in menu(*case, ends):
        assert row.sentence.endswith("."), row
        assert ". " not in row.sentence, row
        assert row.sentence in row.consequence, row


@pytest.mark.parametrize("ends", ENDS)
@pytest.mark.parametrize("contained", (False, True))
@pytest.mark.parametrize("policy", Policy)
def test_no_restart_row_describes_a_live_move(
    policy: Policy, contained: bool, ends: Ends | None
) -> None:
    """The words of the in-place move that a restart replaced."""
    for row in menu(policy, contained, True, ends):
        if row.kind is not Kind.RESTART:
            continue
        assert "restart" in row.sentence.lower()
        for stale in ("not stopped", "still waits", "still describes", "live"):
            assert stale not in row.consequence, (stale, row)


# -- what a restart ends -------------------------------------------------------------


@pytest.mark.parametrize(
    ("ends", "said"),
    [
        (Ends(True, 2, 3), "it ends the turn in progress, 2 approvals waiting and 3 workers,"),
        (Ends(True, 1, 1), "it ends the turn in progress, 1 approval waiting and 1 worker,"),
        (Ends(True, 0, 0), "it ends the turn in progress,"),
        (Ends(False, 0, 2), "it ends 2 workers,"),
        (Ends(False, 0, 0), "it ends nothing, since nothing is in flight,"),
        (
            None,
            "it ends any turn in progress, the approvals it is waiting on and its workers,",
        ),
    ],
)
@pytest.mark.parametrize("policy", Policy)
def test_every_restart_row_says_what_it_will_end(
    policy: Policy, ends: Ends | None, said: str
) -> None:
    restarts = [row for row in menu(policy, False, True, ends) if row.kind is Kind.RESTART]
    assert len(restarts) == len(Policy) - 1
    for row in restarts:
        assert said in row.sentence, row.sentence


def test_a_count_of_nothing_is_not_listed() -> None:
    row = row_for(P, False, S, Ends(turn=True, parked=0, workers=0))

    assert "approval" not in row.sentence
    assert "worker" not in row.sentence


# -- what a restart does to the sandbox -----------------------------------------------


def _running(policy: Policy, contained: bool) -> launcher.Running:
    return launcher.Running(
        session_id="11111111-2222-3333-4444-555555555555",
        task="t",
        task_is_label=False,
        model="m",
        cwd="/w",
        session_base=None,
        template=None,
        brief=None,
        effort=None,
        subagent_cap=1,
        policy=policy,
        contained=contained,
        request_refusal_set=False,
    )


@pytest.mark.parametrize("contained", (False, True))
@pytest.mark.parametrize("policy", Policy)
def test_what_a_row_says_of_the_sandbox_is_what_the_restarts_spec_does(
    policy: Policy, contained: bool
) -> None:
    """
    Asked of ``restart_spec`` and not of a level's name: the row says "adds"
    exactly when the spec the restart launches is sandboxed and the process it
    ends was not, and "removes" exactly when the other way round.
    """
    for row in menu(policy, contained, True):
        if row.kind is not Kind.RESTART:
            continue
        spec = launcher.restart_spec(
            _running(policy, contained), row.rung, recorded_from_request=False
        )
        after = sandbox.is_contained(spec.containment)
        assert after is requires_containment(row.rung)
        said = {
            (False, True): "it adds the sandbox",
            (True, False): "it removes the sandbox",
            (True, True): "it stays sandboxed",
            (False, False): "it stays unsandboxed",
        }[(contained, after)]
        assert said in row.sentence, (policy, contained, row.rung, row.sentence)
        others = {
            "adds the sandbox",
            "removes the sandbox",
            "stays sandboxed",
            "stays unsandboxed",
        } - {said.removeprefix("it ")}
        for other in others:
            assert other not in row.sentence


def test_a_narrow_from_the_sandboxed_level_says_it_removes_the_sandbox() -> None:
    assert requires_containment(A) and not requires_containment(P)
    for rung in (S, P):
        assert "it removes the sandbox" in row_for(A, True, rung).sentence


def test_a_widen_to_the_sandboxed_level_says_it_adds_the_sandbox() -> None:
    for start in (S, P):
        assert "it adds the sandbox" in row_for(start, False, A).sentence


# -- the narrowing and the widening -----------------------------------------------------


def test_a_narrow_says_it_bites_at_once_and_what_waits_again() -> None:
    row = row_for(A, True, P)

    assert row.label == "Narrow to permissive and restart"
    assert row.sentence.startswith(
        "Narrows the gate to permissive at once and restarts the session under it;"
    )
    returned = [label for label in gate_adds(A) if label not in gate_adds(P)]
    assert returned
    for label in returned:
        assert label in row.consequence
    assert "From the next tool call the gate judges" in row.consequence
    assert "wait for you again" in row.consequence
    assert "It resumes with a briefing for permissive." in row.consequence


def test_a_widen_says_the_gate_does_not_move_until_the_restart_is_up() -> None:
    row = row_for(S, False, P)

    assert row.label == "Widen to permissive and restart"
    assert row.sentence.startswith("Restarts the session under permissive;")
    for added in gate_adds(P):
        assert added in row.consequence
    assert "until then the gate does not move" in row.consequence
    assert "From the next tool call" not in row.consequence
    assert "It resumes with a briefing for permissive." in row.consequence


def listed(labels: list[str]) -> str:
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}"


def test_a_move_names_only_what_it_changes_and_not_everything_the_rung_releases() -> None:
    """
    Between permissive and autonomous, shell reads run unattended on both sides:
    a widen that listed them would overstate what it adds, and a narrow that
    listed them would say they go back to waiting when they do not.
    """
    shared = set(gate_adds(P))
    moved = [label for label in gate_adds(A) if label not in shared]
    assert shared and moved, "the case needs a rung that already releases something"

    widen = row_for(P, True, A)
    narrow = row_for(A, True, P)

    assert f"Once the restarted session is up, {listed(moved)} run without asking;" in (
        widen.consequence
    )
    assert f"From the next tool call the gate judges, {listed(moved)} wait for you again." in (
        narrow.consequence
    )


def test_the_current_row_says_whether_the_session_is_running() -> None:
    (live,) = [r for r in menu(P, False, True) if r.kind is Kind.CURRENT]
    (ended,) = [r for r in menu(P, False, False) if r.kind is Kind.CURRENT]

    assert live.label == "permissive (now)"
    assert ended.label == "permissive (as last granted)"
    assert "it is not running" in ended.consequence
    assert "not running" not in live.consequence
    for added in gate_adds(P):
        assert added in live.consequence and added in ended.consequence


def test_the_lowest_rung_is_described_as_releasing_nothing() -> None:
    assert gate_adds(S) == ()
    (row,) = [r for r in menu(S, False, True) if r.kind is Kind.CURRENT]

    assert "nothing off the standing allowlist runs without asking" in row.consequence


def test_what_a_row_says_a_rung_releases_is_the_classifiers_answer() -> None:
    """The wording follows ``adds``; a list written into the module would not."""
    got = rows(S, True, True, adds=lambda rung: () if rung is S else (f"<{rung.value}>",))

    assert "<permissive> run without asking" in got[1].consequence
    assert "<autonomous> run without asking" in got[2].consequence


@pytest.mark.parametrize("policy", Policy)
def test_the_first_row_is_the_lowest_level_and_restarts_unless_it_is_in_force(
    policy: Policy,
) -> None:
    """The row ``revoke_policy`` stands for: ``session_menu`` sends it there."""
    row = menu(policy, False, True)[0]

    assert row.rung is LOWEST
    assert row.kind is (Kind.CURRENT if policy is LOWEST else Kind.RESTART)


def test_narrow_and_widen_follow_what_is_released_and_not_only_the_enums_order() -> None:
    """
    The module takes direction from ``Policy``'s definition order. This is what
    makes that order mean "releases more": each level releases everything the
    one below it does, so a level inserted out of place fails here.
    """
    ladder = tuple(Policy)
    for lower, higher in itertools.pairwise(ladder):
        assert set(gate_adds(lower)) < set(gate_adds(higher))

    for policy in Policy:
        for row in menu(policy, True, True):
            if row.label.startswith("Narrow"):
                assert set(gate_adds(row.rung)) < set(gate_adds(policy))
            if row.label.startswith("Widen"):
                assert set(gate_adds(row.rung)) > set(gate_adds(policy))


# -- the module's shape ---------------------------------------------------------------


def test_the_module_imports_no_imgui_and_names_no_rung() -> None:
    source = pathlib.Path(gate_menu.__file__).read_text()
    tree = ast.parse(source)

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(("." * node.level) + (node.module or ""))
            imported.update(alias.name for alias in node.names)
    assert not any("imgui" in name or "widgets" in name for name in imported), imported

    named = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "Policy"
    }
    assert named == set(), f"rungs named in the module: {named}"
    literals = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    docstrings = {
        ast.get_docstring(node, clean=False)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef)
    }
    for rung in Policy:
        assert not any(rung.value in text for text in literals - docstrings), rung
