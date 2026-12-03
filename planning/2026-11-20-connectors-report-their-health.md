# Connectors report their health

**Dated:** 2026-11-20 · **Status:** design, not built; nothing boarded. Proposals (R) are the
builder's and not agreed until the operator reads them. · **Found by:** inventory item F5 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
from the retrospective's §7 item 11 (`~/Documents/pptmstr-coordinator-retrospective-2026-11.md`),
and the Outstanding list of
[`2026-09-27-containment-took-the-operators-mcp-tools-with-it.md`](archive/2026-09-27-containment-took-the-operators-mcp-tools-with-it.md).
· **Evidence:** HEAD `a28f951` plus the working tree of this round. The SDK facts are **read**
from the installed `claude_agent_sdk` 0.2.167 (bundled CLI 2.1.300, `_cli_version.py`), resolved
through this worktree's composite `.venv` to `~/Source/pptmstr/.venv`. pptmstr facts are **read**
from the tree. The retrospective's account of the outage is **relayed**, and is itself tagged
[lead] there: reported by a lead, not observed by its author. Nothing in this record was run.

## What was asked for, verbatim

The retrospective, §7 item 11: "**Connector status**: expose a health signal for external
connectors (Slack/ticketing outages lasted hours with no signal; the hands lead could only probe).
[lead]"

The operator, 2026-11-20 (`dq-9db2baeaa1e5`), on connector tools in unattended sessions: "Keep
refusing. That's the point of "hands" with coordinator linkages." So connector calls run in an
attended hands lead, park at the gate as every `mcp__` tool outside the bus does
(2026-09-27 §4), and nothing here marks a connector tool read-only.

## What the SDK can report (read)

Four calls on a connected `ClaudeSDKClient`, each a control request over the CLI's stdin, each
"only works with streaming mode" (`client.py`), which is the mode `driver.py` already runs in:

| Call | Wire subtype | What it gives |
|---|---|---|
| `get_mcp_status()` | `mcp_status` | `McpStatusResponse = {"mcpServers": [McpServerStatus, ...]}` |
| `reconnect_mcp_server(name)` | `mcp_reconnect` | `None`; raises if the reconnect fails |
| `toggle_mcp_server(name, enabled)` | `mcp_toggle` | `None`; disabling "removes its tools from the available tool set" |
| *(none)* — the `init` system frame | — | `SystemInitData.mcp_servers: list[SystemInitMcpServer]`, each `{name, status: str, source?}` |

`McpServerStatus` (`types.py`) is a `TypedDict`:

- `name: str`; `status: Literal["connected", "failed", "needs-auth", "pending", "disabled"]`.
- `error: NotRequired[str]` — documented "available when status is 'failed'".
- `serverInfo: NotRequired[{name, version}]` and `tools: NotRequired[list[McpToolInfo]]` — "when
  connected". `McpToolInfo.annotations` carries `readOnly`, `destructive`, `openWorld`.
- `config: NotRequired[McpServerStatusConfig]`, whose union includes
  `McpClaudeAIProxyServerConfig {type: "claudeai-proxy", url, id}` — the shape pptmstr passes for
  an admitted connector. `scope: NotRequired[str]`.

What the SDK does **not** give, established by reading every `subtype: Literal[...]` in
`types.py` and the routing in `_internal/query.py::_read_messages`:

- **No push.** There is no system message or control request from the CLI that announces a server
  changing state. The only unsolicited MCP status is the `init` frame, once per connection.
  Health is therefore polled or it is not known.
- **No timestamp, no history.** `error` is the error now, not when it began. "Failed since" is
  something pptmstr has to stamp itself, from the poll that first saw it.
- **Nothing about the service behind a connector.** `status` is the CLI's connection to the MCP
  server. A claude.ai connector whose upstream (Slack, the ticketing system) is down may well
  still report `connected` and fail every call. This record does not know which of the two the
  retrospective's outage was; the retrospective does not say. See O1.

Two mechanics that bear on the design, also read:

- `_send_control_request` defaults to a **60 s timeout** and raises a bare
  `Exception("Control request timeout: mcp_status")` on expiry; an error response raises
  `Exception(<error text>)`. A health read must catch broadly, as `_poll_context` already does.
- The reader task routes `control_response` frames independently of `receive_messages()`, and
  `_send_control_request` only writes to the transport and waits on an event. So a status read
  from a separate asyncio task does not need the message loop to advance. `mcp_status` is,
  however, missing from the SDK's own `SDKControlRequest` type union (`mcp_reconnect` and
  `mcp_toggle` are there): a typing gap, the same kind 2026-09-27 §5 records for
  `McpServerConfig`, which as of 0.2.167 still lacks the `claudeai-proxy` member, so that cast
  stays.

