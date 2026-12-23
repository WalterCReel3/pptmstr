"""
Persisted operator preferences.

Lives under ``XDG_CONFIG_HOME`` (falling back to ``~/.config``) rather than beside
the source. A repo-relative path works for as long as every launch happens from a
source tree and then breaks silently once installed as a wheel, which is the worst
possible time to find out.

Deliberately separate from hello_imgui's own ini. That file is hello_imgui's format
for hello_imgui's concerns -- docking layout, window geometry -- and it is rewritten
by the runner on its own schedule. This is ours: theme now, concurrency cap and
per-node trust lists later.

Not part of the store. These are properties of the operator, not of the world, so
they never enter a Snapshot (I1).
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, fields, replace
from enum import Enum
from pathlib import Path
from typing import Any

from pptmstr import ondisk
from pptmstr.gate.tools import markable

APP_NAME = "pptmstr"


@dataclass(frozen=True, slots=True)
class McpConnector:
    """
    A claude.ai connector the operator has admitted into every session.

    Plain data, and deliberately free of SDK imports: the CLI's wire shape for one
    of these is ``{"type": "claudeai-proxy", "url": ..., "id": ...}``, and building
    that dict is ``driver``'s job. What is persisted is the operator's decision, not
    a transport detail.

    ``id`` is the account's ``mcpsrv_`` identifier. It is not re-validated at launch:
    a rotated id means the CLI does not connect that server, and the operator notices
    and re-admits it by editing ``admitted_connectors`` in ``settings.json``. Nothing
    in the tree checks an id. Checking it on every launch would put a network fetch
    of every connector in front of every session to catch a rare case.
    """

    name: str
    url: str
    id: str


@dataclass(frozen=True, slots=True)
class RoleChoice:
    """
    What the operator chose for one role of typeset text, by the seam's names.

    ``role`` is a ``ui.typeset.Role`` value (``"prose"``, ``"heading"``, ...), ``slot``
    a ``ui.typeset.Slot`` value (``"proportional"``, ``"monospace"``) and ``step`` a
    size in pixels relative to the body. ``None`` is "the seam's default", so a
    choice that only changes a size does not pin the face as well. Strings, so this
    module stays free of the UI; the seam drops a name it does not know.
    """

    role: str
    slot: str | None = None
    step: int | None = None


LEGACY_FACES: dict[str, tuple[str, tuple[RoleChoice, ...]]] = {
    "roboto": ("roboto", ()),
    "mono": (
        "roboto",
        tuple(RoleChoice(role, "monospace") for role in ("heading", "label", "prose", "table")),
    ),
    "roboto-large": ("roboto", (RoleChoice("prose", "proportional", 2),)),
    "droid": ("droid", ()),
}
"""
What each named face preset of the build before roles means: the family in the
proportional slot, and the roles that differ from the defaults. ``mono`` was every
role in Inconsolata, ``roboto-large`` prose at 18 px beside 16 px chrome.

