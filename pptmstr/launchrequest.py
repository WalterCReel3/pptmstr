"""
A session one session asks the operator to start: ``request_session``
(planning/2026-11-24-a-lead-proposes-a-session.md).

Pure. What a request asks for (``Asked``), who asked (``Requester``), every
refusal a released call meets before anything is launched (``stated``,
``ceiling_refusal``), the ``LaunchSpec`` a request builds (``spec_for``), how it
ended (``Outcome``), and the documents its record holds (``request_doc``,
``outcome_doc``). The bus handler reads the call and the shell launches; the
record is written by ``launchrequestfile``.

**Only the operator's single approve on the request's own row starts anything
(S4).** The gate parks the call on every rung and stamps three keys into the
arguments it releases, over whatever the model put there: ``SEEN_AT_KEY``, the
instant of an approve sent from the row with the body whole on screen
(``ui.review.resolve``), and False for every other release; ``REQUEST_KEY``, the
id of the park; and ``ASKED_KEY``, the arguments as the agent wrote them before
any edit. A call without a seen instant is refused here, so a later change that
lets the call through some other way -- a batch, an admitting rung, a release
nobody saw -- still launches nothing and says why.

**What a request may never get (S7, S19).** Grants, or a sandbox other than
its rung's: ``spec_for`` builds ``grants=()`` and takes containment from the
rung alone (``contained``), never from the arguments. Any rung may be asked for,
``AUTONOMOUS`` included; a requester running ``AUTONOMOUS`` may not ask. Each
is checked against the arguments as released, so an operator's edit is held to
them too. An argument this tool does not take is
refused rather than ignored, so an edit that adds ``grants`` or a path is told
it did nothing.

**And no more than ``MAX_OPEN`` at once** (``open_requests``,
``count_refusal``): counted at each release from the requester's records and the
store's nodes and queue, and kept nowhere, so there is no counter to fall out of
step with either. A launched session counts while it is doing work or might be,
and not once it is at rest (``at_rest``). A request with no outcome on record
stops counting only once the disk shows it cannot have launched (``Planned``;
one in place leaves nothing to show it, so it keeps counting).
**A ``FAILED`` session counts**: its client may still answer, and one that does
is an ordinary session again (``model.FINAL_STATES``), so only what is closed or
idle stops counting.

**The links it is started with (S13)** (``links_stated``, ``resolve_links``):
the agent names a peer only as itself (``SELF``) or by the name of one of its
own live links, whose other member is the peer -- never by a session id, so
no refusal can tell it which sessions exist. With none named it gets one link
to itself, the author. The operator may add any running session by editing the
row (``ToSession``), and only the operator writes a charter or a link's name.
Each link is checked against the store at park and again at release.

**A request is for a new worktree (``branch``) or for a session in place
(``directory``, no branch):** the session starts in an existing directory and
manages its own worktrees. The holds that do not depend on a worktree being made
apply to it as to a worktree (``app._measure_in_place``).

Nothing here names or checks a role: who may ask is a question about the
requester's node, rung and directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import unicodedata
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, assert_never

from . import templates
from .channels.records import LinkRefusal, is_channel_name
from .gate.policy import Policy, requires_containment
from .model import (
    EFFORT_LEVELS,
    AgentState,
    Effort,
    InPlace,
    LaunchSpec,
    LinkAsked,
    NewClone,
    NewWorktree,
    NodeId,
    Snapshot,
)

# The tool's name on the bus, and as the gate is handed it. ``gate.tools``
# spells the qualified name again for its reason (no import from pptmstr), and
# tests/test_launch_requests.py holds the two together.
TOOL_NAME = "request_session"
QUALIFIED = f"mcp__pptmstr__{TOOL_NAME}"

# The keys the gate stamps into a released call of this tool
# (``driver.AgentSession._stamp_bus_call``), overwritten on every call for
# ``bus.EDITED_KEY``'s reason: the model can write them and gains nothing.
SEEN_AT_KEY = "_seen_at"
REQUEST_KEY = "_request_id"
ASKED_KEY = "_asked"

# The arguments the tool takes. Every other key an agent or an edit can put in
# the call is refused (``stated``), but for the gate's stamps.
ARGUMENTS = (
    "branch",
    "task",
    "reason",
    "template",
    "model",
    "effort",
    "policy",
    "links",
    "repo",
    "base",
    "directory",
)

# The arguments the tool takes that the requester is not told of: the operator's remedies
# on a held row set them (``model.Edit``), and only the operator can: the gate takes them
# out of a requester's call (``without_operator_arguments``), and the release of a plan
# that one asked for refuses a call the operator did not edit. ``bus.REQUEST_SESSION``'s
# schema holds ``ARGUMENTS`` and not these (tests/test_spinoff_clone.py pins the two apart).
OPERATOR_ARGUMENTS = ("checkout",)


def without_operator_arguments(args: Mapping[str, Any]) -> dict[str, Any]:
    """
    ``args`` as a requester's call is read, less the arguments only the operator sets
    (``OPERATOR_ARGUMENTS``). A requester that guesses one gets what one that omitted it
    gets: the gate takes them out of the call before it parks
    (``driver.AgentSession._gate_tool_use``), so the row, the gate's record of what the
    agent asked, and the release all carry only what the operator's own edit adds, and
    the edit stamp says so. Pure.
    """
    return {k: v for k, v in args.items() if k not in OPERATOR_ARGUMENTS}


# What ``checkout`` may be: the one kind of checkout a request does not get by default.
CLONE = "clone"

# Every key ``driver.AgentSession._stamp_bus_call`` writes into a released call of
# this tool: ``bus.FROM_KEY``, ``bus.EDITED_KEY`` and ``bus.CALLED_AT_KEY``,
# spelled here because ``bus`` imports this module, and the three above.
# tests/test_launch_requests_ceiling.py holds the list to what the gate writes. Any
# other key starting with an underscore is refused like any unknown argument.
GATE_STAMPS = ("_from", "_edited", "_called_at", SEEN_AT_KEY, REQUEST_KEY, ASKED_KEY)

# How long a branch name and a reason may be. The task is the session's whole
# brief and is bounded by the bus's text limit, which the handler applies.
MAX_BRANCH_CHARS = 200
MAX_REASON_CHARS = 2_000
# PATH_MAX on Linux: a longer ``repo`` names no directory.
MAX_REPO_CHARS = 4096
# A ``base`` is one branch name or commit id, as ``branch`` is.
MAX_BASE_CHARS = 200

# A park's id as ``ids.pending`` makes it: eight characters of the session id,
# a dash, and the call's tool_use_id. It names the record's directory, so
# nothing that could climb out of one is accepted.
_REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}")

# Said when a released call carries no seen instant. Its own sentence because
# the requester can do something about it: nothing, which is the point.
UNSEEN = (
    "A session is started only by the operator approving this request on its own "
    "row with the request whole on screen, and this call was not released that way "
    "(a batch approve, or a release nobody saw). Nothing was launched and nothing "
    "was recorded; ask again if the session is still wanted."
)

# What a text over its limit is told to do instead, unless its tool says otherwise.
OVER_ADVICE = "Split it across more than one call, or put it in a file and name the path."


def length_refusal(what: str, text: str, limit: int, advice: str = OVER_ADVICE) -> str | None:
    """
    Why ``text`` is too long to be accepted as ``what``, or None when it is not.

    Refused and not cut, for the tools that hold nothing while they refuse: the
    author still has the text and sends less of it. The sentence states the
    limit and the two ways to stay under it, because a refusal that says only
    "too long" is answered with the same text one word shorter.

    Here rather than in ``bus``, which words every tool's length refusal with
    it, so that a request's task can be refused in the same words at park
    (``app._measure_request``) as at release. Pure.
    """
    if len(text) <= limit:
        return None
    return f"{what} is {len(text)} characters and the limit is {limit}. {advice}"


# Said of a request from a session that was itself started from one
# (``LaunchSpec.from_request``): requests are one deep, so every requested
# session is one approve from a session the operator started. "If you have
# one" because a request may name links that leave out its requester.
FROM_A_REQUESTED_SESSION = (
    "A session started from a request cannot request another session, so nothing was "
    "launched. Ask the session that requested you to request it instead, over your "
    "link to it if you have one."
)

# A task the CLI would read as a slash command. The task is sent verbatim as the
# new session's first user prompt (``AgentSession.run``'s opening), and the CLI
# runs a prompt opening with "/" as a skill or built-in command -- one that never
# passes the PreToolUse gate -- so the requester would be choosing what the
# operator's CLI executes.
SLASH_REFUSED = (
    "task starts with a slash, which the new session's CLI would run as a slash command "
    "rather than read as its brief, so nothing was launched. Start the brief with prose; "
    "a slash command the session needs is the operator's to type in it."
)

# Skipped before looking for the slash: whitespace, and every format (Cf) or
# space-separator (Zs) character. How the CLI trims a prompt before deciding it
# is a command is unmeasured, so anything invisible counts as possibly trimmed
# -- U+FEFF, U+200B and U+2060 among them -- and the rule refuses rather than
# guesses.
_INVISIBLE_CATEGORIES = frozenset({"Cf", "Zs"})


def _opens_with_slash(task: str) -> bool:
    """Whether the first visible character of ``task`` is "/"."""
    for ch in task:
        if ch.isspace() or unicodedata.category(ch) in _INVISIBLE_CATEGORIES:
            continue
        return ch == "/"
    return False


# Said of a key that names where the session runs: nobody names that for a worktree,
# though a request may name the checkout its worktree is made from, or, with no
# branch, the existing directory to start in (``directory``).
_NO_DIRECTORY = (
    "the session runs in a new worktree pptmstr places, never in a named directory; "
    "name the checkout to make it from with repo, or, to start it in an existing "
    "directory with no new branch or worktree, give directory and no branch"
)

# The keys an edit or an agent is most likely to add, each with why a request
# does not carry it. Any other unknown key is refused with the general sentence.
_NOT_CARRIED = {
    "grants": (
        "grants are typed by the operator in New Task, where launch_grants is on in "
        "settings.json, never carried by a request"
    ),
    "containment": "containment follows from the requester and the rung, never an argument",
    "cwd": _NO_DIRECTORY,
    "path": _NO_DIRECTORY,
    "charter": "a charter is the operator's, typed into a link when the row is edited",
}

# How to name a checkout, said wherever a request has none to make its
# worktree from.
NAME_A_REPO = (
    "name the checkout to make it from with the repo argument: the absolute path of "
    "a git checkout's top level"
)


def is_request_id(raw: object) -> bool:
    """Whether ``raw`` can name a request's directory (``_REQUEST_ID``)."""
    return isinstance(raw, str) and _REQUEST_ID.fullmatch(raw) is not None


