"""
A session request on disk: ``sessions/<requester id>/launch-requests/<request id>/``.

The layout ``commandfile`` uses, beside the requester's commands, and for its
reason: the state of a request is which files exist, and there is no status key
to disagree with them. Each file is written once and nothing is overwritten or
deleted::

    request.json   what was asked, by whom, when, how it was admitted, and
                   where its worktree goes (``launchrequest.request_doc``)
    outcome.json   how it ended: launched, refused or held
                   (``launchrequest.outcome_doc``)
    denied.json    the operator refused it on its row (``launchrequest.denied_doc``);
                   alone in its directory, since a refused call is never released

**``request.json`` is what lets a request launch at most once.** It is created
with an exclusive link (``ondisk.create_once``), so a second release under the
same request id finds the name taken and is refused before anything is started.

Written by pptmstr only. An agent's write into the records is parked on every
rung (``gate.reach.records_written``) and the sandbox denies the directory to a
contained session's ``Bash`` (``gate.sandbox.denied_records``).

Not in the board log: a record kind an older build does not know would make
that log short for it. A directory of its own is invisible to older builds.

**A ``request.json`` with no ``outcome.json`` means the session may have
launched.** ``request.json`` is written before the launch and ``outcome.json`` as
soon as it settles, so a pptmstr that quits between the two leaves a request
whose session the pool may already have taken. No reader may take that state
for a request still pending, or for one that started nothing on that ground
alone: under the synchronous tool a parked request that pptmstr quits under
writes nothing at all, so there is never an unanswered request on disk to resume.

**Until the disk shows it cannot have launched.** ``request.json`` records the
worktree the launch makes (``launchrequest.Planned``: the shell's one plan of
it, ``bus.Team.plan_requested``, which the launch is handed in turn), and the
launch makes its branch and then that worktree before any session exists.
So a request with no outcome whose branch and path are both absent
(``launched_nothing``) started nothing, and once no launch of it is in flight
(``bus._over_count``) it stops counting. That is derived at each count that
needs it and never written down: no late file answers for the request, so
nothing can disagree with an ``outcome.json`` written after it, and a branch or
a directory that appears at the planned place later makes it count again. A
``request.json`` with no plan -- written before plans were recorded -- keeps
counting.

**Read back for the count, and for nothing else** (``recorded``). Every release
reads the requester's directory afresh, so nothing is restored at start: after a
restart the files are the whole account, and nothing holds a copy to disagree
with them. A request that may have launched shows on no surface; it is counted,
and a count refusal names it by its id and, when one was planned, its worktree.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import sessionfile, worktree
from .launchrequest import (
    Outcome,
    Planned,
    PlannedInPlace,
    Recorded,
    Request,
    denied_doc,
    is_request_id,
    outcome_doc,
    outcome_of,
    planned_of,
    request_doc,
)
from .model import NodeId
from .ondisk import create_once, read_regular, sync_directory

REQUESTS_DIR = "launch-requests"
REQUEST_NAME = "request.json"
OUTCOME_NAME = "outcome.json"
DENIED_NAME = "denied.json"

# The most a file here is read to, and the most requests one requester's
# directory is read for: ``commandfile``'s bounds, for its reason.
MAX_JSON_BYTES = 1 << 18
MAX_REQUESTS = 10_000

ALREADY_RECORDED = "already recorded"


@dataclass(frozen=True, slots=True)
class Written:
    """The file is on disk under ``path``, whole, and was not there before."""

    path: Path


@dataclass(frozen=True, slots=True)
class Unwritten:
    """
    Nothing was written, whatever was there is as it was, and why. ``reason`` is
    ``ALREADY_RECORDED`` exactly when the name was taken.
    """

    reason: str


def request_dir(session_id: str, request_id: str, root: Path | None = None) -> Path | None:
    """
    One request's directory, or None when either id cannot name one.
    ``launchrequest.is_request_id`` stands between ``request_id`` and a path.
    """
    base = sessionfile.session_dir(session_id, root)
    if base is None or not is_request_id(request_id):
        return None
    return base / REQUESTS_DIR / request_id


def _data(doc: dict[str, Any]) -> bytes:
    return (json.dumps(doc, ensure_ascii=True, sort_keys=True, indent=1) + "\n").encode("ascii")


def _create(directory: Path, name: str, data: bytes) -> Written | Unwritten:
    try:
        linked = create_once(directory, (name,), data)
    except FileExistsError:
        return Unwritten(ALREADY_RECORDED)
    sync_directory(directory)
    return Written(linked.path)


_WRITE_ERRORS = (OSError, ValueError, TypeError, RuntimeError)


def write_request(request: Request, root: Path | None = None) -> Written | Unwritten:
    """
    Record what was asked. Makes the request's directory, and is the only
    function that does. Never raises.
    """
    session_id = request.requester.node[0]
    try:
        directory = request_dir(session_id, request.id, root)
        if directory is None:
            return Unwritten(f"{session_id!r} / {request.id!r} does not name a request's directory")
        data = _data(request_doc(request))
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            directory.mkdir(mode=0o700)
        if directory.is_symlink() or not directory.is_dir():
            return Unwritten(f"{directory.name} is there and is not a directory")
        result = _create(directory, REQUEST_NAME, data)
        sync_directory(directory.parent)
        return result
    except _WRITE_ERRORS as exc:
        return Unwritten(f"{type(exc).__name__}: {exc}")


def write_outcome(
    request: Request, outcome: Outcome, at: float, root: Path | None = None
) -> Written | Unwritten:
    """
    Record how the request ended. Refused when there is no ``request.json``: an
    outcome is never recorded for a request that was not. Never raises.
    """
    session_id = request.requester.node[0]
    try:
        directory = request_dir(session_id, request.id, root)
        if directory is None:
            return Unwritten(f"{session_id!r} / {request.id!r} does not name a request's directory")
        asked = directory / REQUEST_NAME
        if directory.is_symlink() or asked.is_symlink() or not asked.is_file():
            return Unwritten("no request.json: nothing was recorded that this follows")
        return _create(directory, OUTCOME_NAME, _data(outcome_doc(outcome, at)))
    except _WRITE_ERRORS as exc:
        return Unwritten(f"{type(exc).__name__}: {exc}")


def write_denied(
    session_id: str,
    request_id: str,
    node: NodeId,
    asked_args: dict[str, Any],
    reason: str | None,
    at: float,
    root: Path | None = None,
) -> Written | Unwritten:
    """
    Record that the operator refused a request on its row. Makes the request's
    directory when it is not there. Refused beside a ``request.json``: a request
    that was released was not refused. Never raises.
    """
    try:
        directory = request_dir(session_id, request_id, root)
        if directory is None:
            return Unwritten(f"{session_id!r} / {request_id!r} does not name a request's directory")
        data = _data(denied_doc(request_id, node, asked_args, reason, at))
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            directory.mkdir(mode=0o700)
        if directory.is_symlink() or not directory.is_dir():
            return Unwritten(f"{directory.name} is there and is not a directory")
        if (directory / REQUEST_NAME).exists():
            return Unwritten("a request.json is there: this request was released, not refused")
        result = _create(directory, DENIED_NAME, data)
        sync_directory(directory.parent)
        return result
    except _WRITE_ERRORS as exc:
        return Unwritten(f"{type(exc).__name__}: {exc}")


@dataclass(frozen=True, slots=True)
class Unread:
    """The requester's requests could not be read, and why."""

    reason: str


