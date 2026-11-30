"""
Session health: the facts a node carries, and the levers that act on them.

These are not new features so much as facts that had no pane to live in. The old
DETAIL pane was misnamed -- it showed the selected *pending approval*, not the
detail of the selection -- so everything a session actually knows about itself had
nowhere to go. ``UsageRollup`` accrued on every message and was rendered by no
widget; ``cwd`` was chosen at launch and then invisible; ``transcript_path`` was
recorded and never read.

Context and cost sit side by side and are never merged. They answer different
questions -- "should I retire this session before it compacts" versus "what has
this cost" -- and a widget blending them answers neither (design §2.4).

The interrupt/close/fork buttons live here, next to the numbers an operator would
base those decisions on, rather than at the bottom of a pane that shows none of
them.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from imgui_bundle import imgui

from ..gate.policy import Policy
from ..model import (
    AgentRecord,
    AgentState,
    ConnectorHealth,
    EndedHow,
    LaunchSpec,
    NodeId,
    Snapshot,
)
from ..theme import STATE_GLYPH, STATE_LABEL, Color, P
from . import fleet_view, gate_menu, projects, session_details, session_menu, widgets
from .widgets import (
    ago,
    closed_line,
    context_cell,
    ellipsis,
    ended_how_label,
    flat_line,
    format_elapsed,
    gate_adds,
    one_line,
    running_model,
    short_model,
)

_SMALL_FONT = 12.5


@dataclass
class HealthActions:
    interrupt: Callable[[NodeId], None]
    close: Callable[[NodeId], None]
    # task, model, cwd, template -- see InboxActions.relaunch for why the last one
    # is carried and not defaulted.
    fork: Callable[[LaunchSpec], None]
    # Put a session back on the strict gate, for one that is wandering rather than
    # converging. Narrowing only: the session exposes no widening write, so there
    # is no lever back from here.
    revoke_policy: Callable[[NodeId], None]
    # Ask a session's CLI to reconnect one of its admitted connectors, by name
    # (connectors R8). None draws no reconnect button.
    reconnect: Callable[[NodeId, str], None] | None = None
    # Where a press is noted, so the row acknowledges it until a reading answers.
    # None notes nothing and draws no acknowledgement.
    asks: ReconnectAsks | None = None


def _small() -> None:
    imgui.push_font(None, _SMALL_FONT)


def _normal() -> None:
    imgui.pop_font()


def gate_line(policy: Policy | None) -> tuple[str, Color] | None:
    """
    What to say about this session's gate, and how loudly, or None to say nothing.

    Nothing is the honest answer for a session no longer running: the policy is
    held by the session, so once it is gone there is no reading to report and the
    last one is not a fact about anything.

    ``STRICT`` is stated rather than left blank, because a variable nobody displays
    is one the UI can be silently wrong about. It is dimmed and every other rung is
    not -- a session running under a widened gate is the case the operator has to
    be able to notice without looking for it.
    """
    if policy is None:
        return None
    return f"gate: {policy.value}", P.text_dim if policy is Policy.STRICT else P.warn


# In place of a title the session file did not record.
NO_TASK = "(task not recorded)"
NO_MODEL = "its session file records no model, so there is nothing to fork it on"


def narrow_note(
    policy: Policy | None,
    root: AgentRecord | None = None,
    snap: Snapshot | None = None,
    pending: Policy | None = None,
) -> str | None:
    """
    What "narrow to strict" does to a session answering with ``policy``, or None
    where the control is not drawn.

    **The card menu's account of the same move, by asking for that row**
    (``gate_menu.rows``), so the two controls cannot come to describe one lever
    differently: the gate narrows at once, the session restarts under the
    lowest level, and what that ends and does to the sandbox. ``root`` is the
    session's record, read for whether its process is sandboxed
    (``AgentRecord.contained``), and with ``snap`` for what the restart would
    end (``session_menu.restart_ends``); without them the note names what it
    may end without counting it.

    ``pending`` is the level a restart in flight is going to. On a session
    running at the lowest level the button is still drawn while one is, and
    calls it off (``session_menu.call_off_note``), as the card's row does.
    """
    lowest = tuple(Policy)[0]
    if policy is None:
        return None
    if policy is lowest:
        if pending is None or pending is lowest:
            return None
        return session_menu.call_off_note(pending)
    contained = root is not None and root.contained is True
    ends = None if root is None else session_menu.restart_ends(root, snap)
    return next(
        row.consequence
        for row in gate_menu.rows(policy, contained, True, adds=gate_adds, ends=ends)
        if row.rung is lowest
    )


def brake_drawn(policy: Policy | None, pending: Policy | None) -> bool:
    """
    Whether "narrow to strict" is drawn: a session is held, and it runs above
    the lowest level or has a restart pending that the brake would call off.
    """
    lowest = tuple(Policy)[0]
    return policy is not None and (policy is not lowest or pending not in (None, lowest))


def fork_refusal(root: AgentRecord) -> str | None:
    """
    Why Fork is greyed on a closed session, or None when it may be pressed.

    Fork launches ``LaunchSpec.from_record`` in one step, with the record's task
    as the new session's prompt. Whether that task is one is the card menu's
    question and is asked through its predicate (``session_menu.task_missing``),
    in its words, so the two surfaces grey the same cards for the same reason: a
    title that is only the CLI's label for the conversation is not a task.
    """
    if session_menu.task_missing(root):
        return session_menu.TASK_NOT_RECORDED
    if not root.model.strip():
        return NO_MODEL
    return None


def recalled_lines(root: AgentRecord, now_wall: float | None) -> tuple[str, ...]:
    """
    Everything HEALTH says about a session recalled from its file, below the
    title, one line each. () for any other record.

    **Only what the file said, each under its own name.** The record beside it
    is field defaults -- DONE, a start at zero on the store's clock, zero usage,
    no context reading -- and the ordinary pane draws those as "done", a
    duration since boot, "$0.00" and "0 in". So there is no state label, no
    duration, no context cell and no token line here; the cost is the file's
    estimate or is left out; and the gate is the rung the file last recorded
    (``AgentRecord.granted_policy``), "not known" when it recorded none this
    build knows. ``now_wall`` is the wall clock, or None when the caller has
    none, and then the age is said to be not known.
    """
    recalled = root.recalled
    if recalled is None:
        return ()
    lines = [
        closed_line(root) or "",
        f"last active: {ago(recalled.last_active, now_wall)}",
        ended_how_label(recalled.ended_how),
    ]
    if recalled.ended_how is EndedHow.FAILED and recalled.error:
        lines.append(f"it said: {flat_line(recalled.error)}")
    elif session_details.failed_then_closed(recalled):
        lines.append(f"it had failed before it was closed: {flat_line(recalled.error or '')}")
    model = running_model(root)
    lines.append(short_model(model) if model else "model not known")
    lines.append(flat_line(root.cwd) if root.cwd else "directory not known")
    granted = root.granted_policy
    lines.append(
        "gate: not known"
        if granted is None
        else f"gate: {granted.value}, as the session file last recorded"
    )
    if recalled.cost_usd is not None:
        lines.append(
            f"${recalled.cost_usd:,.2f} as the session file recorded, an estimate; "
            "it may double-count across resumes"
        )
    return tuple(lines)


def _recalled(root: AgentRecord, actions: HealthActions, now_wall: float | None) -> None:
    """
    HEALTH for a closed session: what its file said, and Fork.

    Fork is the one lever that needs no process: it starts a new session from
    the task and directory on the record. Interrupt, close and narrowing act on
    a run, and there is none. It is greyed, with the reason, where the record
    has nothing to start a session from (``fork_refusal``).
    """
    title = root.task if root.task.strip() else NO_TASK
    imgui.text_colored(P.text_strong.vec4, ellipsis(title, imgui.get_content_region_avail().x))
    _small()
    imgui.text_colored(P.text_dim.vec4, one_line(projects.project_key(root.cwd)))
    _normal()
    imgui.separator()
    imgui.spacing()
    imgui.push_text_wrap_pos(0.0)
    for line in recalled_lines(root, now_wall):
        imgui.text_disabled(line)
    imgui.pop_text_wrap_pos()
    imgui.spacing()
    imgui.separator()
    imgui.spacing()
    refusal = fork_refusal(root)
    if refusal is not None:
        imgui.begin_disabled()
    if imgui.button("fork") and refusal is None:
        actions.fork(LaunchSpec.from_record(root))
    if refusal is not None:
        imgui.end_disabled()
        imgui.text_disabled(refusal)


# -- connector health ---------------------------------------------------------------
# planning/2026-11-20-connectors-report-their-health.md, R1 and R5. The two signals
# are said apart, on two lines, and neither is inferred from the other.

# A connector named by a call before any status read named it.
NOT_READ = "not read yet"
# ``ConnectorReading.connection is None``: pptmstr's own read failed or the CLI did
# not name it. Not "failed": nothing said the connector was down.
UNKNOWN = "unknown"


def first_line(text: str | None) -> str:
    """
    The first line of ``text`` that has anything on it, flattened; "" for none.

    Where an error is cut to one line (R1), for the card and the parked call alike;
    the reducer and the emitter hold it as given.
    """
    for line in (text or "").splitlines():
        if line.strip():
            return flat_line(line)
    return ""


def connection_text(health: ConnectorHealth, now: float) -> str:
    """
    What the CLI last said of ``health``'s connection, with how long there has
    been no ``connected`` reading and its error cut to one line.

    The duration is worded as the absence of a connected reading and not as the
    word's: ``down_since`` starts at the first reading that is not ``connected``,
    an unknown one included (``model.ConnectorHealth``), so a run that began
    ``failed`` and reads unknown now is one span, and "unknown for 5m" would
    claim pptmstr's reads had failed for all of it. An unknown reading is never
    worded "failed": what failed was pptmstr's read. An error that adds nothing to the word -- the
    claude.ai proxy's may be generic (O3) -- is still said: whether it does is not
    something this build has measured.
    """
    reading = health.reading
    if reading is None:
        return NOT_READ
    word = reading.connection if reading.connection is not None else UNKNOWN
    if reading.connected:
        return word
    text = word
    if health.down_since is not None:
        text += f", no connected reading for {format_elapsed(now - health.down_since)}"
    error = first_line(reading.error)
    if error:
        text += f": {error}"
    return text


def call_text(health: ConnectorHealth, now: float) -> str | None:
    """How ``health``'s last call ended and how long ago, or None before any call."""
    call = health.last_call
    if call is None:
        return None
    when = f"{format_elapsed(now - call.at)} ago"
    if call.ok:
        return f"last call ok, {when}"
    error = first_line(call.error)
    return f"last call failed, {when}" + (f": {error}" if error else "")