def rung(policy: Policy) -> int:
    """
    Where ``policy`` stands on the ladder, ordered as ``Policy`` is: by how much
    is released. A ``match`` closed by ``assert_never``, so a new rung is placed
    here before any request can ask for it.
    """
    match policy:
        case Policy.STRICT:
            return 0
        case Policy.PERMISSIVE:
            return 1
        case Policy.AUTONOMOUS:
            return 2
    assert_never(policy)


# The rungs, highest first: what ``highest_allowed`` walks down.
_RUNGS_DOWN = tuple(sorted(Policy, key=rung, reverse=True))


def holds_own(policy: Policy, own: bool) -> bool:
    """
    Whether a session at ``policy`` is held for starting in pptmstr's own
    repository, ``own`` being whether the repository (or directory) it would start
    from is that: a rung that writes unattended (``requires_containment``) there.
    The one predicate the refusals (``app._holds_own_repository``) and the rung the
    row offers instead (``highest_allowed``) both read, so the two cannot drift.
    """
    return own and requires_containment(policy)


def highest_allowed(asked: Policy, own: bool) -> Policy:
    """
    The highest rung at or below ``asked`` that ``holds_own`` does not hold: ``asked``
    itself when it is not held. Pure; ``app`` supplies ``own``. Today that is
    ``PERMISSIVE`` for an own repository asked for ``AUTONOMOUS``, and ``asked`` for
    every other rung; ``STRICT`` is held for nothing, so there is always an answer.
    """
    return next(
        each for each in _RUNGS_DOWN if rung(each) <= rung(asked) and not holds_own(each, own)
    )


@dataclass(frozen=True, slots=True)
class Asked:
    """
    A request's arguments, read. ``task`` is the new session's first message and
    its whole brief, exactly as New Task's text is; ``reason`` is why, shown to
    the operator and kept in the record. ``template``, ``model`` and ``effort``
    are shape and cost, never permission; ``policy`` is the rung asked for.
    ``links`` are the peers the new session is to be linked to, as named; None
    when none were named, which is one link to the author (``resolve_links``),
    and ``()`` when the request asked for none.

    ``repo`` is the checkout the new worktree is made from, as an absolute
    path, or None for the requester's own directory (``checkout_of``). It names
    a source and never a destination: pptmstr still places the worktree
    (``worktree.place``), so a request for a worktree names no path the session
    runs in.

    **A request is for a new worktree or for a session in place, never both.**
    ``branch`` names the new branch of a worktree, and ``directory`` is the
    existing directory, absolute, a session starts in with no new branch or
    worktree: it then manages any worktrees itself. Exactly one is set
    (``stated`` refuses the other cases), and neither ``repo`` nor ``base``
    accompanies ``directory``, since both are about the worktree it makes none of.

    ``base`` is the branch or commit, in that checkout's main repository, the new
    branch starts from, or None for the checkout's ``HEAD``. It is a name, and the
    commit it is is pinned when the request parks (``app._measure_request``) and
    shown on the row.

    ``checkout`` is ``CLONE`` when the new session's checkout is to be a separate
    clone with its own ``.git`` instead of a linked worktree, and None otherwise. It
    is the operator's remedy for a request on pptmstr's own repository
    (``model.Edit``, ``app._own_hold``), and only the operator's edit sets it: it is
    not advertised to the requester (``OPERATOR_ARGUMENTS``), and the gate takes it
    out of a requester's call (``without_operator_arguments``). The row shows the
    clone and what is unmeasured about it, and nothing but pptmstr's own repository,
    as pptmstr locates it, is ever cloned (``app._clone_source``).
    """

    branch: str | None
    task: str
    reason: str
    template: str | None = None
    model: str | None = None
    effort: Effort | None = None
    policy: Policy = Policy.STRICT
    links: tuple[Named, ...] | None = None
    repo: str | None = None
    base: str | None = None
    directory: str | None = None
    checkout: str | None = None

    @property
    def label(self) -> str:
        """
        What names the new session where a name is needed (its links): the
        branch, or the last component of the directory it starts in.
        """
        if self.branch is not None:
            return self.branch
        return os.path.basename((self.directory or "").rstrip(os.sep)) or "session"


@dataclass(frozen=True, slots=True)
class Requester:
    """
    The session that asked, as its live ``AgentSession`` says at release:
    ``policy`` is the rung it runs under now, not the one it was launched with;
    ``contained`` is whether its CLI process was started with containment;
    ``cwd`` is its directory, the checkout the new worktree is made from when
    the request names no ``repo``; and
    ``subagent_cap`` is how many sub-agents it may run at once, the ceiling of
    the new session's. Left out, the cap is 0: a session that may not spawn,
    which is the answer that widens nothing.
    """

    node: NodeId
    policy: Policy
    contained: bool
    cwd: str | None
    subagent_cap: int = 0


def _text(args: Mapping[str, Any], key: str) -> str | None:
    raw = args.get(key)
    return raw if isinstance(raw, str) else None


# Characters ``git check-ref-format --branch`` accepts in a name that a shell reads as
# more than a letter: substitution, command separators, redirection, quoting,
# grouping, a comment, history. A requested branch holds none, since its name is set
# into commands the operator runs (``fetch_command``) and into paths; New Task takes
# what the operator types.
SHELL_METACHARACTERS = "$()<>;|&`{}#'\"\\!"


