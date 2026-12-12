# Follow-ups after the coordinator round (2026-11-30)

The operator, relayed by the coordinator on 2026-11-30 evening: "Let's record those
concerns. This branch is too far along and we need to wrap it up if the dogfooding
session looks good."

So this branch takes no new build work. The only exception is a defect the dogfood
finds in something this round built. Everything below is for a later branch. Each
entry says what it is, where it came from, its status, and the record it lives in.
"Read" means the finding comes from reading code, and "run" means it was measured.

Status words:
- **not decided:** nobody has ruled on it;
- **proposed:** someone has suggested a direction, but nobody has approved it;
- **declined:** decided against, with the reason given.

---

## 1. Decisions carried in conversation never become rows

In the V2 coordinator run, no decision went through `raise_decision`. Every question
put to the operator travelled in prompts and peer messages instead. So the required
decision fields, the decision pane and the new decision metrics never applied to any
of them.

- **Source:** the V2 metrics rerun (run), `planning/metrics/2026-11-30-v2-coordinator-run-m11-m16.txt`,
  and the board-log check, which found the coordinator and steward sessions wrote no
  board records at all.
- **Status:** proposed by the coordinator, not decided. The proposal: anything that
  blocks work, or can't be undone, becomes a decision row, and a question asked in a
  conversation reply has to take the same shape.
- **Record:** `planning/2026-11-30-decisions-reach-the-operator.md`.

## 2. How many workers the test suite starts

One `make test` starts a pytest worker for every core, 16 on this machine. The steward
measured about 2340% CPU and 5.9 GB of memory for one run. The host reached a load of
34.6 when builders and reviewers ran full suites back to back.

- **Source:** the steward's measurement (read-only, relayed by the coordinator).
- **Status:** not decided. Proposed: the Makefile takes the worker count from an
  environment variable, for example `PYTEST_XDIST_WORKERS`, defaulting to every core.
- **Interim practice this round:** builders ran only their own test files, at four
  workers. The full suite ran once, at the closing gate.
- **Record:** this file.

## 3. Two coordinators share one launch directory

The V2 coordinator and the current coordinator both keep state files in
the coordinator's own directory, and nothing keeps them apart.

- **Source:** the coordinator.
- **Status:** not decided.
- **Record:** this file.

## 4. Rough edges left by this round

- **Notes show no body in the board's native view.** The note list there shows only
  the sender, recipient and subject. Clicking a note's id scrolls to it, but there is
  nothing more to open. The body appears only under its task, or in the typeset view.
  Fixing this is a board-pane design change, not navigation.
  Source: the navigation follow-up's builder (read). Status: not decided.
- **A decision with many options can push the approve buttons out of view.** A parked
  decision is laid out in full above its arguments. With four options and eight
  sources that is about 25 lines, which can push approve and deny below the fold on a
  short pane. The text is deliberately not clipped, because every line is part of
  what's being approved. A collapsible section that starts open would fix it.
  Source: the inbox-count builder (read, not measured). Status: not decided.
- **The decision and command replies are at their size limit.** The worst case of an
  agent reading back a decision has about 6 characters to spare under the
  30,000-character reply limit; a command has 4. Any new words in either reply need
  that limit, or the caps on stored text, revisited. That's a size decision for the
  operator.
  Source: the "first read by" wording builder (run).
  Status: not decided.
- **A file named exactly like an id can't be cited with `./`.** It has to be given
  with a folder in front, for example `notes/dq-…`. The refusal doesn't say so; that
  was chosen so there isn't a second piece of advice to keep accurate.
  Source: the exact-id fix (run). Status: accepted as it stands.
- **One function name now covers notes as well as tasks.** Opening a note goes
  through the callback named for opening a task. Nothing behaves wrongly, but renaming
  it touches `app.py`, `rail.py` and the probe script.
  Status: not decided.
- **A dropped stop wake can't say which of its three causes applied.** The reason
  reads "read, its session running again, or its link closed", because the store
  doesn't record which one happened. Naming the cause would need the store to keep it.
  Status: not decided.

## 5. Undesigned, deferred, or unmeasured

- **An approval journal (R9).** A tool approval the operator grants leaves no record
  anywhere, so the metrics can't see the largest part of the operator's load. Some
  connector approvals already leave a partial record, and a design has to say how the
  two relate.
  Status: not designed; the operator did not approve building it.
  Record: `planning/2026-11-30-decisions-reach-the-operator.md` (R9) and the metrics
  record.
- **Holds visible to the board's ready list (guard d).** The operator called this a
  separate step.
  Status: deferred.
  Record: the decisions design, C.5 and C.6.
- **Sending a project's "ask" permission rules to pptmstr's gate** (B1 option a).
  Status: not decided.
  Record: `planning/2026-11-25-a-mode-change-is-a-restart.md`.
- **Granting commands through a row edit, and resuming a session unsandboxed.**
  Status: deferred by the operator ("punt until later").
  Record: the mode-change record.
- **Pull-request throughput metrics (M1 and M6).** These need a GitHub export, which
  the operator produces.
  Status: no input yet.
  Record: `planning/2026-11-20-what-a-coordinated-run-measures.md`.
