"""
A link's published contracts on disk: immutable versions of a provider's files,
and the journal that says what each version is
(planning/2026-11-20-a-provider-publishes-its-contract.md, Q2-Q4).

**The layout**, under the link's own directory (``channels.log``)::

    <link-id>/contracts/<contract-name>/
        log/        numbered records, one journal: published, confirmed, read
        v1/<files>  the bytes as published, copied, never rewritten
        v2/<files>

``contracts/`` is a subdirectory of the link's directory, as ``messages/`` is, and
for the same reason: a build from before contracts reads only names spelled as a
record (``journal.files.ordinals``) and lists no deeper than a link's id
(``FileChannels._links_under``), so it reads, lists and sweeps a link holding one
exactly as a link without one.

**A version is bytes, and its bytes never change.** Each file is *copied* -- never
hard-linked, which would share the provider's inode and let an editor writing in
place rewrite the version under its readers -- into a staging directory, read back
and hashed there, made read-only, and then the staging directory is renamed to
``v<N>``. A rename onto a version that exists fails, so two writers never share a
number, and a version appears whole or not at all. Nothing here removes or rewrites
a version: a provider that published wrongly publishes the next one (R4).

**Identity is computed by pptmstr from the copy**: each file's SHA-256, and its
git blob id, ``sha1("blob <len>\\0" + bytes)``. The blob id is SHA-1, the object
format of a SHA-1 repository; a SHA-256 repository names the same bytes otherwise
(O5). The commit and repository are the provider's claim, held as stated and never
checked: pptmstr runs no git in an agent's tree (R5).

**What a version says is in its journal, not its directory.** A ``v<N>`` with no
``contract-published`` record -- a writer that died between the rename and the
append, or an append that failed every try -- is not a version; the next publish
takes the number after it, and the fold places that one all the same. Such a
directory is not hidden: ``read`` names it as bytes without a record
(``ContractRead.unrecorded``). The fold (``fold``) applies each record only where
one writer could have appended it after the ones before, and counts the rest as
unplaced, as a link's own fold does.

Files only, no directories (O4). **A version holds at most ``MAX_VERSION_BYTES``**
(O2, the lead's bound): contracts are interface files, and pptmstr copies them
outside the sandbox at an agent's request, so a version that size is refused
before anything is copied, and a file that grows past it while it is copied is
refused too. A file is copied in chunks and never held whole in memory.

Version directories are mode 0700, owned by pptmstr (``tempfile.mkdtemp``): no
session reads them by path, and a member gets a version's bytes through the
contract tools.

**A forwarded version** (``forward``, R10) is another link's version copied onto
this one as its next version: the same bytes and hashes, the source's manifest,
status and claims, and an ``Origin`` pptmstr builds from the source's journal. A
version forwarded on again keeps the chain, so its origin names first the link and
session that published it, and then every link it passed through.

Who may publish which files, who forwards, and who reads a version, are the
tools' (``bus``). This module copies what it is handed and records what it is told.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, ClassVar, Final

from .. import boardlog
from ..journal import codec, files

# The subdirectory of a link's directory its contracts are kept in. Not a record's
# name (``files.ordinals``), so neither the link's own read nor its conversation's
# takes it.
CONTRACTS: Final = "contracts"
# A contract's journal, beside its versions.
LOG: Final = "log"
# A version's directory: ``v`` and its number, from 1.
_VERSION = re.compile(r"v([1-9][0-9]{0,8})")
# What a staging directory is called while a version is copied into it. Never a
# version's name, so a reader never takes one for a version.
_STAGING_PREFIX: Final = ".staging-"
# How many numbers a publish tries past the first free one before it gives up: a
# rename that lost to another writer moves to the next.
_TRIES: Final = 64
_CHUNK: Final = 1 << 20
# The most bytes one version's files may total (O2): 10 MiB.
MAX_VERSION_BYTES: Final = 10 * (1 << 20)
# How many times a version's record is tried before the publish reports its bytes
# landed without one, and the pause before each retry, in seconds.
_RECORD_TRIES: Final = 3
_RECORD_PAUSE: Final = 0.1

# A contract's name, and a file's name inside a version: one plain path entry.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

PROVISIONAL: Final = "provisional"
CONFIRMED: Final = "confirmed"


def is_contract_name(name: str) -> bool:
    """Whether ``name`` may name a contract: one plain directory entry, no dot first."""
    return bool(_NAME.fullmatch(name)) and not name.endswith(".")


def blob_id(data: bytes) -> str:
    """The git blob id of ``data`` in a SHA-1 repository (O5)."""
    return hashlib.sha1(b"blob %d\x00" % len(data) + data, usedforsecurity=False).hexdigest()


# -- the records --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ContractFile:
    """One file of a version: its name in the version, its size and its two ids."""

    name: str
    size: int
    sha256: str
    blob: str


@dataclass(frozen=True, slots=True)
class Hop:
    """
    One link a forwarded version passed through: the link by name and id, its
    version number there, and the node that put it there -- its author on the
    first link, the member that forwarded it on every later one.
    """

    channel: str
    link: str
    version: int
    publisher: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Origin:
    """
    Where a forwarded version came from (R10): the link it was read from, by name
    and id, that link's version number, and the node that published it there.
    Stamped by pptmstr from the source's own journal and the link the store
    names, never from anything the forwarder said.

    ``earlier`` is the source's own provenance when the source was itself
    forwarded: its chain, first publisher first, so ``first`` is always the link
    and session that authored the interface, however many links it came through.
    Empty for a version forwarded from where it was published, and for a record
    written before chains were kept, which then reads as one hop. The fields
    above stay the immediate source, which is what the forwarder had to be a
    member of and what a re-forward is compared against.
    """

    channel: str
    link: str
    version: int
    publisher: tuple[str, ...]
    earlier: tuple[Hop, ...] = ()

    @property
    def hops(self) -> tuple[Hop, ...]:
        """Every link the version passed through, its first publisher first."""
        return (*self.earlier, Hop(self.channel, self.link, self.version, self.publisher))

    @property
    def first(self) -> Hop:
        """Where the version was published by its author."""
        return self.hops[0]


@dataclass(frozen=True, slots=True)
class Published:
    """
    A version landed. ``publisher`` is the node that put it on this link: its
    author, or for a forwarded version the member that forwarded it. ``status`` is
    ``provisional`` or ``confirmed`` as published; ``commit`` and ``repo`` are the
    publisher's claim; ``manifest`` is its words about the version; ``origin`` is
    None for a version published on this link by its publisher, and where it was
    forwarded from otherwise.
    """

    KIND: ClassVar[str] = "contract-published"

    at: float
    contract: str
    version: int
    publisher: tuple[str, ...]
    files: tuple[ContractFile, ...]
    status: str
    manifest: str
    commit: str | None = None
    repo: str | None = None
    origin: Origin | None = None


@dataclass(frozen=True, slots=True)
class Confirmed:
    """The publisher confirmed an existing version, with no new bytes (R6)."""

    KIND: ClassVar[str] = "contract-confirmed"

    at: float
    contract: str
    version: int
    by: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReadBy:
    """A member read a version: its acknowledgement of it (R8)."""

    KIND: ClassVar[str] = "contract-read"

    at: float
    contract: str
    version: int
    by: tuple[str, ...]


Record = Published | Confirmed | ReadBy
_KINDS: Mapping[str, type[Record]] = {k.KIND: k for k in (Published, Confirmed, ReadBy)}
assert not set(_KINDS) & set(boardlog.KINDS.by_name), "a kind is shared with the board"


@dataclass(frozen=True, slots=True)
class Malformed:
    """A record of a contract kind that is not one, and why."""

    reason: str


def encode(record: Record) -> codec.Unrecognised:
    """``record`` as the journal carries it: its own text, as a link fact is."""
    payload: dict[str, Any] = {"kind": record.KIND}
    for each in fields(record):
        name = each.name
        value = getattr(record, name)
        if name == "files":
            value = [
                {"name": f.name, "size": f.size, "sha256": f.sha256, "blob": f.blob} for f in value
            ]
        elif isinstance(value, Origin):
            hop = _hop_payload(value)
            # Absent rather than empty for one hop, so a one-hop record's bytes are
            # the ones a build without chains writes and reads.
            if value.earlier:
                hop["earlier"] = [_hop_payload(h) for h in value.earlier]
            value = hop
        elif isinstance(value, tuple):
            value = list(value)
        payload[name] = value
    return codec.Unrecognised(
        at=record.at, kind=record.KIND, text=json.dumps(payload, allow_nan=False)
    )


def _hop_payload(hop: Hop | Origin) -> dict[str, Any]:
    return {
        "channel": hop.channel,
        "link": hop.link,
        "version": hop.version,
        "publisher": list(hop.publisher),
    }


def decode(record: codec.Unrecognised) -> Record | Malformed:
    """The contract record ``record`` holds, or why it holds none."""
    cls = _KINDS.get(record.kind)
    if cls is None:
        return Malformed(f"{record.kind}: not a contract record")
    try:
        payload = json.loads(record.text)
        if not isinstance(payload, dict):
            return Malformed(f"{record.kind}: not a JSON object")
        if cls is Published:
            return Published(
                at=_number(payload["at"]),
                contract=_text(payload["contract"]),
                version=_count(payload["version"]),
                publisher=_node(payload["publisher"]),
                files=tuple(_file(f) for f in _list(payload["files"])),
                status=_text(payload["status"]),
                manifest=_text(payload["manifest"]),
                commit=_maybe_text(payload.get("commit")),
                repo=_maybe_text(payload.get("repo")),
                origin=_origin(payload.get("origin")),
            )
        made = cls(  # type: ignore[call-arg]
            at=_number(payload["at"]),
            contract=_text(payload["contract"]),
            version=_count(payload["version"]),
            by=_node(payload["by"]),
        )
        return made
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        return Malformed(f"{record.kind}: {type(exc).__name__}: {exc}")


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("not a number")
    return float(value)


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise TypeError("not a version number")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("not text")
    return value


def _maybe_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _list(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError("not a list")
    return value


def _node(value: object) -> tuple[str, ...]:
    items = _list(value)
    if not 1 <= len(items) <= 2 or not isinstance(items[0], str):
        raise TypeError("not a node")
    if len(items) == 2 and items[1] is not None and not isinstance(items[1], str):
        raise TypeError("not a node")
    return tuple(i for i in items if i is not None)


def _origin(value: object) -> Origin | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise TypeError("not an origin")
    hop = _hop(value)
    earlier = value.get("earlier")
    return Origin(
        channel=hop.channel,
        link=hop.link,
        version=hop.version,
        publisher=hop.publisher,
        earlier=() if earlier is None else tuple(_hop(h) for h in _list(earlier)),
    )


def _hop(value: object) -> Hop:
    if not isinstance(value, dict):
        raise TypeError("not an origin")
    return Hop(
        channel=_text(value["channel"]),
        link=_text(value["link"]),
        version=_count(value["version"]),
        publisher=_node(value["publisher"]),
    )


def _file(value: object) -> ContractFile:
    if not isinstance(value, dict):
        raise TypeError("not a file")
    size = value["size"]
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise TypeError("not a size")
    return ContractFile(
        name=_text(value["name"]),
        size=size,
        sha256=_text(value["sha256"]),
        blob=_text(value["blob"]),
    )


# -- the fold -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Version:
    """One version as its journal says: what it holds, who published it, how settled."""

    number: int
    publisher: tuple[str, ...]
    files: tuple[ContractFile, ...]
    status: str
    manifest: str
    at: float
    commit: str | None = None
    repo: str | None = None
    origin: Origin | None = None
    confirmed_at: float | None = None

    @property
    def confirmed(self) -> bool:
        return self.status == CONFIRMED or self.confirmed_at is not None


@dataclass(frozen=True, slots=True)
class Contract:
    """
    One contract as its journal says, in version order: its versions, the latest
    each member read (by node), and how many records could not be applied.
    Version numbers rise and need not be consecutive: a number with no record is
    a version whose bytes landed and whose record did not.
    """

    name: str
    versions: tuple[Version, ...] = ()
    read: Mapping[tuple[str, ...], int] = field(default_factory=dict)
    unplaced: int = 0

    @property
    def latest(self) -> Version | None:
        return self.versions[-1] if self.versions else None

    def version(self, number: int) -> Version | None:
        """Version ``number``, or None when the journal places none by that number."""
        return next((v for v in self.versions if v.number == number), None)

    def changed_after_confirmation(self, number: int) -> bool:
        """
        Whether version ``number`` differs from the latest earlier confirmed
        version: the event of the retrospective's §3 row 4, never routine churn.

        "Differs" is by bytes: the two versions' sets of (name, SHA-256) are
        unequal, so a file added, removed, renamed or altered is a change. A
        version with the same bytes as that confirmed one is not, which is what a
        re-forward of an already-confirmed origin version is. False when no
        earlier version is confirmed, or when the journal places no ``number``.
        """
        version = self.version(number)
        confirmed = next(
            (v for v in reversed(self.versions) if v.number < number and v.confirmed), None
        )
        if version is None or confirmed is None:
            return False
        return _file_ids(version) != _file_ids(confirmed)


def _file_ids(version: Version) -> frozenset[tuple[str, str]]:
    return frozenset((f.name, f.sha256) for f in version.files)


def fold(name: str, records: Iterable[Record]) -> Contract:
    """
    ``name``'s contract from its journal's records, in order. Pure.

    A publication applies only past the last number placed, of this contract,
    with a status pptmstr writes; a confirmation only by the version's publisher,
    of a version that exists; a read only of a version that exists. Anything else
    is counted as unplaced and changes nothing.

    A number may be skipped: ``publish`` takes the number past every version
    directory, so a version whose record never landed leaves its number unused,
    and the next one is placed past it rather than blocking every later version.
    """
    versions: list[Version] = []
    read: dict[tuple[str, ...], int] = {}
    unplaced = 0
    for record in records:
        if record.contract != name:
            unplaced += 1
            continue
        last = versions[-1].number if versions else 0
        match record:
            case Published():
                if record.version <= last or record.status not in (
                    PROVISIONAL,
                    CONFIRMED,
                ):
                    unplaced += 1
                    continue
                versions.append(_version_of(record))
            case Confirmed():
                at = next((i for i, v in enumerate(versions) if v.number == record.version), None)
                if at is None:
                    unplaced += 1
                    continue
                held = versions[at]
                if held.publisher != record.by or held.confirmed_at is not None:
                    unplaced += 1
                    continue
                versions[at] = _confirmed(held, record.at)
            case ReadBy():
                if not any(v.number == record.version for v in versions):
                    unplaced += 1
                    continue
                read[record.by] = max(read.get(record.by, 0), record.version)
    return Contract(name, tuple(versions), read, unplaced)


def _confirmed(version: Version, at: float) -> Version:
    return Version(
        number=version.number,
        publisher=version.publisher,
        files=version.files,
        status=version.status,
        manifest=version.manifest,
        at=version.at,
        commit=version.commit,
        repo=version.repo,
        origin=version.origin,
        confirmed_at=at,
    )


# -- on disk ------------------------------------------------------------------------


def contract_dir(link_dir: Path, name: str) -> Path | None:
    """Where ``name``'s contract lives under the link at ``link_dir``, or None for a bad name."""
    return link_dir / CONTRACTS / name if is_contract_name(name) else None