def stated(args: Mapping[str, Any]) -> Asked | str:
    """
    The request ``args`` makes, or the sentence it is refused with.

    Read from the arguments as released, so an operator's edit meets every
    refusal an agent's call does. A key this tool does not take is refused, not
    ignored: an edit that put ``grants`` in the call would otherwise read as
    granted on the row and launch without them.
    """
    unknown = sorted(
        k
        for k in args
        if k not in ARGUMENTS and k not in OPERATOR_ARGUMENTS and k not in GATE_STAMPS
    )
    if unknown:
        said = "; ".join(
            f"{k}: {_NOT_CARRIED.get(k, 'not an argument of this tool')}" for k in unknown
        )
        return f"This request carries what request_session does not take ({said})."
    branch_text = (_text(args, "branch") or "").strip()
    directory = _optional(args, "directory")
    if isinstance(directory, _Bad):
        return directory.said
    if not branch_text and directory is None:
        return (
            "branch is required: the name of the new branch the session's worktree is on "
            "(or directory, with no branch, to start the session in an existing directory)."
        )
    if branch_text and directory is not None:
        return (
            "branch and directory are two requests: a branch is made into a new worktree "
            "and directory is an existing place to start in, with no branch or worktree. "
            "Give one."
        )
    if directory is not None and _not_a_path(directory):
        return (
            "directory must be an absolute path, on one line: the existing directory the "
            "new session starts in."
        )
    branch: str | None = branch_text or None
    if branch is not None and (len(branch) > MAX_BRANCH_CHARS or any(c.isspace() for c in branch)):
        return f"branch must be one name with no spaces, at most {MAX_BRANCH_CHARS} characters."
    if branch is not None and any(c in SHELL_METACHARACTERS for c in branch):
        return (
            f"branch must not hold a character a shell reads ({SHELL_METACHARACTERS}): git "
            "accepts them in a name, and the name is typed into commands and paths the "
            "operator runs. Name it with letters, digits and - _ . / only."
        )
    task = (_text(args, "task") or "").strip()
    if not task:
        return "task is required: it is the new session's first message and its whole brief."
    if _opens_with_slash(task):
        return SLASH_REFUSED
    if "\n" not in task:
        return (
            "task is one line, and it is the new session's whole brief -- give it more "
            "than one line, as New Task asks of the operator."
        )
    reason = (_text(args, "reason") or "").strip()
    if not reason:
        return "reason is required: why this session should exist, for the operator to read."
    if len(reason) > MAX_REASON_CHARS:
        return f"reason is {len(reason)} characters and the limit is {MAX_REASON_CHARS}."
    template = _optional(args, "template")
    if isinstance(template, _Bad):
        return template.said
    if template is not None and templates.by_name(template) is None:
        known = ", ".join(templates.names())
        return f"template {template!r} is not one this window has; it has: {known}."
    model = _optional(args, "model")
    if isinstance(model, _Bad):
        return model.said
    effort_raw = _optional(args, "effort")
    if isinstance(effort_raw, _Bad):
        return effort_raw.said
    effort: Effort | None = None
    if effort_raw is not None:
        if effort_raw not in EFFORT_LEVELS:
            return f"effort must be one of {', '.join(EFFORT_LEVELS)}, or omitted."
        effort = effort_raw  # type: ignore[assignment]
    policy_raw = _optional(args, "policy")
    if isinstance(policy_raw, _Bad):
        return policy_raw.said
    policy = Policy.STRICT
    if policy_raw is not None:
        try:
            policy = Policy(policy_raw.strip().lower())
        except ValueError:
            names = ", ".join(p.value for p in Policy)
            return f"policy must be one of {names}, or omitted for strict."
    links = links_stated(args.get("links"))
    if isinstance(links, str):
        return links
    repo = _optional(args, "repo")
    if isinstance(repo, _Bad):
        return repo.said
    if repo is not None and _not_a_path(repo):
        return (
            "repo must be an absolute path, on one line: the top level of the git "
            "checkout the new worktree is made from. Omit it to use your own directory."
        )
    base = _optional(args, "base")
    if isinstance(base, _Bad):
        return base.said
    if base is not None and (
        len(base) > MAX_BASE_CHARS
        or base.startswith("-")
        or any(c.isspace() or ord(c) < 32 or c == "\x7f" for c in base)
    ):
        return (
            f"base must be one branch name or commit with no spaces, at most "
            f"{MAX_BASE_CHARS} characters, and not starting with a dash. Omit it to "
            "start from the checkout's HEAD."
        )
    if directory is not None and (repo is not None or base is not None):
        return (
            "repo and base choose the checkout a new worktree is made from and where its "
            "branch starts, and directory starts the session in an existing directory "
            "and makes no worktree: give directory alone."
        )
    checkout = _optional(args, "checkout")
    if isinstance(checkout, _Bad):
        return checkout.said
    if checkout is not None and checkout != CLONE:
        return f"checkout is {CLONE!r} or omitted."
    if checkout is not None and directory is not None:
        return (
            "checkout makes the new worktree a separate clone, and directory starts the "
            "session in an existing directory and makes no worktree: give directory alone."
        )
    return Asked(
        branch=branch,
        task=task,
        reason=reason,
        template=template,
        model=model,
        effort=effort,
        policy=policy,
        links=links,
        repo=repo,
        base=base,
        directory=directory,
        checkout=checkout,
    )


def _not_a_path(path: str) -> bool:
    """Whether ``path`` is not one absolute path on one line, of a length a path can have."""
    return (
        not os.path.isabs(path)
        or len(path) > MAX_REPO_CHARS
        or any(ord(c) < 32 or c == "\x7f" for c in path)
    )


def checkout_of(requester: Requester, asked: Asked) -> str | None:
    """
    The directory a request's git is asked of: the ``directory`` a session in
    place starts in, else the checkout a worktree is made from -- the ``repo`` it
    names, or the requester's own directory when it names none. None when
    nothing names one and the requester has none. Every git call a request makes
    runs here (``app._measure_request``, ``app._plan_requested``), so this is the
    one place the choice is made.
    """
    if asked.directory is not None:
        return asked.directory
    return asked.repo if asked.repo is not None else requester.cwd


@dataclass(frozen=True, slots=True)
class _Bad:
    said: str


def _optional(args: Mapping[str, Any], key: str) -> str | None | _Bad:
    """An optional text argument: None when absent, null or blank."""
    raw = args.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str):
        return _Bad(f"{key} must be text, or omitted.")
    return raw.strip() or None


# -- links (S13) ----------------------------------------------------------------------

# How a request names its own session among its links. Not a name a channel can
# have (``channels.records.is_channel_name``), so it is never one of the
# requester's link names read another way.
SELF = "@self"

# How many links one request may ask for. New Task's rows have no bound of their
# own; this one keeps a request's reply and its record short.
MAX_LINKS = 8

# The keys of a link the operator adds on the row (``ToSession``).
_OPERATOR_LINK_KEYS = frozenset({"session", "name", "charter"})


@dataclass(frozen=True, slots=True)
class Itself:
    """A link to the requester: the author of the request."""


@dataclass(frozen=True, slots=True)
class ByLink:
    """
    A link to the peer at the other end of the requester's own live link
    called ``name``. The way an agent names a peer: through a link it is on,
    never by an id.
    """

    name: str


@dataclass(frozen=True, slots=True)
class ToSession:
    """
    A link to the session ``session``, with the channel ``name`` (None for one
    pptmstr chooses) and ``charter``: what the operator adds by editing the
    row. Never the agent's: one it wrote is refused (``resolve_links``).
    """

    session: str
    name: str | None = None
    charter: str = ""


Named = Itself | ByLink | ToSession


