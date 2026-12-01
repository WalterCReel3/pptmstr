# A lead that writes outward, and what it may post

**Dated:** 2026-11-20 · **Status:** design, not built. Nothing here is boarded and nothing below
"The operator's words" is the operator's: proposals (R) are this record's, open questions (O) are
unanswered. · **Found by:** inventory item F4 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
from `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §1, §3 row 7, §4.5, §6, §7.7. ·
**Evidence:** HEAD `a28f951` with this round's builds in flight. What the tree does is **read**
(code and records, symbols named); what the run did is **relayed** from the retrospective, whose
own tags ([obs], [lead], [inf]) are kept; nothing was run. · **Builds on:**
[`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md) (message
records live under the link) and the message fields designed in
`2026-11-20-a-message-says-what-it-supersedes.md` (des-msg, being written beside this one).

## The property this record holds

**No free text reaches a person without the operator having seen that text.** Every proposal below
is measured against it, and the one place the tree breaks it today (finding 3) is the first thing
to build.

## The operator's words

On connector tools in unattended sessions, 2026-11-20 (`dq-9db2baeaa1e5`):

> Keep refusing. That's the point of "hands" with coordinator linkages.

On scope, 2026-11-20 (quoted in the inventory):

> The scope of the work was _everything_ in the referenced documents.

> We should not be narrowing scope.

On the charter, 2026-10-17 (quoted in
[`2026-10-17-two-leads-in-one-window-share-a-channel.md`](2026-10-17-two-leads-in-one-window-share-a-channel.md)):

> The charter is gated unless, of course, we're in autonomous mode.

## What the run did (relayed)

- One lead, launched in the parent of every repo, held Slack, ticketing and `gh` (§1) [obs].
- It "re-checked live state before every write (open, head SHA, existing post), derived
  infra-notification triggers from diffs, read back after writing, and flagged anomalies
  unprompted" (§4.5) [obs]. That is the part to keep.
- It "posted under 'coordinator relays are pre-approved'; the operator refused one routine post
  and one free-text thread reply". Mechanism, as the retrospective states it: "Pre-approval
  granted by role, not by request shape" (§3 row 7).
- Its own rule: "Every write request is a complete, checkable contract (target, final text,
  expected state, approver and time, stop-and-report clause)." Its stop: "Relaying unreconciled
  text; labelling free text pre-approved." (§6) [lead]
- The ask: a "posting policy object consumed by the hands role: which events auto-post, which need
  operator-seen text" (§7.7), and "free-text writes require an attached 'operator saw this text at
  T' token" (§3 row 7).

**What "pre-approved" was, inferred [inf].** The operator refused two posts, so both reached the
operator before they went out. "Pre-approved" was the hands lead's framing of what it asked the
operator to approve, not a path around the operator. The cost was pressure on the approval and a
lead that believed it held authority, not text that went out unseen. Nothing in the retrospective
says a post went out without the operator being asked.

## What the tree does today (read)

1. **A connector call parks in an attended session and is refused in an unattended one.** An
   admitted connector's tool arrives as `mcp__<server>__<name>`; nothing in `gate.tools` names it,
   so `gate.classify.classify` reaches its last `REQUIRE_APPROVAL` on every rung.
   `AgentSession._gate_tool_use` then parks it (`_park`) unless `_no_reviewer_reason` refuses it:
   always under `AUTONOMOUS`, and when no operator is attached. The rung-independent part is what
   2026-09-27 §4 says; the unattended refusal is what `dq-9db2baeaa1e5` keeps (rec-2 corrects that
   record).
2. **The parked row carries the whole call, and the operator can edit it before approving.**
   `PendingApproval.raw_args` is the tool input; `ApprovalResolved.edited_args` is the operator's
   rewrite, passed to the CLI as `updatedInput` (`driver._allow_with`).
3. **Batch approval passes calls whose body nobody drew.** `ui.review.withheld` refuses a single
   approve until every pane showing the call had its body whole on screen. Its `unread=True` form,
   used by `_approve_batch` for `approve_all_for_node` (the `A` key, "approve all from this agent")
   and `approve_everything` (behind a confirm), returns None for a body never drawn: "They approve
   calls nobody opened, by design and behind a count". A parked Slack post from the hands lead is
   approved by `A` without its text having been on screen. **This breaks the property today**,
   with or without a hands lead.
4. **No approval leaves a record of what was seen.** `boardfacts` turns an approved
   `ApprovalResolved` into `WritesAccrued` for the approver's claimed task and nothing else. When
   the call parked, its text, whether it was whole on screen, and when it was approved exist only
   in memory (`ReviewState.bodies`, the `Bridge` future) and the CLI transcript.
