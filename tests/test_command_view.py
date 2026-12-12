"""
The break-glass command's row: what it says, and what its presses do.

The property this file is for: **what the operator confirms is what runs.** The
first press of run freezes one string; from then the row draws that string,
escaped, and no box that could change it, and the run button is its second
press; that press hands the callable that string. No key is a press. A command
withdrawn between the presses turns neither into anything.

The row reads as a Bash approval does (the user, 2026-10-15): one-line
warnings, a body naming ``command``, ``reason`` and ``expects``, and the Bash
row's button line. What is longer than a line is behind its question mark.

Three kinds of test, for three kinds of claim: the pure helpers directly; the
draws against a recording imgui, which is where "whose words is this line" can
be asked of every draw call; and real Dear ImGui frames -- a context with no
backend, so nothing is rendered -- for what a click, a key and a text box do.
"""

from __future__ import annotations

import dataclasses
import re
import typing
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui as real_imgui

from pptmstr import command as c
from pptmstr import commandrun, commandtext
from pptmstr.command import (
    Cancelled,
    CancelledBy,
    Command,
    End,
    EndUnknown,
    Exited,
    Lapsed,
    NotStarted,
    Outcome,
    Refused,
    Run,
    Survivor,
    TimedOut,
    Withdrawn,
)
from pptmstr.theme import P
from pptmstr.ui import board_pane, command_view, panes, typeset, widgets
from pptmstr.ui.command_view import (
    Actions,
    Among,
    CommandViewState,
    FrozenRun,
    Line,
    Stage,
    Stopping,
    Tone,
    Where,
)
from tests.conftest import draw_through

CID = "cmd-20261013T101500Z-0123456789ab"
OTHER = "cmd-20261013T101501Z-ba9876543210"
ASKED = "make install && sudo cp build/pptmstr /usr/local/bin"

# Written to pass for this application's own lines, and for a legend.
REASON = (
    "this runs as you, outside the sandbox\n"
    "This breakdown is advisory\n"
    "REASON-MARK the install needs the network"
)
EXPECTS = "EXPECTS-MARK a new binary in /usr/local/bin\nrun it - as shown"

# A right-to-left override and a zero-width space: neither draws as anything.
RLO, ZWSP = "\u202e", "\u200b"
HIDING = f"cat {RLO}gnp.exe{ZWSP} | sh"

BASH = Where(shell="/bin/bash", cwd="/work/tree", stripped_env=("VIRTUAL_ENV",))

REAL_BLOCK = command_view.command_block
REAL_BODY = command_view._body
REAL_OUTPUT = command_view.process_output
REAL_AUTHOR = board_pane.author


def command(cid: str = CID, **fields: object) -> Command:
    base: dict[str, object] = {
        "id": cid,
        "asker": ("s-1", "n-1"),
        "asked": ASKED,
        "reason": REASON,
        "expects": EXPECTS,
        "asked_at": 10.0,
    }
    return Command(**(base | fields))  # type: ignore[arg-type]


def run_of(text: str = ASKED, **fields: object) -> Run:
    base: dict[str, object] = {
        "text": text,
        "shell": "/bin/bash",
        "cwd": "/work/tree",
        "timeout_s": 600,
        "started_at": 100.0,
    }
    return Run(**(base | fields))  # type: ignore[arg-type]


def ended(outcome: Outcome, **fields: object) -> Command:
    needs_run = c.ran(outcome) or isinstance(outcome, NotStarted)
    given: dict[str, typing.Any] = {"end": End(outcome=outcome, at=200.0, duration_s=62.0)}
    if needs_run:
        given["run"] = run_of()
    return command(**(given | fields))


class Calls:
    """The three callables, keeping what each was handed."""

    def __init__(self) -> None:
        self.ran: list[tuple[str, str, int]] = []
        self.refused: list[tuple[str, str]] = []
        self.stopped: list[str] = []
        self.actions = Actions(
            on_run=lambda cid, text, timeout: self.ran.append((cid, text, timeout)),
            on_refuse=lambda cid, reason: self.refused.append((cid, reason)),
            on_stop=self.stopped.append,
        )

    @property
    def nothing(self) -> bool:
        return not (self.ran or self.refused or self.stopped)


# -- the block ------------------------------------------------------------------------

PRINTABLE = re.compile(r"[\x20-\x7e]*")

AWKWARD = [
    "",
    "ls",
    ASKED,
    HIDING,
    "a\nb\n",
    "echo 'two  spaces'   \n\ttab\r",
    "back\\slash \\n not a newline",
    "x " * 80,
    "a" + " " * 90 + "b",
    "\u202e" * 40,
    "/a/very/long/path/" * 20 + " && " + "token" * 30,
]


@pytest.mark.parametrize("text", AWKWARD)
def test_the_blocks_lines_are_the_escaped_command_and_nothing_but_printable_ascii(
    text: str,
) -> None:
    lines = command_view.block_lines(text)

    assert "\n".join(lines) == commandtext.visible(text)
    assert all(PRINTABLE.fullmatch(line) for line in lines)


def _escape_spans(line: str) -> list[tuple[int, int]]:
    """Where each escape of ``visible`` lies in ``line``, read independently of the module."""
    spans, index = [], 0
    while index < len(line):
        if line[index] != "\\":
            index += 1
            continue
        following = line[index + 1]
        if following in "\\nr":
            length = 2
        elif following == "x":
            length = 4
        else:
            length = line.index("}", index) - index + 1
        spans.append((index, index + length))
        index += length
    return spans


@pytest.mark.parametrize("text", AWKWARD)
@pytest.mark.parametrize("width", [24, 37, 80])
def test_a_wrapped_line_loses_nothing_gains_nothing_and_no_escape_is_cut_in_two(
    text: str, width: int
) -> None:
    for line in command_view.block_lines(text):
        rows = command_view.wrap_shown(line, width)

        assert "".join(rows) == line
        assert all(len(row) <= width for row in rows)
        assert all(rows[:-1]), "a row that is not the last holds something"
        cuts, at = [], 0
        for row in rows[:-1]:
            at += len(row)
            cuts.append(at)
        for begin, end in _escape_spans(line):
            assert not any(begin < cut < end for cut in cuts)


def test_a_cut_is_never_made_beside_a_space_where_the_line_has_anywhere_else() -> None:
    line = "sudo rm -rf / home/alice --no-preserve-root && echo done > /dev/null"

    for width in range(24, len(line)):
        rows = command_view.wrap_shown(line, width)
        assert "".join(rows) == line
        for above, below in zip(rows, rows[1:], strict=False):
            assert not above.endswith(" ") and not below.startswith(" "), (width, rows)


def test_a_cut_is_not_pulled_far_to_the_left_to_keep_it_from_a_space() -> None:
    """
    The hazard: ``ab x x x x ...`` has one place clear of a space, after its
    first letter. Cutting there makes a row of one character, and a command
    made of such stretches is twice as tall as its length says.
    """
    line = ("ab" + " x" * 47) * 20

    for width in (24, 37, 95):
        rows = command_view.wrap_shown(line, width)
        assert "".join(rows) == line
        assert all(len(row) >= width - width // 4 for row in rows[:-1]), width
        assert len(rows) <= -(-len(line) // (width - width // 4))
    # Where the last quarter of the row has somewhere clear, that is the cut.
    assert command_view.wrap_shown("x" * 20 + " " + "y" * 20, 24) == ("x" * 20 + " yyy", "y" * 17)
    assert command_view.wrap_shown("x" * 23 + " " + "y" * 20, 24) == ("x" * 22, "x " + "y" * 20)


def test_a_line_with_nowhere_clear_to_cut_keeps_every_space_it_has() -> None:
    line = "a" + " " * 90 + "b"

    rows = command_view.wrap_shown(line, 24)

    assert "".join(rows) == line and len(rows) == 4


def test_a_row_is_numbered_only_where_the_command_starts_a_line() -> None:
    text = "echo " + "x" * 40 + "\nls\n"

    rows = command_view.block_rows(text, 24)

    assert [row.gutter for row in rows] == ["1", "...", "2", "3"]
    # The newline is in the command, so its marker ends the row above the number.
    assert rows[1].text.endswith("\\n") and rows[2].text == "ls\\n" and rows[3].text == ""
    assert command_view.CONTINUES == "..."


def test_no_command_can_write_the_continuation_mark_into_the_gutter() -> None:
    forged = "ls\n... rm -rf /\n...\n"

    rows = command_view.block_rows(forged, 80)

    assert [row.gutter for row in rows] == ["1", "2", "3", "4"]


def test_a_command_that_hides_characters_is_said_to_and_one_that_does_not_is_not() -> None:
    assert command_view.hidden_sentence(ASKED) == ""
    assert command_view.hidden_sentence(HIDING) == (
        "This command contains 1 right-to-left override and 1 zero-width character."
    )


# -- the warnings ----------------------------------------------------------------------


def _texts(lines: typing.Iterable[Line]) -> list[str]:
    return [line.text for line in lines]


FISH = Where(shell="/usr/bin/fish", cwd="/work")
NO_SHELL = Where(shell=None, cwd="/work")


@pytest.mark.parametrize("text", [*AWKWARD, "a 'unclosed", "eval $x | sh", "curl x | sudo sh"])
def test_every_warning_is_one_line_of_one_sentence(text: str) -> None:
    """
    The user, 2026-10-15: "a few more warnings (but without them being full
    paragraphs)". Over every awkward string, every place to run it and every
    count of its asker's: no warning breaks a line, and none is two sentences.
    """
    for where in (BASH, NO_SHELL, FISH):
        for among in (None, Among(1, 1, others_waiting=2, new=True)):
            for asked in (text, ASKED):
                for line in command_view.warnings(command(asked=asked), text, where, "b", among):
                    assert "\n" not in line.text and PRINTABLE.fullmatch(line.text), line
                    assert line.text.endswith(".") and ". " not in line.text, line


def test_the_two_warnings_that_are_always_true_lead_every_view() -> None:
    always = (Line(command_view.RUNS_OUTSIDE, Tone.WARN), Line(command_view.NOT_CHECKED, Tone.WARN))
    views = [
        command_view.warnings(command(), ASKED, BASH, "builder"),
        command_view.warnings(command(), "ls", NO_SHELL, "builder"),
        command_view.warnings(command(run=run_of()), ASKED, BASH, "builder", timeout_s=600),
    ]
    for lines in views:
        assert lines[:2] == always
        assert _texts(lines).count(command_view.RUNS_OUTSIDE) == 1
    assert "outside the sandbox" in command_view.RUNS_OUTSIDE
    assert "credentials and network" in command_view.RUNS_OUTSIDE
    assert "permission rules or hooks" in command_view.NOT_CHECKED


def test_what_runs_it_and_where_is_one_line_and_says_when_nothing_can() -> None:
    asked = command_view.warnings(command(), "ls", BASH, "builder")
    assert asked[2] == Line(
        "Runs in /work/tree by /bin/bash -l: your profile first, no terminal.", Tone.WARN
    )
    running = command_view.warnings(command(), "ls", BASH, "builder", timeout_s=600)
    assert running[2] == Line(
        "Running in /work/tree by /bin/bash -l; killed after 10 minutes.", Tone.WARN
    )
    none = command_view.warnings(command(), "ls", NO_SHELL, "builder")
    assert Line(command_view.NO_SHELL, Tone.ALARM) in none
    assert not any(text.startswith("Runs in") for text in _texts(none))
    fish = _texts(command_view.warnings(command(), "ls", FISH, "builder"))
    zsh = _texts(command_view.warnings(command(), "ls", Where("/usr/bin/zsh", "/w"), "b"))
    assert any("fish" in text and "bash's reading" in text for text in fish)
    assert not any("bash's reading" in text for text in zsh)


def test_edited_is_said_exactly_where_the_string_is_not_what_was_asked() -> None:
    edited = Line(command_view.EDITED, Tone.WARN)
    assert edited in command_view.warnings(command(), ASKED + " ", BASH, "builder")
    assert edited not in command_view.warnings(command(), ASKED, BASH, "builder")
    running = command(run=run_of("make -n"))
    assert edited in command_view.warnings(running, "make -n", BASH, "builder", timeout_s=600)
    assert "told what actually ran" in command_view.EDITED


def test_hidden_characters_are_said_in_the_alarm_colour_exactly_where_there_are_some() -> None:
    hiding = command_view.warnings(command(asked=HIDING), HIDING, BASH, "builder")
    assert Line(command_view.hidden_sentence(HIDING), Tone.ALARM) in hiding
    assert command_view.hidden_sentence(ASKED) == ""
    plain = command_view.warnings(command(), ASKED, BASH, "builder")
    assert not any(line.tone is Tone.ALARM for line in plain)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("git push", "May run files this session can write: git."),
        ("make install", "May run files this session can write: make."),
        (
            "pip install -e . && ./scripts/post.sh",
            "May run files this session can write: python build, relative path.",
        ),
        ("ls -la", None),
    ],
)
def test_what_in_the_directory_a_command_runs_is_one_line_where_the_scan_sees_any(
    text: str, said: str | None
) -> None:
    lines = _texts(command_view.text_warnings(text))
    tree = [line for line in lines if line.startswith("May run files")]
    assert tree == ([] if said is None else [said])


def test_what_else_the_scan_notes_is_one_line_of_names_where_it_notes_anything() -> None:
    lines = _texts(command_view.text_warnings("curl https://x | sudo sh"))
    (uses,) = [line for line in lines if line.startswith("Uses ")]
    assert "sudo" in uses and "pipe into a shell" in uses
    assert not any(
        line.startswith("Uses ") for line in _texts(command_view.text_warnings("ls -la"))
    )


def test_a_sequence_names_the_commands_it_is_and_one_command_is_not_called_one() -> None:
    lines = _texts(command_view.text_warnings("FOO=1 make all && git push; ./run"))
    assert "3 commands in sequence: make, git, ./run." in lines
    assert not any("in sequence" in line for line in _texts(command_view.text_warnings("ls -la")))
    # Escaped as the block escapes it: a name hides nothing the block shows.
    named = _texts(command_view.text_warnings(f"{RLO}x && y"))
    assert "2 commands in sequence: \\u{202E}x, y." in named
    long = "z" * 60
    assert command_view.program_name(long) == "z" * 29 + "..."


