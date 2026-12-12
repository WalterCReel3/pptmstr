"""
The brief: appending entries, reading them back, and deriving what a reader sees.

Driven against a real directory rather than a fake filesystem, because two of the
properties under test are properties of the write primitive itself -- that an
interrupted write leaves no partial entry, and that a temp file mid-write is not
something a reader trips over.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pptmstr import brief, ondisk


def entries(directory: Path) -> tuple[brief.BriefEntry, ...]:
    return brief.read_entries(directory)


# -- where a brief lives ----------------------------------------------------------


def test_a_brief_is_keyed_by_the_session_id_under_the_configuration_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``<config>/briefs/<session id>``, asked of ``settings`` at call time, so the
    working directory the session ran in takes no part in the name.
    """
    from pptmstr import settings

    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path / "cfg")

    assert brief.default_root() == tmp_path / "cfg" / "briefs"
    assert brief.session_dir("sess-1") == tmp_path / "cfg" / "briefs" / "sess-1"
    assert brief.session_dir("sess-1", tmp_path) == tmp_path / "sess-1"


@pytest.mark.parametrize("not_an_id", ["", ".", "..", "../x", "a/b", "a\0b", ".hidden"])
def test_an_id_that_is_not_one_directory_name_has_no_brief_directory(
    tmp_path: Path, not_an_id: str
) -> None:
    assert brief.session_dir(not_an_id, tmp_path) is None


def test_two_sessions_do_not_share_a_brief(tmp_path: Path) -> None:
    assert brief.session_dir("sess-1", tmp_path) != brief.session_dir("sess-2", tmp_path)


def test_the_legacy_layout_is_the_cwd_slug_with_only_separators_turned(tmp_path: Path) -> None:
    """
    Where briefs were written before the move, reproduced exactly so a resume
    finds them: the resolved path with only ``os.sep`` turned into ``-``, so a dot
    survives -- which is the disagreement with the CLI's own slug that the move
    removes.

    The directory is a resolved one the test owns, because the slug is taken from
    the resolved form and ``/home`` is a symlink on macOS.
    """
    cwd = tmp_path.resolve() / "Source" / "my.project"

    path = brief.legacy_session_dir(str(cwd), "sess-1", tmp_path)

    assert path == tmp_path / str(cwd).replace(os.sep, "-") / "briefs" / "sess-1"
    assert path.parent.parent.name.endswith("my.project")


def test_the_legacy_slug_does_not_part_two_spellings_of_one_directory(tmp_path: Path) -> None:
    real = tmp_path / "orbital"
    real.mkdir()
    link = tmp_path / "by-another-name"
    link.symlink_to(real)

    assert brief.legacy_session_dir(str(link), "s", tmp_path) == brief.legacy_session_dir(
        str(real), "s", tmp_path
    )


# -- finding the brief a session already has ---------------------------------------


def test_a_session_with_no_brief_anywhere_has_none(tmp_path: Path) -> None:
    root, legacy = tmp_path / "briefs", tmp_path / "projects"

    assert brief.existing_dir("s", str(tmp_path), root=root, legacy=legacy) is None


def test_a_brief_under_the_legacy_layout_is_found_for_a_resume(tmp_path: Path) -> None:
    root, legacy = tmp_path / "briefs", tmp_path / "projects"
    old = brief.legacy_session_dir(str(tmp_path), "s", legacy)
    old.mkdir(parents=True)

    assert brief.existing_dir("s", str(tmp_path), root=root, legacy=legacy) == old


def test_the_brief_under_the_new_root_wins_over_a_legacy_one(tmp_path: Path) -> None:
    root, legacy = tmp_path / "briefs", tmp_path / "projects"
    brief.legacy_session_dir(str(tmp_path), "s", legacy).mkdir(parents=True)
    new = brief.session_dir("s", root)
    assert new is not None
    new.mkdir(parents=True)

    assert brief.existing_dir("s", str(tmp_path), root=root, legacy=legacy) == new


