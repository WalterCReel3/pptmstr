"""
The link logs: the seam's contract, the file implementation's own edges, the
fold, the startup read, what the store's steps write, and the appender.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import queue
import random
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import MappingProxyType
from typing import get_args

import pytest

from pptmstr import boardlog
from pptmstr.channels import facts as channel_facts
from pptmstr.channels import log as channel_log
from pptmstr.channels.facts import (
    LinkClosed,
    LinkCreated,
    LinkKey,
    Read,
    Short,
    Stopped,
    Whole,
)
from pptmstr.channels.log import (
    Appended,
    ChannelLog,
    FileChannels,
    NotAppended,
    Outcome,
    Swept,
    SweptClose,
)
from pptmstr.channels.records import THE_OPERATOR, Channel, Lift, Pause
from pptmstr.intents import (
    AgentSpawned,
    ChannelClosed,
    ChannelLinked,
    ChannelsRestored,
    Intent,
    LinkPaused,
    LinkPauseLifted,
)
from pptmstr.journal import codec
from pptmstr.journal import files as journal_files
from pptmstr.journal.codec import RecordingStopped, Unrecognised
from pptmstr.journal.files import Unlisted
from pptmstr.model import Snapshot
from pptmstr.store import Store
from pptmstr.store import _apply as store_apply
from tests import test_boardfacts as bf

A, B, C = "sess-a", "sess-b", "sess-c"
K1 = LinkKey("brand", "k1")


def _created(
    channel_id: str = "k1",
    at: float = 1.0,
    charter: str = "the brand work",
    members: tuple[str, ...] = (A, B),
) -> LinkCreated:
    return LinkCreated(at=at, channel_id=channel_id, members=members, charter=charter)


def _newer(kind: str = "link-widened", at: float = 3.0) -> Unrecognised:
    """A record of a kind a later build defines and this one does not."""
    text = json.dumps({"kind": kind, "at": at, "channel_id": "k1", "members": [A, B, C]})
    return Unrecognised(at=at, kind=kind, text=text)


def _posted(
    message_id: str = "m1", body: str = "the palette is final", basis: str | None = "read"
) -> channel_facts.MessagePosted:
    return channel_facts.MessagePosted(
        at=2.0,
        channel_id="k1",
        message_id=message_id,
        sender=(A,),
        recipient=(B,),
        subject="palette",
        body=body,
        basis=basis,
        task_id=None,
        needs_answer=True,
        re=None,
        quiet=False,
    )


def _unlistable() -> bool:
    """Whether a directory without read permission refuses a listing here."""
    return os.geteuid() != 0


# -- the contract every implementation passes ---------------------------------------

# Each entry opens a log on the directory it is handed; two opened on one
# directory are two windows on one store. A second backend is added here and
# nowhere else: the contract below is its test.
_IMPLEMENTATIONS: dict[str, Callable[[Path], ChannelLog]] = {
    "file": FileChannels,
}


@pytest.fixture(params=sorted(_IMPLEMENTATIONS))
def opened(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Callable[[], ChannelLog]]:
    """Opens another log on one fresh, empty store each time it is called."""
    yield lambda: _IMPLEMENTATIONS[request.param](tmp_path / "channels")


def test_the_seam_keeps_facts_in_order_per_link_and_says_what_it_holds(
    opened: Callable[[], ChannelLog],
) -> None:
    """
    The contract, whole, in one test so a second backend is held to every line:

    - a link with no log is empty, whole and unlisted;
    - appended facts read back in the order appended, per link, and a fact on
      one link is never on another, under the same name or not;
    - ``links`` is every link with a log, sorted;
    - a closed link stays in the log: closing appends, it removes nothing;
    - a key that is not a plain name and id has no log;
    - ``state`` is ``judge`` of ``read``;
    - a fact of a kind this build does not define is carried, and the log is
      short; the writer's stop marker makes it stopped;
    - facts are kept as appended: one whose time runs backwards stays where
      it was put, and two equal facts are two facts, appended one after the
      other or apart.
    """
    log = opened()
    assert log.links() == ()
    assert log.read(K1) == Read()
    assert log.state(K1) == Whole()

    created, closed = _created(), LinkClosed(at=2.0, channel_id="k1")
    again = LinkKey("brand", "k2")
    other = LinkKey("ops", "k9")
    assert log.append(K1, created) == Appended()
    assert log.append(other, _created("k9")) == Appended()
    assert log.append(K1, closed) == Appended()
    assert log.append(again, _created("k2", 3.0)) == Appended()

    assert log.read(K1) == Read((created, closed))
    assert log.read(again) == Read((_created("k2", 3.0),))
    assert log.read(other) == Read((_created("k9"),))
    assert log.links() == (K1, again, other)
    assert log.links("brand") == (K1, again)
    assert log.links("none") == () == log.links("../brand")
    for link in (K1, again, other):
        assert log.state(link) == Whole() == channel_facts.judge(link, log.read(link))

    bad_keys = [LinkKey(n, "k1") for n in ("", "Brand", "../brand", ".brand", "a" * 65)]
    bad_keys += [LinkKey("brand", i) for i in ("", "../k1", "K1", "k 1")]
    for bad in bad_keys:
        assert isinstance(log.append(bad, created), NotAppended), bad
        assert log.read(bad).facts == ()
    assert log.links() == (K1, again, other)

    newer = _newer()
    assert log.append(K1, newer) == Appended()
    assert log.read(K1).facts == (created, closed, newer)
    state = log.state(K1)
    assert isinstance(state, Short) and "link-widened" in state.reason

    stop = RecordingStopped(at=4.0, reason="the disk was full")
    assert log.append(other, stop) == Appended()
    assert log.state(other) == Stopped("its writer stopped: the disk was full")

    # Backwards in time, and the same fact twice: kept as appended. The second
    # creation is contested, which is the fold's to say, not the seam's to drop.
    late = LinkKey("late", "k5")
    closed_early = LinkClosed(at=1.0, channel_id="k5")
    facts = (_created("k5", 9.0), closed_early, closed_early, _created("k5", 9.0))
    for fact in facts:
        assert log.append(late, fact) == Appended()
    assert log.read(late) == Read(facts)
    assert isinstance(log.state(late), Short)


def test_two_writers_appending_to_one_link_lose_nothing_and_leave_no_gap(
    opened: Callable[[], ChannelLog],
) -> None:
    """
    boardlog's idiom, ported into the contract: eight writers -- each its own
    log, as eight windows would be -- appending to one link at once. Every
    fact is there, in each writer's own order, and the log reads to its end.
    """
    writers, each = 8, 40
    start = threading.Barrier(writers)
    failures: list[object] = []

    def run(who: int) -> None:
        mine = opened()
        start.wait()
        for n in range(each):
            appended = mine.append(K1, LinkClosed(at=float(n), channel_id=f"w{who}"))
            if not isinstance(appended, Appended):
                failures.append(appended)
                return

    threads = [threading.Thread(target=run, args=(who,)) for who in range(writers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    read = opened().read(K1)
    assert failures == []
    assert read.broken is None
    assert len(read.facts) == writers * each
    for who in range(writers):
        mine = [f.at for f in read.facts if isinstance(f, LinkClosed) and f.channel_id == f"w{who}"]
        assert mine == [float(n) for n in range(each)]


# -- the file implementation --------------------------------------------------------


def test_one_link_is_one_directory_under_its_name(tmp_path: Path) -> None:
    """Its creation, and beside it the directory its conversation is kept in, empty."""
    FileChannels(tmp_path).append(K1, _created())

    link = tmp_path / "brand" / "k1"
    assert sorted(p.name for p in link.iterdir()) == ["00000000.json", channel_log.MESSAGES]
    assert list((link / channel_log.MESSAGES).iterdir()) == []


def test_a_links_conversation_is_kept_beside_its_log_and_never_in_it(tmp_path: Path) -> None:
    """
    Every message kind round-trips, the sender's basis with it, in the order
    appended, under ``messages``; the link's own read never holds one, and
    its state is what it was without them.
    """
    log = FileChannels(tmp_path)
    said: tuple[channel_facts.Message, ...] = (
        _posted("m1"),
        _posted("m2", basis=None),
        channel_facts.MessageEdited(at=3.0, channel_id="k1", message_id="m2", body="reworded"),
        channel_facts.MessagesDelivered(at=4.0, channel_id="k1", message_ids=("m1", "m2")),
        channel_facts.MessageWithdrawn(at=5.0, channel_id="k1", message_id="m1"),
    )
    assert log.conversation(K1) == channel_facts.Conversation(kept=False)
    assert log.append(K1, _created()) == Appended()
    assert log.conversation(K1) == channel_facts.Conversation(kept=True)
    for fact in said:
        assert log.append(K1, fact) == Appended()

    assert log.conversation(K1) == channel_facts.Conversation(kept=True, said=said)
    assert log.read(K1) == Read((_created(),))
    assert log.state(K1) == Whole()
    messages = tmp_path / "brand" / "k1" / channel_log.MESSAGES
    assert sorted(p.name for p in messages.iterdir()) == [journal_files.name(n) for n in range(5)]
    first = json.loads((messages / journal_files.name(0)).read_text())
    assert first["kind"] == "link-message-posted" and first["basis"] == "read"


def test_a_build_from_before_conversations_reads_lists_and_sweeps_a_link_as_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The property an older build depends on, checked on the code it shares
    with this one: ``files.read`` (``_ordinals`` the filter), ``links``,
    ``restore_all`` and ``owes_close``. Two stores hold the same link, one
    with a conversation beside it and one without, and every answer is the
    same; a relink of the name closes each the same way and leaves the
    conversation as it was.
    """
    with_messages, without = FileChannels(tmp_path / "new"), FileChannels(tmp_path / "old")
    for log in (with_messages, without):
        assert log.append(K1, _created()) == Appended()
    old_dir = tmp_path / "old" / "brand" / "k1"
    (old_dir / channel_log.MESSAGES).rmdir()
    for fact in (_posted("m1"), _posted("m2")):
        assert with_messages.append(K1, fact) == Appended()
    new_dir = tmp_path / "new" / "brand" / "k1"
    assert (new_dir / channel_log.MESSAGES / journal_files.name(1)).is_file()
    conversation = _bytes(new_dir / channel_log.MESSAGES)

    raw_new, raw_old = (journal_files.read(d, boardlog.KINDS) for d in (new_dir, old_dir))
    assert raw_new == raw_old and raw_new.damage is None and len(raw_new.records) == 1
    assert journal_files.next_ordinal(new_dir) == journal_files.next_ordinal(old_dir) == 1
    assert with_messages.links() == without.links() == (K1,)
    assert with_messages.read(K1) == without.read(K1)
    assert channel_facts.owes_close(K1, with_messages.read(K1)) is True
    assert channel_log.restore_all(with_messages) == channel_log.restore_all(without)

    k2 = LinkKey("brand", "k2")
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    swept_new, swept_old = _link(with_messages, k2), _link(without, k2)

    # The one difference is this build's tell of the mail the conversation left
    # (close-1b), kept under ``told``, where an older build never looks.
    def untelling(report: channel_log.Report) -> channel_log.Report:
        if not isinstance(report, Swept) or not isinstance(report.closes, tuple):
            return report
        plain = tuple(
            dataclasses.replace(c, left=(), told=None, channel=None) for c in report.closes
        )
        return dataclasses.replace(report, closes=plain)

    assert [untelling(r) for r in swept_new] == list(swept_old)
    assert all(c.left and c.told == Appended() for c in _closes(swept_new))
    assert [c.link for c in _closes(swept_new)] == [K1]
    assert with_messages.read(K1) == without.read(K1)
    assert _bytes(new_dir / channel_log.MESSAGES) == conversation


def test_a_message_misplaced_among_a_links_records_makes_its_log_short(tmp_path: Path) -> None:
    """Read under the link's kinds, a message fact is of no kind a link has."""
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    journal_files.append(tmp_path / "brand" / "k1", channel_facts.encode(_posted()))

    state = log.state(K1)

    assert isinstance(state, Short) and "link-message-posted" in state.reason


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("basis", 1),
        ("needs_answer", 0),
        ("quiet", None),
        ("sender", "sess-a"),
        ("task_id", False),
        ("body", None),
    ],
)
def test_a_message_of_the_wrong_shape_is_damage(tmp_path: Path, field: str, value: object) -> None:
    """Strict as the link facts are: a flag is ``true`` or ``false``, and text is text."""
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, _posted("m1")) == Appended()
    payload = json.loads(channel_facts.encode(_posted("m2")).text)  # type: ignore[union-attr]
    payload[field] = value
    _write(tmp_path / "brand" / "k1" / channel_log.MESSAGES, 1, json.dumps(payload))

    conversation = log.conversation(K1)

    assert conversation.said == (_posted("m1"),)
    assert conversation.damaged and conversation.broken is not None
    assert f"link-message-posted.{field}" in conversation.broken


