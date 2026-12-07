"""
A lead's stop holds across a restart whatever happened to the stop journal, and a
stop the CLI did not confirm is told.

- While the stop journal could not be read whole, every sub-agent the resumed run
  did not start from an Agent call it admitted is refused, an earlier agent that
  never touched the board included, and so is a ``SendMessage`` to anything but the
  lead or an agent the run started (review fxR, finding 5).
- A journal that lost records reads short, not empty: ``stops.count`` beside it
  says how many it reached, and a run that found it short, or failed to append to
  it, says so in it before appending behind it (finding 5).
- A ``stop_task`` the CLI did not confirm reaches the lead as a notice and the
  operator as an error in the log, saying the agent's processes may still be
  running (finding 7).
- A request a stop withdrew does not keep the stopped agent's card (finding 8).
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

import pytest

from pptmstr import sessionfile
from pptmstr.bridge import Bridge
from pptmstr.command import Exited
from pptmstr.command import Withdrawn as CommandTakenBack
from pptmstr.driver import AgentSession, stop_unconfirmed_notice
from pptmstr.gate.policy import Policy
from pptmstr.intents import AgentFinished, CommandsRestored, DecisionRaised, DecisionWithdrawn
from pptmstr.journal import codec, files
from pptmstr.log import LOG, Level
from pptmstr.model import AgentState, Withdrawn
from pptmstr.store import Store
from tests.test_command_view import ended as ended_command
from tests.test_fleet_view import ROOT, decision, ended_pair, folded_of
from tests.test_stop_subagents import _call, _gate, _session, _start

READ: dict[str, Any] = {"file_path": "/tmp/x"}
_NO_CONTEXT: Any = None


def _resumed(
    session_id: str,
    tmp_path: Path,
    *,
    addresses: dict[str, str | None] | None = None,
) -> AgentSession:
    """
    ``session_id`` started again in a new process, as the launcher builds it: with
    the stop journal read off the loop, and with only the addresses the board log
    names. An agent that never touched the board is named by none.
    """
    return AgentSession(
        Bridge(),
        task="lead",
        policy=Policy.AUTONOMOUS,
        interactive=True,
        cwd=str(tmp_path),
        resume=session_id,
        stops=sessionfile.read_stops(session_id),
        restored_addresses=addresses or {},
    )


async def _admit(session: AgentSession, role: str, call: str) -> None:
    """
    The root's Agent call in ``role``, allowed by the gate: the start it will cause.
    """
    out: Any = await session._pre_tool_use(
        _call("Agent", {"subagent_type": role, "prompt": "p"}, None, call), None, _NO_CONTEXT
    )
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"


async def _message_refusal(session: AgentSession, to: str, sender: str | None) -> str:
    """
    Why the gate turned a ``SendMessage`` to ``to`` away; every rung here refuses one.
    """
    out: Any = await session._pre_tool_use(
        _call("SendMessage", {"to": to, "message": "carry on"}, sender), None, _NO_CONTEXT
    )
    decided = out["hookSpecificOutput"]
    assert decided["permissionDecision"] == "deny"
    return str(decided["permissionDecisionReason"])


def _errors_since(mark: int) -> list[str]:
    entries, _ = LOG.snapshot()
    return [e.text for e in entries[mark:] if e.level is Level.ERROR]


def _two_stops(tmp_path: Path) -> AgentSession:
    """
    A first run that stopped two agents, in that order: h-1 (helper) and then a-1
    (builder), neither of which ever touched the board. Its journal is
    ``0: h-1 stopped, 1: a-1 stopped``.
    """
    first = _session(tmp_path, Policy.AUTONOMOUS)

    async def started() -> None:
        await _start(first, "h-1", "helper")
        await _start(first, "a-1", "builder")

    asyncio.run(started())
    first.stop_subagents("helper", "the plan changed")
    first.stop_subagents("builder", "the base was wrong")
    assert sessionfile.read_stops(first.session_id).stopped == {
        "h-1": "the plan changed",
        "a-1": "the base was wrong",
    }
    return first


def _journal(session_id: str) -> Path:
    directory = sessionfile.stops_dir(session_id)
    assert directory is not None
    return directory


# -- finding 5: a damaged journal fails closed for every agent of an earlier run ----


def test_a_damaged_journal_keeps_an_earlier_agent_with_no_board_address_stopped(
    tmp_path: Path,
) -> None:
    """
    Record 0 goes missing, so the journal reads as nothing at all and a-1's stop,
    record 1, lies past the break. a-1 never touched the board, so the board log
    names no address for it, and the resumed session has never heard of it. The
    CLI wakes it under its id; it is refused every tool all the same.
    """
    first = _two_stops(tmp_path)
    (_journal(first.session_id) / files.name(0)).unlink()

    second = _resumed(first.session_id, tmp_path)
    assert second._stops_unread is not None and second._stopped == {}
    assert "a-1" not in second._earlier_ids

    async def woken() -> list[str]:
        await _start(second, "a-1", "builder")
        return [
            await _gate(second, "Read", READ, "a-1"),
            await _gate(second, "Bash", {"command": "ls"}, "a-1"),
        ]

    assert asyncio.run(woken()) == ["deny", "deny"]


def test_while_the_journal_is_damaged_an_agent_this_run_started_still_works(
    tmp_path: Path,
) -> None:
    """
    The run's own agents are not earlier ones: one the root's admitted Agent call
    started, and its own admitted child, act as on any run. Their starts are not
    taken for a stopped agent's either, so neither is ended in the store or in the
    CLI as it starts.
    """
    first = _two_stops(tmp_path)
    (_journal(first.session_id) / files.name(0)).unlink()
    second = _resumed(first.session_id, tmp_path)
    cli = _Cli(fails=False)
    second._client = cli  # type: ignore[assignment]

    async def scenario() -> list[str]:
        await _admit(second, "reviewer", "tu-r1")
        await _start(second, "r-1", "reviewer")
        out: Any = await second._pre_tool_use(
            _call("Agent", {"subagent_type": "helper", "prompt": "p"}, "r-1", "tu-c1"),
            None,
            _NO_CONTEXT,
        )
        assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
        await _start(second, "c-1", "helper")
        await asyncio.gather(*second._cli_stops)
        return [await _gate(second, "Read", READ, agent) for agent in ("r-1", "c-1")]

    assert asyncio.run(scenario()) == ["allow", "allow"]
    assert cli.stopped == []
    assert not [
        i
        for i in second.bridge.drain()
        if isinstance(i, AgentFinished) and i.state is AgentState.CANCELLED
    ]


def test_while_the_journal_is_damaged_a_message_goes_only_to_the_lead_or_this_runs_agents(
    tmp_path: Path,
) -> None:
    """
    A message wakes the agent it names, so one to an id the session cannot place --
    a-1's, whose stop was lost -- is refused for the journal, and so is one to the
    address an earlier run's board gave an agent. One to the lead, or to an agent
    this run started, by its id or its address, is not the stop's to refuse.
    SendMessage is a tool this build does not recognise, so the unattended rung
    refuses every one; what is asserted is whether the journal is the reason.
    """
    first = _two_stops(tmp_path)
    (_journal(first.session_id) / files.name(0)).unlink()
    second = _resumed(first.session_id, tmp_path, addresses={"reviewer": "e-1"})

    async def scenario() -> dict[str, str]:
        await _admit(second, "reviewer", "tu-r1")
        await _start(second, "r-1", "reviewer")
        return {
            to: await _message_refusal(second, to, None)
            for to in ("a-1", "e-1", "reviewer", "lead", "r-1", "reviewer-2")
        }

    said = asyncio.run(scenario())

    for to in ("a-1", "e-1", "reviewer"):
        assert "could not be read whole" in said[to], (to, said[to])
    for to in ("lead", "r-1", "reviewer-2"):
        assert "could not be read whole" not in said[to], (to, said[to])


def test_the_error_logged_for_a_damaged_journal_says_what_is_refused(
    tmp_path: Path,
) -> None:
    first = _two_stops(tmp_path)
    (_journal(first.session_id) / files.name(0)).unlink()
    mark = len(LOG.snapshot()[0])

    _resumed(first.session_id, tmp_path)

    said = [text for text in _errors_since(mark) if "could not be read whole" in text]
    assert len(said) == 1, said
    assert "every sub-agent it did not start from an Agent call it admitted" in said[0]
    assert "a SendMessage to anything but the lead or such an agent" in said[0]
    assert "earlier runs is treated as stopped" not in said[0]


# -- finding 5: a journal that lost records reads short, not empty -------------------


@pytest.mark.parametrize("lost", ["directory", "every record", "the last record"])
def test_a_stop_journal_that_lost_records_reads_as_damage(tmp_path: Path, lost: str) -> None:
    first = _two_stops(tmp_path)
    journal = _journal(first.session_id)
    match lost:
        case "directory":
            shutil.rmtree(journal)
        case "every record":
            for record in journal.iterdir():
                record.unlink()
        case "the last record":
            (journal / files.name(1)).unlink()

    table = sessionfile.read_stops(first.session_id)

    assert table.damage is not None and "says 2 records were written" in table.damage
    assert "a-1" not in table.stopped


def test_a_deleted_journal_keeps_its_stopped_agent_stopped_after_a_restart(
    tmp_path: Path,
) -> None:
    first = _two_stops(tmp_path)
    shutil.rmtree(_journal(first.session_id))
    second = _resumed(first.session_id, tmp_path)

    async def woken() -> str:
        await _start(second, "a-1", "builder")
        return await _gate(second, "Read", READ, "a-1")

    assert asyncio.run(woken()) == "deny"


def test_a_session_that_never_stopped_anyone_reads_whole(tmp_path: Path) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    asyncio.run(_start(session, "a-1", "builder"))

    assert sessionfile.read_stops(session.session_id) == sessionfile.StopTable({}, {})


@pytest.mark.parametrize("held", [b"", b"two\n", b"-1\n", b"9" * 64])
def test_a_count_beside_the_journal_that_cannot_be_read_is_damage(
    tmp_path: Path, held: bytes
) -> None:
    first = _two_stops(tmp_path)
    directory = sessionfile.session_dir(first.session_id)
    assert directory is not None
    (directory / "stops.count").write_bytes(held)

    assert sessionfile.read_stops(first.session_id).damage is not None


def test_a_journal_read_short_stays_short_after_the_next_run_appends_to_it(
    tmp_path: Path,
) -> None:
    """
    The run resumed from a deleted journal stops an agent of its own, and that
    append takes record 0 again. Without the run saying the journal was short, the
    next resume would read one whole record and a-1's stop would be gone for good.
    """
    first = _two_stops(tmp_path)
    shutil.rmtree(_journal(first.session_id))
    second = _resumed(first.session_id, tmp_path)

    async def own_agent() -> None:
        await _admit(second, "reviewer", "tu-r1")
        await _start(second, "r-1", "reviewer")

    asyncio.run(own_agent())
    second.stop_subagents("reviewer", "not needed")

    table = sessionfile.read_stops(first.session_id)
    assert table.stopped == {"r-1": "not needed"}
    assert table.damage is not None and "a stop may be missing" in table.damage

    third = _resumed(first.session_id, tmp_path)

    async def woken() -> list[str]:
        await _start(third, "a-1", "builder")
        await _start(third, "r-1", "reviewer")
        return [await _gate(third, "Read", READ, agent) for agent in ("a-1", "r-1")]

    assert asyncio.run(woken()) == ["deny", "deny"]


def test_a_stop_that_could_not_be_appended_leaves_the_journal_saying_it_is_short(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    asyncio.run(_start(session, "a-1", "builder"))
    real = files.append

    def refusing(directory: Path, record: Any) -> files.Written | files.Unwritten:
        if isinstance(record, sessionfile.AgentStopped):
            return files.Unwritten("OSError: [Errno 28] No space left on device")
        return real(directory, record)

    monkeypatch.setattr(files, "append", refusing)
    mark = len(LOG.snapshot()[0])

    session.stop_subagents("builder", "wrong")

    monkeypatch.setattr(files, "append", real)
    table = sessionfile.read_stops(session.session_id)
    assert table.damage is not None and "agent-stopped for a-1 was not recorded" in table.damage
    assert any(
        "the journal records that it is short" in text for text in _errors_since(mark)
    ), _errors_since(mark)


def test_a_count_that_could_not_be_raised_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    asyncio.run(_start(session, "a-1", "builder"))

    def refused(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(sessionfile, "replace", refused)
    mark = len(LOG.snapshot()[0])

    session.stop_subagents("builder", "wrong")

    assert any(
        "count of the stop journal's records was not raised" in text for text in _errors_since(mark)
    ), _errors_since(mark)


def test_a_recording_stopped_record_is_damage_even_with_every_record_there(
    tmp_path: Path,
) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    written = sessionfile.record_stop(
        session.session_id, codec.RecordingStopped(at=1.0, reason="lost before")
    )
    assert isinstance(written, sessionfile.StopWritten) and written.uncounted is None

    table = sessionfile.read_stops(session.session_id)

    assert table.damage == "record 0 says a stop may be missing before it: lost before"


# -- finding 7: a stop the CLI did not confirm is told -------------------------------


class _Cli:
    """
    The client's two calls a stop makes: the stop itself, and the lead's notice.
    """

    def __init__(self, fails: bool) -> None:
        self.fails = fails
        self.stopped: list[str] = []
        self.told: list[str] = []

    async def stop_task(self, task_id: str) -> None:
        self.stopped.append(task_id)
        if self.fails:
            raise Exception("Control request timeout: stop_task")

    async def query(self, text: str) -> None:
        self.told.append(text)


@pytest.mark.parametrize("fails", [True, False])
def test_a_stop_the_cli_did_not_confirm_is_told_to_the_lead_and_the_operator(
    tmp_path: Path, fails: bool
) -> None:
    session = _session(tmp_path, Policy.AUTONOMOUS)
    cli = _Cli(fails)
    session._client = cli  # type: ignore[assignment]
    mark = len(LOG.snapshot()[0])

    async def scenario() -> None:
        await _start(session, "a-1", "builder")
        session.stop_subagents("builder", "wrong")
        await asyncio.gather(*session._cli_stops)

    asyncio.run(scenario())

    assert cli.stopped == ["a-1"]
    logged = [text for text in _errors_since(mark) if "did not confirm" in text]
    if not fails:
        assert cli.told == [] and logged == []
        return
    assert len(cli.told) == 1, cli.told
    told = cli.told[0]
    assert "did not confirm that it stopped builder (a-1)" in told
    assert "Control request timeout: stop_task" in told
    assert "may still be running" in told
    assert logged == [told]


def test_the_unconfirmed_stop_notice_names_every_agent_it_is_about() -> None:
    notice = stop_unconfirmed_notice([("builder (a-1)", "no such task"), ("c-1", "timeout")])

    assert "stopped builder (a-1): no such task" in notice
    assert "stopped c-1: timeout" in notice
    assert "What each of them had running" in notice and "Their tool calls" in notice


# -- finding 8: a request a stop withdrew does not keep the stopped agent's card ----


def test_a_request_a_stop_withdrew_does_not_keep_the_stopped_agents_card() -> None:
    """
    The card rule (``fleet_view.fold``) counts a withdrawn decision and a withdrawn
    command as nothing waiting, whoever withdrew them: here the lead's stop of A.
    """
    a = ("sess-1", "agent-a")

    def asked(outcome: Any) -> Store:
        store = ended_pair()
        store.apply(DecisionRaised(a, decision("d-1", a)))
        store.apply(DecisionWithdrawn(ROOT, "d-1", at=6.0, stop_reason="the base was wrong"))
        held = store.snapshot().decisions["d-1"]
        assert held.outcome == Withdrawn(at=6.0, stop_reason="the base was wrong")
        command = ended_command(outcome, asker=a)
        store.apply(CommandsRestored(session_id=ROOT[0], commands=(command,)), now=10.0)
        assert store.snapshot().commands[command.id].unread is True
        return store

    assert a in folded_of(asked(CommandTakenBack(stop_reason="the base was wrong"))).folded
    assert a in folded_of(asked(Exited(0))).drawn, "the control: an unread result keeps it"
