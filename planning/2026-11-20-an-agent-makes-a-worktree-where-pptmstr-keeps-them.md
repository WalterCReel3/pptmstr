# An agent makes a worktree where pptmstr keeps them

**Dated:** 2026-11-20 · **Status:** design, not built, and **deferred by the operator**: asked
whether a session per worktree is acceptable and whether a declared setup command counts as
guessing (`dq-3a0b437123fd`), the operator answered "Let's punt on these until after we work with
it a while". Nothing in the build plan is boarded until the operator returns to it. Nothing here is
decided by the operator except what is quoted as theirs; every proposal is marked **(R)** and every open question **(O)**.
D1 and O2 carry the operator's decision of 2026-11-25 (`c-3b9b57a1bcbb`, relayed): one sandbox
per session with many lead-made worktrees inside it, and two placements by who makes the worktree.
Board task `des-wt`, for inventory item D6 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md). ·
**Found by:** `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §3 row 11, §2.5, §4.6,
§7.8. · **Evidence:** HEAD `a28f951`, working tree as of 2026-11-20 with other builders writing.
Code is **read** and cited by symbol. Two things were **run**: the installed SDK's
`ClaudeAgentOptions` fields and `ClaudeSDKClient` methods (`claude_agent_sdk` 0.2.167), listed
with `.venv/bin/python`. The retrospective's own claims are **relayed**; its tags are kept. No git
command, no session and no sandbox probe was run for this record.

## The problem in one paragraph

The retrospective's leads made one worktree per PR, and it worked: "no branch collisions across
~15 PRs" (§4.6, [lead]). They made them inside the product repository, and that broke its lint and
"would have been zipped into a release" (§3 row 11). That placement was not carelessness: it is
the only place a contained session can put one. A session's sandbox writes its cwd and, when cwd
is a linked worktree, the main repository's git directory as well
([`2026-10-07-a-session-can-run-in-its-own-worktree.md`](2026-10-07-a-session-can-run-in-its-own-worktree.md)
D2, measured on CLI 2.1.292). This session's own sandbox configuration says the same today: its
write `allowOnly` is `.` and `/home/wreel/Source/pptmstr/.git`, for a cwd that is a linked
worktree of that repository (**read**, from the configuration this session was handed). So
`git worktree add` *inside* cwd has everything it needs, and `git worktree add` at D4's
placement, `~/.pptmstr/worktrees/<repo>/<slug>`, is denied the one directory it must create. The
sandbox makes the wrong placement the easy one. Nothing an agent does mid-session can fix that,
because the region is fixed when the CLI starts: the installed `ClaudeSDKClient` has no method
that changes sandbox settings, `add_dirs` or cwd on a running session (**run**: its public methods
are `connect`, `disconnect`, `get_context_usage`, `get_mcp_status`, `get_server_info`,
`interrupt`, `query`, `receive_messages`, `receive_response`, `reconnect_mcp_server`,
`rewind_files`, `set_model`, `set_permission_mode`, `stop_task`, `toggle_mcp_server`).

## What is already decided, and holds here

- **D1 (2026-11-25) — one sandbox per session, with many lead-made worktrees inside it.**
  *Decided by the operator, `c-3b9b57a1bcbb`, relayed by the coordinator. Supersedes D1 of
  2026-10-07, "one worktree per session".* The operator: "I want to challenge the "one agent, one
  worktree". I've attained good results when a team lead session has coordinated sub-agents on
  _multiple_ feature efforts and worktress within a sandbox." And: "I wonder if we should codify
  the repo dot-worktree idea into the built-in skills of the leads. We lean into boards and
  touches but the context should allow for awareness." The evidence cited with it is the
  retrospective's §4.6, "one worktree per PR … no branch collisions across ~15 PRs" ([lead],
  **relayed**).
  - **Two placements, and which applies depends on who makes the worktree.**
    - *pptmstr-made*, at `~/.pptmstr/worktrees/<repo>/<slug>` (D4, `worktree.place`): one
      session each, a separate session made by the operator's approve of a `request_session` row
      (or New Task's press). The 2026-10-07 words hold for this placement: "multiple
      sessions/agent-teams can work independently on different features that could normally be
      merged via normal git PRs (or merges)."
    - *lead-made*, at `<repo>/.worktrees/<slug>`, one per feature or PR, inside one session's
      sandbox, made by the lead's own git; pptmstr runs no git for it (R1 holds). How it is kept
      out of git and out of the scan paths that §3 row 11 broke is the built-in skill
      `pptmstr-worktrees` (`pptmstr/plugins/pptmstr/skills/pptmstr-worktrees/SKILL.md`), which
      the team-lead briefing names (`templates._session_request_lines`).
  - Unchanged from 2026-10-07: a board is scoped by session, sub-agents share their session's
    cwd, and there is no per-agent cwd. So awareness is by path: every task's `touches` starts with
    its worktree's path, and every sub-agent brief names its worktree by absolute path (the skill).
  - **Final checks are one per lead-made worktree.** The operator: "Final checks are always a
    subagent that I've seen. This rule could also be codified." The check is a sub-agent that
    wrote nothing in that worktree, declared with
    `depends_on=["all-writers:.worktrees/<slug>/"]` so it waits on that worktree's writers alone
    (board tasks `wt-board`, `wt-brief`); its result says what was run and what was not. A session
    whose sub-agent cap is 0 is told to do the check itself.
- **D4 (2026-10-07) — placement `~/.pptmstr/worktrees/<repo>/<slug>`**, for pptmstr-made
  worktrees (D1). The operator: "If a
  worktree home off of an apps config path works for Claude it should work for us. Full stop."
  Built as `worktree.place`; the launcher's `make_worktree` is its one caller.
- **D6 (2026-10-07) — pptmstr does not set a worktree up; it says it may need it.** Reaffirmed
  2026-11-20 (`dq-61b8d2b311ef`): "pptmstr still guesses nothing." The notice is being built on
  board task `wt-1`. Whether a per-project setup command the operator declares counts as guessing
  was asked again, and until answered none is built (inventory E4).
- **D8 (2026-10-07) — removal is an operator action only.** "Never automatic, at any trigger."

## Why the launcher's press is the gate, and an agent's call cannot replace it

`launcher.make_worktree` runs git **unsandboxed, as the operator**, in the checkout the request
came from, and git runs other programs: the shared `post-checkout` and `reference-transaction`
hooks, a relative `core.hooksPath` resolved inside the tree git is run in, and every `smudge`
filter the base commit's `.gitattributes` selects (`worktree` module docstring, "Constraints on
whoever does call it", each measured on git 2.39.5 and pinned in `tests/test_worktree.py`). The
docstring's conclusion: "running any of this in a directory an autonomous session has written is
running the operator's git on that session's terms." The launcher accepts that cost on one
ground, stated in `make_worktree`'s docstring: the press "has already trusted it with
`create`'s hooks and filters".

An agent-callable tool that ran `make_worktree` itself would have no press. Concretely, for a
session launched at a repository root whose config sets a relative `core.hooksPath`, the session
writes `<cwd>/<hooksPath>/post-checkout` (inside its region), calls the tool, and pptmstr runs that
file outside the sandbox. A session in a linked worktree can instead rewrite the worktree's `.git`
pointer at a decoy repository it built, and `LinkedWorktree.main_root` then names the decoy
(module docstring, "Which `config` is read"). The launcher does not keep a `main_root` from launch
that a session cannot write: `LaunchSpec.from_record` drops `worktree`, and `NewWorktree` lives
only until the session starts (**read**). Either route is a sandbox escape. So:

**(R1) No agent-callable tool runs git.** An agent's request ends in front of the operator, and
the operator's press runs the existing `make_worktree` path unchanged. This holds under every
policy rung, AUTONOMOUS included, and in unattended sessions, where the request waits as a
command does.

## The design

**(R2) The request is for a session in a new worktree, not for a directory.** By D1 a
pptmstr-made worktree is one session's, and by the paragraph above no running session can be given write to a new directory.
A worktree the requesting agent cannot write is of no use to it; the useful thing is a second
session working there. So the agent asks for exactly what the launcher already makes when its
branch field is filled: a new session, in a new worktree at D4's placement, on a new branch made
at the requester's checkout's `HEAD`.

Proposed tool, `request_worktree_session`, on every session's bus (contained or not; the value is
the placement and the press, not containment):

- `branch` (required) — the new branch. Validated by the launcher's existing reading, not by the
  tool.
- `task` (required) — the new session's initial prompt.
- `reason` (required) — why, shown beside the request, as `request_command`'s is.
- `template` (optional) — a built-in template name, refused if unknown.

What the tool does: records a request and returns its id at once, like `request_command`. It
runs nothing, reads no disk, and computes no path. **The agent never names a path**, so it cannot
guess D4's slug rules wrong or place a tree inside a repository.

**(R3) The request arrives as a New Task draft the operator can press.** The launcher already
keeps drafts in front of the operator behind a notice with a restore button
(`LauncherState.report_failure`, `restore_failed`, `discard_failed`); a request is a draft of the
same kind with a different origin. Its fields:

- *Directory:* the requesting session's recorded `cwd` (`AgentRecord.cwd`), which is what the
  operator launched it in. `AgentRecord.cwd` is `str | None`; a requester with none gets its
  request refused at the tool, since there is no checkout to base on. The launcher reads it on a worker as it reads any typed directory
  (`launcher.CheckoutReading`), and shows the base commit and the placed path before the press,
  as step 2 built.
- *Branch, task, template:* the request's, with the task marked as agent-written and naming the
  requester, the way the board marks agent text.
- *Notices:* the D6 notice from `wt-1`, and every hold the launcher already has (path or branch
  taken, unfinished add, uncommitted changes). None is relaxed for an agent's request.

The press is then an ordinary launch: `make_worktree`, `AgentSession`, the pool. Discarding the
draft refuses the request. The operator may edit any field before pressing; the request's outcome
reports what was launched, not what was asked.

**(R4) The outcome goes back to the requester** as one of: launched (session id, path, branch,
base), refused by the launcher (its words, which already name no command to run in the tree, per
the 2026-10-07 fourth round), discarded by the operator, or withdrawn by the requester. Read
through the pending view that `des-pend` designs (`read_pending`, inventory B4), not a new read
tool; until that exists, through `read_inbox` as a concern from pptmstr. **(O1)** below asks
whether that is enough.

**(R5) The new session starts linked to the requester** when the link from New Task exists
(inventory B7, board task `des-newlink`). Without it the operator links them by hand, which
`2026-11-20-a-link-owns-its-conversation.md` R1 makes possible as soon as both run.

## What the sandbox needs to allow

**Nothing new (R6).** The new session's cwd is the worktree, so its sandbox region is the
worktree plus the main repository's git directory, exactly as for a worktree the operator asks
for in New Task today, with D2's measured risks unchanged. The requesting session's region is
not widened, and the record argues against widening it:

- Widening at launch to `~/.pptmstr/worktrees/<repo>/` would put every sibling session's tree in
  each session's region, which is what D1 exists to separate (D2's accepted risk 3 is already the
  git-side half of that; this would add the working files).
- Widening mid-session is not available (above, **run**). Widening by relaunching the session
  under a new region is possible in principle (the sibling record,
  [`2026-10-07-a-session-can-continue-under-a-different-mode.md`](2026-10-07-a-session-can-continue-under-a-different-mode.md)),
  and is **(O2)**.

*R7 is superseded by D1 (2026-11-25) and by S20 of
[`2026-11-24-a-lead-proposes-a-session.md`](2026-11-24-a-lead-proposes-a-session.md): the
inside-the-repository placement is the lead-made one, and the briefing names it rather than closing
it.*

**The inside-the-repository placement stays reachable, and is closed by the briefing (R7).** A
contained session can still run `git worktree add` into its own cwd, since both directories it
needs are in its region. The gate does not classify `Bash` content
([`2026-09-03-a-dangerously-autonomous-mode.md`](2026-09-03-a-dangerously-autonomous-mode.md) §3
closed that), so pptmstr cannot refuse it under AUTONOMOUS; under `STRICT` and `PERMISSIVE` every
mutating git command already parks (`shellscan._GIT_READ_SUBCOMMANDS`). The briefing gains three
sentences beside the git limits `tpl-1` adds (inventory D5): a worktree is never made inside the
repository or the session's directory; ask for one with `request_worktree_session`; a session
cannot write a worktree outside its own directory, so the work there is the new session's.

## Clean-up

**(R8) Nothing new.** A requested worktree is a launcher-made worktree, made by the same press, at
the same placement, on the same kind of branch. D8 holds: nothing removes it but the operator,
and the removal surface is the 2026-10-07 record's sequence step 5, which is unbuilt; until it is,
the operator removes by hand. pptmstr keeps no registry of requested worktrees, for the reason
the 2026-10-07 "Clean up" section transfers from `2026-08-31` D1: "An index written by this
application has the same failure mode as this application." The requesting agent cannot remove
one either: the tree is outside its region. It can still delete the tree's admin entry through the
shared git directory (D2's table: another worktree's admin dir, n=1), which pptmstr cannot
prevent and which the 2026-10-07 record already accepts.

## Nothing is set up inside it

**(R9) pptmstr writes nothing in the new worktree and nothing in the repository**, before or
after the press. In particular:

- No setup command, no copy of git-ignored files, no `.venv` (D6; `dq-61b8d2b311ef`). The
  retrospective's §7.8 asks for a "setup hook that copies git-ignored local config"; that is the
  question E4 put again, unanswered, and nothing here builds it.
- **No `.git/info/exclude` entry and no build-ignore list.** §3 row 11 proposes either a root
  outside repositories *or* auto-excluding a root inside one. D4 is the first, and with it the
  exclude has nothing to exclude: the tree is not under any repository's working tree. A
  lead-made worktree (D1) is under one, and its `.worktrees/` exclude entry is the lead's own git's
  to write, never pptmstr's. The
  2026-10-07 record's O2 (an exclude for the sandbox's deny stubs, and that `info/exclude` is
  shared across worktrees) is a different question about a different set of names, and is left
  open and unaffected.
- The new session itself may set its tree up, or ask the operator to with `request_command`.
  That is D6's "the operator's or an agent's job", unchanged.

## Why not `request_command`

An agent can already ask the operator to run `git -C <repo> worktree add <path> -b <branch>`.
It is worse on every count this record cares about: the agent computes the path, so D4's
placement and its slug uniqueness are the agent's guess; the operator runs git in their own shell
with no pre-flight, no `HEAD` pin, no uncommitted-changes hold and none of the launcher's refusal
words; the requester still cannot write the result; and no session starts there. It stays
available, and the briefing (R7) does not forbid it, but it is not the route.

## Open

- **(O1) Is the outcome readable enough without `read_pending`?** If `des-pend`'s design is not
  built first, a concern from pptmstr into the requester's inbox is the only channel. Whether a
  request survives a pptmstr restart is the same question `cmd-1` answers for commands (A2); this
  record proposes it does not, and that the requester is told its request was not kept when the
  session resumes. Not chosen.
- **(O2) Should a lead's own session work across several worktrees?** *Chosen for lead-made
  worktrees by the operator, 2026-11-25 (D1, `c-3b9b57a1bcbb`, relayed).* The retrospective's
  shape, a lead with builders in one worktree per PR, is the design: the lead makes each worktree
  under `<repo>/.worktrees/`, inside the region it already has, so neither the region nor
  `_write_region` grows, and `touches` stay relative to `session_base` with the worktree's path
  as their prefix. The other route this question named, relaunching the lead with its region
  widened to a pptmstr-made tree, is not chosen and not proposed: it would make `_write_region`
  and `touches` plural, it needs a CLI sandbox key granting write outside cwd that was not checked
  for this record (`gate.sandbox.containment_settings` builds only `denyWrite`), and the relaunch
  must say so in-band (`sb-1`, inventory D4). A pptmstr-made worktree stays one session's (D1).
- **(O3) Does an agent-written task text become an initial prompt only through the press?** R3
  says yes, shown marked as the requester's. Whether the operator wants that text editable before
  launch, or shown read-only with a separate operator note, is theirs.
- **(O4) A coordinator asking on behalf of another lead.** R3's directory is the *requester's*
  cwd. A coordinator whose cwd is not the product repository would need to name another session
  as the base, a cross-session reference that brushes the two-leads record's no-leak-across-
  channels rule (its Decided 12, as inventory E1 reads it; **relayed**, not re-read here).
  Not designed; the coordinator mandate (`des-mandate`, inventory F6) is where it belongs.

## Build plan

Each task names its files and its must-not-break. None is boarded by this record.

1. **`wtreq-1` — the request and its tool.** `pptmstr/bus.py` (tool `request_worktree_session`
   and its words), `pptmstr/intents.py`, `pptmstr/model.py` (a `WorktreeRequest` record:
   id, requester, branch, task, reason, template, outcome), `pptmstr/store/__init__.py` (reducer
   arms), `tests/test_worktree_requests.py`.
   *Must not break:* "No agent call runs git, reads the disk or computes a path; a request is a
   record until an operator presses."
2. **`wtreq-2` — the request as a New Task draft, and its outcome.** `pptmstr/ui/launcher.py`
   (a draft whose origin is a request, its agent-written marking), `pptmstr/app.py` (feeding
   requests to the launcher; reporting launched/refused/discarded back to the store),
   `tests/test_launch_worktree.py`, `tests/test_launcher.py`. Depends on `wtreq-1` and `wt-1`;
   starts linked once `des-newlink`'s build lands (R5).
   *Must not break:* "A worktree is made only by an operator's press, through `make_worktree`
   unchanged, and every existing hold applies to a requested draft."
3. **`wtreq-3` — the briefing.** `pptmstr/templates.py`, `tests/test_templates.py`. Depends on
   `tpl-1` and `prop-1`, which write the same file.
   *Must not break:* "The briefing names no setup command and never suggests a worktree inside the
   repository."
4. **No task for clean-up** (R8): the 2026-10-07 record's step 5 is the operator's removal
   surface and covers requested worktrees unchanged.
