# Commands can be granted in advance, say what they write, and carry an undo path

**Dated:** 2026-11-20 · **Status:** built in `807c4e1` (`GRANTED_TOOLS` in `bus.py`); grants are off by default since `35fa272`
(`Settings.launch_grants`, at the end). Every **R** below is the
builder's proposal and is not agreed; the only operator words are under "What was said". ·
**Found by:** board task `des-cmd`, items D2 and D3 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md)
(the "inventory"), from `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` (the
"retrospective") §2.2, §3 rows 5, 8 and 10, §6 and §7.3. · **Continues:**
[`2026-10-13-a-break-glass-command-the-operator-runs.md`](2026-10-13-a-break-glass-command-the-operator-runs.md)
(its D4 "Leave for second" and its open grants question) and
[`archive/2026-10-13-building-the-break-glass-command.md`](archive/2026-10-13-building-the-break-glass-command.md)
(its grants recommendation). · **Evidence:** the tree at HEAD `a28f951` with other builders'
uncommitted edits in it. Statements about code are **read** and cite symbols; statements about
the run are **relayed** from the retrospective, whose own tags are kept. **Nothing was run.**

**(D)** the operator's words, quoted, and the decision is what they say and no more. **(R)** a
proposal. **(O)** open, for the operator.

## What was said

- **D1** (2026-10-13, break-glass D4, on commands granted in advance for unattended runs): "Leave
  for second." This record is the second.
- **D2** (same record): whether the asker waits — "Carry on. We don't want to end up with another
  mechanism to turn the session synchronous."
- **D3** (2026-11-20, the inventory): "The scope of the work was _everything_ in the referenced
  documents." and "We should not be narrowing scope."
- **D4** (2026-11-20, E5 in the inventory, `dq-9db2baeaa1e5`): "Keep refusing. That's the point
  of "hands" with coordinator linkages." Connector work in an unattended session goes through a
  hands lead; this record designs no connector reads.

Nothing else here is the operator's. The archived grants recommendation — "exact bytes, bound to
the directory, typed at launch, never loaded from a file" — is a builder's, never agreed, and
this record departs from it in one place (R3) and says why.

## What the run asked for (relayed)

From the retrospective, its tags kept:

- Most prompts were read-only (`git fetch`, `gh pr view/diff`, CI status); leads asked for an
  auto-approve allowlist; pushes, PR creation and DB-backed test gates were the necessary ones.
  [lead]
- A helper script labelled a write task against staging's database "readonly-check". "Safety
  rested on the coordinator happening to read the script before the operator ran it." [obs][lead]
- One plugin build took five sequential commands, each revealing the next missing dependency
  (system Python too old for a pip flag, `markdown`, a lint tripped by worktrees, `pyyaml`). [obs]
- Advice to change the operator's own account removed the operator's ability to undo it (lost
  admin access; two DB write commands to recover). §3 row 5 asks for "a required `undo:` field on
  any decision or command touching accounts/permissions/infra". [obs]
- The infra lead waited on the operator "for every id read and apply status"; §3 row 10 asks for
  "kickoff-declared read-only profiles a lead may request reads with, auto-approved".
- §6, the hands lead's rule: "Every write request is a complete, checkable contract (target,
  final text, expected state, approver and time, stop-and-report clause)." The service A lead's
  "stop doing": "account or infra advice without the undo path."

## What the tree has (read)

- **A command is one shell string.** `command.Command` holds `asked`, `reason`, `expects`, and
  `run: Run | None`; `Run` holds `text`, `shell`, `cwd`, `timeout_s`, `started_at`. The runner
  hands `text` to `$SHELL -l -c` in the session's directory (`commandrun`).
- **A run does not record how it was approved.** The archived record says "the run record carries
  how it was approved, so a grant is additive". It does not: `Run` has no approval field, and
  `Command.edited` is derived as `run.text != asked`. Every `Run` today means "the operator
  pressed Run". A grant has to add that fact, and an older build reading a granted run would show
  it as the operator's (see R4).
