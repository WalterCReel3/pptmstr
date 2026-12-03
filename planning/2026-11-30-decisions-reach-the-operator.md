# A decision reaches the operator standing on its own

**Dated:** 2026-11-30 · **Status:** R1–R8 built in `e9502f8`; R9 (the approval journal) is not built
(`runmetrics._NO_APPROVALS` says it is not approved for building) and R10 is a briefing change not checked
against the tree. Every R below was the builder's proposal; nothing in it is the operator's ruling
except what is quoted as theirs. · **Board task:**
`des-decide` (this design record) · **Requested by:** the operator, relayed by the coordinator in
message `c-5dfeceff91fe` (the request for this record) on the link `#coordinator-feature`; this
builder could not open that message and works from the task's copy of it (**relayed**).
**Engages:**
[`2026-11-20-what-a-coordinated-run-measures.md`](2026-11-20-what-a-coordinated-run-measures.md)
(the metrics design boarded as `des-metrics`, whose figures are numbered M1–M10),
[`2026-10-21-a-coordinator-session-holds-a-mandate.md`](2026-10-21-a-coordinator-session-holds-a-mandate.md)
(whose build-plan row "M3" is the operator-load baseline built from `des-metrics`; it is a
*different* M3 from the metrics record's "M3, commands read vs write" — see "Labels collide",
below), [`2026-10-17-two-leads-in-one-window-share-a-channel.md`](2026-10-17-two-leads-in-one-window-share-a-channel.md)
(its Decided 12: what a channel decision may be read by),
[`2026-11-20-fleet-search.md`](2026-11-20-fleet-search.md) (the search whose hits this reuses),
[`archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md`](archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md)
(how a link in a reply is followed), and
[`2026-08-15-a-task-reaches-the-board-without-a-decision.md`](2026-08-15-a-task-reaches-the-board-without-a-decision.md)
(the splash run that cost eight agents because nothing asked the operator).

