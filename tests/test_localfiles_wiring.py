"""
The wiring of links to local files: what a view that is handed a context does with a
path in a reply, what the frame may and may not touch, how the roots are made, and what
the operator is asked before anything opens.

``tests/test_localfiles.py`` holds the policy and ``tests/test_localfiles_shell.py`` the
worker; this holds the seams between them and the panes, because a policy nothing calls
is worse than none (STYLE.md, "Test the wiring, not only the unit"). Each test is named
for the hazard it stands against, and the ones that stand on a single check have a pair
that removes the check and shows the hazard goes through.
"""

from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any, TypeVar, cast

import pytest

from pptmstr import app, links, localfiles, settings
from pptmstr import localfiles_shell as shell_module
from pptmstr.bridge import Bridge
from pptmstr.gate.policy import Policy
from pptmstr.localfiles import LinkContext, Mode, Refused
from pptmstr.localfiles_shell import (
    LinkInputs,
    LocalFiles,
    Places,
    Ports,
    Prepared,
    PrepareDone,
    confirm_lines,
    inputs_for,
    resolve,
    roots_for,
    shown,
)
from pptmstr.log import LOG
from pptmstr.model import AgentRecord, AgentState, NodeId, Snapshot
from pptmstr.settings import Settings
from pptmstr.store import Store
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui import transcript_pane, typeset
from pptmstr.ui.typeset import Kind, Part, gate, themes, views
from tests.conftest import draw_through
from tests.test_localfiles_shell import forbidden_system, path_as_is
from tests.test_transcript_pane import ROOT, session, typeset_state
from tests.test_typeset_views import frame as _frame

T = TypeVar("T")


# ---------------------------------------------------------------------------
# A tree to link into, and a worker to ask
# ---------------------------------------------------------------------------


@dataclass
class Site:
    """
    A home directory with a project in it, a sibling project, and a place that is in
    no root. ``launched`` is every argv the opener was handed.
    """

    top: Path
    home: Path
    proj: Path
    sibling: Path
    outside: Path
    copies: Path
    places: Places
    launched: list[list[str]] = field(default_factory=list)

    def write(self, where: Path, name: str, text: str = "# a file\n") -> Path:
        path = where / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def inputs(self, **over: Any) -> LinkInputs:
        base = {
            "base": str(self.proj),
            "unattended": False,
            "fleet": (str(self.proj),),
            "autonomous": (),
            "extra": (),
        }
        return LinkInputs(**{**base, **over})

    def ports(self, **over: Any) -> Ports:
        suffixes = {".md": "text/markdown", ".html": "text/html", ".py": "text/x-python"}
        return Ports(
            **{
                "launch": lambda argv: self.launched.append(list(argv)),
                "xdg_mime": lambda path: suffixes.get(Path(path).suffix, "text/plain"),
                "xdg_default": lambda mime: "viewer.desktop",
                "copy_dir": lambda: str(self.copies),
                **over,
            }
        )

    def files(self, **over: Any) -> LocalFiles:
        made = LocalFiles(self.ports(**over), places=self.places)
        self.made.append(made)
        return made

    made: list[LocalFiles] = field(default_factory=list)


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    home = tmp_path / "home"
    proj = home / "proj"
    sibling = home / "sibling"
    outside = tmp_path / "outside"
    copies = tmp_path / "runtime" / "copies"
    for each in (proj, sibling, outside):
        each.mkdir(parents=True)
    made = Site(
        top=tmp_path,
        home=home,
        proj=proj,
        sibling=sibling,
        outside=outside,
        copies=copies,
        places=Places(
            home=str(home),
            worktrees=str(home / ".pptmstr" / "worktrees"),
            briefs=str(tmp_path / "config" / "briefs"),
            denied=(str(home / ".ssh"),),
        ),
    )
    made.write(proj, "docs/guide.md")
    made.write(proj, "pptmstr/links.py", "x = 1\n")
    made.write(sibling, "notes.md")
    made.write(outside, "secret.md", "# not yours\n")
    yield made
    for opened in made.made:
        opened.close()


def drained(state: app.AppState) -> app.AppState:
    """
    ``state`` after the frame's read of the worker's outcomes, so a wait can end on it.
    """
    app._read_local_links(state)
    return state


def until(found: Callable[[], T], *, timeout: float = 5.0) -> T:
    """
    ``found()`` once it is truthy; a test that waits on the worker fails, and does not
    hang, if it never is.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        answer = found()
        if answer:
            return answer
        time.sleep(0.003)
    raise AssertionError("the worker did not answer in time")


def context_of(files: LocalFiles, inputs: LinkInputs) -> LinkContext:
    made = until(lambda: files.context(inputs))
    assert made is not None
    return made


class Recorder(list[str]):
    def __call__(self, destination: str) -> None:
        self.append(destination)


@dataclass
class Clicks:
    seen: list[tuple[str, LinkContext]] = field(default_factory=list)

    def __call__(self, destination: str, context: LinkContext) -> None:
        self.seen.append((destination, context))


@dataclass
class Spy:
    """
    A ``LocalFiles`` that says what it was asked: what ``request`` was given, by whom.
    """

    files: LocalFiles
    asked: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        real = self.files.request

        def request(destination: str, context: LinkContext) -> bool:
            self.asked.append(destination)
            return real(destination, context)

        self.files.request = request  # type: ignore[method-assign]


@pytest.fixture
def installed(site: Site) -> Iterator[SimpleNamespace]:
    """
    The seam as the app installs it: a global handler (``Recorder``), the shell, and a
    click recorder; and the context of a session working in ``site.proj``.
    """
    files = site.files()
    spy = Spy(files)
    clicks = Clicks()
    handler = Recorder()
    typeset.follow_links(handler, refusal=links.followable)
    typeset.follow_local_links(files, click=clicks)
    context = context_of(files, site.inputs())
    try:
        yield SimpleNamespace(
            files=files, spy=spy, clicks=clicks, handler=handler, context=context, site=site
        )
    finally:
        typeset.follow_local_links(None)


def draw(im: Any, body: Callable[[], object]) -> None:
    def drawn() -> None:
        body()

    _frame(im, drawn)


def targets(view: Any) -> list[str]:
    return [row.target for row in view.links]


def only_view(cache: typeset.ViewCache, key: Any) -> Any:
    (made,) = cache.views(key)
    return made


def document(cache: typeset.ViewCache, source: str, context: LinkContext | None) -> float:
    return typeset.document(cache, "k", (Part(source),), links=context)


# ---------------------------------------------------------------------------
# The reader: which paths become links
# ---------------------------------------------------------------------------

PROSE = "See docs/guide.md:12, and/or v1.2 and 3.14, `pptmstr/links.py` and notes.md here."


def test_a_bare_path_is_a_link_only_once_the_facts_say_it_is_a_file(seam: Any, site: Site) -> None:
    """
    ``and/or`` and ``km/h`` look like paths; a bare token is a link only when the
    worker found a regular file at it (planning record 1.3), and a token nothing is
    known of is text for as long as nothing is. The worker is held at its stat until
    the first draw has read: a draw that asks can be answered before it reads.
    """
    held = threading.Event()

    def stat_path(path: str) -> os.stat_result:
        held.wait(5)
        return os.stat(path)

    files = site.files(stat_path=stat_path)
    spy = Spy(files)
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        context = context_of(files, site.inputs())
        cache = typeset.ViewCache()
        draw(seam, lambda: document(cache, PROSE, context))
        assert targets(only_view(cache, "k")) == []
        held.set()

        def linked() -> list[str]:
            draw(seam, lambda: document(cache, PROSE, context))
            return targets(only_view(cache, "k"))

        both = until(lambda: len(linked()) == 2 and linked())
        assert both == ["docs/guide.md:12", "pptmstr/links.py"]
        asked = set(spy.asked)
        assert {"docs/guide.md:12", "and/or", "pptmstr/links.py", "notes.md"} <= asked
        assert (
            not {"3.14", "or"} & asked
        ), "a number, and a word the path split, are never asked about"
    finally:
        held.set()
        typeset.follow_local_links(None)


def test_a_code_span_that_holds_more_than_a_path_is_not_a_link(
    seam: Any, installed: SimpleNamespace
) -> None:
    source = "Run `pytest docs/guide.md` or read `docs/guide.md`."
    cache = typeset.ViewCache()

    def linked() -> list[str]:
        draw(seam, lambda: document(cache, source, installed.context))
        return targets(only_view(cache, "k"))

    assert until(linked) == ["docs/guide.md"]
    assert "pytest docs/guide.md" not in installed.spy.asked


def test_a_path_inside_a_fence_or_a_link_is_left_as_it_was_written(
    seam: Any, installed: SimpleNamespace
) -> None:
    source = (
        "```\ncat docs/guide.md\n```\n\n"
        "[the docs/guide.md page](https://example.com/p) and [there](pptmstr/links.py)\n"
    )
    cache = typeset.ViewCache()
    for _ in range(40):
        draw(seam, lambda: document(cache, source, installed.context))
        time.sleep(0.003)
    assert targets(only_view(cache, "k")) == ["https://example.com/p", "pptmstr/links.py"]
    assert "docs/guide.md" not in installed.spy.asked


def test_an_explicit_link_to_a_file_that_is_not_there_says_so_in_its_note(
    seam: Any, installed: SimpleNamespace
) -> None:
    """
    The writer made it a link, so it stays one, and the destination written after it
    says what the click will meet. A text that is its own destination is marked too.
    """
    source = (
        "[the guide](docs/guide.md) and [the gone](docs/gone.md) and [docs/gone.md](docs/gone.md)"
    )
    cache = typeset.ViewCache()

    def said() -> str:
        draw(seam, lambda: document(cache, source, installed.context))
        return str(only_view(cache, "k").texts[0])

    text = until(lambda: "not found" in said() and said())
    assert text == (
        "the guide (docs/guide.md) and the gone (docs/gone.md, not found) and "
        "docs/gone.md (docs/gone.md, not found)"
    )
    assert targets(only_view(cache, "k")) == ["docs/guide.md", "docs/gone.md", "docs/gone.md"]


def test_a_file_uri_is_a_link_in_a_view_with_a_context_and_text_in_one_without(
    seam: Any, installed: SimpleNamespace
) -> None:
    """
    markdown-it leaves ``file:`` as text. A view that is one session's words reads it as
    a link, whose click is the local gate's and nowhere else's; a view with no context is
    what it always was.
    """
    uri = f"file://{installed.site.proj}/docs/guide.md"
    source = f"[the guide]({uri})"
    with_context, without = typeset.ViewCache(), typeset.ViewCache()
    draw(seam, lambda: document(with_context, source, installed.context))
    draw(seam, lambda: document(without, source, None))
    assert targets(only_view(with_context, "k")) == [uri]
    assert targets(only_view(without, "k")) == []


@pytest.mark.parametrize(
    "uri", ["javascript:alert(1)", "vbscript:x", "data:text/html,<b>x</b>", "FILE:///etc/passwd"]
)
def test_only_a_file_address_is_let_through_the_readers_link_check_and_only_in_a_context(
    seam: Any, installed: SimpleNamespace, uri: str
) -> None:
    cache = typeset.ViewCache()
    draw(seam, lambda: document(cache, f"[x]({uri})", installed.context))
    if uri.startswith("FILE:"):
        assert targets(only_view(cache, "k")) == [uri]
        assert localfiles.parse(uri) is not None, "claimed, so the gate answers it"
    else:
        assert targets(only_view(cache, "k")) == []


def test_the_reader_check_is_the_librarys_again_once_the_read_is_over(seam: Any) -> None:
    """
    The parser is shared by every read in the process: a ``file:`` link allowed for one
    session's words must not be allowed for the next read, which has no context.
    """
    from imscribe import markdown_rules

    parser = markdown_rules._parser(False, False)
    reading = gate.LocalReading(
        LinkContext(base=None, roots=()), lambda *a: None, lambda *a: False, {}
    )
    theme = themes.document_theme()
    assert gate.read("[x](file:///a.md)", theme, reading).blocks
    assert parser.validateLink("file:///a.md") is False
    assert gate._READING.get() is None


# ---------------------------------------------------------------------------
# A view with no context is what it was
# ---------------------------------------------------------------------------

EVERY_LOCAL_FORM = (
    "[a](docs/guide.md) [b](file:///etc/passwd) [c](~/x.md) [d](/etc/passwd:12) "
    "docs/guide.md pptmstr/links.py:3 `docs/guide.md`"
)


def test_a_view_with_no_context_leaves_every_local_destination_refused(
    seam: Any, installed: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The opt-in: the shell is installed and the files are there, and a view nobody gave a
    context to still treats every local destination as ``links.followable`` does, asks
    the worker about none of them, and makes no link of a bare path.
    """
    cache = typeset.ViewCache()
    for _ in range(3):
        draw(seam, lambda: document(cache, EVERY_LOCAL_FORM, None))
    view = only_view(cache, "k")
    assert isinstance(view.on_link, views._Followed)
    assert view.on_link.handler is installed.handler
    assert view.on_link.hint is None
    assert installed.spy.asked == []
    assert targets(view) == ["docs/guide.md", "~/x.md", "/etc/passwd:12"], (
        "the four written links read as they always did, a file: one stays text, and the "
        "bare and code-span paths are not links"
    )
    for destination in ("docs/guide.md", "file:///etc/passwd", "~/x.md", "/etc/passwd:12"):
        assert links.followable(destination) is not None


