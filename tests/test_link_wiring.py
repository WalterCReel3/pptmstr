"""
A click on a link in a markdown view reaches the app's link policy, and nothing
literal is ever clickable.

The default handler (``typeset.follow_links``) is the whole of the wiring: no
pane passes ``on_link``, so a view that does not take the default is a pane whose
links do nothing. Each test installs a recorder in its place, and none spawns
anything; ``tests/conftest.py`` takes whatever was installed away before each test.
"""

from __future__ import annotations

import dataclasses
import inspect
import time
from collections.abc import Callable, Coroutine, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from pptmstr import links
from pptmstr.log import LOG
from pptmstr.model import LaunchSpec, NewWorktree, RequestedWorktree
from pptmstr.ui import typeset
from pptmstr.ui.typeset import Kind, Part, gate, themes, views
from tests.test_typeset_views import _inks
from tests.test_typeset_views import frame as _drawn_in

if TYPE_CHECKING:
    from pptmstr.driver import AgentSession
    from pptmstr.intents import Intent
    from tests.test_app import _Process as _ProcessT

ADDRESS = "https://example.com/a"
LINKED = f"Read [the page]({ADDRESS}) first."


class Recorder(list[str]):
    """
    A link handler that keeps what it was called with; one object, so a view's
    ``on_link`` can be checked to be it.
    """

    def __call__(self, destination: str) -> None:
        self.append(destination)


@pytest.fixture
def followed(monkeypatch: pytest.MonkeyPatch) -> Iterator[Recorder]:
    """
    The process's link handler, for the test: the destinations it was called with.
    """
    seen = Recorder()
    typeset.follow_links(seen)
    yield seen


def frame(im: Any, body: Callable[[], object]) -> None:
    """
    ``tests.test_typeset_views.frame``, for a body whose answer is not wanted.
    """

    def drawn() -> None:
        body()

    _drawn_in(im, drawn)


def _only_view(cache: typeset.ViewCache, key: str) -> Any:
    made = cache.views(key)
    assert len(made) == 1
    return made[0]


def _takes(view: Any, handler: Callable[[str], object]) -> bool:
    """
    Whether ``view`` follows a link through the installed ``handler``.
    """
    return isinstance(view.on_link, views._Followed) and view.on_link.handler is handler


def test_app_start_up_installs_links_follow_before_the_loop() -> None:
    """
    Read from ``app.main``'s source, as the other start-up orderings are
    (``tests/test_app.py``): reaching ``immapp.run`` needs a window.
    """
    from pptmstr import app

    main = inspect.getsource(app.main)
    assert main.count("typeset.follow_links(") == 1
    assert "typeset.follow_links(links.follow, refusal=links.followable)" in main
    assert main.index("hello_imgui.RunnerParams()") < main.index("typeset.follow_links(")
    assert main.index("typeset.follow_links(") < main.index("immapp.run(runner)")
    assert inspect.getsource(app).count("follow_links(") == 1
    # The local-file shell is installed beside it, not instead of it: the global default
    # stays ``links.follow``, and a view with no link context takes only that.
    assert main.count("typeset.follow_local_links(") == 1
    assert main.index("typeset.follow_links(") < main.index("typeset.follow_local_links(")
    assert main.index("typeset.follow_local_links(") < main.index("immapp.run(runner)")


@pytest.mark.parametrize(
    "draw",
    [
        lambda cache: typeset.markdown(cache, "k", LINKED),
        lambda cache: typeset.document(cache, "k", (Part(LINKED),)),
        lambda cache: typeset.document(cache, "k", (Part(LINKED),), height_cap=40.0),
    ],
    ids=["markdown", "document", "capped"],
)
def test_a_settled_markdown_view_with_no_on_link_takes_the_default(
    seam: Any, followed: Recorder, draw: Callable[[typeset.ViewCache], float]
) -> None:
    cache = typeset.ViewCache()
    frame(seam, lambda: draw(cache))
    assert _takes(_only_view(cache, "k"), followed)


def _settled(cache: typeset.ViewCache) -> Callable[[], object]:
    return lambda: typeset.markdown(cache, "k", LINKED)


def _streamed(cache: typeset.ViewCache) -> Callable[[], object]:
    handle = typeset.stream(cache, "s")
    if not handle.text:
        handle.append(LINKED)
    return handle.draw


