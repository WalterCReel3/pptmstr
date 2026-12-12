"""
Resuming a session: which id reaches argv, and what happens when the CLI disagrees.

No subprocess anywhere. ``_options()`` is inspected directly, and ``run()`` is driven
against a fake client, because the property under test is an *identity* -- which
session the tree is attached to -- and a live CLI would settle that by accident
rather than by assertion.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from claude_agent_sdk import ContextUsageResponse, ResultMessage, SystemMessage

from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession, LastRan, SessionIdentityError, mode_change_notice
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, AgentSpawned
from pptmstr.model import AgentState, LaunchSpec
from pptmstr.transcript import SegmentKind
from pptmstr.waketext import PPTMSTR_SAYS

RESUMED = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-8888-7777-6666-555555555555"


def init_frame(session_id: str | None) -> SystemMessage:
    """
    The handshake frame, shaped as the SDK really delivers it.

    ``SystemMessage`` carries only ``subtype`` and ``data`` -- there is no
    ``session_id`` attribute to set -- so a test that reached for one would be
    asserting against a message shape that never arrives.
    """
    data: dict[str, object] = {"type": "system", "subtype": "init"}
    if session_id is not None:
        data["session_id"] = session_id
    return SystemMessage(subtype="init", data=data)


def result_frame(session_id: str) -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=10,
        duration_api_ms=8,
        is_error=False,
        num_turns=1,
        session_id=session_id,
    )


class _FakeClient:
    """Enough of ClaudeSDKClient for ``run()`` to finish with no subprocess."""

    def __init__(self, messages: list[object]) -> None:
        self._messages = messages
        # What the loop actually pulled. A test about a stream that must *stop* has
        # to be able to see that it stopped, which the emitted intents cannot show.
        self.consumed: list[object] = []

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        return None

    async def get_context_usage(self) -> ContextUsageResponse:
        # _poll_context logs and drops failures, which keeps ContextPolled out of the
        # intent stream without every test having to filter it.
        raise RuntimeError("no CLI attached")

    async def receive_messages(self) -> AsyncIterator[object]:
        for message in self._messages:
            self.consumed.append(message)
            yield message


def drive(
    session: AgentSession, messages: list[object], monkeypatch: pytest.MonkeyPatch
) -> list[object]:
    """Run one session to completion against a fake stream; return what it emitted."""
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _FakeClient(messages))
    # Tagging is a real filesystem append against a session file no test has; stubbed
    # so these tests are about identity and nothing else.
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    return list(session.bridge.drain())


# -- what reaches argv ---------------------------------------------------------


def test_a_resumed_session_passes_resume_and_no_session_id() -> None:
    """
    The whole design in one assertion: one id reaches the CLI, not two.

    ``ClaudeAgentOptions.session_id`` documents itself as unusable with ``resume``
    unless ``fork_session`` is set, and the transport emits both flags from
    independent blocks with no mutual-exclusion check. Omitting one is what stops the
    question of which wins from ever being asked.
    """
    options = AgentSession(Bridge(), task="carry on", resume=RESUMED)._options()

    assert options.resume == RESUMED
    assert options.session_id is None
    # A fork is what makes a resumed session take a new id instead of continuing the
    # previous one, which is precisely what must not happen here.
    assert options.fork_session is False


def test_a_fresh_session_is_unchanged() -> None:
    """The path that already worked keeps working, and keeps working the same way."""
    session = AgentSession(Bridge(), task="start something")
    options = session._options()

    assert options.session_id == session.session_id
    assert options.resume is None
    assert uuid.UUID(session.session_id).version == 4


def test_session_store_is_left_unset_on_both_paths() -> None:
    """
    Setting it would send the SDK down a materialize-into-a-temp-config-dir branch
    that overrides resume on a copy of these options -- so a session with it set is
    not measuring the path production takes.
    """
    assert AgentSession(Bridge(), task="t")._options().session_store is None
    assert AgentSession(Bridge(), task="t", resume=RESUMED)._options().session_store is None


# -- what the NodeId is, and when ----------------------------------------------


def test_the_node_id_is_the_resumed_id_from_construction() -> None:
    """
    Settled before ``run()``, because three things downstream read it before ``run()``
    is scheduled: ``SessionPool.submit`` keys ``sessions`` on it and announces,
    ``_start`` keys ``_running`` on it, and ``app._seed_brief`` derives the brief
    directory from it. An id learned at the handshake would leave all three stale.
    """
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)

    assert session.session_id == RESUMED
    assert session.node_id == (RESUMED, None)


def test_the_announced_row_carries_the_resumed_id(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    emitted = drive(session, [init_frame(RESUMED), result_frame(RESUMED)], monkeypatch)

    (spawned,) = [i for i in emitted if isinstance(i, AgentSpawned)]
    assert spawned.node_id == (RESUMED, None)


# -- the CLI disagreeing -------------------------------------------------------


def test_a_different_id_at_init_fails_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The load-bearing failure. A CLI that forked to its own id must not be followed:
    every NodeId is derived from the session id, and the pool's maps are keyed on the
    one settled at construction, so continuing would give a live-looking session whose
    send, interrupt and close all silently miss.
    """
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    emitted = drive(session, [init_frame(OTHER)], monkeypatch)

    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.FAILED
    assert finished.node_id == (RESUMED, None)
    assert OTHER in (finished.error or "")