- **The string does not decide what runs, and the row says so.** `commandtext.FlagKind` has
  `RUNS_GIT`, `RUNS_MAKE`, `RUNS_PACKAGE_SCRIPTS`, `RUNS_PYTHON_BUILD`, `RUNS_INTERPRETER`,
  `RUNS_RELATIVE_PATH`, `RUNS_SESSION_PATH` and `RUNS_PROJECT_TOOL`, drawn on the row as advisory
  flags. The archived record: "This narrows the finding; it does not answer it. Nothing lists what
  the session wrote since launch."
- **pptmstr has a read-only classifier, built for a different place.** `shellscan.is_read_only`
  is the allowlist behind the `PERMISSIVE` policy for `Bash` *inside* the sandbox. Its docstring
  admits `git status` writes `.git/index`, and `_refuse_git` refuses global options ahead of the
  subcommand because they "hand git a program to run". It does not consider repository
  configuration (`.git/config`'s `core.fsmonitor`, `core.sshCommand`, `credential.helper`,
  `url.*.insteadOf`, diff drivers in `.gitattributes`), because inside the sandbox what such a
  program could reach is bounded. Outside it, it is not.
- **Whether a contained session can write `.git/config` and `.git/hooks`.** No rule in
  `pptmstr/gate/` names `.git`, and `gate.sandbox.containment_settings` denies writes only to
  pptmstr's own record directories. The retrospective §2.5 says `git` writes to `.git/config`
  failed in some leads' sandboxes [lead], which suggests a CLI-side protection on Bash; whether the
  `Write` tool is held to it was not checked. **Treat both as writable** until a run says
  otherwise.
- **The sandbox's network is one host.** `containment_settings` sets `strictAllowlist` with one
  allowed domain and calls it "the control … if only one of these is ever kept, keep this one".
  `DENIED_CREDENTIAL_FILES` denies `~/.ssh`, `~/.aws` and the two Claude credential files.
- **Decisions have `reversible: bool | None` and no undo text.** `model.Decision.reversible` is
  three-valued with no default; `bus._stated_reversible` keeps an unreadable value as unstated
  and says so in the reply. Nothing anywhere carries how to undo.
- **On-disk records are versioned.** `commandfile.FORMAT = 1`; unknown keys are ignored, and a
  file of a newer format is shown and never touched.

## The hazard every grant has to answer

A grant is a command that runs outside the sandbox, as the operator, with their credentials and
network, without a person reading it. The break-glass record's finding is that for the commands
asked for most, the string does not decide what runs: `git fetch` in the session's repository
runs whatever `core.sshCommand`, `credential.helper` or `core.fsmonitor` in `.git/config` name,
and the session can (by the reading above) write that file. An allowlist of strings — the
leads' ask and the archived recommendation — therefore grants whatever the session last wrote
into the files the program reads. Matching the string more carefully does not help: the string
is not the input that matters.

So a grant must fix every input that decides what runs, not only the string:

1. **the program**, resolved to an absolute path at grant time, outside every directory the
   session can write;
2. **the arguments**, as an argument vector with no shell, and any value the agent supplies held
   to a pattern;
3. **the working directory**, one the session cannot write and that holds no repository, so no
   repository configuration is read;
4. **the environment**, built by pptmstr from the operator's login environment with the entries
   the break-glass runner already strips, and nothing the agent supplies.

Read-only *at the far end* (an IAM role, a fine-grained token) is a property of the credential.
pptmstr cannot see it and does not claim it; the grant line says whose claim it is.

## Proposals

### R1 — a grant is an argument template, not a string

**R1.** The operator grants **templates**: an absolute program, a fixed argument list, and named
holes, each hole with a pattern (default `[A-Za-z0-9._/-]{1,200}`, never starting with `-`). For
example, typed at launch:

```
gh pr view {number} --repo acme/api --json state,headRefOid,mergedAt
gh pr diff {number} --repo acme/api
gh pr checks {number} --repo acme/api
gh run view {run} --repo acme/api --log-failed
aws ec2 describe-instances --profile ro-infra --instance-ids {id}
```

