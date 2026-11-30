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


# -- M11-M16: how often the operator is asked, and what that costs ----------------
#
# planning/2026-11-30-decisions-reach-the-operator.md, B.2. The hazards each test
# builds: a decision filed before ``sources`` existed (no record, never zero), a
# refused raise (counted from the transcript, never inferred from the board), a
# granted run (nobody was asked), and a wait split by presence.

H = 3600.0


def raised(
    n: int,
    at: float,
    *,
    sources: tuple[str, ...] | None = None,
    blocks: tuple[str, ...] = (),
) -> boardlog.Raised:
    """A decision record; ``sources`` None is one filed before the field."""
    return boardlog.Raised(
        at=at,
        decision_id=f"dq-{n:012x}",
        asker="lead",
        question="q",
        standing="operators",
        blocks=blocks,
        sources=() if sources is None else sources,
        sources_stated=sources is not None,
    )


def dq(n: int) -> str:
    return f"dq-{n:012x}"


def refused_result(at: float, uuid: str, rest: str, *, use: str = "toolu_1") -> dict[str, Any]:
    return {
        "type": "user",
        "uuid": uuid,
        "timestamp": _iso(at),
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": use,
                    "content": [{"type": "text", "text": f"{runmetrics.RAISE_REFUSED} {rest}"}],
                }
            ],
        },
    }


