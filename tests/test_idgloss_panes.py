"""
Ids glossed in the rest of R6's panes: board notes, DETAIL's link thread and
the transcript's prose (``planning/2026-11-30-decisions-reach-the-operator.md``
A.3, "Where it is drawn").

What is held here:

- each pane draws, under an author's text, one link per id in it the store
  resolves, and hands the author bar (or the typeset document) that text
  unchanged, character for character;
- the transcript's closed prose is parsed once, and its gloss is drawn by the
  document's host at draw time, so a title replaced after the parse is drawn as
  it is now while the parsed parts stay the same objects;
- the gloss is not in what the transcript copies;
- a message gloss opens DETAIL's thread at that message: the click points the
  cursor at the link (``FocusState.to_link``) and the thread scrolls to the
  message once.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from types import MappingProxyType
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui as real_imgui

from pptmstr.board.rows import board_concerns, board_tasks
from pptmstr.channels.records import Channel
from pptmstr.fleetsearch import Field, Hit, Kind
from pptmstr.intents import AgentSpawned, TaskDeclared
from pptmstr.model import Concern, NodeId, Snapshot, Task
from pptmstr.store import Store
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui import board_pane, detail, fleet_find, transcript_pane, typeset, widgets
from pptmstr.ui.focus import FocusState, OnLink
from pptmstr.ui.transcript_pane import NodeTranscript, TypesetFeed
from pptmstr.ui.typeset.views import Hosted, HostOnly
from tests.conftest import draw_through

ROOT: NodeId = ("sess-1", None)
CHILD: NodeId = ("sess-1", "agent-b")
OTHER: NodeId = ("sess-2", None)

NOTE = "c-00112233aabb"
FIRST = "c-445566778899"
SECOND = "c-aabbccddeeff"
TITLE = "A5: a dropped wake is reported"


def _store(title: str = TITLE) -> Store:
    store = Store()
    for node, parent in ((ROOT, None), (CHILD, ROOT), (OTHER, None)):
        store.apply(
            AgentSpawned(node_id=node, parent=parent, task="work", model="m", started_at=0.0),
            now=1.0,
        )
    store.apply(TaskDeclared(Task(id="sf-a5", title=title, declared_at=1.0), ROOT), now=1.0)
    return store


def _snap(title: str = TITLE) -> Snapshot:
    """
    One team session with a note naming a task, and a link whose first message
    names the second.
    """
    snap = _store(title).snapshot()
    link = Channel("k1", "coordinator-feature", frozenset({"sess-1", "sess-2"}), "charter", 1.0)
    note = Concern(NOTE, CHILD, ROOT, "is sf-a5 done?", "ask c-aabbccddeeff", 1.0, channel=None)
    first = Concern(
        FIRST, OTHER, ROOT, "a question", f"see {SECOND} and sf-a5", 2.0, channel="cf", link="k1"
    )
    second = Concern(SECOND, ROOT, OTHER, "the answer", "body", 3.0, channel="cf", link="k1")
    return dataclasses.replace(
        snap,
        concerns=MappingProxyType({NOTE: note, FIRST: first, SECOND: second}),
        channels=MappingProxyType({"k1": link}),
    )


@pytest.fixture(autouse=True)
def _nothing_waits(monkeypatch: pytest.MonkeyPatch) -> Any:
    # Each test's snapshots start at the same ``seq``; a gloss kept from
    # another test's would be read as this one's.
    monkeypatch.setattr(fleet_find, "_GLOSSES", fleet_find._GlossCache())
    fleet_find.take_asked()
    fleet_find.revealed()
    fleet_find.opened_at()
    yield
    fleet_find.take_asked()
    fleet_find.revealed()
    fleet_find.opened_at()


class _Links:
    """``widgets.link`` recorded, reporting a click on the labels in ``press``."""

    def __init__(self, events: list[tuple[str, str]], press: tuple[str, ...] = ()) -> None:
        self.events = events
        self.press = press

    @property
    def drawn(self) -> list[str]:
        return [text for what, text in self.events if what == "gloss"]

    def __call__(self, label: str, *, inks: object = None, ident: str | None = None) -> bool:
        if ident is None or not ident.startswith("gloss:"):
            return False
        self.events.append(("gloss", label))
        return any(p in label for p in self.press)


def _fake(
    monkeypatch: pytest.MonkeyPatch, press: tuple[str, ...] = ()
) -> tuple[MagicMock, _Links, list[tuple[str, str]]]:
    """
    A recording imgui under every drawing module, with the author bar, a gloss
    link and a scroll recorded in one list, in the order drawn.
    """
    events: list[tuple[str, str]] = []
    fake = MagicMock()
    fake.ImVec2 = real_imgui.ImVec2
    fake.TreeNodeFlags_ = real_imgui.TreeNodeFlags_
    fake.ChildFlags_ = real_imgui.ChildFlags_
    fake.calc_text_size.return_value = real_imgui.ImVec2(8.0, 16.0)
    fake.get_content_region_avail.return_value = real_imgui.ImVec2(640.0, 400.0)
    fake.get_cursor_pos_y.return_value = 0.0
    fake.tree_node_ex.return_value = True
    fake.begin_child.return_value = True
    fake.get_frame_count.return_value = 1
    fake.set_scroll_here_y.side_effect = lambda *_a: events.append(("scroll", ""))
    draw_through(monkeypatch, fake)
    links = _Links(events, press)

    def authored(text: str, *_a: Any, **_k: Any) -> None:
        events.append(("author", text))

    monkeypatch.setattr(board_pane, "author", authored)
    monkeypatch.setattr(detail, "author", authored)
    monkeypatch.setattr(widgets, "link", links)
    monkeypatch.setattr(widgets, "small_button", lambda *_a, **_k: False)
    return fake, links, events


def _authored(events: Sequence[tuple[str, str]]) -> list[str]:
    return [text for what, text in events if what == "author"]


# -- board notes ---------------------------------------------------------------------


def test_a_board_note_glosses_its_subject_and_leaves_it_as_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _snap()
    _, links, events = _fake(monkeypatch)
    rows = tuple(board_pane.flat_concern(c) for c in board_concerns(snap, "sess-1"))

    board_pane._concerns(rows, snap=snap)

    assert _authored(events) == ["is sf-a5 done?"]
    assert links.drawn == [f'sf-a5 · task "{TITLE}"']
    # Under the text it glosses, never before it.
    assert events.index(("author", "is sf-a5 done?")) < events.index(("gloss", links.drawn[0]))


def test_a_note_on_a_task_row_glosses_its_body(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _snap()
    _, links, events = _fake(monkeypatch)
    by_id = {c.id: c for c in board_concerns(snap, "sess-1")}
    row = dataclasses.replace(board_tasks(snap, "sess-1")[0], concerns=(NOTE,))

    board_pane._task_row(row, by_id, board_pane.BoardState(), MagicMock(), None, snap=snap)

    assert "ask c-aabbccddeeff" in _authored(events)
    assert 'c-aabbccddeeff · message "the answer"' in links.drawn


def test_an_opened_typeset_note_glosses_its_subject_and_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _snap()
    _, links, _ = _fake(monkeypatch)
    noted: list[str] = []
    monkeypatch.setattr(board_pane, "_note", lambda _p, _k, body, *_a: noted.append(body))
    monkeypatch.setattr(board_pane, "_concern_headline", lambda *_a: False)
    monkeypatch.setattr(typeset, "label", lambda *_a, **_k: None)
    [row] = board_concerns(snap, "sess-1")

    board_pane._typeset_concern_row(
        row, "sess-1", 8.0, (80.0, 40.0), board_pane.BoardState(), snap=snap
    )

    assert noted == ["ask c-aabbccddeeff"]
    assert links.drawn == [f'sf-a5 · task "{TITLE}"', 'c-aabbccddeeff · message "the answer"']


# -- DETAIL's link thread -----------------------------------------------------------


def test_the_thread_glosses_each_message_under_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _snap()
    _, links, events = _fake(monkeypatch)

    detail.thread(snap, snap.channels["k1"], 10.0)

    body = f"see {SECOND} and sf-a5"
    assert body in _authored(events)
    after = events[events.index(("author", body)) + 1 :]
    assert after[:2] == [
        ("gloss", f'{SECOND} · message "the answer"'),
        ("gloss", f'sf-a5 · task "{TITLE}"'),
    ]


def test_a_message_gloss_opens_the_thread_at_that_message(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = _snap()
    _, _, events = _fake(monkeypatch, press=(SECOND,))

    detail.thread(snap, snap.channels["k1"], 10.0)
    asked = fleet_find.take_asked()
    assert asked == Hit(ROOT, Kind.LINK, "k1", "the answer", Field.TEXT, message=SECOND)
    fleet_find.ask(asked)

    focus = FocusState()
    opened: list[str] = []
    fleet_find.draw(
        snap,
        focus,
        fleet_find.FleetFind(),
        100.0,
        1e9,
        set(),
        None,
        MagicMock(),
        link_opened=lambda: opened.append("thread"),
    )
    assert focus.target == OnLink("k1", ROOT, "coordinator-feature")
    assert opened == ["thread"]

    # The thread scrolls to the message once: before its subject, after the
    # message above it.
    events.clear()
    detail.thread(snap, snap.channels["k1"], 10.0)
    scroll = events.index(("scroll", ""))
    assert events.index(("author", f"see {SECOND} and sf-a5")) < scroll
    assert scroll < events.index(("author", "the answer"))
    assert fleet_find.to_open_at("k1") is None

    events.clear()
    detail.thread(snap, snap.channels["k1"], 10.0)
    assert ("scroll", "") not in events


def test_a_message_to_open_waits_for_its_own_thread() -> None:
    snap = _snap()
    other = Channel("k2", "elsewhere", frozenset({"sess-1", "sess-2"}), "", 1.0)
    snap = dataclasses.replace(snap, channels=MappingProxyType({**snap.channels, "k2": other}))
    fleet_find.choose(
        snap,
        FocusState(),
        Hit(ROOT, Kind.LINK, "k1", "the answer", Field.TEXT, message=SECOND),
        set(),
        None,
    )
    assert fleet_find.to_open_at("k2") is None
    assert fleet_find.to_open_at("k1") == SECOND


def test_a_fleet_search_link_hit_opens_its_thread_at_no_message() -> None:
    snap = _snap()
    focus = FocusState()
    fleet_find.choose(
        snap, focus, Hit(OTHER, Kind.LINK, "k1", "coordinator-feature", Field.TEXT), set(), None
    )
    assert focus.target == OnLink("k1", OTHER, "coordinator-feature")
    assert fleet_find.to_open_at("k1") is None


def test_a_link_the_store_no_longer_holds_points_at_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = dataclasses.replace(_snap(), channels=MappingProxyType({}))
    focus = FocusState()
    fleet_find.choose(snap, focus, Hit(OTHER, Kind.LINK, "k1", "gone", Field.TEXT), set(), None)
    assert not isinstance(focus.target, OnLink)
    assert focus.node(snap) == OTHER


# -- the transcript's prose ----------------------------------------------------------


def _fed(*pairs: tuple[SegmentKind, str]) -> TypesetFeed:
    t = Transcript()
    for kind, text in pairs:
        t.append(kind, text)
    cache = NodeTranscript()
    cache.sync(t, t.published_length)
    feed = TypesetFeed()
    feed.advance(cache)
    return feed


class _Documents:
    """``typeset.document`` recorded, asking its host for each hosted part."""

    def __init__(self) -> None:
        self.parts: list[tuple[typeset.Part, ...]] = []

    def __call__(self, _cache: Any, _key: Any, parts: Any, **kw: Any) -> float:
        self.parts.append(parts)
        host = kw.get("host")
        for index, part in enumerate(parts):
            if isinstance(part, Hosted) and host is not None:
                host(index, part)
        return 0.0


def _draw_generation(
    monkeypatch: pytest.MonkeyPatch, feed: TypesetFeed, snap: Snapshot
) -> tuple[typeset.Part, ...]:
    documents = _Documents()
    monkeypatch.setattr(typeset, "document", documents)
    transcript_pane._draw_generation(feed, feed.generations[0], True, [], None, snap=snap)
    [parts] = documents.parts
    return parts


PROSE = "I picked up **sf-a5** and c-ffffffffffff.\n"


def test_closed_prose_is_glossed_under_its_run_and_its_text_is_as_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed = _fed((SegmentKind.OUTPUT, PROSE), (SegmentKind.TOOL_CALL, "Read(x)\n"))
    _, links, _ = _fake(monkeypatch)

    parts = _draw_generation(monkeypatch, feed, _snap())

    assert parts[0] == typeset.Part(PROSE)
    assert isinstance(parts[1], HostOnly) and parts[1].text == ""
    assert links.drawn == [f'sf-a5 · task "{TITLE}"']
    # Nothing of the gloss is copied with the log.
    assert TITLE not in feed.visible_text(True)


def test_a_title_replaced_after_the_run_was_parsed_is_drawn_as_it_is_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed = _fed((SegmentKind.OUTPUT, PROSE), (SegmentKind.TOOL_CALL, "Read(x)\n"))
    _, links, _ = _fake(monkeypatch)

    snap = _snap()
    before = _draw_generation(monkeypatch, feed, snap)
    renamed = dataclasses.replace(_snap("the title it has now"), seq=snap.seq + 1)
    after = _draw_generation(monkeypatch, feed, renamed)

    # The parse is not made again: the same parts, the run's text untouched.
    assert after is before
    assert links.drawn == [f'sf-a5 · task "{TITLE}"', 'sf-a5 · task "the title it has now"']


def test_prose_naming_nothing_the_store_holds_has_no_gloss_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed = _fed((SegmentKind.OUTPUT, "nothing here\n"), (SegmentKind.TOOL_CALL, "Read(x)\n"))
    _, links, _ = _fake(monkeypatch)

    parts = _draw_generation(monkeypatch, feed, _snap())

    assert not any(isinstance(part, HostOnly) for part in parts)
    assert links.drawn == []


def test_an_id_resolved_after_the_run_closed_gains_its_gloss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed = _fed((SegmentKind.OUTPUT, PROSE), (SegmentKind.TOOL_CALL, "Read(x)\n"))
    _, links, _ = _fake(monkeypatch)
    bare = dataclasses.replace(_snap(), tasks=MappingProxyType({}), seq=1)

    first = _draw_generation(monkeypatch, feed, bare)
    then = _draw_generation(monkeypatch, feed, dataclasses.replace(_snap(), seq=2))

    assert len(then) == len(first) + 1
    assert then[0] is first[0]
    assert links.drawn == [f'sf-a5 · task "{TITLE}"']


def test_the_open_run_is_glossed_under_its_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    feed = _fed((SegmentKind.OUTPUT, "still writing about sf-a5"))
    assert feed.open is not None
    _, links, _ = _fake(monkeypatch)
    stream = MagicMock()
    monkeypatch.setattr(typeset, "stream", lambda *_a, **_k: stream)

    transcript_pane._draw_run(feed.views, feed.open, [], None, snap=_snap())

    stream.draw.assert_called_once()
    assert links.drawn == [f'sf-a5 · task "{TITLE}"']


def test_the_log_draws_a_gloss_under_closed_and_open_prose_in_a_real_frame(
    seam: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Through the library and a real ImGui frame: the closed run's gloss is the
    hosted part the seam hands back, and the open run's is drawn under its
    stream; the closed run is set from its text as written.
    """
    from tests import test_typeset_views as rig

    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, PROSE)
    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    transcript.append(SegmentKind.OUTPUT, "and now sf-a5 again")
    store = _store()
    store.apply(
        AgentSpawned(
            node_id=("sess-9", None),
            parent=None,
            task="the log drawn",
            model="m",
            started_at=0.0,
            transcript=transcript,
        ),
        now=1.0,
    )
    snap = store.snapshot()
    drawn: list[str] = []
    real_link = widgets.link

    def link(label: str, **kw: Any) -> bool:
        drawn.append(label)
        return real_link(label, **kw)

    monkeypatch.setattr(widgets, "link", link)
    state = transcript_pane.TranscriptState(mode=transcript_pane.RenderMode.TYPESET)

    for _ in range(2):
        drawn.clear()
        rig.frame(seam, lambda: transcript_pane.draw(snap, state, ("sess-9", None)))

    assert drawn == [f'sf-a5 · task "{TITLE}"'] * 2
    feed = state.feeds[("sess-9", None)]
    # What the library set is the run's prose; the gloss part gives no text.
    assert feed.views.texts(feed.generations[0].key) == (
        "I picked up sf-a5 and c-ffffffffffff.",
        "",
        "Read(x)",
    )


# -- every real caller hands the snapshot on ---------------------------------------

_HANDED = {
    board_pane: (
        "_tasks",
        "_task_row",
        "_concerns",
        "_typeset_tasks",
        "_typeset_task_row",
        "_typeset_concerns",
        "_typeset_concern_row",
    ),
    transcript_pane: ("_draw_typeset", "_draw_generation", "_draw_run"),
}


@pytest.mark.parametrize("module", list(_HANDED), ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_every_call_that_draws_a_gloss_is_handed_the_snapshot(module: Any) -> None:
    """
    ``snap`` is optional on these, for the tests that stub them positionally,
    and None glosses nothing: so a call inside the module that left it out would
    draw no gloss and fail nothing else. Each one is read for it here.
    """
    import ast
    import inspect

    names = _HANDED[module]
    calls = [
        node
        for node in ast.walk(ast.parse(inspect.getsource(module)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names
    ]
    assert {call.func.id for call in calls if isinstance(call.func, ast.Name)} == set(names)
    for call in calls:
        given = [a for a in call.args if isinstance(a, ast.Name)]
        given += [k.value for k in call.keywords if isinstance(k.value, ast.Name)]
        assert "snap" in {a.id for a in given}, ast.unparse(call)