def links_stated(raw: object) -> tuple[Named, ...] | None | str:
    """
    The links ``raw`` names -- None when it names none, so the default applies
    -- or the sentence it is refused with.

    A text entry is ``SELF`` or a link's name, with or without its ``#``. An
    object entry (``session``, and optionally ``name`` and ``charter``) is the
    operator's, read here and refused later if the agent wrote it. A text that
    is not a name a channel can have is not echoed back.
    """
    if raw is None:
        return None
    if not isinstance(raw, list):
        return f"links must be a list of your own links' names, or {SELF}, or omitted."
    if len(raw) > MAX_LINKS:
        return f"links names {len(raw)} links and a request may ask for at most {MAX_LINKS}."
    named: list[Named] = []
    for at, entry in enumerate(raw, start=1):
        if isinstance(entry, str):
            text = entry.strip()
            if text == SELF:
                named.append(Itself())
                continue
            name = text.removeprefix("#")
            if not is_channel_name(name):
                return (
                    f"link {at} is not the name of a link: name one of your own live "
                    f"links (read_links lists them), or {SELF} for yourself."
                )
            named.append(ByLink(name))
        elif isinstance(entry, Mapping):
            session = entry.get("session")
            name_raw = entry.get("name")
            charter = entry.get("charter", "")
            if (
                not set(entry) <= _OPERATOR_LINK_KEYS
                or not isinstance(session, str)
                or not session.strip()
                or not (name_raw is None or isinstance(name_raw, str))
                or not isinstance(charter, str)
            ):
                return (
                    f"link {at} is not one a request can carry: a link is named by one "
                    f"of your own links' names, or {SELF}."
                )
            named.append(ToSession(session.strip(), (name_raw or "").strip() or None, charter))
        else:
            return (
                f"link {at} is not one a request can carry: a link is named by one of "
                f"your own links' names, or {SELF}."
            )
    return tuple(named)


def links_written(asked_args: object) -> tuple[Named, ...] | None:
    """
    The links the agent itself wrote, read from the arguments the gate stamps
    as asked (``ASKED_KEY``), or None when they cannot be read -- which
    ``resolve_links`` takes as "every operator's link may be the agent's".
    """
    if not isinstance(asked_args, Mapping):
        return None
    written = links_stated(asked_args.get("links"))
    if isinstance(written, str):
        return None
    return () if written is None else written


def link_name(branch: str, request_id: str, index: int) -> str:
    """
    The name pptmstr gives the ``index``-th link of request ``request_id``: the
    branch made into a channel name, then six hex digits of a hash of the
    request and the index. The same at park and at release, and chosen by
    pptmstr rather than the agent, so a name already live elsewhere is never a
    refusal that tells the requester a link it is not on exists -- short of a
    collision of the hash, which is refused without saying so.
    """
    slug = re.sub(r"[^a-z0-9._-]+", "-", branch.lower()).strip("-._")[:40] or "session"
    token = hashlib.sha256(f"{request_id}\0{index}".encode()).hexdigest()[:6]
    return f"{slug}-{token}"


@dataclass(frozen=True, slots=True)
class Resolved:
    """
    One link a request is started with: ``link``, as ``LaunchSpec.links``
    takes it, and ``said``, how the reply names it to the requester -- None for
    a link the operator added, which the reply does not mention.
    """

    link: LinkAsked
    said: str | None


@dataclass(frozen=True, slots=True)
class LinksRefused:
    """
    Why a request's links cannot be made: ``reply``, in words built only from
    what the requester wrote or can read on its own links, and ``detail``, the
    whole of it, for the operator's log.
    """

    reply: str
    detail: str


_AGENT_NAMED_A_SESSION = (
    "a request names a link by one of your own live links' names, or "
    f"{SELF} for yourself, and never by a session; the operator adds any other "
    "session on the row."
)
OPERATORS_LINK = (
    "a link the operator added on your request's row could not be made, so nothing was "
    "started; the operator can see why in pptmstr's log."
)


def resolve_links(
    named: tuple[Named, ...] | None,
    *,
    snap: Snapshot,
    requester: str,
    request_id: str,
    branch: str,
    written: tuple[Named, ...] | None,
) -> tuple[Resolved, ...] | LinksRefused:
    """
    The links ``named`` resolves to in ``snap`` for the root session
    ``requester``, or why they cannot be made. Asked at park, where every link
    is the agent's (``written`` is ``named``), and again at release, where
    ``written`` is what the gate stamped as asked.

    None named is one link to the author, the requester (S13). Each link is
    held to ``Snapshot.link_refusal_before`` for a session not yet started, and
    to a name no earlier link of the request has. A charter's length and the
    channel logs are the shell's to ask (``link_form.shell_refusal``).

    **The must-not-break: a requester learns nothing about a session it is not
    linked to.** A ``ByLink`` finds only a live link the requester is on, and a
    missing one is said the way ``read_links`` would not list it. A
    ``ToSession`` the agent wrote is refused without asking the store anything.
    A ``ToSession`` the operator added is refused in one sentence whatever the
    reason, and the reason goes only to ``detail``.
    """
    entries: tuple[Named, ...] = (Itself(),) if named is None else named
    agents_sessions = (
        None
        if written is None
        else frozenset(w.session for w in written if isinstance(w, ToSession))
    )
    resolved: list[Resolved] = []
    for index, entry in enumerate(entries):
        said: str | None
        name: str | None
        match entry:
            case Itself():
                peer, said, charter, name = requester, "with you", "", None
            case ByLink(name=through):
                own = next(
                    (
                        c
                        for c in snap.channels.values()
                        if c.live and c.name == through and requester in c.members
                    ),
                    None,
                )
                others = sorted(own.members - {requester}) if own is not None else []
                if len(others) != 1:
                    said_none = (
                        f"you are on no live link named #{through}; name one of your own "
                        f"live links (read_links lists them), or {SELF} for yourself."
                    )
                    return LinksRefused(said_none, said_none)
                peer, charter, name = others[0], "", None
                said = f"with the lead at the other end of your #{through}"
            case ToSession(session=session, name=name, charter=charter):
                if agents_sessions is None or session in agents_sessions:
                    return LinksRefused(
                        _AGENT_NAMED_A_SESSION,
                        f"the agent's own arguments name session {session}",
                    )
                peer, said = session, None
            case _:
                assert_never(entry)
        chosen = name if name is not None else link_name(branch, request_id, index)
        refusal = _link_refusal(snap, chosen, peer, resolved)
        if refusal is not None:
            why = refusal.value if isinstance(refusal, LinkRefusal) else refusal
            detail = f"link {index + 1} (#{chosen}, with {peer}): {why}"
            if said is None:
                return LinksRefused(OPERATORS_LINK, detail)
            return LinksRefused(_said_refusal(entry, refusal), detail)
        resolved.append(Resolved(LinkAsked(peer=peer, name=chosen, charter=charter), said))
    return tuple(resolved)


def _link_refusal(
    snap: Snapshot,
    name: str,
    peer: str,
    earlier: Sequence[Resolved],
) -> LinkRefusal | str | None:
    refused = snap.link_refusal_before(name, peer)
    if refused is not None:
        return refused
    if any(r.link.name == name for r in earlier):
        return "another link of this request has that name"
    return None


def _said_refusal(entry: Named, refusal: LinkRefusal | str) -> str:
    """
    A refusal of a link the agent named, in words it can already read: the
    peer is itself or one it is linked to, and the name is pptmstr's, so a
    clash of names is not said to be one.
    """
    if refusal is LinkRefusal.NOT_RUNNING:
        match entry:
            case ByLink(name=through):
                return (
                    f"the lead at the other end of your #{through} is not running, so "
                    f"the new session cannot be linked to it."
                )
            case _:
                return "your own session is not running, so the new session cannot be linked to it."
    return "the name pptmstr chose for one of the new session's links could not be used; ask again."


def links_said(links: Sequence[Resolved]) -> str:
    """
    What the reply to a launched request says of its links: those the
    requester named, by their new names. A link the operator added is not
    mentioned, and nothing is said when there is no link to mention.
    """
    mentioned = [f"#{r.link.name} ({r.said})" for r in links if r.said is not None]
    if not mentioned:
        return ""
    return (
        f" It is linked, as it is announced, by {'; '.join(mentioned)}. A link that "
        f"cannot be made then is left out and the session runs without it; read_links "
        f"lists the links you are on."
    )


