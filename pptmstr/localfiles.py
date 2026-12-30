"""
The pure core of a link that names a local file: what a destination means, where it
lies, what the file is, and what a click on it may do.

Written for ``planning/2026-12-23-a-link-can-name-a-local-file.md``; the section
numbers below are that record's. Nothing here touches a filesystem, a process or a
clock, and nothing here imports ``os``: the one thing that needs the disk, resolving a
path, is a parameter (``realpath``), as ``grant.py`` takes it, so a test supplies a
table. Every function is total: a destination, name or byte string it does not like
comes back as a ``Refused`` with a one-line reason, never as an exception.

``links.followable`` is untouched and is the backstop: it still refuses ``file:``,
every bare path and every application scheme, so a destination this module declines
to claim is as refused as it was. This module imports nothing of pptmstr's for the
same reason it imports no ``os``: ``links`` imports the log and the log reads the
clock. Its two shared constants (``MAX_LENGTH`` and the refused character categories)
are spelled again here, and ``tests/test_localfiles.py`` holds them equal to
``links``'s.

Policy, as it holds now:

- ``parse`` claims a destination as a local path before ``links`` can read ``a.py:12``
  as the scheme ``a.py``. It claims a ``file:`` URI whatever follows, and any other
  destination whose first path segment, once a trailing ``:12`` or ``:12:3`` is off
  it, holds no ``:``. ``javascript:12`` is therefore the file ``javascript`` at line
  12; ``javascript:alert(1)`` and ``C:\\x`` are not claimed. A claimed refusal is
  final: it never reaches ``links``.
- A ``file:`` URI must have an empty or ``localhost`` authority, an absolute path and
  no query. A scheme-less destination may be absolute, relative, or ``~/``-relative to
  the operator's home; ``~user``, ``$VAR``, ``-x``, ``//host``, a backslash, a glob
  star, a query and a path that names a directory are refused.
- The fragment of a destination is a line, a plain anchor, or it is refused: ``#L12``,
  ``#L12-L20``, ``#L12C3``, ``#L12-20``. ``:12`` and ``:12:3`` after the name are read
  the same way. A line of 0 is "no line" (compilers say it for a file-level finding). A
  line is advisory and is never part of the path. A plain anchor (``#install``: one to
  128 of ``A-Za-z0-9_-``) is a heading in the document, which is the handler's business
  and not ours: it is dropped, the ref has no line, and the file is opened. Any other
  fragment (``%``, ``.``, ``/``, a second ``#``, more than 128 characters) is refused.
- The path is percent-decoded once, after the query, fragment and line have been cut
  from the written text, and the decoded characters are checked against the
  categories ``links.followable`` refuses (controls, format characters such as bidi
  overrides, separators, lone surrogates). A plain space is the one separator a file
  name needs and the only one allowed. Bytes that are not UTF-8 are refused, not
  replaced, so the name opened is the name shown. ``%252e`` stays ``%2e``.
- ``place`` joins a relative path to the session's base (no base: refused), refuses a
  path that lies outside every root once ``.`` and ``..`` are collapsed lexically (the
  resolver is not asked about it: resolving lstats every component, and a path under
  an automounted ``/net`` or an AFS cell is a lookup on a host the model chose), has
  the injected ``realpath`` resolve the rest physically (``a/..`` is one level above
  what ``a`` points at, as the kernel reads it) and is told the roots in force so it
  can stop at a symlink that leaves them, and refuses a path it cannot place, a path
  outside every root, and a credential path even inside a root. Roots are compared as
  path components, never as text. ``under_roots`` is that rule alone, so the shell's
  second check on the descriptor it opened is the same rule and not a copy of it.
- ``classify`` reads the first ``HEAD_SIZE`` bytes. The last suffix, lower-cased, only
  proposes a kind; the bytes confirm it, and an unconfirmed proposal falls to "text if
  UTF-8 without a NUL, else binary". ``x.md.exe`` has no proposal. A name that is a
  script, launcher or installer (``.sh``, ``.desktop``, ``.jar``, a path inside an
  ``.app``, ...) is that kind whatever its bytes say, because the system's handler may
  run it. An executable's magic is named, so a refusal says what the file looked like.
- There is no viewer, so every click that is not refused is a hand-off to the system's
  handler, and ``Action`` is ``Handoff | Refused``. ``decide`` allows by kind and fails
  closed. A Handoff is one of two modes. ORIGINAL (text, source, Markdown and HTML) hands
  over our own resolved absolute path, which ``launch_path_refusal`` checks again for
  refused characters, because it descends from names in the file system and not only from
  what the model wrote. COPY (images and PDFs) hands over a private copy that pptmstr
  names itself (``copy_name``): a hash of the content and an extension from our own
  table. A click on a page hands over the original, and its scripts run in the operator's
  browser, with the operator's network, once the operator has confirmed: the modal says
  so. Who wrote the link does not change this: an unattended session's link, and a file in
  a directory an autonomous session writes, are handed over as the original too (planning
  record section 7, choice 4, decided "Same as attended"). The narrower treatment is
  still here behind the constants below: a page may be refused (``HtmlRoute.REFUSED``) or
  handed over as a copy with a policy meta element injected (``with_csp``) that blocks its
  scripts, and text may be a copy. Who wrote the link and where the file lies are two
  constants each (the writer: ``HTML_UNATTENDED``, ``HTML_COPY_WHEN_UNATTENDED``,
  ``TEXT_COPY_WHEN_UNATTENDED``; the place: ``REGION_COPY``). An unattended context takes
  the less permissive of ``HTML_ATTENDED`` and ``HTML_UNATTENDED``, and a copy whenever an
  attended one would get a copy, so no setting makes it more permissive. SVG is refused.
  The race an ORIGINAL leaves open is the shell's to narrow and the planning record's
  section 3.8 states what is left.
- ``handoff_refusal`` and ``mime_refusal`` apply to either mode and to the file as the
  shell finds it when it launches: an execute bit, a ``#!`` head, a ``[Desktop Entry]``
  head and a kind outside the allow-list are refused whatever the name says, and the
  type ``xdg-mime`` reports for the exact path to be launched must be one the kind
  allows. An unknown type is refused. A page's meta refresh and ESC byte are refused
  only where they would defeat the injected policy, which is the copy route (``page_refusal``):
  an original runs its own scripts, and a script can navigate.
- The defaults that stand for the operator's choices are named once each:
  ``HTML_ATTENDED`` (choice 3), ``HTML_UNATTENDED``, ``HTML_COPY_WHEN_UNATTENDED``,
  ``TEXT_COPY_WHEN_UNATTENDED`` and ``UNATTENDED_ROOTS_NARROWER`` (choice 4), all decided,
  and ``REGION_COPY``. Setting them back (``SCRIPTS_BLOCKED_COPY``, ``REFUSED``, ``True``,
  ``True``, ``True``, ``True``) is the narrower treatment and nothing else to change;
  ``HTML_ATTENDED`` alone set to ``SCRIPTS_BLOCKED_COPY`` gives every context the copy.
  That a click on text hands over the original (choice 1) is the ORIGINAL branch of
  ``decide``, and that every hand-off asks first (choice 5) is not a parameter: a Handoff
  has no way to say it need not.
"""

