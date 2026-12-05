"""
The agent texts of the command row, the digest and the write request, drawn as
typeset documents behind the author bar where their pane is typeset, and as
ImGui's text behind the same bar where it is not.

The draws are against a recording imgui, so they show what was handed to
``widgets.author_document`` and which texts reached ``widgets.author``, and
nothing about pixels. Nothing here has been seen drawn.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from pptmstr import command as c
from pptmstr.ui import board_pane, command_view, digest_pane, typeset, widgets
from pptmstr.ui.author_views import AuthorViews
from pptmstr.ui.board_pane import Line, Tone
from pptmstr.ui.command_view import CommandViewState
from tests.conftest import draw_through
from tests.test_command_view import BASH, Calls, Screen, command, ended

# -- a recording of what each renderer was asked to draw -----------------------------


class Drawn:
    """
    What a frame handed to ``widgets.author_document`` (the typeset path) and to
    ``widgets.author`` (the raw one), in order, and the panes asked about.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, on: bool) -> None:
        self.documents: list[tuple[int, Any, tuple[typeset.Part, ...]]] = []
        self.raw: list[str] = []
        self.asked: list[typeset.Pane | None] = []
        monkeypatch.setattr(widgets, "author_document", self._document)

        def author(text: str, colour: object = None) -> None:
            self.raw.append(text)

        monkeypatch.setattr(widgets, "author", author)
        monkeypatch.setattr(board_pane, "author", author)

        def enabled(pane: typeset.Pane | None = None) -> bool:
            self.asked.append(pane)
            return on

        monkeypatch.setattr(typeset, "enabled", enabled)

    def _document(
        self, views: typeset.ViewCache, key: Any, parts: tuple[typeset.Part, ...], **_: Any
    ) -> None:
        self.documents.append((id(views), key, parts))

    def texts(self) -> list[str]:
        """Each document's text, without the marks that say a character is as written."""
        return [
            "".join(part.text for part in parts).replace(MARK, "") for _, _, parts in self.documents
        ]


@pytest.fixture(autouse=True)
def _fresh_views() -> None:
    command_view._VIEWS.clear()


# The seam's own mark on a character it must not read as markdown (``AS_WRITTEN``).
MARK = "\ufdd0"
FINDING = "**Looks right** except the `rm` on line 3:\n\n- it is not guarded"
UNDO = "1. restore `/etc/hosts`\n2. restart the _service_"


def _reviewed(cmd: c.Command, *findings: str) -> c.Command:
    reviews = tuple(
        c.Review(("s-1", f"r-{n}"), "reviewer", finding, 100.0 + n)
        for n, finding in enumerate(findings)
    )
    import dataclasses

    return dataclasses.replace(cmd, reviews=reviews)


def _draw_ended(
    monkeypatch: pytest.MonkeyPatch,
    cmd: c.Command,
    pane: typeset.Pane | None,
    *,
    on: bool = True,
    frame: int = 1,
) -> tuple[Screen, Drawn]:
    screen = Screen(monkeypatch)
    drawn = Drawn(monkeypatch, on=on)
    command_view.imgui.get_frame_count.return_value = frame  # type: ignore[attr-defined]
    command_view.draw_ended(cmd, role="builder", now=162.0, pane=pane)
    return screen, drawn


def _a_finished_command(**fields: object) -> c.Command:
    return ended(c.Exited(0), **fields)


# -- the command row ------------------------------------------------------------------


def test_a_review_the_undo_the_reason_and_the_expectation_are_documents_where_typeset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = _reviewed(_a_finished_command(undo=UNDO, writes=c.NOTHING), FINDING)

    _, drawn = _draw_ended(monkeypatch, cmd, typeset.Pane.DETAIL)

    texts = drawn.texts()
    assert FINDING in texts and UNDO in texts
    assert any("REASON-MARK" in text for text in texts)
    assert any("EXPECTS-MARK" in text for text in texts)
    # What the asker says it writes is a path, not prose: it stays ImGui's text.
    assert drawn.raw == [c.NOTHING.value]
    assert set(drawn.asked) == {typeset.Pane.DETAIL}
    # Every text is under the bar the one function draws, and no key is drawn twice.
    keys = [key for _, key, _ in drawn.documents]
    assert len(keys) == len(set(keys)) == 4