def _iso(at: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z")


def _decoded(*objs: dict[str, Any]) -> tuple[runmetrics.Entry, ...]:
    out: list[runmetrics.Entry] = []
    for obj in objs:
        got = decode_entry(obj)
        assert isinstance(got, tuple), got
        out.extend(got)
    return tuple(out)


def test_the_refusal_prefix_is_the_one_raise_decision_answers_with() -> None:
    import asyncio

    from pptmstr import bus

    # The first check refuses before the session or the bridge is touched.
    said = asyncio.run(bus.raise_decision(None, None, ("s", None), {}))  # type: ignore[arg-type]
    assert said.startswith(runmetrics.RAISE_REFUSED + " situation")


def test_a_run_given_nothing_asks_nothing_of_m11_to_m16() -> None:
    result = measure(RunRecords(sessions=(A,)), gap_s=G)
    for name in ("m11", "m12", "m13", "m14", "m15", "m16"):
        found = list(figures(getattr(result, name)))
        assert found, name
        assert [p for p, f in found if isinstance(f, Measured)] == [], name
    # Approvals stay without a record (R9 is not built), even with nothing given.
    assert isinstance(result.m11.approvals, NoRecord)
    assert isinstance(result.m11.approvals_per_hour, NoRecord)
    assert isinstance(result.m12.approvals, NoRecord)
    assert isinstance(result.m13.approvals, NoRecord)


def test_m11_counts_decisions_and_commands_per_hour_and_a_granted_run_asked_nobody() -> None:
    from pptmstr import grant

    template = grant.parse("gh pr view {number} --repo acme/api")
    assert isinstance(template, grant.Template)
    granted = Granted(grant=grant.Grant(template, "/usr/bin/gh"), values=(("number", "7"),))
    nobody = Command(
        id="cmd-9",
        asker=(A, None),
        asked=granted.text,
        reason="r",
        expects="e",
        asked_at=10.0,
        run=Run(granted.text, "", "/tmp", 60, started_at=11.0, approval=granted),
        end=End(outcome=Exited(0), at=12.0),
    )
    records = RunRecords(
        (A, B),
        boards=(Board(A, (raised(1, 0.0), raised(2, 100.0))), Board(B, (raised(3, H),))),
        commands=(SessionCommands(A, (command(1, A, "ls", 50.0), nobody)),),
        transcripts=(Transcript(A, (UserText(2 * H, "u", "go"),)),),
        window=(0.0, 2 * H),
    )
    m11 = measure(records, gap_s=G).m11
    assert isinstance(m11.decisions, Measured) and m11.decisions.value == 3
    assert "decision-raised" in m11.decisions.source
    assert isinstance(m11.commands, Measured) and m11.commands.value == 1
    assert "1 run(s) under a grant" in m11.commands.source
    assert isinstance(m11.decisions_per_hour, Measured)
    assert m11.decisions_per_hour.value.per_hour == 1.5
    assert isinstance(m11.commands_per_hour, Measured)
    assert m11.commands_per_hour.value.per_hour == 0.5
    assert isinstance(m11.per_session, Measured)
    assert [(r.session_id, r.decisions, r.commands) for r in m11.per_session.value] == [
        (A, 2, 1),
        (B, 1, None),
    ]
    # Acts: the command run at 51 and the prompt at 2 h -- two presences.
    assert isinstance(m11.per_presence, Measured)
    assert (m11.per_presence.value.numerator, m11.per_presence.value.denominator) == (4, 2)
    assert isinstance(m11.approvals, NoRecord) and "R9" in m11.approvals.what


def test_m12_splits_each_wait_into_present_and_away_and_censors_what_is_still_open() -> None:
    # The operator is present from 1000 to 1300 (three prompts within G).
    prompts = tuple(UserText(at, f"u{at}", "go") for at in (1000.0, 1150.0, 1300.0))
    board = Board(
        A,
        (
            raised(1, 0.0),
            boardlog.Answered(at=1200.0, decision_id=dq(1), answer="yes"),
            raised(2, 1100.0),
            boardlog.Retracted(at=1250.0, decision_id=dq(2)),
            raised(3, 1250.0),
        ),
    )
    cmds = SessionCommands(A, (command(1, A, "ls", 500.0, ran=False),))
    records = RunRecords(
        (A,),
        boards=(board,),
        commands=(cmds,),
        transcripts=(Transcript(A, prompts),),
        window=(0.0, 2000.0),
    )
    m12 = measure(records, gap_s=G).m12
    rows = {r.ref: r for r in m12.rows}
    first = rows[dq(1)]
    assert (first.how, first.waited_s, first.present_s, first.away_s) == (
        "answered",
        1200.0,
        200.0,
        1000.0,
    )
    assert not first.censored
    assert (rows[dq(2)].how, rows[dq(2)].present_s, rows[dq(2)].away_s) == ("withdrawn", 150.0, 0.0)
    # Open at the window's end: counted to the end, marked, never dropped.
    third = rows[dq(3)]
    assert (third.censored, third.waited_s, third.present_s) == (True, 750.0, 50.0)
    left = rows["cmd-1"]
    assert (left.kind, left.censored, left.waited_s, left.present_s) == (
        "command",
        True,
        1500.0,
        300.0,
    )
    assert isinstance(m12.decisions_censored, Measured) and m12.decisions_censored.value == 1
    assert isinstance(m12.decision_present_h, Measured)
    assert m12.decision_present_h.value == pytest.approx(400.0 / H)
    assert isinstance(m12.commands_censored, Measured) and m12.commands_censored.value == 1
    assert [(s.start, s.end) for s in m12.presences] == [(1000.0, 1300.0)]


def test_m12_without_operator_acts_has_no_present_or_away() -> None:
    board = Board(A, (raised(1, 0.0), boardlog.Dismissed(at=60.0, decision_id=dq(1))))
    records = RunRecords((A, B), boards=(board,), window=(0.0, 100.0))
    m12 = measure(records, gap_s=G).m12
    # The board log holds the dismissal, an act; with it alone the split is measured.
    assert isinstance(m12.decision_present_h, Measured)
    assert isinstance(m12.decision_median_min, Measured) and m12.decision_median_min.value == 1.0
    # No command directory given: the command waits are no input, not zero.
    assert isinstance(m12.commands, NoInput)


def test_m13_is_the_queue_the_operator_meets_on_arriving() -> None:
    board = Board(
        A,
        (
            raised(1, 0.0),
            raised(2, 10.0),
            boardlog.Answered(at=2000.0, decision_id=dq(1), answer="yes"),
            boardlog.Answered(at=2010.0, decision_id=dq(2), answer="no"),
        ),
    )
    cmds = SessionCommands(A, (command(1, A, "ls", 20.0, ran=False),))
    records = RunRecords(
        (A,),
        boards=(board,),
        commands=(cmds,),
        transcripts=(Transcript(A, (UserText(5.0, "u0", "go"),)),),
        window=(0.0, 3000.0),
    )
    m13 = measure(records, gap_s=G).m13
    assert [(r.at, r.decisions_open, r.commands_open) for r in m13.rows] == [
        (5.0, 1, 0),
        (2000.0, 2, 1),
    ]
    assert isinstance(m13.arrivals, Measured) and m13.arrivals.value == 2
    assert isinstance(m13.deepest, Measured) and m13.deepest.value == 3
    assert isinstance(m13.peak_open, Measured) and m13.peak_open.value == 3
    assert m13.peak_at == 20.0


def test_m14_lists_each_sign_the_text_did_not_stand_alone_and_the_readers_disagreements() -> None:
    # One decision per session, so no two are M5's same-session pair.
    C, D = "sess-c", "sess-d"
    boards = (
        Board(
            A,
            (
                raised(1, 0.0),
                boardlog.Answered(at=100.0, decision_id=dq(1), answer="Which branch do you mean?"),
            ),
        ),
        Board(B, (raised(2, 0.0), boardlog.Dismissed(at=100.0, decision_id=dq(2)))),
        Board(C, (raised(3, 0.0), boardlog.Answered(at=300.0, decision_id=dq(3), answer="yes"))),
        Board(D, (raised(4, 0.0), boardlog.Answered(at=50.0, decision_id=dq(4), answer="fine"))),
    )
    prompts = (
        # Names dq-3 while it is open: a sign the operator went looking.
        UserText(200.0, "p1", f"what is {dq(3)} about"),
        # Names dq-4 after its answer: not a sign.
        UserText(250.0, "p2", f"about {dq(4)}"),
    )
    reading = Reading("t", not_standalone=frozenset({dq(1), dq(4)}))
    m14 = measure(
        RunRecords(
            (A, B, C, D),
            boards=boards,
            transcripts=(Transcript(B, prompts), Transcript(A, ())),
            reading=reading,
        ),
        gap_s=G,
    ).m14
    assert isinstance(m14.answered_with_question, Measured)
    assert m14.answered_with_question.value == 1 and m14.question_ids == (dq(1),)
    assert "proxy" in m14.answered_with_question.source
    assert isinstance(m14.dismissed, Measured) and m14.dismissed_ids == (dq(2),)
    assert isinstance(m14.reversal_candidates, Measured) and m14.reversal_candidates.value == 0
    assert isinstance(m14.prompts_naming, Measured) and m14.prompts_naming.value == 1
    [named] = m14.prompt_rows
    assert (named.decision_id, named.session_id, named.uuid, named.names) == (dq(3), B, "p1", "id")
    assert m14.flagged == (dq(1), dq(2), dq(3))
    assert isinstance(m14.read, Measured) and m14.read.read and m14.read.value == 2
    assert m14.disagreements == (dq(2), dq(3), dq(4))


def test_m14_takes_m5s_pairs_as_reversal_candidates() -> None:
    board = Board(
        A,
        (
            raised(1, 0.0),
            boardlog.Answered(at=10.0, decision_id=dq(1), answer="go"),
            raised(2, 20.0),
            boardlog.Answered(at=30.0, decision_id=dq(2), answer="stop"),
        ),
    )
    m14 = measure(RunRecords((A,), boards=(board,)), gap_s=G).m14
    assert isinstance(m14.reversal_candidates, Measured) and m14.reversal_candidates.value == 2
    assert m14.reversal_ids == (dq(1), dq(2))
    # No reading table: the read figure is no input, not zero.
    assert isinstance(m14.read, NoInput) and m14.disagreements == ()


def test_m14_prompts_need_transcripts_and_a_prompt_naming_the_askers_session_counts() -> None:
    board = Board(A, (raised(1, 0.0), boardlog.Answered(at=100.0, decision_id=dq(1), answer="ok")))
    without = measure(RunRecords((A,), boards=(board,)), gap_s=G).m14
    assert isinstance(without.prompts_naming, NoInput)
    with_one = measure(
        RunRecords(
            (A,),
            boards=(board,),
            transcripts=(Transcript(A, (UserText(50.0, "p", f"is {A} ok"),)),),
        ),
        gap_s=G,
    ).m14
    assert [r.names for r in with_one.prompt_rows] == ["asker's session"]


def test_m15_counts_refused_raises_from_the_transcript_by_reason() -> None:
    entries = _decoded(
        refused_result(10.0, "r1", "situation is what this is about ... You gave none."),
        refused_result(20.0, "r2", "options[2] has no consequence. options is a list"),
        refused_result(30.0, "r3", "sources names c-000000000009, and nothing you can read"),
        refused_result(40.0, "r4", "sources names dq-000000000001, which is already in front"),
        refused_result(50.0, "r5", "A decision that cannot be undone cannot be ratified after"),
        refused_result(60.0, "r6", "question is 1100 characters and the limit is 1000."),
    )
    sub = Transcript(A, _decoded(refused_result(70.0, "r7", "options is required.")), agent="w")
    m15 = measure(RunRecords((A,), transcripts=(Transcript(A, entries), sub)), gap_s=G).m15
    assert isinstance(m15.refused, Measured) and m15.refused.value == 7
    assert "The decision was NOT raised." in m15.refused.source
    assert dict(m15.by_reason) == {
        "situation": 1,
        "options": 2,
        "sources: unknown id (R3)": 1,
        "sources: an open decision (R8)": 1,
        "standing taken, irreversible (R5)": 1,
        "question": 1,
    }
    assert [(r.agent, r.uuid) for r in m15.refusals][-1] == ("w", "r7")


def test_m15_never_infers_a_refusal_from_the_board() -> None:
    # A board with decisions and no transcript: refusals have no input, not zero.
    m15 = measure(RunRecords((A,), boards=(Board(A, (raised(1, 0.0),)),)), gap_s=G).m15
    assert isinstance(m15.refused, NoInput) and "transcript" in m15.refused.what


def test_m15_lists_a_raise_that_errored_outside_the_handler() -> None:
    use = {
        "type": "assistant",
        "uuid": "a1",
        "timestamp": _iso(5.0),
        "message": {
            "content": [
                {"type": "tool_use", "id": "toolu_9", "name": "mcp__pptmstr__raise_decision"},
                {"type": "tool_use", "id": "toolu_8", "name": "Bash"},
            ]
        },
    }

    def errored(uuid: str, tool_use_id: str, text: str) -> dict[str, Any]:
        return {
            "type": "user",
            "uuid": uuid,
            "timestamp": _iso(6.0),
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "is_error": True,
                        "content": text,
                    }
                ]
            },
        }

    entries = _decoded(
        use,
        errored("e1", "toolu_9", "Input validation error: 'situation' is a required property"),
        errored("e2", "toolu_8", "exit 1"),
    )
    m15 = measure(RunRecords((A,), transcripts=(Transcript(A, entries),)), gap_s=G).m15
    assert isinstance(m15.refused, Measured) and m15.refused.value == 0
    assert isinstance(m15.errored, Measured) and m15.errored.value == 1
    [row] = m15.errors
    assert row.uuid == "e1" and row.text.startswith("Input validation error")