def test_a_click_in_a_view_with_no_context_goes_to_the_global_handler_and_not_the_gate(
    seam: Any, installed: SimpleNamespace
) -> None:
    cache = typeset.ViewCache()
    draw(seam, lambda: document(cache, "[a](docs/guide.md)", None))
    view = only_view(cache, "k")
    assert isinstance(view.on_link, views._Followed)
    view.on_link("docs/guide.md")
    assert installed.handler == ["docs/guide.md"] and installed.clicks.seen == []


def test_a_view_with_a_context_asks_the_gate_first_and_the_global_handler_for_the_rest(
    seam: Any, installed: SimpleNamespace
) -> None:
    """
    A destination ``localfiles.parse`` claims -- refused ones too -- is the gate's and never
    reaches ``links.follow``; every other is where every view's goes.
    """
    cache = typeset.ViewCache()
    draw(seam, lambda: document(cache, "[a](docs/guide.md)", installed.context))
    followed = only_view(cache, "k").on_link
    assert isinstance(followed, views._Followed)
    claimed = [
        "docs/guide.md",
        "file:///etc/passwd",
        "file://host/share/x",
        "FILE:///etc/passwd",
        "~/x.md",
        "README.md:12",
        "../outside/secret.md",
        "javascript:12",
    ]
    for destination in claimed:
        followed(destination)
    unclaimed = ["https://example.com/a", "javascript:alert(1)", "vscode://x", "mailto:a@b.c"]
    for destination in unclaimed:
        followed(destination)
    assert [seen for seen, _ in installed.clicks.seen] == claimed
    assert installed.handler == unclaimed
    assert all(context is installed.context for _, context in installed.clicks.seen)
    for destination in unclaimed:
        assert localfiles.parse(destination) is None
    assert links.followable("file:///etc/passwd") is not None, "the backstop is still there"


def test_the_global_handler_is_the_default_the_app_installs_and_the_gate_is_beside_it() -> None:
    """
    Read from ``app.main``'s source, as the start-up orderings are: ``links.follow`` and
    ``links.followable`` stay the process's default, and the gate is installed once after
    them, before the loop.
    """
    import inspect

    main = inspect.getsource(app.main)
    assert "typeset.follow_links(links.follow, refusal=links.followable)" in main
    assert main.count("typeset.follow_local_links(") == 1
    assert main.index("typeset.follow_links(") < main.index("typeset.follow_local_links(")
    assert main.index("typeset.follow_local_links(") < main.index("immapp.run(runner)")
    assert "localfiles_shell.LocalFiles()" in main
    assert "_shut_down" in main and "_close_local_files(state)" in inspect.getsource(app._shut_down)


# ---------------------------------------------------------------------------
# Streams and literal views
# ---------------------------------------------------------------------------


def test_a_stream_never_links_a_bare_path_and_never_asks_about_one(
    seam: Any, installed: SimpleNamespace
) -> None:
    """
    The library reads a stream inside its own calls, where the context cannot be set: a
    half-streamed ``pptmstr/lin`` would be a lookup for nothing. A link the writer made is
    followed and has its tooltip.
    """
    cache = typeset.ViewCache()
    stream = typeset.stream(cache, "s", links=installed.context)
    stream.append("see pptmstr/links.py and [the guide](docs/guide.md) and notes.md\n\n")
    for _ in range(40):
        draw(seam, stream.draw)
        time.sleep(0.003)
    assert targets(stream.view) == ["docs/guide.md"]
    assert installed.spy.asked == []
    assert isinstance(stream.view.on_link, views._Followed)
    assert stream.view.on_link.hint is not None
    stream.view.on_link("docs/guide.md")
    assert [seen for seen, _ in installed.clicks.seen] == ["docs/guide.md"]


def test_a_settled_run_links_the_bare_path_its_stream_did_not(
    seam: Any, installed: SimpleNamespace
) -> None:
    cache = typeset.ViewCache()
    draw(seam, lambda: document(cache, "see pptmstr/links.py\n", installed.context))

    def linked() -> list[str]:
        draw(seam, lambda: document(cache, "see pptmstr/links.py\n", installed.context))
        return targets(only_view(cache, "k"))

    assert until(linked) == ["pptmstr/links.py"]


def test_a_literal_view_never_links_whatever_context_it_was_handed(
    columns_hold: Any, installed: SimpleNamespace
) -> None:
    part = Part("pptmstr/links.py and [x](docs/guide.md) docs/guide.md", Kind.LITERAL)
    assert views.literal_unfit(part) is None
    cache = typeset.ViewCache()
    for _ in range(4):
        draw(
            columns_hold,
            lambda: typeset.document(cache, "k", (part,), literal=True, links=installed.context),
        )
    assert only_view(cache, "k").on_link is None
    assert targets(only_view(cache, "k")) == []
    assert installed.spy.asked == []


