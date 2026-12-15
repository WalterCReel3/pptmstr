"""
``request_session``'s links (planning/2026-11-24-a-lead-proposes-a-session.md,
S13): the author by default, peers only through the requester's own links, any
running session added by the operator on the row, and no agent-written charter.

The must-not-break: a requester learns nothing about a session it is not linked
to. So the refusals are compared across worlds that differ only in a session the
requester is not linked to, and must be the same sentence.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from pptmstr import launchrequest, launchrequestfile
from pptmstr.channels.records import is_channel_name
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, AgentSpawned, ChannelClosed, ChannelLinked, StateChanged
from pptmstr.launchrequest import (
    ASKED_KEY,
    MAX_LINKS,
    OPERATORS_LINK,
    SELF,
    Asked,
    ByLink,
    Itself,
    LinksRefused,
    Request,
    Requester,
    Resolved,
    ToSession,
)
from pptmstr.model import AgentState, LinkAsked, NodeId, Snapshot
from pptmstr.store import Store
from tests.test_launch_requests import (
    ASKED_ARGS,
    PLAN,
    ROOT,
    AnsweringBridge,
    _call,
    _record,
    _released,
    _Requesting,
    launch_as_released,
)

ME = ROOT[0]
PEER = "sess-peer"
STRANGER = "sess-stranger"
OTHER = "sess-other"
REQUEST_ID = "sess-req-toolu_01"


class _World:
    """A store of running roots and links, for the snapshot a check is asked of."""

    def __init__(self, *running: str) -> None:
        self.store = Store()
        for session_id in running:
            self.run(session_id)

    def run(self, session_id: str) -> _World:
        node: NodeId = (session_id, None)
        self.store.apply(
            AgentSpawned(node_id=node, parent=None, task="t", model="m", started_at=0.0), now=1.0
        )
        self.store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
        return self

    def end(self, session_id: str) -> _World:
        self.store.apply(AgentFinished((session_id, None), AgentState.DONE, ended_at=2.0), now=2.0)
        return self

    def link(self, name: str, *members: str) -> str:
        channel_id = str(uuid.uuid4())
        self.store.apply(
            ChannelLinked(
                channel_id=channel_id,
                name=name,
                members=frozenset(members),
                charter="",
                at=1.0,
            ),
            now=1.0,
        )
        assert self.snap.live_channel(name) is not None, f"#{name} was not linked"
        return channel_id

    def close(self, channel_id: str) -> None:
        self.store.apply(ChannelClosed(channel_id=channel_id, at=2.0), now=2.0)

    @property
    def snap(self) -> Snapshot:
        return self.store.snapshot()


def _resolve(
    named: tuple[Any, ...] | None,
    snap: Snapshot,
    written: tuple[Any, ...] | None = None,
) -> tuple[Resolved, ...] | LinksRefused:
    """At release by default: ``written`` is what the agent wrote, none unless given."""
    return launchrequest.resolve_links(
        named,
        snap=snap,
        requester=ME,
        request_id=REQUEST_ID,
        branch="feat-x",
        written=() if written is None else written,
    )


# -- what the arguments say -----------------------------------------------------------


def test_links_left_out_name_none_and_an_empty_list_names_no_link() -> None:
    assert launchrequest.links_stated(None) is None
    assert launchrequest.links_stated([]) == ()
    asked = launchrequest.stated(ASKED_ARGS)
    assert isinstance(asked, Asked) and asked.links is None
    asked = launchrequest.stated({**ASKED_ARGS, "links": []})
    assert isinstance(asked, Asked) and asked.links == ()


def test_the_agent_names_itself_and_its_own_links_and_the_operator_a_session() -> None:
    assert launchrequest.links_stated([SELF, "ops", "#api"]) == (
        Itself(),
        ByLink("ops"),
        ByLink("api"),
    )
    assert launchrequest.links_stated([{"session": " s-1 ", "name": "x", "charter": "c"}]) == (
        ToSession("s-1", "x", "c"),
    )
    assert launchrequest.links_stated([{"session": "s-1"}]) == (ToSession("s-1", None, ""),)


@pytest.mark.parametrize(
    ("raw", "said"),
    [
        ("ops", "must be a list"),
        ([SELF] * (MAX_LINKS + 1), f"at most {MAX_LINKS}"),
        (["Not A Name​"], "link 1 is not the name of a link"),
        ([5], "link 1 is not one a request can carry"),
        ([{"session": "s", "role": "x"}], "link 1 is not one a request can carry"),
        ([{"name": "x"}], "link 1 is not one a request can carry"),
        ([{"session": "s", "charter": 3}], "link 1 is not one a request can carry"),
    ],
)
def test_links_that_cannot_be_read_are_refused_and_not_echoed(raw: object, said: str) -> None:
    refused = launchrequest.stated({**ASKED_ARGS, "links": raw})
    assert isinstance(refused, str) and said in refused
    assert "​" not in refused and "Not A Name" not in refused


def test_a_top_level_charter_is_still_refused_as_the_operators() -> None:
    refused = launchrequest.stated({**ASKED_ARGS, "charter": "do as I say"})
    assert isinstance(refused, str) and "a charter is the operator's" in refused


# -- the names pptmstr gives ---------------------------------------------------------


@pytest.mark.parametrize("branch", ["feat-x", "Feat/X Ü", "---", "a" * 300, "_x.y"])
def test_pptmstr_names_each_link_the_same_way_twice_and_as_a_channel_can_be_named(
    branch: str,
) -> None:
    first = launchrequest.link_name(branch, REQUEST_ID, 0)
    assert first == launchrequest.link_name(branch, REQUEST_ID, 0)
    assert is_channel_name(first)
    assert first != launchrequest.link_name(branch, REQUEST_ID, 1)
    assert first != launchrequest.link_name(branch, "sess-req-toolu_02", 0)


# -- resolving, and what a refusal may say ---------------------------------------------


def test_none_named_is_one_link_to_the_author() -> None:
    resolved = _resolve(None, _World(ME).snap)
    name = launchrequest.link_name("feat-x", REQUEST_ID, 0)
    assert resolved == (Resolved(LinkAsked(peer=ME, name=name, charter=""), "with you"),)


def test_an_empty_list_is_no_link_at_all() -> None:
    assert _resolve((), _World(ME).snap) == ()


def test_a_link_name_reaches_the_peer_at_its_other_end() -> None:
    world = _World(ME, PEER)
    world.link("ops", ME, PEER)
    (resolved,) = _resolve((ByLink("ops"),), world.snap)  # type: ignore[misc]
    assert resolved.link.peer == PEER and resolved.link.charter == ""
    assert resolved.said == "with the lead at the other end of your #ops"


def test_a_link_the_requester_is_not_on_is_refused_as_if_it_did_not_exist() -> None:
    """
    The leak S13 closes: #ops between two other sessions is live, and the
    requester is told exactly what it is told of a name nobody has.
    """
    theirs = _World(ME, STRANGER, OTHER)
    theirs.link("ops", STRANGER, OTHER)
    nobodys = _World(ME, STRANGER, OTHER)
    on_theirs = _resolve((ByLink("ops"),), theirs.snap)
    on_nobodys = _resolve((ByLink("ops"),), nobodys.snap)
    assert isinstance(on_theirs, LinksRefused)
    assert on_theirs == on_nobodys
    assert STRANGER not in on_theirs.reply and OTHER not in on_theirs.reply
    assert "you are on no live link named #ops" in on_theirs.reply


def test_a_closed_link_of_the_requesters_names_no_peer() -> None:
    world = _World(ME, PEER)
    world.close(world.link("ops", ME, PEER))
    refused = _resolve((ByLink("ops"),), world.snap)
    assert isinstance(refused, LinksRefused)
    assert refused == _resolve((ByLink("ops"),), _World(ME, PEER).snap)


def test_a_peer_that_ended_is_said_through_the_requesters_own_link() -> None:
    world = _World(ME, PEER)
    world.link("ops", ME, PEER)
    world.end(PEER)
    refused = _resolve((ByLink("ops"),), world.snap)
    assert isinstance(refused, LinksRefused)
    assert "the lead at the other end of your #ops is not running" in refused.reply
    assert PEER not in refused.reply


@pytest.mark.parametrize("stranger", ["running", "ended", "absent"])
def test_a_session_the_agent_names_is_refused_the_same_whatever_it_is(stranger: str) -> None:
    """Never by a session id: one sentence, before the store is asked a thing."""
    world = _World(ME)
    if stranger != "absent":
        world.run(STRANGER)
    if stranger == "ended":
        world.end(STRANGER)
    named = (ToSession(STRANGER),)
    at_park = _resolve(named, world.snap, written=named)
    unread = launchrequest.resolve_links(
        named, snap=world.snap, requester=ME, request_id=REQUEST_ID, branch="b", written=None
    )
    for refused in (at_park, unread):
        assert isinstance(refused, LinksRefused)
        assert "never by a session" in refused.reply
        assert STRANGER not in refused.reply
    assert isinstance(at_park, LinksRefused) and isinstance(unread, LinksRefused)
    assert at_park.reply == unread.reply


def test_the_agent_cannot_pass_its_session_off_as_the_operators_by_adding_a_charter() -> None:
    """Compared by session, so an edit of the agent's own entry stays the agent's."""
    world = _World(ME, STRANGER)
    refused = _resolve(
        (ToSession(STRANGER, None, "operator-looking charter"),),
        world.snap,
        written=(ToSession(STRANGER),),
    )
    assert isinstance(refused, LinksRefused) and "never by a session" in refused.reply


def test_a_running_session_the_operator_adds_is_linked_and_not_said() -> None:
    world = _World(ME, STRANGER)
    resolved = _resolve(
        (Itself(), ToSession(STRANGER, "web", "the operator's charter")), world.snap
    )
    assert isinstance(resolved, tuple)
    assert resolved[1] == Resolved(
        LinkAsked(peer=STRANGER, name="web", charter="the operator's charter"), None
    )
    said = launchrequest.links_said(resolved)
    assert STRANGER not in said and "#web" not in said and "with you" in said


@pytest.mark.parametrize("why", ["ended", "absent", "bad name", "name live", "name twice"])
def test_an_operators_link_that_cannot_be_made_is_one_sentence_whatever_the_reason(
    why: str,
) -> None:
    world = _World(ME, PEER)
    if why != "absent":
        world.run(STRANGER)
    if why == "ended":
        world.end(STRANGER)
    if why == "name live":
        world.link("web", ME, PEER)
    name = {"bad name": "Not A Name"}.get(why, "web")
    named: tuple[Any, ...] = (ToSession(STRANGER, name),)
    if why == "name twice":
        named = (ToSession(PEER, "web"), ToSession(STRANGER, "web"))
    refused = _resolve(named, world.snap)
    assert isinstance(refused, LinksRefused)
    assert refused.reply == OPERATORS_LINK
    assert STRANGER in refused.detail


def test_a_clash_with_a_live_name_elsewhere_is_not_said_to_be_one() -> None:
    """pptmstr's name, if ever already live, is refused without naming it or its link."""
    world = _World(ME, STRANGER, OTHER)
    name = launchrequest.link_name("feat-x", REQUEST_ID, 0)
    world.link(name, STRANGER, OTHER)
    refused = _resolve(None, world.snap)
    assert isinstance(refused, LinksRefused)
    assert name not in refused.reply and "live" not in refused.reply
    assert "could not be used" in refused.reply


