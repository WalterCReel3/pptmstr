"""
A command asked, as DETAIL reads it (planning/2026-12-12-arm-b-ui.md, item 10).

DETAIL reads in the operator's order -- why, expects, writes, undo, the command,
where it runs, the scripts -- with the standing caveats folded into one line
before the question mark that has their whole sentences, and each script shown
to ``SCRIPT_LINES`` until it is asked for whole. NEEDS YOU's row is the queue's
and draws what it drew.

The must-not-breaks: no warning ``warnings`` says is lost on the way into the
one line (each is in it whole behind the mark, or still its own line), a review
that exists is drawn whole, and a script shown short says so.
"""

from __future__ import annotations

import pytest

from pptmstr import commandtext
from pptmstr.command import Review, ScriptHeld, ScriptShown, WriteTarget
from pptmstr.ui import command_view, typeset, widgets
from pptmstr.ui.command_view import Among, CommandViewState, Line, Tone, Where
from tests.test_command_view import ASKED, BASH, HIDING, Calls, command, show

FISH = Where(shell="/usr/bin/fish", cwd="/work/tree")
SCRIPT = "".join(f"echo line {n}\n" for n in range(1, 21))
SHOWN = ScriptShown("/work/tree/s.sh", SCRIPT, "ab" * 32)


@pytest.fixture(autouse=True)
def _untypeset() -> None:
    typeset.configure(typeset=False)


# -- the caveats -----------------------------------------------------------------


@pytest.mark.parametrize("text", [ASKED, "ls", HIDING, "./build.sh && git push", "echo a > b"])
@pytest.mark.parametrize("where", [BASH, FISH], ids=["bash", "fish"])
@pytest.mark.parametrize("reviewed", [False, True], ids=["unreviewed", "reviewed"])
@pytest.mark.parametrize("among", [None, Among(1, 1, others_waiting=2, new=True)])
@pytest.mark.parametrize("edited", [False, True])
def test_every_warning_is_folded_whole_or_kept_as_its_own_line(
    text: str, where: Where, reviewed: bool, among: Among | None, edited: bool
) -> None:
    reviews = (Review(("s-2", None), "reviewer", "looks read-only", 5.0),) if reviewed else ()
    cmd = command(reviews=reviews, asked="true" if edited else text)
    lines = command_view.warnings(cmd, text, where, "builder", among)

    said = command_view.caveats(cmd, text, where, "builder", among)

    for line in lines:
        kept = line == said.where or line in said.others
        folded = line.text in said.full
        assert kept != folded, line
    # Kept in the order ``warnings`` said them, in their own inks.
    assert list(said.others) == [line for line in lines if line in said.others]
    assert said.full[:2] == (command_view.RUNS_OUTSIDE, command_view.NOT_CHECKED)
    assert (command_view.NOT_REVIEWED in said.short) is not reviewed
    assert said.short.startswith(
        command_view.CAVEAT_OUTSIDE + command_view.CAVEAT_JOIN + command_view.CAVEAT_UNCHECKED
    )
    named = command_view.tree_named(text, where.roots)
    assert (command_view.CAVEAT_MAY_RUN.format(named=named) in said.short) is bool(named)


def test_a_hidden_character_is_its_own_line_in_the_alarm_ink() -> None:
    said = command_view.caveats(command(asked=HIDING), HIDING, BASH, "builder")
    hidden = command_view.hidden_sentence(HIDING)
    assert hidden and Line(hidden, Tone.ALARM) in said.others


# -- the order DETAIL reads in ------------------------------------------------------


def _detailed(monkeypatch: pytest.MonkeyPatch, cmd: object, **given: object):  # type: ignore[no-untyped-def]
    return show(
        monkeypatch,
        CommandViewState(),
        cmd,  # type: ignore[arg-type]
        Calls(),
        pane=typeset.Pane.DETAIL,
        **given,  # type: ignore[arg-type]
    )


LABELS = {
    command_view.WHY_LABEL,
    command_view.EXPECTS_LABEL,
    command_view.WRITES_LABEL,
    command_view.UNDO_LABEL,
    command_view.COMMAND_LABEL,
    command_view.WHERE_LABEL,
    command_view.script_label(0),
}