def test_the_new_brief_is_found_from_any_directory(tmp_path: Path) -> None:
    """
    A resume runs wherever it is launched from; the id-keyed brief does not care.
    """
    root, legacy = tmp_path / "briefs", tmp_path / "projects"
    new = brief.session_dir("s", root)
    assert new is not None
    new.mkdir(parents=True)

    assert brief.existing_dir("s", "/somewhere/else", root=root, legacy=legacy) == new


def test_a_file_where_a_brief_directory_would_be_is_not_a_brief(tmp_path: Path) -> None:
    root, legacy = tmp_path / "briefs", tmp_path / "projects"
    root.mkdir()
    (root / "s").write_text("not a directory")

    assert brief.existing_dir("s", str(tmp_path), root=root, legacy=legacy) is None


# -- appending --------------------------------------------------------------------


def test_the_first_entry_is_the_premises(tmp_path: Path) -> None:
    path = brief.write_entry(tmp_path, "the parser is fixed-width")

    assert path.name == "000-premises.md"


def test_every_entry_after_the_first_is_an_amendment(tmp_path: Path) -> None:
    brief.write_entry(tmp_path, "first")
    second = brief.write_entry(tmp_path, "second")
    third = brief.write_entry(tmp_path, "third")

    assert (second.name, third.name) == ("001-amendment.md", "002-amendment.md")


def test_an_entry_never_overwrites_one_that_is_already_there(tmp_path: Path) -> None:
    """
    `os.replace` onto an existing name destroys it silently, and a name derived from
    a count is exactly how that happens -- two writers taking the same listing would
    both compute the same next ordinal.
    """
    brief.write_entry(tmp_path, "first")
    (tmp_path / "001-amendment.md").write_text("planted", encoding="utf-8")

    brief.write_entry(tmp_path, "second")

    assert (tmp_path / "001-amendment.md").read_text(encoding="utf-8") == "planted"
    assert (tmp_path / "002-amendment.md").exists()


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads a mode-0 file, so the entry cannot be made unreadable",
)
def test_an_entry_that_cannot_be_read_still_holds_its_ordinal(tmp_path: Path) -> None:
    """
    A reader skips an entry it cannot open, so a writer that numbered from what it
    read would offer that ordinal again. With a different kind the name differs, the
    link succeeds, and two entries share a number.

    Made unreadable by its mode rather than a patched read, so the hazard is the one
    a real directory presents whatever call the reader opens it with.
    """
    brief.write_entry(tmp_path, "first")
    blocked = brief.write_entry(tmp_path, "second", kind="correction")
    os.chmod(blocked, 0)
    try:
        assert [e.ordinal for e in entries(tmp_path)] == [0]

        written = brief.write_entry(tmp_path, "third")
        again = brief.write_entry(tmp_path, "fourth", kind="correction")
    finally:
        os.chmod(blocked, 0o600)

    assert (written.name, again.name) == ("002-amendment.md", "003-correction.md")
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "000-premises.md",
        "001-correction.md",
        "002-amendment.md",
        "003-correction.md",
    ]


def test_an_entry_that_is_not_utf8_does_not_block_a_later_write(tmp_path: Path) -> None:
    """
    The entry is still on disk and still an entry by name, so it keeps its ordinal
    and the next write lands above it.
    """
    brief.write_entry(tmp_path, "first")
    (tmp_path / "001-amendment.md").write_bytes(b"\xff\xfe not utf-8\n")

    written = brief.write_entry(tmp_path, "second")

    assert written.name == "002-amendment.md"
    assert written.read_text(encoding="utf-8") == "second\n"
    assert (tmp_path / "001-amendment.md").read_bytes() == b"\xff\xfe not utf-8\n"


def test_an_entry_reads_back_as_it_was_written(tmp_path: Path) -> None:
    brief.write_entry(tmp_path, "the parser is fixed-width\n\nevery field is positional")

    (entry,) = entries(tmp_path)

    assert entry.body == "the parser is fixed-width\n\nevery field is positional"
    assert entry.supersedes == ()