pptmstr runs a granted template with `subprocess` and no shell, from an empty directory it
creates under its own records (which the sandbox denies writing), with the environment of point 4
above. A hole
takes one argument, never more, so a value cannot add a flag. With `--repo` given, `gh` does not
need a checkout (**general knowledge, not checked**; the first build step checks it, and a
template that needs a checkout cannot be granted).

What this answers: `gh pr view/diff`, `gh pr checks` and CI run status — the bulk of what the
leads asked for — run with no repository input at all. What it does not answer, stated so it is
not read as covered:

- **`git fetch` is not grantable.** It reads the session repository's configuration and writes
  into `.git/`; no fixed working directory changes that. It stays a row. What leads used it for —
  "is X merged, what is its head" — is `gh pr view … --json state,headRefOid,mergedAt` or
  `git ls-remote <url>` from the empty directory, both grantable.
- **`terraform` is not grantable** in the infra repository: the backend configuration that
  decides where state is read from, with the operator's credentials, is a repository file.
- **Output is agent-readable text from outside.** A PR body or CI log is attacker-influenced; it
  reaches the asker under the output mark the break-glass tools already use, and its root.

**R2 — refused at grant time:** a program under the session's directory or any directory the
session can write (a session launched in `$HOME` gets no grants); a relative program; a template
whose first argument after the program begins with `-` before any subcommand (the `_refuse_git`
reason, kept); a hole inside an argument rather than the whole of one (`--repo={r}`) unless its
pattern excludes `=`; more than, say, 12 templates per session.