def test_a_different_id_at_the_result_fails_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    ``ResultMessage.session_id`` is checked too, and it is the authoritative reading:
    a required attribute reported after the CLI has settled what it is doing, where
    the init frame is only the early one.
    """
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    emitted = drive(session, [result_frame(OTHER)], monkeypatch)

    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.FAILED
    assert OTHER in (finished.error or "")


def test_the_mismatch_stops_the_stream_rather_than_reporting_it_and_continuing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A message after the bad handshake must never be attributed to this tree."""
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    client = _FakeClient([init_frame(OTHER), result_frame(OTHER)])
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    emitted = list(session.bridge.drain())

    # The bad init frame and nothing after it. Reporting the mismatch and reading on
    # would be the silent-divergence outcome this whole path exists to prevent.
    assert len(client.consumed) == 1
    # The turn-end arm emits AWAITING_INPUT for every non-error result it handles, so
    # its absence is independent evidence the second frame was never translated.
    assert not [i for i in emitted if getattr(i, "state", None) is AgentState.AWAITING_INPUT]


def test_an_init_frame_with_no_id_fails_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A handshake that declines to name an id leaves nothing to check against -- we
    passed no ``session_id``, so there is no fallback. Reported rather than assumed
    fine, which is the difference between "checked" and "could not check".
    """
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    emitted = drive(session, [init_frame(None)], monkeypatch)

    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.FAILED
    assert "no session id" in (finished.error or "")


def test_a_stream_that_never_names_an_id_fails_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    "The CLI never said" is not "the CLI agreed". A resumed row the operator will
    trust as continued work has to have been confirmed by something.
    """
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    emitted = drive(session, [], monkeypatch)

    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.FAILED
    assert "never reported a session id" in (finished.error or "")


def test_the_check_raises_rather_than_returning_a_verdict() -> None:
    """
    A distinct type, raised, and checked directly rather than through ``run()``.

    Going through ``run()`` proves the session ends but not *how*: its
    ``except Exception`` arm would render a ``KeyError`` from a typo in the same
    FAILED row with the same shape. Naming the type here is what stops a refactor
    turning the check into something that returns quietly and is ignored.
    """
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)

    with pytest.raises(SessionIdentityError):
        session._check_identity(init_frame(OTHER))

    # A message with no opinion about the id passes through untouched, and the
    # session is not confirmed by it either.
    session._check_identity(SystemMessage(subtype="compact_boundary", data={}))
    assert not session._identity_confirmed

    session._check_identity(result_frame(RESUMED))
    assert session._identity_confirmed


