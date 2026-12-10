"""
Ids glossed in the operator's panes (``pptmstr.idgloss``, ``ui.fleet_find``'s
gloss half): ``planning/2026-11-30-decisions-reach-the-operator.md`` A.3 (R6) and
its open item O3.

What is held here:

- an id the store holds resolves to the hit fleet search would make for it, with
  the label its pane titles it by;
- the spans of a text put back together are the text, character for character,
  so nothing an author wrote is altered by being glossed;
- ordinary words, dates, labels inside records, paths and addresses are not
  ids, even where a task with a like name is on a board (O3's rule);
- an id two records answer to, an id nothing answers to, and an id of a
  session off the fleet are left as written;
- a click on a gloss is chosen the way a fleet-search hit is
  (``fleet_find.choose``), on the rail's next draw;
- the decision and command panes draw a gloss under the author's text and hand
  the author bar that text unchanged;
- no agent sees a gloss: nothing outside ``pptmstr/ui`` imports ``idgloss``, and
  a bus reply naming an id reads the same whether or not the id resolves.
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path
from types import MappingProxyType
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui as real_imgui

from pptmstr import fleetsearch, idgloss
from pptmstr.channels.records import Channel
from pptmstr.command import Command
from pptmstr.fleetsearch import Field, Hit, Kind
from pptmstr.intents import (
    AgentSpawned,
    CommandRequested,
    CommandWithdrawn,
    DecisionAnswered,
    DecisionRaised,
    TaskDeclared,
)
from pptmstr.model import (
    CommandOwed,
    Concern,
    Decision,
    DecisionOption,
    DecisionOwed,
    NodeId,
    Snapshot,
    Standing,
    Task,
)
from pptmstr.store import Store
from pptmstr.ui import board_pane, command_view, decision_view, fleet_find, open_pane, widgets
from pptmstr.ui.focus import FocusState, OnNode, OnObligation, Scope
from tests.conftest import draw_through

ROOT: NodeId = ("sess-1", None)
CHILD: NodeId = ("sess-1", "agent-b")
OTHER: NodeId = ("sess-2", None)
GONE: NodeId = ("sess-gone", None)

DQ = "dq-0123456789ab"
DQ_UNKNOWN = "dq-ba9876543210"
CMD = "cmd-20261130T130925Z-f058728191df"
NOTE = "c-00112233aabb"
MAIL = "c-445566778899"
MINTED_TASK = "t-0a1b2c3d"
PKG = Path(idgloss.__file__).resolve().parent


def _decision(did: str, asker: NodeId, question: str) -> Decision:
    return Decision(
        id=did,
        asker=asker,
        question=question,
        blocks=(),
        if_unanswered="I stop here",
        evidence="",
        recommendation="",
        standing=Standing.OPERATORS,
        reversible=None,
        raised_at=1.0,
    )


def _store() -> Store:
    store = Store()
    for node, parent in ((ROOT, None), (CHILD, ROOT), (OTHER, None)):
        store.apply(
            AgentSpawned(node_id=node, parent=parent, task="work", model="m", started_at=0.0),
            now=1.0,
        )
    for task_id, title, by in (
        ("sf-a5", "A5: a dropped wake is reported", ROOT),
        ("m1", "the first metric", ROOT),
        (MINTED_TASK, "a task pptmstr named", OTHER),
        # Agent-chosen ids that are ordinary words: the store holds both.
        ("gate", "the gate task", ROOT),
        ("idgloss", "R6 itself", ROOT),
    ):
        store.apply(TaskDeclared(Task(id=task_id, title=title, declared_at=1.0), by), now=1.0)
    return store


def _snap() -> Snapshot:
    """One session with a sub-agent, a second session, and one of everything."""
    snap = _store().snapshot()
    link = Channel("k1", "coordinator-feature", frozenset({"sess-1", "sess-2"}), "charter", 1.0)
    note = Concern(NOTE, CHILD, ROOT, "the retry loop", "body", 1.0, channel=None)
    mail = Concern(
        MAIL, OTHER, ROOT, "Yes, all four.", "body", 2.0, channel="coordinator-feature", link="k1"
    )
    return dataclasses.replace(
        snap,
        concerns=MappingProxyType({NOTE: note, MAIL: mail}),
        channels=MappingProxyType({"k1": link}),
        decisions=MappingProxyType(
            {DQ: _decision(DQ, CHILD, "Ship the inline tools notice uncapped?")}
        ),
        commands=MappingProxyType(
            {CMD: Command(CMD, OTHER, "make test", "to see it red", "nothing", 1.0)}
        ),
    )


def _hits(snap: Snapshot, text: str) -> list[tuple[str, Hit]]:
    return [(g.text, g.hit) for g in idgloss.glossed(snap, text)]


# -- resolution ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "hit", "what"),
    [
        (
            DQ,
            Hit(ROOT, Kind.DECISION, DQ, "Ship the inline tools notice uncapped?", Field.TEXT),
            "decision",
        ),
        (CMD, Hit(OTHER, Kind.COMMAND, CMD, "make test", Field.TEXT), "command"),
        (
            "sf-a5",
            Hit(ROOT, Kind.TASK, "sf-a5", "A5: a dropped wake is reported", Field.TEXT),
            "task",
        ),
        (
            MINTED_TASK,
            Hit(OTHER, Kind.TASK, MINTED_TASK, "a task pptmstr named", Field.TEXT),
            "task",
        ),
        ("m1", Hit(ROOT, Kind.TASK, "m1", "the first metric", Field.TEXT), "task"),
        (NOTE, Hit(ROOT, Kind.NOTE, NOTE, "the retry loop", Field.TEXT), "note"),
        (MAIL, Hit(OTHER, Kind.LINK, "k1", "Yes, all four.", Field.TEXT), "message"),
    ],
    ids=["decision", "command", "agent-task", "minted-task", "short-task", "note", "message"],
)
def test_an_id_the_store_holds_resolves_to_what_its_pane_titles_it_by(
    token: str, hit: Hit, what: str
) -> None:
    """
    A sub-agent's decision is named by its session's root, as a fleet-search hit
    is: the hit's session is always a card.
    """
    snap = _snap()
    [glossed] = idgloss.glossed(snap, f"see {token}, then carry on")
    assert glossed.text == token
    assert glossed.hit == hit
    assert glossed.what == what


def test_every_id_in_a_text_is_found_once_in_the_order_first_written() -> None:
    snap = _snap()
    text = f"{CMD} ran after sf-a5; {DQ} waits on sf-a5 and {CMD}."
    assert [t for t, _ in _hits(snap, text)] == [CMD, "sf-a5", DQ]


SAMPLES = [
    "",
    "plain prose and nothing else",
    f"(see {DQ}) and `sf-a5`, then {CMD}.",
    f"sf-a5\n\n  {NOTE}\tand {MAIL}!",
    f"{DQ}{DQ}",
    "sf-a5c sf-a5- -sf-a5 sf-a5",
    "\x00 sf-a5 \ud800",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_the_spans_put_back_together_are_the_text_as_written(text: str) -> None:
    spans = idgloss.spans(_snap(), text)
    assert "".join(s.text for s in spans) == text


def test_a_glossed_span_is_exactly_the_id_and_the_rest_is_plain() -> None:
    spans = idgloss.spans(_snap(), "a sf-a5 b")
    assert [type(s).__name__ for s in spans] == ["Plain", "Glossed", "Plain"]
    assert [s.text for s in spans] == ["a ", "sf-a5", " b"]


# -- no false matches (O3) ----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        # Tasks named "gate" and "idgloss" are on the board: a word with neither a
        # hyphen nor a digit is never read as an id.
        "the gate is green and idgloss is claimed",
        # Labels inside records, which only differ from a task id "m1" by case.
        "M1 counts commands; A4 and D12 are labels",
        # A date has a hyphen and digits and no letter.
        "dated 2026-11-30, at 13:10",
        # Longer tokens that start or end like a task id.
        "sf-a5c and sf-a5b2 and pre-sf-a5 and sf-a5_x",
        # Paths, file names and addresses that hold one.
        "tests/sf-a5/x and sf-a5.py and ./sf-a5 and https://x.org/sf-a5 and a@sf-a5",
        # An id spelled in another case is another token.
        "SF-A5 and Sf-a5",
    ],
)
def test_ordinary_words_labels_dates_and_paths_are_not_glossed(text: str) -> None:
    assert idgloss.glossed(_snap(), text) == ()


def test_an_id_at_the_end_of_a_sentence_or_in_brackets_is_still_one() -> None:
    snap = _snap()
    for text in ("done: sf-a5.", "(sf-a5)", "[sf-a5]", '"sf-a5"', "sf-a5's spec", "sf-a5:"):
        assert [t for t, _ in _hits(snap, text)] == ["sf-a5"], text


# -- what is left as written ------------------------------------------------------


def test_an_id_two_records_answer_to_is_left_as_written() -> None:
    """
    Every map is keyed by id, so the one way one token names two things is an
    agent naming its task with the very id the store minted for something else.
    """
    snap = _snap()
    twin = Task(id=DQ, title="a task named like a decision", declared_by=ROOT)
    snap = dataclasses.replace(snap, tasks=MappingProxyType({**snap.tasks, DQ: twin}))

    spans = idgloss.spans(snap, f"see {DQ}")
    assert idgloss.glossed(snap, f"see {DQ}") == ()
    assert all(isinstance(s, idgloss.Plain) for s in spans)
    assert "".join(s.text for s in spans) == f"see {DQ}"


def test_an_id_of_the_right_form_that_nothing_answers_to_is_left_as_written() -> None:
    snap = _snap()
    assert idgloss.glossed(snap, f"see {DQ_UNKNOWN} and cmd-20990101T000000Z-000000000000") == ()


def test_an_id_whose_session_has_no_card_is_left_as_written() -> None:
    """A hit names a card; a record of a session off the fleet has none to open."""
    snap = _snap()
    lost = _decision("dq-aaaaaaaaaaaa", GONE, "asked by a session that is gone")
    snap = dataclasses.replace(snap, decisions=MappingProxyType({**snap.decisions, lost.id: lost}))
    assert idgloss.glossed(snap, "see dq-aaaaaaaaaaaa") == ()


# -- a click is a fleet-search choice ------------------------------------------------


@pytest.fixture(autouse=True)
def _nothing_asked() -> Any:
    fleet_find.take_asked()
    yield
    fleet_find.take_asked()


def _rail_draw(snap: Snapshot, focus: FocusState, opened: list[tuple[str, str]]) -> None:
    """The rail's draw of a closed find row, which is where an asked hit is chosen."""
    gui = MagicMock()
    fleet_find.draw(
        snap,
        focus,
        fleet_find.FleetFind(),
        100.0,
        1e9,
        set(),
        lambda s, t: opened.append((s, t)),
        gui,
    )
    # The row is closed, so the draw drew nothing of it.
    assert gui.method_calls == []