def test_the_directory_is_created_if_it_is_not_there(tmp_path: Path) -> None:
    target = tmp_path / "briefs" / "sess-1"
    brief.write_entry(target, "x")

    assert (target / "000-premises.md").exists()


def test_a_failed_write_leaves_no_entry_behind(tmp_path: Path) -> None:
    """
    Unlike `settings.save`, a failure here is raised rather than swallowed: a theme
    that fails to persist costs a preference, and premises that fail to persist are
    invisible until a worker acts on their absence.
    """

    class _Unwritable:
        def rstrip(self, _chars: str) -> str:
            raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        brief.write_entry(tmp_path, _Unwritable())  # type: ignore[arg-type]

    assert entries(tmp_path) == ()
    assert list(tmp_path.iterdir()) == []


# -- reading ----------------------------------------------------------------------


def test_a_brief_that_does_not_exist_yet_is_empty_rather_than_an_error(tmp_path: Path) -> None:
    """
    A session launched without a brief is the common case. Distinguishing "no brief"
    from "no directory yet" would be two spellings of one fact.
    """
    assert entries(tmp_path / "nothing-here") == ()


def test_a_temp_file_mid_write_is_not_something_a_reader_trips_over(tmp_path: Path) -> None:
    """
    The consistent-prefix property exists to protect exactly the moment a write is
    in flight, so a reader that failed on the temp file would fail then.
    """
    brief.write_entry(tmp_path, "real")
    (tmp_path / f"{ondisk.TEMP_PREFIX}abc123.tmp").write_text("half a rec", encoding="utf-8")

    assert [e.ordinal for e in entries(tmp_path)] == [0]


def test_a_file_that_is_not_an_entry_is_skipped(tmp_path: Path) -> None:
    brief.write_entry(tmp_path, "real")
    (tmp_path / "README.md").write_text("not an entry", encoding="utf-8")
    (tmp_path / "brief.md").write_text("especially not this one", encoding="utf-8")

    assert [e.path.name for e in entries(tmp_path)] == ["000-premises.md"]


def test_entries_come_back_in_the_order_they_were_written(tmp_path: Path) -> None:
    for i in range(12):
        brief.write_entry(tmp_path, f"entry {i}")

    assert [e.ordinal for e in entries(tmp_path)] == list(range(12))


def test_the_ordinal_is_zero_padded_so_ls_agrees_with_the_derivation(tmp_path: Path) -> None:
    """
    A worker reads this directory with the tools it has. Unpadded names would sort
    `10` before `2` under `ls`, handing it a different sequence than the pane shows.
    """
    for i in range(11):
        brief.write_entry(tmp_path, f"entry {i}")

    names = sorted(p.name for p in tmp_path.iterdir())
    assert [int(n[:3]) for n in names] == list(range(11))


# -- supersession -----------------------------------------------------------------


def test_an_entry_can_declare_what_it_overturns(tmp_path: Path) -> None:
    brief.write_entry(tmp_path, "the board is per-session")
    brief.write_entry(tmp_path, "that was wrong", supersedes=(0,))

    assert [e.supersedes for e in entries(tmp_path)] == [(), (0,)]


def test_several_supersessions_are_carried(tmp_path: Path) -> None:
    for _ in range(3):
        brief.write_entry(tmp_path, "x")
    brief.write_entry(tmp_path, "all three were wrong", supersedes=(0, 2))

    assert entries(tmp_path)[-1].supersedes == (0, 2)


def test_supersedes_further_down_the_body_is_prose_not_a_directive(tmp_path: Path) -> None:
    """
    An operator writing "this supersedes the earlier assumption" mid-paragraph means
    it as English. Reading it as structure would let the body rewrite the log.
    """
    brief.write_entry(tmp_path, "first")
    brief.write_entry(tmp_path, "a paragraph\nsupersedes: 000\nand more")

    assert entries(tmp_path)[1].supersedes == ()