def test_a_matching_id_finishes_normally(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    session.teardown_requested = True  # the stream's end is the operator's close
    emitted = drive(session, [init_frame(RESUMED), result_frame(RESUMED)], monkeypatch)

    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.DONE
    assert session._identity_confirmed


def test_a_fresh_session_is_not_identity_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Deliberately asymmetric. Whether the CLI honours ``--session-id`` is a separate
    question with its own measurement; checking it here would add a new way for
    today's launches -- every launch that is not a resume -- to fail.
    """
    session = AgentSession(Bridge(), task="start something")
    session.teardown_requested = True  # the stream's end is the operator's close
    emitted = drive(session, [init_frame(OTHER), result_frame(OTHER)], monkeypatch)

    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.DONE


# -- tagging -------------------------------------------------------------------


def test_the_session_is_tagged_once_with_its_own_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Not at construction: ``tag_session`` appends without ``O_CREAT`` and raises until
    the CLI has made the file. A completed turn is the first moment it is certainly
    there, which is why the trigger is the result rather than the first message.
    """
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a: calls.append(a))
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient(
            [init_frame(RESUMED), result_frame(RESUMED), result_frame(RESUMED)]
        ),
    )
    session = AgentSession(Bridge(), task="carry on", cwd="/tmp/project", resume=RESUMED)
    asyncio.run(session.run())

    # Once, despite two turns, and under this session's own id.
    assert calls == [(RESUMED, "pptmstr", "/tmp/project")]
    assert session._tagged
    # Reaped before run() returned. A detached task outliving its loop is destroyed
    # with a warning and a half-written append.
    assert session._tag_task is None


