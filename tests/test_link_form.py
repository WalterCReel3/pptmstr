"""
The link form: what it refuses before anything is emitted, what it does with a
refusal the shell hands back, and that one submit is one call to link.

The refusals are asked of a snapshot built by the real reducer, so the form and
the store cannot come to disagree about what links. The frames at the end are
drawn in a real Dear ImGui context with no backend: what they show is that the
modal opens, balances, and closes on a link and only on one. No pixel of it has
been looked at.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from pptmstr.channels.records import LinkRefusal
from pptmstr.intents import AgentFinished, AgentSpawned, ChannelLinked, StateChanged
from pptmstr.model import AgentState, NodeId, Snapshot
from pptmstr.store import Store
from pptmstr.ui import link_form, widgets
from pptmstr.ui.link_form import LinkForm, LinkForms
from tests.conftest import draw_through

A: NodeId = ("lead-a", None)
B: NodeId = ("lead-b", None)
C: NodeId = ("lead-c", None)
BOTH = frozenset({A[0], B[0]})


def _snap(*, ended: tuple[NodeId, ...] = ()) -> Snapshot:
    store = Store()
    for node, task in ((A, "brand work"), (B, "ops work"), (C, "audit")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    for node in ended:
        store.apply(AgentFinished(node, AgentState.DONE, 2.0), now=2.0)
    return store.snapshot()


class _Link:
    """A ``link_form.Link`` that answers ``reason`` and keeps every call."""

    def __init__(self, reason: str | None = None) -> None:
        self.reason = reason
        self.calls: list[tuple[str, frozenset[str], str]] = []

    def __call__(self, name: str, members: frozenset[str], charter: str) -> str | None:
        self.calls.append((name, members, charter))
        return self.reason


def _form(**typed: object) -> LinkForm:
    form = LinkForm(A[0], peer=B[0], channel_name="brand", charter="share the brand board")
    for key, value in typed.items():
        setattr(form, key, value)
    return form


def test_a_good_submit_links_once_with_both_members_and_the_charter() -> None:
    link, form = _Link(), _form(refused="an earlier refusal")

    assert link_form.press(form, _snap(), link)

    assert link.calls == [("brand", BOTH, "share the brand board")]
    assert form.refused is None


@pytest.mark.parametrize("name", ["", "Brand", "../x", "a b", "-lead", "x" * 65, "zero​width"])
def test_a_bad_name_is_refused_with_the_rule_and_nothing_is_linked(name: str) -> None:
    link, form = _Link(), _form(channel_name=name)

    assert not link_form.press(form, _snap(), link)

    assert link.calls == []
    assert form.refused == f"{LinkRefusal.BAD_NAME.value}: {link_form.NAME_HINT}"


def test_a_peer_is_linked_whatever_is_known_of_either_board() -> None:
    """
    R1 (planning/2026-11-20-a-link-owns-its-conversation.md): nothing about a
    board is asked, so the form takes no word on recording at all and links two
    running leads.
    """
    link, form = _Link(), _form()

    assert link_form.press(form, _snap(), link)

    assert link.calls == [("brand", BOTH, "share the brand board")]


def test_a_peer_that_ended_since_it_was_chosen_is_refused_with_why() -> None:
    link, form = _Link(), _form()

    assert not link_form.press(form, _snap(ended=(B,)), link)

    assert link.calls == []
    assert form.refused == LinkRefusal.NOT_RUNNING.value


def test_no_peer_chosen_is_refused() -> None:
    link, form = _Link(), _form(peer=None)

    assert not link_form.press(form, _snap(), link)

    assert link.calls == [] and form.refused == link_form.NO_PEER_CHOSEN


def test_a_refusal_from_the_shell_is_kept_on_the_form_with_what_was_typed() -> None:
    """
    The charter cap and the logs that could not be listed are the shell's to
    refuse (``app.link_leads``); the form shows the reason and keeps the text.
    """
    link = _Link("the charter is 9000 characters, over the 8192 a link's charter may be")
    form = _form(charter="x" * 9000)

    assert not link_form.press(form, _snap(), link)

    assert len(link.calls) == 1
    assert form.refused == link.reason
    assert form.charter == "x" * 9000 and form.channel_name == "brand"


def test_the_form_lists_every_other_lead_and_greys_the_ones_it_cannot_link_with_why() -> None:
    """
    C5: nobody is left out unexplained. A lead that ended is listed greyed with
    why, as is a card recalled from its file, which can be resumed; only
    running leads are offered (``link_peers``).
    """
    from pptmstr.intents import SessionRecalled
    from pptmstr.model import Recalled
    from pptmstr.ui import session_menu

    store = Store()
    for node, task in ((A, "brand work"), (B, "ops work"), (C, "audit")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
    store.apply(AgentFinished(C, AgentState.DONE, 2.0), now=2.0)
    store.apply(SessionRecalled("lead-d", "an old task", "m", Recalled()), now=2.0)
    snap = store.snapshot()

    listed = session_menu.link_candidates(snap, A[0])

    assert [(c.rec.node_id[0], c.refused) for c in listed] == [
        (B[0], None),
        (C[0], session_menu.PEER_ENDED),
        ("lead-d", session_menu.PEER_RECALLED),
    ]
    assert [r.node_id for r in session_menu.link_peers(snap, A[0])] == [B]
    assert [link_form.candidate_note(c) for c in listed] == [
        None,
        session_menu.PEER_ENDED,
        session_menu.PEER_RECALLED,
    ]


def test_a_lead_already_linked_stays_offered_and_says_under_what_name() -> None:
    from pptmstr.intents import ChannelLinked
    from pptmstr.ui import session_menu

    store = Store()
    for node, task in ((A, "brand work"), (B, "ops work")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
    store.apply(ChannelLinked("k1", "brand", BOTH, "", 1.0), now=1.0)

    (only,) = session_menu.link_candidates(store.snapshot(), A[0])

    assert only.refused is None and only.linked_as == ("brand",)
    assert link_form.candidate_note(only) == "linked as #brand"


def test_agents_inside_other_sessions_are_counted_on_one_row_and_never_offered() -> None:
    from pptmstr.ui import session_menu

    store = Store()
    for node, task in ((A, "brand work"), (B, "ops work")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
    store.apply(AgentSpawned((B[0], "a1"), B, "build", "m", 0.0, agent_type="builder"), now=1.0)
    store.apply(AgentSpawned((A[0], "a2"), A, "build", "m", 0.0, agent_type="builder"), now=1.0)
    snap = store.snapshot()

    assert [c.rec.node_id for c in session_menu.link_candidates(snap, A[0])] == [B]
    assert session_menu.unlinkable_agents(snap, A[0]) == 1
    assert "1 agent(s) of other sessions" in link_form.agents_row(1)


def test_opening_again_for_the_same_lead_keeps_what_was_typed() -> None:
    forms = LinkForms()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.channel_name = "brand"
    forms.open_for(A[0])
    assert forms.form.channel_name == "brand" and forms.open_requested
    forms.open_for(B[0])
    assert forms.form.session_id == B[0] and forms.form.channel_name == ""
    forms.close()
    assert not forms.busy and not forms.is_open


# -- frames --------------------------------------------------------------------------


@pytest.fixture
def context() -> Iterator[imgui.IO]:
    made = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1280.0, 900.0)
    io.delta_time = 1.0 / 60.0
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    io.add_focus_event(True)
    yield io
    imgui.destroy_context(made)


class _Pressing:
    """``imgui`` for the form, in which the button with one label is pressed."""

    def __init__(self, label: str | None) -> None:
        self._label = label

    def __getattr__(self, name: str) -> object:
        return getattr(imgui, name)

    def button(self, label: str, *args: object) -> bool:
        imgui.button(label, *args)  # type: ignore[arg-type]
        return label == self._label


def _frame(forms: LinkForms, snap: Snapshot, link: _Link) -> None:
    imgui.new_frame()
    link_form.draw(forms, snap, link=link, charter_cap=8192, wrap=False)
    imgui.end_frame()


def test_the_form_opens_and_links_nothing_until_its_button_is_pressed(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.peer, forms.form.channel_name = B[0], "brand"

    draw_through(monkeypatch, _Pressing(None))
    for _ in range(3):
        _frame(forms, snap, link)
    assert forms.is_open and link.calls == []

    draw_through(monkeypatch, _Pressing("link"))
    _frame(forms, snap, link)
    assert link.calls == [("brand", BOTH, "")]
    assert forms.form is None and not forms.is_open


def test_a_refused_submit_leaves_the_form_open_with_its_reason(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    forms, link, snap = LinkForms(), _Link("refused by the shell"), _snap()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.peer, forms.form.channel_name = B[0], "brand"

    draw_through(monkeypatch, _Pressing("link"))
    _frame(forms, snap, link)
    draw_through(monkeypatch, _Pressing(None))
    _frame(forms, snap, link)

    assert len(link.calls) == 1
    assert forms.is_open and forms.form is not None
    assert forms.form.refused == "refused by the shell"


def test_cancel_closes_the_form_and_links_nothing(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Pressing("cancel"))
    _frame(forms, snap, link)
    assert link.calls == [] and forms.form is None


class _Dropped(_Pressing):
    """
    ``imgui`` for the form with the peer list down, or not, and Escape pressed,
    or not. The list is ImGui's own popup, opened and closed by its id before
    the combo is drawn, as a click and an Escape would.
    """

    def __init__(self, *, dropped: bool, escape: bool) -> None:
        super().__init__(None)
        self.dropped, self.escape = dropped, escape
        self.texts: list[str] = []
        self.selectables: list[str] = []

    def begin_combo(self, label: str, *args: object) -> bool:
        popup = imgui.internal.im_hash_str("##ComboPopup", 0, imgui.get_id(label))
        if self.dropped:
            imgui.internal.open_popup_ex(popup)
        elif imgui.internal.is_popup_open(popup, 0):
            # The modal is level 0 of the popup stack and the list level 1.
            imgui.internal.close_popup_to_level(1, True)
        return bool(imgui.begin_combo(label, *args))  # type: ignore[arg-type]

    def selectable(self, label: str, *args: object) -> tuple[bool, bool]:
        self.selectables.append(label)
        return imgui.selectable(label, *args)  # type: ignore[arg-type,no-any-return]

    def text_unformatted(self, text: str, *args: object) -> None:
        self.texts.append(text)
        imgui.text_unformatted(text, *args)  # type: ignore[arg-type]

    def is_key_pressed(self, key: object, *args: object) -> bool:
        if key == imgui.Key.escape:
            return self.escape
        return imgui.is_key_pressed(key, *args)  # type: ignore[arg-type,no-any-return]


def test_escape_with_the_peer_list_down_closes_the_list_and_not_the_form(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    """
    With keyboard navigation on, ImGui closes the list on the Escape before the
    form draws, so the frame that reads Escape may find the list already up;
    the frame after the list was down is the list's too. Escape after that is
    the form's.
    """
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.channel_name = "brand"
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)

    draw_through(monkeypatch, _Dropped(dropped=True, escape=True))
    _frame(forms, snap, link)
    assert forms.is_open and forms.form is not None, "Escape on the list discarded the form"
    draw_through(monkeypatch, _Dropped(dropped=False, escape=True))
    _frame(forms, snap, link)
    assert forms.is_open and forms.form.channel_name == "brand"

    _frame(forms, snap, link)
    assert forms.form is None and link.calls == []


def test_a_peer_whose_task_holds_hashes_is_listed_and_previewed_whole(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    from pptmstr.ui import session_menu

    store = Store()
    for node, task in ((A, "brand work"), (B, "ops ## half ### rest")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    snap = store.snapshot()
    label = session_menu.peer_label(snap, B[0])
    assert "##" in label

    forms, link = LinkForms(), _Link()
    forms.open_for(A[0])
    # The modal's first frame sizes it and draws no item.
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Dropped(dropped=True, escape=False)
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)
    assert drawn.selectables == [f"##peer-{B[0]}"], "the list was not drawn"
    assert label in drawn.texts

    assert forms.form is not None
    forms.form.peer = B[0]
    drawn = _Dropped(dropped=False, escape=False)
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)
    assert label in drawn.texts, "the preview is drawn as text, not parsed for an id"


def test_a_field_that_raises_leaves_the_modal_and_its_id_closed_out(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    _frame(forms, snap, link)

    def boom(*args: object, **kw: object) -> object:
        raise RuntimeError("a field raised")

    monkeypatch.setattr(widgets, "multiline_input", boom)
    imgui.new_frame()
    with pytest.raises(RuntimeError):
        link_form.draw(forms, snap, link=link, charter_cap=8192, wrap=False)
    # Balanced: the window stack is back at the frame's own, and the id stack
    # with it, so the frame ends without an ImGui error.
    assert imgui.internal.get_current_window().name.startswith("Debug##Default")
    imgui.end_frame()


class _HeldEscape(_Dropped):
    """``_Dropped`` with Escape left to ImGui, which is fed a real key event."""

    def is_key_pressed(self, key: object, *args: object) -> bool:
        return imgui.is_key_pressed(key, *args)  # type: ignore[arg-type,no-any-return]


def test_escape_held_past_its_repeat_delay_after_closing_the_list_keeps_the_form(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    """
    Escape goes down with the list down and is held, well past
    ``io.KeyRepeatDelay``. The list's frames pass; a repeat of the held key is
    not a fresh press, so it does not discard what was typed.
    """
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.channel_name = "brand"
    draw_through(monkeypatch, _HeldEscape(dropped=False, escape=False))
    _frame(forms, snap, link)

    draw_through(monkeypatch, _HeldEscape(dropped=True, escape=False))
    context.add_key_event(imgui.Key.escape, True)
    _frame(forms, snap, link)
    draw_through(monkeypatch, _HeldEscape(dropped=False, escape=False))
    frames = int(4 * context.key_repeat_delay / context.delta_time)
    for _ in range(frames):
        _frame(forms, snap, link)
        assert imgui.is_key_down(imgui.Key.escape)
        assert forms.is_open and forms.form is not None, "a held Escape discarded the form"

    context.add_key_event(imgui.Key.escape, False)
    _frame(forms, snap, link)
    context.add_key_event(imgui.Key.escape, True)
    _frame(forms, snap, link)
    assert forms.form is None and link.calls == [], "a fresh Escape no longer cancels"


def test_a_peer_list_that_raises_leaves_the_list_and_the_modal_closed_out(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    """
    The list is a popup window of its own, opened inside the modal: a raise
    from a row ends it before the modal is ended, so the window stack is back
    at the frame's own.
    """
    from pptmstr.ui import session_menu

    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)

    def boom(*args: object, **kw: object) -> object:
        raise RuntimeError("the peer list raised")

    monkeypatch.setattr(session_menu, "link_candidates", boom)
    draw_through(monkeypatch, _Dropped(dropped=True, escape=False))
    imgui.new_frame()
    with pytest.raises(RuntimeError, match="the peer list raised"):
        link_form.draw(forms, snap, link=link, charter_cap=8192, wrap=False)
    assert imgui.internal.get_current_window().name.startswith("Debug##Default")
    imgui.end_frame()


def _chars(text: str) -> float:
    """A measure of one pixel a character, so a width reads as a length."""
    return float(len(text))


_LONG = "audit the whole ingest pipeline and report every stage that drops rows " * 3


def _project_snap(tmp_path: Path, task: str = _LONG) -> Snapshot:
    store = Store()
    cwd = str(tmp_path / "brandsite")
    for node, text in ((A, "brand work"), (B, task)):
        store.apply(AgentSpawned(node, None, text, "m", 0.0, cwd=cwd), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store.snapshot()


def test_a_peer_row_clips_a_long_title_and_keeps_the_project_and_the_whole_label(
    tmp_path: Path,
) -> None:
    from pptmstr.ui import session_menu

    snap = _project_snap(tmp_path)
    row = link_form.peer_row(snap, B[0], 60.0, _chars)

    assert row.project == "brandsite"
    assert row.title.endswith("…")
    assert len(row.title) + len("  " + row.project) <= 60
    assert row.full == session_menu.peer_label(snap, B[0])
    assert row.title[:-1] == widgets.flat_line(row.full)[: len(row.title) - 1]


def test_a_peer_row_that_fits_is_drawn_whole(tmp_path: Path) -> None:
    snap = _project_snap(tmp_path, task="ops work")
    row = link_form.peer_row(snap, B[0], 60.0, _chars)

    assert (row.title, row.project, row.full) == ("ops work", "brandsite", "ops work")


def test_a_project_longer_than_half_the_row_is_clipped_too(tmp_path: Path) -> None:
    store = Store()
    cwd = str(tmp_path / ("p" * 80))
    store.apply(AgentSpawned(B, None, "ops work", "m", 0.0, cwd=cwd), now=1.0)
    row = link_form.peer_row(store.snapshot(), B[0], 40.0, _chars)

    assert row.project == "p" * 19 + "…"
    assert row.title == "ops work"


def test_a_peer_the_store_holds_no_root_for_is_named_by_id_without_a_project() -> None:
    row = link_form.peer_row(_snap(), "lead-gone", 60.0, _chars)

    assert (row.title, row.project, row.full) == ("lead-gone", "", "lead-gone")


class _Hovered(_Dropped):
    """``_Dropped`` with the pointer over every item."""

    def is_item_hovered(self, *args: object) -> bool:
        return True


def test_the_dropped_list_draws_the_clipped_row_and_the_whole_label_on_hover(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    from pptmstr.ui import session_menu

    snap = _project_snap(tmp_path)
    label = session_menu.peer_label(snap, B[0])
    forms, link = LinkForms(), _Link()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Hovered(dropped=True, escape=False)
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)

    assert drawn.selectables == [f"##peer-{B[0]}"], "the list was not drawn"
    rows = [t for t in drawn.texts if t.endswith("…")]
    assert len(rows) == 1 and label.startswith(rows[0][:-1]), drawn.texts
    assert label in drawn.texts, "the tooltip did not carry the whole label"


class _Preview(_Dropped):
    """
    ``_Dropped`` that records the closed combo's preview rect, the room the
    chosen peer has, and the width of what is drawn in it; hovered or not.
    """

    def __init__(self, *, hovered: bool) -> None:
        super().__init__(dropped=False, escape=False)
        self.hovered = hovered
        self.rect_width = 0.0
        self.colored: list[str] = []

    def is_item_hovered(self, *args: object) -> bool:
        return self.hovered

    def text_colored(self, col: object, text: str) -> None:
        self.colored.append(text)
        imgui.text_colored(col, text)  # type: ignore[arg-type]

    @property
    def internal(self) -> object:
        outer = self

        class _Internal:
            def __getattr__(self, name: str) -> object:
                return getattr(imgui.internal, name)

            def begin_combo_preview(self) -> bool:
                began = bool(imgui.internal.begin_combo_preview())
                if began:
                    rect = imgui.get_current_context().combo_preview_data.preview_rect
                    outer.rect_width = rect.get_width()
                return began

        return _Internal()


def _preview_frame(monkeypatch: pytest.MonkeyPatch, snap: Snapshot, *, hovered: bool) -> _Preview:
    forms, link = LinkForms(), _Link()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.peer = B[0]
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Preview(hovered=hovered)
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)
    return drawn


def test_the_chosen_peer_is_previewed_clipped_to_the_combo_with_its_project(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    from pptmstr.ui import session_menu

    snap = _project_snap(tmp_path)
    label = session_menu.peer_label(snap, B[0])
    drawn = _preview_frame(monkeypatch, snap, hovered=False)

    assert drawn.rect_width > 0.0, "the preview was not drawn"
    assert label not in drawn.texts, "the whole label was drawn in the preview"
    (title,) = [t for t in drawn.texts if t.endswith("…")]
    assert label.startswith(title[:-1])
    assert "  brandsite" in drawn.colored
    # Measured within the preview rect, which stops at the arrow button, and
    # inside the frame padding on both sides.
    used = imgui.calc_text_size(title + "  brandsite").x
    pad = imgui.get_style().frame_padding.x
    assert used <= drawn.rect_width - 2.0 * pad
    assert drawn.rect_width < imgui.get_main_viewport().size.x


def test_hovering_the_closed_combo_shows_the_chosen_peer_whole(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    from pptmstr.ui import session_menu

    snap = _project_snap(tmp_path)
    label = session_menu.peer_label(snap, B[0])
    drawn = _preview_frame(monkeypatch, snap, hovered=True)

    assert label in drawn.texts, "the tooltip did not carry the whole label"
    assert "brandsite" in drawn.colored, "the tooltip did not carry the project"


def test_no_peer_chosen_is_previewed_as_such(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Dropped(dropped=False, escape=False)
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)

    assert link_form.NO_PEER_CHOSEN in drawn.texts


def test_a_link_pressed_after_a_board_stopped_recording_is_made_all_the_same() -> None:
    """
    The operator's case, through the shell (``app._link_pressed``): both leads
    running, one board stopped recording mid-run. The link is emitted and the
    store holds it live; nothing about either board is asked.
    """
    from pptmstr import app
    from pptmstr.bridge import Bridge
    from pptmstr.settings import Settings
    from pptmstr.ui.board_pane import LogState

    store = Store()
    for node, task in ((A, "brand work"), (B, "ops work")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
    state = app.AppState(store=store, bridge=Bridge(), settings=Settings())
    state.board_logs[A[0]] = LogState(directory="/logs/a", recording=True)
    state.board_logs[B[0]] = LogState(
        directory="/logs/b", recording=False, stopped=True, why_not="disk full"
    )

    assert app._link_pressed(state, "brand", BOTH, "") is None

    (linked,) = state.bridge.drain()
    store.apply(linked)  # type: ignore[arg-type]
    (held,) = store.snapshot().channels.values()
    assert held.live and held.members == BOTH and held.name == "brand"


# -- the check New Task asks before a launch (the start-linked record's R3) ---------

NEW: NodeId = ("lead-new", None)


def _with_new(snap_of: Store) -> Snapshot:
    """``snap_of`` with the session New Task would start announced and running."""
    snap_of.apply(AgentSpawned(NEW, None, "new work", "m", 3.0), now=3.0)
    snap_of.apply(StateChanged(NEW, AgentState.THINKING), now=3.0)
    return snap_of.snapshot()


def _store(*, ended: tuple[NodeId, ...] = (), live: str | None = None) -> Store:
    store = Store()
    for node, task in ((A, "brand work"), (B, "ops work"), (C, "audit")):
        store.apply(AgentSpawned(node, None, task, "m", 0.0), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    if live is not None:
        store.apply(ChannelLinked("ch-live", live, frozenset({A[0], C[0]}), "", 1.0), now=1.0)
    for node in ended:
        store.apply(AgentFinished(node, AgentState.DONE, 2.0), now=2.0)
    return store


@pytest.mark.parametrize(
    "name, peer, own, ended, live",
    [
        ("brand", B[0], None, (), None),
        ("Brand", B[0], None, (), None),
        ("brand", B[0], None, (), "brand"),
        ("brand", B[0], None, (B,), None),
        ("brand", NEW[0], NEW[0], (), None),
        ("Brand", B[0], None, (B,), "brand"),
    ],
    ids=["links", "bad-name", "name-live", "peer-ended", "itself", "first-rule-wins"],
)
def test_the_check_before_launch_agrees_with_link_refusal(
    name: str, peer: str, own: str | None, ended: tuple[NodeId, ...], live: str | None
) -> None:
    """
    For every refusal but the absent member, ``link_refusal_before`` asked
    before the new session exists says what ``link_refusal`` says once it is
    announced: the two are built from the same rules, in the same order.
    ``ID_HELD`` has no counterpart, since no id is minted before a launch.
    """
    before = _store(ended=ended, live=live).snapshot()
    after = _with_new(_store(ended=ended, live=live))

    asked = before.link_refusal_before(name, peer, own)
    applied = after.link_refusal("ch-fresh", name, frozenset({NEW[0], peer}))

    assert asked == applied


def test_the_absent_member_is_the_one_refusal_the_check_before_launch_leaves_out() -> None:
    snap = _store().snapshot()

    assert snap.link_refusal("ch-fresh", "brand", frozenset({NEW[0], B[0]})) is (
        LinkRefusal.NOT_RUNNING
    )
    assert snap.link_refusal_before("brand", B[0]) is None


def test_the_shell_refusals_are_one_wording_for_the_form_and_new_task() -> None:
    assert link_form.shell_refusal("x" * 10, 10, None) is None
    assert link_form.shell_refusal("x" * 11, 10, None) == (
        "the charter is 11 characters, over the 10 a link's charter may be"
    )
    unlisted = link_form.shell_refusal("", 10, "permission denied")
    assert unlisted is not None and "(permission denied)" in unlisted


def test_no_rows_hold_nothing_whatever_else_is_known() -> None:
    assert link_form.launch_refusal((), None, None, charter_cap=0, unlisted="x") is None


# -- the peer list's filter (planning/2026-11-20-fleet-search.md, R7) ----------------


def _mixed(tmp_path: Path) -> Snapshot:
    """
    Leads of every kind the list holds: running in two projects, ended, and
    recalled from a file, beside one agent inside a session.
    """
    from pptmstr.intents import SessionRecalled
    from pptmstr.model import Recalled

    store = Store()
    for node, task, project in (
        (A, "brand work", "brandsite"),
        (B, "Ops rollout", "infra"),
        (C, "audit the parser", "brandsite"),
    ):
        cwd = str(tmp_path / project)
        store.apply(AgentSpawned(node, None, task, "m", 0.0, cwd=cwd), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    store.apply(AgentFinished(C, AgentState.DONE, 2.0), now=2.0)
    store.apply(SessionRecalled("lead-d", "an old ops task", "m", Recalled()), now=2.0)
    store.apply(AgentSpawned((B[0], "agent-1"), B, "a worker", "m", 2.0), now=2.0)
    return store.snapshot()


def _ids(listed: tuple[object, ...]) -> list[str]:
    return [c.rec.node_id[0] for c in listed]  # type: ignore[attr-defined]


@pytest.mark.parametrize("query", ["", " ", "\t \n"])
def test_an_empty_query_hides_nothing_the_form_would_list(tmp_path: Path, query: str) -> None:
    """The property: with nothing typed, the list is exactly the unfiltered one."""
    from pptmstr.ui import session_menu

    snap = _mixed(tmp_path)
    for own in (A[0], B[0], C[0], "lead-d"):
        every = session_menu.link_candidates(snap, own)
        kept, hidden = link_form.shown(snap, every, query)
        assert kept == every and hidden == 0


@pytest.mark.parametrize(
    "query, kept",
    [
        ("ops", [B[0], "lead-d"]),
        ("OPS", [B[0], "lead-d"]),
        ("infra", [B[0]]),
        ("brandsite", [C[0]]),
        ("ops infra", [B[0]]),
        ("audit brandsite", [C[0]]),
        ("nothing-like-it", []),
    ],
)
def test_a_query_keeps_the_leads_whose_drawn_title_or_project_hold_every_word(
    tmp_path: Path, query: str, kept: list[str]
) -> None:
    """
    Fleet search's matcher, over what the row draws: the label and the project.
    Every word must be found, case-folded; the order is the list's.
    """
    from pptmstr.ui import session_menu

    snap = _mixed(tmp_path)
    every = session_menu.link_candidates(snap, A[0])

    shown, hidden = link_form.shown(snap, every, query)

    assert _ids(shown) == kept and hidden == len(every) - len(kept)


def test_a_greyed_lead_the_query_finds_keeps_its_reason_and_the_filter_chooses_nobody(
    tmp_path: Path,
) -> None:
    """
    The filter never changes who is a candidate or why one cannot be chosen: what
    it keeps is ``link_candidates``'s own rows, reasons and all.
    """
    from pptmstr.ui import session_menu

    snap = _mixed(tmp_path)
    every = session_menu.link_candidates(snap, A[0])

    shown, _ = link_form.shown(snap, every, "audit")

    assert shown == tuple(c for c in every if c.rec.node_id == C)
    assert shown[0].refused == session_menu.PEER_ENDED
    assert set(shown) <= set(every)


class _Sifting(_Dropped):
    """The list down, with the greyed rows it draws noted."""

    def __init__(self) -> None:
        super().__init__(dropped=True, escape=False)
        self.disabled: list[str] = []

    def text_disabled(self, text: str, *args: object) -> None:
        self.disabled.append(text)
        imgui.text_disabled(text, *args)  # type: ignore[arg-type]


def test_the_dropped_list_draws_only_what_the_filter_keeps_and_counts_the_rest(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    forms, link, snap = LinkForms(), _Link(), _mixed(tmp_path)
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.filter.query = "ops"
    drawn = _Sifting()
    draw_through(monkeypatch, drawn)

    _frame(forms, snap, link)
    _frame(forms, snap, link)

    rows = {label for label in drawn.selectables if label.startswith("##peer-")}
    assert rows == {f"##peer-{B[0]}", "##peer-lead-d"}
    assert link_form.hidden_row(1) in drawn.disabled
    assert link_form.agents_row(1) in drawn.disabled
    assert forms.form.filter.query == "ops"


def test_with_nothing_typed_the_dropped_list_draws_every_lead_and_hides_none(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    forms, link, snap = LinkForms(), _Link(), _mixed(tmp_path)
    forms.open_for(A[0])
    drawn = _Sifting()
    draw_through(monkeypatch, drawn)

    _frame(forms, snap, link)
    _frame(forms, snap, link)

    rows = {label for label in drawn.selectables if label.startswith("##peer-")}
    assert rows == {f"##peer-{B[0]}", f"##peer-{C[0]}", "##peer-lead-d"}
    assert not any("hidden by the filter" in text for text in drawn.disabled)


# -- where the preview's pieces sit, the whole project, twins and the hint ----------


class _Placed(_Preview):
    """
    ``_Preview`` that records, for every text drawn, the rect ImGui gave it,
    and the preview rect itself, in screen pixels.
    """

    def __init__(self, *, hovered: bool) -> None:
        super().__init__(hovered=hovered)
        self.rects: list[tuple[str, float, float, float]] = []
        self.preview: tuple[float, float] = (0.0, 0.0)

    def _record(self, text: str) -> None:
        lo, hi = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        self.rects.append((text, lo.x, hi.x, lo.y))

    def text_unformatted(self, text: str, *args: object) -> None:
        super().text_unformatted(text, *args)
        self._record(text)

    def text_colored(self, col: object, text: str) -> None:
        super().text_colored(col, text)
        self._record(text)

    @property
    def internal(self) -> object:
        outer = self
        inner = super().internal

        class _Internal:
            def __getattr__(self, name: str) -> object:
                return getattr(inner, name)

            def begin_combo_preview(self) -> bool:
                began = bool(inner.begin_combo_preview())  # type: ignore[attr-defined]
                if began:
                    rect = imgui.get_current_context().combo_preview_data.preview_rect
                    outer.preview = (rect.min.x, rect.max.x)
                return began

        return _Internal()


def _placed_frame(
    monkeypatch: pytest.MonkeyPatch, snap: Snapshot, peer: str, *, hovered: bool = False
) -> _Placed:
    forms, link = LinkForms(), _Link()
    forms.open_for(A[0])
    assert forms.form is not None
    forms.form.peer = peer
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Placed(hovered=hovered)
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)
    return drawn


def test_the_previews_project_starts_where_its_title_ends_and_stays_inside(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    """
    Inside a combo preview ``same_line`` returns the cursor to the preview's
    left edge, which drew the project over the title. Each piece starts at
    the right edge of the one before it, on the same line, and the last ends
    inside the preview less its padding.
    """
    drawn = _placed_frame(monkeypatch, _project_snap(tmp_path), B[0])
    (title,) = [r for r in drawn.rects if r[0].endswith("…")]
    (project,) = [r for r in drawn.rects if r[0] == "  brandsite"]
    assert project[1] == pytest.approx(title[2]), (title, project)
    assert project[3] == pytest.approx(title[3])
    assert title[1] >= drawn.preview[0] - 0.5
    pad = imgui.get_style().frame_padding.x
    assert project[2] <= drawn.preview[1] - pad + 0.5


def _long_project_snap(tmp_path: Path) -> tuple[Snapshot, str]:
    project = "ingest-runbooks-and-alert-catalogue-" + "x" * 60
    store = Store()
    for node, text in ((A, "brand work"), (B, _LONG)):
        store.apply(AgentSpawned(node, None, text, "m", 0.0, cwd=str(tmp_path / project)), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store.snapshot(), project


def test_the_previews_tooltip_carries_the_whole_project(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    snap, project = _long_project_snap(tmp_path)
    drawn = _placed_frame(monkeypatch, snap, B[0], hovered=True)
    assert any(t.startswith("  ingest") and t.endswith("…") for t in drawn.colored)
    assert project in drawn.colored, "the tooltip carried the clipped project"
    assert link_form.tooltip_session(B[0][: link_form.SHORT_ID_CHARS]) in drawn.colored


def test_a_rows_tooltip_carries_the_whole_project(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    snap, project = _long_project_snap(tmp_path)
    forms, link = LinkForms(), _Link()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Preview(hovered=True)
    drawn.dropped = True
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)
    assert drawn.selectables == [f"##peer-{B[0]}"]
    assert project in drawn.colored, drawn.colored


TWIN_1: NodeId = ("aaaaaaaa-0000-4000-8000-000000000001", None)
TWIN_2: NodeId = ("bbbbbbbb-0000-4000-8000-000000000002", None)


def _twin_snap(tmp_path: Path) -> Snapshot:
    store = Store()
    cwd = str(tmp_path / "pptmstr")
    leads = ((A, "brand work"), (TWIN_1, "audit the threading boundary"))
    for node, text in (*leads, (TWIN_2, "audit the threading boundary"), (B, "ops work")):
        store.apply(AgentSpawned(node, None, text, "m", 0.0, cwd=cwd), now=1.0)
        store.apply(StateChanged(node, AgentState.THINKING), now=1.0)
    return store.snapshot()


def test_twins_are_the_leads_whose_title_and_project_another_has_too(tmp_path: Path) -> None:
    snap = _twin_snap(tmp_path)
    assert link_form.twins(snap) == {TWIN_1[0], TWIN_2[0]}
    assert link_form.twins(_snap()) == frozenset()
    # The same title in another project is told apart by the project.
    store = Store()
    for node, where in ((TWIN_1, "one"), (TWIN_2, "two")):
        store.apply(AgentSpawned(node, None, "same", "m", 0.0, cwd=str(tmp_path / where)), now=1.0)
    assert link_form.twins(store.snapshot()) == frozenset()


def test_a_twin_row_keeps_room_for_its_short_id_and_others_draw_none(tmp_path: Path) -> None:
    snap = _twin_snap(tmp_path)
    one = link_form.peer_row(snap, TWIN_1[0], 40.0, _chars, twin=True)
    two = link_form.peer_row(snap, TWIN_2[0], 40.0, _chars, twin=True)
    assert (one.title, one.project) == (two.title, two.project)
    assert (one.short_id, two.short_id) == ("aaaaaaaa", "bbbbbbbb") and one.twin
    drawn = one.title + "  " + one.project + "  " + one.short_id
    assert len(drawn) <= 40, drawn
    plain = link_form.peer_row(snap, B[0], 40.0, _chars)
    assert not plain.twin and plain.short_id == B[0][: link_form.SHORT_ID_CHARS]


def test_the_dropped_list_tells_twins_apart_and_leaves_other_rows_as_they_were(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    snap = _twin_snap(tmp_path)
    forms, link = LinkForms(), _Link()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Preview(hovered=False)
    drawn.dropped = True
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)

    assert len(drawn.selectables) == 3, drawn.selectables
    assert "  aaaaaaaa" in drawn.colored and "  bbbbbbbb" in drawn.colored
    assert not any(t.strip() == B[0][: link_form.SHORT_ID_CHARS] for t in drawn.colored)


def test_a_chosen_twin_is_previewed_with_its_short_id_after_its_project(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO, tmp_path: Path
) -> None:
    drawn = _placed_frame(monkeypatch, _twin_snap(tmp_path), TWIN_2[0])
    texts = [r[0] for r in drawn.rects]
    title = texts.index("audit the threading boundary")
    assert texts[title + 1 : title + 3] == ["  pptmstr", "  bbbbbbbb"]
    rects = drawn.rects[title : title + 3]
    for before, after in zip(rects, rects[1:], strict=False):
        assert after[1] == pytest.approx(before[2]) and after[3] == pytest.approx(before[3])
    pad = imgui.get_style().frame_padding.x
    assert rects[-1][2] <= drawn.preview[1] - pad + 0.5


class _Hinted(_Dropped):
    """``_Dropped`` that records the rect of the name hint and the window it is in."""

    def __init__(self) -> None:
        super().__init__(dropped=False, escape=False)
        self.hint: tuple[float, float, float, float] | None = None
        self.right = 0.0

    def text_disabled(self, text: str, *args: object) -> None:
        imgui.text_disabled(text, *args)  # type: ignore[arg-type]
        if text == link_form.NAME_HINT:
            lo, hi = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.hint = (lo.x, hi.x, hi.y - lo.y, imgui.get_text_line_height())
            pos, size = imgui.get_window_pos(), imgui.get_window_size()
            self.right = pos.x + size.x - imgui.get_style().window_padding.x


def test_the_name_hint_wraps_inside_the_form(
    monkeypatch: pytest.MonkeyPatch, context: imgui.IO
) -> None:
    forms, link, snap = LinkForms(), _Link(), _snap()
    forms.open_for(A[0])
    draw_through(monkeypatch, _Dropped(dropped=False, escape=False))
    _frame(forms, snap, link)
    drawn = _Hinted()
    draw_through(monkeypatch, drawn)
    _frame(forms, snap, link)

    assert drawn.hint is not None, "the hint was not drawn"
    left, right, height, line = drawn.hint
    # Otherwise this would hold whether or not the hint is wrapped.
    assert imgui.calc_text_size(link_form.NAME_HINT).x > drawn.right - left, "it fits unwrapped"
    assert right <= drawn.right + 0.5, (right, drawn.right)
    assert height > line, "the hint was not wrapped"
