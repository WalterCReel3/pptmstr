# The second harness is Codex, and the seam is the hook, not the approval channel

**Dated:** 2026-11-22 · **Status:** research only; nothing is built, and nothing in this record
was run. Every claim is **read**: from installed source, from checkouts
the operator cloned on request, or from vendor pages through a summarising fetch where marked.
· **Asked by:** the operator, as "the viability of using OpenAI Astra Python SDK as a parallel
implementation of Claude-SDK", widened mid-session to a multi-agent document pull, common
interfaces, OpenCode, and narrowed again to "Claude/Astra only if it gets hairy". The operator
has no Codex login, so the one probe that would settle the largest uncertainty was named and
not run. · **Evidence:** the session board (eighteen completed tasks, each with its result and
its "not run" statement) and the checkouts under `.astra-research/` (untracked, and not part of
the repository): `openai-agents-python` 0.25.0 and `openai-python` 3.57.0 at commits of 2026-11-20, the
`openai-codex` 0.171.0 wheel unpacked, and `openai/codex` at main `3cae922` (shallow; tag
`rust-v0.171.0` was read through raw GitHub fetches, not from disk). The installed
`claude-agent-sdk` is 0.2.167 with CLI 2.1.300, read at `/home/wreel/Source/pptmstr/.venv/`
because this worktree's `.venv` is a composite pointer to it.

## The answer in one paragraph

