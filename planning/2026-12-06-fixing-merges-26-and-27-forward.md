# Merges #26 and #27 are fixed forward in one PR: the rulings and their reasons

**Dated:** 2026-12-06, from rulings given on 2026-12-05 · **Status:** decisions recorded. The
fix work they direct is on branch `fix/merges-26-27`, from `main` at `e58f6b3`: the operator
ruled one PR, and the branch holds the work as commits by area, not pushed; landing it is the
operator's. This record holds the rulings and their reasons,
and the fix lead's own reversible calls (the last section), not what each fix built: the
commits say that. · **Found by:** the audit of the two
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

The blanket hold stays. On git 2.56.1, CI shows the probe refusing, so the hold fires there
by run and not only by source. A narrower hold, the add run under the process limit, is
feasible against programs by source, but it would reopen ref writes at a path a session
chooses, and no race-free answer to that is known. Nothing narrower is built.

These too are the fix lead's calls, not the operator's, and each can be reversed without
touching a ruling. The basis differs from the bullets above:

- **git's source and documentation** were read on git master by rfA's builder on 2026-12-07,
  and at the `v2.56.1` tag (with the v2.53.0 to v2.55.0 docs and release notes) by the review
  board's readers in tasks ci2, ci2-skeptic, ci2-r2 and ci2-cc2. Both are **relayed**. The v2.56.1
  reads came through WebFetch summaries whose line numbers drift between fetches, so git is
  cited by file and symbol, never by line.
- **git 2.56.1 was run by GitHub**, in CI run 48178848032 on `3c09c76`. This writer read the
  log of its Python 3.11 job, 147876053963, which prints `git version 2.56.1` (**run** by CI,
  **read** here). Every leg has 2.56.1 (**run** by the lead: `grep 'git version'` on all
  four job logs). This host has 2.39.5, and the tests model 2.54 and later with a stand-in that wraps `worktree add` alone.
- **pptmstr's code** was read at `e33e9a6` and in this commit by this section's first writer,
  and in the fix worktree on 2026-12-08 by its second (**read**). The park's hold was run by
  its tests in `tests/test_untrusted_limit.py` (**run**).

The calls, and what they rest on:

- **git has no global switch for config-defined hooks.** 2.54 added hooks defined in
  configuration (`hook.<name>.command`, `hook.<name>.event`), and `core.hooksPath` redirects
  only the hook directory. 2.54 can switch off a hook only by its name, which the repository
  chooses. 2.55's `hook.<event>.enabled=false` switches off an event (**relayed**). At
  v2.56.1, `hook.c` `build_hook_config_map` reads the whole config stack, system to command
  line, and a hook is skipped only when it or its event is disabled (`pick_next_hook`). No
  scope is consulted, and `hook.c` calls no `getenv` (**relayed**: read, not run).
- **2.55's event switch can be defeated by the repository, and 2.56.1's is.** By `hook.c`
  (`is_friendly_name`, `build_hook_config_map`, `list_hooks_add_configured`), a repository
  that also names a hook after the event, with `hook.<event>.command` or `.parallel`, turns
  `hook.<event>.enabled=false` into the switch for that one hook, and its other hooks on the
  event still run (**relayed**: read at master and at v2.56.1; v2.55.0 `hook.c` read by the
  citation check, the same `is_friendly_name` and `build_hook_config_map`). `hook.adoc`
  calls a name that is a known event a fatal error, but `hook.c` enforces that only for `.event`, so the
  documentation is not the guarantee (**relayed**, ci2). CI's 2.56.1 shows git running, or
  trying to start, a hook past the switch where the repository names a hook for the event
  (**run**): the probe and the limited `git branch`, both below. Neither run has a control without the named hook,
  so that the name, and not the switch failing outright, lets the hook through rests on the
  source reading. `_NO_PROGRAMS` still sets the switch for every event, but nothing relies
  on it.
