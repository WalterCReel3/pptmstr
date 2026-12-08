"""
Where the paths a call names lead, measured against pptmstr's records.

``records_read`` says why a call would read another session's records and
``records_written`` why it would write under any session's, each by resolving
every path the call names -- ``~``, ``..`` and symlinks followed -- against the
records roots under ``settings.config_dir()``. That is the disk this module
touches, and all of it: where a path leads is a fact about the disk and not about
its spelling. Nothing here reads a file's contents or writes.

No SDK and no UI. ``gate.classify`` asks both of a call before it admits one,
and ``gate.park`` leads a queue row with what they say.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import settings
from ..model import written_path
from ..shellscan import _split_segments, is_read_only
from ..tree import placed
from .sandbox import DENIED_CREDENTIAL_FILES
from .tools import FILE_READS, TREE_READS

# The two directories pptmstr keeps sessions' records under, as names beneath
# ``settings.config_dir()``. Spelled here rather than imported from ``sessionfile``
# and ``boardsync``, though neither import would close a cycle and the store does
# not import this module: one table of the records roots, which
# ``gate.sandbox.denied_record_writes`` spells a third time, is a follow-up of
# planning/2026-11-07-board-and-gate-packages.md §2. tests/test_approval.py holds
# both to ``sessionfile.root()`` and ``boardsync.legacy_root()``.
_RECORD_ROOTS = ("sessions", "boards")

# Where briefs are written (``brief.default_root``), spelled here as the two above
# are. A root for ``records_written`` and not for ``records_read``: a
# worker reads its premises and a fork reads its parent's, and only pptmstr
# appends to them, so a tool call that writes one has rewritten what a session
# acted on. tests/test_approval.py holds it to ``brief.default_root()``.
_WRITE_ONLY_ROOTS = ("briefs",)

# Where every link's conversation is kept (``channels.log.root``), spelled here as
# the roots above are. Closed to every session's reads and writes, with no
# directory under it that is the caller's: a lead reads its own links through the
# peer tools, which check membership, writes to them only through send_to_peer,
# and only pptmstr's own writer puts anything there
# (planning/2026-11-20-a-link-owns-its-conversation.md R9).
_CLOSED_ROOTS = ("channels",)
# What a refusal under ``_CLOSED_ROOTS`` sends the agent to instead. The tool names
# are the bus's (``bus.PEER_TOOLS``); tests/test_gate_reach.py holds them to it.
_PEER_TOOLS = (
    "read what a link holds through the peer tools (read_peer_messages, "
    "read_peer_history, read_links, read_pending and read_contract), which answer "
    "only for the links this session is a member of"
)

# The operator's own files directly under ``settings.config_dir()``, each with what
# pptmstr reads it as: the settings file (``settings.settings_path``), the session
# list's bookmarks and titles (``sessions.overlay_path``), and the team templates
# directory (``template_files.templates_dir``), which counts with everything under
# it. Spelled here as the roots above are; tests/test_gate_reach.py holds each to
# the function that names it.
_OPERATOR_FILES = (
    (
        "settings.json",
        "pptmstr's settings file, read at start as what the operator admitted and marked",
    ),
    ("sessions.json", "pptmstr's session list, the operator's bookmarks and titles"),
)
_OPERATOR_ROOTS = (
    ("templates", "pptmstr's team templates, read at start as what the next team is told"),
)

# The file in each session's directory under the sessions root that holds the
# grants the session was launched with (``grantfile.FILE_NAME``). Spelled here as
# the roots above are; tests/test_gate_reach.py holds it to ``grantfile.path``.
_GRANTS_FILE = "grants.json"

# What a refusal of a write to one of the operator's files sends the agent to instead.
_SETTINGS_INSTEAD = (
    "only the operator changes it, from pptmstr's own window or their own editor. "
    "Ask the operator, with raise_decision, for the change you need"
)

# What makes a word a pattern over file names rather than one name: to bash, and
# to the CLI's ``Glob``, which reads braces as well.
_PATTERN_CHARS = frozenset("*?[{")

# The admitted commands that read the files they are handed and nothing else.
# Handed a directory each fails or reports on the directory itself, and with no
# operand each reads standard input or nothing, so none of them reads a tree and
# none reads the working directory. Every other command ``shellscan`` admits --
# ``ls``, ``du``, ``grep``, ``git``, and any row added after this was written --
# is taken to read the whole of every directory it names and of the one it runs
# in, because which flags make one descend is the binary's knowledge.
_READS_ONLY_ITS_OPERANDS = frozenset(
    {"cat", "head", "tail", "wc", "nl", "sed", "stat", "echo", "pwd", "df", "which", "cd"}
)

# The most directories a command may be running in before ``records_read`` stops
# following it. Every ``cd`` can double the count, since a ``cd`` in a pipeline or
# behind ``||`` may not have happened, and ``shellscan`` admits eight segments.
_MAX_DIRECTORIES = 64


@dataclass(frozen=True, slots=True)
class _Records:
    """
    Where sessions' records are, and which of those directories is the caller's.

    Every path is one ``_place`` produced, so a comparison here is between two
    locations and never between two spellings.
    """

    roots: tuple[Path, ...]
    own: tuple[Path, ...]

    def holding(self, place: Path) -> Path | None:
        """
        The records root ``place`` is in, the root itself included, or None when it
        is in none or is in the caller's own directory.

        The root counts because listing it names every other session, and a session
        id is the directory another session's command output is under.
        """
        if any(place == mine or mine in place.parents for mine in self.own):
            return None
        return next((r for r in self.roots if place == r or r in place.parents), None)

    def beneath(self, place: Path) -> Path | None:
        """
        The records root somewhere under ``place``, or None.
        """
        return next((r for r in self.roots if place in r.parents), None)


def _place(raw: str, base: Path) -> Path | None:
    """
    ``raw`` as one absolute path with its symlinks followed, measured from ``base``
    when it is relative, or None when the filesystem cannot say where it is.

    ``driver._located`` is the same function for the write bound and gives the same
    reasons: None for a symlink loop, a ``~user`` with no home or an embedded NUL,
    and never a raise, because every string here came from a model and an exception
    would run up through ``PreToolUse`` into the CLI.
    """
    try:
        return placed(base / Path(raw).expanduser())
    except (OSError, RuntimeError, ValueError):
        return None


def _folded(raw: str, base: Path) -> Path | None:
    """
    ``raw`` as it reads with ``..`` folded away and no symlink followed, or None when
    that cannot be spelled. Nothing here touches the disk.
    """
    try:
        return Path(os.path.abspath(base / Path(raw).expanduser()))
    except (OSError, RuntimeError, ValueError):
        return None


def _walked(raw: str, base: Path) -> Path | None:
    """
    Where ``raw`` leads as far as the filesystem can say, or None when that cannot be
    spelled: ``os.path.realpath``, which follows every symlink up to the first one
    that loops, keeps the looping link, and applies what remains. It never raises
    for a loop, on any Python.

    This is the location ``Path.resolve()`` reached for a path before it stopped
    saying that a loop is a loop: through 3.12 ``realpath`` followed by a stat that
    raises for the loop, from 3.13 ``realpath`` alone. Either way the links before
    the loop, a symlinked ancestor among them, are followed before a ``..`` is
    applied, which a fold of the letters does not do. The answer is absolute and has
    no ``..`` left in it, on every Python, so nothing is normalised after it.
    """
    try:
        return Path(os.path.realpath(base / Path(raw).expanduser()))
    except (OSError, RuntimeError, ValueError):
        return None


def _followed(raw: str, base: Path) -> Path | None:
    """
    Where ``raw`` leads once its ``..`` are folded away by their letters, with the
    links in what remains followed, or None when that cannot be spelled. This is what
    a client that normalises the string it is given and then opens the result
    reaches: ``a/../lnk/x`` through a loop ``a`` is ``lnk/x`` to it, and the kernel
    follows ``lnk``.

    The fold removes the loop, so a link after it is followed the same on every
    Python. ``_walked`` is not that: ``os.path.realpath`` keeps the looping link
    through 3.12 and does not follow what comes after it, and from 3.13 it does.
    """
    folded = _folded(raw, base)
    if folded is None:
        return None
    try:
        return Path(os.path.realpath(folded))
    except (OSError, RuntimeError, ValueError):
        return None


def _bases(cwd: str | None) -> list[Path] | None:
    """
    The directories a ``DENY`` measures a relative path from: ``cwd`` as spelled, and
    where it reaches by way of a symlink, where that really is. None when ``cwd``
    cannot be spelled.

    A path is placed the same from either, because symlinks are followed in order and
    the base's are followed first, and so is ``_walked``. A path read with ``..``
    folded and nothing followed (``_folded``) differs: ``a/../../cfg`` from
    ``<R>/work/linkwork``, a link to ``<R>/work``, is ``<R>/work/cfg`` from the
    spelling and ``<R>/cfg`` from where the kernel is. ``getcwd`` reports the second,
    so a client that folds against the process's directory and not the string the
    gate was given reads the second, while one that keeps the string reads the first.

    Asking from the second base is held by tests of ``settings_written``,
    ``channels_written`` and ``channels_read``, each from a session started in a link:
    a loop whose letters name a file only from where the kernel is, which either fold
    of its letters from there holds, and a link inside the protected tree that leads
    out, which only ``_folded`` from there holds. ``_followed`` from there is a
    fail-closed repetition that no test shows necessary, as is ``_refusable``, which
    places the path as it does from the first, and as is every reading from there in
    ``grants_written`` and ``gate.classify.trust_written``.

    ``realpath`` never raises for a loop on any Python, so a ``cwd`` that is itself
    a loop gives a second spelling like any other and no failure; such a session
    places nothing and ``tree.lies_inside_checkout`` refuses to start it, so the
    extra spelling only ever refuses more.
    """
    try:
        given = Path(os.path.abspath(Path(cwd or ".").expanduser()))
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        real = Path(os.path.realpath(given))
    except (OSError, RuntimeError, ValueError):
        return [given]
    return [given] if real == given else [given, real]


def _refusable(raw: str, base: Path) -> Path | None:
    """
    Where ``raw`` leads for a check that ``DENY``s, which is ``_place`` and, for a
    path the filesystem cannot place, ``_walked``: where the gate this one replaced
    judged it, so that nothing it refused is anything less than refused.

    A path through a symlink loop is held for the operator for want of a location,
    and a ``DENY`` is not a rule an unplaceable path may slip past: where it leads
    as far as the filesystem goes names a file nothing may write, or a conversation
    nothing may read, the answer is the same as it would be for a path that could be
    placed.

    The fall back to ``_walked`` is held by a test: one fails if ``_refusable`` falls
    back to ``_folded``, if ``_walked`` is read as ``abspath``, or if every path is
    folded.
    """
    found = _place(raw, base)
    return found if found is not None else _walked(raw, base)


def _readings(cwd: str | None) -> list[tuple[Path, Callable[[str, Path], Path | None]]] | None:
    """
    Every way a ``DENY`` reads a path from ``cwd``, as a base and the function that
    places a word from it, or None when ``cwd`` cannot be spelled. From each of
    ``_bases`` a path is read three ways, whether or not the filesystem can place it:
    where it leads (``_refusable``), its letters with ``..`` folded and no link
    followed (``_folded``), and its letters folded and then followed (``_followed``).
    A path that any one of them puts on a protected target is refused: a client that
    normalises the string it is given and opens the result reaches the second or the
    third, and the kernel the first, and which of them a tool is cannot be known from
    here. ``settings_written``, ``channels_written``, ``channels_read``,
    ``grants_written`` and ``gate.classify.trust_written`` all ask these and no
    others.

    From the as-given base a test of each check fails without any one of the three,
    and one fails if ``_place`` stands in for ``_refusable``, except ``_folded`` in
    ``trust_written``: the store is measured as spelled and as it resolves, and that
    reading is a safeguard that fails closed and that no test shows necessary. From
    the second base, see ``_bases``.
    """
    bases = _bases(cwd)
    if bases is None:
        return None
    return [(base, locate) for base in bases for locate in (_refusable, _folded, _followed)]


def _configuration() -> Path:
    """
    The directory the records roots are named under.

    Through the module and at call time, as ``sessionfile._under`` does and for its
    reason: a test redirects ``settings.config_dir``. A function of its own, taking
    nothing, so that tests/test_settings.py finds it and holds what it answers
    inside the suite's temporary tree.
    """
    return settings.config_dir()


def _records(session_id: str | None, names: tuple[str, ...] = _RECORD_ROOTS) -> _Records | None:
    """
    The records roots and the caller's own directories under them, or None when
    the configuration directory cannot be located.

    Each root is given twice when it is reached through a symlink, as it is spelled
    and as it resolves: a search rooted above the spelled one is as much a read of
    the records as one rooted above where they are.

    A session's own directory is ``<root>/<session id>`` only when that is a real
    entry of the root under that exact name. An id that is not one directory name
    -- empty, ``..``, one with a separator -- has no directory, which is
    ``journal.files.session_dir``'s rule reached by resolving rather than by listing
    the spellings. A symlink at that name is not the caller's either: what it
    leads to is judged as wherever it leads, which is what makes the link
    ``boardsync.migrate`` leaves at ``boards/<id>`` readable for the session it
    belongs to and for no other.

    With no ``session_id`` nothing is the caller's, so everything under a root is
    somebody else's.

    ``names`` are the roots, beneath the configuration directory.
    """
    try:
        spelled = [_configuration() / name for name in names]
    except (OSError, RuntimeError):
        return None
    roots: list[Path] = []
    for directory in spelled:
        resolved = _place(str(directory), Path("/"))
        if resolved is None:
            return None
        roots.extend(r for r in (resolved, Path(os.path.abspath(directory))) if r not in roots)
    own: list[Path] = []
    for root in roots:
        mine = _place(session_id, root) if session_id else None
        if mine is not None and mine.parent == root and mine.name == session_id:
            own.append(mine)
    return _Records(tuple(roots), tuple(own))


def _spellings(raw: str) -> tuple[str, ...]:
    """
    ``raw`` and, when it differs, ``raw`` without the whitespace around it.

    ``Path(" /x")`` is relative, so a padded absolute path is one name to this
    module and may be another to the tool that opens it. A write is refused over
    that disagreement (``driver._escapes_write_region``); a read is judged under
    both readings, and either one landing in the records is enough.
    """
    return (raw,) if raw == raw.strip() else (raw, raw.strip())


def _existing(place: Path) -> tuple[Path, tuple[str, ...]]:
    """
    The nearest of ``place`` and its parents that exists, and the components of
    ``place`` below it.
    """
    rest: list[str] = []
    while not os.path.exists(place) and place.parent != place:
        rest.append(place.name)
        place = place.parent
    return place, tuple(reversed(rest))


def _same_directory(a: Path, b: Path) -> bool:
    """
    Whether two absolute directory paths name one place, on a filesystem that
    folds case or one that does not.

    The nearest existing ancestor of each is compared by what it is
    (``os.path.samefile``), which a spelling in another case on a filesystem that
    folds it and a bind mount both pass. The components below that, which name
    nothing yet, are compared case-folded, because creating them on such a
    filesystem lands on the one place either spelling names.
    """
    if a == b:
        return True
    a_base, a_rest = _existing(a)
    b_base, b_rest = _existing(b)
    if [part.casefold() for part in a_rest] != [part.casefold() for part in b_rest]:
        return False
    try:
        return os.path.samefile(a_base, b_base)
    except (OSError, ValueError):
        return False


def names_file(place: Path, file: Path) -> bool:
    """
    Whether a write to ``place`` would land on ``file``: the same directory
    (``_same_directory``) and a name equal to its name case-folded, or the same
    file already (a hard link or a bind mount of it). Both are absolute.

    The name is compared case-folded on every filesystem, so on one that does not
    fold case a name differing from the file's only by case is taken for it. That
    refuses a write nobody needs and never admits one, and it does not depend on
    whether the file exists yet.
    """
    if place.name.casefold() == file.name.casefold() and _same_directory(place.parent, file.parent):
        return True
    try:
        return os.path.samefile(place, file)
    except (OSError, ValueError):
        return False


def _lies_in(place: Path, directory: Path) -> bool:
    """
    Whether ``place`` is ``directory`` or below it, each ancestor compared with it as
    ``_same_directory`` compares two directories. Both are absolute.
    """
    return any(_same_directory(each, directory) for each in (place, *place.parents))


def protected_spellings(path: Path) -> tuple[Path, ...]:
    """
    An operator file or directory as spelled and, where it differs, where it leads,
    for ``names_file`` and ``_lies_in`` to measure a place against both. ``path`` is
    absolute.

    The operator may keep the file, or a directory above it, in another tree and link
    it in. Until what the link leads to exists, ``os.path.samefile`` cannot say that a
    path there is the file, so a write spelled where the link leads is refused by the
    second spelling and not the first.
    """
    resolved = _place(str(path), Path("/"))
    return (path,) if resolved is None or resolved == path else (path, resolved)


def _fixed_part(pattern: str) -> str:
    """
    The directory a pattern cannot match outside of: its leading components up to
    the first that carries a pattern character, or all of it when none does.
    """
    cut = next((i for i, char in enumerate(pattern) if char in _PATTERN_CHARS), None)
    if cut is None:
        return pattern
    return pattern[: pattern.rfind("/", 0, cut) + 1] or "."


def _names_in(word: str) -> Iterator[str]:
    """
    Every string in one shell word that the command might read as a path: the word,
    what follows an ``=`` in it, and what follows the letter of a short option.

    Which options take a file is the binary's knowledge, so all three are offered
    for every word. A word that was never a path resolves to a name under the
    working directory that does not exist, which is in nobody's records.
    """
    yield word
    if "=" in word:
        yield word.split("=", 1)[1]
    if word.startswith("-") and not word.startswith("--"):
        yield word[2:]


def _shell_places(
    command: str, start: Path, locate: Callable[[str, Path], Path | None] = _place
) -> list[tuple[Path, bool]] | None:
    """
    Every place a ``shellscan``-admitted command reads, each with whether it is
    read as a tree, or None when one of them cannot be placed.

    Only for a command ``shellscan.is_read_only`` passed. That is what makes the
    words the arguments: such a command carries no ``$``, no substitution, no
    brace and no unquoted leading ``~``, so the only thing bash does to a word
    after ``shlex`` has read it is match a glob against file names, and
    ``_fixed_part`` is the directory that matching cannot leave. A word with a
    glob in it is therefore a tree, whatever command it is handed to.

    **A command reads its working directory, as a tree, unless it is one of
    ``_READS_ONLY_ITS_OPERANDS``.** ``grep -r token`` and ``ls -R`` name no path.

    **A command is followed through its ``cd``s, into every directory it may be
    in.** A ``cd`` in a pipeline runs in a subshell and one behind ``||`` may not
    run, so the directories before it stay candidates beside the ones after, and
    every later word is placed from each. Bash's ``cd`` drops a ``..`` from the
    spelling before it follows a symlink and the kernel does the opposite for
    every other command, so a ``cd`` adds both readings. A ``cd`` reads nothing
    itself. ``cd -`` goes to a directory only the shell knows: after one, nothing
    that depends on the working directory can be placed.

    Not followed: ``CDPATH``, which sends a relative ``cd`` somewhere this cannot
    see, and a symlink a recursive command walks through under a directory that
    is itself outside the records.

    ``locate`` places each word: ``_place``, or one of ``_readings`` for a caller that
    ``DENY``s. Whichever it is, a ``cd`` adds the directory it leads to and the
    spelling with its ``..`` dropped, and every later word is placed from each.
    """
    spelled = [start]
    lost = False
    places: list[tuple[Path, bool]] = []
    for segment in _split_segments(command):
        try:
            argv = shlex.split(segment)
        except ValueError:
            return None
        if not argv:
            continue
        moving = argv[0] == "cd"
        descends = argv[0] not in _READS_ONLY_ITS_OPERANDS
        if descends:
            if lost:
                return None
            for directory in spelled:
                here = locate(".", directory)
                if here is None:
                    return None
                places.append((here, True))
        arrived: list[Path] = []
        for word in argv[1:]:
            if moving and word == "-":
                lost = True
                continue
            for name in _names_in(word):
                fixed = _fixed_part(name)
                try:
                    relative = not Path(fixed).expanduser().is_absolute()
                except (OSError, RuntimeError, ValueError):
                    return None
                if lost and relative:
                    return None
                for directory in spelled:
                    there = locate(fixed, directory)
                    if there is None:
                        return None
                    if moving:
                        dotted = os.path.normpath(directory / Path(fixed).expanduser())
                        arrived.extend((there, Path(dotted)))
                    else:
                        places.append((there, descends or fixed != name))
        spelled.extend(p for p in dict.fromkeys(arrived) if p not in spelled)
        if len(spelled) > _MAX_DIRECTORIES:
            return None
    return places


def _named_places(
    tool_name: str,
    tool_input: Mapping[str, Any],
    base: Path,
    locate: Callable[[str, Path], Path | None] = _place,
) -> list[tuple[Path, bool]] | None:
    """
    The places a reading call names, each with whether it is read as a tree, or
    None when one of them cannot be placed. An empty list is a call that names
    nothing this function reads.

    ``locate`` places each path: ``_place``, or one of ``_readings`` for a caller that
    ``DENY``s.
    """

    def placed(raw: object, origins: list[Path]) -> list[Path] | None:
        if not isinstance(raw, str):
            return None
        found: list[Path] = []
        for spelling in _spellings(raw):
            for origin in origins:
                place = locate(spelling, origin)
                if place is None:
                    return None
                found.append(place)
        return found

    if tool_name in FILE_READS:
        raw = tool_input.get(FILE_READS[tool_name])
        # No path is a call the tool refuses for want of one, and reads nothing.
        if raw is None:
            return []
        files = placed(raw, [base])
        return None if files is None else [(place, False) for place in files]

    if tool_name in TREE_READS:
        # An absent ``path`` is the working directory, to both tools.
        trees = placed(tool_input.get("path") or ".", [base])
        pattern = tool_input.get("pattern")
        if trees is not None and tool_name == "Glob" and pattern is not None:
            # A pattern may climb out of ``path`` or be absolute, so where it can
            # match is measured from each place ``path`` may be. ``Grep``'s
            # pattern is a regular expression over contents and names no file;
            # its ``glob`` filters names under ``path`` and does not widen it.
            trees = placed(_fixed_part(pattern) if isinstance(pattern, str) else pattern, trees)
        return None if trees is None else [(place, True) for place in trees]

    if tool_name == "Bash":
        command = tool_input.get("command")
        # A command ``shellscan`` does not vouch for is one whose words are not
        # known to be its arguments, and no rung admits it on its words.
        if not isinstance(command, str) or not is_read_only(command):
            return []
        return _shell_places(command, base, locate)

    return []


def records_read(
    tool_name: str,
    tool_input: Mapping[str, Any],
    *,
    session_id: str | None = None,
    cwd: str | None = None,
) -> str | None:
    """
    Why this call would read another session's records, or None when it would not.

    pptmstr keeps what it knows of every session under one directory: the
    commands a session asked the operator to run and what they printed, the
    operator's reasons for refusing them, and its board. ``sandbox`` denies that
    directory to a contained ``Bash`` command and to nothing else -- ``Read``,
    ``Glob``, ``Grep`` and ``NotebookRead`` run in the CLI's own process, and an
    uncontained session's ``Bash`` has no sandbox -- so this is what stands
    between those and the records. ``classify`` asks it of every call it would
    otherwise admit by one of those names.

    **The rule is about where a path leads.** Each named path is resolved from
    ``cwd`` with ``~``, ``..`` and symlinks followed, and the call reads the
    records when one of them is under a records root and not under
    ``<root>/<session_id>``. The root itself is not the caller's. The legacy
    ``boards`` directory is a root on the same terms, and the link left there for
    a moved log is followed to the session it belongs to.

    **A search is a read of everything under where it starts.** ``Glob``,
    ``Grep``, a shell word with a glob in it, and every admitted shell command
    outside ``_READS_ONLY_ITS_OPERANDS`` are treated as reading the whole of each
    directory they name, so one that names a directory *containing* a records
    root -- ``~``, ``~/.config``, ``/`` -- reads the records. A pattern is
    narrowed to its leading components without a pattern character first, so
    ``Source/**/*.py`` from the home directory is a search of ``Source``. The
    price is every search rooted above the configuration directory, and for a
    shell command it is wider than it sounds: ``ls /`` lists one level and is
    treated as ``ls -R /`` would be. A session whose own ``cwd`` contains the
    records has no admitted ``ls``, ``du``, ``grep`` or ``git`` and no admitted
    glob that starts in it, and no ``Glob`` or ``Grep`` without a ``path``.

    **What cannot be placed is treated as a read.** A path with an embedded NUL,
    a symlink loop, an argument that is not text, a relative path behind a
    ``cd -``, or a configuration directory that cannot be located: each is a
    case where staying out of the records cannot be shown.

    **``session_id`` and ``cwd`` are the driver's, never the call's.** With no
    ``session_id`` no directory is the caller's and everything under a root is
    another session's. With no ``cwd`` a relative path is measured from this
    process's directory, which is where a session that named none runs
    (``driver.AgentSession._write_region``) and is the wrong base for any other.

    **Decided before the call runs**, as the write bound is: a component that
    becomes a symlink between this answer and the read is not seen. Not covered at
    all: a hard link, an MCP tool that reads files, ``WebFetch`` of a ``file:``
    URL, and ``Bash`` under ``AUTONOMOUS``, where the command is not one
    ``shellscan`` read and the sandbox is the bound.
    """
    if tool_name not in FILE_READS and tool_name not in TREE_READS and tool_name != "Bash":
        return None
    whose = "another session's" if session_id else "a session's"
    unplaced = (
        f"{tool_name} names a path this build cannot place, so it cannot be shown to "
        f"stay out of {whose} records, which pptmstr keeps apart from every other session"
    )
    try:
        base = Path(os.path.abspath(Path(cwd or ".").expanduser()))
    except (OSError, RuntimeError, ValueError):
        return unplaced
    places = _named_places(tool_name, tool_input, base)
    if places is None:
        return unplaced
    if not places:
        return None
    records = _records(session_id)
    if records is None:
        return unplaced
    mine = (
        f"this session's own are under {records.own[0]}"
        if records.own
        else "which directory under it is this session's is not known to the gate"
    )
    for place, tree in places:
        root = records.holding(place)
        if root is not None:
            return (
                f"{tool_name} reads {place}, which is in {whose} records: pptmstr "
                f"keeps every session's command output, board and refusals under "
                f"{root}, and {mine}"
            )
        root = records.beneath(place) if tree else None
        if root is not None:
            return (
                f"{tool_name} reads everything under {place}, and {whose} records are "
                f"under it: pptmstr keeps every session's command output, board and "
                f"refusals in {root}, and {mine}. Name a directory that does not "
                f"contain it"
            )
    return None


def channels_read(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this call would read a link's conversation by path, or None when it would not.

    The links' logs (``_CLOSED_ROOTS``) are placed as ``records_read`` places the
    records -- every named path resolved from ``cwd`` with ``~``, ``..`` and
    symlinks followed, the root given as spelled and as resolved, a search read as
    the whole tree under where it starts and a pattern narrowed to its fixed
    part -- and no directory under them is the caller's. ``classify`` refuses what
    this names on every rung, where ``records_read``'s answer is a park: the
    operator is not the gate on a conversation, membership is, and only the peer
    tools ask it.

    **A path is refused when any reading of it names a conversation**, placeable or
    not (``_readings``): where it leads, its letters with ``..`` folded, and its
    letters folded and then followed. ``link/../x`` through a link to a real
    directory is the log by its letters or by where it leads, and either is a
    ``DENY``. A path that cannot be placed is ``records_read``'s to hold, and it
    does, but is no way past this one. ``Bash`` is placed only when ``shellscan``
    vouches for the command, from every directory its ``cd`` may leave it in; any
    other command is bounded by the sandbox (``gate.sandbox.denied_channels``) where
    there is one, and parks where there is not.
    """
    if tool_name not in FILE_READS and tool_name not in TREE_READS and tool_name != "Bash":
        return None
    readings = _readings(cwd)
    if readings is None:
        return None
    closed = _records(None, _CLOSED_ROOTS)
    if closed is None:
        return None
    for base, locate in readings:
        for place, tree in _named_places(tool_name, tool_input, base, locate) or []:
            root = closed.holding(place)
            if root is not None:
                return (
                    f"{tool_name} reads {place}, which is under {root}, where pptmstr keeps "
                    f"every link's conversation and which no session reads by path: "
                    f"{_PEER_TOOLS}"
                )
            root = closed.beneath(place) if tree else None
            if root is not None:
                return (
                    f"{tool_name} reads everything under {place}, and every link's "
                    f"conversation is under it, in {root}, which no session reads by path. "
                    f"Name a directory that does not contain it, and {_PEER_TOOLS}"
                )
    return None