def test_a_message_missing_a_field_is_damage_and_not_an_empty_one(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    payload = json.loads(channel_facts.encode(_posted()).text)  # type: ignore[union-attr]
    del payload["basis"]
    _write(tmp_path / "brand" / "k1" / channel_log.MESSAGES, 0, json.dumps(payload))

    conversation = log.conversation(K1)

    assert conversation.said == () and conversation.damaged
    assert conversation.broken is not None and "basis: missing" in conversation.broken


def test_a_conversation_that_is_not_a_directory_is_kept_and_damaged(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    (tmp_path / "brand" / "k1").mkdir(parents=True)
    (tmp_path / "brand" / "k1" / channel_log.MESSAGES).write_text("")

    conversation = log.conversation(K1)

    assert conversation.kept and conversation.damaged and conversation.said == ()


def test_a_creation_whose_conversation_cannot_be_made_is_not_appended(tmp_path: Path) -> None:
    """
    Made first, so a creation on disk always has its conversation; a file
    where the directory goes stops the creation, and another try may land it.
    """
    log = FileChannels(tmp_path)
    (tmp_path / "brand" / "k1").mkdir(parents=True)
    (tmp_path / "brand" / "k1" / channel_log.MESSAGES).write_text("")

    result = log.append(K1, _created())

    assert isinstance(result, NotAppended) and result.retry
    assert "conversation" in result.reason
    assert log.read(K1) == Read()


def test_a_record_of_a_kind_this_build_does_not_define_makes_the_log_short(
    tmp_path: Path,
) -> None:
    """
    Written by hand as a newer build would write it, beside a link this build
    reads: the record is carried, the log is short, and the link is read but
    withheld from the store.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    (tmp_path / "brand" / "k1" / "00000001.json").write_text(
        json.dumps({"kind": "member-added", "at": 2.0, "channel_id": "k1", "member": C}) + "\n"
    )

    facts = log.read(K1).facts
    assert facts[0] == _created()
    assert isinstance(facts[1], Unrecognised) and facts[1].kind == "member-added"
    state = log.state(K1)
    assert isinstance(state, Short) and "member-added" in state.reason
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)
    (only,) = restored
    assert only.channel is not None and only.channel.live
    assert only.withheld is not None and "member-added" in only.withheld


def test_a_board_record_in_a_links_directory_is_of_no_kind_a_link_has(tmp_path: Path) -> None:
    journal_files.append(tmp_path / "brand" / "k1", boardlog.Claimed(at=1.0, task_id="t", by="w"))

    facts = FileChannels(tmp_path).read(K1).facts

    assert len(facts) == 1 and isinstance(facts[0], Unrecognised)
    assert facts[0].kind == boardlog.Claimed.KIND
    assert isinstance(FileChannels(tmp_path).state(K1), Short)


@pytest.mark.parametrize(
    "kind", sorted(set(boardlog.KINDS.by_name) - {RecordingStopped.KIND}), ids=str
)
def test_a_board_record_that_does_not_decode_in_a_links_directory_is_damage(
    tmp_path: Path, kind: str
) -> None:
    """
    A link's log is read under the board's kind table, so a record of a board
    kind without that kind's fields is damage, not a kind this build does not
    define: the read is damaged, the link is owed no close, and a relink of the
    name leaves the log byte for byte. Read under a link-only table the same
    record would be carried as ``Unrecognised`` and the sweep would close the
    link (planning/2026-11-07-the-board-log-is-one-journal-of-two.md, the
    addendum on a board record that does not decode).
    """
    log = FileChannels(tmp_path)
    directory = tmp_path / "brand" / "k1"
    assert log.append(K1, _created()) == Appended()
    _write(directory, 1, json.dumps({"kind": kind, "at": 2.0}))
    before = _bytes(directory)

    read = log.read(K1)
    assert read.facts == (_created(),)
    assert read.damaged and read.broken is not None and read.broken.startswith("record 1 ")
    assert isinstance(channel_facts.judge(K1, read), Short)
    assert channel_facts.owes_close(K1, read) is False

    reports = _link(log, LinkKey("brand", "k2"))
    assert all(c.link != K1 for c in _closes(reports))
    assert _bytes(directory) == before


def _write(directory: Path, ordinal: int, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{ordinal:08d}.json").write_text(text + "\n")


def test_a_link_fact_of_the_wrong_shape_ends_the_read_and_says_what_is_withheld(
    tmp_path: Path,
) -> None:
    """
    A channel-level break withholds the records after it, and says how many,
    in boardlog's words: two readable ones here, and the undecodable file at
    the boardlog-level break after them with its own one behind it.
    """
    log = FileChannels(tmp_path)
    directory = tmp_path / "brand" / "k1"
    _write(directory, 0, json.dumps({"kind": "link-created", "at": 1.0, "channel_id": "k1"}))
    for fact in (LinkClosed(at=2.0, channel_id="k1"), _created("k1")):
        assert log.append(K1, fact) == Appended()

    read = log.read(K1)
    assert read.facts == ()
    assert read.broken is not None and "members" in read.broken
    assert read.broken.endswith("and 2 after it are withheld")

    _write(directory, 3, "not a record")
    _write(directory, 4, "nor this")
    assert log.read(K1).broken.endswith("and 4 after it are withheld")  # type: ignore[union-attr]


def test_a_missing_ordinal_ends_the_read_and_says_what_is_withheld(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    for fact in (_created(), LinkClosed(at=2.0, channel_id="k1"), _newer()):
        assert log.append(K1, fact) == Appended()
    (tmp_path / "brand" / "k1" / "00000001.json").unlink()

    read = log.read(K1)
    assert read.facts == (_created(),)
    assert read.broken == "record 1 cannot be read: missing, and 1 after it are withheld"
    # A malformed record ahead of a missing ordinal counts the files past the
    # gap, and no file for the gap itself.
    _write(tmp_path / "brand" / "k1", 0, json.dumps({"kind": "link-created"}))
    assert log.read(K1).broken.endswith("and 1 after it are withheld")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "damage",
    [
        "not JSON at all",
        json.dumps({"kind": "link-created", "at": 2, "channel_id": "k1", "members": "ab"}),
    ],
    ids=["undecodable", "malformed-link"],
)
def test_a_close_behind_damage_cannot_leave_the_link_live(tmp_path: Path, damage: str) -> None:
    """
    A link, a damaged record, then a close. ``journal_files.append`` sees no gap
    behind a record that is present and does not decode, so the close is
    reported appended, and no read reaches it. The link must still not come
    back live: the log is short, so the link is withheld from the store.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    _write(tmp_path / "brand" / "k1", 1, damage)
    assert log.append(K1, LinkClosed(at=3.0, channel_id="k1")) == Appended()

    assert log.read(K1).facts == (_created(),)
    restored = channel_log.restore_all(log)

    assert not isinstance(restored, Unlisted)
    (only,) = restored
    assert isinstance(only.state, Short) and "withheld" in only.state.reason
    assert only.withheld is not None


def test_links_skips_what_is_not_a_links_directory(tmp_path: Path) -> None:
    (tmp_path / "Upper" / "k1").mkdir(parents=True)
    (tmp_path / ".hidden" / "k1").mkdir(parents=True)
    (tmp_path / "file").write_text("")
    (tmp_path / "brand" / "k1").mkdir(parents=True)
    (tmp_path / "brand" / ".tmp").mkdir()
    (tmp_path / "empty").mkdir()

    assert FileChannels(tmp_path).links() == (K1,)
    assert FileChannels(tmp_path / "missing").links() == ()


@pytest.mark.skipif(not _unlistable(), reason="root lists any directory")
@pytest.mark.parametrize("where", ["root", "name"])
def test_a_store_that_cannot_be_listed_is_not_one_with_no_links(tmp_path: Path, where: str) -> None:
    """
    "Could not look" and "none" are different answers: the first, taken for
    the second, would let a name be linked while a live link under it sat
    unseen.
    """
    log = FileChannels(tmp_path / "channels")
    assert log.append(K1, _created()) == Appended()
    locked = log.root if where == "root" else log.root / "brand"
    locked.chmod(0o300)
    try:
        listed = log.links()
        restored = channel_log.restore_all(log)
    finally:
        locked.chmod(0o700)

    assert isinstance(listed, Unlisted) and "PermissionError" in listed.reason
    assert restored == listed


def test_the_default_root_is_under_the_configuration_directory_and_not_under_boards() -> None:
    from pptmstr import boardsync, settings

    assert channel_log.root().name == "channels"
    assert FileChannels().root == channel_log.root()
    assert settings.config_dir() / "boards" == boardsync.legacy_root()
    assert channel_log.root().parent == boardsync.legacy_root().parent


def test_a_charter_round_trips_byte_for_byte(tmp_path: Path) -> None:
    charter = 'quotes " and \\ backslash, a lone \udc80 surrogate, \x00 and\nnewline'
    log = FileChannels(tmp_path)
    assert log.append(K1, _created(charter=charter)) == Appended()

    (read,) = log.read(K1).facts
    assert isinstance(read, LinkCreated) and read.charter == charter


def test_the_longest_charter_of_the_costliest_characters_still_fits_a_record(
    tmp_path: Path,
) -> None:
    """``CHARTER_CHARS``' reason: what ``app.link_leads`` lets through always lands."""
    for costly in ("\U0001f600", "\udc80", "\x00", '"', "\\"):
        charter = costly * channel_log.CHARTER_CHARS
        size = len(codec.encode(channel_facts.encode(_created(charter=charter))).encode("utf-8"))
        assert size < journal_files.MAX_RECORD_BYTES // 4, costly
        assert (
            FileChannels(tmp_path).append(
                LinkKey("brand", f"k{ord(costly)}"), _created(f"k{ord(costly)}", charter=charter)
            )
            == Appended()
        )


# -- the fold -----------------------------------------------------------------------


def test_the_fold_closes_the_link_and_a_second_close_agrees() -> None:
    """Two windows that each closed the link agree; closing is idempotent."""
    facts = (
        _created("k1", 1.0),
        LinkClosed(at=2.0, channel_id="k1"),
        LinkClosed(at=3.0, channel_id="k1"),
    )
    folded = channel_facts.restore(K1, facts)

    assert folded.channel is not None
    assert (folded.channel.name, folded.channel.closed_at) == ("brand", 2.0)
    assert folded.channel.members == frozenset({A, B})
    assert channel_facts.assess(folded) == Whole()


@pytest.mark.parametrize(
    ("facts", "field"),
    [
        # Two windows each wrote the creation.
        ((_created("k1"), _created("k1", 2.0)), "contested"),
        # A fact about a link this log is not.
        ((_created("k1"), _created("k2")), "stray"),
        ((_created("k1"), LinkClosed(at=2.0, channel_id="k2")), "stray"),
        # A close before anything was created.
        ((LinkClosed(at=1.0, channel_id="k1"),), "stray"),
    ],
)
def test_a_fact_one_reducer_could_not_have_appended_makes_the_log_short(
    facts: tuple[channel_facts.Fact, ...], field: str
) -> None:
    folded = channel_facts.restore(K1, facts)

    assert len(getattr(folded, field)) == 1
    assert folded.channel is None or folded.channel.id == "k1"
    assert isinstance(channel_facts.assess(folded), Short)


@pytest.mark.parametrize("members", [(A,), (A, A), (A, B, C), ()])
def test_a_link_that_is_not_a_pair_is_not_restored(members: tuple[str, ...]) -> None:
    """Decided 7 on restore: a record of a link wider than a pair makes nothing live."""
    folded = channel_facts.restore(K1, (_created(members=members),))

    assert folded.channel is None
    state = channel_facts.assess(folded)
    assert isinstance(state, Short)
    assert f"a link of {len(set(members))} member(s), where a link joins 2" in state.reason


# -- the startup read ---------------------------------------------------------------


def _restored(log: ChannelLog) -> dict[LinkKey, channel_log.Restored]:
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)
    return {r.link: r for r in restored}


def test_a_name_is_linked_again_under_a_fresh_log_whatever_became_of_the_last(
    tmp_path: Path,
) -> None:
    """
    A closed link and a stopped one under "brand" leave the name free: the
    one live link under it is restored, and neither earlier log stands in its
    way.
    """
    log = FileChannels(tmp_path)
    stopped, live = LinkKey("brand", "k2"), LinkKey("brand", "k3")
    for link, fact in (
        (K1, _created("k1")),
        (K1, LinkClosed(at=2.0, channel_id="k1")),
        (stopped, _created("k2", 3.0)),
        (stopped, RecordingStopped(at=4.0, reason="disk full")),
        (live, _created("k3", 5.0)),
    ):
        assert log.append(link, fact) == Appended()

    restored = _restored(log)

    closed, made = restored[K1].channel, restored[live].channel
    assert restored[K1].withheld is None and closed is not None and not closed.live
    assert restored[stopped].withheld == "its log was stopped: its writer stopped: disk full"
    assert restored[live].withheld is None and made is not None and made.live


def test_two_live_links_under_one_name_are_both_withheld(tmp_path: Path) -> None:
    """Two windows each linked the name; neither is trusted over the other."""
    log = FileChannels(tmp_path)
    other = LinkKey("brand", "k2")
    assert log.append(K1, _created("k1")) == Appended()
    assert log.append(other, _created("k2")) == Appended()
    assert log.append(LinkKey("ops", "k3"), _created("k3")) == Appended()

    restored = _restored(log)

    for link in (K1, other):
        assert restored[link].state == Whole()
        assert restored[link].withheld == "2 links under #brand are live at once"
    assert restored[LinkKey("ops", "k3")].withheld is None


def test_an_empty_links_directory_restores_nothing(tmp_path: Path) -> None:
    (tmp_path / "brand" / "k1").mkdir(parents=True)

    assert _restored(FileChannels(tmp_path))[K1].withheld == "its log holds no link"


def test_startup_reads_each_log_once(tmp_path: Path) -> None:
    """A log's links and its state come from one read, so they cannot disagree."""
    inner = FileChannels(tmp_path)
    for link in (K1, LinkKey("ops", "k2")):
        assert inner.append(link, _created(link.link_id)) == Appended()
    asked: list[str] = []

    class Counting:
        def links(self, name: str | None = None) -> tuple[LinkKey, ...] | Unlisted:
            asked.append("links")
            return inner.links(name)

        def append(self, link: LinkKey, fact: channel_facts.Fact) -> Appended | NotAppended:
            raise AssertionError("startup appends nothing")

        def read(self, link: LinkKey) -> Read:
            asked.append(f"read {link.name}")
            return inner.read(link)

        def state(self, link: LinkKey) -> channel_facts.ChannelState:
            asked.append(f"state {link.name}")
            return inner.state(link)

    channel_log.restore_all(Counting())

    assert asked == ["links", "read brand", "read ops"]


# -- what the store's steps write ---------------------------------------------------


def _running(store: Store, *sessions: str) -> None:
    for sid in sessions:
        store.apply(AgentSpawned((sid, None), None, "lead", "m", 0.0))


def _linked(channel_id: str = "k1") -> ChannelLinked:
    return ChannelLinked(channel_id, "brand", frozenset({A, B}), "the brand work", 10.0)


def _step(store: Store, intent: object) -> tuple[Snapshot, Snapshot]:
    before = store.snapshot()
    store.apply(intent)  # type: ignore[arg-type]
    return before, store.snapshot()


def test_a_link_and_its_close_are_the_facts_the_store_settled() -> None:
    store = Store()
    _running(store, A, B)

    before, after = _step(store, _linked())
    assert channel_facts.outcomes(before, _linked(), after) == (
        (K1, LinkCreated(10.0, "k1", (A, B), "the brand work")),
    )

    closing = ChannelClosed("k1", 20.0)
    before, after = _step(store, closing)
    assert channel_facts.outcomes(before, closing, after) == ((K1, LinkClosed(20.0, "k1")),)

    # Closed already: nothing more is written.
    before, after = _step(store, ChannelClosed("k1", 30.0))
    assert channel_facts.outcomes(before, ChannelClosed("k1", 30.0), after) == ()


def test_a_refused_link_writes_nothing() -> None:
    store = Store()
    _running(store, A)  # ``B`` is not running
    refused = _linked()

    before, after = _step(store, refused)

    assert after.channels == {}
    assert channel_facts.outcomes(before, refused, after) == ()


def _live_link() -> Snapshot:
    """``test_boardfacts``' two running sessions, with one live link between them."""
    both = frozenset({bf.S, bf.Z})
    snap, _ = store_apply(bf.started(), ChannelLinked("k1", "brand", both, "charter", 1.0), 1.0)
    assert snap.channels["k1"].live
    return snap


# One instance of each intent, drawn by ``test_boardfacts``' makers except where
# a draw over the live link would not reach the arm that writes.
_REPRESENTATIVE: dict[type, Intent] = {
    ChannelLinked: ChannelLinked("k2", "ops", frozenset({bf.S, bf.Z}), "the ops work", 5.0),
    ChannelClosed: ChannelClosed("k1", 5.0),
    # A pause is written beside the log (``paused_facts``), never in it.
    LinkPaused: LinkPaused("k1", bf.Z, "the PR merges", bf.S, 9.0, "", 5.0, (bf.S, None)),
    LinkPauseLifted: LinkPauseLifted("k1", 5.0),
}

# What each writes over ``_live_link()``. Every intent not named writes nothing.
_WRITES: dict[type, tuple[tuple[LinkKey, channel_facts.Known], ...]] = {
    ChannelLinked: ((LinkKey("ops", "k2"), LinkCreated(5.0, "k2", (bf.S, bf.Z), "the ops work")),),
    ChannelClosed: ((LinkKey("brand", "k1"), LinkClosed(5.0, "k1")),),
}


@pytest.mark.parametrize("kind", get_args(Intent), ids=lambda kind: kind.__name__)
def test_only_a_link_and_its_close_write_a_link_log(kind: type) -> None:
    before = _live_link()
    intent = _REPRESENTATIVE.get(kind) or bf._MAKERS[kind](random.Random(0), before, 5.0)
    assert type(intent) is kind
    after, _ = store_apply(before, intent, 5.0)

    assert channel_facts.outcomes(before, intent, after) == _WRITES.get(kind, ())


def test_no_generated_step_writes_a_link_log_but_a_link_or_its_close() -> None:
    written: set[type] = set()
    for seed in range(4):
        snap = bf.started()
        for step in bf.steps(seed):
            if channel_facts.outcomes(snap, step.intent, step.after):
                written.add(type(step.intent))
            snap = step.after
    assert written == {ChannelLinked, ChannelClosed}


def _arms(function: ast.FunctionDef) -> tuple[set[str], ast.match_case]:
    """The class names ``function``'s one ``match`` has a case for, and its last case."""
    (match,) = [node for node in ast.walk(function) if isinstance(node, ast.Match)]
    names: set[str] = set()
    for case in match.cases:
        for pattern in ast.walk(case.pattern):
            if isinstance(pattern, ast.MatchClass) and isinstance(pattern.cls, ast.Name):
                names.add(pattern.cls.id)
    return names, match.cases[-1]


def test_every_intent_has_a_case_in_outcomes_and_the_default_is_assert_never() -> None:
    """
    mypy is what refuses an intent with no case; this says the same in the suite,
    so an intent added to the union is a failure here until ``outcomes`` says
    what it writes.
    """
    module = ast.parse(Path(channel_facts.__file__).read_text(encoding="utf-8"))
    (function,) = [
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "outcomes"
    ]
    names, last = _arms(function)

    assert names == {kind.__name__ for kind in get_args(Intent)}
    assert isinstance(last.pattern, ast.MatchAs) and last.pattern.pattern is None
    assert ast.unparse(last.body[0]) == "assert_never(intent)"


# -- the appender -------------------------------------------------------------------


class _Failing:
    """A log whose first append of a fact to one link fails; every other lands."""

    def __init__(self, inner: ChannelLog, failing: LinkKey) -> None:
        self.inner, self.failing = inner, failing
        self.fail = True

    def links(self, name: str | None = None) -> tuple[LinkKey, ...] | Unlisted:
        return self.inner.links(name)

    def append(self, link: LinkKey, fact: channel_facts.Fact) -> Appended | NotAppended:
        if link == self.failing and self.fail and not isinstance(fact, RecordingStopped):
            self.fail = False
            return NotAppended("no space left on device")
        return self.inner.append(link, fact)

    def read(self, link: LinkKey) -> Read:
        return self.inner.read(link)

    def conversation(self, link: LinkKey) -> channel_facts.Conversation:
        # A sweep reads the conversation of each link it closes, and one it
        # cannot read is told as unknown: this log fails appends, not reads.
        return self.inner.conversation(link)

    def state(self, link: LinkKey) -> channel_facts.ChannelState:
        return self.inner.state(link)


def test_the_writer_appends_off_the_calling_thread_and_reports_each_fact(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    writer = channel_log.ChannelWriter(log)
    writer.submit(K1, _created())
    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))

    reports = writer.close()

    assert reports == (
        Outcome(K1, _created(), Appended()),
        Outcome(K1, LinkClosed(at=2.0, channel_id="k1"), Appended()),
    )
    assert log.read(K1).facts == (_created(), LinkClosed(at=2.0, channel_id="k1"))
    after = channel_log.ChannelWriter(log)
    after.close()
    after.submit(K1, _created("k2"))
    (late,) = after.drain()
    assert isinstance(late, Outcome) and isinstance(late.result, NotAppended)