## What pptmstr does today (read)

- **Nothing reads health.** `get_mcp_status` appears in the tree only in `Session._mcp_servers`'
  docstring (`driver.py`). Confirmed: the relayed claim in F5 holds.
- **`scripts/verify_mcp_status.py` does not exist** — confirmed. The dangling instruction
  2026-09-27 Outstanding names is gone: `settings.McpConnector`'s docstring no longer tells the
  operator to run it, and says "Nothing in the tree checks an id". That Outstanding item is closed
  by the docstring; this record does not write the script (R7 measures instead).
- **The precedent is `_poll_context`.** `get_context_usage` is polled after the first send, after
  each `ResultMessage`, and when a message arrives more than `CONTEXT_POLL_S` (20 s) after the
  last poll. It is emitted as `ContextPolled`, reduced in `store/__init__.py`, and drawn in
  `ui/health.py`. Failures are logged and dropped. **It never polls a silent session**: the
  cadence check lives inside `async for message in client.receive_messages()`, so a session
  waiting on the operator is not re-read. That is right for context, which moves with turns. It
  is wrong for a connector, which goes down on its own clock, which is the whole complaint.
- **Admitted connectors go into every session**, attended or not (`Settings.admitted_connectors`,
  `Session.connectors`, `_mcp_servers`). Their tools are refused unattended and parked attended.
- **Health is per CLI process, not per agent.** Sub-agents run inside their lead's CLI and use its
  MCP connections. A status reading belongs to the root session.
- **Tool errors already pass through.** The translator sees each `ToolResultBlock` with
  `is_error` and the tool name it recorded for that `tool_use_id` (`driver.py`, the
  `_tool_names` lookup). `_post_tool_use` handles PostToolUse and PostToolUseFailure but reads
  only `agent_id` and `tool_use_id`, and only for sub-agents.

## Design

- **R1 — two signals, kept apart.** *Connection* is the CLI's word, from `get_mcp_status`:
  `connected | pending | needs-auth | failed | disabled`, plus `error`. *Calls* is what the
  connector's tools actually did: the last `mcp__<connector>__*` result, ok or error, with its
  time and the error text cut to one line. A connector can be connected with failing calls; that
  is the case the retrospective most likely describes, and folding the two into one light would
  show green through it. Neither is inferred from the other.

- **R2 — only admitted connectors, only in sessions that have them.** The bus (`pptmstr`, an
  `sdk` server) is not a connector and is not shown. A session with `connectors == ()` sends no
  `mcp_status` at all, so the common session pays nothing.

- **R3 — when it is read.** From the `init` frame's `mcp_servers` on connect (free; status only).
  Then `get_mcp_status` on its own asyncio task every `CONNECTOR_POLL_S = 60.0` for the session's
  life, independent of the message loop, so an idle hands lead is still re-read. Also once after
  any connector call ends in error, so the card catches a transport drop at the moment an agent
  hits it. Sixty seconds, not twenty: an outage that "lasted hours" is not missed at a minute, and
  each read is a round trip through the CLI that may reach the claude.ai proxy. A read that raises
  or times out is recorded as *unknown since T*, never as the last good value — a stale green is
  the failure this feature exists to remove.

- **R4 — what it is carried as.** A pure `ConnectorReading(name, connection, error, read_at)` and
  `ConnectorCall(name, ok, error, at)`, emitted as `ConnectorsPolled(node_id, readings, at)` and
  `ConnectorCallEnded(node_id, call)`, reduced in the store onto `AgentRecord.connectors`. The
  reducer, not the driver, stamps `down_since`: it keeps the earlier stamp while successive
  readings stay non-`connected`, and clears it on the first `connected`. This is the functional
  core's shape (STYLE.md) and puts the only interesting logic where a unit test reaches it.

- **R5 — where it is shown.**
  - *Session card (`ui/health.py`)*: one row per admitted connector, only on sessions that have
    any: name, connection word, "since" when not connected, and the last call's outcome. A
    connector failing either signal colours the row; the card's own state glyph does not change,
    because a session with a dead connector is not a failed session.
  - *Fleet row*: one small marker on a root session when any of its connectors is down, so the
    operator sees it without selecting the session. This is the "no signal for hours" fix.
  - *The park card for a connector call*: when the gate parks `mcp__<connector>__*`, it shows that
    connector's last reading beside the call. The operator is the one deciding to let the call run,
    and should know it is likely to fail.
  - *Settings*: the admitted list stays a list of what is admitted. Health is a property of a
    running session's connection, not of the admission, and is not shown there.