**Basis key.** **read**: established by reading the named file or record in this worktree;
nothing executed. **run**: executed here and the output read. **relayed**: from the task's text,
the coordinator, or `HANDOFF-2026-11-24.md` (the lead's own running notes), not checked here.
The only commands run were read-only (`grep`, `sed`, `ls`, `git status`, `git log --oneline`),
so nothing below is marked **run** about pptmstr's behaviour: no metric has been computed, no
tool was called with the proposed fields, and no pane was drawn.

---

## The problem, in the operator's words (relayed)

> decision points are often presented in a very terse way that assumes the operator is capable
> of holding a lot of context between teams. This needs to be remedied. Many times you come with
> cryptic design and task IDs (A4, vec-crt, D12) without the orienting text that _should_ go
> along with it so that a human user can reorient. Worse, sometimes these decision points are
> based off of agent to agent exchanges where the context is genuinely missing from the
> operator.

> knowing that pptmstr is an orchestrator and spreads the attention of a human operator thin

Scope, also the operator's: "Let's just design layer 2 and 3 for now. However layer 1 item 2
should take some thought and consider downstream errors or problems from that stance or
wording." Layer 1 is briefing (what agents are told). Layer 2 is what pptmstr enforces. Layer 3 is
measuring the cost. Layer 1 item 2 is a proposed briefing rule, analysed in Part C and not worded
into any template.

## The answer in one paragraph

pptmstr already refuses a decision with no question or no `if_unanswered` (read:
`bus.raise_decision`). It does not ask for what an absent reader needs most: what the situation is,
what each choice means **for the operator**, and which agent-to-agent exchanges the question rests
on. Part A adds those three as required fields, refused when missing; glosses every id the store
can resolve with its title in the operator's panes only, and opens the item from there; and says
how a coordinator points at a lead's decision instead of raising a copy of it. Part B adds figures
to the existing metrics script (`scripts/run_metrics.py`, built) for how often the operator is
asked, how long each request waits, and how often the text failed to stand alone; and it says how a
coordinator should batch what it *presents* while never delaying what is *raised*. Part C finds the
"do everything that isn't blocked" rule worth adopting only in a narrowed wording, given at the end
of Part C.

---

# Part A — Layer 2: what pptmstr enforces

## A.1 What `raise_decision` holds today (read)

From `pptmstr/bus.py` (`raise_decision`, `RAISE_DECISION`), `pptmstr/model.py` (`Decision`,
`MAX_DECISION_TEXT_CHARS = 1_000`, `MAX_DECISION_UNDO_CHARS = 300`,
`MAX_OPEN_DECISIONS_PER_ASKER = 8`), `pptmstr/boardlog.py` (`Raised`), and
`pptmstr/ui/decision_view.py` (`sections`, `draw_row`):

| Field | Schema | Handler | What it covers of the operator's ask |
|---|---|---|---|
| `question` | required | refused if blank | The ask. Not the situation. |
| `standing` | required | `'operators'` (undecided, work waits) or `'taken'` (decided, asks ratification) | Says whether the operator is being asked or told. |
| `if_unanswered` | required | refused if blank ("Say it even when it is 'I stop here'") | **The default.** Already enforced as present; its quality is not checkable (A.2, R4). |
| `blocks` | optional | each id checked against the asker's board; `[]` is the statement "blocks nothing" | What waits. Not what it means for the operator. |
| `evidence` | optional | length only | "What is known … and how you know it". Closest to "sources", but free text: an id in it is neither checked nor openable. |
| `recommendation` | optional | length only | Drawn last, apart from evidence (`Decision` docstring). |
| `reversible`, `undo` | optional | three-valued; undo ≤ 300 chars | Part of one option's consequence (the cost of undoing), not the options. |
| `channel` | optional, leads only | must name a live link | Makes the decision readable by the lead at the other end of that link (A.5). |

Each text is at most 1,000 characters. `decision_view.sections` draws, in order: what the asker
asks, the tasks it blocks, what happens if unanswered, the undo, the evidence, the recommendation.
Nothing in that order tells a reader who was not there what is going on before asking them to
choose.

**Gaps against the operator's four requirements:**

1. *Situation in plain words* — no field. `question` is the ask; `evidence` is the facts.
2. *Each option's consequence for the operator* — no field. Options exist only inside prose.
3. *Sources the operator didn't witness* — no field. An id written into `evidence` is unchecked
   text.
4. *A real default if unanswered* — present and refused when blank.

## A.2 Required fields (proposals R1–R5)

- **R1 — `situation`, required, refused when blank.** Described to the model as: "What this is
  about, for an operator who saw none of it: what was being done, what happened, and why it reaches
  the operator now. Name what each id is." Capped at `MAX_DECISION_TEXT_CHARS`. Drawn **first**,
  above the question, under a heading the application writes ("what is going on, as {role} tells
  it").
  *Why a new field and not a stricter `evidence`:* evidence is "what is known and how", and the
  record keeps it apart from the recommendation on purpose (`Decision` docstring). Orientation is a
  third kind of text, and the operator reads it before either.

- **R2 — `options`, required: two to four entries, each `{choice, consequence}`, both non-blank.**
  `consequence` is described as "what changes for the operator if this is chosen: what they must do
  next, what gets built or stays unbuilt, what it costs, what cannot be undone". Each consequence is
  capped at `MAX_DECISION_UNDO_CHARS` (300), so four options cost the operator at most about as much
  reading as one long text. A `'taken'` decision gives at least "keep it" and "reverse it", and the
  reverse option's consequence is where the cost of undoing is stated; `undo` stays as the *how*.
  Fewer than two, or more than four, is refused with the count.
  *Why a cap of four:* a decision with five live options is a design discussion, and
  `raise_decision` already says "It is a question and not a document". More than four is refused
  with "put the comparison in a file and name the path in `sources`".

- **R3 — `sources`, required; `[]` is accepted as a statement.** The ids of what the decision rests
  on that the operator may not have seen: messages (`c-…`), decisions (`dq-…`), commands (`cmd-…`),
  tasks, and file paths. It follows `blocks`' precedent exactly (read: `_stated_blocks`, and the
  `blocks` schema accepting a bare string): **omitting it is refused; `[]` is filed and drawn as
  "rests on nothing the operator did not see"**. Each id is checked against what the asker can
  itself read (its own mail and links, its board, its session's commands, decisions it can read),
  and an id it cannot read is refused as unknown, as an unlisted `blocks` id is. A path is not
  checked: it is drawn as "named, not checked", because the handler's working directory is not the
  asker's.
  *Why `[]` and not "at least one":* most decisions inside one team rest on nothing the operator
  missed, and requiring one would teach agents to cite filler — the reason `Decision`'s docstring
  gives for not refusing a reversible decision with no undo. `[]` is still the asker's explicit
  claim, and Part B counts the claims that look false (M15).

- **R4 — `if_unanswered` stays as it is.** It is already refused when blank. A check of whether a
  default is *real* (an action, not "I wait") would be a word filter, and every word filter here
  teaches agents the words. What changes is the drawing: the row shows it as "if you do not answer:
  …" directly under the question, because in an unattended session it is what will happen (read:
  the AUTONOMOUS briefing in `templates.py`, "what you write in `if_unanswered` is then what
  happens").

- **R5 — `standing: 'taken'` with `reversible: false` is refused.** "A decision that cannot be
  undone cannot be ratified after the fact: raise it as `'operators'` and wait." This is not in the
  operator's list. It comes from Part C (risk 2, approval by fait accompli), and it is the one guard
  from that analysis pptmstr can check rather than brief. Its evidence is
  `dq-74114bbae294` (the A6 fix changed to an inline notice of changed tools), which was raised as
  already taken and ratified "Yes, this is fine" (relayed: `HANDOFF-2026-11-24.md`, 13:10 UTC
  entry). That one was reversible and was ratified; R5 would not have refused it.

**Refusal shape.** Every refusal starts "The decision was NOT raised." and names the field, as the
existing ones do (read: `raise_decision`). Schema-level `required` lists all of `question`,
`standing`, `if_unanswered`, `situation`, `options` and `sources` (read: `_schema(..., required=…)`;
the 2026-08-13 archive record is why optional arguments are declared deliberately).

**Records restored from before the fields.** `boardlog.Raised` gains `situation`, `options` and
`sources` with empty defaults, as it gained `undo`. A decision restored without them is drawn with
"(raised before this field existed)" under each heading, never with an empty body that reads as
"nothing to say". The board log's format only grows (read: the mandate record, "Not checked").

**Alternatives, and why not:**

- *One required free-text "context" field.* Cheaper, and it collapses situation, options and
  sources into prose again. The operator's complaint is precisely about prose that assumes context.
  Options with consequences are the structure an absent reader scans first.
- *Refuse any id in the texts that is not glossed in words beside it.* Not checkable: "vec-crt (the
  CRT vector display task)" and "vec-crt (see above)" are the same shape to a regex. The pane
  glosses resolvable ids itself (A.3); labels it cannot resolve are briefing's (A.3, "Labels
  collide").
- *Warn instead of refuse.* The task asks for refusal "the way a malformed message is", and a
  warning in a tool reply is read by the agent, not the operator. A refused call costs one retry;
  a terse decision costs the operator a reorientation every time it is read.

## A.3 Ids glossed in the operator's pane (proposal R6)

**R6 — every id the store can resolve is drawn with what it names, in the operator's panes only.**
A pure projection, `idgloss` (name proposed), takes a snapshot and a text and returns spans: plain
text, or a glossed id carrying a fleet-search `Hit`. It is deterministic, runs no agent, reads only
the store, and writes nothing back.

- **What it resolves (read: `pptmstr/ids.py`).** Minted forms by exact pattern: decisions
  (`dq-` + 12 hex), messages (`c-` + 12 hex), commands (`cmd-<UTC stamp>-` + 12 hex), tasks named
  by pptmstr (`t-` + 8 hex). Agent-chosen task ids (`des-decide`, `sf-a1c`) are matched as whole
  tokens equal to a task id the store holds; the task map is fleet-wide (read: the comment on
  `addresses.FOREIGN`), so one id names one task. Uniqueness across sessions is inferred from that
  map, not checked here.
- **What a gloss says.** The text `fleetsearch.Hit.label` already defines as "what the item is
  titled by where it is drawn": a task's title, a decision's question, a message's subject, a
  command's asked text — clipped to one line, drawn after the id in the application's own style so
  it is never mistaken for the author's words (read: `decision_view` module docstring, "Whose words
  a line is"). Shape, with an invented question: `dq-0123456789ab — "Ship the inline tools
  notice uncapped?"`.
- **What it opens.** A click goes where a fleet-search hit goes, through `fleet_find.choose`
  (read), which focuses the session and opens the item. Messages need one addition: `fleetsearch.Kind`
  has `NOTE` (a team concern) and `LINK` (a whole thread) but no single peer message, so a
  `MESSAGE` kind, or a `LINK` hit that carries the message id to scroll to, is part of the build.
- **What it cannot resolve, it says so.** An id of a session whose board is not in the store
  (`fleetsearch.Found.unloaded`: a recalled card) is drawn as "(not loaded in this window)". An id
  that matches a form and names nothing the store holds is drawn as "(nothing here answers to
  this id)", following `addresses.UNKNOWN`'s rule of saying only what is known.
