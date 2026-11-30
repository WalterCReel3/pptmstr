# The second dogfood brief: what was boarded, built and declined

**Dated:** 2026-11-29 (written 2026-11-30) · **Status:** a record of the round, with
groups B, C and D built and A designed · **Board task:** fb-records2
**Sources (relayed):**
- the brief: `/home/wreel/Source/coordinator/briefs/pptmstr-coordinator-feedback-2026-11-29.md`
  (from the V2 coordinator lead, session c175352d, run 2026-11-25 to 2026-11-29);
- its evidence log: `/home/wreel/Source/coordinator/feedback/2026-11-25-coordinator-dogfood.md`.

**Companion:** [`2026-11-29-a-session-never-fails-silently.md`](2026-11-29-a-session-never-fails-silently.md),
which designs group A.

The brief is "done when" two things hold:
- every item is boarded or declined, with the reason recorded here;
- for A1–A6, B1 and C1, a test reproduces the failure before the fix.

This record answers the first for every item. It also says, for each item, whether
the second was met.

**Basis key.** **run** means executed and its output read. **read** means code or
records read and nothing run. **relayed** means taken from another agent or a
record and not checked here.

The commit hashes come from `git log --oneline` and `git show --stat`, which this
task ran (run). The builders' accounts of what they ran come from each task's
result on the board, so they are relayed. Re-running those was not this task's
job. Each "Ran" line is the builder's own statement.

---

## Group A: silent failure (designed only)

All six are designed in fb-a-design2's record, and none is built. They are the
largest cost the brief names. They reach `driver.py`, `app.py` and the store
together, which is more than a round of point fixes can carry safely. The design
traces each cause, gives a reproducing test, and orders the builds.

An earlier task, fb-a-design, was withdrawn by its declarer and reported no work
(relayed, from the board). fb-a-design2 replaced it.

| Item | Task | Outcome | Ran | Not run |
|---|---|---|---|---|
| A1 Stop with no notice | fb-a-design2 | Designed. A stop becomes a link tell, modelled on the close's, with a `PEER_STOPPED` wake. A clean CLI exit mid-turn stops reading as DONE. | Reads of the tree (read) | Every test, all live CLI runs |
| A2 Lost send at hook timeout | fb-a-design2 | Designed. A `ParkAbandoned` obligation reaches the operator. Then `APPROVAL_TIMEOUT_S` moves to 72 h, after a veto split. It engages the 2026-08-22 record, whose P1/P2 were already run on CLI 2.1.226. | A `grep` of the bundled 2.1.300 binary for the abort text (run) | Tests. The 2.1.300 abort re-run and P4 are for the operator |
| A3 Operator messages lost around an exit | fb-a-design2 | Designed. A per-prompt receipt on the transcript line: queued / handed / answered / not delivered. Undelivered text goes back to the compose box. | Reads (read) | Tests; live CLI |
| A4 Stale wakes | fb-a-design2 | Designed. The shell holds a wake while its session is mid-turn and re-checks it at the turn's end. The 2026-10-18 rule that a pending wake clears on send is kept. | Reads (read) | Tests. The probe of a mid-turn query on 2.1.300 is for the operator |
| A5 No liveness or wake visibility | fb-a-design2 | Designed. `active_at`, a wake's sent/read state, and A1/A2 health in `read_links` and `read_pending`. **`ping(channel)` is declined**: see below. | Reads (read) | Tests |
| A6 Stale tool schema on resume | fb-a-design2 | Designed. A per-tool fingerprint is recorded in the session file, and a resume notice names the changed tools. | A `grep` of the binary for `deferred_tools_delta`/`replacedNames` (run) | Tests. A transcript and ToolSearch check is for the operator |

**Test-before-fix for A1–A6: not met.** No test exists yet. Each is designed to
fail on the current tree, and the build tasks must show that it does.

**Declined, A5's `ping(channel)` (team decision).** `read_links` and `read_pending`
already answer from pptmstr's snapshot and never from the peer's model, which is
what the brief asks `ping` to do. A second tool over the same facts is STYLE's
smell "a channel that duplicates a path the model already has". Instead,
`read_links` gains a channel argument and the liveness lines.

