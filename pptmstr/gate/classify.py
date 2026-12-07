"""
Whether a tool call may run unattended, under the caller's rung (``classify``).

The rule is fail-closed. An unrecognised tool requires approval, because the tool
this orchestrator has never heard of is precisely the one that should not run
unreviewed, and an allowlist that defaults open stops being an allowlist the first
time the SDK adds a tool.

No SDK and no UI. The disk it touches is ``gate.reach``'s: every call it would
admit by a reading or writing tool's name is first measured against the records
there.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, assert_never

from .. import trust
from ..model import written_path
from ..plugins import SKILLS as _SHIPPED_SKILLS
from ..shellscan import is_read_only
from .policy import Disposition, Policy
from .reach import (
    _place,
    _spellings,
    channels_read,
    channels_written,
    grants_written,
    records_read,
    records_written,
    settings_written,
)
from .tools import (
    AUTO,
    AUTONOMOUS_AUTO,
    BUS_AUTO,
    FILE_READS,
    REVIEW,
    SESSION_REQUEST_TOOL,
    TREE_READS,
    _dry_run,
    _reviewed_by_arguments,
)


def _cli_exempt(rest: Sequence[str]) -> bool:
    """
    Whether the path below one ``.claude`` component, as ``rest``, is one of the
    exceptions the CLI documents to its protected ``.claude`` directory
    (https://code.claude.com/docs/en/permission-modes, "Protected paths"): a file
    in one of its own git worktrees under ``worktrees/``, Markdown in a sub-agent
    memory directory (``agent-memory*/``) or in auto memory
    (``projects/<slug>/memory/``), a plan under ``plans/``, and a background
    session's scratch under ``jobs/<id>/tmp/``.

    The last three are documented for ``~/.claude`` and are exempted under any
    ``.claude``. That errs toward leaving a write to the CLI, which is the
    behaviour without this arm, never toward refusing one the CLI would run.
    """
    if not rest:
        return False
    head, markdown = rest[0], rest[-1].lower().endswith(".md")
    if head == "worktrees":
        return len(rest) >= 3
    if head.startswith("agent-memory"):
        return len(rest) >= 2 and markdown
    if head == "projects":
        return len(rest) >= 4 and rest[2] == "memory" and markdown
    if head == "plans":
        return len(rest) >= 2
    if head == "jobs":
        return len(rest) >= 4 and rest[2] == "tmp"
    return False


# The CLI's protected paths other than ``.claude``, as Claude Code 2.1.300 (the
# CLI the SDK bundles) lists them: the "Protected paths" section of
# https://code.claude.com/docs/en/permission-modes, and the lists in the bundled
# CLI's own source, which match it entry for entry. A directory is protected as
# any component of the target, a file as its last component, and ``.config/git``
# as two adjacent components; each is compared after ``_folded``.
_PROTECTED_DIRS = frozenset(
    {".git", ".vscode", ".idea", ".husky", ".cargo", ".devcontainer", ".yarn", ".mvn"}
)
_PROTECTED_RUNS = ((".config", "git"),)
_PROTECTED_FILES = frozenset(
    {
        ".gitconfig",
        ".gitmodules",
        ".bashrc",
        ".bash_profile",
        ".zshrc",
        ".zprofile",
        ".profile",
        ".zshenv",
        ".zlogin",
        ".zlogout",
        ".bash_login",
        ".bash_aliases",
        ".bash_logout",
        ".envrc",
        ".ripgreprc",
        ".mcp.json",
        ".claude.json",
        ".npmrc",
        ".yarnrc",
        ".yarnrc.yml",
        ".pnp.cjs",
        ".pnp.loader.mjs",
        ".pnpmfile.cjs",
        "bunfig.toml",
        ".bunfig.toml",
        ".bazelrc",
        ".bazelversion",
        ".bazeliskrc",
        ".pre-commit-config.yaml",
        "lefthook.yml",
        ".lefthook.yml",
        "lefthook.yaml",
        ".lefthook.yaml",
        "gradle-wrapper.properties",
        "maven-wrapper.properties",
        ".devcontainer.json",
        "pyrightconfig.json",
    }
)

# What the CLI strips from a component before comparing it (2.1.300's own
# folding): bidirectional and zero-width marks, an NTFS stream suffix after a
# colon, and trailing dots and spaces. JavaScript's ``.`` stops at these four
# line terminators and its ``$`` is the end of the string, hence the spelling.
_INVISIBLE = re.compile("[‌-‏‪-‮⁪-⁯﻿]")
_STREAM = re.compile(":[^\n\r  ]*\\Z")
_TRAILING = re.compile("[. ]+\\Z")


def _folded(part: str) -> str:
    """
    One path component as the CLI compares it: lower-cased, with dotless ``ı``
    and long ``ſ`` read as ``i`` and ``s``, and ``_INVISIBLE``, ``_STREAM`` and
    ``_TRAILING`` taken out. So ``.GIT``, ``.bashrc.`` and ``.mcp.json:x`` are
    protected as the CLI protects them, and a component that folds to nothing
    is kept as it was lower-cased.
    """
    lowered = part.lower().replace("ı", "i").replace("ſ", "s")
    stripped = _TRAILING.sub("", _STREAM.sub("", _INVISIBLE.sub("", lowered)))
    return stripped or lowered


def _protection(parts: Sequence[str]) -> str | None:
    """
    What protects a path, as its components below the directory it is measured
    from, in the words a refusal names it by; None when nothing the CLI lists
    does.

    In the CLI's order: a protected directory anywhere, then ``.config/git``,
    then the last component's name. A ``.claude`` component counts unless
    ``_cli_exempt`` exempts what follows it, and every one is asked, so a
    ``.claude`` inside an exempt worktree is still protected, and so is a
    ``.git`` or a ``.mcp.json`` there.
    """
    folded = [_folded(part) for part in parts]
    for i, part in enumerate(folded):
        if part in _PROTECTED_DIRS:
            return f"under a {part} directory"
        if part == ".claude" and not _cli_exempt(folded[i + 1 :]):
            return "under a .claude directory"
    for run in _PROTECTED_RUNS:
        width = len(run)
        if any(tuple(folded[i : i + width]) == run for i in range(len(folded) - width + 1)):
            return f"under {'/'.join(run)}"
    if folded and folded[-1] in _PROTECTED_FILES:
        return f"a {folded[-1]} file"
    return None


def _below(place: Path, base: Path) -> tuple[str, ...] | None:
    """``place``'s components below ``base``, or None when it is not below it."""
    try:
        return place.relative_to(base).parts
    except ValueError:
        return None


def protected_path_written(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this write to a path the CLI protects is refused here, or None when it
    names none.

    Every session runs with ``permission_mode="dontAsk"`` (``driver``), and in
    that mode the CLI denies an agent's write to its protected paths whatever a
    ``PreToolUse`` hook answers (the "Protected paths" table of
    https://code.claude.com/docs/en/permission-modes; measured once for ``Write``
    to ``.git/hooks/pre-commit``, ``.git/config``, ``.mcp.json`` and
    ``.claude/settings.local.json``, ``driver.AgentSession._write_region``).
    Its refusal names only "don't ask mode", so an agent reads it as something to
    retry or route around; parking it would ask the operator to approve a write
    that cannot land. So ``classify`` refuses it first, on every rung, and says
    which layer would refuse it and who can make the change.

    The four write tools only. A target is measured below ``cwd``, and one that
    is not below it is measured below the home directory, where the shell and git
    files and ``~/.claude`` live; one below neither is left to the write bound
    (``driver._escapes_write_region``) on an unattended rung and to the operator
    on an attended one. The components of ``cwd`` or of the home directory
    themselves are not asked, though the CLI asks every component: a session
    run inside a protected directory is left to the CLI, as before this arm.
    The target is asked as spelled and as it resolves, so a link into a
    protected directory is refused too. ``_cli_exempt`` keeps the CLI's own
    exceptions under ``.claude``, and Markdown in a sub-agent's memory goes on
    to ``driver._writes_memory`` for an unattended session.

    Not refused here: the protected paths that depend on how the CLI was
    started (a ``--plugin-dir``, a file passed to ``--settings``,
    ``--mcp-config`` or ``--agents``, the target of a settings file that is a
    link), which this function is not told.
    """
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    try:
        base = Path(os.path.abspath(Path(cwd or ".").expanduser()))
        home = Path(os.path.abspath(Path("~").expanduser()))
        named = Path(raw).expanduser()
        spelled = Path(os.path.abspath(base / named))
        resolved = (base / named).resolve()
        measured = (
            (spelled, ((base, "this session's"), (home, "the home"))),
            (resolved, ((base.resolve(), "this session's"), (home.resolve(), "the home"))),
        )
    except (OSError, RuntimeError, ValueError):
        return None
    for place, roots in measured:
        for root, whose in roots:
            parts = _below(place, root)
            if parts is None:
                continue
            what = _protection(parts)
            if what is None:
                break
            return (
                f"protected path: {tool_name} names {raw}, which is {what} in "
                f"{whose} directory ({root}). Claude Code refuses every agent write "
                f"there in the permission mode pptmstr runs each session in (dontAsk), "
                f"whatever this gate or an operator answers, so the call is refused "
                f"here before it reaches the CLI. The operator edits this file, outside "
                f"the session: say what it should hold and why to whoever started you, "
                f"and carry on with the rest of the work."
            )
    return None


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


def _names_file(place: Path, file: Path) -> bool:
    """
    Whether a write to ``place`` would land on ``file``: the same directory
    (``_same_directory``) and a name equal to its name case-folded, or the same
    file already (a hard link or a bind mount of it).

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


def trust_written(
    tool_name: str, tool_input: Mapping[str, Any], *, cwd: str | None = None
) -> str | None:
    """
    Why this call would write the operator's directory trust store
    (``trust.store_path``), or None when it would not.

    The store says which directories an unattended session may work in, so a
    session that wrote it would be trusting a directory for itself. ``classify``
    refuses the write on every rung rather than parking it: an operator approving
    a write into pptmstr's configuration is not reading it as a trust decision.
    pptmstr's own ``trust.grant`` is not a tool call and never comes here.

    The four write tools only. The target is placed from ``cwd``, ``~`` expanded,
    both spellings of a padded one, twice: where it leads with symlinks followed,
    and where it reads with ``..`` folded and nothing followed, since a ``..``
    after a linked component leads one place and reads as another. Each is
    measured against the store by ``_names_file``, which compares directories by
    what they are, so the store reached through a linked configuration directory,
    or spelled in another case that a case-folding filesystem would open as it,
    is refused too. The store need not exist yet. Reads are not refused: nothing
    in it is secret. ``Bash`` is bounded by the sandbox
    (``gate.sandbox.denied_trust``) and by no rung admitting a write on what a
    command says.
    """
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    try:
        base = Path(os.path.abspath(Path(cwd or ".").expanduser()))
        store = Path(os.path.abspath(trust.store_path()))
    except (OSError, RuntimeError, ValueError):
        return None
    for spelling in _spellings(raw):
        try:
            folded: Path | None = Path(os.path.abspath(base / Path(spelling).expanduser()))
        except (OSError, RuntimeError, ValueError):
            folded = None
        for place in (_place(spelling, base), folded):
            if place is not None and _names_file(place, store):
                return (
                    f"{tool_name} writes {place}, pptmstr's directory trust store "
                    f"({store}), which says which directories an unattended session "
                    f"may work in: no session writes it, so none trusts a directory for "
                    f"itself, and no approval of this call would make it one. Only the "
                    f"operator trusts a directory, when pptmstr asks them. If this work "
                    f"needs a directory trusted, say which and why to whoever started "
                    f"you, and carry on with the rest of the work."
                )
    return None


def _shipped_skill(tool_name: str, tool_input: Mapping[str, Any]) -> bool:
    """
    Whether this is a ``Skill`` call loading a skill pptmstr ships
    (``plugins.SKILLS``), which every rung admits (the operator's decision,
    2026-10-21; planning record §10.5).

    The skill is pptmstr's own text, from its own package, and loading it runs
    nothing. Any other skill keeps falling through: a user's or a project's skill
    may carry `` !`command` `` lines the CLI runs as it loads, and whether the
    ``PreToolUse`` hook sees those is unmeasured.

    The name sits at ``tool_input["skill"]`` (``Skill {"skill":
    "pptmstr:pptmstr-figures", "args": ...}``, recorded by the skill probe's live
    runs). It is compared whole against the shipped names rather than by its
    prefix, so ``pptmstr:../x``, ``pptmstr: x`` and a name with the prefix and no
    such skill all park as any other skill does.
    """
    if tool_name != "Skill":
        return False
    name = tool_input.get("skill")
    return isinstance(name, str) and name in _SHIPPED_SKILLS


# The whole of ``PERMISSIVE``'s widening: one tool, decided per command
# (2026-08-11 §1). There is no by-name admission set for this rung, so admitting a
# tool outright takes a visible branch here rather than a name appended to a
# frozenset.
#
# `Task`/`Agent` are absent deliberately: under this rung every spawn still parks,
# so each sub-agent costs its own approval. A sub-agent's calls are classified under
# this rung too (``inherits_to_subagents``, applied by the driver's ``_policy_for``),
# and that is safe because the widening is decided per command: ``is_read_only`` is
# re-run against every call a sub-agent makes, and its verdict does not weaken with
# fan-out (2026-09-24).
def _permissive_admits(tool_name: str, tool_input: Mapping[str, Any]) -> bool:
    """
    Whether ``PERMISSIVE`` admits a call that ``STRICT`` would park.

    Answers only about the widening. Everything ``AUTO`` and ``BUS_AUTO``
    already admit is decided before this is reached, and everything this
    returns False for falls through to the unchanged classification.
    """
    if tool_name != "Bash":
        return False
    command = tool_input.get("command")
    # A `Bash` call whose command is absent or is not a string is a call the
    # table has not read, so there is nothing to admit. Coercing it with `str()`
    # would classify the repr rather than the command that runs.
    return isinstance(command, str) and is_read_only(command)


def _policy_admits(policy: Policy, tool_name: str, tool_input: Mapping[str, Any]) -> bool:
    """
    Whether ``policy`` widens the gate to admit a call ``STRICT`` would park.

    A predicate rather than the frozenset of tool names this returned while there
    was one widened rung, because the two rungs no longer answer the same kind of
    question. ``AUTONOMOUS`` releases a set of tool *names*; ``PERMISSIVE``
    releases one name conditional on its *argument*, and a set of names cannot
    carry that condition. Asking "does this policy admit this call" is the one
    question both can answer, so it is the one each rung answers here.

    Still a ``match`` closed by ``assert_never``, which is the property worth
    keeping from the set-returning version: adding a ``Policy`` member and
    forgetting to say what it releases is a type error at this line rather than a
    ``KeyError`` raised on the gate path of a running session.
    """
    match policy:
        case Policy.STRICT:
            return False
        case Policy.PERMISSIVE:
            return _permissive_admits(tool_name, tool_input)
        case Policy.AUTONOMOUS:
            return tool_name in AUTONOMOUS_AUTO or _reviewed_by_arguments(tool_name, tool_input)
    assert_never(policy)


def classify(
    tool_name: str,
    tool_input: Mapping[str, Any],
    policy: Policy = Policy.STRICT,
    *,
    session_id: str | None = None,
    cwd: str | None = None,
) -> Disposition:
    """
    Whether a tool call may run unattended, under the caller's policy.

    Under ``STRICT`` and ``PERMISSIVE``, ``Task``/``Agent`` require approval
    deliberately: spawning a sub-agent is a tool call like any other, and an
    orchestrator that gates writes but not the spawning of things that write has a
    hole in it. Under ``AUTONOMOUS`` they auto-approve, because a sub-agent runs in
    the same CLI process under the same sandbox and so has the same bounded reach as
    the first agent; total fan-out is bounded by ``subagent_cap``, whose deny sits
    ahead of this function in ``driver._gate_tool_use`` and which no policy can
    widen.

    ``policy`` is a parameter and not module state, so that a session running
    relaxed cannot change what a concurrent session is gated by, and so that no
    test in this module's suite becomes order-dependent (2026-08-11 §1).

    The policy defaults to ``STRICT``, which is what makes adoption free: a call
    site passing two positional arguments gets exactly today's answers.

    A policy widens the allowlist and nothing else. It may only add *above* the
    ``REVIEW`` check and may not touch the final ``REQUIRE_APPROVAL``, which is
    reached at every policy: the tool this build has never heard of is the one that
    must not run unreviewed, whatever the operator asked for (2026-09-03 §6.1).
    Under ``AUTONOMOUS`` that final arm, a read of another session's records,
    a write into any session's and a request for a new session
    (``SESSION_REQUEST_TOOL``) are the only ways to reach ``REQUIRE_APPROVAL``,
    and a read or write of a link's conversation by path (the ``channels_read``
    and ``channels_written`` arms below), a write to the operator's settings,
    session list or team templates (``settings_written``), a write to a
    session's grants file (``grants_written``), a write to the directory trust
    store (``trust_written``) and a write to a path the CLI protects
    (``protected_path_written``) are the only ways to reach ``DENY``; every
    other call auto-approves.

    **No rung admits a read of another session's records.** ``records_read`` is
    asked of the reading tools ahead of the allowlist, and of a ``Bash`` command
    under ``PERMISSIVE``, the one rung that admits a command on what it says. A
    call it names is not admitted: it takes whatever a call that needs approval
    takes on its rung, which is the operator where one is asked and a refusal
    where none is. ``session_id`` and ``cwd`` are passed through to it and mean
    what they mean there; left out, no directory under the records is the
    caller's own.

    ``records_read`` is not asked of ``Bash`` under ``AUTONOMOUS``, because that
    rung does not admit a command on what it says: what bounds it there is the
    sandbox, which denies the records directory whole
    (``gate.sandbox.denied_records``). ``channels_read``, below, is asked of
    ``Bash`` on every rung, ``AUTONOMOUS`` included.

    **No rung and no operator opens a link's conversation by path.** A reading
    tool, or a ``Bash`` command ``shellscan`` vouches for, that ``channels_read``
    names is ``DENY`` on every rung, ahead of the records rule: a lead reads its
    links through the peer tools, which check membership (2026-11-20 link record
    R9). A write tool whose target ``channels_written`` names is ``DENY`` the same
    way, ahead of everything else, because pptmstr reads a link's log back as what
    was said on it. A write tool whose target is the operator's settings file,
    session list or a team template (``settings_written``) is ``DENY`` beside it,
    because pptmstr reads each as what the operator chose. A write tool whose
    target is any session's grants file (``grants_written``) is ``DENY`` beside
    those, because that file says what a session may run without asking, and a
    session that wrote it would be granting itself. A write tool whose target is
    the directory trust store (``trust_written``) is ``DENY`` beside those, for
    the same reason: a session that wrote it would be trusting a directory for
    itself. A write tool whose target is a path the CLI protects, below ``cwd``
    or the home directory (``protected_path_written``), is ``DENY`` after those,
    because the CLI refuses it in ``dontAsk`` whatever this answers.
    These are the six arms that answer ``DENY``, and the five write arms come
    before ``records_written``'s park, which would otherwise take the grants file
    as one more record.

    **No rung admits a write into any session's records, the caller's own
    included.** ``records_written`` is asked of the four write tools ahead of
    everything but the ``DENY`` write arms, and ``cwd`` is
    what a relative target is measured from. The driver's write bound cannot stand
    in for it: a session whose directory contains the configuration directory has
    the records inside its region.
    """
    if channels_written(tool_name, tool_input, cwd=cwd) is not None:
        return Disposition.DENY
    if settings_written(tool_name, tool_input, cwd=cwd) is not None:
        return Disposition.DENY
    if grants_written(tool_name, tool_input, cwd=cwd) is not None:
        return Disposition.DENY
    if trust_written(tool_name, tool_input, cwd=cwd) is not None:
        return Disposition.DENY
    if protected_path_written(tool_name, tool_input, cwd=cwd) is not None:
        return Disposition.DENY
    if records_written(tool_name, tool_input, cwd=cwd) is not None:
        return Disposition.REQUIRE_APPROVAL
    # Ahead of every table and every rung: a session is started only by the
    # operator's own approve, so no policy may admit this call (``SESSION_REQUEST_TOOL``).
    if tool_name == SESSION_REQUEST_TOOL:
        return Disposition.REQUIRE_APPROVAL
    reads = tool_name in FILE_READS or tool_name in TREE_READS
    if (reads or tool_name == "Bash") and channels_read(tool_name, tool_input, cwd=cwd):
        return Disposition.DENY
    if reads or (tool_name == "Bash" and policy is Policy.PERMISSIVE):
        if records_read(tool_name, tool_input, session_id=session_id, cwd=cwd) is not None:
            return Disposition.REQUIRE_APPROVAL
    reviewed_anyway = _reviewed_by_arguments(tool_name, tool_input)
    if (
        tool_name in AUTO
        or (tool_name in BUS_AUTO and not reviewed_anyway)
        or _dry_run(tool_name, tool_input)
    ):
        return Disposition.AUTO_APPROVE
    if _shipped_skill(tool_name, tool_input):
        return Disposition.AUTO_APPROVE
    if _policy_admits(policy, tool_name, tool_input):
        return Disposition.AUTO_APPROVE
    if tool_name in REVIEW or reviewed_anyway:
        return Disposition.REQUIRE_APPROVAL
    # Unknown, including every MCP tool this build has never seen.
    return Disposition.REQUIRE_APPROVAL