def test_m15_sources_figures_are_no_record_for_decisions_filed_before_the_field() -> None:
    board = Board(A, (raised(1, 0.0), raised(2, 10.0)))
    m15 = measure(RunRecords((A,), boards=(board,)), gap_s=G).m15
    for figure in (m15.empty_sources_after_peer, m15.peer_only):
        assert isinstance(figure, NoRecord) and "sources" in figure.what


def test_m15_an_empty_sources_after_a_peer_message_and_a_peer_only_citation() -> None:
    message = peer(1, 0.0, B, A)
    board_b = Board(B, (message, boardlog.Delivered(at=100.0, concern_ids=(cid(1),))))
    board_a = Board(
        A,
        (
            raised(1, 50.0),  # filed before the field: not counted
            raised(2, 100.0 + H / 2, sources=()),  # handed c-1 half an hour before
            raised(3, 100.0 + 2 * H, sources=()),  # more than an hour after
            raised(4, 200.0, sources=(cid(1),)),  # cites only a peer message, blocks nothing
            raised(5, 300.0, sources=(cid(1),), blocks=("t-1",)),
            raised(6, 400.0, sources=(cid(1), "planning/x.md")),
        ),
    )
    m15 = measure(RunRecords((A, B), boards=(board_a, board_b)), gap_s=G).m15
    assert isinstance(m15.empty_sources_after_peer, Measured)
    assert m15.empty_sources_after_peer.value == 1
    assert m15.empty_sources_rows == ((dq(2), cid(1)),)
    assert "1 of 6 state no sources" in m15.empty_sources_after_peer.source
    assert isinstance(m15.peer_only, Measured) and m15.peer_only.value == 1
    assert m15.peer_only_ids == (dq(4),)


