# An approved request launches as New Task does

**Dated:** 2026-12-15 · **Status:** built on branch `wip/request-session-parity` · **Decided by:**
the operator, 2026-12-14 (the ruling) and 2026-12-15 (what it accepts) · **Changes:**
[`../2026-12-09-spin-off-rebuilt-small.md`](../2026-12-09-spin-off-rebuilt-small.md) (the
scoping-out of in place at another directory or AUTONOMOUS) · **Evidence:** the build and fix
tasks on this branch, whose tests are in `tests/test_request_parity.py` and the
`tests/test_launch_requests*.py` files, and three readings of the code by reviewers who ran
nothing. Where a line rests on the reading alone, it says so.

## Decided (D)

**D1. An approved `request_session` launches exactly as New Task would, and the holds that
only a request had become warnings on the approval row.** The operator, 2026-12-14. The
question put to them was "rebuild request_session so that an approved request is a New Task,
with warnings on the row instead of holds?", and the answer was "Yes". Their reasons: "I really
really don't understand _why_ a request session would still differ so sigificantly with New
Task.  So many holds and blocks." and "So the trust is punted to the user in the same way which
I'm sure most click through."

**D2. Two things the request row does not warn about are accepted.** The operator, 2026-12-15,
answering the lead's question of whether the row should also warn about them or accept both
as New Task parity, the question's premise being that New Task warns of neither: "Accept both".

- **(a) Project configuration the CLI loads from outside the compared `.claude` goes
  unwarned.** For a worktree: the main checkout's untracked `settings.local.json`, and its
  `.claude/skills` when the base has none. For in place: the parent directories up to the
  repository root, and the `settings.local.json` at that root. For both: `.claude`
  directories nested below the top level. An empty warning launches in one press while any of
  these load. **What the CLI loads from where is taken from the Claude Code documentation as
  the reviewer read it, not from the installed CLI**, and no run checked it.
- **(b) The second hole of #31 is open again, with no warning.** The hole is recorded in
  [`../2026-12-09-spin-off-rebuilt-small.md`](../2026-12-09-spin-off-rebuilt-small.md) as A29.
  An in-place AUTONOMOUS session can create a repository inside its directory and write its
  hooks. A later request naming that repository as `repo` runs those hooks, outside the
  sandbox, when its worktree is created. (Read from the code; the sandbox's write rules that
  let the session do it are relayed from that record and were not measured.)

**A5 follows from D1, not from D2.** The 12-09 record pairs A29 with A5, "no AUTONOMOUS session
over nested repositories or `~/.ssh`", so A5 reads as the `~/.ssh` reach. The 2026-12-14
brief allows an in-place request at AUTONOMOUS for any existing directory, as New Task allows
it, so an in-place AUTONOMOUS session at a directory above `~/.ssh` reaches it as a New Task
session there would. The operator's 2026-12-15 question did not name A5. This is the lead's
reading of what the ruling already allows, not a separate answer from the operator.

**A6(b), recorded under the same reasoning.** The same record's A6(b) is a requester writing
`.claude/settings.json` in a directory it can write, which that record says the CLI re-reads
for the session's life (not established here; see the follow-up below), and whose hooks run
outside the sandbox. An in-place request now reaches any directory.
The row lists what is under `<directory>/.claude` at the press, so a hook present then is
warned of. A write after the press is not re-read (see the limits below). The operator's
question did not name A6(b), so it is accepted here as the lead's reading of the parity
reasoning behind "Accept both", not as a separate answer from the operator.

**Also unwarned, recorded under the same reasoning: a hook that runs a script outside
`.claude`.** A hook in an unchanged `.claude/settings.json` can run a script, or a
`package.json` script, that the base changed, for example `npm run lint` or
`scripts/guard.sh`. The warning compares only the top-level `.claude`, so it is empty and one
press launches. The warning's own text says hooks run outside the sandbox. This is the lead's
reading of how far "Accept both" reaches, on the parity reasoning the operator gave (New Task
does not compare it either). It is not a separate answer from the operator. (Read from
`worktree.claude_changes`; what the CLI runs from a hook was not checked.)

## What the approve does now

- **A clean read launches in one press.** The press runs the reads, compares `.claude`, and
  starts the session when nothing was found and nothing failed.
