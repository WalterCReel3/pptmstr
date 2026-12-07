# Merges #26 and #27 are fixed forward in one PR: the rulings and their reasons

**Dated:** 2026-12-06, from rulings given on 2026-12-05 · **Status:** decisions recorded. The
fix work they direct is on branch `fix/merges-26-27`, from `main` at `e58f6b3`: the operator
ruled one PR, and the branch holds the work as 25 commits, not pushed; landing it is the
operator's. This record holds the rulings and their reasons,
and the fix lead's own reversible calls (the last section), not what each fix built: each
area's commit says that. · **Found by:** the audit of the two
merges, `research/MERGE-AUDIT-26-27.md` on branch `review/merges-26-27` · **Builds on:**
[`2026-12-03-spinning-off-a-session-is-one-approval.md`](2026-12-03-spinning-off-a-session-is-one-approval.md)
(#26),
[`2026-12-03-the-operator-keeps-one-question-in-view.md`](2026-12-03-the-operator-keeps-one-question-in-view.md)
(#27) and
[`2026-10-07-a-session-can-run-in-its-own-worktree.md`](2026-10-07-a-session-can-run-in-its-own-worktree.md)
(its D8)

**Basis.** Every ruling here is **relayed**. The operator gave them to the audit lead on
2026-12-05, one at a time, in a conversation this writer did not see. The lead kept them in a
scratch record, `.audit/operator-decisions.md` in the review worktree, which is not committed.
A writer turned that into `research/MERGE-AUDIT-26-27-DECISIONS.md` on `review/merges-26-27`
(commit `4fb7518`), cited here as "decisions §n". The operator's words below are copied from
the decisions file exactly, typos included. This writer compared each quote with the scratch
record on 2026-12-06 and found them identical (**read**). One ruling, the PR shape, reached the
scratch record after the decisions file was committed, so it is quoted from the scratch record,
and its section says so. Code citations are the report's or the lead's unless marked as read by
this writer. Nothing was run for this record.

**Tags**, as in the 2026-10-07 record. **(D)** is an operator decision: the decision is what the
quoted words say and no more, and the prose around a quote is the lead's wording or this
writer's. **(O)** is open: nobody has chosen. D2 carries neither, and says why. Neither do
the calls in "Calls the fix lead made": they are the lead's, not the operator's.

The audit report and the decisions file are on a branch that is never merged into `main`, so a
relative link from here would not resolve. **Sources**, at the end, gives the commands that read
them.

---

## The ruling: fix forward, in one PR (D)

The report recommended reverting #26 first and re-landing it with the fixes (report §2). After
the review the lead put three options to the operator: "(1) Fix forward in a new fix session ... (2) Fix forward here. I'd work on a new branch off `main`, commit, and not push. (3) Revert after all." The lead asked "Which one?". The operator answered: "2" (decisions §6).

The shape of the work is item 9 of the scratch record, which the decisions file predates: one
PR, one commit per area, on branch `fix/merges-26-27`. The operator's words there are "one PR".
One commit per area is the lead's.

- **What it replaces:** §2's recommended revert, as the course of action. §2's analysis, the
  disagreement it states, and §5's revert recipe stand as analysis (report §13).
- **Why:** the decisions file records no reason in the operator's words. The report had already
  noted that A1's route at the operator's press predates #26, so its fix is needed whether or
  not #26 is reverted (report §2, "EITHER WAY").
- Landing the branch is the operator's job. Nothing in this work is pushed.

## D1 — A worktree whose limited checkout fails is left, and the refusal names it; D8 unchanged (D)

Report §2 item 1 and §4(a). Under the A1 fix (§4(a) F3), an untrusted `create()` registers the
worktree with `worktree add --no-checkout` and then fills it with `reset --hard` under the
process limit.
A filter the checkout needs now fails after the worktree is registered. The question was
whether to (i) leave the worktree, or (ii) force-remove it under the limit, which would amend
the worktree record's D8.

**Decided: (i).** The operator: "It's a choice of simplicity for this one."

- The refusal names the leftover path, and the operator removes it by hand.
- D8 stands unamended: "Removal is an operator action only ... Never automatic, at any
  trigger"
  ([`2026-10-07-a-session-can-run-in-its-own-worktree.md`](2026-10-07-a-session-can-run-in-its-own-worktree.md)).
  Option (ii) needed an exception to it.
- **Why:** simplicity, in the operator's words. Principle 2 is its general form.

## D2 — The process limit is the Python `setrlimit` wrapper on every platform

**No tag: this was not an operator decision.** The report offered it as one (§2 item 2):
`prlimit` where present with a Python fallback, or the Python wrapper everywhere. The operator
said it never should have been offered:

> "Why even consider something that doesn't work cross platform if the gain is negligible?"

- **Applied:** on every platform, untrusted git starts through a Python stand-in that calls
  `setrlimit` with `RLIMIT_NPROC=0` and then execs git. `prlimit` is not used anywhere.
- **How `prlimit` reached the list:** it was the prototype's quickest Linux proof (x6). x9
  carried it forward as an option, and then the lead did, without filtering it (decisions §2).
  Principle 1 comes from this.
- **The first Mac launch is a check, not a decision.** That macOS enforces `RLIMIT_NPROC` is
  inferred, not measured (report §4(a); §11 lists macOS as inferred). The first Mac launch has
  to confirm that the startup check passes. If it fails, untrusted git is refused on that Mac.
  That is safe, but untrusted git does not work there. The check is item 10 of the report's
  live-window list (§10).
- **Two children run without the limit**, because each has to start git itself:
  `worktree add --no-checkout` and `clone --no-checkout` (commit `115d72d`). On git 2.54
  and later, what keeps a hook a repository's configuration defines out of them is not
  the limit but a probe, and on those gits worktree and clone requests are refused. That
  is the fix lead's call, not the operator's: "Config-defined hooks" under "Calls the fix
  lead made".

## D3 — Directory trust is persisted, as Claude Code does it (D)

**The question** (report §2 item 4, §4(b)): may autonomous sessions run over directories that
hold repositories, or that hold pptmstr's own tree? For agent requests the report offered (H)
hold, (D) per-repository denies, or (R) refuse. Finding A30 (report §13, read there at
`e58f6b3`) brings in manual New Task launches: one at a parent of pptmstr's checkout is allowed
with no hold. The answer is none of the three options.

**The operator's words.** On manual New Task launches: "Why would we stop the user?" The
direction:

> "use the convention of 'directory' trust in the way that claude code does. Keep the trust decisions in some persistence configuration. My frustration lately is being completely blocked in performing functions under thing guises of 'safety' but without the safety considerations being communicated or with knowing the user's use case."

**Decided.** The decision as the lead recorded it:

> An untrusted directory gets one screen the first time an unattended session would write there, saying what it can reach (repos below and their .git; pptmstr's own checkout if present), and asks to trust it; the answer persists. A trusted directory proceeds with no prompt, for New Task and agent requests alike. An agent request into an untrusted directory shows the same explanation on its row with "trust this directory and approve" as a one-press way through. The existing inside-own-checkout downgrade (launcher.py:3058-3077) becomes the same trust prompt.

`launcher.py:3058-3077` is the lead's citation. It is `granted_policy` in `pptmstr/ui/launcher.py`,
where an AUTONOMOUS New Task refused for its directory is seated at STRICT (decisions §3, read
at `e58f6b3` by that file's writer).

**Constraints** the lead raised and the operator accepted:

- The trust file sits where no session can write, with pptmstr's protected records under
  `~/.config/pptmstr/`.
- Trust is keyed on the resolved real path. The operator: "real paths (and tooling around that) are resolved naturally for most of our work".
- Trust does not touch A1. A1 stays a bug to fix outright.

The operator approved the decision and its constraints: "this looks good go."

- **Why:** the operator's reason is the "frustration" sentence above. The lead paraphrased it
  for the fix work: a safety hold must say what it protects and offer the operator a way
  through, and a persisted trust decision replaces repeated blocks. That line is the lead's
  paraphrase, not the operator's words (decisions §3). Principle 4 is its codified form.
  Taking Claude Code's convention rather than a mechanism of pptmstr's own is the operator's
  direction, and principle 3.

### Open: does PERMISSIVE in-place need the trust gate? (O)

Report §4(b) leaves this open. x9's hold keys on `requires_containment`, which is AUTONOMOUS
only. Nobody has checked whether an allowlisted file-writing command (`cp`, `mv`, `tee`,
`install`) at PERMISSIVE reaches a nested `.git` without a row. The trust decision is worded for
"an unattended session". Whether PERMISSIVE counts as unattended for this purpose has not been
decided (decisions, Open).

## D4 — `if_unanswered` is required again (D)

Finding A14 (report §3). #27's body shape for `raise_decision` made `if_unanswered` optional.
The older shape still refuses a blank one, and the unattended rule tells an agent that "what
you write in `if_unanswered` is then what happens" (`pptmstr/templates.py:386-391` at
`e58f6b3`, read by this writer). The choice was (a) required again, or (b) optional, with "none
given" shown.

**Decided: (a).** The operator: "Yes (a)."

- **Why** (decisions §4): it matches the old shape and the unattended rule. The report adds
  that on dismissal the asker is told to "go on as you said you would if it went unanswered",
  whether or not it said anything (A14, `pptmstr/decisiontext.py:560-562`, the report's read).

## D5 — A stop ends the stopped agent's pending work (D)

### A7: its queued commands and decisions are withdrawn

**Decided: withdraw both on stop.** Each one shows the stop's reason. If the lead wants a
command run, it asks for it itself. The alternative was to mark them "asker stopped" (report §2
item 6).

- **Why**, in the operator's words: "stopping should kill the in-flight actions considering we're losing context and usefulness of any downstream output."
- The record adds that the operator observed a stopped sub-agent cannot act on results, and
  that the lead had not asked for them.
- Principle 5 is its general form.

### A11: what it left running gets SIGTERM, then SIGKILL

The operator's first framing: "It should behave more like a SIGTERM (please wrap up) rather than a SIGKILL." The lead asked what that covers: only the processes the agent left running, or
the agent itself too. A stopped agent is refused every tool at once, so it cannot wrap up.

**Decided.** The operator framed the purpose as avoiding on-disk inconsistency during an
action. The rule:

1. Refuse the stopped agent's next action at once, as now.
2. SIGTERM whatever it has running, in the foreground or the background, so it can finish or
   clean up.
3. SIGKILL whatever is still running after a short grace period.

The agent itself gets no wrap-up window. "Please wrap up" applies to the processes it left
running, not to the agent. The operator: "That is the rule."

- **Why:** the operator's purpose, above. SIGTERM, a grace period, then SIGKILL is standard Unix
  process behaviour, which is principle 3.
- **Not ruled on:** how long the grace period is.

## Also ruled

The CLI's nested-repository `.git/commondir` gap (report §3 A29) is written up as a draft and
held, at `research/UPSTREAM-DRAFT-claude-code-sandbox-commondir.md` on `review/merges-26-27`.
The operator: "Let's write the draft and hold it.  Also report it to the coordinator." Filing it
is the operator's decision (decisions §7).

## The principles these rulings gave

The operator confirmed five principles as a set: "That's a good set." The wording is the lead's,
not the operator's (decisions §8). They are in [`CLAUDE.md`](../CLAUDE.md) under "How to think
here", each with an example taken from the rulings above.

| Principle | Example from |
|---|---|
| 1. A dominated option isn't a decision. This sharpens "Ask when it's genuinely ambiguous". | D2: `prlimit` |
| 2. Prefer the simpler action over cleverer machinery. | D1: the left worktree |
| 3. Follow established conventions instead of inventing mechanisms. | D5: the SIGTERM rule; D3: directory trust |
| 4. The operator is the authority on their own machine. A hold says what it protects and offers a way through; a trust decision is asked once and remembered. | D3: the trust prompt |
| 5. Work that can no longer be used is ended, not left pending. | D5: A7's withdrawal |

## Calls the fix lead made (reversible)

None of these is an operator ruling. Each is the fix lead's call, made while the fixes were
built, where the rulings above were silent, and each can be reversed without touching one of
them. The first has been put to the operator and waits for an answer. The code each names was
read by this writer at `0e2839d` (**read**). What the CLI does was read from the bundled CLI
by the builders, and is **relayed**. Nothing was run for this section.

- **Trust is matched on the exact real path, pending the operator's answer.** A directory
  below a trusted one is not trusted by it (`trust.trusts`, commit `7397c52`). Claude Code's
  rule, as read from the CLI the SDK bundles, is wider: a directory is trusted when it or a
  directory above it is; the walk up stops at the enclosing git root; and trust of the home
  directory lasts the session and is never persisted. `trust.py`'s module docstring records
  the difference. The lead has put the choice to the operator, and as of 2026-12-07 no answer
  has come (**relayed**). Adopting Claude Code's rule later is a change to `trust.trusts`
  alone, with the git root passed in; the store's format does not change.
- **An agent's in-place request inside pptmstr's own trees can be lifted by trust, as New
  Task's can** (commit `be17a5b`). Such a directory is `SensitiveKind.IN_OWN_TREES`, held as
  `HoldKind.UNTRUSTED` with "trust this directory and approve", so New Task and agent requests
  decide alike. A directory in a linked worktree of pptmstr's repository stays
  `HoldKind.OWN_REPO`, which trust does not lift (`app._own_in_place_refusal`): its session
  writes the shared git directory, which lies outside the trusted directory and which the
  reach text never names.
- **A stop ends what the agent left running through the CLI's own `stop_task`, with the
  CLI's fixed 1.5 s grace** (`driver.AgentSession._end_in_cli`, commit `663df25`). D5 left the
  grace period unruled. Only the CLI knows which processes are an agent's, so pptmstr asks it
  to stop each stopped agent and its descendants rather than attributing processes and
  timing the kill itself (principle 3). The CLI sends SIGTERM to the process group and every
  descendant, then SIGKILL 1.5 s later; the length is the CLI's and not configurable
  (**relayed**: read from CLI 2.1.300's embedded JS, not run). Known gap: a double-forked
  daemon, reparented away from the shell's tree before the kill, is in neither the group nor
  the descendants, and escapes.
- **The resume form has no trust control** (commit `be17a5b`). A resume from it into an
  untrusted directory that reaches something is refused at the press, with the reach text and
  "trust the directory from New Task" (`region.untrusted_said`).
- **The region walk stops at 250,000 entries** (`region.MAX_ENTRIES`, commit `b1f0452`). Past
  it, or at a directory it cannot list, the answer is `RepositoriesNotKnown`, which needs
  trust: the walk fails closed. So a large untrusted tree, one after `npm install` for
  example, asks for trust once. That such a tree passes the cap is inferred from the
  constant, not run.
- **The process-limit probe runs at the first untrusted git call, not at startup**
  (`worktree._limit_holds`, called from `worktree._git`, commit `115d72d`). Only a yes is
  kept, so a no is asked again by the next call. D2's check on a first Mac launch therefore
  shows at the first request that needs untrusted git, as that request's hold reason, not as
  a notice when pptmstr starts.

### Config-defined hooks on the two children that run without the limit

These too are the fix lead's calls, not the operator's, and each can be reversed without
touching a ruling. The basis differs from the bullets above. What git does on 2.54 and later
was read from git's documentation and source on 2026-12-07 by rfA's builder, and is
**relayed**. Nothing was run on a git that has config-defined hooks: this host has 2.39.5,
and the tests model 2.54 and later with a stand-in. The code named was read by this writer at
`e33e9a6` and in this commit (**read**). The park's hold was run by its tests in
`tests/test_untrusted_limit.py` (**run**).

- **git has no global switch for config-defined hooks.** 2.54 added hooks defined in
  configuration (`hook.<name>.command`, `hook.<name>.event`), and `core.hooksPath` redirects
  only the hook directory. 2.54 can switch off a hook only by its name, which the repository
  chooses. 2.55's `hook.<event>.enabled=false` switches off an event, and git master's
  documentation lists no switch for every hook (**relayed**).
- **2.55's event switch can be defeated by the repository.** On git master's `hook.c`
  (`is_friendly_name`), a repository that also names a hook after the event, with
  `hook.<event>.command` or `.parallel`, turns `hook.<event>.enabled=false` into the switch
  for that one hook, and its other hooks on the event still run (**relayed**: read from
  source, not run). `_NO_PROGRAMS` still sets the switch for every event, but nothing relies
  on it.
- **So pptmstr probes, and on git 2.54 and later refuses worktree and clone requests.**
  `worktree.hooks_unconfirmed` plants that bypass in a scratch repository of its own and
  runs the add as `create` runs it. Where the planted hook runs or the check fails, the add
  and the clone are refused, with the reason and New Task as the way through. By master's
  source that is every git from 2.54 on (**relayed**). On 2.39.5 the probe passes
  (**run**). The park asks the probe too (`app._limit_hold`), so a request whose plan is a
  new worktree or a clone is held on its row before the operator can press approve
  (principle 4). A session in place makes neither, so the probe does not hold it (**run**,
  on the stand-ins). Reversing this means trusting the switch on 2.55 and later, which
  master's source says a repository can defeat.
- **A possible later improvement, not built.** On git master, `worktree add --no-checkout`
  writes the new `HEAD` in-process and starts no child (`builtin/worktree.c`, **relayed**:
  read, not run; 2.39.5 starts `git symbolic-ref`). Where a probe saw that add succeed under
  the limit, `create` could run it under the limit, where no hook can start whatever the
  switch does, and worktree requests would work on 2.54 and later again. Only a git of 2.54
  or later can verify this, and this host has none.
- **The clone refusal is conservative.** The clone's source is pptmstr's own repository,
  whose `config` a contained session cannot write (x6, **relayed**), and `clone` writes the
  new repository's `config` itself, so no configuration a requester can write is in play.
  The clone is refused on the probe's answer all the same, because the probe tests the add
  and not the clone. Lifting the refusal for the clone alone is a later call.

---

## Sources

All on branch `review/merges-26-27`, which is never merged into `main`. Read them in any clone
that has the branch:

- The audit report, `research/MERGE-AUDIT-26-27.md`: findings, fix spec and runs (§1-§12) at
  `766ea6d`, and the §13 addendum at `4fb7518`.
  `git show review/merges-26-27:research/MERGE-AUDIT-26-27.md`
- The decisions file, `research/MERGE-AUDIT-26-27-DECISIONS.md`, at `4fb7518`.
  `git show review/merges-26-27:research/MERGE-AUDIT-26-27-DECISIONS.md`
- The demonstration tests that the fixes bring over as ordinary tests, `tests/test_audit_*.py`.
- The upstream draft, `research/UPSTREAM-DRAFT-claude-code-sandbox-commondir.md`.

Not committed anywhere: the lead's scratch record, `.audit/operator-decisions.md` in the review
worktree. It is the only source of the "one PR" ruling.