@dataclass(frozen=True, slots=True)
class ConnectorRow:
    """One admitted connector as HEALTH draws it: two signals, one colour."""

    name: str
    connection: str
    call: str | None
    failing: bool
    # Whether the last reading said connected: what a reconnect is offered on (R8).
    connected: bool = True
    # When the last reading was taken (the store's clock), None before any. What
    # a reconnect press is answered by: a reading taken after it.
    read_at: float | None = None


def connector_rows(root: AgentRecord, now: float) -> tuple[ConnectorRow, ...]:
    """
    One row per connector the session holds, in the order each was first
    reported; () for a session with none, which then draws exactly what it drew
    before connectors had health. A row is failing by the rule the fleet card's
    marker uses (``fleet_view.connector_down``), so the two cannot disagree.
    """
    return tuple(
        ConnectorRow(
            h.name,
            connection_text(h, now),
            call_text(h, now),
            fleet_view.connector_down(h),
            h.connected,
            h.reading.read_at if h.reading is not None else None,
        )
        for h in root.connectors
    )


RECONNECT = "reconnect"


@dataclass(frozen=True, slots=True)
class ReconnectAsk:
    """
    One reconnect press: when (``at``, the store's clock; ``wall``, the wall clock
    or None where the caller has none) and, once the session has answered, why it
    did not reconnect and when that answer was recorded (``refused_at``, the
    store's clock). ``refusal`` stays None for a reconnect the CLI took: what came
    of that is the next reading's to say, not this record's.
    """

    at: float
    wall: float | None
    refusal: str | None = None
    refused_at: float | None = None

    @property
    def latest(self) -> float:
        """The later of the press and its refusal: what a reading must postdate."""
        return self.at if self.refused_at is None else max(self.at, self.refused_at)