- **R6 — what an agent is told.**
  - A read-only bus tool, `read_connectors`, returns the session's **last reading** from the
    session object — connection, error, `down_since`, last call outcome, and the reading's age.
    It does not issue a live `mcp_status`: a bus call already arrives as an MCP control request
    from the CLI, and answering it by sending the CLI another control request is a nesting no
    probe here has watched (O2). The cached value is at most `CONNECTOR_POLL_S` old and says so.
    Being a read of pptmstr's own state it joins the bus reads in `gate/tools.py` and runs
    unattended, which is consistent with `dq-9db2baeaa1e5`: it touches no connector. It replaces
    probing — an agent asks pptmstr instead of spending a gated call to find out.
  - Nothing is pushed into an agent's turn. pptmstr has no channel into a running turn except a
    user message, and a health change mid-turn is not worth interrupting work for. The hands
    lead's briefing (F4's template) names `read_connectors` as the thing to call before a
    connector write and when a call fails; a coordinator learns of an outage from the hands lead
    over their link, as it learns everything else the hands lead holds.

- **R7 — measure before building on R3.** One probe script, `scripts/verify_mcp_status.py` —
  the name 2026-09-27 already gave it — drives a real session with the bus and one admitted
  connector and records: `get_mcp_status`'s actual payload for the bus and a `claudeai-proxy`
  server; whether it answers while a turn is in flight and while a gate decision is parked; what a
  connector whose id is wrong reports (the rotated-id case 2026-09-27 §6 leaves to the operator to
  notice); and whether the init frame's `status` strings match the `McpServerConnectionStatus`
  words. Every claim in this record about behaviour rather than types rests on that run.

- **R8 — the operator may reconnect; agents may not.** `reconnect_mcp_server(name)` is offered as
  a button on the card row of a non-`connected` connector. It changes nothing about what is
  admitted, so it does not reopen what `strict_mcp_config` closed. `toggle_mcp_server` is not
  exposed: disabling a connector mid-session is a containment decision and admission
  (settings) is where those are made. No agent tool reaches either.

## Open

- **O1 — which outage was it?** If the retrospective's Slack and ticketing outages were the
  upstream services, `get_mcp_status` reported `connected` throughout and only R1's *calls* signal
  would have shown anything. If they were the claude.ai proxy, *connection* would have. Neither is
  recorded. R1 builds both so the answer does not decide the design.
- **O2 — can a bus tool call `get_mcp_status` live?** Reasoned from source to be possible (the SDK
  spawns a task per incoming control request and the reader keeps routing), not measured. R6 avoids
  needing the answer; if R7 shows it is safe, a `fresh=true` argument could be added later.
- **O3 — does a `claudeai-proxy` server's `error` say anything an operator can act on?** Unknown
  until R7 has seen one. If it is generic, the card's text is "failed" and the operator's lever is
  R8 or re-admission.
- **O4 — connector calls made by a sub-agent.** The translator's `ToolResultBlock` path is assumed
  to see sub-agent results as well as the lead's; the build confirms which messages carry them
  before R1's *calls* signal claims to cover a team.

## Not doing

- **Read-only marking of connector tools**, or any change to how a connector call is gated
  (`dq-9db2baeaa1e5`).
- **A launch-time id check.** 2026-09-27 §6's reasoning stands; R3's first reading shows a bad
  id within a minute of launch, which is the cheap version of the same thing.
- **Health in unattended sessions' agents' hands beyond R6.** Their connector calls are refused
  whatever the health; the card still shows it for the operator.
- **Health for MCP servers other than admitted connectors.** `strict_mcp_config=True` means there
  are none besides the bus.

## Build plan

Each task names its files and the one property it must not break. Tasks 2–6 depend on 1 only for
the facts R7 records; 2 can start at once.

1. **Probe `mcp_status` against a live session (R7).** Files: `scripts/verify_mcp_status.py`;
   append findings to this record. Needs an operator-run command (network and a real connector).
   *Must not break:* the probe passes no MCP source but `mcp_servers` with `strict_mcp_config=True`
   — it must not load the operator's own MCP configuration.