def _first(texts: list[str], needle: str) -> int:
    """Where ``needle`` is first drawn: a label as itself, anything else within a line."""
    if needle in LABELS:
        return texts.index(needle)
    return next(n for n, text in enumerate(texts) if needle in text)


def test_detail_reads_why_expects_writes_undo_then_the_command_where_and_the_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = command(
        writes=(WriteTarget("this machine", "/tmp/out.md"),),
        undo="rm /tmp/out.md",
        scripts=(SHOWN,),
    )
    screen = _detailed(monkeypatch, cmd)
    texts = [line.text for line in screen.said]
    said = command_view.caveats(cmd, ASKED, BASH, "builder")

    marks = [
        command_view.identity_line(cmd, "builder", None, 162.0).text,
        said.short,
        command_view.WHY_LABEL,
        "REASON-MARK",
        command_view.EXPECTS_LABEL,
        "EXPECTS-MARK",
        command_view.WRITES_LABEL,
        command_view.writes_heading(cmd, "builder").text,
        "this machine: /tmp/out.md",
        command_view.UNDO_LABEL,
        "rm /tmp/out.md",
        command_view.COMMAND_LABEL,
        ASKED,
        command_view.WHERE_LABEL,
        said.where.text,
        command_view.script_label(0),
        "script 1 of 1 it runs",
        "echo line 1\\n",
        command_view.RUN,
    ]
    at = [_first(texts, mark) for mark in marks]
    assert at == sorted(at), [marks[n] for n in range(len(at) - 1) if at[n] > at[n + 1]]
    # Folded: neither standing caveat is a line of its own, and both are whole
    # behind the one question mark there is.
    assert command_view.RUNS_OUTSIDE not in texts and command_view.NOT_CHECKED not in texts
    assert len(screen.explained) == 1
    assert screen.explained[0][: len(said.full)] == said.full
    # The queue's bordered body is not drawn; the command and the script are wells.
    assert "##body" not in screen.children
    assert screen.children == ["##command", "##script-path:0", "##script:0"]


def test_every_other_warning_is_its_own_line_in_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    cmd = command(asked=HIDING)
    among = Among(1, 1, others_waiting=2, new=True)
    screen = _detailed(monkeypatch, cmd, where=FISH, among=among)
    said = command_view.caveats(cmd, HIDING, FISH, "builder", among)
    texts = screen.own()
    assert len(said.others) >= 4
    for line in said.others:
        assert line.text in texts, line


def test_no_review_is_folded_and_a_review_that_exists_is_drawn_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unread = _detailed(monkeypatch, command())
    assert command_view.NOT_REVIEWED not in [line.text for line in unread.said]

    review = Review(("s-2", None), "auditor", "FINDING-MARK it reads only", 100.0)
    read = _detailed(monkeypatch, command(reviews=(review,)))
    texts = [line.text for line in read.said]
    assert command_view.REVIEWS_ADVISORY in texts
    assert command_view.review_heading(review, 162.0).text in texts
    assert any("FINDING-MARK it reads only" in text for text in texts)
    assert command_view.NOT_REVIEWED not in "\n".join(texts)


def test_the_queues_row_draws_what_it_drew(monkeypatch: pytest.MonkeyPatch) -> None:
    """NEEDS YOU names its pane; what it draws is the row with no pane named."""
    cmd = command(scripts=(SHOWN,), undo="rm x", writes=(WriteTarget("here", "x"),))
    queued = show(monkeypatch, CommandViewState(), cmd, Calls(), pane=typeset.Pane.INBOX)
    plain = show(monkeypatch, CommandViewState(), cmd, Calls())
    # Which recorded hand drew a text differs by pane today (a named pane's
    # asker texts are the author views', not ``board_pane.author``); what is drawn does not.
    assert [(line.text, line.how) for line in queued.said] == [
        (line.text, line.how) for line in plain.said
    ]
    assert queued.children == plain.children
    assert "##body" in queued.children
    assert command_view.RUNS_OUTSIDE in queued.own()


# -- the script, shown short -----------------------------------------------------------


def _script_rows(screen, first: str = "echo line 1\\n") -> list[str]:  # type: ignore[no-untyped-def]
    """The script's rows as the well drew them, from its ``first``, without their gutters."""
    texts = screen.by("block")
    start = texts.index(first)
    return [text for text in texts[start:] if not text.strip().isdigit()]


