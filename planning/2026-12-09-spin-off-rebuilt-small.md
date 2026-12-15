# Spinning off a session, rebuilt small

**Dated:** 2026-12-09 · **Status:** design. No code yet; the operator sets scope and order
before any PR starts. · **Replaces:** #26 (`2d11739`), reverted by #31 (`9cd46f7`) · **Reads:**
the audit `research/MERGE-AUDIT-26-27.md` (§13 included) and its decisions record, and the
scrapped fix's `planning/2026-12-06-fixing-merges-26-and-27-forward.md` (branch
`fix/merges-26-27` at `a9ca49c`). The audit is not merged into `main`, so it is cited by
finding id, not linked: `git -C <main checkout>-review show review/merges-26-27:research/MERGE-AUDIT-26-27.md`.

**Basis.** Code citations are **read** at `9cd46f7`. **Run:** a `grep -a` of the bundled
CLI 2.1.300 finds `TaskStop` among its tools and no `KillShell` tool. What `TaskStop` does to
a sub-agent is **relayed** (the scrapped fix's reading) and is PR (a)'s first check.

## What the operator asked for

> "All I want is a way to spin off new worktrees easily (and in the standardized placements)
> and have new sessions." (2026-11-30) · "We should be able to start sessions _without_ a
> worktree branch." · "Stopping _sub-agents_ should be possible even in an autonomous
> session." (2026-12-02)

#26 delivered these at +10,294 lines with two holes (A1, A29). Its fix grew to +14,837 and was
scrapped. The cause both times: each finding added features, tests and process, with no size
budget. This note gives each PR a budget. A PR that would exceed it stops and says why.

## The idea that keeps it small

Most of #26's weight went on protecting pptmstr from repositories and directories a session
could write: `git status` at park, the process limit, a git-version probe, the nested-`.git`
walk, the trust store. This design doesn't build those protections. It avoids the cases that
need them, with two rules:

1. **pptmstr runs no git in a repository an agent named until the operator has confirmed that
   repository.** "Confirmed" means the repository is the requester's own (the checkout pptmstr
   launched it in), or the operator typed or edited it on the row (the existing edit, which
   the operator gave "full power" on 2026-11-25). The requester's own repository is safe
   because a contained session cannot write its `.git/config` or `hooks`: the CLI binds them
   read-only (x6, run). With the config fixed, the existing `untrusted()` listing cannot race,
   and no config-defined hook is a session's.
2. **A requested session never reaches more than its requester already does.** That one rule
   covers in place. The base is the requester's own repository. A clone is of pptmstr's own
   repository, into a fresh directory.

Each rule replaces machinery. Rule 1 closes A1's route at the press (which predates #26) and
the git ≥ 2.54 config-hook gap (A13), with no process limit, probe or version gate. Rule 2
closes A29, A5 and A6 for in place without a walk or a trust store.

**Residual, stated:** an AUTONOMOUS New Task started at a directory *above* a repository can
write that repository's `.git` (A30). Neither rule covers it. It predates #26, it is the
operator's own launch, and the operator's directory-trust decision (decisions §3) is its fix.
That fix is separate work (see "Left out").

## Order and budgets

Smallest first. (d) comes before (c) so that (c) builds no remedy for a hold that (d)
removes. Lines are `+added/−deleted`, from `git diff --numstat main...` over `pptmstr/`
and `scripts/` for code and over `tests/` for tests. Each PR's commit body reports them.

| PR | Code | Tests | Agent-facing text |
|---|---|---|---|
| (0) a repository an agent named is confirmed first | +30 / −5 | +50 | +150 chars |
| (a) `TaskStop` is allowed, and a stop ends what the agent queued | +35 / −2 | +60 | 0 |
| (b) `base` | +45 / −15 | +70 | +250 chars |
| (e) in place, in the requester's own directory | +55 / −0 | +70 | +250 chars |
| (d) pptmstr's own repository as a `--no-hardlinks` clone | +80 / −35 | +90 | +150 chars |
| (c) a held row: one line, one remedy, no dead Approve | +80 / −30 | +100 | 0 |
| **Total** | **+325 / −87** | **+440** | **≈ +800 chars** |

#26 was about 3,700 code and 5,400 test lines. "Agent-facing text" is `request_session`'s
announced growth, which every session pays; #26 added 1,558 characters plus 1,264 for
`stop_agent` (audit §9).

---

## (0) A repository an agent named is confirmed before git runs in it