@pytest.fixture
def retry_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """The writer's held facts are due again at once."""
    monkeypatch.setattr(channel_log, "RETRY_SECONDS", 0.0)


def test_a_fact_that_does_not_land_is_held_and_its_links_later_facts_wait_behind_it(
    tmp_path: Path,
) -> None:
    """
    The link landed, its close did not: the close is held, the link's next
    fact tries it again and then waits behind it, and the writer says how far
    the link is behind.
    Another link is untouched. At close the held facts are tried once more,
    land in the order submitted, and the link restores closed.
    """
    inner = FileChannels(tmp_path)
    other = LinkKey("ops", "k2")
    assert inner.append(K1, _created()) == Appended()
    log = _Full(inner, K1)
    writer = channel_log.ChannelWriter(log)
    closed, again = LinkClosed(at=2.0, channel_id="k1"), LinkClosed(at=3.0, channel_id="k1")
    writer.submit(K1, closed)
    writer.submit(other, _created("k2"))
    writer.submit(K1, again)
    first, second, later = _outcomes(_settled(writer, 3))

    assert first == Outcome(K1, closed, channel_log.Deferred("no space left on device"))
    assert second == Outcome(other, _created("k2"), Appended())
    assert isinstance(later.result, channel_log.Deferred)
    assert later.fact == again and "held behind 1 earlier" in later.result.reason
    behind = writer.behind(K1)
    assert behind is not None and behind.waiting == 2 and "no space left" in behind.reason
    assert writer.behind(other) is None
    assert inner.read(K1).facts == (_created(),)
    # The second was tried behind the first: the link's next fact tries what it holds.
    assert log.tries == 2

    log.fail = False
    reports = writer.close()

    assert reports == (Outcome(K1, closed, Appended()), Outcome(K1, again, Appended()))
    assert inner.read(K1).facts == (_created(), closed, again)
    assert writer.behind(K1) is None
    closed_link = _restored(inner)[K1].channel
    assert closed_link is not None and not closed_link.live


def test_a_held_fact_is_tried_again_on_the_drain_that_finds_it_due(
    tmp_path: Path, retry_now: None
) -> None:
    """
    No later fact is submitted for the link: the owner's every-frame ``drain``
    is what tries the held one again, for as long as it fails, and recording
    the link never ends. Once the disk takes it, it lands, is reported, and
    the link is no longer behind.
    """
    inner = FileChannels(tmp_path)
    log = _Full(inner, K1)
    writer = channel_log.ChannelWriter(log)
    writer.submit(K1, _created())
    (held,) = _settled(writer, 1)
    assert isinstance(held, Outcome) and isinstance(held.result, channel_log.Deferred)

    tries = log.tries
    deadline = time.monotonic() + 5.0
    while log.tries < tries + 3:
        assert time.monotonic() < deadline, "the held fact was never tried again"
        assert writer.drain() == ()
        time.sleep(0.005)
    assert writer.behind(K1) is not None
    log.fail = False
    (landed,) = _settled(writer, 1)
    writer.close()

    assert landed == Outcome(K1, _created(), Appended())
    assert writer.behind(K1) is None
    assert inner.read(K1).facts == (_created(),)


def test_a_fact_still_held_at_close_is_reported_not_written(tmp_path: Path) -> None:
    """Tried once more within close's bound, and then said, with why it last failed."""
    inner = FileChannels(tmp_path)
    writer = channel_log.ChannelWriter(_Full(inner, K1))
    writer.submit(K1, _created())
    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))
    assert len(_settled(writer, 2)) == 2

    reports = _outcomes(writer.close())

    assert [r.fact for r in reports] == [_created(), LinkClosed(at=2.0, channel_id="k1")]
    for report in reports:
        assert isinstance(report.result, NotAppended) and not report.result.retry
        assert "held when the writer closed" in report.result.reason
        assert "no space left on device" in report.result.reason
    assert inner.read(K1).facts == ()


def test_an_append_that_raises_is_held_and_tried_again(tmp_path: Path) -> None:
    inner = FileChannels(tmp_path)

    class Raising(_Failing):
        def append(self, link: LinkKey, fact: channel_facts.Fact) -> Appended | NotAppended:
            if self.fail:
                self.fail = False
                raise OSError("the mount went away")
            return self.inner.append(link, fact)

    writer = channel_log.ChannelWriter(Raising(inner, K1))
    writer.submit(K1, _created())
    reports = _outcomes(writer.close())

    assert [r.result for r in reports] == [
        channel_log.Deferred("OSError: the mount went away"),
        Appended(),
    ]
    assert inner.read(K1).facts == (_created(),)


def test_a_fact_no_try_can_land_is_said_once_and_the_links_later_facts_go_on(
    tmp_path: Path,
) -> None:
    """
    A message too large for any record is refused for good, and not held:
    holding the link's later facts behind it would end the link's recording.
    """
    log = FileChannels(tmp_path)
    writer = channel_log.ChannelWriter(log)
    huge = _posted("m1", body="x" * journal_files.MAX_RECORD_BYTES)
    writer.submit(K1, _created())
    writer.submit(K1, huge)
    writer.submit(K1, _posted("m2"))

    made, refused, sent = _outcomes(writer.close())

    assert made.result == Appended() and sent.result == Appended()
    assert isinstance(refused.result, NotAppended) and not refused.result.retry
    assert "a record may be" in refused.result.reason
    conversation = log.conversation(K1)
    assert conversation.kept and conversation.said == (_posted("m2"),)


def test_a_fact_written_behind_a_break_is_not_written_twice(tmp_path: Path) -> None:
    """
    ``files.append`` landed it, past a missing ordinal: on disk where no read
    reaches it. Another try would put it there twice, so none is made.
    """
    log = FileChannels(tmp_path)
    directory = tmp_path / "brand" / "k1"
    for fact in (_created(), _newer()):
        assert log.append(K1, fact) == Appended()
    (directory / "00000000.json").unlink()
    writer = channel_log.ChannelWriter(log)
    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))

    (outcome,) = _outcomes(writer.close())

    assert isinstance(outcome.result, NotAppended) and not outcome.result.retry
    assert "behind a break" in outcome.result.reason
    assert sorted(p.name for p in directory.iterdir() if p.is_file()) == [
        "00000001.json",
        "00000002.json",
    ]


def _worker(writer: channel_log.ChannelWriter) -> threading.Thread:
    worker = writer._serial._worker
    assert worker is not None
    return worker


def _joined(writer: channel_log.ChannelWriter) -> None:
    worker = _worker(writer)
    worker.join(10)
    assert not worker.is_alive()


def test_a_fact_the_worker_never_took_up_is_reported_not_written_and_never_lands(
    tmp_path: Path,
) -> None:
    """
    The worker is held before its first ``get``, so at ``close`` the oldest
    fact is pending and not in flight. "May still reach disk" would be a guess
    there; "not written" is what the worker then does.
    """
    log = FileChannels(tmp_path)
    writer = channel_log.ChannelWriter(log)
    waiting, release = threading.Event(), threading.Event()

    class Held(queue.SimpleQueue[tuple[LinkKey, channel_facts.Fact] | None]):
        def get(
            self, block: bool = True, timeout: float | None = None
        ) -> tuple[LinkKey, channel_facts.Fact] | None:
            waiting.set()
            assert release.wait(30)
            return super().get(block, timeout)

    writer._serial._queue = Held()
    writer.submit(K1, _created())
    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))
    assert waiting.wait(10)

    reports = writer.close(timeout=0.05)
    release.set()
    _joined(writer)

    queued = NotAppended("still queued when the writer closed; not written", retry=False)
    assert reports == (
        Outcome(K1, _created(), queued),
        Outcome(K1, LinkClosed(at=2.0, channel_id="k1"), queued),
    )
    assert log.read(K1).facts == ()


class _Wedged(_Failing):
    """A log whose append of one fact waits for ``release``; every other lands."""

    def __init__(self, inner: ChannelLog, wedged: channel_facts.Fact) -> None:
        super().__init__(inner, LinkKey("none", "k0"))
        self.wedged = wedged
        self.entered, self.release = threading.Event(), threading.Event()

    def append(self, link: LinkKey, fact: channel_facts.Fact) -> Appended | NotAppended:
        if fact == self.wedged:
            self.entered.set()
            assert self.release.wait(30)
        return self.inner.append(link, fact)


def test_close_gives_up_at_its_bound_and_names_every_fact_that_did_not_land(
    tmp_path: Path,
) -> None:
    inner = FileChannels(tmp_path)
    links = [LinkKey(f"name{n}", f"k{n}") for n in range(4)]
    facts = [_created(link.link_id, float(n)) for n, link in enumerate(links)]
    log = _Wedged(inner, facts[1])
    writer = channel_log.ChannelWriter(log)
    for link, fact in zip(links, facts, strict=True):
        writer.submit(link, fact)
    assert log.entered.wait(10)

    began = time.monotonic()
    reports = writer.close(timeout=0.2)
    took = time.monotonic() - began

    assert 0.15 < took < 5
    outcomes = _outcomes(reports)
    assert len(outcomes) == len(reports)
    assert [(o.link, o.fact) for o in outcomes] == list(zip(links, facts, strict=True))
    assert outcomes[0].result == Appended()
    assert all(isinstance(o.result, NotAppended) for o in outcomes[1:])
    in_flight, *queued = (
        o.result.reason for o in outcomes[1:] if isinstance(o.result, NotAppended)
    )
    assert "may still reach disk" in in_flight
    assert queued and all("not written" in reason for reason in queued)

    log.release.set()
    _joined(writer)
    assert [inner.read(link).facts for link in links[2:]] == [(), ()]


def test_a_fact_submitted_after_close_is_reported_and_not_appended(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    writer = channel_log.ChannelWriter(log)
    writer.submit(K1, _created())
    writer.close()

    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))

    assert writer.drain() == (
        Outcome(
            K1,
            LinkClosed(at=2.0, channel_id="k1"),
            NotAppended("submitted after the writer was closed", retry=False),
        ),
    )
    assert log.read(K1).facts == (_created(),)


def test_closing_a_writer_that_was_never_used_starts_no_thread_and_makes_nothing(
    tmp_path: Path,
) -> None:
    writer = channel_log.ChannelWriter(FileChannels(tmp_path / "channels"))

    assert writer.close() == ()
    assert writer._serial._worker is None
    assert list(tmp_path.iterdir()) == []


# -- linking a name closes what was left under it ------------------------------------


def _link(log: ChannelLog, made: LinkKey) -> tuple[channel_log.Report, ...]:
    """The operator's link of ``made``, as the writer appends it."""
    writer = channel_log.ChannelWriter(log)
    writer.submit(made, _created(made.link_id, 5.0))
    return writer.close()


def _closes(reports: Iterable[channel_log.Report]) -> list[SweptClose]:
    """Every close the sweeps in ``reports`` made or tried, in order."""
    return [
        c for r in reports if isinstance(r, Swept) and isinstance(r.closes, tuple) for c in r.closes
    ]


def _outcomes(reports: Iterable[channel_log.Report]) -> list[Outcome]:
    """The submitted facts' outcomes in ``reports``, in order."""
    return [r for r in reports if isinstance(r, Outcome)]


@pytest.mark.skipif(not _unlistable(), reason="root reads any directory")
def test_a_link_withheld_by_a_read_error_is_closed_by_the_next_link_of_its_name(
    tmp_path: Path,
) -> None:
    """
    RV4b's R1: k1's directory cannot be read at one start, so k1 is withheld
    and never reaches the store, and the operator links the name again as k2.
    Once k1 reads again, k1 is closed and k2 alone is live -- not two live
    links under one name, withheld at every start from then on.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    (tmp_path / "brand" / "k1").chmod(0)
    try:
        withheld = _restored(log)[K1].withheld
    finally:
        (tmp_path / "brand" / "k1").chmod(0o700)
    assert withheld is not None and "its directory cannot be listed" in withheld
    k2 = LinkKey("brand", "k2")

    reports = _link(log, k2)

    assert reports == (
        Swept(k2, (SweptClose(K1, _created().at, Appended()),)),
        Outcome(k2, _created("k2", 5.0), Appended()),
    )
    restored = _restored(log)
    closed, made = restored[K1].channel, restored[k2].channel
    assert restored[K1].withheld is None and closed is not None and not closed.live
    assert restored[k2].withheld is None and made is not None and made.live


def test_a_link_withheld_by_a_newer_kind_gets_its_close_for_the_newer_build(
    tmp_path: Path,
) -> None:
    """
    k1 holds a kind this build does not define, so it is withheld here; the
    operator links the name again. The close lands behind the newer record,
    so a newer build reading k1 finds it closed and k2 the one live link.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, _newer()) == Appended()

    _link(log, LinkKey("brand", "k2"))

    facts = log.read(K1).facts
    assert facts[:2] == (_created(), _newer()) and isinstance(facts[2], LinkClosed)
    assert _restored(log)[LinkKey("brand", "k2")].withheld is None


def test_two_live_links_under_one_name_are_both_closed_by_the_next_link(tmp_path: Path) -> None:
    """
    Two windows each linked the name, so both links are withheld. The next
    link of the name closes both, and after a restart it alone is live. A
    link under another name, and a link closed already, get nothing.
    """
    log = FileChannels(tmp_path)
    k2, k3, gone = (LinkKey("brand", i) for i in ("k2", "k3", "k0"))
    ops = LinkKey("ops", "k9")
    for link, fact in (
        (K1, _created("k1")),
        (k2, _created("k2")),
        (gone, _created("k0")),
        (gone, LinkClosed(at=2.0, channel_id="k0")),
        (ops, _created("k9")),
    ):
        assert log.append(link, fact) == Appended()
    assert _restored(log)[K1].withheld == "2 links under #brand are live at once"

    reports = _link(log, k3)

    swept, made = reports
    assert isinstance(swept, Swept) and swept.made == k3
    assert [(c.link, c.result) for c in _closes(reports)] == [(K1, Appended()), (k2, Appended())]
    assert isinstance(made, Outcome) and made.link == k3 and made.result == Appended()
    restored = _restored(log)
    assert {link for link, r in restored.items() if r.channel and r.channel.live} == {k3, ops}
    assert all(r.withheld is None for r in restored.values())
    assert len(log.read(gone).facts) == 2


def test_a_close_that_does_not_land_is_held_and_the_new_link_is_made_once_it_lands(
    tmp_path: Path,
) -> None:
    """
    k1's close fails: it is held for k1 as any fact is, and the sweep says
    so; k2's creation is held until it lands. The close lands on its next
    try, then k2's creation, and k1 restores closed.
    """
    inner = FileChannels(tmp_path)
    assert inner.append(K1, _created()) == Appended()
    k2 = LinkKey("brand", "k2")

    swept, waits, landed, made = _link(_Failing(inner, K1), k2)

    # The sweep's, of an earlier link made when its log says; not a close of k2.
    assert isinstance(swept, Swept) and swept.made == k2
    (close,) = _closes((swept,))
    assert close == SweptClose(K1, _created().at, channel_log.Deferred("no space left on device"))
    assert isinstance(waits, Outcome) and waits.link == k2
    assert isinstance(waits.result, channel_log.Deferred)
    assert "close of earlier link(s) k1 under #brand" in waits.result.reason
    assert "no space left on device" in waits.result.reason
    assert isinstance(landed, Outcome) and landed.link == K1 and landed.result == Appended()
    assert isinstance(landed.fact, LinkClosed)
    assert made == Outcome(k2, _created("k2", 5.0), Appended())
    restored = _restored(inner)
    closed = restored[K1].channel
    assert restored[K1].withheld is None and closed is not None and not closed.live
    assert restored[k2].withheld is None


def test_links_that_cannot_be_listed_close_nothing_and_the_new_link_is_still_made(
    tmp_path: Path,
) -> None:
    inner = FileChannels(tmp_path)
    assert inner.append(K1, _created()) == Appended()
    k2 = LinkKey("brand", "k2")

    class Unlistable(_Failing):
        def links(self, name: str | None = None) -> tuple[LinkKey, ...] | Unlisted:
            raise OSError("the mount went away")

    unlisted, made = _link(Unlistable(inner, LinkKey("none", "k0")), k2)

    assert isinstance(unlisted, Swept) and unlisted.made == k2
    assert isinstance(unlisted.closes, Unlisted)
    assert "the mount went away" in unlisted.closes.reason
    assert made == Outcome(k2, _created("k2", 5.0), Appended())
    assert inner.read(K1).facts == (_created(),)


