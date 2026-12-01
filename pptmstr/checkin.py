"""
A pause's check-in: the one reading of the text that names it, and the one way
it is said back (planning/2026-11-20-a-lead-reads-what-is-pending.md, O3, R6).

A lead's ``pause_link`` (``bus._check_in``), the operator's pause form
(``ui.pause_form``) and the parked call's queue row (``gate.rows``) read a
check-in here, and every surface that shows one says it with ``check_in_said``,
so the same text is the same instant and the same displayed time to all of them.

**The zone rule, stated once: a check-in is in the pptmstr process's local zone**
-- the operator's machine's. A time typed with no zone is read in it, and every
check-in is said back in it, with the zone named.

Pure: no clock, no IO, and nothing imported from pptmstr, so ``gate.rows`` reads
a check-in by the handler's rule without importing ``intents`` or ``bus``.
"""

from __future__ import annotations

import datetime
import enum


class CheckInRefusal(enum.Enum):
    """Why a text is not a check-in; each caller words it for its own reader."""

    MISSING = enum.auto()
    NOT_ISO = enum.auto()
    NOT_AHEAD = enum.auto()


def check_in_read(text: str) -> float | CheckInRefusal:
    """
    ``text`` as the wall-clock instant it names, whether or not it is ahead,
    or why it names none (``MISSING`` or ``NOT_ISO``). It reads no clock, so a
    queue row can show a parked call's check-in before the handler judges it.

    An ISO 8601 date or date and time, surrounding space ignored; a date alone
    is the start of that day, and a time that names no zone is local.
    """
    said = text.strip()
    if not said:
        return CheckInRefusal.MISSING
    try:
        given = datetime.datetime.fromisoformat(said)
    except ValueError:
        return CheckInRefusal.NOT_ISO
    return given.timestamp() if given.tzinfo is not None else given.astimezone().timestamp()


def check_in_instant(text: str, now: float) -> float | CheckInRefusal:
    """
    ``text`` as a check-in a pause can hold: ``check_in_read``'s instant when it
    is after ``now``, and ``NOT_AHEAD`` when it is not.
    """
    read = check_in_read(text)
    if isinstance(read, CheckInRefusal):
        return read
    if read <= now:
        return CheckInRefusal.NOT_AHEAD
    return read


def check_in_said(at: float) -> str:
    """
    A pause's check-in as every surface says it: in local time, the zone named,
    to the minute.
    """
    return datetime.datetime.fromtimestamp(at).astimezone().strftime("%Y-%m-%d %H:%M %Z")


def check_in_typed(at: float) -> str:
    """
    A check-in as the pause form's input holds it, local and to the minute, so
    that ``check_in_read`` of it gives ``at`` back, truncated to the minute.
    """
    return datetime.datetime.fromtimestamp(at).astimezone().strftime("%Y-%m-%dT%H:%M")