**Change.** In `app._measure_request`, a `repo` that names a repository other than the
requester's own is held at park, before `read_checkout` runs any git. The comparison is
realpath against the requester's recorded checkout, a string compare that runs no git. The
held row names the path and says what is at stake: "pptmstr would run git as you in a
repository an agent named". The way through is the existing `repo` edit: the operator
confirms or changes the path, and `app._reread` reads it as an operator-typed checkout.

**Reuses.** `app._below_requester`'s realpath handling (audit mutant M3d is the case to
keep), `launchrequest.checkout_of`, the edit path `app._reread` / `_reread_request` and its
tests in `tests/test_launch_requests_repo_edit.py`, and `RequestHeld`.

**Deletes or simplifies.** No code. It makes the scrapped fix's process limit, probe and git
≥ 2.54 hold unnecessary. On `fix/merges-26-27` those were several hundred lines with their
tests.

**Security property.** No git child runs in a repository an agent named, before the operator
has confirmed it. One test: a `repo` naming a scratch repository whose config defines a
`core.fsmonitor` marker writer is held, and the marker never appears. One mutant: drop the
hold, and the test fails.

**Cost, stated.** A coordinator that names `repo=` for a repository it doesn't run in now
costs the operator one more press (confirm, then approve). Today that is the A1 route.

## (a) `TaskStop` is allowed, and a stop ends what the agent queued

**What was wrong.** The CLI already has a tool that stops a sub-agent: `TaskStop`. pptmstr's
gate has never named it, so `classify` fails closed and parks it at every rung, AUTONOMOUS
included. Nobody answers a park in an unattended session. That is why sub-agents can't be
stopped there. #26 built a parallel `stop_agent` bus tool with its own ledger: about 750 code
lines, plus a tool-change notice because the announced tool list changed.

**Change.** In `gate/tools.py` `REVIEW`, `KillShell` (a name CLI 2.1.300 no longer has)
becomes `TaskStop`. AUTONOMOUS releases `REVIEW` whole; STRICT and PERMISSIVE review it as
they did `KillShell`, since it kills processes. On a `TaskStop` that stopped one of this
session's live sub-agents, settle it CANCELLED through the block `_settle_subagents_at_run_end`
already has (driver.py:5317, factored into `_cancel_subagent`), and withdraw its pending
commands and decisions through `CommandWithdrawn` / `DecisionWithdrawn`, giving the stop as
the reason (decisions §5, A7).

**First step, before any code:** read in CLI 2.1.300 whether `TaskStop` takes a sub-agent's
`agent_id`; whether `SubagentStop` fires for a stopped agent (then `_subagent_stop` must not
record it DONE); and that what it left running gets SIGTERM, then SIGKILL after 1.5 s
(relayed; decisions §5's rule). If the CLI can't stop a sub-agent by id, stop and report.
Don't rebuild `stop_agent`.

**Reuses.** `_settle_subagent`, the PostToolUse hook, the withdrawal intents, the CLI's kill.
**Deletes.** The dead `KillShell` entry. Avoided: the stop ledger, `Task.stopped`,
`_may_stop_claim`, and #26's tool-change notice machinery (about 130 code and 212 test lines).

**Security property.** After a stop, the stopped agent's queued commands and decisions
neither run nor stay in front of the operator. The announced bus tool list is unchanged. One
test for each. One mutant: skip the withdrawal.

**Board claims.** As for any gone holder: the root may release them
(`store/tasks.py` `_root_of_its_session`). No new rule.

## (b) `base`: stack a request on a branch

**Change.** `request_session` takes an optional `base`: a commit-ish in the checkout's
repository. Park resolves it once with `worktree._resolve_commit` (`rev-parse --verify
--end-of-options`, already a park child). The plan carries the resolved commit.
`worktree.preflight` and `worktree.create` already take any base. The project-settings
reading already reads at `plan.base`.

**Reuses.** `_resolve_commit`, `preflight`, `create`, `project_hold`, `_project_reading`.
**Simplifies.** `worktree.head_commit` becomes `_resolve_commit(dir, "HEAD")`.
`launcher._checked`'s "HEAD moved" refusal becomes "the base no longer resolves to the commit
the row showed", one check for both cases.

**Security property.** Before approval, the git a park runs stays within the read-only
children the audit inventoried (x6: `config` listings, `rev-parse`, `worktree list`,
`ls-tree`, `cat-file blob`). None is filter-capable, hook-capable or ref-writing. One test
records the subcommands a park with a `base` runs and asserts they are a subset of that set.

No `replace(plan, base=...)` over a union of plan types (A28).

## (e) In place, in the requester's own directory

**Built, because one rule closes A29.** A request that omits `branch` starts its session in
the requester's own recorded directory, with no worktree and no git. The rung asked may be no
higher than the requester's. A requester is never AUTONOMOUS (`ceiling_refusal`), so an
in-place session never is. The new session therefore reaches what its requester reaches and
nothing more:
- **A29 and A5:** no AUTONOMOUS session over nested repositories or `~/.ssh` that its
  requester could not already reach.
- **A6:** the project settings it loads are the requester's own. A contained session's
  sandbox denies writes to its cwd's `.claude/settings*.json` (read from this session's own
  sandbox settings), and `gate.reach.settings_written` covers a gated one.