def test_m16_lists_work_that_named_an_open_decision_and_changed_after_its_answer() -> None:
    board = Board(
        A,
        (
            raised(1, 0.0),
            boardlog.Declared(
                at=10.0, task_id="t-1", title="x", declared_by="lead", detail=f"assumes {dq(1)}"
            ),
            boardlog.Declared(at=20.0, task_id="t-2", title="y", declared_by="lead"),
            boardlog.Posted(
                at=30.0,
                concern_id=cid(5),
                sender="lead",
                recipient="builder",
                subject="s",
                body=f"go ahead of {dq(1)}",
                task_id="t-2",
            ),
            boardlog.Declared(at=40.0, task_id="t-3", title=f"z {dq(1)}", declared_by="lead"),
            boardlog.Answered(at=100.0, decision_id=dq(1), answer="no"),
            boardlog.Amended(at=150.0, task_id="t-1", detail="redone"),
            boardlog.WithdrawnByDeclarer(at=160.0, task_id="t-2", by="lead", reason="moot"),
            # Named after the answer: not built ahead.
            boardlog.Declared(at=170.0, task_id="t-4", title=f"after {dq(1)}", declared_by="lead"),
        ),
    )
    m16 = measure(RunRecords((A,), boards=(board,)), gap_s=G).m16
    assert [(r.task_id, r.after) for r in m16.rows] == [
        ("t-1", ("task-amended",)),
        ("t-2", ("task-withdrawn",)),
        ("t-3", ()),
    ]
    assert isinstance(m16.candidates, Measured) and m16.candidates.value == 3
    assert isinstance(m16.changed_after, Measured) and m16.changed_after.value == 2
    assert "read" in m16.candidates.source


