# What a coordinated run measures

**Dated:** 2026-11-20 · **Status:** partly built: `pptmstr/runmetrics.py` (added in `807c4e1`) and `scripts/run_metrics.py` (`439c96f`) compute M1–M10;
met-3, met-4 and sb-1 are not checked against the tree. Nothing here is decided by the operator; every
R is the builder's proposal and every O is open. · **Found by:** inventory item F8 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
from `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §9. · **Evidence:** the tree as it
stood while other tasks of this round were writing it. **Read**: `boardlog.py` (`PeerPosted`,
`Delivered`, `Raised`, `Answered`, `Dismissed`, `AnswerDelivered`), `boardfacts.outcomes` (the arm
that returns nothing for `CompactionObserved` and `ApprovalResolved` without writes),
`intents.CompactionObserved`, `driver.py` (`_pre_compact`, the `compact_boundary` arm,
`AgentSession.send`, `AgentSession.wake`), `waketext.WAKE_HEADING`, `model.py`
(`Snapshot.is_answered`, `_answered`, `awaiting_answer`), `channels/facts.py` (`LinkCreated`,
`LinkClosed`), `channels/log.py` (module docstring), `commandfile.py` (module docstring,
`read_command`), `sessionfile.SessionFile`, `shellscan.is_read_only`, STYLE.md §1 "Derive; do not
store"; the link record
[`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md);
the precedents named below. **Run** (read-only, one command): the entry types of one CLI transcript
on this machine (`~/.claude/projects/-home-wreel--pptmstr-worktrees-pptmstr-feat-inter-team-linking/21144193-….jsonl`),
counted with a throwaway Python one-liner, to confirm the `compact_boundary` entry's shape and that
operator prompts are `user` entries with string content. Nothing else was run, and no metric below
has been computed for any run. **Relayed**: the retrospective's own observations, and the field
names other design tasks of this round (des-msg, des-cmd, des-hands) are proposing; none of those
records was complete when this one was written.

## What was asked

The retrospective's §9, verbatim:

> - PRs per day; operator prompts per PR; commands per PR split read vs write.
> - Relays later corrected, and how many were built on before correction.
> - Rulings reversed within 24 h.
> - Time from "PR opened" to "posted for review" and to "merged".
> - Messages per resolved question; quiet messages later re-asked.
> - Compactions per day and minutes to resume.

The operator's scope for the round (relayed from the inventory): "The scope of the work was
_everything_ in the referenced documents." The operator has said nothing about metrics beyond that.

## The answer in one paragraph

Most of §9 can be computed **after a run, by a script over records that already exist**: the
board logs, the link logs, the command directories, the session files, and the CLI's own
transcripts. Two things no record holds: the operator's tool approvals and a session's restarts.
Two things live outside pptmstr entirely: pull requests (GitHub) and review posts (Slack or the
ticketing tool). Three judgements a record cannot make: whether a reply answered or only
acknowledged, whether a later ruling reversed an earlier one, and whether work rested on a relay. For
those the script lists the mechanical candidates and a reading table settles them, as r3's
`CLASSIFY` table did. Nothing proposed here is a live counter.

## Precedents