- **Where it is drawn.** Decision rows and DETAIL, command rows, board notes, DETAIL's link thread,
  and the transcript pane's prose. Prose in the transcript is typeset markdown, so there it is a
  rule beside `gate._bare_addresses` (read: the 2026-10-20 record) producing an in-app link that
  `links.follow` never sees — the allow-list for the system opener stays http, https and mailto.
  Literal text (tool output, prompts) is not glossed, as it is not linked today.
- **What it never does.** The gloss is drawn and never stored, sent, or copied into a record. STYLE
  §3 holds text pptmstr reuses "as it arrived"; a gloss in stored text would be a second copy of a
  title that can change (a task's title is replaced with its specification).
- **Cost.** A regex over every drawn prose text per frame. It is cached on `snap.seq` and the text,
  as `fleet_find` caches its results (read: `FleetFind.results`).

**Decided 12 is untouched.** Decided 12 of
[`2026-10-17-two-leads-in-one-window-share-a-channel.md`](2026-10-17-two-leads-in-one-window-share-a-channel.md)
says "A channel decision is readable by the channel's members", and "No leak across channels: a lead
on two channels doesn't carry a decision from one into the other" (read). Its later qualification,
that agents do not read across links, stands by `dq-2ebab8bd1d9e` (the operator voiding a proposal to
strip Decided 12 for cross-link references; relayed from the mandate record). R6 is drawn for the
operator, who already sees every session in the window. No agent's tool reply changes, and no agent
learns a title it could not already read.

**Labels collide, so the pane cannot resolve them.** The operator's examples were "A4, vec-crt,
D12". `vec-crt` is a task id and R6 resolves it. `A4` and `D12` are labels inside planning records,
and the same label means different things in different records (read): "A3" is "the sandbox denies
`sessions/`" in the metrics record's citations of the retrospective inventory, and "an operator's
message says whether it was delivered" in
[`2026-11-29-a-session-never-fails-silently.md`](2026-11-29-a-session-never-fails-silently.md).
"M3" is "commands per PR, read vs write" in the metrics record and "the operator-load baseline" in
the mandate record's build plan, and this record's own Part B numbers continue the metrics record's
series to avoid adding a third. No deterministic rule can pick the record a bare label belongs to.
That is layer 1's to brief ("never a bare label: say the record and what it is"), and layer 3's to
count (M14's reading table).

**Planning-record names** are not glossed in the first build. In this tree a record's file name is
already a sentence (`2026-11-30-where-the-silent-failures-came-from.md`), and a title read from disk
on the frame path is the kind of IO `2026-11-09-ui-saves-leave-the-frame.md` moved off it. A record
name in prose becomes openable (it opens the file), which is the half of the ask that needs no read.

## A.4 The source conversation opens from the row (proposal R7)

**R7 — a decision's DETAIL lists its `sources`, each glossed by R6 and openable.** A message opens
in DETAIL's link thread at that message, or the board's note for a team concern. A command opens
its row. A task opens on its board. A decision opens its own row. A path is shown as named. The
inbox row shows the count: "rests on 3 items you may not have seen — DETAIL lists them".

*Alternative, not taken:* copying the messages' text into the decision. It would make the decision
long, would freeze a copy of text that may later be superseded (the link record's `supersedes`),
and would put one link's content into a record a second channel member can read, which is exactly
the carry Decided 12 refuses.

## A.5 A decision is raised where its context lives (proposal R8)

**R8 — the session whose work waits raises the decision; a coordinator points at it and never
raises a copy.**

How a coordinator references another session's decision, using what exists (read: `raise_decision`,
`read_decisions` descriptions in `bus.py`):

1. The lead raises it with `channel` naming its link to the coordinator. The coordinator can then
   read it and its answer with `read_decisions`, and pptmstr wakes it when it is raised and when the
   operator answers or dismisses it.
2. The coordinator names its id in its own reply to the operator. R6 glosses it and opens the lead's
   row. The operator answers once, in the lead's row, and the answer wakes both members (Decided 12,
   second half).
3. A coordinator raises decisions only about its own work, such as which lead to route something to.

**Enforced part:** `raise_decision` refuses a `sources` entry naming a decision that is still open:
"That decision is already in front of the operator. Name its id in your reply instead." The asker can
only cite a decision it can read (R3), so the refusal tells it nothing new about any other channel.

**Not enforceable, and left to briefing:** a coordinator retelling a lead's decision in its own words
with no id at all. Part B counts the trace it leaves (M15: decisions whose `sources` cite only peer
messages and whose `blocks` is empty).

**A limit this record does not change.** A decision on the link between lead A and the coordinator
is not carried to lead B, even when it bears on B's work (Decided 12). The operator's answer, once
given, may be carried as a relayed ruling: `dq-60150a946159` (the operator's ruling that "A ruling
goes to the link and the sessions need to know how to propagate"; relayed from the mandate record).
An open question may not be carried that way. If B's work waits on the question, B's lead raises its
own decision citing what it was told, and R3's `sources` names the message.

*Alternatives, not taken:*

- *A `refers_to` field on a coordinator's own decision.* This makes two rows for one question, and
  two answers are possible.
- *pptmstr copying the lead's decision into the coordinator's queue.* This makes a second home for
  one record, and it leaks across channels when the coordinator holds several.

---

# Part B — Layer 3: measuring the cost

## B.1 What exists to build on (read)

- `pptmstr/runmetrics.py` and `scripts/run_metrics.py` are built: met-1 and met-2 of the metrics
  record (`git log --oneline` on those paths: `439c96f`, `807c4e1`; run). Every figure is
  `Measured` with its source, `NoInput`, or `NoRecord` (`runmetrics` docstring, R10).
- **No run has been measured yet.** met-4, the first measured run, would leave
  `planning/<date>-<run>-metrics.md`, and `ls planning` shows none (run). So **this record cites no
  figure for any metric**; the counts below come from board text and the handoff file, and each
  names its source.
- The records (read: `boardlog.Raised`, `Answered`, `Dismissed`, `Retracted`; `boardfacts`,
  "Times are the store's" and `Fact.on_the_wall`): decisions are filed in the asker's board log with
  **wall-clock** `at` on raise, answer, dismissal, and withdrawal. Commands have `request.json`
  (`asked_at`), `run.json`, and `end.json` (metrics record, "The records a run leaves"). A run's
  start is `Run.started_at`, the moment the operator pressed Run.
- **Tool approvals leave no record.** This is the metrics record's O1, still open. An approval
  shows nowhere; a refusal shows only in the CLI transcript.

## B.2 Figures (proposals M11–M16, continuing the metrics record's numbering)

Each is added to `runmetrics` as a pure figure carrying its source, and printed by the existing
script. "Presence" is the metrics record's R4 unit: acts within `G` minutes of each other.

| # | Figure | Computed from | Status |
|---|---|---|---|
| M11 | Requests to the operator per hour: decisions raised, commands asked, tool approvals, per session and per run, and per presence | `decision-raised` `at` (board logs); `request.json` `asked_at` (command directories); approvals: **no record** (O1) | Now, except approvals |
| M12 | Time each waited: decision raised → answered, dismissed or withdrawn; command asked → run, refused, withdrawn or lapsed. Each split into time waited **while the operator was present** and **while away**; open at the run's end counted as censored, never dropped | board logs; `request.json`, `run.json`, `end.json`; presences from M2's acts | Now, except approvals |
| M13 | Queue depth when the operator arrives: open decisions and commands at the first act of each presence | the intervals of M12 | Now |
| M14 | Text that did not stand alone, as proxies: (a) an answer containing a question mark; (b) a reversal candidate (M5's pairs); (c) a decision dismissed; (d) an operator prompt in any session, between a decision's raise and its answer, that names its id or its asker's session. A reading table settles each, as r3's did | `decision-answered` verbatim text; M5; `decision-dismissed`; CLI transcript prompts | Candidates now; the judgement is read |
| M15 | Layer 2's own cost: `raise_decision` calls refused, by reason; decisions filed with `sources: []` whose asker was handed a peer message in the preceding hour; decisions on a coordinator with `blocks: []` citing only peer messages (R8's trace) | CLI transcript tool results beginning "The decision was NOT raised." (a refused call leaves no board record); board logs; `concerns-delivered` | Now for refusals; the rest after R3 |
| M16 | Work built ahead of an answer: tasks whose specification or notes name a still-open decision id, and which were withdrawn, re-declared or amended after its answer | board log task records; decision times | After Part C's labelling convention; a reading table until then |

**M14 (a) is a proxy and says so.** An answer that asks a question shows the text did not stand
alone, *or* that the operator wanted something the asker could not have known. Only reading tells
them apart. As with R5 of the metrics record (an ack discharging a question), the mechanical figure
and the read figure are both printed, with every disagreement listed.

**O1 is now worth recording, outside the board log.** The metrics record left tool approvals
unrecorded because "the board log holds board facts, and this is the first record that would exist
for measurement only". Layer 3's main question, how often the operator is asked, is mostly approvals
in a reviewed session; the 2026-09-17 record's "presences, not keystrokes" argument is about them.
Commands already have their own directory beside the board log. **Proposal R9:** an approval journal
under `sessions/<id>/approvals/`, one record per resolved approval (`at`, node, tool name, approved
or refused, edited or not). This avoids the board-log objection. It is new behaviour, so it goes to
the operator before it is boarded (`HANDOFF-2026-11-24.md`, standing instructions; relayed).

## B.3 Batching to natural breaks (proposal R10)

**R10 — raise at once; present in batches.** These are two different acts, and only presenting is
batched.

- **Raising is never delayed.** A decision held in an agent's context until a break is lost when
  the context is compacted. The lead's own note says "after compaction I had NOT read
  #coordinator-feature. Found unanswered c-775568252d56" (the typecheck-all question; relayed:
  `HANDOFF-2026-11-24.md`, the 13:30 UTC entry). The record is what survives, so it exists at once.
  This is also Part C's "queued straight away".
- **Presenting is batched by the coordinator**, at three breaks it can see:
  1. when the operator writes to it (a presence begins), its reply opens with the open decisions;
  2. when a gate task completes or a round ends;
  3. never on a single raise. The coordinator is woken for every channel decision (read:
     `read_decisions`' description), and that wake is for its own bookkeeping, not for forwarding.
- **Order within a batch** comes from what the records already say. Decisions that block tasks come
  first, irreversible before reversible, then by age. No priority field is added: STYLE §1, "Derive;
  do not store".
- **What the numbers decide.** They do not set a live threshold; nothing in the app reads a metric
  (metrics record, R1). They set the briefing's parameters after a measured run:
  - `G`, the presence gap, from the distribution of gaps the metrics record's O5 asks for.
  - If M12 shows most waiting happens while the operator is **away**, batching cannot help; the cost
    is absence, and the lever is `if_unanswered`.
  - If waiting is high while the operator is **present**, the operator did not see or could not
    choose. Batching and R6/R7 are the lever.
  - If M14's rate rises with M13's depth, batches are too large and should be split.
  - No threshold is proposed before a run has been measured.

*Alternative, not taken:* pptmstr suppressing a decision's row until a break. The queue is the
operator's, and hiding rows from it is the opposite of the operator's complaint.

---

# Part C — Layer 1, item 2: the "do everything that isn't blocked" rule

## C.1 The rule as proposed (relayed)

> Do everything that isn't blocked first. Never leave important work waiting on the operator when
> part of it can go ahead. Anything only they can do gets queued straight away as a command request
> or a decision, never as a sentence in a planning document.

Its occasion (relayed): this morning the silent-failure fixes, A1–A6 of
[`2026-11-29-a-session-never-fails-silently.md`](2026-11-29-a-session-never-fails-silently.md),
stopped at design, waiting on probes that blocked only one of six. The handoff's morning state reads
"Designed, not built: A1–A6 … It needs operator probes: the A2 timeout on 2.1.300, A4 mid-turn
delivery, A6 ToolSearch" (read: `HANDOFF-2026-11-24.md`). It names three probes. The record's own
ordering section says only A6 needs the operator's probe before building (read). So the stop was a
lead's reading, not the record's.

## C.2 What already says something like it (read)

The AUTONOMOUS briefing in `pptmstr/templates.py` already says: "Settle on your own what would
otherwise sit stopped, and nothing more", and "A question raised and left is work stopped rather than
work paused". It also says to record a settled decision "wherever this tree records decisions". That
is a planning document, and it is right for a decision the team may settle. The proposed rule's "never
as a sentence in a planning document" is about what **only the operator** may settle. The two do not
conflict, but a lead reading both needs that distinction said. The code comment above that block
explains why the block is withheld from STRICT and PERMISSIVE: "it is the belief that makes an agent
stop waiting, which is the one place a wrong word here is expensive". The proposed rule has the same
property in every policy.

## C.3 The record has evidence on both sides

**For the rule (it was needed):**

- The probes were requested and work went on while they ran. `sf-probes` (probe scripts for A4 and
  A6) filed `cmd-20261130T125204Z-375206b4d261` and `cmd-20261130T125353Z-0a9c7ccdf099`. `sf-a1`
  (a stop is told on every link), `sf-a2` (an abandoned approval reaches the operator) and `sf-a5`
  (read_links shows liveness) were built in the same window. Source: read_board's rows for those
  tasks and their notes, and the handoff's 13:10–14:30 UTC entries (relayed).
- Operator-only items written as sentences are real. The handoff's sections "Operator decisions
  outstanding" and "Open for the operator" list questions that are not decision records (read). One
  of them is "Operator to ratify: older-file names-only notice on first resume after deploy" (the
  entry recording `rv-sf-a6`, the review of the tools-changed notice). A sentence in a file is answered only when the operator happens to read that
  file.

**Against it, or for guarding it (this round's costs):**

- **Built ahead, then reworked.** The A4 probe measured that a mid-turn prompt is consumed beside a
  tool result and never acted on. After that, `sf-a3` (operator message receipts) was amended to v2,
  and `sf-outbox` (the Outbox modelled a mid-turn prompt as its own turn, true of CLI 2.1.226, not
  2.1.300) was declared to correct an assumption already built (relayed: handoff 13:30 UTC onward).
  `sf-a4` (a wake re-checked at delivery), built ahead, was kept. The cost of building ahead was
  real and bounded: one amendment and one corrective task.
- **Completed before reading the lead's reply.** `sf-a5b` (report a wake the pool drops) was
  withdrawn and replaced by `sf-a5c`. Its reason: "same two items plus three lead decisions sf-a5
  completed before reading" (read: `read_task("sf-a5b")`). This is the rule's failure mode in
  miniature: an agent finishing fast instead of reading a reply already sent.
- **A dependency misjudged.** `sf-a1b` (no "peer stopped" before startup restore) was withdrawn
  because "its touches did not name pptmstr/driver.py or tests/test_driver.py … so the board could
  not keep it apart from sf-a6" (read: `read_task("sf-a1b")`). The task's text says the lead asserted
  "safe by board order" for a file without checking. **That phrase is in no record this builder can
  read**; `sf-a1b`'s reason is the nearest documented instance. The board orders only the exact
  paths it is given (the project memory note "Board touches match exact paths").
- **Re-declared to dodge a queue.** `stamp-test` (pin the gate's overwrite of a forged `_from`) was
  withdrawn and re-declared as `stamp-test2` on a new file "so it doesn't queue behind sf-a1c" (read).
  That is fine here; it is also the move risk 6 describes when the files really are shared.
- **Ratified after the fact.** `dq-74114bbae294`, the A6 fix changed to an inline notice of the
  changed tools' text, was raised as `'taken'` and ratified (relayed: handoff 13:10 UTC). It was
  reversible and cheap. The same path with an irreversible act is approval by fait accompli.
- **Five withdraw-and-redeclare pairs this round**: `sf-a1b`→`sf-a1c`, `sf-a2b`→`sf-a2b2`,
  `sf-a3b`→`sf-a3c`, `sf-a5b`→`sf-a5c` and `stamp-test`→`stamp-test2`. Source: read_board on
  2026-11-30 and each withdrawal reason (read).
  - Two added a reviewer's findings (`sf-a2b`, `sf-a3b`); that is normal.
  - One was a misjudged dependency (`sf-a1b`), one a completion before reading (`sf-a5b`), and one a
    queue (`stamp-test`).

## C.4 The risks, tested and extended

The coordinator's ten, each with what this tree shows, then five more.

1. **Rework from an assumption a pending answer overturns.** Confirmed, small: `sf-outbox` and
   `sf-a3` v2 (C.3). The cost grows with how much is built on the assumption, and unlabelled work is
   the hardest to find again.
2. **Approval by fait accompli.** The pattern exists (`dq-74114bbae294`). Its danger scales with
   irreversibility. R5 refuses the dangerous form.
3. **Scope creep.** A standing instruction says "New behaviour a builder proposes goes to the
   operator as a question first" (relayed: `HANDOFF-2026-11-24.md`, standing instructions). "Not
   blocked" says nothing about "approved". The 2026-08-15 record is this failure at full size: a
   splash rework that cost eight agents because "nothing between a sub-agent's concern and an agent
   doing work ever asks the operator anything" (read). **This is the most serious risk.** The rule as
   worded makes it worse.
4. **Outward or irreversible acts.** The handoff says "Never push" (relayed). Nothing on the board
   blocks a push, so "not blocked" would allow it.
5. **Overriding explicit holds.** The commit window ("timestamp commits outside of working hours or
   flood today after 5pm"), and "Do NOT start any fb-* builder until the series is committed"
   (`fb-*` being the tasks of the 2026-11-29 dogfood brief; relayed: handoff). Both are **holds written in prose**. The board's `ready()` does not know
   them, so a task held this way reads as unblocked. The request this morning to backdate commits is
   relayed by the task text and appears in no record read here.
6. **Misjudging a dependency.** Confirmed (`sf-a1b`). "Blocked" in practice means what `ready()`
   computes, and that is only declared dependencies and exact paths.
7. **Defaults that act while the operator is away.** Under AUTONOMOUS this is already the design
   ("what you write in `if_unanswered` is then what happens"). The risk is a default that is outward
   or irreversible; R5 and guard (c) below cover it.
8. **Pressure to raise fewer decisions.** "Never leave important work waiting on the operator" can be
   read as "decide it yourself". The trace would be a rise in `'taken'` decisions and a fall in
   `'operators'` ones. M11 split by standing measures it.
9. **Flood and staleness.** "Queue straight away" raises the number of rows, and rows filed while
   the operator is away go stale. R10 separates raising (immediate) from presenting (batched).
   `withdraw_decision` and `withdraw_command` exist; the rule should name them.
10. **Cost and fan-out while unattended.** "Everything not blocked" in parallel means more builders.
    `subagent_cap` bounds the count; nothing bounds spend. No record measured this; met-1's figures
    are about the operator, not tokens.
11. **"Not blocked" is computed, "not dependent" is a judgement** *(new)*. Risks 5 and 6 share this
    root: the board knows declared dependencies and exact paths (the project memory note on board
    touches), and nothing else. A rule keyed to "blocked" inherits every gap in what was declared.
12. **Completing before reading** *(new)*. `sf-a5b`. A rule that rewards motion makes an agent finish
    before it calls `read_inbox`. The fix is ordering in the briefing: read, then complete.
13. **Compaction separates work from the question it assumed** *(new)*. A labelled task survives
    compaction, and an agent's memory of "this rests on dq-…" does not. Evidence of the mechanism:
    the handoff's own "LESSON: after compaction, read_peer_messages + read_board + read_digest + this
    file before acting" (relayed).
14. **A coordinator queues what a lead should raise** *(new)*. "Queued straight away" by whoever
    noticed puts the decision in the session without the context (R8). The rule should say who
    queues.
15. **Two rules in one prompt** *(new)*. An AUTONOMOUS lead would read both this rule and the
    existing "Settle on your own what would otherwise sit stopped, and nothing more" (C.2). Two
    wordings of one idea invite the reading that they differ.

## C.5 The candidate guards, tested

| Guard | Holds? | Why |
|---|---|---|
| (a) Proceed only on reversible, in-scope, local work | **Yes**, and "in-scope" must mean "already approved", not "on the board" | Covers 3, 4 and 10 in part. "Local" means the worktree. |
| (b) Label work built on an unanswered assumption with the question's id; keep it uncommitted or in its own droppable commit | **Yes**, with the label on the board (the task's detail or a note), not only in a commit | Covers 1 and 13, and makes M16 mechanical. A commit message alone is lost to whoever reads the board. |
| (c) Never act outwardly or irreversibly | **Yes**, stated as a list: push, post, send outside pptmstr, delete outside the worktree, account or permission changes | Covers 4 and 7. Already implied by containment for contained sessions; a list survives a policy change. |
| (d) Explicit holds always win | **Yes**, and a hold should be made visible to `ready()`: a task that `depends_on` a hold task, not a sentence | Covers 5 and 11. A prose hold is invisible to the computation the rule leans on. |
| (e) The report says what was built ahead and what changes if the answer differs | **Yes** | Covers 1 and 2. It belongs in `complete_task`'s result, where the next reader looks. |
| (f) Queued operator actions are batched and ranked; stale ones are withdrawn | **Split**: raised at once, presented in batches (R10); withdrawn when stale | Covers 9. Batching the raising itself loses records to compaction (13). |

Not in the candidate list, and needed: **read before you complete** (12), and **the session whose
work waits raises it** (14).

## C.6 Recommendation

**Adopt it, narrowed.** The unguarded wording fails on risk 3, which is the failure this tree was
first built to prevent (the 2026-08-15 record). It also says nothing about holds and outward acts,
which "not blocked" does not see. The morning's stop was real, though, and so are operator questions
left as sentences. Proposed wording, for whoever boards the briefing change:

> Work that depends on no open question goes ahead now, if it is already approved, stays inside your
> worktree and can be undone. Nothing else goes ahead because nothing blocks it: no push, post,
> deletion outside the worktree, or account or permission change, and nothing an operator's hold
> covers, even when the board shows it ready.
>
> What only the operator can do is asked at once — `request_command` or `raise_decision`, by the
> session whose work waits — and never left as a sentence in a file. Withdraw it when it stops
> mattering.
>
> Work you build on an assumption an open question could overturn names that question's id on its
> task, stays in its own commit, and your result says what changes if the answer differs. Read your
> inbox before you complete.

It is about 140 words, and every lead reads it on every launch (the mandate record's M1 row: "Keep it
short"). It should replace, not sit beside, the AUTONOMOUS block's "Settle on your own what would
otherwise sit stopped, and nothing more" (risk 15). That edit is to `pptmstr/templates.py` and its
pinning tests, and it is not this task's.

**Decided (operator, 2026-11-30).** The operator, relayed by the lead from `c-60da04d6d003`:
"Yes. This rule should go into every lead as a built-in skill and invoked. Holds being visible is
a separate step, agreed." The lead decided when a lead invokes it: at launch, before raising a
decision or requesting an operator command, and before every `complete_task`. Built as
`skill-ahead`:

- The rule ships as the skill `pptmstr:pptmstr-going-ahead`
  (`pptmstr/plugins/pptmstr/skills/pptmstr-going-ahead/SKILL.md`). It is the wording above with
  three changes:
  - "stays in its own commit" became "stays uncommitted or in its own commit" (guard b), because
    a lead an operator told not to commit loads it too.
  - `request_command` is named "where your session has it": an uncontained session's server does
    not hold it.
  - The skill ends: "It grants nothing your session's policy does not".
- Every session's briefing, in every mode, carries one identical paragraph saying when to load
  it (`templates._going_ahead_lines`): a team lead's, a requested solo lead's, and an ordinary
  solo session's, for which it is the whole briefing while attended (`skill-solo`; the operator on
  `dq-56a9f1f7f574`: "Let's just be consistent. Meaning they all get the same brief."; S18
  revised to agree). The paragraph varies only with containment, which decides whether
  `request_command` exists for the session.
- The AUTONOMOUS block is shared word for word by the lead and its workers. Its "Settle on your
  own" sentence now points to the skill, "which the lead loads; a worker's bound is the task it
  claimed". A worker is not told to load it, because a worker's tools are its role's and a
  reviewer has no `Skill`.
- Guard (d), holds visible to `ready()`, is not built. The operator called it a separate step.
- Narrowed again (`skill-ahead2`, from the review `rv-decisions`). The AUTONOMOUS block still
  opened with "Anything you would have asked an operator is the team's to settle", a broader
  grant than the skill. A lead reading it can treat its own new behaviour as settled, and so
  as "already approved" (risk 3), and the two texts were two wordings of one rule (risk 15).
  The block now gives the team only how to do work that is already approved, inside the
  worktree, and undoable, in the skill's own clauses. It says everything else, new behaviour
  above all, is asked at once with `raise_decision`, and that an `if_unanswered` default must
  itself be the team's to settle. "Where they are silent the team decides" now reads "settles
  what is its to settle and asks the rest". What the mode still gives: an unattended session
  settles operational choices and records them rather than stopping.
- A restart that narrowed the mode tells the session to wait and make no calls
  (`templates.restart_lines`), and the load line said to load the skill on resume. The skill
  now opens with "a restart or message that tells you to wait is a hold", and nothing goes
  ahead under one. Both the skill's and the briefing's load lines except a session that opens
  by telling it to wait, because loading is a call and the skill reads as leave to resume.
- A decision only the operator can take has one honest `if_unanswered` (`skill-ahead3`, lead's
  decision): "it stays blocked, and nothing is done in its place". It is said in the shared
  AUTONOMOUS block, not the skill, because the block is where "what you write in
  `if_unanswered` is then what happens" is said and because workers, who raise decisions too,
  read the block but cannot load the skill. STRICT and PERMISSIVE leads carry no such line:
  with someone at the pane, `if_unanswered` is not what happens.
- The unattended rules now reach solo sessions too (`brief-by-mode`). The operator, on
  `dq-56a9f1f7f574`: "Let's just be consistent. Meaning they all get the same brief. But I wonder
  if this is more about autonomy rather than team structure." `skill-solo`'s builder measured
  (**run**) that `lead_briefing(SOLO, AUTONOMOUS, contained=True)` held neither "if_unanswered
  … is then what happens" nor "stays blocked", because the block was given only to team leads and
  workers. The block is split:
  - `templates._unattended_rule_lines` is what every unattended session reads, solo or team, lead
    or worker, byte for byte: what is "yours to settle" (it was "the team's"), asking the rest at
    once, `if_unanswered` as what happens, the operator-only default, and that what goes ahead
    is the skill's rule. It names no team, board or worker. That a wait is a hold stays in the
    going-ahead paragraph, which every session already reads, and is not said twice.
  - `templates._unattended_lines` adds what a team has: being on the board does not approve
    work, a decision may be recorded on the task or in a concern, the lead loads the skill and a
    worker's bound is its claimed task, and the premises paragraph. Under `AUTONOMOUS` the
    sandbox and the cap follow, as before.
  - "Unattended" at briefing time is `templates.runs_unattended(policy, interactive)`, the
    driver's own predicate (`AUTONOMOUS`, or no operator attached), moved there so the gate
    (`driver.AgentSession._unattended`), auto memory (`_environment`) and the briefings read
    one definition. `interactive` is fixed when the session is built, so it is known when the
    briefing is (**read**). A headless STRICT or PERMISSIVE session gets the rules without
    `AUTONOMOUS`'s "a choice the operator made" and "in the conversation" sentences, which
    are false for it, and without the sandbox and the cap. No production launch is headless
    today; only tests reach it.
  - Attended STRICT and PERMISSIVE prompts are byte-identical to before (**run**: every built-in
    template, lead and worker, contained or not, requested or not, caps None/0/1, compared
    before and after).

**What would change this recommendation:**

- **Toward the unguarded rule:** a measured run showing M16 low (little built-ahead work reworked)
  and M12 dominated by waits while the operator was present, with no outward act attempted. The
  guards would then cost speed and buy nothing.
- **Toward not adopting it:** M11 showing `'taken'` decisions rising after the rule (risk 8), or M14
  rising with M13 (the flood is making text worse), or any outward act taken under it.
- **Toward a different shape:** if the operator rules that holds must live on the board (guard d),
  the "hold" clause can shrink to "the board's order is the hold", and the rule gets shorter.

---

## Proposals, collected

| R | What | Layer | New behaviour? |
|---|---|---|---|
| R1 | `situation`, required | 2 | yes |
| R2 | `options` with consequences, 2–4, required | 2 | yes |
| R3 | `sources`, required, `[]` a statement, ids checked | 2 | yes |
| R4 | `if_unanswered` unchanged; drawn under the question | 2 | drawing only |
| R5 | `'taken'` + irreversible is refused | 2 | yes |
| R6 | ids glossed and openable in the operator's panes only | 2 | yes |
| R7 | a decision's sources open from its row | 2 | yes |
| R8 | raised where the context lives; an open decision cannot be cited as a source | 2 | yes |
| R9 | an approval journal (the metrics record's O1), outside the board log | 3 | yes |
| R10 | raise at once, present in batches at breaks; order derived | 3 / briefing | briefing |
| M11–M16 | figures added to `runmetrics` | 3 | script only |

Each R marked "new behaviour" goes to the operator before it is boarded, per the standing
instruction (relayed).

## Open

- **O1 — R5's line.** Should `'taken'` + `reversible: null` (unstated) also be refused? This record
  says no: unstated is drawn as unstated, and refusing it would teach agents to write `true`.
- **O2 — R2's floor for a ratification.** Is "keep / reverse" always the right pair, or may a
  `'taken'` decision offer one option plus the undo? This record says two, so the cost of reversing
  is written as a consequence.
- **O3 — R6 for agent-chosen task ids.** Short ids (`m1`, `gate`) will match ordinary words in
  prose. This record proposes matching only ids containing a hyphen or a digit, and decides the
  exact rule when the store's ids are listed in the build.
- **O4 — the first measured run.** met-4 has not run. The command is the operator's to run
  (`scripts/run_metrics.py <session-id> --out <path>`; read: its docstring). Every threshold in R10
  waits on it.

## Not doing

- Any template or briefing text (Part C is analysis; the wording is a proposal).
- Any live counter, metric pane, or metric in an agent's reply (the metrics record, R1).
- Carrying any decision across channels (Decided 12).
- Resolving labels inside records (A4, D12, M3) deterministically.

## Build plan, if the operator approves

| Task | Writes | Waits on | Must not break |
|---|---|---|---|
| **dq-fields**: R1–R5 in the schema, handler and record; refusals; restore of older records | `pptmstr/bus.py`, `pptmstr/model.py`, `pptmstr/boardlog.py`, `pptmstr/boardfacts.py`, `tests/test_bus.py`, `tests/test_boardlog.py` | operator approval | A decision filed before the fields restores and is drawn as "raised before this field existed", never as empty. |
| **dq-draw**: situation first, options, "if you do not answer" under the question, sources listed | `pptmstr/ui/decision_view.py`, `tests/test_decision_view.py` | dq-fields | The recommendation stays the last block, apart from the evidence. |
| **idgloss**: the projection and its draw in decision, command, note, thread and transcript prose; `MESSAGE` hits | `pptmstr/idgloss.py`, `pptmstr/fleetsearch.py`, `pptmstr/ui/fleet_find.py`, the panes named in R6, `tests/test_idgloss.py` | none | No gloss is stored, sent, or shown to an agent; literal text is never glossed. |
| **met-5**: M11–M16 in `runmetrics` and the script | `pptmstr/runmetrics.py`, `scripts/run_metrics.py`, their tests | dq-fields for M15's `sources` part | Every figure names its record or says "no record"; a refused raise is counted from the transcript, never inferred. |
| **appr-log**: R9 | to be designed | operator approval | Nothing in the app reads it. |
| **brief-ahead**: Part C's wording into the lead briefing, replacing the AUTONOMOUS line | `pptmstr/templates.py`, `tests/test_templates.py` | operator approval of the wording | No briefing line grants, or tells a lead to assume, a power its session's policy does not give it (the mandate record's M1 property). |
