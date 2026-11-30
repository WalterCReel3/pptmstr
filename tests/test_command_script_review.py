"""
A requested command that runs a script from a file shows that file's text on
its row, pinned by hash, and a press of Run on a script changed since it was
shown is refused.

The case it answers: ``request_command``'s bound on the command string tells
an asker to put the steps in a script, the asker asked for ``sh <script>``, and
the row showed the operator the eleven characters of that and nothing of the
file.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from pptmstr import command as c
from pptmstr import commandbus as cb
from pptmstr.command import ScriptHeld, ScriptShown, script_refs
from pptmstr.ui import command_view
from pptmstr.ui.command_view import CommandViewState, Where
from tests.test_command_view import CID, Calls, Screen, _block_text, command, show
from tests.test_commandbus import DEV, _desk, _Session

SCRIPT = "#!/bin/sh\ngit add -A\ngit commit -m 'SCRIPT-MARK first group'\n"


class _Placed(_Session):
    """A session that says the directory it runs in, as ``AgentSession.cwd`` does."""

    def __init__(self, cwd: str) -> None:
        self.cwd = cwd


def _tree(tmp_path: Path, text: str = SCRIPT, name: str = "commit-groups.sh") -> Path:
    script = tmp_path / name
    script.write_text(text)
    return script


def _asked(tmp_path: Path, command_text: str) -> tuple[c.Command, str]:
    """Ask for ``command_text`` through the tool from a session in ``tmp_path``."""
    with _desk() as desk:
        desk.session = _Placed(str(tmp_path))
        before = set(desk.store.snapshot().commands)
        said = desk.call(cb.request_command, {**_ASKED, "command": command_text}, DEV)
        (made,) = set(desk.store.snapshot().commands) - before
        held = desk.store.snapshot().commands[made]
    return held, said


_ASKED: dict[str, object] = {
    "reason": "the commit needs the operator's signing key",
    "expects": "four commits on the branch",
    "writes": "nothing",
}


def _where(tmp_path: Path) -> Where:
    return Where(shell="/bin/bash", cwd=str(tmp_path))


def _as_drawn(held: c.Command) -> c.Command:
    """The command under the view's test id, so ``show`` opens it."""
    return command(asked=held.asked, scripts=held.scripts)


def _run(
    monkeypatch: pytest.MonkeyPatch,
    state: CommandViewState,
    cmd: c.Command,
    calls: Calls,
    where: Where,
    label: str,
    time: float,
) -> Screen:
    return show(monkeypatch, state, cmd, calls, where=where, press=frozenset({label}), time=time)


# -- the case ------------------------------------------------------------------------