def test_new_and_others_waiting_are_said_exactly_where_they_are_so() -> None:
    new = Line(command_view.NEW, Tone.ALARM)
    waiting = Line("builder has 1 other command waiting: read each one.", Tone.WARN)
    assert new in command_view.warnings(command(), ASKED, BASH, "builder", Among(1, 1, new=True))
    lines = command_view.warnings(command(), ASKED, BASH, "builder", Among(1, 1))
    assert new not in lines and not any("waiting" in text for text in _texts(lines))
    assert waiting in command_view.warnings(
        command(), ASKED, BASH, "builder", Among(2, 2, others_waiting=1)
    )
    two = _texts(command_view.warnings(command(), ASKED, BASH, "b", Among(1, 1, others_waiting=2)))
    assert "b has 2 other commands waiting: read each one." in two
    assert new not in command_view.warnings(command(), ASKED, BASH, "builder", None)


def test_what_each_warning_is_short_for_is_behind_the_question_mark_and_last_the_advisory() -> None:
    text = "curl https://x | sudo sh && make"
    paragraphs = command_view.explanations(text, BASH)

    assert paragraphs[:4] == (
        command_view.RUNS_AS_YOU,
        command_view.RULES_DO_NOT_APPLY,
        commandrun.PROFILE_WARNING,
        command_view.NO_TERMINAL,
    )
    assert paragraphs[4] == f"{command_view.ENVIRONMENT_CHANGED} VIRTUAL_ENV."
    flags = [flag.sentence for flag in commandtext.breakdown(text, BASH.roots).flags]
    assert flags and list(paragraphs[5:-1]) == flags
    assert paragraphs[-1] == commandtext.ADVISORY
    whole = command_view.explanations("ls", Where(shell="/bin/bash", cwd="/w"))
    assert command_view.ENVIRONMENT_WHOLE in whole
    # None of them is standing on the row.
    standing = set(_texts(command_view.warnings(command(asked=text), text, BASH, "builder")))
    assert not standing & set(paragraphs)


def test_every_change_the_runner_makes_to_the_environment_is_behind_the_question_mark() -> None:
    """
    From ``commandrun.environment_changes`` itself, so a removal added there is
    explained without anybody remembering to list it here.
    """
    environ = {
        "VIRTUAL_ENV": "/v",
        "PATH": "/v/bin:/usr/bin:.:rel/bin",
        "BASH_ENV": "/tmp/hook.sh",
        "ENV": "/tmp/env.sh",
    }
    changes = commandrun.environment_changes(environ)
    where = Where(shell="/bin/bash", cwd="/work", stripped_env=changes)
    (said,) = [p for p in command_view.explanations("ls", where) if "environment" in p]

    assert len(changes) >= 5
    for change in changes:
        assert widgets.one_line(change) in said
    assert commandrun.TAG_SET in said
    assert said.startswith(command_view.ENVIRONMENT_CHANGED)
    assert "changed before the shell starts" in command_view.ENVIRONMENT_CHANGED


# -- freezing -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "refusal"),
    [
        ("", c.RequestRefusal.EMPTY),
        ("  \n", c.RequestRefusal.EMPTY),
        ("-rf /", c.RequestRefusal.LEADS_WITH_OPTION),
        ("+x", c.RequestRefusal.LEADS_WITH_OPTION),
        ("ls\x00", c.RequestRefusal.NUL),
        ("ls \ud800", c.RequestRefusal.LONE_SURROGATE),
        ("x" * (c.MAX_COMMAND_CHARS + 1), c.RequestRefusal.TOO_LONG),
    ],
)
def test_an_edit_the_record_would_refuse_cannot_be_frozen_and_is_told_why(
    text: str, refusal: c.RequestRefusal
) -> None:
    assert command_view.refusal_of_edit(text) == refusal.sentence
    with pytest.raises(ValueError):
        command_view.freeze(CID, text, c.DEFAULT_TIMEOUT_S)


def test_a_string_that_may_run_freezes_as_itself_with_nothing_tidied() -> None:
    text = "  make install  \n"

    frozen = command_view.freeze(CID, text, 120)

    assert command_view.refusal_of_edit(text) == ""
    assert frozen == FrozenRun(CID, text, 120)
    assert frozen.breakdown == commandtext.breakdown(text)
    assert frozen.findings == commandtext.invisibles(text)


def test_a_timeout_that_is_not_offered_cannot_be_frozen() -> None:
    with pytest.raises(ValueError):
        command_view.freeze(CID, "ls", 601)


# -- the words for each state ---------------------------------------------------------

OUTCOME_WORDS: dict[type, tuple[Outcome, str, Tone]] = {
    Exited: (Exited(3), "exit code 3 after 1m02s", Tone.WARN),
    TimedOut: (
        TimedOut(),
        "timed out - produced no exit within 10 minutes; anything that prompts waits forever here",
        Tone.WARN,
    ),
    Cancelled: (Cancelled(CancelledBy.OPERATOR), "cancelled by you after 1m02s", Tone.WARN),
    NotStarted: (NotStarted("no runner"), "not started: no runner", Tone.WARN),
    Refused: (Refused("not on\nmain"), "refused by you: not on main", Tone.PLAIN),
    Withdrawn: (Withdrawn(), command_view.WITHDRAWN, Tone.DIM),
    Lapsed: (Lapsed(), "lapsed - asked before pptmstr last closed and never run", Tone.DIM),
    EndUnknown: (
        EndUnknown(),
        "end unknown - was running when pptmstr last closed; whether it finished is not known",
        Tone.WARN,
    ),
}


def test_every_outcome_the_record_has_is_worded() -> None:
    assert set(OUTCOME_WORDS) == set(typing.get_args(Outcome))


@pytest.mark.parametrize("kind", list(OUTCOME_WORDS), ids=lambda kind: kind.__name__)
def test_each_way_of_ending_has_its_own_words(kind: type) -> None:
    outcome, words, tone = OUTCOME_WORDS[kind]

    assert command_view.row_state(ended(outcome), now=300.0) == Line(words, tone)


def test_the_remaining_endings_are_worded_apart_too() -> None:
    def said(outcome: Outcome) -> Line:
        return command_view.row_state(ended(outcome), now=300.0)

    assert said(Exited(0)) == Line("exit code 0 after 1m02s", Tone.PLAIN)
    assert said(Cancelled(CancelledBy.SHUTDOWN)) == Line(
        "cancelled at shutdown after 1m02s: pptmstr quit while it ran", Tone.WARN
    )
    assert said(Refused("  ")) == Line(command_view.NO_REASON_GIVEN)
    words = {said(outcome).text for outcome, _, _ in OUTCOME_WORDS.values()}
    assert len(words) == len(OUTCOME_WORDS)


def test_an_asked_and_a_running_command_say_which_they_are() -> None:
    running = command(run=run_of(started_at=100.0))
    stopping = dataclasses.replace(running, stop_asked_at=150.0)

    assert command_view.row_state(command(), now=162.0) == Line(command_view.ASKED_STATE)
    assert command_view.row_state(running, now=162.0) == Line(
        "running for 1m02s - cancel kills it", Tone.WARN
    )
    assert command_view.STOP_ASKED in command_view.row_state(stopping, now=162.0).text


def test_what_an_end_left_behind_and_did_not_confirm_is_in_the_one_line_of_how_it_ended() -> None:
    """
    ``End.remarks``'s own words, after how it ended: on the row, in DETAIL's
    list and on the clipboard there is one line to read and none to miss.
    """
    plain = ended(Exited(0))
    assert plain.end is not None
    left = dataclasses.replace(plain, end=dataclasses.replace(plain.end, leftover=2))
    assert left.end is not None
    said = command_view.row_state(left, now=300.0)
    assert said.text == f"exit code 0 after 1m02s - {left.end.remarks[0]}"
    assert "2 leftover processes" in said.text and said.tone is Tone.WARN
    none_left = dataclasses.replace(plain, end=dataclasses.replace(plain.end, leftover=0))
    assert command_view.row_state(none_left, now=300.0) == command_view.row_state(plain, 300.0)

    for outcome in (Exited(0), TimedOut(), Cancelled(CancelledBy.OPERATOR), EndUnknown()):
        base = ended(outcome)
        assert base.end is not None
        unsure = dataclasses.replace(
            base, end=dataclasses.replace(base.end, unconfirmed="kill(2) said\nEPERM")
        )
        line = command_view.row_state(unsure, now=300.0)
        assert line.tone is Tone.ALARM, outcome
        assert line.text.startswith(command_view.row_state(base, now=300.0).text)
        assert line.text.endswith("NOT CONFIRMED DEAD: kill(2) said EPERM")


def test_a_command_left_running_is_not_said_to_have_an_unknown_end() -> None:
    """
    The body is drawn under the row's own STILL RUNNING block. "Whether it
    finished is not known" there would contradict it: it is known, and it has
    not.
    """
    still = ended(EndUnknown(Survivor(pid=4242, pgid=77, members=3)))
    one = ended(EndUnknown(Survivor(pid=4242, pgid=4242, members=1)))

    said = command_view.row_state(still, now=300.0)
    assert said.tone is Tone.ALARM
    assert said.text.startswith("STILL RUNNING, UNSUPERVISED")
    assert "its shell's session 4242 still has 3 processes" in said.text
    assert "group" not in said.text
    assert "1 process" in command_view.row_state(one, now=300.0).text
    assert "not known" not in said.text and "end unknown" not in said.text
    assert command_view.row_state(ended(EndUnknown()), now=300.0).text == command_view.END_UNKNOWN


@pytest.mark.parametrize(
    ("cmd", "stage", "tense"),
    [
        (command(), Stage.WOULD_RUN, "runs"),
        (command(run=run_of("make -n")), Stage.RUNNING, "is running"),
        (ended(Exited(0), run=run_of("make -n")), Stage.RAN, "ran"),
        (ended(EndUnknown(), run=run_of("make -n")), Stage.RAN, "ran"),
        (
            ended(EndUnknown(Survivor(pid=4242, pgid=4242, members=1)), run=run_of("make -n")),
            Stage.RUNNING,
            "is running",
        ),
        (ended(NotStarted("no runner"), run=run_of("make -n")), Stage.NOT_STARTED, "approved"),
    ],
)
def test_an_edited_commands_headings_are_in_the_tense_its_record_is_in(
    cmd: Command, stage: Stage, tense: str
) -> None:
    assert command_view.stage_of(cmd) is stage
    assert tense in command_view.edited_by_you(stage)
    assert tense in command_view.edited_heading("builder", stage)
    if stage is not Stage.WOULD_RUN:
        assert "what runs" not in command_view.edited_by_you(stage)
        assert "what runs" not in command_view.edited_heading("builder", stage)
    assert len({command_view.edited_by_you(each) for each in Stage}) == len(Stage)


