"""
One pane's typeset views of the texts agents wrote, behind the author bar.

``widgets.author_document`` is the draw, and ``decision_view`` holds its views by
decision for the texts it owns. A pane whose agent texts come from no id the
store keeps (a command's reason, a digest's quoted run, a write request's
requester text) holds them here instead: the pane gives a key, the text and the
raw colour and whether it is typeset **this frame**, and this draws the text as
a document where it is and as ``widgets.author`` where it is not, so what the
library cannot draw is still drawn whole and behind the same bar. The pane
asks (``typeset.enabled(Pane.X)``, which a test reads off each pane's source), so
that the switch asked is its own.

One ``AuthorViews`` per pane and never shared between panes: it owns one
``typeset.ViewCache`` (``typeset``'s rule), and a document drawn twice in one
frame under one cache says so. A text's parts are read once and the same tuple
is handed to the view every frame, which is what lets the view compare nothing.

Nothing is pruned by a snapshot, which these panes are not handed here: the
first draw of a frame lets go of every view and text the frame before it did not
draw, so a row that closed costs nothing after one more frame and an ended
command's views do not outlive its row. A pane that draws none of these texts in
a frame draws no call, so what it last held is held until its next one: bounded
by one frame's worth.
"""

from __future__ import annotations

from collections.abc import Hashable

from imgui_bundle import imgui

from ..theme import Color
from . import typeset, widgets


class AuthorViews:
    """The typeset views of one pane's agent texts, keyed by what the pane shows."""

    def __init__(self) -> None:
        self.views = typeset.ViewCache()
        self._parts: dict[Hashable, tuple[str, tuple[typeset.Part, ...]]] = {}
        self._drawn: set[Hashable] = set()
        self._frame: int | None = None

    def draw(
        self, key: Hashable, text: str, colour: Color | None = None, *, typeset_on: bool
    ) -> None:
        """
        ``text`` behind the author bar: a typeset document under ``key`` when
        ``typeset_on`` (the pane is typeset in this frame) and the text has parts,
        else ImGui's text in ``colour`` (``widgets.author``). ``key`` names what is
        shown, and must not be drawn twice in one frame in one pane.
        """
        self._turn()
        if typeset_on:
            parts = self._read(key, text)
            if parts:
                widgets.author_document(self.views, key, parts)
                return
        widgets.author(text, colour)

    def _read(self, key: Hashable, text: str) -> tuple[typeset.Part, ...]:
        """The parts of ``text``, read again only when it is not the text last read."""
        held = self._parts.get(key)
        if held is None or held[0] != text:
            held = (text, widgets.author_parts(text))
            self._parts[key] = held
        self._drawn.add(key)
        return held[1]

    def _turn(self) -> None:
        """On the first draw of a frame, let go of what the last frame did not draw."""
        frame = int(imgui.get_frame_count())
        if frame == self._frame:
            return
        self._frame = frame
        live, self._drawn = self._drawn, set()
        self.views.prune(live)
        for stale in [key for key in self._parts if key not in live]:
            del self._parts[stale]