def test_the_same_texts_are_drawn_whole_behind_the_bar_where_the_pane_is_not_typeset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = _reviewed(_a_finished_command(undo=UNDO, writes=c.NOTHING), FINDING)

    _, drawn = _draw_ended(monkeypatch, cmd, typeset.Pane.DETAIL, on=False)

    assert drawn.documents == []
    assert FINDING in drawn.raw and UNDO in drawn.raw
    assert any("REASON-MARK" in text for text in drawn.raw)
    assert any("EXPECTS-MARK" in text for text in drawn.raw)


def test_a_caller_that_names_no_pane_draws_what_it_drew_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = _reviewed(_a_finished_command(), FINDING)

    _, drawn = _draw_ended(monkeypatch, cmd, None)

    assert drawn.documents == [] and drawn.asked == []
    assert FINDING in drawn.raw


def test_the_asker_cannot_make_its_text_the_panes_own_by_what_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hostile = "# not a pane heading\n<script>\n\x00\ud800 [x](javascript:alert(1))"
    cmd = _reviewed(_a_finished_command(), hostile)

    _, drawn = _draw_ended(monkeypatch, cmd, typeset.Pane.INBOX)

    (parts,) = (p for _, key, p in drawn.documents if key[1:] == ("review", 0))  # type: ignore[index]
    # The one builder of an agent document's parts, whose own tests hold what it
    # leaves out (``test_author_typeset``): nothing here builds parts another way.
    assert parts == widgets.author_parts(hostile)
    assert "\x00" not in "".join(part.text for part in parts)


def test_each_pane_has_its_own_views_and_a_text_is_read_into_parts_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = _reviewed(_a_finished_command(), FINDING)

    _, first = _draw_ended(monkeypatch, cmd, typeset.Pane.DETAIL, frame=1)
    _, again = _draw_ended(monkeypatch, cmd, typeset.Pane.DETAIL, frame=2)
    _, other = _draw_ended(monkeypatch, cmd, typeset.Pane.INBOX, frame=2)

    review = [d for d in first.documents if d[1][1:] == ("review", 0)][0]  # type: ignore[index]
    same = [d for d in again.documents if d[1][1:] == ("review", 0)][0]  # type: ignore[index]
    elsewhere = [d for d in other.documents if d[1][1:] == ("review", 0)][0]  # type: ignore[index]
    assert review[0] == same[0] and review[2] is same[2], "one view, the same parts tuple"
    assert elsewhere[0] != review[0], "never shared between panes"


def test_what_a_frame_did_not_draw_is_let_go_of_by_the_next_draw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _reviewed(_a_finished_command(), FINDING)
    other = _a_finished_command(id="cmd-20261013T101501Z-ba9876543210")
    _draw_ended(monkeypatch, first, typeset.Pane.DETAIL, frame=1)
    views = command_view._VIEWS[typeset.Pane.DETAIL]
    assert len(views._parts) == 3

    # Frame 2 draws another command: the first's texts are held one frame more,
    # because a view is let go of by the first draw that finds a frame did not
    # draw it, and frame 2's draw is the one that finds frame 1 did.
    _draw_ended(monkeypatch, other, typeset.Pane.DETAIL, frame=2)
    assert len(views._parts) == 5
    _draw_ended(monkeypatch, other, typeset.Pane.DETAIL, frame=3)

    assert {cast(tuple[str, str], key)[0] for key in views._parts} == {
        f"{other.id}:reason",
        f"{other.id}:expects",
    }


