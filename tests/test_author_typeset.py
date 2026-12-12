"""
An agent's text drawn as a typeset document, behind the bar and nowhere else.

What guards the bar is the plan's Part 3: pptmstr draws it outside the view and in
the gutter, every agent document is built by one function whose parts carry no ink,
role or host of the agent's choosing, and nothing draws agent text through the
library without the bar. The draws here are against a recording imgui: they show
which calls were made and in what order, and nothing about pixels. Nothing here
has been seen drawn.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from pptmstr.bridge import Bridge
from pptmstr.model import DecisionOption
from pptmstr.ui import decision_view, typeset, widgets
from pptmstr.ui.typeset import AGENT_DEMOTE, Kind, Part
from tests.conftest import draw_through
from tests.test_decision_view import Screen, owed, raised, team

# -- the bar --------------------------------------------------------------------------


def _fake(monkeypatch: pytest.MonkeyPatch, *, top: float = 40.0, foot: float = 290.0) -> MagicMock:
    fake = MagicMock()
    order: list[str] = []
    fake.order = order
    for name in ("indent", "unindent"):
        getattr(fake, name).side_effect = lambda *a, _name=name, **k: order.append(_name)
    fake.ImVec2.side_effect = lambda x, y: (x, y)
    fake.get_font_size.return_value = 16.0
    fake.get_style.return_value.item_spacing.y = 4.0
    fake.get_cursor_screen_pos.side_effect = [
        MagicMock(x=100.0, y=top),
        MagicMock(x=100.0, y=foot + 4.0),
    ]
    draw_through(monkeypatch, fake)
    monkeypatch.setattr(
        typeset, "document", lambda *a, **k: order.append("document") or 0.0  # type: ignore[func-returns-value]
    )
    return fake


def test_the_bar_is_drawn_in_the_gutter_from_the_top_of_the_document_to_its_foot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch)

    widgets.author_document(typeset.ViewCache(), "k", (Part("some **markdown**"),))

    assert fake.order == ["indent", "document", "unindent"]
    gutter = fake.indent.call_args.args[0]
    assert gutter > 0 and fake.unindent.call_args.args[0] == gutter
    (line,) = fake.get_window_draw_list.return_value.add_line.call_args_list
    (x0, y0), (x1, y1) = line.args[0], line.args[1]
    assert (y0, y1) == (40.0, 290.0)
    # Right of where the pane's own lines start and left of where the document does:
    # no character of the text can land on it.
    assert x0 == x1 and 100.0 < x0 < 100.0 + gutter


def test_no_parts_draw_no_bar_and_the_caller_draws_the_raw_text_behind_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch, top=40.0, foot=40.0 - 4.0)

    widgets.author_document(typeset.ViewCache(), "k", ())

    assert "document" not in fake.order
    fake.get_window_draw_list.return_value.add_line.assert_not_called()


# -- what an agent's document is built of ---------------------------------------------

HOSTILE = (
    "# A heading\n\n"
    "    an indented paragraph no list accounts for\n    that is a snippet nobody fenced\n\n"
    "```mermaid\ngraph TD; A-->B\n```\n\n"
    "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
    "nul:\x00 surrogate:\ud800 end\n\n"
    "- [link](https://example.com) and ![img](https://example.com/x.png)\n\n" + "x" * 50_000
)


def test_hostile_text_builds_only_parts_that_say_nothing_of_pptmstr() -> None:
    parts = widgets.author_parts(HOSTILE)

    assert parts
    for part in parts:
        assert part.kind in (Kind.MARKDOWN, Kind.WRAPPED_EXACT), part.kind
        # No ink of the agent's choosing, so the library's palette roles apply; no
        # role but the default; and no host to draw a part where it falls.
        assert part.colour is None and part.role is Part("").role
        assert type(part) is Part
        if part.kind is Kind.MARKDOWN:
            assert part.demote >= AGENT_DEMOTE >= 2
        assert "\x00" not in part.text
        assert not re.search("[\ud800-\udfff]", part.text)
    # The indented paragraph is the wrapped kind, every character of it kept.
    (snippet,) = [p for p in parts if p.kind is Kind.WRAPPED_EXACT]
    assert "    an indented paragraph" in snippet.text


def test_an_indented_paragraph_is_never_the_kind_that_is_not_broken() -> None:
    body = "text\n\n    one\n    two\n"

    assert [p.kind for p in typeset.prose_parts(body)] == [Kind.MARKDOWN, Kind.LITERAL]
    assert [p.kind for p in typeset.prose_parts(body, wrapped=True)] == [
        Kind.MARKDOWN,
        Kind.WRAPPED_EXACT,
    ]


def test_a_body_that_needed_nothing_is_one_part_demoted_and_a_pane_default_is_not() -> None:
    body = "# one\n\nplain text\n"

    assert typeset.prose_parts(body) == (Part(body),)
    assert typeset.prose_parts(body, wrapped=True) == (Part(body, demote=AGENT_DEMOTE),)


# -- nothing draws an agent's text through the library without the bar ------------------

# Every file under ``pptmstr/ui`` that calls ``typeset.document(`` or
# ``typeset.markdown(``, with how many calls each makes. A pane that sets text
# through the library does so for the text its own surface is about, and each is
# named here: the log's runs and tool blocks, the brief's entries, the settings
# dialog's samples, the approval and DETAIL surfaces that draw a call's arguments
# and pptmstr's own sentences. An agent's *prose* goes through
# ``widgets.author_document``, which is the bar. A new file or a new call fails
# here, and whoever adds it says which of the two it is.
_DRAWN_THROUGH_THE_LIBRARY = {
    "pptmstr/ui/brief_pane.py": 1,
    "pptmstr/ui/detail.py": 3,
    "pptmstr/ui/inbox.py": 3,
    "pptmstr/ui/settings_dialog.py": 2,
    "pptmstr/ui/transcript_pane.py": 4,
    "pptmstr/ui/widgets.py": 1,
}


def test_the_library_is_asked_to_set_text_by_the_files_named_and_agent_prose_only_by_the_bar() -> (
    None
):
    root = Path(__file__).resolve().parent.parent
    found: dict[str, int] = {}
    for path in sorted((root / "pptmstr" / "ui").glob("*.py")):
        calls = len(re.findall(r"\btypeset\.(?:document|markdown)\(", path.read_text()))
        if calls:
            found[str(path.relative_to(root))] = calls
    assert found == _DRAWN_THROUGH_THE_LIBRARY
    # The one in ``widgets`` is ``author_document``'s, inside the bar.
    source = (root / "pptmstr/ui/widgets.py").read_text()
    body = source.split("def author_document(")[1].split("\ndef ")[0]
    assert "typeset.document(" in body and "add_line(" in body


# -- a decision's texts ------------------------------------------------------------------


class _Documents:
    """What ``decision_view`` handed ``widgets.author_document``, in order."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[typeset.ViewCache, Any, tuple[Part, ...]]] = []
        monkeypatch.setattr(
            widgets,
            "author_document",
            lambda views, key, parts, **k: self.calls.append((views, key, parts)),
        )

    def of(self, heading: str) -> tuple[Part, ...]:
        (parts,) = [p for _, key, p in self.calls if key[1] == heading]
        return parts