def test_a_clicked_gloss_is_chosen_as_a_fleet_search_hit_on_the_rails_next_draw() -> None:
    snap = _snap()
    [glossed] = idgloss.glossed(snap, "see sf-a5")
    focus = FocusState()
    opened: list[tuple[str, str]] = []

    fleet_find.ask(glossed.hit)
    _rail_draw(snap, focus, opened)

    # The card's own click: the session collapsed, so the root stands for it.
    assert focus.target == OnNode(ROOT, pinned=True)
    assert opened == [("sess-1", "sf-a5")]

    # Chosen once: the next draw moves nothing.
    focus.target = None
    _rail_draw(snap, focus, opened)
    assert focus.target is None
    assert opened == [("sess-1", "sf-a5")]


def test_a_clicked_decision_gloss_the_queue_does_not_hold_points_at_its_session_only() -> None:
    """
    ``_snap`` puts the decision in the store's maps and not in the queue, so it
    has no row: the session is pointed at, no task is opened, and it is kept for
    the history to reveal.
    """
    snap = _snap()
    [glossed] = idgloss.glossed(snap, DQ)
    focus = FocusState()
    opened: list[tuple[str, str]] = []

    fleet_find.ask(glossed.hit)
    _rail_draw(snap, focus, opened)

    assert focus.target == OnNode(ROOT, pinned=True)
    assert opened == []
    assert fleet_find.to_reveal(Kind.DECISION) == DQ


