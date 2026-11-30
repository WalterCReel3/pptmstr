"""
A pause's check-in (``checkin``): how a text is read, how an instant is said, and
that a lead's ``pause_link``, the operator's pause form and the parked call's
queue row read the same text as the same instant and say it the same way.
"""

from __future__ import annotations

import datetime
import os
import time
from collections.abc import Iterator

import pytest

from pptmstr import bus
from pptmstr.checkin import (
    CheckInRefusal,
    check_in_instant,
    check_in_read,
    check_in_said,
    check_in_typed,
)
from pptmstr.gate import rows
from pptmstr.ui import pause_form
from tests.test_layers import imports_of, modules

NOW = 1_800_000_000.0
_KOLKATA = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
_AWARE = datetime.datetime(2099, 1, 2, 3, 4, tzinfo=datetime.timezone(datetime.timedelta(hours=5)))


@pytest.fixture
def kolkata() -> Iterator[None]:
    """
    The process's local zone pinned at UTC+05:30, a zone no CI machine runs in.
    TZ is set by hand so ``tzset`` runs after it is restored.
    """
    was = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Kolkata"
    time.tzset()
    try:
        yield
    finally:
        if was is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = was
        time.tzset()


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("", CheckInRefusal.MISSING),
        (" ", CheckInRefusal.MISSING),
        ("soon", CheckInRefusal.NOT_ISO),
        ("2099-13-01", CheckInRefusal.NOT_ISO),
        ("2001-01-01", CheckInRefusal.NOT_AHEAD),
        ("2099-01-02", datetime.datetime(2099, 1, 2, tzinfo=_KOLKATA).timestamp()),
        (" 2099-01-02T03:04 ", datetime.datetime(2099, 1, 2, 3, 4, tzinfo=_KOLKATA).timestamp()),
        ("2099-01-02T03:04+05:00", _AWARE.timestamp()),
    ],
)
def test_a_check_in_with_no_zone_is_read_in_the_process_local_zone(
    kolkata: None, said: str, read: float | CheckInRefusal
) -> None:
    assert check_in_instant(said, NOW) == read


def test_a_check_in_at_now_is_not_ahead_and_one_after_it_is() -> None:
    at = check_in_read("2099-01-02T03:04Z")
    assert isinstance(at, float)
    assert check_in_instant("2099-01-02T03:04Z", at) is CheckInRefusal.NOT_AHEAD
    assert check_in_instant("2099-01-02T03:04Z", at - 1) == at


def test_reading_without_a_clock_gives_a_past_instant_and_refuses_the_rest(
    kolkata: None,
) -> None:
    """``check_in_read`` never says ``NOT_AHEAD``: being ahead needs a clock."""
    past = datetime.datetime(2001, 1, 1, tzinfo=_KOLKATA).timestamp()
    assert check_in_read("2001-01-01") == past
    assert check_in_read("") is CheckInRefusal.MISSING
    assert check_in_read("soon") is CheckInRefusal.NOT_ISO


def test_a_check_in_is_said_in_local_time_with_its_zone_to_the_minute(kolkata: None) -> None:
    at = datetime.datetime(2099, 1, 2, 3, 4, 59, tzinfo=_KOLKATA).timestamp()
    assert check_in_said(at) == "2099-01-02 03:04 IST"
    assert check_in_said(_AWARE.timestamp()) == "2099-01-02 03:34 IST"


def test_a_check_in_typed_back_into_the_form_reads_as_the_same_minute(kolkata: None) -> None:
    at = datetime.datetime(2099, 1, 2, 3, 4, 59, tzinfo=_KOLKATA).timestamp()
    assert check_in_typed(at) == "2099-01-02T03:04"
    assert check_in_read(check_in_typed(at)) == at - 59


@pytest.mark.parametrize("said", ["", "soon", "2001-01-01", "2099-01-02T03:04", "2099-01-02"])
def test_the_form_and_the_tool_read_the_same_check_in_and_word_their_own_refusal(
    kolkata: None, said: str
) -> None:
    """Both callers give the shared reading's instant, and refuse exactly when it does."""
    read = check_in_instant(said, NOW)
    ours = pause_form.check_in_instant(said, NOW)
    theirs = bus._check_in(said, NOW)
    if isinstance(read, CheckInRefusal):
        assert isinstance(ours, str) and isinstance(theirs, str) and ours != theirs
    else:
        assert ours == theirs == read


@pytest.mark.parametrize(
    "said", [" 2099-01-02T03:04 ", "2099-01-02", "2099-01-02T03:04+05:00", "2099-01-02T03:04Z"]
)
def test_the_queue_row_says_the_instant_the_form_reads(kolkata: None, said: str) -> None:
    """The operator approving a parked pause sees the time the form would have set."""
    read = pause_form.check_in_instant(said, NOW)
    assert isinstance(read, float)
    assert rows._check_in_said(said) == f"check-in {check_in_said(read)}"


def test_the_queue_row_shows_a_past_check_in_and_names_what_the_bus_refuses(
    kolkata: None,
) -> None:
    """The row reads no clock: a past check-in is shown, and the handler refuses it."""
    assert isinstance(pause_form.check_in_instant("2001-01-01", NOW), str)
    assert rows._check_in_said("2001-01-01") == "check-in 2001-01-01 00:00 IST"
    assert rows._check_in_said(None) == "no check-in, which the bus refuses"
    assert rows._check_in_said(" ") == "no check-in, which the bus refuses"
    assert "soon" in rows._check_in_said("soon")
    assert rows._check_in_said("soon").endswith(", which the bus refuses")


def test_checkin_imports_nothing_from_pptmstr() -> None:
    """
    ``gate.rows`` imports it, and nothing in the gate imports ``intents``, so it
    stays a leaf. That it reads no clock is ``test_layers``' PURE rule.
    """
    assert not [edge for edge in imports_of("pptmstr.checkin") if edge.target.startswith("pptmstr")]


def test_nothing_in_the_gate_imports_intents() -> None:
    found = [
        f"{module} -> {edge.target} ({edge.kind}, line {edge.line})"
        for module in modules()
        if module.startswith("pptmstr.gate")
        for edge in imports_of(module)
        if edge.target == "pptmstr.intents" or edge.target.startswith("pptmstr.intents.")
    ]
    assert not found, ", ".join(found)