---

## Group B: permissions that deny with no explanation

### B1. dontAsk turns a project's "ask" rule into a silent deny

**Tasks and outcome:** fb-b1b2, built and committed in `c2424fc`. fb-hold-words
followed it in `8c538ef`, and `d549748` tidied up after it.

**Lead decision, recorded:**
- **Option (b) is built.** At park, the row lists the project's committed ask and
  deny rules as "this session's project settings will deny: …". It says that every
  pptmstr session runs in don't-ask mode, so neither the gate nor an approval
  overrides them.
- **Option (a) is a proposal only.** It would route ask matches to pptmstr's own
  gate. It needs two things this build does not have:
  - a matcher over the CLI's rule grammar: Bash subcommand splitting and wrapper
    stripping, `:*` and `*` wildcards, gitignore-style path rules, `WebFetch(domain:)`;
  - a launch that drops the project and local settings sources, so the CLI stops
    seeing the ask rules. Settings layers merge and cannot remove a rule.

  That launch probably also stops CLAUDE.md loading, which must be measured
  first. builder-213's proposal is on fb-b1b2's result (relayed).
- **Option (c) is not built.** It would give requested sessions a pptmstr-owned
  settings layer that pre-allows git. A layer cannot remove a project's ask rule,
  for the reason (a) has to drop the sources, so it would not have helped
  example-project.
- **Also declined: the gate naming the matching rule.** Exact matching is the same
  grammar problem as (a). Only bare tool-name rules could be matched cheaply.

**Ran (relayed, builder-213):**
- the CLI permission-mode docs read by WebFetch;
- a probe that reproduced the silent row at HEAD;
- 14 tests in `tests/test_project_ask_rules.py`.

**Not run:** no real CLI session. That an ask rule denies under dontAsk rests on
the docs and the evidence log.

**Test-before-fix: met** (relayed: the HEAD probe showed the row saying nothing).

### B2. Agents cannot fix B1 themselves

**Tasks and outcome:** fb-b1b2, built and committed in `c2424fc`. It was extended
by fb-protected-paths2 in `5f79927`.

pptmstr's gate now refuses a Write, Edit, MultiEdit or NotebookEdit under `.claude/`
before the CLI does. The reason is framed under `[pptmstr gate]` and begins
"protected path:". It keeps the CLI's documented exceptions (worktrees, memory
Markdown, plans, jobs tmp).

fb-protected-paths2 extended the refusal to every static path the CLI protects
(.git, .vscode, .idea, .mcp.json, the shell and git dotfiles, and the rest). The
list was taken from the permission-modes docs and checked against the bundled
2.1.300 source.

**Ran (relayed):**
- builder-213: 270 tests in `tests/test_claude_dir_refusal.py`;
- builder-224: `tests/test_protected_paths.py`, and `make test` (21887 passed,
  run twice), `make typecheck` and `make lint`, all clean.

**Not run:**
- No real CLI write was tried for Edit, MultiEdit or NotebookEdit.
- The CLI's matching rules (case and mark folding, the worktrees exemption) were
  read from the bundled source, not measured.
- The launch-specific protected paths (`--plugin-dir`, and the files passed to
  `--settings`, `--mcp-config` and `--agents`) are not refused by the gate.

### B3. request_command's 2,000-character cap pushes agents into unreviewed scripts

**Tasks and outcome:** fb-b3, built and committed in `c9c1ac9`.

**Lead decision, recorded:** a mandatory review agent is **declined**. What
reviews a script the operator runs is the operator seeing its content. Instead:
- a requested command that runs a script (`sh F`, `bash F`, `python F`, `./F`,
  `. F`, `sh < F`, through `-c` strings and `cd`) shows the file's content on the
  row, pinned by SHA-256 when it is asked;
- if the hash differs at the Run press or the confirm press, Run refuses with "the
  script changed after it was shown; ask again";
- a script over 400 lines or 16,000 characters, or a command with more than 4
  scripts, holds Run;
- the 2,000-character command cap stays.