- **The open PERMISSIVE question** (decisions, Open) doesn't arise: PERMISSIVE in place needs
  a PERMISSIVE requester, which already has that reach.

**Why not a subdirectory, or any directory.** A subdirectory's `.claude/settings.json` is
writable by its requester, the CLI re-reads hooks from it for the session's life (A6(b)), and
hooks run unsandboxed. Any other directory is A29 and A5, which need a walk or a trust store.
Both stay with New Task, the operator's own launch.

**Overrides S19, for in place only.** S19 says a request may ask for any rung, and the
operator approves it on the row. In place keeps no worktree between the new session and the
requester's files, so the cap is what makes a requested in-place session reach no more than
its requester. Worktree requests keep S19.

**Reuses.** `launcher.launch_directory` (New Task's no-branch launch),
`launchrequest.checkout_of`, the `Policy` order, and `driver._own_checkout_refusal` at
spawn, unchanged. The row gets one line: "shares <dir> with <requester>; no worktree".

**Security property.** A requested in-place session's directory equals its requester's, and
its rung is no higher than the requester's. One test: a STRICT requester asking for
AUTONOMOUS in place is refused, naming the cap. One mutant: drop the cap.

## (d) pptmstr's own repository as a `--no-hardlinks` clone

**Change.** On `main`, a request for pptmstr's own repository at a rung that writes
unattended is refused (`app._own_repository_refusal`), because a contained session in a
linked worktree can write the shared git directory's refs and objects. (d) plans a separate
clone instead, at the standard placement: `git clone --no-hardlinks --no-checkout -- <own
main root> <placement>` under `GIT_ALLOW_PROTOCOL=file`, then `checkout -q -b <branch>
<commit>` in it. A `clone: bool` on the worktree plan, not a new plan type.

`--no-hardlinks` matters here: a session writing objects in its clone can't then reach
pptmstr's own objects through a shared inode.

**Reuses.** `worktree.preflight`, `_git`, `untrusted()`, `create`'s outcomes, and the `clone`
fixture in `scripts/verify_worktree_containment.py` for the live check.

**Deletes.** `_own_repository_refusal`'s unattended branch and its tests. That case becomes a
plan.

**Security property.** The source is pptmstr's own checkout, never a path an agent named. The
clone's config is the fresh one git writes, in a directory no session can write before the
press, so its `checkout -b` runs no filter or hook from a session. A13 doesn't apply, because
the only hooks are the operator's own global ones. One test: the clone shares no inode with
the source's objects, and the session's directory is the clone, not a worktree of the
source. One mutant: drop `--no-hardlinks`.

**Landing.** The reply names the clone and branch; the steward fetches from it as from any
local remote.

## (c) A held row: one line, one remedy, no dead Approve

**Change.** A held row shows its reason's first line (`app._measure_request`'s reasons
already end in what to do). In place of today's disabled Approve (`inbox.py:2027`), it shows
the hold's one remedy, if any, and Deny. A remedy is a **pre-filled edit** through the
existing request edit (`app._reread`): "branch taken" pre-fills `<branch>-2`; (0)'s hold
pre-fills the named `repo` to confirm. The edited request is re-read and drawn as an ordinary
row, with the ordinary Approve; if it still holds, it says so again. A hold no edit lifts
names New Task as the way through (principle 4).

**Why a pre-filled edit, not #26's one-press remedy.** A remedy that approves on the press
needs its own drawing and its own approve path. That second path is where A2 (the clipped
plan line recorded as seen) and A3 (no warnings shown) came from. An edit goes through the
row the operator already reads, with its warnings, so neither defect can occur.

**Folds in A17** (predates #26; this PR raises its cost, because an edit puts a new row under
the cursor). `review.py:927` becomes `is_key_pressed(key, False)`, and the audit's
`test_audit_review_keys.py` test lands with it.

