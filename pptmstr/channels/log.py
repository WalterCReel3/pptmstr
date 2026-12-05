"""
The links between leads on disk: one log per link, behind a seam a second
backend can stand behind.

**A link's facts live in its own log**, at ``root() / <name> / <link-id>``,
which is ``config_dir()/channels/<name>/<link-id>/``. Not in a member's board
log: a copy in each member's log makes a log unappendable for good in ordinary
use (an unlink logged by a member closed at link time is a stray) and a link
landing on a session mid-resume goes unrecorded. Not under ``boards/`` either,
which is ``boardsync.migrate``'s legacy root and would be carried off as a
session. The reasoning is in section Q5 of the sqlite-inspection evidence in
``planning/2026-10-17-two-leads-in-one-window-share-a-channel.md``.

**One log per link, not per name** (Decided 9, revised). A name is unique only
among live links, so linking a name again -- after its earlier links were
closed, or were lost to a log that could not be read -- starts a fresh log under
a fresh id. Damage to one log then reaches one link. **Linking a name closes
every earlier link under it** whose log holds no close (``ChannelWriter``), so
a link withheld at startup -- which never reaches the store, and so is never
closed there -- stops counting against the name once the operator links it
again, and no failure leaves a name that can never be linked again.

**A link's conversation is kept beside its log, not in it**, at
``<link-id>/messages/`` (``MESSAGES``): every message between its leads, every
delivery and every withdrawal (``facts.Message``), numbered as the link's own
records are. Not among them, because ``~/.config/pptmstr`` is shared by every
checkout, and a build from before messages reads the same links: its relink
sweep closes a link whose log holds a kind it does not know (``owes_close``).
That build's reader takes only names spelled as a record
(``journal.files._ordinals``) and its listing looks no deeper than a link's id,
so the subdirectory is invisible to it. A link made by this build has the
subdirectory from its creation on, so "no message yet" is told apart from "made
before conversations were kept" (``facts.Conversation.kept``).

**A link's published contracts are kept beside it too**, at ``<link-id>/contracts/``
(``contracts.CONTRACTS``): one directory per contract, holding its journal and its
versions' copied bytes (``channels.contracts``). It is a subdirectory for the same
reason ``messages/`` is: nothing here, and nothing in a build from before
contracts, reads, lists or sweeps it, so a link holding one is read exactly as a
link without one. It is made by the first publish and not at the link's creation:
no contract is the ordinary case, and a link from before contracts has none.

**A link's pause is kept beside it as well**, at ``<link-id>/pauses/`` (``PAUSES``):
every pause set on it and every lift (``facts.PauseFact``), numbered as its
records are (planning/2026-11-20-a-lead-reads-what-is-pending.md, R12). Apart from
the log for ``messages/``'s reason, and apart from the conversation so link-1's
reader never meets a kind it does not read. Made by the first pause, under a link
whose directory is there already: a pause never makes a link's directory, which a
listing would then find holding no link.

**A link's charter edits are kept beside it too**, at ``<link-id>/charter/``
(``CHARTERS``): every edit the operator made after linking (``facts.CharterEdited``,
operator ruling dq-4ca87edbada5), for ``pauses/``'s reasons and made the way
``pauses/`` is, by the first edit under a link that is there. The charter a link was
made with stays on its creation record; the latest edit is its charter now
(``facts.chartered``), applied at startup before the link reaches the store.

**Who of a closed link's leads is still to be told it closed is kept beside it**,
at ``<link-id>/told/`` (``TOLD``): that a close left mail on it and whom it names,
and each lead told on its read (``facts.LinkLeftUntold``, ``facts.LinkCloseTold``),
so a lead down at the close is told after a restart (``facts.untold``). For
``pauses/``'s reasons, and made the way ``pauses/`` is, by the first such close
under a link that is there. A relink's sweep writes one for an earlier link it
closes whose conversation leaves mail (``ChannelWriter._sweep``). Who of a live
link's leads is still to be told of a lift, and the latest check-in told, are
kept there too (``facts.LinkLiftUntold``, ``facts.LinkLiftTold``,
``facts.LinkCheckInTold``), so neither is told twice across a restart
(``facts.remembered``).

**A link whose log is not whole restores as not live** (``restore_all``): a log
that was not read whole, holds a fact this build cannot place, or says its
writer stopped is not trusted to hold the link's close, so the link is not
trusted as open. That is "unlink wins", and it is why a close behind damage --
written, and never read back -- cannot leave a link open. A stop marker is
read and never written by this build: its writer keeps a fact that did not
land and tries it again (``ChannelWriter``).

**The seam is an append-only, ordered sequence of typed facts keyed by link**
(``ChannelLog``): append a fact, read every fact in order with where the read
broke, and say whether the log is whole, short or stopped. It has no query and
no update, because a current-state table loses what a log of facts keeps: a
contested fact marked as one, and an unknown kind making the log short rather
than vanishing. Listing the links is there as well, because the one reader --
the startup read of every log -- needs it from any backend, and it answers
"could not look" apart from "none". ``tests/test_channels.py`` holds one
contract test that every implementation must pass; ``FileChannels`` is the only
one today.

**The file implementation is a journal, as a board log is** (``pptmstr.journal``).
One record per file, *linked* into place: ``os.link`` refuses a name that exists,
atomically, and the writer that lost the race takes the next ordinal, so two
windows appending to one link lose no fact. ``files.read`` gives the readable
prefix and where it broke. It reads under the board's kind table
(``boardlog.KINDS``), and a link fact's codec, the fold, ``judge``,
``owes_close`` and ``outcomes`` are pure, in ``channels.facts``.

**The logs are read once, at startup**, in the single-threaded slot where board
logs are migrated and before any session can start (``app._restore_channels``);
each log's links and its state come from that one read. Appends then go through
``ChannelWriter``, off the thread that draws.

**Nothing here deletes a log, and a name is never renamed**: the name is a
directory.
"""

