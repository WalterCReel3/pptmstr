# An approved request launches as New Task does

**Dated:** 2026-12-15 · **Status:** built on branch `wip/request-session-parity` · **Decided by:**
the operator, 2026-12-14 (the ruling) and 2026-12-15 (what it accepts) · **Changes:**
[`../2026-12-09-spin-off-rebuilt-small.md`](../2026-12-09-spin-off-rebuilt-small.md) (the
scoping-out of in place at another directory or AUTONOMOUS) · **Evidence:** the results of the
build and fix tasks on this branch, which ran the tests named below, and a reading of the code
by a reviewer who ran nothing. Where a line rests on the reading alone, it says so.

## Decided (D)

**D1. An approved `request_session` launches exactly as New Task would, and the holds that
only a request had become warnings on the approval row.** The operator, 2026-12-14. The
question put to them was "rebuild request_session so that an approved request is a New Task,
with warnings on the row instead of holds?", and the answer was "Yes". Their reasons: "I really
really don't understand _why_ a request session would still differ so sigificantly with New
Task.  So many holds and blocks." and "So the trust is punted to the user in the same way which
I'm sure most click through."

**D2. Two things the request row does not warn about are accepted, because New Task does not
warn of them either.** The operator, 2026-12-15, answering the lead's question of whether the
row should also warn about them: "Accept both".

- **(a) Project configuration the CLI loads from outside the compared `.claude` goes
  unwarned.** For a worktree: the main checkout's untracked `settings.local.json`, and its
  `.claude/skills` when the base has none. For in place: the parent directories up to the
  repository root, and the `settings.local.json` at that root. For both: `.claude`
  directories nested below the top level. An empty warning launches in one press while any of
  these load. **What the CLI loads from where is taken from the Claude Code documentation as
  the reviewer read it, not from the installed CLI**, and no run checked it.
- **(b) The second hole of #31 is open again, with no warning.** The hole is recorded in
  [`../2026-12-09-spin-off-rebuilt-small.md`](../2026-12-09-spin-off-rebuilt-small.md) as A29,
  A5 and A6(b). An in-place AUTONOMOUS session can create a repository inside its directory and
  write its hooks. A later request naming that repository as `repo` runs those hooks, outside
  the sandbox, when its worktree is created. (Read from the code; the sandbox's write rules
  that let the session do it are relayed from that record and were not measured.)

## What the approve does now

- **A clean read launches in one press.** The press runs the reads, compares `.claude`, and
  starts the session when nothing was found and nothing failed.
- **The row comes back for a second press, which launches,** when the read found a `.claude`
  warning, an include in the checkout's git config, uncommitted tracked changes, or when a
  read failed. A failed read is said on the row and does not hold the request.
- **What the warning compares.** For a worktree: the paths under `.claude` (any casing) in the
  base commit that differ from, or are absent on, the default branch (`origin/HEAD`, else
  `origin/main`, else `origin/master`; local refs only, no fetch), plus every symlink and
  gitlink at or under `.claude`, listed whether or not it differs. For in place: what is
  under `<directory>/.claude` on disk, with the directory resolved once at the press and that
  resolved path the one launched. Links are listed and not followed.
- **The row says before the press** that the default-branch comparison relies on local refs a
  contained session can rewrite, and that the session can write the main repository's git
  directory. Neither needs a read.
- **No git runs and no file is read in a requester-named directory before the press.** The park
  makes one `isdir` stat.

## Differences from New Task that remain

- **An uncommitted change found only at launch ends the request.** The requester is told to
  commit or stash and ask again. New Task offers another press. This also holds after a status
  read that failed on the press.
- **A symlink repointed after the in-place check is not caught.** The launch resolves the
  directory as written once more and refuses if it differs from the row's path, but a
  repoint between that check and the launch is not detected. (Read from the code.)
- **The in-place listing is read once, at the press.** A write to `<directory>/.claude` after
  the press is not re-read, so the session can start with configuration the row never listed.
- **Not established, and left for follow-up:** whether the CLI snapshots project hooks at
  session start under the SDK (unknown; leaning towards re-reading them mid-session), and
  pinning the approved project settings into the launch.
- **Kept on purpose:** a requester running AUTONOMOUS may not ask for a session; a requested
  session may not request another; `_start_launch` refuses a contained launch inside pptmstr's
  own checkout, as it does for New Task.