def version_dir(link_dir: Path, name: str, version: int) -> Path | None:
    """Where version ``version`` of ``name`` is copied to, or None for a bad name or number."""
    where = contract_dir(link_dir, name)
    return None if where is None or version < 1 else where / f"v{version}"


@dataclass(frozen=True, slots=True)
class Landed:
    """A version is on disk, whole, and its journal says so."""

    version: Version


@dataclass(frozen=True, slots=True)
class NotLanded:
    """Nothing was published, or a version's bytes landed and its record did not; why."""

    reason: str


def publish(
    link_dir: Path,
    name: str,
    sources: Sequence[Path],
    *,
    at: float,
    publisher: tuple[str, ...],
    manifest: str,
    status: str = PROVISIONAL,
    commit: str | None = None,
    repo: str | None = None,
    admit: Callable[[Path], str | None] | None = None,
) -> Landed | NotLanded:
    """
    Copy ``sources`` into the next version of ``name`` under the link at
    ``link_dir``, and record it. Never raises.

    ``admit``, when given, is asked of the path each source *is* once it is
    open -- the kernel's name for the open file, symlinks and ``..`` already
    followed -- and a reason it gives refuses the publish. Asked of the open
    file and not of the name the caller gave, so a name swapped for a symlink
    between a caller's check and the copy is measured where it leads.

    Refused before anything is copied: a bad contract name, no files, a status
    that is neither word, two files with one name, a name that is not a plain
    entry, and a source that is not a regular file when opened. Each source is
    copied as the bytes it has when it is read, and the version records the copy's
    hashes, not the source's: what a reader gets is what was hashed.
    """
    where = contract_dir(link_dir, name)
    if where is None:
        return NotLanded(f"{name!r} is not a contract name")
    if not sources:
        return NotLanded("a version holds at least one file")
    if status not in (PROVISIONAL, CONFIRMED):
        return NotLanded(f"status is {PROVISIONAL!r} or {CONFIRMED!r}")
    names = [source.name for source in sources]
    if len(set(names)) != len(names):
        return NotLanded("two files have one name, and a version holds files by name")
    unplain = [n for n in names if not is_contract_name(n)]
    if unplain:
        return NotLanded(f"{unplain[0]!r} is not a file name a version can hold")
    try:
        total = sum(os.stat(source).st_size for source in sources)
    except OSError as exc:
        return NotLanded(f"{type(exc).__name__}: {exc}")
    if total > MAX_VERSION_BYTES:
        return NotLanded(_too_large(total))
    landed = _land(where, sources, admit=admit)
    if isinstance(landed, NotLanded):
        return landed
    number, held = landed
    return _record(
        where,
        Published(
            at=at,
            contract=name,
            version=number,
            publisher=publisher,
            files=held,
            status=status,
            manifest=manifest,
            commit=commit,
            repo=repo,
        ),
    )


