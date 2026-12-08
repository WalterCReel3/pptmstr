"""
The real agent driver: one ``ClaudeSDKClient`` per session, translated into intents.

Runs entirely on the Bridge's asyncio thread and reaches the UI through
``bridge.emit`` and its node's ``Transcript`` -- the same two channels the fake
driver used, which is what made building the pane against a fake worth doing.

``ClaudeSDKClient`` rather than ``query()``: the one-shot form cannot reach
``get_context_usage``, ``interrupt`` or ``set_permission_mode``, and this
orchestrator needs all three (design §3.1).

The approval gate lives here (design §5). A tool call that needs a human parks on
an ``asyncio.Future`` held by the Bridge; the await blocks that agent's task and
nothing else, which is I8 satisfied structurally rather than by convention.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, assert_never, cast

from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    CLIJSONDecodeError,
    HookContext,
    HookInput,
    HookJSONOutput,
    HookMatcher,
    PostToolUseFailureHookInput,
    PostToolUseHookInput,
    PreCompactHookInput,
    PreToolUseHookInput,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    SubagentStartHookInput,
    SubagentStopHookInput,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    tag_session,
)
from claude_agent_sdk.types import SystemPromptCustom, SystemPromptPreset

from . import commandbus, ids, plugins, sessionfile
from .bridge import Bridge
from .bus import (
    CALLED_AT_KEY,
    EDITED_KEY,
    FROM_KEY,
    NOT_WIRED,
    SERVER_NAME,
    LinkLog,
    _NotWired,
    build_server,
    offered_tools,
    qualified,
    served,
    tool_digest,
    tool_shape,
    tools_fingerprint,
)
from .cli_version import BelowFloor, MeetsFloor, Unreadable, VersionRead, check_floor
from .figures import fences
from .gate.classify import classify, protected_path_written, trust_written
from .gate.diff import render_texts
from .gate.park import contract_sizes, diff_texts, summarize
from .gate.policy import Disposition, Policy, inherits_to_subagents, requires_containment
from .gate.reach import (
    channels_read,
    channels_written,
    grants_written,
    records_read,
    records_written,
    settings_written,
)
from .gate.rows import is_edit
from .gate.sandbox import is_contained
from .grant import Grant
from .intents import (
    AgentFinished,
    AgentResumed,
    AgentSpawned,
    ApprovalRequested,
    ApprovalResolved,
    CompactionObserved,
    ConnectorCallEnded,
    ConnectorsPolled,
    ContextPolled,
    EffortApplied,
    Intent,
    ModelReported,
    ParkAbandoned,
    StateChanged,
    SubagentDelivered,
    SubagentProgress,
    TopicChanged,
    UsageAccrued,
)
from .journal import codec, files
from .launchrequest import (
    ASKED_KEY,
    REQUEST_KEY,
    SEEN_AT_KEY,
    Outcome,
    Planned,
    PlannedInPlace,
    Request,
    without_operator_arguments,
)
from .launchrequest import QUALIFIED as SESSION_REQUEST
from .log import LOG
from .model import (
    AWAITING_TOPIC,
    BEFORE_RESTART,
    ENDED_WITH_SESSION_TOPIC,
    INTERRUPTED_TOPIC,
    SUPERVISING_TOPIC,
    WRITING_TOOLS,
    AbandonCause,
    AgentState,
    ConnectorCall,
    ConnectorReading,
    ContextSnapshot,
    Effort,
    HoldKind,
    NodeId,
    PendingApproval,
    ReadAgain,
    RequestHeld,
    RequestResolution,
    Restart,
    UsageRollup,
    written_path,
)
from .model_catalog import DEFAULT_MODEL
from .naming import ROOT_NAMES, address_for
from .region import own_trees, untrusted_reach, untrusted_said
from .replies import Tool, _one_line
from .sessionfile import SessionFile
from .settings import McpConnector
from .templates import (
    SANDBOX_WORKTREE_WRITES,
    SOLO,
    WorkTemplate,
    lead_briefing,
    restart_lines,
    runs_unattended,
    worker_prompt,
)
from .transcript import Receipt, SegmentKind, Transcript
from .tree import lies_inside_checkout, placed, source_tree_of
from .waketext import PPTMSTR_SAYS

# How long a call may wait at the gate for the operator: 72 hours, a Friday evening
# to a Monday morning, because leaving a session parked over a weekend is normal use
# (planning/2026-08-22-an-approval-parked-overnight-is-not-a-wedged-host.md, decision
# 1). HookMatcher.timeout defaults to 60s and the CLI enforces it with a per-hook
# abort (design §5.2.1). scripts/verify_hook_timeout.py measures it: the 2026-08-22
# record's P1/P2 ran on CLI 2.1.226, and a 2.1.300 run of its failopen suite (a probe
# log that was not committed) logged a 2.0 s timeout cancelled after 2.0 s, as
# planning/2026-11-29-a-session-never-fails-silently.md, "Measured on CLI 2.1.300",
# records. That record still asks for the `exceeds-short` re-run on 2.1.300.
#
# It is not what detects a dead host. Host death ends the CLI with it (P2, recorded
# in planning/2026-08-22-four-items-buy-back-session-time.md), and the drain watchdog
# warns of a wedged one (``app._check_for_drain_stall``), so a longer wait here no
# longer stretches a dead host's silence. And it no longer sets how long a sub-agent's
# call may vouch for it (``SUBAGENT_CALL_VETO_S``). A park that does run out is not
# silent: it becomes a row the operator acknowledges (``intents.ParkAbandoned``).
#
# Whether the CLI accepts 259200 s without clamping it is not measured: P1 ran
# 604800 s against a 90 s block and ruled out a silent fallback to the default, not
# a cap between the two. The first real weekend park is that measurement (P4).
APPROVAL_TIMEOUT_S = 72 * 60 * 60

# How far short of APPROVAL_TIMEOUT_S, on the gate's own clock, a cancel may land
# and still be the CLI's timeout. The CLI starts its timer before the hook reaches
# this process and the gate does its work before it takes its clock, so the gate
# sees the timeout early by that much. Seconds against a 72 h wait: an interrupt
# landing this close to it is the only cancel it would misname.
_TIMEOUT_SLACK_S = 10.0

# What the gate's log line says of each unasked cancel (``_park``).
_ABANDON_WHY = {
    AbandonCause.TIMEOUT: "the CLI gave this hook up at its timeout",
    # The body is left however the run ends, pptmstr's own exception included,
    # which is logged as the run's failure; so no cause is named here.
    AbandonCause.RUN_ENDED: "the session's run ended while it waited",
    AbandonCause.CANCELLED: (
        "the CLI cancelled this hook short of its timeout, for a reason it did not say"
    ),
}

# Slow on purpose: get_context_usage is a control request, not a push, and the
# number it returns moves on the scale of turns rather than frames.
CONTEXT_POLL_S = 20.0

# The failure a run reports when the Claude Code process ends its stream with no
# failure standing and nobody having asked for the session to close
# (``AgentSession.run``): pptmstr's words, told to the card and to every linked
# lead (``model.PeerStop``).
_UNASKED_EXIT = "the Claude Code process ended the stream without being closed"

# How often a session with admitted connectors reads their status
# (planning/2026-11-20-connectors-report-their-health.md, R3). On its own task, so a
# session waiting on the operator is still read: a connector goes down on its own
# clock. Sixty seconds, not twenty: an outage that lasts hours is not missed at a
# minute, and each read is a round trip that may reach the claude.ai proxy.
CONNECTOR_POLL_S = 60.0
# How much of a connector's error a reading or a call outcome keeps: one line.
_CONNECTOR_ERROR_CHARS = 300

# The longest single line of the CLI's output the transport will take, passed as
# ``ClaudeAgentOptions.max_buffer_size``. One line is one message, and a line over
# the limit is fatal to the session: the transport raises from its reader and
# nothing skips the frame. The SDK's own default is 1 MiB, which a Read of six PDF
# pages exceeds -- each page arrives as a base64 JPEG of 190-280 KB inside one
# tool result, so six are 1.3 MB and the twenty the tool allows per call are about
# 5 MB.
#
# Sized from what bounds a tool result rather than from the largest one seen. A
# result is of use only if it can be sent to the model, and the Messages API
# refuses a request over 32 MB, so no result the CLI can go on to use is larger
# than that. Twice that, because a frame may carry a result a second time (the
# stream's ``tool_use_result`` beside the message content).
#
# A ceiling on one buffered line and not an allocation: the framer holds what has
# arrived of the line in progress and nothing more, so a session whose frames are
# small costs what it did. What the ceiling still buys is that a CLI writing
# without a newline stops at 64 MiB of this process's memory instead of all of it.
#
# The transport compares it with ``len`` of decoded text, so it is characters; the
# frames that reach it are JSON carrying base64, where the two are the same.
MAX_STREAM_FRAME = 64 * 1024 * 1024

# The CLI's git-status section of the system prompt, switched off for every session
# (notes/2026-10-15-the-cli-runs-git-in-its-cwd.md). To build that section the CLI
# runs ``git status`` in its working directory, in its own process, before the first
# turn and outside any sandbox -- so a tree whose ``.git`` names a session-forged
# repository has that repository's clean filter run as the operator. Measured on the
# bundled 2.1.301.
#
# The environment variable and not ``includeGitInstructions: false`` through
# ``--settings``, because of how the CLI reads the two: it consults the variable
# first and the setting only when the variable is undefined (2.1.301's bundle:
# ``let e=<env>.CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS; if(e!==void 0) return !e;
# return <settings>.includeGitInstructions ?? true``). A setting therefore loses to
# any value of the variable the operator's shell exports, while ``options.env`` is
# merged over the inherited environment by the transport and so replaces that value.
# The setting would also have to be spliced into ``gate.sandbox.containment_settings``'s
# string and would give an uncontained launch a ``--settings`` flag it does not have.
#
# What this does not reach: a settings file's own ``env`` block, which the CLI applies
# to its process environment after launch. Whether that can override a variable the
# spawning host set is the CLI's to decide, and is measured by
# ``scripts/probe_cli_git_status.py``'s ``g-pptmstr-vs-settings-env`` arm.
GIT_STATUS_OFF = {"CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1"}

# Claude Code's auto memory off, for a session launched with nobody to review it
# (``AgentSession._env``). The operator's decision, 2026-11-25: an unattended session
# does not write memory, because what it writes there is loaded into every later
# session of the repository and nobody reads it first
# (planning/2026-11-25-an-unattended-session-has-memory-it-can-write.md, option c).
# The name is from https://code.claude.com/docs/en/memory ("Enable or disable auto
# memory"), read 2026-11-25; its effect on an SDK session's prompt is unmeasured.
#
# The environment and not ``autoMemoryEnabled`` through ``--settings``, for
# ``GIT_STATUS_OFF``'s reasons and one more: ``AgentSession.contained`` reads any
# non-blank settings string as a sandbox, so a key there would report containment
# an uncontained launch does not have.
AUTO_MEMORY_OFF = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}

# How often the post-result read loop wakes to re-examine its sub-agents. A poll
# interval and nothing else: a tick that finds every sub-agent still alive costs one
# set comparison and goes back to waiting, so this is short enough to keep the loop
# responsive without being a deadline anything has to meet.
SUBAGENT_POLL_S = 1.0

# How long one sub-agent may show no sign of life before the session settles it.
#
# Per sub-agent and measured against that agent's own last signal, which is the whole
# design. The signals are in `_note_subagent_activity`, and the load-bearing ones are the
# tool-lifecycle hooks: PreToolUse, PostToolUse and PostToolUseFailure all carry
# `agent_id` whenever the call comes from inside a sub-agent, so every tool a sub-agent
# runs is direct evidence that it is working. A sub-agent with a call still in flight is
# not settled on the clock at all, up to the bound below.
#
# The number is bounded from below by what a live agent can legitimately do between two
# signals. That gap is thinking, and only thinking: every other long wait is a tool call,
# and a call in flight is vetoed rather than timed -- an operator sitting on an approval
# holds one open for up to APPROVAL_TIMEOUT_S, and no clock this side of that can tell
# a sub-agent waiting on a human from one that has died.
SUBAGENT_SILENCE_S = 300.0

# The longest one tool call may hold off the silence bound on its own once the gate has
# let it through.
#
# A call has two stretches, and only the second is timed. While it is parked at the
# gate it vetoes the silence bound for as long as it is parked: `_pre_tool_use` holds
# that stretch inside one coroutine whose `finally` ends it on every way out -- an
# answer, the CLI's abort, a teardown -- so it has a closer that cannot be lost, and
# timing it would only fail a sub-agent that is waiting on the operator.
#
# After an allow the call is in flight, and that veto is raised by one event and
# lowered by a different one: a PostToolUse or PostToolUseFailure for the same
# tool_use_id. Every closing signal the CLI is known to emit is handled -- including
# the deny path, which emits none and is closed in the gate itself (measured in
# scripts/verify_post_tool_use.py) -- but an unlimited veto turns any closing signal
# that never arrives into a sub-agent stuck RUNNING for the session's life, holding a
# capacity slot nothing can reclaim. That is a worse failure than the false FAILED the
# veto exists to prevent, so this stretch expires, timed from the allow.
#
# Six hours: far past any one tool's run, and the bound this had when it was coupled
# to the gate's wait. Raising APPROVAL_TIMEOUT_S does not move it.
SUBAGENT_CALL_VETO_S = 6 * 60 * 60

# How many sub-agents one session may have running at once, when the operator has
# not said otherwise.
#
# Not `Settings.concurrency_cap`, and not the same constraint. That one bounds root
# sessions and its ceiling is RAM, because each of those is a Claude Code CLI
# subprocess. Sub-agents are not: they share the parent's session_id and their hooks
# come back over the parent's single control channel, so what N of them cost is N
# concurrent API streams and N transcripts of token burn against one node process.
# That is the entire cost. Under `Policy.AUTONOMOUS` spawns are auto-approved, so an
# operator answering for each one at the gate is not a second cost the number is
# sized against -- nobody answers for any of them.
#
# Eight lets each of the two roles in the two-role templates run four deep, where
# four ran them doubled, and it still stops a lead that has read "one worker per
# independent task" from turning a twelve-item board into twelve streams. That
# property is what the number is for; the particular value is a judgement for an
# experimental phase and not a measurement. Nothing in this module makes eight right
# and nine wrong.
#
# It is the only bound on fan-out no policy can widen, because the at-cap deny in
# `_gate_tool_use` runs ahead of `classify`. That is why it is the number to set
# deliberately rather than the one to leave alone.
DEFAULT_SUBAGENT_CAP = 8

# What every session this application starts writes into its own transcript, so a
# later picker can tell which of the sessions on disk were ours.
#
# `SDKSessionInfo` has no producer field, and the tag is the only hook there is. It
# is a marker and never a filter: sessions that predate this line, and the
# operator's own Claude Code sessions, are exactly the ones a resume picker exists
# to give back, so nothing may hide an untagged session.
SESSION_TAG = "pptmstr"

# The names that mean the root session, and so can never be allocated to a
# sub-agent. A worker calls the agent that gave it the job by whichever of these
# comes to mind, and all three have to land on the same node. ``naming``'s own
# tuple, because ``naming.address_for`` is what steps over them.
ROOT_ADDRESSES = ROOT_NAMES

# pptmstr's own source tree, which a session that writes unattended is started in, or
# over, only once the operator has trusted the directory (``region.untrusted_reach``).
# The same derivation as ``ui.launcher.OWN_CHECKOUT`` and deliberately not an
# import of it: the launcher depends on the driver's side of the tree and not the
# other way round. A test holds the two equal.
OWN_CHECKOUT = source_tree_of(str(Path(__file__).resolve().parent))

# The first CLI that reads the system prompt's `snapshot` key, from the docstring of
# `claude_agent_sdk.types.SystemPromptPreset.snapshot` (SDK 0.2.164): "Requires
# Claude Code CLI 2.1.257 or later". The key travels in the initialize request and
# the SDK's own note on it is that "older CLIs ignore unknown initialize fields", so
# below this a resumed session keeps the prompt it recorded and nothing on the wire
# says so. No CLI older than this has been run against pptmstr; the number is the
# SDK's documentation and not a measurement.
RESUME_BRIEFING_FLOOR = "2.1.257"


def resume_briefing_notice(reported: object) -> str | None:
    """
    What a resumed session owes the operator about its briefing, given the version
    the CLI's ``init`` frame reported, or None when it owes nothing.

    A resuming launch asks the CLI to rebuild the system prompt rather than send
    the one the session recorded (``AgentSession._system_prompt``). A CLI too old
    to know the key ignores it silently, and the launcher has already told the
    operator that the model, team and task are this launch's. So the launch says
    which it was, and "too old" and "could not tell" are different sentences
    because they are different facts: one says the briefing did not arrive, the
    other that nobody knows.

    Pure. ``reported`` is ``object`` because it is read out of the frame's untyped
    ``data``; anything that is not a version string is "could not tell".
    """
    text = reported.strip() if isinstance(reported, str) else ""
    detail = f"the CLI reported {text!r}" if text else "the CLI's init frame named no version"
    check = check_floor(VersionRead(text or None, detail), RESUME_BRIEFING_FLOOR)
    match check:
        case MeetsFloor():
            return None
        case BelowFloor(version=version, floor=floor):
            return (
                f"this session was resumed on Claude Code CLI {version}, which is "
                f"older than {floor}, the first that rebuilds a resumed session's "
                "system prompt when asked. The session is still answering to the "
                "system prompt of the launch that started it: this launch's "
                "briefing -- its role text, template and premises -- was passed "
                "and not applied."
            )
        case Unreadable(detail=why, floor=floor):
            return (
                f"the CLI version could not be read ({why}), so whether this "
                "resumed session is answering to this launch's briefing or to the "
                f"one it was started with is not established. Claude Code CLI "
                f"{floor} is the first that applies a resuming launch's."
            )


class SessionIdentityError(RuntimeError):
    """
    The CLI is running under a different session id than this session's NodeId says.

    Raised rather than absorbed, and it ends the session. Every NodeId in the tree is
    ``(session_id, agent_id)``, and the pool's ``sessions`` and ``_running`` maps are
    keyed on the root's. If the two ever disagree there is no recovery available from
    here: the transcript accumulating on disk belongs to one session and every widget
    key, every approval route and every ``session_for`` lookup belongs to another. A
    session that stopped with an error the operator can read is a far cheaper outcome
    than a live one whose ``send``, ``interrupt`` and ``close`` all silently miss.
    """


@dataclass(frozen=True, slots=True)
class LastRan:
    """
    The gate and the containment a session's previous run was under, as its file
    recorded them (``sessionfile.SessionFile.policy``, ``.contained`` and
    ``.cwd``), or, for a change made while it runs, as it was last told them.

    Only a recorded rung makes one: a file that states no gate says nothing about
    what changed, and a guess here would tell a session its permissions moved
    when nobody knows that they did. ``region`` is the directory a contained
    run's writes were bounded to (its cwd, ``AgentSession._write_region``), or
    None where nothing said: then only whether it was contained is compared.
    """

    policy: Policy
    contained: bool
    region: str | None = None


def _sandbox_now(contained: bool, region: str | None) -> str:
    """
    The containment in force, in the words a session is told. What a linked
    worktree adds is the briefing's own sentence (``SANDBOX_WORKTREE_WRITES``),
    so the notice and the briefing cannot disagree about it.
    """
    if contained:
        where = "this session's directory" if region is None else f"`{_one_line(region)}`"
        return (
            f"Your Bash commands run inside a sandbox: a write outside {where} "
            f"is denied. {SANDBOX_WORKTREE_WRITES} No network host is reachable but "
            "the API this session runs on. `git add -A` fails under it on the sandbox's own "
            "placeholder files, while `git add <path>` and `git commit` work. A step the "
            "sandbox denies can be asked of the operator with `request_command`."
        )
    return (
        "Your Bash commands do not run inside a sandbox. What bounds them is the gate "
        "below, so a command your conversation shows the sandbox denying is not denied "
        "by one now."
    )


def _gate_now(policy: Policy) -> str:
    """
    The rung in force, in the words a session is told: what runs without a
    person and what does not, as ``gate.policy`` documents each rung.
    """
    match policy:
        case Policy.STRICT:
            return (
                "Every tool call off the standing allowlist, every `Bash` command among "
                "them, waits for the operator to approve it, and messages between agents "
                "are read by the operator on the way past."
            )
        case Policy.PERMISSIVE:
            return (
                "A `Bash` command that only reads runs without approval. Any other "
                "command, every write, spawn and message, and `WebFetch` and `WebSearch` "
                "wait for the operator to approve them."
            )
        case Policy.AUTONOMOUS:
            return (
                "This session runs unattended: nothing waits for a person. Most calls "
                "run without approval, and a call that would still need one is refused "
                "rather than parked. Claude Code's auto memory is not yours to write "
                "while it does, whatever your prompt says of it: keep a lesson in a "
                "note inside this session's directory, or send it over a link this "
                "session holds."
            )
    assert_never(policy)


def mode_change_notice(
    before: LastRan | None,
    policy: Policy,
    contained: bool,
    region: str | None = None,
    *,
    live: bool = False,
) -> str | None:
    """
    The message a session is sent when it runs under a gate or a containment
    other than the one it last ran under or was last told of, or None when
    nothing changed or nothing recorded what it was: at a resume
    (planning/2026-10-07-a-session-can-continue-under-a-different-mode.md,
    R5), and, with ``live``, when the operator moves a running session's gate
    (``AgentSession.set_policy``).

    The conversation a session carries shows what was allowed and denied under
    the old arrangement, and it acts on that: it retries installs the sandbox
    now denies, or believes nobody is reading. So the notice says which changed
    and then both as they now stand, never only the one that moved -- the
    session needs the whole of what is in force, not a diff to apply to a
    history it may have compacted.

    **Containment is compared as the notice states it**: whether there is a
    sandbox, and where its writes are bounded (``region``) when both runs say.

    Opens with ``waketext.PPTMSTR_SAYS``: in the CLI's transcript an operator
    prompt and a message pptmstr wrote are both user entries told apart only by
    their text, and this sentence is the text. It is sent by ``notify``, which
    leaves the session's displayed state to what the session then does.
    """
    if before is None:
        return None
    moved: list[str] = []
    if before.contained != contained or (
        contained and before.region is not None and region is not None and before.region != region
    ):
        moved.append("containment")
    if before.policy is not policy:
        moved.append("gate")
    if not moved:
        return None
    what = " and ".join(moved)
    then = _arrangement(before.policy, before.contained, before.region)
    now = _arrangement(policy, contained, region)
    said = (
        f"The operator moved this session's {what} while it runs ({then} until now; {now} "
        "from now on). What your conversation so far shows being allowed or denied may "
        "not be true any more."
        if live
        else f"This session was resumed under a different {what} from the one its last "
        f"run was under ({then} then; {now} now). What your conversation so far shows "
        "being allowed or denied was true then and may not be now."
    )
    return "\n".join(
        [
            PPTMSTR_SAYS,
            f"- {said}",
            f"- {_sandbox_now(contained, region)}",
            f"- {_gate_now(policy)}",
        ]
    )


def restart_notice(
    restart: Restart,
    policy: Policy,
    contained: bool,
    region: str | None = None,
    tools: str | None = None,
) -> str:
    """
    The whole of what a session restarted under another mode is sent when it
    connects (``model.Restart``): that the operator changed its mode, what the
    restart ended (``templates.restart_lines``), the sandbox and the gate as
    they now stand, in ``mode_change_notice``'s words, then ``tools`` --
    ``tools_change_notice``'s text, if any -- and last what to do now.

    **What to do now is the last line, whatever comes before it.** After a
    narrowing it tells the session to wait and make no calls, and the tools
    text can be the whole table of definitions: placed after the instruction,
    it would be the last thing read before the session decides what to do.

    In place of ``mode_change_notice`` and never beside it: the restart's
    notice states the old arrangement and the new one, whatever the session
    file says of the run before, and one notice is one turn.

    Opens with ``PPTMSTR_SAYS`` for ``mode_change_notice``'s reason: the
    transcript tells pptmstr's text from the operator's only by what it says.
    """
    changed, ended, then = restart_lines(restart.was, policy)
    before = _arrangement(restart.was, restart.was_contained)
    after = _arrangement(policy, contained, region)
    told = [] if tools is None else [tools.removeprefix(PPTMSTR_SAYS + "\n")]
    return "\n".join(
        [
            PPTMSTR_SAYS,
            f"- {changed} ({before} until now; {after} from now on.) What your "
            "conversation so far shows being allowed or denied may not be true any more.",
            f"- {ended}",
            f"- {_sandbox_now(contained, region)}",
            f"- {_gate_now(policy)}",
            *told,
            f"- {then}",
        ]
    )


def restart_line(restart: Restart, policy: Policy) -> str:
    """
    The line a restarted session's run opens its transcript with
    (``Transcript.append_restart``): the level it continues under and the one it
    left. For the operator reading the card, not for the session -- the notice
    is what the session is told.
    """
    ladder = tuple(Policy)
    if ladder.index(policy) < ladder.index(restart.was):
        how = f" (narrowed from {restart.was.value})"
    elif ladder.index(policy) > ladder.index(restart.was):
        how = f" (widened from {restart.was.value})"
    else:
        how = ""
    return f"\n--- restarted under {policy.value}{how} ---\n"


def stop_unconfirmed_notice(unconfirmed: Sequence[tuple[str, str]]) -> str:
    """
    What a lead is told when the CLI did not confirm its stop of one or more of
    its sub-agents (``AgentSession._stop_in_cli``): which, each with the CLI's
    answer, and that what they had running may still be running. ``unconfirmed``
    is one ``(who, why)`` per agent: how it is named, and the error the stop
    raised.

    The stop's own reply (``bus.stop_agent``) says the CLI is asked to end what
    the agents left running and is returned before the CLI answers, so this is
    the only place a failed ask is said. Opens with ``PPTMSTR_SAYS`` for
    ``mode_change_notice``'s reason.
    """
    one = len(unconfirmed) == 1
    return "\n".join(
        [
            PPTMSTR_SAYS,
            *(
                f"- The CLI did not confirm that it stopped {who}: {why}"
                for who, why in unconfirmed
            ),
            f"- What {'it' if one else 'each of them'} had running -- a command in the "
            "foreground, a shell in the background -- may still be running: only the CLI's "
            "stop ends those, and pptmstr has no other hold on them. "
            f"{'Its' if one else 'Their'} tool calls are still refused at the gate, and "
            "nothing lifts the stop.",
            f"- If what {'it' if one else 'they'} left running matters, tell the operator, "
            "who can end it.",
        ]
    )


def _one_notice(*notices: str | None) -> str | None:
    """
    The notices a resume opens with as one message under one ``PPTMSTR_SAYS``,
    or None when there are none: one notice is one turn, and two turns ahead of
    the opening would be the session answering pptmstr twice before it reads
    what it was resumed for. A restart's are joined by ``restart_notice``,
    which keeps its closing instruction last.
    """
    said = [notice for notice in notices if notice is not None]
    if not said:
        return None
    rest = [notice.removeprefix(PPTMSTR_SAYS + "\n") for notice in said[1:]]
    return "\n".join([said[0], *rest])


@dataclass(frozen=True, slots=True)
class ToolsUnrecorded:
    """
    The resumed session's file is there and records no fingerprint of pptmstr's
    tools (``sessionfile.SessionFile.tools``): an older build ran it last, so
    which tools changed cannot be said, only that they may have.
    """


class RecordedTools(dict[str, str]):
    """
    The digests a session's file recorded, which is all an older build wrote,
    and ``shapes`` -- ``sessionfile.SessionFile.tool_shapes`` -- when the file
    has them. A ``dict`` so that every reader of the digests is unchanged, and
    a plain ``dict`` of digests is the same record without shapes: each changed
    tool is then sent whole (``tools_change_notice``).
    """

    def __init__(
        self, digests: Mapping[str, str], shapes: Mapping[str, Mapping[str, Any]] | None = None
    ) -> None:
        super().__init__(digests)
        self.shapes = shapes


# What a resume is told of the tools its conversation loaded: their digests as
# its file recorded them, ``ToolsUnrecorded``, or None for no file at all.
ToolsRecorded = Mapping[str, str] | ToolsUnrecorded | None


def recorded_tools(recorded: SessionFile | None) -> ToolsRecorded:
    """
    What a resumed session's file says of the tools its last run was served.

    None where there is no file: a conversation pptmstr never ran -- or that
    ``--fake`` ran -- loaded none of its tools, and a notice of them would be
    noise. ``ToolsUnrecorded`` for a file an older build wrote.
    """
    if recorded is None:
        return None
    if recorded.tools is None:
        return ToolsUnrecorded()
    return RecordedTools(recorded.tools, recorded.tool_shapes)


def tools_change_notice(
    recorded: ToolsRecorded, offered: Sequence[Tool[Any]], defined: Mapping[str, str]
) -> str | None:
    """
    The message a resumed session is sent when pptmstr's tools are not the ones
    its conversation loaded, or None when they are or nothing recorded any.

    ``offered`` is what this session's server registers (``bus.served``) and
    ``defined`` the fingerprint of every tool this build defines
    (``bus.tools_fingerprint``). A tool offered whose digest is not the
    recorded one -- or that was not recorded -- is named with its current
    description and input schema; a recorded tool this build no longer defines
    is named as removed. Where the file also recorded the tool's shape
    (``RecordedTools.shapes``), the notice names the parameters that were added,
    removed, changed or made required or optional and sends the schema of the
    added and changed ones alone (``_parameter_changes``), with the description
    only if it changed; a tool whose change that does not account for is sent
    whole, as is every changed tool of a file with digests only.

    **The text is the fix, not a pointer to one.** CLI 2.1.300 replays the
    definitions a conversation recorded when it first loaded them, and a
    ``ToolSearch`` reload returns only a reference to the same stale copy
    (planning/2026-11-29-a-session-never-fails-silently.md, A6, measured). So
    the notice says the conversation's copy is out of date and carries what
    holds. A file with no fingerprint gets the names alone: the whole table
    would be some 60 KB sent to say something may have changed.

    Opens with ``PPTMSTR_SAYS`` for ``mode_change_notice``'s reason.
    """
    if recorded is None:
        return None
    if isinstance(recorded, ToolsUnrecorded):
        names = ", ".join(f"`{qualified(spec.name)}`" for spec in offered)
        return "\n".join(
            [
                PPTMSTR_SAYS,
                "- This session was last run by a pptmstr that recorded nothing of the "
                "tools it served, so the definitions your conversation holds of these "
                "may be out of date, and loading them again with ToolSearch does not "
                f"refresh them: {names}. A call refused for its arguments may be one of "
                "them; read the refusal, not your earlier copy.",
            ]
        )
    changed = [spec for spec in offered if recorded.get(spec.name) != tool_digest(spec)]
    removed = [name for name in recorded if name not in defined]
    if not changed and not removed:
        return None
    lines = [
        PPTMSTR_SAYS,
        "- pptmstr's tools changed since this conversation loaded them. The "
        "definitions your conversation holds of the tools below are out of date, "
        "and loading them again with ToolSearch does not refresh them: what this "
        "message says of them is what holds.",
    ]
    shapes = recorded.shapes if isinstance(recorded, RecordedTools) else None
    for spec in changed:
        now = "changed" if spec.name in recorded else "is new"
        if shapes is not None and spec.name in shapes:
            parts = _parameter_changes(spec, shapes[spec.name])
            if parts:
                lines.append(f"- `{qualified(spec.name)}` {now}.")
                lines.extend(f"  {part}" for part in parts)
                continue
        description = "\n".join(f"  {line}" for line in spec.description.splitlines())
        lines.extend(
            [
                f"- `{qualified(spec.name)}` {now}. Its description now reads:",
                description,
                f"  Its input schema now is: {json.dumps(spec.schema, sort_keys=True)}",
            ]
        )
    lines.extend(
        f"- `{qualified(name)}` was removed: pptmstr no longer offers it." for name in removed
    )
    return "\n".join(lines)


def _parameter_changes(spec: Tool[Any], was: Mapping[str, Any]) -> list[str]:
    """
    What differs between ``spec`` and the shape its file recorded of it
    (``bus.tool_shape``), one line per kind, for ``tools_change_notice``: the
    description when it changed, the parameters added or changed with their
    schema now, those removed, and those that became required or optional.
    Empty when no such part differs, and also when the rest of the schema
    (``other``) does: the parts would then not account for the change, and the
    caller sends the tool whole.
    """
    now = tool_shape(spec)
    if was["other"] != now["other"]:
        return []
    properties = spec.schema.get("properties")
    schema_of = properties if isinstance(properties, dict) else {}
    before: Mapping[str, str] = was["parameters"]
    after: Mapping[str, str] = now["parameters"]
    added = [name for name in after if name not in before]
    changed = [name for name in after if name in before and after[name] != before[name]]
    removed = [name for name in before if name not in after]
    required_before, required_after = set(was["required"]), set(now["required"])
    lines: list[str] = []
    if was["description"] != now["description"]:
        description = "\n".join(f"    {line}" for line in spec.description.splitlines())
        lines.extend(["Its description now reads:", description])
    for label, names in (("Parameters added", added), ("Parameters changed", changed)):
        if names:
            lines.append(f"{label}, each with its schema now:")
            lines.extend(f"    `{n}`: {json.dumps(schema_of[n], sort_keys=True)}" for n in names)
    if removed:
        lines.append("Parameters removed: " + ", ".join(f"`{n}`" for n in removed) + ".")
    if required_after - required_before:
        lines.append(
            "Now required: "
            + ", ".join(f"`{n}`" for n in sorted(required_after - required_before))
            + "."
        )
    if required_before - required_after:
        lines.append(
            "No longer required: "
            + ", ".join(f"`{n}`" for n in sorted(required_before - required_after))
            + "."
        )
    return lines


def _arrangement(policy: Policy, contained: bool, region: str | None = None) -> str:
    """A rung and its containment as one short phrase, for the notice's first line."""
    if not contained:
        return f"gate `{policy.value}`, not contained"
    within = "" if region is None else f" to `{_one_line(region)}`"
    return f"gate `{policy.value}`, contained{within}"