5. **A command is shown to the operator verbatim, and its text can live elsewhere.**
   `request_command` shows the command line with `reason` and `expects`; the operator runs it. A
   `gh pr comment --body-file x` shows the path, not the text. `Bash` in an attended session parks
   with the same blind spot. `shellscan` has no `gh` entry, so `PERMISSIVE` does not admit it
   (read from its absence, not tested). Under `AUTONOMOUS` a contained `Bash` reaches no network
   host but the API (`gate.sandbox` `network`), so `gh` cannot post from there.
6. **A link already has an operator-written charter that both leads read.** The link form asks for
   it (`ui.link_form`, capped at `channels.log.CHARTER_CHARS`), it is written into the link's log,
   which only pptmstr writes (`gate.reach.records_written` refuses agents on every rung), and
   `read_peer_messages` lists it verbatim behind the operator's mark (`channels.text._links_lines`).
   No intent edits a charter after linking.

**A citation corrected.** The task cites "2026-09-03 §6.7" for both "a template is never a
permission" and "messages to people" staying gated. These are two passages. 2026-09-03 §6.7 is
"Selecting the mode by template is out" (`templates.py` is operator-editable, "the wrong place for
a permission"). The category is `notes/2026-08-31` §6.7, quoted at 2026-09-03 §3: "Irreversible
operations — network calls, messages to people, destruction of untracked files, migrations — are a
small enumerable set and stay gated by category." Both hold, and both bind here.

## Proposals

### R1 — "Hands" is a link the operator charters, not a role and not a permission

pptmstr does not hold a "hands" flag. A lead is the hands for a link when the operator says so in
that link's charter, and the lead can act as hands when it is attended and has connectors to act
with. pptmstr shows that second part and grants nothing on the strength of either.

- **What pptmstr derives and shows:** whether each peer is attended (`interactive` and not
  `AUTONOMOUS`) and which connectors are admitted (`Settings.admitted_connectors`). This joins the
  per-link report the leads get (E3, link-4), so a coordinator sees where a write request can be
  carried out.
- **What the operator writes:** the charter of the coordinator–hands link names the hands end and
  carries the posting policy (R7).
- **Why not a role.** A `Role` is set by a template, and "a template is a shape and never a
  permission" (2026-09-03 §6.7). Row 7's mechanism was authority taken from a role. A hands role
  that confers nothing would only rename the trap.
- **Why not a structured charter field.** It would enforce nothing the gate does not already
  enforce. A new record kind in a link's log also makes a build from before it close the link: its
  relink sweep closes a log holding a kind it does not know (link record R3, `owes_close`).
- **Why not convention alone.** A convention leaves the coordinator guessing which peer can act.
  The derived part removes the guess; only the operator's naming is convention.

### R2 — A write request is a message with every field filled

A write request is a peer message with these fields, all required. The bus refuses one with a
field missing, as it refuses a bad `basis`.

| Field | Holds | Checked by |
|---|---|---|
| `target` | where it goes: connector and place (channel and thread, ticket id, PR number and repo), or `command` | the hands lead, live |
| `text` | the final text, byte for byte, as it is to appear | stored verbatim; matched at the gate (R4) |
| `expects` | checkable assertions with `as_of`: PR open, head SHA, no existing post carrying this request's id, ticket state | the hands lead re-reads each one live before writing |
| `approver` | an operator decision id with its answer quoted, or `at the gate` | **nobody: display only** |
| `on_mismatch` | pptmstr fills it: "If any expectation does not hold, do not write; answer with what you observed." The requester may add to it but cannot remove it. | the hands lead |

Plus des-msg's fields (`supersedes`, `as_of`, `basis`), as on any message.

**`approver` admits nothing.** A decision id in it does not let a call through: the gate is the
only place a post is approved. The field says why the operator is being asked, and lets the
operator see at the gate that a quoted ruling is being relied on. This is the row 7 mechanism made
impossible to rebuild: nothing a requester writes can mark text pre-approved.

### R3 — The hands lead's procedure is briefing, and it never rewrites text

Added to the lead briefing (`templates.py`), with the retrospective's §4.5 practice:

1. Re-read every `expects` live. If one fails, do not write; answer the requester with the
   observed state.
2. Make the call with `text` verbatim. If the text has to change, it goes back to the requester,
   or the operator changes it at the gate. The hands lead does not reword it.
3. Put the text inline in the call. A command that posts from a file (`--body-file`, `-F @file`)
   hides the text from the operator (finding 5) and is not a way to carry out a write request.
4. After the write, read it back and answer the requester with where it landed and the read-back.
5. Never describe any text as pre-approved, to anyone.

### R4 — The parked row says which write request a call carries out

When a call parks in a session that has open write requests addressed to it, the row says one of:

- **"carries out w-… from <peer> on #<link>; text identical"**: the request's `text` appears byte
  for byte in one of the call's string arguments (for `Bash` or a command, in the command line);
- **"differs from w-…"**, with the diff: the best match on `target` and a text that is not
  identical, so the operator sees exactly what the hands lead changed;
- **"carries out no write request"**: nothing matched.

Beside it: the request's `expects` and `approver` as the requester wrote them, and the link's
charter, the pattern 2026-10-17 Decided 2 already uses ("the row shows the charter next to the
request"). Matching is pptmstr's comparison of two texts it holds, and nothing the hands lead says
about which request it is serving is trusted. A file reference in a command matches nothing, which
is what R3 rule 3 relies on.

### R5 — A call that reaches people is approved singly, with its body on screen

The batch forms (`approve_all_for_node`, `approve_everything`) pass over every connector call: any
`mcp__` tool not on pptmstr's own bus. Those stay parked, and the batch's count says how many were
left and why. A single approve already requires the body whole on screen (`withheld`).

- **Why every connector tool and not only writes.** The tool name does not say whether a call
  writes (`search` versus `post` is the server's naming, not a contract), and E5 rules out marking
  connector tools read-only for the unattended case. The cost is reads approved one by one (O1).
- **Why not request_command.** The operator runs it themselves; it does not go through the batch
  forms.
- **What it does not close.** `Bash` that posts (`gh`, `curl`) parks as `Bash` and batch-approves
  with every other `Bash` call. Recognising a posting command is the content-classification problem
  2026-09-03 §3 refuses. R3 rule 3 and R4 make such a call visible; they do not make it
  unbatchable (O4).

### R6 — "The operator saw this text at T" is a record pptmstr writes, never a token an agent holds

When the operator approves a connector call singly, the store appends a seen record to the
session's board log: the pending id, the tool name, a SHA-256 of the arguments as they ran (after
any edit), whether they were edited, the write request R4 matched, and the wall-clock time of the
approve. Only the approve path in `ui.review.resolve` with `withheld(...) is None` and
`unread=False` produces one. Its inputs come from the store and the UI, never from tool arguments.

- **Why not a token attached to the request,** as row 7 asks. A token an agent carries can be
  copied, forged or attached to a different text. The gate is where the text is seen, so the gate
  is where the proof is made, against the text that actually ran.
- **What it proves.** Every pane showing the call had its whole body on screen in the frame before
  the approve. It does not prove the operator read it. A dwell time would be a guess at reading
  and is not proposed (O5).
- **Who reads it.** The operator and anyone auditing the session's log (DETAIL can show it on the
  approved call). The hands lead's answer names the post; the requester does not need the record
  to act.
- **Where it is absent.** The record is a board fact, so it is written only to board logs the app
  is recording (`state.board_logs`). A session whose log is not adoptable (`model.Restore.adoptable`
  False) carries no seen record for any approve made in it: the evidence is missing in
  exactly the sessions whose logs are already incomplete. An auditor reads a missing record as
  "not recorded", never as "not seen". Holding a `call-seen` record also makes a session's log
  short for a build from before the kind existed, which then stops appending to it (hands-h3).
- **The digest is of the call exactly as it ran.** The board-log observer is handed the intent as
  it arrived, before `store._drawable`, so an operator's edit holding a NUL, a lone surrogate or a
  backslash spelling of one is digested byte for byte; the store's own copy of the edit (the
  approved write measured onto a task) is the drawable one. `ApprovalResolved.edited_args` stays
  out of `store._VERBATIM` for that reason (hands-h3b).