from __future__ import annotations

import dataclasses
import os
import stat
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol, overload

from .. import boardlog, serialworker, settings
from ..journal import codec, files

# Re-exported: the seam's "could not look", which the shell matches on.
from ..journal.files import Unlisted as Unlisted
from ..model import LeftOn
from ..serialworker import SerialWorker
from .facts import (
    ChannelState,
    CharterEdited,
    Chartering,
    CharterRead,
    Conversation,
    Fact,
    LinkClosed,
    LinkCreated,
    LinkKey,
    LinkLeftUntold,
    Malformed,
    Message,
    PauseFact,
    PauseRead,
    Pausing,
    Read,
    Said,
    Short,
    Stopped,
    TellFact,
    Telling,
    TellRead,
    Whole,
    assess,
    conversation,
    decode,
    decode_charter,
    decode_message,
    decode_pause,
    decode_tell,
    encode,
    judge,
    left_at_close,
    owes_close,
    restore,
)

# Re-exported: what ``behind`` reports, which the shell names as the log's.
from .records import Behind as Behind
from .records import Channel, ChannelId, is_channel_name

# The longest charter a link is made with, in characters (``app.link_leads``).
# A character costs at most twelve bytes in a record -- an astral one is two
# ``\\uXXXX`` escapes -- so a charter this long is under a tenth of
# ``files.MAX_RECORD_BYTES``, and its link's first fact always fits.
CHARTER_CHARS = 8192

# The subdirectory of a link's directory its conversation is kept in. Not a
# record's name (``files._ordinals``), so a link's own read never takes it.
MESSAGES = "messages"

# The subdirectory of a link's directory its pauses are kept in, for ``MESSAGES``'s
# reason.
PAUSES = "pauses"

# The subdirectory of a link's directory its charter edits are kept in, for
# ``MESSAGES``'s reason.
CHARTERS = "charter"

# The subdirectory of a link's directory its tell facts are kept in, for
# ``MESSAGES``'s reason.
TOLD = "told"

# How long the writer waits between tries of a link's facts that did not land.
RETRY_SECONDS = 2.0

# Everything the writer appends: a link's facts, kept in its log, and its
# conversation's, its pauses', its charter edits' and its tells', kept beside it.
Item = Fact | Message | PauseFact | CharterEdited | TellFact


def root() -> Path:
    """
    The directory every link's log is kept under. Asked of ``settings`` each
    time, so a test's redirection of the configuration directory reaches it. Does
    not create it.
    """
    return settings.config_dir() / "channels"


# -- the seam ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Appended:
    """A fact is in the log, where a read will find it."""


@dataclass(frozen=True, slots=True)
class NotAppended:
    """
    A fact is not in the log where a read will find it, and why.

    ``retry`` says another try may land it: true for a failure of the disk,
    which may pass. False when no try can: a fact no record can hold, a key
    that has no log, or a fact written behind a break, which is on disk where
    no read reaches it and would be there twice if tried again.
    """

    reason: str
    retry: bool = True


@dataclass(frozen=True, slots=True)
class Deferred:
    """
    A fact is not in the log yet, and why: the writer keeps it and tries it
    again, ahead of every later fact for its link (``ChannelWriter``).
    """

    reason: str


class ChannelLog(Protocol):
    """
    Where link facts are kept: an append-only, ordered sequence of typed facts
    per link (``LinkKey``), and beside it the link's conversation, another.
    Every implementation passes ``tests/test_channels.py``'s contract.

    - ``append`` never overwrites a fact, whoever else is appending: one that
      loses a race for a position takes the next, and two writers lose nothing.
      It keeps a fact as appended -- never reordered by its time, never merged
      with an equal one. A message fact goes to the conversation, a pause fact
      to the link's pauses, every other to the log; a creation makes the
      conversation, empty, before it lands. A pause fact for a link with no
      directory is not appended, and no try can land it; a charter edit goes to
      the link's charter directory, and a tell fact to its told directory,
      under the same rule.
    - ``read`` is every fact up to the first that cannot be read, in the order
      appended, and the reason it stopped early; a link with no log is empty.
      It never holds a message fact.
    - ``conversation`` is ``read``'s answer for the conversation, and whether
      the link keeps one (``facts.Conversation``).
    - ``pauses`` is ``read``'s answer for the link's pauses
      (``facts.PauseRead``); a link never paused has none.
    - ``charters`` is ``read``'s answer for the link's charter edits
      (``facts.CharterRead``); a link whose charter was never edited has none.
    - ``told`` is ``read``'s answer for the link's tell facts
      (``facts.TellRead``); a link never closed with mail on it has none.
    - ``state`` is ``judge`` of ``read``: whether the read is the whole of the
      log, and why not. Startup asks ``read`` alone, so a log's links and its
      state come from one read.
    - ``links`` is every link that has a log, sorted, or ``Unlisted`` when
      where they are kept could not be looked at -- never an empty answer for
      that, since "none" lets the operator link a name that is live. Given a
      ``name``, it is that name's links alone, and only where that name's links
      are kept need be looked at.
    """

    def links(self, name: str | None = None) -> tuple[LinkKey, ...] | Unlisted: ...

    def append(self, link: LinkKey, fact: Item) -> Appended | NotAppended: ...

    def read(self, link: LinkKey) -> Read: ...

    def conversation(self, link: LinkKey) -> Conversation: ...

    def pauses(self, link: LinkKey) -> PauseRead: ...

    def charters(self, link: LinkKey) -> CharterRead: ...

    def told(self, link: LinkKey) -> TellRead: ...

    def state(self, link: LinkKey) -> ChannelState: ...


