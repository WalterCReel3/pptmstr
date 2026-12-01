# The coordinator retrospective, read against the tree

**Dated:** 2026-11-20 · **Status:** inventory and work plan for one round; every item below is in
scope for that round. Items marked *design first* get a planning record before any build. ·
**Source:** `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` (a coordinator over five
leads, four days; its tags [obs] observed, [lead] reported by a lead, [inf] inference, [op]
operator). · **Evidence:** HEAD `a28f951`. Five read-only researchers traced each item in code and
records; their `file:line` citations are **relayed** here, and a builder confirms each before
building on it. Nothing in this record was run.

The operator's scope: "The scope of the work was _everything_ in the referenced documents." and
"We should not be narrowing scope."

On 2026-11-22 the operator asked for an account of all board work before more was built, to make
sure no work went ahead that they hadn't evaluated. After that account they said "Please continue
with this phase of work", which the lead read as approval of the board as it stood. From then on,
bugs found in approved features were boarded directly, and new behaviour a builder proposed went
to the operator as a question first. The session's opening brief still reads "Await instruction";
this paragraph is where the later approval is recorded.

Links and their conversations are designed in
[`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md)
(the "link record" below).

## A. Defects: the code or a record contradicts itself

- **A1 — `send_to_peer` drops `basis` silently.** `Concern.basis` exists (`model.py:1791`) and the
  `peer-posted` record carries it (`boardfacts.py:633`), but `_stated_peer_message`/`_PeerMessage`
  (`bus.py:737-800`), `PeerSent` (`intents.py:365-376`) and the store's peer `Concern`
  (`store/__init__.py:869-882`) never set it, and the header never renders it
  (`channels/text.py:285-291`). The open schema accepts the argument and drops it; `incident` is
  refused explicitly (`bus.py:761`). The retrospective's first "what worked" (§4.1) is basis
  discipline, asked to be kept by all five leads. Built with the link record (its records carry it).
- **A2 — restored commands claim "YOU HAVE NOT READ HOW IT ENDED".** `Command.first_delivered_at`
  is not on disk (`commandfile.py:591`); the operator pane says read-state is unknown after a
  restart (`ui/command_view.py:887-899`) while the agent list asserts it unread
  (`commandbus.py:692-693`). Decisions persist the same stamp, with the reason recorded
  (`boardlog.py:574-585`). Fix: persist it as decisions do. (§2.2, §5)
- **A3 — `read_commands` says the log "may not" be readable.** For Bash it never is: the sandbox
  denies the sessions root (`gate/sandbox.py:166-169`). The `Read` tool is not sandboxed and the gate
  keeps a session's own records readable (`gate/reach.py:333-379`), so `Read` on the log path
  probably works (unchecked). Fix: check it, then say the route (`commandbus.py:429`). (§2.2)
- **A4 — two records disagree on connector tools in unattended sessions.** 2026-09-27 §4 says they
  park for the operator at every policy; the code refuses them (`driver.py:2071-2077`), following
  2026-09-03 §12. Needs a ruling (E5).
- **A5 — status lines that say unbuilt work is unbuilt when it is built:** 2026-10-17 two-leads,
  2026-11-07 channels, 2026-11-07 board-and-gate, 2026-08-11 research-phase, 2026-08-12
  needs-you clocks.
- **A6 — the session's fallback model is stale.** `AgentSession.model` falls back to
  `"claude-sonnet-5"` (`driver.py:1113`); the current Sonnet is `claude-sonnet-5-5`.

## B. Links and coordination

- **B1 — valid links needed a restart (U2), mail lost by which side resumed (§2.6 path G), mail of
  an unrecorded sender, history lost to compaction (§2.1, §5).** The link record.
- **B2 — Close channel drops held mail silently.** One keypress, no confirm, no unread count
  (`session_menu.py:137-138,665-677`, `app.py:1693-1712`); afterwards no NEEDS YOU row by decision
  (2026-10-18 "Widened"). The likeliest §2.6 path. Fix: confirm with the unread count, and tell both
  leads when a link closes with mail on it.
- **B3 — structured message fields** (`supersedes`, provisional/confirmed `status`, `as_of`,
  `source_repo`; §7.1, §3 rows 1, 2, 4). *Design first*, on the link record's message records.
- **B4 — one pending call (`read_pending`)** composing owed answers, unanswered sends, open and
  unread commands, open decisions, held mail and held wakes, all already in the store
  (`model.py:3840,3985-4030,4164`). (§5, §7.4) *Design first.*
- **B5 — pausing a link** with trigger, owner and check-in date (§3 row 9, §7.5). *Design first.*
  **Answered (`dq-3e23fd1c1283`), on who may pause:** "If either can end then either can pause."
  Pausing and ending a pause are symmetric: either lead on the link, and the operator, may do both.
  A lead's renewal of its own pause stays bounded (the design's R10 self-wake risk).
- **B6 — the wake line does not separate questions from acks** (`waketext.py:202`; §2.1 "seven
  unread at once"). Fix with the link record's read path.
- **B7 — U4, linking from New Task.** 2026-10-17 proposal item 1 named it ("or name an existing
  session in the launcher"); only Session ▸ Link leads was built. After the link record's R1 a new
  session needs no recording precondition. *Design first.*

## C. Operator UI (§8)

- **C1 — U1, the link thread is drawn raw.** `detail.py:527` (`thread`) → `_thread_text` (`:754`) →
  `board_pane.author` (`board_pane.py:720`). `typeset.prose_parts` (`ui/typeset/parts.py:137`) is
  "the one rule for whether such a body is markdown"; the thread skips it. Keep the provenance bar.
- **C2 — U3, drop-down rows too long.** `link_form.py:292` draws `session_menu.peer_label`
  (`session_menu.py:1155`), the whole initial prompt. `peer_label` is shared with the card and the
  thread header, so clip in the form.
- **C3 — U5, Focus moves the operator between sessions.** `FocusState.settle` (`ui/focus.py:279`)
  runs every frame in every layout (`app.py:2060`) and lands on `needs_you[index]` (`focus.py:319`),
  any session's row. Two recorded rules collide: land on the next row (archive/2026-08-10, item 4
  of "What was built", designed for TRIAGE) and never yank a session the operator chose (`focus.py`
  `OnNode`). The operator, 2026-11-20: "My thought is that, in FOCUS, I perform the function of the
  Detail but I don't get moved from session to session." So: in FOCUS the cursor moves only within
  the session's own obligations and stays on the session when it owes nothing; TRIAGE is unchanged.
  Amends 2026-10-15-ui-rework (FOCUS) and archive/2026-08-10 finding 4.
- **C4 — U6, the card's badges do not select what they announce.** `rail.py:451`
  (`_draw_badges`) has no hit target; a click is a card-body click (`rail.py:1255` → `:1304`
  `to_node`), selecting the session's oldest obligation of any kind (`focus.owed_by`,
  `focus.py:272-275`). Fix: per-badge targets, oldest of that kind, in both layouts.
- **C5 — U2** is B1. The drop-down also never shows who was left out and why; with R1 most reasons
  go, and any that stay are shown.

## D. Commands, gate, sandbox

- **D1 — "NOT CONFIRMED DEAD" on every command** (`commandrun.py:1506,1913,1943`). It fires whenever
  `/proc` cannot be read; on such a machine "no children observed" is uncheckable, so the remedy is
  saying the residual risk once per session. (§2.2, §7.10) **Measured on the operator's host
  (run, `cmd-20261120T211649Z-a3a6223ca607`, 2026-11-20):** `/proc/self/stat` exists,
  `session_members` counted its own session (one pid), and no `/proc/<pid>/stat` on the host failed
  to read or parse. So this host counts processes, and the run's warning on every command did not
  come from this host as it is today: either the run was on a host without a readable `/proc` (which
  cmd-2 now answers with one note per session), or a process present during the run could not be
  read. Not established which. **A second observation (run, 2026-11-20):** the effort probe
  `cmd-20261120T212726Z-625474a53252`, run on this host with cmd-2's wording, ended with "1
  process(es) started beside it could not be read, and MAY BE PART OF IT". So on this host a
  process present during a live CLI run can be unreadable, which fits the run's warnings better than
  a host without `/proc`. Which process, and why it could not be read, is not established.
- **D2 — command policy** (§2.2, §3 rows 8, 10, §7.3): pre-granted read-only commands (break-glass
  D4, deferred: "Leave for second"; the archived recommendation is exact strings bound to the
  directory, never loaded from a file), a structured `writes:` target beside `expects`, an optional
  reviewer pass before the operator sees a command, and a dependency preflight for builds.
  *Design first.*
- **D3 — undo path** on decisions and commands that touch accounts, permissions or infrastructure
  (§3 row 5). Decisions have a three-state `reversible`; no undo text anywhere. *Design first,*
  with D2.
- **D4 — the sandbox changed mid-run with no in-band notice** (§2.5). 2026-10-07-continue R5
  (proposed): pptmstr authors the first message after the switch, stating the new constraints.
- **D5 — git under the sandbox.** Accepted cost (2026-09-03 §8b.5), but the briefing
  (`templates.py:316-362`) says nothing, so leads rediscovered workarounds (§2.5). Add the known
  limits to the briefing.
- **D6 — worktrees** (§3 row 11, §7.8): placement is decided and built (2026-10-07 D4); a worktree
  an agent makes mid-session cannot use it; setting one up (a `.venv`, ignored config) is ruled out
  by D6 of that record and its promised notice was never built. Needs a ruling (E4).

## E. Rulings the operator gives (raised as decisions)

- **E1 — how an operator ruling reaches every lead it concerns.** Decided 12 (no leak across
  channels) leaves relay as the only path in a star; 2026-08-15 refuses copying operator prompts
  into a lead's pane; the operator cannot author a decision, only answer one (§3 rows 3, 6, §2.3,
  §7.2, the lab lead's survey rule).
  **Answered (`dq-60150a946159`):** "No. A ruling goes to the link and the sessions need to know
  how to propagate. Lean into the LLMs in this case." So no operator-authored ruling primitive, and
  Decided 12 and the 08-15 refusal stand. The work is in the leads' briefing: how a lead carries a
  ruling it read on one link to the leads it concerns on its other links — the ruling's text
  verbatim, the decision id and link it came from, marked `relayed`, and what it supersedes.
- **E2 — `dq-cc46ce1ba451` is void.** It asked about stripping Decided 12 for cross-link
  references on the premise that it caused §2.3; §2.3 was a replaced session (a new id, not a
  member). **Answered (`dq-2ebab8bd1d9e`):** "Void."
- **E3 — leads seeing links beyond their own** versus 2026-10-17 item 1, "discovery is the link".
  **Answered (`dq-9c155bbf34f9`):** "Each lead knows it's own links and can report. A survey from a
  coordinator should be able to gather a full view of the call graph." Discovery-is-the-link
  stands. Each lead gets a full report of its own links (live or closed, the peer and whether its
  session is running, mail held, owed questions), and the briefing tells a coordinator to build the
  graph by surveying its leads.
- **E4 — worktree setup** versus 2026-10-07 D6. **Answered (`dq-61b8d2b311ef`):** "pptmstr still
  guesses nothing." D6's notice is built (it holds under every reading). Asked again with the
  agent-made worktree question (`dq-3a0b437123fd`): "Let's punt on these until after we work with it
  a while". Deferred by the operator: no declared setup command, and the agent-requested worktree
  session (planning/2026-11-20-an-agent-makes-a-worktree-where-pptmstr-keeps-them.md, wtreq-1..3) is
  not built this round. The notice stands.
- **E5 — connector tools in unattended sessions** (A4). **Answered (`dq-9db2baeaa1e5`):** "Keep
  refusing. That's the point of "hands" with coordinator linkages." The code stands; 2026-09-27 §4
  is corrected. Connector work in an unattended session goes through a linked hands lead, so no
  read-only marking of connector tools is designed.

## F. Roles and the coordinator

- **F1 — a verifier role.** In this round every review ended "numbers relayed, not run": the
  reviewer role has `READ_ONLY_TOOLS` (`templates.py:88`) and no shell. A role with Bash under
  containment and no Edit or Write re-runs what a builder claims. **Found during the build
  (tpl-1):** that role cannot keep "never writes a file". Test commands are not read-only to the
  gate, under AUTONOMOUS every Bash call is approved and bounded only by the session's write region,
  and containment is per process, not per role; the `READ_ONLY_TOOLS` comment already says "a
  narrowly scoped run capability is the version worth building". Not built; *design first*
  (des-verify).
- **F2 — effort per session and per role.** The operator, 2026-11-20: "I also want the effort
  level as available on new tasks." So the New Task dialog offers an effort level for the session,
  beside its model. `Role` has `model` but no `effort` (`templates.py:92-110`). Whether the Agent
  SDK takes effort for a session and per sub-agent definition is unchecked; the record starts by
  reading the SDK. Then built-in roles name their model and effort per
  `~/Documents/2026-11-02-a-team-is-priced-by-its-roles.md`. *Design first.* **Answered
  (`dq-6713d5ea1386`):** built-in roles name their model "By alias using the latest." The role pairs
  (eff-4) are boarded when eff-0's measurement (`cmd-20261120T212726Z-625474a53252`) shows effort
  arriving.
- **F3 — templates outside the source** (that brief, question 1; a template stays "a shape and never
  a permission", 2026-09-03 §6.7). *Design first.*
- **F4 — a hands lead and a posting policy** (§1, §3 row 7, §4.5, §7.7): a lead that makes external
  writes, and which events it may post without operator-seen text. *Design first.*
  **Answered (`dq-4ca87edbada5`):** "1) Yes. agreed. 2) Edit. 3) Yes". (1) The operator may mark
  specific connector tools read-only, for attended sessions only, so they can be approved in a
  batch; unmarked connector calls are still approved on their own row. (2) A link's charter, which
  holds its posting policy, can be edited by the operator after linking, instead of relinking.
  (3) Approve-all keeps sending the other calls and leaves connector calls parked (as built in
  hands-h1).
- **F5 — connector health** (§7.11; 2026-09-27 Outstanding: `get_mcp_status` unused). *Design first.*
- **F6 — the coordinator mandate** (2026-10-21, still "concept"): this run exercised steps 2 and 3
  without them being built and hit every pitfall the record predicted. Revise it with the run's
  evidence. *Design first.*
- **F7 — contracts between leads** (§3 row 4, §4.4): the unbuilt deliverables exchange of
  2026-10-17. *Design first.* **Answered (`dq-3cc314c523f9`)**, asked whether a coordinator may
  forward a provider's published contract to a consumer on another link (stamped with its origin),
  and whether a message's "as of" may point at a message on another link (its time, not its
  content): "Yes. to both". Neither is the cross-channel leak Decided 12 refuses.
- **F8 — metrics** (§9). *Design first.*

## Found during the round

- **G1 — a session can read any file on the machine with `Read`.** builder-22 (read): the Bash
  sandbox denies reads by a list, and `Read`, `Glob`, `Grep` are gated only for pptmstr's own
  records. The run's coordinator read sibling repositories this way, so the 2026-10-21 mandate's
  step 2 "read grant" already exists for files, unscoped. **Answered (`dq-1f6de2ac836e`):** "No
  scoping. Keep it open for now". Reads stay unscoped; nothing is built. The credential-path cost
  (`Read` reaches `~/.aws`, `~/.ssh` without asking, which the Bash sandbox refuses) stands, by
  ruling.
- **G2 — link logs were readable by path.** Fixed in the link record (R9, tasks gate-1, gate-1b).
  Its cost, that a STRICT session can no longer ask the operator to approve a search of `~` or of a
  directory containing `~/.config`, and U5's two edge cases (at startup, or after the held session
  leaves the fleet, the selection takes the oldest waiting item of any session) were ratified by
  the operator (`dq-bf09ab4ddd4f`): "As built".
- **G3 — a resume whose recorded team is unknown runs as solo while the form shows the team name**
  (builder-19, read). Exists today; the templates record fixes it.
- **G4: editing a live link's charter tells only the member leads that are running** (charter-edit-b,
  2026-11-22; a lead's decision, not the operator's). The operator's edit is saved with the link and
  restored after a restart, and each running member lead is sent the new charter, quoted as the
  operator's words. A member lead that isn't running at the edit is never woken for it. It sees the
  current charter at its next `read_links` and the change in the link's history (charter-edit-h).
  Telling it later would need a per-member "untold" mark saved with the link, as closed links and
  lifts have; that wasn't built. Unchecked: a lead that is starting at the moment of the edit may
  be briefed with the old charter (charter-edit-h checks).

## Waiting on a measurement only the operator can take

- **The grant builds (commands record G1–G5)** were off the board until operator command
  `cmd-20261120T212552Z-8323fded4571` (task cmd-G0: which `gh` reads work from an empty directory)
  had run. Boarded while it waited, they held places on shared files and blocked unrelated work.
  It has run (`--repo` suffices from an empty directory; recorded in the commands record), and the
  operator answered O1–O3 (`dq-1de0e4d755c2`: "1. They need a re-review. 2. No. 3. Yes?"). The
  chain is re-boarded with persistence and presets (task plan-grants).

## Order inside the round

Builds that need no design start at once: A1 (with the link record), A2, A3, A5, A6, B1 (the link
record), B2, B6, C1, C2, C3, C4, D1, D4, D5, F1. Design records start at the same time: B3, B4, B5,
B7, D2 with D3, F2, F3, F4, F5, F6, F7, F8. Each record's build is boarded when the record is
written. Rulings E1–E5 are raised now; the work that waits on them is named in each.
