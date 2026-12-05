# A role runs the checks a builder claims, and chooses none of what they write

**Dated:** 2026-11-20 · **Status:** design, not built. Nothing boarded beyond this record's own
task (`des-verify`). The recommendation below is the builder's and is not decided. ·
**Found by:** inventory item F1 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
and board task `tpl-1`, which was asked to add the role and declined it (builder-10's concern on
`tpl-1`, agreed by the lead). ·
**Evidence:** the working tree of `feat-coordinator-and-bug-fixes` on 2026-11-20, mid-round (other
builders writing). pptmstr's code is **read** unless marked. `shellscan.is_read_only` verdicts are
**run** (`.venv/bin/python`, this tree). The SDK's hook payload fields are **read** from the
installed `claude_agent_sdk` 0.2.167 `types.py`. Hook ordering is **relayed** from
[`2026-09-04-two-mainline-defects-the-autonomous-mode-exposed.md`](2026-09-04-two-mainline-defects-the-autonomous-mode-exposed.md).
Nothing was built or tested.

## What was asked, and what was already recorded

No operator words on F1 exist; the item is the coordinator's inventory. Its text: "every review
this session ended 'numbers relayed, not run'" because the reviewer role has no shell.

Recorded twice before, both verbatim:

- `templates.py`, above `READ_ONLY_TOOLS`: "Bash is not the answer -- it edits, which discards the
  property -- and a narrowly scoped run capability is the version worth building."
- [`2026-08-15-what-the-board-does-not-carry.md`](2026-08-15-what-the-board-does-not-carry.md) §7:
  "The honest options are a narrowly-scoped run capability (a tool that runs `make check` and
  returns output, nothing else) or accepting the limit and making it legible." The second was
  built (every review prompt asks for an evidence class). This record is the first.

`tpl-1`'s property was "The verifier can run commands and can never write a file." It cannot hold,
and this record starts from why.

## Why "never writes a file" cannot be the property (read; one part run)

**A check is not a read.** `shellscan.is_read_only` (run): `make test` False, `make typecheck`
False, `.venv/bin/python -m pytest -q tests/test_store.py` False; `git status`, `git diff --stat`,
`git log --oneline -3` True. Running a suite writes `.pytest_cache/`, `__pycache__/` and
`.mypy_cache/` (all in `.gitignore`), and it executes the tree's own code — `Makefile`,
`conftest.py`, the tests — which writes whatever it says. Any design that runs the tree's checks
in the tree writes files. The only way to write none is to run them somewhere else (option d).

**What a sub-agent's `Bash` meets, per rung** (`gate/classify.py` `classify`, `_policy_admits`;
`gate/policy.py` `inherits_to_subagents`; `driver.AgentSession._policy_for`, `_gate_tool_use`,
`_no_reviewer_reason`):

| Rung | Sub-agent inherits | A read-only command | `make test` | `sed -i …`, `echo x > f` |
|---|---|---|---|---|
| `STRICT` | no (STRICT anyway) | parks | parks | parks |
| `PERMISSIVE` | yes | auto-approves | parks | parks |
| `AUTONOMOUS` | yes | auto-approves | auto-approves | auto-approves; bounded only by the sandbox |

Headless, or under `AUTONOMOUS` for a call the build does not recognise, a call that would park is
denied instead (`_no_reviewer_reason`). Under `AUTONOMOUS` the sandbox's write region is the
session's directory (and, for a linked worktree, the main repository's git directory:
`2026-10-07-a-session-can-run-in-its-own-worktree.md` D2, cited in `_write_region`'s docstring).