**Reuses.** `_reread`, `_reread_request`, `review.request_hold`, `withheld`. `RequestHeld`
gains one optional field, the pre-filled `Asked`; no `HoldKind` enum.
**Deletes.** The disabled-Approve branch for held rows, and `approve_held`'s held case.

**Security property.** Nothing approves a request except the ordinary Approve on a row whose
reading is current. One test: pressing a remedy launches nothing. One mutant: a remedy that
approves.

---

## Every audit finding, per PR

"—" means not applicable. **#27** marks findings in #27's code, outside this rebuild.

| Finding | Where it lands |
|---|---|
| A1 park route | Not rebuilt: no `git status` at park. (b)'s test pins the read-only park children |
| A1 press route (predates #26) | Closed by (0) |
| A29, A5, A6 | (e)'s cap and same-directory rule; nothing walks or trusts a directory |
| A30 (New Task above a repository) | Left out. Predates #26; it is the operator's trust decision (decisions §3) |
| A13 (git ≥ 2.54 config hooks) | (0) for repositories an agent named; (d)'s clone has only the operator's own config. No version gate |
| A4, A8, A10, A10b, A19, A20 | Don't arise: (a) keeps no stop state of pptmstr's own |
| A7 | (a) withdraws the stopped agent's queued commands and decisions |
| A9 | Doesn't arise: (a) claims nothing about the board |
| A11 | (a) uses the CLI's SIGTERM, then SIGKILL after 1.5 s; checked first |
| A2, A3, A12 | Can't occur: (c)'s remedy is an edit drawn by the ordinary row |
| A17 | Folded into (c) |
| A21 | — (no below-cwd claimed main is read) |
| A24 | Commit bodies claim only what was run |
| A28 | (b): no `replace` over a plan union |
| A25, K1, stale comments | Not carried over; nothing that cited them is rebuilt |
| A14 | Already fixed on `main` (`bus.py:3462`) |
| A15, A16, A18, A22, A23, A26, A27 | #27: separate work |

**The git ≥ 2.54 rule, stated.** From 2.54, a repository's config can define hooks that
`core.hooksPath` doesn't switch off. A repository that also names a hook after the event
defeats 2.55's per-event switch (relayed from the scrapped fix's source reading). So pptmstr
runs no ref-writing git (`branch`, `update-ref`, `worktree add`, `checkout -b`) as the
operator in a repository whose config a session could have written. Rule 1 keeps that rule
by never running git in such a repository unconfirmed, so no declared minimum or maximum git
version is needed. A version gate would be simpler than the scrapped probe, but it would hold
every requested worktree on CI's git 2.56.1 to guard a case that rule 1 never reaches.

## Left out, and why

- **The process limit (`RLIMIT_NPROC`), its probe, and the ≥ 2.54 hold.** (0) avoids running
  git where they would matter.
- **The persisted directory-trust store.** The operator decided it (decisions §3) for A30 and
  for agents' in-place requests anywhere. (e) doesn't need it, and A30 predates #26. It is a
  new store and gets its own note, not a slot in this rebuild.
- **(e), in place, as a whole** (scoped out 2026-12-10, through the coordinator). As
  designed it reaches only the requester's own directory, which is not worth its lines yet.
  A wider in-place request needs the trust store above. Below the requester, at another
  directory, or AUTONOMOUS, it would open hooks through `.claude/settings.json` (A6(b)) or
  reopen A29 and A5. New Task covers all of these.
  Request parity (2026-12-14) widened in place to any directory and rung. 2026-12-15 accepts A29 with no warning, and records A5 as following from that widening and A6(b) as warned only at the press: [a request launches as New Task does](archive/2026-12-15-a-request-launches-as-new-task-does.md).
- **A `stop_agent` bus tool, a stop ledger, persistence across resume (A4), and a tool-change
  notice.** The CLI's `TaskStop` is the convention (principle 3). A lead that later messages
  its stopped agent has chosen to resume it.
- **Requests naming a pptmstr worktree as `repo`** (#26's `_worktree_as_repo_hold` lift).
  `base` covers stacking.
- **#26's one-press remedies, `HoldKind`, the "live sessions" warning, and the
  next-free-branch search.** (c) replaces them with one pre-filled edit.
- **Filing the upstream `commondir` report.** It is the operator's.

## Settled (2026-12-10, through the coordinator)

(0) is built; each PR's merge is the operator's approval, and its description states the extra
press. (e) is left out (above). A11: (a) uses the CLI's stop as it is: an abort, then SIGKILL
of the agent's process groups after 10 s, with no SIGTERM step. (a)'s description says so.