Spelled here rather than imported from ``ui.typeset`` (its ``_LEGACY``) so this
module stays free of the UI; a test holds the two together.
"""


def legacy_faces(name: str) -> dict[str, Any]:
    """
    The settings a preset's name stands for, as changes for ``Settings.merged``.
    A name that was never a preset is the defaults.
    """
    family, roles = LEGACY_FACES.get(name, LEGACY_FACES["roboto"])
    return {"typeset_family": family, "typeset_roles": roles}


@dataclass(frozen=True, slots=True)
class Settings:
    """Everything that must survive a restart."""

    theme: str = "dark"
    # Subprocess-bound rather than GIL-bound: one CLI process per session, so the
    # ceiling is RAM. Surfaced and configurable rather than hard-coded (design §9).
    concurrency_cap: int = 4
    # Sub-agents of one session, which is a different constraint from the line above
    # and must not be sized from it: a sub-agent is not a subprocess, it shares its
    # parent's CLI process, so the cost is concurrent API streams and token burn
    # rather than RAM. Kept equal to driver.DEFAULT_SUBAGENT_CAP by a test, which is
    # where the argument for the number lives.
    #
    # The floor under a launch and not the last word on one: `LaunchSpec.subagent_cap`
    # overrides it for a single session, because capacity is the kind of thing an
    # operator sizes per piece of work rather than once.
    subagent_cap: int = 8
    # How many sessions one requester may have open from its `request_session` calls
    # (`launchrequest.count_refusal`); 0 is no cap, and so is a file from before the
    # field. The default is no cap because the operator's row is the guard: every
    # request stops there to be approved, and an AUTONOMOUS session cannot request at
    # all. A fixed number would cap the whole fleet, since every request goes through
    # one steward. Read when a session launches, as `subagent_cap` is.
    request_cap: int = 0
    # Full speed while any agent is active, this while everything is idle or parked.
    fps_idle: float = 9.0
    # Word-wrap the multi-line composers instead of scrolling them horizontally.
    # Persisted rather than per-pane because it is a property of how the operator
    # reads, not of any one composer -- the reply box and the argument editor
    # disagreeing about it would be a defect, not a feature. Upstream still marks
    # wrapping BETA (caret and selection across wrapped rows are the under-tested
    # part), which is the reason this is a setting at all and not just the default.
    wrap_inputs: bool = True
    # Set text through the layout library (`ui/typeset/`) instead of the renderers
    # each pane had before it. Off is not a degraded mode: every pane keeps its old
    # path whole, which is what makes this the instrument for comparing the two.
    typeset: bool = True
    # Which family typeset text's proportional faces are: the name of one of
    # `ui.typeset.PROPORTIONALS`, all from fonts that already ship. Not validated
    # here: the seam owns the names and falls back to its default for one it does
    # not know, so a file written by a later build keeps its choice through this
    # one. The default is spelled rather than imported so this module stays free of
    # the UI; a test holds the two together.
    typeset_family: str = "roboto"
    # The roles of typeset text the operator set apart from the seam's defaults:
    # which of the two live families a role is in, and its size. Only what was
    # chosen, so a default that changes in a later build reaches every role nobody
    # touched. A setting because the question it answers -- does proportional prose
    # beside monospace chrome read as polish or as a foreign body -- is one for
    # whoever is looking at it. Line spacing is deliberately not here: it is a
    # table in the seam (`ui.typeset.LEADING`).
    typeset_roles: tuple[RoleChoice, ...] = ()
    # Which panes set their text through the seam, by `ui.typeset.Pane` value. A
    # pane not named is on; `typeset` above is the switch over all of them.
    typeset_panes: tuple[tuple[str, bool], ...] = ()
    # Typeset text's size as a multiple of the UI font's, which it still follows.
    # The seam clamps it.
    typeset_scale: float = 1.0
    # Whether the context log and the session pane show the model's reasoning.
    show_reasoning: bool = True
    # The MCP servers a session may reach, and the whole of them. `driver` passes
    # these alongside the in-process bus under `strict_mcp_config=True`, so a server
    # the operator has not named here is one no session loads -- which is what keeps
    # an stdio server out of a process the sandbox does not wrap (`gate/sandbox.py`: "the
    # CLI process runs outside the sandbox").
    #
    # Admission is not a widening of the gate. Every `mcp__*` call still reaches
    # `gate.classify.classify`'s fail-closed fallthrough and parks in front of the
    # operator at every policy, `AUTONOMOUS` included.
    admitted_connectors: tuple[McpConnector, ...] = ()
    # Connector tools the operator has marked read-only, each by its whole name
    # (``mcp__<server>__<tool>``, ``gate.tools.markable``). A marked tool's parked
    # call is sent by the batch approves of an attended session, beside the calls
    # they always sent; every other connector call is approved on its own row with
    # its body on screen (``ui.review.batch_split``). Nothing else reads it: the
    # gate classifies a marked tool as it does any connector tool, and an
    # unattended session refuses it as before (``dq-9db2baeaa1e5``,
    # ``dq-4ca87edbada5``).
    #
    # Edited in this file and nowhere else, as ``admitted_connectors`` is: the
    # dialog lists it. A name that is not one connector tool's -- a server, a
    # pattern, pptmstr's own bus -- is dropped when the file is read.
    read_only_connector_tools: tuple[str, ...] = ()
    # Whether a team session's board is written to disk as it changes and read
    # back when the session is resumed (``boardsync``).
    #
    # On, a session's log is the files of ``config_dir() / "boards" / <session
    # id>``: every specification, result and concern body its board has held, as
    # plain text. **Nothing in pptmstr ever deletes one**, so they outlive the
    # CLI's own transcript of the session, which the CLI removes on a retention
    # schedule this does not follow. Off, nothing is read, written or created.
    #
    # Read once, when the application starts, and edited only in this file: a
    # log begun part-way through a session would restore as a board missing
    # everything before the switch with nothing in it to say so.
    #
    # The one key ``read`` does not default when it cannot tell what the file
    # says (``BoardLogUnread``): on is the default only for a file or a key that
    # is not there.
    board_log: bool = True
    # Whether the fleet pane leaves out an ended sub-agent that owes nothing and holds
    # nothing: no card, no count. This is the only switch that shows them again. A
    # filter on what is drawn: the record stays in the store either way.
    #
    # Read like every key but ``board_log``: a value that is not a JSON ``true`` or
    # ``false`` is the default, and nothing is refused over it.
    hide_ended_subagents: bool = True
    # How long a lead may leave a question from the lead across a link
    # unanswered, in seconds from when it was handed the question, before the
    # operator is shown it in NEEDS YOU (Decided 4 and 11). Fixed, with no
    # allowance for a lead that is busy: how often it fires is itself the
    # signal that two teams are not coordinating. The 2026-10-17 replies took
    # 1-3 minutes. A value that is not a positive, finite number is the
    # default. Read when a question is handed over, or measured again after a
    # restart, so a change reaches the questions handed over after it.
    peer_answer_age_s: float = 900.0
    # Seconds a linked lead waits for input, its message the last on the link,
    # before the other lead is woken once (``intents.LinkWaitDue``).
    peer_wait_wake_s: float = 1800.0
    # Whether New Task offers grants (``grant``): the grants box, the built-in
    # presets, and, in the resume forms, the grants a session was launched with
    # to confirm again. Off, none of those is drawn, ``LauncherState.grants_hold``
    # never holds Launch, and no launch arms a grant: ``LauncherState.spec``
    # builds ``grants=()``, ``resume_form.press`` arms none of the kept ones, and
    # ``app._start_launch`` refuses a spec that carries any.
    #
    # **Grants kept by a session launched with this on are not armed by its resume
    # while this is off.** The choice is to fail closed: a resume is a launch, and
    # a grant arms ``run_granted`` for the session it is armed on
    # (``commandbus.RUN_GRANTED``), which an operator who has this off has not
    # chosen to offer. Nothing is lost: the file stays (``grantfile``) and the
    # resume form shows the grants again, to confirm, once this is on. A session
    # already running keeps the grants it was launched with; this is read at a
    # launch and by nothing in the gate.
    #
    # **The file is the authority for this key, not the copy read at start-up.**
    # ``launch_grants_now`` asks again once a frame (``app._feed_grants``) and
    # at a launch (``app._start_launch``), and reads the file whenever it has
    # changed, so a hand edit counts from the next frame, in either direction, and
    # ``save`` takes the key from the file it is about to replace, so a save of
    # another setting writes back what the file says.
    # Read like every key but ``board_log``: a value that is not a JSON ``true``
    # or ``false`` is the default, and nothing is refused over it; a file that
    # cannot be read says off.
    launch_grants: bool = False
    # DETAIL's pins as ``ui.focus.encode_pin`` writes them; plain data, free of the UI.
    detail_pins: tuple[dict[str, Any], ...] = ()
    # Directories a link in a session's reply may open a file under, besides the
    # directories sessions work in (``localfiles_shell.roots_for``). Absolute paths
    # or ``~/...``, as written. One that is ``/``, the home directory or an ancestor
    # of it is refused with a log line when the roots are made, so a widening is
    # always a subdirectory the operator chose. Edited in this file and nowhere
    # else, as ``admitted_connectors`` is: no session writes it (``gate.reach``), so
    # none can add a root for itself. Read at start-up, like the rest.
    extra_link_roots: tuple[str, ...] = ()

    def merged(self, **changes: Any) -> Settings:
        return replace(self, **changes)

    def with_role(self, role: str, *, slot: str | None = None, step: int | None = None) -> Settings:
        """
        These settings with one role's choice changed, the rest of it kept: a
        ``slot`` or a ``step`` left out is whatever was chosen before. Kept in
        order of role, as ``load`` reads them, so equal choices are equal settings.
        """
        held = next((each for each in self.typeset_roles if each.role == role), RoleChoice(role))
        made = RoleChoice(
            role, held.slot if slot is None else slot, held.step if step is None else step
        )
        others = tuple(each for each in self.typeset_roles if each.role != role)
        return replace(
            self, typeset_roles=tuple(sorted((*others, made), key=lambda each: each.role))
        )

    def with_pane(self, pane: str, on: bool) -> Settings:
        """
        These settings with one pane switched.
        """
        others = tuple(each for each in self.typeset_panes if each[0] != pane)
        return replace(self, typeset_panes=tuple(sorted((*others, (pane, on)))))


def _connectors(value: Any) -> tuple[McpConnector, ...] | None:
    """
    Decode the persisted connector list, or None when it is not a list at all.

    Entries missing a field or carrying a non-string are dropped rather than
    refused: the rest of the file is still good, and a session that silently loses
    one hand-edited connector is a smaller failure than one that starts with the
    default theme because of it. ``read`` swallows a corrupt file for the same
    reason.
    """
    if not isinstance(value, list):
        return None
    out: list[McpConnector] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name, url, ident = item.get("name"), item.get("url"), item.get("id")
        if isinstance(name, str) and isinstance(url, str) and isinstance(ident, str):
            out.append(McpConnector(name=name, url=url, id=ident))
    return tuple(out)


def _read_only_tools(value: Any) -> tuple[str, ...] | None:
    """
    Decode the persisted read-only markings, or None when it is not a list. An
    entry that is not a string naming one connector tool (``gate.tools.markable``)
    is dropped, for the reason ``_connectors`` gives; the rest are kept once each,
    in order of name.
    """
    if not isinstance(value, list):
        return None
    return tuple(sorted({each for each in value if isinstance(each, str) and markable(each)}))


def _roles(value: Any) -> tuple[RoleChoice, ...] | None:
    """
    Decode the persisted role choices -- ``{"prose": {"slot": "monospace", "step":
    2}}`` -- or None when it is not a mapping at all. An entry of the wrong shape
    is dropped and a field of the wrong type is "the default", for the reason
    ``_connectors`` gives.
    """
    if not isinstance(value, dict):
        return None
    out: list[RoleChoice] = []
    for role, choice in value.items():
        if not isinstance(role, str) or not isinstance(choice, dict):
            continue
        slot, step = choice.get("slot"), choice.get("step")
        out.append(
            RoleChoice(
                role,
                slot if isinstance(slot, str) else None,
                step if isinstance(step, int) and not isinstance(step, bool) else None,
            )
        )
    return tuple(sorted(out, key=lambda each: each.role))


def _link_roots(value: Any) -> tuple[str, ...] | None:
    """
    Decode the persisted extra link roots, or None when it is not a list. An entry
    that is not a string starting ``/`` or ``~`` (the home directory, expanded when
    the roots are made), or holds a NUL, is dropped for the reason ``_connectors``
    gives; the rest are kept in the order written, once each.
    Whether a root is too wide is the roots' to say (``localfiles_shell.roots_for``),
    since that needs the home directory resolved.
    """
    if not isinstance(value, list):
        return None
    kept = (each for each in value if isinstance(each, str) and each.startswith(("/", "~")))
    return tuple(dict.fromkeys(each for each in kept if "\x00" not in each))


def _pins(value: Any) -> tuple[dict[str, Any], ...] | None:
    # Entries that are not mappings are dropped; ``ui.focus.decode_pin`` judges the rest.
    return tuple(e for e in value if isinstance(e, dict)) if isinstance(value, list) else None


def _panes(value: Any) -> tuple[tuple[str, bool], ...] | None:
    """
    Decode the persisted pane switches -- ``{"context": false}`` -- or None when it
    is not a mapping. An entry that is not a name and a boolean is dropped.
    """
    if not isinstance(value, dict):
        return None
    return tuple(
        sorted(
            (pane, on)
            for pane, on in value.items()
            if isinstance(pane, str) and isinstance(on, bool)
        )
    )


def config_dir() -> Path:
    """
    The directory settings live in. Does not create it.

    XDG_CONFIG_HOME is only honoured when absolute, per the spec -- a relative value
    is required to be treated as unset, and honouring it anyway would scatter config
    into whatever the working directory happened to be.
    """
    raw = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(raw) if raw.startswith("/") else Path.home() / ".config"
    return base / APP_NAME


def settings_path() -> Path:
    return config_dir() / "settings.json"


class BoardLogUnread(Enum):
    """
    Why ``board_log`` is off although the file does not say ``false``: something
    was there and what it says about recording could not be read.

    Each value is the reason as the board pane gives it after "not recorded:".
    Three, because they are different mistakes with different repairs -- a file
    that is not JSON, one that is and spells the switch's value as something
    other than a bool, and one that spells the switch's name wrong.
    """

    FILE = "settings could not be read"
    VALUE = "board_log in settings.json is not true or false"
    KEY = "settings.json has a key that is board_log misspelled"


def _misspells_board_log(key: str) -> bool:
    """
    Whether ``key`` is not ``board_log`` and has its letters: the same once case
    and everything that is not a letter or a digit are taken out.

    ``board-log``, ``boardlog``, ``Board_Log`` and ``board_log`` with a space
    after it. The switch is set by hand and by nothing else, so a key like this
    is an operator who meant it. Nothing further off is guessed at -- a dropped
    letter, another word -- and such a file records, which is the part of this
    that cannot be closed from here.
    """
    return key != "board_log" and "".join(c for c in key.lower() if c.isalnum()) == "boardlog"


# The most a settings file may be. A real one is a few hundred bytes.
_MAX_BYTES = 1 << 20


def _read_text(target: Path) -> str:
    """
    The text of the settings file, read the way every other record is
    (``ondisk.read_regular``): a FIFO, a directory or an over-long file is an
    ``OSError`` and never a wait. ``OSError`` or ``ValueError`` for anything
    unreadable.

    A link at ``target`` is followed, as it always was, by naming where it leads:
    a settings file kept in a dotfiles directory still reads. What it leads to is
    still opened without following a further link, so a swap between the two steps
    reads as unreadable.
    """
    return ondisk.read_regular(Path(os.path.realpath(target)), _MAX_BYTES).decode("utf-8")


@dataclass(frozen=True, slots=True)
class Loaded:
    """
    What ``read`` found: the settings to run with, and why ``board_log`` is off
    when that is not because the file says so.

    The reason rides beside ``Settings`` and not in it. ``save`` writes every
    field of ``Settings``, and a reason written back would be read by the next
    start as a key somebody set.
    """

    settings: Settings
    board_log_unread: BoardLogUnread | None = None


def read(path: Path | None = None) -> Loaded:
    """
    Read settings, falling back to defaults on anything unreadable -- for every
    key but ``board_log``.

    A corrupt or hand-edited config must not stop the app from starting -- losing a
    theme preference is a nuisance, refusing to launch over it is a bug. Unknown
    keys are ignored rather than rejected so that a file written by a later version
    still loads here.

    **``board_log`` is the exception, and it fails the other way.** Its default
    is on, it has no menu entry, and switching it off is a hand edit of this
    file. Defaulting it would turn a trailing comma, or ``"false"`` typed with
    quotes, into a board written to disk for an operator who asked for none; for
    every other key the fallback loses a preference, and for this one it would
    reverse a choice about what is kept. So the default applies to exactly two
    findings -- no file, and a file with no such key -- and anything else that
    is not a JSON ``true`` or ``false`` is off for this run, with the reason in
    ``Loaded.board_log_unread``. "No such key" does not cover the key
    misspelled (``_misspells_board_log``): that is off too, whatever it is set
    to and whatever a correctly spelled key beside it says.

    The cost is the operator who never touched the switch and broke the file
    some other way: nothing is recorded for that run either. It stops at the
    run, because ``save`` refuses to write these values back (``Unsaved``). That
    is the cheaper of the two mistakes -- a board not kept can be switched back
    on, and one written cannot be unwritten by the program that never deletes
    one.
    """
    target = path or settings_path()
    off = Settings(board_log=False)
    try:
        text = _read_text(target)
    except (FileNotFoundError, NotADirectoryError):
        # Nothing is there, which is what a first launch finds.
        return Loaded(Settings())
    except (OSError, ValueError):
        # Something is there and it cannot be opened, or is not text.
        return Loaded(off, BoardLogUnread.FILE)
    try:
        raw = json.loads(text)
    except ValueError:
        return Loaded(off, BoardLogUnread.FILE)
    if not isinstance(raw, dict):
        return Loaded(off, BoardLogUnread.FILE)

    known = {f.name: f.type for f in fields(Settings)}
    clean: dict[str, Any] = {}
    unread: BoardLogUnread | None = None
    misspelled = False
    for key, value in raw.items():
        if key not in known:
            misspelled = misspelled or _misspells_board_log(key)
            continue
        # Guard the types the constructor would otherwise accept silently: a string
        # in fps_idle would survive construction and fail much later, inside a
        # comparison in the frame loop.
        if key in _DECODERS:
            decoded = _DECODERS[key](value)
            if decoded is not None:
                clean[key] = decoded
            continue
        if key == "board_log" and not isinstance(value, bool):
            # Not skipped like the other keys: skipping is the default, and the
            # default is on. No spelling is guessed at either way -- "true" is
            # refused with "false", since a rule for which strings mean on is a
            # rule a string can satisfy by accident.
            clean[key], unread = False, BoardLogUnread.VALUE
            continue
        default = getattr(Settings(), key)
        if isinstance(default, bool) and not isinstance(value, bool):
            continue
        if isinstance(default, (int, float)) and not isinstance(value, (int, float)):
            continue
        if isinstance(default, str) and not isinstance(value, str):
            continue
        clean[key] = value
    # `typeset_faces` named a preset and `typeset_mono` was the switch before it.
    # A file that says nothing about roles or the family keeps what either said.
    if "typeset_roles" not in clean and "typeset_family" not in clean:
        old = raw.get("typeset_faces")
        if isinstance(old, str):
            clean.update(legacy_faces(old))
        elif raw.get("typeset_mono") is True:
            clean.update(legacy_faces("mono"))
    if misspelled:
        # After the loop, so the answer does not turn on which key the file
        # lists first. A value that could not be read keeps its own reason.
        clean["board_log"], unread = False, unread or BoardLogUnread.KEY
    return Loaded(Settings(**clean), unread)


def _positive_seconds(value: Any) -> float | None:
    """
    A number of seconds that is above nothing and finite, or None. A JSON
    ``true`` is not one, though Python counts it an int.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return float(value)


