#!/usr/bin/env python3
"""
A coordinated run's metrics report: find the run's sessions, read what they left
through pptmstr's own readers, hand it to ``pptmstr.runmetrics``, and write the
report to the path given (``planning/2026-11-20-what-a-coordinated-run-measures.md``,
met-2).

**The operator runs this, not a session** (R2). It reads ``sessions/`` under the
configuration directory, which a session's sandbox denies. A lead that wants its
run measured asks for the command with ``request_command``, and the report goes
to ``--out`` so the whole of it does not depend on ``read_commands``' tail::

    .venv/bin/python scripts/run_metrics.py <session-id> --out report.txt \\
        [--include ID ...] [--exclude ID ...] [--window START END] \\
        [--prs REPO=FILE ...] [--reading FILE] [--gap-minutes 10] [--tz Zone]

**A run is named by one session id** (R3). Its members are the closure of
``link-created`` members over every link log, starting from that id: a link with
any member in the run brings in all of its members, until nothing new comes in.
``--include`` adds ids to the start and ``--exclude`` keeps an id out, so a link
it is on brings nobody in through it. Given ``--window``, a link counts only when
it was open at some point inside it. Without one, the window is what
``runmetrics`` derives from the members' ``created_at`` (R3): from the earliest
of them to the latest record inside the members' lifetimes. A record timed before
its own session's ``created_at`` is left out of the window and counted, as the
window's ``outside``; a member whose ``session.json`` states no ``created_at``
is measured against the run's start, and with none stated for any member the
window falls back to the earliest and latest record, its source saying so. Each
member's ``created_at`` is printed beside the window.

**What lives outside pptmstr comes in as a file** (R7): ``--prs REPO=FILE`` is the
output of ``gh pr list --state all --json
number,url,createdAt,mergedAt,headRefName,author`` for one repository, and
``--reading FILE`` is a reading table (``READING_KEYS``). Nothing is fetched.
M11-M16 (``planning/2026-11-30-decisions-reach-the-operator.md``, B.2) come from
the same records: a refused ``raise_decision`` is counted from the transcripts'
tool results, which is the only place it is written.
A metric whose input is absent says "no input", never zero.

**Every record that cannot be placed is counted** (R8), and printed in its own
section whether or not there is any: a record file of a board log, a link log or
a link's ``messages/`` that no decoded record came of (a break, and every record
withheld behind it), a record of a kind this build does not define, a command
directory ``commandfile`` could not read and an entry under ``commands/`` that is
not one, a ``session.json`` that cannot be read, a transcript line that is not
JSON or not an entry of the shape ``runmetrics`` expects, and a PR row without
its fields. A directory that could not be listed is a gap of unknown size and is
printed as one rather than as a count.

**It writes one file and nothing else**, and refuses an ``--out`` under the
configuration directory or the CLI's (``~/.claude``, or ``CLAUDE_CONFIG_DIR``).
Every reader it calls only reads. The report has no clock in it, so two runs over
the same records write the same bytes.
"""

from __future__ import annotations

import argparse
import dataclasses
import enum
import json
import os
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pptmstr import boardlog, commandfile, runmetrics, sessionfile, settings  # noqa: E402
from pptmstr.channels import facts  # noqa: E402
from pptmstr.channels.log import FileChannels, Unlisted  # noqa: E402
from pptmstr.journal import codec, files  # noqa: E402

# The reading table's keys, each a column of ``runmetrics.Reading``. A key left
# out is a column not read; a key not here is refused, since a misspelt column
# would otherwise read as "not read" with nothing to say so.
READING_KEYS = (
    "command_writes",
    "relays",
    "corrections",
    "reversals",
    "acks",
    "reasks",
    "not_standalone",
)

# Field names whose float is a wall-clock time, printed as ISO 8601 in the
# report's zone so a reader can line them up with the transcripts.
_TIME_FIELDS = frozenset(
    {
        "at",
        "start",
        "end",
        "asked_at",
        "compacted_at",
        "resumed_at",
        "created_at",
        "raised_at",
        "closed_at",
        "named_at",
        "peak_at",
    }
)


# -- what was read, and what could not be placed -----------------------------------