**R3 — typed at launch, kept with the session's records, confirmed again at resume.** The New
Task dialog takes grants for a contained session, one template per line, shown back as the
program's resolved path, the argument vector and each hole's pattern. The archived
recommendation said "never loaded from a file"; its reason is that a file the session can write
is the session granting itself. A file under `sessions/<id>/`, which the sandbox denies writing
(`denied_record_writes`) and the gate keeps outside the write region, is not that file. Without
persistence a resumed unattended session has no grants, and an unattended resume is the case
grants exist for. So the grants are written to `sessions/<id>/grants.json` at launch, and **a
resume shows them to the operator and arms none until confirmed** — one press, under the dialog's
existing confirm. **(O1)** Whether the operator accepts persisting grants on those terms, or
wants them retyped at every resume. Until answered, the build persists nothing and a resume has
no grants (the archived recommendation's reading).

**R4 — a granted run says it was granted, everywhere.** `Run` gains `approval: ByOperator |
Granted(template, values)`. The asker's reply, the DETAIL listing and the run's record each say
"ran under a grant typed at launch; nobody read this run". A granted run owes no row (that is its
point) and is listed in DETAIL beside the commands the operator ran, never drawn as one of them.
`run.json` for a granted run is written as **format 2**, so a build that predates grants shows it
as a newer record and never as a run the operator approved. `edited` stays false for a granted
run.

*As built (cmd-G4s, cmd-G4o, 2026-11-22):* "owes no row" means **no approval row**. A granted run
never sits ASKED; it goes straight to RUNNING. While it runs it keeps its NEEDS YOU row, marked as
granted, because that row is the only place a running command can be stopped
(`command_view`'s running body). `Command.owes_row` also decides detaching, hiding and the
per-asker caps. A granted run that ends unsupervised still owes a row, since only the operator
can settle it. cmd-G4o, which would have dropped the running row, was closed as not a defect
(builder-98's reading).

*As built (cmd-G2n, 2026-11-22):* format 2 alone does not do that. A build reads a newer-format file
from the keys it knows and shows it (`test_a_newer_format_is_shown_named_and_added_to_by_nothing`).
So a granted `run.json` also omits `text` and `shell`, which makes a build from before grants read
it as unreadable and newer rather than as the operator's run. A granted run has `shell == ""` and
`text == shlex.join(argv)`: the runner must run `Granted.argv`, never `text`, and must branch on
`approval` before it checks the shell; anything that renders `shell` sees an empty string. A
`run.json` of format 3 or above with no `approval` key reads as the operator's, so a later
non-operator approval must be written under `approval` with a kind of its own.

**R5 — a new tool, not a match inside `request_command`.** `run_granted(grant, values)` names a
template by its index or label and supplies the holes; it returns an id at once and the result is
read with `read_commands`, as D2 requires. `request_command` is unchanged: a string that happens
to equal a granted template still goes to the operator. Rejected: auto-running a
`request_command` whose string matches a grant. Matching a shell string against an argv
template re-introduces quoting as a security boundary, and an agent could not tell in advance
whether its command will be read by a person.

### R6 — delegated read profiles are templates with a credential baked in

§3 row 10 asks for read-only profiles declared at kickoff. Two shapes were weighed:

- **Widen the session's own sandbox** — let a contained `Bash` read `~/.aws/config` for one
  profile and reach the provider's hosts. Rejected: it opens the network allowlist the sandbox
  docstring names as the one control to keep, and a cloud provider's API hosts are reachable by
  anyone (an S3 presigned upload needs no credential of the operator's), so a widened host list
  is an egress path for the tree regardless of how read-only the credential is.
- **R6.** A profile is a set of R1 templates that carry the credential selection in their fixed
  arguments (`--profile ro-infra`) or in a named environment entry the template declares
  (`AWS_PROFILE=ro-infra`, typed at launch, not supplied by the agent). It runs outside the
  sandbox with no repository input, and the network allowlist does not change. **Whether the
  profile is read-only is the operator's credential's property**, and the launch dialog says so on
  the profile's line: "pptmstr does not check that this profile cannot write". The infra lead's
  "apply status" is reachable this way only where it is a CI run or a provider API read; a
  `terraform` read from the repository is not (R1).

### R7 — every command says what it writes, in a field of its own

`request_command` gains a required `writes`: either the word `nothing`, or a list of one to four
`{environment, target}` pairs (`{"environment": "staging", "target": "users table, grants
column"}`), each text bounded like `expects` and held to the same NUL and lone-surrogate rules.

**As built (cmd-W1, 2026-11-20):** the bounds are tighter than `expects`'s 1,000 characters and 8
lines: environment at most 40 characters, target at most 100, one line each; undo at most 300
characters and 4 lines. A `read_commands` reply by id shows every text whole within
`_MAX_BOARD_CHARS` (30,000); with these bounds its worst case is 29,966, and only because the reply
sum charges the larger of the string that ran and a refusal reason rather than both (a `Command`
holding both is refused at construction). If real undo paths need more than 300 characters, the
options are a read that shows undo and targets cut to a cap, or a larger reply bound. Not decided.

- **On the row** the writes are the first thing under the command block, above `reason` and
  `expects`, drawn in the warning colour when not `nothing`. They are the asker's words behind
  the author bar with the `| ` mark, never pptmstr's finding.
- **What the field cannot do:** an agent that writes `nothing` on a write task reproduces the
  "readonly-check" label in a more official-looking slot. The field does not detect a mislabel;
  it makes the claim one that can be checked and contradicted. So when the asker says `nothing`
  and pptmstr's own reading disagrees — `shellscan.is_read_only` refuses a segment, or a
  `RUNS_*` flag is present — the row adds one line under it: "asker says it writes nothing;
  pptmstr cannot confirm: <the first refusal or flag>". For "readonly-check" the line would have
  read "runs a script from the session's directory". That line is the whole of the detection,
  and it is advisory for the reason the breakdown is.
- **A request filed before the field** reads as "writes: not stated (asked before this field
  existed)", never as `nothing`. The request record stays format 1; the key is additive and an
  older build ignores it without claiming anything.
- **The hands lead's contract (§6)** maps onto the command: target is `writes`, final text is the
  command itself, expected state is `expects`, approver and time are the run record. The
  stop-and-report clause is the agent's own behaviour after `read_commands` and is left to the
  briefing.

### R8 — an undo path, on commands that write and on reversible decisions

- **Commands.** `request_command` gains `undo`, **required when `writes` is not `nothing`**: the
  steps that reverse the write, and the access those steps need. `none: <why>` is an accepted
  answer and is drawn as "cannot be undone". Drawn beside `writes`.
- **Decisions.** `raise_decision` gains optional `undo`. A decision filed with `reversible: true`
  and no `undo` is filed, not refused, and shown as "reversible: claimed, with no undo given" —
  refusing it would teach agents to write filler, and the three-valued rule for `reversible`
  (`model.Decision`) is not changed. When `undo` is given, the decision row adds one fixed
  question beside it: "Does this change remove the access its undo needs?" — the run's lost-admin
  case is exactly a correct undo that the change made unreachable.
- **Why not "required on anything touching accounts, permissions or infrastructure".**
  pptmstr cannot tell which commands touch those; the asker would decide, which is the same
  self-labelling R7 already has, and a second label beside `writes` adds nothing `writes` does not.
  Keying `undo` on `writes` covers the run's case (the account change was a write the asker would
  have had to declare) without a category list.

### R9 — a reviewer reads before the operator does, and is never the gate

The run's command was safe because "the coordinator happen[ed] to read the script". R9 makes
that read a thing that can be asked for and recorded, and keeps it from becoming what the
operator relies on.

- **`review_command(command_id, finding)`**, offered to every agent in the asker's session except
  the asker. One review per command per reviewer, write-once (`review-<role>.json` beside
  `request.json`), recorded through a `CommandReviewed` intent. The finding is agent text with the
  author bar and the `| ` mark.
- **The row appears at once.** It shows "not reviewed", or each review with who and when. Run is
  never held for a review. Holding it would make an agent's read the thing the operator waits on,
  and so the thing they trust instead of the block: the same hazard the archived record names for
  the breakdown ("it weakens the gate if the operator reads it instead of the block"). The
  reviewer also shares the asker's sandbox and reads files the asker's team wrote, so its verdict
  can be injected the same way.
- **Who reviews.** The briefing tells a lead to have its reviewer review a command that runs
  repository code (any `RUNS_*` flag) before or just after asking. **(O2)** Whether pptmstr should
  instead start a reviewer sub-agent automatically on every such request, at a token cost per
  command; until answered, it is the briefing's convention only. F1's verifier role, designed
  separately, would be a better reviewer here, since it can run the script's `--help` or a dry run
  inside the sandbox.

### R10 — a dependency preflight is a briefing rule now and a template later

Five commands for one build was the agent finding dependencies by failure. pptmstr cannot know a
build's dependencies, so no hook it runs can find them; what it can do is make one command enough.

- **R10a, now.** The unattended briefing's `request_command` section says: before asking for a
  build, ask once for a command that checks every dependency the build names (`command -v`,
  `--version` for each tool, `python3 -c 'import a, b, c'`) and reports all of them, and read the
  whole log, not the tail (A3 in the inventory makes the log path readable). The 12-segment bound
  allows such a command.
- **R10b, (O3).** A built-in grant template for tool versions and importability — `python3 -I -c
  <fixed script> {modules}` from the empty directory — would let the check run unread. `-I` keeps
  the session's directory off `sys.path`, but a `.venv` the session made is still the session's;
  the template would name the system interpreter by absolute path. Deferred until R1 is built and
  the operator says whether built-in templates are wanted, since a template shipped in pptmstr's
  source is one more thing a session working on pptmstr's own tree can edit.

## Open

- **(O1)** Persist grants under the session's records and re-confirm at resume (R3), or retype at
  every resume.
- **(O2)** An automatic reviewer sub-agent per command that runs repository code (R9).
- **(O3)** Built-in templates shipped with pptmstr (R10b), and whether the `gh` presets in R1's
  example are offered in the dialog or only typed.
- **(O4)** A session working on pptmstr's own tree can edit pptmstr's source, presets included,
  and its next launch runs them. That is true of the gate already and is not this record's to
  solve; it is noted so nobody reads R10b's presets as immune to it.

**O1–O3 answered (`dq-1de0e4d755c2`, 2026-11-20):** "1. They need a re-review. 2. No. 3. Yes?"
- O1: grants are kept with the session and the operator re-reviews them at every resume (R3); a
  grant not re-confirmed is not offered to the resumed session.
- O2: no automatic reviewer. The advisory review an agent chooses to call (R9) stays.
- O3: built-in grant templates ship (R10b). The answer carries a question mark, so they are built as
  presets the operator picks in the New Task dialog, never granted by default, and each shows its
  resolved form before launch like a typed grant.

## Measured

- **`gh` reads from a directory with no checkout** (run, operator command
  `cmd-20261120T212552Z-8323fded4571`, 2026-11-20; task cmd-G0). From a fresh `mktemp -d`, `gh`
  2.98.0, against the public `cli/cli`, PR 15109 (its latest merged) and run 44577807724 (its latest
  failed):
  - `gh pr view 15109 --repo cli/cli --json state,headRefOid,mergedAt`: exit 0, no stderr.
  - `gh pr diff 15109 --repo cli/cli`: exit 0, no stderr.
  - `gh pr checks 15109 --repo cli/cli`: exit 0, no stderr.
  - `gh run view 44577807724 --repo cli/cli --log-failed`: exit 1, "failed to get run log: log not
    found". That is the run's log being unavailable, not a missing checkout; no call printed "not a
    git repository" or "could not determine base repo".

  So `--repo` is enough for all four from an empty directory. Not covered: `gh pr checks` on an
  open PR, `gh pr diff` on a PR from a fork, and a `--log-failed` whose log exists.

## Not established

- Whether a contained session can write `.git/config` and `.git/hooks` through `Bash` or `Write`.
  The design assumes it can.
- That `sessions/<id>/` is outside the `Write` tool's reach for a session not launched in `$HOME`
  or `~/.config`. Read from `denied_record_writes` (Bash) and the archived record's statement on the
  gate; not run.
- Apart from the `gh` measurement under "Measured", nothing in this record was run.

## Build plan

Each step names what becomes true, the files it writes, and what it must not break. None of these
is boarded; the lead boards them once the operator has read this record or the round's rules say
to build without that. G-steps are grants, W-steps are the writes/undo fields, V is review.

| id | What becomes true | Files | After | Must not break |
|---|---|---|---|---|
| G0 | A run records that `gh pr view/diff/checks --repo` and `gh run view --repo` work from an empty directory, or which do not | none (a probe through `request_command`, recorded in this file) | — | Nothing is built on an unchecked `gh` behaviour |
| W1 | `writes` and `undo` exist on the request and on disk; old requests read as "not stated" | `command.py`, `commandfile.py`, `commandbus.py` (schema, refusals, reply text), `intents.py`, their tests | — | No request filed before the field reads as `writes: nothing` |
| W2 | The row draws `writes` and `undo` first, with the contradiction line | `ui/command_view.py`, `ui/inbox.py`, `tests/test_command_view.py` | W1 | The writes text is drawn as the asker's, never as pptmstr's finding |
| W3 | Decisions carry `undo`; "reversible: claimed, with no undo given" is shown | `model.py` (`Decision`), `bus.py` (`raise_decision`), `boardfacts.py`, `fleetsync.py`, `boardlog.py`, `ui/decision_view.py`, `decisiontext.py`, their tests | — | `reversible` stays three-valued with no default |
| V1 | `review_command` and its record exist; the row shows reviews and never holds Run | `command.py`, `commandfile.py`, `commandbus.py`, `intents.py`, `store/`, `boardfacts.py`, `fleetsync.py`, `ui/command_view.py`, `bus.py`, their tests | W1 | No review gates, delays or replaces the operator's read of the block |
| G1 | A grant template parses, resolves and is refused per R2, as a pure value | `pptmstr/grant.py`, `tests/test_grant.py` | G0 | A template's program and working directory are never under a session-writable directory |
| G2 | `Run.approval` exists; granted runs write format 2 | `command.py`, `commandfile.py`, their tests | G1 | An older build never shows a granted run as one the operator approved |
| G3 | The runner runs a granted template with no shell, from the empty directory, with the built environment | `commandrun.py`, `tests/test_commandrun.py` | G2 | The argument vector run is exactly the template with each hole one argument |
| G4 | `run_granted` is offered to contained sessions that have grants; replies say "granted, nobody read this run" | `commandbus.py`, `bus.py`, `gate/` registration, `templates.py` (briefing), their tests | G3 | A session without grants never has the tool; `request_command` is unchanged |
| G5 | The New Task dialog takes grants and profiles, shows the resolved form and the profile line | `ui/launcher.py`, `app.py` (pass-through), their tests | G1 | The dialog never presents a profile as read-only by pptmstr's check |
| G6 | Grants persist and re-confirm at resume | `sessionfile.py` or a new `grantfile.py`, `ui/resume_form.py`, tests | G5, **O1 answered yes** | No resumed session has an armed grant the operator did not confirm in that window |
| B1 | The briefing carries R10a and R9's review convention | `templates.py`, `tests/test_templates.py` | W1 | The briefing names a tool only where the tool exists |

W1–W3 and B1 need no answer and can start at once; V1 after W1. The G chain starts with G0 and
runs in order; G6 waits on O1.

*As built (cmd-G5m, 2026-11-22):* the directories a session "can write", which R2 and the
runner both need, are not stated anywhere in pptmstr. `gate.sandbox.containment_settings` sets only
`denyWrite`, and the CLI's write region is its own default. `launcher.session_writable` takes them
as the session's cwd, plus the main repository's git directory for a linked worktree, `$TMPDIR`,
`/tmp`, `~/.npm` and `~/.claude`. That list rests on a measurement **read from the sandbox
configuration of a harness session building pptmstr, not of a session pptmstr launched**: cwd,
`$TMPDIR`, `/tmp/claude`, `~/.npm/_logs`, `~/.claude/debug` and the main `.git`. Each entry is
widened to a parent, so an error refuses a grant or strips a search path rather than admitting
one. A program the operator keeps under `/tmp` therefore cannot be granted, and the refusal names
the directory. One function serves both `grant.resolve` in New Task and the runner's `writable`
lookup (`app.state.session_writable`), so the two cannot disagree. Grants are offered only to a new
launch whose rung is contained. A resume from New Task offers none (resumes are G6's). A press arms
only the grants its own reading resolved identically to the ones drawn. `app._launch` resolves
them again once the directory exists and refuses the launch on any difference.

*As built (cmd-G6m, 2026-11-22):* only a new launch writes `sessions/<id>/grants.json`, and it
never writes over an existing file. A resume never writes it, so dropping a grant in one resume
doesn't drop it from the next one's review. Each resume shows the launch-time grants again, each
re-resolved and re-refused against the directory as it is now, and arms none until the operator
ticks one confirmation in that window. Reopening the form, a resume that starts, dropping a grant
or leaving the contained rung clears that confirmation. A file that can't be read, or that a newer
build wrote, arms nothing and the form says so. A resume from New Task's session list arms none.
Two open points: a session's own Write or Edit to its grants file is parked for the operator
rather than refused (gate-grants makes it refused), and a built-in preset whose line doesn't
re-parse is refused at every resume (cmd-G6p keeps presets by key).

*Switched off by default (2026-12-03, `Settings.launch_grants`):* New Task's grants box and presets
and the resume form's kept-grants section are drawn only where the setting is on, and it is off
unless `settings.json` says `true`. Off, `LauncherState.shown_grants` offers none (so
`grants_hold` never holds Launch), `LauncherState.spec` builds `grants=()`, `resume_form.press`
arms no kept grant even where one was confirmed, and `app._start_launch` refuses a spec that carries any,
before it makes a worktree or reads the CLI version.
**A grant a session was launched with is not armed by its resume while the setting is off**: a
resume is a launch, and arming one arms `run_granted` for a session the operator has not chosen
to offer it to. Nothing is lost: `grants.json` stays and the resume form offers the grants again,
to confirm, when the setting is on. A session already running keeps what it was launched with, and
the gate reads none of this. All grant code, the presets and their tests stay.

*The file is the authority for the key (2026-12-06):* `settings.launch_grants_now` reads
`settings.json` once a frame (`app._feed_grants`) and at a launch (`app._start_launch`), so a hand
edit counts from the next frame in either direction, and `settings.save` writes the key as the file
says it, so saving the theme never puts a stale value back. A file that is missing or unreadable
says off. The settings dialog's Read-only page shows the key and where to edit it, and a resume form
where it is off says how many kept grants are not offered.