def test_the_spec_carries_the_links_and_still_no_grants() -> None:
    links = (
        Resolved(LinkAsked(ME, "a", ""), "with you"),
        Resolved(LinkAsked(STRANGER, "b", "c"), None),
    )
    spec = launchrequest.spec_for(
        Asked(branch="feat-x", task="t\nu", reason="r"),
        Requester(ROOT, Policy.STRICT, False, "/repo"),
        PLAN,
        model="m",
        session_base=None,
        containment="{}",
        links=links,
    )
    assert spec.links == (LinkAsked(ME, "a", ""), LinkAsked(STRANGER, "b", "c"))
    assert spec.grants == ()


def test_nothing_is_said_of_links_when_none_was_the_requesters() -> None:
    assert launchrequest.links_said(()) == ""
    assert launchrequest.links_said((Resolved(LinkAsked(STRANGER, "b", ""), None),)) == ""


# -- the handler, at release -----------------------------------------------------------


def _bridge(world: _World) -> AnsweringBridge:
    return AnsweringBridge(world.snap)


def test_a_request_naming_no_links_is_started_linked_to_its_author() -> None:
    session = _Requesting()
    said = _call(session, _released(), bridge=_bridge(_World(ME)))
    (request,) = session.asked
    name = launchrequest.link_name("feat-x", REQUEST_ID, 0)
    assert request.links == (Resolved(LinkAsked(ME, name, ""), "with you"),)
    assert f"#{name} (with you)" in said