def ceiling_refusal(requester: Requester, asked: Asked) -> str | None:
    """
    Why ``requester`` may not have the session ``asked`` describes, or None.

    A sub-agent never asks: a session is the root's to propose, as a link is.
    A requester with no recorded directory that names no ``repo`` has no
    checkout to make the worktree from, and is told to name one. No request
    is admitted from a session running ``AUTONOMOUS`` now -- the gate refuses
    one that asks under that rung, and this refuses one moved there while its
    request was parked.

    The rung asked for is not refused, ``AUTONOMOUS`` included, whatever the
    requester's own (S19): the operator sees it on the row and approves it, and
    it is sandboxed exactly when the rung requires it (``contained``).
    """
    if requester.node[1] is not None:
        return (
            "only the root of a session may ask for a new one; tell your lead what "
            "you would have asked for."
        )
    if checkout_of(requester, asked) is None:
        return (
            "your session has no recorded directory, so there is no checkout to make "
            f"the new session's worktree from; {NAME_A_REPO}."
        )
    if requester.policy is Policy.AUTONOMOUS:
        return (
            "your session is now running unattended by choice (autonomous), and a new "
            "session is started only by the operator, so this request starts nothing. "
            "Say in your result what session you would have asked for -- its branch, "
            "its task and why -- and the operator can start it from New Task."
        )
    return None


def contained(asked: Asked) -> bool:
    """
    Whether the session a request starts is contained: exactly when the rung
    asked for requires it (S19), as for every other launch. Neither the
    requester's rung nor its containment enters into it -- a requested session
    is approved by the operator on its row whatever its rung -- and it is never
    an argument.
    """
    return requires_containment(asked.policy)


# What of a base commit's tree is read for ``project_hold``, as ``git ls-tree``
# paths from the root: the directory whose settings, hooks, agents, skills and
# commands the new session's CLI loads, and the project's MCP file.
PROJECT_PATHS = (".claude", ".mcp.json")
# The settings files the CLI reads from the directory it starts in. The local
# one is not committed by the CLI's own hand, and is read all the same if it is.
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")
# The one other path under ``.claude`` a request admits, as a plain file: project
# instructions, which are a prompt and name no program. Everything else there --
# hooks, agents and skills (whose frontmatter may carry ``hooks``), skills and
# commands (whose ``!`` lines the CLI runs as shell), and whatever a later CLI
# reads -- holds, until it is measured to run nothing outside the sandbox.
_INSTRUCTIONS = ".claude/CLAUDE.md"
# The top-level keys a requester's committed settings may carry: the permission
# rules, which pptmstr's gate decides over (``permission_mode`` is ``dontAsk`` and
# ``PreToolUse`` denies what it does not admit), narrowed to
# ``PERMISSION_RULE_KEYS`` by ``settings_key_hold``. It names no program and sets
# no variable. Any other key holds, known or not, but those in
# ``STRING_SETTINGS_KEYS``, so a key a later CLI adds is held until someone reads
# what it does.
SAFE_SETTINGS_KEYS = frozenset({"permissions"})
# The keys ``permissions`` may carry, each a list of rule strings. Any other --
# ``defaultMode``, whose power over the SDK's ``--permission-mode`` is unmeasured,
# ``additionalDirectories``, which widens what the session reaches, or one a later
# CLI adds -- holds, for the same reason an unknown top-level key does.
PERMISSION_RULE_KEYS = ("allow", "ask", "deny")
# Keys admitted only when their value is a string. ``$schema`` is the JSON Schema
# URL an editor reads for completion and validation; the CLI's settings docs show
# it in their example file (https://code.claude.com/docs/en/settings, "Edit a
# settings file"), and nothing there says the CLI fetches or runs it. ``model`` is
# the model the session asks for, documented there as a string. Any other type
# holds, since what a non-string would mean is unread.
STRING_SETTINGS_KEYS = frozenset({"$schema", "model"})
# Larger than any settings file a person writes, and small enough to read at park.
MAX_SETTINGS_BYTES = 256 * 1024
_PLAIN_FILE = ("100644", "100755")


def _held_for(run_in: str, base: str | None, what: str) -> str:
    """
    A ``project_hold`` in the requester's words: the checkout the worktree is
    made from and its commit, or, with no ``base``, the directory the session
    would start in; what was found; and the way out.
    """
    if base is None:
        where = f"{run_in}, the directory the session would start in, has"
    else:
        where = (
            f"{run_in}, the checkout the worktree is made from, is at {base[:12]}, "
            "and that commit has"
        )
    return (
        f"{where} {what}; a session started from a request never loads project "
        "settings that could run a program or change its environment outside the "
        "sandbox, so it would start nothing; the operator can start this session from "
        "New Task"
    )


def project_hold(
    run_in: str,
    base: str | None,
    entries: Sequence[tuple[str, str, int | None]],
    read: Callable[[str], bytes | None],
) -> str | None:
    """
    Why the session a request would start from ``base`` must not be launched for
    what the commit's tree holds under ``PROJECT_PATHS``, or None. ``run_in`` is
    the checkout the worktree is made from (``NewWorktree.run_in``: a request's
    ``repo`` when it named one), and each reason names it. ``entries`` are
    ``(path, mode, size)`` as ``git ls-tree -l`` lists them; ``read`` gives a
    settings file's bytes by path, or None when they could not be read.

    **With no** ``base`` **the question is of a directory a session starts in**
    (``InPlace``), whose ``entries`` are what is there now, from ``lstat`` with no
    link followed, in the same modes (``"040000"`` a directory, ``"120000"`` a
    link, ``"100644"`` and ``"100755"`` plain files, anything else a mode no plain
    file has). Nothing is committed there to judge, and the CLI loads whatever is
    on the disk when it starts, so the answer holds for the moment it was read and
    the caller reads again at the launch. The reasons then say the directory
    *has* a path, and not that a commit does.

    The new worktree is checked out from ``base``, and its CLI loads the
    project's settings from it (``setting_sources`` is unset). A requester can
    commit any file there with git's plumbing without writing it on disk, so
    what is committed is what is judged, never what the checkout shows. Held:

    - ``.claude`` as anything but a directory: a link or a submodule there puts
      files under it that this listing never sees;
    - any path under ``.claude`` but the two ``SETTINGS_FILES`` and a plain
      ``.claude/CLAUDE.md``, named in the words -- so a project that commits
      agents, skills or commands cannot use requests;
    - a settings file that is not a plain file, is larger than
      ``MAX_SETTINGS_BYTES``, cannot be read, is not a JSON object, or has a
      top-level key outside ``SAFE_SETTINGS_KEYS`` but a string-valued one in
      ``STRING_SETTINGS_KEYS``, or a ``permissions`` that is not an object of
      ``PERMISSION_RULE_KEYS`` lists of strings -- named in the words.

    ``.mcp.json`` is listed and never held: every session is started with
    ``strict_mcp_config`` (``driver.AgentSession._options``), so the CLI loads
    no server but the ones pptmstr passes. Pure.
    """
    committed = "committed" if base is not None else "present"
    for path, mode, _ in entries:
        if path == ".claude" and mode != "040000":
            return _held_for(
                run_in,
                base,
                (
                    f".claude {committed} as a link or a submodule"
                    if base is not None
                    else ".claude as a link or something that is not a directory"
                ),
            )
        if not path.startswith(".claude/") or path in SETTINGS_FILES:
            continue
        if path == _INSTRUCTIONS and mode in _PLAIN_FILE:
            continue
        return _held_for(
            run_in,
            base,
            f"{path} {committed} (under .claude a request admits only settings.json and "
            "settings.local.json, holding permissions allow, ask and deny and a string "
            "model and $schema, and CLAUDE.md: hooks, agents, skills and commands there "
            "can run a program)",
        )
    for path, mode, size in entries:
        if path not in SETTINGS_FILES:
            continue
        if mode not in _PLAIN_FILE:
            return _held_for(
                run_in, base, f"{path} {committed} as something other than a plain file"
            )
        if size is None or size > MAX_SETTINGS_BYTES:
            return _held_for(run_in, base, f"{path} larger than {MAX_SETTINGS_BYTES} bytes")
        raw = read(path)
        if raw is None:
            return _held_for(run_in, base, f"{path}, which could not be read")
        held = settings_key_hold(raw)
        if held is not None:
            return _held_for(run_in, base, f"{path} {held}")
    return None