### R7 — The posting policy is the link's charter, and it only narrows

The per-initiative posting policy is the charter of the link between the coordinator (or whoever
requests the writes) and the hands lead. That is the one initiative-scoped text the operator
already writes. It is stored where agents cannot write it, read verbatim by both leads behind the
operator's mark, and shown at the parked row (R4).

Its content is the operator's. What it is for: which events the hands lead should propose a post
for (PR opened, merged, infra applied), templates for them, which targets are in scope, which
people or channels never get posts, cadence. **It narrows and never admits:** a policy that lists
an event does not let that event post without the gate. pptmstr enforces none of it, because the
gate already stops every post and a policy can only add refusals the operator gives at that gate
anyway. A charter cannot be edited after linking (no intent does it), so changing the policy is a
relink (O3).

### R8 — Nothing posts without operator-seen text

"Which events auto-post" (§7.7) gets the answer: none, in this design.

- **The run's evidence.** The operator refused one routine post. That is the case auto-posting
  would have let through.
- **The records.** "Messages to people" stay gated by category (`notes/2026-08-31` §6.7). An
  admitted connector parks at every attended rung and no rung widens that (2026-09-27 §4), and
  unattended sessions refuse connectors (`dq-9db2baeaa1e5`).
- **The property.** A template's slots can hold free text. A template with only typed slots (URL,
  SHA, an enum) would carry no free text and is the one candidate. Admitting it would be the first
  widening of the connector fallthrough (2026-09-03 §6.1) and the first auto-approval decided by a
  connector call's arguments. That needs its own record and the gate-load measurement the mandate
  record's step 5 asks for, and it is not proposed here (O2).