@dataclass(frozen=True, slots=True)
class Unplaced:
    """
    Records that were on disk and became nothing a metric could take: ``count``
    of them at ``where``, and why. ``count`` None is a directory that could not
    be listed, so how many it holds is not known.
    """

    where: str
    count: int | None
    why: str


@dataclass(frozen=True, slots=True)
class Gathered:
    """Everything one invocation read: the core's input and the script's own account."""

    records: runmetrics.RunRecords
    # (what, where) for each input, in the order read: the report's "given" section.
    given: tuple[tuple[str, str], ...]
    unplaced: tuple[Unplaced, ...]
    # Session id -> its ``created_at``, or None when its file holds none.
    created: tuple[tuple[str, float | None], ...]


# -- the run's members (R3) ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LinkSpan:
    """One link as its log states it: who it joined and when it was open."""

    key: facts.LinkKey
    members: tuple[str, ...]
    created_at: float
    closed_at: float | None


def spans(read: facts.Read, key: facts.LinkKey) -> LinkSpan | None:
    """The link a log's facts make, or None for a log with no ``link-created``."""
    created = next((f for f in read.facts if isinstance(f, facts.LinkCreated)), None)
    if created is None:
        return None
    closed = next((f.at for f in read.facts if isinstance(f, facts.LinkClosed)), None)
    return LinkSpan(key, tuple(created.members), created.at, closed)


def members(
    start: Sequence[str],
    links: Iterable[LinkSpan],
    *,
    exclude: Iterable[str] = (),
    window: tuple[float, float] | None = None,
) -> tuple[tuple[str, ...], tuple[LinkSpan, ...]]:
    """
    The run's sessions and links: the closure of link members from ``start``.

    A link joins the run when one of its members is in it and, given a window,
    it was open at some point inside the window. An excluded id never joins, so
    it brings no one in. Both are returned sorted, so the report does not depend
    on the order the logs were listed in.
    """
    out = set(exclude)
    found = {s for s in start if s not in out}
    candidates = [
        link
        for link in links
        if window is None
        or (
            link.created_at <= window[1] and (link.closed_at is None or link.closed_at >= window[0])
        )
    ]
    taken: dict[facts.LinkKey, LinkSpan] = {}
    grew = True
    while grew:
        grew = False
        for link in candidates:
            if link.key in taken or not found & set(link.members):
                continue
            taken[link.key] = link
            new = {m for m in link.members if m not in out} - found
            if new:
                found |= new
                grew = True
    return tuple(sorted(found)), tuple(sorted(taken.values(), key=lambda s: s.key))


# -- reading through pptmstr's readers (R8) --------------------------------------------


def _record_files(directory: Path) -> int | None:
    """
    How many record files ``directory`` holds, by the journal's own rule, or
    None when it cannot be listed.
    """
    try:
        return len(files.ordinals(os.listdir(directory)))
    except FileNotFoundError:
        return 0
    except OSError:
        return None


def _short(where: str, directory: Path, read: int, broken: str | None) -> Unplaced | None:
    """
    The record files under ``directory`` that no decoded record came of: the
    break, if any, and every record behind it.
    """
    on_disk = _record_files(directory)
    if on_disk is None:
        return Unplaced(where, None, broken or "its directory could not be listed")
    if on_disk > read:
        return Unplaced(where, on_disk - read, broken or "record files not read")
    if broken is not None:
        return Unplaced(where, 0, broken)
    return None


def read_links(
    channels: FileChannels,
) -> tuple[list[tuple[LinkSpan, facts.LinkKey]], list[Unplaced], list[facts.LinkKey]]:
    """
    Every link log under ``channels``: the spans that could be read, what could
    not be placed, and every key listed (a log with no link is still a log).
    """
    unplaced: list[Unplaced] = []
    listed = channels.links()
    if isinstance(listed, Unlisted):
        return [], [Unplaced(f"links under {channels.root}", None, listed.reason)], []
    out: list[tuple[LinkSpan, facts.LinkKey]] = []
    for key in listed:
        read = channels.read(key)
        where = f"link log {key.name}/{key.link_id}"
        unknown = sum(1 for f in read.facts if isinstance(f, codec.Unrecognised))
        if unknown:
            unplaced.append(Unplaced(where, unknown, "a kind this build does not define"))
        short = _short(where, channels.root / key.name / key.link_id, len(read.facts), read.broken)
        if short is not None:
            unplaced.append(short)
        span = spans(read, key)
        if span is None:
            unplaced.append(
                Unplaced(where, len(read.facts) - unknown, "its log holds no link-created")
            )
        else:
            out.append((span, key))
    return out, unplaced, list(listed)


