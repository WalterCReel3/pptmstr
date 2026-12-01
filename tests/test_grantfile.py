"""
The grants kept with a session: written once at launch, read back as the lines
typed, and nothing taken from a file this build cannot vouch for.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pptmstr import grant, grantfile, grantpresets, sessionfile

SESSION = "11111111-2222-3333-4444-555555555555"
LINES = (
    "gh pr view {number} --repo acme/api --json state",
    "AWS_PROFILE=ro-infra aws ec2 describe-instances --instance-ids {id}",
)


def _put(root: Path, data: bytes) -> Path:
    where = grantfile.path(SESSION, root)
    assert where is not None
    where.parent.mkdir(parents=True, exist_ok=True)
    where.write_bytes(data)
    return where


def test_the_lines_written_at_launch_read_back_as_typed(tmp_path: Path) -> None:
    written = grantfile.write(SESSION, LINES, tmp_path)
    assert isinstance(written, grantfile.Written)
    assert written.path == tmp_path / SESSION / grantfile.FILE_NAME
    assert grantfile.read(SESSION, tmp_path) == grantfile.Kept(LINES)


def test_the_file_sits_beside_the_session_file(tmp_path: Path) -> None:
    assert grantfile.path(SESSION, tmp_path) == sessionfile.session_dir(SESSION, tmp_path) / (  # type: ignore[operator]
        grantfile.FILE_NAME
    )


def test_no_file_is_absent_and_not_an_empty_set(tmp_path: Path) -> None:
    assert grantfile.read(SESSION, tmp_path) == grantfile.Absent()


def test_a_file_already_there_is_never_written_over(tmp_path: Path) -> None:
    """
    Written once, at the launch that typed them: a second write -- whatever is
    already under the name -- changes nothing.
    """
    assert isinstance(grantfile.write(SESSION, LINES, tmp_path), grantfile.Written)
    again = grantfile.write(SESSION, ("echo {x}",), tmp_path)
    assert isinstance(again, grantfile.Unwritten)
    assert grantfile.read(SESSION, tmp_path) == grantfile.Kept(LINES)

    other = "22222222-2222-3333-4444-555555555555"
    where = grantfile.path(other, tmp_path)
    assert where is not None
    where.parent.mkdir(parents=True)
    where.write_text("not json")
    assert isinstance(grantfile.write(other, LINES, tmp_path), grantfile.Unwritten)
    assert where.read_text() == "not json"


def test_a_newer_format_arms_nothing_and_says_why(tmp_path: Path) -> None:
    _put(
        tmp_path,
        json.dumps({"format": grantfile.FORMAT + 1, "grants": list(LINES)}).encode(),
    )
    found = grantfile.read(SESSION, tmp_path)
    assert isinstance(found, grantfile.Unreadable)
    assert "newer build" in found.reason


def test_an_unknown_key_is_ignored(tmp_path: Path) -> None:
    _put(
        tmp_path,
        json.dumps({"format": grantfile.FORMAT, "grants": list(LINES), "later": 1}).encode(),
    )
    assert grantfile.read(SESSION, tmp_path) == grantfile.Kept(LINES)


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"[]",
        b'{"grants": ["echo {x}"]}',
        b'{"format": true, "grants": ["echo {x}"]}',
        b'{"format": 1, "grants": "echo {x}"}',
        b'{"format": 1, "grants": ["echo {x}", 3]}',
        b'{"format": 1, "grants": [{"preset": "python-modules"}]}',
        b'{"format": 1, "grants": [{"preset": "python-modules", "program": 3}]}',
        b'{"format": 1, "grants": [{"preset": 1, "program": "/usr/bin/python3"}]}',
        b'{"format": 1, "grants": [{"preset": "python-modules", "program": "/usr/bin/python3",'
        b' "args": ["-c", "x"]}]}',
        b'{"format": 1, "grants": ["echo {x}"], "x": NaN}',
        json.dumps({"format": 1, "grants": ["echo"] * (grant.MAX_TEMPLATES + 1)}).encode(),
    ],
)
def test_a_file_this_build_cannot_vouch_for_is_unreadable_whole(
    tmp_path: Path, data: bytes
) -> None:
    """Every line or none: a review of fewer grants than were typed is not one."""
    _put(tmp_path, data)
    assert isinstance(grantfile.read(SESSION, tmp_path), grantfile.Unreadable)


def test_a_link_or_an_oversized_file_is_unreadable(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"format": 1, "grants": list(LINES)}))
    where = grantfile.path(SESSION, tmp_path)
    assert where is not None
    where.parent.mkdir(parents=True)
    os.symlink(target, where)
    assert isinstance(grantfile.read(SESSION, tmp_path), grantfile.Unreadable)

    where.unlink()
    where.write_bytes(b" " * (grantfile.MAX_FILE_BYTES + 1))
    assert isinstance(grantfile.read(SESSION, tmp_path), grantfile.Unreadable)


def test_an_id_that_is_not_one_directory_name_is_neither_read_nor_written(tmp_path: Path) -> None:
    assert isinstance(grantfile.read("../x", tmp_path), grantfile.Unreadable)
    assert isinstance(grantfile.write("../x", LINES, tmp_path), grantfile.Unwritten)
    assert not (tmp_path.parent / "x").exists()


def test_more_lines_than_a_session_takes_are_not_written(tmp_path: Path) -> None:
    lines = ("echo {x}",) * (grant.MAX_TEMPLATES + 1)
    assert isinstance(grantfile.write(SESSION, lines, tmp_path), grantfile.Unwritten)
    assert grantfile.read(SESSION, tmp_path) == grantfile.Absent()


def test_a_line_json_escapes_reads_back_as_the_same_line(tmp_path: Path) -> None:
    """
    Stored as it arrived: a line holding a lone surrogate or a backslash-u is
    written as an escape and read back unchanged, never made drawable on the way.
    """
    odd = ("echo \\u0000 café", "echo \udc80")
    assert isinstance(grantfile.write(SESSION, odd, tmp_path), grantfile.Written)
    assert grantfile.read(SESSION, tmp_path) == grantfile.Kept(odd)


# -- a built-in preset, kept by key --------------------------------------------------

PYTHON = "/usr/bin/python3"


def _interpreter_preset(program: str = PYTHON) -> grant.Template:
    built = grantpresets.template(
        grantpresets.BY_KEY[grantpresets.INTERPRETER_KEY], repo="", interpreter=program
    )
    assert isinstance(built, grant.Template)
    return built


def test_the_dependency_check_is_kept_by_key_and_every_other_grant_by_line() -> None:
    """
    Its line is a display rendering that does not parse back; a ``gh`` preset's
    does, so it stays a line like a typed grant.
    """
    assert isinstance(grant.parse(_interpreter_preset().line), grant.Refused)
    assert grantfile.entry_of(_interpreter_preset()) == grantfile.PresetEntry(
        grantpresets.INTERPRETER_KEY, PYTHON
    )
    gh = grantpresets.template(
        grantpresets.BY_KEY["gh-pr-view"], repo="acme/api", interpreter=PYTHON
    )
    assert isinstance(gh, grant.Template)
    assert grantfile.entry_of(gh) == gh.line
    typed = grant.parse(LINES[0])
    assert isinstance(typed, grant.Template)
    assert grantfile.entry_of(typed) == LINES[0]


def test_a_preset_entry_is_written_as_its_key_and_reads_back_beside_lines(tmp_path: Path) -> None:
    entries = (LINES[0], grantfile.entry_of(_interpreter_preset()), LINES[1])
    assert isinstance(grantfile.write(SESSION, entries, tmp_path), grantfile.Written)
    where = grantfile.path(SESSION, tmp_path)
    assert where is not None
    on_disk = json.loads(where.read_text())
    assert on_disk == {
        "format": 1,
        "grants": [
            LINES[0],
            {"preset": grantpresets.INTERPRETER_KEY, "program": PYTHON},
            LINES[1],
        ],
    }
    assert grantfile.read(SESSION, tmp_path) == grantfile.Kept(entries)


def test_a_preset_key_this_build_does_not_know_is_read_for_the_review_to_refuse(
    tmp_path: Path,
) -> None:
    """The file is a review of every grant, so an unknown key is taken and refused alone."""
    _put(
        tmp_path,
        json.dumps(
            {"format": 1, "grants": [{"preset": "later-preset", "program": PYTHON}, LINES[0]]}
        ).encode(),
    )
    assert grantfile.read(SESSION, tmp_path) == grantfile.Kept(
        (grantfile.PresetEntry("later-preset", PYTHON), LINES[0])
    )


def test_a_build_from_before_preset_entries_reads_a_file_with_one_as_unreadable() -> None:
    """
    FORMAT stays 1 because the entry is additive: a build that takes only lines
    refuses the whole file, and so arms nothing from it. Its rule, restated.
    """
    data = grantfile.encode((LINES[0], grantfile.PresetEntry(grantpresets.INTERPRETER_KEY, PYTHON)))
    obj = json.loads(data)
    assert obj["format"] == grantfile.FORMAT == 1
    held = obj["grants"]
    assert not all(isinstance(line, str) for line in held)