# The records a sweep left on disk with the clock at ``_SWEEP_AT``, captured from
# the writer as it was when a sweep close was reported as an ``Outcome``. The
# report is in-process only; what the sweep writes is the same record as then.
_SWEEP_AT = 1_700_000_000.25
_CREATED_K1 = (
    b'{"kind": "link-created", "at": 1.0, "channel_id": "k1", "members": ["sess-a", "sess-b"],'
    b' "charter": "the brand work"}\n'
)
_CREATED_K2 = (
    b'{"kind": "link-created", "at": 5.0, "channel_id": "k2", "members": ["sess-a", "sess-b"],'
    b' "charter": "the brand work"}\n'
)
_CLOSED_K1 = b'{"kind": "link-closed", "at": 1700000000.25, "channel_id": "k1"}\n'
_LOGS = {
    "landed": {
        "k1": {"00000000.json": _CREATED_K1, "00000001.json": _CLOSED_K1, "messages": {}},
        "k2": {"00000000.json": _CREATED_K2, "messages": {}},
    },
    # Held, and landed on the try ``close`` makes: the same record.
    "failed": {
        "k1": {"00000000.json": _CREATED_K1, "00000001.json": _CLOSED_K1, "messages": {}},
        "k2": {"00000000.json": _CREATED_K2, "messages": {}},
    },
    # Nothing is tried on k1: the name's links could not be listed.
    "unlisted": {
        "k1": {"00000000.json": _CREATED_K1, "messages": {}},
        "k2": {"00000000.json": _CREATED_K2, "messages": {}},
    },
}


class _NameUnlistable(_Failing):
    """``_Failing``, whose name directories cannot be listed."""

    def links(self, name: str | None = None) -> tuple[LinkKey, ...] | Unlisted:
        if name is not None:
            raise OSError("the mount went away")
        return self.inner.links(name)


@pytest.mark.parametrize("close", ["landed", "failed", "unlisted"])
def test_a_sweep_writes_the_records_it_wrote_before_its_report_was_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, close: str
) -> None:
    """
    The sweep's report became a ``Swept`` of its own; its records did not
    change. A close that lands is the same ``link-closed`` record, and so is
    one held and landed later. A sweep that could list nothing writes nothing
    to the earlier link, and the new link's creation is the same record.
    """
    inner = FileChannels(tmp_path)
    assert inner.append(K1, _created()) == Appended()
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    logs: dict[str, ChannelLog] = {
        "landed": inner,
        "failed": _Failing(inner, K1),
        "unlisted": _NameUnlistable(inner, LinkKey("none", "k0")),
    }

    reports = _link(logs[close], LinkKey("brand", "k2"))

    # A held close holds the creation: both land on the try ``close`` makes.
    assert [type(r) for r in reports] == [Swept, Outcome] + [Outcome] * 2 * (close == "failed")
    swept = reports[0]
    assert isinstance(swept, Swept)
    # Each case reaches the path it names.
    if close == "unlisted":
        assert isinstance(swept.closes, Unlisted)
    else:
        (made,) = _closes(reports)
        assert isinstance(made.result, Appended if close == "landed" else channel_log.Deferred)
        assert made.marker is None
    assert sorted(p.name for p in (tmp_path / "brand").iterdir()) == ["k1", "k2"]
    assert {d: _bytes(tmp_path / "brand" / d) for d in ("k1", "k2")} == _LOGS[close]


def _bytes(directory: Path) -> dict[str, object]:
    """Every file under ``directory`` by name, and every directory as its own ``_bytes``."""
    return {
        p.name: _bytes(p) if p.is_dir() else p.read_bytes() for p in sorted(directory.iterdir())
    }


def _torn(log: FileChannels, directory: Path) -> None:
    assert log.append(K1, _created()) == Appended()
    _write(directory, 1, "not JSON at all")


def _malformed(log: FileChannels, directory: Path) -> None:
    _write(directory, 0, json.dumps({"kind": "link-created", "at": 1.0, "channel_id": "k1"}))


def _gap(log: FileChannels, directory: Path) -> None:
    for fact in (_created(), _newer(), _newer()):
        assert log.append(K1, fact) == Appended()
    (directory / "00000001.json").unlink()


def _stopped(log: FileChannels, directory: Path) -> None:
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, RecordingStopped(at=2.0, reason="the disk was full")) == Appended()


def _closed(log: FileChannels, directory: Path) -> None:
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, LinkClosed(at=2.0, channel_id="k1")) == Appended()


def _contested(log: FileChannels, directory: Path) -> None:
    for fact in (_created(), _created(at=2.0)):
        assert log.append(K1, fact) == Appended()


def _stray(log: FileChannels, directory: Path) -> None:
    assert log.append(K1, _created("k7")) == Appended()


@pytest.mark.parametrize(
    "make",
    [_torn, _malformed, _gap, _stopped, _closed, _contested, _stray],
    ids=lambda f: f.__name__,
)
def test_a_relink_leaves_a_log_that_can_never_be_live_byte_for_byte(
    tmp_path: Path, make: Callable[[FileChannels, Path], None]
) -> None:
    """
    RV4c F3 and F5(a). Damage no read gets past, a stop marker, a close, a
    second creation and a fact about another link each rule the link out for
    good, so a close appended to it is a record and nothing more -- at every
    relink of the name. Two relinks leave the log as it was.
    """
    log = FileChannels(tmp_path)
    directory = tmp_path / "brand" / "k1"
    make(log, directory)
    before = _bytes(directory)
    assert channel_facts.owes_close(K1, log.read(K1)) is False

    for again in ("k2", "k3"):
        reports = _link(log, LinkKey("brand", again))
        assert all(c.link != K1 for c in _closes(reports))

    assert _bytes(directory) == before


class _Full(_Failing):
    """Every append to one link fails, and is counted, until ``fail`` is unset."""

    tries = 0

    def append(self, link: LinkKey, fact: channel_facts.Fact) -> Appended | NotAppended:
        if link == self.failing and self.fail:
            self.tries += 1
            return NotAppended("no space left on device")
        return self.inner.append(link, fact)


def _settled(writer: channel_log.ChannelWriter, count: int) -> list[channel_log.Report]:
    """The writer's next ``count`` reports, waited for."""
    got: list[channel_log.Report] = []
    deadline = time.monotonic() + 5.0
    while len(got) < count:
        assert time.monotonic() < deadline, got
        got.extend(writer.drain())
        time.sleep(0.005)
    return got


def test_a_link_held_behind_is_closed_by_a_relink_and_its_closes_land_in_order(
    tmp_path: Path,
) -> None:
    """
    The operator's close of k1 is held; then the name is linked again by the
    same writer. k1's log reads live -- its close is not on disk -- so the
    relink owes it a close too, which is held behind the first, and k2's
    creation is held until both land. Once the disk takes them both land,
    then k2's creation, and a second close of a closed link agrees.
    """
    inner = FileChannels(tmp_path)
    assert inner.append(K1, _created()) == Appended()
    log = _Full(inner, K1)
    writer = channel_log.ChannelWriter(log)
    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))
    (held,) = _settled(writer, 1)
    assert isinstance(held, Outcome) and isinstance(held.result, channel_log.Deferred)
    k2 = LinkKey("brand", "k2")

    writer.submit(k2, _created("k2", 5.0))
    swept, made = _settled(writer, 2)
    log.fail = False
    reports = writer.close()

    assert isinstance(swept, Swept)
    (close,) = _closes((swept,))
    assert close.link == K1 and isinstance(close.result, channel_log.Deferred)
    assert "held behind 1 earlier" in close.result.reason
    assert isinstance(made, Outcome) and made.link == k2
    assert isinstance(made.result, channel_log.Deferred)
    assert [(r.link, type(r.fact), r.result) for r in _outcomes(reports)] == [
        (K1, LinkClosed, Appended()),
        (K1, LinkClosed, Appended()),
        (k2, LinkCreated, Appended()),
    ]
    restored = _restored(inner)
    closed = restored[K1].channel
    assert restored[K1].withheld is None and closed is not None and not closed.live
    assert closed.closed_at == 2.0
    assert restored[k2].withheld is None


def test_a_relink_whose_earlier_close_never_lands_leaves_one_link_live_at_the_next_start(
    tmp_path: Path,
) -> None:
    """
    The operator's close of k1 is held and k1's log never takes it; the name
    is linked again as k2 by the same writer, which then closes with k1's
    closes still held. A fresh read of the directory, as the next start
    makes, finds exactly one of k1 and k2 live, so the name is not withheld.
    """
    inner = FileChannels(tmp_path)
    assert inner.append(K1, _created()) == Appended()
    writer = channel_log.ChannelWriter(_Full(inner, K1))
    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))
    (held,) = _settled(writer, 1)
    assert isinstance(held, Outcome) and isinstance(held.result, channel_log.Deferred)
    k2 = LinkKey("brand", "k2")

    writer.submit(k2, _created("k2", 5.0))
    swept, _ = _settled(writer, 2)
    waiting = writer.behind(k2)
    assert waiting is not None and "close of earlier link(s) k1" in waiting.reason
    assert inner.read(k2).facts == ()
    writer.close()

    assert isinstance(swept, Swept)
    (close,) = _closes((swept,))
    assert close.link == K1 and isinstance(close.result, channel_log.Deferred)
    restored = _restored(FileChannels(tmp_path))
    live = [
        r.link
        for r in restored.values()
        if r.link.name == "brand"
        and r.withheld is None
        and r.channel is not None
        and r.channel.live
    ]
    assert live == [K1], {r.link: r.withheld for r in restored.values()}


@pytest.mark.skipif(not _unlistable(), reason="root reads any file")
def test_a_log_that_cannot_be_read_now_is_closed_for_when_it_can(tmp_path: Path) -> None:
    """
    A record that cannot be opened is not damage: a later read may get past
    it and find the link live, so the relink closes it, and once the record
    reads again the link is closed.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    record = tmp_path / "brand" / "k1" / "00000000.json"
    record.chmod(0)
    try:
        read = log.read(K1)
        assert read.broken is not None and not read.damaged
        assert channel_facts.owes_close(K1, read) is True
        reports = _link(log, LinkKey("brand", "k2"))
    finally:
        record.chmod(0o600)

    assert [(c.link, c.result) for c in _closes(reports)] == [(K1, Appended())]
    closed = _restored(log)[K1].channel
    assert closed is not None and not closed.live


@pytest.mark.skipif(not _unlistable(), reason="root lists any directory")
def test_an_unlistable_directory_under_another_name_does_not_stop_the_sweep(
    tmp_path: Path,
) -> None:
    """RV4c F6: the sweep lists its own name's links and no other name's."""
    log = FileChannels(tmp_path)
    for link in (K1, LinkKey("ops", "k9")):
        assert log.append(link, _created(link.link_id)) == Appended()
    (tmp_path / "ops").chmod(0)
    try:
        assert isinstance(log.links(), Unlisted)
        reports = _link(log, LinkKey("brand", "k2"))
    finally:
        (tmp_path / "ops").chmod(0o700)

    assert [(c.link, c.result) for c in _closes(reports)] == [(K1, Appended())]
    assert [(r.link, r.result) for r in _outcomes(reports)] == [
        (LinkKey("brand", "k2"), Appended())
    ]


def test_a_link_of_a_newer_shape_is_closed_and_a_log_with_no_link_is_left(
    tmp_path: Path,
) -> None:
    """
    A link of three members is not this build's to restore, and may be a
    newer build's live one: it is closed. A directory with no record yet --
    a creation still being written -- is owed nothing now, and is not
    settled: once its creation lands, the next relink closes it.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created(members=(A, B, C))) == Appended()
    empty = LinkKey("brand", "k0")
    (tmp_path / "brand" / "k0").mkdir()
    writer = channel_log.ChannelWriter(log)

    writer.submit(LinkKey("brand", "k2"), _created("k2", 5.0))
    first = _settled(writer, 2)
    assert log.append(empty, _created("k0")) == Appended()
    writer.submit(LinkKey("brand", "k3"), _created("k3", 6.0))
    later = writer.close()

    assert [c.link.link_id for c in _closes(first)] == ["k1"]
    assert [c.link.link_id for c in _closes(later)] == ["k0", "k2"]
    assert [r.link.link_id for r in _outcomes((*first, *later))] == ["k2", "k3"]
    assert all(c.result == Appended() for c in _closes((*first, *later)))
    assert all(r.result == Appended() for r in _outcomes((*first, *later)))
    assert isinstance(log.read(K1).facts[-1], LinkClosed)


def test_a_sweep_close_is_never_before_its_links_creation(tmp_path: Path) -> None:
    """RV4c F8: a link made on a clock ahead of this one still closes after it began."""
    log = FileChannels(tmp_path)
    ahead = time.time() + 3600.0
    assert log.append(K1, _created(at=ahead)) == Appended()

    _link(log, LinkKey("brand", "k2"))

    closed = _restored(log)[K1].channel
    assert closed is not None and closed.closed_at is not None
    assert closed.closed_at >= closed.created_at == ahead


def test_a_writer_reads_a_settled_link_once(tmp_path: Path) -> None:
    """
    RV4c F9: the sweep reads every earlier link under the name, so it is
    bounded by not reading again one this writer has seen ruled out for good.
    """
    inner = FileChannels(tmp_path)
    for fact in (_created(), LinkClosed(at=2.0, channel_id="k1")):
        assert inner.append(K1, fact) == Appended()
    reads: list[LinkKey] = []

    class Counting(_Failing):
        def read(self, link: LinkKey) -> Read:
            reads.append(link)
            return self.inner.read(link)

    writer = channel_log.ChannelWriter(Counting(inner, LinkKey("none", "k0")))
    for again in ("k2", "k3", "k4"):
        writer.submit(LinkKey("brand", again), _created(again, 5.0))
    writer.close()

    # k2 is read once, by the sweep that closes it; k3 once, by k4's.
    assert sorted(reads) == [K1, LinkKey("brand", "k2"), LinkKey("brand", "k3")]


# -- the startup read's remaining edges ---------------------------------------------


def test_one_link_id_under_two_names_is_withheld_under_both(tmp_path: Path) -> None:
    """A directory copied by hand: the store would keep one of the two silently."""
    log = FileChannels(tmp_path)
    copy = LinkKey("ops", "k1")
    for link in (K1, copy):
        assert log.append(link, _created()) == Appended()

    restored = _restored(log)

    assert restored[K1].withheld == "its id is also a link's under #ops"
    assert restored[copy].withheld == "its id is also a link's under #brand"


def test_a_link_withheld_for_its_id_does_not_count_against_its_names_live_link(
    tmp_path: Path,
) -> None:
    """RV4c F7: only links that could be live are counted as live under a name."""
    log = FileChannels(tmp_path)
    sibling = LinkKey("brand", "k2")
    for link in (K1, LinkKey("ops", "k1"), sibling):
        assert log.append(link, _created(link.link_id)) == Appended()

    restored = _restored(log)

    assert restored[K1].withheld == "its id is also a link's under #ops"
    assert restored[sibling].withheld is None


# -- a conversation read back --------------------------------------------------------

_SAME = boardlog.Clock(wall=1_000.0, monotonic=1_000.0)


def _said_posted(mid: str, **fields: object) -> channel_facts.MessagePosted:
    values: dict[str, object] = {
        "at": 10.0,
        "channel_id": "k1",
        "message_id": mid,
        "sender": ("a",),
        "recipient": ("b",),
        "subject": "s",
        "body": "b",
        "basis": "read",
        "task_id": None,
        "needs_answer": True,
        "re": None,
        "quiet": False,
    }
    values.update(fields)
    return channel_facts.MessagePosted(**values)  # type: ignore[arg-type]


def test_a_conversation_folds_to_the_messages_the_store_filed() -> None:
    from pptmstr.model import Basis, ConcernState

    folded = channel_facts.conversation(
        K1,
        (
            _said_posted("c-1"),
            channel_facts.MessageEdited(11.0, "k1", "c-1", "rewritten"),
            _said_posted("c-2", basis=None),
            channel_facts.MessagesDelivered(12.0, "k1", ("c-1", "c-2")),
            channel_facts.MessageWithdrawn(13.0, "k1", "c-2"),
        ),
        _SAME,
    )

    assert folded.unplaced == 0
    one, two = folded.messages
    assert (one.id, one.sender, one.recipient, one.body, one.edited) == (
        "c-1",
        ("a", None),
        ("b", None),
        "rewritten",
        True,
    )
    assert (one.channel, one.link, one.basis, one.needs_answer) == ("brand", "k1", Basis.READ, True)
    assert (one.state, one.delivered_at) == (ConcernState.DELIVERED, 12.0)
    # Withdrawn by its sender after its lead was handed it: the delivery stands.
    assert (two.state, two.delivered_at, two.basis) == (ConcernState.WITHDRAWN, 12.0, None)
    assert two.withdrawn_reason is None and not two.withdrawal_told