_DECODERS: dict[str, Any] = {
    "admitted_connectors": _connectors,
    "read_only_connector_tools": _read_only_tools,
    "typeset_roles": _roles,
    "typeset_panes": _panes,
    "detail_pins": _pins,
    "extra_link_roots": _link_roots,
    "peer_answer_age_s": _positive_seconds,
    "peer_wait_wake_s": _positive_seconds,
}
"""
The fields that are not a scalar in the file, or a scalar with a range, each
with what reads it back.
"""


def encoded(settings: Settings) -> dict[str, Any]:
    """
    Settings as the file holds them: ``asdict``, with the role choices and the pane
    switches as mappings by name, which is what a person editing the file expects
    and what ``load`` reads.
    """
    out = asdict(settings)
    out["typeset_roles"] = {
        each.role: {
            key: value
            for key, value in (("slot", each.slot), ("step", each.step))
            if value is not None
        }
        for each in settings.typeset_roles
    }
    out["typeset_panes"] = dict(settings.typeset_panes)
    return out


_grants_seen: dict[Path, tuple[tuple[int, ...] | None, bool]] = {}
"""
For each settings path, the ``os.stat`` signature ``launch_grants_now`` last read
it at and what it found there. One tuple is stored per path, so a reader on a
worker and one on the UI thread never see a signature of one read with the value
of another.
"""