def forward(
    source_dir: Path,
    name: str,
    version: Version,
    target_dir: Path,
    *,
    at: float,
    forwarder: tuple[str, ...],
    source_channel: str,
    source_link: str,
) -> Landed | NotLanded:
    """
    Copy ``version`` of ``name`` from the link at ``source_dir`` into the next
    version of ``name`` under the link at ``target_dir``, and record it with its
    origin (R10). Never raises.

    The new version is the source's bytes, copied from the source's own version
    directory and never linked, and it lands only when every copied file's name,
    size, SHA-256 and blob id equal the source record's: the source is checked
    before the copy (``check``) and the copy is compared before it is numbered.
    Its manifest, status, commit and repo are the source version's. Its origin is
    built here from ``version`` as the source's journal placed it and the link
    the caller names as the source, so nothing the forwarder said is in it; when
    ``version`` was itself forwarded, its origin's chain is kept ahead of this hop.
    ``forwarder`` is the record's publisher: the member that put it on this link.
    """
    where = contract_dir(target_dir, name)
    source = version_dir(source_dir, name, version.number)
    if where is None or source is None:
        return NotLanded(f"{name!r} is not a contract name")
    if os.path.realpath(source_dir) == os.path.realpath(target_dir):
        return NotLanded("a version is forwarded to another link, not to its own")
    if not version.files:
        return NotLanded(f"v{version.number} holds no file")
    altered = check(source_dir, name, version)
    if altered:
        return NotLanded(
            f"v{version.number}'s bytes on disk are not the ones published, so it is not "
            f"forwarded: {'; '.join(altered)}"
        )
    landed = _land(where, [source / f.name for f in version.files], expect=version.files)
    if isinstance(landed, NotLanded):
        return landed
    number, held = landed
    return _record(
        where,
        Published(
            at=at,
            contract=name,
            version=number,
            publisher=forwarder,
            files=held,
            status=CONFIRMED if version.confirmed else PROVISIONAL,
            manifest=version.manifest,
            commit=version.commit,
            repo=version.repo,
            origin=Origin(
                channel=source_channel,
                link=source_link,
                version=version.number,
                publisher=version.publisher,
                earlier=() if version.origin is None else version.origin.hops,
            ),
        ),
    )