class UncontainedAutonomy(RuntimeError):
    """
    The session would release every reviewed tool with no containment settings
    on its CLI process.

    **What the raise establishes is narrower than its name.** The guard,
    ``AgentSession._unpaired``, refuses a rung that requires containment unless
    the ``--settings`` string on the CLI's argv enables a sandbox
    (``gate.sandbox.is_contained``). Its passing says that settings asking for a
    sandbox were sent, and does not say that the CLI accepted them or that the
    sandbox came up. The paragraphs below argue why the pair matters; "sandbox" in
    them names what the settings ask for, and the check itself is on that request.

    ``Policy.AUTONOMOUS`` and the containment settings are one arrangement and not
    two options. The policy releases the tools; the sandbox is what bounds what a
    released ``Bash`` reaches, and it is the only thing that does -- the gate's
    write-region check covers the four CLI-process write tools and deliberately
    leaves commands to the sandbox. ``planning/2026-09-03`` §8 records the two as
    **not separable**, and an unpaired session is also one whose agents are told in
    their own prompt that Bash reaches no host but the API, which would be false.

    Raised at the two moments the pair can come apart, and from one predicate,
    ``AgentSession._unpaired``. ``run`` raises it ahead of the client, for a session
    constructed with the policy and no settings. ``set_policy`` raises it for a
    widening onto a session that has none and has not started: containment is
    ``--settings`` on the CLI's argv, so the dial is able to produce half the
    arrangement and a launch is the only thing able to produce the other half. A
    session that has started is refused any widening before this is asked
    (``WidenedWhileRunning``).

    Raised at start rather than at construction. The hazard is a session that
    *runs*: one built to exercise the gate and never started spawns no CLI, and
    making the pair unconstructible would oblige every such test to declare a
    sandbox it has nothing to say about.

    Raised rather than downgraded to ``STRICT``, or on the live path left as a
    silent no-op. A launch that quietly does something other than what it was asked
    for is the failure ``app._containment_refusal`` and ``launcher.floor_refusal``
    were both written to avoid, and the operator who ticked the box is owed the
    refusal. A dial move that quietly did nothing is the same failure one frame
    later: the caller that asked for the rung would go on to draw it.

    ``run``'s raise guards the next call site rather than an existing one: every
    spec pairs the two fields from its level (``requires_containment``, in
    ``ui/launcher`` and ``launchrequest``), ``app._start_launch`` is the only place
    in the tree that constructs an ``AgentSession``, and ``LaunchSpec.from_record``
    carries neither field, so a fork or relaunch drops both together.
    ``set_policy``'s is reachable: ``app._move_unrun`` moves the gate of a session
    object no run is behind, in either direction, and a move of an uncontained one
    to ``AUTONOMOUS`` is refused here and shown to the operator there.
    """


class WidenedWhileRunning(RuntimeError):
    """
    A move up the ladder was asked of a session whose run has begun.

    A mode is what a process is started with, not a field moved under it
    (planning/2026-11-25-a-mode-change-is-a-restart.md, B5): the system prompt,
    the worker prompts and ``--settings`` are all fixed by ``run`` when it builds
    the options, so a live widening leaves the gate at one rung and everything
    the process was told at another. The only way up is a restart
    (``app._restart_as``). Narrowing is not refused, since the brake has to bite
    before a restart can (R4a).

    Raised rather than ignored, for ``UncontainedAutonomy``'s reason: a caller
    that asked for the rung would otherwise go on to draw it.
    """


class UntrustedRegion(RuntimeError):
    """
    A session at a rung that writes unattended was about to start in a directory the
    operator has not trusted whose region reaches something: a repository below it,
    a look that could not finish, or a sensitive place, pptmstr's own trees and
    anything inside them among them (``region.untrusted_reach``).

    New Task's screen, ``app._start_launch`` and a request's release all ask this
    before a launch is handed to the pool, and none is the last point pptmstr
    controls: the pool can queue a session at its cap, or hold it behind a run that
    is still ending, for as long as other sessions live, and a directory judged then
    is a string that may lead somewhere else, hold something else, or have lost its
    trust by the time the slot frees. ``AgentSession.run`` is what every start goes
    through -- immediate, queued, held, relaunched -- so it asks there, of the
    string as it resolves at that moment.

    Raised rather than started under ``STRICT``. The operator asked for a session
    that runs unattended; one that quietly runs attended instead sits parked on its
    first tool call with nobody expecting to be asked.

    **What this does not close.** The answer is a ``realpath`` and a walk taken in
    this process just before the SDK spawns the CLI. The CLI is handed the same
    string and resolves it again in its own process, and nothing holds the
    directory still between the two, or stops a repository being put below it
    after. Closing that needs the spawn to be given something that cannot be
    re-pointed -- an open directory, or enforcement inside the sandbox -- and
    neither is something this side of the process boundary has.
    """


def _reported_session_id(message: object) -> str | None:
    """
    The session id a message says the CLI is actually using, or None if it does not
    say.

    Two sources, deliberately. ``ResultMessage.session_id`` is the authoritative one
    -- a required attribute, reported after the CLI has settled what it is doing. The
    ``init`` frame is the early one, and it is worth having only because it arrives
    at the handshake rather than a whole turn later.

    The ``init`` id is read out of ``data`` because ``SystemMessage`` carries nothing
    but ``subtype`` and ``data`` -- there is no attribute to reach for. Elsewhere this
    codebase refuses the init frame precisely because it echoes argv back; that
    objection does not apply to a comparison whose whole purpose is to catch the CLI
    disagreeing with the one id we passed it.

    ``UserMessage`` is not a source: it has no ``session_id`` at all.
    """
    if isinstance(message, ResultMessage):
        return message.session_id
    if isinstance(message, SystemMessage) and message.subtype == "init":
        reported = message.data.get("session_id")
        return reported if isinstance(reported, str) and reported else None
    return None


def _split_address(address: str) -> tuple[str, int]:
    """
    An instance address as the role it belongs to and its ordinal.

    ``builder-2`` is the second agent in the ``builder`` role; a bare ``builder`` is
    the first. The inverse of the ``_address_for`` allocation, and the thing that
    lets ``role_status`` tell an ordinal nobody is running from a name nobody has.
    """
    base, _, ordinal = address.rpartition("-")
    if base and ordinal.isdigit() and int(ordinal) >= 2:
        return base, int(ordinal)
    return address, 1


# The role the CLI gives an Agent call that names no ``subagent_type``: its
# built-in general-purpose agent, reported as ``agent_type`` in SubagentStart and
# in the child's own PreToolUse (CLI 2.1.300, read from its embedded JS:
# ``E??az.agentType`` with ``az={agentType:"general-purpose",...}``).
UNTYPED_AGENT = "general-purpose"


def _spawn_key(subagent_type: str) -> str:
    """
    The name both halves of the spawn join agree to call a role.

    The Agent call writes ``subagent_type`` and ``SubagentStart`` reports
    ``agent_type``; case and surrounding space are the only ways those two can name
    one role differently. A call that named no role is keyed as the role the CLI
    starts it in, ``UNTYPED_AGENT``, so its child's start meets it: the root's
    call gets its transcript join and leaves no entry counting against the cap,
    and a sub-agent's call files its child under it for a stop to reach.
    """
    return subagent_type.strip().lower() or UNTYPED_AGENT


@dataclass(slots=True)
class _NestedSpawn:
    """
    A sub-agent's Agent call the gate allowed and no SubagentStart has claimed.

    ``ambiguous_until`` bounds the one guess ``_take_nested_parent`` makes for it.
    It is None until a start in its role arrives while the root also has a call
    admitted there; that start is then attributed to ``parent``, and the bound is
    set to the root's count of starts in the role once every root call pending at
    that moment has started. Until the count reaches it, a start in the role may
    be this call's child and is attributed to ``parent``; after it, every root
    call still pending was admitted after the guess, and a start is one of
    those. Mutable because the guess is the entry's own state and the queue holds
    the entry, not a copy.
    """

    parent: str
    ambiguous_until: int | None = None


def _hook_output(decision: str, reason: str | None = None) -> HookJSONOutput:
    """
    Build a PreToolUse hook result.

    Typed as the HookJSONOutput union because the concrete sync variant is not in
    the SDK's public exports.

    The decision is nested under ``hookSpecificOutput`` and carries its own
    ``hookEventName``. A top-level ``permissionDecision`` -- the shape the design
    sketch originally showed -- is accepted by the type checker and silently is not
    a decision at all.
    """
    specific: dict[str, Any] = {"hookEventName": "PreToolUse", "permissionDecision": decision}
    if reason is not None:
        specific["permissionDecisionReason"] = reason
    return cast(HookJSONOutput, {"hookSpecificOutput": specific})


_DENIAL = (
    "[pptmstr gate] Your {tool} call was refused and did not run, so it produced no "
    "output. It was refused by {source}. The text below the line is that refusal's "
    "reason, addressed to you -- it is not {tool}'s output and nothing it says was "
    "observed by running the call.\n"
    "----\n"
    "{reason}"
)


# Who refused a call, in the words the frame puts in front of the model.
#
# Three sources and not two. A policy refusal and an operator's refusal were always
# distinct -- one is the session saying it cannot run this at all, the other a human
# saying not like that -- and the third is the gate itself ending a park nobody
# answered. That one has to be distinguishable from the operator's or a dead gate
# reads as a patient one: an agent told a human declined its call rewrites it and
# comes back, which against a host that has stopped is the exact loop that cost
# session 7f0b40c2 three silent six-hour cycles.
DENIED_BY_OPERATOR = "the human operator reviewing this session"
DENIED_BY_POLICY = "this session's tool policy, with no human asked"
DENIED_BY_HOST = "this session's approval gate, on behalf of a host that has stopped"
DENIED_BY_LEAD = "the lead of this session, which has stopped you"
DENIED_BY_STOP = "the stop the lead of this session put on the agent it is addressed to"


def _deny(tool_name: str, reason: str, *, source: str = DENIED_BY_POLICY) -> HookJSONOutput:
    """
    Refuse a call, framed so the reason cannot be read as the call's output.

    The CLI delivers ``permissionDecisionReason`` to the model as the tool result for
    the denied call -- the same slot a successful call's output arrives in. For Bash
    that is indistinguishable from stdout: an operator who rejects `git push` with
    "use the release target instead" hands the agent a shell transcript saying so, and
    the agent reasons on from a command it believes ran.

    Every denial goes through here rather than through ``_hook_output`` directly, so
    no path can emit a bare reason. The operator's own words are kept verbatim below
    the rule -- the frame says who is speaking, it does not paraphrase them (§5.3).
    """
    return _hook_output("deny", _DENIAL.format(tool=tool_name, source=source, reason=reason))


def _allow_with(edited_args: Mapping[str, Any] | None) -> HookJSONOutput:
    """Allow, optionally replacing the arguments the agent asked for (§5.3)."""
    specific: dict[str, Any] = {"hookEventName": "PreToolUse", "permissionDecision": "allow"}
    if edited_args is not None:
        specific["updatedInput"] = dict(edited_args)
    return cast(HookJSONOutput, {"hookSpecificOutput": specific})


def _is_allow(decision: HookJSONOutput | None) -> bool:
    """
    Whether a gate answer lets the tool run, and so whether a PostToolUse is owed.

    Read back off the returned object rather than tracked alongside it, so a path that
    returns an allow without saying so cannot leave the two disagreeing. Anything this
    cannot read as an explicit allow is treated as a call that will not run: closing the
    bracket early costs one long call its veto, leaving it open costs the agent its whole
    liveness for the session.
    """
    if not isinstance(decision, dict):
        return False
    specific = decision.get("hookSpecificOutput")
    if not isinstance(specific, dict):
        return False
    return specific.get("permissionDecision") == "allow"


def _updated_input(decision: HookJSONOutput) -> Mapping[str, Any] | None:
    """The arguments an allow replaced the agent's with, or None when it kept them."""
    specific = decision.get("hookSpecificOutput")
    if not isinstance(specific, dict):
        return None
    edited = specific.get("updatedInput")
    return edited if isinstance(edited, dict) else None


def _located(raw: str, base: Path | None = None) -> Path | None:
    """
    ``raw`` as one absolute path with its symlinks followed, or None when the
    filesystem cannot say where it is.

    ``base`` is what a relative path is measured from -- the directory the agent is
    running in, not this process's. The two differ whenever a session was launched
    somewhere other than where pptmstr was started, and a relative ``file_path``
    means the agent's directory.

    None for a symlink loop, a ``~user`` with no home, or a string the OS will not
    accept as a path at all. ``tree._resolved`` makes the same distinction and its
    caller treats None as *inside*, which is fail-closed for the question that asks
    whether pptmstr's own source is exposed and fail-open for the one asked here.
    So the answer is separated from the comparison: this says where a path is, and
    the caller below decides that nowhere is a refusal.

    ``ValueError`` is caught beside the other two and is the reason this is total.
    An embedded NUL raises it rather than ``OSError``, and every string here came
    from a model: an exception out of this runs up through ``PreToolUse`` into the
    CLI's hook machinery, and what that does with a hook that raised is unmeasured.
    A refusal is an answer this gate chose; a raise is one it did not.
    """
    try:
        named = Path(raw).expanduser()
        return placed(base / named if base is not None else named)
    except (OSError, RuntimeError, ValueError):
        return None


def _escapes_write_region(tool_name: str, tool_input: Mapping[str, Any], region: str) -> str | None:
    """
    Why this write may not run inside ``region``, or None when it may.

    **The replacement bound for the write tools.** ``planning/2026-09-03`` §9 defers
    cwd-containment in the gate because "§4 supersedes the need for it under this
    mode" -- §4 being the CLI's Bash sandbox, whose writable region is the session's
    cwd and, when that cwd is a linked worktree, the main repository's git directory
    as well (``planning/2026-10-07-a-session-can-run-in-its-own-worktree.md`` D2,
    measured on CLI 2.1.292).

    That supersession holds only while ``Bash`` is the only tool a policy releases:
    ``Write``, ``Edit``, ``MultiEdit`` and ``NotebookEdit`` run inside the
    CLI process, which the sandbox does not cover, so a policy that releases them
    without this reaches the whole filesystem. What this buys is a bound of region
    -- a released write tool names nothing outside the session's directory -- and
    not the process boundary §4 has.

    **The one test is whether the resolved target lies inside the resolved
    region.** Nothing under the region is excluded, so this is not a statement
    that a released write tool reaches no more than a released ``Bash`` does:
    neither region contains the other, and ``_write_region`` says where each
    exceeds the other and what is unmeasured about it.

    §3 closed content-classification of ``Bash`` on the ground that the parser
    becomes the security property. That objection does not reach here: these four
    name their target in a declared argument, and ``model.written_path`` is the
    extractor the write ledger has read it with since 09-01.

    **Everything that cannot be placed is refused.** A tool in the write set whose
    target this build cannot read, a path the filesystem cannot locate, a region it
    cannot locate, a spelling two readers would resolve differently: each is a case
    where containment cannot be *shown*, and the only safe reading of that is no.

    **A padded spelling is one of those, and it is the one that bit.** ``Path(" /x")``
    is *relative* -- its first component is a space -- so an absolute-looking target
    with a leading space joined the region and passed. Stripping it here instead
    would be worse than refusing: the strip has to happen in the CLI as well for the
    two to name one file, and nothing has measured that it does. Refusing covers
    both readings, and it cannot be fixed in ``written_path`` because
    ``planning/2026-09-03`` §11 U5 requires that function to normalise exactly as
    ``normalised_touches`` and ``relative_write`` do -- changing one of the three
    alone is what produces a false accusation against a compliant agent.

    **Components, not characters** -- ``lies_inside_checkout`` does the comparison,
    so ``/src/proj-scratch`` is not swept inside ``/src/proj`` by a string prefix,
    and both sides are resolved before it, so a symlink out of the region is
    followed rather than trusted.

    **This decides before the call runs, and the sandbox denies as it runs.** The
    region is resolved here, at gate time; the write happens afterwards, inside the
    CLI process. A directory component of an approved path that becomes a symlink
    out of the region in between is not something any ``PreToolUse`` check can see,
    and the mode's parallel sub-agents are what make that window addressable at
    all. It is a limit of where the check can live rather than of how it is
    written: closing it needs enforcement at the write, which is the process
    boundary §4 has and this does not. Hard links are outside it for the same
    reason, and outside the sandbox's reach too.

    **Blocking IO on the asyncio thread, and affordably so.** Resolving a path is
    two or three ``realpath`` walks -- 42us for a file four directories deep on
    this machine -- against a gate call that otherwise ends in an await the CLI
    holds open for up to ``APPROVAL_TIMEOUT_S``. It runs only for the four write
    tools and only when they were auto-approved, so the sessions that pay it are
    the ones with no park to pay instead.
    """
    if tool_name not in WRITING_TOOLS:
        return None

    home = _located(region)
    if home is None:
        return (
            f"{tool_name} was refused because this session cannot locate its own "
            f"directory ({region!r}), so no write can be shown to stay inside it."
        )

    raw = written_path(tool_name, tool_input)
    if raw is None:
        return (
            f"{tool_name} names no readable target path, and this session bounds its "
            f"writes to {home} -- a write whose destination cannot be read cannot be "
            f"shown to be inside it. Name the file in the argument the tool declares."
        )

    if raw != raw.strip():
        return (
            f"{tool_name} names {raw!r}, whose spelling carries leading or trailing "
            f"whitespace. Two readers can disagree about what that names -- "
            f"{raw.strip()!r} is what it looks like and is not what this build "
            f"resolves -- so containment cannot be shown for it either way. Name the "
            f"file without the padding."
        )

    target = _located(raw, home)
    if target is None or not lies_inside_checkout(str(target), str(home)):
        return (
            f"{tool_name} names {raw}, which is outside {home}. This session runs "
            f"unattended, so its writes are bounded to that directory the same way the "
            f"sandbox bounds Bash to it, and no operator will be asked. Write under "
            f"{home} instead; work that has to leave it is work for a session that has "
            f"somebody watching."
        )
    return None


def _names_memory(parts: Sequence[str]) -> bool:
    """
    Whether a path's components run through a Claude Code memory directory:
    ``.claude/agent-memory*/`` (a sub-agent's ``project`` and ``local`` scopes, and
    ``user`` under the home directory) or ``.claude/projects/<slug>/memory/`` (auto
    memory). Matched anywhere in the path rather than only at the region's root, so
    the answer does not depend on which ancestor the CLI counts as the project.
    """
    for i, part in enumerate(parts):
        if part != ".claude":
            continue
        rest = parts[i + 1 :]
        if rest and rest[0].startswith("agent-memory"):
            return True
        if len(rest) >= 3 and rest[0] == "projects" and rest[2] == "memory":
            return True
    return False


def _writes_memory(tool_name: str, tool_input: Mapping[str, Any], region: str) -> str | None:
    """
    Why this write into a Claude Code memory directory may not run, or None when
    it names none. Asked of an unattended session's auto-approved writes only,
    after ``_escapes_write_region`` has passed them.

    That check refuses auto memory under ``~/.claude/projects`` because it is
    outside ``cwd``. It cannot refuse a sub-agent's ``project`` or ``local``
    memory, which the CLI keeps at ``.claude/agent-memory/<name>/`` and
    ``.claude/agent-memory-local/<name>/`` inside ``cwd``
    (https://code.claude.com/docs/en/sub-agents, "Enable persistent memory"), nor
    auto memory for a session whose ``cwd`` contains the home directory. And
    ``AUTO_MEMORY_OFF`` reaches neither a session moved to ``AUTONOMOUS`` while it
    runs nor a write the model makes by hand. So this refuses by name.

    Both the spelling as joined to the region and the resolved target are
    measured, and either naming a memory directory refuses: a symlink into one is
    caught by the second, and a memory directory that is itself a symlink out to
    somewhere else in the region by the first.
    """
    if tool_name not in WRITING_TOOLS:
        return None
    raw = written_path(tool_name, tool_input)
    if raw is None:
        return None
    try:
        spelled = Path(region) / Path(raw).expanduser()
    except (RuntimeError, ValueError):
        spelled = Path(raw)
    target = _located(raw, _located(region))
    if not (_names_memory(spelled.parts) or (target is not None and _names_memory(target.parts))):
        return None
    return (
        f"{tool_name} names {raw}, which is a Claude Code memory directory. This session "
        f"runs unattended, and memory is not its to write: what is written there is "
        f"loaded into later sessions with nobody reading it first. Keep a lesson in a "
        f"note inside this session's directory, or send it over a link this session "
        f"holds."
    )


# TaskCreate does not choose its own id: the call carries a subject, and the id the
# CLI assigned appears only in the result text -- "Task #3 created successfully: ...".
_TASK_CREATED = re.compile(r"[Tt]ask #(\d+)")

# The topic column's budget. Enforced on the composed string rather than on the
# argument alone, so a prefix cannot push the result past it.
_TOPIC_LIMIT = 55


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _text_arg(args: Mapping[str, Any], key: str) -> str:
    """
    A tool argument as display text, or "" when it is absent or unusable.

    ``taskId`` has been observed as a string, but the tool schema is the CLI's to
    change and an integer id would read identically -- so accept both rather than
    silently losing the join if it ever arrives as a number.
    """
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, str | int):
        return ""
    return str(value).strip()


def _tool_topic(tool_name: str, tool_input: dict[str, Any]) -> str:
    """
    A thinking topic derived mechanically from the tool call.

    Free and always current, which is the requirement -- this field is visible every
    frame, so it must never be produced by a summarisation call.

    ``subject`` leads because TaskCreate carries both it and a longer ``description``
    of the same item: the subject is the one-line form written to be read.
    """
    for key in ("subject", "file_path", "path", "pattern", "command", "url", "description"):
        value = _text_arg(tool_input, key)
        if value:
            return _clip(f"{tool_name.lower()} {value}", _TOPIC_LIMIT)
    return tool_name.lower()


@dataclass
class Translator:
    """
    Turns SDK messages into intents and transcript writes.

    Split out from the IO so it can be tested without a subprocess: feed it message
    objects, assert on the intents that come back. The transcript is written as a
    side effect because it is append-only and deliberately outside the intent path
    (I7) -- routing a token stream through the queue would put one item per token on
    the UI thread.
    """

    node_id: NodeId
    transcript: Transcript
    # ResultMessage reports a cost per result rather than a running total, but which
    # of those it is has not been confirmed against a multi-turn session. Tracking
    # the last value and emitting the difference is correct either way: if it is
    # cumulative the delta is the increment, and if it is per-turn the previous
    # value has already been banked and reset to 0 does not subtract.
    _last_cost: float = 0.0
    # Tool calls whose result has not arrived, so a ToolResultBlock can name what it
    # belongs to. A result takes its id out (``_user``), so a repeat result for the
    # same id is named by nothing, and the map holds only calls still in flight.
    _tool_names: dict[str, str] = field(default_factory=dict)
    # Nodes whose deltas have already written the current message's content. Added
    # by _stream, consumed and discarded by _assistant. Keyed by node because a
    # sub-agent's deltas and the root's complete message interleave on one stream,
    # and a single flag would let one suppress the other's text entirely. A mark is
    # cleared only by a complete message for the *same* node, so a node whose
    # attribution changes between its deltas and its message keeps its mark.
    _streamed_nodes: set[NodeId] = field(default_factory=set)
    # The model id each node's assistant messages were last reported under, so a
    # ``ModelReported`` is emitted only when it changes, not once per message.
    _models_reported: dict[NodeId, str] = field(default_factory=dict)
    # taskId -> subject, so a TaskUpdate carrying nothing but an id and a status can
    # still say which piece of work it is about. This is the agent's own statement of
    # what it is driving towards, which no amount of deriving from file paths reaches.
    _task_subjects: dict[str, str] = field(default_factory=dict)
    # tool_use_id -> subject, for TaskCreate calls whose result has not arrived yet
    # and whose id is therefore not known.
    _pending_task_subjects: dict[str, str] = field(default_factory=dict)
    # tool_use_id of an Agent call -> the sub-agent NodeId it became. Populated by
    # the session once SubagentStart has been joined; used to route Task* progress,
    # which is keyed by tool_use_id rather than agent_id (§2.5.1).
    subagent_by_tool_use: dict[str, NodeId] = field(default_factory=dict)
    # Sub-agent NodeId -> the Transcript that node's record holds. Published by the
    # session, which mints the buffer at spawn and hands the same object to the
    # store on AgentSpawned (intents.py) -- both sides must write and read one
    # object or the UI gets an empty buffer while the driver fills an orphan.
    subagent_transcripts: dict[NodeId, Transcript] = field(default_factory=dict)

    def _node_of(self, message: object) -> NodeId:
        """
        Which node a message describes.

        Sub-agent messages carry parent_tool_use_id -- the id of the Agent call that
        spawned them -- so without this every sub-agent's activity is attributed to
        its parent, and the parent row narrates work it is not doing.
        """
        parent = getattr(message, "parent_tool_use_id", None)
        if parent:
            return self.subagent_by_tool_use.get(parent, self.node_id)
        return self.node_id

    def _transcript_of(self, node: NodeId) -> Transcript:
        """
        The buffer a node's segments belong in.

        An unknown node falls back to the session's rather than being dropped: a
        sub-agent whose spawn join is still missing is already attributed to the
        root by _node_of, and the two must not disagree about where its words go.
        """
        if node == self.node_id:
            return self.transcript
        return self.subagent_transcripts.get(node, self.transcript)

    def handle(self, message: object) -> list[Intent]:
        if isinstance(message, AssistantMessage):
            return self._assistant(message)
        if isinstance(message, UserMessage):
            return self._user(message)
        if isinstance(message, ResultMessage):
            return self._result(message)
        if isinstance(message, RateLimitEvent):
            return self._rate_limit(message)
        if isinstance(message, StreamEvent):
            return self._stream(message)
        if isinstance(message, SystemMessage):
            return self._system(message)
        return []

    # -- complete messages -------------------------------------------------------

    def _assistant(self, msg: AssistantMessage) -> list[Intent]:
        out: list[Intent] = []
        topic: str | None = None
        node = self._node_of(msg)
        transcript = self._transcript_of(node)

        # With include_partial_messages on, every text and thinking block has already
        # arrived delta by delta, and the complete message repeats it in full. Writing
        # both doubles the transcript -- a one-character answer came back as "99".
        # The deltas win because they are what makes reasoning visible as it happens
        # (goal #3); the complete message is still the only source of usage, tool
        # calls and state, so it is not simply ignored.
        already_streamed = node in self._streamed_nodes
        self._streamed_nodes.discard(node)

        for block in msg.content:
            if isinstance(block, ThinkingBlock):
                if not already_streamed:
                    transcript.append(SegmentKind.REASONING, block.thinking)
            elif isinstance(block, TextBlock):
                if not already_streamed:
                    transcript.append(SegmentKind.OUTPUT, block.text)
            elif isinstance(block, ToolUseBlock):
                self._tool_names[block.id] = block.name
                self._note_task(block)
                transcript.append_tool_call(block.id, block.name, block.input)
                topic = self._topic_for(block)

        if msg.usage:
            out.append(UsageAccrued(node, _usage_from(msg.usage)))
        # The model the CLI ran this message under, which an alias such as
        # "opus" names only once the CLI resolves it.
        if msg.model and self._models_reported.get(node) != msg.model:
            self._models_reported[node] = msg.model
            out.append(ModelReported(node, msg.model))
        out.append(
            StateChanged(
                node,
                AgentState.CALLING_TOOL if topic else AgentState.THINKING,
                topic=topic,
            )
        )
        return out

    # -- the agent's own task list -----------------------------------------------

    def _note_task(self, block: ToolUseBlock) -> None:
        """Record what a task-list call says, so a later status change can be named."""
        if block.name == "TaskCreate":
            subject = _text_arg(block.input, "subject")
            if subject:
                self._pending_task_subjects[block.id] = subject
        elif block.name == "TaskUpdate":
            # An update may rename an item as well as move it; when it carries a
            # subject, that is the newer truth and replaces what create recorded.
            task_id = _text_arg(block.input, "taskId")
            subject = _text_arg(block.input, "subject")
            if task_id and subject:
                self._task_subjects[task_id] = subject

    def _bind_task_id(self, block: ToolResultBlock) -> None:
        """
        Join the id the CLI assigned to the subject the call asked for.

        The two halves arrive in different messages -- subject in the call, id in the
        result -- so this is the only point at which they can be put together. The
        subject is taken from the call rather than parsed back out of the result
        text, because the call is what the agent actually wrote.
        """
        subject = self._pending_task_subjects.pop(block.tool_use_id, None)
        if subject is None or block.is_error:
            return
        content = block.content if isinstance(block.content, str) else repr(block.content)
        found = _TASK_CREATED.search(content)
        if found:
            self._task_subjects[found.group(1)] = subject

    def _topic_for(self, block: ToolUseBlock) -> str:
        if block.name == "TaskUpdate":
            return self._task_update_topic(block.input)
        return _tool_topic(block.name, block.input)

    def _task_update_topic(self, args: dict[str, Any]) -> str:
        """
        A status change named by the work it refers to.

        Deliberately not prefixed with the tool name the way every other topic is:
        "taskupdate write the tests" describes the mechanism, and the point of this
        row is the goal. An in-progress item is simply the topic; any other status is
        prefixed with itself, because "the agent is working on X" and "the agent has
        finished X" must not read identically.
        """
        task_id = _text_arg(args, "taskId")
        status = _text_arg(args, "status").replace("_", " ")
        subject = _text_arg(args, "subject") or self._task_subjects.get(task_id, "")
        # An id we never saw created belongs to a session that predates this
        # translator -- a resumed conversation. "task 3" is thin, but it is true, and
        # it is more than the bare tool name.
        label = subject or (f"task {task_id}" if task_id else "task")
        if status and status != "in progress":
            label = f"{status}: {label}"
        return _clip(label, _TOPIC_LIMIT)

    # -- tool results ------------------------------------------------------------

    def _user(self, msg: UserMessage) -> list[Intent]:
        """
        Tool results arrive as user messages -- that is how the protocol carries them
        back to the model, not a sign the operator typed anything.
        """
        node = self._node_of(msg)
        if isinstance(msg.content, str):
            return []
        transcript = self._transcript_of(node)
        for block in msg.content:
            if isinstance(block, ToolResultBlock):
                self._bind_task_id(block)
                name = self._tool_names.pop(block.tool_use_id, "tool")
                transcript.append_tool_result(
                    block.tool_use_id, name, block.content, is_error=bool(block.is_error)
                )
        return [StateChanged(node, AgentState.THINKING)]

    def _result(self, msg: ResultMessage) -> list[Intent]:
        out: list[Intent] = []
        cost = msg.total_cost_usd or 0.0
        delta = max(0.0, cost - self._last_cost)
        self._last_cost = max(self._last_cost, cost)
        if delta:
            out.append(UsageAccrued(self.node_id, UsageRollup(total_cost_usd=delta)))

        if msg.is_error:
            detail = "; ".join(msg.errors or []) or msg.subtype
            if msg.api_error_status:
                detail = f"HTTP {msg.api_error_status}: {detail}"
            self.transcript.append(SegmentKind.ERROR, f"\n{detail}\n")
            self.transcript.end_turn()
            out.append(
                AgentFinished(self.node_id, AgentState.FAILED, time.monotonic(), error=detail)
            )
            return out

        # No state intent for a turn that merely ended, interrupted or not. A
        # ResultMessage is a turn boundary and only ``run()`` knows what that means
        # for the node -- it is the one place that has waited out the sub-agent
        # grace window and the context poll first. Deciding here means naming a
        # state before the facts that would settle it exist. The transcript is
        # told, though: a ResultMessage is the only place a turn's end is known,
        # and the prompts that joined the turn end with it (``Transcript.end_turn``).
        self.transcript.end_turn()
        return out

    def _rate_limit(self, msg: RateLimitEvent) -> list[Intent]:
        info = msg.rate_limit_info
        if info.status == "rejected":
            return [
                StateChanged(
                    self.node_id,
                    AgentState.RATE_LIMITED,
                    topic=f"rate limited ({info.rate_limit_type})",
                )
            ]
        if info.status == "allowed_warning":
            # Not a state change: the agent is still working. Surfacing it as a topic
            # keeps "approaching a limit" visible without claiming it has stopped.
            return [TopicChanged(self.node_id, f"nearing rate limit ({info.rate_limit_type})")]
        return []

    def _system(self, msg: SystemMessage) -> list[Intent]:
        if msg.subtype in ("task_started", "task_progress"):
            # The one live signal a background sub-agent gives: a human-readable
            # description of what it is doing. Free and current -- exactly what a
            # thinking topic is supposed to be (§2.6), and the only thing standing
            # in for the stream sub-agents do not produce.
            data = msg.data
            tool_use_id = str(data.get("tool_use_id", ""))
            description = str(data.get("description", "") or "")
            node = self.subagent_by_tool_use.get(tool_use_id)
            if node is not None and description:
                return [SubagentProgress(node, description)]
            return []
        if msg.subtype == "compact_boundary":
            self.transcript.append(
                SegmentKind.COMPACTION, "\n--- context compacted; earlier reasoning discarded ---\n"
            )
            return [CompactionObserved(self.node_id, time.monotonic(), trigger="auto")]
        return []

    # -- partial messages --------------------------------------------------------

    def _stream(self, msg: StreamEvent) -> list[Intent]:
        """
        Token-level deltas, so reasoning is surfaced as it streams rather than
        reconstructed after the fact (goal #3).

        Recording the node in ``_streamed_nodes`` tells the complete AssistantMessage
        that follows not to write the same text again. Doing it with a marker rather
        than by comparing content means it also behaves correctly when streaming is
        unavailable -- the node is absent and the complete message is the source.

        ``input_json_delta`` is deliberately dropped. It carries raw JSON fragments
        of a tool call's arguments, which would interleave with the formatted call
        the complete message produces and read as corruption. Live partial arguments
        are worth having, but they need per-block segments to render sanely, and that
        belongs with the transcript pane in step 7.
        """
        event = msg.event
        if event.get("type") != "content_block_delta":
            return []
        delta = event.get("delta") or {}
        kind = delta.get("type")
        node = self._node_of(msg)
        if kind == "thinking_delta":
            self._transcript_of(node).append(SegmentKind.REASONING, delta.get("thinking", ""))
            self._streamed_nodes.add(node)
        elif kind == "text_delta":
            self._transcript_of(node).append(SegmentKind.OUTPUT, delta.get("text", ""))
            self._streamed_nodes.add(node)
        return []