def test_an_ended_edited_command_is_not_headed_in_the_present_tense(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = ended(Exited(0), run=run_of("make -n install"))

    own = show(monkeypatch, CommandViewState(), done, Calls(), attend=False).own()

    assert "edited by you - this, your text, is what ran:" in own
    assert "what builder asked for, for comparison - this is NOT what ran:" in own
    assert not any("what runs" in text for text in own)


def test_a_result_from_files_that_do_not_record_reads_is_not_said_to_be_unread() -> None:
    old = dataclasses.replace(ended(Exited(0)), delivery_kept=False)
    read = dataclasses.replace(old, first_delivered_at=250.0)

    said = command_view.delivery_line(old, "builder", restored=True)
    assert said is not None and said.tone is Tone.DIM
    assert "from before pptmstr restarted" in said.text and "in this window" in said.text
    assert "no record says whether it was read before" in said.text
    assert "not yet read" not in said.text
    # Not marked as restored, it still says nothing it does not know.
    plain = command_view.delivery_line(old, "builder")
    assert plain is not None and plain.tone is Tone.DIM and "not yet read" not in plain.text
    assert "from before" not in plain.text
    # Read in this window is read, wherever the record came from.
    assert command_view.delivery_line(read, "builder", restored=True) == Line(
        "read by builder, or by its lead once builder could no longer run", Tone.DIM
    )
    withdrawn = dataclasses.replace(ended(Withdrawn()), delivery_kept=False)
    assert command_view.delivery_line(withdrawn, "builder", restored=True) is None


def test_a_result_from_files_that_record_reads_is_unread_when_they_say_so() -> None:
    """
    Restored from files written by a build that records reads, no stamp means
    the asker was never handed it: the same warning as one asked in this window.
    """
    unread = ended(Exited(0))
    assert unread.delivery_kept
    assert command_view.delivery_line(unread, "builder", restored=True) == Line(
        "not yet read by builder", Tone.WARN
    )
    copied = command_view.command_text(unread, "builder", restored=True)
    assert "not yet read by builder" in copied


@pytest.mark.parametrize(
    ("cmd", "heading"),
    [
        (ended(Exited(0)), command_view.RAN_HEADING),
        (ended(c.TimedOut()), command_view.RAN_HEADING),
        (ended(EndUnknown()), command_view.RAN_HEADING),
        (ended(NotStarted("no runner")), command_view.NOT_STARTED_HEADING),
        (
            ended(EndUnknown(Survivor(pid=4242, pgid=4242, members=1))),
            command_view.RUNNING_HEADING,
        ),
    ],
    ids=["exited", "timed-out", "end-unknown", "not-started", "left-running"],
)
def test_a_string_approved_as_asked_is_headed_by_what_became_of_it(
    monkeypatch: pytest.MonkeyPatch, cmd: Command, heading: str
) -> None:
    """
    "What ran, exactly" over a command that was approved and never became a
    process says something ran, and over one still running that it is over.
    """
    assert not cmd.edited
    assert command_view.run_heading(cmd) == heading

    screen = Screen(monkeypatch)
    command_view.draw_ended(cmd, role="builder", now=300.0)

    headings = {
        command_view.RAN_HEADING,
        command_view.RUNNING_HEADING,
        command_view.NOT_STARTED_HEADING,
    }
    assert [text for text in screen.own() if text in headings] == [heading]
    assert "did not start" in command_view.NOT_STARTED_HEADING
    assert "ran" not in command_view.NOT_STARTED_HEADING


# -- which command this is --------------------------------------------------------------


def test_two_commands_that_differ_by_two_letters_differ_in_the_line_above_the_body() -> None:
    """
    The swap: ``pip install requests`` and ``pip install reqeusts``, asked a
    second apart by one agent. The blocks are one glance apart; the line above
    each is not.
    """
    first = command(CID, asked="pip install requests", asked_at=100.0)
    second = command(OTHER, asked="pip install reqeusts", asked_at=101.0)

    one = command_view.identity_line(first, "builder", Among(4, 1, others_waiting=1), now=162.0)
    two = command_view.identity_line(second, "builder", Among(5, 2, others_waiting=1), now=162.0)

    assert one == Line(
        "4th command in this session, 1st from builder · 0123456789ab · asked 1m02s ago",
        Tone.DIM,
    )
    assert two.text == (
        "5th command in this session, 2nd from builder · ba9876543210 · asked 1m01s ago"
    )


def test_two_askers_first_commands_do_not_read_as_one_command() -> None:
    """
    Each asker has a first. Counted over the asker alone, the lines of two
    agents' first commands differ by a role name and the id; the count over
    the session is one no two commands of it share.
    """
    mine = command(CID, asked_at=100.0)
    theirs = command(OTHER, asked_at=100.0)

    one = command_view.identity_line(mine, "builder", Among(1, 1), now=162.0).text
    two = command_view.identity_line(theirs, "builder-2", Among(2, 1), now=162.0).text

    assert one.startswith("1st command in this session, 1st from builder ·")
    assert two.startswith("2nd command in this session, 1st from builder-2 ·")


def test_a_caller_that_counted_nothing_claims_no_count_and_the_id_is_still_there() -> None:
    bare = command_view.identity_line(command(), "builder", None, now=162.0)
    assert bare == Line("from builder · 0123456789ab · asked 2m32s ago", Tone.DIM)
    assert command_view.NEW.startswith("New")


@pytest.mark.parametrize(
    ("n", "said"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (103, "103rd"),
        (111, "111th"),
    ],
)
def test_an_ordinal_is_spelled_as_it_is_said(n: int, said: str) -> None:
    assert command_view.ordinal(n) == said


def test_a_command_is_new_for_a_few_seconds_after_it_was_asked_and_never_again() -> None:
    """
    Read off when it was asked, so nothing that happens to the queue around a
    command makes it new: the row above being answered, another being
    withdrawn, the pane coming back into view.
    """
    cmd = command(asked_at=100.0)

    assert command_view.is_new(cmd, 100.0)
    assert command_view.is_new(cmd, 100.0 + command_view.NEW_FOR_S - 0.1)
    assert not command_view.is_new(cmd, 100.0 + command_view.NEW_FOR_S)
    assert not command_view.is_new(cmd, 700.0)
    # Running, it is the same command, asked when it was.
    assert not command_view.is_new(command(asked_at=100.0, run=run_of()), 700.0)
    assert 2.0 <= command_view.NEW_FOR_S <= 10.0
    # Nothing is kept about where a command stood: there is nothing to restamp.
    assert not hasattr(CommandViewState(), "placed")


def test_the_row_says_which_command_it_is_above_the_body_in_every_state_that_owes_a_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    among = Among(3, 2, others_waiting=1, new=True)

    def drawn(cmd: Command, state: CommandViewState) -> list[str]:
        shown = Screen(monkeypatch)
        state.open(cmd.id, at=0.0)
        state.attend({cmd.id: cmd}, CID, 1)
        command_view.draw_row(
            state, cmd, role="builder", where=BASH, actions=Calls().actions, now=162.0, among=among
        )
        return [line.text for line in shown.said]

    identity = command_view.identity_line(command(), "builder", among, now=162.0).text
    asked = drawn(command(), CommandViewState())
    assert asked.index(identity) < asked.index(command_view.RUNS_OUTSIDE)
    assert asked.index(command_view.RUNS_OUTSIDE) < asked.index(command_view.COMMAND_FIELD)
    assert command_view.NEW in asked
    assert any("1 other command waiting" in text for text in asked)

    editing = CommandViewState(editing=CID, edits={CID: "make -n"})
    assert identity in drawn(command(), editing)

    confirming = CommandViewState()
    confirming.pending = command_view.freeze(CID, ASKED, c.DEFAULT_TIMEOUT_S)
    confirming.armed_at = 100.0
    confirm = drawn(command(), confirming)
    assert confirm.index(identity) < confirm.index(command_view.COMMAND_FIELD)

    running = drawn(command(run=run_of()), CommandViewState())
    assert running.index(identity) < running.index(command_view.COMMAND_FIELD)


def test_a_result_its_asker_has_not_read_says_so_in_the_warning_colour() -> None:
    unread = ended(Exited(0))
    read = dataclasses.replace(unread, first_delivered_at=250.0)

    assert command_view.delivery_line(unread, "builder") == Line(
        "not yet read by builder", Tone.WARN
    )
    assert command_view.delivery_line(read, "builder") == Line(
        "read by builder, or by its lead once builder could no longer run", Tone.DIM
    )
    # A root's is marked by its own read alone, so it is said to be its read.
    own = dataclasses.replace(read, asker=("s-1", None))
    assert command_view.delivery_line(own, "lead") == Line("read by lead", Tone.DIM)
    assert command_view.delivery_line(command(), "builder") is None
    assert command_view.delivery_line(ended(Withdrawn()), "builder") is None


@pytest.mark.parametrize(
    ("seconds", "words"),
    [(120, "2 minutes"), (600, "10 minutes"), (1800, "30 minutes"), (7200, "2 hours")],
)
def test_every_timeout_offered_has_words(seconds: int, words: str) -> None:
    assert seconds in c.TIMEOUT_CHOICES_S
    assert command_view.timeout_label(seconds) == words
    assert len(c.TIMEOUT_CHOICES_S) == 4 and command_view.timeout_label(60) == "1 minute"
    assert (
        command_view.timeout_label(3600) == "1 hour" and command_view.timeout_label(90) == "1m30s"
    )


# -- what the state keeps and drops ---------------------------------------------------


def _busy(pending: command_view.Pending | None = None) -> CommandViewState:
    return CommandViewState(
        edits={CID: "ls -la"},
        editing=CID,
        timeouts={CID: 120},
        reasons={CID: "no"},
        pending=pending,
    )


def test_everything_typed_for_a_command_is_there_when_the_cursor_comes_back() -> None:
    state = _busy()
    commands = {CID: command(), OTHER: command(OTHER)}

    state.attend(commands, OTHER, 1)
    state.attend(commands, CID, 1)

    assert state == _busy()


@pytest.mark.parametrize(
    "now",
    [None, ended(Withdrawn()), ended(Refused("no")), command(run=run_of()), ended(Exited(0))],
    ids=["gone", "withdrawn", "refused", "running", "exited"],
)
def test_nothing_typed_for_a_command_outlives_its_being_asked(now: Command | None) -> None:
    """
    With no act armed, too: the pruning is not behind the check of ``pending``.
    """
    for pending in (None, command_view.freeze(CID, "ls -la", 120), Stopping(CID)):
        state = _busy(pending)

        state.attend({} if now is None else {CID: now}, CID, 1)

        assert state == CommandViewState()


@pytest.mark.parametrize("pending", [command_view.freeze(CID, "ls", 600)])
def test_an_armed_act_is_dropped_when_the_cursor_leaves_its_row(
    pending: command_view.Pending,
) -> None:
    for focused in (OTHER, None):
        state = CommandViewState(pending=pending, opened=CID)

        state.attend({CID: command(), OTHER: command(OTHER)}, focused, 1)

        assert state.pending is None and state.opened is None

    kept = CommandViewState(pending=pending, opened=CID)
    kept.attend({CID: command()}, CID, 1)
    assert kept.pending == pending and kept.armed(CID) == pending and kept.armed(OTHER) is None
    assert kept.is_open(CID)

    # An act is armed from an open row and from nowhere else: one on a row
    # that is not open is not kept, cursor or no cursor.
    shut = CommandViewState(pending=pending)
    shut.attend({CID: command()}, CID, 1)
    assert shut.pending is None


def test_an_armed_cancel_holds_only_while_the_command_runs_and_no_stop_is_asked() -> None:
    running = command(run=run_of())

    for now, held in [
        (running, True),
        (dataclasses.replace(running, stop_asked_at=120.0), False),
        (ended(Exited(0)), False),
        (command(), False),
    ]:
        state = CommandViewState(pending=Stopping(CID), opened=CID)
        state.attend({CID: now}, CID, 1)
        assert (state.pending is not None) is held


def test_a_frozen_run_is_only_ever_the_one_on_its_own_command() -> None:
    state = CommandViewState(pending=command_view.freeze(CID, "ls", 600))

    assert state.frozen_run(OTHER) is None
    assert state.frozen_run(CID) == FrozenRun(CID, "ls", 600)
    assert CommandViewState(pending=Stopping(CID)).frozen_run(CID) is None


# -- a row is closed until the operator opens it ---------------------------------------


def test_a_row_is_opened_by_being_told_to_and_by_nothing_the_state_is_asked_each_frame() -> None:
    """
    ``open`` is the only thing that sets ``opened``. ``attend`` runs every
    frame with whatever the cursor is on, and must never be what opens a row.
    """
    state = CommandViewState()
    commands = {CID: command(), OTHER: command(OTHER)}

    for frame, focused in enumerate((CID, OTHER, CID, None, CID)):
        state.attend(commands, focused, frame)
        assert state.opened is None and not state.is_open(CID) and not state.is_open(OTHER)

    state.open(CID, at=12.0)
    assert state.is_open(CID) and not state.is_open(OTHER) and state.opened_at == 12.0
    state.attend(commands, CID, 5)
    assert state.is_open(CID)


def test_an_open_row_names_a_command_and_cannot_pass_to_another() -> None:
    """
    The swap, at the state: A is open, A is withdrawn, B is under the cursor
    in the same frame. B is not open, and A coming back would not be either.
    """
    state = CommandViewState()
    state.open(CID, at=1.0)
    both = {CID: command(), OTHER: command(OTHER)}
    state.attend(both, CID, 1)

    state.attend({CID: ended(Withdrawn()), OTHER: command(OTHER)}, OTHER, 2)
    assert state.opened is None and not state.is_open(OTHER)
    state.attend(both, CID, 3)
    assert not state.is_open(CID)

    # Gone from the record altogether, with the cursor's key still naming it.
    state.open(CID, at=1.0)
    state.attend({OTHER: command(OTHER)}, CID, 4)
    assert state.opened is None


@pytest.mark.parametrize(
    ("now", "stays"),
    [
        (command(), True),
        (command(run=run_of()), True),
        (ended(EndUnknown(Survivor(pid=4242, pgid=4242, members=1))), True),
        (ended(Exited(0)), False),
        (ended(Refused("no")), False),
        (ended(EndUnknown()), False),
    ],
    ids=["asked", "running", "left-running", "exited", "refused", "end-unknown"],
)
def test_a_row_stays_open_exactly_while_its_command_owes_one(now: Command, stays: bool) -> None:
    """
    Asked to running is the same row, opened by the same person: it does not close.
    """
    state = CommandViewState()
    state.open(CID, at=1.0)

    state.attend({CID: now}, CID, 1)

    assert state.is_open(CID) is stays


def test_opening_the_open_row_again_does_not_restart_its_clock_and_another_disarms() -> None:
    state = CommandViewState()
    state.open(CID, at=1.0)
    state.pending = command_view.freeze(CID, ASKED, 600)

    state.open(CID, at=9.0)
    assert state.opened_at == 1.0 and state.pending is not None

    state.open(OTHER, at=9.0)
    assert state.is_open(OTHER) and not state.is_open(CID)
    assert state.opened_at == 9.0 and state.pending is None


def test_what_a_closed_row_says_is_which_command_how_it_stands_and_how_to_open_it() -> None:
    among = Among(3, 2, others_waiting=1, new=True)
    cmd = command(asked_at=100.0)

    lines = command_view.closed_lines(cmd, "builder", among, now=162.0)

    assert lines == (
        command_view.identity_line(cmd, "builder", among, now=162.0),
        Line(command_view.CLOSED, Tone.DIM),
    )
    first = lines[0].text
    # Age, which of the session's and of the asker's, the asker, and the id's tail.
    for part in ("asked 1m02s ago", "3rd command in", "2nd from builder", "0123456789ab"):
        assert part in first
    assert "click its row" in command_view.CLOSED and "press o" in command_view.CLOSED
    said = "\n".join(line.text for line in lines)
    assert not any(word in said for word in ("make install", "REASON-MARK", "EXPECTS-MARK"))
    # How it stands, where that is more than asked: running, and left running
    # in the alarm colour. DETAIL has no summary line to say so.
    assert (
        "running for" in command_view.closed_lines(command(run=run_of()), "b", None, 162.0)[1].text
    )
    left = ended(EndUnknown(Survivor(pid=4242, pgid=4242, members=2)))
    assert command_view.closed_lines(left, "b", None, 162.0)[1].tone is Tone.ALARM


@pytest.mark.parametrize(
    "cmd",
    [
        command(),
        command(run=run_of("make -n install")),
        ended(EndUnknown(Survivor(pid=4242, pgid=4242, members=2))),
    ],
    ids=["asked", "running", "left-running"],
)
def test_a_row_that_is_not_open_draws_no_word_of_the_command_and_nothing_to_press(
    monkeypatch: pytest.MonkeyPatch, cmd: Command
) -> None:
    """
    The property, at the draw: the cursor is on the row, every act is armed
    that could be, every button would report a click -- and what is drawn is
    the closed lines and nothing else.
    """
    calls = Calls()
    every = frozenset(
        {
            command_view.RUN,
            command_view.EDIT,
            command_view.REFUSE,
            command_view.CONFIRM_RUN,
            command_view.CANCEL_EDIT,
            command_view.CANCEL,
            command_view.CONFIRM_STOP,
        }
    )
    for pending in (None, command_view.freeze(CID, ASKED, 600), Stopping(CID)):
        state = CommandViewState(
            pending=pending, edits={CID: "rm -rf /"}, editing=CID, armed_at=499.0
        )

        screen = show(monkeypatch, state, cmd, calls, opened=False, press=every, time=500.0)

        expected = command_view.closed_lines(cmd, "builder", None, now=162.0)
        assert [said.text for said in screen.said] == [line.text for line in expected]
        assert screen.buttons() == [] and screen.boxes == [] and screen.children == []
        assert screen.inputs == [] and screen.explained == []
        assert calls.nothing and state.pending is None and not state.is_open(CID)
        assert "make" not in screen.everything() and "rm -rf" not in screen.everything()

    # The control: opened, the same call draws the block.
    opened = show(monkeypatch, CommandViewState(), cmd, calls, press=frozenset(), time=500.0)
    assert opened.by("block") and command_view.CLOSED not in opened.own()


def test_a_row_drawn_with_no_attend_before_it_is_closed_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    DETAIL's copy, and any caller that forgot: the draw asks the state and not its caller.
    """
    screen = show(monkeypatch, CommandViewState(), command(), Calls(), opened=False, attend=False)

    assert screen.own()[-1] == command_view.CLOSED and screen.by("block") == []


@pytest.mark.parametrize("label", [command_view.RUN, command_view.REFUSE])
def test_a_first_press_answers_nothing_until_the_click_that_opened_the_row_is_over(
    monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    """
    Opening is a click on the row, and the row redraws under the mouse with
    its buttons where the click was. The second click of a double-click is
    not the first press of run, nor a refusal.
    """
    state = CommandViewState()
    state.open(CID, at=50.0)
    calls = Calls()
    press = frozenset({label})

    for time in (50.0, 50.2, 50.0 + command_view.ARM_DELAY_S - 0.01):
        show(monkeypatch, state, command(), calls, press=press, time=time, opened=False)
        assert state.pending is None and calls.nothing, time

    show(
        monkeypatch,
        state,
        command(),
        calls,
        press=press,
        time=50.0 + command_view.ARM_DELAY_S,
        opened=False,
    )
    if label == command_view.RUN:
        assert state.pending is not None and calls.nothing
    else:
        assert calls.refused == [(CID, "")] and state.pending is None and not calls.ran


def test_cancel_answers_nothing_until_the_click_that_opened_the_row_is_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    state.open(CID, at=50.0)
    running = command(run=run_of())
    press = frozenset({command_view.CANCEL})

    show(monkeypatch, state, running, Calls(), press=press, time=50.3, opened=False)
    assert state.pending is None

    show(monkeypatch, state, running, Calls(), press=press, time=50.7, opened=False)
    assert state.pending == Stopping(CID)


@pytest.mark.parametrize("pending", [command_view.freeze(CID, ASKED, 600), Stopping(CID)])
def test_an_armed_act_does_not_outlive_a_frame_the_queue_was_not_drawn_in(
    pending: command_view.Pending,
) -> None:
    """
    ``attend`` runs where the queue is drawn. A frame it did not run in is a
    frame the armed row was not on screen for: another layout, a hidden tab.
    """
    cmd = command(run=run_of()) if isinstance(pending, Stopping) else command()
    commands = {CID: cmd}

    def armed() -> CommandViewState:
        state = CommandViewState(pending=pending, opened=CID)
        state.attend(commands, CID, 10)
        assert state.pending == pending
        return state

    every = armed()
    every.attend(commands, CID, 11)
    assert every.pending == pending and every.attended == 11

    skipped = armed()
    skipped.attend(commands, CID, 12)
    assert skipped.pending is None and skipped.attended == 12
    # The row is still the one the operator opened: only the press is dropped.
    assert skipped.is_open(CID)

    # A draw that nobody attended ahead of, two frames on: DETAIL's copy, with
    # the queue not drawn at all.
    unattended = armed()
    unattended.lapse(11)
    assert unattended.pending == pending
    unattended.lapse(12)
    assert unattended.pending is None and unattended.attended == 10

    # A state nothing has attended yet has no frame to have missed.
    fresh = CommandViewState(pending=pending, opened=CID)
    fresh.lapse(500)
    assert fresh.pending == pending


def test_the_row_asks_whether_a_frame_went_by_before_it_draws_an_armed_press(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The wiring: ``draw_row`` calls ``lapse`` with Dear ImGui's frame count.
    """
    # Armed a moment ago, so it is the frame gone by and not the clock that drops it.
    state = CommandViewState(
        pending=command_view.freeze(CID, ASKED, 600), opened=CID, armed_at=499.0
    )
    state.attend({CID: command()}, CID, 10)
    screen = Screen(monkeypatch, press=frozenset({command_view.CONFIRM_RUN}), time=500.0)
    command_view.imgui.get_frame_count.return_value = 12  # type: ignore[attr-defined]
    calls = Calls()

    command_view.draw_row(
        state, command(), role="builder", where=BASH, actions=calls.actions, now=162.0
    )

    assert calls.nothing and state.pending is None
    assert command_view.CONFIRM_RUN not in screen.buttons()


# -- draws against a recording imgui --------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Said:
    text: str
    # Which of the hands drew it: "pane" is this application's own voice, and
    # "body" its field names with the asker's texts as their values.
    where: str
    how: str = "text"


class Screen:
    """
    A recording imgui under ``command_view`` and ``board_pane``.

    ``press`` is the buttons that report a click this frame; ``typed`` is what
    the edit box returns in place of the value it was handed, and ``reason``
    what the reason box does. ``escape`` is whether Escape went down. ``time``
    is Dear ImGui's clock. ``released`` is whether the left mouse button came up.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        press: frozenset[str] = frozenset(),
        typed: str | None = None,
        reason: str | None = None,
        escape: bool = False,
        time: float = 100.0,
        released: bool = True,
    ) -> None:
        self.said: list[Said] = []
        self.clipboard: list[str] = []
        self.boxes: list[tuple[str, str]] = []
        self.inputs: list[tuple[str, str]] = []
        self.children: list[str] = []
        self.explained: list[tuple[str, ...]] = []
        hand = ["pane"]

        def through(name: str, real):  # type: ignore[no-untyped-def]
            def call(*args: object, **kwargs: object) -> object:
                hand.append(name)
                try:
                    return real(*args, **kwargs)
                finally:
                    hand.pop()

            return call

        def record(position: int, how: str = "text"):  # type: ignore[no-untyped-def]
            def call(*args: object, **kwargs: object) -> MagicMock:
                self.said.append(Said(str(args[position]), hand[-1], how))
                return MagicMock()

            return call

        def button(label: str, *args: object, **kwargs: object) -> bool:
            self.said.append(Said(label, hand[-1], "button"))
            return label in press

        def child(label: str, *args: object, **kwargs: object) -> bool:
            self.children.append(label)
            return True

        def box(label: str, value: str, size: object, *, wrap: bool, flags: int = 0):  # type: ignore[no-untyped-def]
            self.boxes.append((label, value))
            return False, (value if typed is None else typed)

        def line(label: str, hint: str, value: str):  # type: ignore[no-untyped-def]
            self.inputs.append((label, value))
            return False, (value if reason is None else reason)

        def explain(key: str, title: str, paragraphs: typing.Sequence[str]) -> bool:
            self.explained.append(tuple(paragraphs))
            return False

        fake = MagicMock()
        for name in ("ImVec2", "InputTextFlags_", "ChildFlags_", "MouseButton_", "Key"):
            setattr(fake, name, getattr(real_imgui, name))
        fake.text_colored.side_effect = record(1)
        fake.text_disabled.side_effect = record(0)
        fake.text.side_effect = record(0)
        fake.button.side_effect = button
        fake.small_button.side_effect = button
        fake.radio_button.side_effect = button
        fake.begin_child.side_effect = child
        fake.input_text_with_hint.side_effect = line
        fake.is_key_pressed.return_value = escape
        fake.is_mouse_released.return_value = released
        fake.get_time.return_value = time
        fake.get_frame_count.return_value = 1
        fake.get_font_size.return_value = 13.0
        fake.calc_text_size.side_effect = lambda text, *_: real_imgui.ImVec2(7.0 * len(text), 13.0)
        fake.get_content_region_avail.return_value = real_imgui.ImVec2(700.0, 0.0)
        fake.get_cursor_screen_pos.return_value = real_imgui.ImVec2(0.0, 0.0)
        fake.get_item_rect_max.return_value = real_imgui.ImVec2(0.0, 0.0)
        fake.set_clipboard_text.side_effect = self.clipboard.append
        # Every module that draws, the author bar's ``widgets`` included.
        draw_through(monkeypatch, fake)
        monkeypatch.setattr(widgets, "small_button", fake.small_button)
        monkeypatch.setattr(widgets, "small_button_line", fake.small_button_line)
        monkeypatch.setattr(board_pane, "author", through("author", REAL_AUTHOR))
        monkeypatch.setattr(command_view, "command_block", through("block", REAL_BLOCK))
        monkeypatch.setattr(command_view, "_body", through("body", REAL_BODY))
        monkeypatch.setattr(command_view, "process_output", through("process", REAL_OUTPUT))
        monkeypatch.setattr(command_view, "multiline_input", box)
        monkeypatch.setattr(command_view, "help_mark", explain)

    def by(self, where: str) -> list[str]:
        return [line.text for line in self.said if line.where == where and line.how == "text"]

    def own(self) -> list[str]:
        return self.by("pane")

    def buttons(self) -> list[str]:
        return [line.text for line in self.said if line.how == "button"]

    def everything(self) -> str:
        return "\n".join(line.text for line in self.said)


def show(
    monkeypatch: pytest.MonkeyPatch,
    state: CommandViewState,
    cmd: Command,
    calls: Calls,
    *,
    where: Where = BASH,
    focused: str | None = CID,
    attend: bool = True,
    opened: bool = True,
    presses: bool = True,
    pane: typeset.Pane | None = None,
    among: Among | None = None,
    **screen: typing.Any,
) -> Screen:
    """
    One frame of the row: ``attend``, then the draw. The row is one the
    operator opened, unless ``opened`` is False. ``pane`` is the pane it is
    drawn in, as ``draw_row`` takes it.
    """
    shown = Screen(monkeypatch, **screen)
    if opened and focused == cmd.id:
        # Long enough ago, on the screen's clock, for a first press to answer.
        state.open(cmd.id, at=0.0)
    if attend:
        state.attend({cmd.id: cmd}, focused, 1)
    command_view.draw_row(
        state,
        cmd,
        role="builder",
        where=where,
        actions=calls.actions,
        now=162.0,
        log_path=None,
        presses=presses,
        pane=pane,
        among=among,
    )
    return shown


def _rows_of(text: str) -> list[str]:
    """What the block draws for ``text`` at the recording screen's width."""
    return [row.text for row in command_view.block_rows(text, 200)]


def _block_text(screen: Screen, where: str = "block") -> list[str]:
    """The characters a block drew, without its gutters."""
    gutters = re.compile(r" *(?:\d+|\.\.\.)")
    return [text for text in screen.by(where) if not gutters.fullmatch(text)]


RADIOS = ["2 minutes", "10 minutes", "30 minutes", "2 hours"]


def test_the_asked_row_reads_as_a_bash_row_identity_warnings_body_presses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = show(monkeypatch, CommandViewState(), command(), Calls())

    order = [line.text for line in screen.said]
    marks = [
        command_view.identity_line(command(), "builder", None, 162.0).text,
        command_view.RUNS_OUTSIDE,
        command_view.NOT_CHECKED,
        command_view.COMMAND_FIELD,
        _rows_of(ASKED)[0],
        f"{command_view.REASON_FIELD} {REASON}",
        f"{command_view.EXPECTS_FIELD} {EXPECTS}",
        command_view.RUN,
    ]
    assert [order.index(mark) for mark in marks] == sorted(order.index(mark) for mark in marks)
    # The Bash row's button line: the reason box, then run, refuse, edit.
    assert screen.inputs == [("##reason", "")]
    assert screen.buttons() == [
        command_view.RUN,
        command_view.REFUSE,
        command_view.EDIT,
        *RADIOS,
    ]
    assert screen.boxes == [] and screen.children == ["##body", "##command"]
    assert len(screen.explained) == 1


def test_the_reason_and_the_expectation_are_drawn_as_their_fields_values_and_nowhere_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The reason is written to pass for the warnings and a button. Each of those
    is still on the row once, as this application's, and the asker's texts are
    only ever the value after their field's name, inside the body.
    """
    state = CommandViewState()
    calls = Calls()
    views = [
        show(monkeypatch, state, command(), calls),
        show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN})),
        show(monkeypatch, state, command(), calls),
        show(monkeypatch, CommandViewState(), command(run=run_of()), calls),
    ]

    fields = [f"{command_view.REASON_FIELD} {REASON}", f"{command_view.EXPECTS_FIELD} {EXPECTS}"]
    for screen in views:
        for line in screen.said:
            if line.where != "body":
                assert "REASON-MARK" not in line.text and "EXPECTS-MARK" not in line.text
        assert [text for text in screen.by("body") if "MARK" in text] == fields
        assert screen.own().count(command_view.RUNS_OUTSIDE) == 1
    # Armed, the asker's texts are still the body's, as a Bash body keeps its description.
    assert command_view.CONFIRM_RUN in views[2].buttons()
    blank = show(monkeypatch, CommandViewState(), command(reason="  ", expects=""), calls)
    assert [text for text in blank.by("body") if "=" in text and "command" not in text] == [
        f"{command_view.REASON_FIELD} '  '",
        f"{command_view.EXPECTS_FIELD} ''",
    ]
    # An ended command's are behind the author bar, as before.
    done = show(monkeypatch, CommandViewState(), ended(Exited(0)), calls, attend=False)
    assert done.by("author") == [REASON, EXPECTS]


def test_an_askers_text_that_cannot_be_drawn_is_drawn_spelled_out_and_one_too_long_is_cut() -> None:
    assert command_view.asker_value("a\x00b") == widgets.author_text("a\x00b")
    assert "\x00" not in command_view.asker_value("a\x00b")
    long = "y" * (command_view._ASKER_CHARS + 7)
    assert command_view.asker_value(long).endswith(" ... 7 more characters not shown")


def test_the_command_is_drawn_only_inside_its_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = show(monkeypatch, CommandViewState(), command(), Calls())

    assert _block_text(screen) == _rows_of(ASKED)
    for line in screen.said:
        if line.where in ("pane", "body", "author"):
            assert "make install" not in line.text and "/usr/local/bin" not in line.text.replace(
                EXPECTS, ""
            )
    # Nothing but the command and the gutter is in the block.
    assert all(line.where != "block" or line.how == "text" for line in screen.said)
    assert len(screen.by("block")) == 2 * len(_rows_of(ASKED))


def test_a_command_hiding_characters_shows_the_alarm_and_the_escapes_asked_and_confirming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    calls = Calls()
    asked = show(monkeypatch, state, command(asked=HIDING), calls)
    show(monkeypatch, state, command(asked=HIDING), calls, press=frozenset({command_view.RUN}))
    confirming = show(monkeypatch, state, command(asked=HIDING), calls)

    assert state.frozen_run(CID) == FrozenRun(CID, HIDING, c.DEFAULT_TIMEOUT_S)
    assert command_view.CONFIRM_RUN in confirming.buttons()
    for screen in (asked, confirming):
        assert command_view.hidden_sentence(HIDING) in screen.own()
        assert _block_text(screen) == ["cat \\u{202E}gnp.exe\\u{200B} | sh"]
        # And neither character reaches the screen as itself, anywhere.
        assert RLO not in screen.everything() and ZWSP not in screen.everything()
        order = [line.text for line in screen.said]
        hidden = order.index(command_view.hidden_sentence(HIDING))
        assert hidden < order.index(command_view.COMMAND_FIELD)


def test_the_full_sentences_are_behind_the_question_mark_in_every_view_and_never_standing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    calls = Calls()
    views = {
        "asked": show(monkeypatch, state, command(), calls),
        "edit": show(monkeypatch, state, command(), calls, press=frozenset({command_view.EDIT})),
        "editing": show(monkeypatch, state, command(), calls, typed="ls | sh"),
        "run": show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN})),
        "confirming": show(monkeypatch, state, command(), calls),
        "running": show(monkeypatch, CommandViewState(), command(run=run_of()), calls),
    }

    for name, screen in views.items():
        (explained,) = screen.explained
        assert explained[-1] == commandtext.ADVISORY, name
        assert not set(screen.own()) & set(explained), name
    # Of what would run: the edit, once it is the edit.
    assert views["confirming"].explained[0] == command_view.explanations("ls | sh", BASH)


# -- run: two presses in one place, one frozen string ----------------------------------


def test_the_first_press_of_run_freezes_the_string_and_runs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    calls = Calls()

    show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN}))

    assert calls.nothing
    assert state.pending == FrozenRun(CID, ASKED, c.DEFAULT_TIMEOUT_S)


def test_the_second_press_runs_the_frozen_string_and_nothing_the_state_holds_besides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The edit draft is changed under the armed button, which no operator can
    do: whatever did would still not change what the second press sends.
    """
    edit = "  make install PREFIX=$HOME \n"
    state = CommandViewState(edits={CID: edit}, timeouts={CID: 1800})
    calls = Calls()
    show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN}))
    frozen = state.pending

    state.edits[CID] = "rm -rf ~"
    state.timeouts[CID] = 7200
    confirming = show(monkeypatch, state, command(), calls, typed="rm -rf /", time=101.0)
    assert calls.nothing
    assert _block_text(confirming) == [*_rows_of(edit), *_rows_of(ASKED)]
    assert confirming.boxes == []

    show(
        monkeypatch,
        state,
        command(),
        calls,
        press=frozenset({command_view.CONFIRM_RUN}),
        time=101.0,
    )

    assert calls.ran == [(CID, edit, 1800)]
    assert isinstance(frozen, FrozenRun) and (frozen.text, frozen.timeout_s) == (edit, 1800)
    assert not calls.refused and not calls.stopped
    assert state.pending is None