_NOT_A_KEY = "not a link's name and id, so it has no log"


def _withheld_after(position: int, log: codec.Log[boardlog.Record]) -> int:
    """
    How many record files follow the one at ``position`` in ``log``: the
    readable ones, then whatever ``log.damage`` withheld. A break that is a
    missing ordinal (``files.read`` calls it ``"missing"``) is no file; one
    that does not decode is a file of its own as well as its ``unread``.
    """
    after = len(log.records) - position - 1
    if log.damage is not None:
        after += log.damage.unread + (0 if log.damage.reason == "missing" else 1)
    return after


class FileChannels:
    """
    ``ChannelLog`` as one directory per link, at ``root / <name> / <link-id>``,
    laid out as a board log is (``journal.files``). ``base`` None is ``root()``,
    asked when this is built.
    """

    def __init__(self, base: Path | None = None) -> None:
        self.root = root() if base is None else base

    def _directory(self, link: LinkKey) -> Path | None:
        # The plain-name rule is also what keeps each part one directory entry
        # under the root (``records._channel_refusal``).
        if is_channel_name(link.name) and is_channel_name(link.link_id):
            return self.root / link.name / link.link_id
        return None

    def links(self, name: str | None = None) -> tuple[LinkKey, ...] | Unlisted:
        """
        Every link with a directory under a name under the root, sorted; given
        ``name``, every link under that name's directory, and no other is
        listed.

        A missing root is no links. A root, or a name's directory, that is there
        and cannot be listed is ``Unlisted``, whole: a live link may be in it.
        An entry that is not a plain name is not a link, nor is a name that is a
        file; a link-id entry that is not a directory is listed, and reads as
        damage.
        """
        if name is not None:
            if not is_channel_name(name):
                return ()
            under = self._links_under(name)
            return under if isinstance(under, Unlisted) else tuple(sorted(under))
        try:
            names = os.listdir(self.root)
        except FileNotFoundError:
            return ()
        except OSError as exc:
            return Unlisted(f"{self.root}: {type(exc).__name__}: {exc}")
        found: list[LinkKey] = []
        for each in filter(is_channel_name, names):
            under = self._links_under(each)
            if isinstance(under, Unlisted):
                return under
            found.extend(under)
        return tuple(sorted(found))

    def _links_under(self, name: str) -> list[LinkKey] | Unlisted:
        try:
            ids = os.listdir(self.root / name)
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as exc:
            return Unlisted(f"{self.root / name}: {type(exc).__name__}: {exc}")
        return [LinkKey(name, i) for i in ids if is_channel_name(i)]

    def append(self, link: LinkKey, fact: Item) -> Appended | NotAppended:
        directory = self._directory(link)
        if directory is None:
            return NotAppended(_NOT_A_KEY, retry=False)
        record = encode(fact)
        try:
            size = len(codec.encode(record).encode("utf-8"))
        except ValueError as exc:
            return NotAppended(f"{type(exc).__name__}: {exc}", retry=False)
        if size > files.MAX_RECORD_BYTES:
            return NotAppended(
                f"{size} bytes, over the {files.MAX_RECORD_BYTES} a record may be", retry=False
            )
        if isinstance(fact, LinkCreated):
            unmade = _keep_conversation(directory)
            if unmade is not None:
                return NotAppended(f"its conversation's directory could not be made: {unmade}")
        beside = (
            PAUSES
            if isinstance(fact, PauseFact)
            else (
                CHARTERS
                if isinstance(fact, CharterEdited)
                else TOLD if isinstance(fact, TellFact) else None
            )
        )
        if beside is not None:
            refused = _keep_beside(directory, beside)
            if refused is not None:
                return refused
        where = (
            directory / MESSAGES
            if isinstance(fact, Message)
            else directory / beside if beside is not None else directory
        )
        written = files.append(where, record)
        if isinstance(written, files.Unwritten):
            return NotAppended(written.reason)
        if written.gap is not None:
            return NotAppended(
                f"written behind a break at ordinal {written.gap}, where a read stops",
                retry=False,
            )
        return Appended()

    def read(self, link: LinkKey) -> Read:
        directory = self._directory(link)
        if directory is None:
            return Read(broken=_NOT_A_KEY)
        facts, broken, damaged = _read(directory, decode)
        return Read(facts, broken, damaged)

    def conversation(self, link: LinkKey) -> Conversation:
        """
        A conversation that cannot be looked for -- its link's directory not
        listable -- is ``kept``, and broken: it may be there.
        """
        directory = self._directory(link)
        if directory is None:
            return Conversation(kept=False, broken=_NOT_A_KEY)
        where = directory / MESSAGES
        try:
            mode = os.stat(where).st_mode
        except FileNotFoundError:
            return Conversation(kept=False)
        except OSError as exc:
            return Conversation(kept=True, broken=f"{MESSAGES}: {type(exc).__name__}: {exc}")
        if not stat.S_ISDIR(mode):
            return Conversation(kept=True, broken=f"{MESSAGES} is not a directory", damaged=True)
        said, broken, damaged = _read(where, decode_message)
        return Conversation(True, said, broken, damaged)

    def pauses(self, link: LinkKey) -> PauseRead:
        directory = self._directory(link)
        if directory is None:
            return PauseRead(broken=_NOT_A_KEY)
        said, broken, damaged = _read(directory / PAUSES, decode_pause)
        return PauseRead(said, broken, damaged)

    def charters(self, link: LinkKey) -> CharterRead:
        directory = self._directory(link)
        if directory is None:
            return CharterRead(broken=_NOT_A_KEY)
        said, broken, damaged = _read(directory / CHARTERS, decode_charter)
        return CharterRead(said, broken, damaged)

    def told(self, link: LinkKey) -> TellRead:
        directory = self._directory(link)
        if directory is None:
            return TellRead(broken=_NOT_A_KEY)
        said, broken, damaged = _read(directory / TOLD, decode_tell)
        return TellRead(said, broken, damaged)

    def state(self, link: LinkKey) -> ChannelState:
        return judge(link, self.read(link))