def launch_grants_now(path: Path | None = None) -> bool:
    """
    Whether the settings file says ``launch_grants`` is on as it stands now. A file
    that is missing, cannot be read or does not say ``true`` is off: the key is
    the one that widens what a launch may arm, so every doubt is the narrow answer.

    Called once a frame, so the file is read only when ``os.stat`` of it shows it
    changed: its modification and change times, size and inode, and a missing file
    is a state of its own. A file that is not a regular one (a FIFO, a directory)
    has a signature too, and reads as off without the open waiting on it. An edit
    that keeps the size and lands inside one timestamp tick of the read before it
    is not seen until the file changes again. A ``stat`` that fails for any reason
    but absence is off and is tried again next call.
    """
    target = path or settings_path()
    try:
        status = os.stat(target)
    except (FileNotFoundError, NotADirectoryError):
        signature = None
    except OSError:
        return False
    else:
        signature = (
            status.st_mtime_ns,
            status.st_ctime_ns,
            status.st_size,
            status.st_ino,
            status.st_dev,
        )
    seen = _grants_seen.get(target)
    if seen is not None and seen[0] == signature:
        return seen[1]
    on = read(target).settings.launch_grants
    _grants_seen[target] = (signature, on)
    return on


def load(path: Path | None = None) -> Settings:
    """
    ``read`` without the reason, for a caller that only needs the values.

    The values decide on their own: ``board_log`` is already off wherever
    ``read`` could not tell what the file says about it, so a caller that never
    asks why still records nothing.
    """
    return read(path).settings