@pytest.mark.parametrize("made", [_settled, _streamed], ids=["settled", "stream"])
def test_a_link_in_a_view_with_the_default_is_drawn_in_the_link_ink(
    seam: Any, followed: Recorder, made: Callable[[typeset.ViewCache], Callable[[], object]]
) -> None:
    """
    The library takes the link ink when its view makes its converter, in the view's
    constructor: a view handed its handler after that is clickable and set plain.
    """
    cache = typeset.ViewCache()
    assert themes.palette().link in _inks(seam, made(cache))


@pytest.mark.parametrize("made", [_settled, _streamed], ids=["settled", "stream"])
def test_a_handler_installed_after_a_view_was_drawn_inks_and_follows_its_links(
    seam: Any, made: Callable[[typeset.ViewCache], Callable[[], object]]
) -> None:
    """
    The app installs before any view exists. One installed later moves the epoch,
    so each view is made again at its next draw, with the handler from the start.
    """
    cache = typeset.ViewCache()
    assert themes.palette().link not in _inks(seam, made(cache))
    seen = Recorder()
    typeset.follow_links(seen)
    assert themes.palette().link in _inks(seam, made(cache))
    (view,) = cache.views("k") or cache.views("s")
    assert _takes(view, seen)


def test_an_explicit_on_link_wins_over_the_default(seam: Any, followed: Recorder) -> None:
    mine = Recorder()
    cache = typeset.ViewCache()
    frame(seam, lambda: typeset.markdown(cache, "k", LINKED, on_link=mine))
    assert _only_view(cache, "k").on_link is mine


def test_a_stream_view_takes_the_default(seam: Any, followed: Recorder) -> None:
    cache = typeset.ViewCache()
    stream = typeset.stream(cache, "s")
    stream.append(LINKED)
    frame(seam, stream.draw)
    assert _takes(stream.view, followed)


def test_a_literal_view_has_no_handler_whatever_its_caller_passed(
    columns_hold: Any, followed: Recorder
) -> None:
    mine = Recorder()
    part = Part(ADDRESS, Kind.LITERAL)
    assert views.literal_unfit(part) is None
    cache = typeset.ViewCache()
    for _ in range(2):
        frame(
            columns_hold,
            lambda: typeset.document(cache, "k", (part,), literal=True, on_link=mine),
        )
        assert _only_view(cache, "k").on_link is None


def test_a_view_of_rows_has_no_handler(columns_hold: Any, followed: Recorder) -> None:
    cache = typeset.ViewCache()
    drew: list[bool] = []
    frame(columns_hold, lambda: drew.append(views.rows(cache, "r", ((ADDRESS, ()),))))
    assert drew == [True]
    assert _only_view(cache, "r").on_link is None


def _click_the_link(im: Any, draw: Callable[[], object], view: Callable[[], Any]) -> None:
    """
    Move onto the first link ``view()`` holds, press and release on it, a frame each.
    """
    held = view()
    row = held.links[0]
    left, top, right, bottom = held.span_rects(row.block, row.start, row.end)[0]
    ox, oy = held.origin
    io = im.get_io()
    io.add_mouse_pos_event(ox + (left + right) / 2.0, oy + (top + bottom) / 2.0)
    frame(im, draw)
    io.add_mouse_button_event(0, True)
    frame(im, draw)
    io.add_mouse_button_event(0, False)
    frame(im, draw)
    io.add_mouse_pos_event(-1.0, -1.0)
    frame(im, draw)


def test_a_click_on_a_link_in_a_settled_document_calls_the_handler_and_selects_nothing(
    seam: Any, followed: Recorder
) -> None:
    cache = typeset.ViewCache()

    def draw() -> None:
        typeset.document(cache, "k", (Part(LINKED),))

    frame(seam, draw)
    _click_the_link(seam, draw, lambda: _only_view(cache, "k"))
    assert followed == [ADDRESS]
    assert _only_view(cache, "k").selection is None


def test_a_click_on_a_link_in_a_stream_calls_the_handler(seam: Any, followed: Recorder) -> None:
    cache = typeset.ViewCache()
    stream = typeset.stream(cache, "s")
    stream.append(LINKED + "\n\n")

    def draw() -> None:
        stream.draw()

    frame(seam, draw)
    _click_the_link(seam, draw, lambda: stream.view)
    assert followed == [ADDRESS]