# The decoders share ``Unrecognised`` in what they return, which mypy takes for an
# overlap; each call passes one of them, and gets its own facts back.
@overload
def _read(  # type: ignore[overload-overlap]
    directory: Path, decoder: Callable[[boardlog.Record], Fact | Malformed]
) -> tuple[tuple[Fact, ...], str | None, bool]: ...


@overload
def _read(  # type: ignore[overload-overlap]
    directory: Path, decoder: Callable[[boardlog.Record], Said | Malformed]
) -> tuple[tuple[Said, ...], str | None, bool]: ...


@overload
def _read(  # type: ignore[overload-overlap]
    directory: Path, decoder: Callable[[boardlog.Record], Pausing | Malformed]
) -> tuple[tuple[Pausing, ...], str | None, bool]: ...


@overload
def _read(  # type: ignore[overload-overlap]
    directory: Path, decoder: Callable[[boardlog.Record], Chartering | Malformed]
) -> tuple[tuple[Chartering, ...], str | None, bool]: ...


@overload
def _read(
    directory: Path, decoder: Callable[[boardlog.Record], Telling | Malformed]
) -> tuple[tuple[Telling, ...], str | None, bool]: ...


def _read(
    directory: Path, decoder: Callable[[boardlog.Record], Any]
) -> tuple[tuple[Any, ...], str | None, bool]:
    """
    Every fact ``decoder`` reads from the records in ``directory``, up to the
    first that cannot be read; where the read broke, if it did; and whether
    the break is damage (``facts.Read.damaged``).
    """
    log = files.read(directory, boardlog.KINDS)
    if log.damage is not None and not log.records and log.damage.ordinal == 0:
        # ``files.read`` says a directory it cannot list and a first record it
        # cannot read alike; asked again, the listing tells them apart.
        try:
            os.listdir(directory)
        except FileNotFoundError:
            pass
        except OSError as exc:
            return (), f"its directory cannot be listed: {type(exc).__name__}: {exc}", False
    facts: list[Any] = []
    for position, record in enumerate(log.records):
        fact = decoder(record)
        if isinstance(fact, Malformed):
            return (
                tuple(facts),
                _broken(position, fact.reason, _withheld_after(position, log)),
                True,
            )
        facts.append(fact)
    if log.damage is None:
        return tuple(facts), None, False
    damaged = log.damage.reason == "missing" or not _cannot_be_read(
        directory / files.name(log.damage.ordinal)
    )
    return (
        tuple(facts),
        _broken(log.damage.ordinal, log.damage.reason, log.damage.unread),
        damaged,
    )


def _keep_conversation(directory: Path) -> str | None:
    """
    Make the conversation directory of the link at ``directory``, and flush
    the link's directory so the entry outlives the machine as its creation
    record will; None when it is there, or why it is not.

    Made before the creation lands, so a link whose creation reads back has its
    conversation. The flush is what keeps a crash from leaving the creation and
    not the directory, which would read as a link made before this build.
    """
    try:
        (directory / MESSAGES).mkdir(parents=True, exist_ok=True)
        fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def _keep_beside(directory: Path, beside: str) -> NotAppended | None:
    """
    Make the ``beside`` directory (``PAUSES``, ``CHARTERS``, ``TOLD``) of the link at
    ``directory``, which must be there already; None when it is made or was, and
    why not otherwise.

    A link with no directory has no log, and no try lands a pause or an edit on
    it: the writer appends a link's facts in order, so its creation is ahead of
    any fact kept beside it. Any other failure is the disk's, which may pass.
    """
    try:
        (directory / beside).mkdir(exist_ok=True)
    except FileNotFoundError:
        return NotAppended(f"the link has no log, so its {beside} has nowhere to go", retry=False)
    except OSError as exc:
        return NotAppended(f"its {beside} directory could not be made: {type(exc).__name__}: {exc}")
    return None