def test_a_script_is_shown_to_its_cap_and_says_how_much_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = command(scripts=(SHOWN,))
    lines = len(command_view.block_lines(SCRIPT))
    screen = _detailed(monkeypatch, cmd)

    rows = _script_rows(screen)
    assert len(rows) == command_view.SCRIPT_LINES
    assert rows[-1] == f"echo line {command_view.SCRIPT_LINES}\\n"
    assert command_view.more_lines(lines - command_view.SCRIPT_LINES) in screen.own()


def test_show_all_shows_the_script_whole_until_the_command_is_no_longer_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = command(scripts=(SHOWN,))
    state = CommandViewState()
    pressed: list[str] = []

    def link(label: str, **_: object) -> bool:
        pressed.append(label)
        return label.startswith(command_view.SHOW_ALL)

    monkeypatch.setattr(widgets, "link", link)
    show(monkeypatch, state, cmd, Calls(), pane=typeset.Pane.DETAIL)
    assert pressed and state.scripts_whole == {(cmd.id, 0)}

    monkeypatch.setattr(widgets, "link", lambda label, **_: False)
    whole = show(monkeypatch, state, cmd, Calls(), pane=typeset.Pane.DETAIL)
    rows = _script_rows(whole)
    assert len(rows) == len(command_view.block_lines(SCRIPT))
    assert not [text for text in whole.own() if text.endswith("more lines · ")]

    state.attend({}, None, 2)
    assert state.scripts_whole == set()


def _script(lines: int, path: str = "/work/tree/s.sh") -> ScriptShown:
    return ScriptShown(path, "".join(f"echo {n}\n" for n in range(lines)), "ef" * 32)


def test_a_script_is_cut_exactly_where_the_well_leaves_lines_out() -> None:
    cap = command_view.SCRIPT_LINES
    # ``block_lines`` counts the empty line after the last newline, as the well does.
    fits, over = _script(cap - 1), _script(cap)
    assert len(command_view.block_lines(fits.content)) == cap
    held = ScriptHeld("/work/tree/big.sh", "too large")
    cmd = command(scripts=(fits, over, held, over))
    assert command_view.scripts_cut(cmd, set()) == (1, 3)
    assert command_view.scripts_cut(cmd, {(cmd.id, 1)}) == (3,)
    assert command_view.scripts_cut(cmd, {(cmd.id, 1), (cmd.id, 3)}) == ()
    # Another command's "show all" lifts nothing here.
    assert command_view.scripts_cut(cmd, {("other", 1), ("other", 3)}) == (1, 3)


def test_the_reason_names_each_script_cut_counted_from_one() -> None:
    assert command_view.cut_line((0,)) == Line("show all of script 1 to run it", Tone.WARN)
    assert command_view.cut_line((1, 3)).text == "show all of scripts 2 and 4 to run it"
    assert command_view.cut_line((0, 1, 2)).text == "show all of scripts 1, 2 and 3 to run it"


def _footed(  # type: ignore[no-untyped-def]
    monkeypatch: pytest.MonkeyPatch,
    state: CommandViewState,
    cmd: object,
    calls: Calls,
    press: frozenset[str] = frozenset(),
):
    """
    One frame of DETAIL's: the body with its presses left out, then the presses
    at the foot (``draw_choices``), as ``detail`` draws them.
    """
    from tests.test_command_view import Screen

    screen = Screen(monkeypatch, press=press)
    state.open(cmd.id, at=0.0)  # type: ignore[attr-defined]
    state.attend({cmd.id: cmd}, cmd.id, 1)  # type: ignore[attr-defined, dict-item]
    for draw in (command_view.draw_row, command_view.draw_choices):
        given = (
            {"role": "builder", "now": 162.0, "choices": False}
            if draw is command_view.draw_row
            else {}
        )
        draw(
            state,
            cmd,  # type: ignore[arg-type]
            where=BASH,
            actions=calls.actions,
            pane=typeset.Pane.DETAIL,
            **given,  # type: ignore[arg-type]
        )
    return screen


RUN = frozenset({command_view.RUN})