def _land(
    where: Path,
    sources: Sequence[Path],
    *,
    admit: Callable[[Path], str | None] | None = None,
    expect: tuple[ContractFile, ...] | None = None,
) -> tuple[int, tuple[ContractFile, ...]] | NotLanded:
    """
    Copy ``sources`` into a staging directory under the contract at ``where`` and
    rename it to the next ``v<N>``; N and the copies' identities, or why nothing
    landed. With ``expect``, the copies must be exactly those files, by name,
    size and both ids, or nothing lands.
    """
    try:
        where.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=_STAGING_PREFIX, dir=where))
    except OSError as exc:
        return NotLanded(f"{type(exc).__name__}: {exc}")
    try:
        held: tuple[ContractFile, ...] = ()
        for source in sources:
            room = MAX_VERSION_BYTES - sum(f.size for f in held)
            held += (_copied(source, staging, room, admit),)
        if expect is not None and held != expect:
            raise ValueError("the copy is not the source version's bytes")
        _seal(staging)
        number = _claim(where, staging)
    except (OSError, ValueError) as exc:
        # The staging directory is this call's own, named by ``mkdtemp`` for it, and
        # never a version: removing it removes nothing anybody published.
        shutil.rmtree(staging, ignore_errors=True)
        return NotLanded(f"{type(exc).__name__}: {exc}")
    return number, held