def test_an_overturned_premise_stays_visible_and_says_who_overturned_it(tmp_path: Path) -> None:
    """
    Obligation 1. Rendering only the current state would make the premise silently
    disappear -- the log would exist and nobody reading could tell, which is the
    `Concern.edited` defect: a fact about the message that exists nowhere in it.
    """
    brief.write_entry(tmp_path, "the board is per-session")
    brief.write_entry(tmp_path, "that was wrong", supersedes=(0,))

    first, second = brief.derive(entries(tmp_path))

    assert first.entry.body == "the board is per-session"
    assert (first.is_superseded, first.superseded_by) == (True, (1,))
    assert second.is_superseded is False


def test_nothing_is_dropped_or_merged_by_the_derivation(tmp_path: Path) -> None:
    for i in range(4):
        brief.write_entry(tmp_path, f"entry {i}", supersedes=(i - 1,) if i else ())

    derived = brief.derive(entries(tmp_path))

    assert [d.entry.ordinal for d in derived] == [0, 1, 2, 3]
    assert [d.is_superseded for d in derived] == [True, True, True, False]


def test_an_earlier_entry_cannot_overturn_a_later_one(tmp_path: Path) -> None:
    """
    The log's order is its version. Letting entry 0 supersede entry 1 would make the
    sequence stop meaning anything.
    """
    brief.write_entry(tmp_path, "first", supersedes=(1,))
    brief.write_entry(tmp_path, "second")

    assert [d.is_superseded for d in brief.derive(entries(tmp_path))] == [False, False]


def test_superseding_an_ordinal_that_does_not_exist_is_ignored(tmp_path: Path) -> None:
    """A typo, and the alternative is a brief that refuses to render."""
    brief.write_entry(tmp_path, "first")
    brief.write_entry(tmp_path, "second", supersedes=(9,))

    assert [d.is_superseded for d in brief.derive(entries(tmp_path))] == [False, False]


def test_a_malformed_supersedes_value_does_not_take_the_brief_down(tmp_path: Path) -> None:
    (tmp_path / "000-premises.md").write_text("supersedes: banana\n\nbody", encoding="utf-8")

    (entry,) = entries(tmp_path)
    assert (entry.supersedes, entry.body) == ((), "body")


def test_deriving_an_empty_brief_is_empty(tmp_path: Path) -> None:
    assert brief.derive(()) == ()


def test_a_racing_writer_does_not_destroy_the_entry_that_beat_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The collision loop guards a race, so a single-threaded call can never reach it:
    the ordinal comes from the listing, and any file that could collide with the
    computed name is a file that listing already saw.

    The race is injected instead of waited for. A stale listing is exactly what a
    writer holds when another one lands between its listing and the link that names
    its file; the link refuses an existing name, so the late writer takes the next
    ordinal instead of replacing the entry that beat it.
    """
    brief.write_entry(tmp_path, "first")
    winner = brief.write_entry(tmp_path, "the entry that got there first")

    monkeypatch.setattr(brief, "_next_ordinal", lambda _d: 1)

    brief.write_entry(tmp_path, "the racer")

    monkeypatch.undo()
    assert winner.read_text(encoding="utf-8").strip() == "the entry that got there first"
    assert [e.ordinal for e in brief.read_entries(tmp_path)] == [0, 1, 2]


def test_two_writers_that_chose_the_same_name_both_keep_their_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The race a check-then-place cannot close: both writers have looked, both found
    ``001`` free, and only then does either put its file there.

    Forced rather than waited for. Whichever call places the racer's file -- a
    rename or a link -- first lets a second writer run to completion, so the second
    writer's listing is taken while the racer already holds its chosen name and has
    not yet placed it. A placement that overwrites loses the second writer's entry;
    one that refuses a taken name sends the racer to the next ordinal.
    """
    brief.write_entry(tmp_path, "first")

    interleaved: list[Path] = []
    entered: list[bool] = []

    def _interleaving(real: Callable[..., None]) -> Callable[..., None]:
        def place(src: object, dst: object, *args: Any, **kwargs: Any) -> None:
            if not entered:
                entered.append(True)
                interleaved.append(brief.write_entry(tmp_path, "the writer that slipped in"))
            return real(src, dst, *args, **kwargs)

        return place

    monkeypatch.setattr(os, "replace", _interleaving(os.replace))
    monkeypatch.setattr(os, "link", _interleaving(os.link))

    racer = brief.write_entry(tmp_path, "the racer")

    monkeypatch.undo()
    (slipped_in,) = interleaved
    assert slipped_in.name == "001-amendment.md"
    assert slipped_in.read_text(encoding="utf-8") == "the writer that slipped in\n"
    assert racer.name == "002-amendment.md"
    assert racer.read_text(encoding="utf-8") == "the racer\n"
    assert [e.body for e in entries(tmp_path)] == [
        "first",
        "the writer that slipped in",
        "the racer",
    ]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "000-premises.md",
        "001-amendment.md",
        "002-amendment.md",
    ]