def read_conversation(
    channels: FileChannels, key: facts.LinkKey
) -> tuple[runmetrics.LinkConversation | None, list[Unplaced], str]:
    """
    One link's ``messages/``. A link made before conversations were kept has
    none, which is not damage: its mail is in its members' board logs.
    """
    conv = channels.conversation(key)
    where = f"link messages {key.name}/{key.link_id}"
    if not conv.kept:
        return None, [], "not kept (made before link-2; its mail is in board logs)"
    unplaced: list[Unplaced] = []
    short = _short(
        where,
        channels.root / key.name / key.link_id / "messages",
        len(conv.said),
        conv.broken,
    )
    if short is not None:
        unplaced.append(short)
    # Unrecognised messages are counted by runmetrics (``Metrics.unplaced``).
    return (
        runmetrics.LinkConversation(key.link_id, conv.said),
        unplaced,
        f"{len(conv.said)} records",
    )


def read_board(session_id: str, root: Path) -> tuple[runmetrics.Board | None, list[Unplaced], str]:
    directory = sessionfile.board_dir(session_id, root)
    where = f"board log {session_id}"
    if directory is None:
        return None, [Unplaced(where, None, "not a session id")], "not a session id"
    if not directory.exists():
        return None, [], "none"
    log = files.read(directory, boardlog.KINDS)
    reason = None
    if log.damage is not None:
        d = log.damage
        reason = f"record {d.ordinal}: {d.reason}; {d.unread} after it withheld"
    short = _short(where, directory, len(log.records), reason)
    # Unrecognised board records are counted by runmetrics (``Metrics.unplaced``).
    return (
        runmetrics.Board(session_id, log.records),
        [short] if short else [],
        f"{len(log.records)} records",
    )


def read_commands(
    session_id: str, root: Path
) -> tuple[runmetrics.SessionCommands | None, list[Unplaced], str]:
    where = f"commands {session_id}"
    base = commandfile.commands_dir(session_id, root)
    if base is None:
        return None, [Unplaced(where, None, "not a session id")], "not a session id"
    if not base.exists():
        return None, [], "none"
    restored = commandfile.restore(session_id, root)
    unplaced: list[Unplaced] = []
    if restored.problem is not None:
        unplaced.append(Unplaced(where, None, restored.problem))
    taken = {c.id for c in restored.commands} | {i for i, _ in restored.unreadable}
    try:
        others = sorted(n for n in os.listdir(base) if n not in taken)
    except OSError:
        others = []
    if others:
        unplaced.append(Unplaced(where, len(others), "entries not read as a command"))
    for command_id, why in restored.unreadable:
        # Counted by runmetrics as a number; the reasons are only here.
        unplaced.append(Unplaced(f"{where}/{command_id}", 0, f"unreadable: {why}"))
    return (
        runmetrics.SessionCommands(session_id, restored.commands, len(restored.unreadable)),
        unplaced,
        f"{len(restored.commands)} commands",
    )


def read_session(session_id: str, root: Path) -> tuple[float | None, list[Unplaced], str]:
    found = sessionfile.read(session_id, root)
    if isinstance(found, sessionfile.Absent):
        return None, [], "no session.json"
    if isinstance(found, sessionfile.Unreadable):
        return None, [Unplaced(f"session.json {session_id}", 1, found.reason)], "unreadable"
    return found.created_at, [], f"cwd {found.cwd or '(none)'}"


