"""
Escape in the launcher's task box and the resume form's message box, after
pptmstr reloaded a failed launch's or resume's text into the box while the caret
was in it.

Drawn in real ImGui frames, through each module's own real-frame rig, because the
finding is about what ImGui does with an active box: a reload copies the caller's
text into it and leaves the revert text as it was when the caret entered, and
Escape hands that revert text back. Here the Escape also closes the modal, on the
same frame, so whatever the box handed back is what the draft holds afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from pptmstr.ui.launcher import LauncherState
from pptmstr.ui.resume_form import ResumeForms
from tests.test_launcher import _RealFrames
from tests.test_resume_form import SESSION, _Frames, _open

FIRST = "the first task"


class Launcher:
    """The task box, driven through ``test_launcher._RealFrames``."""

    def __init__(self, real: _RealFrames, state: LauncherState) -> None:
        self.real = real
        self.state = state

    @property
    def text(self) -> str:
        return self.state.task

    @property
    def is_open(self) -> bool:
        return self.state.is_open

    def active(self) -> bool:
        return self.real.task_box_is_focused()

    def type(self, text: str) -> None:
        self.real.type(text)

    def frame(self, count: int) -> None:
        self.real.frame(count)

    def reopen(self) -> None:
        self.state.request_open()
        self.real.frame(3)

    def launch_and_reopen_empty(self) -> None:
        """
        Launched from the box, and the modal opened again with the caret in the
        empty box: where a failure's draft lands.
        """
        self.real.type(FIRST)
        self.real.ctrl_enter()
        assert not self.state.is_open and self.state.task == ""
        self.reopen()

    def give_back(self) -> None:
        self.state.report_failure(self.real.launched[0][1], "no such base ref")
        self.real.frame(3)


class Resume:
    """The message box, driven through ``test_resume_form._Frames``."""

    def __init__(self, frames: _Frames, forms: ResumeForms, work: Path) -> None:
        self.frames = frames
        self.forms = forms
        self.work = work

    @property
    def text(self) -> str:
        return self.forms.forms[SESSION].message

    @property
    def is_open(self) -> bool:
        return self.forms.is_open

    def active(self) -> bool:
        active = imgui.internal.get_active_id()
        return active != 0 and imgui.internal.get_input_text_state(active) is not None

    def type(self, text: str) -> None:
        self.frames.type(text)

    def frame(self, count: int) -> None:
        self.frames.frame(count)

    def reopen(self) -> None:
        _open(self.forms, self.work, last_message=None)
        self.frames.frame(3)

    def launch_and_reopen_empty(self) -> None:
        self.frames.type(FIRST)
        self.frames.click("resume")
        assert not self.forms.is_open and self.text == ""
        self.reopen()

    def give_back(self) -> None:
        assert self.forms.report_failure(SESSION, self.frames.launched[0].draft, "the pool is shut")
        self.frames.frame(4)


Box = Launcher | Resume


@pytest.fixture(params=["launcher", "resume"])
def box(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[Box]:
    if request.param == "launcher":
        state = LauncherState(cwd=str(tmp_path))
        state.request_open()
        with _RealFrames(monkeypatch, state) as real:
            real.frame(3)
            yield Launcher(real, state)
        return
    work = tmp_path / "work"
    work.mkdir()
    own = tmp_path / "own"
    (own / "pptmstr").mkdir(parents=True)
    forms = ResumeForms()
    _open(forms, work, last_message=None)
    with _Frames(monkeypatch, forms, str(own)) as frames:
        frames.frame(3)
        yield Resume(frames, forms, work)


def escape(box: Box) -> None:
    io = imgui.get_io()
    io.add_key_event(imgui.Key.escape, True)
    box.frame(1)
    io.add_key_event(imgui.Key.escape, False)
    box.frame(1)


def test_escape_after_a_reload_into_the_active_box_keeps_the_reloaded_text(box: Box) -> None:
    """
    The box went active empty, so empty is ImGui's revert text. The failed
    draft reloaded since is not the operator's edit to undo.
    """
    box.launch_and_reopen_empty()
    assert box.active(), "the frame sequence this pins: the caret is in the box"
    box.give_back()
    assert box.active() and box.text == FIRST

    escape(box)

    assert not box.is_open, "Escape closes the modal on the same frame"
    assert box.text == FIRST
    box.reopen()
    assert box.text == FIRST


def test_escape_after_a_reload_reverts_only_what_was_typed_after_it(box: Box) -> None:
    box.launch_and_reopen_empty()
    box.give_back()
    box.type(" and more")
    assert box.text == FIRST + " and more"

    escape(box)

    assert box.text == FIRST


def test_a_plain_escape_does_what_it_did_before(box: Box) -> None:
    """
    No reload: ImGui reverts to the text the box held as the caret entered,
    here empty, and the modal closes. Pinned as it is, not as it might be.
    """
    assert box.active()
    box.type("typed")
    assert box.text == "typed"

    escape(box)

    assert not box.is_open
    assert box.text == ""


def test_after_reopening_escape_reverts_to_what_the_box_activated_with(box: Box) -> None:
    """
    The reload's revert lasts only while the box it was made in stays active:
    a box that activates again with the draft already in it takes ImGui's own.
    """
    box.launch_and_reopen_empty()
    box.give_back()
    escape(box)
    box.reopen()
    assert box.active() and box.text == FIRST
    box.type(", again")

    escape(box)

    assert box.text == FIRST
