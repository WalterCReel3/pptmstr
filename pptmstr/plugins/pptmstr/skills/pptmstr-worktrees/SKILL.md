---
name: pptmstr-worktrees
description: How a lead runs several features or PRs at once, each in its own git worktree under <repo>/.worktrees/ inside the lead's own sandbox. Load before making a worktree, declaring board tasks for one, briefing a sub-agent to work in one, or removing one.
---

# Several features in one session, one worktree each

One lead may carry several features at once. Give each feature or PR its own linked worktree and keep every agent aware of which one it is in.

## Making one

- Place it at `<repo>/.worktrees/<slug>`, one per feature or PR, where `<repo>` is `git rev-parse --show-toplevel` of the session's checkout.
- Make it yourself with `git worktree add .worktrees/<slug> -b <branch>`, from your own shell, inside your own sandbox. pptmstr runs no git for you.
- Keep it out of git: append `.worktrees/` to the file `git rev-parse --git-path info/exclude` prints. Never write the literal `.git/info/exclude`; in a linked worktree `.git` is a file, not a directory. That exclude file is shared by every worktree of the repository and is never committed.
- Whether a sandboxed session can write that exclude file is checked by `test -w` only: no append to it has been tried. It sits in the repository's common git directory, outside a linked worktree. If the append fails, do not work around the sandbox: put the worktrees under a directory the repository already ignores (`git check-ignore -q <dir>/` exits 0) instead of `.worktrees/`, and use that path wherever this skill says `.worktrees/`.
- Before relying on the directory, check it is outside every lint, typecheck, test and packaging scan path. The exclude file covers git, not every tool, and which tools honour it is unverified. Read the project's tool configs (`pyproject.toml`, `setup.cfg`, the `Makefile`, the linters' own files) for the paths and excludes each scans, then run the linter once and confirm nothing under `.worktrees/` is reported.

## Keeping everyone aware

- Start every board task's `touches` with its worktree path: `.worktrees/<slug>/...`.
- Name the worktree by absolute path in every sub-agent brief. Sub-agents share the session's cwd, so a relative path or "the worktree" points them at the session's checkout.
- Keep a table of worktree, branch, PR and state in your board or your results, and update it when any of them changes.

## Final checks

- One per worktree, by a sub-agent that wrote nothing in that worktree, claimed after that worktree's writes stop.
- Declare it with `depends_on=["all-writers:.worktrees/<slug>/"]`, so it waits on every unfinished writer under that worktree and on no other.
- Its result says what was run and what was not.

## Cleanup

- Remove a worktree and its branch only after its PR merges: `git worktree remove .worktrees/<slug>`, then `git branch -d <branch>`.
- Say in your result which worktrees and branches you removed, and which PR merge each followed.

## When to use request_session instead

A session started from a request cannot call `request_session`. Ask the lead that requested it instead.

- The work is in a different repository.
- It needs more context than one lead can hold.
- It needs a different reviewer.
- It needs a different trust level.
