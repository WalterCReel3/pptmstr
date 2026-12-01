"""
The one line that says a node's reasoning effort: what its calls reported it ran
at, and what it was asked to run at where that differs.

A leaf, so the panes that say it -- DETAIL and the session details dialog -- read
one definition without importing each other: DETAIL reaches the dialog through
``inbox``, ``review`` and ``health``, so the dialog importing DETAIL would close
a ring.
"""

from __future__ import annotations

from ..model import AgentRecord
from . import widgets


def effort_line(record: AgentRecord) -> str | None:
    """
    The effort a node ran at and what it was asked to run at, or None when
    neither is known: a node launched at the model's own default whose calls
    have not reported a level.

    What it ran at is what its calls last reported (``effort_applied``), which is
    the only place a model's downgrade, a ``maxEffortLevel`` clamp or
    ``CLAUDE_CODE_EFFORT_LEVEL`` becomes visible; what it was asked is
    ``effort``, shown beside it only where the two differ, and alone, with that
    said, until a call reports.
    """
    applied, asked = record.effort_applied, record.effort
    if applied is None:
        return None if asked is None else f"effort asked: {asked} · no call has reported a level"
    line = f"effort: {widgets.one_line(applied)}"
    if asked is not None and asked != applied:
        line += f" · asked: {asked}"
    return line