There is no Astra SDK. Astra is the GPT-6 model-family suffix (`gpt-6-astra`, `gpt-6.2-astra`,
both live on OpenAI's model pages, tool calling on the Responses API only). The thing that is
the same kind of thing as `claude-agent-sdk`, a Python client that spawns a vendor harness binary
and speaks a bidirectional stream to it, is the official Python Codex SDK (`openai-codex` on
PyPI), which spawns `codex app-server` over stdio JSON-RPC with thread resume and fork, sandbox
presets and per-token deltas. The in-process Agents SDK is a library, not a harness, and its
repository carries two conflicting unreleased runtimes; the hosted Agents API is a beta with no
event replay; OpenCode removed Claude subscription sign-in in March 2026 and is a reference
design only; the Agent Client Protocol's permission reply cannot rewrite tool input, which is
the one mechanism this product's bus authentication rests on. **Verdict: band two, viable only
with a named list of pptmstr-side builds**, with the band resting on one unprobed reading: that
Codex's config-defined PreToolUse hook, which the tag `rust-v0.171.0` does ship, carries the
sub-agent's identity and applies a rewritten input to Bash, apply_patch and MCP calls. The
Codex SDK's own approval channel is the wrong twin: pptmstr does not use Claude's either. It
runs `permission_mode="dontAsk"` and gates in a PreToolUse hook that returns `updatedInput`
(`driver.py` `_options`, `_gate_tool_use`, `_stamp_bus_call`). That is what Codex must match,
and on paper it does.

## (1) What was compared, and what each turned out to be

| Surface | What it is | Why it is or is not the parallel |
|---|---|---|
| Codex Python SDK `openai-codex` 0.171.0 | Spawns pinned `codex app-server --listen stdio://`, JSONL JSON-RPC, 118 client methods, 10 server-to-client requests, 87 notifications | The structural twin. Public `Codex` class has no approval callback; `CodexClient(approval_handler=)` is importable but vendor-tested as not public, synchronous, on the only reader thread, default accept-all. |
| Codex TypeScript SDK | Spawns `codex exec --experimental-json` per turn, eight event types, no deltas, no approval channel | Not comparable; cancel is process kill. |
| OpenAI Agents SDK 0.25.0 | In-process library over the Responses API; has grown a local harness (`sandbox/`: shell, apply_patch, skills, memory) and a Codex-exec extension | Library, not harness: no permission-mode policy, hooks only observe, no plugins, resume only via app-stored RunState. Two GitHub-only alphas (a "native" runtime that demotes today's API to `agents.classic`; a 1.0 alpha embedding Codex Core by PyO3) make its direction a bet. |
| Hosted Agents API (beta) | Server-side Codex harness, sessions and items by id, `OpenAI-Beta: agents=v1` | No stream replay, no documented retention, single writer per session, surface moving week to week, API key only. |
| OpenCode 2.3 | Multi-provider harness with an experimental HTTP/SSE API and a full ACP agent | Claude Pro/Max OAuth removed 2026-03-19 ("anthropic legal requests"), so API-key billing on the Claude side: out as a harness. Its permission loop (ask event, reply once/always/reject, policy never shown to the model) is the cleanest reference design read. |
| ACP v1 (Zed, now `agentclientprotocol` org) | JSON-RPC over stdio; Python SDK 1.0.0; Claude and Codex adapters updated 2026-11-21 | The only candidate that abstracts "drive a harness in a cwd" end to end, but `request_permission` carries no `updated_input`, hooks are not passed through, and both adapters are Node processes. Set aside; borrow its names. |

## (2) The seam on pptmstr's side

SDK types are confined to `driver.py` plus `bus.py:79`, `sessions.py:50`,
`ui/session_details.py:37` and a lazy import in `cli_version.py:198`. There is no driver
protocol: `pool.py` holds `AgentSession` concretely, `app.py` constructs it with seventeen
arguments, and the tests (69 occurrences across fourteen files) monkeypatch
`pptmstr.driver.ClaudeSDKClient` and feed real SDK dataclasses, so they pin the Claude client
contract, not a driver contract. `FakeDriver` is a fixture `app.py` swaps in under `--fake`, not
a second session. The Claude Code tool vocabulary (`Read`, `Edit`, `Bash`, `Agent`,
`mcp__server__tool`, the argument shapes) is hard-coded in six tables outside `driver.py`:
`gate/tools.py`, `model.py` (`WRITING_TOOLS`, `written_path`), `gate/park.py`, `gate/rows.py`,
`ui/inbox.py`, `templates.py`. The design doc names three client controls the tree never calls
(`set_permission_mode`, `set_model`, `max_budget_usd`); the actually-called client surface is
the async-with lifecycle, `receive_messages`, `query`, `interrupt`, `get_context_usage`,
`get_mcp_status`, `reconnect_mcp_server`.

Defining the protocol and re-keying the tests is a pptmstr-side build in every band.

## (3) The three gaps that decide the band, and what the skeptic did to each

**Approval.** The route is not `requestApproval`. It is `approval_policy=never`, a
`CodexClient` whose fail-open default handler is replaced by one that declines (necessary: under
`auto_review` a reviewer returning nothing falls back to the client's prompt, read at main in
`core/src/tools/approvals.rs`), and the gate carried by a config-defined PreToolUse command hook
that connects to the host over a per-session socket and blocks until the verdict arrives. At the
tag: hooks are a stable, default-enabled feature; the hook fires on sub-agent threads with
`agent_id` the child thread id and `session_id` the root identity; `updatedInput` is applied to
Bash (`unified_exec/exec_command.rs`), apply_patch and MCP arguments (`handlers/mcp.rs`); the
canonical stdin names are `Bash`, `apply_patch`, `spawn_agent`, `mcp__<server>__<tool>`, which
match the gate tables except for the two new ones; timeout defaults to 600 s and is unclamped.

**Refuted at the tag:** the design's fail-closed configuration. `onFailure="block"` exists only
at main. On 0.171.0 a timed-out, crashed, missing or silently untrusted hook marks the run
`Failed` with `should_block=false` and the call **proceeds**. Exit 2 with a non-empty stderr
still blocks. So the hook executable must own its own deadline below the configured timeout and
exit 2 with a reason on every failure it can see, and the residual (a hook process that is
killed or cannot start lets a sandboxed Bash or apply_patch run undecided) is either an accepted
risk or a wait for a Codex release that ships `onFailure`. Bus calls stay safe either way: no
`updatedInput` means no stamp and `bus.UnstampedCall` refuses them. Today's Claude side fails
closed by CLI behaviour under `dontAsk`; the Python SDK's own `on_failure` needs 0.2.177 and the
tree pins 0.2.167.

**Weakened:** trust provisioning. A non-managed hook runs only when
`hooks.state."<key>".trusted_hash` equals its current hash, and an untrusted handler is
silently excluded. The dotted `-c` spelling cannot match because `config/src/overrides.rs`
splits on every dot and every key contains `config.toml`. Working spellings: the whole
`hooks.state` table as one inline-table value, or a per-session `CODEX_HOME` with its own
`config.toml`. Either way the host must call `hooks/list` after start and refuse to run the
session unless `trustStatus` is trusted; otherwise the gate does not exist and nothing says so.

**The sender stamp.** Survives in its current shape under Codex because the hook's
`updatedInput` lands in the MCP call's arguments and the hook sees thread id and agent id. The
host maps thread id to pptmstr session id and writes the stamp into the verdict; the hook never
forges a sender. What changes: `bus.build_server` grows a transport seam (in-memory for Claude,
localhost Streamable HTTP with a per-session bearer for Codex, registered by `-c
mcp_servers.pptmstr.url=`), and the listener must refuse unbearer'd calls.

**Tool vocabulary.** Bounded to `apply_patch` and `spawn_agent` across the six tables, with a
V4A patch renderer in `gate/park` and `gate/diff` and a plural `written_paths`. One real policy
loss: Codex has no Read, Glob or Grep items (reads are shell), so the policy dial's AUTO
admission of cheap reads has no honest equivalent under Codex and every read parks under
STRICT and REVIEW. Translating patches into synthetic Edit calls was considered and rejected: it
would fake one tool-use id per file for an atomic patch and make the park's anchor check
meaningless.

## (4) Billing

Both SDK paths are subscription-capable and headless-capable by the vendors' own pages: Claude
through `claude setup-token` and `CLAUDE_CODE_OAUTH_TOKEN` ("requires a Pro, Max, Ultra, Team, or
Enterprise plan"); Codex through `codex login --device-auth` or a copied `~/.codex/auth.json`.
API billing is forced only by OpenCode on the Claude side and by the Agents SDK and Agents API
on the OpenAI side. Anthropic's help-centre article on using the Agent SDK with a Claude plan
(updated 2026-06-15 and 2026-10-07, read through a summariser) says plan sign-in is unchanged
and the Agent SDK "still draw[s] from your subscription limits"; the February wording The
Register quoted is absent from the live legal page (fetched whole). The published line for
distribution is the legal page's carve-out for "an end user ... signing in to the unmodified
Claude Code binary with their own Claude subscription"; one token serving several users is the
sentence that would catch a hosted deployment. Two Claude-side risks: `--bare`, which never
reads OAuth credentials, is slated to become the `-p` default; and Anthropic has announced and
paused, not cancelled, separate metering of programmatic subscription use.

**Existing code outside the carve-out:** `model_catalog.py` reads `claudeAiOauth.accessToken`
from `~/.claude/.credentials.json` and calls the API with it directly for the model probe. A
public issue reports the API now answers "OAuth authentication is currently not supported" on
such a bearer, so the probe is probably already falling back to its in-code list (read-derived
inference, not measured). Out of this record's scope; worth its own task: route the probe
through the CLI (`model/list` exists on the Codex side; the Claude CLI's equivalent was not
looked for) or drop it.

## (5) The interface, in outline

Two protocols, because the pool and the harness want different things.

- **HostSession**, what `pool.py` and `app.py` call today (announce, run, send, wake, notify,
  interrupt, teardown, policy, reconnect, transcript path, addresses). `AgentSession` already
  satisfies it unchanged. Not the seam.
- **HarnessDriver**, one per harness, owning its subprocess: `start(spec)` yields a stream of
  `HarnessEvent`; `prompt`, `interrupt`, `read_context`, `read_connectors`, `close`, and a frozen
  `HarnessCapabilities`. `HarnessEvent` is a frozen-dataclass union whose every member was
  justified by a consumer in the tree (the skeptic found no dropped and no unconsumed event).
  Nothing crossing it is an SDK type or a callable.
- **The gate between them**: `GateRequest` and `GateVerdict` records, keyed by a gate id
  deterministic from session and tool-use id. The chain `_gate_tool_use` → classify → `_park` →
  `_stamp_bus_call` is already harness-neutral in its inputs and outputs. The Claude carrier is
  today's in-process hook coroutine; the Codex carrier is the hook executable over a socket.

This is also the finding `orchestrator-design.md` §9 names as the one that would reverse its §0
decision against Claude agent teams: a settings-file hook inside another process reaching the
host. If this design is adopted, §0 and §9 are to be revisited for Claude teams as well.

Hosting (a sibling repository already runs the core headless behind SSE and HTTP) is not
foreclosed: both approval objects are records, parks live host-side on both harnesses, and a
persisted `GateRequest` can be re-matched to a re-fired hook after a restart. Approval
persistence across host death stays store-side and unbuilt.

## (6) Migration order, Claude working at every step

1. `gate/`: add `GateRequest`/`GateVerdict`; `_gate_tool_use` takes and returns them;
   `_pre_tool_use` becomes the Claude carrier.
2. New module: `HarnessEvent`, `HarnessDriver`, `HarnessCapabilities`; Translator split into a
   Claude adapter and a harness-neutral projector; a contract test that every event round-trips
   through JSON.
3. Split `AgentSession`: `HostSession` protocol in `pool.py`; options, team, system prompt, MCP
   servers, tagging, identity check, polls and Outbox into `ClaudeDriver`; `app.py` builds the
   session from a per-harness factory; re-key `test_pool.py` to a fake harness driver.
4. `bus.build_server` transport seam; `tests/mcp_wire.py` pins the stamp over the wire.
5. Per-harness `Lister`, `TranscriptLocator`, `BinaryFloor` for `sessions.py`,
   `ui/session_details.py`, `cli_version.py`.
6. Vocabulary: `apply_patch` and `spawn_agent` into the six tables.
7. `CodexDriver`: `CodexClient` lifecycle, thread-id map and resume, hook executable and
   per-session socket, trust provisioning and the `hooks/list` check, HTTP bus listener. Gated
   on the probe below.

Steps 1 to 6 are refactors under the existing Claude tests. Nothing Codex lands before 7.

## (7) The one probe, and the decisions that are the operator's

**The probe** (needs the pinned 0.171.0 binary and a Codex login; not runnable in this
session): start app-server through `CodexClient` with a PreToolUse command hook on
`Bash|apply_patch|mcp__.*` and a 21600 s timeout; call `hooks/list`, read the key and current
hash, restart with `hooks.state` passed as an inline-table value, and assert the handler is
trusted; from a spawned sub-agent thread trigger one Bash, one apply_patch and one MCP call
while the hook (a) sleeps past 600 s then allows with `updatedInput`, (b) exits 2 with a reason,
(c) is killed; record which calls ran and with what input. One run settles trust provisioning,
sub-agent firing, the default timeout, `updatedInput` landing, and the fail-open residual.

**Decisions:**

- D1. Build the Codex side on `CodexClient` plus raw `ThreadStartParams` (vendor-tested as not
  public) rather than a direct app-server client over the checked-in schema.
- D2. Accept the 0.171.0 fail-open residual for a dead or unstartable hook, or wait for a Codex
  release that ships `onFailure`.
- D3. Accept the cheap-read policy loss under Codex, or defer Codex until a read classifier
  exists.
- D4. Where the Codex hook config and trust state live: `-c` session flags on every launch
  (recommended; the operator's `~/.codex` untouched), the operator's `config.toml`, or a
  per-session `CODEX_HOME` (which also relocates `auth.json`).
- D5. Approval persistence across host restart stays store-side; this design only keeps the gate
  id re-matchable.
- D6. `model_catalog.py`'s direct credential read, separately.

## (8) What was not run

Nothing. No Python was imported, no CLI or app-server spawned, no hook executed, no socket
opened, no test run, no API called. Release-tag reads of the Codex Rust source went through a
summarising fetch (short lines verbatim, long bodies paraphrased); `Session::session_id`
semantics and the approvals dispatch were read at main, not the tag. Vendor pages were read
through the same summariser except Anthropic's legal page, the Agent SDK overview, quickstart
and hooks page, which returned whole. The Agents SDK's run-loop internals were not read; the
mapping leans on no ordering from them.