@pytest.mark.parametrize("at", ["foot", "row"])
def test_run_is_held_while_a_script_is_shown_cut_and_show_all_lets_it_go(
    monkeypatch: pytest.MonkeyPatch, at: str
) -> None:
    """
    The house rule approve keeps for a body not all on screen: nothing runs on
    text the operator was not shown. At DETAIL's foot, and in a DETAIL row that
    draws its own presses.
    """
    cmd = command(scripts=(_script(3), SHOWN))
    state, calls = CommandViewState(), Calls()

    def frame(press: frozenset[str] = frozenset()):  # type: ignore[no-untyped-def]
        if at == "foot":
            return _footed(monkeypatch, state, cmd, calls, press)
        return show(monkeypatch, state, cmd, calls, pane=typeset.Pane.DETAIL, press=press)

    reason = command_view.cut_line((1,)).text
    assert reason == "show all of script 2 to run it"
    held = frame(RUN)
    assert reason in held.own()
    assert state.frozen_run(cmd.id) is None and state.pending is None and calls.nothing

    state.scripts_whole.add((cmd.id, 1))
    whole = frame()
    assert reason not in whole.own()
    frame(RUN)
    assert state.frozen_run(cmd.id) is not None


def test_a_short_script_holds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    cmd = command(scripts=(_script(3),))
    state = CommandViewState()
    screen = _footed(monkeypatch, state, cmd, Calls(), RUN)
    assert not [text for text in screen.own() if text.startswith("show all of")]
    assert state.frozen_run(cmd.id) is not None


@pytest.mark.parametrize("pane", [typeset.Pane.INBOX, None], ids=["needs-you", "unnamed"])
def test_needs_you_shows_a_script_whole_and_holds_nothing_for_it(
    monkeypatch: pytest.MonkeyPatch, pane: typeset.Pane | None
) -> None:
    cmd = command(scripts=(SHOWN,))
    state = CommandViewState()
    screen = show(monkeypatch, state, cmd, Calls(), pane=pane, press=RUN)
    assert not [text for text in screen.own() if text.startswith("show all of")]
    assert state.frozen_run(cmd.id) is not None


def test_a_short_script_is_whole_and_offers_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    short = ScriptShown("/work/tree/s.sh", "echo one\n", "cd" * 32)
    screen = _detailed(monkeypatch, command(scripts=(short,)))
    assert _script_rows(screen, "echo one\\n") == ["echo one\\n", ""]
    assert not [text for text in screen.own() if "more line" in text]


# -- the heading's preview -----------------------------------------------------------


def test_the_heading_previews_the_first_line_of_what_runs_and_only_for_an_open_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_command_view import Screen

    two = "make install\nsudo cp build/pptmstr /usr/local/bin"
    cmd = command(asked=two)
    state = CommandViewState()

    def screen() -> Screen:
        shown = Screen(monkeypatch)
        monkeypatch.setattr(command_view.imgui, "is_item_hovered", lambda: False)  # type: ignore[attr-defined]
        return shown

    closed = screen()
    command_view.draw_preview(state, cmd)
    assert closed.said == []

    state.open(cmd.id, at=0.0)
    opened = screen()
    command_view.draw_preview(state, cmd)
    texts = [line.text for line in opened.said]
    assert texts == [command_view.PREVIEW_LABEL, commandtext.visible(two).split("\n")[0]]

    state.edits[cmd.id] = "echo edited"
    edited = screen()
    command_view.draw_preview(state, cmd)
    assert [line.text for line in edited.said][-1] == "echo edited"


def test_the_previews_tooltip_numbers_the_lines_and_marks_what_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_command_view import Screen

    long = "echo " + "x" * 100
    cmd = command(asked=f"make install\n{long}")
    state = CommandViewState()
    state.open(cmd.id, at=0.0)
    hovered = Screen(monkeypatch)
    monkeypatch.setattr(command_view.imgui, "is_item_hovered", lambda: True)  # type: ignore[attr-defined]
    command_view.draw_preview(state, cmd)
    tip = [line.text.strip() for line in hovered.said][2:]
    gutters = tip[0::2]
    assert gutters[:2] == ["1", "2"] and command_view.CONTINUES in gutters[2:]
    assert "".join(tip[3::2]) == long
