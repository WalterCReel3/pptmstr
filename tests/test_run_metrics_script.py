"""
``scripts/run_metrics.py``: a run's records found and read from a configuration
directory and a CLI directory built here, and the report written.

The property it is held to is the task's: it writes nothing under either
directory, and every record it cannot place is counted. The fixture plants one
of each kind of unplaceable record and the report's total is checked against
the sum, so a kind the script stopped counting changes the number. The rest is
the run's membership (R3), the files the operator supplies (R7), and that two
runs over the same records write the same bytes.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pptmstr import boardlog, commandfile, ids, sessionfile
from pptmstr.channels import facts
from pptmstr.channels.log import FileChannels
from pptmstr.command import Command
from pptmstr.journal import codec, files
from pptmstr.runmetrics import AUTHORED_PREFIX

ROOT = Path(__file__).resolve().parent.parent
A, B, C, D, E = "sess-a", "sess-b", "sess-c", "sess-d", "sess-e"
T0 = 1_790_000_000.0


def _load() -> ModuleType:
    name = "pptmstr_test_run_metrics"
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "run_metrics.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


rm = _load()


def _iso(at: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z")


def _link(
    channels: FileChannels, name: str, link_id: str, members: tuple[str, ...], at: float
) -> facts.LinkKey:
    key = facts.LinkKey(name, link_id)
    created = facts.LinkCreated(at=at, channel_id=link_id, members=members, charter="")
    assert channels.append(key, created).__class__.__name__ == "Appended"
    return key


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


# Unplaceable records the fixture plants, by where, so the total is a sum of
# named parts rather than a number to trust.
PLANTED = {
    "link log: unrecognised kind": 1,
    "board log A: unrecognised kind (runmetrics)": 1,
    "board log A: torn record and the one behind it": 2,
    "link messages: unrecognised kind (runmetrics)": 1,
    "commands A: entry that is not a command": 1,
    "commands A: unreadable command (runmetrics)": 1,
    "session.json C: not JSON": 1,
    "transcript A: not JSON + no timestamp (runmetrics)": 2,
    "PR export: row without a number": 1,
}


@pytest.fixture
def run(tmp_path: Path) -> tuple[Path, Path]:
    """
    A run of three sessions joined by two links (A-B, B-C), and an unrelated
    link (D-E), with one of each record the script cannot place.
    """
    config, claude = tmp_path / "config", tmp_path / "claude"
    sessions = config / "sessions"
    channels = FileChannels(config / "channels")

    ab = _link(channels, "ops", "l-ab", (A, B), T0)
    _link(channels, "ops2", "l-bc", (B, C), T0 + 10)
    _link(channels, "other", "l-de", (D, E), T0 + 20)
    # A kind this build does not define, in a link's own log.
    _write(
        config / "channels" / "ops" / "l-ab" / files.name(1),
        json.dumps({"kind": "link-from-the-future", "at": T0 + 1}) + "\n",
    )
    posted = facts.MessagePosted(
        at=T0 + 30,
        channel_id="l-ab",
        message_id="c-" + "1" * 12,
        sender=(A,),
        recipient=(B,),
        subject="q",
        body="?",
        basis=None,
        task_id=None,
        needs_answer=True,
        re=None,
        quiet=False,
    )
    assert channels.append(ab, posted).__class__.__name__ == "Appended"
    _write(
        config / "channels" / "ops" / "l-ab" / "messages" / files.name(1),
        json.dumps({"kind": "message-from-the-future", "at": T0 + 31}) + "\n",
    )

    board = sessionfile.board_dir(A, sessions)
    assert board is not None
    files.append(board, boardlog.Answered(at=T0 + 40, decision_id="d-1", answer="yes"))
    files.append(
        board,
        codec.Unrecognised(
            T0 + 41, "board-future", json.dumps({"kind": "board-future", "at": T0 + 41})
        ),
    )
    _write(board / files.name(2), '{"kind": "decision-answered", "at"')  # torn
    files.append(board, boardlog.Answered(at=T0 + 42, decision_id="d-2", answer="no"))

    asked = Command(
        id=ids.command(T0 + 50),
        asker=(A, None),
        asked="git status",
        reason="r",
        expects="e",
        asked_at=T0 + 50,
    )
    assert commandfile.write_request(asked, sessions).__class__.__name__ == "Written"
    commands = commandfile.commands_dir(A, sessions)
    assert commands is not None
    (commands / "not-a-command").mkdir()
    broken = commands / ids.command(T0 + 51)
    broken.mkdir()
    (broken / commandfile.REQUEST_NAME).write_text("{")

    assert (
        sessionfile.update(A, {"created_at": T0, "cwd": "/w"}, sessions).__class__.__name__
        == "Written"
    )
    _write(sessions / C / sessionfile.FILE_NAME, "not json")

    lines = [
        {"type": "user", "timestamp": _iso(T0 + 60), "uuid": "u1", "message": {"content": "go"}},
        {
            "type": "user",
            "timestamp": _iso(T0 + 61),
            "uuid": "u2",
            "message": {"content": AUTHORED_PREFIX + " wake"},
        },
        {
            "type": "system",
            "subtype": "compact_boundary",
            "timestamp": _iso(T0 + 70),
            "uuid": "s1",
            "compactMetadata": {"trigger": "auto"},
        },
        {
            "type": "assistant",
            "timestamp": _iso(T0 + 80),
            "uuid": "a1",
            "message": {"content": [{"type": "tool_use", "name": "Edit"}]},
        },
        {"type": "user", "uuid": "u3", "message": {"content": "no timestamp"}},
    ]
    text = "\n".join(json.dumps(x) for x in lines) + "\nnot json\n"
    _write(claude / "projects" / "-w" / f"{A}.jsonl", text)
    _write(
        claude / "projects" / "-w" / A / "subagents" / "agent-x1.jsonl",
        json.dumps(lines[2]) + "\n",
    )
    return config, claude


def _prs(tmp_path: Path) -> Path:
    path = tmp_path / "prs.json"
    path.write_text(
        json.dumps(
            [
                {"number": 7, "createdAt": _iso(T0), "mergedAt": _iso(T0 + 3600)},
                {"createdAt": _iso(T0)},
            ]
        )
    )
    return path


def _snapshot(*roots: Path) -> dict[str, tuple[int, int, bytes]]:
    seen: dict[str, tuple[int, int, bytes]] = {}
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            for n in dirnames + filenames:
                p = Path(dirpath) / n
                st = p.lstat()
                seen[str(p)] = (st.st_mode, st.st_mtime_ns, p.read_bytes() if p.is_file() else b"")
    return seen


def _main(config: Path, claude: Path, out: Path, *extra: str) -> int:
    return int(
        rm.main(
            [A, "--out", str(out), "--config-dir", str(config), "--claude-dir", str(claude), *extra]
        )
    )


# -- membership (R3) ------------------------------------------------------------


def _span(link_id: str, members: tuple[str, ...], at: float, closed: float | None = None) -> Any:
    return rm.LinkSpan(facts.LinkKey("n", link_id), members, at, closed)


def test_the_run_is_the_closure_of_link_members_from_the_named_session() -> None:
    links = [_span("1", (A, B), 0), _span("2", (B, C), 0), _span("3", (D, E), 0)]
    sessions, taken = rm.members([A], links)
    assert sessions == (A, B, C)
    assert [s.key.link_id for s in taken] == ["1", "2"]


def test_an_excluded_session_brings_nobody_in() -> None:
    links = [_span("1", (A, B), 0), _span("2", (B, C), 0)]
    assert rm.members([A], links, exclude=[B])[0] == (A,)
    assert rm.members([A, D], links)[0] == (A, B, C, D)


def test_given_a_window_a_link_counts_only_if_it_was_open_inside_it() -> None:
    links = [_span("1", (A, B), 0, closed=5), _span("2", (A, C), 50), _span("3", (A, D), 200)]
    assert rm.members([A], links, window=(10, 100))[0] == (A, C)
    assert rm.members([A], links, window=(0, 300))[0] == (A, B, C, D)


# -- the whole script -----------------------------------------------------------


def test_every_record_it_cannot_place_is_counted(run: tuple[Path, Path], tmp_path: Path) -> None:
    config, claude = run
    out = tmp_path / "report.txt"
    assert _main(config, claude, out, "--prs", f"o/r={_prs(tmp_path)}") == 0
    text = out.read_text()
    assert f"records not placed: {sum(PLANTED.values())}\n" in text, text
    assert "could not be listed" not in text


def test_it_writes_nothing_under_the_configuration_or_the_cli_directory(
    run: tuple[Path, Path], tmp_path: Path
) -> None:
    config, claude = run
    before = _snapshot(config, claude)
    assert _main(config, claude, tmp_path / "report.txt") == 0
    assert _snapshot(config, claude) == before


@pytest.mark.parametrize("under", ["config", "claude"])
def test_an_out_under_either_directory_is_refused_and_nothing_is_written(
    run: tuple[Path, Path], under: str
) -> None:
    config, claude = run
    out = (config if under == "config" else claude) / "sub" / "report.txt"
    before = _snapshot(config, claude)
    assert _main(config, claude, out) == 2
    assert _snapshot(config, claude) == before


def test_the_report_names_the_run_and_what_it_read(run: tuple[Path, Path], tmp_path: Path) -> None:
    config, claude = run
    out = tmp_path / "report.txt"
    assert _main(config, claude, out) == 0
    text = out.read_text()
    assert f"- sessions: {A}, {B}, {C}\n" in text
    assert D not in text and "l-de" not in text
    assert "- link ops/l-ab: 2 records" in text
    assert f"- sub-agent transcripts {A}: 1" in text
    assert f"- CLI transcript {B}: none found" in text
    # One prompt: the wake is pptmstr's, and the line without a timestamp is malformed.
    assert "prompts: 1  [" in text
    # No PR export: a no-input, never a zero (R7).
    assert "opened: no input --" in text
    assert "G (presence gap): 10.00 minutes" in text


def test_a_pr_export_is_read_as_given(run: tuple[Path, Path], tmp_path: Path) -> None:
    config, claude = run
    out = tmp_path / "report.txt"
    assert _main(config, claude, out, "--prs", f"o/r={_prs(tmp_path)}") == 0
    text = out.read_text()
    assert "opened: 1  [PR export (o/r=" in text
    assert "rows without number and createdAt" in text


def test_two_runs_write_the_same_bytes(run: tuple[Path, Path], tmp_path: Path) -> None:
    config, claude = run
    first, second = tmp_path / "1.txt", tmp_path / "2.txt"
    assert _main(config, claude, first) == 0
    assert _main(config, claude, second) == 0
    one, two = first.read_text(), second.read_text()
    # The command line is printed, and differs only by the path given.
    assert one.replace(str(first), "OUT") == two.replace(str(second), "OUT")


def test_a_reading_table_column_it_does_not_know_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "reading.json"
    path.write_text(json.dumps({"relay": ["c-000000000001"]}))
    with pytest.raises(SystemExit, match="not a column"):
        rm.read_reading(str(path))


def test_a_reading_table_reads_each_column_and_leaves_the_rest_unread(tmp_path: Path) -> None:
    path = tmp_path / "reading.json"
    path.write_text(json.dumps({"acks": ["c-1"], "reversals": [["d-1", "d-2"]]}))
    table = rm.read_reading(str(path))
    assert table.acks == frozenset({"c-1"})
    assert table.reversals == frozenset({("d-1", "d-2")})
    assert table.relays is None and table.command_writes is None


def test_an_unlistable_channels_root_is_a_gap_not_a_zero(
    run: tuple[Path, Path], tmp_path: Path
) -> None:
    config, claude = run
    root = config / "channels"
    root.chmod(0)
    try:
        if os.access(root, os.R_OK):
            pytest.skip("running with privileges that read a mode-0 directory")
        out = tmp_path / "report.txt"
        assert _main(config, claude, out) == 0
        text = out.read_text()
    finally:
        root.chmod(0o700)
    assert "could not be listed, count unknown" in text
    assert "and directories that could not be listed" in text


# -- counting record files by the journal's rule ------------------------------------


def _claimed(n: int) -> boardlog.Record:
    return boardlog.Claimed(at=float(n), task_id=f"t-{n}", by="builder")


def _strays(directory: Path) -> None:
    (directory / "notes.txt").write_text("not a record")
    (directory / f"{files.name(0)}.bak").write_text("not a record either")
    (directory / "contracts").mkdir()
    (directory / "contracts" / files.name(0)).write_text("{}")


def test_the_journals_record_rule_has_one_definition() -> None:
    assert files._ordinals is files.ordinals


def test_the_script_counts_the_records_the_reader_reads_and_nothing_else(tmp_path: Path) -> None:
    for n in range(3):
        assert isinstance(files.append(tmp_path, _claimed(n)), files.Written)
    _strays(tmp_path)
    log = files.read(tmp_path, boardlog.KINDS)
    assert log.damage is None and len(log.records) == 3
    assert rm._record_files(tmp_path) == 3
    assert rm._short("here", tmp_path, len(log.records), None) is None


def test_what_the_script_says_was_withheld_is_the_readers_break_and_what_follows(
    tmp_path: Path,
) -> None:
    """
    A subdirectory under a record's name is a record to both, and one that cannot
    be read: the reader stops there, and the script counts it and every record
    behind it as not placed.
    """
    for n in range(3):
        assert isinstance(files.append(tmp_path, _claimed(n)), files.Written)
    (tmp_path / files.name(3)).mkdir()
    assert files.append(tmp_path, _claimed(4)) == files.Written(4, tmp_path / files.name(4))
    _strays(tmp_path)
    log = files.read(tmp_path, boardlog.KINDS)
    assert log.damage is not None and log.damage.ordinal == 3 and log.damage.unread == 1
    assert rm._record_files(tmp_path) == 5
    short = rm._short("here", tmp_path, len(log.records), "broken")
    assert short == rm.Unplaced("here", 1 + log.damage.unread, "broken")


def test_the_window_starts_at_creation_and_counts_a_record_timed_before_it(
    run: tuple[Path, Path], tmp_path: Path
) -> None:
    config, claude = run
    # An entry whose timestamp is bogus (1970): before A's session existed.
    bogus = {"type": "user", "timestamp": _iso(1.0), "uuid": "u9", "message": {"content": "x"}}
    transcript = claude / "projects" / "-w" / f"{A}.jsonl"
    transcript.write_text(transcript.read_text() + json.dumps(bogus) + "\n")
    out = tmp_path / "report.txt"
    assert _main(config, claude, out) == 0
    window = out.read_text().split("## Window\n", 1)[1].split("\n\n", 1)[0]
    start = _iso(T0).replace("Z", "+00:00")
    assert window.startswith(f"  start: {start}\n"), window
    assert "1970" not in window, window
    assert "outside: 1" in window and "1 record(s) timed before" in window, window
    assert "created_at (session.json)" in window, window