def test_what_one_writer_could_not_have_appended_is_counted_and_changes_nothing() -> None:
    from pptmstr.model import ConcernState

    folded = channel_facts.conversation(
        K1,
        (
            _said_posted("c-1"),
            _said_posted("c-1", body="again"),  # a second posting of one id
            _said_posted("c-2", channel_id="k9"),  # about another link
            _said_posted("c-3", sender=("a", "b", "c")),  # a party no store wrote
            channel_facts.MessagesDelivered(12.0, "k1", ("c-1", "c-9")),  # c-9 never posted
            channel_facts.MessageEdited(13.0, "k1", "c-1", "late"),  # edited after delivery
            channel_facts.MessageWithdrawn(14.0, "k1", "c-1"),
            channel_facts.MessageWithdrawn(15.0, "k1", "c-1"),  # withdrawn twice
            Unrecognised(at=16.0, kind="link-message-pinned", text="{}"),
        ),
        _SAME,
    )

    assert folded.unplaced == 7
    (only,) = folded.messages
    assert (only.id, only.body, only.edited) == ("c-1", "b", False)
    assert only.state is ConcernState.WITHDRAWN and only.delivered_at == 12.0


def test_a_basis_this_build_does_not_define_reads_as_unstated() -> None:
    (message,) = channel_facts.conversation(
        K1, (_said_posted("c-1", basis="dreamt"),), _SAME
    ).messages
    assert message.basis is None


def test_a_conversation_is_moved_onto_the_stores_clock_and_never_past_the_reading() -> None:
    reading = boardlog.Clock(wall=5_000.0, monotonic=100.0)
    folded = channel_facts.conversation(
        K1,
        (
            _said_posted("c-1", at=4_900.0),
            _said_posted("c-2", at=6_000.0),  # a wall clock stepped back since it was written
            channel_facts.MessagesDelivered(4_950.0, "k1", ("c-1",)),
        ),
        reading,
    )
    one, two = folded.messages
    assert (one.posted_at, one.delivered_at) == (0.0, 50.0)
    assert two.posted_at < reading.monotonic


def test_a_peer_message_changed_by_a_step_is_said_on_its_link_and_team_mail_never() -> None:
    from pptmstr.intents import ConcernPosted, ConcernWithdrawn
    from pptmstr.model import Concern

    snap = Store().snapshot()
    for node in (("a", None), ("b", None)):
        snap, _ = store_apply(
            snap,
            AgentSpawned(node_id=node, parent=None, task="t", model="m", started_at=0.0, cwd="/w"),
            0.0,
        )
    message = Concern(
        "c-1", ("a", None), ("b", None), "s", "b", posted_at=1.0, channel="brand", link="k1"
    )
    team = Concern("c-2", ("a", None), ("a", None), "s", "b", posted_at=1.0, channel=None)
    for concern in (message, team):
        posted = ConcernPosted(("a", None), concern)
        after, _ = store_apply(snap, posted, 2.0)
        said = channel_facts.said(snap, posted, after, 2.0)
        assert [type(f) for _, f in said] == (
            [channel_facts.MessagePosted] if concern.is_peer else []
        )
        snap = after
    withdrawn = ConcernWithdrawn("c-1")
    after, _ = store_apply(snap, withdrawn, 3.0)
    assert channel_facts.said(snap, withdrawn, after, 3.0) == (
        (K1, channel_facts.MessageWithdrawn(3.0, "k1", "c-1")),
    )


def test_a_conversation_written_through_the_writer_reads_back_as_the_stores_mail(
    tmp_path: Path,
) -> None:
    """
    The whole path on disk: a link made, a message sent over it and handed over,
    each fact ``said`` derived appended by the writer, then a new process's
    read of the link and its conversation, folded back.
    """
    from pptmstr.channels.records import EVERY_CHANNEL
    from pptmstr.intents import PeerInboxRead, PeerSent

    snap = Store().snapshot()
    for node in ((A, None), (B, None)):
        snap, _ = store_apply(
            snap,
            AgentSpawned(node_id=node, parent=None, task="t", model="m", started_at=0.0, cwd="/w"),
            0.0,
        )
    writer = channel_log.ChannelWriter(FileChannels(tmp_path))
    clock = boardlog.Clock(wall=2.0**30, monotonic=2.0**30)
    intents: list[Intent] = [
        _linked(),
        PeerSent((A, None), "rq", "c-000000000001", "brand", "s", "b", 2.0, needs_answer=True),
        PeerInboxRead((B, None), "rq2", 3.0, EVERY_CHANNEL),
    ]
    for at, intent in enumerate(intents, start=1):
        after, _ = store_apply(snap, intent, float(at))
        for link, fact in channel_facts.outcomes(snap, intent, after):
            writer.submit(link, fact)
        for link, message in channel_facts.said(snap, intent, after, float(at)):
            writer.submit(link, message)
        snap = after
    assert all(isinstance(r, Outcome) and isinstance(r.result, Appended) for r in writer.close())

    log = FileChannels(tmp_path)
    (restored,) = channel_log.restore_all(log)  # type: ignore[misc]
    read = log.conversation(restored.link)
    assert read.kept and read.broken is None
    (message,) = channel_facts.conversation(restored.link, read.said, clock).messages
    assert message == snap.concerns["c-000000000001"]


# -- the message record's optional keys (msg-1, R10) --------------------------------


def _message_text(**over: object) -> str:
    payload: dict[str, object] = {
        "kind": "link-message-posted",
        "at": 5.0,
        "channel_id": "k1",
        "message_id": "c-000000000001",
        "sender": ["a"],
        "recipient": ["b"],
        "subject": "s",
        "body": "b",
        "basis": None,
        "task_id": None,
        "needs_answer": False,
        "re": None,
        "quiet": False,
    }
    payload.update(over)
    return json.dumps({k: v for k, v in payload.items() if v is not _ABSENT})


_ABSENT = object()


def test_only_the_keys_a_later_build_added_may_be_absent_from_a_message() -> None:
    record = codec.Unrecognised(5.0, "link-message-posted", _message_text())
    read = channel_facts.decode_message(record)
    assert isinstance(read, channel_facts.MessagePosted)
    assert (read.supersedes, read.status, read.as_of, read.as_of_wall, read.source) == (None,) * 5

    stated = codec.Unrecognised(
        5.0, "link-message-posted", _message_text(as_of="sent", as_of_wall=1_700_000_000.5)
    )
    read = channel_facts.decode_message(stated)
    assert isinstance(read, channel_facts.MessagePosted) and read.as_of_wall == 1_700_000_000.5

    # A key every build writes is still damage when it is missing, and a time is a time.
    missing = codec.Unrecognised(5.0, "link-message-posted", _message_text(quiet=_ABSENT))
    assert isinstance(channel_facts.decode_message(missing), channel_facts.Malformed)
    bad_time = codec.Unrecognised(5.0, "link-message-posted", _message_text(as_of_wall="noon"))
    assert isinstance(channel_facts.decode_message(bad_time), channel_facts.Malformed)


def test_a_key_written_null_is_told_from_a_key_never_written() -> None:
    added_later = {
        f.name
        for f in dataclasses.fields(channel_facts.MessagePosted)
        if f.default is not dataclasses.MISSING and f.name != "absent"
    }
    old = channel_facts.decode_message(
        codec.Unrecognised(5.0, "link-message-posted", _message_text())
    )
    null = channel_facts.decode_message(
        codec.Unrecognised(5.0, "link-message-posted", _message_text(**dict.fromkeys(added_later)))
    )
    named = channel_facts.decode_message(
        codec.Unrecognised(
            5.0,
            "link-message-posted",
            _message_text(**{**dict.fromkeys(added_later), "supersedes": "c-000000000002"}),
        )
    )
    assert isinstance(old, channel_facts.MessagePosted)
    assert isinstance(null, channel_facts.MessagePosted)
    assert isinstance(named, channel_facts.MessagePosted)
    assert old.absent == added_later and "supersedes" in old.absent
    assert null.absent == frozenset() and named.absent == frozenset()
    assert (old.supersedes, null.supersedes, named.supersedes) == (None, None, "c-000000000002")

    # It is what the reader saw, not what the sender said: the two read as the
    # same fact, fold to the same message, and neither writes it back.
    assert old == null
    assert channel_facts.conversation(K1, (old,), _SAME) == channel_facts.conversation(
        K1, (null,), _SAME
    )
    for fact in (old, null):
        written = channel_facts.encode(fact)
        assert isinstance(written, codec.Unrecognised)
        payload = json.loads(written.text)
        assert "absent" not in payload and added_later <= set(payload)
        again = channel_facts.decode_message(written)
        assert isinstance(again, channel_facts.MessagePosted) and again.absent == frozenset()


# -- a link's contracts are beside it (ct-1) -----------------------------------------


def test_a_build_from_before_contracts_reads_lists_and_sweeps_a_link_as_without_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    As for a conversation: two stores hold the same link, one with a published
    contract beside it, and every answer the shared reader gives is the same,
    the relink's sweep included; the contract's bytes and journal are left as
    they were.
    """
    from pptmstr.channels import contracts

    with_contract, without = FileChannels(tmp_path / "new"), FileChannels(tmp_path / "old")
    for log in (with_contract, without):
        assert log.append(K1, _created()) == Appended()
    source = tmp_path / "api.yaml"
    source.write_text("openapi: 3.1\n")
    new_dir = tmp_path / "new" / "brand" / "k1"
    landed = contracts.publish(
        new_dir, "orders-api", [source], at=5.0, publisher=("s",), manifest="first cut"
    )
    assert isinstance(landed, contracts.Landed)
    kept = _bytes(new_dir / contracts.CONTRACTS / "orders-api" / "v1")
    old_dir = tmp_path / "old" / "brand" / "k1"

    raw_new, raw_old = (journal_files.read(d, boardlog.KINDS) for d in (new_dir, old_dir))
    assert raw_new == raw_old and raw_new.damage is None
    assert journal_files.next_ordinal(new_dir) == journal_files.next_ordinal(old_dir)
    assert with_contract.links() == without.links() == (K1,)
    assert with_contract.read(K1) == without.read(K1)
    assert with_contract.conversation(K1) == without.conversation(K1)
    assert channel_facts.owes_close(K1, with_contract.read(K1)) is True
    assert channel_log.restore_all(with_contract) == channel_log.restore_all(without)

    k2 = LinkKey("brand", "k2")
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    assert _link(with_contract, k2) == _link(without, k2)
    assert _bytes(new_dir / contracts.CONTRACTS / "orders-api" / "v1") == kept
    assert contracts.read(new_dir, "orders-api").contract.versions == (landed.version,)


# -- a link's pauses ------------------------------------------------------------------

_PAUSE = Pause(
    paused=B,
    trigger="the provider's PR merges",
    owner=A,
    check_in=1_700_100_000.0,
    left_behind="branch lab/x holds the half-built probe",
    set_by=A,
    set_at=6.0,
)


def _pause_facts() -> tuple[channel_facts.PauseFact, ...]:
    """A pause set by a member, renewed by the operator, then lifted by the other member."""
    renewed = dataclasses.replace(_PAUSE, check_in=1_700_200_000.0, set_by=THE_OPERATOR, set_at=7.0)
    return (
        channel_facts.pause_set("k1", _PAUSE),
        channel_facts.pause_set("k1", renewed),
        channel_facts.PauseLifted(at=8.0, channel_id="k1", lifted_by=("session", B)),
    )


def test_a_links_pauses_are_kept_beside_its_log_and_its_conversation(tmp_path: Path) -> None:
    """
    Every pause kind round-trips in the order appended, under ``pauses``; the
    link's own read and its conversation never hold one, and its state is what
    it was without them.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.pauses(K1) == channel_facts.PauseRead()
    for fact in _pause_facts():
        assert log.append(K1, fact) == Appended()

    assert log.pauses(K1) == channel_facts.PauseRead(said=_pause_facts())
    assert log.read(K1) == Read((_created(),))
    assert log.conversation(K1) == channel_facts.Conversation(kept=True)
    assert log.state(K1) == Whole()
    pauses = tmp_path / "brand" / "k1" / channel_log.PAUSES
    assert sorted(p.name for p in pauses.iterdir()) == [journal_files.name(n) for n in range(3)]
    first = json.loads((pauses / journal_files.name(0)).read_text())
    assert first["kind"] == "link-pause-set" and first["owner"] == ["session", A]
    second = json.loads((pauses / journal_files.name(1)).read_text())
    assert second["set_by"] == ["operator"]