_ENDED_WAITING = "the session ended while it waited its turn"
"""Why a prompt still held when its run ended was not sent (``AgentSession._drop_held``)."""


class Author(Enum):
    """Who wrote a prompt handed to the CLI (``Outbox``)."""

    OPERATOR = "operator"
    PPTMSTR = "pptmstr"


class Sent(Enum):
    """
    What became of an operator's prompt (``AgentSession.send``).

    ``HANDED``: the client took it. ``HELD``: the outbox holds it behind a
    notice of pptmstr's still in the CLI's queue (``Outbox``), and it goes when
    that turn ends, or never if the run ends first. ``DROPPED``: there was no
    client to hand it to.

    **Not a truth value.** Read as one, ``HELD`` would pass for a prompt the
    CLI has, which it may never get; so asking it raises.
    """

    HANDED = "handed"
    HELD = "held"
    DROPPED = "dropped"

    def __bool__(self) -> bool:
        raise TypeError("Sent is not a truth value: compare it with a member")


@dataclass(slots=True)
class _Prompt:
    """
    An operator's prompt from its line to its last receipt (``Receipt``): its
    text as typed, the end of its line, whether it goes back to the compose
    box if it is not delivered (a fresh launch's opening, the task the card
    keeps, does not; a resume's message does), and whether it
    runs as a turn of its own (``alone``): handed between turns, or handed
    during one that ended before taking it (rule D, ``Outbox``). ``held`` is
    whether the outbox held it, so its turn opens when it goes rather than
    where its line was written (``Transcript.hand_prompt``).

    What the stream showed since it was handed: ``tool_result``, a root tool
    result, which is the CLI putting it beside that result in the running turn;
    then ``went_on``, the root's model saying something after that tool result
    (``_the_model_went_on``). Both are what lets a result cover one handed
    during a running turn (``AgentSession._answered``).

    ``receipt`` is its receipt as the bookkeeping last settled it, written on
    its line from when ``handed``: the client has taken it (``_send_now``).
    """

    text: str
    line: int
    give_back: bool
    alone: bool = True
    held: bool = False
    tool_result: bool = False
    went_on: bool = False
    receipt: Receipt | None = None
    handed: bool = False


@dataclass(frozen=True, slots=True)
class _Held:
    """
    A prompt the outbox is holding: whose it is, what hands it over, the
    operator's text, so a prompt that never went can say so in the log, and
    whom to tell once it is handed over (``AgentSession.send``'s ``on_handed``).
    ``prompt`` is an operator's prompt's receipt bookkeeping; None for a
    notice of pptmstr's.
    """

    author: Author
    deliver: Callable[[], Awaitable[bool]]
    text: str | None
    on_handed: Callable[[], None] | None = None
    prompt: _Prompt | None = None


def _answers_a_prompt(result: ResultMessage) -> bool:
    """
    Whether ``result`` ends a turn a prompt of ours started. A turn the CLI
    injects by itself (a background task's notification, a peer's message)
    carries an ``origin`` naming it; a prompt handed through ``query`` carries
    none, or ``human``. Read for receipts only (``AgentSession._answered``):
    for what is owed, any result ends the turn in progress (``Outbox``).
    """
    origin = getattr(result, "origin", None)
    return not isinstance(origin, Mapping) or origin.get("kind") in (None, "human")


def _aborted(result: ResultMessage) -> bool:
    """Whether ``result`` ends a turn the operator cut short (``interrupt``)."""
    return result.terminal_reason in ("aborted_streaming", "aborted_tools")


def _the_model_went_on(message: object) -> bool:
    """
    Whether ``message`` is the root's model saying something: a complete
    assistant message of the root's. A prompt joined beside a tool result
    reaches the model with the request after it, so the turn took it in only
    if one of these comes back after that tool result (``AgentSession._answered``).
    A sub-agent's messages are not the root's turn.
    """
    return isinstance(message, AssistantMessage) and message.parent_tool_use_id is None


def _a_root_tool_result(message: object) -> bool:
    """
    Whether ``message`` carries a tool result of the root's turn: where the CLI
    puts a prompt handed during that turn (rule D, ``Outbox``). A sub-agent's
    tool result is not the root's turn taking anything.
    """
    return (
        isinstance(message, UserMessage)
        and message.parent_tool_use_id is None
        and not isinstance(message.content, str)
        and any(isinstance(block, ToolResultBlock) for block in message.content)
    )


def _of_a_root_turn(message: object) -> bool:
    """
    Whether ``message`` is part of a turn of the root's: the ``init`` frame the
    CLI sends before every turn, or anything the root's model or its tools say.
    A sub-agent's messages and the CLI's other system frames are not.
    """
    if isinstance(message, SystemMessage):
        return message.subtype == "init"
    if isinstance(message, (AssistantMessage, UserMessage, StreamEvent)):
        return message.parent_tool_use_id is None
    return False


@dataclass
class Outbox:
    """
    The one place a session's prompts leave for the CLI, and the rule they leave
    by: **a prompt of one author is never handed over while a prompt of the
    other's may still be waiting in the CLI's queue.**

    The CLI takes every prompt waiting in its queue at once when it starts a turn,
    and records them as one user entry (CLI 2.1.300, sb-4). An entry holding a
    notice of pptmstr's and words of the operator's says one of them in the
    other's name, and the metrics read the entry by how it opens. Prompts of one
    author may still go together, as they always have.

    What can be observed is what was handed over and what comes back. ``owed``
    is whether a result of ours is still to come, 0 or 1, and ``author`` is
    whose. Each prompt handed over is in one of three places:

    - ``_next``: it runs in the next turn. A prompt handed between turns, and
      any handed before anything of that turn was read, since the CLI takes them
      together when the turn starts. The turn's first message (its ``init``)
      moves them into it.
    - ``_this``: it is in the turn under way.
    - ``_unjoined``: handed while a turn was under way, and nothing yet shows
      where it went.

    **Rule D: where a mid-turn prompt lands is settled by what follows it**
    (measured on CLI 2.1.300, 2026-11-30, ``scripts/verify_mid_turn_query.py
    --mode order`` and ``--mode last-reply``, quoted in
    ``planning/2026-11-29-a-session-never-fails-silently.md``, A4). Handed
    during a tool call, the CLI puts it beside that call's result, and the
    turn's one result covers it: a root tool result read after the hand-over
    moves it into the turn. Handed during the turn's last reply, with no tool
    call after it, it runs next as a turn of its own: the turn's result, with no
    tool result read since the hand-over, moves it to ``_next``. Its author then
    still owns what is owed, so the other author's prompts stay held (sb-4).

    **A result ends the turn in progress whatever its origin.** A prompt handed
    during a turn the CLI injected by itself (a task-notification) is settled
    by rule D like any other: it joined that turn, or it runs next. Measured on
    CLI 2.1.300 (2026-11-30, ``scripts/verify_mid_turn_query.py --mode
    injected``, cmd-20261130T195428Z-fe2a4b99b24a, quoted in
    ``planning/2026-11-29-a-session-never-fails-silently.md``, A4): a prompt handed after
    a task-notification turn's ``init`` and before its tool call joined that
    turn, and the one result that came back carried the injected ``origin``.
    Kept by origin, that prompt would be owed a result forever. Not measured: a
    hand-over between the notification and that turn's ``init``.

    Only ``author`` may hand over while ``owed``, since anything handed then
    goes with ``author``'s; anything else, and anything behind something held,
    waits, and goes one at a time as the results come in. A prompt whose
    hand-over raised never reached the CLI and is taken back out (``uncount``).

    Where it can be wrong, and the way it errs is chosen: one result too few
    owed, never one too many, since one too many is a prompt held for a result
    the CLI will not send.

    - The stream is read behind the CLI. A prompt handed after a turn started,
      but before anything of it was read, is counted into that turn although
      it may have been handed in its last reply and run next. And one handed
      after a turn's result was sent, but before it was read, joins nothing and
      runs as a turn nothing counted. What the counted result releases can then
      share that turn with the other author.
    - A turn the operator interrupted (``_aborted``): whether the CLI still
      runs a prompt queued behind the interrupt is not measured, so its result
      ends what is owed.
    """

    author: Author | None = None
    held: deque[_Held] = field(default_factory=deque)
    under_way: bool = False
    _next: list[object] = field(default_factory=list)
    _this: list[object] = field(default_factory=list)
    _unjoined: list[object] = field(default_factory=list)

    @property
    def owed(self) -> int:
        """1 while a result of ours is still to come, else 0."""
        return 1 if (self._next or self._this or self._unjoined) else 0

    def admit(self, author: Author, token: object | None = None) -> bool:
        """
        Whether a prompt of ``author`` goes now; counted as gone when it does,
        under ``token``, which ``uncount`` takes it back out by.
        """
        if self.held or (self.owed and self.author is not author):
            return False
        self._count(author, object() if token is None else token)
        return True

    def hold(self, held: _Held) -> None:
        self.held.append(held)

    def observe(self, message: object) -> _Held | None:
        """
        Read one message off the stream: the prompt it lets go, if any, counted
        as gone. The caller hands it over.
        """
        if isinstance(message, ResultMessage):
            # The turn in progress is over, and with it everything in it. A
            # result read with nothing of its turn read first ends the turn
            # ``_next`` waited for. What is unjoined runs next, as a turn of its
            # own (rule D), unless the turn was cut short.
            self.under_way = False
            self._next = [] if _aborted(message) else self._unjoined
            self._this, self._unjoined = [], []
            return self._let_go()
        if _a_root_tool_result(message):
            self._this.extend(self._unjoined)
            self._unjoined = []
        if _of_a_root_turn(message) and not self.under_way:
            self.under_way = True
            self._this.extend(self._next)
            self._next = []
        return None

    def uncount(self, token: object, *, release: bool = True) -> _Held | None:
        """
        The prompt counted under ``token`` never reached the CLI: its hand-over
        raised, or there was no client. Take it out of what is owed and, with
        ``release``, let go what was held behind it if nothing is owed now. The
        caller hands that over.
        """
        # By identity: a ``_Held`` compares by its fields.
        for place in (self._next, self._this, self._unjoined):
            place[:] = [each for each in place if each is not token]
        if not release:
            if not self.owed:
                self.author = None
            return None
        return self._let_go()

    def _let_go(self) -> _Held | None:
        if self.owed:
            return None
        self.author = None
        if not self.held:
            return None
        going = self.held.popleft()
        self._count(going.author, going)
        return going

    def _count(self, author: Author, token: object) -> None:
        """
        A prompt of ``author`` goes: into the turn under way, where rule D
        settles it, or into the next one. An operator's prompt is told which
        (``_Prompt.alone``), since its receipt follows the same rule.
        """
        self.author = author
        (self._unjoined if self.under_way else self._next).append(token)
        if isinstance(token, _Held) and token.prompt is not None:
            token.prompt.alone = not self.under_way


def _usage_from(usage: Mapping[str, Any]) -> UsageRollup:
    def count(key: str) -> int:
        value = usage.get(key)
        return value if isinstance(value, int) else 0

    return UsageRollup(
        input_tokens=count("input_tokens"),
        output_tokens=count("output_tokens"),
        cache_creation_input_tokens=count("cache_creation_input_tokens"),
        cache_read_input_tokens=count("cache_read_input_tokens"),
    )


@dataclass(frozen=True, slots=True)
class StoppedAgent:
    """
    One sub-agent a stop reached, and the files its calls had declared writing.

    ``wrote`` is what the gate allowed a ``WRITING_TOOLS`` call to name, in first-
    written order and as spelled (``model.written_path``). **It is not a list of what
    changed on disk:** ``Bash`` names no path and can write anything, an allowed
    call may have failed, and an agent that ran a command has written nothing this
    can show. ``via`` says why the agent is in the report: ``"selected"`` for one the
    selector named, ``"spawned by a stopped agent"`` for one it was found under.
    """

    address: str
    agent_id: str
    via: str
    wrote: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StopReport:
    """
    What ``AgentSession.stop_subagents`` did: who is now stopped, and what each
    selector part it refused was refused for. Both may be empty at once, which
    is a selector that matched nothing and says so in ``refused``.

    ``already`` is each agent the selector named that an earlier stop had
    stopped, with what its calls were allowed to write: refused as a duplicate,
    and listed so the caller can give back a claim of its that landed after the
    earlier stop swept (``bus.stop_agent``), with the true account of it.
    """

    stopped: tuple[StoppedAgent, ...]
    refused: tuple[str, ...]
    already: tuple[StoppedAgent, ...] = ()