# ---------------------------------------------------------------------------
# A view is read again when a fact changes what it would show, and not otherwise
# ---------------------------------------------------------------------------


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """
    Each ``gate.read`` the seam makes, and whether it was given a reading of links.
    """
    seen: list[bool] = []
    real = gate.read

    def spy(source: str, theme: Any, links: Any = None) -> Any:
        seen.append(links is not None)
        return real(source, theme, links)

    monkeypatch.setattr(gate, "read", spy)
    monkeypatch.setattr(views, "_FACTS_EVERY", 0.0)
    return seen


def test_a_view_is_read_again_when_a_missing_file_appears_and_not_otherwise(
    seam: Any, site: Site, reads: list[bool]
) -> None:
    """
    A file named in a reply before it is on disk is the commonest miss (planning record
    4.3): a negative answer is believed for ``NEGATIVE_TTL`` and asked again, and the view
    is read once more when the answer turns positive. The facts' clock is the test's, and
    the worker is held at its stat until the first draw has read, so that draw cannot
    already have been answered.
    """
    clock = [100.0]
    held = threading.Event()

    def stat_path(path: str) -> os.stat_result:
        held.wait(5)
        return os.stat(path)

    files = site.files(now=lambda: clock[0], stat_path=stat_path)
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        context = context_of(files, site.inputs())
        source = "see report.html and [the page](later.md)"
        cache = typeset.ViewCache()
        draw(seam, lambda: document(cache, source, context))
        first = len(reads)
        assert first == 1
        held.set()
        until(
            lambda: files.peek("report.html", context) and files.peek("later.md", context),
        )
        for _ in range(5):
            draw(seam, lambda: document(cache, source, context))
        text = only_view(cache, "k").texts[0]
        assert "(later.md, not found)" in text, "the explicit link is marked, which is a re-read"
        marked = len(reads)
        assert marked == first + 1, "unknown to missing changed what an explicit link shows"
        for _ in range(5):
            draw(seam, lambda: document(cache, source, context))
        assert len(reads) == marked, "an answer that changes nothing shown is not a re-read"

        site.write(site.proj, "report.html", "<p>hi</p>")
        site.write(site.proj, "later.md")
        clock[0] += shell_module.NEGATIVE_TTL + 1

        def appeared() -> bool:
            draw(seam, lambda: document(cache, source, context))
            return "report.html" in targets(only_view(cache, "k"))

        until(appeared)
        assert "(later.md, not found)" not in only_view(cache, "k").texts[0]
        assert targets(only_view(cache, "k")) == ["report.html", "later.md"]
        after = len(reads)
        assert after > marked
        for _ in range(5):
            draw(seam, lambda: document(cache, source, context))
        assert len(reads) == after, "settled again: no further read"
    finally:
        held.set()
        typeset.follow_local_links(None)


def test_an_answer_pushed_out_of_the_map_is_not_a_reason_to_read_again(
    seam: Any, site: Site, reads: list[bool]
) -> None:
    """
    Past ``FACTS_MAX`` the map pushes answers out. A view that read with one keeps what it
    showed and asks again; it does not read, which is what made a long reply flicker and
    the worker churn for ever.
    """
    files = site.files()
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        context = context_of(files, site.inputs())
        cache = typeset.ViewCache()
        source = "see docs/guide.md and [gone](docs/gone.md)"
        draw(seam, lambda: document(cache, source, context))
        until(lambda: files.peek("docs/guide.md", context) and files.peek("docs/gone.md", context))
        for _ in range(3):
            draw(seam, lambda: document(cache, source, context))
        settled = len(reads)
        assert targets(only_view(cache, "k")) == ["docs/guide.md", "docs/gone.md"]
        for destination in ("docs/guide.md", "docs/gone.md"):
            files._facts._entries.pop((context, destination))
        for _ in range(3):
            draw(seam, lambda: document(cache, source, context))
        assert len(reads) == settled, "nothing was read again"
        assert targets(only_view(cache, "k")) == ["docs/guide.md", "docs/gone.md"]
        until(lambda: files.peek("docs/guide.md", context), timeout=5.0)
    finally:
        typeset.follow_local_links(None)


def read_view(seam: Any, cache: typeset.ViewCache, text: str, context: LinkContext) -> None:
    draw(seam, lambda: document(cache, text, context))


def test_the_facts_a_frame_asks_for_are_bounded_across_every_view_it_reads(
    seam: Any, site: Site
) -> None:
    files = site.files()
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    queued: list[object] = []
    real = files._looker.submit

    def submit(key: Any, item: Any) -> None:
        queued.append(item)
        real(key, item)

    files._looker.submit = submit  # type: ignore[method-assign]
    try:
        context = context_of(files, site.inputs())
        files.new_sweep()
        for view in range(3):
            cache = typeset.ViewCache()
            text = " ".join(f"d{view}/f{n}.md" for n in range(shell_module.SWEEP_LIMIT))
            read_view(seam, cache, text, context)
        assert len(queued) == shell_module.SWEEP_LIMIT, "a frame is one sweep"
        files.new_sweep()
        draw(seam, lambda: document(typeset.ViewCache(), "one more x/y.md", context))
        assert len(queued) == shell_module.SWEEP_LIMIT + 1
    finally:
        typeset.follow_local_links(None)


def test_what_a_frames_bound_left_unasked_is_asked_on_the_next_frames_not_after_the_timer(
    seam: Any, site: Site
) -> None:
    files = site.files()
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        context = context_of(files, site.inputs())
        count = shell_module.SWEEP_LIMIT + 40
        text = " ".join(f"d/f{n}.md" for n in range(count))
        cache = typeset.ViewCache()

        def every_one_asked() -> bool:
            files.new_sweep()
            draw(seam, lambda: document(cache, text, context))
            return all(files.peek(f"d/f{n}.md", context) is not None for n in range(count))

        until(every_one_asked, timeout=3.0)
    finally:
        typeset.follow_local_links(None)


def test_a_bare_token_that_stays_missing_is_never_a_reason_to_read_again(
    seam: Any, site: Site, reads: list[bool]
) -> None:
    files = site.files()
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        context = context_of(files, site.inputs())
        cache = typeset.ViewCache()
        draw(seam, lambda: document(cache, "mention nothing/here.md", context))
        until(lambda: files.peek("nothing/here.md", context))
        for _ in range(8):
            draw(seam, lambda: document(cache, "mention nothing/here.md", context))
        assert reads == [True]
    finally:
        typeset.follow_local_links(None)


def test_another_context_is_another_reading_of_the_same_text(
    seam: Any, installed: SimpleNamespace, reads: list[bool]
) -> None:
    """
    One reply is one text; read for another session it is another set of links. The
    same context, held by the pane across frames, is not a re-read.
    """
    other = context_of(installed.files, installed.site.inputs(base=str(installed.site.sibling)))
    source = "see notes.md\n"
    cache = typeset.ViewCache()
    for _ in range(3):
        draw(seam, lambda: document(cache, source, installed.context))
    until(lambda: installed.files.peek("notes.md", installed.context))
    draw(seam, lambda: document(cache, source, installed.context))
    assert targets(only_view(cache, "k")) == []
    held = len(reads)
    draw(seam, lambda: document(cache, source, other))
    assert len(reads) == held + 1

    def linked() -> list[str]:
        draw(seam, lambda: document(cache, source, other))
        return targets(only_view(cache, "k"))

    assert until(linked) == ["notes.md"]


# ---------------------------------------------------------------------------
# What the frame may touch
# ---------------------------------------------------------------------------