def read_transcript(
    session_id: str, paths: Sequence[Path], agent: str | None
) -> tuple[runmetrics.Transcript, list[Unplaced]]:
    """
    One transcript from every file that holds it, oldest line first. A line that
    is not JSON, not an object, or a measured kind of the wrong shape is
    ``malformed``, which runmetrics counts; the reasons are kept here.
    """
    entries: list[runmetrics.Entry] = []
    malformed = 0
    why: dict[str, int] = {}
    unplaced: list[Unplaced] = []
    for path in paths:
        try:
            handle = path.open("rb")
        except OSError as exc:
            unplaced.append(Unplaced(f"CLI transcript {path}", None, f"{type(exc).__name__}"))
            continue
        with handle:
            for raw in handle:
                if not raw.strip():
                    continue
                try:
                    obj = json.loads(raw)
                except (ValueError, RecursionError):
                    obj = None
                decoded = (
                    runmetrics.decode_entry(obj)
                    if isinstance(obj, dict)
                    else runmetrics.Malformed("a line that is not a JSON object")
                )
                if isinstance(decoded, runmetrics.Malformed):
                    malformed += 1
                    why[decoded.reason] = why.get(decoded.reason, 0) + 1
                else:
                    entries.extend(decoded)
    who = session_id if agent is None else f"{session_id}/{agent}"
    for reason, n in sorted(why.items()):
        unplaced.append(Unplaced(f"CLI transcript {who}", 0, f"{n} of the malformed: {reason}"))
    ordered = tuple(sorted(entries, key=lambda e: (e.at, e.uuid)))
    return runmetrics.Transcript(session_id, ordered, agent, malformed), unplaced


def transcript_files(claude_dir: Path, session_id: str) -> tuple[list[Path], dict[str, list[Path]]]:
    """
    A session's transcripts under the CLI's ``projects/``: the lead's
    ``<slug>/<id>.jsonl`` under any slug, and each sub-agent's
    ``<slug>/<id>/subagents/agent-<name>.jsonl``.
    """
    projects = claude_dir / "projects"
    lead = sorted(projects.glob(f"*/{session_id}.jsonl"))
    agents: dict[str, list[Path]] = {}
    for path in sorted(projects.glob(f"*/{session_id}/subagents/agent-*.jsonl")):
        agents.setdefault(path.stem.removeprefix("agent-"), []).append(path)
    return lead, agents


def read_prs(given: Sequence[str]) -> tuple[runmetrics.PrExport | None, list[Unplaced]]:
    """``REPO=FILE`` pairs, each a ``gh pr list --json`` array. Raises on a file that is not one."""
    if not given:
        return None, []
    prs: list[runmetrics.PullRequest] = []
    unplaced: list[Unplaced] = []
    names: list[str] = []
    for pair in given:
        repo, sep, name = pair.partition("=")
        if not sep or not repo or not name:
            raise SystemExit(f"--prs takes REPO=FILE, not {pair!r}")
        rows = json.loads(Path(name).read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise SystemExit(f"{name}: not a JSON array, so not a gh pr list export")
        bad = 0
        for row in rows:
            pr = (
                runmetrics.decode_pull_request(repo, row)
                if isinstance(row, dict)
                else runmetrics.Malformed("not an object")
            )
            if isinstance(pr, runmetrics.Malformed):
                bad += 1
            else:
                prs.append(pr)
        if bad:
            unplaced.append(Unplaced(f"PR export {name}", bad, "rows without number and createdAt"))
        names.append(f"{repo}={name}")
    return runmetrics.PrExport(tuple(prs), ", ".join(names)), unplaced


def _pairs(value: object, key: str) -> frozenset[tuple[str, str]]:
    if not isinstance(value, list) or not all(
        isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p) for p in value
    ):
        raise SystemExit(f"reading table: {key} is a list of [id, id] pairs")
    return frozenset((p[0], p[1]) for p in value)


def _ids(value: object, key: str) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise SystemExit(f"reading table: {key} is a list of ids")
    return frozenset(value)


