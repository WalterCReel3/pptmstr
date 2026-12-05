"""
``request_session``'s count and the two cases it leaves counted on purpose
(``launchrequest.at_rest``, ``launchrequest.open_requests``).

The must-not-break is the cap's: a request that may have launched, and a session
that may still answer, are never counted as free.

- A ``FAILED`` root counts. ``model.FINAL_STATES`` leaves it out because the
  driver reports an error result as FAILED with its client still connected, and
  a session that errors and then answers is an ordinary session again; the
  operator's rule (closed, or idle with its result delivered) does not cover it.
- A request in place with no ``outcome.json`` counts for good: it makes nothing
  on disk to find, so nothing proves it started nothing.
"""

from __future__ import annotations

from pptmstr import launchrequest
from pptmstr.intents import StateChanged
from pptmstr.launchrequest import Open, Planned, PlannedInPlace, Recorded
from pptmstr.model import AgentState
from tests.test_launch_requests_cap_idle import _world


def test_a_failed_session_counts_until_it_is_closed_and_counts_again_if_it_answers() -> None:
    store = _world(s=AgentState.FAILED)
    assert launchrequest.at_rest(store.snapshot(), "s") is False

    store.apply(StateChanged(("s", None), AgentState.THINKING), now=3.0)
    assert launchrequest.at_rest(store.snapshot(), "s") is False
    store.apply(StateChanged(("s", None), AgentState.AWAITING_INPUT), now=4.0)
    assert launchrequest.at_rest(store.snapshot(), "s") is True


def test_a_request_in_place_with_no_outcome_counts_whatever_the_disk_shows() -> None:
    held = launchrequest.open_requests(
        (Recorded("r-in", None, PlannedInPlace("/work/x")),),
        lambda _: None,
        parked=0,
        launched_nothing={"r-in"},
    )
    assert held.unsure == ("r-in",)
    assert held.in_place == (("r-in", "/work/x"),)


def test_a_request_for_a_worktree_still_ages_out_when_nothing_of_it_is_there() -> None:
    planned = Planned("/repo", "/repo", "b", "/w/b")
    held = launchrequest.open_requests(
        (Recorded("r-wt", None, planned),), lambda _: None, parked=0, launched_nothing={"r-wt"}
    )
    assert held == Open()


def test_the_refusal_names_the_directory_of_a_request_in_place() -> None:
    said = launchrequest.count_refusal(
        Open(
            unsure=("r-a", "r-b", "r-c"),
            in_place=(("r-a", "/work/x"),),
            worktrees=(("r-b", "/w/b"),),
        )
    )
    assert said is not None
    assert "r-a (in place in /work/x)" in said
    assert "r-b (worktree /w/b)" in said
    assert "r-c" in said and "r-c (" not in said