def test_with_no_handler_installed_a_link_is_inert(seam: Any) -> None:
    cache = typeset.ViewCache()
    frame(seam, lambda: typeset.markdown(cache, "k", LINKED))
    assert _only_view(cache, "k").on_link is None


def test_a_raising_handler_is_logged_and_leaves_typeset_text_on(seam: Any) -> None:
    """
    The library calls the handler inside its draw, which pptmstr makes inside
    ``_DRAWING``: what the handler raises is pptmstr's, not the library stopping.
    """
    called: list[str] = []

    def raising(destination: str) -> None:
        called.append(destination)
        raise RuntimeError("the opener broke\nover two lines")

    typeset.follow_links(raising)
    cache = typeset.ViewCache()

    def draw() -> None:
        typeset.document(cache, "k", (Part(LINKED),))

    frame(seam, draw)
    mark = len(LOG.snapshot()[0])
    _click_the_link(seam, draw, lambda: _only_view(cache, "k"))
    assert called == [ADDRESS]
    assert gate._GATE.stopping is None and typeset.can_draw()
    said = [(e.level.name, e.source, e.text) for e in LOG.snapshot()[0][mark:]]
    raised = "RuntimeError: the opener broke over two lines"
    assert said == [("ERROR", "link", f"the link handler raised on {ADDRESS!r}: {raised}")]


def _hover_the_link(im: Any, draw: Callable[[], object], view: Callable[[], Any]) -> None:
    """
    Move onto the first link ``view()`` holds and draw a frame there.
    """
    held = view()
    row = held.links[0]
    left, top, right, bottom = held.span_rects(row.block, row.start, row.end)[0]
    ox, oy = held.origin
    im.get_io().add_mouse_pos_event(ox + (left + right) / 2.0, oy + (top + bottom) / 2.0)
    frame(im, draw)