### Settings are the operator's to write (as built, gate-settings, 2026-11-22)

R1 and R5 rest on `Settings.admitted_connectors` and `Settings.read_only_connector_tools`, both read
from `settings.json` at start as the operator's choice. No session writes that file. The four
write tools are `DENY` on every rung (`gate.reach.settings_written`, asked in `classify` beside
`channels_written` and ahead of the records park), so no operator approves it unawares. A contained
`Bash` has it in `filesystem.denyWrite` (`gate.sandbox.denied_settings`). This is the way the
link record's R9 closed `channels/`. Reads stay open: the file holds the admitted connector names,
the read-only markings, the concurrency and sub-agent caps, and display preferences, and none of it
is secret. pptmstr's own saves (`settings.save`) are not tool calls and are not gated.

The same holds for the operator's other two files under the configuration directory (gate-config,
2026-11-22): `sessions.json`, the session list's bookmarks and titles, and `templates/`, the team
templates every later launch is built from, with everything under it. A session that wrote a
template would decide what the next team is told. Both are `DENY` to the write tools on every
rung through the same arm (`settings_written`, now reading `_OPERATOR_FILES` and
`_OPERATOR_ROOTS`), and both are in `filesystem.denyWrite` (`denied_settings` is now the three).
Everything else directly under the configuration directory is a records root already handled:
`sessions/`, `boards/`, `briefs/` and `channels/`. Nothing else is named under it in the tree.

**A `denyWrite` entry that is absent at launch (measured, gate-config).** In a contained session's
mount table, each `denyWrite` path that did not exist at launch is a read-only bind of `/dev/null`:
a devtmpfs character device 1,3 at that exact path. `.claude/settings.json`, `settings.local.json`,
`skills` and `hooks` in the session's worktree are examples. A denied path that exists is a
read-only bind of itself. So a contained command cannot make the real file or directory: a write
to the file goes to `/dev/null`, `mkdir` meets `EEXIST`, and a file beneath it meets `ENOTDIR`.
That is read from the mount table. A direct `touch` probe was refused by the session's permission
layer and was not run. A read denial of a path that is absent is not mounted at all (`~/.aws` on
this host), which costs nothing, because nothing is there to read.

**Open:** whether bubblewrap leaves a 0-byte placeholder on the host to mount over. If it does,
every contained launch leaves an empty `settings.json` (which `settings.read` cannot parse, so
`board_log` is off for that run), an empty `sessions.json`, and `templates` as a regular file,
which `template_files.load_dir` refuses. The question is put to the operator as
`cmd-20261122T150136Z-9e648022bb98`, a `stat` of those four worktree paths from outside the
sandbox. Either way it is made moot by `configfiles.ensure_config_files`. Before a contained launch
it makes `templates/` and writes `{}` to each file that is absent, never over anything, so the
sandbox binds over real ones. A `templates` that is already a regular file is reported and left.
The call site is gate-config2.

**Measured (2026-11-22, cmd-20261122T150136Z-9e648022bb98, run by the operator outside the
sandbox):** all four worktree paths that were /dev/null binds inside the sandbox are absent on the
host (`stat`: No such file or directory). Bubblewrap leaves no placeholder behind, so a contained
launch does not leave empty config files. `ensure_config_files` is still worth calling, because it
makes a later operator save land on a real file the sandbox already binds read-only. gate-config2
does not need to repair 0-byte files.

## Open questions