def channels_written(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this call would write into a link's conversation, or None when it would not.

    The four write tools only, their target the one ``model.written_path`` reads,
    placed as ``records_written`` places it -- from ``cwd``, ``~``, ``..`` and
    symlinks followed, both spellings of a padded one -- against ``_CLOSED_ROOTS``,
    the root itself included. No directory under it is the caller's: pptmstr reads
    a link's log back as what was said on it, so a session that wrote there would
    put words in a member's mouth, its own links included.

    Every reading of the target is asked, as ``channels_read`` asks them
    (``_readings``), whether or not it can be placed, and any one naming a link's log
    is a refusal. A target that cannot be placed is ``records_written``'s to hold,
    and it does, but a loop is no way past this one. ``Bash`` is not asked, for
    ``records_written``'s reason: a contained command is bounded by the sandbox
    (``gate.sandbox.denied_record_writes``), and no rung admits a command that
    writes on what it says.
    """
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    readings = _readings(cwd)
    if readings is None:
        return None
    closed = _records(None, _CLOSED_ROOTS)
    if closed is None:
        return None
    for spelling, (base, locate) in ((s, r) for s in _spellings(raw) for r in readings):
        place = locate(spelling, base)
        root = None if place is None else closed.holding(place)
        if root is not None:
            return (
                f"{tool_name} writes {place}, which is under {root}, where pptmstr keeps "
                f"every link's conversation and reads it back as what was said: no "
                f"session writes there. Send to a link through send_to_peer, which "
                f"pptmstr writes into the link's log, and {_PEER_TOOLS}"
            )
    return None


def settings_written(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this call would write one of the operator's files under the configuration
    directory, or None when it would not.

    Those are ``_OPERATOR_FILES`` and ``_OPERATOR_ROOTS``: ``settings.json``, which
    holds what the operator admits and marks (``admitted_connectors``, the
    read-only markings), ``sessions.json``, the session list's bookmarks and
    titles, and ``templates/``, the team templates every later launch is built
    from. pptmstr reads each as the operator's choice, so a session that wrote
    one would admit a connector for itself, or decide what the next team is told.
    ``classify`` refuses that write on every rung: under ``AUTONOMOUS`` a session
    whose directory contains the configuration directory has them inside its
    write region. pptmstr's own saves (``settings.save``,
    ``sessions.save_overlay``) are not tool calls and never come here.

    The four write tools only. Every reading of the target is asked, as
    ``channels_read`` asks them (``_readings``), whether or not it can be placed, and
    any one naming one of them is a refusal. Each place is measured by what it is,
    as ``gate.classify.trust_written`` measures the trust store: a file by
    ``names_file`` and the templates directory by ``_lies_in``, the directory itself
    included, each as spelled and as it resolves (``protected_spellings``). So a file
    reached through a linked configuration directory, spelled where a link to it
    leads before that exists, or spelled in another case that a case-folding
    filesystem (APFS) would open as it, is refused too. A target that cannot be
    placed is ``records_written``'s to hold, and a loop is no way past this one.
    Reads are not refused: nothing in them is secret. ``Bash`` is bounded by the
    sandbox (``gate.sandbox.denied_settings``) and by no rung admitting a write on
    what a command says.
    """
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    readings = _readings(cwd)
    if readings is None:
        return None
    try:
        config = Path(os.path.abspath(_configuration()))
    except (OSError, RuntimeError, ValueError):
        return None
    files = [
        (f, what) for name, what in _OPERATOR_FILES for f in protected_spellings(config / name)
    ]
    roots = [
        (d, what) for name, what in _OPERATOR_ROOTS for d in protected_spellings(config / name)
    ]
    for spelling, (base, locate) in ((s, r) for s in _spellings(raw) for r in readings):
        place = locate(spelling, base)
        if place is None:
            continue
        found = next((what for f, what in files if names_file(place, f)), None) or next(
            (what for d, what in roots if _lies_in(place, d)), None
        )
        if found is not None:
            return f"{tool_name} writes {place}, {found}: {_SETTINGS_INSTEAD}"
    return None


def grants_written(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this call would write a session's grants file, or None when it would not.

    That is ``<sessions root>/<any name>/grants.json`` (``grantfile.path``): the
    commands a session was launched allowed to run without asking, which a resume
    shows the operator to arm again. A session that wrote one would be
    granting itself a command, so ``classify`` refuses the write on every rung
    rather than parking it with ``records_written``'s other writes: an operator
    approving a write into pptmstr's own records is not reading it as a grant
    (planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R3).
    Every session's file counts, the caller's own included. pptmstr's own
    ``grantfile.write`` is not a tool call and never comes here.

    The four write tools only, their target read as ``channels_written`` reads it
    (``_readings``), against the sessions root as spelled and as it resolves: where
    the path leads with symlinks followed, where it reads with ``..`` folded and
    nothing followed, and where it leads once folded and then followed. Any one
    landing on a grants file is enough, so a name in a session's directory that is
    itself a symlink elsewhere is refused as well. The name is compared case-folded
    and the sessions root by what it is (``_same_directory``), so a spelling in
    another case that a case-folding filesystem (APFS) would open as a grants file
    is refused too. A target that cannot be placed is ``records_written``'s to
    answer. ``Bash`` is bounded by the sandbox, which denies writes to the sessions
    root whole (``gate.sandbox.denied_record_writes``).
    """
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    readings = _readings(cwd)
    if readings is None:
        return None
    records = _records(None, ("sessions",))
    if records is None:
        return None
    for spelling, (base, locate) in ((s, r) for s in _spellings(raw) for r in readings):
        place = locate(spelling, base)
        if place is None or place.name.casefold() != _GRANTS_FILE.casefold():
            continue
        if any(_same_directory(place.parent.parent, root) for root in records.roots):
            return (
                f"{tool_name} writes {place}, a session's grants file, which says what "
                f"the session may run without asking: no session writes it, its own "
                f"included. Ask the operator for a command you need with request_command"
            )
    return None


def published_secret(place: Path, region: Path) -> str | None:
    """
    Why pptmstr may not copy the file at ``place`` out of the session whose
    directory is ``region`` to another team, or None: a credential the sandbox
    keeps from the session's ``Bash``, or a dotfile of the operator's home.

    Both are resolved locations (``bus._unreadable``'s), so a symlink has already
    been followed. pptmstr copies outside the sandbox, and a contract reaches a
    peer that may run with nobody reading, so a file the session's own ``Bash``
    may not read does not leave through one
    (planning/2026-11-20-a-provider-publishes-its-contract.md, R11 and its
    addition). The records and the links' logs, which the sandbox denies as
    well, are ``records_read``'s and ``channels_read``'s to answer.

    **A dot-name under the home directory is refused when the session's
    directory is the home directory or contains it.** There every file of the
    operator's is inside the session's directory, so that bound says nothing; a
    project's own ``.github`` or ``.editorconfig`` is below a project directory
    and is not refused. The answer names the rule, never what the file holds.
    """
    try:
        home = Path(os.path.realpath(Path.home()))
    except (OSError, RuntimeError, ValueError):
        return f"{place} cannot be shown to be outside the credentials pptmstr keeps from Bash"
    for spelled in DENIED_CREDENTIAL_FILES:
        denied = {Path(os.path.abspath(home / spelled.removeprefix("~/")))}
        resolved = _place(str(home / spelled.removeprefix("~/")), Path("/"))
        if resolved is not None:
            denied.add(resolved)
        if any(place == d or d in place.parents for d in denied):
            return (
                f"{place} is under {spelled}, which the sandbox keeps from your Bash: a "
                f"credential is never published"
            )
    if region == home or region in home.parents:
        if home in place.parents:
            dotted = next((p for p in place.relative_to(home).parts if p.startswith(".")), None)
            if dotted is not None:
                return (
                    f"{place} is under {home / dotted}, a dot-name in the home directory "
                    f"and not a project's: your session's directory is the home directory "
                    f"or contains it, so the operator's own files are never published"
                )
    return None


def records_written(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this call would write under a records root, or None when it would not.

    pptmstr reads what is under the roots back as what happened: a session's
    ``session.json``, its board log, and a command's ``started.json``, ``end.json``
    and ``gone.json`` decide what the operator is shown and what a restart
    restores. Only pptmstr writes them, from its own process and never through a
    tool call, so **every** session's directory counts here, the caller's own
    included, and ``classify`` admits no write that names one on any rung.

    **Briefs are a root here and not in ``records_read``.** They are premises a
    session acts on and are read by it, and pptmstr is their only writer
    (``_WRITE_ONLY_ROOTS``).

    **The links' logs are a root here too** (``_CLOSED_ROOTS``), answered with
    ``channels_written``'s reason: pptmstr reads a link's log back as what was
    said on it, and ``classify`` refuses that write on every rung rather than
    parking it.

    The four write tools only, and their target is the one ``model.written_path``
    reads, which is the argument the write bound and the ledger read. It is placed
    as ``records_read`` places a path -- from ``cwd``, with ``~``, ``..`` and
    symlinks followed, both spellings of a padded one -- against the same roots,
    the legacy ``boards`` directory among them, and the briefs root. A target that
    cannot be placed and a configuration directory that cannot be located are each
    treated as a write into the records. A write tool that names no target is not: it opens nothing,
    and where it would be released the driver's write bound refuses it for that
    (``driver._escapes_write_region``).

    ``Bash`` is not asked. ``PERMISSIVE`` admits only a command ``shellscan`` says
    writes nothing, and ``AUTONOMOUS`` hands the command to the sandbox, whose
    write region is the session's directory: what keeps a contained command out
    of the records when that directory contains them is the sandbox's own
    configuration (``gate.sandbox.containment_settings``), not this gate.

    Decided before the call runs, with ``records_read``'s limits: a component that
    becomes a symlink afterwards, and a hard link, are not seen.
    """
    closed = channels_written(tool_name, tool_input, cwd=cwd)
    if closed is not None:
        return closed
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    unplaced = (
        f"{tool_name} names a target this build cannot place, so it cannot be shown "
        f"to stay out of pptmstr's own records"
    )
    try:
        base = Path(os.path.abspath(Path(cwd or ".").expanduser()))
    except (OSError, RuntimeError, ValueError):
        return unplaced
    records = _records(None, _RECORD_ROOTS + _WRITE_ONLY_ROOTS)
    if records is None:
        return unplaced
    for spelling in _spellings(raw):
        place = _place(spelling, base)
        if place is None:
            return unplaced
        root = records.holding(place)
        if root is not None:
            return (
                f"{tool_name} writes {place}, which is in pptmstr's own records under "
                f"{root}: pptmstr reads them back as what happened in a session, so "
                f"no agent writes there unasked, this session's own directory included"
            )
    return None