def settings_key_hold(raw: bytes) -> str | None:
    """
    What in one settings file's bytes is not admitted, as the end of a sentence
    naming the file, or None. Not JSON, or not an object, is a hold: the CLI may
    read a file this cannot, and nothing unread is admitted. Pure.
    """
    try:
        settings = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "that is not JSON this can read"
    if not isinstance(settings, dict):
        return "that is not a JSON object"
    unsafe = sorted(
        key
        for key, value in settings.items()
        if key not in SAFE_SETTINGS_KEYS
        and not (key in STRING_SETTINGS_KEYS and isinstance(value, str))
    )
    if unsafe:
        named = ", ".join(repr(key) for key in unsafe)
        admitted = ", ".join(sorted(SAFE_SETTINGS_KEYS))
        as_string = ", ".join(sorted(STRING_SETTINGS_KEYS))
        return f"setting {named} (a request admits only {admitted} and a string {as_string})"
    return _permissions_hold(settings.get("permissions", {}))


def _permissions_hold(permissions: object) -> str | None:
    """
    What in a settings file's ``permissions`` is not admitted, in
    ``settings_key_hold``'s words, or None. Only ``PERMISSION_RULE_KEYS``, each
    a list of strings, are admitted: any other key there holds, known or not.
    Pure.
    """
    admitted = (
        "inside permissions a request admits only allow, ask and deny, each a list of "
        "strings: any other key there may change the session's permission mode or the "
        "directories it reaches"
    )
    if not isinstance(permissions, dict):
        return f"setting 'permissions' that is not a JSON object ({admitted})"
    other = sorted(key for key in permissions if key not in PERMISSION_RULE_KEYS)
    if other:
        named = ", ".join(repr(f"permissions.{key}") for key in other)
        return f"setting {named} ({admitted})"
    for key in PERMISSION_RULE_KEYS:
        rules = permissions.get(key, [])
        if not isinstance(rules, list) or not all(isinstance(rule, str) for rule in rules):
            return f"setting {f'permissions.{key}'!r} that is not a list of strings ({admitted})"
    return None


def spec_for(
    asked: Asked,
    requester: Requester,
    plan: NewWorktree | NewClone | InPlace,
    *,
    model: str,
    session_base: str | None,
    containment: str,
    setting_cap: int | None = None,
    links: Sequence[Resolved] = (),
) -> LaunchSpec:
    """
    The ``LaunchSpec`` a request starts. ``plan`` is the worktree placed from
    the requester's checkout, the separate clone placed where that worktree would be,
    or the directory a session in place starts in (it makes no worktree, so the spec
    carries none); ``model`` the one the shell settled on;
    ``containment`` the settings blob (``gate.sandbox.containment_settings``),
    used when ``contained`` says the session is contained and dropped otherwise.

    **The sub-agent cap is never more than the requester's**, nor than
    ``setting_cap``, the operator's setting, when the shell hands it in: the
    smaller of the two, where a cap the launch left unset would have been the
    setting alone.

    **``grants`` is always empty**, whatever the request or an edit of it said:
    grants are typed by the operator in New Task and re-reviewed at every
    resume, and a request is neither. No brief directory is named, so a team's
    task is seeded as its first premise as New Task's is (``app._seed_brief``),
    and nothing is put on its board.

    ``links`` are the request's, as ``resolve_links`` checked them at release;
    each is made at the session's announce, as New Task's are.

    **``from_request`` is always set**, and it is what ``app._start_launch``
    reads, never the origin it logs the launch under: the worktree's git runs
    inside ``worktree.untrusted``, and the session may not request another.
    """
    cwd, worktree = (plan.directory, None) if isinstance(plan, InPlace) else (plan.path, plan)
    return LaunchSpec(
        task=asked.task,
        model=model,
        cwd=cwd,
        session_base=session_base,
        template=asked.template,
        brief=None,
        containment=containment if contained(asked) else None,
        policy=asked.policy,
        worktree=worktree,
        effort=asked.effort,
        subagent_cap=(
            requester.subagent_cap
            if setting_cap is None
            else min(requester.subagent_cap, setting_cap)
        ),
        links=tuple(r.link for r in links),
        grants=(),
        from_request=True,
    )


@dataclass(frozen=True, slots=True)
class ByOperator:
    """
    How a request was admitted: the operator's single approve on its row.
    ``seen_at`` is the wall-clock instant of that press, ``edited`` whether the
    operator changed the arguments first, and ``released`` the arguments as
    they reached the handler. A later way to admit a request is a new variant,
    never this one with a flag.
    """

    seen_at: float
    edited: bool
    released: Mapping[str, Any] = field(default_factory=dict)


Approval = ByOperator


@dataclass(frozen=True, slots=True)
class Launched:
    """The pool took the session: its id, its worktree, branch and base commit."""

    session_id: str
    path: str
    branch: str
    base: str


@dataclass(frozen=True, slots=True)
class LaunchedClone:
    """
    The pool took a session started in a separate clone of ``source``, pptmstr's own
    repository: its id, the clone's path, its branch and base commit. The requester
    is told how the branch comes back (``reply``).
    """

    session_id: str
    path: str
    branch: str
    base: str
    source: str


@dataclass(frozen=True, slots=True)
class LaunchedInPlace:
    """The pool took a session started in an existing directory: its id and that directory."""

    session_id: str
    path: str


@dataclass(frozen=True, slots=True)
class Refused:
    """Nothing was started, in the words of whatever refused it."""

    reason: str


@dataclass(frozen=True, slots=True)
class Held:
    """
    Nothing was started because the requester's checkout has uncommitted
    changes, or ``status`` could not say (``app.LaunchHeldOnChanges``).
    """

    reason: str


Outcome = Launched | LaunchedClone | LaunchedInPlace | Refused | Held


@dataclass(frozen=True, slots=True)
class PlannedInPlace:
    """
    Where a released request's session starts when it makes no worktree: the
    existing ``directory``. Recorded for the same reason ``Planned`` is, so the
    launch is the one the record names, and judged otherwise than ``Planned``:
    nothing is made, so nothing on disk says a launch from it never started
    (``Planned``'s test), and a request with no outcome stays counted.
    """

    directory: str

    @property
    def path(self) -> str:
        return self.directory


@dataclass(frozen=True, slots=True)
class Planned:
    """
    Where a released request's worktree goes: the ``NewWorktree`` its launch
    makes (``of``), less its base. ``path``, the directory, ``branch``, the new
    branch, and ``run_in`` and ``main_root``, the checkout git runs in and the
    repository it claims.

    Recorded before the launch so that a request with no outcome can be judged
    later: the launch makes the branch and then the worktree before any session
    exists (``worktree.create``, ``app._start_launch``), so while nothing is at
    ``path`` and ``branch`` is not in ``run_in``, no session was started from it.
    **It is taken from the very plan the launch is handed**
    (``app._plan_requested``), never placed a second time: a ``run_in`` that
    differed from the launch's would have that judgement look for the branch
    in the wrong repository and free a slot whose session may be running.
    """

    run_in: str
    main_root: str
    branch: str
    path: str

    @classmethod
    def of(cls, plan: NewWorktree | NewClone) -> Planned:
        """
        ``plan`` as ``request.json`` records it. A clone is git's to judge where its
        source is: ``launched_nothing`` asks whether the branch is there and the
        path, and nothing is at the path until the clone is made.
        """
        if isinstance(plan, NewClone):
            return cls(plan.source, plan.source, plan.branch, plan.path)
        return cls(plan.run_in, plan.main_root, plan.branch, plan.path)