2. **Readings as values, reduced (R1, R4).** Files: `pptmstr/model.py` (`ConnectorReading`,
   `ConnectorCall`, field on `AgentRecord`), `pptmstr/intents.py` (`ConnectorsPolled`,
   `ConnectorCallEnded`), `pptmstr/store/__init__.py`, `pptmstr/fleetsync.py` (the intent
   `case`), tests in `tests/test_store.py` or its successor. *Must not break:* a poll that failed
   never leaves the previous `connected` in place, and `down_since` is kept across consecutive
   failed readings.
3. **Poll on its own task (R2, R3).** Files: `pptmstr/driver.py` (`CONNECTOR_POLL_S`, a poll
   task started inside the `ClaudeSDKClient` block and cancelled with it, the init-frame read,
   the error-triggered read, `ConnectorCallEnded` from the translator's tool-result path),
   `pptmstr/fake_driver.py`, `tests/test_driver.py`. *Must not break:* the message loop is not
   awaited on by the poll, and a session with no connectors sends no `mcp_status`.
4. **Show it (R5).** Files: `pptmstr/ui/health.py`, `pptmstr/ui/fleet_view.py`, the park card's
   view (`pptmstr/ui/review.py` or wherever the gate's parked call is drawn — confirm), their
   tests. *Must not break:* a session with no admitted connectors draws exactly what it draws
   today.
5. **`read_connectors` (R6).** Files: `pptmstr/bus.py` (tool, schema, handler reading the session
   object), `pptmstr/gate/tools.py` (joins the bus reads), `pptmstr/templates.py` (hands lead
   briefing, with F4), `tests/test_bus.py`. *Must not break:* it issues no control request and
   touches no connector, so its unattended allowance cannot reach a connector.
6. **Reconnect lever (R8).** Files: `pptmstr/driver.py` (`reconnect_connector`), `pptmstr/ui/health.py`,
   `pptmstr/app.py` (the intent's dispatch). *Must not break:* only a name in
   `Session.connectors` can be reconnected, and nothing exposes `toggle_mcp_server`.

## R7 probe: written, not yet run (2026-11-20, task conn-1)

`scripts/verify_mcp_status.py` exists. Its docstring lists what it measures (Q1-Q8, covering
O2, O3 and O4). **Nothing it measures has been run yet.** The live run needs network and a CLI
login, which the builder's sandbox does not have. It was requested from the operator as
`cmd-20261120T212807Z-0a9de163c5ab` and had not run when this section was written. Until it
runs, every behavioural claim above stays **read**, and conn-3 to conn-6 have nothing measured
to build on.

What **was** run (sdk 0.2.167, bundled CLI 2.1.300, n=1 each): `--dry-run`, with and without a
`--connector`, builds the transport's argv offline and reports `containment: held`. That is one
`--mcp-config` naming exactly the probe's servers, plus `--strict-mcp-config`, no
`--plugin-dir` and no `extra_args`. The check was also fed three violating option sets and
reported each one. The probe runs this check before it connects and exits 2 if it fails.

Three limits of the probe, decided when it was written:

- **The operator's `settings.json` admits no connector.** Run as requested, the probe measures
  only the in-process `sdk` server. To get O3, O4 and the wrong-id case, add
  `--connector NAME URL ID`. Ids are redacted from everything the probe prints.
- **No connector tool is ever called.** The PreToolUse hook denies it. So O4 sees the CLI's
  denial routed back through a sub-agent, not a reply from the service. That is enough to say
  which message carries a sub-agent's connector result. Whether a *service* error takes the
  same path is still unmeasured.
- **O2 is measured with an in-process tool of the probe's own** (`mcp__probe__status_now`, whose
  handler calls `get_mcp_status` with a 30 s timeout), not with pptmstr's bus. It is the same
  nesting R6 avoids, and it is bounded, so it can stall the probe's own turn and nothing else.

## R7 probe: run (2026-11-20, operator command `cmd-20261120T212807Z-0a9de163c5ab`)

Run as requested, with no `--connector`: sdk 0.2.167, bundled CLI 2.1.300, one haiku session,
`containment: held`, only the in-process `probe` server, n=1 per read.
- **Q1, init frame:** `probe: 'connected'`, a word the design already lists.
- **`get_mcp_status` answered every time it was asked**, in 1–12 ms: after connect before any turn,
  while a turn was in flight, while a PreToolUse hook was parked on `mcp__probe__status_now`,
  from inside an sdk tool handler (O2), and three times after the turn. Each read gave
  `connected`, `error=None`, one tool, and the keys `name, scope, serverInfo, source, status,
  tools` (`scope=dynamic`, `config=None`).
- **Q6:** the probe tool's result arrived in a `UserMessage` with no `parent_tool_use_id`, matched by
  PostToolUse; a ToolSearch call was denied by the probe's hook, as designed.

So the status call is cheap and answers in every state measured, including from inside a tool
handler. **Not measured:** any claude.ai connector, a connector's failed or `needs-auth` status,
a wrong id, and a sub-agent's connector result (O3, O4): those need the probe run with
`--connector NAME URL ID`. That run should also check whether the CLI prefixes a connector's tools
with its name exactly as given (`mcp__<name>__`), since conn-4 matches parked calls to connectors
by that literal prefix and a normalised name would show "no reading yet". conn-3 to conn-6 can
build on the sdk-server findings; their connector
cases stay **read**. The probe wrote `scripts/verify_mcp_status.last.json` into the tree (untracked,
ids redacted).

## conn-3 probes (2026-11-22, task conn-probe2)

builder-55 left three open questions while building conn-3. All three were **read**, not
measured. This section records what is now measured and what is not.

**Refused-call results: measured (root session, non-connector tool), from the R7 run above.**
Its `scripts/verify_mcp_status.last.json` (sdk 0.2.167, CLI 2.1.300, n=1) records a `ToolSearch`
call that the probe's PreToolUse hook denied with `permissionDecision: "deny"`. That is the same
mechanism `driver._deny` uses.
- The CLI sent a `ToolResultBlock` for the denied call, in a `UserMessage` with
  `parent_tool_use_id=None`, with `is_error=True`. Its content was
  `PreToolUse:ToolSearch hook error: <the deny reason>`.
- Neither PostToolUse nor PostToolUseFailure fired for it.

So a gate-denied call does get a result keyed by its `tool_use_id`. builder-55's premise ("a
refused call gets no result to prune on") does not hold for this case. `_gate_refused` could
drop an id when that result passes `_connector_outcomes`.

Three things about this are **not measured**:
- a denied *connector* tool;
- a denied call made by a *sub-agent*;
- a call refused by the operator, where the hook was parked first, rather than one denied
  at once.

The run requested below covers the first two. The third uses the same `deny` output after a
longer hook, and that is **read** only.

**Tool-name spelling for a connector named with a space and a dot: not measured.**
`driver._connector_of` accepts two spellings, the admitted name as written and that name with
each character outside `[A-Za-z0-9_-]` turned into `_`. Which one the CLI uses is unknown. If it
is neither, that connector's call outcomes go unrecorded and nothing says so.

**O4, a sub-agent's connector result: not measured.**

The last two are what `verify_mcp_status.py --connector` measures. It was requested from the
operator as `cmd-20261122T134541Z-8fbff432a55b`:

    .venv/bin/python scripts/verify_mcp_status.py --connector "claude.ai Probe" <url> <mcpsrv_id> --out /tmp/conn3-probe.json

The run's output answers each question as follows:
- **Spelling:** the `tool` field of `pre  {...}` lines and of the tool results is the name the
  CLI emitted.
- **O4:** look for a tool result with `parent_tool_use_id` set to the `Agent` call's id.
- **Denied connector call:** that same result's `is_error` and content.

Until the run has happened and its output is written here, conn-3's connector-name matching and
any sub-agent coverage stay **read**.

There is one limit in the probe as written. It builds the name it asks the sub-agent to call
from the admitted name as given (`mcp__claude.ai Probe__<tool>`). Its hook also recognises a
connector only by that spelling.

If the CLI spells the name differently, two things change. The sub-agent has to find the real
name in its tool list. And the hook denies the call with its generic reason instead of parking
first. The denial still happens, and the emitted name is still recorded. If no connector call
appears at all, the spelling stays unmeasured. It does not count as "the CLI uses the given
name".

### The run (2026-11-22, cmd-20261122T134541Z-8fbff432a55b): nothing new measured

The command ran with its two placeholders unfilled: the url was the literal
`<CONNECTOR_URL>`. It exited 0, but the CLI reported the probe's connector as `failed` with
"'url' is not a valid URL", so no connector tool was ever offered. The output's tool results
show only the in-process `probe` server's `status_now` and a hook-denied `ToolSearch`, which got
`is_error: True`. That repeats the R7 run's finding for a root call and adds nothing for a
connector.

So all three questions stay **read**: the CLI's spelling for a connector named with a space and
a dot, whether a sub-agent's connector result reaches the stream (O4), and whether a denied
connector call gets an error result. Measuring them needs the command run with a real
connector's url and `mcpsrv_` id. Until then conn-3's name matching for such a connector is
unverified, and conn-prune leaves a refused connector call's id in place, since its result is
unobserved.