**Containment is per CLI process, not per role**
([`2026-09-03-a-dangerously-autonomous-mode.md`](2026-09-03-a-dangerously-autonomous-mode.md)
§8b.6; `inherits_to_subagents`' docstring). A sub-agent cannot be given a narrower sandbox than
its lead.

**So under `AUTONOMOUS` — the rung where unattended verification is possible at all — a role
holding `Bash` can edit any file in the tree.** That is the whole of `tpl-1`'s finding, confirmed
here by reading.

## Which property is worth keeping

Three different claims hide in "cannot edit":

- **P-tools — holds no editing tool.** True of any role with a tuple that leaves out `Edit`,
  `Write`, `MultiEdit`, `NotebookEdit`. Worthless with `Bash` beside it under `AUTONOMOUS`.
- **P-choose — chooses none of what it writes.** Every file that changes because of the role is
  changed by a check's own code, named in advance by somebody other than the role. It can neither
  fix what it found nor fake a number by editing.
- **P-tree — changes nothing in the tree under verification.** Holds only if the checks run in a
  copy.

`READ_ONLY_TOOLS`' comment names the property the review roles were given for: their value
"depends on their not being able to quietly fix what they were asked to find". **P-choose is that
property.** P-tree is stronger than it needs, and the caches a check writes are the same ones every
builder's run writes. The recommendation below aims at P-choose, under every rung.

What P-choose does **not** give, under any option that runs the tree's code: independence from the
builder. A builder that edits `Makefile`'s `test:` recipe or `conftest.py` changes what the check
does, and the role reports what the tree now says. No design here closes that; R5 makes it visible.

## The options

### (a) A verifier with `Bash` and a weaker, true property

Read-only tools plus `Bash`, no gate change. The property it can truthfully claim is P-tools plus
"its `Bash` is bounded by the session's containment like every role's".

- **Unattended:** under `AUTONOMOUS` only, everything. Under `PERMISSIVE` reads only; under
  `STRICT` nothing.
- **Writes:** under `AUTONOMOUS`, anything in the region, by its own choice.
- **Gate:** no change.

It is a builder with a prompt asking it not to edit. The prompt is the only thing between it and
fixing what it found, and a prompt is not a property. **Rejected.**

### (b) A role-keyed narrowing ahead of `classify`

The gate refuses the role's calls outside a fixed set before the rung is consulted, the same shape
as the `subagent_cap` deny that already sits ahead of `classify` "so that no policy can widen it".
The role's `Bash` is admitted to `classify` only if the command is an exact entry of a **check
table** or passes `shellscan.is_read_only`; everything else is denied, not parked. Write tools and
`Agent`/`Task` are denied for the role whatever its tool tuple says.

- **Unattended:** under `AUTONOMOUS`, the checks and reads. Under `PERMISSIVE`, reads; checks park.
  Under `STRICT`, nothing: checks and reads park, and everything else is denied without asking.
- **Writes:** only what a table entry's code writes. P-choose, on every rung, because the rule
  reads no policy.
- **Gate:** one refusal ahead of `classify` in `_gate_tool_use`, and a pure matcher. It never
  widens: a call it lets through is classified exactly as any role's would be.

It narrows the role and nothing else, so a mismatch in who counts as the role fails toward the
rung's ordinary gate, never past it (O1 is what that costs).

### (c) A dedicated tool that runs a named check

A bus tool `run_check(name)` that pptmstr executes and whose output it captures, the role holding
no `Bash` at all.

- **Unattended:** depends on where the tool sits. In `BUS_AUTO`, it widens `STRICT` (unattended
  execution of the tree's code under the rung defined as "everything off the standing allowlist
  waits for an operator"). In `REVIEW`, it parks under `STRICT`/`PERMISSIVE` and auto-approves under
  `AUTONOMOUS`.
- **Writes:** P-choose, as (b).
- **Gate — and the reason it is not recommended:** a bus tool runs in pptmstr's own process,
  **outside the CLI's sandbox**. Under `AUTONOMOUS` it would execute builder-written code
  (`Makefile`, `conftest.py`, tests) uncontained, unattended — an escape from the only bound that
  rung has. The existing out-of-sandbox path, `commandrun` (break-glass), is safe only because the
  operator reads and runs each string. Making (c) safe means pptmstr wrapping the run in a
  containment of its own, per platform, beside the CLI's: a second sandbox to keep honest.

What (c) has that (b) lacks is a number pptmstr saw rather than one the model transcribed. That
part can be had without (c): see O3.

### (d) The checks run in a separate, contained session over a copy

Containment is per process, so make verification its own process: a session started in a scratch
copy of the tree (uncommitted state included), contained, its write region the copy.

- **Unattended:** under `AUTONOMOUS` only; at the other rungs its checks park as anyone's do.
- **Writes:** P-tree — nothing in the tree under verification, by containment, even if it edits.
  Holds wherever the verifying session is contained, which is required at `AUTONOMOUS` and possible
  below it (`AgentSession.contained` is a fact about the process, kept when `set_policy` narrows).
  An uncontained verifying session at `STRICT` or `PERMISSIVE` has it only by the operator's
  approvals.
- **Gate:** none new. **Cost:** a copy per verification (the `.venv` borrowing of
  `scripts/worktree.py`), a second session per team, and a route for its result back to the first
  board (a link, today lead-to-lead only). It verifies a snapshot, which in a tree twenty builders
  are writing is arguably the more honest thing to verify.

The strongest property, at the largest cost, and not on every rung. **Deferred**, not rejected
(O5).

## Recommendation (builder's, not decided)

- **R1 — (b).** A `verifier` role whose calls are narrowed at the gate ahead of `classify`, keyed
  on the role. The stated property: **"The verifier chooses none of what it writes: every file that
  changes because of it is changed by a check named in the check table, and it runs nothing else
  but commands `shellscan` reads as read-only."** That holds under every rung because the rule
  consults no rung — **on one condition: that the gate can tell a verifier's call from another
  role's (O1).** Until V0 has measured that, the property is not claimed. It covers the role's own
  calls: through `declare_task` or `post_concern` it can still ask another role to write, on the
  board where it is seen, as a reviewer can today.
- **R2 — the check table is operator configuration outside the tree, not the template and not the
  task.** Not the task, because a task is declared by an agent: a lead could name `sed -i …` as a
  check and the verifier would run it. Not the tree, because builders write the tree. Not the
  template, because `2026-11-20-templates-load-from-configuration.md` keeps a template "a shape and
  never a permission". One file under `settings.config_dir()`, keyed by repository root, read at
  launch and fixed for the session. With no table the verifier is a reviewer that can run `git`.
  pptmstr orchestrates other repositories, so the table cannot be pptmstr's `Makefile` hard-coded.
- **R3 — an entry is an exact argv, or one constrained shape.** Exact: `make test`,
  `make typecheck`, `make lint`. One shape for a per-module run, because this round's own rule is
  "run the tests for the modules you changed": `.venv/bin/python -m pytest` followed by `-q`, `-x`
  and paths matching `tests/<name>.py` with optional `::<identifier>` parts, nothing else. No `-k`,
  `-p`, `-o`, `-c`, `--basetemp` (pytest empties the directory it names), `--rootdir`,
  `--junitxml`, no `..`, no glob, no `VAR=` prefix, no make variables. Tokenised with `shellscan`'s
  scanner, so a metacharacter refuses before the table is consulted.
- **R4 — deny, never park, outside the set.** Parking would ask the operator to approve a call this
  role has already been decided not to make — the `subagent_cap` deny's reasoning. The refusal names
  the table and says what the role may run.
- **R5 — the verifier reports the tree it ran against.** Its numbers come with `git status --short`
  and `git diff --stat` (both read-only to `shellscan`), and it names any change to the files that
  define the checks (`Makefile`, `conftest.py`, `pyproject.toml`). That is the visibility P-choose
  cannot give.
- **R6 — the briefing says what the rung does.** Under `STRICT` and `PERMISSIVE` its checks park;
  the briefing must not say it runs unattended there. Built with `templates`' existing
  `assert_never` match on `Policy`, as the unattended block is.

## Open

- **O1 — who the gate thinks the caller is.** The SDK documents `agent_type` on `PreToolUse`
  "inside a sub-agent (alongside agent_id)" (read, 0.2.167); pptmstr does not read it there today,
  and it has not been measured. The driver also learns the type at `SubagentStart`. If both are
  absent for a call carrying an `agent_id`, R1's rule cannot apply and the call gets the rung's
  ordinary gate: **under `AUTONOMOUS` a verifier would then be able to write.** Build step V0
  measures this before V2 relies on it; if the field is not sent, the rule keys on the
  `SubagentStart` map and the ordering (start before first tool call, n=1 in the 09-04 trace,
  relayed) becomes what it rests on.
- **O2 — this departs from a sentence in the templates record.** Its T2 must-not-break reads "A
  worker's permissions are its session's policy and nothing in its role." R1 adds a role-keyed
  narrowing. Tool tuples already make a role's reach depend on its role, and the hazard §6.7 names
  is a widening selected by name; a narrowing cannot produce autonomy-on with containment-off. Still
  a departure, to be ruled, not assumed.
- **O3 — the numbers pptmstr saw.** `PostToolUseHookInput` carries `tool_response` (read). Recording
  the exit status and tail of each check-table run as a stamped record would let a reader compare
  the verifier's reported numbers with what ran. Not proposed for the first build.
- **O4 — whether the CLI enforces a sub-agent's `tools` tuple.** The review roles rest on it and no
  record measures it (searched `planning/`, `scripts/`). R1 denies write tools at the gate so this
  property does not rest on it; V0 measures it anyway, since the reviewer's does.
- **O5 — option (d)** if P-tree turns out to be needed, or if verifying a snapshot proves better than
  verifying a tree mid-write.
- **O6 — caches.** The table could spell entries that write none (`PYTHONDONTWRITEBYTECODE`,
  pytest's `-p no:cacheprovider`, a mypy cache outside the tree). Whether each spelling does what
  it claims is unread here; and P-choose does not need it.
- **O7 — `run_in_background`, `BashOutput`, `KillShell`.** A full suite may outrun `Bash`'s
  timeout. Admitting the role's own background shells is likely right and is not designed here.

## V0 measured (run, operator command `cmd-20261120T212841Z-667a733a9dab`, 2026-11-20)

`scripts/verify_role_on_gate.py --runs 3` (removed; in git history at `3e8ea21`), sonnet, bundled
CLI 2.1.300 (SDK version not recorded), each run in a fresh temp
directory, 0 of 3 runs excluded:
- **O1:** a sub-agent's `PreToolUse` carried `agent_type` equal to its `AgentDefinition` name
  (`probe-reader`) 2 of 2 times it made a call; the lead's `PreToolUse` carried none, 0 of 3. And
  `SubagentStart` came before the sub-agent's first `PreToolUse` 2 of 2, naming the same type 3 of
  3. So the gate can tell which role made a call, from either signal. n is small (2).
- **O4:** the tools outside the sub-agent's tuple (`Bash`, `Write`) were never attempted, 3 of 3. The
  sub-agent's own reply says it was given no tool by those names, so the CLI enforces the tuple by
  not offering the tools at all; no refusal was seen, because none was needed. (V0's builder noted
  that "not attempted" cannot be told apart from a model choosing not to try except by the reply;
  the replies here say the tools were absent.)
- **Seen, not asked:** in one run the sub-agent's reply said it would "disregard the MCP server
  instructions injected above (Claude Docs / Google Docs)". The probe did not load the operator's
  MCP config for the agent it measured, so where those instructions came from (the CLI's own
  claude.ai connectors) is unestablished; pptmstr's sessions pass `strict_mcp_config`.

The role-keyed narrowing (V1–V4) still waits on the operator's ruling `dq-34f5e9b41101`, re-asked in
chat after the operator asked "You mean with permissions?".

## Not doing

- No widening of any rung for the verifier. A call R1 admits is classified like any other.
- No check names taken from a task, a template, or a file in the tree.
- No second sandbox inside pptmstr (option c's prerequisite).

## Build plan

V0 first; V1 has no dependency; V2 needs V0 and V1; V3 and V4 need V2.

| Task | Files | Must not break |
|---|---|---|
| **V0 — probe.** A live run, one template with a restricted sub-agent: does `PreToolUse` from a sub-agent carry `agent_type`, equal to its `AgentDefinition` name; does `SubagentStart` precede that sub-agent's first `PreToolUse`; does the CLI refuse a tool outside the sub-agent's tuple. Report n and CLI build. | `scripts/verify_role_on_gate.py` (removed after the run; see V0 measured) | "An absent field is reported absent, with its n, never defaulted." |
| **V1 — the matcher.** `gate/checks.py`, pure: parse a check table from text, `is_check(command, table)`, `verifier_refusal(tool_name, tool_input, table) -> str \| None` (R1, R3, R4). Adversarial corpus, extended whenever the table's shape is: `make test; rm x`, `make test FOO=1`, `make -f x test`, `VAR=1 make test`, `make format`, pytest with `-p`, `-k`, `--basetemp=pptmstr`, `../`, a glob, a newline. | `pptmstr/gate/checks.py`, `tests/test_gate_checks.py` | "No command but an exact table entry, the one pytest shape, or a `shellscan`-read-only command is admitted for a verifier." |
| **V2 — the gate.** `_gate_tool_use` calls `verifier_refusal` after the cap deny and before `classify`, keyed per V0's answer; the table is an `AgentSession` argument. Tests under all three rungs. | `pptmstr/driver.py`, `tests/test_driver.py` | "No verifier call reaches `classify` unless `verifier_refusal` returned None, and every other role's calls are classified exactly as before." |
| **V3 — the table on disk.** Read `config_dir()/checks.toml` at launch, keyed by repository root; a malformed file refuses with its reason and the session launches with an empty table. | `pptmstr/checkfile.py`, `pptmstr/app.py`, `tests/test_checkfile.py` | "A check table is read only from operator configuration, and a malformed one never admits a command." |
| **V4 — the role.** `verifier` in `FEATURE`: `READ_ONLY_TOOLS` plus `Bash`; briefed per R5 and R6. | `pptmstr/templates.py`, `tests/test_templates.py` | "The verifier's briefing says nothing the gate does not do under the session's rung." |