def test_the_body_box_scrolls_sideways_for_what_the_library_cannot_break(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = Screen(monkeypatch)
    Drawn(monkeypatch, on=True)
    command_view.imgui.get_frame_count.return_value = 1  # type: ignore[attr-defined]
    state = CommandViewState()
    cmd = command(undo=UNDO, writes=c.NOTHING)
    state.open(cmd.id, at=0.0)
    command_view.draw_row(
        state,
        cmd,
        role="builder",
        where=BASH,
        actions=Calls().actions,
        now=162.0,
        presses=False,
        pane=typeset.Pane.INBOX,
    )

    opened = command_view.imgui.begin_child.call_args_list  # type: ignore[attr-defined]
    (body,) = [call for call in opened if call.args[0] == "##body"]
    assert len(body.args) == 4, "the window flags are the fourth argument"
    assert screen.children.count("##body") == 1


# -- the digest -----------------------------------------------------------------------


def _draw_rest(
    monkeypatch: pytest.MonkeyPatch, rows: tuple[Line, ...], *, on: bool, frame: int = 1
) -> tuple[Drawn, list[str]]:
    fake = MagicMock()
    fake.get_frame_count.return_value = frame
    said: list[str] = []
    fake.text_colored.side_effect = lambda colour, text, *a: said.append(text)
    draw_through(monkeypatch, fake)
    drawn = Drawn(monkeypatch, on=on)
    monkeypatch.setattr(digest_pane, "_AUTHORED", AuthorViews())
    digest_pane.draw_rest(rows, "rest-s-1")
    return drawn, said


ROWS = (
    Line("changed (2)", Tone.HEADING),
    Line("builder: result", Tone.ITEM),
    Line("**done**\n\n- one\n- two", Tone.AUTHOR),
    Line("tester: unverified", Tone.ALARM),
    Line("it passed, I think", Tone.AUTHOR),
)


def test_the_digests_agent_rows_are_each_a_document_and_the_panes_words_are_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn, said = _draw_rest(monkeypatch, ROWS, on=True)

    assert drawn.texts() == ["**done**\n\n- one\n- two", "it passed, I think"]
    assert [key for _, key, _ in drawn.documents] == [("rest-s-1", 2), ("rest-s-1", 4)]
    assert said == ["changed (2)", "builder: result", "tester: unverified"]
    assert drawn.raw == [] and drawn.asked == [typeset.Pane.DIGEST]


def test_two_agent_rows_in_a_row_are_two_documents_and_never_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = (Line("```\nan unclosed fence", Tone.AUTHOR), Line("- not in the fence", Tone.AUTHOR))

    drawn, _ = _draw_rest(monkeypatch, rows, on=True)

    assert drawn.texts() == ["```\nan unclosed fence", "- not in the fence"]
    assert len({views for views, _, _ in drawn.documents}) == 1


def test_the_digest_draws_its_agent_rows_whole_behind_the_bar_where_it_is_not_typeset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn, said = _draw_rest(monkeypatch, ROWS, on=False)

    assert drawn.documents == []
    assert drawn.raw == ["**done**\n\n- one\n- two", "it passed, I think"]
    assert said == ["changed (2)", "builder: result", "tester: unverified"]


def test_the_digest_is_a_pane_with_its_own_switch_and_a_newer_key_is_tolerated() -> None:
    assert typeset.Pane("digest") is typeset.Pane.DIGEST
    assert typeset.PANE_LABELS[typeset.Pane.DIGEST] == "DIGEST"
    assert typeset.Pane.DIGEST in typeset.ADOPTED
    # A settings file a newer build wrote, read by this one: the key it does not
    # know is left out and the others are kept.
    assert typeset.panes_from([("digest", False), ("a-pane-not-yet-built", True)]) == {
        typeset.Pane.DIGEST: False
    }


def test_the_digests_ended_commands_are_drawn_in_its_own_pane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui.decision_view import DecisionState
    from tests.test_digest_pane import _history_store, _screen

    snap = _history_store().snapshot()
    _screen(monkeypatch)
    handed = command_view.draw_ended  # the screen's recorder
    digest_pane.draw_history(snap, "s1", 70.0, DecisionState(), None)

    handed.assert_called_once()  # type: ignore[attr-defined]
    assert handed.call_args.kwargs["pane"] is typeset.Pane.DIGEST  # type: ignore[attr-defined]


# -- a write request's requester texts ----------------------------------------------


def _requester_frame(
    monkeypatch: pytest.MonkeyPatch, *, on: bool, views: AuthorViews | None = None
) -> tuple[Drawn, list[str]]:
    from pptmstr.ui import inbox
    from tests.test_detail_request import _hands

    snap, parked = _hands()
    said = inbox.write_request_said(snap, parked.approval)
    requesters = [text for who, text in said if who == inbox.REQUESTER]
    assert requesters, "the scenario has a requester text to draw"
    fake = MagicMock()
    fake.get_frame_count.return_value = 1
    draw_through(monkeypatch, fake)
    drawn = Drawn(monkeypatch, on=on)
    inbox.draw_write_request(
        snap, parked.approval, None, AuthorViews() if views is None else views, typeset_on=on
    )
    return drawn, requesters


def test_a_requesters_text_is_a_document_behind_the_bar_where_the_pane_is_typeset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn, requesters = _requester_frame(monkeypatch, on=True)

    assert drawn.texts() == requesters
    assert drawn.raw == []
    assert [key[1] for _, key, _ in drawn.documents] == sorted(
        {key[1] for _, key, _ in drawn.documents}
    ), "one key to a text, in order"


def test_a_requesters_text_is_drawn_whole_behind_the_bar_where_it_is_not_typeset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn, requesters = _requester_frame(monkeypatch, on=False)

    assert drawn.documents == [] and drawn.raw == requesters


def test_the_inbox_row_and_detail_hold_a_set_of_views_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.ui import detail, inbox

    assert inbox._REQUESTERS is not detail._REQUESTERS
    assert inbox._REQUESTERS.views is not detail._REQUESTERS.views


def test_each_surface_asks_for_its_own_pane_when_it_draws_a_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import inspect

    from pptmstr.ui import detail, inbox

    assert "typeset.enabled(typeset.Pane.INBOX)" in inspect.getsource(inbox.write_request)
    assert "typeset.enabled(typeset.Pane.DETAIL)" in inspect.getsource(detail._approval)


# -- the ratchet ----------------------------------------------------------------------

# Every file under ``pptmstr/ui`` that draws an agent's text through
# ``author_views`` or ``widgets.author_document``/``author_parts``, with the number of
# ``widgets.author(`` / ``board_pane.author(`` calls it still makes: those are the
# raw ones, each a text the library should not set. A new raw call fails here, and
# whoever adds it says why it is not a document.
_RAW_AUTHOR_CALLS = {
    # The asker's writes targets (an environment and a path, in the warning colour),
    # and the pane-less path of ``_author``.
    "pptmstr/ui/command_view.py": 2,
}


def test_the_raw_author_draws_left_in_the_command_view_are_the_ones_named() -> None:
    root = Path(__file__).resolve().parent.parent
    for name, expected in _RAW_AUTHOR_CALLS.items():
        source = (root / name).read_text()
        assert len(re.findall(r"\b(?:board_pane|widgets)\.author\(", source)) == expected, name


# The files that hold a set of ``AuthorViews``, each for one pane. A new holder
# fails here, and whoever adds it says which pane's switch it asks and where it
# is read off the source (``test_each_pane_asks_whether_it_is_switched_on_for_itself``).
_HOLDERS = {
    "pptmstr/ui/command_view.py",
    "pptmstr/ui/detail.py",
    "pptmstr/ui/digest_pane.py",
    "pptmstr/ui/inbox.py",
}


def test_the_files_that_hold_views_of_an_agents_text_are_the_ones_named() -> None:
    root = Path(__file__).resolve().parent.parent
    found = {
        str(path.relative_to(root))
        for path in (root / "pptmstr" / "ui").glob("*.py")
        if path.name != "author_views.py" and re.search(r"\bAuthorViews\(", path.read_text())
    }
    assert found == _HOLDERS