- **r3** (R3 in [the topology evidence](2026-10-17-two-leads-in-one-window-share-a-channel.md#evidence-from-the-channel-topology-research-r1-r5);
  `r3_count.py`, in git history at `1513a23`): a script over a run's files, run twice with byte-identical output, a reading
  table beside a mechanical keyword count, and every disagreement printed. Its R5 revision is the
  lesson this record leans on hardest: "an 'answered' derived as 'a reply with `re == id`' … would
  let an ack discharge a needs-answer". The store derives answered exactly that way today
  (`Snapshot._answered`: any non-withdrawn message whose `re` is the question).
- **R4 §4 item 3 and R5 §3 item 8** (both in [the topology evidence](2026-10-17-two-leads-in-one-window-share-a-channel.md#evidence-from-the-channel-topology-research-r1-r5):
  R4's "section 4 unknowns" list and R5's "R5 §3" list): coordinator queueing and context loss are
  "unmeasured in every direction"; R5 names the settling experiment as a star (a coordinator and
  three leaves) "with `CompactionObserved` counted on C".
- **The first three-lead run** ([`archive/2026-10-24-first-three-lead-run.md`](archive/2026-10-24-first-three-lead-run.md)):
  "Substantive operator prompts" per session, taken by a script merging transcripts; its "Not
  checked" says timing came "from transcript timestamps, not from the store".
- **Presences, not keystrokes** ([`2026-09-17-a-research-policy-reduces-the-orienting-burst.md`](2026-09-17-a-research-policy-reduces-the-orienting-burst.md)):
  "The quantity this branch reduces is the number of times the operator has to be present. The
  number of keystrokes is not that quantity." §9's "operator prompts per PR" is a load metric of
  the same kind, so R4 counts presences beside raw acts.

## The records a run leaves (read)

| Record | Where | What a metric can take from it |
|---|---|---|
| Board log | `sessions/<id>/board/` (`sessionfile.board_dir`), one journal record per file | `peer-posted` (`at`, `needs_answer`, `re`, `quiet`, `basis`, `link`), `concerns-delivered` (`at`, ids), `peer-retracted`, `decision-raised` (`at`, `channel`, `link`), `decision-answered` (`at`, the operator's text verbatim), `decision-dismissed`, `decision-delivered`, task records |
| Link log | `channels/<name>/<link-id>/` (`channels/log.py`) | `link-created` (`at`, `members` as session ids), `link-closed`. After link-1/link-2 (the link record's R3), the conversation moves to `messages/` under the link and peer mail stops being written to board logs |
| Command directory | `sessions/<id>/commands/<cmd-id>/` (`commandfile.py`) | `request.json` (`asked`, `reason`, `expects`, `asked_at`), `run.json` (the operator ran it), `end.json` (how it ended, including the operator's refusal), `delivered.json` |
| Session file | `sessions/<id>/session.json` | `cwd`, `model`, `template`, `created_at`, `launched_at`, `ended_at`. Replaced whole on each write, so only the latest launch is kept |
| CLI transcript | `~/.claude/projects/<slug>/<session-id>.jsonl` (the CLI's, not pptmstr's) | `user` entries with string content (prompts), `system`/`compact_boundary` entries (`timestamp`, `compactMetadata.trigger`, `preTokens`, `postTokens`, `durationMs`; shape run, above), `assistant` tool uses with names and times |

All `sessions/…` and `channels/…` paths are under `settings.config_dir()`. **A session's Bash cannot
read `sessions/`**: the sandbox denies it (inventory A3, and this session's own sandbox lists
`~/.config/pptmstr/sessions` under its read denials). So the script is run by the operator, not by
a lead in its sandbox (R2).

What is **not** on disk (read):

- **`CompactionObserved`** is an intent the store folds into `ContextSnapshot`'s count and
  `boardfacts.outcomes` writes nothing for. The store also drops it when no context poll has
  landed yet ("Dropping the event loses the count"). The CLI transcript's `compact_boundary` holds
  the same fact with more in it, so no pptmstr record is proposed for it (STYLE.md §1, "Derive; do
  not store").
- **A tool approval the operator granted.** `ApprovalResolved` reaches a board log only as
  `task-writes-accrued`, and only when it added writes to a held task. A refusal shows in the CLI
  transcript as a tool result carrying the operator's reason. An approval leaves no trace.
- **A session's restarts.** `session.json` keeps the latest `launched_at`. Whether the CLI marks a
  resume inside the transcript is unchecked (O3).

## Metric by metric

"Now" means computable from the records above as they are. "After X" names the build whose field
makes it mechanical. "Outside" means no pptmstr record can hold it.

| # | Metric (§9) | Computed from | Status |
|---|---|---|---|
| M1 | PRs per day | A GitHub export the operator runs (R7) | Outside |
| M2 | Operator prompts per PR | Numerator: CLI transcript prompts, `decision-answered`/`-dismissed`, `run.json`/refusal `end.json`. Denominator: M1 | Now, except tool approvals (no record, O1) |
| M3 | Commands per PR, read vs write | Command directories; split by `shellscan.is_read_only`, by a reading table, and after des-cmd by the asker's `writes:` | Now (two of three columns) |
| M4 | Relays later corrected; built on before correction | `peer-posted` / link messages with `basis` and `supersedes`; the recipient session's acts between the two deliveries | After link-4 (basis) and des-msg's build (supersedes); a reading table until then |
| M5 | Rulings reversed within 24 h | `decision-answered` text and times; operator prompts; relayed rulings with `supersedes` | Candidates now; the judgement is a reading table |
| M6 | PR opened → posted for review → merged | GitHub export for opened and merged; "posted" has no pptmstr record | Opened/merged outside; posted outside until des-hands records posts (O4) |
| M7 | Messages per resolved question | `peer-posted` (`needs_answer`, `re`, `quiet`), `concerns-delivered`; link messages after link-2 | Now, with an ack proxy (R5) |
| M8 | Quiet messages later re-asked | `peer-posted` `quiet` and `at`, `concerns-delivered` `at` | Now for "asked while unread"; reading for the rest |
| M9 | Compactions per day | CLI transcript `compact_boundary` | Now |
| M10 | Minutes to resume | CLI transcript: `compact_boundary` to the first non-read tool use; restarts have no record (O3) | Now for compactions, as a proxy; not for restarts |

### M1 and M6: pull requests and posts

pptmstr holds no record of a pull request. A command's `asked` string may contain `gh pr create`,
but a lead with `gh` in its own unsandboxed shell (the retrospective's hands lead) leaves no
command, so a count from commands undercounts by construction. The repositories of a run are the
session files' `cwd` values, and their remotes are a `git remote` away. The script does not fetch:
it reads a JSON file the operator produces with `gh pr list --state all --json
number,url,createdAt,mergedAt,headRefName,author` per repository (R7). Which PRs count is a choice
(O2). "Posted for review" is a post in Slack or the ticketing tool. If des-hands' posting policy
leaves a pptmstr record of a post, M6's middle leg comes from it; until then it is outside.

### M2: operator prompts, and presences

Four kinds of operator act, three on disk:

- **A prompt typed into a session.** In the lead's CLI transcript, a `user` entry whose content is
  a string, and which none of the following excludes:
  - `isMeta`;
  - `isCompactSummary`;
  - an `origin` key: the CLI's own `<task-notification>` entries carry one and are not `isMeta`;
  - text starting with `waketext.PPTMSTR_SAYS` ("This message is from pptmstr, not from the
    operator.", `runmetrics.AUTHORED_PREFIX`), the sentence `WAKE_HEADING` opens with.

  A sub-agent's transcript (`<slug>/<sid>/subagents/agent-*.jsonl`, met-2) holds no operator
  prompt and is not counted. That sentence is the only mark of pptmstr's own text that the CLI
  transcript carries. pptmstr tells a wake from a prompt by `SegmentKind.NOTICE` in its own
  transcript buffer (`AgentSession.wake`), and that buffer is not on disk. So **every message
  pptmstr authors into a session must start with the sentence**, or this metric counts it as the
  operator's (R9).

  `origin` is in the rule because of the sample transcript named in Evidence (met-1, run). Of its
  285 string-content `user` entries, 72 are `<task-notification>` entries. The rule above
  without `origin` counts all 72 as prompts. With it, the transcript gives 154 pptmstr-authored,
  72 `origin`, 1 `isCompactSummary` and 59 counted. met-1b read those 59 one by one: each is
  the operator's own words, either typed into the pane or the message a resume was started
  with.

  **What pptmstr puts into a session** (met-1b, read). `AgentSession` reaches the CLI by
  `client.query` in three methods and nowhere else: `send`, `wake` and `notify`.

  | Path | Text | Opens with the sentence | M2 |
  |---|---|---|---|
  | `run` → `send`, the opening text of a new session | `LaunchSpec.task`, typed by the operator in the launcher (`LauncherState.spec`) or given as `--task` (`app.launch_initial`) | No | Counted. The operator's own words |
  | `run` → `send`, the opening text of a resume | `LaunchSpec.message`, typed in the resume form, which is prefilled with the last text the operator sent (`fleetsync.sent`) | No | Counted. The operator's words, and one press |
  | `app._send` → `send` | The inbox's and the conversation's compose box | No | Counted. The operator's own words |
  | `app._wake` → `wake` | `waketext.wake_message` | Yes (`WAKE_HEADING`) | Excluded |
  | `run` and `_tell_policy` → `notify` | `driver.mode_change_notice` (sb-1) | Yes (`PPTMSTR_SAYS`, pinned in `test_driver`) | Excluded |

  The briefing, the template and the premises are the system prompt (`_system_prompt`), not a
  `user` entry. Tool results are `user` entries with list content. Neither is counted. Fork
  and Retry start a session from the task as recorded: the words are the operator's from
  earlier, and the press is the act, counted once. So with the tree as it stands, M2 over-counts
  nothing that pptmstr sends. A new `client.query` caller must open with the sentence or join
  this table. Not checked: how the CLI records an operator's interrupt. The sample transcript
  holds none, so an interrupt is not counted, and whether it could be is open.
- **A decision answered or dismissed**: `decision-answered`, `decision-dismissed` in the asker's
  board log.
- **A command run, refused or stopped**: `run.json`; an `end.json` whose outcome is `refused`
  (`command.Refused`, "The operator refused it"); a `stop_asked_at`. A `withdrawn` outcome is the
  agent's act and a `lapsed` one is nobody's. Whether every `cancelled` outcome's `by` is the
  operator was not read.
  - The act's time is `Run.started_at`. That is the moment the operator pressed Run, not when the
    process started: `app._approve_command` emits `CommandApproved(at=time.time())`, the store's
    `_approved` copies `at` into `Run.started_at`, and the runner starts the process after that
    (met-1b, read).
  - A run whose `approval` is `command.Granted` was made under a grant typed at launch, and
    nobody read it. It is not counted, and the source of the command figure states how many
    there were.
- **A tool approval**: no record (O1).

The count of acts is reported, and beside it the count of **presences** (R4): acts across every
session of the run, ordered by time, where an act within `G` minutes of the previous one belongs to
the same presence. `G` is a parameter, printed with the result (O5). This is 09-17's unit: three
commands approved in one sitting are one presence and three keystrokes.

"Per PR" is a run-level ratio: presences over PRs. Attributing an act to a PR needs a join no record
carries (O2).

### M3: commands, read and write

Every `request.json` in the run's sessions is a command; `run.json` says the operator ran it. Three
columns for read vs write, each printed, with every row where they disagree listed:

1. **`shellscan.is_read_only(asked)`**, pptmstr's own allowlist. Mechanical and a lower bound for
   "read": it refuses whatever it does not recognise, and `gh pr view` is not in its table.
2. **A reading table** set by one reader, as r3's `CLASSIFY` was.
3. **The asker's `writes:` field**, once des-cmd's design is built (inventory D2).

The retrospective's "readonly-check" that wrote to a staging database is the case the third column
cannot catch alone: `writes:` is the asker's claim. A row where the reader says write and the asker
said none is a finding, and the script prints it as one.

### M4: relays corrected, and built on first

A relay is a peer message whose `basis` is `relayed`. The retrospective's own run cannot be
measured this way: `send_to_peer` dropped `basis` (inventory A1), so its messages carry none, and
for that run the reading table marks relays. After link-4, `basis` is on the record.

A correction is a message whose `supersedes` names the relay, once des-msg's field is built. Until
then the script lists candidates: messages whose subject or body names an earlier message id
(`c-…`), which is the "SUPERSEDES c-…" convention the retrospective reports.

"Built on before correction" is the recipient session's acts between its delivery of the relay
(`concerns-delivered`, or the link record's read mark) and its delivery of the correction: tasks
declared and claimed (board log), commands asked (`request.json`), messages sent. The script prints
that window and those acts. Whether an act rested on the relay is the reader's call.

### M5: rulings reversed within 24 h

A ruling reaches the records in three ways: a decision's answer (`decision-answered`, verbatim), a
prompt typed into a pane (the retrospective's free-text "GO", §3 row 3), and a relay of either
(prop-1's briefing has a relayed ruling name its decision id and link). A decision cannot be
answered twice, so a reversal is always a second record. The script lists pairs within 24 h on the
same link or session: two answered decisions, and a relayed ruling with a later `supersedes`. A
reading table says which pairs are reversals. No field proposed this round links one decision to
another (O6).

### M7: messages per resolved question

A question is a `needs_answer` peer message. Its thread is every message whose `re` chain reaches
it. Two resolutions are reported, because r3's revision showed they differ:

- **pptmstr's**: the first non-withdrawn message from the recipient's session whose `re` is the
  question (`Snapshot._answered`). An ack discharges it.
- **substantive**: the first such message that is not an ack. Mechanically the script uses
  "not `quiet`" as the proxy (the retrospective's leads sent acks quiet, §2.1), and the reading table
  corrects it.

For each: messages on the link, both directions, from the question to its resolution, and the
latency. Questions never resolved are counted, not dropped.

### M8: quiet messages later re-asked

For a quiet message from A to B, a later `needs_answer` message from B to A is a candidate re-ask.
One case is mechanical: **B asked while the quiet message was still unread** (B's `at` is earlier
than the quiet message's delivery, or it was never delivered). That is the retrospective's
redundant round trip exactly, and the records prove it. A re-ask after B had read it is listed for
the reader, since only reading says whether it asked the same thing.

### M9 and M10: compactions and resuming

Compactions per day are the CLI transcript's `compact_boundary` entries per session per calendar day,
with `trigger` and `durationMs` (the CLI's own time spent compacting). The run's sub-agents'
compactions are reported apart from the leads'. Whether the CLI writes sub-agent transcripts beside
the session's was not checked.

"Minutes to resume" has no record of its own. The proxy (R6) is the time from a `compact_boundary`
to the session's first tool use outside a fixed read set (`Read`, `Grep`, `Glob`, `ToolSearch`,
and pptmstr's `read_*`, `why_blocked` and `ready` tools), with the number of reads in between. The
retrospective's resume sequence, "reread file, then `read_peer_messages`, `read_inbox`,
`read_board`, `read_commands`, `read_decisions`, then reconcile", is exactly that interval. A resume
after a restart has no record to start from (O3).

## Proposals

- **R1 — metrics are a script run after a run, not live counters.** Every fact §9 needs that pptmstr
  holds is already in an append-only record. A counter would be new state with restore rules, and
  a stored duplicate of a derivable fact is what STYLE.md §1 forbids. Nothing in the app acts on a
  metric, so nothing needs one live. Where a fact has no record (O1, O3), the answer is a record of
  the fact, never a counter of it.
- **R2 — the operator runs it.** The script reads `sessions/`, which a session's Bash cannot (A3).
  A lead that wants its run measured asks for the command with `request_command`; the script writes
  its report to a path given on the command line, so the full report does not depend on
  `read_commands`' tail.
- **R3 — a run is named by one session id, and its members are found from link logs.** The
  members are the closure of `link-created` `members` over links that were live at any point in
  the run's window, starting from the named session. The operator may add or exclude ids on the
  command line. The window is from the earliest member's `created_at` to the latest record, unless
  given.
  - Built (met-1b): `RunRecords.created` carries the members' `created_at`.
  - A record timed before its own session's `created_at` falls outside that session's lifetime.
    A session whose file states none is measured against the run's start. Such a record is
    counted in `Window.outside`, named in the window's source, and moves neither end: one record
    with a bogus `at` of 1 had made M1's days 20718.
  - Nothing bounds a lifetime from above, because `session.json` keeps only the latest launch's
    end. A record timed in the future still stretches the window.
  - With no `created_at` given, the window is the earliest to the latest record, and its source
    says so.
- **R4 — acts and presences are both reported**, with `G` printed (M2).
- **R5 — every "answered" is reported twice**, pptmstr's and the substantive one (M7).
- **R6 — "minutes to resume" is named as a proxy** wherever it is printed (M10).
- **R7 — what lives outside pptmstr comes in as a file the operator produces**, never fetched by
  the script: the GitHub export for M1 and M6. The script states what it was given, and a metric
  whose input is absent prints "no input", not zero.
- **R8 — the script reads through pptmstr's own readers**: `journal.files.read` with
  `boardlog.KINDS` and the channel kinds, `commandfile.read_command`, `sessionfile.read`. So it
  sees a log exactly as a restore does, and a record it cannot place is counted as `Unrecognised`
  and printed, never skipped. It reads both homes of peer mail: board logs for links made before
  link-2, the link's `messages/` after (the link record's R8).
- **R9 — every message pptmstr authors into a session starts with `WAKE_HEADING`**, or a heading
  that starts the same way. This is what keeps M2 honest, and it binds sb-1's in-band notice.
- **R10 — every printed figure names its record, or says "no record"**, and every reading-table
  figure says "read" beside the mechanical one, with disagreements listed, as r3 did. A pure core
  returns each metric as a value carrying its source, so the report cannot print a figure without
  one.

## Open

- **O1 — tool approvals.** Record each approval the operator resolves (a new board-log kind,
  `approval-resolved`, with `at`, the node and approved or refused), or leave M2 without them. The
  case for: in a reviewed session approvals are most of the operator's presences, and 09-17's whole
  argument is about them. The case against: the board log holds board facts, and this is the first
  record that would exist for measurement only. Not proposed for this round's build.
- **O2 — which PRs count, and per-PR attribution.** All PRs created in the run's repositories inside
  the window, or only those whose branch a run command or session pushed. And whether "per PR" is
  ever more than a run-level ratio: a command or prompt names no PR, so attribution would need a
  field (a `pr:` on commands, or tasks naming one) that nobody has asked for.
- **O3 — restarts.** Does the CLI transcript mark a resume? `scripts/verify_resume_append.py`
  concerns the same launches and could be extended to say. If it does not, a launch journal under
  `sessions/<id>/` (one record per launch, never replaced) is the smallest record that would.
- **O4 — "posted for review"** depends on whether des-hands' posting policy writes a pptmstr record of
  each post.
- **O5 — `G`**, the gap that separates two presences. Ten minutes is a guess; the first run of the
  script should print the distribution of gaps between acts so that the value is chosen from data.
- **O6 — a decision that supersedes a decision.** Not asked for this round. Without it M5 stays a
  reading-table metric.
- **O7 — measuring the retrospective's own run.** Its session ids are the operator's to give. Its
  records predate A1 and the link record, so M4 and M7 for it rest on the board logs and reading.

## Not doing

- Live counters, a metrics pane, or a metric in any agent's tool reply (R1).
- Fetching from GitHub, Slack or the ticketing tool (R7).
- Any per-PR join beyond a run-level ratio (O2).
- A pptmstr record of compactions: the CLI already keeps one with more in it.

## Build plan

The script's pure core can start at once against today's records. Reading link messages waits on
link-2's format, and each new field is read once its build lands.

| Task | Writes | Must not break |
|---|---|---|
| **met-1** — `runmetrics`: a pure core taking decoded records (board facts, link facts, commands, CLI transcript entries, a PR export, a reading table) and returning M1-M10, each value carrying the record it came from or "no record" (R4-R6, R10) | `pptmstr/runmetrics.py`, `tests/test_runmetrics.py` | No metric is returned without its source, and a metric whose input is absent is "no input", never zero. |
| **met-2** — `scripts/run_metrics.py`: finds a run's sessions from link logs (R3), reads through pptmstr's readers (R8) and the CLI transcripts, takes the PR export and reading table as files (R7), writes the report to a given path (R2). Waits on met-1 and link-2 | `scripts/run_metrics.py`, `tests/test_run_metrics_script.py` | It writes nothing under the config directory or `~/.claude`, and it counts every record it cannot place. |
| **met-3** — read `basis`, `supersedes`, and `writes:` once link-4, des-msg's build and des-cmd's build land. Waits on each | `pptmstr/runmetrics.py`, `tests/test_runmetrics.py` | A run recorded before a field existed reports that metric from the reading table, not as zero. |
| **met-4** — the first measured run (O7): the operator runs met-2 on a run's sessions; the result is recorded with r3's classes | `planning/<date>-<run>-metrics.md` and its reading table | Every figure is marked run or read, and the command that produced it is named. |
| **sb-1 (existing)** — R9 applies to its in-band notice | as boarded | as boarded |

O1 and O3 each become a task only if answered for a record.
