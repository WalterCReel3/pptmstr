# Folder trust for unattended sessions, as a setting

**Dated:** 2026-12-10 · **Status:** stopped over budget after T1's gate (below) · **Decided:** audit decisions §3
(relayed): "use the convention of 'directory' trust in the way that claude code does. Keep the
trust decisions in some persistence configuration." · **Closes:** A30, and the rebuild's (e).

## The rule

An unattended session (`requires_containment`, today AUTONOMOUS) may work in a folder that
holds other repositories, or pptmstr's own checkout, only if the operator has trusted that
folder. Trust is asked once and remembered. A folder with nothing to reach needs no trust.

"Holds" means a `.git` strictly below the folder (A29's walk), or pptmstr's own checkout or
worktrees root. The folder's own `.git` doesn't count: the CLI binds its config and hooks. So
nothing unattended writes a nested `.git` in an untrusted tree.

## Where trust is kept: a setting, not a new store

`Settings.trusted_folders: tuple[str, ...]`, resolved real paths, beside
`read_only_connector_tools`, whose decoder it copies. `settings.json` is already:
- written whole and atomically (`settings.save`);
- refused to every write tool on every rung (`gate.reach.settings_written`);
- denied to a contained command (`gate.sandbox`, `settings.json` in `denied_record_writes`).

No session can write it, so none can trust a folder for itself. The module's docstring
planned this ("per-node trust lists later"); the scrapped fix's 271-line `trust.py` re-made it.

The match is exact on the real path, as the scrapped fix had it. Claude Code also trusts the
folders below a trusted one, up to the git root; that wider rule was put to the operator on
2026-12-07 and is unanswered. Exact matching never trusts more than the operator was shown,
and adopting the wider rule later changes one function. Revoking is deleting the entry.

## What reads it

1. **New Task** (A30). An AUTONOMOUS draft whose folder holds something, and isn't trusted,
   shows one WARN line naming what the session could write: "N repositories below, and
   their .git; pptmstr's own checkout". Its launch button reads "trust this folder and
   launch". The press writes the setting, then launches. A folder *inside* pptmstr's checkout
   keeps its seat-at-STRICT, against §3's wording: the spawn refuses AUTONOMOUS there whatever
   the trust (`driver._own_checkout_refusal`), because the session would write the gate.
2. **Agent in-place requests**: `request_session` without `branch` asks for a session in a
   folder. It names that folder with `directory`, or omits it for the requester's own.
   - Allowed without trust: the requester's own folder, at a rung no higher than its own.
     That's the rule from (e), and nothing new is reached.
   - Anywhere else: held unless the folder is trusted. The hold's remedy, from the held-row
     PR, is "trust <folder>". The press writes the setting and re-reads the request; Approve
     stays the ordinary one. That's two presses where §3 said "trust this directory and
     approve" in one: the remedy rule, "nothing approves but the ordinary Approve", wins,
     and this note says so.
   - No git runs for an in-place request. The walk only lists directories.

## The walk

`launch_facts.reach(folder) -> Reach | NotKnown`. A bounded `os.scandir` that follows no links,
counts entries named `.git` strictly below the folder, never descends into one, and stops at
100,000 entries or an unlistable directory. NotKnown needs trust too.
New Task runs it in the checkout reading's worker call; a request at park and at release.
The audit measured `~/Source` (196,742 entries) at 2.8 s on a worker. About 35 lines.

## Stopped: what a complete T1 needs

T1 was built at code +142 (budget 250 for T1 and T2 together) and failed its gate (Opus,
2026-12-10). Its patch is kept beside the worktrees (`patches-0910/folder-trust-T1-wip.patch`).
The gate found:
- New Task is one of five ways into an unattended session. Widening a running session to
  AUTONOMOUS, resume, fork and relaunch never ask. Each needs the same check.
- The folder is read once, as typed, and trust is checked on the resolved path. A link
  re-pointed or a repository made after the read launches untrusted. Re-read at the press.
- Two existing tests break on a one-frame "reading the folder" notice.
Those five entry points and a re-read cost more than the 108 lines left, before T2 starts.
So the item needs a budget of its own: about 220 code for T1 complete, then T2.

## T1 as rebuilt (2026-12-11)

The gate's five entry points are not five checks. `driver.AgentSession.run` is where New
Task, resume, fork, relaunch and a widening restart all start (`SessionPool._run`), so the one
guard sits there: `_untrusted_folder` reads settings and walks the folder on a thread, and
`FolderNotTrusted` refuses an unattended session over an untrusted folder that holds
something. It runs ahead of `_own_checkout_refusal`, which stays the last read before the
spawn and wins when both apply. New Task's prompt is only the way to trust first; its press
refuses while the read is out, and saves the trust only once a spec is made. `reach` lives in
`tree.py` because the driver may not import `ui`.

Residuals: a repository made below the folder after the session starts is reached unasked; a
settings file that cannot be saved (`settings.Unsaved`) leaves the New Task trust in memory
only, so the spawn, which reads the file, refuses with the sentence.

## Stopped again: the second gate (2026-12-11)

T1 as rebuilt (code +208, tests +110, patch `patches-0910/folder-trust-T1-v2.patch`) passes
coverage: every unattended start reaches the one check. Its gate found three things.
- **Trust moves.** Stored paths are re-resolved through links at every load, so re-pointing a
  trusted path carries the trust to the new target. Fix: compare entries as stored (they are
  saved resolved), and resolve only the session's folder. Small.
- **A hand-revoked entry returns.** `settings.save` keeps only `launch_grants` disk-wins, so
  the next save writes a removed folder back. Fix: the same disk-wins rule. Small.
- **The worktree layout is refused.** A lead's own linked worktrees under `.worktrees/`, the
  layout the pptmstr-worktrees skill prescribes, count as "repositories below". Such a lead is
  refused at its next resume, relaunch or widen, and only New Task can trust a folder.
The third is a design question, not a fix: should a `.git` file whose admin directory is the
folder's own repository's count? The session already writes that repository's git directory
(D2). Answering it and adding a trust path for the other entry points exceeds the budget, so
the item stops here again.

Answered afterwards: the three fixes fit (stored entries compared as stored; disk-wins for
`trusted_folders` plus the press's own entry; a nested `.git` file naming the folder's own
repository's git directory is its linked worktree and is not counted). Still open: a trust
route for the entry points other than New Task.

## Stopped for good: the third gate (2026-12-11)

Fixes 1 (compare as stored) and 2 (disk wins) held. Fix 3 did not: a linked worktree's `.git`
*file* is not protected the way the folder's own `.git/config` and hooks are, so a session can
point one at an admin directory under `.git/objects/` whose `commondir` names a hostile copy;
the walk skipped it and `git status` there ran a planted `core.fsmonitor` (reproduced on git
2.39.5). "The session already writes that git directory" was the wrong premise. Without the
exemption, `.worktrees/` leads are refused at resume, which only a trust route on the refusal
(item 2c, the operator's) would fix. The work is kept as `patches-0910/folder-trust-T1-v3.patch`;
nothing of it is committed.

## Security properties, one test and one mutant each

- No session can add a trusted folder (`settings_written` and the sandbox; tested by asking
  the gate). Entries are compared as stored and only the session's folder is resolved, so trust
  does not follow a link re-pointed later. Mutant: put the realpath back in the decoder.
- A trusted entry the operator deleted by hand stays deleted: `settings.save` writes the file's
  entries plus only those the change adds (New Task's press). Mutant: write memory's entries.
- An AUTONOMOUS New Task or request in an untrusted folder that holds a nested `.git` doesn't
  start. Mutant: count the folder's own `.git` instead of only those below it.
- A requested in-place session in the requester's own folder can't exceed the requester's
  rung. Mutant: drop the cap.

**Left out:** the wider rule below a trusted folder; trust for attended rungs, whose writes are
each reviewed. The open PERMISSIVE question stays open: shellscan parks every write it can't
read; gating it is a one-line change to which rungs ask.