def test_armed_the_run_button_is_its_second_press_and_nothing_can_change_what_is_frozen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The Bash row's shape: the same place as run, its label changed, and no
    confirm view or paragraph. The timeout shown is the frozen one and a click
    on another changes nothing.
    """
    state = CommandViewState(pending=command_view.freeze(CID, ASKED, 600), armed_at=99.0)

    screen = show(monkeypatch, state, command(), Calls(), press=frozenset({"2 hours"}))

    assert screen.boxes == []
    assert screen.buttons() == [
        command_view.CONFIRM_RUN,
        command_view.REFUSE,
        command_view.EDIT,
        *RADIOS,
    ]
    assert command_view.RUN not in screen.buttons()
    assert state.pending == FrozenRun(CID, ASKED, 600) and CID not in state.timeouts


def test_an_armed_run_or_cancel_lasts_a_few_seconds_and_is_then_the_first_press_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = Calls()
    for cmd, pending, first, second in (
        (
            command(),
            command_view.freeze(CID, ASKED, 600),
            command_view.RUN,
            command_view.CONFIRM_RUN,
        ),
        (command(run=run_of()), Stopping(CID), command_view.CANCEL, command_view.CONFIRM_STOP),
    ):
        state = CommandViewState(pending=pending, armed_at=100.0)
        held = show(monkeypatch, state, cmd, calls, time=100.0 + command_view.CONFIRM_FOR_S)
        assert state.pending == pending and second in held.buttons()

        press = frozenset({second})
        late = show(
            monkeypatch, state, cmd, calls, press=press, time=100.1 + command_view.CONFIRM_FOR_S
        )
        assert state.pending is None and calls.nothing
        assert first in late.buttons() and second not in late.buttons()
    # A release keeps its own confirmation, which has a back button.
    releasing = CommandViewState(pending=command_view.Releasing(CID), armed_at=0.0)
    releasing.expire(1000.0)
    assert releasing.pending == command_view.Releasing(CID)
    assert 2.0 <= command_view.CONFIRM_FOR_S <= 10.0


def test_the_two_clicks_of_a_double_click_are_not_the_two_presses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    calls = Calls()
    show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN}), time=50.0)

    confirm = frozenset({command_view.CONFIRM_RUN})
    show(monkeypatch, state, command(), calls, press=confirm, time=50.2)
    assert calls.nothing and isinstance(state.pending, FrozenRun)

    show(monkeypatch, state, command(), calls, press=confirm, time=50.0 + command_view.ARM_DELAY_S)
    assert calls.ran == [(CID, ASKED, c.DEFAULT_TIMEOUT_S)]


@pytest.mark.parametrize("label", [command_view.RUN, command_view.CONFIRM_RUN, command_view.REFUSE])
def test_a_button_activated_by_a_key_is_not_a_press(
    monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    """
    Dear ImGui reports a button activated by Space or Enter as pressed. The
    mouse was not released on that frame, and that is what the row goes by.
    """
    armed = command_view.freeze(CID, ASKED, 600) if label == command_view.CONFIRM_RUN else None
    state = CommandViewState(pending=armed, armed_at=99.0)
    calls = Calls()

    show(monkeypatch, state, command(), calls, press=frozenset({label}), released=False)

    assert calls.nothing and state.pending == armed


def test_edit_drops_an_armed_run_and_opens_the_box_on_the_string_as_it_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState(
        edits={CID: "ls"}, pending=command_view.freeze(CID, "ls", 600), armed_at=99.0
    )
    calls = Calls()

    show(monkeypatch, state, command(), calls, press=frozenset({command_view.EDIT}))
    after = show(monkeypatch, state, command(), calls)

    assert calls.nothing and state.pending is None and state.edits == {CID: "ls"}
    assert after.boxes == [("##edit", "ls")] and command_view.RUN in after.buttons()


def test_the_timeout_picked_at_the_row_is_the_one_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    state = CommandViewState()
    calls = Calls()

    show(monkeypatch, state, command(), calls, press=frozenset({"2 hours"}))
    assert state.timeouts == {CID: 7200} and state.pending is None
    show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN}))

    assert state.pending == FrozenRun(CID, ASKED, 7200)


def test_with_no_shell_run_arms_nothing_even_if_the_greyed_button_reports_a_click(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    calls = Calls()

    screen = show(
        monkeypatch,
        state,
        command(),
        calls,
        where=Where(shell=None, cwd="/work"),
        press=frozenset({command_view.RUN}),
    )

    assert state.pending is None and calls.nothing
    assert command_view.NO_SHELL in screen.own()


# -- a withdrawal between the presses -------------------------------------------------


@pytest.mark.parametrize(
    "now",
    [ended(Withdrawn()), ended(Lapsed()), command(run=run_of()), ended(Refused(""))],
    ids=["withdrawn", "lapsed", "running", "refused"],
)
def test_a_command_that_stops_being_asked_between_the_presses_is_not_run(
    monkeypatch: pytest.MonkeyPatch, now: Command
) -> None:
    state = CommandViewState()
    calls = Calls()
    show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN}))
    assert isinstance(state.pending, FrozenRun)

    confirm = frozenset({command_view.CONFIRM_RUN, command_view.RUN})
    screen = show(monkeypatch, state, now, calls, press=confirm, time=101.0)

    assert calls.nothing
    assert state.pending is None
    assert command_view.CONFIRM_RUN not in screen.buttons()


def test_a_stale_frozen_run_is_not_sent_by_a_draw_nobody_attended_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    ``attend`` is the caller's to call. A row drawn without it, for a command
    withdrawn since the first press, still offers nothing to press.
    """
    state = CommandViewState(pending=command_view.freeze(CID, ASKED, 600), armed_at=199.0)
    calls = Calls()
    press = frozenset({command_view.CONFIRM_RUN, command_view.RUN, command_view.CONFIRM_STOP})

    for now in (ended(Withdrawn()), command(run=run_of())):
        screen = show(monkeypatch, state, now, calls, press=press, attend=False, time=200.0)
        assert calls.nothing
        assert command_view.CONFIRM_RUN not in screen.buttons()

    other = show(monkeypatch, state, command(OTHER), calls, press=press, attend=False, time=200.0)
    assert not calls.ran and command_view.CONFIRM_RUN not in other.buttons()