def _record(where: Path, record: Published) -> Landed | NotLanded:
    """Append ``record`` to the journal of the contract at ``where``; the version it is."""
    written = _recorded(where / LOG, record)
    if written is not None:
        return NotLanded(
            f"v{record.version}'s bytes landed and its record did not, after "
            f"{_RECORD_TRIES} tries: {written}. The next version is placed past it, and "
            f"it is shown as bytes without a record"
        )
    return Landed(_version_of(record))


def _version_of(record: Published) -> Version:
    return Version(
        number=record.version,
        publisher=record.publisher,
        files=record.files,
        status=record.status,
        manifest=record.manifest,
        at=record.at,
        commit=record.commit,
        repo=record.repo,
        origin=record.origin,
    )


def _too_large(total: int) -> str:
    return (
        f"the files total {total} bytes, over the {MAX_VERSION_BYTES} bytes (10 MiB) a "
        f"version may hold: a contract is interface files"
    )


def _recorded(log: Path, record: Published) -> str | None:
    """
    Append ``record`` to the journal at ``log``, trying ``_RECORD_TRIES`` times;
    why it did not land, or None. Bounded and not held for the run: a record lost
    here leaves its bytes named as unrecorded and blocks no later version (``fold``).
    """
    reason = ""
    for attempt in range(_RECORD_TRIES):
        if attempt:
            time.sleep(_RECORD_PAUSE * attempt)
        written = files.append(log, encode(record))
        if not isinstance(written, files.Unwritten):
            return None
        reason = written.reason
    return reason