**Ran (relayed, builder-210):** 48 tests in `tests/test_command_script_review.py`,
with 1261 passing across the command suites. The reproduction was against HEAD in
`$TMPDIR`.

**Not run:**
- the real runner path (`app._approve_command`, then `commandrun`) with a script;
- a live window.

`cat F | sh`, `xargs`, `find -exec` and `make` are not covered, by design. A path
built with `$`, a backquote, `~` or a glob holds Run, so those fail closed.

---

## Group C: session requests refused for small reasons

### C1. Untracked files block a request

**Tasks and outcome:** fb-c1, built and committed in `f9165dc`. The follow-up
fb-c1-reply is in `f685a01`.

`worktree.uncommitted` now passes `--untracked-files=no`. A worktree made from
HEAD never carries an untracked file, so there is nothing to hold for. Changes to
tracked files (modified, staged or deleted) still hold, on both the request path
and New Task.

**Decision (builder-205's, recorded):** New Task follows the same rule, for the
same reason. It shares `worktree.uncommitted`.

The hold now names `plan.run_in`, the checkout the worktree is actually made from.
fb-c1-reply then removed the reply's trailing "made from your own checkout"
sentence (see the follow-ups).

**Ran (relayed):**
- builder-205: 5 of 9 new tests in `tests/test_launch_untracked.py` failed on the
  unfixed tree, and all pass after the fix;
- `make typecheck`: clean.

**Not run:** no GUI run of New Task. `scripts/worktree.py` still runs a plain
`git status --porcelain` (read, this task), which is a separate script left as it
is.

**Test-before-fix: met** (relayed).

### C2. The 3-session cap counts finished sessions

**Tasks and outcome:** fb-c2c3, built and committed in `d8046b7`.

**Lead decision, recorded:**
- **The cap counts working sessions per requester.** `launchrequest.at_rest` frees
  a requested session when its root is final, or when it is AWAITING_INPUT with
  all of these true:
  - no sub-agent is still running;
  - no call is parked;
  - no peer wake is pending or held.
- FAILED still counts, because its client may still be connected (builder-206's
  choice).
- A record that "may have launched" still counts.
- **"Per lead the request is made for" is declined.** Code cannot know whom a
  request is for. A requester's statement of it would be a role the code checks,
  which S17 (`planning/2026-11-24-a-lead-proposes-a-session.md`) rules out.

**Ran (relayed, builder-206):**
- `tests/test_launch_requests_cap_idle.py` failed on the unfixed tree;
- the targeted suites pass.

**Not run:** a live session cycling between idle and working. The count is taken
at release, so it gates there and is not a ceiling at every moment.

### C3. The approval row shows link names, not who they reach

**Tasks and outcome:** fb-c2c3, built and committed in `d8046b7`.

Each link on the row now reads, for example: `link #steward → session 8d938753,
card "coordinator", project "…"`. It is resolved by `launchrequest.resolve_links`
when the row is drawn, which deviates from the spec's "from the park reading"
because `RequestedWorktree` carries no links.

**Ran (relayed):** `tests/test_launch_requests_row_links.py`, red first.

**Not run:** a live ImGui frame.

### C4. No git identity in agent-made repos

**Tasks and outcome:** fb-c4-seeds, built and committed in `a26b508`, as a
briefing line only.

Before committing in a repo it made, a lead checks `git config user.email`. If
that is empty, it copies the name and email from a repo the operator commits in
and commits with `git -c user.name=… -c user.email=… commit`, which writes no
config. If there is no such repo, it asks the operator.

**Declined, a request-time identity on the row (team decision).** The `-c` route
needs no new `request_session` argument and no config write. A contained session
has been refused config writes where this was measured. The operator is asked only
when no known repo exists.

**Ran (relayed, builder-207):** a hermetic test in which a fresh repo has no
`user.email` and a `-c` commit is authored correctly with `.git/config` unchanged.

**Not run:** a config write inside a contained session's launch directory.

---

## Group D: role-prompt seeds (`templates.py`)

The seeds below went into the team-lead briefing (a new section, "## Before you
promise, pass on or ask") and its requested-session half. Ordinary solo sessions
and workers are untouched.

**Ran (relayed, builder-207):** each seed's text is pinned in
`tests/test_templates.py`. Three mutants were run and failed 73, 37 and 12 tests.

**Not run:** no live session read the briefing.

| Item | Tasks | Outcome |
|---|---|---|
| D1 Check the repo's settings before promising an action | fb-c4-seeds (`a26b508`), fb-seeds-after-b1b2 (`c7b0fbb`) | Built. Read the committed `.claude/settings.json` for ask or deny rules before a brief counts on a commit, docker or the network. After fb-b1b2, it adds that the operator's row lists those rules and the lead does not see that row. |
| D2 Pass on a rule with a way to comply | fb-c4-seeds (`a26b508`) | Built, with the brief's example: after hours, with real timestamps. |
| D3 Diagnose before asking the operator | fb-c4-seeds (`a26b508`) | Built. Find the evidence first, and offer the New Task fallback. |
| D4 An owed answer has a deadline | fb-c4-seeds (`a26b508`) | Built. Set a deadline, then re-ask with `needs_answer=true`, then tell the operator. A2/A5 add the mechanism this needs (see the companion record). |
| D5 Read the refusal text to find the layer | fb-c4-seeds (`a26b508`), fb-seeds-after-b1b2 (`c7b0fbb`), fb-protected-paths2 (`5f79927`) | Built, with the brief's premise corrected (below). |
| D6 Research framing | fb-c4-seeds (`a26b508`), fb-d6-examples (`da05df2`) | Built in the built-in RESEARCH template's lead and skeptic prompts. It is not in the briefing, because the briefing names no role. The example TOMLs carry the same two paragraphs again. |
| D7 Steward: link only to the requester | fb-c4-seeds (`a26b508`), fb-seeds-after-b1b2 (`c7b0fbb`) | Built as framing, with no role named. Name your link to that lead and no other, and add `@self` only when asked. `request_session`'s `links` description in `bus.py` now says the same. |
| D8 Memory is unwritable when unattended | op-nomemory (implementation in `807c4e1`, tests in `cdc0147`) | **Already done before this brief.** It implements the brief's option (c), decided by the operator on 2026-11-25. |

**D5's premise was corrected.** The brief asks for five distinct texts. As
measured (relayed, builder-207, and the evidence log), dontAsk, a project ask match
and a `.claude/` write all read "don't ask mode". After fb-b1b2 and
fb-protected-paths2, the briefing names three distinguishable texts:
- `[pptmstr gate]`, pinned equal to `driver._DENIAL`'s prefix;
- `protected path:`, for a write to any path the CLI protects;
- `Read-only file system` / `<sandbox_violations>`, for contained sessions only.

"don't ask mode" is now only a project `permissions.ask` rule.

**D8 in detail.** `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` is set through the SDK env
for AUTONOMOUS sessions. The briefing tells unattended teams to keep lessons in a
note file in their own directory, and the gate refuses writes to the memory
directory. Its live effect is unmeasured (relayed, op-nomemory's not-run).

---

## Not items: "Already landed" and "What worked"

The brief's "Already landed" entries are not items to board:
- `request_session` takes `repo`;
- a string `$schema` is admitted;
- the coordinator prompt carries the seed.

The brief reports each as seen working (relayed). Its "What worked" group (E) asks
for nothing to change, and nothing here changes it.

---

## Follow-ups this round built

These came from builders' findings during the round, not from brief items.

| Task | Commit | What is now true | Ran (relayed) | Not run |
|---|---|---|---|---|
| fb-c1-reply | `f685a01` | A held request's reply is "No session was started: {reason}", like a refusal. The reason names the base checkout once, and the "own checkout" suffix is gone. | A new test, red against HEAD's module; `make test` exit 0, 21193 passed | GUI |
| fb-perm-keys | `f685a01` | Inside `permissions`, a request admits only `allow`, `ask` and `deny`, each a list of strings. `defaultMode`, `additionalDirectories` or any other key holds the request, naming the file and the key. | 28 new cases red before the fix; `make typecheck` clean | Whether `defaultMode` can override dontAsk (it fails closed, unmeasured) |
| fb-hold-words | `8c538ef` | Every project-settings hold names the checkout the worktree is made from. `model` must be a string. The row's unreachable "yours to judge" line is removed. | `make test` 21472 passed; typecheck and lint clean | The old code was not run against the new tests |
| fb-protected-paths2 | `5f79927` | The gate refuses writes to every static path the CLI protects, early, with "protected path:". The briefing's D5 says so. | `make test` 21887 passed, twice | Live CLI matching; launch-specific paths |
| fb-seeds-after-b1b2 | `c7b0fbb` | D1 and D5 match fb-b1b2. D7's `@self` wording is in `bus.py`. Four retired S19 sentences now say that a session is sandboxed exactly when its rung is AUTONOMOUS. `_ANNOUNCED_DIGEST` was re-pinned, and a JSON walk confirmed only those descriptions changed. | 1481 passed in the bus and template suites; a mutant failed 83 | No live session read it |
| fb-d6-examples | `da05df2` | `examples/templates/research-split.toml` and `research-wide.toml` again differ from the built-in RESEARCH only in models and efforts. | `test_example_templates`: red before, 33 passed after | Full suite; `deep-research.toml` was not checked for the same drift |
| fb-merman | `42f2662` | Bootstrap tries `merman==0.9.1` by default, hash-pinned, after the main install, and warns and carries on if it fails. The pin and the extra are kept for the glibc 2.28 floor. A fence that will not draw says whether merman is not installed, failed to import, or timed out. A failed probe is retried after 60 s instead of being cached for the process. | 18 tests in `tests/test_bootstrap_mermaid.py`; operator command cmd-20261130T034852Z-8647fe834375 verified the linux wheel's hash (exit 0) | bootstrap.sh end to end; uv; the macOS and Windows hashes; a machine below glibc 2.35 |

**fb-merman's finding, recorded (relayed, builder-212, run against the pre-change
code).** The operator's "won't render" message did not come from a cached failed
probe. It came from `mermaid.version()` returning None in the GUI's own
interpreter. Three worktrees' venvs (feat-graph-tooling, feat-hybrid-permissions,
ui-rework) have no merman, and a GUI started from one of them shows exactly that
message. `mermaid._VERSION` is still kept for the life of the process, so a GUI
needs a restart after merman is installed.

Two other tasks were withdrawn by their declarers with no work reported (relayed,
from the board):
- fb-records, replaced by this task;
- fb-protected-paths, replaced by fb-protected-paths2.

## Left open, noticed during the round (not boarded here)

These are relayed from builders' concerns. They were checked against the tree by
reading (read), and none is fixed:
- **`app.REQUEST_NEEDS_FILTER` still says "your checkout"** even when `repo` named
  another one.
- **`scripts/worktree.py` still holds on untracked files.** Its `_git(launching,
  "status", "--porcelain")` counts them.
- **`pptmstr/figures/fences.py`'s docstring is stale.** It still names
  `mermaid.missing_reason`.
- **`.claude/worktrees/<name>` is over-refused.** `gate.classify._cli_exempt`
  exempts it only at three components or more, where the CLI exempts any
  `.claude/worktrees` (builder-224's reading of the 2.1.300 source).
- **The planning record has no as-built note for C2.**
  `planning/2026-11-24-a-lead-proposes-a-session.md` has no "as built (fb-c2c3)"
  note giving the `at_rest` rule.

`model.ProjectRules`' dead `other` and `unread` fields (builder-223's concern) are
gone. The class now holds only `ask` and `deny` (read), and `d549748` touched
`model.py` and `tests/test_project_ask_rules.py`.

## Verification boundary

**This task ran:**
- `git log --oneline` and `git show --stat` (read-only) for the hashes;
- `grep` and `sed` over the tree for the "left open" checks;
- `read_task` on every fb-* task and on op-nomemory.

**Not run by this task:** any test or build. Every "Ran" above is a builder's
account, relayed from the board.