# -- a click opens the item, not only its session (R7) ------------------------------

DQ_OPEN = "dq-00000000000a"
DQ_CLOSED = "dq-00000000000c"


def _queue() -> Store:
    """``_store`` with an open decision, a closed one and an asked command."""
    store = _store()
    store.apply(DecisionRaised(CHILD, _decision(DQ_OPEN, CHILD, "Still open?")), now=2.0)
    store.apply(DecisionRaised(CHILD, _decision(DQ_CLOSED, CHILD, "Long settled?")), now=2.0)
    store.apply(DecisionAnswered(decision_id=DQ_CLOSED, answer="yes"), now=3.0)
    store.apply(
        CommandRequested(OTHER, Command(CMD, OTHER, "make test", "r", "e", 1.0), None, at=1.0),
        now=2.0,
    )
    return store


@pytest.fixture(autouse=True)
def _nothing_revealed() -> Any:
    fleet_find.revealed()
    yield
    fleet_find.revealed()


def test_the_queue_row_of_a_hit_is_the_open_decision_or_command_it_names() -> None:
    snap = _queue().snapshot()
    row = fleetsearch.queue_row(snap, Hit(ROOT, Kind.DECISION, DQ_OPEN, "", Field.TEXT))
    assert isinstance(row, DecisionOwed) and row.decision.id == DQ_OPEN
    row = fleetsearch.queue_row(snap, Hit(OTHER, Kind.COMMAND, CMD, "", Field.TEXT))
    assert isinstance(row, CommandOwed) and row.command.id == CMD
    # A closed decision has left the queue, and nothing else has a row of this kind.
    assert fleetsearch.queue_row(snap, Hit(ROOT, Kind.DECISION, DQ_CLOSED, "", Field.TEXT)) is None
    assert fleetsearch.queue_row(snap, Hit(ROOT, Kind.TASK, "sf-a5", "", Field.TEXT)) is None
    assert fleetsearch.queue_row(snap, Hit(ROOT, Kind.SESSION, None, "", Field.TEXT)) is None