def note(link_dir: Path, record: Confirmed | ReadBy) -> str | None:
    """Append a confirmation or a read to ``record.contract``'s journal; why not, or None."""
    where = contract_dir(link_dir, record.contract)
    if where is None:
        return f"{record.contract!r} is not a contract name"
    written = files.append(where / LOG, encode(record))
    return written.reason if isinstance(written, files.Unwritten) else None


@dataclass(frozen=True, slots=True)
class ContractRead:
    """
    One contract's journal as read: the fold, where the read broke, if it did, and
    every version directory on disk that the fold places no version for -- bytes
    without a record.
    """

    contract: Contract
    broken: str | None = None
    unrecorded: tuple[int, ...] = ()


def read(link_dir: Path, name: str) -> ContractRead:
    """``name``'s journal under the link at ``link_dir``, folded. Never raises."""
    where = contract_dir(link_dir, name)
    if where is None:
        return ContractRead(Contract(name), broken=f"{name!r} is not a contract name")
    log = files.read(where / LOG, boardlog.KINDS)
    records: list[Record] = []
    broken = None if log.damage is None else f"{log.damage.ordinal}: {log.damage.reason}"
    for each in log.records:
        decoded = (
            decode(each) if isinstance(each, codec.Unrecognised) else Malformed("a board record")
        )
        if isinstance(decoded, Malformed):
            broken = broken or decoded.reason
            break
        records.append(decoded)
    folded = fold(name, records)
    placed = {v.number for v in folded.versions}
    try:
        entries = os.listdir(where)
    except OSError:
        entries = []
    on_disk = sorted(int(m.group(1)) for e in entries if (m := _VERSION.fullmatch(e)))
    return ContractRead(folded, broken, tuple(n for n in on_disk if n not in placed))


def names(link_dir: Path) -> tuple[str, ...]:
    """Every contract under the link at ``link_dir``, sorted; none when it has none."""
    try:
        entries = os.listdir(link_dir / CONTRACTS)
    except OSError:
        return ()
    return tuple(sorted(e for e in entries if is_contract_name(e)))