def _cannot_be_read(path: Path) -> bool:
    """
    Whether the record file at ``path`` cannot be opened or read now -- which a
    later read may get past -- as against read and found not to be a record.

    ``files.read`` says both as one damage, in words. Opened without
    blocking for its reason (``ondisk.read_regular``): a FIFO under a record's
    name is not a regular file, which no later read gets past either.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return True
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        os.read(fd, files.MAX_RECORD_BYTES + 1)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def _broken(ordinal: int, reason: str, withheld: int) -> str:
    """Where a read stopped, and how many records after it it withheld."""
    said = f"record {ordinal} cannot be read: {reason}"
    return f"{said}, and {withheld} after it are withheld" if withheld else said


# -- startup -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Restored:
    """
    One link's log as startup read it: the link it folds to, if any, the log's
    state, and why the link is not given to the store, if it is not.
    """

    link: LinkKey
    channel: Channel | None
    state: ChannelState
    withheld: str | None = None


def restore_all(log: ChannelLog) -> tuple[Restored, ...] | Unlisted:
    """
    Every link's log, read once and folded, or ``Unlisted`` when the links
    could not be listed.

    **A link is withheld from the store** -- read, reported, never live -- when
    its log is short or stopped, when the log holds no link, or when it is one
    of several live links under one name: two windows that each linked the
    name, neither seeing the other's. None of the several is trusted over the
    rest. The name is not lost to them: the operator's next link of it closes
    every one (``ChannelWriter``), and only the new link is live after that.

    A link whose id is also a link's under another name -- a directory copied
    by hand, since every link is minted a fresh id -- is withheld as well: the
    store keeps one channel per id, and would keep one of the two silently.
    """
    listed = log.links()
    if isinstance(listed, Unlisted):
        return listed
    first: list[Restored] = []
    for link in listed:
        read = log.read(link)
        folded = restore(link, read.facts)
        state = assess(folded, read.broken)
        withheld: str | None = None
        match state:
            case Short(reason=reason):
                withheld = f"its log is short: {reason}"
            case Stopped(reason=reason):
                withheld = f"its log was stopped: {reason}"
            case Whole() if folded.channel is None:
                withheld = "its log holds no link"
        first.append(Restored(link, folded.channel, state, withheld))
    names: dict[ChannelId, list[str]] = {}
    for link in listed:
        names.setdefault(link.link_id, []).append(link.name)
    second: list[Restored] = []
    for r in first:
        if r.withheld is None and len(names[r.link.link_id]) > 1:
            others = ", ".join(f"#{n}" for n in names[r.link.link_id] if n != r.link.name)
            r = Restored(r.link, r.channel, r.state, f"its id is also a link's under {others}")
        second.append(r)
    # Counted after the duplicate ids are withheld: a link that is never live
    # does not stand against its name's one live link.
    live = Counter(
        r.link.name for r in second if r.withheld is None and r.channel and r.channel.live
    )
    restored: list[Restored] = []
    for r in second:
        if r.withheld is None and r.channel and r.channel.live and live[r.link.name] > 1:
            r = Restored(
                r.link,
                r.channel,
                r.state,
                f"{live[r.link.name]} links under #{r.link.name} are live at once",
            )
        restored.append(r)
    return tuple(restored)


# -- the appender ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Outcome:
    """
    What became of one fact the writer was submitted.

    **A fact that did not land at once has two**: ``Deferred`` when it was
    kept to be tried again, then ``Appended`` when a later try lands it, or
    ``NotAppended`` when the writer closed first or no try can land it. A
    consumer counting facts counts the last outcome of each.

    ``marker`` is always None from this writer, which writes no stop marker;
    a log's marker is from a build before it. A close the sweep made is never
    an ``Outcome`` while its first try is reported: it is a ``SweptClose``,
    inside the ``Swept`` report of the link that owed it, and only a later
    try of it is an ``Outcome``.
    """

    link: LinkKey
    fact: Item
    result: Appended | NotAppended | Deferred
    marker: Appended | NotAppended | None = None


@dataclass(frozen=True, slots=True)
class SweptClose:
    """
    What became of the close the sweep appended to ``link``, an earlier link
    under the name just linked. ``created_at`` is ``link``'s creation as its
    log read, or None when the read showed none; ``result`` and ``marker`` are
    as an ``Outcome``'s. The fact appended is a ``LinkClosed`` of ``link``,
    the same record an operator's close writes.

    ``left`` is what the closed link's conversation leaves each member that
    nothing will hand over or answer (``facts.left_at_close``), empty for none
    or for a close that did not land; ``unknown`` says the conversation could
    not be read whole, so ``left`` is empty and is not a count. ``told`` is
    what became of the ``LinkLeftUntold`` written for it, None when none was.
    ``channel`` is the link as the close leaves it, closed at the close's
    time, set exactly when ``left`` is or ``unknown``: what the shell hands
    the store so its members are told in this run (``intents.LinkSwept``).
    """

    link: LinkKey
    created_at: float | None
    result: Appended | NotAppended | Deferred
    marker: Appended | NotAppended | None = None
    left: tuple[LeftOn, ...] = ()
    told: Appended | NotAppended | Deferred | None = None
    channel: Channel | None = None
    unknown: bool = False


@dataclass(frozen=True, slots=True)
class Swept:
    """
    What the sweep for ``made``'s creation did (``ChannelWriter._sweep``),
    reported apart from every submitted fact so it is never read as a close
    of ``made`` or as the operator's close.

    ``closes`` is each earlier link it closed or tried to, in the order tried,
    or ``Unlisted`` when the name's links could not be listed and nothing was
    tried. Reported only when one of those is so: a sweep that found nothing
    owed has nothing to say.

    **One report per creation, not per close**: a consumer counting closes
    counts inside ``closes``, never the ``Swept`` reports drained.
    """

    made: LinkKey
    closes: tuple[SweptClose, ...] | Unlisted


# What the writer reports: a submitted fact's ``Outcome``, or a creation's
# ``Swept``, drained before that creation's ``Outcome``.
Report = Outcome | Swept


@dataclass(frozen=True, slots=True)
class Refused:
    """An operator's act the shell did not emit, and why."""

    reason: str