def test_tagging_does_not_suspend_the_message_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The tag is a detached task, not an await in the loop.

    Not a stylistic preference. That loop is the only thing servicing the approval
    gate and every hook callback for the session, so an inline thread hop costs
    latency on the critical path of message handling and changes the loop's
    observable ordering -- ``tests/test_driver.py`` has cancellation cases that turn
    on nothing suspending there, and awaiting the tag inline breaks one of them.
    """
    order: list[str] = []

    class _Watching(_FakeClient):
        async def receive_messages(self) -> AsyncIterator[object]:
            async for message in super().receive_messages():
                order.append("message")
                yield message

    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a: order.append("tag"))
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _Watching([result_frame(RESUMED), result_frame(RESUMED)]),
    )
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    asyncio.run(session.run())

    # Both messages were handled before the background write got a turn. Awaited
    # inline, the tag would land between them.
    assert order == ["message", "message", "tag"]


def test_a_failing_tag_never_ends_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The tag buys a picker the ability to say which sessions it recognises. It is never
    a filter -- an untagged session is still listed and still resumable -- so nothing
    about it is worth ending a session over.
    """

    def always_fails(session_id: str, tag: str, directory: str | None) -> None:
        raise FileNotFoundError("never written")

    monkeypatch.setattr("pptmstr.driver.tag_session", always_fails)
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([init_frame(RESUMED), result_frame(RESUMED)]),
    )
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    session.teardown_requested = True  # the stream's end is the operator's close
    asyncio.run(session.run())
    emitted = list(session.bridge.drain())

    assert not session._tagged
    (finished,) = [i for i in emitted if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.DONE


def test_a_session_that_finishes_no_turn_is_untagged_and_leaves_no_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Accepted, and stated so the next reader does not read it as a defect. It also
    leaves nothing pending: a detached task outliving its loop is destroyed with a
    warning and a half-written append.
    """
    calls: list[object] = []
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a: calls.append(a))
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([init_frame(RESUMED)]),
    )
    session = AgentSession(Bridge(), task="carry on", resume=RESUMED)
    asyncio.run(session.run())

    assert calls == []
    assert session._tag_task is None


# -- the spec field ------------------------------------------------------------


def test_the_launch_spec_carries_resume_and_defaults_to_fresh() -> None:
    assert LaunchSpec(task="t", model="m").resume is None
    assert LaunchSpec(task="t", model="m", resume=RESUMED).resume == RESUMED


def test_relaunching_a_record_does_not_resume_it() -> None:
    """
    A relaunch and a fork both want a new conversation from the same premises, which
    is the opposite of continuing one. ``from_record`` must not start setting this.
    """
    from pptmstr.model import AgentRecord

    record = AgentRecord(
        node_id=(RESUMED, None),
        parent=None,
        depth=0,
        state=AgentState.DONE,
        topic="",
        task="the original task",
        model="claude-sonnet-5",
    )
    assert LaunchSpec.from_record(record).resume is None


@pytest.mark.parametrize("resume", [None, RESUMED])
def test_the_session_takes_the_field_the_spec_carries(resume: str | None) -> None:
    """
    The field and the argument are the same name on purpose: a launcher wiring
    ``resume=spec.resume`` is the only wiring that can be written.
    """
    session = AgentSession(Bridge(), task="t", resume=resume)
    assert session.resume == resume


# -- a resumed session is told when its gate or containment moved ---------------------


class _RecordingClient(_FakeClient):
    """A fake client that keeps every query it was handed, in order."""

    def __init__(self, messages: list[object]) -> None:
        super().__init__(messages)
        self.queries: list[object] = []

    async def query(self, prompt: object, session_id: str = "default") -> None:
        self.queries.append(prompt)


def _drive_recording(session: AgentSession, monkeypatch: pytest.MonkeyPatch) -> _RecordingClient:
    client = _RecordingClient([init_frame(RESUMED), result_frame(RESUMED)])
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    return client


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_nothing_is_said_when_nothing_moved_or_nothing_was_recorded(
    policy: Policy, contained: bool
) -> None:
    """
    No record is no change known, and an unchanged arrangement is no change: a
    notice in either case would tell a session its permissions moved when they
    did not, or when nobody knows.
    """
    assert mode_change_notice(None, policy, contained) is None
    assert mode_change_notice(LastRan(policy, contained), policy, contained) is None


@pytest.mark.parametrize("now_contained", [False, True])
@pytest.mark.parametrize("now", list(Policy))
@pytest.mark.parametrize("was_contained", [False, True])
@pytest.mark.parametrize("was", list(Policy))
def test_every_change_is_said_as_pptmstrs_and_states_the_whole_arrangement_now(
    was: Policy, was_contained: bool, now: Policy, now_contained: bool
) -> None:
    """
    Over every pair of arrangements that differ: the notice opens with the wake
    heading, so neither the model nor a later reader of the transcript takes it
    for the operator's words; names what moved and only that; and states both
    halves of what is in force now, whichever moved.
    """
    if (was, was_contained) == (now, now_contained):
        return
    text = mode_change_notice(LastRan(was, was_contained), now, now_contained)
    assert text is not None
    assert text.startswith(PPTMSTR_SAYS + "\n")
    first = text.splitlines()[1]
    assert ("containment" in first.split(" from the one")[0]) is (was_contained != now_contained)
    assert ("gate" in first.split(" from the one")[0]) is (was is not now)
    assert f"gate `{was.value}`" in first and f"gate `{now.value}`" in first
    sandboxed = "run inside a sandbox" in text and "do not run inside a sandbox" not in text
    assert sandboxed is now_contained
    assert ("`request_command`" in text) is now_contained
    rung = {
        Policy.STRICT: "waits for the operator to approve it",
        Policy.PERMISSIVE: "A `Bash` command that only reads runs without approval",
        Policy.AUTONOMOUS: "This session runs unattended",
    }
    for policy, words in rung.items():
        assert (words in text) is (policy is now), policy


def test_the_notice_is_the_first_thing_a_resumed_session_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Sent ahead of the operator's opening text, by ``notify``: its line is a
    notice and not the operator's prompt, and the prompt still follows it.
    """
    session = AgentSession(
        Bridge(),
        task="carry on",
        resume=RESUMED,
        policy=Policy.PERMISSIVE,
        last_ran=LastRan(Policy.STRICT, False),
    )
    client = _drive_recording(session, monkeypatch)

    assert len(client.queries) == 2
    notice, opening = client.queries
    assert isinstance(notice, str) and notice.startswith(PPTMSTR_SAYS + "\n")
    assert "different gate" in notice
    assert opening == "carry on"
    t = session.transcript
    kinds = [seg.kind for seg in t.segments() if notice.strip() in t.read(seg.start, seg.end)]
    assert kinds == [SegmentKind.NOTICE]


def test_the_notice_describes_the_gate_at_connect_and_not_at_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The rung can be moved between the launch and the connect. A session moved
    back to the arrangement its last run had is told nothing.
    """
    session = AgentSession(
        Bridge(),
        task="carry on",
        resume=RESUMED,
        policy=Policy.PERMISSIVE,
        last_ran=LastRan(Policy.STRICT, False),
    )
    session.set_policy(Policy.STRICT)
    client = _drive_recording(session, monkeypatch)

    assert client.queries == ["carry on"]


def test_a_session_resumed_under_the_same_arrangement_reads_only_its_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AgentSession(
        Bridge(), task="carry on", resume=RESUMED, last_ran=LastRan(Policy.STRICT, False)
    )
    assert _drive_recording(session, monkeypatch).queries == ["carry on"]


def test_the_launch_reads_the_last_run_from_the_sessions_own_file() -> None:
    """
    What the file says the last run was under, the live rung included
    (``fleetsync.gate_changed`` writes it through a run); nothing for a fresh
    launch, under ``--fake``, or where the file is absent or states no rung.
    """
    from types import SimpleNamespace

    from pptmstr import app, sessionfile

    def last_ran(resume: str | None, fake: bool = False) -> LastRan | None:
        state = SimpleNamespace(fake=fake)
        spec = LaunchSpec(task="t", model="m", resume=resume)
        return app._last_ran(asyncio.run(app._recorded(state, spec)))  # type: ignore[arg-type]

    assert last_ran(RESUMED) is None  # no file yet
    sessionfile.update(RESUMED, {"task": "t"})
    assert last_ran(RESUMED) is None  # no rung recorded
    sessionfile.update(RESUMED, {"policy": Policy.PERMISSIVE, "contained": True})
    assert last_ran(RESUMED) == LastRan(Policy.PERMISSIVE, True)
    assert last_ran(RESUMED, fake=True) is None
    assert last_ran(None) is None


class _TimedClient(_FakeClient):
    """
    A fake client that notes, with each query, how many messages the loop had
    pulled when it was asked: the order of the two queries against the turns.
    """

    def __init__(self, messages: list[object]) -> None:
        super().__init__(messages)
        self.asked: list[tuple[object, int]] = []

    async def query(self, prompt: object, session_id: str = "default") -> None:
        self.asked.append((prompt, len(self.consumed)))


def _drive_timed(
    session: AgentSession, messages: list[object], monkeypatch: pytest.MonkeyPatch
) -> _TimedClient:
    client = _TimedClient(messages)
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    return client


def _resumed_under_a_moved_gate() -> AgentSession:
    return AgentSession(
        Bridge(),
        task="carry on",
        resume=RESUMED,
        policy=Policy.PERMISSIVE,
        last_ran=LastRan(Policy.STRICT, False),
    )


def test_the_opening_waits_for_the_notices_turn_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    sb-4's measurement: two queries sent back to back reached the CLI's queue
    together and were recorded as ONE user entry opening with the notice
    (CLI 2.1.300), which reads the operator's opening as pptmstr's. So the
    opening is asked only once the notice's turn has a result: two turns, two
    entries, the notice's first.
    """
    session = _resumed_under_a_moved_gate()
    client = _drive_timed(
        session,
        [init_frame(RESUMED), result_frame(RESUMED), result_frame(RESUMED)],
        monkeypatch,
    )

    (notice, before), (opening, after) = client.asked
    assert isinstance(notice, str) and notice.startswith(PPTMSTR_SAYS + "\n")
    assert before == 0
    assert opening == "carry on"
    # Asked after the notice's result was pulled, and before the next one.
    assert after == 2
    t = session.transcript
    said = [t.read(seg.start, seg.end) for seg in t.segments()]
    assert said.index(next(s for s in said if PPTMSTR_SAYS in s)) < said.index(
        next(s for s in said if "> carry on" in s)
    )


def test_a_notice_whose_turn_never_ends_holds_the_opening_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The opening is never queued behind a notice still in flight: a stream that
    ends inside the notice's turn sends no opening at all.
    """
    session = _resumed_under_a_moved_gate()
    client = _drive_timed(session, [init_frame(RESUMED)], monkeypatch)
    assert [prompt for prompt, _ in client.asked][1:] == []


def test_without_a_notice_the_opening_goes_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AgentSession(
        Bridge(), task="carry on", resume=RESUMED, last_ran=LastRan(Policy.STRICT, False)
    )
    client = _drive_timed(session, [init_frame(RESUMED), result_frame(RESUMED)], monkeypatch)
    assert client.asked == [("carry on", 0)]