@pytest.mark.parametrize("token", [DQ_OPEN, CMD], ids=["decision", "command"])
def test_a_clicked_gloss_of_an_open_decision_or_command_puts_the_cursor_on_its_row(
    token: str,
) -> None:
    snap = _queue().snapshot()
    [glossed] = idgloss.glossed(snap, f"see {token}")
    row = fleetsearch.queue_row(snap, glossed.hit)
    assert row is not None
    focus = FocusState()
    focus.to_node(snap, OTHER if token == DQ_OPEN else ROOT, scope=Scope.SESSION)
    opened: list[tuple[str, str]] = []

    fleet_find.ask(glossed.hit)
    _rail_draw(snap, focus, opened)

    # The row itself, whatever else the session owes and whichever is oldest.
    assert focus.target == OnObligation(row.key)
    assert focus.obligation(snap) == row
    assert opened == []
    assert fleet_find.to_reveal(Kind.DECISION) is None
    assert fleet_find.to_reveal(Kind.COMMAND) is None


def test_a_clicked_gloss_of_a_closed_decision_is_revealed_in_its_sessions_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _queue().snapshot()
    [glossed] = idgloss.glossed(snap, f"see {DQ_CLOSED}")
    focus = FocusState()

    fleet_find.ask(glossed.hit)
    _rail_draw(snap, focus, [])

    node = focus.node(snap)
    assert node is not None and node[0] == "sess-1"
    assert fleet_find.to_reveal(Kind.DECISION) == DQ_CLOSED

    # The history opens the list and that decision's whole text, scrolls to it,
    # and is then done with it: the next draw leaves the triangles to the operator.
    links = _Links()
    fake, _ = _fake(monkeypatch, links)
    fake.tree_node_ex.return_value = True
    decision_view.draw_closed(snap, None, "sess-1", 4.0)
    assert fake.set_next_item_open.call_count == 2
    assert fake.set_scroll_here_y.call_count == 1
    assert fleet_find.to_reveal(Kind.DECISION) is None

    fake.set_next_item_open.reset_mock()
    decision_view.draw_closed(snap, None, "sess-1", 4.0)
    assert fake.set_next_item_open.call_count == 0