def test_a_build_from_before_link_1_and_link_1s_reader_see_a_paused_link_as_an_unpaused_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    pause-1's must-not-break, on the code an older build shares with this one:
    ``files.read`` and ``next_ordinal`` over the link's directory, ``links``,
    ``read``, ``owes_close``, ``restore_all``, and link-1's reader
    (``conversation``). Two stores hold the same link with the same message,
    one paused and one never paused, and every answer is the same; a relink of
    the name closes each the same way and leaves the pauses as they were.
    """
    paused, unpaused = FileChannels(tmp_path / "new"), FileChannels(tmp_path / "old")
    for log in (paused, unpaused):
        assert log.append(K1, _created()) == Appended()
        assert log.append(K1, _posted("m1")) == Appended()
    for fact in _pause_facts():
        assert paused.append(K1, fact) == Appended()
    new_dir, old_dir = (tmp_path / d / "brand" / "k1" for d in ("new", "old"))
    assert (new_dir / channel_log.PAUSES / journal_files.name(2)).is_file()
    kept = _bytes(new_dir / channel_log.PAUSES)

    raw_new, raw_old = (journal_files.read(d, boardlog.KINDS) for d in (new_dir, old_dir))
    assert raw_new == raw_old and raw_new.damage is None and len(raw_new.records) == 1
    assert journal_files.next_ordinal(new_dir) == journal_files.next_ordinal(old_dir) == 1
    assert paused.links() == unpaused.links() == (K1,)
    assert paused.read(K1) == unpaused.read(K1)
    assert paused.conversation(K1) == unpaused.conversation(K1)
    assert paused.conversation(K1).said == (_posted("m1"),)
    assert channel_facts.owes_close(K1, paused.read(K1)) is True
    assert channel_log.restore_all(paused) == channel_log.restore_all(unpaused)

    k2 = LinkKey("brand", "k2")
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    swept_paused, swept_unpaused = _link(paused, k2), _link(unpaused, k2)

    assert swept_paused == swept_unpaused
    assert [c.link for c in _closes(swept_paused)] == [K1]
    assert paused.read(K1) == unpaused.read(K1)
    assert _bytes(new_dir / channel_log.PAUSES) == kept


def test_a_pause_on_a_link_with_no_log_is_not_appended_and_makes_no_link(tmp_path: Path) -> None:
    """
    A pause never makes a link's directory: one would be listed as a link whose
    log holds none. No try can land it, so the writer goes on past it.
    """
    log = FileChannels(tmp_path)

    result = log.append(K1, channel_facts.pause_set("k1", _PAUSE))

    assert isinstance(result, NotAppended) and not result.retry
    assert log.links() == ()
    assert not (tmp_path / "brand").exists()


def test_a_pause_fact_of_the_wrong_shape_is_damage(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, channel_facts.pause_set("k1", _PAUSE)) == Appended()
    payload = json.loads(channel_facts.encode(channel_facts.pause_set("k1", _PAUSE)).text)  # type: ignore[union-attr]
    payload["check_in"] = "tomorrow"
    _write(tmp_path / "brand" / "k1" / channel_log.PAUSES, 1, json.dumps(payload))

    read = log.pauses(K1)

    assert read.said == (channel_facts.pause_set("k1", _PAUSE),)
    assert read.damaged and read.broken is not None
    assert "link-pause-set.check_in" in read.broken


_MEMBERS = frozenset({A, B})


def test_the_fold_holds_the_latest_pause_and_who_set_and_lifted_it() -> None:
    """
    A pause set again replaces the one held, and says who set the check-in now
    in force; a lift records its lifter and time on the pause it lifted.
    """
    facts = _pause_facts()

    assert channel_facts.paused(K1, facts[:1], _MEMBERS) == channel_facts.Paused(_PAUSE)
    renewed = channel_facts.paused(K1, facts[:2], _MEMBERS).pause
    assert renewed is not None and renewed.set_by is THE_OPERATOR and renewed.set_at == 7.0
    assert renewed.check_in == 1_700_200_000.0 and renewed.lifted is None
    lifted = channel_facts.paused(K1, facts, _MEMBERS)
    assert lifted == channel_facts.Paused(dataclasses.replace(renewed, lifted=Lift(B, 8.0)))


def test_a_pause_set_written_and_folded_is_the_pause_it_was_written_from() -> None:
    for pause in (_PAUSE, dataclasses.replace(_PAUSE, owner=THE_OPERATOR, set_by=B)):
        folded = channel_facts.paused(K1, (channel_facts.pause_set("k1", pause),), _MEMBERS)
        assert folded == channel_facts.Paused(pause)


@pytest.mark.parametrize(
    "fact",
    [
        # Another link's pause.
        channel_facts.pause_set("k2", _PAUSE),
        # The owner is the paused member itself.
        channel_facts.pause_set("k1", dataclasses.replace(_PAUSE, owner=B)),
        # The owner is a third lead, not on the link (O2 as proposed).
        channel_facts.pause_set("k1", dataclasses.replace(_PAUSE, owner=C)),
        # The paused session is not a member.
        channel_facts.pause_set("k1", dataclasses.replace(_PAUSE, paused=C)),
        # Set by a session not on the link.
        channel_facts.pause_set("k1", dataclasses.replace(_PAUSE, set_by=C)),
        # A party spelled as no store writes one.
        dataclasses.replace(channel_facts.pause_set("k1", _PAUSE), owner=(A,)),
        dataclasses.replace(channel_facts.pause_set("k1", _PAUSE), set_by=("operator", A)),
        # A kind this build does not define.
        _newer("link-pause-voided"),
    ],
)
def test_a_pause_fact_no_store_wrote_is_counted_and_changes_nothing(
    fact: channel_facts.Pausing,
) -> None:
    assert channel_facts.paused(K1, (fact,), _MEMBERS) == channel_facts.Paused(None, 1)
    held = channel_facts.pause_set("k1", _PAUSE)
    assert channel_facts.paused(K1, (held, fact), _MEMBERS) == channel_facts.Paused(_PAUSE, 1)


@pytest.mark.parametrize(
    "lifted_by", [("session", C), ("session",), ()], ids=["outsider", "no-id", "empty"]
)
def test_a_lift_by_no_party_to_the_link_is_counted_and_leaves_the_pause_in_force(
    lifted_by: tuple[str, ...],
) -> None:
    facts = (
        channel_facts.pause_set("k1", _PAUSE),
        channel_facts.PauseLifted(at=8.0, channel_id="k1", lifted_by=lifted_by),
    )
    assert channel_facts.paused(K1, facts, _MEMBERS) == channel_facts.Paused(_PAUSE, 1)


def test_a_lift_with_no_pause_held_is_counted_and_lifts_nothing() -> None:
    lift = channel_facts.PauseLifted(at=8.0, channel_id="k1", lifted_by=("operator",))
    assert channel_facts.paused(K1, (lift,), _MEMBERS) == channel_facts.Paused(None, 1)


def test_a_second_lift_is_counted_and_the_first_lifter_stays_recorded() -> None:
    facts = (
        channel_facts.pause_set("k1", _PAUSE),
        channel_facts.PauseLifted(at=8.0, channel_id="k1", lifted_by=("session", B)),
        channel_facts.PauseLifted(at=9.0, channel_id="k1", lifted_by=("operator",)),
    )
    folded = channel_facts.paused(K1, facts, _MEMBERS)
    assert folded == channel_facts.Paused(dataclasses.replace(_PAUSE, lifted=Lift(B, 8.0)), 1)


def test_a_pause_is_in_force_only_unlifted_on_a_live_link() -> None:
    """R12: a pause on a closed link ends with it; the record stays where it was."""
    live = Channel("k1", "brand", _MEMBERS, "the brand work", 1.0)
    closed = dataclasses.replace(live, closed_at=9.0)
    lifted = dataclasses.replace(_PAUSE, lifted=Lift(THE_OPERATOR, 8.0))

    def on(channel: Channel | None, pause: Pause) -> Snapshot:
        return dataclasses.replace(
            Snapshot.empty(),
            channels=MappingProxyType({} if channel is None else {"k1": channel}),
            pauses=MappingProxyType({"k1": pause}),
        )

    assert on(live, _PAUSE).pause_on("k1") == _PAUSE
    assert on(live, lifted).pause_on("k1") is None
    assert on(closed, _PAUSE).pause_on("k1") is None
    assert on(closed, _PAUSE).pauses["k1"] == _PAUSE
    assert on(None, _PAUSE).pause_on("k1") is None
    assert Snapshot.empty().pause_on("k1") is None


# -- a pause, as the store's steps write it -----------------------------------------


def _paused_by(node: tuple[str, str | None] | None, at: float, paused: str = bf.Z) -> LinkPaused:
    owner = bf.S if paused == bf.Z else bf.Z
    return LinkPaused("k1", paused, "the PR merges", owner, 2_000_000_000.0, "lab/x", at, node)


def test_a_pause_its_renewal_and_its_lift_are_the_facts_the_store_settled(tmp_path: Path) -> None:
    """
    Each step's pause facts, appended in order, fold back to the pause the
    store holds after it; the replaced pause stays in the log ahead of its
    renewal.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created(members=(bf.S, bf.Z))) == Appended()
    snap = _live_link()
    written: list[channel_facts.PauseFact] = []
    for intent in (
        _paused_by((bf.S, None), 6.0),
        _paused_by(None, 7.0, paused=bf.S),
        LinkPauseLifted("k1", 8.0, (bf.Z, None)),
    ):
        after, _ = store_apply(snap, intent, 5.0)
        facts = channel_facts.paused_facts(snap, intent, after)
        assert [k for k, _ in facts] == [K1]
        for _, fact in facts:
            assert log.append(K1, fact) == Appended()
            written.append(fact)
        folded = channel_facts.paused(K1, log.pauses(K1).said, after.channels["k1"].members)
        assert folded == channel_facts.Paused(after.pauses["k1"])
        snap = after

    assert [type(f) for f in written] == [
        channel_facts.PauseSet,
        channel_facts.PauseSet,
        channel_facts.PauseLifted,
    ]
    first, renewal = written[0], written[1]
    assert isinstance(first, channel_facts.PauseSet) and first.set_by == ("session", bf.S)
    assert isinstance(renewal, channel_facts.PauseSet) and renewal.set_by == ("operator",)
    assert written[2] == channel_facts.PauseLifted(8.0, "k1", ("session", bf.Z))


def test_a_pause_the_store_refused_and_a_restored_one_write_nothing() -> None:
    before = _live_link()
    refused = _paused_by((bf.S, "a1"), 6.0)
    after, _ = store_apply(before, refused, 5.0)
    assert after is before and channel_facts.paused_facts(before, refused, after) == ()

    unheld = LinkPauseLifted("k1", 6.0)
    assert channel_facts.paused_facts(before, unheld, store_apply(before, unheld, 5.0)[0]) == ()

    pause = Pause(bf.Z, "logged", bf.S, 9.0, "", bf.S, 2.0)
    restore = ChannelsRestored(channels=(), pauses=(("k1", pause),))
    restored, _ = store_apply(before, restore, 5.0)
    assert restored.pause_on("k1") == pause
    assert channel_facts.paused_facts(before, restore, restored) == ()


def test_no_generated_step_writes_a_pause() -> None:
    """Only the two pause intents write one: every other step leaves ``pauses`` alone."""
    for seed in range(4):
        snap = bf.started()
        for step in bf.steps(seed):
            if not isinstance(step.intent, LinkPaused | LinkPauseLifted):
                assert step.after.pauses == snap.pauses
                assert channel_facts.paused_facts(snap, step.intent, step.after) == ()
            snap = step.after


# -- a link's charter edits -------------------------------------------------------------

_EDITS = (
    channel_facts.CharterEdited(at=9.0, channel_id="k1", charter="Post only what you checked."),
    channel_facts.CharterEdited(
        at=11.0, channel_id="k1", charter="Post only what you checked.\n| and say so"
    ),
)


def test_a_links_charter_edits_are_kept_beside_its_log_and_the_latest_is_its_charter(
    tmp_path: Path,
) -> None:
    """
    Every edit round-trips in the order appended, under ``charter``; the link's
    own read, its conversation and its pauses never hold one, and its state is
    what it was without them. Folded, the latest edit is the charter.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.charters(K1) == channel_facts.CharterRead()
    for fact in _EDITS:
        assert log.append(K1, fact) == Appended()

    assert log.charters(K1) == channel_facts.CharterRead(said=_EDITS)
    assert log.read(K1) == Read((_created(),))
    assert log.conversation(K1) == channel_facts.Conversation(kept=True)
    assert log.pauses(K1) == channel_facts.PauseRead()
    assert log.state(K1) == Whole()
    where = tmp_path / "brand" / "k1" / channel_log.CHARTERS
    assert sorted(p.name for p in where.iterdir()) == [journal_files.name(n) for n in range(2)]
    first = json.loads((where / journal_files.name(0)).read_text())
    assert first == {
        "kind": "link-charter-edited",
        "at": 9.0,
        "channel_id": "k1",
        "charter": "Post only what you checked.",
    }

    folded = channel_facts.chartered(K1, log.charters(K1).said)
    assert folded == channel_facts.Chartered(_EDITS[1].charter, (9.0, 11.0), 0)


def test_a_charter_edit_of_another_link_or_of_no_known_kind_is_not_applied() -> None:
    stray = Unrecognised(at=1.0, kind="link-charter-renamed", text="{}")
    other = channel_facts.CharterEdited(at=10.0, channel_id="k9", charter="not this link's")
    folded = channel_facts.chartered(K1, (_EDITS[0], other, stray))
    assert folded == channel_facts.Chartered(_EDITS[0].charter, (9.0,), 2)
    assert channel_facts.chartered(K1, ()) == channel_facts.Chartered()


def test_a_build_from_before_charter_edits_reads_lists_and_sweeps_an_edited_link_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    charter-edit's must-not-break, on the code an older build shares with this
    one: ``files.read`` and ``next_ordinal`` over the link's directory, ``links``,
    ``read``, ``conversation``, ``pauses``, ``owes_close`` and ``restore_all``.
    Two stores hold the same link with the same message, one with its charter
    edited; every answer is the same, and a relink of the name closes each the
    same way and leaves the edits as they were.
    """
    edited, unedited = FileChannels(tmp_path / "new"), FileChannels(tmp_path / "old")
    for log in (edited, unedited):
        assert log.append(K1, _created()) == Appended()
        assert log.append(K1, _posted("m1")) == Appended()
    for fact in _EDITS:
        assert edited.append(K1, fact) == Appended()
    new_dir, old_dir = (tmp_path / d / "brand" / "k1" for d in ("new", "old"))
    kept = _bytes(new_dir / channel_log.CHARTERS)
    assert kept

    raw_new, raw_old = (journal_files.read(d, boardlog.KINDS) for d in (new_dir, old_dir))
    assert raw_new == raw_old and raw_new.damage is None and len(raw_new.records) == 1
    assert journal_files.next_ordinal(new_dir) == journal_files.next_ordinal(old_dir) == 1
    assert edited.links() == unedited.links() == (K1,)
    assert edited.read(K1) == unedited.read(K1)
    assert edited.conversation(K1) == unedited.conversation(K1)
    assert edited.pauses(K1) == unedited.pauses(K1)
    assert channel_facts.owes_close(K1, edited.read(K1)) is True
    assert channel_log.restore_all(edited) == channel_log.restore_all(unedited)

    k2 = LinkKey("brand", "k2")
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    swept_edited, swept_unedited = _link(edited, k2), _link(unedited, k2)

    assert swept_edited == swept_unedited
    assert [c.link for c in _closes(swept_edited)] == [K1]
    assert edited.read(K1) == unedited.read(K1)
    assert _bytes(new_dir / channel_log.CHARTERS) == kept


def test_a_charter_edit_on_a_link_with_no_log_is_not_appended_and_makes_no_link(
    tmp_path: Path,
) -> None:
    log = FileChannels(tmp_path)
    result = log.append(K1, _EDITS[0])
    assert isinstance(result, NotAppended) and not result.retry
    assert log.links() == ()
    assert not (tmp_path / "brand").exists()


def test_a_charter_edit_of_the_wrong_shape_is_damage(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, _EDITS[0]) == Appended()
    payload = json.loads(channel_facts.encode(_EDITS[1]).text)  # type: ignore[union-attr]
    payload["charter"] = 7
    _write(tmp_path / "brand" / "k1" / channel_log.CHARTERS, 1, json.dumps(payload))

    read = log.charters(K1)

    assert read.said == (_EDITS[0],) and read.damaged and read.broken is not None


def test_startup_hands_the_store_each_link_with_its_latest_charter(tmp_path: Path) -> None:
    """
    ``app._read_charters``: an edited link is restored with the latest edit, an
    unedited one with the charter it was made with, and a withheld one as read.
    """
    from pptmstr import app

    log = FileChannels(tmp_path)
    k2 = LinkKey("site", "k2")
    assert log.append(K1, _created()) == Appended()
    assert log.append(k2, _created("k2")) == Appended()
    for fact in _EDITS:
        assert log.append(K1, fact) == Appended()
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)
    made_with = {r.link: r.channel.charter for r in restored if r.channel is not None}

    after = {r.link: r for r in app._read_charters(restored, log)}

    edited, unedited = after[K1].channel, after[k2].channel
    assert edited is not None and edited.charter == _EDITS[1].charter
    assert edited.charter_edits == tuple(e.at for e in _EDITS)
    assert unedited is not None and unedited.charter == made_with[k2]
    assert unedited.charter_edits == ()
    unchanged = dataclasses.replace(
        after[K1],
        channel=dataclasses.replace(edited, charter=made_with[K1], charter_edits=()),
    )
    assert unchanged == {r.link: r for r in restored}[K1]


# -- charter-edit-h: a link's history says when its charter changed ------------------


