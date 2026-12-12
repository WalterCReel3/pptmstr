"""
A link's published contracts on disk (``channels.contracts``): versions are copies
whose bytes never change, identified by hashes pptmstr computes from the copy, and
a journal that says what each version is.

Driven against real files under ``tmp_path``: the properties are about what the
kernel does with a name that is taken and with a file written in place.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from pptmstr.channels import contracts
from pptmstr.channels.contracts import (
    CONFIRMED,
    PROVISIONAL,
    Confirmed,
    Contract,
    ContractFile,
    Landed,
    NotLanded,
    Published,
    ReadBy,
)
from pptmstr.journal import codec

PROVIDER = ("s-provider",)
CONSUMER = ("s-consumer",)


def _source(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / "tree" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _publish(link: Path, *sources: Path, **more: object) -> contracts.Version:
    landed = contracts.publish(
        link,
        "orders-api",
        list(sources),
        at=more.pop("at", 10.0),  # type: ignore[arg-type]
        publisher=more.pop("publisher", PROVIDER),  # type: ignore[arg-type]
        manifest=more.pop("manifest", "the order shape"),  # type: ignore[arg-type]
        **more,  # type: ignore[arg-type]
    )
    assert isinstance(landed, Landed), landed
    return landed.version


def test_a_version_is_a_copy_whose_ids_are_the_copys(tmp_path: Path) -> None:
    link = tmp_path / "link"
    schema = _source(tmp_path, "orders.yaml", "type: object\n")
    version = _publish(link, schema, commit="3f2a9c1", repo="acme/api")

    copy = link / contracts.CONTRACTS / "orders-api" / "v1" / "orders.yaml"
    data = copy.read_bytes()
    assert data == b"type: object\n"
    assert os.stat(copy).st_ino != os.stat(schema).st_ino, "copied, never linked"
    assert version.files == (
        ContractFile(
            "orders.yaml",
            len(data),
            hashlib.sha256(data).hexdigest(),
            contracts.blob_id(data),
        ),
    )
    assert (version.number, version.status, version.commit, version.repo) == (
        1,
        PROVISIONAL,
        "3f2a9c1",
        "acme/api",
    )


def test_the_blob_id_is_gits(tmp_path: Path) -> None:
    """O5: the id a consumer's own git gives the same bytes in a SHA-1 repository."""
    data = b"openapi: 3.1\npaths: {}\n"
    path = tmp_path / "f"
    path.write_bytes(data)
    try:
        out = subprocess.run(
            ["git", "hash-object", str(path)], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("no git to compare with")
    assert contracts.blob_id(data) == out


def test_a_published_versions_bytes_never_change_when_the_source_does(tmp_path: Path) -> None:
    """The property: the provider's editor writing in place reaches no version."""
    link = tmp_path / "link"
    schema = _source(tmp_path, "orders.yaml", "v: 1\n")
    first = _publish(link, schema)

    schema.write_text("v: 2, rewritten in place\n")
    assert contracts.check(link, "orders-api", first) == ()
    copy = link / contracts.CONTRACTS / "orders-api" / "v1" / "orders.yaml"
    assert copy.read_text() == "v: 1\n"
    assert not os.access(copy, os.W_OK) or os.geteuid() == 0

    # The only way to change a contract is the next version.
    second = _publish(link, schema, at=20.0)
    assert second.number == 2
    read = contracts.read(link, "orders-api")
    assert read.broken is None
    assert [v.number for v in read.contract.versions] == [1, 2]
    assert contracts.check(link, "orders-api", first) == ()
    assert copy.read_text() == "v: 1\n"


def test_a_copy_changed_behind_pptmstr_is_reported_not_trusted(tmp_path: Path) -> None:
    link = tmp_path / "link"
    version = _publish(link, _source(tmp_path, "a.txt", "same length\n"))
    copy = link / contracts.CONTRACTS / "orders-api" / "v1" / "a.txt"
    os.chmod(copy, 0o644)
    copy.write_text("SAME LENGTH\n")
    (problem,) = contracts.check(link, "orders-api", version)
    assert problem == "a.txt: its bytes are not the ones published"


@pytest.mark.parametrize(
    ("name", "files", "status", "why"),
    [
        ("../escape", ["a.txt"], PROVISIONAL, "not a contract name"),
        ("orders-api", [], PROVISIONAL, "at least one file"),
        ("orders-api", ["a.txt"], "final", "status is"),
        ("orders-api", ["a.txt", "sub/a.txt"], PROVISIONAL, "two files have one name"),
        ("orders-api", ["dir"], PROVISIONAL, "not a regular file"),
        ("orders-api", ["fifo"], PROVISIONAL, "not a regular file"),
    ],
)
def test_a_publish_that_cannot_be_a_version_lands_nothing(
    tmp_path: Path, name: str, files: list[str], status: str, why: str
) -> None:
    link = tmp_path / "link"
    _source(tmp_path, "a.txt", "a")
    _source(tmp_path, "sub/a.txt", "b")
    (tmp_path / "tree" / "dir").mkdir()
    os.mkfifo(tmp_path / "tree" / "fifo")
    landed = contracts.publish(
        link,
        name,
        [tmp_path / "tree" / f for f in files],
        at=1.0,
        publisher=PROVIDER,
        manifest="m",
        status=status,
    )
    assert isinstance(landed, NotLanded) and why in landed.reason
    # Nothing is left behind: no version, and no staging directory.
    held = link / contracts.CONTRACTS / "orders-api"
    assert not held.exists() or list(held.iterdir()) == []


def test_a_number_another_writer_took_is_passed_over(tmp_path: Path) -> None:
    """A version directory with no record -- a writer that died -- is not a version."""
    link = tmp_path / "link"
    orphan = link / contracts.CONTRACTS / "orders-api" / "v1"
    orphan.mkdir(parents=True)
    (orphan / "x").write_text("half a publish")

    version = _publish(link, _source(tmp_path, "a.txt", "a"))
    assert version.number == 2
    # The fold places v2 past the number it skipped, and the orphan is named as
    # bytes without a record, neither hidden nor blocking.
    read = contracts.read(link, "orders-api")
    assert [v.number for v in read.contract.versions] == [2]
    assert read.contract.unplaced == 0
    assert read.unrecorded == (1,)


def test_confirmations_and_reads_fold_onto_the_versions_they_name() -> None:
    files = (ContractFile("a", 1, "0" * 64, "1" * 40),)
    records: list[contracts.Record] = [
        Published(1.0, "c", 1, PROVIDER, files, PROVISIONAL, "first"),
        ReadBy(2.0, "c", 1, CONSUMER),
        Confirmed(3.0, "c", 1, PROVIDER),
        Published(4.0, "c", 2, PROVIDER, files, PROVISIONAL, "changed"),
        # Not the publisher's to confirm; a version that does not exist.
        Confirmed(5.0, "c", 2, CONSUMER),
        ReadBy(6.0, "c", 9, CONSUMER),
        # A number skipped (v3's record never landed) is placed past the gap; one at
        # or below the last placed is not.
        Published(7.0, "c", 4, PROVIDER, files, PROVISIONAL, "past a lost record"),
        Published(7.5, "c", 4, PROVIDER, files, PROVISIONAL, "a second v4"),
        Published(7.6, "c", 3, PROVIDER, files, PROVISIONAL, "behind the last"),
        ReadBy(7.7, "c", 3, CONSUMER),
        ReadBy(7.8, "c", 4, CONSUMER),
        Published(8.0, "other", 3, PROVIDER, files, CONFIRMED, "another contract"),
    ]
    folded = contracts.fold("c", records)
    assert [v.number for v in folded.versions] == [1, 2, 4]
    assert folded.versions[0].confirmed and not folded.versions[1].confirmed
    assert folded.read == {CONSUMER: 4}
    assert folded.unplaced == 6
    assert folded.version(4) == folded.versions[2] and folded.version(3) is None
    # Every version here holds the same bytes, so none is a change after v1's
    # confirmation (``changed_after_confirmation`` is tested by bytes below).
    assert not any(folded.changed_after_confirmation(n) for n in (1, 2, 3, 4))
    assert Contract("c").latest is None and folded.latest == folded.versions[2]


def _files(**named: str) -> tuple[ContractFile, ...]:
    return tuple(
        ContractFile(name, len(text), hashlib.sha256(text.encode()).hexdigest(), "0" * 40)
        for name, text in named.items()
    )


def _changed(*versions: tuple[tuple[ContractFile, ...], bool]) -> list[bool]:
    """``changed_after_confirmation`` of each of ``versions``, each (files, confirmed)."""
    records: list[contracts.Record] = []
    for number, (files, confirmed) in enumerate(versions, start=1):
        records.append(Published(float(number), "c", number, PROVIDER, files, PROVISIONAL, "m"))
        if confirmed:
            records.append(Confirmed(number + 0.5, "c", number, PROVIDER))
    folded = contracts.fold("c", records)
    assert folded.unplaced == 0
    return [folded.changed_after_confirmation(n) for n in range(1, len(versions) + 1)]


def test_the_same_bytes_as_the_confirmed_version_is_not_a_change_after_it() -> None:
    # A re-forward of an already-confirmed origin version: v2 is v1's bytes.
    a = _files(**{"api.yaml": "order: {}\n"})
    assert _changed((a, True), (a, False)) == [False, False]
    # File order is not identity: the same (name, SHA-256) pairs in another order.
    two = _files(**{"a": "1", "b": "2"})
    assert _changed((two, True), (two[::-1], False)) == [False, False]


def test_a_one_byte_change_after_confirmation_is_a_change() -> None:
    before = _files(**{"api.yaml": "order: {}\n"})
    after = _files(**{"api.yaml": "order: []\n"})
    assert _changed((before, True), (after, False)) == [False, True]
    # Provisional churn before any confirmation is never a change after one.
    assert _changed((before, False), (after, False)) == [False, False]


def test_a_file_added_removed_or_renamed_after_confirmation_is_a_change() -> None:
    one = _files(**{"api.yaml": "x"})
    both = _files(**{"api.yaml": "x", "extra.yaml": "y"})
    renamed = _files(**{"api.yml": "x"})
    assert _changed((one, True), (both, False)) == [False, True]
    assert _changed((both, True), (one, False)) == [False, True]
    assert _changed((one, True), (renamed, False)) == [False, True]


def test_a_version_after_two_confirmations_is_compared_with_the_latest() -> None:
    a = _files(**{"api.yaml": "a"})
    b = _files(**{"api.yaml": "b"})
    # v1 a confirmed, v2 b confirmed: v3 back to a differs from v2, the latest.
    assert _changed((a, True), (b, True), (a, False)) == [False, True, True]
    # v3 equal to v2 is not a change, though it differs from v1.
    assert _changed((a, True), (b, True), (b, False)) == [False, True, False]
    # A provisional version between does not move the comparison off v2.
    c = _files(**{"api.yaml": "c"})
    assert _changed((a, True), (b, True), (c, False), (b, False)) == [False, True, True, False]


def test_a_version_over_the_size_bound_is_refused_before_anything_is_copied(
    tmp_path: Path,
) -> None:
    link = tmp_path / "link"
    big = tmp_path / "tree" / "big.bin"
    big.parent.mkdir(parents=True)
    with open(big, "wb") as out:
        out.truncate(contracts.MAX_VERSION_BYTES - 10)
    small = _source(tmp_path, "small.txt", "x" * 11)
    landed = contracts.publish(
        link, "orders-api", [big, small], at=1.0, publisher=PROVIDER, manifest="m"
    )
    assert isinstance(landed, NotLanded)
    assert f"{contracts.MAX_VERSION_BYTES + 1} bytes" in landed.reason
    assert str(contracts.MAX_VERSION_BYTES) in landed.reason
    assert not (link / contracts.CONTRACTS).exists()

    # At the bound exactly, it lands.
    exact = _source(tmp_path, "exact.txt", "x" * 10)
    assert _publish(link, big, exact).number == 1


def test_a_file_that_grows_past_the_bound_while_copied_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The up-front sum is a stat; the copy counts what it actually reads."""
    link = tmp_path / "link"
    source = _source(tmp_path, "a.txt", "x" * 100)
    monkeypatch.setattr(contracts, "MAX_VERSION_BYTES", 150)
    real_stat = os.stat
    monkeypatch.setattr(
        os,
        "stat",
        lambda p, *a, **k: (
            os.stat_result((0, 0, 0, 0, 0, 0, 1, 0, 0, 0))
            if Path(p) == source
            else real_stat(p, *a, **k)
        ),
    )
    grown = source.read_text() * 2
    source.write_text(grown)
    landed = contracts.publish(
        link, "orders-api", [source], at=1.0, publisher=PROVIDER, manifest="m"
    )
    assert isinstance(landed, NotLanded) and "over the 150 bytes" in landed.reason
    held = link / contracts.CONTRACTS / "orders-api"
    assert [e for e in held.iterdir() if e.name != contracts.LOG] == []


def test_a_record_that_fails_is_tried_again_and_a_lost_one_blocks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pptmstr.journal import files

    link = tmp_path / "link"
    monkeypatch.setattr(contracts, "_RECORD_PAUSE", 0.0)
    real = files.append
    failures = [2]

    def flaky(directory: Path, record: object) -> object:
        if failures[0]:
            failures[0] -= 1
            return files.Unwritten("disk said no")
        return real(directory, record)  # type: ignore[arg-type]

    monkeypatch.setattr(files, "append", flaky)
    # Two failures, then the third try lands.
    assert _publish(link, _source(tmp_path, "a.txt", "a")).number == 1

    # Every try fails: the bytes are v2 with no record, and the reply says so.
    failures[0] = contracts._RECORD_TRIES
    lost = contracts.publish(
        link,
        "orders-api",
        [_source(tmp_path, "a.txt", "b")],
        at=2.0,
        publisher=PROVIDER,
        manifest="m",
    )
    assert isinstance(lost, NotLanded)
    assert (
        "v2's bytes landed and its record did not" in lost.reason and "disk said no" in lost.reason
    )

    # The next publish is v3 and is placed; v2 is named, not hidden.
    assert _publish(link, _source(tmp_path, "a.txt", "c")).number == 3
    read = contracts.read(link, "orders-api")
    assert [v.number for v in read.contract.versions] == [1, 3]
    assert read.unrecorded == (2,)


def test_every_record_round_trips_through_the_journal(tmp_path: Path) -> None:
    link = tmp_path / "link"
    first = _publish(link, _source(tmp_path, "a.txt", "a"), status=CONFIRMED)
    assert contracts.note(link, ReadBy(11.0, "orders-api", 1, CONSUMER)) is None
    assert contracts.note(link, Confirmed(12.0, "orders-api", 1, PROVIDER)) is None
    for record in (
        Published(1.0, "c", 1, PROVIDER, first.files, CONFIRMED, "m", "abc", "acme/api", None),
        Confirmed(2.0, "c", 1, PROVIDER),
        ReadBy(3.0, "c", 1, (CONSUMER[0], "agent-1")),
    ):
        assert contracts.decode(contracts.encode(record)) == record
    read = contracts.read(link, "orders-api")
    assert read.broken is None and read.contract.read == {CONSUMER: 1}
    # Confirmed at publish, a later confirmation by the publisher is still a place it
    # cannot go twice: the version holds the first.
    assert read.contract.versions[0].confirmed
    assert contracts.names(link) == ("orders-api",)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda p: p.update(version=0),
        lambda p: p.update(version=True),
        lambda p: p.update(files=[{"name": "a", "size": -1, "sha256": "x", "blob": "y"}]),
        lambda p: p.pop("manifest"),
        lambda p: p.update(publisher=[]),
    ],
)
def test_a_record_that_is_not_one_is_malformed_and_ends_the_read(spoil: object) -> None:
    record = contracts.encode(
        Published(1.0, "c", 1, PROVIDER, (ContractFile("a", 1, "0", "1"),), PROVISIONAL, "m")
    )
    payload = json.loads(record.text)
    spoil(payload)  # type: ignore[operator]
    spoiled = codec.Unrecognised(record.at, record.kind, json.dumps(payload))
    assert isinstance(contracts.decode(spoiled), contracts.Malformed)