def test_the_hover_the_refusal_and_the_reader_rule_touch_no_file_and_no_process(
    seam: Any, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    With ``os.stat``, ``os.open``, ``os.path.realpath`` and ``Popen`` made to raise, the
    tooltip's text, ``_say_a_refusal`` and the ``_local_paths`` rule over a text full of
    paths ask the map and queue what they do not know, and nothing more. The worker's
    own calls are injected, so only the frame's are forbidden.
    """
    real = os.stat(site.proj)
    held = threading.Event()

    def stat_path(path: str) -> os.stat_result:
        held.wait(5)
        return real

    ports = site.ports(realpath=path_as_is, stat_path=stat_path, now=lambda: 0.0)
    files = LocalFiles(ports, places=site.places)
    site.made.append(files)
    context = localfiles.make_context(str(site.proj), [str(site.proj)], path_as_is)
    said: list[str] = []
    paths = " ".join(f"dir{n}/file{n}.md:{n} [x](lnk{n}.md)" for n in range(30))
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        followed = views._local_followed(context)
        assert followed is not None and followed.hint is not None
        view = SimpleNamespace(on_link=followed, hovered_link="docs/guide.md")
        im = SimpleNamespace(set_tooltip=said.append)
        theme = themes.document_theme()
        reading = gate.LocalReading(context, files.peek, files.request, {})
        with forbidden_system(monkeypatch):
            for destination in ("docs/guide.md", "file:///etc/passwd", "~/x.md", "a/b.md:3"):
                files.hover(destination, context)
            views._say_a_refusal(im, view)
            view.hovered_link = "https://example.com"
            views._say_a_refusal(im, view)
            gate.read(paths, theme, reading)
        assert said[0] == "checking…"
        assert len(said) == 1, "an address the gate does not claim is links.followable's: none"
    finally:
        held.set()
        typeset.follow_local_links(None)


def test_a_click_queues_exactly_one_job_and_returns_before_it_runs(seam: Any, site: Site) -> None:
    """
    Through the drawn view: the press on a link calls the gate's click, which is one job
    for the worker, and the frame is on its way before the worker opens anything.
    """
    started, release = threading.Event(), threading.Event()

    def blocking_open(path: str) -> int:
        started.set()
        assert release.wait(5)
        return shell_module._open_fd(path)

    files = site.files(open_fd=blocking_open)
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.local_files = files
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(
        files, click=lambda destination, context: app._click_local_link(state, destination, context)
    )
    try:
        context = context_of(files, site.inputs())
        cache = typeset.ViewCache()
        draw(seam, lambda: document(cache, "[the guide](docs/guide.md)", context))
        view = only_view(cache, "k")
        submitted: list[object] = []
        real = files._worker.submit

        def submit(key: Any, item: Any) -> None:
            submitted.append(item)
            real(key, item)

        files._worker.submit = submit  # type: ignore[method-assign]
        view.on_link("docs/guide.md")
        try:
            assert [type(each).__name__ for each in submitted] == ["_PrepareJob"]
            assert files.drain() == ()
            assert started.wait(5)
            assert site.launched == []
        finally:
            release.set()
        done = until(lambda: files.drain())
        assert [type(each) for each in done] == [PrepareDone]
        assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Prepared)
        assert site.launched == [], "a click prepares; only the modal's Open launches"
    finally:
        typeset.follow_local_links(None)


# ---------------------------------------------------------------------------
# The tooltip
# ---------------------------------------------------------------------------


@pytest.fixture
def tooltips(seam: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    shown_: list[str] = []
    monkeypatch.setattr(seam, "set_tooltip", shown_.append)
    yield shown_
    seam.get_io().add_mouse_pos_event(-1.0, -1.0)
    draw(seam, lambda: None)


def hover(im: Any, body: Callable[[], object], view: Callable[[], Any]) -> None:
    held = view()
    row = held.links[0]
    left, top, right, bottom = held.span_rects(row.block, row.start, row.end)[0]
    ox, oy = held.origin
    im.get_io().add_mouse_pos_event(ox + (left + right) / 2.0, oy + (top + bottom) / 2.0)
    draw(im, body)


def test_the_tooltip_says_checking_then_where_a_path_resolves_to(
    seam: Any, site: Site, tooltips: list[str]
) -> None:
    held = threading.Event()

    def stat_path(path: str) -> os.stat_result:
        held.wait(5)
        return os.stat(path)

    files = site.files(stat_path=stat_path)
    typeset.follow_links(Recorder(), refusal=links.followable)
    typeset.follow_local_links(files, click=Clicks())
    try:
        context = context_of(files, site.inputs())
        cache = typeset.ViewCache()

        def body() -> None:
            document(cache, "[the guide](docs/guide.md)", context)

        draw(seam, body)
        hover(seam, body, lambda: only_view(cache, "k"))
        assert tooltips[0] == "checking…"
        held.set()
        resolved = str((site.proj / "docs" / "guide.md").resolve())

        def settled() -> bool:
            draw(seam, body)
            return tooltips[-1] == f"docs/guide.md -> {resolved}"

        until(settled)
    finally:
        held.set()
        typeset.follow_local_links(None)


@pytest.mark.parametrize(
    ("destination", "said"),
    [
        ("docs/gone.md", "not opened: there is no file at {proj}/docs/gone.md"),
        ("../outside/secret.md", "not opened: the path is outside every root this session's"),
        ("file://host/share/x.md", "not opened: "),
        ("docs", "not opened: "),
    ],
)
def test_the_tooltip_says_why_a_path_will_not_be_opened(
    seam: Any,
    installed: SimpleNamespace,
    tooltips: list[str],
    destination: str,
    said: str,
) -> None:
    cache = typeset.ViewCache()

    def body() -> None:
        document(cache, f"[x]({destination})", installed.context)

    draw(seam, body)
    expected = said.format(proj=installed.site.proj.resolve())

    def settled() -> bool:
        hover(seam, body, lambda: only_view(cache, "k"))
        return tooltips[-1] != "checking…"

    until(settled)
    assert tooltips[-1].startswith(expected)


def test_a_destination_the_gate_does_not_claim_keeps_the_refusal_it_always_had(
    seam: Any, installed: SimpleNamespace, tooltips: list[str]
) -> None:
    cache = typeset.ViewCache()

    def body() -> None:
        document(cache, "[x](vscode://file/x)", installed.context)

    draw(seam, body)
    hover(seam, body, lambda: only_view(cache, "k"))
    assert tooltips == ["not opened: the vscode: scheme is not followed"]


def test_a_hovered_path_holding_a_newline_or_an_override_is_drawn_escaped(
    site: Site,
) -> None:
    link = site.proj / "docs" / "page.html"
    real = site.proj / "docs" / "evil‮name\n.html"
    real.write_text("<p>x</p>", encoding="utf-8")
    link.symlink_to(real)
    files = site.files()
    context = context_of(files, site.inputs())
    assert files.hover("docs/page.html", context) == "checking…"
    said = until(
        lambda: files.hover("docs/page.html", context) != "checking…"
        and files.hover("docs/page.html", context)
    )
    assert isinstance(said, str)
    assert "\n" not in said and "‮" not in said
    assert "\\u{202E}" in said and "\\u{A}" in said


# ---------------------------------------------------------------------------
# The transcript pane hands a context to the session's own words and nothing else
# ---------------------------------------------------------------------------


def test_the_pane_gives_a_context_to_output_and_reasoning_and_to_nothing_else(
    seam: Any, installed: SimpleNamespace
) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.SYSTEM, "> read docs/guide.md and [x](docs/guide.md)\n")
    transcript.append(
        SegmentKind.REASONING, "I will open docs/guide.md and [r](pptmstr/links.py)\n"
    )
    transcript.append(SegmentKind.OUTPUT, "Done: [the guide](docs/guide.md) and pptmstr/links.py\n")
    transcript.append(SegmentKind.TOOL_CALL, "Read(docs/guide.md)\n")
    transcript.append(SegmentKind.TOOL_RESULT, "docs/guide.md [x](docs/guide.md)\n")
    transcript.append(SegmentKind.NOTICE, "pptmstr: see docs/guide.md [x](docs/guide.md)\n")
    transcript.append(SegmentKind.OUTPUT, "And the open run: [the guide](docs/guide.md) notes.md")
    snap = session(transcript)
    state = typeset_state(show_reasoning=True)
    asked: list[NodeId] = []

    def context(record: AgentRecord) -> LinkContext | None:
        asked.append(record.node_id)
        return cast(LinkContext, installed.context)

    def pane() -> None:
        transcript_pane.draw(snap, state, ROOT, link_context=context)

    for _ in range(6):
        draw(seam, pane)
        time.sleep(0.003)
    assert set(asked) == {ROOT}
    feed = state.feeds[ROOT]
    (held,) = feed.generations

    def bare_path_linked() -> bool:
        draw(seam, pane)
        return any(
            str(view.texts[0]).startswith("Done:") and len(targets(view)) == 2
            for view in feed.views.views(held.key)
        )

    until(bare_path_linked)
    kinds = [run.kind for run in held.runs]
    assert SegmentKind.REASONING in kinds and SegmentKind.OUTPUT in kinds
    linked: list[tuple[str, list[str]]] = []
    for view in feed.views.views(held.key):
        linked.append((str(view.texts[0])[:20], targets(view)))
    by_start = {start[:12]: found for start, found in linked}
    # Markdown runs: the explicit link, and the bare path once the facts are in.
    assert by_start["I will open "] == ["docs/guide.md", "pptmstr/links.py"]
    assert by_start["Done: the gu"] == ["docs/guide.md", "pptmstr/links.py"]
    # Every other run is as it was: no link, and no handler to follow one.
    for view in feed.views.views(held.key):
        text = str(view.texts[0])
        if not text.startswith(("I will open", "Done:")):
            assert targets(view) == [], text
            assert view.on_link is None, text
    # The open run is a stream: its written link follows, its bare path is not a link.
    stream = typeset.stream(feed.views, ("open", feed.open.run if feed.open else 0))
    assert targets(stream.view) == ["docs/guide.md"]


def test_the_pane_draws_with_no_link_context_as_it_did(seam: Any) -> None:
    transcript = Transcript()
    transcript.append(SegmentKind.OUTPUT, "Done: [the guide](docs/guide.md)\n")
    transcript.append(SegmentKind.TOOL_CALL, "Read(x)\n")
    snap = session(transcript)
    state = typeset_state()
    typeset.follow_links(Recorder(), refusal=links.followable)
    for _ in range(3):
        draw(seam, lambda: transcript_pane.draw(snap, state, ROOT))
    (held,) = state.feeds[ROOT].generations
    view, *_ = state.feeds[ROOT].views.views(held.key)
    assert isinstance(view.on_link, views._Followed) and view.on_link.hint is None


# ---------------------------------------------------------------------------
# The roots, and the guard
# ---------------------------------------------------------------------------


def record(
    key: str, cwd: str | None, policy: Policy = Policy.STRICT, *, base: str | None = None
) -> AgentRecord:
    return AgentRecord(
        node_id=(key, None),
        parent=None,
        depth=0,
        state=AgentState.THINKING,
        topic="working",
        task="a task",
        model="claude-sonnet-5",
        cwd=cwd,
        session_base=base,
        policy=policy,
    )


def snapshot(*records: AgentRecord) -> Snapshot:
    return Snapshot(
        seq=1,
        nodes=MappingProxyType({r.node_id: r for r in records}),
        order=tuple(r.node_id for r in records),
        needs_you=(),
        any_active=True,
    )


def roots(site: Site, mine: AgentRecord, *others: AgentRecord, extra: tuple[str, ...] = ()) -> Any:
    return roots_for(
        mine,
        snapshot(mine, *others),
        Settings(extra_link_roots=extra),
        places=site.places,
    )


def test_the_roots_of_an_attended_session_are_exactly_the_five_sources_in_order(
    site: Site,
) -> None:
    mine = record("a", str(site.proj))
    sibling = record("b", str(site.sibling))
    twin = record("c", str(site.proj))
    extra = site.write(site.top, "extra/keep.md").parent
    found = roots(site, mine, sibling, twin, extra=(str(extra),))
    assert found.roots == (
        str(site.proj.resolve()),
        str(site.sibling.resolve()),
        str((site.home / ".pptmstr" / "worktrees").resolve()),
        str((site.top / "config" / "briefs").resolve()),
        str(extra.resolve()),
    )
    assert found.unattended_roots == found.roots, "choice 4: same as attended"
    assert found.unattended_regions == ()


@pytest.mark.usefixtures("narrower_treatment")
def test_an_unattended_sessions_roots_are_its_directory_and_the_briefs_when_narrower(
    site: Site,
) -> None:
    mine = record("a", str(site.proj))
    sibling = record("b", str(site.sibling))
    found = roots(site, mine, sibling)
    assert found.unattended_roots == (
        str(site.proj.resolve()),
        str((site.top / "config" / "briefs").resolve()),
    )
    assert found.roots != found.unattended_roots


def test_an_autonomous_sessions_links_open_under_the_attended_roots_as_originals(
    site: Site,
) -> None:
    loose = record("a", str(site.proj), Policy.AUTONOMOUS)
    watched = record("b", str(site.sibling))
    inputs = inputs_for(loose, snapshot(loose, watched), Settings())
    assert inputs.unattended is True and inputs.autonomous == (str(site.proj),)
    files = site.files()
    context = context_of(files, inputs)
    assert context.unattended is True and context.unattended_roots == context.roots
    assert str(site.sibling.resolve()) in context.unattended_roots
    site.write(site.proj, "docs/page.html", "<script>1</script>")
    for destination, resolved in (
        ("../sibling/notes.md", site.sibling / "notes.md"),
        ("docs/guide.md", site.proj / "docs" / "guide.md"),
        ("docs/page.html", site.proj / "docs" / "page.html"),
    ):
        files.click(destination, context)
        done = until(lambda: files.drain())
        assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Prepared)
        assert done[0].result.mode is Mode.ORIGINAL, destination
        assert done[0].result.launch_path == str(resolved.resolve())
        assert done[0].result.unattended is True


@pytest.mark.usefixtures("narrower_treatment")
def test_an_autonomous_sessions_links_are_narrower_when_the_constants_say_so(site: Site) -> None:
    loose = record("a", str(site.proj), Policy.AUTONOMOUS)
    watched = record("b", str(site.sibling))
    inputs = inputs_for(loose, snapshot(loose, watched), Settings())
    files = site.files()
    context = context_of(files, inputs)
    site.write(site.proj, "docs/page.html", "<script>1</script>")
    for destination, why in (
        ("../sibling/notes.md", "outside"),
        ("docs/page.html", "not opened in a browser"),
    ):
        files.click(destination, context)
        done = until(lambda: files.drain())
        assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Refused)
        assert why in done[0].result.reason, destination
    files.click("docs/guide.md", context)
    done = until(lambda: files.drain())
    assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Prepared)
    assert done[0].result.mode is Mode.COPY


def test_the_session_base_is_the_directory_when_it_is_recorded(site: Site) -> None:
    mine = record("a", ".", base=str(site.sibling))
    assert roots(site, mine).roots[0] == str(site.sibling.resolve())


def test_an_autonomous_sessions_directory_is_a_region_and_its_own_links_are_unattended(
    site: Site,
) -> None:
    watched = record("a", str(site.proj))
    loose = record("b", str(site.sibling), Policy.AUTONOMOUS)
    found = roots(site, watched, loose)
    assert found.unattended_regions == (str(site.sibling.resolve()),)
    assert inputs_for(watched, snapshot(watched, loose), Settings()).unattended is False
    assert inputs_for(loose, snapshot(watched, loose), Settings()).unattended is True


def test_a_session_nothing_is_said_of_reads_unattended_and_its_directory_is_no_region(
    site: Site,
) -> None:
    watched = record("a", str(site.proj))
    recalled = dataclasses.replace(
        record("r", str(site.sibling)),
        recalled=SimpleNamespace(policy=None),  # type: ignore[arg-type]
    )
    assert recalled.granted_policy is None
    fleet = snapshot(watched, recalled)
    assert inputs_for(recalled, fleet, Settings()).unattended is True
    assert roots(site, watched, recalled).unattended_regions == ()


def test_a_session_that_ran_autonomous_stays_unattended_after_the_brake(site: Site) -> None:
    """
    The brake narrows the rung the record holds, and the words and files made under
    AUTONOMOUS are no more watched for it: its links keep the unattended treatment and
    its directory stays a region for everyone else's.
    """
    other = record("o", str(site.sibling))
    loose = record("b", str(site.proj), Policy.AUTONOMOUS)
    seen = shell_module.Rungs().after(snapshot(other, loose))
    braked = record("b", str(site.proj), Policy.STRICT)
    fleet = snapshot(other, braked)
    assert inputs_for(braked, fleet, Settings()).unattended is False, "no memory: attended"
    inputs = inputs_for(braked, fleet, Settings(), seen)
    assert inputs.unattended is True
    assert inputs.autonomous == (str(site.proj),)
    assert inputs_for(other, fleet, Settings(), seen).unattended is False
    found = roots_for(braked, fleet, Settings(), places=site.places, seen=seen)
    assert found.unattended_regions == (str(site.proj.resolve()),)
    assert inputs_for(other, fleet, Settings(), seen).autonomous == (str(site.proj),)


def test_the_app_remembers_a_session_that_was_autonomous_through_a_restart(
    site: Site, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from tests.test_restart_as import _state

    state, session, launches = _state(monkeypatch, tmp_path, Policy.AUTONOMOUS)
    sid = session.session_id
    assert state.link_rungs.autonomous == frozenset()
    app._restart_as(state, (sid, None), Policy.STRICT)
    assert launches.calls, "the restart was asked for"
    assert state.link_rungs.autonomous == frozenset({sid})
    assert state.link_rungs.unattended == frozenset({sid})


def test_a_frame_notes_every_session_it_sees_unattended_and_forgets_none(site: Site) -> None:
    loose = record("b", str(site.sibling), Policy.AUTONOMOUS)
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.local_files = site.files()
    state.frame_snap = snapshot(loose)
    app._read_local_links(state)
    assert state.link_rungs.autonomous == frozenset({"b"})
    first = state.link_rungs
    braked = record("b", str(site.sibling), Policy.STRICT)
    state.frame_snap = snapshot(braked)
    app._read_local_links(state)
    assert state.link_rungs is first, "nothing added, nothing changed"
    assert app._link_context(state, braked) is None
    context = until(lambda: app._link_context(state, braked))
    assert context is not None and context.unattended is True


def test_a_session_taken_off_autonomous_in_the_frame_that_drew_its_links_is_read_again(
    site: Site,
) -> None:
    mine = record("a", str(site.proj))
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.local_files = site.files()
    state.frame_snap = snapshot(mine)
    attended = until(lambda: app._link_context(state, mine))
    assert attended is not None and attended.unattended is False
    state.link_rungs = state.link_rungs.having_run_autonomous("a")

    def another() -> LinkContext | None:
        found = app._link_context(state, mine)
        return None if found is attended else found

    after = until(another)
    assert after is not None and after.unattended is True


def wide_cwds(site: Site) -> list[tuple[str, str]]:
    link = site.top / "home-link"
    link.symlink_to(site.home)
    return [
        ("root", "/"),
        ("home", str(site.home)),
        ("an ancestor of the home", str(site.top)),
        ("the home's parent", str(site.home.parent)),
        ("the home, trailing slash", str(site.home) + "/"),
        ("the home, dotted", str(site.home) + "/."),
        ("the home, as a symlink", str(link)),
        ("the home, round about", str(site.proj / "..")),
    ]


def test_a_session_started_in_the_home_or_above_it_is_no_root_for_anyone(site: Site) -> None:
    """
    One session started in ``~`` would otherwise turn option B into option C for every
    session (planning record 3.4): the guard is on the resolved directory, so it does not
    depend on how it is spelled, and it holds for the session's own links and for the
    fleet's.
    """
    for what, cwd in wide_cwds(site):
        wide = record("w", cwd)
        mine = record("a", str(site.proj))
        for found in (roots(site, wide), roots(site, mine, wide), roots(site, wide, mine)):
            assert str(site.home.resolve()) not in found.roots, what
            assert "/" not in found.roots, what
            assert str(site.top.resolve()) not in found.roots, what
        assert roots(site, mine, wide).roots[0] == str(site.proj.resolve()), what
        loose = record("w", cwd, Policy.AUTONOMOUS)
        assert roots(site, mine, loose).unattended_regions == (), what
        narrow = roots_for(
            wide,
            snapshot(wide, mine),
            Settings(),
            places=site.places,
        )
        assert narrow.unattended_roots == narrow.roots, what
        assert str(site.home.resolve()) not in narrow.unattended_roots, what
        assert "/" not in narrow.unattended_roots, what


def test_a_root_swapped_to_a_symlink_to_slash_between_the_guard_and_the_context_is_no_root(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``_admitted`` guards a root's first resolution; the context keeps that resolution and
    does not ask the resolver again, whose second answer for the root is ``/``.
    """
    mine = record("a", str(site.proj), Policy.AUTONOMOUS)
    inputs = inputs_for(mine, snapshot(mine), Settings())
    guarded = shell_module._roots
    swapped = False

    def guard_then_swap(*args: Any) -> Any:
        nonlocal swapped
        found = guarded(*args)
        swapped = True
        return found

    def realpath(path: str, within: tuple[str, ...] | None = None) -> str | None:
        return (
            "/" if swapped and path.startswith(str(site.proj.resolve())) else resolve(path, within)
        )

    monkeypatch.setattr(shell_module, "_roots", guard_then_swap)
    made = shell_module._context_of(inputs, site.places, realpath)
    assert swapped
    assert made.roots[0] == str(site.proj.resolve())
    assert "/" not in made.roots and "/" not in made.unattended_roots
    assert made.unattended_regions == (str(site.proj.resolve()),)


def test_a_directory_under_the_home_is_a_root(site: Site) -> None:
    found = roots(site, record("a", str(site.proj / "docs")))
    assert str((site.proj / "docs").resolve()) in found.roots


def test_the_home_is_recognised_however_the_places_spell_it(site: Site) -> None:
    link = site.top / "home-link"
    link.symlink_to(site.home)
    for spelling in (str(site.home) + "/", str(site.home) + "/.", str(link)):
        places = dataclasses.replace(site.places, home=spelling)
        found = roots_for(
            record("a", str(site.home)),
            snapshot(record("a", str(site.home))),
            Settings(),
            places=places,
        )
        assert str(site.home.resolve()) not in found.roots, spelling


def test_a_path_under_the_home_is_refused_when_a_session_started_in_the_home(site: Site) -> None:
    """
    B did not silently become C: ``~/Source`` is no root because a session was started
    in ``~``, and a project the fleet really works in still is.
    """
    source = site.home / "Source"
    site.write(source, "x.md")
    wide = record("w", str(site.home))
    mine = record("a", str(site.proj))
    files = site.files()
    inputs = inputs_for(mine, snapshot(mine, wide), Settings())
    context = context_of(files, inputs)
    ref = localfiles.parse("~/Source/x.md")
    assert isinstance(ref, localfiles.LocalRef)
    refused = localfiles.place(ref, context, resolve)
    assert isinstance(refused, Refused) and "outside every root" in refused.reason
    ok = localfiles.parse("~/proj/docs/guide.md")
    assert isinstance(ok, localfiles.LocalRef)
    assert isinstance(localfiles.place(ok, context, resolve), localfiles.Placed)


def test_an_extra_root_that_is_wide_is_refused_and_logged_and_the_others_still_apply(
    site: Site,
) -> None:
    keep = site.top / "keep"
    keep.mkdir()
    under = site.home / "Source"
    under.mkdir()
    link = site.top / "home-link"
    link.symlink_to(site.home)
    mark = len(LOG.snapshot()[0])
    found = roots(
        site,
        record("a", str(site.proj)),
        extra=("/", str(site.home), str(link), "~", str(keep), str(under), "~/Source", "relative"),
    )
    said = [
        (entry.level.name, entry.source, entry.text)
        for entry in LOG.snapshot()[0][mark:]
        if entry.source == "link"
    ]
    assert str(keep.resolve()) in found.roots and str(under.resolve()) in found.roots
    assert "/" not in found.roots and str(site.home.resolve()) not in found.roots
    assert found.roots.count(str(under.resolve())) == 1, "an entry spelled twice is one root"
    wide = [text for level, _, text in said if "home folder, or above it" in text]
    assert len(wide) == 4, said
    for spelling, times in (("'/'", 1), (repr(str(site.home)), 2), (repr(str(link)), 1)):
        said_so = [t for t in wide if f"extra_link_roots entry {spelling} is not a root" in t]
        assert len(said_so) == times, (spelling, said)
    assert all(level == "WARN" for level, _, text in said if "extra_link_roots" in text)
    assert any("extra_link_roots entry 'relative' is not a root" in text for _, _, text in said)


def test_the_guard_is_what_keeps_the_home_out_of_the_roots(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The pair of the tests above: with the guard removed the home is a root, so they stand
    on it.
    """
    wide = record("w", str(site.home))
    assert str(site.home.resolve()) not in roots(site, wide).roots
    monkeypatch.setattr(shell_module, "_too_wide", lambda resolved, home: False)
    assert str(site.home.resolve()) in roots(site, wide).roots
    assert "/" in roots(site, wide, extra=("/",)).roots


def test_a_context_is_made_on_the_worker_and_the_frame_is_told_nothing_until_it_is(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    ``realpath`` is filesystem work: the first asking answers None and queues one job, a
    later one has the context, and the same inputs are one context object.
    """
    mine = record("a", str(site.proj))
    inputs = inputs_for(mine, snapshot(mine), Settings())
    gate_ = threading.Event()
    calls: list[str] = []

    def slow(path: str, roots: tuple[str, ...] | None) -> str | None:
        calls.append(threading.current_thread().name)
        assert gate_.wait(5)
        return resolve(path, roots)

    files = site.files(realpath=slow)
    with forbidden_system(monkeypatch):
        assert files.context(inputs) is None
        assert files.context(inputs) is None
        assert files._worker.outstanding == 1
    gate_.set()
    first = context_of(files, inputs)
    assert files.context(inputs) is first
    assert set(calls) == {"localfiles"}, "never on the frame's thread"
    assert first.base == str(site.proj.resolve())
    assert first.roots[0] == str(site.proj.resolve())
    assert first.home == str(site.home.resolve())
    assert first.denied == (str(site.home / ".ssh"),)


def test_a_context_that_cannot_be_made_is_none_and_is_not_asked_for_again(site: Site) -> None:
    def broken(path: str, roots: tuple[str, ...] | None) -> str | None:
        raise RuntimeError("the disk is gone")

    files = site.files(realpath=broken)
    inputs = site.inputs()
    files.context(inputs)
    until(lambda: files._worker.outstanding == 0)
    assert files.context(inputs) is None
    assert files._worker.outstanding == 0, "no job each frame for ever"


def test_the_context_the_pane_is_given_is_made_once_per_snapshot(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = record("a", str(site.proj))
    snap = snapshot(mine)
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    state.local_files = site.files()
    state.frame_snap = snap
    built: list[str] = []
    real = shell_module.inputs_for

    def counting(*args: Any) -> LinkInputs:
        built.append("made")
        return real(*args)

    monkeypatch.setattr(shell_module, "inputs_for", counting)
    context = until(lambda: app._link_context(state, mine))
    for _ in range(5):
        assert app._link_context(state, mine) is context
    assert built == ["made"]
    state.frame_snap = snapshot(mine)
    assert app._link_context(state, mine) is context, "equal inputs are the same context"
    assert built == ["made", "made"]
    state.settings = dataclasses.replace(state.settings, extra_link_roots=(str(site.sibling),))
    other = until(
        lambda: app._link_context(state, mine) is not context and app._link_context(state, mine)
    )
    assert isinstance(other, LinkContext)
    assert str(site.sibling.resolve()) in other.roots
    assert (
        app._link_context(app.AppState(store=Store(), bridge=Bridge(), settings=Settings()), mine)
        is None
    )


# ---------------------------------------------------------------------------
# The setting
# ---------------------------------------------------------------------------


def test_extra_link_roots_default_to_none_and_are_read_as_written(tmp_path: Path) -> None:
    assert Settings().extra_link_roots == ()
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {"extra_link_roots": ["/srv/docs", "~/notes", "/srv/docs", "relative", 7, "/a\u0000b"]}
        ),
        encoding="utf-8",
    )
    assert settings.load(path).extra_link_roots == ("/srv/docs", "~/notes")
    path.write_text(json.dumps({"extra_link_roots": "/srv/docs"}), encoding="utf-8")
    assert settings.load(path).extra_link_roots == ()


def test_extra_link_roots_survive_a_save_and_are_a_hand_edit_in_the_dialog(
    tmp_path: Path,
) -> None:
    from pptmstr.ui import settings_dialog as dialog

    path = tmp_path / "settings.json"
    kept = Settings(extra_link_roots=("/srv/docs",))
    assert settings.save(kept, path, unread=None) is None
    assert json.loads(path.read_text())["extra_link_roots"] == ["/srv/docs"]
    assert settings.load(path).extra_link_roots == ("/srv/docs",)
    assert "extra_link_roots" in dialog.READ_ONLY
    assert dialog.changed(kept, dialog.FieldSet("extra_link_roots", ())) == kept
    for section in dialog.SECTIONS:
        assert dialog.changed(kept, dialog.Restored(section)) == kept
    model = dialog.build(kept, dialog.Facts(path="/cfg/settings.json"))
    assert "/srv/docs" in model.link_roots_note
    assert "edit extra_link_roots in /cfg/settings.json" in model.link_roots_note


# ---------------------------------------------------------------------------
# What the operator is shown, and asked
# ---------------------------------------------------------------------------


def prepared_for(site: Site, destination: str, **over: Any) -> tuple[LocalFiles, Prepared]:
    files = site.files(**over)
    context = context_of(files, site.inputs())
    files.click(destination, context)
    done = until(lambda: files.drain())
    assert isinstance(done[0], PrepareDone), done
    assert isinstance(done[0].result, Prepared), done[0].result
    return files, done[0].result


def test_the_modal_says_where_it_opens_what_it_is_and_what_opens_it(site: Site) -> None:
    _, ready = prepared_for(site, "docs/guide.md:12")
    lines = dict(confirm_lines(ready))
    assert lines["opens"] == str((site.proj / "docs" / "guide.md").resolve())
    assert lines["written as"] == "docs/guide.md:12"
    assert (lines["kind"], lines["type"], lines["opened by"]) == (
        "Markdown",
        "text/markdown",
        "viewer.desktop",
    )
    assert lines["given"].startswith(Mode.ORIGINAL.value)
    assert "page" not in lines and "copy" not in lines


@pytest.fixture
def narrower_treatment(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    What choice 4 provisionally set before the operator answered "Same as attended": a
    page refused for an unattended session, a copy of a page or of text from an unattended
    session, a copy of either in a region (``REGION_COPY``), and narrower roots. Each is a
    constant, and this puts each back.
    """
    monkeypatch.setattr(localfiles, "HTML_UNATTENDED", localfiles.HtmlRoute.REFUSED)
    monkeypatch.setattr(localfiles, "HTML_COPY_WHEN_UNATTENDED", True)
    monkeypatch.setattr(localfiles, "TEXT_COPY_WHEN_UNATTENDED", True)
    monkeypatch.setattr(localfiles, "REGION_COPY", True)
    monkeypatch.setattr(localfiles, "UNATTENDED_ROOTS_NARROWER", True)


@pytest.fixture
def html_as_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    An attended session's page as a copy with scripts blocked, the route that
    ``HTML_ATTENDED`` can be set back to. These tests are about what a copy is, and a page
    is the one kind a copy is made differently for.
    """
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)


@pytest.mark.usefixtures("html_as_copy")
def test_a_page_is_a_copy_whose_scripts_are_blocked_and_the_modal_says_so(site: Site) -> None:
    site.write(site.proj, "docs/page.html", "<p>hi</p>")
    _, ready = prepared_for(site, "docs/page.html")
    lines = dict(confirm_lines(ready))
    assert ready.mode is Mode.COPY
    assert lines["page"] == (
        "scripts blocked in this copy; links in the page can still open other pages"
    )
    assert lines["given"] == f"{Mode.COPY.value}: edits go nowhere"
    assert lines["copy"] == ready.launch_path
    assert lines["opens"] == str((site.proj / "docs" / "page.html").resolve())


def test_a_page_is_the_original_and_the_modal_says_its_scripts_will_run(site: Site) -> None:
    site.write(site.proj, "docs/page.html", "<script>1</script><p>hi</p>")
    _, ready = prepared_for(site, "docs/page.html")
    lines = dict(confirm_lines(ready))
    resolved = str((site.proj / "docs" / "page.html").resolve())
    assert ready.mode is Mode.ORIGINAL and ready.scripts_blocked is False
    assert lines["page"] == (
        "opens the original; its scripts will run in your browser, with your network"
    )
    assert lines["opens"] == resolved and "copy" not in lines
    assert lines["given"].startswith(Mode.ORIGINAL.value)


def test_a_page_is_opened_by_open_only_and_cancel_launches_nothing(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.write(site.proj, "docs/page.html", "<script>1</script><p>hi</p>")
    resolved = str((site.proj / "docs" / "page.html").resolve())
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    draw = lambda: app._draw_link_prompt(state)  # noqa: E731
    app._click_local_link(state, "docs/page.html", context)
    until(lambda: drained(state).link_prompts)
    with Prompt(monkeypatch) as prompt:
        prompt.frame(draw, 3)
        assert "opens the original; its scripts will run in your browser, with your network" in (
            prompt.said
        )
        assert resolved in prompt.said
        assert site.launched == []
        prompt.click(draw, "Cancel")
    assert state.link_prompts == [] and files._worker.outstanding == 0
    assert files.drain() == () and site.launched == []
    app._click_local_link(state, "docs/page.html", context)
    until(lambda: drained(state).link_prompts)
    with Prompt(monkeypatch) as prompt:
        prompt.frame(draw, 3)
        state.frame_now += app._LINK_PROMPT_GRACE + 0.1
        prompt.frame(draw, 2)
        assert site.launched == []
        prompt.click(draw, "Open")
        until(lambda: files.drain())
    assert site.launched == [["xdg-open", resolved]]


def test_a_type_with_no_registered_handler_is_refused_before_the_modal(site: Site) -> None:
    files = site.files(xdg_default=lambda mime: "")
    context = context_of(files, site.inputs())
    files.click("docs/guide.md", context)
    done = until(lambda: files.drain())
    assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Refused)
    assert done[0].result.reason == (
        "no handler is registered for text/markdown; xdg-open would fall back to a program"
        " it cannot name"
    )


def test_the_modal_still_says_so_when_it_is_handed_a_handler_that_is_not_named(site: Site) -> None:
    _, ready = prepared_for(site, "docs/guide.md")
    unnamed = dataclasses.replace(ready, handler="")
    assert dict(confirm_lines(unnamed))["opened by"] == "an unknown handler"


@pytest.mark.usefixtures("html_as_copy")
def test_a_resolved_path_the_file_system_made_is_never_drawn_as_it_is(site: Site) -> None:
    """
    A symlink's target can hold a newline or an override the written text did not; the
    modal is where the operator decides, so each is spelled out.
    """
    real = site.proj / "docs" / "evil‮name\n.html"
    real.write_text("<p>x</p>", encoding="utf-8")
    (site.proj / "docs" / "page.html").symlink_to(real)
    _, ready = prepared_for(site, "docs/page.html")
    assert "\n" in ready.resolved and "‮" in ready.resolved
    for label, text in confirm_lines(ready):
        assert "\n" not in text and "‮" not in text, label
    assert dict(confirm_lines(ready))["opens"].endswith("evil\\u{202E}name\\u{A}.html")
    assert shown("a b\tc\x00d\ud800") == "a b\\u{9}c\\u{0}d\\u{D800}"
    assert shown("résumé  x") == "résumé \\u{A0}x"


class Prompt:
    """
    An ImGui context to draw the confirm modal in, and what it said and offered.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.said: list[str] = []
        self.buttons: dict[str, tuple[float, float]] = {}
        self.clipboard: list[str] = []

    def __enter__(self) -> Prompt:
        from imgui_bundle import imgui

        self.library = imgui
        self.context = imgui.create_context()
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1280.0, 900.0)
        io.delta_time = 1.0 / 60.0
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        # What the app runs with: hello_imgui turns keyboard navigation on and ``main``
        # does not turn it off.
        io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
        io.set_ini_filename("")
        io.add_focus_event(True)
        self.io = io
        outer = self

        class Recording:
            def __getattr__(self, name: str) -> object:
                return getattr(imgui, name)

            @staticmethod
            def text_unformatted(text: str) -> None:
                outer.said.append(text)
                imgui.text_unformatted(text)

            @staticmethod
            def text_disabled(text: str) -> None:
                outer.said.append(text)
                imgui.text_disabled(text)

            @staticmethod
            def set_clipboard_text(text: str) -> None:
                outer.clipboard.append(text)

            @staticmethod
            def button(label: str) -> bool:
                pressed = imgui.button(label)
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                outer.buttons[label] = ((low.x + high.x) / 2.0, (low.y + high.y) / 2.0)
                return bool(pressed)

        draw_through(self.monkeypatch, Recording())
        return self

    def __exit__(self, *exc: object) -> None:
        self.library.destroy_context(self.context)

    def frame(self, draw: Callable[[], object], count: int = 1) -> None:
        for _ in range(count):
            self.said.clear()
            self.buttons.clear()
            self.library.new_frame()
            draw()
            self.library.end_frame()

    def click(self, draw: Callable[[], object], label: str) -> None:
        self.io.add_mouse_pos_event(*self.buttons[label])
        self.frame(draw)
        self.io.add_mouse_button_event(0, True)
        self.frame(draw)
        self.io.add_mouse_button_event(0, False)
        self.frame(draw, 2)


def app_state(site: Site, **over: Any) -> tuple[app.AppState, LocalFiles]:
    state = app.AppState(store=Store(), bridge=Bridge(), settings=Settings())
    files = site.files(**over)
    state.local_files = files
    return state, files


def test_a_prepared_file_waits_for_the_operator_and_nothing_is_launched_before_open(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    assert site.launched == []
    resolved = str((site.proj / "docs" / "guide.md").resolve())
    with Prompt(monkeypatch) as prompt:
        prompt.frame(lambda: app._draw_link_prompt(state), 3)
        assert resolved in prompt.said and "text/markdown" in prompt.said
        assert {"Open", "Copy path", "Cancel"} <= set(prompt.buttons)
        assert site.launched == [] and files._worker.outstanding == 0
        state.frame_now += app._LINK_PROMPT_GRACE + 0.1
        prompt.frame(lambda: app._draw_link_prompt(state), 2)
        prompt.click(lambda: app._draw_link_prompt(state), "Open")
        done = until(lambda: files.drain())
        assert [type(each).__name__ for each in done] == ["LaunchDone"]
    assert site.launched == [["xdg-open", resolved]] or site.launched[0][1] == resolved
    assert state.link_prompts == [] and state.link_prompt_frames == 0


def test_cancel_and_escape_launch_nothing(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    from imgui_bundle import imgui

    state, files = app_state(site)
    context = context_of(files, site.inputs())
    for how in ("Cancel", "Escape"):
        app._click_local_link(state, "docs/guide.md", context)
        until(lambda: drained(state).link_prompts)

        def draw() -> None:
            app._draw_link_prompt(state)

        with Prompt(monkeypatch) as prompt:
            prompt.frame(draw, 3)
            assert state.link_prompt_frames > 0
            if how == "Cancel":
                prompt.click(draw, "Cancel")
            else:
                prompt.io.add_key_event(imgui.Key.escape, True)
                prompt.frame(draw)
                prompt.io.add_key_event(imgui.Key.escape, False)
                prompt.frame(draw, 2)
        assert state.link_prompts == [], how
        assert state.link_prompt_frames == 0, how
        assert files._worker.outstanding == 0, how
        assert files.drain() == ()
        assert site.launched == [], how


@pytest.mark.parametrize("key_name", ["enter", "keypad_enter", "space"])
def test_a_key_does_not_open_the_file_with_keyboard_navigation_on(
    site: Site, monkeypatch: pytest.MonkeyPatch, key_name: str
) -> None:
    from imgui_bundle import imgui

    key = getattr(imgui.Key, key_name)
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    with Prompt(monkeypatch) as prompt:
        assert prompt.io.config_flags & imgui.ConfigFlags_.nav_enable_keyboard
        draw = lambda: app._draw_link_prompt(state)  # noqa: E731
        prompt.frame(draw, 3)
        for press in (key, imgui.Key.down_arrow, imgui.Key.tab, key):
            prompt.io.add_key_event(press, True)
            prompt.frame(draw, 2)
            prompt.io.add_key_event(press, False)
            prompt.frame(draw, 2)
        assert len(state.link_prompts) == 1 and state.link_prompt_frames > 0
    assert site.launched == [] and files._worker.outstanding == 0
    assert files.drain() == ()


def test_a_click_on_open_in_the_first_moments_of_the_modal_answers_nothing(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The second click of a double-click on the link lands where Open is by the time the
    worker has answered. It is not an answer to a question not yet read.
    """
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    state.frame_now = 100.0
    with Prompt(monkeypatch) as prompt:
        draw = lambda: app._draw_link_prompt(state)  # noqa: E731
        prompt.frame(draw, 3)
        prompt.click(draw, "Open")
        assert len(state.link_prompts) == 1 and files._worker.outstanding == 0
        state.frame_now += app._LINK_PROMPT_GRACE - 0.05
        prompt.click(draw, "Open")
        assert len(state.link_prompts) == 1 and files._worker.outstanding == 0
        assert site.launched == []
        state.frame_now += 0.1
        prompt.frame(draw, 2)
        prompt.click(draw, "Open")
        assert state.link_prompts == []
        assert [type(each).__name__ for each in until(lambda: files.drain())] == ["LaunchDone"]


def test_a_mouse_still_down_when_the_grace_ends_does_not_arm_open(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    state.frame_now = 100.0
    with Prompt(monkeypatch) as prompt:
        draw = lambda: app._draw_link_prompt(state)  # noqa: E731
        prompt.frame(draw, 3)
        state.frame_now += app._LINK_PROMPT_GRACE + 0.1
        prompt.io.add_mouse_pos_event(*prompt.buttons["Open"])
        prompt.io.add_mouse_button_event(0, True)
        prompt.frame(draw, 2)
        assert state.link_prompt_armed is False
        prompt.io.add_mouse_button_event(0, False)
        prompt.frame(draw, 2)
        assert len(state.link_prompts) == 1, "a press that began before it was armed"
        assert state.link_prompt_armed is True
    assert files._worker.outstanding == 0 and site.launched == []


def test_the_prompt_waits_for_another_modal_and_the_notice_waits_for_the_prompt(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A popup opened at the root closes the one already up: neither opens over the other,
    and a refusal that arrives while the prompt is up is read after it.
    """
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    state.not_done.append("not removed from the fleet: a process is still attached to it")

    def draw() -> None:
        app._draw_link_prompt(state)
        app._draw_not_done(state)

    with Prompt(monkeypatch) as prompt:
        prompt.frame(draw, 4)
        assert state.link_prompt_frames == 0, "a notice is up, so the prompt waits"
        prompt.click(draw, "ok")
        assert state.not_done == []
        prompt.frame(draw, 3)
        assert state.link_prompt_frames > 0
        state.not_done.append("the gate was not moved to autonomous: no containment")
        prompt.frame(draw, 4)
        assert state.not_done_frames == 0, "the notice waits while the prompt is up"
        assert app._form_up(state)
        prompt.click(draw, "Cancel")
        prompt.frame(draw, 3)
        assert state.not_done_frames > 0 and state.link_prompts == []
    assert site.launched == []


def test_the_prompt_is_not_up_when_a_form_is_up(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    state.launcher.is_open = True
    with Prompt(monkeypatch) as prompt:
        prompt.frame(lambda: app._draw_link_prompt(state), 4)
        assert state.link_prompt_frames == 0 and prompt.said == []
        state.launcher.is_open = False
        prompt.frame(lambda: app._draw_link_prompt(state), 3)
        assert state.link_prompt_frames > 0


@pytest.mark.usefixtures("html_as_copy")
def test_copy_path_puts_the_escaped_path_on_the_clipboard_and_leaves_the_prompt_up(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = site.proj / "docs" / "evil‮name\n.html"
    real.write_text("<p>x</p>", encoding="utf-8")
    (site.proj / "docs" / "page.html").symlink_to(real)
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/page.html", context)
    until(lambda: drained(state).link_prompts)
    with Prompt(monkeypatch) as prompt:
        prompt.frame(lambda: app._draw_link_prompt(state), 3)
        prompt.click(lambda: app._draw_link_prompt(state), "Copy path")
        assert prompt.clipboard
        assert "\n" not in prompt.clipboard[-1] and "‮" not in prompt.clipboard[-1]
        assert prompt.clipboard[-1].endswith("evil\\u{202E}name\\u{A}.html")
        assert len(state.link_prompts) == 1
        assert prompt.said and all("‮" not in each and "\n" not in each for each in prompt.said)
    assert site.launched == []


def test_a_refused_click_is_said_once_in_the_notice_and_opens_nothing(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    for destination in ("../outside/secret.md", "docs/gone.md", "file://host/x"):
        app._click_local_link(state, destination, context)
    until(lambda: len(drained(state).not_done) >= 3)
    assert state.link_prompts == []
    assert all(line.startswith("not opened: ") for line in state.not_done)
    assert any("outside every root" in line for line in state.not_done)
    assert any("does not exist" in line for line in state.not_done)
    assert site.launched == []


def test_a_launch_that_is_refused_after_the_modal_is_said_and_launches_nothing(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    app._click_local_link(state, "docs/guide.md", context)
    until(lambda: drained(state).link_prompts)
    (site.proj / "docs" / "guide.md").write_text("# changed since it was shown\n")
    files.confirm(state.link_prompts.pop(0))
    until(lambda: drained(state).not_done)
    assert "changed since it was shown" in state.not_done[0]
    assert site.launched == []


def test_a_new_snapshot_neither_drops_a_prompt_nor_draws_a_second(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, files = app_state(site)
    context = context_of(files, site.inputs())
    for destination in ("docs/guide.md", "pptmstr/links.py"):
        app._click_local_link(state, destination, context)
    until(lambda: len(drained(state).link_prompts) == 2)
    with Prompt(monkeypatch) as prompt:
        prompt.frame(lambda: app._draw_link_prompt(state), 3)
        assert str((site.proj / "docs" / "guide.md").resolve()) in prompt.said
        prompt.click(lambda: app._draw_link_prompt(state), "Cancel")
        prompt.frame(lambda: app._draw_link_prompt(state), 3)
        assert str((site.proj / "pptmstr" / "links.py").resolve()) in prompt.said
    assert site.launched == []


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------


def test_with_no_xdg_mime_every_prepare_is_refused_and_nothing_opens(site: Site) -> None:
    """
    There is no ``xdg-mime`` on macOS, so the type of the exact path cannot be read and
    ``mime_refusal`` fails closed: a click there opens nothing and says why. Acceptable
    for this build; a fallback type probe is the way out.
    """
    files = site.files(xdg_mime=lambda path: "")
    context = context_of(files, site.inputs())
    files.click("docs/guide.md", context)
    done = until(lambda: files.drain())
    assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Refused)
    assert site.launched == []
