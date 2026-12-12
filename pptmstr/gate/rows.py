"""
The queue row a parked call is shown as, and what DETAIL says of its provenance.

Pure: no SDK, no UI, no clock, no IO. Every function here reads a tool's name and
its arguments and nothing else, which is what lets the store compose a row
(``compose``) when a link changes. The one fact about a call that needs the disk
-- whose records it reads or writes -- is measured in ``gate.park`` and handed in
as ``compose``'s ``mark``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, assert_never

from ..board.words import basis_label, incident_marker, property_label
from ..channels.records import Charter
from ..checkin import CheckInRefusal, check_in_read, check_in_said
from ..commandtext import visible
from ..effects import between_quotes
from ..model import (
    MAX_DECISION_BODY_CHARS,
    MAX_DECISION_CHOICE_CHARS,
    MAX_DECISION_OPTIONS,
    MAX_DECISION_QUESTION_CHARS,
    MAX_DECISION_SOURCES,
    MAX_DECISION_TEXT_CHARS,
    MAX_ID_CHARS,
    MIN_DECISION_OPTIONS,
    Basis,
    OfferedOption,
    Provenance,
    kept_provenance,
    normalised_property,
    options_read,
    reversible_read,
    sources_read,
    standing_read,
    stated_flag,
    stated_incident,
    stated_provenance,
    taken_irreversibly,
)
from .tools import (
    _BUS_AMEND,
    _BUS_DECIDE,
    _BUS_DECLARE,
    _BUS_FORWARD_CONTRACT,
    _BUS_PAUSE,
    _BUS_PEER,
    _BUS_POST,
    _BUS_PUBLISH_CONTRACT,
    _BUS_READ_CONTRACT,
    _BUS_WITHDRAW,
    _BUS_WITHDRAW_PEER,
    _reviewed_by_arguments,
    states_provenance,
)


def command_shown(tool_name: str, key: str, value: object) -> str | None:
    """
    A Bash call's command as every approval surface draws it, or None when
    ``key`` of ``tool_name`` is not one.

    ``commandtext.visible`` and nothing else: a newline is the two characters
    backslash-n followed by the break itself, so a line break in the command
    is never drawn as a space, and never as a break the pane could have made
    by wrapping. `ls # '` + newline + `touch pwned #'` is two commands to bash
    (``shellscan._scan``), and flattened to `ls # ' touch pwned #'` the second
    is comment text to the eye. Since a command carrying a comment parks, that
    row is the one the operator approves from.

    One function so that the queue row, the expanded row and the detail pane
    cannot each have a rule: ``summarize`` flattens this to one line, where
    the marker survives and the break does not, and the two panes draw it
    line for line.

    What it costs an ordinary command is ``visible``'s whole scheme rather
    than its newline rule alone. A backslash is drawn doubled, so
    `grep 'a\\.b' f` reads `grep 'a\\\\.b' f`; a tab is `\\x09`; a character
    outside ASCII is `\\u{...}`. A command with none of those is drawn as
    typed. Taking only the newline rule would leave a carriage return and a
    bidirectional override drawn as nothing, and a literal backslash-n
    indistinguishable from a marked break.
    """
    if tool_name != "Bash" or key != "command" or not isinstance(value, str):
        return None
    return visible(value)


# How much of the subject a row that reaches another team's lead keeps when
# even the shortest description of that lead leaves it less (``summarize``).
_SUBJECT_KEPT = 40


@dataclass(frozen=True, slots=True)
class Summary:
    """
    A queue row (``summary_of``), and where in it the description of the lead
    a call reaches stands: ``peer`` is that span of ``text``, or None on a row
    that names no lead -- every row but a call across a link, and one that
    says why it reaches nobody.
    """

    text: str
    peer: tuple[int, int] | None = None


def compose(
    tool_name: str,
    tool_input: Mapping[str, Any],
    width: int = 90,
    *,
    mark: str = "",
    reaches: str | Sequence[str] | None = None,
    across: str | None = None,
    sizes: Mapping[str, int | None] | None = None,
) -> Summary:
    """
    One line naming what the call would do. This is the queue row.

    Reads as an action rather than as a serialised argument dict, because the queue
    is scanned rather than read -- the operator is deciding which item to look at,
    not deciding the item.

    **The path comes from the key the tool declares**, which is the same rule
    ``model.written_path`` applies and has to be the same rule. This is the row a
    human approves from and that one is what the ledger measures and what the gate
    bounds, so a call carrying both keys must not be able to show one path here and
    act on the other -- a decoy that fools the reviewer is worse than one that only
    fools the measurement, because the reviewer is what the measurement is for.

    ``"?"`` when the declared key is absent, and that is the honest row rather than
    a gap: the other key being filled in does not make it the target, and a call
    whose destination cannot be read is one the operator should open.

    **A message, a declaration and an amendment say what their author said about
    them**, in the words the board will use once they land (``board.words.basis_label``
    and its neighbours, and ``model``'s reading of the raw arguments). This is the
    row the operator signs the text off from, so a standing the board shows
    afterwards and this row did not would be a claim approved unseen. The standing and the
    incident marker ride ahead of the subject or title because the row is clipped
    from the right and they are the short part. A declaration's property goes
    last for the opposite reason: it is a whole sentence that will rarely fit, and
    at the end a cut shows as the ellipsis it is, where in the middle it would
    push the size off the row and still not be whole. A declaration another lead
    asked for carries its charter mark and channel beside its standing, for the
    same reason and because they are what the operator judges it on. The detail
    pane lists every argument uncut.

    **``mark`` leads the row, ahead of everything else.** It is the records
    mark ``gate.park.summary_of`` measures on the disk -- whose records a call
    reads or writes -- and is given here so that composing a row touches no
    disk. The store gives none: every call it composes a row for is one the
    records checks return None for by its name alone.

    **A call that reaches another team's lead names whom** (``peer_channel``):
    ``reaches`` is the session at the other end of the link as the store sees
    it now, which only the store can say. The store writes it onto the row when
    the call parks and again whenever a link changes, so a name closed and
    linked again under the operator's eye shows the session it would go to.
    A ``withdraw_peer_message`` names no channel, so ``across`` is the name of
    the link the store found the withdrawn message on, or None where it found
    none.

    **On such a row the subject is what is being sent, so it outlasts the
    description of whom.** ``reaches`` may be several descriptions of one
    session, longest first (``effects.peer_text``'s shorter forms): the row
    takes the longest that leaves the subject whole within ``width``, else the
    shortest, and the shortest still leaves ``_SUBJECT_KEPT`` characters of the
    subject on the row, past ``width`` if it must. ``Summary.peer`` is where the
    description taken stands on the row, with its spaces run together as the
    row runs them, whole, since the row is cut only past the head; None when
    ``reaches`` is a sentence saying why nobody is reached.

    **A contract publish names its files, and says the size of each one
    ``sizes`` holds**: the path as the call gives it, to its size in bytes, or
    None where it could not be read. The sizes need the disk, so they can only
    be measured where the call parks (``gate.park.contract_sizes``), and the
    driver holds them on the call (``PendingApproval.measured``) so that the
    store, composing this row again, gives the same ones and the driver's row
    and the store's say the same thing. DETAIL lists every argument.
    """

    def standing(raw: object) -> str:
        try:
            return basis_label(Basis.stated(raw))
        except ValueError:
            # The handler refuses this call. Shown as written, so the operator
            # approving it knows the approval will not put anything on the board.
            return f"basis {str(raw)!r} is not one the bus accepts"

    def flat(text: str) -> str:
        return mark + " ".join(text.split())

    def clip(text: str, limit: int = width) -> Summary:
        text = flat(text)
        return Summary(text if len(text) <= limit else text[: limit - 3] + "...")

    def reaching(before: str, after: str, subject: str) -> Summary:
        # The row is ``before``, whom the call reaches in parentheses, ``after``
        # and the subject. A description is said flattened, so its span on the
        # flattened row starts right after the flattened "(" ahead of it.
        forms: list[str | None]
        if reaches is None or isinstance(reaches, str):
            named, forms = False, [reaches]
        else:
            named, forms = True, [" ".join(f.split()) for f in reaches]
        heads = [(f, before + ("" if f is None else f" ({f})") + after) for f in forms or [None]]
        form, head = heads[-1]
        limit = max(width, len(flat(head)) + 1 + _SUBJECT_KEPT)
        for candidate in heads:
            if len(flat(candidate[1] + subject)) <= width:
                (form, head), limit = candidate, width
                break
        row = clip(head + subject, limit)
        if not named or not form:
            return row
        # ``limit`` leaves the whole head on the row, so the clip never cuts
        # the description.
        start = len(flat(before + " ("))
        return Summary(row.text, (start, start + len(form)))

    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        declared = "notebook_path" if tool_name == "NotebookEdit" else "file_path"
        path = str(tool_input.get(declared) or "?")
        return clip(f"{tool_name} {path}")
    if tool_name == "Bash":
        # The one row that is not a description of the call but the call, so it
        # is the one row where the flattening below could hide something: see
        # `command_shown`. The count leads because the row is clipped from the
        # right, and a second line past the cut must not read as a long first.
        shown = command_shown(tool_name, "command", str(tool_input.get("command") or "")) or ""
        lines = shown.count("\n") + 1
        return clip(shown if lines == 1 else f"{lines} lines · {shown}")
    if tool_name in ("WebFetch", "WebSearch"):
        return clip(f"{tool_name} {tool_input.get('url') or tool_input.get('query') or ''}")
    if tool_name in ("Task", "Agent"):
        subtype = tool_input.get("subagent_type") or "agent"
        return clip(f"spawn {subtype}: {tool_input.get('description') or ''}")
    if tool_name == _BUS_POST:
        # The row an operator scans to decide whether to open it, so it leads with
        # who is being told what. The body is the diff-equivalent and belongs in the
        # detail pane, not here.
        to = tool_input.get("to") or "?"
        subject = str(tool_input.get("subject") or "").strip()
        marker = incident_marker(stated_incident(tool_input.get("incident")))
        return clip(
            f"message {to} ({standing(tool_input.get('basis'))}): "
            f"{marker}{subject or tool_input.get('body') or ''}"
        )
    if tool_name == _BUS_PEER:
        # A message to another team's lead, led by the channel it travels on:
        # the operator made the link, and which one this is is the first thing
        # to judge it by. An argument the handler refuses is said, so approving
        # it is not mistaken for sending it.
        channel = str(tool_input.get("channel") or "?").strip()
        subject = str(tool_input.get("subject") or "").strip()
        asks = ""
        if stated_flag(tool_input.get("needs_answer")):
            asks += ", needs an answer"
        if "incident" in tool_input:
            asks += ", carries an incident, which is refused"
        return reaching(
            f"message the lead on #{channel}",
            f"{asks}: ",
            str(subject or tool_input.get("body") or ""),
        )
    if tool_name == _BUS_WITHDRAW_PEER:
        # A withdrawal parks only for its reason, which the other lead reads,
        # so the reason is the subject. The channel is the store's (``across``):
        # the call names a message, not a link.
        message = " ".join(str(tool_input.get("message_id") or "").split())
        what = f"withdraw {message}" if message else "withdraw a message it does not name"
        on = "" if across is None else f" on #{across}"
        reason = str(tool_input.get("reason") or "").strip()
        return reaching(
            f"{what}{on}", ", " + ("saying: " if reason else ""), reason or "giving no reason"
        )
    if tool_name == _BUS_PUBLISH_CONTRACT:
        # Bytes copied out of this tree to another team's lead: what leaves and
        # how much of it is the subject, so it outlasts whom it reaches.
        channel = str(tool_input.get("channel") or "?").strip() or "?"
        return reaching(
            f"publish {_contract_name(tool_input)} to the lead on #{channel}",
            ": ",
            _files_said(tool_input.get("files"), sizes),
        )
    if tool_name == _BUS_FORWARD_CONTRACT:
        # Where the version comes from leads; where it goes is whom it reaches.
        source = str(tool_input.get("from_link") or "?").strip() or "?"
        target = str(tool_input.get("to_link") or "?").strip() or "?"
        version = " ".join(str(tool_input.get("version") or "?").split())
        return reaching(
            f"forward {_contract_name(tool_input)} v{version.lstrip('vV')} from #{source} "
            f"to the lead on #{target}",
            "",
            "",
        )
    if tool_name == _BUS_PAUSE:
        channel = str(tool_input.get("channel") or "?").strip() or "?"
        # The handler's own reading of a lift (``bus.pause_link``).
        if tool_input.get("lift") in (True, "true"):
            return reaching(f"lift the pause on the link with the lead on #{channel}", "", "")
        return reaching(
            f"pause the link with the lead on #{channel}",
            f": {_pause_terms(tool_input)}; until ",
            _pause_words(tool_input),
        )
    if tool_name == _BUS_READ_CONTRACT and _reviewed_by_arguments(tool_name, tool_input):
        # Parked only for the files it writes, so where they land is the subject.
        channel = str(tool_input.get("channel") or "?").strip() or "?"
        named = " ".join(str(tool_input.get("name") or "").split())
        if not named:
            return clip(f"list the contracts on #{channel}; into is ignored, nothing is copied")
        raw_version = tool_input.get("version")
        version = "latest" if raw_version is None else f"v{str(raw_version).strip().lstrip('vV')}"
        return clip(f"copy {named} {version} from #{channel} into {tool_input.get('into')}")
    if _reviewed_by_arguments(tool_name, tool_input):
        # A decision the other link's lead reads. It parks only for that
        # reader, so the row leads with the channel and whom it reaches, then
        # the question.
        # The options are counted only where they can be: what they are, and
        # any the bus refuses, is DETAIL's block (``raised_decision``).
        channel = str(tool_input.get("channel") or "").strip()
        offered = options_read(tool_input.get("options")).offered
        count = "" if offered is None else f" · {len(offered)} option{_plural(len(offered))}"
        return reaching(
            f"decision read by the lead on #{channel}",
            f"{count}: ",
            str(tool_input.get("question") or ""),
        )
    if tool_name == _BUS_DECLARE:
        # The question at this row is "should this work exist", so it leads with the
        # claim. The specification is the diff-equivalent and belongs in the detail
        # pane; what rides along here is the *size* -- how many files it will write
        # and whether it is sequenced behind anything -- because sign-off is a
        # scoping moment and those two are what the operator would otherwise open
        # the row to find.
        #
        # Where a peer's request came from rides inside the parentheses, beside
        # the standing and ahead of the title: on a reviewed rung this row is
        # where the operator judges the request against the charter, and a title
        # of ordinary length already fills the row the driver builds. The mark
        # leads the channel because a channel name may be as long as an id. The
        # message id is left to DETAIL, which says the whole sentence. A
        # declaration that gives none adds nothing here.
        #
        # A dry run that parked -- any spelling ``_dry_run`` does not admit -- leads
        # with that, read by the handler's own rule (``stated_flag``), so a row
        # approved as a declaration is one the handler declares. A value the
        # handler refuses says so in the same place, as ``standing`` does.
        title = str(tool_input.get("title") or "").strip()
        said = standing(tool_input.get("basis")) + _row_provenance(tool_input)
        rehearsed = stated_flag(tool_input.get("dry_run"))
        lead = (
            "DRY RUN, declares nothing: "
            if rehearsed
            else (
                f"dry_run {str(tool_input.get('dry_run'))!r} is not one the bus accepts: "
                if rehearsed is None
                else ""
            )
        )
        parts = [f"{lead}declare ({said}) {title or '(untitled)'}"]
        touches = tool_input.get("touches") or ()
        if touches:
            parts.append(f"writes {', '.join(str(p) for p in touches)}")
        depends = tool_input.get("depends_on") or ()
        if depends:
            parts.append(f"after {', '.join(str(d) for d in depends)}")
        held_to = property_label(normalised_property(tool_input.get("property")))
        if held_to:
            parts.append(held_to)
        return clip(" · ".join(parts))
    if tool_name == _BUS_AMEND:
        # The question at this row is "may this replace what the task is held to".
        # Which task and how the amender stands behind the new text lead; what it
        # does to the property follows, because that sentence is the bar and an
        # amendment that moves or removes it is the one an operator most needs to
        # open. The text itself is the diff-equivalent, as a declaration's is.
        #
        # A basis is shown only beside a text it can end up beside. With no
        # ``detail``, or a blank one, the handler leaves the text standing and
        # the reducer keeps the basis its author gave it, so the amender's is
        # discarded: printed here, it would be a standing the operator signed
        # off and the board never shows. One the bus will not accept is still
        # shown, since that call is refused whatever else it carries.
        task = str(tool_input.get("task_id") or "?").strip()
        sent, raw = tool_input.get("detail"), tool_input.get("basis")
        said = standing(raw)
        if sent is None or not str(sent).strip():
            try:
                given = Basis.stated(raw)
            except ValueError:
                pass
            else:
                said = "its text stands" + (
                    "" if given is None else "; the basis given is not kept"
                )
        parts = [f"amend {task} ({said})"]
        held_to = property_label(normalised_property(tool_input.get("property")))
        if stated_flag(tool_input.get("withdraw_property")):
            parts.append("WITHDRAWS its property")
        elif held_to:
            parts.append(f"replaces its property -- {held_to}")
        return clip(" · ".join(parts))
    if tool_name == _BUS_WITHDRAW:
        # The question at this row is "may this work stop being wanted", so it
        # leads with which task. The reason follows, since it is what the holder
        # and every reader of the row will be given in place of a result.
        task = str(tool_input.get("task_id") or "?").strip()
        reason = " ".join(str(tool_input.get("reason") or "").split())
        return clip(f"withdraw {task}: {reason or '(no reason given)'}")
    if not tool_input:
        return clip(tool_name)
    key = next(iter(tool_input))
    return clip(f"{tool_name} {key}={tool_input[key]!r}")


def _contract_name(tool_input: Mapping[str, Any]) -> str:
    """A contract call's ``name`` as its row says it, flattened, or "?"."""
    return " ".join(str(tool_input.get("name") or "").split()) or "?"


def _size_said(size: int) -> str:
    """A byte count as a row says it: bytes below a KiB, else to a tenth."""
    if size < 1024:
        return f"{size} B"
    scaled, unit = size / 1024, "KB"
    for larger in ("MB", "GB"):
        if scaled < 1024:
            break
        scaled, unit = scaled / 1024, larger
    return f"{scaled:.1f} {unit}"


def _files_said(files: object, sizes: Mapping[str, int | None] | None) -> str:
    """
    The files a publish names, each between quotes as the agent wrote it,
    followed by its size where ``sizes`` holds one. A ``files`` the handler
    refuses (not a list, or empty) is said to be refused.
    """
    if not isinstance(files, list) or not files:
        return "names no list of files, which the bus refuses"
    said = []
    for given in files:
        text = between_quotes(str(given))
        if sizes is not None and isinstance(given, str) and given in sizes:
            size = sizes[given]
            text += " cannot be read" if size is None else f" {_size_said(size)}"
        said.append(text)
    return f"{len(files)} file(s) " + ", ".join(said)


# What a pause's two parties are on its row, by the words the handler takes.
_PAUSED = {"me": "this session waits", "peer": "the other lead's session waits"}
_OWNER = {"me": "this lead", "peer": "the other lead", "operator": "the operator"}


def _check_in_said(raw: object) -> str:
    """
    A pause's ``check_in`` read by the handler's rule (``checkin.check_in_read``)
    and said as every surface says one. Whether it is in the future is the
    handler's to say; this reads no clock, so a past one is still shown.
    """
    text = str(raw or "").strip()
    read = check_in_read(text)
    if read is CheckInRefusal.MISSING:
        return "no check-in, which the bus refuses"
    if isinstance(read, CheckInRefusal):
        return f"check-in {between_quotes(text)}, which the bus refuses"
    return f"check-in {check_in_said(read)}"


def _pause_terms(tool_input: Mapping[str, Any]) -> str:
    """Who waits, who says it is over, and when somebody looks again."""
    paused = str(tool_input.get("paused") or "").strip().lower()
    owner = str(tool_input.get("owner") or "").strip().lower()
    waits = _PAUSED.get(paused, f"paused {between_quotes(paused)}, which the bus refuses")
    owns = _OWNER.get(owner, f"owner {between_quotes(owner)}, which the bus refuses")
    return f"{waits}, {owns} says when, {_check_in_said(tool_input.get('check_in'))}"


def _pause_words(tool_input: Mapping[str, Any]) -> str:
    """A pause's trigger and what it leaves behind, quoted as the agent's."""
    trigger = str(tool_input.get("trigger") or "")
    left = str(tool_input.get("left_behind") or "")
    said = between_quotes(trigger) if trigger.strip() else "no trigger, which the bus refuses"
    return said + (f", left behind {between_quotes(left)}" if left.strip() else "")


def _row_provenance(tool_input: Mapping[str, Any]) -> str:
    """
    A declaration's provenance as the queue row carries it, after its standing:
    "; charter: yes on #brand", nothing when it gives none, and that the bus
    refuses it when it does -- the reason is DETAIL's (``declared_provenance``).
    """
    try:
        asked = stated_provenance(
            tool_input.get("channel"), tool_input.get("re"), tool_input.get("inside_charter")
        )
    except ValueError:
        return "; provenance the bus refuses"
    if asked is None:
        return ""
    return f"; charter: {asked.inside_charter.value} on #{asked.channel}"


@dataclass(frozen=True, slots=True)
class DecisionLine:
    """
    One line of the block a parked ``raise_decision`` is laid out as
    (``raised_decision``), at ``depth`` steps of indent.

    ``kind`` says whose words ``text`` is: ``"said"`` is the asker's, as it
    wrote it, line breaks and all, and nothing else is; ``"heading"``,
    ``"note"`` and ``"refused"`` are this tool's, the last saying what the bus
    will refuse. A surface draws the four apart, so an asker's text written to
    look like a heading still reads as the asker's.
    """

    kind: Literal["heading", "said", "note", "refused"]
    depth: int
    text: str


_REFUSES = ", which the bus refuses"
_NONE_GIVEN = "none given" + _REFUSES
_UNANSWERED = "if you do not answer"
_NO_SOURCES = "none: the raiser states it rests on nothing you have not seen"
# Said under any sources this block lists. R3 and R8 are checked against the
# store when the raise is handled, and a pure row reads no store.
SOURCES_CHECKED_LATER = (
    "checked only when it is raised, and not here: an id the raiser cannot read "
    "(unknown) or a decision still open is refused then"
)


def _plural(count: int) -> str:
    return "" if count == 1 else "s"


def _over_limit(what: str, text: str, limit: int) -> str:
    """``launchrequest.length_refusal``'s first sentence, for a text over ``limit``."""
    return (
        f"{what} is {len(text)} characters and the limit is {limit}{_REFUSES}; "
        "it is whole in the arguments below"
    )


def _too_long(what: str, text: str, limit: int) -> str | None:
    """``launchrequest.length_refusal``'s rule and its first sentence."""
    return None if len(text) <= limit else _over_limit(what, text, limit)


def _text_lines(
    name: str,
    label: str,
    raw: object,
    limit: int = MAX_DECISION_TEXT_CHARS,
    *,
    one_line: bool = False,
) -> list[DecisionLine]:
    """
    A text field under its heading: the asker's text whole, or why the bus
    refuses it. One over ``limit`` is not drawn here, since the handler refuses
    it and the arguments below list it uncut. ``one_line`` is a text the
    handler refuses when it runs to more than a line: it is said, and so is the
    refusal.
    """
    text = str(raw or "")
    lines = [DecisionLine("heading", 0, label)]
    too_long = _too_long(name, text, limit)
    if not text.strip():
        lines.append(DecisionLine("refused", 1, _NONE_GIVEN))
    elif too_long is not None:
        lines.append(DecisionLine("refused", 1, too_long))
    else:
        if one_line and len(text.strip().splitlines()) > 1:
            lines.append(DecisionLine("refused", 1, f"{name} is more than one line{_REFUSES}"))
        lines.append(DecisionLine("said", 1, text))
    return lines


@dataclass(frozen=True, slots=True)
class HeldOption:
    """
    One entry of a held raise's ``options`` as the preview draws it, a card of
    its own (``held_decision``): ``label`` is its choice when the bus would take
    that text, and ``lines`` everything else this block says of the entry, in
    order -- its consequence, and each thing the bus refuses about it, with the
    entry as given where it is no option at all.
    """

    label: str | None
    lines: tuple[DecisionLine, ...]


@dataclass(frozen=True, slots=True)
class _Options:
    """
    A raise's ``options`` read for both drawings of it: ``head`` the lines said
    of them as a whole, and for each entry its lines in the flat block
    (``raised_decision``) beside its card (``HeldOption``). ``accepted`` is
    whether the bus would file them, which is when it reads ``recommended``
    against them.
    """

    head: tuple[DecisionLine, ...]
    entries: tuple[tuple[tuple[DecisionLine, ...], HeldOption], ...]
    accepted: bool

    def lines(self) -> list[DecisionLine]:
        return [*self.head, *(line for flat, _ in self.entries for line in flat)]


def _options_read(raw: object, labels: bool = False) -> _Options:
    """
    Each option under its own heading, its consequence under "if chosen", and
    whatever the bus refuses about them said where it applies.

    ``labels`` is a raise with a body (``bus.raise_decision``), whose options
    are optional and may be plain labels: nothing is drawn when none are given,
    and a label is one ``said`` line, with no heading of its own and no
    consequence, since the body says what each changes.

    What is refused is ``model.options_read``'s, the reading ``bus._stated_options``
    words its refusals from, so the gate and the handler cannot disagree on it.
    """
    read = options_read(raw, labels)
    if labels and (not read.given or (read.offered is not None and not read.offered)):
        return _Options((), (), accepted=True)
    if not read.given:
        return _Options(
            (DecisionLine("heading", 0, "options"), DecisionLine("refused", 1, _NONE_GIVEN)),
            (),
            accepted=False,
        )
    if read.offered is None:
        return _Options(
            (
                DecisionLine("heading", 0, "options"),
                DecisionLine("refused", 1, "options is not a list of choices" + _REFUSES),
                DecisionLine("said", 2, raw if isinstance(raw, str) else repr(raw)),
            ),
            (),
            accepted=False,
        )
    count = len(read.offered)
    # Every option under the one heading, so a refusal of their count stands
    # over all of them.
    head = [DecisionLine("heading", 0, "options")]
    if not read.counted:
        head.append(
            DecisionLine(
                "refused",
                1,
                f"options has {count} choice{_plural(count)} and needs "
                f"{MIN_DECISION_OPTIONS} to {MAX_DECISION_OPTIONS}{_REFUSES}",
            )
        )
    entries = tuple(
        _option_entry(n, count, entry, labels) for n, entry in enumerate(read.offered, start=1)
    )
    accepted = read.counted and all(entry.option is not None for entry in read.offered)
    return _Options(tuple(head), entries, accepted)


def _option_entry(
    n: int, count: int, entry: OfferedOption, labels: bool
) -> tuple[tuple[DecisionLine, ...], HeldOption]:
    """One entry of ``options``: its lines in the flat block, and its card."""
    depth = 1
    if labels and isinstance(entry.given, str) and entry.texts is not None:
        choice = entry.texts[0]
        if choice.fault == "missing":
            line = DecisionLine("refused", depth, f"options[{n}] is blank{_REFUSES}")
        elif choice.fault == "too long":
            line = DecisionLine(
                "refused", depth, _over_limit(f"options[{n}]", choice.text, choice.limit)
            )
        else:
            return (DecisionLine("said", depth, choice.text),), HeldOption(choice.text, ())
        return (line,), HeldOption(None, (line,))
    flat = [DecisionLine("heading", depth, f"option {n} of {count}")]
    if entry.texts is None:
        said = [
            DecisionLine(
                "refused",
                depth + 1,
                f"options[{n}] is not {'a label' if labels else 'an object'}{_REFUSES}",
            ),
            DecisionLine("said", depth + 2, str(entry.given)),
        ]
        return (*flat, *said), HeldOption(None, tuple(said))
    label: str | None = None
    card: list[DecisionLine] = []
    for text in entry.texts:
        at = depth + 1
        if text.key == "consequence":
            flat.append(DecisionLine("heading", at, "if chosen"))
            at += 1
        if text.fault == "missing":
            line = DecisionLine("refused", at, f"options[{n}] has no {text.key}{_REFUSES}")
        elif text.fault == "too long":
            line = DecisionLine(
                "refused", at, _over_limit(f"options[{n}].{text.key}", text.text, text.limit)
            )
        else:
            line = DecisionLine("said", at, text.text)
            if text.key == "choice":
                flat.append(line)
                label = text.text
                continue
        flat.append(line)
        card.append(line)
    return tuple(flat), HeldOption(label, tuple(card))


def _option_lines(raw: object, labels: bool = False) -> list[DecisionLine]:
    """``_options_read`` as the flat block's lines."""
    return _options_read(raw, labels).lines()


def _source_lines(tool_input: Mapping[str, Any], optional: bool = False) -> list[DecisionLine]:
    """
    The sources as the handler files them: each once, stripped, in the order
    given. A refused list is shown entry for entry under the reason, since
    which entry is wrong is what the operator would look for. What is refused
    is ``model.sources_read``'s, which ``bus._stated_sources`` words too; a
    list it accepts is said to be checked only when raised.

    ``optional`` is a raise with a body, which may leave its sources out, give
    null or blank text, or give an empty list: none of those is drawn, since the
    handler files them as no sources. Anything else is read as it always was.
    """
    raw = tool_input.get("sources")
    if optional and (raw is None or (isinstance(raw, str) and not raw.strip())):
        return []
    lines = [DecisionLine("heading", 0, "sources")]
    read = sources_read(tool_input.get("sources"), "sources" in tool_input)
    refusal: str | None
    match read.fault:
        case "missing":
            return lines + [DecisionLine("refused", 1, _NONE_GIVEN)]
        case "null" | "blank":
            return lines + [
                DecisionLine(
                    "refused", 1, f"sources is {read.fault}{_REFUSES}: only [] states none"
                )
            ]
        case "not a list":
            return lines + [
                DecisionLine("refused", 1, "sources is not a list" + _REFUSES),
                *(DecisionLine("said", 1, repr(entry)) for entry in read.listed),
            ]
        case "not text":
            return lines + [
                DecisionLine("refused", 1, "an entry of sources is not text" + _REFUSES),
                *(DecisionLine("said", 1, str(entry)) for entry in read.listed),
            ]
        case None if not read.named:
            return [] if optional else lines + [DecisionLine("note", 1, _NO_SOURCES)]
        case None:
            refusal = None
        case "too many":
            refusal = (
                f"sources names {len(read.named)} items and the limit is "
                f"{MAX_DECISION_SOURCES}" + _REFUSES
            )
        case "too long":
            refusal = (
                f"an entry of sources is {len(read.longest)} characters and the limit is "
                f"{MAX_ID_CHARS}" + _REFUSES
            )
        case "not an id":
            refusal = "an entry of sources is not an id or a path" + _REFUSES
        case _:
            assert_never(read.fault)
    if refusal is not None:
        lines.append(DecisionLine("refused", 1, refusal))
    lines += [DecisionLine("said", 1, entry) for entry in read.named]
    return (
        lines if refusal is not None else lines + [DecisionLine("note", 1, SOURCES_CHECKED_LATER)]
    )


def _standing_lines(tool_input: Mapping[str, Any]) -> list[DecisionLine]:
    """
    R5 from the arguments alone, by the readings the handler refuses by: a
    decision already taken that cannot be undone. Nothing for any other
    standing, which the pane's facts and the arguments below show.
    """
    standing = standing_read(tool_input.get("standing"))
    reversible, _ = reversible_read(tool_input.get("reversible"))
    if not taken_irreversibly(standing, reversible):
        return []
    return [
        DecisionLine("heading", 0, "standing"),
        DecisionLine(
            "refused",
            1,
            f"'taken' with reversible false{_REFUSES}: what cannot be undone is asked "
            "before it is done",
        ),
    ]


def raised_decision(
    tool_name: str, tool_input: Mapping[str, Any]
) -> tuple[DecisionLine, ...] | None:
    """
    A ``raise_decision`` laid out for the operator approving it, as one block of
    lines, or None for any other call.

    A call with a ``body`` is the body, the question, what happens if nobody
    answers when the asker said, a standing R5 refuses, the options when it
    offered any, a ``recommended`` the bus refuses, and the sources when it gave
    any. A call in the older shape, a ``situation`` and no ``body``, is its
    situation, question, what happens if nobody answers, each option with its
    consequence, and the sources. Which of the two it is is the handler's
    reading (``bus.raise_decision``): a ``situation`` is the older shape only
    while no ``body`` is given. The evidence and the recommendation of the older
    shape are not laid out: the arguments under the block list every one uncut.

    The block is what the gate has to say of the call, in the order it reads the
    fields. The panes draw it rearranged as the decision it will be
    (``held_decision``); this is the reading every line of that comes from.

    **Read before the handler is.** A channel raise parks ahead of the bus, so
    nothing here may assume the handler's refusals have happened: a field that
    is missing, blank or of a shape the bus refuses is said to be refused,
    never drawn as an empty heading -- approving that call raises nothing.
    Every text the asker wrote is on a ``"said"`` line, whole and as written,
    and only there.

    **Display only.** This reads the arguments and returns lines; the gate's
    disposition is ``classify``'s, which does not call it.
    """
    if tool_name != _BUS_DECIDE:
        return None
    read = _read_raise(tool_input)
    return (
        *read.going_on,
        *read.question,
        *read.if_unanswered,
        *read.strays,
        *read.standing,
        *read.options.lines(),
        *read.recommended_lines,
        *read.sources,
    )


@dataclass(frozen=True, slots=True)
class HeldDecision:
    """
    A held ``raise_decision`` grouped as the decision it would be is drawn:
    the question, the options as cards, what happens unanswered, what is going
    on, then the facts (``held_decision``).

    Every line of ``raised_decision`` is in one of these groups but the
    headings that number the options and head a consequence, which the cards
    stand in for. ``options`` is what is said of the options as a whole -- the
    heading, and a refusal of their count or their shape -- and ``offered`` each
    entry. ``recommended`` is the position in ``offered`` of the one the call's
    ``recommended`` names by its label, or None where it names none of them.
    """

    question: tuple[DecisionLine, ...]
    options: tuple[DecisionLine, ...]
    offered: tuple[HeldOption, ...]
    recommended: int | None
    if_unanswered: tuple[DecisionLine, ...]
    going_on: tuple[DecisionLine, ...]
    facts: tuple[DecisionLine, ...]


def held_decision(tool_name: str, tool_input: Mapping[str, Any]) -> HeldDecision | None:
    """
    ``raised_decision`` grouped as the decision it would raise, or None for any
    other call: the reading is the same one, so the two cannot disagree on what
    the bus refuses. The facts are the fields given beside a body that the bus
    refuses, a standing R5 refuses, a refused ``recommended`` and the sources.
    """
    if tool_name != _BUS_DECIDE:
        return None
    read = _read_raise(tool_input)
    return HeldDecision(
        question=read.question,
        options=read.options.head,
        offered=tuple(card for _, card in read.options.entries),
        recommended=read.recommended,
        if_unanswered=read.if_unanswered,
        going_on=read.going_on,
        facts=(*read.strays, *read.standing, *read.recommended_lines, *read.sources),
    )


@dataclass(frozen=True, slots=True)
class _Raise:
    """A ``raise_decision`` call's fields as this block reads them, each to its lines."""

    going_on: tuple[DecisionLine, ...]
    question: tuple[DecisionLine, ...]
    if_unanswered: tuple[DecisionLine, ...]
    strays: tuple[DecisionLine, ...]
    standing: tuple[DecisionLine, ...]
    options: _Options
    recommended: int | None
    recommended_lines: tuple[DecisionLine, ...]
    sources: tuple[DecisionLine, ...]


def _read_raise(tool_input: Mapping[str, Any]) -> _Raise:
    """
    The fields of a raise by the handler's rules for its shape. In the older
    shape every field is required. With a body, the body and the one-line
    question are; what happens unanswered, the options and the sources are
    drawn only when given, and a ``situation``, ``evidence`` or
    ``recommendation`` beside the body is refused, since the body holds them.
    """
    older = tool_input.get("body") is None and bool(str(tool_input.get("situation") or "").strip())
    if older:
        options = _options_read(tool_input.get("options"))
        recommended, refused = _recommended_read(tool_input.get("recommended"), options, older)
        return _Raise(
            going_on=tuple(_text_lines("situation", "situation", tool_input.get("situation"))),
            question=tuple(_text_lines("question", "question", tool_input.get("question"))),
            if_unanswered=tuple(
                _text_lines(
                    "if_unanswered", "if you do not answer", tool_input.get("if_unanswered")
                )
            ),
            strays=(),
            standing=tuple(_standing_lines(tool_input)),
            options=options,
            recommended=recommended,
            recommended_lines=tuple(refused),
            sources=tuple(_source_lines(tool_input)),
        )
    strays: list[DecisionLine] = []
    for name in ("situation", "evidence", "recommendation"):
        text = str(tool_input.get(name) or "")
        if text.strip():
            strays += [
                DecisionLine("heading", 0, name),
                DecisionLine("refused", 1, f"{name} cannot be given with body{_REFUSES}"),
                DecisionLine("said", 1, text),
            ]
    options = _options_read(tool_input.get("options"), labels=True)
    recommended, refused = _recommended_read(tool_input.get("recommended"), options, older)
    return _Raise(
        going_on=tuple(
            _text_lines("body", "what is going on", tool_input.get("body"), MAX_DECISION_BODY_CHARS)
        ),
        question=tuple(
            _text_lines(
                "question",
                "question",
                tool_input.get("question"),
                MAX_DECISION_QUESTION_CHARS,
                one_line=True,
            )
        ),
        if_unanswered=(
            tuple(_text_lines("if_unanswered", _UNANSWERED, tool_input["if_unanswered"]))
            if str(tool_input.get("if_unanswered") or "").strip()
            else ()
        ),
        strays=tuple(strays),
        standing=tuple(_standing_lines(tool_input)),
        options=options,
        recommended=recommended,
        recommended_lines=tuple(refused),
        sources=tuple(_source_lines(tool_input, optional=True)),
    )


def _recommended_read(
    raw: object, options: _Options, older: bool
) -> tuple[int | None, list[DecisionLine]]:
    """
    The position of the option ``recommended`` names, and the lines of what the
    bus refuses about it, by ``bus._stated_recommended``'s rules: none for a
    recommendation left out or blank, a label matched as written with the
    whitespace around it ignored, and one that is the label of two options names
    neither. Against options the bus refuses, a label that matches none is not
    said to be refused: their own refusal is why. The older shape takes no
    ``recommended`` at all.
    """
    if older and raw is None:
        return None, []
    head = DecisionLine("heading", 0, "recommended")
    if older:
        return None, [
            head,
            DecisionLine("refused", 1, f"recommended cannot be given with situation{_REFUSES}"),
            DecisionLine("said", 1, str(raw)),
        ]
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, []
    if not isinstance(raw, str):
        return None, [
            head,
            DecisionLine(
                "refused",
                1,
                f"recommended is not a label: it names an option by its label{_REFUSES}",
            ),
            DecisionLine("said", 1, str(raw)),
        ]
    if len(raw) > MAX_DECISION_CHOICE_CHARS:
        return None, [
            head,
            DecisionLine("refused", 1, _over_limit("recommended", raw, MAX_DECISION_CHOICE_CHARS)),
        ]
    wanted = raw.strip()
    found = [
        n
        for n, (_, card) in enumerate(options.entries)
        if card.label is not None and card.label.strip() == wanted
    ]
    if len(found) == 1:
        return found[0], []
    if not options.accepted:
        return None, []
    if not options.entries:
        refusal = "recommended names one of options, and none are given"
    elif not found:
        refusal = "recommended is not one of the options"
    else:
        refusal = "recommended is the label of " + " and ".join(f"options[{n + 1}]" for n in found)
    return None, [
        head,
        DecisionLine("refused", 1, refusal + _REFUSES),
        DecisionLine("said", 1, raw),
    ]


@dataclass(frozen=True, slots=True)
class _Refused:
    """
    Arguments the bus would refuse for their provenance, and the sentence it
    would refuse them with. Apart from None, which is arguments that state no
    provenance and are placed without one.
    """

    reason: str


def _provenance_read(tool_input: Mapping[str, Any]) -> Provenance | None | _Refused:
    """What a declaration's arguments state as a provenance, by the bus's rule."""
    try:
        return stated_provenance(
            tool_input.get("channel"), tool_input.get("re"), tool_input.get("inside_charter")
        )
    except ValueError as bad:
        return _Refused(str(bad))


def _canonical(args: Mapping[str, Any]) -> str:
    """``args`` as JSON with its keys sorted and no whitespace (``is_edit``)."""
    return json.dumps(dict(args), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def is_edit(sent: Mapping[str, Any], parked: Mapping[str, Any]) -> bool:
    """
    Whether arguments ``sent`` for a parked call are other than the arguments
    it ``parked`` with: the one rule for "the operator edited this call". The
    gate stamps ``bus.EDITED_KEY`` by it (``driver.AgentSession._park``), and
    every pane and warning that says a draft is an edit asks it
    (``edited_provenance``, ``ui.inbox.draft_is_edit``).

    Compared as canonical JSON, keys sorted and no whitespace, since JSON is
    what the CLI is handed as ``updatedInput``: key order and layout are not
    an edit, and a change of type is -- ``1`` to ``true`` or to ``1.0`` is
    sent changed, where Python's equality would call each the same value.
    """
    return _canonical(sent) != _canonical(parked)


def edited_provenance(
    tool_name: str, original: Mapping[str, Any], draft: Mapping[str, Any]
) -> str | None:
    """
    What approving the operator's ``draft`` of a declaration does to the
    provenance the agent's ``original`` arguments state, as one warn line: None
    when the board will keep what the original states, and for every other call.

    Computed as the gate and the bus will compute it, so the line cannot say
    something the board then contradicts. The draft is an edit by ``is_edit``,
    the rule the gate stamps by: a draft only reformatted is not stamped as
    edited, and nothing is dropped. What an edit
    keeps is ``model.kept_provenance`` of what the draft states -- the bus's own
    rule -- which drops a charter mark the draft states whoever wrote it, the
    agent or the operator. A draft with no channel keeps no provenance at all,
    and a draft the bus refuses puts nothing on the board. An original the bus
    refuses is told apart from one that states nothing: a draft that drops its
    channel is then placed with no provenance, where the original would not
    have been placed at all, and the line says so.

    ``original`` is the call as the agent made it (``PendingApproval.raw_args``,
    or its JSON round trip), which is what the gate compares a draft with.
    """
    if not states_provenance(tool_name) or not is_edit(draft, original):
        return None
    stated = _provenance_read(draft)
    if isinstance(stated, _Refused):
        return (
            "approving your edit puts nothing on the board: the bus refuses its provenance: "
            f"{stated.reason}"
        )
    kept = kept_provenance(stated, edited=True)
    drawn = _provenance_read(original)
    if kept == drawn and kept == stated:
        return None
    if kept is None:
        match drawn:
            case _Refused():
                # DETAIL draws the original's refusal (``declared_provenance``),
                # which would otherwise read as this call's fate.
                return (
                    "approving your edit places the declaration with no provenance: the "
                    "draft names no channel, so the one the bus refuses is not sent"
                )
            case Provenance() | None:
                return (
                    "approving your edit removes the provenance: the board keeps no channel, "
                    "message or charter mark for this task"
                )
            case _:
                assert_never(drawn)
    # The mark the operator has in view: the draft's own, or else the one drawn.
    mark: Charter
    if stated is not None and stated.inside_charter is not Charter.UNSTATED:
        mark = stated.inside_charter
    else:
        match drawn:
            case Provenance():
                mark = drawn.inside_charter
            case _Refused() | None:
                mark = Charter.UNSTATED
            case _:
                assert_never(drawn)
    if mark is not Charter.UNSTATED:
        return (
            f"approving your edit drops the charter mark ({mark.value}): the board keeps "
            f"{kept.said()}"
        )
    return f"approving your edit changes the provenance: the board keeps {kept.said()}"


def declared_provenance(tool_name: str, tool_input: Mapping[str, Any]) -> str | None:
    """
    Where a parked declaration says its request came from, as one line
    (``model.Provenance.said``): None for any other call, and for a declaration
    that gives no provenance, which is shown exactly as one was before
    provenance existed.

    The detail pane's line. The queue row says the same provenance shorter
    (``summarize``), from the same reading. Arguments that cannot be read as a
    provenance say so, with the reason the handler refuses them for
    (``model.stated_provenance``, which both apply): approving that call puts
    nothing on the board.
    """
    if not states_provenance(tool_name):
        return None
    asked = _provenance_read(tool_input)
    if isinstance(asked, _Refused):
        return f"provenance the bus refuses: {asked.reason}"
    return None if asked is None else asked.said()