class _Retry:
    """The worker's turn to try every link's held facts again."""


_RETRY: Final = _Retry()


def _given_up(link: LinkKey | None, item: Item | _Retry, reason: str) -> Report | None:
    if isinstance(item, _Retry):
        return None
    assert link is not None
    return Outcome(link, item, NotAppended(reason, retry=False))


@dataclass
class _Held:
    """
    The facts the writer holds for one link, oldest first, and why; and the
    earlier links under its name whose held closes must land before any of
    them is tried.
    """

    since: float
    reason: str
    facts: deque[Item] = field(default_factory=deque)
    after: frozenset[LinkKey] = frozenset()


class ChannelWriter:
    """
    The one appender of link facts and conversations in a process: the one
    window there is (``planning/2026-11-20-a-link-owns-its-conversation.md``,
    scope). ``submit`` from any thread, ``drain`` on the owner's schedule --
    every frame -- and ``close`` once at shutdown.

    **An append never runs on the thread that asked for it.** It costs a
    durable flush and a listing, and a mount that hangs would hold the frame.

    **A fact that does not land is held and tried again; recording a link never
    ends for the run.** The writer keeps it, reports it ``Deferred``, and holds
    every later fact for the link behind it, so the log is never missing a
    fact from its middle -- which would restore as a different history. The
    held facts are tried again when the link's next fact is submitted, and
    every ``RETRY_SECONDS`` while any is held, on the ``drain`` that finds the
    time has come. ``behind`` says, from any thread, how far a link's log is
    behind. Each fact held is reported again when it lands. One no try can
    land (``NotAppended.retry`` false) is reported ``NotAppended`` and the
    link's later facts go on past it: holding them behind a fact that will
    never land would end the link's recording, and the fact is lost either
    way. A fact still held at ``close`` is tried once more within its bound,
    then reported not written.

    **A link's creation first closes every earlier link under its name that
    could ever be live again**, and then appends the creation (``_sweep``). A
    link withheld at startup never reaches the store, so nothing else would
    ever close it, and a log of it that reads whole and live -- at the next
    start, or in a newer build -- would count against the name at every
    start. An earlier link is owed a close (``owes_close``) when its log:

    - reads whole, created the link, and holds no close of it -- withheld as
      one of several live, or live in another window;
    - is short only for what a newer build may place: a record of a kind this
      build does not define, which a newer build reads past, or a link of
      other than ``LINK_MEMBERS`` members, which a newer build may hold live;
    - could not be read now -- no permission, an I/O error -- and its readable
      part holds nothing that already rules the link out, since a later read
      may get past the failure and find the link live.

    Every other earlier link is left as it is, byte for byte: a log whose
    break is damage (a record that does not decode, a link fact of the wrong
    shape, a missing ordinal), since no read gets past it to a close appended
    behind it; one that holds a stop marker, a close of its link, a second
    creation or a fact about another link, since none of those is ever read
    as live again; and one that holds no link. A close appended to none of
    those adds nothing but a record, at every relink of the name.

    A close is never unsafe ("unlink wins"): it can only take a link out of
    view, and whatever history it leaves, it never leaves a link live that
    was not. It is stamped no earlier than its link's creation. A close that
    does not land is held for its link as any fact is, and the sweep reports
    it ``Deferred``.

    **The new link's creation is held until every close its sweep held has
    landed**, and is reported ``Deferred`` meanwhile. Appended at once, it
    would read live at the next start beside the earlier link whose close
    never landed, and the next start withholds every link of a name with two
    live -- both, where holding it costs only the new one, and only until the
    earlier log takes its close. Its own later facts wait behind it as behind
    any held fact. When the earlier close never lands, the earlier link is
    the one that reads live at the next start, as an operator's lost close
    leaves it (below).

    A sweep close lost without a report, to a kill, is made at the next link
    of the name. An
    operator's own close lost that way is not: its link reads live at the
    next start and is in the store, so the name is refused as live, and it is
    the operator's close of it then that lands. A window that still shows a
    link closed by another window's sweep keeps it for its run, and it
    restores closed.

    **What a sweep costs**: one listing of the name's directory, and one read
    of each earlier link under the name not already settled in this process.
    Nothing deletes a log, so the reads grow with the number of links the
    name has ever had; a link this writer has found closed, stopped or
    damaged, or has closed itself, is settled for good -- a log is appended
    to, never rewritten -- and not read again by this writer.

    It needs nothing from the startup read: a link whose log was not whole is
    never in the store, so no fact for it is derived (``outcomes``), and a new
    link has a log of its own.
    """

    def __init__(self, log: ChannelLog) -> None:
        self.log = log
        self._serial: SerialWorker[LinkKey | None, Item | _Retry, Report | None] = SerialWorker(
            "channels", self._settle, _given_up
        )
        # Everything below is held under ``_lock``. ``_held`` is written by the
        # worker, and taken whole by ``close``; ``behind`` reads it from any
        # thread.
        self._lock = threading.Lock()
        self._held: dict[LinkKey, _Held] = {}
        # When the held facts are next tried (``time.monotonic``), whether a
        # try is queued, whether ``close`` has taken the held facts, and the
        # held fact whose append is running, if one is.
        self._retry_at = 0.0
        self._retry_queued = False
        self._closing = False
        self._trying: tuple[LinkKey, Item] | None = None
        # The worker's alone: earlier links no sweep will ever close.
        self._settled: set[LinkKey] = set()

    def behind(self, link: LinkKey) -> Behind | None:
        """
        How far ``link``'s log is behind what was submitted for it, or None
        when nothing is held for it. Performs no IO; callable from any thread.
        """
        with self._lock:
            held = self._held.get(link)
            if held is None:
                return None
            return Behind(len(held.facts), held.since, held.reason)

    def submit(self, link: LinkKey, fact: Item) -> None:
        """
        Queue one fact and return. Performs no IO. After ``close`` the fact is
        not queued, and its outcome says so.
        """
        self._serial.submit(link, fact)

    def drain(self) -> tuple[Report, ...]:
        """
        Everything settled since the last call, oldest first. Never waits.
        Queues a try of the held facts when one is due.
        """
        with self._lock:
            due = (
                bool(self._held)
                and not self._retry_queued
                and not self._closing
                and time.monotonic() >= self._retry_at
            )
            if due:
                self._retry_queued = True
        if due:
            self._serial.submit(None, _RETRY)
        return tuple(r for r in self._serial.drain() if r is not None)

    @property
    def outstanding(self) -> int:
        """How many submitted facts, and tries queued, have no outcome yet."""
        return self._serial.outstanding

    def close(self, timeout: float = serialworker.CLOSE_TIMEOUT) -> tuple[Report, ...]:
        """
        Stop taking facts, try the held ones once more, wait at most
        ``timeout`` seconds for the queued ones, and return everything not yet
        drained.

        A fact still queued when the wait ends is given up and reported as not
        appended, and the worker appends nothing further for it. So is every
        fact still held. The one fact the worker had already begun is reported
        the same way, and it alone may still reach disk afterwards: its reason
        says so.
        """
        # A fact still queued may yet be held, so the try goes behind whatever
        # is queued. A fact is held only while one is queued or after, so with
        # neither there is nothing to try and no thread is started for it.
        with self._lock:
            again = bool(self._held) or self._serial.outstanding > 0
        if again:
            self._serial.submit(None, _RETRY)
        reports = [r for r in self._serial.close(timeout) if r is not None]
        with self._lock:
            self._closing = True
            held, self._held = self._held, {}
            trying = self._trying
        for link, each in held.items():
            for fact in each.facts:
                reason = (
                    serialworker.IN_FLIGHT
                    if trying is not None and trying[0] == link and trying[1] is fact
                    else "held when the writer closed, and not written; it last failed:"
                    f" {each.reason}"
                )
                reports.append(Outcome(link, fact, NotAppended(reason, retry=False)))
        return tuple(reports)

    def _settle(self, link: LinkKey | None, item: Item | _Retry) -> tuple[Report | None, ...]:
        """
        What became of ``item``, after the held facts tried ahead of it and
        the closes a creation owes the earlier links under its name.
        """
        if isinstance(item, _Retry):
            with self._lock:
                self._retry_queued = False
                links = list(self._held)
            reports: list[Report | None] = []
            for each in links:
                reports.extend(self._flush(each))
            return tuple(reports)
        assert link is not None
        flushed = self._flush(link)
        swept = self._sweep(link) if isinstance(item, LinkCreated) else None
        recorded = self._record(link, item, after=_held_closes(swept))
        return (*flushed, *(() if swept is None else (swept,)), recorded)

    def _flush(self, link: LinkKey) -> list[Report]:
        """
        Try ``link``'s held facts in order, until one fails that another try
        may land, and say each that is settled.
        """
        reports: list[Report] = []
        while True:
            with self._lock:
                held = self._held.get(link)
                if held is None or self._closing:
                    return reports
                if any(earlier in self._held for earlier in held.after):
                    return reports
                held.after = frozenset()
                fact = held.facts[0]
                self._trying = (link, fact)
            result = self._append(link, fact)
            with self._lock:
                self._trying = None
                if self._closing:
                    return reports
                if isinstance(result, NotAppended) and result.retry:
                    held.reason = result.reason
                    self._retry_at = time.monotonic() + RETRY_SECONDS
                    return reports
                held.facts.popleft()
                if not held.facts:
                    del self._held[link]
            reports.append(Outcome(link, fact, result))

    def _sweep(self, made: LinkKey) -> Swept | None:
        """
        Close every link under ``made``'s name, other than ``made``, that is
        owed a close (``owes_close``), and say what became of each close; or
        None when none was owed.

        When the name's links cannot be listed nothing is closed, and the
        report says so rather than naming any close.
        """
        listed = self._links(made.name)
        if isinstance(listed, Unlisted):
            return Swept(made, listed)
        swept: list[SweptClose] = []
        for earlier in listed:
            if earlier.name != made.name or earlier == made or earlier in self._settled:
                continue
            read = self._read(earlier)
            owed = owes_close(earlier, read)
            if owed is None:
                continue
            if owed is False:
                self._settled.add(earlier)
                continue
            created = restore(earlier, read.facts).channel
            at = time.time() if created is None else max(time.time(), created.created_at)
            closing = self._record(earlier, LinkClosed(at=at, channel_id=earlier.link_id))
            if isinstance(closing.result, Appended):
                self._settled.add(earlier)
            made_at = None if created is None else created.created_at
            left: tuple[LeftOn, ...] | None = ()
            told: Appended | NotAppended | Deferred | None = None
            shut: Channel | None = None
            if created is not None and not isinstance(closing.result, NotAppended):
                left = self._left(earlier, created)
            if created is not None and left != ():
                untold = LinkLeftUntold(
                    at,
                    earlier.link_id,
                    tuple(sorted(created.members)),
                    swept=True,
                    unknown=left is None,
                )
                told = self._record(earlier, untold).result
                shut = dataclasses.replace(created, closed_at=at)
            swept.append(
                SweptClose(
                    earlier,
                    made_at,
                    closing.result,
                    left=left or (),
                    told=told,
                    channel=shut,
                    unknown=left is None,
                )
            )
        return Swept(made, tuple(swept)) if swept else None

    def _left(self, link: LinkKey, channel: Channel) -> tuple[LeftOn, ...] | None:
        """
        What ``link``'s conversation leaves its members once the sweep closes
        it, or None when it is not known: the conversation could not be read,
        or its read stopped at a break, so mail past the break could not be
        counted. A link that keeps no conversation (``Conversation.kept``
        False: no ``messages`` directory, as a build from before conversations
        made it) leaves nothing.
        """
        try:
            read = self.log.conversation(link)
        except Exception:  # noqa: BLE001 - ``_read``'s reason
            return None
        if not read.kept:
            return ()
        if read.broken is not None:
            return None
        clock = boardlog.Clock(wall=time.time(), monotonic=time.monotonic())
        return left_at_close(channel, conversation(link, read.said, clock).messages)

    def _record(
        self, link: LinkKey, fact: Item, after: frozenset[LinkKey] = frozenset()
    ) -> Outcome:
        """
        Append ``fact``, or hold it for ``link`` behind the facts already held,
        until the held facts of the links ``after`` names have landed, or when
        another try may land it.
        """
        with self._lock:
            ahead = self._held.get(link)
            if ahead is not None:
                ahead.facts.append(fact)
                return Outcome(link, fact, Deferred(_held_behind(len(ahead.facts) - 1, ahead)))
            waiting = sorted(
                (earlier for earlier in after if earlier in self._held),
                key=lambda earlier: earlier.link_id,
            )
            if waiting:
                reason = _held_for(waiting, self._held[waiting[0]])
                self._held[link] = _Held(time.time(), reason, deque((fact,)), frozenset(waiting))
                return Outcome(link, fact, Deferred(reason))
        result = self._append(link, fact)
        if not isinstance(result, NotAppended) or not result.retry:
            return Outcome(link, fact, result)
        with self._lock:
            self._held[link] = _Held(time.time(), result.reason, deque((fact,)))
            self._retry_at = time.monotonic() + RETRY_SECONDS
        return Outcome(link, fact, Deferred(result.reason))

    def _append(self, link: LinkKey, fact: Item) -> Appended | NotAppended:
        try:
            return self.log.append(link, fact)
        # Whatever an append raises is this fact's outcome, and another try may
        # land it: the worker ending on it would drop every later fact without a
        # word.
        except Exception as exc:  # noqa: BLE001
            return NotAppended(f"{type(exc).__name__}: {exc}")

    # The sweep's reads, guarded for ``_append``'s reason. A listing that
    # raises closes nothing and says so; a read that raises shows no close,
    # and the link is closed.

    def _links(self, name: str) -> tuple[LinkKey, ...] | Unlisted:
        try:
            return self.log.links(name)
        except Exception as exc:  # noqa: BLE001
            return Unlisted(f"{type(exc).__name__}: {exc}")

    def _read(self, link: LinkKey) -> Read:
        try:
            return self.log.read(link)
        except Exception as exc:  # noqa: BLE001
            return Read(broken=f"{type(exc).__name__}: {exc}")


def _held_closes(swept: Swept | None) -> frozenset[LinkKey]:
    """The earlier links whose close ``swept`` holds."""
    if swept is None or isinstance(swept.closes, Unlisted):
        return frozenset()
    return frozenset(c.link for c in swept.closes if isinstance(c.result, Deferred))


def _held_for(earlier: list[LinkKey], held: _Held) -> str:
    """Why a creation is held until the closes of ``earlier`` links land."""
    named = ", ".join(link.link_id for link in earlier)
    return (
        f"held until the close of earlier link(s) {named} under #{earlier[0].name} lands,"
        f" so the two are never live at once: {held.reason}"
    )


def _held_behind(earlier: int, held: _Held) -> str:
    """Why a fact is held behind ``earlier`` facts its link holds already."""
    return f"held behind {earlier} earlier fact(s) of its link that did not land: {held.reason}"