def test_a_tool_result_is_kept_only_when_it_is_a_refused_raise_or_an_error() -> None:
    ok = {
        "type": "user",
        "uuid": "u",
        "timestamp": _iso(1.0),
        "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "fine"}]},
    }
    assert decode_entry(ok) == ()
    [kept] = _decoded(refused_result(1.0, "u", "x" * 5000))
    assert isinstance(kept, runmetrics.ToolResult)
    assert kept.tool_use_id == "toolu_1" and len(kept.text) <= runmetrics.RESULT_KEPT_CHARS


def _script() -> Any:
    import importlib.util
    import sys
    from pathlib import Path

    name = "pptmstr_test_runmetrics_script"
    path = Path(__file__).resolve().parent.parent / "scripts" / "run_metrics.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_the_report_prints_m11_to_m16_each_with_its_record(tmp_path: Any) -> None:
    rm = _script()
    path = tmp_path / "reading.json"
    path.write_text(json.dumps({"not_standalone": [dq(1)]}))
    reading = rm.read_reading(str(path))
    assert reading.not_standalone == frozenset({dq(1)})
    board = Board(
        A,
        (raised(1, 0.0), boardlog.Answered(at=H, decision_id=dq(1), answer="which?")),
    )
    records = RunRecords((A,), boards=(board,), reading=reading, window=(0.0, 2 * H))
    metrics = measure(records, gap_s=G)
    gathered = rm.Gathered(records, (), (), ())
    from datetime import UTC

    text = rm.report(gathered, metrics, gap_s=G, tz=UTC, command="x")
    for section in ("## M11", "## M12", "## M13", "## M14", "## M15", "## M16"):
        assert section in text
    assert "decisions_per_hour: 1 in 2.00 h = 0.50/h  [" in text
    assert "approvals: no record --" in text
    # No transcript: a refused raise is no input, never zero.
    assert "refused: no input --" in text
    # Filed before sources existed: no record, never zero.
    assert "empty_sources_after_peer: no record --" in text
    assert "raised_at=1970-01-01T00:00:00+00:00" in text