def read_reading(name: str | None) -> runmetrics.Reading | None:
    """
    A reading table: a JSON object whose keys are among ``READING_KEYS``.
    ``command_writes`` maps a command id to true (wrote) or false; the pair
    columns are lists of ``[earlier, later]``; the rest are lists of ids.
    """
    if name is None:
        return None
    obj = json.loads(Path(name).read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise SystemExit(f"{name}: a reading table is a JSON object")
    unknown = sorted(set(obj) - set(READING_KEYS))
    if unknown:
        raise SystemExit(f"{name}: not a column of the reading table: {', '.join(unknown)}")
    writes = obj.get("command_writes")
    if writes is not None and not (
        isinstance(writes, dict) and all(isinstance(v, bool) for v in writes.values())
    ):
        raise SystemExit(f"{name}: command_writes maps a command id to true or false")
    return runmetrics.Reading(
        source=name,
        command_writes=writes,
        relays=_ids(obj["relays"], "relays") if "relays" in obj else None,
        corrections=_pairs(obj["corrections"], "corrections") if "corrections" in obj else None,
        reversals=_pairs(obj["reversals"], "reversals") if "reversals" in obj else None,
        acks=_ids(obj["acks"], "acks") if "acks" in obj else None,
        reasks=_pairs(obj["reasks"], "reasks") if "reasks" in obj else None,
        not_standalone=(
            _ids(obj["not_standalone"], "not_standalone") if "not_standalone" in obj else None
        ),
    )


def gather(
    start: str,
    *,
    config_dir: Path,
    claude_dir: Path,
    include: Sequence[str] = (),
    exclude: Sequence[str] = (),
    window: tuple[float, float] | None = None,
    prs: Sequence[str] = (),
    reading: str | None = None,
) -> Gathered:
    """Read one run's records, from the run's members to the files the operator supplied."""
    given: list[tuple[str, str]] = []
    unplaced: list[Unplaced] = []
    channels = FileChannels(config_dir / "channels")
    sessions_root = config_dir / "sessions"

    spans_read, link_unplaced, _ = read_links(channels)
    unplaced.extend(link_unplaced)
    sessions, links = members(
        [start, *include], [s for s, _ in spans_read], exclude=exclude, window=window
    )
    given.append(("sessions", ", ".join(sessions)))

    conversations: list[runmetrics.LinkConversation] = []
    for link in links:
        conv, lost, said = read_conversation(channels, link.key)
        unplaced.extend(lost)
        given.append((f"link {link.key.name}/{link.key.link_id}", said))
        if conv is not None:
            conversations.append(conv)

    boards: list[runmetrics.Board] = []
    commands: list[runmetrics.SessionCommands] = []
    transcripts: list[runmetrics.Transcript] = []
    created: list[tuple[str, float | None]] = []
    for sid in sessions:
        at, lost, said = read_session(sid, sessions_root)
        unplaced.extend(lost)
        created.append((sid, at))
        given.append((f"session {sid}", said))

        board, lost, said = read_board(sid, sessions_root)
        unplaced.extend(lost)
        given.append((f"board log {sid}", said))
        if board is not None:
            boards.append(board)

        cmds, lost, said = read_commands(sid, sessions_root)
        unplaced.extend(lost)
        given.append((f"commands {sid}", said))
        if cmds is not None:
            commands.append(cmds)

        lead, agents = transcript_files(claude_dir, sid)
        if lead:
            t, lost = read_transcript(sid, lead, None)
            transcripts.append(t)
            unplaced.extend(lost)
            given.append((f"CLI transcript {sid}", ", ".join(str(p) for p in lead)))
        else:
            given.append((f"CLI transcript {sid}", "none found"))
        for agent, paths in sorted(agents.items()):
            t, lost = read_transcript(sid, paths, agent)
            transcripts.append(t)
            unplaced.extend(lost)
        if agents:
            given.append((f"sub-agent transcripts {sid}", str(len(agents))))

    pr_export, lost = read_prs(prs)
    unplaced.extend(lost)
    given.append(("PR export", pr_export.source if pr_export else "none"))
    table = read_reading(reading)
    given.append(("reading table", table.source if table else "none"))

    records = runmetrics.RunRecords(
        sessions=sessions,
        boards=tuple(boards),
        links=tuple(conversations),
        commands=tuple(commands),
        transcripts=tuple(transcripts),
        prs=pr_export,
        reading=table,
        window=window,
        created={sid: at for sid, at in created if at is not None},
    )
    return Gathered(records, tuple(given), tuple(unplaced), tuple(created))


# -- the report ------------------------------------------------------------------------


def _when(at: float, tz: tzinfo) -> str:
    return datetime.fromtimestamp(at, tz).isoformat(timespec="seconds")


def _scalar(name: str, value: object, tz: tzinfo) -> str:
    if isinstance(value, enum.Enum):
        return str(value.value)
    if isinstance(value, float) and name in _TIME_FIELDS:
        return _when(value, tz)
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, runmetrics.Ratio):
        shown = "undefined" if value.value is None else f"{value.value:.2f}"
        return f"{value.numerator}/{value.denominator} = {shown}"
    if isinstance(value, runmetrics.Rate):
        shown = "undefined" if value.per_hour is None else f"{value.per_hour:.2f}/h"
        return f"{value.count} in {value.hours:.2f} h = {shown}"
    return repr(value) if isinstance(value, str) else str(value)