- **The row comes back for a second press, which launches,** when the read found a `.claude`
  warning or uncommitted tracked changes, or could not compare `.claude` or read `status`, or
  the press resolved the path to another than the one written: an in-place `directory` that is
  a link or goes through one, a worktree `repo` that is a link or is below its checkout's top
  level. The row says "as written, ... resolves to ..." and the second press launches the
  resolved path. A trailing slash, `//` or `/./` is the same directory and takes one press.
  For an AUTONOMOUS request only: pptmstr's own repository is the one the session can write,
  or whether it is could not be read (the bullet on pptmstr's own repository, below).
- **An include in the checkout's git config stops the read that finds it** (the first press, or
  an operator's edit of `repo`). The next press reads the checkout unguarded, as New Task does,
  and launches if that read is clean. A warning on that read takes another press. (Read from
  the code; no test covers the warning case.)
- **A checkout that cannot be read at all is held**, with nothing to approve. (Read from the
  code.)
- **A press that could not read `status`, followed by the operator's press past that row,
  launches as New Task's second press does.** The launch runs its own plain `status`. If it
  finds changes, the request is held and ends: the requester is told the changes could not be
  read at the press, and is not told the press read the checkout clean. If it cannot read
  `status` either, the worktree is made from the commit. Only "could not read" is accepted
  this way; changes the row listed are accepted as before.
- **What the warning compares.** For a worktree: the paths under `.claude` (any casing) in the
  base commit that differ from, or are absent on, the default branch (`origin/HEAD`, else
  `origin/main`, else `origin/master`; local refs only, no fetch), plus every symlink and
  gitlink at or under `.claude`, listed whether or not it differs. For in place: what is
  under `<directory>/.claude` on disk, with the directory resolved once at the press and that
  resolved path the one launched. Links are listed and not followed.
- **The row says before the press** that the default-branch comparison relies on local refs a
  contained session can rewrite, and that the session can write the main repository's git
  directory. Neither needs a read. That holds for a worktree request. An in-place request of
  a sandboxed session says it conditionally ("if this directory is in a linked git
  worktree"), because whether it is one is a question for git, and none runs there before the
  press; it names no repository, and the comparison with the default branch is not made in
  place.
- **No git runs and no file is read in a requester-named directory before the press.** The park
  makes one `isdir` stat.

## Differences from New Task that remain

- **An uncommitted change found only at launch ends the request.** The requester is told to
  commit or stash and ask again. New Task offers another press. This also holds after a status
  read that failed on the press, with the message saying the press could not read it.
- **A press that read `status` clean, followed by a launch whose plain `status` cannot be
  read, ends the request** ("ask again once git can read it"). New Task would offer another
  press. Asking again reads the checkout fresh at a new press, so this is a retry. (Run:
  `test_a_status_that_failed_only_at_the_launch_after_a_clean_press_still_refuses`.)
- **Accepting uncommitted changes covers changes made after the press.** The second press
  accepts the checkout's uncommitted changes and not the list the row showed, so the launch
  does not run `status` and goes past a change made after that press, as New Task's acceptance
  does. The worktree is made from the commit, so those changes are absent from it. (Run:
  `test_a_status_that_listed_changes_is_accepted_and_the_launch_runs_no_status`.)
- **A write to the checkout's git config can race the guarded read.** `worktree.untrusted`
  lists the config's includes, then its filters, and then runs the real call with those
  filters emptied. An include written before the first listing ends in a hold: the read
  refuses to detect, and the request comes back with no approve instead of the row that offers
  the unguarded read. A filter driver, or an include that brings one in, written after the
  filter listing and before the call is not emptied, and the guarded `status` at the press
  runs that clean filter as the operator, outside the sandbox. Any session that can write the
  checkout's config can do it, such as an in-place AUTONOMOUS session whose directory contains
  that checkout, and not only the requester. It happens at the press, before the operator has
  read the warnings. Its weight is bounded by D2(b), since the hooks of such a repository run at
  launch anyway. Main closed it for a repository below the requester's directory
  (`_below_requester`); that hold went with D2(b). Not closed in code. (Read from the code, not
  run; whether the CLI sandbox protects `.git/config` and `.git/hooks` of a repository nested
  at any depth was not measured.)
- **A path swapped for a link after the in-place check is not caught.** The launch resolves
  the directory as written once more and refuses if it differs from the row's path, and it
  starts in the resolved string, so re-pointing the written link afterwards changes nothing.
  What escapes is swapping a component of the resolved path for a link after that check. The
  window is not an instant when the session pool is at its cap: the session can wait in the
  queue, and the requester can make the swap while it waits, because the pool re-checks only
  the own-checkout rule before it spawns. (Read from the code.)
- **The in-place listing is read once, at the press.** A write to `<directory>/.claude` after
  the press is not re-read, so the session can start with configuration the row never listed.
  (Read from the code, not run.)
- **Main's two `repo` holds are gone, and one of them is a warning.** A `repo` inside
  `~/.pptmstr/worktrees` and a `repo` that is not a checkout's top level were held on main
  (f6c621e removed the checks and 964a614 their tests). A `repo` inside `~/.pptmstr/worktrees`
  is neither held nor warned: New Task plans from it as typed. A `repo` below its checkout's
  top level, or written through a link, is no longer held but is a warning on the row that
  comes back (`_repo_as_written_warning`, with the in-place counterpart on
  `RequestedInPlace.asked`), because the row before the press shows only the path as written
  and the press would otherwise make the worktree from a checkout the operator never saw
  named. A second press launches. The clone main made of pptmstr's own repository at
  AUTONOMOUS is a separate removal, recorded in the next bullet.
- **pptmstr's own repository is a warning at AUTONOMOUS, and only there.** On main an
  AUTONOMOUS request whose main repository was pptmstr's own got a `--no-hardlinks` clone, so
  the session could not write the refs, `HEAD`, index and objects pptmstr runs from; 0a8874e
  removed it, as New Task never cloned. The operator's ruling, 2026-12-17, on the
  coordinator's offer to "make the warning on the row name the repository and say it's
  pptmstr's own": "Let's go with the cheaper option." The rungs are the coordinator's
  ruling on that and not a separate answer from the operator: only a contained session
  gets the main repository's git directory in its sandbox (`launcher.session_writable`), and
  main's clone was AUTONOMOUS-only for the same reason, so a STRICT or PERMISSIVE request in
  pptmstr's repository launches on one press, as New Task does. The rule has two parts and
  one wording:
  - Before the press, at every rung, the row says the reach and names the repository as the
    requester names it (its `repo`, else its own directory). That is text from nothing read.
  - At the press, for a contained request, the row warns when the session can write pptmstr's
    own repository. For a worktree: the git directory of the plan's main repository is
    pptmstr's (resolved, so a linked worktree of either counts). In place: the resolved
    directory is, is inside, or contains the main checkout or any linked worktree of pptmstr's
    repository, which the press lists with `git worktree list` in `launcher.OWN_CHECKOUT`
    only. That covers a sibling worktree, the main checkout, and `~/Source` or
    `~/.pptmstr/worktrees/pptmstr` above them, where the sandbox does not protect ordinary
    project source and `pptmstr/gate/` is writable; `_start_launch` refuses only a directory
    inside the checkout pptmstr runs from. New Task has the same gap for a directory the
    operator types.
  - A warning and not a hold: the row comes back naming the paths and a second press launches.
  - pptmstr's identity (its git directory and main checkout) is read once per process, from
    the first good read; the tree list is read at each press, because leads make linked
    worktrees of this repository all the time, and the last good list is used if that read
    fails. If the identity cannot be read, the row says whether this is pptmstr's own
    could not be read, and a second press launches. Main's refusal on that is not kept.
  - Git runs in pptmstr's own checkout at the press and never in a directory a requester
    named.
- **The installed-pptmstr false positive.** A non-editable install inside another repository's
  tree (a project's `.venv`, a dotfiles repository at `~`) makes `launcher.OWN_CHECKOUT`
  `site-packages/pptmstr`, and git answers with the enclosing repository, which is then read
  as pptmstr's own. Main identified pptmstr the same way, for an AUTONOMOUS clone only; it is
  AUTONOMOUS only here too. Its cost is a second press.
- **Whether a contained session can rewrite another worktree's admin files is relayed from
  D2, not measured here.** The fail-closed read of pptmstr's identity answers a session that
  rewrites `.git/worktrees/<name>/gitdir` or `commondir` so that git no longer answers for
  pptmstr's own checkout. D2 measured writes to another worktree's admin directory and
  refused only `hooks/`, `config` and `config.worktree`; those two files were not tried.
- **A requested session has no grants, and its `subagent_cap` is the smaller of the
  requester's and the setting.** `launchrequest.spec_for` gives `grants=()` and
  `subagent_cap=min(requester's, setting)`, where New Task's session has the setting's cap.
  Both were already so on main.
- **An operator's edit of `repo` or `directory` confirms the call, so git can run before
  Approve.** `_reread_request` confirms on any difference between the raw strings, so an edit
  that removes `repo`, re-spells it (`R` to `R/`) or adds `"directory": ""` reads the
  requester's own directory, or the same requester-named repository, before the press. The
  directory is then the operator's own choice, and #36's rule is about a directory the
  requester names; the `request_session` tool description says that an edit of `repo` or
  `directory` reads it.
- **The row no longer lists the project's `permissions.ask` and `permissions.deny` rules.**
  The operator removed the listing code in `f6c621e` (the WIP commit) and deleted its test
  file in `d44747e`, and New Task never showed it. Under `dontAsk` an `ask` rule acts as a
  `deny`, so the operator first learns of one at the session's first refusal. Main read the
  listing with `ls-tree` and `cat-file` in the requester's checkout at park, before any
  press, so dropping it also serves #36. The coordinator accepted the drop under D1 as
  the operator's own removal; it is not a separate answer from the operator. (The practice
  text in `templates.py` already tells a requesting lead that the row lists none of the
  rules, and no other text in `pptmstr/`, `README.md` or `orchestrator-design.md` promises
  the listing.)
- **Not established, and left for follow-up:** whether the CLI snapshots project hooks at
  session start under the SDK (unknown; leaning towards re-reading them mid-session), and
  pinning the approved project settings into the launch.
- **Kept on purpose:** a requester running AUTONOMOUS may not ask for a session; a requested
  session may not request another; `_start_launch` refuses a contained launch inside pptmstr's
  own checkout, as it does for New Task.