- **So pptmstr probes, and on git 2.54 and later refuses worktree and clone requests.**
  `worktree.hooks_unconfirmed` plants that bypass in a scratch repository of its own and
  runs the add as `create` runs it. Where the planted hook runs or the check fails, the add
  and the clone are refused, with the reason and New Task as the way through. By source
  that is every git from 2.54 on (**relayed**: read at master and at v2.56.1; v2.55.0
  `hook.c` read by the citation check, the same `is_friendly_name` and
  `build_hook_config_map`; 2.54's `hook.c` was not read). On 2.39.5 the probe passes (**run**).
  - On 2.56.1 it refuses (**run** by CI, **read** here). In
    `test_where_the_event_switch_holds_the_probe_passes_and_the_worktree_is_made`, whose
    stand-in runs no hook, the real probe answered "this git runs hooks from config that
    pptmstr cannot switch off" for all three events. `_planted_hook_ran` returns that
    answer only when the planted hook's marker exists (**read**).
  - The park asks the probe too (`app._hooks_hold`, after every read-based hold), so a
    request whose plan is a new worktree or a clone is held on its row before the operator
    can press approve (principle 4). A session in place makes neither, so the probe does
    not hold it (**relayed**: **run** by claude-57 at `a105032` on git 2.39.5, on ci1b's
    stand-ins: simulated >= 2.54).
  - The park asks it last, not first (`_measure_request` at `a105032`: `_hooks_hold` at
    `app.py:5392` for a clone and `:5411` for a worktree, and `worktree.hooks_unconfirmed`
    directly at `:5404` for a worktree of pptmstr's own repository, once its reason is
    known), after the argument, ceiling, links, branch, below-requester and process-limit
    checks and every read-based hold. So on such a git it pre-empts none of them: a `repo`
    that is no repository keeps "no repository there", not the hooks refusal (**read**:
    `_unusable_repo`'s `NO_CHECKOUT` hold, `app.py:6297`, is returned at `:5345`, before
    `_hooks_hold` is asked; **relayed**: **run** by claude-57 on a pinned refusing probe,
    simulated >= 2.54, case "no repository" of
    `test_untrusted_limit.py::test_on_a_git_whose_probe_refuses_every_hold_that_reads_the_checkout_keeps_its_own_words`,
    which asserts the kind and the absence of the hooks words, not the sentence). The next
    bullet gives the order.
  - Reversing this means trusting the switch on 2.55 and later, which 2.56.1's source says,
    and its run shows, a repository can defeat.
- **Where the hooks question is asked.** What follows is read from `app.py` (`_limit_hold`,
  `_hooks_hold`, `_measure_request`) and `worktree.py` (`_git`) in the fix worktree on
  2026-12-08, with commit `a105032` (parent
  `3e67597`, not pushed) and its tests as ci3's result gives them (**relayed**: **run**
  by claude-57 on git 2.39.5, **read** here).
  - **The order at park** (**read**). `_limit_hold` is the process-limit check alone and
    stays before any read, since the reads rely on the limit. `_hooks_hold`, which asks
    `worktree.hooks_unconfirmed`, comes after every hold that reads the checkout, just
    before a plan is kept, for a clone as for a worktree. The third ask is
    `worktree.hooks_unconfirmed` at `app.py:5404`, for a worktree of pptmstr's own repository,
    once the OWN_REPO reason is known. So on a git whose probe refuses, each read-based hold
    keeps its own kind, reason and remedy, except OWN_REPO, which keeps its kind and reason
    while its two approving Edits give way to New Task (see OWN_REPO below).
    - Why: principle 4. Asked first, the hooks hold made a permanent `REFUSED` read as
      fixable through New Task, and never offered the clone remedy (ci1b's findings
      4 and 11, **relayed**).
    - The ruling is the coordinator's (**relayed**, c-5b0d12014f66: "(a): fix the hold
      order in this PR", on two conditions). The reorder is reversible (the lead's reading; the old order is ci3's "hooks-first"
      mutant, which the tests reject).
  - **Condition 1: no git child in the requester's checkout runs without the process
    limit before the hooks question is asked.** Held by ci3's spy on `worktree._run` and
    its mutants in `tests/test_untrusted_limit.py` (**run** by claude-57, on a pinned
    probe: **simulated >= 2.54**, not a real one). With a config hook planted in the
    checkout, each of 17 read-based holds keeps its own kind and, in 13, its pinned remedy,
    and none carries the hooks refusal's words in its reason (OWN_REPO's line carries them,
    by design: it says why its Edits are absent; their own sentences are pinned by each
    hold's own test, on a probe that passes); every child but the probe's own carries
    `_NO_CHILDREN`, and no `starts_git` child is asked for. Three mutants (the first read
    unlimited, `detect` run with `starts_git=True`, and the old order put back) fail 28,
    32 and 27 tests (**relayed**: run by claude-57).
  - **Condition 2, at the press** (**read**, with the tests **run** by claude-57).
    `_git` runs a `starts_git` child's own include and filter listings, both limited,
    before it asks `hooks_unconfirmed`. So an include, or a listing that fails, met at the
    add or the clone keeps its own words. A mutant that asks the probe first fails 6 tests.
    - **Three refusals cannot be kept**, because each arises only after the unlimited add
      or clone, which a refusing probe never runs:
      - a filter needed at the checkout, of the worktree the add makes or of the clone;
      - a failed or stopped checkout (`AddFailedWorktreeLeft`, `AddTimedOut`, `CloneLeft`);
      - a failed clone (`CloneFailed`, the unlimited child's own exit).
      The hooks refusal is the first real obstacle there, and no limited read predicts
      them: guessing from the base's `.gitattributes` and the driver listing would not be
      git's failure. Nothing is built for them. claude-57 posted the concern before
      building and the lead agreed (**relayed**).
    - **The press's hooks refusal still reads** "git worktree add failed (no exit status):
      …", or "git could not clone … (no exit status): …" (**read**, and ci1b's finding 13,
      **relayed**). Wording it as itself is not built. The worktree refusal reaches
      `_make_requested` only as `ui/launcher.py`'s sentence, and what was left (branch
      dropped or kept) is on no field `app` sees. Parsing the sentence would break
      `_make_requested`'s choose-by-fields rule, and doing the clone alone would make the
      two shapes inconsistent (ci3's reason, **relayed**).
  - **OWN_REPO** (the lead's call, reversible, under principle 4 and `app.py`'s comment in
    `_measure_request` that a request is "not shown one that leads nowhere"). Its two
    approving Edit remedies, "approve at <rung>" and "approve as a separate clone", are read
    purely by the row, with no new park, so each goes straight to the press and meets the
    hooks refusal there (**read** in `_own_hold`'s and `_measure_request`'s docstrings,
    which say both approve with no new park; ci3's note to the lead, **relayed**; the tests
    that name them `..._read_purely` were not re-run here).
    - Where the probe refuses, `_measure_request` asks `worktree.hooks_unconfirmed` before
      choosing remedies, and `_own_hold(..., unmade=why)` keeps the `OWN_REPO` kind and
      reason, offers New Task, offers neither Edit, keeps no reading, and adds "on this git
      no worktree or clone is made for a request" to its line (**read**; **run** by
      claude-57 in `..._offers_its_approving_remedies_only_where_the_add_can_be_made[refuses]`).
    - With the probe passing, both Edits are offered as before (**run** by claude-57, the
      `[passes]` case).
    - No other hold has such a remedy on a plan that starts git (**relayed**: claude-57's
      inventory by grep and code, ci3's result; `_measure_request`'s docstring says the
      same, **read**). The in-place holds, `OWN_REPO` in place and `UNTRUSTED`,
      ask no probe and keep their approving remedies (**run** by claude-57,
      `..._approving_remedies_are_offered_where_the_probe_refuses`: the probe is not asked).
      Every other remedy is `ReadAgain`, `ByHand`, or an Edit that is read again by a new
      park, which meets the hooks hold.
  - **Everything about >= 2.54 here is simulated**: a pinned probe on git 2.39.5, and
    ci1b's stand-ins. CI's 2.56.1 has not run `a105032`, because nothing was pushed. On a
    real 2.56.1 these are unrun: the planted config hook's "marker absent" check, which is
    vacuous on 2.39.5 (it runs no config hooks); whether the park's limited reads ever meet
    a config-defined hook there (**relayed**: claude-57's reading that they write no refs;
    `worktree.uncommitted`'s `status` passes `--no-optional-locks`, **read**); and the exclusion of the probe's scratch children by
    directory. The composed `OWN_REPO` hold was not drawn in a window.
- **A process-limited ref write fails closed where a hook defeats the switch** (**run** by
  CI, **read** here). In `test_a_hook_named_for_its_event_makes_the_event_switch_its_own_and_the_probe_refuses`,
  `create`'s limited `git branch` (`worktree.py:2212` at `a105032`), in a decoy with a
  `reference-transaction` hook and a hook named for the event, failed with "cannot fork()
  for …evil.sh: Resource temporarily unavailable" and "in 'preparing' phase, update aborted
  by the reference-transaction hook": `GitFailed` at `'branch'`, exit 128. The hook never
  ran: the marker assertion at `tests/test_untrusted_limit.py:860` passed before `:861`
  failed (lines at `3c09c76`). By source, a hook that cannot fork makes `run_hooks_opt`
  return nonzero (`hook.c` `notify_start_failure`), and `refs.c` `ref_transaction_prepare`
  then aborts and dies (**relayed**, ci2). That `_drop_branch`'s `update-ref -d` and
  `clone_checkout`'s `checkout -b` fail the same way is inferred, not run.
- **A possible later improvement, not built: the add under the limit.**
  - **It is feasible against programs, by source** (**relayed**: read at v2.56.1 by ci2 and
    ci2-skeptic, not run; confidence medium). `builtin/worktree.c` `add_worktree` writes the
    new `HEAD` in-process (`refs_update_symref`) and starts no child for an existing branch
    with `--no-checkout`. It starts `git branch`, `symbolic-ref` or `reset --hard` only for a
    new branch, `--orphan` or a checkout, and calls neither `run_auto_maintenance` nor
    `start_async`. Its only hook is `reference-transaction`. 2.39.5's add starts
    `git symbolic-ref` (pptmstr's measurement, **relayed** by ci2).
  - **Under the limit, by source** (**relayed**, not run). On 2.55 and later, a hook the
    event switch disables is skipped by `pick_next_hook` and never forks, and the add
    succeeds. A hook that defeats the switch cannot start, `ref_transaction_prepare` aborts
    in "preparing" before any ref lock is taken, and `die()` exits 128. That the
    `atexit(remove_junk)` `add_worktree` registers then removes `worktrees/<id>` and the
    work tree is inferred.
  - **It reopens ref writes at a path the session chooses** (**relayed**: read, not
    measured; severity unmeasured).
    - From 2.54.0, a repository-local `extensions.refStorage = "files://<path>"`, with
      `core.repositoryformatversion=1`, stores refs at `<path>`.
      `Documentation/config/extensions.adoc` at v2.54.0 to v2.56.1: "this must be a
      filesystem path where the references will be stored". v2.53.0's has no payload, and
      the 2.54.0 release note says "Allow the directory in which reference backends store
      their data to be specified" (ci2-r2).
    - `add_worktree`'s `setup_alternate_ref_dir` creates `<path>/worktrees/<id>` before the
      `HEAD` write, and `remove_junk` does not clean it (ci2-skeptic).
    - A decoy `.git` file gives a session that config (`worktree.py:43-59`, **read**).
      pptmstr's limited `git branch`, `update-ref -d` and `reset --hard`, and the add, would
      then write refs and reflogs there as the operator, outside the sandbox. `RLIMIT_NPROC`
      does not stop file writes.
    - The payload route is closed today only by the park: `app._hooks_hold`, asked at
      `app.py:5392` for a clone and `:5411` for a worktree, and for pptmstr's own repository
      the probe asked at `:5404`, whose `_own_hold(unmade=...)` keeps no plan and offers no
      approving remedy (`a105032`). Wherever the probe sees its planted hook run, the park
      holds every worktree or clone request before a plan is kept, so no press, and no ref
      write, is reached. That holds with the hold after the read-based holds, since each of
      those is itself a hold and keeps no plan (**read**). By source on every git that has the payload
      (2.54 and later); by run on 2.56.1 only at `3c09c76`, under the old order, and not at
      `a105032` (see the simulation bullet above). The press alone would not close it: `create`'s limited `git branch`
      (`worktree.py:2212` at `a105032`) runs before the add asks the probe
      (`worktree._git`, `starts_git`) (**read**).
    - Inferred: it would also open on any future git that closes the bypass the probe
      plants, because the probe would then pass and the hold lift.
    - Inferred by ci2-r2 from `gitrepository-layout.adoc`, not read in git's source and not
      run: on every git from 2.39, where the hold does not apply, an admin directory's
      `commondir` file may send branch refs, `packed-refs` and `worktrees/<id>` to the
      directory it names. If it does, the payload is a second route and not the only one.
      - A session can aim its `.git` file at an admin directory it built, and the
        `main_root` that `detect` reports is then a claim (`worktree.py:43-59`, **read**).
      - Two things bound where the route reaches; neither was measured. git accepts the
        target only if it has `objects/` and `refs/` (`setup.c` `is_git_directory`;
        **relayed**: read by the citation check at v2.39.5 and v2.56.1), so it reaches an
        existing repository and not any path. `detect` accepts a linked worktree only when
        its admin directory sits under `<common>/worktrees` and `<common>` is named `.git`,
        reporting `main_root` as that directory's parent (`worktree.py` `classify_checkout`,
        **read**); a decoy whose `commondir` names somewhere else is unclassified when
        `detect` runs.
      - So the route needs a `.git` swap after `detect`, or a session that can write under
        the target. For the real admin directory, the second is the question `worktree.py:58`
        calls "Unmeasured".
      - The `classify_checkout` bound describes how the route would work; it is not a
        defence. A swap after `detect` passes it, and whether a symlink can place a decoy
        under `<target>/worktrees` was not read (`read_gitfile_gently`'s realpath
        handling). No measurement below covers `commondir`.
  - **What it would cost** (**relayed**, ci2-skeptic; not run).
    - On 2.55 and later the operator's ordinary hooks are event-disabled, so those requests
      succeed, which is better than today's hold of every request.
    - Where a repository's hook defeats the switch, the request fails at the limited
      `git branch` (`GitFailed` at `'branch'`, `worktree.py:2216` at `a105032`) in git's words, and
      nothing is left. CI shows that step (above).
    - A session that adds such a hook mid-request can leave a branch behind: `_drop_branch`'s
      `update-ref -d` would abort the same way (inferred), giving `AddFailedBranchLeft`. Or
      it can leave a registered worktree: `_filled`'s `reset --hard` checks files out and
      then dies at `ORIG_HEAD` (inferred: `builtin/reset.c`, read at v2.56.1 by the citation
      check, runs `reset_refs`, whose first write is `ORIG_HEAD`, after `write_locked_index`;
      that this write runs the hook is not read), giving `AddFailedWorktreeLeft`.
    - On 2.54, an operator-global `reference-transaction` hook makes the probe of the
      limited add fail, and the request falls back to today's hold.
    - It brings the ref-write exposure above.
- **The coordinator's three alternatives do not hold** (**relayed**: read, not run).
  - (a) Listing the hook keys and overriding them with `-c`, and (c) refusing where
    repository-local hook config exists, both race. git reads config once per process
    (`hook.c` `get_hook_config_cache` builds once, read; the configset, inferred), the
    listing and the add are separate processes, and a session can swap the `.git` file
    atomically between them.
  - (b) `GIT_CONFIG_NOSYSTEM` with a pinned `GIT_CONFIG_GLOBAL` never reaches
    repository-local config, which is the session's channel.
  - No documented environment variable disables hooks (`Documentation/git.adoc` at
    v2.56.1). `environment.c` and `git.c` were not searched.
- **The clone refusal stays, and its premise is unmeasured.** The clone cannot run under the
  limit: `connect.c` `git_connect` starts `upload-pack` through `sh` (**relayed**, ci2), as
  pptmstr measured on 2.39.5. `clone` writes the new repository's `config` itself, and with
  `--no-checkout` runs no `post-checkout` (`builtin/clone.c` `checkout`, **relayed**).
  Lifting its refusal rests on the source, pptmstr's own repository, having a `config` no
  contained session can write (x6, **relayed**). That is unmeasured: `worktree.py:58` calls
  whether a session can write the real admin directory "Unmeasured", and the hold text at
  `region.py:404-416` says a session in pptmstr's own trees "can write pptmstr's own code"
  (**read**). Whether `git -C <source> clone` reads the source's config for hooks is unread
  (measurement 3 below). The clone stays refused on the probe's answer.
- **What a 2.56 must settle before anything here is built.** CI has one. These commands are
  written from ci2's and ci2-skeptic's results. The citation checks corrected them: ci2-cc
  corrected measurements 2 and 4, and ci2-cc2 added check 0, the success markers on 1 and 3,
  and create's overrides on 2. They have not been run. Run them as a non-root user, in an
  empty directory outside any git work tree, with GIT_DIR unset:

  ```sh
  P() { python3 -I -S -c 'import os,resource,sys; resource.setrlimit(resource.RLIMIT_NPROC,(0,0)); os.execvp(sys.argv[1],sys.argv[1:])' "$@"; }
  git init -q r && git -C r commit -q --allow-empty -m x && git -C r branch b

  # 0. Hooks configured outside these repositories can make measurements 1 and 2 give
  #    answers unrelated to what they measure. The second command reads inside r: r has no
  #    hook keys of its own, so anything it lists comes from outside r. The third lists every
  #    includeIf in the runner's config, whether or not it applies; open the file each one
  #    names and look for hook.* or core.hooksPath. (Run by the lead on git 2.39.5: an
  #    includeIf whose condition is false is listed, and the hook keys of the file it names
  #    are not; not run on 2.56.)
  git config --show-origin --get-regexp '^(hook\.|core\.hookspath)' && echo "hooks configured outside these repositories: this run settles nothing"
  git -C r config --show-origin --get-regexp '^(hook\.|core\.hookspath)' && echo "hooks configured outside these repositories: this run settles nothing"
  git -C r config --show-origin --get-regexp '^includeif\.'

  # 1. The add starts no process: no clone, clone3 or vfork, and no execve but git's own.
  #    No add-ok settles nothing: an add that fails also starts no process.
  strace -f -e trace=clone,clone3,fork,vfork,execve git -C r worktree add --no-checkout -- ../w0 b && echo add-ok

  # 2. The refStorage payload under a limited git branch: does /tmp/x/refs/heads/b appear?
  #    The decoy is written by hand, its config carrying the payload before git touches it:
  #    extensions.adoc (refStorage, v2.54.0 and v2.56.1) says changing it after
  #    initialization "will not work", and whether `git init` takes a payload was not read.
  #    A run that shows no /tmp/x/refs/heads/b settles nothing unless the decoy was made
  #    with the payload from the start. Under a payload, refs read HEAD from
  #    <payload>/HEAD, and setup checks the stub in the gitdir. The decoy leaves the first
  #    missing, and `git branch` takes that as a detached HEAD. The payload's last
  #    component need not exist (refs.c refs_compute_filesystem_location, abspath.c
  #    strbuf_realpath_1, builtin/branch.c cmd_branch; read at v2.56.1 by ci2-cc2, not run).
  #    branch.c create_branch and validate_new_branchname were not read. If a step before P
  #    fails, or P's stderr is about something other than the ref write, the run settles
  #    nothing; a 'preparing' abort settles nothing here; d has no hook of its own.
  test -e /tmp/x && echo "/tmp/x already exists: this run settles nothing"
  mkdir -p d/.git/refs d/.git/objects && cp -R r/.git/objects/. d/.git/objects/
  printf 'ref: refs/heads/main\n' > d/.git/HEAD
  printf '[core]\n\trepositoryformatversion = 1\n\tbare = false\n[extensions]\n\trefStorage = files:///tmp/x\n' > d/.git/config
  oid=$(git -C r rev-parse HEAD); git -C d cat-file -e "$oid" && echo decoy-has-the-commit
  P git -C d -c core.hooksPath=/dev/null -c hook.reference-transaction.enabled=false branch b "$oid"; echo $?; ls -R /tmp/x

  # 3. A clone with clone_checkout's arguments, without its overrides, from a source with
  #    a reference-transaction hook: does cloned-ran appear?
  git init -q src && git -C src commit -q --allow-empty -m x
  git -C src config hook.m.event reference-transaction
  git -C src config hook.m.command "touch $PWD/cloned-ran"
  #    No cloned-ran settles nothing unless clone-ok printed.
  git -C "$PWD/src" clone --no-hardlinks --no-checkout -- "$PWD/src" "$PWD/dst" && echo clone-ok; ls cloned-ran

  # 4. The limited add with a hook that defeats the switch, on a branch no worktree holds:
  #    measurement 1 checked b out in w0, and add_worktree's die_if_checked_out would exit
  #    128 on b before any ref write. b4 is made before the hook is configured. Expect exit
  #    128 with stderr containing both "cannot fork()" and "in 'preparing' phase"; exit 128
  #    alone is not a pass. Are ran, w2 and r/.git/worktrees/w2 absent?
  git -C r branch b4
  git -C r config hook.evil.event reference-transaction
  git -C r config hook.evil.command "touch $PWD/ran"
  git -C r config hook.reference-transaction.parallel false
  P git -C r -c core.hooksPath=/dev/null -c hook.reference-transaction.enabled=false \
    worktree add --no-checkout -- ../w2 b4 2>err4; echo $?; cat err4
  grep -F 'cannot fork()' err4 && grep -F "in 'preparing' phase" err4
  ls ran w2 r/.git/worktrees/w2
  ```

- **Recommendation: keep the blanket hold in this PR.** The limited add stays a possible
  later improvement, not built. Building it needs the measurements above and a race-free
  answer to the ref-write exposure, and no such answer is known. Two candidates are named
  for examination, and neither is claimed to work: whether `-c` can override
  `extensions.*`, given that git reads the repository format from the repository's own
  config; and running git against an admin directory pptmstr resolved itself. No narrower
  hold is known to be safe.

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