def _typeset(monkeypatch: pytest.MonkeyPatch, *, on: bool = True) -> list[typeset.Pane]:
    """``Screen``'s seam off, then on for the panes asked about, and which were."""
    asked: list[typeset.Pane] = []

    def enabled(pane: typeset.Pane | None = None) -> bool:
        asked.append(pane)  # type: ignore[arg-type]
        return on

    monkeypatch.setattr(typeset, "enabled", enabled)
    return asked


@pytest.fixture(autouse=True)
def _clean() -> Any:
    decision_view._VIEWS.clear()
    decision_view._PARTS.clear()
    yield
    decision_view._VIEWS.clear()
    decision_view._PARTS.clear()


def _with_body() -> Any:
    store = team()
    raised(
        store,
        body="## Context\n\nThe tag is **already public**.\n\n    pasted trace\n    second line\n",
        evidence="",
        recommendation="",
        situation="",
        options=(DecisionOption("Keep it", "nothing changes"), DecisionOption("# Drop it", "")),
        sources=(),
    )
    return store.snapshot()


def test_a_decision_with_a_body_is_drawn_as_a_document_in_the_pane_it_is_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_body()
    screen = Screen(monkeypatch)
    asked = _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.INBOX)

    assert set(asked) == {typeset.Pane.INBOX}
    body = drawn.of("what is going on:")
    assert [p.kind for p in body] == [Kind.MARKDOWN, Kind.WRAPPED_EXACT]
    assert all(p.demote >= 2 for p in body if p.kind is Kind.MARKDOWN)
    # Nothing is drawn twice: what was a document is not also ImGui's text.
    assert "already public" not in "".join(s.text for s in screen.said)
    # The question is a document too, and the facts above stay pptmstr's own text.
    assert drawn.of("what you are asked:")