@pytest.fixture
def tooltips(seam: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """
    What ImGui was asked to show as a tooltip, while the test runs.
    """
    shown: list[str] = []
    monkeypatch.setattr(seam, "set_tooltip", shown.append)
    yield shown
    seam.get_io().add_mouse_pos_event(-1.0, -1.0)
    frame(seam, lambda: None)


@pytest.mark.parametrize(
    ("destination", "said"),
    [
        ("pptmstr/ui/typeset/gate.py", "not opened: the destination has no scheme"),
        ("vscode://file/x", "not opened: the vscode: scheme is not followed"),
        ("https://a@b.example/", "not opened: the https: destination names a user before its host"),
    ],
)
def test_a_refused_link_under_the_mouse_says_why(
    seam: Any, tooltips: list[str], destination: str, said: str
) -> None:
    typeset.follow_links(Recorder(), refusal=links.followable)
    cache = typeset.ViewCache()

    def draw() -> None:
        typeset.document(cache, "k", (Part(f"Read [this]({destination}) first."),))

    frame(seam, draw)
    assert tooltips == []
    _hover_the_link(seam, draw, lambda: _only_view(cache, "k"))
    assert tooltips == [said]


def test_a_refused_link_in_a_stream_says_why(seam: Any, tooltips: list[str]) -> None:
    typeset.follow_links(Recorder(), refusal=links.followable)
    cache = typeset.ViewCache()
    stream = typeset.stream(cache, "s")
    stream.append("Read [this](ftp://x.org/a) first.\n\n")
    frame(seam, stream.draw)
    _hover_the_link(seam, stream.draw, lambda: stream.view)
    assert tooltips == ["not opened: the ftp: scheme is not followed"]


@pytest.mark.parametrize(
    ("refusal", "on_link", "source"),
    [
        (links.followable, None, LINKED),
        (None, None, "Read [this](ftp://x.org/a) first."),
        (links.followable, Recorder(), "Read [this](ftp://x.org/a) first."),
    ],
    ids=["followable", "no-refusal-installed", "explicit-on-link"],
)
def test_no_tooltip_where_nothing_is_refused_or_the_policy_is_not_the_apps(
    seam: Any,
    tooltips: list[str],
    refusal: Callable[[str], str | None] | None,
    on_link: Recorder | None,
    source: str,
) -> None:
    typeset.follow_links(Recorder(), refusal=refusal)
    cache = typeset.ViewCache()

    def draw() -> None:
        typeset.document(cache, "k", (Part(source),), on_link=on_link)

    frame(seam, draw)
    _hover_the_link(seam, draw, lambda: _only_view(cache, "k"))
    assert _only_view(cache, "k").hovered_link is not None
    assert tooltips == []


# -- New Task's links reach the store at the new session's announce -------------------
#
# planning/2026-11-20-a-session-can-start-linked.md, R4 and R5. These are links in
# the channel sense, between two leads, and not the markdown links above; they share
# the file because the task that built them was given it.


_PEER_TASKS = ("the api lead", "the web lead")


def _says_once_started() -> Callable[[AgentSession], list[Intent]]:
    """
    The run of each session the test launches: nothing for a peer (by its
    task), and for any other a task declared on its first line, which stands
    for the first tool call the session makes.
    """

    def says(session: AgentSession) -> list[Intent]:
        from pptmstr.intents import TaskDeclared
        from pptmstr.model import Task

        if session.task in _PEER_TASKS:
            return []
        task = Task(id="t-first", title="first act", declared_at=time.monotonic())
        return [TaskDeclared(task, session.node_id)]

    return says


def _launch(process: Any, *links: Any, task: str = "coordinate the leads") -> object:
    """``app._launch`` of a new session with ``links``, run to its outcome."""
    from tests.test_app import _nothing

    before = len(process.state.launches)
    spec = LaunchSpec(task=task, model="claude-sonnet-5", cwd="/tmp", links=links)
    process.app._launch(process.state, spec)
    outcome = process.state.launches[before].future.result(timeout=5.0)
    process.bridge.submit(_nothing()).result(timeout=5.0)
    return outcome


def _a_running_peer(process: _ProcessT, peers: set[str]) -> str:
    _launch(process, task="the api lead")
    process.frame()
    [peer] = [node[0] for node in process.sessions]
    peers.add(peer)
    return peer


def _positions(applied: list[object], session_id: str) -> tuple[int, list[int], int]:
    from pptmstr.intents import AgentSpawned, ChannelLinked, TaskDeclared

    spawned = next(
        n
        for n, i in enumerate(applied)
        if isinstance(i, AgentSpawned) and i.node_id == (session_id, None)
    )
    linked = [
        n for n, i in enumerate(applied) if isinstance(i, ChannelLinked) and session_id in i.members
    ]
    first = next(n for n, i in enumerate(applied) if isinstance(i, TaskDeclared))
    return spawned, linked, first


def test_a_launchs_links_are_queued_after_its_announce_and_before_its_run_acts(
    tmp_path: Path,
) -> None:
    """
    The property's second half: the ``ChannelLinked`` of each row is on the
    bridge queue behind the session's ``AgentSpawned`` and ahead of anything its
    run emits, though the run emits on its first line -- so the link is in the
    store before any tool call of the session's reaches it. Applied, both links
    are live with the new session as a member, in row order.
    """
    from pptmstr.app import LaunchStarted
    from pptmstr.model import LinkAsked
    from tests.test_app import _Process

    peers: set[str] = set()
    with _Process(tmp_path, _says_once_started()) as process:
        peer = _a_running_peer(process, peers)
        outcome = _launch(
            process, LinkAsked(peer, "api", "the api contract"), LinkAsked(peer, "api-2", "")
        )
        process.frame()
        [started] = [node[0] for node in process.sessions if node[0] != peer]
        applied = list(process.applied)
        snap = process.state.store.snapshot()

    assert isinstance(outcome, LaunchStarted)
    spawned, linked, first = _positions(applied, started)
    assert len(linked) == 2 and spawned < linked[0] < linked[1] < first
    assert [applied[n].name for n in linked] == ["api", "api-2"]  # type: ignore[attr-defined]
    live = {c.name: c for c in snap.channels_of(started) if c.live}
    assert set(live) == {"api", "api-2"}
    assert live["api"].members == frozenset({started, peer})
    assert live["api"].charter == "the api contract"
    assert process.state.launch_links == {}
    assert process.state.not_done == []


def test_a_launch_held_behind_a_run_still_ending_links_at_its_late_announce(
    tmp_path: Path,
) -> None:
    """
    A session the pool holds is announced later, from ``on_announced``; its
    links ride there too, behind its ``AgentSpawned`` and ahead of its run.
    """
    import asyncio

    from pptmstr.model import LinkAsked
    from tests.test_app import _nothing, _Process

    peers: set[str] = set()
    with _Process(tmp_path, _says_once_started()) as process:
        peer = _a_running_peer(process, peers)
        held: list[Any] = []
        pool = process.state.pool
        assert pool is not None
        taking = pool.submit

        def hold(session: Any) -> bool:
            held.append(session)
            return True

        pool.submit = hold  # type: ignore[method-assign]
        _launch(process, LinkAsked(peer, "api", ""))
        process.frame()
        [session] = held
        assert not any(
            getattr(i, "channel_id", None) and session.session_id in i.members  # type: ignore[attr-defined]
            for i in process.applied
        ), "a link was queued before its session was announced"

        async def admit() -> None:
            pool.submit = taking  # type: ignore[method-assign]
            taking(session)
            await asyncio.sleep(0)

        process.bridge.submit(admit()).result(timeout=5.0)
        process.bridge.submit(_nothing()).result(timeout=5.0)
        process.frame()
        applied = list(process.applied)
        snap = process.state.store.snapshot()

    spawned, linked, first = _positions(applied, session.session_id)
    assert len(linked) == 1 and spawned < linked[0] < first
    assert [c.name for c in snap.channels_of(session.session_id) if c.live] == ["api"]


def test_a_link_whose_peer_ended_before_the_announce_is_said_and_the_session_runs_unlinked(
    tmp_path: Path,
) -> None:
    """
    R5: the peer ends between the press and the announce. The store refuses
    that row, the session runs, and the refusal names both sessions -- the
    operator pressed New Task, not Link leads. Another row still links.
    """
    from pptmstr.intents import AgentFinished
    from pptmstr.model import AgentState, LinkAsked
    from pptmstr.ui import session_menu
    from tests.test_app import _Process

    peers: set[str] = set()
    with _Process(tmp_path, _says_once_started()) as process:
        gone = _a_running_peer(process, peers)
        _launch(process, task="the web lead")
        process.frame()
        [stays] = [node[0] for node in process.sessions if node[0] not in peers]
        peers.add(stays)
        process.bridge.emit(AgentFinished((gone, None), AgentState.DONE, time.monotonic()))
        process.frame()

        _launch(process, LinkAsked(gone, "api", ""), LinkAsked(stays, "web", ""))
        process.frame()
        [started] = [node[0] for node in process.sessions if node[0] not in peers]
        snap = process.state.store.snapshot()
        said = list(process.state.not_done)

    rec = snap.get((started, None))
    assert rec is not None and not rec.state.is_final
    assert [c.name for c in snap.channels_of(started) if c.live] == ["web"]
    assert said == [
        f"#api: {session_menu.peer_label(snap, started)} was started but not linked to"
        f" {session_menu.peer_label(snap, gone)}: a member is not a running session"
    ]
    assert "coordinate the leads" in said[0] and "the api lead" in said[0]


def test_a_launch_the_shell_refuses_a_link_for_starts_nothing(tmp_path: Path) -> None:
    """
    New Task checks the shell's refusals before the press; one that holds at
    the launch all the same returns before the pool has the session, so nothing
    runs unlinked that the operator was not told of, and the draft goes back.
    """
    from pptmstr.app import LaunchRefused
    from pptmstr.model import LinkAsked
    from tests.test_app import _Process

    peers: set[str] = set()
    with _Process(tmp_path, _says_once_started()) as process:
        peer = _a_running_peer(process, peers)
        process.state.channels_unlisted = "permission denied"
        outcome = _launch(process, LinkAsked(peer, "api", ""))
        process.frame()
        sessions = set(process.sessions)

    assert isinstance(outcome, LaunchRefused)
    assert "could not be listed" in outcome.reason and "#api" in outcome.reason
    assert sessions == {(peer, None)}


def test_a_launch_with_no_links_queues_none(tmp_path: Path) -> None:
    from pptmstr.intents import ChannelLinked
    from tests.test_app import _Process

    with _Process(tmp_path, _says_once_started()) as process:
        _launch(process)
        process.frame()
        applied = list(process.applied)

    assert not any(isinstance(i, ChannelLinked) for i in applied)


def test_a_requested_session_is_linked_to_its_author_at_its_announce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``request_session``'s default link (S13), through the window: the author's
    own ``measure_request`` -- wired by ``_start_launch`` with the author's id
    -- checks it at park against the window's store (the checkout is read at
    the operator's press), the release resolves it again, and the session the
    request starts is announced linked to its author under the name pptmstr
    gave, as New Task's links are.
    """
    from pptmstr import launchrequest, worktree
    from pptmstr.gate.policy import Policy
    from pptmstr.model import RequestHeld, RequestUnread
    from pptmstr.ui import launcher
    from tests.test_app import _nothing, _Process
    from tests.test_launch_requests import ASKED_ARGS, PLAN

    monkeypatch.setattr(
        launcher,
        "read_checkout",
        lambda directory, base_ref="HEAD": launcher.CheckoutRead(
            directory, worktree.NotARepository()
        ),
    )
    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(worktree, "tree_entries", lambda *a, **k: ())
    monkeypatch.setattr(worktree, "claude_changes", lambda *a, **k: ())
    monkeypatch.setattr(worktree, "uncommitted_paths", lambda *a, **k: ())
    monkeypatch.setattr(launcher, "make_worktree", lambda plan: None)
    peers: set[str] = set()
    with _Process(tmp_path, _says_once_started()) as process:
        author = _a_running_peer(process, peers)
        measure = process.sessions[(author, None)].measure_request
        assert measure is not None
        state: Any = process.state
        request_id = f"{author[:8]}-toolu_01"
        node = (author, None)
        # ``measure`` is an ``async def``; the attribute is typed as returning an Awaitable.
        unread = process.bridge.submit(
            cast(Coroutine[Any, Any, Any], measure(request_id, "/repo", ASKED_ARGS, node, False))
        ).result(timeout=5.0)
        # The operator's press reads the checkout and keeps the read for the plan.
        parked = process.bridge.submit(
            cast(Coroutine[Any, Any, Any], measure(request_id, "/repo", ASKED_ARGS, node, True))
        ).result(timeout=5.0)
        unknown = process.bridge.submit(
            cast(
                Coroutine[Any, Any, Any],
                measure(f"{request_id}x", "/repo", {**ASKED_ARGS, "links": ["nope"]}, node, False),
            )
        ).result(timeout=5.0)
        links = launchrequest.resolve_links(
            None,
            snap=state.store.snapshot(),
            requester=author,
            request_id=request_id,
            branch="feat-x",
            written=(),
        )
        assert isinstance(links, tuple)
        request = launchrequest.Request(
            id=request_id,
            requester=launchrequest.Requester((author, None), Policy.STRICT, False, "/repo"),
            asked=launchrequest.Asked(branch="feat-x", task="Build X.\nMore.", reason="r"),
            approval=launchrequest.ByOperator(seen_at=1.0, edited=False),
            asked_args=dict(ASKED_ARGS),
            at=2.0,
            links=links,
        )
        # The handler's order: the shell's plan, recorded on the request, then
        # the launch that makes it.
        plan = process.sessions[(author, None)].plan_requested
        assert plan is not None
        planned = plan(request_id, "/repo", "feat-x")
        assert isinstance(planned, launchrequest.Planned)
        request = dataclasses.replace(request, planned=planned)
        outcome = process.bridge.submit(process.app._launch_from_request(state, request)).result(
            timeout=5.0
        )
        process.bridge.submit(_nothing()).result(timeout=5.0)
        process.frame()
        snap = state.store.snapshot()

    # Nothing is read before the press; the rung is already measured against the live author.
    assert isinstance(unread, RequestUnread) and unread.rung == parked.rung
    # The worktree placed, carrying that rung.
    assert isinstance(parked, RequestedWorktree) and parked.warning == ""
    assert (
        NewWorktree(**{f.name: getattr(parked, f.name) for f in dataclasses.fields(PLAN)}) == PLAN
    )
    # Only a measure wired with the author's id can tell its links apart.
    assert isinstance(unknown, RequestHeld) and "no live link named #nope" in unknown.reason
    assert isinstance(outcome, launchrequest.Launched)
    live = [c for c in snap.channels_of(outcome.session_id) if c.live]
    assert [c.name for c in live] == [launchrequest.link_name("feat-x", request_id, 0)]
    assert live[0].members == frozenset({outcome.session_id, author})
    assert live[0].charter == ""