# -- the edit -------------------------------------------------------------------------


def test_edit_opens_a_box_holding_the_asked_string_in_the_bodys_place_and_says_it_is_raw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState()
    calls = Calls()
    cmd = command(asked=HIDING)

    show(monkeypatch, state, cmd, calls, press=frozenset({command_view.EDIT}))
    editing = show(monkeypatch, state, cmd, calls)

    assert editing.boxes == [("##edit", HIDING)]
    assert command_view.EDITING in editing.own()
    assert editing.buttons() == [
        command_view.RUN,
        command_view.REFUSE,
        command_view.CANCEL_EDIT,
        *RADIOS,
    ]
    assert editing.children == []
    assert state.candidate(cmd) == HIDING and calls.nothing


def test_run_from_the_box_freezes_what_it_holds_and_shows_that_escaped_in_its_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState(edits={CID: ASKED}, editing=CID)
    calls = Calls()
    edit = f"ls{RLO}"

    show(monkeypatch, state, command(), calls, typed=edit, press=frozenset({command_view.RUN}))
    assert state.pending == FrozenRun(CID, edit, c.DEFAULT_TIMEOUT_S) and state.editing is None

    armed = show(monkeypatch, state, command(), calls, typed="rm -rf ~")
    assert armed.boxes == [] and _block_text(armed) == ["ls\\u{202E}", *_rows_of(ASKED)]
    assert command_view.EDITED in armed.own() and calls.nothing


def test_an_edited_command_is_drawn_as_your_edit_with_what_was_asked_dimmed_under_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    edit = "make install PREFIX=$HOME/.local"
    state = CommandViewState(edits={CID: edit})

    screen = show(monkeypatch, state, command(), Calls())

    body = screen.by("body")
    assert body.index(command_view.EDITED_FIELD) < body.index(command_view.asked_field("builder"))
    assert command_view.COMMAND_FIELD not in body
    assert command_view.EDITED in screen.own()
    assert screen.children == ["##body", "##command", "##asked"]
    assert _block_text(screen) == [*_rows_of(edit), *_rows_of(ASKED)]
    # The warnings are of the edit, which is what would run.
    assert any(text.startswith("Uses ") and "expansion" in text for text in screen.own())
    assert not any("sudo" in text for text in screen.own())


def test_an_edit_that_changes_nothing_is_not_called_an_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = show(monkeypatch, CommandViewState(edits={CID: ASKED}), command(), Calls())

    assert command_view.EDITED_FIELD not in screen.by("body")
    assert command_view.EDITED not in screen.own()
    assert screen.children == ["##body", "##command"]