def test_a_reveal_waits_for_the_history_of_its_own_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _queue().snapshot()
    [glossed] = idgloss.glossed(snap, f"see {DQ_CLOSED}")
    fleet_find.ask(glossed.hit)
    _rail_draw(snap, FocusState(), [])
    fake, _ = _fake(monkeypatch, _Links())
    fake.tree_node_ex.return_value = True

    decision_view.draw_closed(snap, None, "sess-2", 4.0)

    assert fake.set_next_item_open.call_count == 0
    assert fleet_find.to_reveal(Kind.DECISION) == DQ_CLOSED


def _with_sources(sources: tuple[str, ...]) -> Decision:
    return dataclasses.replace(
        _decision("dq-0000000000ff", CHILD, "Which way?"),
        situation="the build stalled",
        options=(DecisionOption("keep", "nothing changes"), DecisionOption("drop", "redo it")),
        sources=sources,
    )


# Each kind a source can name, the hit its link asks for, and nothing else.
SOURCE_KINDS = [
    (DQ_CLOSED, Kind.DECISION, DQ_CLOSED),
    (CMD, Kind.COMMAND, CMD),
    ("sf-a5", Kind.TASK, "sf-a5"),
    # An agent-chosen task id that is a plain word: a source is an id by
    # construction, so O3's filter for prose does not apply to it.
    ("gate", Kind.TASK, "gate"),
    (NOTE, Kind.NOTE, NOTE),
    (MAIL, Kind.LINK, "k1"),
]