- **Unmeasured windows around an abandoned call:**
  - an answer that lands in the moment between the CLI's timeout and its cancel;
  - an interrupt while a call waits for approval;
  - killing the CLI while a call waits for approval;
  - what the hook timeout does for Write, Edit and connector tools. Today "the CLI did
    not run it" is said only for Bash and pptmstr's own tools, which is all that was
    measured.
  
  Status: unmeasured. Each one has a probe described.
  Record: the A2 section of `planning/2026-11-29-a-session-never-fails-silently.md`.
- **Unmeasured cases in the turn model:**
  - a message handed between the moment a background task notifies and the moment
    the CLI starts that turn;
  - a cancel that lands after the SDK has handed over a message but before pptmstr
    reads it;
  - a message sent while a resume is still sending its notice, which goes ahead of the
    resume message (this predates the round).
  
  Status: unmeasured.
  Record: the A4 section of the silent-failures record.
- **Whether the resume tools notice survives compaction.** A tools change is told
  once and then becomes the new baseline. If compaction summarises the notice away
  while the CLI keeps replaying the old definitions, the model is back on the old text
  and nothing tells it again. A notice whose own turn errors is in the same position.
  Status: unmeasured.
  Record: the A6 section of the silent-failures record.
- **Whether a model waits after a restart that narrows its mode.** The "wait" line is
  now the last line of the opening, even after a large tools table. Whether a model
  actually waits is unmeasured (O2).
  Record: `planning/2026-11-25-a-mode-change-is-a-restart.md`.
- **Whether leads load the going-ahead skill when told to.** No live session has been
  watched doing it.
  Status: unmeasured.
  Record: the decisions design, C.6.
- **Whether a field refused by the server is flagged as an error in a real
  transcript.** The new refusal metric (M15) counts on it. The V2 run raised no
  decisions, so it couldn't tell.
  Status: unverified.
  Record: the metrics record.

## 6. `model_catalog.py` uses the operator's Claude login token

`pptmstr/model_catalog.py` reads the OAuth token from `~/.claude/.credentials.json`.
It calls the Anthropic models API with it, as a Bearer token with the
`oauth-2025-04-20` beta header. It has done so since commit 603a584 (2026-09-27).

- **Source:** the research lead's finding. That the code does this was confirmed by
  reading.
- **Unverified:** whether this is within the token's allowed use, and whether the
  call is currently failing over to the built-in fallback list.
- **Status:** not decided. The options are to keep it, to replace it with the
  fallback list only, or to change how the catalogue is fetched.
- **Record:** this file.

## 7. Questions found while building this round

- **The typeset package loads ImGui when imported.** Several modules under
  `pptmstr/ui/typeset/` are registered as free of ImGui, but only when loaded from
  their own file. Importing the package runs its setup file, which loads ImGui. The
  layering test reads each module's own imports, so it can't see this. Whether a
  package's setup file should count against its modules is undecided.
  Source: the second leftovers pass (run).
- **Some briefing lines still describe an attended session.** These are the line
  about who reviews a concern, and the instructions for requesting a session. A STRICT
  or PERMISSIVE session with no operator attached would still read them. No launch
  path creates such a session today, so this can't happen yet. It needs the same
  treatment as the unattended block if that ever changes.
  Source: the unattended-brief builder (read).
- **An autonomous solo session allowed zero sub-agents isn't told so in advance.**
  Only a team's brief says it. A solo session finds out from the refusal. A session
  requested by a lead that was itself allowed none can end up like this.
  Source: the second solo-brief builder (read).
- **The driver has code no template reaches any more.** Its handling for a session
  whose brief adds nothing is now unreachable, because every brief carries at least
  the going-ahead paragraph. Status: not decided whether to remove it.
- **Some "ignore this type error" comments ignore nothing.** Several test files put
  the comment on a line where it covers nothing, so the error it was meant for still
  shows. Ten test type errors remain that need a value or a name changed, not just an
  annotation. Test-file type errors stand at 2,126, against 2,151 at the round's start.
  Source: the closing gate (run).
- **Other JSON parsing in the decision path may still crash.** A deeply nested value
  crashed the options parser until this round fixed it. Other places that parse JSON
  from decision or link arguments and catch only the ordinary parse error weren't
  checked. Status: not swept.
- **One Escape case has no test of its own.** The rule for restoring returned text on
  Escape was merged into the shared text-box function, and one timing case (the frame
  a box becomes active) isn't tested on its own.
  Source: the Escape merge (run).

## 8. Workspace cleanup, for the operator to decide

These untracked items sit in the worktree:
- the `.astra-research/` directory;
- the root dotfiles (sandbox mounts, not the operator's);
- the lead's working notes (`HANDOFF-2026-11-24.md`, `HANDOFF-codex-driver.md`);
- the old commit plan and script (`COMMIT-PLAN-2026-11-25.md`, `commit-msgs/`,
  `commit-series.sh`);
- `probe_request_stamps.out`, `scripts/verify_mcp_status.last.json`;
- the probe logs (`scripts/*.last.txt`), untracked and never committed.

The probe logs are quoted in the planning records. The probe scripts that produce
them are committed, except the ones the lean-cleanup branch removed after writing
their results into the records.

Status: for the operator.