from __future__ import annotations

import codecs
import enum
import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote

__all__ = [
    "ALWAYS_DENIED",
    "BARE_MAX",
    "COPY_CAP",
    "HEAD_SIZE",
    "HTML_ATTENDED",
    "HTML_COPY_WHEN_UNATTENDED",
    "HTML_UNATTENDED",
    "MAX_LENGTH",
    "REGION_COPY",
    "TEXT_COPY_WHEN_UNATTENDED",
    "UNATTENDED_ROOTS_NARROWER",
    "Action",
    "Bare",
    "Handoff",
    "HtmlRoute",
    "Kind",
    "LinkContext",
    "LocalRef",
    "Mode",
    "Placed",
    "Refused",
    "bare_candidates",
    "bare_ref",
    "classify",
    "containing_root",
    "copy_name",
    "decide",
    "handoff_refusal",
    "in_unattended_region",
    "launch_path_refusal",
    "make_context",
    "mime_refusal",
    "page_refusal",
    "parse",
    "place",
    "under_roots",
    "with_csp",
]

MAX_LENGTH = 8 * 1024

# Spelled as links._REFUSED_CATEGORIES, and held equal to it by a test.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zs", "Zl", "Zp"})

# What a read for the kind needs, and what a copy is cut at: whatever `st_size` says,
# a read stops here.
HEAD_SIZE = 64 * 1024
COPY_CAP = 64 * 1024 * 1024

# A name longer than this is not a file name on any filesystem pptmstr runs on.
_NAME_MAX = 255

# A bare token longer than this is not a path anyone cites in prose.
BARE_MAX = 1024

# Never opened under any root, whatever the context holds: the kernel's views of
# itself, where `st_size` is 0 and a read does not end.
ALWAYS_DENIED: tuple[str, ...] = ("/proc", "/sys", "/dev")


