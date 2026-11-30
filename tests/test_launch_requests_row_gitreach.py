"""
The row of a parked ``request_session`` says the session can write its main
repository's git directory, which a linked worktree shares and the sandbox
admits (``planning/2026-10-07-a-session-can-run-in-its-own-worktree.md`` D2).

The must-not-break: the row states every reach the approve grants that the
operator could not otherwise infer from it. The line names the resolution's
``main_root``, not the checkout it is made from, so each case gives the two
different paths; it is drawn by the inbox row and by DETAIL alike.
"""

from __future__ import annotations

import pytest

from pptmstr.gate.policy import Policy
from pptmstr.model import NewWorktree, RequestedWorktree, RequestRung
from pptmstr.ui import detail, inbox, review
from tests.test_detail_request import _drawn, _fake
from tests.test_detail_request import _parked as _parked_row
from tests.test_launch_requests_row import PLAN

MAIN = "/srv/main-repo"
CHECKOUT = "/home/me/.pptmstr/worktrees/main-repo/requester"
REACH = (
    "the session can write the main repository's git directory, sandboxed or not: "
    f"{MAIN}/.git (refs and HEAD, the index, objects, other worktrees' admin directories)"
)


def _resolved(contained: bool) -> RequestedWorktree:
    return RequestedWorktree(
        run_in=CHECKOUT,
        main_root=MAIN,
        branch=PLAN.branch,
        path=PLAN.path,
        base=PLAN.base,
        rung=RequestRung(Policy.STRICT, contained, Policy.STRICT, contained),
    )


@pytest.mark.parametrize("contained", [False, True], ids=["unsandboxed", "sandboxed"])
def test_the_row_says_the_session_writes_the_main_repositorys_git_directory(
    contained: bool,
) -> None:
    said = inbox.request_said(_parked_row(_resolved(contained)).approval)
    assert (inbox.WARN, REACH) in said
    assert not any(CHECKOUT + "/.git" in text for _, text in said)
    main = [text for _, text in said].index(
        f"main repository, as the requester's checkout claims it: {MAIN}"
    )
    assert said[main + 1] == (inbox.WARN, REACH), "beside the main repository it names"


def test_an_unmeasured_park_says_the_reach_too() -> None:
    plan = NewWorktree(
        run_in=CHECKOUT, main_root=MAIN, branch=PLAN.branch, path=PLAN.path, base=PLAN.base
    )
    assert (inbox.WARN, REACH) in inbox.request_said(_parked_row(plan).approval)


def test_the_inbox_row_draws_the_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    inbox.request_resolution(review.ReviewState(), _parked_row(_resolved(True)).approval)
    assert REACH in _drawn(fake)


def test_detail_draws_the_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    detail._approval(review.ReviewState(), detail.DetailState(), _parked_row(_resolved(True)), None)
    assert REACH in _drawn(fake)