@dataclass(frozen=True, slots=True)
class Unsaved:
    """
    A ``save`` that was refused: nothing was written, and the file at ``path``
    is as it was.

    ``why`` is what could not be read -- of the file there now, or of the one
    the run started from.
    """

    path: Path
    why: BoardLogUnread

    @property
    def told(self) -> str:
        """
        The refusal as the operator is told it, once: which file, what is wrong
        with it, and what ends it.
        """
        return (
            f"settings are not being saved: {self.why.value} ({self.path}). The file is"
            " left as it is, and what you change here lasts for this run only -- repair"
            " the file and restart"
        )


def save(
    settings: Settings, path: Path | None = None, *, unread: BoardLogUnread | None
) -> Unsaved | None:
    """
    Write settings atomically, or refuse and say why. None is not a refusal.

    Flushed to the device and renamed over the target by ``ondisk.replace``, so an
    interrupted write, by a process crash or a power loss, leaves the previous file
    intact instead of a truncated one, and the file keeps its permission bits. The
    flush runs on the UI thread: on a disk busy writing back other data it can hold
    the frame for seconds.

    **Refused in two cases, and both are about ``board_log``.** The file is
    written whole from ``settings``, so a save is the one place a value nobody
    chose could become a value the file states.

    - ``unread`` is ``Loaded.board_log_unread`` of the read ``settings`` came
      from. When it is not None the ``board_log`` in hand is ``read``'s fail-safe
      and not anything the file said, and writing it would switch recording off
      for good on the strength of a typo. It has no default: a caller that left
      it out would be claiming the values were read cleanly.
    - The file there now is read again, and refused the same way if it cannot
      be told what it says. It may have been broken, or hand-edited to something
      that is not a bool, since the run started; either is somebody's text this
      would replace with a file that parses and says something else.

    **``launch_grants`` is written as the file there now says it**, whatever
    ``settings`` holds: the key is edited by hand and by nothing else, and the copy
    in memory is as old as the last frame that fed it, so a save of the theme must
    not put an older value over the operator's edit in either direction.

    A refusal for the first reason lasts the run: repairing the file does not
    make the values in memory the operator's.

    Failures of the write itself are swallowed: this is called from the UI thread
    on a theme change, and a read-only config directory must not take down a frame.
    """
    target = path or settings_path()
    now = read(target)
    why = unread or now.board_log_unread
    if why is not None:
        return Unsaved(target, why)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        kept = replace(settings, launch_grants=now.settings.launch_grants)
        data = (json.dumps(encoded(kept), indent=2, sort_keys=True) + "\n").encode("utf-8")
        # Durable: a lost settings file is silent. The cost is a stall on a busy disk
        # while this is on the UI thread.
        ondisk.replace(target, data, durable=True)
    except OSError:
        pass
    return None