def check(link_dir: Path, name: str, version: Version) -> tuple[str, ...]:
    """
    Every way the bytes of ``version`` on disk differ from what its record says:
    a file missing, a size, a SHA-256. Empty when they are the bytes published.
    """
    where = version_dir(link_dir, name, version.number)
    if where is None:
        return (f"{name!r} is not a contract name",)
    problems: list[str] = []
    for held in version.files:
        try:
            digest, size = _hashed(where / held.name)[:2]
        except OSError as exc:
            problems.append(f"{held.name}: {type(exc).__name__}: {exc}")
            continue
        if size != held.size:
            problems.append(f"{held.name}: {size} bytes, published as {held.size}")
        elif digest != held.sha256:
            problems.append(f"{held.name}: its bytes are not the ones published")
    return tuple(problems)


def opened_path(fd: int, named: Path) -> Path:
    """
    Where the file open on ``fd`` is: the kernel's own answer where it gives one
    (``/proc/self/fd``), and otherwise ``named`` resolved now, symlinks followed.
    """
    try:
        return Path(os.readlink(f"/proc/self/fd/{fd}"))
    except OSError:
        return Path(os.path.realpath(named))


def _copied(
    source: Path, staging: Path, room: int, admit: Callable[[Path], str | None] | None = None
) -> ContractFile:
    """
    ``source``'s bytes as a new file in ``staging``, created exclusively, and the
    copy's identity, hashed from the copy. Refuses a source that is not a regular
    file once open, so a FIFO cannot hold the publish and a directory is not one,
    one ``admit`` refuses where it is open, and one that grows past ``room`` bytes
    while it is copied.

    **With ``admit``, a file with more than one hard link is refused too.**
    ``admit`` is asked of the one location the kernel reports for the open file,
    and a hard link's other names (a credential the session may not read, say)
    are nowhere to be found from it. Both facts come from the one ``fstat`` of
    the open descriptor, so nothing can be swapped in between. Without ``admit``
    the source is pptmstr's own contract store, whose files pptmstr made, and is
    not refused for its links.
    """
    target = staging / source.name
    # Non-blocking to open, so a FIFO is refused by the check below rather than
    # waited on; a regular file reads the same either way.
    opened = os.open(source, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0))
    found = os.fstat(opened)
    if not stat.S_ISREG(found.st_mode):
        os.close(opened)
        raise ValueError(f"{source.name} is not a regular file")
    if admit is not None and found.st_nlink > 1:
        os.close(opened)
        raise ValueError(
            f"{source.name} has {found.st_nlink} hard links: a file with more than one "
            f"is never published, because where its other names are cannot be checked"
        )
    refused = None if admit is None else admit(opened_path(opened, source))
    if refused is not None:
        os.close(opened)
        raise ValueError(refused)
    with os.fdopen(opened, "rb") as src:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as dst:
            copied = 0
            while chunk := src.read(_CHUNK):
                copied += len(chunk)
                if copied > room:
                    raise ValueError(_too_large(MAX_VERSION_BYTES - room + copied))
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
    digest, size, blob = _hashed(target)
    os.chmod(target, 0o444)
    return ContractFile(name=source.name, size=size, sha256=digest, blob=blob)


def _hashed(path: Path) -> tuple[str, int, str]:
    """A file's SHA-256, its size and its git blob id, read in chunks."""
    size = os.stat(path).st_size
    sha = hashlib.sha256()
    blob = hashlib.sha1(b"blob %d\x00" % size, usedforsecurity=False)
    read = 0
    with open(path, "rb") as held:
        while chunk := held.read(_CHUNK):
            sha.update(chunk)
            blob.update(chunk)
            read += len(chunk)
    if read != size:
        raise OSError(f"{path.name} changed size while it was read")
    return sha.hexdigest(), size, blob.hexdigest()


def _seal(staging: Path) -> None:
    """Flush the staging directory's entries, so the rename names whole files."""
    fd = os.open(staging, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _claim(where: Path, staging: Path) -> int:
    """
    Rename ``staging`` to the first free ``v<N>`` past every version directory
    there, and return N. A rename onto a directory that holds files fails, so a
    number another writer took is passed over; a version directory is never empty.
    """
    taken = [int(m.group(1)) for e in os.listdir(where) if (m := _VERSION.fullmatch(e))]
    start = max(taken, default=0) + 1
    for number in range(start, start + _TRIES):
        try:
            os.rename(staging, where / f"v{number}")
        except OSError:
            continue
        fd = os.open(where, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return number
    raise OSError(f"no free version number from v{start} after {_TRIES} tries")