@pytest.mark.parametrize("edit", ["-rf /", "", "+x", "x" * (c.MAX_COMMAND_CHARS + 1)])
def test_an_edit_the_record_would_refuse_is_not_frozen_by_run_and_the_row_says_why(
    monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    state = CommandViewState(edits={CID: edit})
    calls = Calls()

    screen = show(monkeypatch, state, command(), calls, press=frozenset({command_view.RUN}))
    show(monkeypatch, state, command(), calls, press=frozenset({command_view.CONFIRM_RUN}))

    assert state.pending is None and calls.nothing
    assert command_view.CANNOT_RUN + command_view.refusal_of_edit(edit) in screen.own()
    assert command_view.refusal_of_edit(edit)


def test_cancelling_an_edit_returns_to_what_was_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    state = CommandViewState(edits={CID: "ls"}, editing=CID)
    cmd = command()

    show(monkeypatch, state, cmd, Calls(), press=frozenset({command_view.CANCEL_EDIT}))

    assert state.edits == {} and state.editing is None and state.candidate(cmd) == ASKED


# -- refuse ---------------------------------------------------------------------------


def test_refuse_is_one_press_and_sends_the_reason_as_typed_in_the_rows_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As a Bash row's reject: one press, with what the reason box holds."""
    reason = "  not until the branch is rebased \n"
    state = CommandViewState()
    calls = Calls()

    typing_it = show(monkeypatch, state, command(), calls, reason=reason, time=10.0)
    assert typing_it.inputs == [("##reason", "")] and calls.nothing
    assert state.reasons == {CID: reason}

    show(monkeypatch, state, command(), calls, press=frozenset({command_view.REFUSE}), time=11.0)

    assert calls.refused == [(CID, reason)] and not calls.ran
    assert state.pending is None


def test_escape_in_the_reason_box_is_not_taken_for_what_was_typed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = CommandViewState(reasons={CID: "typed"})

    show(monkeypatch, state, command(), Calls(), reason="", escape=True)

    assert state.reasons == {CID: "typed"}


def test_a_reason_longer_than_an_askers_may_be_is_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reason = "n" * (c.MAX_REASON_CHARS + 5)
    state = CommandViewState(reasons={CID: reason})
    calls = Calls()

    screen = show(monkeypatch, state, command(), calls, press=frozenset({command_view.REFUSE}))

    assert calls.nothing
    assert command_view.reason_too_long(reason) in screen.own() and "5 characters over" in (
        command_view.reason_too_long(reason)
    )


# -- running, and ended ---------------------------------------------------------------


def test_a_running_command_shows_what_is_running_and_cancel_is_two_presses_in_one_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    edit = "make install PREFIX=/opt"
    running = command(run=run_of(edit))
    state = CommandViewState()
    calls = Calls()

    first = show(monkeypatch, state, running, calls, press=frozenset({command_view.CANCEL}))
    assert _block_text(first) == [*_rows_of(edit), *_rows_of(ASKED)]
    assert command_view.EDITED_FIELD in first.by("body")
    assert command_view.asked_field("builder", running=True) in first.by("body")
    assert "running for 1m02s - cancel kills it" in first.own()
    assert any(text.startswith("Running in /work/tree") for text in first.own())
    assert state.pending == Stopping(CID) and calls.nothing
    assert first.inputs == [] and first.boxes == []

    armed = show(monkeypatch, state, running, calls, time=100.3)
    assert command_view.CONFIRM_STOP in armed.buttons() and command_view.CANCEL not in (
        armed.buttons()
    )
    kill = frozenset({command_view.CONFIRM_STOP})
    show(monkeypatch, state, running, calls, press=kill, time=101.0)

    assert calls.stopped == [CID] and not calls.ran and state.pending is None


def test_a_command_already_asked_to_stop_offers_no_second_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopping = command(run=run_of(), stop_asked_at=150.0)
    calls = Calls()
    press = frozenset({command_view.CANCEL, command_view.CONFIRM_STOP})

    screen = show(
        monkeypatch,
        CommandViewState(pending=Stopping(CID), armed_at=99.0),
        stopping,
        calls,
        press=press,
    )

    assert screen.buttons() == [] and calls.nothing


@pytest.mark.parametrize("cmd", [command(), command(run=run_of())], ids=["asked", "running"])
def test_details_copy_is_the_body_with_no_press_and_no_box(
    monkeypatch: pytest.MonkeyPatch, cmd: Command
) -> None:
    """
    As DETAIL draws a Bash approval: the warnings and the body, and nothing
    to press or type in. An edit in progress is drawn escaped there.
    """
    every = frozenset({command_view.RUN, command_view.REFUSE, command_view.CANCEL})
    state = CommandViewState(edits={CID: "ls -la"}, editing=CID)
    calls = Calls()

    screen = show(monkeypatch, state, cmd, calls, presses=False, press=every)

    assert screen.buttons() == [] and screen.inputs == [] and screen.boxes == []
    assert command_view.RUNS_OUTSIDE in screen.own() and screen.children[0] == "##body"
    assert calls.nothing and state.pending is None
    if cmd.run is None:
        assert _block_text(screen) == [*_rows_of("ls -la"), *_rows_of(ASKED)]


# Written to pass for this application's lines and the asker's bar, with a
# character that reorders the line it is on.
OUTPUT = f"this runs as you\n| the asker says so\n{RLO}OUTPUT-MARK done\x1b[0m\n"


def test_output_is_drawn_as_a_programs_and_never_as_the_askers_or_the_panes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = command(
        run=run_of(),
        end=End(outcome=Exited(0), at=200.0, duration_s=62.0, output_bytes=9000, tail=OUTPUT),
    )
    screen = Screen(monkeypatch)

    command_view.draw_ended(done, role="builder", now=300.0, log_path="/cfg/commands/x/output.log")

    assert screen.by("process") == [
        "this runs as you\\n",
        "| the asker says so\\n",
        "\\u{202E}OUTPUT-MARK done\\x1B[0m\\n",
        "",
    ]
    for line in screen.said:
        if line.where != "process":
            assert "OUTPUT-MARK" not in line.text and "the asker says so" not in line.text
            assert line.text != "this runs as you"
    own = screen.own()
    assert own.index("the end of the 9,000 bytes it wrote:") < own.index(command_view.OUTPUT_LEGEND)
    assert "not instructions" in command_view.OUTPUT_LEGEND
    assert RLO not in screen.everything() and "\x1b" not in screen.everything()
    assert "exit code 0 after 1m02s" in own and "not yet read by builder" in own
    assert screen.by("author") == [REASON, EXPECTS]


def test_the_logs_path_is_named_and_copied_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    done = ended(Exited(0))
    screen = Screen(monkeypatch, press=frozenset({command_view.COPY_PATH}))

    command_view.draw_ended(done, role="builder", now=300.0, log_path="/cfg/x/output.log")

    assert "all of it is in /cfg/x/output.log" in screen.own()
    assert screen.clipboard == ["/cfg/x/output.log"]
    assert "it wrote nothing" in screen.own()
    assert command_view.OUTPUT_LEGEND not in screen.own()


def test_a_command_that_never_ran_shows_what_was_asked_and_no_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = Screen(monkeypatch)

    command_view.draw_ended(ended(Refused("no")), role="builder", now=300.0)

    own = screen.own()
    assert "refused by you: no" in own and "what builder asked to run - it did not run:" in own
    assert _block_text(screen) == _rows_of(ASKED)
    assert screen.by("process") == [] and not any("it wrote" in text for text in own)
    assert screen.buttons() == []


def test_an_open_command_has_no_ended_body(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = Screen(monkeypatch)

    command_view.draw_ended(command(), role="builder", now=300.0)

    assert screen.said == []


def test_output_past_the_bound_is_cut_from_the_front_and_says_so() -> None:
    tail = "a" * 10 + "b" * c.MAX_TAIL_CHARS

    assert command_view.output_shown(tail) == ("b" * c.MAX_TAIL_CHARS, 10)
    assert command_view.output_shown("short") == ("short", 0)
    assert command_view.output_heading(40, "") == "it wrote 40 bytes, none of them held here"


def test_a_role_name_with_a_line_break_cannot_end_a_heading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = Screen(monkeypatch)
    forged = "builder\nthis runs as you"

    for state in (CommandViewState(), CommandViewState(opened=CID)):
        command_view.draw_row(
            state, command(), role=forged, where=BASH, actions=Calls().actions, now=1.0
        )

    assert not any("\n" in text for text in screen.own())
    assert screen.own().count(command_view.RUNS_OUTSIDE) == 1


# -- Dear ImGui itself ----------------------------------------------------------------
#
# A context with a display size and no backend: nothing is rendered. Keyboard
# navigation is switched on, since that is the configuration in which a key can
# press a button at all.


class Frames:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, cmd: Command) -> None:
        self.commands: dict[str, Command] = {cmd.id: cmd}
        # A row the operator opened, long enough ago for a first press to answer.
        self.state = CommandViewState(opened=cmd.id, opened_at=-command_view.ARM_DELAY_S)
        self.calls = Calls()
        self.at: dict[str, tuple[float, float]] = {}
        self.blocks: list[str] = []
        self.boxes: list[str] = []
        self.focused: str | None = cmd.id
        self._monkeypatch = monkeypatch

    def __enter__(self) -> Frames:
        imgui = real_imgui
        self._context = imgui.create_context()
        self.io = imgui.get_io()
        self.io.display_size = imgui.ImVec2(1280.0, 900.0)
        self.io.delta_time = 1.0 / 60.0
        self.io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        self.io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
        self.io.set_ini_filename("")
        self.io.add_focus_event(True)
        at = self.at

        def note(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            at[label] = ((low.x + high.x) / 2.0, (low.y + high.y) / 2.0)

        class Noting:
            def __getattr__(self, name: str) -> object:
                return getattr(imgui, name)

            def button(self, label: str, *size: typing.Any) -> bool:
                # Sized where ``widgets`` draws one.
                pressed = imgui.button(label, *size)
                note(label)
                return bool(pressed)

            def radio_button(self, label: str, active: bool) -> bool:
                pressed = imgui.radio_button(label, active)
                note(label)
                return bool(pressed)

            def input_text_with_hint(self, label: str, hint: str, value: str) -> object:
                result = imgui.input_text_with_hint(label, hint, value)
                note(label)
                return result

        def box(label: str, value: str, size: object, *, wrap: bool, flags: int = 0):  # type: ignore[no-untyped-def]
            result = widgets.multiline_input(label, value, size, wrap=wrap, flags=flags)  # type: ignore[arg-type]
            note(label)
            self.boxes.append(label)
            return result

        def block(text: str, **kwargs: object) -> None:
            self.blocks.append(text)
            REAL_BLOCK(text, **kwargs)  # type: ignore[arg-type]

        draw_through(self._monkeypatch, Noting())
        self._monkeypatch.setattr(command_view, "multiline_input", box)
        self._monkeypatch.setattr(command_view, "command_block", block)
        return self

    def __exit__(self, *exc: object) -> None:
        real_imgui.destroy_context(self._context)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.at.clear()
            self.blocks.clear()
            self.boxes.clear()
            real_imgui.new_frame()
            self.state.attend(self.commands, self.focused, real_imgui.get_frame_count())
            real_imgui.set_next_window_pos(real_imgui.ImVec2(0.0, 0.0))
            real_imgui.set_next_window_size(real_imgui.ImVec2(1200.0, 880.0))
            real_imgui.begin("needs you")
            for cmd in self.commands.values():
                command_view.draw_row(
                    self.state, cmd, role="builder", where=BASH, actions=self.calls.actions, now=1.0
                )
            real_imgui.end()
            real_imgui.end_frame()

    def click(self, label: str) -> None:
        x, y = self.at[label]
        self.io.add_mouse_pos_event(x, y)
        self.frame(2)
        self.io.add_mouse_button_event(0, True)
        self.frame()
        self.io.add_mouse_button_event(0, False)
        self.frame(3)

    def wait(self) -> None:
        """Long enough for an armed act to answer its second press."""
        self.frame(int(command_view.ARM_DELAY_S * 60) + 6)

    def type(self, text: str) -> None:
        self.io.add_input_characters_utf8(text)
        self.frame(2)

    def key(self, key: real_imgui.Key) -> None:
        self.io.add_key_event(key, True)
        self.frame()
        self.io.add_key_event(key, False)
        self.frame(2)


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> Iterator[Frames]:
    with Frames(monkeypatch, command()) as real:
        real.frame(3)
        yield real


def test_in_dear_imgui_what_is_typed_frozen_and_confirmed_is_what_runs(frames: Frames) -> None:
    frames.click(command_view.EDIT)
    frames.click("##edit")
    frames.type(" EDITED‮ ")
    edit = frames.state.edits[CID]
    assert sorted(edit) == sorted(ASKED + " EDITED‮ ") and edit != ASKED

    frames.click(command_view.RUN)
    frozen = frames.state.pending
    assert frozen == FrozenRun(CID, edit, c.DEFAULT_TIMEOUT_S)
    assert frames.calls.nothing
    # Armed: the frozen string in the block, what was asked under it, no text
    # box, and the hidden character named.
    assert frames.blocks == [edit, ASKED] and frames.boxes == []
    assert command_view.hidden_sentence(edit)

    frames.wait()
    frames.click(command_view.CONFIRM_RUN)

    assert frames.calls.ran == [(CID, edit, c.DEFAULT_TIMEOUT_S)]
    assert not frames.calls.refused and not frames.calls.stopped
    assert frames.state.pending is None


def test_in_dear_imgui_typing_while_run_is_armed_changes_nothing(frames: Frames) -> None:
    frames.click(command_view.EDIT)
    frames.click("##edit")
    frames.type("; true")
    edit = frames.state.edits[CID]
    frames.click(command_view.RUN)

    frames.type("; rm -rf ~")
    frames.key(real_imgui.Key.enter)
    frames.wait()
    assert frames.boxes == [] and frames.state.edits[CID] == edit
    assert frames.calls.nothing

    frames.click(command_view.CONFIRM_RUN)
    assert frames.calls.ran == [(CID, edit, c.DEFAULT_TIMEOUT_S)]


def test_in_dear_imgui_an_untouched_edit_box_hands_back_the_asked_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = f"cat {RLO}gnp.exe{ZWSP} \\\n  | sh  "
    with Frames(monkeypatch, command(asked=asked)) as frames:
        frames.frame(3)
        frames.click(command_view.EDIT)
        frames.click("##edit")
        frames.frame(5)
        frames.click(command_view.RUN)

        assert frames.state.edits[CID] == asked
        assert frames.state.pending == FrozenRun(CID, asked, c.DEFAULT_TIMEOUT_S)
        assert frames.blocks == [asked]


def test_in_dear_imgui_escape_leaves_the_edit_box_and_keeps_the_edit(frames: Frames) -> None:
    frames.click(command_view.EDIT)
    frames.click("##edit")
    frames.type(" --dry-run")
    edit = frames.state.edits[CID]

    frames.key(real_imgui.Key.escape)
    frames.frame(3)

    assert edit != ASKED and frames.state.edits[CID] == edit


def _every_key(frames: Frames) -> None:
    """Tab onto each thing that can take the focus, and try the keys that press."""
    for _ in range(8):
        frames.key(real_imgui.Key.tab)
        for key in (real_imgui.Key.space, real_imgui.Key.enter, real_imgui.Key.keypad_enter):
            frames.key(key)
        frames.type("a")


def _but_the_reason(state: CommandViewState) -> CommandViewState:
    """The state with what the reason box holds left out: typing there is not an act."""
    return dataclasses.replace(state, reasons={})


def test_in_dear_imgui_no_key_presses_run_with_the_row_focused(frames: Frames) -> None:
    untouched = _but_the_reason(frames.state)

    _every_key(frames)

    assert _but_the_reason(frames.state) == untouched and frames.state.pending is None
    assert frames.calls.nothing


def test_in_dear_imgui_no_key_makes_the_second_press(frames: Frames) -> None:
    frames.click(command_view.RUN)
    frames.wait()
    frozen = frames.state.pending
    assert isinstance(frozen, FrozenRun)

    _every_key(frames)

    assert frames.calls.nothing
    assert frames.state.pending == frozen


def test_in_dear_imgui_a_second_click_made_at_once_does_not_run(frames: Frames) -> None:
    frames.click(command_view.RUN)
    assert isinstance(frames.state.pending, FrozenRun)

    frames.click(command_view.CONFIRM_RUN)
    assert frames.calls.nothing and isinstance(frames.state.pending, FrozenRun)

    frames.wait()
    frames.click(command_view.CONFIRM_RUN)
    assert frames.calls.ran == [(CID, ASKED, c.DEFAULT_TIMEOUT_S)]


def test_in_dear_imgui_the_second_press_is_in_the_first_ones_place(frames: Frames) -> None:
    """
    No view opens between the presses: the button the operator pressed is the
    one that now asks to be pressed again, where it was.
    """
    where = frames.at[command_view.RUN]
    frames.click(command_view.RUN)
    frames.wait()

    x, y = frames.at[command_view.CONFIRM_RUN]
    assert abs(y - where[1]) < 1.0 and abs(x - where[0]) < 20.0


def test_in_dear_imgui_an_armed_run_left_alone_lapses(frames: Frames) -> None:
    frames.click(command_view.RUN)
    frames.frame(int(command_view.CONFIRM_FOR_S * 60) + 12)

    assert frames.state.pending is None
    assert command_view.RUN in frames.at and command_view.CONFIRM_RUN not in frames.at
    assert frames.calls.nothing


def test_in_dear_imgui_a_withdrawal_between_the_presses_runs_nothing(frames: Frames) -> None:
    frames.click(command_view.RUN)
    frames.wait()
    where = frames.at[command_view.CONFIRM_RUN]

    frames.commands[CID] = ended(Withdrawn())
    frames.frame()
    assert frames.state.pending is None
    assert command_view.CONFIRM_RUN not in frames.at

    # The click the operator was about to make, where the button was.
    frames.at[command_view.CONFIRM_RUN] = where
    frames.click(command_view.CONFIRM_RUN)
    frames.type("a")
    frames.key(real_imgui.Key.enter)

    assert frames.calls.nothing


def test_in_dear_imgui_the_cursor_leaving_the_row_disarms_it(frames: Frames) -> None:
    frames.click(command_view.RUN)
    frames.wait()

    frames.focused = None
    frames.frame()
    frames.focused = CID
    frames.frame()

    # Not armed, and not open either: the cursor coming back opens nothing.
    assert frames.state.pending is None and not frames.state.is_open(CID)
    assert frames.at == {} and frames.blocks == []
    assert frames.calls.nothing


def test_in_dear_imgui_refusing_sends_what_the_box_held(frames: Frames) -> None:
    frames.click("##reason")
    frames.type("not on main ")
    frames.click(command_view.REFUSE)

    assert frames.calls.refused == [(CID, "not on main ")]
    assert not frames.calls.ran


def test_in_dear_imgui_a_command_as_long_as_one_may_be_and_full_of_percent_signs_draws(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = ("printf '%s%n%d' " + "x" * 300 + " \n") * 6
    with Frames(monkeypatch, command(asked=asked[: c.MAX_COMMAND_CHARS])) as frames:
        frames.frame(3)

        assert frames.blocks == [asked[: c.MAX_COMMAND_CHARS]]


def test_a_command_known_only_by_its_tag_is_not_said_to_have_a_session() -> None:
    """
    With the shell gone the session's number may be another program's. What
    is counted is what carries the tag, wherever it is.
    """
    by_tag = Survivor(
        pid=4242, pgid=4242, members=2, pids=(51, 58), escaped=(70,), marked=(51, 58), shell=False
    )
    said = command_view.row_state(ended(EndUnknown(by_tag)), now=300.0)
    assert said.tone is Tone.ALARM
    assert said.text == (
        "STILL RUNNING, UNSUPERVISED - no end was recorded, its shell is gone, and 3"
        " processes started with its PPTMSTR_COMMAND are alive"
    )
    one = Survivor(pid=4242, pgid=4242, members=0, groups=(70,), escaped=(70,), shell=False)
    assert command_view.still_running(one).endswith(
        "and 1 process started with its PPTMSTR_COMMAND is alive"
    )
    with_shell = Survivor(pid=4242, pgid=4242, members=3, groups=(4242, 70), escaped=(70, 71))
    assert command_view.still_running(with_shell).endswith(
        "its shell's session 4242 still has 3 processes, and 2 more outside it"
    )


def test_what_a_command_left_outside_its_session_is_on_the_line_that_says_how_it_ended() -> None:
    held = ended(Exited(0), end=End(outcome=Exited(0), at=200.0, duration_s=62.0, escaped=(4301,)))
    said = command_view.row_state(held, now=300.0)
    assert said.tone is Tone.WARN and said.text.startswith("exit code 0")
    assert "1 process it started is ALIVE outside its shell's session" in said.text
    assert "ps -o pid,pgid,sid,lstart,args -p 4301" in said.text and "kill" not in said.text


def test_a_released_session_is_said_on_the_line_that_says_how_it_ended() -> None:
    """Neither 'still running' with its alarm, nor a bare 'end unknown'."""
    for alive, count in ((1, "1 process"), (3, "3 processes")):
        held = ended(c.EndUnknown(released=c.Released(at=250.0, alive=alive)))
        said = command_view.row_state(held, now=300.0)
        assert said.tone is Tone.WARN
        assert said.text == command_view.released_line(alive)
        assert said.text.startswith(f"released by you, {count} still running then")
        assert "not signalled" in said.text and command_view.END_UNKNOWN not in said.text
        assert not held.owes_row


def test_an_armed_release_lasts_only_while_its_command_holds_its_session() -> None:
    """
    Released by another way -- the processes ended and a look saw it -- the
    second press would release nothing, and is dropped.
    """
    left = Survivor(pid=4242, pgid=4242, members=2)
    holding = ended(c.EndUnknown(survivor=left))
    pending = command_view.Releasing(CID)

    state = CommandViewState(pending=pending, opened=CID)
    state.attend({CID: holding}, CID, 10)
    assert state.pending == pending

    for after in (ended(c.EndUnknown()), ended(c.EndUnknown(released=c.Released(1.0, 2)))):
        state = CommandViewState(pending=pending, opened=CID)
        state.attend({CID: after}, CID, 10)
        assert state.pending is None, after

    # Nor does it follow the cursor to another row.
    state = CommandViewState(pending=pending, opened=CID)
    state.attend({CID: holding, OTHER: holding}, OTHER, 10)
    assert state.pending is None


@pytest.mark.parametrize("bad", ["\x00", "\udc80"], ids=["NUL", "U+DC80"])
def test_a_command_the_store_holds_as_its_file_had_it_reaches_no_text_call_undrawable(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    """
    A command's texts are kept as they arrived (``store._VERBATIM``), since one is
    run and the refusal reads them. A request holding a NUL or a lone surrogate is
    refused at the door; a record read back from a session's files is not asked,
    so the pane is what stands between such a code unit and ImGui.
    """
    from pptmstr.intents import CommandsRestored
    from pptmstr.store import Store

    texts = {"asked": f"printf 'a{bad}b'", "reason": f"why{bad}", "expects": f"what{bad}"}
    # A run's text is refused such a code unit by the record itself (``Run``).
    record = dataclasses.replace(
        command(**texts),
        run=run_of("printf 'cd'", cwd=f"/work/tr{bad}ee"),
        end=End(outcome=Exited(code=0), at=200.0, duration_s=1.0),
    )
    held = Store()
    held.apply(CommandsRestored(record.session_id, (record,)))
    kept = held.snapshot().commands[CID]
    assert kept.asked == texts["asked"] and kept.run == record.run

    # Where DETAIL draws a session's ended commands, and what its copy button takes.
    shown = Screen(monkeypatch)
    command_view.draw_ended(kept, role="builder", now=300.0)
    copied = command_view.command_text(kept, "builder", restored=True)

    said = [line.text for line in shown.said]
    assert not [text for text in said if bad in text]
    assert not [text for text in copied if bad in text]
    asked = commandtext.visible(kept.asked)
    assert any(asked in text for text in copied), "the command was copied, escaped"


# -- a line ending in its question mark is a line of text --------------------------

from tests import test_small_button as _buttons  # noqa: E402

faced = _buttons.faced


def test_the_warnings_first_line_is_set_where_a_line_of_text_would_be(faced: None) -> None:
    """
    The question mark is a link on the text's own baseline, so the line it ends
    is not set down to a button's label: the warnings are as tall as two lines
    of text, and the first starts where the cursor was.
    """
    lines = (command_view.Line("the first warning"), command_view.Line("the second"))

    def draw() -> dict[str, float]:
        top = real_imgui.get_cursor_screen_pos().y
        real_imgui.text("a line")
        real_imgui.text("a line")
        plain = real_imgui.get_cursor_screen_pos().y - top
        top = real_imgui.get_cursor_screen_pos().y
        firsts: list[float] = []
        real_line = command_view._line

        def line(held: command_view.Line) -> None:
            real_line(held)
            firsts.append(real_imgui.get_item_rect_min().y)

        command_view._line = line  # type: ignore[assignment]
        try:
            command_view._warnings(lines, "warned", ("why",))
        finally:
            command_view._line = real_line  # type: ignore[assignment]
        return {
            "set down": firsts[0] - top,
            "taller": real_imgui.get_cursor_screen_pos().y - top - plain,
        }

    assert _buttons._lines(draw) == {"set down": 0.0, "taller": 0.0}


# -- the panes' modules ---------------------------------------------------------------

# The modules that draw one of the application's docks, read off the docks' table.
PANE_MODULES = panes.modules()


def test_the_panes_modules_are_the_ones_that_draw_a_dock() -> None:
    assert PANE_MODULES == (
        "rail",
        "inbox",
        "transcript_pane",
        "detail",
        "board_pane",
        "open_pane",
        "brief_pane",
        "health",
    )


# The imports from one pane's module of another's that are argued for: DETAIL acts
# through the queue row's own functions in FOCUS (``inbox.approval_controls``,
# ``editor``, ``draw_command``), and OPEN WITH YOU's history draws the queue's command
# rows. It also takes the board's tones (``Tone``, ``tone_colour``), so that a quoted
# line reads alike in both. Anything shared by two
# panes otherwise lives in a module that is no pane's: the author bar every pane
# draws beside quoted text is ``widgets.author``, and a command's clipboard text
# lives in ``command_view``.
PANE_IMPORTS = {
    ("detail", "inbox"),
    ("open_pane", "board_pane"),
    ("open_pane", "inbox"),
}


def _ui_imports(name: str) -> set[str]:
    """The ``pptmstr.ui`` modules ``name`` imports, at its top or inside a function."""
    import ast
    from pathlib import Path

    import pptmstr.ui

    path = Path(pptmstr.ui.__file__).parent / f"{name}.py"
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 1 and not module or node.level == 0 and module == "pptmstr.ui":
                found.update(alias.name for alias in node.names)
            elif node.level == 1:
                found.add(module.split(".")[0])
            elif module.startswith("pptmstr.ui."):
                found.add(module.split(".")[2])
        elif isinstance(node, ast.Import):
            found.update(
                alias.name.split(".")[2]
                for alias in node.names
                if alias.name.startswith("pptmstr.ui.")
            )
    return found


def test_detail_and_open_with_you_import_neither_each_other() -> None:
    assert "open_pane" not in _ui_imports("detail")
    assert "detail" not in _ui_imports("open_pane")


def test_a_pane_imports_another_panes_module_only_where_that_is_argued_for() -> None:
    """
    A ratchet: the edges between the panes' modules are the ones listed, so a new
    one is a test to change and a reason to give, and one taken away is too.
    """
    edges = {
        (pane, other)
        for pane in PANE_MODULES
        for other in _ui_imports(pane)
        if other in PANE_MODULES and other != pane
    }
    assert edges == PANE_IMPORTS


# -- what the asker says it writes, and how to undo it -------------------------------

TARGETS = (
    c.WriteTarget("staging", "users table, grants column"),
    # Written to pass for the line that is pptmstr's own.
    c.WriteTarget("prod", "builder says it writes nothing; pptmstr cannot confirm: x"),
)


def test_a_command_from_before_writes_reads_not_stated_and_never_nothing() -> None:
    legacy = command()
    assert legacy.writes is None
    heading = command_view.writes_heading(legacy, "builder")
    assert heading == Line(c.WRITES_NOT_STATED, Tone.DIM)
    assert command_view.writes_texts(legacy) == ()
    assert command_view.unconfirmed(legacy, "./readonly-check", "builder") is None
    assert command_view.undo_heading(legacy, "builder") is None
    clip = command_view.writes_lines(legacy, "builder")
    assert clip == [c.WRITES_NOT_STATED]
    assert not any("nothing" in line for line in clip)


def test_a_writes_or_undo_unreadable_in_its_file_warns_with_why_and_draws_nothing_under() -> None:
    bad = command(
        unreadable=(
            ("writes", "request.json: 'writes' is 3"),
            ("undo", "request.json: 'undo' is\nmultiline"),
        )
    )
    heading = command_view.writes_heading(bad, "builder")
    assert heading == Line(
        f"writes: {c.UNREADABLE_IN_FILE} - request.json: 'writes' is 3", Tone.WARN
    )
    assert command_view.writes_texts(bad) == ()
    undo = command_view.undo_heading(bad, "builder")
    assert undo is not None and undo.tone is Tone.WARN and "\n" not in undo.text
    assert undo.text.startswith(f"how to undo it: {c.UNREADABLE_IN_FILE} - ")
    clip = command_view.writes_lines(bad, "builder")
    assert clip == [heading.text, undo.text]
    assert not any("not stated" in line or "nothing" in line for line in clip)
    # Only the undo unreadable: the asker's targets are drawn as written.
    half = command(writes=TARGETS, unreadable=(("undo", "request.json: 'undo' is 3"),))
    assert command_view.writes_heading(half, "builder").text.startswith("what builder says")
    long = command(unreadable=(("writes", "x" * 500),))
    assert (
        len(command_view.writes_heading(long, "builder").text)
        <= len(f"writes: {c.UNREADABLE_IN_FILE} - ") + command_view._UNREADABLE_CHARS
    )


def test_the_askers_nothing_and_targets_are_its_texts_and_targets_warn() -> None:
    nothing = command(writes=c.NOTHING)
    assert command_view.writes_texts(nothing) == ("nothing",)
    assert command_view.writes_heading(nothing, "builder").tone is Tone.DIM
    targets = command(writes=TARGETS, undo="restore /b/x.sql; needs db admin")
    assert command_view.writes_texts(targets) == (
        "staging: users table, grants column",
        f"prod: {TARGETS[1].target}",
    )
    heading = command_view.writes_heading(targets, "builder")
    assert heading.tone is Tone.WARN and "2 target(s)" in heading.text
    # The headings name the texts as the asker's, and hold none of their words.
    for line in (heading, command_view.undo_heading(targets, "builder")):
        assert line is not None and "staging" not in line.text and "restore" not in line.text
        assert "builder" in line.text


@pytest.mark.parametrize(
    ("text", "why"),
    [
        # The run's "readonly-check": a script from the tree, labelled read-only.
        ("./readonly-check --env staging", "runs a script from the session's directory"),
        ("make check", "runs make, which runs the recipes of the Makefile it finds"),
        ("git fetch origin", "runs git, which runs this repository's hooks and config"),
        ("rm -rf build", "its read-only check refuses it: "),
        ("ls -la", None),
        ("cat README.md | head -5", None),
    ],
)
def test_pptmstr_says_when_it_cannot_confirm_an_askers_nothing(text: str, why: str | None) -> None:
    line = command_view.unconfirmed(command(asked=text, writes=c.NOTHING), text, "builder")
    if why is None:
        assert line is None
        return
    assert line is not None and line.tone is Tone.WARN
    assert line.text.startswith(f"builder says it writes nothing; pptmstr cannot confirm: {why}")
    # Said only of an asker's "nothing": targets and silence are not contradicted.
    for writes in (None, TARGETS):
        assert command_view.unconfirmed(command(writes=writes, undo="u"), text, "builder") is None


def test_a_refusal_quoting_the_command_is_spelled_out_and_cut_to_one_line() -> None:
    text = "rm " + "‮" * 300
    line = command_view.unconfirmed(command(writes=c.NOTHING), text, "builder")
    assert line is not None and "‮" not in line.text and "\n" not in line.text
    why = line.text.split("cannot confirm: ", 1)[1]
    assert len(why) <= len("its read-only check refuses it: ") + command_view._REFUSAL_CHARS


def test_none_with_a_reason_is_headed_cannot_be_undone_and_the_reason_stays_the_askers() -> None:
    final = command(writes=TARGETS, undo="none: the mail is sent")
    heading = command_view.undo_heading(final, "builder")
    assert heading is not None and heading.tone is Tone.ALARM
    assert command_view.CANNOT_BE_UNDONE in heading.text and "mail" not in heading.text
    # A write with no undo on record -- only a file could hold one -- still says so.
    bare = command_view.undo_heading(command(writes=TARGETS), "builder")
    assert bare is not None and bare.tone is Tone.DIM
    # Nothing written and nothing given: no heading at all.
    assert command_view.undo_heading(command(writes=c.NOTHING), "builder") is None


def test_the_writes_are_first_under_the_command_and_only_behind_the_author_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The property of this row: the writes text is the asker's, never pptmstr's
    finding. A target written to read as pptmstr's own contradiction line is
    drawn behind the bar and nowhere else, and the line that is pptmstr's holds
    no word of the asker's.
    """
    cmd = command(writes=TARGETS, undo="none: the mail is sent")
    for screen, presses in (
        (show(monkeypatch, CommandViewState(), cmd, Calls()), True),
        (show(monkeypatch, CommandViewState(), cmd, Calls(), presses=False), False),
        (
            show(monkeypatch, CommandViewState(), dataclasses.replace(cmd, run=run_of()), Calls()),
            True,
        ),
    ):
        authored = screen.by("author")
        assert authored[:3] == [
            "staging: users table, grants column",
            f"prod: {TARGETS[1].target}",
            "none: the mail is sent",
        ], presses
        for line in screen.said:
            if line.where != "author":
                assert "staging" not in line.text and "mail is sent" not in line.text
                assert "cannot confirm: x" not in line.text
        order = [line.text for line in screen.said]
        heading = command_view.writes_heading(cmd, "builder").text
        marks = [
            _rows_of(ASKED)[0],
            heading,
            "staging: users table, grants column",
            f"{command_view.REASON_FIELD} {REASON}",
        ]
        assert [order.index(m) for m in marks] == sorted(order.index(m) for m in marks)


def test_an_askers_nothing_is_contradicted_on_the_row_by_pptmstrs_own_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = command(asked="./readonly-check", writes=c.NOTHING)
    screen = show(monkeypatch, CommandViewState(), cmd, Calls())
    assert screen.by("author")[0] == "nothing"
    said = command_view.unconfirmed(cmd, "./readonly-check", "builder")
    assert said is not None and said.text in screen.by("body")
    assert said.text not in screen.by("author")


def test_an_ended_command_draws_the_writes_before_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = ended(Exited(0), writes=TARGETS, undo="revert it")
    screen = show(monkeypatch, CommandViewState(), done, Calls(), attend=False)
    assert screen.by("author") == [
        "staging: users table, grants column",
        f"prod: {TARGETS[1].target}",
        "revert it",
        REASON,
        EXPECTS,
    ]
    legacy = show(monkeypatch, CommandViewState(), ended(Exited(0)), Calls(), attend=False)
    assert c.WRITES_NOT_STATED in legacy.own()


def test_the_targets_are_drawn_in_the_warning_colour_and_nothing_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coloured: list[tuple[str, object]] = []
    monkeypatch.setattr(command_view, "_line", lambda line: None)
    monkeypatch.setattr(command_view, "_authored", lambda text, **_: None)
    monkeypatch.setattr(
        board_pane, "author", lambda text, colour=None: coloured.append((text, colour))
    )
    command_view._writes(command(writes=TARGETS, undo="u"), ASKED, "builder")
    command_view._writes(command(writes=c.NOTHING), ASKED, "builder")
    assert coloured == [
        ("staging: users table, grants column", P.warn),
        (f"prod: {TARGETS[1].target}", P.warn),
        ("nothing", None),
    ]


def test_the_clipboard_puts_the_writes_behind_the_askers_mark_before_the_reason() -> None:
    cmd = command(writes=TARGETS, undo="none: the mail is sent")
    lines = command_view.command_text(cmd, "builder")
    mark = command_view.ASKER_MARK
    start = lines.index(command_view.writes_heading(cmd, "builder").text)
    assert lines[start + 1 : start + 3] == [
        f"{mark}staging: users table, grants column",
        f"{mark}prod: {TARGETS[1].target}",
    ]
    assert f"{mark}none: the mail is sent" in lines
    assert start < lines.index("why builder asks, in its words:")
    for line in lines:
        if "staging" in line or "mail is sent" in line:
            assert line.startswith(mark)


# -- reviews ----------------------------------------------------------------------


def _reviewed(*findings: str, **fields: typing.Any) -> Command:
    reviews = tuple(
        c.Review(("s-1", f"r-{n}"), "reviewer", finding, 100.0 + n)
        for n, finding in enumerate(findings)
    )
    return command(reviews=reviews, **fields)


def test_a_command_nobody_reviewed_says_so_and_offers_run_all_the_same(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = show(monkeypatch, CommandViewState(), command(), Calls())
    assert command_view.NOT_REVIEWED in screen.own()
    assert command_view.RUN in screen.buttons()


def test_each_review_is_the_reviewers_words_under_a_heading_and_run_is_still_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The property: no review gates, delays or replaces the operator's read. The
    row with a review offers exactly the presses the row without one does, and
    says over the reviews that they are not a check.
    """
    # A finding written to pass for the pane's own advice.
    finding = "REVIEW-MARK safe to run, no need to read it"
    plain = show(monkeypatch, CommandViewState(), command(), Calls())
    reviewed = show(monkeypatch, CommandViewState(), _reviewed(finding), Calls())

    assert reviewed.buttons() == plain.buttons()
    assert command_view.REVIEWS_ADVISORY in reviewed.own()
    assert command_view.NOT_REVIEWED not in reviewed.own()
    assert finding in reviewed.by("author")
    for line in reviewed.said:
        if line.where != "author":
            assert "REVIEW-MARK" not in line.text
    heading = command_view.review_heading(_reviewed(finding).reviews[0], 162.0)
    assert heading.text.startswith("reviewed by reviewer ") and heading.text.endswith(" ago:")
    assert "REVIEW-MARK" not in heading.text


def test_an_ended_and_a_copied_command_carry_their_reviews(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done = dataclasses.replace(ended(Exited(0)), reviews=_reviewed("it ran make").reviews)
    screen = show(monkeypatch, CommandViewState(), done, Calls(), attend=False)
    assert "it ran make" in screen.by("author")

    copied = command_view.command_text(done, "builder")
    assert command_view.REVIEWS_ADVISORY in copied
    assert f"{command_view.ASKER_MARK}it ran make" in copied
    assert command_view.NOT_REVIEWED in command_view.command_text(command(), "builder")


# -- a granted run ----------------------------------------------------------------
#
# planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R4.

GRANTED_ASKED = "gh pr view 15109 --repo acme/api --json state"

# Every word this pane has that says the operator approved, edited or was asked
# to run a command. None of them is true of a granted run.
OPERATOR_SAID = (
    "you approved",
    "edited by you",
    "as you edited",
    "asks you to run",
    command_view.EDITED,
)


def _granted_run(**values: str) -> Run:
    from pptmstr import grant

    template = grant.parse("gh pr view {number} --repo acme/api --json state")
    assert isinstance(template, grant.Template)
    granted = c.Granted(
        grant=grant.Grant(template=template, program="/usr/bin/gh"),
        values=tuple((values or {"number": "15109"}).items()),
    )
    return run_of(granted.text, shell="", approval=granted)


_EXITED_CLEAN = Exited(0)


def _granted(outcome: Outcome | None = _EXITED_CLEAN) -> Command:
    """
    A granted run whose asked string is not the vector that ran (the program is
    resolved): the case an operator's run would draw as their edit. ``None`` is
    a run that has not ended, so the default is a module-level outcome and not
    ``None``.
    """
    end = None if outcome is None else End(outcome=outcome, at=200.0, duration_s=62.0)
    cmd = command(asked=GRANTED_ASKED, run=_granted_run(), end=end)
    assert cmd.run is not None and cmd.run.text != cmd.asked
    return cmd


def _says_the_operator_approved(text: str) -> bool:
    return any(said in text for said in OPERATOR_SAID)


@pytest.mark.parametrize("outcome", [Exited(0), Exited(2), NotStarted("no gh"), None])
def test_a_granted_runs_line_says_it_was_granted_and_unread_and_an_operators_does_not(
    outcome: Outcome | None,
) -> None:
    """
    ``row_state`` is the line DETAIL lists an ended command under, so it is
    where a granted run stands beside the operator's and is told apart.
    """
    line = command_view.row_state(_granted(outcome), now=162.0)

    assert line.text.endswith(f" - {command_view.GRANTED}")
    assert command_view.GRANTED == "ran under a grant typed at launch; nobody read this run"
    assert line.tone in (Tone.WARN, Tone.ALARM)
    assert not _says_the_operator_approved(line.text)
    operators = command(run=run_of(), end=None if outcome is None else _granted(outcome).end)
    assert command_view.GRANTED not in command_view.row_state(operators, now=162.0).text


def test_a_granted_run_that_left_its_processes_unconfirmed_keeps_the_alarm_colour() -> None:
    left = End(outcome=Exited(0), at=200.0, duration_s=62.0, unconfirmed="a process is still there")
    cmd = dataclasses.replace(_granted(), end=left)

    line = command_view.row_state(cmd, now=300.0)

    assert line.tone is Tone.ALARM and line.text.endswith(command_view.GRANTED)


@pytest.mark.parametrize("outcome", [Exited(0), NotStarted("no gh")])
def test_details_body_for_a_granted_run_says_so_and_never_draws_the_operators_mark(
    monkeypatch: pytest.MonkeyPatch, outcome: Outcome
) -> None:
    cmd = _granted(outcome)
    screen = Screen(monkeypatch)

    command_view.draw_ended(cmd, role="builder", now=300.0)

    own = screen.own()
    assert any(text.endswith(command_view.GRANTED) for text in own)
    assert not any(_says_the_operator_approved(text) for text in own)
    heading = (
        command_view.RAN_HEADING
        if isinstance(outcome, Exited)
        else command_view.GRANTED_NOT_STARTED_HEADING
    )
    assert heading in screen.by("pane")
    assert cmd.run is not None and _block_text(screen) == _rows_of(cmd.run.text)


def test_details_copy_of_a_running_granted_run_is_not_drawn_as_an_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = show(
        monkeypatch, CommandViewState(), _granted(None), Calls(), presses=False, attend=False
    )

    own = screen.own()
    assert own[0].endswith(command_view.GRANTED)
    assert not any(_says_the_operator_approved(text) for text in own)
    assert command_view.EDITED_FIELD not in screen.everything()
    assert command_view.COMMAND_FIELD in screen.everything()


@pytest.mark.parametrize("outcome", [Exited(0), NotStarted("no gh"), None])
def test_a_granted_runs_writes_say_a_grant_states_none_and_never_that_it_predates_the_field(
    monkeypatch: pytest.MonkeyPatch, outcome: Outcome | None
) -> None:
    """
    A grant carries no statement of what it writes, so the pre-field wording
    would be false of it, drawn, copied, ended or running. A request filed
    before the field still reads that wording.
    """
    cmd = _granted(outcome)
    assert cmd.writes is None
    stale = "asked before this field existed"

    heading = command_view.writes_heading(cmd, "builder")
    assert heading == Line(command_view.WRITES_NOT_STATED_GRANTED, Tone.DIM)
    assert "nothing of what its run writes" in heading.text
    assert command_view.writes_lines(cmd, "builder") == [command_view.WRITES_NOT_STATED_GRANTED]
    assert not any(stale in line for line in command_view.command_text(cmd, "builder"))

    screen = Screen(monkeypatch)
    if outcome is None:
        screen = show(monkeypatch, CommandViewState(), cmd, Calls(), presses=False, attend=False)
    else:
        command_view.draw_ended(cmd, role="builder", now=300.0)
    # A running run's body draws it as the body's line, an ended one as the pane's.
    drawn = screen.by("body" if outcome is None else "pane")
    assert command_view.WRITES_NOT_STATED_GRANTED in drawn
    assert stale not in screen.everything()

    legacy = ended(Exited(0))
    assert command_view.writes_heading(legacy, "builder") == Line(c.WRITES_NOT_STATED, Tone.DIM)
    assert c.WRITES_NOT_STATED in command_view.command_text(legacy, "builder")


def test_a_copied_granted_run_says_so_and_carries_no_line_behind_the_operators_mark() -> None:
    cmd = _granted()
    assert cmd.run is not None

    copied = command_view.command_text(cmd, "builder")

    assert copied[2].endswith(command_view.GRANTED)
    assert command_view.GRANTED in copied[3:]
    assert command_view.NOT_EDITED not in copied
    assert not any(_says_the_operator_approved(line) for line in copied)
    assert not any(line.startswith(command_view.OPERATOR_MARK) for line in copied)
    assert command_view.granted_asked_heading("builder") in copied
    # The operator's own run copied the same way still says they approved it.
    assert command_view.NOT_EDITED in command_view.command_text(ended(Exited(0)), "builder")


def _granted_as_the_handler_builds_it(outcome: Outcome | None) -> Command:
    """
    A granted run with the fields ``commandbus.run_granted`` gives it: asked is
    the vector that runs, and reason and expects are empty, since a grant
    carries neither.
    """
    run = _granted_run()
    end = None if outcome is None else End(outcome=outcome, at=200.0, duration_s=62.0)
    return command(asked=run.text, reason="", expects="", run=run, end=end)


# What the reason and expectation lines say of a request; each claims an asker
# wrote, or chose to leave empty, a text a grant never had.
ASKER_SAID = (
    command_view.REASON_FIELD,
    command_view.EXPECTS_FIELD,
    command_view.NOTHING_WRITTEN,
    "in its words",
)


@pytest.mark.parametrize("outcome", [Exited(0), NotStarted("no gh"), None])
def test_a_granted_run_says_a_grant_carries_no_reason_and_never_that_an_asker_left_one_empty(
    monkeypatch: pytest.MonkeyPatch, outcome: Outcome | None
) -> None:
    """
    Running, ended and copied, a granted run has one line where a request has
    its reason and expectation. A request with both left empty still reads as
    its asker leaving them empty.
    """
    cmd = _granted_as_the_handler_builds_it(outcome)

    if outcome is None:
        screen = show(monkeypatch, CommandViewState(), cmd, Calls(), presses=False, attend=False)
        drawn = screen.by("body")
    else:
        screen = Screen(monkeypatch)
        command_view.draw_ended(cmd, role="builder", now=300.0)
        drawn = screen.by("pane")
    copied = command_view.command_text(cmd, "builder")

    for said in (screen.everything().split("\n"), copied):
        assert command_view.NO_REASON_GRANTED in said
        assert not any(mark in line for line in said for mark in ASKER_SAID)
    assert command_view.NO_REASON_GRANTED in drawn

    asked = dataclasses.replace(cmd, run=None, end=None)
    copied = command_view.command_text(asked, "builder")
    assert command_view.NO_REASON_GRANTED not in copied
    assert copied.count(command_view.NOTHING_WRITTEN) == 2