# ---------------------------------------------------------------------------
# What a destination says
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Refused:
    """
    A destination, path or file that is not opened, and the one-line reason why.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class LocalRef:
    """
    A destination read as a local path: decoded once, with the line it asked for.

    ``path`` is absolute, ``~/``-relative or relative; where a relative one starts is
    the context's base, not this value's. ``line`` is None for "no line".
    """

    path: str
    line: int | None = None
    end_line: int | None = None
    column: int | None = None


_LINE_SUFFIX = re.compile(r"(.*?):(\d{1,10})(?::(\d{1,10}))?", re.DOTALL)
_FRAGMENT_LINE = re.compile(r"L(\d{1,10})(?:C(\d{1,10}))?(?:-L?(\d{1,10})(?:C\d{1,10})?)?")
_FRAGMENT_ANCHOR = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _unsafe(text: str, what: str = "the destination") -> str | None:
    """
    Why ``text`` may not be followed for the first character in it that is refused, or
    None. ``what`` says which text it is.
    """
    for ch in text:
        if ch != " " and unicodedata.category(ch) in _REFUSED_CATEGORIES:
            return f"{what} contains U+{ord(ch):04X}, which is not followed"
    return None


def _number(digits: str | None) -> int | None:
    if digits is None:
        return None
    return int(digits) or None


def _shown(text: str, limit: int = 40) -> str:
    return repr(text if len(text) <= limit else text[:limit] + "...")


def parse(destination: str) -> LocalRef | Refused | None:
    """
    The local path a destination names, a refusal if it is one that is not followed, or
    None when it is not a local path at all (``links.followable`` takes it).
    """
    if not destination:
        return None
    if destination[:5].lower() == "file:":
        return _file_uri(destination)
    body, hash_, fragment = destination.partition("#")
    written_line: re.Match[str] | None = None
    if not hash_:
        written_line = _LINE_SUFFIX.fullmatch(body)
        if written_line is not None:
            body = written_line.group(1)
    if not body or ":" in body.split("/", 1)[0]:
        return None
    if len(destination) > MAX_LENGTH:
        return Refused(f"the destination is longer than {MAX_LENGTH} characters")
    return _finish(
        destination,
        body,
        fragment if hash_ else None,
        written_line,
    )


def _file_uri(destination: str) -> LocalRef | Refused:
    if len(destination) > MAX_LENGTH:
        return Refused(f"the destination is longer than {MAX_LENGTH} characters")
    rest, hash_, fragment = destination[5:].partition("#")
    if rest.startswith("//"):
        authority, slash, tail = rest[2:].partition("/")
        if authority.lower() not in ("", "localhost"):
            return Refused(f"the file: host {_shown(authority)} is not this machine")
        path = slash + tail
    elif rest.startswith("/"):
        path = rest
    else:
        return Refused("the file: destination is not an absolute path")
    return _finish(destination, path, fragment if hash_ else None, None)


def _finish(
    destination: str, raw: str, fragment: str | None, suffix: re.Match[str] | None
) -> LocalRef | Refused:
    """
    The checks both kinds of destination share, in the order that makes each one
    about the text it names: the written text (characters, query), then the fragment
    and the line, then the decoded path.
    """
    bad = _unsafe(destination)
    if bad is not None:
        return Refused(bad)
    if "?" in raw:
        return Refused("the destination has a query, which a file does not take")
    line: int | None = None
    end_line: int | None = None
    column: int | None = None
    if fragment is not None:
        found = _FRAGMENT_LINE.fullmatch(fragment)
        if found is not None:
            line = _number(found.group(1))
            column = _number(found.group(2))
            end_line = _number(found.group(3))
        elif _FRAGMENT_ANCHOR.fullmatch(fragment) is None:
            return Refused(f"the fragment #{_shown(fragment)} is not a line (#L12, #L12-L20)")
    elif suffix is not None:
        line, column = _number(suffix.group(2)), _number(suffix.group(3))
    if line is not None and end_line is not None and end_line < line:
        return Refused("the line range runs backwards")
    try:
        path = unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return Refused("the path's percent-encoding is not UTF-8")
    bad = _unsafe(path, "the decoded path")
    if bad is not None:
        return Refused(bad)
    bad_shape = _path_refusal(path)
    if bad_shape is not None:
        return Refused(bad_shape)
    return LocalRef(path=path, line=line, end_line=end_line, column=column)


def _path_refusal(path: str) -> str | None:
    """
    Why a decoded path is not one a link may name, or None.
    """
    if not path.strip("/"):
        return "the path names no file"
    if path.startswith("//"):
        return "the path starts with //, which is a network share and not a file here"
    if path.startswith("-"):
        return "the path starts with -, which an opener could read as an option"
    if path.startswith("$"):
        return "the path starts with $, and no variable is expanded"
    if path.startswith("~") and not path.startswith("~/"):
        return "only ~/ is read: whose home ~user is, pptmstr cannot say"
    if "\\" in path:
        return "the path holds a backslash, which is a Windows separator"
    if "*" in path:
        return "the path holds a *, and no glob is expanded"
    parts = path.split("/")
    if parts[-1] in ("", ".", ".."):
        return "the path names a directory"
    if any(len(part.encode("utf-8")) > _NAME_MAX for part in parts):
        return f"a name in the path is longer than {_NAME_MAX} bytes"
    return None


# ---------------------------------------------------------------------------
# Bare tokens in prose and code spans
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Bare:
    """
    A bare token that might name a file: where it is in the text, and what it names.
    """

    start: int
    end: int
    ref: LocalRef


_BARE_PATH = re.compile(
    r"(?P<path>[\w.+@~/-]+?)(?::(?P<line>\d{1,10})(?::(?P<column>\d{1,10}))?)?",
)
_BARE_EXTENSION = re.compile(r".*\.[A-Za-z0-9]{1,8}", re.DOTALL)
# Where a token ends, as `gate._bare_addresses` ends an address: white space, <, >,
# ", CJK and full-width punctuation; and the backtick, which is never in a path.
_BARE_ENDS = re.compile(
    '[^\\s<>"`\u3000-\u303f\uff01-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65]+'
)
_BARE_LEADING = frozenset("([{'*")
_BARE_TRAILING = frozenset("?!.,:*'")
_CLOSERS = {")": "(", "]": "[", "}": "{"}


def bare_ref(token: str) -> LocalRef | None:
    """
    The local path a whole token proposes, or None when it is not shaped like one.

    The grammar is loose on purpose, because existence is asked elsewhere and a wrong
    guess is never drawn as a link: a token holding a ``/``, or ending ``.ext`` of one
    to eight letters or digits, optionally followed by ``:line`` or ``:line:col``.
    ``and/or``, ``km/h`` and ``v1.2`` pass; a token with a scheme, a ``%``, a query,
    a ``~user`` or a ``-`` first does not. Its last name must hold a letter, so ``3.14``,
    ``12/23`` and ``0.3.0`` are numbers and not files.

    A code span that holds only a token is read with this; so is each token of prose
    (``bare_candidates``). No percent-decoding is made, and no ``%`` is allowed.
    """
    if not token or len(token) > BARE_MAX:
        return None
    found = _BARE_PATH.fullmatch(token)
    if found is None:
        return None
    path = found.group("path")
    if "/" not in path and _BARE_EXTENSION.fullmatch(path) is None:
        return None
    if "~" in path[1:] or (path.startswith("~") and not path.startswith("~/")):
        return None
    name = path.rsplit("/", 1)[-1]
    if not any(ch.isalpha() for ch in name):
        return None
    if _unsafe(path) is not None or _path_refusal(path) is not None:
        return None
    return LocalRef(
        path=path,
        line=_number(found.group("line")),
        column=_number(found.group("column")),
    )


def bare_candidates(text: str) -> tuple[Bare, ...]:
    """
    Each token of ``text`` that could name a file, with its span. It proposes and
    nothing more: whether the file exists is for the caller to ask.

    A token is a run up to white space or the other ends ``gate._bare_addresses``
    stops at, with the opening bracket or star before it and the trailing
    punctuation after it (``?!.,:*_~'``, a ``;``, and a closing bracket that has no
    opener inside) taken off, as an address is trimmed.
    """
    found: list[Bare] = []
    for run in _BARE_ENDS.finditer(text):
        start, end = run.start(), run.end()
        while start < end and text[start] in _BARE_LEADING:
            start += 1
        if end - start > BARE_MAX:
            continue
        end = _trimmed(text, start, end)
        ref = bare_ref(text[start:end])
        if ref is not None:
            found.append(Bare(start, end, ref))
    return tuple(found)


def _trimmed(text: str, start: int, end: int) -> int:
    """
    ``end`` moved back over trailing punctuation and over a closing bracket with no
    opener before it in the run. The brackets are counted once and the counts kept as
    characters come off, so a long run of ``)`` is one pass.
    """
    counts = {ch: text.count(ch, start, end) for ch in "()[]{}"}
    while end > start:
        last = text[end - 1]
        if last in _BARE_TRAILING or last == ";":
            pass
        elif last in _CLOSERS and counts[last] > counts[_CLOSERS[last]]:
            pass
        else:
            break
        if last in counts:
            counts[last] -= 1
        end -= 1
    return end


# ---------------------------------------------------------------------------
# Where a path lies
# ---------------------------------------------------------------------------

Realpath = Callable[[str, tuple[str, ...] | None], str | None]
"""
The injected resolver, ``resolve(path, roots)``: an absolute path with its symlinks
followed, or None when it cannot be placed (a symlink loop) or when a symlink on the way
leaves every root. ``roots`` are the absolute roots in force, in the spelling the
context holds them and as they were written, so a resolver may stop at the first link
that leads outside all of them and lstat nothing beyond it. None means no bound, which
is what ``make_context`` asks for its own paths. ``localfiles_shell.resolve`` is the
shell's.
"""


@dataclass(frozen=True, slots=True)
class LinkContext:
    """
    Whose words a view holds, and what links from them may reach.

    Every path in it is absolute and already resolved: build one with
    ``make_context``. ``base`` is where a relative path starts (None: none does).
    ``roots`` are the places an attended session's links may open;
    ``unattended_roots`` are the places an unattended one's may, and are the only
    ones used when ``unattended`` is set. ``denied`` are credential paths refused
    even inside a root. ``unattended_regions`` are the directories an autonomous
    session can write, which no one reads while it does: a file in one is not trusted
    to be as it was last read, whoever wrote the link. ``home`` is what ``~/`` means.
    ``written_roots`` and ``written_unattended_roots`` are the same roots as they were
    written, collapsed lexically: the spelling a link that goes through a symlinked root
    starts with.
    """

    base: str | None
    roots: tuple[str, ...]
    unattended: bool = False
    unattended_roots: tuple[str, ...] = ()
    denied: tuple[str, ...] = ()
    unattended_regions: tuple[str, ...] = ()
    home: str | None = None
    written_roots: tuple[str, ...] = ()
    written_unattended_roots: tuple[str, ...] = ()

    @property
    def active_roots(self) -> tuple[str, ...]:
        return self.unattended_roots if self.unattended else self.roots

    @property
    def active_written_roots(self) -> tuple[str, ...]:
        return self.written_unattended_roots if self.unattended else self.written_roots


def _resolve(realpath: Realpath, path: str, roots: tuple[str, ...] | None = None) -> str | None:
    """
    ``path`` resolved within ``roots`` (None: unbounded), or None when the resolver says
    it cannot place it or raises.
    """
    try:
        resolved = realpath(path, roots)
    except (OSError, ValueError, RuntimeError):
        return None
    if resolved is None or not resolved.startswith("/"):
        return None
    return resolved


def make_context(
    base: str | None,
    roots: Iterable[str],
    realpath: Realpath,
    *,
    unattended: bool = False,
    unattended_roots: Iterable[str] = (),
    denied: Iterable[str] = (),
    unattended_regions: Iterable[str] = (),
    home: str | None = None,
    guarded: bool = False,
) -> LinkContext:
    """
    A context with every path resolved through ``realpath`` (unbounded: these are the
    operator's own settings and not a model's words).

    A root that cannot be resolved is left out, so the answer to it is a refusal. A
    denied path is kept as written and resolved, so a symlink to a credential file and
    the file are both refused.

    ``guarded`` says ``roots``, ``unattended_roots`` and ``unattended_regions`` are
    already resolved, and were checked by the caller (the shell's too-wide guard) on
    that resolution. They are kept as they are and ``realpath`` is not asked about them
    again: a second answer is not the one that was checked, and a root swapped to a
    symlink to ``/`` between the two would become one. A path that is not absolute is
    still dropped.
    """

    def resolved(paths: Iterable[str]) -> tuple[str, ...]:
        done = (_resolve(realpath, p) for p in paths)
        return tuple(dict.fromkeys(p for p in done if p is not None))

    def places(paths: Iterable[str]) -> tuple[str, ...]:
        if not guarded:
            return resolved(paths)
        return tuple(dict.fromkeys(p for p in paths if p.startswith("/")))

    def written(paths: Iterable[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(_collapsed(p) for p in paths if p.startswith("/")))

    roots = tuple(roots)
    narrow = tuple(unattended_roots)

    secrets = tuple(denied)
    kept = tuple(dict.fromkeys([*secrets, *resolved(secrets)]))
    return LinkContext(
        base=None if base is None else _resolve(realpath, base),
        roots=places(roots),
        unattended=unattended,
        unattended_roots=places(narrow),
        denied=kept,
        unattended_regions=places(unattended_regions),
        home=None if home is None else _resolve(realpath, home),
        written_roots=written(roots),
        written_unattended_roots=written(narrow),
    )


@dataclass(frozen=True, slots=True)
class Placed:
    """
    A path that is resolved and lies under a root. ``resolved`` is what the shell
    opens; ``root`` is the one it lies under.
    """

    ref: LocalRef
    resolved: str
    root: str


def _under(path: PurePosixPath, root: str) -> bool:
    return path.is_relative_to(PurePosixPath(root))


def _collapsed(path: str) -> str:
    """
    The absolute ``path`` with ``.`` and ``..`` collapsed as text, and no symlink read:
    ``/a/b/../c`` is ``/a/c``, and ``..`` at the top stays at the top.
    """
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/" + "/".join(parts)


def _roots_in_force(context: LinkContext) -> tuple[str, ...]:
    """
    Every spelling of the roots a link may open under, written and resolved.
    """
    return tuple(dict.fromkeys([*context.active_roots, *context.active_written_roots]))


def containing_root(resolved: str, context: LinkContext) -> str | None:
    """
    The root of ``context`` that ``resolved`` lies under, compared as path components
    (``/work/proj-evil`` is not under ``/work/proj``), or None.
    """
    path = PurePosixPath(resolved)
    for root in context.active_roots:
        if _under(path, root):
            return root
    return None


def under_roots(resolved: str, context: LinkContext) -> str | None:
    """
    None if the resolved path ``resolved`` may be opened for this context, else why
    not. The one rule that ``place`` and the shell's check of the descriptor it opened
    both ask.

    The path must be absolute and have nothing left to resolve (a ``..`` component
    means it was not resolved). It must lie under none of ``ALWAYS_DENIED`` and none
    of the context's denied credential paths, and under one of the roots in force.
    """
    if not resolved.startswith("/") or ".." in resolved.split("/"):
        return "the path was not resolved"
    path = PurePosixPath(resolved)
    for never in ALWAYS_DENIED:
        if _under(path, never):
            return f"{never} is not opened"
    for secret in context.denied:
        if _under(path, secret):
            return "the file is on the list of credentials that are never opened"
    if containing_root(resolved, context) is None:
        who = "an unattended session's" if context.unattended else "this session's"
        return f"the file is outside the folders {who} links may open"
    return None


def in_unattended_region(resolved: str, context: LinkContext) -> bool:
    """
    Whether the resolved path lies in a directory an autonomous session can write,
    compared as path components.
    """
    path = PurePosixPath(resolved)
    return any(_under(path, region) for region in context.unattended_regions)


def place(
    ref: LocalRef, context: LinkContext, realpath: Realpath, home: str | None = None
) -> Placed | Refused:
    """
    ``ref`` as a resolved path under a root, or why it is not.

    ``home`` is the operator's home directory, for ``~/``; the context's is read when
    it is not given. The path is joined and never folded for what is opened:
    ``realpath`` resolves ``..`` after the symlinks before it, as the kernel will, and
    a path it cannot place (a loop) is refused.

    Before ``realpath`` is asked, the joined path is collapsed as text and must lie under
    a root in its written or resolved spelling, else it is refused as outside every root
    and nothing is looked up: the resolver reads the disk, and a path no root contains is
    not worth a lookup on a host the model named. This is a prefilter and only that: the
    resolved path is held to ``under_roots`` after. A path that goes round a symlink
    outside the roots to get into one is refused by it.
    """
    path = ref.path
    home = context.home if home is None else home
    if not path or "\x00" in path:
        return Refused("the path is empty or holds a NUL")
    if path.startswith("~/"):
        if not home or not home.startswith("/"):
            return Refused("there is no home directory to read ~/ against")
        joined = str(PurePosixPath(home) / path[2:])
    elif path.startswith("/"):
        joined = str(PurePosixPath(path))
    elif context.base is None:
        return Refused("a relative path has no folder to start from here")
    else:
        joined = str(PurePosixPath(context.base) / path)
    roots = _roots_in_force(context)
    lexical = PurePosixPath(_collapsed(joined))
    if not any(_under(lexical, root) for root in roots):
        who = "an unattended session's" if context.unattended else "this session's"
        return Refused(f"the path is outside every root {who} links may open")
    resolved = _resolve(realpath, joined, roots)
    if resolved is None:
        return Refused("the path loops, leaves every root through a symlink, or cannot be placed")
    refusal = under_roots(resolved, context)
    root = containing_root(resolved, context)
    if refusal is not None or root is None:
        return Refused(refusal or "the file is outside the folders links may open")
    return Placed(ref=ref, resolved=resolved, root=root)


# ---------------------------------------------------------------------------
# What a file is
# ---------------------------------------------------------------------------


class Kind(enum.Enum):
    """
    What a file is, decided from its bytes with its name as a hint. The value is how
    a reason says it.
    """

    MARKDOWN = "Markdown"
    TEXT = "text"
    HTML = "an HTML page"
    SVG = "an SVG image"
    PNG = "a PNG image"
    JPEG = "a JPEG image"
    GIF = "a GIF image"
    WEBP = "a WebP image"
    PDF = "a PDF"
    LAUNCHER = "a script, launcher or installer by its name"
    PROGRAM = "an executable program"
    BINARY = "binary data"


_BY_SUFFIX: dict[str, Kind] = {
    ".md": Kind.MARKDOWN,
    ".markdown": Kind.MARKDOWN,
    ".html": Kind.HTML,
    ".htm": Kind.HTML,
    ".xhtml": Kind.HTML,
    ".svg": Kind.SVG,
    ".png": Kind.PNG,
    ".jpg": Kind.JPEG,
    ".jpeg": Kind.JPEG,
    ".gif": Kind.GIF,
    ".webp": Kind.WEBP,
    ".pdf": Kind.PDF,
}

_SIGNED = frozenset({Kind.PDF, Kind.PNG, Kind.JPEG, Kind.GIF, Kind.WEBP})

# What the system's opener, or what it opens, may run or install, whatever the bytes
# say. The allow-list of kinds is the rule; this list is what makes a text file with
# one of these names fall outside it.
_LAUNCHER_SUFFIXES = frozenset(
    {
        ".desktop",
        ".sh",
        ".bash",
        ".zsh",
        ".ksh",
        ".csh",
        ".fish",
        ".command",
        ".run",
        ".jar",
        ".jnlp",
        ".appimage",
        ".app",
        ".lnk",
        ".url",
        ".docm",
        ".xlsm",
        ".pptm",
        ".deb",
        ".rpm",
        ".apk",
        ".dmg",
        ".pkg",
        ".exe",
        ".msi",
        ".bat",
        ".cmd",
        ".com",
        ".scr",
        ".vbs",
        ".ps1",
        ".hta",
        ".chm",
        ".workflow",
    }
)

_PROGRAM_MAGIC = (
    b"\x7fELF",
    b"MZ",
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
)

_BOM = b"\xef\xbb\xbf"
_SPACE = b" \t\n\r\x0c"


def _suffix(name: str) -> str:
    return PurePosixPath(name.rsplit("/", 1)[-1]).suffix.lower()


def _is_text(head: bytes) -> bool:
    """
    Whether ``head`` is UTF-8 with no NUL. It is the start of a file, so a character
    cut by the end of it does not count against it.
    """
    if b"\x00" in head:
        return False
    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except UnicodeDecodeError:
        return False
    return True


def _signature(head: bytes) -> Kind | None:
    if head.startswith(b"%PDF-"):
        return Kind.PDF
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return Kind.PNG
    if head.startswith(b"\xff\xd8\xff"):
        return Kind.JPEG
    if head.startswith((b"GIF87a", b"GIF89a")):
        return Kind.GIF
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return Kind.WEBP
    return None


def classify(name: str, head: bytes) -> Kind:
    """
    What the file called ``name`` is, from ``head``, its first ``HEAD_SIZE`` bytes.
    ``name`` is the file's name or its path: a directory in it named ``*.app`` is a
    bundle, and what is inside one is run by the system's opener.

    The name proposes and the bytes confirm. A proposal the bytes do not support is
    dropped and the file is read for what it is: text if UTF-8 without a NUL, an
    executable if it begins as one, binary otherwise. A name that is a script,
    launcher or installer is that whatever the bytes say.
    """
    head = head[:HEAD_SIZE]
    parts = name.lower().split("/")
    if PurePosixPath(parts[-1]).suffix in _LAUNCHER_SUFFIXES or any(
        part.endswith(".app") for part in parts[:-1]
    ):
        return Kind.LAUNCHER
    proposed = _BY_SUFFIX.get(_suffix(name))
    if proposed in _SIGNED:
        if _signature(head) is proposed:
            return proposed
    elif proposed is Kind.MARKDOWN:
        if _is_text(head):
            return proposed
    elif proposed in (Kind.HTML, Kind.SVG) and _is_text(head):
        body = head[len(_BOM) :] if head.startswith(_BOM) else head
        if body.lstrip(_SPACE).startswith(b"<"):
            return proposed
    if head.startswith(_PROGRAM_MAGIC):
        return Kind.PROGRAM
    return Kind.TEXT if _is_text(head) else Kind.BINARY


# ---------------------------------------------------------------------------
# What a click does
# ---------------------------------------------------------------------------

# What may be handed to the system's handler, by kind. SVG is not here: it can carry
# script, and nothing shows it as source.
_TEXT_KINDS = frozenset({Kind.TEXT, Kind.MARKDOWN})
_ALLOWED = _TEXT_KINDS | {Kind.HTML} | _SIGNED

# The extension of a private copy's name, from our table and never from the model's.
_COPY_EXTENSION: dict[Kind, str] = {
    Kind.TEXT: "txt",
    Kind.MARKDOWN: "md",
    Kind.HTML: "html",
    Kind.PDF: "pdf",
    Kind.PNG: "png",
    Kind.JPEG: "jpg",
    Kind.GIF: "gif",
    Kind.WEBP: "webp",
}

# The types `xdg-mime` may say a file is, for the kinds that are not text.
_MIME: dict[Kind, frozenset[str]] = {
    Kind.HTML: frozenset({"text/html", "application/xhtml+xml"}),
    Kind.PDF: frozenset({"application/pdf"}),
    Kind.PNG: frozenset({"image/png"}),
    Kind.JPEG: frozenset({"image/jpeg"}),
    Kind.GIF: frozenset({"image/gif"}),
    Kind.WEBP: frozenset({"image/webp"}),
}


class Mode(enum.Enum):
    """
    What a hand-off gives the handler: the file itself, or a private copy.
    """

    ORIGINAL = "the original file"
    COPY = "a read-only copy"


class HtmlRoute(enum.Enum):
    """
    What a click on an HTML file does.
    """

    REFUSED = "refused"
    SCRIPTS_BLOCKED_COPY = "opened in the browser as a copy with scripts blocked"
    ORIGINAL_WITH_SCRIPTS = "opened in the browser as the original, its scripts running"


# How much a route lets through, least first. An unattended context takes the least
# permissive of ``HTML_ATTENDED`` and ``HTML_UNATTENDED``, so no setting of the two makes
# an unattended session's page more open than an attended one's.
_PERMISSIVENESS = {
    HtmlRoute.REFUSED: 0,
    HtmlRoute.SCRIPTS_BLOCKED_COPY: 1,
    HtmlRoute.ORIGINAL_WITH_SCRIPTS: 2,
}

# Planning record section 7, choice 3 (decided: "Open original with scripts"): a page
# opens as the original and its scripts run, after the confirm. Setting HTML_ATTENDED to
# SCRIPTS_BLOCKED_COPY goes back to the copy with scripts blocked, which ``with_csp`` and
# ``page_refusal`` still serve, for an attended session and, because an unattended one
# takes the less permissive of the two, for an unattended one as well.
HTML_ATTENDED = HtmlRoute.ORIGINAL_WITH_SCRIPTS

# Choice 4 (decided: "Same as attended"): an unattended session's page is the same. Set to
# REFUSED, it is refused; set to SCRIPTS_BLOCKED_COPY, it is that copy. It can only
# narrow what ``HTML_ATTENDED`` gives, never widen it.
HTML_UNATTENDED = HtmlRoute.ORIGINAL_WITH_SCRIPTS

# Choice 4: a page from an unattended session is the original with its scripts running, as
# for any other session. On, it is the copy with scripts blocked instead, which closes the
# swap that an original leaves open. It governs the writer of the link only: where the
# file lies is ``REGION_COPY``'s.
HTML_COPY_WHEN_UNATTENDED = False

# Choice 4: text from an unattended session is the original. On, it is handed over as a
# copy, which closes the swap that an original leaves open. The writer of the link only,
# as ``HTML_COPY_WHEN_UNATTENDED`` is for a page.
TEXT_COPY_WHEN_UNATTENDED = False

# Text or a page that lies in a directory an autonomous session can write is the original,
# whoever wrote the link. On, it is a copy (the read-only copy for text, the scripts-blocked
# copy for a page), for an attended writer as much as an unattended one: the race belongs to
# the directory's writer and not to the link's.
REGION_COPY = False

# Choice 4: an unattended session's links may open under the same roots as an attended
# session's. On, they open under its own directory and the briefs directory only. Read
# where the roots are made (``localfiles_shell.roots_for``).
UNATTENDED_ROOTS_NARROWER = False


def _html_route(unattended: bool) -> HtmlRoute:
    if not unattended:
        return HTML_ATTENDED
    return min(HTML_ATTENDED, HTML_UNATTENDED, key=_PERMISSIVENESS.__getitem__)


@dataclass(frozen=True, slots=True)
class Handoff:
    """
    Give the file to the system's handler, after the operator has confirmed.

    ``resolved`` is the absolute path pptmstr computed. For ``Mode.ORIGINAL`` it is
    what the shell launches once ``launch_path_refusal`` has passed it, and nothing the
    model wrote is anywhere else in the argv. For ``Mode.COPY`` it is for display: the
    argv holds ``copy_name``'s path. ``scripts_blocked`` says the bytes copied are
    ``with_csp``'s. ``unattended`` says the writer was not watched. ``in_region`` says the
    file lies in a directory an autonomous session can write.
    """

    kind: Kind
    mode: Mode
    resolved: str
    scripts_blocked: bool
    unattended: bool
    in_region: bool = False


Action = Handoff | Refused


def _kind_refusal(kind: Kind) -> str | None:
    if kind in _ALLOWED:
        return None
    if kind is Kind.SVG:
        return "an SVG can carry script, and nothing here shows one as source"
    return f"the file looks like {kind.value}, which is not opened"


def decide(placed: Placed, kind: Kind, context: LinkContext) -> Action:
    """
    What a click on the placed file of ``kind`` does for this context. Allow by kind:
    a kind not named here is refused.
    """
    refusal = _kind_refusal(kind)
    if refusal is not None:
        return Refused(refusal)
    resolved = placed.resolved
    unattended = context.unattended
    in_region = in_unattended_region(resolved, context)
    if kind is Kind.HTML:
        route = _html_route(unattended)
        if route is HtmlRoute.REFUSED:
            return Refused("an HTML page from here is not opened in a browser")
        as_copy = (unattended and HTML_COPY_WHEN_UNATTENDED) or (in_region and REGION_COPY)
        if route is HtmlRoute.ORIGINAL_WITH_SCRIPTS and not as_copy:
            unlaunchable = launch_path_refusal(resolved)
            if unlaunchable is not None:
                return Refused(unlaunchable)
            return Handoff(
                kind,
                Mode.ORIGINAL,
                resolved,
                scripts_blocked=False,
                unattended=unattended,
                in_region=in_region,
            )
        return Handoff(
            kind,
            Mode.COPY,
            resolved,
            scripts_blocked=True,
            unattended=unattended,
            in_region=in_region,
        )
    mode = Mode.COPY
    if kind in _TEXT_KINDS:
        as_copy = (unattended and TEXT_COPY_WHEN_UNATTENDED) or (in_region and REGION_COPY)
        if not as_copy:
            mode = Mode.ORIGINAL
    if mode is Mode.ORIGINAL:
        unlaunchable = launch_path_refusal(resolved)
        if unlaunchable is not None:
            return Refused(unlaunchable)
    return Handoff(
        kind, mode, resolved, scripts_blocked=False, unattended=unattended, in_region=in_region
    )


_EXECUTE_BITS = 0o111
_DESKTOP_ENTRIES = ("[Desktop Entry]", "[KDE Desktop Entry]")


def _first_line(head: bytes) -> str:
    """
    The first line of ``head`` that is not blank and not a ``#`` comment, after a byte
    order mark, stripped.
    """
    text = head.removeprefix(_BOM).decode("utf-8", errors="replace")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def handoff_refusal(
    kind: Kind, head: bytes, mode_bits: int, *, page_policy: bool = True
) -> str | None:
    """
    Why the file may not be handed to a handler in either mode, or None.

    ``head`` and ``mode_bits`` are of the file as the shell has it open now, and are
    asked again at the launch. A kind outside the allow-list, an execute bit, a ``#!``
    head and a ``[Desktop Entry]`` head are each refused whatever the name says: a
    ``.md`` that is a script types as ``text/markdown``. An HTML head is also held to
    ``page_refusal`` unless ``page_policy`` is off, and that sees the head only. The shell
    passes ``page_policy=False`` at PREPARE and at LAUNCH on both routes: an original is
    not given a policy, and a copy's one page check is ``page_refusal`` over every byte of
    what it copies, made where the copy is staged. The default is on, so a caller that
    does not say is held to the stricter rule.
    """
    refusal = _kind_refusal(kind)
    if refusal is not None:
        return refusal
    if mode_bits & _EXECUTE_BITS:
        return "the file is marked executable"
    start = head.removeprefix(_BOM).lstrip(_SPACE)
    if start.startswith(b"#!"):
        return "the file begins #!, which makes it a script"
    if _first_line(head).startswith(_DESKTOP_ENTRIES):
        return "the file is a desktop entry, which the system's opener may run"
    if kind is Kind.HTML and page_policy:
        return page_refusal(head)
    return None


_REFUSED_TEXT_TYPES = frozenset(
    {
        "text/x-shellscript",
        "text/x-msdos-batch",
        "text/x-desktop",
        "application/x-shellscript",
        "application/x-sh",
        "application/x-csh",
        "application/x-ksh",
        "application/x-desktop",
        "application/x-executable",
        "application/x-pie-executable",
        "application/x-sharedlib",
        "application/x-java-archive",
        "application/x-ms-dos-executable",
        "application/x-msdownload",
        "application/x-msdos-program",
        "application/vnd.microsoft.portable-executable",
        "application/vnd.appimage",
    }
)
# The types a text file may be, and no others: a ``text/x-*`` name is not text that is
# safe to open merely for its shape, since any package may register a handler that acts
# on one (a registry importer for ``text/x-ms-regedit``). The names are the ones the
# shared MIME database gives (``/usr/share/mime``): ``text/rust`` and ``text/x-python3``
# are real names. Perl, Ruby and PHP are not listed under any spelling
# (``application/x-perl``, ``-ruby``, ``-php`` and ``text/x-perl``, ``-ruby``, ``-php``):
# they are the types an interpreter registers for, so a click on one could run it. ``text/x-sql``,
# ``text/x-diff``, ``text/x-yaml``, ``text/javascript`` and ``application/x-javascript``
# are aliases of ones named here. Names the database does not have are kept, for a
# database that does.
_TEXT_TYPES = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/x-markdown",
        "text/csv",
        "text/tab-separated-values",
        "application/json",
        "application/yaml",
        "application/x-yaml",
        "text/yaml",
        "application/toml",
        "text/x-toml",
        "text/x-yaml",
        "text/x-ini",
        "text/css",
        "text/x-scss",
        "text/x-sass",
        "application/javascript",
        "text/javascript",
        "application/x-javascript",
        "application/typescript",
        "text/x-typescript",
        "text/x-python",
        "text/x-python3",
        "text/x-c",
        "text/x-csrc",
        "text/x-chdr",
        "text/x-c++",
        "text/x-c++src",
        "text/x-c++hdr",
        "text/x-java",
        "text/x-rust",
        "text/rust",
        "text/x-go",
        "text/x-lua",
        "text/x-csharp",
        "text/x-kotlin",
        "text/x-scala",
        "text/x-haskell",
        "text/x-sql",
        "application/sql",
        "text/x-diff",
        "text/x-patch",
        "text/x-log",
        "text/x-makefile",
        "text/x-cmake",
        "text/x-tex",
        "text/x-rst",
        "text/x-asciidoc",
        "text/x-readme",
        "text/x-changelog",
        "text/x-authors",
        "text/x-copying",
        "text/x-credits",
        "text/x-install",
    }
)
_EXECUTABLE_TYPE = re.compile(r"application/x-.*(executable|shellscript|script)", re.IGNORECASE)


def mime_refusal(kind: Kind, mime: str) -> str | None:
    """
    Why the type ``xdg-mime`` reports for the exact path to be launched is not one the
    kind allows, or None.

    Text allows the types of ``_TEXT_TYPES`` and no other: ``text/plain``, Markdown, the
    data types config and logs come in (JSON, CSV, TSV, YAML, TOML) and a listed set of
    source and text types. A ``text/x-*`` name that is not on it is refused, as is every
    shell-script, desktop-entry and executable type, which ``xdg-mime`` gives to a
    symlink to a program. XML and HTML are not text here:
    HTML is its own kind, and an XML file's handler is often a browser, where XSLT and
    external entities run. HTML, PDF and images allow only their own. Fails closed: a
    type not listed is refused, and so is a kind that is not handed over.
    """
    refusal = _kind_refusal(kind)
    if refusal is not None:
        return refusal
    said = mime.split(";", 1)[0].strip().lower()
    if not said:
        return "the file's type could not be read"
    if kind in _TEXT_KINDS:
        if said in _REFUSED_TEXT_TYPES:
            return f"the file's type is {said}, which can be run"
        if said in _TEXT_TYPES:
            return None
        if _EXECUTABLE_TYPE.fullmatch(said):
            return f"the file's type is {said}, which can be run"
        return f"the file's type is {said}, which is not a text type that is opened"
    if said in _MIME[kind]:
        return None
    return f"the file's type is {said}, and {kind.value} is {' or '.join(sorted(_MIME[kind]))}"


def launch_path_refusal(resolved: str) -> str | None:
    """
    Why the resolved path may not be the one argument of the opener, or None.

    For an ORIGINAL. The path descends from names in the file system, so it can hold
    what the written text did not: a symlink's target may contain a newline. It must be
    absolute (which also keeps it from beginning with ``-`` and being read as an
    option) and hold none of the characters ``links`` refuses, and a space is allowed:
    it is one argument, not a separator. A ``file:`` URI is
    never what is handed over, and it is not absolute.
    """
    if not resolved.startswith("/"):
        return "the path is not absolute"
    if len(resolved) > MAX_LENGTH:
        return f"the path is longer than {MAX_LENGTH} characters"
    return _unsafe(resolved, "the resolved path")


# ---------------------------------------------------------------------------
# What is handed over
# ---------------------------------------------------------------------------


def copy_name(kind: Kind, content: bytes) -> str | None:
    """
    The name of the private copy of ``content``: sixteen hex digits of its SHA-256 and
    the extension of our table for ``kind``. None for a kind that is never handed over.

    No character of the model's path is in it, so a leading ``-``, a newline or a bidi
    override in the name it wrote cannot reach an argv.
    """
    extension = _COPY_EXTENSION.get(kind)
    if extension is None:
        return None
    return f"{hashlib.sha256(content).hexdigest()[:16]}.{extension}"


_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "form-action 'none'; base-uri 'none'"
)
_POLICY_META = f'<meta http-equiv="Content-Security-Policy" content="{_POLICY}">'.encode("ascii")
# A doctype ends at the first ``>``, and holds no control byte but white space: an
# ESC in one is how ISO-2022 switches character sets inside it.
_DOCTYPE = re.compile(rb"[ \t\n\r\x0c]*<!doctype[^>\x00-\x08\x0b\x0e-\x1f]*>", re.IGNORECASE)

# `http-equiv=refresh` in any quoting or case, anywhere in the bytes, a comment or a
# string included: failing closed is cheaper than parsing. A value that begins a
# character reference (`&#114;efresh`) is read as a refresh too, because a browser
# decodes it.
_REFRESH = re.compile(rb"http-equiv\s*=\s*[\"']?\s*(?:refresh|[^\"'\s>]*&)", re.IGNORECASE)
_ESCAPE = b"\x1b"


def page_refusal(html: bytes) -> str | None:
    """
    Why the page ``html`` may not be handed to a browser as a copy with a policy in it,
    or None. It is asked of the copy route only: an original is not given a policy, and
    its own scripts can navigate. A policy cannot stop a navigation, and a page that holds
    a meta refresh leaves the copy for its original on its own, with no click: the
    original runs its scripts. A page that holds an ESC byte can switch an ISO-2022
    decoding, and with it read the policy as something else. Both are searched over every
    byte, so a caller that has only the head of a file should ask again of all of it.
    """
    if _ESCAPE in html:
        return "the page holds an escape byte, which can switch its character set"
    if _REFRESH.search(html) is not None:
        return "the page redirects itself (a meta refresh), which no policy stops"
    return None


def with_csp(html: bytes) -> bytes:
    """
    ``html`` with a Content-Security-Policy meta element in front of everything the
    page holds: no script, no network (``default-src 'none'``; inline style and
    ``data:`` images only), no form submission and no ``<base>``.

    The result always begins with a UTF-8 byte order mark, whether ``html`` had one or
    not (it is not doubled), which a browser prefers to any ``<meta charset>``: the page
    cannot pick a decoding that reads the policy as something else. The policy follows,
    after the doctype when the page opens with one, which keeps standards mode. Nothing
    else is skipped: no comment and no element is stepped over, because a script before
    the policy runs before the policy. A page that has its own policy keeps it, and both
    apply. A link click in the page still navigates, which no policy stops, and a meta
    refresh does it unasked: ``page_refusal`` is what keeps a page that holds one from
    being copied.
    """
    rest = html.removeprefix(_BOM)
    found = _DOCTYPE.match(rest)
    at = found.end() if found else 0
    return _BOM + rest[:at] + _POLICY_META + rest[at:]