class ReconnectAsks:
    """
    The last reconnect press per (session, connector), held for the health card.

    Presentation state, not a fact about the connector: the store's reading is
    the only word on health, and an ask is drawn only while no reading has been
    taken since it (``ask_line``). Nothing clears an ask; a later reading
    outranks it. A mutable cell because a press is noted on the UI thread and its
    refusal arrives on the asyncio thread; the lock makes each a single step.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._asks: dict[tuple[NodeId, str], ReconnectAsk] = {}

    def asked(self, session: NodeId, name: str, at: float, wall: float | None) -> None:
        with self._lock:
            self._asks[(session, name)] = ReconnectAsk(at, wall)

    def refused(self, session: NodeId, name: str, reason: str, at: float | None = None) -> None:
        """
        Put ``reason`` on the last press of ``name``, stamped ``at``: the store's
        clock, ``time.monotonic()``, read here when the caller gives none. Two
        presses in flight at once both land on the later one, which is the one
        drawn; each answer is in the log whatever is drawn.

        The stamp is what keeps a refusal on screen when a routine poll landed
        between the press and the answer: that reading postdates the press but
        not the refusal (``ask_line``).
        """
        stamp = time.monotonic() if at is None else at
        with self._lock:
            ask = self._asks.get((session, name))
            if ask is not None:
                self._asks[(session, name)] = replace(ask, refusal=reason, refused_at=stamp)

    def get(self, session: NodeId, name: str) -> ReconnectAsk | None:
        with self._lock:
            return self._asks.get((session, name))


def ask_line(ask: ReconnectAsk | None, read_at: float | None) -> str | None:
    """
    What the row says of a reconnect press, or None once a reading taken after
    the press and after its refusal, if any, has landed (``read_at``,
    ``ReconnectAsk.latest``) -- or when there was none. It says the press was
    asked and, when the session would not, why; it never says the connector is
    up, because only a reading can.

    A press still unanswered when a poll lands is hidden by that reading; a
    refusal that follows it brings the line back, since the reading does not
    postdate it.
    """
    if ask is None or (read_at is not None and read_at >= ask.latest):
        return None
    when = f" {time.strftime('%H:%M:%S', time.localtime(ask.wall))}" if ask.wall is not None else ""
    text = f"{RECONNECT} asked{when}"
    if ask.refusal is not None:
        text += f", not reconnected: {first_line(ask.refusal)}"
    return text


def _acknowledgement(
    asks: ReconnectAsks, session: NodeId, row: ConnectorRow
) -> tuple[str, Color] | None:
    """
    ``ask_line`` for ``row``'s last press, dim while waiting and warned once
    refused. The connector's name is the key it is found by and is not drawn.
    """
    ask = asks.get(session, row.name)
    said = ask_line(ask, row.read_at)
    if ask is None or said is None:
        return None
    return said, P.warn if ask.refusal is not None else P.text_dim


def _connectors(
    rows: tuple[ConnectorRow, ...],
    session: NodeId | None = None,
    reconnect: Callable[[NodeId, str], None] | None = None,
    asks: ReconnectAsks | None = None,
    now: float = 0.0,
    now_wall: float | None = None,
) -> None:
    """
    The connector rows. A failing one is coloured; the card's state glyph is not
    touched, because a session with a dead connector is not a failed session. A
    row whose connection is not ``connected`` carries a reconnect button, which
    asks for that connector by its admitted name and nothing else (R8). A press
    is noted in ``asks`` at ``now`` and acknowledged under the row until the next
    reading lands, since a reconnect's outcome reaches the row only by a status
    read that can be up to a minute away.
    """
    imgui.spacing()
    imgui.separator()
    imgui.text_disabled("connectors")
    for row in rows:
        imgui.text_colored((P.warn if row.failing else P.text).vec4, f"  {one_line(row.name)}")
        imgui.same_line()
        imgui.text_colored((P.warn if row.failing else P.text_dim).vec4, row.connection)
        if reconnect is not None and session is not None and not row.connected:
            imgui.same_line()
            if widgets.small_button(f"{RECONNECT}##connector:{row.name}"):
                if asks is not None:
                    asks.asked(session, row.name, now, now_wall)
                reconnect(session, row.name)
        if asks is not None and session is not None:
            acknowledged = _acknowledgement(asks, session, row)
            if acknowledged is not None:
                _small()
                imgui.text_colored(acknowledged[1].vec4, f"    {acknowledged[0]}")
                _normal()
        if row.call is not None:
            _small()
            imgui.text_colored(P.text_dim.vec4, f"    {row.call}")
            _normal()


SESSION_SPEND = "the session's, estimated, not billing"
SESSION_TOKENS = "all agents"


def _fmt_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count // 1000}k"
    return str(count)


def draw(
    snap: Snapshot,
    node: NodeId | None,
    actions: HealthActions,
    now: float,
    policy: Policy | None = None,
    now_wall: float | None = None,
    pending: Policy | None = None,
) -> None:
    """
    Health for the session under the cursor. Never independently selectable.

    ``pending`` is the level a restart pressed and not yet in the pool is going
    to (``app._pending_restart``), or None. It is said under the gate line, and
    the brake stays drawn while it is: a widen from the lowest level is still
    in flight, and pressing it calls that off.

    ``policy`` is the live reading taken from the session this frame, or None when
    no session is holding this node any more. It is a parameter rather than
    something read off the record because the record does not carry it: the policy
    moves inside the session after launch, and the only value that is not a guess
    is the one the session is answering with right now.

    ``now`` is the store's clock and ``now_wall`` the wall clock, both read once
    by the shell for the frame. The second is used only for a session recalled
    from its file, whose times are wall-clock (``model.Recalled``); None draws
    its age as not known, which is what a caller that passes no wall clock
    knows. This pane reads no clock of its own.
    """
    if node is None or (record := snap.get(node)) is None:
        imgui.text_disabled("nothing selected")
        return

    # A sub-agent's health is its session's: it shares the subprocess, the context
    # window and the bill. Showing a separate reading would invent three numbers.
    session: NodeId = (node[0], None)
    root = snap.get(session) or record

    if root.recalled is not None:
        _recalled(root, actions, now_wall)
        return

    imgui.text_colored(P.text_strong.vec4, ellipsis(root.task, imgui.get_content_region_avail().x))
    _small()
    imgui.text_colored(P.text_dim.vec4, one_line(projects.project_key(root.cwd)))
    _normal()
    imgui.separator()
    imgui.spacing()

    imgui.text_colored(P.state(root.state).vec4, STATE_GLYPH[root.state])
    imgui.same_line()
    imgui.text_colored(P.state(root.state).vec4, STATE_LABEL[root.state])
    imgui.same_line()
    imgui.text_disabled(format_elapsed((root.ended_at or now) - root.started_at))

    imgui.text_disabled(short_model(running_model(root)))
    imgui.text_disabled(one_line(root.cwd) if root.cwd else "(the orchestrator's directory)")
    gate = gate_line(policy)
    if gate is not None:
        imgui.text_colored(gate[1].vec4, gate[0])
        adds = gate_adds(policy) if policy is not None else ()
        if adds:
            # The whole extent of the widening, under the name of it. A rung called
            # PERMISSIVE invites the reading that writes are ungated, and the name
            # is what an operator calibrates against -- this is the line that says
            # how far it actually goes.
            _small()
            imgui.text_colored(P.warn.vec4, f"adds {', '.join(adds)} - everything else parks")
            _normal()
    if pending is not None and policy is not None:
        imgui.text_colored(P.warn.vec4, session_menu.pending_line(pending))
    imgui.spacing()

    # -- health, then money. Adjacent, never combined.
    context_cell(root.context)
    imgui.same_line()
    imgui.text_disabled("to compaction")
    if root.context is not None and root.context.compactions:
        imgui.text_colored(
            P.pressure_compacted.vec4,
            f"compacted {root.context.compactions}x - reasoning already discarded",
        )

    # The session's dollars beside the session's tokens: the root's own tokens are
    # only its share of the calls the dollar figure covers.
    usage = session_details.session_usage(snap, root)
    imgui.spacing()
    imgui.text_colored(P.text.vec4, f"${usage.total_cost_usd:,.2f}")
    imgui.same_line()
    _small()
    imgui.text_colored(P.text_dim.vec4, SESSION_SPEND)
    _normal()
    imgui.text_disabled(
        f"{_fmt_tokens(usage.input_tokens)} in · {_fmt_tokens(usage.output_tokens)} out · "
        f"{_fmt_tokens(usage.cache_read_input_tokens)} cached"
    )
    imgui.same_line()
    _small()
    imgui.text_colored(P.text_dim.vec4, SESSION_TOKENS)
    _normal()

    rows = connector_rows(root, now)
    if rows:
        _connectors(rows, session, actions.reconnect, actions.asks, now, now_wall)

    subs = snap.subagents_of(session)
    if subs:
        imgui.spacing()
        imgui.separator()
        imgui.text_disabled("sub-agents")
        for sub in subs:
            imgui.text_colored(P.state(sub.state).vec4, f"  {STATE_GLYPH[sub.state]}")
            imgui.same_line()
            imgui.text_colored(P.text.vec4, flat_line(sub.agent_type or sub.task))
            imgui.same_line()
            imgui.text_disabled(STATE_LABEL[sub.state])

    imgui.spacing()
    imgui.separator()
    imgui.spacing()

    terminal = root.state.is_terminal
    if terminal:
        imgui.begin_disabled()
    # Interrupt is the recoverable lever: it stops the current turn and keeps the
    # session and its context. Closing is what actually reclaims the subprocess --
    # and the only thing that frees a pool slot, since a finished turn no longer
    # ends a session.
    if imgui.button("interrupt"):
        actions.interrupt(session)
    imgui.same_line()
    if imgui.button("close"):
        actions.close(session)
    if terminal:
        imgui.end_disabled()

    imgui.same_line()
    if imgui.button("fork"):
        # A fresh session on the same task and directory. Offered next to the
        # compaction count because that count is the reason to reach for it: a
        # session that has compacted has already lost the reasoning that got it
        # here, and continuing it is worse than restarting it.
        actions.fork(LaunchSpec.from_record(root))

    if brake_drawn(policy, pending):
        # Only while there is something to narrow or call off. Absent rather
        # than disabled: a greyed control reads as a lever this session has
        # lost, and under STRICT with nothing pending there is simply nothing
        # for it to do.
        imgui.same_line()
        if imgui.button("narrow to strict"):
            actions.revoke_policy(session)

    _small()
    note = narrow_note(policy, root, snap, pending)
    if note is not None:
        imgui.push_text_wrap_pos(0.0)
        imgui.text_colored(P.text_dim.vec4, note)
        imgui.pop_text_wrap_pos()
    if root.state is AgentState.AWAITING_INPUT:
        imgui.text_colored(P.text_dim.vec4, "this session holds a slot until it is closed")
    elif root.state is AgentState.SUPERVISING:
        # The measured fact, and the only one worth the line: a prompt sent now is
        # dispatched now rather than queued behind the fan-out. What interrupt does
        # to a lead's outstanding sub-agents has not been measured, so this does not
        # say.
        imgui.text_colored(
            P.text_dim.vec4, "a prompt sent now is read now, without waiting for its sub-agents"
        )
    else:
        imgui.text_colored(P.text_dim.vec4, "interrupt keeps context; close ends the session")
    _normal()