def test_a_writer_that_loses_the_premises_writes_an_amendment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The kind is part of the name, so it is chosen again for each ordinal tried. A
    writer that kept the name it picked for ``000`` would land a second
    ``premises`` at ``001``, and a reader would be told the brief has two.
    """
    entered: list[bool] = []
    real_link = os.link

    def link(src, dst, *args, **kwargs):  # type: ignore[no-untyped-def]
        if not entered:
            entered.append(True)
            brief.write_entry(tmp_path, "the writer that slipped in")
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "link", link)

    racer = brief.write_entry(tmp_path, "the racer")

    monkeypatch.undo()
    assert racer.name == "001-amendment.md"
    assert [(e.ordinal, e.kind, e.body) for e in entries(tmp_path)] == [
        (0, "premises", "the writer that slipped in"),
        (1, "amendment", "the racer"),
    ]


def test_an_entry_is_on_the_device_before_it_has_a_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Without the flush a power loss can leave an entry's name over a short or empty
    file, which a reader takes for the premise as written. Asserted as an order of
    calls because "durable" is not observable from inside the process that wrote it.
    """
    calls: list[str] = []
    real_fsync, real_link = os.fsync, os.link

    def fsync(fd: int) -> None:
        calls.append("fsync")
        real_fsync(fd)

    def link(src, dst, *args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(f"link {Path(dst).name}")
        real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "link", link)

    brief.write_entry(tmp_path, "first")

    assert calls == ["fsync", "link 000-premises.md"]


# -- counting, for the claim reply ------------------------------------------------


def test_counting_entries_reads_none_of_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The caller is the claim handler, which runs on every claim. Reading N files to
    report one integer would put the whole brief through an agent's reply path to
    tell it a number.

    Asserted by making a read fail rather than by timing it: the property is "does
    not open these files", and a stopwatch cannot state that.
    """
    for _ in range(4):
        brief.write_entry(tmp_path, "x")

    def _no(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("count_entries read an entry")

    monkeypatch.setattr(Path, "read_text", _no)

    assert brief.count_entries(tmp_path) == 4


def test_an_entry_that_cannot_be_read_is_still_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Not the same number as `len(read_entries(...))`, which skips what it cannot
    parse. A worker told "3 entries" that finds four files has been handed a
    discrepancy it cannot resolve, and the count exists to be compared.
    """
    for _ in range(3):
        brief.write_entry(tmp_path, "x")

    real = Path.read_text

    def _one_fails(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "001-amendment.md":
            raise OSError("permission denied")
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _one_fails)

    assert brief.count_entries(tmp_path) == 3
    assert len(brief.read_entries(tmp_path)) == 2


def test_counting_an_empty_or_missing_directory_is_zero(tmp_path: Path) -> None:
    assert brief.count_entries(tmp_path) == 0
    assert brief.count_entries(tmp_path / "nothing") == 0


def test_counting_ignores_files_that_are_not_entries(tmp_path: Path) -> None:
    brief.write_entry(tmp_path, "real")
    (tmp_path / f"{ondisk.TEMP_PREFIX}abc.tmp").write_text("mid-write", encoding="utf-8")
    (tmp_path / "notes.md").write_text("not an entry", encoding="utf-8")

    assert brief.count_entries(tmp_path) == 1