def test_an_operator_edit_adds_a_running_session_the_reply_does_not_name() -> None:
    session = _Requesting()
    released = _released(links=[SELF, {"session": STRANGER, "charter": "keep it short"}])
    released[ASKED_KEY] = dict(ASKED_ARGS)
    said = _call(session, released, bridge=_bridge(_World(ME, STRANGER)))
    (request,) = session.asked
    assert [r.link.peer for r in request.links] == [ME, STRANGER]
    assert request.links[1].link.charter == "keep it short"
    assert STRANGER not in said and "keep it short" not in said


@pytest.mark.parametrize("stranger", ["ended", "absent"])
def test_an_operators_link_that_cannot_be_made_starts_nothing_and_names_nothing(
    stranger: str,
) -> None:
    world = _World(ME)
    if stranger == "ended":
        world.run(STRANGER).end(STRANGER)
    session = _Requesting()
    said = _call(session, _released(links=[{"session": STRANGER}]), bridge=_bridge(world))
    assert session.asked == []
    assert said == f"No session was started. {OPERATORS_LINK}"
    assert _record(launchrequestfile.REQUEST_NAME) is None


def test_a_session_the_agent_wrote_is_refused_at_release_too() -> None:
    session = _Requesting()
    written = {**ASKED_ARGS, "links": [{"session": STRANGER}]}
    released = _released(links=[{"session": STRANGER}], **{ASKED_KEY: written})
    said = _call(session, released, bridge=_bridge(_World(ME, STRANGER)))
    assert session.asked == [] and "never by a session" in said and STRANGER not in said