def _is_row(value: object) -> bool:
    return dataclasses.is_dataclass(value) and not isinstance(value, type)


def _lines(name: str, value: object, depth: int, tz: tzinfo) -> list[str]:
    """
    One field of the result, however deep. A figure prints with its source or
    with why it has none, so no number reaches the page bare (R10).
    """
    pad = "  " * depth
    if isinstance(value, runmetrics.NoInput):
        return [f"{pad}{name}: no input -- {value.what}"]
    if isinstance(value, runmetrics.NoRecord):
        return [f"{pad}{name}: no record -- {value.what}"]
    if isinstance(value, runmetrics.Measured):
        mark = " (read)" if value.read else ""
        inner = value.value
        if isinstance(inner, tuple) and (not inner or not isinstance(inner[0], str)):
            head = f"{pad}{name}{mark}: {len(inner)}  [{value.source}]"
            return [head, *_rows(inner, depth + 1, tz)]
        return [f"{pad}{name}{mark}: {_scalar(name, inner, tz)}  [{value.source}]"]
    if isinstance(value, runmetrics.Ratio | runmetrics.Rate):
        return [f"{pad}{name}: {_scalar(name, value, tz)}"]
    if _is_row(value):
        out = [f"{pad}{name}:"]
        for f in dataclasses.fields(value):  # type: ignore[arg-type]
            out.extend(_lines(f.name, getattr(value, f.name), depth + 1, tz))
        return out
    if isinstance(value, tuple) and value and not isinstance(value[0], str):
        return [f"{pad}{name}: {len(value)}", *_rows(value, depth + 1, tz)]
    if isinstance(value, tuple):
        return [f"{pad}{name}: {', '.join(value) if value else '(none)'}"]
    return [f"{pad}{name}: {_scalar(name, value, tz)}"]


def _rows(rows: Iterable[object], depth: int, tz: tzinfo) -> list[str]:
    pad = "  " * depth
    out: list[str] = []
    for row in rows:
        if _is_row(row):
            parts = (
                f"{f.name}={_scalar(f.name, getattr(row, f.name), tz)}"
                for f in dataclasses.fields(row)  # type: ignore[arg-type]
            )
            out.append(f"{pad}- " + " ".join(parts))
        elif isinstance(row, tuple):
            out.append(f"{pad}- " + " ".join(_scalar("", x, tz) for x in row))
        else:
            out.append(f"{pad}- {_scalar('', row, tz)}")
    return out