def _two_leads(*more: object) -> Snapshot:
    from pptmstr.intents import AgentSpawned, ChannelLinked

    snap = Snapshot.empty()
    for sid in (A, B):
        snap, _ = store_apply(snap, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    snap, _ = store_apply(
        snap, ChannelLinked("k1", "brand", frozenset({A, B}), "the brand work", 1.0), 1.0
    )
    for intent in more:
        snap, _ = store_apply(snap, intent, 2.0)  # type: ignore[arg-type]
    return snap


_EDIT_LINES = [
    "- the operator changed the charter at 2023-11-14 22:13 UTC",
    "- the operator changed the charter at 2023-11-14 23:13 UTC",
]


def _edits_said(history: str) -> list[str]:
    return [line for line in history.splitlines() if line.startswith("- the operator changed")]


def test_each_charter_edit_is_said_in_both_leads_history_with_when() -> None:
    from pptmstr.channels.text import peer_history_text
    from pptmstr.intents import LinkCharterEdited, PeerSent

    edits = (
        LinkCharterEdited("k1", "second", 1_700_000_000.0),
        LinkCharterEdited("k1", "third", 1_700_003_600.0),
    )
    quiet = _two_leads(*edits)
    assert quiet.channels["k1"].charter_edits == (1_700_000_000.0, 1_700_003_600.0)
    for reader in (A, B):
        history = peer_history_text(quiet, reader, "brand")
        assert history.startswith("No message was sent on #brand.")
        assert "The charter of #brand was changed after linking" in history
        assert _edits_said(history) == _EDIT_LINES
        # When, and that the operator did it: not the text, which read_links gives.
        assert "third" not in history

    talked = _two_leads(*edits, PeerSent((A, None), "rq", "c-000000000001", "brand", "s", "b", 2.0))
    history = peer_history_text(talked, A, "brand")
    assert "message c-000000000001" in history
    assert _edits_said(history) == _EDIT_LINES

    assert _edits_said(peer_history_text(_two_leads(), A, "brand")) == []


def test_a_refused_edit_adds_no_line() -> None:
    from pptmstr.channels.text import peer_history_text
    from pptmstr.intents import LinkCharterEdited

    snap = _two_leads(
        LinkCharterEdited("k1", "the brand work", 1_700_000_000.0),
        LinkCharterEdited("k1", "mine", 1_700_000_000.0, node_id=(A, None)),
    )
    assert snap.channels["k1"].charter_edits == ()
    assert _edits_said(peer_history_text(snap, A, "brand")) == []


def test_the_charter_history_survives_a_restart(tmp_path: Path) -> None:
    """
    The round trip: each edit the store applies is written as ``charter_facts``
    says, read back at startup by ``app._read_charters``, handed to a fresh
    store on ``ChannelsRestored``, and said in the history as before.
    """
    from pptmstr import app
    from pptmstr.channels.text import peer_history_text
    from pptmstr.intents import AgentSpawned, ChannelsRestored, LinkCharterEdited

    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    snap = _two_leads()
    for edit in (
        LinkCharterEdited("k1", "second", 1_700_000_000.0),
        LinkCharterEdited("k1", "third", 1_700_003_600.0),
    ):
        after, _ = store_apply(snap, edit, 3.0)
        for link, fact in channel_facts.charter_facts(snap, edit, after):
            assert log.append(link, fact) == Appended()
        snap = after
    before_restart = peer_history_text(snap, A, "brand")

    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)
    (back,) = app._read_charters(restored, log)
    assert back.channel is not None
    fresh = Snapshot.empty()
    for sid in (A, B):
        fresh, _ = store_apply(fresh, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    fresh, _ = store_apply(fresh, ChannelsRestored((back.channel,)), 1.0)

    assert fresh.channels["k1"].charter == "third"
    assert fresh.channels["k1"].charter_edits == snap.channels["k1"].charter_edits
    assert _edits_said(peer_history_text(fresh, A, "brand")) == _EDIT_LINES
    assert _edits_said(before_restart) == _EDIT_LINES


def test_a_swept_links_tell_sends_its_leads_to_a_history_that_shows_what_it_says() -> None:
    """
    swept-history: a name relinked once spans the swept link and the live one,
    and ``read_peer_history`` by that name reads both, marking each message
    with its link. Every message the tell says is readable there is, under
    the swept link's id; mail to the reader the swept link never handed over
    is counted there without its text, and the tell says it cannot be read.
    """
    from pptmstr.channels.text import _closed_lines, peer_history_text
    from pptmstr.intents import ChannelClosed, ChannelLinked, PeerInboxRead, PeerSent

    snap = _two_leads(
        PeerSent((A, None), "r1", "c-000000000001", "brand", "to b", "b never read", 2.0),
        PeerSent(
            (B, None), "r2", "c-000000000002", "brand", "ask", "a read", 2.0, needs_answer=True
        ),
        PeerInboxRead((A, None), "r3", 2.0, "brand"),
        ChannelClosed("k1", 3.0),
        ChannelLinked("k2", "brand", frozenset({A, B}), "again", 4.0),
        PeerSent((A, None), "r4", "c-000000000003", "brand", "live", "on the new link", 5.0),
    )
    assert snap.concerns["c-000000000003"].link == "k2"

    def tagged(history: str, message: str) -> str:
        (line,) = [x for x in history.splitlines() if f"message {message}" in x]
        return line

    sender_left = snap.left_on("k1", A)
    assert sender_left is not None
    sender_left = dataclasses.replace(sender_left, swept=True)
    assert sender_left.unread_by_peer == ("c-000000000001",)
    assert sender_left.you_owe == ("c-000000000002",)
    told = "\n".join(_closed_lines(sender_left, {}))
    assert 'read_peer_history(channel="brand") returns their text' in told
    assert "this one's say link k1" in told and "cannot be read now" not in told
    history = peer_history_text(snap, A, "brand")
    for message in ("c-000000000001", "c-000000000002"):
        assert "link k1" in tagged(history, message)
    assert "b never read" in history and "a read" in history
    assert "link k2" in tagged(history, "c-000000000003")

    recipient_left = snap.left_on("k1", B)
    assert recipient_left is not None
    recipient_left = dataclasses.replace(recipient_left, swept=True)
    assert recipient_left.unread_by_you == ("c-000000000001",)
    assert recipient_left.owed_you == ("c-000000000002",)
    told = "\n".join(_closed_lines(recipient_left, {}))
    assert 'read_peer_history(channel="brand") returns the text of the rest' in told
    assert "message(s) to you that you had not read cannot be read now" in told
    history = peer_history_text(snap, B, "brand")
    assert "link k1" in tagged(history, "c-000000000002") and "a read" in history
    assert "c-000000000001" not in history and "b never read" not in history
    # Counted with c-000000000003, which the live link still holds for B, and
    # split so B can tell which of the two a read hands over.
    assert (
        "2 message(s) to you on #brand are not yet handed to you, so neither their "
        "subject nor their text is here: 1 on link k1, which hands nothing over in this "
        "run; 1 on link k2, which read_peer_messages hands over. read_links says what a "
        "closed link holds back."
    ) in history

    only_unread = dataclasses.replace(recipient_left, owed_you=())
    told = "\n".join(_closed_lines(only_unread, {}))
    assert "read_peer_history(channel=" not in told and "cannot be read now" in told


def test_a_relinked_names_history_says_only_the_live_link_holds_its_unread_mail() -> None:
    """
    history-owed-split: under a name that spans two links, with the closed
    one's mail all handed over, the count names the live link alone and does
    not send the lead to read_links for mail no closed link holds.
    """
    from pptmstr.channels.text import peer_history_text
    from pptmstr.intents import ChannelClosed, ChannelLinked, PeerInboxRead, PeerSent

    snap = _two_leads(
        PeerSent((A, None), "r1", "c-000000000001", "brand", "first", "read on k1", 2.0),
        PeerInboxRead((B, None), "r2", 2.0, "brand"),
        ChannelClosed("k1", 3.0),
        ChannelLinked("k2", "brand", frozenset({A, B}), "again", 4.0),
        PeerSent((A, None), "r3", "c-000000000002", "brand", "live", "on k2", 5.0),
    )
    history = peer_history_text(snap, B, "brand")
    assert (
        "1 message(s) to you on #brand are not yet handed to you, so neither their "
        "subject nor their text is here: 1 on link k2, which read_peer_messages hands over."
    ) in history
    assert "read_links" not in history


# -- close-1b: who of a closed link's leads is still to be told ----------------------

_LEFT = channel_facts.LinkLeftUntold(at=9.0, channel_id="k1", members=(A, B))


def _told(session: str, at: float = 10.0) -> channel_facts.LinkCloseTold:
    return channel_facts.LinkCloseTold(at=at, channel_id="k1", session_id=session)


def test_a_links_tells_are_kept_beside_its_log_and_read_back_in_order(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.told(K1) == channel_facts.TellRead()
    for fact in (_LEFT, _told(A)):
        assert log.append(K1, fact) == Appended()

    assert log.told(K1) == channel_facts.TellRead(said=(_LEFT, _told(A)))
    assert log.read(K1) == Read((_created(),))
    assert log.pauses(K1) == channel_facts.PauseRead()
    told = tmp_path / "brand" / "k1" / channel_log.TOLD
    first = json.loads((told / journal_files.name(0)).read_text())
    assert first == {
        "kind": "link-left-untold",
        "at": 9.0,
        "channel_id": "k1",
        "members": [A, B],
        "swept": False,
        "unknown": False,
    }


def test_a_tell_on_a_link_with_no_log_is_not_appended_and_makes_no_link(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    refused = log.append(K1, _LEFT)
    assert isinstance(refused, NotAppended) and not refused.retry
    assert not (tmp_path / "brand" / "k1").exists()


def test_a_build_from_before_tells_reads_lists_and_sweeps_a_told_link_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    close-1b's must-not-break, on the code an older build shares with this one:
    ``files.read`` and ``next_ordinal`` over the link's directory, ``links``,
    ``read``, ``conversation``, ``pauses``, ``charters``, ``owes_close`` and
    ``restore_all``. Two stores hold the same link with the same message, one
    with tells; every answer is the same, and a relink closes each the same way
    and leaves the tells as they were.
    """
    told, untold = FileChannels(tmp_path / "new"), FileChannels(tmp_path / "old")
    for log in (told, untold):
        assert log.append(K1, _created()) == Appended()
        assert log.append(K1, _posted("m1")) == Appended()
    for fact in (_LEFT, _told(A)):
        assert told.append(K1, fact) == Appended()
    new_dir, old_dir = (tmp_path / d / "brand" / "k1" for d in ("new", "old"))
    kept = _bytes(new_dir / channel_log.TOLD)
    assert kept

    raw_new, raw_old = (journal_files.read(d, boardlog.KINDS) for d in (new_dir, old_dir))
    assert raw_new == raw_old and raw_new.damage is None and len(raw_new.records) == 1
    assert journal_files.next_ordinal(new_dir) == journal_files.next_ordinal(old_dir) == 1
    assert told.links() == untold.links() == (K1,)
    assert told.read(K1) == untold.read(K1)
    assert told.conversation(K1) == untold.conversation(K1)
    assert told.pauses(K1) == untold.pauses(K1)
    assert told.charters(K1) == untold.charters(K1)
    assert channel_facts.owes_close(K1, told.read(K1)) is True
    assert channel_log.restore_all(told) == channel_log.restore_all(untold)

    k2 = LinkKey("brand", "k2")
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    swept_told, swept_untold = _link(told, k2), _link(untold, k2)

    assert swept_told == swept_untold
    assert told.read(K1) == untold.read(K1)
    # The sweep's own tell comes after the ones already there, which it leaves.
    assert told.told(K1).said[:2] == (_LEFT, _told(A))


def test_the_fold_keeps_who_is_untold_and_lets_go_of_each_lead_told() -> None:
    members = frozenset({A, B})

    assert channel_facts.untold(K1, (_LEFT,), members) == channel_facts.Untold(members)
    assert channel_facts.untold(K1, (_LEFT, _told(A)), members) == channel_facts.Untold(
        frozenset({B})
    )
    assert channel_facts.untold(K1, (_LEFT, _told(A), _told(B)), members).members == frozenset()
    # A second close tell adds to who waits and never lets a named lead go.
    second = (dataclasses.replace(_LEFT, members=(A,)), dataclasses.replace(_LEFT, members=(B,)))
    assert channel_facts.untold(K1, second, members).members == members
    # A link closes once, so a lead told of its close is not waiting again
    # when a later tell names it: a sweep closing again a link whose own close
    # was lost writes one for every member.
    twice = (_LEFT, _told(A), dataclasses.replace(_LEFT, swept=True))
    assert channel_facts.untold(K1, twice, members) == channel_facts.Untold(frozenset({B}))


def test_the_fold_says_a_swept_close_and_one_whose_mail_is_unknown() -> None:
    """
    close-1d: swept only when no operator's close is among the tells, and
    unknown when any sweep could not read the conversation; both claim
    nothing once nobody is waiting.
    """
    members = frozenset({A, B})
    swept = dataclasses.replace(_LEFT, swept=True)
    unread = dataclasses.replace(_LEFT, swept=True, unknown=True)

    assert channel_facts.untold(K1, (swept,), members) == channel_facts.Untold(members, swept=True)
    assert channel_facts.untold(K1, (unread,), members) == channel_facts.Untold(
        members, swept=True, unknown=True
    )
    assert channel_facts.untold(K1, (_LEFT, unread), members) == channel_facts.Untold(
        members, unknown=True
    )
    assert channel_facts.untold(K1, (unread, _told(A), _told(B)), members) == (
        channel_facts.Untold()
    )


def test_a_tell_written_before_the_close_kinds_were_marked_reads_as_an_operators_close() -> None:
    """
    A ``link-left-untold`` without ``swept`` and ``unknown``, as a build from
    before them wrote it, reads with both False; and keys a reader does not
    define are passed over, which is what lets a build from before them read
    one with them as a tell of its members.
    """
    old = {"kind": "link-left-untold", "at": 9.0, "channel_id": "k1", "members": [A, B]}
    read = channel_facts.decode_tell(
        Unrecognised(at=9.0, kind="link-left-untold", text=json.dumps(old))
    )
    assert read == channel_facts.LinkLeftUntold(9.0, "k1", (A, B))
    newer = {**old, "swept": True, "unknown": True, "a-later-key": 1}
    read = channel_facts.decode_tell(
        Unrecognised(at=9.0, kind="link-left-untold", text=json.dumps(newer))
    )
    assert read == channel_facts.LinkLeftUntold(9.0, "k1", (A, B), swept=True, unknown=True)


@pytest.mark.parametrize(
    "fact",
    [
        _told(A),  # nobody waits to be told
        dataclasses.replace(_LEFT, channel_id="k9"),  # another link's
        dataclasses.replace(_LEFT, members=(A, C)),  # a lead not on the link
        dataclasses.replace(_LEFT, members=()),
        _newer("link-tell-widened"),
    ],
)
def test_a_tell_no_store_wrote_is_counted_and_changes_nothing(fact: object) -> None:
    folded = channel_facts.untold(K1, (fact,), frozenset({A, B}))  # type: ignore[arg-type]
    assert folded == channel_facts.Untold(frozenset(), 1)


def test_a_tell_fact_of_the_wrong_shape_is_damage(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, _LEFT) == Appended()
    record = tmp_path / "brand" / "k1" / channel_log.TOLD / journal_files.name(0)
    record.write_text('{"kind": "link-left-untold", "at": 9.0, "channel_id": "k1"}\n')

    read = log.told(K1)
    assert read.said == () and read.damaged and read.broken is not None


def _store_closing(*, mail: bool) -> tuple[Snapshot, Snapshot]:
    """A snapshot with A and B linked as k1 (and a message A to B if ``mail``), then closed."""
    snap = Snapshot.empty()
    for sid in (A, B):
        snap, _ = store_apply(snap, AgentSpawned((sid, None), None, "lead", "m", 0.0), 0.0)
    snap, _ = store_apply(snap, ChannelLinked("k1", "brand", frozenset({A, B}), "c", 1.0), 1.0)
    if mail:
        from pptmstr.intents import PeerSent

        snap, _ = store_apply(
            snap, PeerSent((A, None), "rq", "c-000000000001", "brand", "s", "b", 2.0), 2.0
        )
    closed, _ = store_apply(snap, ChannelClosed("k1", 3.0), 3.0)
    return snap, closed


def test_a_close_with_mail_on_it_writes_whom_it_leaves_to_tell_and_one_without_writes_none() -> (
    None
):
    before, after = _store_closing(mail=True)
    assert channel_facts.told_facts(before, ChannelClosed("k1", 3.0), after, 50.0) == (
        (K1, channel_facts.LinkLeftUntold(50.0, "k1", (A, B))),
    )

    before, after = _store_closing(mail=False)
    assert channel_facts.told_facts(before, ChannelClosed("k1", 3.0), after, 50.0) == ()


def test_a_leads_read_writes_that_it_was_told_once_and_a_sub_agents_writes_nothing() -> None:
    from pptmstr.channels.records import EVERY_CHANNEL
    from pptmstr.intents import PeerInboxRead

    _, closed = _store_closing(mail=True)
    by_b = PeerInboxRead((B, None), "rr", 4.0, EVERY_CHANNEL)
    told, _ = store_apply(closed, by_b, 4.0)

    assert channel_facts.told_facts(closed, by_b, told, 60.0) == (
        (K1, channel_facts.LinkCloseTold(60.0, "k1", B)),
    )
    again, _ = store_apply(told, by_b, 5.0)
    assert channel_facts.told_facts(told, by_b, again, 61.0) == ()
    by_sub = PeerInboxRead((A, "a1"), "rr", 4.0, EVERY_CHANNEL)
    assert channel_facts.told_facts(closed, by_sub, closed, 62.0) == ()
    # A restore writes nothing to the logs it was read from.
    restored = ChannelsRestored((), untold=(("k1", frozenset({A})),))
    assert channel_facts.told_facts(closed, restored, closed, 63.0) == ()


def test_a_sweep_of_a_link_with_mail_left_writes_whom_to_tell_and_reports_what_it_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    close-1b, the sweep: an earlier link closed by a relink, whose conversation
    holds a question nobody delivered, is written as left untold for both its
    leads, and the report carries what it left so the operator is told now.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    assert log.append(K1, _posted("m1")) == Appended()
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)

    reports = _link(log, LinkKey("brand", "k2"))

    (close,) = _closes(reports)
    assert close.result == Appended() and close.told == Appended()
    assert {left.peer for left in close.left} == {A, B}
    assert [left.unread_by_you for left in close.left if left.peer == A] == [("m1",)]
    assert log.told(K1).said == (channel_facts.LinkLeftUntold(_SWEEP_AT, "k1", (A, B), swept=True),)
    assert channel_facts.untold(K1, log.told(K1).said, frozenset({A, B})) == (
        channel_facts.Untold(frozenset({A, B}), swept=True)
    )
    assert not close.unknown
    # The link as closed, for the shell to hand the store (close-1c).
    assert close.channel is not None and close.channel.id == "k1"
    assert close.channel.closed_at == _SWEEP_AT and not close.channel.live
    assert close.channel.members == frozenset({A, B})


def test_a_sweep_of_a_link_with_nothing_left_writes_no_tell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)

    (close,) = _closes(_link(log, LinkKey("brand", "k2")))

    assert close.left == () and close.told is None and close.channel is None
    assert not (tmp_path / "brand" / "k1" / channel_log.TOLD).exists()


@pytest.mark.parametrize("how", ["not a directory", "read short"])
def test_a_sweep_that_cannot_read_a_links_conversation_tells_its_leads_the_mail_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """
    close-1d: a conversation the sweep cannot read whole is not taken for
    nothing left. Both leads are written as untold with the mail unknown, the
    report says so with no count, and the closed link is handed on as one with
    mail would be, so its leads are told in this run.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    messages = tmp_path / "brand" / "k1" / channel_log.MESSAGES
    if how == "not a directory":
        messages.rmdir()
        messages.write_text("")
    else:
        assert log.append(K1, _posted("m1")) == Appended()
        (messages / journal_files.name(1)).write_text("not a record\n")
        assert log.append(K1, _posted("m3")) == Appended()
    assert log.conversation(K1).broken is not None
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)

    (close,) = _closes(_link(log, LinkKey("brand", "k2")))

    assert close.unknown and close.left == () and close.told == Appended()
    assert close.channel is not None and close.channel.members == frozenset({A, B})
    assert not close.channel.live
    assert log.told(K1).said == (
        channel_facts.LinkLeftUntold(_SWEEP_AT, "k1", (A, B), swept=True, unknown=True),
    )


def test_a_sweep_of_a_link_from_before_conversations_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A link with no ``messages`` directory keeps no conversation, as a build
    from before conversations made it: it never held mail to lose, so it is
    nothing left and not unknown.
    """
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    (tmp_path / "brand" / "k1" / channel_log.MESSAGES).rmdir()
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)

    (close,) = _closes(_link(log, LinkKey("brand", "k2")))

    assert not close.unknown and close.left == () and close.told is None
    assert not (tmp_path / "brand" / "k1" / channel_log.TOLD).exists()


def test_the_operator_is_told_of_a_swept_link_whose_conversation_could_not_be_read() -> None:
    from pptmstr import app

    shut = Channel("k1", "brand", frozenset({A, B}), "c", created_at=1.0, closed_at=_SWEEP_AT)
    swept = SweptClose(K1, 1.0, Appended(), told=Appended(), channel=shut, unknown=True)

    (said,) = app._sweep_notices(Swept(LinkKey("brand", "k2"), (swept,)))
    assert "an earlier link under #brand" in said
    assert "its conversation could not be read" in said
    assert f"between the leads of sessions {A} and {B} is unknown" in said
    assert "0 message(s)" not in said and "0 question(s)" not in said
    assert said.endswith("each lead is told at its next settle or read")


def test_the_operator_is_told_of_a_swept_link_with_mail_and_whether_its_leads_will_be() -> None:
    from pptmstr import app
    from pptmstr.model import LeftOn

    left = (
        LeftOn("k1", "brand", B, unread_by_peer=("m1",), owed_you=("m2",)),
        LeftOn("k1", "brand", A, unread_by_you=("m1",), you_owe=("m2",)),
    )
    swept = SweptClose(K1, 1.0, Appended(), left=left, told=Appended())

    (said,) = app._sweep_notices(Swept(LinkKey("brand", "k2"), (swept,)))
    assert "was closed by this relink with 1 message(s) unread and 1 question(s) unanswered" in said
    assert f"between the leads of sessions {A} and {B}" in said
    assert said.endswith("each lead is told at its next settle or read")

    lost = dataclasses.replace(swept, told=NotAppended("disk full", retry=False))
    (said,) = app._sweep_notices(Swept(LinkKey("brand", "k2"), (lost,)))
    assert "each lead is told at its next settle or read in this run" in said
    assert "is not told after it: tell them yourself" in said and "disk full" in said

    behind = dataclasses.replace(swept, told=channel_log.Deferred("no space left on device"))
    (said,) = app._sweep_notices(Swept(LinkKey("brand", "k2"), (behind,)))
    assert "each lead is told at its next settle or read;" in said
    assert "until it lands a restart forgets who is still to be told" in said

    nothing = SweptClose(K1, 1.0, Appended())
    assert app._sweep_notices(Swept(LinkKey("brand", "k2"), (nothing,))) == []


def test_startup_hands_the_store_each_closed_links_leads_still_to_tell(tmp_path: Path) -> None:
    from pptmstr import app

    log = FileChannels(tmp_path)
    for fact in (_created(), LinkClosed(3.0, "k1"), _LEFT, _told(A)):
        assert log.append(K1, fact) == Appended()
    k2 = LinkKey("brand", "k2")
    for fact in (_created("k2", 5.0), dataclasses.replace(_LEFT, channel_id="k2")):
        assert log.append(k2, fact) == Appended()  # live: nothing to tell
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)

    assert app._read_told(restored, log) == app._Told((("k1", frozenset({B})),))


# -- pause-3e: who is still to be told of a lift, and the check-in told --------------

_LIFT = channel_facts.LinkLiftUntold(at=12.0, channel_id="k1", set_at=10.0, members=(A, B))
_CHECKED = channel_facts.LinkCheckInTold(
    at=20.0, channel_id="k1", set_at=10.0, check_in=15.0, to_operator=True
)


def _lift_told(session: str, at: float = 13.0) -> channel_facts.LinkLiftTold:
    return channel_facts.LinkLiftTold(at=at, channel_id="k1", session_id=session)


def test_a_links_lift_and_check_in_tells_are_kept_in_its_told_directory(tmp_path: Path) -> None:
    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    for fact in (_LIFT, _lift_told(A), _CHECKED):
        assert log.append(K1, fact) == Appended()

    assert log.told(K1) == channel_facts.TellRead(said=(_LIFT, _lift_told(A), _CHECKED))
    told = tmp_path / "brand" / "k1" / channel_log.TOLD
    last = json.loads((told / journal_files.name(2)).read_text())
    assert last == {
        "kind": "link-check-in-told",
        "at": 20.0,
        "channel_id": "k1",
        "set_at": 10.0,
        "check_in": 15.0,
        "to_operator": True,
    }


def test_a_build_from_before_lift_tells_reads_lists_and_sweeps_the_link_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    pause-3e's must-not-break, on the code an older build shares with this one,
    as close-1b's test asks it: two stores hold the same link, one with tells
    of a lift and a check-in; every answer is the same, a relink closes each the
    same way, and the close fold passes the new kinds over without counting them.
    """
    told, untold = FileChannels(tmp_path / "new"), FileChannels(tmp_path / "old")
    for log in (told, untold):
        assert log.append(K1, _created()) == Appended()
        assert log.append(K1, _posted("m1")) == Appended()
    for fact in (_LIFT, _lift_told(A), _CHECKED):
        assert told.append(K1, fact) == Appended()
    new_dir, old_dir = (tmp_path / d / "brand" / "k1" for d in ("new", "old"))

    raw_new, raw_old = (journal_files.read(d, boardlog.KINDS) for d in (new_dir, old_dir))
    assert raw_new == raw_old and raw_new.damage is None and len(raw_new.records) == 1
    assert journal_files.next_ordinal(new_dir) == journal_files.next_ordinal(old_dir) == 1
    assert told.links() == untold.links() == (K1,)
    assert told.read(K1) == untold.read(K1)
    assert told.conversation(K1) == untold.conversation(K1)
    assert told.pauses(K1) == untold.pauses(K1)
    assert told.charters(K1) == untold.charters(K1)
    assert channel_log.restore_all(told) == channel_log.restore_all(untold)
    members = frozenset({A, B})
    assert channel_facts.untold(K1, told.told(K1).said, members) == channel_facts.Untold()

    k2 = LinkKey("brand", "k2")
    monkeypatch.setattr(time, "time", lambda: _SWEEP_AT)
    assert _link(told, k2) == _link(untold, k2)
    assert told.read(K1) == untold.read(K1)


def test_the_lift_fold_lets_go_of_each_lead_told_and_a_later_lift_replaces_it() -> None:
    members = frozenset({A, B})

    def fold(*facts: object) -> channel_facts.Remembered:
        return channel_facts.remembered(K1, facts, members)  # type: ignore[arg-type]

    assert fold(_LIFT).lift == (10.0, members)
    assert fold(_LIFT, _lift_told(A)).lift == (10.0, frozenset({B}))
    assert fold(_LIFT, _lift_told(A), _lift_told(B)).lift is None
    later = dataclasses.replace(_LIFT, set_at=30.0)
    assert fold(_LIFT, _lift_told(A), _lift_told(B), later).lift == (30.0, members)
    assert fold(_CHECKED).check_in == (10.0, 15.0, True)
    renewed = dataclasses.replace(_CHECKED, set_at=40.0, check_in=45.0, to_operator=False)
    assert fold(_CHECKED, renewed).check_in == (40.0, 45.0, False)
    # A close's tells are the close fold's.
    assert fold(_LEFT, _told(A), _LIFT) == channel_facts.Remembered((10.0, members))


@pytest.mark.parametrize(
    "fact",
    [
        _lift_told(A),  # nobody waits to be told
        dataclasses.replace(_LIFT, channel_id="k9"),
        dataclasses.replace(_CHECKED, channel_id="k9"),
        dataclasses.replace(_LIFT, members=(A, C)),
        dataclasses.replace(_LIFT, members=()),
        _newer("link-lift-widened"),
    ],
)
def test_a_lift_or_check_in_tell_no_store_wrote_is_counted_and_changes_nothing(
    fact: object,
) -> None:
    folded = channel_facts.remembered(K1, (fact,), frozenset({A, B}))  # type: ignore[arg-type]
    assert folded == channel_facts.Remembered(unplaced=1)


def _store_paused() -> Snapshot:
    """A and B linked as k1, and a pause A waits on that B owns, set by A's lead at 10.0."""
    before, _ = _store_closing(mail=False)
    snap, _ = store_apply(
        before, LinkPaused("k1", A, "the PR merges", B, 15.0, "", 10.0, (A, None)), 2.0
    )
    assert snap.pause_on("k1") is not None
    return snap


def test_a_lift_writes_whom_to_tell_and_each_leads_read_that_it_was_told_once() -> None:
    from pptmstr.channels.records import EVERY_CHANNEL
    from pptmstr.intents import PeerInboxRead

    paused = _store_paused()
    lift = LinkPauseLifted("k1", 12.0, (B, None))
    lifted, _ = store_apply(paused, lift, 3.0)
    assert channel_facts.told_facts(paused, lift, lifted, 50.0) == (
        (K1, channel_facts.LinkLiftUntold(50.0, "k1", 10.0, (A, B))),
    )
    # A lift the store refused -- nothing in force -- writes nothing.
    again, _ = store_apply(lifted, lift, 4.0)
    assert again.pauses == lifted.pauses
    assert channel_facts.told_facts(lifted, lift, again, 51.0) == ()

    by_a = PeerInboxRead((A, None), "rr", 4.0, EVERY_CHANNEL)
    told, _ = store_apply(lifted, by_a, 4.0)
    assert channel_facts.told_facts(lifted, by_a, told, 60.0) == (
        (K1, channel_facts.LinkLiftTold(60.0, "k1", A)),
    )
    twice, _ = store_apply(told, by_a, 5.0)
    assert channel_facts.told_facts(told, by_a, twice, 61.0) == ()
    by_sub = PeerInboxRead((A, "a1"), "rr", 4.0, EVERY_CHANNEL)
    sub, _ = store_apply(lifted, by_sub, 4.0)
    assert channel_facts.told_facts(lifted, by_sub, sub, 62.0) == ()
    restored = ChannelsRestored((), lifts=(("k1", 10.0, frozenset({A})),))
    assert channel_facts.told_facts(lifted, restored, lifted, 63.0) == ()


def test_a_check_in_told_is_written_once_with_whom_it_went_to() -> None:
    from pptmstr.intents import LinkCheckInDue

    paused = _store_paused()
    due = LinkCheckInDue("k1", 10.0, 15.0)
    told, _ = store_apply(paused, due, 3.0)
    mark = told.peer_wakes["k1"].check_in
    assert mark is not None
    assert channel_facts.told_facts(paused, due, told, 70.0) == (
        (K1, channel_facts.LinkCheckInTold(70.0, "k1", 10.0, 15.0, mark.to_operator)),
    )
    again, _ = store_apply(told, due, 4.0)
    assert channel_facts.told_facts(told, due, again, 71.0) == ()


def test_startup_hands_the_store_each_live_links_lift_untold_and_check_in_told(
    tmp_path: Path,
) -> None:
    from pptmstr import app

    log = FileChannels(tmp_path)
    for fact in (_created(), _LIFT, _lift_told(A), _CHECKED):
        assert log.append(K1, fact) == Appended()
    k2 = LinkKey("brand", "k2")
    for fact in (
        _created("k2", 5.0),
        LinkClosed(6.0, "k2"),
        dataclasses.replace(_LIFT, channel_id="k2"),
    ):
        assert log.append(k2, fact) == Appended()  # closed: nothing in force to tell of
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)

    assert app._read_remembered(restored, log) == (
        (("k1", 10.0, frozenset({B})),),
        (("k1", 10.0, 15.0, True),),
    )


# -- a message between parties that are not its link's members ---------------------


def test_a_message_naming_a_party_off_its_link_is_dropped_at_startup_and_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``send_to_peer`` sends only between a link's members, so a record naming
    another session was not written by it: the startup read drops it and logs
    how many, and keeps the rest.
    """
    from pptmstr import app

    log = FileChannels(tmp_path)
    assert log.append(K1, _created()) == Appended()
    for fact in (
        _said_posted("c-000000000001", sender=(A,), recipient=(B,)),
        _said_posted("c-000000000002", sender=(C,), recipient=(B,)),
        _said_posted("c-000000000003", sender=(A,), recipient=(C,)),
    ):
        assert log.append(K1, fact) == Appended()
    restored = channel_log.restore_all(log)
    assert not isinstance(restored, Unlisted)
    warned: list[str] = []
    monkeypatch.setattr(app.LOG, "warn", lambda where, said: warned.append(said))

    _, mail = app._read_conversations(restored, log, boardlog.Clock(wall=100.0, monotonic=50.0))

    assert [m.id for m in mail] == ["c-000000000001"]
    assert warned == [
        f"{K1}: 2 message(s) of its conversation name a party that is not one of the link's"
        " members, and were dropped"
    ]


def test_a_history_shows_no_message_naming_a_party_off_its_link() -> None:
    """
    A restored message naming a session off a link the store holds is refused
    by the store, and the history names no such party: the reader's own
    message to a session off the link, and one from such a session that was
    handed over, are not shown.
    """
    from pptmstr.channels.text import peer_history_text

    link = LinkKey("brand", "k1")
    said = (
        _said_posted("c-000000000001", sender=(bf.Z,), recipient=(bf.S,), body="kept body"),
        _said_posted("c-000000000002", sender=(bf.Z,), recipient=(C,), body="forged out"),
        _said_posted("c-000000000003", sender=(C,), recipient=(bf.Z,), body="forged in"),
        channel_facts.MessagesDelivered(11.0, "k1", ("c-000000000003",)),
    )
    folded = channel_facts.conversation(link, said, boardlog.Clock(wall=100.0, monotonic=50.0))
    snap, _ = store_apply(_live_link(), ChannelsRestored((), messages=folded.messages), 60.0)
    # The forged ones never reach the store; the kept one does.
    assert "c-000000000001" in snap.concerns
    assert not {"c-000000000002", "c-000000000003"} & set(snap.concerns)

    text = peer_history_text(snap, bf.Z, "brand")

    assert "kept body" in text
    assert "forged" not in text


# -- every fact the writer holds was first reported Deferred ------------------------


def test_every_fact_the_writer_holds_is_first_reported_deferred(tmp_path: Path) -> None:
    """
    A consumer watches a link as behind from its ``Deferred`` report
    (``app._read_outcome``), so a fact held without one would leave a link
    behind and unwatched. Every holding path is driven -- a first failure, a
    fact behind a held one, a sweep's close held behind the operator's, and a
    creation held for that close -- and after each drain every link the
    writer says is behind has had a ``Deferred`` reported for it.
    """
    inner = FileChannels(tmp_path)
    assert inner.append(K1, _created()) == Appended()
    writer = channel_log.ChannelWriter(_Full(inner, K1))
    k2 = LinkKey("brand", "k2")
    deferred: set[LinkKey] = set()

    def settle(count: int) -> None:
        for report in _settled(writer, count):
            if isinstance(report, Outcome) and isinstance(report.result, channel_log.Deferred):
                deferred.add(report.link)
            if isinstance(report, Swept) and isinstance(report.closes, tuple):
                deferred.update(
                    c.link for c in report.closes if isinstance(c.result, channel_log.Deferred)
                )
        held = {link for link in (K1, k2) if writer.behind(link) is not None}
        assert held <= deferred, held - deferred

    writer.submit(K1, LinkClosed(at=2.0, channel_id="k1"))
    settle(1)
    writer.submit(K1, LinkClosed(at=3.0, channel_id="k1"))
    settle(1)
    writer.submit(k2, _created("k2", 5.0))
    settle(2)
    assert writer.behind(K1) is not None and writer.behind(k2) is not None
    writer.close()


def test_only_the_writers_record_step_holds_a_fact() -> None:
    """
    ``_record`` is where a fact is held, and it reports each one ``Deferred``
    (the test above). A second place that holds one would need the same, so
    this fails until it is looked at.
    """
    source = Path(channel_log.__file__).read_text(encoding="utf-8")
    (writer,) = (
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.ClassDef) and n.name == "ChannelWriter"
    )
    holding: set[str] = set()
    for method in writer.body:
        if not isinstance(method, ast.FunctionDef):
            continue
        for node in ast.walk(method):
            stored = (
                isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Store)
                and ast.unparse(node.value) == "self._held"
            )
            appended = (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"
                and ast.unparse(node.func.value).endswith(".facts")
            )
            if stored or appended:
                holding.add(method.name)
    assert holding == {"_record"}