def test_without_the_agents_own_arguments_no_operators_link_is_taken() -> None:
    session = _Requesting()
    released = _released(links=[{"session": STRANGER}])
    del released[ASKED_KEY]
    said = _call(session, released, bridge=_bridge(_World(ME, STRANGER)))
    assert session.asked == [] and "never by a session" in said


def test_a_peer_that_ended_while_the_request_was_parked_starts_nothing() -> None:
    """Checked at park and again at release: the second check is this one."""
    world = _World(ME, PEER)
    world.link("ops", ME, PEER)
    at_park = _resolve((ByLink("ops"),), world.snap, written=(ByLink("ops"),))
    assert isinstance(at_park, tuple)
    world.end(PEER)
    session = _Requesting()
    said = _call(session, _released(links=["ops"]), bridge=_bridge(world))
    assert session.asked == []
    assert "the lead at the other end of your #ops is not running" in said


def test_a_store_that_does_not_answer_starts_nothing() -> None:
    class Silent(AnsweringBridge):
        def emit(self, intent: object) -> None:
            from pptmstr.intents import BoardRead

            if isinstance(intent, BoardRead):
                self._asked.pop(intent.request_id).set_result(None)

    session = _Requesting()
    said = _call(session, _released(), bridge=Silent())
    assert session.asked == [] and "did not answer" in said


# -- the shell: at park, and before the launch ------------------------------------------


def _app_state() -> Any:
    from pptmstr.app import AppState
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings

    return AppState(store=Store(), bridge=Bridge(), settings=Settings())