class AgentSession:
    """
    One connected session: one CLI subprocess, one root node in the tree.

    The session ID is settled here rather than learned from the first message, so the
    NodeId -- and therefore every widget key under it (I6) -- is stable from the
    moment the row appears. A fresh session mints one; a resumed session is already
    named by the id it is continuing.

    That it is settled *at construction* is a requirement and not a convenience.
    ``SessionPool.submit`` keys ``sessions`` and ``_running`` on ``node_id`` and calls
    ``announce`` before ``run`` is ever scheduled, and ``app._seed_brief`` derives the
    brief directory from ``session_id`` before that. An id learned later would leave
    all three pointing at an id nothing else uses: ``send``, ``interrupt`` and
    ``close`` are lookups that would silently miss, the pool slot would never be
    freed, and the store would hold a second root row stuck in SPAWNING. So the CLI's
    reported id is *checked* against this one at the handshake, never swapped in.

    **Resume restores the conversation and nothing else.** There is no ``AgentRecord``
    on the other side of the CLI, so ``task``, ``model`` and ``template`` here are
    whatever this launch supplied and are not what the original session ran with. No
    surface may present them as recovered.

    The brief is the one exception, and it is an exception only because the id does
    not move. ``brief.session_dir`` is a function of cwd and session id, so a resumed
    session lands on the same directory the original wrote its premises into and can
    read them. That is a property of checking the id rather than adopting one -- a
    session rehomed onto a new id would derive an empty directory and silently lose
    the premises.
    """

    def __init__(
        self,
        bridge: Bridge,
        task: str,
        *,
        model: str | None = None,
        cwd: str | None = None,
        session_base: str | None = None,
        containment: str | None = None,
        brief: str | None = None,
        interactive: bool = True,
        template: WorkTemplate | None = None,
        subagent_cap: int = DEFAULT_SUBAGENT_CAP,
        policy: Policy = Policy.STRICT,
        resume: str | None = None,
        stops: sessionfile.StopTable | None = None,
        connectors: Sequence[McpConnector] = (),
        restored_addresses: Mapping[str, str | None] | None = None,
        message: str | Restart | None = None,
        task_is_label: bool = False,
        last_ran: LastRan | None = None,
        tools_recorded: ToolsRecorded = None,
        effort: Effort | None = None,
        grants: Sequence[Grant] = (),
        link_log: LinkLog | None | _NotWired = NOT_WIRED,
        transcript: Transcript | None = None,
    ) -> None:
        self.bridge = bridge
        self.task = task
        # The window's link log, which ``send_to_peer`` asks where a message is
        # kept (``bus.link_log_of``): the channel writer, or None where the window
        # records no link. The launcher passes the window's (``app._launch``);
        # ``NOT_WIRED`` is for a session built without one, which a test does,
        # and its reply then says nothing of where a message is kept.
        self.link_log = link_log
        # What a resumed session's own file says its previous run was gated and
        # contained by, or None when nothing says (``mode_change_notice``). Read by
        # ``run`` against the live values at the moment it connects.
        self.last_ran = last_ran
        # What a resumed session's own file says of the tools its last run was
        # served (``recorded_tools``), read by ``run`` against the tools this run
        # is served (``tools_change_notice``). None for a fresh launch.
        self.tools_recorded = tools_recorded
        # A gate the operator moves while the session runs is told to it
        # (``_tell_policy``): the rung its prompt or its last notice described,
        # once ``run`` has built the prompt, and the loop the tell is scheduled on
        # from the UI thread (``set_policy``). ``_tell_asked`` coalesces moves that
        # land before the tell runs into one notice of where the gate ends up.
        self._policy_told: Policy | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._tell_asked = False
        # Every prompt into the session -- the operator's, and pptmstr's notices
        # and wakes -- leaves through here (``Outbox``).
        self._outbox = Outbox()
        # The operator's prompts handed over and not yet covered by a result
        # (``_answered``): what a result marks answered, and what the run's end
        # gives back (``_give_back_unanswered``).
        self._unanswered: list[_Prompt] = []
        # The prompts the last counted result covered when it was an error: not
        # answered, and given back if the run ends before another counted result
        # says the session carried on past the failure.
        self._failed: list[_Prompt] = []
        # Operator prompts that joined a turn which then ended without the
        # model saying anything after their tool result, or which was cut
        # short: nothing later is about them, and the run's end gives them back.
        self._uncovered: list[_Prompt] = []
        # The lines of pptmstr's notices handed during the turn under way, while
        # nothing yet shows whether they joined it (rule D, ``Outbox``).
        self._mid_turn_notices: list[int] = []
        # The lines of prompts and notices that run as the next turn of their
        # own (rule D): the transcript opens that turn at its first message,
        # its ``init``, and not where they were written.
        self._runs_next: list[int] = []
        # A message the sub-agent drain read and did not take as its own
        # (``_await_subagents``), for ``run``'s loop to take next (``_read``).
        self._carried: deque[object] = deque()
        # ``task`` is the CLI's label for a conversation whose original task
        # nothing recorded (``LaunchSpec.task_is_label``). ``announce`` says so,
        # which is how the record keeps a title without it passing for a prompt.
        self.task_is_label = task_is_label
        # What ``run`` sends first when it is not the task: a resume's message
        # (``LaunchSpec.message``), or, for a ``Restart``, only the restart's
        # notice. ``announce`` never reads it, so the record's title stays the
        # task.
        self.message = message
        # Called once, when the opening text has been handed to a connected
        # client (``run`` passes it as the opening's ``on_handed``): at once,
        # or, for an opening the outbox holds behind a resume notice's turn, when
        # that turn ends; never for an opening still held when the run ends. The
        # first moment this run is known to have been given its text. Set by
        # whoever constructs the session, before it is started.
        self.on_started: Callable[[], None] | None = None
        # Whether ``announce`` has put this session in the tree. A pool holds a
        # session unannounced behind a run still ending under its id
        # (``SessionPool.submit``), so after the pool has taken it this says
        # which of the two it did.
        self.announced = False
        # Called by ``announce`` right behind the announce, on the same queue:
        # what a held session's launcher has to say once it is in the tree.
        self.on_announced: Callable[[], None] | None = None
        # Called by the pool instead, when it drops this session held and
        # unannounced (``SessionPool._retire``): ``on_announced`` never runs, and
        # what the launcher queued for it is said not to have happened.
        self.on_discarded: Callable[[], None] | None = None
        # What starts a session this one asked for and the operator approved
        # (``bus.request_session``), or None where nothing will: set by the
        # shell that built this session (``app._launch``), which alone holds a
        # pool to start one in. Awaited on this session's own loop, and answers
        # once the pool has the new session or has refused it.
        self.launch_requested: Callable[[Request], Awaitable[Outcome]] | None = None
        # The worktree that launch makes, planned once by the same shell before
        # the request is recorded, so ``request.json`` names the plan the launch
        # is handed: given the request's id, this session's directory and the
        # branch, base and checkout as released, the plan or why there is none (``bus.Team``,
        # ``app._plan_requested``). Set and left None beside ``launch_requested``.
        self.plan_requested: (
            Callable[
                [str, str | None, str | None, str | None, str | None],
                Planned | PlannedInPlace | str,
            ]
            | None
        ) = None
        # Why this session may not request one at all, or None. Set by the same
        # shell, in place of ``launch_requested``, on a session a request started
        # (``LaunchSpec.from_request``): the gate refuses the call with it before
        # it parks (``_no_launch_reason``), and the handler says it too.
        self.request_refusal: str | None = None
        # What resolves a ``request_session`` call as it parks -- the worktree it
        # would make, or why none can be -- given the park's id, this session's
        # directory, the call's arguments and the node that made it (a
        # sub-agent's request is refused at release, so it is held here); None
        # where no shell measures it, and then the row shows none. Set beside
        # ``launch_requested`` by the same shell, which keeps what it read for
        # the launch to plan from (``app._measure_request``).
        self.measure_request: (
            Callable[[str, str | None, Mapping[str, Any], NodeId], Awaitable[RequestResolution]]
            | None
        ) = None
        # The team shape, or None for a lone agent. Held rather than unpacked at
        # construction because resolve_role needs the role names for a role that has
        # not spawned yet -- "part of this team, not started" and "no such role" are
        # different answers, and only one of them means the sender got it wrong.
        self.template = template or SOLO
        self.brief = brief
        # The session being continued, or None for a fresh one. Held past
        # construction because ``run`` has to know which handshake it is expecting.
        self.resume = resume
        # A resumed session runs under the id it is resuming. Nothing is minted for
        # it, because a minted id would be a second candidate and the whole point of
        # this path is that the CLI is never handed two ids to choose between:
        # ``_options`` sets ``resume`` and omits ``session_id`` entirely.
        self.session_id = resume or ids.session()
        self.node_id: NodeId = (self.session_id, None)
        # Whether the CLI has named an id and it matched. Only a resumed session acts
        # on this; a fresh one supplied its own id and is not re-litigating it here.
        self._identity_confirmed = False
        # Whether an ``init`` frame has been read for the briefing floor. The CLI
        # sends one before every turn, all from the same process, so the first
        # answers the question for the session (``_note_briefing_floor``).
        self._briefing_floor_read = False
        # The root's last failure this run has not recovered from, as the
        # AgentFinished that reported it. Set and cleared per message by
        # ``_emit_taken``, whichever read loop the message came through, and
        # re-asserted at the run's end (``run``).
        self._failure: AgentFinished | None = None
        # Whether this session's transcript has been marked as ours, and the
        # background task doing it. The task handle is what stops a second one being
        # started and what lets `run` settle it before ending.
        self._tagged = False
        self._tag_task: asyncio.Task[None] | None = None
        # A new one, or, for a ``Restart``, the one the session it replaces
        # wrote: the card is the same conversation, and a mode change must not
        # blank what the operator was reading (``app._carried_transcript``).
        # Not written to here: ``run`` marks where this run begins, once the
        # pool has let it start behind the run it replaces, so nothing that run
        # writes as it ends lands on this run's side of the line.
        self.transcript = Transcript() if transcript is None else transcript
        # The catalog's default and not a literal of its own, so a launch that names no
        # model gets the same one here as from the launcher and the command line.
        self.model = model or DEFAULT_MODEL
        # The session's reasoning effort (``LaunchSpec.effort``), or None for the
        # model's own default: ``_options`` hands it to the SDK as given, and None
        # puts no ``--effort`` on argv.
        self.effort = effort
        self.cwd = cwd
        self.session_base = session_base
        # §8's containment configuration as the JSON string ``settings`` takes -- what
        # ``gate.sandbox.containment_settings`` returns -- or None for a launch that is not
        # contained. Carried as text rather than as anything structured because three of
        # §8's keys have no slot in the SDK's ``SandboxSettings``; the comment in
        # ``_options`` says why the typed field must stay unset. Read through the
        # ``containment`` property, which has no setter.
        self._containment = containment
        # The grants the operator armed for this session at launch, empty for none.
        # Read through the ``grants`` property, which has no setter, for
        # ``containment``'s reason: the server is built with them once.
        self._grants = tuple(grants)
        # The claude.ai connectors the operator admitted, from `Settings`. Held as the
        # persisted records rather than as the CLI's dicts because `_options` is the
        # only place the wire shape is needed and building it early would put a
        # transport detail on every construction site.
        self.connectors = tuple(connectors)
        # Whether an operator is attached to answer. False means headless, where a
        # tool needing approval is denied rather than left to hit the timeout.
        self.interactive = interactive
        # How much this session's root node is gated by. `STRICT` is today's gate
        # exactly, so a launch that does not name a policy is unchanged. Reached by
        # `_policy_for` for the root and by `set_policy`/`revoke_policy` for the
        # operator; never by anything automatic (2026-09-21 -- see the comment at the
        # call site in `_gate_tool_use` for why the automatic version was removed).
        #
        # Per session and not in `Settings`: 2026-08-11 rejected a global toggle
        # because "the operator sets it for the session they are watching and forgets
        # it is set for the four they are not".
        #
        # **A deliberate exception to the intent-only rule** (2026-08-11 §5). The
        # store is never mutated optimistically from the UI -- the only writer of
        # approval state is the `ApprovalResolved` intent emitted after the agent is
        # actually released -- and that invariant is load-bearing against hang bugs
        # that have shipped here before. This is allowed past it because it is not
        # approval state: no parked call is settled by it, nothing in the store
        # depends on it, and the gate reads it before any future exists to strand.
        # Routing it through the Bridge as a `Decision` would buy ordering that
        # nothing here needs.
        #
        # It is written by the UI thread, via `set_policy`, and read by the asyncio
        # thread, in `_policy_for` -- and that is now the whole of the concurrency
        # story rather than one leg of it. There used to be a second writer, the
        # gate's own automatic revoke running on the asyncio thread, and the
        # argument for safety turned on that writer moving one way only. With it
        # gone there is exactly one writer and one reader, the write is a single
        # reference assignment with nothing else to keep in step, and a torn
        # schedule can only ever leave a read one frame stale -- never
        # inconsistent, because there is no second field for the policy to agree
        # with.
        self._policy = policy
        # Whether ``run`` has fixed the rung its process is started under, and
        # the process it started has not ended; while it is True ``set_policy``
        # refuses any move up the ladder (``WidenedWhileRunning``). Written by
        # the asyncio thread in ``run`` and read by the UI thread, so the mark
        # and ``set_policy``'s check-then-assign are each made under
        # ``_rung_fixing``: without it a widening could pass the check, ``run``
        # could then read the old rung for the prompt, and the assignment would
        # land on a process told the old one.
        self._rung_fixed = False
        self._rung_fixing = threading.Lock()
        # agent_id -> the tool_use_id of the Agent call that started it, taken from
        # the ledger below when it starts. Used only to route progress descriptions
        # and output (§2.5.1); approvals never depend on it, because a hook inside a
        # sub-agent reports agent_id directly.
        self._spawn_tool_use: dict[str, str] = {}
        # subagent_type -> the tool_use_ids of Agent calls this session has admitted
        # in that role and not yet matched to a SubagentStart, oldest first.
        #
        # A ledger rather than one slot because the join has to hold whether or not
        # the CLI interleaves the two hooks. The SDK says parallel sub-agents' tool
        # lifecycle hooks share one control channel (claude_agent_sdk/types.py), and
        # the briefing asks the lead to start independent work together, so two
        # PreToolUse hooks may both be answered before either SubagentStart fires. A
        # single slot then binds the second call's id to the first sub-agent and
        # nothing at all to the second, and the unbound one's words fall back to the
        # root's transcript.
        #
        # Keyed on the role because it is the only field both events carry:
        # PreToolUse has the Agent call's `subagent_type` and SubagentStart has
        # `agent_type`. Two agents started in one role are matched FIFO and so may
        # end up swapped relative to their descriptions -- nothing distinguishes
        # twins, since the tool_use_id passed to the SubagentStart callback is an
        # unrelated UUID. A swap costs a label; a miss costs a whole transcript.
        self._pending_spawns: dict[str, list[str]] = {}
        # The most sub-agents allowed to be running or admitted at once.
        self.subagent_cap = subagent_cap
        # Two sets, because "how many are running now" and "have I met this id
        # before" are different questions and the answers legitimately diverge.
        #
        # _live_subagents answers the first: added on SubagentStart, discarded on
        # SubagentStop and on the grace-period expiry, so it is the count the loop
        # waits on. _seen_subagents cannot answer it -- it never shrinks.
        self._live_subagents: set[str] = set()
        # _seen_subagents answers the second, and it is the only thing the resume
        # signal may read: a woken sub-agent starts again under its original id
        # after it has already stopped, so a set that a stop empties would call
        # that wake a spawn.
        self._seen_subagents: set[str] = set()
        # agent_id -> why this session gave up on it, for the sub-agents it settled
        # itself and has heard no stop or start from since. Given up on is not
        # known dead: FAILED is an end an ordinary status update contradicts, so
        # one that speaks again is running again in the store while this session
        # no longer counts it. The end of the run is the one moment that is
        # settled either way, and it reads this to say so.
        self._given_up: dict[str, str] = {}
        # agent_id -> the reason the lead stopped it (``stop_subagents``). A stopped
        # agent's every tool call is refused at the head of ``_gate_tool_use``, ahead
        # of ``classify``, so no rung -- and no wake, which restarts an agent under
        # the id it had -- can widen what it may do. Nothing removes an entry, and
        # a session built to resume this one starts with every entry this one
        # recorded (``sessionfile.read_stops``): the CLI wakes a resumed session's
        # sub-agent under its original id when anything sends it a message.
        #
        # Holds only the agents a stop *selected*. Whether an agent is stopped is
        # ``_is_stopped``, which also walks ``_spawned_by``, so an agent a stopped
        # agent started is stopped without a second entry that could disagree.
        #
        # Written by ``stop_subagents`` and read by the gate, both on the asyncio
        # thread, so no lock: ``stop_subagents`` awaits nothing.
        self._stopped: dict[str, str] = {}
        # child agent_id -> the sub-agent that started it, for the nested starts the
        # session could attribute (``_take_nested_parent``). Unattributed starts have
        # no entry and are children of nobody here, so a stop does not reach them by
        # descent; ``subagent_cap`` and the lead's own list are what bound those.
        # Recorded beside the stops and restored with them, so a stop after a
        # restart reaches a child started before it.
        self._spawned_by: dict[str, str] = {}
        # The sub-agents this run started from an Agent call its gate admitted: a
        # start the root's ledger joined to its call (``_take_spawn_tool_use``), or
        # one attributed to a sub-agent's admitted call (``_take_nested_parent``).
        # While the stop journal is unread (``_stops_unread``) these are the only
        # agents known not to be an earlier run's, so every other one is refused.
        self._started_here: set[str] = set()
        # subagent_type -> the sub-agents whose own Agent call the gate has allowed in
        # that role and no SubagentStart has claimed, oldest first. The root's
        # ``_pending_spawns`` has no room for these, for the reason
        # ``_gate_tool_use`` gives the ``spawn`` flag, and the start hook carries no
        # parent, so this is the only evidence of who a nested agent belongs to.
        self._nested_spawns: dict[str, list[_NestedSpawn]] = {}
        # subagent_type -> how many of the root's admitted Agent calls in that role
        # a SubagentStart has claimed this turn (``_take_spawn_tool_use``): the
        # count ``_NestedSpawn.ambiguous_until`` is measured on.
        self._root_starts: dict[str, int] = {}
        # The CLI stops this session has asked for and not heard back from
        # (``_end_in_cli``), held so they are not collected mid-flight.
        self._cli_stops: set[asyncio.Task[None]] = set()
        # agent_id -> the paths its allowed write-tool calls named, first-written
        # order, one entry per path (a dict as an ordered set). Kept past the agent's
        # stop so a report can be made after it.
        self._writes: dict[str, dict[str, None]] = {}
        # agent_id -> when that sub-agent last gave a sign of life, and how many of
        # its tool calls are still outstanding. Both are per agent because liveness
        # is: one sub-agent thinking says nothing about whether its sibling has died,
        # and a single global timer settles the sibling for it.
        #
        # The in-flight record is not an optimisation of the timestamp. A tool call is
        # the one thing a sub-agent does that produces no signal *while* it happens --
        # PreToolUse fires on entry and the next signal is whatever the agent does
        # afterwards -- so a long Bash, or a call parked in the approval gate waiting
        # on a human, looks exactly like death to a clock alone.
        #
        # Keyed by tool_use_id rather than counted, because the two ends of the bracket
        # are now separate hook invocations. A count cannot be closed idempotently: a
        # second closing signal for a call already settled -- a PostToolUse arriving for
        # a call the deny path closed, say -- would decrement some *other* outstanding
        # call's veto and drop it while its tool was still running. Removing an id that
        # is no longer there does nothing.
        #
        # The value is None while the call is at the gate, which vetoes for as long as
        # it is parked, and when the gate let it through after that, which is what
        # SUBAGENT_CALL_VETO_S is measured against.
        self._subagent_seen_at: dict[str, float] = {}
        self._subagent_in_flight: dict[str, dict[str, float | None]] = {}
        # agent_id -> the Transcript handed to the store on AgentSpawned. Kept past
        # SubagentStop so a resumed sub-agent keeps appending to the buffer the UI
        # is already reading (I7), rather than to a replacement the record does not
        # hold.
        self._subagent_transcripts: dict[str, Transcript] = {}
        # node -> the effort level its calls last reported (``_note_effort``), so a
        # level is emitted when it changes and not on every call.
        self._effort_seen: dict[NodeId, str] = {}
        # The tool_use_ids the gate did not allow -- denied, or refused by the
        # operator -- so their error results are never counted as a connector
        # failing (``_connector_outcomes``): "no" from a person is not an outage.
        self._gate_refused: set[str] = set()
        # The reads started outside the poll's own loop (``_read_connectors_soon``),
        # held so they are not collected mid-flight and are cancelled with the poll.
        self._connector_reads: set[asyncio.Task[None]] = set()
        # address -> agent_id, so the bus can route on a name the model can plausibly
        # write ("qa", "builder-2") instead of an opaque id it has no way to learn.
        # Driver-side rather than a store lookup because the answer is needed on the
        # asyncio thread, where the store cannot be read.
        #
        # Keyed by instance, not by type: a role is a job description and several
        # agents may hold it at once. One address names one agent for the session's
        # life, so a concern cannot retarget mid-run.
        self._roles: dict[str, str] = {}
        # address -> the agent id that answered to it in an earlier run of this
        # session, or None where only the address is known: what the session's
        # board log names (``boardlog.Board.addresses``) and, for a relaunch in
        # the same process, what the run before this one had allocated. Beside
        # ``_roles`` and not in it: nothing here is running, so ``resolve_role``
        # routes to none of it. An entry stays when its agent starts again and
        # ``_roles`` gains the same pair.
        self._restored: dict[str, str | None] = {
            address.strip().lower(): agent_id
            for address, agent_id in (restored_addresses or {}).items()
        }
        # What an earlier run of this session recorded of its stops
        # (``sessionfile.read_stops``), taken before any hook can be called and
        # only for a resume -- a new session has no journal. Handed in and never
        # read here: this runs on the asyncio loop, where no log is read, so the
        # launcher reads the journal on a worker (``app._start_launch``).
        #
        # ``_stops_unread`` is why the journal could not be read to its end, or
        # None. While it is set, every sub-agent this run did not start itself
        # (``_started_here``) is treated as stopped (``_stop_of``): which earlier
        # agents were stopped cannot be told, and neither can which agents are
        # earlier ones, since one that never touched the board has no address
        # and its id may be in the part of the journal that was lost. A resume
        # built with no table is that case and not an empty journal: an empty
        # table would give a stopped agent its tools back. Bounded by the
        # journal's size, which is one record per stop and per attributed nested
        # start.
        self._stops_unread: str | None = None
        # Why the stop journal on disk may be missing a stop -- it was read short
        # for this resume, or an append of this run's failed -- until this run
        # has said so in it (``_record_stop_fact``). An append after a lost tail
        # or a lost directory takes the lost records' places, and the journal
        # then reads whole to the next resume with the lost stops gone from it.
        self._journal_short: str | None = None
        if resume is not None:
            table = (
                stops
                if stops is not None
                else sessionfile.StopTable({}, {}, "no stop journal was read for this resume")
            )
            self._stopped.update(table.stopped)
            self._spawned_by.update(table.spawned_by)
            self._stops_unread = table.damage
            self._journal_short = None if stops is None else stops.damage
            if table.damage is not None:
                LOG.error(
                    "agent",
                    f"session {resume}: its stop journal could not be read whole "
                    f"({table.damage}), so which of its earlier sub-agents were stopped is "
                    f"unknown. For this run, every sub-agent it did not start from an Agent "
                    f"call it admitted is refused every tool call, and a SendMessage to "
                    f"anything but the lead or such an agent is refused.",
                )
        # The agent ids this session knew before it was built: an earlier run's
        # addresses and stop journal. One of them starting is the CLI waking it,
        # not a spawn of this run (``_subagent_start``).
        self._earlier_ids: frozenset[str] = frozenset(
            {agent_id for agent_id in self._restored.values() if agent_id is not None}
            | set(self._stopped)
            | set(self._spawned_by)
            | set(self._spawned_by.values())
        )
        self._client: ClaudeSDKClient | None = None
        # Whether the cancellation this session is about to receive was asked for.
        # Set by SessionPool.close and SessionPool.shutdown before they cancel; read
        # by run()'s cancellation arm, which needs exactly this one bit.
        #
        # It exists because cancellation cannot answer the question by itself:
        # Bridge.stop's loop thread cancels every remaining task at shutdown whether
        # or not the pool was asked first, and the SDK's anyio task groups make a
        # transport teardown surfacing as a CancelledError plausible too. Whether a
        # teardown was intended is knowledge only the caller has, so the caller
        # states it rather than run() inferring it from the exception.
        self.teardown_requested = False
        # Whether that teardown makes way for a successor under this id
        # (``SessionPool.submit``) rather than closing the session. Set beside
        # ``teardown_requested`` and carried on the run's end
        # (``AgentFinished.handed_over``), so a linked lead is not told that a
        # session which is restarting was closed.
        self.handed_over = False
        # Whether this run has left its body and is closing the client, whose
        # exit cancels every hook still parked (the SDK's ``Query.close()``
        # cancels its child tasks). Set by ``_run_marked`` ahead of the client's
        # exit; read by ``_park`` to tell a cancel from the run ending apart
        # from the CLI's per-hook timeout.
        self._run_ending = False
        self.transcript_path: str | None = None

    # -- what the process is started with ---------------------------------------

    @property
    def containment(self) -> str | None:
        """
        The settings string this session's CLI process is started with, or None.

        A property with no setter, so the value ``_options`` puts on argv and the
        value ``_unpaired`` judges are one value for the session's whole life.
        ``--settings`` is fixed when the process starts; a field that could be
        assigned afterwards would let the guard be answered by a string the
        process never received, and ``set_policy`` would then admit the top rung
        onto a CLI with no sandbox on it.

        A property rather than a record of what ``_options`` sent, because the
        guard is asked before there is anything sent: ``run`` calls
        ``_uncontained_autonomy`` ahead of ``_options``, and ``set_policy`` is
        callable on a session that has not started. Fixing the input at
        construction answers both without a third "not started yet" state. It is
        also the shape the neighbouring field already has -- ``policy`` is a
        property over ``_policy`` -- with the difference that this one has no
        writer at all.

        What this does not stop is an assignment to ``_containment`` itself,
        which the guard would then believe. Nothing at runtime refuses one. The
        one write is in ``__init__``, and
        ``test_nothing_in_the_application_assigns_the_field_behind_containment``
        fails on a second.
        """
        return self._containment

    @property
    def contained(self) -> bool:
        """
        Whether this session's CLI process is started with containment: the
        settings string enables a sandbox (``gate.sandbox.is_contained``).

        The one reading of ``containment`` everything in this process takes:
        ``_unpaired`` refuses a rung by it, ``bus.build_server`` offers the
        command tools by it, and the briefings name those tools by it.
        ``_unpaired`` says what a string that passes does not establish -- a
        sandbox that works is not shown by this. It is a fact about the process
        and not about the rung, so it does not change when ``set_policy`` narrows
        the session.
        """
        return is_contained(self.containment)

    @property
    def grants(self) -> tuple[Grant, ...]:
        """
        The grants armed for this session when it was started or resumed, and
        empty when none were.

        One value read by every place that says whether ``run_granted`` exists:
        ``bus.build_server`` registers it, ``_stamp`` stamps it, and the briefing
        and each role's tool list name it, all from this. They have to agree, or
        a tool is offered that its gate leaves unstamped and its handler raises
        on. Each of them also requires ``contained``, so an uncontained session
        handed grants still has no such tool. They are the grants app.py armed
        in the store (``intents.GrantsArmed``); the store, not this, decides
        whether a granted run starts.
        """
        return self._grants

    # -- the gate's policy -----------------------------------------------------

    @property
    def policy(self) -> Policy:
        """
        The policy this session's root node is currently gated by.

        A property rather than a plain attribute so every reader goes through one
        name, even though the underlying field is now written from two directions.
        Read the live value, not a copy taken earlier: it changes only when the
        operator changes it, but it does change, and a display or a decision built
        on a stale read would be wrong in a way nothing here would catch.
        """
        return self._policy

    def set_policy(self, policy: Policy) -> None:
        """
        Set this session's root policy directly: in either direction before
        ``run`` has fixed the rung its process starts under, and only down once it
        has.

        Raises ``WidenedWhileRunning``, leaving the policy as it was, for a move up
        the ladder once ``run`` has fixed the rung and until its process has ended.
        The rung is on the prompts and the containment on argv by then, so a
        widening is a restart (``app._restart_as``) and never a move here.
        Narrowing stays, on a running session too: it is the half of the brake
        that has to be in force before a restart can be (R4a).

        Raises ``UncontainedAutonomy``, leaving the policy as it was, when the rung
        asked for requires containment and this session has none -- the arrangement
        ``run`` refuses to start, reached by the dial instead. See that class for
        why it is a raise and not a no-op. The check is ahead of the assignment
        because the asyncio thread reads ``_policy`` on every call: a policy set
        and then taken back would be live for whatever the gate classified in
        between. Narrowing never raises, on any session, since no rung below the
        one that needs the sandbox asks for it.

        Callers run on the UI thread, so a surface that offers a widening has to
        catch this and show it, and it catches it outside its ImGui begin/end pair:
        a raise from between the two skips the end, and the frame stays unbalanced
        for the rest of its draw even though ``app.guarded`` keeps the window
        alive. The control records what was asked for inside the pair and makes
        this call once the pair is closed. ``revoke_policy`` does not need the
        catch: ``STRICT`` cannot be refused.

        What a narrowing here does not reach is the prompts: the system prompt and
        the worker prompts read ``self.policy`` once, when ``run`` builds the
        options, so they describe the rung the session started under. The running
        session is told of the move instead, by a notice of pptmstr's
        (``_tell_policy``), once for moves that land together.

        The only writer, now that nothing narrows or widens on its own -- see the
        comment at ``self._policy``'s assignment in ``__init__`` for why the
        automatic revoke this method replaces was removed on 2026-09-21, and the
        comment at the call site in ``_gate_tool_use`` for the reasoning. The
        operator is the only thing that moves this session's policy: down, for as
        long as the session runs, and up only by a restart.

        Idempotent: setting the policy to what it already is is not an error,
        because a control the operator can act on twice must behave the same way
        on the second click as on the first.
        """
        with self._rung_fixing:
            ladder = tuple(Policy)
            if self._rung_fixed and ladder.index(policy) > ladder.index(self._policy):
                raise WidenedWhileRunning(
                    f"this session cannot be moved up to the {policy.value} policy "
                    "while it runs: its prompts and its containment were fixed when "
                    f"its process started. The session stays under {self._policy.value}; "
                    f"a move to {policy.value} is a restart."
                )
            if self._unpaired(policy):
                raise UncontainedAutonomy(
                    f"this session cannot be moved to the {policy.value} policy: it was "
                    "launched with no containment configured, and containment is fixed "
                    "when the CLI process starts. The policy releases every reviewed tool "
                    "to run unattended and the sandbox is what bounds where a released "
                    f"Bash reaches. The session stays under {self._policy.value}; a "
                    f"session under {policy.value} has to be launched as one."
                )
            self._policy = policy
        # The prompts describe the rung the session started under; a move is
        # told to the running session in its own words (``_tell_policy``).
        self._ask_to_tell()

    def revoke_policy(self) -> None:
        """
        Narrow this session's root policy to ``STRICT``.

        The one direction the operator reaches for by far the most, kept as its
        own name rather than folded into ``set_policy(Policy.STRICT)`` at every
        call site -- the launcher's own narrowing control and the tests written
        against it predate ``set_policy`` and did not need to change shape for a
        decision that only concerns the other direction. A thin wrapper, and nothing
        this method does is different from what ``set_policy`` would do with the
        same argument.
        """
        self.set_policy(Policy.STRICT)

    def _policy_for(self, agent_id: str | None) -> Policy:
        """
        The policy a call classifies under, given the node that made it.

        Whether a sub-agent inherits is the rung's own answer, read from
        ``gate.policy.inherits_to_subagents``. Both widened rungs inherit, by different
        routes: ``AUTONOMOUS`` because the sandbox is per CLI process and a sub-agent
        shares its parent's, ``PERMISSIVE`` because ``shellscan`` is re-run per
        command and its verdict does not weaken with fan-out. What still costs an
        approval under both is the spawn itself at ``PERMISSIVE`` -- ``Task``/
        ``Agent`` stay in ``REVIEW`` there -- so agent count is operator-bounded one
        at a time, under a ``subagent_cap`` no policy can widen.

        The rung decides and this function applies it, rather than the branch living
        here, so that a new rung cannot be added without answering the question --
        ``inherits_to_subagents`` is closed by ``assert_never``. It is still a branch
        and not a deletion: ``STRICT`` returns False, and the call site below is what
        keeps a future non-inheriting rung working without touching the driver.

        This is a line of code rather than a consequence of where the field lives,
        and that is the point. One ``AgentSession`` serves its sub-agents'
        ``PreToolUse`` hooks, so a policy held on the session inherits by default;
        doing nothing would leave the design decision to be read off an
        implementation detail. The SDK cannot set a per-teammate mode at spawn, but
        it does not have to -- the hook carries ``agent_id``, so the scope is ours.
        Every decision about a *call* comes through here: ``classify``'s policy
        argument and ``_no_reviewer_reason``'s branch both.

        ``_uncontained_autonomy`` and the two prompt builders read ``self.policy``
        directly and are not exceptions to that. They ask a question about the
        session rather than about a call -- whether it may start, and what its
        agents are told before any of them exists -- and there is no node to scope
        them to at the moment they run.

        What fan-out multiplies under an inheriting rung is volume, and the bound on
        volume is ``subagent_cap`` -- which no policy can widen, because the at-cap
        deny in ``_gate_tool_use`` runs ahead of ``classify``.

        **The narrowing arm is unreachable as the ladder currently stands, and is
        kept rather than deleted.** The only rung that does not inherit is
        ``STRICT``, and narrowing ``STRICT`` to ``STRICT`` is a no-op, so this
        returns ``self._policy`` for every rung that exists today. It stays a branch
        because ``inherits_to_subagents`` is the rung's property and a fourth rung
        may answer False: deleting the arm would move that decision back into the
        driver and make the next non-inheriting rung a driver change rather than an
        enum one. Anything asserting the arm's behaviour is asserting a structure,
        not an observable difference.

        ``is not None`` rather than the truthiness its neighbours use.
        ``_pre_tool_use``'s ``if not agent_id`` and ``_node_for``'s ``if agent_id``
        are bookkeeping: an empty-string agent_id would cost them an attribution.
        Here it would decide which policy a call classifies under, so the form that
        is safe when the input is unexpected is the one to take. Nothing validates
        the field -- it is whatever ``data.get`` returned -- and no probe has
        established whether the CLI can send an empty one. The choice costs nothing
        today, since both arms return the same value.
        """
        if agent_id is not None and not inherits_to_subagents(self._policy):
            return Policy.STRICT
        return self._policy

    # -- roles, for the bus ------------------------------------------------------

    def resolve_role(self, name: str) -> NodeId | None:
        """
        The node an address names, or None.

        "lead", "main" and "root" all name the root session, because that is what a
        worker naturally calls the agent that gave it the job. Everything else is an
        instance address allocated by ``_address_for``.
        """
        key = name.strip().lower()
        if key in ROOT_ADDRESSES:
            return self.node_id
        agent_id = self._roles.get(key)
        return (self.session_id, agent_id) if agent_id else None

    def role_of(self, node: NodeId) -> str | None:
        """
        The address a node answers to -- the inverse, for rendering a sender.

        The instance address, not the role's type: ``bus.py`` puts this in front of
        a model that will reply to it, so it has to be a name ``resolve_role``
        accepts and routes back to this same node.

        An agent of an earlier run that has not started in this one is
        ``builder, from an earlier run``, as the board names it
        (``addresses.role_name``), and that is deliberately not a name anything
        routes: a reply to it is answered by ``role_status``, which says why.
        None for a node this session has no name for at all, which includes a
        party the log knew by address and not by id.
        """
        if node == self.node_id:
            return "lead"
        if node[0] != self.session_id or node[1] is None:
            return None
        for address, agent_id in self._roles.items():
            if agent_id == node[1]:
                return address
        for address, held_before in self._restored.items():
            if held_before == node[1]:
                return f"{address}, {BEFORE_RESTART}"
        return None

    def known_roles(self) -> tuple[str, ...]:
        return ("lead", *sorted(self._roles))

    def _addresses_in_role(self, base: str) -> tuple[str, ...]:
        """
        Every address currently answering in one role, lowest ordinal first.

        Ordered on the parsed ordinal rather than on the string, which would put
        ``builder-10`` in front of ``builder-2`` in a list the lead reads as a count.
        """
        found = [(_split_address(a), a) for a in self._roles]
        return tuple(a for (parsed_base, _n), a in sorted(found) if parsed_base == base)

    def role_status(self, name: str) -> str:
        """
        Why an address could not be reached, in words the model can act on.

        Three mistakes, three answers, because the fix differs. A role on the team
        with nothing running is *timing* -- start one. An ordinal past the agents
        that are running is *counting* -- the role is reachable, just not that many
        times over. Anything else is *spelling*. The probe's worker retried the same
        wrong name because one message covered two of these.
        """
        key = name.strip().lower().removesuffix(f", {BEFORE_RESTART}").strip()
        if key in self._restored and key not in self._roles:
            return (
                f"{key!r} was an agent of this session before it was resumed, and "
                "nothing is running under that name now. A new agent is never given "
                "the name, so what the board says of it is about that earlier agent."
            )
        base, _ordinal = _split_address(key)
        running = self._addresses_in_role(base)
        if running:
            reachable = ", ".join(running)
            return (
                f"The {base!r} role is running {len(running)} agent(s), reachable as "
                f"{reachable} -- nothing answers to {key!r}. Address one of those, or "
                f"start another agent in the role with the Agent tool "
                f"(subagent_type={base!r})."
            )
        if self.template.role(base) is not None:
            return (
                f"{base!r} is a role on this team but has not been started yet. "
                f"Start it with the Agent tool (subagent_type={base!r}) first."
            )
        known = ", ".join(self.known_roles())
        return f"No agent known as {name!r}. Reachable now: {known}."

    def addresses(self) -> dict[str, str | None]:
        """
        Every address of this session that is spoken for, with the agent id it
        belongs to: the ones an earlier run's log names and the ones this run
        has allocated. What ``_address_for`` decides from, and what a session
        relaunched under this id is constructed with so that its table carries
        on from this one.
        """
        return {**self._restored, **self._roles}

    def _address_for(self, agent_id: str, agent_type: str) -> str:
        """
        The address a sub-agent answers to, allocated once and never moved.

        Decided by ``naming.address_for`` over ``addresses()``, which is the
        function and the table the board names the same agent from: the name
        mail is routed by and the name every board read shows are one answer.

        Idempotent per agent_id: ``SubagentStart`` fires again when a sibling wakes a
        finished sub-agent (§2.3), and an address that moved mid-run would send every
        concern already written to it to a sibling instead.

        **An address from an earlier run of this session belongs to the agent id
        that had it, and to nobody else.** A resumed session's board names its
        earlier agents by address -- a claim held by ``builder-2`` -- so an
        address in ``_restored`` is stepped over for every other id, and an
        agent that starts under the id the address belonged to is given it back.

        The CLI wakes a resumed session's sub-agent under its original agent id
        when anything sends it a message (CLI 2.1.300, read from its embedded JS
        and not run). That agent gets its old address back and its claims are
        its own again, and a stop of it is restored with the session
        (``sessionfile.read_stops``). An agent under a new id is a new agent with
        a new address, and the old one stays the earlier agent's.
        """
        return address_for(agent_id, agent_type, self.addresses(), self.template.role_names())

    # -- hooks -------------------------------------------------------------------

    def _node_for(self, agent_id: str | None) -> NodeId:
        """The node a hook belongs to: the root session, or one of its sub-agents."""
        return (self.session_id, agent_id) if agent_id else self.node_id

    def _model_for_type(self, agent_type: str) -> str:
        """
        The model a sub-agent of this type actually runs on.

        `_team` gives the SDK `role.model or "inherit"`, so a record built from the
        session's model states something false whenever a role overrode it. The join
        is `agent_type` rather than the address `_roles` allocated: `builder-2` is a
        second agent in the builder role, and a role is one model however many agents
        hold it.

        The session's own model is the honest fallback, not a guess -- "inherit" is
        what an unconfigured role is given, and an agent_type outside the template
        is one the CLI resolved from its own definitions, which this hook is not
        told the model for.
        """
        role = self.template.role(agent_type)
        return (role.model if role else None) or self.model

    def _effort_for_type(self, agent_type: str) -> Effort | None:
        """
        The reasoning effort a sub-agent of this type was asked to run at, for
        its record: its role's own (``_team`` sends it), or, for a role that
        names neither a model nor an effort, the session's, which such a role
        runs at. None where nothing asked one -- an agent type outside the
        template, which the CLI resolved from its own definitions -- and what
        the model actually ran at is not this.
        """
        role = self.template.role(agent_type)
        if role is None:
            return None
        if role.effort is not None:
            return role.effort
        return self.effort if role.model is None else None

    async def _subagent_start(
        self, hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        data = cast(SubagentStartHookInput, hook_input)
        agent_id = str(data.get("agent_id", ""))
        agent_type = str(data.get("agent_type", "") or UNTYPED_AGENT)
        if not agent_id:
            return {}

        # The same hook reports two different events. A second SubagentStart for an
        # agent_id we have already seen is a *resume*: a sibling's SendMessage woke
        # a sub-agent that had finished, and the CLI restarts it from its transcript
        # under its original id (§2.3, measured in scripts/verify_wake_path.py).
        # Emitting AgentSpawned again would rebuild the record from nothing --
        # zeroing usage, resetting started_at, and swapping the Transcript the UI is
        # reading (I7). The wake follows the sub-agent's own stop, so only the set
        # that outlives a stop can recognise it.
        resumed = agent_id in self._seen_subagents
        self._seen_subagents.add(agent_id)
        # An agent an earlier run of this session knew, starting for the first
        # time in this one: the CLI woke it under the id it had, which it does
        # for a resumed session's sub-agent that is sent a message. No Agent call
        # of this run was admitted for it, so it takes no ledger entry and is
        # given no parent here; its parent, if it had one, is restored. It is
        # new to this process's store, though, so it gets its record below.
        woken = not resumed and agent_id in self._earlier_ids
        if not resumed and not woken:
            parent = self._take_nested_parent(agent_type)
            if parent is not None:
                self._spawned_by[agent_id] = parent
                self._record_stop_fact(sessionfile.AgentSpawnedBy(time.time(), agent_id, parent))
            # Not for a second start or an earlier run's agent: a wake is not a
            # spawn and no Agent call was admitted for it, so consuming a ledger
            # entry there would overwrite a live sub-agent's join with an id
            # belonging to some other call -- and take the entry from the pending
            # spawn it really belongs to. Ahead of the stop's check below, which
            # reads ``_started_here`` while the stop journal is unread.
            admitted = self._take_spawn_tool_use(agent_type)
            if admitted:
                self._spawn_tool_use[agent_id] = admitted
            if parent is not None or admitted:
                self._started_here.add(agent_id)
        # A stopped agent is never counted live, so no run waits on it and the
        # silence clock cannot settle it FAILED over the CANCELLED a stop emitted.
        # The exception is a child that is *new*: it has no record yet, and
        # AgentSpawned below makes one for the stop to end. Either way the CLI is
        # asked to end it again: it is running, which the stop did not intend.
        stopped = self._is_stopped(agent_id)
        if stopped:
            self._end_in_cli((agent_id,))
        if not stopped or not resumed:
            self._live_subagents.add(agent_id)
            self._given_up.pop(agent_id, None)
            self._note_subagent_activity(agent_id)
        self._roles[self._address_for(agent_id, agent_type)] = agent_id

        if resumed:
            # A stopped agent woken is not running again as far as the store is
            # concerned: its gate refuses everything and it ends on its own.
            if not stopped:
                self.bridge.emit(
                    AgentResumed(node_id=(self.session_id, agent_id), at=time.monotonic())
                )
            return {}

        transcript = self._subagent_transcripts.setdefault(agent_id, Transcript())
        self.bridge.emit(
            AgentSpawned(
                node_id=(self.session_id, agent_id),
                parent=self.node_id,
                task=agent_type,
                model=self._model_for_type(agent_type),
                started_at=time.monotonic(),
                agent_type=agent_type,
                effort=self._effort_for_type(agent_type),
                topic="starting",
                transcript=transcript,
            )
        )
        if stopped:
            self._cancel_subagent(agent_id)
        return {}

    async def _subagent_stop(
        self, hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        data = cast(SubagentStopHookInput, hook_input)
        agent_id = str(data.get("agent_id", ""))
        if not agent_id:
            return {}
        node = (self.session_id, agent_id)
        # last_assistant_message is the sub-agent's answer, handed over without
        # having to reconstruct it from a stream that never arrives (§2.5.1).
        answer = str(data.get("last_assistant_message", "") or "")
        if answer:
            # Two intents from one string, because the row and the pane want
            # different things from it: the row needs a line that fits a column, and
            # the pane needs the answer the sub-agent was spawned to produce.
            #
            # This hook is the only place the answer arrives *delimited*. A
            # sub-agent's AssistantMessages do reach the stream, carrying
            # parent_tool_use_id, and _assistant routes their text into this node's
            # transcript -- so the words are usually there too, as bytes with nothing
            # marking where the answer begins. Boundaries in the transcript are what
            # 2026-08-13-detail-swaps-to-a-deliverable step 4 is for; until they
            # exist, this string is the only whole answer the store can hold.
            #
            # The message that would carry a boundary cannot arrive: ResultMessage
            # has no parent_tool_use_id field at all (claude_agent_sdk/types.py,
            # unlike AssistantMessage, UserMessage and StreamEvent), so no result is
            # ever attributable to a sub-agent's own node.
            self.bridge.emit(SubagentProgress(node, answer.splitlines()[0][:80]))
            self.bridge.emit(SubagentDelivered(node, answer))
        # CANCELLED for one the lead stopped, so the end it stopped on is not read as
        # an answer it chose to give.
        self.bridge.emit(
            AgentFinished(
                node,
                AgentState.CANCELLED if self._is_stopped(agent_id) else AgentState.DONE,
                time.monotonic(),
            )
        )
        self._live_subagents.discard(agent_id)
        self._given_up.pop(agent_id, None)
        # Liveness bookkeeping ends with the agent it describes. Left behind, a stale
        # timestamp would be read by the next wake under this id -- which resumes from
        # the same transcript and keeps the same id -- and hand the resumed agent a
        # last-seen from before it stopped.
        self._subagent_seen_at.pop(agent_id, None)
        self._subagent_in_flight.pop(agent_id, None)
        return {}

    def _note_subagent_activity(self, agent_id: str) -> None:
        """
        Record that this sub-agent is alive, now.

        Every signal the session receives that is attributable to one sub-agent lands
        here, so there is one clock per agent and one place that winds it. Today those
        are its start and both ends of each of its tool calls; a signal added later is a
        call to this rather than a second timer to keep in step.

        Only for agents still live. A stop can be followed by a late hook from the same
        id, and stamping there would put a settled agent back on the clock without
        putting it back in the live set -- an entry nothing would ever clear.
        """
        if agent_id in self._live_subagents:
            self._subagent_seen_at[agent_id] = time.monotonic()

    async def _pre_tool_use(
        self, hook_input: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        """
        The gate, and the opening half of the liveness bracket for whoever called it.

        Split from `_gate_tool_use` for one reason: the decision can block for
        APPROVAL_TIMEOUT_S waiting on an operator, and it has five ways out. Every one
        of them that is not an allow ends the call here, because the CLI is blocked on
        this hook's answer and runs the tool only if it says allow -- so a denied call
        gets no PostToolUse of any kind (measured, scripts/verify_post_tool_use.py) and
        one left open would pin that sub-agent alive. This application denies by default,
        so that is the common path rather than an edge of it.

        An allow leaves the call open for `_post_tool_use` to close, which is the point:
        the tool has not run yet when this returns.

        **An allow is not a promise that a closing hook comes.** The CLI has a
        permission layer of its own behind this one, and a call this gate allowed and
        that layer then refused fired neither PostToolUse nor PostToolUseFailure:
        measured for a root session's `Write` to four protected paths under
        `permission_mode="dontAsk"` (scripts/verify_gate_hook_write.py, one run, CLI
        2.1.292). No sub-agent call was in that run. If the same holds for one, its
        bracket is opened here on the allow and never closed, and it then vouches for
        that agent until SUBAGENT_CALL_VETO_S ages it out -- which is inferred from
        this code and the root observation, and has not been observed.
        """
        data = cast(PreToolUseHookInput, hook_input)
        self._note_effort(data)
        # agent_id is present only when the call comes from inside a sub-agent, and
        # it is the only reliable attribution when several run in parallel.
        agent_id = data.get("agent_id")
        if not agent_id:
            root_decision = await self._gate_tool_use(data, tool_use_id, context)
            self._note_refused(data, root_decision)
            return root_decision

        # The id both halves of the bracket agree on: PostToolUse and PostToolUseFailure
        # report the tool_use_id their PreToolUse carried (measured). Without one there
        # is no way to close a specific call, so an anonymous key is used instead and the
        # veto lasts only as long as the gate does -- narrower than it should be, but a
        # veto that cannot be lowered is the failure worth avoiding.
        call_id = str(data.get("tool_use_id", ""))
        key = ids.call_key(call_id)

        # Stamped on the way in and again on the way out of the gate. Neither stamp is
        # what keeps a long call alive -- the veto does that -- but a denied call gets no
        # closing hook, so the exit stamp is the only evidence that the agent was there.
        self._note_subagent_activity(agent_id)
        self._subagent_in_flight.setdefault(agent_id, {})[key] = None
        decision: HookJSONOutput | None = None
        try:
            decision = await self._gate_tool_use(data, tool_use_id, context)
            self._note_refused(data, decision)
            if _is_allow(decision):
                self._note_allowed(agent_id, data, decision)
            return decision
        finally:
            # `decision` is None when the gate raised -- the timeout cancellation, or a
            # teardown. The tool does not run then either, so those close here too. An
            # allow starts the in-flight stretch, the one SUBAGENT_CALL_VETO_S times.
            if not call_id or not _is_allow(decision):
                self._end_tool_call(agent_id, key)
            else:
                self._admit_tool_call(agent_id, key)
            self._note_subagent_activity(agent_id)

    async def _post_tool_use(
        self, hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        """
        The closing half of the bracket: one tool call this sub-agent ran has ended.

        Registered for PostToolUse and PostToolUseFailure both, because those two are
        alternatives rather than a pair -- a tool that fails fires only the second
        (measured, scripts/verify_post_tool_use.py), so a session watching PostToolUse
        alone would leave the veto raised on every failed call. Nothing here cares which
        of the two it was: a call that ended is a call that ended, and the agent that ran
        it is alive either way.

        An allow carrying `updatedInput` closes here too, measured for one shape of it:
        a single sub-agent's Bash call, allowed without parking, whose `updatedInput`
        replaces an argument the tool's schema already declares. That arrives as
        PostToolUse with `agent_id` and the `tool_use_id` its PreToolUse carried, so
        `_end_tool_call` finds the bracket to close.

        The rewrite this session actually sends is neither: `_stamp_bus_call` ADDS
        `_from` and `_edited` -- keys the bus schema does not declare (bus.py:143) --
        to an in-process MCP tool, and no probe here has watched an `mcp__` call for a
        closing hook at all. Whether that path closes is unmeasured, and a bracket left
        open holds the agent's capacity slot for SUBAGENT_CALL_VETO_S.
        """
        data = cast(PostToolUseHookInput | PostToolUseFailureHookInput, hook_input)
        self._note_effort(data)
        agent_id = data.get("agent_id")
        if not agent_id:
            return {}
        call_id = str(data.get("tool_use_id", ""))
        if call_id:
            self._end_tool_call(agent_id, call_id)
        self._note_subagent_activity(agent_id)
        return {}

    def _note_effort(self, hook_input: Mapping[str, Any]) -> None:
        """
        The effort level a call ran at, as its hook input reports it
        (``BaseHookInput.effort.level``: after any downgrade for the model), emitted
        as ``EffortApplied`` for the node that made the call when it differs from
        what that node last reported.

        **It decides nothing and cannot fail the hook.** It is read before the gate
        and nothing it reads reaches the gate's decision. An input without
        ``effort``, or with one that is not ``{"level": <text>}``, emits nothing:
        no default is recorded, and an older CLI that does not send the field leaves
        ``AgentRecord.effort_applied`` None.
        """
        effort = hook_input.get("effort")
        level = effort.get("level") if isinstance(effort, Mapping) else None
        if not isinstance(level, str) or not level:
            return
        agent_id = hook_input.get("agent_id")
        node = self._node_for(agent_id if isinstance(agent_id, str) else None)
        if self._effort_seen.get(node) == level:
            return
        self._effort_seen[node] = level
        self.bridge.emit(EffortApplied(node, level))

    def _note_refused(self, data: Mapping[str, Any], decision: HookJSONOutput | None) -> None:
        """Remember a call the gate did not let run, by its tool_use_id."""
        call = data.get("tool_use_id")
        if isinstance(call, str) and call and not _is_allow(decision):
            self._gate_refused.add(call)

    # -- connector health (planning/2026-11-20-connectors-report-their-health.md) --

    @property
    def _connector_names(self) -> frozenset[str]:
        return frozenset(c.name for c in self.connectors)

    def _connector_of(self, tool_name: str | None) -> str | None:
        """
        The admitted connector a tool belongs to, by its ``mcp__<name>__`` prefix.

        Matched against each admitted name rather than split at the first ``__``:
        admission takes any string (``settings._connectors`` reads a hand-edited
        ``admitted_connectors``), so a name may hold ``__`` itself. Where two
        admitted names both prefix the tool -- ``a`` and ``a__b`` for
        ``mcp__a__b__x`` -- the longer is taken; the tool name alone cannot tell
        them apart, and the longer is the one whose own tool it would be if both
        servers named their tools plainly.
        """
        if not tool_name or not tool_name.startswith("mcp__"):
            return None
        best: tuple[int, str] | None = None
        for name in self._connector_names:
            # The admitted name as written, or as the CLI may spell it in a tool
            # name (anything outside [A-Za-z0-9_-] as "_"): which one it uses is
            # unmeasured.
            for spelled in {name, re.sub(r"[^A-Za-z0-9_-]", "_", name)}:
                if tool_name.startswith(f"mcp__{spelled}__") and (
                    best is None or len(spelled) > best[0]
                ):
                    best = (len(spelled), name)
        return None if best is None else best[1]

    def _abandon_cause(self, in_hook: float) -> AbandonCause:
        """
        Why a park nobody asked to end was cancelled, from what this process
        knows: the run ending, or ``in_hook`` -- seconds since the gate took the
        call -- having reached the timeout the hook was registered with. A
        cancel with neither is said as a cancel, and claims no cause.
        """
        if self._run_ending:
            return AbandonCause.RUN_ENDED
        if in_hook >= APPROVAL_TIMEOUT_S - _TIMEOUT_SLACK_S:
            return AbandonCause.TIMEOUT
        return AbandonCause.CANCELLED

    @contextlib.asynccontextmanager
    async def _run_marked(self) -> AsyncIterator[None]:
        """
        ``_run_ending`` False for the run's body and True from the moment it is
        left, however it is left. Entered after the client, so it exits before
        the client's own exit cancels the hooks still parked.
        """
        self._run_ending = False
        try:
            yield
        finally:
            self._run_ending = True

    @contextlib.asynccontextmanager
    async def _connector_poll(self) -> AsyncIterator[None]:
        """
        A poll of the session's connectors on a task of its own for as long as the
        client is open, cancelled before the client closes. **A session with no
        connector starts nothing and sends no ``mcp_status``.** The message loop
        never awaits the poll: the task sleeps and reads on its own (R3).
        """
        if not self.connectors:
            yield
            return
        task = asyncio.create_task(self._poll_connectors())
        try:
            yield
        finally:
            for running in (task, *self._connector_reads):
                running.cancel()
            self._connector_reads.clear()

    async def _poll_connectors(self) -> None:
        """Read the connectors' status every ``CONNECTOR_POLL_S``, the first after one wait."""
        while True:
            await asyncio.sleep(CONNECTOR_POLL_S)
            await self._read_connectors()

    def _read_connectors_soon(self) -> None:
        """One read now, off the message loop: after a connector call ends in error."""
        if not self.connectors or self._client is None:
            return
        task = asyncio.create_task(self._read_connectors())
        self._connector_reads.add(task)
        task.add_done_callback(self._connector_reads.discard)

    async def _read_connectors(self) -> None:
        """
        One ``get_mcp_status``, as a ``ConnectorsPolled``. A read that raises or times
        out is said as a failure -- every connector unknown since now -- and never
        left unsaid, so the last ``connected`` does not stand (R3).
        """
        client = self._client
        if client is None or not self.connectors:
            return
        at = time.monotonic()
        try:
            status = await client.get_mcp_status()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.debug("connector", f"status read failed: {type(exc).__name__}: {exc}")
            failure = _one_line(f"{type(exc).__name__}: {exc}")[:_CONNECTOR_ERROR_CHARS]
            self.bridge.emit(ConnectorsPolled(self.node_id, (), at, failure=failure))
            return
        servers = cast(Mapping[str, Any], status).get("mcpServers")
        self.bridge.emit(
            ConnectorsPolled(
                self.node_id, connector_readings(self._connector_names, servers, at), at
            )
        )

    def _note_connectors_init(self, message: object) -> None:
        """The ``init`` frame's ``mcp_servers``, as the first reading: free, status only."""
        if not self.connectors:
            return
        if not (isinstance(message, SystemMessage) and message.subtype == "init"):
            return
        at = time.monotonic()
        servers = message.data.get("mcp_servers")
        self.bridge.emit(
            ConnectorsPolled(
                self.node_id, connector_readings(self._connector_names, servers, at), at
            )
        )

    def _connector_outcomes(self, message: object, translator: Translator) -> None:
        """
        A ``ConnectorCallEnded`` for each connector tool result in ``message``, and a
        read soon after one that ended in error. **A call the gate did not let run
        -- refused by the operator, or denied -- is no connector's failure**, and is
        not recorded (``_gate_refused``); its result is where its id leaves that
        set, after it has been passed over.

        **Counted at most once per call id.** One result per call is all that has
        been measured, so a repeat is not trusted to be absent: any result takes
        its id out of ``_gate_refused`` here, and the translator takes it out of
        ``Translator._tool_names`` when it handles the same message, which ``run``
        does after this. A second result for the id then names no tool, so it is
        no connector's.
        """
        if not isinstance(message, UserMessage) or isinstance(message.content, str):
            return
        failed = False
        for block in message.content:
            if not isinstance(block, ToolResultBlock):
                continue
            refused = block.tool_use_id in self._gate_refused
            # The refused call's own result -- an error reading "PreToolUse:<tool>
            # hook error: ..." for a call the hook denied, measured on the root
            # (conn-probe2) -- is checked against the set before the id leaves it,
            # for a session with connectors or without. An id whose result never
            # comes (a denied connector call, a sub-agent's: unmeasured) stays.
            self._gate_refused.discard(block.tool_use_id)
            if refused:
                continue
            if not self.connectors:
                continue
            connector = self._connector_of(translator._tool_names.get(block.tool_use_id))
            if connector is None:
                continue
            ok = not bool(block.is_error)
            error = None if ok else _result_error(block.content)
            self.bridge.emit(
                ConnectorCallEnded(
                    translator._node_of(message),
                    ConnectorCall(connector, ok, error, time.monotonic()),
                )
            )
            failed = failed or not ok
        if failed:
            self._read_connectors_soon()

    def _end_tool_call(self, agent_id: str, key: str) -> None:
        """
        Lower the veto one call raised, and only that one.

        Idempotent by construction: closing a call that is already closed removes
        nothing. The alternative -- a count -- cannot tell a duplicate close from a
        second call, and would answer one by dropping the veto of the other.
        """
        outstanding = self._subagent_in_flight.get(agent_id)
        if outstanding is None:
            return
        outstanding.pop(key, None)
        if not outstanding:
            self._subagent_in_flight.pop(agent_id, None)

    def _admit_tool_call(self, agent_id: str, key: str) -> None:
        """
        Start the timed stretch of a call the gate let through: from now it vouches
        for its agent for SUBAGENT_CALL_VETO_S. A call no longer outstanding is not
        opened again.
        """
        outstanding = self._subagent_in_flight.get(agent_id)
        if outstanding is not None and key in outstanding:
            outstanding[key] = time.monotonic()

    def _has_call_in_flight(self, agent_id: str, now: float) -> bool:
        """
        Whether a tool call is outstanding for this agent and vouches for it: one
        parked at the gate always, one the gate let through while it is young
        enough. See SUBAGENT_CALL_VETO_S for why the two differ.
        """
        outstanding = self._subagent_in_flight.get(agent_id)
        if not outstanding:
            return False
        return any(
            admitted_at is None or now - admitted_at <= SUBAGENT_CALL_VETO_S
            for admitted_at in outstanding.values()
        )

    async def _gate_tool_use(
        self, data: PreToolUseHookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        # The union is discriminated by hook_event_name, and this callback is only
        # ever registered for PreToolUse -- narrowing here rather than branching on a
        # discriminator that cannot vary.
        tool_name = str(data.get("tool_name", ""))
        tool_input = data.get("tool_input") or {}
        if tool_name == SESSION_REQUEST:
            # An argument only the operator sets is not one a requester can: it is out of
            # the call before anything reads it, so that what the operator's press adds
            # is an edit, and is stamped as one (``_stamp_bus_call``).
            tool_input = without_operator_arguments(tool_input)
        # Recorded because it is the authoritative session log; ours is a view (§9).
        self.transcript_path = data.get("transcript_path") or self.transcript_path

        agent_id = data.get("agent_id")
        node = self._node_for(agent_id)
        # The hook-visible name is "Agent" even though the tool list says "Task"
        # (§2.5.1).
        #
        # Two predicates over one call, because the cap and the ledger are asking
        # different questions. The cap asks how many sub-agents this session will
        # have, and a sub-agent's own spawn adds one exactly like the root's does --
        # measured, with the nested SubagentStart arriving under its own agent_id and
        # entering `_live_subagents` (scripts/verify_nested_spawn.py). The ledger asks
        # which pending Agent call a SubagentStart belongs to, and a nested start is
        # not attributable to the parent's entry, so nested calls stay out of it.
        is_spawn_call = tool_name in ("Agent", "Task")
        spawn = is_spawn_call and not agent_id
        tool_use_id = str(data.get("tool_use_id", ""))

        # First of everything, and so ahead of the cap and of classify: a stop is only
        # ever a narrowing, and the one place a rung cannot widen it is a check no
        # rung is consulted for. Every tool, the bus's and Agent included -- the
        # lead releases a stopped agent's claims itself, and a stopped agent that
        # could still start another would be undoing the stop.
        if isinstance(agent_id, str) and self._is_stopped(agent_id):
            return _deny(tool_name, self._stopped_reason(agent_id), source=DENIED_BY_LEAD)
        # A message is what wakes a finished sub-agent, under the id it had --
        # after a resume too -- so one to a stopped agent would run it again. Next
        # to the stop for the same reason, and so ahead of a park, whose approve
        # would be the wake.
        if tool_name == "SendMessage":
            recipient = self._stopped_recipient(tool_input)
            if recipient is not None:
                return _deny(tool_name, recipient, source=DENIED_BY_STOP)

        # Ahead of classify, because a spawn that cannot be admitted must not reach
        # the operator: parking it would ask a human to approve a call this session
        # has already decided it will not run.
        if is_spawn_call and self._outstanding_subagents() >= self.subagent_cap:
            return _deny(tool_name, self._at_cap_reason())

        # The policy never changes as a side effect of a call being classified.
        # 2026-08-11 §3 specified an automatic end to a relaxed phase -- the first
        # call the policy would not admit -- and that was reversed on 2026-09-21,
        # by the same criterion §3 itself argued from: it rejects a time box and
        # a call-count box because "both expire for reasons the operator cannot
        # see", and an automatic revoke is that same class of event. The operator
        # chose it, did not choose when it ends, and could not see it end.
        #
        # What killed it was not only the principle. A session's admit rate decays
        # across its own length -- 53.8% over the first three Bash calls, 49.3%
        # over the first ten, 38.1% across a whole session -- because real
        # sessions orient, act, and re-orient after every failure, and an
        # automatic one-way revoke captured the first arc and discarded every
        # later one. `shellscan` compounds it: it has no verdict meaning "this
        # command acts" (every refusal is a *can't vouch*, and its docstring rules
        # out ever having one, because a deny-list of hazardous flags cannot be
        # written against a parser that resolves abbreviations), so an automatic
        # boundary keyed on its refusals was never reading a signal that existed.
        #
        # The only writers now are the operator's: `revoke_policy`, and
        # `set_policy`, which narrows a running session and moves one up only
        # before its run starts -- a widening of a running session is a restart
        # (`app._restart_as`). See the docstrings there for what that costs:
        # nothing here bounds a relaxed session's length except the allowlist
        # itself and the operator noticing it is on.
        # The session's id and directory are this object's and not the payload's,
        # for the reason `_write_region` gives: `classify` uses them to tell this
        # session's own records from another's, and a bound taken from the side
        # the request came from is not a bound.
        disposition = classify(
            tool_name,
            tool_input,
            self._policy_for(agent_id),
            session_id=self.session_id,
            cwd=self._write_region(),
        )
        if disposition is Disposition.AUTO_APPROVE:
            # Behind classify, and on this branch only. The at-cap deny above sits
            # *ahead* of classify so that no policy can widen it; this one cannot be
            # placed there, because what it bounds is precisely the calls a policy
            # let through. It gets the same unwidenable property a different way: it
            # does not consult the policy at all, so every auto-approval any present
            # or future policy produces is measured against the region. Under STRICT
            # no write tool reaches this branch, so nothing on that path -- including
            # the resolution IO -- happens at all.
            #
            # A write an operator approved is deliberately not measured. They saw the
            # path; a gate that refused it anyway would be overruling the human it
            # exists to serve, which is a different decision from bounding the calls
            # no human sees.
            escape = _escapes_write_region(tool_name, tool_input, self._write_region())
            if escape is None and self._unattended(agent_id):
                escape = _writes_memory(tool_name, tool_input, self._write_region())
            if escape is not None:
                return _deny(tool_name, escape)
            self._expect_spawn(spawn, tool_use_id, tool_input)
            # Stamped even when nothing is reviewed. The stamp is authentication,
            # not policy: an auto-approved read_inbox still has to know whose inbox
            # it is, and a handler that reached its body unstamped would raise.
            return _allow_with(self._stamp_bus_call(tool_name, tool_input, node))
        if disposition is Disposition.DENY:
            # classify's DENY carries no reason, so the arms that answer it are asked
            # again for their words: an agent refused a link's log by path is told
            # which peer tools reach it, rather than to try another spelling. A write
            # to the operator's settings, a session's grants or the directory trust
            # store is told what that file decides and who writes it, in classify's
            # order. A write to a CLI-protected path is told who can make it, and an
            # unattended one into a sub-agent's memory keeps the memory refusal's words.
            region = self._write_region()
            closed = (
                channels_read(tool_name, tool_input, cwd=region)
                or channels_written(tool_name, tool_input, cwd=region)
                or settings_written(tool_name, tool_input, cwd=region)
                or grants_written(tool_name, tool_input, cwd=region)
                or trust_written(tool_name, tool_input, cwd=region)
                or (
                    _writes_memory(tool_name, tool_input, region)
                    if self._unattended(agent_id)
                    else None
                )
                or protected_path_written(tool_name, tool_input, cwd=region)
            )
            return _deny(tool_name, closed or f"{tool_name} is not permitted by policy")
        unreviewable = self._no_reviewer_reason(tool_name, agent_id)
        if unreviewable is not None:
            foreign = self._records_refusal(tool_name, tool_input, agent_id)
            return _deny(tool_name, unreviewable if foreign is None else foreign)

        return await self._park(tool_name, tool_input, tool_use_id, node, spawn=spawn)

    def _write_region(self) -> str:
        """
        The directory this session's auto-approved writes are bounded to.

        ``self.cwd`` rather than ``self.session_base``, and the two are the same
        directory for a session launched today. ``cwd`` is what the CLI is actually
        run in, so it is the working tree the sandbox's region is built on, and
        this bound holds the four CLI-process write tools to that tree.
        ``session_base`` is a reporting base -- resolved once at launch and carried
        so a write can be named in the units a declaration uses -- and measuring
        containment against it would let a book-keeping choice decide what may be
        written.

        **The gate's region and the sandbox's are different regions, and neither
        contains the other.** The gate's is everything under ``cwd`` with nothing
        taken out: ``_escapes_write_region`` asks whether the resolved target lies
        inside it and asks nothing else.

        The sandbox's is wider in one place. When ``cwd`` is a linked worktree a
        contained ``Bash`` also writes the main repository's git directory --
        refs, ``HEAD``, the index, objects, another worktree's admin directory
        (``planning/2026-10-07-a-session-can-run-in-its-own-worktree.md`` D2,
        measured on CLI 2.1.292). The gate does not follow it there: a write tool
        naming a path in that git directory is outside ``cwd`` and is refused.

        The sandbox's is narrower in another. ``planning/2026-09-03`` §8 gives its
        protected paths as ``.claude/**``, ``.mcp.json``, ``.git/hooks`` and
        ``.git/config``, and those sit under ``cwd`` for an ordinary checkout or
        a clone. The gate refuses a write tool all four, and every other path
        the CLI protects, on every rung ahead of the region
        (``gate.classify.protected_path_written``), with words that say the CLI
        would refuse it and that the operator makes the edit.
        What D2 measured of the sandbox's side is denials at the paths tried and
        not at directories: one hook path (``hooks/pre-commit``, n=4),
        ``config`` (n=1) and a worktree's ``config.worktree`` (n=1), on CLI
        2.1.292, with the clone arm reported as holding the same hooks and config
        denials. It records no count for
        ``.claude/**`` or ``.mcp.json``.

        **What stops a ``Write`` to those four paths is the CLI, after this gate
        has allowed it, and that is measured once.**
        ``scripts/verify_gate_hook_write.py`` ran one contained ``AUTONOMOUS``
        session through this class (Haiku, CLI 2.1.292, a plain ``git init`` cwd):
        the gate answered ``allow`` to ``Write`` at each of the four paths named
        above, the CLI then refused each one, and a read from the host found no
        probe text at any of them, while a ``Write`` to an ordinary file in ``cwd``
        landed before and after. The refusal the model was shown says ``Write`` was
        denied because the CLI is running in "don't ask" mode, which reads as the
        CLI wanting to ask about those paths and ``permission_mode="dontAsk"``
        turning the question into a no; that reading is from the refusal's text
        and was not tested by launching under another mode. D2 separately records
        the CLI refusing ``Write`` a linked worktree's ``.git`` pointer file (n=2).

        The limits are the whole of what may be leaned on. It is one session and
        four exact paths, not the directories around them; ``Write`` only, with
        ``Edit``, ``MultiEdit`` and ``NotebookEdit`` not tried; one CLI build and
        one layout. The gate's own refusal of those paths answers from the CLI's
        published list and its bundled source, not from that measurement; a CLI
        that stops protecting a path still has it refused here, and one that
        protects a new path has it refused by the CLI alone, in its own words,
        until the list in ``gate.classify`` is updated. Nothing may read this
        function as a statement of what ``Bash`` can reach, or of what a write
        tool cannot.

        ``"."`` for a session that named no directory, because that is where its
        agent runs: an absent ``ClaudeAgentOptions.cwd`` gives the CLI this
        process's directory, and ``"."`` resolves to the same place. The region is
        then still the directory the agent is in rather than an absence, which is
        the honest answer -- refusing every write instead would bound a session
        that is in fact already bounded.

        Every node is measured against this one region. A sub-agent's record
        inherits its parent's ``cwd`` in ``store._apply``, but nothing here reads
        that record: one ``AgentSession`` serves every sub-agent's ``PreToolUse``,
        so a sub-agent whose record carried the wrong directory would still be
        measured against the session's.

        The ``PreToolUse`` payload also carries a ``cwd`` and it is deliberately
        not used. This is the value the operator set at launch; that one arrives
        with the call being judged, and a bound taken from the same side as the
        request is not a bound.
        """
        return self.cwd or "."

    def _records_refusal(
        self, tool_name: str, tool_input: Mapping[str, Any], agent_id: str | None
    ) -> str | None:
        """
        Why a read of another session's records, or a write into any session's,
        will not run with nobody to ask, or None for a call that is neither.

        Its own sentence because ``_no_reviewer_reason``'s would send the agent
        the wrong way under ``AUTONOMOUS``: that one says the tool is one this
        build does not recognise and to use a tool it does, and here the tool is
        ``Read`` and the path is what was refused. ``gate.reach.records_read`` says
        which path and where the session's own records are; this adds only why
        nobody was asked, in ``_no_reviewer_reason``'s two cases and its order.
        """
        region = self._write_region()
        foreign = records_read(tool_name, tool_input, session_id=self.session_id, cwd=region)
        written = records_written(tool_name, tool_input, cwd=region)
        if foreign is None and written is None:
            return None
        if self._policy_for(agent_id) is Policy.AUTONOMOUS:
            nobody = (
                "this session is running unattended by choice, so no operator will be "
                "asked and retrying will not change that"
            )
        else:
            nobody = "no operator is attached"
        if written is not None:
            return f"{written}. Only pptmstr writes its records, and {nobody}."
        return f"{foreign}. That is read only with the operator's say, and {nobody}."

    def _no_reviewer_reason(self, tool_name: str, agent_id: str | None = None) -> str | None:
        """
        Why a call that needs approval will not get one, or None when it can.

        Takes ``agent_id`` and spends it on ``_policy_for`` rather than reading
        ``self.policy``, which is the whole reason that function exists: it is the
        one place that decides which policy a node's call is measured against, and
        a second reader of the attribute here would make per-node scoping two
        changes instead of one -- the property ``_policy_for``'s own docstring
        claims.

        Two ways to have no reviewer, and they are one decision rather than two
        coincidences: a park is worth opening only when somebody will answer it,
        and ``APPROVAL_TIMEOUT_S`` is three days, so a park nobody answers is that
        long a hang rather than an error anyone sees.

        The reasons differ because they send an agent to different conclusions.
        Headless is a property of the deployment -- the same call under a session
        with a window open would have been reviewed. ``AUTONOMOUS`` is a choice the
        operator made at launch, and the agent should stop looking for a human
        rather than conclude it drew the wrong launch.

        ``AUTONOMOUS`` is tested first because a session can be both, and of the
        two it is the one that answers "what should I do instead": under this
        policy everything this build recognises is released, so a call arriving
        here is one it does not recognise, and no deployment would have run it
        unreviewed.
        """
        if tool_name == SESSION_REQUEST:
            # A session that may not request at all, whatever its policy: no
            # operator could approve its call, so it never parks.
            if self.request_refusal is not None:
                return self.request_refusal
            return self._no_launch_reason(agent_id)
        if self._policy_for(agent_id) is Policy.AUTONOMOUS:
            return (
                f"{tool_name} needs approval and this session is running unattended by "
                f"choice, so no operator will be asked and retrying will not change that. "
                f"Under this policy the calls that still need approval are the ones this "
                f"build does not recognise -- do the work with a tool it does."
            )
        if not self.interactive:
            # Headless: nothing can approve, so deny rather than hang until the
            # timeout. A run with no operator must fail closed and say why.
            return f"{tool_name} needs approval and no operator is attached"
        return None

    def _unattended(self, agent_id: str | None) -> bool:
        """
        Whether nobody reviews this node's calls now: the two cases
        ``_no_reviewer_reason`` refuses an approval in, read at the call rather than
        at launch, so a session moved to ``AUTONOMOUS`` while it runs is counted.
        ``templates.runs_unattended`` is the definition, which the briefings read
        too, so the gate and the prompt agree on who is answering.
        """
        return runs_unattended(self._policy_for(agent_id), self.interactive)

    def _no_launch_reason(self, agent_id: str | None) -> str | None:
        """
        ``_no_reviewer_reason`` for ``request_session``, in its own words.

        That function's ``AUTONOMOUS`` sentence says the calls still needing
        approval are the ones this build does not recognise, which is wrong for a
        tool it knows and parks on purpose. A session is started only by the
        operator, so under ``AUTONOMOUS`` and with nobody attached the request is
        refused at once, and the requester is told to put what it would have
        asked for in its result, where the operator will read it.
        """
        unattended = self._policy_for(agent_id) is Policy.AUTONOMOUS
        if not unattended and self.interactive:
            return None
        why = (
            "this session is running unattended by choice"
            if unattended
            else "no operator is attached to this run"
        )
        return (
            f"request_session is refused: a new session is started only by the operator "
            f"approving the request on its own row, and {why}, so nobody will. Retrying "
            f"will not change that. Say in your result what session you would have asked "
            f"for -- its branch, its task and why -- and the operator can start it from "
            f"New Task."
        )

    def _expect_spawn(self, spawn: bool, tool_use_id: str, tool_input: Mapping[str, Any]) -> None:
        """
        Admit an Agent call to the ledger, for its SubagentStart to claim.

        Written on the allow paths only, never when the hook is entered. The CLI
        runs the tool -- and so fires the SubagentStart this pairs with -- only
        after the hook permits it, so an id recorded any earlier belongs to a call
        that may still be denied, cancelled, or overtaken by another spawn while a
        human sits in the gate. `Agent` is in `REVIEW`, so that gap is a human's
        latency rather than a scheduling accident.

        Appended rather than assigned: several calls can be admitted before the
        first of them starts, and each one is owed its own join.
        """
        if not spawn or not tool_use_id:
            return
        role = _spawn_key(str(tool_input.get("subagent_type") or ""))
        self._pending_spawns.setdefault(role, []).append(tool_use_id)

    def _take_spawn_tool_use(self, agent_type: str) -> str | None:
        """
        The admitted Agent call a starting sub-agent belongs to, consumed.

        None when nothing is outstanding in that role, which is a real case rather
        than an error: a sub-agent that spawns its own sub-agent makes an Agent call
        carrying an agent_id, which is not admitted here at all. Handing that start
        some other role's entry would misroute two streams instead of one.
        """
        role = _spawn_key(agent_type)
        queue = self._pending_spawns.get(role)
        if not queue:
            return None
        tool_use_id = queue.pop(0)
        if not queue:
            del self._pending_spawns[role]
        self._root_starts[role] = self._root_starts.get(role, 0) + 1
        return tool_use_id

    def _note_allowed(
        self, agent_id: str, data: PreToolUseHookInput, decision: HookJSONOutput
    ) -> None:
        """
        Record what an allowed call of a sub-agent's did that a stop later needs:
        the path a write tool named, for the report, and an Agent call, for the
        start it will cause to be attributed to this agent.

        From the arguments that will run -- an operator's edit is in the allow's
        ``updatedInput`` -- and on an allow only, whichever branch of the gate
        made it, so a denied or refused write is never counted as written.
        """
        tool_name = str(data.get("tool_name", ""))
        args: Mapping[str, Any] = data.get("tool_input") or {}
        edited = _updated_input(decision)
        if edited is not None:
            args = edited
        if tool_name in ("Agent", "Task"):
            role = _spawn_key(str(args.get("subagent_type") or ""))
            self._nested_spawns.setdefault(role, []).append(_NestedSpawn(agent_id))
            return
        path = written_path(tool_name, args)
        if path is not None:
            self._writes.setdefault(agent_id, {})[path] = None

    def _take_nested_parent(self, agent_type: str) -> str | None:
        """
        The sub-agent whose own Agent call a starting agent most likely belongs to.

        The start hook names no parent, so this is inference from the order calls
        were allowed in, per role, like ``_take_spawn_tool_use``. Called before
        that one, so the root's call this start may take is still pending here.

        Where the root has nothing pending in the role, the start is the oldest
        nested call's child, and that entry is consumed.

        **Where the root has a call pending too, the start may be either's.** It
        is attributed to the nested parent and the entry is kept, since the
        nested call's own child may still be coming: the cost of a wrong guess
        is a root-started agent stopped along with a stopped agent's, and the
        cost of the other guess is an agent that keeps working after the lead
        stopped its parent. A stop only narrows, so the first is the error to
        prefer. The guess is bounded (``_NestedSpawn.ambiguous_until``): it
        covers the root's calls that were pending when it was first made, which
        could have started before the nested one; a root call admitted after
        that is not confused with it, so an entry whose Agent call never starts
        does not file every later root spawn in its role under its parent.

        What the bound gives up: a nested call whose child starts after a root
        call admitted after the guess has started, while another root call is
        pending, is not attributed. The CLI's own stop of the parent
        (``_end_in_cli``) still reaches such a child, as one of its agents.
        """
        role = _spawn_key(agent_type)
        queue = self._nested_spawns.get(role)
        if not queue:
            return None
        pending = len(self._pending_spawns.get(role, ()))
        if not pending:
            entry = queue.pop(0)
            if not queue:
                del self._nested_spawns[role]
            return entry.parent
        taken = self._root_starts.get(role, 0)
        for entry in queue:
            if entry.ambiguous_until is None:
                entry.ambiguous_until = taken + pending
                return entry.parent
            if taken < entry.ambiguous_until:
                return entry.parent
        return None

    def _stop_of(self, agent_id: str) -> tuple[str, str] | None:
        """
        The stopped agent this one is stopped under and why, or None: a stop on
        record (``_recorded_stop``), or the unread journal's.

        While the stop journal is unread (``_stops_unread``), every agent this run
        did not start from an Agent call it admitted (``_started_here``) is stopped
        by itself. Which earlier agents were stopped is unknown, and so is which
        ids are earlier agents': one that never touched the board has no address,
        and its id may be in the records that were lost. That includes a child of
        this run's own agents that ``_take_nested_parent`` could not attribute,
        which is refused with the rest: a stop only narrows.
        """
        recorded = self._recorded_stop(agent_id)
        if recorded is not None:
            return recorded
        if self._stops_unread is not None and agent_id not in self._started_here:
            return agent_id, (
                f"this session's record of the agents its lead stopped could not be read "
                f"whole ({self._stops_unread}), so no agent this run did not start itself "
                f"may act"
            )
        return None

    def _recorded_stop(self, agent_id: str) -> tuple[str, str] | None:
        """
        The stop on record this agent is stopped under and why, or None. The
        agent's own entry first, then its ancestors' by ``_spawned_by``; the walk
        is bounded by the table's size so a loop in it cannot hold the gate.
        """
        node: str | None = agent_id
        for _ in range(len(self._spawned_by) + 1):
            if node is None:
                break
            if node in self._stopped:
                return node, self._stopped[node]
            node = self._spawned_by.get(node)
        return None

    def _is_stopped(self, agent_id: str) -> bool:
        return self._stop_of(agent_id) is not None

    def _stopped_recipient(self, tool_input: Mapping[str, Any]) -> str | None:
        """
        Why a ``SendMessage`` may not go, when its ``to`` names a stopped agent:
        by agent id, or by an address this run gave it or an earlier run of the
        session did. None for anything else, which is the rung's to decide.

        A name the CLI's own Agent call gave a sub-agent is not an address here
        and is not matched. The CLI refuses to wake an agent it was asked to stop
        (``_end_in_cli``), whatever names it.

        While the stop journal is unread (``_stops_unread``), a message to
        anything but the lead or an agent this run started (``_started_here``),
        by its id or its address, is refused: an id or a name this session cannot
        place may be an earlier agent whose stop was in the records that were
        lost.
        """
        to = str(tool_input.get("to") or "").strip()
        if not to:
            return None
        key = to.lower()
        named = self._roles.get(key) or self._restored.get(key)
        reached = tuple(dict.fromkeys(each for each in (to, named) if each))
        for agent_id in reached:
            stop = self._recorded_stop(agent_id)
            if stop is not None:
                return (
                    f"{to!r} is a sub-agent the lead of this session stopped: {stop[1]}. "
                    f"A message would wake it, and a stopped agent is not started again. "
                    f"Start another agent for the work."
                )
        if (
            self._stops_unread is not None
            and key not in ROOT_ADDRESSES
            and not any(agent_id in self._started_here for agent_id in reached)
        ):
            return (
                f"{to!r} is not an agent this run of the session started, and this "
                f"session's record of the agents its lead stopped could not be read whole "
                f"({self._stops_unread}): a message would wake an earlier agent whether or "
                f"not it was stopped, so one goes only to the lead or to an agent this run "
                f"started, by its id or its address. Start another agent for the work."
            )
        return None

    def _stopped_reason(self, agent_id: str) -> str:
        stop = self._stop_of(agent_id)
        why = stop[1] if stop is not None else "no reason was recorded"
        return (
            f"The lead has stopped you: {why}. Make no more tool calls -- every one is "
            f"refused, including claiming or releasing tasks and starting agents -- and "
            f"end your turn now. What you left running is being ended, and the lead "
            f"already holds what your calls were allowed to write."
        )

    def stop_subagents(self, selector: str, reason: str) -> StopReport:
        """
        Stop sub-agents: from now every tool call of theirs is refused at the gate,
        on whatever rung this session runs, and each one still running is ended
        CANCELLED in the store.

        ``selector`` is ``"all"``, ``"role:<name>"`` for every agent in a role, or
        one agent's address (``builder-2``). The role is spelled out because an
        address and a role are not told apart by their shape: the first builder is
        ``builder``, and so is the role. The lead is not selectable -- a stop is for
        the agents it started -- and an agent already stopped is refused as a
        duplicate rather than stopped again under another reason.

        What a stop reaches: the agent's next tool call, which is denied in words
        telling it to end its turn, with no wrap-up of its own; what it has
        running, foreground and background, which the CLI is asked to end
        (``_end_in_cli``); a call of its that was parked for the operator and is
        answered later, which is denied on the answer; a ``SendMessage`` to it,
        refused at the gate; and any agent it started, found by ``_spawned_by``.
        Each stop is appended to the session's stop journal
        (``sessionfile.record_stop``) and a session built to resume this one
        starts with it, so a restart does not lift it. Nothing lifts it.

        An agent the selector names that is already stopped is refused as a
        duplicate and listed in ``StopReport.already``, with what its calls were
        allowed to write.

        Runs on the asyncio thread and awaits nothing, so no call of an agent
        interleaves with it: the journal append blocks for its milliseconds on
        that thread, and the CLI's stop is a task this schedules. The agents'
        claimed tasks, commands and decisions are not touched here: they are the
        store's, and the caller ends them with the report in hand.
        """
        why = reason.strip() or "the lead decided this work must stop"
        key = selector.strip().lower()
        if key in ROOT_ADDRESSES:
            return StopReport((), (f"{selector!r} is the lead, which is not a sub-agent to stop.",))
        if key == "all":
            addresses = tuple(sorted(self._roles))
        elif key.startswith("role:"):
            addresses = self._addresses_in_role(key.removeprefix("role:").strip())
        else:
            addresses = (key,) if key in self._roles else ()
        if not addresses:
            return StopReport((), (self.role_status(key.removeprefix("role:").strip()),))

        refused: list[str] = []
        already: list[StoppedAgent] = []
        selected: list[tuple[str, str]] = []
        for address in addresses:
            agent_id = self._roles[address]
            if agent_id in self._stopped:
                refused.append(f"{address} is already stopped: {self._stopped[agent_id]}")
                wrote = tuple(self._writes.get(agent_id, ()))
                already.append(StoppedAgent(address, agent_id, "already stopped", wrote))
            else:
                selected.append((address, agent_id))
        for _address, agent_id in selected:
            self._stopped[agent_id] = why
            self._record_stop_fact(sessionfile.AgentStopped(time.time(), agent_id, why))
        chosen = {agent_id for _address, agent_id in selected}
        found = [
            (self.role_of((self.session_id, agent_id)) or agent_id, agent_id, "selected")
            for _address, agent_id in selected
        ]
        found += [
            (self.role_of((self.session_id, agent_id)) or agent_id, agent_id, via)
            for agent_id, via in self._descendants_of(chosen)
        ]
        for _address, agent_id, _via in found:
            if agent_id in self._live_subagents or agent_id in self._given_up:
                LOG.warn("agent", f"sub-agent {agent_id} stopped by the lead: {why}")
                self._cancel_subagent(agent_id)
                self._given_up.pop(agent_id, None)
        self._end_in_cli([agent_id for _address, agent_id, _via in found])
        return StopReport(
            tuple(
                StoppedAgent(address, agent_id, via, tuple(self._writes.get(agent_id, ())))
                for address, agent_id, via in found
            ),
            tuple(refused),
            tuple(already),
        )

    def _record_stop_fact(self, fact: sessionfile.StopFact) -> None:
        """
        Append ``fact`` to the session's stop journal, which a resume of this
        session is built from. A write that fails is logged as an error and the
        stop stands in this run: the gate reads the table in memory.

        **A journal that may be missing a stop says so in itself before anything
        is appended behind it**, with a ``codec.RecordingStopped`` that
        ``sessionfile.read_stops`` reads as damage for good. It may be missing
        one when this run was resumed from a journal read short
        (``_journal_short``), and when an append of this run's failed. An append
        after a lost tail or a lost directory takes the lost records' places, so
        without the marker the journal would read whole to the next resume with
        those stops gone from it.
        """
        unsaid = self._say_short()
        written = sessionfile.record_stop(self.session_id, fact)
        if isinstance(written, files.Unwritten):
            self._journal_short = f"{fact.KIND} for {fact.agent_id} was not recorded"
            unsaid = unsaid or self._say_short()
            LOG.error(
                "agent",
                f"{fact.KIND} for {fact.agent_id} was not recorded ({written.reason}): "
                + (
                    f"a resume of session {self.session_id} will not know it ({unsaid})"
                    if unsaid is not None
                    else f"the journal records that it is short, so a resume of session "
                    f"{self.session_id} refuses every agent it did not start itself"
                ),
            )
            return
        self._log_written(fact.KIND, fact.agent_id, written)

    def _say_short(self) -> str | None:
        """
        Record in the stop journal that it may be missing a stop
        (``_journal_short``), if it may and has not said so yet. None when it
        has nothing to say or said it; otherwise why it could not.
        """
        reason = self._journal_short
        if reason is None:
            return None
        marker = codec.RecordingStopped(at=time.time(), reason=reason[: codec.MARKER_REASON_CHARS])
        written = sessionfile.record_stop(self.session_id, marker)
        if isinstance(written, files.Unwritten):
            LOG.error(
                "agent",
                f"session {self.session_id}'s stop journal may be missing a stop ({reason}), "
                f"and that could not be recorded in it ({written.reason})",
            )
            return written.reason
        self._journal_short = None
        self._log_written(marker.KIND, None, written)
        return None

    def _log_written(
        self, kind: str, agent_id: str | None, written: sessionfile.StopWritten
    ) -> None:
        """
        Log what a stop journal append that landed leaves a resume unable to see:
        a record behind a missing one, or a count beside the journal that does
        not include it (``sessionfile.StopWritten``).
        """
        what = kind if agent_id is None else f"{kind} for {agent_id}"
        if written.gap is not None:
            LOG.error(
                "agent",
                f"{what} was recorded behind a missing record {written.gap}: a resume of "
                f"session {self.session_id} will not read it",
            )
        if written.uncounted is not None:
            LOG.error(
                "agent",
                f"{what} was recorded, but the count of the stop journal's records was not "
                f"raised to include it ({written.uncounted}): a resume of session "
                f"{self.session_id} may not notice it going missing",
            )

    def _end_in_cli(self, agent_ids: Sequence[str]) -> None:
        """
        Ask the CLI to stop each of ``agent_ids`` (``ClaudeSDKClient.stop_task``),
        as a task on this loop, when this run has a client.

        **This is what ends what a stopped agent left running.** The gate refuses
        its next call; only the CLI knows which processes are an agent's (its shell
        tasks carry the agent's id, and it keeps a registry of each agent's
        process groups). Read from CLI 2.1.300's embedded JS, not run here: a
        sub-agent is a task under its own agent id, in the foreground as in the
        background; stopping it aborts it, which sends its running command
        SIGTERM to the process group and every descendant and SIGKILL 1.5 s later
        to whatever is still there (its fixed grace, not configurable); its
        background shell tasks get the same at its teardown; its own sub-agents
        are stopped with it; and its process groups are sent SIGKILL if it has
        not settled 10 s after. The CLI also marks it stopped by the user, which
        it keeps on disk and which refuses a later wake of it. An id the CLI no
        longer holds gets that mark alone.

        What none of that reaches: a process that left its process group and
        was reparented away from the shell's tree before the kill -- a
        double-forked daemon -- is in neither the group nor the descendants.

        A stop the CLI refuses or never answers changes nothing here -- the gate
        refuses the agent whatever the CLI did -- and is told (``_stop_in_cli``).
        """
        client = self._client
        if client is None or not agent_ids:
            return
        task = asyncio.get_running_loop().create_task(self._stop_in_cli(client, tuple(agent_ids)))
        self._cli_stops.add(task)
        task.add_done_callback(self._cli_stops.discard)

    async def _stop_in_cli(self, client: ClaudeSDKClient, agent_ids: tuple[str, ...]) -> None:
        """
        Ask the CLI to stop each of ``agent_ids`` in turn, and tell the lead and the
        operator about every stop it did not confirm, in one notice
        (``stop_unconfirmed_notice``) and one error in the log.

        ``stop_task`` raises when the CLI answers with an error and when it does
        not answer within the SDK's control timeout (60 s), and either way the
        agent's processes may still be running. A cancel is this run ending, not
        an answer, and tells nothing.
        """
        unconfirmed: list[tuple[str, str]] = []
        for agent_id in agent_ids:
            try:
                await client.stop_task(agent_id)
            except Exception as exc:  # noqa: BLE001 - the SDK raises a bare Exception
                address = self.role_of((self.session_id, agent_id))
                who = agent_id if address is None else f"{address} ({agent_id})"
                unconfirmed.append((who, _one_line(f"{type(exc).__name__}: {exc}")))
        if not unconfirmed:
            return
        notice = stop_unconfirmed_notice(unconfirmed)
        LOG.error("agent", notice)
        try:
            told = await self.notify(notice)
        except Exception as exc:  # noqa: BLE001 - the log above already holds the notice
            LOG.error("agent", f"the lead was not told of the unconfirmed stop: {exc}")
            return
        if not told:
            LOG.error("agent", "the lead was not told of the unconfirmed stop: no client took it")

    def _descendants_of(self, roots: set[str]) -> list[tuple[str, str]]:
        """
        Every agent started under any of ``roots``, at any depth, that is not one of
        them, as ``(agent_id, "spawned by a stopped agent")`` in a stable order.
        """
        found: dict[str, None] = {}
        frontier = set(roots)
        while frontier:
            frontier = {
                child
                for child, parent in sorted(self._spawned_by.items())
                if parent in frontier and child not in roots and child not in found
            }
            found.update(dict.fromkeys(sorted(frontier)))
        return [(agent_id, "spawned by a stopped agent") for agent_id in found]

    def _outstanding_subagents(self) -> int:
        """
        How many sub-agents are running or have been committed to.

        The ledger term is what makes this a bound rather than a suggestion. Every
        PreToolUse in a burst of spawns can be answered before the first
        SubagentStart fires, so a count taken from `_live_subagents` alone reads
        zero for each of them and admits the whole burst.
        """
        return len(self._live_subagents) + sum(len(q) for q in self._pending_spawns.values())

    def _at_cap_reason(self) -> str:
        """
        Why a spawn was refused, in terms that separate it from a policy denial.

        A capacity refusal is about timing, not about the call: the same Agent call
        succeeds later, and the lead needs to be told that rather than left to
        rewrite a request that was never wrong.
        """
        return (
            f"This session already has {self._outstanding_subagents()} sub-agent(s) running "
            f"or starting and its cap is {self.subagent_cap}, so this spawn is refused for "
            f"capacity -- the call itself is fine. Wait for one of them to finish and start "
            f"this one then, or declare the work with declare_task and name what it waits "
            f"on in depends_on, so the board carries the ordering instead of an agent held "
            f"open to express it."
        )

    def _stamp_bus_call(
        self,
        tool_name: str,
        tool_input: Mapping[str, Any],
        node: NodeId,
        *,
        edited: bool = False,
        called_at: float | None = None,
        seen_at: float | None = None,
        request_id: str | None = None,
        asked: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any] | None:
        """
        Attach the authenticated sender to a bus call, or None for anything else.

        This is what makes §2.7's bus possible at all. An in-process MCP handler is
        handed only the tool name and its arguments -- no session, no agent, no
        tool-use id -- so a sender it read out of its own arguments would be a
        sender the model wrote. ``PreToolUse`` is the only participant that knows,
        and ``updatedInput`` is the only way to tell the handler.

        Applied *after* any operator edit (see ``_park``), so the sender cannot be
        rewritten by edit-then-approve either. Returning None leaves the arguments
        untouched, which is what every non-bus tool wants.

        ``edited`` travels the same way and for the same reason: the gate is also
        the only participant that can know the operator rewrote the call, and a
        handler building a record from the rewritten arguments alone cannot tell
        them from what the sender wrote.

        ``request_session`` is stamped with three more, for the same reason
        (``launchrequest``): ``seen_at``, the instant of the operator's single
        approve on the row, which only that release carries; ``request_id``, the
        park's id, so the record and the row name one thing; and ``asked``, the
        arguments as the agent wrote them before any edit. Each is written on
        every stamped call of that tool over whatever the model put under the
        key; an unseen release carries ``seen_at`` False.
        """
        # The names this session's own server offers: the command tools are on
        # a contained session's and on no other, and run_granted only on one
        # with grants armed (``bus.offered_tools``).
        if tool_name not in offered_tools(self.contained, bool(self.grants)):
            return None
        stamped = dict(tool_input)
        # A list, not the NodeId tuple: this crosses to the CLI as JSON and comes
        # back, and JSON has no tuples. bus._sender reconstitutes it.
        stamped[FROM_KEY] = [node[0], node[1]]
        # Written on every stamped call, not only edited ones. `stamped` starts as
        # a copy of the model's own arguments, so writing this only when it is True
        # would let a sender that put `_edited` in its input keep it -- and claim
        # the operator had vetted a message the operator never saw. Overwriting
        # unconditionally is the same rule FROM_KEY follows, and it makes it moot
        # whether the CLI forwards an out-of-schema key the *model* wrote, which
        # is unmeasured.
        #
        # Every stamp here also rests on the other direction: an out-of-schema
        # key the *gate* adds through updatedInput reaching the handler. Measured:
        # scripts/verify_message_bus.py, CLI 2.1.226 and SDK 0.2.134 on 2026-08-12
        # (planning/archive/2026-08-12-a-message-has-no-sender-until-the-gate-
        # gives-it-one.md), had a flat string key, `_stamped_by`, arrive at a bare
        # SDK MCP handler for root and sub-agent calls alike; and
        # scripts/verify_bus_live.py saw a concern's sender resolve from FROM_KEY,
        # a two-item list, through this gate and the bus server (same record, no
        # CLI version given). A probe of the real gate and bus, run by the
        # operator as cmd-20261125T020554Z-4f5168a1a915 on 2026-11-25 (`claude`
        # on PATH 2.1.251, SDK 0.2.167, haiku, STRICT; the CLI the SDK spawned
        # was not printed, planning/2026-11-24-a-lead-proposes-a-session.md,
        # Probe commands), had a bool (EDITED_KEY, False
        # and True), a float (SEEN_AT_KEY), CALLED_AT_KEY, a nested object
        # (ASKED_KEY) and an edit-added array of objects (`links`) all reach a
        # request_session handler on every call. Not measured: whether the CLI
        # drops a null-valued key, which is why an unseen release is stamped
        # False rather than None.
        stamped[EDITED_KEY] = bool(edited)
        # When the call reached this gate, on the monotonic clock: the park's
        # ``requested_at`` for a parked call, which is before the operator
        # approved it, and now for one let through. Overwritten for FROM_KEY's
        # reason. The store binds a call that names a channel to a link that was
        # live by then (``bus.CALLED_AT_KEY``).
        stamped[CALLED_AT_KEY] = time.monotonic() if called_at is None else called_at
        if tool_name == SESSION_REQUEST:
            # False, not None, when nothing was seen: a value the handler refuses
            # (it rejects a bool), and refuses as it refuses no stamp at all, so
            # an unseen release is refused whether or not the CLI keeps a
            # null-valued key. The CLI replaces the call's arguments with
            # updatedInput whole rather than merging it over them (CLI 2.1.300
            # and 2.1.251, read from the embedded JS), so a seen instant the
            # model wrote under this key does not reach the handler either way.
            stamped[SEEN_AT_KEY] = False if seen_at is None else seen_at
            stamped[REQUEST_KEY] = request_id
            source = tool_input if asked is None else asked
            stamped[ASKED_KEY] = {k: v for k, v in source.items() if not k.startswith("_")}
        return stamped

    async def _park(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_use_id: str,
        node: NodeId,
        *,
        spawn: bool = False,
    ) -> HookJSONOutput:
        """
        Block this agent until the operator decides. I8, structurally.

        The await parks only this task, so other agents keep running and the app
        stays idle-able while it waits. The Bridge holds the future; the store only
        learns that something is pending.
        """
        # The hook's own clock, from as near its start as this gate sees: what a
        # cancel is measured against to say whether it was the CLI's timeout.
        entered = time.monotonic()
        texts = diff_texts(tool_name, tool_input)
        # Measured once and held on the record, so the store's re-compose of the
        # row (``store.approvals._peer_row``) says the sizes this row does.
        measured = contract_sizes(tool_name, tool_input, cwd=self._write_region())
        pending_id = ids.pending(self.session_id, tool_use_id)
        # A request for a session is resolved before its row exists, so the row
        # never shows it unresolved and a hold is in place from the first frame.
        resolved: RequestResolution | None = None
        if tool_name == SESSION_REQUEST and self.measure_request is not None:
            try:
                resolved = await self.measure_request(pending_id, self.cwd, dict(tool_input), node)
            except Exception as exc:  # noqa: BLE001 - a hold, so the row still parks
                LOG.error("gate", f"a session request could not be resolved: {exc!r}")
                resolved = RequestHeld(
                    f"the request could not be resolved: {exc}", HoldKind.UNREAD, ReadAgain()
                )
        pending = PendingApproval(
            id=pending_id,
            node=node,
            tool_name=tool_name,
            tool_use_id=tool_use_id,
            raw_args=dict(tool_input),
            summary=summarize(
                tool_name,
                tool_input,
                session_id=self.session_id,
                cwd=self._write_region(),
                measured=measured,
            ),
            # Monotonic, like every other instant a wait is measured from -- see
            # PendingApproval.requested_at for why an epoch reading here renders the
            # oldest park in the queue as "0s" and sorts it last.
            requested_at=time.monotonic(),
            diff=render_texts(tool_name, texts),
            texts=texts,
            measured=measured,
            resolved=resolved,
        )
        future = self.bridge.park(pending.id)
        self.bridge.emit(ApprovalRequested(node, pending))
        parked_at = pending.requested_at

        try:
            decision = await future
        except asyncio.CancelledError:
            # Reachable three ways: the CLI's per-hook timeout fires (verified to
            # arrive as a cancellation of this coroutine, §5.2.1), the session is
            # torn down, or the run ends under the park -- the CLI exits or dies,
            # and leaving the client cancels every hook task still open. An
            # operator interrupt may be a fourth; that is not measured. Whatever
            # it was, the store still has the pending row, and leaving it there
            # would show an approval that can never be answered. Nor may the
            # bridge keep the future: it is what ``parked_count`` counts.
            self.bridge.unpark(pending.id, future)
            # Which it was is told apart by what this process knows, firmest
            # first: `teardown_requested` is set by the pool before it cancels;
            # `_run_ending` is set as the run leaves its body, ahead of the
            # client's exit; and only a cancel with neither, at the length the
            # hook was registered with, is the CLI's timeout. Each unasked one is
            # an ERROR rather than a line in the transcript nobody reads.
            waited = time.monotonic() - parked_at
            if self.teardown_requested:
                why = f"cancelled after {waited:.0f}s: this session was closed"
            else:
                cause = self._abandon_cause(time.monotonic() - entered)
                why = f"cancelled after {waited:.0f}s with no answer -- " + _ABANDON_WHY[cause]
                LOG.error("gate", f"{why}: {pending.summary}")
                # Before the resolution that clears the row, so the store files the
                # row the queue showed. The operator is told by a row that stays
                # until acknowledged.
                self.bridge.emit(ParkAbandoned(node, pending, waited, cause, at_wall=time.time()))
            # The reason reaches the operator's queue and the log, not the model.
            # The cancellation is re-raised rather than answered with a denial, and
            # that is a choice made against an unmeasured question: whether the CLI
            # still delivers a value returned from a hook it has already aborted is
            # not something verify_hook_timeout.py tested. What is measured is that
            # the abort arrives as a cancellation. Suppressing it would leave a task
            # that reports a decision on a channel that may be closed, and would take
            # this coroutine out of the cancellation the loop's teardown relies on --
            # a real cost against a benefit nothing has shown exists. A park ended by
            # the host through `fail_all_pending` does reach the model, below.
            self.bridge.emit(
                ApprovalResolved(node, pending.id, approved=False, reason=why, from_operator=False)
            )
            raise

        self.bridge.emit(
            ApprovalResolved(
                node,
                pending.id,
                approved=decision.approved,
                reason=decision.reason,
                edited_args=decision.edited_args,
                from_operator=decision.from_operator,
                seen_at=decision.seen_at,
            )
        )
        if decision.approved and node[1] is not None and self._is_stopped(node[1]):
            # Parked before the stop and answered after it: the gate's check ran
            # ahead of the wait, and an approval is not a reason to run what the
            # lead has since ruled out.
            LOG.warn("gate", f"approved but its agent was stopped meanwhile: {pending.summary}")
            return _deny(tool_name, self._stopped_reason(node[1]), source=DENIED_BY_LEAD)
        if decision.approved:
            LOG.info("gate", f"approved {pending.summary}")
            # updatedInput is why edit-then-approve exists: a wrong path or a
            # too-broad command can be corrected and run, rather than rejected and
            # waited on (§5.3).
            #
            # The stamp goes on last, over whatever the operator settled on, so an
            # edited concern still carries the sender the gate authenticated rather
            # than one the edit could have introduced.
            approved_args = decision.edited_args if decision.edited_args is not None else tool_input
            # Admitted from the arguments that will actually run: the operator can
            # retype subagent_type in the editor, and the role the ledger files this
            # call under has to be the one SubagentStart will report.
            self._expect_spawn(spawn, tool_use_id, approved_args)
            # Compared against the *original* input and before the stamp is
            # applied. After it, every approved bus call differs from what the
            # model sent -- the stamp itself is a rewrite -- so the comparison
            # would report every concern as edited. Opening the editor and
            # changing nothing is likewise not an edit. ``is_edit`` is the rule
            # every pane says "edited" by.
            edited = decision.edited_args is not None and is_edit(decision.edited_args, tool_input)
            return _allow_with(
                self._stamp_bus_call(
                    tool_name,
                    approved_args,
                    node,
                    edited=edited,
                    called_at=parked_at,
                    seen_at=decision.seen_at,
                    request_id=pending.id,
                    asked=tool_input,
                )
                or decision.edited_args
            )
        if not decision.from_operator:
            # The park ended without anyone deciding -- teardown, today. Attributing
            # it to the operator is what makes a dead gate indistinguishable from a
            # patient one, and the model acts on the difference.
            reason = decision.reason or self.bridge.host_stopped_reason()
            LOG.error("gate", f"host ended a park with no answer: {pending.summary}")
            return _deny(tool_name, reason, source=DENIED_BY_HOST)
        reason = decision.reason or "Rejected by operator, who gave no reason."
        LOG.warn("gate", f"rejected {pending.summary}")
        return _deny(tool_name, reason, source=DENIED_BY_OPERATOR)

    async def _pre_compact(
        self, hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        """
        Compaction is observable, which is the whole basis for treating context as a
        health signal rather than a budget (§2.4).
        """
        trigger = str(cast(PreCompactHookInput, hook_input).get("trigger", "auto"))
        self.bridge.emit(CompactionObserved(self.node_id, time.monotonic(), trigger=trigger))
        LOG.warn("context", f"session compacted ({trigger})")
        return {}

    def _team(self) -> dict[str, AgentDefinition] | None:
        """
        The template's roles as SDK agent definitions, or None for a lone agent.

        Each worker's prompt ends with what the reply pane draws
        (``fences.session_prompt``), the same text the lead's append carries: a
        worker's output is drawn in the same panes, and a sub-agent does not read
        the lead's system prompt.

        **A role with a tool list is not given ``Skill``, and its floor does not
        name the figures skill.** A worker that inherits its tools calls the
        shipped skill itself and the gate attributes the call (the skill probe's
        L7); one with a list has no ``Skill`` unless the list names it (L6). The
        lists here are the read-only reviewer roles, which review rather than
        draw. Adding ``Skill`` would be safe at the gate, which admits only the
        shipped names, but it would hand those roles a way to load a user's or a
        project's skill, whose `` !`command` `` lines run as it loads, on one
        approval. The SDK also calls a ``Skill`` entry in ``tools`` deprecated, and
        it is unrun. ``AgentDefinition.skills`` was not chosen either: it preloads
        the whole body into every such worker (L5), which is the always-on cost
        the skill exists to avoid.
        """
        if not self.template.roles:
            return None
        drawn_by = {can: fences.session_prompt(skill=can) for can in (True, False)}
        team: dict[str, AgentDefinition] = {}
        for role in self.template.roles:
            tools = role.tool_list(self.contained, bool(self.grants))
            drawn = drawn_by[tools is None or "Skill" in tools]
            team[role.name] = AgentDefinition(
                description=role.description,
                prompt="\n\n".join(
                    text
                    for text in (
                        worker_prompt(
                            role,
                            self.brief,
                            self.policy,
                            self.contained,
                            self.grants,
                            interactive=self.interactive,
                        ),
                        drawn,
                    )
                    if text
                ),
                tools=tools,
                # "inherit" rather than self.model: a role that does not ask for a
                # model should run on whatever the session was launched with, not on
                # the SDK's default, or the launcher's model choice would silently
                # apply to the lead alone.
                model=role.model or "inherit",
                # None is left off the wire (the SDK drops None fields), so a role
                # with no effort runs at the session's level and its definition is
                # what it was before roles had one (``templates.Role``).
                effort=role.effort,
            )
        return team

    def _system_prompt(self) -> SystemPromptPreset | SystemPromptCustom | None:
        """
        The lead's briefing and what the reply pane draws, appended to Claude Code's
        own system prompt.

        **Every launch says which fences are drawn** (``fences.session_prompt``):
        solo or team, fresh or resumed. Without it a session writes ``$...$`` that
        shows as written and diagrams in fences nothing draws. It is read here, at
        launch, from what is installed, so a session is not told about a renderer
        this process lacks. It follows the briefing and is the whole append where
        there is no briefing, so a solo launch carries an append too: 855
        characters with every renderer installed (``fences.PROMPT_LIMIT`` bounds
        it at 950). The rules for each fence are not in it: they are the
        shipped skill the text names (``plugins``), which a session loads when it
        draws. It says the fences are drawn "when pptmstr typesets replies",
        because the operator can switch typeset text off after the launch and the
        prompt is not rebuilt for that. Every worker is told the same, less the
        skill where it cannot load one (``_team``).

        Appended rather than replacing it: the preset carries the tool conventions
        and the environment description this agent still needs, and a bare string
        here would throw all of that away to say four paragraphs about delegation.

        The policy is passed because several of the briefing's sentences are about
        who is watching, and under ``AUTONOMOUS`` nobody is. An agent told its
        messages reach a person writes for an audience that does not exist and can
        wait for a reply nobody will prompt -- so the gate's answer and the prompt's
        account of it have to come from the same value.

        **A resuming launch sets ``snapshot`` to False, and a fresh one leaves it
        off.** Omitted, the key acts as True: the CLI sends the prompt the session
        recorded on its first request "including after resume, ... so changing
        ``append`` has no effect" (``SystemPromptPreset.snapshot``). A resume is the
        one launch whose briefing differs from the recorded one -- the launcher
        builds it from this launch's template, policy and premises -- so it is the
        one launch that has to ask. False means the prompt is rebuilt on every
        request for the life of this process, which is the documented price; a fresh
        launch has nothing to correct and does not pay it.

        A resume with no append asks too (nothing installed draws a fence, and the
        template has no briefing). Without it a session started with a
        team and resumed solo goes on answering to a briefing that names roles this
        launch configured no agents for. The empty custom prompt is the shape that
        can carry the key and still puts on argv exactly what None does
        (``--system-prompt ""``).

        A CLI below ``RESUME_BRIEFING_FLOOR`` ignores the key; ``run`` says so from
        the version in the ``init`` frame.
        """
        append = "\n\n".join(
            text
            for text in (
                # ``request_refusal`` is set by ``app._start_launch`` exactly when
                # ``LaunchSpec.from_request`` is, before ``run`` builds the options:
                # it is this session's one record of having come from a request.
                lead_briefing(
                    self.template,
                    self.policy,
                    self.contained,
                    self.grants,
                    from_request=self.request_refusal is not None,
                    # The attribute the at-cap refusal reads, so the number the
                    # lead is told is the number it is held to.
                    subagent_cap=self.subagent_cap,
                    interactive=self.interactive,
                ),
                fences.session_prompt(),
            )
            if text
        )
        if self.resume is None:
            if not append:
                return None
            return {"type": "preset", "preset": "claude_code", "append": append}
        if not append:
            return {"type": "custom", "prompt": "", "snapshot": False}
        return {
            "type": "preset",
            "preset": "claude_code",
            "append": append,
            "snapshot": False,
        }

    def _stderr_line(self, line: str) -> None:
        """
        One line of the CLI's own error stream, put where the operator is looking.

        The sandbox's failure to start is the line this exists for. On Linux the CLI
        sandbox needs ``bubblewrap`` and ``socat``; a CLI that does not honour
        ``failIfUnavailable`` warns on stderr and runs *unsandboxed* (§8a.2), and the
        version floor cannot establish that the key is honoured because no floor for it
        is documented (§11 U2). Seeing the warning is the mitigation that does not
        depend on the key.

        Runs on the asyncio thread, inside the transport's stderr reader task.
        ``Transcript.append`` takes the buffer's lock (I7), so a UI thread reading a
        frame mid-line gets a consistent prefix rather than a torn one -- which is why
        this may write to the transcript directly rather than going through an intent.
        Nothing here may block or do IO: the reader task is awaiting this call and the
        rest of the stream is queued on the pipe behind it.

        The transport frames the stream into lines, strips each one's trailing
        whitespace and drops the empties, so the newline is added back here. Without it
        the segment coalescing that keeps a token stream cheap would run a whole run of
        diagnostics together into one line.
        """
        self.transcript.append(SegmentKind.ERROR, f"{line}\n")

    def _mcp_servers(self) -> dict[str, Any]:
        """
        The in-process bus, plus the connectors the operator admitted.

        The cast is the SDK's typing lagging its own CLI rather than a shortcut.
        `McpClaudeAIProxyServerConfig` is defined in `claude_agent_sdk.types` and is
        the shape `get_mcp_status` reports a connector as, but it is absent from the
        `McpServerConfig` union that annotates `mcp_servers` (0.2.136). The CLI
        accepts it: its settings schema describes a `claudeai-proxy` server "passed
        explicitly (e.g. via --mcp-config or the SDK mcpServers option)".

        Keyed by the operator's own name for the server, which is what the CLI
        prefixes its tools with and therefore what the operator sees on a parked call.
        """
        servers: dict[str, Any] = {SERVER_NAME: build_server(self, commandbus.TOOLS, self.grants)}
        for connector in self.connectors:
            servers[connector.name] = cast(
                Any, {"type": "claudeai-proxy", "url": connector.url, "id": connector.id}
            )
        return servers

    def _env(self) -> dict[str, str]:
        """
        What ``options.env`` adds to the CLI's environment: ``GIT_STATUS_OFF``
        always, and ``AUTO_MEMORY_OFF`` when nobody reviews this session -- under
        ``AUTONOMOUS``, or with no operator attached -- the two cases
        ``_no_reviewer_reason`` refuses an approval in. A fresh dict, so the
        transport's options cannot reach the module's values.

        Read once, when ``run`` builds the options, as the prompts are. A session
        moved to ``AUTONOMOUS`` while it runs keeps the environment it was started
        with, auto memory on: its prompt goes on naming the memory directory, the
        notice of the move (``_gate_now``) says memory is not its to write, and
        ``_escapes_write_region`` refuses the write as for any target outside
        ``cwd``, and ``_writes_memory`` one into a memory directory inside it. A
        session moved down from ``AUTONOMOUS`` keeps memory off, which
        costs it context and widens nothing.
        """
        env = dict(GIT_STATUS_OFF)
        if runs_unattended(self.policy, self.interactive):
            env.update(AUTO_MEMORY_OFF)
        return env

    def _options(self) -> ClaudeAgentOptions:
        # Exactly one of the two id arguments, never both, and `fork_session` left
        # off. `ClaudeAgentOptions.session_id` says it "cannot be used with ...
        # `resume` unless `fork_session` is also set", and `fork_session` says a fork
        # is what makes a resumed session take a *new* id rather than continuing the
        # previous one. So omitting `session_id` here is the documented shape, not a
        # trick: the CLI is never handed two candidate ids, and with no fork it
        # continues the session named by `resume`. `_check_effective_id` holds it to
        # that at the handshake rather than trusting it.
        #
        # A falsy value is not passed at all -- the transport's blocks are
        # `if self._options.session_id:` and `if self._options.resume:` -- so None
        # here means the flag is absent from argv, which is what this needs.
        #
        # `session_store` stays unset on both paths. Setting it sends
        # `_internal/client.py` down a materialize-into-a-temp-CLAUDE_CONFIG_DIR
        # branch that overrides resume on a copy of these options -- a path
        # production does not take, and so a path nothing here should be shaped by.
        return ClaudeAgentOptions(
            model=self.model,
            effort=self.effort,
            cwd=self.cwd,
            resume=self.resume,
            session_id=None if self.resume is not None else self.session_id,
            agents=self._team(),
            system_prompt=self._system_prompt(),
            # The skills pptmstr ships (``plugins``), on every launch, by the
            # absolute path the CLI needs. ``skills`` and ``setting_sources`` stay
            # unset: either one changes which of the user's and the project's
            # settings load, and this only adds.
            plugins=[plugins.config()],
            # §8's containment, or None. None is not a value the transport can see:
            # `_build_settings_value` branches on `settings is not None` and returns
            # early, so `--settings` is absent from argv and an uncontained launch is
            # built exactly as it was before this field existed. The empty string
            # is absent from argv too -- the transport appends the flag under
            # `if settings_value:` -- and `_unpaired` reads it as none, along with
            # the blank string the transport does pass through.
            settings=self.containment,
            # GIT_STATUS_OFF on every launch -- new, resumed, forked, contained or
            # not -- and AUTO_MEMORY_OFF on an unattended one (``_env``).
            env=self._env(),
            #
            # `sandbox` is deliberately absent, and not merely because None is its
            # default. `_build_settings_value` ASSIGNS rather than merges --
            # `settings_obj["sandbox"] = self._options.sandbox` -- and the string above
            # carries exactly one top-level key, so setting the typed field here would
            # delete the whole containment with no error. It could not carry a
            # replacement either: `SandboxSettings` has no `failIfUnavailable` or
            # `credentials`, and `SandboxNetworkConfig` no `strictAllowlist`
            # (pptmstr/gate/sandbox.py).
            #
            # Piping the CLI's error stream is what this field is for: the transport
            # passes `stderr=PIPE` only when a callback is set, so without one every
            # diagnostic the CLI writes goes to the terminal pptmstr was launched from
            # and never reaches the window the operator is watching. Set on every
            # session rather than only contained ones -- a failure the operator cannot
            # see is not a property of the containment configuration.
            stderr=self._stderr_line,
            # Deny anything not explicitly allowed by the hook. PreToolUse runs on
            # every tool call regardless of mode and its deny is final, which is the
            # property a gate needs.
            permission_mode="dontAsk",
            include_partial_messages=True,
            max_buffer_size=MAX_STREAM_FRAME,
            # display="summarized" is load-bearing, not decoration. Every model in
            # the launcher except Haiku defaults to display="omitted", which still
            # emits thinking blocks and thinking deltas -- with an empty string in
            # them. Reasoning then renders as nothing at all, and the pane's toggle
            # filters an empty set. What arrives here is a summary; the raw chain of
            # thought is never returned by these models at any setting.
            thinking={"type": "adaptive", "display": "summarized"},
            # The bus (§2.7). In-process, so no subprocess and no extra lifecycle to
            # manage -- the CLI reaches these handlers back over the same control
            # channel it uses for hooks.
            mcp_servers=self._mcp_servers(),
            # The bus plus whatever the operator admitted, and nothing else. Without
            # this the CLI also loads whatever their project `.mcp.json`, user settings
            # and plugins name.
            #
            # What it buys is not about tool calls. An external server's own tools are
            # `mcp__<server>__<name>` and reach `classify`'s fail-closed fallthrough,
            # so they park in front of the operator at every policy, `AUTONOMOUS`
            # included, and no policy can widen that. What a config file can do that
            # the gate does not see is *connect*: an stdio server named there is
            # spawned by the CLI process, which `gate/sandbox.py` records as running outside
            # the sandbox. That happens before any tool call exists, so the gate never
            # gets a say and `toggle_mcp_server` cannot undo it. Naming the admitted
            # set here is what keeps an unadmitted server from ever starting.
            #
            # On every session and not only contained ones, for the same reason
            # `stderr` above is: what this closes is not a property of the containment
            # configuration, and a session nobody contained still has a gate that is
            # supposed to know what it admits.
            #
            # Both kinds travel the channel this restricts *to*. The SDK passes an
            # in-process server through `--mcp-config` as `{"type": "sdk", "name": ...}`
            # with the instance stripped (claude_agent_sdk 0.2.136,
            # `_internal/transport/subprocess_cli.py`), `--strict-mcp-config` keeps
            # exactly what `--mcp-config` carried, and the CLI's own settings schema
            # states that a `claudeai-proxy` server passed this way "still follows the
            # normal MCP config trust flow".
            strict_mcp_config=True,
            hooks={
                "PreToolUse": [HookMatcher(hooks=[self._pre_tool_use], timeout=APPROVAL_TIMEOUT_S)],
                # Both, not either. A tool that fails fires only PostToolUseFailure and
                # one that succeeds fires only PostToolUse, so each is half of the
                # bracket's closing side. One callback because the two events mean the
                # same thing here: this call is over.
                "PostToolUse": [HookMatcher(hooks=[self._post_tool_use])],
                "PostToolUseFailure": [HookMatcher(hooks=[self._post_tool_use])],
                "PreCompact": [HookMatcher(hooks=[self._pre_compact])],
                "SubagentStart": [HookMatcher(hooks=[self._subagent_start])],
                "SubagentStop": [HookMatcher(hooks=[self._subagent_stop])],
            },
        )

    # -- lifecycle ---------------------------------------------------------------

    def announce(self) -> None:
        """
        Put this session in the tree before it connects.

        Separate from run() so the row exists from the moment the operator asked for
        it -- a session that takes a second to spawn a subprocess should not be
        invisible while it does, or the UI looks like it dropped the request.
        """
        self.bridge.emit(
            AgentSpawned(
                node_id=self.node_id,
                parent=None,
                task=self.task,
                model=self.model,
                started_at=time.monotonic(),
                topic="connecting",
                cwd=self.cwd,
                session_base=self.session_base,
                # Announced here rather than left on the session: this is the only
                # emitter that knows the template, and the UI cannot reach into an
                # AgentSession to ask. Same for the brief.
                template=self.template.name,
                brief=self.brief,
                # The same value ``_policy_for`` hands the classifier, from the same
                # attribute, so the record an operator reads and the allowlist the
                # gate applies cannot drift. Sub-agents are not announced with one:
                # they inherit in the store, which is the rule ``_policy_for``
                # already implements on the gate's side.
                policy=self.policy,
                contained=self.contained,
                transcript=self.transcript,
                task_is_label=self.task_is_label,
                effort=self.effort,
            )
        )
        self.announced = True
        told = self.on_announced
        if told is None:
            return
        # Caught here: the row is in the tree, and a raise out of ``announce``
        # is what the pool reads as a session with no row (``SessionPool._admit``).
        try:
            told()
        except Exception as exc:  # noqa: BLE001 - logged; the session is announced
            LOG.error("agent", f"on_announced raised: {type(exc).__name__}: {exc}")

    def _check_identity(self, message: object) -> None:
        """
        Hold the CLI to the one id we gave it. Raises when it has not been held to.

        Only a resumed session is checked. A fresh one passed ``session_id`` and is
        the case that has always worked; whether the CLI honours *that* argument is a
        separate question with its own measurement, and answering it here would mean
        adding a new way for today's launches to fail.

        The check is a comparison and never an assignment. ``self.session_id`` was
        settled at construction and several things downstream have already been built
        on it -- see the class docstring -- so the only useful thing to do with a
        disagreement is stop.
        """
        if self.resume is None:
            return
        reported = _reported_session_id(message)
        if reported is None:
            # An ``init`` frame with no id in it is the handshake declining to say,
            # which on this path is itself the answer we cannot get: we passed no
            # ``session_id``, so there is nothing to fall back on. Every other
            # message simply has no opinion and is passed over.
            if isinstance(message, SystemMessage) and message.subtype == "init":
                raise SessionIdentityError(
                    f"resumed {self.resume} but the CLI's init frame carried no "
                    "session id, so which conversation it opened is unknown"
                )
            return
        if reported != self.session_id:
            raise SessionIdentityError(
                f"resumed {self.resume} but the CLI is running {reported}. Every "
                "NodeId in this tree is derived from the session id, so continuing "
                "would attach this session's rows, approvals and transcript to an id "
                "nothing else uses"
            )
        self._identity_confirmed = True

    def _note_briefing_floor(self, message: object) -> None:
        """
        Say so, once, when a resumed session's CLI is not known to have applied
        this launch's briefing.

        Read from the ``init`` frame rather than from ``claude --version``: the
        frame is the process that is actually running reporting on itself, it costs
        no subprocess, and it arrives ahead of the first turn. It arrives after the
        prompt was built, which is all a notice needs -- nothing here could have
        refused the launch, and a resume whose briefing did not apply is still the
        conversation the operator asked to continue.

        Once per session and not once per frame: the CLI sends an ``init`` frame
        before every turn (notes/2026-10-16-does-the-cli-start-turns-unprompted.md),
        each from the same process and so reporting the same version, and a
        notice repeated every turn says nothing the first did not.

        Written to the transcript directly, as ``_stderr_line`` does and for the
        same reason: this is where the operator is looking.
        """
        if self.resume is None or self._briefing_floor_read:
            return
        if not (isinstance(message, SystemMessage) and message.subtype == "init"):
            return
        self._briefing_floor_read = True
        notice = resume_briefing_notice(message.data.get("claude_code_version"))
        if notice is None:
            return
        LOG.warn("driver", notice)
        self.transcript.append(SegmentKind.ERROR, f"{notice}\n")

    def _start_tagging(self) -> None:
        """
        Mark this session's transcript as one of ours, once, in the background.

        Detached rather than awaited, which is the part worth the argument. The write
        has to happen off the event-loop thread -- ``tag_session`` is synchronous file
        I/O and can reach a ``git worktree`` subprocess on its fallback path, and this
        loop is the only thing servicing the approval gate and every hook callback for
        this session. But ``await``-ing the thread hop from inside the loop would put
        a suspension point on the critical path of message handling where there is
        none today, which is both a latency cost on every session and a change in the
        loop's observable ordering.

        Not at construction: ``tag_session`` appends with ``O_WRONLY | O_APPEND`` and
        no ``O_CREAT``, so it raises ``FileNotFoundError`` until the CLI has created
        the file.

        A session that never completes a turn stays untagged, and that is accepted.
        The tag buys a picker the ability to say which sessions it *recognises*; it is
        never a filter, so an untagged session is still listed and still resumable.
        """
        if self._tag_task is not None:
            return
        self._tag_task = asyncio.create_task(self._tag())

    async def _tag(self) -> None:
        try:
            await asyncio.to_thread(tag_session, self.session_id, SESSION_TAG, self.cwd)
        except Exception as exc:
            LOG.debug("agent", f"session not tagged: {type(exc).__name__}: {exc}")
            return
        self._tagged = True

    async def _finish_tagging(self) -> None:
        """
        Settle the background tag before the session's task ends.

        A detached task outliving the loop that created it is destroyed with a
        "Task was destroyed but it is pending" warning and an unpredictable partial
        write. Awaiting it here bounds it to the session's own lifetime; every failure
        is swallowed because a tag is a marker and the session is already over.
        """
        task = self._tag_task
        if task is None:
            return
        self._tag_task = None
        try:
            await task
        except BaseException:
            # Includes this session being cancelled out from under the await, which
            # leaves the write still pending. The tag is a marker and the session is
            # over either way; the thing that matters is that nothing outlives the
            # loop that owns it.
            task.cancel()

    def _unpaired(self, policy: Policy) -> bool:
        """
        Whether this session under ``policy`` would be the half-arrangement
        ``UncontainedAutonomy`` names: a rung that requires containment, and no
        sandbox in the settings the process is to be started with.

        One predicate for both moments the pair is checked -- ``run``, through
        ``_uncontained_autonomy``, and ``set_policy`` -- so the launch path and the
        live path cannot come to disagree about what they refuse.

        **What is enforced is that the settings string reaching argv asks for a
        sandbox, and nothing more than that.** ``gate.sandbox.is_contained`` reads
        it: the JSON must parse and set ``sandbox.enabled`` to true. ``None``, a
        blank string, a string that is not JSON, and settings that carry other keys
        but no sandbox all count as none. The settings string is not only for
        containment, so being present is not enough. Whether the string's other
        sandbox keys are §8's is not checked here: that is a property of the call
        site that builds it, ``gate.sandbox.containment_settings``.

        Whether the CLI honours the keys inside it is a different question again,
        asked at a different layer: ``app._start_launch`` refuses a contained launch
        whose CLI version cannot be confirmed to support them, and §8a.2's failure
        mode -- a CLI that warns on stderr and runs unsandboxed anyway -- is not
        visible from here at all.

        ``self.containment`` is what the process is started with: the property
        has no setter, and ``_options`` passes the same value as ``settings``.
        """
        # The rung is asked rather than named, so that a rung added later cannot
        # reach this line without having answered the question. ``PERMISSIVE`` says
        # False deliberately and is not an omission -- see ``requires_containment``.
        return requires_containment(policy) and not self.contained

    def _uncontained_autonomy(self) -> str | None:
        """
        Why this session may not start, or None when it may. See
        ``UncontainedAutonomy`` for the argument; this is the start path's reason,
        kept apart from the raise so the three combinations can be exercised
        without starting anything.
        """
        if self._unpaired(self.policy):
            return (
                f"this session is under the {self.policy.value} policy with no "
                "containment configured. The policy releases every reviewed tool to "
                "run unattended and the sandbox is what bounds where a released Bash "
                "reaches, so one without the other is half an arrangement nobody "
                "chose. Refused rather than started under the ordinary gate, "
                "because a launch that quietly runs under a policy other than the "
                "one it was given is the worse of the two failures."
            )
        return None

    def _untrusted_refusal(self) -> str | None:
        """
        Why this session may not start where it is, or None when it may: the one
        trust decision (``region.untrusted_reach``) in the operator's words. See
        ``UntrustedRegion``. **Blocking** (the trust store and the walk), so ``run``
        asks it on a worker and not on the loop that hosts every session.

        Asked of ``_write_region()``, the directory the CLI will be given, and of
        the live policy rather than of whether a containment string is set: the
        rung is what releases writes from review, and a session whose rung was
        withdrawn while it waited parks like any other and has nothing to be
        refused for. pptmstr's own trees are ``region.own_trees(OWN_CHECKOUT)``, as
        New Task's screen, the press and an agent's request take them.

        Nothing about the directory is remembered between calls. The whole point is
        the answer at the moment of asking; the cost is a read of the trust store
        and, for a directory not trusted, a walk of it, once per start. pptmstr's
        own trees are read once a process (``region.own_repository``), since they
        do not move while it runs. The policy is read once, since the UI thread may
        narrow it while this walks.
        """
        policy, spelled = self.policy, self._write_region()
        reach = untrusted_reach(policy, spelled, own_trees=own_trees(OWN_CHECKOUT))
        if reach is None:
            return None
        said = untrusted_said(policy, reach)
        # The words name the real path, which trust is keyed on; a session given
        # another spelling is told which.
        return (
            said
            if spelled == reach.directory
            else f"{spelled!r} leads to {reach.directory}. {said}"
        )

    async def run(self) -> None:
        """
        Connect, send the opening text, then stay connected for further turns.

        The opening text is the task, or ``message`` when the session was built
        with one: a resume is sent what the operator typed for it, and is still
        announced under the task it has always had.

        The session does **not** end when a turn does. A turn ending means the agent
        stopped talking, which happens both when it has finished the job and when it
        has asked a question -- and those are not the same thing. Disconnecting at
        the first ResultMessage made them indistinguishable and made replying
        impossible in principle rather than merely unimplemented.

        The loop therefore runs until the session is closed, which cancels this task.
        """
        # Once per run. The pool announces a session when it takes it
        # (``SessionPool._admit``), and a second ``AgentSpawned`` would rebuild
        # the root's record whole -- after what the launcher put on it behind
        # the first (grants armed, the session settled, links) -- and call
        # ``on_announced`` again. A session run with no pool is announced here.
        if not self.announced:
            self.announce()
        if isinstance(self.message, Restart):
            self.transcript.append_restart(restart_line(self.message, self.policy))
        translator = Translator(self.node_id, self.transcript)
        # Held across the whole body, not just the loop, because the cancellation
        # arm has to know about it too.
        self._failure = None

        try:
            # Ahead of the client, so a refused session never spawns a CLI, and
            # behind `announce`, so the refusal lands on a row the operator can see
            # rather than on a node the tree never heard of. Raised rather than
            # returned: the handler below already turns a fatal into the log line,
            # the transcript line and the FAILED record, and a second reporting
            # path for this one would be a second thing to keep in step.
            uncontained = self._uncontained_autonomy()
            if uncontained is not None:
                raise UncontainedAutonomy(uncontained)
            # From here only a narrowing moves the rung (``set_policy``). Fixed
            # ahead of the trust check, which awaits a walk: a widening landing
            # while it walked would start a rung the check never asked about.
            with self._rung_fixing:
                self._rung_fixed = True
            # The last check before the client, which is the spawn: nothing
            # between this line and the transport starting awaits or resolves the
            # directory again. On a worker, because it walks the directory. A
            # narrowing that landed meanwhile below the rung that writes
            # unattended leaves nothing waiting for trust.
            untrusted = await asyncio.to_thread(self._untrusted_refusal)
            if untrusted is not None and requires_containment(self.policy):
                raise UntrustedRegion(untrusted)
            self._loop = asyncio.get_running_loop()
            # The rung the prompt ``_options`` builds describes; a move after this
            # is told (``_tell_policy``), so what ``_options`` reads is at most
            # this rung.
            with self._rung_fixing:
                self._policy_told = self.policy
            async with (
                ClaudeSDKClient(options=self._options()) as client,
                self._connector_poll(),
                self._run_marked(),
            ):
                self._client = client
                region = self._write_region() if self.contained else None
                restart = self.message
                # Compared on a restart as on a resume: a restart resumes the
                # same session, so its start writes the current fingerprint to
                # the file (``fleetsync.launched``), and a file still stale when
                # it starts -- the run before restarted ahead of its own
                # notice's hand-over -- is told here or never.
                tools = tools_change_notice(
                    self.tools_recorded,
                    served(self.contained, commandbus.TOOLS, bool(self.grants)),
                    tools_fingerprint(commandbus.TOOLS),
                )
                if isinstance(restart, Restart):
                    # A restart opens with its notice and nothing else: there
                    # is no text of the operator's to send, and ``task`` sent
                    # again would read as the operator asking for it twice.
                    # The notice is the opening, so it is what the run is said
                    # started by, and, as a wake's line does, what moves the
                    # root off SPAWNING. ``last_ran`` is not read: the notice
                    # states the run before from the ``Restart`` itself.
                    told = restart_notice(restart, self.policy, self.contained, region, tools)
                    self._policy_told = self.policy
                    await self._offer(
                        _Held(
                            Author.PPTMSTR,
                            lambda: self._wake_now(told),
                            None,
                            self._say_started,
                        )
                    )
                else:
                    # Ahead of the opening text, so the first thing the resumed
                    # conversation reads is that its permissions are not the ones its
                    # history shows. Built here and not at construction: the rung can
                    # be moved between the launch and the connect, and the notice is
                    # about what this run is under.
                    notice = _one_notice(
                        mode_change_notice(self.last_ran, self.policy, self.contained, region),
                        tools,
                    )
                    opening = self.task if restart is None else restart
                    # The outbox holds the opening until the notice's turn ends, so
                    # the two are two user entries (``Outbox``). A notice is sent
                    # only on a resume, whose session file already exists, so the
                    # notice's turn moving the root off SPAWNING ahead of the opening
                    # creates no file for a run that was never given its text.
                    if notice is not None:
                        await self.notify(notice)
                    self._policy_told = self.policy
                    # Said started from the opening's hand-over and not from here: an
                    # opening held behind the notice's turn is handed over only when
                    # that turn ends, and one still held when the run ends never was.
                    #
                    # Not delivered, a resume's message goes back to the compose box
                    # as any prompt does: it is the operator's text, and nothing else
                    # keeps it (the resume form reads ``last_sent``, which only a
                    # hand-over of the reply box writes). A fresh launch's opening is
                    # the task, which the card keeps, so it is not given back.
                    await self.send(
                        opening, on_handed=self._say_started, give_back=isinstance(restart, str)
                    )
                # A move made while the session was connecting, held behind the
                # opening's turn by the same rule.
                await self._tell_policy()
                await self._poll_context()

                last_poll = time.monotonic()
                # receive_messages, not receive_response. A sub-agent launched by
                # the Agent tool is a background task that outlives the parent's
                # ResultMessage (§2.5.1); stopping at the result would drop its
                # completion and leave its row running forever.
                #
                # Read with no timeout. The stream legitimately goes silent for as
                # long as the operator takes to answer an approval or to type the
                # next prompt -- a blanket read deadline here would tear down a
                # session that is correctly waiting, which is I8 broken by the
                # plumbing rather than by the design.
                async for message in self._read(client):
                    # Read here, ahead of the sub-agent drain below, so a prompt
                    # held for this result does not wait out the workers; handed
                    # over once this turn's own state is said. And ahead of the
                    # translator, which ends the transcript's turn at a result and
                    # writes a turn's first bytes: a prompt that runs as its own
                    # turn (rule D, ``Outbox``) is taken out of the turn that ends
                    # first, and its turn opens before those bytes.
                    going = self._observe(message)
                    self._emit_taken(message, translator)
                    if isinstance(message, ResultMessage) and self._failure is None:
                        if self._live_subagents:
                            self._say_supervising()
                            if going is not None:
                                to_hand, going = going, None
                                await self._deliver(to_hand)
                            if await self._await_subagents(client, translator):
                                # The stream ended in the drain: straight to the
                                # close below, as if this loop had read the end.
                                break
                        await self._poll_context()
                    # Asked again, not carried over from above: a turn released
                    # during the drain can fail there, and that failure stands
                    # over this turn's good result as it would had ``run``'s own
                    # loop read it.
                    if isinstance(message, ResultMessage) and self._failure is None:
                        # Ready for another prompt rather than finished. Idle, so a
                        # conversation paused on the operator still costs nothing.
                        #
                        # An interrupted turn lands here too, on the same non-terminal
                        # state: interrupt is meant to keep the session usable, so the
                        # confirmation that it landed rides in the topic. The topic is
                        # trustworthy where a summary would not be -- terminal_reason
                        # is the CLI reporting what it did, not an inference about
                        # what the agent said.
                        topic = (
                            INTERRUPTED_TOPIC
                            if message.terminal_reason in ("aborted_streaming", "aborted_tools")
                            else AWAITING_TOPIC
                        )
                        self.bridge.emit(
                            StateChanged(self.node_id, AgentState.AWAITING_INPUT, topic=topic)
                        )
                    if isinstance(message, ResultMessage):
                        # The turn is over, including the drain above for any
                        # sub-agent still reporting, so nothing admitted during it is
                        # still on its way to starting.
                        self._forget_pending_spawns()
                    if going is not None:
                        # The turn it waited on has ended, however it ended.
                        await self._deliver(going)
                    if time.monotonic() - last_poll > CONTEXT_POLL_S:
                        await self._poll_context()
                        last_poll = time.monotonic()

                # A resumed session that got all the way here without the CLI ever
                # naming an id was never confirmed to be the session it claims to be.
                # Reported as a failure rather than DONE: "we could not check" and
                # "we checked and it was fine" are different answers, and only one of
                # them justifies a row the operator will trust as continued work.
                if self.resume is not None and not self._identity_confirmed:
                    raise SessionIdentityError(
                        f"resumed {self.resume} but the CLI never reported a session "
                        "id, so there is nothing confirming this is that conversation"
                    )

                # Only reached if the CLI closed the stream on us -- which is one of
                # the things it does after an error result.
                #
                # A standing failure is *re-asserted*, not merely left alone. Between
                # the error and here, any StateChanged for this node moves the record
                # off FAILED: the store's arm guards on `rec.pending` and not on
                # terminality, and `_rate_limit` and `_assistant` both emit one for
                # the root. Emitting nothing here would leave a session whose
                # subprocess is gone reading as rate-limited or thinking -- no
                # obligation, no error text, and `any_active` never settling.
                #
                # The stream ending is the operator's close when the operator
                # asked for one (``teardown_requested``), and then DONE wins over
                # a standing failure, as the cancellation arm below rules: a
                # close whose cancel the SDK absorbed ends the stream here, and
                # must read as the close to the card and to every linked lead.
                # The SDK raises on a non-zero exit, so what reaches here
                # unasked is a process that exited cleanly with nobody closing
                # it: DONE would tell the card and every linked lead that the
                # operator ended a run nobody ended.
                failure = None if self.teardown_requested else self._failure
                if failure is None and not self.teardown_requested:
                    LOG.error("agent", _UNASKED_EXIT)
                    failure = AgentFinished(
                        self.node_id, AgentState.FAILED, time.monotonic(), error=_UNASKED_EXIT
                    )
                self._settle_subagents_at_run_end(
                    "the session stream closed while it was running",
                    session_failed=failure is not None,
                )
                if failure is not None:
                    self.bridge.emit(failure)
                else:
                    self.bridge.emit(
                        AgentFinished(
                            self.node_id,
                            AgentState.DONE,
                            time.monotonic(),
                            handed_over=self.handed_over,
                        )
                    )
        except asyncio.CancelledError:
            # Cancellation is not by itself evidence of anything. `SessionPool.close`
            # and `SessionPool.shutdown` both say so first; `Bridge.stop`'s loop
            # thread cancels every remaining task whether or not the pool was asked,
            # and the SDK's anyio task groups make a transport teardown surfacing
            # here plausible as well.
            #
            # An asked-for teardown is DONE, and closing one session and quitting the
            # application are the same statement for a session: the operator ended
            # it. DONE deliberately wins over a standing FAILED there -- ending a
            # session *is* the dismissal, and leaving FAILED would keep a dismissed
            # session in the "needs you" list with nothing left to act on.
            #
            # A cancel nobody asked for ended a live session without being asked to,
            # which is a failure and is reported as one. Reporting it as DONE would
            # be the same silent loss of a failure signal this arm's neighbour exists
            # to prevent; reporting nothing would leave the record wherever its last
            # StateChanged put it, which is that neighbour's own defect.
            self._settle_subagents_at_run_end(
                "its session was cancelled without being closed", session_failed=True
            )
            if self.teardown_requested:
                self.bridge.emit(
                    AgentFinished(
                        self.node_id,
                        AgentState.DONE,
                        time.monotonic(),
                        handed_over=self.handed_over,
                    )
                )
            elif self._failure is not None:
                self.bridge.emit(self._failure)
            else:
                self.bridge.emit(
                    AgentFinished(
                        self.node_id,
                        AgentState.FAILED,
                        time.monotonic(),
                        error="the session was cancelled without being closed",
                    )
                )
            raise
        except Exception as exc:
            # The session dying must not take the asyncio thread with it: other
            # agents keep running and the UI has to be told why this one stopped.
            why = death_reason(exc)
            LOG.error("agent", why)
            self.transcript.append(SegmentKind.ERROR, f"\n{why}\n")
            self._settle_subagents_at_run_end(f"its session died: {why}", session_failed=True)
            if self.teardown_requested:
                # Raised on the way out of a teardown somebody asked for: the
                # client's exit under the cancel, or the identity check of a
                # resume torn down before the CLI named its session. The end is
                # the close or the hand-over, as the cancellation arm rules, and
                # never a failure told to every linked lead.
                self.bridge.emit(
                    AgentFinished(
                        self.node_id,
                        AgentState.DONE,
                        time.monotonic(),
                        handed_over=self.handed_over,
                    )
                )
            else:
                self.bridge.emit(
                    AgentFinished(self.node_id, AgentState.FAILED, time.monotonic(), error=why)
                )
        finally:
            # The client's context has exited, so the process is gone and there
            # is no running level left to raise: the object of an ended session
            # is moved as one that never ran. First, so nothing below that
            # raises can leave the mark standing on a session with no process.
            with self._rung_fixing:
                self._rung_fixed = False
            # Cleared before the drains and the await below: a prompt sent from
            # here on is refused (``Sent.DROPPED``) and given back by its
            # sender, rather than held behind a result no stream will bring.
            self._client = None
            self._drop_held()
            self._give_back_unanswered()
            await self._finish_tagging()

    async def _read(self, client: ClaudeSDKClient) -> AsyncIterator[object]:
        """
        ``run``'s read of the stream: every message, and after each, any the
        sub-agent drain read and left for it (``_carried``), in the order read.
        """
        async for message in client.receive_messages():
            yield message
            while self._carried:
                yield self._carried.popleft()

    def _say_started(self) -> None:
        """
        Tell whoever asked (``on_started``) that this run's opening text was
        handed to the CLI.

        Whatever the callback raises is logged and goes no further: it is the
        caller's bookkeeping, and the session it is about is running.
        """
        told = self.on_started
        if told is None:
            return
        try:
            told()
        except Exception as exc:  # noqa: BLE001 - the run is worth more than its bookkeeping
            LOG.error("agent", f"on_started raised: {type(exc).__name__}: {exc}")

    async def send(
        self,
        text: str,
        on_handed: Callable[[], None] | None = None,
        *,
        give_back: bool = True,
    ) -> Sent:
        """
        Send a prompt on the live session. The opening text uses this too.

        ``Sent.HANDED`` when the text was handed to a connected client,
        ``Sent.DROPPED`` when there was none to hand it to: a session that has
        not connected, or whose run is over. ``HANDED`` says the client took it,
        and not that the model has read it.

        ``on_handed`` is called once the client has taken the text, and only
        then: before this returns ``HANDED``, at the release of one ``HELD``,
        and never for one dropped or still held when the run ends. Whatever it
        raises is logged and goes no further, as ``on_started``'s is.

        Safe to call while the message loop is iterating: query() writes to the
        subprocess's stdin while the loop reads its stdout, so the two do not
        contend. This is the whole point of holding a connected client rather than
        a one-shot query.

        **The session is said to be reading the message once the client has
        taken it, and not before.** For the opening text this is the first
        thing that moves the root off SPAWNING -- nothing is read from the CLI
        until ``run`` enters its loop, which is after this returns -- and a root
        leaving SPAWNING is what the shell takes as a run having reached the
        CLI: it is what lets a session's file be created (``fleetsync``). Said
        ahead of the hand-over, a ``query`` that raised would leave a file for a
        run that was never given its text.

        **The prompt's line is written here, before anything is handed over,
        and carries its receipt** (``Transcript.mark_prompt``, ``Receipt``):
        queued while the outbox holds it (``Outbox``: a notice of pptmstr's may
        still be in the CLI's queue), handed between turns, or handed during a
        running turn and then joined to it or run as its own (rule D), and
        answered by the result of the turn of its own. A prompt not delivered
        -- still held when the run ends, handed and never answered before it
        ends, or whose ``query`` raised -- is marked so and, with
        ``give_back``, its text is put on the transcript for the compose box
        (``Transcript.given_back``). A ``query`` that raised withdraws the turn
        the line opened or joined (``Transcript.withdraw_prompt``) and
        raises as before.

        **A ``DROPPED`` prompt has no line**, and is given back by the caller
        from this answer (``app._send``): there was no run to write it in.
        """
        if self._client is None:
            LOG.warn("agent", "cannot send: session is not connected")
            return Sent.DROPPED
        line = self.transcript.append(SegmentKind.SYSTEM, f"\n> {text}\n")
        prompt = _Prompt(text, line, give_back)
        return await self._offer(
            _Held(Author.OPERATOR, lambda: self._send_now(prompt), text, on_handed, prompt)
        )

    async def _offer(self, prompt: _Held) -> Sent:
        """
        Hand ``prompt`` over now if the outbox lets it go, or hold it for the
        result that does.
        """
        if self._outbox.admit(prompt.author, prompt):
            return await self._deliver(prompt)
        LOG.info("agent", f"{prompt.author.value} prompt held until the CLI's queue is clear")
        self._outbox.hold(prompt)
        if prompt.prompt is not None:
            prompt.prompt.held = True
            self.transcript.hold_prompt(prompt.prompt.line)
            self.transcript.mark_prompt(prompt.prompt.line, Receipt.QUEUED)
        return Sent.HELD

    async def _deliver(self, prompt: _Held) -> Sent:
        """
        Hand ``prompt`` to the client, and tell its ``on_handed`` if the client
        took it. Every hand-over goes through here, held or not, so no path
        hands a prompt over without telling.

        A prompt the client did not take owes no result (``Outbox.uncount``).
        One whose hand-over raised lets go what was held behind it if nothing
        else is owed, and that goes before the raise carries on: no result will
        come to let it go. Not on a cancel, which is the run ending, and the
        run's end gives back what is still held (``_drop_held``).
        """
        try:
            took = await prompt.deliver()
        except BaseException as exc:
            freed = self._outbox.uncount(prompt, release=isinstance(exc, Exception))
            if freed is not None:
                await self._deliver_freed(freed)
            raise
        if not took:
            self._outbox.uncount(prompt, release=False)
            return Sent.DROPPED
        told = prompt.on_handed
        if told is not None:
            try:
                told()
            except Exception as exc:  # noqa: BLE001 - the prompt went; its bookkeeping did not
                LOG.error("agent", f"on_handed raised: {type(exc).__name__}: {exc}")
        return Sent.HANDED

    async def _deliver_freed(self, freed: _Held) -> None:
        """
        Hand over a prompt another's failed hand-over let go (``_deliver``).
        Nobody waits on it to hear that its own hand-over raised: its line, if
        it has one, already says so, so the raise is logged and goes no further.
        """
        try:
            await self._deliver(freed)
        except Exception as exc:  # noqa: BLE001 - the raise that freed it is the one to carry
            LOG.error("agent", f"a held prompt let go raised too: {type(exc).__name__}: {exc}")

    def _observe(self, message: object) -> _Held | None:
        """
        Read one message for the prompts, then the outbox lets go whatever it
        releases (``Outbox.observe``), which the caller hands over:

        - A root tool result: every prompt handed during the turn has joined
          it (rule D, ``Outbox``), and reads so.
        - The root's model going on: noted on every prompt that joined.
        - A result settles the operator prompts it covers (``_answered``).
        - A turn's first message opens, in the transcript, the turn that the
          prompts and notices left over by the last result run as.
        """
        if _a_root_tool_result(message):
            for prompt in self._unanswered:
                if not prompt.tool_result:
                    prompt.tool_result = True
                    if not prompt.alone:
                        self._mark(prompt, Receipt.JOINED)
            self._mid_turn_notices.clear()
        elif _the_model_went_on(message):
            for prompt in self._unanswered:
                prompt.went_on = prompt.went_on or prompt.tool_result
        if isinstance(message, ResultMessage):
            self._answered(message)
        elif _of_a_root_turn(message) and not self._outbox.under_way:
            for line in self._runs_next:
                self.transcript.hand_prompt(line)
            self._runs_next.clear()
        return self._outbox.observe(message)

    def _answered(self, result: ResultMessage) -> None:
        """
        A result came back, of any origin: the turn in progress is over. It
        covers the operator prompts that were in that turn, and only those:

        - One handed between turns opened a turn of its own, and a result of
          ours (``_answers_a_prompt``) is that turn's. A result the CLI's own
          injected turn produced is not, unless a tool result followed the
          prompt's hand-over, which put it in that turn.
        - One handed during the turn joined it only if a tool result followed
          the hand-over (rule D, ``Outbox``), and was taken in only if the
          root's model then said something (``_Prompt.went_on``). Joined and
          not taken in, or in a turn cut short, it is set aside: nothing later
          is about it, and the run's end gives it back (``_uncovered``).
          Not joined, it runs next as a turn of its own: from here on it is
          one handed between turns, and reads handed, not joined.

        Notices handed during the turn and not joined to it run next as well,
        which the transcript is told (``_runs_next``).

        A covered prompt that opened its own turn is answered by a good result
        of ours, unless the operator cut the turn short, when it stays handed.
        A covered joined prompt keeps its receipt: the turn ending says nothing
        about whether the model acted on it.

        A failed result answers nothing. What it covers is held aside
        (``_failed``), given back if the run ends behind it, as it usually does,
        and left handed by the next good result, which says the session carried
        on past the failure. A later result is never about it.
        """
        ours = _answers_a_prompt(result)
        cut = _aborted(result)
        covered: list[_Prompt] = []
        left: list[_Prompt] = []
        for prompt in self._unanswered:
            if prompt.alone:
                if ours or prompt.tool_result:
                    covered.append(prompt)
                else:
                    left.append(prompt)
            elif prompt.went_on:
                covered.append(prompt)
            elif prompt.tool_result or cut:
                self._uncovered.append(prompt)
            else:
                prompt.alone = True
                self._mark(prompt, Receipt.HANDED)
                self._run_next(prompt.line)
                left.append(prompt)
        self._unanswered = left
        if not cut:
            for line in self._mid_turn_notices:
                self._run_next(line)
        self._mid_turn_notices.clear()
        if result.is_error:
            self._failed.extend(covered)
            return
        self._failed.clear()
        for prompt in covered:
            if not prompt.alone:
                continue
            if not ours:
                self._mark(prompt, Receipt.JOINED)
            elif not cut:
                self._mark(prompt, Receipt.ANSWERED)

    def _run_next(self, line: int) -> None:
        """
        The prompt or notice whose line ends at ``line`` runs next, as a turn of
        its own: out of the turn now ending, and into the one that opens at the
        next turn's first message (``_observe``).
        """
        self.transcript.hold_prompt(line)
        self._runs_next.append(line)

    def _mark(self, prompt: _Prompt, status: Receipt) -> None:
        """
        ``prompt``'s receipt is ``status``: kept on the prompt, and on its line
        once the client has taken it (``_send_now``), which writes it then.
        """
        prompt.receipt = status
        if prompt.handed:
            self.transcript.mark_prompt(prompt.line, status)

    def _undelivered(self, prompt: _Prompt, status: Receipt, why: str = "") -> None:
        """Mark ``prompt`` not delivered, and give its text back if it goes back."""
        self.transcript.mark_prompt(
            prompt.line, status, why, give_back=prompt.text if prompt.give_back else None
        )

    def _drop_held(self) -> None:
        """
        The run is over with prompts still held: none of them will go, and no
        ``on_handed`` of theirs is called. An operator's opens no turn, says so
        under its line and is marked not sent.
        """
        while self._outbox.held:
            held = self._outbox.held.popleft()
            prompt = held.prompt
            if prompt is None:
                LOG.warn("agent", "a notice of pptmstr's was held and never sent")
                continue
            self.transcript.withdraw_prompt(prompt.line)
            self.transcript.append(SegmentKind.ERROR, f"not sent: {_ENDED_WAITING}\n")
            self._undelivered(prompt, Receipt.NOT_SENT, _ENDED_WAITING)

    def _give_back_unanswered(self) -> None:
        """
        The run is over with operator prompts handed that no good result
        covered (``_answered``). One that runs as a turn of its own opened a
        turn that never ended well, or never opened one. One handed during a
        running turn may have been read beside a tool result or not, and
        pptmstr cannot tell which. Neither is known delivered.
        """
        for prompt in (*self._failed, *self._uncovered, *self._unanswered):
            self._undelivered(prompt, Receipt.UNANSWERED if prompt.alone else Receipt.UNCONFIRMED)
        self._failed.clear()
        self._uncovered.clear()
        self._unanswered.clear()

    async def _send_now(self, prompt: _Prompt) -> bool:
        """
        ``send``'s hand-over, once the outbox has let it go.

        The prompt is among those a result settles (``_unanswered``) from before
        the ``query``, so a result read while the client takes it is settled
        with it as the outbox counted it. Its receipt is written once the client
        has taken it, as it then stands.
        """
        client = self._client
        if client is None:
            LOG.warn("agent", "cannot send: session is not connected")
            self.transcript.withdraw_prompt(prompt.line)
            self._undelivered(prompt, Receipt.NOT_SENT, "the session is not connected")
            return False
        if prompt.held:
            self.transcript.hand_prompt(prompt.line)
        prompt.receipt = Receipt.HANDED if prompt.alone else Receipt.MID_TURN
        self._unanswered.append(prompt)
        try:
            await client.query(prompt.text)
        except BaseException as exc:
            # The line opened a turn, or joined one, that no result will answer for it.
            self._unanswered = [p for p in self._unanswered if p is not prompt]
            self._uncovered = [p for p in self._uncovered if p is not prompt]
            if prompt.line in self._runs_next:
                self._runs_next.remove(prompt.line)
            why = f"{type(exc).__name__}: {exc}"
            self.transcript.withdraw_prompt(prompt.line)
            self.transcript.append(SegmentKind.ERROR, f"not sent: {why}\n")
            self._undelivered(prompt, Receipt.NOT_SENT, why)
            raise
        prompt.handed = True
        self.transcript.mark_prompt(prompt.line, prompt.receipt)
        self.bridge.emit(
            StateChanged(
                self.node_id, AgentState.THINKING, topic="reading your message", prompted=True
            )
        )
        return True

    async def wake(self, text: str) -> bool:
        """
        Send the session a message of pptmstr's own (``waketext.wake_message``): that
        something it was waiting for has arrived. True when a connected client
        took it, False when there was none, and then nothing is written.

        **Never the operator's prompt.** The line is ``SegmentKind.NOTICE``, not
        ``SYSTEM``, so every reader of the transcript tells the two apart by what
        wrote the line and not by what it says, and nothing here is noted as the
        last thing the operator sent (``fleetsync.sent`` is ``app._send``'s).

        Written after the client took it and not before: a line opens a turn
        (``Transcript._prompt_locked``), and one for a query that raised would
        open a turn no result ever ends. ``send`` writes the operator's prompt
        first, so it stays in the log, and withdraws its turn on a raise. One the
        outbox holds (``Outbox``) is written when it goes.
        """
        if self._client is None:
            LOG.warn("agent", "no wake sent: session is not connected")
            return False
        sent = await self._offer(_Held(Author.PPTMSTR, lambda: self._wake_now(text), None))
        return sent is not Sent.DROPPED

    async def _wake_now(self, text: str) -> bool:
        client = self._client
        if client is None:
            LOG.warn("agent", "no wake sent: session is not connected")
            return False
        await client.query(text)
        self._noted_mid_turn(self.transcript.append(SegmentKind.NOTICE, f"\n{text}\n"))
        self.bridge.emit(
            StateChanged(
                self.node_id,
                AgentState.THINKING,
                topic="reading a notice from pptmstr",
                prompted=True,
            )
        )
        return True

    async def notify(self, text: str) -> bool:
        """
        Send the session a notice of pptmstr's own -- what changed about the
        gate or the sandbox it runs under (``mode_change_notice``) -- and leave
        its displayed state alone. True when a connected client took it.

        ``wake``'s line kind (``SegmentKind.NOTICE``, never the operator's
        prompt) and none of its ``StateChanged``: a notice is not something the
        session was waiting for, and saying it is "reading a notice" would move
        a card out of its starting state before its opening text was sent, or
        take an idle one out of what it was waiting on. Whatever the session
        does in answer moves its state as any turn does. Held and written as
        ``wake``'s is.
        """
        if self._client is None:
            LOG.warn("agent", "no notice sent: session is not connected")
            return False
        sent = await self._offer(_Held(Author.PPTMSTR, lambda: self._notify_now(text), None))
        return sent is not Sent.DROPPED

    async def _notify_now(self, text: str) -> bool:
        client = self._client
        if client is None:
            LOG.warn("agent", "no notice sent: session is not connected")
            return False
        await client.query(text)
        self._noted_mid_turn(self.transcript.append(SegmentKind.NOTICE, f"\n{text}\n"))
        return True

    def _noted_mid_turn(self, line: int) -> None:
        """
        A notice's line, written once the client took it. One handed during the
        turn under way may yet run as its own turn (rule D), which the turn's
        result settles (``_answered``).
        """
        if self._outbox.under_way:
            self._mid_turn_notices.append(line)

    def _ask_to_tell(self) -> None:
        """
        From ``set_policy``, on the UI thread: have the asyncio thread tell the
        session its gate moved, once for however many moves land before it does.
        Nothing is asked before ``run`` has a loop: the prompt it builds then
        describes the rung as it is.
        """
        loop = self._loop
        if loop is None or self._tell_asked or loop.is_closed():
            return
        self._tell_asked = True
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._tell_policy()))

    async def _tell_policy(self) -> None:
        """
        Tell a running session that the operator moved its gate since it was
        last told (``mode_change_notice`` with ``live``): once per move, and one
        notice for moves that land together. A move undone before the tell
        tells nothing. A session not connected is told nothing now, and the
        rung it was last told stays, so the next tell compares against it.
        """
        self._tell_asked = False
        told = self._policy_told
        if told is None or self._client is None or told is self.policy:
            return
        region = self._write_region() if self.contained else None
        notice = mode_change_notice(
            LastRan(told, self.contained, region),
            self.policy,
            self.contained,
            region,
            live=True,
        )
        if notice is not None and await self.notify(notice):
            self._policy_told = self.policy

    def _sync_subagent_map(self, translator: Translator) -> None:
        """
        Republish what the translator needs to attribute a sub-agent's messages: the
        tool_use_id -> node join for progress, and the node -> Transcript join that
        keeps its words out of the root's buffer.

        Both are rebuilt from the session's tables on every message rather than
        pushed from the hook, because the hook runs on the CLI's callback and the
        translator is only ever touched from the message loop.
        """
        translator.subagent_by_tool_use = {
            tool_use_id: (self.session_id, agent_id)
            for agent_id, tool_use_id in self._spawn_tool_use.items()
        }
        translator.subagent_transcripts = {
            (self.session_id, agent_id): transcript
            for agent_id, transcript in self._subagent_transcripts.items()
        }

    def _take(self, message: object, translator: Translator) -> list[Intent]:
        """
        Every per-message step a CLI message is owed, then its intents, for the
        caller to emit. Both read loops -- ``run``'s and the sub-agent drain in
        ``_await_subagents`` -- take each message through here, so a message is
        handled the same whichever loop happens to read it.

        All of it is owed in the drain as well. The drain releases held prompts,
        and the CLI sends an ``init`` frame before every turn
        (notes/2026-10-16-does-the-cli-start-turns-unprompted.md), so a fresh turn
        of the root's -- its ``init`` frame and its ``ResultMessage`` -- can arrive
        there: the identity check must see that
        result's session id, and the briefing floor and the connectors' first
        reading are read off that ``init`` frame as they are in ``run``.

        Synchronous, and the identity check first: it runs before anything is
        attributed to a node, because the whole question is whether this
        session's NodeId names the session the CLI is actually running, and a
        read loop here is the only thing servicing the approval gate and every
        hook callback for this session.
        """
        self._check_identity(message)
        self._note_briefing_floor(message)
        self._note_connectors_init(message)
        self._sync_subagent_map(translator)
        # Ahead of the translator, which takes each result's tool name out of its
        # map as it handles it (``_connector_outcomes``), so a connector call is
        # counted here or never.
        self._connector_outcomes(message, translator)
        return translator.handle(message)

    def _emit_taken(self, message: object, translator: Translator) -> None:
        """
        Take ``message`` (``_take``), emit its intents, and keep the root's
        standing failure (``_failure``) in step with it. Both read loops call
        this, so a root turn that fails is held the same whichever loop reads
        its result -- the drain releases held prompts, so a root turn can start
        and end inside it.
        """
        for intent in self._take(message, translator):
            if (
                isinstance(intent, AgentFinished)
                and intent.node_id == self.node_id
                and intent.state is AgentState.FAILED
            ):
                # Held, not just noted: re-asserting the failure later needs the
                # error text, and this is the only object that has it.
                # Re-emitting the same frozen intent also keeps ended_at at the
                # moment the session actually died rather than moving it to
                # whenever the stream happened to close.
                self._failure = intent
            self.bridge.emit(intent)
        if isinstance(message, ResultMessage):
            # A completed turn is the first moment the session's file is certain
            # to be on disk, which is what `tag_session` needs.
            self._start_tagging()
            if not message.is_error:
                # A good turn clears the standing failure. Read per result rather
                # than latched: a session that errored and then answered is an
                # ordinary session again.
                self._failure = None

    def _say_supervising(self) -> None:
        """
        The lead's own turn is over and its workers are not.

        Said rather than left on whatever the last assistant message set,
        because THINKING is what that leaves behind and THINKING is also what a
        lead mid-turn looks like -- one state for two situations the operator has
        to act on differently.
        """
        self.bridge.emit(
            StateChanged(self.node_id, AgentState.SUPERVISING, topic=SUPERVISING_TOPIC)
        )

    async def _await_subagents(self, client: ClaudeSDKClient, translator: Translator) -> bool:
        """
        Keep reading after the parent's result while sub-agents are still running.
        True when the stream ended here, which tells ``run`` not to read again.

        The read is on one channel and the thing being waited for arrives on another,
        which is what this loop has to keep straight. Sub-agent completion is the
        SubagentStop *hook*, so `_live_subagents` empties underneath a read that may
        never produce a single message; the stream carries the sub-agents' assistant
        messages, which is transcript content rather than the exit condition.

        So the timeout is a poll tick and not a verdict. Waking with everything still
        live means only that nothing was said, and silence on the stream is not
        evidence of death: a sub-agent's tool calls announce themselves through the
        gate, not here. `_settle_silent_subagents` owns the judgement, per agent.

        A stream that *ends* is different in kind from one that is quiet, and it is the
        one case where nothing further can arrive for anybody -- so the drain stops
        rather than continuing to poll a closed transport. That holds across both
        channels, not just this one: the SDK reads the transport in a single task
        that dispatches control frames to the hook callbacks and puts only the
        remainder on this stream, and the end of this stream is emitted by that task's
        own teardown. So there is no state in which this read has ended and a
        SubagentStop can still arrive.

        The workers still live then are left for ``run``'s stream-close arm to end
        (``_settle_subagents_at_run_end``), and ``run`` goes there without reading
        again. One place ends them, so they end the same whichever loop saw the
        close: CANCELLED with a root that ends FAILED, FAILED with one that ends
        DONE. And ``run``'s own end does not rest on a second ``receive_messages()``
        seeing an end this one already took. The SDK in use (0.2.167) closes the
        send side right behind its single end marker, so a later read does end,
        but that is the SDK's internals and not its contract, and ``run``'s
        post-turn steps (the context poll, a held prompt's hand-over) would
        otherwise each be tried on a process that is gone.

        Which is exactly why the read may not be *destroyed* to poll it. What
        `receive_messages()` returns is an async generator, so cancelling `__anext__`
        -- which is what a timeout wrapped around the await does -- terminates its
        frame for good, and every later `__anext__` then raises StopAsyncIteration at
        once from a transport that is still wide open. The pending read is therefore
        held across ticks and the tick only inspects it.
        """
        stream = client.receive_messages()
        pending = asyncio.ensure_future(stream.__anext__())
        try:
            while self._live_subagents:
                # wait(), not wait_for(): it reports a timeout by leaving the task
                # pending rather than cancelling it, which is the whole reason the read
                # survives a quiet tick.
                done, _ = await asyncio.wait({pending}, timeout=SUBAGENT_POLL_S)
                if not done:
                    self._settle_silent_subagents()
                    continue
                try:
                    message = pending.result()
                except StopAsyncIteration:
                    return True
                pending = asyncio.ensure_future(stream.__anext__())
                # Ahead of the translator, as in ``run``'s loop.
                going = self._observe(message)
                self._emit_taken(message, translator)
                if isinstance(message, ResultMessage):
                    # A root turn released below has ended, and its result gets
                    # what ``run``'s loop gives one, but for the drain, the context
                    # poll and AWAITING_INPUT: this is that drain, and ``run`` does
                    # both once it returns -- AWAITING_INPUT only if no failure
                    # read here stands.
                    if self._failure is None and self._live_subagents:
                        self._say_supervising()
                    self._forget_pending_spawns()
                # The root takes prompts while its workers run, and their turns'
                # results let held prompts go as the main loop's do, once the
                # ended turn's state is said.
                if going is not None:
                    await self._deliver(going)
                # Also here, and not only on the tick. The tick fires when the stream is
                # quiet, so a loop that judged nowhere else would stop judging exactly when
                # a sibling started talking -- one chatty sub-agent would keep a dead one
                # alive for as long as it kept the stream busy.
                self._settle_silent_subagents()
            return False
        finally:
            # The generator draws on the same single-consumer stream as the session's
            # main read loop, which resumes the moment this returns, and each message
            # goes to exactly one receiver. A read left in flight would take that
            # loop's next message.
            pending.cancel()
            # Waited for rather than awaited. An exception the abandoned read ended
            # with is discarded (a message it read is not; see below): on the
            # closed-stream path it is already finished carrying StopAsyncIteration,
            # and letting that escape a coroutine would surface as the session's
            # own failure. But
            # awaiting the read would raise its CancelledError here, where it cannot
            # be told from a cancellation of this task. `SessionPool.close` cancels
            # a run once and cannot reach it again, and this is mid-run: a cancel
            # swallowed here with the read's leaves the session live, its slot
            # given up and its row unclosable, until `SessionPool.shutdown`
            # cancels it a second time at quit. `wait` raises nothing of the
            # read's, which leaves this task's own cancellation the only thing that
            # can come out of it.
            #
            # `_finish_tagging` does absorb a cancel delivered to it, and is not
            # this hazard: it is the last await in `run`, reached after the
            # session has said its own end, so the run returns instead of raising
            # and is over either way.
            try:
                await asyncio.wait({pending})
            except asyncio.CancelledError:
                # Cancelled while the read was still dying. The read is seen out
                # all the same, so it is not left unwinding on a stream the client
                # is about to close, and then the cancellation carries on.
                await asyncio.wait({pending})
                raise
            finally:
                if pending.done() and not pending.cancelled():
                    # Read, so that asyncio does not report it as never retrieved.
                    # A message it read before the cancel landed -- it completes
                    # while a held prompt is handed over above, and the workers
                    # finish meanwhile -- is the session's next message, and may
                    # be the result a held prompt waits for: ``run``'s loop takes
                    # it next (``_read``). An exception it ended with is dropped.
                    if pending.exception() is None:
                        self._carried.append(pending.result())

    def _settle_silent_subagents(self) -> None:
        """
        Settle the sub-agents that have individually gone quiet past the bound.

        Per agent, and measured against that agent's own last signal. Nothing about one
        sub-agent's silence is evidence about another's, so a session-wide timer would
        end the siblings of whichever agent happened to be thinking hardest.

        A call in flight is a veto rather than a factor, and it covers the whole call:
        raised when the gate admits it and lowered by the PostToolUse or
        PostToolUseFailure that ends it. From the moment the gate allows a tool to the
        moment it returns the agent is working and silent by construction -- an operator
        deciding, then a Bash or a WebFetch that takes as long as it takes -- and no
        clock can tell that from a dead one. The veto expires at SUBAGENT_CALL_VETO_S so
        that a closing hook which never arrives cannot pin an agent alive forever.

        An agent with no timestamp at all is settled rather than spared. Every live
        agent has one -- SubagentStart stamps it and `_settle_subagent` removes both
        together -- so this branch is unreachable while that holds; if it ever stops
        holding, a missing clock must not read as a clock that never expires.
        """
        now = time.monotonic()
        for agent_id in list(self._live_subagents):
            if self._has_call_in_flight(agent_id, now):
                continue
            seen_at = self._subagent_seen_at.get(agent_id)
            if seen_at is None:
                self._settle_subagent(agent_id, "no liveness record was kept for it", now)
            elif now - seen_at > SUBAGENT_SILENCE_S:
                self._settle_subagent(agent_id, f"no sign of life for {SUBAGENT_SILENCE_S:g}s", now)

    def _settle_subagents_at_run_end(self, reason: str, *, session_failed: bool = False) -> None:
        """
        End every sub-agent that has not stopped, because the run they belong to
        is over. Called on each path out of ``run``, ahead of the root's own end.

        A sub-agent is a task inside this session's CLI process, so none outlives
        the run, and nothing else says so: a run that is cancelled, raises or
        loses its stream gets no SubagentStop for the workers it had, and that
        includes a stream lost inside ``_await_subagents``, which leaves its
        workers to this rather than ending them itself. A record left live
        holds the render loop awake and reads as an agent at work to everything
        that asks -- the fleet, a decision's asker, and the lead of the session's
        next run, which may give back a claim only when its holder's record has
        ended (``Snapshot.of_earlier_run``).

        That is the ones still live and the ones in ``_given_up``, whose records
        may have gone back to running since.

        A teardown somebody asked for is CANCELLED: the operator closed, relaunched
        or resumed over the session, which ended its workers with it, and FAILED
        would put one unacknowledged failure in the operator's queue per worker of
        a session they have just dismissed.

        ``session_failed`` says the root is about to be ended FAILED by the same
        path, and a sub-agent that was working until then is CANCELLED too, with
        ``reason`` kept as its error and ``ENDED_WITH_SESSION_TOPIC`` as what it
        was last doing. Nothing happened to it that did not happen to the session,
        the root's failure is the one row the operator is owed for that, and a
        second and third row for the same event each offer a retry of the same
        session. It is the caller's to say because only the caller knows how the
        root ends: a stream that closes with no failure standing, after the
        operator asked for the close, ends the root DONE, and then a worker cut
        off mid-task is the only record that anything went wrong.

        Any other end is FAILED -- with ``reason``, or, for one this session had
        already given up on, with the reason it was given up for. That one stopped
        on its own before the session did, so it keeps its own failure whatever
        the root does.

        Ahead of the root's end and not after it, so the store never holds a
        finished session with a worker still running, and so a successor's
        announce -- which the pool holds until this run's task has ended -- is
        stamped after every one of these.
        """
        now = time.monotonic()
        unstopped = {agent_id: reason for agent_id in self._live_subagents} | self._given_up
        for agent_id, why in unstopped.items():
            if self.teardown_requested:
                LOG.info("agent", f"sub-agent {agent_id} ended with its session")
                self._cancel_subagent(agent_id, now)
            elif session_failed and agent_id in self._live_subagents:
                LOG.info("agent", f"sub-agent {agent_id} ended with its session: {why}")
                node = (self.session_id, agent_id)
                self.bridge.emit(TopicChanged(node, ENDED_WITH_SESSION_TOPIC))
                self.bridge.emit(AgentFinished(node, AgentState.CANCELLED, now, error=why))
                self._forget_subagent_liveness(agent_id)
            else:
                self._settle_subagent(agent_id, why, now)
        self._given_up.clear()

    def _cancel_subagent(self, agent_id: str, ended_at: float | None = None) -> None:
        """
        End one sub-agent CANCELLED, because somebody ended it rather than it
        finishing or going quiet: the session's teardown, or a stop by the lead.
        """
        self.bridge.emit(
            AgentFinished(
                (self.session_id, agent_id),
                AgentState.CANCELLED,
                time.monotonic() if ended_at is None else ended_at,
            )
        )
        self._forget_subagent_liveness(agent_id)

    def _forget_subagent_liveness(self, agent_id: str) -> None:
        self._live_subagents.discard(agent_id)
        self._subagent_seen_at.pop(agent_id, None)
        self._subagent_in_flight.pop(agent_id, None)

    def _settle_subagent(self, agent_id: str, reason: str, ended_at: float) -> None:
        """
        End one sub-agent that this session has given up on.

        FAILED because the honest statement is that it stopped reporting: CANCELLED
        would claim someone cancelled it and DONE would claim an answer arrived, and
        neither is known here.

        _seen_subagents is deliberately untouched -- a sub-agent that goes quiet can
        still be woken later, and that start is a resume, not a spawn.
        """
        LOG.warn("agent", f"sub-agent {agent_id} settled: {reason}")
        self.bridge.emit(
            AgentFinished(
                (self.session_id, agent_id),
                AgentState.FAILED,
                ended_at,
                error=reason,
            )
        )
        self._forget_subagent_liveness(agent_id)
        self._given_up[agent_id] = reason

    def _forget_pending_spawns(self) -> None:
        """
        Drop admitted spawns that never started, at the end of the parent's turn.

        A ledger entry is only ever consumed by a SubagentStart, which the CLI fires
        when it runs the tool the gate just allowed. One still here when the turn is
        over is owed to a call that will not start, and because the cap counts these
        it would take a slot away for the session's life -- the same permanently
        shrinking capacity `_settle_silent_subagents` exists to prevent.

        Clearing costs nothing a spawn wanted: a sub-agent that starts afterwards has
        no admitted call to match anyway, so it joins nothing either way, and the
        alternative is that it joins some *other* call's id.
        """
        self._pending_spawns.clear()
        self._nested_spawns.clear()
        self._root_starts.clear()

    async def _poll_context(self) -> None:
        """
        Polled, never pushed. Failures are logged and dropped -- a context reading is
        a nicety and must not end a session.
        """
        client = self._client
        if client is None:
            return
        try:
            usage = await client.get_context_usage()
        except Exception as exc:
            LOG.debug("context", f"poll failed: {type(exc).__name__}: {exc}")
            return
        # ContextUsageResponse is a TypedDict, which is a promise about the CLI's
        # output rather than a runtime guarantee -- read it defensively.
        self.bridge.emit(
            ContextPolled(self.node_id, _context_from(cast(Mapping[str, Any], usage), self.model))
        )

    async def reconnect_connector(self, name: str) -> str | None:
        """
        Ask the CLI to reconnect one of this session's admitted connectors
        (planning/2026-11-20-connectors-report-their-health.md, R8): the operator's
        lever on a connector that is not connected. None when the CLI took it, and
        otherwise why not.

        **Only a name in ``self.connectors`` is reconnected**, so this cannot reach the
        bus or any server the operator did not admit; it changes nothing about what
        is admitted. ``toggle_mcp_server`` is not exposed anywhere: disabling a
        connector mid-session is a containment decision, made in the settings. A
        status read follows, off the caller, so the card shows what came of it.
        """
        if name not in self._connector_names:
            return f"{name!r} is not a connector admitted to this session"
        client = self._client
        if client is None:
            return "the session is not running"
        try:
            await client.reconnect_mcp_server(name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            why = f"{type(exc).__name__}: {exc}"
            LOG.warn("connector", f"{name}: reconnect failed: {why}")
            self._read_connectors_soon()
            return _one_line(why)[:_CONNECTOR_ERROR_CHARS]
        LOG.info("connector", f"{name}: reconnect asked")
        self._read_connectors_soon()
        return None

    async def interrupt(self) -> None:
        """Stop work without ending the session (design §9: the recoverable lever)."""
        client = self._client
        if client is not None:
            await client.interrupt()


def connector_readings(
    names: Collection[str], servers: object, at: float
) -> tuple[ConnectorReading, ...]:
    """
    The readings of the admitted connectors among ``servers`` -- ``mcpServers`` of a
    ``get_mcp_status`` or ``mcp_servers`` of an ``init`` frame, each ``{name,
    status, error?}`` -- at ``at``. Read defensively: the shapes are TypedDicts, a
    promise about the CLI and not a check. A server not admitted -- the bus -- is
    not a connector and is left out (R2); a connector the answer does not name is
    the store's to mark unknown (``model.connectors_polled``).
    """
    if not isinstance(servers, list):
        return ()
    out: list[ConnectorReading] = []
    for server in servers:
        if not isinstance(server, Mapping):
            continue
        name = server.get("name")
        if not isinstance(name, str) or name not in names:
            continue
        status = server.get("status")
        error = server.get("error")
        out.append(
            ConnectorReading(
                name,
                status if isinstance(status, str) and status else None,
                _one_line(error)[:_CONNECTOR_ERROR_CHARS] if isinstance(error, str) else None,
                at,
            )
        )
    return tuple(out)


def _result_error(content: object) -> str:
    """A tool result's error as one line: its text, or what kind of thing it was."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = " ".join(str(part.get("text", "")) for part in content if isinstance(part, Mapping))
    else:
        text = ""
    return _one_line(text.strip() or "the tool reported an error")[:_CONNECTOR_ERROR_CHARS]


def frame_over_limit(exc: BaseException) -> bool:
    """
    Whether ``exc`` is the transport refusing a line longer than its limit.

    Told by type and not by the message. The transport raises
    ``CLIJSONDecodeError`` for two things: a line that is not JSON, whose cause is
    the ``json.JSONDecodeError`` from parsing it, and a line over
    ``max_buffer_size``, whose cause is a plain ``ValueError`` it builds itself.
    ``JSONDecodeError`` is a ``ValueError`` too, which is why it is excluded by
    name.
    """
    if not isinstance(exc, CLIJSONDecodeError):
        return False
    cause = exc.original_error
    return isinstance(cause, ValueError) and not isinstance(cause, json.JSONDecodeError)


def death_reason(exc: BaseException) -> str:
    """
    Why a session died, as its failure row and its transcript say it.

    The raw error is all that is known about most deaths. A line over the stream
    limit is the exception: the SDK words it as a JSON decoding failure, which is
    neither what happened nor anything the operator can act on, so what was too
    big and what to do about it come first and the raw error is kept after them.
    """
    raw = f"{type(exc).__name__}: {exc}"
    if not frame_over_limit(exc):
        return raw
    return (
        "one message from this session's CLI was larger than pptmstr's "
        f"{MAX_STREAM_FRAME // (1024 * 1024)} MB stream limit -- most often the result of an "
        "agent reading many PDF pages or images in one call; retrying will repeat it unless "
        f"the agent reads fewer at a time\n{raw}"
    )


def _context_from(usage: Mapping[str, Any], fallback_model: str) -> ContextSnapshot:
    def count(key: str) -> int:
        value = usage.get(key)
        return value if isinstance(value, int) else 0

    max_tokens = count("maxTokens")
    return ContextSnapshot(
        used_tokens=count("totalTokens"),
        max_tokens=max_tokens,
        raw_max_tokens=count("rawMaxTokens") or max_tokens,
        percentage=float(usage.get("percentage") or 0.0),
        auto_compact_enabled=bool(usage.get("isAutoCompactEnabled")),
        auto_compact_threshold=(
            count("autoCompactThreshold") if usage.get("autoCompactThreshold") else None
        ),
        model=str(usage.get("model") or fallback_model),
        polled_at=time.time(),
    )