def planned_for(plan: NewWorktree | NewClone | InPlace) -> Planned | PlannedInPlace:
    """``plan``, whichever it is, as ``request.json`` records it."""
    if isinstance(plan, InPlace):
        return PlannedInPlace(plan.directory)
    return Planned.of(plan)


@dataclass(frozen=True, slots=True)
class Request:
    """
    One released request, as the shell is handed it to launch and to record.
    ``asked_args`` are the arguments the agent wrote, before any edit; ``at``
    is the wall-clock instant the handler read the release; ``links`` are the
    links it is started with, as checked at release (``resolve_links``);
    ``planned`` is the worktree the shell planned for its launch at release
    (``bus.Team.plan_requested``): the handler records and launches no request
    without one, and the launch makes exactly that one.
    """

    id: str
    requester: Requester
    asked: Asked
    approval: Approval
    asked_args: Mapping[str, Any]
    at: float
    links: tuple[Resolved, ...] = ()
    planned: Planned | PlannedInPlace | None = None


# The ``format`` of both files, changed only when a file written by a newer
# build would be misread by this one.
FORMAT = 1


def _approval_doc(approval: Approval) -> dict[str, Any]:
    match approval:
        case ByOperator(seen_at=seen_at, edited=edited, released=released):
            return {"by": "operator", "seen_at": seen_at, "edited": edited, "released": released}
    assert_never(approval)


def request_doc(request: Request) -> dict[str, Any]:
    """
    ``request.json``: what was asked, by whom, when, how it was admitted, and
    where its worktree goes (``planned``; null only on a ``Request`` the
    handler did not build, which it never records).
    """
    node = request.requester.node
    planned = request.planned
    return {
        "format": FORMAT,
        "id": request.id,
        "requester": [node[0], node[1]],
        "asked": dict(request.asked_args),
        "at": request.at,
        "approval": _approval_doc(request.approval),
        "planned": _planned_doc(planned),
    }


def _planned_doc(planned: Planned | PlannedInPlace | None) -> dict[str, str] | None:
    match planned:
        case None:
            return None
        case PlannedInPlace(directory=directory):
            return {"in_place": directory}
        case Planned():
            return {
                "run_in": planned.run_in,
                "main_root": planned.main_root,
                "branch": planned.branch,
                "path": planned.path,
            }
    assert_never(planned)


def planned_of(doc: object) -> Planned | PlannedInPlace | None:
    """
    The worktree a ``request.json`` says was planned, or the directory a session
    in place was to start in, or None: a record written before ``planned`` was,
    one whose request could not be placed, or a field missing or not text. None
    is read as "may have launched" for as long as the request has no outcome
    (``open_requests``).
    """
    if not isinstance(doc, dict):
        return None
    raw = doc.get("planned")
    if not isinstance(raw, dict):
        return None
    in_place = raw.get("in_place")
    if isinstance(in_place, str) and os.path.isabs(in_place):
        return PlannedInPlace(in_place)
    fields = tuple(raw.get(k) for k in ("run_in", "main_root", "branch", "path"))
    if not all(isinstance(f, str) and f for f in fields) or not os.path.isabs(str(fields[3])):
        return None
    run_in, main_root, branch, path = (str(f) for f in fields)
    return Planned(run_in, main_root, branch, path)


def outcome_doc(outcome: Outcome, at: float) -> dict[str, Any]:
    """``outcome.json``: how the request ended, tagged by ``kind``."""
    match outcome:
        case Launched(session_id=session_id, path=path, branch=branch, base=base):
            body: dict[str, Any] = {
                "kind": "launched",
                "session_id": session_id,
                "path": path,
                "branch": branch,
                "base": base,
            }
        case LaunchedClone(
            session_id=session_id, path=path, branch=branch, base=base, source=source
        ):
            body = {
                "kind": "launched_clone",
                "session_id": session_id,
                "path": path,
                "branch": branch,
                "base": base,
                "source": source,
            }
        case LaunchedInPlace(session_id=session_id, path=path):
            body = {"kind": "launched_in_place", "session_id": session_id, "path": path}
        case Refused(reason=reason):
            body = {"kind": "refused", "reason": reason}
        case Held(reason=reason):
            body = {"kind": "held", "reason": reason}
        case _:
            assert_never(outcome)
    return {"format": FORMAT, **body, "at": at}


def fetch_command(path: str, branch: str) -> str:
    """
    The ``git fetch`` that brings ``branch`` of the clone at ``path`` back to the
    repository it was cloned from, as the words the operator or the steward is told to
    run, every argument quoted for a POSIX shell (``shlex.quote``). ``check-ref-format
    --branch`` admits the shell's metacharacters (``SHELL_METACHARACTERS``), so a branch
    name is not shell-safe for having passed it, and what a requester wrote is run by
    whoever copies this line.
    The fetch checks every object it receives (``transfer.fsckObjects``: the clone's
    objects are whatever a contained session wrote) and takes neither the clone's
    submodules nor its tags. These words are fixed and the path and refspec are the
    only quoted arguments.
    One builder for the reply and the row, so neither can say it unquoted or without
    the object check. Pure.
    """
    return (
        "git -c transfer.fsckObjects=true fetch --no-recurse-submodules --no-tags "
        f"{shlex.quote(path)} {shlex.quote(f'{branch}:{branch}')}"
    )


def reply(outcome: Outcome) -> str:
    """What the requester is told: the outcome, in words it can act on."""
    match outcome:
        case Launched(session_id=session_id, path=path, branch=branch, base=base):
            return (
                f"The operator approved your request and the session was started: "
                f"session {session_id}, in a new worktree at {path} on branch {branch} "
                f"from commit {base[:12]}. It was handed to the pool and may wait there "
                f"for a free slot before it runs. Its brief is the task you wrote; "
                f"nothing was put on its board."
            )
        case LaunchedClone(
            session_id=session_id, path=path, branch=branch, base=base, source=source
        ):
            return (
                f"The operator approved your request and the session was started: "
                f"session {session_id}, in a separate clone of {source} at {path} on "
                f"branch {branch} from commit {base[:12]}. The clone has its own .git and "
                f"is registered nowhere in {source}, so the branch is not there until it "
                f"is fetched: {fetch_command(path, branch)}, run in {source} by the "
                f"operator or the steward, never plain git inside the clone. It was "
                f"handed to the pool and may wait there for a free slot before it runs. "
                f"Its brief is the task you wrote; nothing was put on its board."
            )
        case LaunchedInPlace(session_id=session_id, path=path):
            return (
                f"The operator approved your request and the session was started: "
                f"session {session_id}, in the existing directory {path}, with no new "
                f"branch or worktree: it manages any worktrees itself. It was handed to "
                f"the pool and may wait there for a free slot before it runs. Its brief "
                f"is the task you wrote; nothing was put on its board."
            )
        case Refused(reason=reason) | Held(reason=reason):
            return f"No session was started: {reason}"
    assert_never(outcome)


def outcome_of(doc: object) -> Outcome | None:
    """
    The outcome an ``outcome.json`` holds, or None for one this build cannot
    read: not an object, a ``kind`` it does not know, or a field missing or of
    the wrong type. None is read as "may have launched" by the count, never as
    "started nothing" (``open_requests``).
    """
    if not isinstance(doc, dict):
        return None

    def text(key: str) -> str | None:
        raw = doc.get(key)
        return raw if isinstance(raw, str) else None

    match doc.get("kind"):
        case "launched":
            fields = (text("session_id"), text("path"), text("branch"), text("base"))
            if any(f is None for f in fields):
                return None
            session_id, path, branch, base = (str(f) for f in fields)
            return Launched(session_id, path, branch, base)
        case "launched_clone":
            cloned = (
                text("session_id"),
                text("path"),
                text("branch"),
                text("base"),
                text("source"),
            )
            if any(f is None for f in cloned):
                return None
            session_id, path, branch, base, source = (str(f) for f in cloned)
            return LaunchedClone(session_id, path, branch, base, source)
        case "launched_in_place":
            placed = (text("session_id"), text("path"))
            if any(f is None for f in placed):
                return None
            return LaunchedInPlace(*(str(f) for f in placed))
        case "refused":
            reason = text("reason")
            return None if reason is None else Refused(reason)
        case "held":
            reason = text("reason")
            return None if reason is None else Held(reason)
    return None