@pytest.mark.parametrize(
    ("source", "kind", "item"), SOURCE_KINDS, ids=[k.value + ":" + s for s, k, _ in SOURCE_KINDS]
)
def test_each_source_is_a_link_that_asks_for_its_own_item(
    monkeypatch: pytest.MonkeyPatch, source: str, kind: Kind, item: str
) -> None:
    store = _queue()
    store.apply(DecisionRaised(CHILD, _with_sources((source, "docs/x.md"))), now=4.0)
    snap = dataclasses.replace(
        store.snapshot(),
        concerns=MappingProxyType(
            {
                NOTE: Concern(NOTE, CHILD, ROOT, "the retry loop", "body", 1.0, channel=None),
                MAIL: Concern(
                    MAIL, OTHER, ROOT, "Yes, all four.", "b", 2.0, channel="cf", link="k1"
                ),
            }
        ),
    )
    owed = next(
        o
        for o in snap.needs_you
        if isinstance(o, DecisionOwed) and o.decision.id == "dq-0000000000ff"
    )
    links = _Links(press=(f"{source} ·",))
    _, authored = _fake(monkeypatch, links)

    decision_view.draw_body(snap, owed, limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    # The sources are the asker's, drawn as written, one to a line.
    assert f"{source}\ndocs/x.md" in authored
    source_links = [ident for _, ident in links.drawn if ":sources:" in (ident or "")]
    assert len(source_links) == 1
    asked = fleet_find.take_asked()
    assert asked is not None and (asked.kind, asked.item) == (kind, item)


CMD_ENDED = "cmd-20261130T130925Z-0000000000ee"


@pytest.mark.parametrize("source", [DQ_CLOSED, CMD_ENDED], ids=["decision", "command"])
def test_a_source_that_has_left_the_queue_opens_digest_and_its_history_entry_end_to_end(
    monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    """
    The whole path: the source's link in the decision's body is clicked; the
    rail's next draw chooses it, which points at the asker's session and asks
    the shell for DIGEST; DIGEST's history then opens its list and the entry,
    scrolls to it, once.
    """
    store = _queue()
    store.apply(
        CommandRequested(ROOT, Command(CMD_ENDED, ROOT, "make lint", "r", "e", 1.0), None, at=1.0),
        now=2.0,
    )
    store.apply(CommandWithdrawn(ROOT, CMD_ENDED, None, at=3.0), now=3.0)
    store.apply(DecisionRaised(CHILD, _with_sources((source,))), now=4.0)
    snap = store.snapshot()
    owed = next(
        o
        for o in snap.needs_you
        if isinstance(o, DecisionOwed) and o.decision.id == "dq-0000000000ff"
    )
    fake, _ = _fake(monkeypatch, _Links(press=(f"{source} ·",)))
    decision_view.draw_body(snap, owed, limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    focus = FocusState()
    digests: list[str] = []
    fleet_find.draw(
        snap,
        focus,
        fleet_find.FleetFind(),
        100.0,
        1e9,
        set(),
        None,
        MagicMock(),
        history_opened=lambda: digests.append("DIGEST"),
    )
    assert digests == ["DIGEST"]
    node = focus.node(snap)
    assert node is not None and node[0] == "sess-1"

    fake.reset_mock()
    fake.tree_node_ex.return_value = True
    open_pane.draw_history(snap, "sess-1", 4.0, None, None)
    # Two triangles opened -- the list, then the entry -- and one scroll, for
    # the one item chosen; the other history list is left as it was.
    assert fake.set_next_item_open.call_count == 2
    assert fake.set_scroll_here_y.call_count == 1
    kind = Kind.DECISION if source == DQ_CLOSED else Kind.COMMAND
    assert fleet_find.to_reveal(kind) is None

    fake.set_next_item_open.reset_mock()
    open_pane.draw_history(snap, "sess-1", 4.0, None, None)
    assert fake.set_next_item_open.call_count == 0


def test_the_rail_is_handed_the_open_pane_as_what_an_ended_item_opens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wiring: ``rail.draw`` is handed a ``history_opened`` that brings the pane in front."""
    from pptmstr import app
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings

    store = Store()
    state = app.AppState(store=store, bridge=Bridge(), settings=Settings())
    state.frame_snap = store.snapshot()
    handed: dict[str, Any] = {}
    monkeypatch.setattr("pptmstr.app.rail.draw", lambda *_a, **kw: handed.update(kw))

    app._panels(state)["FLEET"]()
    handed["history_opened"]()

    assert state.pending_pane == "OPEN WITH YOU"


def test_a_source_still_in_the_queue_asks_for_no_history() -> None:
    snap = _queue().snapshot()
    [glossed] = idgloss.glossed(snap, CMD)
    digests: list[str] = []
    fleet_find.ask(glossed.hit)
    fleet_find.draw(
        snap,
        FocusState(),
        fleet_find.FleetFind(),
        100.0,
        1e9,
        set(),
        None,
        MagicMock(),
        history_opened=lambda: digests.append("DIGEST"),
    )
    assert digests == []


def test_a_later_choice_replaces_a_reveal_not_yet_drawn() -> None:
    snap = _queue().snapshot()
    [closed] = idgloss.glossed(snap, DQ_CLOSED)
    [task] = idgloss.glossed(snap, "sf-a5")
    focus = FocusState()

    fleet_find.ask(closed.hit)
    _rail_draw(snap, focus, [])
    fleet_find.ask(task.hit)
    _rail_draw(snap, focus, [])

    assert fleet_find.to_reveal(Kind.DECISION) is None


class _Links:
    """``widgets.link`` recorded, reporting a click on the labels in ``press``."""

    def __init__(self, press: tuple[str, ...] = ()) -> None:
        self.drawn: list[tuple[str, str | None]] = []
        self.press = press

    def __call__(self, label: str, *, inks: object = None, ident: str | None = None) -> bool:
        # The row's question mark is a link too, and is not a gloss.
        if ident is None or not ident.startswith("gloss:"):
            return False
        self.drawn.append((label, ident))
        return any(p in label for p in self.press)


def _fake(monkeypatch: pytest.MonkeyPatch, links: _Links) -> tuple[MagicMock, list[str]]:
    """
    A recording imgui under every drawing module, the author bar recorded apart:
    what ``board_pane.author`` was handed, exactly.
    """
    fake = MagicMock()
    fake.ImVec2 = real_imgui.ImVec2
    fake.InputTextFlags_ = real_imgui.InputTextFlags_
    fake.ChildFlags_ = real_imgui.ChildFlags_
    fake.TreeNodeFlags_ = real_imgui.TreeNodeFlags_
    fake.is_key_pressed.return_value = False
    fake.is_popup_open.return_value = False
    # The command block measures its glyphs and the room beside them.
    fake.calc_text_size.return_value = real_imgui.ImVec2(8.0, 16.0)
    fake.get_content_region_avail.return_value = real_imgui.ImVec2(640.0, 400.0)
    fake.begin_child.return_value = True
    fake.get_frame_count.return_value = 1
    fake.get_time.return_value = 0.0
    draw_through(monkeypatch, fake)
    authored: list[str] = []
    monkeypatch.setattr(board_pane, "author", lambda text, *a, **k: authored.append(text))
    monkeypatch.setattr(widgets, "link", links)
    monkeypatch.setattr(widgets, "small_button", lambda *_a, **_k: False)
    return fake, authored


def test_the_decision_pane_glosses_under_the_askers_text_and_leaves_the_text_as_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _store()
    evidence = "sf-a5 says so; dq-ba9876543210 is unknown; the gate holds"
    store.apply(
        DecisionRaised(CHILD, dataclasses.replace(_decision(DQ, CHILD, "Go?"), evidence=evidence)),
        now=2.0,
    )
    snap = store.snapshot()
    owed = next(o for o in snap.needs_you if isinstance(o, DecisionOwed))
    links = _Links(press=("sf-a5",))
    _, authored = _fake(monkeypatch, links)

    decision_view.draw_body(snap, owed, limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    assert evidence in authored
    labels = [label for label, _ in links.drawn]
    assert labels == ['sf-a5 · task "A5: a dropped wake is reported"']
    # The click is handed to the rail as the hit, and nothing else moved.
    asked = fleet_find.take_asked()
    assert asked is not None and (asked.kind, asked.item) == (Kind.TASK, "sf-a5")


def test_two_texts_naming_one_id_draw_two_glosses_with_ids_of_their_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _store()
    raised = dataclasses.replace(
        _decision(DQ, CHILD, "Is sf-a5 done?"), evidence="sf-a5 ran", recommendation="ship sf-a5"
    )
    store.apply(DecisionRaised(CHILD, raised), now=2.0)
    snap = store.snapshot()
    owed = next(o for o in snap.needs_you if isinstance(o, DecisionOwed))
    links = _Links()
    _fake(monkeypatch, links)

    decision_view.draw_body(snap, owed, limit=decision_view.DETAIL_CHARS, rest="elsewhere")

    idents = [ident for _, ident in links.drawn]
    assert len(idents) == 3
    assert len(set(idents)) == 3


def test_a_closed_decision_glosses_its_question(monkeypatch: pytest.MonkeyPatch) -> None:
    from pptmstr.intents import DecisionAnswered

    store = _store()
    store.apply(DecisionRaised(CHILD, _decision(DQ, CHILD, "Is sf-a5 done?")), now=2.0)
    store.apply(DecisionAnswered(decision_id=DQ, answer="yes"), now=3.0)
    snap = store.snapshot()
    links = _Links()
    fake, authored = _fake(monkeypatch, links)
    fake.tree_node_ex.return_value = True

    decision_view.draw_closed(snap, None, "sess-1", 4.0)

    assert "Is sf-a5 done?" in authored
    assert 'sf-a5 · task "A5: a dropped wake is reported"' in [label for label, _ in links.drawn]


def _command(reason: str, expects: str) -> Command:
    return Command("cmd-20261130T000000Z-aaaaaaaaaaaa", CHILD, "make test", reason, expects, 1.0)


def test_the_command_pane_glosses_the_askers_reason_and_expectation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _snap()
    command = _command(f"for {DQ}", "sf-a5 goes green")
    state = command_view.CommandViewState()
    state.opened = command.id
    links = _Links()
    _fake(monkeypatch, links)

    command_view.draw_row(
        state,
        command,
        role="builder",
        where=command_view.Where(shell="/bin/bash", cwd="/w"),
        actions=MagicMock(),
        now=2.0,
        presses=False,
        snap=snap,
    )

    labels = [label for label, _ in links.drawn]
    assert labels == [
        f'{DQ} · decision "Ship the inline tools notice uncapped?"',
        'sf-a5 · task "A5: a dropped wake is reported"',
    ]


def test_the_command_pane_draws_no_gloss_without_a_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = _command(f"for {DQ}", "sf-a5 goes green")
    state = command_view.CommandViewState()
    state.opened = command.id
    links = _Links()
    _fake(monkeypatch, links)

    command_view.draw_row(
        state,
        command,
        role="builder",
        where=command_view.Where(shell="/bin/bash", cwd="/w"),
        actions=MagicMock(),
        now=2.0,
        presses=False,
    )

    assert links.drawn == []


def test_every_caller_of_the_command_pane_hands_it_the_snapshot() -> None:
    """
    ``snap`` is optional on ``command_view``'s draws so the pane's own tests can
    draw without a store; a caller in the application that left it out would draw
    every command row unglossed and nothing else would fail. So each is read here.
    """
    calls: list[tuple[str, int, bool]] = []
    for path in PKG.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "command_view"
                and node.func.attr in ("draw_row", "draw_ended")
            ):
                passed = any(k.arg == "snap" for k in node.keywords)
                calls.append((str(path.relative_to(PKG)), node.lineno, passed))
    assert {file for file, _, _ in calls} == {"ui/inbox.py", "ui/open_pane.py"}
    assert all(passed for _, _, passed in calls), calls


# -- agents never see a gloss ----------------------------------------------------------


def _importers_of(name: str) -> set[str]:
    found: set[str] = set()
    for path in PKG.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = {a.name for a in node.names}
                if (node.module or "").endswith(name) or name in names:
                    found.add(str(path.relative_to(PKG)))
            elif isinstance(node, ast.Import):
                if any(a.name.endswith(f".{name}") for a in node.names):
                    found.add(str(path.relative_to(PKG)))
    return found


def test_only_the_operators_panes_import_the_gloss() -> None:
    importers = _importers_of("idgloss")
    assert importers, "nothing draws a gloss"
    assert all(p.startswith("ui/") for p in importers), importers


def test_the_gloss_imports_no_drawing_library() -> None:
    tree = ast.parse(Path(idgloss.__file__).read_text(encoding="utf-8"))
    modules = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    assert not any("imgui" in m for m in modules), modules


def test_a_bus_reply_naming_an_id_reads_the_same_whether_or_not_it_resolves() -> None:
    """
    The reply an agent reads for a task whose specification names a decision:
    with the decision in the store and with no such decision, the same text.
    A gloss that reached a reply would make the two differ.
    """
    from tests.test_bus import LEAD, QA, _live_bus

    def reply(with_decision: bool) -> str:
        store = Store()
        store.apply(
            AgentSpawned(node_id=LEAD, parent=None, task="w", model="m", started_at=0.0), now=1.0
        )
        store.apply(
            TaskDeclared(Task(id="sf-a5", title="A5", detail=f"waits on {DQ} and sf-a5"), LEAD)
        )
        if with_decision:
            store.apply(DecisionRaised(LEAD, _decision(DQ, LEAD, "Ship it uncapped?")), now=2.0)
            assert idgloss.glossed(store.snapshot(), f"waits on {DQ}")
        with _live_bus() as bus:
            return bus.call(store, "read_task", {"task_id": "sf-a5"}, sender=QA)

    glossable, bare = reply(True), reply(False)
    assert f"waits on {DQ} and sf-a5" in glossable
    assert "Ship it uncapped?" not in glossable
    assert glossable == bare