- **O1 — reads one at a time.** R5 sends a hands lead's connector reads (search, fetch a ticket)
  to single approval as well. Whether the operator wants a per-tool read marking that the batch
  forms honour, for attended sessions only, is the operator's call. It does not reach the
  unattended case E5 settled.
- **O2 — typed-slot posts.** Whether a template whose every slot is typed may ever post without
  the gate (R8). It waits on a measurement of how many approvals a hands lead costs per day.
- **O3 — changing the policy.** Editing a link's charter in place is new (a record kind in the
  link's log, with R1's older-build problem). Until then a policy change is a relink, which with
  the link record's R8 starts a fresh conversation.
- **O4 — posting through Bash.** A hands lead with `gh` can post through `Bash`, which R5 does not
  hold out of batch approval. Whether hands work should require connector or `request_command`
  routes for every outward write, and `Bash` stay for reads, is a briefing rule today and could be
  a gate rule only by reading commands.
- **O5 — seen versus read.** R6 records on-screen-whole. Whether that is enough evidence for the
  operator's purpose is the operator's to say.
- **O6 — double review.** An operator who answered a decision quoting the text (in the
  coordinator's pane) sees it again at the hands lead's gate. R6 deliberately does not let an
  earlier seeing stand in for the gate's. Whether that cost is acceptable is unmeasured.

## Not doing

- A hands role, permission or rung (R1).
- Auto-posting of any event (R8).
- An operator-saw token that agents carry (R6).
- Connector health. That is F5 (`2026-11-20-connectors-report-their-health.md`).
- The `writes:` and `undo:` fields on commands. Those are D2/D3
  (`2026-11-20-commands-are-granted-and-say-what-they-write.md`). A write request that becomes a
  command should carry them when they exist.

## Build plan

Ordered so the live hole closes first. File lists are from reading; each builder confirms them.

| # | Task | Files | Waits on | Must not break |
|---|---|---|---|---|
| H1 | Batch approval passes over connector calls (R5): a predicate in `gate.tools` for "a connector tool" (`mcp__` and not pptmstr's bus server), used by `_approve_batch`; the batch count and refusal text say how many were left and why | `pptmstr/gate/tools.py`, `pptmstr/ui/review.py`, `pptmstr/ui/inbox.py`, `tests/test_review.py`, `tests/test_approval.py` | nothing | "No connector call is approved without its body whole on screen; batch approval of every other call is unchanged." |
| H2 | The hands procedure and inline-text rule in the lead briefing (R3) | `pptmstr/templates.py`, `tests/test_templates.py` | tpl-1, prop-1 (same file) | "The briefing never tells a lead that any text is pre-approved, or that a field in a request approves it." |
| H3 | The seen record (R6): `ApprovalResolved` carries the wall time and whether the approve was single with the body whole; `boardfacts` appends a seen record for a connector call; `boardlog` gains the kind. First check that a build from before reads past an unknown board-log kind | `pptmstr/intents.py`, `pptmstr/ui/review.py`, `pptmstr/boardfacts.py`, `pptmstr/boardlog.py`, `tests/test_boardfacts.py`, `tests/test_review.py` | H1 | "A seen record is written only by the operator's single approve of a body that was whole on screen, and nothing in it comes from a tool's arguments except the digest of what ran." |
| H4 | Write-request fields on a peer message (R2), on the link record's message records and des-msg's fields; the bus refuses a request with a field missing; `on_mismatch`'s fixed clause is pptmstr's | `pptmstr/bus.py`, `pptmstr/channels/records.py`, `pptmstr/intents.py`, `pptmstr/channels/text.py`, `tests/test_peer_tools.py` | link-4, des-msg's build | "A write request missing a field is refused, its text is stored byte for byte, and nothing in it changes how any call is gated." |
| H5 | The parked row names the write request a call carries out, with the diff, its `expects`, its `approver` and the link's charter (R4) | `pptmstr/gate/rows.py`, `pptmstr/gate/park.py`, `pptmstr/driver.py` (`_park` hands over the open requests), `pptmstr/store/__init__.py`, `pptmstr/ui/inbox.py`, tests for each | H4 | "The row never says a call carries out a request unless the request's text appears byte for byte in the call's arguments." |
| H6 | The link report shows whether each peer is attended and which connectors it has (R1) | with link-4's report: `pptmstr/channels/text.py`, `pptmstr/store/__init__.py`, `tests/test_peer_tools.py` | link-4 | "What the report says a peer can do is derived from its live policy and the settings, never from a charter or a message." |

Not in the plan until answered: O1 (a read marking), O2 (typed-slot posts), O3 (editing a
charter).