def denied_doc(
    request_id: str, node: NodeId, asked_args: Mapping[str, Any], reason: str | None, at: float
) -> dict[str, Any]:
    """
    ``denied.json``: a request the operator refused on its row. Written alone in
    its directory: under the synchronous tool ``request.json`` is written at the
    release, and a refused call is never released.
    """
    return {
        "format": FORMAT,
        "id": request_id,
        "requester": [node[0], node[1]],
        "asked": dict(asked_args),
        "by": "operator",
        "reason": reason,
        "at": at,
    }


# -- the count (S7) -----------------------------------------------------------------

# How many sessions a requester may have from its requests at once: those
# started and not at rest (``at_rest``), those that may have started, and its
# other requests still parked. ``command.MAX_OPEN_PER_ASKER``'s number, and
# unmeasured (K5).
MAX_OPEN = 3


@dataclass(frozen=True, slots=True)
class Recorded:
    """
    One request on disk that reached its release: ``request.json`` is there.
    ``outcome`` is what ``outcome.json`` says, or None when it is missing or
    unreadable -- the session may have been started, by a pptmstr that quit
    before it could write how the launch ended. ``planned`` is where its
    worktree was to go, as ``request.json`` records it (``planned_of``).
    """

    id: str
    outcome: Outcome | None
    planned: Planned | PlannedInPlace | None = None


@dataclass(frozen=True, slots=True)
class Open:
    """
    What a requester has open, derived at the moment of asking and never kept:
    ``live``, the sessions its requests started that the store holds and has not
    seen end; ``unsure``, the requests whose launch may have happened; and
    ``parked``, its other requests waiting on the operator. ``worktrees`` pairs
    each unsure request that recorded a plan with its worktree's path, and
    ``in_place`` each that was to start in place with its directory, for the
    refusal to name.
    """

    live: tuple[str, ...] = ()
    unsure: tuple[str, ...] = ()
    parked: int = 0
    worktrees: tuple[tuple[str, str], ...] = ()
    in_place: tuple[tuple[str, str], ...] = ()

    @property
    def total(self) -> int:
        return len(self.live) + len(self.unsure) + self.parked


def at_rest(snap: Snapshot, session_id: str) -> bool | None:
    """
    Whether the session ``session_id`` is at rest in ``snap``, so it holds no
    place in its requester's count: None when the store holds no such session,
    True when its root is final or idle, and False while it is doing work or
    might be.

    **Idle is ``AWAITING_INPUT`` with nothing in flight**: the turn is over and
    the session waits on its operator, with no sub-agent of it not final, no
    call of it parked, and no peer's wake pending or held for it. Every other
    state counts: a turn or a call under way (``SPAWNING`` to ``RUNNING_TOOL``),
    a call parked (``AWAITING_APPROVAL``), sub-agents still running
    (``SUPERVISING``), a pause that resumes by itself (``RATE_LIMITED``), and
    ``FAILED``, whose client may still be connected and answer
    (``model.FINAL_STATES``). A session at rest that is woken counts again at
    the next release; the count is asked only then.
    """
    root = snap.nodes.get((session_id, None))
    if root is None:
        return None
    if root.state.is_final:
        return True
    if root.state is not AgentState.AWAITING_INPUT:
        return False
    if any(not sub.state.is_final for sub in snap.subagents_of(root.node_id)):
        return False
    if any(p.node[0] == session_id for p in snap.approvals):
        return False
    return not any(
        session_id in wakes.pending or wakes.is_held(session_id)
        for wakes in snap.peer_wakes.values()
    )


def sessions_in(snap: Snapshot, directory: str) -> tuple[str, ...]:
    """
    The ids of the sessions in ``snap`` that run in ``directory`` and have not
    ended: roots, since a sub-agent shares its root's directory, whose state is
    not final (``AgentState.is_final``; a failed one is not, as ``at_rest``
    says). A directory is compared as spelled, both resolved by whoever
    recorded them. For the row of a request that starts a session in place,
    where a second session in one directory gets no protection from the first.
    Pure.
    """
    here = directory.rstrip(os.sep) or os.sep
    return tuple(
        sorted(
            node.node_id[0]
            for node in snap.nodes.values()
            if node.node_id[1] is None
            and not node.state.is_final
            and node.cwd is not None
            and (node.cwd.rstrip(os.sep) or os.sep) == here
        )
    )


def open_requests(
    recorded: Sequence[Recorded],
    rest: Callable[[str], bool | None],
    parked: int,
    launched_nothing: Container[str] = frozenset(),
) -> Open:
    """
    What ``recorded`` and the store hold open for one requester.

    ``rest`` is the store's word on a session id (``at_rest``): True when it is
    final or idle, False when it is doing work or might be, and None when the
    store holds no such session. Only False counts. A launched session the
    store does not hold is not counted: a fresh session is put in the store as
    soon as the pool takes it, which is before its ``outcome.json`` is written,
    so one missing from the store is one the operator has taken off the fleet.

    A request with no outcome on record is counted whatever the store says,
    since which session it would be is not known -- unless its id is in
    ``launched_nothing``: the caller has looked and found neither its planned
    worktree nor its branch, and it is not being launched now
    (``bus._over_count``). Only a request that recorded a worktree can be so
    found: one in place makes nothing on disk to look for, and nothing else
    identifies the session it would have started either (the directory may
    hold other sessions, and the operator may have taken one off the fleet),
    so it counts until its record is gone. A known gap, not an oversight: an
    age-out would let a session that did start go uncounted.
    """
    live: list[str] = []
    unsure: list[str] = []
    worktrees: list[tuple[str, str]] = []
    in_place: list[tuple[str, str]] = []
    for each in recorded:
        match each.outcome:
            case None:
                if isinstance(each.planned, Planned) and each.id in launched_nothing:
                    continue
                unsure.append(each.id)
                if isinstance(each.planned, Planned):
                    worktrees.append((each.id, each.planned.path))
                elif isinstance(each.planned, PlannedInPlace):
                    in_place.append((each.id, each.planned.directory))
            case (
                Launched(session_id=session_id)
                | LaunchedClone(session_id=session_id)
                | LaunchedInPlace(session_id=session_id)
            ):
                if rest(session_id) is False:
                    live.append(session_id)
            case Refused() | Held():
                pass
            case _:
                assert_never(each.outcome)
    return Open(
        live=tuple(live),
        unsure=tuple(unsure),
        parked=parked,
        worktrees=tuple(worktrees),
        in_place=tuple(in_place),
    )


def count_refusal(held: Open) -> str | None:
    """
    Why one more session may not be started for a requester holding ``held``,
    or None. The sentence names what is open, so the requester knows what to
    close or wait on; it names only sessions and requests that are its own.
    """
    if held.total < MAX_OPEN:
        return None
    parts = []
    if held.live:
        parts.append(f"running: {', '.join(held.live)}")
    if held.unsure:
        where = {r: f"worktree {path}" for r, path in held.worktrees}
        where.update({r: f"in place in {directory}" for r, directory in held.in_place})
        named = ", ".join(f"{r} ({where[r]})" if r in where else r for r in held.unsure)
        parts.append(
            "may have launched, with no outcome recorded (pptmstr quit or the launch "
            "was cut off part-way, so a session may have started, and a worktree and "
            f"its branch may have been made even if none did): request {named}"
        )
    if held.parked:
        parts.append(f"{held.parked} more of your requests still waiting on the operator")
    return (
        f"you already have {held.total} sessions from your requests open or asked for, "
        f"and the limit is {MAX_OPEN} ({'; '.join(parts)}). A session counts while it "
        f"is working or might be, and not once its turn is over with nothing in flight."
    )
