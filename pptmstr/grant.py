"""
A grant as a value: a command template the operator typed at launch, which an
agent may later run without anyone reading that run.

A granted run happens outside the sandbox, as the operator, with nobody reading
it. A shell string is not enough to say what will run there, because the program
also reads its working directory, its environment and the files the session can
write. A grant therefore fixes the program, its argument vector and, through
``refuse_workdir``, its working directory. The agent may only fill named holes,
each one whole argument held to a pattern. The design and the reasoning behind
each refusal are in
``planning/2026-11-20-commands-are-granted-and-say-what-they-write.md`` (R1, R2).

Everything here is pure. Resolving a program needs a ``PATH`` lookup and a
symlink resolution. Both are passed in (``which``, ``realpath``), so the caller
supplies the IO and a test supplies a table.

Syntax, one template per line, split on whitespace with no quoting:

    [NAME=value ...] program arg ... {hole} ... {hole:[class]{m,n}} ...

- Leading ``NAME=value`` words are environment entries the operator types, such
  as R6's ``AWS_PROFILE=ro-infra``. They hold no holes.
- ``{name}`` is a hole with ``DEFAULT_PATTERN``. ``{name:[class]{m,n}}`` gives
  its own pattern.
- A pattern is a single bracket character class with a length bound, and nothing
  else. This is narrower than a regular expression on purpose: R2 asks whether a
  pattern "excludes =". For a general regex that is a question about the language
  it matches, which is not something to decide by hand. For a character class it
  is set membership. The narrow form also leaves no room for catastrophic
  backtracking in a value check.
- A fixed argument containing a space cannot be written. Nothing the record
  proposes needs one, and adding quoting would make the operator's line
  something to parse twice.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

# R2's bound on templates per session.
MAX_TEMPLATES = 12

# R1's default hole pattern.
DEFAULT_PATTERN = "[A-Za-z0-9._/-]{1,200}"

# The longest a hole may be made to admit. A value is one argument of a command
# the operator never reads, so a value this long is a payload, not a name.
MAX_HOLE_LENGTH = 1_000

_HOLE_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ENV_ENTRY = re.compile(r"([A-Z_][A-Z0-9_]*)=(.*)", re.DOTALL)
_BOUND = re.compile(r"\{(\d+),(\d+)\}")


@dataclass(frozen=True, slots=True)
class Refused:
    """
    Why a line, a set of templates, a resolution or a fill was not accepted. The
    text is pptmstr's, written to be shown to the operator or the asker as it is.
    """

    reason: str


@dataclass(frozen=True, slots=True)
class Pattern:
    """
    A hole's pattern: a value is 1+ characters of ``chars``, between ``low`` and
    ``high`` long. ``source`` is the pattern as written, for display.
    """

    source: str
    chars: frozenset[str]
    low: int
    high: int

    def admits(self, value: str) -> bool:
        return self.low <= len(value) <= self.high and all(c in self.chars for c in value)


@dataclass(frozen=True, slots=True)
class Hole:
    name: str
    pattern: Pattern


@dataclass(frozen=True, slots=True)
class Fixed:
    text: str


# One argument is a sequence of pieces. Most arguments are one ``Fixed`` or one
# ``Hole``. A hole inside an argument (``--repo={r:[a-z/]{1,40}}``) is a
# ``Fixed`` followed by a ``Hole``.
Piece = Fixed | Hole
Argument = tuple[Piece, ...]


@dataclass(frozen=True, slots=True)
class Template:
    """
    A parsed line, before its program is resolved. ``program`` is as typed:
    either a bare name, to be looked up, or an absolute path.
    """

    line: str
    env: tuple[tuple[str, str], ...]
    program: str
    args: tuple[Argument, ...]

    @property
    def holes(self) -> tuple[Hole, ...]:
        return tuple(p for arg in self.args for p in arg if isinstance(p, Hole))


@dataclass(frozen=True, slots=True)
class Grant:
    """
    A template whose program is resolved to an absolute path outside every
    directory the session can write. Only ``resolve`` builds one that has passed
    those checks. ``program`` is the path after symlinks are resolved, and is
    what runs.
    """

    template: Template
    program: str

    def argv(self, values: Mapping[str, str]) -> tuple[str, ...] | Refused:
        """
        The argument vector this grant runs with ``values`` in its holes, program
        first. Each hole yields part of exactly one argument, never more, so no
        value can add an argument.
        """
        holes = {h.name: h for h in self.template.holes}
        missing = sorted(set(holes) - set(values))
        if missing:
            return Refused(f"no value for {', '.join(missing)}")
        extra = sorted(set(values) - set(holes))
        if extra:
            return Refused(f"this grant has no hole named {', '.join(extra)}")
        for name, hole in holes.items():
            value = values[name]
            if value.startswith("-"):
                return Refused(f"the value for {name} begins with '-'")
            if not hole.pattern.admits(value):
                return Refused(f"the value for {name} does not match {hole.pattern.source}")
        out = [self.program]
        for arg in self.template.args:
            out.append("".join(p.text if isinstance(p, Fixed) else values[p.name] for p in arg))
        return tuple(out)


# -- parsing ----------------------------------------------------------------------


def parse_pattern(source: str) -> Pattern | Refused:
    if not source.startswith("["):
        return Refused(f"pattern {source!r} is not a [class]{{m,n}}")
    close = source.find("]", 1)
    if close < 0:
        return Refused(f"pattern {source!r} has no closing ]")
    body = source[1:close]
    bound = _BOUND.fullmatch(source[close + 1 :])
    if bound is None:
        return Refused(f"pattern {source!r} does not end in a {{m,n}} bound")
    low, high = int(bound.group(1)), int(bound.group(2))
    if not 1 <= low <= high <= MAX_HOLE_LENGTH:
        return Refused(f"pattern {source!r} needs 1 <= m <= n <= {MAX_HOLE_LENGTH}")
    if not body or body.startswith("^") or "\\" in body or "[" in body:
        return Refused(f"pattern {source!r}: the class must be plain characters and ranges")
    chars: set[str] = set()
    i = 0
    while i < len(body):
        if i + 2 < len(body) and body[i + 1] == "-":
            first, last = body[i], body[i + 2]
            if first > last:
                return Refused(f"pattern {source!r} has the range {first}-{last} backwards")
            chars.update(chr(c) for c in range(ord(first), ord(last) + 1))
            i += 3
        else:
            chars.add(body[i])
            i += 1
    if any(not c.isprintable() or c.isspace() for c in chars):
        return Refused(f"pattern {source!r} admits a space or an unprintable character")
    return Pattern(source, frozenset(chars), low, high)


_DEFAULT = parse_pattern(DEFAULT_PATTERN)
assert isinstance(_DEFAULT, Pattern)


def _parse_argument(word: str) -> Argument | Refused:
    pieces: list[Piece] = []
    i = 0
    while i < len(word):
        if word[i] == "}":
            return Refused(f"{word!r} has a '}}' outside a hole")
        if word[i] != "{":
            j = i
            while j < len(word) and word[j] not in "{}":
                j += 1
            pieces.append(Fixed(word[i:j]))
            i = j
            continue
        name = _HOLE_NAME.match(word, i + 1)
        if name is None:
            return Refused(f"{word!r} has a hole with no name (a-z, 0-9, _)")
        j = name.end()
        if word.startswith("}", j):
            pattern: Pattern | Refused = _DEFAULT
            i = j + 1
        elif word.startswith(":", j):
            # The pattern is the class up to its first ']', then the {m,n}
            # bound straight after it, then the hole's own '}'.
            close = word.find("]", j)
            bound = _BOUND.match(word, close + 1) if close >= 0 else None
            if bound is None or not word.startswith("}", bound.end()):
                return Refused(f"{word!r} has a hole whose pattern is not [class]{{m,n}}")
            pattern = parse_pattern(word[j + 1 : bound.end()])
            i = bound.end() + 1
        else:
            return Refused(f"{word!r} has a hole that is not {{name}} or {{name:[class]{{m,n}}}}")
        if isinstance(pattern, Refused):
            return pattern
        pieces.append(Hole(name.group(0), pattern))
    for a, b in zip(pieces, pieces[1:], strict=False):
        if isinstance(a, Hole) and isinstance(b, Hole):
            return Refused(f"{word!r} has two holes side by side, so neither value has an edge")
    return tuple(pieces)


def parse(line: str) -> Template | Refused:
    """
    One template from one line. Every refusal here is about the line alone. A
    refusal that needs to know where the session runs comes from ``resolve``.
    """
    if any(not c.isprintable() and not c.isspace() for c in line) or any(
        c in line for c in "\n\r\0"
    ):
        return Refused("the line holds a control character")
    words = line.split()
    env: list[tuple[str, str]] = []
    while words and (entry := _ENV_ENTRY.fullmatch(words[0])) is not None:
        if "{" in entry.group(2) or "}" in entry.group(2):
            return Refused(f"environment entry {entry.group(1)} holds a hole")
        env.append((entry.group(1), entry.group(2)))
        words.pop(0)
    if not words:
        return Refused("no program")
    program, rest = words[0], words[1:]
    if "{" in program or "}" in program:
        return Refused("the program cannot be a hole")
    if "/" in program and not program.startswith("/"):
        return Refused(f"program {program!r} is a relative path")
    args: list[Argument] = []
    for word in rest:
        parsed = _parse_argument(word)
        if isinstance(parsed, Refused):
            return parsed
        args.append(parsed)
    if args:
        first = args[0]
        if isinstance(first[0], Fixed) and first[0].text.startswith("-"):
            # The `_refuse_git` reason: `git -c core.pager=... log` hands git a
            # program to run before the subcommand is reached.
            return Refused(f"{first[0].text!r} is an option ahead of any subcommand")
        if any(isinstance(p, Hole) for p in first):
            return Refused("the first argument cannot be a hole: it is the subcommand")
    names = [h.name for arg in args for h in arg if isinstance(h, Hole)]
    if len(names) != len(set(names)):
        return Refused("a hole name is used twice")
    for arg in args:
        if len(arg) == 1:
            continue
        for index, hole in enumerate(arg):
            if not isinstance(hole, Hole):
                continue
            if "=" in hole.pattern.chars:
                # R2: the value would decide where an option's name ends and its
                # value begins.
                return Refused(f"hole {hole.name} is inside an argument and its pattern admits '='")
            before = "".join(p.text for p in arg[:index] if isinstance(p, Fixed))
            if before.startswith("-") and "=" not in before:
                # `-{x}` or `--{x}` hands the agent the option's name, which is
                # the thing a fixed argument list exists to withhold. Narrower
                # than R2's text, which names only the '=' case.
                return Refused(f"hole {hole.name} would be part of an option's name")
    return Template(line, tuple(env), program, tuple(args))


def parse_all(lines: Iterable[str]) -> tuple[Template, ...] | Refused:
    """
    A session's templates, one per non-blank line, or the first refusal with
    its line number. The session gets every template or none: a half-accepted set
    would let a session run with fewer grants than the operator thinks they
    typed, or more.
    """
    out: list[Template] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        parsed = parse(line)
        if isinstance(parsed, Refused):
            return Refused(f"line {number}: {parsed.reason}")
        out.append(parsed)
    if len(out) > MAX_TEMPLATES:
        return Refused(f"{len(out)} templates; a session takes at most {MAX_TEMPLATES}")
    return tuple(out)


# -- resolution -------------------------------------------------------------------


def _under(path: str, directories: Iterable[str]) -> str | None:
    """The first of ``directories`` that ``path`` is, or is inside."""
    p = PurePosixPath(path)
    for d in directories:
        if p.is_relative_to(PurePosixPath(d)):
            return d
    return None


def _writable(
    session_dir: str, writable: Iterable[str], realpath: Callable[[str], str]
) -> tuple[str, ...]:
    # Both the spelling and its resolution: a directory reached through a
    # symlink is writable under either name.
    dirs = [session_dir, *writable]
    return tuple(dict.fromkeys([*dirs, *(realpath(d) for d in dirs)]))


def resolve(
    template: Template,
    *,
    session_dir: str,
    writable: Iterable[str],
    home: str,
    which: Callable[[str], str | None],
    realpath: Callable[[str], str],
) -> Grant | Refused:
    """
    ``template`` with its program resolved to an absolute path, or why it may
    not be granted to a session in ``session_dir``.

    ``writable`` lists every directory the session can write besides
    ``session_dir`` (its sandbox's write allowlist). ``which`` is a ``PATH``
    lookup from the operator's environment. ``realpath`` resolves symlinks. The
    program is checked both as found and as resolved, because a symlink in
    ``/usr/local/bin`` that points into the session's tree runs the session's
    file.
    """
    if realpath(session_dir) == realpath(home):
        return Refused("a session launched in the home directory gets no grants")
    found = template.program if template.program.startswith("/") else which(template.program)
    if found is None:
        return Refused(f"program {template.program!r} is not on PATH")
    if not found.startswith("/"):
        return Refused(f"program {template.program!r} resolves to the relative path {found!r}")
    resolved = realpath(found)
    dirs = _writable(session_dir, writable, realpath)
    for candidate in dict.fromkeys((found, resolved)):
        inside = _under(candidate, dirs)
        if inside is not None:
            return Refused(f"program {candidate} is inside {inside}, which the session can write")
    return Grant(template, resolved)


def refuse_workdir(
    cwd: str,
    *,
    session_dir: str,
    writable: Iterable[str],
    realpath: Callable[[str], str],
) -> Refused | None:
    """
    Why a granted run may not start in ``cwd``, or None. The runner calls this
    on the directory it made, before every run. A directory the session can
    write could hold a repository whose configuration names a program to run.
    """
    if not cwd.startswith("/"):
        return Refused(f"working directory {cwd!r} is relative")
    dirs = _writable(session_dir, writable, realpath)
    for candidate in dict.fromkeys((cwd, realpath(cwd))):
        inside = _under(candidate, dirs)
        if inside is not None:
            return Refused(
                f"working directory {candidate} is inside {inside}, which the session can write"
            )
    return None
