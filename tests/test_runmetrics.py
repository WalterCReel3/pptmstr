"""
``runmetrics``: M1-M10 over a run's decoded records, each figure with its source.

The property the core is held to is that no figure is returned without its
source and that a figure whose input is absent is ``NoInput``, never zero; the
first tests walk every figure of a result for it. The rest construct the case
each metric's record names as the hazard: a CLI-authored or pptmstr-authored
prompt, an ack that discharges a question, a question asked back before a quiet
message was read, a relay built on before its correction.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from typing import Any

import pytest

from pptmstr import boardlog, runmetrics
from pptmstr.channels import facts
from pptmstr.command import (
    NOTHING,
    Command,
    End,
    Exited,
    Granted,
    Refused,
    Run,
    Writes,
    WriteTarget,
)
from pptmstr.journal import codec
from pptmstr.runmetrics import (
    AUTHORED_PREFIX,
    Board,
    CompactBoundary,
    LinkConversation,
    Malformed,
    Measured,
    NoInput,
    NoRecord,
    PrExport,
    PullRequest,
    Reading,
    RunRecords,
    SessionCommands,
    ToolUse,
    Transcript,
    UserText,
    decode_entry,
    measure,
)
from pptmstr.waketext import PPTMSTR_SAYS, WAKE_HEADING

A, B = "sess-a", "sess-b"
LINK = "link-1"
G = 600.0


def cid(n: int) -> str:
    return f"c-{n:012x}"


def peer(
    n: int,
    at: float,
    sender: str,
    recipient: str,
    *,
    body: str = "",
    needs_answer: bool = False,
    re: str | None = None,
    quiet: bool = False,
    basis: str | None = None,
) -> boardlog.PeerPosted:
    return boardlog.PeerPosted(
        at=at,
        concern_id=cid(n),
        sender="lead",
        recipient="lead",
        subject=f"m{n}",
        body=body,
        channel="ch",
        link=LINK,
        basis=basis,
        sender_id=(sender,),
        recipient_id=(recipient,),
        needs_answer=needs_answer,
        re=re,
        quiet=quiet,
    )


def command(
    n: int,
    session: str,
    asked: str,
    at: float,
    *,
    ran: bool = True,
    refused: bool = False,
    writes: Writes | None = None,
) -> Command:
    run = Run(text=asked, shell="/bin/sh", cwd="/tmp", timeout_s=60, started_at=at + 1)
    if refused:
        return Command(
            id=f"cmd-{n}",
            asker=(session, None),
            asked=asked,
            reason="r",
            expects="e",
            asked_at=at,
            end=End(outcome=Refused("no"), at=at + 2),
            writes=writes,
        )
    return Command(
        id=f"cmd-{n}",
        asker=(session, None),
        asked=asked,
        reason="r",
        expects="e",
        asked_at=at,
        run=run if ran else None,
        end=End(outcome=Exited(0), at=at + 3) if ran else None,
        writes=writes,
    )


def said(
    n: int,
    at: float,
    sender: str,
    recipient: str,
    *,
    body: str = "",
    basis: str | None = None,
    supersedes: str | None = None,
) -> facts.MessagePosted:
    return facts.MessagePosted(
        at,
        LINK,
        cid(n),
        (sender,),
        (recipient,),
        f"m{n}",
        body,
        basis,
        None,
        False,
        None,
        False,
        supersedes=supersedes,
    )


def as_read(fact: facts.MessagePosted, *, without: tuple[str, ...] = ()) -> facts.Said:
    """
    ``fact`` written and read back, with the keys ``without`` taken out of the
    record first: a record a build before those keys wrote.
    """
    written = facts.encode(fact)
    assert isinstance(written, codec.Unrecognised)
    payload = json.loads(written.text)
    for key in without:
        del payload[key]
    read = facts.decode_message(dataclasses.replace(written, text=json.dumps(payload)))
    assert isinstance(read, facts.MessagePosted)
    return read


def figures(value: object, path: str = "") -> Iterator[tuple[str, object]]:
    """Every figure in a result, by its path, however deep."""
    if isinstance(value, (Measured, NoInput, NoRecord)):
        yield path, value
        return
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for f in dataclasses.fields(value):
            yield from figures(getattr(value, f.name), f"{path}.{f.name}")


# -- the property ----------------------------------------------------------------


def test_a_figure_cannot_be_built_without_its_source() -> None:
    for build in (
        lambda: Measured(0, ""),
        lambda: Measured(0, "   "),
        lambda: NoInput(""),
        lambda: NoRecord(" "),
    ):
        with pytest.raises(ValueError):
            build()


def test_a_run_given_nothing_has_no_zero_anywhere() -> None:
    result = measure(RunRecords(sessions=(A, B)), gap_s=G)
    found = list(figures(result))
    assert len(found) > 30, "the walk must reach the figures, or this test asserts nothing"
    measured = [p for p, f in found if isinstance(f, Measured)]
    assert measured == [], f"measured with no input: {measured}"


def test_records_given_and_empty_count_zero_with_a_source() -> None:
    records = RunRecords(
        sessions=(A,),
        boards=(Board(A, ()),),
        commands=(SessionCommands(A, ()),),
        transcripts=(Transcript(A, ()),),
        prs=PrExport((), "prs.json"),
    )
    result = measure(records, gap_s=G)
    assert result.m2.prompts == Measured(0, result.m2.prompts.source)  # type: ignore[union-attr]
    assert isinstance(result.m3.asked, Measured) and result.m3.asked.value == 0
    assert isinstance(result.m7.questions, Measured) and result.m7.questions.value == 0
    assert isinstance(result.m9.leads, Measured) and result.m9.leads.value == 0
    assert isinstance(result.m1.opened, Measured) and result.m1.opened.value == 0
    # Facts with no record stay so even when every input is given.
    assert isinstance(result.m2.approvals, NoRecord)
    # No command, so nothing a writes: field could have said: an honest zero.
    assert isinstance(result.m3.asker_writes, Measured) and result.m3.asker_writes.value == 0
    assert isinstance(result.m6.posted, NoRecord)
    assert isinstance(result.m10.restarts, NoRecord)
    # A reading-table column with no table is no input, not zero.
    assert isinstance(result.m3.reader_write, NoInput)
    assert isinstance(result.m7.substantive_read, NoInput)


def test_a_session_not_given_is_named_in_the_source() -> None:
    records = RunRecords(sessions=(A, B), transcripts=(Transcript(A, ()),))
    prompts = measure(records, gap_s=G).m2.prompts
    assert isinstance(prompts, Measured)
    assert B in prompts.source and "not given" in prompts.source


# -- M2: prompts, acts, presences -------------------------------------------------


def test_the_authored_prefix_is_how_every_wake_and_notice_starts() -> None:
    # Wakes open with WAKE_HEADING and notices with PPTMSTR_SAYS (test_driver pins
    # mode_change_notice to it); both must be what M2 discounts.
    assert AUTHORED_PREFIX == PPTMSTR_SAYS
    assert WAKE_HEADING.startswith(AUTHORED_PREFIX)


@pytest.mark.parametrize(
    "entry, why",
    [
        (UserText(1.0, "u", WAKE_HEADING + "\n- a concern"), "pptmstr-authored"),
        (UserText(1.0, "u", "<task-notification>x", origin="task-notification"), "origin"),
        (UserText(1.0, "u", "caveat", meta=True), "isMeta"),
        (UserText(1.0, "u", "summary", compact_summary=True), "isCompactSummary"),
    ],
)
def test_a_user_entry_nobody_typed_is_not_a_prompt(entry: UserText, why: str) -> None:
    m2 = measure(RunRecords((A,), transcripts=(Transcript(A, (entry,)),)), gap_s=G).m2
    assert isinstance(m2.prompts, Measured) and m2.prompts.value == 0
    assert [k for k, _ in m2.excluded][0].startswith(why)


def test_a_sub_agents_user_entries_are_not_the_operators() -> None:
    t = Transcript(A, (UserText(1.0, "u", "do the thing"),), agent="agent-1")
    m2 = measure(RunRecords((A,), transcripts=(t, Transcript(A, ()))), gap_s=G).m2
    assert isinstance(m2.prompts, Measured) and m2.prompts.value == 0


def test_acts_within_g_are_one_presence_and_the_gaps_are_printed() -> None:
    records = RunRecords(
        sessions=(A, B),
        transcripts=(
            Transcript(A, (UserText(0.0, "u1", "go"),)),
            Transcript(B, (UserText(2000.0, "u3", "and this"),)),
        ),
        boards=(
            Board(A, (boardlog.Answered(at=60.0, decision_id="dq-1", answer="yes"),)),
            Board(B, ()),
        ),
        commands=(
            SessionCommands(A, (command(1, A, "ls", 100.0, refused=True),)),
            SessionCommands(B, ()),
        ),
        prs=PrExport((PullRequest("r", 1, 0.0),), "prs.json"),
    )
    m2 = measure(records, gap_s=G).m2
    assert isinstance(m2.acts, Measured)
    assert [a.kind for a in m2.acts.value] == [
        "prompt",
        "decision answered",
        "command refused",
        "prompt",
    ]
    assert isinstance(m2.presences, Measured) and m2.presences.value == 2
    assert "G = 600" in m2.presences.source
    assert m2.gaps == (42.0, 60.0, 1898.0)
    assert isinstance(m2.per_pr, Measured) and m2.per_pr.value.value == 2.0


def test_a_granted_run_is_nobodys_act() -> None:
    from pptmstr import grant

    template = grant.parse("gh pr view {number} --repo acme/api")
    assert isinstance(template, grant.Template), template
    granted = Granted(grant=grant.Grant(template, "/usr/bin/gh"), values=(("number", "7"),))
    run = Run(
        text=granted.text, shell="", cwd="/tmp", timeout_s=60, started_at=1.0, approval=granted
    )
    cmd = Command(
        id="cmd-9",
        asker=(A, None),
        asked=granted.text,
        reason="r",
        expects="e",
        asked_at=0.0,
        run=run,
        end=End(outcome=Exited(0), at=2.0),
    )
    records = RunRecords((A,), commands=(SessionCommands(A, (cmd, command(1, A, "ls", 5.0))),))
    m2 = measure(records, gap_s=G).m2
    assert isinstance(m2.commands, Measured) and m2.commands.value == 1
    assert "1 granted run(s) not counted" in m2.commands.source


def test_a_run_command_is_one_act_and_a_command_left_asked_is_none() -> None:
    records = RunRecords(
        (A,),
        commands=(
            SessionCommands(A, (command(1, A, "ls", 0.0), command(2, A, "ls", 5.0, ran=False))),
        ),
    )
    m2 = measure(records, gap_s=G).m2
    assert isinstance(m2.commands, Measured) and m2.commands.value == 1


# -- the window -------------------------------------------------------------------

DAY = 86_400.0
T0 = 20_000 * DAY  # 2024-10-04, a plausible created_at


def test_the_window_runs_from_created_at_and_a_record_before_it_is_counted_not_included() -> None:
    board = Board(
        A,
        (
            # A record whose at is bogus (1970): before its session existed.
            codec.Unrecognised(at=1.0, kind="from-the-future", text="{}"),
            boardlog.Answered(at=T0 + 3600.0, decision_id="dq-1", answer="yes"),
        ),
    )
    transcript = Transcript(B, (UserText(T0 + DAY, "u", "go"),))
    records = RunRecords(
        (A, B),
        boards=(board,),
        transcripts=(transcript,),
        created={A: T0, B: T0 + 600.0},
        prs=PrExport((), "prs.json"),
    )
    result = measure(records, gap_s=G)
    assert (result.window.start, result.window.end) == (T0, T0 + DAY)
    assert result.window.outside == 1 and "1 record(s)" in result.window.source
    assert isinstance(result.m1.days, Measured) and result.m1.days.value == 2


def test_a_record_before_its_own_sessions_created_at_is_outside() -> None:
    # B's entry is after A was created but before B was: outside B's lifetime.
    transcript = Transcript(B, (UserText(T0 + 60.0, "u", "go"),))
    window = measure(
        RunRecords((A, B), transcripts=(transcript,), created={A: T0, B: T0 + 600.0}), gap_s=G
    ).window
    assert (window.start, window.end, window.outside) == (T0, T0, 1)


def test_without_created_at_the_window_is_the_records_and_says_so() -> None:
    board = Board(A, (boardlog.Answered(at=5.0, decision_id="dq-1", answer="yes"),))
    window = measure(RunRecords((A,), boards=(board,)), gap_s=G).window
    assert (window.start, window.end, window.outside) == (5.0, 5.0, 0)
    assert "no member's created_at" in window.source


# -- M3 ---------------------------------------------------------------------------


def test_commands_split_three_ways_and_disagreements_listed() -> None:
    cmds = (command(1, A, "ls", 0.0), command(2, A, "rm -rf build", 1.0))
    reading = Reading("table.md", command_writes={"cmd-1": True, "cmd-2": True})
    m3 = measure(
        RunRecords((A,), commands=(SessionCommands(A, cmds),), reading=reading), gap_s=G
    ).m3
    assert isinstance(m3.shellscan_read, Measured) and m3.shellscan_read.value == 1
    assert isinstance(m3.reader_write, Measured) and m3.reader_write.read
    assert m3.reader_write.value == 2
    assert [r.command_id for r in m3.disagreements] == ["cmd-1"]
    assert isinstance(m3.asker_writes, NoRecord)


def test_a_run_filed_before_writes_reports_the_reading_table_not_zero() -> None:
    cmds = (command(1, A, "ls", 0.0), command(2, A, "make install", 1.0))
    reading = Reading("table.md", command_writes={"cmd-1": False, "cmd-2": True})
    m3 = measure(
        RunRecords((A,), commands=(SessionCommands(A, cmds),), reading=reading), gap_s=G
    ).m3
    for figure in (m3.asker_writes, m3.asker_nothing):
        assert isinstance(figure, NoRecord) and "reading table" in figure.what
    assert isinstance(m3.asker_not_stated, Measured) and m3.asker_not_stated.value == 2
    assert isinstance(m3.reader_write, Measured) and m3.reader_write.value == 1
    # Not stated is not "nothing", so it disagrees with nobody.
    assert m3.asker_reader_disagreements == m3.said_nothing_read_write == ()
    assert m3.asker_shellscan_disagreements == ()


def test_a_writes_unreadable_in_its_file_is_not_counted_as_filed_before_the_field() -> None:
    bad = dataclasses.replace(
        command(1, A, "ls", 0.0), unreadable=(("writes", "request.json: 'writes' is 3"),)
    )
    cmds = (bad, command(2, A, "make", 1.0), command(3, A, "ls", 2.0, writes=NOTHING))
    m3 = measure(RunRecords((A,), commands=(SessionCommands(A, cmds),)), gap_s=G).m3
    assert isinstance(m3.asker_unreadable, Measured) and m3.asker_unreadable.value == 1
    assert isinstance(m3.asker_not_stated, Measured) and m3.asker_not_stated.value == 1
    assert [(r.asker_writes, r.asker_unreadable) for r in m3.rows] == [
        (None, True),
        (None, False),
        (False, False),
    ]


def test_the_askers_writes_is_a_third_column_and_its_disagreements_are_listed() -> None:
    staging = (WriteTarget("staging", "users table"),)
    cmds = (
        # The retrospective's readonly-check that wrote: the asker said nothing.
        command(1, A, "ls", 0.0, writes=NOTHING),
        command(2, A, "rm -rf build", 1.0, writes=staging),
        command(3, A, "make", 2.0),
        command(4, A, "gh pr view 1", 3.0, writes=NOTHING),
    )
    reading = Reading("table.md", command_writes={"cmd-1": True, "cmd-2": True, "cmd-3": True})
    m3 = measure(
        RunRecords((A,), commands=(SessionCommands(A, cmds),), reading=reading), gap_s=G
    ).m3
    assert isinstance(m3.asker_writes, Measured) and m3.asker_writes.value == 1
    assert isinstance(m3.asker_nothing, Measured) and m3.asker_nothing.value == 2
    assert "1 of 4 state no writes:" in m3.asker_nothing.source
    assert isinstance(m3.asker_not_stated, Measured) and m3.asker_not_stated.value == 1
    assert [r.asker_writes for r in m3.rows] == [False, True, None, False]
    assert [r.command_id for r in m3.asker_reader_disagreements] == ["cmd-1"]
    assert [r.command_id for r in m3.said_nothing_read_write] == ["cmd-1"]
    # shellscan refuses what it does not know, so a read it misses is listed too.
    assert [r.command_id for r in m3.asker_shellscan_disagreements] == ["cmd-4"]


# -- M4 ---------------------------------------------------------------------------


def test_a_relay_built_on_before_its_correction() -> None:
    relay = peer(1, 10.0, A, B, basis="relayed")
    correction = peer(2, 50.0, A, B, body=f"SUPERSEDES {cid(1)}: it was wrong")
    board_a = Board(
        A,
        (
            relay,
            correction,
            boardlog.Delivered(at=20.0, concern_ids=(cid(1),)),
            boardlog.Delivered(at=60.0, concern_ids=(cid(2),)),
        ),
    )
    board_b = Board(
        B,
        (
            boardlog.Declared(at=30.0, task_id="t-1", title="x", declared_by="lead"),
            boardlog.Declared(at=70.0, task_id="t-2", title="y", declared_by="lead"),
        ),
    )
    cmds = SessionCommands(B, (command(3, B, "make", 40.0),))
    m4 = measure(RunRecords((A, B), boards=(board_a, board_b), commands=(cmds,)), gap_s=G).m4
    assert isinstance(m4.relays, Measured) and m4.relays.value == 1
    assert isinstance(m4.corrected, Measured) and m4.corrected.value == 1
    [built] = m4.built_on
    assert (built.start, built.end, built.recipient) == (20.0, 60.0, B)
    assert [a.ref for a in built.acts] == ["t-1", "cmd-3"]
    assert isinstance(m4.built_on_count, Measured) and m4.built_on_count.value == 1


def test_a_message_only_naming_a_relay_is_a_candidate_not_a_correction() -> None:
    board = Board(
        A, (peer(1, 10.0, A, B, basis="relayed"), peer(2, 50.0, A, B, body=f"see {cid(1)}"))
    )
    m4 = measure(RunRecords((A,), boards=(board,)), gap_s=G).m4
    assert [(c.correction_id, c.keyword) for c in m4.candidates] == [(cid(2), False)]
    assert isinstance(m4.corrected, Measured) and m4.corrected.value == 0
    assert m4.built_on == ()


def test_a_run_before_basis_reports_relays_from_the_reading_table_not_zero() -> None:
    board = Board(A, (peer(1, 10.0, A, B), peer(2, 50.0, A, B, body=f"SUPERSEDES {cid(1)}")))
    reading = Reading("t", relays=frozenset({cid(1)}))
    m4 = measure(RunRecords((A,), boards=(board,), reading=reading), gap_s=G).m4
    assert isinstance(m4.relays, NoRecord) and "reading table" in m4.relays.what
    assert isinstance(m4.relays_read, Measured) and m4.relays_read.value == 1
    # A message that states no basis cannot disagree with the reader.
    assert m4.relay_disagreements == ()
    # Board mail has no supersedes key; the keyword still finds the correction.
    assert isinstance(m4.supersedes, NoRecord)
    assert isinstance(m4.corrected, Measured) and m4.corrected.value == 1


def test_a_supersedes_field_corrects_a_relay_without_the_keyword() -> None:
    link = LinkConversation(
        LINK,
        (
            said(1, 10.0, A, B, basis="relayed"),
            said(2, 15.0, A, B, basis="read"),
            said(3, 50.0, A, B, basis="run", body="it was the other branch", supersedes=cid(1)),
            facts.MessagesDelivered(20.0, LINK, (cid(1), cid(2))),
            facts.MessagesDelivered(60.0, LINK, (cid(3),)),
        ),
    )
    reading = Reading("t", relays=frozenset({cid(1), cid(2)}))
    m4 = measure(RunRecords((A, B), links=(link,), reading=reading), gap_s=G).m4
    assert isinstance(m4.relays, Measured) and m4.relays.value == 1
    assert isinstance(m4.supersedes, Measured) and m4.supersedes.value == 1
    # Every message carries the key, null or not, so none is left uncounted.
    assert "state no supersedes" not in m4.supersedes.source
    assert isinstance(m4.corrected, Measured) and m4.corrected.value == 0
    assert [(c.relay_id, c.correction_id, c.field) for c in m4.candidates] == [
        (cid(1), cid(3), True)
    ]
    [built] = m4.built_on
    assert (built.start, built.end, built.recipient) == (20.0, 60.0, B)
    # The reader calls c-2 a relay; its sender said read.
    assert m4.relay_disagreements == (cid(2),)


_BEFORE_MSG_1 = ("supersedes", "status", "as_of", "as_of_wall", "source")


def test_link_mail_written_before_supersedes_is_no_record_not_zero() -> None:
    link = LinkConversation(
        LINK,
        (
            as_read(said(1, 10.0, A, B, basis="relayed"), without=_BEFORE_MSG_1),
            as_read(said(2, 50.0, A, B, basis="run"), without=_BEFORE_MSG_1),
        ),
    )
    m = measure(RunRecords((A, B), links=(link,)), gap_s=G)
    assert isinstance(m.m4.supersedes, NoRecord) and "reading table" in m.m4.supersedes.what
    assert isinstance(m.m5.relayed, NoRecord)


def test_link_mail_stating_no_supersedes_is_an_honest_zero() -> None:
    link = LinkConversation(
        LINK,
        (
            as_read(said(1, 10.0, A, B, basis="relayed", body="dq-" + "c" * 12)),
            as_read(said(2, 50.0, A, B, basis="run")),
        ),
    )
    m = measure(RunRecords((A, B), links=(link,)), gap_s=G)
    assert isinstance(m.m4.supersedes, Measured) and m.m4.supersedes.value == 0
    assert "state no supersedes" not in m.m4.supersedes.source
    assert isinstance(m.m5.relayed, Measured) and m.m5.relayed.value == 0


def test_old_and_new_link_mail_count_only_the_records_carrying_the_key() -> None:
    link = LinkConversation(
        LINK,
        (
            as_read(said(1, 10.0, A, B, basis="relayed"), without=_BEFORE_MSG_1),
            as_read(said(2, 30.0, A, B, basis="relayed")),
            as_read(said(3, 50.0, A, B, basis="run", supersedes=cid(2))),
        ),
    )
    m4 = measure(RunRecords((A, B), links=(link,)), gap_s=G).m4
    assert isinstance(m4.supersedes, Measured) and m4.supersedes.value == 1
    assert "1 of 3 state no supersedes" in m4.supersedes.source


# -- M5 ---------------------------------------------------------------------------


def _decided(n: int, at: float, link: str | None) -> tuple[boardlog.Raised, boardlog.Answered]:
    return (
        boardlog.Raised(
            at=at - 1, decision_id=f"dq-{n}", asker="lead", question="q", standing="s", link=link
        ),
        boardlog.Answered(at=at, decision_id=f"dq-{n}", answer="yes"),
    )


def test_rulings_on_one_link_within_a_day_are_candidates() -> None:
    a = Board(A, (*_decided(1, 0.0, LINK), *_decided(3, 30 * 3600.0, LINK)))
    b = Board(B, _decided(2, 3600.0, LINK))
    reading = Reading("t", reversals=frozenset({("dq-1", "dq-2"), ("dq-1", "dq-3")}))
    m5 = measure(RunRecords((A, B), boards=(a, b), reading=reading), gap_s=G).m5
    assert [(p.earlier, p.later, p.why) for p in m5.candidates] == [("dq-1", "dq-2", "same link")]
    assert isinstance(m5.reversals_read, Measured) and m5.reversals_read.read
    assert m5.read_not_candidate == (("dq-1", "dq-3"),)


def test_a_relayed_ruling_superseded_within_a_day_is_a_candidate() -> None:
    dq = "dq-" + "a" * 12
    link = LinkConversation(
        LINK,
        (
            said(1, 0.0, A, B, basis="relayed", body=f"the operator ruled {dq}: go"),
            said(2, 3600.0, A, B, basis="relayed", body="stop", supersedes=cid(1)),
            said(3, 0.0, A, B, basis="relayed", body=f"{dq} again"),
            said(4, 26 * 3600.0, A, B, basis="run", supersedes=cid(3)),
            said(5, 0.0, A, B, basis="read", body=f"I read {dq}"),
            said(6, 60.0, A, B, basis="read", supersedes=cid(5)),
        ),
    )
    reading = Reading("t", reversals=frozenset({(cid(1), cid(2))}))
    m5 = measure(RunRecords((A, B), links=(link,), reading=reading), gap_s=G).m5
    assert [(p.earlier, p.later, p.hours) for p in m5.relayed_candidates] == [(cid(1), cid(2), 1.0)]
    assert isinstance(m5.relayed, Measured) and m5.relayed.value == 1
    assert m5.read_not_candidate == ()


def test_rulings_relayed_before_supersedes_existed_are_no_record() -> None:
    board = Board(A, (peer(1, 0.0, A, B, basis="relayed", body="dq-" + "b" * 12),))
    m5 = measure(RunRecords((A,), boards=(board,)), gap_s=G).m5
    assert isinstance(m5.relayed, NoRecord) and "reading table" in m5.relayed.what


# -- M7 ---------------------------------------------------------------------------


def test_an_ack_answers_for_pptmstr_and_not_substantively() -> None:
    q = peer(1, 0.0, A, B, needs_answer=True)
    ack = peer(2, 10.0, B, A, re=cid(1), quiet=True)
    aside = peer(3, 20.0, A, B)
    real = peer(4, 40.0, B, A, re=cid(1))
    board = Board(A, (q, aside))
    other = Board(B, (ack, real))
    reading = Reading("t", acks=frozenset())
    m7 = measure(RunRecords((A, B), boards=(board, other), reading=reading), gap_s=G).m7
    [row] = m7.rows
    assert row.answered is not None and row.answered.message_id == cid(2)
    assert row.answered.messages == 2
    assert row.substantive is not None and row.substantive.message_id == cid(4)
    assert (row.substantive.messages, row.substantive.latency_s) == (4, 40.0)
    # The reader marked nothing an ack, so the ack answers for the reader too,
    # and the quiet reply is a disagreement.
    assert row.substantive_read is not None and row.substantive_read.message_id == cid(2)
    assert m7.ack_disagreements == (cid(2),)
    assert isinstance(m7.substantive_messages, Measured)
    assert m7.substantive_messages.value.value == 4.0


def test_an_unanswered_question_is_counted_and_a_self_reply_answers_nothing() -> None:
    board = Board(A, (peer(1, 0.0, A, B, needs_answer=True), peer(2, 5.0, A, B, re=cid(1))))
    m7 = measure(RunRecords((A,), boards=(board,)), gap_s=G).m7
    assert isinstance(m7.questions, Measured) and m7.questions.value == 1
    assert isinstance(m7.answered, Measured) and m7.answered.value == 0
    assert isinstance(m7.answered_messages, Measured)
    assert m7.answered_messages.value.value is None


def test_link_messages_are_read_as_well_as_board_mail() -> None:
    link = LinkConversation(
        LINK,
        (
            facts.MessagePosted(
                10.0, LINK, cid(9), (A,), (B,), "s", "b", None, None, True, None, False
            ),
            facts.MessagePosted(
                20.0, LINK, cid(8), (B,), (A,), "s", "b", None, None, False, cid(9), False
            ),
        ),
    )
    m7 = measure(RunRecords((A,), links=(link,)), gap_s=G).m7
    assert isinstance(m7.answered, Measured) and m7.answered.value == 1
    assert "board logs not given" in m7.answered.source


# -- M8 ---------------------------------------------------------------------------


def test_a_question_back_before_the_quiet_message_was_read() -> None:
    quiet = peer(1, 0.0, A, B, quiet=True)
    early = peer(2, 10.0, B, A, needs_answer=True)
    late = peer(3, 100.0, B, A, needs_answer=True)
    a = Board(A, (quiet, boardlog.Delivered(at=50.0, concern_ids=(cid(1),))))
    m8 = measure(RunRecords((A, B), boards=(a, Board(B, (early, late)))), gap_s=G).m8
    assert [(c.ask_id, c.unread) for c in m8.candidates] == [(cid(2), True), (cid(3), False)]
    assert isinstance(m8.asked_while_unread, Measured) and m8.asked_while_unread.value == 1


# -- M9 and M10 -------------------------------------------------------------------


def test_compactions_per_day_and_the_resume_proxy() -> None:
    day = 86_400.0
    entries = (
        CompactBoundary(day + 0.0, "c1", trigger="auto", duration_ms=40_000),
        ToolUse(day + 30.0, "t1", "mcp__pptmstr__read_inbox"),
        ToolUse(day + 60.0, "t2", "Read"),
        ToolUse(day + 120.0, "t3", "Edit"),
        CompactBoundary(day + 500.0, "c2", trigger="manual"),
        ToolUse(day + 510.0, "t4", "mcp__pptmstr__why_blocked"),
    )
    sub = Transcript(A, (CompactBoundary(2 * day, "c3"),), agent="agent-1")
    result = measure(RunRecords((A,), transcripts=(Transcript(A, entries), sub)), gap_s=G)
    assert isinstance(result.m9.leads, Measured) and result.m9.leads.value == 2
    assert isinstance(result.m9.subagents, Measured) and result.m9.subagents.value == 1
    assert isinstance(result.m9.per_day, Measured)
    assert result.m9.per_day.value == (("1970-01-02", 2, 0), ("1970-01-03", 0, 1))
    first, second, third = result.m10.rows
    assert (first.reads, first.first_act, first.minutes) == (2, "Edit", 2.0)
    assert (second.reads, second.resumed_at) == (1, None)
    assert third.resumed_at is None
    assert isinstance(result.m10.unresumed, Measured) and result.m10.unresumed.value == 2
    assert isinstance(result.m10.median_minutes, Measured)
    assert "proxy" in result.m10.median_minutes.source


# -- M1 and M6 --------------------------------------------------------------------


def test_prs_per_day_and_to_merge() -> None:
    prs = PrExport(
        (PullRequest("r", 1, 0.0, merged_at=7200.0), PullRequest("r", 2, 86_400.0)), "prs.json"
    )
    result = measure(RunRecords((A,), prs=prs, window=(0.0, 86_401.0)), gap_s=G)
    assert isinstance(result.m1.per_day, Measured)
    assert result.m1.per_day.value == (("1970-01-01", 1), ("1970-01-02", 1))
    assert isinstance(result.m1.days, Measured) and result.m1.days.value == 2
    assert result.m6.to_merge == (("r", 1, 2.0),)
    assert isinstance(result.m6.median_hours_to_merge, Measured)


# -- decoding and what is not placed ------------------------------------------------


def test_decode_entry_reads_the_cli_shapes() -> None:
    boundary: dict[str, Any] = {
        "type": "system",
        "subtype": "compact_boundary",
        "uuid": "u1",
        "timestamp": "2026-10-20T21:06:08.477Z",
        "compactMetadata": {"trigger": "auto", "preTokens": 966964, "durationMs": 49139},
    }
    [b] = decode_entry(boundary)  # type: ignore[misc]
    assert isinstance(b, CompactBoundary)
    assert (b.trigger, b.pre_tokens, b.duration_ms) == ("auto", 966964, 49139)
    note = {
        "type": "user",
        "uuid": "u2",
        "timestamp": "2026-10-17T21:28:07.399Z",
        "origin": {"kind": "task-notification"},
        "message": {"role": "user", "content": "<task-notification>..."},
    }
    [n] = decode_entry(note)  # type: ignore[misc]
    assert isinstance(n, UserText) and n.origin == "task-notification"
    uses = decode_entry(
        {
            "type": "assistant",
            "uuid": "u3",
            "timestamp": "2026-10-17T21:28:07Z",
            "message": {
                "content": [
                    {"type": "text", "text": "x"},
                    {"type": "tool_use", "name": "Read"},
                    {"type": "tool_use", "name": "Edit"},
                ]
            },
        }
    )
    assert isinstance(uses, tuple) and [u.name for u in uses] == ["Read", "Edit"]  # type: ignore[union-attr]
    assert decode_entry({"type": "attachment"}) == ()
    assert isinstance(decode_entry({"type": "user", "uuid": "x"}), Malformed)


def test_records_no_metric_could_place_are_counted() -> None:
    odd = codec.Unrecognised(at=1.0, kind="from-the-future", text="{}")
    records = RunRecords(
        (A,),
        boards=(Board(A, (odd,)),),
        commands=(SessionCommands(A, (), unreadable=2),),
        transcripts=(Transcript(A, (), malformed=1),),
    )
    unplaced = dict(measure(records, gap_s=G).unplaced)
    assert unplaced == {
        f"board log {A}: unrecognised": 1,
        f"command directory {A}: unreadable": 2,
        f"CLI transcript {A}: malformed": 1,
    }


def test_a_negative_g_is_refused() -> None:
    with pytest.raises(ValueError):
        runmetrics.measure(RunRecords((A,)), gap_s=-1.0)