def test_the_options_are_cards_whose_labels_are_never_markdown_and_one_escaped_list_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    An open decision's options are cards, each label a native line behind the
    bar on its press, so a ``#`` in one is its character. The closed list and
    the clipboard keep the list, escaped where it is set as markdown.
    """
    snap = _with_body()
    screen = Screen(monkeypatch)
    _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.DETAIL)

    assert "the options:" not in [key[1] for _, key, _ in drawn.calls]
    assert ["Keep it", "# Drop it"] == [s.text for s in screen.said if s.quoted]
    (raw,) = [s for s in decision_view.sections(snap, owed(snap).decision) if s.markdown]
    assert raw.markdown is not None and raw.markdown.startswith("1. ")
    assert typeset.escape_markdown("# Drop it") in raw.markdown
    assert "\ufdd0" not in raw.text and "2. # Drop it" in raw.text


def test_the_same_parts_are_handed_to_the_view_every_frame_until_the_text_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_body()
    Screen(monkeypatch)
    _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    for _ in range(3):
        decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.INBOX)

    heading = "what is going on:"
    frames = [parts for _, key, parts in drawn.calls if key[1] == heading]
    assert len(frames) == 3 and frames[0] is frames[1] is frames[2]


def test_each_pane_has_its_own_cache_and_a_decision_the_store_lets_go_of_leaves_both(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_body()
    Screen(monkeypatch)
    _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.INBOX)
    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.DETAIL)

    assert len({id(views) for views, _, _ in drawn.calls}) == 2, "one cache to a pane"
    assert set(decision_view._VIEWS) == {typeset.Pane.INBOX, typeset.Pane.DETAIL}

    decision_view._forget(team().snapshot())
    assert not decision_view._PARTS


def test_the_pane_is_asked_each_frame_and_a_pane_that_turned_off_draws_the_raw_text_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_body()
    screen = Screen(monkeypatch)
    on = [True]
    monkeypatch.setattr(typeset, "enabled", lambda pane=None: on[0])
    drawn = _Documents(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.INBOX)
    # Only the option labels are native, each on its card's press.
    assert drawn.calls and screen.quoted() == ["Keep it", "# Drop it"]

    drawn.calls.clear()
    on[0] = False
    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.INBOX)

    assert not drawn.calls
    quoted = "\n".join(screen.quoted())
    for piece in ("The tag is **already public**.", "    pasted trace", "# Drop it", "Keep it"):
        assert piece in quoted, piece


def test_a_decision_of_the_older_shape_is_drawn_as_documents_with_its_rule_and_every_section(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = team()
    raised(store, situation="what is **going on**", options=(DecisionOption("a", "b"),))
    snap = store.snapshot()
    Screen(monkeypatch)
    _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.DETAIL)

    headings = [key[1] for _, key, _ in drawn.calls]
    assert "what is going on:" in headings and "the evidence:" in headings
    assert drawn.of("what is going on:")[0].text == "what is **going on**"


def test_a_list_of_sources_is_never_read_as_markdown(monkeypatch: pytest.MonkeyPatch) -> None:
    store = team()
    raised(store, situation="s", options=(), sources=("t-4", "some_file_*.py"))
    snap = store.snapshot()
    screen = Screen(monkeypatch)
    _typeset(monkeypatch)
    drawn = _Documents(monkeypatch)

    decision_view.draw_body(snap, owed(snap), limit=20_000, rest="x", pane=typeset.Pane.INBOX)

    assert "what this rests on that you may not have seen:" not in [k[1] for _, k, _ in drawn.calls]
    assert "some_file_*.py" in "\n".join(screen.quoted())


def test_the_row_and_detail_draw_through_their_own_pane_and_the_closed_list_through_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _with_body()
    Screen(monkeypatch)
    asked = _typeset(monkeypatch)
    _Documents(monkeypatch)
    fake = MagicMock()
    fake.begin_child.return_value = True
    # Not pressed: a pick would arm the second press, whose line this fake cannot measure.
    fake.invisible_button.return_value = False
    draw_through(monkeypatch, fake)

    decision_view.draw_detail(snap, None, owed(snap))
    assert set(asked) == {typeset.Pane.DETAIL}

    asked.clear()
    decision_view.draw_row(snap, decision_view.DecisionState(), Bridge(), owed(snap))
    assert set(asked) == {typeset.Pane.INBOX}


# -- the options, as markdown ------------------------------------------------------------


def _items(markdown: str) -> list[str]:
    """The list items of ``markdown`` as the seam's own reader reads it."""
    pytest.importorskip("imscribe")
    from imscribe import markdown_rules

    from pptmstr.ui.typeset import gate

    try:
        gate._reader()
    except RuntimeError as refusal:  # pragma: no cover - a library that hides text
        pytest.skip(str(refusal))
    tokens = markdown_rules._parser(False, False).parse(markdown)
    return [
        t.type for t in tokens if t.type in ("list_item_open", "heading_open", "blockquote_open")
    ]