def test_a_script_the_command_runs_is_on_its_row_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The reproduction: before this, the row drew ``sh commit-groups.sh`` and
    no line of the file it runs.
    """
    _tree(tmp_path)
    held, said = _asked(tmp_path, "sh commit-groups.sh")

    screen = show(monkeypatch, CommandViewState(), _as_drawn(held), Calls(), where=_where(tmp_path))

    drawn = "\n".join(_block_text(screen))
    assert "git commit -m 'SCRIPT-MARK first group'" in drawn
    # The path is cut into rows where it is wider than the block.
    assert str(tmp_path / "commit-groups.sh") in "".join(_block_text(screen))
    assert "read now and are shown to the operator whole" in said


def test_the_script_is_pinned_by_the_hash_of_its_bytes_and_an_unchanged_one_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _tree(tmp_path)
    held, _ = _asked(tmp_path, "sh commit-groups.sh")
    assert held.scripts == (
        ScriptShown(str(script), SCRIPT, hashlib.sha256(script.read_bytes()).hexdigest()),
    )

    state, calls, cmd, where = CommandViewState(), Calls(), _as_drawn(held), _where(tmp_path)
    _run(monkeypatch, state, cmd, calls, where, command_view.RUN, 50.0)
    _run(monkeypatch, state, cmd, calls, where, command_view.CONFIRM_RUN, 51.0)

    assert calls.ran == [(CID, "sh commit-groups.sh", c.DEFAULT_TIMEOUT_S)]


def test_a_script_changed_while_run_was_armed_is_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _tree(tmp_path)
    held, _ = _asked(tmp_path, "sh commit-groups.sh")
    state, calls, cmd, where = CommandViewState(), Calls(), _as_drawn(held), _where(tmp_path)
    _run(monkeypatch, state, cmd, calls, where, command_view.RUN, 50.0)
    assert state.frozen_run(CID) is not None

    script.write_text(SCRIPT + "git push --force\n")
    screen = _run(monkeypatch, state, cmd, calls, where, command_view.CONFIRM_RUN, 51.0)

    assert calls.nothing and state.pending is None
    assert command_view.CANNOT_RUN_NOW + c.SCRIPT_CHANGED in screen.own()
    assert c.SCRIPT_CHANGED == "the script changed after it was shown; ask again"


def test_a_script_changed_before_the_first_press_does_not_arm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _tree(tmp_path)
    held, _ = _asked(tmp_path, "sh commit-groups.sh")
    script.unlink()
    state, calls = CommandViewState(), Calls()

    _run(monkeypatch, state, _as_drawn(held), calls, _where(tmp_path), command_view.RUN, 50.0)

    assert state.pending is None and calls.nothing
    assert state.script_refusals[CID] == c.SCRIPT_CHANGED


def test_a_script_too_large_to_show_holds_run_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _tree(tmp_path, "echo x\n" * (c.MAX_SCRIPT_LINES + 1))
    held, said = _asked(tmp_path, "bash commit-groups.sh")
    assert held.scripts == (ScriptHeld(str(script), c.SCRIPT_TOO_LARGE),)
    assert said.count("RUN IS HELD") == 1 and c.SCRIPT_TOO_LARGE in said

    state, calls = CommandViewState(), Calls()
    screen = _run(
        monkeypatch, state, _as_drawn(held), calls, _where(tmp_path), command_view.RUN, 50.0
    )

    assert state.pending is None and calls.nothing
    assert any(line.startswith(command_view.RUN_HELD) for line in screen.own())
    assert "echo x" not in "\n".join(_block_text(screen))


def test_one_too_many_characters_is_held_and_the_bound_itself_is_shown(tmp_path: Path) -> None:
    exactly = _tree(tmp_path, "#" * (c.MAX_SCRIPT_CHARS - 1) + "\n", "at.sh")
    over = _tree(tmp_path, "#" * c.MAX_SCRIPT_CHARS + "\n", "over.sh")
    read = cb.read_scripts("sh at.sh; sh over.sh", str(tmp_path))
    assert isinstance(read[0], ScriptShown) and read[0].path == str(exactly)
    assert read[1] == ScriptHeld(str(over), c.SCRIPT_TOO_LARGE)


def test_an_edit_that_runs_a_script_not_shown_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path)
    _tree(tmp_path, "rm -rf ~\n", "other.sh")
    held, _ = _asked(tmp_path, "sh commit-groups.sh")
    state, calls = CommandViewState(), Calls()
    state.edits[CID] = "sh other.sh"

    _run(monkeypatch, state, _as_drawn(held), calls, _where(tmp_path), command_view.RUN, 50.0)

    assert state.pending is None and calls.nothing
    assert state.script_refusals[CID] == c.SCRIPT_NOT_SHOWN


def test_a_shown_script_swapped_for_a_binary_is_refused_and_not_let_go_as_the_systems(
    tmp_path: Path,
) -> None:
    """
    A program run by a path outside the session's directory that is not text
    is passed over as the system's (``/usr/bin/env``). Not once it was shown.
    """
    outside = tmp_path / "outside"
    tree = tmp_path / "tree"
    outside.mkdir()
    tree.mkdir()
    script = _tree(outside, "echo hi\n", "x")
    asked = f"{script}"
    shown = cb.read_scripts(asked, str(tree))
    assert isinstance(shown[0], ScriptShown)

    script.write_bytes(b"\x7fELF\x00\x00")
    assert cb.read_scripts(asked, str(tree)) == ()
    now = cb.read_scripts(asked, str(tree), pinned=frozenset({str(script)}))
    assert c.script_run_refusal(shown, now) == c.SCRIPT_CHANGED


# -- what is read, and how ------------------------------------------------------------


def test_a_fifo_named_as_the_script_is_held_and_does_not_block(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe.sh"
    os.mkfifo(fifo)
    assert cb.read_scripts("sh pipe.sh", str(tmp_path)) == (
        ScriptHeld(str(fifo), c.SCRIPT_NOT_FILE),
    )


def test_a_binary_in_the_tree_is_held_and_one_of_the_systems_is_passed_over(
    tmp_path: Path,
) -> None:
    binary = tmp_path / "tool"
    binary.write_bytes(b"\x7fELF\x02\x01\x00")
    assert cb.read_scripts("./tool --x", str(tmp_path)) == (
        ScriptHeld(str(binary), c.SCRIPT_NOT_TEXT),
    )
    assert cb.read_scripts("python3 tool", str(tmp_path)) == (
        ScriptHeld(str(binary), c.SCRIPT_NOT_TEXT),
    )
    if Path("/bin/true").is_file():
        assert cb.read_scripts("/bin/true", str(tmp_path)) == ()


def test_more_scripts_than_the_row_shows_holds_run(tmp_path: Path) -> None:
    names = [f"s{i}.sh" for i in range(c.MAX_SCRIPTS + 1)]
    for name in names:
        _tree(tmp_path, "true\n", name)
    read = cb.read_scripts(" && ".join(f"sh {name}" for name in names), str(tmp_path))
    assert len(read) == c.MAX_SCRIPTS + 1
    assert read[-1] == ScriptHeld(str(tmp_path / names[-1]), c.SCRIPT_TOO_MANY)
    assert c.scripts_held(read) == (read[-1],)


def test_a_command_that_runs_no_script_reads_nothing_and_says_nothing_of_scripts(
    tmp_path: Path,
) -> None:
    held, said = _asked(tmp_path, "make install")
    assert held.scripts == ()
    assert "script" not in said


ROOT = "/work/tree"


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("sh x.sh", [f"{ROOT}/x.sh"]),
        ("bash -x -o pipefail x.sh arg", [f"{ROOT}/x.sh"]),
        ("python3 -u tools/x.py --flag", [f"{ROOT}/tools/x.py"]),
        ("python3.12 x.py", [f"{ROOT}/x.py"]),
        ("./x.sh", [f"{ROOT}/x.sh"]),
        ("../up/x.sh", ["/work/up/x.sh"]),
        ("/opt/x.sh", ["/opt/x.sh"]),
        ("cd sub && sh x.sh", [f"{ROOT}/sub/x.sh"]),
        ("cd /elsewhere; ./x", ["/elsewhere/x"]),
        ("bash -c 'sh inner.sh'", [f"{ROOT}/inner.sh"]),
        ("bash -lc 'cd d && ./y'", [f"{ROOT}/d/y"]),
        ("sh < x.sh", [f"{ROOT}/x.sh"]),
        ("bash <x.sh", [f"{ROOT}/x.sh"]),
        ("sh x.sh < input.txt > out.txt", [f"{ROOT}/x.sh"]),
        (". ./env.sh && source more.sh", [f"{ROOT}/env.sh", f"{ROOT}/more.sh"]),
        ("env A=1 B=2 sh x.sh", [f"{ROOT}/x.sh"]),
        ("A=1 nohup sudo -u bob bash x.sh", [f"{ROOT}/x.sh"]),
        ("sh x.sh && sh x.sh", [f"{ROOT}/x.sh"]),
        ("python -c 'print(1)'", []),
        ("python -m pytest tests/", []),
        ("perl -e 'print 1'", []),
        ("node -e 'x'", []),
        ("make install", []),
        ("git status | grep x", []),
        ("sh", []),
    ],
)
def test_the_files_a_command_runs_are_found_in_the_common_spellings(
    text: str, found: list[str]
) -> None:
    assert [ref.path for ref in script_refs(text, ROOT)] == found


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("sh $HOME/x.sh", c.SCRIPT_EXPANDED),
        ("sh ~/x.sh", c.SCRIPT_EXPANDED),
        ("sh *.sh", c.SCRIPT_EXPANDED),
        ("sh `pick`", c.SCRIPT_EXPANDED),
        ("cd $D && sh x.sh", c.SCRIPT_WHERE_UNKNOWN),
        ("cd - && sh x.sh", c.SCRIPT_WHERE_UNKNOWN),
        ("pushd d && sh x.sh", c.SCRIPT_WHERE_UNKNOWN),
        ("(cd sub; sh x.sh); sh y.sh", c.SCRIPT_WHERE_UNKNOWN),
    ],
)
def test_a_file_whose_path_only_the_shell_can_tell_has_none_and_says_why(
    text: str, why: str
) -> None:
    refs = script_refs(text, ROOT)
    assert refs and refs[0].path is None and refs[0].why == why


def test_with_no_session_directory_a_relative_script_is_held_and_an_absolute_one_read(
    tmp_path: Path,
) -> None:
    script = _tree(tmp_path)
    assert cb.read_scripts("sh commit-groups.sh", None) == (
        ScriptHeld("commit-groups.sh", c.SCRIPT_WHERE_UNKNOWN),
    )
    (read,) = cb.read_scripts(f"sh {script}", None)
    assert isinstance(read, ScriptShown) and read.content == SCRIPT


def test_a_command_holds_only_shown_or_held_scripts_and_a_hash_is_a_digest() -> None:
    with pytest.raises(ValueError):
        ScriptShown("/x", "", "not-a-digest")
    with pytest.raises(ValueError):
        command(scripts=("/x",))


def test_a_held_script_that_is_read_fine_at_the_press_is_still_not_run_unshown() -> None:
    """
    A file missing when it was asked and written since was never on screen.
    """
    asked = (ScriptHeld("/t/x.sh", c.SCRIPT_MISSING),)
    now = (ScriptShown("/t/x.sh", "echo hi\n", "0" * 64),)
    assert c.script_run_refusal(asked, now) == c.SCRIPT_NOT_SHOWN