def recorded(session_id: str, root: Path | None = None) -> tuple[Recorded, ...] | Unread:
    """
    Every request of ``session_id`` that reached its release, with how it ended
    when that was recorded and can be read. **Blocking**; for a worker.

    A directory with no ``request.json`` -- a refusal, or a name this module did
    not make -- is not a released request and is left out. An ``outcome.json``
    that is missing, unreadable, or of a kind this build does not know reads as
    no outcome, which the count takes as "may have launched": every doubt here
    falls on the side of counting. For a request with no outcome, the plan its
    ``request.json`` records is read too, and one that cannot be read is no
    plan, which also counts. A directory that cannot be listed, or holds
    more than ``MAX_REQUESTS`` entries, is ``Unread``, and the caller refuses.
    """
    base = sessionfile.session_dir(session_id, root)
    if base is None:
        return Unread(f"{session_id!r} names no session's directory")
    where = base / REQUESTS_DIR
    try:
        with os.scandir(where) as entries:
            names = []
            for entry in entries:
                names.append(entry.name)
                if len(names) > MAX_REQUESTS:
                    return Unread(f"{where} holds more than {MAX_REQUESTS} entries")
    except FileNotFoundError:
        return ()
    except OSError as exc:
        return Unread(f"{where} could not be listed: {type(exc).__name__}: {exc}")
    found: list[Recorded] = []
    for name in sorted(names):
        directory = where / name
        if not is_request_id(name) or directory.is_symlink() or not directory.is_dir():
            continue
        asked = directory / REQUEST_NAME
        if asked.is_symlink() or not asked.is_file():
            continue
        outcome = _outcome(directory / OUTCOME_NAME)
        planned = _planned(asked) if outcome is None else None
        found.append(Recorded(name, outcome, planned))
    return tuple(found)


def _outcome(path: Path) -> Outcome | None:
    try:
        return outcome_of(json.loads(read_regular(path, MAX_JSON_BYTES)))
    except (OSError, ValueError):
        return None


def _planned(path: Path) -> Planned | PlannedInPlace | None:
    try:
        return planned_of(json.loads(read_regular(path, MAX_JSON_BYTES)))
    except (OSError, ValueError):
        return None


# -- whether anything of a request's worktree is there ----------------------------------


def launched_nothing(planned: Planned) -> bool:
    """
    Whether nothing of ``planned`` is on disk: no branch of its name in
    ``run_in``, nothing at its path, and no worktree registered there -- so a
    launch from it never made the worktree and never started a session.
    **Blocking**; for a worker.

    ``worktree.preflight``'s questions, asked with ``HEAD`` as the base and
    inside ``worktree.untrusted``: true only when it answers ``Cleared``, which is
    the state ``worktree.create`` needs before it makes anything. Every other
    answer -- the branch or the path there, a name git refuses, a checkout git
    cannot read -- is false, so a doubt keeps the request counted.
    """
    placement = worktree.Placement(
        run_in=planned.run_in,
        main_root=planned.main_root,
        branch=planned.branch,
        path=planned.path,
    )
    try:
        with worktree.untrusted():
            answer = worktree.preflight(placement, "HEAD")
    except (OSError, ValueError):
        return False
    return isinstance(answer, worktree.Cleared)