HOSTILE_CHOICES = (
    "**bold** `code` [link](https://x.example)",
    "first\n# a heading\n2. a second item\n- and a bullet",
    "> quoted\r\n---\r\n",
    "1) numbered",
)


def test_every_option_stays_one_item_whatever_its_choice_holds() -> None:
    options = tuple(DecisionOption(choice, "") for choice in HOSTILE_CHOICES)

    markdown = decision_view.options_markdown(options)

    assert len([ln for ln in markdown.splitlines() if re.match(r"\d+\. ", ln)]) == len(options)
    assert all(not ln.startswith(" ") for ln in markdown.splitlines())
    # The escape is the seam's own mark and not a backslash, which the reader sets
    # as a backslash.
    assert "\\" not in markdown
    assert _items(markdown) == ["list_item_open"] * len(options)


def test_a_consequence_is_indented_under_its_choice_and_cannot_start_another_item() -> None:
    options = (DecisionOption("one", "changes a\n2. fake second item"), DecisionOption("two", ""))

    markdown = decision_view.options_markdown(options)

    assert markdown.splitlines()[1:3] == ["   changes a", "   2. fake second item"]
    # The consequence is the asker's prose inside the first item: a nested item is
    # still within the bar, and the list has the two the asker gave at its top.
    items = _items(markdown)
    assert items.count("list_item_open") >= 2


def test_the_raw_options_text_is_unchanged_by_the_escape() -> None:
    options = (DecisionOption("**a**", "b"),)

    assert decision_view.options_text(options) == "1. **a**\n   b"
    assert decision_view.options_markdown(options) != decision_view.options_text(options)