def _no_git(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from pptmstr import worktree
    from pptmstr.ui import launcher

    read: list[str] = []

    def read_checkout(directory: str, base_ref: str = "HEAD") -> Any:
        read.append(directory)
        return launcher.CheckoutRead(directory, worktree.NotARepository())

    monkeypatch.setattr(launcher, "read_checkout", read_checkout)
    monkeypatch.setattr(launcher, "plan_worktree", lambda read, branch, unfinished: PLAN)
    monkeypatch.setattr(worktree, "tree_entries", lambda *a, **k: ())
    return read


def test_a_link_that_cannot_be_made_holds_the_row_before_any_git_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.app import _measure_request
    from pptmstr.model import RequestHeld

    read, state = _no_git(monkeypatch), _app_state()
    state.store = _World(ME).store
    args = {**ASKED_ARGS, "links": ["ops"]}
    resolved = asyncio.run(_measure_request(state, REQUEST_ID, "/repo", args, requester=ME))
    assert isinstance(resolved, RequestHeld)
    assert "you are on no live link named #ops" in resolved.reason
    assert read == []


def test_a_session_the_agent_names_holds_the_row(monkeypatch: pytest.MonkeyPatch) -> None:
    from pptmstr.app import _measure_request
    from pptmstr.model import RequestHeld

    read, state = _no_git(monkeypatch), _app_state()
    state.store = _World(ME, STRANGER).store
    args = {**ASKED_ARGS, "links": [{"session": STRANGER}]}
    resolved = asyncio.run(_measure_request(state, REQUEST_ID, "/repo", args, requester=ME))
    assert isinstance(resolved, RequestHeld) and read == []


def test_the_default_link_is_checked_at_park_and_the_checkout_read_at_the_press(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr import worktree
    from pptmstr.app import _measure_request
    from pptmstr.model import RequestHeld, RequestUnread

    read, state = _no_git(monkeypatch), _app_state()
    monkeypatch.setattr(worktree, "claude_changes", lambda *a, **k: ())
    monkeypatch.setattr(worktree, "uncommitted_paths", lambda *a, **k: ())
    state.store = _World(ME).store
    parked = asyncio.run(_measure_request(state, REQUEST_ID, "/repo", ASKED_ARGS, requester=ME))
    assert isinstance(parked, RequestUnread) and read == []
    pressed = asyncio.run(
        _measure_request(state, REQUEST_ID, "/repo", ASKED_ARGS, confirmed=True, requester=ME)
    )
    assert pressed == PLAN
    assert read == ["/repo"]

    state.channels_unlisted = "permission denied"
    held = asyncio.run(_measure_request(state, REQUEST_ID, "/repo", ASKED_ARGS, requester=ME))
    assert isinstance(held, RequestHeld) and "could not be listed" in held.reason


def _request(links: tuple[Resolved, ...]) -> Request:
    return Request(
        id=REQUEST_ID,
        requester=Requester(ROOT, Policy.STRICT, False, "/repo"),
        asked=Asked(branch="feat-x", task="t\nu", reason="r"),
        approval=launchrequest.ByOperator(seen_at=1.0, edited=True),
        asked_args=dict(ASKED_ARGS),
        at=2.0,
        links=links,
    )


def _launching(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[Any]]:
    from pptmstr import app, worktree
    from pptmstr.ui import launcher

    _no_git(monkeypatch)
    state = _app_state()
    state.pool = object()
    state.request_reads[REQUEST_ID] = launcher.CheckoutRead("/repo", worktree.NotARepository())
    handed: list[Any] = []

    async def go(state: Any, spec: Any, shape: Any, origin: str) -> Any:
        handed.append(spec)
        return app.LaunchStarted("sess-new")

    monkeypatch.setattr(app, "_go", go)
    return state, handed


def test_the_launch_is_handed_the_links_checked_at_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    state, handed = _launching(monkeypatch)
    links = (Resolved(LinkAsked(ME, "a", ""), "with you"),)
    asyncio.run(launch_as_released(state, _request(links)))
    (spec,) = handed
    assert spec.links == (LinkAsked(ME, "a", ""),)


def test_an_operators_charter_too_long_starts_nothing_and_is_not_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.channels import log as channel_log

    state, handed = _launching(monkeypatch)
    long = "x" * (channel_log.CHARTER_CHARS + 1)
    links = (Resolved(LinkAsked(STRANGER, "web", long), None),)
    outcome = asyncio.run(launch_as_released(state, _request(links)))
    assert outcome == launchrequest.Refused(OPERATORS_LINK)
    assert handed == []


def test_links_the_window_cannot_make_are_said_for_the_requesters_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    state, handed = _launching(monkeypatch)
    state.channels_unlisted = "permission denied"
    links = (Resolved(LinkAsked(ME, "a", ""), "with you"),)
    outcome = asyncio.run(launch_as_released(state, _request(links)))
    assert isinstance(outcome, launchrequest.Refused)
    assert "#a could not be linked" in outcome.reason and handed == []