def report(
    gathered: Gathered,
    metrics: runmetrics.Metrics,
    *,
    gap_s: float,
    tz: tzinfo,
    command: str,
) -> str:
    """The whole report as text. Deterministic: nothing in it is read from a clock."""
    out = [
        "# Run metrics",
        "",
        f"command: {command}",
        "planning/2026-11-20-what-a-coordinated-run-measures.md (M1-M10) and "
        "planning/2026-11-30-decisions-reach-the-operator.md, B.2 (M11-M16); "
        "every figure names its record",
        f"G (presence gap): {gap_s / 60:.2f} minutes",
        f"zone: {tz}",
        "",
        "## Given",
    ]
    out.extend(f"- {what}: {where}" for what, where in gathered.given)
    out.extend(
        f"- created_at {sid}: {'(none)' if at is None else _when(at, tz)}"
        for sid, at in gathered.created
    )
    out.append("")
    out.append("## Unplaced records (R8)")
    total = 0
    unknown = False
    for u in gathered.unplaced:
        if u.count is None:
            unknown = True
            out.append(f"- {u.where}: could not be listed, count unknown -- {u.why}")
        elif u.count == 0:
            # A reason for records the core counts below, or a break with none behind it.
            out.append(f"- {u.where}: {u.why}")
        else:
            total += u.count
            out.append(f"- {u.where}: {u.count} -- {u.why}")
    for where, n in metrics.unplaced:
        total += n
        out.append(f"- {where}: {n}")
    suffix = ", and directories that could not be listed (above)" if unknown else ""
    out.append(f"records not placed: {total}{suffix}")
    out.append("")
    out.append("## Window")
    out.extend(_lines("window", metrics.window, 0, tz)[1:])
    for f in dataclasses.fields(metrics):
        if f.name in ("window", "unplaced"):
            continue
        out.append("")
        out.append(f"## {f.name.upper()}")
        sub = getattr(metrics, f.name)
        for g in dataclasses.fields(sub):
            out.extend(_lines(g.name, getattr(sub, g.name), 0, tz))
    return "\n".join(out) + "\n"


# -- the command line --------------------------------------------------------------------


def claude_config_dir() -> Path:
    raw = os.environ.get("CLAUDE_CONFIG_DIR", "")
    return Path(raw) if raw else Path.home() / ".claude"


def refused_out(out: Path, *, config_dir: Path, claude_dir: Path) -> str | None:
    """Why ``out`` may not be written, or None: never under either configuration directory."""
    target = out.resolve()
    for guarded in {config_dir, claude_dir, Path.home() / ".claude"}:
        if target.is_relative_to(guarded.resolve()):
            return f"{out} is under {guarded}, which this script never writes"
    return None


def _seconds(text: str) -> float:
    return runmetrics.iso_seconds(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1] if __doc__ else None)
    parser.add_argument("session", help="one session id of the run (R3)")
    parser.add_argument("--out", required=True, type=Path, help="where the report is written")
    parser.add_argument("--include", nargs="*", default=[], help="session ids to add")
    parser.add_argument("--exclude", nargs="*", default=[], help="session ids to keep out")
    parser.add_argument("--window", nargs=2, metavar=("START", "END"), help="ISO 8601 times")
    parser.add_argument("--prs", nargs="*", default=[], metavar="REPO=FILE")
    parser.add_argument("--reading", help="a reading table (JSON)")
    parser.add_argument("--gap-minutes", type=float, default=10.0, help="G (O5); default 10")
    parser.add_argument("--tz", default="UTC", help="the zone calendar days are taken in")
    parser.add_argument("--config-dir", type=Path, help="default: pptmstr's configuration")
    parser.add_argument("--claude-dir", type=Path, help="default: CLAUDE_CONFIG_DIR or ~/.claude")
    args = parser.parse_args(argv)

    config_dir = args.config_dir or settings.config_dir()
    claude_dir = args.claude_dir or claude_config_dir()
    why = refused_out(args.out, config_dir=config_dir, claude_dir=claude_dir)
    if why is not None:
        print(why, file=sys.stderr)
        return 2
    window = None
    if args.window:
        window = (_seconds(args.window[0]), _seconds(args.window[1]))
    tz: tzinfo = UTC if args.tz == "UTC" else ZoneInfo(args.tz)
    gap_s = args.gap_minutes * 60

    gathered = gather(
        args.session,
        config_dir=config_dir,
        claude_dir=claude_dir,
        include=args.include,
        exclude=args.exclude,
        window=window,
        prs=args.prs,
        reading=args.reading,
    )
    metrics = runmetrics.measure(gathered.records, gap_s=gap_s, tz=tz)
    shown = " ".join(["scripts/run_metrics.py", *(argv if argv is not None else sys.argv[1:])])
    args.out.write_text(
        report(gathered, metrics, gap_s=gap_s, tz=tz, command=shown), encoding="utf-8"
    )
    print(f"wrote {args.out}: {len(gathered.records.sessions)} sessions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
